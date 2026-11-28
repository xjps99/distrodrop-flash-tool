"""Turn a distribution into a list of downloadable ISO images.

Strategy
1. A curated resolver for popular distros that knows where the official images
   live (directory indexes / JSON APIs) – fast and reliable.
2. Otherwise a generic crawler: start from DistroWatch's "Download Mirrors"
   and the project homepage, follow download-looking links two levels deep and
   collect every *.iso it finds.

Each candidate: {url, filename, version, edition, arch, size, sha256?, checksum_url?, source}
"""
from __future__ import annotations

import concurrent.futures as cf
import json
import os
import re
import time
import urllib.parse

from . import datasource, osinfo, scraper
from .hardware import norm_arch
from .util import http_json, http_text, links_in, log, remote_size, strip_tags

from .compress import IMAGE_RE as ISO_RE, compression_of  # disk images, plain or compressed  # noqa: E402
DESKTOPS = ["cosmic", "plasma", "kde", "gnome", "xfce", "cinnamon", "mate", "lxqt", "lxde", "budgie",
            "pantheon", "i3", "sway", "hyprland", "fluxbox", "icewm", "jwm", "enlightenment", "deepin"]
KINDS = ["netinst", "netinstall", "server", "live-server", "minimal", "dvd", "everything", "boot",
         "workstation", "live", "desktop", "nvidia", "offline", "full", "core", "handheld", "deck"]


# --------------------------------------------------------------------------- helpers
def guess_arch(name: str) -> str:
    n = name.lower()
    if re.search(r"aarch64|arm64|asahi|rpi\d?|raspi|raspberry|odroid|orangepi|rockpi|rock-?\d|pinebook|pinephone|radxa|bananapi|rk3[0-9]{3}|bcm27[0-9]{2}|amlogic|meson|allwinner|sun[0-9]+i|odin|gameforce|anbernic|rg[0-9]{2,3}|s9[0-9]{2}|h[67]00|jh71[0-9]{2}", n):
        return "aarch64"
    if re.search(r"x86[_-]64|amd64|\bx64\b|64bit|64-bit|-64\.iso|_64\.iso", n):
        return "x86_64"
    if re.search(r"i[3-6]86|32bit|32-bit|\bx86\b", n):
        return "i686"
    if re.search(r"armhf|armv7", n):
        return "armhf"
    if "riscv" in n:
        return "riscv64"
    return "x86_64"  # overwhelmingly the default when unlabeled


def guess_edition(name: str) -> str:
    n = name.lower()
    parts = [d for d in DESKTOPS if re.search(r"(?<![a-z])" + d + r"(?![a-z])", n)]
    parts += [k for k in KINDS if re.search(r"(?<![a-z])" + re.escape(k) + r"(?![a-z])", n)]
    nice = {"kde": "KDE", "plasma": "KDE Plasma", "gnome": "GNOME", "xfce": "Xfce", "lxqt": "LXQt",
            "lxde": "LXDE", "mate": "MATE", "cosmic": "COSMIC", "nvidia": "NVIDIA", "dvd": "DVD",
            "netinst": "Net installer", "netinstall": "Net installer", "live-server": "Server"}
    seen, out = set(), []
    for p in parts:
        label = nice.get(p, p.capitalize())
        if label.lower() not in seen:
            seen.add(label.lower())
            out.append(label)
    return " · ".join(out) or "Standard"


def guess_version(name: str) -> str:
    m = re.search(r"(?<![\d.])(\d{1,4}(?:\.\d+){1,3})(?![\d])", name)
    if m:
        return m.group(1)
    m = re.search(r"(20\d{6})", name) or re.search(r"[-_](\d{6})(?=[-_.])", name)
    return m.group(1) if m else ""


def vkey(v: str):
    return [int(x) if x.isdigit() else 0 for x in re.split(r"[.\-]", v or "0")]


def cand(url: str, source: str, **kw) -> dict:
    fn = urllib.parse.unquote(urllib.parse.urlparse(url).path.rstrip("/").split("/")[-1])
    if fn.lower() == "download":  # sourceforge style .../file.iso/download
        fn = urllib.parse.unquote(urllib.parse.urlparse(url).path.rstrip("/").split("/")[-2])
    c = {"url": url, "filename": fn, "version": guess_version(fn), "edition": guess_edition(fn),
         "arch": guess_arch(fn), "size": None, "sha256": None, "checksum_url": None, "source": source}
    c.update({k: v for k, v in kw.items() if v is not None})
    c.setdefault("compression", compression_of(c["filename"]))
    return c


def isos_in_index(url: str, timeout: float = 15) -> list[str]:
    try:
        html, final = http_text(url, timeout=timeout)
    except Exception as e:  # noqa: BLE001
        log("index fetch failed", url, e)
        return []
    out = []
    for u, _ in links_in(html, final if final.endswith("/") else final + ("/" if not ISO_RE.search(final) else "")):
        if ISO_RE.search(u) and not re.search(r"\.(torrent|sig|asc|sha\d*|md5|zsync|magnet)(?:$|\?)", u, re.I):
            out.append(u)
    return list(dict.fromkeys(out))


def subdirs(url: str, pattern: str) -> list[str]:
    """Version-like sub-directory names in an index page."""
    try:
        html, _ = http_text(url)
    except Exception:
        return []
    names = re.findall(r'href="(' + pattern + r')/?"', html)
    return sorted(dict.fromkeys(n.strip("/") for n in names), key=vkey, reverse=True)


# --------------------------------------------------------------------------- curated
def r_ubuntu(_d):
    out = []
    vers = subdirs("https://releases.ubuntu.com/", r"\d\d\.\d\d(?:\.\d+)?")
    # newest point release of the 3 newest series
    series = {}
    for v in vers:
        s = ".".join(v.split(".")[:2])
        series.setdefault(s, v)
    for s in sorted(series, key=vkey, reverse=True)[:3]:
        base = f"https://releases.ubuntu.com/{series[s]}/"
        for u in isos_in_index(base):
            out.append(cand(u, "releases.ubuntu.com", checksum_url=base + "SHA256SUMS"))
    # ARM64 desktop/server images live on cdimage
    if series:
        s = sorted(series, key=vkey, reverse=True)[0]
        base = f"https://cdimage.ubuntu.com/releases/{s}/release/"
        for u in isos_in_index(base):
            if "arm64" in u:
                out.append(cand(u, "cdimage.ubuntu.com", checksum_url=base + "SHA256SUMS"))
    return out


def r_flavor(flavor):
    def f(_d):
        out = []
        vers = subdirs(f"https://cdimage.ubuntu.com/{flavor}/releases/", r"\d\d\.\d\d(?:\.\d+)?")
        for v in vers[:2]:
            base = f"https://cdimage.ubuntu.com/{flavor}/releases/{v}/release/"
            for u in isos_in_index(base):
                out.append(cand(u, "cdimage.ubuntu.com", checksum_url=base + "SHA256SUMS"))
        return out
    return f


def r_fedora(_d):
    data = http_json("https://fedoraproject.org/releases.json")
    out = []
    for e in data:
        link = e.get("link", "")
        if not link.lower().endswith(".iso"):
            continue
        ed = e.get("subvariant") or e.get("variant") or "Standard"
        if "netinst" in link.lower():
            ed += " · Net installer"
        if re.search(r"beta|rc", str(e.get("version", "")), re.I):
            ed += " · Pre-release"
        out.append(cand(link, "fedoraproject.org", version=str(e.get("version")), edition=ed,
                        arch=norm_arch(e.get("arch", "")), size=int(e["size"]) if e.get("size") else None,
                        sha256=e.get("sha256")))
    # keep only the two newest versions
    vs = sorted({c["version"] for c in out if c["version"].isdigit()}, key=int, reverse=True)[:2]
    return [c for c in out if c["version"] in vs or not c["version"].isdigit()]


def r_debian(_d):
    out = []
    for arch in ("amd64", "arm64"):
        base = f"https://cdimage.debian.org/debian-cd/current/{arch}/iso-cd/"
        for u in isos_in_index(base):
            out.append(cand(u, "cdimage.debian.org", checksum_url=base + "SHA256SUMS"))
    base = "https://cdimage.debian.org/debian-cd/current-live/amd64/iso-hybrid/"
    for u in isos_in_index(base):
        out.append(cand(u, "cdimage.debian.org", checksum_url=base + "SHA256SUMS"))
    return out


def r_mint(_d):
    out = []
    root = "https://mirrors.edge.kernel.org/linuxmint/stable/"
    for v in subdirs(root, r"\d+(?:\.\d+)?")[:2]:
        base = root + v + "/"
        for u in isos_in_index(base):
            out.append(cand(u, "linuxmint mirror", checksum_url=base + "sha256sum.txt"))
    base = "https://mirrors.edge.kernel.org/linuxmint/debian/"
    for u in isos_in_index(base):
        out.append(cand(u, "linuxmint mirror (LMDE)", checksum_url=base + "sha256sum.txt"))
    return out


def r_arch(_d):
    base = "https://geo.mirror.pkgbuild.com/iso/latest/"
    return [cand(u, "archlinux.org", checksum_url=base + "sha256sums.txt", edition="Live installer")
            for u in isos_in_index(base) if "bootstrap" not in u]


def r_popos(_d):
    out = []
    for ver in ("24.04", "22.04"):
        for flavor in ("intel", "nvidia"):
            for arch in ("amd64", "arm64"):
                try:
                    j = http_json(f"https://api.pop-os.org/builds/{ver}/{flavor}?arch={arch}", timeout=10)
                except Exception:
                    continue
                if j.get("url"):
                    out.append(cand(j["url"], "api.pop-os.org", version=ver,
                                    edition="NVIDIA" if flavor == "nvidia" else "Intel / AMD",
                                    arch=norm_arch(arch), size=j.get("size"), sha256=j.get("sha_sum")))
    return out


def r_opensuse(_d):
    out = []
    base = "https://download.opensuse.org/tumbleweed/iso/"
    for name, ed in (("openSUSE-Tumbleweed-DVD-x86_64-Current.iso", "Tumbleweed · DVD"),
                     ("openSUSE-Tumbleweed-NET-x86_64-Current.iso", "Tumbleweed · Net installer"),
                     ("openSUSE-Tumbleweed-KDE-Live-x86_64-Current.iso", "Tumbleweed · KDE Live"),
                     ("openSUSE-Tumbleweed-GNOME-Live-x86_64-Current.iso", "Tumbleweed · GNOME Live")):
        out.append(cand(base + name, "download.opensuse.org", version="Rolling", edition=ed,
                        checksum_url=base + name + ".sha256"))
    leap_root = "https://download.opensuse.org/distribution/leap/"
    for v in subdirs(leap_root, r"\d+\.\d+")[:1]:
        for sub in ("offline/", "iso/", "installer/iso/"):
            for u in isos_in_index(leap_root + v + "/" + sub):
                out.append(cand(u, "download.opensuse.org", version=v, edition="Leap · " + guess_edition(u),
                                checksum_url=u + ".sha256"))
    return out


def r_kali(_d):
    base = "https://cdimage.kali.org/current/"
    return [cand(u, "cdimage.kali.org", checksum_url=base + "SHA256SUMS") for u in isos_in_index(base)]


def r_rhel_like(root_tmpl, source):
    def f(_d):
        out = []
        root = root_tmpl.split("{v}")[0]
        for v in subdirs(root, r"\d+(?:\.\d+)?")[:3]:
            if "." in v:
                continue
            for arch in ("x86_64", "aarch64"):
                base = root_tmpl.format(v=v, arch=arch)
                for u in isos_in_index(base):
                    out.append(cand(u, source, checksum_url=base + "CHECKSUM"))
            if out:
                break
        return out
    return f


def r_sourceforge(project: str, path: str = "/"):
    """Disk images listed in a SourceForge project's file RSS feed (newest first), with their sizes.

    The feed gives each file's size, so no HEAD request through SourceForge's redirect chain is needed.
    """
    def f(_d):
        out = []
        for p in dict.fromkeys([path, "/"]):
            try:
                xml, _ = http_text(f"https://sourceforge.net/projects/{project}/rss?path={urllib.parse.quote(p)}",
                                   timeout=15)
            except Exception as e:  # noqa: BLE001
                log("sourceforge rss failed", project, e)
                continue
            for item in re.findall(r"<item>(.*?)</item>", xml, re.S):
                m = re.search(r"<link>\s*(https://sourceforge\.net/projects/[^<\s]+?/download)\s*</link>", item)
                if not m or not ISO_RE.search(m.group(1)):
                    continue
                url = m.group(1)
                if re.search(r"\.(torrent|sig|asc|sha\d*|md5|zsync)/download$", url, re.I):
                    continue
                sz = re.search(r'filesize="(\d+)"', item)
                out.append(cand(url, "sourceforge.net", size=int(sz.group(1)) if sz else None))
            if out:
                break
        return out
    return f


SF_PROJECT = re.compile(r"(?:sourceforge\.net/projects/|downloads\.sourceforge\.net/project/|projectname=)([\w.-]+)"
                        r"|//([\w-]+)\.sourceforge\.(?:net|io)", re.I)


def sf_projects(urls) -> list[str]:
    out = []
    for u in urls:
        m = SF_PROJECT.search(u or "")
        if m:
            p = (m.group(1) or m.group(2)).lower()
            if p not in ("www", "sourceforge", "sf") and p not in out:
                out.append(p)
    return out


# ---- B. GitHub releases (the releases page loads its assets with JavaScript, so ask the API)
GH_REPO = re.compile(r"github\.com/([\w.-]+)/([\w.-]+)", re.I)
GH_NOT_OWNERS = {"sponsors", "orgs", "topics", "features", "about", "login", "settings", "marketplace", "apps",
                 "collections", "trending", "explore", "pricing", "site", "security", "enterprise", "users", "join"}


def gh_repos(urls) -> list[str]:
    out = []
    for u in urls:
        m = GH_REPO.search(u or "")
        if not m:
            continue
        owner, repo = m.group(1), re.sub(r"\.git$", "", m.group(2))
        if owner.lower() in GH_NOT_OWNERS or repo.lower() in ("issues", "wiki"):
            continue
        r = f"{owner}/{repo}"
        if r.lower() not in (x.lower() for x in out):
            out.append(r)
    return out


def r_github(repo: str, releases: int = 4):
    """Disk images attached to (or linked from) a GitHub project's latest releases."""
    def f(_d):
        hdr = {"Accept": "application/vnd.github+json"}
        tok = os.environ.get("GITHUB_TOKEN")
        if tok:
            hdr["Authorization"] = "Bearer " + tok
        try:
            rels = http_json(f"https://api.github.com/repos/{repo}/releases?per_page={releases}", timeout=15, headers=hdr)
        except Exception as e:  # noqa: BLE001
            log("github releases failed", repo, e)
            return []
        out = []
        for rel in rels if isinstance(rels, list) else []:
            if rel.get("draft"):
                continue
            pre = bool(rel.get("prerelease"))
            for a in rel.get("assets") or []:
                url = a.get("browser_download_url") or ""
                if not ISO_RE.search(url) or re.search(r"\.(torrent|sig|asc|sha\d*|md5)$", url, re.I):
                    continue
                dg = a.get("digest") or ""
                out.append(cand(url, "github.com/" + repo, size=a.get("size") or None,
                                sha256=dg[7:] if dg.startswith("sha256:") else None,
                                prerelease=pre or None))
            for u in RAW_ISO.findall(rel.get("body") or ""):  # some projects link a CDN from the notes
                out.append(cand(u, urllib.parse.urlparse(u).netloc, prerelease=pre or None))
        return out
    return f


def r_pages(*urls):
    """Distros whose official download page(s) list the ISOs (possibly one level deeper)."""
    def f(d):
        return generic({**d, "mirrors": list(urls)}, budget=25, seeds_only=True)
    return f


# Bazzite builds its download link in JavaScript (bazzite.gg image picker), so the
# crawler sees nothing. Mirror the picker: device type x GPU x desktop -> image name.
BAZZITE_IMAGES = [
    # (image name, desktop, target, gpu)
    ("bazzite", "KDE", "desktop", None),
    ("bazzite-gnome", "GNOME", "desktop", None),
    ("bazzite-nvidia-open", "KDE", "desktop", "nvidia-open"),
    ("bazzite-gnome-nvidia-open", "GNOME", "desktop", "nvidia-open"),
    ("bazzite-nvidia", "KDE", "desktop", "nvidia-legacy"),
    ("bazzite-gnome-nvidia", "GNOME", "desktop", "nvidia-legacy"),
    ("bazzite-deck", "KDE", "deck", None),
    ("bazzite-deck-gnome", "GNOME", "deck", None),
    ("bazzite-deck-nvidia", "KDE", "deck", "nvidia-open"),
    ("bazzite-deck-nvidia-gnome", "GNOME", "deck", "nvidia-open"),
]


def r_bazzite(_d):
    out = []
    for name, de, target, gpu in BAZZITE_IMAGES:
        parts = [de, "Desktop/Laptop" if target == "desktop" else "Handheld/HTPC (Steam Gaming Mode)"]
        if gpu == "nvidia-open":
            parts.append("NVIDIA (RTX / GTX 16xx and newer)")
        elif gpu == "nvidia-legacy":
            parts.append("NVIDIA (GTX 10xx and older)")
        url = f"https://download.bazzite.gg/{name}-stable-live-amd64.iso"
        out.append(cand(url, "download.bazzite.gg", version="stable", arch="x86_64",
                        edition=" · ".join(parts), checksum_url=url + "-CHECKSUM",
                        target=target, gpu=gpu or "any"))
    return out


GARUDA_EDITIONS = [  # codeName from garudalinux.org/editions (the site builds links in JS)
    ("dr460nized", "Dr460nized · KDE Plasma"), ("dr460nized-gaming", "Dr460nized Gaming · KDE Plasma"),
    ("mokka", "Mokka · KDE Plasma"), ("kde-lite", "KDE Lite"), ("gnome", "GNOME"), ("cinnamon", "Cinnamon"),
    ("xfce", "Xfce"), ("hyprland", "Hyprland"), ("sway", "Sway"), ("i3", "i3"),
]


def r_garuda(_d):
    out = []
    for code, ed in GARUDA_EDITIONS:
        url = f"https://iso.builds.garudalinux.org/iso/latest/garuda/{code}/latest.iso"
        out.append(cand(url, "iso.builds.garudalinux.org", filename=f"garuda-{code}-latest.iso",
                        version="Rolling", edition=ed, arch="x86_64", checksum_url=url + ".sha256",
                        featured=code == "dr460nized"))
    return out


def r_gentoo(_d):
    """Gentoo publishes its current ISOs in a signed latest-iso.txt per architecture."""
    out = []
    for arch in ("amd64", "arm64"):
        base = f"https://distfiles.gentoo.org/releases/{arch}/autobuilds/"
        try:
            txt, _ = http_text(base + "latest-iso.txt", timeout=12)
        except Exception as e:  # noqa: BLE001
            log("gentoo latest-iso failed", arch, e)
            continue
        for path, size in re.findall(r"^(\S+\.iso)\s+(\d+)", txt, re.M):
            fn = path.rsplit("/", 1)[-1]
            ed = "Live GUI (KDE Plasma)" if "livegui" in fn else "Minimal installer"
            m = re.search(r"(\d{8})T", fn)
            out.append(cand(base + path, "distfiles.gentoo.org", size=int(size), edition=ed,
                            version=m.group(1) if m else "", checksum_url=base + path + ".sha256",
                            featured="livegui" in fn))
    return out


def r_tails(_d):
    """Tails' own installer metadata; the .img is the officially recommended file for USB sticks."""
    j = http_json("https://tails.net/install/v2/Tails/amd64/stable/latest.json", timeout=12)
    out = []
    for inst in j.get("installations", []):
        for path in inst.get("installation-paths", []):
            for f in path.get("target-files", []):
                kind = path.get("type", "")
                out.append(cand(f["url"], "tails.net", version=inst.get("version", ""), arch="x86_64",
                                edition="USB image (recommended)" if kind == "img" else "ISO (DVD / virtual machine)",
                                size=f.get("size"), sha256=f.get("sha256")))
    return out


def r_steamos(_d):
    """Valve's official SteamOS recovery image (bzip2-compressed raw disk image)."""
    url = "https://steamdeck-images.steamos.cloud/recovery/steamdeck-repair-latest.img.bz2"
    return [cand(url, "steamdeck-images.steamos.cloud", version="latest", arch="x86_64",
                 edition="Steam Deck recovery image", target="deck", featured=True,
                 note="Valve's SteamOS licence (EULA) applies to this image")]


def r_chromeos_flex(_d):
    """ChromeOS Flex: Google's recovery manifest lists the zipped installer image."""
    data = http_json("https://dl.google.com/dl/edgedl/chromeos/recovery/cloudready_recovery2.json", timeout=15)
    entries = data if isinstance(data, list) else data.get("images") or data.get("entries") or []
    out = []
    for e in entries:
        url = e.get("url") or ""
        if not re.search(r"\.zip$", url):
            continue
        chan = (e.get("channel") or "").lower()
        out.append(cand(url, "dl.google.com", version=str(e.get("version") or ""), arch="x86_64",
                        edition="ChromeOS Flex installer" + (f" · {chan.replace('-channel', '')}" if chan else ""),
                        size=int(e["zipfilesize"]) if str(e.get("zipfilesize", "")).isdigit() else None,
                        featured="stable" in chan or not chan))
    return out


CURATED = {
    "ubuntu": r_ubuntu,
    "kubuntu": r_flavor("kubuntu"), "xubuntu": r_flavor("xubuntu"), "lubuntu": r_flavor("lubuntu"),
    "ubuntumate": r_flavor("ubuntu-mate"), "ubuntubudgie": r_flavor("ubuntu-budgie"),
    "ubuntustudio": r_flavor("ubuntustudio"), "edubuntu": r_flavor("edubuntu"),
    "fedora": r_fedora, "debian": r_debian, "mint": r_mint, "arch": r_arch, "popos": r_popos,
    "opensuse": r_opensuse, "kali": r_kali, "bazzite": r_bazzite,
    "garuda": r_garuda, "gentoo": r_gentoo, "tails": r_tails,
    "steamos": r_steamos, "chromeos": r_chromeos_flex,
    "alma": r_rhel_like("https://repo.almalinux.org/almalinux/{v}/isos/{arch}/", "repo.almalinux.org"),
    "rocky": r_rhel_like("https://download.rockylinux.org/pub/rocky/{v}/isos/{arch}/", "rockylinux.org"),
    # SourceForge-hosted
    "mx": r_sourceforge("mx-linux", "/Final"),
    "antix": r_sourceforge("antix-linux", "/Final"),
    # official download pages (ISO links embedded in page data or one page deeper)
    "cachyos": r_pages("https://cachyos.org/download/"),
    "endeavour": r_pages("https://endeavouros.com/download/"),
    "manjaro": r_pages("https://manjaro.org/products/download/x86", "https://manjaro.org/products/download/arm"),
    "zorin": r_pages("https://zorin.com/os/download/"),
}

# Download pages used as extra crawl seeds (also used when DistroWatch can't be reached)
DOWNLOAD_PAGES = {
    "garuda": ["https://garudalinux.org/editions"],
    "nixos": ["https://nixos.org/download/"],
    "solus": ["https://getsol.us/download/"],
    "void": ["https://voidlinux.org/download/"],
    "alpine": ["https://alpinelinux.org/downloads/"],
    "tails": ["https://tails.net/install/download/index.en.html"],
    "gentoo": ["https://www.gentoo.org/downloads/"],
    "bazzite": ["https://bazzite.gg/"],
    "elementary": ["https://elementary.io/"],
    "slackware": ["https://mirrors.slackware.com/slackware/slackware-iso/"],
}


# --------------------------------------------------------------------------- generic crawler
DL_HINT = re.compile(r"download|iso|release|mirror|get|stable|current|latest|edition|\d+\.\d+", re.I)
# Pages that list many different distros' downloads: following them pollutes every result.
AGGREGATORS = re.compile(r"distrowatch\.com|fosstorrents|linuxtracker|osdn\.net/(?:top|directory)|"
                         r"sourceforge\.net/(?:directory|top|$)|sourceforge\.net/projects/[^/]+/(?:reviews|support)|"
                         r"/torrents?/?$|archive\.org/(?:search|details/(?:linux|iso))", re.I)
STOPWORDS = {"linux", "gnu", "os", "the", "project", "edition", "desktop", "live", "server", "distro",
             "distribution", "system", "platform", "lts", "community", "official"}
GENERIC_HOSTS = re.compile(r"sourceforge\.net|github\.com|githubusercontent|gitlab\.com|archive\.org|"
                           r"mega\.nz|drive\.google|mediafire|osdn\.net|codeberg\.org", re.I)


def _reg_domain(url: str) -> str:
    host = urllib.parse.urlparse(url).netloc.lower().split(":")[0]
    parts = host.split(".")
    if len(parts) >= 3 and len(parts[-1]) == 2 and parts[-2] in ("co", "com", "org", "net", "gov", "edu", "ac"):
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def _name_tokens(d: dict) -> set[str]:
    raw = [d.get("slug", ""), d.get("name", "")]
    toks = set()
    for r in raw:
        r = r.lower()
        words = [w for w in re.split(r"[^a-z0-9]+", r) if w]
        joined = "".join(words)
        if joined:
            toks.add(joined)
        toks.update(w for w in words if len(w) >= 3 and w not in STOPWORDS)
    return {t for t in toks if t and t not in STOPWORDS}


def relevant(url: str, d: dict, own_domains: set[str]) -> bool:
    """Does this ISO plausibly belong to distro d? (name in the URL, or hosted on the project's own site)"""
    if _reg_domain(url) in own_domains:
        return True
    norm = re.sub(r"[^a-z0-9]+", "", urllib.parse.unquote(url).lower())
    words = set(re.split(r"[^a-z0-9]+", urllib.parse.unquote(url).lower()))
    for t in _name_tokens(d):
        if len(t) <= 2:
            if t in words:
                return True
        elif t in norm:
            return True
    return False


SKIP = re.compile(r"\.(png|jpe?g|gif|svg|webp|css|js|pdf|zip|xz|gz|torrent|sig|asc|md5|sha\d*|txt|exe|dmg|deb|rpm)(\?|$)"
                  r"|forum|wiki|blog|news|donat|twitter|facebook|reddit|youtube|github\.com/[^/]+/[^/]+/issues"
                  r"|login|signup|privacy|cookie|\?C=|\?O=|^magnet:", re.I)
RAW_ISO = re.compile(r"""https?://[^\s"'<>\\]+?\.(?:iso|img|bin|raw)(?:\.(?:xz|gz|bz2|zst|zip))?(?:/download)?(?=[\s"'<>&?\\]|$)""", re.I)


def isos_in_page(html: str, base: str) -> list[str]:
    """ISO URLs from normal links *and* from data embedded in the page (JSON, attributes, scripts)."""
    out = [u for u, _ in links_in(html, base) if ISO_RE.search(u)]
    text = html.replace("&quot;", '"').replace("&#34;", '"').replace("&amp;", "&").replace("\\/", "/")
    out += RAW_ISO.findall(text)
    return [u for u in dict.fromkeys(out)
            if not re.search(r"\.iso\.(torrent|sig|asc|sha\d*|md5)|^magnet:", u, re.I)]


LISTING = re.compile(r"<title>\s*Index of|Parent Directory|>\s*\.\./\s*<|Bucket Browser|<h1>Index of", re.I)
DIR_GOOD = re.compile(r"iso|install|live|desktop|stable|current|latest|release|final|amd64|x86[_-]?64|\d", re.I)
DIR_BAD = re.compile(r"^(old|archive[sd]?|obsolete|attic|historic|source|src|debug|pool|dists|updates?|torrents?|"
                     r"packages?|repo|testing|unstable|nightly|daily|snapshots?|beta|alpha|rc|dev|tmp|logs?|"
                     r"cauldron|rawhide|sid|factory|tumbleweed-?dev)/?$", re.I)
_MON = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}


def listing_dirs(html: str, base: str) -> list[str]:
    """Sub-directories of an autoindex page, best first (newest / most download-like)."""
    rows = []
    for m in re.finditer(r'<a\s[^>]*href="([^"?#]+/)"[^>]*>(.*?)</a>(?=([^<]{0,80}))', html, re.I | re.S):
        href, text, tail = m.group(1), strip_tags(m.group(2)).strip(), m.group(3)
        if href.startswith(("../", "/")) and not href.startswith(urllib.parse.urlparse(base).path) or href in ("./", "../"):
            continue
        name = href.rstrip("/").split("/")[-1]
        if not name or DIR_BAD.match(name):
            continue
        date = 0
        dm = re.search(r"(\d{1,2})-(\w{3})-(\d{4})", tail) or None
        if dm and dm.group(2).lower() in _MON:
            date = int(dm.group(3)) * 10000 + _MON[dm.group(2).lower()] * 100 + int(dm.group(1))
        else:
            dm = re.search(r"(\d{4})-(\d{2})-(\d{2})", tail)
            if dm:
                date = int(dm.group(1) + dm.group(2) + dm.group(3))
        rows.append((bool(DIR_GOOD.search(name)), date, vkey(re.sub(r"[^\d.]", "", name) or "0"),
                     urllib.parse.urljoin(base, href)))
    rows.sort(key=lambda r: (r[0], r[1], r[2]), reverse=True)
    return list(dict.fromkeys(r[3] for r in rows))


def generic(d: dict, budget: float = 30.0, seeds_only: bool = False) -> list[dict]:
    start = time.time()
    slug = d.get("slug", "")
    seeds = list(DOWNLOAD_PAGES.get(slug, [])) + [u for u in (d.get("mirrors") or []) if u]
    if not seeds_only and d.get("homepage"):
        hp = d["homepage"].rstrip("/")
        seeds += [hp + "/download/", hp + "/downloads/", hp]
    seeds = [u for u in seeds if not AGGREGATORS.search(u)]
    own = {_reg_domain(u) for u in seeds + [d.get("homepage") or ""] if u and not GENERIC_HOSTS.search(u)}
    found: dict[str, dict] = {}
    linked: list[str] = list(seeds)        # every URL seen, to discover SourceForge / GitHub projects
    seen: set[str] = set()
    frontier = [(u, 0) for u in dict.fromkeys(seeds) if not SF_PROJECT.search(u)][:10]
    pages = 0
    while frontier and time.time() - start < budget and pages < 60:
        url, depth = frontier.pop(0)
        if url in seen:
            continue
        seen.add(url)
        if ISO_RE.search(url):
            found.setdefault(url, cand(url, urllib.parse.urlparse(url).netloc))
            continue
        try:
            html, final = http_text(url, timeout=10)
        except Exception:
            continue
        pages += 1
        host = urllib.parse.urlparse(final).netloc
        for u in isos_in_page(html, final):
            found.setdefault(u, cand(u, urllib.parse.urlparse(u).netloc))
        links = links_in(html, final)
        linked += [u for u, _ in links if SF_PROJECT.search(u) or "github.com/" in u]
        if LISTING.search(html) and depth < 5:
            # plain mirror folder: walk down the most promising (newest, download-like) folders first
            if not isos_in_page(html, final):
                frontier[:0] = [(u, depth + 1) for u in listing_dirs(html, final)[:3] if u not in seen]
            continue
        if depth >= 2:
            continue
        for u, text in links:
            if ISO_RE.search(u) or SKIP.search(u) or AGGREGATORS.search(u) or u in seen or SF_PROJECT.search(u):
                continue
            if DL_HINT.search(u.split(host, 1)[-1]) or DL_HINT.search(text or ""):
                uh = urllib.parse.urlparse(u).netloc
                if uh == host or re.search(r"sourceforge|osdn|mirror|cdimage|download|iso|files", uh, re.I):
                    frontier.append((u.split("#")[0], depth + 1))
        if len(found) >= 120:
            break
    # SourceForge-hosted files: use the project feed (has file sizes) instead of scraped links
    sf = sf_projects(linked + list(found))
    sf = [p for p in sf if p == slug or any(t in p.replace("-", "") for t in _name_tokens(d))] or sf[:1]
    for p in sf[:3]:
        feed = r_sourceforge(p)(d)
        if feed:
            for k in [k for k in found if "sourceforge.net" in k]:
                found.pop(k)
            for c in feed:
                found.setdefault(c["url"], c)
    for k in [k for k in found if "mirror_choices" in k]:  # SourceForge mirror-picker pages, not files
        found.pop(k)
    # GitHub projects: assets come from the API
    gh = gh_repos(linked)
    gh = [r for r in gh if any(t in r.lower().replace("-", "") for t in _name_tokens(d))] or []
    for r in gh[:2]:
        for c in r_github(r)(d):
            found.setdefault(c["url"], c)
    kept = [c for c in found.values() if relevant(c["url"], d, own | {"github.com"} if gh else own)]
    if len(kept) < len(found):
        log(f"crawl {slug}: dropped {len(found) - len(kept)} ISO links that don't belong to this distro")
    return kept


# --------------------------------------------------------------------------- public
def _host_rank(url: str) -> int:
    h = urllib.parse.urlparse(url).netloc.lower()
    if "kernel.org" in h or re.match(r"(iso|download|downloads|cdimage|releases)\.", h):
        return 0          # kernel.org or the project's own download host
    if "sourceforge.net" in h or "github" in h or "cdn" in h:
        return 1
    if re.search(r"\.(edu|com|org|net|us|ca|io)$", h):
        return 2          # typically fast from North America / globally
    if re.search(r"\.(cn|ru|in|za|kr|jp|tw|vn|id|br)$", h):
        return 4          # far-away regional mirrors last
    return 3


def _dedupe(cands: list[dict]) -> list[dict]:
    """Collapse the same file offered by many mirrors; keep the best URL first, the rest as fallbacks."""
    groups: dict[tuple, list[dict]] = {}
    for c in cands:
        groups.setdefault((c["filename"].lower(), c["arch"]), []).append(c)
    out = []
    for group in groups.values():
        group.sort(key=lambda c: _host_rank(c["url"]))
        best = dict(group[0])
        best["alt_urls"] = [c["url"] for c in group[1:6]]
        out.append(best)
    return out


def _sizes(cands: list[dict]):
    todo = [c for c in cands if not c.get("size")]

    def probe(c):
        for u in [c["url"]] + c.get("alt_urls", []):
            size, final = remote_size(u)
            if size:
                return u, size, final
        return c["url"], None, None

    with cf.ThreadPoolExecutor(max_workers=8) as ex:
        for c, (u, size, final) in zip(todo, ex.map(probe, todo)):
            if u != c["url"]:  # first mirror was dead; promote the working one
                c["alt_urls"] = [c["url"]] + [a for a in c.get("alt_urls", []) if a != u]
                c["url"] = u
            c["size"] = size
            if final and final != u and ISO_RE.search(final):
                c["final_url"] = final


def _osinfo_cands(slug: str) -> list[dict]:
    out = []
    for m in osinfo.media_for(slug):
        c = cand(m["url"], "osinfo-db", version=m["version"] or None, arch=m["arch"])
        ed = m["edition"] or c["edition"]
        if m["edition"]:
            # "Ubuntu Desktop 26.04 LTS" -> "Desktop" style: drop distro name and version noise
            short = re.sub(r"\b(" + re.escape(m["version"]) + r"|LTS)\b", "", ed).strip()
            words = short.split()
            if len(words) > 1 and m["os_name"] and words[0].lower() in m["os_name"].lower():
                short = " ".join(words[1:])
            ed = (short or ed) + (" · LTS" if "LTS" in m["edition"] else "")
        c["edition"] = ed
        c["min_ram"] = m["min_ram"]
        c["eol"] = m["eol"]
        out.append(c)
    return out


# --------------------------------------------------------------------------- sources: saved, verified, reviewed
USER_SOURCES = "user-sources.json"
FRESH_SEARCH = False   # the weekly check sets this: search from scratch instead of re-checking saved links
RULE_KEYS = ("page", "folder", "github", "sourceforge", "json", "direct")
CAND_KEYS = ("url", "filename", "version", "edition", "arch", "size", "sha256", "checksum_url", "source",
             "compression", "alt_urls", "prerelease", "featured", "target", "gpu", "note", "min_ram", "eol",
             "published_sha256")


def _user_sources_path() -> str:
    from .util import app_dir
    return os.path.join(app_dir(), USER_SOURCES)


def user_sources() -> dict:
    try:
        with open(_user_sources_path(), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_user_source(slug: str, rule: dict):
    """Remember where this user found a working image for slug (tried first next time)."""
    data = user_sources()
    data[slug] = {**rule, "saved": time.strftime("%Y-%m-%d")}
    tmp = _user_sources_path() + ".part"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1)
    os.replace(tmp, _user_sources_path())


def rule_for_url(url: str) -> dict:
    """Turn a pasted address into the most durable rule we can (a page outlives a versioned file link)."""
    sf = sf_projects([url])
    if sf and not ISO_RE.search(url):
        return {"sourceforge": sf[0]}
    gh = gh_repos([url])
    if gh and not ISO_RE.search(url):
        return {"github": gh[0]}
    if ISO_RE.search(url):
        return {"direct": url}
    return {"page": url}


def rule_cands(d: dict, rule: dict) -> list[dict]:
    if rule.get("direct"):
        return [cand(rule["direct"], urllib.parse.urlparse(rule["direct"]).netloc)]
    if rule.get("github"):
        return r_github(rule["github"])(d)
    if rule.get("sourceforge"):
        return r_sourceforge(rule["sourceforge"], rule.get("path", "/"))(d)
    if rule.get("json"):
        out = []
        for u in rule["json"] if isinstance(rule["json"], list) else [rule["json"]]:
            out += json_cands(u)
        return out
    if rule.get("folder"):
        return folder_cands(rule["folder"])
    if rule.get("page"):
        return generic({**d, "mirrors": [rule["page"]]}, budget=25, seeds_only=True)
    return []


def json_cands(url: str) -> list[dict]:
    """Images listed in a project's own JSON build list (any object with an image link; its name,
    SHA-256 and availability are used when present)."""
    try:
        data = http_json(url, timeout=15)
    except Exception as e:  # noqa: BLE001
        log("json source failed", url, e)
        return []
    out = []

    def walk(o):
        if isinstance(o, dict):
            links = [v for v in o.values() if isinstance(v, str) and ISO_RE.search(v) and v.startswith("http")]
            if links and str(o.get("status", "available")).lower() not in ("unavailable", "deprecated", "eol"):
                sha = next((v for v in o.values() if isinstance(v, str) and re.fullmatch(r"[0-9a-fA-F]{64}", v)), None)
                for u in links[:1]:
                    c = cand(u, urllib.parse.urlparse(u).netloc, sha256=sha.lower() if sha else None)
                    if o.get("name"):
                        c["edition"] = str(o["name"])[:60]
                    out.append(c)
            for v in o.values():
                if isinstance(v, (dict, list)):
                    walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
    walk(data)
    return out


def folder_cands(url: str, max_pages: int = 40, budget: float = 30.0) -> list[dict]:
    """Walk a mirror folder tree (reviewed sources): newest release folder first, every edition below it."""
    start, seen, found = time.time(), set(), {}
    frontier = [(url if url.endswith("/") else url + "/", 0)]
    pages = 0
    while frontier and pages < max_pages and time.time() - start < budget:
        u, depth = frontier.pop(0)
        if u in seen:
            continue
        seen.add(u)
        try:
            html, final = http_text(u, timeout=12)
        except Exception:
            continue
        pages += 1
        isos = [x for x in isos_in_page(html, final)
                if not re.search(r"\.(torrent|sig|asc|sha\d*|md5|zsync)(?:$|\?)", x, re.I)]
        for x in isos:
            found.setdefault(x, cand(x, urllib.parse.urlparse(x).netloc))
        if depth < 4:
            dirs = listing_dirs(html, final)
            # at the top level only follow the newest release folder; below it, every edition
            frontier[:0] = [(x, depth + 1) for x in (dirs[:1] if depth == 0 else dirs[:10]) if x not in seen]
    return list(found.values())


def _verified_cands(slug: str) -> tuple[list[dict], str]:
    """Links the weekly check found working, re-checked now (a new release may have replaced them)."""
    links = datasource.get("links.json")
    entry = (links.get("distros") or {}).get(slug)
    if not entry or not entry.get("candidates"):
        return [], ""
    cands = [{k: c[k] for k in CAND_KEYS if k in c} for c in entry["candidates"]]
    for c in cands:
        c.setdefault("edition", "Standard")
        c.setdefault("version", "")
        c.setdefault("arch", guess_arch(c.get("filename", "")))
        c["expected_size"] = c.pop("size", None)
    return cands, links.get("built", "")


def _recheck(cands: list[dict]) -> list[dict]:
    """HEAD-check saved links. SourceForge's redirect chain is flaky, so its files are trusted for a week."""
    _sizes(cands)
    live = []
    for c in cands:
        exp = c.pop("expected_size", None)
        if c.get("size"):
            live.append(c)
        elif exp and "sourceforge.net" in c["url"]:
            c["size"] = exp
            live.append(c)
    return live


# Official primaries that are often slow or overloaded -> well-connected mirrors of the same tree.
# Used as fallbacks when the first server stalls (the download switches automatically).
MIRROR_ALTS = {
    "https://download.artixlinux.org/iso/": ["https://mirrors.dotsrc.org/artix-linux/iso/",
                                            "https://mirrors.ocf.berkeley.edu/artix-iso/",
                                            "https://artix.unixpeople.org/iso/"],
}
MIRROR_ALTS["https://mirror3.artixlinux.org/iso/"] = MIRROR_ALTS["https://download.artixlinux.org/iso/"]


def _add_mirror_alts(c: dict):
    for prefix, alts in MIRROR_ALTS.items():
        if c.get("url", "").startswith(prefix):
            rest = c["url"][len(prefix):]
            extra = [a + rest for a in alts if a + rest not in c.get("alt_urls", [])]
            c["alt_urls"] = extra + [u for u in c.get("alt_urls", []) if u != c["url"]]
            return


def _annotate(slug: str, d: dict, cands: list[dict]):
    """slug + download page for verification/compare links, and the checksum recorded by the weekly check."""
    page = (d.get("mirrors") or [None])[0] or d.get("homepage")
    seen = {}
    links = datasource.get("links.json")
    for c in ((links.get("distros") or {}).get(slug) or {}).get("candidates", []):
        if c.get("published_sha256"):
            seen[c.get("filename")] = c["published_sha256"]
    from . import signatures
    sch = signatures.SCHEMES.get(slug)
    signer = signatures.KEYS[sch[0]][0] if sch and signatures.keys_for(sch[0]) else None
    for c in cands:
        c["slug"] = slug
        _add_mirror_alts(c)
        c.setdefault("download_page", page)
        if signer:
            c["signed_by"] = signer
        if c.get("filename") in seen:
            c["seen_sha256"], c["seen_date"] = seen[c["filename"]], links.get("built")


def resolve(slug: str) -> dict:
    """Find images for slug. Order: this user's saved fix, links verified by the weekly check (re-checked),
    reviewed manual sources, osinfo-db, built-in official sources, then a live search of the distro's own
    sites. Dead links are dropped at every step."""
    d = scraper.details(slug)
    attempts = []
    mine = None if FRESH_SEARCH else user_sources().get(slug)
    if mine:
        attempts.append(("your saved download page", lambda: rule_cands(d, mine), False))
    verified, built = ([], "") if FRESH_SEARCH else _verified_cands(slug)
    if verified:
        attempts.append((f"links verified by DistroDrop's weekly check ({built})", lambda: verified, True))
    manual = (datasource.get("manual-sources.json").get("distros") or {}).get(slug)
    if manual:
        attempts.append(("reviewed download source", lambda: rule_cands(d, manual), False))
    if osinfo.has(slug):
        attempts.append(("osinfo-db community database", lambda: _osinfo_cands(slug), False))
    if slug in CURATED:
        attempts.append(("official release source", lambda: CURATED[slug](d), False))
    attempts.append(("search of the distro's download pages", lambda: generic(d), False))

    cands: list[dict] = []
    method, error = "none", None
    unverified: tuple[str, list[dict]] | None = None
    for i, (name, fn, saved) in enumerate(attempts):
        try:
            found = fn() if saved else _dedupe(fn())[:60]
        except Exception as e:  # noqa: BLE001
            log("resolver step failed", name, slug, e)
            error = str(e)
            continue
        if not found:
            continue
        if saved:
            live = _recheck(found)
        else:
            _sizes(found)
            live = [c for c in found if c.get("size")]
        last = i == len(attempts) - 1
        if live:
            cands, method = live, name
            break
        if unverified is None and not saved:
            unverified = (name, found)
        if last and unverified:
            method, cands = unverified
            break
        log(f"{name}: {len(found)} links for {slug} but none reachable; trying next source")
    if not cands and unverified:  # sizes couldn't be checked anywhere; show the best guess rather than nothing
        method, cands = unverified
    cands.sort(key=lambda c: (vkey(c["version"]), c["edition"]), reverse=True)
    _annotate(slug, d, cands)
    return {"slug": slug, "name": d.get("name", slug), "method": method, "candidates": cands,
            "error": None if cands else (error or "No images found automatically."),
            "homepage": d.get("homepage"), "mirrors": d.get("mirrors", []) or DOWNLOAD_PAGES.get(slug, []),
            "saved": bool(mine)}


def resolve_url(url: str, slug: str | None = None) -> dict:
    """User pasted a direct image link or a download page. With slug, a working result is remembered
    for that distro and a share link is returned."""
    d = scraper.details(slug) if slug else {"slug": "", "name": ""}
    rule = rule_for_url(url)
    try:
        cands = rule_cands(d if slug else {}, rule) if not rule.get("direct") else [cand(url, urllib.parse.urlparse(url).netloc)]
    except Exception as e:  # noqa: BLE001
        log("resolve_url failed", url, e)
        cands = []
    if slug and cands and not rule.get("direct"):
        own = {_reg_domain(url)}
        cands = [c for c in cands if relevant(c["url"], d, own)] or cands
    cands = _dedupe(cands)
    _sizes(cands)
    out = {"slug": slug or "custom", "name": d.get("name") or "Custom image", "method": "the address you entered",
           "candidates": cands, "error": None if cands else "No disk images found at that address."}
    if slug:
        _annotate(slug, d, cands)
    if slug and any(c.get("size") for c in cands):
        save_user_source(slug, rule)
        out["saved_rule"] = rule
        out["share_url"] = share_url(slug, d.get("name") or slug, url, rule)
    return out


def share_url(slug: str, name: str, url: str, rule: dict) -> str:
    """Pre-filled 'share this fix' issue on the public data repo."""
    kind = next((k for k in RULE_KEYS if k in rule), "page")
    q = urllib.parse.urlencode({
        "template": "link-fix.yml", "title": f"Download source for {name} ({slug})", "labels": "link-fix",
        "slug": slug, "url": url, "kind": kind,
    })
    return datasource.DATA_REPO + "/issues/new?" + q


HANDHELD_RE = re.compile(r"jupiter|galileo|steam deck|rog ally|rc7[12]l|legion go|83e1|claw|ayaneo|onexplayer|gpd win|zotac zone", re.I)


def _is_handheld(hw: dict) -> bool:
    return bool(HANDHELD_RE.search(hw.get("product") or ""))


def _nvidia_legacy(hw: dict) -> bool:
    """True for GeForce GTX 10xx and older (no GSP firmware -> needs the proprietary driver image)."""
    for g in hw.get("gpus") or []:
        if "nvidia" not in g.lower() and "geforce" not in g.lower():
            continue
        if re.search(r"\bRTX\b|GTX\s*16\d\d|\bTU1\d\d|\bGA1\d\d|\bAD1\d\d|\bGB2\d\d", g, re.I):
            return False
        if re.search(r"GTX\s*\d{3,4}|GT\s*\d{3,4}|Quadro|\bGP1\d\d|\bGM\d|\bGK\d", g, re.I):
            return True
    return False


def recommend(cands: list[dict], hw: dict, target_arch: str | None = None) -> None:
    """Score candidates for the probed machine; mark the best one."""
    arch = target_arch or hw.get("arch", "x86_64")
    ram_gb = (hw.get("ram") or 8e9) / 1e9
    nvidia = "NVIDIA" in (hw.get("gpu_vendors") or [])
    newest = max((vkey(c["version"]) for c in cands if c["arch"] == arch), default=None)
    for c in cands:
        s, why = 0, []
        ed = c["edition"].lower()
        if c["arch"] == arch:
            s += 100
        else:
            why.append(f"Built for {c['arch']}, this machine is {arch}")
        if newest is not None and vkey(c["version"]) == newest:
            s += 20
        if "nvidia" in ed:
            s += 15 if nvidia else -30
            if nvidia:
                why.append("Includes NVIDIA drivers for your GPU")
        if ram_gb < 4 and any(k in ed for k in ("xfce", "lxqt", "lxde", "mate", "fluxbox", "icewm")):
            s += 15
            why.append("Lightweight desktop suits your RAM")
        if ram_gb < 4 and any(k in ed for k in ("kde", "plasma", "gnome", "cosmic")):
            s -= 10
        if c.get("gpu") in ("nvidia-open", "nvidia-legacy"):
            legacy = _nvidia_legacy(hw)
            if nvidia and (c["gpu"] == "nvidia-legacy") == legacy:
                s += 10
                why.append("Matches your NVIDIA card generation")
            elif nvidia:
                s -= 10
        if c.get("target") == "deck":
            if _is_handheld(hw):
                s += 25
                why.append("Handheld detected: boots into Steam Gaming Mode")
            else:
                s -= 12
        elif c.get("target") == "desktop" and _is_handheld(hw):
            s -= 12
        if c.get("min_ram") and hw.get("ram") and hw["ram"] < c["min_ram"]:
            s -= 40
            why.append(f"Needs at least {c['min_ram'] / 2**30:.0f} GB RAM; this PC has {hw['ram'] / 2**30:.0f} GB")
        if any(k in ed for k in ("server", "net installer", "minimal", "boot")):
            s -= 8
        if any(k in ed for k in ("desktop", "live", "workstation", "cinnamon")):
            s += 6
        if c.get("prerelease") or re.search(r"pre-release|beta|\brc\d*\b|alpha|daily|testing|ghtest|nightly|snapshot", ed + " " + c["filename"].lower()):
            s -= 25
            why.append("Pre-release build")
        if "recommended" in ed:
            s += 8
        if c.get("compression"):
            s -= 3  # needs unpacking first; prefer a plain image when both exist
        if c.get("featured"):  # the project's own flagship/default edition
            s += 30
            why.append("The project's main edition")
        if "dvd" in ed or "everything" in ed:
            s -= 2
        if c.get("note"):
            why.append(c["note"])
        c["score"], c["why"], c["compatible"] = s, why, c["arch"] == arch
        c["recommended"] = False
    best = max((c for c in cands if c["compatible"]), key=lambda c: c["score"], default=None)
    if best:
        best["recommended"] = True
