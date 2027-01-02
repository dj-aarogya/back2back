"""Die Decks unten im Fenster (statt einer Player-Leiste): je Deck eine Spur mit Abspielen/Pause,
Cue, Titel, Zeit, Loop- und Memory-Cue-Tasten, einer Übersicht des ganzen Tracks und einem
Ausschnitt um die Abspielposition. Mit zwei Decks liegen die Ausschnitte von A und B direkt
untereinander, links daneben der Crossfader mit den Tasten zur Wahl des aktiven Decks. Der Editor
(deckpanel.DeckPanel) zeigt das aktive Deck; Tastenkürzel wirken ebenfalls darauf.

Die Wellenformen kommen aus dem Zwischenspeicher der Analyse oder werden beim ersten Laden eines
Tracks im Hintergrund berechnet. Beide Ausschnitte zeigen dieselbe Zeitspanne, sodass man sieht, ob
die Beats übereinanderliegen.

Sync (MixView.set_sync): ein Deck folgt dem anderen über die Beatgrids (Rechnung in beatsync).
"""
import math
import threading
import time

import gi
gi.require_version("Gtk", "4.0")
from gi.repository import Gdk, Gtk, GLib, GObject, Pango

import analysis
import beatsync
import coverstrip
import keys
import minidecks
from deckcontrols import DeckControls, focus_for_typing_only, pass_keys
from dnd import text_drop_target
import tips
from waveform import WaveformView, zoom_on_scroll

NAMES = ("A", "B")
WINDOW = 8.0                    # Sekunden im Ausschnitt der Spuren (Standard)
ZOOM_RANGE = (2.0, 30.0)        # so weit lässt sich der Ausschnitt zoomen (Sekunden)
PITCH_RANGES = (8, 16)          # Bereiche des Pitch-Faders in Prozent
PITCH_LIMIT = 50                # Tempo höchstens so viel % schneller/langsamer (Eingabe, Sync)
NUDGE = 0.04                    # Anschieben/Abbremsen: so viel schneller/langsamer, solange gedrückt
SYNC_DEADBAND = (0.004, 0.001)  # Sync: ab diesem Versatz (s) nachführen, bis er unter dem zweiten liegt
SYNC_TEMPO_STEP = 0.005         # Sync: Tempo des folgenden Decks erst ab so viel % Unterschied nachführen
SYNC_TEMPO_JUMP = 0.5           # ab so viel % gilt es als Sprung (danach SYNC_HOLD warten)
SYNC_TEMPO_INTERVAL = 0.2       # s: so oft folgt das Tempo höchstens kleinen Änderungen (dynamisches Raster)
SYNC_HOLD = 0.35                # s nach einer Tempoänderung warten, bis sie hörbar ist und gemessen wird
SYNC_LEAD = 0.03                # s Spielraum für einen Start im Takt (über die Verzögerung der Engine hinaus)
CSS = b"""
.deck-nudge { min-height: 20px; min-width: 0; padding: 0 4px; }
"""
_css_done = False


def _install_css():
    global _css_done
    if not _css_done and Gdk.Display.get_default() is not None:
        provider = Gtk.CssProvider()
        provider.load_from_data(CSS, -1)
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), provider,
                                                  Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        _css_done = True
COVER_SIZE = 84                 # Cover neben den Wellenformen (Pixel), so hoch wie beide
MINI_INTERVAL = 0.08            # s: so oft frischt die schmale Leiste Zeit und Übersicht auf
RATE_DELAY = 60                 # ms: Fader-Bewegungen gesammelt an den Player geben


def fmt_time(seconds):
    seconds = max(0.0, seconds)
    return f"{int(seconds // 60)}:{seconds % 60:04.1f}"


def crossfade_gains(x):
    """Lautstärkefaktoren (A, B) für die Fader-Stellung x (0 = nur A, 1 = nur B). Gleiche Leistung:
    in der Mitte klingen beide so laut wie einer allein (je etwa 71 %)."""
    x = max(0.0, min(1.0, x))
    return math.cos(x * math.pi / 2), math.sin(x * math.pi / 2)


class _WaveformJobs:
    """Wellenformen im Hintergrund berechnen: eine nach der anderen, die zuletzt angeforderte
    zuerst, mit niedriger Priorität. Lädt man rasch nacheinander, liefen sonst mehrere
    Dekodierungen gleichzeitig weiter (auch für längst ersetzte Tracks) – unter dieser Last setzte
    die Wiedergabe aus. Anfragen, die keiner mehr braucht, entfallen."""

    def __init__(self):
        self._lock = threading.Lock()
        self._pending = {}                       # Pfad -> [(wanted, done)], in Reihenfolge der Anfrage
        self._running = False

    def request(self, path, wanted, done):
        """wanted(): wird die Wellenform noch gebraucht (aus dem Hintergrund-Thread gefragt)?
        done(data): im GTK-Thread, data = (Wellenform, Dauer) oder None."""
        with self._lock:
            waiting = self._pending.pop(path, [])
            self._pending[path] = waiting + [(wanted, done)]     # ans Ende = als Nächstes dran
            if self._running:
                return
            self._running = True
        threading.Thread(target=self._work, daemon=True).start()

    def _work(self):
        analysis.background_priority()
        while True:
            with self._lock:
                if not self._pending:
                    self._running = False
                    return
                path = next(reversed(self._pending))
                waiting = self._pending.pop(path)
            needed = [(wanted, done) for wanted, done in waiting if wanted()]
            for _wanted, done in waiting:
                if (_wanted, done) not in needed:
                    GLib.idle_add(done, False, priority=GLib.PRIORITY_DEFAULT)
            if not needed:
                continue
            try:
                samples = analysis.decode_mono(path)
                result = analysis.analyze_samples(samples)
                analysis.save_cached_waveform(path, result["waveform"], result["duration"])
                data = (result["waveform"], result["duration"])
            except Exception:                    # an der Thread-Grenze: ohne Wellenform weiter
                data = None
            for _wanted, done in needed:
                GLib.idle_add(done, data, priority=GLib.PRIORITY_DEFAULT)


_waveform_jobs = _WaveformJobs()


class DeckStrip(Gtk.Box):
    """Eine Spur: Kopfzeile (Abspielen/Pause, Cue, Cover, Titel, Zeit, Tempo, Keylock falls
    umschaltbar, Loop- und Memory-Cue-Tasten), Übersicht und Ausschnitt der Wellenform, rechts daneben der Pitch-Fader.
    Bei Deck B steht alles in umgekehrter Reihenfolge, damit die Ausschnitte von A und B
    aneinanderliegen. Die Taste zur Wahl des Decks (select) setzt MixView an den Crossfader.

    tempo: {"range": 8 oder 16, "keylock": bool} zum Start; on_tempo(index, tempo) meldet
    Änderungen daran (zum Speichern)."""

    def __init__(self, index, deck, player, on_activate, tempo=None, on_tempo=None, on_zoom=None,
                 on_pitch_user=None, on_drop=None, on_remaining=None):
        super().__init__(spacing=6)
        tempo = dict(tempo or {})
        self._on_tempo = on_tempo or (lambda i, t: None)
        self._on_pitch_user = on_pitch_user or (lambda i: None)
        self._bend = 0.0                         # Sync: kleine Tempo-Korrektur, um im Takt zu bleiben
        self._percent = 0.0                      # Tempo in % (kann über den Bereich des Faders gehen)
        self._showing = False                    # Fader/Eingabe werden gerade nachgeführt
        self._range = tempo.get("range") if tempo.get("range") in PITCH_RANGES else PITCH_RANGES[0]
        self._rate_pending = False
        self._nudge = 0.0                        # Anschieben (+) / Abbremsen (−), solange gedrückt
        _install_css()
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, hexpand=True)
        self.index, self.deck, self.player = index, deck, player
        self._loaded_path = None
        self._loaded = None                      # Track, dessen Wellenform gezeigt wird
        self.local_bpm = None                    # Sync: zuletzt bestimmtes Tempo an der Stelle (BPM)
        self._jobs = set()                       # Pfade, deren Wellenform angefragt ist

        self.head = head = Gtk.Box(spacing=8)
        self.select = Gtk.ToggleButton(label=NAMES[index], tooltip_text=f"Deck {NAMES[index]} anwählen; "
                                       "die Taste wechselt zwischen A und B")
        tips.bind(self.select, "switch_deck")
        self.select.add_css_class("deck-select")
        self.select.connect("toggled", self._on_select, on_activate)
        self._play, self._cue = self.make_play_button(), self.make_cue_button()
        self.covers = [coverstrip.DeckCover(COVER_SIZE)]    # dazu das der schmalen Leiste
        self._title = Gtk.Label(xalign=0, hexpand=True, width_chars=5, ellipsize=Pango.EllipsizeMode.END)
        self.remaining = False                   # Restzeit statt gespielter Zeit (setzt MixView)
        self._on_remaining = on_remaining
        self._time = self.make_time_label()
        self._time.set_width_chars(16)

        # Pitch-Fader wie am CDJ: oben langsamer, unten schneller; Mitte = Originaltempo
        self.pitch = Gtk.Scale.new_with_range(Gtk.Orientation.VERTICAL, -self._range, self._range, 0.01)
        self.pitch.set_draw_value(False)
        self.pitch.set_has_origin(False)         # nur der Regler, keine Füllung bis zum Wert
        self.pitch.set_focus_on_click(False)     # Pfeiltasten bleiben bei der Tabelle
        self.pitch.set_vexpand(True)
        self.pitch.set_increments(0.05, 1.0)
        self.pitch.set_round_digits(-1)          # nicht auf 0,01 % runden: Sync setzt genaue Werte
        self.pitch.add_mark(0.0, Gtk.PositionType.LEFT, None)
        self.pitch.set_value(0.0)
        self.pitch.set_tooltip_text("Tempo. Doppelklick: zurücksetzen")
        self.pitch.connect("value-changed", self._on_fader)
        reset = Gtk.GestureClick()
        reset.connect("pressed", lambda _g, n, _x, _y: n == 2 and self.reset_pitch())
        self.pitch.add_controller(reset)

        # Tempo-Anzeige (Prozent und gespielte BPM); Klick: genauer Wert, Bereich, Originaltempo
        self._tempo_label = Gtk.Label(justify=Gtk.Justification.CENTER, width_chars=7)
        self._tempo_label.add_css_class("numeric")
        self._tempo = Gtk.MenuButton(child=self._tempo_label, popover=self._tempo_popover(),
                                     tooltip_text="Tempo: genauer Wert, Bereich des Faders")
        self._tempo_text = None
        self.keylock = Gtk.ToggleButton(label="Key", active=bool(tempo.get("keylock", True)),
                                        tooltip_text="Keylock: Tonhöhe beim Ändern des Tempos halten; "
                                                     "aus: wie Vinyl, schneller klingt höher")
        tips.bind(self.keylock, "keylock")
        # Taste nur zeigen, wenn der Player das Umschalten kann
        self.keylock.set_visible(getattr(player, "keylock_available", lambda: False)())
        player.set_keylock(self.keylock.get_active())
        if not getattr(player, "tempo_available", lambda: True)():
            for widget in (self.pitch, self._tempo):
                widget.set_sensitive(False)
                widget.set_tooltip_text("Tempo ändern nicht möglich: GStreamer fehlt")
        self.keylock.connect("toggled", self._on_keylock)

        for widget in (self._play, self._cue, self._title, self._time,
                       DeckControls(deck, player), self.keylock):        # select: am Crossfader
            head.append(widget)

        self.overview = WaveformView(detail=False, height=20)
        self.view = WaveformView(detail=True, window=WINDOW, height=60)
        self._more_overviews, self._titles = [], [self._title]      # dazu die der schmalen Leiste
        self._views = [self.overview, self.view]
        self.view.set_vexpand(True)              # füllt die Höhe, wenn die Tasten rechts mehr brauchen
        self._window_seconds, self._window_rate = WINDOW, 1.0
        for view in (self.overview, self.view):
            view.connect("seek-requested", lambda _v, t: self.seek(t))
            view.connect("scrub-changed", self._on_scrub)
        self.view.connect("step-requested", self._on_step)
        self.view.playing = lambda: self.player.mode == "playing"
        self.view.set_tooltip_text("Klick: Beat vor/zurück (Umschalt: Takt) · Ziehen: verschieben · "
                                   "Rechtsklick: hierhin · +/− oder Mausrad: zoomen")
        if on_zoom is not None:                  # beide Decks gemeinsam
            zoom_on_scroll(self.view, on_zoom)
        waves = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, hexpand=True)
        for widget in ((self.view, self.overview) if index else (self.overview, self.view)):
            waves.append(widget)
        body = Gtk.Box(spacing=6)                # links das Cover, daneben beide Wellenformen
        body.append(self.covers[0])
        body.append(waves)
        for widget in ((body, head) if index else (head, body)):
            content.append(widget)
        self.append(content)
        self.append(self.pitch)

        # Tracks aus der Tabelle oder den Suchtreffern auf die Spur ziehen = in dieses Deck laden.
        # text_drop_target lässt Dateien aus dem Dateimanager durch (die importiert das Fenster).
        if on_drop is not None:
            self.accept_tracks(self, on_drop)

        # Für die rechte Spalte (setzt MixView): Details-Taste, Tempo, Abbremsen/Sync/Anschieben;
        # bei B in umgekehrter Reihenfolge
        # hexpand der Sync-Taste nur innerhalb der Reihe: ausdrücklich gesetzt, gibt die Reihe es nicht
        # nach oben weiter (sonst wüchse die ganze rechte Spalte mit dem Fenster in die Breite)
        nudge = Gtk.Box(spacing=4, hexpand=False)
        self.sync = tips.bind(Gtk.ToggleButton(label="Sync", hexpand=True), "sync")
        self.sync.add_css_class("deck-nudge")
        # Dreiecke (wie die Pitch-Bend-Tasten am CDJ): links abbremsen, rechts anschieben
        for icon, factor, tip in (("pan-start-symbolic", -NUDGE, "Abbremsen: langsamer, solange gedrückt"),
                                  ("pan-end-symbolic", NUDGE, "Anschieben: schneller, solange gedrückt")):
            button = Gtk.Button(icon_name=icon, tooltip_text=tip)
            button.add_css_class("deck-nudge")
            hold = Gtk.GestureClick(propagation_phase=Gtk.PropagationPhase.CAPTURE)
            hold.connect("pressed", lambda *_a, f=factor: self.set_nudge(f))
            hold.connect("released", lambda *_a: self.set_nudge(0.0))
            hold.connect("cancel", lambda *_a: self.set_nudge(0.0))
            button.add_controller(hold)
            nudge.append(button)
            if factor < 0:
                nudge.append(self.sync)               # zwischen den beiden Dreiecken
        self.controls = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, hexpand=False)
        for widget in ((nudge, self._tempo) if index else (self._tempo, nudge)):
            self.controls.append(widget)
        self._scrub_resume = False

        # Wer etwas an diesem Deck bedient (Tasten, Wellenform, Pitch-Fader, Details), macht es zum
        # aktiven Deck: Tastenkürzel und Details folgen. Nur beobachten, nicht übernehmen
        for area in (self, self.controls):       # controls steht in der rechten Spalte von MixView
            self.watch_touch(area, on_activate)
        wheel = Gtk.EventControllerScroll(propagation_phase=Gtk.PropagationPhase.CAPTURE,
                                          flags=Gtk.EventControllerScrollFlags.VERTICAL)
        wheel.connect("scroll", lambda *_a: on_activate(self.index) or False)   # Rad nicht schlucken
        self.add_controller(wheel)

        player.connect("track-changed", lambda _p: self._on_track_changed())
        player.connect("loop-changed", lambda _p: self._refresh_marks())
        deck.connect(on_change=self._refresh_marks)
        self._on_track_changed()

    # ---------- Bausteine, auch für die schmale Leiste (minidecks) ----------
    def make_play_button(self):
        button = Gtk.Button(icon_name="media-playback-start-symbolic",
                            tooltip_text=f"Deck {NAMES[self.index]} Play / Pause; "
                                         "{key:play_pause} steuert das angewählte Deck")
        button.connect("clicked", lambda _b: self._toggle())
        return tips.bind(button, ("play_a", "play_b")[self.index])

    def make_cue_button(self):
        button = Gtk.Button(label="Cue", tooltip_text="Cue-Taste wie am CDJ: halten spielt ab dem Cue, "
                                                      "loslassen springt zurück; {key:cue_button} "
                                                      "steuert das angewählte Deck")
        click = Gtk.GestureClick(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        click.connect("pressed", lambda *_a: self.deck.cue_press())
        click.connect("released", lambda *_a: self.deck.cue_release())
        click.connect("cancel", lambda *_a: self.deck.cue_release())
        button.add_controller(click)
        return tips.bind(button, ("cue_a", "cue_b")[self.index])

    def make_time_label(self):
        label = Gtk.Label(xalign=1, tooltip_text="Klick: gespielte Zeit / Restzeit", css_classes=["numeric"])
        label.set_cursor(Gdk.Cursor.new_from_name("pointer", None))
        click = Gtk.GestureClick()
        click.connect("released", lambda *_a: self._on_remaining is not None
                      and self._on_remaining(not self.remaining))
        label.add_controller(click)
        return label

    def watch_touch(self, area, on_activate):
        touch = Gtk.GestureClick(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        touch.connect("pressed", lambda *_a: on_activate(self.index))
        area.add_controller(touch)

    def accept_tracks(self, area, on_drop):
        """Auf area gezogene Tracks in dieses Deck laden."""
        drop = text_drop_target(Gdk.DragAction.COPY)
        drop.connect("enter", lambda *_a: area.add_css_class("drop-into") or Gdk.DragAction.COPY)
        drop.connect("leave", lambda *_a: area.remove_css_class("drop-into"))
        drop.connect("drop", lambda _t, value, _x, _y: area.remove_css_class("drop-into")
                     or bool(on_drop(self.index, value)))
        area.add_controller(drop)

    def add_overview(self, view, title):
        """Weitere Übersicht samt Titel mitführen (Position und Zeit holt sie sich selbst)."""
        self._more_overviews.append(view)
        self._views.append(view)
        self._titles.append(title)

    def _on_select(self, button, on_activate):
        if button.get_active():                  # aktives Deck hervorheben
            button.add_css_class("suggested-action")
            on_activate(self.index)
        else:
            button.remove_css_class("suggested-action")

    # ---------- Tempo ----------
    def _tempo_popover(self):
        grid = Gtk.Grid(row_spacing=8, column_spacing=8, margin_top=8, margin_bottom=8,
                        margin_start=8, margin_end=8)
        # eigene Eingabe, nicht die des Faders: der Wert darf über dessen Bereich hinausgehen
        self._percent_spin = Gtk.SpinButton.new_with_range(-PITCH_LIMIT, PITCH_LIMIT, 0.05)
        self._percent_spin.set_digits(2)
        self._percent_spin.set_value(0.0)
        self._percent_spin.connect("value-changed", lambda b: self._showing or self.set_percent(b.get_value()))
        grid.attach(Gtk.Label(label="Tempo (%)", xalign=0), 0, 0, 1, 1)
        grid.attach(self._percent_spin, 1, 0, 2, 1)
        # Alternativ Ziel-BPM eingeben (nur mit Beatgrid); daraus wird der Prozentwert
        self._bpm_spin = Gtk.SpinButton.new_with_range(20.0, 400.0, 0.1)
        self._bpm_spin.set_digits(1)
        self._bpm_syncing = False
        self._bpm_spin.connect("value-changed", self._on_bpm_entered)
        grid.attach(Gtk.Label(label="BPM", xalign=0), 0, 1, 1, 1)
        grid.attach(self._bpm_spin, 1, 1, 2, 1)
        grid.attach(Gtk.Label(label="Bereich", xalign=0), 0, 2, 1, 1)
        first = None
        self._range_buttons = {}
        for column, value in enumerate(PITCH_RANGES, start=1):
            button = Gtk.ToggleButton(label=f"±{value} %", active=value == self._range)
            if first is None:
                first = button
            else:
                button.set_group(first)
            button.connect("toggled", lambda b, v=value: b.get_active() and self.set_range(v))
            self._range_buttons[value] = button
            grid.attach(button, column, 2, 1, 1)
        original = Gtk.Button(label="Zurücksetzen")
        original.connect("clicked", lambda _b: self.reset_pitch())
        grid.attach(original, 0, 3, 3, 1)
        for spin in (self._percent_spin, self._bpm_spin):
            focus_for_typing_only(spin)
        popover = Gtk.Popover(child=grid)
        popover.connect("show", lambda _p: self._sync_bpm_spin())
        # GTK setzt den Fokus beim Öffnen ins erste Textfeld; getippt wird erst nach einem Klick dorthin
        popover.connect_after("map", lambda p: GLib.idle_add(p.get_root().set_focus, None) and None)
        pass_keys(popover)
        return popover

    def _track_bpm(self, position=None):
        """Original-BPM des Tracks an der Stelle (Standard: die gerade gespielte); bei einem
        dynamischen Beatgrid das Tempo dort, sonst das des Rasters. None ohne Beatgrid."""
        grid = self.deck.grid if self.player.track is not None else None
        if not grid:
            return None
        return beatsync.local_bpm(grid, self.player.position() if position is None else position)

    def _sync_bpm_spin(self):
        bpm = self._track_bpm()
        self._bpm_spin.set_sensitive(bpm is not None)
        self._bpm_spin.set_tooltip_text(None if bpm else "Ohne Beatgrid keine BPM (erst analysieren)")
        if bpm:
            self._bpm_syncing = True
            self._bpm_spin.set_value(bpm * (1.0 + self._percent / 100.0))
            self._bpm_syncing = False

    def _on_bpm_entered(self, spin):
        bpm = self._track_bpm()
        if self._bpm_syncing or not bpm:
            return
        self.set_percent((spin.get_value() / bpm - 1.0) * 100.0)
        self._sync_bpm_spin()

    def set_window(self, seconds):
        """Ausschnitt in Echtzeit-Sekunden. Gezeigt wird entsprechend mehr oder weniger vom Track,
        je nach Tempo – so liegen die Beats zweier angeglichener Decks übereinander."""
        self._window_seconds = seconds
        self._window_rate = None
        self._apply_window()

    def _apply_window(self):
        # nur das eingestellte Tempo (Pitch-Fader), nicht Anschieben/Bremsen: das soll man sehen
        rate = self.fader_rate() if self.player.track is not None else 1.0
        if not self.player.tempo_available():
            rate = 1.0
        if rate != self._window_rate:
            self._window_rate = rate
            self.view.set_window(self._window_seconds * rate)

    def set_details_button(self, button):
        """Details-Taste über (bei B unter) Tempo und Anschieben setzen."""
        if self.index:
            self.controls.append(button)
        else:
            self.controls.prepend(button)

    def set_range(self, value):
        """Bereich des Pitch-Faders (±8 oder ±16 %). Das Tempo bleibt; liegt es außerhalb, steht
        der Fader am Anschlag."""
        if value not in PITCH_RANGES or value == self._range:
            return
        self._range = value
        self._showing = True
        try:
            adjustment = self.pitch.get_adjustment()
            adjustment.configure(self._fader_value(), -value, value, 0.05, 1.0, 0.0)
        finally:
            self._showing = False
        self.pitch.clear_marks()
        self.pitch.add_mark(0.0, Gtk.PositionType.LEFT, None)
        if not self._range_buttons[value].get_active():
            self._range_buttons[value].set_active(True)
        self._save_tempo()

    def reset_pitch(self):
        self.set_percent(0.0)

    @property
    def percent(self):
        """Tempo in % (0 = Original); kann über den Bereich des Faders hinausgehen."""
        return self._percent

    def set_percent(self, percent, user=True):
        """Tempo setzen (Eingabe, Doppelklick, Sync), höchstens ±PITCH_LIMIT. Passt es nicht in
        ±8 %, wechselt der Fader auf ±16 %; liegt es auch darüber, steht er am Anschlag.
        user: vom Nutzer (zählt für das gemeinsame Tempo im Sync). False, wenn begrenzt wurde."""
        fits = abs(percent) <= PITCH_LIMIT + 1e-9
        percent = max(-PITCH_LIMIT, min(PITCH_LIMIT, percent))
        if abs(percent) > self._range:
            self.set_range(max(PITCH_RANGES))
        self._percent = percent
        self._show_percent()
        if user:
            self._on_pitch(None)
            self._on_pitch_user(self.index)
        else:
            self._apply_rate()
        return fits

    def _fader_value(self):
        return max(-self._range, min(self._range, self._percent))

    def _show_percent(self):
        """Fader (begrenzt auf seinen Bereich) und Eingaben auf das Tempo setzen."""
        self._showing = True
        try:
            self.pitch.set_value(self._fader_value())
            self._percent_spin.set_value(self._percent)
        finally:
            self._showing = False
        self._sync_bpm_spin()

    def _on_fader(self, scale):
        """Fader vom Nutzer bewegt: sein Wert ist das Tempo."""
        if self._showing:
            return
        self._percent = scale.get_value()
        self._showing = True
        try:
            self._percent_spin.set_value(self._percent)
        finally:
            self._showing = False
        self._sync_bpm_spin()
        self._on_pitch(scale)
        self._on_pitch_user(self.index)

    def _on_pitch(self, _scale):
        # Beim Ziehen kommen viele Werte: gesammelt alle RATE_DELAY ms an den Player
        if not self._rate_pending:
            self._rate_pending = True
            GLib.timeout_add(RATE_DELAY, self._apply_rate)

    def _apply_rate(self):
        self._rate_pending = False
        self.player.set_rate(self.target_rate())
        return GLib.SOURCE_REMOVE

    def target_rate(self):
        """Tempo für den Player: Fader, Anschieben und Sync-Korrektur."""
        return self.fader_rate() * (1.0 + self._nudge) * (1.0 + self._bend)

    def reset_bend(self):
        """Sync-Korrektur vergessen, ohne das Tempo an den Player zu geben (das tut der Aufrufer)."""
        self._bend = 0.0

    def fader_rate(self):
        """Eingestelltes Tempo (Pitch, ohne Anschieben und Sync-Korrektur)."""
        return 1.0 + self._percent / 100.0

    @property
    def nudging(self):
        return self._nudge != 0.0

    @property
    def bend(self):
        return self._bend

    def set_bend(self, value):
        """Sync: Tempo um den Faktor (1 + value) korrigieren, um im Takt des anderen Decks zu bleiben."""
        if value != self._bend:
            self._bend = value
            self._apply_rate()

    def set_pitch_percent(self, percent):
        """Tempo vom Sync setzen und sofort an den Player geben (ohne Sammeln). False, wenn es
        nicht in ±PITCH_LIMIT passt."""
        return self.set_percent(percent, user=False)

    def set_nudge(self, factor):
        """Wiedergabe kurz anschieben (factor > 0) oder abbremsen (< 0); 0 = wieder Fader-Tempo."""
        if factor == self._nudge:
            return
        self._nudge = factor
        self._apply_rate()

    def _on_keylock(self, button):
        self.player.set_keylock(button.get_active())
        self._update_key_button(self._percent)
        self._save_tempo()

    def _save_tempo(self):
        self._on_tempo(self.index, {"range": self._range, "keylock": self.keylock.get_active()})

    def _update_tempo_label(self, position):
        """Prozent und gespielte BPM an der Stelle `position` (bei einem dynamischen Beatgrid ändern
        sie sich beim Abspielen; am gesyncten Deck ist es das Tempo, dem es gerade folgt)."""
        percent = self._percent
        original = self._track_bpm(position)
        bpm = f"{original * (1.0 + percent / 100.0):.1f} BPM" if original else "– BPM"
        text = f"<small>{percent:+.2f} %\n{bpm}</small>"
        self._update_key_button(percent)
        if text != self._tempo_text:
            self._tempo_text = text
            self._tempo_label.set_markup(text)

    def _update_key_button(self, percent):
        """Key-Taste: zeigt die Tonart des Tracks; ohne Keylock die klingende, verschoben orange
        (z. B. „Bbm“ bei +6 % für Am). Blau, solange Keylock an ist. Ohne Tonart: „Key“."""
        track = self.player.track
        key = (getattr(track, "musical_key", "") or "") if track is not None else ""
        lock = self.keylock.get_active()
        steps = 0 if lock else round(keys.semitones(1.0 + percent / 100.0))
        original = keys.convert(key) if key else ""
        shifted = keys.transpose(key, steps) if key and steps else ""
        label = shifted or original or "Key"
        if not key:
            tip = "Keylock: Tonhöhe beim Ändern des Tempos halten; aus: wie Vinyl, schneller klingt höher"
        elif lock:
            tip = f"Keylock an: Tonart {original}, bleibt beim Ändern des Tempos; aus: wie Vinyl"
        elif shifted:
            tip = (f"Keylock aus: klingt {shifted} statt {original}, {abs(steps)} Halbt"
                   f"{'on' if abs(steps) == 1 else 'öne'} {'höher' if steps > 0 else 'tiefer'}; "
                   f"an: Tonhöhe halten")
        else:
            tip = f"Keylock aus: Tonart {original}, beim jetzigen Tempo noch unverschoben; an: Tonhöhe halten"
        state = (label, lock, bool(shifted), tip)
        if state == getattr(self, "_key_state", None):
            return
        self._key_state = state
        self.keylock.set_label(label)
        self.keylock.set_tooltip_text(tip)
        for name, on in (("suggested-action", lock), ("key-shifted", bool(shifted))):
            (self.keylock.add_css_class if on else self.keylock.remove_css_class)(name)

    # ---------- Bedienung ----------
    def _toggle(self):
        if self.player.track is None:
            return
        self.deck.play_pause()                   # wie die Leertaste (übernimmt auch ein Cue-Vorhören)

    def seek(self, seconds):
        track = self.player.track
        if track is None:
            return
        seconds = max(0.0, min(seconds, self.view.duration or seconds))
        if self.player.mode == "stopped":
            self.player.load_track(track, start=seconds)
        else:
            self.player.seek(seconds)

    def _on_step(self, _view, direction, bar):
        """Klick in den Ausschnitt: einen Beat (Takt) zurück oder vor; ohne Raster 1 s (4 s)."""
        if self.player.track is None:
            return
        beats = 4 if bar else 1
        if self.player.mode != "stopped" and self.deck.grid and self.deck.jump_beats(direction * beats):
            return
        self.seek(self.player.position() + direction * (4.0 if bar else 1.0))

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
        path = track.path if track is not None else None
        if track is self._loaded and path == self._loaded_path:
            return
        self._loaded, self._loaded_path = track, path
        text = "– leer –" if track is None else (f"{track.artist} – {track.title}" if track.artist
                                                 else track.title)
        for label in self._titles:
            label.set_label(text)
            label.set_tooltip_text(text)
        for cover in self.covers:
            cover.show_track(track)
        for view in self._views:
            view.set_data(None, 0.0)
            view.message = "" if track is None else "Wellenform wird berechnet …"
        self._refresh_marks()
        if track is None or not track.path:
            return
        cached = analysis.load_cached_waveform(track.path)
        if cached is not None:
            self._set_waveform(cached)
        else:
            self._compute(track)

    def _compute(self, track):
        path = track.path
        if path in self._jobs:
            return
        self._jobs.add(path)

        def done(data):
            self._jobs.discard(path)
            if data is False:                    # entfallen: der Track ist nicht mehr geladen
                if self._loaded is track and self._loaded_path == path:        # (inzwischen doch wieder: neu anfragen)
                    self._compute(track)
            elif self._loaded is track and self._loaded_path == path:
                if data is not None:
                    self._set_waveform(data)
                else:
                    for view in self._views:
                        view.message = "Wellenform nicht verfügbar"
                        view.queue_draw()
            return GLib.SOURCE_REMOVE

        _waveform_jobs.request(path, lambda: self._loaded is track and self._loaded_path == path, done)

    def _set_waveform(self, data):
        for view in self._views:
            view.set_data(*data)

    def _refresh_marks(self):
        track = self.deck.track
        for view in self._views:
            if view not in self._more_overviews:      # in der schmalen Leiste zu eng für Takte
                view.set_grid(track.grid if track else None)
            view.set_cues(track.cues if track else [])
            view.set_active_loop(self.player.loop)

    def tick(self):
        self._apply_window()
        t = self.position()
        self.view.set_position(t)
        half = self.view.window / 2
        self.overview.move(t, (t - half, t + half))
        self._time.set_label(self.time_text(t))
        self.show_state(self._play, self._cue)
        self._update_tempo_label(t)

    def position(self):
        return self.player.display_position() if self.player.track is not None else 0.0

    def time_text(self, position, short=False):
        """Gespielte Zeit oder Restzeit, ohne short auch die Dauer; leer ohne Track."""
        if self.player.track is None:
            return ""
        duration = self.view.duration or self.player.duration
        shown = f"−{fmt_time(max(0.0, duration - position))}" if self.remaining else fmt_time(position)
        return shown if short else f"{shown} / {fmt_time(duration)}"

    def show_state(self, play, cue):
        play.set_icon_name("media-playback-pause-symbolic" if self.player.mode == "playing"
                           else "media-playback-start-symbolic")
        play.set_sensitive(self.player.track is not None)
        cue.set_sensitive(self.player.track is not None)


class MixView(Gtk.Box):
    """Die Decks unten im Fenster: Spuren A (und B) mit Crossfader, rechts Lautstärke und die
    Umschalter. Der Editor des aktiven Decks (self.editors) gehört in den aufklappbaren Bereich
    darüber.

    decks: [(Deck, PlayerBar)] für A und B; panels: die Editoren dazu; details: ToggleButton, der den
    aufklappbaren Bereich steuert (wird nicht angezeigt; MixView setzt je Deck eine eigene
    „Details“-Taste davor, die das Deck aktiviert und den Bereich öffnet); volume, muted: Anfangswerte; on_volume(Wert, stumm) meldet
    Änderungen am Regler; tempo: Liste je Deck {"range", "keylock"}, on_tempo(index, tempo) meldet
    Änderungen daran; window: Länge des Ausschnitts (Sekunden), on_window(Sekunden) meldet
    Änderungen (Zoom); remaining: Restzeit statt gespielter Zeit zeigen, on_remaining(bool) meldet
    Änderungen daran; on_drop(index, text) lädt auf eine Spur gezogene Tracks (Text des Drags,
    True wenn übernommen); minimized: als schmale Leiste zeigen (minidecks). Signale: "active-changed"
    (int), "mode-changed" (bool: zwei Decks), "minimized-changed" (bool)."""
    __gsignals__ = {"active-changed": (GObject.SignalFlags.RUN_FIRST, None, (int,)),
                    "mode-changed": (GObject.SignalFlags.RUN_FIRST, None, (bool,)),
                    "minimized-changed": (GObject.SignalFlags.RUN_FIRST, None, (bool,))}

    def __init__(self, decks, panels, two=True, details=None, volume=80, muted=False, on_volume=None,
                 tempo=(), on_tempo=None, window=WINDOW, on_window=None, on_drop=None,
                 remaining=False, on_remaining=None, minimized=False):
        super().__init__(spacing=10, margin_top=6, margin_bottom=6, margin_start=12, margin_end=12)
        self.decks = decks
        self.active = 0
        self.two = bool(two)
        self._on_volume = on_volume or (lambda v, m: None)
        tempo = list(tempo) + [None] * len(decks)
        self.strips = [DeckStrip(i, deck, player, self.set_active, tempo[i], on_tempo, self.zoom,
                                 self._on_pitch_user, on_drop, self.set_remaining)
                       for i, (deck, player) in enumerate(decks)]
        self._on_remaining = on_remaining or (lambda on: None)
        self.set_remaining(remaining, save=False)
        self.sync = None                         # Index des Decks, das dem anderen folgt, oder None
        self._sync_k = 1.0                       # Beats des folgenden Decks je Beat des Masters
        self._sync_tracks = None                 # (Track, Track), für die _sync_k gilt
        self._sync_offset = 0.0                  # gewollter Versatz in Beats (durch Anschieben)
        self._sync_hold = 0.0                    # bis dahin nicht messen (monotonic)
        self._tempo_due = 0.0                    # ab dann kleine Tempoänderungen weitergeben (monotonic)
        self._sync_nudged = False                # das folgende Deck wurde gerade angeschoben
        self._sync_loops = (None, None)          # Schleifen beider Decks beim letzten Bild
        self._sync_quiet = True                  # Versatz liegt im Rahmen, keine Korrektur nötig
        self._sync_guard = False
        self._master_playing = False             # der Master spielte (seit Sync an); hält er an: Sync aus
        for i, strip in enumerate(self.strips):
            strip.sync.connect("toggled", self._on_sync_toggled, i)
        self._on_window = on_window or (lambda seconds: None)
        self.window = None
        self.set_window(window, save=False)

        # Senkrechter Crossfader links: oben nur A, unten nur B; darüber und darunter die Deck-Wahl
        self.fader = Gtk.Scale.new_with_range(Gtk.Orientation.VERTICAL, 0.0, 1.0, 0.01)
        self.fader.set_draw_value(False)
        self.fader.set_has_origin(False)         # nur der Regler, keine Füllung bis zum Wert
        self.fader.set_focus_on_click(False)
        self.fader.set_vexpand(True)
        self.fader.add_mark(0.5, Gtk.PositionType.RIGHT, None)
        self.fader.set_value(0.5)                 # Mitte: beide Decks hörbar
        self.fader.set_tooltip_text("Crossfader: oben nur A, unten nur B. Doppelklick: Mitte")
        self.fader.connect("value-changed", lambda _s: self.apply_fader())
        center = Gtk.GestureClick()
        center.connect("pressed", lambda _g, n, _x, _y: n == 2 and self.fader.set_value(0.5))
        self.fader.add_controller(center)
        self._fader_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self._fader_box.append(self.strips[0].select)
        self._fader_box.append(self.fader)
        self._fader_box.append(self.strips[1].select)

        tracks = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, hexpand=True)
        tracks.append(self.strips[0])
        tracks.append(self.strips[1])

        # Rechte Spalte: „Details“ je Deck auf Höhe seiner Kopfzeile (wie die Deck-Wahl links), darunter
        # (bei B darüber) Tempo und Anschieben/Abbremsen, dazwischen der Umschalter 1/2 Decks; ganz
        # rechts die Lautstärke (gilt für beide Decks)
        self._details = details or Gtk.ToggleButton()
        self._syncing = False
        self.detail_buttons = []
        for i in range(2):
            button = Gtk.ToggleButton(label="Details", tooltip_text=f"Details von Deck {NAMES[i]}: Cues, "
                                      "Loops, Beatgrid, Analyse (D)")
            button.connect("toggled", self._on_detail_toggled, i)
            tips.bind(button, "toggle_deck")
            self.detail_buttons.append(button)
            self.strips[i].set_details_button(button)
            # Deck-Wahl, Kopfzeile und „Details“ in einer Linie, bei jeder Schriftgröße
            row = Gtk.SizeGroup(mode=Gtk.SizeGroupMode.VERTICAL)
            for widget in (self.strips[i].select, self.strips[i].head, button):
                row.add_widget(widget)
        self._details.connect("toggled", lambda _b: self._sync_details())
        self.mode_button = Gtk.ToggleButton(label="2 Decks", active=self.two,
                                            tooltip_text="Zweites Deck mit Crossfader ein-/ausblenden")
        tips.bind(self.mode_button, "two_decks")
        self.mode_button.connect("toggled", lambda b: self.set_two(b.get_active()))
        # Stumm per Rechtsklick auf den Regler; die Taste ist nur da, solange stumm ist
        self._mute = Gtk.ToggleButton(icon_name="audio-volume-muted-symbolic", tooltip_text="Stumm; Klick: wieder hörbar",
                                      active=bool(muted), visible=bool(muted))
        self._mute.add_css_class("b2b-muted")                             # zu sehen nur, solange stumm ist
        self._mute.connect("toggled", lambda _b: self._volume_changed())
        self._volume = Gtk.Scale.new_with_range(Gtk.Orientation.VERTICAL, 0, 100, 1)
        self._volume.set_inverted(True)                                   # oben laut
        self._volume.set_draw_value(False)
        self._volume.set_focus_on_click(False)
        self._volume.set_vexpand(True)
        self._volume.set_size_request(-1, 60)
        self._volume.set_tooltip_text("Lautstärke; Rechtsklick: stumm")
        minidecks.mute_on_right_click(self._volume, self._mute)
        self._volume.set_value(volume)
        self._volume.connect("value-changed", lambda _s: self._mute.set_active(False)     # wieder hörbar
                             or self._volume_changed())
        buttons = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.strips[0].controls.set_valign(Gtk.Align.START)
        self.strips[1].controls.set_valign(Gtk.Align.END)
        middle = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, vexpand=True, valign=Gtk.Align.CENTER)
        middle.append(self.mode_button)
        buttons.append(self.strips[0].controls)
        buttons.append(middle)
        buttons.append(self.strips[1].controls)
        volume_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)   # Regler, darunter ggf. „stumm“
        minimize = Gtk.Button(icon_name="pan-down-symbolic", tooltip_text="Decks minimieren: schmale "
                              "Leiste, mehr Platz für die Tabelle")
        tips.bind(minimize, "minimize_decks")
        minimize.connect("clicked", lambda _b: self.set_minimized(True))
        volume_col.append(minimize)
        volume_col.append(self._volume)
        volume_col.append(self._mute)
        side = Gtk.Box(spacing=6)
        side.append(buttons)
        side.append(volume_col)
        self.mini = minidecks.MiniDecks(
            self.strips, NAMES, self.set_active, self.fader.get_adjustment(), self._volume.get_adjustment(),
            self._mute, self.mode_button, lambda: self.set_minimized(False),
            self.toggle_sync, on_drop)
        self.connect("active-changed", lambda _m, i: self.mini.show_active(i))
        self.mini.show_active(self.active)
        self._update_mute_icon()

        # Fader und Lautstärke wachsen nur auf die Höhe der Spuren; die Leiste selbst wächst nicht mit
        # (vexpand der Regler würde sonst bis zum Fenster durchschlagen)
        self.set_vexpand(False)
        self.append(self._fader_box)
        self.append(tracks)
        self.append(side)
        self.append(self.mini)
        self._large = (tracks, side)             # dazu der Crossfader bei zwei Decks (_show_mode)
        self.minimized = bool(minimized)
        self._mini_due = 0.0                     # nächstes Auffrischen der schmalen Leiste (monotonic)
        # Details aufgeklappt (auch per Taste): dazu gehören die großen Decks
        self._details.connect("toggled", lambda b: b.get_active() and self.set_minimized(False))

        self.editors = Gtk.Stack(transition_type=Gtk.StackTransitionType.NONE)
        for i, panel in enumerate(panels):
            if panel is not None:
                self.editors.add_named(panel, NAMES[i])

        for _deck, player in decks:
            player.connect("track-changed", lambda _p: self.apply_fader())
        self.strips[0].select.set_active(True)
        for strip in self.strips[1:]:
            strip.select.set_group(self.strips[0].select)
        self._show_mode()
        self._show_sync()
        self.add_tick_callback(lambda _w, _clock: self._tick())     # mit der Bildwiederholung
        # aktives Deck beim Drücken merken, bevor die Spuren es umstellen (Capture: von außen nach innen)
        self._active_at_press = None
        press = Gtk.GestureClick(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        press.connect("pressed", lambda *_a: setattr(self, "_active_at_press", self.active))
        self.add_controller(press)

    # ---------- Decks ----------
    def set_active(self, index):
        if not self.two:
            index = 0
        if index == self.active and self.strips[index].select.get_active():
            return
        self.active = index
        if not self.strips[index].select.get_active():
            self.strips[index].select.set_active(True)
        if self.editors.get_child_by_name(NAMES[index]) is not None:
            self.editors.set_visible_child_name(NAMES[index])
        self._sync_details()
        self.emit("active-changed", index)

    def set_remaining(self, on, save=True):
        """Zeitanzeige beider Decks: Restzeit (True) oder gespielte Zeit."""
        for strip in self.strips:
            strip.remaining = bool(on)
        if save:
            self._on_remaining(bool(on))

    # ---------- Zoom ----------
    def set_window(self, seconds, save=True):
        """Länge des Ausschnitts beider Spuren (gleich, damit man sieht, ob die Beats übereinanderliegen)."""
        try:
            seconds = float(seconds)
        except (TypeError, ValueError):
            seconds = WINDOW
        seconds = round(max(ZOOM_RANGE[0], min(ZOOM_RANGE[1], seconds)), 3)   # fein genug fürs Touchpad
        if seconds == self.window:
            return
        self.window = seconds
        for strip in self.strips:
            strip.set_window(seconds)
        if save:
            self._on_window(seconds)

    def zoom(self, factor):
        """factor > 1: mehr Zeit sehen (herauszoomen), < 1: hineinzoomen."""
        self.set_window(self.window * factor)

    def _on_detail_toggled(self, button, index):
        """Details eines Decks. Geschlossen: aktiviert das Deck und öffnet den Bereich. Offen: die Taste
        des aktiven Decks schließt ihn, die des anderen macht nur dieses Deck aktiv. Maßgeblich ist das
        aktive Deck beim Drücken (der Druck selbst aktiviert das Deck schon, siehe DeckStrip)."""
        if self._syncing:
            return
        was = self.active if self._active_at_press is None else self._active_at_press
        self._active_at_press = None
        if not self._details.get_active():
            self.set_active(index)
            self._details.set_active(True)
        elif index == was:
            self._details.set_active(False)
        else:
            self.set_active(index)
        self._sync_details()                     # Tasten zeigen den Zustand, nicht den Klick

    def _sync_details(self):
        """Gedrückt ist die Details-Taste des aktiven Decks, solange der Bereich offen ist."""
        self._syncing = True
        try:
            for i, button in enumerate(self.detail_buttons):
                button.set_active(self._details.get_active() and i == self.active)
        finally:
            self._syncing = False

    def set_two(self, two):
        """Zwei Decks oder eins. Mit einem Deck hält B an, und A spielt voll."""
        two = bool(two)
        if two != self.mode_button.get_active():
            self.mode_button.set_active(two)         # ruft set_two erneut auf
            return
        if two == self.two:
            return
        self.two = two
        if not two and self.sync is not None:
            self.set_sync(self.sync, False)
        if not two:
            player_b = self.decks[1][1]
            if player_b.mode == "playing":
                player_b.toggle()
            self.set_active(0)
        self._show_mode()
        self.emit("mode-changed", two)

    def set_minimized(self, on):
        """Decks als schmale Leiste (True) oder groß zeigen; die Details gehen dabei zu."""
        on = bool(on)
        if on == self.minimized:
            return
        self.minimized = on
        if on:
            self._details.set_active(False)
        self._mini_due = 0.0
        self._show_mode()
        self.emit("minimized-changed", on)

    def _show_mode(self):
        for widget in self._large:
            widget.set_visible(not self.minimized)
        self.mini.set_visible(self.minimized)
        self.mini.show_two(self.two)
        self.strips[1].set_visible(self.two)
        self.strips[1].controls.set_visible(self.two)
        self._fader_box.set_visible(self.two and not self.minimized)
        self.apply_fader()

    def apply_fader(self):
        """Crossfader auf die Player anwenden. Mit einem Deck oder leerem Deck B spielt A voll."""
        a, b = crossfade_gains(self.fader.get_value())
        if not self.two:
            a, b = 1.0, 0.0
        elif self.decks[1][1].track is None:
            a = 1.0
        self.decks[0][1].set_gain(a)
        self.decks[1][1].set_gain(b)

    # ---------- Lautstärke ----------
    def _volume_changed(self):
        self._update_mute_icon()
        self._on_volume(int(self._volume.get_value()), self._mute.get_active())

    def _update_mute_icon(self):
        value = self._volume.get_value()
        if self._mute.get_active() or value == 0:
            icon = "audio-volume-muted-symbolic"
        elif value < 34:
            icon = "audio-volume-low-symbolic"
        elif value < 67:
            icon = "audio-volume-medium-symbolic"
        else:
            icon = "audio-volume-high-symbolic"
        self._mute.set_visible(self._mute.get_active())
        self.mini.show_volume_icon(icon, self._mute.get_active())

    # ---------- Sync ----------
    def sync_possible(self, index):
        """Sync für das Deck geht mit zwei Decks, wenn beide einen Track mit Beatgrid haben."""
        if not self.two or not self.strips[index].player.tempo_available():
            return False
        return all(player.track is not None and deck.grid for deck, player in self.decks)

    def toggle_sync(self, index=None):
        """Sync des Decks (Standard: das aktive) an/aus."""
        index = self.active if index is None else index
        self.set_sync(index, self.sync != index)

    def set_sync(self, index, on):
        """Deck `index` folgt dem anderen: gleiches Tempo, Beats übereinander. Die Pitch-Fader beider
        Decks steuern das gemeinsame Tempo, jeder zieht den anderen mit. Abspielen, Cue und Sprünge
        beginnen im Takt des Masters, kleine Abweichungen gleicht das Deck laufend über das Tempo aus.
        Anschieben verschiebt das Deck gewollt gegen den Master; der Versatz bleibt dann. Hält der
        Master an (Pause, Ende, neuer Track), geht Sync aus; das Deck behält sein Tempo."""
        on = bool(on) and self.sync_possible(index)
        if on and self.sync == index:
            return
        if not on and self.sync != index:
            self._show_sync()
            return
        if self.sync is not None:                # bisheriges folgendes Deck freigeben
            old = self.strips[self.sync]
            old.player.sync_start = None
            old.set_bend(0.0)
            self.sync = None
        if on:
            self.sync = index
            self._sync_tracks = None
            self._sync_offset = 0.0
            self._sync_nudged = False
            strip = self.strips[index]
            strip.player.sync_start = lambda position, i=index: self._sync_start(i, position)
            self._master_playing = self.strips[1 - index].player.mode == "playing"
            if not self._follow_tempo():
                self.set_sync(index, False)
                return
            master = self.strips[1 - index].player
            if strip.player.mode == "playing" and master.mode == "playing":
                strip.player.seek(strip.player.position())     # gleich in den Takt springen
        self._show_sync()

    def _show_sync(self):
        self._sync_guard = True
        try:
            for i, strip in enumerate(self.strips):
                strip.sync.set_active(self.sync == i)
                if self.sync == i:                   # hervorheben wie die Wahl des aktiven Decks
                    strip.sync.add_css_class("suggested-action")
                else:
                    strip.sync.remove_css_class("suggested-action")
                possible = self.sync_possible(i)
                strip.sync.set_sensitive(possible or self.sync == i)
                other = NAMES[1 - i]
                strip.sync.set_tooltip_text(
                    f"Sync: Tempo und Beats an Deck {other} angleichen und halten (S)" if possible else
                    "Sync braucht zwei Decks mit je einem Track mit Beatgrid")
                self.mini.show_sync(i, strip.sync)
        finally:
            self._sync_guard = False

    def _on_sync_toggled(self, button, index):
        if not self._sync_guard:
            self.set_sync(index, button.get_active())

    def _on_pitch_user(self, index):
        """Pitch-Fader vom Nutzer bewegt. Am folgenden Deck ändert das das gemeinsame Tempo: Der
        Master übernimmt es (umgerechnet über die BPM), Sync bleibt an. Reicht ±PITCH_LIMIT beim
        Master nicht, bleibt er dort und das Deck folgt wieder ihm."""
        if index != self.sync or not self.sync_possible(index):
            return
        strip, master = self.strips[index], self.strips[1 - index]
        rate = strip.fader_rate() * self._local_bpm(strip) / (self._sync_factor() * self._local_bpm(master))
        percent = max(-PITCH_LIMIT, min(PITCH_LIMIT, (rate - 1.0) * 100.0))
        if abs(percent - master.percent) >= 0.002:
            master.set_pitch_percent(percent)
        self._sync_hold = time.monotonic() + SYNC_HOLD
        self._follow_tempo()

    def _sync_factor(self):
        """k für das aktuelle Paar Tracks (bleibt, solange beide Tracks dieselben sind)."""
        follower, master = self.decks[self.sync], self.decks[1 - self.sync]
        tracks = (follower[1].track, master[1].track)
        if self._sync_tracks != tracks:
            self._sync_tracks = tracks
            self._sync_k = beatsync.tempo_factor(
                follower[0].grid["bpm"], master[0].grid["bpm"] * self.strips[1 - self.sync].fader_rate())
        return self._sync_k

    def _follow_tempo(self):
        """Pitch des folgenden Decks auf das Tempo des Masters setzen. False, wenn es nicht in
        ±PITCH_LIMIT passt."""
        strip, master = self.strips[self.sync], self.strips[1 - self.sync]
        rate = beatsync.matched_rate(self._local_bpm(strip), self._local_bpm(master) * master.fader_rate(),
                                     self._sync_factor())
        percent = (rate - 1.0) * 100.0
        change = abs(percent - strip.percent)
        if change < SYNC_TEMPO_STEP:
            return True
        now = time.monotonic()
        if change >= SYNC_TEMPO_JUMP:
            self._sync_hold = now + SYNC_HOLD
        elif now < self._tempo_due:              # kleine, stetige Änderungen (dynamisches Raster):
            return True                          # gesammelt weitergeben, stören das Messen nicht
        self._tempo_due = now + SYNC_TEMPO_INTERVAL
        return strip.set_pitch_percent(percent)

    @staticmethod
    def _local_bpm(strip):
        """Tempo (Original-BPM) des Tracks an der Stelle, an der das Deck gerade spielt: bei einem
        dynamischen Raster aus den Beats dort, sonst die BPM des Rasters."""
        grid, player = strip.deck.grid, strip.player
        if not grid.get("beats") and not strip.deck.loop:
            return grid["bpm"]
        if player.mode == "playing":
            position = player.position_at(player.running_time())
            if position is None:                 # kurz nach einem Sprung: letzter Wert
                return strip.local_bpm or grid["bpm"]
        else:
            position = player.position()
        strip.local_bpm = beatsync.local_bpm(beatsync.looped(grid, strip.deck.loop, position)[0], position)
        return strip.local_bpm

    def _sync_start(self, index, position):
        """Für Player.sync_start: Stelle nahe `position` und Laufzeit, zu der das Deck im Takt des
        Masters einsetzt; None (normal starten), wenn der Master nicht läuft."""
        if index != self.sync or not self.sync_possible(index):
            return None
        follower, master = self.decks[index], self.decks[1 - index]
        now = follower[1].running_time()
        if now is None or master[1].mode != "playing":
            return None
        at = now + follower[1].start_delay() + int(SYNC_LEAD * 1e9)
        master_position = master[1].position_at(at)
        if master_position is None:              # Master startet selbst gerade
            return None
        strip = self.strips[index]
        # Zu hören ist der Start erst um Vorlauf und Latenz später. Maßgeblich ist der Beat, der beim
        # Drücken am nächsten lag: also die Stelle ausrichten, an der das Deck dann wäre, wenn es sofort
        # losgelaufen wäre. Sonst fiele der Start fast immer auf den folgenden Beat. Beim Vorhören
        # (Cue-Taste gehalten) zählt dagegen, dass der Ton am Cue beginnt
        heard = follower[1].audible_time()
        if heard is not None and not follower[0].previewing:
            position += max(0, at - heard) / 1e9 * strip.fader_rate()
        self._sync_offset = 0.0
        self._sync_hold = time.monotonic() + SYNC_HOLD + follower[1].start_delay() / 1e9
        strip.reset_bend()                       # das Tempo dazu geht mit dem Start an den Player
        master_grid, _beats = beatsync.looped(master[0].grid, master[0].loop, master_position)
        return (beatsync.aligned_position(beatsync.steady(follower[0].grid), position, master_grid, master_position,
                                          self._sync_factor()), at, strip.target_rate())

    def _sync_tick(self):
        """Mit jedem Bild: Tempo des Masters übernehmen und den Versatz klein halten."""
        index = self.sync
        if index is None:
            return
        if not self.sync_possible(index):
            self.set_sync(index, False)
            return
        playing = self.strips[1 - index].player.mode == "playing"
        if self._master_playing and not playing:  # Master angehalten, Track zu Ende oder neu geladen
            self.set_sync(index, False)
            return
        self._master_playing = playing
        if not self._follow_tempo():
            self.set_sync(index, False)
            return
        strip, master = self.strips[index], self.strips[1 - index]
        follower_player, master_player = strip.player, master.player
        now = time.monotonic()
        loops = (strip.deck.loop, master.deck.loop)
        if loops != self._sync_loops:            # was schon auf dem Weg ist, gehört noch zur alten Schleife
            self._sync_loops = loops
            self._sync_hold = now + SYNC_HOLD
        if strip.nudging:                        # gewollt verschieben: nicht dagegen arbeiten
            self._sync_nudged = True
            self._sync_hold = now + SYNC_HOLD
            strip.set_bend(0.0)
            return
        if now < self._sync_hold or follower_player.mode != "playing" or master_player.mode != "playing":
            return
        running = follower_player.running_time()
        here, there = follower_player.position_at(running), master_player.position_at(running)
        if here is None or there is None:
            return
        k = self._sync_factor()
        grid, beats = beatsync.looped(strip.deck.grid, strip.deck.loop, here)
        master_grid, master_beats = beatsync.looped(master.deck.grid, master.deck.loop, there)
        if beats is None or master_beats is None:  # Schleife mit krummer Länge: nur das Tempo halten
            self._sync_nudged = False
            strip.set_bend(0.0)
            return
        step = beatsync.seam_step(beats, master_beats * k)
        error = beatsync.phase_error(grid, here, master_grid, there, k, step)
        if self._sync_nudged:                    # nach dem Anschieben: neuer gewollter Versatz
            self._sync_nudged = False
            self._sync_offset = error
            return
        error = beatsync.wrap(error - self._sync_offset, step)
        seconds = error * beatsync.beat_length(grid, here) / max(0.1, strip.fader_rate())
        limit = SYNC_DEADBAND[1] if not self._sync_quiet else SYNC_DEADBAND[0]
        bend = 0.0 if abs(seconds) < limit else beatsync.correction(seconds)
        self._sync_quiet = bend == 0.0
        if abs(bend - strip.bend) > 0.001 or (bend == 0.0) != (strip.bend == 0.0):
            strip.set_bend(round(bend, 4))
            self._sync_hold = now + SYNC_HOLD

    def _tick(self):
        self._sync_tick()
        if self.sync is None and any(strip.sync.get_sensitive() != self.sync_possible(i)
                                     for i, strip in enumerate(self.strips)):
            self._show_sync()
        if self.get_mapped() and self.minimized:
            now = time.monotonic()
            if now >= self._mini_due:            # ohne laufenden Ausschnitt genügt das; schont langsame Rechner
                self._mini_due = now + MINI_INTERVAL
                self.mini.tick()
        elif self.get_mapped():
            for strip in self.strips:
                if strip.get_visible():
                    strip.tick()
        return GLib.SOURCE_CONTINUE
