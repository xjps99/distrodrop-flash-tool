# PyInstaller spec – builds DistroFlash for the OS it runs on.
#   Linux  : one-folder build, wrapped into an AppImage by build-appimage.sh
#   Windows: single DistroFlash.exe
#   macOS  : DistroFlash.app bundle
# Usage (from the project root):  pyinstaller packaging/distroflash.spec
import sys
from pathlib import Path

ROOT = Path(SPECPATH).parent
ICON = {"win32": "icon.ico", "darwin": "icon.icns"}.get(sys.platform, "icon.png")

a = Analysis(
    [str(ROOT / "distroflash.py")],
    pathex=[str(ROOT)],
    datas=[(str(ROOT / "web"), "web")],
    hiddenimports=["core.scraper", "core.resolver", "core.hardware", "core.drives", "core.jobs", "core.util"],
    excludes=["tkinter", "unittest", "pydoc", "test", "lib2to3"],
)
pyz = PYZ(a.pure)

if sys.platform == "win32":
    exe = EXE(pyz, a.scripts, a.binaries, a.datas, name="DistroFlash", icon=str(Path(SPECPATH) / ICON),
              console=True, upx=False)
else:
    exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="distroflash",
              icon=str(Path(SPECPATH) / ICON), console=sys.platform != "darwin", upx=False)
    coll = COLLECT(exe, a.binaries, a.datas, name="distroflash", upx=False)
    if sys.platform == "darwin":
        app = BUNDLE(coll, name="DistroFlash.app", icon=str(Path(SPECPATH) / ICON),
                     bundle_identifier="com.distroflash.app",
                     info_plist={"CFBundleShortVersionString": "1.0.0", "NSHighResolutionCapable": True})
