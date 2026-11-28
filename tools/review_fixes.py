"""Test download-source fixes shared by users (issues labelled 'link-fix' on the public data repo).

Each fix is resolved exactly like the app would, checked for relevance and reachability, and written
to a report. Fixes that pass AND carry the 'approved' label are merged into manual-sources.json by
tools/publish_data.py. Nothing unreviewed ever reaches other users.
"""
import argparse, json, os, re, sys, time, urllib.parse
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
from core import resolver, scraper  # noqa: E402
from core.util import http_json  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--out", default=os.path.join(ROOT, "out", "fix-report.json"))
ap.add_argument("--repo", default="xjps99/distrodrop-data")
a = ap.parse_args()

hdr = {"Accept": "application/vnd.github+json"}
issues = http_json(f"https://api.github.com/repos/{a.repo}/issues?labels=link-fix&state=open&per_page=50", headers=hdr)


def field(body, label):
    m = re.search(r"###\s*" + re.escape(label) + r"\s*\n+(.+?)(?:\n\n|\n###|$)", body or "", re.S)
    v = (m.group(1).strip() if m else "")
    return "" if v == "_No response_" else v


report = []
for it in issues if isinstance(issues, list) else []:
    if it.get("pull_request"):
        continue
    body = it.get("body") or ""
    slug, url = field(body, "Distro ID").lower(), field(body, "Download address")
    labels = {l["name"] for l in it.get("labels", [])}
    row = {"number": it["number"], "slug": slug, "url": url, "approved": "approved" in labels,
           "ok": False, "images": 0, "sample": [], "problem": ""}
    try:
        if not scraper.SLUG_RE.match(slug or ""):
            raise ValueError("missing or invalid distro ID")
        if not re.match(r"^https?://", url):
            raise ValueError("missing web address")
        d = scraper.details(slug)
        rule = resolver.rule_for_url(url)
        cands = resolver.rule_cands(d, rule)
        own = {resolver._reg_domain(url)}
        rel = [c for c in cands if resolver.relevant(c["url"], d, own)]
        cands = resolver._dedupe(rel)
        resolver._sizes(cands)
        live = [c for c in cands if c.get("size")]
        row.update(rule=rule, images=len(live), sample=[c["url"] for c in live[:3]], ok=bool(live),
                   problem="" if live else ("images found, none reachable" if cands else "no images for this distro at that address"))
    except Exception as e:  # noqa: BLE001
        row["problem"] = str(e)
    report.append(row)
    print(f"#{row['number']} {slug}: {'OK' if row['ok'] else 'FAIL'} {row['problem']}")
    time.sleep(1)
os.makedirs(os.path.dirname(a.out), exist_ok=True)
json.dump({"built": time.strftime("%Y-%m-%d"), "fixes": report}, open(a.out, "w"), indent=1)
print(f"{len(report)} shared fixes tested")
