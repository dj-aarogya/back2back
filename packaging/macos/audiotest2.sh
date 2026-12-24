#!/bin/bash
# Hörtest 2 für die Audioausgabe unter macOS (Fehlersuche): spielt eine Audiodatei mit reinem
# GStreamer (ohne Back2Back) in Stufen ab – vom einfachsten Abspielen bis zum Aufbau der Decks.
# Aufruf im Quellordner:  bash packaging/macos/audiotest2.sh /Pfad/zu/einem/track.mp3
# Notieren, ab welcher Stufe es knistert.
set -u
FILE="${1:?Aufruf: bash packaging/macos/audiotest2.sh /Pfad/zu/track.mp3}"
GST="$HOME/back2back-build/env/bin/gst-launch-1.0"
[ -x "$GST" ] || { echo "Nicht gefunden: $GST (erst build-local.sh ausführen)"; exit 1; }
[ -f "$FILE" ] || { echo "Datei nicht gefunden: $FILE"; exit 1; }
unset GST_PLUGIN_PATH GST_PLUGIN_SYSTEM_PATH GST_PLUGIN_SCANNER
# als URI, Sonderzeichen kodiert (ohne Leer- und Sonderzeichen, die Pipelines werden zerlegt)
URI=$("$HOME/back2back-build/env/bin/python" -c 'import pathlib, sys; print(pathlib.Path(sys.argv[1]).resolve().as_uri())' "$FILE")
set -f                                  # keine Platzhalter (*, ?) beim Zerlegen
LOG="$HOME/b2b-audiotest2.txt"; : > "$LOG"
SRC="uridecodebin uri=$URI ! audioconvert ! audioresample"
F32="audio/x-raw,format=F32LE,layout=interleaved,channels=2,rate=48000"
F44="audio/x-raw,format=F32LE,layout=interleaved,channels=2,rate=44100"
S16="audio/x-raw,format=S16LE,layout=interleaved,channels=2,rate=44100"
OUT="audioconvert ! audioresample ! osxaudiosink"
MIX="audiomixer force-live=true latency=40000000"

play() {   # Stufe, Beschreibung, Pipeline
    echo; echo "Stufe $1: $2"
    echo "=== Stufe $1: $2" >> "$LOG"
    GST_DEBUG=2 GST_DEBUG_NO_COLOR=1 "$GST" -q $3 >> "$LOG" 2>&1 &
    local pid=$!
    sleep 8
    kill "$pid" 2>/dev/null; wait "$pid" 2>/dev/null
    sleep 1
}

echo "Jede Stufe spielt 8 Sekunden vom Anfang des Tracks."
play 1 "einfach abspielen"                              "$SRC ! osxaudiosink"
play 2 "als 16 Bit / 44,1 kHz"                          "$SRC ! $S16 ! $OUT"
play 3 "als Gleitkomma / 44,1 kHz"                      "$SRC ! $F44 ! $OUT"
play 4 "als Gleitkomma / 48 kHz (wie die Decks)"        "$SRC ! $F32 ! $OUT"
play 5 "mit Tempo-Stufe (scaletempo)"                   "$SRC ! scaletempo ! $F32 ! $OUT"
play 6 "mit Mixer"                                      "$SRC ! $F32 ! $MIX ! $F32 ! $OUT"
play 7 "mit Mixer und Takt (wie die Decks)"             "$SRC ! $F32 ! $MIX ! $F32 ! audioconvert ! audioresample ! clocksync ts-offset=-60000000 ! osxaudiosink"
play 8 "Mixer mit 44,1 kHz"                             "$SRC ! $F44 ! $MIX ! $F44 ! $OUT"
play 9 "Sinuston durch den Mixer (48 kHz)"              "audiotestsrc freq=440 volume=0.2 is-live=true ! $F32 ! $MIX ! $F32 ! $OUT"
echo
echo "Fertig. Ab welcher Stufe knistert es? Warnungen stehen in $LOG"
echo "Häufigste Warnungen:"
grep -o "WARN .*" "$LOG" | sed 's/0x[0-9a-f]*//g' | cut -c1-140 | sort | uniq -c | sort -rn | head -8
