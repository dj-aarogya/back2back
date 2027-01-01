"""Ansicht des Inventars (statt der Trackliste, wenn „Inventar“ oder ein Standort darunter
gewählt ist).

Eine Zeile je Album-Exemplar (siehe inventory.py), filterbar nach Standort, Format, Status und
Suchtext, sortierbar nach jeder Spalte, Mehrfachauswahl. Zeilen lassen sich auf einen Standort in
der Seitenleiste ziehen. Aktionen (Knöpfe, Rechtsklick, Doppelklick = Bearbeiten) gehen an main:
Bearbeiten, Abgeben, Standort, Exemplar hinzufügen, Tracks zeigen.
"""
import gi
gi.require_version("Gtk", "4.0")
from gi.repository import Gdk, Gio, GLib, GObject, Gtk

import inventory
import shortcuts
import tips
import coverinput
import covers
from coverstrip import CoverStrip, STRIP_WIDTH
from dnd import check_list, enable_header_drag, make_popover, popup_at, set_drag_card
from models import FORMAT_LABELS, FORMATS, STATUS_LABELS
from sourcelist import INVENTORY_DND_PREFIX

NEW_LOCATION = "\x01neu"               # Ziel von „Standort ▸ Neuer Standort …“

LOADING_FROM = 2000                    # ab so vielen Tracks erst den Ladehinweis zeigen, dann aufbauen
SETTING = "inventory_view"             # Einstellung: {"format", "status", "columns", "sort"}


def _money(value):
    return "" if value is None else f"{value:.2f}".replace(".", ",")


def _text(unit, name):
    value = unit.value(name)
    return "" if value is None else str(value)


# Spalten: (Schlüssel, Titel, Text, Sortierwert, anfangs sichtbar)
COLUMNS = [
    ("cover", "Cover", lambda u: "", lambda u: "", True),
    ("artist", "Interpret", lambda u: u.artist, lambda u: u.artist.casefold(), True),
    ("album", "Album", lambda u: u.title, lambda u: u.title.casefold(), True),
    ("format", "Format", lambda u: FORMAT_LABELS.get(u.format, u.format),
     lambda u: inventory._FORMAT_ORDER.get(u.format, 99), True),
    ("status", "Status", lambda u: STATUS_LABELS.get(u.status, u.status), lambda u: u.status, False),
    ("label", "Label", lambda u: _text(u, "label"), lambda u: _text(u, "label").casefold(), True),
    ("catalog_number", "Kat.-Nr.", lambda u: _text(u, "catalog_number"),
     lambda u: _text(u, "catalog_number").casefold(), True),
    ("date_released", "Erschienen", lambda u: _text(u, "date_released"),
     lambda u: _text(u, "date_released"), False),
    ("tracks", "Tracks", lambda u: str(len(u.tracks)), lambda u: len(u.tracks), True),
    ("date_purchased", "Kaufdatum", lambda u: _text(u, "date_purchased"),
     lambda u: _text(u, "date_purchased"), True),
    ("merchant", "Händler", lambda u: _text(u, "merchant"), lambda u: _text(u, "merchant").casefold(), True),
    ("price", "Preis", lambda u: _money(u.value("price")), lambda u: u.value("price") or 0, True),
    ("media_condition", "Medium", lambda u: _text(u, "media_condition"),
     lambda u: _text(u, "media_condition"), False),
    ("sleeve_condition", "Hülle", lambda u: _text(u, "sleeve_condition"),
     lambda u: _text(u, "sleeve_condition"), False),
    ("location", "Standort", lambda u: _text(u, "location"), lambda u: _text(u, "location").casefold(), True),
    ("sale_value", "Verkaufswert", lambda u: _money(u.value("sale_value")),
     lambda u: u.value("sale_value") or 0, False),
    ("date_gone", "Abgang", lambda u: _text(u, "date_gone"), lambda u: _text(u, "date_gone"), False),
    ("note", "Notiz", lambda u: _text(u, "note"), lambda u: _text(u, "note").casefold(), False),
]
RIGHT_ALIGNED = {"tracks", "price", "sale_value"}
# Anfangsbreiten in Pixeln (wie in der Track-Tabelle feste Breiten; nur „Album“ füllt den Rest)
WIDTHS = {"cover": STRIP_WIDTH, "artist": 180, "album": None, "format": 70, "status": 90, "label": 120,
          "catalog_number": 100, "date_released": 90, "tracks": 60, "date_purchased": 95,
          "merchant": 110, "price": 70, "media_condition": 70, "sleeve_condition": 70,
          "location": 130, "sale_value": 95, "date_gone": 95, "note": 160}
# Felder, deren Einträge an den Tracks auseinanderlaufen können (dann „*“ in der Zelle)
MIXED_FIELDS = {"label", "catalog_number", "date_released", "date_purchased", "merchant", "price",
                "media_condition", "sleeve_condition", "location", "sale_value", "date_gone", "note"}


class UnitItem(GObject.Object):
    def __init__(self, unit):
        super().__init__()
        self.unit = unit


def _compare(a, b):
    return (a > b) - (a < b)


class InventoryView(Gtk.Box):
    """settings: dict der Einstellungen (SETTING wird gelesen und geschrieben); on_settings():
    Einstellung geändert (speichern). Aktionen bekommen die markierten Units:
    on_edit(units), on_dispose(units), on_show(units), on_add(units, Format),
    on_locate(units, Standort; "" = keiner, NEW_LOCATION = neuen anlegen), on_labels(units),
    on_discogs(units, ansehen?), on_cover(units, "choose"|"paste"|"remove"), on_positions(units),
    on_drop(Exemplar unter dem Zeiger oder None, value) für hereingezogene Bilder und Dateien."""

    def __init__(self, settings, on_settings, on_edit, on_dispose, on_show, on_add, on_locate,
                 on_labels, on_discogs, on_cover, on_positions, on_drop):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self._settings, self._on_settings = settings, on_settings
        self._on_edit, self._on_dispose = on_edit, on_dispose
        self._on_show, self._on_add, self._on_locate = on_show, on_add, on_locate
        self._on_labels = on_labels
        self._on_discogs, self._on_cover, self._on_positions = on_discogs, on_cover, on_positions
        self._location = None                # None = alle, "" = ohne Standort, sonst Name
        self.drag_units = []                 # die gerade gezogenen Zeilen (für main)
        self._drag_text = ""
        state = settings.get(SETTING) if isinstance(settings.get(SETTING), dict) else {}
        self._fmt = state.get("format") if state.get("format") in dict(inventory.FORMAT_FILTERS) else "physical"
        self._status = state.get("status") if state.get("status") in dict(inventory.STATUS_FILTERS) else "owned"
        shown = state.get("columns")
        self._shown = set(shown) if isinstance(shown, list) else {k for k, *_r, vis in COLUMNS if vis}
        self._shown.update(("artist", "album"))
        if isinstance(state.get("order"), list) and "cover" not in state["order"]:
            state["order"].insert(0, "cover")            # Spalte kam erst später dazu: einmal zeigen
            self._shown.add("cover")

        # ---- Leiste: Filter, Suche, Spalten ----
        bar = Gtk.Box(spacing=6, margin_top=6, margin_bottom=6, margin_start=6, margin_end=6)
        self._heading = Gtk.Label(visible=False, margin_start=4, margin_end=6)
        self._heading.add_css_class("heading")
        bar.append(self._heading)
        self._fmt_drop = Gtk.DropDown.new_from_strings([t for _k, t in inventory.FORMAT_FILTERS])
        self._fmt_drop.set_selected([k for k, _t in inventory.FORMAT_FILTERS].index(self._fmt))
        self._fmt_drop.set_tooltip_text("Format")
        self._status_drop = Gtk.DropDown.new_from_strings([t for _k, t in inventory.STATUS_FILTERS])
        self._status_drop.set_selected([k for k, _t in inventory.STATUS_FILTERS].index(self._status))
        self._status_drop.set_tooltip_text("Status")
        self.search = Gtk.SearchEntry(hexpand=True,
                                      placeholder_text=f"Suchen: Interpret, Album, Label, Kat.-Nr., Händler, Standort … ({shortcuts.pretty(shortcuts.primary('f'))})")
        for widget in (self._fmt_drop, self._status_drop, self.search):
            bar.append(widget)
        self._fmt_drop.connect("notify::selected", self._on_filter_changed)
        self._status_drop.connect("notify::selected", self._on_filter_changed)
        self.search.connect("search-changed", lambda *_a: self._refill())

        # ---- Tabelle ----
        # Gefiltert und sortiert wird in Python (_refill), die Tabelle bekommt nur das Ergebnis: Über
        # Gtk.FilterListModel und SortListModel fragte GTK jede Zeile und jeden Vergleich einzeln in
        # Python ab, und jede Änderung baute die Tabelle neu auf (Sekunden bei großen Mediatheken)
        self._items = []                     # alle Exemplare (UnitItem) in der Grundreihenfolge
        self._sort_keys = {key: sort_key for key, _t, _x, sort_key, _v in COLUMNS}
        self._load_id = 0                    # verzögerter Aufbau (load) steht aus
        self._scroll_goal = None             # Zeile, zu der noch gescrollt wird (_scroll_later)
        self._reveal = None                  # danach diese Tracks zeigen (reveal_tracks)
        self._store = Gio.ListStore(item_type=UnitItem)
        self.view = Gtk.ColumnView(show_column_separators=True, show_row_separators=False,
                                   reorderable=True, hexpand=True, vexpand=True)
        self.view.add_css_class("data-table")
        self.selection = Gtk.MultiSelection(model=self._store)
        self.view.set_model(self.selection)
        self._bound = {}                     # (Zelle, Spalte) -> Text der Spalte; nur was gerade angelegt ist
        self._columns = {}
        for key, title, text, sort_key, _vis in COLUMNS:
            factory = Gtk.SignalListItemFactory()
            factory.connect("setup", self._setup_cell, key, text)
            factory.connect("bind", self._bind_cell, key, text)
            factory.connect("unbind", lambda _f, list_item, key=key: self._bound.pop((list_item, key), None))
            column = Gtk.ColumnViewColumn(title=title, factory=factory, resizable=True,
                                          visible=key in self._shown)
            # nur für Klick und Pfeil im Spaltenkopf, sortiert wird in _refill
            if key != "cover":
                column.set_sorter(Gtk.CustomSorter.new(
                    lambda a, b, _d, f=sort_key: _compare(f(a.unit), f(b.unit))))
            self._columns[key] = column
            self.view.append_column(column)
        self._arrange(state)
        for column in self._columns.values():
            column.connect("notify::fixed-width", lambda *_a: self._save_state())
            column.connect("notify::expand", lambda *_a: self._save_state())
        self.view.get_columns().connect("items-changed", lambda *_a: self._save_state())
        self.view.connect("activate", lambda *_a: self._act(self._on_edit))
        self.selection.connect("selection-changed", lambda *_a: self._update_footer())
        enable_header_drag(self.view, self._columns["album"])
        drag = Gtk.DragSource(actions=Gdk.DragAction.COPY)       # einmal je Tabelle statt je Zelle
        drag.set_button(Gdk.BUTTON_PRIMARY)
        drag.connect("prepare", self._on_drag_prepare)
        drag.connect("drag-begin", lambda _s, d: set_drag_card(d, self._drag_text, "media-optical-symbolic"))
        self.view.add_controller(drag)
        self._scroller = scroller = Gtk.ScrolledWindow(child=self.view, vexpand=True)
        self._empty = Gtk.Label(label="Keine Exemplare zu diesen Filtern.", vexpand=True, visible=False)
        self._empty.add_css_class("dim-label")
        self._loading = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, vexpand=True,
                                valign=Gtk.Align.CENTER, visible=False)
        self._loading.append(Gtk.Image(icon_name="content-loading-symbolic", pixel_size=32))
        self._loading.append(Gtk.Label(label="Exemplare werden geladen …", css_classes=["heading"]))
        sort = state.get("sort")
        if isinstance(sort, list) and len(sort) == 2 and sort[0] in self._columns:
            self.view.sort_by_column(self._columns[sort[0]],
                                     Gtk.SortType.DESCENDING if sort[1] else Gtk.SortType.ASCENDING)
        self.view.get_sorter().connect("changed", lambda *_a: (self._refill(), self._save_state()))

        # ---- Fußzeile: Summen und Knöpfe ----
        footer = Gtk.Box(spacing=8, margin_top=6, margin_bottom=6, margin_start=8, margin_end=8)
        self._summary = Gtk.Label(xalign=0, hexpand=True, ellipsize=3)
        self._summary.add_css_class("dim-label")
        footer.append(self._summary)
        add_menu = Gio.Menu()
        for fmt, label in FORMATS:
            add_menu.append(label, f"inv.add::{fmt}")
        self._add_button = Gtk.MenuButton(label="Exemplar hinzufügen", menu_model=add_menu,
                                          tooltip_text="Den Tracks der markierten Zeilen je ein neues Exemplar geben")
        self._location_menus = [Gio.Menu(), Gio.Menu()]      # Knopf und Kontextmenü (set_locations)
        self._location_button = Gtk.MenuButton(
            label="Standort", menu_model=self._location_menus[0],
            tooltip_text="Markierte Exemplare an einen Standort legen (Stapel, Kiste, Regal …); "
                         "oder Zeilen auf einen Standort in der Seitenleiste ziehen")
        buttons = [("Tracks zeigen", "inv.show", "Die Tracks der markierten Zeilen in der Mediathek zeigen"),
                   ("Bearbeiten …", "inv.edit", "Felder der markierten Exemplare an allen ihren Tracks ändern"),
                   ("Abgeben …", "inv.dispose", "Als verkauft, verschenkt, verloren … markieren")]
        footer.append(self._add_button)
        footer.append(self._location_button)
        for label, action, tip in buttons:
            footer.append(Gtk.Button(label=label, action_name=action, tooltip_text=tip))

        self.append(bar)
        self.append(Gtk.Separator(css_classes=["b2b-line"]))
        self.append(scroller)
        self.append(self._empty)
        self.append(self._loading)
        self.append(Gtk.Separator(css_classes=["b2b-line"]))
        self.append(footer)

        self._setup_actions(on_drop)
        self._setup_column_menu()
        self._update_footer()

    # ---------- Aktionen und Menüs ----------
    def _setup_actions(self, on_drop):
        group = Gio.SimpleActionGroup()
        self._actions = {}
        for name, callback in (("edit", self._on_edit), ("dispose", self._on_dispose),
                               ("show", self._on_show), ("labels", self._on_labels),
                               ("discogs", lambda units: self._on_discogs(units, True)),
                               ("discogs-link", lambda units: self._on_discogs(units, False)),
                               ("positions", self._on_positions),
                               ("cover", lambda units: self._on_cover(units, "choose")),
                               ("cover-paste", lambda units: self._on_cover(units, "paste")),
                               ("cover-folder", lambda units: self._on_cover(units, "folder")),
                               ("cover-remove", lambda units: self._on_cover(units, "remove"))):
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", lambda _a, _p, cb=callback: self._act(cb))
            group.add_action(action)
            self._actions[name] = action
        add = Gio.SimpleAction.new("add", GLib.VariantType.new("s"))
        add.connect("activate", lambda _a, p: self._act(lambda units: self._on_add(units, p.get_string())))
        group.add_action(add)
        self._actions["add"] = add
        locate = Gio.SimpleAction.new("locate", GLib.VariantType.new("s"))
        locate.connect("activate", lambda _a, p: self._act(lambda units: self._on_locate(units, p.get_string())))
        group.add_action(locate)
        self._actions["locate"] = locate
        self.insert_action_group("inv", group)

        menu = Gio.Menu()
        first = Gio.Menu()
        first.append("Bearbeiten …", "inv.edit")
        first.append("Abgeben …", "inv.dispose")
        menu.append_section(None, first)
        second = Gio.Menu()
        add_menu = Gio.Menu()
        for fmt, label in FORMATS:
            add_menu.append(label, f"inv.add::{fmt}")
        second.append_submenu("Standort", self._location_menus[1])
        second.append_submenu("Exemplar hinzufügen", add_menu)
        second.append("Tracks zeigen", "inv.show")
        menu.append_section(None, second)
        images = Gio.Menu()
        images.append("Cover wählen …", "inv.cover")
        images.append("Cover einfügen", "inv.cover-paste")
        images.append("Cover als cover.png in den Ordner", "inv.cover-folder")
        images.append("Cover entfernen", "inv.cover-remove")
        menu.append_section(None, images)
        online = Gio.Menu()
        online.append("Auf Discogs ansehen", "inv.discogs")
        online.append("Discogs-Ausgabe zuordnen …", "inv.discogs-link")
        online.append("Positionen eintragen …", "inv.positions")
        menu.append_section(None, online)
        third = Gio.Menu()
        third.append("Etiketten drucken …", "inv.labels")
        menu.append_section(None, third)
        self._popover = make_popover(self.view, menu)
        click = Gtk.GestureClick(button=3)
        click.connect("pressed", self._on_right_click)
        self.view.add_controller(click)

        def unit_at(x, y):
            """Zeile unter dem Zeiger markieren (zeigt, wohin das Bild kommt) und ihr Exemplar liefern."""
            list_item = self._row_at(x, y)
            if list_item is None:
                return None
            if self.selection.get_selection().get_size() != 1 or not self.selection.is_selected(list_item.get_position()):
                self.selection.select_item(list_item.get_position(), True)
            return list_item.get_item().unit
        coverinput.add_drop(self.view, lambda value, x, y: on_drop(unit_at(x, y), value), unit_at)
        coverinput.add_paste_key(self.view, shortcuts.primary("v"),
                                 lambda: self._act(lambda units: self._on_cover(units, "paste")))

    def set_locations(self, names):
        """Die Standorte für die Menüs „Standort ▸“."""
        for menu in self._location_menus:
            menu.remove_all()
            places = Gio.Menu()
            for name in names:
                item = Gio.MenuItem.new(name, None)
                item.set_action_and_target_value("inv.locate", GLib.Variant.new_string(name))
                places.append_item(item)
            menu.append_section(None, places)
            other = Gio.Menu()
            item = Gio.MenuItem.new("Neuer Standort …", None)
            item.set_action_and_target_value("inv.locate", GLib.Variant.new_string(NEW_LOCATION))
            other.append_item(item)
            item = Gio.MenuItem.new("Ohne Standort", None)
            item.set_action_and_target_value("inv.locate", GLib.Variant.new_string(""))
            other.append_item(item)
            menu.append_section(None, other)

    def set_location(self, location):
        """Nur Exemplare an diesem Standort zeigen (None = alle, "" = ohne Standort)."""
        if location == self._location:
            return
        self._location = location
        self._heading.set_label(location or "Ohne Standort")
        self._heading.set_visible(location is not None)
        self.selection.unselect_all()
        self._refill()

    def shutdown(self):
        self._cancel_load()
        for popover in (self._popover, self._column_popover):
            popover.popdown()
            popover.unparent()

    def _row_at(self, x, y):
        """Das list_item der Zelle unter dem Punkt (Koordinaten der Tabelle), sonst None."""
        widget = self.view.pick(x, y, Gtk.PickFlags.DEFAULT)
        while widget is not None and widget is not self.view:
            for cell in (widget, widget.get_first_child()):      # Rand der Zelle: deren Kind trägt es
                list_item = getattr(cell, "_inv_list_item", None)
                if list_item is not None and list_item.get_item() is not None:
                    return list_item
            widget = widget.get_parent()
        return None

    def _on_right_click(self, gesture, _n, x, y):
        list_item = self._row_at(x, y)
        if list_item is not None and not self.selection.is_selected(list_item.get_position()):
            self.selection.select_item(list_item.get_position(), True)
        units = self.selected_units()
        if not units:
            return
        self._actions["discogs"].set_enabled(any(u.value("discogs_id") for u in units))
        self._actions["cover-paste"].set_enabled(coverinput.can_paste(self))
        self._actions["cover-folder"].set_enabled(
            len(units) == 1 and any(t.path for t in units[0].tracks)
            and any(kind == "file" for kind, _path in covers.unit_sources(units[0])))
        self._actions["cover-remove"].set_enabled(any(u.value("cover") for u in units))
        for name in ("discogs-link", "positions"):
            self._actions[name].set_enabled(len(units) == 1 and units[0].format != "file")
        gesture.set_state(Gtk.EventSequenceState.CLAIMED)
        rect = Gdk.Rectangle()
        rect.x, rect.y, rect.width, rect.height = int(x), int(y), 1, 1
        popup_at(self._popover, rect)

    def edit_selected(self):
        self._act(self._on_edit)

    def _act(self, callback):
        units = self.selected_units()
        if units:
            callback(units)

    # ---------- Spalten ein-/ausblenden (wie in der Track-Tabelle) ----------
    def _setup_column_menu(self):
        """Popover mit einem Haken je Spalte; Rechtsklick auf die Kopfzeile oder Strg+J öffnet es."""
        self._column_checks = {}
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2,
                      margin_top=8, margin_bottom=8, margin_start=8, margin_end=8)
        box.append(Gtk.Label(label="Spalten", xalign=0, margin_bottom=4, css_classes=["heading"]))
        for key, title, *_rest in COLUMNS:
            if key in ("artist", "album"):
                continue
            check = Gtk.CheckButton(label=title, active=key in self._shown)
            check.connect("toggled", lambda c, key=key: self.set_column_visible(key, c.get_active()))
            self._column_checks[key] = check
        self._column_list = check_list(list(self._column_checks.values()), columns=2)
        box.append(self._column_list)
        show_all = Gtk.Button(label="Alle einblenden")
        show_all.connect("clicked", lambda _b: [c.set_active(True) for c in self._column_checks.values()])
        done = Gtk.Button(label="Fertig", css_classes=["suggested-action"])
        buttons = Gtk.Box(spacing=8, margin_top=8, homogeneous=True)
        buttons.append(show_all)
        buttons.append(done)
        box.append(buttons)
        self._column_popover = Gtk.Popover(child=box, has_arrow=False, halign=Gtk.Align.START)
        self._column_popover.set_parent(self.view)
        done.connect("clicked", lambda _b: self._column_popover.popdown())

        click = Gtk.GestureClick(button=3)
        click.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        click.connect("pressed", self._on_header_right_click)
        self.view.add_controller(click)
        shortcut = Gtk.ShortcutController(scope=Gtk.ShortcutScope.GLOBAL)
        shortcut.add_shortcut(Gtk.Shortcut.new(
            Gtk.ShortcutTrigger.parse_string(shortcuts.primary("j")),
            Gtk.CallbackAction.new(lambda *_a: self.get_mapped() and (self.popup_column_menu(40, 30) or True))))
        shortcut.add_shortcut(Gtk.Shortcut.new(
            Gtk.ShortcutTrigger.parse_string(shortcuts.primary("f")),
            Gtk.CallbackAction.new(lambda *_a: self.get_mapped() and (self.search.grab_focus() or True))))
        self.add_controller(shortcut)

    def set_column_visible(self, key, visible):
        self._columns[key].set_visible(visible)
        (self._shown.add if visible else self._shown.discard)(key)
        check = self._column_checks.get(key)
        if check is not None and check.get_active() != visible:
            check.set_active(visible)
        self._save_state()

    def _on_header_right_click(self, gesture, _n, x, y):
        """Rechtsklick auf die Kopfzeile der Tabelle öffnet das Spaltenmenü."""
        header = self.view.get_first_child()
        while header is not None and isinstance(header, Gtk.ListView):
            header = header.get_next_sibling()
        if header is None:
            return
        ok, bounds = header.compute_bounds(self.view)
        if not ok or not bounds.origin.y <= y <= bounds.origin.y + bounds.size.height:
            return
        gesture.set_state(Gtk.EventSequenceState.CLAIMED)
        self.popup_column_menu(x, y)

    def popup_column_menu(self, x, y):
        rect = Gdk.Rectangle()
        rect.x, rect.y, rect.width, rect.height = int(x), int(y), 1, 1
        popup_at(self._column_popover, rect, self._column_list)

    def _on_filter_changed(self, *_a):
        self._fmt = inventory.FORMAT_FILTERS[self._fmt_drop.get_selected()][0]
        self._status = inventory.STATUS_FILTERS[self._status_drop.get_selected()][0]
        self._refill()
        self._save_state()

    def _arrange(self, state):
        """Breiten und Reihenfolge der Spalten; was in state fehlt, wie in der Grundeinstellung."""
        widths = state.get("widths") if isinstance(state.get("widths"), dict) else {}
        for key, column in self._columns.items():
            width = widths.get(key)
            width = width if isinstance(width, int) and width > 20 else WIDTHS.get(key)
            column.set_fixed_width(width or -1)
        # füllt den Rest (siehe dnd.enable_header_drag)
        album = self._columns["album"]
        album.set_expand(state.get("expand") is not False or album.get_fixed_width() <= 0)
        order = state.get("order")
        wanted = [k for k in order if k in self._columns] if isinstance(order, list) else []
        wanted += [k for k in self._columns if k not in wanted]          # neue Spalten hinten
        for index, key in enumerate(wanted):
            self.view.remove_column(self._columns[key])
            self.view.insert_column(index, self._columns[key])

    def apply_state(self, state):
        """Stellt einen gespeicherten Zustand (siehe _save_state) im laufenden Programm her; None = Vorgabe."""
        state = state if isinstance(state, dict) else {}
        shown = state.get("columns") if isinstance(state.get("columns"), list) else [k for k, *_r, vis in COLUMNS if vis]
        for key in self._columns:
            self.set_column_visible(key, key in shown or key in ("artist", "album"))
        self._arrange(state)
        for drop, known, wanted, default in (
                (self._fmt_drop, inventory.FORMAT_FILTERS, state.get("format"), "physical"),
                (self._status_drop, inventory.STATUS_FILTERS, state.get("status"), "owned")):
            keys = [k for k, _t in known]
            drop.set_selected(keys.index(wanted if wanted in keys else default))
        sort = state.get("sort")
        column = self._columns.get(sort[0]) if isinstance(sort, list) and len(sort) == 2 else None
        self.view.sort_by_column(column, Gtk.SortType.DESCENDING if column and sort[1] else Gtk.SortType.ASCENDING)
        self._save_state()

    def _save_state(self):
        sorter = self.view.get_sorter()
        column = sorter.get_primary_sort_column()
        key = next((k for k, c in self._columns.items() if c is column), None)
        sort = [key, sorter.get_primary_sort_order() == Gtk.SortType.DESCENDING] if key else None
        keys = {c: k for k, c in self._columns.items()}
        columns = self.view.get_columns()
        order = [keys[columns.get_item(i)] for i in range(columns.get_n_items())
                 if columns.get_item(i) in keys]
        widths = {k: c.get_fixed_width() for k, c in self._columns.items() if c.get_fixed_width() > 0}
        self._settings[SETTING] = {"format": self._fmt, "status": self._status,
                                   "columns": sorted(self._shown), "sort": sort,
                                   "order": order, "widths": widths,
                                   "expand": self._columns["album"].get_expand()}
        self._on_settings()

    # ---------- Zellen ----------
    def _setup_cell(self, _factory, list_item, key, text):
        if key == "cover":
            strip = CoverStrip()
            strip._inv_list_item = list_item
            list_item.set_child(strip)
            return
        # Gtk.Inscription statt Gtk.Label: vermisst den Text nicht (wie in der Track-Tabelle)
        label = Gtk.Inscription(xalign=1 if key in RIGHT_ALIGNED else 0, hexpand=True,
                                text_overflow=Gtk.InscriptionOverflow.ELLIPSIZE_END)
        label._inv_list_item = list_item
        label.set_has_tooltip(True)
        label.connect("query-tooltip", self._on_cell_tooltip, list_item, key, text)
        list_item.set_child(label)

    def _on_drag_prepare(self, _source, x, y):
        list_item = self._row_at(x, y)
        if list_item is None:
            return None
        item = list_item.get_item()
        if self.selection.is_selected(list_item.get_position()):
            self.drag_units = self.selected_units()
        else:
            self.drag_units = [item.unit]
        n = len(self.drag_units)
        self._drag_text = (f"{item.unit.artist} – {item.unit.title}" if n == 1
                           else f"{n} Album-Exemplare")
        return Gdk.ContentProvider.new_for_value(
            GObject.Value(GObject.TYPE_STRING, f"{INVENTORY_DND_PREFIX}{n}"))

    def reveal_tracks(self, tracks):
        """Die Album-Exemplare der Tracks markieren (alle, die zu den Filtern passen; passt
        keins, werden Format und Status auf „Alle“ gestellt) und zum ersten scrollen. Wird die
        Liste gerade geladen (load), danach."""
        if self._load_id:
            self._reveal = list(tracks)
            return
        ids = {id(t) for t in tracks}

        def select():
            found = [pos for pos, unit in enumerate(self.visible_units())
                     if any(id(t) in ids for t in unit.tracks)]
            self.selection.unselect_all()
            for pos in found:
                self.selection.select_item(pos, False)
            if found:
                self._scroll_later(self._store.get_item(found[0]))
            return found

        if self.search.get_text():
            self.search.set_text("")
            self._refill()                                       # das Signal der Suche kommt verzögert
        if not select():
            self._fmt_drop.set_selected(len(inventory.FORMAT_FILTERS) - 1)
            self._status_drop.set_selected(len(inventory.STATUS_FILTERS) - 1)
            select()

    def _scroll_later(self, item):
        """Zur Zeile scrollen, sobald die Tabelle angeordnet und gezeichnet ist. Direkt nach dem
        ersten Füllen verrechnet sich GTK dabei: Die Tabelle zeigte dann nur eine Zeile, bis man
        scrollte oder die Ansicht wechselte."""
        self._scroll_goal = item
        frames = [0]

        def tick(_view, _clock):
            if self._scroll_goal is not item:                    # inzwischen ein anderes Ziel
                return GLib.SOURCE_REMOVE
            frames[0] += 1
            if frames[0] < 3 or self.view.get_height() <= 0:
                return GLib.SOURCE_CONTINUE
            self._scroll_goal = None
            found, pos = self._store.find(item)
            if found:
                self.view.scroll_to(pos, None, Gtk.ListScrollFlags.FOCUS, None)
            return GLib.SOURCE_REMOVE

        self.view.add_tick_callback(tick)

    def _bind_cell(self, _factory, list_item, key, text):
        self._bound[list_item, key] = text
        self._show_cell(list_item, key, text)

    @staticmethod
    def _show_cell(list_item, key, text):
        unit = list_item.get_item().unit
        if key == "cover":
            list_item.get_child().show_sources(covers.unit_sources(unit))
            return
        mixed = key in MIXED_FIELDS and unit.mixed(key)
        list_item.get_child().set_text(text(unit) + (" *" if mixed else ""))

    @staticmethod
    def _on_cell_tooltip(label, _x, _y, _keyboard, tooltip, list_item, key, text):
        """Tooltip erst, wenn er gebraucht wird: ihn beim Füllen je Zelle zu setzen, kostete den
        größten Teil der Ladezeit."""
        item = list_item.get_item()
        if item is None or tips.mode() == "off":
            return False
        unit = item.unit
        if key in MIXED_FIELDS and unit.mixed(key):
            tip = "Die Exemplar-Einträge an den Tracks unterscheiden sich"
        elif key == "tracks":
            tip = "\n".join(f"{t.artist} – {t.title}" for t in unit.tracks)
        else:
            tip = text(unit)
            if len(tip) <= 20:
                return False
        tooltip.set_text(tip)
        return True

    # ---------- Inhalt ----------
    def _refill(self):
        """Tabelle aus _items neu füllen (Filter, Sortierstufen der Spaltenköpfe); was markiert war
        und noch zu sehen ist, bleibt markiert."""
        if self._load_id:                                        # load() füllt sie gleich
            return
        items = [item for item in self._items if self._match(item)]
        sorter = self.view.get_sorter()
        names = {column: key for key, column in self._columns.items()}
        for i in reversed(range(sorter.get_n_sort_columns())):   # stabil: primäre Stufe zuletzt
            column, order = sorter.get_nth_sort_column(i)
            sort_key = self._sort_keys.get(names.get(column))
            if sort_key is not None:
                items.sort(key=lambda item, f=sort_key: f(item.unit),
                           reverse=order == Gtk.SortType.DESCENDING)
        self._replace_rows(items)
        self._update_footer()

    def _replace_rows(self, items):
        """Tauscht nur den Bereich aus, in dem sich Zeilen geändert haben: Alles neu zu füllen, dauert bei großen
        Mediatheken Sekunden, und die Tabelle verliert dabei Fokus und Stelle."""
        old = list(self._store)
        most = min(len(old), len(items))
        start = next((i for i in range(most) if old[i] is not items[i]), most)
        end = next((i for i in range(most - start) if old[-1 - i] is not items[-1 - i]), most - start)
        if start == len(old) == len(items):
            return
        selected = {id(old[p]) for p in self._selected_positions()}
        root = self.get_root()
        focus = root.get_focus() if root is not None else None
        focused = focus is not None and focus.is_ancestor(self.view)
        self._store.splice(start, len(old) - end - start, items[start:len(items) - end])
        again = [pos for pos in range(start, len(items) - end) if id(items[pos]) in selected]
        for pos in again:
            self.selection.select_item(pos, False)
        if again and focused:                                    # sonst landet der Fokus in der Seitenleiste
            self._scroll_later(items[again[0]])

    def load(self, get_tracks):
        """Beim Wechsel ins Inventar: get_tracks() liefert die Tracks. Bei einer großen Mediathek
        erscheint zuerst der Ladehinweis, aufgebaut wird direkt danach."""
        self._cancel_load()
        tracks = get_tracks()
        if len(tracks) < LOADING_FROM:
            self.show_tracks(tracks)
            return
        self._show_loading(True)

        def build():
            self._load_id = 0
            goal, self._reveal = self._reveal, None
            self._show_loading(False)
            self.show_tracks(get_tracks())
            if goal:
                self.reveal_tracks(goal)
            return GLib.SOURCE_REMOVE

        # Zeit zum Zeichnen des Hinweises lassen. Kein idle_add: das kommt unter Windows beim
        # Abspielen evtl. nicht dran (siehe audioengine.NOTIFY)
        self._load_id = GLib.timeout_add(60, build)

    def _cancel_load(self):
        if self._load_id:
            GLib.source_remove(self._load_id)
            self._load_id = 0
            self._show_loading(False)
        self._reveal = None

    def _show_loading(self, on):
        self._loading.set_visible(on)
        self._scroller.set_visible(not on)
        if on:
            self._empty.set_visible(False)
            self._summary.set_label("")

    def _match(self, item):
        if self._location is not None and not inventory.at_location(item.unit, self._location):
            return False
        return inventory.matches(item.unit, self._fmt, self._status, self.search.get_text())

    def show_tracks(self, tracks):
        """Auffrischen; Zeilen, deren Exemplare noch da sind, bleiben samt Auswahl und Stelle erhalten."""
        if self._load_id:
            return                                               # gleich lädt load() ohnehin alles
        known = {id(copy): item for item in self._items for copy in item.unit.copies}
        items, used = [], set()
        for unit in inventory.build_units(tracks):
            item = next((known[id(c)] for c in unit.copies if id(c) in known and id(known[id(c)]) not in used), None)
            if item is None:
                item = UnitItem(unit)
            used.add(id(item))
            items.append((item, unit))
        for item, unit in items:                                 # erst jetzt: known zählt auf die alten Exemplare
            item.unit = unit
        self._items = [item for item, _unit in items]
        self._refill()
        self.refresh_cells()

    def refresh_cells(self):
        """Die sichtbaren Zeilen neu beschriften, ohne die Tabelle anzufassen (auch nach neuen Bildern)."""
        for (list_item, key), text in list(self._bound.items()):
            if list_item.get_item() is not None:
                self._show_cell(list_item, key, text)

    def _selected_positions(self):
        bitset = self.selection.get_selection()
        return [bitset.get_nth(i) for i in range(bitset.get_size())]

    def selected_units(self):
        return [self._store.get_item(pos).unit for pos in self._selected_positions()]

    def visible_units(self):
        return [item.unit for item in self._store]

    def _update_footer(self):
        units = self.visible_units()
        count, price, sale = inventory.totals(units)
        text = f"{count} Album-Exemplar{'' if count == 1 else 'e'}"
        if price:
            text += f" · Kaufpreise {_money(price)} €"
        if sale:
            text += f" · Verkaufswerte {_money(sale)} €"
        selected = self.selected_units()
        if len(selected) > 1:
            text += f" · {len(selected)} markiert"
        self._summary.set_label(text)
        self._empty.set_visible(not units)
        self._scroller.set_visible(bool(units))
        if not hasattr(self, "_actions"):
            return
        for name in ("edit", "show", "add", "locate", "labels"):
            self._actions[name].set_enabled(bool(selected))
        self._add_button.set_sensitive(bool(selected))
        self._location_button.set_sensitive(bool(selected))
        owned = [u for u in selected if u.status == "owned"]
        self._actions["dispose"].set_enabled(bool(owned) and len(owned) == len(selected))
