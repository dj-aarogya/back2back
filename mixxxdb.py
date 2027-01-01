"""Mixxx-Datenbank (mixxxdb.sqlite) lesen und schreiben, ab Mixxx 2.5 (Schema 39).

Was Mixxx speichert und wie es hier umgerechnet wird:
    library          ein Track je Zeile; location zeigt auf track_locations (Pfad der Datei)
    bpm, beats       Tempo und Beatgrid. beats ist ein Protobuf-Blob: „BeatGrid-2.0“ (BPM und
                     erster Beat) oder „BeatMap-1.0“ (alle Beats); Positionen in Frames
    key, key_id      Tonart als Text und als Nummer (1–12 Dur ab C, 13–24 Moll ab Cm)
    rating, color    Sterne 0–5, Farbe als RGB-Zahl
    cues             Hot Cues (Typ 1) und Loops (Typ 4) mit hotcue 0–35, Haupt-Cue (Typ 2);
                     position und length in Stereo-Samples (= Frames × 2)
    Playlists, PlaylistTracks, crates, crate_tracks
Back2Back kennt 8 Hot Cues (A–H) und beliebig viele Memory-Cues. Abgeglichen werden Hot Cues und
Loops auf A–H sowie der Haupt-Cue (= der früheste Memory-Cue); alle übrigen Cues von Mixxx (Intro,
Outro, Hot Cues ab 9 …) bleiben unangetastet.

Mixxx muss beim Schreiben geschlossen sein: Es hält geladene Tracks im Speicher und schriebe sie
beim Beenden zurück. Ohne GTK.
"""
import datetime
import glob
import os
import shutil
import sqlite3
import struct
import subprocess
import sys
from dataclasses import dataclass, field
from typing import Optional

import beatgrid
import keys
from models import COLOR_VALUES, Cue, HOT_CUE_COLORS, HOT_CUE_COUNT, MEMORY_CUE_COLOR

SCHEMA_MIN = 39                         # Mixxx 2.5
SCHEMA_KNOWN = 39
HOT_CUE, MAIN_CUE, LOOP = 1, 2, 4

# Farben der Palette „Rekordbox“ in Mixxx: so erscheinen unsere Farbmarkierungen dort passend
MIXXX_TRACK_COLORS = {"pink": 0xF870F8, "red": 0xF80000, "orange": 0xF8A030, "yellow": 0xF8E331,
                      "green": 0x1EE000, "aqua": 0x16C0F8, "blue": 0x0150F8, "purple": 0x9808F8}


# ---------- Wo liegt die Datenbank, läuft Mixxx? ----------
def candidates():
    """Übliche Orte der mixxxdb.sqlite auf diesem System (vorhandene zuerst)."""
    home = os.path.expanduser("~")
    if sys.platform.startswith("win"):
        local = os.environ.get("LOCALAPPDATA") or os.path.join(home, "AppData", "Local")
        paths = [os.path.join(local, "Mixxx", "mixxxdb.sqlite")]
    elif sys.platform == "darwin":
        paths = [os.path.join(home, "Library", "Containers", "org.mixxx.mixxx", "Data", "Library",
                              "Application Support", "Mixxx", "mixxxdb.sqlite"),
                 os.path.join(home, "Library", "Application Support", "Mixxx", "mixxxdb.sqlite")]
    else:
        paths = [os.path.join(home, ".mixxx", "mixxxdb.sqlite"),
                 os.path.join(home, ".var", "app", "org.mixxx.Mixxx", ".mixxx", "mixxxdb.sqlite"),
                 os.path.join(os.environ.get("HOST_XDG_DATA_HOME" if os.environ.get("FLATPAK_ID")
                                             else "XDG_DATA_HOME") or os.path.join(home, ".local", "share"),
                              "mixxx", "mixxxdb.sqlite")]
    return sorted(paths, key=lambda p: not os.path.isfile(p))


def find_db(configured=""):
    """Die eingestellte Datenbank, sonst die erste vorhandene an einem üblichen Ort, sonst ""."""
    if configured and os.path.isfile(configured):
        return configured
    for path in candidates():
        if os.path.isfile(path):
            return path
    return ""


def is_running():
    """Läuft Mixxx gerade? (Linux über /proc, Windows über tasklist, macOS über pgrep)."""
    try:
        if sys.platform.startswith("win"):
            out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq mixxx.exe", "/NH"],
                                 capture_output=True, text=True, timeout=10,
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
            return "mixxx.exe" in out.lower()
        if sys.platform == "darwin":
            return subprocess.run(["pgrep", "-xi", "mixxx"], capture_output=True, timeout=10).returncode == 0
        for comm in glob.glob("/proc/[0-9]*/comm"):
            try:
                with open(comm) as fh:
                    if fh.read().strip().lower() == "mixxx":
                        return True
            except OSError:
                pass
    except (OSError, subprocess.SubprocessError):
        pass
    return False


def norm_path(path):
    """Pfad zum Vergleichen: Schrägstriche vorwärts, unter Windows ohne Groß/klein."""
    text = mixxx_location(path) if path else ""
    return text.casefold() if sys.platform.startswith("win") else text


def mixxx_location(path):
    """So speichert Mixxx Pfade: absolut, mit Schrägstrichen vorwärts. Nur unter Windows trennt „\\“ Ordner;
    sonst ist es ein Zeichen wie jedes andere und bleibt (z. B. im Namen eines Artists)."""
    return os.path.normpath(os.path.abspath(path)).replace(os.sep, "/")


def backup(path, folder, keep=5):
    """Kopie der Datenbank in folder (die letzten `keep` bleiben); gibt den Pfad der Kopie zurück."""
    os.makedirs(folder, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    target = os.path.join(folder, f"mixxxdb-{stamp}.sqlite")
    src = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    dst = sqlite3.connect(target)
    with dst:
        src.backup(dst)                                  # konsistent, auch mitten in einer Änderung
    src.close()
    dst.close()
    for old in sorted(f for f in os.listdir(folder) if f.startswith("mixxxdb-"))[:-keep]:
        try:
            os.remove(os.path.join(folder, old))
        except OSError:
            pass
    return target


# ---------- Protobuf (nur das Nötige für die Beats) ----------
def _varint(n):
    if n < 0:
        n += 1 << 64
    out = bytearray()
    while True:
        byte = n & 0x7F
        n >>= 7
        if n:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return bytes(out)


def _read_varint(buf, i):
    shift = result = 0
    while True:
        byte = buf[i]
        i += 1
        result |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return result, i
        shift += 7


def _fields(buf):
    """(Feldnummer, Wert) eines Protobuf-Blobs; Wert: int, bytes (Länge) oder bytes (fest)."""
    i, out = 0, []
    while i < len(buf):
        key, i = _read_varint(buf, i)
        number, wire = key >> 3, key & 7
        if wire == 0:
            value, i = _read_varint(buf, i)
        elif wire == 1:
            value, i = buf[i:i + 8], i + 8
        elif wire == 2:
            length, i = _read_varint(buf, i)
            value, i = buf[i:i + length], i + length
        elif wire == 5:
            value, i = buf[i:i + 4], i + 4
        else:
            raise ValueError("unbekannter Protobuf-Typ")
        out.append((number, value))
    return out


def _int32(value):
    value &= 0xFFFFFFFFFFFFFFFF
    return value - (1 << 64) if value >= 1 << 63 else value


def _beat(frame):
    inner = b"\x08" + _varint(int(frame))
    return _varint(len(inner)) + inner


def encode_grid(bpm, first_frame):
    bpm_msg = b"\x09" + struct.pack("<d", float(bpm))
    return b"\x0a" + _varint(len(bpm_msg)) + bpm_msg + b"\x12" + _beat(first_frame)


def encode_map(frames):
    return b"".join(b"\x0a" + _beat(f) for f in frames)


def _beat_frame(buf):
    for number, value in _fields(buf):
        if number == 1 and isinstance(value, int):
            return _int32(value)
    return 0


def decode_beats(version, blob):
    """("grid", bpm, erster Frame) / ("map", [Frames]) / None."""
    if not blob or not version:
        return None
    blob = bytes(blob)
    try:
        if version.startswith("BeatGrid"):
            bpm, frame = None, 0
            for number, value in _fields(blob):
                if number == 1:
                    for n2, v2 in _fields(value):
                        if n2 == 1 and len(v2) == 8:
                            bpm = struct.unpack("<d", v2)[0]
                elif number == 2:
                    frame = _beat_frame(value)
            return ("grid", bpm, frame) if bpm else None
        if version.startswith("BeatMap"):
            frames = [_beat_frame(v) for n, v in _fields(blob) if n == 1]
            return ("map", frames) if len(frames) >= 2 else None
    except (ValueError, IndexError, struct.error):
        return None
    return None


# ---------- Umrechnen ----------
def grid_from_mixxx(beats, rate):
    """Unser Raster aus Mixxx-Beats (siehe decode_beats); Mixxx kennt keinen Takt: der erste Beat
    gilt als Taktanfang."""
    if not beats or not rate:
        return None
    if beats[0] == "grid":
        return beatgrid.make_constant(beats[1], beats[2] / rate, 0)
    return beatgrid.make_dynamic([f / rate for f in beats[1]], 0)


def grid_to_mixxx(grid, rate):
    """(beats_version, Blob, bpm) für unser Raster. Der erste Taktanfang wird der erste Beat, damit
    Mixxx die Takte gleich zählt."""
    if beatgrid.is_dynamic(grid):
        beats = grid["beats"][grid.get("downbeat", 0) % 4:] or grid["beats"]
        frames = [int(round(t * rate)) for t in beats]
        return "BeatMap-1.0", encode_map(frames), float(grid["bpm"])
    first = grid["offset"] + (grid.get("downbeat", 0) % 4) * beatgrid.period(grid)
    return "BeatGrid-2.0", encode_grid(grid["bpm"], int(round(first * rate))), float(grid["bpm"])


def key_from_mixxx(key_id, text):
    """(Tonhöhe, Moll?) oder None."""
    if key_id and 1 <= key_id <= 24:
        return ((key_id - 1) % 12, key_id > 12)
    return keys.parse(text)


def key_to_mixxx(parsed):
    """(Text, key_id) für Mixxx; Text in Notenschrift (Am, F#m, Eb)."""
    if parsed is None:
        return "", 0
    pitch, minor = parsed
    return keys.name(pitch, minor, "musical"), pitch + (13 if minor else 1)


def _hex(rgb):
    return "#%06x" % (rgb & 0xFFFFFF)


def _rgb(hex_color):
    return int(hex_color.lstrip("#"), 16)


def color_from_mixxx(rgb):
    """Farbmarkierung (Schlüssel) zur RGB-Zahl von Mixxx: die nächstliegende unserer Farben."""
    if rgb is None or rgb < 0:
        return ""
    r, g, b = (rgb >> 16) & 255, (rgb >> 8) & 255, rgb & 255
    best, best_d = "", None
    for key, values in ((k, (MIXXX_TRACK_COLORS[k], _rgb(v))) for k, v in COLOR_VALUES.items() if k):
        for value in values:
            d = (r - (value >> 16 & 255)) ** 2 + (g - (value >> 8 & 255)) ** 2 + (b - (value & 255)) ** 2
            if best_d is None or d < best_d:
                best, best_d = key, d
    return best


def color_to_mixxx(key):
    return MIXXX_TRACK_COLORS.get(key)


def cue_color(cue):
    """Tatsächliche Farbe eines unserer Cues (leer = Standardfarbe des Slots)."""
    if cue.color:
        return cue.color.lower()
    return HOT_CUE_COLORS[cue.slot % len(HOT_CUE_COLORS)] if cue.slot >= 0 else MEMORY_CUE_COLOR


# ---------- Lesen ----------
@dataclass
class MixxxTrack:
    id: int
    location: str
    title: str = ""
    artist: str = ""
    album: str = ""
    bpm: float = 0.0
    key: Optional[tuple] = None          # (Tonhöhe, Moll?)
    rating: int = 0
    color: str = ""                      # Schlüssel unserer Farbmarkierung
    rate: int = 0                        # Samplerate (0 = unbekannt, Mixxx hat die Datei nie gelesen)
    grid: Optional[dict] = None          # unser Raster-Format
    cues: list = field(default_factory=list)   # unsere Cue-Objekte (nur A–H und Haupt-Cue)
    deleted: bool = False


@dataclass
class MixxxPlaylist:
    id: int
    name: str
    track_ids: list
    locked: bool = False
    crate: bool = False


@dataclass
class MixxxData:
    path: str
    version: int
    tracks: dict                         # id -> MixxxTrack
    playlists: list                      # MixxxPlaylist (ohne Auto-DJ und Verlauf), dann Crates


def _connect(path, readonly=False):
    if readonly:
        return sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5)
    return sqlite3.connect(path, timeout=5)


def schema_version(db):
    row = db.execute("SELECT value FROM settings WHERE name='mixxx.schema.version'").fetchone()
    return int(row[0]) if row and str(row[0]).isdigit() else 0


def read(path):
    """Liest die Datenbank. Wirft ValueError bei zu alter oder fremder Datenbank."""
    db = _connect(path, readonly=True)
    try:
        try:
            version = schema_version(db)
        except sqlite3.DatabaseError as err:
            raise ValueError(f"Keine Mixxx-Datenbank: {err}") from err
        if version < SCHEMA_MIN:
            raise ValueError(f"Die Mixxx-Datenbank hat Schema {version}; nötig ist Mixxx 2.5 "
                             f"(Schema {SCHEMA_MIN}) oder neuer.")
        tracks = {}
        for (tid, location, title, artist, album, bpm, key, key_id, rating, color, rate, beats,
             beats_version, deleted, missing) in db.execute(
                "SELECT l.id, tl.location, l.title, l.artist, l.album, l.bpm, l.key, l.key_id, "
                "l.rating, l.color, l.samplerate, l.beats, l.beats_version, l.mixxx_deleted, "
                "tl.fs_deleted "
                "FROM library l JOIN track_locations tl ON l.location = tl.id"):
            rate = int(rate or 0)
            if not rate and beats_version and location and os.path.isfile(location):
                rate = audio_info(location)["rate"]       # Mixxx hat die Datei noch nicht gelesen
            tracks[tid] = MixxxTrack(
                tid, location or "", title or "", artist or "", album or "",
                bpm=float(bpm) if bpm and bpm > 0 else 0.0,
                key=key_from_mixxx(key_id, key), rating=int(rating or 0),
                color=color_from_mixxx(color), rate=rate,
                grid=grid_from_mixxx(decode_beats(beats_version, beats), rate),
                deleted=bool(deleted) or bool(missing))   # „Fehlende Tracks“ zeigt Mixxx nicht an
        for track_id, kind, position, length, hotcue, label, color in db.execute(
                "SELECT track_id, type, position, length, hotcue, label, color FROM cues "
                "ORDER BY track_id, hotcue, position"):
            track = tracks.get(track_id)
            if track is None or not track.rate or position is None or position < 0:
                continue
            start = position / 2.0 / track.rate
            hex_color = _hex(color) if color is not None and 0 <= color <= 0xFFFFFF else ""
            if kind == HOT_CUE and 0 <= hotcue < HOT_CUE_COUNT:
                track.cues.append(Cue("cue", hotcue, round(start, 4), None, label or "", hex_color))
            elif kind == LOOP and 0 <= hotcue < HOT_CUE_COUNT and length and length > 0:
                end = (position + length) / 2.0 / track.rate
                track.cues.append(Cue("loop", hotcue, round(start, 4), round(end, 4), label or "", hex_color))
            elif kind == MAIN_CUE:
                track.cues.append(Cue("cue", -1, round(start, 4), None, "", ""))
        playlists = []
        for pid, name, locked in db.execute(
                "SELECT id, name, locked FROM Playlists WHERE hidden = 0 ORDER BY position, id"):
            ids = [r[0] for r in db.execute(
                "SELECT track_id FROM PlaylistTracks WHERE playlist_id = ? ORDER BY position", (pid,))]
            playlists.append(MixxxPlaylist(pid, name or "", ids, bool(locked)))
        for cid, name, locked in db.execute("SELECT id, name, locked FROM crates ORDER BY name"):
            ids = [r[0] for r in db.execute(
                "SELECT track_id FROM crate_tracks WHERE crate_id = ? ORDER BY track_id", (cid,))]
            playlists.append(MixxxPlaylist(cid, name or "", ids, bool(locked), crate=True))
        return MixxxData(path, version, tracks, playlists)
    finally:
        db.close()


# ---------- Schreiben ----------
class Writer:
    """Änderungen in einer Transaktion: with Writer(path) as w: w.set_bpm_grid(...) …"""

    def __init__(self, path):
        self.db = _connect(path)
        self.now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")

    def __enter__(self):
        self.db.execute("BEGIN IMMEDIATE")
        return self

    def __exit__(self, exc_type, _exc, _tb):
        if exc_type is None:
            self.db.commit()
        else:
            self.db.rollback()
        self.db.close()
        return False

    # Track-Felder
    def set_tempo(self, track_id, bpm, grid, rate):
        if grid and rate:
            version, blob, bpm = grid_to_mixxx(grid, rate)
            self.db.execute("UPDATE library SET bpm=?, beats=?, beats_version=?, beats_sub_version='' "
                            "WHERE id=?", (bpm, blob, version, track_id))
        else:
            self.db.execute("UPDATE library SET bpm=?, beats=NULL, beats_version=NULL, "
                            "beats_sub_version=NULL WHERE id=?", (float(bpm or 0), track_id))

    def set_key(self, track_id, parsed):
        text, key_id = key_to_mixxx(parsed)
        self.db.execute("UPDATE library SET key=?, key_id=?, keys=NULL, keys_version=NULL, "
                        "keys_sub_version=NULL WHERE id=?", (text, key_id, track_id))

    def set_rating(self, track_id, rating):
        self.db.execute("UPDATE library SET rating=? WHERE id=?", (int(rating or 0), track_id))

    def set_color(self, track_id, key):
        self.db.execute("UPDATE library SET color=? WHERE id=?", (color_to_mixxx(key), track_id))

    def set_cues(self, track_id, cues, rate):
        """Ersetzt Hot Cues/Loops A–H und den Haupt-Cue durch unsere (cues: nur diese)."""
        if not rate:
            return
        self.db.execute(f"DELETE FROM cues WHERE track_id=? AND (type={MAIN_CUE} OR "
                        f"(type IN ({HOT_CUE}, {LOOP}) AND hotcue BETWEEN 0 AND {HOT_CUE_COUNT - 1}))",
                        (track_id,))
        main = None
        for cue in cues:
            position = round(cue.start * rate) * 2
            if cue.slot < 0:
                main = position
                self.db.execute("INSERT INTO cues (track_id, type, position, length, hotcue, label, color) "
                                "VALUES (?, ?, ?, 0, -1, '', 0)", (track_id, MAIN_CUE, position))
                continue
            kind, length = HOT_CUE, 0
            if cue.kind == "loop" and cue.end and cue.end > cue.start:
                kind, length = LOOP, round((cue.end - cue.start) * rate) * 2
            self.db.execute("INSERT INTO cues (track_id, type, position, length, hotcue, label, color) "
                            "VALUES (?, ?, ?, ?, ?, ?, ?)",
                            (track_id, kind, position, length, cue.slot, cue.name or "",
                             _rgb(cue_color(cue))))
        self.db.execute("UPDATE library SET cuepoint=? WHERE id=?", (main or 0, track_id))

    # neue Tracks
    def add_track(self, path, meta, info):
        """Legt einen Track an. meta: dict mit title, artist, album, album_artist, genre, year,
        tracknumber, comment; info: dict mit duration, bitrate, rate, channels (rate 0 = unbekannt:
        Mixxx liest die Datei dann selbst). Gibt die neue id zurück."""
        location = mixxx_location(path)
        find = "SELECT id FROM track_locations WHERE location=?"
        row = self.db.execute(find, (location,)).fetchone()
        if not row and "\\" in location:
            # Früher stand hier „/“ statt „\\“: den Eintrag berichtigen, seine Playlists behält er
            wrong = location.replace("\\", "/")
            row = None if os.path.exists(wrong) else self.db.execute(find, (wrong,)).fetchone()
            if row:
                self.db.execute("UPDATE track_locations SET location=?, filename=?, directory=? WHERE id=?",
                                (location, os.path.basename(location), os.path.dirname(location), row[0]))
        if row:
            loc_id = row[0]
            self.db.execute("UPDATE track_locations SET fs_deleted=0 WHERE id=?", (loc_id,))
        else:
            size = os.path.getsize(path) if os.path.exists(path) else 0
            loc_id = self.db.execute(
                "INSERT INTO track_locations (location, filename, directory, filesize, fs_deleted, "
                "needs_verification) VALUES (?, ?, ?, ?, 0, 0)",
                (location, os.path.basename(location), os.path.dirname(location), size)).lastrowid
        old = self.db.execute("SELECT id FROM library WHERE location=?", (loc_id,)).fetchone()
        if old:                                           # in Mixxx gelöscht: wiederherstellen
            self.db.execute("UPDATE library SET mixxx_deleted=0 WHERE id=?", (old[0],))
            return old[0]
        parsed = bool(info.get("rate"))
        try:
            synced = int(os.path.getmtime(path) * 1000) if parsed else None
        except OSError:
            synced = None
        ext = os.path.splitext(path)[1].lstrip(".").lower()
        return self.db.execute(
            "INSERT INTO library (artist, title, album, album_artist, year, genre, tracknumber, "
            "location, comment, duration, bitrate, samplerate, channels, filetype, datetime_added, "
            "mixxx_deleted, played, timesplayed, rating, bpm, header_parsed, source_synchronized_ms, "
            "bpm_lock, cuepoint) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 0, 0, 0, 0, ?, ?, 0, 0)",
            (meta.get("artist", ""), meta.get("title", ""), meta.get("album", ""),
             meta.get("album_artist", ""), meta.get("year", ""), meta.get("genre", ""),
             meta.get("tracknumber", ""), loc_id, meta.get("comment", ""),
             float(info.get("duration") or 0), int(info.get("bitrate") or 0), int(info.get("rate") or 0),
             int(info.get("channels") or 2), ext, self.now, 1 if parsed else 0, synced)).lastrowid

    # Playlists
    def add_playlist(self, name):
        position = (self.db.execute("SELECT MAX(position) FROM Playlists").fetchone()[0] or 0) + 1
        return self.db.execute(
            "INSERT INTO Playlists (name, position, hidden, date_created, date_modified, locked) "
            "VALUES (?, ?, 0, ?, ?, 0)", (name, position, self.now, self.now)).lastrowid

    def set_playlist(self, playlist_id, name, track_ids):
        self.db.execute("UPDATE Playlists SET name=?, date_modified=? WHERE id=?",
                        (name, self.now, playlist_id))
        self.db.execute("DELETE FROM PlaylistTracks WHERE playlist_id=?", (playlist_id,))
        self.db.executemany(
            "INSERT INTO PlaylistTracks (playlist_id, track_id, position, pl_datetime_added) "
            "VALUES (?, ?, ?, ?)",
            [(playlist_id, tid, i + 1, self.now) for i, tid in enumerate(track_ids)])

    def delete_playlist(self, playlist_id):
        self.db.execute("DELETE FROM PlaylistTracks WHERE playlist_id=?", (playlist_id,))
        self.db.execute("DELETE FROM Playlists WHERE id=?", (playlist_id,))


def audio_info(path):
    """dict duration, bitrate (kbit/s), rate, channels der Datei (über mutagen; sonst rate 0)."""
    try:
        import mutagen
        audio = mutagen.File(path)
        info = audio.info
        return {"duration": float(getattr(info, "length", 0) or 0),
                "bitrate": int((getattr(info, "bitrate", 0) or 0) / 1000),
                "rate": int(getattr(info, "sample_rate", 0) or 0),
                "channels": int(getattr(info, "channels", 2) or 2)}
    except Exception:                                    # fehlendes mutagen, defekte Datei …
        return {"duration": 0, "bitrate": 0, "rate": 0, "channels": 2}
