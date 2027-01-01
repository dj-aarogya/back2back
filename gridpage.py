"""Reiter „Raster und Cues“ im Track-Editor: ansehen, vorhören, gemeinsam verschieben, Cues und Loops setzen.

Gearbeitet wird auf Kopien, erst „Sichern“ im Editor übernimmt sie (changes()). Verschoben werden Raster,
Cues und Loops zusammen – das braucht es nach einem Wechsel der Audiodatei, wenn die neue etwas früher
oder später beginnt. Zum Vorhören wird ein Ausschnitt dekodiert, mit Klicks auf den Beats gemischt und als
kleine Datei über einen eigenen Player gespielt: So sitzen die Klicks auf das Sample genau.
"""
import copy
import dataclasses
import os
import shutil
import tempfile
import threading
import wave
from types import SimpleNamespace

import gi
gi.require_version("Gtk", "4.0")
from gi.repository import Gtk, GLib
import numpy as np

import analysis
import beatgrid
import keys
import shortcuts
import tips
from deck import CUE_AT_TOLERANCE, CUE_BUTTON_TOLERANCE, JUMP_EPSILON, LOOP_SIZES, MIN_LOOP_SECONDS
from deckcontrols import size_label
from deckpanel import _hex, fmt_time
from models import HOT_CUE_COLORS, HOT_CUE_COUNT, MEMORY_CUE_COLOR, MEMORY_CUE_COUNT, Cue
from player import PlayerBar
from waveform import ZOOM_STEP, WaveformView, cue_color, cue_letter, zoom_on_scroll

RATE = 44100
EXCERPT = 60.0                          # s: so viel wird zum Vorhören auf einmal dekodiert
WINDOW_RANGE = (1.0, 32.0)              # Länge des Wellenform-Ausschnitts (s)
RESTART_MS = 200                        # nach dem Verschieben: so lange auf weitere Klicks warten


def with_clicks(samples, start, grid, rate=RATE):
    """Mono-Ausschnitt ab `start` Sekunden mit einem Klick auf jedem Beat (Taktanfang höher und lauter)."""
    out = samples * 0.7
    t = np.arange(int(0.03 * rate)) / rate
    envelope = np.exp(-t * 160.0)
    sounds = {True: 0.6 * np.sin(2 * np.pi * 2400 * t) * envelope, False: 0.4 * np.sin(2 * np.pi * 1600 * t) * envelope}
    for beat, index in beatgrid.beats_in_range(grid, start, start + len(out) / rate):
        at = int(round((beat - start) * rate))
        sound = sounds[beatgrid.bar_position(grid, index) == 0][:max(0, len(out) - at)]
        out[at:at + len(sound)] += sound
    return np.clip(out, -1.0, 1.0)


def _bpm_text(grid):
    return f"{grid['bpm']:.2f} BPM".replace(".", ",") if grid else ""


class _Item:
    """Ein Cue in Arbeit. `offset`: gemeinsame Verschiebung, für die seine Zeiten gelten."""

    def __init__(self, cue, offset=0.0):
        self.cue, self.offset = dataclasses.replace(cue), offset

    def at(self, offset):
        return beatgrid.shifted_cues([self.cue], offset - self.offset)[0] if offset != self.offset else self.cue


class GridPage(Gtk.Box):
    """sound(): (Lautstärke 0–100, stumm) der Decks. on_open(): „Sichern und im Deck öffnen“.
    snap: neue Cues rasten auf den nächsten Beat ein (umschaltbar). pause_decks(): laufende Decks anhalten,
    True, wenn eines lief. keys_of(Aktion): Tasten des Hauptfensters, siehe press()."""

    def __init__(self, track, sound, on_open, needs_check=False, snap=True, pause_decks=lambda: False,
                 keys_of=shortcuts.default_keys):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=10, margin_top=12, margin_bottom=4,
                         margin_start=4, margin_end=12)
        self._track, self._sound, self._pause_decks = track, sound, pause_decks
        self._saved_path = track.path or ""
        self._needs_check = needs_check                  # steht unter „Raster prüfen“
        self._base_grid = copy.deepcopy(track.grid)      # unverschoben: Verschieben rechnet immer von hier
        self._base_offset = 0.0                          # Verschiebung, für die _base_grid gilt
        self._offset = 0.0                               # Verschiebung insgesamt (s)
        self._items = [_Item(cue) for cue in track.cues]
        self.analyzed = False
        self._bar_set = False                            # „Takt 1 hier“ benutzt
        self._touched = False                            # für die gezeigte Datei angepasst
        self._path = None
        self._busy = False
        self._closed = False
        self._result = None                              # Ergebnis der Analyse von _path
        self._excerpt = None                             # (Anfang, Samples) des dekodierten Ausschnitts
        self._wanted_at = None                           # Vorhören ab hier, sobald dekodiert ist
        self._cue_point = None                           # Ziel der Cue-Taste (s)
        self._cue_held = None                            # Cue-Taste gehalten: danach zurück hierher
        self._decoding = False
        self._playing_from = 0.0                         # Stelle im Track, an der die Hördatei beginnt
        self._folder, self._files = None, 0
        self._restart_id = self._tick_id = 0

        self._player = PlayerBar()                       # nur zur Wiedergabe, ohne Anzeige
        self._player.connect("error", lambda _p, text: self._status.set_text(text))

        self._notice = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        text = Gtk.Label(xalign=0, wrap=True, label="Der Track hat eine andere Audiodatei. Beginnt sie früher oder "
                         "später als die alte, liegen Raster und Cues daneben: vorhören und bei Bedarf verschieben.")
        self._checked = Gtk.CheckButton(label="Geprüft, Raster und Cues passen")
        self._notice.append(text)
        self._notice.append(self._checked)
        self.append(self._notice)

        self._info = Gtk.Label(xalign=0)
        self.append(self._info)
        self._overview = WaveformView(height=44)
        self._detail = WaveformView(detail=True, window=4.0, height=120)
        self._detail.playing = lambda: self._player.mode == "playing"
        self._detail.set_tooltip_text("Ziehen: Wellenform verschieben · Klick links oder rechts der Mitte: "
                                      "ein Beat zurück oder vor · Rechtsklick: hierhin · Mausrad: zoomen")
        zoom_on_scroll(self._detail, self._zoom)
        for view in (self._overview, self._detail):
            view.connect("seek-requested", lambda _v, t: self._go(t))
            self.append(view)
        self._detail.connect("step-requested", self._on_step)
        self._detail.connect("scrub-changed", self._on_scrub)
        self._scrubbed = False

        def key(name):
            return f" ({shortcuts.pretty(keys_of(name)[0])})" if keys_of(name) else ""
        self._listen = self._button("Vorhören", self._on_listen, "Abspielen; ab der Linie in der Mitte, über "
                                    "dasselbe Ausgabegerät wie die Decks; laufende Decks halten an" + key("play_pause"))
        self._click = Gtk.CheckButton(label="Metronom", active=True,
                                      tooltip_text="Klick auf jedem Beat beim Vorhören; am Taktanfang höher")
        setattr(self._click, tips.HELP_ATTR, True)       # „Metronom“ sagt schon alles
        self._click.connect("toggled", lambda _b: self._changed(rebuild=False))
        self._time = Gtk.Label(xalign=0, width_chars=9)
        self._time.add_css_class("numeric")
        self._zoom_in = self._button("+", lambda: self._zoom(1 / ZOOM_STEP), "Wellenform vergrößern" + key("zoom_in"))
        self._zoom_out = self._button("−", lambda: self._zoom(ZOOM_STEP), "Mehr Zeit zeigen" + key("zoom_out"))
        self.append(self._row(self._listen, self._click, self._time, Gtk.Box(hexpand=True),
                              self._zoom_out, self._zoom_in))

        self._shift_label = Gtk.Label(xalign=0, width_chars=9)
        self._shift_label.add_css_class("numeric")
        self._shift_buttons = [self._button(label, lambda dt=dt: self._shift(self._offset + dt)) for label, dt in
                               (("−10 ms", -0.010), ("−1 ms", -0.001), ("+1 ms", 0.001), ("+10 ms", 0.010))]
        self._reset = self._button("Zurücksetzen", self._on_reset, "Alle Änderungen in diesem Reiter verwerfen: Raster, "
                                   "Analyse, Verschiebung, Cues und Loops wie zuletzt gesichert")
        self.append(Gtk.Label(xalign=0, label="Raster, Cues und Loops gemeinsam verschieben"))
        self.append(self._row(*self._shift_buttons, self._shift_label, Gtk.Box(hexpand=True), self._reset))

        self._analyze = self._button("Neu analysieren", self._on_analyze, "Tempo und Raster aus der Datei neu "
                                     "bestimmen; Cues und Loops bleiben, wo sie sind")
        self._bar = self._button("Takt 1 hier", self._bar_here, "Taktanfang an Abspielposition: das Raster wird so "
                                 "verschoben, dass genau an der Linie in der Mitte der erste Schlag eines Takts liegt; Cues und Loops bleiben, wo sie sind"
                                 + key("downbeat"))
        self._open = self._button("Sichern und im Deck öffnen", on_open, "Für die Feinarbeit an Raster, Cues und Loops")
        self._status = Gtk.Label(xalign=0, wrap=True, hexpand=True)
        self._status.add_css_class("dim-label")
        self._tempo = Gtk.Label(use_markup=True)
        self._tempo.add_css_class("numeric")
        self.append(self._row(self._tempo, self._analyze, self._bar, Gtk.Box(hexpand=True), self._open))
        self.append(self._status)
        self._status.set_visible(False)                  # nur mit Text
        self._status.connect("notify::label", lambda label, _p: label.set_visible(bool(label.get_text())))

        self._kind = Gtk.DropDown.new_from_strings(["Cue"] + [f"Loop, {size_label(s)} Beat{'s' if s > 1 else ''}"
                                                               for s in LOOP_SIZES])
        self._kind.set_tooltip_text("Was die Knöpfe daneben an die Linie in der Mitte setzen")
        self._memory = self._button("Memory", self._on_memory, "Memory-Cue oder Memory-Loop an die Linie "
                                    "setzen; löschen, wenn die Linie darauf steht" + key("memory_add"))
        self._pads = []
        pads = Gtk.Box()
        pads.add_css_class("linked")
        for slot in range(HOT_CUE_COUNT):
            pad = self._button("", lambda slot=slot: self._on_pad(slot))
            pad.set_child(Gtk.Label(use_markup=True))
            pads.append(pad)
            self._pads.append(pad)
        self._snap = Gtk.CheckButton(label="Auf Beat", active=snap, tooltip_text="Neue Cues und Loops rasten auf den "
                                     "nächsten Beat ein" + key("snap"))
        self.append(Gtk.Label(xalign=0, label="Cues und Loops setzen"))
        self.append(self._row(self._kind, self._memory, pads, self._snap))

        self._loop_hint = Gtk.Label(xalign=0, wrap=True, label="Loops laufen beim Vorhören nur einmal durch, sie "
                                    "werden nicht wiederholt.")
        self._loop_hint.add_css_class("dim-label")
        self.append(self._loop_hint)
        self._cue_list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.append(self._cue_list)
        self._cue_rows = []                              # (_Item, Zeitanzeige, Knöpfe), nach Zeit

        self.connect("map", lambda _w: self._start_ticks())
        self.connect("unmap", lambda _w: self._stop())
        self._build_cues()
        self.set_path(self._saved_path)

    @staticmethod
    def _row(*widgets):
        row = Gtk.Box(spacing=8)
        for widget in widgets:
            row.append(widget)
        return row

    @staticmethod
    def _button(label, callback, tip=None):
        button = Gtk.Button(label=label, tooltip_text=tip, valign=Gtk.Align.CENTER)
        button.connect("clicked", lambda _b: callback())
        return button

    # ---------- Ergebnis ----------
    @property
    def grid(self):
        moved = self._offset - self._base_offset
        if not self._base_grid or not moved:
            return self._base_grid
        return beatgrid.normalize(beatgrid.shifted(self._base_grid, moved))

    @property
    def cues(self):
        return [item.at(self._offset) for item in self._items]

    @property
    def checked(self):
        """Hat der Nutzer Raster und Cues für die gezeigte Datei geprüft (oder angepasst)?"""
        return self._checked.get_active() or self._touched and bool(self.changes())

    def changes(self):
        """Geändertes für Track.apply_changes."""
        out = {}
        if self.analyzed or self._bar_set or self._offset and self._base_grid:
            out["grid"] = copy.deepcopy(self.grid)
        if self.cues != self._track.cues:
            out["cues"] = self.cues
        return out

    # ---------- Datei ----------
    def set_path(self, path):
        """Audiodatei, die im Editor eingetragen ist (auch eine noch nicht gesicherte)."""
        if path == self._path:
            return
        self._path = path
        self._stop()
        self._result = self._excerpt = self._cue_point = self._cue_held = None
        self._checked.set_active(False)
        self._touched = False
        marks = bool(self._track.grid or self._track.cues)
        self._notice.set_visible(marks and (self._needs_check or path != self._saved_path))
        self._status.set_text("")
        for view in (self._overview, self._detail):
            view.set_data(None, 0.0)
            view.message = "Wellenform erscheint gleich …"
        self._detail.position = 0.0
        self._refresh()
        if not path or not os.path.isfile(path):
            for view in (self._overview, self._detail):
                view.message = "Audiodatei nicht gefunden" if path else "Keine Audiodatei"
            self._sensitive()
            return
        cached = analysis.load_cached_waveform(path)
        if cached is not None:
            self._show_waveform(*cached)
        elif self.get_mapped():
            self._decode()
        self._sensitive()

    def _show_waveform(self, data, duration):
        for view in (self._overview, self._detail):
            view.set_data(data, duration)
        first = min((c.start for c in self.cues), default=None)
        if first is None:
            first = beatgrid.nearest_beat(self.grid, 0.0)[0] if self.grid else 0.0
        self._go_cue(max(0.0, first))
        self._sensitive()

    def _decode(self, then=None):
        """Datei im Hintergrund auswerten (Wellenform, Tempo, Raster); danach then()."""
        if self._busy:
            return
        self._busy, path = True, self._path
        self._status.set_text("Die Datei wird ausgewertet …")
        self._sensitive()

        def work():
            analysis.background_priority()
            try:
                result, error = analysis.analyze_samples(analysis.decode_mono(path)), None
                analysis.save_cached_waveform(path, result["waveform"], result["duration"])
            except Exception as err:                     # an der Thread-Grenze: jeden Fehler melden
                result, error = None, str(err)
            GLib.idle_add(done, result, error, priority=GLib.PRIORITY_DEFAULT)

        def done(result, error):
            self._busy = False
            if self._closed:
                return GLib.SOURCE_REMOVE
            if path != self._path:                       # inzwischen eine andere Datei
                self._sensitive()
                if self._overview.waveform is None and os.path.isfile(self._path):
                    self._decode()
                return GLib.SOURCE_REMOVE
            self._status.set_text("")
            if error is not None:
                self._status.set_text(f"Die Datei ließ sich nicht auswerten: {error}")
                for view in (self._overview, self._detail):
                    view.message = "Wellenform nicht verfügbar"
                    view.queue_draw()
            else:
                self._result = result
                if self._overview.waveform is None:
                    self._show_waveform(result["waveform"], result["duration"])
                if then is not None:
                    then()
            self._sensitive()
            return GLib.SOURCE_REMOVE

        threading.Thread(target=work, daemon=True).start()

    # ---------- Verschieben, Analyse ----------
    def _shift(self, offset):
        if self._cue_point is not None:
            self._cue_point = max(0.0, self._cue_point + offset - self._offset)
        self._offset = round(offset, 4)
        self._changed()

    def _bpm(self):
        """Tempo für ein neues Raster: das des Tracks, sonst das der Analyse; None, wenn keines bekannt ist."""
        return self._track.bpm or (self._result or {}).get("bpm")

    def _bar_here(self):
        """Wie „Takt 1 hier“ im Deck."""
        grid, now = self.grid, self.time()
        self._base_grid = beatgrid.with_downbeat_exactly(grid, now) if grid else beatgrid.make_constant(self._bpm(), now)
        self._base_offset, self._bar_set = self._offset, True
        self._changed()

    def _on_reset(self):
        self._base_grid, self._base_offset = copy.deepcopy(self._track.grid), 0.0
        self.analyzed, self._bar_set, self._offset = False, False, 0.0
        self._items = [_Item(cue) for cue in self._track.cues]
        self._build_cues()
        self._status.set_text("")
        self._changed()

    def _on_analyze(self):
        if self._result is None:
            self._decode(then=self._apply_analysis)
        else:
            self._apply_analysis()

    def _apply_analysis(self):
        result, before = self._result, self.grid
        if before and beatgrid.is_dynamic(before):
            beats = analysis.extend_beats(analysis.dynamic_beats(result["beat_env"], result["bpm"]), result["duration"])
            grid = beatgrid.make_dynamic(beats)
        else:
            grid = beatgrid.make_constant(result["bpm"], result["offset"])
        if before:                                       # Taktanfang wie bisher
            bar = next((t for t, i in beatgrid.beats_in_range(before, self.time(), self.time() + 60.0)
                        if beatgrid.bar_position(before, i) == 0), None)
            if bar is not None:
                grid = beatgrid.with_downbeat_at(grid, bar)
        self._base_grid, self._base_offset, self.analyzed = grid, self._offset, True
        self._status.set_text(f"Analyse: {_bpm_text(result)}. Bitte vorhören; Tempo und Takt lassen sich im Deck "
                              "unter „Details“ ändern.")
        self._changed()

    def _changed(self, rebuild=True):
        """Raster oder Cues haben sich geändert: neu zeigen; läuft das Vorhören, geht es damit weiter."""
        if rebuild:
            self._touched = True
            self._refresh()
        if self._player.mode == "playing" or self._wanted_at is not None:
            if self._restart_id:
                GLib.source_remove(self._restart_id)
            self._restart_id = GLib.timeout_add(RESTART_MS, self._restart)

    def _restart(self):
        self._restart_id = 0
        if self._player.mode == "playing":
            self._play(self.time())
        return GLib.SOURCE_REMOVE

    # ---------- Stelle und Vorhören ----------
    def time(self):
        if self._player.mode == "playing":
            return self._playing_from + self._player.position()
        return self._detail.position

    def _go(self, seconds):
        seconds = max(0.0, min(seconds, self._detail.duration or seconds))
        if self._player.mode == "playing" or self._wanted_at is not None:
            self._play(seconds)
        self._place(seconds)

    def _go_cue(self, seconds):
        """Zu einem Cue; die Cue-Taste führt danach hierher zurück."""
        self._cue_point = seconds
        self._go(seconds)

    def _place(self, seconds):
        self._detail.set_position(seconds)
        self._overview.move(seconds, (seconds - self._detail.window / 2, seconds + self._detail.window / 2))
        self._time.set_text(fmt_time(seconds))

    def _on_step(self, _view, direction, bar):
        grid, now = self.grid, self.time()
        if not grid:
            self._go(now + direction)
            return
        near = beatgrid.nearest_beat(grid, now)[0]
        self._go(beatgrid.time_after_beats(grid, near, direction * (4 if bar else 1)))

    def _on_scrub(self, _view, active):
        if active:
            self._scrubbed = self._player.mode == "playing"
            self._stop()
        elif self._scrubbed:
            self._play(self._detail.position)

    def _zoom(self, factor):
        """factor > 1: mehr Zeit sehen, < 1: vergrößern."""
        low, high = WINDOW_RANGE
        self._detail.set_window(max(low, min(high, self._detail.window * factor)))
        self._place(self.time())
        self._sensitive()

    def _on_listen(self):
        if self._player.mode == "playing" or self._wanted_at is not None:
            self._stop()
        else:
            self._pause_decks()
            self._play(self._detail.position)

    # ---------- Tasten ----------
    def press(self, name, key):
        """Kürzel des Decks, soweit sie hier dasselbe tun; name: Aktion aus shortcuts.SHORTCUTS."""
        if self._overview.waveform is None:
            return
        if name == "play_pause" and self._cue_held is not None:
            self._cue_held = None                        # zur Cue-Taste gedrückt: es läuft nach dem Loslassen weiter
        elif name == "play_pause":
            # Lief ein Deck, hält die Taste nur das an: Vielleicht war es gemeint
            if self._pause_decks():
                self._status.set_text("Deck angehalten. Noch einmal: vorhören.")
            else:
                self._on_listen()
        elif name in ("beat_back", "beat_forward", "bar_back", "bar_forward"):
            self._on_step(None, 1 if name.endswith("forward") else -1, name.startswith("bar"))
        elif name in ("zoom_in", "zoom_out"):
            self._zoom(ZOOM_STEP if name == "zoom_out" else 1 / ZOOM_STEP)
        elif name == "downbeat" and self._bar.get_sensitive():
            self._bar_here()
        elif name == "snap" and self._snap.get_sensitive():
            self._snap.set_active(not self._snap.get_active())
        elif name == "memory_add":
            self._on_memory()
        elif name in ("memory_prev", "memory_next"):
            now, starts = self.time(), sorted(cue.start for cue in self.cues if cue.slot < 0)
            if name == "memory_next":
                target = next((t for t in starts if t > now + JUMP_EPSILON), None)
            else:
                target = next((t for t in reversed(starts) if t < now - JUMP_EPSILON), None)
            if target is not None:
                self._go_cue(target)
        elif name == "hot_cue":
            self._on_pad(int(key) - 1)
        elif name == "hot_cue_delete":
            item = next((i for i in self._items if i.cue.slot == int(key[-1]) - 1), None)
            if item is not None:
                self._delete(item)

    def cue_press(self):
        """Cue-Taste wie im Deck. Beim Vorhören: anhalten und zurück zum Cue. Auf einem Cue: vorhören, solange sie
        gehalten wird. Sonst wird die Linie zum Cue-Punkt (nur gemerkt; einen Memory-Cue setzt M)."""
        if self._overview.waveform is None:
            return
        if self._player.mode == "playing" or self._wanted_at is not None:
            self._stop()
            self._go_cue(self._cue_point or 0.0)
            return
        now, points = self.time(), [cue.start for cue in self.cues]
        if self._cue_point is not None:
            points.insert(0, self._cue_point)
        start = next((t for t in points if abs(t - now) < CUE_BUTTON_TOLERANCE), None)
        if start is None:
            self._go_cue(self._here())
        elif self._pause_decks():
            self._status.set_text("Deck angehalten. Noch einmal: vorhören.")
        else:
            self._cue_point = self._cue_held = start
            self._play(start)

    def cue_release(self):
        start, self._cue_held = self._cue_held, None
        if start is not None:
            self._stop()
            self._go(start)

    def _play(self, seconds):
        """Ab dieser Stelle vorhören; fehlt der Ausschnitt noch, wird er erst dekodiert."""
        end = self._detail.duration
        if end and seconds >= end - 0.05:
            seconds = 0.0
        self._wanted_at = seconds
        have = self._excerpt
        if have is not None:
            until = have[0] + len(have[1]) / RATE
            if have[0] <= seconds and (seconds + 10.0 <= until or seconds < until - 0.05 and until >= end - 0.5):
                self._start(seconds)
                return
        self._sensitive()
        if self._decoding:
            return
        self._decoding, path = True, self._path

        def work():
            try:
                samples, error = analysis.decode_mono(path, RATE, start=seconds, length=EXCERPT), None
            except Exception as err:                     # an der Thread-Grenze: jeden Fehler melden
                samples, error = None, str(err)
            GLib.idle_add(done, samples, error, priority=GLib.PRIORITY_DEFAULT)

        def done(samples, error):
            self._decoding = False
            wanted = self._wanted_at
            if self._closed or wanted is None:
                return GLib.SOURCE_REMOVE
            if path != self._path:
                self._stop()
            elif error is not None:
                self._stop()
                self._status.set_text(f"Vorhören nicht möglich: {error}")
            else:
                self._excerpt = (seconds, samples)
                if wanted == seconds:                    # auch wenn die Datei kurz danach endet
                    self._start(seconds)
                else:
                    self._play(wanted)
            return GLib.SOURCE_REMOVE

        threading.Thread(target=work, daemon=True).start()

    def _start(self, seconds):
        self._wanted_at = None
        start, samples = self._excerpt
        first = int(round((seconds - start) * RATE))
        samples = samples[first:]
        grid = self.grid
        if self._click.get_active() and grid:
            samples = with_clicks(samples, start + first / RATE, grid)
        if self._folder is None:
            self._folder = tempfile.mkdtemp(prefix="back2back-")
        self._files += 1
        path = os.path.join(self._folder, f"{self._files}.wav")
        with wave.open(path, "wb") as file:
            file.setnchannels(1)
            file.setsampwidth(2)
            file.setframerate(RATE)
            file.writeframes((np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes())
        volume, muted = self._sound()
        self._player.set_volume(volume)
        self._player.set_muted(muted)
        self._playing_from = start + first / RATE
        self._player.play_track(SimpleNamespace(path=path, artist="", title="Vorhören", duration=len(samples) / RATE,
                                                cover_path=lambda: None))
        self._remove_file(self._files - 1)
        self._sensitive()
        self._start_ticks()

    def _remove_file(self, number):
        try:
            os.remove(os.path.join(self._folder, f"{number}.wav"))
        except OSError:                                  # gab es nicht, oder (Windows) noch offen
            pass

    def _stop(self):
        """Vorhören beenden; die Linie bleibt, wo sie gerade ist."""
        self._wanted_at = None
        if self._restart_id:
            GLib.source_remove(self._restart_id)
            self._restart_id = 0
        if self._player.mode == "playing":
            now = self.time()
            self._player.stop()
            self._place(now)
        self._sensitive()

    def _start_ticks(self):
        if self._overview.waveform is None and not self._busy and self._path and os.path.isfile(self._path):
            self._decode()                               # erst, wenn der Reiter zu sehen ist
        if not self._tick_id:
            self._tick_id = self.add_tick_callback(self._tick)

    def _tick(self, _widget, _clock):
        if self._player.mode != "playing":
            self._tick_id = 0
            self._sensitive()                            # am Ende des Ausschnitts
            return GLib.SOURCE_REMOVE
        self._place(self._playing_from + self._player.display_position())
        return GLib.SOURCE_CONTINUE

    def close(self):
        """Beim Schließen des Editors."""
        self._stop()
        self._closed = True
        self._player.release()
        if self._folder is not None:
            shutil.rmtree(self._folder, ignore_errors=True)

    # ---------- Anzeige ----------
    def _sensitive(self):
        ready = self._overview.waveform is not None
        self._listen.set_label("Anhalten" if self._player.mode == "playing" or self._wanted_at is not None else "Vorhören")
        self._listen.set_sensitive(ready)
        self._click.set_sensitive(bool(self._base_grid))
        for button in self._shift_buttons:
            button.set_sensitive(bool(self._base_grid or self._items))
        self._bar.set_sensitive(ready and bool(self._base_grid or self._bpm()))
        for _item, _label, buttons in self._cue_rows:
            for button in buttons:
                button.set_sensitive(ready)
        self._memory.set_sensitive(ready)
        for pad in self._pads:
            pad.set_sensitive(ready)
        self._snap.set_sensitive(bool(self._base_grid))
        self._reset.set_sensitive(bool(self._offset) or self.analyzed or self._bar_set or self.cues != self._track.cues)
        self._analyze.set_sensitive(ready and not self._busy)
        self._open.set_sensitive(bool(self._path) and os.path.isfile(self._path))
        self._zoom_in.set_sensitive(self._detail.window > WINDOW_RANGE[0])
        self._zoom_out.set_sensitive(self._detail.window < WINDOW_RANGE[1])

    def _refresh(self):
        grid, cues, track = self.grid, self.cues, self._track
        for view in (self._overview, self._detail):
            view.set_grid(grid)
            view.set_cues(cues)
        tempo = "Kein Raster" if not grid else (_bpm_text(grid)
                                               + (" (dynamisches Raster)" if beatgrid.is_dynamic(grid) else ""))
        key = keys.convert(track.musical_key) if track.musical_key else ""
        self._info.set_text(" · ".join(x for x in (tempo, f"Tonart {key}" if key else "",
                                                   f"{len(cues)} Cues und Loops" if len(cues) != 1 else "1 Cue") if x))
        old = _bpm_text(self._track.grid)
        self._tempo.set_markup(f"<b>{_bpm_text(grid) or 'Kein Raster'}</b>"
                               + (f"  vorher {old}" if old and old != _bpm_text(grid) else ""))
        self._loop_hint.set_visible(any(cue.kind == "loop" for cue in cues))
        ms = self._offset * 1000
        self._shift_label.set_text(f"{ms:+.0f} ms".replace("-", "−") if self._offset else "0 ms")
        for item, label, _buttons in self._cue_rows:
            label.set_text(self._cue_text(item.at(self._offset)))
        taken = {cue.slot: cue for cue in cues}
        for slot, pad in enumerate(self._pads):
            cue, letter = taken.get(slot), "ABCDEFGH"[slot]
            pad.get_child().set_markup(letter if cue is None else f'<span foreground="{_hex(cue_color(cue))}" '
                                       f'weight="bold">{letter}{"⟲" if cue.kind == "loop" else ""}</span>')
            pad.set_tooltip_text(f"Hot Cue {letter} an die Linie setzen" if cue is None else f"Zu Hot Cue {letter}")
        self._sensitive()

    def _cue_text(self, cue):
        if cue.kind != "loop" or cue.end is None:
            return fmt_time(cue.start)
        text = f"{fmt_time(cue.start)} – {fmt_time(cue.end)}"
        if self.grid:
            beats = (cue.end - cue.start) / beatgrid.period_at(self.grid, cue.start)
            text += f" · {beats:.3g} Beats".replace(".", ",")
        return text

    def _build_cues(self):
        """Eine Zeile je Cue; die Reihenfolge bleibt beim Verschieben gleich."""
        while (row := self._cue_list.get_first_child()) is not None:
            self._cue_list.remove(row)
        self._cue_rows = []
        for item in sorted(self._items, key=lambda i: i.at(self._offset).start):
            cue = item.cue
            letter = Gtk.Label(use_markup=True, width_chars=2,
                               label=f'<span foreground="{_hex(cue_color(cue))}" weight="bold">{cue_letter(cue)}</span>')
            label = Gtk.Label(xalign=0, width_chars=27)
            label.add_css_class("numeric")
            name = Gtk.Entry(text=cue.name, hexpand=True, width_chars=6,
                             placeholder_text="Loop" if cue.kind == "loop" else "Cue")
            name.connect("changed", lambda entry, i=item: self._rename(i, entry.get_text()))
            buttons = [self._icon("go-jump-symbolic", "Hinspringen", lambda i=item: self._go_cue(i.at(self._offset).start)),
                       self._icon("mark-location-symbolic", "Nur diesen an die Linie setzen",
                                  lambda i=item: self._move(i)),
                       self._button("Alles hierher", lambda i=item: self._cue_here(i), "Raster, Cues und Loops so "
                                    "verschieben, dass dieser an der Linie in der Mitte liegt")]
            delete = self._icon("edit-delete-symbolic", "Löschen", lambda i=item: self._delete(i))
            self._cue_list.append(self._row(letter, label, name, *buttons, delete))
            self._cue_rows.append((item, label, buttons))

    def _icon(self, icon, tip, callback):
        button = self._button("", callback, tip)
        button.set_icon_name(icon)
        return button

    def _cue_here(self, item):
        self._shift(self.time() - item.cue.start + item.offset)

    # ---------- Cues setzen und löschen ----------
    def _cues_changed(self):
        self._build_cues()
        self._refresh()

    def _here(self):
        """Stelle der Linie, eingerastet wie im Deck."""
        now = self.time()
        if self._snap.get_active() and self.grid:
            now = max(0.0, beatgrid.nearest_beat(self.grid, now)[0])
        return round(now, 3)

    def _loop_end(self, start):
        """Ende des links gewählten Loops ab start; None, wenn dort „Cue“ steht."""
        choice, grid = self._kind.get_selected(), self.grid
        if not choice:
            return None
        beats = LOOP_SIZES[choice - 1]
        if grid and beats >= 1:
            return round(beatgrid.time_after_beats(grid, start, beats), 3)
        return round(start + beats * (beatgrid.period_at(grid, start) if grid else 0.5), 3)      # ohne Raster: 120 BPM

    def _add(self, slot):
        """An der Linie setzen, was links gewählt ist; slot -1 = Memory."""
        start = self._here()
        end = self._loop_end(start)
        if end is not None:
            if self._detail.duration and end > self._detail.duration:
                self._status.set_text("Der Loop reicht über das Ende des Tracks hinaus.")
                return
        kind = "cue" if end is None else "loop"
        if slot < 0 and any(c.slot < 0 and c.kind == kind and abs(c.start - start) < MIN_LOOP_SECONDS
                            and (end is None or abs(c.end - end) < MIN_LOOP_SECONDS) for c in self.cues):
            self._status.set_text("Hier liegt schon ein Memory-Cue.")
            return
        self._status.set_text("")
        color = HOT_CUE_COLORS[slot] if slot >= 0 else MEMORY_CUE_COLOR
        self._items.append(_Item(Cue(kind=kind, slot=slot, start=start, end=end, color=color), self._offset))
        self._cues_changed()

    def _on_memory(self):
        """Wie im Deck: Steht die Linie auf einem Memory-Cue, wird er gelöscht, sonst einer gesetzt. Ist links ein Loop
        gewählt, zählt nur ein gleich langer."""
        if self._player.mode != "playing" and self._wanted_at is None:
            now, end = self.time(), self._loop_end(self._here())
            there = [i for i in self._items if i.cue.slot < 0
                     and abs(i.at(self._offset).start - now) < CUE_AT_TOLERANCE]
            if end is not None:
                there = [i for i in there if i.cue.end is not None
                         and abs(i.at(self._offset).end - end) < CUE_AT_TOLERANCE]
            if there:
                self._status.set_text("")
                self._delete(min(there, key=lambda i: i.cue.kind == "loop"))       # zuerst der Cue, dann ein Loop
                return
        if sum(i.cue.slot < 0 for i in self._items) >= MEMORY_CUE_COUNT:
            self._status.set_text(f"Mehr als {MEMORY_CUE_COUNT} Memory-Cues gehen nicht.")
            return
        self._add(-1)

    def _on_pad(self, slot):
        item = next((i for i in self._items if i.cue.slot == slot), None)
        if item is None:
            self._add(slot)
        else:
            self._go_cue(item.at(self._offset).start)

    def _delete(self, item):
        self._items.remove(item)
        self._cues_changed()

    def _move(self, item):
        cue, start = item.at(self._offset), self._here()
        item.cue = dataclasses.replace(cue, start=start,
                                       end=None if cue.end is None else round(cue.end - cue.start + start, 3))
        item.offset = self._offset
        self._cues_changed()

    def _rename(self, item, name):
        item.cue.name = name
        self._sensitive()
