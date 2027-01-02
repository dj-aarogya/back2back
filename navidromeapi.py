"""Abgleich mit einem Navidrome-Server über die Subsonic-/OpenSubsonic-API.

Abgleich (run): auf Wunsch ein Scan vorab, Zuordnung der Tracks, Playlists nach Navidrome
(anlegen, ersetzen, löschen), Favoriten und Bewertungen in beide Richtungen (plan_ratings) und
die eigenen Playlists aus Navidrome übernehmen.

Anmeldung: Subsonic-Token. Gespeichert wird nicht das Passwort, sondern Salt und
md5(Passwort + Salt); das bleibt auf diesem Gerät (nicht im Netzwerk-Abgleich).

Zuordnung (match_tracks):
1. Pfad, wenn Navidrome echte Pfade meldet (in Navidrome unter „Players“ bei „back2back
   [Back2Back]“ „Report Real Path“ einschalten): gleicher Pfad oder das längste gleiche
   Pfadende (mindestens Ordner und Datei); wo die Musik auf dem Server liegt, ist egal.
2. Sonst Artist + Titel (ohne Groß-/Kleinschreibung und Akzente), bei mehreren Treffern
   zusätzlich Dauer (±2 s) und Album. Bleiben mehrere: „Unklar zugeordnet“.

Playlists: angelegt werden nur Playlists unter dem gemerkten Namen -> ID (owned); nur diese
werden ersetzt oder gelöscht. Fremde Playlists in Navidrome bleiben unberührt.
"""
import hashlib
import json
import secrets
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from types import SimpleNamespace

CLIENT = "back2back"
API_VERSION = "1.16.1"
PAGE = 500                       # Tracks je search3-Anfrage
CHUNK = 400                      # Track-IDs je Anfrage beim Füllen einer Playlist
DURATION_SLACK = 2               # Sekunden
EXAMPLES = 3                     # Beispiele unklarer Tracks für die Meldung

URL_SETTING = "navidrome_url"
USER_SETTING = "navidrome_user"
AUTH_SETTING = "navidrome_auth"          # {"salt": …, "token": …} (nur dieses Gerät)
OWNED_SETTING = "navidrome_owned"        # {"url|user": {Playlist-Name: ID}}
SCAN_SETTING = "navidrome_scan"          # vor dem Abgleich scannen lassen
MARKS_SETTING = "navidrome_marks"        # Auswahl im Abgleichsfenster
RATINGS_SETTING = "navidrome_ratings"    # Favoriten und Bewertungen abgleichen (Vorgabe: ja)
RATINGS_PULL_SETTING = "navidrome_ratings_pull"    # dasselbe je Richtung (Vorgabe: RATINGS_SETTING)
RATINGS_PUSH_SETTING = "navidrome_ratings_push"
PLAYLISTS_SETTING = "navidrome_playlists"          # die ausgewählten Playlists nach Navidrome (Vorgabe: ja)
IMPORT_SETTING = "navidrome_import"      # eigene Playlists aus Navidrome übernehmen (Vorgabe: ja)
AUTO_SETTING = "navidrome_auto"          # siehe AUTO_MODES
AUTO_MODES = (("off", "nur von Hand"), ("start", "beim Programmstart"),
              ("changes", "beim Programmstart und nach Änderungen"))
SCAN_TIMEOUT = 600                       # Sekunden, die höchstens auf den Scan gewartet wird


def configured(settings):
    """Server und Benutzer eingetragen und ein Token gespeichert?"""
    return bool(settings.get(URL_SETTING) and settings.get(USER_SETTING)
                and (settings.get(AUTH_SETTING) or {}).get("token"))


class NavidromeError(Exception):
    """Fehler mit einer Meldung für die Oberfläche; offline: Server nicht erreichbar."""

    def __init__(self, message, offline=False):
        super().__init__(message)
        self.offline = offline


def make_auth(password):
    salt = secrets.token_hex(8)
    return {"salt": salt, "token": hashlib.md5((password + salt).encode("utf-8")).hexdigest()}


def owner_key(url, user):
    return f"{normalize_url(url)}|{user}"


def normalize_url(url):
    url = (url or "").strip().rstrip("/")
    if url and "://" not in url:
        url = "http://" + url
    return url


class Client:
    def __init__(self, url, user, auth, timeout=30, opener=None):
        self.url = normalize_url(url)
        self.user = user
        self.auth = auth or {}
        self.timeout = timeout
        self._open = opener or urllib.request.urlopen

    def call(self, method, **params):
        """POST an /rest/<method> (Parameter als Formular, Listen mehrfach). Gibt das Innere
        von "subsonic-response" zurück; Fehler der API als NavidromeError."""
        if not self.url:
            raise NavidromeError("Keine Server-Adresse angegeben.")
        form = {"u": self.user, "t": self.auth.get("token", ""), "s": self.auth.get("salt", ""),
                "v": API_VERSION, "c": CLIENT, "f": "json"}
        form.update({k: v for k, v in params.items() if v is not None})
        data = urllib.parse.urlencode(form, doseq=True).encode()
        request = urllib.request.Request(f"{self.url}/rest/{method}", data=data,
                                         headers={"Content-Type": "application/x-www-form-urlencoded",
                                                  "User-Agent": "Back2Back"})
        try:
            with self._open(request, timeout=self.timeout) as answer:
                body = json.load(answer)
        except urllib.error.HTTPError as err:
            raise NavidromeError(f"Server antwortet mit Fehler {err.code} ({err.reason}).") from err
        except urllib.error.URLError as err:
            raise NavidromeError(f"Server nicht erreichbar: {err.reason}", offline=True) from err
        except TimeoutError as err:
            raise NavidromeError("Server antwortet nicht (Zeitüberschreitung).", offline=True) from err
        except (OSError, ValueError) as err:
            raise NavidromeError(f"Keine gültige Antwort vom Server: {err}") from err
        reply = body.get("subsonic-response") if isinstance(body, dict) else None
        if not isinstance(reply, dict):
            raise NavidromeError("Keine Subsonic-Antwort – stimmt die Adresse?")
        if reply.get("status") != "ok":
            error = reply.get("error") or {}
            code = error.get("code")
            if code in (40, 41):
                raise NavidromeError("Benutzername oder Passwort falsch.")
            raise NavidromeError(error.get("message") or f"Fehler {code}")
        return reply

    # ---------- Abfragen ----------
    def ping(self):
        """(Server-Typ, Version) – prüft Adresse und Anmeldung."""
        reply = self.call("ping")
        return reply.get("type") or "subsonic", reply.get("serverVersion") or reply.get("version", "")

    def songs(self, progress=None):
        """Alle Tracks des Servers (search3 mit leerer Suche, seitenweise)."""
        out, offset = [], 0
        while True:
            reply = self.call("search3", query='""', songCount=PAGE, songOffset=offset,
                              artistCount=0, albumCount=0)
            page = (reply.get("searchResult3") or {}).get("song") or []
            out.extend(page)
            if progress:
                progress(len(out))
            if len(page) < PAGE:
                return out
            offset += PAGE

    def playlists(self):
        reply = self.call("getPlaylists")
        return (reply.get("playlists") or {}).get("playlist") or []

    def playlist_song_ids(self, playlist_id):
        reply = self.call("getPlaylist", id=playlist_id)
        return [e.get("id") for e in (reply.get("playlist") or {}).get("entry") or []]

    # ---------- Ändern ----------
    def create_playlist(self, name, song_ids):
        reply = self.call("createPlaylist", name=name, songId=list(song_ids[:CHUNK]))
        pid = (reply.get("playlist") or {}).get("id")
        if not pid:
            raise NavidromeError(f"Playlist „{name}“ wurde nicht angelegt.")
        self._add_rest(pid, song_ids[CHUNK:])
        return pid

    def replace_playlist(self, playlist_id, song_ids):
        self.call("createPlaylist", playlistId=playlist_id, songId=list(song_ids[:CHUNK]))
        self._add_rest(playlist_id, song_ids[CHUNK:])

    def _add_rest(self, playlist_id, song_ids):
        for i in range(0, len(song_ids), CHUNK):
            self.call("updatePlaylist", playlistId=playlist_id, songIdToAdd=list(song_ids[i:i + CHUNK]))

    def star(self, song_ids, on=True):
        song_ids = list(song_ids)
        for i in range(0, len(song_ids), CHUNK):
            self.call("star" if on else "unstar", id=song_ids[i:i + CHUNK])

    def set_rating(self, song_id, rating):
        self.call("setRating", id=song_id, rating=int(rating))

    def delete_playlist(self, playlist_id):
        self.call("deletePlaylist", id=playlist_id)

    def start_scan(self):
        self.call("startScan")

    def scanning(self):
        return bool((self.call("getScanStatus").get("scanStatus") or {}).get("scanning"))


# ---------- Zuordnung ----------
def _norm(text):
    text = unicodedata.normalize("NFKD", str(text or ""))
    text = "".join(c for c in text if not unicodedata.combining(c))
    return " ".join(text.casefold().split())


def _is_real_path(path):
    return bool(path) and (path.startswith("/") or (len(path) > 2 and path[1] == ":"))


def _parts(path):
    """Pfad -> Bestandteile (klein, NFC, ohne leere), für den Vergleich von Pfad-Enden."""
    text = unicodedata.normalize("NFC", str(path or "")).replace("\\", "/").casefold()
    return [p for p in text.split("/") if p]


def _common_tail(a, b):
    n = 0
    while n < len(a) and n < len(b) and a[-1 - n] == b[-1 - n]:
        n += 1
    return n


def _same_recording(songs):
    """Gleiche Aufnahme in mehreren Kopien? (Artist, Titel, Album gleich, Dauer ±2 s)"""
    keys = {(_norm(s.get("artist")), _norm(s.get("title")), _norm(s.get("album"))) for s in songs}
    durations = [int(s.get("duration") or 0) for s in songs]
    return len(keys) == 1 and max(durations) - min(durations) <= DURATION_SLACK


def match_tracks(tracks, songs, info=None):
    """Ordnet Tracks (mit Audiodatei) den Navidrome-Tracks zu.
    Meldet der Server echte Pfade, zählt der gleiche Pfad, sonst das Ende des Pfads: der Kandidat, dessen Pfad mit den meisten Bestandteilen gleich endet (mindestens
    Ordner und Datei), gewinnt - so geht es auch ohne Angabe, wo die Musik auf dem Server liegt.
    Bleiben mehrere Kandidaten, die dieselbe Aufnahme sind (Kopien), wird der mit dem
    passendsten Pfad genommen (für Playlists ist es egal, welche Kopie spielt).
    Gibt ({Track-id: Song-id}, [Track-ids ohne Treffer], [Track-ids mit mehreren Treffern],
    echte_pfade) zurück. info (dict, optional) bekommt "duplicates" (Anzahl der Tracks, die in
    Navidrome mehrfach liegen) und "examples" [(lokaler Pfad, [Pfade der Kandidaten])] für bis zu
    EXAMPLES unklare Tracks."""
    info = info if info is not None else {}
    info.setdefault("duplicates", 0)
    info.setdefault("examples", [])
    unique = {}
    for song in songs:                                # doppelt gelieferte Einträge nur einmal
        if song.get("id") and song["id"] not in unique:
            unique[song["id"]] = song
    songs = list(unique.values())
    real = any(_is_real_path(s.get("path")) for s in songs)
    by_path, by_key, by_name = {}, {}, {}
    for song in songs:
        if real and song.get("path"):
            by_path[unicodedata.normalize("NFC", song["path"])] = song
            parts = _parts(song["path"])
            if parts:
                by_name.setdefault(parts[-1], []).append(song)
        by_key.setdefault((_norm(song.get("artist")), _norm(song.get("title"))), []).append(song)

    matched, missing, ambiguous = {}, [], []
    for track in tracks:
        if not track.path:
            continue
        if real:
            song = by_path.get(unicodedata.normalize("NFC", track.path))
            if song is not None:
                matched[track.id] = song["id"]
                continue
            local = _parts(track.path)
            if local:
                scored = sorted(((_common_tail(local, _parts(c["path"])), c["id"])
                                 for c in by_name.get(local[-1], [])), reverse=True)
                if scored and scored[0][0] >= 2 and (len(scored) == 1 or scored[1][0] < scored[0][0]):
                    matched[track.id] = scored[0][1]
                    continue
        candidates = list(by_key.get((_norm(track.artist), _norm(track.title)), []))
        if len(candidates) > 1 and track.duration:
            near = [s for s in candidates
                    if abs(int(s.get("duration") or 0) - int(track.duration)) <= DURATION_SLACK]
            candidates = near or candidates
        if len(candidates) > 1 and track.album:
            same = [s for s in candidates if _norm(s.get("album")) == _norm(track.album)]
            candidates = same or candidates
        if len(candidates) > 1 and _same_recording(candidates):
            local = _parts(track.path)
            best = max(candidates, key=lambda c: (_common_tail(local, _parts(c.get("path"))),
                                                  -len(c.get("path") or ""), c["id"]))
            matched[track.id] = best["id"]
            info["duplicates"] += 1
        elif len(candidates) == 1:
            matched[track.id] = candidates[0]["id"]
        elif candidates:
            ambiguous.append(track.id)
            if len(info["examples"]) < EXAMPLES:
                info["examples"].append((track.path, [c.get("path") or "" for c in candidates[:4]]))
        else:
            missing.append(track.id)
    return matched, missing, ambiguous, real


# ---------- Was abgeglichen wird ----------
def choice(settings):
    """Die gemerkten Schalter: {"import", "ratings_pull", "ratings_push", "playlists"}."""
    both = bool(settings.get(RATINGS_SETTING, True))
    return {"import": bool(settings.get(IMPORT_SETTING, True)),
            "ratings_pull": bool(settings.get(RATINGS_PULL_SETTING, both)),
            "ratings_push": bool(settings.get(RATINGS_PUSH_SETTING, both)),
            "playlists": bool(settings.get(PLAYLISTS_SETTING, True))}


def choice_values(chosen):
    """Die Schalter aus choice() als Einstellungen."""
    return {IMPORT_SETTING: chosen["import"], RATINGS_PULL_SETTING: chosen["ratings_pull"],
            RATINGS_PUSH_SETTING: chosen["ratings_push"], PLAYLISTS_SETTING: chosen["playlists"],
            RATINGS_SETTING: chosen["ratings_pull"] or chosen["ratings_push"]}      # für ältere Versionen


# ---------- Playlists ----------
def sync_playlists(client, entries, matched, owned, log=None):
    """Bringt die Playlists in Navidrome auf den Stand von entries ([(Name, [Tracks])]).
    owned: {Name: Playlist-ID} der von Back2Back angelegten (wird angepasst und zurückgegeben).
    Gibt (owned, Bericht) zurück; Bericht: created, updated, unchanged, deleted, skipped
    (Einträge ohne Navidrome-Track), failed [(Name, Meldung)]."""
    report = {"created": 0, "updated": 0, "unchanged": 0, "deleted": 0, "skipped": 0, "failed": []}
    owned = dict(owned or {})
    existing = {p.get("id"): p for p in client.playlists()}
    wanted_names = set()
    for name, tracks in entries:
        wanted_names.add(name)
        ids = [matched[t.id] for t in tracks if t.id in matched]
        report["skipped"] += len(tracks) - len(ids)
        pid = owned.get(name)
        try:
            if pid and pid in existing:
                if client.playlist_song_ids(pid) == ids:
                    report["unchanged"] += 1
                else:
                    client.replace_playlist(pid, ids)
                    report["updated"] += 1
            else:                                      # neu oder in Navidrome gelöscht
                owned[name] = client.create_playlist(name, ids)
                report["created"] += 1
        except NavidromeError as err:
            report["failed"].append((name, str(err)))
        if log:
            log(name)
    for name in [n for n in owned if n not in wanted_names]:
        pid = owned.pop(name)
        if pid in existing:
            try:
                client.delete_playlist(pid)
                report["deleted"] += 1
            except NavidromeError as err:
                report["failed"].append((name, str(err)))
                owned[name] = pid                      # beim nächsten Mal erneut versuchen
    return owned, report


def plain(track):
    """Die Felder, die der Abgleich braucht, als einfaches Objekt (für den Hintergrund-Thread)."""
    return SimpleNamespace(id=track.id, path=track.path, artist=track.artist, title=track.title,
                           album=track.album, duration=track.duration,
                           favorite=bool(track.favorite), rating=int(track.rating or 0))


# ---------- Favoriten und Bewertungen ----------
def remote_marks(song):
    """(Favorit, Sterne 0-5) eines Navidrome-Tracks."""
    try:
        rating = min(max(int(song.get("userRating") or 0), 0), 5)
    except (TypeError, ValueError):
        rating = 0
    return bool(song.get("starred")), rating


def plan_ratings(local, matched, songs_by_id, base, theirs_win=(False, False), pull=True, push=True):
    """Abgleich in beide Richtungen, je Feld (Favorit, Sterne) für sich, mit dem Stand des letzten
    Abgleichs (base {Track-id: (Favorit, Sterne)}, fehlt = (False, 0)):
    gleich -> nichts; nur in Navidrome geändert -> hierher; nur hier geändert
    -> nach Navidrome; beide -> hier gewinnt, außer theirs_win (Favorit, Sterne): Navidrome ist
    dafür die Hauptquelle. pull, push: Ist eine Richtung ausgeschaltet, bleibt liegen, was dorthin ginge, und auch der
    gemerkte Stand: Beim nächsten Mal ist es wieder dabei.
    local: {Track-id: (Favorit, Sterne)}. Gibt ({Track-id: (Favorit, Sterne)} für hier,
    {Song-id: Favorit} und {Song-id: Sterne} für Navidrome, neuer Stand) zurück."""
    here, star, rate = {}, {}, {}
    new_base = dict(base)
    for tid, sid in matched.items():
        song = songs_by_id.get(sid)
        if song is None or tid not in local:
            continue
        mine, theirs = local[tid], remote_marks(song)
        before = tuple(base.get(tid) or (False, 0))
        result, seen = [], []
        for field in (0, 1):
            ours, other, old = mine[field], theirs[field], before[field]
            held = False
            if ours == other:
                value = ours
            elif ours == old or (other != old and theirs_win[field]):
                value = other if pull else ours         # nur in Navidrome geändert, oder es gewinnt
                held = not pull
            else:
                value = ours
                held = not push
                if push:
                    (star if field == 0 else rate)[sid] = ours
            result.append(value)
            seen.append(old if held else value)
        result, seen = (bool(result[0]), int(result[1])), (bool(seen[0]), int(seen[1]))
        if result != tuple(mine):
            here[tid] = result
        if seen == (False, 0):
            new_base.pop(tid, None)
        else:
            new_base[tid] = seen
    return here, star, rate, new_base


# ---------- Ganzer Abgleich ----------
def run(client, entries, tracks, owned, base, options, progress=None):
    """Der Abgleich im Hintergrund (ohne Oberfläche).
    entries [(Name, [Tracks])]: Playlists nach Navidrome; tracks: alle Tracks mit Datei (mit
    id, path, artist, title, album, duration, favorite, rating); owned {Name: ID}; base: Stand
    der Favoriten/Bewertungen. options: scan (bool), die Schalter aus choice(),
    theirs_win (siehe plan_ratings).
    progress(Text, Anteil oder None). Gibt ein dict für summary() und die Übernahme zurück."""
    say = progress or (lambda _text, _fraction=None: None)
    say("Verbinde …")
    client.ping()
    if options.get("scan"):
        client.start_scan()
        started = time.monotonic()
        time.sleep(1)
        while client.scanning():
            if time.monotonic() - started > SCAN_TIMEOUT:
                raise NavidromeError("Der Scan dauert zu lange; bitte später erneut abgleichen.")
            say("Navidrome scannt …")
            time.sleep(1)
    songs = client.songs(lambda n: say(f"Lese Tracks aus Navidrome … {n}"))
    info = {}
    matched, missing, ambiguous, real = match_tracks(tracks, songs, info)
    done = []

    def log(name):
        done.append(name)
        say(f"Playlists: {name}", len(done) / max(len(entries), 1))
    if options.get("playlists", True):
        new_owned, report = sync_playlists(client, entries, matched, owned, log)
    else:                                               # dort bleibt alles, wie es ist
        new_owned, report = dict(owned or {}), None
    result = {"owned": new_owned, "report": report, "missing": missing, "ambiguous": ambiguous,
              "real": real, "songs": len(songs), "matched": len(matched),
              "duplicates": info["duplicates"], "examples": info["examples"],
              "ratings": None, "imported": None}

    if options.get("ratings_pull") or options.get("ratings_push"):
        say("Favoriten und Bewertungen …")
        by_id = {s.get("id"): s for s in songs}
        local = {t.id: (bool(t.favorite), int(t.rating or 0)) for t in tracks}
        here, star, rate, new_base = plan_ratings(local, matched, by_id, base,
                                                      options.get("theirs_win", (False, False)),
                                                      pull=options["ratings_pull"], push=options["ratings_push"])
        failed = []
        for on in (True, False):
            ids = [sid for sid, fav in star.items() if fav == on]
            try:
                client.star(ids, on)
            except NavidromeError as err:
                failed.append(str(err))
                for tid, sid in matched.items():        # beim nächsten Mal erneut versuchen
                    if sid in ids:
                        new_base.pop(tid, None)
        for sid, stars in rate.items():
            try:
                client.set_rating(sid, stars)
            except NavidromeError as err:
                failed.append(str(err))
        result["ratings"] = {"here": here, "stars": len(star), "rated": len(rate),
                             "base": new_base, "failed": failed[:3]}

    if options.get("import"):
        say("Playlists aus Navidrome …")
        mine = set(new_owned.values())
        track_of = {}
        for tid, sid in matched.items():
            track_of.setdefault(sid, tid)
        imported, unknown = [], 0
        for playlist in client.playlists():
            pid = playlist.get("id")
            if pid in mine or (playlist.get("owner") and playlist.get("owner") != client.user):
                continue
            ids = []
            for sid in client.playlist_song_ids(pid):
                if sid in track_of:
                    ids.append(track_of[sid])
                else:
                    unknown += 1
            imported.append((playlist.get("name") or "Playlist", list(dict.fromkeys(ids))))
        result["imported"] = {"lists": imported, "unknown": unknown}
    return result


def summary(result):
    """Text zum Ergebnis von run()."""
    r = result["report"]
    text = ""
    if r is not None:
        parts = [f"{r['created']} angelegt", f"{r['updated']} aktualisiert", f"{r['unchanged']} unverändert"]
        if r["deleted"]:
            parts.append(f"{r['deleted']} gelöscht")
        text = "Playlists nach Navidrome: " + ", ".join(parts) + ". "
    text += (f"{result['matched']} Tracks zugeordnet (Navidrome hat {result['songs']}),"
             f" über {'den Pfad' if result['real'] else 'Artist und Titel'}.")
    n = result.get("duplicates", 0)
    if n:
        text += (f" {n} davon {'liegt' if n == 1 else 'liegen'} in Navidrome mehrfach "
                 "(gleiche Aufnahme; genommen wurde die Datei mit dem passendsten Pfad).")
    lists = []
    n = len(result["missing"])
    if n:
        lists.append(f"{n} {'fehlt' if n == 1 else 'fehlen'} in Navidrome")
    n = len(result["ambiguous"])
    if n:
        lists.append(f"{n} {'ist' if n == 1 else 'sind'} unklar zugeordnet")
    if lists:
        text += " " + " und ".join(lists) + " (siehe „Abgleich → Navidrome“)."
    if result["ambiguous"] and not result["real"]:
        text += (" Unklar heißt meist: Navidrome hat die Datei mehrfach (z. B. Original und "
                 "Kopie). Abhilfe: in Navidrome unter „Players“ bei „back2back [Back2Back]“ "
                 "„Report Real Path“ einschalten und erneut abgleichen.")
    n = r["skipped"] if r is not None else 0
    if n:
        text += f" {n} Playlist-{'Eintrag' if n == 1 else 'Einträge'} ohne Navidrome-Track übersprungen."
    ratings = result.get("ratings")
    if ratings:
        here, out = len(ratings["here"]), ratings["stars"] + ratings["rated"]
        if here or out:
            text += (f"\nFavoriten/Bewertungen: {here} hier übernommen, "
                     f"{out} nach Navidrome geschrieben.")
        else:
            text += "\nFavoriten/Bewertungen: nichts zu übertragen."
        for message in ratings["failed"]:
            text += f"\nFavoriten/Bewertungen: {message}"
    imported = result.get("imported")
    if imported and imported["lists"]:
        n = len(imported["lists"])
        text += f"\n{n} Playlist{'' if n == 1 else 's'} aus Navidrome unter „Abgleich → Navidrome“"
        n = imported["unknown"]
        text += f" ({n} {'Eintrag' if n == 1 else 'Einträge'} ohne Track hier übergangen)." if n else "."
    for local, paths in result.get("examples") or []:
        text += f"\nUnklar: {local}\n  in Navidrome: " + "\n  in Navidrome: ".join(paths)
    for name, message in r["failed"] if r is not None else ():
        text += f"\n„{name}“: {message}"
    return text
