"""Einrichtung beim ersten Start: Medium, genutzte Programme, Tonart-Schreibweise.

Was der Nutzer nicht braucht, wird ausgeblendet (Menüeinträge, Seiten der Einstellungen, Zeilen
der Pfad-Übersicht). In den Einstellungen (Anzeige → Experteneinstellungen) lassen sich einzelne
Teile wieder einblenden; der Assistent kann dort auch erneut gestartet werden.

Einstellungen:
    "used_parts"  Liste der genutzten Teile (PARTS); fehlt sie, gilt alles als genutzt
                  (so ändert sich für bestehende Mediatheken nichts)
    "medium"      "vinyl", "digital" oder "both"
    "setup_done"  der Assistent wurde gezeigt (auch wenn er übersprungen wurde)
"""
import gi
gi.require_version("Gtk", "4.0")
from gi.repository import GLib, GObject, Gtk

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
        ("navidrome", "Navidrome", "eigener Musikserver (Subsonic)"),
        ("purchases", "Download-Shops", "Käufe aus Beatport, Bandcamp & Co. übernehmen"))),
    ("Ausgabe und mehr", (
        ("usb", "USB-Stick für Pioneer-CDJs", "Export im Rekordbox-Format"),
        ("labels", "Etiketten drucken", "Aufkleber für Platten und Hüllen"),
        ("recordings", "Vinyl-Aufnahmen", "digitalisierte Platten übernehmen"),
        ("network", "Mehrere Rechner", "Mediathek im Netzwerk abgleichen"))),
)
PARTS = [key for _group, items in GROUPS for key, _title, _text in items]
PART_TITLES = {key: title for _group, items in GROUPS for key, title, _text in items}
VINYL_PARTS = ("labels", "recordings")          # sinnvoll, wenn Platten im Spiel sind

MEDIA = (("vinyl", "Hauptsächlich Vinyl"), ("digital", "Hauptsächlich digital (Dateien)"),
         ("both", "Beides"))
# Sources der Seitenleiste, die je Medium zunächst ausgeblendet werden (wieder einblenden:
# Einstellungen → Anzeige → Seitenleiste)
HIDDEN_BY_MEDIUM = {"vinyl": ["cd", "cassette"], "digital": ["vinyl", "cd", "cassette", "inventory", "gone"],
                    "both": []}
FORMAT_BY_MEDIUM = {"vinyl": "vinyl", "digital": "file", "both": "file"}


# Schritt „Ordner und Dateien“: (Programmteil, Einstellung, Beschriftung, "file"/"folder", Suche)
# Einstellung als Tupel (Schlüssel, Unterschlüssel) = Eintrag in einem dict (Download-Ordner je Shop)
PATH_ROWS = (
    ("mixxx", "mixxx_db", "Mixxx-Datenbank", "file", "mixxx"),
    ("rekordbox", "rekordbox_xml", "rekordbox.xml", "file", None),
    ("traktor", "traktor_nml", "Traktor collection.nml", "file", "traktor"),
    ("itunes", "itunes_xml", "iTunes-Mediathek (XML)", "file", "itunes"),
    ("purchases", ("purchase_folders", "beatport"), "Download-Ordner Beatport", "folder", None),
    ("purchases", ("purchase_folders", "bandcamp"), "Download-Ordner Bandcamp", "folder", None),
    ("purchases", ("purchase_folders", "tidal"), "Download-Ordner Tidal", "folder", None),
    ("recordings", "vinyl_recordings_folder", "Ordner mit Vinyl-Aufnahmen", "folder", None),
    ("network", "net_folder", "Austauschordner im Netzwerk", "folder", None),
)
# „Beim Start abgleichen“ je Programm: (Einstellung, Wert an, Wert aus, Beschriftung)
AUTO_ROWS = {
    "mixxx": ("mixxx_autosync", True, False, "Beim Start mit Mixxx abgleichen"),
    "rekordbox": ("rekordbox_auto", "ask", "off", "Beim Start auf eine neuere rekordbox.xml prüfen"),
    "traktor": ("traktor_auto", "ask", "off", "Beim Start auf eine neuere collection.nml prüfen"),
    "itunes": ("itunes_auto", "ask", "off", "Beim Start auf eine neuere iTunes-Mediathek prüfen"),
    "purchases": ("purchase_auto", True, False, "Neue Käufe und Aufnahmen beim Start übernehmen"),
}
AUTO_DEFAULT_ON = {"rekordbox": True}           # wie bisher: rekordbox prüft standardmäßig
# Erster Abgleich auf der letzten Seite: Programmteil -> Beschriftung des Knopfs
FIRST_SYNC = (("mixxx", "Mixxx"), ("rekordbox", "Rekordbox"), ("traktor", "Von Traktor übernehmen"),
              ("itunes", "iTunes"), ("tidal", "Tidal"), ("navidrome", "Navidrome"),
              ("purchases", "Neue Käufe"), ("recordings", "Vinyl-Aufnahmen"))
SERVICES = (("tidal", "Tidal"), ("navidrome", "Navidrome"))     # Anmeldung in den Einstellungen


def find_path(kind):
    """Datei am üblichen Ort oder ""."""
    import os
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
    if isinstance(key, tuple):
        group = settings.get(key[0])
        return (group.get(key[1]) or "") if isinstance(group, dict) else ""
    value = settings.get(key)
    return value if isinstance(value, str) else ""


def path_values(settings, entries):
    """Einstellungen aus den Pfad-Zeilen: entries [(Einstellung, Text)]. Leere Felder ändern nichts
    an vorhandenen Werten anderer Einträge desselben dict."""
    import os
    out = {}
    for key, text in entries:
        text = os.path.expanduser(text.strip())
        if isinstance(key, tuple):
            group = out.get(key[0])
            if group is None:
                old = settings.get(key[0])
                group = out[key[0]] = dict(old) if isinstance(old, dict) else {}
            group[key[1]] = text
        else:
            out[key] = text
    return out


def used(settings, part):
    """Wird der Teil genutzt? (ohne Einstellung: ja)"""
    parts = settings.get(SETTING)
    return not isinstance(parts, list) or part in parts


def default_parts(medium, detected=()):
    """Vorauswahl: gefundene Programme, bei Platten Etiketten und Aufnahmen."""
    parts = set(detected)
    if medium in ("vinyl", "both"):
        parts.update(VINYL_PARTS)
    return [p for p in PARTS if p in parts]


def values(medium, parts, key_format=None):
    """Die Einstellungen, die der Assistent setzt."""
    result = {MEDIUM_SETTING: medium, SETTING: [p for p in PARTS if p in parts], DONE_SETTING: True,
              "default_format": FORMAT_BY_MEDIUM.get(medium, "file"),
              "hidden_sources": list(HIDDEN_BY_MEDIUM.get(medium, []))}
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
    return found


class SetupWindow(Gtk.Window):
    """Vier Schritte: Medium und Tonart, Programme, Ordner und Dateien, Zusammenfassung.

    on_done(values) bekommt die neuen Einstellungen; beim Überspringen nur {DONE_SETTING: True}."""

    def __init__(self, parent, settings, on_done, detected=None, start_sync=None, open_settings=None,
                 service_ready=None):
        """start_sync(teil): nach dem Sichern gleich den ersten Abgleich starten (Knöpfe am Ende).
        open_settings(fenster, seite, danach): Einstellungen über dem Assistenten öffnen; danach()
        nach dem Sichern dort. service_ready(teil): Tidal bzw. Navidrome ist eingerichtet."""
        super().__init__(title="Einrichtung", transient_for=parent, modal=True, default_width=620,
                         default_height=640)
        self._on_done = on_done
        self._settings = settings
        self._start_sync = start_sync
        self._synced = set()                    # schon vom Assistenten aus abgeglichen
        self._open_settings = open_settings
        self._service_ready = service_ready or (lambda _part: False)
        self._finished = False
        self._detected = detect() if detected is None else list(detected)
        self._touched = False                  # Programme von Hand geändert: Medium ändert sie nicht mehr

        self._stack = Gtk.Stack(vexpand=True, transition_type=Gtk.StackTransitionType.SLIDE_LEFT_RIGHT)
        self._stack.add_named(self._medium_page(settings), "medium")
        self._stack.add_named(self._parts_page(settings), "parts")
        self._stack.add_named(self._paths_page(settings), "paths")
        self._summary = Gtk.Label(xalign=0, yalign=0, wrap=True)
        self._sync_box = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, max_children_per_line=3,
                                     column_spacing=6, row_spacing=6)
        self._sync_title = self._bold("Gleich loslegen: Einrichtung sichern und zum ersten Mal abgleichen")
        self._service_box = Gtk.Box(spacing=6)
        self._service_title = self._bold("Anmeldung")
        self._stack.add_named(self._page("Fertig", self._summary, self._service_title, self._service_box,
                                         self._sync_title, self._sync_box), "summary")
        self._steps = ["medium", "parts", "paths", "summary"]

        self._back = Gtk.Button(label="Zurück")
        self._back.connect("clicked", lambda _b: self._go(-1))
        self._next = Gtk.Button(label="Weiter", css_classes=["suggested-action"])
        self._next.connect("clicked", lambda _b: self._go(1))
        skip = Gtk.Button(label="Überspringen",
                          tooltip_text="Nichts ändern; alles bleibt eingeblendet. Später: Einstellungen → Anzeige")
        skip.connect("clicked", lambda _b: self._finish(skip=True))
        buttons = Gtk.Box(spacing=8, margin_top=8, margin_bottom=12, margin_start=12, margin_end=12)
        buttons.append(skip)
        buttons.append(Gtk.Box(hexpand=True))
        buttons.append(self._back)
        buttons.append(self._next)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.append(self._stack)
        box.append(Gtk.Separator())
        box.append(buttons)
        self.set_child(box)
        self.connect("close-request", lambda _w: self._finish(skip=True) or False)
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
    def _dim(text):
        label = Gtk.Label(label=text, xalign=0, wrap=True)
        label.add_css_class("dim-label")
        return label

    def _medium_page(self, settings):
        import keys
        intro = Gtk.Label(xalign=0, wrap=True, label=(
            "Willkommen bei Back2Back! Ein paar Fragen, damit das Programm von Anfang an nur zeigt, "
            "was du brauchst. Alles lässt sich später in den Einstellungen ändern."))
        self._media = {}
        group = None
        media_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_start=6)
        current = settings.get(MEDIUM_SETTING, "both")
        for key, label in MEDIA:
            check = Gtk.CheckButton(label=label, group=group, active=key == current)
            group = group or check
            check.connect("toggled", self._on_medium)
            self._media[key] = check
            media_box.append(check)
        self._key_format = Gtk.DropDown.new_from_strings([label for _k, label in keys.FORMATS])
        current = settings.get("key_format", keys.DEFAULT_FORMAT)
        self._key_format.set_selected(keys.FORMAT_KEYS.index(current) if current in keys.FORMAT_KEYS else 0)
        key_row = Gtk.Box(spacing=8, margin_start=6)
        key_row.append(Gtk.Label(label="Tonart anzeigen als"))
        key_row.append(self._key_format)
        return self._page("Einrichtung", intro, self._bold("Womit legst du hauptsächlich auf?"), media_box,
                          self._dim("Bestimmt das Format neuer Tracks und welche Bereiche (Vinyl, CD, Tape, "
                                    "Inventar …) die Seitenleiste zeigt."),
                          self._bold("Tonarten"), key_row)

    @staticmethod
    def _bold(text):
        label = Gtk.Label(xalign=0, margin_top=8)
        label.set_markup(f"<b>{text}</b>")
        return label

    def _parts_page(self, settings):
        chosen = settings.get(SETTING)
        if not isinstance(chosen, list):
            chosen = default_parts(self.medium(), self._detected)
        self._parts = {}
        children = [self._dim("Nicht angehakte Programme verschwinden aus den Menüs und den Einstellungen.")]
        for group, items in GROUPS:
            children.append(self._bold(group))
            for key, title, text in items:
                label = title + ("  (gefunden)" if key in self._detected else "")
                caption = Gtk.Label(xalign=0, wrap=True)
                caption.set_markup(f"{GLib.markup_escape_text(label)}  <span alpha=\"60%\" size=\"small\">"
                                   f"{GLib.markup_escape_text(text)}</span>")
                check = Gtk.CheckButton(child=caption, active=key in chosen, margin_start=6)
                check.connect("toggled", lambda _c: setattr(self, "_touched", True))
                self._parts[key] = check
                children.append(check)
        return self._page("Welche Programme nutzt du?", *children)

    def _paths_page(self, settings):
        """Mediathek-Ordner und je genutztem Programm Datei bzw. Ordner und „beim Start“."""
        folder = settings.get("library_folder") or ""
        self._managed = Gtk.CheckButton(label="Dateien beim Import in einen eigenen Ordner kopieren und dort "
                                              "nach Artist und Album ordnen",
                                        active=bool(folder))
        self._library = Gtk.Entry(hexpand=True, text=folder, placeholder_text="z. B. ~/Musik/Back2Back")
        library_row = self._path_row(self._library, "folder")
        self._managed.bind_property("active", library_row, "sensitive", GObject.BindingFlags.SYNC_CREATE)
        children = [self._dim("Alles kann leer bleiben: Was fehlt, fragt Back2Back beim ersten Abgleich ab. "
                              "✓ = am üblichen Ort gefunden."),
                    self._bold("Mediathek"), self._managed, library_row]
        self._path_widgets = {}                 # Teil -> [Widgets] (sichtbar, wenn der Teil genutzt wird)
        self._path_entries = []                 # (Einstellung, Entry)
        self._autos = {}                        # Teil -> CheckButton
        grid = Gtk.Grid(row_spacing=6, column_spacing=8)
        row = 0
        for index, (part, key, label, kind, find) in enumerate(PATH_ROWS):
            text = setting_value(settings, key)
            found = find_path(find) if find and not text else ""
            entry = Gtk.Entry(hexpand=True, text=text or found)
            caption = Gtk.Label(label=label + ("  ✓" if found else ""), xalign=1)
            widgets = [caption, self._path_row(entry, kind)]
            grid.attach(widgets[0], 0, row, 1, 1)
            grid.attach(widgets[1], 1, row, 1, 1)
            row += 1
            self._path_entries.append((key, entry))
            last_of_part = index + 1 == len(PATH_ROWS) or PATH_ROWS[index + 1][0] != part
            auto = AUTO_ROWS.get(part)
            if auto and last_of_part:                   # „Beim Start …“ direkt unter die Zeilen
                setting, on, _off, text = auto
                current = settings.get(setting)
                active = (current == on) if current is not None else AUTO_DEFAULT_ON.get(part, False)
                check = Gtk.CheckButton(label=text, active=active, margin_bottom=6)
                self._autos[part] = check
                widgets.append(check)
                grid.attach(check, 1, row, 1, 1)
                row += 1
            self._path_widgets.setdefault(part, []).extend(widgets)
        children += [self._bold("Programme"), grid]
        return self._page("Ordner und Dateien", *children)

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

    def _show_paths(self):
        """Nur die Zeilen der angehakten Programme zeigen."""
        parts = set(self.parts())
        for part, widgets in self._path_widgets.items():
            for widget in widgets:
                widget.set_visible(part in parts)
        if "purchases" not in parts and "recordings" in parts and "purchases" in self._autos:
            self._autos["purchases"].set_visible(True)          # gilt auch für die Aufnahmen

    def _fill_service_buttons(self):
        while self._service_box.get_first_child() is not None:
            self._service_box.remove(self._service_box.get_first_child())
        parts = set(self.parts())
        shown = 0
        if self._open_settings is not None:
            for part, title in SERVICES:
                if part not in parts:
                    continue
                ready = self._service_ready(part)
                button = Gtk.Button(label=f"{title} einrichten " + ("✓" if ready else "…"))
                button.connect("clicked", lambda _b, p=part: self._configure(p))
                self._service_box.append(button)
                shown += 1
        self._service_title.set_visible(shown > 0)

    def _configure(self, part):
        """Einrichtung sichern (Assistent bleibt offen), Einstellungen auf der Seite des Dienstes
        öffnen; nach dem Sichern dort die letzte Seite auffrischen."""
        self._on_done(self.result())
        self._open_settings(self, part, self._refresh_summary)

    def _refresh_summary(self):
        self._summary.set_label(self.summary())
        self._fill_service_buttons()
        self._fill_sync_buttons()

    def _fill_sync_buttons(self):
        while self._sync_box.get_first_child() is not None:
            self._sync_box.remove(self._sync_box.get_first_child())
        if self._start_sync is None:
            self._sync_title.set_visible(False)
            return
        parts, values_ = set(self.parts()), self.result()
        shown = 0
        for part, label in FIRST_SYNC:
            if part not in parts:
                continue
            key = next((k for p, k, *_r in PATH_ROWS if p == part), None)
            has_path = (part == "mixxx" and find_path("mixxx")) or self._service_ready(part) or (
                key and (setting_value(values_, key) if not isinstance(key, tuple)
                         else any((values_.get(key[0]) or {}).values())))
            if not has_path:
                continue
            button = Gtk.Button(label=label + (" ✓" if part in self._synced else " …"))
            button.connect("clicked", lambda _b, p=part: self._run_sync(p))
            self._sync_box.append(button)
            shown += 1
        self._sync_title.set_visible(shown > 0)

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
    def medium(self):
        return next((key for key, check in self._media.items() if check.get_active()), "both")

    def parts(self):
        return [key for key, check in self._parts.items() if check.get_active()]

    def _on_medium(self, check):
        if not check.get_active() or self._touched or not hasattr(self, "_parts"):
            return
        wanted = default_parts(self.medium(), self._detected)
        for key, box in self._parts.items():
            box.set_active(key in wanted)
        self._touched = False                  # das waren keine Änderungen von Hand

    def _go(self, step):
        index = self._steps.index(self._stack.get_visible_child_name()) + step
        if index >= len(self._steps):
            self._finish()
            return
        name = self._steps[max(0, index)]
        if name == "paths":
            self._show_paths()
        if name == "summary":
            self._refresh_summary()
        self._stack.set_visible_child_name(name)
        self._update_buttons()

    def _update_buttons(self):
        name = self._stack.get_visible_child_name()
        self._back.set_sensitive(name != self._steps[0])
        self._next.set_label("Fertig" if name == self._steps[-1] else "Weiter")

    def summary(self):
        parts = self.parts()
        medium = dict(MEDIA)[self.medium()]
        hidden = [PART_TITLES[p] for p in PARTS if p not in parts]
        lines = [f"Medium: {medium}",
                 "Genutzt: " + (", ".join(PART_TITLES[p] for p in parts) or "keine weiteren Programme")]
        if hidden:
            lines.append("Ausgeblendet: " + ", ".join(hidden))
        lines.append("")
        lines.append("Ausgeblendete Teile lassen sich in den Einstellungen unter Anzeige → "
                     "Experteneinstellungen einzeln wieder einblenden. Dort startet auch dieser "
                     "Assistent erneut.")
        return "\n".join(lines)

    def result(self):
        import os
        import keys
        parts = set(self.parts())
        result = values(self.medium(), parts, keys.FORMAT_KEYS[self._key_format.get_selected()])
        folder = os.path.expanduser(self._library.get_text().strip())
        managed = self._managed.get_active() and bool(folder)
        result.update({"library_folder": folder if managed else "", "copy_on_import": managed})
        entries = [(key, entry.get_text()) for (key, entry), (part, *_r) in zip(self._path_entries, PATH_ROWS)
                   if part in parts]
        result.update(path_values(self._settings, entries))
        for part, check in self._autos.items():
            if part in parts or (part == "purchases" and "recordings" in parts):
                setting, on, off, _text = AUTO_ROWS[part]
                result[setting] = on if check.get_active() else off
        return result

    def _finish(self, skip=False):
        if self._finished:
            return
        self._finished = True
        self._on_done({DONE_SETTING: True} if skip else self.result())
        self.close()
