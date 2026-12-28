"""Abgleich mit externen Quellen: iTunes (iTunesLibrary.xml), Rekordbox (rekordbox.xml) und
Traktor (collection.nml).

Aus Rekordbox (Datei > Collection im xml-Format exportieren) kommen: Titel, Artist, Album, Genre,
Track- und Disc-Nr., Bewertung, Farbe, Jahr, Label, Kommentar (= Katalognummer, erste Zeile),
Composer (= Format eines Exemplars), Hinzufügedatum, BPM, Tonart, Beatgrid, Hot Cues (mit Farbe),
Memory-Cues, Loops und Playlists. Nicht übernommen werden Angaben ohne Gegenstück in der Mediathek
(Remixer, Mix, Play Count, Bitrate …).

Aus Traktor (collection.nml von Windows oder Mac) kommt dasselbe ohne Composer, Disc-Nr. und
My Tags; das Raster setzt der erste Grid-Marker, die Farbe folgt Traktors sieben Farben.

Ohne GTK, damit die Logik testbar ist. Ablauf:
    1. read_itunes() / read_rekordbox() / read_traktor()   Quelle lesen -> Record-Liste
    2. match()                            Records den Tracks der Mediathek zuordnen
    3. plan_itunes() / plan_rekordbox() / plan_traktor()   Änderungen berechnen (noch nichts verändert)
    4. Change.apply()                     Änderungen ausführen (nach Vorschau und Sicherung)

Zuordnung (match): Jeder Eintrag gehört zu höchstens einem Track, die sichersten Treffer werden zuerst
vergeben. Absteigend:
    a) Dateipfad: Datei und mindestens zwei Ordner gleich. Verglichen wird mit dem Pfad und dem
       Ursprungspfad (origin) des Tracks. Der Anfang des Pfades (Laufwerk, Netzressource,
       Benutzerordner) spielt keine Rolle.
    b) gespeicherte Kennung der Quelle (itunes_id / rekordbox_id), wenn das Album nicht widerspricht
    c) Datei und Ordner gleich
    d) Album und Titel gleich, oder derselbe Pfad mit anderer Dateiendung
    e) Dateiname oder Artist und Titel, dazu die Dauer, wenn das Album offen ist
Bei anderem Album oder abweichender Dauer entscheidet der Nutzer (ambiguous). Ist der Track schon an einen
besseren Eintrag vergeben, zählt der übrige nur für Playlists (extras).
"""
import math
import datetime
import os
import plistlib
import re
import unicodedata
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import Callable, Optional
from urllib.parse import unquote

import beatgrid
import keys
import smooth
from mixxxsync import EQUAL, tempo_value
from models import normalize_genres, parse_genres, split_comment_tags

DURATION_TOLERANCE = 2.0          # Sekunden Abweichung, die als "gleiche Dauer" gilt
PURCHASE_FOLDER = "datePurchased"
PURCHASE_FALLBACK = ("vinyl", "file")   # Kauf ohne Format, mehrere Exemplare: so gesucht


@dataclass
class Record:
    """Ein Eintrag der externen Quelle in neutraler Form."""
    source: str                        # "itunes" oder "rekordbox"
    rid: int                           # Nummer innerhalb der Quelle (iTunes: Track ID, Rekordbox: TrackID)
    ext_id: str = ""                   # dauerhafte Kennung (iTunes: Persistent ID)
    path: str = ""
    title: str = ""
    artist: str = ""
    album: str = ""
    duration: float = 0.0              # Sekunden, 0 = unbekannt
    date_added: str = ""               # Datum "Hinzugefügt" (JJJJ-MM-TT)
    label: str = ""                    # iTunes: Gruppierung; Rekordbox: Label, sonst Gruppierung
    catalog_number: str = ""           # Kommentar (erste Zeile)
    comment: str = ""                  # Kommentar (ganz, ohne Tag-Block)
    tags: str = ""                     # Rekordbox My Tags aus dem Kommentar ("/* A / B */"), "A; B"
    album_artist: str = ""
    genre: str = ""
    number: str = ""
    disc: str = ""
    compilation: bool = False
    favorite: bool = False             # iTunes: Gefällt mir (Loved / Favorited)
    year: str = ""                     # Erscheinungsjahr
    rating: int = 0                    # Sterne 0 bis 5
    color: str = ""                    # Rekordbox: Farbmarkierung (Schlüssel wie models.TRACK_COLORS)
    composer: str = ""                 # Komponist = Format des ersten Exemplars
    sort_composer: str = ""            # iTunes: Komponist (Sortierung) = Format des zweiten Exemplars
    bpm: float = 0.0
    key: str = ""
    grid: Optional[dict] = None
    cues: list = field(default_factory=list)       # Dicts wie Cue.to_dict()
    purchases: list = field(default_factory=list)  # [(JJJJ-MM-TT, Händler)] aus datePurchased-Playlists
    artists: str = ""                              # Datei-Tags: einzelne Künstler, mit Semikolon getrennt
    isrc: str = ""                                 # Datei-Tags
    date_released: str = ""                        # Datei-Tags: Erscheinungsdatum der Ausgabe
    skipped_marks: int = 0                         # nicht übernommene Marker (Fade, Load, zu viele)


# ---------- Pfade ----------
def path_from_location(location):
    """"file://localhost/Users/me/Music/a%20b.mp3" -> "/Users/me/Music/a b.mp3"."""
    text = location or ""
    if text.startswith("file://"):
        text = text[len("file://"):]
        if text.startswith("localhost/"):
            text = text[len("localhost"):]
        elif not text.startswith("/"):                  # file://host/pfad
            text = "/" + text.split("/", 1)[1] if "/" in text else ""
    text = unquote(text)
    if re.match(r"^/[A-Za-z]:/", text):                 # Windows: /C:/Musik/...
        text = text[1:]
    return text


def _norm(text):
    return unicodedata.normalize("NFC", text or "").casefold().strip()


def segments(path):
    """Pfadanteile in Normalform (NFC, kleingeschrieben, "/" und "\\" gleich)."""
    return [_norm(part) for part in (path or "").replace("\\", "/").split("/") if part.strip()]


def common_suffix(a, b):
    """Anzahl der übereinstimmenden Pfadanteile von hinten."""
    n = 0
    for x, y in zip(reversed(a), reversed(b)):
        if x != y:
            break
        n += 1
    return n


# ---------- Bewertung und Farbe ----------
RATING_MAX = 5

# Rekordbox-Farben ("Colour" im XML) -> Schlüssel wie models.TRACK_COLORS (Reihenfolge = Farb-ID)
REKORDBOX_COLOURS = [("pink", 0xFF007F), ("red", 0xFF0000), ("orange", 0xFFA500),
                     ("yellow", 0xFFFF00), ("green", 0x00FF00), ("aqua", 0x25FDE9),
                     ("blue", 0x0000FF), ("purple", 0x660099)]


def stars_from_percent(value):
    """iTunes "Rating" (0–100, 20 je Stern) -> Sterne 0 bis 5."""
    try:
        return min(max(int(round(float(value or 0) / 20)), 0), RATING_MAX)
    except (TypeError, ValueError):
        return 0


def stars_from_rekordbox(value):
    """Rekordbox "Rating" (0, 51, 102, 153, 204, 255) -> Sterne 0 bis 5."""
    try:
        return min(max(int(round(float(value or 0) / 51)), 0), RATING_MAX)
    except (TypeError, ValueError):
        return 0


def color_from_rekordbox(value):
    """Rekordbox "Colour" ("0xFF0000") -> Farbschlüssel; bei Abweichungen die nächstgelegene Farbe,
    "" bei keiner oder unlesbarer Angabe."""
    try:
        rgb = int(str(value or "").strip(), 16)
    except ValueError:
        return ""
    if rgb <= 0:
        return ""
    r, g, b = rgb >> 16 & 255, rgb >> 8 & 255, rgb & 255

    def distance(entry):
        c = entry[1]
        return (r - (c >> 16 & 255)) ** 2 + (g - (c >> 8 & 255)) ** 2 + (b - (c & 255)) ** 2
    return min(REKORDBOX_COLOURS, key=distance)[0]


# ---------- iTunes ----------
@dataclass
class ItunesPlaylist:
    pid: str
    parent: str
    name: str
    folder: bool
    items: list                        # Track IDs
    special: bool = False              # eingebaute Liste (Mediathek, Musik, Podcasts …)


@dataclass
class ItunesData:
    records: dict                      # Track ID -> Record
    playlists: list
    purchase_problems: list = field(default_factory=list)   # datePurchased-Playlists mit unlesbarem Namen


_PURCHASE_NAME = re.compile(r"^\s*(\d{1,2})(?:\s+(.*?))?\s*$")


def _iso_date(value):
    if isinstance(value, (datetime.datetime, datetime.date)):
        return value.date().isoformat() if isinstance(value, datetime.datetime) else value.isoformat()
    return ""


def parse_purchase(names):
    """["datePurchased", "2020", "06", "23 beatport"] -> ("2020-06-23", "beatport"); sonst None.

    names ist der Pfad von der Wurzel bis zur Playlist (Ordnernamen, zuletzt der Playlist-Name)."""
    if len(names) != 4 or _norm(names[0]) != _norm(PURCHASE_FOLDER):
        return None
    year, month, last = names[1].strip(), names[2].strip(), names[3]
    if not (re.fullmatch(r"\d{4}", year) and re.fullmatch(r"\d{1,2}", month)):
        return None
    m = _PURCHASE_NAME.match(last)
    if not m:
        return None
    try:
        date = datetime.date(int(year), int(month), int(m.group(1)))
    except ValueError:
        return None
    return date.isoformat(), (m.group(2) or "").strip()


def read_itunes(path):
    with open(path, "rb") as fh:
        data = plistlib.load(fh)

    records = {}
    for key, t in (data.get("Tracks") or {}).items():
        location = t.get("Location")
        if not location:                                # Streams, nicht mehr vorhandene Einträge …
            continue
        rid = int(t.get("Track ID", key))
        records[rid] = Record(
            source="itunes", rid=rid,
            ext_id=str(t.get("Persistent ID") or rid),
            path=path_from_location(location),
            title=t.get("Name", ""), artist=t.get("Artist", ""), album=t.get("Album", ""),
            duration=(t.get("Total Time") or 0) / 1000.0,
            date_added=_iso_date(t.get("Date Added")),
            label=(t.get("Grouping") or "").strip(),
            **_comment_fields(t.get("Comments")),
            album_artist=t.get("Album Artist", ""), genre=t.get("Genre", ""),
            number=str(t.get("Track Number") or ""), disc=str(t.get("Disc Number") or ""),
            compilation=bool(t.get("Compilation")),
            favorite=bool(t.get("Loved") or t.get("Favorited")),
            year=str(t.get("Year") or ""),
            rating=0 if t.get("Rating Computed") else stars_from_percent(t.get("Rating")),
            composer=(t.get("Composer") or "").strip(),
            sort_composer=(t.get("Sort Composer") or "").strip(),
            bpm=float(t.get("BPM") or 0))

    playlists = []
    for p in data.get("Playlists") or []:
        items = [int(i["Track ID"]) for i in (p.get("Playlist Items") or []) if "Track ID" in i]
        playlists.append(ItunesPlaylist(
            pid=str(p.get("Playlist Persistent ID", "")),
            parent=str(p.get("Parent Persistent ID", "") or ""),
            name=p.get("Name", ""), folder=bool(p.get("Folder")), items=items,
            special=bool(p.get("Master") or p.get("Distinguished Kind") is not None)))

    result = ItunesData(records, playlists)
    by_pid = {p.pid: p for p in playlists}
    for p in playlists:
        names = _names_of(p, by_pid)
        if p.folder or not names or _norm(names[0]) != _norm(PURCHASE_FOLDER):
            continue
        purchase = parse_purchase(names)
        if purchase is None:
            result.purchase_problems.append("/".join(names))
            continue
        for rid in p.items:
            if rid in records:
                records[rid].purchases.append(purchase)
    return result


def _names_of(playlist, by_pid):
    names, seen, node = [], set(), playlist
    while node is not None and node.pid not in seen:
        seen.add(node.pid)
        names.append(node.name)
        node = by_pid.get(node.parent)
    return list(reversed(names))


def playlist_nodes(data, track_for_rid):
    """Playlist-Baum für die Sidebar im Format von storage (type/title/children/track_ids).

    track_for_rid: dict iTunes-Track-ID -> Track-ID der Mediathek. Ohne datePurchased-Zweig und
    ohne eingebaute Listen; Playlists ohne zugeordnete Tracks und leere Ordner entfallen."""
    by_pid = {p.pid: p for p in data.playlists}
    children = {}
    for p in data.playlists:
        parent = p.parent if p.parent in by_pid else ""
        children.setdefault(parent, []).append(p)

    def build(parent_pid):
        nodes = []
        for p in children.get(parent_pid, []):
            if p.special or _norm(p.name) == _norm(PURCHASE_FOLDER) and not p.parent:
                continue
            if p.folder:
                sub = build(p.pid)
                if sub:
                    nodes.append({"type": "folder", "title": p.name, "children": sub})
            else:
                ids = []
                for rid in p.items:
                    tid = track_for_rid.get(rid)
                    if tid is not None and tid not in ids:
                        ids.append(tid)
                if ids:
                    nodes.append({"type": "playlist", "title": p.name, "track_ids": ids})
        return nodes

    return build("")


# ---------- Rekordbox ----------
def grid_from_tempos(tempos, total):
    """tempos: [(Inizio, Bpm, Battito)] -> Raster (konstant oder dynamisch) oder None.

    Jeder Eintrag beginnt auf einem Beat und gilt bis zum nächsten. Die Zeiten sind auf ms, die BPM auf zwei
    Stellen gerundet, der letzte Beat eines Abschnitts passt also nie genau: Wie viele Beats
    hineingehören, ergibt sich durch Runden (sonst bliebe kurz vor dem nächsten Abschnitt einer zu viel stehen,
    und das Tempo spränge dort)."""
    tempos = sorted((t for t in tempos if t[1] > 0), key=lambda t: t[0])
    if not tempos:
        return None
    first = tempos[0]
    downbeat = (1 - int(first[2] or 1)) % 4             # Battito = Zählzeit des ersten Beats im Takt
    if all(abs(bpm - first[1]) < 0.005 for _t, bpm, _b in tempos):
        return beatgrid.make_constant(first[1], first[0], downbeat)
    beats = []
    for i, (start, bpm, battito) in enumerate(tempos):
        period = 60.0 / bpm
        if i + 1 == len(tempos):
            count = max(1, math.ceil((max(total, start + period) - start) / period - 1e-6))
        else:
            end = tempos[i + 1][0]
            exact = (end - start) / period
            count = round(exact)
            if 0.3 < exact % 1.0 < 0.7:                 # weder noch: Die Zählzeit des nächsten entscheidet
                step = int(tempos[i + 1][2] or 1) - int(battito or 1)
                count = next((n for n in (math.floor(exact), math.ceil(exact)) if (n - step) % 4 == 0), count)
            if count < 1:                               # doppelter Eintrag an (fast) derselben Stelle
                if exact < 0.3:
                    continue
                count = 1
            rounding = 0.0015 + (end - start) * 0.006 / bpm
            if abs(end - start - count * period) <= rounding:
                period = (end - start) / count          # nur Rundung: gleichmäßig verteilen
        beats += [start + n * period for n in range(count)]
    return beatgrid.make_dynamic(beats, downbeat) if len(beats) > 1 else None


def cues_from_marks(marks, hot_count=8, memory_count=8):
    """marks: [(Type, Num, Start, End, Name[, Farbe])] -> (Cues als Dicts, Anzahl übersprungener
    Marker). Farbe ist "#rrggbb" oder ""; sie gilt nur für Hot Cues (Memory-Cues haben in der
    Mediathek eine feste Farbe).

    Typen 1 bis 3 (Fade-In/-Out, Load) werden übersprungen, ebenso Hot Cues über Slot H hinaus
    und Memory-Cues über das Maximum hinaus."""
    cues, skipped, used_slots, memory = [], 0, set(), 0
    for kind, num, start, end, name, *extra in sorted(marks, key=lambda m: (m[1] < 0, m[1], m[2])):
        if kind not in (0, 4) or start < 0:
            skipped += 1
            continue
        loop = kind == 4 and end is not None and end > start
        if 0 <= num < hot_count and num not in used_slots:
            slot = num
            used_slots.add(num)
        elif num == -1 and memory < memory_count:
            slot = -1
            memory += 1
        else:
            skipped += 1
            continue
        cues.append({"kind": "loop" if loop else "cue", "slot": slot,
                     "start": round(start, 3), "end": round(end, 3) if loop else None,
                     "name": name or "", "color": (extra[0] if extra and slot >= 0 else "") or "",
                     "auto": False})
    return cues, skipped


def _mark_color(mark):
    """Farbe eines POSITION_MARK aus Red/Green/Blue als "#rrggbb", sonst ""."""
    values = [mark.get(c) for c in ("Red", "Green", "Blue")]
    if any(v in (None, "") for v in values):
        return ""
    try:
        r, g, b = (min(max(int(_float(v)), 0), 255) for v in values)
    except (TypeError, ValueError):
        return ""
    return "#%02x%02x%02x" % (r, g, b)


def _float(value, default=0.0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


@dataclass
class RekordboxData:
    records: dict                      # TrackID -> Record
    playlists: list                    # Baum: {"type": "folder", "title", "children"} oder
                                       #       {"type": "playlist", "title", "items": [TrackID, …]}


def _number(value):
    """"0" und "" -> "", sonst der Text ("3")."""
    text = str(value or "").strip()
    return "" if text in ("", "0") else text


def _comment_fields(text):
    """Kommentar der Quelle -> Record-Felder: Tags ("/* A / B */") abgetrennt, der Rest als
    Kommentar, dessen erste Zeile als Katalognummer."""
    tags, comment = split_comment_tags(text)
    return {"tags": normalize_genres(";".join(tags)), "comment": comment,
            "catalog_number": _first_line(comment)}


def _first_line(text):
    return ((text or "").strip().splitlines() or [""])[0].strip()


def read_rekordbox(path):
    """Liest die Collection und die Playlists einer rekordbox.xml -> RekordboxData."""
    root = smooth.parse_xml(path).getroot()
    collection = root.find("COLLECTION")
    records = {}
    for el in (collection if collection is not None else []):
        if el.tag != "TRACK" or not el.get("Location"):
            continue
        rid = int(_float(el.get("TrackID"), len(records) + 1))
        total = _float(el.get("TotalTime"))
        tempos = [(_float(t.get("Inizio")), _float(t.get("Bpm")), int(_float(t.get("Battito"), 1)))
                  for t in el.findall("TEMPO")]
        marks = []
        for m in el.findall("POSITION_MARK"):
            end = m.get("End")
            marks.append((int(_float(m.get("Type"), -1)), int(_float(m.get("Num"), -2)),
                          _float(m.get("Start"), -1.0), _float(end) if end not in (None, "") else None,
                          m.get("Name", ""), _mark_color(m)))
        cues, skipped = cues_from_marks(marks)
        grid = grid_from_tempos(tempos, total)
        bpm = _float(el.get("AverageBpm")) or (tempos[0][1] if tempos else 0.0)
        records[rid] = Record(
            source="rekordbox", rid=rid, ext_id=str(rid),
            path=path_from_location(el.get("Location")),
            title=el.get("Name", ""), artist=el.get("Artist", ""), album=el.get("Album", ""),
            genre=el.get("Genre", "") or "", number=_number(el.get("TrackNumber")),
            disc=_number(el.get("DiscNumber")), year=_number(el.get("Year")),
            date_added=(el.get("DateAdded") or "")[:10],
            label=(el.get("Label") or el.get("Grouping") or "").strip(),
            **_comment_fields(el.get("Comments")),
            composer=(el.get("Composer") or "").strip(),
            rating=stars_from_rekordbox(el.get("Rating")), color=color_from_rekordbox(el.get("Colour")),
            duration=total, bpm=bpm, key=el.get("Tonality", "") or "",
            grid=grid, cues=cues, skipped_marks=skipped)
    by_path = {_norm(r.path): rid for rid, r in records.items()}
    playlists = root.find("PLAYLISTS")
    top = playlists.find("NODE") if playlists is not None else None       # Wurzel "ROOT"
    return RekordboxData(records, _rekordbox_nodes(top, records, by_path) if top is not None else [])


def _rekordbox_nodes(node, records, by_path):
    """Kinder eines Rekordbox-Playlist-Knotens (Type 0 = Ordner, 1 = Playlist). Playlist-Einträge
    verweisen über die TrackID (KeyType 0) oder den Ort der Datei (KeyType 1) auf die Collection."""
    nodes = []
    for child in node.findall("NODE"):
        name = child.get("Name", "")
        if child.get("Type") == "0":
            nodes.append({"type": "folder", "title": name,
                          "children": _rekordbox_nodes(child, records, by_path)})
            continue
        by_location = child.get("KeyType") == "1"
        items = []
        for entry in child.findall("TRACK"):
            key = entry.get("Key", "")
            if by_location:
                rid = by_path.get(_norm(path_from_location(key)))
            else:
                rid = int(_float(key, -1))
            if rid in records and rid not in items:
                items.append(rid)
        nodes.append({"type": "playlist", "title": name, "items": items})
    return nodes


def rekordbox_playlist_nodes(data, track_for_rid):
    """Playlist-Baum für die Sidebar im Format von storage (type/title/children/track_ids).
    track_for_rid: dict Rekordbox-TrackID -> Track-ID der Mediathek. Playlists ohne zugeordnete
    Tracks und leere Ordner entfallen."""
    def build(nodes):
        out = []
        for node in nodes:
            if node["type"] == "folder":
                sub = build(node["children"])
                if sub:
                    out.append({"type": "folder", "title": node["title"], "children": sub})
                continue
            ids = []
            for rid in node["items"]:
                tid = track_for_rid.get(rid)
                if tid is not None and tid not in ids:
                    ids.append(tid)
            if ids:
                out.append({"type": "playlist", "title": node["title"], "track_ids": ids})
        return out
    return build(data.playlists)


# ---------- Traktor ----------
# collection.nml (Traktor Pro, Windows und Mac). Ein ENTRY je Track mit LOCATION (VOLUME + DIR +
# FILE, Ordner durch "/:" getrennt), ALBUM, INFO, TEMPO, MUSICAL_KEY und CUE_V2 (Zeiten in ms).
# Playlists verweisen über PRIMARYKEY KEY = VOLUME + DIR + FILE auf die Einträge.
TRAKTOR_COLORS = {1: "red", 2: "orange", 3: "yellow", 4: "green", 5: "blue", 6: "purple", 7: "pink"}
TRAKTOR_SPECIAL = ("_LOOPS", "_RECORDINGS")              # Traktors eigene Listen
TRAKTOR_EXPORT_FOLDER = "Back2Back"                      # unsere Playlists in Traktor (traktorsync)
# Ordner, die auf dem Mac auf dem Startvolume liegen (dort ist VOLUME z. B. "Macintosh HD")
_MAC_ROOT_DIRS = ("users", "applications", "library", "volumes", "private", "system")


def traktor_key(volume, folder, name):
    """Schlüssel eines Eintrags wie in PRIMARYKEY: "C:/:Musik/:A/:" + "x.mp3"."""
    return f"{volume or ''}{folder or ''}{name or ''}"


def traktor_root_volume(locations):
    """Name des Mac-Startvolumes ("Macintosh HD", "MacBook" …) aus den LOCATION-Elementen: das
    Volume, auf dem Ordner wie Users oder Library liegen; None, wenn keines zu erkennen ist."""
    counts = {}
    for loc in locations:
        volume = (loc.get("VOLUME") or "").strip()
        parts = [p for p in (loc.get("DIR") or "").split("/:") if p]
        if volume and not re.match(r"^[A-Za-z]:$", volume) and parts and parts[0].casefold() in _MAC_ROOT_DIRS:
            counts[volume] = counts.get(volume, 0) + 1
    return max(counts, key=counts.get) if counts else None


def path_from_traktor(volume, folder, name, root_volume=None):
    """LOCATION -> Dateipfad. Windows: "C:" + "/:Musik/:A/:" -> "C:/Musik/A/x.mp3".
    Mac: Startvolume (root_volume, sonst an Ordnern wie Users erkannt) -> "/Users/…", andere
    Volumes -> "/Volumes/<Name>/…". Für die Zuordnung zählt ohnehin nur das Ende des Pfades."""
    parts = [p for p in (folder or "").split("/:") if p]
    if name:
        parts.append(name)
    rest = "/".join(parts)
    volume = (volume or "").strip()
    if re.match(r"^[A-Za-z]:$", volume):
        return f"{volume}/{rest}"
    if volume.startswith("\\\\") or volume.startswith("//"):      # Netzlaufwerk
        return volume.replace("\\", "/").rstrip("/") + "/" + rest
    if not volume or volume == root_volume or (parts and parts[0].casefold() in _MAC_ROOT_DIRS):
        return "/" + rest
    return f"/Volumes/{volume}/{rest}"


def _traktor_date(text):
    """"2023/5/7" -> "2023-05-07" (ungültig: "")."""
    try:
        y, m, d = (int(x) for x in (text or "").split("/"))
        return datetime.date(y, m, d).isoformat()
    except (TypeError, ValueError):
        return ""


def _traktor_musical_key(entry):
    """Tonart als Notenname: MUSICAL_KEY VALUE (0-11 Dur ab C, 12-23 Moll ab Cm), sonst INFO KEY
    (je nach Traktor-Einstellung Open Key "1m", Notenname "Am" oder Camelot)."""
    el = entry.find("MUSICAL_KEY")
    if el is not None and el.get("VALUE") not in (None, ""):
        value = int(_float(el.get("VALUE"), -1))
        if 0 <= value < 24:
            return keys.name(value % 12, value >= 12)
    info = entry.find("INFO")
    text = (info.get("KEY") or "").strip() if info is not None else ""
    parsed = keys.parse(text)
    return keys.name(*parsed) if parsed else text


def traktor_cues(cue_elements, bpm, memory_count=8):
    """CUE_V2 -> (Raster, Cues, übersprungene Marker). Typ 4 (Grid) setzt das Raster mit der BPM
    des Tracks, Typ 0 ist ein Cue, Typ 5 ein Loop; Fade-In/-Out und Load (1 bis 3) entfallen.
    Traktor legt den Grid-Marker (AutoGrid) meist auf Hot Cue 1; als Cue wird er nicht übernommen,
    sonst hätte fast jeder Track einen Hot Cue A auf dem ersten Beat."""
    grid, marks = None, []
    for el in cue_elements:
        kind = int(_float(el.get("TYPE"), -1))
        start = _float(el.get("START"), -1.0) / 1000.0
        hot = int(_float(el.get("HOTCUE"), -1))
        if kind == 4:
            if grid is None and bpm > 0 and start >= 0:
                grid = beatgrid.make_constant(bpm, start, 0)
            continue
        length = _float(el.get("LEN")) / 1000.0
        mapped = {0: 0, 5: 4}.get(kind, 1)                # 1: wird übersprungen
        end = start + length if mapped == 4 and length > 0 else None
        name = el.get("NAME", "") or ""
        if name in ("n.n.", "AutoGrid"):                  # Traktors Platzhalter
            name = ""
        marks.append((mapped, hot if hot >= 0 else -1, start, end, name))
    cues, skipped = cues_from_marks(marks, memory_count=memory_count)
    return grid, cues, skipped


def read_traktor(path):
    """Liest die Collection und die Playlists einer collection.nml -> RekordboxData
    (Schlüssel der Records: laufende Nummer; die Playlists verweisen auf sie)."""
    root = smooth.parse_xml(path).getroot()
    collection = root.find("COLLECTION")
    records, by_key = {}, {}
    root_volume = traktor_root_volume(collection.iter("LOCATION") if collection is not None else [])
    for entry in (collection if collection is not None else []):
        if entry.tag != "ENTRY":
            continue
        loc = entry.find("LOCATION")
        if loc is None or not loc.get("FILE"):
            continue
        rid = len(records) + 1
        volume, folder, name = loc.get("VOLUME", ""), loc.get("DIR", ""), loc.get("FILE", "")
        info = entry.find("INFO")
        info = info if info is not None else ET.Element("INFO")
        album = entry.find("ALBUM")
        album = album if album is not None else ET.Element("ALBUM")
        tempo = entry.find("TEMPO")
        bpm = _float(tempo.get("BPM")) if tempo is not None else 0.0
        grid, cues, skipped = traktor_cues(entry.findall("CUE_V2"), bpm)
        duration = _float(info.get("PLAYTIME_FLOAT")) or _float(info.get("PLAYTIME"))
        fields = _comment_fields(info.get("COMMENT"))
        catalog = (info.get("CATALOG_NO") or "").strip()
        if catalog:
            fields["catalog_number"] = catalog
        release = _traktor_date(info.get("RELEASE_DATE"))
        ranking = int(_float(info.get("RANKING")))
        records[rid] = Record(
            source="traktor", rid=rid, ext_id="",
            path=path_from_traktor(volume, folder, name, root_volume),
            title=entry.get("TITLE", "") or "", artist=entry.get("ARTIST", "") or "",
            album=album.get("TITLE", "") or "", genre=(info.get("GENRE") or "").strip(),
            number=_number(album.get("TRACK")),
            year=release[:4] if release and release[:4] != "0000" else "",
            date_added=_traktor_date(info.get("IMPORT_DATE")),
            label=(info.get("LABEL") or "").strip(), **fields,
            rating=stars_from_rekordbox(ranking) if ranking else 0,
            color=TRAKTOR_COLORS.get(int(_float(info.get("COLOR"))), ""),
            duration=duration, bpm=bpm, key=_traktor_musical_key(entry),
            grid=grid, cues=cues, skipped_marks=skipped)
        by_key[_norm(traktor_key(volume, folder, name))] = rid
    playlists = root.find("PLAYLISTS")
    top = playlists.find("NODE") if playlists is not None else None       # Wurzel "$ROOT"
    nodes = _traktor_nodes(top, records, by_key) if top is not None else []
    # der Ordner, in den der Abgleich in beide Richtungen unsere Playlists schreibt, kommt nicht zurück
    nodes = [n for n in nodes if not (n["type"] == "folder" and n["title"] == TRAKTOR_EXPORT_FOLDER)]
    return RekordboxData(records, nodes)


def _traktor_nodes(node, records, by_key):
    """Kinder eines Traktor-Knotens (TYPE FOLDER / PLAYLIST; Smartlists entfallen)."""
    nodes = []
    sub = node.find("SUBNODES")
    for child in (sub.findall("NODE") if sub is not None else []):
        name = child.get("NAME", "")
        kind = child.get("TYPE", "")
        if kind == "FOLDER":
            nodes.append({"type": "folder", "title": name,
                          "children": _traktor_nodes(child, records, by_key)})
        elif kind == "PLAYLIST" and name not in TRAKTOR_SPECIAL:
            items = []
            playlist = child.find("PLAYLIST")
            for key in (playlist.iter("PRIMARYKEY") if playlist is not None else []):
                rid = by_key.get(_norm(key.get("KEY", "")))
                if rid in records and rid not in items:
                    items.append(rid)
            nodes.append({"type": "playlist", "title": name, "items": items})
    return nodes


# ---------- Playlists aktualisieren ----------
# Die Playlists einer Quelle landen unter der Source „Abgleich“ im Eintrag der Quelle (z. B.
# „Abgleich → Rekordbox“). Ein späterer Abgleich aktualisiert sie: neue Playlists und Ordner kommen
# dazu, vorhandene bekommen die Tracks der Quelle (in deren Reihenfolge), was die Quelle nicht mehr
# hat, wird entfernt. Zugeordnet wird nach Art und Titel innerhalb desselben Ordners (bei gleichen
# Titeln nach ihrer Reihenfolge).
IMPORT_FOLDERS = {"rekordbox": "Rekordbox", "traktor": "Traktor", "itunes": "iTunes", "mixxx": "Mixxx",
                  "tidal": "Tidal", "navidrome": "Navidrome", "discogs": "Discogs", "recordings": "Vinyl-Aufnahmen"}


def match_nodes(old, new, kind_of, title_of):
    """Paart Knoten zweier Geschwisterlisten nach (Art, Titel, n-tes Vorkommen).
    Gibt ([(neuer Knoten, alter Knoten oder None)], [übrige alte Knoten]) zurück."""
    def keyed(nodes):
        seen, out = {}, []
        for node in nodes:
            base = (kind_of(node), title_of(node))
            seen[base] = seen.get(base, 0) + 1
            out.append(((*base, seen[base]), node))
        return out
    olds = dict(keyed(old))
    pairs = [(node, olds.pop(key, None)) for key, node in keyed(new)]
    return pairs, list(olds.values())


@dataclass
class PlaylistDiff:
    added: int = 0                      # neue Playlists
    updated: int = 0                    # Playlists mit geänderter Trackliste
    unchanged: int = 0
    removed: int = 0                    # Playlists, die die Quelle nicht mehr hat
    folders_added: int = 0
    folders_removed: int = 0
    lines: list = field(default_factory=list)

    def summary(self):
        parts = [f"neu {self.added}", f"aktualisiert {self.updated}",
                 f"unverändert {self.unchanged}", f"entfernt {self.removed}"]
        if self.folders_added or self.folders_removed:
            parts.append(f"Ordner neu {self.folders_added} / entfernt {self.folders_removed}")
        return "Playlists: " + " · ".join(parts)


def _count_lists(nodes):
    lists = folders = 0
    for node in nodes:
        if node["type"] == "folder":
            f, l = _count_lists(node.get("children", []))
            folders, lists = folders + 1 + f, lists + l
        else:
            lists += 1
    return folders, lists


def diff_playlists(old, new, path=""):
    """Was das Aktualisieren des Import-Ordners ändern würde (beide Bäume im Format von storage:
    type/title/children bzw. track_ids). old = None: Ordner gibt es noch nicht."""
    diff = PlaylistDiff()
    _diff_into(diff, old or [], new, path)
    return diff


def _diff_into(diff, old, new, path):
    pairs, gone = match_nodes(old, new, lambda n: n["type"], lambda n: n["title"])
    for node, before in pairs:
        where = f"{path}{node['title']}"
        if node["type"] == "folder":
            if before is None:
                diff.folders_added += 1
                diff.lines.append(f"+ {where}/")
            _diff_into(diff, before.get("children", []) if before else [], node["children"],
                       where + "/")
        elif before is None:
            diff.added += 1
            diff.lines.append(f"+ {where} ({len(node['track_ids'])} Tracks)")
        elif list(before.get("track_ids", [])) != list(node["track_ids"]):
            diff.updated += 1
            diff.lines.append(f"~ {where} ({len(before.get('track_ids', []))} → "
                              f"{len(node['track_ids'])} Tracks)")
        else:
            diff.unchanged += 1
    for node in gone:
        where = f"{path}{node['title']}"
        if node["type"] == "folder":
            folders, lists = _count_lists(node.get("children", []))
            diff.folders_removed += 1 + folders
            diff.removed += lists
            diff.lines.append(f"− {where}/ (mit {lists} Playlists)")
        else:
            diff.removed += 1
            diff.lines.append(f"− {where}")


# ---------- Zuordnung ----------
@dataclass
class MatchResult:
    matched: dict                      # rid -> (Track, Güte, Art)
    ambiguous: list                    # [(Record, [Track, …])]
    unmatched: list                    # [Record]
    extras: list = field(default_factory=list)   # [(Record, Track, Grund)]: Ein anderer Eintrag passt besser
    stale: list = field(default_factory=list)    # Tracks, deren gemerkte Kennung zu einem anderen gehört

    def track_ids(self):
        """rid -> Track-ID, auch für überzählige Einträge: Playlists führen zum selben Track."""
        return {**{rec.rid: t.id for rec, t, _why in self.extras},
                **{rid: t.id for rid, (t, _s, _h) in self.matched.items()}}


ID_FIELD = {"itunes": "itunes_id", "rekordbox": "rekordbox_id"}

# Wie sicher ein Eintrag zu einem Track gehört. Unterhalb von SURE entscheidet der Nutzer
PATH, KNOWN, FOLDER, SONG, LIKELY, UNSURE = 6, 5, 4, 3, 2, 1
SURE = LIKELY
HOW = {PATH: "Pfad", KNOWN: "Kennung", FOLDER: "Pfad", SONG: "Album/Titel", LIKELY: "Artist/Titel"}


def _duration_ok(a, b):
    return a > 0 and b > 0 and abs(a - b) <= DURATION_TOLERANCE


_WORDS = re.compile(r"[^\w]+", re.UNICODE)


def _words(text):
    return _WORDS.sub(" ", _norm(text)).strip()


def _same_album(a, b):
    """1 gleiches Album, -1 ein anderes, 0 offen (fehlt oder nur ein Zusatz wie „EP“, „(Remastered)“)."""
    a, b = _words(a), _words(b)
    if not a or not b:
        return 0
    if a == b:
        return 1
    short, long = sorted((a, b), key=len)
    rest = long[len(short) + 1:]
    return 0 if long.startswith(short + " ") and not any(c.isdigit() for c in rest) else -1


def _stem(name):
    return name.rsplit(".", 1)[0]


class _Entry:
    """Vergleichswerte eines Tracks oder Records."""

    def __init__(self, item, paths):
        self.item = item
        self.paths = [s for s in map(segments, paths) if s]
        self.stems = [s[:-1] + [_stem(s[-1])] for s in self.paths]
        self.title = _words(item.title) or _norm(item.title)
        # Fehlt der Artist, gilt der Album-Interpret
        self.artists = {_words(a) for a in (item.artist, item.album_artist) if a}
        self.artist = _words(item.artist or item.album_artist)


def _fit(rec, track):
    """Wie gut passt der Eintrag zum Track? Tupel zum Vergleichen (zuerst die Stufe), None: gar nicht."""
    r, t = rec.item, track.item
    path = max((common_suffix(a, b) for a in rec.paths for b in track.paths), default=0)
    stem = max((common_suffix(a, b) for a in rec.stems for b in track.stems), default=0)
    id_attr = ID_FIELD.get(r.source)
    known = bool(id_attr and r.ext_id and getattr(t, id_attr) == r.ext_id)
    length = 1 if _duration_ok(r.duration, t.duration) else -1 if r.duration > 0 and t.duration > 0 else 0
    album = _same_album(r.album, t.album)
    title = bool(rec.title) and rec.title == track.title
    artist = 2 if rec.artist and rec.artist == track.artist else int(bool(rec.artists & track.artists))
    if path >= 3:
        level = PATH
    elif known and album >= 0:
        level = KNOWN
    elif path == 2 and length >= 0 and album >= 0:
        level = FOLDER
    elif album == 1 and title and t.path and length >= 0 or stem >= 3 and length >= 0:
        level = SONG
    elif known and (title or path or length == 1):
        level = LIKELY
    elif length == 1 and album == 0 and (path or title and artist == 2):
        level = LIKELY
    elif title and artist and (length == 1 or album == 1 and t.path):
        level = UNSURE                               # anderes Album, oder die Dauer passt nicht
    else:
        return None
    # Dasselbe Stück auf mehreren Discs eines Albums: Disc und Track-Nr. unterscheiden sie
    numbers, discs = (_number_text(r.number), _number_text(t.number)), (_number_text(r.disc), _number_text(t.disc))
    number = (0 if not all(numbers) or numbers[0] != numbers[1] else 1) + \
        (0 if not all(discs) else 2 if discs[0] == discs[1] else -2)
    return level, path, path > 0 or _suffix(r.path) == _suffix(t.path), album, artist, number, known, length, stem


def _number_text(text):
    """"05" wie "5"; Buchstaben ("A2") bleiben."""
    return _norm(text).lstrip("0")


def _suffix(path):
    suffix = os.path.splitext(path or "")[1].lower()
    return ".aiff" if suffix == ".aif" else suffix


def _why_extra(rec, track):
    if _same_album(rec.album, track.album) < 0:
        return "anderes Album"
    return "doppelt" if _suffix(rec.path) == _suffix(track.path) else "anderer Dateityp"


def match(records, tracks):
    """Ordnet Records den Tracks zu (siehe Modulkopf): jeden höchstens einem Track, und je Track gilt nur
    ein Eintrag (mehrere nur, wenn sie dieselbe Datei meinen). records: Iterable[Record]."""
    entries, by_name, by_title, by_id = {}, {}, {}, {}
    for t in tracks:
        entry = entries[t.id] = _Entry(t, [p for p in (t.path, t.origin) if p])
        for segs in entry.stems:
            by_name.setdefault(segs[-1], set()).add(t.id)
        if entry.title:
            by_title.setdefault(entry.title, set()).add(t.id)
        for source, attr in ID_FIELD.items():
            value = getattr(t, attr, "")
            if value:
                by_id.setdefault((source, value), set()).add(t.id)

    result = MatchResult({}, [], [])
    recs, fits, by_fit = {}, {}, {}                  # fits: rid -> {Track-ID: _fit}
    for rec in records:
        recs[rec.rid] = rec
        entry = _Entry(rec, [rec.path])
        near = set(by_title.get(entry.title, ())) if entry.title else set()
        for segs in entry.stems:
            near |= by_name.get(segs[-1], set())
        if rec.ext_id:
            near |= by_id.get((rec.source, rec.ext_id), set())
        fits[rec.rid] = {}
        for tid in sorted(near):
            fit = _fit(entry, entries[tid])
            if fit is not None:
                fits[rec.rid][tid] = fit
                if fit[0] >= SURE:
                    by_fit.setdefault(fit, []).append((rec.rid, tid))

    taken, unclear = {}, {}                          # Track-ID -> rid; rid -> [Track-IDs]
    done, reserved = set(), set()

    def rank(rid):                                   # gleich gute Einträge: der mit den meisten Angaben, dann der neuere
        rec = recs[rid]
        return bool(rec.grid), len(rec.cues), len(rec.purchases), bool(rec.composer), rid

    for fit in sorted(by_fit, reverse=True):         # die sichersten zuerst
        open_ = by_fit[fit]
        while True:
            open_ = [(r, t) for r, t in open_ if r not in done and t not in taken and t not in reserved]
            choices = {}
            for rid, tid in open_:
                choices.setdefault(rid, []).append(tid)
            wanted = {}
            for rid, tids in choices.items():
                if len(tids) == 1:
                    wanted.setdefault(tids[0], []).append(rid)
            if not wanted:
                break
            for tid, rids in wanted.items():
                rid = max(rids, key=rank)
                taken[tid] = rid
                done.add(rid)
                result.matched[rid] = (entries[tid].item, fit[1], HOW[fit[0]])
        for rid, tids in choices.items():            # mehrere Tracks passen gleich gut
            unclear[rid] = tids
            done.add(rid)
            reserved.update(tids)

    for rid, rec in recs.items():
        if rid in result.matched:
            continue
        found = sorted(fits[rid], key=fits[rid].get, reverse=True)
        free = unclear.get(rid) or [tid for tid in found if tid not in taken and tid not in reserved]
        if free:
            result.ambiguous.append((rec, [entries[tid].item for tid in free]))
        elif found:
            tid = next((tid for tid in found if tid in taken), found[0])
            track = entries[tid].item
            if tid in taken and segments(rec.path) and segments(rec.path) == segments(recs[taken[tid]].path):
                result.matched[rid] = (track, fits[rid][tid][1], "Pfad")          # dieselbe Datei, zwei Einträge
            else:
                result.extras.append((rec, track, _why_extra(rec, track)))
        else:
            result.unmatched.append(rec)

    owner = {(recs[rid].source, recs[rid].ext_id): tid for tid, rid in taken.items() if recs[rid].ext_id}
    for (source, value), tids in by_id.items():
        for tid in sorted(tids):
            if tid not in taken and owner.get((source, value), tid) != tid:
                result.stale.append(entries[tid].item)
    return result


def by_track(records, result):
    """track.id -> (Track, [(Record, Güte, Art), …]) für alle zugeordneten Records."""
    grouped = {}
    for rid, (track, score, how) in result.matched.items():
        rec = records[rid]
        grouped.setdefault(track.id, (track, []))[1].append((rec, score, how))
    return grouped


# ---------- Änderungen ----------
@dataclass
class Change:
    kind: str                          # Feldname oder z. B. "bpm", "id" - für die Zählung in der Vorschau
    track: object
    apply: Callable[[], None]
    old: object = None                 # alter und neuer Wert (für die Detailliste)
    new: object = None
    more: tuple = ()                   # weitere betroffene Tracks (ein Album-Exemplar, siehe discogs)
    name: str = ""                     # Bezeichnung in der Vorschau statt der des Tracks

    @property
    def tracks(self):
        return (self.track, *self.more)

    def __str__(self):
        return self.name or f"{self.track.artist} - {self.track.title}"


def _setter(obj, name, value):
    def run():
        setattr(obj, name, value)
    return run


def _append_copy(track, copy):
    def run():
        track.copies.append(copy)
    return run


def purchase_copies(track, recs, format_of=None):
    """Exemplare, zu denen der Kauf aus den datePurchased-Playlists gehört: je Format aus
    Composer/Sort Composer das erste im Besitz (File + Vinyl: beide). Nennt iTunes kein Format,
    das einzige Exemplar im Besitz, bei mehreren das Vinyl (die meisten Käufe sind Platten), sonst
    das File-Exemplar, sonst keins."""
    owned = [c for c in track.copies if c.status == "owned"]
    formats = itunes_formats(recs, format_of) if format_of else []
    if formats:
        targets = []
        for fmt in formats:
            copy = next((c for c in owned if c.format == fmt), None)
            if copy is not None:
                targets.append(copy)
        return targets
    if len(owned) == 1:
        return owned
    for fmt in PURCHASE_FALLBACK:
        copy = next((c for c in owned if c.format == fmt), None)
        if copy is not None:
            return [copy]
    return []


# (Feld, Beschriftung, Ziel): "track" = Track, "owned" = alle Exemplare im Besitz,
# "purchase" = die Exemplare, die der Kauf betrifft (siehe purchase_copies; Kaufdatum und Händler
# stammen aus den datePurchased-Playlists)
TAG_FIELDS = (
    ("title", "Titel", "track"),
    ("artist", "Artist", "track"),
    ("album_artist", "Album-Interpret", "track"),
    ("album", "Album", "track"),
    ("genre", "Genre", "track"),
    ("number", "Track-Nr.", "track"),
    ("disc", "Disc-Nr.", "track"),
    ("compilation", "Compilation", "track"),
    ("favorite", "Favorit (iTunes: Gefällt mir)", "track"),
    ("rating", "Bewertung", "track"),
    ("year", "Erscheinungsjahr", "track"),
    ("comment", "Kommentar", "track"),
    ("tags", "Tags", "track"),
    ("label", "Label", "owned"),
    ("catalog_number", "Katalognummer", "owned"),
    ("date_purchased", "Kaufdatum", "purchase"),
    ("merchant", "Händler", "purchase"),
    ("copies", "Exemplare (Composer, Sort Composer)", "special"),
)
# Felder des Rekordbox-Abgleichs (wie TAG_FIELDS; BPM, Tonart, Raster und Cues haben eigene Schalter)
REKORDBOX_FIELDS = (
    ("title", "Titel", "track"),
    ("artist", "Artist", "track"),
    ("album", "Album", "track"),
    ("genre", "Genre", "track"),
    ("number", "Track-Nr.", "track"),
    ("disc", "Disc-Nr.", "track"),
    ("rating", "Bewertung", "track"),
    ("color", "Farbe", "track"),
    ("year", "Erscheinungsjahr", "track"),
    ("comment", "Kommentar", "track"),
    ("tags", "Tags (My Tag)", "track"),
    ("label", "Label", "owned"),
    ("catalog_number", "Katalognummer (Kommentar)", "owned"),
    ("copies", "Exemplare (Composer)", "special"),
)
# Felder der Tags in den Audiodateien (wie TAG_FIELDS; dazu die Tonart), siehe tagsync
FILE_TAG_FIELDS = (
    ("title", "Titel", "track"),
    ("artist", "Artist", "track"),
    ("album_artist", "Album-Interpret", "track"),
    ("artists", "Künstler (einzeln)", "track"),
    ("album", "Album", "track"),
    ("genre", "Genre", "track"),
    ("number", "Track-Nr.", "track"),
    ("disc", "Disc-Nr.", "track"),
    ("compilation", "Compilation", "track"),
    ("rating", "Bewertung", "track"),
    ("year", "Erscheinungsjahr", "track"),
    ("isrc", "ISRC", "track"),
    ("comment", "Kommentar", "track"),
    ("tags", "Tags", "track"),
    ("label", "Label", "owned"),
    ("catalog_number", "Katalognummer", "owned"),
    ("date_released", "Erschienen (Ausgabe)", "owned"),
    ("copies", "Exemplare (Composer, Sort Composer)", "special"),
)
# Felder der Exemplare aus dem Export der Discogs-Sammlung, siehe discogs.py
DISCOGS_FIELDS = (
    ("label", "Label", "owned"),
    ("catalog_number", "Katalognummer", "owned"),
    ("date_released", "Erschienen (Ausgabe)", "owned"),
    ("media_condition", "Zustand Tonträger", "owned"),
    ("sleeve_condition", "Zustand Hülle", "owned"),
    ("location", "Standort", "owned"),
    ("note", "Notiz", "owned"),
)
BOOL_FIELDS = ("compilation", "favorite")
INT_FIELDS = ("rating",)
FIELD_LABELS = {name: label for name, label, _t in DISCOGS_FIELDS + FILE_TAG_FIELDS + TAG_FIELDS + REKORDBOX_FIELDS}
FIELD_LABELS.update({"copy_removed": "Exemplare entfernt", "tempo": "BPM und Raster", "cues": "Cues und Loops", "musical_key": "Tonart",
                     "added": "Hinzufügedatum", "catalog_number": "Katalognummer", "copies": "Neue Exemplare",
                     "position": "Position"})
# Frühere Einstellungen je Quelle ("off" ignorieren, "fill" nur leere füllen, "replace" ersetzen);
# daraus leitet fieldsources.derive() die Hauptquellen ab
DEFAULT_MODES = {name: "fill" for name, _l, _t in TAG_FIELDS}
# Bewertung, Farbe und My Tags pflegt man in Rekordbox: dort gewinnt Rekordbox von Haus aus
REKORDBOX_DEFAULT_MODES = {name: "replace" if name in ("rating", "color", "tags") else "fill"
                           for name, _l, _t in REKORDBOX_FIELDS}
# Traktor kennt weder Disc-Nr. noch My Tags noch Composer (Exemplare)
TRAKTOR_FIELDS = tuple((n, "Katalognummer" if n == "catalog_number" else label, t)
                       for n, label, t in REKORDBOX_FIELDS if n not in ("disc", "tags", "copies"))
TRAKTOR_DEFAULT_MODES = {name: REKORDBOX_DEFAULT_MODES[name] for name, _l, _t in TRAKTOR_FIELDS}


def _text(value):
    return unicodedata.normalize("NFC", str(value or "")).strip()


def itunes_value(recs, name):
    """Wert eines Feldes aus den Einträgen der Quelle zu einem Track (Kaufdatum: das früheste)."""
    if name in ("date_purchased", "merchant"):
        options = sorted(p for r in recs for p in r.purchases)
        return (options[0][0 if name == "date_purchased" else 1]) if options else ""
    if name in BOOL_FIELDS:
        return any(getattr(r, name) for r in recs)
    if name in INT_FIELDS:
        return next((int(getattr(r, name)) for r in recs if getattr(r, name)), 0)
    return next((_text(getattr(r, name)) for r in recs if _text(getattr(r, name))), "")


def _is_set(name, value):
    if name in BOOL_FIELDS or name in INT_FIELDS:
        return bool(value)
    return bool(_text(value))


def differs(name, current, new, exact_genres=False):
    """Weicht der iTunes-Wert vom Wert der Mediathek ab? (Genre: genügt, wenn er unter den Genres ist;
    exact_genres: es müssen dieselben sein. Erscheinungsjahr: nur die Jahreszahl zählt.)"""
    if name in BOOL_FIELDS:
        return bool(current) != bool(new)
    if name in INT_FIELDS:
        return int(current or 0) != int(new or 0)
    current, new = _text(current), _text(new)
    if name == "genre" and not exact_genres:
        have = [g.strip().casefold() for g in current.split(";") if g.strip()]
        return bool(have) if not new else new.casefold() not in have
    if name == "year":
        return current[:4] != new[:4]
    if name in ("genre", "artists", "tags"):        # Reihenfolge und Schreibweise egal
        return ({t.casefold() for t in parse_genres(current)}
                != {t.casefold() for t in parse_genres(new)})
    return current != new


def itunes_formats(recs, format_of):
    """Formate laut iTunes: Composer, dann Sort Composer (wie beim Datei-Import), ohne Doppelte.
    format_of(text) liefert den Schlüssel eines Formats oder ""."""
    formats = []
    for name in ("composer", "sort_composer"):
        text = next((getattr(r, name) for r in recs if getattr(r, name)), "")
        fmt = format_of(text) if text else ""
        if fmt and fmt not in formats:
            formats.append(fmt)
    return formats


# Angaben am Exemplar, die nicht aus iTunes stammen können
OWN_COPY_FIELDS = ("price", "media_condition", "sleeve_condition", "sale_value", "location", "note", "position", "discogs_id")


@dataclass
class Leftover:
    """Ein Exemplar im Besitz, dessen Format die Quelle nicht nennt; change entfernt es."""
    copy: object
    wanted: list                       # Formate laut Quelle
    own: bool                          # hat Angaben, die nur hier stehen
    change: Change


def _leftover(track, copy, wanted):
    def run():
        rest = [c for c in track.copies if c is not copy]
        if rest:                                              # nie das letzte Exemplar
            track.copies = rest
    own = any(getattr(copy, name) not in ("", None) for name in OWN_COPY_FIELDS)
    return Leftover(copy, wanted, own, Change("copy_removed", track, run, copy.format, "entfernt"))


def _plan_stale(result, id_attr, changes):
    """Gemerkte Kennungen löschen, die zu einem anderen Track gehören (frühere falsche Zuordnung)."""
    for track in result.stale:
        changes.append(Change("id", track, _setter(track, id_attr, "")))


def _new_notes():
    """Hinweise eines Plans: agreed: [Funktion], die gleiche Werte als gemeinsamen Stand merkt;
    kept: [Kept], abweichende Werte, die trotz Hauptquelle bleiben; other: {Feld: Anzahl}
    abweichender Werte, bei denen eine andere Quelle (oder Back2Back) Vorrang hat; leftover: [Leftover],
    Exemplare, deren Format die Quelle nicht nennt (extras: dasselbe als Text)."""
    return {"no_purchase": 0, "no_copy": 0, "duplicates": 0, "skipped_marks": 0, "extras": [], "leftover": [],
            "agreed": [], "kept": [], "other": {}}


@dataclass
class Kept:
    """Ein Wert, der trotz Hauptquelle bleibt; change übernimmt den der Quelle doch."""
    reason: str                        # "hand": von Hand geändert; "copies": mehrere Exemplare, unklar
    change: Change
    key: tuple                         # (Track-id, Feld, Nummer des Exemplars), gleich bei jedem Plan


def plan_itunes(records, result, policy, *, added=True, format_of=None, new_copy=None):
    """Änderungen aus iTunes (Felder: TAG_FIELDS). policy (fieldsources.Policy) sagt, wo iTunes
    Vorrang hat; sonst werden nur Lücken gefüllt. Leere Werte löschen nichts. Dazu kommen das
    Hinzufügedatum (iTunes-Datum, wenn früher) und die Kennung.

    Exemplare: format_of(text) -> Format-Schlüssel (importer.format_from_tag), new_copy(format,
    label, catalog_number) -> neues Exemplar. Fehlt dem Track ein Exemplar mit einem
    Format aus Composer/Sort Composer, wird es angelegt. Exemplare, die iTunes
    nicht mehr nennt, bleiben und stehen in Hinweise["leftover"]; entfernt werden sie nur auf Wunsch.

    Kaufdatum und Händler (das früheste aus den datePurchased-Playlists) gehen an die Exemplare aus
    purchase_copies (je Format aus Composer/Sort Composer); neu angelegte bekommen sie gleich mit.

    Gibt (Änderungen, Hinweise) zurück, siehe _new_notes."""
    changes, notes = [], _new_notes()
    _plan_stale(result, "itunes_id", changes)
    for track, hits in by_track(records, result).values():
        recs = [h[0] for h in sorted(hits, key=lambda h: h[0].rid)]
        if recs[0].ext_id and track.itunes_id != recs[0].ext_id:
            changes.append(Change("id", track, _setter(track, "itunes_id", recs[0].ext_id)))

        purchase = [itunes_value(recs, n) for n in ("date_purchased", "merchant")]
        before = len(changes)
        if format_of and new_copy:
            _plan_copies(track, recs, policy, format_of, new_copy, changes, notes, "iTunes", purchase)
        targets = purchase_copies(track, recs, format_of)
        if not purchase[0]:
            notes["no_purchase"] += 1
        elif not targets and not any(c.kind == "copies" for c in changes[before:]):
            notes["no_copy"] += 1
        _plan_fields(track, recs, TAG_FIELDS, policy, changes, notes, targets)
        if added:
            _plan_added(track, recs, changes)
    return changes, notes


def _plan_copies(track, recs, policy, format_of, new_copy, changes, notes, source, purchase=None):
    """Fehlende Exemplare zu den Formaten aus Composer/Sort Composer anlegen (nie löschen).
    purchase: (Kaufdatum, Händler) für die neuen Exemplare (iTunes), außer bei Ausnahmen."""
    owned = [c for c in track.copies if c.status == "owned"]
    wanted = itunes_formats(recs, format_of)
    have = [c.format for c in track.copies]
    for fmt in wanted:
        if fmt in have:
            continue
        if policy.ignored("copies"):
            notes["other"]["copies"] = notes["other"].get("copies", 0) + 1
            continue
        values = ["" if policy.ignored(n) else itunes_value(recs, n) for n in ("label", "catalog_number")]
        copy = new_copy(fmt, *values)
        if not policy.ignored("date_released"):
            copy.date_released = itunes_value(recs, "date_released")
        for name, value in zip(("date_purchased", "merchant"), purchase or ()):
            if value and not policy.ignored(name):
                setattr(copy, name, value)
        changes.append(Change("copies", track, _append_copy(track, copy), ", ".join(have), fmt))
    extra = [c.format for c in owned if wanted and c.format not in wanted]
    if extra:
        if not policy.ignored("copies") or any(c.format in wanted for c in owned):
            notes["leftover"].extend(_leftover(track, c, wanted) for c in owned if c.format not in wanted)
        notes["extras"].append(f"{track.artist} - {track.title}: {', '.join(extra)} "
                               f"({source}: {', '.join(wanted)})")


def _judge(track, name, policy, changes, notes, *, same, have, offered, value, current, run,
           copy=None, unclear=False, shown=None):
    """Ein Feld eines Tracks oder Exemplars nach fieldsources.decide() einordnen. value: Wert für
    die Kurzform; run(): übernehmen. unclear: mehrere Exemplare, keins passt. shown: (alt, neu)
    für die Vorschau, wenn es nicht current und value sind."""
    mark = policy.fingerprint(name, value)
    before = policy.seen(track, name, copy)
    primary = policy.primary("dj" if name in ("tempo", "cues") else name, copy)
    verdict = policy.decide(same, have, offered, mark, before, primary)

    def remember():
        policy.remember(track, name, mark, copy)

    def take():
        run()
        if primary:
            remember()
    if verdict == "same":
        if primary and before != mark:
            notes["agreed"].append(remember)
    elif verdict == "other":
        notes["other"][name] = notes["other"].get(name, 0) + 1
    elif verdict is not None:
        change = Change(name, track, take, *(shown or (current, value)))
        if verdict == "take" and not unclear:
            changes.append(change)
            return
        index = next((i for i, c in enumerate(track.copies) if c is copy), -1)
        notes["kept"].append(Kept("hand" if verdict == "hand" else "copies", change, (track.id, name, index)))


def _plan_fields(track, recs, fields, policy, changes, notes, purchase_targets=()):
    """Änderungen der Felder aus `fields` (siehe TAG_FIELDS) nach policy; purchase_targets: die
    Exemplare für Kaufdatum und Händler (purchase_copies). Label und Katalognummer gelten für
    alle Exemplare im Besitz, getrennt nach Tonträgern und Dateien. Haben mehrere davon
    verschiedene Werte, ist offen, welches die Quelle meint: Dann ändert sich nur, was leer ist."""
    owned = [c for c in track.copies if c.status == "owned"]
    for name, _label, target in fields:
        if target == "special" or policy.ignored(name):
            continue
        new = itunes_value(recs, name)
        if name == "artist" and not new and not track.artist:
            new = itunes_value(recs, "album_artist")          # die Quelle nennt nur den Album-Interpreten
        value = bool(new) if name in BOOL_FIELDS else new
        targets = {"track": [track], "owned": owned, "purchase": list(purchase_targets)}[target]
        for obj in targets:
            current = getattr(obj, name)
            copy = None if obj is track else obj
            unclear = False
            if target == "owned" and _is_set(name, current):
                values = [getattr(c, name) for c in owned if _is_set(name, getattr(c, name))
                          and policy.copy_group(c.format) == policy.copy_group(copy.format)]
                if any(differs(name, values[0], v) for v in values[1:]):
                    if any(not differs(name, v, new) for v in values) and differs(name, current, new):
                        continue                          # die Quelle meint ein anderes Exemplar
                    unclear = True
            _judge(track, name, policy, changes, notes,
                   same=not differs(name, current, new, policy.exact_genres),
                   have=_is_set(name, current), offered=_is_set(name, new), value=value,
                   current=current, run=_setter(obj, name, value), copy=copy, unclear=unclear)


def _same_cues(a, b):
    """Gleiche Cues und Loops (Zeiten auf 5 ms; ob ein Loop von selbst startet, zählt nicht)?"""
    def ordered(cues):
        return sorted(cues, key=lambda c: (c.slot < 0, c.slot, c.start))
    if len(a) != len(b):
        return False
    return all((x.kind, x.slot, x.name, x.color.lower()) == (y.kind, y.slot, y.name, y.color.lower())
               and abs(x.start - y.start) < 0.005
               and (x.end is None) == (y.end is None) and abs((x.end or 0) - (y.end or 0)) < 0.005
               for x, y in zip(ordered(a), ordered(b)))


def _same_key(a, b):
    x, y = keys.parse(a), keys.parse(b)
    return x == y if x and y else _text(a) == _text(b)


def _plan_dj(track, rec, policy, library_cue, dt, changes, notes):
    """BPM mit Raster, Cues und Tonart aus Rekordbox bzw. Traktor. dt: Versatz in Sekunden."""
    if not policy.ignored("tempo"):
        grid = rec.grid
        if grid and dt:
            grid = beatgrid.normalize(beatgrid.shifted(grid, dt))
        bpm = rec.bpm if rec.bpm > 0 else round(grid["bpm"], 2) if grid else 0.0
        here, there = tempo_value(track.bpm, track.grid), tempo_value(bpm, grid)

        def set_tempo(track=track, bpm=bpm, grid=grid):
            if grid:
                track.grid = grid
            track.bpm = bpm
        if grid or not track.grid:                      # ein Raster hier zählt mehr als bloße BPM dort
            _judge(track, "tempo", policy, changes, notes, same=EQUAL["tempo"](here, there),
                   have=bool(track.grid if grid else here), offered=there is not None, value=there,
                   current=here, run=set_tempo, shown=(f"{track.bpm:g}", f"{bpm:g}"))
    if not policy.ignored("cues") and rec.cues:
        notes["skipped_marks"] += rec.skipped_marks
        cues = [shift_cue(c, dt) if dt else c for c in rec.cues]
        new = [library_cue(c) for c in cues]
        _judge(track, "cues", policy, changes, notes, same=_same_cues(track.cues, new),
               have=bool(track.cues), offered=True, value=cues, current=None,
               run=_setter(track, "cues", new), shown=(f"{len(track.cues)} Cue(s)", f"{len(new)} Cue(s)"))
    _plan_key(track, rec, policy, changes, notes)


def _plan_key(track, rec, policy, changes, notes):
    if not policy.ignored("musical_key"):
        _judge(track, "musical_key", policy, changes, notes, same=_same_key(track.musical_key, rec.key),
               have=bool(track.musical_key), offered=bool(rec.key), value=rec.key,
               current=track.musical_key, run=_setter(track, "musical_key", rec.key))


def _plan_added(track, recs, changes):
    """Hinzufügedatum der Quelle übernehmen, wenn es früher ist."""
    dates = sorted(r.date_added for r in recs if r.date_added)
    if dates and (not track.date_added or dates[0] < track.date_added):
        changes.append(Change("added", track, _setter(track, "date_added", dates[0]),
                              track.date_added, dates[0]))


def best_record(hits):
    """Bei mehreren Rekordbox-Einträgen zum selben Track (Duplikate, veraltete Pfade): der mit
    dem besten Pfad-Treffer, dann der mit Raster und den meisten Cues, dann der neuere."""
    return max(hits, key=lambda h: (h[1], bool(h[0].grid), len(h[0].cues), h[0].rid))


def shift_cue(cue, seconds):
    """Kopie eines Cue-Dicts, um `seconds` verschoben (nicht vor 0)."""
    new = dict(cue)
    new["start"] = round(max(0.0, cue["start"] + seconds), 3)
    if cue.get("end") is not None:
        new["end"] = round(max(new["start"], cue["end"] + seconds), 3)
    return new


def plan_rekordbox(records, result, library_cue, policy, *, shift=None, added=True, format_of=None,
                   new_copy=None, fields=REKORDBOX_FIELDS, id_attr="rekordbox_id",
                   source_name="Rekordbox"):
    """Änderungen aus Rekordbox (Felder: REKORDBOX_FIELDS, dazu BPM mit Raster, Cues und Tonart) nach
    policy (fieldsources.Policy) wie bei plan_itunes. library_cue baut aus einem
    Cue-Dict das Cue-Objekt (models.Cue.from_dict). shift(track) -> Sekunden gleicht den Versatz
    zwischen Rekordbox' Decoder und dem eigenen aus (z. B. bei MP3); Raster und Cues werden darum
    verschoben.

    Composer legt mit format_of/new_copy fehlende Exemplare an; `added` übernimmt das
    Hinzufügedatum, wenn es früher ist. Bei mehreren Einträgen zum selben Track gilt der
    beste (best_record).

    Für Traktor (plan_traktor): andere Felder, keine Kennung (id_attr None)."""
    changes, notes = [], _new_notes()
    if id_attr:
        _plan_stale(result, id_attr, changes)
    several = {track.id for _rec, track, _why in result.extras}
    for track, hits in by_track(records, result).values():
        if len(hits) > 1 or track.id in several:
            notes["duplicates"] += 1
        rec = best_record(hits)[0]
        if id_attr and getattr(track, id_attr) != rec.ext_id:
            changes.append(Change("id", track, _setter(track, id_attr, rec.ext_id)))
        if format_of and new_copy:
            _plan_copies(track, [rec], policy, format_of, new_copy, changes, notes, source_name)
        _plan_fields(track, [rec], fields, policy, changes, notes)
        if added:
            _plan_added(track, [rec], changes)
        _plan_dj(track, rec, policy, library_cue, shift(track) if shift else 0.0, changes, notes)
    return changes, notes


def plan_traktor(records, result, library_cue, policy, **options):
    """Änderungen aus Traktor: wie plan_rekordbox, mit TRAKTOR_FIELDS und ohne Kennung."""
    options.pop("format_of", None)
    options.pop("new_copy", None)
    return plan_rekordbox(records, result, library_cue, policy, fields=TRAKTOR_FIELDS, id_attr=None,
                          source_name="Traktor", **options)


def plan_tags(records, result, policy, *, format_of=None, new_copy=None):
    """Änderungen aus den Tags der Audiodateien (Felder: FILE_TAG_FIELDS, dazu die Tonart) nach
    policy wie bei plan_itunes."""
    changes, notes = [], _new_notes()
    for track, hits in by_track(records, result).values():
        rec = hits[0][0]
        if format_of and new_copy:
            _plan_copies(track, [rec], policy, format_of, new_copy, changes, notes, "Datei-Tags")
        _plan_fields(track, [rec], FILE_TAG_FIELDS, policy, changes, notes)
        _plan_key(track, rec, policy, changes, notes)
    return changes, notes


def count_kinds(changes):
    counts = {}
    for c in changes:
        counts[c.kind] = counts.get(c.kind, 0) + 1
    return counts
