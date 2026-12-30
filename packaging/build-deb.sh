#!/bin/sh
# Build dist/cardamom_VERSION_all.deb. Needs only dpkg-deb and python3.
set -eu
cd "$(dirname "$0")/.."

version=$(python3 -c 'import cardamom; print(cardamom.VERSION)')
app_id=$(python3 -c 'import cardamom; print(cardamom.APP_ID)')
maintainer="MeHighKing <104882604+MEHighKing@users.noreply.github.com>"
root=$(mktemp -d)
trap 'rm -rf "$root"' EXIT
chmod 755 "$root"

share="$root/usr/share"
mkdir -p "$root/DEBIAN" "$root/usr/bin" "$share/cardamom/data" "$share/applications" \
  "$share/metainfo" "$share/icons" "$share/doc/cardamom" dist

mkdir "$share/cardamom/cardamom"
cp cardamom/*.py "$share/cardamom/cardamom/"
cp -r data/style.css data/icons "$share/cardamom/data/"
cp -r data/icons/hicolor "$share/icons/"
cp "data/$app_id.desktop" "$share/applications/"
cp "data/$app_id.metainfo.xml" "$share/metainfo/"
sed 's|str(Path(__file__).resolve().parent)|"/usr/share/cardamom"|; /^from pathlib/d; s|^"""Start.*|"""Start Cardamom."""|' run \
  > "$root/usr/bin/cardamom"
cp packaging/copyright "$share/doc/cardamom/copyright"
gzip -9n < CHANGELOG.md > "$share/doc/cardamom/changelog.gz"

# Compile on installation, for the Python that's there, and tidy up on removal.
cat > "$root/DEBIAN/postinst" <<'EOF'
#!/bin/sh
set -e
if [ "$1" = configure ] && command -v py3compile >/dev/null; then
  py3compile -p cardamom /usr/share/cardamom
fi
EOF
cat > "$root/DEBIAN/prerm" <<'EOF'
#!/bin/sh
set -e
if command -v py3clean >/dev/null; then
  py3clean -p cardamom
else
  rm -rf /usr/share/cardamom/cardamom/__pycache__
fi
EOF

find "$root/usr" -type d -exec chmod 755 {} +
find "$root/usr" -type f -exec chmod 644 {} +
chmod 755 "$root/usr/bin/cardamom" "$root/DEBIAN/postinst" "$root/DEBIAN/prerm"
(cd "$root" && find usr -type f -exec md5sum {} + > DEBIAN/md5sums)

cat > "$root/DEBIAN/control" <<EOF
Package: cardamom
Version: $version
Section: gnome
Priority: optional
Architecture: all
Installed-Size: $(du -sk "$root/usr" | cut -f1)
Depends: python3 (>= 3.11), python3-gi, gir1.2-gtk-4.0 (>= 4.14), gir1.2-adw-1 (>= 1.5), gir1.2-gdkpixbuf-2.0, gir1.2-secret-1, librsvg2-common, ca-certificates
Recommends: webp-pixbuf-loader
Maintainer: $maintainer
Homepage: https://github.com/MEHighKing/cardamom
Description: Unofficial desktop app for Fizzy boards
 Cardamom shows your Fizzy boards in a native window and lets you edit cards,
 with a tray menu of your tasks and a notification when you're assigned a card.
 .
 This is an independent app. It is not made, endorsed or supported by
 37signals, the makers of Fizzy.
EOF

dpkg-deb --root-owner-group -Zxz --build "$root" "dist/cardamom_${version}_all.deb"
