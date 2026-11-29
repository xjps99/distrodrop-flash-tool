# SPDX-License-Identifier: GPL-3.0-or-later
"""Enumerate removable USB / SD drives on Linux, macOS and Windows.

System / boot disks are never returned.
"""
from __future__ import annotations

import json
import plistlib
import subprocess

from .util import OS_NAME

SYSTEM_MOUNTS = {"/", "/boot", "/boot/efi", "/efi", "/home", "/usr", "/var", "[SWAP]"}


def _run(cmd, timeout=15) -> str:
    flags = 0x08000000 if OS_NAME == "windows" else 0
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, creationflags=flags)
    return r.stdout


INTERNAL_BUSES = ("sata", "ata", "nvme", "sas", "scsi", "pcie", "virtio", "spi", "fc", "iscsi")


def _linux() -> list[dict]:
    out = json.loads(_run(["lsblk", "-J", "-b", "-o",
                           "NAME,PATH,SIZE,TYPE,TRAN,RM,HOTPLUG,MODEL,VENDOR,MOUNTPOINT,LABEL"]))
    drives = []
    for dev in out.get("blockdevices", []):
        if dev.get("type") != "disk":
            continue
        kids = dev.get("children") or []
        mounts = [k.get("mountpoint") for k in [dev] + kids if k.get("mountpoint")]
        tran = (dev.get("tran") or "").lower()
        # Only USB sticks and SD cards. Never internal buses: some boards flag SATA ports as hot-pluggable,
        # so HOTPLUG alone must not make an internal disk eligible.
        if tran in INTERNAL_BUSES:
            continue
        removable = tran in ("usb", "mmc") or str(dev.get("rm")) in ("1", "True", "true")
        if not removable or any(m in SYSTEM_MOUNTS for m in mounts):
            continue
        if int(dev.get("size") or 0) == 0:  # empty card reader
            continue
        name = " ".join(x for x in ((dev.get("vendor") or "").strip(), (dev.get("model") or "").strip()) if x)
        drives.append({"id": dev.get("path") or "/dev/" + dev["name"], "device": dev.get("path"),
                       "name": name or dev["name"], "size": int(dev.get("size") or 0),
                       "bus": (dev.get("tran") or "usb").upper(), "mounts": mounts,
                       "labels": [k.get("label") for k in kids if k.get("label")]})
    return drives


def _macos() -> list[dict]:
    data = plistlib.loads(subprocess.run(["diskutil", "list", "-plist", "external", "physical"],
                                         capture_output=True, timeout=15).stdout)
    drives = []
    for d in data.get("AllDisksAndPartitions", []):
        ident = d.get("DeviceIdentifier")
        if not ident:
            continue
        info = plistlib.loads(subprocess.run(["diskutil", "info", "-plist", ident],
                                             capture_output=True, timeout=15).stdout)
        if info.get("Internal") or info.get("VirtualOrPhysical") == "Virtual":
            continue
        parts = d.get("Partitions", [])
        drives.append({"id": "/dev/" + ident, "device": "/dev/" + ident,
                       "name": info.get("MediaName") or info.get("IORegistryEntryName") or ident,
                       "size": int(info.get("TotalSize") or info.get("Size") or d.get("Size") or 0),
                       "bus": info.get("BusProtocol") or "USB",
                       "mounts": [p.get("MountPoint") for p in parts if p.get("MountPoint")],
                       "labels": [p.get("VolumeName") for p in parts if p.get("VolumeName")]})
    return drives


def _windows() -> list[dict]:
    ps = ("$d = Get-Disk | Where-Object { ($_.BusType -in 'USB','SD','MMC') -and -not $_.IsBoot -and -not $_.IsSystem }; "
          "@($d | ForEach-Object { $n=$_.Number; [pscustomobject]@{ Number=$n; Name=$_.FriendlyName; Size=$_.Size; "
          "Bus=[string]$_.BusType; Letters=@(Get-Partition -DiskNumber $n -ErrorAction SilentlyContinue | "
          "Where-Object DriveLetter | ForEach-Object { [string]$_.DriveLetter + ':' }) } }) | ConvertTo-Json -Depth 3")
    raw = _run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps]).strip()
    if not raw:
        return []
    items = json.loads(raw)
    if isinstance(items, dict):
        items = [items]
    drives = []
    for it in items:
        letters = it.get("Letters") or []
        if isinstance(letters, str):
            letters = [letters]
        drives.append({"id": f"\\\\.\\PhysicalDrive{it['Number']}", "device": str(it["Number"]),
                       "name": (it.get("Name") or f"Disk {it['Number']}").strip(), "size": int(it.get("Size") or 0),
                       "bus": it.get("Bus") or "USB", "mounts": letters, "labels": []})
    return drives


def list_drives() -> dict:
    try:
        fn = {"linux": _linux, "macos": _macos, "windows": _windows}.get(OS_NAME)
        if not fn:
            return {"drives": [], "error": f"Unsupported OS: {OS_NAME}"}
        return {"drives": fn(), "error": None}
    except FileNotFoundError as e:
        return {"drives": [], "error": f"Required tool missing: {e.filename}"}
    except Exception as e:  # noqa: BLE001
        return {"drives": [], "error": str(e)}


def find(drive_id: str) -> dict | None:
    for d in list_drives()["drives"]:
        if d["id"] == drive_id:
            return d
    return None
