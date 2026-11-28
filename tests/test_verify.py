"""End-to-end test of jobs.verify() against a local fake mirror (signed / checksum / recorded / unverified / tampered)."""
import hashlib, http.server, os, sys, tempfile, threading, time
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))
from test_pgp import rsa_key, P, armor, sign, fpr  # reuse the packet builders
from core import jobs, signatures, pgp

root = tempfile.mkdtemp()
iso = os.urandom(2_000_000); sha = hashlib.sha256(iso).hexdigest()
priv, kb = rsa_key()
os.makedirs(f"{root}/signed"); os.makedirs(f"{root}/plain"); os.makedirs(f"{root}/none"); os.makedirs(f"{root}/bad")
for d in ("signed", "plain", "none", "bad"):
    open(f"{root}/{d}/test-1.0-amd64.iso", "wb").write(iso)
sums = f"{sha}  test-1.0-amd64.iso\n".encode()
open(f"{root}/signed/SHA256SUMS", "wb").write(sums)
open(f"{root}/signed/SHA256SUMS.gpg", "w").write(armor("SIGNATURE", sign(priv, kb, sums)))
open(f"{root}/plain/SHA256SUMS", "wb").write(sums)
open(f"{root}/bad/SHA256SUMS", "wb").write(sums.replace(sha[:4].encode(), b"0000"))
open(f"{root}/bad/SHA256SUMS.gpg", "w").write(armor("SIGNATURE", sign(priv, kb, sums)))   # signature over the *original*

class H(http.server.SimpleHTTPRequestHandler):
    def __init__(s, *a, **k): super().__init__(*a, directory=root, **k)
    def log_message(s, *a): pass
srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H); threading.Thread(target=srv.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{srv.server_port}"

kd = tempfile.mkdtemp(); open(f"{kd}/testkey.asc", "w").write(armor("PUBLIC KEY BLOCK", P(6, kb)))
signatures.KEY_DIR = kd
signatures.KEYS["testkey"] = ("TestOS", [fpr(kb)], [])
signatures.SCHEMES["testos"] = ("testkey", ("sums", "SHA256SUMS", "SHA256SUMS.gpg"))

def run(d, slug, **extra):
    path = f"{root}/{d}/test-1.0-amd64.iso"
    tmp = tempfile.mktemp(); open(tmp, "wb").write(open(path, "rb").read())
    j = jobs.Job("download")
    c = {"url": f"{base}/{d}/test-1.0-amd64.iso", "filename": "test-1.0-amd64.iso", "slug": slug, **extra}
    try:
        jobs.verify(j, tmp, c); return j.result.get("status"), j.result.get("signer"), os.path.exists(tmp)
    except RuntimeError as e:
        return "ERROR: " + str(e)[:70], None, os.path.exists(tmp)

print("signed     ->", run("signed", "testos"))
print("checksum   ->", run("plain", "otheros"))
print("recorded   ->", run("none", "otheros", seen_sha256=sha, seen_date="2026-11-28"))
print("changed    ->", run("none", "otheros", seen_sha256="ab" * 32, seen_date="2026-11-28"))
print("unverified ->", run("none", "otheros"))
print("bad sig    ->", run("bad", "testos"))
open(f"{root}/plain/test-1.0-amd64.iso", "wb").write(iso[:-1] + b"X")
print("tampered   ->", run("plain", "otheros"))
# confirmation pause
j = jobs.Job("flash"); out = {}
threading.Thread(target=lambda: out.setdefault("ok", j.confirm({"kind": "unverified", "title": "t"})), daemon=True).start()
time.sleep(0.5); print("waiting    ->", j.phase, bool(j.to_dict()["ask"])); jobs.answer(j.id, False); time.sleep(0.5); print("declined   ->", out)
