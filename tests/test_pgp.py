"""Self-contained tests for core/pgp.py: build real v4 OpenPGP keys/signatures with `cryptography`."""
import base64, hashlib, os, struct, sys, time
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ed25519, padding, rsa, utils
from core import pgp

def mpi(b: bytes) -> bytes:
    b = b.lstrip(b"\0") or b"\0"
    return struct.pack(">H", (len(b) - 1) * 8 + b[0].bit_length()) + b
def i2b(n): return n.to_bytes((n.bit_length() + 7) // 8, "big")
def pkt(tag, body):
    if len(body) < 192: ln = bytes([len(body)])
    elif len(body) < 8384: v = len(body) - 192; ln = bytes([(v >> 8) + 192, v & 0xFF])
    else: ln = b"\xff" + struct.pack(">I", len(body))
    return bytes([0xC0 | tag]) + ln
def P(tag, body): return pkt(tag, body) + body
def armor(kind, data): return f"-----BEGIN PGP {kind}-----\n\n" + base64.encodebytes(data).decode() + f"=XXXX\n-----END PGP {kind}-----\n"

def rsa_key():
    k = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    n = k.public_key().public_numbers()
    body = b"\x04" + struct.pack(">I", int(time.time())) + b"\x01" + mpi(i2b(n.n)) + mpi(i2b(n.e))
    return k, body
def ed_key():
    k = ed25519.Ed25519PrivateKey.generate()
    pub = k.public_key().public_bytes_raw()
    body = b"\x04" + struct.pack(">I", int(time.time())) + b"\x16" + bytes([len(pgp.ED25519_OID)]) + pgp.ED25519_OID + mpi(b"\x40" + pub)
    return k, body
def fpr(body): return hashlib.sha1(b"\x99" + struct.pack(">H", len(body)) + body).hexdigest().upper()

def sign(priv, keybody, data, sigtype=0, algo=1):
    f = bytes.fromhex(fpr(keybody))
    hashed = bytes([22, 33, 4]) + f + bytes([5, 2]) + struct.pack(">I", int(time.time()))
    trailer = bytes([4, sigtype, algo, 8]) + struct.pack(">H", len(hashed)) + hashed
    h = hashlib.sha256(data); h.update(trailer); h.update(b"\x04\xff" + struct.pack(">I", len(trailer))); d = h.digest()
    unhashed = bytes([9, 16]) + f[-8:]
    if algo == 1:
        s = priv.sign(d, padding.PKCS1v15(), utils.Prehashed(hashes.SHA256())); sig = mpi(s)
    else:
        s = priv.sign(d); sig = mpi(s[:32]) + mpi(s[32:])
    return P(2, trailer + struct.pack(">H", len(unhashed)) + unhashed + d[:2] + sig)

def sign_v3(priv, keybody, data):
    created = struct.pack(">I", int(time.time()))
    h = hashlib.sha256(data); h.update(b"\x00" + created); d = h.digest()
    s = priv.sign(d, padding.PKCS1v15(), utils.Prehashed(hashes.SHA256()))
    body = bytes([3, 5, 0]) + created + bytes.fromhex(fpr(keybody))[-8:] + bytes([1, 8]) + d[:2] + mpi(s)
    return P(2, body)

ok = 0
# Regression: OpenPGP strips leading zero bytes from signature MPIs; such RSA signatures (1 in 256) must verify
rk, rkb = rsa_key(); rkeys = pgp.load_keys(armor("PUBLIC KEY BLOCK", P(6, rkb)))
for i in range(4000):
    d = b"zero-test %d" % i
    s_ = sign(rk, rkb, d, 0, 1)
    if len(pgp.read_signatures(s_)[0].sig[0]) < 256:
        assert pgp.verify_detached(d, armor("SIGNATURE", s_), rkeys).fingerprint == fpr(rkb), "RSA sig with leading zero rejected"
        ok += 1
        break
else:
    raise SystemExit("no leading-zero RSA signature produced in 4000 tries")
for name, (priv, kb, algo) in {"RSA": (*rsa_key(), 1), "Ed25519": (*ed_key(), 22)}.items():
    keyfile = armor("PUBLIC KEY BLOCK", P(6, kb) + P(13, b"Test <t@example.org>"))
    keys = pgp.load_keys(keyfile)
    assert keys[0].fingerprint == fpr(kb), "fingerprint"
    data = b"0123abcd  distro-1.0-amd64.iso\n" * 3
    sig = armor("SIGNATURE", sign(priv, kb, data, 0, algo))
    assert pgp.verify_detached(data, sig, keys).fingerprint == fpr(kb); ok += 1
    try: pgp.verify_detached(data + b"x", sig, keys); raise SystemExit(f"{name}: tampered data accepted!")
    except pgp.PGPError: ok += 1
    other_priv, other_kb = rsa_key()
    try: pgp.verify_detached(data, sig, pgp.load_keys(armor("PUBLIC KEY BLOCK", P(6, other_kb)))); raise SystemExit("untrusted key accepted!")
    except pgp.PGPError as e: assert "doesn't trust" in str(e); ok += 1
    # cleartext (text signature over canonicalised lines)
    text = "abc123  distro-1.0-amd64.iso\n- dashed line\ntrailing spaces   \n"
    canon = "\r\n".join(l.rstrip(" \t") for l in text.rstrip("\n").split("\n")).encode()
    csig = sign(priv, kb, canon, 1, algo)
    esc = "\n".join(("- " + l if l.startswith("-") else l) for l in text.rstrip("\n").split("\n"))
    msg = f"-----BEGIN PGP SIGNED MESSAGE-----\nHash: SHA256\n\n{esc}\n" + armor("SIGNATURE", csig)
    signed, k = pgp.verify_cleartext(msg, keys); assert b"distro-1.0-amd64.iso" in signed and k.fingerprint == fpr(kb); ok += 1
    try: pgp.verify_cleartext(msg.replace("distro-1.0", "evil-1.0"), keys); raise SystemExit("tampered cleartext accepted!")
    except pgp.PGPError: ok += 1
    # streaming over a "big" file
    big = os.urandom(3_000_000)
    sv = pgp.StreamVerifier(armor("SIGNATURE", sign(priv, kb, big, 0, algo)), keys)
    for i in range(0, len(big), 65536): sv.feed(big[i:i + 65536])
    assert sv.result().fingerprint == fpr(kb); ok += 1
    sv = pgp.StreamVerifier(armor("SIGNATURE", sign(priv, kb, big, 0, algo)), keys); sv.feed(big[:-1] + b"\0")
    try: sv.result(); raise SystemExit("tampered stream accepted!")
    except pgp.PGPError: ok += 1
    if algo == 1:   # v3 signature (RSA only, as used by openSUSE)
        v3 = armor("SIGNATURE", sign_v3(priv, kb, data))
        assert pgp.verify_detached(data, v3, keys).fingerprint == fpr(kb); ok += 1
        try: pgp.verify_detached(data + b"!", v3, keys); raise SystemExit("tampered v3 accepted!")
        except pgp.PGPError: ok += 1
    print(f"{name}: all checks passed")
print(f"{ok} assertions OK")
