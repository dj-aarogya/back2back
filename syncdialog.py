"""Abgleich mit iTunes, Rekordbox oder Traktor: Datei wählen, lesen, zuordnen, Vorschau, anwenden.

Die Rechenarbeit steckt in externalsync.py. Hier sind nur die Fenster:
    SyncWindow   Vorschau mit Optionen; die Zahlen aktualisieren sich bei jeder Änderung
    start()      Ablauf: Dateidialog -> Lesen (im Hintergrund) -> Zuordnen -> Vorschau
"""
import datetime
import os
import threading

import gi
gi.require_version("Gtk", "4.0")
from gi.repository import Gtk, Gio, GLib

import expert
import externalsync as ex
import importer
from models import MP3_OFFSET_MS, Copy, Cue, color_label, format_rating

SOURCE_FILES = {"rekordbox": "Die rekordbox.xml", "traktor": "Die collection.nml",
                "itunes": "Die iTunes-Mediathek"}
TITLES = {"itunes": "iTunes", "rekordbox": "Rekordbox", "traktor": "Traktor"}
# Rekordbox und Traktor teilen sich den Dialog: Felder, Standard-Modi und Hinweis zur Tabelle
DJ_FIELDS = {"rekordbox": (ex.REKORDBOX_FIELDS, ex.REKORDBOX_DEFAULT_MODES,
                           "Der Kommentar gilt wie beim Datei-Import als Katalognummer, der Composer "
                           "als Format eines Exemplars."),
             "traktor": (ex.TRAKTOR_FIELDS, ex.TRAKTOR_DEFAULT_MODES,
                         "Die Katalognummer kommt aus „Catalog No.“, sonst aus der ersten Zeile "
                         "des Kommentars.")}
DETAIL_LIMIT = 150


def _label(text="", **props):
    return Gtk.Label(label=text, xalign=0, wrap=True, **props)


class SyncWindow(Gtk.Window):
    """Vorschau eines Abgleichs. on_apply(changes, options, playlist_nodes) führt ihn aus."""

    def __init__(self, parent, kind, records, result, library, on_apply, itunes=None, settings=None,
                 rekordbox=None, existing_playlists=None):
        """existing_playlists: Baum des vorhandenen Import-Ordners (Format von storage) oder None."""
        super().__init__(title=f"Abgleich mit {TITLES[kind]}", transient_for=parent, modal=True)
        self.set_default_size(640, -1)
        self.kind, self.records, self.result = kind, records, result
        self.library, self.itunes, self._on_apply = library, itunes, on_apply
        self.rekordbox = rekordbox                     # ex.RekordboxData (Rekordbox/Traktor, Playlists)
        self._settings = settings if settings is not None else {}
        self._changes, self._nodes = [], []
        self._existing = existing_playlists
        self._playlist_diff = None

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10,
                      margin_top=14, margin_bottom=14, margin_start=16, margin_end=16)
        self._summary = _label()
        box.append(self._summary)

        self._options = {}
        self._mode_boxes, self._mode_labels = {}, {}
        self._mode_defaults = {}
        self._field_summary = ""
        self._expert = expert.ExpertGroup(self._settings.get(expert.KEY, False), self._on_expert)
        if kind == "itunes":
            self._add_option(box, "added", "Hinzufügedatum aus iTunes übernehmen, wenn es früher ist",
                             bool(self._settings.get("sync_itunes_added", True)))
            self._add_option(box, "playlists", "Playlists aus iTunes übernehmen und aktualisieren "
                             "(ohne datePurchased und eingebaute Listen)",
                             bool(self._settings.get("sync_itunes_playlists", True)))
            box.append(self._modes_section(
                "Was bei Abweichungen zwischen iTunes und der Mediathek geschehen soll "
                "(„Ersetzen“ löscht auch Werte, die in iTunes leer sind; Titel, Kaufdatum "
                "und Händler werden nie geleert; bei den Exemplaren entspricht „Ersetzen“ "
                "„Leere füllen“, es wird nie ein Exemplar gelöscht). Kaufdatum und Händler kommen aus den "
                "datePurchased-Playlists (bei mehreren gilt das früheste) und gelten für die Exemplare "
                "der Formate aus Composer/Sort Composer; ohne Format für das einzige Exemplar, "
                "bei mehreren für Vinyl, sonst File.",
                ex.TAG_FIELDS, "sync_itunes_modes", ex.DEFAULT_MODES))
        else:
            name = TITLES[kind]
            fields, defaults, info = DJ_FIELDS[kind]
            self._add_option(box, "added", f"Hinzufügedatum aus {name} übernehmen, wenn es früher ist",
                             self._rb_default("added", True))
            self._add_option(box, "playlists", f"Playlists aus {name} übernehmen und aktualisieren",
                             self._rb_default("playlists", False))
            self._add_option(box, "bpm", f"BPM ({name} gewinnt)", self._rb_default("bpm", True))
            self._add_option(box, "key", f"Tonart ({name} gewinnt)", self._rb_default("key", True))
            self._add_option(box, "grid", "Beatgrid", self._rb_default("grid", True))
            self._add_option(box, "cues", "Hot Cues, Memory-Cues und Loops", self._rb_default("cues", True))
            self._add_option(box, "replace", "Vorhandene Raster und Cues ersetzen "
                             "(sonst nur bei Tracks, die noch keine haben)", self._rb_default("replace", False))
            box.append(self._modes_section(
                f"Was bei Abweichungen zwischen {name} und der Mediathek geschehen soll "
                f"(„Ersetzen“ löscht auch Werte, die in {name} leer sind; der Titel wird "
                f"nie geleert; bei den Exemplaren entspricht „Ersetzen“ „Leere füllen“). " + info,
                fields, f"sync_{kind}_modes", defaults))

        self._effects = _label()
        box.append(self._effects)

        self._details = Gtk.TextView(editable=False, cursor_visible=False, monospace=True,
                                     wrap_mode=Gtk.WrapMode.NONE)
        scroll = Gtk.ScrolledWindow(child=self._details, min_content_height=140,
                                    max_content_height=260, propagate_natural_height=True)
        expander = Gtk.Expander(label="Details (unklare Zuordnungen, Tracks ohne Treffer)", child=scroll)
        expander.connect("notify::expanded", lambda *_a: self._shrink())
        box.append(expander)

        buttons = Gtk.Box(spacing=8, halign=Gtk.Align.END)
        cancel = Gtk.Button(label="Abbrechen")
        cancel.connect("clicked", lambda _b: self.close())
        self._apply_button = Gtk.Button(label="Anwenden")
        self._apply_button.add_css_class("suggested-action")
        self._apply_button.connect("clicked", self._apply)
        buttons.append(cancel)
        buttons.append(self._apply_button)
        box.append(buttons)
        self.set_child(box)
        self.set_default_widget(self._apply_button)
        self._fill_details()
        self._refresh()

    def _mode_grid(self, fields, settings_key, defaults):
        """Tabelle „Feld: Ignorieren / Leere füllen / Ersetzen“ für die Felder eines Abgleichs."""
        grid = Gtk.Grid(column_spacing=12, row_spacing=4)
        saved_modes = self._settings.get(settings_key)
        saved_modes = saved_modes if isinstance(saved_modes, dict) else {}
        for row, (name, text, _t) in enumerate(fields):
            label = Gtk.Label(label=text, xalign=0, hexpand=True)
            choice = Gtk.DropDown.new_from_strings(["Ignorieren", "Leere füllen", "Ersetzen"])
            mode = saved_modes.get(name, defaults.get(name, "fill"))
            choice.set_selected(ex.MODES.index(mode) if mode in ex.MODES else 1)
            choice.connect("notify::selected", lambda *_a: self._refresh())
            grid.attach(label, 0, row, 1, 1)
            grid.attach(choice, 1, row, 1, 1)
            self._mode_boxes[name], self._mode_labels[name] = choice, label
        return grid

    def _modes_section(self, info, fields, settings_key, defaults, extra=None, extra_changed=None):
        """Der eine Bereich „Experteneinstellungen“ des Dialogs: Info-Text und Feld-Tabelle, dazu
        extra (z. B. die MP3-Korrektur). Zugeklappt nennt die Übersicht die geänderten Felder."""
        grid = self._mode_grid(fields, settings_key, defaults)
        self._mode_defaults = {name: defaults.get(name, "fill") for name, _t, _x in fields}
        section = self._expert.section(
            _label(info), grid, *([extra] if extra is not None else []),
            changed=lambda: (self._modes() != self._mode_defaults
                             or bool(extra_changed and extra_changed())))
        for choice in self._mode_boxes.values():
            self._expert.watch(choice, "notify::selected")
        return section

    def _modes(self):
        return {n: ex.MODES[c.get_selected()] for n, c in self._mode_boxes.items()}

    def _show_mode_counts(self, fields, notes, counts):
        changed = []
        for name, text, _t in fields:
            self._mode_labels[name].set_text(
                f"{text}: {notes['diffs'][name]} abweichend, {counts.get(name, 0)} werden geändert")
            if counts.get(name):
                changed.append(f"{text} {counts[name]}")
        # Übersicht, auch wenn die Feld-Tabelle zugeklappt ist
        self._field_summary = ("Geänderte Felder: " + " · ".join(changed)) if changed else \
            "Geänderte Felder: keine"

    def _rb_default(self, name, default):
        saved = self._settings.get(f"sync_{self.kind}")
        return bool(saved.get(name, default)) if isinstance(saved, dict) else default

    def _add_option(self, box, name, text, active):
        check = Gtk.CheckButton(label=text, active=active)
        check.connect("toggled", lambda _c: self._refresh())
        self._options[name] = check
        box.append(check)

    def options(self):
        return {name: check.get_active() for name, check in self._options.items()}

    # ---------- Anzeige ----------
    def _fill_details(self):
        lines = []
        if self.result.ambiguous:
            lines.append(f"Unklar zugeordnet ({len(self.result.ambiguous)}), werden nicht verändert:")
            for rec, tracks in self.result.ambiguous[:DETAIL_LIMIT]:
                lines.append(f"  {rec.artist} - {rec.title}  ({rec.path})")
                for t in tracks[:4]:
                    lines.append(f"      ? {t.artist} - {t.title}  ({t.path})")
            lines.append("")
        matched_ids = {t.id for t, _s, _h in self.result.matched.values()}
        ambiguous_ids = {t.id for _r, tracks in self.result.ambiguous for t in tracks}
        missing = [t for t in self.library.values()
                   if t.id not in matched_ids and t.id not in ambiguous_ids and not t.is_wanted()]
        self._missing = len(missing)
        self._lists = {"missing": [t.id for t in missing],                # für „Abgleich → …“
                       "ambiguous": [t.id for t in self.library.values() if t.id in ambiguous_ids]}
        if missing:
            lines.append(f"Tracks der Mediathek ohne Treffer in {TITLES[self.kind]} ({len(missing)}):")
            for t in missing[:DETAIL_LIMIT]:
                lines.append(f"  {t.artist} - {t.title}  ({t.origin or t.path})")
            if len(missing) > DETAIL_LIMIT:
                lines.append(f"  … und {len(missing) - DETAIL_LIMIT} weitere")
            lines.append("")
        if self.itunes is not None and self.itunes.purchase_problems:
            lines.append("datePurchased-Playlists mit unlesbarem Namen (übersprungen):")
            lines.extend("  " + name for name in self.itunes.purchase_problems[:DETAIL_LIMIT])
        self._static_lines = lines
        self._change_lines = []

    def _show_details(self):
        lines = self._change_lines + ([""] if self._change_lines else []) + self._static_lines
        self._details.get_buffer().set_text("\n".join(lines) or "Nichts Auffälliges.")

    def _refresh(self):
        opts = self.options()
        total = len(self.records)
        r = self.result
        by_track = ex.by_track(self.records, r)
        self._summary.set_text(
            f"{total} Einträge in {TITLES[self.kind]} gelesen.\n"
            f"Zugeordnet: {len(by_track)} Tracks der Mediathek (von {len(self.library)}) · "
            f"unklar: {len(r.ambiguous)} · nicht in der Mediathek: {len(r.unmatched)} · "
            f"Mediathek-Tracks ohne Treffer: {self._missing}")

        if self.kind == "itunes":
            self._changes, notes = ex.plan_itunes(
                self.records, r, self._modes(),
                added=opts["added"], format_of=importer.format_from_tag,
                new_copy=lambda fmt, label, catalog: Copy(
                    format=fmt, label=label, catalog_number=catalog))
            self._nodes = []
            if opts["playlists"]:
                mapping = {rid: t.id for rid, (t, _s, _h) in r.matched.items()}
                self._nodes = ex.playlist_nodes(self.itunes, mapping)
            counts = ex.count_kinds(self._changes)
            self._show_mode_counts(ex.TAG_FIELDS, notes, counts)
            lines = [f"Hinzufügedatum: {counts.get('added', 0)} · Kennungen: {counts.get('id', 0)}",
                     f"Ohne datePurchased-Playlist: {notes['no_purchase']} · "
                     f"ohne passendes Exemplar (Kaufdatum nicht setzbar): {notes['no_copy']}"]
            self._change_lines = change_lines(self._changes)
            self._add_playlist_diff(opts, lines)
            if notes["extras"]:
                self._change_lines += ["", "Exemplare, die iTunes nicht (mehr) nennt (bleiben bestehen):"]
                self._change_lines += ["  " + line for line in notes["extras"][:25]]
        else:
            name = TITLES[self.kind]
            plan = ex.plan_traktor if self.kind == "traktor" else ex.plan_rekordbox
            self._changes, notes = plan(
                self.records, r, lambda d: Cue.from_dict(d), bpm=opts["bpm"], key=opts["key"],
                grid=opts["grid"], cues=opts["cues"], replace=opts["replace"],
                shift=self._shift_for, modes=self._modes(), added=opts["added"],
                format_of=importer.format_from_tag,
                new_copy=lambda fmt, label, catalog: Copy(
                    format=fmt, label=label, catalog_number=catalog))
            self._nodes = []
            if opts["playlists"] and self.rekordbox is not None:
                mapping = {rid: t.id for rid, (t, _s, _h) in r.matched.items()}
                self._nodes = ex.rekordbox_playlist_nodes(self.rekordbox, mapping)
            counts = ex.count_kinds(self._changes)
            self._show_mode_counts(DJ_FIELDS[self.kind][0], notes, counts)
            lines = ["Weitere Änderungen an Tracks: " + " · ".join([
                f"BPM: {counts.get('bpm', 0)}", f"Tonart: {counts.get('key', 0)}",
                f"Raster: {counts.get('grid', 0)}", f"Cues: {counts.get('cues', 0)}",
                f"Hinzufügedatum: {counts.get('added', 0)}"]
                + ([f"Kennungen: {counts.get('id', 0)}"] if self.kind == "rekordbox" else []))]
            self._change_lines = change_lines(self._changes)
            self._add_playlist_diff(opts, lines)
            if notes["extras"]:
                self._change_lines += ["", f"Exemplare, die {name} nicht nennt (bleiben bestehen):"]
                self._change_lines += ["  " + line for line in notes["extras"][:25]]
            extra = []
            if notes["duplicates"]:
                extra.append(f"{notes['duplicates']} Tracks mit mehreren {name}-Einträgen "
                             f"(der mit dem besten Pfad, Raster und den meisten Cues gilt)")
            if notes["kept_grid"] or notes["kept_cues"]:
                extra.append(f"vorhandene Raster/Cues bleiben: {notes['kept_grid']}/{notes['kept_cues']}")
            if notes["skipped_marks"]:
                extra.append(f"{notes['skipped_marks']} Marker nicht übernommen "
                             f"(Fade/Load, mehr als 8 Hot oder Memory Cues)")
            lines.extend(extra)
        if self._field_summary:
            lines.insert(0, self._field_summary)
        diff = self._playlist_diff
        can_apply = bool(self._changes) or bool(
            diff and (diff.added or diff.updated or diff.removed or diff.folders_added))
        if not can_apply:
            lines.append("Nichts zu übernehmen: weder Tracks noch Playlists würden sich ändern – "
                         "deshalb ist „Anwenden“ gesperrt.")
        self._effects.set_text("\n".join(lines))
        self._show_details()
        self._apply_button.set_sensitive(can_apply)

    def _add_playlist_diff(self, opts, lines):
        """Was das Aktualisieren des Import-Ordners ändert: Zeile in der Übersicht, Details unten."""
        self._playlist_diff = None
        self._no_source_playlists = False
        if not opts["playlists"]:
            return
        if not self._source_has_playlists():
            # Ohne Playlists in der Quelle bleibt der Import-Ordner, wie er ist (sonst würde er geleert).
            self._no_source_playlists = True
            lines.append(f"Playlists: {SOURCE_FILES[self.kind]} enthält keine Playlists – "
                         f"„Abgleich → {ex.IMPORT_FOLDERS[self.kind]}“ bleibt unverändert.")
            return
        diff = ex.diff_playlists(self._existing, self._nodes)
        self._playlist_diff = diff
        folder = ex.IMPORT_FOLDERS[self.kind]
        lines.append(f"{diff.summary()} („Abgleich → {folder}“"
                     + (", wird angelegt)" if self._existing is None else ")"))
        if diff.lines:
            shown = diff.lines[:60]
            more = len(diff.lines) - len(shown)
            self._change_lines += ([""] if self._change_lines else []) + \
                [f"Playlists in „Abgleich → {folder}“ (+ neu, ~ andere Tracks, − entfernt):"] + \
                ["  " + line for line in shown] + ([f"  … und {more} weitere"] if more else [])

    def _source_has_playlists(self):
        """Enthält die Datei überhaupt Playlists (unabhängig von zugeordneten Tracks)?"""
        if self.kind == "itunes":
            return any(not p.special and not p.folder for p in self.itunes.playlists)
        def any_list(nodes):
            return any(n["type"] != "folder" or any_list(n["children"]) for n in nodes)
        return self.rekordbox is not None and any_list(self.rekordbox.playlists)

    def _shrink(self):
        """Nach dem Zuklappen wieder auf die nötige Höhe schrumpfen (sonst bleibt unten Leere)."""
        self.set_default_size(self.get_width(), -1)

    def _on_expert(self, expanded):
        self._shrink()
        self._settings[expert.KEY] = expanded           # wird mit dem nächsten Sichern gespeichert

    # ---------- Anwenden ----------
    def _shift_for(self, track):
        """Sekunden, um die Raster und Cues dieses Tracks verschoben werden (nur MP3)."""
        if self.kind == "rekordbox" and track.path.lower().endswith(".mp3"):   # später: früher setzen
            return -float(self._settings.get("mp3_offset_ms", MP3_OFFSET_MS)) / 1000.0
        return 0.0

    def can_apply(self):
        return self._apply_button.get_sensitive()

    def apply_silently(self):
        """Ohne Fenster anwenden (automatischer Abgleich). True, wenn es etwas zu übernehmen gab."""
        if not self.can_apply():
            self.destroy()
            return False
        self._apply(None)
        return True

    def _apply(self, _button):
        opts = self.options()
        if getattr(self, "_no_source_playlists", False):
            opts["playlists"] = False                   # Import-Ordner nicht leeren
        opts["lists"] = self._lists
        self._on_apply(self._changes, self._nodes, opts)
        self.close()


def change_lines(changes):
    """Die ersten Änderungen je Feld als Text: Titel (Artist): alt -> neu."""
    lines, shown = [], {}
    for c in changes:
        if c.kind in ("id",) or c.old is None and c.new is None:
            continue
        if shown.get(c.kind, 0) >= 25:
            continue
        shown[c.kind] = shown.get(c.kind, 0) + 1
        label = ex.FIELD_LABELS.get(c.kind, "Hinzufügedatum" if c.kind == "added" else c.kind)
        old, new = _shown(c.kind, c.old), _shown(c.kind, c.new)
        lines.append(f"{label}: „{old}“ -> „{new}“   [{c.track.artist} - {c.track.title}]")
    return ["Geplante Änderungen (je Feld die ersten 25):"] + lines if lines else []


def _shown(kind, value):
    """Wert für die Detailliste: Sterne bzw. Farbname statt Zahl bzw. Schlüssel."""
    if kind == "rating":
        return format_rating(value) or "keine"
    if kind == "color":
        return (color_label(value) or value) if value else "keine"
    return value or ""


# Zuletzt abgeglichene XML-Datei, ihr Änderungszeitpunkt beim Abgleich und was beim Start geschieht
XML_SETTING, MTIME_SETTING, AUTO_SETTING = "rekordbox_xml", "rekordbox_xml_mtime", "rekordbox_auto"
ITUNES_XML_SETTING, ITUNES_MTIME_SETTING, ITUNES_AUTO_SETTING = "itunes_xml", "itunes_xml_mtime", "itunes_auto"
TRAKTOR_XML_SETTING, TRAKTOR_MTIME_SETTING, TRAKTOR_AUTO_SETTING = "traktor_nml", "traktor_nml_mtime", "traktor_auto"
XML_KEYS = {"rekordbox": (XML_SETTING, MTIME_SETTING, AUTO_SETTING),
            "traktor": (TRAKTOR_XML_SETTING, TRAKTOR_MTIME_SETTING, TRAKTOR_AUTO_SETTING),
            "itunes": (ITUNES_XML_SETTING, ITUNES_MTIME_SETTING, ITUNES_AUTO_SETTING)}
# iTunes schreibt die XML bei jeder Wiedergabe neu, Traktor die collection.nml bei jedem Beenden:
# das Fenster käme fast bei jedem Start
AUTO_DEFAULTS = {"rekordbox": "ask", "traktor": "off", "itunes": "off"}
# "ask" (Name aus älteren Versionen): Abgleichfenster mit Vorschau öffnen
AUTO_MODES = (("off", "nicht prüfen"), ("ask", "mit Fenster abgleichen"), ("auto", "ohne Fenster abgleichen"))
XML_NAMES = {"rekordbox": "rekordbox.xml", "traktor": "collection.nml", "itunes": "iTunes-Mediathek"}


def auto_mode(settings, kind="rekordbox"):
    mode = (settings or {}).get(XML_KEYS[kind][2]) or AUTO_DEFAULTS[kind]
    return mode if mode in dict(AUTO_MODES) else AUTO_DEFAULTS[kind]


def saved_xml(settings, kind="rekordbox"):
    """Pfad der gemerkten XML-Datei (rekordbox.xml bzw. iTunes-Mediathek), wenn es sie noch gibt."""
    path = (settings or {}).get(XML_KEYS[kind][0]) or ""
    return path if path and os.path.isfile(path) else None


def xml_is_newer(settings, kind="rekordbox"):
    """Wurde die gemerkte XML-Datei seit dem letzten Abgleich geändert?"""
    path = saved_xml(settings, kind)
    if path is None:
        return False
    try:
        return os.path.getmtime(path) > float(settings.get(XML_KEYS[kind][1]) or 0) + 1
    except OSError:
        return False


def start(win, kind, library, show_info, on_apply, settings=None, existing_playlists=None,
          path=None, auto=False, on_unchanged=None):
    """Fragt nach der XML-Datei (oder nimmt path), liest und ordnet zu und zeigt die Vorschau.

    on_apply(kind, changes, nodes, options) wird nach „Anwenden“ aufgerufen;
    existing_playlists(kind) liefert den Baum des vorhandenen Import-Ordners (oder None).
    auto=True: ohne Fenster mit den gespeicherten Einstellungen anwenden. Gibt es nichts zu tun,
    wird on_unchanged(auto) aufgerufen. settings merkt sich Pfad und Stand der Datei."""
    settings = settings if settings is not None else {}
    dialog = Gtk.FileDialog(title=f"{TITLES[kind]}-Datei wählen")
    path_key, mtime_key, _auto = XML_KEYS[kind]
    if saved_xml(settings, kind):
        dialog.set_initial_file(Gio.File.new_for_path(saved_xml(settings, kind)))
    if kind == "traktor":
        xml = Gtk.FileFilter(name="Traktor-Sammlung (collection.nml)")
        xml.add_suffix("nml")
    else:
        xml = Gtk.FileFilter(name="XML-Dateien")
        xml.add_suffix("xml")
    filters = Gio.ListStore(item_type=Gtk.FileFilter)
    filters.append(xml)
    dialog.set_filters(filters)
    dialog.set_default_filter(xml)

    def chosen(dlg, result):
        try:
            path = dlg.open_finish(result).get_path()
        except GLib.Error:
            return
        if path:
            read(path)

    def read(path):
        wait = Gtk.Window(title="Bitte warten", transient_for=win, modal=True, deletable=False)
        spinner = Gtk.Spinner(spinning=True, margin_top=20, margin_bottom=8)
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6,
                          margin_start=30, margin_end=30, margin_bottom=20)
        content.append(spinner)
        content.append(Gtk.Label(label=f"Lese {TITLES[kind]}-Datei …"))
        wait.set_child(content)
        wait.present()
        box = {}

        try:
            mtime = os.path.getmtime(path)
        except OSError:
            mtime = 0

        def remember():
            settings[path_key] = path
            settings[mtime_key] = mtime

        def work():
            try:
                if kind == "itunes":
                    box["data"] = ex.read_itunes(path)
                elif kind == "traktor":
                    box["rekordbox"] = ex.read_traktor(path)
                else:
                    box["rekordbox"] = ex.read_rekordbox(path)
            except Exception as err:                    # defekte Datei, falsches Format …
                box["error"] = err
            GLib.idle_add(finished, priority=GLib.PRIORITY_DEFAULT)

        def finished():
            wait.close()
            if "error" in box:
                show_info("Datei nicht lesbar", f"{box['error']}")
                return GLib.SOURCE_REMOVE
            data = rekordbox = None
            if kind == "itunes":
                data = box["data"]
                records = data.records
            else:
                rekordbox = box["rekordbox"]
                records = rekordbox.records
            result = ex.match(records.values(), library.values())

            def applied(changes, nodes, options):
                remember()
                on_apply(kind, changes, nodes, options)

            window = SyncWindow(win, kind, records, result, library, applied,
                                itunes=data, settings=settings, rekordbox=rekordbox,
                                existing_playlists=existing_playlists(kind) if existing_playlists else None)
            settings[path_key] = path                   # beim nächsten Mal vorgeschlagen
            unchanged = not window.can_apply()
            if unchanged:
                remember()                              # nichts zu tun: dieser Stand ist abgeglichen
            if auto:
                window.apply_silently()
            else:
                window.present()
            if unchanged and on_unchanged:
                on_unchanged(auto)
            return GLib.SOURCE_REMOVE

        threading.Thread(target=work, daemon=True).start()

    if path:
        read(path)
    else:
        dialog.open(win, None, chosen)