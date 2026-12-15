"""Speichern und Laden als JSON.

Gespeichert werden alle Tracks (mit ihren Exemplaren), die Playlist-Struktur (Ordner und
Playlists mit Track-Referenzen), unter "sync" die Einträge der Source „Abgleich“ (Playlists und
Listen je Quelle; sie bleiben auf diesem Gerät) und Einstellungen. Die Gruppen unter den Sources (Datumsordner,
"Abgegeben", Favoriten …) werden nicht gespeichert, sondern aus Tracks und Exemplaren abgeleitet.
"""
import json
import os

from gi.repository import GLib

from models import Copy, Cue, Track, normalize_genres, split_comment_tags
from externalsync import IMPORT_FOLDERS
from sourcelist import PLAYLISTS, SYNC

TRACK_FIELDS = ("title", "artist", "album", "genre", "number", "duration",
                "path", "date_added", "bpm", "musical_key",
                "album_artist", "artists", "disc", "compilation", "favorite", "origin",
                "itunes_id", "rekordbox_id", "rating", "color", "year", "isrc", "comment", "tags")


def default_path():
    folder = os.path.join(GLib.get_user_data_dir(), "back2back")
    os.makedirs(folder, exist_ok=True)
    return os.path.join(folder, "library.json")


# ---------- Speichern ----------
def _export_nodes(parent):
    nodes = []
    for i in range(parent.children.get_n_items()):
        child = parent.children.get_item(i)
        if child.kind == "folder":
            nodes.append({"type": "folder", "title": child.title,
                          "children": _export_nodes(child)})
        elif child.kind == "playlist":
            nodes.append({"type": "playlist", "title": child.title,
                          "track_ids": list(child.track_ids)})
    return nodes


def _export_sync(sidebar):
    """{Quelle: {"playlists": Knoten, "lists": {Schlüssel: Track-ids}}} der Source „Abgleich“."""
    out = {}
    for kind in IMPORT_FOLDERS:
        folder = sidebar.import_folder(kind)
        if folder is not None:
            out[kind] = {"playlists": _export_nodes(folder), "lists": sidebar.sync_lists(folder)}
    return out


def save(path, library, sidebar, settings=None):
    """Schreibt atomar (erst in eine temporäre Datei, dann umbenennen)."""
    data = {
        "settings": dict(settings or {}),
        "tracks": [
            {"id": t.id, "uid": t.uid,
             **{f: getattr(t, f) for f in TRACK_FIELDS},
             "copies": [c.to_dict() for c in t.copies],
             "grid": t.grid,
             "cues": [c.to_dict() for c in t.cues]}
            for t in library.values()
        ],
        "playlists": _export_nodes(sidebar.sources[PLAYLISTS]),
        "sync": _export_sync(sidebar),
    }
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


# ---------- Laden ----------
def load_settings(path):
    """Liest nur die Einstellungen (z. B. Lautstärke); {} wenn Datei fehlt oder defekt ist."""
    try:
        with open(path, encoding="utf-8") as fh:
            return dict(json.load(fh).get("settings", {}))
    except (OSError, ValueError, TypeError, AttributeError):
        return {}


def _import_nodes(sidebar, nodes, parent):
    for node in nodes:
        if node.get("type") == "folder":
            folder = sidebar.add_folder(node["title"], parent=parent)
            _import_nodes(sidebar, node.get("children", []), folder)
        else:
            sidebar.add_playlist(node["title"], track_ids=node.get("track_ids", []),
                                 parent=parent)


def load(path, sidebar):
    """Liest die Datei, legt die Playlists in der Sidebar an und gibt die Library
    (dict: track_id -> Track) zurück. Wirft OSError/ValueError/KeyError/TypeError bei Problemen."""
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)

    library = {}
    for entry in data.get("tracks", []):
        props = {k: v for k, v in entry.items() if k in TRACK_FIELDS}
        if "tags" not in props and "/*" in (props.get("comment") or ""):   # ältere Dateien
            tags, rest = split_comment_tags(props["comment"])
            if tags:
                props["tags"], props["comment"] = normalize_genres(";".join(tags)), rest
        copies = [Copy.from_dict(c) for c in entry.get("copies", [])]
        cues = [Cue.from_dict(c) for c in entry.get("cues", [])]
        track = Track(int(entry["id"]), uid=entry.get("uid"), copies=copies, grid=entry.get("grid"),
                      cues=cues, **props)
        library[track.id] = track

    _import_nodes(sidebar, data.get("playlists", []), None)
    sync = data.get("sync")
    for kind, entry in (sync.items() if isinstance(sync, dict) else ()):
        if kind not in IMPORT_FOLDERS or not isinstance(entry, dict):
            continue
        folder = sidebar.import_folder(kind, create=True)
        sidebar.set_sync_lists(kind, {k: [i for i in v if i in library]
                                      for k, v in (entry.get("lists") or {}).items()})
        _import_nodes(sidebar, entry.get("playlists") or [], folder)
    return library
