#!/bin/sh
# Startbefehl der Pakete (.deb: /usr/bin/back2back, Flatpak: /app/bin/back2back)
HERE=$(dirname "$(readlink -f "$0")")
exec /usr/bin/python3 "$HERE/../share/back2back/main.py" "$@"
