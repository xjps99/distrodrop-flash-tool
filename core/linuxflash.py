# SPDX-License-Identifier: GPL-3.0-or-later
"""DistroDrop's own Linux image writer.

Runs as root in a separate process (the app re-launches itself with --flash-helper), so it needs nothing
from the distro except a way to get root (pkexec, run0 or sudo). It:

  1. refuses anything that isn't a whole USB or SD/MMC block device (checked in /sys, not trusted from the UI)
  2. unmounts every partition of the device (libc umount2, falling back to the umount command)
  3. opens the device exclusively and writes the image in 4 MiB blocks, then fsyncs
  4. drops the kernel's cached copy and reads the whole image back, comparing SHA-256
  5. asks the kernel to re-read the partition table

Progress goes to a log file as lines the app already understands:
  __PHASE__ <name>   "<n> bytes"   __ERR__ <message>   __EXIT__ <code>
"""
from __future__ import annotations

import ctypes
import ctypes.util
import fcntl
import hashlib
import os
import stat
import subprocess
import sys
import time

BLOCK = 4 << 20
BLKFLSBUF = 0x1261      # flush the buffer cache for a block device
BLKRRPART = 0x125F      # re-read partition table
BLKGETSIZE64 = 0x80081272


class FlashError(Exception):
    def __init__(self, msg: str, code: int = 1):
        super().__init__(msg)
        self.code = code


def _sysfs_name(dev: str) -> str:
    st = os.stat(dev)
    if not stat.S_ISBLK(st.st_mode):
        raise FlashError(f"{dev} is not a block device", 10)
    major, minor = os.major(st.st_rdev), os.minor(st.st_rdev)
    link = os.path.realpath(f"/sys/dev/block/{major}:{minor}")
    if not os.path.exists(os.path.join(link, "device")) and os.path.exists(os.path.join(link, "partition")):
        raise FlashError(f"{dev} is a partition; choose the whole drive", 11)
    return link


def check_target(dev: str) -> dict:
    """Only whole USB or SD/MMC disks. Internal SATA/NVMe/etc. are refused whatever the UI sent."""
    link = _sysfs_name(dev)
    if os.path.exists(os.path.join(link, "partition")):
        raise FlashError(f"{dev} is a partition; choose the whole drive", 11)
    path = os.path.realpath(os.path.join(link, "device"))
    name = os.path.basename(link)
    is_usb = "/usb" in path
    is_mmc = name.startswith("mmcblk") or "/mmc" in path
    if name.startswith("loop") and os.environ.get("DISTRODROP_TEST_LOOP") == "1":   # tests only; pkexec clears env
        is_usb = True
    if not (is_usb or is_mmc):
        raise FlashError(f"{dev} is not a USB stick or SD card; refusing to write to it", 12)
    try:
        size = int(open(os.path.join(link, "size")).read()) * 512
    except OSError:
        size = 0
    return {"name": name, "size": size, "bus": "usb" if is_usb else "mmc"}


def _mounts_of(dev: str) -> list[str]:
    base = os.path.realpath(dev)
    out = []
    with open("/proc/self/mounts") as f:
        for line in f:
            src, mnt = line.split()[:2]
            if src.startswith("/dev/") and os.path.realpath(src).startswith(base):
                out.append(mnt.replace("\\040", " "))
    return out


def unmount_all(dev: str):
    libc = ctypes.CDLL(ctypes.util.find_library("c") or "libc.so.6", use_errno=True)
    for mnt in sorted(_mounts_of(dev), key=len, reverse=True):
        if mnt in ("/", "/boot", "/boot/efi", "/home", "/usr", "/var"):
            raise FlashError(f"{dev} holds the system mount {mnt}; refusing", 13)
        if libc.umount2(mnt.encode(), 0) != 0:
            try:
                ok = subprocess.run(["umount", mnt], capture_output=True).returncode == 0
            except OSError:
                ok = False
            if not ok:
                raise FlashError(f"Could not unmount {mnt} (is a file open on it?)", 3)
    # swap on the stick (rare) would also block the exclusive open
    try:
        with open("/proc/swaps") as f:
            for line in f.read().splitlines()[1:]:
                src = line.split()[0]
                if os.path.realpath(src).startswith(os.path.realpath(dev)):
                    subprocess.run(["swapoff", src], capture_output=True)
    except (OSError, subprocess.SubprocessError):
        pass


def _drop_cache(fd: int):
    try:
        fcntl.ioctl(fd, BLKFLSBUF, 0)
    except OSError:
        pass
    try:
        os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_DONTNEED)
    except (OSError, AttributeError):
        pass


def write_image(iso: str, dev: str, emit) -> str:
    size = os.path.getsize(iso)
    h = hashlib.sha256()
    fd = None
    for attempt in range(10):           # udev/automounters can briefly hold the device after unmounting
        try:
            fd = os.open(dev, os.O_WRONLY | os.O_EXCL | getattr(os, "O_CLOEXEC", 0))
            break
        except OSError as e:
            if e.errno != 16 or attempt == 9:     # EBUSY
                raise FlashError(f"Could not open {dev} for writing: {e.strerror}", 4)
            time.sleep(0.5)
            unmount_all(dev)
    try:
        try:
            devsize = int.from_bytes(fcntl.ioctl(fd, BLKGETSIZE64, b"\0" * 8), sys.byteorder)
        except OSError:
            devsize = 0
        if devsize and size > devsize:
            raise FlashError(f"The image ({size / 1e6:,.0f} MB) is larger than the drive ({devsize / 1e6:,.0f} MB)", 5)
        done, last = 0, 0.0
        with open(iso, "rb", buffering=0) as src:
            while True:
                buf = src.read(BLOCK)
                if not buf:
                    break
                view = memoryview(buf)
                while view:
                    n = os.write(fd, view)
                    view = view[n:]
                h.update(buf)
                done += len(buf)
                now = time.time()
                if now - last > 0.5:
                    emit(f"{done} bytes")
                    last = now
                    os.fdatasync(fd)       # keep the kernel's dirty cache small so progress is honest
        emit(f"{done} bytes")
        emit("__PHASE__ sync")
        os.fsync(fd)
        _drop_cache(fd)
    finally:
        os.close(fd)
    if done != size:
        raise FlashError(f"Only {done} of {size} bytes were read from the image", 6)
    return h.hexdigest()


def verify(iso_sha: str, size: int, dev: str, emit):
    emit("__PHASE__ readback")
    fd = os.open(dev, os.O_RDONLY | getattr(os, "O_CLOEXEC", 0))
    try:
        _drop_cache(fd)
        h, done, last = hashlib.sha256(), 0, 0.0
        while done < size:
            buf = os.read(fd, min(BLOCK, size - done))
            if not buf:
                break
            h.update(buf)
            done += len(buf)
            if time.time() - last > 0.5:
                emit(f"{done} bytes")
                last = time.time()
        emit(f"{done} bytes")
    finally:
        os.close(fd)
    if done != size or h.hexdigest() != iso_sha:
        raise FlashError("The drive doesn't match the image after writing. The USB stick may be faulty or fake "
                         "(reporting more space than it has). Try another stick.", 7)


def reread_partitions(dev: str):
    try:
        fd = os.open(dev, os.O_RDONLY)
        try:
            fcntl.ioctl(fd, BLKRRPART, 0)
        finally:
            os.close(fd)
    except OSError:
        # optional nicety only: the stick boots either way; never fail the flash over it
        for tool in (["blockdev", "--rereadpt", dev], ["partprobe", dev]):
            try:
                if subprocess.run(tool, capture_output=True, timeout=20).returncode == 0:
                    return
            except (OSError, subprocess.SubprocessError):
                continue


def main(argv: list[str]) -> int:
    iso, dev, logf = argv[:3]
    no_verify = "--no-verify" in argv
    log = open(logf, "a", buffering=1)

    def emit(s: str):
        log.write(s + "\n")

    code = 0
    try:
        if os.geteuid() != 0:
            raise FlashError("The flashing helper is not running as administrator", 2)
        info = check_target(dev)
        emit(f"target {dev} {info['bus']} {info['size']} bytes")
        emit("__PHASE__ unmount")
        unmount_all(dev)
        emit("__PHASE__ write")
        sha = write_image(iso, dev, emit)
        if not no_verify:
            verify(sha, os.path.getsize(iso), dev, emit)
            emit(f"verified sha256 {sha}")
        reread_partitions(dev)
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
