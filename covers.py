"""Cover: Als Cover eines Tracks gilt die Datei cover.png im Ordner seiner Audiodatei.

Beim Ändern wird das gewählte Bild (png, jpg, webp …) als cover.png in diesen Ordner geschrieben.
Alle Tracks im selben Ordner teilen sich damit dasselbe Cover.
"""
import os
import time

import gi
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, GLib

COVER_NAME = "cover.png"
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"

_cache = {}        # Pfad -> (Änderungszeit, Textur)

# Dateisystem-Abfragen beim Anzeigen sparen: GTK legt bei jedem Wechsel rund 200 Tabellenzeilen
# an, jede fragte nach cover.png und dessen Änderungszeit. Beides gilt CHECK_SECONDS lang.
CHECK_SECONDS = 30
_folder_cover = {}     # Ordner -> (geprüft um, Pfad der cover.png oder "")
_mtimes = {}           # Pfad -> (geprüft um, Änderungszeit oder None)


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
    if folder is None:
        _folder_cover.clear()
        _mtimes.clear()
        return
    _folder_cover.pop(folder, None)
    _mtimes.pop(os.path.join(folder, COVER_NAME), None)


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

try:
    gi.require_version("GdkPixbuf", "2.0")
    from gi.repository import GdkPixbuf
except (ImportError, ValueError):
    GdkPixbuf = None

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
    key = ("folder", folder)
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
            _folder_cover[folder] = (checked, path)
            texture = None
            if path:
                _mtimes[path] = (checked, mtime)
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