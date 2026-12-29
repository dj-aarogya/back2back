"""Abgleich mit Traktor in beide Richtungen über die collection.nml (ohne GTK).

Nutzt Plan und Ausführung des Mixxx-Abgleichs (mixxxsync, 3-Wege-Vergleich mit dem Stand nach
dem letzten Abgleich in traktor-abgleich.json); hier stehen nur die Traktor-Seite und das Backend:
    read()        collection.nml -> MixxxData (Tracks und Playlists im Format des Mixxx-Abgleichs)
    make_backend  Felder, Vergleichswerte, Übernehmen und Schreiben für mixxxsync
    NmlWriter     ändert die collection.nml (nur Einträge, die der Abgleich anfasst; der Rest der
                  Datei bleibt, wie Traktor ihn geschrieben hat)

Abgeglichen werden BPM/Beatgrid, Tonart, Bewertung, Farbe sowie Hot Cues, Memory-Cues und Loops.
Traktor kennt nur ein festes Tempo je Track: ein dynamisches Raster geht als festes Raster mit dem
mittleren Tempo hinüber. Unsere Playlists stehen in Traktor im Ordner „Back2Back“ (mit Unterordnern);
die übrigen Traktor-Playlists kommen schreibgeschützt nach „Abgleich → Traktor“.

Traktor muss geschlossen sein: Es schreibt die collection.nml beim Beenden neu.
"""
import datetime
import glob
import os
import re
import shutil
import subprocess
import sys
import unicodedata
import uuid
import xml.etree.ElementTree as ET

import beatgrid
import externalsync as ex
import keys
import mixxxdb
import mixxxsync as ms
import smooth
from mixxxdb import MixxxData, MixxxPlaylist, MixxxTrack
from models import Cue, HOT_CUE_COUNT

FIELDS = [("tempo", "BPM und Beatgrid"), ("key", "Tonart"), ("rating", "Bewertung"),
          ("color", "Farbe"), ("cues", "Hot Cues, Memory-Cues und Loops")]
FIELD_LABELS = dict(FIELDS)
IMPORT_FOLDER = ex.IMPORT_FOLDERS["traktor"]            # „Abgleich → Traktor“
EXPORT_FOLDER = ex.TRAKTOR_EXPORT_FOLDER                # Ordner unserer Playlists in Traktor
MEMORY_LIMIT = 64                                       # Memory-Cues je Track (Traktor: beliebig viele)
COLOR_NUMBERS = {name: number for number, name in ex.TRAKTOR_COLORS.items()}
COLOR_FALLBACK = {"aqua": "blue"}                       # unsere Farben, die Traktor nicht hat
HEADER = '<?xml version="1.0" encoding="UTF-8" standalone="no" ?>\n'
DEFAULT_ROOT_VOLUME = "Macintosh HD"
# Reihenfolge der Kinder eines ENTRY, wie Traktor sie schreibt (neue Elemente kommen an ihren Platz)
ENTRY_ORDER = ("LOCATION", "ALBUM", "MODIFICATION_INFO", "INFO", "TEMPO", "LOUDNESS", "MUSICAL_KEY",
               "LOOPINFO", "CUE_V2", "STEMS")


# ---------- Finden, Sichern, läuft Traktor? ----------
def find_nml(saved=""):
    """Gemerkte collection.nml, sonst die neueste unter Dokumente/Native Instruments/Traktor *."""
    if saved and os.path.isfile(saved):
        return saved
    pattern = os.path.join(os.path.expanduser("~"), "Documents", "Native Instruments", "Traktor*",
                           "collection.nml")
    found = sorted(glob.glob(pattern), key=os.path.getmtime)
    return found[-1] if found else None


def is_running():
    """Läuft Traktor gerade? (macOS über pgrep, Windows über tasklist; unter Linux gibt es Traktor nicht)."""
    try:
        if sys.platform.startswith("win"):
            out = subprocess.run(["tasklist", "/NH"], capture_output=True, text=True, timeout=10,
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
            return any(line.lower().startswith("traktor") for line in out.splitlines())
        if sys.platform == "darwin":
            return subprocess.run(["pgrep", "-if", r"/Traktor[^/]*\.app/Contents/MacOS/"],
                                  capture_output=True, timeout=10).returncode == 0
    except (OSError, subprocess.SubprocessError):
        pass
    return False


def backup(path, folder):
    """Kopie der collection.nml in folder (mit Zeitstempel); gibt den Pfad der Kopie zurück."""
    os.makedirs(folder, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    target = os.path.join(folder, f"collection-{stamp}.nml")
    shutil.copy2(path, target)
    return target


def norm_path(path):
    """Pfad zum Vergleichen: wie beim Mixxx-Abgleich, dazu Unicode in NFC (der Mac schreibt
    Umlaute in Dateinamen oft zerlegt)."""
    return unicodedata.normalize("NFC", mixxxdb.norm_path(path))


# ---------- Lesen ----------
def _entries(root):
    """(COLLECTION, [ENTRY mit Datei]); die Position in der Liste ist die Track-Kennung."""
    collection = root.find("COLLECTION")
    entries = [e for e in (collection if collection is not None else [])
               if e.tag == "ENTRY" and e.find("LOCATION") is not None and e.find("LOCATION").get("FILE")]
    return collection, entries


def _location_key(entry):
    loc = entry.find("LOCATION")
    return ex.traktor_key(loc.get("VOLUME", ""), loc.get("DIR", ""), loc.get("FILE", ""))


def _root_node(root, create=False):
    playlists = root.find("PLAYLISTS")
    if playlists is None:
        if not create:
            return None
        playlists = _sub(root, "PLAYLISTS")
    node = playlists.find("NODE")
    if node is None and create:
        node = _sub(playlists, "NODE", TYPE="FOLDER", NAME="$ROOT")
    return node


def read(path):
    """collection.nml -> MixxxData (version = NML-Version, mtime = Änderungszeit beim Lesen)."""
    root = smooth.parse_xml(path).getroot()
    _collection, entries = _entries(root)
    root_volume = ex.traktor_root_volume(e.find("LOCATION") for e in entries)
    tracks, by_key = {}, {}
    for i, entry in enumerate(entries):
        loc = entry.find("LOCATION")
        info = entry.find("INFO")
        info = info if info is not None else ET.Element("INFO")
        album = entry.find("ALBUM")
        tempo = entry.find("TEMPO")
        bpm = ex._float(tempo.get("BPM")) if tempo is not None else 0.0
        grid, cues, _skipped = ex.traktor_cues(entry.findall("CUE_V2"), bpm, memory_count=MEMORY_LIMIT)
        ranking = int(ex._float(info.get("RANKING")))
        tracks[i] = MixxxTrack(
            id=i, location=ex.path_from_traktor(loc.get("VOLUME", ""), loc.get("DIR", ""), loc.get("FILE", ""),
                                                root_volume),
            title=entry.get("TITLE", "") or "", artist=entry.get("ARTIST", "") or "",
            album=(album.get("TITLE", "") if album is not None else "") or "",
            bpm=round(bpm, 3), key=keys.parse(ex._traktor_musical_key(entry)),
            rating=ex.stars_from_rekordbox(ranking) if ranking else 0,
            color=ex.TRAKTOR_COLORS.get(int(ex._float(info.get("COLOR"))), ""),
            rate=1,                                         # Positionen in Millisekunden: immer bekannt
            grid=grid, cues=[Cue.from_dict(c) for c in cues])
        by_key[unicodedata.normalize("NFC", _location_key(entry)).casefold()] = i
    playlists = []
    top = _root_node(root)
    if top is not None:
        _read_nodes(top, (), playlists, by_key)
    data = MixxxData(path, int(ex._float(root.get("VERSION"))), tracks, playlists)
    data.mtime = os.path.getmtime(path)
    return data


def _read_nodes(node, path, out, by_key):
    sub = node.find("SUBNODES")
    for child in (sub.findall("NODE") if sub is not None else []):
        name = child.get("NAME", "")
        if child.get("TYPE") == "FOLDER":
            _read_nodes(child, path + (name,), out, by_key)
            continue
        playlist = child.find("PLAYLIST")
        if child.get("TYPE") != "PLAYLIST" or playlist is None or (not path and name in ex.TRAKTOR_SPECIAL):
            continue
        ids = []
        for key in playlist.iter("PRIMARYKEY"):
            tid = by_key.get(unicodedata.normalize("NFC", key.get("KEY", "")).casefold())
            if tid is not None:
                ids.append(tid)
        full = path + (name,)
        out.append(MixxxPlaylist(id=playlist.get("UUID") or "/".join(full),
                                 name=ms.NAME_SEPARATOR.join(full), track_ids=ids))


# ---------- Vergleichswerte ----------
def constant_grid(grid):
    """Raster, wie Traktor es halten kann: ein dynamisches wird zum festen mit dem mittleren Tempo."""
    if not grid or not beatgrid.is_dynamic(grid):
        return grid or None
    beats = grid["beats"]
    if len(beats) < 2 or beats[-1] <= beats[0]:
        return None
    bpm = 60.0 * (len(beats) - 1) / (beats[-1] - beats[0])
    first = beats[grid.get("downbeat", 0) % 4] if len(beats) > 4 else beats[0]
    return beatgrid.make_constant(bpm, first, 0)


def traktor_color(color):
    """Unsere Farbe so, wie Traktor sie halten kann ("" = keine)."""
    return color if color in COLOR_NUMBERS else COLOR_FALLBACK.get(color, "")


def cues_value(cues):
    """Hot Cues/Loops A–H und Memory-Cues/-Loops als vergleichbare Liste (Farben kennt Traktor nicht)."""
    out, memory = [], 0
    for cue in sorted(cues, key=lambda c: (c.slot < 0, c.slot, c.start)):
        if cue.slot >= HOT_CUE_COUNT:
            continue
        if cue.slot < 0:
            memory += 1
            if memory > MEMORY_LIMIT:
                continue
        loop = cue.kind == "loop" and cue.end is not None and cue.end > cue.start
        out.append({"s": cue.slot if cue.slot >= 0 else -1, "k": "loop" if loop else "cue",
                    "t": round(cue.start, 4), "e": round(cue.end, 4) if loop else None,
                    "n": cue.name or ""})
    return out


def _cues_eq(a, b):
    a, b = a or [], b or []
    if len(a) != len(b):
        return False
    for x, y in zip(a, b):
        if (x["s"], x["k"], x["n"]) != (y["s"], y["k"], y["n"]) or abs(x["t"] - y["t"]) >= ms.TOLERANCE:
            return False
        if (x["e"] is None) != (y["e"] is None) or (x["e"] is not None and abs(x["e"] - y["e"]) >= ms.TOLERANCE):
            return False
    return True


def ours_values(track):
    return {"tempo": ms.tempo_value(track.bpm, constant_grid(track.grid)),
            "key": ms.key_value(keys.parse(track.musical_key)), "rating": int(track.rating or 0),
            "color": traktor_color(track.color or ""), "cues": cues_value(track.cues)}


def theirs_values(mt):
    return {"tempo": ms.tempo_value(mt.bpm, mt.grid), "key": ms.key_value(mt.key), "rating": mt.rating,
            "color": mt.color, "cues": cues_value(mt.cues)}


# ---------- Übernehmen / Schreiben ----------
def pull_field(track, name, mt):
    """Übernimmt ein Feld von Traktor in unseren Track."""
    if name != "cues":
        ms.pull_field(track, name, mt)
        return
    colors = {c.slot: c.color for c in track.cues if c.slot >= 0}     # Farben kennt Traktor nicht
    track.cues = sorted((Cue(c.kind, c.slot, c.start, c.end, c.name, colors.get(c.slot, "") if c.slot >= 0 else "")
                         for c in mt.cues), key=lambda c: (c.slot < 0, c.slot, c.start))


def push_field(writer, track, name, track_id, _rate=None):
    if name == "tempo":
        writer.set_tempo(track_id, track.bpm, track.grid)
    elif name == "key":
        writer.set_key(track_id, keys.parse(track.musical_key))
    elif name == "rating":
        writer.set_rating(track_id, track.rating)
    elif name == "color":
        writer.set_color(track_id, track.color)
    elif name == "cues":
        writer.set_cues(track_id, track.cues)


def make_backend(data):
    """Backend für mixxxsync. Der Writer prüft, dass die Datei seit read() unverändert ist."""
    return ms.Backend(name="Traktor", fields=FIELDS, ours=ours_values, theirs=theirs_values,
                      equal={"tempo": ms.EQUAL["tempo"], "cues": _cues_eq}, norm_path=norm_path,
                      pull=pull_field, push=push_field,
                      writer=lambda path: NmlWriter(path, getattr(data, "mtime", None)),
                      add_playlist=lambda writer, path: writer.add_playlist(path), needs_rate=False)


def _sub(parent, tag, index=None, **attrs):
    """Neues Kind-Element (Zeilenumbruch danach, wie Traktor schreibt)."""
    el = ET.Element(tag, {k: str(v) for k, v in attrs.items()})
    el.tail = "\n"
    if index is None:
        parent.append(el)
    else:
        parent.insert(index, el)
    return el


def _ms(seconds):
    return f"{seconds * 1000.0:.6f}"


def _key_format(old):
    """Schreibweise des vorhandenen INFO KEY (Traktor schreibt sie je nach Einstellung)."""
    if re.match(r"^\d{1,2}[mdMD]$", old or ""):
        return "openkey"
    if re.match(r"^\d{1,2}[ABab]$", old or ""):
        return "camelot"
    return "musical" if old else "openkey"


def location_of(path, root_volume=DEFAULT_ROOT_VOLUME):
    """Dateipfad -> (VOLUME, DIR, FILE) wie in der collection.nml (Gegenstück zu path_from_traktor)."""
    text = path or ""
    if os.sep == "\\" or re.match(r"^[A-Za-z]:\\", text):    # sonst ist „\\“ ein Zeichen im Namen
        text = text.replace("\\", "/")
    drive = re.match(r"^([A-Za-z]:)/(.*)$", text)
    if drive:
        volume, rest = drive.group(1).upper(), drive.group(2)
    elif text.startswith("/Volumes/") and text.count("/") >= 3:
        _empty, _volumes, volume, rest = text.split("/", 3)
    else:
        volume, rest = root_volume, text.lstrip("/")
    folders, _sep, name = rest.rpartition("/")
    parts = [p for p in folders.split("/") if p]
    return volume, "/:" + "".join(p + "/:" for p in parts), name


class NmlWriter:
    """Änderungen an der collection.nml: with NmlWriter(path) as w: w.set_rating(…) … Gespeichert
    wird beim Verlassen des with-Blocks (ohne Fehler), über eine temporäre Datei."""

    def __init__(self, path, expect_mtime=None):
        if expect_mtime is not None and abs(os.path.getmtime(path) - expect_mtime) > 0.001:
            raise OSError("Die collection.nml wurde seit dem Lesen geändert (lief Traktor?). "
                          "Bitte den Abgleich neu starten.")
        self.path = path
        self.tree = smooth.parse_xml(path)
        self.root = self.tree.getroot()
        self.collection, self.entries = _entries(self.root)
        self.now = datetime.datetime.now()
        self.volume_ids = {}
        for entry in self.entries:
            loc = entry.find("LOCATION")
            self.volume_ids.setdefault(loc.get("VOLUME", ""), loc.get("VOLUMEID") or loc.get("VOLUME", ""))
        self.root_volume = ex.traktor_root_volume(e.find("LOCATION") for e in self.entries) \
            or DEFAULT_ROOT_VOLUME

    def __enter__(self):
        return self

    def __exit__(self, exc_type, _exc, _tb):
        if exc_type is None:
            self.save()
        return False

    def save(self):
        if self.collection is not None:
            self.collection.set("ENTRIES", str(sum(1 for e in self.collection if e.tag == "ENTRY")))
        for sub in self.root.iter("SUBNODES"):
            sub.set("COUNT", str(len(sub.findall("NODE"))))
        text = HEADER + ET.tostring(self.root, encoding="unicode", short_empty_elements=False)
        text = text.replace("&gt;", ">")              # schreibt Traktor so (z. B. in Smartlist-Abfragen)
        if not text.endswith("\n"):
            text += "\n"
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        os.replace(tmp, self.path)

    # ---- Hilfen ----
    def _touch(self, entry):
        entry.set("MODIFIED_DATE", f"{self.now.year}/{self.now.month}/{self.now.day}")
        entry.set("MODIFIED_TIME", str(self.now.hour * 3600 + self.now.minute * 60 + self.now.second))

    @staticmethod
    def _child(entry, tag):
        """Kind-Element tag des Eintrags; fehlt es, wird es an seiner Stelle (ENTRY_ORDER) angelegt."""
        el = entry.find(tag)
        if el is not None:
            return el
        rank = ENTRY_ORDER.index(tag) if tag in ENTRY_ORDER else len(ENTRY_ORDER)
        index = len(entry)
        for i, child in enumerate(entry):
            if (ENTRY_ORDER.index(child.tag) if child.tag in ENTRY_ORDER else len(ENTRY_ORDER)) > rank:
                index = i
                break
        return _sub(entry, tag, index)

    def _cue_index(self, entry):
        """Platz für einen neuen CUE_V2: hinter dem letzten vorhandenen (oder an seiner Stelle)."""
        cues = [i for i, child in enumerate(entry) if child.tag == "CUE_V2"]
        if cues:
            return cues[-1] + 1
        rank = ENTRY_ORDER.index("CUE_V2")
        for i, child in enumerate(entry):
            if (ENTRY_ORDER.index(child.tag) if child.tag in ENTRY_ORDER else len(ENTRY_ORDER)) > rank:
                return i
        return len(entry)

    # ---- Track-Felder ----
    def set_tempo(self, track_id, bpm, grid):
        entry = self.entries[track_id]
        grid = constant_grid(grid)
        if grid:
            bpm = grid["bpm"]
        markers = [c for c in entry.findall("CUE_V2") if c.get("TYPE") == "4"]
        if grid:
            first = grid["offset"] + (grid.get("downbeat", 0) % 4) * beatgrid.period(grid)
            if first < 0:
                first += 4 * beatgrid.period(grid)
            if markers:
                markers[0].set("START", _ms(first))
                for extra in markers[1:]:                  # Traktor: mehrere Marker = Tempowechsel
                    entry.remove(extra)
            else:
                _sub(entry, "CUE_V2", self._cue_index(entry), NAME="AutoGrid", DISPL_ORDER="0", TYPE="4",
                     START=_ms(first), LEN="0.000000", REPEATS="-1", HOTCUE="-1")
        else:
            for marker in markers:
                entry.remove(marker)
        tempo = entry.find("TEMPO")
        if bpm and bpm > 0:
            tempo = self._child(entry, "TEMPO")
            tempo.set("BPM", f"{float(bpm):.6f}")
            tempo.set("BPM_QUALITY", tempo.get("BPM_QUALITY") or "100.000000")
        elif tempo is not None:
            entry.remove(tempo)
        self._touch(entry)

    def set_key(self, track_id, parsed):
        entry = self.entries[track_id]
        info = self._child(entry, "INFO")
        if parsed:
            pitch, minor = parsed
            self._child(entry, "MUSICAL_KEY").set("VALUE", str(pitch % 12 + (12 if minor else 0)))
            info.set("KEY", keys.name(pitch, minor, _key_format(info.get("KEY"))))
        else:
            key = entry.find("MUSICAL_KEY")
            if key is not None:
                entry.remove(key)
            info.attrib.pop("KEY", None)
        self._touch(entry)

    def set_rating(self, track_id, stars):
        info = self._child(self.entries[track_id], "INFO")
        stars = max(0, min(5, int(stars or 0)))
        if stars:
            info.set("RANKING", str(stars * 51))
        else:
            info.attrib.pop("RANKING", None)
        self._touch(self.entries[track_id])

    def set_color(self, track_id, color):
        info = self._child(self.entries[track_id], "INFO")
        number = COLOR_NUMBERS.get(traktor_color(color or ""))
        if number:
            info.set("COLOR", str(number))
        else:
            info.attrib.pop("COLOR", None)
        self._touch(self.entries[track_id])

    def set_cues(self, track_id, cues):
        """Ersetzt Cues und Loops (Typ 0 und 5); Grid-, Fade- und Load-Marker bleiben. Belegt einer
        von ihnen einen Hot-Cue-Platz, den unser Cue braucht, gibt er ihn frei."""
        entry = self.entries[track_id]
        for old in entry.findall("CUE_V2"):
            if old.get("TYPE") in ("0", "5"):
                entry.remove(old)
        values = cues_value(cues)
        used = {str(v["s"]) for v in values if v["s"] >= 0}
        for old in entry.findall("CUE_V2"):
            if old.get("HOTCUE") in used:
                old.set("HOTCUE", "-1")
        for v in values:
            loop = v["k"] == "loop"
            _sub(entry, "CUE_V2", self._cue_index(entry), NAME=v["n"] or "n.n.", DISPL_ORDER="0",
                 TYPE="5" if loop else "0", START=_ms(v["t"]),
                 LEN=_ms(v["e"] - v["t"]) if loop else "0.000000", REPEATS="-1", HOTCUE=str(v["s"]))
        self._touch(entry)

    def add_track(self, path, meta, info):
        """Neuer Eintrag (Traktor analysiert ihn beim nächsten Laden); gibt seine Kennung zurück."""
        volume, folder, name = location_of(path, self.root_volume)
        entry = _sub(self.collection, "ENTRY", TITLE=meta.get("title", "") or "",
                     ARTIST=meta.get("artist", "") or "")
        self._touch(entry)
        _sub(entry, "LOCATION", DIR=folder, FILE=name, VOLUME=volume,
             VOLUMEID=self.volume_ids.get(volume, volume))
        album = _sub(entry, "ALBUM", TITLE=meta.get("album", "") or "")
        number = re.match(r"^\d+", meta.get("tracknumber", "") or "")
        if number:
            album.set("TRACK", str(int(number.group(0))))
        _sub(entry, "MODIFICATION_INFO", AUTHOR_TYPE="user")
        attrs = {}
        if info.get("bitrate"):
            attrs["BITRATE"] = int(info["bitrate"]) * 1000
        for key, value in (("GENRE", meta.get("genre")), ("COMMENT", meta.get("comment"))):
            if value:
                attrs[key] = value
        if info.get("duration"):
            attrs["PLAYTIME"] = int(round(info["duration"]))
            attrs["PLAYTIME_FLOAT"] = f"{float(info['duration']):.6f}"
        attrs["IMPORT_DATE"] = f"{self.now.year}/{self.now.month}/{self.now.day}"
        year = meta.get("year", "") or ""
        if re.match(r"^\d{4}$", year):
            attrs["RELEASE_DATE"] = f"{int(year)}/1/1"
        _sub(entry, "INFO", **attrs)
        self.entries.append(entry)
        return len(self.entries) - 1

    # ---- Playlists ----
    def _folder(self, node, name):
        sub = node.find("SUBNODES")
        if sub is None:
            sub = _sub(node, "SUBNODES", COUNT="0")
        for child in sub.findall("NODE"):
            if child.get("TYPE") == "FOLDER" and child.get("NAME") == name:
                return child
        folder = _sub(sub, "NODE", TYPE="FOLDER", NAME=name)
        _sub(folder, "SUBNODES", COUNT="0")
        return folder

    def add_playlist(self, path):
        """Neue Playlist unter „Back2Back“ (Unterordner nach path); gibt ihre UUID zurück."""
        node = self._folder(_root_node(self.root, create=True), EXPORT_FOLDER)
        for name in path[:-1]:
            node = self._folder(node, name)
        sub = node.find("SUBNODES")
        playlist_node = _sub(sub, "NODE", TYPE="PLAYLIST", NAME=path[-1])
        uid = uuid.uuid4().hex
        _sub(playlist_node, "PLAYLIST", ENTRIES="0", TYPE="LIST", UUID=uid)
        return uid

    def _find_playlist(self, playlist_id):
        for playlist in self.root.iter("PLAYLIST"):
            if playlist.get("UUID") == playlist_id:
                return playlist
        return None

    def set_playlist(self, playlist_id, _name, track_ids):
        playlist = self._find_playlist(playlist_id)
        if playlist is None:
            return
        for child in list(playlist):
            playlist.remove(child)
        playlist.text = None
        for tid in track_ids:
            if 0 <= tid < len(self.entries):
                item = _sub(playlist, "ENTRY")
                _sub(item, "PRIMARYKEY", TYPE="TRACK", KEY=_location_key(self.entries[tid]))
        playlist.set("ENTRIES", str(len(playlist)))

    def delete_playlist(self, playlist_id):
        """Entfernt die Playlist; leer gewordene Ordner unter „Back2Back“ gehen mit."""
        parents = {child: parent for parent in self.root.iter() for child in parent}
        playlist = self._find_playlist(playlist_id)
        if playlist is None:
            return
        node = parents[playlist]
        while True:
            sub = parents.get(node)
            if sub is None:
                return
            sub.remove(node)
            folder = parents.get(sub)
            if (folder is None or folder.get("NAME") == "$ROOT" or sub.findall("NODE")
                    or not self._inside_export(folder, parents)):
                return
            node = folder                                 # leerer Ordner unter „Back2Back“

    @staticmethod
    def _inside_export(node, parents):
        while node is not None:
            if node.tag == "NODE" and node.get("TYPE") == "FOLDER" and node.get("NAME") == EXPORT_FOLDER:
                return parents.get(parents.get(node)) is not None and \
                    parents[parents[node]].get("NAME") == "$ROOT"
            node = parents.get(node)
        return False
