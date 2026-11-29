# SPDX-License-Identifier: GPL-3.0-or-later
"""CI check of the built-in writer on a virtual disk (Windows VHD / macOS RAM disk / Linux loop).
Usage (as administrator): python tests/ci_writer.py DEVICE    DEVICE = disk number | /dev/diskN | /dev/loopN"""
import hashlib, os, sys, tempfile
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from core import writer

dev = sys.argv[1]
d = tempfile.mkdtemp()
iso, log = os.path.join(d, "test image.iso"), os.path.join(d, "flash log.txt")   # spaces on purpose
data = os.urandom(30_000_000 + 1234)      # not a multiple of the sector size on purpose
with open(iso, "wb") as f:
    f.write(data)

writer.TEST = False
rc = writer.main([iso, dev, log])
print(open(log, encoding="utf-8").read().strip().splitlines()[-2:])
assert rc == 12, f"virtual disk must be refused without the test flag (got {rc})"

writer.TEST = True
ejected = []
if sys.platform == "darwin":   # the writer ejects when done; a RAM disk disappears on eject, so check that, then skip it
    writer._Mac.finish = lambda self: ejected.append(self.dev)
open(log, "w").close()
rc = writer.main([iso, dev, log])
lines = open(log, encoding="utf-8").read().splitlines()
print([l for l in lines if not l.endswith(" bytes")])
assert rc == 0, f"flash failed: {lines[-3:]}"
assert any(l.startswith("verified sha256 " + hashlib.sha256(data).hexdigest()) for l in lines), "no read-back proof"

# independent read-back, not using the writer's own code
if sys.platform == "win32":
    path, n = rf"\\.\PhysicalDrive{dev}", -(-len(data) // 4096) * 4096
elif sys.platform == "darwin":
    path, n = dev.replace("/dev/disk", "/dev/rdisk"), -(-len(data) // 4096) * 4096
else:
    path, n = dev, len(data)
with open(path, "rb", buffering=0) as f:
    got = b""
    while len(got) < n:
        chunk = f.read(min(4 << 20, n - len(got)))
        if not chunk:
            break
        got += chunk
assert got[:len(data)] == data, "device content differs from the image"

try:
    writer.verify(writer.device_for(dev), "0" * 64, 1000, lambda s: None)
    raise AssertionError("mismatch not detected")
except writer.FlashError as e:
    assert e.code == 7
if sys.platform == "darwin":
    assert ejected == [dev], "macOS: the drive should be ejected after writing"
print(f"OK on {sys.platform}: refused without flag, wrote {len(data)} bytes, read-back matched, mismatch detected")
