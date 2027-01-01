import os
import re

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Graphene", "1.0")
from gi.repository import Gtk, Gio, Gdk, GLib, GObject, Graphene, Pango

import analysisundo
import covers
import keys
import matching
import shortcuts
import tips
from coverstrip import CoverStrip, STRIP_HEIGHT, STRIP_WIDTH, refresh_decks
from searchresults import SearchResults
from dnd import DropIndicator, check_list, enable_header_drag, make_popover, popup_at, row_of, set_drag_card, text_drop_target
from models import (COLOR_LABELS, COLOR_ORDER, COLOR_VALUES, FORMAT_LABELS, FORMATS, RATING_MAX, TRACK_COLORS,
                    GENRE_SEPARATOR, Copy, Track, color_label, format_bpm, format_rating, normalize_genres,
                    normalize_rating, parse_genres)
from sourcelist import (TRACK_DND_PREFIX, PLAYLISTS, LIBRARY, GONE, SYNC, FAVORITES, TAGS, collect_ids,
                        is_import_item)

# Filterspalten oben, von links nach rechts. Die Reihenfolge ist zugleich die Kaskade: jede
# Spalte zeigt nur Werte, die zu den Auswahlen links davon passen. Welche zu sehen sind, wählt
# man per Rechtsklick in die Filtertabellen. (Attribut, Spaltentitel, Plural für "Alle (n …)")
BROWSER_COLUMNS = [
    ("genre",       "Genre",     "Genres"),
    ("label",       "Label",     "Labels"),
    ("album",       "Album",     "Alben"),
    ("artist",      "Artist",    "Artists"),
    ("musical_key", "Tonart",    "Tonarten"),
    ("bpm",         "BPM",       "Bereiche"),
    ("decade",      "Jahrzehnt", "Jahrzehnte"),
    ("year",        "Jahr",      "Jahre"),
    ("rating",      "Bewertung", "Bewertungen"),
    ("color",       "Farbe",     "Farben"),
]
DEFAULT_FILTERS = ("genre", "label", "album", "artist")
BPM_STEP = 5                        # Breite der BPM-Bereiche (120–124, 125–129 …)


def _fmt_number(n):
    return str(n) if n else ""


# „Exemplar hinzufügen“: diese Felder übernimmt das neue Exemplar vom vorhandenen
COPY_TAKEOVER = ("label", "catalog_number", "date_released", "date_purchased", "merchant")


def total_time(seconds):
    """Gesamtdauer für die Statuszeile: „42:05“, „3:02:10“ oder „2 T 3:02:10“."""
    seconds = int(seconds)
    days, rest = divmod(seconds, 86400)
    h, rest = divmod(rest, 3600)
    m, s = divmod(rest, 60)
    text = f"{h}:{m:02d}:{s:02d}" if h or days else f"{m}:{s:02d}"
    return f"{days} T {text}" if days else text


def status_text(count, seconds, selected=0, selected_seconds=0):
    """„120 Tracks · 8:23:10“, bei mehreren markierten dazu „· 5 markiert (24:10)“."""
    text = f"{count} Track{'' if count == 1 else 's'} · {total_time(seconds)}"
    if selected > 1:
        text += f" · {selected} markiert ({total_time(selected_seconds)})"
    return text


def _fmt_duration(sec):
    return f"{sec // 60}:{sec % 60:02d}" if sec else ""


def _fmt_one_line(text):
    """Mehrzeiliger Text in einer Tabellenzeile: Zeilen mit „ · “ verbunden."""
    return " · ".join(line.strip() for line in (text or "").splitlines() if line.strip())


def _fmt_heart(flag):
    return "♥" if flag else ""


def _fmt_check(flag):
    return "✓" if flag else ""


def _fmt_color(key):
    """Farbmarkierung als farbiger Punkt (Pango-Markup)."""
    value = COLOR_VALUES.get(key, "")
    return f'<span foreground="{value}">●</span>' if value else ""


PREPARED_HINTS = ("Noch kein Beatgrid, keine Cues", "Beatgrid, noch keine Cues", "Cues, noch kein Beatgrid",
                  "Beatgrid und Cues")


def _fmt_prepared(state):
    """Was der Track schon hat (Track.prepared): ▥ Beatgrid, ▼ Cues; Fehlendes ist blass."""
    return " ".join(f'<span foreground="{color}">{sign}</span>' if state & bit else f'<span alpha="15%">{sign}</span>'
                    for bit, sign, color in ((1, "▥", "#3584e4"), (2, "▼", "#e66100")))


# Spalten, deren Formatierer Pango-Markup statt reinem Text liefert
MARKUP_COLUMNS = {"color", "prepared"}


def _color_id(key):
    """Kennung des eigenen Menüeintrags einer Farbe (Attribut "custom" im Kontextmenü)."""
    return "color-" + (key or "none")


def natural_key(text):
    """Sortierschlüssel, der Zahlen als Zahlen behandelt: "A2" < "A10", "2" < "10"."""
    return [(0, int(part)) if part.isdigit() else (1, part.casefold())
            for part in re.split(r"(\d+)", text or "") if part]


def values_of(track, attr):
    """Werte eines Tracks für die Filtertabellen oben (zwischengespeichert je Track)."""
    return track.cached(("values", attr), lambda t: _values_of(t, attr))


def folded_values_of(track, attr):
    """values_of klein geschrieben als Menge (zum Vergleichen mit der Auswahl)."""
    return track.cached(("folded", attr), lambda t: frozenset(v.casefold() for v in values_of(t, attr)))


def _values_of(track, attr):
    """Werte eines Tracks für die Filtertabellen oben. Ein Track kann mehrere haben:
    Genre mit mehreren Einträgen (Semikolon), Artist zusätzlich mit dem Album-Interpreten."""
    if attr == "genre":
        return track.genre_list() or [""]
    if attr == "artist":
        listed = track.artist_list()
        if listed:                                   # gepflegte Künstlerliste hat Vorrang
            return listed
        values = [track.artist]
        if track.album_artist and track.album_artist != track.artist:
            values.append(track.album_artist)
        return [v for v in values if v] or [""]
    if attr == "musical_key":                        # „Am“, „8A“ und „8m“ sind ein Eintrag
        parsed = keys.parse(track.musical_key)
        return [keys.name(*parsed, "camelot") if parsed else (track.musical_key or "")]
    if attr == "bpm":
        return [str(int(track.bpm // BPM_STEP * BPM_STEP)) if track.bpm and track.bpm > 0 else ""]
    if attr in ("year", "decade"):
        year = (track.date_released or "")[:4]
        if not (len(year) == 4 and year.isdigit()):
            return [""]
        return [year if attr == "year" else str(int(year) // 10 * 10)]
    if attr == "rating":
        return [str(normalize_rating(track.rating)) if track.rating else ""]
    return [getattr(track, attr) or ""]


EMPTY_LABELS = {"rating": "(Keine Bewertung)", "color": "(Keine Farbe)"}


def filter_markup(attr, value):
    """Anzeige eines Filterwerts (Pango-Markup)."""
    if not value:
        return GLib.markup_escape_text(EMPTY_LABELS.get(attr, "(Unbekannt)"))
    text = value
    if attr == "musical_key":
        parsed = keys.parse(value)
        if parsed:
            fmt = keys.current_format()
            text = keys.name(*parsed, "musical" if fmt == "original" else fmt)
    elif attr == "bpm":
        text = f"{value}–{int(value) + BPM_STEP - 1}"
    elif attr == "decade":
        text = f"{value}er"
    elif attr == "rating":
        text = format_rating(int(value))
    elif attr == "color":
        dot = COLOR_VALUES.get(value)
        label = GLib.markup_escape_text(color_label(value) or value)
        return f'<span foreground="{dot}">●</span> {label}' if dot else label
    return GLib.markup_escape_text(text)


def filter_sort_key(attr, value):
    """Reihenfolge der Werte einer Filterspalte; „(Unbekannt)“ steht vorn."""
    if not value:
        return (0, 0)
    if attr == "musical_key":
        return (1, keys.sort_key(value))
    if attr in ("bpm", "year", "decade"):
        return (1, int(value))
    if attr == "rating":
        return (1, -int(value))                      # beste zuerst
    if attr == "color":
        return (1, COLOR_ORDER.get(value, 99))
    return (1, value.casefold())


# Track-Tabelle: (Attribut, Titel, Breite, Formatierer, Sortierart) in der Reihenfolge der Grundeinstellung
# Sortierart: "text", "num" (Zahl), "natural" (Text mit Zahlen, z. B. "A2"), "bool" oder
# "color" (Reihenfolge der Farben wie in rekordbox, ohne Farbe zuerst) oder "key" (Quintenzirkel).
# "#" ist die Position in der angezeigten Liste (bei Playlists die Playlist-Reihenfolge), "Nr." die Position
# auf dem ersten Exemplar (A1, B2 …), sonst die Track-Nr. der Datei. Label, Kat.-Nr. (Katalognummer), Gekauft,
# Erschienen und Format stammen vom (ersten) Exemplar des Tracks.
TRACK_COLUMNS = [
    ("position",       "#",               45,   _fmt_number,   "num"),
    ("prepared",       "▥ ▼",             50,   _fmt_prepared, "num"),
    ("cover",          "Cover",           STRIP_WIDTH, None, None),
    ("favorite",       "♥",               35,   _fmt_heart,    "bool"),
    ("color",          "Farbe",           50,   _fmt_color,    "color"),
    ("genre",          "Genre",           120,  str,           "text"),
    ("bpm",            "BPM",             60,   format_bpm,    "num"),
    ("musical_key",    "Key",             50,   keys.convert,  "key"),
    ("rating",         "Bewertung",       90,   format_rating, "num"),
    ("disc",           "Disc",            50,   str,           "natural"),
    ("number",         "Track",           55,   str,           "natural"),
    ("copy_position",  "Nr.",             45,   str,           "natural"),
    ("title",          "Titel",           280,  str,           "text"),
    ("duration",       "Dauer",           60,   _fmt_duration, "num"),
    ("artist",         "Artist",          200,  str,           "text"),
    ("album",          "Album",           220,  str,           "text"),
    ("compilation",    "Comp.",           55,   _fmt_check,    "bool"),
    ("album_artist",   "Album-Interpret", 130,  str,           "text"),
    ("label",          "Label",           170,  str,           "text"),
    ("catalog_number", "Kat.-Nr.",        90,   str,           "text"),
    ("formats",        "Format",          90,   str,           "text"),
    ("date_purchased", "Gekauft",         95,   str,           "text"),
    ("date_released",  "Erschienen",      95,   str,           "text"),
    ("date_added",     "Hinzugefügt",     100,  str,           "text"),
    ("isrc",           "ISRC",            115,  str,           "text"),
    ("comment",        "Kommentar",       160,  _fmt_one_line, "text"),
    ("tags",           "Tags",            140,  str,           "text"),
]
FILL_COLUMN = "title"               # füllt den freien Platz, wenn das Fenster breiter ist als alle Spalten

# Spalten, die erst eingeblendet werden, wenn man sie im Spaltenmenü wählt (auch bei gespeicherten
# Tabellen-Einstellungen, die sie noch nicht kennen)
HIDDEN_BY_DEFAULT = ("disc", "number", "isrc", "comment", "tags")

# Namen im Spaltenmenü, wo der Spaltentitel zu knapp ist; Spalten, die nie verschwinden dürfen
COLUMN_MENU_LABELS = {"position": "# (Stelle in der Liste)", "prepared": "▥ ▼ Beatgrid und Cues",
                      "copy_position": "Nr. (Position A1, B2 …, sonst Track-Nr.)", "favorite": "♥ Favorit",
                      "number": "Track-Nr. der Datei", "musical_key": "Key (Tonart)",
                      "compilation": "Compilation", "catalog_number": "Katalognummer"}
ALWAYS_VISIBLE = {"title", "position"}


def search_text(track):
    """Alles, worin die Suche sucht (klein geschrieben): Track-Felder und Angaben der Exemplare.
    Zwischengespeichert je Track (und Tonart-Schreibweise)."""
    return track.cached(("search", keys.current_format()), _search_text)


def _search_text(track):
    parts = [track.title, track.artist, track.artists, track.album_artist, track.album,
             track.genre, track.label, track.catalog_number, track.musical_key,
             keys.convert(track.musical_key), track.formats, track.comment, track.tags]
    for copy in track.copies:
        parts += [copy.label, copy.catalog_number, copy.merchant, copy.note, copy.location]
    return " ".join(p for p in parts if p).casefold()


# Mindesthöhen: die Filtertabellen zeigen immer ihre Kopfzeile und FILTER_MIN_ROWS Zeilen ("Alle" und
# zwei Werte), die Track-Tabelle ihre Kopfzeile und TABLE_MIN_ROWS Zeilen
FILTER_MIN_ROWS = 3
TABLE_MIN_ROWS = 3
ROW_PADDING = 16                    # Innenabstand einer Tabellenzeile über der Schrifthöhe (Pixel)


def row_height():
    """Ungefähre Höhe einer Tabellenzeile: Schrifthöhe plus Innenabstand."""
    _minimum, natural, _b, _b2 = Gtk.Label(label="Ag").measure(Gtk.Orientation.VERTICAL, -1)
    return natural + ROW_PADDING


def _compare(a, b):
    return (a > b) - (a < b)


class BrowserColumn(Gtk.ScrolledWindow):
    """Eine Auswahl-Tabelle (Genre, Label, ...) mit Eintrag "Alle" an erster Stelle."""
    __gsignals__ = {
        "value-changed": (GObject.SignalFlags.RUN_FIRST, None, ()),
    }

    def __init__(self, attr, title, plural):
        super().__init__(hexpand=True)
        self.attr = attr
        self.title = title
        self.plural = plural
        self._quiet = False

        # Anzeige als Gtk.StringList (Markup) – schnell auch mit Tausenden Einträgen; die Werte
        # stehen parallel in self._values (None = „Alle“)
        self.store = Gtk.StringList()
        self._values = []
        self.selection = Gtk.SingleSelection(model=self.store)
        self.selection.set_autoselect(True)
        self.selection.set_can_unselect(False)

        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", lambda f, li: li.set_child(
            Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END, use_markup=True)))
        factory.connect("bind", lambda f, li: li.get_child().set_markup(li.get_item().get_string()))

        view = Gtk.ColumnView(model=self.selection)
        view.append_column(Gtk.ColumnViewColumn(title=title, factory=factory, expand=True))
        self.set_child(view)
        self.set_min_content_height((FILTER_MIN_ROWS + 1) * row_height())   # + Kopfzeile

        self.selection.connect("selection-changed", self._on_sel)

    @property
    def selected_value(self):
        pos = self.selection.get_selected()
        return self._values[pos] if 0 <= pos < len(self._values) else None

    @property
    def selected_text(self):
        """Angezeigter Text der Auswahl (ohne Markup), für Hinweise."""
        value = self.selected_value
        if value is None:
            return None
        return Pango.parse_markup(filter_markup(self.attr, value), -1, "\0")[2]

    def reset(self):
        """Auswahl vergessen (beim Wechsel der Quelle). Die Einträge bleiben bis zum nächsten
        set_values stehen (sonst würde die Liste geleert und gleich wieder gefüllt)."""
        self._forget = True
        if self.selection.get_selected() not in (0, Gtk.INVALID_LIST_POSITION) and self._values:
            self._quiet = True
            self.selection.set_selected(0)
            self._quiet = False

    def set_values(self, values):
        """Werteliste ersetzen. Die bisherige Auswahl bleibt, wenn der Wert noch existiert."""
        current = None if getattr(self, "_forget", False) else self.selected_value
        self._forget = False
        unique = {}
        for value in values:                   # "Rock" und "rock" sind derselbe Eintrag
            unique.setdefault(value.casefold(), value)
        values = sorted(unique.values(), key=lambda v: filter_sort_key(self.attr, v))
        new = [None] + values
        labels = [f"Alle ({len(values)} {GLib.markup_escape_text(self.plural)})"]
        labels += [filter_markup(self.attr, v) for v in values]
        idx = 0
        if current is not None:
            wanted = current.casefold()
            idx = next((i for i, v in enumerate(new) if v is not None and v.casefold() == wanted), 0)

        self._quiet = True
        if new != self._values or labels != getattr(self, "_labels", None):
            self._values, self._labels = new, labels
            self.store.splice(0, self.store.get_n_items(), labels)
        if self.selection.get_selected() != idx:
            self.selection.set_selected(idx)
        self._quiet = False

    def _on_sel(self, selection, position, n_items):
        if not self._quiet:
            self.emit("value-changed")


class TrackBrowser(Gtk.Paned):
    """Oben: Browser-Spalten. Unten: Track-Tabelle."""
    __gsignals__ = {
        "track-activated":  (GObject.SignalFlags.RUN_FIRST, None, (object,)),
        # Playlist wurde hier geändert (Tracks entfernt oder umsortiert)
        "playlist-edited":  (GObject.SignalFlags.RUN_FIRST, None, (object,)),
        # Nutzer will Tracks aus der Mediathek löschen (Liste von Track-Objekten)
        "delete-requested": (GObject.SignalFlags.RUN_FIRST, None, (object,)),
        # Nutzer will Tracks bearbeiten (Liste von Track-Objekten)
        "edit-requested":   (GObject.SignalFlags.RUN_FIRST, None, (object,)),
        # Nutzer will einen Track in Deck A (0) oder B (1) öffnen (Cues bearbeiten, Übergänge probieren)
        "deck-requested": (GObject.SignalFlags.RUN_FIRST, None, (object, int)),
        # Nutzer will Dateien der Tracks neu einsortieren lassen
        "organize-requested": (GObject.SignalFlags.RUN_FIRST, None, (object,)),
        "analysis-requested": (GObject.SignalFlags.RUN_FIRST, None, (object,)),
        # Nutzer will Raster und Tonart der Tracks wie vor der letzten Analyse haben
        "grid-checked": (GObject.SignalFlags.RUN_FIRST, None, (object,)),
        "analysis-undo-requested": (GObject.SignalFlags.RUN_FIRST, None, (object,)),
        "tags-requested": (GObject.SignalFlags.RUN_FIRST, None, (object,)),
        # Nutzer will die Album-Exemplare der Tracks im Inventar sehen
        "inventory-requested": (GObject.SignalFlags.RUN_FIRST, None, (object,)),
        # Nutzer will die Künstlerliste aus Artist und Titel ableiten lassen
        "artists-requested": (GObject.SignalFlags.RUN_FIRST, None, (object,)),
        # Nutzer will Etiketten für die Tracks drucken
        "labels-requested": (GObject.SignalFlags.RUN_FIRST, None, (object,)),
        # Tracks wurden hier geändert (z. B. Favorit), zum Speichern
        "tracks-edited":    (GObject.SignalFlags.RUN_FIRST, None, (object,)),
        # Nur Bewertung oder Farbe geändert: betrifft keine Listen der Seitenleiste, nur Speichern
        "tracks-retouched": (GObject.SignalFlags.RUN_FIRST, None, (object,)),
        # Sortierung, Spaltenbreite oder -sichtbarkeit wurden geändert (zum Speichern)
        "table-changed":    (GObject.SignalFlags.RUN_FIRST, None, ()),
        # „Passend“ wurde ein- oder ausgeschaltet (main liefert dann den Bezug)
        "match-toggled":    (GObject.SignalFlags.RUN_FIRST, None, (bool,)),
    }

    def __init__(self, library):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.library = library          # dict: track_id -> Track
        self.context = None             # aktuell angezeigtes Sidebar-Item
        self._base = []                 # Tracks des aktuellen Kontexts
        self._indicator = DropIndicator()
        self._drag_ids = set()          # IDs der gerade gezogenen Tracks
        self._drag_text = ""
        self._query = []                # Suchbegriffe (klein geschrieben), alle müssen vorkommen
        self._scope = ""                # "" = aktuelle Ansicht filtern, sonst Source-Schlüssel für die Suche

        # ----- oben: Browser-Spalten -----
        top = Gtk.Box(homogeneous=True)
        self.columns = []               # alle Filterspalten in Kaskaden-Reihenfolge (auch ausgeblendete)
        for attr, title, plural in BROWSER_COLUMNS:
            col = BrowserColumn(attr, title, plural)
            col.connect("value-changed", self._on_browser_changed)
            self.columns.append(col)
        self._filter_box = top
        self._shown_filters = list(DEFAULT_FILTERS)
        self._place_filters()
        self._setup_filter_menu(top)

        # ----- unten: Track-Tabelle -----
        self.track_store = Gio.ListStore(item_type=Track)
        self.view = Gtk.ColumnView()
        # Sortiert wird in Python (_sorted), nicht über einen Gtk.SortListModel: GTK fragte dabei
        # für jeden Vergleich die Track-Eigenschaften über Python ab (bei 10.000 Tracks ~0,3 s).
        # Die Spaltenköpfe (Sortierpfeile, Klick) bleiben die von Gtk.ColumnView.
        self._sort_kinds = {spec[0]: spec[4] for spec in TRACK_COLUMNS}
        self.selection = Gtk.MultiSelection(model=self.track_store)
        self.view.set_model(self.selection)
        self._default_columns = None    # Grundeinstellung der Spalten (siehe apply_table_state)
        self._pos_column = None         # Spalte "#": Sortierung danach = Listenreihenfolge
        self._column_attrs = {}         # ColumnViewColumn -> Attribut (zum Speichern der Breiten)
        for spec in TRACK_COLUMNS:
            column = self._make_column(*spec)
            self._column_attrs[column] = spec[0]
            if spec[0] == "position":
                self._pos_column = column
            elif spec[0] == "cover":
                self._cover_column = column
            self.view.append_column(column)
        enable_header_drag(self.view, next(c for c, a in self._column_attrs.items() if a == FILL_COLUMN))
        self._reset_sort()
        self.view.get_sorter().connect("changed", self._on_sort_changed)
        self.view.connect("activate", self._on_activate)

        key_controller = Gtk.EventControllerKey()
        key_controller.connect("key-pressed", self._on_key)
        self.view.add_controller(key_controller)

        self._setup_context_menu()

        # Suchzeile über der Tabelle
        self.search = Gtk.SearchEntry(hexpand=True, placeholder_text=f"Suchen … ({shortcuts.pretty(shortcuts.primary('f'))})")
        self.search.connect("search-changed", self._on_search_changed)
        self.search.connect("stop-search", self._on_stop_search)
        self._scopes = [("", "Aktuelle Ansicht"), (LIBRARY, "Mediathek")]
        self._scopes += [(key, label) for key, label in FORMATS] + [(GONE, "Abgegeben")]
        self._scope_menu = Gtk.DropDown.new_from_strings([label for _k, label in self._scopes])
        self._scope_menu.set_tooltip_text(
            "Wo gesucht wird: in den angezeigten Tracks (filtert die Tabelle) oder in der ganzen "
            "Mediathek bzw. nur in einer Source (Treffer erscheinen in einer Liste über der Tabelle)")
        self._scope_menu.connect("notify::selected", self._on_scope_changed)
        self._hits = Gtk.Label(xalign=1, css_classes=["dim-label"])
        # Filtertabellen ein-/ausklappen
        self._filter_label = Gtk.Label(label="Filter")
        toggle_box = Gtk.Box(spacing=4)
        self._filter_arrow = Gtk.Image(icon_name="pan-up-symbolic")
        toggle_box.append(self._filter_arrow)
        toggle_box.append(self._filter_label)
        self.filter_toggle = Gtk.ToggleButton(child=toggle_box, active=True,
                                              tooltip_text="Filtertabellen ein-/ausklappen; Rechtsklick in die Filtertabellen wählt die Spalten")
        self.filter_toggle.connect("toggled", self._on_filter_toggled)
        bar = Gtk.Box(spacing=6, margin_top=6, margin_bottom=6, margin_start=6, margin_end=6)
        bar.append(self.filter_toggle)
        self._setup_match(bar)
        bar.append(self.search)
        bar.append(self._scope_menu)
        bar.append(self._hits)

        shortcut = Gtk.ShortcutController(scope=Gtk.ShortcutScope.GLOBAL)
        shortcut.add_shortcut(Gtk.Shortcut.new(
            Gtk.ShortcutTrigger.parse_string(shortcuts.primary("f")),
            Gtk.CallbackAction.new(lambda *args: self.get_mapped() and (self.search.grab_focus() or True))))
        shortcut.add_shortcut(Gtk.Shortcut.new(
            Gtk.ShortcutTrigger.parse_string(shortcuts.primary("j")),
            Gtk.CallbackAction.new(lambda *args: self.get_mapped() and (self._popup_column_menu(40, 30) or True))))
        self.add_controller(shortcut)
        self._setup_column_menu()
        self._setup_foreign_drop()

        scroll = Gtk.ScrolledWindow(child=self.view, vexpand=True,
                                    min_content_height=row_height() + TABLE_MIN_ROWS
                                    * max(row_height(), STRIP_HEIGHT + ROW_PADDING))   # Zeilen mit Cover
        table_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.results = SearchResults()
        self.results.connect("track-activated", lambda w, t: self.emit("track-activated", t))
        self._siblings = None
        self.results.connect("edit-requested", lambda w, tracks: self._results_edit(tracks))
        self.results.connect("reveal-requested", lambda w, tracks: self._reveal_file(tracks))
        self._results_revealer = Gtk.Revealer(child=self.results, reveal_child=False,
                                              transition_type=Gtk.RevealerTransitionType.SLIDE_DOWN)
        table_box.append(bar)
        table_box.append(self._match_revealer)
        table_box.append(self._results_revealer)
        table_box.append(scroll)
        # Statuszeile: Anzahl und Gesamtdauer der angezeigten (und markierten) Tracks
        self._status = Gtk.Label(xalign=0, margin_start=8, margin_end=8, margin_top=2, margin_bottom=2,
                                 css_classes=["dim-label", "caption", "numeric"])
        self._status_sep = Gtk.Separator(css_classes=["b2b-line"])
        table_box.append(self._status_sep)
        table_box.append(self._status)
        self._total_seconds = 0
        self.track_store.connect("items-changed", lambda *_a: self._update_status(True))
        self.selection.connect("selection-changed", lambda *_a: self._update_status())
        self._update_status(True)
        self._filters = top
        self.set_start_child(top)
        self.set_end_child(table_box)
        self.set_position(200)          # Höhe der Filtertabellen in Pixeln (siehe Einstellungen)
        self.set_resize_start_child(False)   # Filtertabellen behalten ihre Höhe beim Skalieren
        self.set_resize_end_child(True)      # die Track-Tabelle nimmt den Rest
        self.set_shrink_start_child(False)   # Mindesthöhen beider Tabellen gelten (siehe *_MIN_ROWS)
        self.set_shrink_end_child(False)

    # ---------- Filtertabellen ein-/ausklappen ----------
    @property
    def filters_visible(self):
        return self.filter_toggle.get_active()

    def set_filters_visible(self, visible):
        self.filter_toggle.set_active(bool(visible))
        self._on_filter_toggled(self.filter_toggle)

    def _on_filter_toggled(self, button):
        visible = button.get_active()
        self._filters.set_visible(visible)
        self._filter_arrow.set_from_icon_name("pan-up-symbolic" if visible else "pan-down-symbolic")
        self._update_filter_hint()
        self.emit("table-changed")                  # zum Sichern der Einstellung

    def _update_filter_hint(self):
        """Eingeklappt mit aktiver Auswahl: zeigt, dass die Tabelle gefiltert ist."""
        if not hasattr(self, "filter_toggle"):          # noch im Aufbau
            return
        active = [(col.title, col.selected_text) for col in self._visible_columns()
                  if col.selected_value is not None]
        if self.filter_toggle.get_active() or not active:
            self._filter_label.set_markup("Filter")
            self.filter_toggle.set_tooltip_text("Filtertabellen ein-/ausklappen; Rechtsklick in die Filtertabellen wählt die Spalten")
        else:
            self._filter_label.set_markup(f"<b>Filter ({len(active)})</b>")
            self.filter_toggle.set_tooltip_text(
                "Filter aktiv: " + ", ".join(f"{name} = {value}" for name, value in active)
                + "\nKlicken zum Ausklappen")

    # ---------- Inhalt ----------
    def show_item(self, item, keep_selection=False):
        """Zeigt die Tracks eines Sidebar-Items. keep_selection=True behält die Browser-Auswahl."""
        self.context = item
        self._base = self._tracks_for(item)
        for position, track in enumerate(self._base, 1):    # "#": Position in der Liste
            track.position = position
        if not keep_selection:
            for col in self.columns:
                col.reset()
        self._refresh(0)
        self._update_results()

    def depends_on(self, names):
        """Hängt von diesen Feldern der Tracks ab, was die Tabelle zeigt oder in welcher Reihenfolge? Die Zellen
        selbst folgen einer Änderung von allein."""
        if self._query or self.match_active:
            return True
        names = set(names)
        if "number" in names:
            names.add("copy_position")
        if "year" in names:
            names.add("date_released")
        sorter = self.view.get_sorter()
        used = {self._column_attrs.get(sorter.get_nth_sort_column(i)[0]) for i in range(sorter.get_n_sort_columns())}
        used.update(col.attr for col in self._visible_columns())
        return bool(names & used)

    # ---------- Sortieren ----------
    def _sort_key(self, attr):
        kind = self._sort_kinds.get(attr)
        if kind == "num":
            return lambda t: getattr(t, attr) or 0
        if kind == "natural":
            return lambda t: natural_key(getattr(t, attr))
        if kind == "bool":
            return lambda t: bool(getattr(t, attr))
        if kind == "key":
            return lambda t: keys.sort_key(getattr(t, attr))
        if kind == "color":
            return lambda t: COLOR_ORDER.get(getattr(t, attr), len(COLOR_ORDER))
        return lambda t: (getattr(t, attr) or "").casefold()

    def _sorted(self, tracks):
        """tracks (in Listenreihenfolge) nach den Sortierstufen der Spaltenköpfe."""
        sorter = self.view.get_sorter()
        levels = [sorter.get_nth_sort_column(i) for i in range(sorter.get_n_sort_columns())]
        if not levels or (len(levels) == 1 and levels[0][0] is self._pos_column
                          and levels[0][1] == Gtk.SortType.ASCENDING):
            return list(tracks)                                  # Listenreihenfolge
        result = list(tracks)
        for column, order in reversed(levels):                   # stabil: primäre Stufe zuletzt
            attr = self._column_attrs.get(column)
            if attr and self._sort_kinds.get(attr):
                result.sort(key=self._sort_key(attr), reverse=order == Gtk.SortType.DESCENDING)
        return result

    def _on_sort_changed(self, sorter, change):
        """Spaltenkopf geklickt: Tabelle neu ordnen, markierte Tracks bleiben markiert."""
        count = self.track_store.get_n_items()
        tracks = sorted((self.track_store.get_item(i) for i in range(count)),
                        key=lambda t: t.position)               # zurück zur Listenreihenfolge
        selected = {id(t) for t in self._selected_tracks()}
        ordered = self._sorted(tracks)
        self.track_store.splice(0, count, ordered)
        for pos, track in enumerate(ordered):
            if id(track) in selected:
                self.selection.select_item(pos, False)

    def _reset_sort(self):
        """Zurück zur Listenreihenfolge (aufsteigend nach "#")."""
        self.view.sort_by_column(self._pos_column, Gtk.SortType.ASCENDING)

    def clear(self):
        self.context = None
        self._base = []
        for col in self.columns:
            col.reset()
        self._refresh(0)

    def _source_tracks(self, key):
        """Tracks einer festen Source (Mediathek, Favoriten, Tags, Format oder Abgegeben)."""
        lib = self.library
        if key == LIBRARY:                       # ohne Tracks, die nur auf der Wunschliste stehen
            return [t for t in lib.values() if not t.is_wanted()]
        if key == GONE:                          # Tracks mit verkauften/verschenkten/verlorenen Exemplaren
            return [t for t in lib.values() if t.has_gone_copy()]
        if key == FAVORITES:                     # wie die Listen darin: ohne reine Wunschliste
            return [t for t in lib.values() if t.favorite and not t.is_wanted()]
        if key == TAGS:
            return [t for t in lib.values() if t.tags]
        return [t for t in lib.values() if t.has_owned_copy(key)]

    def _tracks_for(self, item):
        lib = self.library
        if item.kind == "source" and item.key not in (PLAYLISTS, SYNC):
            return self._source_tracks(item.key)
        # Playlist, Ordner, Datumsgruppe oder Source "Playlists": über Referenzen
        return [lib[i] for i in collect_ids(item) if i in lib]

    # ---------- Spalten ein-/ausblenden ----------
    def _setup_column_menu(self):
        """Popover mit einem Haken je Spalte. Es bleibt offen, bis man „Fertig“ drückt oder
        daneben klickt; Rechtsklick auf die Kopfzeile oder Strg+J öffnet es."""
        self._column_checks = {}                 # Attribut -> Gtk.CheckButton
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2,
                      margin_top=8, margin_bottom=8, margin_start=8, margin_end=8)
        box.append(Gtk.Label(label="Spalten", xalign=0, margin_bottom=4,
                             css_classes=["heading"]))
        for column, attr in self._column_attrs.items():
            if attr in ALWAYS_VISIBLE:
                continue
            check = Gtk.CheckButton(label=COLUMN_MENU_LABELS.get(attr) or column.get_title(),
                                    active=True)
            check.connect("toggled", lambda c, attr=attr: self.set_column_visible(
                attr, c.get_active()))
            self._column_checks[attr] = check
        self._column_list = check_list(list(self._column_checks.values()), columns=3)
        box.append(self._column_list)

        show_all = Gtk.Button(label="Alle einblenden")
        show_all.connect("clicked", lambda b: [self.set_column_visible(attr, True)
                                               for attr in self._column_checks])
        reset = Gtk.Button(label="Zurücksetzen", tooltip_text="Reihenfolge, Breiten und Auswahl der Spalten wie am Anfang")
        reset.connect("clicked", lambda b: self.reset_columns())
        box.append(Gtk.Separator(margin_top=6, margin_bottom=4))
        self._status_check = Gtk.CheckButton(label="Anzahl und Dauer unter der Tabelle", active=True)
        self._status_check.connect("toggled", lambda c: self.set_status_visible(c.get_active()))
        box.append(self._status_check)
        unsort = self._unsort_button = Gtk.Button(label="Sortierung zurücksetzen (nach #)", margin_top=8)
        unsort.connect("clicked", lambda _b: self._reset_sort())
        box.append(unsort)
        done = Gtk.Button(label="Fertig", css_classes=["suggested-action"])
        for attr in HIDDEN_BY_DEFAULT:
            self.set_column_visible(attr, False)
        buttons = Gtk.Box(spacing=8, margin_top=8, homogeneous=True)
        buttons.append(show_all)
        buttons.append(reset)
        buttons.append(done)
        box.append(buttons)

        popover = Gtk.Popover(child=box, has_arrow=False, halign=Gtk.Align.START)
        popover.set_parent(self.view)
        done.connect("clicked", lambda b: popover.popdown())
        self._popovers["columns"] = popover

        click = Gtk.GestureClick(button=3)
        click.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        click.connect("pressed", self._on_view_right_click)
        self.view.add_controller(click)

    def set_column_visible(self, attr, visible):
        """Blendet eine Spalte der Track-Tabelle ein oder aus (die Titel-Spalte bleibt immer)."""
        if attr in ALWAYS_VISIBLE:
            return
        for column, name in self._column_attrs.items():
            if name == attr:
                column.set_visible(visible)
        check = self._column_checks.get(attr)
        if check is not None and check.get_active() != visible:
            check.set_active(visible)
        if getattr(self, "_watching", False):
            self.emit("table-changed")

    def _on_view_right_click(self, gesture, n_press, x, y):
        """Rechtsklick auf die Kopfzeile der Tabelle öffnet das Spaltenmenü."""
        header = next((child for child in self._children(self.view)
                       if not isinstance(child, Gtk.ListView)), None)
        if header is None:
            return
        ok, bounds = header.compute_bounds(self.view)
        if not ok or not bounds.origin.y <= y <= bounds.origin.y + bounds.size.height:
            return
        gesture.set_state(Gtk.EventSequenceState.CLAIMED)
        self._popup_column_menu(x, y)

    @staticmethod
    def _children(widget):
        child = widget.get_first_child()
        while child is not None:
            yield child
            child = child.get_next_sibling()

    def _popup_column_menu(self, x, y):
        rect = Gdk.Rectangle()
        rect.x, rect.y, rect.width, rect.height = int(x), int(y), 1, 1
        popup_at(self._popovers["columns"], rect, self._column_list)

    # ---------- Suche ----------
    def _global_results(self):
        found = []
        for track in self._source_tracks(self._scope):
            text = search_text(track)
            if all(word in text for word in self._query):
                found.append(track)
        return found

    def _on_scope_changed(self, dropdown, _pspec):
        self._scope = self._scopes[dropdown.get_selected()][0]
        self._search_update()

    def _on_search_changed(self, entry):
        self._query = entry.get_text().casefold().split()
        self._search_update()

    def _search_update(self):
        """Suchbegriff oder Bereich haben sich geändert."""
        self._refresh(0)                  # filtert die Tabelle nur im Bereich "Aktuelle Ansicht"
        self._update_results()

    def _update_results(self):
        """Ergebnisliste über der Tabelle: nur bei einer Suche in einer Source (nicht Ansicht)."""
        if self._scope and self._query:
            hits = self._global_results()
            self.results.set_tracks(hits)
            self._hits.set_label(f"{len(hits)} Treffer in {dict(self._scopes)[self._scope]}")
            self._results_revealer.set_reveal_child(True)
        else:
            self.results.set_tracks([])
            self._hits.set_label("")
            self._results_revealer.set_reveal_child(False)

    def _on_stop_search(self, entry):
        """Escape: Suche leeren und zur Tabelle zurück."""
        entry.set_text("")
        self.view.grab_focus()

    def _searched(self):
        """Die Tracks des Kontexts, die zu allen Suchbegriffen passen."""
        if not self._query or self._scope:                 # Filtern nur im Bereich "Aktuelle Ansicht"
            return self._base
        found = []
        for track in self._base:
            text = search_text(track)
            if all(word in text for word in self._query):
                found.append(track)
        return found

    def _refresh(self, start):
        """Berechnet die Browser-Spalten ab Index `start` und die Track-Tabelle neu."""
        tracks = self._searched()
        if self.match_active:
            matches = matching.matcher(self._match_ref, self._match_opts)
            tracks = [t for t in tracks if matches(t)] if matches else []
            self._match_label.set_markup(matching.describe(self._match_ref, self._match_opts, len(tracks)))
        for i, col in enumerate(self._visible_columns()):
            attr = col.attr
            if i >= start:
                col.set_values({v for t in tracks for v in values_of(t, attr)})
            sel = col.selected_value
            if sel is not None:
                wanted = sel.casefold()
                tracks = [t for t in tracks if wanted in folded_values_of(t, attr)]
        self.track_store.splice(0, self.track_store.get_n_items(), self._sorted(tracks))
        self._update_filter_hint()

    # ---------- Statuszeile ----------
    def set_status_visible(self, visible, save=True):
        """Statuszeile (Anzahl und Dauer) unter der Tabelle ein-/ausblenden."""
        visible = bool(visible)
        self._status.set_visible(visible)
        self._status_sep.set_visible(visible)
        if self._status_check.get_active() != visible:
            self._status_check.set_active(visible)
        if visible:
            self._update_status(True)
        if save:
            self.emit("table-changed")

    def _update_status(self, total=False):
        if not self._status.get_visible():
            return
        if total:
            store = self.track_store
            self._total_seconds = sum(store.get_item(i).duration for i in range(store.get_n_items()))
        bits = self.selection.get_selection()
        n = bits.get_size()
        seconds = sum(self.selection.get_item(bits.get_nth(i)).duration for i in range(n)) if n > 1 else 0
        self._status.set_label(status_text(self.track_store.get_n_items(), self._total_seconds, n, seconds))

    def _on_browser_changed(self, col):
        visible = self._visible_columns()
        if col in visible:
            self._refresh(visible.index(col) + 1)

    # ---------- Passend (zum laufenden Deck) ----------
    def _setup_match(self, bar):
        self.match_button = Gtk.ToggleButton(label="≈ Passend", tooltip_text=(
            "Passend: nur Tracks, die zum laufenden Deck passen (Tonart und Tempo); "
            "Rechtsklick: Einstellungen"))
        tips.bind(self.match_button, "match")
        self.match_button.connect("toggled", self._on_match_toggled)
        bar.append(self.match_button)
        self._match_ref = None
        self._match_opts = matching.options(None)
        self._match_settle = 0          # Timer: wartet, bis der Pitch-Regler ruht
        self._match_label = Gtk.Label(xalign=0, hexpand=True, use_markup=True,
                                      ellipsize=Pango.EllipsizeMode.END)
        close = Gtk.Button(icon_name="window-close-symbolic", has_frame=False, tooltip_text="Passend aus")
        close.connect("clicked", lambda b: self.match_button.set_active(False))
        info = Gtk.Box(spacing=8, margin_start=8, margin_end=4, margin_bottom=2)
        info.append(self._match_label)
        info.append(close)
        self._match_revealer = Gtk.Revealer(child=info, reveal_child=False,
                                            transition_type=Gtk.RevealerTransitionType.SLIDE_DOWN)
        # Einstellungen per Rechtsklick
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, margin_top=8,
                      margin_bottom=8, margin_start=8, margin_end=8)
        box.append(Gtk.Label(label="<b>Tempo</b>", use_markup=True, xalign=0))
        self._match_radios = {}
        group = None
        for value in matching.TOLERANCES + (0,):
            radio = Gtk.CheckButton(label=f"±{value} %" if value else "Tempo egal", group=group)
            group = group or radio
            radio.connect("toggled", lambda r, v=value: r.get_active() and self._set_match_opt("tolerance", v))
            self._match_radios[("tolerance", value)] = radio
            box.append(radio)
        self._match_half = Gtk.CheckButton(label="Auch halbes/doppeltes Tempo")
        self._match_half.connect("toggled", lambda c: self._set_match_opt("halfdouble", c.get_active()))
        box.append(self._match_half)
        box.append(Gtk.Label(label="<b>Tonart</b>", use_markup=True, xalign=0, margin_top=6))
        group = None
        for value, label in matching.KEY_MODES:
            radio = Gtk.CheckButton(label=label, group=group)
            group = group or radio
            radio.connect("toggled", lambda r, v=value: r.get_active() and self._set_match_opt("key", v))
            self._match_radios[("key", value)] = radio
            box.append(radio)
        done = Gtk.Button(label="Fertig", css_classes=["suggested-action"], margin_top=8)
        box.append(done)
        popover = Gtk.Popover(child=box, has_arrow=True)
        popover.set_parent(self.match_button)
        done.connect("clicked", lambda b: popover.popdown())
        self._match_popover = popover
        self._show_match_opts()
        click = Gtk.GestureClick(button=3)
        click.connect("pressed", lambda g, *_a: (g.set_state(Gtk.EventSequenceState.CLAIMED),
                                                 popover.popup()))
        self.match_button.add_controller(click)

    def _show_match_opts(self):
        opts = self._match_opts
        self._quiet_match = True
        self._match_radios[("tolerance", opts["tolerance"])].set_active(True)
        self._match_radios[("key", opts["key"])].set_active(True)
        self._match_half.set_active(opts["halfdouble"])
        self._quiet_match = False

    def _set_match_opt(self, name, value):
        if getattr(self, "_quiet_match", False) or self._match_opts.get(name) == value:
            return
        self._match_opts[name] = value
        if self.match_active:
            self._refresh(0)
        self.emit("table-changed")

    @property
    def match_active(self):
        return hasattr(self, "match_button") and self.match_button.get_active()

    def _on_match_toggled(self, button):
        on = button.get_active()
        (button.add_css_class if on else button.remove_css_class)("suggested-action")
        self._match_revealer.set_reveal_child(on)
        self.emit("match-toggled", on)                  # main setzt den Bezug
        self._refresh(0)

    MATCH_SETTLE_MS = 400               # so lange muss das Tempo ruhen, bevor neu gefiltert wird

    def set_match_reference(self, ref):
        """Bezug für „Passend“ (matching.Reference oder None). Filtert nur bei Änderung neu:
        anderes Deck oder anderer Track sofort; ändern sich nur Tempo bzw. klingende Tonart
        (Pitch-Regler), erst wenn sie MATCH_SETTLE_MS lang ruhen."""
        if ref == self._match_ref:
            return
        old = self._match_ref
        self._match_ref = ref
        if not self.match_active:
            return
        if self._match_settle:
            GLib.source_remove(self._match_settle)
            self._match_settle = 0
        pitch_only = (old is not None and ref is not None and old.deck == ref.deck
                      and old.track is ref.track)
        if pitch_only:
            self._match_settle = GLib.timeout_add(self.MATCH_SETTLE_MS, self._match_settled)
        else:
            self._refresh(0)

    def _match_settled(self):
        self._match_settle = 0
        if self.match_active:
            self._refresh(0)
        return False

    # ---------- Auswahl der Filterspalten ----------
    def _visible_columns(self):
        return [col for col in self.columns if col.attr in self._shown_filters]

    def _place_filters(self):
        """Ordnet die eingeblendeten Filterspalten in Kaskaden-Reihenfolge an."""
        box = self._filter_box
        for col in self.columns:                        # nur die Spalten: das Menü hängt auch hier
            if col.get_parent() is box:
                box.remove(col)
        for col in self._visible_columns():
            box.append(col)

    @property
    def shown_filters(self):
        return list(self._shown_filters)

    def set_shown_filters(self, attrs, save=True):
        """Blendet genau diese Filterspalten ein (mindestens eine). Eine ausgeblendete Spalte
        filtert nicht mehr; ihre Auswahl wird vergessen."""
        known = [a for a, _t, _p in BROWSER_COLUMNS]
        attrs = [a for a in known if a in set(attrs or ())] or list(DEFAULT_FILTERS)
        if attrs == self._shown_filters:
            return
        for col in self.columns:
            if col.attr not in attrs:
                col.reset()
        self._shown_filters = attrs
        self._place_filters()
        for attr, check in self._filter_checks.items():
            if check.get_active() != (attr in attrs):
                check.set_active(attr in attrs)
        self._refresh(0)
        if save:
            self.emit("table-changed")

    def _toggle_filter(self, attr, on):
        attrs = [a for a in self._shown_filters if a != attr] + ([attr] if on else [])
        if not attrs:                                   # die letzte bleibt
            self._filter_checks[attr].set_active(True)
            return
        self.set_shown_filters(attrs)

    def _setup_filter_menu(self, area):
        """Rechtsklick in die Filtertabellen: Menü zum Ein-/Ausblenden der Filterspalten."""
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, margin_top=8,
                      margin_bottom=8, margin_start=8, margin_end=8)
        box.append(Gtk.Label(label="<b>Filterspalten</b>", use_markup=True, xalign=0, margin_bottom=4))
        self._filter_checks = {}
        for attr, title, _plural in BROWSER_COLUMNS:
            check = Gtk.CheckButton(label=title, active=attr in self._shown_filters)
            check.connect("toggled", lambda c, attr=attr: self._toggle_filter(attr, c.get_active()))
            self._filter_checks[attr] = check
        listed = check_list(list(self._filter_checks.values()))
        box.append(listed)
        standard = Gtk.Button(label="Standard")
        standard.connect("clicked", lambda b: self.set_shown_filters(DEFAULT_FILTERS))
        done = Gtk.Button(label="Fertig", css_classes=["suggested-action"])
        buttons = Gtk.Box(spacing=8, margin_top=8, homogeneous=True)
        buttons.append(standard)
        buttons.append(done)
        box.append(buttons)
        popover = Gtk.Popover(child=box, has_arrow=False, halign=Gtk.Align.START)
        popover.set_parent(area)
        done.connect("clicked", lambda b: popover.popdown())
        self._filter_popover, self._filter_list = popover, listed

        def pressed(gesture, _n, x, y):
            gesture.set_state(Gtk.EventSequenceState.CLAIMED)
            self._popup_filter_menu(x, y)
        click = Gtk.GestureClick(button=3)
        click.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        click.connect("pressed", pressed)
        area.add_controller(click)

    def _popup_filter_menu(self, x, y):
        rect = Gdk.Rectangle()
        rect.x, rect.y, rect.width, rect.height = int(x), int(y), 1, 1
        popup_at(self._filter_popover, rect, self._filter_list)

    # ---------- Zustand der Track-Tabelle (für die Einstellungen) ----------
    def table_state(self):
        """Spaltenbreiten und primäre Sortierung als dict (JSON-tauglich)."""
        widths = {}
        for column, attr in self._column_attrs.items():
            width = column.get_fixed_width()
            if width > 0:
                widths[attr] = width
        hidden = [attr for attr, check in self._column_checks.items() if not check.get_active()]
        columns = self.view.get_columns()
        order = [self._column_attrs.get(columns.get_item(i)) for i in range(columns.get_n_items())]
        expand = [attr for column, attr in self._column_attrs.items() if column.get_expand()]
        state = {"widths": widths, "expand": expand, "hidden": hidden, "order": [a for a in order if a],
                 "status": self._status.get_visible(), "filters": self.shown_filters,
                 "match": dict(self._match_opts)}
        sorter = self.view.get_sorter()
        sorts = []                          # alle Sortierstufen, die primäre zuerst
        if sorter is not None:
            for i in range(sorter.get_n_sort_columns()):
                column, order = sorter.get_nth_sort_column(i)
                attr = self._column_attrs.get(column)
                if attr:
                    sorts.append({"column": attr, "descending": order == Gtk.SortType.DESCENDING})
        if sorts:
            state["sorts"] = sorts
        return state

    def apply_table_state(self, state):
        """Stellt mit table_state() gesicherte Breiten und Sortierung wieder her."""
        if self._default_columns is None:
            now = self.table_state()
            self._default_columns = {key: now[key] for key in ("widths", "expand", "hidden", "order")}
        if not isinstance(state, dict):
            self._watch_table_changes()                    # erster Start: ab jetzt sichern
            return
        by_attr = {attr: column for column, attr in self._column_attrs.items()}
        order = state.get("order")
        if isinstance(order, list):
            wanted = [a for a in order if a in by_attr and a != "position"]
            wanted.insert(0, "position")                  # "#" steht immer vorn
            before = "position"
            for attr in by_attr:                          # neue hinter ihre Nachbarin der Grundeinstellung
                if attr not in wanted:
                    wanted.insert(wanted.index(before) + 1, attr)
                before = attr
            for index, attr in enumerate(wanted):
                column = by_attr[attr]
                self.view.remove_column(column)
                self.view.insert_column(index, column)
        hidden = state.get("hidden")
        if isinstance(hidden, list):
            known = order if isinstance(order, list) else []
            for attr in self._column_checks:
                new = attr in HIDDEN_BY_DEFAULT and attr not in known and attr not in hidden
                self.set_column_visible(attr, attr not in hidden and not new)
        if isinstance(state.get("status"), bool):
            self.set_status_visible(state["status"], save=False)
        if isinstance(state.get("filters"), list):
            self.set_shown_filters(state["filters"], save=False)
        if "match" in state:
            self._match_opts = matching.options(state["match"])
            self._show_match_opts()
        for attr, width in (state.get("widths") or {}).items():
            if attr in by_attr and isinstance(width, int) and width > 0:
                by_attr[attr].set_fixed_width(width)
        if isinstance(state.get("expand"), list):          # welche Spalten freien Platz füllen
            for attr, column in by_attr.items():
                if column.get_expand() or attr in state["expand"]:
                    column.set_expand(attr in state["expand"])
        sorts = state.get("sorts")
        if not isinstance(sorts, list):
            sorts = [state["sort"]] if isinstance(state.get("sort"), dict) else []
        # von der letzten Stufe zur primären: jede Wahl wird primär, die vorige rückt nach hinten
        for sort in reversed(sorts):
            if isinstance(sort, dict) and sort.get("column") in by_attr:
                order = (Gtk.SortType.DESCENDING if sort.get("descending")
                         else Gtk.SortType.ASCENDING)
                self.view.sort_by_column(by_attr[sort["column"]], order)
        self._watch_table_changes()

    def reset_columns(self):
        """Reihenfolge, Breiten und Auswahl der Spalten wie in der Grundeinstellung; die Sortierung bleibt."""
        self.apply_table_state({**self.table_state(), **self._default_columns})

    def _watch_table_changes(self):
        """Meldet Änderungen von Sortierung und Spaltenbreiten (erst nach dem Wiederherstellen,
        damit der Start nichts überschreibt)."""
        if getattr(self, "_watching", False):
            return
        self._watching = True
        sorter = self.view.get_sorter()
        if sorter is not None:
            sorter.connect("changed", lambda s, change: self.emit("table-changed"))
        for column in self._column_attrs:
            column.connect("notify::fixed-width", lambda c, p: self.emit("table-changed"))
            column.connect("notify::expand", lambda c, p: self.emit("table-changed"))
        self.view.get_columns().connect("items-changed", self._on_columns_changed)

    def _on_columns_changed(self, model, position, removed, added):
        self.emit("table-changed")
        GLib.idle_add(self._keep_position_first, priority=GLib.PRIORITY_HIGH_IDLE)

    def _keep_position_first(self):
        """Die Spalte "#" bleibt vorn, auch wenn jemand eine andere davor zieht."""
        columns = self.view.get_columns()
        if columns.get_n_items() and self._column_attrs.get(columns.get_item(0)) != "position":
            self.view.remove_column(self._pos_column)
            self.view.insert_column(0, self._pos_column)
        return GLib.SOURCE_REMOVE

    def shutdown(self):
        """Vor dem Schließen des Fensters aufrufen: hängt die Kontextmenüs ab."""
        for popover in self._popovers.values():
            popover.popdown()
            popover.unparent()
        self.results.shutdown()

    # ---------- Track-Tabelle ----------
    def _make_column(self, attr, title, width, fmt, kind):
        if attr == "cover":
            factory = Gtk.SignalListItemFactory()
            factory.connect("setup", self._on_cover_setup)
            factory.connect("bind", lambda f, li: li.get_child().show_track(li.get_item()))
            factory.connect("unbind", lambda f, li: li.get_child().show_sources([]))
            factory.connect("teardown", lambda f, li: self._cover_items.discard(li))
            col = Gtk.ColumnViewColumn(title=title, factory=factory, resizable=True)
            col.set_fixed_width(width)
            return col
        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", self._on_cell_setup, attr)
        factory.connect("bind", self._on_cell_bind, attr, fmt)
        factory.connect("unbind", self._on_cell_unbind)

        # GObject-Eigenschaftsnamen verwenden Bindestriche statt Unterstrichen
        expr = Gtk.PropertyExpression.new(Track, None, attr.replace("_", "-"))
        if kind == "num":
            sorter = Gtk.NumericSorter.new(expr)
        elif kind == "text":
            sorter = Gtk.StringSorter.new(expr)
        else:                           # "natural", "bool", "color", "key": eigener Vergleich
            key = {"natural": natural_key, "bool": bool, "key": keys.sort_key,
                   "color": lambda c: COLOR_ORDER.get(c, len(COLOR_ORDER))}[kind]
            sorter = Gtk.CustomSorter.new(
                lambda a, b, _data, attr=attr, key=key:
                    _compare(key(getattr(a, attr)), key(getattr(b, attr))), None)

        col = Gtk.ColumnViewColumn(title=title, factory=factory, sorter=sorter, resizable=True)
        col.set_fixed_width(width)
        col.set_expand(attr == FILL_COLUMN)
        return col

    def _on_cover_setup(self, factory, list_item):
        strip = CoverStrip()
        list_item.set_child(strip)
        if not hasattr(self, "_cover_items"):
            self._cover_items = set()                   # abgebaute Zellen fallen bei teardown heraus
        self._cover_items.add(list_item)
        self._attach_row_controllers(strip, list_item)

    def _on_cell_setup(self, factory, list_item, attr):
        # Gtk.Inscription statt Gtk.Label: für Tabellenzellen gemacht, vermisst den Text nicht
        # (GTK legt bei jedem Wechsel rund 200 Zeilen × alle Spalten neu an)
        # Katalognummern in der Mitte kürzen wie auf den Etiketten: Das Ende ist meist die Nummer
        overflow = (Gtk.InscriptionOverflow.ELLIPSIZE_MIDDLE if attr == "catalog_number"
                    else Gtk.InscriptionOverflow.ELLIPSIZE_END)
        label = Gtk.Inscription(xalign=0, hexpand=True, text_overflow=overflow)
        list_item.set_child(label)
        self._attach_row_controllers(label, list_item)

    @staticmethod
    def _attach_row_controllers(widget, list_item):
        """Markiert die Zelle mit ihrem list_item. Ziehen, Ablegen und Rechtsklick hängen nicht
        an jeder Zelle (GTK legt rund 200 Zeilen auf Vorrat an, bei jedem Wechsel neu), sondern
        einmal an der Tabelle; sie finden die Zeile über _row_at."""
        widget._b2b_list_item = list_item

    def _row_at(self, x, y):
        """(Zellen-Widget, list_item) unter dem Punkt (Koordinaten der Tabelle), sonst (None, None)."""
        widget = self.view.pick(x, y, Gtk.PickFlags.DEFAULT)
        while widget is not None and widget is not self.view:
            item = getattr(widget, "_b2b_list_item", None)
            if item is None:                                 # Rand der Zelle: deren Kind trägt es
                child = widget.get_first_child()
                item = getattr(child, "_b2b_list_item", None) if child is not None else None
                if item is not None:
                    widget = child
            if item is not None:
                return widget, item
            widget = widget.get_parent()
        return None, None

    def _setup_row_controllers(self):
        drag = Gtk.DragSource(actions=Gdk.DragAction.COPY)
        drag.set_button(Gdk.BUTTON_PRIMARY)         # die rechte Taste öffnet nur das Kontextmenü
        drag.connect("prepare", self._on_view_drag_prepare)
        drag.connect("drag-begin", self._on_drag_begin)
        drag.connect("drag-end", self._on_drag_end)
        self.view.add_controller(drag)

    def _on_cell_bind(self, factory, list_item, attr, fmt):
        track = list_item.get_item()
        label = list_item.get_child()
        self._fill_cell(label, track, attr, fmt)
        # Änderungen am Track (z. B. Bewertung über das Kontextmenü) sofort anzeigen
        handler = track.connect("notify::" + attr.replace("_", "-"),
                                lambda t, _pspec: self._fill_cell(label, t, attr, fmt))
        label._b2b_binding = (track, handler)

    @staticmethod
    def _on_cell_unbind(factory, list_item):
        label = list_item.get_child()
        binding = getattr(label, "_b2b_binding", None)
        if binding is not None:
            track, handler = binding
            track.disconnect(handler)
            label._b2b_binding = None

    @staticmethod
    def _fill_cell(label, track, attr, fmt):
        # Text zwischengespeichert je Track (leert sich bei Änderungen); „#“ ändert sich bei jedem
        # Anzeigen und die Tonart hängt von der eingestellten Schreibweise ab
        if attr == "position":
            text = fmt(track.position)
        else:
            key = ("cell", attr, keys.current_format() if attr == "musical_key" else None)
            text = track.cached(key, lambda t: fmt(getattr(t, attr)))
        if attr in MARKUP_COLUMNS:
            label.set_markup(text)
        else:
            label.set_text(text)
        if attr == "color":
            value = track.color
            label.set_tooltip_text(color_label(value) if value else None)
        elif attr == "prepared":
            label.set_tooltip_text(PREPARED_HINTS[track.prepared])

    def select_tracks(self, tracks):
        """Markiert die Tracks in der Tabelle (ohne Suchbegriff) und scrollt zum ersten.
        Gibt die Zahl der markierten zurück."""
        if self.search.get_text():
            self.search.set_text("")
            self._on_search_changed(self.search)
        ids = {id(t) for t in tracks}
        self.selection.unselect_all()
        found = [pos for pos in range(self.selection.get_n_items())
                 if id(self.selection.get_item(pos)) in ids]
        for pos in found:
            self.selection.select_item(pos, False)
        if found and hasattr(self.view, "scroll_to"):                  # GTK ab 4.12
            self.view.scroll_to(found[0], None, Gtk.ListScrollFlags.FOCUS, None)
        return len(found)

    def _selected_tracks(self):
        bits = self.selection.get_selection()
        return [self.selection.get_item(bits.get_nth(i)) for i in range(bits.get_size())]

    # ---------- Drag & Drop ----------
    def _on_view_drag_prepare(self, source, x, y):
        _widget, list_item = self._row_at(x, y)
        return None if list_item is None else self._on_drag_prepare(source, x, y, list_item)

    def _on_drag_prepare(self, source, x, y, list_item):
        track = list_item.get_item()
        if track is None:
            return None
        if self.selection.is_selected(list_item.get_position()):
            ids = [t.id for t in self._selected_tracks()]       # alle markierten
        else:
            ids = [track.id]                                    # nur diese Zeile
        self._drag_ids = set(ids)
        self._drag_text = track.title if len(ids) == 1 else f"{len(ids)} Tracks"
        text = TRACK_DND_PREFIX + ",".join(str(i) for i in ids)
        return Gdk.ContentProvider.new_for_value(GObject.Value(GObject.TYPE_STRING, text))

    def _on_drag_begin(self, source, drag):
        set_drag_card(drag, self._drag_text or "Track")

    def _on_drag_end(self, source, drag, delete_data):
        self._drag_ids = set()
        self._indicator.clear()

    def _drop_playlist(self):
        """Die angezeigte Playlist, wenn sie sich hier ändern lässt (Tracks ablegen, umsortieren,
        entfernen) – nicht die aus einem Abgleich, die der nächste Abgleich überschreiben würde;
        sonst None."""
        ctx = self.context
        if ctx is None or ctx.kind != "playlist" or is_import_item(ctx):
            return None
        return ctx

    def _on_cell_motion(self, widget, y, list_item):
        """Einfügelinie vor/hinter der Zeile, wenn hier umsortiert werden kann (y in der Zelle)."""
        ctx = self._drop_playlist()
        row_track = list_item.get_item()
        dragged = self._drag_ids or self.results.drag_ids      # eigene Tracks oder Suchtreffer
        if (ctx is None or ctx.kind != "playlist" or row_track is None or self._is_sorted()
                or not dragged or row_track.id in dragged):
            self._indicator.clear()
            return 0
        after = y > widget.get_height() / 2
        self._indicator.show(row_of(widget), "drop-after" if after else "drop-before")
        return Gdk.DragAction.COPY

    def _is_sorted(self):
        """True, wenn die Tabelle von der Listenreihenfolge abweicht.

        Aufsteigend nach "#" (oder ganz ohne Sortierung) entspricht der Listenreihenfolge.
        """
        sorter = self.view.get_sorter()
        if sorter is None or sorter.get_n_sort_columns() == 0:
            return False
        return not (sorter.get_n_sort_columns() == 1
                    and sorter.get_primary_sort_column() is self._pos_column
                    and sorter.get_primary_sort_order() == Gtk.SortType.ASCENDING)

    def _on_cell_drop(self, widget, value, y, list_item):
        """Tracks innerhalb einer Playlist umsortieren (nur ohne aktive Spaltensortierung)."""
        self._indicator.clear()
        ctx = self._drop_playlist()
        if (ctx is None or ctx.kind != "playlist" or not isinstance(value, str)
                or not value.startswith(TRACK_DND_PREFIX) or self._is_sorted()):
            return False
        row_track = list_item.get_item()
        if row_track is None:
            return False
        ids = [int(s) for s in value[len(TRACK_DND_PREFIX):].split(",") if s]
        if row_track.id in ids:
            return False
        after = y > widget.get_height() / 2                     # untere Zeilenhälfte: dahinter
        return self._move_in_playlist(ctx, ids, row_track.id, after)

    def _move_in_playlist(self, playlist, ids, target_id, after):
        """Verschiebt Tracks der Playlist vor/hinter target_id; Tracks, die noch nicht in der
        Playlist sind (z. B. aus den Suchtreffern), werden dabei eingefügt."""
        wanted = set(ids)
        moving = [i for i in playlist.track_ids if i in wanted]   # relative Reihenfolge bleibt
        moving += self._new_ids(playlist, ids)
        rest = [i for i in playlist.track_ids if i not in wanted]
        if not moving or target_id not in rest:
            return False
        pos = rest.index(target_id) + (1 if after else 0)
        playlist.track_ids = rest[:pos] + moving + rest[pos:]
        self.show_item(playlist, keep_selection=True)
        self.emit("playlist-edited", playlist)
        return True

    def _new_ids(self, playlist, ids):
        """Die IDs aus `ids`, die es gibt und die noch nicht in der Playlist stehen (ohne Doppelte)."""
        have = set(playlist.track_ids)
        new = []
        for i in ids:
            if i in self.library and i not in have and i not in new:
                new.append(i)
        return new

    def _setup_foreign_drop(self):
        """Suchtreffer lassen sich auch auf freie Fläche der Tabelle (oder bei Sortierung nach
        einer Spalte auf beliebige Stelle) ziehen: sie werden ans Ende der Playlist gehängt."""
        drop = text_drop_target(Gdk.DragAction.COPY)
        drop.connect("motion", self._on_view_motion)
        drop.connect("leave", lambda target: self._indicator.clear())
        drop.connect("drop", self._on_view_drop)
        self.view.add_controller(drop)

    def _cell_point(self, x, y):
        """(Zellen-Widget, y in der Zelle, list_item) unter dem Punkt oder None."""
        widget, item = self._row_at(x, y)
        if widget is None:
            return None
        ok, pt = self.view.compute_point(widget, Graphene.Point().init(x, y))
        return (widget, pt.y if ok else 0.0, item)

    def _on_view_motion(self, target, x, y):
        """Über einer Zeile: umsortieren (Einfügelinie); sonst Suchtreffer ans Ende hängen."""
        cell = self._cell_point(x, y)
        if cell is not None and self._on_cell_motion(*cell):
            return Gdk.DragAction.COPY
        ctx = self._drop_playlist()
        if ctx is not None and ctx.kind == "playlist" and self.results.drag_ids:
            return Gdk.DragAction.COPY
        return 0

    def _on_view_drop(self, target, value, x, y):
        cell = self._cell_point(x, y)
        if cell is not None:
            widget, cell_y, item = cell
            if self._on_cell_drop(widget, value, cell_y, item):
                return True
        ctx = self._drop_playlist()
        if (ctx is None or ctx.kind != "playlist" or not isinstance(value, str)
                or not value.startswith(TRACK_DND_PREFIX)):
            return False
        ids = [int(s) for s in value[len(TRACK_DND_PREFIX):].split(",") if s]
        new = self._new_ids(ctx, ids)
        if not new:
            return False
        ctx.track_ids = ctx.track_ids + new
        self.show_item(ctx, keep_selection=True)
        self.emit("playlist-edited", ctx)
        return True

    # ---------- Entfernen / Löschen ----------
    def _remove_from_playlist(self, tracks):
        ctx = self._drop_playlist()                     # nicht aus Abgleich-Playlists
        if ctx is None:
            return
        ids = {t.id for t in tracks}
        if not ids:
            return
        ctx.track_ids = [i for i in ctx.track_ids if i not in ids]
        self.show_item(ctx, keep_selection=True)
        self.emit("playlist-edited", ctx)

    def _request_delete(self, tracks):
        if tracks:
            self.emit("delete-requested", tracks)

    def _request_deck(self, tracks, index):
        if tracks:
            self.emit("deck-requested", tracks, index)

    def set_organize_enabled(self, enabled):
        """„Dateien im Basis-Pfad ordnen“ gibt es nur, wenn ein Basis-Pfad gesetzt ist."""
        self._organize_action.set_enabled(enabled)

    def _request_analysis(self, tracks):
        if tracks:
            self.emit("analysis-requested", tracks)

    def _request_tags(self, tracks):
        if tracks:
            self.emit("tags-requested", tracks)

    def _request_organize(self, tracks):
        if tracks:
            self.emit("organize-requested", tracks)

    def _reveal_file(self, tracks):
        """Zeigt die Audiodatei des ersten markierten Tracks im Dateimanager."""
        track = next((t for t in tracks if t.path), None)
        if track is None:
            return
        window = self.get_root()
        if not os.path.exists(track.path):
            dialog = Gtk.AlertDialog()
            dialog.set_message("Datei nicht gefunden")
            dialog.set_detail(track.path)
            dialog.show(window)
            return
        file = Gio.File.new_for_path(track.path)
        if hasattr(Gtk, "FileLauncher"):                    # GTK 4.10+: Ordner öffnen, Datei markieren
            Gtk.FileLauncher.new(file).open_containing_folder(window, None, None, None)
        else:
            Gtk.show_uri(window, file.get_parent().get_uri(), Gdk.CURRENT_TIME)

    def _request_artists(self, tracks):
        if tracks:
            self.emit("artists-requested", tracks)

    def _request_labels(self, tracks):
        if tracks:
            self.emit("labels-requested", tracks)

    def _request_edit(self, tracks):
        if tracks:
            self._siblings = self._neighbours(self.selection)
            self.emit("edit-requested", tracks)
            self._siblings = None

    def _results_edit(self, tracks):
        self._siblings = self._neighbours(self.results.selection)
        self.emit("edit-requested", tracks)
        self._siblings = None

    @staticmethod
    def _neighbours(selection):
        """(alle Tracks in angezeigter Reihenfolge, Stelle des ersten markierten)."""
        return [selection.get_item(i) for i in range(selection.get_n_items())], selection.get_selection().get_minimum()

    def siblings(self):
        """Während „edit-requested“: die Liste, aus der bearbeitet wird, siehe TrackEditor."""
        return self._siblings

    def edit_selected(self):
        """Markierte Tracks bearbeiten: aus den Suchergebnissen, wenn dort der Fokus ist, sonst aus der Tabelle."""
        found = self.results.selected_tracks() if self.results.get_state_flags() & Gtk.StateFlags.FOCUS_WITHIN else []
        if found:
            self._results_edit(found)
        else:
            self._request_edit(self._selected_tracks())

    def mark_track(self, track):
        """Diesen Track markieren und zeigen, wenn er in der Tabelle steht."""
        for pos in range(self.selection.get_n_items()):
            if self.selection.get_item(pos) is track:
                self.selection.select_item(pos, True)
                if hasattr(self.view, "scroll_to"):                    # GTK ab 4.12
                    self.view.scroll_to(pos, None, Gtk.ListScrollFlags.NONE, None)
                return

    def _on_key(self, controller, keyval, keycode, state):
        """Entf/Rücktaste: in Playlists aus der Playlist entfernen, sonst aus der Mediathek löschen."""
        if keyval == Gdk.KEY_F2:                         # F2: Eigenschaften bearbeiten
            tracks = self._selected_tracks()
            self._request_edit(tracks)
            return bool(tracks)
        if keyval not in (Gdk.KEY_Delete, Gdk.KEY_BackSpace):
            return False
        ctx = self.context
        tracks = self._selected_tracks()
        if ctx is None or not tracks or ctx.kind == "folder":
            return False
        if ctx.kind == "playlist":
            self._remove_from_playlist(tracks)
        else:
            self._request_delete(tracks)
        return True

    # ---------- Kontextmenü der Tabelle ----------
    def _setup_context_menu(self):
        table_click = Gtk.GestureClick(button=3)          # Rechtsklick irgendwo in der Tabelle
        table_click.connect("pressed", self._on_table_right_click)
        self.view.add_controller(table_click)
        self._setup_row_controllers()
        group = Gio.SimpleActionGroup()
        actions = (
            ("edit", lambda a, p: self._request_edit(self._selected_tracks())),
            ("favorite", lambda a, p: self._toggle_favorite(self._selected_tracks())),
            ("analyze", lambda a, p: self._request_deck(self._selected_tracks(), 0)),
            ("deck_b", lambda a, p: self._request_deck(self._selected_tracks(), 1)),
            ("bulk-analyze", lambda a, p: self._request_analysis(self._selected_tracks())),
            ("undo-analysis", lambda a, p: self.emit("analysis-undo-requested", self._selected_tracks())),
            ("grid-checked", lambda a, p: self.emit("grid-checked", self._selected_tracks())),
            ("read-tags", lambda a, p: self._request_tags(self._selected_tracks())),
            ("reveal", lambda a, p: self._reveal_file(self._selected_tracks())),
            ("organize", lambda a, p: self._request_organize(self._selected_tracks())),
            ("artists", lambda a, p: self._request_artists(self._selected_tracks())),
            ("labels", lambda a, p: self._request_labels(self._selected_tracks())),
            ("remove", lambda a, p: self._remove_from_playlist(self._selected_tracks())),
            ("delete", lambda a, p: self._request_delete(self._selected_tracks())),
        )
        for name, cb in actions:
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", cb)
            group.add_action(action)
        self.grid_checks = lambda: ()       # ids der Tracks unter „Raster prüfen“ (setzt main)
        self._grid_checked_action = group.lookup_action("grid-checked")
        self._organize_action = group.lookup_action("organize")
        self._undo_analysis_action = group.lookup_action("undo-analysis")    # wählbar je nach Auswahl
        # mit Parameter: tracks.rating(3), tracks.color('red')
        rating = Gio.SimpleAction.new("rating", GLib.VariantType.new("i"))
        rating.connect("activate", lambda a, p: self._set_rating(self._selected_tracks(),
                                                                  p.get_int32()))
        group.add_action(rating)
        color = Gio.SimpleAction.new("color", GLib.VariantType.new("s"))
        color.connect("activate", lambda a, p: self._set_color(self._selected_tracks(),
                                                                p.get_string()))
        group.add_action(color)
        tag = Gio.SimpleAction.new("tag", GLib.VariantType.new("s"))
        tag.connect("activate", lambda a, p: self._toggle_tag(self._selected_tracks(),
                                                               p.get_string()))
        group.add_action(tag)
        inventory = Gio.SimpleAction.new("inventory", None)
        inventory.connect("activate", lambda a, p: self._selected_tracks() and self.emit(
            "inventory-requested", self._selected_tracks()))
        group.add_action(inventory)
        add_copy = Gio.SimpleAction.new("add-copy", GLib.VariantType.new("s"))
        add_copy.connect("activate", lambda a, p: self._add_copies(self._selected_tracks(), p.get_string()))
        group.add_action(add_copy)
        add_tag = Gio.SimpleAction.new("add-tag", None)
        add_tag.connect("activate", lambda a, p: self._prompt_tag(self._selected_tracks()))
        group.add_action(add_tag)
        self.view.insert_action_group("tracks", group)
        self._track_actions = group

        # je Menü ein eigenes, dauerhaft angehängtes Popover (siehe dnd.make_popover); das
        # Untermenü "Tags" wird vor jedem Öffnen neu gefüllt (_fill_tag_menu)
        self._tag_menus = {True: Gio.Menu(), False: Gio.Menu()}
        self._popovers = {flag: make_popover(self.view, self._build_menu(
            flag, self._tag_menus[flag])) for flag in (True, False)}
        self._color_names = []          # (Schlüssel, Label im Menü) für refresh_color_names
        for popover in self._popovers.values():
            for key, _label, value in TRACK_COLORS:
                popover.add_child(self._color_entry(popover, key, value), _color_id(key))

    @staticmethod
    def _build_menu(in_playlist, tag_menu):
        def submenu(*entries):
            sub = Gio.Menu()
            for label, action in entries:
                sub.append(label, action)
            return sub

        menu = Gio.Menu()
        load = Gio.Menu()
        load.append_submenu("In Deck laden", submenu(("Deck A", "tracks.analyze"), ("Deck B", "tracks.deck_b")))
        menu.append_section(None, load)
        edit = Gio.Menu()
        edit.append("Eigenschaften …", "tracks.edit")
        checked = Gio.MenuItem.new("Raster als geprüft markieren", "tracks.grid-checked")
        checked.set_attribute_value("hidden-when", GLib.Variant.new_string("action-disabled"))
        edit.append_item(checked)                         # nur für Tracks unter „Raster prüfen“
        copies = Gio.Menu()
        for key, label in FORMATS:
            item = Gio.MenuItem.new(label, None)
            item.set_action_and_target_value("tracks.add-copy", GLib.Variant.new_string(key))
            copies.append_item(item)
        edit.append_submenu("Exemplar hinzufügen", copies)
        edit.append("Favorit ein/aus", "tracks.favorite")
        stars = Gio.Menu()
        for n in range(RATING_MAX, -1, -1):
            item = Gio.MenuItem.new(format_rating(n) if n else "Keine Bewertung", None)
            item.set_action_and_target_value("tracks.rating", GLib.Variant.new_int32(n))
            stars.append_item(item)
        edit.append_submenu("Bewertung", stars)
        colors = Gio.Menu()
        for key, _label, _value in TRACK_COLORS:      # eigene Einträge mit Farbpunkt, siehe _color_entry
            item = Gio.MenuItem.new(None, None)
            item.set_attribute_value("custom", GLib.Variant.new_string(_color_id(key)))
            colors.append_item(item)
        edit.append_submenu("Farbe", colors)
        edit.append_submenu("Tags", tag_menu)
        edit.append("Künstler aus Artist ableiten …", "tracks.artists")
        edit.append_submenu("Analyse", submenu(("Raster und Tonart ermitteln …", "tracks.bulk-analyze"),
                                               ("Analyse rückgängig machen", "tracks.undo-analysis")))
        edit.append_submenu("Datei", submenu(("Datei anzeigen", "tracks.reveal"),
                                             ("Datei-Tags neu einlesen …", "tracks.read-tags"),
                                             ("Im Basis-Pfad ordnen", "tracks.organize")))
        menu.append_section(None, edit)
        output = Gio.Menu()
        output.append("Im Inventar zeigen", "tracks.inventory")
        output.append("Etiketten drucken …", "tracks.labels")
        menu.append_section(None, output)
        remove = Gio.Menu()
        if in_playlist:
            remove.append("Aus Playlist entfernen", "tracks.remove")
        remove.append("Aus Mediathek löschen …", "tracks.delete")
        menu.append_section(None, remove)
        return menu

    def _toggle_favorite(self, tracks):
        """Alle markierten Tracks zu Favoriten machen; sind sie schon alle Favoriten, aufheben."""
        if not tracks:
            return
        flag = not all(t.favorite for t in tracks)
        for track in tracks:
            track.favorite = flag
        # Tabelle und Seitenleiste baut main danach neu auf (library_changed)
        self.emit("tracks-edited", tracks)

    def refresh_color_names(self):
        """Nach Änderung der eigenen Farbnamen: Menüeinträge und Tooltips der Tabelle erneuern."""
        for key, name in self._color_names:
            name.set_label(color_label(key))
        for i in range(self.track_store.get_n_items()):
            track = self.track_store.get_item(i)
            if track.color:
                track.notify("color")           # gebundene Zellen zeichnen sich neu (Tooltip)

    def refresh_covers(self):
        """Cover der sichtbaren Zeilen neu laden (z. B. wenn ein Bild erst nachträglich kam)."""
        covers.forget()
        refresh_decks()
        for list_item in getattr(self, "_cover_items", []):
            track = list_item.get_item()
            if track is not None:
                list_item.get_child().show_track(track)

    def refresh_keys(self):
        """Nach Änderung der Tonart-Darstellung: Zellen der Tonart-Spalte neu zeichnen."""
        if "musical_key" in self._shown_filters or self.match_active:
            self._refresh(0)                            # Filterspalte „Tonart“, Hinweis „Passend“
        for i in range(self.track_store.get_n_items()):
            track = self.track_store.get_item(i)
            if track.musical_key:
                track.notify("musical-key")

    def _color_entry(self, popover, key, value):
        """Menüeintrag „● Farbname“ mit farbigem Punkt (GTK-4-Menüs zeigen weder Symbole noch
        farbigen Text, darum ein eigenes Widget). Ein Klick setzt die Farbe und schließt das Menü."""
        dot = Gtk.Label(use_markup=True)
        dot.set_markup(f'<span foreground="{value}">●</span>' if value else "○")
        box = Gtk.Box(spacing=8)
        name = Gtk.Label(label=color_label(key), xalign=0, hexpand=True)
        self._color_names.append((key, name))
        box.append(dot)
        box.append(name)
        button = Gtk.Button(child=box, has_frame=False)
        button.add_css_class("color-menu-entry")

        def clicked(_button):
            popover.popdown()
            self._set_color(self._selected_tracks(), key)

        button.connect("clicked", clicked)
        return button

    def _set_rating(self, tracks, rating):
        """Setzt die Sternebewertung (0 bis RATING_MAX) aller markierten Tracks."""
        self._set_attr(tracks, "rating", min(max(rating, 0), RATING_MAX))

    def _set_color(self, tracks, color):
        """Setzt die Farbmarkierung ("" = keine) aller markierten Tracks."""
        self._set_attr(tracks, "color", color if color in COLOR_LABELS else "")

    def _set_attr(self, tracks, attr, value):
        """Bewertung oder Farbe setzen. Die Zellen zeigen den neuen Wert von selbst (notify); neu
        gefiltert wird nur, wenn eine eingeblendete Filterspalte davon abhängt."""
        changed = [t for t in tracks if getattr(t, attr) != value]
        if not changed:
            return
        for track in changed:
            setattr(track, attr, value)
        if self.context is not None and attr in self._shown_filters:
            self.show_item(self.context, keep_selection=True)
        self.emit("tracks-retouched", changed)

    def _on_table_right_click(self, gesture, n_press, x, y):
        """Rechtsklick in der Tabelle außerhalb einer Beschriftung (Rand einer Zelle, Fläche unter
        den Zeilen): Zeile über den Zellen-Widget finden, sonst das Menü für die Auswahl."""
        widget = self.view.pick(x, y, Gtk.PickFlags.DEFAULT)
        while widget is not None and widget is not self.view:
            child = widget.get_first_child()
            list_item = getattr(child, "_b2b_list_item", None) if child is not None else None
            if list_item is not None:
                self._on_cell_right_click(gesture, n_press, x, y, list_item, origin=self.view)
                return
            widget = widget.get_parent()
        if self.selection.get_selection().get_size():
            gesture.set_state(Gtk.EventSequenceState.CLAIMED)
            self._popup_menu(x, y)

    def _on_cell_right_click(self, gesture, n_press, x, y, list_item, origin=None):
        if list_item.get_item() is None:
            return
        gesture.set_state(Gtk.EventSequenceState.CLAIMED)    # die Liste soll den Klick nicht auch behandeln
        pos = list_item.get_position()
        if not self.selection.is_selected(pos):
            self.selection.select_item(pos, True)        # Rechtsklick markiert die Zeile

        ok, pt = (origin or gesture.get_widget()).compute_point(self.view, Graphene.Point().init(x, y))
        if not ok:
            return
        self._popup_menu(pt.x, pt.y)

    def _popup_menu(self, x, y):
        rect = Gdk.Rectangle()
        rect.x, rect.y, rect.width, rect.height = int(x), int(y), 1, 1
        in_playlist = self._drop_playlist() is not None    # „Aus Playlist entfernen“ anbieten?
        self._fill_tag_menu(self._tag_menus[in_playlist], self._selected_tracks())
        self._undo_analysis_action.set_enabled(any(map(analysisundo.can_undo, self._selected_tracks())))
        waiting = set(self.grid_checks())
        self._grid_checked_action.set_enabled(any(t.id in waiting for t in self._selected_tracks()))
        popup_at(self._popovers[in_playlist], rect)

    # ---------- Exemplare ----------
    def _add_copies(self, tracks, fmt):
        """Jedem markierten Track ein Exemplar im Format fmt geben (z. B. das Vinyl zu einem Download).
        Label, Kat.-Nr., Erscheinungsdatum, Kaufdatum und Händler kommen vom ersten Exemplar im
        Besitz des Tracks. Tracks, die schon eins in dem Format besitzen, bleiben, wie sie sind."""
        changed, skipped = [], 0
        for track in tracks:
            owned = [c for c in track.copies if c.status == "owned"]
            if any(c.format == fmt for c in owned):
                skipped += 1
                continue
            source = owned[0] if owned else None
            values = {name: getattr(source, name) for name in COPY_TAKEOVER} if source else {}
            track.copies.append(Copy(format=fmt, **values))
            track.update_summary()
            changed.append(track)
        if changed:
            # Tabelle und Seitenleiste baut main danach neu auf (library_changed)
            self.emit("tracks-edited", changed)
        elif skipped:
            dialog = Gtk.AlertDialog()
            dialog.set_message("Nichts hinzugefügt")
            label = FORMAT_LABELS.get(fmt, fmt)
            dialog.set_detail(f"Die markierten Tracks haben schon ein Exemplar „{label}“ im Besitz." if skipped > 1
                              else f"Der Track hat schon ein Exemplar „{label}“ im Besitz.")
            dialog.show(self.get_root())

    # ---------- Tags ----------
    def all_tags(self):
        """Alle Tags der Mediathek, alphabetisch (Schreibweise des ersten Vorkommens)."""
        found = {}
        for track in self.library.values():
            for tag in track.tag_list():
                found.setdefault(tag.casefold(), tag)
        return [found[k] for k in sorted(found)]

    def _fill_tag_menu(self, menu, tracks):
        """Untermenü "Tags": "Neuer Tag …" und je Tag der Mediathek ein Eintrag zum Setzen oder
        Entfernen; ✓ = alle markierten Tracks haben ihn, – = nur manche."""
        menu.remove_all()
        new = Gio.Menu()
        new.append("Neuer Tag …", "tracks.add-tag")
        menu.append_section(None, new)
        known = Gio.Menu()
        for tag in self.all_tags():
            have = sum(1 for t in tracks if tag.casefold() in {x.casefold() for x in t.tag_list()})
            mark = "✓ " if tracks and have == len(tracks) else ("– " if have else "    ")
            item = Gio.MenuItem.new(mark + tag, None)
            item.set_action_and_target_value("tracks.tag", GLib.Variant.new_string(tag))
            known.append_item(item)
        if known.get_n_items():
            menu.append_section(None, known)

    def _toggle_tag(self, tracks, tag):
        """Haben alle markierten Tracks den Tag, wird er entfernt, sonst allen hinzugefügt."""
        key = tag.casefold()
        if all(key in {x.casefold() for x in t.tag_list()} for t in tracks):
            self._set_tags(tracks, lambda tags: [x for x in tags if x.casefold() != key])
        else:
            self._set_tags(tracks, lambda tags: tags + [tag])

    def _set_tags(self, tracks, change):
        changed = []
        for track in tracks:
            value = normalize_genres(GENRE_SEPARATOR.join(change(track.tag_list())))
            if value != track.tags:
                track.tags = value
                changed.append(track)
        if not changed:
            return
        # Tabelle und Seitenleiste baut main danach neu auf (library_changed)
        self.emit("tracks-edited", changed)

    def _prompt_tag(self, tracks):
        """Kleines Fenster mit Eingabefeld; der Tag kommt zu allen markierten Tracks."""
        if not tracks:
            return
        dialog = Gtk.Window(title="Neuer Tag", modal=True, resizable=False,
                            transient_for=self.get_root())
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, margin_top=14,
                      margin_bottom=14, margin_start=14, margin_end=14)
        n = len(tracks)
        box.append(Gtk.Label(label=f"Tag für {n} Track{'s' if n != 1 else ''}:", xalign=0))
        entry = Gtk.Entry(placeholder_text="z. B. Warm-up", width_chars=28)
        box.append(entry)
        buttons = Gtk.Box(spacing=8, halign=Gtk.Align.END)
        cancel = Gtk.Button(label="Abbrechen")
        ok = Gtk.Button(label="Hinzufügen", css_classes=["suggested-action"])
        buttons.append(cancel)
        buttons.append(ok)
        box.append(buttons)
        dialog.set_child(box)

        def apply(*_a):
            text = entry.get_text().replace("/", "-").replace("*", "").strip()
            dialog.close()
            new = parse_genres(text)          # "A; B" fügt beide hinzu
            if new:
                self._set_tags(tracks, lambda tags: tags + new)

        ok.connect("clicked", apply)
        entry.connect("activate", apply)
        cancel.connect("clicked", lambda *_a: dialog.close())
        dialog.set_default_widget(ok)
        dialog.present()
        entry.grab_focus()
        self._tag_dialog = dialog           # für Tests

    def _on_activate(self, view, position):
        track = self.selection.get_item(position)
        if track is not None:
            self.emit("track-activated", track)