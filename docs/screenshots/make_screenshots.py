"""Regenerate the README screenshots with sample data.

Usage: start the app (python3 distrodrop.py --no-window --port 8765), then
       python3 docs/screenshots/make_screenshots.py
Requires: pip install playwright && playwright install chromium
"""
import asyncio, json, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
from playwright.async_api import async_playwright
from core.scraper import _fallback_list

OUT = os.path.dirname(os.path.abspath(__file__))
URL = "http://127.0.0.1:8765/"

SYSTEM = {"hardware": {"os": "linux", "os_label": "Linux Mint 22.2", "arch": "x86_64",
          "cpu": "AMD Ryzen 7 7700X 8-Core Processor", "cores": 16, "ram": 32e9, "firmware": "UEFI",
          "secure_boot": "Off", "gpus": ["NVIDIA GeForce RTX 4070"], "gpu_vendors": ["NVIDIA"],
          "admin": False, "apple_silicon": False},
          "flasher": "DistroDrop's built-in writer (with read-back check) via pkexec, run0 or sudo", "iso_dir": "~/.cache/DistroDrop", "version": "0.2.4-beta",
          "report_url": "https://github.com/xjps99/distrodrop-flash-tool/issues/new", "cached_isos": [], "donate_url": "https://ko-fi.com/xjps99"}
ITEMS = _fallback_list()
LATEST = {"cachyos": "261123", "mint": "22.3", "mx": "25.3", "endeavour": "2026.08.15", "debian": "13.4",
          "popos": "24.04", "ubuntu": "26.04", "fedora": "44", "manjaro": "26.1.0", "zorin": "18.1",
          "opensuse": "16.0", "elementary": "8.1", "nixos": "26.05", "arch": "2026.11.01", "kali": "2026.3",
          "bazzite": "stable", "kubuntu": "26.04", "xubuntu": "26.04", "lubuntu": "26.04", "ubuntumate": "26.04",
          "alma": "10.1", "rocky": "10.1", "garuda": "260819", "antix": "26.1", "solus": "4.8",
          "void": "20250202", "alpine": "3.24.1", "tails": "7.18", "gentoo": "20261122", "slackware": "15.0"}
for n, i in enumerate(ITEMS):
    i.pop("fallback", None)
    i["hits"] = int(4800 / (1 + n * 0.35))
    i["latest"] = LATEST.get(i["slug"])
PAGE = "https://www.linuxmint.com/download.php"
DETAIL = {"slug": "mint", "name": "Linux Mint", "based_on": ["Ubuntu (LTS)", "Debian (Stable)"],
          "desktop": ["Cinnamon", "MATE", "Xfce"], "architecture": ["x86_64"],
          "category": ["Desktop", "Beginners", "Live Medium"], "origin": "Ireland", "status": "Active",
          "homepage": "https://linuxmint.com/", "mirrors": [PAGE], "latest": "22.3",
          "description": "Linux Mint is an Ubuntu-based distribution focused on being easy to use, with the "
                         "Cinnamon, MATE and Xfce desktops, full multimedia support and its own tools.",
          "releases": [{"version": "22.3", "date": None}, {"version": "22.2", "date": None}]}
SHA = "a081ab202cfd6a2e0c5c7c4c6d1ac0d4d6e8f9b3c2a1f0e9d8c7b6a5f4e3d2c1"
def c(fn, ver, ed, size, rec=False, why=None):
    return {"url": "https://mirrors.edge.kernel.org/linuxmint/stable/22.3/" + fn, "filename": fn, "version": ver,
            "edition": ed, "arch": "x86_64", "size": size, "checksum_url": "x", "source": "mirrors.edge.kernel.org",
            "signed_by": "Linux Mint", "download_page": PAGE, "slug": "mint", "recommended": rec,
            "compatible": True, "why": why or []}
RESOLVE = {"slug": "mint", "name": "Linux Mint", "method": "links verified by DistroDrop's weekly check (2026-11-28)",
           "error": None, "candidates": [
    c("linuxmint-22.3-cinnamon-64bit.iso", "22.3", "Cinnamon", 2912317440, True, ["Flagship edition", "Matches this PC (x86_64)"]),
    c("linuxmint-22.3-mate-64bit.iso", "22.3", "MATE", 2865823744),
    c("linuxmint-22.3-xfce-64bit.iso", "22.3", "Xfce", 2799648768),
    c("linuxmint-22.2-cinnamon-64bit.iso", "22.2", "Cinnamon", 2900000000)]}
DRIVES = {"error": None, "drives": [
    {"id": "/dev/sdb", "device": "/dev/sdb", "name": "SanDisk Ultra Flair", "size": 32015679488, "bus": "USB",
     "mounts": ["/media/jon/SANDISK"], "labels": ["SANDISK"]},
    {"id": "/dev/sdc", "device": "/dev/sdc", "name": "Samsung BAR Plus", "size": 64023257088, "bus": "USB", "mounts": [], "labels": []},
    {"id": "/dev/sdd", "device": "/dev/sdd", "name": "Kingston DataTraveler", "size": 2002780160, "bus": "USB", "mounts": [], "labels": []}]}
JOB_WRITE = {"id": "demo", "kind": "flash", "phase": "write", "phases": ["download", "verify", "write"],
             "message": "Writing image to SanDisk Ultra Flair", "done": 1912000000, "total": 2912317440,
             "speed": 38400000, "eta": 26, "error": None, "cancellable": False, "ask": None,
             "result": {"status": "signed", "verified": True},
             "log": ["21:58:02 download: Downloading linuxmint-22.3-cinnamon-64bit.iso",
                     "21:59:30 verify: Checking signature",
                     "21:59:41 Signature OK (Linux Mint, key 300F846BA25BAE09); SHA-256 " + SHA,
                     "21:59:44 Unmounting drive", "21:59:46 Writing image to SanDisk Ultra Flair"]}
JOB_DONE = dict(JOB_WRITE, phase="done", message="All done!", done=2912317440,
                result={"status": "signed", "verified": True, "signer": "Linux Mint",
                        "signer_fingerprint": "27DEB15644C6B3CF3BD7D291300F846BA25BAE09", "sha256": SHA,
                        "size": 2912317440, "drive": "SanDisk Ultra Flair", "download_page": PAGE,
                        "path": "~/.cache/DistroDrop/isos/linuxmint-22.3-cinnamon-64bit.iso"})
JOB_UNVERIFIED = {"id": "demo2", "kind": "flash", "phase": "confirm", "phases": ["download", "verify", "confirm", "write"],
                  "message": "This image can't be verified", "done": 0, "total": 0, "speed": 0, "eta": None,
                  "error": None, "cancellable": True, "log": [],
                  "result": {"status": "unverified", "sha256": "5c1e9b0f7d3a2e8c4b6a9d1f0e7c3b2a8d4f6e1c9b7a5d3f2e0c8b6a4d2f1e3c"},
                  "ask": {"kind": "unverified", "title": "This image can't be verified",
                          "why": "The project doesn't publish a checksum or signature for it, so DistroDrop can't confirm it "
                                 "is the genuine, untampered file. Compare the SHA-256 below with the one on the project's "
                                 "website if they list it anywhere, then decide.",
                          "sha256": "5c1e9b0f7d3a2e8c4b6a9d1f0e7c3b2a8d4f6e1c9b7a5d3f2e0c8b6a4d2f1e3c",
                          "download_page": "https://example-os.org/download"}}

async def main():
    async with async_playwright() as p:
        b = await p.chromium.launch()
        pg = await b.new_page(viewport={"width": 1440, "height": 900}, device_scale_factor=1)
        job = {"v": JOB_WRITE}
        routes = {"**/api/system": SYSTEM, "**/api/distros": {"items": ITEMS, "online": True, "index": {"running": False}},
                  "**/api/distro?*": DETAIL, "**/api/resolve?*": RESOLVE, "**/api/drives": DRIVES,
                  "**/api/start": {"id": "demo"}, "**/api/summaries": {}}
        def reply(body):
            async def handler(route):
                await route.fulfill(json=body)
            return handler
        for pat, body in routes.items():
            await pg.route(pat, reply(body))
        async def job_handler(route):
            await route.fulfill(json=job["v"])
        await pg.route("**/api/job?*", job_handler)
        await pg.goto(URL); await pg.wait_for_timeout(1200)
        await pg.screenshot(path=f"{OUT}/1-browse.png")
        await pg.click('.card[data-slug="mint"]'); await pg.wait_for_timeout(900)
        await pg.screenshot(path=f"{OUT}/2-details.png")
        await pg.click("#btnFind"); await pg.wait_for_timeout(900)
        await pg.screenshot(path=f"{OUT}/3-images.png")
        await pg.click("#btnToDrive"); await pg.wait_for_timeout(900)
        await pg.click('.drive[data-id="/dev/sdb"]'); await pg.wait_for_timeout(300)
        await pg.screenshot(path=f"{OUT}/4-drive.png")
        await pg.click("#btnToFlash"); await pg.wait_for_timeout(400)
        await pg.click("#btnFlash"); await pg.fill("#inConfirm", "ERASE"); await pg.wait_for_timeout(200)
        await pg.screenshot(path=f"{OUT}/5-confirm.png")
        await pg.click("#btnGo"); await pg.wait_for_timeout(1500)
        await pg.screenshot(path=f"{OUT}/6-flashing.png")
        job["v"] = JOB_DONE; await pg.wait_for_timeout(1500)
        await pg.screenshot(path=f"{OUT}/7-done.png")
        # an image that can't be verified: DistroDrop stops and asks before writing
        await pg.evaluate("clearTimeout(S.jobPoll); S.distro={slug:'exampleos',name:'ExampleOS'}; S.cand={filename:'exampleos-3.2-amd64.iso',version:'3.2',edition:'Standard'}; updateRail(); renderJob(" + json.dumps(JOB_UNVERIFIED) + ")")
        await pg.wait_for_timeout(500)
        await pg.screenshot(path=f"{OUT}/8-unverified.png")
        # nothing found: guided 'find the download page' box
        await pg.evaluate("S.distro={slug:'puppy',name:'Puppy Linux'}; S.cand=null; go(2); $('#imgTitle').textContent='Puppy Linux'; "
                          "S.res={slug:'puppy',name:'Puppy Linux',candidates:[],error:'No images found automatically.',"
                          "homepage:'https://puppylinux-woof-ce.github.io/',mirrors:['https://puppylinux-woof-ce.github.io/index.html#download']}; renderImages()")
        await pg.wait_for_timeout(500)
        await pg.screenshot(path=f"{OUT}/9-find-download.png")
        await b.close()

asyncio.run(main())
