"""Speichern und Laden als JSON.

Gespeichert werden alle Tracks (mit ihren Exemplaren), die Playlist-Struktur (Ordner und
Playlists mit Track-Referenzen), unter "sync" die Einträge der Source „Abgleich“ (Playlists und
Listen je Quelle; sie bleiben auf diesem Gerät) und Einstellungen. Die Gruppen unter den Sources (Datumsordner,
"Abgegeben", Favoriten …) werden nicht gespeichert, sondern aus Tracks und Exemplaren abgeleitet.
"""
import json
import os
import threading
import time

from gi.repository import GLib

import beatgrid
import smooth
from models import Copy, Cue, Track, normalize_genres, split_comment_tags
from externalsync import IMPORT_FOLDERS
from sourcelist import PLAYLISTS, SYNC

TRACK_FIELDS = ("title", "artist", "album", "genre", "number", "duration",
                "path", "date_added", "bpm", "musical_key",
                "album_artist", "artists", "disc", "compilation", "favorite", "origin",
                "itunes_id", "rekordbox_id", "rating", "color", "year", "isrc", "comment", "tags", "cover")


PAUSE = 0.002            # s Pause je Stück beim Schreiben im Hintergrund


def user_data_dir():
    """Datenordner des Benutzers (~/.local/share). Im Flatpak der des Systems, nicht der eigene
    unter ~/.var/app: so finden Flatpak und direkt gestartetes Programm dieselbe Mediathek."""
    if os.environ.get("FLATPAK_ID"):
        return os.environ.get("HOST_XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share")
    return GLib.get_user_data_dir()


def default_path():
    folder = os.path.join(user_data_dir(), "back2back")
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


def _plain(value):
    """Unabhängige Kopie verschachtelter dicts/Listen (z. B. Beatgrid), damit spätere Änderungen
    im Programm das Speichern im Hintergrund nicht stören."""
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return list(value) if smooth.flat(value) else [_plain(v) for v in value]
    return value


def snapshot(library, sidebar, settings=None):
    """Alle zu speichernden Daten als eigenständige Kopie (schnell, im Hauptthread)."""
    return {
        "settings": _plain(dict(settings or {})),
        "tracks": [
            {"id": t.id, "uid": t.uid,
             **{f: getattr(t, f) for f in TRACK_FIELDS},
             "copies": [c.to_dict() for c in t.copies],
             "grid": _plain(t.grid),
             "cues": [c.to_dict() for c in t.cues],
             **({"seen": _plain(t.seen)} if t.seen else {})}
            for t in library.values()
        ],
        "playlists": _export_nodes(sidebar.sources[PLAYLISTS]),
        "sync": _export_sync(sidebar),
    }


def write(path, data, pause=lambda: None):
    """Schreibt atomar (erst in eine temporäre Datei, dann umbenennen). Kompakt, ohne Einrückung:
    etwa halb so groß und deutlich schneller als eingerückt. `data` ist danach leer (smooth.write_json)."""
    tmp = path + ".tmp"
    with open(tmp, "wb") as fh:
        smooth.write_json(fh, data, pause)
    os.replace(tmp, path)


def save(path, library, sidebar, settings=None):
    """Sofort speichern (wartet auf ein laufendes Speichern im Hintergrund)."""
    data = snapshot(library, sidebar, settings)
    background.wait()
    write(path, data)
    background.error = None                # ein früherer Fehler im Hintergrund ist damit erledigt


class BackgroundSaver:
    """Schreibt im Hintergrund; der Hauptthread liefert nur den Schnappschuss. Kommen neue Daten,
    während noch geschrieben wird, folgt danach nur der neueste Stand."""

    def __init__(self):
        self._lock = threading.Lock()
        self._next = None                  # (Pfad, Daten) oder None
        self._thread = None
        self._hurry = False
        self.error = None                  # letzter Fehler (OSError) oder None

    def save(self, path, data):
        with self._lock:
            self._next = (path, data)
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, daemon=True)
                self._thread.start()

    def _run(self):
        while True:
            with self._lock:
                job, self._next = self._next, None
                if job is None:
                    self._thread = None
                    return
            path, data = job
            del job                            # sonst hielte es die Daten bis zum Schluss fest
            try:
                write(path, data, self._pause)
                self.error = None
            except OSError as err:
                self.error = err
                print("Speichern fehlgeschlagen:", err)

    def _pause(self):
        if not self._hurry:
            time.sleep(PAUSE)

    def wait(self):
        """Bis alles geschrieben ist (vor sofortigem Speichern, Sicherung und Beenden)."""
        self._hurry = True                 # jetzt wartet jemand darauf
        try:
            self._wait()
        finally:
            self._hurry = False

    def finish(self):
        """Aus einem anderen Thread: warten, bis alles geschrieben ist; wirft den Fehler (OSError), wenn es nicht
        ging. Der Hauptthread läuft dabei weiter, auch wenn die Festplatte lange braucht."""
        self._wait()
        if self.error is not None:
            raise self.error

    def _wait(self):
        while True:
            with self._lock:
                thread = self._thread
            if thread is None:
                return
            thread.join()


background = BackgroundSaver()


def save_in_background(path, library, sidebar, settings=None):
    background.save(path, snapshot(library, sidebar, settings))


# ---------- Laden ----------
# Beim Start liest load_settings die Datei, gleich danach load: der zweite Durchgang nimmt die
# schon gelesenen Daten, solange die Datei unverändert ist (einmal, dann vergessen)
_read_once = None       # (Pfad, (Änderungszeit, Größe), Daten)


def _stamp(path):
    st = os.stat(path)
    return st.st_mtime_ns, st.st_size


def _read(path):
    global _read_once
    cached, _read_once = _read_once, None
    if cached is not None and cached[0] == path:
        try:
            if cached[1] == _stamp(path):
                return cached[2]
        except OSError:
            pass
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def load_settings(path):
    """Liest nur die Einstellungen (z. B. Lautstärke); {} wenn Datei fehlt oder defekt ist."""
    global _read_once
    try:
        stamp = _stamp(path)
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        _read_once = (path, stamp, data)
        return dict(data.get("settings", {}))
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
    data = _read(path)

    library = {}
    for entry in data.get("tracks", []):
        props = {k: v for k, v in entry.items() if k in TRACK_FIELDS}
        if "tags" not in props and "/*" in (props.get("comment") or ""):   # ältere Dateien
            tags, rest = split_comment_tags(props["comment"])
            if tags:
                props["tags"], props["comment"] = normalize_genres(";".join(tags)), rest
        copies = [Copy.from_dict(c) for c in entry.get("copies", [])]
        cues = [Cue.from_dict(c) for c in entry.get("cues", [])]
        track = Track(int(entry["id"]), uid=entry.get("uid"), copies=copies,
                      grid=beatgrid.without_extra_beats(entry.get("grid")),
                      cues=cues, seen=entry.get("seen"), **props)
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
