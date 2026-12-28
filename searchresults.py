"""Kleine Ergebnisliste der Suche über mehrere Sources: Cover, Titel, Artist, Album.

Die Liste sitzt zwischen Suchfeld und Track-Tabelle. Aus ihr lassen sich Tracks wie aus der
Tabelle auf Playlists der Sidebar ziehen; Doppelklick lädt sie ins Deck, der Rechtsklick bietet
Eigenschaften und "Datei anzeigen".
"""
import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Graphene", "1.0")
from gi.repository import Gdk, Gio, GObject, Graphene, Gtk, Pango

from coverstrip import CoverStrip
from dnd import enable_header_drag, make_popover, popup_at, set_drag_card
from models import Track
from sourcelist import TRACK_DND_PREFIX

LIST_HEIGHT = 190


class SearchResults(Gtk.Box):
    __gsignals__ = {
        "track-activated": (GObject.SignalFlags.RUN_FIRST, None, (object,)),
        "edit-requested": (GObject.SignalFlags.RUN_FIRST, None, (object,)),
        "reveal-requested": (GObject.SignalFlags.RUN_FIRST, None, (object,)),
    }

    def __init__(self):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.store = Gio.ListStore.new(Track)
        self.selection = Gtk.MultiSelection.new(self.store)
        self.view = Gtk.ColumnView(model=self.selection, show_row_separators=True,
                                   single_click_activate=False)
        self.view.connect("activate", self._on_activate)

        self._add_cover_column()
        for title, attr, width, expand in (("Titel", "title", 260, True),
                                           ("Artist", "artist", 180, True),
                                           ("Album", "album", 180, True)):
            self._add_text_column(title, attr, width, expand)
        enable_header_drag(self.view, self.view.get_columns().get_item(1))

        self.append(Gtk.ScrolledWindow(child=self.view, min_content_height=LIST_HEIGHT,
                                       max_content_height=LIST_HEIGHT, vexpand=False))
        self._drag_text = ""
        self.drag_ids = set()            # IDs der gerade aus dieser Liste gezogenen Tracks

        menu = Gio.Menu()
        menu.append("Eigenschaften …", "results.edit")
        menu.append("Datei anzeigen", "results.reveal")
        group = Gio.SimpleActionGroup()
        for name, signal in (("edit", "edit-requested"), ("reveal", "reveal-requested")):
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", lambda a, p, signal=signal: self._emit_selected(signal))
            group.add_action(action)
        self.view.insert_action_group("results", group)
        self._popover = make_popover(self.view, menu)

    # ---------- Daten ----------
    def set_tracks(self, tracks):
        self.store.splice(0, self.store.get_n_items(), list(tracks))

    def selected_tracks(self):
        bits = self.selection.get_selection()
        return [self.selection.get_item(bits.get_nth(i)) for i in range(bits.get_size())]

    def shutdown(self):
        self._popover.popdown()
        self._popover.unparent()

    # ---------- Spalten ----------
    def _add_cover_column(self):
        factory = Gtk.SignalListItemFactory()

        def setup(f, list_item):
            strip = CoverStrip()
            list_item.set_child(strip)
            self._attach(strip, list_item)

        factory.connect("setup", setup)
        factory.connect("bind", lambda f, li: li.get_child().show_track(li.get_item()))
        factory.connect("unbind", lambda f, li: li.get_child().show_sources([]))
        column = Gtk.ColumnViewColumn(title="", factory=factory)
        column.set_fixed_width(80)
        self.view.append_column(column)

    def _add_text_column(self, title, attr, width, expand):
        factory = Gtk.SignalListItemFactory()

        def setup(f, list_item):
            label = Gtk.Label(xalign=0, hexpand=True, ellipsize=Pango.EllipsizeMode.END,
                              margin_start=4, margin_end=4)
            list_item.set_child(label)
            self._attach(label, list_item)

        factory.connect("setup", setup)
        factory.connect("bind", lambda f, li: li.get_child().set_label(
            getattr(li.get_item(), attr) or ""))
        column = Gtk.ColumnViewColumn(title=title, factory=factory, expand=expand, resizable=True)
        column.set_fixed_width(width)
        self.view.append_column(column)

    # ---------- Ziehen, Rechtsklick, Doppelklick ----------
    def _attach(self, widget, list_item):
        drag = Gtk.DragSource(actions=Gdk.DragAction.COPY)
        drag.set_button(Gdk.BUTTON_PRIMARY)
        drag.connect("prepare", self._on_drag_prepare, list_item)
        drag.connect("drag-begin", lambda s, d: set_drag_card(d, self._drag_text or "Track"))
        drag.connect("drag-end", lambda s, d, delete: self.drag_ids.clear())
        widget.add_controller(drag)

        click = Gtk.GestureClick(button=Gdk.BUTTON_SECONDARY)
        click.connect("pressed", self._on_right_click, list_item)
        widget.add_controller(click)

    def _on_drag_prepare(self, source, x, y, list_item):
        track = list_item.get_item()
        if track is None:
            return None
        if self.selection.is_selected(list_item.get_position()):
            ids = [t.id for t in self.selected_tracks()]
        else:
            ids = [track.id]
        self._drag_text = track.title if len(ids) == 1 else f"{len(ids)} Tracks"
        self.drag_ids = set(ids)
        text = TRACK_DND_PREFIX + ",".join(str(i) for i in ids)
        return Gdk.ContentProvider.new_for_value(GObject.Value(GObject.TYPE_STRING, text))

    def _on_right_click(self, gesture, n_press, x, y, list_item):
        gesture.set_state(Gtk.EventSequenceState.CLAIMED)
        position = list_item.get_position()
        if not self.selection.is_selected(position):
            self.selection.select_item(position, True)
        ok, point = gesture.get_widget().compute_point(self.view, Graphene.Point().init(x, y))
        if not ok:
            return
        rect = Gdk.Rectangle()
        rect.x, rect.y, rect.width, rect.height = int(point.x), int(point.y), 1, 1
        popup_at(self._popover, rect)

    def _on_activate(self, view, position):
        track = self.selection.get_item(position)
        if track is not None:
            self.emit("track-activated", track)

    def _emit_selected(self, signal):
        tracks = self.selected_tracks()
        if tracks:
            self.emit(signal, tracks)