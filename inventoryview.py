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
from dnd import make_popover, popup_at, set_drag_card
from models import FORMAT_LABELS, FORMATS, STATUS_LABELS
from sourcelist import INVENTORY_DND_PREFIX

NEW_LOCATION = "\x01neu"               # Ziel von „Standort ▸ Neuer Standort …“

SETTING = "inventory_view"             # Einstellung: {"format", "status", "columns", "sort"}


def _money(value):
    return "" if value is None else f"{value:.2f}".replace(".", ",")


def _text(unit, name):
    value = unit.value(name)
    return "" if value is None else str(value)


# Spalten: (Schlüssel, Titel, Text, Sortierwert, anfangs sichtbar)
COLUMNS = [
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
WIDTHS = {"artist": 180, "album": None, "format": 70, "status": 90, "label": 120,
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
    on_locate(units, Standort; "" = keiner, NEW_LOCATION = neuen anlegen), on_labels(units)."""

    def __init__(self, settings, on_settings, on_edit, on_dispose, on_show, on_add, on_locate,
                 on_labels):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self._settings, self._on_settings = settings, on_settings
        self._on_edit, self._on_dispose = on_edit, on_dispose
        self._on_show, self._on_add, self._on_locate = on_show, on_add, on_locate
        self._on_labels = on_labels
        self._location = None                # None = alle, "" = ohne Standort, sonst Name
        self.drag_units = []                 # die gerade gezogenen Zeilen (für main)
        self._drag_text = ""
        state = settings.get(SETTING) if isinstance(settings.get(SETTING), dict) else {}
        self._fmt = state.get("format") if state.get("format") in dict(inventory.FORMAT_FILTERS) else "physical"
        self._status = state.get("status") if state.get("status") in dict(inventory.STATUS_FILTERS) else "owned"
        shown = state.get("columns")
        self._shown = set(shown) if isinstance(shown, list) else {k for k, *_r, vis in COLUMNS if vis}
        self._shown.update(("artist", "album"))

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
        self.search.connect("search-changed", lambda *_a: self._filter.changed(Gtk.FilterChange.DIFFERENT))

        # ---- Tabelle ----
        self._store = Gio.ListStore(item_type=UnitItem)
        self._filter = Gtk.CustomFilter.new(self._match)
        filtered = Gtk.FilterListModel(model=self._store, filter=self._filter)
        self.view = Gtk.ColumnView(show_column_separators=True, show_row_separators=False,
                                   reorderable=True, hexpand=True, vexpand=True)
        self.view.add_css_class("data-table")
        self._sorted = Gtk.SortListModel(model=filtered, sorter=self.view.get_sorter())
        self.selection = Gtk.MultiSelection(model=self._sorted)
        self.view.set_model(self.selection)
        self._columns = {}
        widths = state.get("widths") if isinstance(state.get("widths"), dict) else {}
        for key, title, text, sort_key, _vis in COLUMNS:
            factory = Gtk.SignalListItemFactory()
            factory.connect("setup", self._setup_cell, key)
            factory.connect("bind", self._bind_cell, key, text)
            column = Gtk.ColumnViewColumn(title=title, factory=factory, resizable=True,
                                          visible=key in self._shown)
            width = widths.get(key)
            width = width if isinstance(width, int) and width > 20 else WIDTHS.get(key)
            if width:
                column.set_fixed_width(width)
            else:
                column.set_expand(True)
            column.set_sorter(Gtk.CustomSorter.new(
                lambda a, b, _d, f=sort_key: _compare(f(a.unit), f(b.unit))))
            self._columns[key] = column
            self.view.append_column(column)
        order = state.get("order")
        if isinstance(order, list):          # gespeicherte Reihenfolge, neue Spalten hinten
            wanted = [k for k in order if k in self._columns]
            wanted += [k for k in self._columns if k not in wanted]
            for index, key in enumerate(wanted):
                self.view.remove_column(self._columns[key])
                self.view.insert_column(index, self._columns[key])
        for column in self._columns.values():
            column.connect("notify::fixed-width", lambda *_a: self._save_state())
        self.view.get_columns().connect("items-changed", lambda *_a: self._save_state())
        self.view.connect("activate", lambda *_a: self._act(self._on_edit))
        self.selection.connect("selection-changed", lambda *_a: self._update_footer())
        self._sorted.connect("items-changed", lambda *_a: self._update_footer())
        self._scroller = scroller = Gtk.ScrolledWindow(child=self.view, vexpand=True)
        self._empty = Gtk.Label(label="Keine Exemplare zu diesen Filtern.", vexpand=True, visible=False)
        self._empty.add_css_class("dim-label")
        sort = state.get("sort")
        if isinstance(sort, list) and len(sort) == 2 and sort[0] in self._columns:
            self.view.sort_by_column(self._columns[sort[0]],
                                     Gtk.SortType.DESCENDING if sort[1] else Gtk.SortType.ASCENDING)
        self.view.get_sorter().connect("changed", lambda *_a: self._save_state())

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
            button = Gtk.Button(label=label, action_name=action, tooltip_text=tip)
            if action == "inv.dispose":
                button.add_css_class("suggested-action")
            footer.append(button)

        self.append(bar)
        self.append(Gtk.Separator(css_classes=["b2b-line"]))
        self.append(scroller)
        self.append(self._empty)
        self.append(Gtk.Separator(css_classes=["b2b-line"]))
        self.append(footer)

        self._setup_actions()
        self._setup_column_menu()
        self._update_footer()

    # ---------- Aktionen und Menüs ----------
    def _setup_actions(self):
        group = Gio.SimpleActionGroup()
        self._actions = {}
        for name, callback in (("edit", self._on_edit), ("dispose", self._on_dispose),
                               ("show", self._on_show), ("labels", self._on_labels)):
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
        third = Gio.Menu()
        third.append("Etiketten drucken …", "inv.labels")
        menu.append_section(None, third)
        self._popover = make_popover(self.view, menu)
        click = Gtk.GestureClick(button=3)
        click.connect("pressed", self._on_right_click)
        self.view.add_controller(click)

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
        self._filter.changed(Gtk.FilterChange.DIFFERENT)

    def shutdown(self):
        for popover in (self._popover, self._column_popover):
            popover.popdown()
            popover.unparent()

    def _on_right_click(self, gesture, _n, x, y):
        widget = self.view.pick(x, y, Gtk.PickFlags.DEFAULT)
        while widget is not None and widget is not self.view:
            list_item = getattr(widget, "_inv_list_item", None)
            if list_item is not None and list_item.get_item() is not None:
                pos = list_item.get_position()
                if not self.selection.is_selected(pos):
                    self.selection.select_item(pos, True)
                break
            widget = widget.get_parent()
        if not self.selected_units():
            return
        gesture.set_state(Gtk.EventSequenceState.CLAIMED)
        rect = Gdk.Rectangle()
        rect.x, rect.y, rect.width, rect.height = int(x), int(y), 1, 1
        popup_at(self._popover, rect)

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
            box.append(check)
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
        popup_at(self._column_popover, rect)

    def _on_filter_changed(self, *_a):
        self._fmt = inventory.FORMAT_FILTERS[self._fmt_drop.get_selected()][0]
        self._status = inventory.STATUS_FILTERS[self._status_drop.get_selected()][0]
        self._filter.changed(Gtk.FilterChange.DIFFERENT)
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
                                   "order": order, "widths": widths}
        self._on_settings()

    # ---------- Zellen ----------
    def _setup_cell(self, _factory, list_item, key):
        label = Gtk.Label(xalign=1 if key in RIGHT_ALIGNED else 0, ellipsize=3, hexpand=True)
        label._inv_list_item = list_item
        list_item.set_child(label)
        drag = Gtk.DragSource(actions=Gdk.DragAction.COPY)
        drag.set_button(Gdk.BUTTON_PRIMARY)
        drag.connect("prepare", self._on_drag_prepare, list_item)
        drag.connect("drag-begin", lambda _s, d: set_drag_card(d, self._drag_text, "media-optical-symbolic"))
        label.add_controller(drag)

    def _on_drag_prepare(self, _source, _x, _y, list_item):
        item = list_item.get_item()
        if item is None:
            return None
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
        keins, werden Format und Status auf „Alle“ gestellt) und zum ersten scrollen."""
        ids = {id(t) for t in tracks}

        def select():
            found = [pos for pos in range(self._sorted.get_n_items())
                     if any(id(t) in ids for t in self._sorted.get_item(pos).unit.tracks)]
            self.selection.unselect_all()
            for pos in found:
                self.selection.select_item(pos, False)
            if found:
                self.view.scroll_to(found[0], None, Gtk.ListScrollFlags.FOCUS, None)
            return found

        self.search.set_text("")
        self._filter.changed(Gtk.FilterChange.DIFFERENT)
        if not select():
            self._fmt_drop.set_selected(len(inventory.FORMAT_FILTERS) - 1)
            self._status_drop.set_selected(len(inventory.STATUS_FILTERS) - 1)
            select()

    def _bind_cell(self, _factory, list_item, key, text):
        unit = list_item.get_item().unit
        label = list_item.get_child()
        value = text(unit)
        if key in MIXED_FIELDS and unit.mixed(key):
            value += " *"
            label.set_tooltip_text("Die Exemplar-Einträge an den Tracks unterscheiden sich")
        elif key == "tracks":
            label.set_tooltip_text("\n".join(f"{t.artist} – {t.title}" for t in unit.tracks))
        else:
            label.set_tooltip_text(value if len(value) > 20 else None)
        label.set_label(value)

    # ---------- Inhalt ----------
    def _match(self, item):
        if self._location is not None and not inventory.at_location(item.unit, self._location):
            return False
        return inventory.matches(item.unit, self._fmt, self._status, self.search.get_text())

    def show_tracks(self, tracks):
        """Neu aufbauen; die Auswahl bleibt erhalten, soweit die Exemplare noch da sind."""
        selected = {id(c) for u in self.selected_units() for c in u.copies}
        units = inventory.build_units(tracks)
        self._store.splice(0, self._store.get_n_items(), [UnitItem(u) for u in units])
        if selected:
            self.selection.unselect_all()
            for pos in range(self._sorted.get_n_items()):
                if any(id(c) in selected for c in self._sorted.get_item(pos).unit.copies):
                    self.selection.select_item(pos, False)
        self._update_footer()

    def selected_units(self):
        bitset = self.selection.get_selection()
        return [self._sorted.get_item(bitset.get_nth(i)).unit for i in range(bitset.get_size())]

    def visible_units(self):
        return [self._sorted.get_item(i).unit for i in range(self._sorted.get_n_items())]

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
