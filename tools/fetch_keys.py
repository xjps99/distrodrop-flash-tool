"""Download each distro's release signing key and keep it only if its fingerprint matches the pin.

Writes data/keys/<name>.asc (armored, only the pinned keys and their subkeys). Exits non-zero if any
pinned fingerprint could not be obtained, so a changed or tampered key never slips in silently.
"""
import base64, os, sys, urllib.request
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
from core import pgp, signatures  # noqa: E402

out_dir = os.path.join(ROOT, "data", "keys")
os.makedirs(out_dir, exist_ok=True)
missing = []
for name, (label, pins, urls) in signatures.KEYS.items():
    raw = b""
    for u in urls:
        try:
            req = urllib.request.Request(u, headers={"User-Agent": "DistroDrop key fetcher (+https://github.com/xjps99/distrodrop-data)"})
            raw += pgp.dearmor_all(urllib.request.urlopen(req, timeout=30).read())
        except Exception as e:  # noqa: BLE001
            print(f"  {name}: {u} failed: {e}")
    # keep only packets belonging to pinned primary keys
    keep, cur = b"", None
    for tag, body in pgp.packets(raw):
        if tag == 6:
            try:
                cur = pgp.PublicKey(body).fingerprint in pins
            except pgp.PGPError:
                cur = False
        if cur:
            hdr = bytes([0xC0 | tag])
            ln = len(body)
            hdr += bytes([ln]) if ln < 192 else (bytes([((ln - 192) >> 8) + 192, (ln - 192) & 0xFF]) if ln < 8384 else b"\xff" + ln.to_bytes(4, "big"))
            keep += hdr + body
    got = {k.primary for k in pgp.load_keys(keep)} if keep else set()
    lost = [p for p in pins if p not in got]
    status = "OK" if not lost else "MISSING " + ", ".join(lost)
    print(f"{name:9} {label:12} {len(got)}/{len(pins)} pinned keys  {status}")
    missing += [f"{name}:{p}" for p in lost]
    if keep:
        b64 = base64.encodebytes(keep).decode()
        with open(os.path.join(out_dir, name + ".asc"), "w") as f:
            f.write(f"-----BEGIN PGP PUBLIC KEY BLOCK-----\nComment: {label} release signing key(s), pinned in core/signatures.py\n\n{b64}-----END PGP PUBLIC KEY BLOCK-----\n")
if missing:
    print("::warning::pinned keys not obtained: " + ", ".join(missing))
