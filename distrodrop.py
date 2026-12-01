#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Jon Smith
"""DistroDrop Flash Tool – pick a Linux distro, download it, verify it and flash it to USB.

Run:  python3 distrodrop.py            (opens the UI in a native window or your browser)
      python3 distrodrop.py --no-window (just print the local URL)
"""
from __future__ import annotations

import argparse
import json
import mimetypes
import re
import os
import secrets
import socket
import sys
import threading
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

if getattr(sys, "frozen", False):
    # Bundled build (PyInstaller / AppImage): data lives in the unpack dir, and child
    # processes (lsblk, pkexec, xdg-open, dd…) must not inherit the bundle's libraries.
    HERE = getattr(sys, "_MEIPASS", HERE)
    for var in ("LD_LIBRARY_PATH", "DYLD_LIBRARY_PATH"):
        orig = os.environ.pop(var + "_ORIG", None)
        if orig is not None:
            os.environ[var] = orig
        else:
            os.environ.pop(var, None)

from core import datasource, drives, hardware, jobs, osinfo, resolver, scraper  # noqa: E402
from core.util import OS_NAME, iso_dir, iso_dir_status, log, log_path  # noqa: E402
from core import storage  # noqa: E402

WEB = os.path.join(HERE, "web")
TOKEN = secrets.token_urlsafe(24)
VERSION = "0.2.4-beta"


class Handler(BaseHTTPRequestHandler):
    server_version = "DistroDrop/" + VERSION

    def log_message(self, *a):  # keep the terminal quiet
        pass

    # ----------------------------------------------------------- plumbing
    def _send(self, code, body: bytes, ctype="application/json"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj).encode())

    def _host_ok(self):
        host = (self.headers.get("Host") or "").split(":")[0]
        return host in ("127.0.0.1", "localhost")  # blocks DNS-rebinding attacks

    def _auth(self):
        return self._host_ok() and secrets.compare_digest(self.headers.get("X-Token", ""), TOKEN)

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"{}") if n else {}

    # ----------------------------------------------------------- routes
    def do_GET(self):
        if not self._host_ok():
            return self._send(403, b"forbidden", "text/plain")
        u = urllib.parse.urlparse(self.path)
        q = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
        if u.path.startswith("/logo/") and u.path.endswith(".png"):
            slug = u.path[6:-4]
            bundled = os.path.join(WEB, "logos", slug + ".png")
            if scraper.SLUG_RE.match(slug) and os.path.isfile(bundled):   # shipped with the app
                with open(bundled, "rb") as f:
                    data = f.read()
            else:
                data = scraper.logo(slug)                                 # fetched + cached
            if not data:
                return self._send(404, b"", "image/png")
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "max-age=86400")
            self.end_headers()
            self.wfile.write(data)
            return None
        if u.path.startswith("/api/"):
            if not self._auth():
                return self._json({"error": "unauthorized"}, 401)
            try:
                return self._json(self.api_get(u.path, q))
            except Exception as e:  # noqa: BLE001
                return self._json({"error": str(e)}, 500)
        return self.static(u.path)

    def do_POST(self):
        if not self._auth():
            return self._json({"error": "unauthorized"}, 401)
        u = urllib.parse.urlparse(self.path)
        try:
            return self._json(self.api_post(u.path, self._body()))
        except Exception as e:  # noqa: BLE001
            return self._json({"error": str(e)}, 500)

    def static(self, path):
        if path in ("", "/"):
            path = "/index.html"
        full = os.path.normpath(os.path.join(WEB, path.lstrip("/")))
        if not full.startswith(WEB) or not os.path.isfile(full):
            return self._send(404, b"not found", "text/plain")
        with open(full, "rb") as f:
            data = f.read()
        if full.endswith("index.html"):
            data = data.replace(b"__TOKEN__", TOKEN.encode())
        ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype.endswith("javascript"):
            ctype += "; charset=utf-8"
        self._send(200, data, ctype)

    def api_get(self, path, q):
        if path == "/api/system":
            hw = hardware.probe()
            return {"hardware": hw, "flasher": jobs.flash_command_label(), "iso_dir": iso_dir(), "report_url": "https://github.com/xjps99/distrodrop-flash-tool/issues/new?template=bug_report.yml", **iso_dir_status(), "iso_summary": storage.summary(), "osinfo": osinfo.info(), "data": datasource.info(),
                    "version": VERSION, "cached_isos": jobs.cached_isos(), "donate_url": datasource.donate_url()}
        if path == "/api/distros":
            items, online = scraper.all_distros()
            return {"items": items, "online": online, "catalog_date": datasource.info()["catalog"], "log": log_path()}
        if path == "/api/distro":
            return scraper.details(q["slug"])
        if path == "/api/resolve":
            res = resolver.resolve(q["slug"])
            resolver.recommend(res["candidates"], hardware.probe(), q.get("arch"))
            return res
        if path == "/api/drives":
            return drives.list_drives()
        if path == "/api/job":
            j = jobs.JOBS.get(q.get("id", ""))
            return j.to_dict() if j else {"error": "no such job"}
        raise ValueError("unknown endpoint " + path)

    def api_post(self, path, b):
        if path == "/api/summaries":
            return scraper.summaries(list(b.get("slugs") or []))
        if path == "/api/resolve_url":
            slug = b.get("slug") or None
            if slug and not scraper.SLUG_RE.match(slug):
                raise ValueError("bad distro id")
            res = resolver.resolve_url(b["url"].strip(), slug)
            resolver.recommend(res["candidates"], hardware.probe(), b.get("arch"))
            return res
        if path == "/api/open":
            # open a web page in the user's real browser (download pages, share-a-fix form)
            u = (b.get("url") or "").strip()
            if not re.match(r"^https?://[^\s]+$", u):
                raise ValueError("Only web addresses can be opened.")
            webbrowser.open(u)
            return {"ok": True}
        if path == "/api/forget_source":
            slug = b.get("slug") or ""
            data = resolver.user_sources()
            if data.pop(slug, None) is not None:
                with open(resolver._user_sources_path(), "w", encoding="utf-8") as f:
                    json.dump(data, f, indent=1)
            return {"ok": True}
        if path == "/api/local_iso":
            return jobs.local_info(b["path"])
        if path == "/api/start":
            drive_id = b.get("drive_id")
            if drive_id:
                d = drives.find(drive_id)
                if not d:
                    raise ValueError("Drive not found or not removable.")
                if (b.get("confirm") or "").strip().upper() != "ERASE":
                    raise ValueError("Confirmation text did not match.")
            j = jobs.start_pipeline(b.get("candidate"), b.get("local_path"), drive_id)
            return {"id": j.id}
        if path == "/api/storage":
            busy = [j for j in jobs.JOBS.values() if j.phase not in ("done", "error", "cancelled")]
            if busy:
                raise ValueError("Wait for the current download or flash to finish before changing the folder.")
            return storage.set_iso_dir(str(b.get("iso_dir") or ""), bool(b.get("move")))
        if path == "/api/pick-folder":
            return {"path": storage.pick_folder(str(b.get("start") or ""))}
        if path == "/api/open-folder":
            storage.open_folder(iso_dir())
            return {"ok": True}
        if path == "/api/password":
            if not jobs.give_password(b.get("id", ""), str(b.get("password", ""))):
                raise ValueError("Nothing is waiting for a password.")
            return {"ok": True}
        if path == "/api/confirm":
            if not jobs.answer(b.get("id", ""), bool(b.get("ok"))):
                raise ValueError("Nothing is waiting for confirmation.")
            return {"ok": True}
        if path == "/api/cancel":
            return {"ok": jobs.request_cancel(b.get("id", ""))}
        if path == "/api/restart":
            j = jobs.restart(b.get("id", ""), bool(b.get("fresh")))
            return {"id": j.id}
        if path == "/api/quit":
            threading.Timer(0.3, lambda: os._exit(0)).start()
            return {"ok": True}
        if path == "/api/refresh":
            datasource.refresh_soon(force=True)
            items, online = scraper.all_distros()
            return {"items": items, "online": online, "catalog_date": datasource.info()["catalog"], "log": log_path()}
        raise ValueError("unknown endpoint " + path)


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def main():
    if "--selftest-net" in sys.argv:   # CI: prove the packaged app can make secure connections the way downloads do
        from core import mirrors, util
        import ssl as _ssl
        dp = _ssl.get_default_verify_paths()
        print("default CA paths:", dp.cafile, dp.capath)
        ok = True
        # GitHub must work (it's the app's own data). SourceForge is a third party that's sometimes slow or
        # rate-limits CI machines: retried, and only a warning.
        for url, required in (("https://raw.githubusercontent.com/xjps99/distrodrop-data/main/app.json", True),
                              ("https://github.com/xjps99/distrodrop-flash-tool/releases/download/v0.2.3-beta/DistroDrop-0.2.3-beta-SHA256SUMS.txt", True),
                              ("https://downloads.sourceforge.net/project/sevenzip/7-Zip/24.09/7z2409.exe", False)):
            speed = None
            for _ in range(3):
                speed = mirrors.probe(url, None, nbytes=200_000, timeout=20, deadline=15)
                if speed:
                    break
            print(("OK  " if speed else "FAIL" if required else "WARN"), url, f"{speed / 1024:.0f} KB/s" if speed else "", flush=True)
            ok = ok and (bool(speed) or not required)
        print("CA bundle in use:", util._CA_STATE["cafile"] or "default")
        sys.exit(0 if ok else 1)
    if "--flash-helper" in sys.argv:   # elevated Linux writer (see core/writer.py)
        from core import writer
        sys.exit(writer.main(sys.argv[sys.argv.index("--flash-helper") + 1:]))
    ap = argparse.ArgumentParser(description="DistroDrop Flash Tool")
    ap.add_argument("--port", type=int, default=0)
    ap.add_argument("--no-window", action="store_true", help="don't open a window/browser")
    ap.add_argument("--browser", action="store_true", help="use the default browser instead of a native window")
    a = ap.parse_args()

    port = a.port or free_port()
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    url = f"http://127.0.0.1:{port}/"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    print(f"\n  DistroDrop Flash Tool {VERSION} running at {url}\n  OS: {OS_NAME}   (Ctrl+C to quit)\n"
          f"  Log: {log_path()}\n", flush=True)
    log(f"start {VERSION} on {OS_NAME} (frozen={getattr(sys, 'frozen', False)})")

    if a.no_window:
        pass
    elif not a.browser:
        try:
            import webview  # pywebview, optional
            storage.WINDOW = webview.create_window("DistroDrop Flash Tool", url, width=1280, height=820, min_size=(980, 640),
                                  background_color="#0b0d12")
            webview.start()
            return
        except ImportError:
            webbrowser.open(url)
        except Exception as e:  # noqa: BLE001
            print("Native window unavailable (", e, ") – opening browser", flush=True)
            webbrowser.open(url)
    else:
        webbrowser.open(url)
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        print("bye")


if __name__ == "__main__":
    main()
