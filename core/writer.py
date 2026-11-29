# SPDX-License-Identifier: GPL-3.0-or-later
"""DistroDrop's built-in image writer, the same on Linux, macOS and Windows.

The app re-launches itself with administrator rights (--flash-helper ISO DEVICE LOGFILE) and this module:

  1. refuses anything that isn't a whole USB stick or SD card (asked of the OS here, not trusted from the UI)
  2. unmounts it (Linux: libc umount2; macOS: diskutil unmountDisk; Windows: diskpart clean)
  3. writes the image in 4 MiB blocks and flushes it (Windows writes the first block last, so the OS can't
     mount the new partitions half-way through and block the rest of the write)
  4. reads the whole image back from the device, bypassing caches, and compares SHA-256
  5. lets the OS see the new partition table (and ejects it on macOS)

Only tools that ship with every copy of the OS are used: none on Linux, diskutil on macOS, diskpart and
PowerShell on Windows. Progress goes to the log file as lines the app understands:
  __PHASE__ <name>   "<n> bytes"   __ERR__ <message>   __EXIT__ <code>
"""
from __future__ import annotations

import hashlib
import os
import stat
import subprocess
import sys
import time

BLOCK = 4 << 20
ALIGN = 4096            # raw devices on macOS/Windows need sector-multiple I/O; 4096 covers 512 and 4K sectors
TEST = os.environ.get("DISTRODROP_TEST_DISK") == "1"   # tests only: allow virtual disks. Elevation clears env.


class FlashError(Exception):
    def __init__(self, msg: str, code: int = 1):
        super().__init__(msg)
        self.code = code


def _run(cmd: list[str], timeout: int = 60) -> subprocess.CompletedProcess:
    kw = {"creationflags": 0x08000000} if sys.platform == "win32" else {}
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, **kw)


# =========================================================================== Linux
class _Linux:
    BLKFLSBUF, BLKRRPART, BLKGETSIZE64 = 0x1261, 0x125F, 0x80081272

    def __init__(self, dev: str):
        self.dev = dev

    def check(self) -> dict:
        st = os.stat(self.dev)
        if not stat.S_ISBLK(st.st_mode):
            raise FlashError(f"{self.dev} is not a block device", 10)
        link = os.path.realpath(f"/sys/dev/block/{os.major(st.st_rdev)}:{os.minor(st.st_rdev)}")
        if os.path.exists(os.path.join(link, "partition")):
            raise FlashError(f"{self.dev} is a partition; choose the whole drive", 11)
        path = os.path.realpath(os.path.join(link, "device"))
        name = os.path.basename(link)
        is_usb = "/usb" in path
        is_mmc = name.startswith("mmcblk") or "/mmc" in path
        if name.startswith("loop") and (TEST or os.environ.get("DISTRODROP_TEST_LOOP") == "1"):
            is_usb = True
        if not (is_usb or is_mmc):
            raise FlashError(f"{self.dev} is not a USB stick or SD card; refusing to write to it", 12)
        return {"bus": "usb" if is_usb else "mmc"}

    def _mounts(self) -> list[str]:
        base = os.path.realpath(self.dev)
        out = []
        with open("/proc/self/mounts") as f:
            for line in f:
                src, mnt = line.split()[:2]
                if src.startswith("/dev/") and os.path.realpath(src).startswith(base):
                    out.append(mnt.replace("\\040", " "))
        return out

    def unmount(self):
        import ctypes
        import ctypes.util
        libc = ctypes.CDLL(ctypes.util.find_library("c") or "libc.so.6", use_errno=True)
        for mnt in sorted(self._mounts(), key=len, reverse=True):
            if mnt in ("/", "/boot", "/boot/efi", "/home", "/usr", "/var"):
                raise FlashError(f"{self.dev} holds the system mount {mnt}; refusing", 13)
            if libc.umount2(mnt.encode(), 0) != 0:
                try:
                    ok = _run(["umount", mnt]).returncode == 0
                except (OSError, subprocess.SubprocessError):
                    ok = False
                if not ok:
                    raise FlashError(f"Could not unmount {mnt} (is a file open on it?)", 3)
        try:
            with open("/proc/swaps") as f:
                for line in f.read().splitlines()[1:]:
                    src = line.split()[0]
                    if os.path.realpath(src).startswith(os.path.realpath(self.dev)):
                        _run(["swapoff", src])
        except (OSError, subprocess.SubprocessError):
            pass

    def open_write(self):
        for attempt in range(10):       # udev/automounters can briefly hold the device after unmounting
            try:
                return os.open(self.dev, os.O_WRONLY | os.O_EXCL | os.O_CLOEXEC)
            except OSError as e:
                if e.errno != 16 or attempt == 9:   # EBUSY
                    raise FlashError(f"Could not open {self.dev} for writing: {e.strerror}", 4)
                time.sleep(0.5)
                self.unmount()

    def size(self, fd) -> int:
        import fcntl
        try:
            return int.from_bytes(fcntl.ioctl(fd, self.BLKGETSIZE64, b"\0" * 8), sys.byteorder)
        except OSError:
            return 0

    def drop_cache(self, fd):
        import fcntl
        try:
            fcntl.ioctl(fd, self.BLKFLSBUF, 0)
        except OSError:
            pass
        try:
            os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_DONTNEED)
        except (OSError, AttributeError):
            pass

    def open_read(self):
        return os.open(self.dev, os.O_RDONLY | os.O_CLOEXEC)

    def finish(self):
        import fcntl
        try:
            fd = os.open(self.dev, os.O_RDONLY)
            try:
                fcntl.ioctl(fd, self.BLKRRPART, 0)
            finally:
                os.close(fd)
            return
        except OSError:
            pass
        for tool in (["blockdev", "--rereadpt", self.dev], ["partprobe", self.dev]):   # optional niceties
            try:
                if _run(tool, 20).returncode == 0:
                    return
            except (OSError, subprocess.SubprocessError):
                continue

    write_first_block_last = False
    pad = 1


# =========================================================================== macOS
class _Mac:
    def __init__(self, dev: str):
        if not dev.startswith("/dev/disk"):
            raise FlashError(f"{dev} is not a disk", 10)
        self.dev = dev
        self.raw = dev.replace("/dev/disk", "/dev/rdisk")    # raw device: uncached, much faster
        self.info = {}

    def check(self) -> dict:
        import plistlib
        r = subprocess.run(["diskutil", "info", "-plist", self.dev], capture_output=True, timeout=30)
        if r.returncode != 0:
            raise FlashError(f"{self.dev} was not found", 10)
        info = plistlib.loads(r.stdout)
        self.info = info
        if info.get("DeviceIdentifier") != info.get("ParentWholeDisk", info.get("DeviceIdentifier")):
            raise FlashError(f"{self.dev} is a partition; choose the whole drive", 11)
        bus = str(info.get("BusProtocol") or "")
        ok = bus in ("USB", "Secure Digital", "SD") or (TEST and bus == "Disk Image")
        if not ok or info.get("SystemImage") or (info.get("Internal") and bus not in ("Secure Digital", "SD")):
            raise FlashError(f"{self.dev} is not a USB stick or SD card ({bus or 'unknown bus'}); refusing", 12)
        return {"bus": bus}

    def unmount(self):
        r = _run(["diskutil", "unmountDisk", "force", self.dev])
        if r.returncode != 0:
            raise FlashError(f"Could not unmount {self.dev}: {(r.stderr or r.stdout).strip()}", 3)

    def open_write(self):
        for attempt in range(6):
            try:
                return os.open(self.raw, os.O_RDWR)
            except OSError as e:
                if attempt == 5:
                    raise FlashError(f"Could not open {self.raw} for writing: {e.strerror}", 4)
                time.sleep(0.5)
                self.unmount()   # Disk Arbitration may remount between unmount and open

    def size(self, fd) -> int:
        return int(self.info.get("TotalSize") or self.info.get("Size") or 0)

    def drop_cache(self, fd):
        pass   # the raw device isn't cached

    def open_read(self):
        return os.open(self.raw, os.O_RDONLY)

    def finish(self):
        _run(["diskutil", "eject", self.dev])

    write_first_block_last = False
    pad = ALIGN


# =========================================================================== Windows
class _Win:
    GENERIC_READ, GENERIC_WRITE = 0x80000000, 0x40000000
    SHARE_RW, OPEN_EXISTING = 3, 3
    NO_BUFFERING, WRITE_THROUGH = 0x20000000, 0x80000000
    IOCTL_DISK_GET_LENGTH_INFO = 0x7405C

    def __init__(self, dev: str):
        if not str(dev).isdigit():
            raise FlashError(f"{dev} is not a disk number", 10)
        self.num = int(dev)
        self.path = rf"\\.\PhysicalDrive{self.num}"
        import ctypes
        from ctypes import wintypes
        self.ct, self.wt = ctypes, wintypes
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.CreateFileW.restype = wintypes.HANDLE
        k.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                  wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
        k.VirtualAlloc.restype = ctypes.c_void_p
        k.VirtualAlloc.argtypes = [ctypes.c_void_p, ctypes.c_size_t, wintypes.DWORD, wintypes.DWORD]
        k.SetFilePointerEx.argtypes = [wintypes.HANDLE, ctypes.c_longlong, ctypes.c_void_p, wintypes.DWORD]
        k.WriteFile.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
                                ctypes.c_void_p]
        k.ReadFile.argtypes = k.WriteFile.argtypes
        k.DeviceIoControl.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                                      ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
        k.CloseHandle.argtypes = [wintypes.HANDLE]
        k.FlushFileBuffers.argtypes = [wintypes.HANDLE]
        self.k = k
        self.buf = k.VirtualAlloc(None, BLOCK, 0x3000, 0x04)   # page-aligned, as unbuffered I/O requires

    def _ps(self, script: str) -> str:
        r = _run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", script], 90)
        return (r.stdout or "").strip()

    def check(self) -> dict:
        import json
        raw = self._ps(f"Get-Disk -Number {self.num} | Select-Object BusType,IsBoot,IsSystem,Size | ConvertTo-Json")
        if not raw:
            raise FlashError(f"Disk {self.num} was not found", 10)
        d = json.loads(raw)
        bus = str(d.get("BusType"))
        bus_names = {"7": "USB", "12": "SD", "13": "MMC", "15": "File Backed Virtual"}
        bus = bus_names.get(bus, bus)
        ok = bus in ("USB", "SD", "MMC") or (TEST and bus == "File Backed Virtual")
        if not ok or d.get("IsBoot") or d.get("IsSystem"):
            raise FlashError(f"Disk {self.num} is not a USB stick or SD card ({bus}); refusing", 12)
        self._size = int(d.get("Size") or 0)
        return {"bus": bus}

    def unmount(self):
        import tempfile
        script = os.path.join(tempfile.mkdtemp(prefix="distrodrop-"), "dp.txt")
        with open(script, "w", encoding="ascii") as f:
            f.write(f"select disk {self.num}\r\nattributes disk clear readonly noerr\r\nonline disk noerr\r\n"
                    f"clean\r\n")
        r = _run(["diskpart", "/s", script], 120)
        if r.returncode != 0:
            raise FlashError(f"diskpart couldn't prepare disk {self.num}: {(r.stdout or '').strip()[-300:]}", 3)
        time.sleep(2)

    def _open(self, write: bool):
        acc = self.GENERIC_READ | (self.GENERIC_WRITE if write else 0)
        for attempt in range(6):
            h = self.k.CreateFileW(self.path, acc, self.SHARE_RW, None, self.OPEN_EXISTING,
                                   self.NO_BUFFERING | self.WRITE_THROUGH, None)
            if h and h != self.wt.HANDLE(-1).value:
                return h
            err = self.ct.get_last_error()
            if attempt == 5:
                raise FlashError(f"Could not open disk {self.num} (Windows error {err})", 4)
            time.sleep(0.5)

    def open_write(self):
        return self._open(True)

    def open_read(self):
        return self._open(False)

    def size(self, h) -> int:
        out = self.ct.c_longlong(0)
        n = self.wt.DWORD(0)
        if self.k.DeviceIoControl(h, self.IOCTL_DISK_GET_LENGTH_INFO, None, 0, self.ct.byref(out), 8,
                                  self.ct.byref(n), None):
            return out.value
        return getattr(self, "_size", 0)

    def pwrite(self, h, data: bytes, offset: int):
        n = len(data)
        self.ct.memmove(self.buf, data, n)
        if not self.k.SetFilePointerEx(h, offset, None, 0):
            raise FlashError(f"Seek failed (Windows error {self.ct.get_last_error()})", 8)
        done = self.wt.DWORD(0)
        if not self.k.WriteFile(h, self.buf, n, self.ct.byref(done), None) or done.value != n:
            raise FlashError(f"Write failed at {offset} (Windows error {self.ct.get_last_error()})", 8)

    def pread(self, h, n: int, offset: int) -> bytes:
        if not self.k.SetFilePointerEx(h, offset, None, 0):
            raise FlashError(f"Seek failed (Windows error {self.ct.get_last_error()})", 8)
        got = self.wt.DWORD(0)
        if not self.k.ReadFile(h, self.buf, n, self.ct.byref(got), None):
            raise FlashError(f"Read failed at {offset} (Windows error {self.ct.get_last_error()})", 8)
        return self.ct.string_at(self.buf, got.value)

    def flush(self, h):
        self.k.FlushFileBuffers(h)

    def close(self, h):
        self.k.CloseHandle(h)

    def drop_cache(self, h):
        pass   # unbuffered handles bypass the cache

    def finish(self):
        import tempfile
        script = os.path.join(tempfile.mkdtemp(prefix="distrodrop-"), "dp.txt")
        with open(script, "w", encoding="ascii") as f:
            f.write("rescan\r\n")
        try:
            _run(["diskpart", "/s", script], 60)
        except (OSError, subprocess.SubprocessError):
            pass

    write_first_block_last = True
    pad = ALIGN


# =========================================================================== shared
def device_for(dev: str):
    if sys.platform == "win32":
        return _Win(dev)
    if sys.platform == "darwin":
        return _Mac(dev)
    return _Linux(dev)


def _pad(buf: bytes, align: int) -> bytes:
    r = len(buf) % align
    return buf + b"\0" * (align - r) if r else buf


def _pwrite(d, fd, data: bytes, offset: int):
    if hasattr(d, "pwrite"):
        return d.pwrite(fd, data, offset)
    view = memoryview(data)
    while view:
        n = os.pwrite(fd, view, offset)
        view, offset = view[n:], offset + n


def _pread(d, fd, n: int, offset: int) -> bytes:
    if hasattr(d, "pread"):
        return d.pread(fd, n, offset)
    return os.pread(fd, n, offset)


def _close(d, fd):
    (d.close if hasattr(d, "close") else os.close)(fd)


def _flush(d, fd):
    if hasattr(d, "flush"):
        d.flush(fd)
    else:
        os.fsync(fd)


def write_image(d, iso: str, emit) -> str:
    size = os.path.getsize(iso)
    h = hashlib.sha256()
    fd = d.open_write()
    try:
        devsize = d.size(fd)
        if devsize and size > devsize:
            raise FlashError(f"The image ({size / 1e6:,.0f} MB) is larger than the drive ({devsize / 1e6:,.0f} MB)", 5)
        done, last, first = 0, 0.0, None
        with open(iso, "rb", buffering=0) as src:
            while True:
                buf = src.read(BLOCK)
                if not buf:
                    break
                h.update(buf)
                out = _pad(buf, d.pad)
                if done == 0 and d.write_first_block_last:
                    first = out                         # written at the very end
                else:
                    _pwrite(d, fd, out, done)
                done += len(buf)
                now = time.time()
                if now - last > 0.5:
                    emit(f"{done} bytes")
                    last = now
                    if not hasattr(d, "pwrite"):
                        os.fdatasync(fd) if hasattr(os, "fdatasync") else os.fsync(fd)
        if first is not None:
            _pwrite(d, fd, first, 0)
        emit(f"{done} bytes")
        emit("__PHASE__ sync")
        _flush(d, fd)
        d.drop_cache(fd)
    finally:
        _close(d, fd)
    if done != size:
        raise FlashError(f"Only {done} of {size} bytes were read from the image", 6)
    return h.hexdigest()


def verify(d, iso_sha: str, size: int, emit):
    emit("__PHASE__ readback")
    fd = d.open_read()
    try:
        d.drop_cache(fd)
        h, done, last = hashlib.sha256(), 0, 0.0
        while done < size:
            want = min(BLOCK, size - done)
            n = want if d.pad == 1 else -(-want // d.pad) * d.pad   # raw devices need whole sectors
            buf = _pread(d, fd, n, done)
            if not buf:
                break
            buf = buf[:want]
            h.update(buf)
            done += len(buf)
            if time.time() - last > 0.5:
                emit(f"{done} bytes")
                last = time.time()
        emit(f"{done} bytes")
    finally:
        _close(d, fd)
    if done != size or h.hexdigest() != iso_sha:
        raise FlashError("The drive doesn't match the image after writing. The USB stick may be faulty or fake "
                         "(reporting more space than it has). Try another stick.", 7)


def is_root() -> bool:
    if sys.platform == "win32":
        import ctypes
        try:
            return bool(ctypes.windll.shell32.IsUserAnAdmin())
        except Exception:  # noqa: BLE001
            return False
    return os.geteuid() == 0


def main(argv: list[str]) -> int:
    iso, dev, logf = argv[:3]
    no_verify = "--no-verify" in argv
    log = open(logf, "a", buffering=1, encoding="utf-8")

    def emit(s: str):
        log.write(s + "\n")

    code = 0
    try:
        if not is_root():
            raise FlashError("The flashing helper is not running as administrator", 2)
        d = device_for(dev)
        info = d.check()
        emit(f"target {dev} {info['bus']}")
        emit("__PHASE__ unmount")
        d.unmount()
        emit("__PHASE__ write")
        sha = write_image(d, iso, emit)
        if not no_verify:
            verify(d, sha, os.path.getsize(iso), emit)
            emit(f"verified sha256 {sha}")
        d.finish()
    except FlashError as e:
        emit(f"__ERR__ {e}")
        code = e.code
    except Exception as e:  # noqa: BLE001
        emit(f"__ERR__ {type(e).__name__}: {e}")
        code = 1
    emit(f"__EXIT__ {code}")
    log.close()
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
