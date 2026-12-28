"""Plattendaten von Discogs holen, Positionen (A1, B2 …) und auf Wunsch Stile: Auswahl, Abruf, Vorschau (Regeln in discogstracks.py).

Der Abruf dauert bei großen Sammlungen Minuten; er läuft deshalb in einem eigenen Fenster, das die Mediathek nicht
sperrt. Zugeordnet wird erst danach, mit dem Stand, den die Mediathek dann hat."""
import threading

import gi
gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gtk, Pango

import discogstracks as dt
from syncdialog import _label, _short_items

UNCLEAR_LIMIT, CHOICE_LIMIT, DETAIL_LIMIT = 100, 60, 300
STYLES = (("", "nicht übernehmen"), ("tags", "als Tags ergänzen"), ("genre", "als Genre, wo keines steht"))


def _minutes(seconds):
    minutes = round(seconds / 60)
    return f"noch etwa {minutes} Minuten" if minutes > 1 else "noch etwa eine Minute"


def _count(number, one, many):
    return f"{number} {one if number == 1 else many}"


class PositionsWindow(Gtk.Window):
    """library: {Nummer: Track}; selected: markierte Tracks; folder: Datenordner; on_apply(changes) wie apply_sync;
    on_settings(): Schlüssel geändert (sichern)."""

    def __init__(self, parent, library, selected, folder, settings, on_apply, on_settings, opener=None):
        super().__init__(title="Plattendaten von Discogs holen", transient_for=parent)
        self.set_default_size(620, -1)
        self._library, self._folder, self._settings = library, folder, settings
        self._on_apply, self._on_settings, self._opener = on_apply, on_settings, opener
        self._cache, self._stop = dt.load_cache(folder), threading.Event()
        ids = {c.discogs_id for t in selected for c in t.copies if c.discogs_id}
        self._selected = ids if len(selected) > 1 else set()
        self._closed = False
        self.connect("close-request", self._on_close)
        self._show_start()

    def _page(self, *children, buttons=()):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_top=16, margin_bottom=16,
                      margin_start=16, margin_end=16)
        for child in children:
            box.append(child)
        row = Gtk.Box(spacing=8, halign=Gtk.Align.END)
        for button in buttons:
            row.append(button)
        box.append(row)
        self.set_child(box)
        self.set_default_size(620, -1)

    def _on_close(self, _window):
        self._closed = True
        self._stop.set()
        return False

    def _close_button(self, label="Abbrechen"):
        button = Gtk.Button(label=label)
        button.connect("clicked", lambda _b: self.close())
        return button

    # ---------- 1. Auswahl ----------
    def _show_start(self):
        self._scope = Gtk.CheckButton(label="", active=bool(self._selected), visible=bool(self._selected))
        self._replace = Gtk.CheckButton(label="Auch vorhandene Positionen ersetzen")
        self._styles = Gtk.DropDown.new_from_strings([label for _k, label in STYLES])
        style_row = Gtk.Box(spacing=8, tooltip_text="Discogs nennt Stile wie „Deep House“ für die ganze Platte, nicht je Track")
        style_row.append(Gtk.Label(label="Stile der Platte"))
        style_row.append(self._styles)
        self._info = _label()
        self._token = Gtk.PasswordEntry(show_peek_icon=True, hexpand=True, text=self._settings.get(dt.TOKEN_SETTING) or "")
        row = Gtk.Box(spacing=8)
        row.append(Gtk.Label(label="Persönlicher Schlüssel"))
        row.append(self._token)
        row.append(Gtk.LinkButton(uri=dt.TOKEN_URL, label="Holen …", tooltip_text=dt.TOKEN_URL))
        self._fetch_button = Gtk.Button(label="Abrufen", css_classes=["suggested-action"])
        self._fetch_button.connect("clicked", self._fetch)
        for widget, signal in ((self._scope, "toggled"), (self._replace, "toggled"), (self._token, "changed"),
                               (self._styles, "notify::selected")):
            widget.connect(signal, lambda *_a: self._count_records())
        self._page(
            _label("Holt die Titellisten der Platten, die über „Discogs-Sammlung übernehmen“ zugeordnet sind, und trägt "
                   "die Positionen (A1, B2 …) an den Exemplaren ein, auf Wunsch auch die Stile an den Tracks. Vorher gibt es eine Vorschau."),
            self._scope, self._replace, style_row, row,
            _label("Discogs verlangt für den Abruf einen persönlichen Schlüssel. Er ist kostenlos: auf discogs.com anmelden, "
                   "unter Einstellungen → Entwickler einen neuen Token erzeugen und hier einfügen. Er wird nur auf diesem "
                   "Gerät gespeichert.", css_classes=["dim-label"]),
            self._info,
            buttons=(self._close_button(), self._fetch_button))
        self.set_default_widget(self._fetch_button)
        self._count_records()

    def _options(self):
        """(nur markierte?, Positionen ersetzen?, Stile wohin)"""
        return self._scope.get_active(), self._replace.get_active(), STYLES[self._styles.get_selected()][0]

    def _releases(self, selected, replace, styles):
        """Die Platten, an denen es etwas zu holen gibt."""
        found = dt.releases_of(list(self._library.values()))
        return {r: rows for r, rows in found.items() if (not selected or r in self._selected) and (
            replace or dt.incomplete(rows) or styles and self._lacks_styles(r, rows, styles))}

    def _lacks_styles(self, release_id, rows, styles):
        if dt.cached_styles(self._cache, release_id) is None:
            return styles != "genre" or any(not t.genre.strip() for t, _c in rows)
        return bool(dt.style_changes({release_id: rows}, self._cache, styles))

    def _count_records(self):
        self._scope.set_label(f"Nur die Platten der markierten Tracks ({len(self._selected)})")
        _selected, replace, styles = self._options()
        found = self._releases(*self._options())
        todo = [r for r in found if dt.outdated(self._cache, r, styles=bool(styles))]
        if found:
            text = _count(len(found), "Platte", "Platten")
            text += "" if replace else ", an denen Positionen oder Stile fehlen" if styles else ", an denen Positionen fehlen"
            if len(todo) < len(found):
                text += f"; {len(found) - len(todo)} davon schon abgerufen"
            if todo:
                text += f". Der Abruf dauert etwa {_count(max(1, round(len(todo) / dt.PER_MINUTE)), 'Minute', 'Minuten')}"
            text += "."
        elif dt.releases_of(list(self._library.values())):
            text = "Hier fehlt keine Position" + (" und kein Stil." if styles else ".")
        else:
            text = ("Noch ist keine Platte mit Discogs verknüpft. Bitte zuerst „Abgleich → Discogs-Sammlung "
                    "übernehmen …“ ausführen.")
        self._info.set_label(text)
        self._fetch_button.set_sensitive(bool(found) and bool(self._token.get_text().strip() or not todo))

    # ---------- 2. Abruf ----------
    def _fetch(self, _button):
        token = self._token.get_text().strip()
        if token != (self._settings.get(dt.TOKEN_SETTING) or ""):
            self._settings[dt.TOKEN_SETTING] = token
            self._on_settings()
        self._choice = self._options()
        release_ids = list(self._releases(*self._choice))
        self._progress, self._bar = _label("Frage Discogs …"), Gtk.ProgressBar()
        stop = Gtk.Button(label="Anhalten", tooltip_text="Weiter mit den schon abgerufenen Platten")
        stop.connect("clicked", lambda b: (self._stop.set(), b.set_sensitive(False)))
        self._page(self._progress, self._bar, _label("Du kannst solange weiterarbeiten.", css_classes=["dim-label"]),
                   buttons=(stop,))
        self._stop.clear()
        client = dt.Client(token, wait=self._stop.wait, opener=self._opener)

        def later(function, *args):
            GLib.idle_add(lambda: (None if self._closed else function(*args)) and False, priority=GLib.PRIORITY_DEFAULT)

        def work():
            missing, error = [], None
            try:
                missing = dt.fetch(release_ids, self._cache, client, lambda *a: later(self._show_progress, *a),
                                   self._stop.is_set, lambda: dt.save_cache(self._folder, self._cache),
                                   styles=bool(self._choice[2]))
            except (dt.DiscogsError, OSError) as err:
                error = err
            later(self._show_result, missing, error)
        threading.Thread(target=work, daemon=True).start()

    def _show_progress(self, done, total, seconds):
        self._progress.set_label(f"Platte {done + 1} von {total}, {_minutes(seconds)}")
        self._bar.set_fraction(done / total)

    # ---------- 3. Vorschau ----------
    def _show_result(self, missing, error):
        releases = self._releases(*self._choice)
        self._result = r = dt.match(releases, self._cache, self._choice[1])
        self._chosen, styles = {}, self._choice[2]
        self._style_changes = dt.style_changes(releases, self._cache, styles, dt.spellings(
            list(self._library.values()))) if styles else []
        open_ids = [i for i in releases if i not in missing and (
            dt.cached(self._cache, i) is None or styles and dt.cached_styles(self._cache, i) is None)]
        lines = []
        if error is not None:
            lines.append(f"{error}")
        if open_ids:
            lines.append(f"{_count(len(open_ids), 'Platte', 'Platten')} noch nicht abgerufen. "
                         "Der nächste Abruf macht dort weiter.")
        lines.append(f"{_count(r.records, 'Titelliste', 'Titellisten')} verglichen: {len(r.sure)} Positionen zugeordnet, "
                     f"{len(r.unclear)} unklar" + (f", {r.kept} schon eingetragen" if r.kept else "") + ".")
        if styles:
            lines.append(f"Stile {'als Tags' if styles == 'tags' else 'als Genre'}: "
                         + (_count(len(self._style_changes), "Track", "Tracks") if self._style_changes else "nichts zu ergänzen")
                         + ".")
        if missing:
            lines.append(f"{_count(len(missing), 'Ausgabe gibt', 'Ausgaben gibt')} es bei Discogs nicht mehr: "
                         + ", ".join(missing[:10]) + (" …" if len(missing) > 10 else ""))
        self._apply_button = Gtk.Button(label="Übernehmen", css_classes=["suggested-action"])
        self._apply_button.connect("clicked", self._apply)
        children = [_label("\n".join(lines))]
        if r.unclear:
            children.append(self._unclear_box())
        if r.sure:
            children.append(self._sure_box())
        if self._style_changes:
            children.append(self._list_box("Stile", [
                f"{c.track.artist} – {c.track.title}:  " + (f"{c.old}  ->  " if c.old else "") + c.new for c in self._style_changes]))
        self._page(*children, buttons=(self._close_button("Schließen"), self._apply_button))
        self.set_default_widget(self._apply_button)
        self._update_apply()

    def _sure_box(self):
        text = [f"{e.position:<6}{t.artist} – {t.title}"
                + (f"   (Discogs: {e.title})" if e.title.casefold() != t.title.casefold() else "")
                for t, _copies, e in self._result.sure]
        return self._list_box("Zugeordnet", text)

    @staticmethod
    def _list_box(title, lines):
        text = lines[:DETAIL_LIMIT]
        if len(lines) > DETAIL_LIMIT:
            text.append(f"… und {len(lines) - DETAIL_LIMIT} weitere")
        view = Gtk.TextView(editable=False, cursor_visible=False, monospace=True)
        view.get_buffer().set_text("\n".join(text))
        return Gtk.Expander(label=f"{title} ({len(lines)})", child=Gtk.ScrolledWindow(
            child=view, min_content_height=140, max_content_height=260, propagate_natural_height=True))

    def _unclear_box(self):
        rows = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self._drops = []
        for number, item in enumerate(self._result.unclear[:UNCLEAR_LIMIT]):
            t = item.track
            label = Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END, label=f"{t.artist} – {t.title}"
                              + (f" ({t.album})" if t.album else "")
                              + (f", {t.duration // 60}:{t.duration % 60:02d}" if t.duration else ""))
            drop = Gtk.DropDown.new_from_strings(["nicht eintragen"] + [str(e) for e in item.choices[:CHOICE_LIMIT]])
            drop.set_factory(_short_items())
            drop.connect("notify::selected", self._on_chosen, number)
            self._drops.append(drop)
            row = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, margin_top=4, margin_bottom=4)
            row.append(label)
            row.append(drop)
            rows.append(row)
        more = len(self._result.unclear) - UNCLEAR_LIMIT
        if more > 0:
            rows.append(_label(f"… und {more} weitere (nach dem Übernehmen rücken sie nach)"))
        return Gtk.Expander(label=f"Unklar ({len(self._result.unclear)}): Titel wählen", child=Gtk.ScrolledWindow(
            child=rows, min_content_height=140, max_content_height=280, propagate_natural_height=True,
            hscrollbar_policy=Gtk.PolicyType.NEVER))

    def _on_chosen(self, drop, _param, number):
        index, item = drop.get_selected(), self._result.unclear[number]
        if index == 0:
            self._chosen.pop(number, None)
        else:
            entry = item.choices[index - 1]
            for other in [n for n, e in self._chosen.items() if e is entry and n != number]:
                self._drops[other].set_selected(0)          # jeder Titel nur einmal
            self._chosen[number] = entry
        self._update_apply()

    def _changes(self):
        chosen = [(self._result.unclear[n].track, self._result.unclear[n].copies, e) for n, e in self._chosen.items()]
        return dt.changes(self._result.sure + chosen, self._choice[1]) + self._style_changes

    def _update_apply(self):
        self._apply_button.set_sensitive(bool(self._result.sure or self._chosen or self._style_changes))

    def _apply(self, _button):
        known = {id(t) for t in self._library.values()}
        changes = [c for c in self._changes() if id(c.track) in known]
        self.close()
        if changes:
            self._on_apply(changes)
