"""Datumsfunktionen und Aufbau der automatisch verwalteten Listen.

Ein Knoten wird als Spec(title, ids, children) beschrieben: children=None ist ein Leaf (Liste
von Track-IDs), sonst ein Ordner. SourceList baut daraus die Einträge der Seitenleiste.
"""
import datetime
import functools
import re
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
