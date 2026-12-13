import os

import gi
gi.require_version("Gtk", "4.0")
from gi.repository import Gtk, Gio, GLib

import expert
import externalsync as ex
import keys
import mixxxdb
import netsync
import theme
import shortcuts
from deck import LOOP_SIZES
from models import COLOR_NAME_MAX, FORMATS, TRACK_COLORS
from trackeditor import _wrap_dialog

MODE_LABELS = ["Ignorieren", "Leere füllen", "Ersetzen"]
TABS = ("general", "sync", "network", "deck", "colors", "shortcuts")
DEFAULT_BACKUP_KEEP = 10
DEFAULT_MP3_MS = -50


def _loop_label(beats):
    return {0.125: "1/8", 0.25: "1/4", 0.5: "1/2"}.get(beats, f"{beats:g}")


def _note(text):
    label = Gtk.Label(label=text, xalign=0, wrap=True)
    label.add_css_class("dim-label")
    return label


def _page(*children):
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, margin_top=14, margin_bottom=14,
                  margin_start=14, margin_end=14)
    for child in children:
        box.append(child)
    return Gtk.ScrolledWindow(child=box, vexpand=True, min_content_height=420,
                              hscrollbar_policy=Gtk.PolicyType.NEVER)


def _heading(text):
    label = Gtk.Label(label=text, xalign=0, margin_top=6)
    label.add_css_class("heading")
    return label


class PreferencesWindow(Gtk.Window):
    """Einstellungen in Reitern: Allgemein, Abgleich, Deck, Farben, Tastenkürzel.

    Selten gebrauchte Optionen stecken zugeklappt in „Experteneinstellungen“ (siehe expert.py).

    Beim Sichern wird on_apply(values) mit allen Werten (Schlüssel der Einstellungen) aufgerufen.
    Die Kürzel gelten schon beim Ändern und werden bei Abbrechen zurückgesetzt.
    """

    def __init__(self, parent, settings, on_apply, manager=None, tab="general", backup_folder=""):
        super().__init__(title="Einstellungen", transient_for=parent, modal=True)
        self.set_default_size(760, 640)
        self._on_apply = on_apply
        self._manager = manager
        self._backup_folder = backup_folder
        self._saved = False
        self._shortcuts_before = manager.snapshot() if manager else None
        self.connect("close-request", self._on_close_request)
        self._expert = expert.ExpertGroup(settings.get(expert.KEY, False))

        pages = [self._general_page(settings), self._sync_page(settings), self._network_page(settings),
                 self._deck_page(settings), self._colors_page(settings)]
        labels = ["Allgemein", "Abgleich", "Netzwerk", "Deck", "Farben"]
        if manager is not None:
            pages.append(shortcuts.ShortcutPanel(manager))
            labels.append("Tastenkürzel")

        notebook = Gtk.Notebook()
        for page, text in zip(pages, labels):
            notebook.append_page(page, Gtk.Label(label=text))
        wanted = {"general": "Allgemein", "sync": "Abgleich", "network": "Netzwerk", "deck": "Deck",
                  "colors": "Farben",
                  "shortcuts": "Tastenkürzel"}.get(tab, "Allgemein")
        if wanted in labels:
            notebook.set_current_page(labels.index(wanted))
        _wrap_dialog(self, notebook, self._on_ok)

    # ---------- Reiter ----------
    def _general_page(self, settings):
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
                  "wenn keine Track-Nr. gesetzt ist; bei gesetzter Disc-Nr. heißt es „Disc-Track - “ "
                  "(z. B. 2-05 - Titel). Die Originale bleiben unverändert; eine "
                  "cover.png neben der Quelle wird mitkopiert. Automatisch neu einsortiert werden nur "
                  "Dateien unter dem Basis-Pfad; „Dateien im Basis-Pfad ordnen“ im Rechtsklick-Menü "
                  "der Tracks sortiert von Hand ein und kopiert Dateien von außerhalb hinein. Löschst du einen Track aus der Mediathek, "
                  "wird seine beim Import kopierte Datei in den Papierkorb gelegt; nur eingebundene "
                  "Dateien bleiben unberührt.",
            xalign=0, wrap=True)
        info.add_css_class("dim-label")

        grid = Gtk.Grid(row_spacing=10, column_spacing=12, hexpand=True)
        grid.attach(Gtk.Label(label="Basis-Pfad", xalign=1), 0, 0, 1, 1)
        grid.attach(folder_row, 1, 0, 1, 1)
        grid.attach(self._copy, 1, 1, 1, 1)
        grid.attach(self._reorganize, 1, 2, 1, 1)
        grid.attach(info, 1, 3, 1, 1)

        # Import
        format_keys = [key for key, _label in FORMATS]
        self._formats = Gtk.DropDown.new_from_strings([label for _key, label in FORMATS])
        current = settings.get("default_format", "file")
        self._formats.set_selected(format_keys.index(current) if current in format_keys
                                   else format_keys.index("file"))
        self._format_keys = format_keys
        self._save_covers = Gtk.CheckButton(
            label="Eingebettete Cover beim Import als cover.png neben die Datei speichern",
            active=bool(settings.get("save_covers", True)))
        import_grid = Gtk.Grid(row_spacing=8, column_spacing=12)
        import_grid.attach(Gtk.Label(label="Standardformat", xalign=1), 0, 0, 1, 1)
        import_grid.attach(self._formats, 1, 0, 1, 1)
        import_grid.attach(_note("gilt, wenn weder der Tag „Composer“ ein Format nennt noch "
                                 "eine Source geöffnet ist"), 2, 0, 1, 1)
        import_grid.attach(self._save_covers, 1, 1, 2, 1)

        # Sicherungen
        self._backup_keep = Gtk.SpinButton.new_with_range(1, 100, 1)
        self._backup_keep.set_value(float(settings.get("backup_keep", DEFAULT_BACKUP_KEEP)))
        open_backups = Gtk.Button(label="Sicherungsordner öffnen", sensitive=bool(self._backup_folder),
                                  halign=Gtk.Align.START)
        open_backups.connect("clicked", self._on_open_backups)
        backup_row = Gtk.Box(spacing=8)
        backup_row.append(Gtk.Label(label="Aufbewahrte Sicherungen"))
        backup_row.append(self._backup_keep)
        backup_expert = self._expert.section(
            backup_row, changed=lambda: self._backup_keep.get_value() != DEFAULT_BACKUP_KEEP)
        self._expert.watch(self._backup_keep, "value-changed")

        # Künstler-Ausnahmen (Import)
        self._exceptions = Gtk.TextView(wrap_mode=Gtk.WrapMode.NONE, monospace=True,
                                        top_margin=6, bottom_margin=6, left_margin=6, right_margin=6)
        self._exceptions.get_buffer().set_text("\n".join(
            str(x) for x in settings.get("artist_exceptions", []) if str(x).strip()))
        frame = Gtk.Frame(child=Gtk.ScrolledWindow(child=self._exceptions, min_content_height=120))
        import_expert = self._expert.section(
            Gtk.Label(label="Künstler-Ausnahmen", xalign=0),
            _note("Namen mit „&“, „/“ oder „and“, die beim Ableiten der Künstlerliste nicht geteilt "
                  "werden, einer pro Zeile (zusätzlich zu bereits vorgegebenen, z. B. Simon & Garfunkel)."),
            frame, changed=lambda: bool(self._exceptions_text().strip()))
        self._expert.watch(self._exceptions.get_buffer(), "changed")

        # Darstellung
        self._theme = Gtk.DropDown.new_from_strings([label for _key, label in theme.THEMES])
        current = settings.get("theme", theme.DEFAULT)
        self._theme.set_selected(theme.THEME_KEYS.index(current) if current in theme.THEME_KEYS else 0)
        self._key_format = Gtk.DropDown.new_from_strings([label for _key, label in keys.FORMATS])
        current = settings.get("key_format", keys.DEFAULT_FORMAT)
        self._key_format.set_selected(keys.FORMAT_KEYS.index(current)
                                      if current in keys.FORMAT_KEYS else 0)
        look_grid = Gtk.Grid(row_spacing=8, column_spacing=12)
        look_grid.attach(Gtk.Label(label="Erscheinungsbild", xalign=1), 0, 0, 1, 1)
        look_grid.attach(self._theme, 1, 0, 1, 1)
        look_grid.attach(Gtk.Label(label="Tonart anzeigen als", xalign=1), 0, 1, 1, 1)
        look_grid.attach(self._key_format, 1, 1, 1, 1)
        look_grid.attach(_note("gilt für Tabelle, Editor, Deck und USB-Export; gespeichert bleibt "
                               "die Tonart, wie sie kam (eine Eingabe im Editor wird umgerechnet)"),
                         2, 1, 1, 1)

        return _page(_heading("Darstellung"), look_grid, _heading("Mediathek-Ordner"), grid,
                     _heading("Import"), import_grid, import_expert, _heading("Sicherungen"),
                     _note("Vor jedem Abgleich wird die Datenbank in den Ordner backups/ kopiert."),
                     open_backups, backup_expert)

    def _sync_page(self, settings):
        modes = settings.get("sync_itunes_modes")
        modes = modes if isinstance(modes, dict) else {}
        self._mode_boxes = {}
        grid = Gtk.Grid(row_spacing=4, column_spacing=12)
        for row, (name, text, _t) in enumerate(ex.TAG_FIELDS):
            choice = Gtk.DropDown.new_from_strings(MODE_LABELS)
            mode = modes.get(name, ex.DEFAULT_MODES.get(name, "fill"))
            choice.set_selected(ex.MODES.index(mode) if mode in ex.MODES else 1)
            grid.attach(Gtk.Label(label=text, xalign=0, hexpand=True), 0, row, 1, 1)
            grid.attach(choice, 1, row, 1, 1)
            self._mode_boxes[name] = choice
        self._it_added = Gtk.CheckButton(label="Hinzufügedatum aus iTunes übernehmen, wenn es früher ist",
                                         active=bool(settings.get("sync_itunes_added", True)))
        self._it_playlists = Gtk.CheckButton(label="Übrige Playlists in den Ordner „iTunes-Import“ übernehmen und aktualisieren",
                                             active=bool(settings.get("sync_itunes_playlists", True)))

        rb_modes = settings.get("sync_rekordbox_modes")
        rb_modes = rb_modes if isinstance(rb_modes, dict) else {}
        self._rb_mode_boxes = {}
        rb_grid = Gtk.Grid(row_spacing=4, column_spacing=12)
        for row, (name, text, _t) in enumerate(ex.REKORDBOX_FIELDS):
            choice = Gtk.DropDown.new_from_strings(MODE_LABELS)
            mode = rb_modes.get(name, ex.REKORDBOX_DEFAULT_MODES.get(name, "fill"))
            choice.set_selected(ex.MODES.index(mode) if mode in ex.MODES else 1)
            rb_grid.attach(Gtk.Label(label=text, xalign=0, hexpand=True), 0, row, 1, 1)
            rb_grid.attach(choice, 1, row, 1, 1)
            self._rb_mode_boxes[name] = choice

        rb = settings.get("sync_rekordbox")
        rb = rb if isinstance(rb, dict) else {}
        self._rb = {}
        rb_boxes = []
        for name, text, default in (
                ("added", "Hinzufügedatum aus Rekordbox übernehmen, wenn es früher ist", True),
                ("playlists", "Playlists in den Ordner „Rekordbox-Import“ übernehmen und aktualisieren", False),
                ("bpm", "BPM (Rekordbox gewinnt)", True), ("key", "Tonart (Rekordbox gewinnt)", True),
                ("grid", "Beatgrid", True), ("cues", "Hot Cues, Memory-Cues und Loops", True),
                ("replace", "Vorhandene Raster und Cues ersetzen", False)):
            self._rb[name] = Gtk.CheckButton(label=text, active=bool(rb.get(name, default)))
            rb_boxes.append(self._rb[name])
        self._mp3_ms = Gtk.SpinButton.new_with_range(-500, 500, 1)
        self._mp3_ms.set_value(float(settings.get("rekordbox_mp3_ms", DEFAULT_MP3_MS)))
        ms_row = Gtk.Box(spacing=8)
        ms_row.append(Gtk.Label(label="Zeitkorrektur für MP3-Dateien (ms)"))
        ms_row.append(self._mp3_ms)

        return _page(
            _note("Vorgaben für den Abgleich-Dialog; dort lässt sich jeder Wert noch ändern."),
            _heading("Rekordbox"), *rb_boxes,
            self._modes_expert(rb_grid, self._rb_mode_boxes, ex.REKORDBOX_DEFAULT_MODES, "Rekordbox",
                               ms_row, lambda: self._mp3_ms.get_value() != DEFAULT_MP3_MS),
            _heading("iTunes"), self._it_added, self._it_playlists,
            self._modes_expert(grid, self._mode_boxes, ex.DEFAULT_MODES, "iTunes"),
            _heading("Mixxx"), *self._mixxx_rows(settings))

    def _mixxx_rows(self, settings):
        """Ort der Mixxx-Datenbank; leer = an den üblichen Orten suchen."""
        found = mixxxdb.find_db()
        self._mixxx_db = Gtk.Entry(hexpand=True, text=settings.get("mixxx_db", "") or "",
                                   placeholder_text=found or "mixxxdb.sqlite")
        browse = Gtk.Button(label="…", tooltip_text="mixxxdb.sqlite wählen")
        browse.connect("clicked", self._on_browse_mixxx)
        row = Gtk.Box(spacing=6)
        row.append(Gtk.Label(label="Datenbank"))
        row.append(self._mixxx_db)
        row.append(browse)
        note = (f"Leer lassen, um sie automatisch zu finden (gefunden: {found})." if found else
                "Leer lassen, um sie an den üblichen Orten zu suchen (z. B. ~/.mixxx/mixxxdb.sqlite, "
                "unter Windows %LOCALAPPDATA%\\Mixxx\\mixxxdb.sqlite).")
        return [row, _note(note + " Mixxx muss beim Abgleich geschlossen sein.")]

    def _on_browse_mixxx(self, _button):
        dialog = Gtk.FileDialog(title="Mixxx-Datenbank (mixxxdb.sqlite) wählen")

        def done(dlg, result):
            try:
                gfile = dlg.open_finish(result)
            except GLib.Error:
                return
            if gfile.get_path():
                self._mixxx_db.set_text(gfile.get_path())

        dialog.open(self, None, done)

    def _modes_expert(self, grid, boxes, defaults, source, extra=None, extra_changed=None):
        """Ein Bereich „Experteneinstellungen“ je Quelle: Feld-Tabelle (Ignorieren / Leere füllen /
        Ersetzen) mit Erklärung, dazu extra (z. B. die MP3-Korrektur)."""
        section = self._expert.section(
            _note(f"Was bei Abweichungen zwischen {source} und der Mediathek geschehen soll: "
                  f"„Leere füllen“ übernimmt nur, wo die Mediathek nichts hat, „Ersetzen“ übernimmt "
                  f"immer (auch leere Werte), „Ignorieren“ lässt das Feld aus."),
            grid, *([extra] if extra is not None else []),
            changed=lambda: any(ex.MODES[c.get_selected()] != defaults.get(n, "fill")
                                for n, c in boxes.items()) or bool(extra_changed and extra_changed()))
        for choice in boxes.values():
            self._expert.watch(choice, "notify::selected")
        if extra is not None:
            self._expert.watch(self._mp3_ms, "value-changed")
        return section

    def _network_page(self, settings):
        """Abgleich mehrerer Geräte über einen Ordner im Netzwerk (siehe netsync.py)."""
        self._net_folder = Gtk.Entry(hexpand=True, text=settings.get("net_folder", "") or "",
                                     placeholder_text="z. B. /mnt/nas/Back2Back oder \\\\nas\\Back2Back")
        self._net_audio = Gtk.Entry(hexpand=True, text=settings.get("net_audio", "") or "",
                                    placeholder_text="leer = Unterordner „Musik“ im Austauschordner")
        self._net_device = Gtk.Entry(hexpand=True, text=settings.get("net_device", "") or "",
                                     placeholder_text=netsync.device_name({}))
        grid = Gtk.Grid(row_spacing=8, column_spacing=12)
        for row, (text, entry) in enumerate((("Austauschordner", self._net_folder),
                                             ("Audio-Ordner im Netzwerk", self._net_audio),
                                             ("Name dieses Geräts", self._net_device))):
            grid.attach(Gtk.Label(label=text, xalign=1), 0, row, 1, 1)
            grid.attach(entry, 1, row, 1, 1)
            if entry is not self._net_device:
                browse = Gtk.Button(label="…", tooltip_text="Ordner wählen")
                browse.connect("clicked", self._on_browse_entry, entry)
                grid.attach(browse, 2, row, 1, 1)
        return _page(
            _heading("Mehrere Geräte abgleichen"),
            _note("Jedes Gerät behält seine eigene Mediathek und eigene Kopien der Audiodateien. "
                  "„Abgleich → Im Netzwerk abgleichen …“ tauscht über den Austauschordner Tracks, "
                  "Cues, Raster, Playlists und die gemeinsamen Einstellungen aus (Fenster, Pfade und "
                  "Lautstärke bleiben je Gerät) und kopiert auf Wunsch fehlende oder neuere "
                  "Audiodateien zwischen dem Basis-Pfad (Reiter „Allgemein“) und dem Audio-Ordner im "
                  "Netzwerk."),
            grid,
            _note("Der Austauschordner kann eine eingehängte Freigabe (SMB/NFS), unter Windows ein "
                  "Laufwerksbuchstabe oder \\\\Server\\Freigabe sein, oder ein Syncthing-/Nextcloud-Ordner. "
                  "Es gleicht immer nur ein Gerät zur selben Zeit ab."))

    def _on_browse_entry(self, _button, entry):
        dialog = Gtk.FileDialog(title="Ordner wählen")

        def done(dlg, result):
            try:
                gfile = dlg.select_folder_finish(result)
            except GLib.Error:
                return
            if gfile.get_path():
                entry.set_text(gfile.get_path())

        dialog.select_folder(self, None, done)

    def _deck_page(self, settings):
        self._snap = Gtk.CheckButton(label="Cues und Loops beim Start auf den Beat einrasten",
                                     active=bool(settings.get("deck_snap", True)))
        self._loop_sizes = Gtk.DropDown.new_from_strings([_loop_label(b) for b in LOOP_SIZES])
        beats = settings.get("deck_loop_beats", 4)
        try:
            beats = float(beats)
        except (TypeError, ValueError):
            beats = 4.0
        self._loop_sizes.set_selected(min(range(len(LOOP_SIZES)), key=lambda i: abs(LOOP_SIZES[i] - beats)))
        row = Gtk.Box(spacing=8)
        row.append(Gtk.Label(label="Länge der Auto-Loop beim Start (Beats)"))
        row.append(self._loop_sizes)
        self._analyze_key = Gtk.CheckButton(
            label="„Analysieren“ bestimmt auch die Tonart, wenn ein Track noch keine hat",
            active=bool(settings.get("deck_analyze_key", True)))
        return _page(self._snap, row, self._analyze_key,
                     _note("„Tonart analysieren“ im Deck ersetzt eine vorhandene Tonart immer."))

    def _colors_page(self, settings):
        """Eigene Namen für die Farbmarkierungen; leer = Standardname."""
        names = settings.get("color_names")
        names = names if isinstance(names, dict) else {}
        self._color_entries = {}
        grid = Gtk.Grid(row_spacing=6, column_spacing=12)
        for row, (key, label, value) in enumerate(c for c in TRACK_COLORS if c[0]):
            dot = Gtk.Label(use_markup=True)
            dot.set_markup(f'<span foreground="{value}" size="large">●</span>')
            entry = Gtk.Entry(hexpand=True, max_length=COLOR_NAME_MAX, placeholder_text=label,
                              text=str(names.get(key) or ""), activates_default=True)
            grid.attach(dot, 0, row, 1, 1)
            grid.attach(Gtk.Label(label=label, xalign=0), 1, row, 1, 1)
            grid.attach(entry, 2, row, 1, 1)
            self._color_entries[key] = entry
        return _page(
            _heading("Namen der Farbmarkierungen"),
            _note("Eigene Namen erscheinen in der Tabelle, im Kontextmenü und im Bearbeiten-Dialog und "
                  "werden beim Stick-Export in die Farbtabelle geschrieben. Ein leeres Feld steht für den "
                  "Standardnamen."),
            grid)

    def _exceptions_text(self):
        buffer = self._exceptions.get_buffer()
        return buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), False)

    # ---------- Aktionen ----------
    def _on_close_request(self, _window):
        if not self._saved and self._manager is not None:      # Abbrechen: Kürzel zurücksetzen
            self._manager.restore(self._shortcuts_before)
        return False

    def _on_open_backups(self, _button):
        if self._backup_folder and os.path.isdir(self._backup_folder):
            Gtk.FileLauncher.new(Gio.File.new_for_path(self._backup_folder)).launch(self, None, lambda *_a: None)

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
        text = self._exceptions_text()
        self._saved = True
        self.close()
        self._on_apply({
            "theme": theme.THEME_KEYS[self._theme.get_selected()],
            "key_format": keys.FORMAT_KEYS[self._key_format.get_selected()],
            "library_folder": folder, "copy_on_import": self._copy.get_active(),
            "reorganize": self._reorganize.get_active(),
            "default_format": self._format_keys[self._formats.get_selected()],
            "save_covers": self._save_covers.get_active(),
            "backup_keep": int(self._backup_keep.get_value()),
            "sync_itunes_modes": {n: ex.MODES[c.get_selected()] for n, c in self._mode_boxes.items()},
            "sync_itunes_added": self._it_added.get_active(),
            "sync_itunes_playlists": self._it_playlists.get_active(),
            "sync_rekordbox": {n: c.get_active() for n, c in self._rb.items()},
            "sync_rekordbox_modes": {n: ex.MODES[c.get_selected()] for n, c in self._rb_mode_boxes.items()},
            "rekordbox_mp3_ms": self._mp3_ms.get_value(),
            "mixxx_db": os.path.expanduser(self._mixxx_db.get_text().strip()),
            "net_folder": os.path.expanduser(self._net_folder.get_text().strip()),
            "net_audio": os.path.expanduser(self._net_audio.get_text().strip()),
            "net_device": self._net_device.get_text().strip(),
            "color_names": {key: entry.get_text().strip()
                            for key, entry in self._color_entries.items() if entry.get_text().strip()},
            "deck_snap": self._snap.get_active(),
            "deck_analyze_key": self._analyze_key.get_active(),
            "deck_loop_beats": LOOP_SIZES[self._loop_sizes.get_selected()],
            "artist_exceptions": [line.strip() for line in text.splitlines() if line.strip()],
            expert.KEY: self._expert.expanded,
        })
