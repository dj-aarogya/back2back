"""Merkt verschobene Audiodateien, bis die Mediathek mit den neuen Pfaden gesichert ist.

Nach dem Bearbeiten wandern Dateien im Hintergrund in den passenden Ordner; der Track bekommt den neuen
Pfad erst danach, und gesichert wird noch etwas später. Endet das Programm dazwischen (Absturz, Strom weg),
zeigte die Mediathek auf Dateien, die es dort nicht mehr gibt. Deshalb steht jede Verschiebung vorher in
„verschoben.jsonl“ neben library.json; der nächste Start trägt fehlende neue Pfade nach.
Ohne GTK-Abhängigkeit, damit es testbar ist."""
import json
import os

NAME = "verschoben.jsonl"


def note(folder, old, new):
    """Vor dem Verschieben aufrufen. Wirft OSError."""
    with open(os.path.join(folder, NAME), "a", encoding="utf-8") as file:
        file.write(json.dumps([old, new]) + "\n")


def _entries(folder):
    try:
        with open(os.path.join(folder, NAME), encoding="utf-8") as file:
            lines = file.read().splitlines()
    except (OSError, ValueError):
        return []
    found = []
    for line in lines:
        try:
            old, new = json.loads(line)
        except (ValueError, TypeError):             # mitten im Schreiben abgebrochen
            continue
        found.append((old, new))
    return found


def recover(folder, tracks):
    """Neue Pfade für Tracks nachtragen, deren Datei verschoben, aber nicht mehr gesichert wurde.
    Gibt ihre Anzahl zurück."""
    entries = _entries(folder)
    if not entries:
        return 0
    moved, count = {old for old, _new in entries}, 0
    for track in tracks:
        if track.path not in moved or os.path.exists(track.path):
            continue
        path = track.path
        for old, new in entries:                    # auch mehrmals verschobene, der Reihe nach
            if path == old and not os.path.exists(path):
                path = new
        if path != track.path and os.path.isfile(path):
            track.path = path
            count += 1
    return count


def clear(folder):
    """Erst aufrufen, wenn die Mediathek gesichert ist."""
    try:
        os.remove(os.path.join(folder, NAME))
    except OSError:
        pass
