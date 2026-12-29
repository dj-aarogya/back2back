"""Deck-Panel: Detailansicht des Players für den geladenen Track.

Bearbeitet Beatgrid, Tonart, Loops und Cues direkt über das Deck (Änderungen gelten sofort,
Rückgängig ist möglich). Die Wellenform dazu zeigt die Deck-Leiste (mixview), deren Ausschnitt sich
zoomen lässt. Die Analyse (Tempo und Raster) läuft auf Wunsch im Hintergrund.
"""
import threading

import gi
gi.require_version("Gtk", "4.0")
from gi.repository import Gtk, GLib

import analysis
import beatgrid
import keys
import tips
from deck import LOOP_SIZES
from deckcontrols import size_label
from models import HOT_CUE_COUNT, MEMORY_CUE_COUNT
from waveform import cue_color, cue_letter


KEY_SURE = 0.03     # Sicherheit der Tonart-Analyse, ab der sie nicht als „unsicher“ gilt


def fmt_time(seconds):
    seconds = max(0.0, seconds)
    return f"{int(seconds // 60)}:{seconds % 60:06.3f}"


def _hex(rgb):
    return "#%02x%02x%02x" % tuple(int(c * 255) for c in rgb)


CUE_LIST_SMALL = 120                # Cue-Listen: etwa drei Zeilen bleiben immer zu sehen, siehe set_cue_limit
CUE_LIST_FULL = 480                 # mehr brauchen acht Zeilen nicht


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
        if before is not None and before.is_ancestor(spin):
            before = None                                   # war beim Tippen: Der Wert ist mit dem Klick übernommen
        GLib.idle_add(leave, before, priority=GLib.PRIORITY_HIGH_IDLE)

    click = Gtk.GestureClick(button=0, propagation_phase=Gtk.PropagationPhase.CAPTURE)
    click.connect("pressed", pressed)
    spin.add_controller(click)
    spin.get_delegate().connect_after("activate", lambda _t: GLib.idle_add(leave) and None)


class DeckPanel(Gtk.Box):
    def __init__(self, deck, player):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=10,
                         margin_top=10, margin_bottom=10, margin_start=12, margin_end=12)
        self.deck = deck
        self.player = player
        self._loaded_path = None
        self._loaded_track = None            # Track, für den die Anzeige gerade aufgebaut ist
        self._result = None                  # Ergebnis der Analyse (mit Onset-Verlauf)
        self._busy = False
        self._updating = False               # unterdrückt Rückmeldungen beim Setzen von Eingabefeldern
        self._duration = 0.0

        self._build()
        player.connect("track-changed", lambda p: self._on_track_changed())
        player.connect("loop-changed", lambda p: self._refresh_loop())
        deck.connect(on_change=self._rebuild)
        self.connect("map", lambda w: self._on_track_changed(force=True))
        self.add_tick_callback(lambda _w, _clock: self._tick())     # mit der Bildwiederholung
        self._on_track_changed()

    # ---------- Aufbau ----------
    def _build(self):
        self._title = Gtk.Label(xalign=0)
        self._title.add_css_class("title-4")
        self._status = Gtk.Label(xalign=0, wrap=True)
        self._status.add_css_class("dim-label")
        self.append(self._title)
        self.append(self._status)

        # ----- Springen (genaue Zeit), Einrasten, Rückgängig -----
        self._time_label = Gtk.Label(label="0:00.000", xalign=0, width_chars=9)
        self._time_label.add_css_class("numeric")
        self._time_label.set_tooltip_text("Abspielposition auf die Millisekunde")
        self._undo_button = self._button("Rückgängig", lambda: self.deck.undo(), action="undo")
        self._redo_button = self._button("Wiederholen", lambda: self.deck.redo(), action="redo")
        self.append(self._row(
            self._time_label,
            self._button("◀ Beat", lambda: self.deck.jump_beats(-1), action="beat_back"),
            self._button("Beat ▶", lambda: self.deck.jump_beats(1), action="beat_forward"),
            self._button("◀ Takt", lambda: self.deck.jump_beats(-4), action="bar_back"),
            self._button("Takt ▶", lambda: self.deck.jump_beats(4), action="bar_forward"),
            self._undo_button, self._redo_button))

        # ----- Beatgrid -----
        self._bpm_spin = Gtk.SpinButton.new_with_range(20.0, 400.0, 0.01)
        self._bpm_spin.set_digits(2)
        self._bpm_spin.connect("value-changed", self._on_bpm_spin)
        focus_for_typing_only(self._bpm_spin)
        self._grid_mode = Gtk.Label(xalign=0)
        self._grid_mode.add_css_class("dim-label")
        grid_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin_top=8,
                           margin_bottom=8, margin_start=8, margin_end=8)
        grid_box.append(self._row(
            Gtk.Label(label="BPM"), self._bpm_spin,
            self._button("½", lambda: self.deck.scale_bpm(0.5), "BPM ½"),
            self._button("2×", lambda: self.deck.scale_bpm(2.0), "BPM 2×"),
            self._button("Tap", self.deck.tap, action="tap"),
            self._grid_mode))
        grid_box.append(self._row(
            self._button("Analysieren", lambda: self._analyze(dynamic=False)),
            self._button("Dynamisch analysieren", lambda: self._analyze(dynamic=True)),
            self._button("Raster löschen", lambda: self.deck.clear_grid())))
        self._key_label = Gtk.Label(xalign=0)
        grid_box.append(self._row(
            Gtk.Label(label="Tonart"), self._key_label,
            self._button("Tonart analysieren", self._analyze_key)))
        grid_box.append(self._row(
            Gtk.Label(label="Raster verschieben"),
            self._button("−10 ms", lambda: self.deck.nudge(-0.010)),
            self._button("−1 ms", lambda: self.deck.nudge(-0.001)),
            self._button("+1 ms", lambda: self.deck.nudge(0.001)),
            self._button("+10 ms", lambda: self.deck.nudge(0.010)),
            self._button("Takt 1 hier", lambda: self.deck.downbeat_here(self._bpm_spin.get_value()), action="downbeat")))
        # Beatgrid und Tonart braucht man vor allem anfangs: ganz unten, nach Loops und Cues
        grid_frame = Gtk.Frame(label="Beatgrid und Tonart", child=grid_box)

        # ----- Loops -----
        self._loop_size = Gtk.DropDown.new_from_strings([size_label(s) for s in LOOP_SIZES])
        self._loop_size.connect("notify::selected", self._on_loop_size)
        self._loop_info = Gtk.Label(xalign=0)
        self._loop_info.add_css_class("dim-label")
        loop_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin_top=8,
                           margin_bottom=8, margin_start=8, margin_end=8)
        self._loop_button = self._button("Loop an/aus", lambda: self.deck.toggle_loop(),
                                         action="loop_toggle")
        loop_box.append(self._row(
            Gtk.Label(label="Beats"), self._loop_size,
            self._button("Loop-In", lambda: self.deck.set_loop_in(), action="loop_in"),
            self._button("Loop-Out", lambda: self.deck.set_loop_out(), action="loop_out"),
            self._loop_button,
            self._button("½", lambda: self.deck.resize_loop(0.5), "Loop ½", "loop_halve"),
            self._button("2×", lambda: self.deck.resize_loop(2.0), "Loop 2×", "loop_double"),
            self._button("◀", lambda: self.deck.move_loop(-1), "Loop ◀", "loop_left"),
            self._button("▶", lambda: self.deck.move_loop(1), "Loop ▶", "loop_right"),
            self._button("Reloop", lambda: self.deck.reloop(), action="reloop")))
        loop_box.append(self._loop_info)       # sichern: Memory-Cue- oder freie Hot-Cue-Taste
        self.append(Gtk.Frame(label="Loops", child=loop_box))

        # ----- Cues: links Memory-Cues, rechts Hot Cues -----
        self._pad_labels = []
        pad = Gtk.Box(spacing=6)
        for slot in range(HOT_CUE_COUNT):
            label = Gtk.Label(use_markup=True)
            button = Gtk.Button(child=label, tooltip_text=f"Hot Cue {'ABCDEFGH'[slot]}: "
                                                          f"setzen, springen oder löschen ({slot + 1})")
            button.set_size_request(46, -1)
            button.connect("clicked", lambda b, s=slot: self.deck.hot_cue(s))
            self._pad_labels.append(label)
            pad.append(button)

        def column(*widgets):
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin_top=8,
                          margin_bottom=8, margin_start=8, margin_end=8)
            for widget in widgets:
                box.append(widget)
            return box

        self._memory_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self._hot_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        # Leer nur eine Hinweiszeile; mit Cues wächst die Liste mit, solange Platz ist (set_cue_limit)
        self._memory_list.set_placeholder(Gtk.Label(
            label="Keine Memory-Cues – „Memory-Cue“ setzt einen an der Abspielposition",
            wrap=True, margin_top=6, margin_bottom=6, css_classes=["dim-label"]))
        self._hot_list.set_placeholder(Gtk.Label(
            label="Keine Hot Cues – eine der Tasten A–H oben (oder 1–8) setzt einen",
            wrap=True, margin_top=6, margin_bottom=6, css_classes=["dim-label"]))
        self.on_rows = lambda: None            # die Zahl der Cues hat sich geändert, die Höhe also auch
        self._rows = 0
        self._cue_scrolls = []
        for listbox in (self._memory_list, self._hot_list):
            self._cue_scrolls.append(Gtk.ScrolledWindow(
                child=listbox, propagate_natural_height=True, max_content_height=CUE_LIST_FULL,
                hscrollbar_policy=Gtk.PolicyType.NEVER))
        memory_scroll, hot_scroll = self._cue_scrolls

        memory_buttons = self._row(
            self._button("◀ M", lambda: self.deck.jump_memory(-1), action="memory_prev"),
            self._button("Memory-Cue", lambda: self.deck.add_memory_cue(), action="memory_add"),
            self._button("M ▶", lambda: self.deck.jump_memory(1), action="memory_next"))
        self._memory_frame = Gtk.Frame(label="Memory-Cues",
                                       child=column(memory_buttons, memory_scroll))
        hot_frame = Gtk.Frame(label="Hot Cues", child=column(pad, hot_scroll))
        # Nebeneinander, wenn die Breite reicht, sonst untereinander (kleine Bildschirme)
        cues = self._cues_box = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, homogeneous=True,
                                            min_children_per_line=1, max_children_per_line=2,
                                            column_spacing=10, row_spacing=10)
        for frame in (self._memory_frame, hot_frame):
            frame.set_hexpand(True)
            cues.append(Gtk.FlowBoxChild(child=frame, focusable=False))
        self.append(cues)
        self.append(grid_frame)
        # Leere Hinweiszeilen nehmen keinen Platz (zählt auf kleinen Bildschirmen)
        for label in (self._status, self._loop_info):
            label.set_visible(bool(label.get_label()))
            label.connect("notify::label", lambda l, _p: l.set_visible(bool(l.get_label())))

    @staticmethod
    def _row(*widgets):
        row = Gtk.Box(spacing=8)
        for widget in widgets:
            row.append(widget)
        return row

    @staticmethod
    def _button(label, callback, tip=None, action=None):
        """tip: Schlüssel in tips.GRID_TIPS (Standard: die Beschriftung); action: Tastenkürzel."""
        button = Gtk.Button(label=label, tooltip_text=tips.GRID_TIPS.get(tip or label))
        button.connect("clicked", lambda b: callback())
        if action:
            tips.bind(button, action)
        return button

    @staticmethod
    def _icon_button(icon, tooltip, callback):
        button = Gtk.Button(icon_name=icon, tooltip_text=tooltip)
        button.connect("clicked", lambda b: callback())
        return button

    # ---------- Trackwechsel, Wellenform und Analyse ----------
    def _on_track_changed(self, force=False):
        track = self.player.track
        path = track.path if track is not None else None
        if track is not self._loaded_track or path != self._loaded_path:
            self._loaded_track, self._loaded_path = track, path
            self._result = None
            self._duration = 0.0
            self.deck.reset()
            self._title.set_label(
                "Kein Track geladen" if track is None
                else (f"{track.artist} – {track.title}" if track.artist else track.title))
            force = True
        self._rebuild()
        if force and self.get_mapped():              # nur laden, solange das Panel sichtbar ist
            self._load_waveform()

    def _load_waveform(self):
        track = self._loaded_track
        if track is None or not track.path:
            self._status.set_label("Kein Track mit Audiodatei geladen. Doppelklick oder "
                                   "Rechtsklick → „In Deck laden“ auf einen Track.")
            return
        if not self._duration:
            cached = analysis.load_cached_waveform(track.path)     # Länge aus dem Zwischenspeicher
            self._duration = cached[1] if cached else float(track.duration or 0)
        if not self._busy:
            self._status.set_label("Kein Raster – „Analysieren“ ermittelt Tempo und Raster."
                                   if track.grid is None else "")

    def _run_job(self, then):
        """Dekodiert und analysiert die Datei im Hintergrund; `then`: "constant", "dynamic", "key"
        oder None."""
        if self._busy or self._loaded_track is None:
            return
        self._busy = True
        track, path = self._loaded_track, self._loaded_path
        self._status.set_label("Analysiere … (Dekodieren)")

        def progress(seconds):
            GLib.idle_add(self._status.set_label, f"Analysiere … Dekodieren bei {fmt_time(seconds)}",
                          priority=GLib.PRIORITY_DEFAULT)

        def worker():
            analysis.background_priority()
            try:
                samples = analysis.decode_mono(path, progress=progress)
                result = analysis.analyze_samples(samples)
            except Exception as err:        # an der Thread-Grenze: jeden Fehler melden
                GLib.idle_add(self._job_failed, str(err), priority=GLib.PRIORITY_DEFAULT)
                return
            GLib.idle_add(self._job_done, track, path, result, then, priority=GLib.PRIORITY_DEFAULT)

        threading.Thread(target=worker, daemon=True).start()

    def _job_failed(self, message):
        self._busy = False
        self._status.set_label(f"Analyse fehlgeschlagen: {message}")

    def _job_done(self, track, path, result, then):
        self._busy = False
        analysis.save_cached_waveform(path, result["waveform"], result["duration"])
        if track is not self._loaded_track or path != self._loaded_path:             # inzwischen anderer Track geladen
            return
        self._result = result
        self._duration = result["duration"]
        if then == "key":
            self._take_key()
        elif then:
            self._apply_result(dynamic=(then == "dynamic"))
        else:
            self._status.set_label("Wellenform fertig. „Analysieren“ ermittelt Tempo und Raster."
                                   if track.grid is None else "")

    def _analyze(self, dynamic):
        if self._busy or self._loaded_track is None:
            return
        if self._result is None:
            self._run_job("dynamic" if dynamic else "constant")
        else:
            self._apply_result(dynamic)

    def _apply_result(self, dynamic):
        result = self._result
        track = self._loaded_track
        downbeat = track.grid.get("downbeat", 0) if track.grid else 0
        if dynamic:
            beats = analysis.extend_beats(
                analysis.dynamic_beats(result["beat_env"], result["bpm"]), self._duration)
            grid = beatgrid.make_dynamic(beats, downbeat)
            self._status.set_label(f"Dynamisches Raster: {len(beats)} Beats. Bitte prüfen.")
        else:
            grid = beatgrid.make_constant(result["bpm"], result["offset"], downbeat)
            self._status.set_label(
                f"Analyse: {result['bpm']:.2f} BPM (Güte {result['quality']:.1f}). Bitte prüfen; "
                "bei halbem oder doppeltem Tempo helfen ½ und 2×, den Takt legt „Takt 1 hier“ fest.")
        key = None
        if self.deck.analyze_key and not track.musical_key:        # mit dem Raster gekoppelt
            text, key = self._found_key(replace=False)
            self._status.set_label(self._status.get_label() + " " + text)
        self.deck.set_analysis(grid, key)

    def _analyze_key(self):
        if self._busy or self._loaded_track is None:
            return
        if self._result is None:
            self._run_job("key")
        else:
            self._take_key()

    def _take_key(self):
        text, key = self._found_key(replace=True)
        self._status.set_label(text)
        self.deck.set_analysis(key=key)

    def _found_key(self, replace):
        """(Meldung, erkannte Tonart zum Übernehmen oder None); nur für einen leeren Eintrag, außer
        replace. Gespeichert wird im eingestellten Tonart-Format (sonst als „Am“)."""
        track = self._loaded_track
        pitch, minor, confidence = self._result.get("key", (None, None, 0.0))
        if pitch is None:
            return "Keine Tonart erkennbar.", None
        fmt = keys.current_format()
        found = keys.name(pitch, minor, fmt if fmt != "original" else "musical")
        sure = "" if confidence >= KEY_SURE else " (unsicher)"
        before = track.musical_key
        if before and not replace:
            return "", None
        if keys.parse(before) == (pitch, minor):
            return f"Tonart: {found}{sure} – wie bisher.", None
        was = f" (vorher {keys.convert(before)})" if before else ""
        return f"Tonart: {found}{sure}{was}.", found

    # ---------- Anzeige auffrischen ----------
    def _rebuild(self):
        """Raster, Cues und Schaltflächen nach einer Änderung im Deck neu anzeigen."""
        track = self.deck.track
        grid = track.grid if track else None
        cues = track.cues if track else []
        self._updating = True
        self._bpm_spin.set_value(grid["bpm"] if grid else 120.0)
        self._updating = False
        if not grid:
            self._grid_mode.set_label("kein Raster")
        elif beatgrid.is_dynamic(grid):
            self._grid_mode.set_label(f"dynamisch ({len(grid['beats'])} Beats)")
        else:
            self._grid_mode.set_label(f"konstant, erster Beat bei {fmt_time(grid['offset'])}")

        key = track.musical_key if track else ""
        self._key_label.set_label(keys.convert(key) if key else "–")

        self._undo_button.set_sensitive(self.deck.can_undo)
        self._redo_button.set_sensitive(self.deck.can_redo)
        self._refresh_cues(cues)
        self._refresh_loop()

    def _refresh_loop(self):
        loop = self.player.loop
        self._updating = True
        nearest = min(range(len(LOOP_SIZES)), key=lambda i: abs(LOOP_SIZES[i] - self.deck.loop_beats))
        self._loop_size.set_selected(nearest)
        self._updating = False
        grid = self.deck.grid
        if loop:
            self._loop_button.add_css_class("suggested-action")
        else:
            self._loop_button.remove_css_class("suggested-action")
        if loop:
            length = loop[1] - loop[0]
            period = beatgrid.period_at(grid, loop[0]) if grid else 0
            beats = f" ({length / period:.2f} Beats)" if period else ""
            self._loop_info.set_label(f"Loop {fmt_time(loop[0])} – {fmt_time(loop[1])}{beats}; "
                                      "sichern mit der Memory-Cue- oder einer freien Hot-Cue-Taste")
        elif self.deck.loop_in is not None:
            self._loop_info.set_label(f"Loop-In bei {fmt_time(self.deck.loop_in)} gesetzt – "
                                      "Loop-Out startet den Loop")
        else:
            self._loop_info.set_label("")

    def _refresh_pad(self, cues):
        by_slot = {c.slot: c for c in cues if c.slot >= 0}
        for slot, label in enumerate(self._pad_labels):
            letter = "ABCDEFGH"[slot]
            cue = by_slot.get(slot)
            if cue is None:
                label.set_markup(f'<span foreground="#888888">{letter}</span>')
            else:
                label.set_markup(f'<span foreground="{_hex(cue_color(cue))}" weight="bold">'
                                 f"{letter}{'⟲' if cue.kind == 'loop' else ''}</span>")

    def _refresh_cues(self, cues):
        self._refresh_pad(cues)
        memory = sorted((c for c in cues if c.slot < 0), key=lambda c: c.start)
        hot = sorted((c for c in cues if c.slot >= 0), key=lambda c: c.slot)
        for listbox, items in ((self._memory_list, memory), (self._hot_list, hot)):
            row = listbox.get_row_at_index(0)          # nur Zeilen entfernen, nicht den Hinweis
            while row is not None:
                listbox.remove(row)
                row = listbox.get_row_at_index(0)
            for number, cue in enumerate(items, 1):
                listbox.append(self._cue_row(cue, str(number) if cue.slot < 0 else cue_letter(cue)))
        self._memory_frame.set_label(f"Memory-Cues ({len(memory)}/{MEMORY_CUE_COUNT})")
        # Platz nur nehmen, wenn es etwas zu zeigen gibt
        filled = bool(memory or hot)
        self._cues_box.set_vexpand(filled)
        for scroll in self._cue_scrolls:
            scroll.set_vexpand(filled)
        if self._rows != (len(memory), len(hot)):
            self._rows = (len(memory), len(hot))
            self.on_rows()

    def set_cue_limit(self, height):
        """So hoch dürfen die beiden Cue-Listen werden; was nicht hineinpasst, scrollt darin."""
        for scroll in self._cue_scrolls:
            scroll.set_max_content_height(height)

    def _cue_row(self, cue, mark):
        row = Gtk.Box(spacing=6, margin_top=3, margin_bottom=3, margin_start=6, margin_end=6)
        row.append(Gtk.Label(use_markup=True, width_chars=2,
                             label=f'<span foreground="{_hex(cue_color(cue))}" weight="bold">'
                                   f"{mark}</span>"))
        row.append(Gtk.Label(label="Loop" if cue.kind == "loop" else "Cue", width_chars=4, xalign=0))
        info = fmt_time(cue.start)
        if cue.kind == "loop" and cue.end is not None:
            period = beatgrid.period_at(self.deck.grid, cue.start) if self.deck.grid else 0
            beats = f", {(cue.end - cue.start) / period:.2f} Beats" if period else ""
            info += f" – {fmt_time(cue.end)}{beats}"
        row.append(Gtk.Label(label=info, xalign=0, width_chars=24))

        name = Gtk.Entry(text=cue.name, placeholder_text="Name", hexpand=True, width_chars=6)
        name.connect("changed", lambda e, c=cue: self._on_cue_name(c, e.get_text()))
        row.append(name)

        row.append(self._icon_button("go-jump-symbolic", "Hierhin springen",
                                     lambda c=cue: self.deck.trigger_cue(c)))
        row.append(self._icon_button("media-playback-start-symbolic",
                                     "Ab hier abspielen (startet die Wiedergabe, wenn sie steht)",
                                     lambda c=cue: self.deck.trigger_cue(c, play=True)))
        row.append(self._icon_button("mark-location-symbolic", "An die Abspielposition setzen",
                                     lambda c=cue: self.deck.move_cue(c)))
        if cue.kind == "loop":
            auto = Gtk.ToggleButton(label="Auto", active=cue.auto,
                                    tooltip_text="Auto-Loop: Die Schleife startet von selbst, "
                                                 "sobald die Wiedergabe ihren Anfang erreicht")
            if cue.auto:
                auto.add_css_class("suggested-action")
            auto.connect("toggled", lambda b, c=cue: self._on_auto(b, c))
            row.append(auto)
            row.append(self._button("½", lambda c=cue: self.deck.scale_loop_cue(c, 0.5)))
            row.append(self._button("2×", lambda c=cue: self.deck.scale_loop_cue(c, 2.0)))
        row.append(self._icon_button("edit-delete-symbolic", "Löschen",
                                     lambda c=cue: self.deck.delete_cue(c)))
        return row

    def _on_auto(self, button, cue):
        on = button.get_active()
        (button.add_css_class if on else button.remove_css_class)("suggested-action")
        self.deck.set_cue_auto(cue, on)

    def _on_cue_name(self, cue, text):
        cue.name = text
        self.deck.touch()                            # nur speichern, die Liste nicht neu aufbauen

    # ---------- Eingaben ----------
    def _on_bpm_spin(self, spin):
        if self._updating:
            return
        grid = self.deck.grid
        value = spin.get_value()
        if grid and abs(value - grid["bpm"]) < 0.0049:           # nur echte Änderungen
            return
        self.deck.set_bpm(value)

    def _on_loop_size(self, dropdown, _pspec):
        if not self._updating:
            self.deck.set_loop_beats(LOOP_SIZES[dropdown.get_selected()])

    def _tick(self):
        if not self.get_mapped():
            return GLib.SOURCE_CONTINUE
        self._time_label.set_label(fmt_time(self.player.display_position()))
        return GLib.SOURCE_CONTINUE