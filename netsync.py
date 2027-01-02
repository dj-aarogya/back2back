"""Abgleich mehrerer Geräte über einen Ordner im Netzwerk (Fenster in netdialog.py).

Im Austauschordner (eine Freigabe auf dem NAS, ein Syncthing- oder Nextcloud-Ordner …) liegt der
gemeinsame Stand back2back-netz.json: alle Tracks (über ihre feste Kennung uid), die Playlists und
die geräteübergreifenden Einstellungen. Jedes Gerät merkt sich lokal den Stand nach seinem letzten
Abgleich (netz-abgleich.json neben der Mediathek). Daraus folgt je Feld, wer geändert hat
(merge3); nur wenn beide Seiten dasselbe Feld geändert haben, gewinnt die gewählte Seite.

Pfade: Liegt eine Datei unter dem Basis-Pfad des Geräts, wird sie relativ gespeichert ("rel");
jedes Gerät setzt seinen eigenen Basis-Pfad davor. Sonst bleibt der Pfad absolut ("abs").

Audiodateien: Der Audio-Ordner im Netzwerk spiegelt den Basis-Pfad. Fehlende Dateien werden in
die jeweils andere Richtung kopiert, bei Unterschieden gewinnt die neuere; gelöscht wird nichts.
Umbenanntes und Gelöschtes bleibt so im Netzwerk liegen: find_orphans() findet es, move_orphans()
verschiebt es auf Wunsch in den Ordner entfernt/ im Austauschordner.

Cover aus der eigenen Ablage (covers.py) liegen im Austauschordner unter cover/ und werden immer mit abgeglichen.

Während ein Gerät abgleicht, liegt die Sperre sperre.json im Austauschordner.
"""
import datetime
import errno
import json
import os
import platform
import shutil
import time
import unicodedata
from collections import namedtuple
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

import beatgrid
import covers
import merge3
import smooth
from merge3 import MISSING, PULL, PUSH

STATE_FILE = "back2back-netz.json"
LOCK_FILE = "sperre.json"
BACKUP_FOLDER = "sicherungen"
REMOVED_FOLDER = "entfernt"
LIST_FILE = "back2back-dateien.json"     # im Audio-Ordner, siehe FileList
LIST_DAYS = 30                           # so lange gilt die Dateiliste, ohne dass alles durchgesehen wird
READERS = 8                              # so viele Ordner der Freigabe auf einmal lesen: Das meiste ist Warten
LOCK_STALE = 15 * 60                     # Sekunden; ältere Sperren gelten als verwaist
FORMAT = 1

TRACK_FIELDS = ("title", "artist", "album", "genre", "number", "duration", "date_added", "bpm",
                "musical_key", "album_artist", "artists", "disc", "compilation", "favorite",
                "itunes_id", "rekordbox_id", "rating", "color", "year", "isrc", "comment", "tags",
                "cover", "copies", "grid", "cues", "seen", "loc")
FIELD_LABELS = {"loc": "Datei", "cover": "Cover", "copies": "Exemplare", "cues": "Cues", "grid": "Beatgrid",
                "musical_key": "Tonart", "bpm": "BPM", "rating": "Bewertung", "color": "Farbe",
                "title": "Titel", "artist": "Artist", "album": "Album", "genre": "Genre",
                "year": "Erscheinungsjahr", "isrc": "ISRC", "comment": "Kommentar", "tags": "Tags",
                "seen": "Stand mit den Hauptquellen"}
# Einstellungen, die alle Geräte teilen (der Rest – Fenster, Pfade, Lautstärke … – bleibt lokal; auch „copy_on_import“:
# Es gehört zum Basis-Pfad, und ein Gerät ohne ihn schaltete es sonst bei den anderen ab)
SHARED_SETTINGS = ("artist_exceptions", "backup_keep", "color_names",
                   "deck_analyze_key", "deck_autoplay", "deck_loop_beats", "deck_snap", "default_format",
                   "delete_files", "expert_mode", "export_copy", "export_sync", "field_ignore",
                   "field_sources", "hidden_lists", "hidden_sources",
                   "inventory_locations", "key_format",
                   "mp3_offset_ms", "reorganize", "save_covers", "shortcuts", "source_groups", "split_length",
                   "sync_itunes_added", "sync_itunes_modes", "sync_itunes_playlists", "sync_mixxx",
                   "sync_rekordbox", "sync_rekordbox_modes",
                   "sync_traktor", "sync_traktor_modes", "sync_traktor_both")
WRITE_BUFFER = 1 << 20                   # Bytes je Schreibvorgang: In kleinen Stücken dauert es übers Netz Minuten
AUDIO_SLACK = 2.0                        # Sekunden Unterschied in der Änderungszeit, die nicht zählen


def device_name(settings=None):
    name = (settings or {}).get("net_device") or platform.node() or "Gerät"
    return str(name)


def now_text():
    return datetime.datetime.now().isoformat(timespec="seconds")


# ---------- Namen auf der Freigabe ----------
# Windows-Freigaben (SMB) lehnen diese Zeichen in Namen ab. Dort heißt die Datei mit ähnlich aussehenden Zeichen; im
# gemeinsamen Stand und auf den Geräten bleibt der Name, wie er ist.
SHARE_CHARS = str.maketrans({":": "\ua789", "|": "\u01c0", '"': "\u2033", "?": "\uff1f", "*": "\uff0a", "<": "\u2039",
                             ">": "\u203a", "\\": "\uff3c", **{chr(i): "_" for i in range(32)}})
SHARE_ENDS = {".": "\u2024", " ": "\u2420"}             # am Ende eines Namens verschluckt Windows sie


def share_name(name):
    """Der Name einer Datei oder eines Ordners, wie ihn jede Freigabe annimmt."""
    name = name.translate(SHARE_CHARS)
    return name[:-1] + SHARE_ENDS[name[-1]] if name[-1:] in SHARE_ENDS else name


def _share_rel(loc):
    return "/".join(map(share_name, loc["rel"].split("/"))) if _is_rel(loc) else None


def share_path(root, rel, exists=os.path.lexists):
    """Pfad zu rel im Audio-Ordner im Netzwerk. Ein Name, der dort schon unverändert liegt (die Freigabe nimmt ihn an),
    bleibt, solange es den angepassten nicht gibt."""
    path = root
    for part in rel.split("/"):
        safe = os.path.join(path, share_name(part))
        plain = os.path.join(path, part)
        path = plain if safe == plain or not exists(safe) and exists(plain) else safe
    return path


class Listing:
    """os.stat für viele Dateien: liest jeden Ordner einmal, statt die Freigabe nach jeder Datei einzeln zu fragen."""

    def __init__(self):
        self._folders = {}                              # Ordner -> ({Name: stat}, {Name zum Vergleichen}) oder None

    def _read(self, folder):
        if folder not in self._folders:
            found = {}
            try:
                with os.scandir(folder) as entries:
                    for entry in entries:
                        try:
                            found[entry.name] = entry.stat()
                        except OSError:                 # z. B. ein Verweis ins Leere
                            pass
                self._folders[folder] = found, {_name_key(name) for name in found}
            except (FileNotFoundError, NotADirectoryError):
                self._folders[folder] = {}, set()
            except OSError:                             # nicht lesbar: doch einzeln fragen
                self._folders[folder] = None
        return self._folders[folder]

    def read_all(self, folders, progress=None, cancelled=None):
        """Viele Ordner gleichzeitig lesen; danach antwortet stat() ohne Wartezeit."""
        folders = [f for f in dict.fromkeys(folders) if f not in self._folders]
        count = [0]

        def read(folder):
            if not (cancelled and cancelled()):
                self._read(folder)
                count[0] += 1
                if progress:
                    progress(count[0], len(folders))
        with ThreadPoolExecutor(READERS, "freigabe") as pool:
            list(pool.map(read, folders))

    def stat(self, path):
        """Wie os.stat, None statt eines Fehlers."""
        folder, name = os.path.split(path)
        known = self._read(folder)
        if known is not None:
            if name in known[0]:
                return known[0][name]
            if _name_key(name) not in known[1] and share_name(name) == name:
                return None
        try:                                            # andere Schreibweise, oder ein Name, den die Freigabe anders zeigt
            return os.stat(path)
        except OSError:
            return None

    def exists(self, path):
        return self.stat(path) is not None


# ---------- Pfade ----------
def _inside(path, folder):
    try:
        return bool(folder) and os.path.commonpath([os.path.abspath(path), os.path.abspath(folder)]) \
            == os.path.abspath(folder)
    except ValueError:                                  # andere Laufwerke unter Windows
        return False


def audio_folder(settings):
    """Der Audio-Ordner im Netzwerk. Ein Name ohne vollständigen Pfad ist ein Unterordner im Austauschordner; sonst läge
    er dort, wo das Programm gestartet wurde, also auf der eigenen Platte."""
    folder = settings.get("net_folder") or ""
    return os.path.join(folder, settings.get("net_audio") or "Musik") if folder else settings.get("net_audio") or ""


def shared_state(folder):
    """Der gemeinsame Stand aus dem Austauschordner, None, wenn es noch keinen gibt. Wirft OSError, wenn er da ist, sich
    aber nicht lesen lässt: Als leer gelesen hieße das, im Netzwerk sei alles gelöscht."""
    path = os.path.join(folder, STATE_FILE)
    state = read_json(path)
    if state is None and os.path.lexists(path):
        raise OSError(f"{path} lässt sich nicht lesen.")
    return state


def location(path, base, net_audio=""):
    """{"rel": "Artist/Album/x.mp3"} unter dem Basis-Pfad, sonst {"abs": Pfad}; None ohne Pfad.

    Ohne Basis-Pfad zeigen Tracks auf die Dateien im Audio-Ordner im Netzwerk (siehe local_path);
    auch die gelten dann als relativ, damit sie nicht als geänderter Ort zurückgeschrieben werden."""
    if not path:
        return None
    root = base or net_audio
    if root and _inside(path, root):
        return {"rel": os.path.relpath(os.path.abspath(path), os.path.abspath(root)).replace(os.sep, "/")}
    return {"abs": path}


def local_path(loc, base, net_audio=""):
    """Pfad auf diesem Gerät zu loc. Ohne Basis-Pfad wird die Datei im Netzwerk benutzt."""
    if not loc:
        return ""
    if "rel" in loc:
        if base:
            return os.path.join(base, *loc["rel"].split("/"))
        return share_path(net_audio, loc["rel"]) if net_audio else ""
    return loc.get("abs", "")


# ---------- Stand ----------
def track_record(track, base, net_audio=""):
    record = {f: getattr(track, f) for f in TRACK_FIELDS if f not in ("copies", "grid", "cues", "seen", "loc")}
    record["copies"] = [c.to_dict() for c in track.copies]
    record["grid"] = track.grid
    record["cues"] = [c.to_dict() for c in track.cues]
    record["seen"] = track.seen or None
    record["loc"] = location(track.path, base, net_audio)
    return json.loads(json.dumps(record))               # einheitlich (Tupel -> Listen, Floats)


def playlists_with_uids(nodes, uid_of):
    out = []
    for node in nodes:
        if node["type"] == "folder":
            out.append({"type": "folder", "title": node["title"],
                        "children": playlists_with_uids(node["children"], uid_of)})
        else:
            out.append({"type": "playlist", "title": node["title"],
                        "tracks": [uid_of[i] for i in node["track_ids"] if i in uid_of]})
    return out


def playlists_with_ids(nodes, id_of):
    out = []
    for node in nodes:
        if node["type"] == "folder":
            out.append({"type": "folder", "title": node["title"],
                        "children": playlists_with_ids(node.get("children", []), id_of)})
        else:
            out.append({"type": "playlist", "title": node["title"],
                        "track_ids": [id_of[u] for u in node.get("tracks", []) if u in id_of]})
    return out


def local_state(library, playlist_nodes, settings, base, net_audio=""):
    """Der Stand dieses Geräts im Format des Austauschordners."""
    uid_of = {t.id: t.uid for t in library.values()}
    shared = {k: settings[k] for k in SHARED_SETTINGS if k in settings}
    if not shared.get("source_groups"):                   # noch nichts gewählt: der Stand der anderen Geräte gilt
        shared.pop("source_groups", None)
    return {"tracks": {t.uid: track_record(t, base, net_audio) for t in library.values()},
            "on_share": not base,                         # Orte tragen die Namen von der Freigabe
            "playlists": playlists_with_uids(playlist_nodes, uid_of),
            "settings": shared}


def read_json(path):
    try:
        with open(path, encoding="utf-8") as fh:
            data = smooth.load_json(fh)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def write_json(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", buffering=WRITE_BUFFER) as fh:
        json.dump(data, fh, ensure_ascii=False)
    replace_file(tmp, path)


# ---------- Dateien auf Netzlaufwerken ----------
# SMB-Freigaben (gvfs, cifs) können oft keine Rechte oder erweiterten Attribute setzen und
# manchmal keine Datei beim Umbenennen ersetzen; das darf den Abgleich nicht scheitern lassen.
def replace_file(tmp, path):
    """Wie os.replace; ersetzt das Laufwerk keine vorhandene Datei, wird sie erst entfernt."""
    try:
        os.replace(tmp, path)
    except OSError:
        if not os.path.exists(path):
            raise
        os.remove(path)
        os.rename(tmp, path)


def copy_file(source, target):
    """Kopiert Inhalt und, soweit das Ziel es zulässt, Zeitstempel und Rechte.

    Gibt True zurück, wenn die Änderungszeit übernommen wurde."""
    shutil.copyfile(source, target)
    try:
        shutil.copystat(source, target)
        return True
    except OSError:
        pass
    try:
        st = os.stat(source)
        os.utime(target, ns=(st.st_atime_ns, st.st_mtime_ns))
        return True
    except OSError:
        return False


def empty_state():
    return {"tracks": {}, "playlists": [], "settings": {}}


# ---------- Sperre ----------
class LockError(Exception):
    pass


def acquire_lock(folder, device):
    """Legt die Sperre an; LockError, wenn ein anderes Gerät gerade abgleicht."""
    path = os.path.join(folder, LOCK_FILE)
    holder = read_json(path)
    if holder and holder.get("device") != device and time.time() - holder.get("time", 0) < LOCK_STALE:
        raise LockError(f"„{holder.get('device')}“ gleicht gerade ab (seit "
                        f"{int((time.time() - holder.get('time', 0)) / 60)} min).")
    write_json(path, {"device": device, "time": time.time()})


def release_lock(folder, device):
    path = os.path.join(folder, LOCK_FILE)
    holder = read_json(path)
    if holder is None or holder.get("device") == device:
        try:
            os.remove(path)
        except OSError:
            pass


# ---------- Plan ----------
@dataclass
class Plan:
    pull: dict = field(default_factory=dict)            # uid -> {Feld: Wert} (geänderte Felder)
    push: dict = field(default_factory=dict)            # uid -> {Feld: Wert}
    new_local: list = field(default_factory=list)       # uids, die hier neu angelegt werden
    new_remote: list = field(default_factory=list)      # uids, die ins Netzwerk kommen
    delete_local: list = field(default_factory=list)    # uids, die hier entfernt werden
    delete_remote: list = field(default_factory=list)
    conflicts: list = field(default_factory=list)       # (uid, Feld)
    playlists: str = None                               # None, PULL oder PUSH
    settings_pull: dict = field(default_factory=dict)
    settings_push: dict = field(default_factory=dict)
    merged: dict = None                                 # Stand nach dem Abgleich (für beide Seiten)
    remote_info: dict = field(default_factory=dict)     # wer zuletzt abgeglichen hat
    unreachable: int = 0                                # Tracks mit festem Pfad, den es hier nicht gibt

    def track_changes(self):
        return (len(self.pull) + len(self.new_local) + len(self.delete_local),
                len(self.push) + len(self.new_remote) + len(self.delete_remote))

    def has_changes(self):
        return bool(self.pull or self.push or self.new_local or self.new_remote or self.delete_local
                    or self.delete_remote or self.playlists or self.settings_pull or self.settings_push)


def _is_rel(loc):
    return bool(loc) and "rel" in loc


def _decide_loc(old, ours, theirs, prefer):
    """Der Ort einer Datei: ein Pfad relativ zum Basis-Pfad gilt auf jedem Gerät und gewinnt
    gegen einen festen Pfad, der nur auf einem Gerät stimmt (z. B. von einem Abgleich, bevor die
    Dateien im Basis-Pfad lagen)."""
    if ours != theirs and _is_rel(ours) != _is_rel(theirs):
        return (PUSH if _is_rel(ours) else PULL), False
    return merge3.decide(old, ours, theirs, None, prefer)


def plan(local, remote, base, prefer="ours"):
    """local, remote, base: Stände (base leer = erster Abgleich dieses Geräts)."""
    result = Plan(remote_info={k: remote.get(k) for k in ("device", "updated")})
    merged = {"tracks": {}, "playlists": None, "settings": {}}
    base_tracks = base.get("tracks", {})
    ours_all, theirs_all = local.get("tracks", {}), remote.get("tracks", {})
    for uid in set(ours_all) | set(theirs_all):
        ours, theirs, old = ours_all.get(uid), theirs_all.get(uid), base_tracks.get(uid)
        if ours is not None and local.get("on_share") and _is_rel(ours.get("loc")):
            for known in (theirs, old):                  # dort nur anders geschrieben: nicht umbenannt
                if known is not None and _share_rel(known.get("loc")) == ours["loc"]["rel"]:
                    ours = dict(ours, loc=known["loc"])
                    break
        if ours is not None and theirs is not None:
            record, pull, push = {}, {}, {}
            for name in TRACK_FIELDS:
                a, b = ours.get(name), theirs.get(name)
                if name not in theirs:                   # von einer älteren Version geschrieben
                    action, conflict = (None if merge3.is_empty(a) else PUSH), False
                elif name == "loc":
                    action, conflict = _decide_loc(old.get(name, MISSING) if old else MISSING,
                                                   a, b, prefer)
                else:
                    action, conflict = merge3.decide(old.get(name, MISSING) if old else MISSING,
                                                     a, b, None, prefer)
                if conflict:
                    result.conflicts.append((uid, name))
                if action == PULL:
                    pull[name] = b
                elif action == PUSH:
                    push[name] = a
                record[name] = b if action == PULL else a
            if pull:
                result.pull[uid] = pull
            if push:
                result.push[uid] = push
            merged["tracks"][uid] = record
        elif ours is not None:                           # nur hier
            if old is not None and ours == old:
                result.delete_local.append(uid)          # anderswo gelöscht, hier unverändert
            else:
                result.new_remote.append(uid)
                merged["tracks"][uid] = ours
        else:                                            # nur im Netzwerk
            if old is not None and theirs == old:
                result.delete_remote.append(uid)         # hier gelöscht, dort unverändert
            else:
                result.new_local.append(uid)
                merged["tracks"][uid] = theirs
    action, conflict = merge3.decide(base.get("playlists", MISSING) if base else MISSING,
                                     local.get("playlists", []), remote.get("playlists", []),
                                     None, prefer)
    result.playlists = action
    if conflict:
        result.conflicts.append(("", "playlists"))
    merged["playlists"] = remote.get("playlists", []) if action == PULL else local.get("playlists", [])
    for key in set(local.get("settings", {})) | set(remote.get("settings", {})):
        a, b = local["settings"].get(key, MISSING), remote.get("settings", {}).get(key, MISSING)
        if b is MISSING:
            merged["settings"][key] = a
            result.settings_push[key] = a
            continue
        if a is MISSING:
            merged["settings"][key] = b
            if key in SHARED_SETTINGS:      # sonst (hier nicht geteilt): nur durchreichen
                result.settings_pull[key] = b
            continue
        action, _c = merge3.decide(base.get("settings", {}).get(key, MISSING), a, b, None, prefer)
        merged["settings"][key] = b if action == PULL else a
        if action == PULL:
            result.settings_pull[key] = b
        elif action == PUSH:
            result.settings_push[key] = a
    result.merged = merged
    result.unreachable = sum(1 for record in merged["tracks"].values()
                             if (record.get("loc") or {}).get("abs")
                             and not os.path.isfile(record["loc"]["abs"]))
    return result


# ---------- In die Mediathek übernehmen ----------
def apply_record(track, changes, base, net_audio=""):
    """Setzt Felder eines Track-Eintrags (changes: Feld -> Wert) an einem unserer Tracks."""
    from models import Copy, Cue
    for name, value in changes.items():
        if name == "loc":
            track.path = local_path(value, base, net_audio)
        elif name == "copies":
            before = track.copies
            track.copies = [Copy.from_dict(c) for c in value or []]
            for old, new in zip(before, track.copies):   # ältere Versionen kennen die Kennung nicht
                if not new.uid and old.format == new.format:
                    new.uid, new.cover = old.uid, new.cover or old.cover
                    if not new.discogs_id and not new.discogs_fixed:
                        new.discogs_id, new.discogs_fixed = old.discogs_id, old.discogs_fixed
        elif name == "seen":
            track.seen = dict(value or {})
        elif name == "cues":
            track.cues = [Cue.from_dict(c) for c in value or []]
        elif name == "grid":
            track.grid = beatgrid.without_extra_beats(value)     # Stand aus einer älteren Version
        elif value is not None:
            setattr(track, name, value)
    track.update_summary()


# ---------- Audiodateien ----------
@dataclass
class AudioJob:
    source: str
    target: str
    upload: bool
    size: int
    cover: bool = False                                 # Bild der eigenen Ablage
    rel: str = ""                                       # Eintrag in der Dateiliste


def _same(size, mtime, other_size, other_mtime):
    return size == other_size and abs(mtime - other_mtime) <= AUDIO_SLACK


class FileList:
    """Die Dateiliste im Audio-Ordner im Netzwerk: {Pfad wie im gemeinsamen Stand: [Größe, Änderungszeit]}, None für ein
    cover.png, das es nicht gibt. Sie erspart dem Vergleich, die ganze Freigabe durchzusehen. Geglaubt wird ihr nur, wo sie
    zur eigenen Datei passt; alles andere wird nachgesehen (audio_plan). Eine veraltete Liste kostet also Zeit, aber keine
    Datei. Was jemand direkt auf der Freigabe löscht oder ersetzt, findet erst die gründliche Prüfung."""

    def __init__(self, net_audio):
        self._path = os.path.join(net_audio, LIST_FILE)
        self._changes = {}
        self.complete = False                           # gerade alles geprüft?
        self._load()

    def _load(self):
        data = read_json(self._path) or {}
        files = data.get("files")
        self.files = files if isinstance(files, dict) else {}
        self.checked = data.get("checked") if self.files and isinstance(data.get("checked"), str) else ""

    def agrees(self, rel, found, cover):
        """Passt der Eintrag zur eigenen Datei (found: os.stat oder None)?"""
        entry = self.files.get(rel, MISSING)
        if found is None:
            return cover and entry is None
        try:
            return entry not in (None, MISSING) and _same(found.st_size, found.st_mtime, *entry)
        except (TypeError, ValueError):                 # unbrauchbarer Eintrag
            return False

    def put(self, rel, found):
        entry = [found.st_size, round(found.st_mtime, 2)] if found is not None else None
        if self.files.get(rel, MISSING) != entry:
            self.files[rel] = self._changes[rel] = entry

    def save(self, wanted=None, checked=""):
        """Die eigenen Änderungen in den jetzigen Stand der Datei eintragen: Ein anderes Gerät kann sie inzwischen ergänzt
        haben. wanted: nur diese Einträge behalten. checked: Zeitpunkt, wenn gerade alles geprüft wurde."""
        changes, checked = self._changes, max(checked, self.checked)
        self._load()
        before = len(self.files)
        self.files.update(changes)
        if wanted is not None:
            self.files = {rel: entry for rel, entry in self.files.items() if rel in wanted}
        newer = checked > self.checked
        self.checked = max(checked, self.checked)
        if changes or newer or len(self.files) != before:
            try:
                write_json(self._path, {"format": FORMAT, "checked": self.checked, "files": self.files})
                self._changes = {}
            except FileNotFoundError:                   # der Ordner entsteht erst beim Kopieren, dann noch einmal
                pass
            except OSError as err:                      # dann wird nächstes Mal mehr nachgesehen
                print("Dateiliste im Netzwerk nicht gespeichert:", err)

    def due(self):
        """Ist die gründliche Prüfung wieder dran?"""
        try:
            age = datetime.datetime.now() - datetime.datetime.fromisoformat(self.checked)
        except (ValueError, TypeError):
            return True
        return abs(age.days) >= LIST_DAYS


def compare_audio(records, base, net_audio, thorough=False, progress=None, cancelled=None):
    """(Kopieraufträge, FileList) nach der Dateiliste, thorough: nach allem, was wirklich auf der Freigabe liegt (so auch,
    wenn es noch keine Liste gibt). None, wenn abgebrochen. progress(i, n): gelesene Ordner."""
    files = FileList(net_audio)
    thorough = files.complete = thorough or not files.checked
    wanted = set()
    jobs = audio_plan(records, base, net_audio, files, thorough, progress, cancelled, wanted)
    if cancelled and cancelled():
        return None
    files.save(wanted, now_text() if thorough else "")
    return jobs, files


def audio_plan(records, base, net_audio, files=None, thorough=True, progress=None, cancelled=None, wanted=None):
    """Kopieraufträge für alle Tracks mit relativem Pfad (records: uid -> Track-Eintrag). files: FileList; sie wird dabei
    ergänzt. wanted: Menge, in die alle geprüften Pfade kommen."""
    jobs = []
    if not base or not net_audio:
        return jobs
    names, targets = {}, set()                          # names: Pfad -> cover.png neben einer Datei?
    for record in records.values():
        rel = (record.get("loc") or {}).get("rel")
        if not rel or rel in names:
            continue
        target = "/".join(map(share_name, rel.split("/")))
        if target in targets:                           # zwei Dateien, dort derselbe Name: keine überschreiben
            continue
        targets.add(target)
        names[rel] = False
        names.setdefault(rel.rpartition("/")[0] + "/cover.png" if "/" in rel else "cover.png", True)
    if wanted is not None:
        wanted.update(names)
    local, share, look = Listing(), Listing(), []
    for rel, cover in names.items():
        if cancelled and cancelled():
            return jobs
        here = os.path.join(base, *rel.split("/"))
        found = local.stat(here)
        if files is None or thorough or not files.agrees(rel, found, cover):
            look.append((rel, here, found))
    share.read_all((os.path.join(net_audio, *map(share_name, rel.split("/")[:-1])) for rel, _h, _f in look),
                   progress, cancelled)
    for rel, here, found in look:
        if cancelled and cancelled():
            return jobs
        there = share_path(net_audio, rel, share.exists)
        other = share.stat(there)
        if files is not None:
            files.put(rel, other)
        job = _audio_job(here, there, found, other, rel)
        if job is not None:
            jobs.append(job)
    return jobs


def _name_key(name):
    return unicodedata.normalize("NFC", name).casefold()


def _path_key(path):
    """Zum Vergleichen: Netzlaufwerke ändern gern die Schreibweise von Umlauten oder Groß- und Kleinbuchstaben."""
    return _name_key(os.path.abspath(path))


def find_orphans(records, net_audio, folder, suffixes):
    """[(Pfad, Größe)] der Audiodateien im Audio-Ordner im Netzwerk, die kein Track benutzt (records: der
    gemeinsame Stand). Verstecktes und Papierkörbe des NAS (@…, #…) zählen nicht. Wirft OSError, wenn der Ordner nicht lesbar ist."""
    used = set()
    for record in records.values():
        path = local_path(record.get("loc"), "", net_audio)
        if path:
            used.add(_path_key(path))
    if not used:                                        # leerer Stand: sicher nicht alles überflüssig
        return []
    own = {_path_key(os.path.join(folder, name)) for name in (REMOVED_FOLDER, BACKUP_FOLDER, covers.STORE_FOLDER)}

    def fail(error):
        raise error
    found = []
    for root, dirs, files in os.walk(net_audio, onerror=fail):
        dirs[:] = sorted(d for d in dirs if d[0] not in ".@#" and _path_key(os.path.join(root, d)) not in own)
        for name in sorted(files):
            path = os.path.join(root, name)
            if (name[0] != "." and os.path.splitext(name)[1].lstrip(".").lower() in suffixes
                    and _path_key(path) not in used):
                found.append((path, os.path.getsize(path)))
    return found


def move_orphans(paths, folder, net_audio, device, suffixes, progress=None):
    """Verschiebt die Dateien nach entfernt/<Zeit>/ im Austauschordner. Geprüft wird vorher noch einmal am jetzigen
    Stand: Was inzwischen ein Track benutzt, bleibt. Ordner ohne Musik gehen samt cover.png mit.
    Gibt (Anzahl, Zielordner, Fehler) zurück; LockError, wenn gerade ein anderes Gerät abgleicht."""
    acquire_lock(folder, device)
    try:
        state = read_json(os.path.join(folder, STATE_FILE)) or {}
        still = {path for path, _size in find_orphans(state.get("tracks") or {}, net_audio, folder, suffixes)}
        paths = [path for path in paths if path in still]
        removed = os.path.join(folder, REMOVED_FOLDER)
        target = os.path.join(removed, datetime.datetime.now().strftime("%Y%m%d-%H%M%S"))
        problems, count = [], 0
        if paths:
            os.makedirs(target, exist_ok=True)
            with open(os.path.join(removed, ".ndignore"), "a", encoding="utf-8"):
                pass                                    # Navidrome überspringt den Ordner

        def move(path):
            goal = os.path.join(target, os.path.relpath(path, net_audio))
            os.makedirs(os.path.dirname(goal), exist_ok=True)
            shutil.move(path, goal, copy_function=copy_file)
        for i, path in enumerate(paths):
            try:
                move(path)
                count += 1
            except OSError as err:
                problems.append(f"{path}: {err}")
            if progress:
                progress(i + 1, len(paths))
        for parent in sorted({os.path.dirname(p) for p in paths}, key=len, reverse=True):
            try:
                if os.listdir(parent) == ["cover.png"]:
                    move(os.path.join(parent, "cover.png"))
                while _inside(parent, net_audio) and _path_key(parent) != _path_key(net_audio) and not os.listdir(parent):
                    os.rmdir(parent)
                    parent = os.path.dirname(parent)
            except OSError:
                pass                                    # der leere Ordner stört nicht
        return count, target, problems
    finally:
        release_lock(folder, device)


def cover_plan(records, store, folder):
    """Kopieraufträge für die Bilder der eigenen Ablage `store`, die auf einer Seite fehlen (folder:
    Austauschordner). Eine Datei ändert sich nie, es zählt nur, ob es sie gibt."""
    names = {n for record in records.values()
             for n in (record.get("cover"), *(c.get("cover") for c in record.get("copies") or []))
             if n and covers.STORED_NAME.fullmatch(n)}
    if not names or not store:
        return []

    def listing(path):
        try:
            with os.scandir(path) as entries:
                return {e.name: e.stat().st_size for e in entries if e.name in names}
        except OSError:
            return {}
    shared = os.path.join(folder, covers.STORE_FOLDER)
    here, there = listing(store), listing(shared)
    jobs = []
    for name in sorted(names):
        if (name in here) != (name in there):
            a, b = os.path.join(store, name), os.path.join(shared, name)
            up = name in here
            jobs.append(AudioJob(a if up else b, b if up else a, up, here[name] if up else there[name], cover=True))
    return jobs


def _stat(path):
    try:
        return os.stat(path)
    except OSError:
        return None


def _audio_job(here, there, a, b, rel=""):
    """a, b: os.stat der beiden Dateien oder None."""
    if a and b and _same(a.st_size, a.st_mtime, b.st_size, b.st_mtime) or not a and not b:
        return None
    if a and (not b or a.st_mtime >= b.st_mtime):
        return AudioJob(here, there, True, a.st_size, rel=rel)
    return AudioJob(there, here, False, b.st_size, rel=rel)


_FULL = (errno.ENOSPC, getattr(errno, "EDQUOT", errno.ENOSPC))
Copied = namedtuple("Copied", "count problems full skipped")     # full: Ordner, in die nichts mehr passte
Shortage = namedtuple("Shortage", "folder need free")


def _existing(path):
    while not os.path.isdir(path) and os.path.dirname(path) != path:
        path = os.path.dirname(path)
    return path


def check_room(jobs):
    """Passen die Audiodateien ans Ziel? -> (gleiches Laufwerk: Ordner im Netzwerk oder "", [Shortage]). Das gleiche
    Laufwerk für Quelle und Ziel heißt meist, dass die Freigabe gerade nicht eingebunden ist."""
    drives, same = {}, ""
    for upload in (True, False):
        files = [j for j in jobs if not j.cover and j.upload == upload]
        if not files:
            continue
        try:
            source, target = (_existing(os.path.commonpath([os.path.dirname(p) for p in paths]))
                              for paths in ([j.source for j in files], [j.target for j in files]))
            drive = os.stat(target).st_dev
            if os.stat(source).st_dev == drive:
                same = target if upload else source
            entry = drives.setdefault(drive, [target, 0])
            entry[1] += sum(j.size for j in files)
        except (OSError, ValueError):
            continue
    short = []
    for folder, need in drives.values():
        try:
            usage = shutil.disk_usage(folder)
        except OSError:
            continue
        if usage.total and need > usage.free:               # manche Freigaben melden gar keine Größe
            short.append(Shortage(folder, need, usage.free))
    return same, short


def _still_right(job):
    """Die Aufträge können älter sein: Hat sich inzwischen auf einer Seite etwas getan, entscheidet der nächste Abgleich."""
    here, there = (job.source, job.target) if job.upload else (job.target, job.source)
    now = _audio_job(here, there, _stat(here), _stat(there))
    if not os.path.exists(job.source):                  # das Kopieren meldet den Fehler
        return True
    return now is not None and now.upload == job.upload


def copy_audio(jobs, progress=None, cancelled=None, files=None):
    """Führt die Kopieraufträge aus (erst in eine .teil-Datei, dann umbenennen). progress(i, n). Ist ein Laufwerk voll,
    entfallen die übrigen Dateien in dieser Richtung. files: FileList, die das Kopierte aufnimmt. Gibt Copied zurück."""
    problems, full, count, skipped = [], {}, 0, 0           # full: Richtung (upload) -> Ordner
    for i, job in enumerate(jobs):
        if cancelled and cancelled():
            break
        if job.upload in full:
            skipped += 1
            continue
        tmp = job.target + ".teil"
        if not _still_right(job):
            continue
        try:
            os.makedirs(os.path.dirname(job.target), exist_ok=True)
            kept_time = copy_file(job.source, tmp)
            replace_file(tmp, job.target)
            if not kept_time:               # Ziel nimmt keine Zeit an: Quelle angleichen, sonst
                st = os.stat(job.target)    # gälte die Kopie beim nächsten Mal als neuer
                os.utime(job.source, ns=(st.st_atime_ns, st.st_mtime_ns))
            count += 1
            if files is not None and job.rel:
                files.put(job.rel, os.stat(job.target if job.upload else job.source))
        except OSError as err:
            try:
                os.remove(tmp)                                  # Angefangenes belegte sonst weiter Platz
            except OSError:
                pass
            if err.errno in _FULL:
                full[job.upload] = os.path.dirname(job.target)
                skipped += 1
            else:
                problems.append(f"{job.source}: {err}")
        if progress:
            progress(i + 1, len(jobs))
    if files is not None:
        files.save()
    return Copied(count, problems, list(full.values()), skipped)


def backup_remote(folder, keep=10):
    """Kopie des gemeinsamen Stands in sicherungen/ (die letzten `keep` bleiben)."""
    source = os.path.join(folder, STATE_FILE)
    if not os.path.isfile(source):
        return ""
    target_folder = os.path.join(folder, BACKUP_FOLDER)
    os.makedirs(target_folder, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    target = os.path.join(target_folder, f"back2back-netz-{stamp}.json")
    copy_file(source, target)
    for old in sorted(os.listdir(target_folder))[:-keep]:
        try:
            os.remove(os.path.join(target_folder, old))
        except OSError:
            pass
    return target
