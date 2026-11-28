"""Crawl DistroWatch politely and write data/catalog.json (name, rank, hits and card summary for every distro).

Run in CI weekly:  python3 tools/build_catalog.py [--delay 1.0]
"""
import argparse, json, os, sys, time
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from core import scraper  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--delay", type=float, default=1.0, help="seconds between page requests")
ap.add_argument("--limit", type=int, default=0)
a = ap.parse_args()

items, online = scraper._all_distros_live()
if not online or len(items) < 300:
    sys.exit(f"DistroWatch list unavailable or too short ({len(items)} items, online={online})")
if a.limit:
    items = items[:a.limit]
out, failed = [], 0
for n, it in enumerate(items, 1):
    d = scraper.details(it["slug"], force=True, live=True)
    if d.get("offline"):
        failed += 1
    row = {"slug": it["slug"], "name": d.get("name") or it["name"], "rank": it.get("rank"), "hits": it.get("hits")}
    row.update(scraper.summary(d))
    # where to look for downloads, so the app and the download audit work without DistroWatch
    if d.get("homepage"):
        row["homepage"] = d["homepage"]
    if d.get("mirrors"):
        row["mirrors"] = d["mirrors"][:8]
    if d.get("description"):
        row["description"] = d["description"][:700]
    out.append(row)
    if n % 25 == 0:
        print(f"{n}/{len(items)} ({failed} failed)", flush=True)
    time.sleep(a.delay)
if failed > len(items) * 0.2:
    sys.exit(f"too many failures: {failed}/{len(items)}")
path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data", "catalog.json")
os.makedirs(os.path.dirname(path), exist_ok=True)
with open(path, "w", encoding="utf-8") as f:
    json.dump({"built": time.strftime("%Y-%m-%d"), "count": len(out), "items": out}, f, separators=(",", ":"), ensure_ascii=False)
print(f"catalog: {len(out)} distros ({failed} failed) -> {os.path.normpath(path)}")
