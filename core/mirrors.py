# SPDX-License-Identifier: GPL-3.0-or-later
"""Mirror handling: known alternate mirrors, speed probes, a quick race before each download,
and a per-computer memory of servers that were slow or failed.

    alternates(url)            -> extra URLs for the same file on well-connected mirrors
    probe(url, size, nbytes)   -> bytes/second for the first nbytes, or None if unusable
    order(urls, size)          -> urls with the fastest first (history + a parallel race of the top 3)
    record(url, ...)           -> remember how a server did
"""
from __future__ import annotations

import concurrent.futures as cf
import json
import os
import re
import threading
import time
import urllib.request

from .util import _ua_for, app_dir, open_request

# --------------------------------------------------------------------------- known mirrors
# Official primaries -> mirrors of the same directory tree. The weekly check downloads a sample from
# each and drops any that are missing, wrong or slow, so an outdated entry here costs nothing.
_ARCH = ["https://mirrors.edge.kernel.org/archlinux/iso/", "https://mirror.rackspace.com/archlinux/iso/",
         "https://mirrors.mit.edu/archlinux/iso/"]
_ARTIX = ["https://mirrors.dotsrc.org/artix-linux/iso/", "https://mirrors.ocf.berkeley.edu/artix-iso/",
          "https://artix.unixpeople.org/iso/"]
_DEBIAN = ["https://mirrors.edge.kernel.org/debian-cd/", "https://mirrors.ocf.berkeley.edu/debian-cd/",
           "https://mirror.cogentco.com/debian-cd/"]
_UBU_REL = ["https://mirrors.edge.kernel.org/ubuntu-releases/", "https://mirrors.mit.edu/ubuntu-releases/",
            "https://mirror.us.leaseweb.net/ubuntu-releases/"]
_UBU_CD = ["https://mirror.us.leaseweb.net/ubuntu-cdimage/", "https://mirrors.dotsrc.org/ubuntu-cd/"]
_KALI = ["https://kali.download/base-images/", "https://mirrors.ocf.berkeley.edu/kali-images/"]
_ALPINE = ["https://mirrors.edge.kernel.org/alpine/", "https://mirrors.ocf.berkeley.edu/alpine/"]
_GENTOO = ["https://mirrors.edge.kernel.org/gentoo/", "https://gentoo.osuosl.org/"]
_MINT = ["https://mirrors.edge.kernel.org/linuxmint/", "https://mirrors.kernel.org/linuxmint/",
         "https://mirror.csclub.uwaterloo.ca/linuxmint/"]

MIRROR_ALTS: dict[str, list[str]] = {
    "https://geo.mirror.pkgbuild.com/iso/": _ARCH,
    "https://download.artixlinux.org/iso/": _ARTIX,
    "https://mirror3.artixlinux.org/iso/": _ARTIX,
    "https://cdimage.debian.org/debian-cd/": _DEBIAN,
    "https://cdimage.debian.org/cdimage/release/": _DEBIAN,
    "http://get.debian.org/cdimage/release/": _DEBIAN,
    "https://get.debian.org/cdimage/release/": _DEBIAN,
    "https://releases.ubuntu.com/": _UBU_REL,
    "https://cdimage.ubuntu.com/": _UBU_CD,
    "https://cdimage.kali.org/": _KALI,
    "https://dl-cdn.alpinelinux.org/alpine/": _ALPINE,
    "https://distfiles.gentoo.org/": _GENTOO,
    "https://mirrors.kernel.org/linuxmint/": _MINT,
}
# SourceForge's own redirector sometimes picks a crawling mirror; these are large, well-connected ones
SF_MIRRORS = ["phoenixnap", "netix", "gigenet", "cfhcable", "pilotfiber", "versaweb"]
SF_RE = re.compile(r"^https?://(?:sourceforge\.net/projects/([\w.-]+)/files/(.+?)/download"
                   r"|downloads\.sourceforge\.net/project/([\w.-]+)/(.+?))(?:\?.*)?$")


def alternates(url: str) -> list[str]:
    for prefix, alts in MIRROR_ALTS.items():
        if url.startswith(prefix):
            return [a + url[len(prefix):] for a in alts]
    m = SF_RE.match(url)
    if m:
        proj, path = m.group(1) or m.group(3), m.group(2) or m.group(4)
        return [f"https://{n}.dl.sourceforge.net/project/{proj}/{path}?viasf=1" for n in SF_MIRRORS]
    return []


def add_alternates(c: dict) -> None:
    """Append known mirrors to a candidate's fallback list (the existing order is kept).
    Skipped for links the weekly check already sampled: it dropped the broken and slow ones."""
    if c.get("mirrors_checked"):
        return
    have = [c["url"]] + list(c.get("alt_urls") or [])
    extra = [u for u in alternates(c["url"]) if u not in have]
    if extra:
        c["alt_urls"] = [u for u in have[1:]] + extra


def host(url: str) -> str:
    return url.split("/")[2].lower() if "//" in url else url


# --------------------------------------------------------------------------- probing
def probe(url: str, size: int | None = None, nbytes: int = 1 << 20, timeout: float = 8,
          deadline: float = 4) -> float | None:
    """Download up to nbytes (stopping after `deadline` seconds) and return bytes/second.
    None if it fails, is a web page, or reports a different file size than expected."""
    req = urllib.request.Request(url, headers={"User-Agent": _ua_for(url), "Accept-Encoding": "identity",
                                               "Range": f"bytes=0-{nbytes - 1}"})
    t0 = time.time()
    try:
        with open_request(req, timeout=timeout) as r:
            if "text/html" in r.headers.get("Content-Type", ""):
                return None
            total = None
            cr = r.headers.get("Content-Range")
            if cr and "/" in cr and cr.split("/")[-1].isdigit():
                total = int(cr.split("/")[-1])
            elif r.status == 200 and r.headers.get("Content-Length"):
                total = int(r.headers["Content-Length"])
            if size and total and total != size:
                return None
            got = 0
            while got < nbytes and time.time() - t0 < deadline:
                chunk = r.read1(65536) if hasattr(r, "read1") else r.read(65536)
                if not chunk:
                    break
                got += len(chunk)
            if got == 0:
                return None
            return got / max(time.time() - t0, 0.05)
    except Exception:  # noqa: BLE001
        return None


# --------------------------------------------------------------------------- per-computer memory
_LOCK = threading.Lock()
STATS_FILE = "mirror-stats.json"
FORGET_AFTER = 30 * 86400   # a bad day for a server is forgiven after a month


def _path() -> str:
    return os.path.join(app_dir(), STATS_FILE)


def _load() -> dict:
    try:
        with open(_path(), encoding="utf-8") as f:
            return json.load(f)
    except Exception:  # noqa: BLE001
        return {}


def record(url: str, speed: float | None = None, slow: bool = False, failed: bool = False) -> None:
    with _LOCK:
        st = _load()
        h = st.setdefault(host(url), {})
        now = time.time()
        if speed:
            h["speed"] = speed if not h.get("speed") else h["speed"] * 0.5 + speed * 0.5
        if slow:
            h["slow"] = h.get("slow", 0) + 1
        if failed:
            h["failed"] = h.get("failed", 0) + 1
        if speed and not slow and not failed:
            h["slow"] = max(0, h.get("slow", 0) - 1)
        h["t"] = now
        try:
            os.makedirs(app_dir(), exist_ok=True)
            tmp = _path() + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(st, f)
            os.replace(tmp, _path())
        except OSError:
            pass


def penalty(url: str, st: dict | None = None) -> int:
    h = (st if st is not None else _load()).get(host(url))
    if not h or time.time() - h.get("t", 0) > FORGET_AFTER:
        return 0
    return 2 * h.get("failed", 0) + h.get("slow", 0)


# --------------------------------------------------------------------------- ordering
def order(urls: list[str], size: int | None = None, race: int = 3, nbytes: int = 1 << 20) -> list[str]:
    """Put servers that let this computer down recently last, then race the top few and
    start with whichever is fastest. Unreachable ones go to the end (they may still work later)."""
    urls = list(dict.fromkeys(urls))
    if len(urls) < 2:
        return urls
    st = _load()
    urls.sort(key=lambda u: penalty(u, st))      # stable: keeps the curated order among equals
    top, rest = urls[:race], urls[race:]
    with cf.ThreadPoolExecutor(max_workers=len(top)) as ex:
        speeds = list(ex.map(lambda u: probe(u, size, nbytes), top))
    ok = sorted([(s, u) for s, u in zip(speeds, top) if s], key=lambda x: -x[0])
    bad = [u for s, u in zip(speeds, top) if not s]
    for s, u in ok:
        record(u, speed=s)
    return [u for _, u in ok] + rest + bad
