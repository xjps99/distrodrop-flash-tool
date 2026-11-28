"""Fetch the newest public data files into data/ before packaging a release (bundled copy)."""
import json, os, sys, urllib.request
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
RAW = "https://raw.githubusercontent.com/xjps99/distrodrop-data/main/"
for name in ("catalog.json", "links.json", "manual-sources.json"):
    try:
        body = urllib.request.urlopen(RAW + name, timeout=30).read()
        d = json.loads(body)
        assert isinstance(d, dict) and d.get("built")
        open(os.path.join(ROOT, "data", name), "wb").write(body)
        print(f"{name}: {d['built']}")
    except Exception as e:  # keep whatever copy the repo has
        print(f"{name}: kept repo copy ({e})", file=sys.stderr)
