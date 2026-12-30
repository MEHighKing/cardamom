#!/bin/sh
# Start the AppImage in a bare container that has a display server and fonts,
# as any desktop does, but no GTK.
# Usage, from the project folder: test-in-container.sh fedora:latest
set -eu
if [ $# -gt 0 ]; then
  exec docker run --rm -v "$PWD:/work:ro" "$1" sh /work/packaging/appimage/test-in-container.sh
fi

if command -v dnf > /dev/null; then
  dnf install -qy dbus-daemon dejavu-sans-fonts fontconfig freetype harfbuzz libICE libSM \
    libX11-xcb libuuid libwayland-client libxcb mesa-libEGL mesa-libGL mesa-libgbm libglvnd-gles xorg-x11-server-Xvfb
elif command -v pacman > /dev/null; then
  pacman -Syu --noconfirm --quiet dbus fontconfig freetype2 harfbuzz libglvnd \
    libice libsm mesa ttf-dejavu wayland xorg-server-xvfb
else
  apt-get update -q
  apt-get install -qy --no-install-recommends ca-certificates dbus fonts-dejavu-core libegl1 libgbm1 libgles2 \
    libgl1 libharfbuzz0b libwayland-client0 libx11-xcb1 libxcb-dri3-0 fontconfig xvfb
fi > /tmp/install.log 2>&1 || { tail -20 /tmp/install.log; exit 1; }
if find / -name 'libgtk-4.so*' -not -path '/proc/*' 2> /dev/null | grep -q .; then
  echo "GTK is installed here, so this wouldn't prove anything"; exit 1
fi

cd /tmp
Xvfb :9 -screen 0 1000x760x24 > /dev/null 2>&1 &
export DISPLAY=:9 HOME=/tmp/home
mkdir -p "$HOME"; sleep 2
cp /work/dist/*.AppImage cardamom.AppImage
chmod +x cardamom.AppImage

./cardamom.AppImage --appimage-extract > /dev/null
bundle=/tmp/squashfs-root/usr
missing=$(find "$bundle" -name '*.so*' -type f -exec ldd {} + 2> /dev/null | grep "not found" | sort -u || true)
if [ -n "$missing" ]; then
  echo "Libraries this system lacks:"; echo "$missing"; exit 1
fi
cp /work/packaging/appimage/check.py "$bundle/share/cardamom/"
CARDAMOM_BUNDLE="$bundle" PYTHONHOME="$bundle" dbus-run-session "$bundle/bin/python3" "$bundle/share/cardamom/check.py"

code=0
dbus-run-session timeout 12 ./cardamom.AppImage --appimage-extract-and-run > app.log 2>&1 || code=$?
cat app.log
if [ "$code" != 124 ] || grep -qE 'Traceback|Failed to load|cannot open shared' app.log; then
  echo "Cardamom didn't run properly (code $code)"; exit 1
fi
echo "Cardamom runs here"
