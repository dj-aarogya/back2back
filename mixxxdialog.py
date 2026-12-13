"""Fenster „Mit Mixxx abgleichen“: Optionen, Vorschau, Anwenden (Rechenarbeit in mixxxsync.py)."""
import gi
gi.require_version("Gtk", "4.0")
from gi.repository import Gtk

import mixxxsync as ms
from merge3 import PULL

DETAIL_LIMIT = 40
PREFER = [("ours", "Back2Back"), ("theirs", "Mixxx")]
IMPORT_MODES = [("none", "nicht in die Mediathek übernehmen"),
                ("base", "nur aus dem Basis-Pfad übernehmen"),
                ("all", "alle in die Mediathek übernehmen")]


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


class MixxxWindow(Gtk.Window):
    """on_apply(plan, options) wird beim Anwenden gerufen; is_running() prüft, ob Mixxx läuft."""

    def __init__(self, parent, library, our_playlists, mdata, base, settings, on_apply, is_running,
                 existing_import=None):
        super().__init__(title="Mit Mixxx abgleichen", transient_for=parent, modal=True)
        self.set_default_size(720, 680)
        self.library, self.our_playlists, self.mdata, self.base = library, our_playlists, mdata, base
        self._settings, self._on_apply, self._is_running = settings, on_apply, is_running
        self._plan = None
        self._existing_import = existing_import
        saved = settings.get("sync_mixxx")
        saved = saved if isinstance(saved, dict) else {}

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10,
                      margin_top=14, margin_bottom=14, margin_start=16, margin_end=16)
        first = not base.get("tracks")
        box.append(_label(f"Mixxx-Datenbank: {mdata.path}" + (
            "\nErster Abgleich: Wo eine Seite leer ist, füllt die andere sie; wo beide etwas haben, "
            "gilt die unten gewählte Seite." if first else "")))
        self._summary = _label()
        box.append(self._summary)

        self._running = Gtk.Box(spacing=8)
        self._running.append(_label("Mixxx läuft gerade. Bitte Mixxx beenden – sonst überschreibt es "
                                    "die Änderungen beim Schließen.", hexpand=True,
                                    css_classes=["error"]))
        again = Gtk.Button(label="Erneut prüfen")
        again.connect("clicked", lambda _b: self._refresh())
        self._running.append(again)
        box.append(self._running)

        box.append(_label("In beiden Richtungen abgleichen:", css_classes=["heading"]))
        wanted = saved.get("fields")
        wanted = set(wanted) if isinstance(wanted, list) else {f for f, _l in ms.FIELDS}
        self._fields = {}
        grid = Gtk.Grid(column_spacing=18, row_spacing=4)
        for i, (name, text) in enumerate(ms.FIELDS):
            check = Gtk.CheckButton(label=text, active=name in wanted)
            check.connect("toggled", lambda _c: self._refresh())
            grid.attach(check, i % 2, i // 2, 1, 1)
            self._fields[name] = check
        box.append(grid)

        row = Gtk.Box(spacing=8)
        row.append(_label("Bei Änderungen auf beiden Seiten gewinnt"))
        self._prefer = Gtk.DropDown.new_from_strings([label for _k, label in PREFER])
        prefer = saved.get("prefer", "ours")
        self._prefer.set_selected(1 if prefer == "theirs" else 0)
        self._prefer.connect("notify::selected", lambda *_a: self._refresh())
        row.append(self._prefer)
        box.append(row)

        self._create = self._option(box, "Fehlende Tracks in Mixxx anlegen", saved.get("create", True))
        row = Gtk.Box(spacing=8)
        row.append(_label("Tracks, die nur Mixxx kennt (z. B. von anderen USB-Sticks)"))
        self._import = Gtk.DropDown.new_from_strings([label for _k, label in IMPORT_MODES])
        mode = saved.get("import_mode", "none")
        self._import.set_selected(next((i for i, (k, _l) in enumerate(IMPORT_MODES) if k == mode), 0))
        self._import.connect("notify::selected", lambda *_a: self._refresh())
        row.append(self._import)
        box.append(row)
        self._playlists = self._option(
            box, "Playlists abgleichen (in Mixxx als „Ordner / Playlist“; übrige Mixxx-Playlists und "
            f"Crates kommen schreibgeschützt in „{ms.IMPORT_FOLDER}“)", saved.get("playlists", True))

        self._effects = _label(selectable=True)
        box.append(self._effects)
        self._details = Gtk.TextView(editable=False, cursor_visible=False, monospace=True,
                                     wrap_mode=Gtk.WrapMode.NONE)
        scroll = Gtk.ScrolledWindow(child=self._details, min_content_height=140,
                                    max_content_height=260, propagate_natural_height=True)
        box.append(Gtk.Expander(label="Details", child=scroll))

        buttons = Gtk.Box(spacing=8, halign=Gtk.Align.END)
        cancel = Gtk.Button(label="Abbrechen")
        cancel.connect("clicked", lambda _b: self.close())
        self._apply_button = Gtk.Button(label="Anwenden", css_classes=["suggested-action"])
        self._apply_button.connect("clicked", self._apply)
        buttons.append(cancel)
        buttons.append(self._apply_button)
        box.append(buttons)
        self.set_child(Gtk.ScrolledWindow(child=box, hscrollbar_policy=Gtk.PolicyType.NEVER,
                                          propagate_natural_height=True))
        self._refresh()

    def _option(self, box, text, active):
        check = Gtk.CheckButton(label=text, active=bool(active))
        check.connect("toggled", lambda _c: self._refresh())
        box.append(check)
        return check

    def options(self):
        return {"fields": {n for n, c in self._fields.items() if c.get_active()},
                "prefer": PREFER[self._prefer.get_selected()][0],
                "create": self._create.get_active(),
                "import": IMPORT_MODES[self._import.get_selected()][0],
                "base_folder": self._settings.get("library_folder", "") or "",
                "playlists": self._playlists.get_active()}

    def _refresh(self):
        opts = self.options()
        plan = self._plan = ms.plan(self.library, self.our_playlists, self.mdata, self.base, opts,
                                    self._existing_import)
        known = sum(1 for t in self.mdata.tracks.values() if not t.deleted)
        self._summary.set_label(
            f"Zugeordnet: {len(plan.pairs)} Tracks · nur in Back2Back: {len(plan.to_mixxx) if opts['create'] else '–'}"
            f" · Mixxx kennt {known} Tracks")
        pull, push, conflicts = plan.counts()
        lines = []
        if pull:
            lines.append("Aus Mixxx übernehmen: " + " · ".join(
                f"{ms.FIELD_LABELS[f]} {n}" for f, n in pull.items()))
        if push:
            lines.append("Nach Mixxx schreiben: " + " · ".join(
                f"{ms.FIELD_LABELS[f]} {n}" for f, n in push.items()))
        if conflicts:
            lines.append(f"Auf beiden Seiten geändert: {conflicts} Feld(er) – es gilt "
                         f"{PREFER[self._prefer.get_selected()][1]}.")
        if plan.to_mixxx:
            lines.append(f"Neu in Mixxx: {len(plan.to_mixxx)} Track(s)")
        if plan.from_mixxx:
            lines.append(f"Neu in der Mediathek: {len(plan.from_mixxx)} Track(s) aus Mixxx")
        skipped = plan.only_mixxx - len(plan.from_mixxx) - plan.missing_files
        if skipped:
            lines.append(f"{skipped} Track(s), die nur Mixxx kennt, bleiben außerhalb der Mediathek "
                         f"(auch in „{ms.IMPORT_FOLDER}“ fehlen sie).")
        if opts["import"] == "base" and not opts["base_folder"]:
            lines.append("Kein Basis-Pfad eingestellt (Einstellungen → Allgemein) – es wird nichts übernommen.")
        if plan.no_file:
            lines.append(f"{plan.no_file} Track(s) aus Back2Back werden nicht in Mixxx angelegt: "
                         "ihre Audiodatei fehlt auf diesem Gerät."))
        if plan.missing_files:
            lines.append(f"{plan.missing_files} Mixxx-Track(s) ohne Datei bleiben außen vor.")
        if opts["playlists"]:
            parts = [f"{len(plan.pl_create)} neu", f"{len(plan.pl_push)} nach Mixxx",
                     f"{len(plan.pl_pull)} aus Mixxx", f"{len(plan.pl_delete)} in Mixxx entfernt"]
            lines.append("Playlists: " + " · ".join(parts) +
                         f" · „{ms.IMPORT_FOLDER}“ ({len(plan.pl_import)} Mixxx-Playlist(s)/Crate(s)) " +
                         ("wird aktualisiert" if plan.pl_import_changed else "unverändert"))
        running = self._is_running()
        self._running.set_visible(running)
        can_apply = plan.has_changes()
        if not can_apply:
            lines.append("Nichts zu übernehmen: beide Seiten stimmen überein – deshalb ist "
                         "„Anwenden“ gesperrt.")
        self._effects.set_label("\n".join(lines))
        self._apply_button.set_sensitive(can_apply and not running)
        self._show_details(plan)

    def _show_details(self, plan):
        lines = []
        for action in plan.actions[:DETAIL_LIMIT]:
            arrow = "← Mixxx" if action.action == PULL else "→ Mixxx"
            old, new = ((action.ours, action.theirs) if action.action == PULL
                        else (action.theirs, action.ours))
            lines.append(f"{arrow}  {ms.FIELD_LABELS[action.field]}: {_shown(action.field, old)} -> "
                         f"{_shown(action.field, new)}{'  (beide geändert)' if action.conflict else ''}"
                         f"   [{action.track.artist} - {action.track.title}]")
        if len(plan.actions) > DETAIL_LIMIT:
            lines.append(f"… und {len(plan.actions) - DETAIL_LIMIT} weitere")
        for track in plan.to_mixxx[:DETAIL_LIMIT]:
            lines.append(f"neu in Mixxx: {track.artist} - {track.title}")
        for mt in plan.from_mixxx[:DETAIL_LIMIT]:
            lines.append(f"neu aus Mixxx: {mt.artist} - {mt.title}  ({mt.location})")
        names = ms.NAME_SEPARATOR
        lines += [f"Playlist neu in Mixxx: {names.join(p)}" for p, _i in plan.pl_create]
        lines += [f"Playlist → Mixxx: {names.join(p)}" for p, _m, _i in plan.pl_push]
        lines += [f"Playlist ← Mixxx: {names.join(p)}" for p, _i in plan.pl_pull]
        lines += [f"Playlist in Mixxx entfernt: {t}" for t, _m in plan.pl_delete]
        self._details.get_buffer().set_text("\n".join(lines) or "Keine Änderungen.")

    def _apply(self, _button):
        if self._is_running():
            self._refresh()
            return
        opts = self.options()
        saved = {k: v for k, v in opts.items() if k not in ("import", "base_folder")}
        self._settings["sync_mixxx"] = dict(saved, fields=sorted(opts["fields"]), import_mode=opts["import"])
        self.close()
        self._on_apply(self._plan, opts)
