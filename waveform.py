"""Wellenform-Anzeige mit Beat-Raster, Cue-Punkten und Abspielposition.

Zwei Darstellungen: "Übersicht" zeigt den ganzen Track (Klick/Ziehen springt dorthin), "Detail" zeigt
einen Ausschnitt um die Abspielposition (Ziehen verschiebt, Klick springt).
Zum Zeichnen wird Cairo benutzt (Debian/Mint: sudo apt install python3-gi-cairo).
"""
import gi
gi.require_version("Gtk", "4.0")
from gi.repository import Gtk, GObject

import numpy as np

import beatgrid
from analysis import FPS
from models import HOT_CUE_COLORS, MEMORY_CUE_COLOR

try:
    gi.require_foreign("cairo")
except ImportError as err:
    raise ImportError("Für die Wellenform wird python3-gi-cairo (Cairo) benötigt.") from err

# Farben der drei Bänder: tief, mittel, hoch
BAND_COLORS = ((0.16, 0.48, 0.98), (0.98, 0.62, 0.12), (0.96, 0.96, 0.96))
BAND_SCALE = (1.0, 0.75, 0.5)         # gestaffelte Höhen, damit alle Bänder sichtbar bleiben


def hex_rgb(color, default=MEMORY_CUE_COLOR):
    color = color or default
    return tuple(int(color[i:i + 2], 16) / 255.0 for i in (1, 3, 5))


def cue_color(cue):
    if cue.color:
        return hex_rgb(cue.color)
    return hex_rgb(HOT_CUE_COLORS[cue.slot] if 0 <= cue.slot < len(HOT_CUE_COLORS) else MEMORY_CUE_COLOR)


def cue_letter(cue):
    return "ABCDEFGH"[cue.slot] if 0 <= cue.slot < 8 else "M"


class WaveformView(Gtk.DrawingArea):
    __gsignals__ = {
        # Nutzer will an diese Stelle (Sekunden) springen
        "seek-requested": (GObject.SignalFlags.RUN_FIRST, None, (float,)),
    }

    def __init__(self, detail=False, window=8.0, height=100):
        super().__init__(hexpand=True, content_height=height)
        self.detail = detail
        self.window = window             # Länge des Ausschnitts in Sekunden (nur Detail)
        self.waveform = None             # uint8-Feld (Bilder, 4) aus analysis.make_waveform
        self.duration = 0.0
        self.grid = None
        self.cues = []
        self.position = 0.0
        self.view_range = None           # Übersicht: (von, bis) des Detailausschnitts
        self.message = "Keine Wellenform"
        self._drag_start = 0.0
        self.set_draw_func(self._draw)

        drag = Gtk.GestureDrag()
        drag.connect("drag-begin", self._on_drag_begin)
        drag.connect("drag-update", self._on_drag_update)
        drag.connect("drag-end", self._on_drag_end)
        self.add_controller(drag)

    # ---------- Daten ----------
    def set_data(self, waveform, duration):
        self.waveform = waveform
        self.duration = duration
        self.queue_draw()

    def set_grid(self, grid):
        self.grid = grid
        self.queue_draw()

    def set_cues(self, cues):
        self.cues = cues
        self.queue_draw()

    def set_position(self, seconds):
        if seconds != self.position:
            self.position = seconds
            self.queue_draw()

    def set_window(self, seconds):
        self.window = seconds
        self.queue_draw()

    # ---------- Maus ----------
    def _time_at(self, x):
        width = max(1, self.get_width())
        if self.detail:
            return self.position + (x / width - 0.5) * self.window
        return x / width * self.duration

    def _on_drag_begin(self, gesture, x, y):
        self._drag_start = x
        if not self.detail and self.duration > 0:
            self.emit("seek-requested", self._time_at(x))

    def _on_drag_update(self, gesture, dx, dy):
        if self.duration <= 0:
            return
        if self.detail:                                   # Ziehen verschiebt die Wellenform
            width = max(1, self.get_width())
            self.emit("seek-requested", self.position - dx / width * self.window)
        else:
            self.emit("seek-requested", self._time_at(self._drag_start + dx))

    def _on_drag_end(self, gesture, dx, dy):
        if self.detail and abs(dx) < 4 and self.duration > 0:     # einfacher Klick: dorthin springen
            self.emit("seek-requested", self._time_at(self._drag_start))

    # ---------- Zeichnen ----------
    def _columns(self, t0, t1, width):
        """Werte (0 bis 1) für jede Pixelspalte: Feld (width, 4)."""
        data = self.waveform
        n = len(data)
        edges = np.linspace(t0 * FPS, t1 * FPS, width + 1)
        lo = np.floor(edges[:-1]).astype(np.int64)
        hi = np.maximum(np.floor(edges[1:]).astype(np.int64), lo + 1)
        outside = (hi <= 0) | (lo >= n)
        lo = np.clip(lo, 0, n - 1)
        hi = np.clip(hi, 1, n)
        padded = np.vstack([data, np.zeros((1, 4), dtype=data.dtype)])    # hi darf n sein
        indices = np.empty(2 * width, dtype=np.int64)
        indices[0::2], indices[1::2] = lo, hi
        out = np.maximum.reduceat(padded, indices, axis=0)[0::2].astype(np.float32) / 255.0
        out[outside] = 0.0
        return out

    def _draw(self, area, cr, width, height):
        cr.set_source_rgb(0.09, 0.09, 0.11)
        cr.paint()
        if self.waveform is None or self.duration <= 0 or width < 2:
            cr.set_source_rgb(0.6, 0.6, 0.65)
            cr.set_font_size(12)
            cr.move_to(12, height / 2 + 4)
            cr.show_text(self.message)
            return

        if self.detail:
            t0, t1 = self.position - self.window / 2, self.position + self.window / 2
        else:
            t0, t1 = 0.0, self.duration
        self._draw_bars(cr, self._columns(t0, t1, width), height / 2)
        self._draw_grid(cr, t0, t1, width, height)
        self._draw_cues(cr, t0, t1, width, height)
        self._draw_playhead(cr, t0, t1, width, height)

    @staticmethod
    def _draw_bars(cr, cols, mid):
        cr.set_line_width(1.0)
        cr.set_source_rgba(0.55, 0.55, 0.62, 0.35)              # Spitzenwert als Umriss
        for x, a in enumerate((cols[:, 0] * mid * 0.95).tolist()):
            if a > 0.4:
                cr.move_to(x + 0.5, mid - a)
                cr.line_to(x + 0.5, mid + a)
        cr.stroke()
        for band, (color, scale) in enumerate(zip(BAND_COLORS, BAND_SCALE), start=1):
            cr.set_source_rgba(color[0], color[1], color[2], 0.92)
            for x, a in enumerate((cols[:, band] * mid * 0.95 * scale).tolist()):
                if a > 0.4:
                    cr.move_to(x + 0.5, mid - a)
                    cr.line_to(x + 0.5, mid + a)
            cr.stroke()

    def _draw_grid(self, cr, t0, t1, width, height):
        grid = self.grid
        if not grid:
            return
        per_second = width / (t1 - t0)
        px_per_beat = per_second * beatgrid.period_at(grid, (t0 + t1) / 2)
        if px_per_beat < 0.75:
            return
        show_beats = px_per_beat >= 3
        for t, index in beatgrid.beats_in_range(grid, t0, t1):
            bar = beatgrid.bar_position(grid, index) == 0
            if not bar and not show_beats:
                continue
            x = (t - t0) * per_second
            if bar:
                cr.set_source_rgba(0.96, 0.26, 0.26, 0.95 if self.detail else 0.7)
                cr.set_line_width(2.0 if self.detail else 1.0)
            else:
                cr.set_source_rgba(1, 1, 1, 0.38 if self.detail else 0.2)
                cr.set_line_width(1.0)
            cr.move_to(x, 0)
            cr.line_to(x, height)
            cr.stroke()

    def _draw_cues(self, cr, t0, t1, width, height):
        per_second = width / (t1 - t0)
        cr.set_font_size(10)
        cr.select_font_face("Sans", 0, 1)
        for cue in self.cues:
            r, g, b = cue_color(cue)
            if cue.kind == "loop" and cue.end is not None and cue.end > t0 and cue.start < t1:
                x0 = max(0.0, (cue.start - t0) * per_second)
                x1 = min(float(width), (cue.end - t0) * per_second)
                cr.set_source_rgba(r, g, b, 0.22)
                cr.rectangle(x0, 0, x1 - x0, height)
                cr.fill()
            if t0 <= cue.start <= t1:
                x = (cue.start - t0) * per_second
                cr.set_source_rgba(r, g, b, 0.95)
                cr.set_line_width(2.0)
                cr.move_to(x, 0)
                cr.line_to(x, height)
                cr.stroke()
                cr.rectangle(x, 0, 14, 14)
                cr.fill()
                cr.set_source_rgb(0.05, 0.05, 0.05)
                cr.move_to(x + 3, 11)
                cr.show_text(cue_letter(cue))

    def _draw_playhead(self, cr, t0, t1, width, height):
        if self.detail:
            x = width / 2
        else:
            x = self.position / self.duration * width
            if self.view_range:                              # Ausschnitt des Detailbereichs
                v0 = max(0.0, self.view_range[0]) / self.duration * width
                v1 = min(self.duration, self.view_range[1]) / self.duration * width
                cr.set_source_rgba(1, 1, 1, 0.5)
                cr.set_line_width(1.0)
                cr.rectangle(v0 + 0.5, 0.5, max(1.0, v1 - v0), height - 1)
                cr.stroke()
        cr.set_source_rgba(1, 1, 1, 1)
        cr.set_line_width(1.5)
        cr.move_to(x, 0)
        cr.line_to(x, height)
        cr.stroke()
