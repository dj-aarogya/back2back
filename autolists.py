"""Datumsfunktionen und Aufbau der automatisch verwalteten Listen.

Ein Knoten wird als Spec(title, ids, children) beschrieben: children=None ist ein Leaf (Liste
von Track-IDs), sonst ein Ordner. SourceList baut daraus die Einträge der Seitenleiste.
"""
import datetime
import functools
import re
from collections import namedtuple

from models import COLOR_ORDER, color_label

MONTHS = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli",
          "August", "September", "Oktober", "November", "Dezember"]


@functools.lru_cache(maxsize=8192)          # dieselben Daten kommen bei jedem Neuaufbau vor
def parse_date(text):
    """'YYYY', 'YYYY-MM' oder 'YYYY-MM-DD' -> (jahr, monat|None, tag|None), sonst None."""
    if not text:
        return None
    parts = text.strip().split("-")
    if not 1 <= len(parts) <= 3:
        return None
    if not all(p.isascii() and p.isdigit() for p in parts):
        return None
    if len(parts[0]) != 4 or any(len(p) > 2 for p in parts[1:]):
        return None
    nums = [int(p) for p in parts]
    year = nums[0]
    month = nums[1] if len(nums) > 1 else None
    day = nums[2] if len(nums) > 2 else None
    try:
        datetime.date(year, month or 1, day or 1)       # prüft Monat/Tag (inkl. Schaltjahr)
    except ValueError:
        return None
    return year, month, day


def format_date(date):
    """(jahr, monat|None, tag|None) -> 'YYYY', 'YYYY-MM' oder 'YYYY-MM-DD'."""
    year, month, day = date
    text = f"{year:04d}"
    if month:
        text += f"-{month:02d}"
        if day:
            text += f"-{day:02d}"
    return text


def normalize_date(text):
    """Kanonische Schreibweise (mit führenden Nullen) oder None, wenn ungültig."""
    date = parse_date(text)
    return format_date(date) if date else None


_MONTH_NAMES = {name: number for number, names in enumerate((
    "januar jänner jan january", "februar feb february", "märz maerz mär mrz mar march", "april apr", "mai may",
    "juni jun june", "juli jul july", "august aug", "september sept sep", "oktober okt oct october",
    "november nov", "dezember dez dec december"), 1) for name in names.split()}
_DAYS_AGO = {"heute": 0, "gestern": 1, "vorgestern": 2}


def read_date(text, today=None):
    """Von Hand eingetipptes Datum in kanonischer Schreibweise oder None, wenn es nicht eindeutig lesbar ist.

    Neben JJJJ, JJJJ-MM und JJJJ-MM-TT auch „5.11.2022“, „5.11.22“, „11/2022“, „Nov 2022“, „5. November 2022“,
    „20221105“, „heute“ und „gestern“. Der Tag steht vor dem Monat; „5.11.“ ohne Jahr meint das letzte Mal."""
    today = today or datetime.date.today()
    text = " ".join(text.casefold().split())
    if text in _DAYS_AGO:
        return (today - datetime.timedelta(days=_DAYS_AGO[text])).isoformat()
    if len(text) == 8 and text.isascii() and text.isdigit():
        return normalize_date(f"{text[:4]}-{text[4:6]}-{text[6:]}")

    month = None
    parts = []
    for part in re.findall(r"\d+|[^\W\d_]+|[^\s\w]+", text):
        if part.isascii() and part.isdigit():
            parts.append(part)
        elif part in _MONTH_NAMES and month is None:
            month = _MONTH_NAMES[part]
        elif part not in (".", "/", "-", ",", "'", "’", "–"):
            return None

    def full_year(part):
        if len(part) == 4:
            return int(part)
        if len(part) != 2:
            return None
        return int(part) + (2000 if int(part) <= today.year % 100 + 1 else 1900)

    day = None
    if parts and len(parts[0]) == 4:                                # Jahr zuerst: 2022/11/5, 2022 Nov 5
        year, rest = int(parts[0]), [int(p) for p in parts[1:]]
        rest = rest[:next((i for i, n in enumerate(rest) if n == 0), len(rest))]     # „2003-00-00“
        if month is None and rest:
            month = rest.pop(0)
        day = rest.pop(0) if rest else None
        if rest:
            return None
    elif month is not None and len(parts) == 1:                     # Nov 2022, Nov 22
        year = full_year(parts[0])
    elif month is not None and len(parts) == 2:                     # 5. Nov 2022
        day, year = int(parts[0]), full_year(parts[1])
    elif month is None and len(parts) == 3 and not (len(parts[2]) == 2 and "-" in text):    # 22-11-05: unklar
        day, month, year = int(parts[0]), int(parts[1]), full_year(parts[2])
    elif month is None and len(parts) == 2 and len(parts[1]) == 4:  # 11/2022
        month, year = int(parts[0]), int(parts[1])
    elif month is None and len(parts) == 2 and "." in text:         # 5.11. (ohne Jahr)
        day, month, year = int(parts[0]), int(parts[1]), today.year
        if (month, day) > (today.month, today.day):
            year -= 1
    elif month is None and len(parts) == 1 and len(parts[0]) == 2:  # 98
        year = full_year(parts[0])
    else:
        return None
    if year is None or day == 0 or month == 0:
        return None
    return normalize_date("-".join(str(n) for n in (year, month, day) if n is not None))


def build_date_tree(rows):
    """Gruppiert (Datumstext, track_id)-Paare nach Jahr/Monat/Tag.

    Gibt (tree, rest) zurück. rest: IDs ohne gültiges Datum.
    tree: {jahr: {"rest": [IDs ohne Monat],
                  "months": {monat: {"rest": [IDs ohne Tag], "days": {tag: [IDs]}}}}}
    Jede ID kommt pro Leaf höchstens einmal vor.
    """
    tree, rest = {}, []

    def add(ids, tid):
        if tid not in ids:
            ids.append(tid)

    for date_text, tid in rows:
        date = parse_date(date_text)
        if date is None:
            add(rest, tid)
            continue
        year, month, day = date
        y = tree.setdefault(year, {"rest": [], "months": {}})
        if month is None:
            add(y["rest"], tid)
            continue
        m = y["months"].setdefault(month, {"rest": [], "days": {}})
        if day is None:
            add(m["rest"], tid)
        else:
            add(m["days"].setdefault(day, []), tid)
    return tree, rest


# ---------- Automatisch verwaltete Listen ----------
Spec = namedtuple("Spec", "title ids children", defaults=(None,))

THRESHOLD = 99                # Listen mit mehr Tracks werden weiter aufgeteilt (Vorgabe für LIMIT_SETTING)
LIMIT_SETTING = "split_length"
LIMIT_RANGE = (10, 5000)
SHARED_MIN = 2                # so viele gemeinsame Tracks braucht ein weiteres Genre für eine eigene Liste


def limit_of(settings):
    """So viele Tracks darf eine Liste haben, bevor sie aufgeteilt wird."""
    value = settings.get(LIMIT_SETTING)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value:
        return THRESHOLD
    return int(min(max(value, LIMIT_RANGE[0]), LIMIT_RANGE[1]))


def month_title(month):
    return f"{month:02d} {MONTHS[month - 1]}"


def _unique(ids):
    return list(dict.fromkeys(ids))


def time_nodes(rows, no_date="Ohne Datum", split=True, limit=THRESHOLD):
    """Jahre (neueste zuerst) aus (Datumstext, track_id)-Paaren.

    split: Ein Jahr mit mehr als limit Tracks wird ein Ordner mit einer Liste je Monat (Tracks mit Jahr, aber
    ohne Monat: "Ohne Monat"). Tracks ohne gültiges Datum stehen am Ende in der Liste no_date.
    """
    tree, rest = build_date_tree(rows)
    specs = []
    for year in sorted(tree, reverse=True):
        y = tree[year]
        months = {month: _unique(m["rest"] + [tid for ids in m["days"].values() for tid in ids])
                  for month, m in y["months"].items()}
        year_ids = _unique(y["rest"] + [tid for ids in months.values() for tid in ids])
        children = [Spec(month_title(month), months[month]) for month in sorted(months, reverse=True)]
        if children and y["rest"]:
            children.append(Spec("Ohne Monat", y["rest"]))
        if split and len(year_ids) > limit and len(children) > 1:
            specs.append(Spec(str(year), [], children))
        else:
            specs.append(Spec(str(year), year_ids))
    if rest:
        specs.append(Spec(no_date, rest))
    return specs


def _split_long(title, rows, limit):
    """Eine Liste; mit mehr als limit Tracks ein Ordner mit Jahren (darin evtl. Monaten). Eine Stufe mit nur
    einem Eintrag entfällt."""
    ids = _unique(tid for _date, tid in rows)
    if len(ids) > limit:
        nodes = time_nodes(rows, limit=limit)
        if len(nodes) == 1:
            nodes = nodes[0].children or []
        if nodes:
            return Spec(title, [], nodes)
    return Spec(title, ids)


def _split_genre(title, tracks, limit):
    """Ein Genre; mit mehr als limit Tracks ein Ordner mit den Genres, die diese Tracks außerdem haben (alphabetisch).

    Ein Track steht unter jedem seiner Genres. Genres mit weniger als SHARED_MIN Tracks stehen zusammen in „Weitere
    Genres“ (ein einziges davon unter seinem Namen), Tracks ohne anderes Genre in „Nur …“. Nach Jahren wird hier nicht
    geteilt."""
    tracks = {track.id: track for track in tracks}              # bei Formaten je Exemplar ein Eintrag
    whole = Spec(title, list(tracks))
    if len(tracks) <= limit:
        return whole
    shared, only = {}, []                                       # Genre klein geschrieben -> (Titel, IDs)
    for tid, track in tracks.items():
        others = [g for g in track.genre_list() if g.casefold() != title.casefold()]
        for genre in others:
            shared.setdefault(genre.casefold(), (genre, []))[1].append(tid)
        if not others:
            only.append(tid)
    rare = [key for key, (_name, ids) in shared.items() if len(ids) < SHARED_MIN]
    if len(rare) == 1:
        rare = []
    nodes = [Spec(*shared[key]) for key in sorted(shared) if key not in rare]
    if rare:
        nodes.append(Spec("Weitere Genres", _unique(tid for key in rare for tid in shared[key][1])))
    if only:
        nodes.append(Spec(f"Nur {title}", only))
    return Spec(title, [], nodes) if len(nodes) > 1 else whole


# ---------- Unterteilung der Sources (einstellbar) ----------
GROUPS_SETTING = "source_groups"        # {Source: [Unterteilungen]}; fehlt eine Source, gilt DEFAULT_GROUPS
DATE, GENRE, RELEASED = "date", "genre", "released"
SPLIT = "split"                         # lange Listen weiter aufteilen (siehe limit_of)
# (Schlüssel, Titel, Liste der Tracks ohne Angabe)
GROUPINGS = (
    (DATE, "Datum", ""),
    (GENRE, "Genre", "Ohne Genre"),
    (RELEASED, "Erscheinungsjahr", "Ohne Erscheinungsjahr"),
    ("rating", "Bewertung", "Ohne Bewertung"),
    ("color", "Farbe", "Ohne Farbe"),
)
GROUP_KEYS = (*(key for key, _title, _empty in GROUPINGS), SPLIT)
FORMAT_SOURCES = ("vinyl", "cd", "cassette", "file")
GROUPED_SOURCES = ("library", "vinyl", "file", "cd", "cassette", "favorites")     # wie in der Seitenleiste
DEFAULT_GROUPS = {"favorites": (GENRE, SPLIT)}                                    # alle anderen: nach Datum
# So waren die Favoriten, bevor es die Einstellung gab; gilt für Mediatheken von damals weiter
OLD_GROUPS = {"favorites": [DATE, GENRE, SPLIT]}


def groups_of(settings, source):
    """Die Unterteilungen einer Source (Schlüssel in fester Reihenfolge, zuletzt evtl. SPLIT)."""
    saved = settings.get(GROUPS_SETTING)
    chosen = saved.get(source) if isinstance(saved, dict) else None
    if not isinstance(chosen, (list, tuple)):
        chosen = DEFAULT_GROUPS.get(source, (DATE, SPLIT))
    return tuple(key for key in GROUP_KEYS if key in chosen)


Entry = namedtuple("Entry", "track dates")      # dates: Datumstexte des Kaufs bzw. Hinzufügens


def _release_date(track):
    """Erscheinungsdatum als lesbarer Text, sonst ""."""
    text = track.date_released or ""
    return next((t for t in (text, text[:4]) if parse_date(t)), "")


def _group_values(kind, track):
    """[(Sortierwert, Titel)] eines Tracks; leer = ohne Angabe."""
    if kind == GENRE:
        return [(genre.casefold(), genre) for genre in track.genre_list()]     # "Rock" = "rock"
    if kind == RELEASED:
        date = parse_date(_release_date(track))
        return [(-(date[0] // 10), f"{date[0] // 10 * 10}er")] if date else []
    if kind == "rating":
        stars = track.rating
        return [(-stars, f"{stars} Stern{'' if stars == 1 else 'e'}")] if stars else []
    name = color_label(track.color) if track.color else ""
    return [(COLOR_ORDER.get(track.color, len(COLOR_ORDER)), name)] if name else []


def source_nodes(source, entries, groups, limit=THRESHOLD):
    """Die Listen unter einer Source. entries: Entry je Track (bei Formaten je Exemplar); groups: siehe groups_of.

    Eine Unterteilung steht direkt unter der Source, mehrere bekommen je einen Ordner. Ein Track mit mehreren
    Genres oder Daten steht in mehreren Listen; Tracks ohne Angabe in der letzten („Ohne Genre“). Mit SPLIT werden
    Listen mit mehr als limit Tracks aufgeteilt: Genres nach ihren weiteren Genres, Jahrzehnte nach Jahren des
    Erscheinens, Bewertung und Farbe nach Jahren wie „Datum“."""
    if not entries:
        return []
    split = SPLIT in groups
    parts = []
    for kind, title, empty in GROUPINGS:
        if kind not in groups:
            continue
        if kind == DATE:
            no_date = "Ohne Kaufdatum" if source in FORMAT_SOURCES and source != "file" else "Ohne Datum"
            parts.append((title, time_nodes([(date, e.track.id) for e in entries for date in (e.dates or [""])],
                                            no_date, split, limit)))
            continue
        if kind == GENRE:
            by_genre, missing = {}, []                          # Genre klein geschrieben -> (Titel, Tracks)
            for track, _dates in entries:
                values = _group_values(kind, track)
                for order, name in values:
                    by_genre.setdefault(order, (name, []))[1].append(track)
                if not values:
                    missing.append(track.id)
            nodes = [_split_genre(name, tracks, limit if split else len(entries))
                     for _order, (name, tracks) in sorted(by_genre.items())]
            parts.append((title, nodes + ([Spec(empty, _unique(missing))] if missing else [])))
            continue
        found, missing = {}, []                                 # Sortierwert -> [Titel, Zeilen]
        for track, dates in entries:
            rows = [(date, track.id) for date in ([_release_date(track)] if kind == RELEASED else dates or [""])]
            values = _group_values(kind, track)
            for order, name in values:
                found.setdefault(order, [name, []])[1].extend(rows)
            if not values:
                missing.extend(rows)
        lists = [found[order] for order in sorted(found)] + ([[empty, missing]] if missing else [])
        parts.append((title, [_split_long(name, rows, limit) if split else Spec(name, _unique(tid for _d, tid in rows))
                              for name, rows in lists]))
    if len(parts) == 1:
        return parts[0][1]
    return [Spec(title, [], nodes) for title, nodes in parts]


def node_paths(specs, start=()):
    """Die Titel-Pfade aller Einträge (Ordner und Listen)."""
    for spec in specs:
        path = start + (spec.title,)
        yield path
        yield from node_paths(spec.children or (), path)


def tag_nodes(entries):
    """Inhalt des Ordners "Tags" unter "Mediathek": je Tag eine Liste, alphabetisch.

    entries: Liste von (Tags, track_id). Groß-/Kleinschreibung zählt nicht ("Warm-up" = "warm-up");
    angezeigt wird die Schreibweise des ersten Vorkommens. Ohne Tags: leere Liste."""
    by_tag = {}
    for tags, tid in entries:
        for tag in tags:
            found = by_tag.setdefault(tag.casefold(), [tag, []])
            found[1].append(tid)
    return [Spec(by_tag[k][0], _unique(by_tag[k][1])) for k in sorted(by_tag)]
