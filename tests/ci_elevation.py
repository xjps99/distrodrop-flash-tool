# SPDX-License-Identifier: GPL-3.0-or-later
"""CI: run a full flash through the app's job runner as a non-admin would (elevation path), on a virtual disk."""
import os, sys, tempfile
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ["DISTRODROP_TEST_DISK"] = "1"
from core import jobs
jobs.is_admin = lambda: False          # force the UAC / osascript / pkexec path
dev = sys.argv[1]
iso = os.path.join(tempfile.mkdtemp(), "elevation test.iso")
with open(iso, "wb") as f:
    f.write(os.urandom(20_000_000))
print("command:", jobs._build_script(iso, {"device": dev}, "LOG")[1][:3])
j = jobs.Job("flash"); jobs.JOBS[j.id] = j
try:
    jobs.flash(j, iso, {"device": dev, "name": "Virtual disk", "size": 64 << 20})
    result = "flashed"
except RuntimeError as e:
    result = f"error: {e}"
for line in j.log:
    print("  ", line[9:200])
print("result:", result)
# Either it flashed (env reached the elevated helper) or the helper ran and refused the virtual disk (env not
# passed through elevation, which is the safe behaviour). Anything else means elevation itself failed.
assert result == "flashed" or "not a USB stick" in result, result
print("OK: elevated helper launched and reported back")
