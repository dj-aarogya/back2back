"""Abgleich mit iTunes, Rekordbox oder Traktor: Datei wählen, lesen, zuordnen, Vorschau, anwenden.

Die Rechenarbeit steckt in externalsync.py. Hier sind nur die Fenster:
    SyncWindow   Vorschau mit Optionen; die Zahlen aktualisieren sich bei jeder Änderung
    start()      Ablauf: Dateidialog -> Lesen (im Hintergrund) -> Zuordnen -> Vorschau
"""
import os

import gi
gi.require_version("Gtk", "4.0")
from gi.repository import Gtk, Gio, GLib, Pango

import busy
import externalsync as ex
import fieldsources
import importer
from models import MP3_OFFSET_MS, Copy, Cue, FORMAT_LABELS, color_label, format_rating

SOURCE_FILES = {"rekordbox": "Die rekordbox.xml", "traktor": "Die collection.nml",
                "itunes": "Die iTunes-Mediathek"}
TITLES = {"itunes": "iTunes", "rekordbox": "Rekordbox", "traktor": "Traktor",
          fieldsources.FILE_TAGS: "Datei-Tags", fieldsources.DISCOGS: "Discogs"}
# Woher einige Angaben kommen (Tooltip)
INFO = {"rekordbox": "Der Kommentar gilt wie beim Datei-Import als Katalognummer, der Composer als Format "
                     "eines Exemplars.",
        "traktor": "Die Katalognummer kommt aus „Catalog No.“, sonst aus der ersten Zeile des Kommentars.",
        "itunes": "Kaufdatum und Händler kommen aus den datePurchased-Playlists (bei mehreren gilt das "
                  "früheste) und gelten für die Exemplare der Formate aus Composer/Sort Composer; ohne "
                  "Format für das einzige Exemplar, bei mehreren für Vinyl, sonst File.",
        fieldsources.FILE_TAGS: "Wie beim Import: Grouping ist das Label, Composer das Format eines Exemplars. "
                                "In die Dateien wird nichts geschrieben.",
        fieldsources.DISCOGS: "Gilt für Tonträger im Besitz. Der Standort ist der Ordner der Discogs-Sammlung. "
                              "Status, Kaufdatum und Bewertung bleiben, wie sie sind."}
DETAIL_LIMIT = 150
KEPT_LIMIT = 200                       # so viele Abweichungen lassen sich einzeln übernehmen
UNCLEAR_LIMIT, CHOICE_LIMIT = 100, 12    # unklare Einträge mit Auswahl, Tracks je Auswahl


def _label(text="", **props):
    return Gtk.Label(label=text, xalign=0, wrap=True, **props)


def _short_items():
    """Einträge einer Auswahl, gekürzt statt breiter als das Fenster."""
    def setup(_factory, item):
        item.set_child(Gtk.Label(xalign=0, hexpand=True, ellipsize=Pango.EllipsizeMode.MIDDLE))

    def bind(_factory, item):
        text = item.get_item().get_string()
        item.get_child().set_label(text)
        item.get_child().set_tooltip_text(text)
    factory = Gtk.SignalListItemFactory()
    factory.connect("setup", setup)
    factory.connect("bind", bind)
    return factory


def direction_row(name, both, on_switch):
    """Zeile „Richtung“ für den Kopf eines Abgleichfensters; on_switch(Fenster, beide Richtungen?)."""
    row = Gtk.Box(spacing=8)
    row.append(Gtk.Label(label="Richtung"))
    choice = Gtk.DropDown.new_from_strings([f"nur von {name} übernehmen", "beide Richtungen abgleichen"])
    choice.set_selected(1 if both else 0)
    choice.connect("notify::selected", lambda d, _p: on_switch(row.get_root(), d.get_selected() == 1))
    row.append(choice)
    row.choice = choice
    return row


class SyncWindow(Gtk.Window):
    """Vorschau eines Abgleichs. on_apply(changes, options, playlist_nodes) führt ihn aus."""

    def __init__(self, parent, kind, records, result, library, on_apply, itunes=None, settings=None,
                 rekordbox=None, existing_playlists=None, open_sources=None, problems=(), unchanged=0,
                 direction=None):
        """existing_playlists: Baum des vorhandenen Import-Ordners (Format von storage) oder None;
        open_sources(Fenster, danach): die Einstellungen auf der Seite „Quellen“ öffnen.
        direction: Zeile für den Kopf (direction_row); problems, unchanged: bei Datei-Tags nicht lesbare Dateien und Zahl der übersprungenen."""
        super().__init__(title="Tags neu einlesen" if kind == fieldsources.FILE_TAGS else
                         f"Abgleich mit {TITLES[kind]}", transient_for=parent, modal=True)
        self.set_default_size(640, -1)
        self.kind, self.records, self.result = kind, records, result
        self.library, self.itunes, self._on_apply = library, itunes, on_apply
        self.rekordbox = rekordbox                     # ex.RekordboxData (Rekordbox/Traktor, Playlists)
        self._settings = settings if settings is not None else {}
        self._changes, self._nodes = [], []
        self._existing = existing_playlists
        self._problems, self._unchanged = list(problems), unchanged
        self._static_lines, self._change_lines, self._lines = None, [], []
        self._summary_text, self.agreed = "", []
        self._playlist_diff = None

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10,
                      margin_top=14, margin_bottom=14, margin_start=16, margin_end=16)
        if direction is not None:
            box.append(direction)
        self._summary = _label()
        box.append(self._summary)

        self._options = {}
        self._taken = set()                             # Kept.key der doch zu übernehmenden Werte
        self._kept, self._kept_shown = [], None
        self._add_options(box)

        self._primary = _label(css_classes=["dim-label"])
        row = Gtk.Box(spacing=8)
        self._primary.set_hexpand(True)
        self._primary.set_tooltip_text(INFO[kind])
        row.append(self._primary)
        if open_sources is not None:
            button = Gtk.Button(label="Quellen …", valign=Gtk.Align.CENTER,
                                tooltip_text="Hauptquelle je Attribut wählen")
            button.connect("clicked", lambda _b: open_sources(self, self._refresh))
            row.append(button)
        box.append(row)

        self._chosen, self._drops = {}, {}              # unklare Einträge: rid -> gewählter Track, Auswahl
        if getattr(result, "ambiguous", None):         # das Discogs-Fenster hat ein eigenes Ergebnis
            self._add_unclear(box)                      # über allem, was sich mit der Auswahl ändert

        self._effects, self._effects_height = _label(yalign=0), 0
        box.append(self._effects)

        self._kept_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self._kept_box = Gtk.Expander(child=Gtk.ScrolledWindow(
            child=self._kept_list, min_content_height=100, max_content_height=220,
            propagate_natural_height=True))
        self._kept_box.connect("notify::expanded", lambda *_a: self._shrink())
        box.append(self._kept_box)

        self._removed, self._leftover, self._leftover_shown = set(), [], None     # Exemplare zum Entfernen
        self._leftover_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self._leftover_box = Gtk.Expander(visible=False, child=Gtk.ScrolledWindow(
            child=self._leftover_list, min_content_height=100, max_content_height=240,
            propagate_natural_height=True))
        self._leftover_box.connect("notify::expanded", lambda *_a: self._shrink())
        box.append(self._leftover_box)

        self._details = Gtk.TextView(editable=False, cursor_visible=False, monospace=True,
                                     wrap_mode=Gtk.WrapMode.NONE)
        scroll = Gtk.ScrolledWindow(child=self._details, min_content_height=140,
                                    max_content_height=260, propagate_natural_height=True)
        expander = Gtk.Expander(label="Details" if kind in (fieldsources.FILE_TAGS, fieldsources.DISCOGS) else
                                "Details (unklare Zuordnungen, Tracks ohne Treffer)", child=scroll)
        expander.connect("notify::expanded", lambda *_a: self._shrink())
        box.append(expander)

        buttons = Gtk.Box(spacing=8, halign=Gtk.Align.END)
        cancel = Gtk.Button(label="Abbrechen")
        cancel.connect("clicked", lambda _b: self.close())
        self._apply_button = Gtk.Button(label="Anwenden")
        self._apply_button.add_css_class("suggested-action")
        self._apply_button.connect("clicked", self._apply)
        buttons.append(cancel)
        buttons.append(self._apply_button)
        box.append(buttons)
        self.set_child(box)
        self.set_default_widget(self._apply_button)
        self._preview = busy.Preview(self._prepare, self._show, self._wait)
        self._refresh = self._preview.refresh           # nach geänderten Optionen neu rechnen

    def prepare(self, then):
        """Vorschau zum ersten Mal berechnen (im Hintergrund), danach then(Fehler oder None)."""
        self._preview.open(self, "Vorschau berechnen", then)

    def _rb_default(self, name, default):
        saved = self._settings.get(f"sync_{self.kind}")
        return bool(saved.get(name, default)) if isinstance(saved, dict) else default

    def _add_options(self, box):
        kind = self.kind
        if kind == "itunes":
            self._add_option(box, "added", "Hinzufügedatum aus iTunes übernehmen, wenn es früher ist",
                             bool(self._settings.get("sync_itunes_added", True)))
            self._add_option(box, "playlists", "Playlists aus iTunes übernehmen und aktualisieren "
                             "(ohne datePurchased und eingebaute Listen)",
                             bool(self._settings.get("sync_itunes_playlists", True)))
        elif kind != fieldsources.FILE_TAGS:
            name = TITLES[kind]
            self._add_option(box, "added", f"Hinzufügedatum aus {name} übernehmen, wenn es früher ist",
                             self._rb_default("added", True))
            self._add_option(box, "playlists", f"Playlists aus {name} übernehmen und aktualisieren",
                             self._rb_default("playlists", False))

    def _add_option(self, box, name, text, active):
        check = Gtk.CheckButton(label=text, active=active)
        check.connect("toggled", lambda _c: self._refresh())
        self._options[name] = check
        box.append(check)

    def options(self):
        return {name: check.get_active() for name, check in self._options.items()}

    # ---------- Anzeige ----------
    def _add_unclear(self, box):
        """Liste der unklaren Einträge mit Auswahl des Tracks; ohne Auswahl ändert sich nichts."""
        rows = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        for rec, tracks in self.result.ambiguous[:UNCLEAR_LIMIT]:
            row = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, margin_top=4, margin_bottom=4)
            label = _label(f"{_song(rec)}\n{rec.path}")
            label.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
            label.set_wrap(False)
            label.set_tooltip_text(rec.path)
            row.append(label)
            shown = tracks[:CHOICE_LIMIT]
            drop = Gtk.DropDown.new_from_strings(["nicht zuordnen"] + [
                f"{_song(t)} · {os.path.basename(t.path) or 'ohne Datei'}" for t in shown])
            drop.set_factory(_short_items())
            drop.connect("notify::selected", self._on_chosen, rec.rid, shown)
            self._drops[rec.rid] = drop
            row.append(drop)
            rows.append(row)
        more = len(self.result.ambiguous) - UNCLEAR_LIMIT
        if more > 0:
            rows.append(_label(f"… und {more} weitere (nach dem Anwenden rücken sie nach)"))
        self._unclear_box = Gtk.Expander(
            label=f"Unklar zugeordnet ({len(self.result.ambiguous)}): Track wählen", child=Gtk.ScrolledWindow(
                child=rows, min_content_height=120, max_content_height=260, propagate_natural_height=True,
                hscrollbar_policy=Gtk.PolicyType.NEVER))
        self._unclear_box.connect("notify::expanded", lambda *_a: self._shrink())
        box.append(self._unclear_box)

    def _on_chosen(self, drop, _param, rid, tracks):
        index = drop.get_selected()
        if index == 0:
            self._chosen.pop(rid, None)
        else:
            track = tracks[index - 1]
            for other in [r for r, t in self._chosen.items() if t is track and r != rid]:
                self._drops[other].set_selected(0)      # je Track nur ein Eintrag
            self._chosen[rid] = track
        self._refresh()

    def _with_chosen(self, chosen):
        """Die Zuordnung samt den gewählten Tracks für unklare Einträge."""
        r = self.result
        if not chosen:
            return r
        return ex.MatchResult(
            {**r.matched, **{rid: (track, 0, "Auswahl") for rid, track in chosen.items()}},
            [a for a in r.ambiguous if a[0].rid not in chosen], r.unmatched, r.extras,
            [t for t in r.stale if all(t is not c for c in chosen.values())])

    def _fill_details(self):
        lines = []
        if self.result.ambiguous:
            lines.append(f"Unklar zugeordnet ({len(self.result.ambiguous)}), ohne Auswahl unverändert:")
            for rec, tracks in self.result.ambiguous[:DETAIL_LIMIT]:
                lines.append(f"  {rec.artist} - {rec.title}  ({rec.path})")
                for t in tracks[:4]:
                    lines.append(f"      ? {t.artist} - {t.title}  ({t.path})")
            lines.append("")
        if self.result.extras:
            lines.append(f"Überzählige Einträge ({len(self.result.extras)}): Zum selben Track passt ein anderer besser. "
                         "Sie ändern nichts, zählen aber für Playlists:")
            for rec, track, why in self.result.extras[:DETAIL_LIMIT]:
                lines.append(f"  {why}: {_song(rec)}  ({rec.path})")
                lines.append(f"      bei {_song(track)}  ({track.path})")
            if len(self.result.extras) > DETAIL_LIMIT:
                lines.append(f"  … und {len(self.result.extras) - DETAIL_LIMIT} weitere")
            lines.append("")
        matched_ids = {t.id for t, _s, _h in self.result.matched.values()}
        ambiguous_ids = {t.id for _r, tracks in self.result.ambiguous for t in tracks}
        missing = [t for t in list(self.library.values())
                   if t.id not in matched_ids and t.id not in ambiguous_ids and not t.is_wanted()]
        self._missing = len(missing)
        self._lists = {"missing": [t.id for t in missing],                # für „Abgleich → …“
                       "ambiguous": [t.id for t in list(self.library.values()) if t.id in ambiguous_ids]}
        if missing:
            lines.append(f"Tracks der Mediathek ohne Treffer in {TITLES[self.kind]} ({len(missing)}):")
            for t in missing[:DETAIL_LIMIT]:
                lines.append(f"  {t.artist} - {t.title}  ({t.origin or t.path})")
            if len(missing) > DETAIL_LIMIT:
                lines.append(f"  … und {len(missing) - DETAIL_LIMIT} weitere")
            lines.append("")
        if self.itunes is not None and self.itunes.purchase_problems:
            lines.append("datePurchased-Playlists mit unlesbarem Namen (übersprungen):")
            lines.extend("  " + name for name in self.itunes.purchase_problems[:DETAIL_LIMIT])
        if self._problems:
            lines.append(f"Nicht gelesen ({len(self._problems)}):")
            lines.extend("  " + text for text in self._problems[:DETAIL_LIMIT])
        self._static_lines = lines
        self._change_lines = []

    def _show_details(self):
        lines = self._change_lines + ([""] if self._change_lines else []) + self._static_lines
        self._details.get_buffer().set_text("\n".join(lines) or "Nichts Auffälliges.")

    def _prepare(self):
        """Optionen lesen; Rückgabe: die Rechnung für den Hintergrund (rührt keine Widgets an)."""
        opts, policy = self.options(), fieldsources.Policy(dict(self._settings), self.kind)
        opts["chosen"] = dict(self._chosen)

        def work():
            if self._static_lines is None:
                self._fill_details()
            return policy.labels(), self._plan(policy, opts)
        return work

    def _wait(self):
        self._apply_button.set_sensitive(False)
        self._effects.add_css_class("dim-label")        # der alte Text bleibt stehen: sonst springt das Fenster

    def _show(self, result, error):
        self._effects.remove_css_class("dim-label")
        if error is not None:
            self._effects.set_text(f"Die Vorschau ließ sich nicht berechnen: {error}")
            return
        names, (lines, counts, notes) = result
        self._summary.set_text(self._summary_text)
        self._primary.set_label(f"Hauptquelle {TITLES[self.kind]}, überschreibt: " + ", ".join(names)
                                + ". Sonst werden nur leere Felder gefüllt." if names else
                                f"{TITLES[self.kind]}: für nichts Hauptquelle, es werden nur leere Felder gefüllt.")
        if notes["other"]:
            lines.insert(0, f"Andere Werte in {TITLES[self.kind]}, hier nicht Hauptquelle (bleiben): "
                         + _field_counts(notes["other"]))
        lines.insert(0, "Geänderte Felder: " + (_field_counts(counts) or "keine"))
        self._lines = lines
        self.agreed = notes["agreed"]
        self._show_kept(notes["kept"])
        self._show_leftover(notes["leftover"] if self.kind == "itunes" else [])   # die anderen nennen nur ein Format
        self._show_details()
        self._show_effects()

    def _show_effects(self):
        """Übersicht und „Anwenden“; hängt auch von den einzeln übernommenen Werten ab."""
        if self._preview.running:                       # kommt gleich mit dem neuen Ergebnis
            return
        diff = self._playlist_diff
        can_apply = bool(self._changes or self._taken_changes() or self._removed_changes()) or bool(
            diff and (diff.added or diff.updated or diff.removed or diff.folders_added))
        removed = len(self._removed_changes())
        more = [f"Exemplare entfernen: {removed}"] if removed else []
        self._effects.set_text("\n".join(self._lines + more + ([] if can_apply else [self._nothing()])))
        self._apply_button.set_sensitive(can_apply)
        if self.get_mapped():                           # wächst bei Bedarf, schrumpft nicht bei jeder Auswahl
            self._effects_height = max(self._effects_height, self._effects.get_height())
            self._effects.set_size_request(-1, self._effects_height)

    def _plan(self, policy, opts):
        """Übersicht und Änderungen neu berechnen: (Zeilen, {Feld: Anzahl}, Hinweise). Läuft im Hintergrund."""
        total = len(self.records)
        r = self._with_chosen(opts["chosen"])
        by_track = ex.by_track(self.records, r)
        self._summary_text = (
            f"{total} Einträge in {TITLES[self.kind]} gelesen.\n"
            f"Zugeordnet: {len(by_track)} Tracks der Mediathek (von {len(self.library)}) · "
            f"unklar: {len(r.ambiguous)} · überzählig: {len(r.extras)} · nicht in der Mediathek: {len(r.unmatched)} · "
            f"Mediathek-Tracks ohne Treffer: {self._missing}")

        new_copy = lambda fmt, label, catalog: Copy(format=fmt, label=label, catalog_number=catalog)
        if self.kind == fieldsources.FILE_TAGS:
            self._summary_text = (
                f"Tags von {total} Datei(en) gelesen."
                + (f" {self._unchanged} seit dem letzten Mal unverändert, übersprungen." if self._unchanged else "")
                + (f" {len(self._problems)} nicht gelesen (siehe Details)." if self._problems else ""))
            self._changes, notes = ex.plan_tags(self.records, r, policy, format_of=importer.format_from_tag,
                                                new_copy=new_copy)
            counts = ex.count_kinds(self._changes)
            lines = []
            self._change_lines = change_lines(self._changes)
            self._add_playlist_diff(opts, lines)
        elif self.kind == "itunes":
            self._changes, notes = ex.plan_itunes(
                self.records, r, policy,
                added=opts["added"], format_of=importer.format_from_tag,
                new_copy=new_copy)
            self._nodes = []
            if opts["playlists"]:
                mapping = r.track_ids()
                self._nodes = ex.playlist_nodes(self.itunes, mapping)
            counts = ex.count_kinds(self._changes)
            lines = [f"Hinzufügedatum: {counts.get('added', 0)} · Kennungen: {counts.get('id', 0)}",
                     f"Ohne datePurchased-Playlist: {notes['no_purchase']} · "
                     f"ohne passendes Exemplar (Kaufdatum nicht setzbar): {notes['no_copy']}"]
            self._change_lines = change_lines(self._changes)
            self._add_playlist_diff(opts, lines)
        else:
            name = TITLES[self.kind]
            plan = ex.plan_traktor if self.kind == "traktor" else ex.plan_rekordbox
            self._changes, notes = plan(
                self.records, r, Cue.from_dict, policy, shift=self._shift_for, added=opts["added"],
                format_of=importer.format_from_tag,
                new_copy=new_copy)
            self._nodes = []
            if opts["playlists"] and self.rekordbox is not None:
                mapping = r.track_ids()
                self._nodes = ex.rekordbox_playlist_nodes(self.rekordbox, mapping)
            counts = ex.count_kinds(self._changes)
            lines = [f"Hinzufügedatum: {counts.get('added', 0)}"
                     + (f" · Kennungen: {counts.get('id', 0)}" if self.kind == "rekordbox" else "")]
            self._change_lines = change_lines(self._changes)
            self._add_playlist_diff(opts, lines)
            if notes["extras"]:
                self._change_lines += ["", f"Exemplare, die {name} nicht nennt (bleiben bestehen):"]
                self._change_lines += ["  " + line for line in notes["extras"][:DETAIL_LIMIT]]
            extra = []
            if notes["duplicates"]:
                extra.append(f"{notes['duplicates']} Tracks mit mehreren {name}-Einträgen "
                             f"(der mit dem besten Pfad, Raster und den meisten Cues gilt)")
            if notes["skipped_marks"]:
                extra.append(f"{notes['skipped_marks']} Marker nicht übernommen "
                             f"(Fade/Load, mehr als 8 Hot oder Memory Cues)")
            lines.extend(extra)
        return lines, counts, notes

    def _nothing(self):
        if self.kind == fieldsources.FILE_TAGS:
            return "Nichts zu übernehmen, die Mediathek passt zu den Tags – deshalb ist „Anwenden“ gesperrt."
        return ("Nichts zu übernehmen: weder Tracks noch Playlists würden sich ändern – "
                "deshalb ist „Anwenden“ gesperrt.")

    def _show_kept(self, kept):
        """Liste der Werte, die trotz Hauptquelle bleiben; angehakt gilt doch der Wert der Quelle."""
        self._kept = kept
        keys = [k.key for k in kept]
        self._taken &= set(keys)
        self._kept_box.set_visible(bool(kept))
        self._kept_box.set_label(f"Bleibt trotz Hauptquelle {TITLES[self.kind]} ({len(kept)})")
        if keys == self._kept_shown:
            return
        self._kept_shown = keys
        while self._kept_list.get_first_child() is not None:
            self._kept_list.remove(self._kept_list.get_first_child())
        if not kept:
            return
        name = TITLES[self.kind]
        checks = []
        every = Gtk.CheckButton(label=f"Alle {len(kept)} aus {name} übernehmen", active=False)
        self._kept_list.append(every)
        for item in kept[:KEPT_LIMIT]:
            c = item.change
            why = "von Hand geändert" if item.reason == "hand" else "mehrere Exemplare, unklar welches"
            check = Gtk.CheckButton(active=item.key in self._taken, child=_label(
                f"{ex.FIELD_LABELS.get(c.kind, c.kind)}: „{_shown(c.kind, c.old)}“ statt "
                f"„{_shown(c.kind, c.new)}“ ({why})   {c}"))

            def toggled(button, key=item.key):
                (self._taken.add if button.get_active() else self._taken.discard)(key)
                self._show_effects()
            check.handler = check.connect("toggled", toggled)
            checks.append(check)
            self._kept_list.append(check)
        if len(kept) > KEPT_LIMIT:
            self._kept_list.append(_label(f"… und {len(kept) - KEPT_LIMIT} weitere"))

        def all_toggled(button):
            on = button.get_active()
            self._taken = {k.key for k in self._kept} if on else set()
            for check in checks:
                with check.handler_block(check.handler):
                    check.set_active(on)
            self._show_effects()
        every.connect("toggled", all_toggled)

    def _show_leftover(self, leftover):
        """Exemplare, deren Format iTunes nicht nennt: angehakte werden beim Anwenden entfernt."""
        self._leftover = leftover
        keys = [id(item.copy) for item in leftover]
        self._removed &= set(keys)
        self._leftover_box.set_visible(bool(leftover))
        self._leftover_box.set_label(f"Exemplare, die iTunes nicht nennt ({len(leftover)}): zum Entfernen ankreuzen")
        if keys == self._leftover_shown:
            return
        self._leftover_shown = keys
        while self._leftover_list.get_first_child() is not None:
            self._leftover_list.remove(self._leftover_list.get_first_child())
        plain = {id(item.copy) for item in leftover if not item.own}
        checks = {}

        def all_toggled(button):
            for key in plain:
                (self._removed.add if button.get_active() else self._removed.discard)(key)
                if key in checks:
                    with checks[key].handler_block(checks[key].handler):
                        checks[key].set_active(button.get_active())
            self._show_effects()
        if plain:
            every = Gtk.CheckButton(label=f"Alle {len(plain)} ohne eigene Angaben (Zustand, Standort, Notiz …)")
            every.connect("toggled", all_toggled)
            self._leftover_list.append(every)
        # die mit eigenen Angaben zuletzt; sie lassen sich nur einzeln ankreuzen
        for item in sorted(leftover, key=lambda i: i.own)[:KEPT_LIMIT]:
            copy, key = item.copy, id(item.copy)
            facts = [text for text in (copy.catalog_number, copy.date_purchased, copy.merchant, copy.location) if text]
            check = Gtk.CheckButton(active=key in self._removed, child=_label(
                f"{FORMAT_LABELS.get(copy.format, copy.format)}"
                + (f" ({', '.join(facts)})" if facts else "") + f": {_song(item.change.track)}"
                + f" – laut iTunes: {', '.join(FORMAT_LABELS.get(f, f) for f in item.wanted)}"
                + (" · mit eigenen Angaben" if item.own else "")))

            def toggled(button, key=key):
                (self._removed.add if button.get_active() else self._removed.discard)(key)
                self._show_effects()
            check.handler = check.connect("toggled", toggled)
            checks[key] = check
            self._leftover_list.append(check)
        if len(leftover) > KEPT_LIMIT:
            self._leftover_list.append(_label(f"… und {len(leftover) - KEPT_LIMIT} weitere"))

    def _removed_changes(self):
        return [item.change for item in self._leftover if id(item.copy) in self._removed]

    def has_kept(self):
        return bool(self._kept)

    def _taken_changes(self):
        return [k.change for k in self._kept if k.key in self._taken]

    def remember_agreed(self):
        """Merkt, wo Mediathek und Hauptquelle übereinstimmen (ändert keine Angaben). True, wenn es
        etwas zu merken gab."""
        agreed, self.agreed = self.agreed, []
        for run in agreed:
            run()
        return bool(agreed)

    def _add_playlist_diff(self, opts, lines):
        """Was das Aktualisieren des Import-Ordners ändert: Zeile in der Übersicht, Details unten."""
        self._playlist_diff = None
        self._no_source_playlists = False
        if not opts.get("playlists"):
            return
        if not self._source_has_playlists():
            # Ohne Playlists in der Quelle bleibt der Import-Ordner, wie er ist (sonst würde er geleert).
            self._no_source_playlists = True
            lines.append(f"Playlists: {SOURCE_FILES[self.kind]} enthält keine Playlists – "
                         f"„Abgleich → {ex.IMPORT_FOLDERS[self.kind]}“ bleibt unverändert.")
            return
        diff = ex.diff_playlists(self._existing, self._nodes)
        self._playlist_diff = diff
        folder = ex.IMPORT_FOLDERS[self.kind]
        lines.append(f"{diff.summary()} („Abgleich → {folder}“"
                     + (", wird angelegt)" if self._existing is None else ")"))
        if diff.lines:
            shown = diff.lines[:60]
            more = len(diff.lines) - len(shown)
            self._change_lines += ([""] if self._change_lines else []) + \
                [f"Playlists in „Abgleich → {folder}“ (+ neu, ~ andere Tracks, − entfernt):"] + \
                ["  " + line for line in shown] + ([f"  … und {more} weitere"] if more else [])

    def _source_has_playlists(self):
        """Enthält die Datei überhaupt Playlists (unabhängig von zugeordneten Tracks)?"""
        if self.kind == "itunes":
            return any(not p.special and not p.folder for p in self.itunes.playlists)
        def any_list(nodes):
            return any(n["type"] != "folder" or any_list(n["children"]) for n in nodes)
        return self.rekordbox is not None and any_list(self.rekordbox.playlists)

    def _shrink(self):
        """Nach dem Zuklappen wieder auf die nötige Höhe schrumpfen (sonst bleibt unten Leere)."""
        self.set_default_size(self.get_width(), -1)

    # ---------- Anwenden ----------
    def _shift_for(self, track):
        """Sekunden, um die Raster und Cues dieses Tracks verschoben werden (nur MP3)."""
        if self.kind == "rekordbox" and track.path.lower().endswith(".mp3"):   # später: früher setzen
            return -float(self._settings.get("mp3_offset_ms", MP3_OFFSET_MS)) / 1000.0
        return 0.0

    def can_apply(self):
        return self._apply_button.get_sensitive()

    def apply_silently(self):
        """Ohne Fenster anwenden (automatischer Abgleich). True, wenn es etwas zu übernehmen gab."""
        if not self.can_apply():
            self.destroy()
            return False
        self._apply(None)
        return True

    def _apply(self, _button):
        opts = self.options()
        if getattr(self, "_no_source_playlists", False):
            opts["playlists"] = False                   # Import-Ordner nicht leeren
        opts["lists"] = self._lists if self.kind != fieldsources.FILE_TAGS else None
        self._on_apply(self._changes + self._taken_changes() + self._removed_changes(), self._nodes, opts)
        self.close()


def _song(item):
    """„Artist – Titel (Album)“ eines Tracks oder Eintrags."""
    return f"{item.artist or item.album_artist} – {item.title}" + (f" ({item.album})" if item.album else "")


def _field_counts(counts):
    """„Bewertung 3 · Tonart 12“ für die Felder in counts (Kennung und Hinzufügedatum fehlen)."""
    return " · ".join(f"{ex.FIELD_LABELS.get(name, name)} {n}" for name, n in counts.items()
                      if n and name not in ("id", "added"))


def change_lines(changes):
    """Die ersten Änderungen je Feld als Text: Titel (Artist): alt -> neu."""
    lines, shown = [], {}
    for c in changes:
        if c.kind in ("id",) or c.old is None and c.new is None:
            continue
        if shown.get(c.kind, 0) >= 25:
            continue
        shown[c.kind] = shown.get(c.kind, 0) + 1
        label = ex.FIELD_LABELS.get(c.kind, c.kind)
        old, new = _shown(c.kind, c.old), _shown(c.kind, c.new)
        lines.append(f"{label}: „{old}“ -> „{new}“   [{c}]")
    return ["Geplante Änderungen (je Feld die ersten 25):"] + lines if lines else []


def _shown(kind, value):
    """Wert für die Detailliste: Sterne bzw. Farbname statt Zahl bzw. Schlüssel."""
    if kind == "rating":
        return format_rating(value) or "keine"
    if kind == "color":
        return (color_label(value) or value) if value else "keine"
    return value or ""


# Zuletzt abgeglichene XML-Datei, ihr Änderungszeitpunkt beim Abgleich und was beim Start geschieht
XML_SETTING, MTIME_SETTING, AUTO_SETTING = "rekordbox_xml", "rekordbox_xml_mtime", "rekordbox_auto"
ITUNES_XML_SETTING, ITUNES_MTIME_SETTING, ITUNES_AUTO_SETTING = "itunes_xml", "itunes_xml_mtime", "itunes_auto"
TRAKTOR_XML_SETTING, TRAKTOR_MTIME_SETTING, TRAKTOR_AUTO_SETTING = "traktor_nml", "traktor_nml_mtime", "traktor_auto"
XML_KEYS = {"rekordbox": (XML_SETTING, MTIME_SETTING, AUTO_SETTING),
            "traktor": (TRAKTOR_XML_SETTING, TRAKTOR_MTIME_SETTING, TRAKTOR_AUTO_SETTING),
            "itunes": (ITUNES_XML_SETTING, ITUNES_MTIME_SETTING, ITUNES_AUTO_SETTING)}
TRAKTOR_BOTH_SETTING = "traktor_both"    # Abgleich mit Traktor: in beide Richtungen (sonst nur übernehmen)
# iTunes schreibt die XML bei jeder Wiedergabe neu, Traktor die collection.nml bei jedem Beenden:
# das Fenster käme fast bei jedem Start
AUTO_DEFAULTS = {"rekordbox": "ask", "traktor": "off", "itunes": "off"}
# "ask" (Name aus älteren Versionen): Abgleichfenster mit Vorschau öffnen
AUTO_MODES = (("off", "nicht prüfen"), ("ask", "mit Fenster abgleichen"), ("auto", "ohne Fenster abgleichen"))
XML_NAMES = {"rekordbox": "rekordbox.xml", "traktor": "collection.nml", "itunes": "iTunes-Mediathek"}


def auto_mode(settings, kind="rekordbox"):
    mode = (settings or {}).get(XML_KEYS[kind][2]) or AUTO_DEFAULTS[kind]
    return mode if mode in dict(AUTO_MODES) else AUTO_DEFAULTS[kind]


def saved_xml(settings, kind="rekordbox"):
    """Pfad der gemerkten XML-Datei (rekordbox.xml bzw. iTunes-Mediathek), wenn es sie noch gibt."""
    path = (settings or {}).get(XML_KEYS[kind][0]) or ""
    return path if path and os.path.isfile(path) else None


def xml_is_newer(settings, kind="rekordbox"):
    """Wurde die gemerkte XML-Datei seit dem letzten Abgleich geändert?"""
    path = saved_xml(settings, kind)
    if path is None:
        return False
    try:
        return os.path.getmtime(path) > float(settings.get(XML_KEYS[kind][1]) or 0) + 1
    except OSError:
        return False


def start(win, kind, library, show_info, on_apply, settings=None, existing_playlists=None,
          path=None, auto=False, on_unchanged=None, on_agreed=None, open_sources=None, direction=None):
    """Fragt nach der XML-Datei (oder nimmt path), liest und ordnet zu und zeigt die Vorschau.

    on_apply(kind, changes, nodes, options) wird nach „Anwenden“ aufgerufen;
    existing_playlists(kind) liefert den Baum des vorhandenen Import-Ordners (oder None).
    auto=True: ohne Fenster mit den gespeicherten Einstellungen anwenden. Gibt es nichts zu tun,
    wird on_unchanged(auto) aufgerufen. on_agreed(): der gemeinsame Stand einiger Tracks wird gleich
    neu gemerkt; open_sources: siehe SyncWindow. settings merkt sich Pfad und Stand der Datei."""
    settings = settings if settings is not None else {}
    dialog = Gtk.FileDialog(title=f"{TITLES[kind]}-Datei wählen")
    path_key, mtime_key, _auto = XML_KEYS[kind]
    if saved_xml(settings, kind):
        dialog.set_initial_file(Gio.File.new_for_path(saved_xml(settings, kind)))
    if kind == "traktor":
        xml = Gtk.FileFilter(name="Traktor-Sammlung (collection.nml)")
        xml.add_suffix("nml")
    else:
        xml = Gtk.FileFilter(name="XML-Dateien")
        xml.add_suffix("xml")
    filters = Gio.ListStore(item_type=Gtk.FileFilter)
    filters.append(xml)
    dialog.set_filters(filters)
    dialog.set_default_filter(xml)

    def chosen(dlg, result):
        try:
            path = dlg.open_finish(result).get_path()
        except GLib.Error:
            return
        if path:
            read(path)

    def read(path):
        try:
            mtime = os.path.getmtime(path)
        except OSError:
            mtime = 0

        def remember():
            settings[path_key] = path
            settings[mtime_key] = mtime

        tracks = list(library.values())

        def work(progress, _cancelled):
            progress(f"Lese {os.path.basename(path)} …")
            reader = {"itunes": ex.read_itunes, "traktor": ex.read_traktor}.get(kind, ex.read_rekordbox)
            data = reader(path)
            progress("Ordne die Tracks zu …")
            return data, ex.match(data.records.values(), tracks)

        def finished(found, error):
            if error is not None:                       # defekte Datei, falsches Format …
                show_info("Datei nicht lesbar", f"{error}")
                return
            data, result = found
            rekordbox = None if kind == "itunes" else data
            records = data.records

            def applied(changes, nodes, options):
                remember()
                on_apply(kind, changes, nodes, options)

            window = SyncWindow(win, kind, records, result, library, applied,
                                settings=settings, itunes=data if kind == "itunes" else None,
                                rekordbox=rekordbox,
                                existing_playlists=existing_playlists(kind) if existing_playlists else None,
                                open_sources=open_sources, direction=direction)

            def ready(error):
                if error is not None:
                    window.destroy()
                    show_info(f"Abgleich mit {TITLES[kind]} fehlgeschlagen", f"{error}")
                    return
                if window.agreed and on_agreed:
                    on_agreed()
                window.remember_agreed()
                settings[path_key] = path               # beim nächsten Mal vorgeschlagen
                unchanged = not window.can_apply()
                if unchanged:
                    remember()                          # nichts zu tun: dieser Stand ist abgeglichen
                if auto:
                    window.apply_silently()
                else:
                    window.present()
                if unchanged and on_unchanged:
                    on_unchanged(auto)
            window.prepare(ready)

        busy.run(f"{TITLES[kind]}-Datei lesen", work, finished, cancellable=False)

    if path:
        read(path)
    else:
        dialog.open(win, None, chosen)


def show_tags(win, tracks, records, unchanged, problems, show_info, on_apply, settings, on_agreed,
              open_sources, on_done):
    """Vorschau für neu eingelesene Datei-Tags (tagsync.read). tracks: {Track-id: Track};
    on_done(): die Dateien gelten als gelesen (angewendet, oder es gab nichts zu übernehmen)."""
    result = ex.MatchResult({tid: (tracks[tid], 99, "Datei") for tid in records}, [], [])

    def applied(changes, nodes, options):
        if on_apply(fieldsources.FILE_TAGS, changes, nodes, options) is not False:      # Sicherung ging
            on_done()
    window = SyncWindow(win, fieldsources.FILE_TAGS, records, result, {t: tracks[t] for t in records}, applied,
                        settings=settings, open_sources=open_sources, problems=problems, unchanged=unchanged)

    def ready(error):
        if error is not None:
            window.destroy()
            show_info("Tags neu einlesen fehlgeschlagen", f"{error}")
            return
        if window.agreed:
            on_agreed()
        window.remember_agreed()
        if not window.can_apply() and not window.has_kept():
            on_done()
        window.present()
    window.prepare(ready)
