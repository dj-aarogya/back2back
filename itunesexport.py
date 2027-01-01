"""Playlists samt Ordnern als iTunes-Mediathek (XML) schreiben, ohne GTK (Fenster: itunesexportdialog.py).

Vor allem für Mixxx: Dessen eigene Playlists kennen keine Ordner, seine iTunes-Verknüpfung schon. Aufbau wie die XML
von iTunes; Mixxx liest der Reihe nach und braucht darum Name und Nummer vor den Einträgen und jeden Ordner vor
seinem Inhalt.

Ohne BPM: Das Format kennt nur ganze Zahlen, und Mixxx legte neue Tracks damit samt falschem Beatgrid an.

Geschrieben wird immer FILENAME im gewählten Ordner, und nur, wenn dort keine fremde Datei liegt (MARK am Ende).
"""
import datetime
import filecmp
import hashlib
import os
import plistlib
import re
from collections import namedtuple
from pathlib import Path

from checktree import children as _children

FILENAME = "Back2Back iTunes.xml"
MARK = b"<!-- Back2Back -->\n"
FOLDER_SETTING = "itunes_export_folder"
MARKS_SETTING = "itunes_export_marks"
AUTO_SETTING = "itunes_export_auto"        # beim Beenden von selbst schreiben
CLEAN_SETTING = "itunes_export_clean"      # beim letzten Beenden war die Datei aktuell
ERROR_SETTING = "itunes_export_error"      # … oder ließ sich nicht schreiben (Meldung für den nächsten Start)

Node = namedtuple("Node", "title children tracks")       # children: None bei einer Playlist, tracks: None beim Ordner
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")     # in XML verboten


class ForeignFile(OSError):
    """Am Ziel liegt eine Datei, die nicht von hier stammt."""


def nodes(sources, checked, playlists_source, tracks_of_item):
    """Baum der angehakten Einträge. Was in „Playlists“ steht, kommt nach oben, alles andere in einen Ordner mit dem
    Namen seiner Source. Leere Ordner und leere automatische Listen entfallen."""
    def walk(item):
        kids = _children(item)
        if kids:
            below = [node for node in map(walk, kids) if node]
            return Node(item.title, below, None) if below else None
        if item not in checked:
            return None
        tracks = list(tracks_of_item(item))
        return Node(item.title, None, tracks) if tracks or item.kind == "playlist" else None

    out = []
    for source in sources:
        node = walk(source)
        if node:
            out += node.children if source is playlists_source and node.children is not None else [node]
    return out


def playlists(tree):
    """Alle Playlists im Baum, ohne die Ordner."""
    for node in tree:
        if node.children is None:
            yield node
        else:
            yield from playlists(node.children)


def _persistent_id(text):
    return hashlib.sha1(text.encode("utf-8", "replace")).hexdigest()[:16].upper()


def _date(text):
    try:
        return datetime.datetime.fromisoformat(text).replace(tzinfo=None, microsecond=0)
    except (TypeError, ValueError):
        return None


def _track(track):
    number, disc = (int(t) if t.isascii() and t.isdigit() else 0 for t in (track.number.strip(), track.disc.strip()))
    year = track.year[:4]
    entry = {
        "Track ID": track.id, "Name": track.title, "Artist": track.artist, "Album Artist": track.album_artist,
        "Album": track.album, "Genre": track.genre.replace(";", ","), "Total Time": int(track.duration) * 1000,
        "Disc Number": disc, "Track Number": number, "Year": int(year) if year.isascii() and year.isdigit() else 0,
        "Date Added": _date(track.date_added), "Comments": track.comment,
        "Rating": track.rating * 20, "Compilation": track.compilation, "Loved": track.favorite,
        "Persistent ID": _persistent_id("track " + track.uid), "Track Type": "File",
        "Location": Path(os.path.abspath(track.path)).as_uri()}
    return {key: _CONTROL.sub("", value) if isinstance(value, str) else value for key, value in entry.items() if value}


def library(tree):
    """(Inhalt der XML als dict, Zahl der Tracks ohne Audiodatei)."""
    tracks, missing, lists = {}, set(), []
    for node in playlists(tree):
        for track in node.tracks:
            if track.path:
                tracks[track.id] = track
            else:
                missing.add(track.id)
    number = max(tracks, default=0)

    def add(title, key, ids, **more):
        nonlocal number
        number += 1
        entry = {"Name": _CONTROL.sub("", title), "Playlist ID": number, "Playlist Persistent ID": _persistent_id(key),
                 **more, "All Items": True}
        lists.append(entry)
        return entry, ids

    def fill(entry, ids):
        if ids:                                              # Mixxx bricht sonst beim leeren <array/> anders ab
            entry["Playlist Items"] = [{"Track ID": tid} for tid in ids]

    def walk(node, key, parent):
        """Trägt den Eintrag ein und gibt seine Tracks zurück; ein Ordner zeigt wie in iTunes alles darin."""
        key = f"{key}\0{node.title}"
        while key in used:                                   # gleicher Name im selben Ordner
            key += "+"
        used.add(key)
        more = {"Parent Persistent ID": parent} if parent else {}
        if node.children is None:
            entry, ids = add(node.title, key, [t.id for t in node.tracks if t.path], **more)
        else:
            entry, _ids = add(node.title, key, None, **more, Folder=True)
            ids = list(dict.fromkeys(tid for child in node.children
                                     for tid in walk(child, key, entry["Playlist Persistent ID"])))
        fill(entry, ids)
        return ids

    used = set()
    fill(*add("Library", "library", list(tracks), Master=True, Visible=False))
    for node in tree:
        walk(node, "list", "")
    return {"Major Version": 1, "Minor Version": 1, "Application Version": "12.0", "Features": 5,
            "Show Content Ratings": True, "Library Persistent ID": _persistent_id("Back2Back"),
            "Tracks": {str(tid): _track(track) for tid, track in tracks.items()}, "Playlists": lists}, len(missing)


def _ours(path):
    with open(path, "rb") as fh:
        fh.seek(max(os.path.getsize(path) - len(MARK), 0))
        return fh.read() == MARK


def write(folder, tree):
    """Schreibt FILENAME nach folder (wirft OSError). Bericht: {"path", "playlists", "tracks", "missing", "changed"}."""
    path = os.path.join(folder, FILENAME)
    if os.path.exists(path) and not _ours(path):
        raise ForeignFile(f"„{path}“ stammt nicht von Back2Back und bleibt unverändert.")
    data, missing = library(tree)
    tmp = path + ".tmp"
    with open(tmp, "wb") as fh:
        plistlib.dump(data, fh, sort_keys=False)
        fh.write(MARK)
    changed = not (os.path.exists(path) and filecmp.cmp(tmp, path, shallow=False))
    if changed:
        os.replace(tmp, path)
    else:
        os.remove(tmp)
    return {"path": path, "playlists": sum(1 for _p in playlists(tree)), "tracks": len(data["Tracks"]),
            "missing": missing, "changed": changed}
