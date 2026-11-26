#!/usr/bin/env bash
# Build DistroFlash-x86_64.AppImage (or -aarch64) on Linux.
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

# 1. freeze the app with PyInstaller (bundles its own Python)
python3 -m venv "$BUILD/venv"
"$BUILD/venv/bin/pip" install -q --upgrade pip pyinstaller
"$BUILD/venv/bin/pyinstaller" --noconfirm --clean --distpath "$BUILD/pyi" --workpath "$BUILD/work" packaging/distroflash.spec

# 2. lay out the AppDir
APPDIR=$BUILD/AppDir
mkdir -p "$APPDIR/usr/lib" "$APPDIR/usr/share/applications" "$APPDIR/usr/share/icons/hicolor/256x256/apps"
cp -a "$BUILD/pyi/distroflash" "$APPDIR/usr/lib/distroflash"
cp packaging/icon.png "$APPDIR/distroflash.png"
cp packaging/icon.png "$APPDIR/usr/share/icons/hicolor/256x256/apps/distroflash.png"
cat > "$APPDIR/distroflash.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=DistroFlash
Comment=Download any Linux distro and flash it to USB
Exec=distroflash
Icon=distroflash
Categories=System;Utility;
Terminal=false
EOF
cp "$APPDIR/distroflash.desktop" "$APPDIR/usr/share/applications/"
cat > "$APPDIR/AppRun" <<'EOF'
#!/bin/sh
HERE="$(dirname "$(readlink -f "$0")")"
exec "$HERE/usr/lib/distroflash/distroflash" --browser "$@"
EOF
chmod +x "$APPDIR/AppRun"

# 3. pack it
TOOL=$BUILD/appimagetool-$ARCH.AppImage
[ -x "$TOOL" ] || { curl -fsSL -o "$TOOL" "https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-$ARCH.AppImage"; chmod +x "$TOOL"; }
mkdir -p dist
ARCH=$ARCH APPIMAGE_EXTRACT_AND_RUN=1 "$TOOL" --no-appstream "$APPDIR" "dist/DistroFlash-$ARCH.AppImage"
echo "Built dist/DistroFlash-$ARCH.AppImage"
