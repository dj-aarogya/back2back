"""Discogs-Sammlung übernehmen: CSV wählen, zuordnen, Vorschau, anwenden (Regeln in discogs.py)."""
import os

import gi
gi.require_version("Gtk", "4.0")
from gi.repository import Gio, GLib, Gtk

import busy
import discogs
import externalsync as ex
from syncdialog import SyncWindow, change_lines


class DiscogsWindow(SyncWindow):
    """Vorschau wie bei den anderen Abgleichen, nur zählt sie Platten statt Tracks."""

    def _add_options(self, box):
        count = len(self.result.creatable)
        if count:
            self._add_option(box, "create", f"Fehlende Exemplare anlegen ({count}): Album in der Mediathek, "
                             "dieses Format aber nicht", bool(self._settings.get(discogs.CREATE_SETTING, False)))

    def _fill_details(self):
        r = self.result
        lines = []

        def section(title, entries):
            if entries:
                lines.append(f"{title} ({len(entries)}):")
                lines.extend("  " + entry for entry in entries)
                lines.append("")
        section("Unklar, werden nicht verändert", [f"{rel}: {why}" for rel, why, _u in r.unclear])
        section("Album in der Mediathek, aber kein Exemplar in diesem Format", [str(rel) for rel, _t in r.creatable])
        section("In Discogs noch in der Sammlung, hier abgegeben", [str(rel) for rel, _n in r.gone])
        section("In Discogs in der Sammlung, hier noch gesucht", [str(rel) for rel, _n in r.wanted])
        section("Nicht in der Mediathek", [str(rel) for rel in r.unknown])
        section("Tonträger der Mediathek, die in Discogs fehlen", [f"{u.artist} - {u.title}" for u in r.missing])
        self._lists = {"missing": list(dict.fromkeys(t.id for u in r.missing for t in u.tracks)),
                       "ambiguous": list(dict.fromkeys(t.id for _r, _w, units in r.unclear
                                                       for u in units for t in u.tracks))}
        self._static_lines, self._change_lines = lines, []

    def _plan(self, policy, opts):
        r = self.result
        self._summary_text = (
            f"{len(self.records)} Einträge in der Discogs-Sammlung gelesen.\n"
            f"Zugeordnet: {len(r.matched)} · unklar: {len(r.unclear)} · "
            f"nicht in der Mediathek: {len(r.unknown)} · hier fehlt das Exemplar: {len(r.creatable)} · "
            f"in Discogs fehlen: {len(r.missing)}")
        self._changes, notes = discogs.plan(r, policy, create=opts.get("create", False))
        self._nodes = []
        counts = ex.count_kinds(self._changes)
        lines = [f"Neu verknüpft (Discogs-Kennung): {counts.get('id', 0)}"]
        for found, text in ((r.gone, "hier abgegeben, aber noch in der Discogs-Sammlung"),
                            (r.wanted, "hier gesucht, laut Discogs schon da")):
            if found:
                lines.append(f"{len(found)} {text} (siehe Details)")
        self._change_lines = change_lines(self._changes)
        return lines, counts, notes

    def _nothing(self):
        return "Nichts zu übernehmen, die Exemplare passen zu Discogs – deshalb ist „Anwenden“ gesperrt."


def start(win, library, show_info, on_apply, settings, on_agreed, open_sources, path=None):
    """Fragt nach der CSV (oder nimmt path) und zeigt die Vorschau. on_apply, on_agreed und
    open_sources wie bei syncdialog.start."""
    def read(path):
        tracks = list(library.values())

        def work(progress, _cancelled):
            progress(f"Lese {os.path.basename(path)} …")
            releases = discogs.read_csv(path)
            progress("Ordne die Platten zu …")
            return releases, discogs.match(releases, tracks)

        def done(found, error):
            if error is not None:
                show_info("Datei nicht lesbar", str(error))
            elif not found[0]:
                show_info("Keine Einträge", "Die Datei enthält keine Platten.")
            else:
                preview(path, *found)
        busy.run("Discogs-Sammlung lesen", work, done, cancellable=False)

    def preview(path, releases, result):
        settings[discogs.PATH_SETTING] = path

        def applied(changes, nodes, options):
            if "create" in options:
                settings[discogs.CREATE_SETTING] = options["create"]
            on_apply(discogs.SOURCE, changes, nodes, options)
        window = DiscogsWindow(win, discogs.SOURCE, releases, result, library, applied, settings=settings,
                               open_sources=open_sources)

        def ready(error):
            if error is not None:
                window.destroy()
                show_info("Abgleich mit Discogs fehlgeschlagen", f"{error}")
                return
            if window.agreed:
                on_agreed()
            window.remember_agreed()
            window.present()
        window.prepare(ready)

    if path:
        read(path)
        return
    dialog = Gtk.FileDialog(title="Export der Discogs-Sammlung wählen (CSV)")
    last = settings.get(discogs.PATH_SETTING) or ""
    if os.path.isfile(last):
        dialog.set_initial_file(Gio.File.new_for_path(last))
    elif os.path.isdir(os.path.dirname(last)):          # der Export heißt jedes Mal anders
        dialog.set_initial_folder(Gio.File.new_for_path(os.path.dirname(last)))
    only = Gtk.FileFilter(name="CSV-Dateien")
    only.add_suffix("csv")
    filters = Gio.ListStore(item_type=Gtk.FileFilter)
    filters.append(only)
    dialog.set_filters(filters)
    dialog.set_default_filter(only)

    def chosen(dlg, result):
        try:
            file = dlg.open_finish(result)
        except GLib.Error:
            return
        if file.get_path():
            read(file.get_path())
    dialog.open(win, None, chosen)
