"""Ansicht des Stapels (statt der Trackliste, wenn die Source „Stapel“ gewählt ist)
und die Dialoge „Abgeben …“ und „Bearbeiten …“. Die Logik steht in collection.py.

Eine Zeile je Album-Exemplar (siehe collection.py): Interpret – Album, Format, Label/Kat.-Nr.,
Anzahl (höchstens so viele gleiche, wie im Besitz sind), Verkaufswert je Exemplar (optional),
Entfernen.
"""
import datetime
import math

import gi
gi.require_version("Gtk", "4.0")
from gi.repository import Gtk

import collection
from autolists import normalize_date
from models import FORMAT_LABELS, GONE_STATUSES, STATUS_LABELS, split_amount
from trackeditor import COPY_FIELDS, FieldForm, _scrolled, _wrap_dialog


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


class CollectionView(Gtk.Box):
    """on_change(items): Liste geändert (zum Speichern); on_dispose(), on_edit(): Knöpfe."""

    def __init__(self, on_change, on_dispose, on_edit):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin_top=10,
                         margin_bottom=10, margin_start=12, margin_end=12)
        self._on_change, self._items = on_change, []
        title = Gtk.Label(label="Stapel", xalign=0)
        title.add_css_class("title-4")
        hint = Gtk.Label(xalign=0, wrap=True, label=(
            "Rechtsklick auf Tracks → „Auf den Stapel“ legt je Album ein Exemplar darauf. "
            "Abgeben und Bearbeiten ändern das Exemplar an allen Tracks des Albums; ein "
            "Verkaufswert steht dann an jedem Track und zählt einmal."))
        hint.add_css_class("dim-label")
        self._list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=["boxed-list"])
        scroller = Gtk.ScrolledWindow(child=self._list, vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        self._summary = Gtk.Label(xalign=0, hexpand=True)
        clear = Gtk.Button(label="Leeren")
        clear.connect("clicked", lambda _b: self._set([]))
        edit = Gtk.Button(label="Bearbeiten …", tooltip_text="Felder aller Exemplare auf dem Stapel ändern")
        edit.connect("clicked", lambda _b: on_edit())
        dispose = Gtk.Button(label="Abgeben …", css_classes=["suggested-action"],
                             tooltip_text="Als verkauft, verschenkt, verloren … markieren; danach ist der Stapel leer")
        dispose.connect("clicked", lambda _b: on_dispose())
        self._buttons = (clear, edit, dispose)
        footer = Gtk.Box(spacing=8)
        for widget in (self._summary, clear, edit, dispose):
            footer.append(widget)
        for widget in (title, hint, scroller, footer):
            self.append(widget)

    # ---------- Anzeige ----------
    def show_items(self, items, library_tracks):
        self._items = [dict(e) for e in items]
        self._list.remove_all()
        groups = collection.album_groups(library_tracks)
        for entry in self._items:
            group = groups.get((entry["artist"], entry["album"]))
            if group:
                self._list.append(self._row(entry, group))
        self._update_summary()

    def _row(self, entry, group):
        row = Gtk.Box(spacing=10, margin_top=4, margin_bottom=4, margin_start=8, margin_end=8)
        artist, album = collection.album_title(group)
        name = f"{artist} – {album}" if artist else album
        tracks = [t for t in group if collection._matching(t, entry)]
        sample = collection._matching(tracks[0], entry)[0] if tracks else None
        details = [x for x in (sample.label, sample.catalog_number, sample.date_released[:4])
                   if x] if sample else []
        details.append(f"{len(tracks)} Track{'' if len(tracks) == 1 else 's'}")
        texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True)
        label = Gtk.Label(label=name, xalign=0, ellipsize=3, tooltip_text=name)
        detail = Gtk.Label(label=" · ".join(details), xalign=0, ellipsize=3,
                           tooltip_text="\n".join(f"{t.artist} – {t.title}" for t in tracks))
        detail.add_css_class("dim-label")
        texts.append(label)
        texts.append(detail)
        label = texts
        fmt = Gtk.Label(label=FORMAT_LABELS.get(entry["format"], entry["format"]), width_chars=8, xalign=0)
        available = collection.available(group, entry)
        count = Gtk.SpinButton.new_with_range(1, max(available, 1), 1)
        count.set_value(entry["count"])
        count.set_tooltip_text(f"Anzahl gleicher Exemplare (im Besitz: {available})")
        value = Gtk.Entry(width_chars=9, placeholder_text="Wert je Ex.",
                          text="" if entry["value"] is None else _money(entry["value"]),
                          tooltip_text="Verkaufswert je Exemplar (€), optional")
        remove = Gtk.Button(icon_name="list-remove-symbolic", tooltip_text="Vom Stapel nehmen",
                            css_classes=["flat"])
        count.connect("value-changed", lambda w: self._change(entry, count=int(w.get_value())))
        value.connect("changed", lambda w: self._value_changed(entry, w))
        remove.connect("clicked", lambda _b: self._set([e for e in self._items if e is not entry]))
        for widget in (label, fmt, count, value, remove):
            row.append(widget)
        return row

    def _update_summary(self):
        n = collection.copy_count(self._items)
        text = f"{n} Exemplar{'' if n == 1 else 'e'}"
        valued = [e for e in self._items if e["value"] is not None]
        if valued:
            text += f" · eingetragene Werte: {_money(collection.total_value(self._items))} €"
        self._summary.set_label(text)
        for button in self._buttons:
            button.set_sensitive(bool(self._items))

    # ---------- Änderungen ----------
    def _set(self, items):
        self._on_change(items)              # main speichert und ruft show_items wieder auf

    def _change(self, entry, **values):
        entry.update(values)
        self._update_summary()
        self._on_change([dict(e) for e in self._items])

    def _value_changed(self, entry, widget):
        value, ok = parse_money(widget.get_text())
        widget.remove_css_class("error")
        if not ok:
            widget.add_css_class("error")
            return
        if value != entry["value"]:
            self._change(entry, value=value)


class DisposeDialog(Gtk.Window):
    """Abgeben: Status, Abgangsdatum, Restbetrag (verteilt auf Zeilen ohne eigenen Wert), Notiz.
    on_done(plan) bekommt [(Exemplar, Werte)] (siehe collection.dispose_plan)."""

    def __init__(self, parent, resolved, on_done, from_stack=True):
        super().__init__(title="Exemplare abgeben", transient_for=parent, modal=True, resizable=False)
        self._from_stack = from_stack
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
                text += f" Die übrigen {without} bekommen je {each} €; Summe {_money(fixed + rest)} €."
            elif without:
                text += f" {without} ohne Wert" + (" (Restbetrag wird auf sie aufgeteilt)." if copies - without
                                                   else " (ein Gesamtbetrag wird aufgeteilt).")
        if self._from_stack:
            text += " Danach ist der Stapel leer."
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
        plan = collection.dispose_plan(self._resolved, status, date, rest,
                                       self._note.get_text().strip())
        self.close()
        self._on_done(plan)


class CopiesEditor(Gtk.Window):
    """Bearbeiten: ein Formular für alle Exemplare des Stapels; on_done(Änderungen)."""

    def __init__(self, parent, copies, on_done, albums=0, hint=None):
        super().__init__(title=f"{albums} Album-Exemplar{'' if albums == 1 else 'e'} bearbeiten",
                         transient_for=parent, modal=True)
        self.set_default_size(640, -1)
        self._on_done = on_done
        self._form = FieldForm(COPY_FIELDS, copies, self)
        hint = Gtk.Label(xalign=0, wrap=True, label=(
            f"Gilt für alle {len(copies)} Exemplar-Einträge an den Tracks. Geändert werden nur die "
            "Felder, die du anfasst. " + (hint if hint is not None else
            "Ändern sich Label, Katalognummer oder Erscheinungsdatum, "
            "bleibt die Zeile trotzdem auf dem Stapel; wird ein Exemplar abgegeben, fällt es heraus "
            "(ohne Abgangsdatum gilt heute).")))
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
