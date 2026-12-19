"""Deck-Panel: Detailansicht des Players für den geladenen Track.

Zeigt Wellenform (Übersicht und Ausschnitt), Beatgrid, Loops und Cues und bearbeitet sie direkt über
das Deck (Änderungen gelten sofort, Rückgängig ist möglich). Die Analyse (Tempo und Raster) läuft auf
Wunsch im Hintergrund; die Wellenform wird beim Einblenden aus dem Zwischenspeicher geladen oder
berechnet.
"""
import threading

import gi
gi.require_version("Gtk", "4.0")
from gi.repository import Gtk, GLib

import analysis
import beatgrid
import keys
from deck import LOOP_SIZES
from deckcontrols import size_label
from models import HOT_CUE_COUNT, MEMORY_CUE_COUNT
from waveform import WaveformView, cue_color, cue_letter


KEY_SURE = 0.03     # Sicherheit der Tonart-Analyse, ab der sie nicht als „unsicher“ gilt


def fmt_time(seconds):
    seconds = max(0.0, seconds)
    return f"{int(seconds // 60)}:{seconds % 60:06.3f}"


def _hex(rgb):
    return "#%02x%02x%02x" % tuple(int(c * 255) for c in rgb)


class DeckPanel(Gtk.Box):
    def __init__(self, deck, player):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=10,
                         margin_top=10, margin_bottom=10, margin_start=12, margin_end=12)
        self.deck = deck
        self.player = player
        self._loaded_track = None            # Track, für den die Anzeige gerade aufgebaut ist
        self._result = None                  # Ergebnis der Analyse (mit Onset-Verlauf)
        self._busy = False
        self._updating = False               # unterdrückt Rückmeldungen beim Setzen von Eingabefeldern
        self._duration = 0.0
        self._scrub_resume = False           # lief die Wiedergabe, als das Ziehen der Wellenform begann?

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

        self._overview = WaveformView(detail=False, height=64)
        self._detail = WaveformView(detail=True, window=8.0, height=170)
        for view in (self._overview, self._detail):
            view.connect("seek-requested", self._on_seek)
            view.connect("step-requested", self._on_step)
            view.connect("scrub-changed", self._on_scrub)
        self.append(self._overview)
        self.append(self._detail)

        zoom = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 2, 30, 1)
        zoom.set_value(8)
        zoom.set_draw_value(True)
        zoom.set_value_pos(Gtk.PositionType.RIGHT)
        zoom.set_size_request(220, -1)
        zoom.connect("value-changed", lambda s: self._detail.set_window(s.get_value()))
        self._undo_button = self._button("Rückgängig", lambda: self.deck.undo())
        self._redo_button = self._button("Wiederholen", lambda: self.deck.redo())
        self.append(self._row(Gtk.Label(label="Ausschnitt (Sekunden)"), zoom,
                              self._undo_button, self._redo_button))

        # ----- Abspielen -----
        self._play_button = Gtk.Button(icon_name="media-playback-start-symbolic",
                                       tooltip_text="Abspielen / Pause (Leertaste)")
        self._play_button.connect("clicked", lambda b: self.player.toggle())
        self._time_label = Gtk.Label(label="0:00.000 / 0:00.000", xalign=0, width_chars=20)
        self._snap = Gtk.CheckButton(label="Auf Beat einrasten", active=True)
        self._snap.connect("toggled", lambda b: setattr(self.deck, "snap", b.get_active()))
        self.append(self._row(
            self._play_button, self._time_label,
            self._button("◀ Beat", lambda: self.deck.jump_beats(-1)),
            self._button("Beat ▶", lambda: self.deck.jump_beats(1)),
            self._button("◀ Takt", lambda: self.deck.jump_beats(-4)),
            self._button("Takt ▶", lambda: self.deck.jump_beats(4)),
            self._snap))

        # ----- Beatgrid -----
        self._bpm_spin = Gtk.SpinButton.new_with_range(20.0, 400.0, 0.01)
        self._bpm_spin.set_digits(2)
        self._bpm_spin.connect("value-changed", self._on_bpm_spin)
        self._grid_mode = Gtk.Label(xalign=0)
        self._grid_mode.add_css_class("dim-label")
        grid_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin_top=8,
                           margin_bottom=8, margin_start=8, margin_end=8)
        grid_box.append(self._row(
            Gtk.Label(label="BPM"), self._bpm_spin,
            self._button("½", lambda: self.deck.scale_bpm(0.5)),
            self._button("2×", lambda: self.deck.scale_bpm(2.0)),
            self._button("Tap", self.deck.tap),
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
            self._button("Beat hier", lambda: self.deck.beat_here(self._bpm_spin.get_value())),
            self._button("Takt 1 hier", lambda: self.deck.downbeat_here())))
        self.append(Gtk.Frame(label="Beatgrid und Tonart", child=grid_box))

        # ----- Loops -----
        self._loop_size = Gtk.DropDown.new_from_strings([size_label(s) for s in LOOP_SIZES])
        self._loop_size.connect("notify::selected", self._on_loop_size)
        self._loop_info = Gtk.Label(xalign=0)
        self._loop_info.add_css_class("dim-label")
        loop_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin_top=8,
                           margin_bottom=8, margin_start=8, margin_end=8)
        loop_box.append(self._row(
            Gtk.Label(label="Beats"), self._loop_size,
            self._button("Loop-In (I)", lambda: self.deck.set_loop_in()),
            self._button("Loop-Out (O)", lambda: self.deck.set_loop_out()),
            self._button("Loop an/aus (L)", lambda: self.deck.toggle_loop()),
            self._button("½", lambda: self.deck.resize_loop(0.5)),
            self._button("2×", lambda: self.deck.resize_loop(2.0)),
            self._button("◀", lambda: self.deck.move_loop(-1)),
            self._button("▶", lambda: self.deck.move_loop(1)),
            self._button("Reloop", lambda: self.deck.reloop())))
        loop_box.append(self._row(
            self._button("Loop als Memory-Cue sichern", lambda: self.deck.add_loop_cue(hot=False)),
            self._button("Loop als Hot Cue sichern", lambda: self.deck.add_loop_cue(hot=True)),
            self._loop_info))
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
        memory_scroll = Gtk.ScrolledWindow(child=self._memory_list, min_content_height=130, vexpand=True)
        hot_scroll = Gtk.ScrolledWindow(child=self._hot_list, min_content_height=130, vexpand=True)

        memory_buttons = self._row(
            self._button("◀ M", lambda: self.deck.jump_memory(-1)),
            self._button("Memory-Cue (M)", lambda: self.deck.add_memory_cue()),
            self._button("M ▶", lambda: self.deck.jump_memory(1)))
        self._memory_frame = Gtk.Frame(label="Memory-Cues",
                                       child=column(memory_buttons, memory_scroll))
        hot_frame = Gtk.Frame(label="Hot Cues", child=column(pad, hot_scroll))
        cues = Gtk.Box(spacing=10, homogeneous=True, vexpand=True)
        cues.append(self._memory_frame)
        cues.append(hot_frame)
        self.append(cues)

    @staticmethod
    def _row(*widgets):
        row = Gtk.Box(spacing=8)
        for widget in widgets:
            row.append(widget)
        return row

    @staticmethod
    def _button(label, callback):
        button = Gtk.Button(label=label)
        button.connect("clicked", lambda b: callback())
        return button

    @staticmethod
    def _icon_button(icon, tooltip, callback):
        button = Gtk.Button(icon_name=icon, tooltip_text=tooltip)
        button.connect("clicked", lambda b: callback())
        return button

    # ---------- Trackwechsel, Wellenform und Analyse ----------
    def _on_track_changed(self, force=False):
        track = self.player.track
        if track is not self._loaded_track:
            self._loaded_track = track
            self._result = None
            self._duration = 0.0
            self.deck.reset()
            self._title.set_label(
                "Kein Track geladen" if track is None
                else (f"{track.artist} – {track.title}" if track.artist else track.title))
            self._overview.set_data(None, 0.0)
            self._detail.set_data(None, 0.0)
            force = True
        self._rebuild()
        if force and self.get_mapped():              # nur laden, solange das Panel sichtbar ist
            self._load_waveform()

    def _load_waveform(self):
        track = self._loaded_track
        if track is None or not track.path:
            self._status.set_label("Kein Track mit Audiodatei geladen. Doppelklick oder "
                                   "Rechtsklick „In Deck A/B öffnen“ auf einen Track.")
            return
        if self._overview.waveform is not None:
            return
        cached = analysis.load_cached_waveform(track.path)
        if cached is not None:
            self._show_waveform(*cached)
            self._status.set_label("Kein Raster – „Analysieren“ ermittelt Tempo und Raster."
                                   if track.grid is None else "")
        else:
            self._run_job(None)

    def _show_waveform(self, waveform, duration):
        self._duration = duration
        self._overview.set_data(waveform, duration)
        self._detail.set_data(waveform, duration)

    def _run_job(self, then):
        """Dekodiert und analysiert die Datei im Hintergrund; `then`: "constant", "dynamic", "key"
        oder None."""
        if self._busy or self._loaded_track is None:
            return
        self._busy = True
        track = self._loaded_track
        self._status.set_label("Analysiere … (Dekodieren)")

        def progress(seconds):
            GLib.idle_add(self._status.set_label, f"Analysiere … Dekodieren bei {fmt_time(seconds)}")

        def worker():
            try:
                samples = analysis.decode_mono(track.path, progress=progress)
                result = analysis.analyze_samples(samples)
            except Exception as err:        # an der Thread-Grenze: jeden Fehler melden
                GLib.idle_add(self._job_failed, str(err))
                return
            GLib.idle_add(self._job_done, track, result, then)

        threading.Thread(target=worker, daemon=True).start()

    def _job_failed(self, message):
        self._busy = False
        self._status.set_label(f"Analyse fehlgeschlagen: {message}")

    def _job_done(self, track, result, then):
        self._busy = False
        analysis.save_cached_waveform(track.path, result["waveform"], result["duration"])
        if track is not self._loaded_track:             # inzwischen anderer Track geladen
            return
        self._result = result
        self._show_waveform(result["waveform"], result["duration"])
        if then == "key":
            self._status.set_label(self._apply_key(replace=True))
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
        if self.deck.analyze_key and not track.musical_key:        # mit dem Raster gekoppelt
            self._status.set_label(self._status.get_label() + " " + self._apply_key(replace=False))
        self.deck.set_grid(grid)

    def _analyze_key(self):
        if self._busy or self._loaded_track is None:
            return
        if self._result is None:
            self._run_job("key")
        else:
            self._status.set_label(self._apply_key(replace=True))

    def _apply_key(self, replace):
        """Übernimmt die erkannte Tonart (nur in einen leeren Eintrag, außer replace) und gibt eine
        Meldung zurück. Gespeichert wird im eingestellten Tonart-Format (sonst als „Am“)."""
        track = self._loaded_track
        pitch, minor, confidence = self._result.get("key", (None, None, 0.0))
        if pitch is None:
            return "Keine Tonart erkennbar."
        fmt = keys.current_format()
        found = keys.name(pitch, minor, fmt if fmt != "original" else "musical")
        sure = "" if confidence >= KEY_SURE else " (unsicher)"
        before = track.musical_key
        if before and not replace:
            return ""
        if keys.parse(before) == (pitch, minor):
            return f"Tonart: {found}{sure} – wie bisher."
        track.musical_key = found
        self.deck.touch()                               # speichern
        self._rebuild()
        was = f" (vorher {keys.convert(before)})" if before else ""
        return f"Tonart: {found}{sure}{was}."

    # ---------- Anzeige auffrischen ----------
    def _rebuild(self):
        """Raster, Cues und Schaltflächen nach einer Änderung im Deck neu anzeigen."""
        track = self.deck.track
        grid = track.grid if track else None
        cues = track.cues if track else []
        self._overview.set_grid(grid)
        self._detail.set_grid(grid)
        self._overview.set_cues(cues)
        self._detail.set_cues(cues)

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
        self._detail.set_active_loop(loop)
        self._overview.set_active_loop(loop)
        self._updating = True
        nearest = min(range(len(LOOP_SIZES)), key=lambda i: abs(LOOP_SIZES[i] - self.deck.loop_beats))
        self._loop_size.set_selected(nearest)
        self._updating = False
        grid = self.deck.grid
        if loop:
            length = loop[1] - loop[0]
            period = beatgrid.period_at(grid, loop[0]) if grid else 0
            beats = f" ({length / period:.2f} Beats)" if period else ""
            self._loop_info.set_label(f"Schleife {fmt_time(loop[0])} – {fmt_time(loop[1])}{beats}")
        elif self.deck.loop_in is not None:
            self._loop_info.set_label(f"Loop-In bei {fmt_time(self.deck.loop_in)} gesetzt – "
                                      "Loop-Out (O) startet die Schleife")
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
            child = listbox.get_first_child()
            while child is not None:
                following = child.get_next_sibling()
                listbox.remove(child)
                child = following
            for number, cue in enumerate(items, 1):
                listbox.append(self._cue_row(cue, str(number) if cue.slot < 0 else cue_letter(cue)))
        self._memory_frame.set_label(f"Memory-Cues ({len(memory)}/{MEMORY_CUE_COUNT})")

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
            auto.connect("toggled", lambda b, c=cue: self.deck.set_cue_auto(c, b.get_active()))
            row.append(auto)
            row.append(self._button("½", lambda c=cue: self.deck.scale_loop_cue(c, 0.5)))
            row.append(self._button("2×", lambda c=cue: self.deck.scale_loop_cue(c, 2.0)))
        row.append(self._icon_button("edit-delete-symbolic", "Löschen",
                                     lambda c=cue: self.deck.delete_cue(c)))
        return row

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

    def _on_step(self, view, direction, bar):
        """Linksklick in der Detailansicht: einen Beat (mit Umschalt: einen Takt) zurück oder vor."""
        if self._loaded_track is None:
            return
        beats = 4 if bar else 1
        if (self.player.mode != "stopped" and self.deck.grid
                and self.deck.jump_beats(direction * beats)):
            return
        self._on_seek(view, self.player.position() + direction * (4.0 if bar else 1.0))

    def _on_scrub(self, view, active):
        """Beim Ziehen der Wellenform ruht die Wiedergabe; nach dem Loslassen läuft sie weiter."""
        if active:
            self._scrub_resume = self.player.mode == "playing"
            if self._scrub_resume:
                self.player.toggle()                              # Pause
        else:
            if self._scrub_resume and self.player.mode == "paused":
                self.player.toggle()
            self._scrub_resume = False

    def _on_seek(self, view, seconds):
        track = self._loaded_track
        if track is None:
            return
        seconds = max(0.0, min(seconds, self._duration or seconds))
        if self.player.mode == "stopped":
            self.player.load_track(track, start=seconds)     # nach Stopp/Ende wieder bereit machen
        else:
            self.player.seek(seconds)

    def _tick(self):
        if not self.get_mapped():
            return GLib.SOURCE_CONTINUE
        t = self.player.display_position()
        self._overview.set_position(t)
        self._detail.set_position(t)
        half = self._detail.window / 2
        self._overview.view_range = (t - half, t + half)
        self._time_label.set_label(f"{fmt_time(t)} / {fmt_time(self._duration)}")
        self._play_button.set_icon_name(
            "media-playback-pause-symbolic" if self.player.mode == "playing"
            else "media-playback-start-symbolic")
        return GLib.SOURCE_CONTINUE