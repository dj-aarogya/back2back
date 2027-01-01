"""Playlists als M3U-Dateien: angehakte Sidebar-Einträge in einen Ordner schreiben.

Für Player und Server, die Playlist-Dateien lesen (Navidrome, Jellyfin, VLC, foobar2000 …).
Pfade in den Dateien: relativ zur Playlist-Datei (Vorgabe; der Ordner liegt dann im selben
Verzeichnisbaum wie die Musik), absolut, oder absolut mit ersetztem Anfang (lokal "/Volumes/Musik"
-> auf dem Server "/music").

Playlist-Ordner kennen die meisten Player nicht: aus "Ordner › Playlist" wird der Name
"Ordner – Playlist". Eine kleine Liste im Zielordner (MANIFEST) merkt sich die hier geschriebenen
Dateien; was nicht mehr ausgewählt ist, wird beim nächsten Export entfernt, fremde Dateien
bleiben unberührt. Unveränderte Dateien werden nicht neu geschrieben.
"""
import json
import os
import re

from checktree import children as _children

EXTENSION = ".m3u8"
MANIFEST = ".back2back-playlists.json"
OLD_MANIFESTS = (".back2back-navidrome.json",)      # frühere Namen, werden übernommen
NAME_SEPARATOR = " – "
FOLDER_SETTING = "playlist_export_folder"
MARKS_SETTING = "playlist_export_marks"
MODE_SETTING = "playlist_export_paths"     # siehe PATH_MODES
FROM_SETTING = "playlist_export_from"      # Pfadanfang hier ...
TO_SETTING = "playlist_export_to"          # ... und dort, wo die Playlists gelesen werden
PATH_MODES = (("relative", "relativ zum Playlist-Ordner"), ("absolute", "absolut"),
              ("replace", "absolut, Pfadanfang ersetzen"))


def playlist_entries(sources, checked, playlists_source, tracks_of_item):
    """[(Name, [Tracks])] für die angehakten Blätter (Playlists, automatische Listen, Sources ohne
    Kinder). Die Kinder der Source „Playlists“ stehen ohne Präfix, alles andere mit dem Titel der
    Source davor, z. B. "Favoriten – Datum – 2024"."""
    out = []

    def walk(item, prefix):
        kids = _children(item)
        if kids:
            for child in kids:
                walk(child, prefix + [child.title])
            return
        if item not in checked:
            return
        lib_tracks = tracks_of_item(item)
        if lib_tracks or item.kind == "playlist":
            out.append((NAME_SEPARATOR.join(prefix) or item.title, lib_tracks))

    for source in sources:
        walk(source, [] if source is playlists_source else [source.title])
    return out


def safe_filename(name):
    """Dateiname aus dem Playlist-Namen (ohne Zeichen, die Windows, macOS oder Linux stören)."""
    text = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "-", name).strip(" .")
    return (text or "Playlist")[:180]


def make_path_mapper(folder, mode="relative", path_from="", path_to=""):
    """Funktion Pfad -> Text für die Playlist oder None, wenn sich der Pfad nicht abbilden lässt.
    relative: relativ zum Zielordner (immer mit "/"). absolute: der Pfad, wie er ist.
    replace: Anfang path_from durch path_to ersetzen (Pfade außerhalb von path_from: None)."""
    if mode == "absolute":
        return lambda path: os.path.abspath(path)
    if mode == "replace":
        src = os.path.normpath(os.path.expanduser(path_from or "")) if path_from else ""
        dst = (path_to or "").rstrip("/\\")

        def mapped(path):
            path = os.path.normpath(path)
            if not src:
                return path.replace(os.sep, "/")
            if path != src and not path.startswith(src.rstrip(os.sep) + os.sep):
                return None
            rest = path[len(src):].lstrip(os.sep).replace(os.sep, "/")
            return f"{dst}/{rest}" if dst else rest
        return mapped

    base = os.path.abspath(folder)

    def relative(path):
        try:
            return os.path.relpath(os.path.abspath(path), base).replace(os.sep, "/")
        except ValueError:                  # Windows: anderes Laufwerk
            return None
    return relative


def m3u_text(name, tracks, mapper):
    """(Inhalt, Anzahl übersprungener Tracks) einer Playlist im erweiterten M3U-Format."""
    lines = ["#EXTM3U", f"#PLAYLIST:{name}"]
    skipped = 0
    for track in tracks:
        target = mapper(track.path) if track.path else None
        if not target:
            skipped += 1
            continue
        who = f"{track.artist} - {track.title}" if track.artist else track.title
        lines.append(f"#EXTINF:{int(track.duration or 0) or -1},{who}")
        lines.append(target)
    return "\n".join(lines) + "\n", skipped


def _read_manifest(folder):
    files = []
    for name in (MANIFEST, *OLD_MANIFESTS):
        try:
            with open(os.path.join(folder, name), encoding="utf-8") as fh:
                files += json.load(fh).get("files", [])
        except (OSError, ValueError, AttributeError):
            continue
    return [f for f in files if isinstance(f, str) and f.endswith(EXTENSION) and "/" not in f
            and "\\" not in f]


def export(folder, entries, mapper):
    """Schreibt die Playlists nach folder. Gibt einen Bericht zurück:
    {"written", "unchanged", "removed", "skipped" (Tracks ohne abbildbaren Pfad), "playlists"}."""
    os.makedirs(folder, exist_ok=True)
    report = {"written": 0, "unchanged": 0, "removed": 0, "skipped": 0, "playlists": 0}
    files, taken = [], set()
    for name, tracks in entries:
        base = safe_filename(name)
        filename, n = base + EXTENSION, 2
        while filename.casefold() in taken:          # gleiche Namen (oder nur andere Schreibweise)
            filename, n = f"{base} ({n}){EXTENSION}", n + 1
        taken.add(filename.casefold())
        text, skipped = m3u_text(name, tracks, mapper)
        report["skipped"] += skipped
        report["playlists"] += 1
        path = os.path.join(folder, filename)
        try:
            with open(path, encoding="utf-8") as fh:
                same = fh.read() == text
        except OSError:
            same = False
        if same:
            report["unchanged"] += 1
        else:
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(text)
            os.replace(tmp, path)
            report["written"] += 1
        files.append(filename)

    for old in _read_manifest(folder):                # nicht mehr Ausgewähltes (nur eigene Dateien)
        if old.casefold() not in taken:
            try:
                os.remove(os.path.join(folder, old))
                report["removed"] += 1
            except FileNotFoundError:
                pass
    with open(os.path.join(folder, MANIFEST), "w", encoding="utf-8") as fh:
        json.dump({"files": files}, fh, ensure_ascii=False, indent=1)
    for name in OLD_MANIFESTS:
        try:
            os.remove(os.path.join(folder, name))
        except OSError:
            pass
    return report
