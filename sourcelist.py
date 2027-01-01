import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Graphene", "1.0")
from gi.repository import Gtk, Gio, Gdk, GObject, GLib, Graphene, Pango

from autolists import GROUPED_SOURCES, GROUPINGS, GROUP_KEYS, SPLIT, THRESHOLD, time_nodes
from externalsync import IMPORT_FOLDERS, match_nodes
from dnd import DropIndicator, make_popover, popup_at, row_of, set_drag_card, text_drop_target

LIBRARY = "library"
PLAYLISTS = "playlists"
GONE = "gone"          # Source für verkaufte, verschenkte und verlorene Exemplare
SYNC = "sync"          # Source „Abgleich“: Playlists und Listen aus Rekordbox, iTunes, Mixxx
FAVORITES = "favorites"  # Source „Favoriten“: erscheint, sobald es welche gibt
TAGS = "tags"            # Source „Tags“: je Tag eine Liste
INVENTORY = "inventory"    # Source „Inventar“: alle Album-Exemplare, darunter die Standorte
TRACK_DND_PREFIX = "mediathek-tracks:"   # Präfix für Track-Drags aus der Tabelle
INVENTORY_DND_PREFIX = "inventar-exemplare:"   # Präfix für Drags aus dem Inventar (Zeilen)
NO_LOCATION = "Ohne Standort"            # letzte Liste unter „Inventar“

# Feste Sources: (key, Titel, Icon-Name)
SOURCES = [
    (LIBRARY,     "Mediathek", "folder-music-symbolic"),
    (FAVORITES,   "Favoriten", "starred-symbolic"),            # nur sichtbar, wenn nicht leer
    (TAGS,        "Tags",      "emoji-flags-symbolic"),        # nur sichtbar, wenn nicht leer
    ("vinyl",     "Vinyl",     "media-optical-symbolic"),
    ("file",      "File",      "audio-x-generic-symbolic"),
    ("cd",        "CD",        "media-optical-cd-audio-symbolic"),
    ("cassette",  "Tape",  "media-tape-symbolic"),
    (INVENTORY,   "Inventar",  "view-grid-symbolic"),
    (GONE,        "Abgegeben", "emblem-shared-symbolic"),
    (PLAYLISTS,   "Playlists", "view-list-symbolic"),
    (SYNC,        "Abgleich",  "emblem-synchronizing-symbolic"),   # nur sichtbar, wenn nicht leer
]

# Listen je Abgleich-Quelle (Stand des letzten Abgleichs): (Schlüssel, Titel; {} = Name der Quelle)
SYNC_LISTS = (("missing", "Fehlt in {}"), ("ambiguous", "Unklar zugeordnet"), ("lost", "Datei fehlt"),
              ("check", "Raster prüfen"))
SYNC_ICONS = {"ambiguous": "dialog-question-symbolic", "lost": "dialog-warning-symbolic", "check": "dialog-question-symbolic"}
# Einträge unter „Abgleich“ in dieser Reihenfolge; „Dateien“ prüft die Mediathek selbst
SYNC_FOLDERS = {"files": "Dateien", **IMPORT_FOLDERS}

SOURCE_LABELS = {key: title for key, title, _icon in SOURCES}
# Sources, die nur erscheinen, wenn sie etwas enthalten; die Mediathek lässt sich nicht ausblenden
AUTO_SOURCES = (FAVORITES, TAGS, SYNC)
ALWAYS_SHOWN = (LIBRARY,)
# Sources mit eigener Ansicht statt Trackliste (fehlen in Exporten und Abgleich-Auswahlen)
VIEW_SOURCES = (INVENTORY,)
ARROW_GAP = 8                          # Abstand zwischen Dreieck und Text, siehe dnd.CSS
ENTRY_INDENT = 8                       # Einträge beginnen bündig mit dem Text ihrer Source (Pixel)
HIDDEN_SETTING = "hidden_sources"      # Einstellung: von Hand ausgeblendete Sources
# Einstellung: von Hand ausgeblendete Listen der ersten Ebene, {Source: [Kennungen]} (siehe SourceList._hide_key)
HIDDEN_LISTS_SETTING = "hidden_lists"
LIST_SOURCES = (*GROUPED_SOURCES, TAGS)  # hier lassen sich einzelne Listen ausblenden

# Gruppen unter "Abgegeben": (Status des Exemplars, Titel)
GONE_GROUPS = (("sold", "Verkauft"), ("gifted", "Verschenkt"), ("lost", "Verloren"), ("other", "Andere"))

class Item(GObject.Object):
    """Ein Eintrag der Source-List.

    kind: "source"   feste Source (hat Kinder)
          "folder"   Playlist-Ordner (hat Kinder, vom Nutzer angelegt)
          "playlist" Playlist (track_ids = Referenzen auf Tracks)
          "group"    abgeleiteter Datumsordner (Jahr, Monat; hat Kinder)
          "entry"    abgeleitetes Blatt (Tag, "Ohne Datum" oder "Ohne Kaufdatum")
    """
    title = GObject.Property(type=str)
    icon = GObject.Property(type=str, default="")

    def __init__(self, title, icon="", key=None, kind="entry", track_ids=None):
        super().__init__(title=title, icon=icon or "")
        self.key = key                      # Key der zugehörigen Source
        self.kind = kind
        self.parent_item = None
        self.track_ids = list(track_ids or [])
        self.children = (Gio.ListStore(item_type=Item)
                         if kind in ("source", "folder", "group") else None)
        self._last_title = title
        # Nur die Anzeige: children ohne die ausgeblendeten Listen (None: zeigt children). Exporte und Abgleiche lesen
        # weiter children, dort bleibt jede Liste
        self.shown = None
        self.hide_key = ""                  # Kennung einer Liste, die sich ausblenden lässt

    def set_foldable(self):
        self.shown = Gio.ListStore(item_type=Item)

    @property
    def is_source(self):
        return self.kind == "source"

    @property
    def renamable(self):
        """Nur vom Nutzer angelegte Items lassen sich umbenennen, verschieben und löschen."""
        return self.kind in ("playlist", "folder")


def collect_ids(item):
    """Alle Track-IDs eines Items inkl. aller Nachfahren (ohne Duplikate, Reihenfolge bleibt)."""
    ids, seen = [], set()

    def walk(node):
        for tid in node.track_ids:
            if tid not in seen:
                seen.add(tid)
                ids.append(tid)
        if node.children is not None:
            for i in range(node.children.get_n_items()):
                walk(node.children.get_item(i))

    walk(item)
    return ids


def _items(store):
    return [store.get_item(i) for i in range(store.get_n_items())]


def _fill(store, wanted):
    """Bringt store auf den Stand wanted, ohne gemeinsame Einträge anzufassen (ihre Zeilen bleiben aufgeklappt).
    Die Reihenfolge der gemeinsamen Einträge ist in beiden gleich."""
    keep = set(wanted)
    for i in reversed(range(store.get_n_items())):
        if store.get_item(i) not in keep:
            store.remove(i)
    there, new = set(_items(store)), []
    for pos, item in enumerate(wanted + [None]):
        if item is not None and item not in there:
            new.append(item)
        elif new:
            store.splice(pos - len(new), 0, new)
            new = []


def is_import_item(item):
    """True für alles unter der Source „Abgleich“ (Einträge der Quellen, ihre Playlists und
    Listen). Dort wird nichts abgelegt: der nächste Abgleich würde es ohnehin überschreiben."""
    node = item
    while node.parent_item is not None:
        node = node.parent_item
    return node is not item and node.is_source and node.key == SYNC


def is_import_root(item):
    """True nur für den Eintrag einer Abgleich-Quelle selbst („Abgleich → Rekordbox“)."""
    parent = item.parent_item
    return parent is not None and parent.is_source and parent.key == SYNC


def is_inside(node, ancestor):
    """True, wenn node gleich ancestor ist oder darunter liegt."""
    while node is not None:
        if node is ancestor:
            return True
        node = node.parent_item
    return False


class SourceList(Gtk.ListView):
    __gsignals__ = {
        "item-selected":     (GObject.SignalFlags.RUN_FIRST, None, (object,)),
        "item-renamed":      (GObject.SignalFlags.RUN_FIRST, None, (object, str)),
        "item-removed":      (GObject.SignalFlags.RUN_FIRST, None, (object,)),
        # Tracks wurden per Drag & Drop in eine Playlist gelegt
        "playlist-changed":  (GObject.SignalFlags.RUN_FIRST, None, (object,)),
        # Struktur der Playlists hat sich geändert (neu, verschoben)
        "structure-changed": (GObject.SignalFlags.RUN_FIRST, None, ()),
        "hidden-changed":    (GObject.SignalFlags.RUN_FIRST, None, ()),   # Source ausgeblendet
        "hidden-lists-changed": (GObject.SignalFlags.RUN_FIRST, None, ()),   # einzelne Listen aus- oder eingeblendet
        "editing-changed":   (GObject.SignalFlags.RUN_FIRST, None, ()),   # „Einträge auswählen“ an oder aus
        # „Unterteilen nach“ im Kontextmenü: (Source, Unterteilungen)
        "groups-requested":  (GObject.SignalFlags.RUN_FIRST, None, (str, object)),
        # Rechtsklick auf eine Liste unter „Tags“: ("rename" oder "remove", Tag)
        "tag-requested":     (GObject.SignalFlags.RUN_FIRST, None, (str, str)),
        # Standort unter „Inventar“: (Aktion new/rename/remove, Name; bei new leer)
        "location-requested": (GObject.SignalFlags.RUN_FIRST, None, (str, str)),
        # Zeilen aus dem Inventar auf einen Standort gezogen (Name; "" = Ohne Standort)
        "location-dropped":  (GObject.SignalFlags.RUN_FIRST, None, (str,)),
    }

    def __init__(self, sources=SOURCES):
        super().__init__()
        self._bound = {}       # list_item -> (bindings, row, handler_id, editable)
        self._editors = {}     # item -> EditableLabel
        self._ctx_item = None  # Ziel des Kontextmenüs
        self._drag_item = None     # gerade gezogene Playlist/Ordner
        self._indicator = DropIndicator()
        self._quiet = False    # unterdrückt item-selected (beim Neuaufbau der Datumsgruppen)

        self.root = Gio.ListStore(item_type=Item)
        self.sources = {}
        self._order = [key for key, _t, _i in sources]
        self._hidden = set()                 # von Hand ausgeblendet (set_hidden_sources)
        self._setting_check = False
        self.editing = False                 # Modus „Einträge auswählen“ (set_editing)
        self._hidden_lists = {}              # von Hand ausgeblendete Listen (set_hidden_lists)
        self._has_favorites = False          # auch ohne Unterteilung (und damit ohne Einträge) zeigen
        self._groups_of = lambda _key: ()    # Source -> ihre Unterteilungen (für das Kontextmenü)
        self._batch = False                  # während rebuild_groups: Sichtbarkeit erst am Ende
        for key, title, icon in sources:
            src = Item(title, icon, key=key, kind="source")
            if key in LIST_SOURCES:
                src.set_foldable()
            if key not in AUTO_SOURCES:      # erscheinen erst, wenn sie etwas enthalten
                self.root.append(src)
            self.sources[key] = src
        for key in AUTO_SOURCES:
            if key in self.sources:
                self.sources[key].children.connect("items-changed",
                                                   lambda *_a: self._batch or self._update_visible())
        # Rechtsklick irgendwo in einer Zeile (auch auf ihrem Rand): schon in der Capture-Phase,
        # sonst nimmt das Zeilen-Widget der Liste den Klick am Rand für sich
        list_click = Gtk.GestureClick(button=3)
        list_click.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        list_click.connect("pressed", self._on_list_right_click)
        self.add_controller(list_click)

        # Pfeil rechts klappt den markierten Eintrag auf, links zu (bzw. springt zum Elternknoten)
        keys = Gtk.EventControllerKey()
        keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", self._on_key)
        self.add_controller(keys)

        self.tree = Gtk.TreeListModel.new(
            self.root, False, False,         # passthrough=False, autoexpand=False
            lambda item: item.children if item.shown is None else item.shown,      # None bei Playlists/Blättern -> keine Kinder
        )
        # Nur die Sources aufklappen (rückwärts, damit sich Positionen nicht verschieben)
        for pos in reversed(range(self.tree.get_n_items())):
            self.tree.get_row(pos).set_expanded(True)

        self.selection = Gtk.SingleSelection(model=self.tree)
        self.selection.set_autoselect(False)
        self.selection.set_can_unselect(True)
        self.selection.connect("notify::selected-item", self._on_selected)

        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", self._on_setup)
        factory.connect("bind", self._on_bind)
        factory.connect("unbind", self._on_unbind)

        self.set_model(self.selection)
        self.set_factory(factory)
        self.add_css_class("navigation-sidebar")

        self._setup_context_menu()

    def _on_key(self, _controller, keyval, _code, state):
        if keyval == Gdk.KEY_Escape and self.editing:
            self.set_editing(False)
            return True
        if keyval not in (Gdk.KEY_Right, Gdk.KEY_Left, Gdk.KEY_KP_Right, Gdk.KEY_KP_Left):
            return False
        if state & (Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.ALT_MASK | Gdk.ModifierType.SHIFT_MASK
                     | Gdk.ModifierType.META_MASK):
            return False
        root = self.get_root()
        focus = root.get_focus() if root is not None else None
        if isinstance(focus, Gtk.Text):                 # beim Umbenennen bewegen Pfeile den Cursor
            return False
        row = self.selection.get_selected_item()
        if row is None:
            return False
        if keyval in (Gdk.KEY_Right, Gdk.KEY_KP_Right):
            if row.is_expandable() and not row.get_expanded():
                row.set_expanded(True)
            return True
        if row.is_expandable() and row.get_expanded():
            row.set_expanded(False)
            return True
        parent = row.get_parent()
        if parent is not None:                          # schon zu: zum Elternknoten
            pos = parent.get_position()
            self.selection.set_selected(pos)
            self.scroll_to(pos, Gtk.ListScrollFlags.FOCUS, None)
        return True

    # ---------- Zeilen-Widgets ----------
    def _on_setup(self, factory, list_item):
        box = Gtk.Box(spacing=8)
        check = Gtk.CheckButton(visible=False, focus_on_click=False)     # nur im Modus „Einträge auswählen“
        check.connect("toggled", self._on_check, list_item)
        box.append(check)
        box.append(Gtk.Image())

        label = Gtk.Label(xalign=0, hexpand=True)       # Sources und abgeleitete Einträge
        label.set_ellipsize(Pango.EllipsizeMode.END)
        box.append(label)

        editable = Gtk.EditableLabel(hexpand=True)      # Playlists und Ordner
        # Klicks gehen an die Zeile, nur im Bearbeitungsmodus nimmt das Label sie an
        editable.set_can_target(False)
        editable.connect("notify::editing",
                         lambda e, _p: e.set_can_target(e.get_editing()))
        box.append(editable)

        # Nur bei Sources: rechtsbündiger Text "Einklappen"/"Aufklappen" statt Dreieck,
        # erscheint erst beim Darüberfahren mit der Maus
        toggle = Gtk.Button(has_frame=False, focus_on_click=False, visible=False,
                            halign=Gtk.Align.END, valign=Gtk.Align.CENTER)
        toggle.add_css_class("source-toggle")
        toggle.connect("clicked", self._on_toggle_clicked, list_item)
        box.append(toggle)

        expander = Gtk.TreeExpander()
        expander.set_child(box)
        list_item.set_child(expander)

        hover = Gtk.EventControllerMotion()
        hover.connect("notify::contains-pointer", self._on_hover, list_item)
        expander.add_controller(hover)

        # Rechtsklick -> Kontextmenü (den Rand der Zeile fängt _on_list_right_click auf)
        click = Gtk.GestureClick(button=3)
        click.connect("pressed", self._on_right_click, list_item)
        expander.add_controller(click)
        expander._b2b_list_item = list_item

        # Doppelklick -> Umbenennen
        dbl = Gtk.GestureClick(button=1)
        dbl.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        dbl.connect("pressed", self._on_double_click, list_item)
        expander.add_controller(dbl)

        # Drag (Playlists/Ordner umsortieren, aus dem Abgleich übernehmen)
        drag = Gtk.DragSource(actions=Gdk.DragAction.MOVE)
        drag.set_button(Gdk.BUTTON_PRIMARY)         # die rechte Taste öffnet nur das Kontextmenü
        drag.connect("prepare", self._on_drag_prepare, list_item)
        drag.connect("drag-begin", self._on_drag_begin)
        drag.connect("drag-end", self._on_drag_end)
        expander.add_controller(drag)

        # Drop 1: Playlists/Ordner (Item)
        drop = Gtk.DropTarget.new(Item, Gdk.DragAction.MOVE | Gdk.DragAction.COPY)
        drop.connect("motion", self._on_motion_item, list_item)
        drop.connect("leave", self._on_drop_leave, list_item)
        drop.connect("drop", self._on_drop, list_item)
        expander.add_controller(drop)

        # Drop 2: Tracks aus der Track-Tabelle (Text mit Präfix)
        drop_tracks = text_drop_target(Gdk.DragAction.COPY)
        drop_tracks.set_preload(True)        # Wert schon beim Überfahren lesen (Tracks/Inventar)
        drop_tracks.connect("motion", self._on_motion_tracks, list_item)
        drop_tracks.connect("leave", self._on_drop_leave, list_item)
        drop_tracks.connect("drop", self._on_drop_tracks, list_item)
        expander.add_controller(drop_tracks)

    @staticmethod
    def _parts(expander):
        box = expander.get_child()
        image = box.get_first_child().get_next_sibling()
        label = image.get_next_sibling()
        editable = label.get_next_sibling()
        return image, label, editable

    def _on_bind(self, factory, list_item):
        row = list_item.get_item()          # Gtk.TreeListRow
        item = row.get_item()
        expander = list_item.get_child()
        image, label, editable = self._parts(expander)
        bindings, handler_id = [], None

        expander.set_list_row(row)
        expander.set_hide_expander(item.is_source)      # GTK >= 4.10
        expander.set_margin_start(0)
        if not item.is_source:                          # das Dreieck steht links vor dem Text, der bündig bleibt
            bindings.append(row.bind_property("expandable", expander, "margin-start", GObject.BindingFlags.SYNC_CREATE,
                                              lambda _b, arrow: ENTRY_INDENT - (ARROW_GAP if arrow else 0)))
        list_item.set_selectable(True)
        list_item.set_activatable(True)

        toggle = self._toggle_of(expander)
        toggle.set_visible(False)                       # wird erst beim Hover eingeblendet

        use_label = not item.renamable or is_import_item(item)   # Abgleich-Playlists: nur lesen
        label.set_visible(use_label)
        editable.set_visible(not use_label)
        editable.set_can_target(editable.get_editing())

        if use_label:
            bindings.append(item.bind_property("title", label, "label",
                                               GObject.BindingFlags.SYNC_CREATE))
            if item.is_source:
                label.add_css_class("heading")
                label.add_css_class("source-title")
                self._update_toggle(toggle, row)
                handler_id = row.connect("notify::expanded", self._on_source_expanded, list_item)
            else:
                label.remove_css_class("heading")
                label.remove_css_class("source-title")
        else:
            bindings.append(item.bind_property(
                "title", editable, "text",
                GObject.BindingFlags.SYNC_CREATE | GObject.BindingFlags.BIDIRECTIONAL,
            ))
            self._editors[item] = editable

        if item.icon:
            image.set_from_icon_name(item.icon)
            image.set_visible(True)
        else:
            image.set_visible(False)

        self._bound[list_item] = (bindings, row, handler_id, editable)
        self._update_check(list_item)

    def _on_unbind(self, factory, list_item):
        bindings, row, handler_id, editable = self._bound.pop(
            list_item, ([], None, None, None))
        for b in bindings:
            b.unbind()
        if row is not None:
            if handler_id is not None:
                row.disconnect(handler_id)
            item = row.get_item()
            if self._editors.get(item) is editable:
                del self._editors[item]

    @staticmethod
    def _toggle_of(expander):
        return expander.get_child().get_last_child()

    @staticmethod
    def _update_toggle(toggle, row):
        toggle.set_label("Einklappen" if row.get_expanded() else "Aufklappen")

    def _on_source_expanded(self, row, _pspec, list_item):
        self._update_toggle(self._toggle_of(list_item.get_child()), row)

    def _on_toggle_clicked(self, _button, list_item):
        row = list_item.get_item()
        if row is not None:
            row.set_expanded(not row.get_expanded())

    def _on_hover(self, controller, _pspec, list_item):
        """Zeigt bei Sources den Text "Einklappen"/"Aufklappen", solange die Maus darüber steht."""
        row = list_item.get_item()
        if row is not None and row.get_item().is_source:
            self._toggle_of(list_item.get_child()).set_visible(controller.get_property("contains-pointer"))

    def collapsed_sources(self):
        """Schlüssel der Sources, die gerade eingeklappt sind (zum Speichern)."""
        keys = []
        for key, source in self.sources.items():
            _, row = self._find_row(source)
            if row is None:                  # gerade nicht sichtbar: zuletzt bekannter Zustand
                if key in self._collapsed_keys():
                    keys.append(key)
            elif not row.get_expanded():
                keys.append(key)
        return keys

    def set_collapsed(self, keys):
        """Klappt die genannten Sources ein (Gegenstück zu collapsed_sources)."""
        self._collapsed = set(keys)          # auch für Sources, die erst später erscheinen
        for key in keys:
            source = self.sources.get(key)
            if source is None:
                continue
            _, row = self._find_row(source)
            if row is not None:
                row.set_expanded(False)

    def visible_sources(self, include_hidden=False):
        """Die Sources, die gerade in der Seitenleiste stehen. include_hidden: auch die von Hand
        ausgeblendeten (für Exporte; leere automatische Sources fehlen trotzdem)."""
        if not include_hidden:
            return [self.root.get_item(i) for i in range(self.root.get_n_items())]
        return [self.sources[k] for k in self._order if self._has_content(k) and k not in VIEW_SOURCES]

    def _has_content(self, key):
        if key == FAVORITES:
            return self._has_favorites
        return key not in AUTO_SOURCES or bool(self.sources[key].children.get_n_items())

    def hideable_sources(self):
        """[(Schlüssel, Titel)] aller Sources, die man ausblenden kann (für die Einstellungen)."""
        return [(k, SOURCE_LABELS.get(k, self.sources[k].title)) for k in self._order if k not in ALWAYS_SHOWN]

    def hidden_sources(self):
        return [k for k in self._order if k in self._hidden]

    def set_hidden_sources(self, keys):
        """Sources von Hand aus- bzw. wieder einblenden (die Mediathek bleibt immer)."""
        self._hidden = {k for k in keys if k in self.sources and k not in ALWAYS_SHOWN}
        self._update_visible()
        self._update_checks()

    def _update_visible(self):
        """Sources in der festen Reihenfolge zeigen: nicht ausgeblendet und (bei automatischen
        Sources) nicht leer. Liegt die Auswahl in einer verschwindenden Source, geht sie an die
        Mediathek."""
        wanted = [self.sources[k] for k in self._order
                  if (self.editing or k not in self._hidden) and self._has_content(k)]
        selected = self.selected_item()
        lost = False
        for i in reversed(range(self.root.get_n_items())):
            item = self.root.get_item(i)
            if item not in wanted:
                if selected is not None and is_inside(selected, item):
                    lost = True
                _p, row = self._find_row(item)
                if row is not None:          # Klappzustand merken, falls sie wiederkommt
                    collapsed = self._collapsed_keys()
                    (collapsed.discard if row.get_expanded() else collapsed.add)(item.key)
                    self._collapsed = collapsed
                self.root.remove(i)
        for pos, src in enumerate(wanted):
            if pos >= self.root.get_n_items() or self.root.get_item(pos) is not src:
                self.root.insert(pos, src)
                _p, row = self._find_row(src)
                if row is not None:
                    row.set_expanded(src.key not in self._collapsed_keys())
        if lost and LIBRARY in self.sources:
            GLib.idle_add(self._select_library)       # nicht im Neuaufbau (dort ist es „still“)

    def select_source(self, key):
        """Markiert eine feste Source (löst item-selected aus). False, wenn sie nicht sichtbar ist."""
        source = self.sources.get(key)
        pos, _ = self._find_row(source) if source is not None else (None, None)
        if pos is None:
            return False
        self.selection.set_selected(pos)
        return True

    def select_location(self, name):
        """Markiert den Standort name unter „Inventar“ (löst item-selected aus)."""
        source = self.sources.get(INVENTORY)
        if source is None:
            return False
        pos, row = self._find_row(source)
        if row is not None:
            row.set_expanded(True)
        for pos in range(self.tree.get_n_items()):
            item = self.tree.get_row(pos).get_item()
            if self.location_of(item) is not None and item.location.casefold() == name.casefold():
                self.selection.set_selected(pos)
                return True
        return False

    def _select_library(self):
        pos, _ = self._find_row(self.sources[LIBRARY])
        if pos is not None and self.selected_item() is None:
            self.selection.set_selected(pos)
        return GLib.SOURCE_REMOVE

    def _collapsed_keys(self):
        return getattr(self, "_collapsed", set())

    # ---------- Hilfen ----------
    def _find_row(self, item):
        for pos in range(self.tree.get_n_items()):
            row = self.tree.get_row(pos)
            if row.get_item() is item:
                return pos, row
        return None, None

    def _reveal(self, item):
        """Klappt alle Vorfahren eines Items auf, damit seine Zeile existiert."""
        chain = []
        p = item.parent_item
        while p is not None:
            chain.append(p)
            p = p.parent_item
        for anc in reversed(chain):
            _, row = self._find_row(anc)
            if row is not None and not row.get_expanded():
                row.set_expanded(True)

    def _start_rename(self, item):
        def start():
            editor = self._editors.get(item)
            if editor is not None and not editor.get_editing():
                editor.start_editing()
            return GLib.SOURCE_REMOVE
        # etwas warten, bis Popover/Zeile ihren Fokus abgegeben haben
        GLib.timeout_add(100, start)

    def shutdown(self):
        """Vor dem Schließen des Fensters aufrufen: hängt die Kontextmenüs ab."""
        for popover in self._popovers.values():
            popover.popdown()
            popover.unparent()

    def selected_item(self):
        row = self.selection.get_selected_item()
        return None if row is None else row.get_item()

    # ---------- Kontextmenü ----------
    def _setup_context_menu(self):
        group = Gio.SimpleActionGroup()
        actions = (
            ("rename", lambda a, p: self._on_rename()),
            ("delete", lambda a, p: self._on_delete()),
            ("new-playlist", lambda a, p: self._on_new("playlist")),
            ("new-folder", lambda a, p: self._on_new("folder")),
            ("snapshot", lambda a, p: self._on_snapshot()),
            ("copy-tree", lambda a, p: self._on_copy_tree()),
            ("hide", lambda a, p: self._on_hide()),
            ("hide-list", lambda a, p: self._on_hide_list()),
            ("check-all", lambda a, p: self._on_check_all(True)),
            ("check-none", lambda a, p: self._on_check_all(False)),
            ("choose", lambda a, p: self._on_choose()),
            ("done", lambda a, p: self.set_editing(False)),
            ("tag-rename", lambda a, p: self._on_tag("rename")),
            ("tag-remove", lambda a, p: self._on_tag("remove")),
            ("loc-new", lambda a, p: self.emit("location-requested", "new", "")),
            ("loc-rename", lambda a, p: self._on_location("rename")),
            ("loc-remove", lambda a, p: self._on_location("remove")),
        )
        for name, cb in actions:
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", cb)
            group.add_action(action)
        self._group_actions = {}
        for key in GROUP_KEYS:
            action = Gio.SimpleAction.new_stateful("by-" + key, None, GLib.Variant("b", False))
            action.connect("activate", self._on_group, key)
            group.add_action(action)
            self._group_actions[key] = action
        self.insert_action_group("src", group)

        def section(*entries):
            m = Gio.Menu()
            for label, action in entries:
                m.append(label, action)
            return m

        new = section(("Neue Playlist", "src.new-playlist"),
                      ("Neuer Ordner", "src.new-folder"))
        edit = section(("Umbenennen", "src.rename"), ("Löschen", "src.delete"))
        derived = section(("Als Playlist sichern", "src.snapshot"))
        import_root = section(("Als Playlist sichern", "src.snapshot"), ("Löschen", "src.delete"))
        tree = section(("Playlists mit Ordnern übernehmen", "src.copy-tree"), ("Als eine Playlist sichern", "src.snapshot"))
        tree_root = Gio.Menu()
        tree_root.append_section(None, tree)
        tree_root.append_section(None, section(("Löschen", "src.delete")))
        folder = Gio.Menu()
        folder.append_section(None, new)
        folder.append_section(None, edit)
        choose = ("Einträge auswählen …", "src.choose")
        hide = section(("Ausblenden", "src.hide"), choose)
        by = Gio.Menu()
        by.append_section(None, section(*((title, "src.by-" + key) for key, title, _empty in GROUPINGS)))
        by.append_section(None, section(("Lange Listen aufteilen", "src.by-" + SPLIT)))
        library = Gio.Menu()
        library.append_submenu("Unterteilen nach", by)
        grouped = Gio.Menu()
        grouped.append_submenu("Unterteilen nach", by)
        grouped.append_section(None, hide)
        library.append_section(None, section(choose))
        done = section(("Fertig", "src.done"))                   # im Modus „Einträge auswählen“
        checks = Gio.Menu()
        checks.append_section(None, section(("Alle anhaken", "src.check-all"), ("Alle abwählen", "src.check-none")))
        checks.append_section(None, done)
        edit_tag = section(("Tag umbenennen …", "src.tag-rename"), ("Tag entfernen …", "src.tag-remove"))
        plain = Gio.Menu()                           # Liste der ersten Ebene
        plain.append_section(None, derived)
        plain.append_section(None, section(("Ausblenden", "src.hide-list")))
        tag = Gio.Menu()
        tag.append_section(None, derived)
        tag.append_section(None, edit_tag)
        tag.append_section(None, section(("Ausblenden", "src.hide-list")))
        playlists = Gio.Menu()
        playlists.append_section(None, new)
        playlists.append_section(None, hide)
        inventory = Gio.Menu()
        inventory.append_section(None, section(("Neuer Standort …", "src.loc-new")))
        inventory.append_section(None, hide)
        location = section(("Neuer Standort …", "src.loc-new"), ("Umbenennen …", "src.loc-rename"),
                           ("Entfernen …", "src.loc-remove"))
        # je Menü ein eigenes, dauerhaft angehängtes Popover (siehe dnd.make_popover)
        self._popovers = {key: make_popover(self, menu)
                          for key, menu in (("new", playlists), ("edit", edit), ("folder", folder),
                                            ("derived", derived), ("import", import_root),
                                            ("tree", tree), ("tree-root", tree_root),
                                            ("source", hide), ("library", library), ("grouped", grouped), ("list", plain), ("tag", tag),
                                            ("checks", checks), ("done", done),
                                            ("inventory", inventory), ("location", location))}


    def _menu_for(self, item):
        """Schlüssel des Kontextmenüs für dieses Item oder None."""
        if self.editing:
            return "checks" if self._lists_under(item) else "done"
        if item.kind == "source":
            if item.key == PLAYLISTS:
                return "new"
            if item.key == INVENTORY:
                return "inventory"
            if item.key in GROUPED_SOURCES:
                return "library" if item.key in ALWAYS_SHOWN else "grouped"
            return None if item.key in ALWAYS_SHOWN else "source"
        if is_import_item(item):         # Abgleich-Playlists: nur sichern (den Ordner auch löschen)
            if item.kind == "folder" and self._content(item) is not None:
                return "tree-root" if is_import_root(item) else "tree"
            return "import" if is_import_root(item) else "derived"
        if item.kind == "folder":
            return "folder"
        if item.kind == "playlist":
            return "edit"
        if item.hide_key:
            return "tag" if self.is_tag_item(item) else "list"
        if self.location_of(item) is not None:
            return "location" if item.location else "inventory"
        return "derived"                 # automatisch verwaltete Gruppen und Listen

    def _on_list_right_click(self, gesture, n_press, x, y):
        """Rechtsklick irgendwo auf der Höhe einer Zeile (auch auf ihrem Rand oder dem Rand der
        Liste daneben): wie auf die Zeile selbst."""
        for px in (x, self.get_width() / 2):
            widget = self.pick(px, y, Gtk.PickFlags.DEFAULT)
            while widget is not None and widget is not self:
                child = widget.get_first_child()
                list_item = getattr(child, "_b2b_list_item", None) if child is not None else None
                if list_item is None:
                    list_item = getattr(widget, "_b2b_list_item", None)
                if list_item is not None:
                    self._on_right_click(gesture, n_press, x, y, list_item, origin=self)
                    return
                widget = widget.get_parent()

    def _on_right_click(self, gesture, n_press, x, y, list_item, origin=None):
        row = list_item.get_item()
        if row is None:
            return
        item = row.get_item()
        menu = self._menu_for(item)
        if menu is None:
            return
        self._ctx_item = item
        if menu in ("library", "grouped"):
            chosen = self._groups_of(item.key)
            for key, action in self._group_actions.items():
                action.set_state(GLib.Variant("b", key in chosen))
        gesture.set_state(Gtk.EventSequenceState.CLAIMED)    # die Liste soll den Klick nicht auch behandeln

        ok, pt = (origin or gesture.get_widget()).compute_point(self, Graphene.Point().init(x, y))
        if not ok:
            return
        rect = Gdk.Rectangle()
        rect.x, rect.y, rect.width, rect.height = int(pt.x), int(pt.y), 1, 1
        popup_at(self._popovers[menu], rect)

    def is_tag_item(self, item):
        """True für die Liste eines Tags (direkt unter der Source „Tags“)."""
        return item.parent_item is not None and item.parent_item is self.sources.get(TAGS)

    def location_of(self, item):
        """Name des Standorts einer Liste unter „Inventar“ ("" = Ohne Standort), sonst None."""
        if item is None or item.parent_item is None or item.parent_item is not self.sources.get(INVENTORY):
            return None
        return getattr(item, "location", None)

    def _on_location(self, action):
        location = self.location_of(self._ctx_item)
        if location:
            self.emit("location-requested", action, location)

    def _on_tag(self, action):
        item = self._ctx_item
        if item is not None and self.is_tag_item(item):
            self.emit("tag-requested", action, item.title)

    def _on_rename(self):
        if self._ctx_item is not None:
            self._start_rename(self._ctx_item)

    def _on_hide(self):
        """Kontextmenü „Ausblenden“ einer Source (wieder einblenden: Einstellungen)."""
        item = self._ctx_item
        if item is None or not item.is_source or item.key in ALWAYS_SHOWN:
            return
        self.set_hidden_sources(self.hidden_sources() + [item.key])
        self.emit("hidden-changed")

    # ---------- Modus „Einträge auswählen“ ----------
    def set_editing(self, editing):
        """Zeigt alle Sources und Listen mit Häkchen: ohne Haken sind sie ausgeblendet. Jeder Klick gilt sofort, die
        Einträge verschwinden aber erst beim Beenden."""
        if editing == self.editing:
            return
        self.editing = editing
        self._update_visible()
        self._update_shown()
        self.emit("editing-changed")

    def _on_choose(self):
        item = self._ctx_item
        self.set_editing(True)
        if item is not None:
            pos, row = self._find_row(item)
            if row is not None and item.is_source:
                row.set_expanded(True)
                self.scroll_to(pos, Gtk.ListScrollFlags.FOCUS, None)
        self.grab_focus()                               # damit Esc hier ankommt

    def _can_hide(self, item):
        return item.key not in ALWAYS_SHOWN if item.is_source else bool(item.hide_key)

    def _lists_under(self, item):
        """Die ausblendbaren Listen einer Source oder eines Ordners darin."""
        if item.shown is None:
            return []
        return [i for child in _items(item.children)
                for i in ([child] if child.hide_key else self._lists_under(child))]

    def _update_check(self, list_item):
        """Häkchen, blasse Schrift und Tooltip einer sichtbaren Zeile auf den aktuellen Stand bringen."""
        row = list_item.get_item()
        if row is None:
            return
        item, expander = row.get_item(), list_item.get_child()
        check = expander.get_child().get_first_child()
        hidden = self._can_hide(item) and (item.key in self._hidden if item.is_source else self._is_hidden(item))
        check.set_visible(self.editing and self._can_hide(item))
        self._setting_check = True
        check.set_active(not hidden)
        self._setting_check = False
        check.update_property([Gtk.AccessibleProperty.LABEL], [f"{item.title} anzeigen"])
        for part in self._parts(expander):
            part.set_opacity(0.5 if hidden and self.editing else 1.0)
        count = sum(self._is_hidden(i) for i in self._lists_under(item))
        expander.set_tooltip_text(f"{count} {'Eintrag' if count == 1 else 'Einträge'} ausgeblendet" if count else None)

    def _update_checks(self):
        for list_item in self._bound:
            self._update_check(list_item)

    def _on_check(self, check, list_item):
        row = list_item.get_item()
        if self._setting_check or row is None or not self.editing:
            return
        item = row.get_item()
        if item.is_source:
            hidden = set(self._hidden) - {item.key} | (set() if check.get_active() else {item.key})
            self.set_hidden_sources(hidden)
            self.emit("hidden-changed")
        else:
            self._hide_lists([item], not check.get_active())

    def _on_check_all(self, active):
        """„Alle anhaken“ bzw. „Alle abwählen“: alle Listen dieser Source (oder dieses Ordners)."""
        if self._ctx_item is not None:
            self._hide_lists(self._lists_under(self._ctx_item), not active)

    # ---------- Einzelne Listen ausblenden ----------
    @staticmethod
    def _hide_key(kind, title):
        """Kennung einer ausblendbaren Liste: Art der Unterteilung und Titel, z. B. „genre“ + „pop“. Sie gilt damit auch
        noch, wenn die Source später nach mehreren Angaben unterteilt ist."""
        return f"{kind}\x1f{title.casefold()}"

    def _is_hidden(self, item):
        return item.hide_key in self._hidden_lists.get(item.key, ())

    def hidden_lists(self):
        return {key: sorted(names) for key, names in self._hidden_lists.items() if names}

    def set_hidden_lists(self, hidden):
        """hidden: {Source: [Kennungen]} aus den Einstellungen; anderes wird übergangen."""
        hidden = hidden if isinstance(hidden, dict) else {}
        new = {key: {n for n in names if isinstance(n, str)} for key, names in hidden.items()
               if key in LIST_SOURCES and isinstance(names, (list, tuple, set))}
        if new != self._hidden_lists:
            self._hidden_lists = new
            self._update_shown()
            self._update_checks()

    def _update_shown(self):
        """Die Anzeige aller Ordner mit ausblendbaren Listen auf den Stand von children bringen."""
        selected = self.selected_item()
        for key in LIST_SOURCES:
            source = self.sources.get(key)
            if source is None:
                continue
            for parent in (source, *(i for i in _items(source.children) if i.shown is not None)):
                _fill(parent.shown, [i for i in _items(parent.children)
                                     if self.editing or not (i.hide_key and self._is_hidden(i))])
        self._update_checks()
        if selected is not None and self.selected_item() is not selected:
            above = selected                        # die Zeile ist weg: der Ordner darüber (bzw. die Source) zählt
            while above.parent_item is not None and self._find_row(above)[0] is None:
                above = above.parent_item
            pos, _row = self._find_row(above)
            if pos is not None:
                self.selection.set_selected(pos)

    def _mark_lists(self, source):
        """Nach dem Neuaufbau einer Source: Welche ihrer Listen lassen sich ausblenden?"""
        kinds = [(kind, title) for kind, title, _empty in GROUPINGS if kind in self._groups_of(source.key)]
        if source.key == TAGS:
            kinds = [("tag", "")]
        elif len(kinds) > 1:                        # je Unterteilung ein Ordner mit ihren Listen
            kind_of = {title: kind for kind, title in kinds}
            for folder in _items(source.children):
                if folder.children is not None and folder.title in kind_of:
                    folder.set_foldable()
                    for item in _items(folder.children):
                        item.hide_key = self._hide_key(kind_of[folder.title], item.title)
            return
        for item in _items(source.children) if kinds else ():
            if not getattr(item, "is_extra", False):
                item.hide_key = self._hide_key(kinds[0][0], item.title)

    def _hide_lists(self, items, hide):
        if not items:
            return
        key, names = items[0].key, {item.hide_key for item in items}
        before = self._hidden_lists.get(key, set())
        self.set_hidden_lists({**self._hidden_lists, key: before | names if hide else before - names})
        self.emit("hidden-lists-changed")

    def _on_hide_list(self):
        """Kontextmenü „Ausblenden“ einer Liste (wieder einblenden: „Einträge auswählen …“)."""
        if self._ctx_item is not None and self._ctx_item.hide_key:
            self._hide_lists([self._ctx_item], True)

    def set_groups_source(self, groups_of):
        """groups_of(Source) -> ihre Unterteilungen; das Kontextmenü zeigt sie als Häkchen."""
        self._groups_of = groups_of

    def _on_group(self, _action, _param, key):
        item = self._ctx_item
        if item is not None and item.is_source:
            chosen = list(self._groups_of(item.key))
            (chosen.remove if key in chosen else chosen.append)(key)
            self.emit("groups-requested", item.key, [k for k in GROUP_KEYS if k in chosen])

    def _on_delete(self):
        item = self._ctx_item
        if item is not None and (not is_import_item(item) or is_import_root(item)):
            self.remove_item(item)

    @staticmethod
    def _snapshot_title(item):
        """Name für die gesicherte Playlist aus dem Pfad des Eintrags, z. B. "Favoriten – Datum – 2024"
        oder "Vinyl – 2022 – 11 November"."""
        parts = []
        node = item
        while node is not None and not node.is_source:
            parts.append(node.title)
            node = node.parent_item
        parts.reverse()
        if node is not None and node.key != PLAYLISTS:
            parts.insert(0, node.title)
        return " – ".join(parts)

    # ---------- Playlists aus dem Abgleich übernehmen ----------
    def _content(self, item):
        """(Titel, Track-ids oder [Inhalt der Unterordner und Playlists]) zum Kopieren; None, wenn nichts darin ist.
        Die Listen des Abgleichs selbst („Fehlt in …“) zählen nur einzeln, nicht als Teil ihres Ordners."""
        if item.kind != "folder":
            title = item.title if item.kind == "playlist" else self._snapshot_title(item)
            return (title, list(item.track_ids)) if item.track_ids else None
        parts = [self._content(i) for i in _items(item.children) if i.kind in ("folder", "playlist")]
        parts = [part for part in parts if part is not None]
        return (item.title, parts) if parts else None

    def _copy_import(self, item, parent):
        """Legt item (Playlist, Liste oder Ordner samt Inhalt) als eigene Kopie ans Ende von parent; None, wenn leer.
        Gibt es den Namen dort schon, bekommt die Kopie eine Nummer: Überschrieben wird nichts."""
        content = self._content(item)
        if content is None:
            return None

        def add(title, parts, parent):
            if parts and isinstance(parts[0], tuple):
                new = self.add_folder(title, parent=parent)
                for name, inner in parts:
                    add(name, inner, new)
                return new
            return self.add_playlist(title, track_ids=parts, parent=parent)
        return add(self._free_title(content[0], parent), content[1], parent)

    @staticmethod
    def _free_title(base, parent):
        taken = {i.title for i in _items(parent.children)}
        title, n = base, 2
        while title in taken:
            title = f"{base} ({n})"
            n += 1
        return title

    def _on_copy_tree(self):
        """Kontextmenü „Playlists mit Ordnern übernehmen“ eines Ordners unter „Abgleich“."""
        item = self._ctx_item
        copy = self._copy_import(item, self.sources[PLAYLISTS]) if item is not None and is_import_item(item) else None
        if copy is not None:
            self._show_new(copy)

    def _show_new(self, item):
        self._reveal(item)
        pos, _ = self._find_row(item)
        if pos is not None:
            self.selection.set_selected(pos)
            self.scroll_to(pos, Gtk.ListScrollFlags.NONE, None)
        self._start_rename(item)                    # Name gleich anpassbar
        self.emit("structure-changed")

    def _on_snapshot(self):
        """Übernimmt den aktuellen Inhalt eines automatisch verwalteten Eintrags (samt allem
        darunter) in eine neue, frei bearbeitbare Playlist."""
        item = self._ctx_item
        if item is None:
            return
        ids = collect_ids(item)
        if not ids:
            return
        title = self._free_title(self._snapshot_title(item), self.sources[PLAYLISTS])
        self._show_new(self.add_playlist(title, track_ids=ids))

    def _on_new(self, kind):
        parent = self._ctx_item
        if (parent is None or parent.key != PLAYLISTS or parent.kind not in ("source", "folder")
                or is_import_item(parent)):
            return
        if kind == "folder":
            item = self.add_folder("Neuer Ordner", parent=parent)
        else:
            item = self.add_playlist("Neue Playlist", parent=parent)

        if parent.kind == "folder":                 # zugeklappten Ordner öffnen
            _, prow = self._find_row(parent)
            if prow is not None:
                prow.set_expanded(True)
        pos, _ = self._find_row(item)
        if pos is not None:
            self.selection.set_selected(pos)
        self._start_rename(item)
        self.emit("structure-changed")

    # ---------- Doppelklick -> Umbenennen ----------
    def _on_double_click(self, gesture, n_press, x, y, list_item):
        if n_press != 2:
            return
        row = list_item.get_item()
        if row is None:
            return
        if self.editing:                             # zwei Klicks auf das Häkchen sind kein Doppelklick
            return
        if row.get_item().is_source:                 # Doppelklick auf eine Source: ein-/ausklappen
            row.set_expanded(not row.get_expanded())
            return
        if not row.get_item().renamable or is_import_item(row.get_item()):
            return
        _image, _label, editable = self._parts(list_item.get_child())

        def start():
            if not editable.get_editing():
                editable.start_editing()
            return GLib.SOURCE_REMOVE

        # erst nach dem Klick-Handling des ListView starten,
        # sonst nimmt die Zeile dem Label direkt wieder den Fokus
        GLib.idle_add(start)

    # ---------- Drag & Drop ----------
    def _on_drag_prepare(self, source, x, y, list_item):
        row = list_item.get_item()
        if row is None:
            return None
        item = row.get_item()
        copies = is_import_item(item)                      # Abgleich-Einträge bleiben, wo sie sind: gezogen wird eine Kopie
        if self._content(item) is None if copies else not item.renamable:
            return None
        source.set_actions(Gdk.DragAction.COPY if copies else Gdk.DragAction.MOVE)
        self._drag_item = item
        return Gdk.ContentProvider.new_for_value(GObject.Value(Item, item))

    def _on_drag_begin(self, source, drag):
        item = self._drag_item
        if item is not None:
            set_drag_card(drag, item.title, item.icon or "folder-symbolic")

    def _on_drag_end(self, source, drag, delete_data):
        self._drag_item = None
        self._indicator.clear()

    @staticmethod
    def _zone_for(item, y, height):
        """Wohin führt ein Drop auf diese Zeile? "before", "after" oder "into"."""
        if item.is_source:
            return "into"
        frac = y / height if height else 0.5
        if item.kind == "folder":              # Ordner: Randbereiche = daneben, Mitte = hinein
            return "before" if frac < 0.25 else "after" if frac > 0.75 else "into"
        return "before" if frac < 0.5 else "after"

    @staticmethod
    def _can_move(node, target, zone):
        if target is node or target.key != PLAYLISTS or is_inside(target, node):
            return False
        if target.kind in ("group", "entry"):       # automatisch verwaltete Ordner nehmen nichts auf
            return False
        if zone != "into" and target.parent_item is None:
            return False
        destination = target if zone == "into" else target.parent_item
        if is_import_item(destination):             # Import-Ordner gleicht der Abgleich ab
            return False
        return zone != "into" or target.kind in ("source", "folder")

    def _on_motion_item(self, target, x, y, list_item):
        """Zeigt beim Ziehen einer Playlist/eines Ordners, wo sie landen würden."""
        row = list_item.get_item()
        node = self._drag_item
        if row is None or node is None:
            self._indicator.clear()
            return 0
        widget = target.get_widget()
        zone = self._zone_for(row.get_item(), y, widget.get_height())
        if not self._can_move(node, row.get_item(), zone):
            self._indicator.clear()
            return 0
        self._indicator.show(row_of(widget), f"drop-{zone}")
        return Gdk.DragAction.COPY if is_import_item(node) else Gdk.DragAction.MOVE

    def _on_motion_tracks(self, target, x, y, list_item):
        """Tracks lassen sich nur auf Playlists ablegen (nicht auf die aus einem Abgleich),
        Zeilen aus dem Inventar nur auf Standorte."""
        row = list_item.get_item()
        value = target.get_value()
        item = row.get_item() if row is not None else None
        if isinstance(value, str) and value.startswith(INVENTORY_DND_PREFIX):
            ok = item is not None and self.location_of(item) is not None
        else:
            ok = item is not None and item.kind == "playlist" and not is_import_item(item)
        if not ok:
            self._indicator.clear()
            return 0
        self._indicator.show(row_of(target.get_widget()), "drop-into")
        return Gdk.DragAction.COPY

    def _on_drop_leave(self, target, list_item):
        self._indicator.clear()

    def _on_drop(self, target, dragged, x, y, list_item):
        """Playlist/Ordner davor, dahinter oder in einen Ordner/die Source 'Playlists' ziehen. Aus dem Abgleich kommt eine
        Kopie, bei Ordnern mit allem darin."""
        self._indicator.clear()
        row = list_item.get_item()
        if row is None or not isinstance(dragged, Item) or not (dragged.renamable or is_import_item(dragged)):
            return False
        tgt = row.get_item()
        zone = self._zone_for(tgt, y, target.get_widget().get_height())
        if not self._can_move(dragged, tgt, zone):
            return False
        if is_import_item(dragged):
            copy = self._copy_import(dragged, tgt if zone == "into" else tgt.parent_item)
            if copy is None:
                return False
            if zone != "into":
                self._move_node(copy, tgt, zone)
            self._reveal(copy)
            self.emit("structure-changed")
            return True
        if self._move_node(dragged, tgt, zone):
            self.emit("structure-changed")
            return True
        return False

    def _move_node(self, node, target, zone):
        old_store = node.parent_item.children
        found, pos_d = old_store.find(node)
        if not found:
            return False

        if zone == "into":                            # in Container, ans Ende
            new_parent, pos_t = target, None
        else:                                         # neben das Ziel
            new_parent = target.parent_item
            found, pos_t = new_parent.children.find(target)
            if not found:
                return False

        old_store.remove(pos_d)
        if pos_t is None:
            new_parent.children.append(node)
        else:
            if old_store is new_parent.children and pos_d < pos_t:
                pos_t -= 1                            # Ziel ist durch das Entfernen aufgerückt
            new_parent.children.insert(pos_t + (1 if zone == "after" else 0), node)
        node.parent_item = new_parent
        return True

    def _on_drop_tracks(self, target, value, x, y, list_item):
        """Tracks aus der Tabelle auf eine Playlist ziehen."""
        self._indicator.clear()
        row = list_item.get_item()
        if row is not None and isinstance(value, str) and value.startswith(INVENTORY_DND_PREFIX):
            location = self.location_of(row.get_item())
            if location is None:
                return False
            GLib.idle_add(lambda: self.emit("location-dropped", location) and False,
                          priority=GLib.PRIORITY_HIGH_IDLE)
            return True
        if row is None or not isinstance(value, str) or not value.startswith(TRACK_DND_PREFIX):
            return False
        tgt = row.get_item()
        if tgt.kind != "playlist" or is_import_item(tgt):
            return False
        ids = [int(s) for s in value[len(TRACK_DND_PREFIX):].split(",") if s]
        self.add_tracks(tgt, ids)
        return True

    # ---------- API: Playlists ----------
    def add_item(self, source_key, title, icon="", track_ids=None,
                 parent=None, kind="entry"):
        parent = parent or self.sources[source_key]
        item = Item(title, icon, key=parent.key, kind=kind, track_ids=track_ids)
        item.parent_item = parent
        item.connect("notify::title", self._on_title_notify)
        parent.children.append(item)
        return item

    def add_playlist(self, title, track_ids=None, parent=None):
        return self.add_item(PLAYLISTS, title, icon="view-list-symbolic",
                             track_ids=track_ids, parent=parent, kind="playlist")

    def add_folder(self, title, parent=None):
        return self.add_item(PLAYLISTS, title, icon="folder-symbolic",
                             parent=parent, kind="folder")

    def add_tracks(self, playlist, track_ids):
        """Fügt Track-Referenzen an eine Playlist an (ohne Duplikate)."""
        new = [i for i in track_ids if i not in playlist.track_ids]
        if new:
            playlist.track_ids.extend(new)
            self.emit("playlist-changed", playlist)

    def remove_item(self, item):
        if not item.renamable or item.parent_item is None:
            return
        store = item.parent_item.children
        found, pos = store.find(item)
        if found:
            store.remove(pos)
            self.emit("item-removed", item)

    # ---------- API: Playlists aus einem Abgleich ----------
    def import_folder(self, kind, create=False):
        """Eintrag der Quelle unter „Abgleich“ („Abgleich → Rekordbox“) oder None; mit create
        wird er angelegt (in der Reihenfolge Rekordbox, iTunes, Mixxx)."""
        source = self.sources[SYNC]
        store = source.children
        items = [store.get_item(i) for i in range(store.get_n_items())]
        title = SYNC_FOLDERS[kind]
        for item in items:
            if item.title == title:
                return item
        if not create:
            return None
        order = list(SYNC_FOLDERS.values())
        item = Item(title, "folder-symbolic", key=SYNC, kind="folder")
        item.parent_item = source
        position = sum(1 for i in items if i.title in order and order.index(i.title) < order.index(title))
        store.insert(position, item)
        return item

    def set_sync_lists(self, kind, lists):
        """Setzt die Listen einer Abgleich-Quelle (siehe SYNC_LISTS): lists = {Schlüssel: Track-ids}.
        Leere Listen entfallen; der Eintrag der Quelle wird bei Bedarf angelegt."""
        folder = self.import_folder(kind, create=any(lists.values()))
        if folder is None:
            return
        store = folder.children
        for i in reversed(range(store.get_n_items())):
            if store.get_item(i).kind == "entry":
                store.remove(i)
        position = 0
        for key, title in SYNC_LISTS:
            ids = list(lists.get(key) or [])
            if ids:
                entry = Item(title.format(folder.title), SYNC_ICONS.get(key, "edit-find-symbolic"),
                             key=SYNC, kind="entry", track_ids=ids)
                entry.parent_item = folder
                entry.list_key = key
                store.insert(position, entry)
                position += 1

    def sync_lists(self, folder):
        """{Schlüssel: Track-ids} der Listen eines Abgleich-Eintrags (Gegenstück zu set_sync_lists)."""
        store = folder.children
        return {getattr(item, "list_key", ""): list(item.track_ids)
                for item in (store.get_item(i) for i in range(store.get_n_items()))
                if item.kind == "entry"}

    def sync_tree(self, parent, nodes):
        """Gleicht die Kinder von parent mit dem Baum nodes ab (Format von storage): vorhandene
        Playlists bekommen die neuen Tracks, Neues wird angelegt, Fehlendes entfernt, die
        Reihenfolge folgt nodes. Zuordnung wie externalsync.match_nodes."""
        store = parent.children
        current = [store.get_item(i) for i in range(store.get_n_items())]
        lists = [item for item in current if item.kind == "entry"]          # bleiben vorn stehen
        current = [item for item in current if item.kind != "entry"]
        pairs, gone = match_nodes(
            current, nodes,
            lambda n: n["type"] if isinstance(n, dict) else n.kind,
            lambda n: n["title"] if isinstance(n, dict) else n.title)
        ordered = []
        for node, item in pairs:
            if item is None:
                if node["type"] == "folder":
                    item = self.add_folder(node["title"], parent=parent)
                else:
                    item = self.add_playlist(node["title"], track_ids=node["track_ids"], parent=parent)
            elif node["type"] == "playlist" and item.track_ids != list(node["track_ids"]):
                item.track_ids = list(node["track_ids"])
                self.emit("playlist-changed", item)
            if node["type"] == "folder":
                self.sync_tree(item, node["children"])
            ordered.append(item)
        store.splice(0, store.get_n_items(), lists + ordered)
        for item in gone:
            self.emit("item-removed", item)

    def clear_source(self, source_key):
        self.sources[source_key].children.remove_all()

    def remove_track_refs(self, ids):
        """Entfernt Track-Referenzen aus allen Items (z. B. nach dem Löschen aus der Mediathek)."""
        ids = set(ids)

        def walk(node):
            if node.track_ids:
                node.track_ids = [i for i in node.track_ids if i not in ids]
            if node.children is not None:
                for i in range(node.children.get_n_items()):
                    walk(node.children.get_item(i))

        for src in self.sources.values():
            walk(src)

    # ---------- API: abgeleitete Datumsgruppen ----------
    def _add_node(self, parent, title, kind, icon="", track_ids=None):
        node = Item(title, icon, key=parent.key, kind=kind, track_ids=track_ids)
        node.parent_item = parent
        parent.children.append(node)
        return node

    def _add_specs(self, parent, specs):
        """Legt Ordner und Listen nach Spec-Beschreibung (siehe autolists) unter parent an. Ohne Symbole: Ordner
        erkennt man am Dreieck, und lange Genres stehen mitten zwischen kurzen."""
        for spec in specs:
            if spec.children is None:
                self._add_node(parent, spec.title, "entry", track_ids=spec.ids)
            else:
                node = self._add_node(parent, spec.title, "group")
                self._add_specs(node, spec.children)

    def rebuild_groups(self, grouped, gone, undigitized=None, wanted=None, favorites=False, tag_specs=(),
                       locations=None, limit=THRESHOLD):
        """Baut die abgeleiteten Gruppen unter den Sources neu auf.

        grouped:      {source_key: Specs} der Sources mit wählbarer Unterteilung (autolists.source_nodes)
        gone:         Iterable von (status, Abgangsdatum, track_id) für verkaufte/verschenkte/verlorene
                      Exemplare; je Status Jahre des Abgangs (autolists.time_nodes)
        undigitized:  {source_key: Track-ids} ohne Audiodatei; als Liste „Nicht digitalisiert“
                      ganz oben in der Source
        wanted:       Track-ids mit gesuchtem Exemplar: Liste „Wunschliste“ ganz oben in der Mediathek
        favorites:    Gibt es Favoriten? Sonst fehlt ihre Source
        tag_specs:    Inhalt der Source „Tags“: Listen je Tag (autolists.tag_nodes)
        locations:    Standorte unter „Inventar“ (Namen); danach immer „Ohne Standort“
        limit:        längere Jahre des Abgangs teilen sich nach Monaten auf
        Die Auswahl in der Seitenleiste wird, soweit möglich, wiederhergestellt (ohne item-selected zu senden).
        """
        selected = self.selected_item()
        path = None
        if selected is not None and selected.kind in ("group", "entry"):
            path = self._path_of(selected)

        gone_rows = {}                                  # Status -> [(Abgangsdatum, Track-id)]
        for status, date_gone, tid in gone:
            gone_rows.setdefault(status, []).append((date_gone, tid))

        self._quiet = True
        self._batch = True
        try:
            self._has_favorites = bool(favorites)
            for key, specs in grouped.items():
                src = self.sources.get(key)
                if src is None:
                    continue
                src.children.remove_all()
                if key == LIBRARY and wanted:
                    self._add_node(src, "Wunschliste", "entry", "bookmark-new-symbolic",
                                   track_ids=list(wanted)).is_extra = True
                if (undigitized or {}).get(key):
                    self._add_node(src, "Nicht digitalisiert", "entry", "folder-download-symbolic",
                                   track_ids=undigitized[key]).is_extra = True
                self._add_specs(src, specs)
                self._mark_lists(src)

            gone_src = self.sources.get(GONE)
            if gone_src is not None:
                gone_src.children.remove_all()
                for status, title in GONE_GROUPS:
                    if not gone_rows.get(status):
                        continue
                    specs = time_nodes(gone_rows[status], limit=limit)        # Jahre des Abgangs, neueste zuerst
                    if len(specs) == 1 and specs[0].children is None and specs[0].title == "Ohne Datum":
                        self._add_node(gone_src, title, "entry", track_ids=specs[0].ids)
                    else:
                        group = self._add_node(gone_src, title, "group")
                        self._add_specs(group, specs)

            inventory_src = self.sources.get(INVENTORY)
            if inventory_src is not None and locations is not None:
                inventory_src.children.remove_all()
                for name in list(locations) + [""]:
                    node = Item(name or NO_LOCATION, "view-list-symbolic" if name else "dialog-question-symbolic",
                                key=INVENTORY)
                    node.location = name
                    node.parent_item = inventory_src
                    inventory_src.children.append(node)

            tags = self.sources.get(TAGS)
            if tags is not None:
                tags.children.remove_all()
                self._add_specs(tags, tag_specs)
                self._mark_lists(tags)
            self._update_shown()

            self._batch = False
            self._update_visible()               # leere Favoriten/Tags verschwinden, neue erscheinen
            if path is not None:
                self._restore_selection(path)
        finally:
            self._quiet = False
            self._batch = False

    @staticmethod
    def _path_of(item):
        titles = []
        while item is not None and not item.is_source:
            titles.append(item.title)
            item = item.parent_item
        return (item.key if item is not None else None, tuple(reversed(titles)))

    def _restore_selection(self, path):
        key, titles = path
        node = self.sources.get(key)
        if node is None:
            return
        if not self.root.find(node)[0]:          # Source verschwunden (leer oder ausgeblendet)
            GLib.idle_add(self._select_library)
            return
        for title in titles:                 # so tief wie möglich folgen
            nxt = None
            if node.children is not None:
                for i in range(node.children.get_n_items()):
                    child = node.children.get_item(i)
                    if child.title == title:
                        nxt = child
                        break
            if nxt is None:
                break
            node = nxt
        self._reveal(node)
        while node.parent_item is not None and self._find_row(node)[0] is None:     # inzwischen ausgeblendet
            node = node.parent_item
        pos, _ = self._find_row(node)
        if pos is not None:
            self.selection.set_selected(pos)

    # ---------- Signale ----------
    def _on_title_notify(self, item, _pspec):
        if item.title != item._last_title:          # Duplikat-Notifies filtern
            item._last_title = item.title
            self.emit("item-renamed", item, item.title)

    def _on_selected(self, selection, _pspec):
        if self._quiet:
            return
        row = selection.get_selected_item()
        if row is None:
            return
        self.emit("item-selected", row.get_item())