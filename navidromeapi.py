"""Abgleich mit einem Navidrome-Server über die Subsonic-/OpenSubsonic-API.

Stufe 1: Verbindung, Zuordnung der Tracks, Playlists nach Navidrome (anlegen, ersetzen, löschen)
und auf Wunsch ein Scan vorab.

Anmeldung: Subsonic-Token. Gespeichert wird nicht das Passwort, sondern Salt und
md5(Passwort + Salt); das bleibt auf diesem Gerät (nicht im Netzwerk-Abgleich).

Zuordnung (match_tracks):
1. Pfad, wenn Navidrome echte Pfade meldet (in Navidrome unter „Players“ bei „back2back
   [Back2Back]“ „Report Real Path“ einschalten). Auf Wunsch wird der Anfang des lokalen Pfads
   ersetzt (path_mapper), sonst zählt das gleiche Pfadende.
2. Sonst Artist + Titel (ohne Groß-/Kleinschreibung und Akzente), bei mehreren Treffern
   zusätzlich Dauer (±2 s) und Album. Bleiben mehrere: „Unklar zugeordnet“.

Playlists: angelegt werden nur Playlists unter dem gemerkten Namen -> ID (owned); nur diese
werden ersetzt oder gelöscht. Fremde Playlists in Navidrome bleiben unberührt.
"""
import hashlib
import json
import secrets
import unicodedata
import urllib.error
import urllib.parse
import urllib.request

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
FROM_SETTING = "navidrome_path_from"     # Pfadanfang hier (leer = Basis-Pfad) ...
TO_SETTING = "navidrome_path_to"         # ... und auf dem Server (leer = nicht ersetzen)


def configured(settings):
    """Server und Benutzer eingetragen und ein Token gespeichert?"""
    return bool(settings.get(URL_SETTING) and settings.get(USER_SETTING)
                and (settings.get(AUTH_SETTING) or {}).get("token"))


def path_mapper(path_from, path_to):
    """Lokaler Pfad -> Pfad auf dem Server (Anfang path_from durch path_to ersetzt) oder None,
    wenn nichts zu ersetzen ist (dann zählt der gleiche Pfad bzw. das Pfadende)."""
    if not (path_from and path_to):
        return None
    import m3uexport
    return m3uexport.make_path_mapper("", "replace", path_from, path_to)


class NavidromeError(Exception):
    """Fehler mit einer Meldung für die Oberfläche."""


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
            raise NavidromeError(f"Server nicht erreichbar: {err.reason}") from err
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


def match_tracks(tracks, songs, mapper=None, info=None):
    """Ordnet Tracks (mit Audiodatei) den Navidrome-Tracks zu.
    mapper(lokaler Pfad) -> Pfad auf dem Server oder None (siehe path_mapper);
    nur genutzt, wenn der Server echte Pfade meldet. Meldet er sie, zählt außerdem das Ende des
    Pfads: der Kandidat, dessen Pfad mit den meisten Bestandteilen gleich endet (mindestens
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
            target = mapper(track.path) if mapper is not None else track.path
            song = by_path.get(unicodedata.normalize("NFC", target)) if target else None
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
