#!/usr/bin/env bash
# Build DistroDrop-<version>-x86_64.AppImage (or -aarch64) on Linux.
# Requires: python3 with venv, curl. Run from anywhere:  ./packaging/build-appimage.sh
# Build on the OLDEST distro you want to support – the AppImage needs a glibc at least
# as new as the build machine's.
set -euo pipefail
cd "$(dirname "$0")/.."
ROOT=$PWD
ARCH=$(uname -m)
BUILD=$ROOT/build
rm -rf "$BUILD/AppDir" "$BUILD/pyi" dist
mkdir -p "$BUILD"

# 0. refresh the bundled osinfo-db snapshot (keeps the existing one if offline)
python3 tools/build_osinfo.py || echo "warning: could not refresh osinfo-db snapshot; using existing data/"
python3 tools/pull_data.py || echo "warning: could not refresh public data; using data/ from the repo"

# 1. freeze the app with PyInstaller (bundles its own Python)
python3 -m venv "$BUILD/venv"
"$BUILD/venv/bin/pip" install -q --upgrade pip pyinstaller zstandard cryptography
"$BUILD/venv/bin/pyinstaller" --noconfirm --clean --distpath "$BUILD/pyi" --workpath "$BUILD/work" packaging/distrodrop.spec

# 2. lay out the AppDir
APPDIR=$BUILD/AppDir
mkdir -p "$APPDIR/usr/lib" "$APPDIR/usr/share/applications" "$APPDIR/usr/share/icons/hicolor/256x256/apps"
cp -a "$BUILD/pyi/distrodrop" "$APPDIR/usr/lib/distrodrop"
cp packaging/icon.png "$APPDIR/distrodrop.png"
cp packaging/icon.png "$APPDIR/usr/share/icons/hicolor/256x256/apps/distrodrop.png"
cat > "$APPDIR/distrodrop.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=DistroDrop Flash Tool
Comment=Download any Linux distro and flash it to USB
Exec=distrodrop
Icon=distrodrop
Categories=System;Utility;
Terminal=false
EOF
cp "$APPDIR/distrodrop.desktop" "$APPDIR/usr/share/applications/"
cat > "$APPDIR/AppRun" <<'EOF'
#!/bin/sh
HERE="$(dirname "$(readlink -f "$0")")"
exec "$HERE/usr/lib/distrodrop/distrodrop" --browser "$@"
EOF
chmod +x "$APPDIR/AppRun"

# 3. pack it
TOOL=$BUILD/appimagetool-$ARCH.AppImage
[ -x "$TOOL" ] || { curl -fsSL -o "$TOOL" "https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-$ARCH.AppImage"; chmod +x "$TOOL"; }
mkdir -p dist
VERSION=$(sed -n 's/^VERSION = "\(.*\)"/\1/p' distrodrop.py)
OUT="dist/DistroDrop-$VERSION-$ARCH.AppImage"
rm -f dist/DistroDrop-*"$ARCH".AppImage
ARCH=$ARCH APPIMAGE_EXTRACT_AND_RUN=1 "$TOOL" --no-appstream "$APPDIR" "$OUT"
echo "Built $OUT"
