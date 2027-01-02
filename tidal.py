"""Abgleich mit Tidal über die offizielle TIDAL API (https://openapi.tidal.com/v2, JSON:API).

Anmeldung: OAuth 2.0 „Authorization Code mit PKCE“ (ohne Client-Secret). Die Client-ID kommt aus
dem Tidal-Entwicklerportal (developer.tidal.com, Dashboard); dort muss auch die
Rücksprungadresse eingetragen sein, auf der diese App kurz lauscht (Standard REDIRECT_DEFAULT).
Die Tokens liegen in einer eigenen Datei je Gerät (nicht in der Mediathek, nicht im
Netzwerk-Abgleich).

Gelesen werden die Lieblingstracks („Favoriten“, userCollectionTracks) und die eigenen Playlists
mit ihren Tracks. Artist- und Album-Namen kommen über /tracks?include=artists,albums in Gruppen
zu 20 nach. Zuordnung zur Mediathek: ISRC, sonst Artist und Titel (purchases.same_song).

Dieses Modul kennt kein GTK; Netzwerkzugriffe laufen über urllib und sind für Tests über
Client.fetch ersetzbar.
"""
import base64
import datetime
import hashlib
import http.server
import json
import os
import re
import secrets
import uuid
import socket
import time
import urllib.error
import urllib.parse
import urllib.request

import purchases

API = "https://openapi.tidal.com/v2"
AUTHORIZE_URL = "https://login.tidal.com/authorize"
TOKEN_URL = "https://auth.tidal.com/v1/oauth2/token"
SCOPES = "collection.read playlists.read playlists.write user.read"
WRITE_SCOPE = "playlists.write"
REDIRECT_DEFAULT = "http://localhost:8765/callback"
CLIENT_SETTING = "tidal_client_id"
REDIRECT_SETTING = "tidal_redirect"
SKIP_SETTING = "tidal_skip"              # Tidal-ids der abgewählten Listen
PULL_SETTING = "tidal_pull"              # die gewählten Listen holen (Vorgabe: ja)
PUSH_SETTING = "tidal_push"              # die gewählten Playlists nach Tidal schreiben (Vorgabe: ja)
WISHLIST_SETTING = "tidal_wishlist"      # unbekannte Tracks auf die Wunschliste
MARKS_SETTING = "tidal_marks"            # Häkchen der Playlists, die nach Tidal gehen (checktree)
PUSHED_SETTING = "tidal_pushed"          # {Name in Tidal: Tidal-id} der von hier angelegten Playlists
WRITE_CHUNK = 50                         # Einträge je Anfrage beim Hinzufügen und Entfernen
PUSH_DESCRIPTION = "Aus Back2Back"
KEEP_SETTING = "tidal_keep"              # von hier angelegte Playlists, die trotzdem gelesen werden
FAVORITES = "favorites"                  # Schlüssel der Lieblingstracks unter den Listen
FAVORITES_TITLE = "Favoriten"
BATCH = 20                               # filter[id] erlaubt höchstens 20 ids
LOGIN_TIMEOUT = 300                      # Sekunden, die auf die Rückkehr aus dem Browser gewartet wird


class TidalError(Exception):
    pass


class LoginRequired(TidalError):
    """Keine (gültigen) Tokens: neu anmelden."""


# ---------- Anmeldung (PKCE) ----------
def new_pkce():
    """(code_verifier, code_challenge) nach RFC 7636 (S256)."""
    verifier = base64.urlsafe_b64encode(secrets.token_bytes(48)).rstrip(b"=").decode()
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


def authorize_url(client_id, redirect, challenge, state):
    query = urllib.parse.urlencode({
        "response_type": "code", "client_id": client_id, "redirect_uri": redirect,
        "scope": SCOPES, "code_challenge_method": "S256", "code_challenge": challenge, "state": state})
    return f"{AUTHORIZE_URL}?{query}"


def redirect_port(redirect):
    """(Host, Port, Pfad) der Rücksprungadresse; nur http auf localhost/127.0.0.1."""
    parts = urllib.parse.urlsplit(redirect)
    if parts.scheme != "http" or parts.hostname not in ("localhost", "127.0.0.1") or not parts.port:
        raise TidalError("Die Rücksprungadresse muss die Form http://localhost:PORT/pfad haben.")
    return parts.hostname, parts.port, parts.path or "/"


def wait_for_code(redirect, state, cancelled=lambda: False, timeout=LOGIN_TIMEOUT, ready=None):
    """Lauscht auf der Rücksprungadresse, bis der Browser mit ?code=…&state=… zurückkommt.
    Gibt den Code zurück; TidalError bei Fehler, Abbruch oder Zeitüberschreitung. ready() wird
    aufgerufen, sobald der Port offen ist (dann kann der Browser starten)."""
    host, port, path = redirect_port(redirect)
    result = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            parts = urllib.parse.urlsplit(self.path)
            if parts.path != path:
                self.send_error(404)
                return
            query = dict(urllib.parse.parse_qsl(parts.query))
            result.update(query)
            ok = "code" in query and query.get("state") == state
            body = ("<h2>Back2Back ist mit Tidal verbunden.</h2><p>Dieses Fenster kann geschlossen werden.</p>"
                    if ok else "<h2>Anmeldung bei Tidal fehlgeschlagen.</h2>").encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args):
            pass

    try:
        server = http.server.HTTPServer((host if host != "localhost" else "127.0.0.1", port), Handler)
    except OSError as err:
        raise TidalError(f"Port {port} für die Rücksprungadresse ist belegt ({err}).") from err
    server.timeout = 0.5
    if ready is not None:
        ready()
    deadline = time.monotonic() + timeout
    try:
        while not result and not cancelled() and time.monotonic() < deadline:
            server.handle_request()
    finally:
        server.server_close()
    if cancelled():
        raise TidalError("Anmeldung abgebrochen.")
    if not result:
        raise TidalError("Keine Antwort aus dem Browser (Zeit abgelaufen).")
    if result.get("state") != state:
        raise TidalError("Die Antwort aus dem Browser passt nicht zu dieser Anmeldung.")
    if "code" not in result:
        raise TidalError("Tidal hat die Anmeldung abgelehnt: "
                         + result.get("error_description", result.get("error", "unbekannter Fehler")))
    return result["code"]


def _post_form(url, fields):
    data = urllib.parse.urlencode(fields).encode()
    request = urllib.request.Request(url, data=data, headers={
        "Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.load(response)
    except urllib.error.HTTPError as err:
        detail = err.read().decode("utf-8", "replace")[:300]
        if err.code in (400, 401):
            raise LoginRequired(f"Tidal: {err.code} {detail}") from err
        raise TidalError(f"Tidal: {err.code} {detail}") from err
    except (urllib.error.URLError, OSError, ValueError) as err:
        raise TidalError(f"Tidal nicht erreichbar: {err}") from err


def _tokens(answer, old=None):
    if "access_token" not in answer:
        raise LoginRequired("Tidal hat kein Zugriffstoken geliefert.")
    tokens = dict(old or {})
    tokens["access_token"] = answer["access_token"]
    if answer.get("refresh_token"):
        tokens["refresh_token"] = answer["refresh_token"]
    tokens["expires_at"] = time.time() + float(answer.get("expires_in") or 3600)
    if answer.get("user_id"):
        tokens["user_id"] = str(answer["user_id"])
    return tokens


def exchange_code(client_id, redirect, code, verifier, post=_post_form):
    tokens = _tokens(post(TOKEN_URL, {"grant_type": "authorization_code", "client_id": client_id,
                                      "code": code, "redirect_uri": redirect, "code_verifier": verifier}))
    tokens["requested"] = SCOPES             # bei älteren Anmeldungen fehlt das Schreibrecht
    return tokens


def can_write(tokens):
    return WRITE_SCOPE in (tokens.get("requested") or "").split()


def refresh(client_id, tokens, post=_post_form):
    if not tokens.get("refresh_token"):
        raise LoginRequired("Keine Anmeldung bei Tidal gespeichert.")
    return _tokens(post(TOKEN_URL, {"grant_type": "refresh_token", "client_id": client_id,
                                    "refresh_token": tokens["refresh_token"]}), tokens)


def load_tokens(path):
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def save_tokens(path, tokens):
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)     # nur für den Benutzer lesbar
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(tokens, fh)
    os.replace(tmp, path)


def forget_tokens(path):
    try:
        os.remove(path)
    except OSError:
        pass


# ---------- API ----------
class Client:
    """Lesender Zugriff auf die TIDAL API mit automatischem Erneuern des Tokens."""

    def __init__(self, client_id, tokens, on_tokens=None, post=_post_form):
        self.client_id = client_id
        self.tokens = dict(tokens)
        self.on_tokens = on_tokens or (lambda tokens: None)
        self.post = post
        self.country = ""

    def _token(self, force=False):
        if force or not self.tokens.get("access_token") or self.tokens.get("expires_at", 0) < time.time() + 60:
            self.tokens = refresh(self.client_id, self.tokens, self.post)
            self.on_tokens(self.tokens)
        return self.tokens["access_token"]

    def fetch(self, url, token, method="GET", body=None, key=None):
        """Anfrage mit Token -> (Status, JSON oder None, Retry-After). body: JSON-Inhalt,
        key: Idempotency-Key (gleich bei Wiederholungen, damit nichts doppelt passiert)."""
        headers = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.api+json"}
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/vnd.api+json"
        if key:
            headers["Idempotency-Key"] = key
        request = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                raw = response.read()
                return response.status, json.loads(raw) if raw.strip() else {}, 0
        except urllib.error.HTTPError as err:
            retry = err.headers.get("Retry-After") if err.headers else None
            try:
                retry = float(retry) if retry else 0
            except ValueError:
                retry = 0
            return err.code, None, retry
        except (urllib.error.URLError, OSError, ValueError) as err:
            raise TidalError(f"Tidal nicht erreichbar: {err}") from err

    def get(self, path, params=None):
        return self.request("GET", path, params)

    def request(self, method, path, params=None, body=None):
        url = path if path.startswith("http") else API + path
        if params:
            url += ("&" if "?" in url else "?") + urllib.parse.urlencode(params, doseq=True)
        key = str(uuid.uuid4()) if method != "GET" else None
        token, refreshed, tries = self._token(), False, 0
        while True:
            status, data, retry = self.fetch(url, token, method, body, key)
            if 200 <= status < 300 and data is not None:
                return data
            if status == 401 and not refreshed:
                token, refreshed = self._token(force=True), True
                continue
            if status == 429 and tries < 5:                 # zu viele Anfragen: kurz warten
                tries += 1
                time.sleep(min(retry or 2 ** tries, 30))
                continue
            if status == 401:
                raise LoginRequired("Tidal lehnt die Anmeldung ab.")
            if status == 403 and method != "GET":
                raise LoginRequired("Tidal erlaubt das Schreiben von Playlists nicht (Berechtigung "
                                    f"{WRITE_SCOPE} im Entwicklerportal und bei der Anmeldung).")
            raise TidalError(f"Tidal antwortet mit Status {status} ({path}).")

    def pages(self, path, params=None):
        """Alle Seiten einer Liste: (data, included) aneinandergehängt."""
        data, included = [], []
        doc = self.get(path, params)
        while True:
            data += doc.get("data") or []
            included += doc.get("included") or []
            following = (doc.get("links") or {}).get("next")
            if not following:
                return data, included
            if following.startswith("/"):                  # relativ, mit oder ohne „/v2“ vorn
                parts = urllib.parse.urlsplit(API)
                prefix = parts.path.rstrip("/")
                origin = f"{parts.scheme}://{parts.netloc}"
                following = (origin + following if prefix and following.startswith(prefix + "/")
                             else API + following)
            doc = self.get(following)

    # --- Inhalte ---
    def me(self):
        doc = self.get("/users/me")
        user = doc.get("data") or {}
        self.country = (user.get("attributes") or {}).get("country", "") or ""
        if user.get("id"):
            self.tokens["user_id"] = str(user["id"])
        return user

    def favorites(self):
        """Tidal-ids der Lieblingstracks (neueste zuerst)."""
        data, _inc = self.pages("/userCollectionTracks/me/relationships/items", {"locale": "de-DE"})
        return [item["id"] for item in data if item.get("type") == "tracks"]

    def playlists(self):
        """[(id, Name)] der eigenen Playlists."""
        params = {"filter[owners.id]": self.tokens.get("user_id") or "me", "sort": "name"}
        if self.country:
            params["countryCode"] = self.country
        data, _inc = self.pages("/playlists", params)
        return [(item["id"], (item.get("attributes") or {}).get("name") or "Playlist") for item in data]

    def playlist_items(self, playlist_id):
        params = {"countryCode": self.country} if self.country else None
        data, _inc = self.pages(f"/playlists/{playlist_id}/relationships/items", params)
        return [item["id"] for item in data if item.get("type") == "tracks"]

    def tracks(self, ids):
        """{Tidal-id: TidalTrack} mit Artists und Album (in Gruppen zu BATCH)."""
        out = {}
        ids = list(dict.fromkeys(ids))
        for start in range(0, len(ids), BATCH):
            params = {"filter[id]": ids[start:start + BATCH], "include": ["artists", "albums"]}
            if self.country:
                params["countryCode"] = self.country
            doc = self.get("/tracks", params)
            out.update(parse_tracks(doc))
        return out


    # --- Schreiben ---
    def create_playlist(self, name):
        doc = self.request("POST", "/playlists", body={"data": {"type": "playlists", "attributes": {
            "name": name[:250], "description": PUSH_DESCRIPTION, "accessType": "UNLISTED"}}})
        return (doc.get("data") or {}).get("id")

    def playlist_entries(self, playlist_id):
        """[(Tidal-Track-id, itemId)] einer Playlist in ihrer Reihenfolge."""
        params = {"countryCode": self.country} if self.country else None
        data, _inc = self.pages(f"/playlists/{playlist_id}/relationships/items", params)
        return [(item["id"], (item.get("meta") or {}).get("itemId", ""))
                for item in data if item.get("type") == "tracks"]

    def set_playlist(self, playlist_id, track_ids):
        """Ersetzt den Inhalt einer Playlist (nichts, wenn er schon stimmt). Gibt True zurück,
        wenn sich etwas geändert hat."""
        current = self.playlist_entries(playlist_id)
        if [tid for tid, _item in current] == list(track_ids):
            return False
        path = f"/playlists/{playlist_id}/relationships/items"
        gone = [{"id": tid, "type": "tracks", "meta": {"itemId": item}} for tid, item in current if item]
        for start in range(0, len(gone), WRITE_CHUNK):
            self.request("DELETE", path, body={"data": gone[start:start + WRITE_CHUNK]})
        new = [{"id": tid, "type": "tracks"} for tid in track_ids]
        for start in range(0, len(new), WRITE_CHUNK):
            self.request("POST", path, body={"data": new[start:start + WRITE_CHUNK],
                                             "meta": {"onDuplicates": "ADD"}})
        return True

    def find_isrcs(self, isrcs):
        """{ISRC: Tidal-Track-id} (je ISRC ein Track, in Gruppen zu BATCH)."""
        out = {}
        isrcs = list(dict.fromkeys(i for i in isrcs if i))
        for start in range(0, len(isrcs), BATCH):
            params = {"filter[isrc]": isrcs[start:start + BATCH]}
            if self.country:
                params["countryCode"] = self.country
            doc = self.get("/tracks", params)
            for res in doc.get("data") or []:
                isrc = ((res.get("attributes") or {}).get("isrc") or "").upper()
                if res.get("type") == "tracks" and isrc and isrc not in out:
                    out[isrc] = res["id"]
        return out


def push(client, playlists, known, pushed, existing, progress=lambda text: None):
    """Schreibt Playlists nach Tidal.

    playlists: [(Name, [Track])], known: {Track-id: Tidal-id} aus dem Lesen, pushed: {Name:
    Tidal-id} der früher von hier angelegten Playlists, existing: Tidal-ids, die es noch gibt.
    Gibt (pushed neu, Bericht) zurück; Bericht: created, updated, unchanged, missing
    (Tracks ohne Tidal-Treffer, je Name)."""
    lookup = [t.isrc for _name, tracks in playlists for t in tracks if t.id not in known and t.isrc]
    if lookup:
        progress(f"{len(set(lookup))} Tracks per ISRC suchen …")
        by_isrc = client.find_isrcs(lookup)
    else:
        by_isrc = {}
    pushed = dict(pushed)
    report = {"created": 0, "updated": 0, "unchanged": 0, "missing": {}}
    for name, tracks in playlists:
        ids, missing = [], []
        for track in tracks:
            tid = known.get(track.id) or by_isrc.get(track.isrc)
            if tid:
                ids.append(tid)
            else:
                missing.append(track)
        if missing:
            report["missing"][name] = missing
        progress(f"Playlist „{name}“ schreiben …")
        pid = pushed.get(name)
        if pid not in existing:
            pid = client.create_playlist(name)
            if not pid:
                raise TidalError(f"Tidal hat die Playlist „{name}“ nicht angelegt.")
            pushed[name] = pid
            report["created"] += 1
            if ids:
                client.set_playlist(pid, ids)
        elif client.set_playlist(pid, ids):
            report["updated"] += 1
        else:
            report["unchanged"] += 1
    return pushed, report


# ---------- Umwandeln ----------
class TidalTrack:
    __slots__ = ("id", "title", "artist", "album", "isrc", "duration", "bpm", "key")

    def __init__(self, id, title="", artist="", album="", isrc="", duration=0, bpm=0.0, key=""):
        self.id, self.title, self.artist, self.album = id, title, artist, album
        self.isrc, self.duration, self.bpm, self.key = isrc, duration, bpm, key


def parse_duration(text):
    """ISO-8601-Dauer („PT3M20S“, „PT1H2M3.5S“) in ganzen Sekunden."""
    m = re.fullmatch(r"P(?:\d+D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:([\d.]+)S)?", text or "")
    if not m:
        return 0
    hours, minutes, seconds = (float(g) if g else 0 for g in m.groups())
    return int(round(hours * 3600 + minutes * 60 + seconds))


KEY_NAMES = {"C": "C", "CSharp": "C#", "D": "D", "Eb": "Eb", "E": "E", "F": "F", "FSharp": "F#",
             "G": "G", "Ab": "Ab", "A": "A", "Bb": "Bb", "B": "B"}


def parse_key(key, scale):
    note = KEY_NAMES.get(key or "")
    if not note or scale not in ("MAJOR", "MINOR"):
        return ""
    return note + ("m" if scale == "MINOR" else "")


def parse_tracks(doc):
    """Tracks eines /tracks-Dokuments mit aufgelösten Artists und Album."""
    names = {}
    for res in doc.get("included") or []:
        attrs = res.get("attributes") or {}
        names[(res.get("type"), res.get("id"))] = attrs.get("name") or attrs.get("title") or ""
    out = {}
    for res in doc.get("data") or []:
        if res.get("type") != "tracks":
            continue
        attrs = res.get("attributes") or {}
        rel = res.get("relationships") or {}

        def related(kind):
            data = (rel.get(kind) or {}).get("data") or []
            return [names.get((d.get("type"), d.get("id")), "") for d in data]
        title = attrs.get("title") or ""
        if attrs.get("version"):
            title = f"{title} ({attrs['version']})"
        artists = [n for n in related("artists") if n]
        albums = [n for n in related("albums") if n]
        out[res["id"]] = TidalTrack(
            res["id"], title=title, artist=", ".join(artists), album=albums[0] if albums else "",
            isrc=(attrs.get("isrc") or "").upper(), duration=parse_duration(attrs.get("duration")),
            bpm=float(attrs.get("bpm") or 0), key=parse_key(attrs.get("key"), attrs.get("keyScale")))
    return out


def load_all(client, progress=lambda text: None):
    """Alles, was der Abgleich braucht: {"lists": [(Schlüssel, Titel, [Tidal-ids])],
    "tracks": {Tidal-id: TidalTrack}}. Die Favoriten stehen vorn."""
    progress("Anmeldung prüfen …")
    client.me()
    progress("Favoriten laden …")
    lists = [(FAVORITES, FAVORITES_TITLE, client.favorites())]
    for pid, name in client.playlists():
        progress(f"Playlist „{name}“ laden …")
        lists.append((pid, name, client.playlist_items(pid)))
    wanted = [tid for _key, _title, ids in lists for tid in ids]
    progress(f"{len(set(wanted))} Tracks laden …")
    return {"lists": lists, "tracks": client.tracks(wanted)}


# ---------- Zuordnen ----------
def match(tt, library_tracks):
    """Track der Mediathek zu einem Tidal-Track: gleiche ISRC, sonst eindeutig gleicher Artist
    und Titel (ohne „(Original Mix)“)."""
    if tt.isrc:
        for track in library_tracks:
            if track.isrc == tt.isrc:
                return track
    found = [t for t in library_tracks if not (t.isrc and tt.isrc) and purchases.same_song(tt, t)]
    return found[0] if len(found) == 1 else None


def plan(data, library_tracks, selected):
    """Was der Abgleich tut. selected: Schlüssel der gewählten Listen.
    Gibt {"matched": {Tidal-id: Track}, "new": [TidalTrack], "lists": [(Titel, [Tidal-ids])]}"""
    matched, new, seen = {}, [], set()
    lists = [(title, ids) for key, title, ids in data["lists"] if key in selected]
    for _title, ids in lists:
        for tid in ids:
            if tid in seen or tid not in data["tracks"]:
                continue
            seen.add(tid)
            tt = data["tracks"][tid]
            track = match(tt, library_tracks)
            if track is not None:
                matched[tid] = track
            else:
                new.append(tt)
    return {"matched": matched, "new": new, "lists": lists}


def wanted_track_props(tt):
    """Eigenschaften eines neuen Wunschliste-Tracks aus einem Tidal-Track."""
    return {"title": tt.title or "Unbekannt", "artist": tt.artist, "album": tt.album, "isrc": tt.isrc,
            "duration": tt.duration, "bpm": tt.bpm, "musical_key": tt.key,
            "date_added": datetime.date.today().isoformat()}
