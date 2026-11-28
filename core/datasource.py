# SPDX-License-Identifier: GPL-3.0-or-later
"""DistroDrop's own data: the distro catalog, verified download links and reviewed manual sources.

Nothing here talks to DistroWatch. A copy of every file ships inside the app (data/), and a newer
copy is fetched at most once a day from the public data repo, which weekly jobs keep up to date:

    https://github.com/xjps99/distrodrop-data
        catalog.json          every distro: name, rank, summary, description, homepage, mirror links
        links.json            download links verified by the weekly check (+ where they were found)
        manual-sources.json   reviewed "where to look" rules for distros the automatic search misses
        logos/<slug>.png      distro logos
"""
from __future__ import annotations

import json
import re
import os
import sys
import threading
import time

from .util import app_dir, http_get, log

DATA_REPO = "https://github.com/xjps99/distrodrop-data"
DATA_RAW = "https://raw.githubusercontent.com/xjps99/distrodrop-data/main/"
FILES = ("catalog.json", "links.json", "manual-sources.json", "app.json")
REFRESH_EVERY = 24 * 3600
_BASE = getattr(sys, "_MEIPASS", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
BUNDLED = os.path.join(_BASE, "data")

_lock = threading.Lock()
_mem: dict[str, tuple[float, dict]] = {}      # name -> (mtime of the file it came from, data)
_refreshing = False
_status = {"checked": None, "error": None}


def _cache_dir() -> str:
    p = os.path.join(app_dir(), "data")
    os.makedirs(p, exist_ok=True)
    return p


def _load(path: str) -> dict | None:
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def _built(d: dict | None) -> str:
    return (d or {}).get("built") or ""


def get(name: str) -> dict:
    """Newest available copy of a data file (downloaded or bundled). Never blocks on the network."""
    cached, bundled = os.path.join(_cache_dir(), name), os.path.join(BUNDLED, name)
    with _lock:
        best = None
        for p in (cached, bundled):
            try:
                mt = os.path.getmtime(p)
            except OSError:
                continue
            hit = _mem.get(p)
            d = hit[1] if hit and hit[0] == mt else _load(p)
            if d is None:
                continue
            _mem[p] = (mt, d)
            if best is None or _built(d) > _built(best):
                best = d
    refresh_soon()
    return best or {}


def refresh_soon(force: bool = False):
    """Fetch newer data files in the background (at most once a day)."""
    global _refreshing
    stamp = os.path.join(_cache_dir(), ".checked")
    try:
        fresh = time.time() - os.path.getmtime(stamp) < REFRESH_EVERY
    except OSError:
        fresh = False
    if (fresh and not force) or _refreshing:
        return
    _refreshing = True
    threading.Thread(target=_refresh, args=(stamp,), daemon=True).start()


def _refresh(stamp: str):
    global _refreshing
    try:
        for name in FILES:
            try:
                body, _ = http_get(DATA_RAW + name, timeout=20, max_bytes=40 * 1024 * 1024)
                d = json.loads(body)
                if not isinstance(d, dict) or not _built(d):
                    raise ValueError("not a DistroDrop data file")
                dest = os.path.join(_cache_dir(), name)
                with open(dest + ".part", "wb") as f:
                    f.write(body)
                os.replace(dest + ".part", dest)
            except Exception as e:  # noqa: BLE001
                _status["error"] = f"{name}: {e}"
                log("data refresh failed:", name, e)
        _status["checked"] = time.strftime("%Y-%m-%d %H:%M")
        with open(stamp, "w") as f:
            f.write(_status["checked"])
    finally:
        _refreshing = False


def logo(slug: str) -> bytes | None:
    """Logo bundled with the app, else from the data repo (cached on disk for 30 days, misses for 1)."""
    bundled = os.path.join(BUNDLED, "logos", slug + ".png")
    if os.path.isfile(bundled):
        with open(bundled, "rb") as fh:
            return fh.read()
    d = os.path.join(_cache_dir(), "logos")
    os.makedirs(d, exist_ok=True)
    p, miss = os.path.join(d, slug + ".png"), os.path.join(d, slug + ".none")
    for f, ttl in ((p, 30 * 86400), (miss, 86400)):
        try:
            if time.time() - os.path.getmtime(f) < ttl:
                if f == miss:
                    return None
                with open(p, "rb") as fh:
                    return fh.read()
        except OSError:
            pass
    try:
        body, _ = http_get(DATA_RAW + "logos/" + slug + ".png", timeout=10, max_bytes=512 * 1024)
        if body[:8] == b"\x89PNG\r\n\x1a\n":
            with open(p, "wb") as fh:
                fh.write(body)
            return body
    except Exception:
        pass
    open(miss, "w").close()
    return None


def donate_url() -> str:
    """Donation page from app.json in the data repo (changeable without a new release). Empty = hide the button."""
    u = str(get("app.json").get("donate_url") or "").strip()
    return u if re.match(r"^https://[^\s\"'<>]+$", u) else ""


def info() -> dict:
    cat, links = get("catalog.json"), get("links.json")
    return {"catalog": _built(cat), "links": _built(links), "distros": len(cat.get("items", [])),
            "checked": _status["checked"], "error": _status["error"], "repo": DATA_REPO}
