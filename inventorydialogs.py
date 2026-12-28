"""Dialoge des Inventars: „Abgeben …“ und „Bearbeiten …“ für markierte Album-Exemplare.
Die Logik steht in inventory.py."""
import datetime
import math

import gi
gi.require_version("Gtk", "4.0")
from gi.repository import Gtk

import inventory
from autolists import normalize_date
from models import GONE_STATUSES, STATUS_LABELS, split_amount
from trackeditor import SHARED_COPY_FIELDS, FieldForm, _scrolled, _wrap_dialog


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
                               tooltip_text="JJJJ, JJJJ-MM oder JJJJ-MM-TT; leer = unbekannt")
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
        date = normalize_date(date_text) if date_text else ""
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
