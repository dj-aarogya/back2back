import datetime
import os
import threading
from copy import deepcopy

import gi
gi.require_version("Gtk", "4.0")
from gi.repository import Gdk, Gtk, Gio, GLib, GObject, Pango

import autolists
import expert
import firstrun
import importfolder
import keys
import labelrender as lr
import mixxxdb
import mixxxdialog
import navidromeapi as na
import navidromedialog
import netdialog
import netsync
import player
import purchases
import recordings
import settingsdialog
import tidal
import tidaldialog
import storage
import syncdialog
from synccards import FETCH, SEND, Hint, card, direction_card, pair
import tagrules
import theme
import tips
import shortcuts
import sourcespage
import traktorsync
import waveform
from deck import LOOP_SIZES
from models import COLOR_NAME_MAX, FORMATS, MP3_OFFSET_MS, TRACK_COLORS
from trackeditor import _wrap_dialog
from sourcelist import HIDDEN_SETTING, SOURCE_LABELS

# Seitenleiste: (Gruppe oder "", [(Seite, Titel)])
SIDEBAR = (("Allgemein", (("display", "Anzeige"), ("library", "Mediathek"), ("audio", "Audio"),
                          ("paths", "Dateien und Ordner"), ("startup", "Beim Start"),
                          ("backups", "Sicherungen"))),
           ("Abgleich", (("sources", "Quellen"), ("mixxx", "Mixxx"), ("rekordbox", "Rekordbox"), ("traktor", "Traktor"),
                         ("itunes", "iTunes"), ("tidal", "Tidal"), ("navidrome", "Navidrome"), ("purchases", "Import-Ordner"),
                         ("network", "Netzwerk"))),
           ("Ausgabe", (("labels", "Etiketten"), ("usb", "USB-Export"))),
           ("Bedienung", (("deck", "Deck"), ("colors", "Farben"), ("shortcuts", "Tastenkürzel"))))
DEFAULT_BACKUP_KEEP = 10
DELETE_FILES = [("ask", "nachfragen"), ("trash", "in den Papierkorb legen"), ("keep", "behalten")]


def _loop_label(beats):
    return {0.125: "1/8", 0.25: "1/4", 0.5: "1/2"}.get(beats, f"{beats:g}")


# Was nach einem Doppelklick auf einen Track geschieht (Einstellung „deck_autoplay“)
AUTOPLAY = (("off", "nur laden"), ("alone", "abspielen, wenn kein anderes Deck läuft"), ("always", "immer abspielen"))


def _note(text):
    label = Gtk.Label(label=text, xalign=0, wrap=True)
    label.add_css_class("dim-label")
    return label


def _page(*children):
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, margin_top=14, margin_bottom=14,
                  margin_start=14, margin_end=14)
    for child in children:
        box.append(child)
    return Gtk.ScrolledWindow(child=box, vexpand=True, min_content_height=420,
                              hscrollbar_policy=Gtk.PolicyType.NEVER)


def _box(*children):
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
    for child in children:
        box.append(child)
    return box


def _row(text, widget):
    box = Gtk.Box(spacing=8)
    box.append(Gtk.Label(label=text))
    box.append(widget)
    return box


def _rgba(rgb):
    color = Gdk.RGBA()
    color.red, color.green, color.blue, color.alpha = (*rgb, 1.0)
    return color


def _mirror(widget, label=None):
    """Zweites Bedienelement für dieselbe Einstellung (auf „Beim Start“): Häkchen bzw. Auswahl
    bleiben in beiden Richtungen gleich, gelesen wird das Original."""
    flags = GObject.BindingFlags.BIDIRECTIONAL | GObject.BindingFlags.SYNC_CREATE
    if isinstance(widget, Gtk.CheckButton):
        copy = Gtk.CheckButton(label=label or widget.get_label())
        widget.bind_property("active", copy, "active", flags)
    else:
        copy = Gtk.DropDown(model=widget.get_model())
        widget.bind_property("selected", copy, "selected", flags)
    return copy


def _heading(text):
    label = Gtk.Label(label=text, xalign=0, margin_top=6)
    label.add_css_class("heading")
    return label


class _IdSet:
    """„widget in menge“ über id() (GTK-Widgets sind nicht zuverlässig hashbar)."""
    def __init__(self, ids):
        self._ids = ids

    def __contains__(self, widget):
        return id(widget) in self._ids


class PreferencesWindow(Gtk.Window):
    """Einstellungen mit Seitenleiste (siehe SIDEBAR): Allgemein, Abgleich, Bedienung.

    Selten gebrauchte Optionen stecken zugeklappt in „Experteneinstellungen“ (siehe expert.py).

    Beim Sichern wird on_apply(values) mit allen Werten (Schlüssel der Einstellungen) aufgerufen.
    Die Kürzel gelten schon beim Ändern und werden bei Abbrechen zurückgesetzt.
    """

    def __init__(self, parent, settings, on_apply, manager=None, tab="general", backup_folder="",
                 mixxx_tree=None, traktor_both=False, sources=(), backup_now=None, lost_lists=None, on_setup=None, on_import=None, notice="",
                 hint="", then=None):
        """hint: Hinweis oben auf der Seite tab; then(): nach „Sichern“, nicht nach „Übernehmen“."""
        super().__init__(title="Einstellungen", transient_for=parent, modal=True)
        self.set_default_size(880, 760)
        self._on_apply = on_apply
        self._settings = settings
        self._manager = manager
        self._backup_folder = backup_folder
        self._backup_now = backup_now    # Funktion: jetzt sichern, gibt den Pfad der Sicherung zurück
        self._lost_lists = lost_lists    # Funktion({Source: Unterteilungen}, Höchstlänge): Hinweis auf wegfallende angehakte Listen
        self._saved = False
        self._shortcuts_before = manager.snapshot() if manager else None
        self.connect("close-request", self._on_close_request)
        self._expert = expert.ExpertSwitch(settings.get(expert.KEY, False))
        self._mixxx_tree = mixxx_tree    # Funktion(more, marks, side): Playlist-Auswahl für Mixxx bzw. Traktor
        self._traktor_both = traktor_both                # geltende Richtung, auch wenn nie eine gewählt wurde
        self._sources = list(sources)    # [(Schlüssel, Titel)] der Sources, die man ausblenden kann
        self._on_import = on_import      # Funktion([settingsfile.Group], gewählte Gruppen): übernimmt und öffnet neu
        self._then = then
        self._notice = notice            # Meldung unter „Export und Import“
        self._on_setup = on_setup        # Einrichtungs-Assistent erneut starten (schließt dieses Fenster)
        self._part_checks = {}           # genutzte Programmteile (firstrun.PARTS) -> CheckButton

        pages = [*self._general_pages(settings), self._audio_page(settings), self._network_page(settings),
                 self._purchases_page(settings), self._sources_page(settings), *self._sync_pages(settings), self._tidal_page(settings),
                 self._navidrome_page(settings),
                 self._deck_page(settings), self._colors_page(settings),
                 self._startup_page(), self._backups_page(settings),     # nach den Abgleich-Seiten (Schalter)
                 self._paths_page(),
                 self._labels_page(settings), self._usb_page(settings)]
        page_keys = ["display", "library", "audio", "network", "purchases", "sources", "mixxx", "rekordbox", "traktor",
                     "itunes", "tidal", "navidrome", "deck", "colors", "startup", "backups", "paths",
                     "labels", "usb"]
        if manager is not None:
            panel = shortcuts.ShortcutPanel(manager, self._expert, self.part_used)
            for side in ("top", "bottom", "start", "end"):
                getattr(panel, f"set_margin_{side}")(14)
            for check in self._part_checks.values():
                check.connect("toggled", lambda _c, panel=panel: panel.refresh())
            pages.append(panel)
            page_keys.append("shortcuts")
        content = Gtk.Box()
        self._stack = Gtk.Stack(hexpand=True, transition_type=Gtk.StackTransitionType.NONE)
        for key, page in zip(page_keys, pages):
            self._stack.add_named(page, key)
            if hint and key == tab:
                self._hint = Hint()
                self._hint.show_text(hint)
                page.get_child().get_child().prepend(self._hint)            # ScrolledWindow > Viewport > Inhalt
        self._sidebar = Gtk.ListBox(selection_mode=Gtk.SelectionMode.BROWSE, css_classes=["navigation-sidebar"])
        self._sidebar.set_header_func(self._sidebar_header)
        self._rows = {}
        for group, entries in SIDEBAR:
            for key, title in entries:
                if key not in page_keys:
                    continue
                row = Gtk.ListBoxRow()
                row.set_child(Gtk.Label(label=title, xalign=0, margin_start=6, margin_end=12))
                row.key, row.group, row.title = key, group, title
                self._sidebar.append(row)
                self._rows[key] = row
        self._sidebar.connect("row-selected", lambda _l, row: row and self._stack.set_visible_child_name(row.key))
        # Suche: Seiten, deren Titel oder Texte (Beschriftungen, Tooltips, Auswahllisten) passen
        self._query = ""
        self._page_texts = None                      # erst bei der ersten Suche einsammeln
        self._sidebar.set_filter_func(self._sidebar_filter)
        self._expert.on_toggle(self._on_expert)
        self._search = Gtk.SearchEntry(placeholder_text="Suchen", margin_top=6, margin_bottom=6,
                                       margin_start=6, margin_end=6)
        self._search.connect("search-changed", self._on_search)
        self._search.connect("activate", lambda _e: self._first_match() and self.show_page(self._first_match()))
        find = Gtk.ShortcutController()
        find.add_shortcut(Gtk.Shortcut.new(Gtk.ShortcutTrigger.parse_string(shortcuts.primary("f")),
                                           Gtk.CallbackAction.new(lambda *_a: self._search.grab_focus() or True)))
        self.add_controller(find)
        side_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        side_box.append(self._search)
        side_box.append(Gtk.ScrolledWindow(child=self._sidebar, hscrollbar_policy=Gtk.PolicyType.NEVER,
                                           propagate_natural_width=True, vexpand=True))
        self._no_match = _note("Nichts gefunden")
        self._no_match.set_margin_start(12)
        self._no_match.set_visible(False)
        side_box.append(self._no_match)
        content.append(side_box)
        content.append(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL))
        content.append(self._stack)
        tab = {"general": "display"}.get(tab, tab)
        self.show_page(tab if tab in self._rows else "display")
        self._expert.ready()
        _wrap_dialog(self, content, self._on_ok, start=self._expert.widget(),      # auf jeder Seite erreichbar
                     on_apply=self._on_take)
        self._values_before = self._values()

    def _on_expert(self, _active):
        self._page_texts = None                      # andere Texte sind zu sehen
        if self._query:
            self._sidebar.invalidate_filter()

    def show_page(self, key):
        """Seite key zeigen (und in der Seitenleiste markieren)."""
        row = self._rows.get(key)
        if row is not None:
            self._sidebar.select_row(row)
            self._stack.set_visible_child_name(key)

    # ---------- Suche ----------
    @staticmethod
    def _texts(widget, out, expert_out=None, expert_widgets=(), in_expert=False):
        """Alle Texte unter widget: Beschriftungen, Tooltips, Einträge von Auswahllisten. Texte
        unter Experten-Elementen (expert_widgets) landen in expert_out."""
        in_expert = in_expert or widget in expert_widgets
        target = expert_out if in_expert and expert_out is not None else out
        for getter in ("get_label", "get_tooltip_text", "get_placeholder_text"):
            try:
                text = getattr(widget, getter)() if hasattr(widget, getter) else None
            except TypeError:
                text = None
            if isinstance(text, str) and text:
                target.append(text)
        if isinstance(widget, Gtk.DropDown) and isinstance(widget.get_model(), Gtk.StringList):
            model = widget.get_model()
            target.extend(model.get_string(i) for i in range(model.get_n_items()))
        child = widget.get_first_child()
        while child is not None:
            PreferencesWindow._texts(child, out, expert_out, expert_widgets, in_expert)
            child = child.get_next_sibling()
        return out

    def _match(self, row):
        """None (passt nicht), "page" oder "expert" (nur in ausgeblendeten Experteneinstellungen)."""
        if self._page_texts is None:
            experts = {id(w) for w in self._expert.hidden()}
            expert_widgets = _IdSet(experts)
            self._page_texts = {}
            for key in self._rows:
                normal, hidden = [], []
                self._texts(self._stack.get_child_by_name(key), normal, hidden, expert_widgets)
                self._page_texts[key] = (" ".join(normal).lower(), " ".join(hidden).lower())
        title = row.title.lower()
        normal, hidden = self._page_texts.get(row.key, ("", ""))
        words = self._query.split()
        if all(w in title or w in normal for w in words):
            return "page"
        if all(w in title or w in normal or w in hidden for w in words):
            return "page" if self._expert.active else "expert"
        return None

    def _sidebar_filter(self, row):
        if not self.part_used(row.key):
            return False
        if not self._query:
            row.get_child().set_label(row.title)
            return True
        match = self._match(row)
        row.get_child().set_label(row.title + (" (Experte)" if match == "expert" else ""))
        return match is not None

    def _first_match(self):
        return next((key for key, row in self._rows.items() if self._sidebar_filter(row)), None)

    def _on_search(self, entry):
        self._query = entry.get_text().strip().lower()
        self._sidebar.invalidate_filter()
        self._sidebar.invalidate_headers()
        first = self._first_match()
        self._no_match.set_visible(first is None)
        current = self._sidebar.get_selected_row()
        if first is not None and (current is None or not self._sidebar_filter(current)):
            self.show_page(first)

    @staticmethod
    def _sidebar_header(row, before):
        """Überschrift über dem ersten Eintrag einer Gruppe."""
        if row.group and (before is None or before.group != row.group):
            label = Gtk.Label(label=row.group, xalign=0, margin_start=6, margin_top=10, margin_bottom=2)
            label.add_css_class("heading")
            label.add_css_class("dim-label")
            row.set_header(label)
        else:
            row.set_header(None)

    # ---------- Seiten ----------
    def _general_pages(self, settings):
        """Seiten „Anzeige“ (Darstellung, Seitenleiste) und „Mediathek“ (Ordner, Import)."""
        x = self._expert
        # Mediathek-Ordner: „Dateien automatisch verwalten“ = beim Import kopieren und bei
        # Änderungen neu einsortieren; im Expertenmodus beides einzeln.
        self._folder = Gtk.Entry(hexpand=True, activates_default=True,
                                 text=settings.get("library_folder", "") or "",
                                 placeholder_text="z. B. /home/name/Musik (Pflichtfeld)")
        browse = Gtk.Button(label="…", tooltip_text="Ordner wählen")
        browse.connect("clicked", self._on_browse)
        self._folder_row = Gtk.Box(spacing=6, margin_start=24)
        self._folder_row.append(Gtk.Label(label="Basis-Pfad"))
        self._folder_row.append(self._folder)
        self._folder_row.append(browse)

        self._managed = Gtk.CheckButton(active=bool(settings.get("library_folder")))
        x.on_toggle(lambda on: self._managed.set_label(
            "Bei Import Dateien in Ordnerstruktur kopieren" if on else "Dateien automatisch verwalten"))
        self._reorganize = Gtk.CheckButton(
            label="Dateien bei Änderungen automatisch neu einsortieren", margin_start=24,
            tooltip_text="wenn sich Titel, Artist, Album, Album-Interpret, Compilation, Disc- oder "
                         "Track-Nr. ändern",
            active=bool(settings.get("reorganize", True)))
        managed = self._managed.get_active
        x.only(self._reorganize, lambda: managed() and not self._reorganize.get_active(),
               when=managed)
        x.watch(self._reorganize, "toggled")

        self._delete_files = Gtk.DropDown.new_from_strings([label for _k, label in DELETE_FILES])
        current = settings.get("delete_files", "ask")
        self._delete_files.set_selected(next((i for i, (k, _l) in enumerate(DELETE_FILES) if k == current), 0))
        delete_row = Gtk.Box(spacing=8, margin_start=24)
        delete_row.append(Gtk.Label(label="Beim Löschen von Tracks ihre Dateien im Basis-Pfad"))
        delete_row.append(self._delete_files)
        x.only(delete_row, lambda: managed() and self._delete_files.get_selected() != 0,
               when=managed)
        x.watch(self._delete_files, "notify::selected")

        self._managed_info = Gtk.Label(
            label="Die Originale bleiben unverändert; eine cover.png neben der Quelle wird mitkopiert.\n"
                  "„Dateien im Basis-Pfad ordnen“ sortiert Tracks manuell im Basis-Pfad ein und kopiert "
                  "Dateien von außerhalb hinein.",
            xalign=0, wrap=True, margin_start=24)
        self._managed_info.add_css_class("dim-label")
        self._managed.set_tooltip_text(
            "Basis-Pfad/Artist/Album/Track-Nr. - Titel.endung\n"
            "Compilations: Basis-Pfad/Compilations/Album/Track-Nr. - Titel.endung\n"
            "Als Artist gilt der Album-Interpret, sonst der Artist. „Track-Nr. - “ entfällt ohne "
            "Track-Nr.; mit Disc-Nr. heißt es „Disc-Track - “ (z. B. 2-05 - Titel).")

        def show_managed(*_a):
            on = self._managed.get_active()
            self._folder_row.set_visible(on)
            self._managed_info.set_visible(on)
            x.update()
            if hasattr(self, "_net_down"):
                self._update_net_audio()

        self._managed.connect("toggled", show_managed)
        show_managed()
        library_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        for widget in (self._managed, self._folder_row, self._reorganize, delete_row, self._managed_info):
            library_box.append(widget)

        # Import
        format_keys = [key for key, _label in FORMATS]
        self._formats = Gtk.DropDown.new_from_strings([label for _key, label in FORMATS])
        current = settings.get("default_format", "file")
        self._formats.set_selected(format_keys.index(current) if current in format_keys
                                   else format_keys.index("file"))
        self._format_keys = format_keys
        self._save_covers = Gtk.CheckButton(
            label="Eingebettete Cover beim Import übernehmen",
            tooltip_text="Im Basis-Pfad als cover.png neben die Datei (auch andere Programme zeigen sie), sonst in "
                         "die eigene Ablage. Deine übrigen Musikordner bleiben unverändert.",
            active=bool(settings.get("save_covers", True)))
        import_grid = Gtk.Grid(row_spacing=8, column_spacing=12)
        import_grid.attach(Gtk.Label(label="Standardformat", xalign=1), 0, 0, 1, 1)
        format_row = Gtk.Box(spacing=12)
        format_row.append(self._formats)
        format_row.append(_note("gilt, wenn keine Source geöffnet ist"))
        import_grid.attach(format_row, 1, 0, 2, 1)
        import_grid.attach(self._save_covers, 1, 1, 2, 1)
        self._comment_catalog = Gtk.CheckButton(
            label="Erste Zeile des Kommentars als Katalognummer übernehmen",
            tooltip_text="Beim Import und beim Abgleich mit iTunes, Rekordbox, Traktor und den Datei-Tags. Der ganze "
                         "Kommentar landet immer im Feld „Kommentar“. Eine eigene Katalognummer in Traktor geht vor.",
            active=bool(settings.get(tagrules.CATALOG_SETTING, False)))
        self._grouping_label = Gtk.CheckButton(
            label="Gruppierung als Label übernehmen",
            tooltip_text="Beim Import und beim Abgleich mit iTunes, Rekordbox und den Datei-Tags. Das Feld „Label“ in "
                         "Rekordbox geht vor.",
            active=bool(settings.get(tagrules.LABEL_SETTING, False)))
        for row, check in enumerate((self._comment_catalog, self._grouping_label), 2):
            import_grid.attach(check, 1, row, 2, 1)
            x.only(check, check.get_active)
            x.watch(check, "toggled")

        # Künstler-Ausnahmen (Import)
        self._exceptions = Gtk.TextView(wrap_mode=Gtk.WrapMode.NONE, monospace=True,
                                        top_margin=6, bottom_margin=6, left_margin=6, right_margin=6)
        self._exceptions.get_buffer().set_text("\n".join(
            str(x) for x in settings.get("artist_exceptions", []) if str(x).strip()))
        frame = Gtk.Frame(child=Gtk.ScrolledWindow(child=self._exceptions, min_content_height=120))
        artists_expert = x.only(
            _box(_heading("Artists"),
                 _note("Namen mit „&“, „/“ oder „and“, die in der Artist-Liste nicht geteilt werden, "
                       "einer pro Zeile (zusätzlich zu den vorgegebenen, z. B. Simon & Garfunkel)."),
                 frame),
            lambda: bool(self._exceptions_text().strip()))
        x.watch(self._exceptions.get_buffer(), "changed")

        # Darstellung
        self._theme = Gtk.DropDown.new_from_strings([label for _key, label in theme.THEMES])
        current = settings.get("theme", theme.DEFAULT)
        self._theme.set_selected(theme.THEME_KEYS.index(current) if current in theme.THEME_KEYS else 0)
        if theme.env_forced():
            self._theme.set_tooltip_text("Die Umgebungsvariable GTK_THEME legt das Erscheinungsbild fest; "
                                         "solange sie gesetzt ist, wirkt diese Auswahl nicht.")
        self._key_format = Gtk.DropDown.new_from_strings([label for _key, label in keys.FORMATS])
        current = settings.get("key_format", keys.DEFAULT_FORMAT)
        self._key_format.set_selected(keys.FORMAT_KEYS.index(current)
                                      if current in keys.FORMAT_KEYS else 0)
        look_grid = Gtk.Grid(row_spacing=8, column_spacing=12)
        look_grid.attach(Gtk.Label(label="Erscheinungsbild", xalign=1), 0, 0, 1, 1)
        look_grid.attach(self._theme, 1, 0, 1, 1)
        look_grid.attach(Gtk.Label(label="Tonart anzeigen als", xalign=1), 0, 2, 1, 1)
        look_grid.attach(self._key_format, 1, 2, 1, 1)
        self._text_scale = Gtk.DropDown.new_from_strings([f"{p} %" for p in theme.TEXT_SCALES])
        current = settings.get("text_scale", 100)
        self._text_scale.set_selected(theme.TEXT_SCALES.index(current)
                                      if current in theme.TEXT_SCALES else theme.TEXT_SCALES.index(100))
        self._text_scale.set_tooltip_text("Größere Schrift für hochauflösende Bildschirme (z. B. 5K). "
                                          "Tabellen, Knöpfe und Menüs wachsen mit.")
        look_grid.attach(Gtk.Label(label="Schriftgröße", xalign=1), 0, 1, 1, 1)
        look_grid.attach(self._text_scale, 1, 1, 1, 1)
        look_grid.attach(Gtk.Label(label="Wellenform", xalign=1, valign=Gtk.Align.START, margin_top=8), 0, 3, 1, 1)
        look_grid.attach(self._waveform_rows(settings), 1, 3, 1, 1)
        self._tooltips = Gtk.DropDown.new_from_strings([label for _key, label in tips.MODES])
        current = settings.get(tips.SETTING, "full")
        self._tooltips.set_selected(tips.MODE_KEYS.index(current) if current in tips.MODE_KEYS else 0)
        self._tooltips.set_tooltip_text("Ausführlich: der ganze Hinweistext. Kurz: nur was das Element tut "
                                        "und sein Tastenkürzel. Aus: keine Hinweise beim Zeigen mit der Maus.")
        look_grid.attach(Gtk.Label(label="Tooltips", xalign=1), 0, 4, 1, 1)
        look_grid.attach(self._tooltips, 1, 4, 1, 1)

        # Seitenleiste: Sources ein- und ausblenden (die Mediathek bleibt immer)
        hidden = settings.get(HIDDEN_SETTING) or []
        self._source_checks = {}
        source_box = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, max_children_per_line=5,
                                 min_children_per_line=2, column_spacing=12, homogeneous=True)
        for key, title in self._sources:
            check = Gtk.CheckButton(label=title, active=key not in hidden)
            self._source_checks[key] = check
            source_box.append(check)
        sidebar = [_heading("Seitenleiste"), source_box] if self._sources else []
        sidebar += [_note("Listen unterteilen nach:"), self._groups_grid(settings), self._split_row(settings), self._groups_note]

        display = _page(_heading("Darstellung"), look_grid, *sidebar, *self._parts_rows(settings))
        library = _page(_heading("Mediathek-Ordner"), library_box,
                        _heading("Import"), import_grid, artists_expert)
        return display, library

    def _groups_grid(self, settings):
        """Je Source ankreuzen, wonach ihre automatischen Listen unterteilt sind (autolists.groups_of)."""
        grid = Gtk.Grid(row_spacing=2, column_spacing=14)
        tips = {autolists.DATE: "Kauf- oder Hinzufügedatum: bei Vinyl, CD und Tape das Kaufdatum; bei File, Mediathek und "
                                "Favoriten ersatzweise das Datum, an dem der Track hinzugefügt wurde.",
                autolists.RELEASED: "Wann die Musik erschienen ist, nach Jahrzehnten."}
        columns = [(key, title, tips.get(key, "")) for key, title, _empty in autolists.GROUPINGS]
        columns.append((autolists.SPLIT, "Lange aufteilen",
                        "Lange Listen werden Ordner: Genres mit den weiteren Genres ihrer Tracks, alles andere mit Jahren "
                        "und Monaten. Der Ordner zeigt weiterhin alle Tracks."))
        for col, (_key, title, tip) in enumerate(columns, 1):
            grid.attach(Gtk.Label(label=title, tooltip_text=tip or None, css_classes=["dim-label"]), col, 0, 1, 1)
        self._group_checks = {}
        for row, source in enumerate(autolists.GROUPED_SOURCES, 1):
            grid.attach(Gtk.Label(label=SOURCE_LABELS[source], xalign=0), 0, row, 1, 1)
            chosen = autolists.groups_of(settings, source)
            checks = self._group_checks[source] = {}
            for col, (key, title, tip) in enumerate(columns, 1):
                check = checks[key] = Gtk.CheckButton(active=key in chosen, halign=Gtk.Align.CENTER, tooltip_text=tip or None)
                check.update_property([Gtk.AccessibleProperty.LABEL], [f"{SOURCE_LABELS[source]}: {title}"])
                check.connect("toggled", self._on_group_toggled)
                grid.attach(check, col, row, 1, 1)
        self._groups_note = _note("")
        self._groups_note.set_visible(False)
        return grid

    def _split_row(self, settings):
        """Expertenmodus: ab welcher Länge „Lange aufteilen“ greift."""
        self._split_length = Gtk.SpinButton.new_with_range(*autolists.LIMIT_RANGE, 1)
        self._split_length.set_value(autolists.limit_of(settings))
        self._split_length.connect("value-changed", self._on_group_toggled)
        row = Gtk.Box(spacing=8, tooltip_text="Listen mit mehr Tracks werden aufgeteilt, wo „Lange aufteilen“ angehakt ist.")
        row.append(Gtk.Label(label="Aufteilen ab mehr als"))
        row.append(self._split_length)
        row.append(Gtk.Label(label="Tracks"))
        self._expert.only(row, lambda: self._split_length.get_value_as_int() != autolists.THRESHOLD)
        self._expert.watch(self._split_length, "value-changed")
        return row

    def _groups(self):
        """{Source: Unterteilungen}, wie angekreuzt."""
        return {source: [key for key in autolists.GROUP_KEYS if checks[key].get_active()]
                for source, checks in self._group_checks.items()}

    def _group_values(self):
        """Nur, was gespeichert ist oder abweicht: Sonst stünde die Vorgabe mit jedem „Sichern“ fest."""
        saved = self._settings.get(autolists.GROUPS_SETTING)
        saved = saved if isinstance(saved, dict) else {}
        return {**saved, **{source: groups for source, groups in self._groups().items()
                            if tuple(groups) != autolists.groups_of(self._settings, source)}}

    def _on_group_toggled(self, _check):
        text = self._lost_lists(self._groups(), self._split_length.get_value_as_int()) if self._lost_lists is not None else ""
        self._groups_note.set_label(text)
        self._groups_note.set_visible(bool(text))

    def _parts_rows(self, settings):
        """Genutzte Programmteile (Experteneinstellung) und der Knopf für den Einrichtungs-Assistenten."""
        flow = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, max_children_per_line=3,
                           min_children_per_line=2, column_spacing=12, homogeneous=True)
        for key in firstrun.PARTS:
            check = Gtk.CheckButton(label=firstrun.PART_TITLES[key], active=firstrun.used(settings, key))
            check.connect("toggled", lambda _c: self._sidebar.invalidate_filter())
            self._part_checks[key] = check
            flow.append(check)
        parts = _box(_note("Nicht angehakte Teile fehlen in den Menüs und hier in den Einstellungen."), flow)
        self._expert.only(parts, lambda: not all(c.get_active() for c in self._part_checks.values()))
        for check in self._part_checks.values():
            self._expert.watch(check, "toggled")
        rows = [_heading("Programmteile"), parts]
        if self._on_setup is not None:
            again = Gtk.Button(label="Einrichtungs-Assistent …", halign=Gtk.Align.START,
                               tooltip_text="Medium und genutzte Programme neu wählen (schließt die "
                                            "Einstellungen ohne zu sichern)")
            again.connect("clicked", lambda _b: (self.close(), self._on_setup()))
            rows.append(again)
        return rows

    def part_used(self, key):
        """Programmteil key (oder Seite gleichen Namens) wird genutzt – nach den Haken oben."""
        check = self._part_checks.get(key)
        return check is None or check.get_active()

    def _waveform_rows(self, settings):
        """Farbschema der Wellenform, bei „Eigene Farben“ drei Farbknöpfe, darunter eine Vorschau."""
        scheme = settings.get(waveform.SCHEME_SETTING) or "bands"
        self._wave_scheme = Gtk.DropDown.new_from_strings([label for _k, label in waveform.SCHEMES])
        self._wave_scheme.set_selected(waveform.SCHEME_KEYS.index(scheme) if scheme in waveform.SCHEME_KEYS else 0)
        custom = settings.get(waveform.CUSTOM_SETTING)
        start = waveform.colors_from({waveform.SCHEME_SETTING: "custom", waveform.CUSTOM_SETTING: custom})
        self._wave_buttons = []
        custom_row = Gtk.Box(spacing=6)
        for text, rgb in zip(("Tiefen", "Mitten", "Höhen"), start):
            button = Gtk.ColorDialogButton(dialog=Gtk.ColorDialog(title=f"Farbe der {text}", with_alpha=False),
                                           tooltip_text=text)
            button.set_rgba(_rgba(rgb))
            button.connect("notify::rgba", lambda *_a: self._wave_preview.queue_draw())
            custom_row.append(button)
            self._wave_buttons.append(button)
        reset = Gtk.Button(label="Wie Standard", tooltip_text="Die Farben der drei Bänder als Ausgangspunkt")
        reset.connect("clicked", lambda _b: [btn.set_rgba(_rgba(c))
                                             for btn, c in zip(self._wave_buttons, waveform.BAND_COLORS)])
        custom_row.append(reset)
        self._wave_preview = Gtk.DrawingArea(content_width=260, content_height=36)
        self._wave_preview.set_draw_func(
            lambda _a, cr, w, h: waveform.draw_preview(cr, w, h, waveform.colors_from(self._waveform_values())))

        def changed(*_a):
            custom_row.set_visible(waveform.SCHEME_KEYS[self._wave_scheme.get_selected()] == "custom")
            self._wave_preview.queue_draw()
        self._wave_scheme.connect("notify::selected", changed)
        changed()
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        for widget in (self._wave_scheme, custom_row, self._wave_preview):
            box.append(widget)
        return box

    def _waveform_values(self):
        colors = [b.get_rgba() for b in self._wave_buttons]
        return {waveform.SCHEME_SETTING: waveform.SCHEME_KEYS[self._wave_scheme.get_selected()],
                waveform.CUSTOM_SETTING: [waveform.to_hex((c.red, c.green, c.blue)) for c in colors]}

    def _sync_pages(self, settings):
        """Seiten Mixxx, Rekordbox, Traktor und iTunes."""
        rows = syncdialog.take_rows("itunes", bool(settings.get("sync_itunes_added", True)),
                                    bool(settings.get("sync_itunes_playlists", True)))
        self._it_added, self._it_playlists = rows["added"], rows["playlists"]

        self._rb = self._dj_checks(settings, "rekordbox")
        self._mp3_ms = Gtk.SpinButton.new_with_range(0, 200, 1)
        self._mp3_ms.set_value(float(settings.get("mp3_offset_ms", MP3_OFFSET_MS)))
        self._mp3_ms.set_valign(Gtk.Align.CENTER)               # nicht so hoch wie der Text daneben
        ms_row = Gtk.Box(spacing=8)
        ms_row.append(Gtk.Label(label="MP3-Zeitkorrektur"))
        ms_row.append(self._mp3_ms)
        ms_row.append(_note(f"ms – so viel später rechnen Rekordbox und die Pioneer-Player bei MP3-Dateien vom "
                            f"Encoder LAME (Standard {MP3_OFFSET_MS}); für andere passt Back2Back den Wert an, 0 "
                            f"schaltet beides ab. Gilt beim Abgleich mit Rekordbox und beim Export auf den USB-Stick."))
        self._expert.only(ms_row, lambda: self._mp3_ms.get_value() != MP3_OFFSET_MS)
        self._expert.watch(self._mp3_ms, "value-changed")

        self._tk = self._dj_checks(settings, "traktor")
        self._tk_side = mixxxdialog.traktor_side()
        tree = self._mixxx_tree
        self._tk_switch = Gtk.Switch(active=self._traktor_both, tooltip_text="Ausschalten, um nur von Traktor zu holen")
        self._tk_opts = self._two_way_options(settings, self._tk_side, None if tree is None else
                                              lambda more, marks: tree(more, marks, self._tk_side), self._tk_switch)
        self._tk_before = self._tk_choice()

        # Gemerkte XML-Dateien und Prüfung beim Start
        self._rb_xml, self._rb_auto, xml_row = self._xml_rows(settings, "rekordbox")
        self._tk_xml, self._tk_auto, tk_xml_row = self._xml_rows(settings, "traktor")
        tk_note = _note("Die collection.nml ist zu finden unter Windows in Dokumente\\Native Instruments\\"
                        "Traktor <Version>, auf dem Mac in ~/Documents/Native Instruments/Traktor <Version>.")
        self._it_xml, self._it_auto, it_xml_row = self._xml_rows(settings, "itunes")
        it_note = _note("iTunes schreibt die Datei bei jeder Wiedergabe neu; „mit Fenster“ käme dann fast "
                        "bei jedem Start.")
        rb_note = _note("In Rekordbox: Datei › Exportieren › Sammlung im XML-Format, immer an dieselbe Stelle.")

        return (
            _page(*self._mixxx_rows(settings)),
            _page(_heading("Abgleich"), xml_row,
                  _row("Beim Programmstart, wenn sie neuer ist als beim letzten Abgleich:", self._rb_auto), rb_note,
                  _heading("Was geholt wird"), card(FETCH, "Von Rekordbox holen", *self._rb.values()), self._sources_link(),
                  ms_row),
            _page(_heading("Abgleich"), tk_xml_row,
                  _row("Beim Programmstart:", self._tk_auto), tk_note,
                  self._traktor_direction()),
            _page(_heading("Abgleich"), it_xml_row,
                  _row("Beim Programmstart, wenn sie neuer ist als beim letzten Abgleich:", self._it_auto), it_note,
                  _heading("Was geholt wird"), card(FETCH, "Von iTunes holen", self._it_playlists, self._it_added),
                  self._sources_link()))

    def _traktor_direction(self):
        """Richtung des Traktor-Abgleichs, darunter nur die Optionen, die dafür gelten."""
        self._tk_send = direction_card("Traktor", lambda _window, both: both and switched(True))     # gerade nur holen
        self._tk_both = self._traktor_both
        both_box = _box(_heading("Was abgeglichen wird"), _note("Dieselbe Auswahl wie im Abgleich-Fenster. Traktor muss "
                                                                "beim Abgleich geschlossen sein."), self._tk_opts)
        take_box = _box(_heading("Was geholt wird"), pair(card(FETCH, "Von Traktor holen", *self._tk.values()),
                                                         self._tk_send), self._sources_link())
        auto_note = _note("")

        def switched(both):
            """Der Schalter im Kopf von „Zu Traktor schicken“ wechselt die Ansicht; jede hat ihren eigenen."""
            if both != self._tk_both:
                self._tk_both = both
                self._tk_send.direction.set_active(False)
                self._tk_switch.set_active(both)
                show()
        self._tk_switch.connect("notify::active", lambda s, _p: s.get_active() or switched(False))

        def show(*_args):
            both = self._tk_both
            mode = syncdialog.AUTO_MODES[self._tk_auto.get_selected()][0]
            both_box.set_visible(both)
            auto_note.set_visible(mode != "off")
            auto_note.set_label(
                "Beim Programmstart nur, wenn die Datei neuer ist als beim letzten Abgleich. Traktor schreibt sie bei jedem "
                "Beenden neu; das Fenster käme fast bei jedem Start." if not both else
                "Beim Programmstart kommt das Fenster nur, wenn es etwas abzugleichen gibt." if mode == "ask" else
                "Beim Programmstart schreibt Back2Back dann ohne Rückfrage in die collection.nml, nach einer Sicherung.")
            take_box.set_visible(not both)
        self._tk_auto.connect("notify::selected", show)
        show()
        return _box(auto_note, both_box, take_box)

    def _tk_choice(self):
        """Die Auswahl für beide Richtungen, wie sie gesichert würde."""
        chosen = {}
        self._tk_opts.store(chosen)
        return chosen

    def _traktor_values(self):
        """Nur Geändertes: Sonst gälte Traktor mit dem ersten „Sichern“ als schon abgeglichen (fieldsources)."""
        both, chosen = self._tk_both, self._tk_choice()
        return {**({syncdialog.TRAKTOR_BOTH_SETTING: both} if both != self._traktor_both else {}),
                **(chosen if chosen != self._tk_before else {})}

    def _two_way_options(self, settings, side, tree, direction=None):
        """Optionen für Mixxx oder Traktor; ein geänderter Basis-Pfad (Mediathek) zieht die Vorgabe für unbekannte
        Tracks mit."""
        options = mixxxdialog.MixxxOptions(settings, tree, expert_switch=self._expert, side=side,
                                           direction=direction)
        base_now = lambda *_a: options.set_base_folder(
            self._folder.get_text().strip() if self._managed.get_active() else "")
        self._managed.connect("toggled", base_now)
        self._folder.connect("changed", base_now)
        return options

    def _sources_page(self, settings):
        self._sources_box = sourcespage.SourcesPage(settings, self._expert)
        return _page(self._sources_box)

    def _sources_link(self):
        """Verweis auf die Seite „Quellen“: dort steht, welche Felder überschrieben werden."""
        box = _box(_note("Welche Felder diese Quelle überschreibt und welche sie nur füllt, steht unter „Quellen“."))
        button = Gtk.Button(label="Quellen …", halign=Gtk.Align.START)
        button.connect("clicked", lambda _b: self.show_page("sources"))
        box.append(button)
        return box

    @staticmethod
    def _dj_checks(settings, kind):
        """Schalter „Übernehmen“ für Rekordbox bzw. Traktor (Einstellung sync_<kind>)."""
        saved = settings.get(f"sync_{kind}")
        saved = saved if isinstance(saved, dict) else {}
        return syncdialog.take_rows(kind, bool(saved.get("added", True)), bool(saved.get("playlists", False)))

    def _dj_values(self, kind, checks):
        """Wert für sync_<kind>; frühere Schalter (BPM, Raster …) bleiben stehen, denn daraus leitet
        fieldsources die Hauptquellen ab, solange keine gewählt wurden."""
        old = self._settings.get(f"sync_{kind}")
        return {**(old if isinstance(old, dict) else {}), **{n: c.get_active() for n, c in checks.items()}}

    def _mixxx_rows(self, settings):
        """Ort der Mixxx-Datenbank; leer = an den üblichen Orten suchen."""
        found = mixxxdb.find_db()
        self._mixxx_db = Gtk.Entry(hexpand=True, text=settings.get("mixxx_db", "") or "",
                                   placeholder_text=found or "mixxxdb.sqlite")
        browse = Gtk.Button(label="…", tooltip_text="mixxxdb.sqlite wählen")
        browse.connect("clicked", self._on_browse_mixxx)
        row = Gtk.Box(spacing=6)
        row.append(self._mixxx_db)
        row.append(browse)
        note = (f"Leer lassen, um sie automatisch zu finden (gefunden: {found})." if found else
                "Leer lassen, um sie an den üblichen Orten zu suchen (z. B. ~/.mixxx/mixxxdb.sqlite, "
                "unter Windows %LOCALAPPDATA%\\Mixxx\\mixxxdb.sqlite).")
        self._mixxx_auto = self._auto_choice(settings, "mixxx")
        self._mixxx_opts = self._two_way_options(settings, mixxxdialog.MIXXX, self._mixxx_tree)
        database = self._expert.only(
            _box(_heading("Datenbank"), row, _note(note + " Mixxx muss beim Abgleich geschlossen sein.")),
            lambda: bool(self._mixxx_db.get_text().strip()))
        self._expert.watch(self._mixxx_db, "changed")
        return [_heading("Abgleich"), _row("Beim Programmstart:", self._mixxx_auto), _heading("Was abgeglichen wird"),
                _note("Gilt beim Programmstart und von Hand; das Fenster „Mit Mixxx abgleichen“ zeigt dieselbe Auswahl."),
                self._mixxx_opts, database]

    def _on_browse_mixxx(self, _button):
        dialog = Gtk.FileDialog(title="Mixxx-Datenbank (mixxxdb.sqlite) wählen")

        def done(dlg, result):
            try:
                gfile = dlg.open_finish(result)
            except GLib.Error:
                return
            if gfile.get_path():
                self._mixxx_db.set_text(gfile.get_path())

        dialog.open(self, None, done)

    def _network_page(self, settings):
        """Abgleich mehrerer Geräte über einen Ordner im Netzwerk (siehe netsync.py)."""
        x = self._expert
        self._net_folder = Gtk.Entry(hexpand=True, text=settings.get("net_folder", "") or "",
                                     placeholder_text="z. B. /mnt/nas/Back2Back oder \\\\nas\\Back2Back",
                                     tooltip_text="Eine eingehängte Freigabe (SMB/NFS), unter Windows ein "
                                                  "Laufwerksbuchstabe oder \\\\Server\\Freigabe, oder ein "
                                                  "Syncthing-/Nextcloud-Ordner. Es gleicht immer nur ein Gerät "
                                                  "zur selben Zeit ab.")
        self._net_audio = Gtk.Entry(hexpand=True, text=settings.get("net_audio", "") or "",
                                    placeholder_text="leer = Ordner „Musik“ im Austauschordner",
                                    tooltip_text="Hier liegen die Audiodateien im Netzwerk. Ein Name wie „Music“ steht "
                                                 "für einen Unterordner im Austauschordner; für einen anderen Ort den "
                                                 "vollständigen Pfad eintragen.")
        self._net_device = Gtk.Entry(hexpand=True, text=settings.get("net_device", "") or "",
                                     placeholder_text=netsync.device_name({}))
        grid = Gtk.Grid(row_spacing=8, column_spacing=12)
        rows = (("Austauschordner", self._net_folder, False),
                ("Musik-Ordner", self._net_audio, True),
                ("Gerätename", self._net_device, True))
        for row, (text, entry, expert_only) in enumerate(rows):
            widgets = [Gtk.Label(label=text, xalign=1), entry]
            grid.attach(widgets[0], 0, row, 1, 1)
            grid.attach(entry, 1, row, 1, 1)
            if entry is not self._net_device:
                browse = Gtk.Button(label="…", tooltip_text="Ordner wählen")
                browse.connect("clicked", self._on_browse_entry, entry)
                grid.attach(browse, 2, row, 1, 1)
                widgets.append(browse)
            if expert_only:
                for widget in widgets:
                    x.only(widget, lambda entry=entry: bool(entry.get_text().strip()))
                x.watch(entry, "changed")

        self._net_down, self._net_up = netdialog.audio_rows(settings)
        self._net_audio_hint = _note("Nur mit Basis-Pfad („Allgemein → Mediathek“: „Dateien automatisch "
                                     "verwalten“): Audiodateien werden immer dort abgelegt.")
        self._update_net_audio()
        return _page(
            _heading("Mehrere Geräte abgleichen"),
            _note("Der Netzwerk-Abgleich tauscht über den Austauschordner Tracks, Cues, Raster, Playlists "
                  "und gemeinsame Einstellungen. Jedes Gerät behält seine eigene Mediathek."),
            grid, _heading("Was abgeglichen wird"),
            _note("Tracks, Playlists und gemeinsame Einstellungen gehören immer dazu."),
            pair(card(FETCH, "Vom Netzwerk holen", self._net_down), card(SEND, "Ins Netzwerk schicken", self._net_up)),
            self._net_audio_hint)

    def _tidal_page(self, settings):
        """Client-ID und Rücksprungadresse für den Tidal-Abgleich (siehe tidal.py)."""
        self._tidal_client = Gtk.Entry(hexpand=True, text=settings.get(tidal.CLIENT_SETTING, "") or "",
                                       placeholder_text="aus dem Tidal-Entwicklerportal")
        self._tidal_redirect = Gtk.Entry(hexpand=True, text=settings.get(tidal.REDIRECT_SETTING, "") or "",
                                         placeholder_text=tidal.REDIRECT_DEFAULT)
        grid = Gtk.Grid(row_spacing=8, column_spacing=12)
        for row, (text, entry) in enumerate((("Client-ID", self._tidal_client),
                                             ("Rücksprungadresse", self._tidal_redirect))):
            grid.attach(Gtk.Label(label=text, xalign=1), 0, row, 1, 1)
            grid.attach(entry, 1, row, 1, 1)
        token_file = os.path.join(os.path.dirname(storage.default_path()), "tidal-anmeldung.json")
        logout = Gtk.Button(label="Abmelden", halign=Gtk.Align.START,
                            sensitive=os.path.exists(token_file),
                            tooltip_text="Gespeicherte Anmeldung auf diesem Gerät löschen")
        logout.connect("clicked", lambda b: (tidal.forget_tokens(token_file), b.set_sensitive(False)))
        setup = Gtk.Expander(label="Einrichtung", expanded=not self._tidal_client.get_text().strip(),
                             child=_note("Einmalig: Im Tidal-Entwicklerportal (developer.tidal.com → "
                                         "Dashboard) eine App anlegen, dort die Rücksprungadresse eintragen "
                                         "und die Berechtigungen collection.read, playlists.read, "
                                         "playlists.write und user.read erlauben. Die Client-ID hier "
                                         "eintragen. Beim ersten Abgleich öffnet sich der Browser zur "
                                         "Anmeldung."))
        setup.get_child().set_margin_top(6)
        self._tidal_rows = tidaldialog.rows(settings)
        return _page(
            _heading("Tidal"),
            _note("Übernimmt Lieblingstracks und eigene Playlists; unbekannte Tracks auf Wunsch als "
                  "„Gesucht“. Die Anmeldung bleibt auf diesem Gerät."),
            grid, logout, setup,
            _heading("Was abgeglichen wird"), tidaldialog.cards(self._tidal_rows))

    def _navidrome_page(self, settings):
        """Server und Anmeldung für „Mit Navidrome abgleichen“; Pfade und Scan für Experten."""
        x = self._expert
        self._nd_auth = settings.get(na.AUTH_SETTING) or None
        self._nd_url = Gtk.Entry(hexpand=True, text=settings.get(na.URL_SETTING, "") or "",
                                 placeholder_text="z. B. http://192.168.1.20:4533")
        self._nd_user = Gtk.Entry(hexpand=True, text=settings.get(na.USER_SETTING, "") or "")
        self._nd_password = Gtk.PasswordEntry(
            show_peek_icon=True, hexpand=True,
            placeholder_text="(gespeichert)" if (self._nd_auth or {}).get("token") else "")
        test = self._nd_test = Gtk.Button(label="Verbindung prüfen")
        test.connect("clicked", self._on_navidrome_test)
        grid = Gtk.Grid(row_spacing=8, column_spacing=12)
        for row, (text, entry) in enumerate((("Server", self._nd_url), ("Benutzer", self._nd_user),
                                             ("Passwort", self._nd_password))):
            grid.attach(Gtk.Label(label=text, xalign=1), 0, row, 1, 1)
            grid.attach(entry, 1, row, 1, 1)
        grid.attach(test, 2, 2, 1, 1)
        self._nd_status = _note("")
        self._nd_status.set_selectable(True)

        self._nd_scan = Gtk.CheckButton(
            label="Vor dem Abgleich neue Dateien scannen lassen (wartet, bis Navidrome fertig ist)",
            active=bool(settings.get(na.SCAN_SETTING, False)))
        x.watch(self._nd_scan, "toggled")
        self._nd_rows = navidromedialog.rows(na.choice(settings))
        auto_keys = [k for k, _l in na.AUTO_MODES]
        self._nd_auto = Gtk.DropDown.new_from_strings([label for _k, label in na.AUTO_MODES])
        auto = settings.get(na.AUTO_SETTING, "off")
        self._nd_auto.set_selected(auto_keys.index(auto) if auto in auto_keys else 0)
        expert_box = _box(_heading("Scan"), self._nd_scan)
        x.only(expert_box, self._nd_scan.get_active)
        return _page(
            _heading("Navidrome-Server"),
            _note("Gespeichert wird nur ein Token aus dem Passwort, und nur auf diesem Gerät."),
            grid, self._nd_status,
            _heading("Was abgeglichen wird"), navidromedialog.cards(self._nd_rows),
            _heading("Zuordnung der Tracks"),
            self._tooltip(
                _note("Am sichersten: in Navidrome unter „Players“ bei „back2back“ „Report Real Path“ "
                      "einschalten. Sonst über Artist, Titel, Dauer und Album."),
                "„back2back [Back2Back]“ erscheint nach dem ersten Abgleich oder „Verbindung prüfen“. "
                "Ohne Admin-Rechte muss auf dem Server EnableReportRealPaths eingeschaltet sein. "
                "Verglichen wird das Pfadende (Ordner und Dateiname); wo die Musik auf dem Server "
                "liegt, ist egal."),
            _heading("Automatisch"), _row("Abgleichen", self._nd_auto),
            self._tooltip(
                _note("Ohne Fenster, mit der zuletzt gewählten Auswahl."),
                "„Nach Änderungen“: eine Minute nach der letzten Änderung an Playlists, Favoriten oder "
                "Bewertungen. Ist der Server nicht erreichbar, wird das still übergangen."),
            expert_box)

    @staticmethod
    def _tooltip(widget, text):
        widget.set_tooltip_text(text)
        return widget

    def _navidrome_auth(self):
        password = self._nd_password.get_text()
        return na.make_auth(password) if password else self._nd_auth

    def _navidrome_values(self):
        values = {na.URL_SETTING: na.normalize_url(self._nd_url.get_text()),
                  na.USER_SETTING: self._nd_user.get_text().strip(),
                  na.SCAN_SETTING: self._nd_scan.get_active(),
                  **na.choice_values({name: row.get_active() for name, row in self._nd_rows.items()}),
                  na.AUTO_SETTING: na.AUTO_MODES[self._nd_auto.get_selected()][0]}
        auth = self._navidrome_auth()
        if auth:
            values[na.AUTH_SETTING] = auth
        return values

    def _on_navidrome_test(self, _button):
        url, user, auth = self._nd_url.get_text().strip(), self._nd_user.get_text().strip(), \
            self._navidrome_auth()
        if not (url and user):
            self._nd_status.set_label("Bitte Server und Benutzer eintragen.")
            return
        if not auth:
            self._nd_status.set_label("Bitte das Passwort eingeben.")
            return
        if self._nd_password.get_text():
            self._nd_auth = auth                 # gleiches Token beim Sichern
            self._nd_password.set_text("")
            self._nd_password.set_property("placeholder-text", "(neu, wird beim Sichern gespeichert)")
        self._nd_test.set_sensitive(False)
        self._nd_status.set_label("Verbinde …")
        client = na.Client(url, user, auth)

        def work():
            try:
                kind, version = client.ping()
                text = f"Verbunden mit {kind.capitalize()} {version}".strip() + "."
            except na.NavidromeError as err:
                text = str(err)
            except Exception as err:             # unerwartet: Meldung statt Absturz
                text = f"{type(err).__name__}: {err}"
            GLib.idle_add(done, text, priority=GLib.PRIORITY_DEFAULT)

        def done(text):
            self._nd_test.set_sensitive(True)
            self._nd_status.set_label(text)
            return GLib.SOURCE_REMOVE

        threading.Thread(target=work, daemon=True).start()

    def _purchases_page(self, settings):
        """Import-Ordner: was aus den Dateien in seinen Unterordnern wird (siehe importfolder.py)."""
        def folder_row(grid, row, name, text, hint):
            entry = Gtk.Entry(hexpand=True, text=text or "", placeholder_text=hint)
            browse = Gtk.Button(label="…", tooltip_text="Ordner wählen")
            browse.connect("clicked", self._on_browse_entry, entry)
            for col, widget in enumerate((Gtk.Label(label=name, xalign=1), entry, browse)):
                grid.attach(widget, col, row, 1, 1)
            return entry

        self._import_rules = importfolder.rules_from(settings)
        main_grid = Gtk.Grid(row_spacing=8, column_spacing=12)
        self._import_entry = folder_row(main_grid, 0, "Ordner", settings.get(importfolder.SETTING),
                                        "leer = nicht verwenden")
        self._rule_grid = Gtk.Grid(row_spacing=6, column_spacing=12)
        self._import_entry.connect("changed", lambda _e: self._fill_rules())
        self._fill_rules()
        self._purchase_auto = Gtk.CheckButton(
            label="Beim Start Neues automatisch übernehmen",
            active=bool(settings.get(purchases.AUTO_SETTING)))
        self._import_cleanup = Gtk.CheckButton(
            label="Dateien nach dem Import in den Papierkorb legen",
            active=bool(settings.get(importfolder.CLEANUP_SETTING)))
        self._managed.bind_property("active", self._import_cleanup, "sensitive", GObject.BindingFlags.SYNC_CREATE)

        # Einzelne Ordner aus früheren Fassungen: nur zeigen, wenn eingetragen
        shops = settings.get(purchases.SETTING)
        shops = shops if isinstance(shops, dict) else {}
        extra_grid = Gtk.Grid(row_spacing=8, column_spacing=12)
        self._purchase_entries, self._extra_folders = {}, []
        for row, (key, name) in enumerate((*purchases.SHOPS, ("", "Vinyl-Aufnahmen"))):
            text = shops.get(key) if key else settings.get(recordings.SETTING)
            entry = folder_row(extra_grid, row, name, text, "leer = nicht mehr verwenden")
            if text:
                self._extra_folders.append((name, entry))
            else:
                for col in range(3):
                    extra_grid.get_child_at(col, row).set_visible(False)
            if key:
                self._purchase_entries[key] = entry
            else:
                self._recordings_entry = entry
        extra = [_heading("Weitere Ordner"), _note("Schon früher einzeln eingetragen; sie gelten weiter."),
                 extra_grid] if self._extra_folders else []
        return _page(
            _heading("Import-Ordner"),
            _note("Neue Dateien in diesem Ordner kommen in die Mediathek. Was aus ihnen wird, bestimmt der Name "
                  "des Unterordners: „Beatport“, „Bandcamp“ und „Tidal“ sind Käufe bei diesem Händler, "
                  "„Vinyl“, „CD“ und „Tape“ eigene Aufnahmen. ZIP-Archive werden entpackt."),
            main_grid, self._rule_grid, self._purchase_auto, self._import_cleanup,
            _note("Nur mit Basis-Pfad (Mediathek): Weggelegt wird eine Datei erst, wenn dort eine gleiche Kopie "
                  "liegt. Übersprungenes und schon Vorhandenes bleibt liegen."),
            *extra,
            _heading("Käufe und Aufnahmen"),
            _note("Käufe erfüllen passende Tracks der Wunschliste. Aufnahmen werden die Datei des passenden Tracks "
                  "ohne Datei mit diesem Tonträger (gleicher Artist und Titel); passt keiner, entsteht ein neuer "
                  "Track. Hat er schon eine Datei oder ist die Zuordnung unklar, steht er unter "
                  "„Abgleich → Aufnahmen → Unklar zugeordnet“."),
            _note(recordings.TAG_HINT),
            _note("Bereits übernommene Dateien kommen nicht noch einmal, auch wenn der Track im "
                  "Nachhinein aus der Mediathek gelöscht wurde."))

    def _fill_rules(self):
        """Je Unterordner des Import-Ordners eine Zeile mit der Auswahl, was aus den Dateien wird."""
        grid = self._rule_grid
        while grid.get_first_child() is not None:
            grid.remove(grid.get_first_child())
        names = importfolder.subfolders(os.path.expanduser(self._import_entry.get_text().strip()))
        kinds = [kind for kind, _label in importfolder.KINDS]
        self._rule_rows = {}
        for row, name in enumerate(names):
            kind, shop = importfolder.split(importfolder.rule_of(name, self._import_rules))
            choice = Gtk.DropDown.new_from_strings([text for _kind, text in importfolder.KINDS])
            choice.set_selected(kinds.index(kind))
            merchant = Gtk.Entry(text=shop, placeholder_text="Name des Händlers", visible=kind == "shop")

            def changed(*_a, name=name, choice=choice, merchant=merchant):
                kind = kinds[choice.get_selected()]
                if kind == "shop" and not merchant.get_visible() and not merchant.get_text():
                    merchant.set_text(name)                     # meist heißt der Ordner wie der Händler
                merchant.set_visible(kind == "shop")
                rule = importfolder.join(kind, merchant.get_text())
                if rule == importfolder.default_rule(name):
                    self._import_rules.pop(importfolder.fold(name), None)
                else:
                    self._import_rules[importfolder.fold(name)] = rule
            choice.connect("notify::selected", changed)
            merchant.connect("changed", changed)
            grid.attach(Gtk.Label(label=name, xalign=1, ellipsize=Pango.EllipsizeMode.END, max_width_chars=28,
                                  tooltip_text=name), 0, row, 1, 1)
            grid.attach(choice, 1, row, 1, 1)
            grid.attach(merchant, 2, row, 1, 1)
            self._rule_rows[name] = (choice, merchant)
        grid.set_visible(bool(names))

    def _update_net_audio(self):
        on = self._managed.get_active()
        self._net_down.set_sensitive(on)
        self._net_up.set_sensitive(on)
        self._net_audio_hint.set_visible(not on)

    def _on_browse_entry(self, _button, entry):
        dialog = Gtk.FileDialog(title="Ordner wählen")

        def done(dlg, result):
            try:
                gfile = dlg.select_folder_finish(result)
            except GLib.Error:
                return
            if gfile.get_path():
                entry.set_text(gfile.get_path())

        dialog.select_folder(self, None, done)

    def _labels_page(self, settings):
        """Vorgaben für den Etikettendruck (dieselben Werte wie im Etikettenfenster)."""
        self._label_rows = Gtk.SpinButton.new_with_range(1, lr.MAX_PAPER_ROWS, 1)
        self._label_rows.set_value(int(min(max(settings.get("label_paper_rows", lr.ROWS), 1), lr.MAX_PAPER_ROWS)))
        self._label_scale = Gtk.SpinButton.new_with_range(50, 300, 10)
        self._label_scale.set_value(settings.get("label_paper_scale", 100))
        self._label_scale.set_tooltip_text("100 % = je Zeile 6 mm hoch")
        grid = Gtk.Grid(row_spacing=8, column_spacing=12)
        for row, (text, widget, unit) in enumerate((("Zeilen je Etikett", self._label_rows, ""),
                                                    ("Größe", self._label_scale, "%"))):
            grid.attach(Gtk.Label(label=text, xalign=1), 0, row, 1, 1)
            grid.attach(widget, 1, row, 1, 1)
            grid.attach(Gtk.Label(label=unit, xalign=0), 2, row, 1, 1)
        self._label_uniform = Gtk.CheckButton(label="Gleiche Spaltenbreiten auf allen Etiketten",
                                              active=settings.get("label_uniform", True))
        self._label_color = Gtk.CheckButton(label="Farbpunkt farbig drucken",
                                            active=settings.get("label_paper_color", True))
        return _page(_heading("Etiketten"), grid, self._label_uniform, self._label_color,
                     _note(f"Inhalt, Spalten und Vorlagen wählst du im Etikettendruck ({shortcuts.pretty(shortcuts.primary('p'))}), Papier "
                           "und Drucker im Druckdialog."))

    def _usb_page(self, settings):
        """Vorgaben für den Export auf den USB-Stick."""
        self._export_copy = Gtk.CheckButton(
            label="Audiodateien kopieren (vorhandene Dateien gleicher Größe bleiben)",
            active=bool(settings.get("export_copy", True)))
        self._export_sync = Gtk.CheckButton(
            label="Nicht ausgewählte Einträge vom Stick entfernen (mit Rückfrage)",
            active=bool(settings.get("export_sync", False)))
        return _page(_heading("USB-Export"), self._export_copy, self._export_sync,
                     _note("Die MP3-Zeitkorrektur steht unter „Abgleich → Rekordbox“ (Experteneinstellung)."))

    def _startup_page(self):
        """Was beim Programmstart von selbst geschieht: dieselben Schalter wie auf den Abgleich-Seiten
        (gespiegelt, siehe _mirror)."""
        grid = Gtk.Grid(row_spacing=8, column_spacing=12)
        rows = (("mixxx", "Mixxx", _mirror(self._mixxx_auto)), ("rekordbox", "Rekordbox", _mirror(self._rb_auto)),
                ("traktor", "Traktor", _mirror(self._tk_auto)), ("itunes", "iTunes", _mirror(self._it_auto)),
                ("navidrome", "Navidrome", _mirror(self._nd_auto)),
                ("purchases", "Import-Ordner", _mirror(self._purchase_auto, "Neues übernehmen")))
        for row, (part, title, widget) in enumerate(rows):
            label = Gtk.Label(label=title, xalign=1)
            for col, cell in enumerate((label, widget)):
                self._part_checks[part].bind_property("active", cell, "visible", GObject.BindingFlags.SYNC_CREATE)
                grid.attach(cell, col, row, 1, 1)
        self._startup_rows = {part: widget for part, _title, widget in rows}
        files, both_ways = _note(""), _note("")

        def update(*_args):
            """Je ein Hinweis für die Programme, von denen nur übernommen wird, und die mit beiden Richtungen."""
            both = {"mixxx"} | ({"traktor"} if self._tk_both else set())
            for note, parts, text in (
                    (files, {"rekordbox", "traktor", "itunes"} - both,
                     "nur, wenn die Datei neuer ist als beim letzten Abgleich."),
                    (both_ways, both, "in beide Richtungen. Das Fenster kommt nur, wenn es etwas abzugleichen gibt. Das "
                                      "Programm muss dabei geschlossen sein.")):
                names = [title for part, title, _w in rows if part in parts and self._part_checks[part].get_active()]
                note.set_visible(bool(names))
                note.set_label(" und ".join(filter(None, (", ".join(names[:-1]), *names[-1:]))) + ": " + text)
        self._tk_switch.connect("notify::active", update)
        for part, _title, _widget in rows:
            self._part_checks[part].connect("toggled", update)
        update()
        return _page(_heading("Beim Programmstart abgleichen"), grid, files, both_ways)

    def _paths_page(self):
        """Alle Pfade auf einer Seite: dieselben Eingaben wie auf den einzelnen Seiten (gespiegelt),
        je Zeile ob es die Datei bzw. den Ordner gibt, wählen, suchen und zur Seite springen."""
        grid = Gtk.Grid(row_spacing=6, column_spacing=8)
        row = [0]

        def heading(text, parts=()):
            """parts: Programmteile; ist keiner davon genutzt, bleibt die Überschrift verborgen."""
            label = _heading(text)
            grid.attach(label, 0, row[0], 6, 1)
            row[0] += 1
            checks = [self._part_checks[p] for p in parts if p in self._part_checks]
            if checks:
                def update(*_a):
                    label.set_visible(any(c.get_active() for c in checks))
                for check in checks:
                    check.connect("toggled", update)
                update()

        def line(text, entry, page, browse, find=None, empty=None, auto=None, expert_only=False, part=None):
            """find() -> gefundener Pfad oder None (Knopf „Suchen“); leeres Feld: auto() -> Text, wenn
            der Pfad dann von selbst gefunden wird (✓), sonst gilt der Hinweis empty (–)."""
            icon = Gtk.Image()
            copy = Gtk.Entry(hexpand=True, placeholder_text=entry.get_placeholder_text() or "")
            entry.bind_property("text", copy, "text",
                                GObject.BindingFlags.BIDIRECTIONAL | GObject.BindingFlags.SYNC_CREATE)
            choose = Gtk.Button(label="…", tooltip_text="Wählen")
            choose.connect("clicked", lambda _b: browse(entry))
            search = None
            if find is not None:
                search = Gtk.Button(icon_name="system-search-symbolic", tooltip_text="Am üblichen Ort suchen")

                def do_find(_b):
                    found = find()
                    if found:
                        entry.set_text(found)
                    else:
                        search.set_tooltip_text("Am üblichen Ort nichts gefunden")
                search.connect("clicked", do_find)
            go = Gtk.Button(icon_name="go-next-symbolic", tooltip_text="Zur Seite mit allen Einstellungen dazu")
            go.connect("clicked", lambda _b: self.show_page(page))

            def update(*_a):
                path = os.path.expanduser(entry.get_text().strip())
                if not path:
                    found = auto() if auto else None
                    icon.set_from_icon_name("emblem-ok-symbolic" if found else "list-remove-symbolic")
                    icon.set_tooltip_text(found or empty or "nicht eingestellt")
                elif os.path.exists(path):
                    icon.set_from_icon_name("emblem-ok-symbolic")
                    icon.set_tooltip_text("vorhanden")
                else:
                    icon.set_from_icon_name("dialog-warning-symbolic")
                    icon.set_tooltip_text("gibt es (hier) nicht")
            entry.connect("changed", update)
            update()
            widgets = (icon, Gtk.Label(label=text, xalign=1), copy, choose, search, go)
            check = self._part_checks.get(part or page)
            for col, widget in enumerate(widgets):
                if widget is None:
                    continue
                grid.attach(widget, col, row[0], 1, 1)
                if expert_only:                     # ungenutzte Programme: Zeile ausblenden
                    self._expert.only(widget, lambda: bool(entry.get_text().strip()), check and check.get_active)
                elif check is not None:
                    check.bind_property("active", widget, "visible", GObject.BindingFlags.SYNC_CREATE)
            if expert_only:
                self._expert.watch(entry, "changed")
                if check is not None:
                    self._expert.watch(check, "toggled")
            row[0] += 1

        def mixxx_found():
            found = mixxxdb.find_db()
            return f"automatisch gefunden: {found}" if found else None

        def traktor_found():
            found = traktorsync.find_nml("")
            return f"wird beim Abgleich gefunden: {found}" if found else None

        heading("Mediathek")
        line("Basis-Pfad", self._folder, "library", lambda _e: self._on_browse(None),
             empty="Dateien werden nicht verwaltet")
        heading("Abgleich", ("mixxx", "rekordbox", "traktor", "itunes"))
        line("Mixxx-Datenbank", self._mixxx_db, "mixxx", lambda _e: self._on_browse_mixxx(None),
             find=lambda: mixxxdb.find_db(), auto=mixxx_found, empty="keine gefunden")
        line("rekordbox.xml", self._rb_xml, "rekordbox",
             lambda e: self._on_xml_browse(None, e, syncdialog.XML_NAMES["rekordbox"]),
             empty="wird beim ersten Abgleich gemerkt")
        line("collection.nml", self._tk_xml, "traktor",
             lambda e: self._on_xml_browse(None, e, syncdialog.XML_NAMES["traktor"]),
             find=lambda: traktorsync.find_nml(""), auto=traktor_found, empty="wird beim ersten Abgleich gemerkt")
        line("iTunes-Mediathek", self._it_xml, "itunes",
             lambda e: self._on_xml_browse(None, e, syncdialog.XML_NAMES["itunes"]),
             empty="wird beim ersten Abgleich gemerkt")
        heading("Import", ("purchases",))
        line("Import-Ordner", self._import_entry, "purchases", lambda e: self._on_browse_entry(None, e),
             empty="nicht genutzt")
        for name, entry in self._extra_folders:
            line(name, entry, "purchases", lambda e: self._on_browse_entry(None, e), empty="nicht genutzt")
        heading("Netzwerk", ("network",))
        line("Austauschordner", self._net_folder, "network", lambda e: self._on_browse_entry(None, e),
             empty="kein Abgleich übers Netzwerk")
        line("Musik-Ordner", self._net_audio, "network", lambda e: self._on_browse_entry(None, e),
             empty="Ordner „Musik“ im Austauschordner", expert_only=True)
        if self._backup_folder:
            heading("Sicherungen")
            folder = Gtk.Label(label=self._backup_folder, xalign=0, selectable=True, hexpand=True,
                               ellipsize=Pango.EllipsizeMode.MIDDLE)
            open_button = Gtk.Button(icon_name="folder-open-symbolic", tooltip_text="Sicherungsordner öffnen")
            open_button.connect("clicked", self._on_open_backups)
            grid.attach(Gtk.Label(label="Ordner", xalign=1), 1, row[0], 1, 1)
            grid.attach(folder, 2, row[0], 1, 1)
            grid.attach(open_button, 3, row[0], 1, 1)
        return _page(_note("Alle Dateien und Ordner, die Back2Back benutzt. Die Felder sind dieselben wie auf "
                           "den einzelnen Seiten. ✓ vorhanden oder von selbst gefunden, ⚠ gibt es auf diesem "
                           "Gerät nicht, – nicht eingestellt (der Tooltip sagt, was dann gilt)."),
                     grid)

    def _backups_page(self, settings):
        """Sicherungen der Datenbank: Anzahl, Ordner, jetzt sichern."""
        self._backup_keep = Gtk.SpinButton.new_with_range(1, 100, 1)
        self._backup_keep.set_value(float(settings.get("backup_keep", DEFAULT_BACKUP_KEEP)))
        keep_row = Gtk.Box(spacing=8)
        keep_row.append(Gtk.Label(label="Aufbewahrte Sicherungen"))
        keep_row.append(self._backup_keep)
        keep_note = _note("(die ältesten werden gelöscht)")
        keep_note.set_wrap(False)
        keep_row.append(keep_note)
        open_backups = Gtk.Button(label="Sicherungsordner öffnen", sensitive=bool(self._backup_folder))
        open_backups.connect("clicked", self._on_open_backups)
        now = Gtk.Button(label="Jetzt sichern", sensitive=self._backup_now is not None)
        buttons = Gtk.Box(spacing=8)
        buttons.append(now)
        buttons.append(open_backups)
        self._backup_status = _note(self._backup_summary())
        self._backup_status.set_selectable(True)
        now.connect("clicked", self._on_backup_now)
        return _page(
            _heading("Sicherungen"),
            _note("Vor jedem Abgleich und jeder Übernahme aus dem Netzwerk wird die Datenbank in den "
                  "Ordner backups/ kopiert. Zum Zurückholen Back2Back schließen und eine Sicherung als "
                  "library.json in den Ordner darüber kopieren."),
            keep_row, buttons, self._backup_status, *self._transfer_rows())

    # ---------- Einstellungen in eine Datei und zurück ----------
    def _transfer_rows(self):
        export = Gtk.Button(label="Exportieren …")
        export.connect("clicked", lambda _b: settingsdialog.export(
            self, {**self._settings, **self._changed_values()}, self._transfer_status.set_label))
        load = Gtk.Button(label="Importieren …", sensitive=self._on_import is not None)
        load.connect("clicked", lambda _b: settingsdialog.load(
            self, self._settings, self._take_settings, self._transfer_status.set_label,
            "Noch nicht gesicherte Änderungen in den Einstellungen gehen dabei verloren."
            if self._changed_values() or self._shortcuts_changed() else ""))
        buttons = Gtk.Box(spacing=8)
        buttons.append(export)
        buttons.append(load)
        self._transfer_status = _note(self._notice)
        self._transfer_status.set_selectable(True)
        return (_heading("Einstellungen exportieren und importieren"),
                _note("Eine Datei mit den eigenen Einstellungen, zum Beispiel für einen anderen Rechner oder eine "
                      "Neuinstallation. Tracks, Playlists und Passwörter sind nicht enthalten."),
                buttons, self._transfer_status)

    def _changed_values(self):
        """Was in diesem Fenster geändert und noch nicht gesichert ist."""
        return {k: v for k, v in self._values().items() if k not in self._values_before or v != self._values_before[k]}

    def _shortcuts_changed(self):
        return self._manager is not None and self._manager.snapshot() != self._shortcuts_before

    def _take_settings(self, groups, chosen):
        if self._manager is not None:
            self._manager.restore(self._shortcuts_before)
        self._saved = True
        self.close()
        self._on_import(groups, chosen)

    def _backup_files(self):
        folder = self._backup_folder
        if not folder or not os.path.isdir(folder):
            return []
        return sorted(f for f in os.listdir(folder) if f.startswith("library-") and f.endswith(".json"))

    def _backup_summary(self):
        files = self._backup_files()
        if not files:
            return "Noch keine Sicherung vorhanden."
        newest = os.path.join(self._backup_folder, files[-1])
        when = datetime.datetime.fromtimestamp(os.path.getmtime(newest)).strftime("%d.%m.%Y %H:%M")
        return f"{len(files)} Sicherung(en), die neueste vom {when}."

    def _on_backup_now(self, _button):
        try:
            path = self._backup_now()
        except OSError as err:
            self._backup_status.set_label(f"Die Sicherung ist fehlgeschlagen: {err}")
            return
        self._backup_status.set_label(f"Gesichert: {path}\n{self._backup_summary()}")

    def _audio_page(self, settings):
        """Ausgabegerät für die Wiedergabe (nur auf diesem Gerät gespeichert)."""
        self._audio_saved = settings.get(player.DEVICE_SETTING, "") or ""
        self._audio_device = Gtk.DropDown(hexpand=False)
        self._fill_audio_devices(self._audio_saved)
        refresh = Gtk.Button(icon_name="view-refresh-symbolic", tooltip_text="Geräteliste neu einlesen")
        refresh.connect("clicked", lambda _b: self._fill_audio_devices(self._audio_choice()))
        test = Gtk.Button(label="Testton", tooltip_text="Eine Sekunde 440 Hz auf dem gewählten Gerät")
        test.connect("clicked", self._on_audio_test)
        row = Gtk.Box(spacing=8)
        row.append(Gtk.Label(label="Ausgabegerät"))
        row.append(self._audio_device)
        row.append(refresh)
        row.append(test)
        for widget in (self._audio_device, refresh, test):
            widget.set_sensitive(player.HAVE_GST)
        self._audio_status = _note("" if player.HAVE_GST else player.GST_HINT)
        # Experte: Latenz (Vorlauf beim Starten/Springen und Puffer beim Audiogerät)
        keys = [k for k, _l in player.LATENCY_CHOICES]
        saved = settings.get(player.LATENCY_SETTING, "normal")
        self._latency = Gtk.DropDown(model=Gtk.StringList.new([l for _k, l in player.LATENCY_CHOICES]),
                                     selected=keys.index(saved) if saved in keys else 1, hexpand=False)
        self._latency.set_sensitive(player.HAVE_GST)
        latency_row = Gtk.Box(spacing=8)
        latency_row.append(Gtk.Label(label="Latenz"))
        latency_row.append(self._latency)
        latency = self._expert.only(
            _box(latency_row, _note(
                "Wie schnell Play, Cue, Pause und Tempo hörbar greifen. „Niedrig“ reagiert am "
                "direktesten, kann aber unter Last knacksen oder Aussetzer haben; „Hoch“ ist am "
                "robustesten (langsame Rechner, Bluetooth). Gilt nur auf diesem Gerät.")),
            lambda: self._latency.get_selected() != 1)
        self._expert.watch(self._latency, "notify::selected")
        return _page(_heading("Wiedergabe"), row, self._audio_status, latency)

    def _fill_audio_devices(self, selected):
        self._audio_names = ["", *(name for name, _d in player.output_devices())]
        labels = ["Systemstandard", *self._audio_names[1:]]
        if selected and selected not in self._audio_names:      # gemerkt, aber nicht angeschlossen
            self._audio_names.append(selected)
            labels.append(f"{selected} (nicht gefunden)")
        self._audio_device.set_model(Gtk.StringList.new(labels))
        self._audio_device.set_selected(self._audio_names.index(selected) if selected in self._audio_names else 0)

    def _audio_choice(self):
        index = self._audio_device.get_selected()
        return self._audio_names[index] if 0 <= index < len(self._audio_names) else ""

    def _on_audio_test(self, _button):
        """Kurzer Sinuston über das gewählte Gerät (ohne den Player anzufassen)."""
        Gst = player.Gst
        name = self._audio_choice()
        sink = player.make_sink(name) or Gst.ElementFactory.make("autoaudiosink", None)
        source = Gst.ElementFactory.make("audiotestsrc", None)
        convert = Gst.ElementFactory.make("audioconvert", None)
        resample = Gst.ElementFactory.make("audioresample", None)
        if None in (sink, source, convert, resample):
            self._audio_status.set_label("Testton nicht möglich: GStreamer-Elemente fehlen.\n" + player.GST_HINT)
            return
        source.set_property("freq", 440.0)
        source.set_property("volume", 0.2)
        source.set_property("num-buffers", 43)          # 43 × 1024 Samples ≈ 1 s bei 44,1 kHz
        pipeline = Gst.Pipeline.new("testton")
        for element in (source, convert, resample, sink):
            pipeline.add(element)
        source.link(convert)
        convert.link(resample)
        resample.link(sink)
        bus = pipeline.get_bus()
        bus.add_signal_watch()

        def finished(_bus, message):
            if message.type == Gst.MessageType.ERROR:
                err, _debug = message.parse_error()
                self._audio_status.set_label(f"Testton fehlgeschlagen: {err.message}")
            else:
                self._audio_status.set_label("")
            bus.remove_signal_watch()
            pipeline.set_state(Gst.State.NULL)
            self._audio_test = None

        bus.connect("message::eos", finished)
        bus.connect("message::error", finished)
        self._audio_test = pipeline                    # Verweis halten, bis der Ton fertig ist
        self._audio_status.set_label(f"Testton auf „{name or 'Systemstandard'}“ …")
        pipeline.set_state(Gst.State.PLAYING)

    def _deck_page(self, settings):
        self._snap = Gtk.CheckButton(label="Cues und Loops auf den Beat einrasten (Taste „Q“ im Deck)",
                                     active=bool(settings.get("deck_snap", True)))
        self._loop_sizes = Gtk.DropDown.new_from_strings([_loop_label(b) for b in LOOP_SIZES])
        beats = settings.get("deck_loop_beats", 4)
        try:
            beats = float(beats)
        except (TypeError, ValueError):
            beats = 4.0
        self._loop_sizes.set_selected(min(range(len(LOOP_SIZES)), key=lambda i: abs(LOOP_SIZES[i] - beats)))
        row = Gtk.Box(spacing=8)
        row.append(Gtk.Label(label="Voreinstellung Loop-Länge (Beats)"))
        row.append(self._loop_sizes)
        self._analyze_key = Gtk.CheckButton(
            label="„Analysieren“ bestimmt die Tonart, wenn ein Track noch keine hat",
            active=bool(settings.get("deck_analyze_key", True)))
        self._autoplay = Gtk.DropDown.new_from_strings([label for _k, label in AUTOPLAY])
        chosen = settings.get("deck_autoplay", "off")
        self._autoplay.set_selected(next((i for i, (k, _l) in enumerate(AUTOPLAY) if k == chosen), 0))
        self._autoplay.set_tooltip_text("Ein Doppelklick lädt in Deck A, läuft es, in Deck B.")
        play_row = Gtk.Box(spacing=8)
        play_row.append(Gtk.Label(label="Nach Doppelklick auf einen Track"))
        play_row.append(self._autoplay)
        return _page(play_row, self._snap, row, self._analyze_key,
                     _note("„Tonart analysieren“ im Deck ersetzt eine vorhandene Tonart immer."))

    def _colors_page(self, settings):
        """Eigene Namen für die Farbmarkierungen; leer = Standardname."""
        names = settings.get("color_names")
        names = names if isinstance(names, dict) else {}
        self._color_entries = {}
        grid = Gtk.Grid(row_spacing=6, column_spacing=12)
        for row, (key, label, value) in enumerate(c for c in TRACK_COLORS if c[0]):
            dot = Gtk.Label(use_markup=True)
            dot.set_markup(f'<span foreground="{value}" size="large">●</span>')
            entry = Gtk.Entry(hexpand=True, max_length=COLOR_NAME_MAX, placeholder_text=label,
                              text=str(names.get(key) or ""), activates_default=True)
            grid.attach(dot, 0, row, 1, 1)
            grid.attach(Gtk.Label(label=label, xalign=0), 1, row, 1, 1)
            grid.attach(entry, 2, row, 1, 1)
            self._color_entries[key] = entry
        return _page(
            _heading("Namen der Farbmarkierungen"),
            _note("Eigene Namen erscheinen in der Tabelle, im Kontextmenü und im Bearbeiten-Dialog und "
                  "werden beim Stick-Export in die Farbtabelle geschrieben. Ein leeres Feld steht für den "
                  "Standardnamen."),
            grid)

    def _exceptions_text(self):
        buffer = self._exceptions.get_buffer()
        return buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), False)

    # ---------- Aktionen ----------
    def _on_close_request(self, _window):
        if not self._saved and self._manager is not None:      # Abbrechen: Kürzel zurücksetzen
            self._manager.restore(self._shortcuts_before)
        return False

    def _xml_rows(self, settings, kind):
        """Eingabe für die gemerkte XML-Datei, Auswahl für den Start und die Zeile mit beiden."""
        path_key, _mtime, _auto = syncdialog.XML_KEYS[kind]
        name = syncdialog.XML_NAMES[kind]
        entry = Gtk.Entry(text=settings.get(path_key, "") or "", hexpand=True,
                          placeholder_text="wird beim ersten Abgleich gemerkt")
        browse = Gtk.Button(label="Wählen …")
        browse.connect("clicked", self._on_xml_browse, entry, name)
        row = Gtk.Box(spacing=8)
        row.append(Gtk.Label(label=name))
        row.append(entry)
        row.append(browse)
        return entry, self._auto_choice(settings, kind), row

    @staticmethod
    def _auto_choice(settings, kind):
        """Auswahl, was beim Programmstart geschieht."""
        auto = Gtk.DropDown.new_from_strings([t for _k, t in syncdialog.AUTO_MODES])
        auto.set_selected([k for k, _t in syncdialog.AUTO_MODES].index(syncdialog.chosen_mode(settings, kind)))
        return auto

    def _on_xml_browse(self, _button, entry, name):
        dialog = Gtk.FileDialog(title=f"{name} wählen")
        nml = name.endswith(".nml")
        xml = Gtk.FileFilter(name="Traktor-Sammlung" if nml else "XML-Dateien")
        xml.add_suffix("nml" if nml else "xml")
        filters = Gio.ListStore(item_type=Gtk.FileFilter)
        filters.append(xml)
        dialog.set_filters(filters)
        current = entry.get_text().strip()
        if current and os.path.isfile(current):
            dialog.set_initial_file(Gio.File.new_for_path(current))

        def done(dlg, result):
            try:
                path = dlg.open_finish(result).get_path()
            except GLib.Error:
                return
            if path:
                entry.set_text(path)
        dialog.open(self, None, done)

    def _on_open_backups(self, _button):
        if self._backup_folder and os.path.isdir(self._backup_folder):
            Gtk.FileLauncher.new(Gio.File.new_for_path(self._backup_folder)).launch(self, None, lambda *_a: None)

    def _on_browse(self, _button):
        dialog = Gtk.FileDialog(title="Basis-Pfad wählen")

        def done(dlg, result):
            try:
                gfile = dlg.select_folder_finish(result)
            except GLib.Error:                  # abgebrochen
                return
            path = gfile.get_path()
            if path:
                self._folder.set_text(path)

        dialog.select_folder(self, None, done)

    def _complete(self):
        """False, wenn ein Pflichtfeld fehlt (es wird gezeigt)."""
        managed = self._managed.get_active()
        folder = os.path.expanduser(self._folder.get_text().strip()) if managed else ""
        self._folder.remove_css_class("error")
        if managed and not folder:
            self._folder.add_css_class("error")         # Pflichtfeld
            self.show_page("library")
            self._folder.grab_focus()
            return False
        return True

    def _on_ok(self):
        if self._complete():
            values = self._values()
            self._saved = True
            self.close()
            self._on_apply(values)
            if self._then is not None:
                self._then()

    def _on_take(self):
        """„Übernehmen“: sichern, das Fenster bleibt offen. Alles, was mit dem Stand beim Öffnen verglichen wird, geht
        ab jetzt vom gesicherten aus: Sonst ginge verloren, was man danach wieder zurückstellt."""
        if not self._complete():
            return False
        if self._nd_password.get_text():
            self._nd_auth = self._navidrome_auth()              # sonst entstünde jedes Mal ein neues Token
            self._nd_password.set_text("")
            self._nd_password.set_property("placeholder-text", "(gespeichert)")
        values = deepcopy(self._values())                       # nichts teilen, was sich hier noch ändert
        if self._manager is not None:
            self._shortcuts_before = self._manager.snapshot()
        self._sources_box.applied()
        self._traktor_both, self._tk_before = self._tk_both, self._tk_choice()
        self._on_apply(values)
        self._values_before = self._values()
        self._on_group_toggled(None)                            # der Hinweis hat sich erledigt
        return True

    def _values(self):
        """Alle Werte des Fensters (Schlüssel der Einstellungen)."""
        managed = self._managed.get_active()
        folder = os.path.expanduser(self._folder.get_text().strip()) if managed else ""
        text = self._exceptions_text()
        values = {
            "theme": theme.THEME_KEYS[self._theme.get_selected()],
            "key_format": keys.FORMAT_KEYS[self._key_format.get_selected()],
            **self._waveform_values(),
            tips.SETTING: tips.MODE_KEYS[self._tooltips.get_selected()],
            firstrun.SETTING: [k for k, c in self._part_checks.items() if c.get_active()],
            "library_folder": folder, "copy_on_import": managed,
            "reorganize": self._reorganize.get_active(),
            "delete_files": DELETE_FILES[self._delete_files.get_selected()][0],
            "default_format": self._format_keys[self._formats.get_selected()],
            "save_covers": self._save_covers.get_active(),
            tagrules.CATALOG_SETTING: self._comment_catalog.get_active(),
            tagrules.LABEL_SETTING: self._grouping_label.get_active(),
            "text_scale": theme.TEXT_SCALES[self._text_scale.get_selected()],
            **({HIDDEN_SETTING: [k for k, c in self._source_checks.items() if not c.get_active()]}
               if self._source_checks else {}),
            autolists.GROUPS_SETTING: self._group_values(),
            autolists.LIMIT_SETTING: self._split_length.get_value_as_int(),
            "backup_keep": int(self._backup_keep.get_value()),
            player.DEVICE_SETTING: self._audio_choice(),
            player.LATENCY_SETTING: player.LATENCY_CHOICES[self._latency.get_selected()][0],
            "label_paper_rows": int(self._label_rows.get_value()),
            "label_paper_scale": self._label_scale.get_value(),
            "label_uniform": self._label_uniform.get_active(),
            "label_paper_color": self._label_color.get_active(),
            "export_copy": self._export_copy.get_active(),
            "export_sync": self._export_sync.get_active(),
            **self._sources_box.values(),
            "sync_itunes_added": self._it_added.get_active(),
            "sync_itunes_playlists": self._it_playlists.get_active(),
            "sync_rekordbox": self._dj_values("rekordbox", self._rb),
            syncdialog.XML_SETTING: os.path.expanduser(self._rb_xml.get_text().strip()),
            syncdialog.AUTO_SETTING: syncdialog.AUTO_MODES[self._rb_auto.get_selected()][0],
            "sync_traktor": self._dj_values("traktor", self._tk),
            syncdialog.TRAKTOR_XML_SETTING: os.path.expanduser(self._tk_xml.get_text().strip()),
            syncdialog.TRAKTOR_AUTO_SETTING: syncdialog.AUTO_MODES[self._tk_auto.get_selected()][0],
            syncdialog.ITUNES_XML_SETTING: os.path.expanduser(self._it_xml.get_text().strip()),
            syncdialog.ITUNES_AUTO_SETTING: syncdialog.AUTO_MODES[self._it_auto.get_selected()][0],
            "mp3_offset_ms": self._mp3_ms.get_value(),
            "mixxx_db": os.path.expanduser(self._mixxx_db.get_text().strip()),
            "net_folder": os.path.expanduser(self._net_folder.get_text().strip()),
            "net_audio": os.path.expanduser(self._net_audio.get_text().strip()),
            "net_device": self._net_device.get_text().strip(),
            syncdialog.MIXXX_AUTO_SETTING: syncdialog.mixxx_auto_value(
                syncdialog.AUTO_MODES[self._mixxx_auto.get_selected()][0]),
            purchases.SETTING: {key: os.path.expanduser(entry.get_text().strip())
                                for key, entry in self._purchase_entries.items()
                                if entry.get_text().strip()},
            importfolder.SETTING: os.path.expanduser(self._import_entry.get_text().strip()),
            importfolder.RULES_SETTING: self._import_rules,
            importfolder.CLEANUP_SETTING: self._import_cleanup.get_active(),
            purchases.AUTO_SETTING: self._purchase_auto.get_active(),
            recordings.SETTING: os.path.expanduser(self._recordings_entry.get_text().strip()),
            tidal.CLIENT_SETTING: self._tidal_client.get_text().strip(),
            tidal.REDIRECT_SETTING: self._tidal_redirect.get_text().strip(),
            **{name: row.get_active() for name, row in self._tidal_rows.items()},
            **self._navidrome_values(),
            "color_names": {key: entry.get_text().strip()
                            for key, entry in self._color_entries.items() if entry.get_text().strip()},
            "deck_autoplay": AUTOPLAY[self._autoplay.get_selected()][0],
            "deck_snap": self._snap.get_active(),
            "deck_analyze_key": self._analyze_key.get_active(),
            "deck_loop_beats": LOOP_SIZES[self._loop_sizes.get_selected()],
            "artist_exceptions": [line.strip() for line in text.splitlines() if line.strip()],
            expert.KEY: self._expert.active,
        }
        if managed:
            values.update(netdialog.audio_values(self._net_down, self._net_up))
        mixxx = {}
        self._mixxx_opts.store(mixxx)
        values.update(mixxx)
        values.update(self._traktor_values())
        return values
