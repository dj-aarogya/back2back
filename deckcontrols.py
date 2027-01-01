import math

import gi
gi.require_version("Gtk", "4.0")
from gi.repository import Gdk, Gtk, GLib

import beatgrid
import tips

SIZE_LABELS = {0.125: "⅛", 0.25: "¼", 0.5: "½"}


def size_label(beats):
    return SIZE_LABELS.get(beats, str(int(beats)))


def loop_label(deck, loop):
    """Beschriftung der Loop-Taste: Länge der laufenden Schleife in Beats (ohne Raster in Sekunden),
    sonst die Länge der nächsten Auto-Loop."""
    if loop is None:
        return size_label(deck.loop_beats)
    start, end = loop
    period = beatgrid.period_at(deck.grid, start) if deck.grid else None
    if not period:
        return f"{end - start:.1f} s"
    beats = (end - start) / period
    power = 2.0 ** round(math.log2(beats)) if beats > 0 else 0
    if power and abs(beats - power) < 0.03 * power:
        return size_label(power)
    return f"{beats:.1f}"


# Einrasten gilt für beide Decks gemeinsam; main setzt hier die Funktion, die es umschaltet
# (beide Decks, Einstellung „deck_snap“). Ohne sie gilt die Taste nur für ihr Deck.
SNAP = {"set": None}


def focus_for_typing_only(spin):
    """GTK setzt den Fokus auch bei „+“ und „−“ ins Textfeld, und die Tastenkürzel schweigen dann. Er geht danach
    dorthin zurück, wo er war; auch die Eingabetaste verlässt das Feld."""
    def leave(target=None):
        root = spin.get_root()
        if root is not None and root.get_focus() is not None and root.get_focus().is_ancestor(spin):
            root.set_focus(target)
        return GLib.SOURCE_REMOVE

    def pressed(_gesture, _n, x, y):
        text, at = spin.get_delegate(), spin.pick(x, y, Gtk.PickFlags.DEFAULT)
        if at is None or at is spin or at is text or at.is_ancestor(text):
            return
        before = spin.get_root().get_focus()
        if isinstance(before, Gtk.Editable):
            before = None                                   # war beim Tippen, hier oder in einem anderen Feld
        GLib.idle_add(leave, before, priority=GLib.PRIORITY_HIGH_IDLE)

    click = Gtk.GestureClick(button=0, propagation_phase=Gtk.PropagationPhase.CAPTURE)
    click.connect("pressed", pressed)
    spin.add_controller(click)
    spin.get_delegate().connect_after("activate", lambda _t: GLib.idle_add(leave) and None)


def pass_keys(popover):
    """Tastenkürzel des Hauptfensters auch bei offenem Popover; GTK behält die Tasten sonst darin. Beim Tippen
    in ein Textfeld bleiben sie dort, Escape und Tabulator immer."""
    def forward(controller, keyval, _code, _state):
        window = popover.get_root()
        if keyval in (Gdk.KEY_Escape, Gdk.KEY_Tab, Gdk.KEY_ISO_Left_Tab) or isinstance(window.get_focus(), Gtk.Editable):
            return False
        return controller.forward(window)

    controller = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.CAPTURE)
    controller.connect("key-pressed", forward)
    controller.connect("key-released", lambda c, *_args: c.forward(popover.get_root()) and None)    # auch beim Tippen
    popover.add_controller(controller)


class DeckControls(Gtk.Box):
    """Kompakte Bedienung: Loop an/aus (beschriftet mit der Länge in Beats), halbieren und
    verdoppeln, Memory-Cues."""

    def __init__(self, deck, player):
        super().__init__(spacing=4, margin_start=8)
        self._deck = deck
        self._player = player
        self._updating = False

        self._loop_label = Gtk.Label(label="4", width_chars=4)
        self._loop_label.add_css_class("numeric")
        self._loop_button = Gtk.ToggleButton(child=self._loop_label,
                                             tooltip_text="Loop an/aus (L); die Zahl ist die Länge in "
                                                          "Beats, ändern mit ½ und 2×")
        self._loop_button.connect("toggled", self._on_loop_toggled)
        tips.bind(self._loop_button, "loop_toggle")

        self.append(self._loop_button)
        for label, tip, action, callback in (
                ("½", "Loop halbieren (J)", "loop_halve", lambda: deck.resize_loop(0.5)),
                ("2×", "Loop verdoppeln (K)", "loop_double", lambda: deck.resize_loop(2.0)),
                ("◀ M", "Voriger Memory-Cue (,)", "memory_prev", lambda: deck.jump_memory(-1)),
                ("M", "Memory-Cue setzen (M); löschen, wenn auf Memory-Cue pausiert", "memory_add",
                 deck.add_memory_cue),
                ("M ▶", "Nächster Memory-Cue (.)", "memory_next", lambda: deck.jump_memory(1))):
            button = tips.bind(Gtk.Button(label=label, tooltip_text=tip), action)
            button.connect("clicked", lambda b, cb=callback: cb())
            self.append(button)

        # Einrasten (wie die Quantize-Taste am CDJ)
        self._snap_button = tips.bind(Gtk.ToggleButton(label="Q", tooltip_text=tips.SNAP_TIP), "snap")
        self._snap_button.connect("toggled", self._on_snap_toggled)
        self.append(self._snap_button)

        player.connect("loop-changed", lambda p: self.refresh())
        deck.connect(on_change=self.refresh)
        self.refresh()

    def refresh(self):
        self._updating = True
        self._loop_button.set_active(self._player.loop is not None)
        if self._player.loop is not None:
            self._loop_button.add_css_class("suggested-action")
        else:
            self._loop_button.remove_css_class("suggested-action")
        self._loop_label.set_label(loop_label(self._deck, self._player.loop))
        self._snap_button.set_active(self._deck.snap)
        if self._deck.snap:
            self._snap_button.add_css_class("suggested-action")
        else:
            self._snap_button.remove_css_class("suggested-action")
        self._updating = False

    def _on_snap_toggled(self, button):
        if self._updating:
            return
        if SNAP["set"] is not None:
            SNAP["set"](button.get_active())
        else:
            self._deck.snap = button.get_active()
        self.refresh()

    def _on_loop_toggled(self, button):
        if not self._updating:
            self._deck.toggle_loop()
            self.refresh()                       # Zustand an die tatsächliche Schleife angleichen
