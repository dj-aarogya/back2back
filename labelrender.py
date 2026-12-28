"""Etiketten für Plattenhüllen: je Etikett zwei Tracks (auf Papier wahlweise mehr), je Track eine Zeile.

Spalten wählbar (siehe COLUMNS, DEFAULT_LAYOUT), Standard: Nr. | Interpret | Titel | BPM | Tonart |
● Farbe | Genre | Bewertung | Dauer.
Gezeichnet wird mit cairo/Pango in Punkten zu 1/180 Zoll (DPI): je Zeile ROW_HEIGHT Punkte hoch,
die Breite ergibt sich aus dem Inhalt. Auf Papier (labelsheet.py) wird das in mm umgerechnet. Der
Farbpunkt ist farbig oder, ohne Farbe, eine Graustufe (siehe color_gray).
"""
import gi
gi.require_version("Pango", "1.0")
gi.require_version("PangoCairo", "1.0")
gi.require_foreign("cairo")
import cairo
from gi.repository import Pango, PangoCairo

import keys
from models import COLOR_VALUES, FORMAT_LABELS, color_label, format_rating

DPI = 180                                   # Zeichenpunkte je Zoll
ROW_HEIGHT = 32                             # Höhe einer Zeile in Punkten (≈ 4,5 mm)
ROWS = 2                                    # Tracks je Etikett (Vorgabe)
HEIGHT = ROW_HEIGHT * ROWS
MAX_PAPER_ROWS = 8
FONT = "Sans Bold"
FONT_PX = 21                                # Schrifthöhe in Druckpunkten (≈ 3 mm)
PAD = 6                                     # Abstand Text–Trennlinie
LINE = 2                                    # Stärke der Trennlinien
END_MM = 3                                  # unbedruckter Rand vorn und hinten
DOT = 18                                    # Durchmesser des Farbpunkts
DOT_RING = 1.5                              # schwarzer Rand (hält auch helle Farben sichtbar)
DOT_GAP = 5


def mm_to_dots(mm):
    return int(round(mm * DPI / 25.4))


def dots_to_mm(dots):
    return dots * 25.4 / DPI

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
# Spalten, die in der Mitte gekürzt werden; die letzten KEEP_TAIL Zeichen (meist eine Nummer,
# z. B. „021“) bleiben immer sichtbar
MIDDLE_ELLIPSIS = {"catalog_number"}
KEEP_TAIL = 3
# Spalten mit Darstellungsvarianten: (Wert, Titel), der erste ist die Vorgabe
VARIANTS = {"number": (("position", "Position (A1), sonst Track-Nr."), ("file", "Track-Nr.")),
            "color": (("name", "Punkt und Name"), ("dot", "nur Punkt")),
            "genre": (("first", "erstes Genre"), ("all", "alle Genres"))}
MODE_DEFAULT_ON = {
    "tracks": ("number", "artist", "title", "bpm", "key", "color", "genre", "rating", "duration"),
    "albums": ("artist", "album", "label", "catalog_number", "media_condition", "sleeve_condition",
               "sale_value"),
}


# Album-Etiketten: ein Exemplar je Etikett auf zwei Zeilen; diese Spalten stehen anfangs oben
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


# Eingebaute Vorlagen: Inhalt, Spalten und Zeilen je Etikett auf Papier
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
        "number": (track.number if (variants or {}).get("number") == "file" else track.label_position()) or "",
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
    def __init__(self, layout=None, rows=ROWS, font=FONT, font_px=FONT_PX, mode="tracks"):
        """layout: Spaltenliste (siehe normalize_layout), rows: Tracks je Etikett. Im Modus "albums"
        trägt jedes Label ein Exemplar auf zwei Zeilen (Spalten je nach "line" oben oder unten).
        Schrift ohne Hinting, damit Messen und Drucken in jeder Auflösung gleich breit ausfallen."""
        self.mode = _mode(mode)
        layout = normalize_layout(layout or default_layout(self.mode), self.mode)
        self.columns = [e["key"] for e in layout if e["on"]]
        if self.mode == "albums":
            self.rows, self.per_label = 2, 1         # Textzeilen je Etikett, Einträge je Etikett
            self.lines = [[e["key"] for e in layout if e["on"] and e["line"] == n] for n in (1, 2)]
        else:
            self.rows = self.per_label = max(1, int(rows))
            self.lines = None
        self.height = ROW_HEIGHT * self.rows
        self.variants = {e["key"]: e["variant"] for e in layout if "variant" in e}
        self.max_px = {e["key"]: mm_to_dots(e["max"]) for e in layout if "max" in e}
        self.font = Pango.FontDescription.from_string(font)
        self.font.set_absolute_size(font_px * Pango.SCALE)
        self._measure = cairo.Context(cairo.ImageSurface(cairo.FORMAT_RGB24, 1, 1))

    # ---------- Text ----------
    def _layout(self, cr, text, width=None, ellipsize=Pango.EllipsizeMode.END):
        layout = PangoCairo.create_layout(cr)
        options = cairo.FontOptions()
        options.set_antialias(cairo.ANTIALIAS_GRAY)
        options.set_hint_style(cairo.HINT_STYLE_NONE)
        options.set_hint_metrics(cairo.HINT_METRICS_OFF)
        PangoCairo.context_set_font_options(layout.get_context(), options)
        layout.set_font_description(self.font)
        layout.set_text(text, -1)
        if width is not None:
            layout.set_width(width * Pango.SCALE)
            layout.set_ellipsize(ellipsize)
        return layout

    def _shorten_middle(self, text, width):
        """text so kürzen, dass er in width Pixel passt: „…“ in der Mitte, das Ende (mindestens
        KEEP_TAIL Zeichen) bleibt. Passt nicht einmal „…“ plus Ende, bleibt nur das Ende."""
        if self._text_width(text) <= width:
            return text
        head, tail = text[:(len(text) + 1) // 2], text[(len(text) + 1) // 2:]
        if len(tail) < KEEP_TAIL:
            head, tail = text[:-KEEP_TAIL], text[-KEEP_TAIL:]
        while head or len(tail) > KEEP_TAIL:
            if head and (len(head) >= len(tail) or len(tail) <= KEEP_TAIL):
                head = head[:-1]
            else:
                tail = tail[1:]
            candidate = head.rstrip() + "…" + tail.lstrip()
            if self._text_width(candidate) <= width:
                return candidate
        return "…" + tail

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
        end = mm_to_dots(END_MM)
        if self.lines:
            return 2 * end + max(self._row_width(widths, line) for line in self.lines)
        return 2 * end + self._row_width(widths, list(widths))

    # ---------- Zeichnen ----------
    def render(self, tracks, widths=None, color=False):
        """Zeichnet ein Label (bis zu self.rows Tracks) -> cairo.ImageSurface (RGB24, Vorschau und PNG;
        mit color=True erscheint der Farbpunkt farbig, sonst als Graustufe)."""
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
        """Zeichnet ein Label in einen beliebigen cairo-Kontext (Einheit: Punkte zu 1/DPI Zoll,
        Ursprung links oben, label_width(widths) × self.height), ohne Hintergrund."""
        cr.save()
        cr.set_source_rgb(0, 0, 0)
        end = mm_to_dots(END_MM)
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
            elif hexvalue:                           # ohne Farbe: Graustufe (der Drucker rastert)
                gray = color_gray(value)
                cr.set_source_rgb(gray, gray, gray)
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
        ellipsize = Pango.EllipsizeMode.END
        if column in MIDDLE_ELLIPSIS and value:
            value = self._shorten_middle(value, width)
            ellipsize = Pango.EllipsizeMode.START               # passt selbst „…021“ nicht: Ende bleibt
        layout = self._layout(cr, value, width, ellipsize)
        ink, logical = layout.get_pixel_extents()
        if column in RIGHT_ALIGNED:
            x += width - logical.width
        cr.move_to(x - logical.x, top + (ROW_HEIGHT - logical.height) / 2 - logical.y)
        PangoCairo.show_layout(cr, layout)

