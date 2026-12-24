#!/bin/bash
# Höchste macOS-Mindestversion aller Programme und Bibliotheken im Paket (aus otool), z. B. „10.15“.
# Aufruf: min-macos.sh Back2Back.app [erlaubt] – mit „erlaubt“ endet es mit Fehler, wenn mehr verlangt wird.
APP=$1
LIMIT=$2
find "$APP" -type f \( -perm -u+x -o -name "*.dylib" -o -name "*.so" \) -print0 |
while IFS= read -r -d '' f; do
    otool -l "$f" 2>/dev/null | awk -v f="$f" '
        /LC_BUILD_VERSION/ { b = 1 } b && /minos/ { print $2, f; b = 0 }
        /LC_VERSION_MIN_MACOSX/ { v = 1 } v && /version/ { print $2, f; v = 0 }'
done | sort -t. -k1,1n -k2,2n -k3,3n | tail -5 > /tmp/minos.txt
cat /tmp/minos.txt
HIGHEST=$(tail -1 /tmp/minos.txt | cut -d" " -f1)
echo "Benötigt mindestens macOS $HIGHEST"
if [ -n "$LIMIT" ]; then
    newest=$(printf '%s\n%s\n' "$HIGHEST" "$LIMIT" | sort -t. -k1,1n -k2,2n -k3,3n | tail -1)
    if [ "$newest" != "$LIMIT" ]; then echo "Zu neu für macOS $LIMIT"; exit 1; fi
fi
