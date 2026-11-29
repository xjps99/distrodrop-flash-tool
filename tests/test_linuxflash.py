# SPDX-License-Identifier: GPL-3.0-or-later
"""Writes an image to a loop device with the built-in Linux writer and checks the read-back. Needs root + losetup."""
import os, shutil, subprocess, sys, tempfile
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
if sys.platform != "linux" or os.geteuid() != 0 or not shutil.which("losetup"):
    print("skip: needs Linux, root and losetup"); sys.exit(0)
from core import linuxflash
d = tempfile.mkdtemp()
img, iso, log = os.path.join(d, "disk"), os.path.join(d, "test.iso"), os.path.join(d, "log")
with open(img, "wb") as f: f.truncate(48 << 20)
with open(iso, "wb") as f: f.write(os.urandom(30_000_000))
loop = subprocess.check_output(["losetup", "-f", "--show", img], text=True).strip()
try:
    assert linuxflash.main([iso, loop, log]) == 12, "loop device must be refused without the test flag"
    os.environ["DISTRODROP_TEST_LOOP"] = "1"
    open(log, "w").close()
    assert linuxflash.main([iso, loop, log]) == 0, open(log).read()
    with open(loop, "rb") as f, open(iso, "rb") as g:
        assert f.read(30_000_000) == g.read(), "device content differs"
    try:
        linuxflash.verify("0" * 64, 1000, loop, lambda s: None); raise AssertionError("mismatch not detected")
    except linuxflash.FlashError as e:
        assert e.code == 7
    assert linuxflash.main([iso, img, log]) == 10, "regular files must be refused"
    print("linuxflash: 4 checks passed")
finally:
    subprocess.run(["losetup", "-d", loop])
    shutil.rmtree(d, ignore_errors=True)
