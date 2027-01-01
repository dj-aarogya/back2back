"""Fenster „Im Netzwerk abgleichen“: Vorschau, Anwenden, Audiodateien kopieren (mit Fortschritt).

Die Rechenarbeit steckt in netsync.py, das Übernehmen in die Mediathek in main.py (on_apply).
"""
import threading

import gi
gi.require_version("Gtk", "4.0")
from gi.repository import Gtk, GLib, Pango

import busy
import netsync

PREFER = [("ours", "dieses Gerät"), ("theirs", "das Netzwerk")]


def _label(text="", **props):
    return Gtk.Label(label=text, xalign=0, wrap=True, **props)


def _size(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024.0
    return str(n)


class NetWindow(Gtk.Window):
    """make_plan(prefer) -> Rechnung für den Hintergrund, die einen netsync.Plan liefert; on_apply(plan, with_audio) -> (Text, Kopieraufträge) oder
    None bei Abbruch (Text steht dann schon in einer Meldung); audio_jobs(plan, with_audio) -> Aufträge (Cover der
    eigenen Ablage immer dabei). find_orphans(plan) -> [(Pfad, Größe)] der Dateien im Audio-Ordner im Netzwerk, die kein
    Track mehr benutzt; move_orphans(Pfade, progress) -> (Anzahl, Zielordner, Fehler). Beide laufen im Hintergrund."""

    def __init__(self, parent, folder, device, settings, make_plan, on_apply, audio_jobs, first,
                 on_copied=None, find_orphans=None, move_orphans=None):
        super().__init__(title="Im Netzwerk abgleichen", transient_for=parent, modal=True)
        self.set_default_size(640, 520)
        self._settings, self._make_plan, self._on_apply, self._audio_jobs = \
            settings, make_plan, on_apply, audio_jobs
        self._on_copied = on_copied             # nach dem Kopieren: Ansicht neu (Cover sind jetzt da)
        self._find_orphans, self._move_orphans, self._orphans = find_orphans, move_orphans, []
        self._plan = None
        self._cancel = threading.Event()
        self._running = False
        self._audio_check = 0
        self._short = False                     # Platz reicht nicht für alle Dateien

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10,
                      margin_top=14, margin_bottom=14, margin_start=16, margin_end=16)
        box.append(_label(f"Austauschordner: {folder}\nDieses Gerät: {device}" + (
            "\nErster Abgleich dieses Geräts: Was nur eine Seite hat, bekommt die andere; wo beide "
            "Verschiedenes haben, gilt die unten gewählte Seite." if first else "")))
        self._remote = _label()
        box.append(self._remote)

        row = Gtk.Box(spacing=8)
        row.append(_label("Hat sich dasselbe auf beiden Seiten geändert, gewinnt"))
        self._prefer = Gtk.DropDown.new_from_strings([label for _k, label in PREFER])
        self._prefer.set_selected(1 if settings.get("net_prefer") == "theirs" else 0)
        self._preview = busy.Preview(lambda: self._make_plan(self._prefer_key()), self._show, self._wait)
        self._refresh = self._preview.refresh
        self._prefer.connect("notify::selected", lambda *_a: self._refresh())
        row.append(self._prefer)
        box.append(row)
        self._no_base = not settings.get("library_folder")  # dann gibt es nichts zu kopieren
        self._audio = Gtk.CheckButton(
            label="Audiodateien abgleichen (Basis-Pfad ↔ Audio-Ordner im Netzwerk; fehlende "
                  "kopieren, bei Unterschieden gewinnt die neuere; gelöscht wird nichts)",
            active=bool(settings.get("net_audio_sync", True)) and not self._no_base,
            sensitive=not self._no_base)
        self._audio.connect("toggled", lambda _c: self._check_audio())
        box.append(self._audio)

        self._effects = _label(selectable=True)
        box.append(self._effects)
        self._audio_label = _label()
        box.append(self._audio_label)
        bold = Pango.AttrList()
        bold.insert(Pango.attr_weight_new(Pango.Weight.BOLD))
        self._room_label = _label(visible=False, attributes=bold)
        box.append(self._room_label)
        self._orphan_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, visible=False, margin_top=6)
        self._orphan_label = _label()
        self._orphan_list = _label(selectable=True)
        listing = Gtk.Expander(label="Dateien zeigen", child=Gtk.ScrolledWindow(
            child=self._orphan_list, min_content_height=140, hscrollbar_policy=Gtk.PolicyType.NEVER))
        self._orphan_button = Gtk.Button(label="Nach „entfernt“ verschieben", halign=Gtk.Align.START)
        self._orphan_button.connect("clicked", self._on_move_orphans)
        for widget in (self._orphan_label, listing, self._orphan_button):
            self._orphan_box.append(widget)
        box.append(self._orphan_box)
        self._progress = Gtk.ProgressBar(show_text=True, visible=False)
        box.append(self._progress)

        buttons = Gtk.Box(spacing=8, halign=Gtk.Align.END, vexpand=True, valign=Gtk.Align.END)
        self._cancel_button = Gtk.Button(label="Abbrechen")
        self._cancel_button.connect("clicked", self._on_cancel)
        self._apply_button = Gtk.Button(label="Abgleichen", css_classes=["suggested-action"])
        self._apply_button.connect("clicked", self._on_apply_clicked)
        buttons.append(self._cancel_button)
        buttons.append(self._apply_button)
        box.append(buttons)
        self.set_child(box)
        self.connect("close-request", lambda *_a: self._running)

    def prepare(self, then):
        """Vergleich zum ersten Mal berechnen (im Hintergrund), danach then(Fehler oder None)."""
        self._preview.open(self, "Mit dem Netzwerk vergleichen", then)

    def _prefer_key(self):
        return PREFER[self._prefer.get_selected()][0]

    def _wait(self):
        self._audio_check += 1                  # läuft der Dateivergleich noch, gilt er nicht mehr
        self._apply_button.set_sensitive(False)
        self._orphan_box.set_visible(False)
        self._effects.set_label("Vergleich wird berechnet …")
        self._audio_label.set_label("")

    def _show(self, plan, error):
        if error is not None:
            self._effects.set_label(f"Der Vergleich ließ sich nicht berechnen: {error}")
            return
        self._plan = plan
        info = plan.remote_info
        self._remote.set_label(
            f"Zuletzt abgeglichen: {info.get('device')} am {str(info.get('updated') or '')[:16].replace('T', ' ')}"
            if info.get("device") else "Im Austauschordner liegt noch kein Stand – dieses Gerät legt ihn an.")
        pulled, pushed = plan.track_changes()
        lines = [f"Tracks vom Netzwerk: {len(plan.new_local)} neu · {len(plan.pull)} geändert · "
                 f"{len(plan.delete_local)} entfernt",
                 f"Tracks ins Netzwerk: {len(plan.new_remote)} neu · {len(plan.push)} geändert · "
                 f"{len(plan.delete_remote)} entfernt"]
        fields = {}
        for changes in list(plan.pull.values()) + list(plan.push.values()):
            for name in changes:
                fields[name] = fields.get(name, 0) + 1
        if fields:
            lines.append("Geänderte Felder: " + " · ".join(
                f"{netsync.FIELD_LABELS.get(n, n)} {c}" for n, c in sorted(fields.items(), key=lambda x: -x[1])[:8]))
        if plan.playlists:
            lines.append("Playlists: " + ("vom Netzwerk übernehmen" if plan.playlists == "pull"
                                          else "ins Netzwerk schreiben"))
        settings_count = len(plan.settings_pull) + len(plan.settings_push)
        if settings_count:
            lines.append(f"Einstellungen: {len(plan.settings_pull)} vom Netzwerk, "
                         f"{len(plan.settings_push)} ins Netzwerk")
        if plan.conflicts:
            lines.append(f"Auf beiden Seiten geändert: {len(plan.conflicts)} Feld(er) – es gilt "
                         f"{PREFER[self._prefer.get_selected()][1]}.")
        if plan.unreachable:
            lines.append(f"{plan.unreachable} Track(s) verweisen auf Dateien außerhalb eines "
                         "Basis-Pfads, die es auf diesem Gerät nicht gibt; sie werden nicht kopiert. "
                         "Abhilfe: auf dem Gerät, dem die Dateien gehören, „Dateien im Basis-Pfad "
                         "ordnen“ und dort abgleichen.")
        if plan.delete_local:
            lines.append("Entfernte Tracks verschwinden nur aus der Mediathek; ihre Dateien bleiben.")
        if not plan.has_changes():
            lines.append("Die Mediathek ist auf dem Stand des Netzwerks.")
        self._effects.set_label("\n".join(lines))
        self._check_audio()

    def _check_audio(self):
        """Zählt im Hintergrund, welche Audiodateien zu kopieren wären (kann im Netz dauern)."""
        if self._preview.running:               # danach ohnehin
            return
        self._audio_check += 1
        check = self._audio_check
        if self._no_base:
            self._audio_label.set_label(
                "Kein Basis-Pfad gesetzt: Tracks aus dem Netzwerk benutzen die Audiodateien direkt "
                "im Audio-Ordner im Netzwerk, kopiert wird nichts. Für Dateien auf diesem Gerät "
                "in den Einstellungen einen Basis-Pfad wählen.")
        audio = self._audio.get_active() and not self._no_base
        if not self._no_base:
            self._audio_label.set_label("Audiodateien werden verglichen …" if audio else "")
        self._update_button(0)
        self._orphan_box.set_visible(False)
        self._show_room("", [])
        plan = self._plan

        def work():
            jobs = self._audio_jobs(plan, audio)
            GLib.idle_add(done, jobs, netsync.check_room(jobs), priority=GLib.PRIORITY_DEFAULT)

        def done(jobs, room):
            if check != self._audio_check:
                return False
            self._show_room(*room)
            def summary(what, files):
                up = [j for j in files if j.upload]
                down = [j for j in files if not j.upload]
                return (f"{what}: {len(down)} herunterladen ({_size(sum(j.size for j in down))}), "
                        f"{len(up)} hochladen ({_size(sum(j.size for j in up))})")
            music, images = [j for j in jobs if not j.cover], [j for j in jobs if j.cover]
            lines = [self._audio_label.get_label()] if self._no_base else []
            if audio:
                lines.append(summary("Audiodateien", music) if music else
                             "Audiodateien: alle auf beiden Seiten vorhanden.")
            if images:
                lines.append(summary("Cover", images))
            self._audio_label.set_label("\n".join(lines))
            self._update_button(len(jobs))
            if audio and not jobs and not plan.has_changes():
                self._look_for_orphans()                # alles auf dem gleichen Stand
            return False

        threading.Thread(target=work, daemon=True).start()

    def _show_room(self, same, short):
        """Warnen, wenn der Audio-Ordner auf der eigenen Platte liegt oder der Platz nicht reicht."""
        lines = []
        if same:
            lines.append(f"Der Audio-Ordner im Netzwerk („{same}“) liegt auf demselben Laufwerk wie der Basis-Pfad. Ist die "
                         "Freigabe verbunden? Sonst entsteht dort eine zweite Kopie deiner Musik. Bei einem Syncthing- "
                         "oder Nextcloud-Ordner ist das so gewollt.")
        for item in short:
            lines.append(f"Der Platz reicht nicht: „{item.folder}“ hat {_size(item.free)} frei, gebraucht werden etwa "
                         f"{_size(item.need)}.")
        self._short = bool(short)
        self._room_label.set_label("\n".join("⚠ " + line for line in lines))
        self._room_label.set_visible(bool(lines))

    def _on_apply_clicked(self, button):
        if not self._short:
            self._apply(button)
            return
        dialog = Gtk.AlertDialog()
        dialog.set_message("Der Platz reicht nicht für alle Dateien")
        dialog.set_detail("Back2Back kopiert sonst, bis das Laufwerk voll ist, und hält dann an. Ohne Audiodateien "
                          "abgleichen: das Häkchen „Audiodateien abgleichen“ entfernen.")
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
            return False
        threading.Thread(target=work, daemon=True).start()

    def _on_move_orphans(self, _button):
        paths = self._orphans
        self._running = True                            # Fenster bleibt offen
        for widget in (self._orphan_button, self._cancel_button, self._apply_button, self._audio, self._prefer):
            widget.set_sensitive(False)
        self._progress.set_visible(True)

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
            self._audio_label.set_label("\n".join(lines))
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
            self._audio_label.set_label("Wird abgebrochen …")
        else:
            self.close()

    def _apply(self, _button):
        self._settings["net_prefer"] = self._prefer_key()
        if not self._no_base:
            self._settings["net_audio_sync"] = self._audio.get_active()
        result = self._on_apply(self._plan, self._audio.get_active())
        if result is None:
            self.close()
            return
        text, jobs = result
        self._effects.set_label(text)
        if not jobs:
            self._finish(text)
            return
        self._running = True
        self._apply_button.set_sensitive(False)
        self._prefer.set_sensitive(False)
        self._audio.set_sensitive(False)
        self._progress.set_visible(True)
        self._audio_label.set_label(f"Kopiere {len(jobs)} Datei(en) …")

        def work():
            copied = netsync.copy_audio(jobs, self._on_progress, self._cancel.is_set)
            GLib.idle_add(self._finish, text, copied, priority=GLib.PRIORITY_DEFAULT)

        threading.Thread(target=work, daemon=True).start()

    def _finish(self, text, copied=None):
        self._running = False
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
        self._effects.set_label("\n".join(lines))
        self._audio_label.set_label("")
        self._cancel_button.set_label("Schließen")
        self._apply_button.set_visible(False)
        self._progress.set_visible(False)
        if (self._audio.get_active() and not problems and not (copied and copied.skipped)
                and not self._cancel.is_set()):
            self._look_for_orphans()
        return False
