#!/bin/bash
# Baut Back2Back.app und eine DMG auf dem eigenen Mac – dieselben Schritte wie der Workflow
# macOS-Build. Aufruf im Terminal, im Ordner des Quellcodes:
#
#     bash packaging/macos/build-local.sh
#
# Beim ersten Mal wird Miniforge (conda-forge) nach ~/back2back-build/miniforge geladen
# (etwa 1–2 GB mit allen Paketen); sonst wird nichts am System verändert. Ergebnis:
# dist/Back2Back-macos-<intel|apple-silicon>-<Version>.dmg. Aufräumen: ~/back2back-build löschen.
set -euo pipefail
cd "$(dirname "$0")/../.."
ROOT=$PWD
BUILD="$HOME/back2back-build"
CONDA="$BUILD/miniforge"
ENV="$BUILD/env"

case "$(uname -m)" in
    x86_64) ARCH=intel; MF=x86_64 ;;
    arm64)  ARCH=apple-silicon; MF=arm64 ;;
    *) echo "Unbekannte Architektur $(uname -m)"; exit 1 ;;
esac
OSX=$(SYSTEM_VERSION_COMPAT=0 sw_vers -productVersion)
echo "== macOS $OSX, $ARCH"
# Seit Anfang 2026 baut conda-forge für macOS ≥ 11; ältere Ausgaben der Pakete (für 10.13/10.15)
# gibt es weiter, conda wählt sie auf älteren Systemen selbst. Nur das Installationsprogramm muss
# dann eine ältere Miniforge-Version sein (26.1.0-0 ist die letzte für macOS ≥ 10.13).
if [ "${OSX%%.*}" -lt 11 ]; then
    MF_URL="https://github.com/conda-forge/miniforge/releases/download/26.1.0-0/Miniforge3-26.1.0-0-MacOSX-$MF.sh"
else
    MF_URL="https://github.com/conda-forge/miniforge/releases/latest/download/Miniforge3-MacOSX-$MF.sh"
fi

if [ ! -x "$CONDA/bin/conda" ]; then
    echo "== Miniforge laden"
    mkdir -p "$BUILD"
    curl -fL -o "$BUILD/miniforge.sh" "$MF_URL"
    bash "$BUILD/miniforge.sh" -b -p "$CONDA"
    rm -f "$BUILD/miniforge.sh"
fi

# gobject-introspection: g-ir-compiler samt Grund-GIRs (freetype2, cairo …), mit denen PyInstaller auf
# dem Mac die Bibliothekspfade in den GObject-Typinformationen (typelibs) anpasst
PKGS="gtk4 pygobject pycairo gstreamer gst-plugins-base gst-plugins-good gst-plugins-bad gst-libav
      numpy mutagen pyinstaller adwaita-icon-theme hicolor-icon-theme librsvg gobject-introspection"
# Fortran-Laufzeit (für NumPy/OpenBLAS): ab 15.2 für macOS 11 gebaut, ohne dass das Paket es angibt
PKGS="$PKGS libgfortran5<15.2"
# Umgebung neu anlegen, wenn sie mit einem älteren Stand dieses Skripts gebaut wurde
ENV_STAMP=2
if [ -d "$ENV" ] && [ "$(cat "$ENV/.back2back-env" 2>/dev/null)" != "$ENV_STAMP" ]; then
    echo "== Umgebung wird neu angelegt (geänderte Paketauswahl)"
    rm -rf "$ENV"
fi
if [ ! -x "$ENV/bin/python" ]; then
    echo "== Pakete von conda-forge (dauert beim ersten Mal ein paar Minuten)"
    "$CONDA/bin/conda" create -y -q -p "$ENV" -c conda-forge --override-channels python=3.12 $PKGS
    echo "$ENV_STAMP" > "$ENV/.back2back-env"
else
    echo "== Pakete von conda-forge ergänzen (falls neue dazugekommen sind)"
    "$CONDA/bin/conda" install -y -q -p "$ENV" -c conda-forge --override-channels $PKGS
fi
export PATH="$ENV/bin:$PATH"
# GStreamer und GI aus der Umgebung, nicht aus einer Homebrew- oder MacPorts-Installation
unset GST_PLUGIN_PATH GST_PLUGIN_SYSTEM_PATH GI_TYPELIB_PATH 2>/dev/null || true

VERSION=$(git describe --tags --always 2>/dev/null || date +%Y%m%d)
NUM=$(echo "${VERSION#v}" | grep -oE '^[0-9]+(\.[0-9]+)*' || true)
export B2B_VERSION=${NUM:-0.0}
echo "== Version $VERSION"

echo "== Module und GStreamer prüfen"
python - <<'PY'
import gi
gi.require_version('Gtk', '4.0'); gi.require_version('Gst', '1.0')
from gi.repository import Gtk, Gst
import cairo, numpy, mutagen
Gst.init(None)
print('Gtk', Gtk.get_major_version(), Gtk.get_minor_version(), Gst.version_string(), 'numpy', numpy.__version__)
need = ['audioconvert', 'audiomixer', 'audioresample', 'autoaudiosink', 'osxaudiosink', 'scaletempo',
        'uridecodebin', 'volume', 'appsink', 'mpg123audiodec', 'flacparse', 'wavparse', 'qtdemux']
missing = [e for e in need if Gst.ElementFactory.find(e) is None]
# FLAC: flacdec (gst-plugins-good) oder avdec_flac (gst-libav); manche Ausgaben haben nur letzteren
if not any(Gst.ElementFactory.find(e) for e in ('flacdec', 'avdec_flac')):
    missing.append('flacdec/avdec_flac')
print('fehlt:', missing or 'nichts')
raise SystemExit(1 if missing else 0)
PY

echo "== PyInstaller"
rm -rf build dist/Back2Back dist/Back2Back.app
pyinstaller --noconfirm --clean --distpath dist --workpath build packaging/macos/back2back.spec
printf '%s\n' "$VERSION" > dist/Back2Back.app/Contents/Resources/VERSION.txt

echo "== Mindestversion"
bash packaging/macos/min-macos.sh dist/Back2Back.app || true

echo "== Selbsttest (öffnet kurz ein Fenster)"
SMOKE=$(mktemp -d)
dist/Back2Back.app/Contents/MacOS/Back2Back --smoke-test "$SMOKE" 2> "$SMOKE/stderr.txt" || {
    echo "Selbsttest fehlgeschlagen:"; tail -30 "$SMOKE/stderr.txt"; cat "$SMOKE/smoke-test.txt" 2>/dev/null; exit 1; }
cat "$SMOKE/smoke-test.txt"

echo "== DMG"
NAME="Back2Back-macos-$ARCH-$VERSION"
STAGE=$(mktemp -d)
cp -R dist/Back2Back.app "$STAGE/"
ln -s /Applications "$STAGE/Programme"
cp LICENSE "$STAGE/LICENSE.txt"
hdiutil create -volname "Back2Back" -srcfolder "$STAGE" -ov -format UDZO "dist/$NAME.dmg" >/dev/null
rm -rf "$STAGE"
echo
echo "Fertig: $ROOT/dist/$NAME.dmg"
echo "Die App liegt auch direkt unter $ROOT/dist/Back2Back.app"
