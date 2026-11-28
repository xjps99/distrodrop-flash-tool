"""Logos for catalog distros -> out/logos/<slug>.png (128x128 PNG).

Order: bundled logo > DistroWatch > fatduck.org (2020 collection) > the project's own site icon
(apple-touch-icon / largest <link rel=icon> / GitHub org avatar / favicon). Run in CI.
  --missing-only   only distros that have no logo in data/logos yet
"""
import io, json, os, re, sys, time, urllib.parse
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
from core import scraper  # noqa: E402
from core.util import http_get, http_text  # noqa: E402

try:
    from PIL import Image
except ImportError:
    Image = None

out = os.path.join(ROOT, "out", "logos")
os.makedirs(out, exist_ok=True)
have = {f[:-4] for f in os.listdir(os.path.join(ROOT, "data", "logos"))} if os.path.isdir(os.path.join(ROOT, "data", "logos")) else set()
items = json.load(open(os.path.join(ROOT, "data", "catalog.json"), encoding="utf-8"))["items"]
missing_only = "--missing-only" in sys.argv


def svg_to_png(data: bytes) -> bytes | None:
    try:
        import cairosvg
        return to_png(cairosvg.svg2png(bytestring=data, output_width=256), min_side=16)
    except Exception:
        return None


def to_png(data: bytes, min_side: int = 32) -> bytes | None:
    """Normalise any raster icon (PNG/ICO/JPEG/WebP/GIF) or SVG to a square 128x128 PNG."""
    head = data[:400].lstrip().lower()
    if head.startswith(b"<svg") or (head.startswith(b"<?xml") and b"<svg" in data[:2000].lower()):
        return svg_to_png(data)
    if not Image:
        return data if data[:8] == b"\x89PNG\r\n\x1a\n" else None
    try:
        im = Image.open(io.BytesIO(data))
        if getattr(im, "n_frames", 1) > 1 and im.format == "ICO":
            im.size = max(im.info.get("sizes", [im.size]))
        im = im.convert("RGBA")
        if min(im.size) < min_side:
            return None
        return fit(im)
    except Exception:
        return None


def fit(im) -> bytes:
    """Crop to the visible content and scale it to fill a 128x128 tile (small favicons are enlarged)."""
    bbox = im.getchannel("A").point(lambda a: 255 if a > 8 else 0).getbbox()
    if bbox:
        im = im.crop(bbox)
    scale = 116 / max(im.size)
    im = im.resize((max(1, round(im.width * scale)), max(1, round(im.height * scale))), Image.LANCZOS)
    canvas = Image.new("RGBA", (128, 128), (0, 0, 0, 0))
    canvas.paste(im, ((128 - im.width) // 2, (128 - im.height) // 2), im)
    buf = io.BytesIO()
    canvas.save(buf, "PNG", optimize=True)
    return buf.getvalue()


def site_icon(homepage: str) -> bytes | None:
    if not homepage:
        return None
    m = re.match(r"https?://github\.com/([\w.-]+)", homepage)
    gh = re.match(r"https?://([\w-]+)\.github\.io", homepage)
    if m or gh:   # GitHub-hosted project: the organisation's avatar
        try:
            return to_png(http_get(f"https://github.com/{(m or gh).group(1)}.png?size=128", timeout=15)[0])
        except Exception:
            pass
    try:
        html, final = http_text(homepage, timeout=15)
    except Exception:
        return None
    cands = []
    for tag in re.findall(r"<link\b[^>]+>", html, re.I):
        rel = (re.search(r'rel=["\']([^"\']+)', tag, re.I) or [None, ""])[1].lower()
        href = (re.search(r'href=["\']([^"\']+)', tag, re.I) or [None, ""])[1]
        if not href or "icon" not in rel or "mask-icon" in rel:
            continue
        size = max([int(x) for x in re.findall(r"(\d+)x\d+", tag)] or [0])
        if href.lower().split("?")[0].endswith(".svg"):
            size = 120                                   # scalable: better than small favicons
        score = size + (500 if "apple-touch" in rel else 0)
        cands.append((score, urllib.parse.urljoin(final, href)))
    og = re.search(r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)', html, re.I)
    base = urllib.parse.urljoin(final, "/")
    tries = [u for _, u in sorted(cands, reverse=True)] + [base + "apple-touch-icon.png", base + "favicon.ico"]
    for u in tries:
        try:
            png = to_png(http_get(u, timeout=12, max_bytes=2 * 1024 * 1024)[0])
            if png:
                return png
        except Exception:
            continue
    return None


got = new = 0
for it in items:
    slug = it["slug"]
    if missing_only and slug in have:
        continue
    bundled = os.path.join(ROOT, "web", "logos", slug + ".png")
    data = open(bundled, "rb").read() if os.path.isfile(bundled) else None
    src = "bundled" if data else ""
    if not data:
        data = scraper.logo_from_source(slug)
        src = "distrowatch/fatduck" if data else ""
    if not data:
        data = site_icon(it.get("homepage") or "")
        src = "site icon" if data else ""
    if data:
        with open(os.path.join(out, slug + ".png"), "wb") as f:
            f.write(data)
        got += 1
        new += slug not in have
        print(f"  {slug:16} {src}")
    time.sleep(0.3)
print(f"logos: {got} written ({new} new)")
