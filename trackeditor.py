import dataclasses
import math
import os
from collections import namedtuple

import gi
gi.require_version("Gtk", "4.0")
from gi.repository import Gtk, Gdk, Gio, GLib, Pango

import beatgrid
import coverinput
import covers
import importer
import keys
import shortcuts
import suggest
from autolists import read_date
from models import (Copy, COLOR_VALUES, FORMATS, FORMAT_LABELS, RATING_MAX, STATUSES,
                    STATUS_LABELS, color_choices, format_bpm, format_rating, normalize_genres,
                    normalize_isrc, parse_genres)

# Art: text, genres, artists, key, int, float, bool, date, path, choice oder color (dann mit
# choices = [(Schlüssel, Beschriftung)] oder einer Funktion, die sie liefert; color zeigt vor der
# Beschriftung einen farbigen Punkt)
Field = namedtuple("Field", "name label kind single_only choices", defaults=(False, None))

RATING_CHOICES = [(n, format_rating(n) if n else "Keine") for n in range(RATING_MAX + 1)]

TRACK_FIELDS = [
    Field("title",        "Titel",           "text",   True),
    Field("artist",       "Artist",          "text"),
    Field("album_artist", "Album-Interpret", "text"),
    Field("artists",      "Künstler (einzeln)", "artists"),
    Field("album",        "Album",           "text"),
    Field("genre",        "Genre",           "genres"),
    Field("number",       "Track-Nr.",       "text",   True),
    Field("bpm",          "BPM",             "bpm"),
    Field("musical_key",  "Tonart",          "key"),
    Field("compilation",  "Compilation",     "bool"),
    Field("favorite",     "Favorit",         "bool"),
    Field("rating",       "Bewertung",       "choice", False, RATING_CHOICES),
    Field("color",        "Farbe",           "color",  False, color_choices),   # eigene Namen
    Field("year",         "Erscheinungsjahr", "year"),
    Field("isrc",         "ISRC",            "isrc"),
    Field("comment",      "Kommentar",       "multiline"),
    Field("tags",         "Tags",            "tags"),
    Field("date_added",   "Hinzugefügt",     "date"),
    Field("path",         "Audiodatei",      "path",   True),
]

COPY_FIELDS = [
    Field("format",           "Format",            "choice", False, FORMATS),
    Field("status",           "Status",            "choice", False, STATUSES),
    Field("date_purchased",   "Kaufdatum",         "date"),
    Field("price",            "Preis (€)",         "float"),
    Field("merchant",         "Händler",           "text"),
    Field("media_condition",  "Zustand Tonträger", "text"),
    Field("sleeve_condition", "Zustand Hülle",     "text"),
    Field("sale_value",       "Verkaufswert (€)",  "float"),
    Field("date_gone",        "Abgangsdatum",      "date"),
    Field("label",            "Label",             "text"),
    Field("catalog_number",   "Katalognummer",     "text"),
    Field("date_released",    "Erschienen (Ausgabe)", "date"),
    Field("position",         "Position",          "text"),
    Field("location",         "Standort",          "text"),
    Field("note",             "Notiz",             "text"),
]
# Für mehrere Tracks auf einmal: ohne die Position, die ist je Track eine andere
SHARED_COPY_FIELDS = [f for f in COPY_FIELDS if f.name != "position"]

DATE_HINT = "z. B. 2022, 11/2022, 5.11.22, Nov 2022, 2022-11-05 oder „gestern“"
HINTS = {
    "date": DATE_HINT,
    "year": "Jahr der Originalveröffentlichung",
    "isrc": "Kennung der Aufnahme, 12 Zeichen, z. B. DEA123456789 (Bindestriche werden entfernt)",
    "date_released": "Erscheinungsdatum dieser Ausgabe oder Pressung, " + DATE_HINT,
    "genres": "Mehrere Genres mit Semikolon trennen; das erste ist das Hauptgenre",
    "tags": "Mehrere Tags mit Semikolon trennen",
    "artists": "Einzelne Künstler mit Semikolon trennen, z. B. „Reemco Beekwilder; Tarkno“. "
               "Die Artist-Tabelle ordnet den Track jedem dieser Künstler zu; ist das Feld leer, "
               "gilt der Artist.",
    "number": "Auch Text ist möglich, z. B. A2",
    "key": "z. B. Am, F#, 8A oder 1m – wird im eingestellten Tonart-Format gespeichert",
    "media_condition": "z. B. Goldmine-Skala: M, NM, VG+, VG, G+, G, F, P",
    "position": "Stelle auf dieser Ausgabe, z. B. A1; steht in der Spalte „Nr.“ und auf Etiketten. Leer gilt die "
                "Track-Nr. Für eine ganze Platte: Rechtsklick im Inventar → Positionen eintragen …",
    "sleeve_condition": "z. B. Goldmine-Skala: M, NM, VG+, VG, G+, G, F, P",
    "date_gone": "Wann verkauft oder abgegeben, " + DATE_HINT,
}



def show_date_on_leave(entry, kind="date"):
    """Beim Verlassen des Feldes steht dort, wie das Datum verstanden wurde."""
    def leave(_controller):
        text = entry.get_text().strip()
        parsed = FieldForm._parse(kind, text)
        (entry.add_css_class if parsed is None else entry.remove_css_class)("error")
        if parsed is not None and parsed[1] != entry.get_text():
            entry.set_text(parsed[1])
    focus = Gtk.EventControllerFocus()
    focus.connect("leave", leave)
    entry.add_controller(focus)


def _money(value):
    return "" if value is None else f"{value:.2f}".replace(".", ",")


def copy_summary(copy):
    """Zwei Zeilen für die Exemplarliste: „Vinyl · Im Besitz“ und „R&S · RS 95 · 2022-11-05 · 25,00 €“."""
    title = f"{FORMAT_LABELS.get(copy.format, copy.format)} · {STATUS_LABELS.get(copy.status, copy.status)}"
    price = f"{_money(copy.price)} €" if copy.price is not None else ""
    return title, " · ".join(filter(None, (copy.label, copy.catalog_number, copy.date_purchased, price)))


class MultiLineEntry(Gtk.ScrolledWindow):
    """Mehrzeiliges Textfeld mit der Schnittstelle eines Gtk.Entry (get_text/set_text/set_placeholder_text)."""
    def __init__(self):
        super().__init__(hexpand=True, has_frame=True, min_content_height=64,
                         hscrollbar_policy=Gtk.PolicyType.NEVER)
        self._view = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR, accepts_tab=False,
                                  top_margin=4, bottom_margin=4, left_margin=6, right_margin=6)
        self.set_child(self._view)
        self.placeholder = None

    def get_text(self):
        buffer = self._view.get_buffer()
        return buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), False)

    def set_text(self, text):
        self._view.get_buffer().set_text(text or "")

    def set_placeholder_text(self, text):
        """Hinweis im leeren Feld; Gtk.TextView kennt das nicht von selbst."""
        if self.placeholder is None:
            self.placeholder = Gtk.Label(can_target=False, margin_start=6, css_classes=["dim-label"])
            self._view.add_overlay(self.placeholder, 0, 0)
            buffer = self._view.get_buffer()
            self.on_changed(lambda: self.placeholder.set_visible(buffer.get_char_count() == 0))
            self.placeholder.set_visible(buffer.get_char_count() == 0)
        self.placeholder.set_label(text)

    def on_changed(self, function):
        self._view.get_buffer().connect("changed", lambda _b: function())


class ClearSwitch:
    """Symbol rechts in einem Textfeld mit mehreren Werten: leert es beim Sichern bei allen, ein zweiter Klick nimmt das
    zurück. Solange Text im Feld steht, gilt der, und das Symbol ist weg."""

    def __init__(self, widget):
        self.cleared = False
        self._widget, self._button = widget, None
        self.holder = None                          # statt widget ins Formular setzen
        if isinstance(widget, MultiLineEntry):
            self._button = Gtk.Button(halign=Gtk.Align.END, valign=Gtk.Align.START, focusable=False, margin_top=2,
                                      margin_end=2, css_classes=["flat", "clear-switch"])
            self._button.connect("clicked", lambda _b: self.toggle())
            self.holder = Gtk.Overlay(child=widget)
            self.holder.add_overlay(self._button)
            widget.on_changed(self._typed)
        else:
            widget.connect("icon-press", lambda _e, _position: self.toggle())
            widget.connect("changed", lambda _e: self._typed())
        self._show()

    def toggle(self):
        self.cleared = not self.cleared
        self._show()

    def _typed(self):
        if self._widget.get_text():
            self.cleared = False
        self._show()

    def _show(self):
        self._widget.set_placeholder_text("(wird geleert)" if self.cleared else "(mehrere Werte)")
        icon = "edit-undo-symbolic" if self.cleared else "edit-clear-symbolic"
        tip = "Doch nicht leeren" if self.cleared else "Bei allen leeren (erst beim Sichern)"
        empty = not self._widget.get_text()
        if self._button is not None:
            self._button.set_icon_name(icon)
            self._button.set_tooltip_text(tip)
            self._button.set_visible(empty)
        else:
            end = Gtk.EntryIconPosition.SECONDARY
            self._widget.set_icon_from_icon_name(end, icon if empty else None)
            if empty:
                self._widget.set_icon_tooltip_text(end, tip)


class NameList(Gtk.Box):
    """Liste von Namen (Künstler, Genres): ein Eintrag je Zeile, Hinzufügen, Entfernen, Verschieben.
    get_text() liefert die Einträge mit Semikolon getrennt (wie die Felder `artists` und `genre`)."""

    WORDS = {   # Feldart -> (Platzhalter, Tooltip „hinzufügen“, Hinweis unter der Liste)
        "artists": ("Name des Künstlers", "Künstler hinzufügen", ""),
        "genres": ("Genre", "Genre hinzufügen", "Das oberste Genre ist das Hauptgenre."),
        "tags": ("Tag", "Tag hinzufügen", ""),
    }

    def __init__(self, names, kind="artists", on_entry=None):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6, hexpand=True)
        self._placeholder, add_tip, note = self.WORDS[kind]
        self._on_entry = on_entry or (lambda _entry: None)      # für jedes neue Textfeld (Vorschläge)
        self._list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE)
        scroll = Gtk.ScrolledWindow(child=self._list, min_content_height=110, has_frame=True,
                                    hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=False)
        self.append(scroll)

        buttons = Gtk.Box(spacing=6)
        for label, tip, handler in (("+", add_tip, self._on_add),
                                    ("−", "Ausgewählten entfernen", self._on_remove),
                                    ("↑", "Nach oben", lambda b: self._move(-1)),
                                    ("↓", "Nach unten", lambda b: self._move(1))):
            button = Gtk.Button(label=label, tooltip_text=tip)
            button.connect("clicked", handler)
            buttons.append(button)
        if note:
            hint = Gtk.Label(label=note, xalign=0, hexpand=True, margin_start=6)
            hint.add_css_class("dim-label")
            buttons.append(hint)
        self.append(buttons)
        self._fill(names)

    def _fill(self, names, select=None):
        while (row := self._list.get_row_at_index(0)) is not None:
            self._list.remove(row)
        for name in names:
            self._add_row(name)
        if select is not None:
            row = self._list.get_row_at_index(select)
            if row is not None:
                self._list.select_row(row)

    def _add_row(self, name=""):
        entry = Gtk.Entry(text=name, hexpand=True, has_frame=False,
                          placeholder_text=self._placeholder)
        row = Gtk.ListBoxRow(child=entry)
        focus = Gtk.EventControllerFocus()
        focus.connect("enter", lambda c, row=row: self._list.select_row(row))
        entry.add_controller(focus)
        self._list.append(row)
        self._on_entry(entry)
        return row, entry

    def _names(self):
        rows = []
        index = 0
        while (row := self._list.get_row_at_index(index)) is not None:
            rows.append(row.get_child().get_text())
            index += 1
        return rows

    def get_text(self):
        return "; ".join(name.strip() for name in self._names() if name.strip())

    def _on_add(self, _button):
        row, entry = self._add_row()
        self._list.select_row(row)
        entry.grab_focus()

    def _on_remove(self, _button):
        row = self._list.get_selected_row()
        if row is None:
            return
        index = row.get_index()
        self._list.remove(row)
        remaining = self._list.get_row_at_index(min(index, len(self._names()) - 1))
        if remaining is not None:
            self._list.select_row(remaining)

    def _move(self, step):
        row = self._list.get_selected_row()
        if row is None:
            return
        names = self._names()
        index = row.get_index()
        target = index + step
        if not 0 <= target < len(names):
            return
        names[index], names[target] = names[target], names[index]
        self._fill(names, select=target)


class FieldForm(Gtk.Grid):
    """Formular für die Felder eines oder mehrerer gleichartiger Objekte (Tracks oder Exemplare).

    Bei mehreren Objekten zeigen Felder mit unterschiedlichen Werten "(mehrere Werte)" bzw. einen
    unbestimmten Haken; collect() liefert nur die Felder, die der Nutzer geändert oder mit dem Symbol im Feld
    geleert hat (ClearSwitch). Felder mit
    single_only gibt es nur bei einem einzelnen Objekt.
    """

    def __init__(self, fields, objs, window):
        super().__init__(row_spacing=8, column_spacing=12, hexpand=True)
        self._window = window                # Elternfenster für die Dateiauswahl
        self._fields = []                    # (Field, Widget, Ausgangswert)
        self.clear_switches = {}             # Feldname -> ClearSwitch, nur bei mehreren Werten
        self._choices = {}                   # Feldname -> [(Schlüssel, Beschriftung)]
        known = {}                           # Vorschläge je Feld, siehe suggest.py
        multi = len(objs) > 1

        row = 0
        for field in fields:
            if field.single_only and multi:
                continue
            values = {getattr(o, field.name) for o in objs}
            mixed = len(values) > 1
            value = None if mixed else next(iter(values))
            holder = None

            if field.kind in ("choice", "color"):
                choices = list(field.choices() if callable(field.choices) else field.choices)
                if mixed:
                    choices.insert(0, (None, "(unverändert)"))      # None = nicht ändern
                    initial = None
                else:
                    if value not in [k for k, _ in choices]:
                        choices.insert(0, (value, value or "(keine)"))
                    initial = value
                self._choices[field.name] = choices
                widget = Gtk.DropDown.new_from_strings([lbl for _, lbl in choices])
                if field.kind == "color":
                    widget.set_factory(self._color_factory(choices))
                widget.set_selected([k for k, _ in choices].index(initial))
            elif field.kind in ("artists", "genres", "tags") and not mixed:
                initial = self._to_text(field.kind, value)
                widget = NameList(parse_genres(initial), field.kind,
                                  lambda entry, name=field.name: suggest.attach(entry, name, known))
            elif field.kind == "bool":
                widget = Gtk.CheckButton(halign=Gtk.Align.START)
                if mixed:
                    widget.set_inconsistent(True)                   # unbestimmt = nicht ändern
                    initial = None
                else:
                    widget.set_active(bool(value))
                    initial = bool(value)
                widget.connect("toggled", lambda w: w.set_inconsistent(False))
            elif field.kind == "multiline":
                widget = MultiLineEntry()
                initial = "" if mixed else str(value or "")
                widget.set_text(initial)
                if mixed:
                    widget.set_tooltip_text("Mehrere Werte – leer lassen, um nichts zu ändern")
                    switch = self.clear_switches[field.name] = ClearSwitch(widget)
                    holder = switch.holder
            else:
                widget = Gtk.Entry(hexpand=True, activates_default=True, width_chars=32)
                if mixed:
                    initial = ""
                    self.clear_switches[field.name] = ClearSwitch(widget)
                else:
                    initial = self._to_text(field.kind, value)
                    widget.set_text(initial)
                hint = HINTS.get(field.name) or HINTS.get(field.kind)
                if hint:
                    widget.set_tooltip_text(hint)
                if field.kind in ("date", "year"):
                    show_date_on_leave(widget, field.kind)
                elif field.kind in ("text", "genres", "artists", "tags"):
                    suggest.attach(widget, field.name, known, many=field.kind != "text")
                if field.kind == "path":
                    browse = Gtk.Button(label="…", tooltip_text="Datei wählen")
                    browse.connect("clicked", self._on_browse, widget)
                    holder = Gtk.Box(spacing=6)
                    holder.append(widget)
                    holder.append(browse)

            caption = Gtk.Label(label=field.label, xalign=1)
            if isinstance(widget, (NameList, MultiLineEntry)):
                caption.set_valign(Gtk.Align.START)
            self.attach(caption, 0, row, 1, 1)
            self.attach(holder or widget, 1, row, 1, 1)
            self._fields.append((field, widget, initial))
            row += 1

    @staticmethod
    def _color_factory(choices):
        """Einträge der Farbauswahl: farbiger Punkt (bei "Keine Farbe" ein Kreis) plus Name."""
        def bind(factory, item):
            key, label = choices[item.get_position()]
            value = COLOR_VALUES.get(key, "") if key is not None else ""
            if value:
                dot = f'<span foreground="{value}">●</span>'
            else:
                dot = "○" if key == "" else " "        # None = "(unverändert)"
            item.get_child().set_markup(f"{dot}  {GLib.markup_escape_text(label)}")

        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", lambda f, item: item.set_child(Gtk.Label(xalign=0)))
        factory.connect("bind", bind)
        return factory

    # ---------- Umwandlung Text <-> Wert ----------
    @staticmethod
    def _to_text(kind, value):
        if value is None:
            return ""
        if kind == "int":
            return str(value) if value else ""
        if kind == "float":
            return _money(value)
        if kind == "bpm":
            return format_bpm(value)
        if kind == "key":
            return keys.convert(value)
        return str(value)

    @staticmethod
    def _parse(kind, text):
        """(Wert, kanonischer Text) oder None bei ungültiger Eingabe."""
        if not text:
            return {"int": 0, "bpm": 0.0, "float": None}.get(kind, ""), ""
        if kind == "date":
            normalized = read_date(text)
            return None if normalized is None else (normalized, normalized)
        if kind == "isrc":
            normalized = normalize_isrc(text)
            return None if normalized is None else (normalized, normalized)
        if kind == "year":
            year = (read_date(text) or "")[:4]
            return (year, year) if year else None
        if kind in ("genres", "artists", "tags"):
            if kind == "tags":                    # "/" und "*" trennen in Rekordbox den Tag-Block
                text = text.replace("/", "-").replace("*", "")
            normalized = normalize_genres(text)
            return normalized, normalized
        if kind == "key":
            converted = keys.convert(text)
            return converted, converted
        if kind == "bpm":
            try:
                number = float(text.replace(",", "."))
            except ValueError:
                return None
            if not math.isfinite(number) or not 0 < number <= 400:
                return None
            number = round(number, 2)
            return number, format_bpm(number)
        if kind == "int":
            if not (text.isascii() and text.isdigit()):
                return None
            number = int(text)
            return number, (str(number) if number else "")
        if kind == "float":
            try:
                number = float(text.replace(",", "."))
            except ValueError:
                return None
            if not math.isfinite(number) or number < 0:
                return None
            return number, _money(number)
        return text, text

    # ---------- Auswerten ----------
    def collect(self):
        """Gibt (geänderte Felder als dict, alle Eingaben gültig?) zurück."""
        changes, valid = {}, True
        for field, widget, initial in self._fields:
            if field.kind in ("choice", "color"):
                value = self._choices[field.name][widget.get_selected()][0]
                if value != initial:
                    changes[field.name] = value
                continue
            if field.kind == "bool":
                if widget.get_inconsistent():                       # unberührt gelassen
                    continue
                if widget.get_active() != initial:
                    changes[field.name] = widget.get_active()
                continue

            text = widget.get_text().strip()
            widget.remove_css_class("error")
            parsed = self._parse(field.kind, text)
            if parsed is None or (field.kind == "path" and text and text != initial
                                  and not os.path.isfile(text)):
                widget.add_css_class("error")
                valid = False
                continue
            value, canonical = parsed
            switch = self.clear_switches.get(field.name)
            if canonical != initial or switch is not None and switch.cleared:
                changes[field.name] = value
        return changes, valid

    def focused(self):
        """Name des Textfeldes, in dem der Cursor steht, sonst None."""
        return next((field.name for field, widget, _i in self._fields
                     if isinstance(widget, Gtk.Entry) and widget.get_state_flags() & Gtk.StateFlags.FOCUS_WITHIN), None)

    def focus(self, name):
        for field, widget, _i in self._fields:
            if field.name == name:
                widget.grab_focus()

    def widget(self, name):
        return next(widget for field, widget, _initial in self._fields if field.name == name)

    def text(self, name):
        """Eingetragener Text eines Feldes."""
        return next(widget.get_text().strip() for field, widget, _i in self._fields if field.name == name)

    def _on_browse(self, button, entry):
        dialog = Gtk.FileDialog(title="Audiodatei wählen")
        path = entry.get_text().strip()
        if os.path.isfile(path):
            dialog.set_initial_file(Gio.File.new_for_path(path))
        elif os.path.isabs(path):                       # Datei fehlt: der nächste Ordner, den es noch gibt
            while not os.path.isdir(path) and os.path.dirname(path) != path:
                path = os.path.dirname(path)
            if os.path.isdir(path):                     # unter Windows kann das ganze Laufwerk fehlen
                dialog.set_initial_folder(Gio.File.new_for_path(path))

        def done(dlg, result):
            try:
                gfile = dlg.open_finish(result)
            except GLib.Error:                  # abgebrochen
                return
            path = gfile.get_path()
            if path:
                entry.set_text(path)

        dialog.open(self._window, None, done)


def _available_height(parent, reserve):
    """Höhe, die ein Dialog-Inhalt auf dem Bildschirm des Hauptfensters haben darf
    (Bildschirmhöhe minus `reserve` für Titelleiste, Reiter, Schaltflächen und Leisten)."""
    display = Gdk.Display.get_default()
    monitor = None
    surface = parent.get_surface() if parent is not None else None
    if display is not None and surface is not None:
        monitor = display.get_monitor_at_surface(surface)
    if monitor is None and display is not None and display.get_monitors().get_n_items():
        monitor = display.get_monitors().get_item(0)
    height = monitor.get_geometry().height if monitor is not None else 800
    return max(240, height - reserve)


def _scrolled(child, parent, reserve):
    """Scrollt `child` senkrecht, sobald es höher wird, als der Bildschirm Platz hat."""
    return Gtk.ScrolledWindow(child=child, propagate_natural_height=True,
                              propagate_natural_width=True,
                              hscrollbar_policy=Gtk.PolicyType.NEVER,
                              max_content_height=_available_height(parent, reserve))


def _wrap_dialog(window, content, on_ok, start=None, on_apply=None):
    """Setzt Inhalt plus Schaltflächen (Abbrechen/Sichern) und Escape-Taste in ein Fenster.
    start: ein Widget links in der Zeile der Schaltflächen (z. B. der Expertenschalter).
    on_apply: Knopf „Übernehmen“, der sichert und das Fenster offen lässt; True = übernommen."""
    cancel = Gtk.Button(label="Abbrechen")
    cancel.connect("clicked", lambda b: window.close())
    ok = Gtk.Button(label="Sichern")
    ok.add_css_class("suggested-action")
    ok.connect("clicked", lambda b: on_ok())
    buttons = Gtk.Box(spacing=8)
    if start is not None:
        buttons.append(start)
    buttons.append(Gtk.Box(hexpand=True))
    if on_apply is not None:
        done = Gtk.Label(label="Übernommen", css_classes=["dim-label"], opacity=0)      # Platz ist immer frei
        timer = [0]

        def hide():
            timer[0] = 0
            done.set_opacity(0)
            return GLib.SOURCE_REMOVE

        def apply(_button):
            if timer[0]:
                GLib.source_remove(timer[0])
                hide()
            if on_apply():
                done.set_opacity(1)
                timer[0] = GLib.timeout_add(2500, hide)
        take = Gtk.Button(label="Übernehmen", tooltip_text="Sichern und das Fenster offen lassen")
        take.connect("clicked", apply)
        buttons.append(done)
        buttons.append(cancel)
        buttons.append(take)
    else:
        buttons.append(cancel)
    buttons.append(ok)

    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16,
                  margin_top=16, margin_bottom=16, margin_start=16, margin_end=16)
    box.append(content)
    box.append(buttons)
    window.set_child(box)
    window.set_default_widget(ok)

    key_controller = Gtk.EventControllerKey()

    def on_key(controller, keyval, keycode, state):
        if keyval == Gdk.KEY_Escape:
            window.close()
            return True
        return False

    key_controller.connect("key-pressed", on_key)
    window.add_controller(key_controller)


def _show_error(window, message, detail=""):
    dialog = Gtk.AlertDialog()
    dialog.set_message(message)
    dialog.set_detail(detail)
    dialog.set_buttons(["OK"])
    dialog.show(window)


def number_hint(number):
    """Grau im leeren Feld „Position“: was dann gilt."""
    return f"wie Track-Nr.: {number.strip()}" if number.strip() else "z. B. A1"


class TrackEditor(Gtk.Window):
    """Bearbeitet einen oder mehrere Tracks.

    Ein Track: Reiter "Track" (mit Cover) und "Exemplare" (Liste, daneben das
    Formular des markierten). Mehrere Tracks: dieselben Reiter, ein Cover gilt für genau diese Tracks; Änderungen
    unter "Exemplare" gelten für alle des gewählten Formats und Status. Beim Sichern wird on_apply(changes) aufgerufen
    (Schlüssel wie bei Track.apply_changes: Track-Felder, "copies" oder "matching_copies"; bei neuen
    Tracks auch leer). Ein neu gewähltes Cover gilt für das Album: Im verwalteten Basis-Pfad
    `cover_base` wird es zur cover.png neben der Audiodatei, sonst kommt es in die eigene Ablage (Schlüssel
    "cover") und cover_for_album ist gesetzt. „Nur für diesen Track“ legt es immer in die Ablage.

    sound (siehe gridpage.GridPage): Ein einzelner Track bekommt damit den Reiter "Raster und Cues"; mit
    needs_check steht er nach einem Wechsel der Audiodatei zur Prüfung an, show_grid öffnet ihn gleich.
    Vor on_apply stehen grid_checked (Raster und Cues geprüft?), analyzed (Raster neu
    analysiert?) und open_deck (danach im Deck öffnen?) fest.

    siblings: (Tracks der angezeigten Liste, Stelle des bearbeiteten darin). Ein einzelner Track bekommt damit
    die Knöpfe „Voriger“ und „Nächster“: Sie sichern (on_apply, dabei ist stepping gesetzt), zeigen den anderen
    Track auf demselben Reiter und rufen on_step(Track). `tracks` sind immer die gerade gezeigten.
    needs_check(track): steht er zur Prüfung an?
    """

    def __init__(self, parent, tracks, on_apply, title=None, sound=None, needs_check=lambda _track: False,
                 show_grid=False, cover_base="", siblings=None, on_step=None, snap=True,
                 pause_decks=lambda: False, keys_of=shortcuts.default_keys):
        multi = len(tracks) > 1
        if title is None:
            title = f"{len(tracks)} Tracks bearbeiten" if multi else "Eigenschaften"
        super().__init__(title=title, transient_for=parent, modal=True)
        self.set_default_size(700, -1)
        self._parent, self._multi = parent, multi
        self._on_apply, self._on_step = on_apply, on_step
        self._sound, self._needs_check, self._snap = sound, needs_check, snap
        self._pause_decks, self._keys_of = pause_decks, keys_of
        self._cover_base = cover_base
        self._siblings, self._index = siblings or ([], 0)
        self.stepping = False
        self._grid_page = None
        self._holder = Gtk.Box()
        self._show(tracks, show_grid)

        self.connect("close-request", lambda _w: self._close_grid_page())
        if sound is not None and not multi:              # beim Blättern ist es jeweils ein anderer Reiter
            names = ("play_pause", "memory_add", "memory_prev", "memory_next", "hot_cue", "hot_cue_delete", "beat_back",
                     "beat_forward", "bar_back", "bar_forward", "downbeat", "snap", "zoom_in", "zoom_out")
            actions = {name: lambda key, name=name: self._grid_page.press(name, key) for name in names}
            actions["cue_button"] = (lambda _key: self._grid_page.cue_press(),
                                     lambda: self._grid_page is not None and self._grid_page.cue_release())
            shortcuts.attach(self, keys_of, actions,
                             lambda: self._grid_page is not None and self._grid_page.get_mapped())
        coverinput.add_paste_key(self, shortcuts.primary("v"), self._paste_cover)
        _wrap_dialog(self, self._holder, self._on_ok, start=self._build_steps() if len(self._siblings) > 1 else None)

    def _show(self, tracks, show_grid=False):
        """Inhalt für diese Tracks aufbauen."""
        parent, multi = self._parent, self._multi
        self.tracks = tracks
        self.grid_checked = self.open_deck = self.analyzed = False
        self._new_cover = None               # Bilddaten eines neu gewählten Covers (b"" = eigenes entfernen)
        self.cover_changed = self.cover_for_album = False

        self._form = FieldForm(TRACK_FIELDS, tracks, self)
        notebook = self._notebook = Gtk.Notebook(hexpand=True)
        reserve = 220                        # Titelleiste, Reiter, Schaltflächen, Ränder, Leisten
        page = Gtk.Box(spacing=16, margin_end=12)           # Platz für die Bildlaufleiste
        page.append(self._form)
        page.append(self._build_cover_box(tracks))
        notebook.append_page(_scrolled(page, parent, reserve), Gtk.Label(label="Track"))

        if multi:
            notebook.append_page(self._build_multi_copies_page(parent, reserve), Gtk.Label(label="Exemplare"))
        else:
            self._copies = [dataclasses.replace(c) for c in tracks[0].copies]   # Arbeitskopie
            notebook.append_page(self._build_copies_page(parent, reserve), Gtk.Label(label="Exemplare"))
            notebook.connect("switch-page", self._before_switch)
            notebook.connect_after("switch-page", self._after_switch)
            if self._sound is not None:
                self._add_grid_page(notebook, parent, reserve, show_grid)

        old = self._holder.get_first_child()
        if old is not None:
            self._holder.remove(old)
        self._holder.append(notebook)

    # ---------- Voriger und nächster Track ----------
    def _build_steps(self):
        self._previous = Gtk.Button(icon_name="go-previous-symbolic", focus_on_click=False,
                                    tooltip_text="Sichern und zum vorigen Track der Liste (Alt+↑)")
        self._next = Gtk.Button(icon_name="go-next-symbolic", focus_on_click=False,
                                tooltip_text="Sichern und zum nächsten Track der Liste (Alt+↓)")
        self._previous.connect("clicked", lambda _b: self._step(-1))
        self._next.connect("clicked", lambda _b: self._step(1))
        self._place = Gtk.Label()
        self._place.add_css_class("dim-label")
        keys = Gtk.ShortcutController(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        for key, delta in (("<Alt>Up", -1), ("<Alt>Down", 1)):
            keys.add_shortcut(Gtk.Shortcut(
                trigger=Gtk.ShortcutTrigger.parse_string(key),
                action=Gtk.CallbackAction.new(lambda _w, _a, delta=delta: self._step(delta) or True)))
        self.add_controller(keys)
        box = Gtk.Box(spacing=8)
        for widget in (self._previous, self._next, self._place):
            box.append(widget)
        self._update_steps()
        return box

    def _update_steps(self):
        self._previous.set_sensitive(self._index > 0)
        self._next.set_sensitive(self._index < len(self._siblings) - 1)
        self._place.set_label(f"{self._index + 1} von {len(self._siblings)}")
        self.set_title(f"Eigenschaften: {self.tracks[0].title}")

    def _step(self, delta):
        index = self._index + delta
        if not 0 <= index < len(self._siblings):
            return
        changes = self._collect()
        if changes is None:                              # ungültige Eingabe: hierbleiben
            return
        page, field = self._notebook.get_current_page(), self._form.focused()
        copy_field = self._copy_form.focused() if self._copy_form is not None else None
        self._close_grid_page()
        self.stepping = True
        self._on_apply(changes)
        self.stepping = False
        self._index = index
        self._show([self._siblings[index]])
        self._notebook.set_current_page(page)
        if field is not None:
            self._form.focus(field)
        elif copy_field is not None and self._copy_form is not None:
            self._copy_form.focus(copy_field)
        self._update_steps()
        if self._on_step is not None:
            self._on_step(self.tracks[0])

    # ---------- Raster und Cues (ein Track) ----------
    def _add_grid_page(self, notebook, parent, reserve, show):
        try:
            from gridpage import GridPage                # braucht numpy und Cairo
        except ImportError:
            return
        track = self.tracks[0]
        page = self._grid_page = GridPage(track, self._sound, self._save_and_open, self._needs_check(track), self._snap,
                                          self._pause_decks, self._keys_of)
        number = notebook.append_page(_scrolled(page, parent, reserve), Gtk.Label(label="Raster und Cues"))

        def switched(_notebook, _child, index):
            if index == number:                          # die gerade eingetragene Datei zeigen
                page.set_path(self._form.text("path"))
        notebook.connect("switch-page", switched)
        if show:
            notebook.set_current_page(number)

    def _close_grid_page(self):
        page, self._grid_page = self._grid_page, None
        if page is not None:
            page.close()
        return False

    def _save_and_open(self):
        self.open_deck = True
        self._on_ok()
        self.open_deck = False                           # nicht gesichert (ungültige Eingabe)

    # ---------- Cover ----------
    def _build_cover_box(self, tracks):
        track = tracks[0]
        self._cover = Gtk.Image(pixel_size=180)
        # Eigener Platzhalter statt eines Symbols aus dem Theme: sagt auch gleich, was hier geht
        self._no_cover = Gtk.Label(wrap=True, justify=Gtk.Justification.CENTER, max_width_chars=16,
                                   width_request=180, height_request=180, tooltip_text=coverinput.DROP_HINT,
                                   css_classes=["b2b-no-cover", "dim-label"])
        shown = {t.cover_path() for t in tracks}
        self._show_cover(covers.load_texture(track.cover_path()) if len(shown) == 1 else None,
                         "Kein Cover" if len(shown) == 1 else "Verschiedene Cover")

        choose = Gtk.Button(label="Cover wählen …")
        choose.connect("clicked", lambda b: coverinput.choose(self, self._cover_chosen, self._cover_failed))
        choose.set_tooltip_text(coverinput.DROP_HINT)
        self._cover.set_tooltip_text(coverinput.DROP_HINT)
        insert = Gtk.Button(label="Cover einfügen", tooltip_text="Ein kopiertes Bild aus der Zwischenablage")
        insert.connect("clicked", lambda b: self._paste_cover())
        self._cover_only = Gtk.CheckButton(label="Nur für diesen Track", active=self._multi or not track.album,
                                           halign=Gtk.Align.CENTER, visible=False)
        self._cover_hint = Gtk.Label(wrap=True, justify=Gtk.Justification.CENTER, max_width_chars=26, visible=False)
        self._cover_hint.add_css_class("dim-label")
        self._cover_only.connect("toggled", lambda _b: self._update_cover_hint())
        self._cover_remove = Gtk.Button(label="Eigenes Cover entfernen", visible=any(t.cover for t in tracks),
                                        tooltip_text="Dann gilt wieder die cover.png im Ordner der Datei "
                                                     "oder das Bild eines Exemplars")
        self._cover_remove.connect("clicked", lambda _b: self._remove_cover())

        self._shown_cover = track.cover_path() if len(shown) == 1 else ""
        self._cover_folder = Gtk.CheckButton()
        self._cover_folder.set_child(Gtk.Label(label="Auch als cover.png in den Albumordner", wrap=True, xalign=0,
                                               max_width_chars=20))
        self._cover_folder.connect("toggled", lambda _b: self._update_folder_option())
        self._folder_hint = Gtk.Label(wrap=True, justify=Gtk.Justification.CENTER, max_width_chars=26, visible=False,
                                      css_classes=["dim-label"])
        self._update_folder_option()

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, valign=Gtk.Align.START)
        coverinput.add_drop(box, lambda value, _x, _y: coverinput.read_value(
            value, self._cover_chosen, self._cover_failed))
        for widget in (self._cover, self._no_cover, choose, insert, self._cover_only, self._cover_hint,
                       self._cover_folder, self._folder_hint, self._cover_remove):
            box.append(widget)
        return box

    def _cover_managed(self, path):
        """Liegt die Audiodatei im verwalteten Basis-Pfad? Dort gehört das Bild als cover.png daneben."""
        return bool(path and self._cover_base) and importer._inside(path, self._cover_base)

    def _update_folder_option(self):
        """Das Häkchen gibt es nur, wo ein Bild da ist, das nicht ohnehin die cover.png des Ordners ist."""
        folders = covers.folders_of(self.tracks)
        if self._new_cover:
            possible = self._multi or self._cover_only.get_active() or not self._cover_managed(self.tracks[0].path)
        else:
            possible = self._new_cover is None and self._shown_cover and any(
                os.path.join(folder, covers.COVER_NAME) != self._shown_cover for folder in folders)
        self._cover_folder.set_visible(bool(possible and folders))
        there = sum(os.path.exists(os.path.join(folder, covers.COVER_NAME)) for folder in folders)
        self._folder_hint.set_label(
            ("gilt dort für alle Tracks im Ordner" if len(folders) == 1 else f"{len(folders)} Ordner")
            + ("; ersetzt die vorhandene cover.png" if there else ""))
        self._cover_folder.set_tooltip_text("\n".join(folders[:8]))
        self._folder_hint.set_visible(self._cover_folder.get_visible() and self._cover_folder.get_active())

    def _update_cover_hint(self):
        self._update_folder_option()
        if self._multi:
            self._cover_hint.set_label(f"gilt für die {len(self.tracks)} markierten Tracks")
            self._cover_hint.set_visible(True)
            return
        managed = self._cover_managed(self._form.text("path"))
        self._cover_hint.set_label(
            "gilt nur für diesen Track" if self._cover_only.get_active() else
            "wird als cover.png im Ordner der Audiodatei gespeichert und gilt für alle Tracks darin" if managed else
            "gilt für alle Tracks des Albums; Deine Musikordner bleiben unverändert")
        self._cover_hint.set_visible(True)

    def _paste_cover(self):
        coverinput.paste(self, self._cover_chosen, self._cover_failed)

    def _cover_failed(self, text):
        _show_error(self, "Cover nicht übernommen", text)

    def _cover_chosen(self, data):
        self._new_cover = data
        self._show_cover(coverinput.texture_of(data))
        self._cover_only.set_visible(not self._multi)
        self._cover_remove.set_visible(False)
        self._update_cover_hint()

    def _remove_cover(self):
        self._new_cover = b""
        self._show_cover(None)
        self._cover_remove.set_visible(False)
        self._update_folder_option()
        self._cover_hint.set_label("wird beim Sichern entfernt")
        self._cover_hint.set_visible(True)

    def _save_cover(self, path):
        """Das gewählte Bild ablegen; gibt den neuen Wert für Track.cover zurück. Wirft OSError."""
        if not self._new_cover:
            return ""
        only = self._cover_only.get_active()
        if not only and self._cover_managed(path):
            covers.save_cover_bytes(self._new_cover, os.path.dirname(path))
            return ""                                    # es gilt die cover.png
        name = covers.store(self._new_cover)
        self.cover_for_album = not only
        return name

    def _show_cover(self, texture, missing="Kein Cover"):
        self._cover.set_from_paintable(texture)
        self._cover.set_visible(texture is not None)
        self._no_cover.set_label(f"{missing}\n\nBild hierher ziehen oder mit "
                                 f"{shortcuts.pretty(shortcuts.primary('v'))} einfügen")
        self._no_cover.set_visible(texture is None)

    # ---------- Exemplare mehrerer Tracks ----------
    def _build_multi_copies_page(self, parent, reserve):
        """Auswahl nach Format und Status; das Formular gilt für alle passenden Exemplare."""
        self._fmt_choices = [(None, "alle")] + list(FORMATS)
        self._status_choices = [(None, "alle")] + list(STATUSES)
        self._fmt_pick = Gtk.DropDown.new_from_strings([lbl for _k, lbl in self._fmt_choices])
        self._status_pick = Gtk.DropDown.new_from_strings([lbl for _k, lbl in self._status_choices])
        row = Gtk.Box(spacing=8)
        for text, widget in (("Ändern für: Format", self._fmt_pick), ("Status", self._status_pick)):
            row.append(Gtk.Label(label=text))
            row.append(widget)
        self._match_label = Gtk.Label(xalign=0, wrap=True)
        self._match_label.add_css_class("dim-label")
        self._copy_scroller = _scrolled(Gtk.Box(), parent, reserve + 70)
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, margin_top=8, margin_start=8)
        for widget in (row, self._match_label, self._copy_scroller):
            page.append(widget)
        for widget in (self._fmt_pick, self._status_pick):
            widget.connect("notify::selected", lambda *_a: self._update_copy_form())
        self._update_copy_form()
        return page

    def _copy_filter(self):
        return (self._fmt_choices[self._fmt_pick.get_selected()][0],
                self._status_choices[self._status_pick.get_selected()][0])

    def _update_copy_form(self):
        fmt, status = self._copy_filter()
        copies = [c for t in self.tracks for c in t.copies_matching(fmt, status)]
        tracks = sum(1 for t in self.tracks if t.copies_matching(fmt, status))
        if copies:
            self._match_label.set_label(
                f"Betrifft {len(copies)} Exemplar{'' if len(copies) == 1 else 'e'} in "
                f"{tracks} Track{'' if tracks == 1 else 's'}. Geändert werden nur die Felder, "
                "die du anfasst. Wird ein Exemplar abgegeben (verkauft, verschenkt …) und hat "
                "kein Abgangsdatum, gilt heute.")
        else:
            self._match_label.set_label("Keine passenden Exemplare in den markierten Tracks.")
        self._copy_form = FieldForm(SHARED_COPY_FIELDS, copies or [Copy()], self)
        self._copy_form.set_sensitive(bool(copies))
        self._copy_count = len(copies)
        self._copy_scroller.set_child(self._copy_form)

    # ---------- Exemplare (ein Track): links die Liste, rechts das Formular des markierten ----------
    def _build_copies_page(self, parent, reserve):
        self._list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.BROWSE)
        self._shown = None                               # das Exemplar im Formular
        self._keep = None                                # Zeile, die beim Wechsel des Reiters markiert bleibt
        scroll = Gtk.ScrolledWindow(child=self._list, has_frame=True, vexpand=True, width_request=250,
                                    hscrollbar_policy=Gtk.PolicyType.NEVER)
        buttons = Gtk.Box(spacing=6)
        self._copy_buttons = []                          # nur mit einem markierten Exemplar
        for icon, tip, callback in (("list-add-symbolic", "Exemplar hinzufügen", self._add_copy),
                                    ("edit-copy-symbolic", "Exemplar duplizieren", self._duplicate_copy),
                                    ("list-remove-symbolic", "Exemplar entfernen", self._remove_copy),
                                    ("go-up-symbolic", "Nach oben", lambda: self._move_copy(-1)),
                                    ("go-down-symbolic", "Nach unten", lambda: self._move_copy(1))):
            button = Gtk.Button(icon_name=icon, tooltip_text=tip)
            button.connect("clicked", lambda _b, callback=callback: callback())
            buttons.append(button)
            if callback != self._add_copy:
                self._copy_buttons.append(button)
        hint = Gtk.Label(label="Das erste Exemplar im Besitz bestimmt Label, Katalognummer "
                               "und Datum in der Tabelle.", xalign=0, wrap=True, max_width_chars=30)
        hint.add_css_class("dim-label")

        left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, hexpand=False)
        for widget in (scroll, buttons, hint):
            left.append(widget)
        self._copy_scroller = _scrolled(Gtk.Box(), parent, reserve + 16)
        self._copy_scroller.set_hexpand(True)
        page = Gtk.Box(spacing=16, margin_top=8, margin_bottom=8, margin_start=8)
        page.append(left)
        page.append(self._copy_scroller)
        self._refresh_copies(0)
        self._list.connect("row-selected", self._on_copy_selected)
        return page

    def _refresh_copies(self, select):
        """Liste neu füllen und das Exemplar an dieser Stelle zeigen."""
        self._shown = None
        while (row := self._list.get_row_at_index(0)) is not None:
            self._list.remove(row)
        for copy in self._copies:
            self._list.append(self._copy_row(copy))
        if self._copies:
            self._list.select_row(self._list.get_row_at_index(min(select, len(self._copies) - 1)))
        self._show_copy()

    @staticmethod
    def _copy_row(copy):
        title, details = copy_summary(copy)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, margin_top=6, margin_bottom=6, margin_start=8,
                      margin_end=8)
        for text in filter(None, (title, details)):
            box.append(Gtk.Label(label=text, xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR,
                                 max_width_chars=30, css_classes=[] if text is title else ["dim-label"]))
        return box

    def _show_copy(self):
        index = self._selected_index()
        for button in self._copy_buttons:
            button.set_sensitive(index is not None)
        if index is None:
            self._shown = self._copy_form = None
            self._copy_scroller.set_child(Gtk.Label(label="Noch kein Exemplar", css_classes=["dim-label"],
                                                    width_chars=48))
            return
        self._shown = self._copies[index]
        self._untouched = dataclasses.replace(self._shown)
        self._copy_form = FieldForm(COPY_FIELDS, [self._shown], self)
        self._copy_form.set_margin_end(12)               # Platz für die Bildlaufleiste
        self._show_number()
        self._copy_scroller.set_child(self._copy_form)

    def _show_number(self):
        """Grau im leeren Feld „Position“ steht die Track-Nr.; sie gilt dann."""
        if self._copy_form is not None and not self._multi:
            self._copy_form.widget("position").set_placeholder_text(number_hint(self._form.text("number")))

    def _before_switch(self, *_args):
        """Beim Wechsel zum Reiter „Exemplare“ setzt GTK den Fokus in die Liste und markiert dabei andere Zeilen."""
        self._keep = self._selected_index()
        self._show_number()

    def _after_switch(self, *_args):
        keep, self._keep = self._keep, None
        if keep is not None and keep != self._selected_index():
            self._list.select_row(self._list.get_row_at_index(keep))

    def _on_copy_selected(self, _list, row):
        if self._keep is not None or self._shown is None or row is None or self._copies[row.get_index()] is self._shown:
            return
        before = self._list.get_row_at_index(
            next(i for i, copy in enumerate(self._copies) if copy is self._shown))
        if self._take_copy():
            before.set_child(self._copy_row(self._shown))
            self._show_copy()
        else:                                            # ungültige Eingabe: erst berichtigen
            self._list.select_row(before)

    def _take_copy(self):
        """Eingaben des Formulars in die Arbeitskopie übernehmen; False, wenn etwas nicht stimmt."""
        if self._shown is None:
            return True
        changes, valid = self._copy_form.collect()
        if valid:                                        # vom Stand beim Zeigen aus: auch Zurückgenommenes stimmt
            for part in dataclasses.fields(self._shown):
                setattr(self._shown, part.name, getattr(self._untouched, part.name))
            self._shown.apply(changes)
        return valid

    def _selected_index(self):
        row = self._list.get_selected_row()
        return None if row is None else row.get_index()

    def _insert_copy(self, index, copy):
        self._copies.insert(index, copy)
        self._refresh_copies(index)
        self._copy_form.focus("format")

    def _add_copy(self):
        if self._take_copy():
            self._insert_copy(len(self._copies), Copy())

    def _duplicate_copy(self):
        """Eine Kopie des markierten Exemplars direkt dahinter."""
        if self._take_copy():
            index = self._selected_index()
            self._insert_copy(index + 1, dataclasses.replace(self._copies[index], uid="", discogs_id="",
                                                             discogs_fixed=False))   # ein anderes Exemplar

    def _remove_copy(self):
        index = self._selected_index()
        del self._copies[index]
        self._refresh_copies(index)

    def _move_copy(self, delta):
        index = self._selected_index()
        target = index + delta
        if 0 <= target < len(self._copies) and self._take_copy():
            self._copies[index], self._copies[target] = self._copies[target], self._copies[index]
            self._refresh_copies(target)

    # ---------- Sichern ----------
    def _on_ok(self):
        changes = self._collect()
        if changes is not None:
            self.close()
            self._on_apply(changes)

    def _collect(self):
        """Änderungen für on_apply oder None, wenn etwas nicht stimmt. Ein neues Cover ist danach abgelegt."""
        changes, valid = self._form.collect()
        if self._multi:
            copy_changes, copy_valid = self._copy_form.collect()
            valid = valid and copy_valid
        else:
            if not self._take_copy():                    # sonst bliebe unklar, warum nichts geschieht
                self._notebook.set_current_page(1)
                valid = False
            elif not valid and self._notebook.get_current_page() == 1:
                self._notebook.set_current_page(0)
        if not valid:
            return None

        if self._multi:
            if copy_changes and self._copy_count:
                fmt, status = self._copy_filter()
                changes["matching_copies"] = (fmt, status, copy_changes)
            if self._new_cover is not None:              # genau die markierten Tracks: eigene Ablage, keine cover.png
                try:
                    changes["cover"] = covers.store(self._new_cover) if self._new_cover else ""
                except OSError as err:
                    _show_error(self, "Cover konnte nicht gespeichert werden", str(err))
                    return None
                self.cover_changed = True
        else:
            if self._copies != self.tracks[0].copies:
                changes["copies"] = self._copies
            if self._grid_page is not None:
                self._grid_page.set_path(self._form.text("path"))
                self.grid_checked = self._grid_page.checked
                self.analyzed = self._grid_page.analyzed
                moved = self._grid_page.changes()
                if moved.get("grid") and changes.get("bpm"):         # von Hand eingetragenes Tempo gilt auch hier
                    moved["grid"] = beatgrid.with_bpm(moved["grid"], changes["bpm"], moved["grid"]["offset"])
                changes.update(moved)
            if self._new_cover is not None:
                # Pfad der Audiodatei: ein im selben Dialog geänderter Pfad gilt schon
                try:
                    name = self._save_cover(changes.get("path", self.tracks[0].path))
                except OSError as err:
                    _show_error(self, "Cover konnte nicht gespeichert werden", str(err))
                    return None
                if name != self.tracks[0].cover:
                    changes["cover"] = name
                self.cover_changed = True
        if self._cover_folder.get_visible() and self._cover_folder.get_active():
            try:
                path = changes.get("path")               # im selben Dialog geändert
                covers.copy_to_folders(self._new_cover or self._shown_cover,
                                       [os.path.dirname(path)] if path else covers.folders_of(self.tracks))
            except OSError as err:
                _show_error(self, "Cover konnte nicht kopiert werden", str(err))
                return None
            self.cover_changed = True
        return changes