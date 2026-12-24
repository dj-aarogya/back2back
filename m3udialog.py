"""Fenster „Playlists (M3U)“: angehakte Einträge als Playlist-Dateien in einen Ordner schreiben
(für Navidrome, Jellyfin, VLC, foobar2000 … ; Logik in m3uexport.py)."""
import os

import gi
gi.require_version("Gtk", "4.0")
from gi.repository import Gtk, Gio

import m3uexport as m3u
from checktree import CheckTree

OLD_KEYS = {m3u.FOLDER_SETTING: "navidrome_folder", m3u.MARKS_SETTING: "navidrome_marks"}


def _label(text="", **props):
    return Gtk.Label(label=text, xalign=0, wrap=True, **props)


class PlaylistExportWindow(Gtk.Window):
    def __init__(self, parent, sources, tracks_of_item, playlists_source, settings, schedule_save,
                 skip=None):
        super().__init__(title="Playlists exportieren (M3U)", transient_for=parent, modal=True)
        self.set_default_size(580, 680)
        self.sources, self.tracks_of_item = list(sources), tracks_of_item
        self.playlists_source = playlists_source
        self.settings, self.schedule_save = settings, schedule_save
        get = lambda key: settings.get(key) or settings.get(OLD_KEYS.get(key, ""))   # noqa: E731
        self._folder = get(m3u.FOLDER_SETTING) or ""
        self._tree = CheckTree(self.sources, get(m3u.MARKS_SETTING), on_change=self._refresh,
                               default=lambda source: source is playlists_source, skip=skip)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10,
                      margin_top=14, margin_bottom=14, margin_start=16, margin_end=16)
        intro = _label("Die angehakten Einträge werden als Playlist-Dateien (.m3u8) in einen Ordner "
                       "geschrieben. Aus „Ordner › Playlist“ wird „Ordner – Playlist“. Nicht mehr "
                       "angehakte Dateien von hier werden entfernt, andere Dateien bleiben.")
        intro.add_css_class("dim-label")
        box.append(intro)
        scroller = Gtk.ScrolledWindow(child=self._tree.widget(), vexpand=True, min_content_height=200,
                                      has_frame=True)
        box.append(scroller)
        self._count = _label()
        box.append(self._count)

        grid = Gtk.Grid(row_spacing=8, column_spacing=12)
        self._folder_label = _label(self._folder or "(noch kein Ordner gewählt)", hexpand=True,
                                    selectable=True)
        choose = Gtk.Button(label="Ordner wählen …")
        choose.connect("clicked", self._choose_folder)
        grid.attach(Gtk.Label(label="Zielordner", xalign=1), 0, 0, 1, 1)
        grid.attach(self._folder_label, 1, 0, 1, 1)
        grid.attach(choose, 2, 0, 1, 1)

        keys = [k for k, _l in m3u.PATH_MODES]
        self._mode = Gtk.DropDown.new_from_strings([label for _k, label in m3u.PATH_MODES])
        mode = settings.get(m3u.MODE_SETTING, "relative")
        self._mode.set_selected(keys.index(mode) if mode in keys else 0)
        self._mode.connect("notify::selected", lambda *_a: self._update_mode())
        grid.attach(Gtk.Label(label="Pfade", xalign=1), 0, 1, 1, 1)
        grid.attach(self._mode, 1, 1, 2, 1)
        base = settings.get("library_folder", "") or ""
        self._from = Gtk.Entry(text=settings.get(m3u.FROM_SETTING, "") or base, hexpand=True,
                               placeholder_text="z. B. /Volumes/Musik")
        self._to = Gtk.Entry(text=settings.get(m3u.TO_SETTING, "") or "", hexpand=True,
                             placeholder_text="z. B. /music")
        self._from_label = Gtk.Label(label="Anfang hier", xalign=1)
        self._to_label = Gtk.Label(label="wird zu", xalign=1)
        grid.attach(self._from_label, 0, 2, 1, 1)
        grid.attach(self._from, 1, 2, 2, 1)
        grid.attach(self._to_label, 0, 3, 1, 1)
        grid.attach(self._to, 1, 3, 2, 1)
        for entry in (self._from, self._to):
            entry.connect("changed", lambda *_a: self._refresh())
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
        self._start.connect("clicked", self._on_export)
        buttons.append(close)
        buttons.append(self._start)
        box.append(buttons)
        self.set_child(box)
        self.connect("close-request", lambda _w: self._remember() or False)
        self._update_mode()

    def _mode_key(self):
        return m3u.PATH_MODES[self._mode.get_selected()][0]

    def _update_mode(self):
        mode = self._mode_key()
        for widget in (self._from, self._to, self._from_label, self._to_label):
            widget.set_visible(mode == "replace")
        self._mode_note.set_label({
            "relative": "Pfade relativ zur Playlist-Datei: der Zielordner sollte im selben "
                        "Verzeichnisbaum wie die Musik liegen (für Navidrome: im Musikordner).",
            "absolute": "Pfade, wie sie auf diesem Rechner sind.",
            "replace": "Für Musik, die woanders anders heißt (z. B. auf einem Server): Pfade, die "
                       "hier mit dem ersten Anfang beginnen, bekommen in der Playlist den zweiten.",
        }[mode])
        self._refresh()

    def _entries(self):
        return m3u.playlist_entries(self.sources, self._tree.checked, self.playlists_source,
                                    self.tracks_of_item)

    def _refresh(self):
        entries = self._entries()
        tracks = {t.id for _n, ts in entries for t in ts}
        self._count.set_label(f"{len(entries)} Playlist(s) mit {len(tracks)} Track(s)")
        ready = bool(entries) and bool(self._folder)
        if self._mode_key() == "replace":
            ready = ready and bool(self._from.get_text().strip())
        self._start.set_sensitive(ready)

    def _remember(self):
        s = self.settings
        s[m3u.MARKS_SETTING] = self._tree.marks()
        s[m3u.FOLDER_SETTING] = self._folder
        s[m3u.MODE_SETTING] = self._mode_key()
        s[m3u.FROM_SETTING] = self._from.get_text().strip()
        s[m3u.TO_SETTING] = self._to.get_text().strip()
        self.schedule_save()

    def _choose_folder(self, _button):
        dialog = Gtk.FileDialog(title="Zielordner für die Playlists wählen")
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

    def _on_export(self, _button):
        self._remember()
        mode = self._mode_key()
        mapper = m3u.make_path_mapper(self._folder, mode, self._from.get_text().strip(),
                                      self._to.get_text().strip())
        try:
            report = m3u.export(self._folder, self._entries(), mapper)
        except OSError as err:
            self._status.set_label(f"Fehler: {err}")
            return
        text = (f"{report['playlists']} Playlist(s) exportiert: {report['written']} geschrieben, "
                f"{report['unchanged']} unverändert")
        if report["removed"]:
            text += f", {report['removed']} nicht mehr ausgewählte entfernt"
        text += "."
        if report["skipped"]:
            reason = {"replace": "ohne Audiodatei oder außerhalb von „Anfang hier“",
                      "relative": "ohne Audiodatei oder auf einem anderen Laufwerk"}.get(
                mode, "ohne Audiodatei")
            n = report["skipped"]
            text += f" {n} {'Eintrag' if n == 1 else 'Einträge'} übersprungen ({reason})."
        self._status.set_label(text)
