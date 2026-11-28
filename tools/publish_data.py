"""Copy this week's data into a checkout of the public data repo (argument: its path)."""
import glob, json, os, shutil, sys, time
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
pub = sys.argv[1]
today = time.strftime("%Y-%m-%d")

shutil.copy(os.path.join(ROOT, "data", "catalog.json"), os.path.join(pub, "catalog.json"))
links = os.path.join(ROOT, "out", "links.json")
if os.path.isfile(links):
    shutil.copy(links, os.path.join(pub, "links.json"))
os.makedirs(os.path.join(pub, "logos"), exist_ok=True)
for f in glob.glob(os.path.join(ROOT, "out", "logos", "*.png")):
    shutil.copy(f, os.path.join(pub, "logos", os.path.basename(f)))

# reviewed fixes -> manual-sources.json (only those that passed the test AND were approved)
ms_path = os.path.join(pub, "manual-sources.json")
try:
    ms = json.load(open(ms_path))
except Exception:
    ms = {"built": today, "distros": {}}
rep_path = os.path.join(ROOT, "out", "fix-report.json")
fixes = json.load(open(rep_path)).get("fixes", []) if os.path.isfile(rep_path) else []
added = 0
for f in fixes:
    if f.get("approved") and f.get("ok") and f.get("rule"):
        ms["distros"][f["slug"]] = {**f["rule"], "issue": f["number"], "added": today}
        added += 1
ms["built"] = today
json.dump(ms, open(ms_path, "w"), indent=1, sort_keys=True)

# FIXES.md: what the reviewer needs to see
lines = ["# Shared download fixes", "", f"Tested {today}. Add the **approved** label to a passing fix to publish it; close the issue afterwards.", "",
         "| Issue | Distro | Address | Test | Approved |", "|---|---|---|---|---|"]
for f in fixes:
    test = f"✅ {f['images']} image(s)" if f.get("ok") else f"❌ {f.get('problem', '')}"
    lines.append(f"| #{f['number']} | `{f['slug']}` | {f['url']} | {test} | {'yes' if f.get('approved') else ''} |")
if not fixes:
    lines.append("| – | – | – | No open fixes | – |")
open(os.path.join(pub, "FIXES.md"), "w").write("\n".join(lines) + "\n")
print(f"published; {added} approved fix(es) merged")
