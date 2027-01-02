"""Fenster „Mit Mixxx abgleichen“: Optionen, Vorschau, Anwenden (Rechenarbeit in mixxxsync.py).
Dasselbe Fenster dient dem Traktor-Abgleich in beide Richtungen (Side TRAKTOR, traktorsync.py)."""
from dataclasses import dataclass

import gi
gi.require_version("Gtk", "4.0")
from gi.repository import Gtk

import busy
import expert
import fieldsources
import mixxxsync as ms
from merge3 import PULL, PUSH
from synccards import FETCH, SEND, Hint, Row, SyncShell, card, label, pair
from trackeditor import _available_height

DETAIL_LIMIT = 40
IMPORT_MODES = [("base", "nur aus dem Basis-Pfad"), ("all", "alle")]   # sonst "none"
IMPORT_NOTES = {"base": "nur aus deinem Musikordner", "all": "auch von anderen Orten, z. B. USB-Sticks"}
SHORT = {"tempo": "BPM", "key": "Tonart", "rating": "Bewertung", "color": "Farbe", "cues": "Cues"}


@dataclass
class Side:
    """Die Gegenseite des Abgleichs: Name, Felder, Einstellungen und Texte."""
    name: str
    fields: list
    field_labels: dict
    import_folder: str
    setting: str                 # gemerkte Optionen
    marks: str                   # gemerkte Häkchen der Playlist-Auswahl
    page: str                    # Seite der Einstellungen (Experteneinstellungen)
    source_label: str            # „Mixxx-Datenbank“ …
    import_label: str            # Zeile der Karte „Von … holen“
    playlist_kind: str           # „Mixxx-Playlist(s)/Crate(s)“ …
    backend: object = None       # mixxxsync.Backend (None = Mixxx)

    def prefer(self):
        return [("ours", "Back2Back"), ("theirs", self.name)]


MIXXX = Side("Mixxx", ms.FIELDS, ms.FIELD_LABELS, ms.IMPORT_FOLDER, "sync_mixxx", "mixxx_marks", "mixxx",
             "Mixxx-Datenbank", "Playlists und Crates", "Mixxx-Playlist(s)/Crate(s)")
PREFER = MIXXX.prefer()


def traktor_side(backend=None):
    import traktorsync as ts
    return Side("Traktor", ts.FIELDS, ts.FIELD_LABELS, ts.IMPORT_FOLDER, "sync_traktor_both", "traktor_marks",
                "traktor", "collection.nml", "Übrige Playlists", "Traktor-Playlist(s)",
                backend)


def _shown(name, value):
    """Wert eines Felds für die Detailliste."""
    if name == "tempo":
        if not value:
            return "–"
        if "beats" in value:
            return f"dynamisches Raster ({len(value['beats'])} Beats)"
        return f"{value['bpm']:g} BPM" + (" mit Raster" if "first" in value else "")
    if name == "cues":
        return f"{len(value or [])} Cue(s)"
    if name == "rating":
        return "★" * int(value or 0) or "keine"
    return str(value) if value else "–"


def saved_options(settings, side=MIXXX):
    """Die gemerkten Optionen (Einstellung "sync_mixxx" bzw. der Side) im Format von options()."""
    saved = settings.get(side.setting)
    saved = saved if isinstance(saved, dict) else {}
    fields = saved.get("fields")
    base_folder = settings.get("library_folder", "") or ""
    mode = saved.get("import_mode", "base" if base_folder else "none")   # Standard ohne Basis-Pfad: nichts
    return {"fields": set(fields) if isinstance(fields, list) else {f for f, _l in side.fields},
            "prefer": "theirs" if saved.get("prefer_playlists", saved.get("prefer")) == "theirs" else "ours",
            "prefer_fields": fieldsources.two_way_prefer(settings, side.page, dict(side.fields)),
            "data_pull": bool(saved.get("data_pull", True)),
            "data_push": bool(saved.get("data_push", True)),
            "create": bool(saved.get("create", True)),
            "import": mode if mode in ("none", "base", "all") else "none",
            "base_folder": base_folder,
            "playlists_export": bool(saved.get("playlists_export", saved.get("playlists", True))),
            "playlists_import": bool(saved.get("playlists_import", saved.get("playlists", True))),
            "more_lists": bool(saved.get("more_lists", _marked_outside_playlists(settings, side)))}


def _marked_outside_playlists(settings, side=MIXXX):
    """Vor „Weitere Listen zeigen“ angehakte Einträge außerhalb von „Playlists“: dann gilt
    die Einstellung als eingeschaltet, damit nichts aus Mixxx verschwindet."""
    marks = settings.get(side.marks)
    if not isinstance(marks, dict):
        return False
    return any(value and key.split("\x1f")[0] not in ("Playlists", "Abgleich")
               for key, value in marks.items())


def store_options(settings, opts, tree=None, side=MIXXX, legacy=None):
    """Merkt opts (und die Häkchen der Playlist-Auswahl) in den Einstellungen; legacy: die
    bisherigen Einstellungen, wenn settings nur die neuen Werte aufnimmt."""
    # „prefer“ galt früher auch für die Felder; daraus leitet fieldsources die Hauptquellen ab,
    # deshalb bleibt es, wie es war
    old = (settings if legacy is None else legacy).get(side.setting)
    old = old if isinstance(old, dict) else {}
    settings[side.setting] = {"fields": sorted(opts["fields"]), "prefer": old.get("prefer", "ours"),
                              "prefer_playlists": opts["prefer"],
                              "data_pull": opts["data_pull"], "data_push": opts["data_push"],
                              "create": opts["create"], "import_mode": opts["import"],
                              "playlists_export": opts["playlists_export"],
                              "playlists_import": opts["playlists_import"],
                              "more_lists": opts["more_lists"]}
    if tree is not None:               # Häkchen außerhalb der gezeigten Einträge bleiben gemerkt
        old = settings.get(side.marks)
        settings[side.marks] = {**(old if isinstance(old, dict) else {}), **tree.marks()}


class MixxxOptions(Gtk.Box):
    """Was geholt und was geschickt wird, samt Playlist-Auswahl; im Abgleich-Fenster und in den Einstellungen (dieselben
    Werte; sie gelten von Hand und beim Programmstart). make_tree(more, marks) -> checktree.CheckTree (more: auch die
    Einträge außerhalb von „Playlists“) oder None. direction: Schalter für den Kopf der Karte „Zu … schicken“.

    expert_box: welche Felder, wer bei Playlists gewinnt, woher neue Tracks kommen, „Weitere Listen zeigen“. Mit
    expert_switch (expert.ExpertSwitch der Einstellungen) steht sie unter den Karten, sonst setzt das Fenster sie ein."""

    def __init__(self, settings, make_tree=None, on_change=None, expert_switch=None, side=MIXXX, direction=None):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.side = side
        n = side.name
        self._settings = settings
        self._changed = on_change or (lambda: None)
        saved = saved_options(settings, side)
        self._make_tree = make_tree
        self.tree = make_tree(saved["more_lists"], None) if make_tree is not None else None
        self._base_folder = saved["base_folder"]
        self._import_touched = False                     # hat der Nutzer hier selbst gewählt?
        self._setting = False

        self._pull = Row("Track-Daten", active=saved["data_pull"], on_change=self._on_change)
        self._import_on = Row("Neue Tracks", active=saved["import"] != "none", on_change=self._on_import,
                              tooltip=f"Tracks, die nur {n} kennt")
        self._import_playlists = Row(
            side.import_label, f"erscheinen unter „Abgleich → {side.import_folder}“", saved["playlists_import"],
            self._on_change, tooltip=f"Nur lesen: Änderungen daran gehen nicht zurück zu {n}")
        self._push = Row("Track-Daten", active=saved["data_push"], on_change=self._on_change)
        self._create = Row("Neue Tracks", f"die {n} noch nicht kennt", saved["create"], self._on_change)
        self._choose = None
        if self.tree is not None:
            self._scroller = Gtk.ScrolledWindow(child=self.tree.widget(), min_content_height=300, min_content_width=320,
                                                hscrollbar_policy=Gtk.PolicyType.NEVER)
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            box.append(label(f"Diese Playlists gehen zu {n}. Änderst du sie dort, kommt das zurück.", "dim-label",
                             max_width_chars=40))
            box.append(self._scroller)
            self._choose = Gtk.MenuButton(label="Auswählen …", popover=Gtk.Popover(child=box))
            self.tree.on_change = self._on_change
        self._playlists = Row("Meine Playlists", active=saved["playlists_export"], on_change=self._on_change,
                              extra=self._choose, tooltip=f"Änderst du sie in {n}, kommt das zurück")
        self.append(pair(
            card(FETCH, f"Von {n} holen", self._pull, self._import_on, self._import_playlists),
            card(SEND, f"Zu {n} schicken", self._push, self._create, self._playlists, switch=direction)))

        # Experteneinstellungen
        self.expert_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.expert_box.append(label("Diese Track-Daten abgleichen"))
        self._fields = {}
        grid = Gtk.Grid(column_spacing=18, row_spacing=4)
        for i, (name, text) in enumerate(side.fields):
            check = Gtk.CheckButton(label=text, active=name in saved["fields"])
            check.connect("toggled", self._on_change)
            grid.attach(check, i % 3, i // 3, 1, 1)
            self._fields[name] = check
        self.expert_box.append(grid)
        self._prefer = self._choice("Haben beide Seiten eine Playlist geändert, gilt", side.prefer(), saved["prefer"])
        mode = saved["import"] if saved["import"] != "none" else ("base" if self._base_folder else "all")
        self._import = self._choice("Neue Tracks holen:", IMPORT_MODES, mode)
        self._more = Gtk.CheckButton(label="Auch andere Listen zur Auswahl zeigen", active=saved["more_lists"],
                                     tooltip_text="Einträge außerhalb von „Playlists“ (Mediathek, Formate, "
                                                  f"Favoriten …); sie gehen nur zu {n}")
        self._more.connect("toggled", self._on_more_toggled)
        self.expert_box.append(self._more)
        if expert_switch is not None:
            self.append(self.expert_box)
            expert_switch.only(self.expert_box, self.differs)
            for check in (*self._fields.values(), self._more):
                expert_switch.watch(check, "toggled")
            for drop in (self._prefer, self._import):
                expert_switch.watch(drop, "notify::selected")
        self._notes()

    def _choice(self, text, entries, value):
        """Zeile mit Auswahl in den Experteneinstellungen; entries: [(Wert, Text)]."""
        row = Gtk.Box(spacing=8)
        row.append(Gtk.Label(label=text))
        drop = Gtk.DropDown.new_from_strings([shown for _v, shown in entries])
        drop.set_selected([v for v, _t in entries].index(value))
        drop.connect("notify::selected", self._on_import if entries is IMPORT_MODES else self._on_change)
        row.append(drop)
        self.expert_box.append(row)
        return drop

    def differs(self):
        """Weicht eine Experteneinstellung vom Standard ab?"""
        return (not all(c.get_active() for c in self._fields.values()) or self._prefer.get_selected() != 0
                or self._more.get_active() or bool(self._base_folder) and self._import_mode() == "all")

    def _notes(self):
        """Erklärungen in den Zeilen, die von der Auswahl abhängen."""
        chosen = ", ".join(SHORT[name] for name, check in self._fields.items() if check.get_active())
        for row in (self._pull, self._push):
            row.set_note(chosen or "nichts ausgewählt (Experteneinstellungen)")
        self._import_on.set_note(IMPORT_NOTES[IMPORT_MODES[self._import.get_selected()][0]])
        if self.tree is not None:
            leaves = [item for item in self.tree.all_items() if not self.tree.children(item) and item.kind != "folder"
                      and self.tree.parent.get(item) is not None]
            count = sum(item in self.tree.checked for item in leaves)
            self._playlists.set_note(f"{count} von {len(leaves)} ausgewählt, in beide Richtungen" if leaves else
                                     "noch keine vorhanden")
            self._choose.set_sensitive(self._playlists.get_active())
        for widget in (self._prefer, self._more):
            widget.set_sensitive(self._playlists.get_active())
        self._import.set_sensitive(self._import_on.get_active())

    def _on_change(self, *_args):
        self._notes()
        self._changed()

    def _on_more_toggled(self, check):
        """Auswahl mit oder ohne die Einträge außerhalb von „Playlists“ neu aufbauen."""
        if self.tree is not None:
            old = self._settings.get(self.side.marks)
            marks = {**(old if isinstance(old, dict) else {}), **self.tree.marks()}
            self.tree = self._make_tree(check.get_active(), marks)
            self.tree.on_change = self._on_change
            self._scroller.set_child(self.tree.widget())
        self._on_change()

    def _on_import(self, *_args):
        self._import_touched |= not self._setting
        self._on_change()

    def light(self, on):
        """Die Zeilen von „Zu … schicken“ blass zeigen (on: wieder normal)."""
        for row in (self._push, self._create, self._playlists):
            row.set_sensitive(on)

    def set_base_folder(self, folder):
        """Der Basis-Pfad wurde (in den Einstellungen) geändert: Vorgabe für unbekannte Tracks
        anpassen, solange der Nutzer sie hier nicht selbst gewählt hat."""
        folder = folder or ""
        if bool(folder) == bool(self._base_folder):
            self._base_folder = folder
            return
        self._base_folder = folder
        base_index = next(i for i, (k, _l) in enumerate(IMPORT_MODES) if k == "base")
        all_index = next(i for i, (k, _l) in enumerate(IMPORT_MODES) if k == "all")
        self._setting = True
        try:
            if folder and not self._import_touched:
                self._import.set_selected(base_index)
                self._import_on.set_active(True)
            elif not folder and self._import.get_selected() == base_index:
                self._import_on.set_active(False)        # ohne Basis-Pfad: nichts übernehmen
                self._import.set_selected(all_index)
        finally:
            self._setting = False

    def _import_mode(self):
        return IMPORT_MODES[self._import.get_selected()][0] if self._import_on.get_active() else "none"

    def options(self):
        return {"fields": {n for n, c in self._fields.items() if c.get_active()},
                "prefer": self.side.prefer()[self._prefer.get_selected()][0],
                "prefer_fields": fieldsources.two_way_prefer(self._settings, self.side.page,
                                                             dict(self.side.fields)),
                "data_pull": self._pull.get_active(),
                "data_push": self._push.get_active(),
                "create": self._create.get_active(),
                "import": self._import_mode(),
                "base_folder": self._base_folder,
                "playlists_export": self._playlists.get_active(),
                "playlists_import": self._import_playlists.get_active(),
                "more_lists": self._more.get_active()}

    def store(self, settings):
        store_options(settings, self.options(), self.tree, self.side, legacy=self._settings)

    def show_counts(self, plan, opts):
        """Anzahl der Änderungen in den Zeilen; ausgeschaltete Track-Daten zeigen, was liegen bleibt."""
        labels = self.side.field_labels
        for row, action in ((self._pull, PULL), (self._push, PUSH)):
            found = [a for a in plan.actions + plan.held if a.action == action]
            fields = {}
            for a in found:
                fields[a.field] = fields.get(a.field, 0) + 1
            row.set_count(len({a.track.id for a in found}), "\n".join(f"{labels[f]}: {c}" for f, c in fields.items()) or None)
        self._import_on.set_count(len(plan.from_mixxx) if opts["import"] != "none" else None)
        self._create.set_count(len(plan.to_mixxx) if opts["create"] else None)
        self._import_playlists.set_count((len(plan.pl_import) if plan.pl_import_changed else 0)
                                         if opts["playlists_import"] else None)
        n, lists = self.side.name, (plan.pl_create, plan.pl_push, plan.pl_pull, plan.pl_delete)
        self._playlists.set_count(sum(map(len, lists)) if opts["playlists_export"] else None, "\n".join(
            f"{text}: {len(entries)}" for text, entries in zip(
                (f"neu in {n}", f"geändert, zu {n}", f"geändert in {n}, kommt zurück", f"in {n} entfernt"), lists)
            if entries) or None)


class MixxxWindow(SyncShell):
    """on_apply(plan, options) wird beim Anwenden gerufen; is_running() prüft, ob Mixxx läuft. Gibt es nichts
    anzuwenden, lassen sich geänderte Optionen trotzdem merken; on_stored() sichert dann die Einstellungen.

    make_tree(more, marks): checktree.CheckTree mit der Playlist-Auswahl; playlists_of(tree) liefert daraus die
    Playlists im Format von mixxxsync.plan. on_direction(Fenster, beide?): Die Karte „Zu … schicken“ bekommt einen
    Schalter; aus heißt nur holen. open_sources(Fenster, danach): Einstellungen auf der Seite „Quellen“."""

    both_ways = True

    def __init__(self, parent, library, make_tree, playlists_of, mdata, base, settings, on_apply, is_running,
                 existing_import=None, side=MIXXX, on_direction=None, on_stored=None, open_sources=None):
        n = side.name
        super().__init__(title=f"Mit {n} abgleichen",
                         transient_for=parent, modal=True)
        self.side = side
        self.set_default_size(780, -1)
        self.library, self.mdata, self.base = library, mdata, base
        self.our_playlists = lambda: playlists_of(self._opts.tree)
        self._settings, self._on_apply, self._is_running = settings, on_apply, is_running
        self._on_stored = on_stored or (lambda: None)
        self._plan, self._only_store = None, False
        self._existing_import = existing_import
        self._first = not base.get("tracks")
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                      margin_top=14, margin_bottom=14, margin_start=16, margin_end=16)
        self._summary = label("", "dim-label", tooltip_text=f"{side.source_label}: {mdata.path}")
        box.append(self._summary)
        self._box, self.spare_lines, self.stamp = box, 4, getattr(mdata, "mtime", None)

        self._running = Hint("Erneut prüfen", lambda: self._refresh(), warning=True)
        box.append(self._running)

        self._preview = busy.Preview(self._prepare, self._show, self._wait)
        self._refresh = self._preview.refresh           # nach geänderten Optionen neu rechnen
        switch = None
        if on_direction is not None:
            switch = self.direction = Gtk.Switch(active=True, tooltip_text=f"Ausschalten, um nur von {n} zu holen")
            switch.connect("notify::active", lambda s, _p: on_direction(self.shell, s.get_active()))
        self._opts = MixxxOptions(settings, make_tree, lambda: self._refresh(), side=side, direction=switch)
        box.append(self._opts)
        self._opened_with = self._choice()

        self._conflicts = Hint("Ändern …", (lambda: open_sources(self.shell, self._refresh)) if open_sources else None)
        box.append(self._conflicts)
        self._effects = label(selectable=True)
        box.append(self._effects)
        self._details = Gtk.TextView(editable=False, cursor_visible=False, monospace=True,
                                     wrap_mode=Gtk.WrapMode.NONE)
        scroll = Gtk.ScrolledWindow(child=self._details, min_content_height=140,
                                    max_content_height=260, propagate_natural_height=True)
        details = Gtk.Expander(label="Alle Änderungen ansehen", child=scroll)
        details.connect("notify::expanded", lambda *_a: self.shrink())
        box.append(details)
        self._expert = expert.ExpertGroup(settings.get(expert.KEY, False), self._on_expert)
        box.append(self._expert.section(self._opts.expert_box, changed=self._opts.differs))

        buttons = Gtk.Box(spacing=8, halign=Gtk.Align.END, valign=Gtk.Align.END, vexpand=True)
        cancel = Gtk.Button(label="Abbrechen")
        cancel.connect("clicked", lambda _b: self.close())
        self._apply_button = Gtk.Button(label="Abgleichen", css_classes=["suggested-action"])
        self._apply_button.connect("clicked", self._apply)
        buttons.append(cancel)
        buttons.append(self._apply_button)
        box.append(buttons)
        self.set_child(Gtk.ScrolledWindow(child=box, hscrollbar_policy=Gtk.PolicyType.NEVER,
                                          propagate_natural_height=True,
                                          max_content_height=_available_height(parent, 120)))

    def light(self, on):
        self._opts.light(on)

    def prepare(self, then):
        """Vorschau zum ersten Mal berechnen (im Hintergrund), danach then(Fehler oder None)."""
        self._preview.open(self, "Vorschau berechnen", then)

    def has_changes(self):
        """Gibt es etwas abzugleichen? (nach prepare)"""
        return self._plan is not None and self._plan.has_changes()

    def _on_expert(self, expanded):
        self._settings[expert.KEY] = expanded
        self._on_stored()
        self.shrink()

    def options(self):
        return self._opts.options()

    def _choice(self):
        """Optionen und Häkchen so, wie sie gemerkt würden (zum Vergleichen)."""
        chosen = {}
        self._opts.store(chosen)
        return chosen

    def _prepare(self):
        """Optionen und Playlists lesen; Rückgabe: die Rechnung für den Hintergrund."""
        opts, playlists, library = self.options(), self.our_playlists(), dict(self.library)
        return lambda: (opts, ms.plan(library, playlists, self.mdata, self.base, opts,
                                      self._existing_import, backend=self.side.backend))

    def _wait(self):
        self._apply_button.set_sensitive(False)          # die Zahlen bleiben stehen, bis die neuen da sind
        self._expert.update()

    def _show(self, result, error):
        if error is not None:
            self._effects.set_label(f"Die Vorschau ließ sich nicht berechnen: {error}")
            self._effects.set_visible(True)
            return
        opts, plan = result
        self._plan = plan
        n, folder = self.side.name, self.side.import_folder
        pairs = f"{len(plan.pairs):,}".replace(",", ".")
        self._summary.set_label(
            f"{pairs} {'Track' if len(plan.pairs) == 1 else 'Tracks'} auf beiden Seiten. Nichts wird geändert, bis du auf "
            f"„Abgleichen“ klickst.")
        self._opts.show_counts(plan, opts)
        conflicts = [a for a in plan.actions if a.conflict]
        won = sum(a.action == PULL for a in conflicts)
        count = "1 Angabe ist" if len(conflicts) == 1 else f"{len(conflicts)} Angaben sind"
        self._conflicts.show_text("" if not conflicts else f"{count} auf beiden Seiten verschieden. Es gilt " + (
            "Back2Back." if not won else f"{n}." if won == len(conflicts) else
            f"{won}-mal {n}, {len(conflicts) - won}-mal Back2Back."))
        lines = ["Erster Abgleich: Was eine Seite nicht hat, füllt die andere."] if self._first else []
        skipped = plan.only_mixxx - len(plan.from_mixxx) - plan.missing_files
        if skipped and opts["import"] != "none":
            lines.append(f"{skipped} Track(s), die nur {n} kennt, bleiben außerhalb der Mediathek "
                         f"(auch in „Abgleich → {folder}“ fehlen sie).")
        if opts["import"] == "base" and not opts["base_folder"]:
            lines.append("Kein Basis-Pfad eingestellt (Einstellungen → Mediathek) – neue Tracks werden nicht geholt.")
        if plan.no_file:
            lines.append(f"{plan.no_file} Track(s) aus Back2Back werden nicht in {n} angelegt: "
                         "ihre Audiodatei fehlt auf diesem Gerät.")
        if plan.missing_files:
            lines.append(f"{plan.missing_files} {n}-Track(s) ohne Datei bleiben außen vor.")
        running = self._is_running()
        self._running.show_text(f"{n} läuft gerade. Bitte {n} beenden – sonst überschreibt es die Änderungen beim "
                                "Schließen." if running else "")
        can_apply = plan.has_changes()
        # Nichts anzuwenden, aber andere Optionen gewählt: dieselbe Taste merkt sie dann nur
        self._only_store = (running or not can_apply) and self._choice() != self._opened_with
        if not can_apply:
            lines.append("Nichts zu tun: " + ("Was eingeschaltet ist, stimmt überein." if plan.held else
                                              "Beide Seiten stimmen überein."))
        if self._only_store:
            lines.append("„Auswahl speichern“ merkt sich die geänderten Optionen für den nächsten Abgleich.")
        self._effects.set_label("\n".join(lines))
        self._effects.set_visible(bool(lines))
        self._apply_button.set_label("Auswahl speichern" if self._only_store else "Abgleichen")
        self._apply_button.set_sensitive(self._only_store or can_apply and not running)
        self._show_details(plan)
        self.grow()

    def _show_details(self, plan):
        lines = []
        n, labels = self.side.name, self.side.field_labels
        for action in plan.actions[:DETAIL_LIMIT]:
            arrow = f"← {n}" if action.action == PULL else f"→ {n}"
            old, new = ((action.ours, action.theirs) if action.action == PULL
                        else (action.theirs, action.ours))
            lines.append(f"{arrow}  {labels[action.field]}: {_shown(action.field, old)} -> "
                         f"{_shown(action.field, new)}{'  (beide geändert)' if action.conflict else ''}"
                         f"   [{action.track.artist} - {action.track.title}]")
        if len(plan.actions) > DETAIL_LIMIT:
            lines.append(f"… und {len(plan.actions) - DETAIL_LIMIT} weitere")
        for track in plan.to_mixxx[:DETAIL_LIMIT]:
            lines.append(f"neu in {n}: {track.artist} - {track.title}")
        for mt in plan.from_mixxx[:DETAIL_LIMIT]:
            lines.append(f"neu aus {n}: {mt.artist} - {mt.title}  ({mt.location})")
        names = ms.NAME_SEPARATOR
        lines += [f"Playlist neu in {n}: {names.join(p)}" for p, _i in plan.pl_create]
        lines += [f"Playlist → {n}: {names.join(p)}" for p, _m, _i in plan.pl_push]
        lines += [f"Playlist ← {n}: {names.join(p)}" for p, _i in plan.pl_pull]
        lines += [f"Playlist in {n} entfernt: {t}" for t, _m in plan.pl_delete]
        self._details.get_buffer().set_text("\n".join(lines) or "Keine Änderungen.")

    def _apply(self, _button):
        if self._only_store:
            self._opts.store(self._settings)
            self._on_stored()
            self.close()
            return
        if self._is_running():
            self._refresh()
            return
        opts = self.options()
        self._opts.store(self._settings)
        self.close()
        self._on_apply(self._plan, opts)
