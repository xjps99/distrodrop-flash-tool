"""Download a logo for every catalog distro into out/logos/ (DistroWatch, else fatduck.org). Run weekly in CI."""
import json, os, sys, time
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
from core import scraper  # noqa: E402

out = os.path.join(ROOT, "out", "logos")
os.makedirs(out, exist_ok=True)
items = json.load(open(os.path.join(ROOT, "data", "catalog.json"), encoding="utf-8"))["items"]
got = 0
for it in items:
    slug = it["slug"]
    bundled = os.path.join(ROOT, "web", "logos", slug + ".png")
    data = open(bundled, "rb").read() if os.path.isfile(bundled) else scraper.logo_from_source(slug)
    if data:
        with open(os.path.join(out, slug + ".png"), "wb") as f:
            f.write(data)
        got += 1
    time.sleep(0.4)
print(f"logos: {got}/{len(items)}")
