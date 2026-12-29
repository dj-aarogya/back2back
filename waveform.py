"""Wellenform-Anzeige mit Beat-Raster, Cue-Punkten und Abspielposition.

Zwei Darstellungen: "Übersicht" zeigt den ganzen Track (Klick/Ziehen springt dorthin), "Detail" zeigt
einen Ausschnitt um die Abspielposition. Detail: Ziehen mit links verschiebt die Wellenform,
ein einfacher Linksklick springt einen Beat (mit Umschalt: einen Takt) zurück bzw. vor, je
nachdem ob er links oder rechts der Abspielposition liegt, Rechtsklick setzt die Position dorthin.
Läuft die Wiedergabe, hält Drücken sie an (wie eine festgehaltene Platte), Ziehen verschiebt,
Loslassen spielt an der Stelle weiter.
Zum Zeichnen wird Cairo benutzt (Debian/Mint: sudo apt install python3-gi-cairo).
"""
import gi
gi.require_version("Gtk", "4.0")
from gi.repository import Gdk, Gtk, GObject

import sys
import weakref

import cairo
import numpy as np

import beatgrid
import theme
from analysis import FPS
from models import HOT_CUE_COLORS, MEMORY_CUE_COLOR

try:
    gi.require_foreign("cairo")
except ImportError as err:
    raise ImportError("Für die Wellenform wird python3-gi-cairo (Cairo) benötigt.") from err

# Farben der drei Bänder: tief, mittel, hoch
PLAYHEAD_COLOR = (0.0, 0.9, 1.0)          # Cyan: hebt sich von Wellenform, Raster und Cues ab
BAND_COLORS = ((0.16, 0.48, 0.98), (0.98, 0.62, 0.12), (0.96, 0.96, 0.96))
BAND_SCALE = (1.0, 0.75, 0.5)         # gestaffelte Höhen, damit alle Bänder sichtbar bleiben
BACKGROUND = (0.09, 0.09, 0.11)
OUTLINE = ((0.55, 0.55, 0.62), 0.35)  # Spitzenwert als Umriss (Farbe, Deckkraft)
BAND_ALPHA = 0.92
STRIP = 3                             # Detail: vorab gezeichneter Streifen, in Fensterbreiten


ZOOM_STEP = 1.25                      # Faktor je Raste / Tastendruck
TOUCHPAD_PIXELS_PER_STEP = 40         # Touchpad: so viel Wischstrecke ergibt eine Zoomstufe


def zoom_on_scroll(view, on_zoom):
    """Mausrad über der Wellenform: on_zoom(Faktor), über 1 (nach unten) ist mehr Zeit zu sehen."""
    def scrolled(controller, _dx, dy):
        # Mausrad: eine Stufe je Raste (feine Räder melden Bruchteile). Touchpad: stufenlos nach
        # Wischstrecke, sonst zoomt jedes der vielen kleinen Ereignisse eine volle Stufe
        steps = dy / TOUCHPAD_PIXELS_PER_STEP if controller.get_unit() == Gdk.ScrollUnit.SURFACE else dy
        steps = max(-2.0, min(2.0, steps))
        if steps:
            on_zoom(ZOOM_STEP ** steps)
        return True

    wheel = Gtk.EventControllerScroll(flags=Gtk.EventControllerScrollFlags.VERTICAL)
    wheel.connect("scroll", scrolled)
    view.add_controller(wheel)


# Farbschemata (Einstellung „Darstellung → Wellenform“): je drei Farben für tief, mittel, hoch.
# Einfarbig heißt: ein Farbton in drei Helligkeiten, damit die Bänder unterscheidbar bleiben.
SCHEMES = (("bands", "Drei Bänder (Standard)"), ("blue", "Blau"), ("orange", "Orange"),
           ("gray", "Grau"), ("custom", "Eigene Farben"))
SCHEME_KEYS = [key for key, _label in SCHEMES]
SCHEME_COLORS = {
    "bands": BAND_COLORS,
    "blue": ((0.08, 0.30, 0.80), (0.22, 0.52, 1.00), (0.66, 0.82, 1.00)),
    "orange": ((0.80, 0.36, 0.04), (1.00, 0.58, 0.16), (1.00, 0.84, 0.58)),
    "gray": ((0.40, 0.40, 0.45), (0.62, 0.62, 0.67), (0.90, 0.90, 0.92)),
}
SCHEME_SETTING, CUSTOM_SETTING = "waveform_scheme", "waveform_colors"


def to_hex(rgb):
    return "#%02x%02x%02x" % tuple(int(round(min(max(v, 0.0), 1.0) * 255)) for v in rgb)


def colors_from(settings):
    """Die drei Bandfarben laut Einstellungen (eigene Farben als "#rrggbb"; fehlerhafte: Standard)."""
    scheme = (settings or {}).get(SCHEME_SETTING) or "bands"
    if scheme != "custom":
        return SCHEME_COLORS.get(scheme, BAND_COLORS)
    custom = (settings or {}).get(CUSTOM_SETTING)
    try:
        return tuple(hex_rgb(custom[i]) for i in range(3))
    except (TypeError, ValueError, IndexError):
        return BAND_COLORS


def _palette(colors=BAND_COLORS):
    """Farbe für jede Kombination der vier Ebenen (Umriss, drei Bänder), die ein Pixel bedecken:
    uint8 (16, 4) im Speicherformat von Cairo (ARGB32, deckend)."""
    layers = [OUTLINE] + [(color, BAND_ALPHA) for color in colors]
    table = np.empty((16, 4), dtype=np.uint8)
    for mask in range(16):
        rgb = np.asarray(BACKGROUND, dtype=np.float64)
        for k, (color, alpha) in enumerate(layers):
            if mask & (1 << k):
                rgb = rgb + (np.asarray(color) - rgb) * alpha
        r, g, b = (int(round(v * 255)) for v in rgb)
        table[mask] = (b, g, r, 255) if sys.byteorder == "little" else (255, r, g, b)
    return table


_PALETTE32 = _palette().view(np.uint32).ravel()     # je Farbe ein 32-Bit-Wert (schneller)
_colors = {"current": BAND_COLORS, "generation": 0}
_views = weakref.WeakSet()                           # alle Wellenformen, zum Neuzeichnen


def set_colors(colors):
    """Neue Bandfarben für alle Wellenformen (die vorab gezeichneten Balken werden neu gemalt)."""
    global _PALETTE32
    colors = tuple(tuple(float(v) for v in c) for c in colors)
    if colors == _colors["current"]:
        return
    _PALETTE32 = _palette(colors).view(np.uint32).ravel()
    _colors["current"] = colors
    _colors["generation"] += 1
    for view in list(_views):
        view.queue_draw()


def bars_image(cols, height, scale=1, palette=None):
    """Balken der Wellenform als Bild: cols (Breite, 4) mit Werten 0..1 (Spitze, drei Bänder),
    eine Spalte je Pixel. Ergebnis: uint8 (height, Breite, 4) im Speicherformat von Cairo.
    Mit numpy statt Linie für Linie über Cairo – das kostete beim Abspielen bis zu einen
    ganzen Prozessorkern. Jedes Pixel ist von 0 bis 4 Ebenen bedeckt: 16 mögliche Farben.
    palette: eigene Farbtabelle (aus _palette, als uint32), z. B. für die Vorschau."""
    mid = height / 2.0
    top = (height + 1) // 2                  # obere Hälfte rechnen, untere gespiegelt
    dist = np.abs(np.arange(top, dtype=np.float32) + 0.5 - mid)[:, None]
    mask = np.zeros((top, len(cols)), dtype=np.uint8)
    factors = (1.0,) + BAND_SCALE
    for k in range(4):
        half = cols[:, k] * np.float32(mid * 0.95 * factors[k])
        half[half <= 0.4 * scale] = 0.0
        mask |= (dist < half[None, :]).view(np.uint8) << k
    mask = np.concatenate([mask, mask[:height - top][::-1]])
    table = _PALETTE32 if palette is None else palette
    return table[mask].view(np.uint8).reshape(height, len(cols), 4)


def preview_columns(width):
    """Erfundene Wellenform für die Vorschau in den Einstellungen: (Breite, 4) mit Werten 0..1."""
    x = np.linspace(0.0, 1.0, width, dtype=np.float32)
    beat = np.abs(np.sin(x * np.pi * 16)) ** 6                    # Bassdrum
    low = 0.35 + 0.6 * beat
    mid = 0.35 + 0.35 * np.abs(np.sin(x * np.pi * 5.3 + 1.0))
    high = 0.25 + 0.5 * np.abs(np.sin(x * np.pi * 37.0)) ** 2
    peak = np.maximum(low, np.maximum(mid * 0.9, high * 0.8)) * 1.05
    return np.clip(np.stack([peak, low, mid, high], axis=1), 0.0, 1.0)


def draw_preview(cr, width, height, colors):
    """Vorschau einer Wellenform in den Farben colors (für die Einstellungen)."""
    cr.set_source_rgb(*BACKGROUND)
    cr.paint()
    if width < 2 or height < 2:
        return
    image = bars_image(preview_columns(width), height, 1, _palette(colors).view(np.uint32).ravel())
    surface = cairo.ImageSurface.create_for_data(memoryview(image).cast("B"), cairo.FORMAT_ARGB32,
                                                 width, height, width * 4)
    cr.set_source_surface(surface, 0, 0)
    cr.paint()


def hex_rgb(color, default=MEMORY_CUE_COLOR):
    color = color or default
    return tuple(int(color[i:i + 2], 16) / 255.0 for i in (1, 3, 5))


def cue_color(cue):
    """Memory-Cues sind rot, Hot Cues haben je Slot ihre Farbe (gespeicherte Farben gelten nicht)."""
    if 0 <= cue.slot < len(HOT_CUE_COLORS):
        return hex_rgb(HOT_CUE_COLORS[cue.slot])
    return hex_rgb(MEMORY_CUE_COLOR)


def cue_letter(cue):
    return "ABCDEFGH"[cue.slot] if 0 <= cue.slot < 8 else "M"


class WaveformView(Gtk.DrawingArea):
    __gsignals__ = {
        # Nutzer will an diese Stelle (Sekunden) springen
        "seek-requested": (GObject.SignalFlags.RUN_FIRST, None, (float,)),
        # Linksklick im Detail: Richtung (-1/+1) und ob ein ganzer Takt statt eines Beats gemeint ist
        "step-requested": (GObject.SignalFlags.RUN_FIRST, None, (int, bool)),
        # Ziehen der Wellenform beginnt (True) bzw. endet (False); die Wiedergabe soll dabei ruhen
        "scrub-changed": (GObject.SignalFlags.RUN_FIRST, None, (bool,)),
    }

    _b2b_tip_help = True                      # tips.HELP_ATTR: Der Tooltip erklärt nur die Maus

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
        self.active_loop = None          # laufende Schleife: (Start, Ende) in Sekunden
        self.message = "Keine Wellenform"
        self._drag_start = 0.0
        self._scrubbing = False          # Wellenform wird gerade mit der Maus verschoben
        self._scrub_origin = 0.0         # Position (Sekunden) und Mausversatz beim Beginn des Ziehens
        self._scrub_dx = 0.0
        self.playing = lambda: False     # Detail: läuft die Wiedergabe? (vom Besitzer gesetzt)
        self._drawn = None               # Übersicht: zuletzt gezeichneter Stand in Pixeln (move)
        self._bars = None                # vorab gezeichnete Balken: (Schlüssel, Fläche, von, bis)
        self.set_draw_func(self._draw)
        _views.add(self)

        drag = Gtk.GestureDrag()
        drag.connect("drag-begin", self._on_drag_begin)
        drag.connect("drag-update", self._on_drag_update)
        drag.connect("drag-end", self._on_drag_end)
        self.add_controller(drag)

        right = Gtk.GestureClick(button=Gdk.BUTTON_SECONDARY)     # einmalig, wiederholt sich nicht
        right.connect("pressed", self._on_right_click)
        self.add_controller(right)

    # ---------- Daten ----------
    def set_data(self, waveform, duration):
        self.waveform = waveform
        self.duration = duration
        self._bars = None
        self.queue_draw()

    def set_grid(self, grid):
        self.grid = grid
        self.queue_draw()

    def set_cues(self, cues):
        self.cues = cues
        self.queue_draw()

    def set_position(self, seconds):
        if self._scrubbing:              # beim Ziehen bestimmt die Maus die Position
            return
        if seconds != self.position:
            self.position = seconds
            self.queue_draw()

    def move(self, seconds, view_range=None):
        """Übersicht: Abspielposition und Ausschnitt des Detailbereichs (oder None). Gezeichnet wird nur, wenn
        sich davon ein Pixel verschiebt – beim Abspielen also selten statt bei jedem Bild."""
        self.view_range = view_range
        self.position = seconds
        if self.duration <= 0:
            return
        per_second = self.get_width() * max(1, self.get_scale_factor()) / self.duration
        # der Ausschnitt wandert mit der Position; eigens zählt nur seine Länge (Zoom, Tempo)
        length = view_range[1] - view_range[0] if view_range else 0.0
        drawn = round(seconds * per_second), round(length * per_second)
        if drawn != self._drawn:
            self._drawn = drawn
            self.queue_draw()

    def set_active_loop(self, loop):
        if loop != self.active_loop:
            self.active_loop = loop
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
        self._scrubbing = False
        if not self.detail and self.duration > 0:
            self.emit("seek-requested", self._time_at(x))
        elif self.detail and self.duration > 0 and self.playing():
            # Detail bei laufender Wiedergabe: festhalten wie eine Platte – sofort anhalten,
            # Ziehen verschiebt, Loslassen spielt an der Stelle weiter (kein Beat-Sprung)
            self._scrubbing = True
            self._scrub_origin, self._scrub_dx = self.position, 0.0
            self.emit("scrub-changed", True)

    def _on_drag_update(self, gesture, dx, dy):
        if self.duration <= 0:
            return
        if self.detail:                                   # Ziehen verschiebt die Wellenform
            if not self._scrubbing:
                if abs(dx) < 4:                           # noch ein Klick: nichts verändern
                    return
                self._scrubbing = True                    # ab hier ruht die Wiedergabe
                self._scrub_origin, self._scrub_dx = self.position, dx
                self.emit("scrub-changed", True)
            width = max(1, self.get_width())
            target = self._scrub_origin - (dx - self._scrub_dx) / width * self.window
            self.position = max(0.0, min(target, self.duration))
            self.queue_draw()
            self.emit("seek-requested", self.position)
        else:
            self.emit("seek-requested", self._time_at(self._drag_start + dx))

    def _on_drag_end(self, gesture, dx, dy):
        """Einfacher Linksklick im Detail: links der Abspielposition zurück, rechts davon vor."""
        if self._scrubbing:
            self._scrubbing = False
            self.emit("scrub-changed", False)
            return
        if self.detail and abs(dx) < 4 and abs(dy) < 4 and self.duration > 0:
            direction = -1 if self._drag_start < self.get_width() / 2 else 1
            bar = bool(gesture.get_current_event_state() & Gdk.ModifierType.SHIFT_MASK)
            self.emit("step-requested", direction, bar)

    def _on_right_click(self, gesture, n_press, x, y):
        """Rechtsklick: Abspielposition an diese Stelle setzen (einmal pro Klick)."""
        if self.duration > 0:
            self.emit("seek-requested", self._time_at(x))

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
        cr.set_source_rgb(*BACKGROUND)
        cr.paint()
        if self.waveform is None or self.duration <= 0 or width < 2:
            cr.set_source_rgb(0.6, 0.6, 0.65)
            cr.set_font_size(12 * theme.text_scale())
            cr.move_to(12, height / 2 + 4)
            cr.show_text(self.message)
            return

        if self.detail:
            t0, t1 = self.position - self.window / 2, self.position + self.window / 2
        else:
            t0, t1 = 0.0, self.duration
        self._paint_bars(cr, t0, t1, width, height)
        self._draw_grid(cr, t0, t1, width, height)
        self._draw_cues(cr, t0, t1, width, height)
        self._draw_playhead(cr, t0, t1, width, height)

    def _paint_bars(self, cr, t0, t1, width, height):
        """Balken aus dem Vorrat einblenden; neu zeichnen nur bei anderer Größe, anderen Daten oder
        (Detail) wenn der Ausschnitt den vorab gezeichneten Streifen verlässt."""
        scale = max(1, self.get_scale_factor())
        key = (width, height, scale, id(self.waveform), self.duration, self.detail and self.window,
               _colors["generation"])
        bars = self._bars
        if bars is None or bars[0] != key or t0 < bars[2] or t1 > bars[3]:
            if self.detail:                      # Streifen um den Ausschnitt, nach vorn länger
                span = t1 - t0
                b0, b1, pixels = t0 - span, t0 + (STRIP - 1) * span, width * STRIP
            else:
                b0, b1, pixels = t0, t1, width
            image = bars_image(self._columns(b0, b1, pixels * scale), height * scale, scale)
            surface = cairo.ImageSurface.create_for_data(
                memoryview(image).cast("B"), cairo.FORMAT_ARGB32, pixels * scale, height * scale,
                pixels * scale * 4)
            surface.set_device_scale(scale, scale)
            self._bars = bars = (key, surface, b0, b1, image)          # image: Speicher der Fläche
        surface, b0, b1 = bars[1], bars[2], bars[3]
        x = (b0 - t0) * width / (t1 - t0)
        x = round(x * scale) / scale             # auf ganze Pixel: scharf, ohne Interpolation
        cr.set_source_surface(surface, x, 0)
        cr.get_source().set_filter(cairo.FILTER_NEAREST)
        cr.rectangle(0, 0, width, height)
        cr.fill()

    def _draw_grid(self, cr, t0, t1, width, height):
        grid = self.grid
        if not grid:
            return
        per_second = width / (t1 - t0)
        px_per_beat = per_second * beatgrid.period_at(grid, (t0 + t1) / 2)
        if px_per_beat < 0.75:
            return
        show_beats = px_per_beat >= 3
        bars, beats = [], []                     # gesammelt: je Art ein Strich (viel schneller)
        for t, index in beatgrid.beats_in_range(grid, t0, t1):
            bar = beatgrid.bar_position(grid, index) == 0
            if bar or show_beats:
                (bars if bar else beats).append((t - t0) * per_second)
        for xs, rgba, line in ((beats, (1, 1, 1, 0.38 if self.detail else 0.2), 1.0),
                               (bars, (0.96, 0.26, 0.26, 0.95 if self.detail else 0.7),
                                2.0 if self.detail else 1.0)):
            if not xs:
                continue
            cr.set_source_rgba(*rgba)
            cr.set_line_width(line)
            for x in xs:
                cr.move_to(x, 0)
                cr.line_to(x, height)
            cr.stroke()

    def _draw_cues(self, cr, t0, t1, width, height):
        per_second = width / (t1 - t0)
        loop = self.active_loop
        if loop and loop[1] > t0 and loop[0] < t1:                  # laufende Schleife
            x0 = max(0.0, (loop[0] - t0) * per_second)
            x1 = min(float(width), (loop[1] - t0) * per_second)
            cr.set_source_rgba(0.2, 0.9, 0.4, 0.26)
            cr.rectangle(x0, 0, x1 - x0, height)
            cr.fill()
            cr.set_source_rgba(0.2, 0.9, 0.4, 0.95)
            cr.set_line_width(2.0)
            for edge in (loop[0], loop[1]):
                if t0 <= edge <= t1:
                    cr.move_to((edge - t0) * per_second, 0)
                    cr.line_to((edge - t0) * per_second, height)
            cr.stroke()
        cr.set_font_size(10 * theme.text_scale())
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
        cr.set_source_rgba(*PLAYHEAD_COLOR, 1)
        cr.set_line_width(2.0)
        cr.move_to(x, 0)
        cr.line_to(x, height)
        cr.stroke()
        for top, direction in ((0, 1), (height, -1)):               # Dreiecke an beiden Enden
            cr.move_to(x - 6, top)
            cr.line_to(x + 6, top)
            cr.line_to(x, top + 8 * direction)
            cr.close_path()
            cr.fill()