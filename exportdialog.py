"""Fenster „Auf USB-Stick exportieren“ (Pioneer/Rekordbox-Format).

Die Rechenarbeit steckt in pioneerexport.py. Hier: Auswahl der Einträge wie in der Sidebar
(mit Häkchen), Ziel, Optionen, ein Hintergrund-Thread mit Fortschrittsanzeige und, beim Abgleich,
das Entfernen nicht mehr gewünschter Dateien nach Rückfrage.
"""
import os
import threading

import gi
gi.require_version("Gtk", "4.0")
from gi.repository import Gtk, Gio, GLib

import analysis
import expert
from checktree import CheckTree, children as _children
import pioneerexport as pe



def _label(text="", **props):
    return Gtk.Label(label=text, xalign=0, wrap=True, **props)


class ExportWindow(Gtk.Window):
    def __init__(self, parent, library, sources, tracks_of_item, playlists_source, settings, schedule_save):
        """sources: die Items der obersten Ebene (wie in der Sidebar); playlists_source: das Item „Playlists“."""
        super().__init__(title="Auf USB-Stick exportieren", transient_for=parent, modal=True)
        self.set_default_size(620, 640)
        self.library, self.sources = library, list(sources)
        self.tracks_of_item, self.playlists_source = tracks_of_item, playlists_source
        self.settings, self.schedule_save = settings, schedule_save
        self._folder = settings.get("export_folder", "")
        self._tree = CheckTree(self.sources, settings.get("export_marks"), on_change=self._refresh)
        self._cancel = threading.Event()
        self._running = False

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10,
                      margin_top=14, margin_bottom=14, margin_start=16, margin_end=16)
        box.append(_label("Wähle die Einträge, die auf den Stick sollen. Sie erscheinen dort "
                          "als Playlists und Playlist-Ordner, so wie in der Sidebar (auch Favoriten, "
                          "Formate und Datumsgruppen)."))

        scroller = Gtk.ScrolledWindow(child=self._tree.widget(), vexpand=True, min_content_height=240,
                                      has_frame=True)
        box.append(scroller)
        self._count = _label()
        box.append(self._count)

        self._folder_label = _label(self._folder or "(noch kein Ziel gewählt)", hexpand=True, selectable=True)
        choose = Gtk.Button(label="Stick oder Ordner wählen …")
        choose.connect("clicked", self._choose_folder)
        row = Gtk.Box(spacing=12)
        row.append(Gtk.Label(label="Ziel", xalign=0, width_chars=10))
        row.append(self._folder_label)
        row.append(choose)
        box.append(row)

        self._copy = Gtk.CheckButton(label="Audiodateien kopieren (vorhandene Dateien gleicher Größe bleiben)")
        self._copy.set_active(bool(settings.get("export_copy", True)))
        self._sync = Gtk.CheckButton(label="Abgleichen: Nicht ausgewähltes vom Stick entfernen (mit Rückfrage)")
        self._sync.set_active(bool(settings.get("export_sync", False)))

        self._mp3 = Gtk.SpinButton.new_with_range(0, 120, 1)
        self._mp3.set_value(float(settings.get("export_mp3_ms", pe.MP3_SHIFT_MS)))
        row = Gtk.Box(spacing=12)
        row.append(Gtk.Label(label="MP3-Zeitkorrektur", xalign=0))
        row.append(self._mp3)
        row.append(Gtk.Label(label="ms (Rekordbox rechnet MP3 gut 50 ms später)", xalign=0))

        self._expert = expert.ExpertGroup(settings.get(expert.KEY, False), self._on_expert)
        box.append(self._expert.section(
            self._copy, self._sync, row,
            changed=lambda: (not self._copy.get_active() or self._sync.get_active()
                             or self._mp3.get_value() != pe.MP3_SHIFT_MS)))
        self._expert.watch(self._copy, "toggled")
        self._expert.watch(self._sync, "toggled")
        self._expert.watch(self._mp3, "value-changed")

        self._progress = Gtk.ProgressBar(show_text=True, visible=False)
        box.append(self._progress)
        self._status = _label(selectable=True)
        box.append(self._status)

        buttons = Gtk.Box(spacing=8, halign=Gtk.Align.END)
        self._cancel_button = Gtk.Button(label="Schließen")
        self._cancel_button.connect("clicked", self._on_cancel)
        self._start = Gtk.Button(label="Exportieren", css_classes=["suggested-action"])
        self._start.connect("clicked", self._on_start)
        buttons.append(self._cancel_button)
        buttons.append(self._start)
        box.append(buttons)
        self.set_child(box)
        self.connect("close-request", self._on_close_request)
        self._refresh()

    def _remember(self):
        """Häkchen für den nächsten Export merken (auch beim Schließen ohne Export)."""
        self.settings["export_marks"] = self._tree.marks()

    def _on_close_request(self, _window):
        if self._running:
            return True                                    # während des Exports nicht schließen
        self._remember()
        self.schedule_save()
        return False

    def _on_expert(self, expanded):
        self.settings[expert.KEY] = expanded
        self.schedule_save()

    # ---------- Auswahl ----------
    def _selection(self):
        """(Tracks, Playlist-Knoten) laut Häkchen."""
        seen, tracks = set(), []
        for item in self._tree.top_checked():
            for track in self.tracks_of_item(item):
                if track.id not in seen:
                    seen.add(track.id)
                    tracks.append(track)
        return tracks, self._playlist_nodes()

    def _playlist_nodes(self):
        """Playlist-Baum für den Stick: so, wie die angehakten Einträge in der Sidebar stehen.
        Source mit Kindern oder Ordner/Gruppe -> Playlist-Ordner, Blatt (Playlist, Tag, Source ohne
        Kinder) -> Playlist. Die Kinder der Source „Playlists“ stehen direkt auf oberster Ebene."""
        def node(item):
            kids = _children(item)
            if kids:
                inner = [n for n in (node(c) for c in kids) if n is not None]
                return {"type": "folder", "title": item.title, "children": inner} if inner else None
            if item not in self._tree.checked:
                return None
            ids = (list(item.track_ids) if item.kind == "playlist"
                   else [t.id for t in self.tracks_of_item(item)])
            if not ids and item.kind != "playlist":
                return None
            return {"type": "playlist", "title": item.title, "track_ids": ids}

        nodes = []
        for source in self.sources:
            if source is self.playlists_source:
                nodes.extend(n for n in (node(c) for c in _children(source)) if n is not None)
            else:
                n = node(source)
                if n is not None:
                    nodes.append(n)
        return nodes

    def _refresh(self):
        tracks, nodes = self._selection()
        usable = [t for t in tracks if t.path and os.path.exists(t.path)]
        text = f"{len(usable)} Track(s) mit Audiodatei, {self._count_playlists(nodes)} Playlist(s)"
        if len(usable) != len(tracks):
            text += f" ({len(tracks) - len(usable)} Track(s) ohne Datei werden übersprungen)"
        self._count.set_label(text)

    def _count_playlists(self, nodes):
        return sum(1 if n["type"] == "playlist" else self._count_playlists(n["children"]) for n in nodes)

    def _choose_folder(self, _button):
        dialog = Gtk.FileDialog(title="Stick oder Zielordner wählen")
        if self._folder and os.path.isdir(self._folder):
            dialog.set_initial_folder(Gio.File.new_for_path(self._folder))

        def done(dlg, result):
            try:
                folder = dlg.select_folder_finish(result)
            except GLib.Error:
                return
            self._folder = folder.get_path() or ""
            self._folder_label.set_label(self._folder or "(noch kein Ziel gewählt)")

        dialog.select_folder(self, None, done)

    # ---------- Ablauf ----------
    def _on_cancel(self, _button):
        if self._running:
            self._cancel.set()
            self._status.set_label("Wird abgebrochen …")
        else:
            self.close()

    def _on_start(self, _button):
        if not self._folder or not os.path.isdir(self._folder):
            self._status.set_label("Bitte zuerst den Stick (oder einen Zielordner) wählen.")
            return
        tracks, nodes = self._selection()
        tracks = [t for t in tracks if t.path and os.path.exists(t.path)]
        if not tracks:
            self._status.set_label("Keine Tracks mit Audiodatei ausgewählt.")
            return
        self.settings["export_folder"] = self._folder
        self.settings["export_copy"] = self._copy.get_active()
        self.settings["export_sync"] = self._sync.get_active()
        self.settings["export_mp3_ms"] = self._mp3.get_value()
        self._remember()
        self.schedule_save()

        export_tracks = pe.export_tracks_from_library(tracks)
        copy_audio = self._copy.get_active()
        sync = self._sync.get_active()
        mp3_ms = int(self._mp3.get_value())
        root = self._folder
        problems = []
        self._running = True
        self._cancel.clear()
        self._start.set_sensitive(False)
        self._cancel_button.set_label("Abbrechen")
        self._progress.set_visible(True)
        self._status.set_label("")

        def waveform_for(path):
            cached = analysis.load_cached_waveform(path)
            if cached is not None:
                return cached
            try:
                result = analysis.analyze_samples(analysis.decode_mono(path))
            except Exception as err:                    # Dekodieren fehlgeschlagen: Wellenform bleibt leer
                problems.append(f"Keine Wellenform für {os.path.basename(path)}: {err}")
                return None
            analysis.save_cached_waveform(path, result["waveform"], result["duration"])
            return result["waveform"], result["duration"]

        def progress(text, done, total):
            GLib.idle_add(self._set_progress, text, done, total)

        def worker():
            try:
                report = pe.export(root, export_tracks, nodes, waveform_for=waveform_for,
                                   make_artwork=pe.make_artwork_pixbuf, mp3_ms=mp3_ms,
                                   copy_audio=copy_audio, progress=progress, cancelled=self._cancel.is_set,
                                   color_names=self.settings.get("color_names"))
                report["problems"].extend(problems)
                orphans = pe.find_orphans(root, report["keep"]) if sync else None
            except pe.ExportCancelled:
                GLib.idle_add(self._finished, None, "Abgebrochen. Der Stick ist unvollständig beschrieben; "
                                                   "ein neuer Export setzt fort.", None)
                return
            except Exception as err:                     # Schreibfehler (Stick voll, abgezogen …)
                GLib.idle_add(self._finished, None, f"Export fehlgeschlagen: {err}", None)
                return
            GLib.idle_add(self._finished, report, "", orphans)

        threading.Thread(target=worker, daemon=True).start()

    def _set_progress(self, text, done, total):
        self._progress.set_fraction(done / total if total else 0)
        self._progress.set_text(text)
        return False

    def _finished(self, report, error, orphans):
        self._running = False
        self._start.set_sensitive(True)
        self._cancel_button.set_label("Schließen")
        self._progress.set_visible(False)
        if report is None:
            self._status.set_label(error)
            return False
        text = (f"{report['tracks']} Track(s) exportiert, {report['copied']} Datei(en) kopiert, "
                f"{report['reused']} unverändert übernommen.")
        if report["problems"]:
            text += "\n\nHinweise:\n" + "\n".join(report["problems"][:12])
            if len(report["problems"]) > 12:
                text += f"\n… und {len(report['problems']) - 12} weitere"
        text += "\n\nStick vor dem Abziehen im Dateimanager auswerfen."
        self._status.set_label(text)
        if orphans and any(orphans.values()):
            self._confirm_removal(orphans, text)
        return False

    def _confirm_removal(self, orphans, text):
        audio, analyses, covers = orphans["audio"], orphans["anlz"], orphans["artwork"]
        dialog = Gtk.AlertDialog()
        dialog.set_message("Nicht mehr gewünschte Dateien vom Stick löschen?")
        examples = "\n".join(audio[:8]) + (f"\n… und {len(audio) - 8} weitere" if len(audio) > 8 else "")
        dialog.set_detail(
            f"{len(audio)} Audiodatei(en), {len(analyses)} Analyseordner und {len(covers)} Coverdatei(en) "
            "gehören nicht zur aktuellen Auswahl. Gelöscht wird alles unter „Contents“, was nicht dazugehört, "
            "auch Dateien, die nicht von dieser Mediathek stammen. Das lässt sich nicht rückgängig machen.\n\n"
            + examples)
        dialog.set_buttons(["Behalten", "Löschen"])
        dialog.set_cancel_button(0)
        dialog.set_default_button(0)

        def done(dlg, result):
            try:
                choice = dlg.choose_finish(result)
            except GLib.Error:
                return
            if choice == 1:
                root = self._folder
                removed, errors = pe.remove_orphans(root, orphans)
                note = f"\n\n{removed} Eintrag/Einträge vom Stick gelöscht."
                if errors:
                    note += "\nFehler:\n" + "\n".join(errors[:5])
                self._status.set_label(text + note)

        dialog.choose(self, None, done)