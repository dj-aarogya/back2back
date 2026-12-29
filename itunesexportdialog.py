"""Fenster „Playlists exportieren (iTunes-XML)“: angehakte Einträge samt Ordnern in eine Datei, die zum Beispiel Mixxx
als iTunes-Mediathek anzeigt (Logik in itunesexport.py; geschrieben wird über write() aus main.py)."""
import os

import gi
gi.require_version("Gtk", "4.0")
from gi.repository import Gtk, Gio

import itunesexport as ie
from checktree import CheckTree


def _label(text="", **props):
    return Gtk.Label(label=text, xalign=0, wrap=True, **props)


def selection(sources, settings, playlists_source, on_change=None):
    """Die gemerkte Auswahl als CheckTree (anfangs nur „Playlists“ angehakt)."""
    return CheckTree(sources, settings.get(ie.MARKS_SETTING), on_change=on_change,
                     default=lambda source: source is playlists_source)


class ItunesExportWindow(Gtk.Window):
    """write(Baum, fertig): schreibt im Hintergrund, danach fertig(Bericht, Fehler) im Hauptthread; False, wenn
    gerade schon geschrieben wird."""

    def __init__(self, parent, sources, tracks_of_item, playlists_source, settings, schedule_save, write):
        super().__init__(title="Playlists exportieren (iTunes-XML)", transient_for=parent, modal=True)
        self.set_default_size(580, 680)
        self.sources, self.tracks_of_item, self.playlists_source = list(sources), tracks_of_item, playlists_source
        self.settings, self.schedule_save, self._write = settings, schedule_save, write
        self._folder = settings.get(ie.FOLDER_SETTING) or ""
        self._running = False
        self._tree = selection(self.sources, settings, playlists_source, on_change=self._refresh)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10,
                      margin_top=14, margin_bottom=14, margin_start=16, margin_end=16)
        intro = _label("Schreibt die angehakten Listen samt Ordnern in eine Datei im Format von iTunes. In Mixxx: "
                       "Rechtsklick auf „iTunes“ → „Bibliothek auswählen …“ und die Datei wählen. Mixxx liest die Datei einmal "
                       "je Programmstart.")
        intro.add_css_class("dim-label")
        box.append(intro)
        box.append(Gtk.ScrolledWindow(child=self._tree.widget(), vexpand=True, min_content_height=200, has_frame=True))
        self._count = _label()
        box.append(self._count)

        row = Gtk.Box(spacing=12)
        row.append(Gtk.Label(label="Zielordner"))
        self._folder_label = _label(self._folder or "(noch kein Ordner gewählt)", hexpand=True, selectable=True)
        row.append(self._folder_label)
        choose = Gtk.Button(label="Ordner wählen …", valign=Gtk.Align.CENTER)
        choose.connect("clicked", self._choose_folder)
        row.append(choose)
        box.append(row)
        self._auto = Gtk.CheckButton(label="Nach Änderungen automatisch aktualisieren",
                                     active=bool(settings.get(ie.AUTO_SETTING, False)))
        box.append(self._auto)
        note = _label("Die BPM stehen nicht in der Datei, weil das Format sie nur gerundet kennt. Neue Tracks am besten zuerst "
                      "mit Mixxx abgleichen, dann haben sie dort schon Tempo, Beatgrid und Cues.")
        note.add_css_class("dim-label")
        box.append(note)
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
        self._refresh()

    def _nodes(self):
        return ie.nodes(self.sources, self._tree.checked, self.playlists_source, self.tracks_of_item)

    def _refresh(self):
        lists = list(ie.playlists(self._nodes()))
        tracks = {t.id for node in lists for t in node.tracks}
        self._count.set_label(f"{len(lists)} Playlist(s) mit {len(tracks)} Track(s)")
        self._start.set_sensitive(bool(lists) and bool(self._folder) and not self._running)

    def _remember(self):
        self.settings[ie.MARKS_SETTING] = self._tree.marks()
        self.settings[ie.FOLDER_SETTING] = self._folder
        self.settings[ie.AUTO_SETTING] = self._auto.get_active()
        self.schedule_save()

    def set_folder(self, folder):
        self._folder = folder
        self._folder_label.set_label(folder)
        self._refresh()

    def _choose_folder(self, _button):
        dialog = Gtk.FileDialog(title="Zielordner für die iTunes-XML wählen")
        if self._folder and os.path.isdir(self._folder):
            dialog.set_initial_folder(Gio.File.new_for_path(self._folder))

        def done(dlg, result):
            try:
                folder = dlg.select_folder_finish(result)
            except Exception:                   # abgebrochen
                return
            if folder is not None and folder.get_path():
                self.set_folder(folder.get_path())

        dialog.select_folder(self, None, done)

    def _on_export(self, _button):
        self._remember()
        self._running = bool(self._write(self._nodes(), self._done))
        self._status.set_label("Schreibe …" if self._running else "Die Datei wird gerade aktualisiert, bitte gleich noch einmal.")
        self._refresh()

    def _done(self, report, error):
        self._running = False
        self._refresh()
        if error is not None:
            self._status.set_label(f"Fehler: {error}")
            return
        text = f"{report['playlists']} Playlist(s) mit {report['tracks']} Track(s) in „{report['path']}“"
        text += " geschrieben." if report["changed"] else " sind schon auf dem neuesten Stand."
        if report["missing"]:
            n = report["missing"]
            text += f" {n} {'Track' if n == 1 else 'Tracks'} ohne Audiodatei übersprungen."
        self._status.set_label(text)
