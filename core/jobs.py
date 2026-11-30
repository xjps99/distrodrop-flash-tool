# SPDX-License-Identifier: GPL-3.0-or-later
"""Background jobs: download → verify → flash, with live progress for the UI."""
from __future__ import annotations

import hashlib
import os
import re
import shlex
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.parse
import urllib.request
import sys
import uuid

import json

from . import compress, drives, mirrors, signatures
from .hardware import is_admin
from .util import OS_NAME, _ua_for, app_dir, http_text, iso_dir, log, open_request

JOBS: dict[str, "Job"] = {}


class Cancelled(Exception):
    pass


class Job:
    def __init__(self, kind: str):
        self.id = uuid.uuid4().hex[:12]
        self.kind = kind
        self.phase = "queued"     # download | verify | unmount | write | sync | done | error
        self.phases: list[str] = []
        self.message = ""
        self.done_bytes = 0
        self.total_bytes = 0
        self.speed = 0.0
        self.error: str | None = None
        self.result: dict = {}
        self.cancel = False
        self.cancellable = True
        self.started = time.time()
        self.log: list[str] = []
        self.ask: dict | None = None       # set while waiting for the user to confirm something
        self.answer: bool | None = None
        self.need_password = False         # Linux without a desktop password dialog: ask in the app
        self.password: str | None = None
        self.conn = None                   # the open HTTP response, closed on cancel to unblock a stalled read
        self.cur_url = ""                  # server currently being downloaded from
        self.params: dict = {}             # how the job was started, for Resume / Start over
        self.thread: threading.Thread | None = None
        JOBS[self.id] = self

    def set_phase(self, phase, message="", total=0):
        self.phase, self.message = phase, message
        self.done_bytes, self.total_bytes, self.speed = 0, total, 0.0
        self.note(f"{phase}: {message}")

    def note(self, line):
        self.log.append(time.strftime("%H:%M:%S ") + line)
        self.log = self.log[-200:]
        log(f"job {self.id} [{self.phase}] {line}")    # also in distrodrop.log, for diagnosing hangs

    def check(self):
        if self.cancel and self.cancellable:
            raise Cancelled()

    def finished(self) -> bool:
        return self.phase in ("done", "error", "cancelled")

    def to_dict(self):
        eta = None
        if self.speed > 0 and self.total_bytes:
            eta = max(0, (self.total_bytes - self.done_bytes) / self.speed)
        return {"id": self.id, "kind": self.kind, "phase": self.phase, "phases": self.phases,
                "message": self.message, "done": self.done_bytes, "total": self.total_bytes,
                "speed": self.speed, "eta": eta, "error": self.error, "result": self.result,
                "cancellable": self.cancellable, "log": self.log[-200:], "ask": self.ask,
                "need_password": self.need_password}

    def confirm(self, question: dict) -> bool:
        """Pause the pipeline until the user answers in the UI (or cancels)."""
        self.ask, self.answer = question, None
        self.set_phase("confirm", question.get("title", "Waiting for confirmation"))
        while self.answer is None:
            self.check()
            time.sleep(0.3)
        self.ask = None
        return bool(self.answer)


class Meter:
    """Exponentially smoothed throughput."""

    def __init__(self, job: Job):
        self.job, self.t, self.b = job, time.time(), job.done_bytes

    def update(self, done):
        self.job.done_bytes = done
        now = time.time()
        if now - self.t >= 0.5:
            inst = (done - self.b) / (now - self.t)
            self.job.speed = inst if not self.job.speed else self.job.speed * 0.7 + inst * 0.3
            self.t, self.b = now, done


# --------------------------------------------------------------------------- checksums
def find_sha256(c: dict) -> str | None:
    if c.get("sha256"):
        return c["sha256"].lower()
    fn = c["filename"]
    tries = [c.get("checksum_url")] if c.get("checksum_url") else []
    # the server the image actually came from first (mirrors carry the checksum files too); a stalled
    # primary shouldn't hold up the check
    for url in dict.fromkeys(u for u in (c.get("_downloaded_from"), c.get("final_url"), c["url"]) if u):
        base = url.rsplit("/", 1)[0] + "/"
        tries += [url + ".sha256", url + ".sha256sum", base + "SHA256SUMS", base + "sha256sum.txt",
                  base + "sha256sums.txt", base + "SHA256SUMS.txt", base + "CHECKSUM"]
    dead_hosts = set()
    for t in dict.fromkeys(tries):
        h = t.split("/")[2] if "//" in t else t
        if h in dead_hosts:
            continue
        try:
            text, _ = http_text(t, timeout=10)
        except (TimeoutError, OSError) as e:
            if "timed out" in str(e).lower() or isinstance(e, TimeoutError):
                dead_hosts.add(h)        # one timeout is enough: skip that server's other file names
            continue
        except Exception:
            continue
        for line in text.splitlines():
            if fn not in line:
                continue
            m = re.search(r"\b([a-fA-F0-9]{64})\b", line)
            if m:
                return m.group(1).lower()
        # single-hash files: just the hash, or one "hash  some-other-name.iso" line
        # (e.g. Garuda's latest.iso.sha256 names the dated file, not "latest.iso")
        hashes = set(re.findall(r"\b([a-fA-F0-9]{64})\b", text))
        if len(hashes) == 1 and (t == c.get("checksum_url") or t.startswith(url)):
            return hashes.pop().lower()
    return None


# --------------------------------------------------------------------------- download
def download(job: Job, c: dict) -> str:
    """Download, falling back to alternate mirrors if one fails."""
    urls = [c.get("final_url") or c["url"]] + [u for u in c.get("alt_urls", []) if u != c["url"]]
    dest = os.path.join(iso_dir(), _safe_name(c))
    if len(urls) > 1 and not os.path.exists(dest):
        job.set_phase("download", "Finding the fastest mirror…", c.get("size") or 0)
        urls = mirrors.order(urls, c.get("size"))
        job.check()
        job.note("Starting with " + mirrors.host(urls[0]))
    last = None
    for i, u in enumerate(urls):
        try:
            if i:
                job.note(f"Trying mirror {i + 1}: {u.split('/')[2]}")
            return _download_one(job, c, u, has_fallback=i < len(urls) - 1)
        except Cancelled:
            raise
        except SlowMirror as e:
            if job.cancel:
                raise Cancelled()
            last = e
            mirrors.record(u, slow=True)
            job.note(f"{u.split('/')[2]} is too slow ({e}); switching mirror, keeping what's downloaded")
        except Exception as e:  # noqa: BLE001
            if job.cancel:                 # closing the connection on cancel surfaces as a read error
                raise Cancelled()
            last = e
            mirrors.record(u, failed=True)
            job.note(f"Mirror failed ({u.split('/')[2]}): {e}")
    raise last or RuntimeError("Download failed")


class SlowMirror(RuntimeError):
    pass


SLOW_WINDOW = 60          # seconds
SLOW_MIN_BYTES = 3 << 20  # under ~50 KB/s for a whole minute counts as stalled


def _safe_name(c: dict) -> str:
    safe = re.sub(r"[^\w.\-+]", "_", c["filename"]) or "image.iso"
    if not (safe.lower().endswith((".iso", ".img")) or compress.compression_of(safe)):
        safe += ".iso"
    return safe


def _download_one(job: Job, c: dict, url: str, has_fallback: bool = False) -> str:
    dest = os.path.join(iso_dir(), _safe_name(c))
    part = dest + ".part"
    expected = c.get("size")
    if os.path.exists(dest) and (not expected or os.path.getsize(dest) == expected):
        job.note("Using cached image " + dest)
        return dest
    have = os.path.getsize(part) if os.path.exists(part) else 0
    host = url.split("/")[2] if "//" in url else url
    job.set_phase("download", f"Connecting to {host}…", expected or 0)
    job.note(f"Connecting to {host}" + (f" (resuming at {have // (1 << 20)} MB)" if have else ""))
    headers = {"User-Agent": _ua_for(url), "Accept-Encoding": "identity"}
    if have:
        headers["Range"] = f"bytes={have}-"
    req = urllib.request.Request(url, headers=headers)
    # a server that doesn't answer at all: give up sooner when there's another mirror to try
    job.check()
    job.cur_url = url
    with open_request(req, timeout=20 if has_fallback else 45) as r:
        job.conn = r
        job.check()                     # cancelled while we were waiting for the server
        final_host = r.geturl().split("/")[2] if "//" in r.geturl() else host
        job.message = f"Downloading {c['filename']} from {final_host}"
        job.note(f"Connected to {final_host} (HTTP {r.status})")
        if have and r.status != 206:
            have = 0  # server ignored Range; restart
        total = None
        cr = r.headers.get("Content-Range")
        if cr and "/" in cr:
            total = int(cr.split("/")[-1])
        elif r.headers.get("Content-Length"):
            total = int(r.headers["Content-Length"]) + have
        ctype = r.headers.get("Content-Type", "")
        if "text/html" in ctype:
            raise RuntimeError("The server returned a web page instead of an ISO. "
                               "Open the project's download page and paste a direct link.")
        job.total_bytes = total or expected or 0
        job.done_bytes = have
        m = Meter(job)
        start_t, start_b = time.time(), have
        win_t, win_b = time.time(), have
        with open(part, "ab" if have else "wb") as f:
            while True:
                job.check()
                # read1 returns whatever has arrived, so progress shows even on a slow server
                chunk = r.read1(256 * 1024) if hasattr(r, "read1") else r.read(256 * 1024)
                if not chunk:
                    break
                f.write(chunk)
                have += len(chunk)
                m.update(have)
                now = time.time()
                if now - win_t >= SLOW_WINDOW:
                    if has_fallback and have - win_b < SLOW_MIN_BYTES:
                        raise SlowMirror(f"only {(have - win_b) // 1024} KB in the last minute")
                    win_t, win_b = now, have
    if have - start_b > (8 << 20):
        mirrors.record(url, speed=(have - start_b) / max(time.time() - start_t, 0.1))
    if job.total_bytes and have != job.total_bytes:
        raise RuntimeError(f"Download incomplete ({have} of {job.total_bytes} bytes). Try again to resume.")
    os.replace(part, dest)
    return dest


def verify(job: Job, path: str, c: dict | None):
    """Hash the image and check it as strongly as the publisher allows.

    status: signed     - the publisher's OpenPGP signature checks out (signed checksum file or image signature)
            verified   - matches the SHA-256 the publisher lists next to the download
            recorded   - no checksum published today, but matches the one DistroDrop's weekly check recorded
            unverified - nothing to check against
            changed    - the publisher's checksum differs from the one recorded by the weekly check
    A bad signature or a checksum mismatch deletes the file and stops.
    """
    c = c or {}
    res = job.result
    chk = None
    if c.get("url"):
        try:
            chk = signatures.prepare(c.get("slug"), c.get("final_url") or c["url"], c.get("filename", os.path.basename(path)))
        except signatures.SignatureError as e:
            _discard(path)
            raise RuntimeError(f"{e}. The download has been deleted; it may have been tampered with.") from e
    published = None
    if c.get("url") and not (chk and chk.expected_sha):
        published = find_sha256(c)
    seen, seen_date = c.get("seen_sha256"), c.get("seen_date")

    size = os.path.getsize(path)
    job.set_phase("verify", "Checking signature" if chk else "Computing SHA-256", size)
    h, done, m = hashlib.sha256(), 0, Meter(job)
    with open(path, "rb") as f:
        while True:
            job.check()
            b = f.read(4 * 1024 * 1024)
            if not b:
                break
            h.update(b)
            if chk:
                chk.feed(b)
            done += len(b)
            m.update(done)
    actual = h.hexdigest()
    res.update(sha256=actual, publisher_sha256=(chk.expected_sha if chk else published), seen_sha256=seen,
               seen_date=seen_date, download_page=c.get("download_page"))

    if chk:
        try:
            fpr = chk.finish(actual)
        except signatures.SignatureError as e:
            _discard(path)
            raise RuntimeError(f"{e}. The download has been deleted; it may have been tampered with.") from e
        res.update(status="signed", signer=chk.label, signer_fingerprint=fpr, verified=True)
        job.note(f"Signature OK ({chk.label}, key {fpr[-16:]}); SHA-256 {actual}")
        return
    if published:
        if actual != published:
            _discard(path)
            raise RuntimeError("Checksum mismatch: this download doesn't match the SHA-256 its publisher lists. "
                               "It was corrupted or tampered with and has been deleted. Please retry.")
        if seen and seen != published:
            res.update(status="changed", verified=True)
            job.note(f"Publisher's checksum changed since {seen_date}: was {seen}, now {published}")
        else:
            res.update(status="verified", verified=True)
            job.note("Checksum OK " + actual)
        return
    if seen:
        if actual == seen:
            res.update(status="recorded", verified=True)
            job.note(f"Matches the checksum recorded by DistroDrop's weekly check ({seen_date})")
        else:
            res.update(status="changed", verified=False)
            job.note(f"Differs from the checksum recorded on {seen_date} ({seen}); actual {actual}")
        return
    res.update(status="unverified", verified=None)
    job.note("No published checksum or signature; SHA-256 " + actual)


def hash_only(job: Job, path: str):
    """Local files: nothing to verify against, but show the user their SHA-256."""
    size = os.path.getsize(path)
    job.set_phase("verify", "Computing SHA-256", size)
    h, done, m = hashlib.sha256(), 0, Meter(job)
    with open(path, "rb") as f:
        while True:
            job.check()
            b = f.read(4 * 1024 * 1024)
            if not b:
                break
            h.update(b)
            done += len(b)
            m.update(done)
    job.result.update(sha256=h.hexdigest(), status="local", verified=None)


def _discard(path: str):
    try:
        os.remove(path)
    except OSError:
        pass


NEEDS_OK = {
    "unverified": ("This image can't be verified",
                   "The project doesn't publish a checksum or signature for it, so DistroDrop can't confirm it is the "
                   "genuine, untampered file. Compare the SHA-256 below with the one on the project's website if they "
                   "list it anywhere, then decide."),
    "changed": ("The publisher's checksum has changed",
                "The checksum for this exact file name is different from the one DistroDrop's weekly check recorded. "
                "Projects don't normally change a released file, so this can be a sign of tampering. Only continue if "
                "the project has announced a re-spin."),
}


# --------------------------------------------------------------------------- flashing
def _sq(s: str) -> str:  # PowerShell single-quote escape
    return "'" + s.replace("'", "''") + "'"


def self_cmd() -> list[str]:
    """How to start this app again as another user (root can't read the user's AppImage FUSE mount)."""
    appimage = os.environ.get("APPIMAGE")
    if appimage and os.path.exists(appimage):
        return [appimage, "--appimage-extract-and-run"]
    if getattr(sys, "frozen", False):
        return [sys.executable]
    return [sys.executable, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "distrodrop.py")]


def linux_helper_cmd(iso: str, dev: str, logf: str) -> list[str]:
    return self_cmd() + ["--flash-helper", iso, dev, logf]


def linux_elevators() -> list[list[str]]:
    """Ways to become root, best first. pkexec and run0 show the desktop's own password dialog."""
    out = []
    if shutil.which("pkexec"):
        out.append(["pkexec"])
    if shutil.which("run0"):
        out.append(["run0"])
    return out


def flash_command_label() -> str:
    return {"linux": "DistroDrop's built-in writer (with read-back check) via pkexec, run0 or sudo",
            "macos": "DistroDrop's built-in writer (with read-back check) via administrator prompt",
            "windows": "DistroDrop's built-in writer (with read-back check) via UAC"}.get(OS_NAME, "unsupported")


def _build_script(iso: str, drive: dict, logf: str) -> tuple[str, list[str]]:
    """Return (script_path, command_to_run). Every OS runs DistroDrop's own writer (core/writer.py) elevated."""
    if OS_NAME == "linux":
        return "", linux_helper_cmd(iso, drive["device"], logf)

    helper = self_cmd() + ["--flash-helper", iso, drive["device"], logf]
    if OS_NAME == "macos":
        if is_admin():
            return "", helper
        sh = " ".join(shlex.quote(x) for x in helper)
        esc = sh.replace("\\", "\\\\").replace('"', '\\"')
        osa = (f'do shell script "{esc}" with administrator privileges '
               f'with prompt "DistroDrop needs your password to write the image to the USB drive."')
        return "", ["osascript", "-e", osa]

    if OS_NAME == "windows":
        if is_admin():
            return "", helper
        exe, args = helper[0], subprocess.list2cmdline(helper[1:])
        outer = (f"$p = Start-Process -FilePath {_sq(exe)} -ArgumentList {_sq(args)} -Verb RunAs "
                 f"-WindowStyle Hidden -Wait -PassThru; exit $p.ExitCode")
        return "", ["powershell", "-NoProfile", "-NonInteractive", "-Command", outer]

    raise RuntimeError("Unsupported operating system")


class _NoElevation(RuntimeError):
    pass


def give_password(job_id: str, pw: str) -> bool:
    j = JOBS.get(job_id)
    if not j or not j.need_password:
        return False
    j.password = pw
    return True


def _ask_password(job: Job) -> str:
    job.need_password, job.password = True, None
    job.message = "Enter your password to write to the drive"
    try:
        while job.password is None:
            if job.cancel:
                raise Cancelled()
            time.sleep(0.2)
        return job.password
    finally:
        job.need_password = False


def _watch(job: Job, proc, logf: str, size: int, drive: dict, elevator: str):
    """Follow the helper's log until it reports __EXIT__."""
    m = Meter(job)
    exit_code, err, pos, wrote_any = None, None, 0, False
    phase_msgs = {"unmount": "Unmounting drive", "write": "Writing image to " + drive["name"],
                  "sync": "Flushing buffers – almost done", "readback": "Checking the drive matches the image",
                  "eject": "Ejecting"}
    while True:
        with open(logf, "r", errors="replace") as f:
            f.seek(pos)
            chunk = f.read()
            pos = f.tell()
        for line in re.split(r"[\r\n]+", chunk):
            line = line.strip()
            if not line:
                continue
            wrote_any = True
            if line.startswith("__PHASE__"):
                ph = line.split()[1]
                job.phase, job.message = ph, phase_msgs.get(ph, ph)
                if ph in ("write", "readback"):
                    job.done_bytes, job.total_bytes = 0, size
                    m = Meter(job)
                job.note(job.message)
            elif line.startswith("__ERR__"):
                err = line[8:]
            elif line.startswith("__EXIT__"):
                exit_code = int(line.split()[1])
            elif line.startswith(("target ", "verified ")):
                job.note(line)
            else:
                b = re.match(r"(\d+) bytes", line)
                if b:
                    m.update(min(int(b.group(1)), size))
                elif "dd:" in line or "error" in line.lower() or "denied" in line.lower():
                    err = err or line
                    job.note(line)
        if exit_code is not None:
            break
        if proc.poll() is not None:
            time.sleep(0.6)  # let the log flush, then one more read
            with open(logf, "r", errors="replace") as f:
                f.seek(pos)
                tail = f.read()
            if "__EXIT__" in tail:
                continue  # loop once more to parse the final lines
            out = (proc.stdout.read() or b"").decode(errors="replace").strip()
            if not wrote_any:
                low = out.lower()
                if proc.returncode == 126 and "agent" not in low:
                    raise RuntimeError("Administrator approval was declined.")
                if proc.returncode in (1, 126, 127) or "agent" in low or "not found" in low or "polkit" in low \
                        or "incorrect password" in low or "sorry" in low:
                    raise _NoElevation(f"{elevator}: {out or 'exit ' + str(proc.returncode)}")
            raise RuntimeError(err or out or "The flashing helper stopped unexpectedly.")
        time.sleep(0.4)
    proc.wait(timeout=60)
    if exit_code != 0:
        raise RuntimeError(err or f"Writing failed (exit code {exit_code}).")


def flash(job: Job, iso: str, drive: dict):
    size = os.path.getsize(iso)
    if drive["size"] and size > drive["size"]:
        raise RuntimeError(f"The image is {size / 1e9:.1f} GB, larger than the {drive['size'] / 1e9:.1f} GB drive. "
                           "Use a bigger USB drive.")
    logf = os.path.join(app_dir(), f"flash-{job.id}.log")
    open(logf, "w").close()
    script, cmd = _build_script(iso, drive, logf)
    job.cancellable = False
    job.set_phase("unmount", "Waiting for administrator approval…", size)
    flags = 0x08000000 if OS_NAME == "windows" else 0

    if OS_NAME != "linux" or is_admin():
        attempts = [("direct", cmd, None)]
    else:
        attempts = [(e[0], e + cmd, None) for e in linux_elevators()] + [("sudo", None, "password")]

    last = None
    for name, full, mode in attempts:
        stdin_data = None
        if mode == "password":
            if not shutil.which("sudo"):
                break
            # sudo may already be allowed without a password (cached or NOPASSWD)
            if subprocess.run(["sudo", "-n", "true"], capture_output=True).returncode == 0:
                full = ["sudo", "-n", "--"] + cmd
            else:
                job.cancellable = True
                pw = _ask_password(job)
                job.cancellable = False
                full = ["sudo", "-S", "-k", "-p", "", "--"] + cmd
                stdin_data = (pw + "\n").encode()
            job.message = "Starting the writer…"
        job.note("Running: " + " ".join(full[:2]) + " …")
        proc = subprocess.Popen(full, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                stdin=subprocess.PIPE if stdin_data else subprocess.DEVNULL, creationflags=flags)
        if stdin_data:
            try:
                proc.stdin.write(stdin_data)
                proc.stdin.close()
            except OSError:
                pass
            stdin_data = pw = None
        try:
            _watch(job, proc, logf, size, drive, name)
            break
        except _NoElevation as e:
            last = e
            job.note(f"{name} couldn't get administrator rights ({str(e)[:120]}); trying another way")
            continue
    else:
        if last and str(last).startswith("sudo:") and any(w in str(last).lower() for w in ("sorry", "incorrect")):
            raise RuntimeError("Incorrect password. Try again.")
        if last and OS_NAME != "linux":
            raise RuntimeError("Administrator approval was declined or failed: " + str(last).split(": ", 1)[-1][:200])
        if last:
            raise RuntimeError("Couldn't get administrator rights to write the drive. "
                               "Install polkit (pkexec) or make sure your user can use sudo.")
    if job.phase in ("unmount",) and last:
        raise RuntimeError("Couldn't get administrator rights to write the drive. "
                           "Install polkit (pkexec) or make sure your user can use sudo.")
    if script:
        try:
            os.remove(script)
        except OSError:
            pass
    job.done_bytes = size


# --------------------------------------------------------------------------- unpacking
def answer(job_id: str, ok: bool) -> bool:
    j = JOBS.get(job_id)
    if not j or not j.ask:
        return False
    j.answer = bool(ok)
    return True


def unpack(job: Job, path: str) -> str:
    """Decompress a compressed image next to it (then drop the compressed copy to save space)."""
    dest = os.path.join(iso_dir(), os.path.basename(compress.image_name(path)))
    size = os.path.getsize(path)
    job.set_phase("extract", f"Unpacking {os.path.basename(path)} ({compress.compression_of(path)})", size)
    m = Meter(job)
    compress.extract(path, dest, progress=lambda n: m.update(min(n, size)), check=job.check)
    with open(dest + ".from", "w") as f:  # remember where it came from, so a re-run can skip the download
        f.write(os.path.basename(path))
    if path.startswith(iso_dir()):
        try:
            os.remove(path)
        except OSError:
            pass
    job.note(f"Unpacked to {os.path.basename(dest)} ({os.path.getsize(dest) / 1e9:.2f} GB)")
    return dest


def _already_unpacked(c: dict) -> str | None:
    safe = re.sub(r"[^\w.\-+]", "_", c["filename"])
    dest = os.path.join(iso_dir(), compress.image_name(safe))
    try:
        with open(dest + ".from") as f:
            if f.read().strip() == safe and os.path.isfile(dest):
                # "...-latest.img.bz2" style names change content without changing name: re-fetch weekly
                if "latest" in safe.lower() and time.time() - os.path.getmtime(dest) > 7 * 86400:
                    return None
                return dest
    except OSError:
        pass
    return None


# --------------------------------------------------------------------------- pipeline
def start_pipeline(candidate: dict | None, local_path: str | None, drive_id: str | None) -> Job:
    job = Job("flash" if drive_id else "download")
    compressed = compress.compression_of((candidate or {}).get("filename", "") or (local_path or ""))
    job.phases = (["download", "verify"] if candidate else ["verify"]) + (["extract"] if compressed else []) \
        + (["write"] if drive_id else [])

    def run():
        try:
            if local_path:
                if not os.path.isfile(local_path):
                    raise RuntimeError("Local image not found: " + local_path)
                hash_only(job, local_path)
                iso = unpack(job, local_path) if compressed else local_path
            elif compressed and _already_unpacked(candidate):
                iso = _already_unpacked(candidate)
                job.note("Using previously unpacked image " + iso)
                try:   # the verification result recorded when it was downloaded
                    with open(iso + ".verify.json") as f:
                        job.result.update(json.load(f))
                except (OSError, ValueError):
                    job.result.update(status="unverified", verified=None)
            else:
                iso = download(job, candidate)
                job.check()
                verify(job, iso, dict(candidate, _downloaded_from=job.cur_url) if job.cur_url else candidate)
                if compressed:
                    iso = unpack(job, iso)
            job.result["path"] = iso
            job.result["size"] = os.path.getsize(iso)
            if compressed and candidate:
                try:
                    with open(iso + ".verify.json", "w") as f:
                        json.dump({k: job.result.get(k) for k in ("status", "verified", "sha256", "publisher_sha256",
                                                                  "signer", "signer_fingerprint", "seen_sha256", "seen_date")}, f)
                except OSError:
                    pass
            st = job.result.get("status")
            if drive_id and st in NEEDS_OK:
                title, why = NEEDS_OK[st]
                ok = job.confirm({"kind": st, "title": title, "why": why, "sha256": job.result.get("sha256"),
                                  "publisher_sha256": job.result.get("publisher_sha256"),
                                  "seen_sha256": job.result.get("seen_sha256"), "seen_date": job.result.get("seen_date"),
                                  "download_page": (candidate or {}).get("download_page")})
                if not ok:
                    job.result["declined"] = True
                    raise RuntimeError("Not written: you chose not to flash an image that couldn't be verified. "
                                       "The download is kept in DistroDrop's cache.")
            if drive_id:
                drive = drives.find(drive_id)
                if not drive:
                    raise RuntimeError("The selected drive is no longer connected.")
                flash(job, iso, drive)
                job.result["drive"] = drive["name"]
            if job.cancel and job.cancellable:
                raise Cancelled()
            job.phase, job.message = "done", "All done!"
            job.note("Finished")
        except Cancelled:
            _mark_cancelled(job)
        except Exception as e:  # noqa: BLE001
            if job.cancel and job.cancellable:
                _mark_cancelled(job)
                return
            log("job failed:", e)
            job.phase, job.error = "error", str(e)
            job.note("ERROR " + str(e))
        finally:
            job.conn = None

    job.params = {"candidate": candidate, "local_path": local_path, "drive_id": drive_id}
    job.thread = threading.Thread(target=run, daemon=True)
    job.thread.start()
    return job


def _mark_cancelled(job: Job):
    if job.phase != "cancelled":
        job.phase, job.message, job.error = "cancelled", "Cancelled", None
        job.note("Cancelled")


def _abort_connection(conn):
    """Unblock a thread stuck reading from a silent server. shutdown() on the raw socket returns at once;
    close() would wait for the reading thread's buffer lock, so it's left to the worker."""
    if conn is None:
        return
    sock = None
    for path in (("fp", "raw", "_sock"), ("fp", "_sock"), ("sock",)):
        o = conn
        for name in path:
            o = getattr(o, name, None)
            if o is None:
                break
        if o is not None:
            sock = o
            break
    if sock is not None:
        try:
            sock.shutdown(2)   # SHUT_RDWR
        except OSError:
            pass


def request_cancel(job_id: str) -> bool:
    """Cancel now: the UI is released immediately and a stalled connection is closed so the worker stops."""
    j = JOBS.get(job_id)
    if not j or j.finished():
        return False
    if not j.cancellable:
        return False          # writing to the drive: can't be interrupted safely
    j.cancel = True
    if j.ask is not None:
        j.answer = False
    _abort_connection(j.conn)
    _mark_cancelled(j)
    return True


def restart(job_id: str, fresh: bool) -> Job:
    """Resume (keep the partial download) or start over (delete it and avoid the server it was stuck on)."""
    old = JOBS.get(job_id)
    if not old:
        raise ValueError("That job no longer exists.")
    if not old.finished():
        request_cancel(job_id)
    if old.thread is not None:
        old.thread.join(timeout=5)
    cand = (old.params or {}).get("candidate")
    if fresh and cand:
        if old.cur_url and old.done_bytes < (8 << 20):
            mirrors.record(old.cur_url, failed=True)     # it never really got going: try another server first
        dest = os.path.join(iso_dir(), _safe_name(cand))
        for f in (dest + ".part",):
            try:
                os.remove(f)
                old.note("Deleted partial download " + os.path.basename(f))
            except OSError:
                pass
    p = old.params or {}
    return start_pipeline(p.get("candidate"), p.get("local_path"), p.get("drive_id"))


def cached_isos() -> list[dict]:
    out = []
    for n in sorted(os.listdir(iso_dir())):
        p = os.path.join(iso_dir(), n)
        if (n.lower().endswith((".iso", ".img", ".bin", ".raw")) or compress.compression_of(n)) \
                and not n.endswith(".part") and os.path.isfile(p):
            out.append({"path": p, "name": n, "size": os.path.getsize(p)})
    return out


def local_info(path: str) -> dict:
    p = os.path.expanduser(path.strip().strip('"'))
    if not os.path.isfile(p):
        return {"ok": False, "error": "File not found"}
    return {"ok": True, "path": os.path.abspath(p), "name": os.path.basename(p), "size": os.path.getsize(p),
            "compression": compress.compression_of(p),
            "url": "file://" + urllib.parse.quote(os.path.abspath(p))}
