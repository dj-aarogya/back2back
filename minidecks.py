"""Minimierte Decks: eine schmale Leiste statt der großen Spuren (mixview.MixView). Je Deck Wahl,
Abspielen/Pause, Cue, Sync, Titel, Zeit und Übersicht; dazwischen der Crossfader, rechts der Umschalter
1/2 Decks, die Lautstärke (Regler im Popover) und die Taste zum Aufklappen.

Nur eine zweite Ansicht: Regler und Tasten teilen sich Werte und Zustand mit denen der großen Decks,
bedient wird über die DeckStrips. Tempo, Keylock und Loops gelten unverändert weiter.
"""
import gi
gi.require_version("Gtk", "4.0")
from gi.repository import Gdk, Gtk, GObject, Pango

import tips
from coverstrip import DeckCover
from waveform import WaveformView

SHARED = GObject.BindingFlags.BIDIRECTIONAL | GObject.BindingFlags.SYNC_CREATE
VOLUME_STEP = 5                 # Mausrad über dem Lautsprecher: so viel je Raste


class MiniDeck(Gtk.Box):
    """Ein Deck in der schmalen Leiste; strip: der DeckStrip desselben Decks."""

    def __init__(self, strip, name, on_activate, on_drop=None):
        super().__init__(spacing=8, hexpand=True)
        self._strip = strip
        self.select = Gtk.ToggleButton(label=name, valign=Gtk.Align.CENTER,
                                       tooltip_text=strip.select.get_tooltip_text())
        self.select.add_css_class("deck-select")
        tips.bind(self.select, "switch_deck")
        self.play, self.cue = strip.make_play_button(), strip.make_cue_button()
        self.sync = tips.bind(Gtk.ToggleButton(label="S"), "sync")
        self.cover = DeckCover(34)
        strip.covers.append(self.cover)
        self.title = Gtk.Label(xalign=0, hexpand=True, width_chars=5, max_width_chars=5,
                               ellipsize=Pango.EllipsizeMode.END)
        self.time = strip.make_time_label()
        head = Gtk.Box(spacing=8)
        head.append(self.title)
        head.append(self.time)
        self.overview = WaveformView(detail=False, height=16)
        self.overview.connect("seek-requested", lambda _v, t: strip.seek(t))
        middle = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3, hexpand=True,
                         valign=Gtk.Align.CENTER)
        middle.append(head)
        middle.append(self.overview)
        for button in (self.play, self.cue, self.sync):
            button.set_valign(Gtk.Align.CENTER)
        for widget in (self.select, self.play, self.cue, self.sync, self.cover, middle):
            self.append(widget)
        strip.watch_touch(self, on_activate)
        if on_drop is not None:
            strip.accept_tracks(self, on_drop)

    def show_active(self, active):
        self.select.set_active(active)
        (self.select.add_css_class if active else self.select.remove_css_class)("suggested-action")

    def tick(self):
        position = self._strip.position()
        self.overview.move(position)
        self.time.set_label(self._strip.time_text(position, short=True))
        self._strip.show_state(self.play, self.cue)


def mute_on_right_click(widget, mute):
    """Rechtsklick auf widget schaltet mute (Umschalttaste) um."""
    click = Gtk.GestureClick(button=Gdk.BUTTON_SECONDARY, propagation_phase=Gtk.PropagationPhase.CAPTURE)

    def pressed(gesture, *_a):
        gesture.set_state(Gtk.EventSequenceState.CLAIMED)       # sonst springt der Regler zum Mauszeiger
        mute.set_active(not mute.get_active())
    click.connect("pressed", pressed)
    widget.add_controller(click)


class MiniDecks(Gtk.Box):
    """Die ganze Leiste. fader, volume: Adjustments der großen Regler; mute, two: deren Umschalttasten;
    on_expand(): Decks wieder groß zeigen; toggle_sync(Index): Sync des Decks an/aus."""

    def __init__(self, strips, names, set_active, fader, volume, mute, two, on_expand, toggle_sync,
                 on_drop=None):
        super().__init__(spacing=14, hexpand=True)
        self.decks = [MiniDeck(strip, name, set_active, on_drop) for strip, name in zip(strips, names)]
        for i, deck in enumerate(self.decks):
            strips[i].add_overview(deck.overview, deck.title)
            # Klick auf die schon gewählte Taste soll sie nicht ausschalten: danach Zustand zeigen
            deck.select.connect("clicked", lambda _b, i=i: (set_active(i), self.show_active(i)))
            deck.sync.connect("clicked", lambda _b, i=i: toggle_sync(i))      # zeigt danach show_sync

        self.fader = Gtk.Scale(orientation=Gtk.Orientation.HORIZONTAL, adjustment=fader, draw_value=False,
                               has_origin=False, focus_on_click=False, valign=Gtk.Align.CENTER,
                               tooltip_text="Crossfader: links nur A, rechts nur B. Doppelklick: Mitte")
        self.fader.set_size_request(110, -1)
        self.fader.add_mark(0.5, Gtk.PositionType.BOTTOM, None)
        center = Gtk.GestureClick()
        center.connect("pressed", lambda _g, n, _x, _y: n == 2 and fader.set_value(0.5))
        self.fader.add_controller(center)

        self.two = Gtk.ToggleButton(label="2", tooltip_text="Zweites Deck mit Crossfader ein-/ausblenden")
        tips.bind(self.two, "two_decks")
        two.bind_property("active", self.two, "active", SHARED)

        scale = Gtk.Scale(orientation=Gtk.Orientation.VERTICAL, adjustment=volume, inverted=True,
                          draw_value=False, halign=Gtk.Align.CENTER)
        scale.set_size_request(-1, 130)
        self.volume = Gtk.MenuButton(popover=Gtk.Popover(child=scale), direction=Gtk.ArrowType.UP,
                                     tooltip_text="Lautstärke; Mausrad: direkt ändern, Rechtsklick: stumm")
        mute_on_right_click(self.volume, mute)
        mute_on_right_click(scale, mute)
        wheel = Gtk.EventControllerScroll(flags=Gtk.EventControllerScrollFlags.VERTICAL
                                          | Gtk.EventControllerScrollFlags.DISCRETE)
        wheel.connect("scroll", lambda _c, _dx, dy: volume.set_value(
            volume.get_value() - dy * VOLUME_STEP) or Gdk.EVENT_STOP)
        self.volume.add_controller(wheel)

        expand = Gtk.Button(icon_name="pan-up-symbolic", tooltip_text="Decks groß zeigen")
        tips.bind(expand, "minimize_decks")
        expand.connect("clicked", lambda _b: on_expand())

        buttons = Gtk.Box(spacing=6, valign=Gtk.Align.CENTER)
        for widget in (self.two, self.volume, expand):
            buttons.append(widget)
        for widget in (self.decks[0], self.fader, self.decks[1], buttons):
            self.append(widget)

    def show_active(self, index):
        for i, deck in enumerate(self.decks):
            deck.show_active(i == index)

    def show_two(self, two):
        for deck in self.decks:
            deck.sync.set_visible(two)
        self.decks[0].select.set_visible(two)
        self.fader.set_visible(two)
        self.decks[1].set_visible(two)

    def show_sync(self, index, source):
        """Sync-Taste des Decks wie die große (source)."""
        button = self.decks[index].sync
        button.set_active(source.get_active())
        button.set_sensitive(source.get_sensitive())
        button.set_tooltip_text(source.get_tooltip_text())
        (button.add_css_class if source.get_active() else button.remove_css_class)("suggested-action")

    def show_volume_icon(self, icon, muted):
        self.volume.set_icon_name(icon)
        (self.volume.add_css_class if muted else self.volume.remove_css_class)("b2b-muted")

    def tick(self):
        for deck in self.decks:
            if deck.get_visible():
                deck.tick()
