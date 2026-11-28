# SPDX-License-Identifier: GPL-3.0-or-later
"""ISO download links from osinfo-db, the libosinfo community OS database.

osinfo-db (https://gitlab.com/libosinfo/osinfo-db) powers GNOME Boxes and virt-manager.
Each OS release lists install media (ISO URL, architecture, variant), release / EOL dates
and minimum resources. The data is licensed GPL-2.0-or-later.

We download the latest release tarball from GitLab, reduce it to a compact JSON index
keyed by DistroWatch slug, cache it for a week, and fall back to a snapshot bundled
with the app (data/osinfo-index.json) when offline.
"""
from __future__ import annotations

import io
import json
import os
import re
import sys
import tarfile
import threading
import time
import xml.etree.ElementTree as ET
from datetime import date

from .util import app_dir, http_json, log, _open

RELEASES_API = "https://gitlab.com/api/v4/projects/libosinfo%2Fosinfo-db/releases?per_page=5"
REFRESH_SECONDS = 7 * 86400

# osinfo <distro> value -> DistroWatch slug (only where they differ)
DISTRO_TO_SLUG = {
    "archlinux": "arch", "almalinux": "alma", "alpinelinux": "alpine", "voidlinux": "void",
    "rhel": "redhat", "dragonfly": "dragonflybsd", "guix": "guixsd", "altlinux": "alt",
    "endless": "endless", "sles": "sle", "sled": "sle", "opensuse": "opensuse",
    "popos": "popos", "silverblue": "fedora", "elementary": "elementary",
    "eurolinux": "eurolinux", "openeuler": "openeuler", "anolis": "anolis",
}

_BASE = getattr(sys, "_MEIPASS", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SNAPSHOT = os.path.join(_BASE, "data", "osinfo-index.json")
CACHE = os.path.join(app_dir(), "osinfo-index.json")

_lock = threading.Lock()
_index: dict | None = None
_refreshing = False


# --------------------------------------------------------------------------- building
def _text(el, tag):
    """First child text without an xml:lang attribute (osinfo also ships translations)."""
    for c in el.findall(tag):
        if not any(k.endswith("lang") for k in c.attrib):
            return (c.text or "").strip()
    c = el.find(tag)
    return (c.text or "").strip() if c is not None else ""


def parse_os_xml(data: bytes) -> list[dict]:
    out = []
    root = ET.fromstring(data)
    for osel in root.iter("os"):
        distro = _text(osel, "distro")
        if not distro:
            continue
        variants = {v.get("id"): _text(v, "name") for v in osel.findall("variant") if v.get("id")}
        media = []
        for m in osel.findall("media"):
            url = _text(m, "url")
            if not url or not re.search(r"\.iso(\?|$)", url, re.I):
                continue
            vids = [v.get("id") for v in m.findall("variant") if v.get("id")]
            media.append({"arch": m.get("arch") or "x86_64", "url": url,
                          "live": m.get("live") == "true", "variant": vids[0] if vids else None})
        if not media:
            continue
        min_ram = None
        for res in osel.findall("resources"):
            if res.get("arch") in ("all", "x86_64", None):
                mn = res.find("minimum/ram")
                if mn is not None and (mn.text or "").strip().isdigit():
                    min_ram = int(mn.text.strip())
                    break
        out.append({
            "id": osel.get("id"), "distro": distro, "name": _text(osel, "name"),
            "version": _text(osel, "version"), "release": _text(osel, "release-date"),
            "eol": _text(osel, "eol-date"), "variants": variants, "media": media, "min_ram": min_ram,
        })
    return out


def build_index_from_tarball(blob: bytes, version: str) -> dict:
    by_slug: dict[str, list] = {}
    n = 0
    with tarfile.open(fileobj=io.BytesIO(blob), mode="r:*") as tf:
        for member in tf:
            if not member.isfile() or not member.name.endswith(".xml") or "/os/" not in member.name:
                continue
            try:
                entries = parse_os_xml(tf.extractfile(member).read())
            except ET.ParseError as e:
                log("osinfo parse error", member.name, e)
                continue
            for e in entries:
                slug = DISTRO_TO_SLUG.get(e["distro"], e["distro"])
                by_slug.setdefault(slug, []).append(e)
                n += 1
    return {"version": version, "built": time.time(), "count": n, "distros": by_slug}


def fetch_latest() -> dict:
    """Download and index the newest osinfo-db release from GitLab."""
    releases = http_json(RELEASES_API, timeout=20)
    for rel in releases:
        for link in rel.get("assets", {}).get("links", []):
            if re.fullmatch(r"osinfo-db-\d{8}\.tar\.xz", link.get("name", "")):
                url = link.get("direct_asset_url") or link.get("url")
                with _open(url, headers={"Accept-Encoding": "identity"}, timeout=60) as r:
                    blob = r.read(64 * 1024 * 1024)
                return build_index_from_tarball(blob, rel.get("tag_name", "?"))
    raise RuntimeError("no osinfo-db tarball found in GitLab releases")


# --------------------------------------------------------------------------- loading
def _load(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def _refresh_bg():
    global _index, _refreshing
    try:
        idx = fetch_latest()
        tmp = CACHE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(idx, f)
        os.replace(tmp, CACHE)
        with _lock:
            _index = idx
        log(f"osinfo-db {idx['version']} indexed: {idx['count']} OS releases")
    except Exception as e:  # noqa: BLE001
        log("osinfo-db refresh failed:", e)
    finally:
        _refreshing = False


def index() -> dict:
    """Current index: cached download if fresh, else bundled snapshot; refreshes in background."""
    global _index, _refreshing
    with _lock:
        if _index is None:
            cached = _load(CACHE)
            snap = _load(SNAPSHOT)
            _index = cached or snap or {"version": None, "distros": {}}
        stale = time.time() - (_index.get("built") or 0) > REFRESH_SECONDS
        if stale and not _refreshing:
            _refreshing = True
            threading.Thread(target=_refresh_bg, daemon=True).start()
        return _index


def has(slug: str) -> bool:
    return bool(index()["distros"].get(slug))


def media_for(slug: str, max_versions: int = 3) -> list[dict]:
    """Supported (not end-of-life) releases for a distro, newest first, flattened to media."""
    today = date.today().isoformat()
    entries = [e for e in index()["distros"].get(slug, [])
               if not (e.get("eol") and e["eol"] < today) and not (e.get("release") and e["release"] > today)]
    entries.sort(key=lambda e: (e.get("release") or "", e.get("version") or ""), reverse=True)
    out = []
    for e in entries[:max_versions]:
        for m in e["media"]:
            label = e["variants"].get(m["variant"]) if m["variant"] else None
            out.append({"url": m["url"], "arch": m["arch"], "version": e.get("version") or "",
                        "edition": label, "live": m["live"], "min_ram": e.get("min_ram"),
                        "eol": e.get("eol"), "os_name": e.get("name")})
    return out


def info() -> dict:
    idx = index()
    return {"version": idx.get("version"), "count": idx.get("count"), "distros": len(idx.get("distros", {}))}
