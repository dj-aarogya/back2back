"""Inventar: alle Album-Exemplare der Mediathek als Liste (für die Source „Inventar“).

Ein physisches Exemplar steht als eigener Exemplar-Eintrag an jedem Track des Albums (siehe
collection.py). Eine Inventar-Zeile (Unit) fasst diese Einträge wieder zusammen: gleiches Album
(collection.album_key), gleiche collection.copy_signature (Format, Label, Kat.-Nr.,
Erscheinungsdatum) und gleicher Status. Hat ein Track mehrere gleiche Exemplare, gehören jeweils
das erste, zweite … zusammen (wie beim Stapel).
"""
from dataclasses import dataclass, field

import collection
from models import FORMATS, GONE_STATUSES

# Auswahl im Filter: (Schlüssel, Titel); "physical" = alles außer File
FORMAT_FILTERS = [("physical", "Physisch"), *FORMATS, ("all", "Alle Formate")]
STATUS_FILTERS = [("owned", "Im Besitz"), ("wanted", "Gesucht"), ("gone", "Abgegeben"),
                  ("all", "Alle")]
_FORMAT_ORDER = {k: i for i, (k, _l) in enumerate(FORMATS)}


@dataclass
class Unit:
    """Ein Album-Exemplar: je Track ein Exemplar-Eintrag (copies[i] gehört zu tracks[i])."""
    album: tuple                       # collection.album_key
    artist: str                        # zum Anzeigen (collection.album_title)
    title: str
    status: str
    tracks: list = field(default_factory=list)
    copies: list = field(default_factory=list)
    index: int = 0                     # das wievielte gleiche Exemplar (0 = erstes)

    @property
    def format(self):
        return self.copies[0].format

    def value(self, name):
        """Erster nicht leerer Wert eines Exemplar-Felds (alle Einträge sollten gleich sein)."""
        for copy in self.copies:
            value = getattr(copy, name)
            if value not in ("", None):
                return value
        return None

    def mixed(self, name):
        """Unterscheiden sich die Einträge in diesem Feld?"""
        return len({getattr(c, name) for c in self.copies}) > 1

    def signature(self):
        return collection.copy_signature(self.copies[0])

    def sort_key(self):
        return (self.artist.casefold(), self.title.casefold(), _FORMAT_ORDER.get(self.format, 99),
                self.signature()[1:], self.status, self.index)


def build_units(tracks):
    """Alle Album-Exemplare der Tracks, sortiert nach Interpret, Album, Format."""
    units = []
    for akey, group in collection.album_groups(tracks).items():
        artist, title = collection.album_title(group)
        found = {}                                        # (Signatur, Status, k) -> Unit
        for track in group:
            seen = {}
            for copy in track.copies:
                key = (collection.copy_signature(copy), copy.status)
                k = seen.get(key, 0)
                seen[key] = k + 1
                unit = found.get(key + (k,))
                if unit is None:
                    unit = found[key + (k,)] = Unit(akey, artist, title, copy.status, index=k)
                    units.append(unit)
                unit.tracks.append(track)
                unit.copies.append(copy)
    units.sort(key=Unit.sort_key)
    return units


def matches(unit, fmt="physical", status="owned", text=""):
    """Passt die Zeile zu den Filtern? text: alle Wörter in Interpret, Album, Label, Kat.-Nr.,
    Händler, Standort oder Notiz (ohne Groß-/Kleinschreibung)."""
    if fmt == "physical" and unit.format == "file" or fmt not in ("physical", "all") and unit.format != fmt:
        return False
    if status == "gone":
        if unit.status not in GONE_STATUSES:
            return False
    elif status != "all" and unit.status != status:
        return False
    words = text.casefold().split()
    if words:
        hay = " ".join([unit.artist, unit.title] + [str(unit.value(n) or "") for n in
                       ("label", "catalog_number", "merchant", "location", "note")]).casefold()
        return all(w in hay for w in words)
    return True


def totals(units):
    """(Album-Exemplare, Summe Kaufpreise, Summe Verkaufswerte) – je Album-Exemplar einmal."""
    price = sum(u.value("price") or 0 for u in units)
    sale = sum(u.value("sale_value") or 0 for u in units)
    return len(units), price, sale


def resolved(units):
    """Für collectionview.DisposeDialog / collection.dispose_plan: je Zeile ohne eigenen Wert."""
    return [({"value": None, "count": 1}, u.tracks, [u.copies]) for u in units]


def tracks_of(units):
    """Alle Tracks der Zeilen (ohne Doppelte, in Reihenfolge)."""
    out, seen = [], set()
    for unit in units:
        for track in unit.tracks:
            if id(track) not in seen:
                seen.add(id(track))
                out.append(track)
    return out
