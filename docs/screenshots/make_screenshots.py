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
          "flasher": "dd (coreutils) via pkexec/sudo", "iso_dir": "~/.cache/DistroDrop", "version": "0.1.3-alpha",
          "cached_isos": []}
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
DETAIL = {"slug": "popos", "name": "Pop!_OS", "based_on": ["Ubuntu (LTS)"], "desktop": ["COSMIC"],
          "architecture": ["aarch64", "x86_64"], "category": ["Desktop", "Gaming", "Beginners", "Developers"], "origin": "USA",
          "status": "Active", "homepage": "https://system76.com/pop/",
          "description": "Pop!_OS is an Ubuntu-based distribution developed by System76. It ships with the "
                         "COSMIC desktop, offers dedicated ISO images with NVIDIA drivers, and focuses on "
                         "creators, developers and gamers.",
          "releases": [{"version": "24.04", "date": None}, {"version": "22.04", "date": None}],
          "mirrors": [], "latest": "24.04"}
def c(fn, ver, ed, arch, size, rec=False, why=None):
    return {"url": "https://iso.pop-os.org/" + fn, "filename": fn, "version": ver, "edition": ed, "arch": arch,
            "size": size, "sha256": "x", "source": "api.pop-os.org", "recommended": rec,
            "compatible": arch == "x86_64", "why": why or []}
RESOLVE = {"slug": "popos", "name": "Pop!_OS", "method": "official release source", "error": None, "candidates": [
    c("pop-os_24.04_amd64_nvidia_29.iso", "24.04", "NVIDIA", "x86_64", 3674210304, True, ["Includes NVIDIA drivers for your GPU"]),
    c("pop-os_24.04_amd64_intel_29.iso", "24.04", "Intel / AMD", "x86_64", 3471862784),
    c("pop-os_22.04_amd64_nvidia_51.iso", "22.04", "NVIDIA", "x86_64", 3112960000),
    c("pop-os_22.04_amd64_intel_51.iso", "22.04", "Intel / AMD", "x86_64", 2873098240),
    c("pop-os_24.04_arm64_intel_4.iso", "24.04", "Intel / AMD", "aarch64", 3045064704)]}
DRIVES = {"error": None, "drives": [
    {"id": "/dev/sdb", "device": "/dev/sdb", "name": "SanDisk Ultra Flair", "size": 32015679488, "bus": "USB",
     "mounts": ["/media/jon/SANDISK"], "labels": ["SANDISK"]},
    {"id": "/dev/sdc", "device": "/dev/sdc", "name": "Samsung BAR Plus", "size": 64023257088, "bus": "USB", "mounts": [], "labels": []},
    {"id": "/dev/sdd", "device": "/dev/sdd", "name": "Kingston DataTraveler", "size": 2002780160, "bus": "USB", "mounts": [], "labels": []}]}
JOB_WRITE = {"id": "demo", "kind": "flash", "phase": "write", "phases": ["download", "verify", "write"],
             "message": "Writing image to SanDisk Ultra Flair", "done": 2312000000, "total": 3674210304,
             "speed": 38400000, "eta": 35, "error": None, "result": {"verified": True}, "cancellable": False,
             "log": ["17:58:02 download: Downloading pop-os_24.04_amd64_nvidia_29.iso",
                     "17:59:40 verify: Verifying SHA-256 checksum", "17:59:52 Checksum OK e0e5644c274976f7…",
                     "17:59:58 Unmounting drive", "18:00:01 Writing image to SanDisk Ultra Flair"]}
JOB_DONE = dict(JOB_WRITE, phase="done", message="All done!", done=3674210304,
                result={"verified": True, "size": 3674210304, "drive": "SanDisk Ultra Flair",
                        "path": "~/.cache/DistroDrop/isos/pop-os_24.04_amd64_nvidia_29.iso"})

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
        await pg.click('.card[data-slug="popos"]'); await pg.wait_for_timeout(900)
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
        await b.close()

asyncio.run(main())
