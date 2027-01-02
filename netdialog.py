"""Fenster „Im Netzwerk abgleichen“: Vorschau, Anwenden, Audiodateien kopieren (mit Fortschritt).

Die Rechenarbeit steckt in netsync.py, das Übernehmen in die Mediathek in main.py (on_apply).
"""
import threading
import time

import gi
gi.require_version("Gtk", "4.0")
from gi.repository import Gtk, GLib

import busy
import expert
import netsync
from synccards import FETCH, SEND, Hint, Row, SyncShell, button_row, card, column, label, pair
from trackeditor import _available_height

PREFER = [("ours", "dieses Gerät"), ("theirs", "das Netzwerk")]


def _size(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024.0
    return str(n)


AUDIO_NOTES = ("fehlende oder neuere aus dem Netzwerk", "fehlende oder neuere von hier")


def audio_rows(settings, on_change=None, possible=True):
    """Zeilen „Audiodateien“ fürs Holen und fürs Schicken (auch in den Einstellungen)."""
    both = bool(settings.get("net_audio_sync", True))
    found = []
    for name, note in zip(("net_audio_down", "net_audio_up"), AUDIO_NOTES):
        row = Row("Audiodateien", note, possible and bool(settings.get(name, both)), on_change,
                  tooltip="Zwischen Basis-Pfad und Audio-Ordner im Netzwerk. Bei Unterschieden gewinnt die neuere, gelöscht "
                          "wird nichts.")
        row.set_sensitive(possible)
        found.append(row)
    return found


def audio_values(down, up):
    down, up = down.get_active(), up.get_active()
    return {"net_audio_down": down, "net_audio_up": up, "net_audio_sync": down or up}      # zuletzt: für ältere Versionen


class NetWindow(SyncShell):
    """make_plan(prefer) -> Rechnung für den Hintergrund, die einen netsync.Plan liefert. on_apply(plan, say, done): schreibt
    den gemeinsamen Stand, danach done(Text), oder done(None) bei Abbruch (der Grund steht dann schon in einer Meldung).
    audio_jobs(plan, music, thorough=, progress=, cancelled=) -> (Aufträge in beide Richtungen, netsync.FileList); die Cover
    der eigenen Ablage sind immer dabei. find_orphans(plan) -> [(Pfad, Größe)] der Dateien im Audio-Ordner im Netzwerk, die
    kein Track mehr benutzt; move_orphans(Pfade, progress) -> (Anzahl, Zielordner, Fehler). Alles davon läuft im
    Hintergrund."""

    spare_lines = 4

    def __init__(self, parent, folder, device, settings, make_plan, on_apply, audio_jobs, first,
                 on_copied=None, find_orphans=None, move_orphans=None, on_stored=None):
        super().__init__(title="Im Netzwerk abgleichen", transient_for=parent, modal=True)
        self.set_default_size(780, -1)
        self._settings, self._make_plan, self._on_apply, self._audio_jobs = \
            settings, make_plan, on_apply, audio_jobs
        self._on_copied = on_copied             # nach dem Kopieren: Ansicht neu (Cover sind jetzt da)
        self._find_orphans, self._move_orphans, self._orphans = find_orphans, move_orphans, []
        self._plan = None
        self._cancel = threading.Event()
        self._running = False
        self._audio_check = 0
        self._short = False                     # Platz reicht nicht für alle Dateien

        self._first = first
        self._jobs = self._files = None                     # Kopieraufträge in beide Richtungen und die Dateiliste
        self._room_check = 0
        self._compared = self._done = False                 # Audiodateien verglichen? Abgleich fertig?

        box = self._box = column()
        self._summary = label("", "dim-label", tooltip_text=f"Austauschordner: {folder}\nDieses Gerät: {device}")
        box.append(self._summary)
        self._room_hint = Hint(warning=True)
        box.append(self._room_hint)

        self._preview = busy.Preview(lambda: self._make_plan(self._prefer_key()), self._show, self._wait)
        self._refresh = self._preview.refresh
        self._no_base = not settings.get("library_folder")  # dann gibt es nichts zu kopieren
        self._down, self._up = audio_rows(settings, self._on_audio, not self._no_base)
        self._tracks = {way: Row("Tracks", "", None) for way in (FETCH, SEND)}
        self._lists = {way: Row("Playlists", "", None) for way in (FETCH, SEND)}
        self._options = {way: Row("Einstellungen", "", None, tooltip="Die gemeinsamen Einstellungen aller Geräte")
                         for way in (FETCH, SEND)}
        self._checking = Gtk.Label(xalign=0, hexpand=True, wrap=True, css_classes=["dim-label"])
        self._thorough = Gtk.Button(label="Gründlich prüfen", valign=Gtk.Align.CENTER, sensitive=False,
                                    tooltip_text="Alle Audiodateien im Netzwerk durchsehen statt nur die Dateiliste. Nötig, wenn "
                                                 "du dort selbst etwas gelöscht oder ersetzt hast; dauert bei großen "
                                                 "Mediatheken. Von selbst passiert es alle 30 Tage.")
        self._thorough.connect("clicked", lambda _b: self._check_audio(thorough=True))
        box.append(pair(*(card(way, title, self._tracks[way], self._lists[way], self._options[way], audio)
                          for way, title, audio in ((FETCH, "Vom Netzwerk holen", self._down),
                                                    (SEND, "Ins Netzwerk schicken", self._up)))))

        self._check_row = Gtk.Box(spacing=10, visible=not self._no_base)
        self._check_row.append(self._checking)
        self._check_row.append(self._thorough)
        box.append(self._check_row)
        self._conflicts = Hint("Ändern …", lambda: self._expert.open())
        box.append(self._conflicts)
        self._effects = label(selectable=True, visible=False)
        box.append(self._effects)
        self._audio_label = label(visible=False)
        box.append(self._audio_label)
        row = Gtk.Box(spacing=8)
        row.append(label("Hat sich dasselbe auf beiden Seiten geändert, gilt"))
        self._prefer = Gtk.DropDown.new_from_strings([text for _k, text in PREFER])
        self._prefer.set_selected(1 if settings.get("net_prefer") == "theirs" else 0)
        row.append(self._prefer)

        def stored(expanded):
            settings[expert.KEY] = expanded
            (on_stored or (lambda: None))()
            self.shrink()
        self._expert = expert.ExpertGroup(settings.get(expert.KEY, False), stored)
        self._expert_box = self._expert.section(row, changed=lambda: self._prefer.get_selected() != 0)
        self._expert.watch(self._prefer, "notify::selected")
        self._prefer.connect("notify::selected", lambda *_a: self._refresh())
        box.append(self._expert_box)
        self._orphan_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, visible=False, margin_top=6)
        self._orphan_label = label()
        self._orphan_list = label(selectable=True)
        listing = Gtk.Expander(label="Dateien zeigen", child=Gtk.ScrolledWindow(
            child=self._orphan_list, min_content_height=140, hscrollbar_policy=Gtk.PolicyType.NEVER))
        self._orphan_button = Gtk.Button(label="Nach „entfernt“ verschieben", halign=Gtk.Align.START)
        self._orphan_button.connect("clicked", self._on_move_orphans)
        for widget in (self._orphan_label, listing, self._orphan_button):
            self._orphan_box.append(widget)
        box.append(self._orphan_box)
        self._progress = Gtk.ProgressBar(show_text=True, visible=False)
        box.append(self._progress)

        self._cancel_button = Gtk.Button(label="Abbrechen")
        self._cancel_button.connect("clicked", self._on_cancel)
        self._apply_button = Gtk.Button(label="Abgleichen", css_classes=["suggested-action"])
        self._apply_button.connect("clicked", self._on_apply_clicked)
        box.append(button_row(self._cancel_button, self._apply_button))
        self.set_child(Gtk.ScrolledWindow(child=box, hscrollbar_policy=Gtk.PolicyType.NEVER,
                                          propagate_natural_height=True,
                                          max_content_height=_available_height(parent, 120)))
        self.connect("close-request", lambda *_a: self._running)

    def prepare(self, then):
        """Vergleich zum ersten Mal berechnen (im Hintergrund), danach then(Fehler oder None)."""
        self._preview.open(self, "Mit dem Netzwerk vergleichen", then)

    def _prefer_key(self):
        return PREFER[self._prefer.get_selected()][0]

    def _with_audio(self):
        """(Audiodateien holen?, Audiodateien schicken?)"""
        return (self._down.get_active(), self._up.get_active()) if not self._no_base else (False, False)

    def _on_audio(self, *_args):
        if self._jobs is None or any(self._with_audio()) and not self._compared:
            self._check_audio()
        else:
            self._show_audio()

    def _chosen_jobs(self):
        """Die Kopieraufträge der eingeschalteten Richtungen."""
        audio = self._with_audio()
        return [job for job in self._jobs if job.cover or audio[1 if job.upload else 0]]

    def _text(self, widget, text):
        widget.set_label(text)
        widget.set_visible(bool(text))
        self.grow()

    def _wait(self):
        self._jobs = None
        self._audio_check += 1                  # läuft der Dateivergleich noch, gilt er nicht mehr
        self._apply_button.set_sensitive(False) # die Zahlen bleiben stehen, bis die neuen da sind
        self._orphan_box.set_visible(False)

    def _show(self, plan, error):
        if error is not None:
            self._text(self._effects, f"Der Vergleich ließ sich nicht berechnen: {error}")
            return
        self._plan = plan
        info = plan.remote_info
        self._summary.set_label((
            f"Zuletzt abgeglichen: {info.get('device')} am {str(info.get('updated') or '')[:16].replace('T', ' ')}."
            if info.get("device") else "Im Austauschordner liegt noch kein Stand, dieses Gerät legt ihn an.")
            + " Nichts wird geändert, bis du auf „Abgleichen“ klickst.")
        for way, new, changed, gone, direction, options in (
                (FETCH, plan.new_local, plan.pull, plan.delete_local, netsync.PULL, plan.settings_pull),
                (SEND, plan.new_remote, plan.push, plan.delete_remote, netsync.PUSH, plan.settings_push)):
            parts = [f"{len(found)} {what}" for found, what in ((new, "neu"), (changed, "geändert"), (gone, "entfernt"))
                     if found]
            fields = {}
            for changes in changed.values():
                for name in changes:
                    fields[name] = fields.get(name, 0) + 1
            self._tracks[way].set_note(", ".join(parts) or "keine Änderungen")
            self._tracks[way].set_count(len(new) + len(changed) + len(gone), "\n".join(
                f"{netsync.FIELD_LABELS.get(n, n)}: {c}" for n, c in sorted(fields.items(), key=lambda x: -x[1])) or None)
            moved = plan.playlists == direction
            self._lists[way].set_note(("der Stand vom Netzwerk gilt" if way == FETCH else "der Stand von hier gilt")
                                      if moved else "keine Änderungen")
            self._options[way].set_note("geänderte gemeinsame Einstellungen" if options else "keine Änderungen")
            self._options[way].set_count(len(options))
        count = "1 Angabe ist" if len(plan.conflicts) == 1 else f"{len(plan.conflicts)} Angaben sind"
        self._conflicts.show_text(f"{count} auf beiden Seiten verschieden. Es gilt {PREFER[self._prefer.get_selected()][1]}."
                                  if plan.conflicts else "")
        lines = []
        if self._first:
            lines.append("Erster Abgleich dieses Geräts: Was nur eine Seite hat, bekommt die andere.")
        if plan.unreachable:
            lines.append(f"{plan.unreachable} Track(s) verweisen auf Dateien außerhalb eines "
                         "Basis-Pfads, die es auf diesem Gerät nicht gibt; sie werden nicht kopiert. "
                         "Abhilfe: auf dem Gerät, dem die Dateien gehören, „Dateien im Basis-Pfad "
                         "ordnen“ und dort abgleichen.")
        if plan.delete_local:
            lines.append("Entfernte Tracks verschwinden nur aus der Mediathek; ihre Dateien bleiben.")
        if self._no_base:
            lines.append("Kein Basis-Pfad gesetzt: Tracks aus dem Netzwerk benutzen die Audiodateien direkt im "
                         "Audio-Ordner im Netzwerk, kopiert wird nichts. Für Dateien auf diesem Gerät in den "
                         "Einstellungen einen Basis-Pfad wählen.")
        if not plan.has_changes():
            lines.append("Die Mediathek ist auf dem Stand des Netzwerks.")
        self._text(self._effects, "\n".join(lines))
        self._check_audio()

    def _check_audio(self, thorough=False, aside=False):
        """Sucht im Hintergrund, welche Audiodateien zu kopieren wären. thorough: alles auf der Freigabe ansehen, statt der
        Dateiliste zu glauben; aside: nebenbei, das bisherige Ergebnis gilt so lange weiter (auch nach dem Abgleich und
        wenn das Fenster zugeht)."""
        if self._preview.running:               # danach ohnehin
            return
        self._audio_check += 1
        check, plan, music = self._audio_check, self._plan, any(self._with_audio())
        text = "Prüfe nebenbei alle Audiodateien im Netzwerk …" if aside else "Vergleiche die Audiodateien …"
        self._checking.set_label(text if music else "")
        self._thorough.set_sensitive(False)
        if not aside:
            self._jobs = None
            for row, on in zip((self._down, self._up), self._with_audio()):
                row.set_note("wird verglichen …" if on else AUDIO_NOTES[row is self._up])
                row.set_count(None)
            self._update_button(0)
            self._orphan_box.set_visible(False)
            self._show_room("", [])
        last = [0.0]

        def progress(i, n):
            now = time.monotonic()
            if now - last[0] > 0.2:
                last[0] = now
                GLib.idle_add(lambda: check == self._audio_check and self._checking.set_label(
                    f"{text} {i} von {n} Ordnern") and False, priority=GLib.PRIORITY_DEFAULT)

        def work():
            found = self._audio_jobs(plan, music, thorough=thorough, progress=progress,
                                     cancelled=lambda: check != self._audio_check)
            GLib.idle_add(done, found, priority=GLib.PRIORITY_DEFAULT)

        def done(found):
            if check != self._audio_check or found is None:
                return False
            self._audio_check += 1                          # fertig: ein später Zwischenstand zählt nicht mehr
            self._compared = music
            if self._done:
                self._look_for_orphans()
                return False
            self._jobs, self._files = found
            self._thorough.set_sensitive(music)
            if self._files is not None:
                self._checking.set_label(
                    "Alle Audiodateien im Netzwerk geprüft." if thorough or self._files.complete else
                    "Mit der Dateiliste im Netzwerk verglichen. Zuletzt alles geprüft am "
                    f"{'.'.join(reversed(self._files.checked[:10].split('-')))}.")
            self._show_audio()
            if music and self._files.due():
                self._check_audio(thorough=True, aside=True)
            elif all(self._with_audio()) and not self._jobs and not plan.has_changes():
                self._look_for_orphans()                # alles auf dem gleichen Stand
            return False

        threading.Thread(target=work, daemon=True).start()

    def _show_audio(self):
        """Anzahl und Größe der gefundenen Dateien zeigen; ob der Platz reicht, kommt gleich nach."""
        jobs = self._chosen_jobs()
        for row, on, up in zip((self._down, self._up), self._with_audio(), (False, True)):
            music = [job for job in jobs if job.upload == up and not job.cover]
            images = [job for job in jobs if job.upload == up and job.cover]
            texts = [] if not on else [_size(sum(job.size for job in music)) if music else "alle vorhanden"]
            if images:
                texts.append(f"{len(images)} Cover ({_size(sum(job.size for job in images))})")
            row.set_note(", dazu ".join(texts) or AUDIO_NOTES[up])
            row.set_count(len(music) if on else None)
        self._update_button(len(jobs))
        self._room_check += 1
        check = self._room_check

        def work():
            room = netsync.check_room(jobs)
            GLib.idle_add(lambda: check == self._room_check and self._show_room(*room) and False,
                          priority=GLib.PRIORITY_DEFAULT)
        threading.Thread(target=work, daemon=True).start()

    def _show_room(self, same, short):
        """Warnen, wenn der Audio-Ordner auf der eigenen Platte liegt oder der Platz nicht reicht."""
        self._room_check += 1                               # ein noch laufender Vergleich gilt nicht mehr
        lines = []
        if same:
            lines.append(f"Der Audio-Ordner im Netzwerk („{same}“) liegt auf demselben Laufwerk wie der Basis-Pfad. Ist die "
                         "Freigabe verbunden? Sonst entsteht dort eine zweite Kopie deiner Musik. Bei einem Syncthing- "
                         "oder Nextcloud-Ordner ist das so gewollt.")
        for item in short:
            lines.append(f"Der Platz reicht nicht: „{item.folder}“ hat {_size(item.free)} frei, gebraucht werden etwa "
                         f"{_size(item.need)}.")
        self._short = bool(short)
        self._room_hint.show_text("\n".join(lines))
        self.grow()

    def _on_apply_clicked(self, button):
        if not self._short:
            self._apply(button)
            return
        dialog = Gtk.AlertDialog()
        dialog.set_message("Der Platz reicht nicht für alle Dateien")
        dialog.set_detail("Back2Back kopiert sonst, bis das Laufwerk voll ist, und hält dann an. Ohne Audiodateien "
                          "abgleichen: die Schalter „Audiodateien“ ausschalten.")
        dialog.set_buttons(["Abbrechen", "Trotzdem abgleichen"])
        dialog.set_cancel_button(0)
        dialog.set_default_button(0)

        def done(dlg, result):
            try:
                choice = dlg.choose_finish(result)
            except GLib.Error:
                return
            if choice == 1 and not self._running:
                self._apply(button)
        dialog.choose(self, None, done)

    def _look_for_orphans(self):
        """Dateien im Netzwerk, die kein Track mehr benutzt (umbenannt oder gelöscht), anbieten. Nur auf dem
        gemeinsamen Stand: Sonst könnte die alte Datei noch die einzige sein."""
        if self._find_orphans is None:
            return
        check, plan = self._audio_check, self._plan

        def work():
            try:
                found = self._find_orphans(plan)
            except OSError:
                found = []
            GLib.idle_add(done, found, priority=GLib.PRIORITY_DEFAULT)

        def done(found):
            if check != self._audio_check or not found:
                return False
            self._orphans = [path for path, _bytes in found]
            self._orphan_label.set_label(
                f"{len(found)} Datei(en) im Audio-Ordner im Netzwerk ({_size(sum(n for _p, n in found))}) gehören zu "
                "keinem Track, etwa nach dem Umbenennen oder Löschen. Auch Musik, die du dort selbst abgelegt hast, "
                "ist dabei. Gelöscht wird nichts, sie kommen in den Ordner „entfernt“ im Austauschordner. Geräte ohne "
                "Basis-Pfad sollten danach abgleichen.")
            shown = self._orphans[:500]
            rest = len(found) - len(shown)
            self._orphan_list.set_label("\n".join(shown + ([f"… und {rest} weitere"] if rest else [])))
            self._orphan_box.set_visible(True)
            self.grow()
            return False
        threading.Thread(target=work, daemon=True).start()

    def _on_move_orphans(self, _button):
        paths = self._orphans
        self._running = True                            # Fenster bleibt offen
        for widget in (self._orphan_button, self._cancel_button, self._apply_button, self._down, self._up, self._prefer):
            widget.set_sensitive(False)
        self._progress.set_visible(True)
        self.grow()

        def work():
            try:
                count, target, problems = self._move_orphans(paths, self._on_progress)
                text = f"{count} Datei(en) verschoben nach {target}." if count else "Nichts verschoben."
            except (OSError, netsync.LockError) as err:
                text, problems = f"Nicht verschoben: {err}", []
            GLib.idle_add(done, text, problems, priority=GLib.PRIORITY_DEFAULT)

        def done(text, problems):
            self._running = False
            self._progress.set_visible(False)
            self._orphan_box.set_visible(False)
            self._cancel_button.set_sensitive(True)
            self._cancel_button.set_label("Schließen")
            lines = [text] + ([f"{len(problems)} Fehler:"] if problems else []) + ["  " + p for p in problems[:8]]
            self._text(self._audio_label, "\n".join(lines))
            return False
        threading.Thread(target=work, daemon=True).start()

    def _on_progress(self, i, n):
        GLib.idle_add(lambda: (self._progress.set_fraction(i / n),
                               self._progress.set_text(f"{i} von {n}")) and False,
                      priority=GLib.PRIORITY_DEFAULT)

    def _update_button(self, audio_count):
        self._apply_button.set_sensitive(self._plan.has_changes() or audio_count > 0)

    # ---------- Ablauf ----------
    def _on_cancel(self, _button):
        if self._running:
            self._cancel.set()
            self._text(self._audio_label, "Wird abgebrochen …")
        else:
            self.close()

    def _apply(self, _button):
        self._settings["net_prefer"] = self._prefer_key()
        if not self._no_base:
            self._settings.update(audio_values(self._down, self._up))
        self._running = True
        for widget in (self._apply_button, self._cancel_button, self._prefer, self._down, self._up):
            widget.set_sensitive(False)
        self._progress.set_visible(True)
        self.grow()
        pulse = GLib.timeout_add(150, lambda: self._progress.pulse() or True)

        jobs = self._chosen_jobs() if self._jobs is not None else None
        self._audio_check += 1                              # nebenbei prüfen: nach dem Abgleich
        self._check_row.set_visible(False)

        def applied(text):
            if text is not None and jobs is None:           # schneller geklickt als verglichen
                self._progress.set_text("Vergleiche die Audiodateien …")
                threading.Thread(target=compare, args=(text,), daemon=True).start()
            else:
                finish(text, jobs)

        def compare(text):
            found = self._audio_jobs(self._plan, any(self._with_audio()))
            GLib.idle_add(compared, text, found, priority=GLib.PRIORITY_DEFAULT)

        def compared(text, found):
            self._jobs, self._files = found
            finish(text, self._chosen_jobs())
            return False

        def finish(text, jobs):
            GLib.source_remove(pulse)
            self._cancel_button.set_sensitive(True)
            self._running = False
            if text is None:                                # abgebrochen, der Grund steht schon da
                self.close()
            else:
                self._copy(text, jobs)
        self._on_apply(self._plan, self._progress.set_text, applied)

    def _copy(self, text, jobs):
        """Der gemeinsame Stand ist geschrieben, jetzt die Dateien."""
        self._text(self._effects, text)
        self._conflicts.show_text("")
        if not jobs:
            self._finish(text)
            return
        self._running = True
        self._text(self._audio_label, f"Kopiere {len(jobs)} Datei(en) …")

        def work():
            copied = netsync.copy_audio(jobs, self._on_progress, self._cancel.is_set, self._files)
            GLib.idle_add(self._finish, text, copied, priority=GLib.PRIORITY_DEFAULT)

        threading.Thread(target=work, daemon=True).start()

    def _finish(self, text, copied=None):
        self._running, self._done = False, True
        self._show_room("", [])
        problems = copied.problems if copied else []
        if copied and self._on_copied:
            self._on_copied()
        lines = [text]
        if copied:
            lines.append(("Kopieren abgebrochen, " if self._cancel.is_set() else "") + f"{copied.count} Datei(en) kopiert.")
            for folder in copied.full:
                lines.append(f"Angehalten, das Laufwerk ist voll: {folder}")
            if copied.skipped:
                lines.append(f"{copied.skipped} Datei(en) fehlen deshalb noch. Der nächste Abgleich kopiert sie nach.")
            if problems:
                lines.append(f"{len(problems)} Fehler:")
            lines.extend("  " + p for p in problems[:8])
        self._text(self._effects, "\n".join(lines))
        self._text(self._audio_label, "")
        self._cancel_button.set_label("Schließen")
        self._apply_button.set_visible(False)
        self._progress.set_visible(False)
        if (all(self._with_audio()) and not problems and not (copied and copied.skipped)
                and not self._cancel.is_set()):
            if self._files is not None and self._files.due():
                self._check_audio(thorough=True, aside=True)
            else:
                self._look_for_orphans()
        return False
