"""Datenmodell.

Track  = eine Aufnahme, die auf eine Audiodatei verweist (Titel, Artist, Album, Genre, BPM, Tonart,
         Sternebewertung, Farbmarkierung …).
Copy   = ein Exemplar dieser Aufnahme (Format, Kaufdatum, Preis, Zustand, Label …). Ein Track kann
         mehrere Exemplare haben, z. B. LP und CD, oder zwei gleiche LPs. Ist ein Exemplar verkauft,
         verschenkt oder verloren (status), bleibt der Track samt Datei in der Mediathek.
"""
import re
import dataclasses
import datetime
import uuid
from dataclasses import dataclass, field
from typing import Optional

from gi.repository import GObject

import beatgrid

# (Schlüssel, Beschriftung)
FORMATS = [("vinyl", "Vinyl"), ("file", "File"), ("cd", "CD"), ("cassette", "Tape")]
STATUSES = [("owned", "Im Besitz"), ("wanted", "Gesucht"), ("sold", "Verkauft"), ("gifted", "Verschenkt"),
            ("lost", "Verloren"), ("other", "Andere")]
GONE_STATUSES = ("sold", "gifted", "lost", "other")       # abgegeben (Source „Abgegeben“)
FORMAT_LABELS = dict(FORMATS)
STATUS_LABELS = dict(STATUSES)


HOT_CUE_COUNT = 8
MEMORY_CUE_COUNT = 8
# Hot Cues in verschiedenen Farben, aber ohne Rot: Rot gehört den Memory-Cues
HOT_CUE_COLORS = ["#f76b15", "#ffc53d", "#46a758", "#12a594", "#3e63dd", "#8e4ec6", "#d6409f", "#6cc6ff"]
MEMORY_CUE_COLOR = "#ff2d2d"

GENRE_SEPARATOR = ";"

# Sternebewertung eines Tracks: 0 (keine) bis RATING_MAX
RATING_MAX = 5

# Farbmarkierung wie in rekordbox: (Schlüssel, Beschriftung, Farbe "#rrggbb"); "" = keine Farbe.
# Schlüssel = englische rekordbox-Namen, Farben = Werte von "Colour" im rekordbox-XML. Die Position
# in der Liste ist zugleich die Farb-ID der Pioneer-Datenbank export.pdb (1 = Pink … 8 = Lila).
TRACK_COLORS = [
    ("",       "Keine Farbe", ""),
    ("pink",   "Pink",        "#ff007f"),
    ("red",    "Rot",         "#ff0000"),
    ("orange", "Orange",      "#ffa500"),
    ("yellow", "Gelb",        "#ffff00"),
    ("green",  "Grün",        "#00ff00"),
    ("aqua",   "Aqua",        "#25fde9"),
    ("blue",   "Blau",        "#0000ff"),
    ("purple", "Lila",        "#660099"),
]
COLOR_LABELS = {key: label for key, label, _ in TRACK_COLORS}   # Standardnamen
MP3_OFFSET_MS = 51                   # Rekordbox/Pioneer rechnen MP3-Positionen gut 51 ms später als GStreamer
COLOR_NAME_MAX = 32                  # längster eigener Farbname
_color_names = {}                    # eigene Namen aus den Einstellungen ("color_names"), siehe set_color_names
COLOR_VALUES = {key: value for key, _, value in TRACK_COLORS}
COLOR_ORDER = {key: index for index, (key, _, _) in enumerate(TRACK_COLORS)}


def format_bpm(value):
    """128.0 -> "128", 127.5 -> "127,5", 0 -> "" (höchstens zwei Nachkommastellen, deutsches Komma)."""
    if not value:
        return ""
    return ("%.2f" % value).rstrip("0").rstrip(".").replace(".", ",")


def normalize_rating(value):
    """Beliebiger Wert -> ganze Zahl 0 bis RATING_MAX (Ungültiges wird 0)."""
    try:
        rating = int(round(float(value)))
    except (TypeError, ValueError, OverflowError):
        return 0
    return min(max(rating, 0), RATING_MAX)


def set_color_names(names):
    """Übernimmt eigene Farbnamen (dict Schlüssel -> Name, z. B. {"yellow": "Warm-up"}). Leere oder
    unbekannte Einträge entfallen; "Keine Farbe" lässt sich nicht umbenennen."""
    _color_names.clear()
    if isinstance(names, dict):
        for key, name in names.items():
            name = str(name or "").strip()[:COLOR_NAME_MAX]
            if key in COLOR_LABELS and key and name:
                _color_names[key] = name


def color_label(key):
    """Anzeigename einer Farbe: eigener Name, sonst der Standardname ("" bei unbekanntem Schlüssel)."""
    return _color_names.get(key) or COLOR_LABELS.get(key, "")


def color_choices():
    """[(Schlüssel, Anzeigename)] aller Farben samt "Keine Farbe", in rekordbox-Reihenfolge."""
    return [(key, color_label(key)) for key, _label, _value in TRACK_COLORS]


def format_rating(value):
    """3 -> "★★★☆☆", 0 -> "" (für Tabelle und Menüs)."""
    rating = normalize_rating(value)
    return "★" * rating + "☆" * (RATING_MAX - rating) if rating else ""


def parse_genres(text):
    """"Electronic; Ambient" -> ["Electronic", "Ambient"]. Getrennt wird bei Semikolon; leere
    Einträge und Doppelte (ohne Beachtung der Groß-/Kleinschreibung) entfallen. Der erste
    Eintrag gilt per Konvention als Hauptgenre."""
    genres, seen = [], set()
    for part in (text or "").split(GENRE_SEPARATOR):
        genre = part.strip()
        if genre and genre.casefold() not in seen:
            seen.add(genre.casefold())
            genres.append(genre)
    return genres


def normalize_genres(text):
    """Kanonische Schreibweise: "Electronic;Ambient ; electronic" -> "Electronic; Ambient"."""
    return (GENRE_SEPARATOR + " ").join(parse_genres(text))


# Tags (Rekordbox "My Tag"): Rekordbox schreibt sie an den Anfang des Kommentars,
# "/* Tag1 / Tag2 / Tag3 */ Rest". Hier stehen sie im eigenen Feld, mit Semikolon getrennt.
TAG_BLOCK = re.compile(r"/\*(.*?)\*/", re.S)


def split_comment_tags(text):
    """"/* A / B */ CAT-1" -> (["A", "B"], "CAT-1"). Ohne Tag-Block: ([], Text)."""
    text = text or ""
    tags = []
    for found in TAG_BLOCK.findall(text):
        tags.extend(found.split("/"))
    if not TAG_BLOCK.search(text):
        return [], text.strip()
    rest = TAG_BLOCK.sub("", text)
    rest = "\n".join(line.strip() for line in rest.strip().splitlines()).strip()
    return parse_genres(GENRE_SEPARATOR.join(tags)), rest


def clean_tag(text):
    """Ein Tag, wie er gespeichert wird: "/" und "*" trennen in Rekordbox den Tag-Block."""
    return text.replace("/", "-").replace("*", "").replace(GENRE_SEPARATOR, ",").strip()


def rename_tag(tracks, old, new):
    """Tag old (ohne Beachtung der Groß-/Kleinschreibung) in allen Tracks durch new ersetzen,
    new leer = entfernen. Hat ein Track new schon, wird zusammengeführt. Gibt die geänderten
    Tracks zurück."""
    key, new = old.casefold(), clean_tag(new)
    changed = []
    for track in tracks:
        tags = track.tag_list()
        if not any(t.casefold() == key for t in tags):
            continue
        value = normalize_genres(GENRE_SEPARATOR.join(
            new if t.casefold() == key else t for t in tags if new or t.casefold() != key))
        if value != track.tags:
            track.tags = value
            changed.append(track)
    return changed


def join_comment_tags(tags, comment):
    """Gegenstück zu split_comment_tags: die Tags wieder als Block vor den Kommentar."""
    tags = [t.replace("/", "-").replace("*", "") for t in tags if t]
    comment = (comment or "").strip()
    if not tags:
        return comment
    block = "/* " + " / ".join(tags) + " */"
    return f"{block} {comment}" if comment else block


@dataclass
class Cue:
    """Cue-Punkt oder Loop eines Tracks (Zeiten in Sekunden)."""
    kind: str = "cue"                    # "cue" oder "loop"
    slot: int = -1                       # 0 bis 7 = Hot Cue A bis H, -1 = Memory-Cue
    start: float = 0.0
    end: Optional[float] = None          # Ende, nur bei Loops
    name: str = ""
    color: str = ""                      # "#rrggbb"; leer = Standardfarbe
    auto: bool = False                   # nur Loops: startet von selbst, wenn die Wiedergabe den Anfang erreicht

    def __post_init__(self):
        if self.start < 0:                                   # davor lässt sich nichts abspielen (älteres Einrasten)
            self.start = 0.0

    @classmethod
    def from_dict(cls, data):
        known = cls.__dict__.get("_known_fields")             # einmal je Klasse ermitteln
        if known is None:
            known = frozenset(f.name for f in dataclasses.fields(cls))
            setattr(cls, "_known_fields", known)
        if known.issuperset(data):
            return cls(**data)
        return cls(**{k: v for k, v in data.items() if k in known})

    def to_dict(self):
        # nur einfache Werte: so viel schneller als dataclasses.asdict (zählt beim Speichern)
        names = self.__class__.__dict__.get("_field_names")
        if names is None:
            names = tuple(f.name for f in dataclasses.fields(self))
            setattr(self.__class__, "_field_names", names)
        values = self.__dict__
        return {name: values[name] for name in names}


@dataclass
class Copy:
    format: str = "file"                 # Format = Quelle: vinyl, file, cd, cassette
    status: str = "owned"                # owned, wanted (Wunschliste), sold, other (verschenkt …)
    date_purchased: str = ""             # JJJJ, JJJJ-MM oder JJJJ-MM-TT
    price: Optional[float] = None        # Kaufpreis
    merchant: str = ""                   # Händler
    media_condition: str = ""            # Zustand des Tonträgers (z. B. Goldmine: NM, VG+)
    sleeve_condition: str = ""           # Zustand der Hülle
    sale_value: Optional[float] = None   # Verkaufswert
    date_gone: str = ""                  # Datum von Verkauf/Verschenken/Verlust
    label: str = ""                      # Label dieser Pressung
    catalog_number: str = ""             # Katalognummer
    date_released: str = ""              # Erscheinungsdatum dieser Ausgabe
    location: str = ""                   # Standort (Regal, Kiste …)
    note: str = ""
    cover: str = ""                      # Bild dieser Ausgabe in der Ablage, siehe covers.py
    position: str = ""                   # Stelle des Tracks auf dieser Ausgabe: „A1“, „2-05“
    # Kennung innerhalb des Tracks (erst vergeben, wenn ein Abgleich sie braucht: Track.copy_uid)
    uid: str = field(default="", compare=False)
    discogs_id: str = field(default="", compare=False)   # Kennung der Ausgabe bei Discogs (release_id)
    # Von Hand festgelegt, der Abgleich ändert die Kennung nicht (leer: gehört zu keiner Ausgabe)
    discogs_fixed: bool = field(default=False, compare=False)

    @classmethod
    def from_dict(cls, data):
        known = cls.__dict__.get("_known_fields")             # einmal je Klasse ermitteln
        if known is None:
            known = frozenset(f.name for f in dataclasses.fields(cls))
            setattr(cls, "_known_fields", known)
        if known.issuperset(data):
            return cls(**data)
        return cls(**{k: v for k, v in data.items() if k in known})

    def to_dict(self):
        # nur einfache Werte: so viel schneller als dataclasses.asdict (zählt beim Speichern)
        names = self.__class__.__dict__.get("_field_names")
        if names is None:
            names = tuple(f.name for f in dataclasses.fields(self))
            setattr(self.__class__, "_field_names", names)
        values = self.__dict__
        return {name: values[name] for name in names
                if name not in ("uid", "discogs_id", "discogs_fixed", "position", "cover") or values[name]}

    def matches(self, fmt=None, status=None):
        """Passt das Exemplar zur Auswahl (None = egal)?"""
        return (fmt is None or self.format == fmt) and (status is None or self.status == status)

    def apply(self, values):
        """Übernimmt Feldwerte. Wird es dabei abgegeben (verkauft, verschenkt …) und ist kein
        Abgangsdatum bekannt, gilt heute."""
        gone_before = self.status in GONE_STATUSES
        for name, value in values.items():
            setattr(self, name, value)
        if self.status in GONE_STATUSES and not gone_before and not self.date_gone \
                and "date_gone" not in values:
            self.date_gone = datetime.date.today().isoformat()


def split_amount(total, count):
    """Teilt einen Betrag auf count Exemplare auf (auf den Cent; Rest auf die ersten)."""
    if count <= 0:
        return []
    cents = round(total * 100)
    share, rest = divmod(cents, count)
    return [(share + (1 if i < rest else 0)) / 100 for i in range(count)]


def _coerce(kind, name, value):
    """Wert so umwandeln, wie GObject ihn für eine Eigenschaft dieser Art ablegen würde."""
    if kind is str:
        if value is None:
            return ""
        if type(value) is not str:
            raise TypeError(name)                           # GObject entscheidet wie bisher
        return value
    if kind is bool:
        return bool(value)
    if kind is int:
        if type(value) is not int:
            if not isinstance(value, (int, float)):         # Text o. Ä.: GObject meldet den Fehler
                raise TypeError(name)
            value = int(value)                              # wie GObject: Nachkommastellen fallen weg
        if name == "rating" and not 0 <= value <= RATING_MAX:
            raise ValueError(name)
        return value
    if not isinstance(value, (int, float)):
        raise TypeError(name)
    return float(value)


class Track(GObject.Object):
    # gespeicherte Eigenschaften
    title = GObject.Property(type=str, default="")
    artist = GObject.Property(type=str, default="")
    album = GObject.Property(type=str, default="")
    genre = GObject.Property(type=str, default="")             # mehrere mit Semikolon getrennt
    album_artist = GObject.Property(type=str, default="")      # Album-Interpret
    artists = GObject.Property(type=str, default="")           # einzelne Künstler, mit Semikolon getrennt
    compilation = GObject.Property(type=bool, default=False)
    favorite = GObject.Property(type=bool, default=False)
    rating = GObject.Property(type=int, default=0, minimum=0, maximum=RATING_MAX)   # Sterne
    color = GObject.Property(type=str, default="")             # Farbmarkierung, siehe TRACK_COLORS
    number = GObject.Property(type=str, default="")            # Track-Nr., auch z. B. "A2"
    disc = GObject.Property(type=str, default="")              # Disc-Nr. (bei mehreren Discs)
    duration = GObject.Property(type=int, default=0)           # Sekunden
    path = GObject.Property(type=str, default="")              # Audiodatei
    date_added = GObject.Property(type=str, default="")        # zur Mediathek hinzugefügt
    year = GObject.Property(type=str, default="")              # Erscheinungsjahr (Original, JJJJ)
    isrc = GObject.Property(type=str, default="")              # International Standard Recording Code
    comment = GObject.Property(type=str, default="")           # Kommentar (auch mehrzeilig)
    tags = GObject.Property(type=str, default="")              # Tags, mit Semikolon getrennt
    origin = GObject.Property(type=str, default="")            # Ursprungspfad, falls beim Import kopiert
    bpm = GObject.Property(type=float, default=0.0)
    musical_key = GObject.Property(type=str, default="")       # Tonart
    itunes_id = GObject.Property(type=str, default="")         # Kennung in iTunes (Persistent ID)
    rekordbox_id = GObject.Property(type=str, default="")      # Kennung in Rekordbox (TrackID)
    cover = GObject.Property(type=str, default="")             # eigenes Bild in der Ablage, siehe covers.py

    # abgeleitet, nicht gespeichert (für Tabelle und Browser; update_summary() füllt sie)
    formats = GObject.Property(type=str, default="")           # Formate der Exemplare im Besitz
    label = GObject.Property(type=str, default="")             # vom ersten Exemplar
    catalog_number = GObject.Property(type=str, default="")
    date_purchased = GObject.Property(type=str, default="")
    date_released = GObject.Property(type=str, default="")     # Erscheinungsjahr, sonst vom ersten Exemplar
    copy_position = GObject.Property(type=str, default="")     # vom ersten Exemplar, sonst die Track-Nr.
    position = GObject.Property(type=int, default=0)           # Position in der angezeigten Liste
    prepared = GObject.Property(type=int, default=0)           # vorbereitet: 1 = Beatgrid, 2 = Cues, 3 = beides

    def __init__(self, track_id, **props):
        super().__init__()
        self.id = track_id                              # Nummer in dieser Mediathek (Playlists verweisen darauf)
        self.uid = props.pop("uid", None) or uuid.uuid4().hex   # feste Kennung, gleich auf allen Geräten
        self.copies = list(props.pop("copies", []))
        self._grid = props.pop("grid", None)           # Beat-Raster, siehe beatgrid.py
        self._cues = list(props.pop("cues", []))       # Cue-Punkte und Loops
        self.seen = dict(props.pop("seen", None) or {})   # Stand mit den Hauptquellen, siehe fieldsources
        # Zwischenspeicher für abgeleitete Werte (Suchtext, Filterwerte); leert sich bei jeder
        # Änderung einer Eigenschaft und nach update_summary (Exemplare), siehe cached()
        self._derived = {}
        # Beim Anlegen hört noch niemand zu: Werte direkt ablegen, wo GObject.Property sie
        # speichert, statt jede Eigenschaft über set_property zu setzen (beim Laden von
        # 10.000 Tracks sonst über eine Sekunde)
        store = self.__dict__
        store["_property_helper_prepared"] = self._preparation()
        for name, value in props.items():
            kind = _PROP_KINDS.get(name)
            if kind is None:
                setattr(self, name, value)              # unbekannt oder abgeleitet: wie bisher
                continue
            try:
                store["_property_helper_" + name] = _coerce(kind, name, value)
            except (TypeError, ValueError):
                setattr(self, name, value)              # GObject meldet den Fehler wie bisher
        self.update_summary(_quiet=True)
        self.connect("notify", Track._forget_derived)

    # ---------- Vorbereitung ----------
    @property
    def grid(self):
        return self._grid

    @grid.setter
    def grid(self, grid):
        self._grid = grid
        self.show_prepared()

    @property
    def cues(self):
        return self._cues

    @cues.setter
    def cues(self, cues):
        self._cues = cues
        self.show_prepared()

    def _preparation(self):
        return bool(self._grid) + 2 * bool(self._cues)

    def show_prepared(self):
        """Nach Änderungen innerhalb der Cue-Liste aufrufen; beim Zuweisen geschieht es von selbst."""
        if self.prepared != self._preparation():
            self.prepared = self._preparation()

    # ---------- Genres und Cover ----------
    def genre_list(self):
        return parse_genres(self.genre)

    def tag_list(self):
        return parse_genres(self.tags)

    def comment_with_tags(self, comment=None):
        """Kommentar mit vorangestelltem Tag-Block, wie Rekordbox ihn schreibt (für Exporte)."""
        return join_comment_tags(self.tag_list(), self.comment if comment is None else comment)

    def artist_list(self):
        """Einzelne Künstler ("Reemco Beekwilder; Tarkno"); leer, wenn nicht gepflegt."""
        return parse_genres(self.artists)

    def cover_path(self):
        """Pfad des Bildes, das für den Track gilt (siehe covers.sources), sonst ""."""
        import covers
        return covers.path_of(self)

    def copy_date(self, copy):
        """Datum eines Exemplars für die Listen je Format: das Kaufdatum. Bei Dateien ersatzweise das
        Hinzufügedatum; bei Tonträgern sagt das nur, wann sie erfasst wurden."""
        return copy.date_purchased or (self.date_added if copy.format == "file" else "")

    def acquisition_dates(self):
        """Erwerbsdaten des Tracks für „Mediathek“ und „Favoriten“: die Kaufdaten der Exemplare im
        Besitz (ist keines mehr da, die der abgegebenen). Gibt es keines, gilt das Hinzufügedatum,
        sofern der Track eine Datei hat. Nur gesuchte Tracks haben keines."""
        if self.is_wanted():
            return []
        copies = [c for c in self.copies if c.status == "owned"] or \
            [c for c in self.copies if c.status != "wanted"]
        dates = list(dict.fromkeys(c.date_purchased for c in copies if c.date_purchased))
        if not dates and self.date_added and (self.path or not copies or any(c.format == "file" for c in copies)):
            dates.append(self.date_added)
        return dates

    # ---------- Exemplare ----------
    def primary_copy(self):
        """Das erste Exemplar im Besitz, sonst das erste überhaupt."""
        for copy in self.copies:
            if copy.status == "owned":
                return copy
        return self.copies[0] if self.copies else None

    def copy_uid(self, copy):
        """Kennung eines Exemplars, bei Bedarf vergeben: „1“, „2“ … Eine Nummer, zu der es noch einen
        gemerkten Stand gibt (gelöschtes Exemplar), wird nicht wieder benutzt."""
        if not copy.uid:
            taken = {c.uid for c in self.copies} | {key.split(".")[0] for marks in self.seen.values()
                                                    for key in marks if "." in key}
            copy.uid = str(max((int(u) for u in taken if u.isdigit()), default=0) + 1)
        return copy.uid

    def has_owned_copy(self, fmt):
        return any(c.status == "owned" and c.format == fmt for c in self.copies)

    def has_gone_copy(self):
        return any(c.status not in ("owned", "wanted") for c in self.copies)

    def copies_matching(self, fmt=None, status=None):
        return [c for c in self.copies if c.matches(fmt, status)]

    def has_wanted_copy(self):
        return any(c.status == "wanted" for c in self.copies)

    def is_wanted(self):
        """Nur gesucht (alle Exemplare „Gesucht“): steht auf der Wunschliste, nicht in der Mediathek."""
        return bool(self.copies) and all(c.status == "wanted" for c in self.copies)

    @staticmethod
    def _forget_derived(track, pspec=None):
        # „#“ (Position in der angezeigten Liste) setzt die Tabelle bei jedem Anzeigen neu;
        # davon hängt nichts Abgeleitetes ab
        if pspec is None or pspec.name != "position":
            track._derived.clear()
        if pspec is not None and pspec.name == "number":
            track._show_position()

    def _show_position(self):
        """„Position“ in der Tabelle: die des ersten Exemplars, sonst die Track-Nr."""
        primary = self.primary_copy()
        value = (primary.position if primary else "") or self.number
        if self.copy_position != value:
            self.copy_position = value

    def label_position(self):
        """Für Etiketten: die Position auf dem ersten Tonträger im Besitz, der eine hat, sonst die Track-Nr."""
        return next((c.position for c in self.copies if c.status == "owned" and c.format != "file" and c.position),
                    self.number)

    def cached(self, key, compute):
        """Abgeleiteter Wert aus dem Zwischenspeicher, sonst compute(self) (und merken)."""
        try:
            return self._derived[key]
        except KeyError:
            value = self._derived[key] = compute(self)
            return value

    def forget_derived(self):
        """Zwischenspeicher leeren (nach Änderungen, die keine Eigenschaft melden)."""
        self._derived.clear()

    def update_summary(self, _quiet=False):
        """Aktualisiert die abgeleiteten Eigenschaften nach Änderungen an den Exemplaren.
        _quiet: nur beim Anlegen, Werte ohne Meldung direkt ablegen (siehe __init__)."""
        self._derived.clear()
        formats = []
        for copy in self.copies:
            if copy.status == "owned" and copy.format not in formats:
                formats.append(copy.format)
        if formats:
            summary = ", ".join(FORMAT_LABELS.get(f, f) for f in formats)
        else:
            summary = ("(gesucht)" if self.is_wanted() else "(abgegeben)") if self.copies else ""

        primary = self.primary_copy()
        values = {
            "formats": summary,
            "label": (primary.label if primary else "") or "",
            "catalog_number": (primary.catalog_number if primary else "") or "",
            "date_purchased": (primary.date_purchased if primary else "") or "",
            "date_released": (self.year or (primary.date_released if primary else "")) or "",
            "copy_position": (primary.position if primary else "") or self.number,
        }
        if _quiet:
            for name, value in values.items():
                self.__dict__["_property_helper_" + name] = _coerce(str, name, value)
            return
        for name, value in values.items():
            if getattr(self, name) != value:              # nur Geändertes melden
                setattr(self, name, value)

    def apply_changes(self, changes):
        """Übernimmt Änderungen aus dem Editor.

        Gewöhnliche Schlüssel sind Eigenschaften des Tracks. "grid" und "cues" ersetzen Raster
        bzw. Cue-Liste. "copies" ersetzt die Liste der
        Exemplare. "primary_copy" (dict) ändert das erste Exemplar (und legt eines an, falls
        der Track noch keines hat). "matching_copies" ((Format, Status, dict)) ändert alle
        Exemplare dieses Formats und Status (None = alle).
        """
        changes = dict(changes)
        copies = changes.pop("copies", None)
        copy_changes = changes.pop("primary_copy", None)
        matching = changes.pop("matching_copies", None)
        grid_given = "grid" in changes
        if grid_given:
            self.grid = changes.pop("grid")
            if self.grid:
                changes["bpm"] = round(self.grid["bpm"], 2)
        if "cues" in changes:
            self.cues = changes.pop("cues")
        for name, value in changes.items():
            setattr(self, name, value)
        if "bpm" in changes and not grid_given and self.grid and not beatgrid.is_dynamic(self.grid):
            if changes["bpm"] > 0:                     # von Hand geändertes Tempo gilt auch im Raster
                self.grid["bpm"] = changes["bpm"]
        if copies is not None:
            self.copies = copies
        if copy_changes:
            copy = self.primary_copy()
            if copy is None:
                copy = Copy()
                self.copies.append(copy)
            copy.apply(copy_changes)
        if matching:
            fmt, status, values = matching
            for copy in self.copies_matching(fmt, status):
                copy.apply(values)
        self.update_summary()


ISRC_PATTERN = re.compile(r"[A-Z]{2}[A-Z0-9]{3}[0-9]{7}")


def normalize_isrc(text):
    """ISRC in der Form CCXXXYYNNNNN (ohne Bindestriche, Großbuchstaben); "" für leer,
    None für ungültig. "US-RC1-76-07839" und "usrc17607839" werden zu "USRC17607839"."""
    cleaned = re.sub(r"[\s\-_.]", "", text or "").upper()
    if cleaned.startswith("ISRC"):
        cleaned = cleaned[4:].lstrip(":")
    if not cleaned:
        return ""
    return cleaned if ISRC_PATTERN.fullmatch(cleaned) else None


# Art jeder gespeicherten Track-Eigenschaft (für das schnelle Anlegen in Track.__init__)
_GTYPE_KINDS = {GObject.TYPE_STRING: str, GObject.TYPE_BOOLEAN: bool, GObject.TYPE_INT: int,
                GObject.TYPE_DOUBLE: float}
_PROP_KINDS = {name: _GTYPE_KINDS[prop.type] for name, prop in vars(Track).items()
               if isinstance(prop, GObject.Property) and prop.type in _GTYPE_KINDS}
