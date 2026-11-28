"""Check each signing distro end to end on its real release files (signatures over checksum files).

For distros that sign the image itself (Arch, Tails) the image is downloaded and streamed through the
verifier, unless --skip-images is given.
"""
import hashlib, json, os, sys, urllib.request
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
from core import signatures  # noqa: E402

links = json.load(open(os.path.join(ROOT, "data", "links.json")))["distros"]
skip_images = "--skip-images" in sys.argv
bad = 0
for slug in sorted(signatures.SCHEMES):
    entry = links.get(slug)
    if not entry:
        print(f"--   {slug:14} no verified links to test"); continue
    c = sorted(entry["candidates"], key=lambda c: c.get("size") or 1e18)[0]   # smallest image
    try:
        chk = signatures.prepare(slug, c["url"], c["filename"])
        if chk is None:
            print(f"??   {slug:14} no signature material found for {c['filename']}"); bad += 1; continue
        if chk.stream:
            if skip_images:
                print(f"OK~  {slug:14} signature file parsed; image not downloaded ({c['filename']})"); continue
            h = hashlib.sha256()
            with urllib.request.urlopen(c["url"], timeout=60) as r:
                while True:
                    b = r.read(4 << 20)
                    if not b: break
                    h.update(b); chk.feed(b)
            fp = chk.finish(h.hexdigest())
        else:
            fp = chk.fingerprint
        print(f"OK   {slug:14} {chk.label} signature valid ({fp[-16:] if fp else '?'}) for {c['filename']}"
              + (f"  expected sha256 {chk.expected_sha[:12]}…" if chk.expected_sha else ""))
    except signatures.SignatureError as e:
        print(f"FAIL {slug:14} {e}"); bad += 1
sys.exit(1 if bad else 0)
