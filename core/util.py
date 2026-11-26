"""Shared helpers: HTTP, caching, paths, formatting."""
from __future__ import annotations

import gzip
import json
import os
import platform
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from html import unescape

UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/126.0 Safari/537.36 DistroDrop/1.0")

OS_NAME = {"Linux": "linux", "Darwin": "macos", "Windows": "windows"}.get(platform.system(), "unknown")


def app_dir() -> str:
    """Per-user data directory for caches and downloaded ISOs."""
    if OS_NAME == "windows":
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~\\AppData\\Local")
    elif OS_NAME == "macos":
        base = os.path.expanduser("~/Library/Application Support")
    else:
        base = os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache")
    path = os.path.join(base, "DistroDrop")
    os.makedirs(path, exist_ok=True)
    return path


def iso_dir() -> str:
    path = os.path.join(app_dir(), "isos")
    os.makedirs(path, exist_ok=True)
    return path


def _ua_for(url: str) -> str:
    # SourceForge serves a countdown web page to browsers but a direct redirect to download tools
    return "Wget/1.21.4" if "sourceforge.net" in url else UA


def _open(url: str, method: str = "GET", headers: dict | None = None, timeout: float = 20):
    h = {"User-Agent": _ua_for(url), "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
         "Accept-Language": "en-US,en;q=0.9", "Accept-Encoding": "gzip"}
    if headers:
        h.update(headers)
    req = urllib.request.Request(url, headers=h, method=method)
    return urllib.request.urlopen(req, timeout=timeout)


def http_get(url: str, timeout: float = 20, max_bytes: int = 8 * 1024 * 1024) -> tuple[bytes, str]:
    """GET a (small) resource. Returns (body, final_url)."""
    with _open(url, timeout=timeout) as r:
        data = r.read(max_bytes)
        if r.headers.get("Content-Encoding") == "gzip":
            data = gzip.decompress(data)
        return data, r.geturl()


def http_text(url: str, timeout: float = 20) -> tuple[str, str]:
    data, final = http_get(url, timeout=timeout)
    for enc in ("utf-8", "latin-1"):
        try:
            return data.decode(enc), final
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", "replace"), final


def http_json(url: str, timeout: float = 20):
    text, _ = http_text(url, timeout=timeout)
    return json.loads(text)


def remote_size(url: str, timeout: float = 12) -> tuple[int | None, str]:
    """Return (size_in_bytes, final_url) using HEAD, falling back to a 1-byte ranged GET."""
    try:
        with _open(url, method="HEAD", headers={"Accept-Encoding": "identity"}, timeout=timeout) as r:
            cl = r.headers.get("Content-Length")
            if cl and int(cl) > 1024 * 1024:
                return int(cl), r.geturl()
    except Exception:
        pass
    try:
        with _open(url, headers={"Range": "bytes=0-0", "Accept-Encoding": "identity"}, timeout=timeout) as r:
            cr = r.headers.get("Content-Range", "")
            m = re.search(r"/(\d+)", cr)
            if m:
                return int(m.group(1)), r.geturl()
            cl = r.headers.get("Content-Length")
            if cl and int(cl) > 1024 * 1024:
                return int(cl), r.geturl()
    except Exception:
        pass
    return None, url


class Cache:
    """Tiny JSON-on-disk cache with per-key TTL."""

    def __init__(self, name: str):
        self.path = os.path.join(app_dir(), f"{name}.json")
        self.lock = threading.Lock()
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                self.data = json.load(f)
        except Exception:
            self.data = {}

    def get(self, key: str, ttl: float):
        with self.lock:
            item = self.data.get(key)
            if item and time.time() - item.get("t", 0) < ttl:
                return item.get("v")
        return None

    def get_any(self, key: str):
        with self.lock:
            item = self.data.get(key)
            return item.get("v") if item else None

    def set(self, key: str, value):
        with self.lock:
            self.data[key] = {"t": time.time(), "v": value}
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.data, f)
            os.replace(tmp, self.path)


TAG_RE = re.compile(r"<[^>]+>")


def strip_tags(html: str) -> str:
    return re.sub(r"\s+", " ", unescape(TAG_RE.sub(" ", html))).strip()


def links_in(html: str, base: str) -> list[tuple[str, str]]:
    """All <a href> links in a page as (absolute_url, link_text)."""
    out = []
    for m in re.finditer(r'<a\b[^>]*?href\s*=\s*["\']([^"\'#]+)["\'][^>]*>(.*?)</a>', html, re.I | re.S):
        href = unescape(m.group(1).strip())
        if href.startswith(("javascript:", "mailto:")):
            continue
        out.append((urllib.parse.urljoin(base, href), strip_tags(m.group(2))))
    return out


def human(n: float | None) -> str:
    if n is None:
        return "?"
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1000 or unit == "TB":
            return f"{n:.1f} {unit}" if unit not in ("B", "KB") else f"{n:.0f} {unit}"
        n /= 1000.0
    return f"{n:.1f} TB"


def log(*a):
    print("[distrodrop]", *a, file=sys.stderr, flush=True)
