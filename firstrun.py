"""Einrichtung beim ersten Start: Medium, genutzte Programme mit ihren Dateien, Hauptquelle, erster Abgleich.

Was der Nutzer nicht braucht, wird ausgeblendet (Menüeinträge, Seiten der Einstellungen, Zeilen
der Pfad-Übersicht). In den Einstellungen (Anzeige → Experteneinstellungen) lassen sich einzelne
Teile wieder einblenden; der Assistent kann dort auch erneut gestartet werden.

Einstellungen:
    "used_parts"  Liste der genutzten Teile (PARTS); fehlt sie, gilt alles als genutzt
                  (so ändert sich für bestehende Mediatheken nichts)
    "medium"      "vinyl", "digital" oder "both"
    "setup_done"  der Assistent wurde gezeigt (auch wenn er übersprungen wurde)
"""
import os

import gi
gi.require_version("Gtk", "4.0")
from gi.repository import GLib, GObject, Gtk

import fieldsources

SETTING = "used_parts"
MEDIUM_SETTING = "medium"
DONE_SETTING = "setup_done"

# (Schlüssel, Titel, Erklärung); der Schlüssel ist zugleich die Seite in den Einstellungen,
# soweit es eine gibt
GROUPS = (
    ("DJ-Programme", (
        ("mixxx", "Mixxx", "Tracks, Cues und Playlists mit Mixxx abgleichen"),
        ("rekordbox", "Rekordbox", "Abgleich über die rekordbox.xml"),
        ("traktor", "Traktor", "Abgleich über die collection.nml"),
        ("itunes", "iTunes / Musik", "Bewertungen und Playlists aus der iTunes-Mediathek"))),
    ("Dienste", (
        ("tidal", "Tidal", "Favoriten und Playlists, Wunschliste"),
        ("navidrome", "Navidrome", "eigener Musikserver (Subsonic)"))),
    ("Import, Ausgabe und mehr", (
        ("purchases", "Import-Ordner", "Käufe und eigene Aufnahmen aus einem Ordner übernehmen"),
        ("usb", "USB-Stick für Pioneer-CDJs", "Export im Rekordbox-Format"),
        ("labels", "Etiketten drucken", "Aufkleber für Platten und Hüllen"),
        ("network", "Mehrere Rechner", "Mediathek im Netzwerk abgleichen"))),
)
PARTS = [key for _group, items in GROUPS for key, _title, _text in items]
PART_TITLES = {key: title for _group, items in GROUPS for key, title, _text in items}
VINYL_PARTS = ("labels", "purchases")          # sinnvoll, wenn Platten im Spiel sind

MEDIA = (("vinyl", "Hauptsächlich Vinyl"), ("digital", "Hauptsächlich digital (Dateien)"),
         ("both", "Beides"))
# Sources der Seitenleiste, die je Medium zunächst ausgeblendet werden (wieder einblenden:
# Einstellungen → Anzeige → Seitenleiste)
HIDDEN_BY_MEDIUM = {"vinyl": ["cd", "cassette"], "digital": ["vinyl", "cd", "cassette", "inventory", "gone"],
                    "both": []}
FORMAT_BY_MEDIUM = {"vinyl": "vinyl", "digital": "file", "both": "file"}


# Zeilen unter den Programmen: (Programmteil, Einstellung, Beschriftung, "file"/"folder", Suche)
PATH_ROWS = (
    ("mixxx", "mixxx_db", "Mixxx-Datenbank", "file", "mixxx"),
    ("rekordbox", "rekordbox_xml", "rekordbox.xml", "file", None),
    ("traktor", "traktor_nml", "Traktor collection.nml", "file", "traktor"),
    ("itunes", "itunes_xml", "iTunes-Mediathek (XML)", "file", "itunes"),
    ("purchases", "import_folder", "Import-Ordner", "folder", None),
    ("network", "net_folder", "Austauschordner im Netzwerk", "folder", None),
)
# „Beim Start abgleichen“ je Programm: (Einstellung, Wert an, Wert aus, Beschriftung)
AUTO_ROWS = {
    "mixxx": ("mixxx_autosync", True, False, "Beim Start mit Mixxx abgleichen"),
    "rekordbox": ("rekordbox_auto", "ask", "off", "Beim Start auf eine neuere rekordbox.xml prüfen"),
    "traktor": ("traktor_auto", "ask", "off", "Beim Start auf eine neuere collection.nml prüfen"),
    "itunes": ("itunes_auto", "ask", "off", "Beim Start auf eine neuere iTunes-Mediathek prüfen"),
    "purchases": ("purchase_auto", True, False, "Neues im Import-Ordner beim Start übernehmen"),
}
AUTO_DEFAULT_ON = {"rekordbox": True}           # wie bisher: rekordbox prüft standardmäßig
# Reihenfolge auf der letzten Seite
FIRST_SYNC = ("mixxx", "rekordbox", "traktor", "itunes", "tidal", "navidrome", "purchases")
# Programme, die Titel, Genre usw. liefern: sind mehrere genutzt, fragt der Assistent nach dem Vorrang
MAIN_SOURCES = ("mixxx", "rekordbox", "traktor", "itunes")
SERVICES = (("tidal", "Tidal"), ("navidrome", "Navidrome"))     # Anmeldung in den Einstellungen


def find_path(kind):
    """Datei am üblichen Ort oder ""."""
    try:
        if kind == "mixxx":
            import mixxxdb
            return mixxxdb.find_db() or ""
        if kind == "traktor":
            import traktorsync
            return traktorsync.find_nml("") or ""
        if kind == "itunes":
            for name in ("Music/iTunes/iTunes Music Library.xml", "Music/iTunes/iTunes Library.xml",
                         "Musik/iTunes/iTunes Music Library.xml"):
                path = os.path.join(os.path.expanduser("~"), name)
                if os.path.isfile(path):
                    return path
    except Exception:
        pass
    return ""


def setting_value(settings, key):
    value = settings.get(key)
    return value if isinstance(value, str) else ""


def path_values(entries):
    """Einstellungen aus den Pfad-Zeilen: entries [(Einstellung, Text)]."""
    return {key: os.path.expanduser(text.strip()) for key, text in entries}


def used(settings, part):
    """Wird der Teil genutzt? (ohne Einstellung: ja)"""
    parts = settings.get(SETTING)
    if not isinstance(parts, list) or part in parts:
        return True
    return part == "purchases" and "recordings" in parts        # frühere Fassungen: eigener Teil für Aufnahmen


def default_parts(medium, detected=()):
    """Vorauswahl: gefundene Programme, bei Platten Etiketten und Aufnahmen."""
    parts = set(detected)
    if medium in ("vinyl", "both"):
        parts.update(VINYL_PARTS)
    return [p for p in PARTS if p in parts]


def main_source(settings):
    """Das Programm mit Vorrang bei allem, was es liefert (OURS = keines); None = je Feld verschieden."""
    table = fieldsources.load(settings)[0]
    return next((source for source in (fieldsources.OURS, *MAIN_SOURCES) if fieldsources.only(source) == table), None)


def values(medium, parts, key_format=None, settings=None):
    """Die Einstellungen, die der Assistent setzt. Standardformat und ausgeblendete Bereiche folgen dem Medium nur,
    wenn es neu gewählt ist oder noch nichts davon feststeht; sonst bleibt die eigene Auswahl (settings)."""
    settings = settings or {}
    result = {MEDIUM_SETTING: medium, SETTING: [p for p in PARTS if p in parts], DONE_SETTING: True}
    known = any(key in settings for key in (MEDIUM_SETTING, "default_format", "hidden_sources"))
    if not known or medium != settings.get(MEDIUM_SETTING, "both"):
        result["default_format"] = FORMAT_BY_MEDIUM.get(medium, "file")
        result["hidden_sources"] = list(HIDDEN_BY_MEDIUM.get(medium, []))
    if key_format:
        result["key_format"] = key_format
    return result


def should_run(settings, track_count):
    """Beim allerersten Start: noch nie gezeigt und die Mediathek ist leer."""
    return not settings.get(DONE_SETTING) and SETTING not in settings and track_count == 0


def detect():
    """Programme, deren Datenbank am üblichen Ort liegt."""
    found = []
    try:
        import mixxxdb
        if mixxxdb.find_db():
            found.append("mixxx")
    except Exception:
        pass
    try:
        import traktorsync
        if traktorsync.find_nml(""):
            found.append("traktor")
    except Exception:
        pass
    if find_path("itunes"):
        found.append("itunes")
    return found


class SetupWindow(Gtk.Window):
    """Startseite (neu einrichten, Einstellungen aus einer Datei, ohne Einrichtung), dann drei Schritte: Medium und
    Mediathek, Programme mit ihren Dateien und der Hauptquelle, Liste für den ersten Abgleich.

    on_done(values) bekommt die neuen Einstellungen; beim Überspringen nur {DONE_SETTING: True}."""

    def __init__(self, parent, settings, on_done, detected=None, start_sync=None, open_settings=None,
                 service_ready=None, take_file=None):
        """start_sync(teil): nach dem Sichern gleich den ersten Abgleich starten (Knöpfe am Ende).
        open_settings(fenster, seite, danach): Einstellungen über dem Assistenten öffnen; danach()
        nach dem Sichern dort. service_ready(teil): Tidal bzw. Navidrome ist eingerichtet.
        take_file(gruppen, gewählte): Einstellungen aus einer Datei übernehmen (settingsfile.plan),
        gibt einen Fehlertext zurück oder None."""
        super().__init__(title="Einrichtung", transient_for=parent, modal=True, default_width=660,
                         default_height=640)
        self._on_done = on_done
        self._settings = settings
        self._start_sync = start_sync
        self._synced = set()                    # Abgleich schon vom Assistenten aus geöffnet
        self._open_settings = open_settings
        self._service_ready = service_ready or (lambda _part: False)
        self._take_file = take_file
        self._finished = False
        self._detected = detect() if detected is None else list(detected)
        self._touched = False                  # Programme von Hand geändert: Medium ändert sie nicht mehr
        self._loading = False                  # _load füllt die Felder
        self._wish = self._source = None       # Hauptquelle, gewünscht und möglich; None = je Feld verschieden
        self._source_keys = []

        self._stack = Gtk.Stack(vexpand=True, transition_type=Gtk.StackTransitionType.SLIDE_LEFT_RIGHT)
        self._stack.add_named(self._start_page(), "start")
        self._stack.add_named(self._medium_page(), "medium")
        self._stack.add_named(self._parts_page(), "parts")
        self._stack.add_named(self._last_page(), "summary")
        self._steps = ["start", "medium", "parts", "summary"]

        self._step = Gtk.Label(hexpand=True)
        self._step.add_css_class("dim-label")
        self._back = Gtk.Button(label="Zurück")
        self._back.connect("clicked", lambda _b: self._go(-1))
        self._next = Gtk.Button(label="Weiter", css_classes=["suggested-action"])
        self._next.connect("clicked", lambda _b: self._go(1))
        skip = Gtk.Button(label="Überspringen", tooltip_text="Assistent schließen, ohne diese Seiten zu übernehmen. "
                                                             "Später: Hilfe → Einrichtungs-Assistent")
        skip.connect("clicked", lambda _b: self._finish(skip=True))
        buttons = Gtk.Box(spacing=8, margin_top=8, margin_bottom=12, margin_start=12, margin_end=12)
        for widget in (skip, self._step, self._back, self._next):
            buttons.append(widget)
        self._bar = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self._bar.append(Gtk.Separator())
        self._bar.append(buttons)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.append(self._stack)
        box.append(self._bar)
        self.set_child(box)
        self.connect("close-request", lambda _w: self._finish(skip=True) or False)
        self._load()
        self._update_buttons()

    # ---------- Seiten ----------
    @staticmethod
    def _page(title, *children):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, margin_top=18, margin_bottom=12,
                      margin_start=24, margin_end=24)
        heading = Gtk.Label(xalign=0)
        heading.set_markup(f"<big><b>{title}</b></big>")
        box.append(heading)
        for child in children:
            box.append(child)
        return Gtk.ScrolledWindow(child=box, hscrollbar_policy=Gtk.PolicyType.NEVER)

    @staticmethod
    def _dim(text=""):
        label = Gtk.Label(label=text, xalign=0, wrap=True)
        label.add_css_class("dim-label")
        return label

    @staticmethod
    def _bold(text):
        label = Gtk.Label(xalign=0, margin_top=8)
        label.set_markup(f"<b>{text}</b>")
        return label

    def _start_page(self):
        again = bool(self._settings.get(DONE_SETTING))
        intro = Gtk.Label(xalign=0, wrap=True, label=(
            "Ein paar Fragen, damit Back2Back nur zeigt, was du brauchst. Alles lässt sich später in den "
            "Einstellungen ändern."))
        self._error = Gtk.Label(xalign=0, wrap=True, visible=False)
        self._error.add_css_class("error")
        self.choices = {}
        children = [intro]
        for key, title, text, action in (
                ("new", "Einrichtung durchgehen" if again else "Neu einrichten",
                 "Medium, Mediathek, Programme und erster Abgleich", lambda: self._go(1)),
                ("file", "Einstellungen aus einer Datei …",
                 "Zuvor exportierte Einstellungen übernehmen und fertig, oder vorher prüfen", self._choose_file),
                ("skip", "Nichts ändern" if again else "Ohne Einrichtung starten",
                 "Alles bleibt, wie es ist" if again else
                 "Alles ist eingeblendet; die Einrichtung geht später über Hilfe → Einrichtungs-Assistent",
                 lambda: self._finish(skip=True))):
            if key == "file" and self._take_file is None:
                continue
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, margin_top=8, margin_bottom=8,
                          margin_start=6, margin_end=6)
            box.append(Gtk.Label(label=title, xalign=0, css_classes=["heading"]))
            small = Gtk.Label(label=text, xalign=0, wrap=True)
            if key != "new":
                small.add_css_class("dim-label")
            box.append(small)
            button = Gtk.Button(child=box, css_classes=["suggested-action"] if key == "new" else [])
            button.connect("clicked", lambda _b, action=action: action())
            self.choices[key] = button
            children.append(button)
        return self._page("Einrichtung" if again else "Willkommen bei Back2Back!", *children, self._error)

    def _medium_page(self):
        import keys
        self._media = {}
        group = None
        media_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_start=6)
        for key, label in MEDIA:
            check = Gtk.CheckButton(label=label, group=group)
            group = group or check
            check.connect("toggled", self._on_medium)
            self._media[key] = check
            media_box.append(check)
        self._managed = Gtk.CheckButton(label="Dateien beim Import in einen eigenen Ordner kopieren und dort "
                                              "nach Artist und Album ordnen", margin_start=6)
        self._library = Gtk.Entry(hexpand=True, placeholder_text="z. B. ~/Musik/Back2Back")
        library_row = self._path_row(self._library, "folder")
        library_row.set_margin_start(30)
        self._managed.bind_property("active", library_row, "visible", GObject.BindingFlags.SYNC_CREATE)
        self._key_format = Gtk.DropDown.new_from_strings([label for _k, label in keys.FORMATS])
        key_row = Gtk.Box(spacing=8, margin_start=6)
        key_row.append(Gtk.Label(label="Tonart anzeigen als"))
        key_row.append(self._key_format)
        return self._page("Medium und Mediathek", self._bold("Womit legst du hauptsächlich auf?"), media_box,
                          self._dim("Bestimmt das Format neuer Tracks und welche Bereiche (Vinyl, CD, Tape, "
                                    "Inventar …) die Seitenleiste zeigt."),
                          self._bold("Audiodateien"), self._managed, library_row,
                          self._bold("Tonarten"), key_row)

    def _parts_page(self):
        """Programme zum Anhaken; unter jedem genutzten seine Datei und „beim Start …“."""
        self._parts, self._details, self._path_entries, self._autos = {}, {}, [], {}
        children = [self._dim("Was nicht angehakt ist, verschwindet aus den Menüs und den Einstellungen. Dateien und "
                              "Ordner können leer bleiben; dann fragt Back2Back beim ersten Abgleich.")]
        for group, items in GROUPS:
            children.append(self._bold(group))
            for key, title, text in items:
                label = title + ("  (gefunden)" if key in self._detected else "")
                caption = Gtk.Label(xalign=0, wrap=True)
                caption.set_markup(f"{GLib.markup_escape_text(label)}  <span alpha=\"60%\" size=\"small\">"
                                   f"{GLib.markup_escape_text(text)}</span>")
                check = Gtk.CheckButton(child=caption, margin_start=6)
                check.connect("toggled", self._on_part)
                self._parts[key] = check
                children.append(check)
                details = self._part_details(key)
                if details is not None:
                    self._details[key] = details
                    check.bind_property("active", details, "visible", GObject.BindingFlags.SYNC_CREATE)
                    children.append(details)
            if group == GROUPS[0][0]:
                self._source_box = self._source_question()
                children.append(self._source_box)
        return self._page("Welche Programme nutzt du?", *children)

    def _part_details(self, part):
        """Zeilen unter einem Programm: Datei bzw. Ordner und „beim Start …“; None, wenn es nichts gibt."""
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, margin_start=30, margin_bottom=6)
        for row_part, key, label, kind, find in PATH_ROWS:
            if row_part == part:
                entry = Gtk.Entry(hexpand=True, placeholder_text=label)
                entry.update_property([Gtk.AccessibleProperty.LABEL], [label])
                self._path_entries.append((part, key, entry, find))
                box.append(self._path_row(entry, kind))
        if part in AUTO_ROWS:
            self._autos[part] = Gtk.CheckButton(label=AUTO_ROWS[part][3])
            box.append(self._autos[part])
        return box if box.get_first_child() is not None else None

    def _source_question(self):
        """„Wer hat Vorrang?“, nur bei mehreren Programmen, die dieselben Angaben liefern."""
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_start=6)
        row = Gtk.Box(spacing=8)
        caption = Gtk.Label(label="Vorrang bei Titel, Genre, Bewertung …")
        self._source_drop = Gtk.DropDown.new_from_strings([])
        self._source_drop.update_property([Gtk.AccessibleProperty.LABEL], [caption.get_label()])
        self._source_drop.connect("notify::selected", self._on_source)
        row.append(caption)
        row.append(self._source_drop)
        self.source_link = Gtk.Button(label="Je Feld festlegen …", css_classes=["flat"],
                                      visible=self._open_settings is not None,
                                      tooltip_text="Einstellungen → Quellen öffnen; danach geht es hier weiter")
        self.source_link.connect("clicked", lambda _b: self._configure("sources"))
        row.append(self.source_link)
        box.append(self._bold("Welches Programm hat Vorrang?"))
        box.append(row)
        self._source_note = self._dim()
        box.append(self._source_note)
        return box

    def _last_page(self):
        self._tasks = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=["boxed-list"])
        self._tasks_note = self._dim("Jeder Abgleich zeigt vorher, was er ändern würde. Du kannst ihn auch später "
                                     "über das Menü Abgleich starten.")
        self._summary = self._dim()
        self._summary.set_margin_top(8)
        self.task_buttons = {}
        return self._page("Erster Abgleich", self._tasks_note, self._tasks, self._summary)

    # ---------- Werte ----------
    def _load(self):
        """Füllt alle Felder aus den Einstellungen (am Anfang, nach einer Datei und nach den Einstellungen)."""
        import keys
        settings = self._settings
        self._loading = True
        medium = settings.get(MEDIUM_SETTING)
        self._media[medium if medium in self._media else "both"].set_active(True)
        current = settings.get("key_format", keys.DEFAULT_FORMAT)
        self._key_format.set_selected(keys.FORMAT_KEYS.index(current) if current in keys.FORMAT_KEYS else 0)
        folder = setting_value(settings, "library_folder")
        self._managed.set_active(bool(folder))
        self._library.set_text(folder)
        for part, key, entry, find in self._path_entries:
            entry.set_text(setting_value(settings, key) or (find_path(find) if find else ""))
        if isinstance(settings.get(SETTING), list):
            chosen = [p for p in PARTS if used(settings, p)]
        else:                                   # noch nie gewählt: Gefundenes und schon Eingetragenes
            chosen = default_parts(self.medium(), self._detected + [
                part for part, key, _e, _f in self._path_entries if setting_value(settings, key)])
        for key, check in self._parts.items():
            check.set_active(key in chosen)
        for part, check in self._autos.items():
            setting, _on, off, _text = AUTO_ROWS[part]
            current = settings.get(setting)
            check.set_active(current != off if current is not None else AUTO_DEFAULT_ON.get(part, False))
        self._wish = main_source(settings)
        self._loading = False
        self._show_sources()

    def medium(self):
        return next((key for key, check in self._media.items() if check.get_active()), "both")

    def parts(self):
        return [key for key, check in self._parts.items() if check.get_active()]

    def result(self):
        import keys
        parts = set(self.parts())
        result = values(self.medium(), parts, keys.FORMAT_KEYS[self._key_format.get_selected()], self._settings)
        folder = os.path.expanduser(self._library.get_text().strip())
        managed = self._managed.get_active() and bool(folder)
        result.update({"library_folder": folder if managed else "", "copy_on_import": managed})
        result.update(path_values([(key, entry.get_text()) for part, key, entry, _f in self._path_entries
                                   if part in parts]))
        for part, check in self._autos.items():
            if part in parts:
                setting, on, off, _text = AUTO_ROWS[part]
                current = self._settings.get(setting)
                kept = current if current not in (None, off) else on        # z. B. „ohne Fenster abgleichen“
                result[setting] = kept if check.get_active() else off
        if self._source is not None and len(self._source_programs()) > 1 \
                and self._source != main_source(self._settings):
            _table, ignore, _conflicts = fieldsources.load(self._settings)
            result.update(fieldsources.dump(fieldsources.only(self._source), ignore))
        return result

    # ---------- Hauptquelle ----------
    def _source_programs(self):
        return [part for part in self.parts() if part in MAIN_SOURCES]

    def _show_sources(self):
        """Auswahl nach den angehakten Programmen; ein abgewähltes Programm kann nicht Hauptquelle sein."""
        programs = self._source_programs()
        self._source_box.set_visible(len(programs) > 1)
        mixed = main_source(self._settings) is None                 # nur dann gibt es „je Feld verschieden“
        self._source_keys = [*([None] if mixed else []), *programs, fieldsources.OURS]
        self._source = self._wish if self._wish in self._source_keys else None if mixed else fieldsources.OURS
        titles = {None: "je Feld verschieden", fieldsources.OURS: "keines, Back2Back behält seine Werte", **PART_TITLES}
        self._loading = True
        self._source_drop.set_model(Gtk.StringList.new([titles[key] for key in self._source_keys]))
        self._source_drop.set_selected(self._source_keys.index(self._source))
        self._loading = False
        self._explain_source()

    def _on_source(self, *_a):
        index = self._source_drop.get_selected()
        if not self._loading and index < len(self._source_keys):
            self._wish = self._source = self._source_keys[index]
            self._explain_source()

    def _explain_source(self):
        if self._source is None:
            text = "Es gilt, was unter Einstellungen → Quellen steht (am Anfang eine Vorgabe je Feld)."
        elif self._source == fieldsources.OURS:
            text = "Die Programme füllen nur Lücken und überschreiben nichts."
        else:
            text = f"{PART_TITLES[self._source]} überschreibt beim Abgleich, was es kennt. Die anderen füllen Lücken."
        self._source_note.set_label(text)

    def _path_row(self, entry, kind):
        box = Gtk.Box(spacing=6)
        box.append(entry)
        choose = Gtk.Button(label="…", tooltip_text="Wählen")
        choose.connect("clicked", lambda _b: self._browse(entry, kind))
        box.append(choose)
        return box

    def _browse(self, entry, kind):
        dialog = Gtk.FileDialog(title="Ordner wählen" if kind == "folder" else "Datei wählen")

        def done(dlg, result):
            try:
                gfile = (dlg.select_folder_finish if kind == "folder" else dlg.open_finish)(result)
            except GLib.Error:                  # abgebrochen
                return
            if gfile and gfile.get_path():
                entry.set_text(gfile.get_path())
        (dialog.select_folder if kind == "folder" else dialog.open)(self, None, done)

    # ---------- Einstellungen aus einer Datei ----------
    def _choose_file(self):
        import settingsdialog
        self._report("")
        settingsdialog.load(self, self._settings, lambda *a: self._take(*a, review=False), self._report,
                            on_review=lambda *a: self._take(*a, review=True))

    def _report(self, text):
        self._error.set_label(text)
        self._error.set_visible(bool(text))

    def _take(self, groups, chosen, review):
        error = self._take_file(groups, chosen)
        if error:
            self._report(error)
        elif review:                            # die Seiten zeigen jetzt die Werte aus der Datei
            self._load()
            self._go(1)
        else:
            self._finish(skip=True)

    # ---------- Letzte Seite ----------
    def tasks(self):
        """[(Programmteil, Titel, Stand, Knopf, Aktion)] für den ersten Abgleich, die Hauptquelle zuerst."""
        parts, values_ = set(self.parts()), self.result()
        paths = {part: values_.get(key, "") for part, key, _e, _f in self._path_entries}
        rows = []
        for part in sorted(FIRST_SYNC, key=lambda p: p != self._source):
            if part not in parts:
                continue
            title = PART_TITLES[part]
            if part in dict(SERVICES):
                ready, state, button, action = self._service_ready(part), "Anmeldung fehlt", "Einrichten …", self._configure
                if self._open_settings is None and not ready:
                    continue
            else:
                path = paths.get(part, "")
                ready = os.path.exists(path)
                state = f"nicht gefunden: {path}" if path else (
                    "noch kein Ordner gewählt" if part == "purchases" else "noch keine Datei gewählt")
                button, action = "Wählen …", lambda _part: self._go(-1)
            if ready:
                if self._start_sync is None:
                    continue
                state = "Abgleich war schon offen" if part in self._synced else "bereit"
                button = "Übernehmen …" if part == "purchases" else "Abgleichen …"
                action = self._run_sync
            rows.append((part, title, state, button, action))
        return rows

    def _refresh_summary(self):
        while self._tasks.get_first_child() is not None:
            self._tasks.remove(self._tasks.get_first_child())
        self.task_buttons = {}
        for part, title, state, label, action in self.tasks():
            row = Gtk.Box(spacing=12, margin_top=8, margin_bottom=8, margin_start=12, margin_end=12)
            text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True)
            text.append(Gtk.Label(label=title + ("  (Vorrang)" if part == self._source else ""), xalign=0))
            text.append(self._dim(state))
            row.append(text)
            button = Gtk.Button(label=label, valign=Gtk.Align.CENTER)
            button.connect("clicked", lambda _b, action=action, part=part: action(part))
            row.append(button)
            self.task_buttons[part] = button
            self._tasks.append(Gtk.ListBoxRow(child=row, activatable=False))
        shown = bool(self.task_buttons)
        self._tasks.set_visible(shown)
        self._tasks_note.set_label("Jeder Abgleich zeigt vorher, was er ändern würde. Du kannst ihn auch später "
                                   "über das Menü Abgleich starten." if shown else
                                   "Hier ist nichts mehr zu tun. Tracks kommen über das Menü oder durch Hineinziehen "
                                   "in die Mediathek.")
        hidden = [PART_TITLES[p] for p in PARTS if p not in self.parts()]
        self._summary.set_label(
            f"Ausgeblendet: {', '.join(hidden)}. Wieder einblenden: Einstellungen → Anzeige → Experteneinstellungen "
            "oder dieser Assistent (Menü Hilfe)." if hidden else "")

    def _configure(self, page):
        """Einrichtung sichern (Assistent bleibt offen) und die Einstellungen auf dieser Seite öffnen;
        nach dem Sichern dort zeigt der Assistent den neuen Stand."""
        self._on_done(self.result())
        self._open_settings(self, page, self._reload)

    def _reload(self):
        self._load()
        self._refresh_summary()

    def _run_sync(self, part):
        """Einrichtung sichern, Assistent ausblenden und den Abgleich starten; sobald dessen
        Fenster (Dateiwahl, Fortschritt, Abgleich, Ergebnis) alle zu sind, kommt er zurück."""
        self._on_done(self.result())
        before = {id(w) for w in Gtk.Window.list_toplevels()}
        self.set_visible(False)
        self._start_sync(part)
        self._synced.add(part)
        state = {"seen": False, "quiet": 0, "ticks": 0, "away": 0}
        main = self.get_transient_for()

        def check():
            if self._finished:
                return False
            state["ticks"] += 1
            others = [w for w in Gtk.Window.list_toplevels()
                      if id(w) not in before and w is not self and w.get_visible()]
            # Dateidialog des Systems (Portal) ist kein Fenster dieser App: dann ist das
            # Hauptfenster nicht aktiv
            if others:
                state["seen"], state["quiet"], state["away"] = True, 0, 0
                return True
            if state["seen"] and main is not None and not main.is_active() and state["away"] < 60:
                state["away"] += 1              # höchstens 30 s, z. B. wenn ein anderes Programm vorne ist
                state["quiet"] = 0
                return True
            # Erst zurück, wenn ein Fenster des Abgleichs da war und alle wieder zu sind (1 s Ruhe,
            # z. B. zwischen Fortschritt und Ergebnis). Einlesen ohne Fenster kann dauern; erscheint
            # nach einer Minute gar keins, trotzdem zurück.
            state["quiet"] += 1
            if state["seen"] and state["quiet"] >= 2 or state["ticks"] >= 120:
                self._refresh_summary()
                self.present()
                return False
            return True
        GLib.timeout_add(500, check)

    # ---------- Ablauf ----------
    def _on_medium(self, check):
        if self._loading or not check.get_active() or self._touched:
            return
        wanted = default_parts(self.medium(), self._detected)
        self._loading = True                    # das sind keine Änderungen von Hand
        for key, box in self._parts.items():
            box.set_active(key in wanted)
        self._loading = False
        self._show_sources()

    def _on_part(self, _check):
        if not self._loading:
            self._touched = True
            self._show_sources()

    def _go(self, step):
        index = self._steps.index(self._stack.get_visible_child_name()) + step
        if index >= len(self._steps):
            self._finish()
            return
        name = self._steps[max(0, index)]
        if name == "summary":
            self._refresh_summary()
        self._stack.set_visible_child_name(name)
        self._update_buttons()

    def _update_buttons(self):
        index = self._steps.index(self._stack.get_visible_child_name())
        self._bar.set_visible(index > 0)        # die Startseite hat eigene Knöpfe
        self._step.set_label(f"Schritt {index} von {len(self._steps) - 1}")
        self._next.set_label("Fertig" if index == len(self._steps) - 1 else "Weiter")

    def _finish(self, skip=False):
        if self._finished:
            return
        self._finished = True
        self._on_done({DONE_SETTING: True} if skip else self.result())
        self.close()
