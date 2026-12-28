"""Cover: woher das Bild eines Tracks oder einer Platte kommt.

Eigene Ablage: Ordner cover/ neben der Mediathek. Track.cover und Copy.cover nennen die Datei darin. Sie
heißt nach der Prüfsumme des Bildes: gleiche Bilder liegen nur einmal dort, und eine Datei ändert sich nie.
Ersetzte Bilder bleiben liegen, weil Sicherungen der Mediathek noch auf sie verweisen.

cover.png: das Bild im Ordner der Audiodatei, gemeinsam für alle Tracks darin. Back2Back schreibt sie nur im
Basis-Pfad (auch andere Programme wie Navidrome zeigen sie); anderswo wird sie nur gelesen.

Angezeigt wird das erste vorhandene Bild aus sources(track) bzw. unit_sources(unit).
"""
import hashlib
import os
import re
import threading
import time

import gi
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, GLib

try:
    gi.require_version("GdkPixbuf", "2.0")
    from gi.repository import GdkPixbuf
except (ImportError, ValueError):
    GdkPixbuf = None

COVER_NAME = "cover.png"
STORE_FOLDER = "cover"
STORE_SIZE = 1000                # längste Kante in der Ablage (Pixel)
STORE_BYTES = 600_000            # kleinere Bilder werden unverändert abgelegt
STORED_NAME = re.compile(r"[0-9a-f]{40}\.(?:jpg|png)")
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"

_cache = {}        # Pfad -> (Änderungszeit, Textur)

# Dateisystem-Abfragen beim Anzeigen sparen: GTK legt bei jedem Wechsel rund 200 Tabellenzeilen
# an, jede fragte nach cover.png und dessen Änderungszeit. Beides gilt CHECK_SECONDS lang.
CHECK_SECONDS = 30
_folder_cover = {}     # Ordner -> (geprüft um, Pfad der cover.png oder "")
_mtimes = {}           # Pfad -> (geprüft um, Änderungszeit oder None)
_checks = 0            # erhöht sich mit forget(): Was der Hintergrund davor geprüft hat, gilt nicht mehr


def cover_in(folder):
    """Pfad der cover.png im Ordner oder "" (zwischengespeichert)."""
    now = time.monotonic()
    hit = _folder_cover.get(folder)
    if hit is not None and now - hit[0] < CHECK_SECONDS:
        return hit[1]
    candidate = os.path.join(folder, COVER_NAME)
    path = candidate if os.path.isfile(candidate) else ""
    _folder_cover[folder] = (now, path)
    return path


def _mtime(path):
    now = time.monotonic()
    hit = _mtimes.get(path)
    if hit is not None and now - hit[0] < CHECK_SECONDS:
        return hit[1]
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        mtime = None
    _mtimes[path] = (now, mtime)
    return mtime


def forget(folder=None):
    """Zwischengespeicherte Prüfungen vergessen (eines Ordners oder alle), z. B. nach neuem Cover."""
    global _checks
    _checks += 1
    if folder is None:
        _folder_cover.clear()
        _mtimes.clear()
        return
    _folder_cover.pop(folder, None)
    _mtimes.pop(os.path.join(folder, COVER_NAME), None)


# ---------- Eigene Ablage ----------
_store = ""                      # Ordner der Ablage, siehe set_store


def set_store(folder):
    """Ordner der Ablage festlegen (beim Start); angelegt wird er mit dem ersten Bild."""
    global _store
    _store = folder


def store_folder():
    return _store


def stored_path(name):
    """Pfad eines Bildes der Ablage, "" ohne Namen oder bei einem ungültigen (er kann aus dem Netzwerk
    kommen und darf nicht aus dem Ordner hinausführen)."""
    return os.path.join(_store, name) if _store and name and STORED_NAME.fullmatch(name) else ""


def _shrink(data):
    """(Bilddaten, Endung) für die Ablage: höchstens STORE_SIZE Pixel, JPEG oder (mit Transparenz) PNG."""
    if GdkPixbuf is None:
        try:
            return Gdk.Texture.new_from_bytes(GLib.Bytes.new(data)).save_to_png_bytes().get_data(), ".png"
        except GLib.Error as err:
            raise OSError(f"Bild nicht lesbar: {err.message}") from err
    loader = GdkPixbuf.PixbufLoader()
    try:
        try:
            loader.write(data)
        finally:
            loader.close()                                  # auch nach einem Fehler nötig
        loaded = loader.get_pixbuf()
        if loaded is None:
            raise OSError("Bild nicht lesbar.")
        turned = (loaded.get_option("orientation") or "1") != "1"
        pixbuf = loaded.apply_embedded_orientation() or loaded
        width, height = pixbuf.get_width(), pixbuf.get_height()
        known = ".png" if data.startswith(PNG_SIGNATURE) else ".jpg" if data.startswith(b"\xff\xd8\xff") else ""
        scale = STORE_SIZE / max(width, height)
        if known and scale >= 1 and not turned and len(data) <= STORE_BYTES:
            return data, known
        if scale < 1:
            pixbuf = pixbuf.scale_simple(max(1, round(width * scale)), max(1, round(height * scale)),
                                         GdkPixbuf.InterpType.BILINEAR)
        if pixbuf.get_has_alpha():
            _ok, out = pixbuf.save_to_bufferv("png", [], [])
            return bytes(out), ".png"
        _ok, out = pixbuf.save_to_bufferv("jpeg", ["quality"], ["90"])
        return bytes(out), ".jpg"
    except GLib.Error as err:
        raise OSError(f"Bild nicht lesbar: {err.message}") from err


def store(data):
    """Legt Bilddaten (png, jpg …) in der Ablage ab und gibt den Namen für Track.cover/Copy.cover zurück.
    Wirft OSError, wenn das Bild nicht lesbar ist oder nicht geschrieben werden kann."""
    if not _store:
        raise OSError("Es ist keine Ablage für Cover eingerichtet.")
    digest = hashlib.sha1(data).hexdigest()
    for ending in (".jpg", ".png"):
        if os.path.isfile(os.path.join(_store, digest + ending)):
            return digest + ending
    out, ending = _shrink(data)
    os.makedirs(_store, exist_ok=True)
    dest = os.path.join(_store, digest + ending)
    tmp = f"{dest}.{threading.get_ident()}.tmp"
    with open(tmp, "wb") as fh:
        fh.write(out)
    os.replace(tmp, dest)
    _mtimes.pop(dest, None)
    return digest + ending


def store_file(path):
    """Wie store, mit einer Bilddatei."""
    with open(path, "rb") as fh:
        return store(fh.read())


def sources(track):
    """Mögliche Bilder eines Tracks, das erste vorhandene gilt: sein eigenes, die cover.png neben der
    Audiodatei, das eines Exemplars (zuerst das maßgebliche). Liste von ("file"|"folder", Pfad)."""
    found = [("file", stored_path(track.cover))]
    if track.path:
        found.append(("folder", os.path.dirname(track.path)))
    primary = track.primary_copy()
    found += [("file", stored_path(copy.cover))
              for copy in sorted(track.copies, key=lambda c: (c is not primary, c.status != "owned"))]
    return list(dict.fromkeys(entry for entry in found if entry[1]))


def unit_sources(unit):
    """Wie sources für ein Album-Exemplar (inventory.Unit): das Bild der Platte, sonst das eines Tracks."""
    own = stored_path(unit.value("cover") or "")
    track = next((t for t in unit.tracks if t.path), None) or unit.tracks[0]
    return list(dict.fromkeys(([("file", own)] if own else []) + sources(track)))


def album_mates(track, tracks):
    """Die übrigen Tracks desselben Albums. Ohne Album-Interpret kann ein Titel wie „Untitled“ zu mehreren
    Alben gehören: Dann zählen nur derselbe Artist, derselbe Ordner oder eine gemeinsame Compilation."""
    import inventory
    key = inventory.album_key(track)
    if not track.album:
        return []
    return [t for t in tracks if t is not track and inventory.album_key(t) == key and (
        track.album_artist or t.artist.casefold() == track.artist.casefold() or (t.compilation and track.compilation)
        or (t.path and track.path and os.path.dirname(t.path) == os.path.dirname(track.path)))]


def path_of(track):
    """Pfad des Bildes, das für den Track gilt, oder ""."""
    for kind, path in sources(track):
        path = path if kind == "file" else cover_in(path)
        if path and _mtime(path) is not None:
            return path
    return ""


def request_first(found, callback):
    """Vorschaubild der ersten Quelle (siehe sources), die eines hat: callback(textur_oder_None)."""
    if not found:
        callback(None)
        return
    kind, path = found[0]
    ask = request_thumbnail if kind == "file" else request_folder_thumbnail
    ask(path, lambda texture: callback(texture) if texture is not None else request_first(found[1:], callback))


def load_texture(path):
    """Gdk.Texture für ein Bild oder None; wird zwischengespeichert, bis sich die Datei ändert."""
    if not path:
        return None
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        return None
    cached = _cache.get(path)
    if cached and cached[0] == mtime:
        return cached[1]
    try:
        texture = Gdk.Texture.new_from_filename(path)
    except GLib.Error:
        return None
    _cache[path] = (mtime, texture)
    return texture


def save_cover_bytes(data, folder):
    """Schreibt Bilddaten (png, jpg, webp …) als cover.png in `folder` und gibt den Pfad zurück.

    Wirft OSError, wenn das Bild nicht lesbar ist oder nicht geschrieben werden kann."""
    dest = os.path.join(folder, COVER_NAME)
    tmp = dest + ".tmp"
    if data.startswith(PNG_SIGNATURE):
        with open(tmp, "wb") as fh:
            fh.write(data)
    else:
        try:
            texture = Gdk.Texture.new_from_bytes(GLib.Bytes.new(data))
        except GLib.Error as err:
            raise OSError(f"Bild nicht lesbar: {err.message}") from err
        if not texture.save_to_png(tmp):
            raise OSError("cover.png konnte nicht geschrieben werden.")
    os.replace(tmp, dest)
    _cache.pop(dest, None)
    forget(os.path.dirname(dest))
    return dest


def save_cover(source_path, track_path):
    """Schreibt das Bild source_path als cover.png in den Ordner der Audiodatei track_path.

    Gibt den Pfad der cover.png zurück. Wirft OSError, wenn das Bild nicht gelesen oder die Datei
    nicht geschrieben werden kann.
    """
    if not track_path:
        raise OSError("Der Track hat keine Audiodatei.")
    dest = os.path.join(os.path.dirname(track_path), COVER_NAME)
    if os.path.abspath(source_path) == os.path.abspath(dest):
        return dest
    try:
        texture = Gdk.Texture.new_from_filename(source_path)
    except GLib.Error as err:
        raise OSError(f"Bild nicht lesbar: {err.message}") from err
    tmp = dest + ".tmp"
    if not texture.save_to_png(tmp):
        raise OSError("cover.png konnte nicht geschrieben werden.")
    os.replace(tmp, dest)
    _cache.pop(dest, None)
    forget(os.path.dirname(dest))
    return dest


# ---------- Vorschaubilder für die Track-Tabelle ----------
# Große Cover (mehrere tausend Pixel) wären als Textur sehr groß; die Tabelle bekommt deshalb
# verkleinerte Kopien, die im Hintergrund geladen und begrenzt zwischengespeichert werden.
import collections
from concurrent.futures import ThreadPoolExecutor

THUMB_SIZE = 192                 # längste Kante in Pixeln
THUMB_LIMIT = 500                # so viele Vorschaubilder bleiben im Speicher

_thumbs = collections.OrderedDict()      # Pfad -> (Änderungszeit, Textur)
_pending = {}                            # Pfad -> Liste wartender Rückruffunktionen
_pool = None


def _store_thumb(path, mtime, texture):
    _thumbs[path] = (mtime, texture)
    _thumbs.move_to_end(path)
    while len(_thumbs) > THUMB_LIMIT:
        _thumbs.popitem(last=False)


def request_folder_thumbnail(folder, callback):
    """Wie request_thumbnail, aber für die cover.png eines Ordners: Ob es sie gibt und wann sie
    sich geändert hat, prüft der Hintergrund-Thread (Festplatte/Netzlaufwerk bremst sonst das
    Anzeigen). callback(textur_oder_None) kommt im Hauptthread."""
    global _pool
    now = time.monotonic()
    hit = _folder_cover.get(folder)
    if hit is not None and now - hit[0] < CHECK_SECONDS:
        path = hit[1]
        if not path:
            callback(None)
            return
        mtime = _mtimes.get(path, (0, None))[1]
        thumb = _thumbs.get(path)
        if thumb and thumb[0] == mtime:
            _thumbs.move_to_end(path)
            callback(thumb[1])
            return
    if GdkPixbuf is None:
        path = cover_in(folder)
        request_thumbnail(path, callback) if path else callback(None)
        return
    started = _checks
    key = ("folder", folder, started)
    if key in _pending:
        _pending[key].append(callback)
        return
    _pending[key] = [callback]
    if _pool is None:
        _pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="thumbs")
    known = {p: t[0] for p, t in list(_thumbs.items())}         # Momentaufnahme für den Thread

    def work():
        path = os.path.join(folder, COVER_NAME)
        try:
            mtime = os.path.getmtime(path)
        except OSError:
            return "", None, None
        if known.get(path) == mtime:
            return path, mtime, None                            # schon im Speicher
        try:
            return path, mtime, GdkPixbuf.Pixbuf.new_from_file_at_scale(path, THUMB_SIZE, THUMB_SIZE, True)
        except GLib.Error:
            return path, mtime, None

    def finish(future):
        path, mtime, pixbuf = future.result()

        def deliver():
            checked = time.monotonic()
            if started == _checks:
                _folder_cover[folder] = (checked, path)
                if path:
                    _mtimes[path] = (checked, mtime)
            texture = None
            if path:
                if pixbuf is not None:
                    texture = Gdk.Texture.new_for_pixbuf(pixbuf)
                    _store_thumb(path, mtime, texture)
                else:
                    thumb = _thumbs.get(path)
                    texture = thumb[1] if thumb and thumb[0] == mtime else None
            for cb in _pending.pop(key, []):
                cb(texture)
            return False
        GLib.idle_add(deliver, priority=GLib.PRIORITY_HIGH_IDLE)

    _pool.submit(work).add_done_callback(finish)


def request_thumbnail(path, callback):
    """Ruft callback(textur_oder_None) im Hauptthread auf; sofort, wenn das Bild schon im
    Zwischenspeicher liegt, sonst nach dem Laden im Hintergrund."""
    global _pool
    mtime = _mtime(path)
    if mtime is None:
        callback(None)
        return
    hit = _thumbs.get(path)
    if hit and hit[0] == mtime:
        _thumbs.move_to_end(path)
        callback(hit[1])
        return
    if GdkPixbuf is None:                        # ohne GdkPixbuf: gleich im Hauptthread laden
        texture = load_texture(path)
        callback(texture)
        return
    if path in _pending:
        _pending[path].append(callback)
        return
    _pending[path] = [callback]
    if _pool is None:
        _pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="thumbs")

    def work():
        try:
            return GdkPixbuf.Pixbuf.new_from_file_at_scale(path, THUMB_SIZE, THUMB_SIZE, True)
        except GLib.Error:
            return None

    def finish(future):
        pixbuf = future.result()

        def deliver():
            texture = Gdk.Texture.new_for_pixbuf(pixbuf) if pixbuf is not None else None
            if texture is not None:
                _store_thumb(path, mtime, texture)
            for cb in _pending.pop(path, []):
                cb(texture)
            return False
        GLib.idle_add(deliver, priority=GLib.PRIORITY_HIGH_IDLE)

    _pool.submit(work).add_done_callback(finish)