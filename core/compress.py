# SPDX-License-Identifier: GPL-3.0-or-later
"""Compressed disk images (.img.xz, .iso.gz, .img.bz2, .raw.zst, .img.zip ...).

Many projects ship USB images compressed (Raspberry Pi-style .img.xz, SteamOS .img.bz2,
ChromeOS Flex .bin.zip). We download the compressed file, verify its checksum (checksums are
published for the compressed file), then stream-decompress it next to the cache and flash the result.
"""
from __future__ import annotations

import bz2
import gzip
import lzma
import os
import re
import shutil
import subprocess
import zipfile

COMP_EXT = {"xz": "xz", "gz": "gzip", "bz2": "bzip2", "zst": "zstd", "zip": "zip"}
# A disk image, optionally compressed. Bare .bin/.raw only count when compressed (too ambiguous otherwise).
IMAGE_RE = re.compile(r"\.(?:(?:iso|img)(?:\.(?:xz|gz|bz2|zst|zip))?|(?:bin|raw)\.(?:xz|gz|bz2|zst|zip))(?:$|[?/#])", re.I)
_SUFFIX = re.compile(r"\.(xz|gz|bz2|zst|zip)$", re.I)


def compression_of(name: str) -> str | None:
    m = _SUFFIX.search(name.split("?")[0])
    return COMP_EXT[m.group(1).lower()] if m else None


def image_name(name: str) -> str:
    """Name of the decompressed image ("x.img.xz" -> "x.img", "x.bin.zip" -> "x.bin")."""
    base = _SUFFIX.sub("", name)
    return base if re.search(r"\.(iso|img|bin|raw)$", base, re.I) else base + ".img"


class _Counting:
    """File wrapper that reports how many compressed bytes have been read."""

    def __init__(self, f, cb):
        self.f, self.cb, self.n = f, cb, 0

    def read(self, size=-1):
        b = self.f.read(size)
        self.n += len(b)
        self.cb(self.n)
        return b

    def readinto(self, buf):
        n = self.f.readinto(buf)
        self.n += n or 0
        self.cb(self.n)
        return n

    def __getattr__(self, k):
        return getattr(self.f, k)


def _zstd_reader(raw):
    try:
        import zstandard  # optional dependency
        return zstandard.ZstdDecompressor().stream_reader(raw, read_across_frames=True)
    except ImportError:
        pass
    try:
        from compression import zstd  # Python 3.14+
        return zstd.ZstdFile(raw)
    except ImportError:
        pass
    return None


def _zstd_available() -> bool:
    try:
        import zstandard  # noqa: F401
        return True
    except ImportError:
        pass
    try:
        from compression import zstd  # noqa: F401
        return True
    except ImportError:
        return False


def extract(src: str, dest: str, progress=None, check=None) -> str:
    """Decompress src into dest. progress(compressed_bytes_read) is called as it goes; check() may raise to cancel."""
    kind = compression_of(src)
    part = dest + ".part"
    cb = progress or (lambda n: None)
    try:
        if kind == "zip":
            with zipfile.ZipFile(src) as z:
                members = [i for i in z.infolist() if not i.is_dir()]
                imgs = [i for i in members if re.search(r"\.(iso|img|bin|raw)$", i.filename, re.I)] or members
                if not imgs:
                    raise RuntimeError("The zip file is empty.")
                big = max(imgs, key=lambda i: i.file_size)
                done = 0
                with z.open(big) as r, open(part, "wb") as w:
                    while True:
                        if check:
                            check()
                        b = r.read(4 * 1024 * 1024)
                        if not b:
                            break
                        w.write(b)
                        done += len(b)
                        cb(int(done * (big.compress_size / max(1, big.file_size))))
        elif kind == "zstd" and not _zstd_available():
            exe = shutil.which("zstd")
            if not exe:
                raise RuntimeError("This image is zstd-compressed and no zstd decoder is available. "
                                   "Install 'zstd' and try again.")
            subprocess.run([exe, "-d", "-f", "-q", src, "-o", part], check=True)
        else:
            with open(src, "rb") as raw0:
                raw = _Counting(raw0, cb)
                if kind == "xz":
                    r = lzma.open(raw)
                elif kind == "gzip":
                    r = gzip.open(raw)
                elif kind == "bzip2":
                    r = bz2.open(raw)
                elif kind == "zstd":
                    r = _zstd_reader(raw)
                else:
                    raise RuntimeError("Unknown compression: " + src)
                with r, open(part, "wb") as w:
                    while True:
                        if check:
                            check()
                        b = r.read(4 * 1024 * 1024)
                        if not b:
                            break
                        w.write(b)
    except OSError as e:
        _rm(part)
        if getattr(e, "errno", None) == 28:
            raise RuntimeError("Not enough free disk space to unpack the image.") from e
        raise RuntimeError(f"Couldn't unpack the image ({e}). The download may be damaged; try again.") from e
    except BaseException:
        _rm(part)
        raise
    os.replace(part, dest)
    return dest


def _rm(p):
    try:
        os.remove(p)
    except OSError:
        pass
