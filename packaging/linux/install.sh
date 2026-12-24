#!/bin/sh
# Trägt Back2Back für den aktuellen Benutzer ins Anwendungsmenü ein (Starter und Icon), so dass
# Menü, Dock und Taskleiste das Programm-Icon zeigen. Nichts wird kopiert außer Starter und Icons;
# das Programm läuft weiter aus diesem Ordner. Entfernen: install.sh --remove
set -e
APP_ID=com.wellenwandler.Back2Back
ROOT=$(cd "$(dirname "$0")/../.." && pwd)
DATA=${XDG_DATA_HOME:-$HOME/.local/share}
DESKTOP="$DATA/applications/$APP_ID.desktop"

if [ "$1" = "--remove" ]; then
    rm -f "$DESKTOP"
    find "$DATA/icons/hicolor" -name "$APP_ID.png" -delete 2>/dev/null || true
    echo "Back2Back aus dem Anwendungsmenü entfernt."
    exit 0
fi

for dir in "$ROOT"/icons/hicolor/*/apps; do
    size=$(basename "$(dirname "$dir")")
    mkdir -p "$DATA/icons/hicolor/$size/apps"
    cp "$dir/$APP_ID.png" "$DATA/icons/hicolor/$size/apps/"
done

mkdir -p "$DATA/applications"
cat > "$DESKTOP" <<DESKTOP_FILE
[Desktop Entry]
Type=Application
Name=Back2Back
Comment=Musiksammlung, DJ-Decks, Pioneer-USB-Export und Etiketten
Exec=python3 "$ROOT/main.py"
Path=$ROOT
Icon=$APP_ID
Terminal=false
Categories=AudioVideo;Audio;Player;
StartupWMClass=$APP_ID
DESKTOP_FILE

command -v gtk-update-icon-cache >/dev/null 2>&1 && gtk-update-icon-cache -q -t "$DATA/icons/hicolor" || true
command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database -q "$DATA/applications" || true
echo "Back2Back steht jetzt im Anwendungsmenü ($DESKTOP)."
