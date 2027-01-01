"""Mehrere Tracks im Hintergrund analysieren; die Mediathek bleibt dabei bedienbar.

AnalysisBar ist eine Zeile über der Mediathek mit Fortschritt und „Abbrechen“. Ein Thread rechnet einen Track nach dem
anderen (bulkanalysis.analyze) und ändert selbst nichts. Eingetragen wird im Hauptthread, sobald may_apply() es
erlaubt: nicht während einer Arbeit, die die Mediathek sperrt (busy), und nicht, solange ein Fenster offen ist, das mit
Werten der Tracks rechnet. Bis dahin warten die Ergebnisse. Während einer sperrenden Arbeit ruht auch das Rechnen.

Unterwegs darf alles geschehen: Entfernte Tracks fallen weg, für einen mit neuem Pfad beginnt es von vorn, und
inzwischen Eingetragenes bleibt (bulkanalysis.apply füllt nur Lücken).
"""
import collections
import os
import threading
import time

import gi
gi.require_version("Gtk", "4.0")
from gi.repository import Gtk, GLib, Pango

import analysis
import bulkanalysis
import busy

TICK = 300              # ms: so oft Anzeige und Ergebnisse auffrischen
SAVE_EVERY = 15.0       # s: so oft Eingetragenes sichern (es wird immer die ganze Mediathek geschrieben)


class AnalysisBar(Gtk.Box):
    def __init__(self, known, may_apply, on_applied, on_saved, on_finished, show_info):
        """known(track): noch in der Mediathek? on_applied([Track]): gerade eingetragen; on_saved(): bitte sichern;
        on_finished(changed): alles erledigt; show_info(Titel, Text)."""
        super().__init__(spacing=10, visible=False, margin_top=4, margin_bottom=4, margin_start=12, margin_end=12)
        self._known, self._may_apply, self._show_info = known, may_apply, show_info
        self._on_applied, self._on_saved, self._on_finished = on_applied, on_saved, on_finished
        self._text = Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END, hexpand=True)
        self._bar = Gtk.ProgressBar(valign=Gtk.Align.CENTER, width_request=160)
        self._details = Gtk.Button(label="Details", visible=False)
        self._details.connect("clicked", lambda _b: self._show_info(*self._report))
        self._button = Gtk.Button(label="Abbrechen")
        self._button.connect("clicked", lambda _b: self._on_button())
        for widget in (self._text, self._bar, self._details, self._button):
            self.append(widget)
        self._lock = threading.Lock()
        self._timer = 0
        self._closed = False
        self._reset()

    def _reset(self):
        self._queue, self._ready = collections.deque(), []      # Tracks; (Track, Pfad, Ergebnis, Fehler)
        self._ids, self._now, self._working = set(), "", False
        self._total = self._done = self._dropped = self._complete = self._missing = 0      # _dropped: abgebrochen
        self._grids = self._keys = self._unsure = 0
        self._changed, self._failed, self._unsaved, self._saved_at = [], [], False, time.monotonic()
        self._cancelled = False
        self._report = ("", "")

    @property
    def running(self):
        return self._timer != 0

    def add(self, tracks):
        """Tracks einreihen. Gibt den Grund zurück, wenn es für keinen etwas zu tun gibt, sonst ""."""
        todo, missing, complete = bulkanalysis.plan(tracks)
        todo = [track for track, _need in todo if not (self.running and track.id in self._ids)]
        if not todo:
            detail = f"{complete} Track(s) haben Raster und Tonart schon. " if complete else ""
            if missing:
                detail += f"{len(missing)} Track(s) ohne vorhandene Audiodatei."
            return detail.strip() or "Die Analyse dieser Tracks läuft schon."
        if not self.running:
            self._reset()
        self._cancelled = False
        self._ids.update(track.id for track in todo)
        self._total += len(todo)
        self._missing += len(missing)
        self._complete += complete
        with self._lock:
            self._queue.extend(todo)
            start, self._working = not self._working, True
        if start:
            threading.Thread(target=self._work, daemon=True).start()
        self._details.set_visible(False)
        self._bar.set_visible(True)
        self._button.set_label("Abbrechen")
        self._button.set_sensitive(True)
        if not self._timer:
            self._timer = GLib.timeout_add(TICK, self._tick)
        self._show()
        self.set_visible(True)
        return ""

    def finish(self):
        """Beim Schließen des Programms: Fertiges noch eintragen, den Rest vergessen."""
        self._closed = True
        with self._lock:
            self._queue.clear()
        if self._timer:
            GLib.source_remove(self._timer)
            self._timer = 0
            self._apply_ready()

    # ---------- Thread ----------
    def _work(self):
        analysis.background_priority()
        while True:
            while busy.running() and not self._closed:          # Import, Abgleich …: erst danach weiter
                time.sleep(0.1)
            with self._lock:
                if not self._queue:
                    self._working, self._now = False, ""
                    return
                track = self._queue.popleft()
                path = track.path
                self._now = track.title or os.path.basename(path or "")
            result = error = None
            if self._known(track) and any(bulkanalysis.needs_of(track)):
                try:
                    result = bulkanalysis.analyze(path)
                except Exception as err:                        # an der Thread-Grenze: Fehler sammeln, weitermachen
                    error = str(err) or type(err).__name__
            with self._lock:
                self._ready.append((track, path, result, error))

    # ---------- Hauptthread ----------
    def _tick(self):
        if self._ready and self._may_apply():
            self._apply_ready()
        if self._unsaved and time.monotonic() - self._saved_at > SAVE_EVERY:
            self._save()
        with self._lock:
            over = not (self._working or self._ready)
        if not over:
            self._show()
            return GLib.SOURCE_CONTINUE
        self._timer = 0
        self._over()
        return GLib.SOURCE_REMOVE

    def _apply_ready(self):
        with self._lock:
            ready, self._ready = self._ready, []
        applied, again = [], []
        for track, path, result, error in ready:
            moved = track.path != path                          # inzwischen verschoben oder andere Datei
            if moved and self._known(track) and any(bulkanalysis.needs_of(track)) and not self._cancelled:
                again.append(track)
                continue
            self._done += 1
            if moved or not self._known(track):
                continue
            if error is not None:
                self._failed.append(f"{track.title or os.path.basename(path or '')}: {error}")
            elif result is not None:
                grid, key, unsure = bulkanalysis.apply(track, result, bulkanalysis.needs_of(track))
                self._grids += grid
                self._keys += key
                self._unsure += unsure
                if grid or key:
                    applied.append(track)
        if again and not self._closed:
            with self._lock:
                self._queue.extend(again)
                start, self._working = not self._working, True
            if start:
                threading.Thread(target=self._work, daemon=True).start()
        if applied:
            self._changed.extend(applied)
            self._unsaved = True
            self._on_applied(applied)

    def _save(self):
        self._unsaved, self._saved_at = False, time.monotonic()
        self._on_saved()

    def _show(self):
        number = min(self._done + len(self._ready) + 1, self._total)
        self._bar.set_fraction((number - 1) / max(1, self._total))
        if busy.running():
            text = "Analyse wartet, bis die laufende Arbeit fertig ist"
        elif self._now:
            text = f"Raster und Tonart: {number} von {self._total}: {self._now}"
        else:
            text = "Analyse fertig. Eingetragen wird, sobald die übrigen Fenster geschlossen sind"
        self._text.set_label(text)

    def _on_button(self):
        if not self.running:
            self.set_visible(False)
            return
        self._cancelled = True
        with self._lock:
            self._ids -= {track.id for track in self._queue}
            self._dropped += len(self._queue)
            self._total -= len(self._queue)
            self._queue.clear()
        self._button.set_sensitive(False)
        self._button.set_label("Wird abgebrochen …")

    def _over(self):
        if self._unsaved:
            self._save()
        count = self._done - len(self._failed)
        self._report = (f"{count} Track(s) analysiert", self._notes())
        self._text.set_label(("Analyse abgebrochen: " if self._cancelled else "Analyse fertig: ")
                             + f"{len(self._changed)} Track(s) ergänzt"
                             + (f", {len(self._failed)} fehlgeschlagen" if self._failed else ""))
        self._bar.set_visible(False)
        self._details.set_visible(True)
        self._button.set_label("Schließen")
        self._button.set_sensitive(True)
        self._on_finished(self._changed)

    def _notes(self):
        notes = [f"Raster und Tempo ergänzt: {self._grids}", f"Tonart ergänzt: {self._keys}"
                 + (f" (davon {self._unsure} unsicher)" if self._unsure else "")]
        if self._complete:
            notes.append(f"Schon vollständig: {self._complete}")
        if self._missing:
            notes.append(f"Ohne vorhandene Audiodatei: {self._missing}")
        if self._cancelled:
            notes.append(f"Abgebrochen nach {self._done} von {self._total + self._dropped} Tracks; die fertigen sind übernommen.")
        notes.extend(f"Fehlgeschlagen: {problem}" for problem in self._failed[:5])
        if len(self._failed) > 5:
            notes.append(f"… und {len(self._failed) - 5} weitere")
        if self._grids:
            notes.append("Die Raster sind konstant und beginnen mit Takt 1 beim ersten Beat; "
                         "bitte beim Auflegen prüfen (im Deck: ½, 2× und „Takt 1 hier“).")
        if self._changed:
            notes.append("Zurücknehmen: Rechtsklick → „Analyse → Analyse rückgängig machen“ (bis zum Beenden).")
        return "\n".join(notes)
