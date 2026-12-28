"""Discogs: Titellisten der Ausgaben abrufen und die Positionen (A1, B2 …) den Exemplaren zuordnen
(ohne GTK; Fenster in positionsdialog.py).

Die CSV der Sammlung (discogs.py) kennt nur Platten. Sie hinterlässt aber an jedem zugeordneten Exemplar die
Kennung der Ausgabe (Copy.discogs_id); dazu gibt es unter api.discogs.com/releases/<Kennung> die Titelliste.

Seit Dezember 2026 verlangt Discogs für jeden Abruf einen persönlichen Schlüssel (kostenlos, TOKEN_URL) und
erlaubt damit 60 je Minute. Übertragen werden nur die Kennung der Ausgabe und der Schlüssel. Auf
Wunsch kommen auch die Stile („Deep House“) der Platte an ihre Tracks. Die Listen bleiben in CACHE_FILE neben der Mediathek.
"""
import difflib
import json
import os
import re
import time
import unicodedata
import urllib.error
import urllib.request
from dataclasses import dataclass, field

import externalsync as ex
from models import parse_genres

URL = "https://api.discogs.com/releases/"
TOKEN_URL = "https://www.discogs.com/settings/developers"
TOKEN_SETTING = "discogs_token"                 # persönlicher Schlüssel (nur dieses Gerät)
CACHE_FILE = "discogs-titel.json"
MAX_AGE = 90 * 86400                            # s; ältere Listen neu holen, wenn noch Positionen fehlen
PER_MINUTE = 60
PAUSE_LIMIT = 60                                # s Pause, wenn Discogs „zu viele Abrufe“ meldet
CLOSE, APART = 3, 6                             # s: gleiche Dauer; so viel weiter weg müssen die anderen sein


class DiscogsError(Exception):
    """Abruf insgesamt nicht möglich (keine Verbindung, falscher Schlüssel)."""


@dataclass
class Entry:
    """Ein Titel der Liste."""
    position: str
    title: str
    duration: int = 0                           # Sekunden, 0 = unbekannt
    artist: str = ""

    def __str__(self):
        length = f" ({self.duration // 60}:{self.duration % 60:02d})" if self.duration else ""
        return f"{self.position}  " + (f"{self.artist} – " if self.artist else "") + self.title + length


# ---------- Abruf ----------
def _seconds(text):
    parts = str(text or "").strip().split(":")
    if not all(p.isdigit() for p in parts) or len(parts) > 3:
        return 0
    total = 0
    for part in parts:
        total = total * 60 + int(part)
    return total


def _artists(item):
    names = []
    for one in item.get("artists") or ():
        name = re.sub(r"\s*\(\d+\)$", "", str(one.get("anv") or one.get("name") or "")).strip()
        if name:
            names.append(name)
    return ", ".join(names)


def entries_of(release):
    """[Entry] aus der Antwort zu einer Ausgabe; Überschriften und Titel ohne Position fallen weg."""
    found = []

    def walk(items, artist=""):
        for item in items or ():
            if not isinstance(item, dict) or item.get("type_") == "heading":
                continue
            position, by = str(item.get("position") or "").strip(), _artists(item) or artist
            if position:
                found.append(Entry(position, str(item.get("title") or "").strip(), _seconds(item.get("duration")), by))
            else:                               # zusammengefasste Titel: die Teile haben die Positionen
                walk(item.get("sub_tracks"), by)
    walk(release.get("tracklist"))
    return found


def load_cache(folder):
    try:
        with open(os.path.join(folder, CACHE_FILE), encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def save_cache(folder, cache):
    path = os.path.join(folder, CACHE_FILE)
    with open(path + ".tmp", "w", encoding="utf-8") as fh:
        json.dump(cache, fh, ensure_ascii=False)
    os.replace(path + ".tmp", path)


def cached(cache, release_id):
    """[Entry] aus dem Zwischenspeicher, None wenn dort nichts Lesbares steht."""
    try:
        return [Entry(str(p), str(t), int(d), str(a)) for p, t, d, a in cache[release_id]["tracks"]]
    except (KeyError, TypeError, ValueError):
        return None


def styles_of(release):
    """[Stil] aus der Antwort zu einer Ausgabe."""
    return parse_genres(";".join(str(s).replace(";", ",") for s in release.get("styles") or ()))


def cached_styles(cache, release_id):
    """[Stil], None wenn die Liste noch ohne Stile gespeichert ist."""
    entry = cache.get(release_id)
    styles = entry.get("styles") if isinstance(entry, dict) else None
    return [str(s) for s in styles] if isinstance(styles, list) else None


def outdated(cache, release_id, now=None, styles=False):
    """Neu abrufen? styles: auch dann, wenn nur die Stile fehlen."""
    if cached(cache, release_id) is None or styles and cached_styles(cache, release_id) is None:
        return True
    fetched = cache[release_id].get("fetched")
    return not isinstance(fetched, (int, float)) or (now or time.time()) - fetched > MAX_AGE


class Client:
    """wait(Sekunden) -> True, wenn abgebrochen wurde (threading.Event.wait)."""

    def __init__(self, token, wait=None, opener=None, clock=time.monotonic):
        self.token = (token or "").strip()
        self._wait = wait or (lambda seconds: time.sleep(seconds))
        self._open = opener or urllib.request.urlopen
        self._clock, self._last = clock, None
        self.interval = 60 / PER_MINUTE

    def release(self, release_id):
        """([Entry], [Stil]), oder None, wenn abgebrochen wurde oder es die Ausgabe nicht (mehr) gibt."""
        headers = {"User-Agent": "Back2Back", "Accept": "application/json",
                   "Authorization": f"Discogs token={self.token}"}
        for _attempt in range(4):
            if self._last is not None and self._wait(max(0, self._last + self.interval - self._clock())):
                return None
            self._last = self._clock()
            try:
                with self._open(urllib.request.Request(URL + release_id, headers=headers), timeout=30) as answer:
                    release = json.load(answer)
                release = release if isinstance(release, dict) else {}
                return entries_of(release), styles_of(release)
            except urllib.error.HTTPError as err:
                err.close()
                if err.code == 404:
                    return None
                if err.code == 401:
                    raise DiscogsError("Discogs nimmt den persönlichen Schlüssel nicht an.") from err
                if err.code != 429 and err.code < 500:
                    raise DiscogsError(f"Discogs antwortet mit Fehler {err.code} ({err.reason}).") from err
                if self._wait(PAUSE_LIMIT if err.code == 429 else 5):
                    return None
            except urllib.error.URLError as err:
                raise DiscogsError(f"Discogs ist nicht erreichbar: {err.reason}") from err
            except (OSError, ValueError) as err:
                raise DiscogsError(f"Keine gültige Antwort von Discogs: {err}") from err
        raise DiscogsError("Discogs antwortet gerade nicht. Später noch einmal versuchen, "
                           "die schon geholten Listen bleiben erhalten.")


def fetch(release_ids, cache, client, progress, cancelled, save, styles=False):
    """Holt die Listen, die fehlen oder veraltet sind, in cache. Gibt die Kennungen zurück, zu denen es nichts gab.
    save() nach je 20 Listen und am Ende, auch nach einem Fehler."""
    todo = [r for r in release_ids if outdated(cache, r, styles=styles)]
    missing, fresh = [], 0
    try:
        for number, release_id in enumerate(todo):
            if cancelled():
                break
            progress(number, len(todo), client.interval * (len(todo) - number))
            found = client.release(release_id)
            if found is None:
                if not cancelled() and cached(cache, release_id) is None:
                    missing.append(release_id)
                continue
            entries, names = found
            cache[release_id] = {"fetched": int(time.time()), "styles": names,
                                 "tracks": [[e.position, e.title, e.duration, e.artist] for e in entries]}
            fresh += 1
            if fresh % 20 == 0:
                save()
    finally:
        if fresh:
            save()
    return missing


# ---------- Zuordnung ----------
_NOISE = {"original", "mix", "version", "original mix", "original version", "album version", "main mix"}


def _norm(text):
    text = "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c)).casefold()
    return " ".join(re.sub(r"[^\w]+", " ", text.replace("&", " and ").replace("'", "").replace("’", "")).split())


def split_title(text):
    """(Titel, Zusätze): „Tram (Original Mix)“ -> („tram“, {}), „Tram (Dub) [feat. X]“ -> („tram“, {„dub“})."""
    text = re.sub(r"\s-\s([^-()]*\b(?:mix|remix|version|dub|edit)\b[^-()]*)$", r" (\1)", text, flags=re.IGNORECASE)
    extras = {_norm(part) for part in re.findall(r"[(\[]([^()\[\]]*)[)\]]", text)}
    base = _norm(re.sub(r"[(\[][^()\[\]]*[)\]]", " ", text))
    base = re.sub(r"\s(?:feat|ft|featuring)\s.*$", "", base)
    return base or _norm(text), {e for e in extras if e and e not in _NOISE and not e.startswith(("feat", "ft "))}


def _close(track, entry):
    return bool(track.duration and entry.duration) and abs(track.duration - entry.duration) <= CLOSE


def _candidates(track, entries):
    """(sicher?, [Entry]): die am besten passenden Titel der Liste."""
    title, extras = split_title(track.title)
    same = [(e, split_title(e.title)) for e in entries]
    exact = [e for e, (base, more) in same if base == title and more == extras]
    if exact:
        return True, exact
    near = [e for e, (base, _more) in same if base == title]
    if near:                                            # nur der Zusatz weicht ab: dieselbe Dauer entscheidet
        timed = [e for e in near if _close(track, e)]
        return (True, timed) if len(timed) == 1 else (False, near)
    alike = [e for e, (base, more) in same if more == extras and re.findall(r"\d+", base) == re.findall(r"\d+", title)
             and len(title) > 4 and difflib.SequenceMatcher(None, title, base).ratio() >= 0.88]
    return bool(alike), alike


def _narrow(track, copy, found, entries):
    """Mehrere gleichnamige Titel („Untitled“): nach Format, Interpret, Dauer und Track-Nr. eingrenzen."""
    def keep(some):
        return some or found
    sides = r"[A-Za-z]{1,2}\d*" if copy.format in ("vinyl", "cassette") else r"(?:CD)?\d.*"
    found = keep([e for e in found if re.fullmatch(sides, e.position)])
    artist = _norm(track.artist)
    found = keep([e for e in found if artist and _norm(e.artist) == artist])
    timed = [e for e in found if _close(track, e)]
    if len(timed) == 1 and all(e is timed[0] or e.duration and abs(track.duration - e.duration) >= APART
                               for e in found):
        return timed
    if len(found) > 1:
        number = track.number.strip()
        by_number = [e for e in found if e.position.casefold() == number.casefold()] or [
            e for e in found if number.isdigit() and track.disc.strip() in ("", "1")
            and entries.index(e) == int(number) - 1]
        contradicts = [e for e in by_number if track.duration and e.duration
                       and abs(track.duration - e.duration) >= 4 * APART]
        if len(by_number) == 1 and not contradicts:
            return by_number
    return found


@dataclass
class Unclear:
    track: object
    copies: list
    choices: list                               # [Entry], die wahrscheinlichsten zuerst


@dataclass
class Result:
    sure: list = field(default_factory=list)    # [(Track, [Exemplare], Entry)]
    unclear: list = field(default_factory=list)
    kept: int = 0                               # schon eine Position, bleibt
    records: int = 0                            # Ausgaben mit Titelliste


def releases_of(tracks):
    """{Kennung: [(Track, [Exemplare dieser Ausgabe])]}."""
    found = {}
    for track in tracks:
        for copy in track.copies:
            if copy.discogs_id:
                rows = found.setdefault(copy.discogs_id, [])
                if rows and rows[-1][0] is track:
                    rows[-1][1].append(copy)
                else:
                    rows.append((track, [copy]))
    return found


def incomplete(rows):
    """Fehlt an einem der Exemplare die Position?"""
    return any(not c.position for _t, copies in rows for c in copies)


def match(releases, cache, replace=False):
    """Ordnet die Tracks den Titeln ihrer Ausgabe zu, jeden Titel höchstens einmal. replace: auch Exemplare,
    die schon eine Position haben."""
    result = Result()
    for release_id, rows in releases.items():
        entries = cached(cache, release_id)
        if not entries:
            continue
        result.records += 1
        picked = {}                             # Nummer in rows -> Entry
        for number, (track, copies) in enumerate(rows):
            sure, found = _candidates(track, entries)
            if len(found) > 1:
                found = _narrow(track, copies[0], found, entries)
            if sure and len(found) == 1:
                picked[number] = found[0]
        claims = [id(e) for e in picked.values()]
        picked = {n: e for n, e in picked.items() if claims.count(id(e)) == 1}
        used = {id(e) for e in picked.values()}
        for number, (track, copies) in enumerate(rows):
            entry = picked.get(number)
            if all(c.position for c in copies) and not replace:
                result.kept += 1
            elif entry is None:
                title = split_title(track.title)[0]
                rest = sorted((e for e in entries if id(e) not in used), key=lambda e: -difflib.SequenceMatcher(
                    None, title, split_title(e.title)[0]).ratio())
                if rest:
                    result.unclear.append(Unclear(track, copies, rest))
            elif any(c.position != entry.position for c in copies):
                result.sure.append((track, copies, entry))
    return result


def changes(found, replace=False):
    """externalsync.Change je Track; Exemplare, die inzwischen ersetzt wurden, fallen weg."""
    out = []
    for track, copies, entry in found:
        now = [c for c in copies if any(c is x for x in track.copies)
               and c.position != entry.position and (replace or not c.position)]
        if now:
            def run(now=tuple(now), position=entry.position):
                for copy in now:
                    copy.position = position
            out.append(ex.Change("position", track, run, now[0].position, entry.position))
    return out


# ---------- Stile ----------
def spellings(tracks):
    """Genres und Tags der Mediathek, wie sie dort geschrieben sind: {klein geschrieben: Schreibweise}."""
    found = {}
    for track in tracks:
        for name in track.genre_list() + track.tag_list():
            found.setdefault(name.casefold(), name)
    return found


def style_changes(releases, cache, target, known=None):
    """externalsync.Change je Track. target "tags": fehlende Stile an die Tags anhängen; "genre": nur ein leeres
    Genre füllen. Die Stile gelten bei Discogs für die ganze Platte. known: siehe spellings."""
    known, wanted, tracks = known or {}, {}, {}
    for release_id, rows in releases.items():
        for style in cached_styles(cache, release_id) or ():
            for track, _copies in rows:
                tracks[id(track)] = track
                wanted.setdefault(id(track), []).append(known.get(style.casefold(), style))
    out = []
    for key, styles in wanted.items():
        track = tracks[key]
        before = getattr(track, target)
        if target == "genre" and before.strip():
            continue
        new = "; ".join(parse_genres(";".join([before, *styles])))
        if new != "; ".join(parse_genres(before)):
            def run(track=track, before=before, new=new):
                if getattr(track, target) == before:        # seit der Vorschau nicht geändert
                    setattr(track, target, new)
            out.append(ex.Change(target, track, run, before, new))
    return out
