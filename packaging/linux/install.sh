#!/bin/sh
# Trägt Back2Back für den aktuellen Benutzer ins Anwendungsmenü ein (Starter und Icon), so dass
# Menü, Dock und Taskleiste das Programm-Icon zeigen. Nichts wird kopiert außer Starter und Icons;
# das Programm läuft weiter aus diesem Ordner. Entfernen: install.sh --remove
set -e
APP_ID=com.wellenwandler.Back2Back
ROOT=$(cd "$(dirname "$0")/../.." && pwd)
DATA=${XDG_DATA_HOME:-$HOME/.local/share}
DESKTOP="$DATA/applications/$APP_ID.desktop"

update_icon_cache() {
    # nur einen schon vorhandenen Cache auffrischen; ohne Cache findet GTK die Icons auch so
    if [ -f "$DATA/icons/hicolor/icon-theme.cache" ] && command -v gtk-update-icon-cache >/dev/null 2>&1; then
        gtk-update-icon-cache -q -f -t "$DATA/icons/hicolor" || rm -f "$DATA/icons/hicolor/icon-theme.cache"
    fi
    touch "$DATA/icons/hicolor" 2>/dev/null || true
}

if [ "$1" = "--remove" ]; then
    rm -f "$DESKTOP"
    find "$DATA/icons/hicolor" -name "$APP_ID.png" -delete 2>/dev/null || true
    # Icon-Cache nachziehen: ein veralteter Cache meldet das gelöschte Icon weiter als vorhanden,
    # dann zeigt das Menü auch für ein per .deb/Flatpak installiertes Back2Back kein Icon
    update_icon_cache
    command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database -q "$DATA/applications" || true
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

update_icon_cache
command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database -q "$DATA/applications" || true
echo "Back2Back steht jetzt im Anwendungsmenü ($DESKTOP)."
