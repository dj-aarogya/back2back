"""Cover: Als Cover eines Tracks gilt die Datei cover.png im Ordner seiner Audiodatei.

Beim Ändern wird das gewählte Bild (png, jpg, webp …) als cover.png in diesen Ordner geschrieben.
Alle Tracks im selben Ordner teilen sich damit dasselbe Cover.
"""
import os

import gi
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, GLib

COVER_NAME = "cover.png"

_cache = {}        # Pfad -> (Änderungszeit, Textur)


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
    return dest
