"""Unpack a distrodrop-logos.json bundle ({"logos": {slug: base64png}}) into web/logos/.

Usage: python3 tools/import_logos.py path/to/distrodrop-logos.json
"""
import base64, json, os, re, sys

root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "web", "logos")
os.makedirs(root, exist_ok=True)
data = json.load(open(sys.argv[1]))
n = 0
for slug, b64 in data["logos"].items():
    if not re.fullmatch(r"[a-z0-9_-]{1,40}", slug):
        continue
    png = base64.b64decode(b64)
    if png[:4] != b"\x89PNG":
        print("skip (not PNG):", slug); continue
    with open(os.path.join(root, slug + ".png"), "wb") as f:
        f.write(png)
    n += 1
print(f"wrote {n} logos to {os.path.normpath(root)}")
