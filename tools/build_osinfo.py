"""Download the latest osinfo-db release and write the bundled snapshot data/osinfo-index.json.

Run before packaging:  python3 tools/build_osinfo.py
"""
import json, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from core.osinfo import fetch_latest  # noqa: E402

out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data", "osinfo-index.json")
idx = fetch_latest()
if idx["count"] < 200:
    sys.exit(f"osinfo-db index looks wrong: only {idx['count']} OS releases parsed")
os.makedirs(os.path.dirname(out), exist_ok=True)
with open(out, "w", encoding="utf-8") as f:
    json.dump(idx, f, separators=(",", ":"))
print(f"osinfo-db {idx['version']}: {idx['count']} releases across {len(idx['distros'])} distros -> {os.path.normpath(out)}")
