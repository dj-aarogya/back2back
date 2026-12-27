"""Inventar: alle Album-Exemplare der Mediathek als Liste (für die Source „Inventar“).

Ein physisches Exemplar (eine LP, eine CD …) steht als eigener Exemplar-Eintrag an jedem Track
des Albums. Eine Inventar-Zeile (Unit) fasst diese Einträge wieder zusammen:
- Album: Album-Interpret (sonst, ohne Albumnamen, der Interpret) und Albumname; ein Track ohne
  Album ist sein eigenes Album (wie bei den Album-Etiketten).
- Exemplar: Format, Status, Label und Katalognummer. Fehlt Label oder Katalognummer an einem Track,
  gehört er zu dem Exemplar, das sonst passt (wenn es nur eines ist). Das Erscheinungsdatum darf
  sich unterscheiden (Sampler, spätere Bonustracks); es trennt nur, wenn ein Track mehrere sonst
  gleiche Exemplare hat (zwei Pressungen). Ohne Unterschied gehören jeweils das erste, zweite … zusammen.

Standorte (Feld „Standort“ der Exemplare) sind die Listen unter „Inventar“ in der Seitenleiste:
Stapel, Kisten, Regale, Koffer … Zusätzlich zu den benutzten merkt sich die Einstellung
LOCATIONS_SETTING angelegte, noch leere Standorte.
"""
from dataclasses import dataclass, field

from models import FORMATS, GONE_STATUSES, split_amount

LOCATIONS_SETTING = "inventory_locations"

# Auswahl im Filter: (Schlüssel, Titel); "physical" = alles außer File
FORMAT_FILTERS = [("physical", "Physisch"), *FORMATS, ("all", "Alle Formate")]
STATUS_FILTERS = [("owned", "Im Besitz"), ("wanted", "Gesucht"), ("gone", "Abgegeben"),
                  ("all", "Alle")]
_FORMAT_ORDER = {k: i for i, (k, _l) in enumerate(FORMATS)}


# ---------- Alben ----------
def album_key(track):
    name = track.album or track.title or ""
    artist = track.album_artist or ("" if track.album else track.artist) or ""
    return artist.casefold(), name.casefold()


def album_groups(tracks):
    """{Albumschlüssel: [Tracks]} in Mediathek-Reihenfolge."""
    groups = {}
    for track in tracks:
        groups.setdefault(album_key(track), []).append(track)
    return groups


def album_title(tracks):
    """(Interpret, Album) zum Anzeigen."""
    first = tracks[0]
    artists = {t.artist.casefold() for t in tracks if t.artist}
    artist = first.album_artist or (first.artist if len(artists) <= 1 else "Various Artists")
    return artist, first.album or first.title or ""


@dataclass
class Unit:
    """Ein Album-Exemplar: je Track ein Exemplar-Eintrag (copies[i] gehört zu tracks[i])."""
    album: tuple                       # album_key
    artist: str                        # zum Anzeigen (album_title)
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
        return (self.format, *(str(self.value(n) or "").strip().casefold()
                               for n in ("label", "catalog_number", "date_released")))

    def sort_key(self):
        return (self.artist.casefold(), self.title.casefold(), _FORMAT_ORDER.get(self.format, 99),
                self.signature()[1:], self.status, self.index)


def _group_copies(entries):
    """Exemplare eines Albums mit gleichem Format und Status auf Album-Exemplare verteilen (Regeln siehe
    oben). entries: [(Track, Exemplar)]; Rückgabe: Liste solcher Listen, je Track höchstens ein Eintrag."""
    groups = []                                           # [Label, Kat.-Nr., Daten, Track-ids, [Nummer in entries]]

    def names(copy):
        return copy.label.strip().casefold(), copy.catalog_number.strip().casefold()

    def add(number, group=None):
        track, copy = entries[number]
        if group is None:
            group = [*names(copy), set(), set(), []]
            groups.append(group)
        group[0], group[1] = group[0] or names(copy)[0], group[1] or names(copy)[1]
        group[2].add(copy.date_released or "")
        group[3].add(id(track))
        group[4].append(number)

    by_names, count = {}, {}
    for number, (track, copy) in enumerate(entries):
        by_names.setdefault(names(copy), []).append(number)
    # Zuerst die mit den meisten Angaben, dann die mit Lücken
    for key in sorted(by_names, key=lambda k: -sum(map(bool, k))):
        count.clear()
        for number in by_names[key]:
            count[id(entries[number][0])] = count.get(id(entries[number][0]), 0) + 1
        # Tracks mit mehreren solchen Exemplaren zeigen, wie viele es gibt und welches Datum sie haben
        numbers = sorted(by_names[key], key=lambda n: -count[id(entries[n][0])])
        fitting = [g for g in groups if all(not a or not b or a == b for a, b in zip(key, g))]
        own = fitting if len(fitting) == 1 and not all(key) else []
        late = []
        for number in numbers:
            track, copy = entries[number]
            same = [g for g in own if id(track) not in g[3] and (copy.date_released or "") in g[2]]
            if same:
                add(number, same[0])
            elif count[id(track)] > sum(id(track) in g[3] for g in own) and len(own) < count[id(track)]:
                add(number)
                own.append(groups[-1])
            else:
                late.append(number)
        for number in late:                               # anderes oder kein Datum
            free = [g for g in own if id(entries[number][0]) not in g[3]]
            if free:
                add(number, free[0])
            else:
                add(number)
                own.append(groups[-1])
    groups.sort(key=lambda g: min(g[4]))
    return [[entries[n] for n in sorted(g[4])] for g in groups]


def build_units(tracks):
    """Alle Album-Exemplare der Tracks, sortiert nach Interpret, Album, Format."""
    units = []
    for akey, group in album_groups(tracks).items():
        artist, title = album_title(group)
        kinds = {}                                        # (Format, Status) -> [(Track, Exemplar)]
        for track in group:
            for copy in track.copies:
                kinds.setdefault((copy.format, copy.status), []).append((track, copy))
        for (_fmt, status), entries in kinds.items():
            for index, found in enumerate(_group_copies(entries)):
                units.append(Unit(akey, artist, title, status, [t for t, _c in found], [c for _t, c in found], index))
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
    """Für inventorydialogs.DisposeDialog / dispose_plan: [(Eintrag, Tracks, [Exemplare])].
    Ein schon eingetragener Verkaufswert bleibt der Wert der Zeile."""
    return [({"value": u.value("sale_value")}, u.tracks, [u.copies]) for u in units]


def dispose_plan(resolved, status, date, rest=None, note=""):
    """[(Exemplar, Werte für Copy.apply)] zum Abgeben. Zeilen mit eigenem Verkaufswert behalten
    ihn; rest (Betrag oder None) wird beim Verkauf auf die Album-Exemplare ohne Wert aufgeteilt.
    Der Wert eines Album-Exemplars steht an allen seinen Tracks. Der Standort wird geleert."""
    without = [unit for entry, _g, found in resolved if entry["value"] is None for unit in found]
    shares = dict(zip(map(id, without), split_amount(rest, len(without)))) \
        if rest is not None and status == "sold" else {}
    out = []
    for entry, _group, found in resolved:
        for unit in found:
            amount = entry["value"] if entry["value"] is not None else shares.get(id(unit))
            for copy in unit:
                change = {"status": status, "date_gone": date, "location": ""}
                if status == "sold" and amount is not None:
                    change["sale_value"] = amount
                if note:
                    change["note"] = f"{copy.note}; {note}" if copy.note else note
                out.append((copy, change))
    return out


# ---------- Standorte ----------
def location_key(name):
    return " ".join((name or "").split()).casefold()


def clean_location(name):
    return " ".join((name or "").split())


def locations(tracks, extra=()):
    """Alle Standorte: benutzte (an Exemplaren) und angelegte (extra), ohne Doppelte (Groß-/
    Kleinschreibung zählt nicht; es gilt die erste Schreibweise), alphabetisch."""
    found = {}
    for name in list(extra) + [c.location for t in tracks for c in t.copies]:
        name = clean_location(name)
        if name:
            found.setdefault(name.casefold(), name)
    return [found[k] for k in sorted(found)]


def at_location(unit, name):
    """Steht das Album-Exemplar an diesem Standort? name "" = ohne Standort. Bei uneinheitlichen
    Einträgen zählt jeder."""
    key = location_key(name)
    return any(location_key(c.location) == key for c in unit.copies)


def tracks_of(units):
    """Alle Tracks der Zeilen (ohne Doppelte, in Reihenfolge)."""
    out, seen = [], set()
    for unit in units:
        for track in unit.tracks:
            if id(track) not in seen:
                seen.add(id(track))
                out.append(track)
    return out
