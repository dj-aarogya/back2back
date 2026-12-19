"""Zwei Decks zum Vorbereiten von Übergängen: je Deck eine Spur (Titel, Abspielen, Zeit, Wellenform
mit Raster und Cues) und dazwischen ein Crossfader. Darunter der Editor (deckpanel.DeckPanel) des
aktiven Decks; Tastenkürzel wirken ebenfalls auf das aktive Deck.

Die Wellenformen der Spuren kommen aus dem Zwischenspeicher der Analyse oder werden im Hintergrund
berechnet. Beide Ausschnitte zeigen dieselbe Zeitspanne um die Abspielposition, sodass man sieht,
ob die Beats übereinanderliegen.
"""
import math
import threading

import gi
gi.require_version("Gtk", "4.0")
from gi.repository import Gtk, GLib, GObject, Pango

import analysis
from waveform import WaveformView

NAMES = ("A", "B")
WINDOW = 8.0                    # Sekunden im Ausschnitt der Spuren


def fmt_time(seconds):
    seconds = max(0.0, seconds)
    return f"{int(seconds // 60)}:{seconds % 60:04.1f}"


def crossfade_gains(x):
    """Lautstärkefaktoren (A, B) für die Fader-Stellung x (0 = nur A, 1 = nur B). Gleiche Leistung:
    in der Mitte klingen beide so laut wie einer allein (je etwa 71 %)."""
    x = max(0.0, min(1.0, x))
    return math.cos(x * math.pi / 2), math.sin(x * math.pi / 2)


class DeckStrip(Gtk.Box):
    """Eine Spur: Abspielen/Pause, Cue, Titel, Zeit und Wellenform des Decks. Bei Deck B steht die
    Kopfzeile unter der Wellenform, damit beide Wellenformen aneinanderliegen. Die Taste zur Wahl
    des Decks (select) setzt MixView an den Crossfader."""

    def __init__(self, index, deck, player, on_activate):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.index, self.deck, self.player = index, deck, player
        self._loaded = None                      # Track, dessen Wellenform gezeigt wird
        self._jobs = set()                       # Pfade, deren Wellenform gerade berechnet wird

        head = Gtk.Box(spacing=8)
        self.select = Gtk.ToggleButton(label=NAMES[index], tooltip_text=f"Deck {NAMES[index]} bearbeiten "
                                                                        "(Editor und Tastenkürzel)")
        self.select.add_css_class("deck-select")
        self.select.connect("toggled", self._on_select, on_activate)
        self._play = Gtk.Button(icon_name="media-playback-start-symbolic",
                                tooltip_text=f"Deck {NAMES[index]} abspielen / Pause")
        self._play.connect("clicked", lambda _b: self._toggle())
        self._cue = Gtk.Button(label="Cue", tooltip_text="Cue-Taste wie am CDJ: halten spielt ab dem Cue, "
                                                        "loslassen springt zurück")
        cue_click = Gtk.GestureClick(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        cue_click.connect("pressed", lambda *_a: self.deck.cue_press())
        cue_click.connect("released", lambda *_a: self.deck.cue_release())
        cue_click.connect("cancel", lambda *_a: self.deck.cue_release())
        self._cue.add_controller(cue_click)
        self._title = Gtk.Label(xalign=0, hexpand=True, ellipsize=Pango.EllipsizeMode.END)
        self._time = Gtk.Label(xalign=1, width_chars=16)
        self._time.add_css_class("numeric")
        for widget in (self._play, self._cue, self._title, self._time):    # select: am Crossfader
            head.append(widget)

        self.view = WaveformView(detail=True, window=WINDOW, height=72)
        self.view.connect("seek-requested", lambda _v, t: self._seek(t))
        self.view.connect("step-requested", lambda _v, direction, bar: deck.jump_beats(direction * (4 if bar else 1)))
        self.view.connect("scrub-changed", self._on_scrub)
        for widget in ((self.view, head) if index else (head, self.view)):
            self.append(widget)
        self._scrub_resume = False

        player.connect("track-changed", lambda _p: self._on_track_changed())
        player.connect("loop-changed", lambda _p: self.view.set_active_loop(player.loop))
        deck.connect(on_change=self._refresh_marks)
        self._on_track_changed()

    def _on_select(self, button, on_activate):
        if button.get_active():                  # aktives Deck hervorheben
            button.add_css_class("suggested-action")
            on_activate(self.index)
        else:
            button.remove_css_class("suggested-action")

    # ---------- Bedienung ----------
    def _toggle(self):
        if self.player.track is None:
            return
        self.deck.play_pause()                   # wie die Leertaste (übernimmt auch ein Cue-Vorhören)

    def _seek(self, seconds):
        track = self.player.track
        if track is None:
            return
        seconds = max(0.0, min(seconds, self.view.duration or seconds))
        if self.player.mode == "stopped":
            self.player.load_track(track, start=seconds)
        else:
            self.player.seek(seconds)

    def _on_scrub(self, _view, active):
        if active:
            self._scrub_resume = self.player.mode == "playing"
            if self._scrub_resume:
                self.player.toggle()
        elif self._scrub_resume:
            self._scrub_resume = False
            self.player.toggle()

    # ---------- Anzeige ----------
    def _on_track_changed(self):
        track = self.player.track
        if track is self._loaded:
            return
        self._loaded = track
        self._title.set_label("– leer –" if track is None
                              else (f"{track.artist} – {track.title}" if track.artist else track.title))
        self._title.set_tooltip_text(self._title.get_label())
        self.view.set_data(None, 0.0)
        self.view.message = "Keine Wellenform" if track is None else "Wellenform wird berechnet …"
        self._refresh_marks()
        if track is None or not track.path:
            return
        cached = analysis.load_cached_waveform(track.path)
        if cached is not None:
            self.view.set_data(*cached)
        else:
            self._compute(track)

    def _compute(self, track):
        path = track.path
        if path in self._jobs:
            return
        self._jobs.add(path)

        def worker():
            try:
                samples = analysis.decode_mono(path)
                result = analysis.analyze_samples(samples)
                analysis.save_cached_waveform(path, result["waveform"], result["duration"])
                data = (result["waveform"], result["duration"])
            except Exception:                    # an der Thread-Grenze: ohne Wellenform weiter
                data = None
            GLib.idle_add(done, data)

        def done(data):
            self._jobs.discard(path)
            if self._loaded is track:
                if data is not None:
                    self.view.set_data(*data)
                else:
                    self.view.message = "Wellenform nicht verfügbar"
                    self.view.queue_draw()
            return GLib.SOURCE_REMOVE

        threading.Thread(target=worker, daemon=True).start()

    def _refresh_marks(self):
        track = self.deck.track
        self.view.set_grid(track.grid if track else None)
        self.view.set_cues(track.cues if track else [])
        self.view.set_active_loop(self.player.loop)

    def tick(self):
        t = self.player.position() if self.player.track is not None else 0.0
        self.view.set_position(t)
        duration = self.view.duration or self.player.duration
        self._time.set_label(f"{fmt_time(t)} / {fmt_time(duration)}" if self.player.track else "")
        self._play.set_icon_name("media-playback-pause-symbolic" if self.player.mode == "playing"
                                 else "media-playback-start-symbolic")
        self._play.set_sensitive(self.player.track is not None)
        self._cue.set_sensitive(self.player.track is not None)


class MixView(Gtk.Box):
    """Spuren A und B mit Crossfader, darunter der Editor des aktiven Decks.

    decks: [(Deck, PlayerBar)] für A und B; panels: die Editoren dazu (oder None, wenn numpy/Cairo
    fehlen). Signal "active-changed" (int) meldet den Wechsel des aktiven Decks."""
    __gsignals__ = {"active-changed": (GObject.SignalFlags.RUN_FIRST, None, (int,))}

    def __init__(self, decks, panels, fader=0.0):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6,
                         margin_top=8, margin_start=12, margin_end=12)
        self.decks = decks
        self.active = 0
        self.strips = [DeckStrip(i, deck, player, self.set_active) for i, (deck, player) in enumerate(decks)]

        # Senkrechter Crossfader neben den Spuren: oben nur A, unten nur B
        self.fader = Gtk.Scale.new_with_range(Gtk.Orientation.VERTICAL, 0.0, 1.0, 0.01)
        self.fader.set_draw_value(False)
        self.fader.set_vexpand(True)
        self.fader.add_mark(0.5, Gtk.PositionType.RIGHT, None)
        self.fader.set_value(fader)
        self.fader.set_tooltip_text("Crossfader: oben nur A, unten nur B. Doppelklick: Mitte")
        self.fader.connect("value-changed", lambda _s: self.apply_fader())
        center = Gtk.GestureClick()
        center.connect("pressed", lambda _g, n, _x, _y: n == 2 and self.fader.set_value(0.5))
        self.fader.add_controller(center)
        fader_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        fader_box.append(self.strips[0].select)          # Deck wählen: A oben, B unten
        fader_box.append(self.fader)
        fader_box.append(self.strips[1].select)
        tracks = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, hexpand=True)
        tracks.append(self.strips[0])
        tracks.append(self.strips[1])
        mix = Gtk.Box(spacing=8)
        mix.append(fader_box)
        mix.append(tracks)
        self.append(mix)

        self.editors = Gtk.Stack(transition_type=Gtk.StackTransitionType.NONE)
        for i, panel in enumerate(panels):
            if panel is not None:
                self.editors.add_named(panel, NAMES[i])
        self.append(Gtk.Separator(margin_top=4))
        self.append(self.editors)

        for _deck, player in decks:
            player.connect("track-changed", lambda _p: self.apply_fader())
        self.strips[0].select.set_active(True)
        for strip in self.strips[1:]:
            strip.select.set_group(self.strips[0].select)
        self.apply_fader()
        GLib.timeout_add(40, self._tick)

    def set_active(self, index):
        if index == self.active and self.strips[index].select.get_active():
            return
        self.active = index
        if not self.strips[index].select.get_active():
            self.strips[index].select.set_active(True)
        if self.editors.get_child_by_name(NAMES[index]) is not None:
            self.editors.set_visible_child_name(NAMES[index])
        self.emit("active-changed", index)

    def apply_fader(self):
        """Crossfader auf die Player anwenden. Ist Deck B leer, spielt A immer voll."""
        a, b = crossfade_gains(self.fader.get_value())
        if self.decks[1][1].track is None:
            a = 1.0
        self.decks[0][1].set_gain(a)
        self.decks[1][1].set_gain(b)

    def _tick(self):
        if self.get_mapped():
            for strip in self.strips:
                strip.tick()
        return GLib.SOURCE_CONTINUE
