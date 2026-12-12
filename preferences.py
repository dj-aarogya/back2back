import os

import gi
gi.require_version("Gtk", "4.0")
from gi.repository import Gtk, GLib

from trackeditor import _wrap_dialog


class PreferencesWindow(Gtk.Window):
    """Einstellungen: Basis-Pfad der Mediathek-Ordnerstruktur und Kopieren beim Import.

    Beim Sichern wird on_apply({"library_folder": …, "copy_on_import": …}) aufgerufen.
    """

    def __init__(self, parent, settings, on_apply):
        super().__init__(title="Einstellungen", transient_for=parent, modal=True)
        self.set_default_size(620, -1)
        self._on_apply = on_apply

        self._folder = Gtk.Entry(hexpand=True, activates_default=True,
                                 text=settings.get("library_folder", "") or "",
                                 placeholder_text="z. B. /home/name/Musik")
        browse = Gtk.Button(label="…", tooltip_text="Ordner wählen")
        browse.connect("clicked", self._on_browse)
        folder_row = Gtk.Box(spacing=6)
        folder_row.append(self._folder)
        folder_row.append(browse)

        self._copy = Gtk.CheckButton(
            label="Beim Import Dateien in diese Ordnerstruktur kopieren",
            active=bool(settings.get("copy_on_import", False)))

        self._reorganize = Gtk.CheckButton(
            label="Dateien neu einsortieren, wenn sich Titel, Artist, Album, Album-Interpret, "
                  "Compilation oder Track-Nr. ändern",
            active=bool(settings.get("reorganize", True)))

        info = Gtk.Label(
            label="Basis-Pfad/Artist/Album/Track-Nr. - Titel.endung\n"
                  "Compilations: Basis-Pfad/Compilations/Album/Track-Nr. - Titel.endung\n"
                  "Als Artist gilt der Album-Interpret, sonst der Artist. „Track-Nr. - “ entfällt, "
                  "wenn keine Track-Nr. gesetzt ist. Die Originale bleiben unverändert; eine "
                  "cover.png neben der Quelle wird mitkopiert. Neu einsortiert werden nur Dateien "
                  "unter dem Basis-Pfad; der Eintrag „Datei neu einsortieren“ im Rechtsklick-Menü "
                  "der Tracks stößt das auch von Hand an.",
            xalign=0, wrap=True)
        info.add_css_class("dim-label")

        grid = Gtk.Grid(row_spacing=10, column_spacing=12, hexpand=True)
        grid.attach(Gtk.Label(label="Basis-Pfad", xalign=1), 0, 0, 1, 1)
        grid.attach(folder_row, 1, 0, 1, 1)
        grid.attach(self._copy, 1, 1, 1, 1)
        grid.attach(self._reorganize, 1, 2, 1, 1)
        grid.attach(info, 1, 3, 1, 1)

        _wrap_dialog(self, grid, self._on_ok)

    def _on_browse(self, _button):
        dialog = Gtk.FileDialog(title="Basis-Pfad wählen")

        def done(dlg, result):
            try:
                gfile = dlg.select_folder_finish(result)
            except GLib.Error:                  # abgebrochen
                return
            path = gfile.get_path()
            if path:
                self._folder.set_text(path)

        dialog.select_folder(self, None, done)

    def _on_ok(self):
        folder = os.path.expanduser(self._folder.get_text().strip())
        self._folder.remove_css_class("error")
        if self._copy.get_active() and not folder:
            self._folder.add_css_class("error")         # Kopieren braucht einen Basis-Pfad
            return
        self.close()
        self._on_apply({"library_folder": folder, "copy_on_import": self._copy.get_active(),
                        "reorganize": self._reorganize.get_active()})
