"""Labels für Plattenhüllen: je Label zwei Tracks (auf Papier wahlweise mehr), je Track eine Zeile.

Spalten wählbar (siehe COLUMNS, DEFAULT_LAYOUT), Standard: Nr. | Interpret | Titel | BPM | Tonart |
● Farbe | Genre | Bewertung | Dauer.
Gezeichnet wird mit cairo/Pango in der Auflösung des Druckers (180 dpi), quer zum Band
ptouch.PRINT_HEIGHT Punkte hoch, die Länge ergibt sich aus dem Inhalt. Für den Druck wird das
Bild schwarzweiß; der Farbpunkt wird dabei zu einem Graustufen-Raster (siehe color_gray), für die
Vorschau gibt es ihn wahlweise farbig.
"""
import gi
gi.require_version("Pango", "1.0")
gi.require_version("PangoCairo", "1.0")
gi.require_foreign("cairo")
import cairo
from gi.repository import Pango, PangoCairo

import ptouch
import keys
from models import COLOR_VALUES, FORMAT_LABELS, color_label, format_rating

HEIGHT = ptouch.PRINT_HEIGHT
ROWS = 2                                    # Tracks je Label auf dem Band
ROW_HEIGHT = HEIGHT // ROWS
MAX_PAPER_ROWS = 8
FONT = "Sans Bold"
FONT_PX = 21                                # Schrifthöhe in Druckpunkten (≈ 3 mm)
PAD = 6                                     # Abstand Text–Trennlinie
LINE = 2                                    # Stärke der Trennlinien
END_MM = 3                                  # unbedruckter Rand vorn und hinten
DOT = 18                                    # Durchmesser des Farbpunkts
DOT_RING = 1.5                              # schwarzer Rand (hält auch helle Farben sichtbar)
BAYER4 = ((0, 8, 2, 10), (12, 4, 14, 6), (3, 11, 1, 9), (15, 7, 13, 5))   # Raster für Graustufen
DOT_GAP = 5
CUT_GAP_MM = 4                              # Abstand zwischen Labels auf einem Streifen

MODES = (("tracks", "Tracks"), ("albums", "Alben (je Exemplar)"))
MODE_COLUMNS = {
    "tracks": ("number", "artist", "title", "album", "album_artist", "bpm", "key", "color", "genre",
               "year", "disc", "rating", "duration", "tags", "comment"),
    "albums": ("artist", "album", "label", "catalog_number", "format", "media_condition",
               "sleeve_condition", "sale_value", "price", "year", "date_purchased", "location", "note",
               "tags", "comment"),
}
COLUMNS = MODE_COLUMNS["tracks"]
MODE_TITLES = {
    "tracks": {"number": "Nr.", "artist": "Interpret", "title": "Titel", "album": "Album",
               "album_artist": "Album-Interpret", "bpm": "BPM", "key": "Tonart", "color": "Farbe",
               "genre": "Genre", "year": "Jahr", "disc": "Disc", "rating": "Bewertung",
               "duration": "Dauer", "tags": "Tags", "comment": "Kommentar"},
    "albums": {"artist": "Interpret", "album": "Album", "label": "Label", "catalog_number": "Kat.-Nr.",
               "format": "Format", "media_condition": "Zustand Tonträger",
               "sleeve_condition": "Zustand Hülle", "sale_value": "Verkaufswert", "price": "Kaufpreis",
               "year": "Jahr", "date_purchased": "Kaufdatum", "location": "Standort", "note": "Notiz",
               "tags": "Tags", "comment": "Kommentar"},
}
COLUMN_TITLES = MODE_TITLES["tracks"]
RIGHT_ALIGNED = {"bpm", "duration", "sale_value", "price"}
# Höchstbreite in mm für Spalten mit langem Text (länger wird mit … gekürzt)
MODE_MAX_MM = {
    "tracks": {"artist": 45, "title": 60, "album": 40, "album_artist": 40, "color": 25, "genre": 25,
               "tags": 35, "comment": 40},
    "albums": {"artist": 45, "album": 55, "label": 30, "catalog_number": 25, "location": 25, "note": 40,
               "tags": 35, "comment": 40},
}
DEFAULT_MAX_MM = MODE_MAX_MM["tracks"]
# Spalten mit Darstellungsvarianten: (Wert, Titel), der erste ist die Vorgabe
VARIANTS = {"color": (("name", "Punkt und Name"), ("dot", "nur Punkt")),
            "genre": (("first", "erstes Genre"), ("all", "alle Genres"))}
MODE_DEFAULT_ON = {
    "tracks": ("number", "artist", "title", "bpm", "key", "color", "genre", "rating", "duration"),
    "albums": ("artist", "album", "label", "catalog_number", "media_condition", "sleeve_condition",
               "sale_value"),
}


# Album-Etiketten: ein Exemplar je Label auf zwei Zeilen; diese Spalten stehen anfangs oben
ALBUM_FIRST_LINE = ("artist", "album", "year")


def _mode(mode):
    return mode if mode in MODE_COLUMNS else "tracks"


def column_titles(mode="tracks"):
    return MODE_TITLES[_mode(mode)]


def _column(key, on=None, max_mm=None, variant=None, mode="tracks", line=None):
    mode = _mode(mode)
    entry = {"key": key, "on": key in MODE_DEFAULT_ON[mode] if on is None else bool(on)}
    if key in MODE_MAX_MM[mode]:
        entry["max"] = MODE_MAX_MM[mode][key] if max_mm is None else max_mm
    if key in VARIANTS and mode == "tracks":
        choices = [v for v, _t in VARIANTS[key]]
        entry["variant"] = variant if variant in choices else choices[0]
    if mode == "albums":
        entry["line"] = line if line in (1, 2) else (1 if key in ALBUM_FIRST_LINE else 2)
    return entry


def default_layout(mode="tracks"):
    return [_column(key, mode=mode) for key in MODE_COLUMNS[_mode(mode)]]


DEFAULT_LAYOUT = default_layout("tracks")


def normalize_layout(layout, mode="tracks"):
    """Spaltenliste [{key, on, max?, variant?}] bereinigen: unbekannte und doppelte Spalten weg,
    fehlende (z. B. später hinzugekommene) ausgeschaltet hinten anhängen."""
    mode = _mode(mode)
    result, seen = [], set()
    for entry in layout or ():
        key = entry.get("key") if isinstance(entry, dict) else None
        if key in MODE_TITLES[mode] and key not in seen:
            seen.add(key)
            result.append(_column(key, entry.get("on", False), entry.get("max"), entry.get("variant"), mode,
                                  entry.get("line")))
    if not result:
        return default_layout(mode)
    return result + [_column(key, False, mode=mode) for key in MODE_COLUMNS[mode] if key not in seen]


def layout_from(keys, max_mm=None, variants=None, mode="tracks"):
    """Spaltenliste mit genau diesen Spalten in dieser Reihenfolge eingeschaltet."""
    max_mm, variants = max_mm or {}, variants or {}
    return normalize_layout([_column(k, True, max_mm.get(k), variants.get(k), mode) for k in keys], mode)


# Eingebaute Vorlagen: Inhalt, Spalten und Zeilen je Label auf Papier
BUILTIN_TEMPLATES = {
    "Standard": {"mode": "tracks", "columns": DEFAULT_LAYOUT, "rows": 2},
    "DJ kompakt": {"mode": "tracks", "columns": layout_from(("number", "title", "bpm", "key", "color"),
                                                            {"title": 50}, {"color": "dot"}), "rows": 2},
    "Archiv": {"mode": "albums", "columns": default_layout("albums"), "rows": 2},
}


# ---------- Alben ----------
class AlbumItem:
    """Ein Exemplar eines Albums für das Etikett: tracks = die gewählten Tracks dieses Albums,
    copy = das Exemplar (oder None, wenn es kein passendes gibt)."""
    def __init__(self, tracks, copy):
        self.tracks, self.copy = tracks, copy


def _album_artist(tracks):
    first = tracks[0]
    if first.album_artist:
        return first.album_artist
    artists = {t.artist.casefold() for t in tracks if t.artist}
    return first.artist if len(artists) <= 1 else "Various Artists"


def album_items(tracks):
    """Gewählte Tracks -> AlbumItems in Tabellenreihenfolge: je Album (Album-Interpret bzw.
    Interpret + Albumname; ohne Album der Titel) ein Eintrag je physischem Exemplar im Besitz
    (gleiche Exemplare an mehreren Tracks zählen einmal). Hat ein Album keines, gibt es einen
    Eintrag ohne Exemplar-Angaben."""
    groups, order = {}, []
    for track in tracks:
        name = track.album or track.title or ""
        artist = (track.album_artist or ("" if track.album else track.artist) or "").casefold()
        key = (artist, name.casefold())
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append(track)
    items = []
    for key in order:
        group = groups[key]
        copies, seen = [], set()
        for track in group:
            for copy in track.copies:
                if copy.status != "owned" or copy.format == "file":
                    continue
                sig = (copy.format, copy.label.casefold(), copy.catalog_number.casefold(),
                       copy.date_released, copy.media_condition, copy.sleeve_condition)
                if sig not in seen:
                    seen.add(sig)
                    copies.append(copy)
        items.extend(AlbumItem(group, copy) for copy in copies or [None])
    return items


def _money(value):
    if value is None:
        return ""
    text = f"{value:.2f}".replace(".", ",")
    return (text[:-3] if text.endswith(",00") else text) + " €"


def album_fields(item):
    first, copy = item.tracks[0], item.copy
    c = (lambda attr: getattr(copy, attr) or "") if copy else (lambda attr: "")
    year = first.year or c("date_released")[:4]
    return {
        "artist": _album_artist(item.tracks),
        "album": first.album or first.title or "",
        "label": c("label"),
        "catalog_number": c("catalog_number"),
        "format": FORMAT_LABELS.get(copy.format, copy.format) if copy else "",
        "media_condition": c("media_condition"),
        "sleeve_condition": c("sleeve_condition"),
        "sale_value": _money(copy.sale_value) if copy else "",
        "price": _money(copy.price) if copy else "",
        "year": year,
        "date_purchased": c("date_purchased"),
        "location": c("location"),
        "note": c("note").splitlines()[0] if copy and copy.note else "",
        "tags": ", ".join(_album_tags(item.tracks)),
        "comment": next((_first_line(t.comment) for t in item.tracks if _first_line(t.comment)), ""),
    }


def _first_line(text):
    """Erste nicht leere Zeile (mehrzeilige Kommentare passen nicht auf ein Label)."""
    return next((line.strip() for line in (text or "").splitlines() if line.strip()), "")


def _album_tags(tracks):
    """Tags aller Tracks eines Albums, ohne Doppelte (Schreibweise des ersten Vorkommens)."""
    found = {}
    for track in tracks:
        for tag in track.tag_list():
            found.setdefault(tag.casefold(), tag)
    return list(found.values())


def _luminance(hexvalue):
    r, g, b = (int(hexvalue[i:i + 2], 16) / 255 for i in (1, 3, 5))
    return 0.299 * r + 0.587 * g + 0.114 * b


def color_gray(key):
    """Graustufe (0 = schwarz, 1 = weiß) für den Farbpunkt im Schwarzweiß-Druck. Die Farben werden
    nach ihrer Helligkeit geordnet und gleichmäßig auf 0,1 bis 0,9 verteilt, damit sich auch
    ähnlich helle Farben (Rot, Pink, Lila) unterscheiden lassen. None ohne Farbe."""
    if not COLOR_VALUES.get(key):
        return None
    ranked = sorted((k for k, v in COLOR_VALUES.items() if v), key=lambda k: _luminance(COLOR_VALUES[k]))
    return 0.1 + 0.8 * ranked.index(key) / max(len(ranked) - 1, 1)


def _dither_pattern(gray):
    """Wiederholtes 4×4-Raster: Anteil schwarzer Punkte = 1 − gray (geordnetes Dithering)."""
    tile = cairo.ImageSurface(cairo.FORMAT_RGB24, 4, 4)
    data = tile.get_data()
    stride = tile.get_stride()
    for y in range(4):
        for x in range(4):
            value = 0 if BAYER4[y][x] + 0.5 > gray * 16 else 255
            data[y * stride + x * 4:y * stride + x * 4 + 3] = bytes((value, value, value))
    tile.mark_dirty()
    pattern = cairo.SurfacePattern(tile)
    pattern.set_extend(cairo.EXTEND_REPEAT)
    pattern.set_filter(cairo.FILTER_NEAREST)
    return pattern


def format_bpm2(value):
    """128 -> "128,00" (immer zwei Nachkommastellen); 0 -> ""."""
    return ("%.2f" % value).replace(".", ",") if value else ""


def format_duration(seconds):
    return f"{seconds // 60}:{seconds % 60:02d}" if seconds else ""


def label_key(text):
    """Tonart im eingestellten Format; bei „wie gespeichert“ einheitlich als Am/E (sonst stünden
    auf einem Label womöglich verschiedene Schreibweisen)."""
    fmt = keys.current_format()
    return keys.convert(text, "musical" if fmt == "original" else fmt)


def track_fields(track, variants=None):
    """Die Texte eines Tracks je Spalte (die Farbe als Schlüssel, gezeichnet wird Punkt + Name)."""
    genres = track.genre_list()
    all_genres = (variants or {}).get("genre") == "all"
    return {
        "number": track.number or "",
        "artist": track.artist or "",
        "title": track.title or "",
        "album": track.album or "",
        "album_artist": track.album_artist or "",
        "bpm": format_bpm2(track.bpm),
        "key": label_key(track.musical_key),
        "color": track.color or "",
        "genre": ", ".join(genres) if all_genres else (genres[0] if genres else ""),
        "year": track.year or "",
        "disc": track.disc or "",
        "rating": format_rating(track.rating),
        "duration": format_duration(track.duration),
        "tags": ", ".join(track.tag_list()),
        "comment": _first_line(track.comment),
    }


def item_fields(item, variants=None):
    """Texte je Spalte für einen Track oder ein AlbumItem."""
    return album_fields(item) if isinstance(item, AlbumItem) else track_fields(item, variants)


def pairs(tracks, per_label=ROWS):
    """[t1, t2, t3] -> [[t1, t2], [t3]] (in Tabellenreihenfolge)."""
    return [tracks[i:i + per_label] for i in range(0, len(tracks), per_label)]


class LabelRenderer:
    def __init__(self, layout=None, rows=ROWS, font=FONT, font_px=FONT_PX, paper=False, mode="tracks"):
        """layout: Spaltenliste (siehe normalize_layout), rows: Tracks je Label. Im Modus "albums"
        trägt jedes Label ein Exemplar auf zwei Zeilen (Spalten je nach "line" oben oder unten).
        paper=True: für normale Drucker (Schrift ohne Hinting, damit Messen und Drucken in
        jeder Auflösung gleich breit ausfallen; Farbpunkt ohne Raster)."""
        self.paper = paper
        self.mode = _mode(mode)
        layout = normalize_layout(layout or default_layout(self.mode), self.mode)
        self.columns = [e["key"] for e in layout if e["on"]]
        if self.mode == "albums":
            self.rows, self.per_label = 2, 1         # Textzeilen je Label, Einträge je Label
            self.lines = [[e["key"] for e in layout if e["on"] and e["line"] == n] for n in (1, 2)]
        else:
            self.rows = self.per_label = max(1, int(rows))
            self.lines = None
        self.height = ROW_HEIGHT * self.rows
        self.variants = {e["key"]: e["variant"] for e in layout if "variant" in e}
        self.max_px = {e["key"]: ptouch.mm_to_dots(e["max"]) for e in layout if "max" in e}
        self.font = Pango.FontDescription.from_string(font)
        self.font.set_absolute_size(font_px * Pango.SCALE)
        self._measure = cairo.Context(cairo.ImageSurface(cairo.FORMAT_RGB24, 1, 1))

    # ---------- Text ----------
    def _layout(self, cr, text, width=None):
        layout = PangoCairo.create_layout(cr)
        options = cairo.FontOptions()
        options.set_antialias(cairo.ANTIALIAS_GRAY)
        if self.paper:
            options.set_hint_style(cairo.HINT_STYLE_NONE)
            options.set_hint_metrics(cairo.HINT_METRICS_OFF)
        else:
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
            if self.variants.get("color") == "dot":
                return DOT
            width = DOT + DOT_GAP + self._text_width(color_label(value))
        else:
            width = self._text_width(value)
        return min(width, self.max_px.get(column, width))

    def column_widths(self, tracks):
        """Breite je Spalte über die angegebenen Tracks; Spalten, die überall leer sind, entfallen."""
        widths = {}
        for track in tracks:
            fields = item_fields(track, self.variants)
            for column in self.columns:
                widths[column] = max(widths.get(column, 0), self._cell_width(column, fields[column]))
        return {c: widths[c] for c in self.columns if widths.get(c)}

    def _row_width(self, widths, columns):
        columns = [c for c in columns if c in widths]
        return sum(widths[c] + 2 * PAD for c in columns) + LINE * max(len(columns) - 1, 0)

    def label_width(self, widths):
        end = ptouch.mm_to_dots(END_MM)
        if self.lines:
            return 2 * end + max(self._row_width(widths, line) for line in self.lines)
        return 2 * end + self._row_width(widths, list(widths))

    # ---------- Zeichnen ----------
    def render(self, tracks, widths=None, color=False):
        """Zeichnet ein Label (bis zu self.rows Tracks) -> cairo.ImageSurface (RGB24, weiß/schwarz;
        mit color=True erscheint der Farbpunkt farbig, nur für die Vorschau)."""
        if widths is None:
            widths = self.column_widths(tracks)
        width = max(self.label_width(widths), 1)
        surface = cairo.ImageSurface(cairo.FORMAT_RGB24, width, self.height)
        cr = cairo.Context(surface)
        cr.set_source_rgb(1, 1, 1)
        cr.paint()
        self.draw(cr, tracks, widths, color)
        surface.flush()
        return surface

    def draw(self, cr, tracks, widths, color=False):
        """Zeichnet ein Label in einen beliebigen cairo-Kontext (Einheit: Druckpunkte des
        P-touch, Ursprung links oben, label_width(widths) × self.height), ohne Hintergrund."""
        cr.save()
        cr.set_source_rgb(0, 0, 0)
        end = ptouch.mm_to_dots(END_MM)
        if self.lines:                                  # ein Eintrag auf zwei Zeilen
            values = item_fields(tracks[0], self.variants) if tracks else {}
            for row, line in enumerate(self.lines):
                columns = [c for c in line if c in widths]
                if not any(values.get(c) for c in columns):
                    continue                            # ganze Zeile leer: keine Trennlinien
                x, top = end, row * ROW_HEIGHT
                for index, column in enumerate(columns):
                    self._draw_cell(cr, column, values[column], x + PAD, top, widths[column], color)
                    x += widths[column] + 2 * PAD
                    if index < len(columns) - 1:
                        cr.rectangle(x, top, LINE, ROW_HEIGHT)
                        cr.fill()
                        x += LINE
            cr.restore()
            return
        x = end
        columns = list(widths)
        fields = [item_fields(track, self.variants) for track in tracks[:self.rows]]
        for index, column in enumerate(columns):
            for row, values in enumerate(fields):
                self._draw_cell(cr, column, values[column], x + PAD, row * ROW_HEIGHT, widths[column], color)
            x += widths[column] + 2 * PAD
            if index < len(columns) - 1:              # senkrechte Trennlinie
                cr.rectangle(x, 0, LINE, self.height)
                cr.fill()
                x += LINE
        cr.restore()

    def _draw_cell(self, cr, column, value, x, top, width, color):
        if not value:
            return
        if column == "color":
            hexvalue = COLOR_VALUES.get(value, "")
            cx, cy, radius = x + DOT / 2, top + ROW_HEIGHT / 2, DOT / 2
            cr.save()
            if color and hexvalue:
                cr.set_source_rgb(*(int(hexvalue[i:i + 2], 16) / 255 for i in (1, 3, 5)))
            elif hexvalue and self.paper:            # der Drucker rastert selbst
                gray = color_gray(value)
                cr.set_source_rgb(gray, gray, gray)
            elif hexvalue:
                cr.set_antialias(cairo.ANTIALIAS_NONE)  # klare Rasterpunkte für den Druck
                cr.set_source(_dither_pattern(color_gray(value)))
            cr.arc(cx, cy, radius, 0, 6.2832)
            cr.fill()
            cr.set_source_rgb(0, 0, 0)
            cr.set_line_width(DOT_RING)
            cr.arc(cx, cy, radius - DOT_RING / 2, 0, 6.2832)
            cr.stroke()
            cr.restore()
            if self.variants.get("color") == "dot":
                return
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
