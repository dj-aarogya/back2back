"""Deck: Bedienlogik für den im Player geladenen Track – Cues, Loops und Beatgrid.

Das Deck kennt keine Oberfläche. Tastenkürzel, Player-Leiste und Detail-Panel rufen seine Methoden
auf. Änderungen an Raster und Cues gelten sofort (und lassen sich mit undo() zurücknehmen); wer
mitlesen oder speichern will, meldet sich mit connect() an.
"""
import copy
import dataclasses
import math
import time

import analysisundo
import beatgrid
import beatsync
from models import Cue, HOT_CUE_COLORS, HOT_CUE_COUNT, MEMORY_CUE_COLOR, MEMORY_CUE_COUNT

LOOP_SIZES = (0.125, 0.25, 0.5, 1, 2, 4, 8, 16, 32)     # Länge einer Loop in Beats: 1/8 bis 32
MIN_LOOP_BEATS = LOOP_SIZES[0]
MAX_LOOP_BEATS = LOOP_SIZES[-1]
MIN_LOOP_SECONDS = 0.02
UNDO_LIMIT = 60
AUTO_LOOP_MAX_LATE = 0.15                    # später als das nach dem Anfang startet keine Auto-Loop mehr
AUTO_LOOP_MAX_STEP = 0.25                    # größere Positionssprünge zwischen zwei Abfragen sind Seeks
CUE_AT_TOLERANCE = 0.01                      # so nah (10 ms) an einem Cue gilt die Position als "auf dem Cue" (Löschen)
CUE_BUTTON_TOLERANCE = 0.03                  # so nah (30 ms) an einem Cue gilt die Position für die Cue-Taste als "dort"
JUMP_EPSILON = 0.05                          # so nah an einem Ziel gilt man als "schon dort"


class Deck:
    def __init__(self, player):
        """`player` braucht: track, position(), seek(s), loop, set_loop(start, end, from_position)
        und clear_loop()."""
        self.player = player
        self.snap = True                     # Cues und Loops auf den Beat einrasten
        self.analyze_key = True              # „Analysieren“ bestimmt auch die Tonart (wenn leer)
        self.loop_beats = 4                  # Länge der nächsten Auto-Loop
        self._structure_listeners = []       # Oberfläche muss neu aufgebaut werden
        self._data_listeners = []            # Daten haben sich geändert (speichern)
        self._undo = []
        self._redo = []
        self._taps = []
        self._loop_in = None                 # gesetzter Loop-Anfang, solange das Ende fehlt
        self._last_loop = None               # für "Reloop"
        self._poll_last = None               # Position bei der letzten Abfrage (Auto-Loops)
        self._auto_block_until = 0.0         # bis dahin startet keine weitere Auto-Loop
        self._cue_point = None               # zuletzt aktiver Cue (Ziel der Cue-Taste), Sekunden
        self._preview = None                 # Cue-Zeit beim Vorhören (Cue-Taste gehalten)
        self._preview_commit = False         # Play wurde beim Vorhören gedrückt: Wiedergabe bleibt

    # ---------- Anmeldung ----------
    def connect(self, on_change=None, on_dirty=None):
        """on_change(): Zustand hat sich geändert (Oberfläche auffrischen, auch bei Loops).
        on_dirty(): Daten von Track wurden verändert (z. B. speichern)."""
        if on_change:
            self._structure_listeners.append(on_change)
        if on_dirty:
            self._data_listeners.append(on_dirty)

    def _fire(self, listeners):
        for callback in listeners:
            callback()

    def notify(self):
        """Nur die Oberfläche auffrischen (Loop-Zustand o. Ä. hat sich geändert)."""
        self._fire(self._structure_listeners)

    def refresh(self):
        """Der geladene Track wurde von außen geändert (z. B. Raster aus der Sammel-Analyse):
        Anzeige neu aufbauen und speichern."""
        if self.track:
            self._fire(self._structure_listeners)
            self._fire(self._data_listeners)

    def touch(self):
        """Daten ohne Strukturänderung verändert (z. B. ein Cue-Name): nur speichern."""
        self._fire(self._data_listeners)

    # ---------- Zugriff ----------
    @property
    def track(self):
        return self.player.track

    @property
    def grid(self):
        track = self.track
        return track.grid if track else None

    @property
    def loop(self):
        return self.player.loop

    @property
    def previewing(self):
        """Wird gerade mit gehaltener Cue-Taste vorgehört?"""
        return self._preview is not None

    @property
    def loop_in(self):
        return self._loop_in

    def time(self):
        return self.player.position()

    def reset(self):
        """Beim Wechsel des Tracks aufrufen."""
        self._undo.clear()
        self._redo.clear()
        self._taps = []
        self._loop_in = None
        self._last_loop = None
        self._poll_last = None
        self._cue_point = None
        self._preview, self._preview_commit = None, False
        if self.snap:                                   # mit Einrasten: Cue-Taste zielt auf den ersten Cue
            self._cue_point = self.first_cue_time()
        self.notify()

    def first_cue_time(self, track=None):
        """Zeit des frühesten Cues (Memory, Hot Cue oder Loop) oder None."""
        track = track or self.track
        cues = track.cues if track else []
        return min((c.start for c in cues), default=None)

    def load_start(self, track):
        """Startposition beim Laden: mit Einrasten der erste Cue, sonst der Anfang."""
        first = self.first_cue_time(track) if self.snap else None
        return first if first is not None else 0.0

    def snap_time(self, t):
        """Auf den nächsten Beat einrasten (falls eingeschaltet und ein Raster vorhanden ist)."""
        grid = self.grid
        if self.snap and grid:
            return round(beatgrid.nearest_beat(grid, t)[0], 3)
        return round(t, 3)

    # ---------- Rückgängig ----------
    def _snapshot(self, with_key=False):
        """Stand zum Wiederherstellen; die Tonart nur, wenn der Schritt sie betrifft (sonst None)."""
        track = self.track
        return (copy.deepcopy(track.grid), [dataclasses.replace(c) for c in track.cues], track.bpm,
                (track.musical_key or "") if with_key else None)

    def _restore(self, snapshot):
        track = self.track
        grid, cues, bpm, key = snapshot
        if grid is None and track.grid is not None:     # ohne Raster gilt wieder das Tempo von vorher
            track.bpm = bpm
        track.grid, track.cues = grid, cues
        if key is not None:
            track.musical_key = key
        self._done()

    def _begin(self, with_key=False):
        """Vor jeder Änderung aufrufen."""
        self._undo.append(self._snapshot(with_key))
        del self._undo[:-UNDO_LIMIT]
        self._redo.clear()

    def _done(self):
        track = self.track
        if track.grid:
            track.bpm = round(track.grid["bpm"], 2)
        track.show_prepared()
        self._fire(self._structure_listeners)
        self._fire(self._data_listeners)

    @property
    def can_undo(self):
        return bool(self._undo)

    @property
    def can_redo(self):
        return bool(self._redo)

    def undo(self):
        if not self._undo or not self.track:
            return False
        state = self._undo.pop()
        self._redo.append(self._snapshot(state[3] is not None))
        self._restore(state)
        return True

    def redo(self):
        if not self._redo or not self.track:
            return False
        state = self._redo.pop()
        self._undo.append(self._snapshot(state[3] is not None))
        self._restore(state)
        return True

    # ---------- Beatgrid ----------
    def set_analysis(self, grid=None, key=None):
        """Ergebnis einer Analyse übernehmen: Raster und/oder Tonart, ein Schritt für Rückgängig."""
        if self.track and (grid is not None or key is not None):
            before = analysisundo.state(self.track)
            self._begin(with_key=key is not None)
            if grid is not None:
                self.track.grid = grid
            if key is not None:
                self.track.musical_key = key
            self._done()
            analysisundo.remember(self.track, before)

    def set_bpm(self, bpm):
        """Neues Tempo; der Beat an der Abspielposition bleibt, wo er ist."""
        track = self.track
        if not track or not 20.0 <= bpm <= 400.0:
            return
        t = self.time()
        self._begin()
        if track.grid:
            track.grid = beatgrid.with_bpm(track.grid, bpm, t)
        else:
            track.grid = beatgrid.make_constant(bpm, t % (60.0 / bpm))
        self._done()

    def scale_bpm(self, factor, default_bpm=120.0):
        grid = self.grid
        self.set_bpm((grid["bpm"] if grid else default_bpm) * factor)

    def tap(self):
        """Tempo aus dem Takt von Tastendrücken bestimmen (Tap-Tempo)."""
        now = time.monotonic()
        if self._taps and now - self._taps[-1] > 2.5:
            self._taps = []
        self._taps = (self._taps + [now])[-8:]
        bpm = beatgrid.bpm_from_taps(self._taps)
        if bpm:
            bpm /= getattr(self.player, "rate", 1.0)            # getappt wird im gespielten Tempo
        if bpm and 40.0 <= bpm <= 300.0:
            self.set_bpm(bpm)

    def nudge(self, seconds):
        """Das ganze Raster verschieben."""
        if self.grid:
            self._begin()
            self.track.grid = beatgrid.normalize(beatgrid.shifted(self.grid, seconds))
            self._done()

    def beat_here(self, default_bpm=120.0):
        """Raster so legen, dass an der Abspielposition ein Beat liegt."""
        if not self.track:
            return
        base = self.grid or {"bpm": default_bpm, "offset": 0.0, "downbeat": 0}
        self._begin()
        self.track.grid = beatgrid.with_beat_at(base, self.time())
        self._done()

    def downbeat_here(self):
        """Taktanfang an der Abspielposition. Mit Einrasten wird der nächste Beat zum Taktanfang;
        ohne Einrasten wird das Raster so verschoben, dass genau hier der erste Beat liegt."""
        if self.grid:
            self._begin()
            if self.snap:
                self.track.grid = beatgrid.with_downbeat_at(self.grid, self.time())
            else:
                self.track.grid = beatgrid.with_downbeat_exactly(self.grid, self.time())
            self._done()

    def clear_grid(self):
        if self.grid:
            self._begin()
            self.track.grid = None
            self._done()

    def jump_beats(self, count):
        """Angehalten: zum nächsten bzw. vorigen Beat (±1) oder Takt (±4) springen. Beim Abspielen:
        um genau so viele Beats vor oder zurück, ohne aus dem Takt zu kommen (auf den Beat selbst zu
        springen, verschöbe ihn; zurück käme man nie weiter als bis zum gerade gespielten)."""
        grid = self.grid
        if not grid:
            return False
        if self.player.mode == "playing":
            end = self._track_length()

            def move(t):
                target = beatsync.shifted_by_beats(grid, t, count)
                return target if target < end else t            # nicht über das Ende hinaus
            self.player.jump(move)
            return True
        t = self.time()
        step = 1 if count > 0 else -1
        for _ in range(abs(count)):
            span = 2 * beatgrid.period_at(grid, t)
            if step > 0:
                found = beatgrid.beats_in_range(grid, t + JUMP_EPSILON / 10, t + span)
                target = found[0][0] if found else None
            else:
                found = beatgrid.beats_in_range(grid, t - span, t - JUMP_EPSILON / 10)
                target = found[-1][0] if found else None
            if target is None:
                return False
            t = target
        self.player.seek(t)
        return True

    # ---------- Cues ----------
    def _free_slot(self):
        used = {c.slot for c in self.track.cues if c.slot >= 0}
        free = [s for s in range(HOT_CUE_COUNT) if s not in used]
        return free[0] if free else -1

    def _new_cue(self, kind, slot, start, end=None):
        color = HOT_CUE_COLORS[slot] if slot >= 0 else MEMORY_CUE_COLOR
        return Cue(kind=kind, slot=slot, start=start, end=end, color=color)

    def add_cue(self, hot=True, slot=None):
        """Normalen Cue an der Abspielposition setzen. hot=True belegt den nächsten freien Hot Cue
        (oder `slot`), sonst entsteht ein Memory-Cue. Gibt den Cue zurück."""
        if not self.track:
            return None
        if slot is None:
            slot = self._free_slot() if hot else -1
        self._begin()
        cue = self._new_cue("cue", slot, self.snap_time(self.time()))
        self.track.cues.append(cue)
        self._cue_point = cue.start
        self._done()
        return cue

    def _on_position(self, start):
        """Liegt die Abspielposition auf einem Cue, der bei `start` beginnt?"""
        return abs(start - self.time()) < CUE_AT_TOLERANCE

    def memory_count(self):
        return sum(1 for c in self.track.cues if c.slot < 0) if self.track else 0

    def add_memory_cue(self):
        """Memory-Cue an der Abspielposition. Liegt dort schon ein Memory-Cue, wird er gelöscht.
        Läuft ein Loop, wird er als Loop-Memory-Cue gesichert (wie bei Pioneer-Playern); gibt
        es diesen Loop schon als Memory-Cue, wird er gelöscht. Es gibt höchstens
        MEMORY_CUE_COUNT (8) Memory-Cues (Loops zählen mit)."""
        if not self.track:
            return None
        if self.loop:
            start, end = self.loop
            same = next((c for c in self.track.cues
                         if c.slot < 0 and c.kind == "loop" and abs(c.start - start) < MIN_LOOP_SECONDS
                         and c.end is not None and abs(c.end - end) < MIN_LOOP_SECONDS), None)
            if same is not None:
                self.delete_cue(same)
                return None
            return self.add_loop_cue(hot=False)
        here = next((c for c in self.track.cues
                     if c.slot < 0 and c.kind == "cue" and self._on_position(c.start)), None)
        if here is not None:
            self.delete_cue(here)
            return None
        t = self.snap_time(self.time())
        if any(c.slot < 0 and abs(c.start - t) < MIN_LOOP_SECONDS for c in self.track.cues):
            return None                                   # dort liegt schon einer (Position nur nahe dran)
        if self.memory_count() >= MEMORY_CUE_COUNT:
            return None
        return self.add_cue(hot=False)

    def add_loop_cue(self, hot=True, slot=None):
        """Loop-Cue aus der aktiven Schleife (sonst Auto-Loop ab der Abspielposition); hot=True
        belegt `slot` oder den nächsten freien Hot Cue."""
        if not self.track:
            return None
        loop = self.loop or self._last_loop
        if loop:
            start, end = loop
        else:
            start = self.snap_time(self.time())
            end = self._loop_end(start, self.loop_beats)
        if slot is None:
            slot = self._free_slot() if hot else -1
        if (hot and slot < 0) or (not hot and self.memory_count() >= MEMORY_CUE_COUNT):
            return None                                  # alle Hot Cues bzw. Memory-Cues belegt
        self._begin()
        cue = self._new_cue("loop", slot, round(start, 3), round(end, 3))
        self.track.cues.append(cue)
        self._done()
        return cue

    def hot_cue(self, slot):
        """Hot-Cue-Taste: ist der Slot leer, wird dort ein Cue gesetzt (läuft ein Loop, wird er
        gesichert); steht man gerade auf dem Cue des Slots, wird er gelöscht, sonst springt man
        hin (bei einem Loop-Cue beginnt die Schleife)."""
        if not self.track or not 0 <= slot < HOT_CUE_COUNT:
            return
        cue = next((c for c in self.track.cues if c.slot == slot), None)
        if cue is None and self.loop:
            self.add_loop_cue(hot=True, slot=slot)
        elif cue is None:
            self.add_cue(hot=True, slot=slot)
        elif cue.kind == "cue" and self._on_position(cue.start):
            self.delete_cue(cue)
        else:
            self.trigger_cue(cue)

    def delete_hot_cue(self, slot):
        cue = next((c for c in self.track.cues if c.slot == slot), None) if self.track else None
        if cue:
            self.delete_cue(cue)

    def trigger_cue(self, cue, play=False):
        """Zu einem Cue springen; bei Loop-Cues die Schleife starten bzw. (zweiter Druck) beenden.
        play=True: steht die Wiedergabe, beginnt sie am Cue."""
        is_loop = cue.kind == "loop" and cue.end is not None
        if is_loop:
            current = self.loop
            if current and abs(current[0] - cue.start) < 0.005 and abs(current[1] - cue.end) < 0.005:
                self.exit_loop()
                return
        self._cue_point = cue.start
        mode = self.player.mode
        if play and mode == "stopped":
            self.player.play_track(self.track, start=cue.start)
        else:
            self.player.seek(cue.start)
            if play and mode != "playing":
                self.player.toggle()
        if is_loop:
            self._activate_loop(cue.start, cue.end)

    def delete_cue(self, cue):
        if self.track and cue in self.track.cues:
            self._begin()
            self.track.cues.remove(cue)
            self._done()

    def move_cue(self, cue):
        """Cue (bei Loops samt Ende) an die Abspielposition verlegen."""
        if not self.track or cue not in self.track.cues:
            return
        t = self.snap_time(self.time())
        self._begin()
        if cue.end is not None:
            cue.end = round(cue.end - cue.start + t, 3)
        cue.start = t
        self._done()

    def set_cue_auto(self, cue, flag):
        """Auto-Loop ein/aus: die gespeicherte Schleife startet von selbst, sobald die
        Wiedergabe ihren Anfang erreicht."""
        if self.track and cue in self.track.cues and cue.kind == "loop":
            cue.auto = bool(flag)
            self.touch()                                  # nur speichern

    def poll(self):
        """Regelmäßig (alle paar Millisekunden) aufrufen: startet Auto-Loops, wenn die laufende
        Wiedergabe ihren Anfang überschreitet. Sprünge (Seek) lösen nichts aus."""
        last = self._poll_last
        if self.track is None or self.player.mode != "playing":
            self._poll_last = None
            return
        now = self.time()
        self._poll_last = now
        if last is None or self.loop or not 0 <= now - last < AUTO_LOOP_MAX_STEP:
            return
        if time.monotonic() < self._auto_block_until:
            return
        for cue in self.track.cues:
            if (cue.kind == "loop" and cue.auto and cue.end is not None
                    and last < cue.start <= now and now - cue.start < AUTO_LOOP_MAX_LATE):
                self._auto_block_until = time.monotonic() + 1.0     # nie mehrfach hintereinander
                self._activate_loop(cue.start, cue.end, from_position=now)
                return

    def scale_loop_cue(self, cue, factor):
        if self.track and cue.end is not None and cue in self.track.cues:
            end = round(cue.start + (cue.end - cue.start) * factor, 3)
            if end - cue.start < MIN_LOOP_SECONDS or end > self._track_length():
                return                                   # zu kurz oder länger als der Rest des Tracks
            self._begin()
            cue.end = end
            self._done()

    def _track_length(self):
        """Länge des geladenen Tracks in Sekunden; unbekannt (0) bedeutet keine Obergrenze."""
        length = getattr(self.player, "duration", 0) or (self.track.duration if self.track else 0)
        return float(length) if length else float("inf")

    def jump_memory(self, direction):
        """Zum nächsten (+1) bzw. vorigen (-1) Memory-Cue springen."""
        if not self.track:
            return False
        now = self.time()
        starts = sorted(c.start for c in self.track.cues if c.slot < 0)
        if direction > 0:
            later = [s for s in starts if s > now + JUMP_EPSILON]
            target = later[0] if later else None
        else:
            earlier = [s for s in starts if s < now - JUMP_EPSILON]
            target = earlier[-1] if earlier else None
        if target is None:
            return False
        self._cue_point = target
        self.player.seek(target)
        return True

    # ---------- Cue-Taste und Hot-Cue-Tasten (Tastatur) ----------
    def play_pause(self):
        """Abspielen / Pause. Wird die Cue-Taste gerade gehalten (Vorhören), setzt Play die
        Wiedergabe fort, wenn die Cue-Taste losgelassen wird."""
        if self._preview is not None:
            self._preview_commit = True
            return
        self.player.toggle()

    def cue_press(self):
        """Cue-Taste gedrückt (wie am CDJ). Läuft die Wiedergabe: anhalten und zum zuletzt aktiven
        Cue springen (ohne einen: an den Anfang). Steht man pausiert auf einem Cue: ab dort
        abspielen, solange die Taste gehalten wird (cue_release() springt zurück und hält an).
        Steht man pausiert sonst irgendwo: diese Stelle als Cue-Punkt merken (vorübergehend, wird
        nicht gespeichert; einen Memory-Cue setzt M)."""
        if self.track:
            self._press(self._cue_point, fixed=False)

    def hot_press(self, slot):
        """Zahlentaste eines Hot Cues: leerer Slot -> Cue setzen (läuft ein Loop: ihn sichern). Sonst wie die Cue-Taste, aber
        mit festem Bezug zu diesem Hot Cue: läuft die Wiedergabe, springt sie dorthin und läuft
        weiter; pausiert woanders: dorthin springen; pausiert darauf: Vorhören. Loop-Cues
        starten bzw. beenden ihre Schleife. Löschen: delete_hot_cue()."""
        if not self.track or not 0 <= slot < HOT_CUE_COUNT:
            return
        cue = next((c for c in self.track.cues if c.slot == slot), None)
        if cue is None and self.loop:
            self.add_loop_cue(hot=True, slot=slot)
        elif cue is None:
            cue = self.add_cue(hot=True, slot=slot)
            if cue is not None and self.player.mode != "playing":    # laufend: nur setzen, nicht springen
                self.player.seek(cue.start)              # genau auf den (eingerasteten) Cue
        elif cue.kind == "loop" and cue.end is not None:
            self.trigger_cue(cue)
        else:
            self._press(cue.start, fixed=True)

    def cue_release(self):
        """Cue- oder Hot-Cue-Taste losgelassen: beim Vorhören zurück zum Cue und anhalten, es sei
        denn, Play wurde dazu gedrückt."""
        if self._preview is None:
            return
        start, keep = self._preview, self._preview_commit
        self._preview, self._preview_commit = None, False
        if keep:
            return
        if self.player.mode == "playing":
            self.player.toggle()
        self.player.seek(start)

    def _press(self, point, fixed):
        mode = self.player.mode
        if mode == "playing":
            if fixed:                                         # Hot Cue: hinspringen, weiterspielen
                self._cue_point = point
                self.player.seek(point)
                return
            self.player.toggle()                              # Cue-Taste: Pause
            self._cue_point = 0.0 if point is None else point
            self.player.seek(self._cue_point)
            return
        if mode == "stopped":
            start = 0.0 if point is None else point
            self._cue_point = start
            self._preview, self._preview_commit = start, False
            self.player.play_track(self.track, start=start)
            return
        now = self.time()
        if fixed:
            on_cue = abs(point - now) < CUE_BUTTON_TOLERANCE
        else:
            on_cue = (point is not None and abs(point - now) < CUE_BUTTON_TOLERANCE) or any(
                abs(c.start - now) < CUE_BUTTON_TOLERANCE for c in self.track.cues)
        if on_cue:
            start = point if point is not None and abs(point - now) < CUE_BUTTON_TOLERANCE else next(
                c.start for c in self.track.cues if abs(c.start - now) < CUE_BUTTON_TOLERANCE)
            self._cue_point = start
            self._preview, self._preview_commit = start, False
            self.player.seek(start)
            self.player.toggle()                              # ab hier abspielen, solange gehalten
            return
        if fixed:
            self._cue_point = point
            self.player.seek(point)                           # zu diesem Hot Cue springen
            return
        self._cue_point = self.snap_time(now)                 # nur merken, kein Memory-Cue (dafür M)
        self.player.seek(self._cue_point)                     # genau auf den (eingerasteten) Punkt

    # ---------- Loops ----------
    def _loop_end(self, start, beats):
        grid = self.grid
        if grid and beats == int(beats):
            return round(beatgrid.time_after_beats(grid, start, int(beats)), 5)
        period = beatgrid.period_at(grid, start) if grid else 0.5
        return round(start + beats * period, 5)

    def _activate_loop(self, start, end, from_position=None):
        self.player.set_loop(start, end, from_position)
        self._last_loop = (start, end)
        self.notify()

    def toggle_loop(self):
        """Loop-Taste: eine laufende Schleife beenden, sonst eine Auto-Loop (loop_beats Beats)
        ab der Abspielposition starten."""
        if not self.track:
            return
        if self.loop:
            self.exit_loop()
            return
        start = self.snap_time(self.time())
        self._activate_loop(start, self._loop_end(start, self.loop_beats))

    def exit_loop(self):
        self.player.clear_loop()
        self.notify()

    def reloop(self):
        """Die zuletzt benutzte Schleife erneut starten."""
        if self._last_loop and not self.loop:
            self._activate_loop(*self._last_loop)

    def set_loop_in(self):
        self._loop_in = self.snap_time(self.time())
        self.notify()

    def set_loop_out(self):
        """Loop-Ende setzen; mit gesetztem Anfang beginnt damit die Schleife."""
        if self._loop_in is None:
            return
        end = self.snap_time(self.time())
        start, self._loop_in = self._loop_in, None
        if end - start >= MIN_LOOP_SECONDS:
            self._activate_loop(start, end)
        else:
            self.notify()

    def set_loop_beats(self, beats):
        """Länge der Auto-Loop wählen; bei laufender Schleife wird sie sofort angepasst."""
        self.loop_beats = beats
        loop = self.loop
        if loop:
            self._activate_loop(loop[0], self._loop_end(loop[0], beats))
        else:
            self.notify()

    def resize_loop(self, factor):
        """Schleife halbieren (0.5) oder verdoppeln (2). Läuft keine, ändert sich die Länge der
        nächsten Auto-Loop um eine Stufe."""
        loop = self.loop
        if not loop:
            index = min(range(len(LOOP_SIZES)), key=lambda i: abs(LOOP_SIZES[i] - self.loop_beats))
            index = max(0, min(len(LOOP_SIZES) - 1, index + (1 if factor > 1 else -1)))
            self.loop_beats = LOOP_SIZES[index]
            self.notify()
            return
        start, end = loop
        period = beatgrid.period_at(self.grid, start) if self.grid else None
        if period:                                   # auf Beats rechnen: bleibt auf dem Raster
            beats = (end - start) / period * factor
            nearest = self._nearest_size(beats)
            if beats > MAX_LOOP_BEATS:                     # darüber in Zweierpotenzen (64, 128 …)
                nearest = 2 ** round(math.log2(beats))
            if abs(nearest - beats) < 0.03 * nearest:      # Rundungsfehler nicht aufsummieren lassen
                beats = nearest
            if beats < MIN_LOOP_BEATS - 1e-6:
                return
            new_end = self._loop_end(start, beats)
            if beats > MAX_LOOP_BEATS and new_end > self._track_length():
                return                                     # länger als der Rest des Tracks
            self.loop_beats = self._nearest_size(beats)
        else:
            length = (end - start) * factor
            if length < MIN_LOOP_SECONDS or start + length > self._track_length():
                return
            new_end = round(start + length, 3)
        self._activate_loop(start, new_end)

    @staticmethod
    def _nearest_size(beats):
        return min(LOOP_SIZES, key=lambda size: abs(size - beats))

    def move_loop(self, direction):
        """Schleife um ihre eigene Länge nach links (-1) oder rechts (+1) verschieben."""
        loop = self.loop
        if not loop:
            return
        start, end = loop
        shift = (end - start) * direction
        if start + shift < 0:
            return
        position = self.time() + shift
        self._activate_loop(round(start + shift, 3), round(end + shift, 3), from_position=position)