"""Cover-Streifen für die Tabellen: zeigt den mittleren Ausschnitt eines Covers in halber
Höhe (Seitenverhältnis 2:1), wie es DJ-Programme in ihren Listen tun. DeckCover: das ganze Cover für die Decks."""
import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Graphene", "1.0")
from gi.repository import Gtk, Graphene

import os
import weakref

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


_deck_covers = weakref.WeakSet()


class DeckCover(CoverStrip):
    """Quadratisches Cover des geladenen Tracks; ohne Cover eine blasse Fläche mit Note."""
    __gtype_name__ = "MediathekDeckCover"

    def __init__(self, size):
        super().__init__()
        self._size, self._track = size, None
        self.set_valign(Gtk.Align.CENTER)
        self.add_css_class("deck-cover")
        self._icon = Gtk.IconTheme.get_for_display(self.get_display()).lookup_icon(
            "audio-x-generic-symbolic", None, size // 2, self.get_scale_factor(), Gtk.TextDirection.NONE, 0)
        _deck_covers.add(self)

    def do_measure(self, orientation, for_size):
        return self._size, self._size, -1, -1

    def show_track(self, track):
        self._track = track
        super().show_track(track)

    def do_snapshot(self, snapshot):
        if self._texture is not None:
            CoverStrip.do_snapshot(self, snapshot)
            return
        color = self.get_color()
        color.alpha = 0.08
        width, height = self.get_width(), self.get_height()
        snapshot.append_color(color, Graphene.Rect().init(0, 0, width, height))
        color.alpha = 0.35
        half = self._size / 2
        snapshot.save()
        snapshot.translate(Graphene.Point().init((width - half) / 2, (height - half) / 2))
        self._icon.snapshot_symbolic(snapshot, half, half, [color])
        snapshot.restore()


def refresh_decks():
    """Cover der Decks neu laden (ein Cover wurde geändert oder kam nachträglich)."""
    for cover in list(_deck_covers):
        cover.show_track(cover._track)
