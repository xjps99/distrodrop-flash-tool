# SPDX-License-Identifier: GPL-3.0-or-later
"""Choosing where downloaded images are kept, and moving them when the folder changes."""
from __future__ import annotations

import os
import shutil
import subprocess

from .util import OS_NAME, default_iso_dir, iso_dir, iso_dir_status, load_settings, log, save_settings

WINDOW = None   # set by distrodrop.py when the app runs in its own window (pywebview)

# files that belong to a downloaded image and should travel with it
_SIDECARS = (".from", ".verify.json", ".part")


def _image_files(folder: str) -> list[str]:
    out = []
    try:
        names = os.listdir(folder)
    except OSError:
        return out
    for n in names:
        p = os.path.join(folder, n)
        if os.path.isfile(p) and not n.startswith("."):
            out.append(p)
    return out


def summary(folder: str | None = None) -> dict:
    files = _image_files(folder or iso_dir())
    return {"count": len([f for f in files if not f.endswith(_SIDECARS)]),
            "bytes": sum(os.path.getsize(f) for f in files)}


def validate(path: str) -> str:
    p = os.path.abspath(os.path.expanduser(path.strip().strip('"').strip("'")))
    banned = {"/", "/bin", "/boot", "/dev", "/etc", "/lib", "/proc", "/sbin", "/sys", "/usr", "/var",
              "C:\\", "C:\\Windows", "/System", "/Library"}
    if p.rstrip("\\/") in {b.rstrip("\\/") for b in banned} or p.lower().startswith("c:\\windows"):
        raise ValueError("That's a system folder. Choose a folder in your home folder or on a data drive.")
    try:
        os.makedirs(p, exist_ok=True)
    except OSError as e:
        raise ValueError(f"Couldn't create that folder: {e.strerror}")
    test = os.path.join(p, ".distrodrop-write-test")
    try:
        with open(test, "w") as f:
            f.write("ok")
        os.remove(test)
    except OSError as e:
        raise ValueError(f"DistroDrop can't write to that folder: {e.strerror}")
    return p


def set_iso_dir(path: str, move: bool) -> dict:
    """path = "" resets to the default cache folder."""
    old = iso_dir()
    new = validate(path) if path else default_iso_dir()
    os.makedirs(new, exist_ok=True)
    moved, failed = 0, []
    if move and os.path.normcase(os.path.abspath(old)) != os.path.normcase(os.path.abspath(new)):
        if shutil.disk_usage(new).free < summary(old)["bytes"] + (200 << 20):
            raise ValueError("There isn't enough free space in the new folder for your downloaded images. "
                             "Free some space, or change the folder without moving them.")
        for src in _image_files(old):
            dst = os.path.join(new, os.path.basename(src))
            if os.path.exists(dst):
                continue
            try:
                shutil.move(src, dst)
                moved += 1
            except OSError as e:
                failed.append(f"{os.path.basename(src)}: {e.strerror}")
    st = load_settings()
    st["iso_dir_chosen"] = True        # don't ask again on the next download
    if path:
        st["iso_dir"] = new
    else:
        st.pop("iso_dir", None)
    save_settings(st)
    log(f"download folder set to {new} (moved {moved}, failed {len(failed)})")
    return dict(iso_dir_status(), moved=moved, failed=failed)


def pick_folder(start: str = "") -> str | None:
    """Show the system's folder picker. Returns the chosen path, None if cancelled, raises if none available."""
    start = start or os.path.expanduser("~")
    if WINDOW is not None:
        try:
            import webview
            res = WINDOW.create_file_dialog(getattr(webview, "FOLDER_DIALOG", 20), directory=start)
            return (res[0] if isinstance(res, (list, tuple)) else res) or None
        except Exception as e:  # noqa: BLE001
            log(f"pywebview folder dialog failed: {e}")
    kw = {"creationflags": 0x08000000} if OS_NAME == "windows" else {}
    if OS_NAME == "linux":
        for cmd in (["kdialog", "--getexistingdirectory", start, "--title", "Where should DistroDrop keep downloads?"],
                    ["zenity", "--file-selection", "--directory", "--filename", start.rstrip("/") + "/",
                     "--title", "Where should DistroDrop keep downloads?"],
                    ["yad", "--file", "--directory", "--filename", start.rstrip("/") + "/"],
                    ["qarma", "--file-selection", "--directory"]):
            if shutil.which(cmd[0]):
                r = subprocess.run(cmd, capture_output=True, text=True)
                return r.stdout.strip() or None
        raise RuntimeError("No folder picker is installed (kdialog or zenity). Type the folder path instead.")
    if OS_NAME == "macos":
        r = subprocess.run(["osascript", "-e", 'POSIX path of (choose folder with prompt '
                            '"Where should DistroDrop keep downloads?")'], capture_output=True, text=True)
        return r.stdout.strip() or None
    if OS_NAME == "windows":
        ps = ("Add-Type -AssemblyName System.Windows.Forms; $d = New-Object System.Windows.Forms.FolderBrowserDialog; "
              "$d.Description = 'Where should DistroDrop keep downloads?'; $d.ShowNewFolderButton = $true; "
              f"$d.SelectedPath = '{start.replace(chr(39), chr(39) * 2)}'; "
              "if ($d.ShowDialog() -eq 'OK') { $d.SelectedPath }")
        r = subprocess.run(["powershell", "-NoProfile", "-STA", "-Command", ps], capture_output=True, text=True, **kw)
        return r.stdout.strip() or None
    raise RuntimeError("No folder picker on this system. Type the folder path instead.")


def open_folder(path: str):
    path = path or iso_dir()
    if OS_NAME == "windows":
        os.startfile(path)  # noqa: S606
    elif OS_NAME == "macos":
        subprocess.Popen(["open", path])
    else:
        subprocess.Popen(["xdg-open", path])
