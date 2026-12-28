"""Einstellungsseite „Quellen“: je Attribut die Hauptquelle, dazu Ausnahmen (Regeln in fieldsources.py).

Gegliedert wie der Track-Editor: Reiter „Track“ und „Exemplare“ (getrennt nach Tonträgern und Dateien), beide
in Gruppen, die sich auf einmal oder einzeln einstellen lassen. Zur Wahl stehen nur genutzte Quellen, die das Attribut kennen."""
import gi
gi.require_version("Gtk", "4.0")
from gi.repository import GObject, Gtk

import fieldsources as fs

MIXED = "Gemischt"


def _label(text, **props):
    return Gtk.Label(label=text, xalign=0, wrap=True, **props)


class SourcesPage(Gtk.Box):
    """values() liefert die Werte für die Einstellungen (leer, solange nichts zu merken ist)."""

    def __init__(self, settings, expert_switch):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self._settings = settings
        self._table, self._ignore, self._conflicts = fs.load(settings)
        self._before = (dict(self._table), {s: set(n) for s, n in self._ignore.items()})
        self._used = fs.used_sources(settings)
        self._expert = expert_switch
        self._confirmed = False
        self._choices, self._groups = {}, []             # Attribut -> (Auswahl, Quellen)
        self._setting = False

        self.append(_label("Die Hauptquelle überschreibt beim Abgleich, was hier steht. Andere Quellen füllen "
                           "nur leere Felder. „Back2Back“: Du pflegst es hier, keine Quelle überschreibt es.",
                           css_classes=["dim-label"]))
        self.append(_label("Was du von Hand änderst, bleibt, bis die Hauptquelle ihren Wert selbst ändert.",
                           css_classes=["dim-label"]))
        self._banner = self._conflict_banner()
        if self._banner is not None:
            self.append(self._banner)
        self.append(expert_switch.note("sources"))

        # Zwei Knöpfe statt Gtk.Stack: Mit ungleich hohen Seiten zieht der Stack in GTK 4.14 das
        # Fenster beim Umschalten so breit, wie der längste Text ohne Umbruch wäre
        tabs = Gtk.Box(halign=Gtk.Align.START, css_classes=["linked"])
        self.append(tabs)
        self.tabs, first = {}, None
        for key, title, page in (("track", "Track", self._track_page()),
                                 ("copies", "Exemplare", self._copies_page())):
            button = Gtk.ToggleButton(label=title, active=first is None, group=first)
            first = first or button
            button.bind_property("active", page, "visible", GObject.BindingFlags.SYNC_CREATE)
            tabs.append(button)
            self.append(page)
            self.tabs[key] = button
        self._refresh()

    # ---------- Aufbau ----------
    def _conflict_banner(self):
        if not self._conflicts:
            return None
        box = Gtk.Box(spacing=8, css_classes=["card"])
        lines = [f"{fs.LABELS[f]}: " + ", ".join(fs.TITLES[s] for s in sources)
                 for f, sources in self._conflicts.items()]
        text = _label("Bisher hatten hier mehrere Quellen Vorrang, es galt die zuletzt abgeglichene. "
                      "Gewählt ist jeweils die erste:\n" + "\n".join(lines),
                      hexpand=True, margin_top=6, margin_bottom=6, margin_start=8)
        done = Gtk.Button(label="Passt so", valign=Gtk.Align.CENTER, margin_end=6)

        def confirm(_button):
            self._confirmed = True
            box.set_visible(False)
        done.connect("clicked", confirm)
        box.append(text)
        box.append(done)
        return box

    def _sources_for(self, field):
        """Zur Wahl stehende Quellen; die gewählte bleibt dabei, auch wenn sie ausgeblendet ist."""
        return [fs.OURS] + [s for s in fs.SOURCES if fs.provides(s, field)
                            and (s in self._used or s == self._table[field])]

    def _choice(self, field):
        sources = self._sources_for(field)
        drop = Gtk.DropDown.new_from_strings([fs.TITLES[s] for s in sources])
        drop.set_selected(sources.index(self._table[field]))
        drop.set_sensitive(len(sources) > 1)
        drop.update_property([Gtk.AccessibleProperty.LABEL], [f"Hauptquelle für {fs.LABELS[field]}"])
        self._choices[field] = (drop, sources)

        def chosen(*_a):
            self._table[field] = sources[drop.get_selected()]
            if not self._setting:
                self._refresh()
        drop.connect("notify::selected", chosen)
        return drop

    def _exceptions(self, names):
        """Knopf „Ausnahmen“ (Experten): Quellen, die das Attribut nie liefern sollen.
        names: [(Name, Zusatz)]; der Zusatz unterscheidet mehrere Teile eines Attributs."""
        entries = [(source, name, extra) for name, extra in names for source in fs.SOURCES
                   if (source in self._used or name in self._ignore.get(source, ()))
                   and source in fs._FIELDS
                   and (name in fs.PROVIDES[source] or extra and "dj" in fs.PROVIDES[source])]
        if not entries:
            return None
        button = Gtk.MenuButton(valign=Gtk.Align.CENTER)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, margin_top=6, margin_bottom=6,
                      margin_start=6, margin_end=6)
        box.append(_label("Nie übernehmen aus:"))

        def update():
            count = sum(1 for s, n, _e in entries if n in self._ignore.get(s, ()))
            button.set_label(f"Ausnahmen ({count})" if count else "Ausnahmen")
        for source, name, extra in entries:
            check = Gtk.CheckButton(label=fs.TITLES[source] + (f": {extra}" if extra else ""),
                                    active=name in self._ignore.get(source, ()))

            def toggled(c, source=source, name=name):
                names_of = self._ignore.setdefault(source, set())
                (names_of.add if c.get_active() else names_of.discard)(name)
                if not names_of:
                    del self._ignore[source]
                update()
                self._expert.update()
            check.connect("toggled", toggled)
            box.append(check)
        button.set_popover(Gtk.Popover(child=box))
        update()
        self._expert.only(button, "sources",
                          lambda: any(n in self._ignore.get(s, ()) for s, n, _e in entries))
        return button

    def _track_page(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, margin_top=6)
        for title, rows in fs.TRACK_GROUPS:
            fields = [f for f, _l in rows]
            head = Gtk.Box(spacing=12)
            head.append(_label(title, hexpand=True, css_classes=["heading"]))
            grid = Gtk.Grid(row_spacing=4, column_spacing=12, margin_start=18, margin_top=4)
            for row, (field, text) in enumerate(rows):
                grid.attach(_label(text, hexpand=True), 0, row, 1, 1)
                extra = self._exceptions(fs.DJ_PARTS if field == "dj" else [(field, "")])
                if extra is not None:
                    grid.attach(extra, 1, row, 1, 1)
                grid.attach(self._choice(field), 2, row, 1, 1)
            head.append(self._group_choice(title, fields))
            box.append(head)
            expander = Gtk.Expander(label="Einzeln", child=grid)
            self._groups[-1]["expander"] = expander
            expander.set_expanded(self._state(self._groups[-1]) is None)
            box.append(expander)
        box.append(_label("BPM, Raster und Cues kommen immer aus einer Quelle, damit die Cues zum Raster passen. "
                          "Bei Mixxx, Traktor (beide Richtungen) und Navidrome geht eine Änderung auf nur einer "
                          "Seite immer hinüber; die Hauptquelle entscheidet, wenn beide geändert haben.",
                          css_classes=["dim-label"]))
        return box

    def _group_choice(self, title, fields):
        """Auswahl für die ganze Gruppe: die Quelle bekommt alles, was sie kennt, der Rest Back2Back."""
        sources = [fs.OURS] + [s for s in fs.SOURCES if any(s in self._choices[f][1] for f in fields)]
        drop = Gtk.DropDown.new_from_strings([fs.TITLES[s] for s in sources] + [MIXED])
        drop.update_property([Gtk.AccessibleProperty.LABEL], [f"Hauptquelle für alle: {title}"])
        drop.set_tooltip_text("Für die ganze Gruppe wählen. Was die Quelle nicht kennt, bleibt bei Back2Back.")
        group = {"drop": drop, "sources": sources, "fields": fields}
        self._groups.append(group)

        def chosen(*_a):
            if self._setting:
                return
            index = drop.get_selected()
            if index < len(sources):
                source = sources[index]
                self._setting = True
                for f in fields:
                    own, known = self._choices[f]
                    own.set_selected(known.index(source) if source in known else 0)
                self._setting = False
            else:
                group["expander"].set_expanded(True)
            self._refresh()
        drop.connect("notify::selected", chosen)
        return drop

    def _state(self, group):
        """Die Quelle, die für die ganze Gruppe gilt, oder None (gemischt)."""
        for source in group["sources"]:
            if all(self._table[f] == (source if source in self._choices[f][1] else fs.OURS)
                   for f in group["fields"]):
                return source
        return None

    def _copies_page(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, margin_top=6)
        # Spalten der Gruppen und der aufgeklappten Zeilen stehen genau untereinander
        widths = [Gtk.SizeGroup(mode=Gtk.SizeGroupMode.HORIZONTAL) for _group in fs.COPY_GROUPS]

        def add(row, column, widget):
            widths[column].add_widget(widget)
            row.append(widget)

        heads = Gtk.Box(spacing=12)
        heads.append(Gtk.Box(hexpand=True))
        for column, (_group, title) in enumerate(fs.COPY_GROUPS):
            add(heads, column, Gtk.Label(label=title, xalign=0, css_classes=["dim-label"]))
        box.append(heads)
        for title, rows in fs.COPY_ROW_GROUPS:
            fields = [[f"{group}.{name}" for name, _l in rows if len(self._sources_for(f"{group}.{name}")) > 1]
                      for group, _title in fs.COPY_GROUPS]
            if not any(fields):
                continue                                 # keine genutzte Quelle kennt etwas davon
            single = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, margin_start=18, margin_top=4)
            for name, text in rows:
                if not any(f"{group}.{name}" in known for (group, _t), known in zip(fs.COPY_GROUPS, fields)):
                    continue
                row = Gtk.Box(spacing=12)
                row.append(_label(text, hexpand=True))
                extra = self._exceptions([(name, "")])
                if extra is not None:
                    row.append(extra)
                for column, (group, _title) in enumerate(fs.COPY_GROUPS):
                    field = f"{group}.{name}"
                    add(row, column, self._choice(field) if field in fields[column] else Gtk.Box())
                single.append(row)
            head = Gtk.Box(spacing=12)
            head.append(_label(title, hexpand=True, css_classes=["heading"]))
            expander, first = Gtk.Expander(label="Einzeln", child=single), len(self._groups)
            for column, (_group, kind) in enumerate(fs.COPY_GROUPS):
                add(head, column, self._group_choice(f"{title} ({kind})", fields[column]) if fields[column]
                    else Gtk.Box())
            for group in self._groups[first:]:
                group["expander"] = expander
            expander.set_expanded(any(self._state(group) is None for group in self._groups[first:]))
            box.append(head)
            box.append(expander)
        extra = self._exceptions([("copies", "")])
        if extra is not None:
            row = Gtk.Box(spacing=12)
            row.append(_label("Fehlende Exemplare anlegen (Composer)", hexpand=True))
            row.append(extra)
            extra.bind_property("visible", row, "visible", GObject.BindingFlags.SYNC_CREATE)
            box.append(row)
        box.append(_label("Hat ein Track mehrere Pressungen und ist unklar, welche die Quelle meint, bleiben sie, "
                          "wie sie sind; die Vorschau nennt sie. Den Status eines Exemplars ändert kein "
                          "Abgleich.", css_classes=["dim-label"]))
        return box

    # ---------- Zustand ----------
    def _refresh(self):
        self._setting = True
        try:
            for group in self._groups:
                state = self._state(group)
                group["drop"].set_selected(len(group["sources"]) if state is None
                                           else group["sources"].index(state))
        finally:
            self._setting = False

    def values(self):
        changed = (self._table, self._ignore) != self._before
        return fs.dump(self._table, self._ignore) if changed or self._confirmed else {}
