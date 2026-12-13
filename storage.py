"""Speichern und Laden als JSON.

Gespeichert werden alle Tracks (mit ihren Exemplaren), die Playlist-Struktur (Ordner und
Playlists mit Track-Referenzen) und Einstellungen. Die Gruppen unter den Sources (Datumsordner,
"Abgegeben", Favoriten …) werden nicht gespeichert, sondern aus Tracks und Exemplaren abgeleitet.
"""
import json
import os
import shutil

from gi.repository import GLib

from models import Copy, Cue, Track, normalize_color, normalize_rating
from sourcelist import PLAYLISTS

TRACK_FIELDS = ("title", "artist", "album", "genre", "number", "duration",
                "path", "date_added", "bpm", "musical_key",
                "album_artist", "artists", "disc", "compilation", "favorite", "origin",
                "itunes_id", "rekordbox_id", "rating", "color")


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
        if "rating" in props:                       # ältere Dateien kennen beides noch nicht
            props["rating"] = normalize_rating(props["rating"])
        if "color" in props:
            props["color"] = normalize_color(props["color"])
        copies = [Copy.from_dict(c) for c in entry.get("copies", [])]
        cues = [Cue.from_dict(c) for c in entry.get("cues", [])]
        track = Track(int(entry["id"]), uid=entry.get("uid"), copies=copies, grid=entry.get("grid"),
                      cues=cues, **props)                 # ohne uid (ältere Dateien): neue Kennung
        library[track.id] = track

    _import_nodes(sidebar, data.get("playlists", []), None)
    if any(not entry.get("uid") for entry in data.get("tracks", [])):
        # Neue feste Kennungen sofort sichern, damit sie beim nächsten Start dieselben sind
        # (Mixxx- und Netzwerk-Abgleich merken sich Tracks über sie). Die alte Datei bleibt daneben.
        shutil.copy2(path, path + ".vor-kennungen")
        save(path, library, sidebar, data.get("settings"))
    return library
