"""Fenster „Playlists für Navidrome“: Auswahl wie in der Sidebar, Zielordner, Pfad-Art.

Die Arbeit steckt in navidrome.py (M3U-Dateien schreiben, nicht mehr Ausgewähltes entfernen).
"""
import os

import gi
gi.require_version("Gtk", "4.0")
from gi.repository import Gtk, Gio

import navidrome as nd
from checktree import CheckTree


def _label(text="", **props):
    return Gtk.Label(label=text, xalign=0, wrap=True, **props)


class NavidromeWindow(Gtk.Window):
    def __init__(self, parent, sources, tracks_of_item, playlists_source, settings, schedule_save):
        """sources: die Items der obersten Ebene (wie in der Sidebar); playlists_source: „Playlists“."""
        super().__init__(title="Playlists für Navidrome", transient_for=parent, modal=True)
        self.set_default_size(620, 640)
        self.sources, self.tracks_of_item = list(sources), tracks_of_item
        self.playlists_source = playlists_source
        self.settings, self.schedule_save = settings, schedule_save
        self._folder = settings.get(nd.FOLDER_SETTING, "") or ""
        # anfangs nur „Playlists“ angehakt
        self._tree = CheckTree(self.sources, settings.get(nd.MARKS_SETTING), on_change=self._refresh,
                               default=lambda source: source is playlists_source)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10,
                      margin_top=14, margin_bottom=14, margin_start=16, margin_end=16)
        box.append(_label("Die angehakten Einträge werden als Playlist-Dateien (M3U) in einen Ordner "
                          "geschrieben, den Navidrome beim nächsten Scan einliest. Ordner gibt es in "
                          "Navidrome nicht: aus „Ordner › Playlist“ wird „Ordner – Playlist“."))
        scroller = Gtk.ScrolledWindow(child=self._tree.widget(), vexpand=True, min_content_height=220,
                                      has_frame=True)
        box.append(scroller)
        self._count = _label()
        box.append(self._count)

        grid = Gtk.Grid(row_spacing=8, column_spacing=12)
        self._folder_label = _label(self._folder or "(noch kein Ordner gewählt)", hexpand=True,
                                    selectable=True)
        choose = Gtk.Button(label="Ordner wählen …")
        choose.connect("clicked", self._choose_folder)
        grid.attach(Gtk.Label(label="Playlist-Ordner", xalign=1), 0, 0, 1, 1)
        grid.attach(self._folder_label, 1, 0, 1, 1)
        grid.attach(choose, 2, 0, 1, 1)

        self._mode = Gtk.DropDown.new_from_strings([label for _k, label in nd.PATH_MODES])
        keys = [k for k, _l in nd.PATH_MODES]
        mode = settings.get(nd.MODE_SETTING, "relative")
        self._mode.set_selected(keys.index(mode) if mode in keys else 0)
        self._mode.connect("notify::selected", lambda *_a: self._update_mode())
        grid.attach(Gtk.Label(label="Pfade", xalign=1), 0, 1, 1, 1)
        grid.attach(self._mode, 1, 1, 2, 1)

        self._from = Gtk.Entry(text=settings.get(nd.FROM_SETTING, "") or "", hexpand=True,
                               placeholder_text="z. B. /Volumes/Musik")
        self._to = Gtk.Entry(text=settings.get(nd.TO_SETTING, "") or "", hexpand=True,
                             placeholder_text="z. B. /music")
        self._from_label = Gtk.Label(label="hier", xalign=1)
        self._to_label = Gtk.Label(label="auf dem Server", xalign=1)
        grid.attach(self._from_label, 0, 2, 1, 1)
        grid.attach(self._from, 1, 2, 2, 1)
        grid.attach(self._to_label, 0, 3, 1, 1)
        grid.attach(self._to, 1, 3, 2, 1)
        box.append(grid)
        self._mode_note = _label()
        self._mode_note.add_css_class("dim-label")
        box.append(self._mode_note)

        self._status = _label(selectable=True)
        box.append(self._status)

        buttons = Gtk.Box(spacing=8, halign=Gtk.Align.END)
        close = Gtk.Button(label="Schließen")
        close.connect("clicked", lambda _b: self.close())
        self._start = Gtk.Button(label="Exportieren", css_classes=["suggested-action"])
        self._start.connect("clicked", self._on_start)
        buttons.append(close)
        buttons.append(self._start)
        box.append(buttons)
        self.set_child(box)
        self.connect("close-request", lambda _w: self._remember() or False)
        self._update_mode()
        self._refresh()

    # ---------- Zustand ----------
    def _mode_key(self):
        return nd.PATH_MODES[self._mode.get_selected()][0]

    def _update_mode(self):
        replace = self._mode_key() == "replace"
        for widget in (self._from, self._to, self._from_label, self._to_label):
            widget.set_visible(replace)
        self._mode_note.set_label(
            "Für Musik auf einem anderen Rechner: Pfade, die hier mit dem ersten Anfang beginnen, "
            "bekommen in der Playlist den zweiten (wie Navidrome den Ordner sieht)." if replace else
            "Der Playlist-Ordner muss im Musikordner von Navidrome liegen, im selben "
            "Verzeichnisbaum wie die Audiodateien (z. B. eine gemeinsame Freigabe).")

    def _entries(self):
        return nd.playlist_entries(self.sources, self._tree.checked, self.playlists_source,
                                   self.tracks_of_item)

    def _refresh(self):
        entries = self._entries()
        tracks = {t.id for _n, ts in entries for t in ts}
        self._count.set_label(f"{len(entries)} Playlist(s) mit {len(tracks)} Track(s)")
        self._start.set_sensitive(bool(entries) and bool(self._folder))

    def _remember(self):
        self.settings[nd.MARKS_SETTING] = self._tree.marks()
        self.settings[nd.FOLDER_SETTING] = self._folder
        self.settings[nd.MODE_SETTING] = self._mode_key()
        self.settings[nd.FROM_SETTING] = self._from.get_text().strip()
        self.settings[nd.TO_SETTING] = self._to.get_text().strip()
        self.schedule_save()

    def _choose_folder(self, _button):
        dialog = Gtk.FileDialog(title="Playlist-Ordner für Navidrome wählen")
        if self._folder and os.path.isdir(self._folder):
            dialog.set_initial_folder(Gio.File.new_for_path(self._folder))

        def done(dlg, result):
            try:
                folder = dlg.select_folder_finish(result)
            except Exception:                   # abgebrochen
                return
            if folder is not None and folder.get_path():
                self._folder = folder.get_path()
                self._folder_label.set_label(self._folder)
                self._refresh()

        dialog.select_folder(self, None, done)

    # ---------- Export ----------
    def _on_start(self, _button):
        self._remember()
        mapper = nd.make_path_mapper(self._folder, self._mode_key(), self._from.get_text().strip(),
                                     self._to.get_text().strip())
        try:
            report = nd.export(self._folder, self._entries(), mapper)
        except OSError as err:
            self._status.set_label(f"Fehler: {err}")
            return
        text = (f"{report['playlists']} Playlist(s) exportiert: {report['written']} geschrieben, "
                f"{report['unchanged']} unverändert")
        if report["removed"]:
            text += f", {report['removed']} nicht mehr ausgewählte entfernt"
        text += "."
        if report["skipped"]:
            reason = ("ohne Audiodatei oder außerhalb von „hier“" if self._mode_key() == "replace"
                      else "ohne Audiodatei oder auf einem anderen Laufwerk")
            n = report["skipped"]
            text += f" {n} {'Eintrag' if n == 1 else 'Einträge'} übersprungen ({reason})."
        self._status.set_label(text)
