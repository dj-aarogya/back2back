"""Dialog „Exemplare abgeben“: Exemplare mehrerer Tracks auf einmal als verkauft, verschenkt,
verloren oder anders abgegeben markieren, mit Abgangsdatum, Verkaufswert und Notiz.

Betroffen sind die Exemplare im Besitz im gewählten Format. Der Verkaufswert gilt je Exemplar
oder als Gesamtbetrag, der auf die Exemplare aufgeteilt wird (auf den Cent, models.split_amount).
"""
import datetime
import math

import gi
gi.require_version("Gtk", "4.0")
from gi.repository import Gtk

from autolists import normalize_date
from models import FORMATS, GONE_STATUSES, STATUS_LABELS, split_amount
from trackeditor import _wrap_dialog

VALUE_MODES = (("each", "je Exemplar"), ("total", "Gesamtbetrag, wird aufgeteilt"))


def _money(value):
    return f"{value:.2f}".replace(".", ",")


def targets(tracks, fmt):
    """Die Exemplare im Besitz im Format fmt (None = alle) der Tracks, in deren Reihenfolge."""
    return [c for t in tracks for c in t.copies_matching(fmt, "owned")]


def plan(copies, status, date, value, mode, note):
    """[(Exemplar, Werte)] für Copy.apply. value: None oder Betrag; mode: "each" oder "total"."""
    values = [None] * len(copies)
    if value is not None and status == "sold":
        values = split_amount(value, len(copies)) if mode == "total" else [value] * len(copies)
    out = []
    for copy, amount in zip(copies, values):
        change = {"status": status, "date_gone": date}
        if amount is not None:
            change["sale_value"] = amount
        if note:
            change["note"] = f"{copy.note}; {note}" if copy.note else note
        out.append((copy, change))
    return out


class DisposeDialog(Gtk.Window):
    """on_done(Tracks) nach dem Übernehmen (zum Neuaufbau der Ansicht und Speichern)."""

    def __init__(self, parent, tracks, on_done, fmt=None):
        super().__init__(title="Exemplare abgeben", transient_for=parent, modal=True, resizable=False)
        self._tracks, self._on_done = list(tracks), on_done
        self._fmt_choices = [(None, "alle")] + list(FORMATS)
        self._status_choices = [(s, STATUS_LABELS[s]) for s in GONE_STATUSES]
        self._mode_choices = list(VALUE_MODES)

        self._fmt = Gtk.DropDown.new_from_strings([lbl for _k, lbl in self._fmt_choices])
        keys = [k for k, _l in self._fmt_choices]
        self._fmt.set_selected(keys.index(fmt) if fmt in keys else 0)
        self._status = Gtk.DropDown.new_from_strings([lbl for _k, lbl in self._status_choices])
        self._date = Gtk.Entry(text=datetime.date.today().isoformat(), activates_default=True,
                               tooltip_text="JJJJ, JJJJ-MM oder JJJJ-MM-TT; leer = unbekannt")
        self._value = Gtk.Entry(activates_default=True, placeholder_text="z. B. 12,50",
                                hexpand=True)
        self._mode = Gtk.DropDown.new_from_strings([lbl for _k, lbl in self._mode_choices])
        value_row = Gtk.Box(spacing=8)
        value_row.append(self._value)
        value_row.append(self._mode)
        self._note = Gtk.Entry(activates_default=True, placeholder_text="z. B. an Tom, Flohmarkt",
                               tooltip_text="Wird an eine vorhandene Notiz angehängt")

        grid = Gtk.Grid(row_spacing=8, column_spacing=12)
        self._value_widgets = []
        rows = (("Format", self._fmt), ("Neuer Status", self._status), ("Abgangsdatum", self._date),
                ("Verkaufswert (€)", value_row), ("Notiz", self._note))
        for row, (text, widget) in enumerate(rows):
            caption = Gtk.Label(label=text, xalign=1)
            grid.attach(caption, 0, row, 1, 1)
            grid.attach(widget, 1, row, 1, 1)
            if widget is value_row:
                self._value_widgets = [caption, value_row]
        self._info = Gtk.Label(xalign=0, wrap=True, max_width_chars=60)
        self._info.add_css_class("dim-label")
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        content.append(grid)
        content.append(self._info)
        _wrap_dialog(self, content, self._on_ok)
        self._ok = self.get_default_widget()
        self._ok.set_label("Abgeben")
        for widget, signal in ((self._fmt, "notify::selected"), (self._status, "notify::selected"),
                               (self._mode, "notify::selected"), (self._value, "changed")):
            widget.connect(signal, lambda *_a: self._update())
        self._update()

    # ---------- Zustand ----------
    def _choice(self, widget, choices):
        return choices[widget.get_selected()][0]

    def _copies(self):
        return targets(self._tracks, self._choice(self._fmt, self._fmt_choices))

    def _parse_value(self):
        """(Betrag oder None, gültig?)"""
        text = self._value.get_text().strip().replace("€", "").strip()
        if not text:
            return None, True
        try:
            number = float(text.replace(".", "").replace(",", ".") if "," in text else text)
        except ValueError:
            return None, False
        return (number, True) if math.isfinite(number) and number >= 0 else (None, False)

    def _update(self):
        copies = self._copies()
        sold = self._choice(self._status, self._status_choices) == "sold"
        for widget in self._value_widgets:
            widget.set_visible(sold)
        tracks = sum(1 for t in self._tracks if t.copies_matching(
            self._choice(self._fmt, self._fmt_choices), "owned"))
        if not copies:
            text = "Die markierten Tracks haben in diesem Format kein Exemplar im Besitz."
        else:
            text = (f"Betrifft {len(copies)} Exemplar{'' if len(copies) == 1 else 'e'} im Besitz "
                    f"in {tracks} Track{'' if tracks == 1 else 's'}.")
            value, ok = self._parse_value()
            if sold and ok and value is not None:
                mode = self._choice(self._mode, self._mode_choices)
                if mode == "total" and len(copies) > 1:
                    shares = split_amount(value, len(copies))
                    low, high = min(shares), max(shares)
                    each = _money(low) if low == high else f"{_money(low)}–{_money(high)}"
                    text += f" Je Exemplar {each} €."
                elif mode == "each":
                    text += f" Zusammen {_money(value * len(copies))} €."
        self._info.set_label(text)
        self._ok.set_sensitive(bool(copies))

    def _on_ok(self):
        copies = self._copies()
        if not copies:
            return
        date_text = self._date.get_text().strip()
        date = normalize_date(date_text) if date_text else ""
        self._date.remove_css_class("error")
        self._value.remove_css_class("error")
        if date is None:
            self._date.add_css_class("error")
            return
        status = self._choice(self._status, self._status_choices)
        value, ok = self._parse_value()
        if status == "sold" and not ok:
            self._value.add_css_class("error")
            return
        for copy, change in plan(copies, status, date, value,
                                 self._choice(self._mode, self._mode_choices),
                                 self._note.get_text().strip()):
            copy.apply(change)
        ids = {id(c) for c in copies}
        changed = [t for t in self._tracks if any(id(c) in ids for c in t.copies)]
        for track in changed:
            track.update_summary()
        self.close()
        self._on_done(changed)
