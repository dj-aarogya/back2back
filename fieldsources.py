"""Quellen je Feld: Welche Quelle hat bei welchem Attribut Vorrang? (ohne GTK; Seite in sourcespage.py)

Für jedes Attribut eines Tracks und jedes Attribut der Exemplare gibt es eine Hauptquelle. Bei den
Exemplaren getrennt nach „physical“ (Vinyl, CD, Kassette) und „file“. Es gilt:
    Hauptquelle       überschreibt den Wert der Mediathek
    andere Quellen    füllen nur, was hier leer ist
    OURS (Back2Back)  keine Quelle überschreibt; alle füllen nur Lücken
    Ausnahme          diese Quelle liefert das Attribut gar nicht
Leere Werte einer Quelle löschen nie etwas.

Von Hand geänderte Werte bleiben auch gegen die Hauptquelle bestehen, bis diese ihren Wert selbst
ändert. Dafür merkt sich jeder Track (Track.seen), auf welchen Wert er sich mit der Hauptquelle
zuletzt geeinigt hat: {Quelle: {Schlüssel: Kurzform des Werts}}, bei Exemplaren mit deren Kennung
im Schlüssel („2.label“).

Beim Abgleich in beide Richtungen (Mixxx, Traktor, Navidrome) geht eine Änderung auf nur einer
Seite immer hinüber; die Hauptquelle entscheidet, wenn beide geändert haben.

Einstellungen: SETTING {Attribut: Quelle} („rating“, „physical.label“, „file.label“ …) und
IGNORE_SETTING {Quelle: [Attribute]}. Fehlt SETTING, wird beides aus den früheren Einstellungen je
Quelle („Ignorieren / Leere füllen / Ersetzen“) abgeleitet, siehe derive().
"""
import hashlib
import json

import externalsync as ex
from merge3 import MISSING

SETTING = "field_sources"
IGNORE_SETTING = "field_ignore"
CONFLICT_SETTING = "field_sources_conflicts" # {Attribut: [Quellen]}: aus derive(), noch nicht bestätigt
BACKUP_SETTING = "field_sources_backup"      # Sicherung vor dem ersten gemerkten Stand ist gemacht
OURS = "ours"
FILE_TAGS = "filetags"
DISCOGS = "discogs"
SOURCES = ("rekordbox", "traktor", "mixxx", "itunes", "navidrome", DISCOGS, FILE_TAGS)
TITLES = {OURS: "Back2Back", "rekordbox": "Rekordbox", "traktor": "Traktor", "mixxx": "Mixxx",
          "itunes": "iTunes", "navidrome": "Navidrome", DISCOGS: "Discogs", FILE_TAGS: "Datei-Tags"}
PHYSICAL, FILE = "physical", "file"
COPY_GROUPS = ((PHYSICAL, "Vinyl / CD / Kassette"), (FILE, "Datei"))

# Seite „Quellen“: Gruppen wie im Track-Editor
TRACK_GROUPS = (
    ("Angaben zum Track", (
        ("title", "Titel"), ("artist", "Artist"), ("album_artist", "Album-Interpret"),
        ("artists", "Künstler (einzeln)"), ("album", "Album"),
        ("genre", "Genre"), ("number", "Track-Nr."), ("disc", "Disc-Nr."), ("compilation", "Compilation"),
        ("year", "Erscheinungsjahr"), ("isrc", "ISRC"), ("comment", "Kommentar"))),
    ("Einordnung", (
        ("rating", "Bewertung"), ("color", "Farbe"), ("favorite", "Favorit"), ("tags", "Tags"))),
    ("DJ-Daten", (
        ("dj", "BPM, Raster und Cues"), ("musical_key", "Tonart"))),
)
COPY_ROW_GROUPS = (
    ("Ausgabe", (
        ("label", "Label"), ("catalog_number", "Katalognummer"), ("date_released", "Erschienen (Ausgabe)"))),
    ("Kauf", (
        ("date_purchased", "Kaufdatum"), ("merchant", "Händler"))),
    ("Zustand und Standort", (
        ("media_condition", "Zustand Tonträger"), ("sleeve_condition", "Zustand Hülle"),
        ("location", "Standort"), ("note", "Notiz"))),
)
COPY_ROWS = tuple(row for _t, rows in COPY_ROW_GROUPS for row in rows)
COPY_FIELDS = tuple(name for name, _l in COPY_ROWS)
TRACK_FIELDS = tuple(name for _t, rows in TRACK_GROUPS for name, _l in rows)
ALL_FIELDS = TRACK_FIELDS + tuple(f"{group}.{name}" for group, _t in COPY_GROUPS for name in COPY_FIELDS)
LABELS = {name: label for _t, rows in TRACK_GROUPS for name, label in rows}
LABELS.update({f"{group}.{name}": f"{label} ({title})" for group, title in COPY_GROUPS
               for name, label in COPY_ROWS})
DJ_PARTS = (("tempo", "BPM und Raster"), ("cues", "Cues und Loops"))   # Ausnahmen innerhalb von „dj“

_FIELDS = {"itunes": ex.TAG_FIELDS, "rekordbox": ex.REKORDBOX_FIELDS, "traktor": ex.TRAKTOR_FIELDS,
           DISCOGS: ex.DISCOGS_FIELDS, FILE_TAGS: ex.FILE_TAG_FIELDS}
# Was jede Quelle liefern kann (Exemplar-Felder ohne Gruppe)
PROVIDES = {source: {name for name, _l, _t in fields} for source, fields in _FIELDS.items()}
for _source in ("rekordbox", "traktor"):
    PROVIDES[_source] |= {"dj", "musical_key"}
PROVIDES[FILE_TAGS].add("musical_key")
PROVIDES["mixxx"] = {"dj", "musical_key", "rating", "color"}
PROVIDES["navidrome"] = {"favorite", "rating"}
# Felder des Abgleichs in beide Richtungen (mixxxsync/traktorsync) -> Attribut
TWO_WAY = {"tempo": "dj", "cues": "dj", "key": "musical_key", "rating": "rating", "color": "color"}


def copy_group(fmt):
    return FILE if fmt == "file" else PHYSICAL


def base_name(field):
    """„physical.label“ -> „label“."""
    return field.rsplit(".", 1)[-1]


def provides(source, field):
    if source == DISCOGS and field.startswith(FILE + "."):       # Discogs kennt nur Tonträger
        return False
    return base_name(field) in PROVIDES.get(source, ())


def used_sources(settings):
    parts = settings.get("used_parts")
    return [s for s in SOURCES if not isinstance(parts, list) or s in parts or s in (DISCOGS, FILE_TAGS)]


# ---------- Tabelle ----------
def _clean(table):
    table = table if isinstance(table, dict) else {}
    return {f: table[f] if provides(table.get(f), f) else OURS for f in ALL_FIELDS}


def _clean_ignore(ignore):
    ignore = ignore if isinstance(ignore, dict) else {}
    return {s: {str(n) for n in names} for s, names in ignore.items()
            if s in SOURCES and isinstance(names, (list, tuple, set)) and names}


def load(settings):
    """({Attribut: Hauptquelle}, {Quelle: Ausnahmen}, {Attribut: [Quellen]} mit Widersprüchen)."""
    if isinstance(settings.get(SETTING), dict):
        conflicts = settings.get(CONFLICT_SETTING)
        return _clean(settings[SETTING]), _clean_ignore(settings.get(IGNORE_SETTING)), {
            f: [s for s in names if s in SOURCES]
            for f, names in (conflicts.items() if isinstance(conflicts, dict) else ()) if f in LABELS}
    return derive(settings)


def freeze(settings):
    """Beim Programmstart: Wurde schon mit einer Quelle abgeglichen, die abgeleitete Tabelle festhalten.
    Sonst könnte sie mit jedem Abgleich und jeder neuen Quelle wechseln. Gibt die Widersprüche
    zurück, wenn dabei welche auffielen, und None, wenn nichts festzuhalten war."""
    if isinstance(settings.get(SETTING), dict) or not _known(settings):
        return None
    table, ignore, conflicts = derive(settings)
    settings.update(dump(table, ignore))
    settings[CONFLICT_SETTING] = conflicts
    return conflicts


def dump(table, ignore):
    """Die Werte für die Einstellungen."""
    return {SETTING: dict(table), IGNORE_SETTING: {s: sorted(n) for s, n in ignore.items() if n},
            CONFLICT_SETTING: {}}


def _saved(settings, key):
    value = settings.get(key)
    return value if isinstance(value, dict) else {}


_FILES = {"rekordbox": ("rekordbox_xml", "rekordbox_xml_mtime"), "traktor": ("traktor_nml", "traktor_nml_mtime"),
          "itunes": ("itunes_xml", "itunes_xml_mtime")}
_DEFAULTS = {"itunes": ex.DEFAULT_MODES, "rekordbox": ex.REKORDBOX_DEFAULT_MODES,
             "traktor": ex.TRAKTOR_DEFAULT_MODES}


def _known(settings):
    """Genutzte Quellen, mit denen schon abgeglichen wurde."""
    return [s for s in used_sources(settings)
            if (s in _FILES and settings.get(_FILES[s][0])) or s == "mixxx" and _saved(settings, "sync_mixxx")
            or s == "traktor" and _saved(settings, "sync_traktor_both")]


def derive(settings):
    """Tabelle, Ausnahmen und Widersprüche aus den früheren Einstellungen je Quelle: „Ersetzen“ macht
    die Quelle zur Hauptquelle, „Ignorieren“ zur Ausnahme. Hatten mehrere Vorrang, gewann bisher die
    zuletzt abgeglichene; die mit dem neuesten Stand steht deshalb vorn. Es zählen nur Quellen,
    mit denen schon abgeglichen wurde (gibt es keine: alle genutzten)."""
    candidates, ignore = {}, {}

    def wants(source, name):
        for field in ([name] if name not in COPY_FIELDS else [f"{g}.{name}" for g, _t in COPY_GROUPS]):
            candidates.setdefault(field, []).append(source)

    for source in _DEFAULTS:
        fields = _FIELDS[source]
        modes = {**_DEFAULTS[source], **_saved(settings, f"sync_{source}_modes")}
        for name, _label, _target in fields:
            if modes.get(name) == "off":
                ignore.setdefault(source, set()).add(name)
            elif modes.get(name) == "replace" and name != "copies":
                wants(source, name)
        if source == "itunes":
            continue
        checks = _saved(settings, f"sync_{source}")
        if checks.get("key", True):
            wants(source, "musical_key")
        else:
            ignore.setdefault(source, set()).add("musical_key")
        if not checks.get("bpm", True) or not checks.get("grid", True):
            ignore.setdefault(source, set()).add("tempo")
        if not checks.get("cues", True):
            ignore.setdefault(source, set()).add("cues")
        if checks.get("replace", False) and (checks.get("grid", True) or checks.get("cues", True)):
            wants(source, "dj")
    two_way = {"mixxx": _saved(settings, "sync_mixxx"), "traktor": _saved(settings, "sync_traktor_both")}
    for source, saved in two_way.items():
        if saved.get("prefer") == "theirs":
            for name in dict.fromkeys(TWO_WAY[f] for f in saved.get("fields", TWO_WAY) if f in TWO_WAY):
                if source not in candidates.get(name, ()):
                    wants(source, name)

    def stamp(source):
        try:
            return float(settings.get(_FILES[source][1]) or 0) if source in _FILES else 0.0
        except (TypeError, ValueError):
            return 0.0
    used = used_sources(settings)
    known = _known(settings)
    table, conflicts = {f: OURS for f in ALL_FIELDS}, {}
    for field, sources in candidates.items():
        chosen = sorted((s for s in sources if s in (known or used)),
                        key=lambda s: (-stamp(s), SOURCES.index(s)))
        if chosen:
            table[field] = chosen[0]
            if known and len(chosen) > 1:
                conflicts[field] = chosen
    return table, ignore, conflicts


def only(source):
    """Die Tabelle mit einer Hauptquelle für alles, was sie liefert (OURS: keine)."""
    return {f: source if provides(source, f) else OURS for f in ALL_FIELDS}


class Policy:
    """Die Regeln einer Quelle für einen Abgleich (für externalsync.plan_…)."""

    def __init__(self, settings, source):
        self.source = source
        self.table, ignore, _conflicts = load(settings or {})
        self._ignored = ignore.get(source, set())

    def primary(self, name, copy=None):
        """Hat die Quelle bei diesem Attribut Vorrang? (copy: beim Exemplar)"""
        field = name if copy is None else f"{copy_group(copy.format)}.{name}"
        return self.table.get(field, OURS) == self.source

    def ignored(self, name):
        return name in self._ignored

    def ignored_names(self):
        return set(self._ignored)

    @property
    def exact_genres(self):
        """Kennt die Quelle alle Genres eines Tracks (Datei-Tags) oder nur eines (die anderen)?"""
        return self.source == FILE_TAGS

    def labels(self):
        """Beschriftungen der Attribute, bei denen die Quelle Vorrang hat."""
        return [LABELS[f] for f in ALL_FIELDS if self.table[f] == self.source]

    # Für externalsync, das dieses Modul nicht importiert (es liefert ihm die Feldlisten)
    @staticmethod
    def copy_group(fmt):
        return copy_group(fmt)

    @staticmethod
    def fingerprint(name, value):
        return fingerprint(name, value)

    @staticmethod
    def decide(*args):
        return decide(*args)

    def seen(self, track, name, copy=None):
        return seen(track, self.source, name, copy)

    def remember(self, track, name, mark, copy=None):
        remember(track, self.source, name, mark, copy)


def two_way_prefer(settings, source, fields):
    """{Feld von mixxxsync: "ours"/"theirs"}: wer bei Änderungen auf beiden Seiten gewinnt."""
    policy = Policy(settings, source)
    return {f: "theirs" if policy.primary(TWO_WAY.get(f, f)) else "ours" for f in fields}


# ---------- Gemerkter Stand ----------
def fingerprint(name, value):
    """Kurzform eines Werts; was externalsync.differs() gleich findet, ergibt dieselbe."""
    if name in ex.BOOL_FIELDS:
        value = bool(value)
    elif name in ex.INT_FIELDS:
        value = int(value or 0)
    elif name in ("tempo", "cues"):
        value = json.dumps(value, sort_keys=True)
    else:
        value = str(value or "").strip()
        if name == "year":
            value = value[:4]
        elif name in ("genre", "artists", "tags"):
            value = ";".join(sorted(t.casefold() for t in ex.parse_genres(value)))
    return hashlib.blake2b(str(value).encode("utf-8", "replace"), digest_size=4).hexdigest()


def seen(track, source, name, copy=None):
    """Kurzform des Werts, auf den sich Track und Quelle zuletzt geeinigt haben, sonst MISSING."""
    if copy is not None:
        if not copy.uid:
            return MISSING
        name = f"{copy.uid}.{name}"
    return track.seen.get(source, {}).get(name, MISSING)


def remember(track, source, name, mark, copy=None):
    if copy is not None:
        name = f"{track.copy_uid(copy)}.{name}"
    track.seen.setdefault(source, {})[name] = mark


def decide(same, have, offered, mark, before, primary):
    """Was mit einem Feld geschieht:
        "same"   beide gleich
        "take"   übernehmen
        "hand"   Hauptquelle unverändert, hier geändert: von Hand geändert, bleibt
        "other"  andere Quelle hat Vorrang oder es wird hier gepflegt, bleibt
        None     die Quelle hat nichts
    same: gleich? have/offered: gibt es hier/dort einen Wert? mark/before: Kurzform jetzt/beim
    letzten Mal (oder MISSING)."""
    if not offered:
        return None
    if same:
        return "same"
    if primary:
        return "hand" if before == mark else "take"
    return "other" if have else "take"


def forget_changed(tracks, old, new):
    """Wechselt die Hauptquelle eines Attributs, zählt der frühere Stand mit der neuen nicht mehr
    (sonst sähen die Werte der alten Hauptquelle wie Änderungen von Hand aus). old/new: Tabellen."""
    changed = {}
    for field, source in new.items():
        if source != OURS and old.get(field, OURS) != source:
            changed.setdefault(source, set()).add(field)
    if not changed:
        return False
    found = False
    for track in tracks:
        for source, fields in changed.items():
            marks = track.seen.get(source)
            if not marks:
                continue
            groups = {c.uid: copy_group(c.format) for c in track.copies if c.uid}
            for key in list(marks):
                uid, _dot, name = key.rpartition(".")
                field = f"{groups.get(uid, PHYSICAL)}.{name}" if uid else \
                    "dj" if key in ("tempo", "cues") else key
                if field in fields:
                    del marks[key]
                    found = True
            if not marks:
                del track.seen[source]
    return found
