"""Run the real ISO resolver against every distro in data/catalog.json and report what users would get.

python3 tools/audit_downloads.py [--workers 8] [--limit N]
Writes docs/download-audit.md (human report) and docs/download-audit.json (raw results).
"""
import argparse, concurrent.futures as cf, json, os, sys, time
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
from core import jobs, mirrors, resolver, scraper  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--workers", type=int, default=8)
ap.add_argument("--limit", type=int, default=0)
a = ap.parse_args()

items = json.load(open(os.path.join(ROOT, "data", "catalog.json"), encoding="utf-8"))["items"]
items = [i for i in items if not scraper.is_mobile_only(i)]
if a.limit:
    items = items[:a.limit]


resolver.FRESH_SEARCH = True
# Never hit DistroWatch from the audit: use the catalog's homepage + mirror links instead
scraper.details = lambda slug, force=False: scraper.offline_details(slug)
resolver.scraper.details = scraper.details


MIN_SPEED = 100 * 1024   # a mirror slower than this from a GitHub runner is dropped if a faster one exists


def rank_mirrors(x):
    """Sample every mirror of a file, drop broken ones and crawlers, fastest first."""
    urls = list(dict.fromkeys([x["url"]] + list(x.get("alt_urls") or [])))[:8]
    with cf.ThreadPoolExecutor(max_workers=len(urls)) as ex:
        speeds = list(ex.map(lambda u: mirrors.probe(u, x.get("size"), nbytes=4 << 20, timeout=12, deadline=10), urls))
    good = sorted([(s, u) for s, u in zip(speeds, urls) if s], key=lambda t: -t[0])
    if not good:
        return
    best = good[0][0]
    keep = [u for s_, u in good if s_ >= MIN_SPEED or s_ == best]
    if keep[0] != x["url"]:
        x.pop("final_url", None)
    x["url"], x["alt_urls"] = keep[0], keep[1:6]
    x["mirror_kbps"] = int(best / 1024)
    x["mirrors_checked"] = True


def check(it):
    t0 = time.time()
    try:
        r = resolver.resolve(it["slug"])
        c = r["candidates"]
        live = [x for x in c if x.get("size")]
        for x in live[:6]:   # record the publisher's checksum: the app warns if it later changes
            try:
                x["published_sha256"] = jobs.find_sha256(x)
            except Exception:  # noqa: BLE001
                pass
        for x in live[:6]:
            try:
                rank_mirrors(x)
            except Exception:  # noqa: BLE001
                pass
        top = live[0] if live else {}
        res = {"method": r["method"], "found": len(c), "live": len(live), "error": r["error"],
               "candidates": [{k: x[k] for k in resolver.CAND_KEYS if x.get(k) not in (None, "", [])} for x in live[:30]],
               "sample": [x["url"] for x in (live or c)[:2]],
               "archs": sorted({x["arch"] for x in live or c}),
               "mirrors": 1 + len(top.get("alt_urls") or []) if top else 0,
               "kbps": top.get("mirror_kbps")}
    except Exception as e:  # noqa: BLE001
        res = {"method": "crash", "found": 0, "live": 0, "error": f"{type(e).__name__}: {e}", "sample": [], "archs": []}
    res.update(slug=it["slug"], name=it["name"], rank=it.get("rank"), status=it.get("status") or "",
               secs=round(time.time() - t0, 1))
    res["result"] = "ok" if res["live"] else "unverified" if res["found"] else "none"
    return res


results, done = [], 0
with cf.ThreadPoolExecutor(max_workers=a.workers) as ex:
    for res in ex.map(check, items):
        results.append(res)
        done += 1
        if done % 25 == 0:
            n = {k: sum(r["result"] == k for r in results) for k in ("ok", "unverified", "none")}
            print(f"{done}/{len(items)}  ok={n['ok']} unverified={n['unverified']} none={n['none']}", flush=True)

results.sort(key=lambda r: (r["rank"] is None, r["rank"] or 0, r["name"].lower()))
os.makedirs(os.path.join(ROOT, "docs"), exist_ok=True)
# links.json for the public data repo: every distro with working images, and how they were found
links = {"built": time.strftime("%Y-%m-%d"), "distros": {
    r["slug"]: {"method": r["method"], "candidates": r["candidates"]} for r in results if r["result"] == "ok"}}
os.makedirs(os.path.join(ROOT, "out"), exist_ok=True)
with open(os.path.join(ROOT, "out", "links.json"), "w", encoding="utf-8") as f:
    json.dump(links, f, separators=(",", ":"), ensure_ascii=False)
for r in results:
    r.pop("candidates", None)
with open(os.path.join(ROOT, "docs", "download-audit.json"), "w", encoding="utf-8") as f:
    json.dump({"date": time.strftime("%Y-%m-%d"), "results": results}, f, indent=1, ensure_ascii=False)


def table(rows, extra):
    out = ["| Rank | Distro | Status | " + extra + " |", "|---:|---|---|---|"]
    for r in rows:
        detail = (r["error"] or "")[:90] if extra == "Error" else f'{r["method"]}: {r["found"]} links'
        out.append(f'| {r["rank"] or "–"} | {r["name"]} (`{r["slug"]}`) | {r["status"]} | {detail} |')
    return out


active = lambda r: r["status"].lower().startswith("active") or not r["status"]  # noqa: E731
counts = {k: sum(r["result"] == k for r in results) for k in ("ok", "unverified", "none")}
by_method = {}
for r in results:
    if r["result"] == "ok":
        by_method[r["method"]] = by_method.get(r["method"], 0) + 1
md = [f"# Download audit — {time.strftime('%Y-%m-%d')}", "",
      f"The app's ISO resolver was run against all {len(results)} DistroWatch distributions.", "",
      "| Result | Distros |", "|---|---:|",
      f"| Working images found | {counts['ok']} |",
      f"| Links found but none reachable | {counts['unverified']} |",
      f"| Nothing found | {counts['none']} |", "",
      "Working images by source: " + ", ".join(f"{k} {v}" for k, v in sorted(by_method.items(), key=lambda x: -x[1])), "",
      "## Nothing found — active distros (most popular first)", ""]
md += table([r for r in results if r["result"] == "none" and active(r)], "Error")
md += ["", "## Links found but none reachable — active distros", ""]
md += table([r for r in results if r["result"] == "unverified" and active(r)], "Source")
single = [r for r in results if r["result"] == "ok" and r.get("mirrors") == 1]
slow = sorted([r for r in results if r["result"] == "ok" and r.get("kbps") is not None and r["kbps"] < 1024],
              key=lambda r: r["kbps"])
md += ["", f"## Single-source downloads ({len(single)}) — no backup mirror if this server stalls", ""]
md += [f'- {r["name"]} (`{r["slug"]}`): {r["sample"][0].split("/")[2] if r["sample"] else ""}'
       f'{" — " + str(r["kbps"]) + " KB/s" if r.get("kbps") else ""}' for r in single]
md += ["", f"## Slowest fastest-mirror (under 1 MB/s from GitHub's US runners) ({len(slow)})", ""]
md += [f'- {r["name"]} (`{r["slug"]}`): {r["kbps"]} KB/s via {r["sample"][0].split("/")[2] if r["sample"] else ""}'
       for r in slow]
md += ["", "## Nothing found — discontinued / dormant distros", ""]
md += table([r for r in results if r["result"] == "none" and not active(r)], "Error")
with open(os.path.join(ROOT, "docs", "download-audit.md"), "w", encoding="utf-8") as f:
    f.write("\n".join(md) + "\n")
summary = os.environ.get("GITHUB_STEP_SUMMARY")
if summary:
    with open(summary, "a", encoding="utf-8") as f:
        f.write("\n".join(md[:12]) + "\n")
print(f"done: ok={counts['ok']} unverified={counts['unverified']} none={counts['none']}")
