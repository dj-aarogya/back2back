"""Dialoge des Inventars: „Abgeben …“ und „Bearbeiten …“ für markierte Album-Exemplare.
Die Logik steht in inventory.py."""
import datetime
import math

import gi
gi.require_version("Gtk", "4.0")
from gi.repository import Gtk, Pango

import discogs
import inventory
from autolists import read_date
from models import FORMAT_LABELS, GONE_STATUSES, STATUS_LABELS, split_amount
from trackbrowser import natural_key
from trackeditor import (DATE_HINT, SHARED_COPY_FIELDS, FieldForm, _scrolled, _wrap_dialog, number_hint,
                         show_date_on_leave)


def _money(value):
    return f"{value:.2f}".replace(".", ",")


def parse_money(text):
    """(Betrag oder None, gültig?) aus "12,50", "1.234,50", "12.5" oder leer."""
    text = (text or "").replace("€", "").strip()
    if not text:
        return None, True
    try:
        number = float(text.replace(".", "").replace(",", ".") if "," in text else text)
    except ValueError:
        return None, False
    return (number, True) if math.isfinite(number) and number >= 0 else (None, False)


class DisposeDialog(Gtk.Window):
    """Abgeben: Status, Abgangsdatum, Restbetrag (verteilt auf Zeilen ohne eigenen Wert), Notiz.
    on_done(plan) bekommt [(Exemplar, Werte)] (siehe inventory.dispose_plan)."""

    def __init__(self, parent, resolved, on_done):
        super().__init__(title="Exemplare abgeben", transient_for=parent, modal=True, resizable=False)
        self._resolved, self._on_done = resolved, on_done
        self._status_choices = [(s, STATUS_LABELS[s]) for s in GONE_STATUSES]
        self._status = Gtk.DropDown.new_from_strings([lbl for _k, lbl in self._status_choices])
        self._date = Gtk.Entry(text=datetime.date.today().isoformat(), activates_default=True,
                               tooltip_text=DATE_HINT + "; leer = unbekannt")
        show_date_on_leave(self._date)
        self._rest = Gtk.Entry(activates_default=True, placeholder_text="z. B. 50",
                               tooltip_text="Wird auf die Exemplare ohne eigenen Wert aufgeteilt")
        self._note = Gtk.Entry(activates_default=True, placeholder_text="z. B. an Tom, Flohmarkt",
                               tooltip_text="Wird an eine vorhandene Notiz angehängt")
        grid = Gtk.Grid(row_spacing=8, column_spacing=12)
        self._rest_widgets = []
        rows = (("Neuer Status", self._status), ("Abgangsdatum", self._date),
                ("Restbetrag (€)", self._rest), ("Notiz", self._note))
        for row, (text, widget) in enumerate(rows):
            caption = Gtk.Label(label=text, xalign=1)
            grid.attach(caption, 0, row, 1, 1)
            grid.attach(widget, 1, row, 1, 1)
            if widget is self._rest:
                self._rest_widgets = [caption, widget]
        self._info = Gtk.Label(xalign=0, wrap=True, max_width_chars=60)
        self._info.add_css_class("dim-label")
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        content.append(grid)
        content.append(self._info)
        _wrap_dialog(self, content, self._on_ok)
        self.get_default_widget().set_label("Abgeben")
        self._status.connect("notify::selected", lambda *_a: self._update())
        self._rest.connect("changed", lambda *_a: self._update())
        self._update()

    def _status_key(self):
        return self._status_choices[self._status.get_selected()][0]

    def _update(self):
        copies = sum(len(u) for _e, _g, u in self._resolved)
        without = sum(len(u) for e, _g, u in self._resolved if e["value"] is None)
        sold = self._status_key() == "sold"
        for widget in self._rest_widgets:
            widget.set_visible(sold and without > 0)
        self._rest_widgets[0].set_label("Restbetrag (€)" if copies - without else "Gesamtbetrag (€)")
        tracks = sum(len(unit) for _e, _g, found in self._resolved for unit in found)
        text = (f"{copies} Album-Exemplar{'' if copies == 1 else 'e'} "
                f"({tracks} Exemplar-Einträge an den Tracks).")
        if sold:
            fixed = sum(e["value"] * len(u) for e, _g, u in self._resolved if e["value"] is not None)
            if copies - without:
                text += f" {copies - without} mit eigenem Wert (zusammen {_money(fixed)} €)."
            rest, ok = parse_money(self._rest.get_text())
            if without and ok and rest is not None:
                shares = split_amount(rest, without)
                low, high = min(shares), max(shares)
                each = _money(low) if low == high else f"{_money(low)}–{_money(high)}"
                text += (f" Die übrigen {without} bekommen je {each} €;" if without > 1
                         else f" Das übrige bekommt {each} €;") + f" Summe {_money(fixed + rest)} €."
            elif without:
                text += f" {without} ohne Wert" + (" (Restbetrag wird auf sie aufgeteilt)." if copies - without
                                                   else " (ein Gesamtbetrag wird aufgeteilt).")
        text += " Der Standort wird dabei geleert."
        self._info.set_label(text)

    def _on_ok(self):
        date_text = self._date.get_text().strip()
        date = read_date(date_text) if date_text else ""
        self._date.remove_css_class("error")
        self._rest.remove_css_class("error")
        if date is None:
            self._date.add_css_class("error")
            return
        status = self._status_key()
        rest, ok = parse_money(self._rest.get_text())
        if status == "sold" and not ok:
            self._rest.add_css_class("error")
            return
        plan = inventory.dispose_plan(self._resolved, status, date, rest,
                                       self._note.get_text().strip())
        self.close()
        self._on_done(plan)


class CopiesEditor(Gtk.Window):
    """Bearbeiten: ein Formular für alle markierten Exemplare; on_done(Änderungen)."""

    def __init__(self, parent, copies, on_done, albums=0):
        super().__init__(title=f"{albums} Album-Exemplar{'' if albums == 1 else 'e'} bearbeiten",
                         transient_for=parent, modal=True)
        self.set_default_size(640, -1)
        self._on_done = on_done
        self._form = FieldForm(SHARED_COPY_FIELDS, copies, self)
        hint = Gtk.Label(xalign=0, wrap=True, label=(
            f"Gilt für alle {len(copies)} Exemplar-Einträge an den Tracks. Geändert werden nur die "
            "Felder, die du anfasst. Ein abgegebenes Exemplar bekommt ohne Abgangsdatum das "
            "von heute."))
        hint.add_css_class("dim-label")
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        box.append(hint)
        box.append(_scrolled(self._form, parent, 220))
        _wrap_dialog(self, box, self._on_ok)

    def _on_ok(self):
        changes, valid = self._form.collect()
        if not valid:
            return
        self.close()
        if changes:
            self._on_done(changes)


class DiscogsLinkDialog(Gtk.Window):
    """Welche Ausgabe bei Discogs ist dieses Album-Exemplar? on_done() nach einer Änderung."""

    def __init__(self, parent, unit, on_done):
        super().__init__(title="Discogs-Ausgabe zuordnen", transient_for=parent, modal=True)
        self.set_default_size(560, -1)
        self._unit, self._on_done = unit, on_done
        release_id = unit.value("discogs_id") or ""
        self._before = release_id
        fixed = any(c.discogs_fixed for c in unit.copies)

        def text(label, dim=False):
            return Gtk.Label(label=label, xalign=0, wrap=True, css_classes=["dim-label"] if dim else [])
        facts = [f for f in (FORMAT_LABELS.get(unit.format, unit.format), unit.value("label"),
                             unit.value("catalog_number"), unit.value("date_released")) if f]
        self._auto = Gtk.CheckButton(label="Automatisch: „Discogs-Sammlung übernehmen“ ordnet zu")
        self._this = Gtk.CheckButton(label="Diese Ausgabe, bleibt beim Abgleich:", group=self._auto)
        self._none = Gtk.CheckButton(label="Keine: auch beim Abgleich nicht zuordnen", group=self._auto)
        self._entry = Gtk.Entry(hexpand=True, margin_start=28, activates_default=True,
                                text=discogs.page_url(release_id) if release_id else "",
                                placeholder_text="Link der Ausgabe oder ihre Nummer")
        self._hint = text("", dim=True)
        self._hint.set_margin_start(28)
        search = Gtk.LinkButton(uri=discogs.search_url(f"{unit.artist} {unit.title}"), label="Auf Discogs suchen",
                                halign=Gtk.Align.START, margin_start=18)
        count = sum(bool(c.position) for c in unit.copies)
        self._clear = Gtk.CheckButton(label=f"Positionen (A1, B2 …) dieser Platte leeren ({count}), "
                                      "damit sie neu geholt werden", active=True)
        self._has_positions = bool(count)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        for child in (Gtk.Label(label=f"{unit.artist} – {unit.title}", xalign=0, wrap=True, css_classes=["heading"]),
                      text(" · ".join(facts), dim=True), self._auto, self._this, self._entry, self._hint, search,
                      self._none, self._clear):
            box.append(child)
        (self._none if fixed and not release_id else self._this if release_id else self._auto).set_active(True)
        _wrap_dialog(self, box, self._on_ok)
        self._entry.connect("changed", lambda *_a: (self._this.set_active(True), self._update()))
        for button in (self._auto, self._this, self._none):
            button.connect("toggled", lambda *_a: self._update())
        self._update()

    def _choice(self):
        """(Kennung, festgelegt?), None bei einer unlesbaren Eingabe."""
        if self._none.get_active():
            return "", True
        if self._auto.get_active():
            return self._before, False
        release_id = discogs.parse_id(self._entry.get_text())
        return (release_id, True) if release_id else None

    def _update(self):
        choice, text = self._choice(), self._entry.get_text()
        master = "/master/" in text
        self._hint.set_label("Das ist die Übersicht aller Ausgaben (Master). Bitte dort Deine Ausgabe öffnen und "
                             "deren Link nehmen." if master else
                             "Den Link aus der Adresszeile des Browsers einfügen, z. B. discogs.com/release/249504."
                             if choice is None else "")
        self._hint.set_visible(bool(self._hint.get_label()))
        self.get_default_widget().set_sensitive(choice is not None)
        self._clear.set_visible(self._has_positions and choice is not None and choice[0] != self._before)

    def _on_ok(self):
        choice = self._choice()
        if choice is None:
            return
        clear = self._clear.get_visible() and self._clear.get_active()
        self.close()
        discogs.link(self._unit.copies, *choice, clear_positions=clear)
        self._on_done()


class PositionsDialog(Gtk.Window):
    """Positionen (A1, B2 …) aller Tracks eines Album-Exemplars auf einmal; on_done() nach einer Änderung. Ein leeres
    Feld heißt: Es gilt die Track-Nr., die grau darin steht. Track-Nr. und Dateiname ändern sich nicht."""

    def __init__(self, parent, unit, on_done):
        super().__init__(title="Positionen eintragen", transient_for=parent, modal=True)
        self.set_default_size(560, -1)
        self._on_done = on_done

        def order(row):
            track, copy = row
            return natural_key(track.disc), natural_key(track.number), natural_key(copy.position), track.title.casefold()
        grid = Gtk.Grid(row_spacing=6, column_spacing=12, margin_end=12)        # Platz für die Bildlaufleiste
        self._rows = []                                  # (Exemplar, Feld)
        for i, (track, copy) in enumerate(sorted(zip(unit.tracks, unit.copies), key=order)):
            entry = Gtk.Entry(text=copy.position, width_chars=14, max_width_chars=14,
                              placeholder_text=number_hint(track.number))
            entry.connect("activate", self._next, i + 1)
            song = f"{track.artist} – {track.title}" if track.artist else track.title
            grid.attach(entry, 0, i, 1, 1)
            grid.attach(Gtk.Label(label=song, xalign=0, hexpand=True, ellipsize=Pango.EllipsizeMode.END,
                                  tooltip_text=song), 1, i, 1, 1)
            self._rows.append((copy, entry))
        facts = [f for f in (FORMAT_LABELS.get(unit.format, unit.format), unit.value("label"),
                             unit.value("catalog_number")) if f]
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.append(Gtk.Label(label=f"{unit.artist} – {unit.title}", xalign=0, wrap=True, css_classes=["heading"]))
        box.append(Gtk.Label(label=" · ".join(facts), xalign=0, wrap=True, css_classes=["dim-label"]))
        box.append(_scrolled(grid, parent, 260))
        box.append(Gtk.Label(label="Eingabetaste: nächstes Feld. Leere Felder zeigen die Track-Nr.", xalign=0, wrap=True,
                             css_classes=["dim-label"]))
        _wrap_dialog(self, box, self._on_ok)
        self._rows[0][1].grab_focus()

    def _next(self, _entry, index):
        (self._rows[index][1] if index < len(self._rows) else self.get_default_widget()).grab_focus()

    def _on_ok(self):
        changed = [(copy, entry.get_text().strip()) for copy, entry in self._rows
                   if entry.get_text().strip() != copy.position]
        self.close()
        for copy, position in changed:
            copy.position = position
        if changed:
            self._on_done()
