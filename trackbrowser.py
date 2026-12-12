import re

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Graphene", "1.0")
from gi.repository import Gtk, Gio, Gdk, GObject, Graphene, Pango

from dnd import DropIndicator, make_popover, popup_at, row_of, set_drag_card
from models import Track, format_bpm
from sourcelist import TRACK_DND_PREFIX, PLAYLISTS, LIBRARY, GONE, collect_ids

# Browser-Spalten oben, von links nach rechts. Die Reihenfolge ist zugleich die
# Kaskade: jede Spalte zeigt nur Werte, die zu den Auswahlen links davon passen.
# (Attribut des Tracks, Spaltentitel, Plural für "Alle (n …)")
BROWSER_COLUMNS = [
    ("genre",  "Genre",  "Genres"),
    ("label",  "Label",  "Labels"),
    ("album",  "Album",  "Alben"),
    ("artist", "Artist", "Artists"),
]


def _fmt_number(n):
    return str(n) if n else ""


def _fmt_duration(sec):
    return f"{sec // 60}:{sec % 60:02d}" if sec else ""


def _fmt_star(flag):
    return "★" if flag else ""


def _fmt_check(flag):
    return "✓" if flag else ""


def natural_key(text):
    """Sortierschlüssel, der Zahlen als Zahlen behandelt: "A2" < "A10", "2" < "10"."""
    return [(0, int(part)) if part.isdigit() else (1, part.casefold())
            for part in re.split(r"(\d+)", text or "") if part]


def values_of(track, attr):
    """Werte eines Tracks für die Filtertabellen oben. Ein Track kann mehrere haben:
    Genre mit mehreren Einträgen (Semikolon), Artist zusätzlich mit dem Album-Interpreten."""
    if attr == "genre":
        return track.genre_list() or [""]
    if attr == "artist":
        values = [track.artist]
        if track.album_artist and track.album_artist != track.artist:
            values.append(track.album_artist)
        return [v for v in values if v] or [""]
    return [getattr(track, attr)]


# Track-Tabelle: (Attribut, Titel, feste Breite oder None, Formatierer, Sortierart)
# Sortierart: "text", "num" (Zahl), "natural" (Text mit Zahlen, z. B. "A2") oder "bool".
# "#" ist die Position in der angezeigten Liste (bei Playlists die Playlist-Reihenfolge),
# "Track" die Track-Nr. auf dem Album. Label, Kat.-Nr. (Katalognummer), Gekauft, Erschienen
# und Formate stammen vom (ersten) Exemplar des Tracks.
TRACK_COLUMNS = [
    ("position",       "#",               45,   _fmt_number,   "num"),
    ("favorite",       "★",               35,   _fmt_star,     "bool"),
    ("number",         "Track",           55,   str,           "natural"),
    ("title",          "Titel",           None, str,           "text"),
    ("artist",         "Artist",          None, str,           "text"),
    ("album_artist",   "Album-Interpret", 130,  str,           "text"),
    ("album",          "Album",           None, str,           "text"),
    ("genre",          "Genre",           120,  str,           "text"),
    ("compilation",    "Komp.",           50,   _fmt_check,    "bool"),
    ("label",          "Label",           110,  str,           "text"),
    ("catalog_number", "Kat.-Nr.",        90,   str,           "text"),
    ("formats",        "Formate",         100,  str,           "text"),
    ("date_purchased", "Gekauft",         95,   str,           "text"),
    ("date_released",  "Erschienen",      95,   str,           "text"),
    ("date_added",     "Hinzugefügt",     95,   str,           "text"),
    ("bpm",            "BPM",             60,   format_bpm,    "num"),
    ("musical_key",    "Tonart",          65,   str,           "text"),
    ("duration",       "Dauer",           70,   _fmt_duration, "num"),
]


def _compare(a, b):
    return (a > b) - (a < b)


class BrowserEntry(GObject.Object):
    label = GObject.Property(type=str, default="")

    def __init__(self, label, value=None):
        super().__init__(label=label)
        self.value = value          # None = "Alle"


class BrowserColumn(Gtk.ScrolledWindow):
    """Eine Auswahl-Tabelle (Genre, Label, ...) mit Eintrag "Alle" an erster Stelle."""
    __gsignals__ = {
        "value-changed": (GObject.SignalFlags.RUN_FIRST, None, ()),
    }

    def __init__(self, title, plural):
        super().__init__(hexpand=True)
        self.plural = plural
        self._quiet = False

        self.store = Gio.ListStore(item_type=BrowserEntry)
        self.selection = Gtk.SingleSelection(model=self.store)
        self.selection.set_autoselect(True)
        self.selection.set_can_unselect(False)

        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", lambda f, li: li.set_child(
            Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END)))
        factory.connect("bind", lambda f, li: li.get_child().set_label(li.get_item().label))

        view = Gtk.ColumnView(model=self.selection)
        view.append_column(Gtk.ColumnViewColumn(title=title, factory=factory, expand=True))
        self.set_child(view)

        self.selection.connect("selection-changed", self._on_sel)

    @property
    def selected_value(self):
        entry = self.selection.get_selected_item()
        return None if entry is None else entry.value

    def reset(self):
        """Auswahl vergessen (beim Wechsel der Quelle)."""
        self._quiet = True
        self.store.remove_all()
        self._quiet = False

    def set_values(self, values):
        """Werteliste ersetzen. Die bisherige Auswahl bleibt, wenn der Wert noch existiert."""
        current = self.selected_value
        unique = {}
        for value in values:                   # "Rock" und "rock" sind derselbe Eintrag
            unique.setdefault(value.casefold(), value)
        values = sorted(unique.values(), key=str.casefold)
        entries = [BrowserEntry(f"Alle ({len(values)} {self.plural})", None)]
        entries += [BrowserEntry(v or "(Unbekannt)", v) for v in values]

        self._quiet = True
        self.store.splice(0, self.store.get_n_items(), entries)
        idx = 0
        if current is not None:
            for i, e in enumerate(entries):
                if e.value is not None and e.value.casefold() == current.casefold():
                    idx = i
                    break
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
        # Nutzer will einen Track analysieren und seine Cues bearbeiten
        "analyze-requested": (GObject.SignalFlags.RUN_FIRST, None, (object,)),
        # Nutzer will Dateien der Tracks neu einsortieren lassen
        "organize-requested": (GObject.SignalFlags.RUN_FIRST, None, (object,)),
        # Tracks wurden hier geändert (z. B. Favorit), zum Speichern
        "tracks-edited":    (GObject.SignalFlags.RUN_FIRST, None, (object,)),
    }

    def __init__(self, library):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.library = library          # dict: track_id -> Track
        self.context = None             # aktuell angezeigtes Sidebar-Item
        self._base = []                 # Tracks des aktuellen Kontexts
        self._indicator = DropIndicator()
        self._drag_ids = set()          # IDs der gerade gezogenen Tracks
        self._drag_text = ""

        # ----- oben: Browser-Spalten -----
        top = Gtk.Box(homogeneous=True)
        self.columns = []
        for index, (attr, title, plural) in enumerate(BROWSER_COLUMNS):
            col = BrowserColumn(title, plural)
            col.connect("value-changed", self._on_browser_changed, index)
            self.columns.append(col)
            top.append(col)

        # ----- unten: Track-Tabelle -----
        self.track_store = Gio.ListStore(item_type=Track)
        self.view = Gtk.ColumnView()
        sort_model = Gtk.SortListModel(model=self.track_store, sorter=self.view.get_sorter())
        self.selection = Gtk.MultiSelection(model=sort_model)
        self.view.set_model(self.selection)
        self._pos_column = None         # Spalte "#": Sortierung danach = Listenreihenfolge
        self._column_attrs = {}         # ColumnViewColumn -> Attribut (zum Speichern der Breiten)
        for spec in TRACK_COLUMNS:
            column = self._make_column(*spec)
            self._column_attrs[column] = spec[0]
            if spec[0] == "position":
                self._pos_column = column
            self.view.append_column(column)
        self._reset_sort()
        self.view.connect("activate", self._on_activate)

        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self._on_key)
        self.view.add_controller(keys)

        self._setup_context_menu()

        scroll = Gtk.ScrolledWindow(child=self.view)
        self.set_start_child(top)
        self.set_end_child(scroll)
        self.set_position(200)          # Höhe der Filtertabellen in Pixeln (siehe Einstellungen)
        self.set_resize_start_child(False)   # Filtertabellen behalten ihre Höhe beim Skalieren
        self.set_resize_end_child(True)      # die Track-Tabelle nimmt den Rest
        self.set_shrink_start_child(False)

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

    def _reset_sort(self):
        """Zurück zur Listenreihenfolge (aufsteigend nach "#")."""
        self.view.sort_by_column(self._pos_column, Gtk.SortType.ASCENDING)

    def clear(self):
        self.context = None
        self._base = []
        for col in self.columns:
            col.reset()
        self._refresh(0)

    def _tracks_for(self, item):
        lib = self.library
        if item.kind == "source" and item.key != PLAYLISTS:
            if item.key == LIBRARY:
                return list(lib.values())
            if item.key == GONE:                 # Tracks mit verkauften/verschenkten/verlorenen Exemplaren
                return [t for t in lib.values() if t.has_gone_copy()]
            return [t for t in lib.values() if t.has_owned_copy(item.key)]
        # Playlist, Ordner, Datumsgruppe oder Source "Playlists": über Referenzen
        return [lib[i] for i in collect_ids(item) if i in lib]

    def _refresh(self, start):
        """Berechnet die Browser-Spalten ab Index `start` und die Track-Tabelle neu."""
        tracks = self._base
        for i, col in enumerate(self.columns):
            attr = BROWSER_COLUMNS[i][0]
            if i >= start:
                col.set_values({v for t in tracks for v in values_of(t, attr)})
            sel = col.selected_value
            if sel is not None:
                wanted = sel.casefold()
                tracks = [t for t in tracks
                          if wanted in {v.casefold() for v in values_of(t, attr)}]
        self.track_store.splice(0, self.track_store.get_n_items(), tracks)

    def _on_browser_changed(self, col, index):
        self._refresh(index + 1)

    # ---------- Zustand der Track-Tabelle (für die Einstellungen) ----------
    def table_state(self):
        """Spaltenbreiten und primäre Sortierung als dict (JSON-tauglich)."""
        widths = {}
        for column, attr in self._column_attrs.items():
            width = column.get_fixed_width()
            if width > 0:
                widths[attr] = width
        state = {"widths": widths}
        sorter = self.view.get_sorter()
        if sorter is not None and sorter.get_n_sort_columns() > 0:
            attr = self._column_attrs.get(sorter.get_primary_sort_column())
            if attr:
                state["sort"] = {
                    "column": attr,
                    "descending": sorter.get_primary_sort_order() == Gtk.SortType.DESCENDING}
        return state

    def apply_table_state(self, state):
        """Stellt mit table_state() gesicherte Breiten und Sortierung wieder her."""
        if not isinstance(state, dict):
            return
        by_attr = {attr: column for column, attr in self._column_attrs.items()}
        for attr, width in (state.get("widths") or {}).items():
            if attr in by_attr and isinstance(width, int) and width > 0:
                by_attr[attr].set_fixed_width(width)
        sort = state.get("sort")
        if isinstance(sort, dict) and sort.get("column") in by_attr:
            order = Gtk.SortType.DESCENDING if sort.get("descending") else Gtk.SortType.ASCENDING
            self.view.sort_by_column(by_attr[sort["column"]], order)

    def shutdown(self):
        """Vor dem Schließen des Fensters aufrufen: hängt die Kontextmenüs ab."""
        for popover in self._popovers.values():
            popover.popdown()
            popover.unparent()

    # ---------- Track-Tabelle ----------
    def _make_column(self, attr, title, width, fmt, kind):
        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", self._on_cell_setup)
        factory.connect("bind", self._on_cell_bind, attr, fmt)

        # GObject-Eigenschaftsnamen verwenden Bindestriche statt Unterstrichen
        expr = Gtk.PropertyExpression.new(Track, None, attr.replace("_", "-"))
        if kind == "num":
            sorter = Gtk.NumericSorter.new(expr)
        elif kind == "text":
            sorter = Gtk.StringSorter.new(expr)
        else:                           # "natural" und "bool": eigener Vergleich
            key = natural_key if kind == "natural" else bool
            sorter = Gtk.CustomSorter.new(
                lambda a, b, _data, attr=attr, key=key:
                    _compare(key(getattr(a, attr)), key(getattr(b, attr))), None)

        col = Gtk.ColumnViewColumn(title=title, factory=factory, sorter=sorter, resizable=True)
        if width:
            col.set_fixed_width(width)
        else:
            col.set_expand(True)
        return col

    def _on_cell_setup(self, factory, list_item):
        label = Gtk.Label(xalign=0, hexpand=True, ellipsize=Pango.EllipsizeMode.END)
        list_item.set_child(label)

        drag = Gtk.DragSource(actions=Gdk.DragAction.COPY)
        drag.set_button(Gdk.BUTTON_PRIMARY)         # die rechte Taste öffnet nur das Kontextmenü
        drag.connect("prepare", self._on_drag_prepare, list_item)
        drag.connect("drag-begin", self._on_drag_begin)
        drag.connect("drag-end", self._on_drag_end)
        label.add_controller(drag)

        # Drop: Umsortieren innerhalb einer Playlist
        drop = Gtk.DropTarget.new(GObject.TYPE_STRING, Gdk.DragAction.COPY)
        drop.connect("motion", self._on_cell_motion, list_item)
        drop.connect("leave", self._on_cell_leave, list_item)
        drop.connect("drop", self._on_cell_drop, list_item)
        label.add_controller(drop)

        # Rechtsklick: Kontextmenü
        click = Gtk.GestureClick(button=3)
        click.connect("pressed", self._on_cell_right_click, list_item)
        label.add_controller(click)

    def _on_cell_bind(self, factory, list_item, attr, fmt):
        track = list_item.get_item()
        list_item.get_child().set_label(fmt(getattr(track, attr)))

    def _selected_tracks(self):
        bits = self.selection.get_selection()
        return [self.selection.get_item(bits.get_nth(i)) for i in range(bits.get_size())]

    def current_track(self):
        """Erster markierter Track, sonst die erste Zeile (für den Abspielen-Knopf)."""
        tracks = self._selected_tracks()
        if tracks:
            return tracks[0]
        return self.selection.get_item(0)

    # ---------- Drag & Drop ----------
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

    def _on_cell_motion(self, target, x, y, list_item):
        """Einfügelinie vor/hinter der Zeile, wenn hier umsortiert werden kann."""
        ctx = self.context
        row_track = list_item.get_item()
        if (ctx is None or ctx.kind != "playlist" or row_track is None or self._is_sorted()
                or not self._drag_ids or row_track.id in self._drag_ids):
            self._indicator.clear()
            return 0
        widget = target.get_widget()
        after = y > widget.get_height() / 2
        self._indicator.show(row_of(widget), "drop-after" if after else "drop-before")
        return Gdk.DragAction.COPY

    def _on_cell_leave(self, target, list_item):
        self._indicator.clear()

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

    def _on_cell_drop(self, target, value, x, y, list_item):
        """Tracks innerhalb einer Playlist umsortieren (nur ohne aktive Spaltensortierung)."""
        self._indicator.clear()
        ctx = self.context
        if (ctx is None or ctx.kind != "playlist" or not isinstance(value, str)
                or not value.startswith(TRACK_DND_PREFIX) or self._is_sorted()):
            return False
        row_track = list_item.get_item()
        if row_track is None:
            return False
        ids = [int(s) for s in value[len(TRACK_DND_PREFIX):].split(",") if s]
        if row_track.id in ids:
            return False
        after = y > target.get_widget().get_height() / 2        # untere Zeilenhälfte: dahinter
        return self._move_in_playlist(ctx, ids, row_track.id, after)

    def _move_in_playlist(self, playlist, ids, target_id, after):
        wanted = set(ids)
        moving = [i for i in playlist.track_ids if i in wanted]   # relative Reihenfolge bleibt
        rest = [i for i in playlist.track_ids if i not in wanted]
        if not moving or target_id not in rest:
            return False
        pos = rest.index(target_id) + (1 if after else 0)
        playlist.track_ids = rest[:pos] + moving + rest[pos:]
        self.show_item(playlist, keep_selection=True)
        self.emit("playlist-edited", playlist)
        return True

    # ---------- Entfernen / Löschen ----------
    def _remove_from_playlist(self, tracks):
        ctx = self.context
        if ctx is None or ctx.kind != "playlist":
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

    def _request_analyze(self, tracks):
        if tracks:
            self.emit("analyze-requested", tracks)

    def _request_organize(self, tracks):
        if tracks:
            self.emit("organize-requested", tracks)

    def _request_edit(self, tracks):
        if tracks:
            self.emit("edit-requested", tracks)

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
        group = Gio.SimpleActionGroup()
        actions = (
            ("edit", lambda a, p: self._request_edit(self._selected_tracks())),
            ("favorite", lambda a, p: self._toggle_favorite(self._selected_tracks())),
            ("analyze", lambda a, p: self._request_analyze(self._selected_tracks())),
            ("organize", lambda a, p: self._request_organize(self._selected_tracks())),
            ("remove", lambda a, p: self._remove_from_playlist(self._selected_tracks())),
            ("delete", lambda a, p: self._request_delete(self._selected_tracks())),
            ("unsort", lambda a, p: self._reset_sort()),
        )
        for name, cb in actions:
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", cb)
            group.add_action(action)
        self.view.insert_action_group("tracks", group)

        # je Menü ein eigenes, dauerhaft angehängtes Popover (siehe dnd.make_popover)
        self._popovers = {True: make_popover(self.view, self._build_menu(True)),
                          False: make_popover(self.view, self._build_menu(False))}

    @staticmethod
    def _build_menu(in_playlist):
        menu = Gio.Menu()
        edit = Gio.Menu()
        edit.append("Eigenschaften …", "tracks.edit")
        edit.append("Analyse und Cues …", "tracks.analyze")
        edit.append("Favorit ein/aus", "tracks.favorite")
        edit.append("Datei neu einsortieren", "tracks.organize")
        menu.append_section(None, edit)
        remove = Gio.Menu()
        if in_playlist:
            remove.append("Aus Playlist entfernen", "tracks.remove")
        remove.append("Aus Mediathek löschen …", "tracks.delete")
        menu.append_section(None, remove)
        view = Gio.Menu()
        view.append("Sortierung zurücksetzen (nach #)", "tracks.unsort")
        menu.append_section(None, view)
        return menu

    def _toggle_favorite(self, tracks):
        """Alle markierten Tracks zu Favoriten machen; sind sie schon alle Favoriten, aufheben."""
        if not tracks:
            return
        flag = not all(t.favorite for t in tracks)
        for track in tracks:
            track.favorite = flag
        if self.context is not None:
            self.show_item(self.context, keep_selection=True)
        self.emit("tracks-edited", tracks)

    def _on_cell_right_click(self, gesture, n_press, x, y, list_item):
        if list_item.get_item() is None:
            return
        gesture.set_state(Gtk.EventSequenceState.CLAIMED)    # die Liste soll den Klick nicht auch behandeln
        pos = list_item.get_position()
        if not self.selection.is_selected(pos):
            self.selection.select_item(pos, True)        # Rechtsklick markiert die Zeile

        ok, pt = gesture.get_widget().compute_point(self.view, Graphene.Point().init(x, y))
        if not ok:
            return
        rect = Gdk.Rectangle()
        rect.x, rect.y, rect.width, rect.height = int(pt.x), int(pt.y), 1, 1
        in_playlist = self.context is not None and self.context.kind == "playlist"
        popup_at(self._popovers[in_playlist], rect)

    def _on_activate(self, view, position):
        track = self.selection.get_item(position)
        if track is not None:
            self.emit("track-activated", track)
