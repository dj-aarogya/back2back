"""Cover-Streifen für die Track-Tabelle: zeigt den mittleren Ausschnitt eines Covers in halber
Höhe (Seitenverhältnis 2:1), wie es DJ-Programme in ihren Listen tun."""
import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Graphene", "1.0")
from gi.repository import Gtk, Graphene

import os

import covers

STRIP_WIDTH = 72
STRIP_HEIGHT = 36


class CoverStrip(Gtk.Widget):
    __gtype_name__ = "MediathekCoverStrip"

    def __init__(self):
        super().__init__()
        self.set_overflow(Gtk.Overflow.HIDDEN)          # schneidet das Bild am Rand ab
        self._texture = None
        self._path = ""

    def do_measure(self, orientation, for_size):
        if orientation == Gtk.Orientation.HORIZONTAL:
            return 16, STRIP_WIDTH, -1, -1
        return STRIP_HEIGHT, STRIP_HEIGHT, -1, -1

    def show_cover(self, path):
        """Zeigt das Cover `path` (leer = keines). Das Bild kommt ggf. etwas später nach."""
        self._path = path
        self._texture = None
        self.queue_draw()
        if path:
            covers.request_thumbnail(path, lambda texture, path=path: self._arrived(path, texture))

    def show_track(self, track):
        """Cover aus dem Ordner der Audiodatei; ob es eines gibt, prüft der Hintergrund."""
        path = getattr(track, "path", "") if track is not None else ""
        folder = os.path.dirname(path) if path else ""
        self._path = folder
        self._texture = None
        self.queue_draw()
        if folder:
            covers.request_folder_thumbnail(
                folder, lambda texture, folder=folder: self._arrived(folder, texture))

    def _arrived(self, path, texture):
        if path == self._path:                          # Zelle wurde nicht inzwischen neu belegt
            self._texture = texture
            self.queue_draw()

    def do_snapshot(self, snapshot):
        texture = self._texture
        width, height = self.get_width(), self.get_height()
        if texture is None or width <= 0 or height <= 0:
            return
        scale = max(width / texture.get_width(), height / texture.get_height())
        draw_w, draw_h = texture.get_width() * scale, texture.get_height() * scale
        rect = Graphene.Rect().init((width - draw_w) / 2, (height - draw_h) / 2, draw_w, draw_h)
        snapshot.append_texture(texture, rect)