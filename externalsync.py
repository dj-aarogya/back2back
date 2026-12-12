"""Abgleich mit externen Quellen: iTunes (iTunesLibrary.xml) und Rekordbox (rekordbox.xml).

Ohne GTK, damit die Logik testbar ist. Ablauf:
    1. read_itunes() / read_rekordbox()   Quelle lesen -> Record-Liste
    2. match()                            Records den Tracks der Mediathek zuordnen
    3. plan_itunes() / plan_rekordbox()   Änderungen berechnen (noch nichts verändert)
    4. Change.apply()                     Änderungen ausführen (nach Vorschau und Sicherung)

Zuordnung (nacheinander, der erste eindeutige Treffer zählt):
    a) gespeicherte Kennung der Quelle (itunes_id / rekordbox_id) - beim wiederholten Abgleich
    b) Dateipfad: je mehr Pfadanteile von hinten übereinstimmen, desto besser. Verglichen wird mit
       dem Pfad und dem Ursprungspfad (origin) des Tracks. Der Anfang des Pfades (Laufwerk, Netz-
       ressource, Benutzerordner) spielt keine Rolle.
    c) Artist + Titel (gleiche Dauer vorausgesetzt), wenn der Dateiname nirgends passt
"""
import datetime
import plistlib
import re
import unicodedata
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import Callable, Optional
from urllib.parse import unquote

import beatgrid

DURATION_TOLERANCE = 2.0          # Sekunden Abweichung, die als "gleiche Dauer" gilt
PURCHASE_FOLDER = "datePurchased"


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
    date_added: str = ""               # iTunes: Datum "Hinzugefügt" (JJJJ-MM-TT)
    label: str = ""                    # iTunes: Gruppierung
    catalog_number: str = ""           # iTunes: Kommentar (erste Zeile)
    album_artist: str = ""
    genre: str = ""
    number: str = ""
    disc: str = ""
    compilation: bool = False
    favorite: bool = False             # iTunes: Gefällt mir (Loved / Favorited)
    date_released: str = ""            # iTunes: Jahr
    composer: str = ""                 # iTunes: Komponist = Format des ersten Exemplars
    sort_composer: str = ""            # iTunes: Komponist (Sortierung) = Format des zweiten Exemplars
    bpm: float = 0.0
    key: str = ""
    grid: Optional[dict] = None
    cues: list = field(default_factory=list)       # Dicts wie Cue.to_dict()
    purchases: list = field(default_factory=list)  # [(JJJJ-MM-TT, Händler)] aus datePurchased-Playlists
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
            catalog_number=((t.get("Comments") or "").strip().splitlines() or [""])[0].strip(),
            album_artist=t.get("Album Artist", ""), genre=t.get("Genre", ""),
            number=str(t.get("Track Number") or ""), disc=str(t.get("Disc Number") or ""),
            compilation=bool(t.get("Compilation")),
            favorite=bool(t.get("Loved") or t.get("Favorited")),
            date_released=str(t.get("Year") or ""),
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
    """tempos: [(Inizio, Bpm, Battito)] -> Raster (konstant oder dynamisch) oder None."""
    tempos = sorted((t for t in tempos if t[1] > 0), key=lambda t: t[0])
    if not tempos:
        return None
    first = tempos[0]
    downbeat = (1 - int(first[2] or 1)) % 4             # Battito = Zählzeit des ersten Beats im Takt
    if all(abs(bpm - first[1]) < 0.005 for _t, bpm, _b in tempos):
        return beatgrid.make_constant(first[1], first[0], downbeat)
    beats = []
    for i, (start, bpm, _b) in enumerate(tempos):
        end = tempos[i + 1][0] if i + 1 < len(tempos) else max(total, start + 60.0 / bpm)
        n = 0
        while start + n * 60.0 / bpm < end - 1e-6:
            beats.append(start + n * 60.0 / bpm)
            n += 1
    return beatgrid.make_dynamic(beats, downbeat) if len(beats) > 1 else None


def cues_from_marks(marks, hot_count=8, memory_count=8):
    """marks: [(Type, Num, Start, End, Name)] -> (Cues als Dicts, Anzahl übersprungener Marker).

    Typen 1 bis 3 (Fade-In/-Out, Load) werden übersprungen, ebenso Hot Cues über Slot H hinaus
    und Memory-Cues über das Maximum hinaus."""
    cues, skipped, used_slots, memory = [], 0, set(), 0
    for kind, num, start, end, name in sorted(marks, key=lambda m: (m[1] < 0, m[1], m[2])):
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
                     "name": name or "", "color": "", "auto": False})
    return cues, skipped


def _float(value, default=0.0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def read_rekordbox(path):
    root = ET.parse(path).getroot()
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
                          m.get("Name", "")))
        cues, skipped = cues_from_marks(marks)
        grid = grid_from_tempos(tempos, total)
        bpm = _float(el.get("AverageBpm")) or (tempos[0][1] if tempos else 0.0)
        records[rid] = Record(
            source="rekordbox", rid=rid, ext_id=str(rid),
            path=path_from_location(el.get("Location")),
            title=el.get("Name", ""), artist=el.get("Artist", ""), album=el.get("Album", ""),
            duration=total, bpm=bpm, key=el.get("Tonality", "") or "",
            grid=grid, cues=cues, skipped_marks=skipped)
    return records


# ---------- Zuordnung ----------
@dataclass
class MatchResult:
    matched: dict                      # rid -> (Track, Güte, Art)
    ambiguous: list                    # [(Record, [Track, …])]
    unmatched: list                    # [Record]


ID_FIELD = {"itunes": "itunes_id", "rekordbox": "rekordbox_id"}


def _duration_ok(a, b):
    return a > 0 and b > 0 and abs(a - b) <= DURATION_TOLERANCE


def match(records, tracks):
    """Ordnet Records den Tracks zu (siehe Modulkopf). records: Iterable[Record]."""
    tracks = list(tracks)
    by_name, by_tags, by_id = {}, {}, {}
    segs_of = {}
    for t in tracks:
        paths = [p for p in (t.path, t.origin) if p]
        segs_of[t.id] = [segments(p) for p in paths]
        for segs in segs_of[t.id]:
            if segs:
                by_name.setdefault(segs[-1], {})[t.id] = t
        key = (_norm(t.artist), _norm(t.title))
        if key[1]:
            by_tags.setdefault(key, []).append(t)
        for source, attr in ID_FIELD.items():
            value = getattr(t, attr, "")
            if value:
                by_id.setdefault((source, value), t)

    result = MatchResult({}, [], [])
    for rec in records:
        track = by_id.get((rec.source, rec.ext_id)) if rec.ext_id else None
        if track is not None:
            result.matched[rec.rid] = (track, 99, "Kennung")
            continue

        rsegs = segments(rec.path)
        scored = []
        for t in (by_name.get(rsegs[-1], {}).values() if rsegs else []):
            score = max((common_suffix(rsegs, s) for s in segs_of[t.id]), default=0)
            same_length = _duration_ok(rec.duration, t.duration)
            unknown = not (rec.duration > 0 and t.duration > 0)
            if score >= 3 or (score >= 2 and (same_length or unknown)) or (score >= 1 and same_length):
                scored.append((score, same_length, t))
        if scored:
            best = max(s[0] for s in scored)
            top = [s for s in scored if s[0] == best]
            if len(top) > 1:
                near = [s for s in top if s[1]]
                if len(near) == 1:
                    top = near
            if len(top) == 1:
                result.matched[rec.rid] = (top[0][2], best, "Pfad")
            else:
                result.ambiguous.append((rec, [s[2] for s in top]))
            continue

        found = [t for t in by_tags.get((_norm(rec.artist), _norm(rec.title)), [])
                 if _duration_ok(rec.duration, t.duration)]
        if len(found) == 1:
            result.matched[rec.rid] = (found[0], 0, "Artist/Titel")
        elif found:
            result.ambiguous.append((rec, found))
        else:
            result.unmatched.append(rec)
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


def _setter(obj, name, value):
    def run():
        setattr(obj, name, value)
    return run


def _append_copy(track, copy):
    def run():
        track.copies.append(copy)
    return run


def file_copy(track):
    """Das erste Exemplar im Format File, das im Besitz ist."""
    for copy in track.copies:
        if copy.format == "file" and copy.status == "owned":
            return copy
    return None


# (Feld, Beschriftung, Ziel): "track" = Track, "owned" = alle Exemplare im Besitz,
# "file" = das File-Exemplar (Kaufdatum und Händler stammen aus den datePurchased-Playlists)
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
    ("date_released", "Erscheinungsdatum", "owned"),
    ("label", "Label", "owned"),
    ("catalog_number", "Katalognummer", "owned"),
    ("date_purchased", "Kaufdatum", "file"),
    ("merchant", "Händler", "file"),
    ("copies", "Exemplare (Composer, Sort Composer)", "special"),
)
BOOL_FIELDS = ("compilation", "favorite")
FIELD_LABELS = {name: label for name, label, _t in TAG_FIELDS}
MODES = ("off", "fill", "replace")             # ignorieren / nur leere füllen / ersetzen
DEFAULT_MODES = {name: "fill" for name, _l, _t in TAG_FIELDS}
NEVER_CLEARED = ("title", "date_purchased", "merchant")   # leerer iTunes-Wert löscht hier nichts


def _text(value):
    return unicodedata.normalize("NFC", str(value or "")).strip()


def itunes_value(recs, name):
    """Wert eines Feldes aus den iTunes-Einträgen eines Tracks (Kaufdatum: das früheste)."""
    if name in ("date_purchased", "merchant"):
        options = sorted(p for r in recs for p in r.purchases)
        return (options[0][0 if name == "date_purchased" else 1]) if options else ""
    if name in BOOL_FIELDS:
        return any(getattr(r, name) for r in recs)
    return next((_text(getattr(r, name)) for r in recs if _text(getattr(r, name))), "")


def differs(name, current, new):
    """Weicht der iTunes-Wert vom Wert der Mediathek ab? (Genre: genügt, wenn er unter den Genres ist;
    Erscheinungsdatum: "1969" passt zu "1969-09-26".)"""
    if name in BOOL_FIELDS:
        return bool(current) != bool(new)
    current, new = _text(current), _text(new)
    if name == "genre":
        have = [g.strip().casefold() for g in current.split(";") if g.strip()]
        return bool(have) if not new else new.casefold() not in have
    if name == "date_released":
        return bool(current) if not new else not current.startswith(new)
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


def plan_itunes(records, result, modes=None, *, added=True, format_of=None, new_copy=None):
    """Änderungen aus iTunes. modes: Feldname -> "off" | "fill" | "replace" (siehe TAG_FIELDS,
    fehlende Felder: nur leere füllen). Ersetzen löscht auch Werte, die in iTunes leer sind
    (außer Titel, Kaufdatum und Händler). Dazu kommen das Hinzufügedatum (iTunes-Datum, wenn
    früher) und die Kennung.

    Exemplare: format_of(text) -> Format-Schlüssel (importer.format_from_tag), new_copy(format,
    label, catalog_number, date_released) -> neues Exemplar. Fehlt dem Track ein Exemplar mit einem
    Format aus Composer/Sort Composer, wird es angelegt ("fill" und "replace"). Exemplare, die iTunes
    nicht mehr nennt, werden nie gelöscht, sondern nur in Hinweise["extras"] aufgeführt.

    Gibt (Änderungen, Hinweise) zurück; Hinweise["diffs"] zählt je Feld alle Abweichungen,
    auch bei "off"."""
    modes = {**DEFAULT_MODES, **(modes or {})}
    changes = []
    notes = {"no_purchase": 0, "no_file_copy": 0, "extras": [],
             "diffs": {name: 0 for name in FIELD_LABELS}}
    for track, hits in by_track(records, result).values():
        recs = [h[0] for h in sorted(hits, key=lambda h: h[0].rid)]
        if recs[0].ext_id and track.itunes_id != recs[0].ext_id:
            changes.append(Change("id", track, _setter(track, "itunes_id", recs[0].ext_id)))

        owned = [c for c in track.copies if c.status == "owned"]
        fcopy = file_copy(track)
        if not itunes_value(recs, "date_purchased"):
            notes["no_purchase"] += 1
        elif fcopy is None:
            notes["no_file_copy"] += 1
        if format_of and new_copy:
            wanted = itunes_formats(recs, format_of)
            have = [c.format for c in track.copies]
            for fmt in wanted:
                if fmt in have:
                    continue
                notes["diffs"]["copies"] += 1
                if modes["copies"] == "off":
                    continue
                values = [itunes_value(recs, n) for n in ("label", "catalog_number", "date_released")]
                copy = new_copy(fmt, *values)
                changes.append(Change("copies", track, _append_copy(track, copy),
                                      ", ".join(have), fmt))
            extra = [c.format for c in owned if wanted and c.format not in wanted]
            if extra:
                notes["extras"].append(f"{track.artist} - {track.title}: {', '.join(extra)} "
                                       f"(iTunes: {', '.join(wanted)})")
        for name, _label, target in TAG_FIELDS:
            if target == "special":
                continue
            new = itunes_value(recs, name)
            targets = {"track": [track], "owned": owned, "file": [fcopy] if fcopy else []}[target]
            for obj in targets:
                current = getattr(obj, name)
                if not differs(name, current, new):
                    continue
                if new or name not in NEVER_CLEARED:
                    notes["diffs"][name] += 1
                mode = modes[name]
                is_empty = (not new) if name not in BOOL_FIELDS else not new
                if mode == "off":
                    continue
                if mode == "fill" and (current if name in BOOL_FIELDS else _text(current)):
                    continue
                if is_empty and (mode == "fill" or name in NEVER_CLEARED):
                    continue
                value = bool(new) if name in BOOL_FIELDS else new
                changes.append(Change(name, track, _setter(obj, name, value), current, value))
        if added:
            dates = sorted(r.date_added for r in recs if r.date_added)
            if dates and (not track.date_added or dates[0] < track.date_added):
                changes.append(Change("added", track, _setter(track, "date_added", dates[0]),
                                      track.date_added, dates[0]))
    return changes, notes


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


def plan_rekordbox(records, result, library_cue, *, bpm=True, key=True, grid=True, cues=True,
                   replace=False, shift=None):
    """Änderungen aus Rekordbox. BPM und Tonart gelten immer (Rekordbox gewinnt); Raster und Cues
    nur für Tracks, die noch keine haben - außer `replace` ist gesetzt. library_cue baut aus einem
    Cue-Dict das Cue-Objekt (models.Cue.from_dict). shift(track) -> Sekunden gleicht den Versatz
    zwischen Rekordbox' Decoder und dem eigenen aus (z. B. bei MP3); Raster und Cues werden darum
    verschoben."""
    changes, notes = [], {"duplicates": 0, "skipped_marks": 0, "kept_grid": 0, "kept_cues": 0}
    for track, hits in by_track(records, result).values():
        if len(hits) > 1:
            notes["duplicates"] += 1
        rec = best_record(hits)[0]
        if track.rekordbox_id != rec.ext_id:
            changes.append(Change("id", track, _setter(track, "rekordbox_id", rec.ext_id)))
        if bpm and rec.bpm > 0 and abs(rec.bpm - (track.bpm or 0)) > 0.0005:
            changes.append(Change("bpm", track, _setter(track, "bpm", rec.bpm)))
        if key and rec.key and rec.key != track.musical_key:
            changes.append(Change("key", track, _setter(track, "musical_key", rec.key)))
        if grid and rec.grid:
            if track.grid and not replace:
                notes["kept_grid"] += 1
            else:
                dt = shift(track) if shift else 0.0
                new_grid = rec.grid
                if dt:
                    new_grid = beatgrid.normalize(beatgrid.shifted(rec.grid, dt))
                changes.append(Change("grid", track, _setter(track, "grid", new_grid)))
        if cues and rec.cues:
            notes["skipped_marks"] += rec.skipped_marks
            if track.cues and not replace:
                notes["kept_cues"] += 1
            else:
                dt = shift(track) if shift else 0.0
                new = [library_cue(shift_cue(c, dt) if dt else c) for c in rec.cues]
                changes.append(Change("cues", track, _setter(track, "cues", new)))
    return changes, notes


def count_kinds(changes):
    counts = {}
    for c in changes:
        counts[c.kind] = counts.get(c.kind, 0) + 1
    return counts