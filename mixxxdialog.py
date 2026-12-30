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
from merge3 import PULL
from trackeditor import _available_height

DETAIL_LIMIT = 40
IMPORT_MODES = [("base", "nur aus dem Basis-Pfad"), ("all", "alle")]   # sonst "none"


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
    import_label: str            # Schalter „Playlists … importieren“
    playlist_kind: str           # „Mixxx-Playlist(s)/Crate(s)“ …
    backend: object = None       # mixxxsync.Backend (None = Mixxx)

    def prefer(self):
        return [("ours", "Back2Back"), ("theirs", self.name)]


MIXXX = Side("Mixxx", ms.FIELDS, ms.FIELD_LABELS, ms.IMPORT_FOLDER, "sync_mixxx", "mixxx_marks", "mixxx",
             "Mixxx-Datenbank", "Playlists und Crates importieren", "Mixxx-Playlist(s)/Crate(s)")
PREFER = MIXXX.prefer()


def traktor_side(backend=None):
    import traktorsync as ts
    return Side("Traktor", ts.FIELDS, ts.FIELD_LABELS, ts.IMPORT_FOLDER, "sync_traktor_both", "traktor_marks",
                "traktor", "collection.nml", "Übrige Traktor-Playlists importieren", "Traktor-Playlist(s)",
                backend)


def _label(text="", **props):
    return Gtk.Label(label=text, xalign=0, wrap=True, **props)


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
                              "create": opts["create"], "import_mode": opts["import"],
                              "playlists_export": opts["playlists_export"],
                              "playlists_import": opts["playlists_import"],
                              "more_lists": opts["more_lists"]}
    if tree is not None:               # Häkchen außerhalb der gezeigten Einträge bleiben gemerkt
        old = settings.get(side.marks)
        settings[side.marks] = {**(old if isinstance(old, dict) else {}), **tree.marks()}


class MixxxOptions(Gtk.Box):
    """Die Optionen des Mixxx-Abgleichs samt Playlist-Auswahl; im Abgleich-Fenster und in den
    Einstellungen (dieselben Werte; sie gelten von Hand und beim Programmstart). make_tree(more, marks) -> checktree.CheckTree
    (more: auch die Einträge außerhalb von „Playlists“) oder None. expert_switch: expert.ExpertSwitch
    der Einstellungen; ohne ihn stehen unbekannte Tracks, Playlists und Crates importieren und
    „Weitere Listen zeigen“ nur im Expertenmodus da (oder wenn sie von der Vorgabe abweichen)."""

    def __init__(self, settings, make_tree=None, on_change=None, expert_switch=None, side=MIXXX):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.side = side
        n = side.name
        self._settings = settings
        self._expert_switch = expert_switch
        self._changed = on_change or (lambda: None)
        saved = saved_options(settings, side)
        self._make_tree = make_tree
        self.tree = make_tree(saved["more_lists"], None) if make_tree is not None else None
        tree = self.tree

        self._fields = {}
        grid = Gtk.Grid(column_spacing=18, row_spacing=4)
        for i, (name, text) in enumerate(side.fields):
            check = Gtk.CheckButton(label=text, active=name in saved["fields"])
            check.connect("toggled", lambda _c: self._changed())
            grid.attach(check, i % 2, i // 2, 1, 1)
            self._fields[name] = check
        self.append(grid)

        self.append(_label("Bei Feldern, die beide Seiten geändert haben, gewinnt die Hauptquelle "
                           "(Einstellungen → Quellen).", css_classes=["dim-label"]))

        self._create = self._option(f"Fehlende Tracks in {n} anlegen", saved["create"])
        # Tracks, die nur Mixxx kennt (z. B. von anderen USB-Sticks): Haken + Auswahl, woher
        row = Gtk.Box(spacing=8)
        self._import_on = Gtk.CheckButton(label=f"Unbekannte Tracks aus {n} importieren",
                                          active=saved["import"] != "none",
                                          tooltip_text=f"Tracks, die nur {n} kennt (z. B. von anderen USB-Sticks)")
        self._import = Gtk.DropDown.new_from_strings([label for _k, label in IMPORT_MODES])
        has_base = bool(saved["base_folder"])
        mode = saved["import"] if saved["import"] != "none" else ("base" if has_base else "all")
        self._import.set_selected(next(i for i, (k, _l) in enumerate(IMPORT_MODES) if k == mode))
        self._import.set_visible(self._import_on.get_active())
        self._base_folder = saved["base_folder"]
        self._import_touched = False                     # hat der Nutzer hier selbst gewählt?
        self._setting = False
        self._import_on.connect("toggled", self._on_import_toggled)
        self._import.connect("notify::selected", self._on_import_selected)
        row.append(self._import_on)
        row.append(self._import)
        self.append(row)
        self._expert_only(row, lambda: self._import_mode() != ("base" if self._base_folder else "none"),
                          (self._import_on, "toggled"), (self._import, "notify::selected"))
        self._import_playlists = self._option(f"{side.import_label} (nur lesen, unter „Abgleich → {side.import_folder}“)",
                                              saved["playlists_import"])
        self._import_playlists.set_tooltip_text(f"Kommen aus {n} nach Back2Back; Änderungen gehen nicht zurück")
        self._expert_only(self._import_playlists, lambda: not self._import_playlists.get_active(),
                          (self._import_playlists, "toggled"))
        self._playlists = self._option(f"Playlists mit {n} synchronisieren", saved["playlists_export"])
        self._more = Gtk.CheckButton(label="Weitere Listen zeigen", active=saved["more_lists"],
                                     tooltip_text="Auch Einträge außerhalb von „Playlists“ (Mediathek, Formate, "
                                                  f"Favoriten …) zur Auswahl; sie gehen nur nach {n}")
        self._more.connect("toggled", self._on_more_toggled)
        self._expert_only(self._more, lambda: self._more.get_active(), (self._more, "toggled"))
        # Alles, was nur für synchronisierte Playlists gilt; ohne sie ausgeblendet
        self._playlist_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin_start=24)
        row = Gtk.Box(spacing=8)
        row.append(Gtk.Label(label="Haben beide Seiten eine Playlist geändert, gewinnt"))
        self._prefer = Gtk.DropDown.new_from_strings([label for _k, label in side.prefer()])
        self._prefer.set_selected(1 if saved["prefer"] == "theirs" else 0)
        self._prefer.connect("notify::selected", lambda *_a: self._changed())
        row.append(self._prefer)
        self._playlist_box.append(row)
        self._playlist_box.append(self._more)
        if tree is not None:
            tree.on_change = self._changed
            self._scroller = Gtk.ScrolledWindow(child=tree.widget(), min_content_height=150,
                                                max_content_height=260, propagate_natural_height=True,
                                                has_frame=True)
            self._playlist_box.append(self._scroller)
        self.append(self._playlist_box)
        self._playlist_box.set_visible(self._playlists.get_active())
        self._playlists.connect("toggled", self._on_playlists_toggled)

    def _expert_only(self, widget, differs, *watch):
        """widget nur im Expertenmodus zeigen, oder wenn differs() (weicht von der Vorgabe ab)."""
        if self._expert_switch is not None:
            self._expert_switch.only(widget, differs)
            for source, signal in watch:
                self._expert_switch.watch(source, signal)
        else:
            widget.set_visible(bool(self._settings.get(expert.KEY)) or differs())

    def _on_playlists_toggled(self, check):
        self._playlist_box.set_visible(check.get_active())
        if isinstance(self.get_root(), MixxxWindow):
            self.get_root()._shrink()

    def _on_more_toggled(self, check):
        """Auswahl mit oder ohne die Einträge außerhalb von „Playlists“ neu aufbauen."""
        if self.tree is not None and self._make_tree is not None:
            old = self._settings.get(self.side.marks)
            marks = {**(old if isinstance(old, dict) else {}), **self.tree.marks()}
            self.tree = self._make_tree(check.get_active(), marks)
            self.tree.on_change = self._changed
            self._scroller.set_child(self.tree.widget())
        self._changed()

    def _on_import_toggled(self, check):
        self._import.set_visible(check.get_active())
        self._import_touched |= not self._setting
        self._changed()

    def _on_import_selected(self, *_a):
        self._import_touched |= not self._setting
        self._changed()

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

    def _option(self, text, active):
        check = Gtk.CheckButton(label=text, active=bool(active))
        check.connect("toggled", lambda _c: self._changed())
        self.append(check)
        return check

    def _import_mode(self):
        return IMPORT_MODES[self._import.get_selected()][0] if self._import_on.get_active() else "none"

    def options(self):
        return {"fields": {n for n, c in self._fields.items() if c.get_active()},
                "prefer": self.side.prefer()[self._prefer.get_selected()][0],
                "prefer_fields": fieldsources.two_way_prefer(self._settings, self.side.page,
                                                             dict(self.side.fields)),
                "create": self._create.get_active(),
                "import": self._import_mode(),
                "base_folder": self._base_folder,
                "playlists_export": self._playlists.get_active(),
                "playlists_import": self._import_playlists.get_active(),
                "more_lists": self._more.get_active()}

    def store(self, settings):
        store_options(settings, self.options(), self.tree, self.side, legacy=self._settings)


class MixxxWindow(Gtk.Window):
    """on_apply(plan, options) wird beim Anwenden gerufen; is_running() prüft, ob Mixxx läuft. Gibt es nichts
    anzuwenden, lassen sich geänderte Optionen trotzdem merken; on_stored() sichert dann die Einstellungen.

    make_tree(more, marks): checktree.CheckTree mit der Playlist-Auswahl; playlists_of(tree) liefert daraus die
    Playlists im Format von mixxxsync.plan."""

    def __init__(self, parent, library, make_tree, playlists_of, mdata, base, settings, on_apply, is_running,
                 existing_import=None, side=MIXXX, direction=None, on_stored=None):
        n = side.name
        super().__init__(title=f"Mit {n} abgleichen",
                         transient_for=parent, modal=True)
        self.side = side
        self.set_default_size(720, -1)
        self.library, self.mdata, self.base = library, mdata, base
        self.our_playlists = lambda: playlists_of(self._opts.tree)
        self._settings, self._on_apply, self._is_running = settings, on_apply, is_running
        self._on_stored = on_stored or (lambda: None)
        self._plan, self._only_store = None, False
        self._existing_import = existing_import
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10,
                      margin_top=14, margin_bottom=14, margin_start=16, margin_end=16)
        if direction is not None:                       # Zeile „Richtung“ (syncdialog.direction_row)
            box.append(direction)
        first = not base.get("tracks")
        box.append(_label(f"{side.source_label}: {mdata.path}" + (
            "\nErster Abgleich: Wo eine Seite leer ist, füllt die andere sie; wo beide etwas haben, "
            "gilt die Hauptquelle (Einstellungen → Quellen)." if first else "")))
        self._summary = _label()
        box.append(self._summary)

        self._running = Gtk.Box(spacing=8)
        self._running.append(_label(f"{n} läuft gerade. Bitte {n} beenden – sonst überschreibt es "
                                    "die Änderungen beim Schließen.", hexpand=True,
                                    css_classes=["error"]))
        again = Gtk.Button(label="Erneut prüfen")
        again.connect("clicked", lambda _b: self._refresh())
        self._running.append(again)
        box.append(self._running)

        self._preview = busy.Preview(self._prepare, self._show, self._wait)
        self._refresh = self._preview.refresh           # nach geänderten Optionen neu rechnen
        self._opts = MixxxOptions(settings, make_tree, lambda: self._refresh(), side=side)
        box.append(self._opts)
        self._opened_with = self._choice()

        self._effects = _label(selectable=True)
        box.append(self._effects)
        self._details = Gtk.TextView(editable=False, cursor_visible=False, monospace=True,
                                     wrap_mode=Gtk.WrapMode.NONE)
        scroll = Gtk.ScrolledWindow(child=self._details, min_content_height=140,
                                    max_content_height=260, propagate_natural_height=True)
        details = Gtk.Expander(label="Details", child=scroll)
        details.connect("notify::expanded", lambda *_a: self._shrink())
        box.append(details)

        buttons = Gtk.Box(spacing=8, halign=Gtk.Align.END)
        cancel = Gtk.Button(label="Abbrechen")
        cancel.connect("clicked", lambda _b: self.close())
        self._apply_button = Gtk.Button(label="Anwenden", css_classes=["suggested-action"])
        self._apply_button.connect("clicked", self._apply)
        buttons.append(cancel)
        buttons.append(self._apply_button)
        box.append(buttons)
        self.set_child(Gtk.ScrolledWindow(child=box, hscrollbar_policy=Gtk.PolicyType.NEVER,
                                          propagate_natural_height=True,
                                          max_content_height=_available_height(parent, 120)))

    def prepare(self, then):
        """Vorschau zum ersten Mal berechnen (im Hintergrund), danach then(Fehler oder None)."""
        self._preview.open(self, "Vorschau berechnen", then)

    def has_changes(self):
        """Gibt es etwas abzugleichen? (nach prepare)"""
        return self._plan is not None and self._plan.has_changes()

    def _shrink(self):
        """Nach dem Zuklappen wieder auf die nötige Höhe schrumpfen (sonst bleibt unten Leere)."""
        self.set_default_size(self.get_width(), -1)
        self.queue_resize()

    def _import_mode(self):
        return IMPORT_MODES[self._import.get_selected()][0] if self._import_on.get_active() else "none"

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
        self._apply_button.set_sensitive(False)
        self._effects.set_label("Vorschau wird berechnet …")

    def _show(self, result, error):
        if error is not None:
            self._effects.set_label(f"Die Vorschau ließ sich nicht berechnen: {error}")
            return
        opts, plan = result
        self._plan = plan
        n, labels, folder = self.side.name, self.side.field_labels, self.side.import_folder
        known = sum(1 for t in self.mdata.tracks.values() if not t.deleted)
        self._summary.set_label(
            f"Zugeordnet: {len(plan.pairs)} Tracks · nur in Back2Back: {len(plan.to_mixxx) if opts['create'] else '–'}"
            f" · {n} kennt {known} Tracks")
        pull, push, conflicts = plan.counts()
        lines = []
        if pull:
            lines.append(f"Aus {n} übernehmen: " + " · ".join(
                f"{labels[f]} {count}" for f, count in pull.items()))
        if push:
            lines.append(f"Nach {n} schreiben: " + " · ".join(
                f"{labels[f]} {count}" for f, count in push.items()))
        if conflicts:
            won = sum(1 for a in plan.actions if a.conflict and a.action == PULL)
            lines.append(f"Auf beiden Seiten geändert: {conflicts} Feld(er) – laut Hauptquelle gilt "
                         f"bei {won} {n}, bei {conflicts - won} Back2Back.")
        if plan.to_mixxx:
            lines.append(f"Neu in {n}: {len(plan.to_mixxx)} Track(s)")
        if plan.from_mixxx:
            lines.append(f"Neu in der Mediathek: {len(plan.from_mixxx)} Track(s) aus {n}")
        skipped = plan.only_mixxx - len(plan.from_mixxx) - plan.missing_files
        if skipped:
            lines.append(f"{skipped} Track(s), die nur {n} kennt, bleiben außerhalb der Mediathek "
                         f"(auch in „Abgleich → {folder}“ fehlen sie).")
        if opts["import"] == "base" and not opts["base_folder"]:
            lines.append("Kein Basis-Pfad eingestellt (Einstellungen → Mediathek) – es wird nichts übernommen.")
        if plan.no_file:
            lines.append(f"{plan.no_file} Track(s) aus Back2Back werden nicht in {n} angelegt: "
                         "ihre Audiodatei fehlt auf diesem Gerät.")
        if plan.missing_files:
            lines.append(f"{plan.missing_files} {n}-Track(s) ohne Datei bleiben außen vor.")
        if opts["playlists_export"]:
            parts = [f"{len(plan.pl_create)} neu", f"{len(plan.pl_push)} nach {n}",
                     f"{len(plan.pl_pull)} aus {n}", f"{len(plan.pl_delete)} in {n} entfernt"]
            lines.append("Playlists: " + " · ".join(parts))
        if opts["playlists_import"]:
            lines.append(f"„Abgleich → {folder}“ ({len(plan.pl_import)} {self.side.playlist_kind}) "
                         + ("wird aktualisiert" if plan.pl_import_changed else "unverändert"))
        running = self._is_running()
        self._running.set_visible(running)
        can_apply = plan.has_changes()
        # Nichts anzuwenden, aber andere Optionen gewählt: dieselbe Taste merkt sie dann nur
        self._only_store = (running or not can_apply) and self._choice() != self._opened_with
        if not can_apply:
            lines.append("Nichts zu übernehmen: beide Seiten stimmen überein" + (
                "." if self._only_store else " – deshalb ist „Anwenden“ gesperrt."))
        if self._only_store:
            lines.append("„Auswahl speichern“ merkt sich die geänderten Optionen für den nächsten Abgleich.")
        self._effects.set_label("\n".join(lines))
        self._apply_button.set_label("Auswahl speichern" if self._only_store else "Anwenden")
        self._apply_button.set_sensitive(self._only_store or can_apply and not running)
        self._show_details(plan)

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
