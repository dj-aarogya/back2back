#!/bin/sh
# Baut dist/back2back_<Version>_all.deb (Debian 12+, Ubuntu 24.04+, Mint 22+). Das Programm selbst
# ist reines Python; GTK, GStreamer, NumPy usw. kommen als Abhängigkeiten aus der Distribution.
# Aufruf: packaging/linux/build-deb.sh [Version], z. B. 0.1.0~beta.1 (ohne: Datum und Commit)
set -e
ROOT=$(cd "$(dirname "$0")/../.." && pwd)
VERSION=${1:-0.0~$(date +%Y%m%d).$(git -C "$ROOT" rev-parse --short HEAD 2>/dev/null || echo lokal)}
APP_ID=com.wellenwandler.Back2Back
STAGE=$(mktemp -d)
trap 'rm -rf "$STAGE"' EXIT

install -d "$STAGE/DEBIAN" "$STAGE/usr/bin" "$STAGE/usr/share/back2back" \
    "$STAGE/usr/share/applications" "$STAGE/usr/share/metainfo" "$STAGE/usr/share/doc/back2back"
install -m 644 "$ROOT"/*.py "$STAGE/usr/share/back2back/"
cp -r "$ROOT/icons" "$STAGE/usr/share/back2back/"
install -m 755 "$ROOT/packaging/linux/back2back.sh" "$STAGE/usr/bin/back2back"
install -m 644 "$ROOT/packaging/linux/$APP_ID.desktop" "$STAGE/usr/share/applications/"
install -m 644 "$ROOT/packaging/linux/$APP_ID.metainfo.xml" "$STAGE/usr/share/metainfo/"
for dir in "$ROOT"/icons/hicolor/*/apps; do
    size=$(basename "$(dirname "$dir")")
    install -d "$STAGE/usr/share/icons/hicolor/$size/apps"
    install -m 644 "$dir/$APP_ID.png" "$STAGE/usr/share/icons/hicolor/$size/apps/"
done
install -m 644 "$ROOT/LICENSE" "$STAGE/usr/share/doc/back2back/copyright"

SIZE=$(du -sk "$STAGE/usr" | cut -f1)
cat > "$STAGE/DEBIAN/control" <<CONTROL
Package: back2back
Version: $VERSION
Architecture: all
Maintainer: Back2Back <https://github.com/dj-aarogya/back2back>
Installed-Size: $SIZE
Depends: python3 (>= 3.10), python3-gi, python3-gi-cairo, python3-cairo, gir1.2-gtk-4.0, gir1.2-gstreamer-1.0, gir1.2-gst-plugins-base-1.0, gstreamer1.0-plugins-base, gstreamer1.0-plugins-good, gstreamer1.0-plugins-bad, python3-numpy, python3-mutagen
Recommends: gstreamer1.0-libav
Section: sound
Priority: optional
Homepage: https://github.com/dj-aarogya/back2back
Description: Musiksammlung, DJ-Decks und Pioneer-USB-Export
 Back2Back verwaltet eine Musik-Mediathek mit Audiodateien und physischen
 Tonträgern (Vinyl, CD, Tape), analysiert Tracks und exportiert sie für
 Pioneer-DJ-Player. Mit zwei Decks, Abgleich mit Rekordbox, Traktor, Mixxx,
 Navidrome und Tidal sowie Etikettendruck.
CONTROL

mkdir -p "$ROOT/dist"
OUT="$ROOT/dist/back2back_${VERSION}_all.deb"
# Menü-Icon und Starter sofort bekannt machen (falls die Distribution das nicht selbst per Trigger tut)
for script in postinst postrm; do
    cat > "$STAGE/DEBIAN/$script" <<'SCRIPT'
#!/bin/sh
set -e
if command -v gtk-update-icon-cache >/dev/null 2>&1 && [ -f /usr/share/icons/hicolor/index.theme ]; then
    gtk-update-icon-cache -q -f /usr/share/icons/hicolor || true
fi
if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database -q /usr/share/applications || true
fi
exit 0
SCRIPT
    chmod 755 "$STAGE/DEBIAN/$script"
done

dpkg-deb --root-owner-group --build "$STAGE" "$OUT" >/dev/null
echo "$OUT"
