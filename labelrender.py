"""Labels für Plattenhüllen: je Label zwei Tracks, je Track eine Zeile.

Spalten: Nr. | Interpret | Titel | BPM | Tonart | ● Farbe | Genre | Bewertung | Dauer.
Gezeichnet wird mit cairo/Pango in der Auflösung des Druckers (180 dpi), quer zum Band
ptouch.PRINT_HEIGHT Punkte hoch, die Länge ergibt sich aus dem Inhalt. Für den Druck wird das
Bild schwarzweiß (der Farbpunkt wird schwarz), für die Vorschau wahlweise farbig.
"""
import gi
gi.require_version("Pango", "1.0")
gi.require_version("PangoCairo", "1.0")
gi.require_foreign("cairo")
import cairo
from gi.repository import Pango, PangoCairo

import ptouch
from models import COLOR_VALUES, color_label, format_rating

HEIGHT = ptouch.PRINT_HEIGHT
ROWS = 2                                    # Tracks je Label
ROW_HEIGHT = HEIGHT // ROWS
FONT = "Sans Bold"
FONT_PX = 21                                # Schrifthöhe in Druckpunkten (≈ 3 mm)
PAD = 6                                     # Abstand Text–Trennlinie
LINE = 2                                    # Stärke der Trennlinien
END_MM = 3                                  # unbedruckter Rand vorn und hinten
DOT = 14                                    # Durchmesser des Farbpunkts
DOT_GAP = 5
CUT_GAP_MM = 4                              # Abstand zwischen Labels auf einem Streifen

COLUMNS = ("number", "artist", "title", "bpm", "key", "color", "genre", "rating", "duration")
COLUMN_TITLES = {"number": "Nr.", "artist": "Interpret", "title": "Titel", "bpm": "BPM",
                 "key": "Tonart", "color": "Farbe", "genre": "Genre", "rating": "Bewertung",
                 "duration": "Dauer"}
RIGHT_ALIGNED = {"bpm", "duration"}
# Höchstbreite in mm für Spalten mit langem Text (länger wird mit … gekürzt)
DEFAULT_MAX_MM = {"artist": 45, "title": 60, "color": 25, "genre": 25}


def format_bpm2(value):
    """128 -> "128,00" (immer zwei Nachkommastellen); 0 -> ""."""
    return ("%.2f" % value).replace(".", ",") if value else ""


def format_duration(seconds):
    return f"{seconds // 60}:{seconds % 60:02d}" if seconds else ""


def track_fields(track):
    """Die Texte eines Tracks je Spalte (die Farbe als Schlüssel, gezeichnet wird Punkt + Name)."""
    genres = track.genre_list()
    return {
        "number": track.number or "",
        "artist": track.artist or "",
        "title": track.title or "",
        "bpm": format_bpm2(track.bpm),
        "key": track.musical_key or "",
        "color": track.color or "",
        "genre": genres[0] if genres else "",
        "rating": format_rating(track.rating),
        "duration": format_duration(track.duration),
    }


def pairs(tracks, per_label=ROWS):
    """[t1, t2, t3] -> [[t1, t2], [t3]] (in Tabellenreihenfolge)."""
    return [tracks[i:i + per_label] for i in range(0, len(tracks), per_label)]


class LabelRenderer:
    def __init__(self, max_mm=None, font=FONT, font_px=FONT_PX):
        self.max_px = {k: ptouch.mm_to_dots(v) for k, v in {**DEFAULT_MAX_MM, **(max_mm or {})}.items()}
        self.font = Pango.FontDescription.from_string(font)
        self.font.set_absolute_size(font_px * Pango.SCALE)
        self._measure = cairo.Context(cairo.ImageSurface(cairo.FORMAT_RGB24, 1, 1))

    # ---------- Text ----------
    def _layout(self, cr, text, width=None):
        layout = PangoCairo.create_layout(cr)
        options = cairo.FontOptions()
        options.set_antialias(cairo.ANTIALIAS_GRAY)
        options.set_hint_style(cairo.HINT_STYLE_FULL)
        options.set_hint_metrics(cairo.HINT_METRICS_ON)
        PangoCairo.context_set_font_options(layout.get_context(), options)
        layout.set_font_description(self.font)
        layout.set_text(text, -1)
        if width is not None:
            layout.set_width(width * Pango.SCALE)
            layout.set_ellipsize(Pango.EllipsizeMode.END)
        return layout

    def _text_width(self, text):
        return self._layout(self._measure, text).get_pixel_extents()[1].width if text else 0

    def _cell_width(self, column, value):
        """Natürliche Breite eines Zelleninhalts (ohne Polster), gekappt auf die Höchstbreite."""
        if column == "color":
            if not value:
                return 0
            width = DOT + DOT_GAP + self._text_width(color_label(value))
        else:
            width = self._text_width(value)
        return min(width, self.max_px.get(column, width))

    def column_widths(self, tracks):
        """Breite je Spalte über die angegebenen Tracks; Spalten, die überall leer sind, entfallen."""
        widths = {}
        for track in tracks:
            for column, value in track_fields(track).items():
                widths[column] = max(widths.get(column, 0), self._cell_width(column, value))
        return {c: widths[c] for c in COLUMNS if widths.get(c)}

    def label_width(self, widths):
        end = ptouch.mm_to_dots(END_MM)
        return 2 * end + sum(w + 2 * PAD for w in widths.values()) + LINE * max(len(widths) - 1, 0)

    # ---------- Zeichnen ----------
    def render(self, tracks, widths=None, color=False):
        """Zeichnet ein Label (bis zu ROWS Tracks) -> cairo.ImageSurface (RGB24, weiß/schwarz;
        mit color=True erscheint der Farbpunkt farbig, nur für die Vorschau)."""
        if widths is None:
            widths = self.column_widths(tracks)
        width = max(self.label_width(widths), 1)
        surface = cairo.ImageSurface(cairo.FORMAT_RGB24, width, HEIGHT)
        cr = cairo.Context(surface)
        cr.set_source_rgb(1, 1, 1)
        cr.paint()
        cr.set_source_rgb(0, 0, 0)
        end = ptouch.mm_to_dots(END_MM)
        x = end
        columns = list(widths)
        for index, column in enumerate(columns):
            for row, track in enumerate(tracks[:ROWS]):
                value = track_fields(track)[column]
                self._draw_cell(cr, column, value, x + PAD, row * ROW_HEIGHT, widths[column], color)
            x += widths[column] + 2 * PAD
            if index < len(columns) - 1:              # senkrechte Trennlinie
                cr.rectangle(x, 0, LINE, HEIGHT)
                cr.fill()
                x += LINE
        if len(tracks) > 1:                           # waagrechte Linie zwischen den Tracks
            cr.rectangle(end, ROW_HEIGHT - LINE // 2, width - 2 * end, LINE)
            cr.fill()
        surface.flush()
        return surface

    def _draw_cell(self, cr, column, value, x, top, width, color):
        if not value:
            return
        if column == "color":
            hexvalue = COLOR_VALUES.get(value, "")
            cr.save()
            if color and hexvalue:
                cr.set_source_rgb(*(int(hexvalue[i:i + 2], 16) / 255 for i in (1, 3, 5)))
            cr.arc(x + DOT / 2, top + ROW_HEIGHT / 2, DOT / 2, 0, 6.2832)
            cr.fill()
            cr.restore()
            x += DOT + DOT_GAP
            width -= DOT + DOT_GAP
            value = color_label(value)
            if width <= 0:
                return
        layout = self._layout(cr, value, width)
        ink, logical = layout.get_pixel_extents()
        if column in RIGHT_ALIGNED:
            x += width - logical.width
        cr.move_to(x - logical.x, top + (ROW_HEIGHT - logical.height) / 2 - logical.y)
        PangoCairo.show_layout(cr, layout)


# ---------- Druckdaten ----------
def surface_rows(surface, threshold=128):
    """Schwarzweiß-Zeilen (bytes, 1 = schwarz) aus einer RGB24-Fläche; dunkel = Helligkeit < threshold."""
    width, height, stride = surface.get_width(), surface.get_height(), surface.get_stride()
    data = bytes(surface.get_data())
    rows = []
    for y in range(height):
        line = data[y * stride:y * stride + width * 4]
        # Byte-Reihenfolge B, G, R, x (little endian); Helligkeit grob nach Rec. 601
        rows.append(bytes(1 if (line[i] * 29 + line[i + 1] * 150 + line[i + 2] * 77) >> 8 < threshold
                          else 0 for i in range(0, len(line), 4)))
    return rows


def label_lines(surface):
    return ptouch.raster_lines_from_rows(surface_rows(surface), surface.get_width())


def cut_mark_lines():
    """Lücke zwischen zwei Labels auf einem Streifen, mit gestrichelter Schnittlinie in der Mitte."""
    gap = ptouch.mm_to_dots(CUT_GAP_MM)
    empty = bytes(ptouch.LINE_BYTES)
    rows = [bytes([(y // 4) % 2 == 0]) for y in range(HEIGHT)]
    mark = ptouch.raster_lines_from_rows(rows, 1)[0]
    return [empty] * (gap // 2) + [mark] + [empty] * (gap - gap // 2)


def strips(label_line_lists, max_lines=ptouch.MAX_LINES):
    """Labels hintereinander auf möglichst wenige Streifen (je höchstens max_lines Rasterzeilen),
    getrennt durch Schnittmarken. Ergebnis: [(Rasterzeilen, Anzahl Labels)]."""
    result, current, count = [], [], 0
    cut = cut_mark_lines()
    for lines in label_line_lists:
        if len(lines) > max_lines:
            raise ptouch.PrinterError(f"Ein Label ist zu lang ({ptouch.dots_to_mm(len(lines)) / 10:.1f} cm)".replace(".", ","))
        if current and len(current) + len(cut) + len(lines) > max_lines:
            result.append((current, count))
            current, count = [], 0
        if current:
            current = current + cut
        current = current + lines
        count += 1
    if current:
        result.append((current, count))
    return result
