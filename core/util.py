# SPDX-License-Identifier: GPL-3.0-or-later
"""Shared helpers: HTTP, caching, paths, formatting."""
from __future__ import annotations

import gzip
import json
import os
import platform
import re
import socket
import ssl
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


def settings_path() -> str:
    return os.path.join(app_dir(), "settings.json")


def load_settings() -> dict:
    try:
        with open(settings_path(), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_settings(data: dict) -> None:
    tmp = settings_path() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, settings_path())


def default_iso_dir() -> str:
    return os.path.join(app_dir(), "isos")


def iso_dir() -> str:
    """Where downloaded images go: the folder the user chose, or the app's cache folder.
    Falls back to the default (and says so in the log) if the chosen folder is missing or not writable,
    for example an unplugged external drive."""
    custom = load_settings().get("iso_dir")
    if custom:
        try:
            os.makedirs(custom, exist_ok=True)
            if os.access(custom, os.W_OK):
                return custom
        except OSError:
            pass
        log(f"chosen download folder {custom!r} is unavailable; using the default for now")
    path = default_iso_dir()
    os.makedirs(path, exist_ok=True)
    return path


def iso_dir_status() -> dict:
    st = load_settings()
    custom = st.get("iso_dir") or ""
    cur = iso_dir()
    try:
        import shutil
        free = shutil.disk_usage(cur).free
    except OSError:
        free = 0
    return {"iso_dir": cur, "iso_dir_default": default_iso_dir(), "iso_dir_custom": custom,
            "iso_dir_chosen": bool(st.get("iso_dir_chosen") or custom),
            "iso_dir_unavailable": bool(custom) and os.path.normpath(cur) != os.path.normpath(custom),
            "iso_dir_free": free}


APP_UA = "DistroDrop (+https://github.com/xjps99/distrodrop-data)"


def _ua_for(url: str) -> str:
    # SourceForge serves a countdown web page to browsers but a direct redirect to download tools
    if "sourceforge.net" in url:
        return "Wget/1.21.4"
    # Our own data, GitHub's API and DistroWatch get an honest app name
    if any(h in url for h in ("raw.githubusercontent.com/xjps99", "api.github.com", "distrowatch.com")):
        return APP_UA
    return UA


def open_request(req, timeout: float = 20):
    """urlopen with the app's certificate handling (system bundle / bundled certifi) and IPv4 fallback.
    Every network connection the app makes goes through here or _open()."""
    try:
        return urllib.request.urlopen(req, timeout=timeout, context=_ssl_context())
    except urllib.error.URLError as e:
        reason = getattr(e, "reason", e)
        if isinstance(reason, ssl.SSLCertVerificationError):
            while _switch_ca_bundle():
                log("TLS verify failed; retrying with CA bundle", _CA_STATE["cafile"])
                try:
                    return urllib.request.urlopen(req, timeout=timeout, context=_ssl_context())
                except urllib.error.URLError as e2:
                    if not isinstance(getattr(e2, "reason", e2), ssl.SSLCertVerificationError):
                        raise
            raise RuntimeError("Secure connection failed: this computer's certificate store couldn't be found "
                               f"({reason}). Please report this with your OS version.") from e
        raise


def _open(url: str, method: str = "GET", headers: dict | None = None, timeout: float = 20):
    h = {"User-Agent": _ua_for(url), "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
         "Accept-Language": "en-US,en;q=0.9", "Accept-Encoding": "gzip"}
    if headers:
        h.update(headers)
    req = urllib.request.Request(url, headers=h, method=method)
    try:
        return urllib.request.urlopen(req, timeout=timeout, context=_ssl_context())
    except urllib.error.URLError as e:
        reason = getattr(e, "reason", e)
        if isinstance(reason, ssl.SSLCertVerificationError) and _switch_ca_bundle():
            log("TLS verify failed; retrying with system CA bundle", _CA_STATE["cafile"])
            return urllib.request.urlopen(req, timeout=timeout, context=_ssl_context())
        if isinstance(reason, (socket.timeout, TimeoutError, OSError)) and not _CA_STATE["ipv4"]:
            log("connection failed (", reason, "); retrying over IPv4")
            _force_ipv4()
            return urllib.request.urlopen(req, timeout=timeout, context=_ssl_context())
        raise
    except (socket.timeout, TimeoutError):
        if _CA_STATE["ipv4"]:
            raise
        log("timed out; retrying over IPv4")
        _force_ipv4()
        return urllib.request.urlopen(req, timeout=timeout, context=_ssl_context())


# ---- TLS / network robustness for bundled builds ---------------------------------
# A bundled Python's OpenSSL may look for CA certificates in a path that doesn't exist on
# this distro. Try the default first, then every common system bundle location.
CA_CANDIDATES = [
    "/etc/ssl/certs/ca-certificates.crt",                 # Debian, Ubuntu, Arch, Gentoo
    "/etc/pki/tls/certs/ca-bundle.crt",                   # Fedora, RHEL
    "/etc/ssl/ca-bundle.pem",                             # openSUSE
    "/etc/pki/ca-trust/extracted/pem/tls-ca-bundle.pem",  # Fedora/RHEL (extracted)
    "/etc/ssl/cert.pem",                                  # Alpine, macOS, Arch
    "/usr/local/etc/openssl/cert.pem", "/opt/homebrew/etc/openssl@3/cert.pem",
]
try:                                    # bundled Mozilla CA list: last resort that works on every OS
    import certifi
    CA_CANDIDATES.append(certifi.where())
except Exception:  # noqa: BLE001
    pass
_CA_STATE = {"ctx": None, "cafile": None, "tried": set(), "ipv4": False}


def _ssl_context():
    if _CA_STATE["ctx"] is None:
        ctx = ssl.create_default_context()
        env = os.environ.get("SSL_CERT_FILE")
        # nothing loaded (common for bundled Python on macOS/Windows/odd distros): pick a bundle now.
        # get_ca_certs() can be empty even when a CA *directory* works, so also check the default paths.
        dp = ssl.get_default_verify_paths()
        has_default = (dp.cafile and os.path.isfile(dp.cafile)) or (dp.capath and os.path.isdir(dp.capath))
        if not ctx.get_ca_certs() and not env and not has_default:
            for f in CA_CANDIDATES:
                if os.path.isfile(f):
                    ctx.load_verify_locations(cafile=f)
                    _CA_STATE["cafile"] = f
                    break
        _CA_STATE["ctx"] = ctx
    return _CA_STATE["ctx"]


def _switch_ca_bundle() -> bool:
    for f in CA_CANDIDATES:
        if os.path.isfile(f) and f not in _CA_STATE["tried"]:
            _CA_STATE["tried"].add(f)
            _CA_STATE["ctx"] = ssl.create_default_context(cafile=f)
            _CA_STATE["cafile"] = f
            return True
    return False


def _force_ipv4():
    """Some networks advertise broken IPv6; prefer IPv4 for the rest of the session."""
    _CA_STATE["ipv4"] = True
    orig = socket.getaddrinfo

    def v4_first(host, port, family=0, *a, **k):
        res = orig(host, port, family, *a, **k)
        return sorted(res, key=lambda r: r[0] != socket.AF_INET)
    socket.getaddrinfo = v4_first


def http_get(url: str, timeout: float = 20, max_bytes: int = 8 * 1024 * 1024,
             headers: dict | None = None) -> tuple[bytes, str]:
    """GET a (small) resource. Returns (body, final_url)."""
    with _open(url, timeout=timeout, headers=headers) as r:
        data = r.read(max_bytes)
        if r.headers.get("Content-Encoding") == "gzip":
            data = gzip.decompress(data)
        return data, r.geturl()


def http_text(url: str, timeout: float = 20, headers: dict | None = None) -> tuple[str, str]:
    data, final = http_get(url, timeout=timeout, headers=headers)
    for enc in ("utf-8", "latin-1"):
        try:
            return data.decode(enc), final
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", "replace"), final


def http_json(url: str, timeout: float = 20, headers: dict | None = None):
    text, _ = http_text(url, timeout=timeout, headers=headers)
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


_LOG_LOCK = threading.Lock()


def log_path() -> str:
    return os.path.join(app_dir(), "distrodrop.log")


def log(*a):
    line = time.strftime("%Y-%m-%d %H:%M:%S ") + " ".join(str(x) for x in a)
    print("[distrodrop]", line, file=sys.stderr, flush=True)
    try:
        with _LOG_LOCK:
            p = log_path()
            if os.path.exists(p) and os.path.getsize(p) > 1_000_000:
                os.replace(p, p + ".old")
            with open(p, "a", encoding="utf-8") as f:
                f.write(line + "\n")
    except OSError:
        pass
