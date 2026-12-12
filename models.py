"""Datenmodell.

Track  = eine Aufnahme, die auf eine Audiodatei verweist (Titel, Artist, Album, Genre, BPM, Tonart,
         Sternebewertung, Farbmarkierung …).
Copy   = ein Exemplar dieser Aufnahme (Format, Kaufdatum, Preis, Zustand, Label …). Ein Track kann
         mehrere Exemplare haben, z. B. LP und CD, oder zwei gleiche LPs. Ist ein Exemplar verkauft,
         verschenkt oder verloren (status), bleibt der Track samt Datei in der Mediathek.
"""
import dataclasses
import os
import re
from dataclasses import dataclass
from typing import Optional

from gi.repository import GObject

import beatgrid

# (Schlüssel, Beschriftung)
FORMATS = [("vinyl", "Vinyl"), ("file", "File"), ("cd", "CD"), ("cassette", "Cassette")]
STATUSES = [("owned", "Im Besitz"), ("sold", "Verkauft"), ("other", "Andere")]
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
COLOR_NAME_MAX = 32                  # längster eigener Farbname
_color_names = {}                    # eigene Namen aus den Einstellungen ("color_names"), siehe set_color_names
COLOR_VALUES = {key: value for key, _, value in TRACK_COLORS}
COLOR_ORDER = {key: index for index, (key, _, _) in enumerate(TRACK_COLORS)}


def format_bpm(value):
    """128.0 -> "128", 127.5 -> "127,5", 0 -> "" (höchstens zwei Nachkommastellen, deutsches Komma)."""
    if not value:
        return ""
    return ("%.2f" % value).rstrip("0").rstrip(".").replace(".", ",")


# Tonarten: Tonhöhenklasse 0 = C … 11 = B, Schreibweise wie in DJ-Software üblich
_MAJOR_NAMES = ("C", "Db", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B")
_MINOR_NAMES = ("Cm", "C#m", "Dm", "Ebm", "Em", "Fm", "F#m", "Gm", "G#m", "Am", "Bbm", "Bm")
_NOTE_PITCH = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11, "H": 11}
_KEY_PATTERN = re.compile(
    r"^([A-H])\s*(#|♯|b|♭|is|es|s)?[\s-]*(m|min|minor|moll|maj|major|dur)?$", re.IGNORECASE)


def musical_key_name(text):
    """Tonart in Notenschreibweise: "8A"/"1m"/"A minor"/"a-moll" -> "Am", "12B"/"E major" -> "E".
    Camelot (1A–12B), Open Key (1m–12d) und gängige Schreibweisen; Unbekanntes bleibt unverändert."""
    raw = str(text or "").strip()
    key = raw.replace(" ", "")
    match = re.fullmatch(r"(\d{1,2})([ABab]|[mdMD])", key)
    if match and 1 <= int(match.group(1)) <= 12:
        number, letter = int(match.group(1)), match.group(2).upper()
        if letter in "MD":                            # Open Key 1d = C = Camelot 8B
            number, letter = (number + 6) % 12 + 1, "A" if letter == "M" else "B"
        pitch = (number * 7 + (4 if letter == "B" else 1)) % 12    # Camelot 8B = C, 8A = Am
        return (_MINOR_NAMES if letter == "A" else _MAJOR_NAMES)[pitch]
    match = _KEY_PATTERN.match(raw)
    if not match:
        return raw
    note, accidental, mode = match.groups()
    pitch = _NOTE_PITCH[note.upper()]
    accidental = (accidental or "").lower()
    if accidental in ("#", "♯", "is"):
        pitch += 1
    elif accidental in ("b", "♭", "es", "s"):
        pitch -= 1
    minor = (mode or "").lower() in ("m", "min", "minor", "moll")
    return (_MINOR_NAMES if minor else _MAJOR_NAMES)[pitch % 12]


def normalize_rating(value):
    """Beliebiger Wert -> ganze Zahl 0 bis RATING_MAX (Ungültiges wird 0)."""
    try:
        rating = int(round(float(value)))
    except (TypeError, ValueError, OverflowError):
        return 0
    return min(max(rating, 0), RATING_MAX)


def normalize_color(value):
    """Schlüssel einer Farbmarkierung (auch "Red", " red ") -> "red"; Unbekanntes wird ""."""
    key = str(value or "").strip().casefold()
    return key if key in COLOR_LABELS else ""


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

    @classmethod
    def from_dict(cls, data):
        known = {f.name for f in dataclasses.fields(cls)}
        return cls(**{k: v for k, v in data.items() if k in known})

    def to_dict(self):
        return dataclasses.asdict(self)


@dataclass
class Copy:
    format: str = "file"                 # Format = Quelle: vinyl, file, cd, cassette
    status: str = "owned"                # owned, sold, other (verschenkt, verloren …)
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

    @classmethod
    def from_dict(cls, data):
        known = {f.name for f in dataclasses.fields(cls)}
        return cls(**{k: v for k, v in data.items() if k in known})

    def to_dict(self):
        return dataclasses.asdict(self)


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
    origin = GObject.Property(type=str, default="")            # Ursprungspfad, falls beim Import kopiert
    bpm = GObject.Property(type=float, default=0.0)
    musical_key = GObject.Property(type=str, default="")       # Tonart
    itunes_id = GObject.Property(type=str, default="")         # Kennung in iTunes (Persistent ID)
    rekordbox_id = GObject.Property(type=str, default="")      # Kennung in Rekordbox (TrackID)

    # abgeleitet, nicht gespeichert (für Tabelle und Browser; update_summary() füllt sie)
    formats = GObject.Property(type=str, default="")           # Formate der Exemplare im Besitz
    label = GObject.Property(type=str, default="")             # vom ersten Exemplar
    catalog_number = GObject.Property(type=str, default="")
    date_purchased = GObject.Property(type=str, default="")
    date_released = GObject.Property(type=str, default="")
    position = GObject.Property(type=int, default=0)           # Position in der angezeigten Liste

    def __init__(self, track_id, **props):
        super().__init__()
        self.id = track_id
        self.copies = list(props.pop("copies", []))
        self.grid = props.pop("grid", None)            # Beat-Raster, siehe beatgrid.py
        self.cues = list(props.pop("cues", []))        # Cue-Punkte und Loops
        for name, value in props.items():
            setattr(self, name, value)
        self.update_summary()

    # ---------- Genres und Cover ----------
    def genre_list(self):
        return parse_genres(self.genre)

    def artist_list(self):
        """Einzelne Künstler ("Reemco Beekwilder; Tarkno"); leer, wenn nicht gepflegt."""
        return parse_genres(self.artists)

    def cover_path(self):
        """cover.png im Ordner der Audiodatei, sonst ""."""
        if not self.path:
            return ""
        candidate = os.path.join(os.path.dirname(self.path), "cover.png")
        return candidate if os.path.isfile(candidate) else ""

    def acquisition_dates(self):
        """Erwerbsdaten des Tracks: Kaufdatum jedes Exemplars im Besitz (bei File-Exemplaren ohne
        Kaufdatum das Hinzufügedatum). Gibt es keines, gilt das Hinzufügedatum des Tracks."""
        dates = []
        for copy in self.copies:
            if copy.status == "owned":
                date = copy.date_purchased or (self.date_added if copy.format == "file" else "")
                if date and date not in dates:
                    dates.append(date)
        if not dates and self.date_added:
            dates.append(self.date_added)
        return dates

    # ---------- Exemplare ----------
    def primary_copy(self):
        """Das erste Exemplar im Besitz, sonst das erste überhaupt."""
        for copy in self.copies:
            if copy.status == "owned":
                return copy
        return self.copies[0] if self.copies else None

    def has_owned_copy(self, fmt):
        return any(c.status == "owned" and c.format == fmt for c in self.copies)

    def has_gone_copy(self):
        return any(c.status != "owned" for c in self.copies)

    def update_summary(self):
        """Aktualisiert die abgeleiteten Eigenschaften nach Änderungen an den Exemplaren."""
        formats = []
        for copy in self.copies:
            if copy.status == "owned" and copy.format not in formats:
                formats.append(copy.format)
        if formats:
            self.formats = ", ".join(FORMAT_LABELS.get(f, f) for f in formats)
        else:
            self.formats = "(abgegeben)" if self.copies else ""

        primary = self.primary_copy()
        self.label = primary.label if primary else ""
        self.catalog_number = primary.catalog_number if primary else ""
        self.date_purchased = primary.date_purchased if primary else ""
        self.date_released = primary.date_released if primary else ""

    def apply_changes(self, changes):
        """Übernimmt Änderungen aus dem Editor.

        Gewöhnliche Schlüssel sind Eigenschaften des Tracks. "grid" und "cues" kommen aus dem
        Analysefenster (Raster bzw. Cue-Liste ersetzen). "copies" ersetzt die Liste der
        Exemplare. "primary_copy" (dict) ändert das erste Exemplar (und legt eines an, falls
        der Track noch keines hat).
        """
        changes = dict(changes)
        copies = changes.pop("copies", None)
        copy_changes = changes.pop("primary_copy", None)
        grid_given = "grid" in changes
        if grid_given:                                 # aus dem Analysefenster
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
            for name, value in copy_changes.items():
                setattr(copy, name, value)
        self.update_summary()