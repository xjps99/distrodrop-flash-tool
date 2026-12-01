# PyInstaller spec – builds DistroDrop for the OS it runs on.
#   Linux  : one-folder build, wrapped into an AppImage by build-appimage.sh
#   Windows: single DistroDrop.exe
#   macOS  : DistroDrop.app bundle
# Usage (from the project root):  pyinstaller packaging/distrodrop.spec
import sys
from pathlib import Path

ROOT = Path(SPECPATH).parent
ICON = {"win32": "icon.ico", "darwin": "icon.icns"}.get(sys.platform, "icon.png")

a = Analysis(
    [str(ROOT / "distrodrop.py")],
    pathex=[str(ROOT)],
    datas=[(str(ROOT / "web"), "web"), (str(ROOT / "LICENSE"), ".")] + ([(str(ROOT / "data"), "data")] if (ROOT / "data").is_dir() else []),
    hiddenimports=["core.scraper", "core.resolver", "core.hardware", "core.drives", "core.jobs", "core.util", "core.osinfo", "core.compress", "core.datasource", "core.pgp", "core.signatures", "zstandard", "cryptography", "certifi", "core.mirrors", "core.writer", "core.storage"],
    excludes=["tkinter", "unittest", "pydoc", "test", "lib2to3"],
)
pyz = PYZ(a.pure)

if sys.platform == "win32":
    exe = EXE(pyz, a.scripts, a.binaries, a.datas, name="DistroDrop", icon=str(Path(SPECPATH) / ICON),
              console=True, upx=False)
else:
    exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="distrodrop",
              icon=str(Path(SPECPATH) / ICON), console=sys.platform != "darwin", upx=False)
    coll = COLLECT(exe, a.binaries, a.datas, name="distrodrop", upx=False)
    if sys.platform == "darwin":
        app = BUNDLE(coll, name="DistroDrop.app", icon=str(Path(SPECPATH) / ICON),
                     bundle_identifier="com.distrodrop.app",
                     info_plist={"CFBundleShortVersionString": "0.2.4", "NSHighResolutionCapable": True})
