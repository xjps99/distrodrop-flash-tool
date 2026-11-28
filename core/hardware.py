# SPDX-License-Identifier: GPL-3.0-or-later
"""Probe the host machine: CPU architecture, RAM, firmware, GPU vendor."""
from __future__ import annotations

import ctypes
import os
import platform
import re
import shutil
import subprocess

from .util import OS_NAME


def _run(cmd, timeout=8) -> str:
    try:
        flags = 0x08000000 if OS_NAME == "windows" else 0  # CREATE_NO_WINDOW
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                              creationflags=flags).stdout
    except Exception:
        return ""


def norm_arch(a: str) -> str:
    a = (a or "").lower()
    if a in ("x86_64", "amd64", "x64", "em64t"):
        return "x86_64"
    if a in ("aarch64", "arm64", "armv8", "armv8l"):
        return "aarch64"
    if re.fullmatch(r"i[3-6]86|x86", a):
        return "i686"
    if a.startswith("arm"):
        return "armhf"
    if a.startswith("riscv"):
        return "riscv64"
    return a or "unknown"


def _ram_bytes() -> int | None:
    try:
        if OS_NAME == "linux":
            with open("/proc/meminfo") as f:
                m = re.search(r"MemTotal:\s+(\d+)", f.read())
                return int(m.group(1)) * 1024 if m else None
        if OS_NAME == "macos":
            return int(_run(["sysctl", "-n", "hw.memsize"]).strip())
        if OS_NAME == "windows":
            class MS(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
            ms = MS()
            ms.dwLength = ctypes.sizeof(MS)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(ms))
            return int(ms.ullTotalPhys)
    except Exception:
        pass
    return None


def _cpu_model() -> str:
    try:
        if OS_NAME == "linux":
            with open("/proc/cpuinfo") as f:
                txt = f.read()
            m = re.search(r"model name\s*:\s*(.+)", txt) or re.search(r"Hardware\s*:\s*(.+)", txt)
            if m:
                return m.group(1).strip()
        if OS_NAME == "macos":
            v = _run(["sysctl", "-n", "machdep.cpu.brand_string"]).strip()
            if v:
                return v
        if OS_NAME == "windows":
            v = _run(["powershell", "-NoProfile", "-Command",
                      "(Get-CimInstance Win32_Processor | Select-Object -First 1).Name"]).strip()
            if v:
                return v
    except Exception:
        pass
    return platform.processor() or "Unknown CPU"


def _firmware() -> str:
    try:
        if OS_NAME == "linux":
            return "UEFI" if os.path.isdir("/sys/firmware/efi") else "BIOS (Legacy)"
        if OS_NAME == "macos":
            return "Apple Silicon (iBoot)" if platform.machine() == "arm64" else "EFI (Intel Mac)"
        if OS_NAME == "windows":
            ft = ctypes.c_uint(0)
            if ctypes.windll.kernel32.GetFirmwareType(ctypes.byref(ft)):
                return {1: "BIOS (Legacy)", 2: "UEFI"}.get(ft.value, "Unknown")
    except Exception:
        pass
    return "Unknown"


def _secure_boot() -> str | None:
    if OS_NAME == "linux" and shutil.which("mokutil"):
        out = _run(["mokutil", "--sb-state"]).lower()
        if "enabled" in out:
            return "On"
        if "disabled" in out:
            return "Off"
    if OS_NAME == "linux":
        try:
            for name in os.listdir("/sys/firmware/efi/efivars"):
                if name.startswith("SecureBoot-"):
                    with open(os.path.join("/sys/firmware/efi/efivars", name), "rb") as f:
                        return "On" if f.read()[-1] == 1 else "Off"
        except Exception:
            pass
    return None


def _gpus() -> list[str]:
    out: list[str] = []
    try:
        if OS_NAME == "linux" and shutil.which("lspci"):
            for line in _run(["lspci"]).splitlines():
                if re.search(r"VGA|3D controller|Display controller", line):
                    out.append(line.split(":", 2)[-1].strip())
        elif OS_NAME == "linux":
            for d in os.listdir("/sys/class/drm"):
                p = f"/sys/class/drm/{d}/device/vendor"
                if os.path.exists(p):
                    v = open(p).read().strip()
                    out.append({"0x10de": "NVIDIA", "0x1002": "AMD", "0x8086": "Intel"}.get(v, v))
        elif OS_NAME == "macos":
            out = re.findall(r"Chipset Model:\s*(.+)", _run(["system_profiler", "SPDisplaysDataType"], 15))
        elif OS_NAME == "windows":
            out = [l.strip() for l in _run(["powershell", "-NoProfile", "-Command",
                   "Get-CimInstance Win32_VideoController | ForEach-Object { $_.Name }"]).splitlines() if l.strip()]
    except Exception:
        pass
    return list(dict.fromkeys(out))


def is_admin() -> bool:
    try:
        if OS_NAME == "windows":
            return bool(ctypes.windll.shell32.IsUserAnAdmin())
        return os.geteuid() == 0
    except Exception:
        return False


_cached: dict | None = None


def _product() -> str:
    """Machine model (used to spot handhelds like the Steam Deck or ROG Ally)."""
    try:
        if OS_NAME == "linux":
            parts = []
            for f in ("sys_vendor", "product_name", "board_name"):
                try:
                    with open(f"/sys/class/dmi/id/{f}") as fh:
                        parts.append(fh.read().strip())
                except OSError:
                    pass
            return " ".join(p for p in parts if p)
        if OS_NAME == "windows":
            out = subprocess.run(["powershell", "-NoProfile", "-Command",
                                  "(Get-CimInstance Win32_ComputerSystem | % { $_.Manufacturer + ' ' + $_.Model })"],
                                 capture_output=True, text=True, timeout=10, creationflags=0x08000000).stdout
            return out.strip()
    except Exception:
        pass
    return ""


def probe(refresh: bool = False) -> dict:
    global _cached
    if _cached and not refresh:
        return _cached
    gpus = _gpus()
    gl = " ".join(gpus).lower()
    vendors = [v for v, k in (("NVIDIA", "nvidia"), ("AMD", "amd"), ("AMD", "radeon"),
                               ("Intel", "intel"), ("Apple", "apple")) if k in gl]
    ram = _ram_bytes()
    arch = norm_arch(platform.machine())
    os_label = {"linux": "Linux", "macos": "macOS", "windows": "Windows"}.get(OS_NAME, OS_NAME)
    if OS_NAME == "macos":
        os_label += " " + platform.mac_ver()[0]
    elif OS_NAME == "windows":
        os_label += " " + platform.release()
    else:
        try:
            with open("/etc/os-release") as f:
                m = re.search(r'PRETTY_NAME="?([^"\n]+)', f.read())
                if m:
                    os_label = m.group(1)
        except Exception:
            pass
    _cached = {
        "os": OS_NAME,
        "os_label": os_label,
        "arch": arch,
        "cpu": _cpu_model(),
        "cores": os.cpu_count(),
        "ram": ram,
        "firmware": _firmware(),
        "secure_boot": _secure_boot(),
        "gpus": gpus,
        "product": _product(),
        "gpu_vendors": list(dict.fromkeys(vendors)),
        "admin": is_admin(),
        "apple_silicon": OS_NAME == "macos" and arch == "aarch64",
    }
    return _cached
