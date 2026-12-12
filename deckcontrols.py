import gi
gi.require_version("Gtk", "4.0")
from gi.repository import Gtk

from deck import LOOP_SIZES

SIZE_LABELS = {0.125: "⅛", 0.25: "¼", 0.5: "½"}


def size_label(beats):
    return SIZE_LABELS.get(beats, str(int(beats)))


class DeckControls(Gtk.Box):
    """Kompakte Bedienung für die Player-Leiste: Loop an/aus samt Länge, Memory-Cues."""

    def __init__(self, deck, player):
        super().__init__(spacing=4, margin_start=8)
        self._deck = deck
        self._player = player
        self._updating = False

        self._loop_button = Gtk.ToggleButton(label="Loop", tooltip_text="Loop an/aus (L)")
        self._loop_button.connect("toggled", self._on_loop_toggled)
        self._size = Gtk.DropDown.new_from_strings([size_label(s) for s in LOOP_SIZES])
        self._size.set_tooltip_text("Länge der Loop in Beats")
        self._size.connect("notify::selected", self._on_size)

        self.append(self._loop_button)
        self.append(self._size)
        for label, tip, callback in (
                ("½", "Loop halbieren (J oder Ö)", lambda: deck.resize_loop(0.5)),
                ("2×", "Loop verdoppeln (K oder Ä)", lambda: deck.resize_loop(2.0)),
                ("◀ M", "Voriger Memory-Cue (,)", lambda: deck.jump_memory(-1)),
                ("M", "Memory-Cue setzen (M)", deck.add_memory_cue),
                ("M ▶", "Nächster Memory-Cue (.)", lambda: deck.jump_memory(1))):
            button = Gtk.Button(label=label, tooltip_text=tip)
            button.connect("clicked", lambda b, cb=callback: cb())
            self.append(button)

        player.connect("loop-changed", lambda p: self.refresh())
        deck.connect(on_change=self.refresh)
        self.refresh()

    def refresh(self):
        self._updating = True
        self._loop_button.set_active(self._player.loop is not None)
        nearest = min(range(len(LOOP_SIZES)), key=lambda i: abs(LOOP_SIZES[i] - self._deck.loop_beats))
        self._size.set_selected(nearest)
        self._updating = False

    def _on_loop_toggled(self, button):
        if not self._updating:
            self._deck.toggle_loop()
            self.refresh()                       # Zustand an die tatsächliche Schleife angleichen

    def _on_size(self, dropdown, _pspec):
        if not self._updating:
            self._deck.set_loop_beats(LOOP_SIZES[dropdown.get_selected()])