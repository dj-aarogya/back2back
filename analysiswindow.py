"""Fenster "Analyse und Cues": Wellenform, Beatgrid (Tempo, Lage, Takt) und Cue-Punkte bearbeiten.

Das Fenster arbeitet auf Kopien; erst "Sichern" übernimmt Raster und Cues in den Track.
Zum Anhören benutzt es den Player des Hauptfensters.
"""
import copy as copy_module
import dataclasses
import threading
import time

import gi
gi.require_version("Gtk", "4.0")
from gi.repository import Gtk, GLib

import analysis
import beatgrid
import tips
from models import Cue, HOT_CUE_COLORS, HOT_CUE_COUNT, MEMORY_CUE_COLOR
from waveform import WaveformView, cue_color, cue_letter

LOOP_CHOICES = [(0.5, "½ Beat"), (1, "1 Beat"), (2, "2 Beats"), (4, "4 Beats"),
                (8, "8 Beats"), (16, "16 Beats"), (32, "32 Beats")]


def fmt_time(seconds):
    seconds = max(0.0, seconds)
    return f"{int(seconds // 60)}:{seconds % 60:06.3f}"


def _hex(rgb):
    return "#%02x%02x%02x" % tuple(int(c * 255) for c in rgb)


class AnalysisWindow(Gtk.Window):
    """on_apply({"grid": …, "cues": […]}) wird beim Sichern aufgerufen."""

    def __init__(self, parent, track, player, on_apply):
        super().__init__(title=f"Analyse und Cues – {track.title}", transient_for=parent)
        self.set_default_size(1100, 860)
        self._track = track
        self._player = player
        self._on_apply = on_apply
        self._grid = copy_module.deepcopy(track.grid)
        self._cues = [dataclasses.replace(c) for c in track.cues]
        self._duration = float(track.duration or 0)
        self._pos = 0.0
        self._result = None                  # Ergebnis der Analyse (enthält den Onset-Verlauf)
        self._taps = []
        self._busy = False
        self._updating = False               # unterdrückt Rückmeldungen beim Setzen von Eingabefeldern

        self._build()
        self._set_grid(self._grid)
        self._refresh_cues()
        self._start()
        self._tick_id = GLib.timeout_add(40, self._tick)
        self.connect("close-request", self._on_close_request)

    # ---------- Aufbau ----------
    def _build(self):
        track = self._track
        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10,
                       margin_top=12, margin_bottom=12, margin_start=12, margin_end=12)

        title = Gtk.Label(label=f"{track.artist} – {track.title}" if track.artist else track.title,
                          xalign=0)
        title.add_css_class("title-4")
        self._status = Gtk.Label(xalign=0, wrap=True)
        self._status.add_css_class("dim-label")
        root.append(title)
        root.append(self._status)

        self._overview = WaveformView(detail=False, height=72)
        self._detail = WaveformView(detail=True, window=8.0, height=190)
        for view in (self._overview, self._detail):
            view.connect("seek-requested", self._on_seek)
        root.append(self._overview)
        root.append(self._detail)

        zoom = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 2, 30, 1)
        zoom.set_value(8)
        zoom.set_draw_value(True)
        zoom.set_value_pos(Gtk.PositionType.RIGHT)
        zoom.set_size_request(220, -1)
        zoom.connect("value-changed", lambda s: self._detail.set_window(s.get_value()))
        root.append(self._row(Gtk.Label(label="Ausschnitt (Sekunden)"), zoom))

        # ----- Abspielen -----
        self._play_button = Gtk.Button(icon_name="media-playback-start-symbolic",
                                       tooltip_text="Play / Pause")
        self._play_button.connect("clicked", lambda b: self._on_play())
        self._time_label = Gtk.Label(label="0:00.000 / 0:00.000", xalign=0, width_chars=20)
        self._snap = Gtk.CheckButton(label="Auf Beat einrasten", active=True,
                                     tooltip_text=tips.SNAP_TIP_ANALYSIS)
        root.append(self._row(
            self._play_button, self._time_label,
            self._button("◀ Beat", lambda: self._jump_beat(-1)),
            self._button("Beat ▶", lambda: self._jump_beat(1)),
            self._button("◀ Takt", lambda: self._jump_beat(-4)),
            self._button("Takt ▶", lambda: self._jump_beat(4)),
            self._snap))

        # ----- Beatgrid -----
        grid_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin_top=8,
                           margin_bottom=8, margin_start=8, margin_end=8)
        self._bpm_spin = Gtk.SpinButton.new_with_range(20.0, 400.0, 0.01)
        self._bpm_spin.set_digits(2)
        self._bpm_spin.connect("value-changed", self._on_bpm_spin)
        self._grid_mode = Gtk.Label(xalign=0)
        self._grid_mode.add_css_class("dim-label")
        grid_box.append(self._row(
            Gtk.Label(label="BPM"), self._bpm_spin,
            self._button("½", lambda: self._scale_bpm(0.5), "BPM ½"),
            self._button("2×", lambda: self._scale_bpm(2.0), "BPM 2×"),
            self._button("Tap", self._on_tap),
            self._grid_mode))
        self._analyze_button = self._button("Analysieren", lambda: self._analyze(dynamic=False))
        self._dynamic_button = self._button("Dynamisch analysieren",
                                            lambda: self._analyze(dynamic=True))
        grid_box.append(self._row(
            self._analyze_button, self._dynamic_button,
            self._button("Raster löschen", lambda: self._set_grid(None))))
        grid_box.append(self._row(
            Gtk.Label(label="Raster verschieben"),
            self._button("−10 ms", lambda: self._nudge(-0.010)),
            self._button("−1 ms", lambda: self._nudge(-0.001)),
            self._button("+1 ms", lambda: self._nudge(0.001)),
            self._button("+10 ms", lambda: self._nudge(0.010)),
            self._button("Beat hier", self._beat_here),
            self._button("Takt 1 hier", self._downbeat_here)))
        frame = Gtk.Frame(label="Beatgrid", child=grid_box)
        root.append(frame)

        # ----- Cues -----
        self._loop_choice = Gtk.DropDown.new_from_strings([label for _, label in LOOP_CHOICES])
        self._loop_choice.set_selected(3)
        cue_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin_top=8,
                          margin_bottom=8, margin_start=8, margin_end=8)
        cue_box.append(self._row(
            self._button("Memory-Cue", lambda: self._add_cue("cue", hot=False)),
            self._button("Hotcue setzen", lambda: self._add_cue("cue", hot=True)),
            self._button("Loop setzen", lambda: self._add_cue("loop", hot=True)),
            self._loop_choice))
        self._cue_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        cue_box.append(Gtk.ScrolledWindow(child=self._cue_list, min_content_height=150,
                                          vexpand=True))
        root.append(Gtk.Frame(label="Cue-Punkte und Loops", child=cue_box, vexpand=True))

        # ----- Schaltflächen -----
        cancel = Gtk.Button(label="Abbrechen")
        cancel.connect("clicked", lambda b: self.close())
        save = Gtk.Button(label="Sichern")
        save.add_css_class("suggested-action")
        save.connect("clicked", lambda b: self._save())
        buttons = Gtk.Box(spacing=8, halign=Gtk.Align.END)
        buttons.append(cancel)
        buttons.append(save)
        root.append(buttons)
        self.set_child(root)

    @staticmethod
    def _row(*widgets):
        row = Gtk.Box(spacing=8)
        for widget in widgets:
            row.append(widget)
        return row

    @staticmethod
    def _button(label, callback, tip=None):
        button = Gtk.Button(label=label, tooltip_text=tips.GRID_TIPS.get(tip or label))
        button.connect("clicked", lambda b: callback())
        return button

    # ---------- Start: Wellenform laden, bei Bedarf analysieren ----------
    def _start(self):
        path = self._track.path
        if not path:
            self._status.set_label("Der Track hat keine Audiodatei.")
            return
        cached = analysis.load_cached_waveform(path)
        if cached is not None:
            waveform, duration = cached
            self._show_waveform(waveform, duration)
            if self._grid is None:                       # kein Raster: gleich vorschlagen
                self._run_job("constant")
            else:
                self._status.set_label("Wellenform aus dem Zwischenspeicher. „Analysieren“ "
                                       "berechnet Tempo und Raster neu.")
        else:
            self._run_job("constant" if self._grid is None else None)

    def _show_waveform(self, waveform, duration):
        self._duration = duration
        self._overview.set_data(waveform, duration)
        self._detail.set_data(waveform, duration)

    def _run_job(self, then):
        """Dekodiert und analysiert die Datei im Hintergrund; `then`: "constant", "dynamic" oder None."""
        if self._busy:
            return
        self._busy = True
        self._status.set_label("Analysiere … (Dekodieren)")
        path = self._track.path

        def progress(seconds):
            GLib.idle_add(self._status.set_label, f"Analysiere … Dekodieren bei {fmt_time(seconds)}")

        def worker():
            analysis.background_priority()
            try:
                samples = analysis.decode_mono(path, progress=progress)
                result = analysis.analyze_samples(samples)
            except Exception as err:       # an der Thread-Grenze: jeden Fehler melden
                GLib.idle_add(self._job_failed, str(err))
                return
            GLib.idle_add(self._job_done, result, then)

        threading.Thread(target=worker, daemon=True).start()

    def _job_failed(self, message):
        self._busy = False
        self._status.set_label(f"Analyse fehlgeschlagen: {message}")

    def _job_done(self, result, then):
        self._busy = False
        self._result = result
        analysis.save_cached_waveform(self._track.path, result["waveform"], result["duration"])
        self._show_waveform(result["waveform"], result["duration"])
        if then:
            self._apply_result(dynamic=(then == "dynamic"))
        else:
            self._status.set_label("Analyse fertig.")

    # ---------- Zeit und Abspielen ----------
    def _time(self):
        player = self._player
        if player.track is self._track and player.mode != "stopped":
            self._pos = player.position()
        return self._pos

    def _tick(self):
        t = self._time()
        self._overview.set_position(t)
        self._detail.set_position(t)
        self._overview.view_range = (t - self._detail.window / 2, t + self._detail.window / 2)
        self._time_label.set_label(f"{fmt_time(t)} / {fmt_time(self._duration)}")
        playing = self._player.track is self._track and self._player.mode == "playing"
        self._play_button.set_icon_name(
            "media-playback-pause-symbolic" if playing else "media-playback-start-symbolic")
        return GLib.SOURCE_CONTINUE

    def _on_seek(self, view, seconds):
        seconds = max(0.0, min(seconds, self._duration or seconds))
        self._pos = seconds
        if self._player.track is self._track and self._player.mode != "stopped":
            self._player.seek(seconds)

    def _on_play(self):
        if self._player.track is self._track and self._player.mode != "stopped":
            self._player.toggle()
        else:
            self._player.play_track(self._track, start=self._pos)

    def _jump_beat(self, count):
        """Zum nächsten bzw. vorigen Beat (count = ±1) oder Takt (±4) springen."""
        grid = self._grid
        if not grid:
            return
        t = self._time()
        step = 1 if count > 0 else -1
        target = None
        for _ in range(abs(count)):
            span = 2 * beatgrid.period_at(grid, t)
            if step > 0:
                found = beatgrid.beats_in_range(grid, t + 0.005, t + span)
                target = found[0][0] if found else None
            else:
                found = beatgrid.beats_in_range(grid, t - span, t - 0.005)
                target = found[-1][0] if found else None
            if target is None:
                return
            t = target
        self._on_seek(None, t)

    def _snapped(self, t):
        if self._snap.get_active() and self._grid:
            return round(beatgrid.nearest_beat(self._grid, t)[0], 3)
        return round(t, 3)

    # ---------- Beatgrid ----------
    def _set_grid(self, grid):
        self._grid = grid
        self._overview.set_grid(grid)
        self._detail.set_grid(grid)
        self._updating = True
        self._bpm_spin.set_value(grid["bpm"] if grid else 120.0)
        self._updating = False
        if not grid:
            self._grid_mode.set_label("kein Raster")
        elif beatgrid.is_dynamic(grid):
            self._grid_mode.set_label(f"dynamisch ({len(grid['beats'])} Beats)")
        else:
            self._grid_mode.set_label(f"konstant, erster Beat bei {fmt_time(grid['offset'])}")

    def _on_bpm_spin(self, spin):
        if self._updating:
            return
        value = spin.get_value()
        if self._grid and abs(value - self._grid["bpm"]) < 0.0049:   # nur echte Änderungen
            return
        self._apply_bpm(value)

    def _apply_bpm(self, bpm):
        """Neues Tempo setzen; der Beat an der Abspielposition bleibt, wo er ist."""
        t = self._time()
        if self._grid:
            grid = beatgrid.with_bpm(self._grid, bpm, t)
        else:
            grid = beatgrid.make_constant(bpm, t % (60.0 / bpm))
        self._set_grid(grid)

    def _scale_bpm(self, factor):
        bpm = self._grid["bpm"] if self._grid else self._bpm_spin.get_value()
        new = bpm * factor
        if 20.0 <= new <= 400.0:
            self._apply_bpm(new)

    def _on_tap(self):
        now = time.monotonic()
        if self._taps and now - self._taps[-1] > 2.5:
            self._taps = []
        self._taps = (self._taps + [now])[-8:]
        bpm = beatgrid.bpm_from_taps(self._taps)
        if bpm and 40.0 <= bpm <= 300.0:
            self._apply_bpm(bpm)

    def _nudge(self, dt):
        if self._grid:
            self._set_grid(beatgrid.normalize(beatgrid.shifted(self._grid, dt)))

    def _beat_here(self):
        base = self._grid or {"bpm": self._bpm_spin.get_value(), "offset": 0.0, "downbeat": 0}
        self._set_grid(beatgrid.with_beat_at(base, self._time()))

    def _downbeat_here(self):
        if self._grid:
            self._set_grid(beatgrid.with_downbeat_at(self._grid, self._time()))

    def _analyze(self, dynamic):
        if self._busy:
            return
        if self._result is None:
            self._run_job("dynamic" if dynamic else "constant")
        else:
            self._apply_result(dynamic)

    def _apply_result(self, dynamic):
        result = self._result
        downbeat = self._grid.get("downbeat", 0) if self._grid else 0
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
        self._set_grid(grid)

    # ---------- Cues ----------
    def _add_cue(self, kind, hot):
        t = self._snapped(self._time())
        slot = -1
        if hot:
            used = {c.slot for c in self._cues if c.slot >= 0}
            free = [s for s in range(HOT_CUE_COUNT) if s not in used]
            slot = free[0] if free else -1                  # alle Hot Cues belegt: Memory-Cue
        color = HOT_CUE_COLORS[slot] if slot >= 0 else MEMORY_CUE_COLOR
        cue = Cue(kind=kind, slot=slot, start=t, color=color)
        if kind == "loop":
            beats = LOOP_CHOICES[self._loop_choice.get_selected()][0]
            period = beatgrid.period_at(self._grid, t) if self._grid else 0.5
            if self._grid and beats == int(beats):
                cue.end = round(beatgrid.time_after_beats(self._grid, t, int(beats)), 3)
            else:
                cue.end = round(t + beats * period, 3)
        self._cues.append(cue)
        self._refresh_cues()

    def _refresh_cues(self):
        self._cues.sort(key=lambda c: (c.slot < 0, c.slot if c.slot >= 0 else c.start))
        child = self._cue_list.get_first_child()
        while child is not None:
            following = child.get_next_sibling()
            self._cue_list.remove(child)
            child = following
        for cue in self._cues:
            self._cue_list.append(self._cue_row(cue))
        self._overview.set_cues(self._cues)
        self._detail.set_cues(self._cues)

    def _cue_row(self, cue):
        row = Gtk.Box(spacing=8, margin_top=3, margin_bottom=3, margin_start=6, margin_end=6)
        letter = Gtk.Label(use_markup=True, width_chars=2,
                           label=f'<span foreground="{_hex(cue_color(cue))}" weight="bold">'
                                 f"{cue_letter(cue)}</span>")
        row.append(letter)
        kind = "Loop" if cue.kind == "loop" else "Cue"
        row.append(Gtk.Label(label=kind, width_chars=5, xalign=0))
        info = fmt_time(cue.start)
        if cue.kind == "loop" and cue.end is not None:
            length = cue.end - cue.start
            period = beatgrid.period_at(self._grid, cue.start) if self._grid else 0.0
            beats = f", {length / period:.2f} Beats" if period else ""
            info += f" – {fmt_time(cue.end)}{beats}"
        row.append(Gtk.Label(label=info, xalign=0, width_chars=34))

        name = Gtk.Entry(text=cue.name, placeholder_text="Name", hexpand=True)
        name.connect("changed", lambda e, c=cue: setattr(c, "name", e.get_text()))
        row.append(name)

        row.append(self._icon_button("media-playback-start-symbolic", "Hierhin springen",
                                     lambda c=cue: self._on_seek(None, c.start)))
        row.append(self._icon_button("go-jump-symbolic", "An die Abspielposition setzen",
                                     lambda c=cue: self._move_cue(c)))
        if cue.kind == "loop":
            row.append(self._button("½", lambda c=cue: self._scale_loop(c, 0.5)))
            row.append(self._button("2×", lambda c=cue: self._scale_loop(c, 2.0)))
        row.append(self._icon_button("edit-delete-symbolic", "Löschen",
                                     lambda c=cue: self._delete_cue(c)))
        return row

    def _icon_button(self, icon, tooltip, callback):
        button = Gtk.Button(icon_name=icon, tooltip_text=tooltip)
        button.connect("clicked", lambda b: callback())
        return button

    def _move_cue(self, cue):
        t = self._snapped(self._time())
        if cue.end is not None:
            cue.end = round(cue.end - cue.start + t, 3)         # Länge des Loops bleibt
        cue.start = t
        self._refresh_cues()

    def _scale_loop(self, cue, factor):
        if cue.end is not None:
            cue.end = round(cue.start + (cue.end - cue.start) * factor, 3)
            self._refresh_cues()

    def _delete_cue(self, cue):
        self._cues.remove(cue)
        self._refresh_cues()

    # ---------- Sichern und Schließen ----------
    def _save(self):
        self.close()
        self._on_apply({"grid": self._grid, "cues": self._cues})

    def _on_close_request(self, _window):
        if self._tick_id:
            GLib.source_remove(self._tick_id)
            self._tick_id = 0
        return False
