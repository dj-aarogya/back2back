"""Discogs: die eigene Sammlung aus dem CSV-Export übernehmen (ohne GTK; Fenster in discogsdialog.py).

Eine Zeile der CSV ist eine Platte, kein Track. Zugeordnet wird sie deshalb den Album-Exemplaren des
Inventars (inventory.Unit), und zwar nacheinander nach:
    1. Discogs-Kennung (release_id), wenn sie von einem früheren Mal am Exemplar steht
    2. Katalognummer, wenn dazu Interpret, Titel oder Label passt
    3. Interpret und Titel, solange die Katalognummern sich nicht widersprechen
Eine Single ohne Albumnamen in der Mediathek („Gut Man Cometh“ und „Destroyer“ als einzelne Tracks)
passt zum Titel „Gut Man Cometh / Destroyer“. Ist offen, welches Exemplar gemeint ist, ändert sich nichts.

Es geht nur in eine Richtung und nur um Exemplare im Besitz: Der Status ändert sich nie, und unbekannte
Platten werden nur aufgelistet. Eine von Hand festgelegte Ausgabe (Copy.discogs_fixed) gilt immer. Was überschrieben und was nur ergänzt wird, regelt fieldsources.py.
"""
import csv
import re
import unicodedata
import urllib.parse
from dataclasses import dataclass, field

import externalsync as ex
import inventory
from models import GONE_STATUSES, Copy

SOURCE = "discogs"
PATH_SETTING = "discogs_csv"
CREATE_SETTING = "sync_discogs_create"

_COLUMNS = {"Catalog#": "catalog_number", "Artist": "artist", "Title": "title", "Label": "label",
            "Format": "format", "Released": "date_released", "release_id": "release_id",
            "CollectionFolder": "location", "Collection Media Condition": "media_condition",
            "Collection Sleeve Condition": "sleeve_condition", "Collection Notes": "note"}
_REQUIRED = ("Artist", "Title", "release_id")
_NO_FOLDER = ("uncategorized", "all")               # Ordner, die Discogs selbst anlegt
_VARIOUS = ("various", "variousartists", "va")
FIELDS = tuple(name for name, _label, _target in ex.DISCOGS_FIELDS)


@dataclass
class Release:
    """Eine Zeile der CSV."""
    row: int
    release_id: str
    artist: str = ""
    title: str = ""
    label: str = ""
    catalog_number: str = ""
    catalogs: set = field(default_factory=set)      # alle Katalognummern der Zeile, vereinheitlicht
    format: str = ""                                # wie in der CSV
    formats: tuple = ()                             # Schlüssel wie models.FORMATS; leer = unbekannt
    date_released: str = ""
    media_condition: str = ""
    sleeve_condition: str = ""
    location: str = ""
    note: str = ""

    def __str__(self):
        extra = ", ".join(x for x in (self.format, self.catalog_number, self.date_released) if x)
        return f"{self.artist} - {self.title}" + (f"  ({extra})" if extra else "")


# ---------- Links ----------
def page_url(release_id):
    return f"https://www.discogs.com/release/{release_id}"


def search_url(text):
    return "https://www.discogs.com/search/?" + urllib.parse.urlencode({"q": text, "type": "release"})


def parse_id(text):
    """Kennung der Ausgabe aus einem Link, „r249504“, „[r249504]“ oder der Nummer; "" wenn nichts passt."""
    text = text.strip()
    found = re.search(r"discogs\.com/(?:.*/)?release/(\d+)", text) or re.fullmatch(r"\[?r?(\d+)\]?", text)
    return found.group(1).lstrip("0") if found else ""


def link_ids(tracks):
    """Die Ausgaben der Exemplare dieser Tracks, ohne Doppelte, Exemplare im Besitz zuerst."""
    copies = sorted((c for t in tracks for c in t.copies if c.discogs_id), key=lambda c: c.status != "owned")
    return list(dict.fromkeys(c.discogs_id for c in copies))


def link(copies, release_id, fixed, clear_positions=False):
    """Ausgabe an allen Einträgen eines Album-Exemplars festlegen. fixed=False: der Abgleich darf sie bestimmen."""
    for copy in copies:
        copy.discogs_id, copy.discogs_fixed = release_id, fixed
        if clear_positions:
            copy.position = ""


# ---------- CSV ----------
def _clean_name(text):
    """„Audion (2)“ -> „Audion“: Discogs unterscheidet so gleichnamige Interpreten und Labels."""
    return re.sub(r"\s*\(\d+\)(?=\s*(?:$|[,/&+]))|\*(?=\s*(?:$|[,/&+]))", "", text).strip()


def condition(text):
    """„Near Mint (NM or M-)“ -> „NM“, „Very Good Plus (VG+)“ -> „VG+“; anderes bleibt."""
    text = text.strip()
    found = re.fullmatch(r"[^()]+\(([A-Z][A-Z+-]*)(?: or [^()]*)?\)", text)
    return found.group(1) if found else text


def formats_of(text):
    """Format-Schlüssel zu „2xLP, Comp“, „CD, EP“, „LP + CD“ …; () wenn unbekannt."""
    found = []
    for part in text.split(" + "):
        first = re.sub(r"^\d+\s*x\s*", "", part.split(",")[0].strip().casefold())
        if first.startswith(("cd", "sacd")):
            key = "cd"
        elif first.startswith("cass"):
            key = "cassette"
        elif first.startswith("file"):
            key = "file"
        elif first in ("lp", "vinyl", "ep", "flexi", "shellac", "acetate", "lathe") or re.match(r'\d+"', first):
            key = "vinyl"
        else:
            continue
        if key not in found:
            found.append(key)
    return tuple(found)


def _first_label(labels, numbers):
    """(Label, Katalognummer): Bei mehreren stehen beide mit Komma aneinandergereiht; es gilt das erste
    Paar. Labels können selbst Kommas enthalten, darum nur bei gleicher Anzahl."""
    a, b = [x.strip() for x in labels.split(",")], [x.strip() for x in numbers.split(",")]
    if len(b) > 1:
        return (a[0] if len(a) == len(b) or len(set(a)) == 1 else labels.strip()), b[0]
    return (a[0] if len(set(a)) == 1 else labels.strip()), numbers.strip()


def read_csv(path):
    """[Release] aus dem Export der Sammlung. ValueError, wenn die Datei etwas anderes ist."""
    with open(path, "rb") as fh:
        raw = fh.read()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:                      # in Excel bearbeitet und gespeichert
        text = raw.decode("cp1252", "replace")
    head = text.split("\n", 1)[0]
    reader = csv.DictReader(text.splitlines(keepends=True), delimiter=";" if head.count(";") > head.count(",") else ",")
    names = [n.strip() for n in reader.fieldnames or []]
    reader.fieldnames = names
    missing = [n for n in _REQUIRED if n not in names]
    if missing:
        raise ValueError("Das ist kein Export der Discogs-Sammlung (es fehlt: " + ", ".join(missing) + ").\n"
                         "Auf discogs.com: Sammlung → Export.")
    if "CollectionFolder" not in names:
        raise ValueError("Diese CSV enthält nicht die Sammlung, sondern eine andere Liste von Discogs "
                         "(z. B. Wantlist oder Inventar).")
    releases = []
    for number, line in enumerate(reader, 2):
        v = {ours: (line.get(theirs) or "").strip() for theirs, ours in _COLUMNS.items()}
        if not v["release_id"].isdigit():
            continue
        v["artist"] = _clean_name(v["artist"])
        numbers = "" if v["catalog_number"].casefold() == "none" else v["catalog_number"]
        v["label"], v["catalog_number"] = _first_label(_clean_name(v["label"]), numbers)
        released = re.match(r"([12]\d{3})(-(?!00)\d\d(-(?!00)\d\d)?)?", v["date_released"])
        v["date_released"] = released.group(0) if released else ""
        for name in ("media_condition", "sleeve_condition"):
            v[name] = condition(v[name])
        if v["location"].casefold() in _NO_FOLDER:
            v["location"] = ""
        releases.append(Release(row=number, catalogs=_catalogs(numbers), formats=formats_of(v["format"]), **v))
    return releases


# ---------- Vergleichen ----------
def _norm(text):
    """Nur Buchstaben und Ziffern, ohne Akzente; „!!!“ bleibt, wie es ist."""
    plain = unicodedata.normalize("NFKD", text or "").casefold().replace("&", "and")
    return "".join(c for c in plain if c.isalnum()) or plain.strip()


def _catalogs(text):
    parts = [text] + re.split(r"[,;/]", text or "")
    return {n for n in map(_norm, parts) if n and n != "none"}


def _title(text):
    return _norm(re.sub(r"\s+(ep|e\.p\.|lp)\s*$", "", text or "", flags=re.I))


def _artists(*names):
    out = set()
    for name in names:
        for part in [name] + re.split(r"\s*(?:[,;/&+]|\b(?:feat|ft|vs|and|und|featuring)\b\.?)\s*", name or "", flags=re.I):
            key = _norm(_clean_name(part or ""))
            if key:
                out.add("various" if key in _VARIOUS else key)
    return out


class _Album:
    """Ein Album der Mediathek (inventory.album_groups) mit seinen Vergleichswerten."""

    def __init__(self, key, tracks):
        self.key, self.tracks = key, tracks
        artist, title = inventory.album_title(tracks)
        self.name = f"{artist} - {title}"
        self.title = _title(title)
        self.single = not tracks[0].album               # Track ohne Albumnamen
        # Ohne Album-Interpret zählt nur, wer an jedem Track beteiligt ist: Ein einzelner Track von
        # Apparat macht eine Mix-CD nicht zu einem Album von Apparat
        named = {t.album_artist for t in tracks if t.album_artist}
        self.artists = _artists(*named) if named else \
            set.intersection(*(_artists(t.artist) for t in tracks)) or {"various"}


@dataclass
class Result:
    matched: list = field(default_factory=list)     # [(Release, [Unit])]
    unclear: list = field(default_factory=list)     # [(Release, Grund, [Unit])]
    creatable: list = field(default_factory=list)   # [(Release, [Track])]: Album da, Exemplar fehlt
    gone: list = field(default_factory=list)        # [(Release, Albumname)]: hier abgegeben
    wanted: list = field(default_factory=list)      # [(Release, Albumname)]: hier noch gesucht
    unknown: list = field(default_factory=list)     # [Release]
    missing: list = field(default_factory=list)     # [Unit]: Tonträger, die in Discogs fehlen (ohne unklare)


def _unit_catalogs(unit):
    return set().union(*(_catalogs(c.catalog_number) for c in unit.copies))


def _fits(release, unit):
    return not release.formats or unit.format in release.formats


def _physical_copies(units):
    """Fasst Zeilen des Inventars zu Tonträgern zusammen: Fehlt an einem Teil der Tracks das Label, steht
    ein und dieselbe Platte dort in mehreren Zeilen; sie haben dann keinen Track gemeinsam."""
    copies = []
    for unit in units:
        ids = {t.id for t in unit.tracks}
        for copy in copies:
            if copy["format"] == unit.format and not copy["ids"] & ids:
                copy["units"].append(unit)
                copy["ids"] |= ids
                break
        else:
            copies.append({"format": unit.format, "units": [unit], "ids": ids})
    return [c["units"] for c in copies]


def _score(release, units):
    """Wie gut passen Jahr und Label? (zum Unterscheiden mehrerer Pressungen)"""
    years = {(u.value("date_released") or "")[:4] for u in units} - {""}
    labels = {_norm(u.value("label")) for u in units} - {""}
    year, label = release.date_released[:4], _norm(release.label)
    return sum(1 if value in values else -1 for value, values in ((year, years), (label, labels))
               if value and values)


def _pick(rows, units):
    """Verteilt die Exemplare eines Albums auf die Zeilen derselben Veröffentlichung: [[Unit]] oder
    None, wenn es mehr und verschiedene sind."""
    copies = _physical_copies(units)
    if len(copies) > len(rows) and len({u[0].signature() for u in copies}) > 1:
        ranked = sorted(copies, key=lambda c: -_score(rows[0], c))
        if _score(rows[0], ranked[len(rows) - 1]) == _score(rows[0], ranked[len(rows)]):
            return None
        copies = ranked
    return copies[:len(rows)]


def match(releases, tracks):
    """Ordnet die Zeilen den Exemplaren zu (siehe Modulkopf)."""
    tracks = list(tracks)
    result = Result()
    albums = {key: _Album(key, group) for key, group in inventory.album_groups(tracks).items()}
    units = [u for u in inventory.build_units(tracks) if u.format != "file"]
    owned = [u for u in units if u.status == "owned"]
    known_ids = {r.release_id for r in releases}
    ids_of = {id(u): {c.discogs_id for c in u.copies if c.discogs_id} & known_ids for u in owned}
    catalogs = {id(u): _unit_catalogs(u) for u in owned}
    free = {id(u): u for u in owned}
    taken = {}                                          # Zeile -> [Unit]
    rows_of, unclear = {}, {}
    for release in releases:
        if release.formats != ("file",):
            rows_of.setdefault(release.release_id, []).append(release)

    def assign(rows, found):
        """found: Exemplare, je Album auf die Zeilen verteilt. False, wenn das nicht eindeutig geht."""
        by_album = {}
        for unit in found:
            by_album.setdefault(unit.album, []).append(unit)
        parts = [_pick(rows, group) for group in by_album.values()]
        if any(p is None for p in parts):
            return False
        for part in parts:
            for release, group in zip(rows, part):
                taken.setdefault(release.row, []).extend(group)
                for unit in group:
                    free.pop(id(unit), None)
        return True

    def open_rows(rows):
        return [r for r in rows if r.row not in taken]

    # 1. Kennung
    by_id = {}
    for unit in owned:
        for rid in ids_of[id(unit)]:
            by_id.setdefault(rid, []).append(unit)
    for rid, rows in rows_of.items():
        found = [u for u in by_id.get(rid, ()) if id(u) in free]
        if found and not assign(rows, found):
            unclear[rid] = ("mehrere Exemplare mit dieser Kennung", found)
    # Von Hand festgelegte gehören zu ihrer Ausgabe oder zu keiner
    fixed = [free.pop(id(u)) for u in owned if id(u) in free and any(c.discogs_fixed for c in u.copies)]

    # 2. Katalognummer
    by_catalog = {}
    for unit in owned:
        for number in catalogs[id(unit)]:
            by_catalog.setdefault(number, []).append(unit)
    claims = {}                                         # Zeilen, die dasselbe Exemplar meinen könnten
    for rid, rows in rows_of.items():
        release, rows = rows[0], open_rows(rows)
        if not rows or rid in unclear:
            continue
        label, title, artists = _norm(release.label), _title(release.title), _artists(release.artist)
        found = {}
        for number in release.catalogs:
            for unit in by_catalog.get(number, ()):
                album = albums[unit.album]
                if id(unit) in free and _fits(release, unit) and not ids_of[id(unit)] - {rid} and (
                        artists & album.artists or title == album.title
                        or label and label == _norm(unit.value("label"))):
                    found[id(unit)] = unit
        if found:
            claims[rid] = (rows, list(found.values()))
    _settle(claims, assign, unclear, "mehrere Exemplare mit dieser Katalognummer")

    # 3. Interpret und Titel
    by_title = {}
    for album in albums.values():
        by_title.setdefault(album.title, []).append(album)
    units_of = {}
    for unit in units:
        units_of.setdefault(unit.album, []).append(unit)

    def named(release):
        artists = _artists(release.artist)
        hits = [a for a in by_title.get(_title(release.title), ()) if artists & a.artists]
        if not hits and " / " in release.title:
            hits = [a for part in release.title.split(" / ") for a in by_title.get(_title(part), ())
                    if a.single and artists & a.artists]
        return list({a.key: a for a in hits}.values())

    claims = {}
    for rid, rows in rows_of.items():
        release, rows = rows[0], open_rows(rows)
        if not rows or rid in unclear:
            continue
        near = [u for a in named(release) for u in units_of.get(a.key, ())
                if id(u) in free and _fits(release, u) and not ids_of[id(u)] - {rid}]
        found = [u for u in near if not catalogs[id(u)] or not release.catalogs
                 or catalogs[id(u)] & release.catalogs]
        if found:
            claims[rid] = (rows, found)
        elif near and len(rows) == len(rows_of[rid]):
            unclear[rid] = ("hier andere Katalognummer: " + ", ".join(
                dict.fromkeys(str(u.value("catalog_number")) for u in near)), near)
    _settle(claims, assign, unclear, "mehrere Ausgaben dieses Albums")

    # Tracks desselben Albums ohne Katalognummer gehören dazu, wenn nur eine Zeile infrage kommt
    of_album = {}
    for number, group in taken.items():
        for unit in group:
            of_album.setdefault((unit.album, unit.format), set()).add(number)
    for unit in list(free.values()):
        numbers = of_album.get((unit.album, unit.format), ())
        if len(numbers) == 1 and not catalogs[id(unit)] and not ids_of[id(unit)]:
            group = taken[next(iter(numbers))]
            if not {t.id for u in group for t in u.tracks} & {t.id for t in unit.tracks}:
                group.append(unit)
                del free[id(unit)]

    # Rest einordnen
    creatable = {}
    for release in releases:
        if release.row in taken:
            result.matched.append((release, taken[release.row]))
            continue
        if release.release_id in unclear:
            result.unclear.append((release, *unclear[release.release_id]))
            continue
        found = named(release)
        same = [u for a in found for u in units_of.get(a.key, ()) if _fits(release, u)]
        name = found[0].name if found else ""
        if not found or release.formats == ("file",) or any(u.status == "owned" for u in same):
            result.unknown.append(release)              # auch: dort zweimal, hier nur einmal
        elif any(u.status in GONE_STATUSES for u in same):
            result.gone.append((release, name))
        elif same:
            result.wanted.append((release, name))
        elif not release.formats:
            result.unknown.append(release)
        else:
            key = (tuple(a.key for a in found), release.formats[0])
            creatable.setdefault(key, []).append((release, [t for a in found for t in a.tracks]))
    for entries in creatable.values():
        if len(entries) == 1:
            result.creatable.append(entries[0])
        else:
            result.unclear.extend((r, "mehrere Ausgaben in Discogs, hier kein Exemplar", []) for r, _t in entries)
    doubtful = {id(u) for _r, _why, group in result.unclear for u in group}
    result.missing = [u for u in [*free.values(), *fixed] if id(u) not in doubtful]
    return result


def _settle(claims, assign, unclear, reason):
    """Vergibt Exemplare, um die sich mehrere Veröffentlichungen bewerben, an die mit dem besser
    passenden Jahr und Label. Steht es unentschieden, bekommt sie keine."""
    wanted = {}
    for rid, (rows, found) in claims.items():
        for unit in found:
            wanted.setdefault(id(unit), []).append((_score(rows[0], [unit]), rid))
    ready = {}
    for rid, (rows, found) in claims.items():
        mine = []
        for unit in found:
            bids = sorted(wanted[id(unit)], reverse=True)
            if len(bids) == 1 or bids[0][1] == rid and bids[0][0] > bids[1][0]:
                mine.append(unit)
            elif bids[0][0] == bids[1][0]:
                unclear[rid] = (reason, found)
        if rid not in unclear and mine:
            ready[rid] = (rows, mine)
        elif rid not in unclear:
            unclear[rid] = (reason, found)
    for rid, (rows, mine) in ready.items():
        if not assign(rows, mine):
            unclear[rid] = (reason, mine)


# ---------- Änderungen ----------
def _same(name, here, there):
    if name == "date_released":                         # hier genauer (Tag) als dort (Jahr): gleich
        return bool(there) and here.startswith(there)
    if name in ("media_condition", "sleeve_condition"):
        return condition(here) == there
    if name == "location":
        return inventory.location_key(here) == inventory.location_key(there)
    return here.strip() == there


def plan(result, policy, create=False):
    """(Änderungen, Hinweise) wie bei externalsync.plan_…, aber je Album-Exemplar eine Änderung statt
    je Track. create: fehlende Exemplare zu result.creatable anlegen."""
    changes, notes = [], ex._new_notes()
    for release, units in result.matched:
        pairs = [(t, c) for u in units for t, c in zip(u.tracks, u.copies)]
        what = f"{units[0].artist} - {units[0].title}"
        new_id = [(t, c) for t, c in pairs if c.discogs_id != release.release_id]
        if new_id:
            changes.append(_change("id", new_id, "discogs_id", release.release_id, what))
        for name in FIELDS:
            if not policy.ignored(name):
                _plan_field(release, name, pairs, what, policy, changes, notes)
    if create:
        for release, tracks in result.creatable:
            changes.append(_new_copies(release, tracks, policy))
    return changes, notes


def _change(kind, pairs, name, value, what, done=None):
    def run():
        for track, copy in pairs:
            setattr(copy, name, value)
            if done is not None:
                done(track, copy)
    return ex.Change(kind, pairs[0][0], run, getattr(pairs[0][1], name), value,
                     more=tuple(t for t, _c in pairs[1:]), name=what)


def _plan_field(release, name, pairs, what, policy, changes, notes):
    value = getattr(release, name)
    mark = policy.fingerprint(name, value)
    groups = {}                                         # (Urteil, Wert hier) -> [(Track, Exemplar)]
    for track, copy in pairs:
        here = getattr(copy, name) or ""
        before = policy.seen(track, name, copy)
        primary = policy.primary(name, copy)
        verdict = policy.decide(_same(name, here, value), bool(here.strip()), bool(value), mark, before, primary)

        def remember(track=track, copy=copy):
            policy.remember(track, name, mark, copy)
        if verdict == "same" and primary and before != mark:
            notes["agreed"].append(remember)
        elif verdict in ("take", "hand", "other"):
            groups.setdefault((verdict, here, primary), []).append((track, copy))
    for (verdict, here, primary), found in groups.items():
        if verdict == "other":
            notes["other"][name] = notes["other"].get(name, 0) + 1
            continue
        change = _change(name, found, name, value, what,
                         (lambda t, c: policy.remember(t, name, mark, c)) if primary else None)
        if verdict == "take":
            changes.append(change)
        else:
            notes["kept"].append(ex.Kept("hand", change, (release.row, name, here)))


def _new_copies(release, tracks, policy):
    fmt = release.formats[0]
    values = {n: getattr(release, n) for n in FIELDS if not policy.ignored(n)}

    def run():
        for track in tracks:
            copy = Copy(format=fmt, discogs_id=release.release_id, **values)
            track.copies.append(copy)
            for name, value in values.items():
                if value and policy.primary(name, copy):
                    policy.remember(track, name, policy.fingerprint(name, value), copy)
    return ex.Change("copies", tracks[0], run, "", fmt, more=tuple(tracks[1:]),
                     name=f"{release.artist} - {release.title}")
