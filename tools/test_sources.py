"""Test every reviewed source in data/manual-sources.json the way the app uses it."""
import json, os, sys
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
from core import resolver, scraper  # noqa: E402

ms = json.load(open(os.path.join(ROOT, "data", "manual-sources.json")))["distros"]
only = sys.argv[1:]
bad = 0
for slug, rule in sorted(ms.items()):
    if only and slug not in only:
        continue
    d = scraper.details(slug)
    cands = resolver._dedupe(resolver.rule_cands(d, rule))
    resolver._sizes(cands)
    live = [c for c in cands if c.get("size")]
    bad += not live
    print(f"{'OK ' if live else 'FAIL'} {slug:12} {len(live)}/{len(cands)} live  {rule}")
    for c in live[:6]:
        print(f"       {c['filename']}  {c['size'] / 1e9:.2f} GB  {'sha256' if c.get('sha256') else ''}")
sys.exit(1 if bad else 0)
