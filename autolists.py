"""Datumsfunktionen und Aufbau der automatisch verwalteten Listen.

Ein Knoten wird als Spec(title, ids, children) beschrieben: children=None ist ein Leaf (Liste
von Track-IDs), sonst ein Ordner. SourceList baut daraus die Einträge der Seitenleiste.
"""
import datetime
import functools
from collections import namedtuple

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

THRESHOLD = 99                # mehr Tracks als das in einem Jahr: zusätzlich nach Monaten aufschlüsseln
SMALL_GENRE_MAX = 0           # > 0: Genres mit höchstens so vielen Favoriten werden eine einzelne Liste


def month_title(month):
    return f"{month:02d} {MONTHS[month - 1]}"


def _unique(ids):
    return list(dict.fromkeys(ids))


def time_nodes(rows, threshold=THRESHOLD):
    """Jahre (neueste zuerst) aus (Datumstext, track_id)-Paaren.

    Ein Jahr mit höchstens `threshold` Tracks ist eine einzelne Liste. Hat es mehr, wird es ein
    Ordner mit einer Liste je Monat (Tracks mit Jahr, aber ohne Monat: "Ohne Monat"). Tracks ohne
    gültiges Datum stehen am Ende in "Ohne Datum".
    """
    tree, rest = build_date_tree(rows)
    specs = []
    for year in sorted(tree, reverse=True):
        y = tree[year]
        months = {}
        for month, m in y["months"].items():
            months[month] = _unique(m["rest"] + [tid for ids in m["days"].values() for tid in ids])
        year_ids = _unique(y["rest"] + [tid for ids in months.values() for tid in ids])
        if len(year_ids) > threshold and months:
            children = [Spec(month_title(month), months[month])
                        for month in sorted(months, reverse=True)]
            if y["rest"]:
                children.append(Spec("Ohne Monat", y["rest"]))
            specs.append(Spec(str(year), [], children))
        else:
            specs.append(Spec(str(year), year_ids))
    if rest:
        specs.append(Spec("Ohne Datum", rest))
    return specs


def favorites_nodes(entries, threshold=THRESHOLD):
    """Inhalt des Ordners "Favoriten": die Unterordner "Datum" und "Genre".

    entries: Liste von (Daten, Genres, track_id) je favorisiertem Track. "Daten" sind seine
    Erwerbsdaten (ein Track mit Exemplaren aus verschiedenen Jahren steht in mehreren Jahren),
    "Genres" die Genres des Tracks (er steht unter jedem davon).
    Datum:  Jahre, bei mehr als `threshold` Tracks im Jahr mit Monaten (siehe time_nodes).
    Genre:  je Genre ein Ordner mit den Jahren darin; mit SMALL_GENRE_MAX > 0 werden kleine
            Genres zu einer einzelnen Liste zusammengefasst.
    Ohne Favoriten wird eine leere Liste zurückgegeben.
    """
    if not entries:
        return []
    date_rows = [(d, tid) for dates, _genres, tid in entries for d in (dates or [""])]
    datum = Spec("Datum", [], time_nodes(date_rows, threshold))

    by_genre = {}                  # kleingeschriebener Name -> [Anzeigename, [(Daten, track_id)]]
    for dates, genres, tid in entries:
        for genre in genres or [""]:
            found = by_genre.setdefault(genre.casefold(), [genre, []])    # "Rock" = "rock"
            found[1].append((dates, tid))
    genre_specs = []
    for key in sorted(by_genre, key=lambda k: (k == "", k)):             # ohne Genre zuletzt
        genre, items = by_genre[key]
        title = genre or "Ohne Genre"
        ids = _unique(tid for _dates, tid in items)
        if SMALL_GENRE_MAX and len(ids) <= SMALL_GENRE_MAX:
            genre_specs.append(Spec(title, ids))
        else:
            rows = [(d, tid) for dates, tid in items for d in (dates or [""])]
            genre_specs.append(Spec(title, [], time_nodes(rows, threshold)))
    return [datum, Spec("Genre", [], genre_specs)]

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
