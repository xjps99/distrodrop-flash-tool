# SPDX-License-Identifier: GPL-3.0-or-later
"""DistroWatch scraper.

* ranking()      – the popularity table (rank, slug, name, hits/day)
* all_distros()  – every distribution in DistroWatch's selector, merged with ranking
* details(slug)  – facts parsed from table.php?distribution=<slug>
* Indexer        – polite background crawl that enriches the list with
                   based-on / desktop / category so the UI can filter.

Everything is cached on disk; if DistroWatch is unreachable we fall back to a
built-in catalog of popular distributions so the app keeps working.
"""
from __future__ import annotations

import concurrent.futures as cf
import json
import re
import sys
import threading
import time

import os
import urllib.error

from . import datasource
from .util import Cache, _open, app_dir, http_text, links_in, log, strip_tags

BASE = "https://distrowatch.com/"
cache = Cache("distrowatch")
LAST_ERROR: dict = {"msg": None}


def _err(where: str, e: Exception):
    msg = f"{type(e).__name__}: {getattr(e, 'reason', None) or e}"
    LAST_ERROR["msg"] = msg
    log(where, "failed:", msg)
DAY = 86400

# Fallback catalog (slug, name, based_on, desktop, category)
FALLBACK = [
    ("cachyos", "CachyOS", "Arch", "KDE Plasma, GNOME, Xfce", "Desktop, Gaming"),
    ("mint", "Linux Mint", "Debian, Ubuntu", "Cinnamon, MATE, Xfce", "Beginners, Desktop"),
    ("mx", "MX Linux", "Debian", "Xfce, KDE Plasma, Fluxbox", "Desktop, Old Computers"),
    ("endeavour", "EndeavourOS", "Arch", "KDE Plasma", "Desktop"),
    ("debian", "Debian", "Independent", "GNOME, KDE Plasma, Xfce, Cinnamon, MATE, LXQt", "Server, Desktop, Live Medium"),
    ("popos", "Pop!_OS", "Ubuntu", "COSMIC", "Desktop, Gaming"),
    ("ubuntu", "Ubuntu", "Debian", "GNOME", "Beginners, Desktop, Server"),
    ("fedora", "Fedora", "Independent", "GNOME, KDE Plasma, Xfce, Cinnamon, LXQt", "Desktop, Server"),
    ("manjaro", "Manjaro", "Arch", "KDE Plasma, GNOME, Xfce", "Beginners, Desktop"),
    ("zorin", "Zorin OS", "Ubuntu", "GNOME", "Beginners, Desktop"),
    ("opensuse", "openSUSE", "Independent", "KDE Plasma, GNOME, Xfce", "Desktop, Server"),
    ("elementary", "elementary OS", "Ubuntu", "Pantheon", "Beginners, Desktop"),
    ("nixos", "NixOS", "Independent", "GNOME, KDE Plasma", "Desktop, Server"),
    ("arch", "Arch Linux", "Independent", "None (DIY)", "Desktop, Server"),
    ("kali", "Kali Linux", "Debian", "Xfce, GNOME, KDE Plasma", "Forensics, Security"),
    ("bazzite", "Bazzite", "Fedora", "KDE Plasma, GNOME", "Desktop, Gaming, Immutable"),
    ("kubuntu", "Kubuntu", "Ubuntu", "KDE Plasma", "Desktop"),
    ("xubuntu", "Xubuntu", "Ubuntu", "Xfce", "Desktop, Old Computers"),
    ("lubuntu", "Lubuntu", "Ubuntu", "LXQt", "Desktop, Old Computers"),
    ("ubuntumate", "Ubuntu MATE", "Ubuntu", "MATE", "Desktop"),
    ("alma", "AlmaLinux", "Fedora, Red Hat", "GNOME", "Server"),
    ("rocky", "Rocky Linux", "Fedora, Red Hat", "GNOME", "Server"),
    ("garuda", "Garuda Linux", "Arch", "KDE Plasma", "Desktop, Gaming"),
    ("antix", "antiX", "Debian", "IceWM, Fluxbox, JWM", "Old Computers, Live Medium"),
    ("solus", "Solus", "Independent", "Budgie, KDE Plasma, GNOME, Xfce", "Desktop"),
    ("void", "Void", "Independent", "Xfce", "Desktop"),
    ("alpine", "Alpine", "Independent", "None", "Server, Embedded"),
    ("tails", "Tails", "Debian", "GNOME", "Privacy, Live Medium"),
    ("gentoo", "Gentoo", "Independent", "None (DIY)", "Source-based"),
    ("slackware", "Slackware", "Independent", "KDE Plasma, Xfce", "Desktop, Server"),
]


def _fallback_list():
    out = []
    for i, (slug, name, based, de, cat) in enumerate(FALLBACK, 1):
        out.append({"slug": slug, "name": name, "rank": i, "hits": None,
                    "based_on": [s.strip() for s in based.split(",")],
                    "desktop": [s.strip() for s in de.split(",")],
                    "category": [s.strip() for s in cat.split(",")],
                    "status": "Active", "fallback": True})
    return out


# --------------------------------------------------------------------------- ranking
def ranking(force: bool = False) -> list[dict]:
    if not force:
        hit = cache.get("ranking", DAY)
        if hit:
            return hit
    try:
        html, _ = http_text(BASE + "dwres.php?resource=popularity")
        rows = []
        seen = set()
        # Rows look like: <th class="phr1">1</th><td class="phr2"><a href="mx">MX Linux</a></td>
        #                 <td class="phr3" title="...">2,143<img ...></td>
        pat = re.compile(
            r'class="phr2"[^>]*>\s*<a[^>]*href="([^"]+)"[^>]*>([^<]+)</a>\s*</td>\s*'
            r'<td[^>]*class="phr3"[^>]*>\s*([\d,]+)', re.I | re.S)
        for m in pat.finditer(html):
            slug = m.group(1).split("=")[-1].strip("/").replace("table.php?distribution=", "")
            if slug in seen:  # page has several time-window tables; keep the first
                continue
            seen.add(slug)
            rows.append({"slug": slug, "name": strip_tags(m.group(2)),
                         "rank": len(rows) + 1, "hits": int(m.group(3).replace(",", ""))})
        if len(rows) < 20:
            raise ValueError(f"ranking parse produced only {len(rows)} rows")
        cache.set("ranking", rows)
        LAST_ERROR["msg"] = None
        return rows
    except Exception as e:  # noqa: BLE001
        _err("ranking", e)
        return cache.get_any("ranking") or []


def selector_list(force: bool = False) -> list[dict]:
    """Every distribution in DistroWatch's 'Select Distribution' drop-down."""
    if not force:
        hit = cache.get("selector", 7 * DAY)
        if hit:
            return hit
    try:
        html, _ = http_text(BASE)
        m = re.search(r'<select[^>]*name="distribution"[^>]*>(.*?)</select>', html, re.I | re.S)
        out = []
        if m:
            for o in re.finditer(r'<option[^>]*value="([^"]+)"[^>]*>([^<]+)', m.group(1), re.I):
                slug, name = o.group(1).strip(), strip_tags(o.group(2))
                if slug and not slug.startswith("-") and name and "select" not in name.lower():
                    out.append({"slug": slug, "name": name})
        if out:
            cache.set("selector", out)
        return out
    except Exception as e:  # noqa: BLE001
        _err("selector", e)
        return cache.get_any("selector") or []


def all_distros() -> tuple[list[dict], bool]:
    """The distro list from DistroDrop's own catalog (bundled, refreshed daily from the data repo).

    Returns (items, current) where current means the catalog is less than 3 weeks old.
    DistroWatch is only contacted if no catalog is available at all.
    """
    snap = catalog()
    if snap:
        items = [dict(i) for i in snap.values() if not is_mobile_only(i)]
        items.sort(key=lambda x: (x.get("rank") is None, x.get("rank") or 0, x["name"].lower()))
        built = datasource.get("catalog.json").get("built", "")
        try:
            current = time.time() - time.mktime(time.strptime(built, "%Y-%m-%d")) < 21 * DAY
        except ValueError:
            current = False
        return items, current
    return _all_distros_live()


def _all_distros_live() -> tuple[list[dict], bool]:
    """Last resort when no catalog exists: scrape DistroWatch's lists."""
    ranked = ranking()
    sel = selector_list()
    snap: dict = {}
    if not ranked and not sel:
        return _fallback_list(), False
    by_slug: dict[str, dict] = {}
    for r in ranked:
        by_slug[r["slug"]] = dict(r)
    for s in sel:
        by_slug.setdefault(s["slug"], {"slug": s["slug"], "name": s["name"], "rank": None, "hits": None})
    # merge cached details so the UI can filter
    for slug, item in by_slug.items():
        for k, v in snap.get(slug, {}).items():
            if k in SUMMARY_KEYS and v:
                item[k] = v
        d = cache.get_any("d2:" + slug)
        if d:
            for k in ("based_on", "desktop", "category", "status", "architecture", "origin", "latest"):
                if d.get(k):
                    item[k] = d[k]
    items = sorted((i for i in by_slug.values() if not is_mobile_only(i)),
                   key=lambda x: (x["rank"] is None, x["rank"] or 0, x["name"].lower()))
    return items, True


# --------------------------------------------------------------------------- bundled catalog
# data/catalog.json is rebuilt weekly by CI (tools/build_catalog.py): name, rank and the card
# summary for every DistroWatch distro, so cards are informative instantly and offline.
SUMMARY_KEYS = ("based_on", "desktop", "category", "status", "latest", "architecture", "origin")
_catalog_cache: tuple[str, dict] = ("", {})


def catalog() -> dict:
    """{slug: item} from the newest catalog (downloaded from the data repo, else bundled)."""
    global _catalog_cache
    d = datasource.get("catalog.json")
    key = d.get("built", "") + str(len(d.get("items", [])))
    if key != _catalog_cache[0]:
        _catalog_cache = (key, {i["slug"]: i for i in d.get("items", []) if i.get("slug")})
    return _catalog_cache[1]


# Phone/tablet operating systems can't be installed from a USB stick, so they're left out of the list.
# Rule: DistroWatch category "Mobile" without "Live Medium" (desktop distros that merely also run on
# phones, e.g. PureOS, keep their live ISOs), plus known phone OSes in case the category is missing.
MOBILE_ONLY = {"murena", "grapheneos", "iode", "calyxos", "ubports", "mobian", "maemoleste",
               "postmarketos", "lineageos", "sailfish", "droidian"}


def is_mobile_only(item: dict) -> bool:
    cats = [c.lower() for c in item.get("category") or []]
    return item.get("slug") in MOBILE_ONLY or ("mobile" in cats and "live medium" not in cats)


def summary(d: dict) -> dict:
    return {k: d[k] for k in SUMMARY_KEYS if d.get(k)}


def summaries(slugs: list[str]) -> dict:
    """Card summaries from the catalog (no network)."""
    snap = catalog()
    return {slug: summary(snap.get(slug, {})) for slug in slugs[:50]}


def _field(html: str, label: str) -> str | None:
    # DistroWatch ends each fact with <br /> (no </li>), so stop at the first line/list boundary
    m = re.search(r"<b>\s*" + re.escape(label) + r"\s*:?\s*</b>\s*:?(.*?)(?=<br\s*/?>|<li\b|</li>|</ul>|<!--)",
                  html, re.I | re.S)
    return strip_tags(m.group(1)) if m else None


def _listfield(html: str, label: str) -> list[str]:
    v = _field(html, label)
    if not v:
        return []
    return [p.strip() for p in re.split(r"[,/]", v) if p.strip() and p.strip() != "-"]


def _row(html: str, label: str) -> str | None:
    m = re.search(r"<th[^>]*>\s*(?:<[^>]+>\s*)*" + re.escape(label) +
                  r"\s*(?:<[^>]+>\s*)*</th>\s*<td[^>]*>(.*?)</td>", html, re.I | re.S)
    return m.group(1) if m else None


def parse_details(slug: str, html: str) -> dict:
    d: dict = {"slug": slug}
    t = re.search(r"<h1[^>]*>(.*?)</h1>", html, re.I | re.S)
    d["name"] = strip_tags(t.group(1)) if t else slug
    d["os_type"] = _field(html, "OS Type")
    d["based_on"] = _listfield(html, "Based on")
    d["origin"] = _field(html, "Origin")
    d["architecture"] = _listfield(html, "Architecture")
    d["desktop"] = _listfield(html, "Desktop")
    d["category"] = _listfield(html, "Category")
    d["status"] = _field(html, "Status")
    pop = _field(html, "Popularity")
    d["popularity"] = pop

    # Description: the longest plain-text run between the facts list and the info table.
    start = html.find("Popularity")
    end = html.find("Home Page", start if start > 0 else 0)
    region = html[start:end] if start > 0 and end > start else html[:20000]
    chunks = [strip_tags(c) for c in re.split(r"<(?:/?ul|/?table|/?div|br|/p|p)[^>]*>", region, flags=re.I)]
    chunks = [c for c in chunks if len(c) > 80 and "Popularity" not in c[:40]]
    d["description"] = max(chunks, key=len) if chunks else ""

    hp = _row(html, "Home Page")
    d["homepage"] = links_in(hp, BASE)[0][0] if hp and links_in(hp, BASE) else None
    dl = _row(html, "Download Mirrors")
    d["mirrors"] = [u for u, _ in links_in(dl, BASE)] if dl else []
    # Some pages list direct ISO links in a "Download" row of the release table
    dl2 = _row(html, "Download")
    if dl2:
        d["mirrors"] += [u for u, _ in links_in(dl2, BASE) if u not in d["mirrors"]]
    # DistroWatch's own pages (torrent archive, search...) list *every* distro's releases: never a mirror
    d["mirrors"] = [u for u in d["mirrors"] if "distrowatch.com" not in u.lower()]

    # Release table: header row "Feature" followed by version columns; then "Release Date"
    feat = re.search(r">\s*Feature\s*</t[hd]>(.*?)</tr>", html, re.I | re.S)
    versions = [strip_tags(c) for c in re.findall(r"<t[hd][^>]*>(.*?)</t[hd]>", feat.group(1), re.S)] if feat else []
    dates_m = re.search(r">\s*Release Date\s*</t[hd]>(.*?)</tr>", html, re.I | re.S)
    dates = [strip_tags(c) for c in re.findall(r"<t[hd][^>]*>(.*?)</t[hd]>", dates_m.group(1), re.S)] if dates_m else []
    d["releases"] = [{"version": v, "date": dates[i] if i < len(dates) else None}
                     for i, v in enumerate(versions) if v and v.lower() != "unstable"][:8]
    d["latest"] = d["releases"][0]["version"] if d["releases"] else None
    return d


def details(slug: str, force: bool = False, live: bool = False) -> dict:
    """Distro details. From the catalog unless live=True (used by the weekly catalog builder)
    or the distro isn't in the catalog yet."""
    if not live and not force:
        snap = catalog().get(slug)
        if snap:
            return {"description": "", "releases": [], **snap, "mirrors": list(snap.get("mirrors") or [])}
    if not force:
        hit = cache.get("d2:" + slug, 3 * DAY)
        if hit:
            return hit
    try:
        html, _ = http_text(BASE + "table.php?distribution=" + slug)
        d = parse_details(slug, html)
        cache.set("d2:" + slug, d)
        return d
    except Exception as e:  # noqa: BLE001
        log("details failed:", slug, e)
        old = cache.get_any("d2:" + slug)
        if old:
            return old
        return offline_details(slug)


def offline_details(slug: str) -> dict:
    """What we know without DistroWatch: the bundled catalog (incl. homepage + mirror links), else the fallback list."""
    snap = catalog().get(slug)
    if snap:
        return {"description": "", "releases": [], **snap, "mirrors": list(snap.get("mirrors") or []), "offline": True}
    for f in _fallback_list():
        if f["slug"] == slug:
            return {**f, "description": "", "mirrors": [], "releases": [], "offline": True}
    return {"slug": slug, "name": slug, "mirrors": [], "releases": [], "offline": True}


# --------------------------------------------------------------------------- logos
_logo_sem = threading.Semaphore(4)       # be polite: at most 4 concurrent fetches
SLUG_RE = re.compile(r"^[a-z0-9_-]{1,40}$")


def logo(slug: str) -> bytes | None:
    """Distro logo from DistroDrop's data repo (cached). DistroWatch itself is not contacted."""
    if not SLUG_RE.match(slug or ""):
        return None
    return datasource.logo(slug)


def logo_from_source(slug: str) -> bytes | None:
    """Fetch a logo from DistroWatch / fatduck.org (used only by the weekly data builder)."""
    if not SLUG_RE.match(slug or ""):
        return None
    d = os.path.join(app_dir(), "logos")
    os.makedirs(d, exist_ok=True)
    path, miss = os.path.join(d, slug + ".png"), os.path.join(d, slug + ".none")
    now = time.time()
    if os.path.exists(path) and now - os.path.getmtime(path) < 30 * DAY:
        with open(path, "rb") as f:
            return f.read()
    if os.path.exists(miss) and now - os.path.getmtime(miss) < 7 * DAY:
        return None
    # Primary: DistroWatch (current). Fallback: fatduck.org's collection (912 logos compiled
    # from DistroWatch in 2020) - useful for older/discontinued distros or if DistroWatch is down.
    sources = [
        (BASE + f"images/icon-large/{slug}.png", BASE),
        (f"https://fatduck.org/images/dl/{slug}.png", "https://fatduck.org/gnulinux/distro-logos.en.html"),
    ]
    not_found = 0
    with _logo_sem:
        for url, referer in sources:
            try:
                with _open(url, headers={"Referer": referer, "Accept": "image/png,image/*",
                                         "Accept-Encoding": "identity"}, timeout=10) as r:
                    data = r.read(512 * 1024)
                if data[:4] == b"\x89PNG":
                    with open(path, "wb") as f:
                        f.write(data)
                    return data
                not_found += 1            # answered, but not a PNG
            except urllib.error.HTTPError as e:
                not_found += e.code in (403, 404, 410)
            except Exception as e:  # noqa: BLE001  (offline, DNS, TLS...) - don't remember as missing
                log("logo fetch failed", url, e)
        if os.path.exists(path):          # stale copy is better than nothing
            with open(path, "rb") as f:
                return f.read()
    if not_found == len(sources):         # every source definitively has no logo
        open(miss, "w").close()
    return None


# --------------------------------------------------------------------------- indexer
class Indexer:
    """Background crawl of distro pages (one request every ~1.5 s, cached 7 days)."""

    def __init__(self):
        self.lock = threading.Lock()
        self.running = False
        self.done = 0
        self.total = 0

    def status(self):
        return {"running": self.running, "done": self.done, "total": self.total}

    def start(self, limit: int = 300):
        with self.lock:
            if self.running:
                return
            self.running = True
        threading.Thread(target=self._run, args=(limit,), daemon=True).start()

    def _run(self, limit):
        try:
            items, online = all_distros()
            if not online:
                return
            todo = [i["slug"] for i in items[:limit] if not cache.get("d2:" + i["slug"], 7 * DAY)]
            self.total, self.done = len(todo), 0
            for slug in todo:
                details(slug, force=True)
                self.done += 1
                time.sleep(1.5)
        finally:
            self.running = False


indexer = Indexer()
