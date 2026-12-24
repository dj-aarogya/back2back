"""Fenster „Etiketten drucken“ auf einem normalen Drucker (Papier).

Je Label wählbar viele Tracks (in Tabellenreihenfolge) oder ein Album-Exemplar. Vorschau, Vorlagen,
Spalten und Optionen; gedruckt wird über den Druckdialog (labelsheet.py). Das Zeichnen steckt in
labelrender.py.
"""
import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, GLib, Gtk

import labelrender as lr
import labelsheet

PREVIEW_SCALE = 1.0             # Vorschau: Druckpunkte -> Bildschirmpixel
PNG_GAP = 20                    # Abstand der Etiketten in der gespeicherten PNG


def _label(text="", **props):
    return Gtk.Label(label=text, xalign=0, wrap=True, **props)


def _cm(dots):
    return f"{lr.dots_to_mm(dots) / 10:.1f}".replace(".", ",") + " cm"


def _texture(surface):
    surface.flush()
    data = GLib.Bytes.new(bytes(surface.get_data()))
    return Gdk.MemoryTexture.new(surface.get_width(), surface.get_height(),
                                 Gdk.MemoryFormat.B8G8R8X8, data, surface.get_stride())


class LabelPrintWindow(Gtk.Window):
    def __init__(self, parent, tracks, settings, schedule_save, albums=None):
        """albums: fertige AlbumItems (aus dem Inventar); dann startet „Inhalt“ mit Alben."""
        super().__init__(title="Etiketten drucken", transient_for=parent, modal=True)
        self.set_default_size(1000, 560)
        self.tracks, self.settings, self.schedule_save = list(tracks), settings, schedule_save

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10,
                      margin_top=14, margin_bottom=14, margin_start=16, margin_end=16)
        self.set_child(box)
        self._summary = _label()
        box.append(self._summary)

        self._previews = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                                 margin_top=8, margin_bottom=8, margin_start=8, margin_end=8)
        scroller = Gtk.ScrolledWindow(child=self._previews, vexpand=True, has_frame=True,
                                      min_content_height=200)
        box.append(scroller)

        # ---- Optionen ----
        grid = Gtk.Grid(column_spacing=12, row_spacing=8)
        box.append(grid)
        grid.attach(Gtk.Label(label="Inhalt", xalign=0), 0, 0, 1, 1)
        target_row = Gtk.Box(spacing=8)
        self._mode_drop = Gtk.DropDown.new_from_strings([title for _key, title in lr.MODES])
        mode_keys = [key for key, _title in lr.MODES]
        self._mode = settings.get("label_mode") if settings.get("label_mode") in mode_keys else "tracks"
        if albums is not None:
            self._album_cache = list(albums)
            self._mode = "albums"
        self._mode_drop.set_selected(mode_keys.index(self._mode))
        self._mode_drop.set_tooltip_text("Tracks: je Zeile ein Track. Alben: je Zeile ein Exemplar "
                                         "(Vinyl, CD, Tape im Besitz) der Alben der gewählten Tracks.")
        self._mode_drop.connect("notify::selected", self._on_mode_changed)
        target_row.append(self._mode_drop)
        grid.attach(target_row, 1, 0, 4, 1)

        # Vorlage und Spalten
        self._layouts = {"tracks": self._initial_layout(settings),
                         "albums": lr.normalize_layout(settings.get("label_album_columns"), "albums")}
        self._rows = int(min(max(settings.get("label_paper_rows", lr.ROWS), 1), lr.MAX_PAPER_ROWS))
        self._quiet = False
        grid.attach(Gtk.Label(label="Vorlage", xalign=0), 0, 1, 1, 1)
        template_row = Gtk.Box(spacing=6)
        self._template = Gtk.DropDown(model=Gtk.StringList())
        self._template.connect("notify::selected", self._on_template_selected)
        template_row.append(self._template)
        save = Gtk.MenuButton(label="Speichern …", tooltip_text="Spalten und Zeilen als Vorlage speichern")
        save_box = Gtk.Box(spacing=6, margin_top=6, margin_bottom=6, margin_start=6, margin_end=6)
        self._template_name = Gtk.Entry(placeholder_text="Name der Vorlage", width_chars=22)
        self._template_name.connect("activate", self._on_template_save)
        save_ok = Gtk.Button(label="Speichern")
        save_ok.add_css_class("suggested-action")
        save_ok.connect("clicked", self._on_template_save)
        save_box.append(self._template_name)
        save_box.append(save_ok)
        self._save_popover = Gtk.Popover(child=save_box)
        self._save_popover.connect("show", lambda *_a: self._template_name.set_text(
            self._current_template() if self._current_template() not in lr.BUILTIN_TEMPLATES else ""))
        save.set_popover(self._save_popover)
        template_row.append(save)
        self._delete_template = Gtk.Button(label="Löschen", tooltip_text="Eigene Vorlage löschen")
        self._delete_template.connect("clicked", self._on_template_delete)
        template_row.append(self._delete_template)
        grid.attach(template_row, 1, 1, 4, 1)

        grid.attach(Gtk.Label(label="Spalten", xalign=0), 0, 2, 1, 1)
        self._columns_button = Gtk.MenuButton(tooltip_text="Spalten wählen, ordnen, Höchstbreiten")
        self._columns_box = Gtk.Grid(column_spacing=8, row_spacing=4, margin_top=8, margin_bottom=8,
                                     margin_start=8, margin_end=8)
        columns_scroller = Gtk.ScrolledWindow(child=self._columns_box, propagate_natural_width=True,
                                              propagate_natural_height=True, max_content_height=420,
                                              hscrollbar_policy=Gtk.PolicyType.NEVER)
        columns_popover = Gtk.Popover(child=columns_scroller)
        columns_popover.connect("show", lambda *_a: self._fill_columns())
        self._columns_button.set_popover(columns_popover)
        self._columns_button.set_halign(Gtk.Align.START)
        grid.attach(self._columns_button, 1, 2, 4, 1)

        self._uniform = Gtk.CheckButton(label="Gleiche Spaltenbreiten auf allen Etiketten",
                                        active=settings.get("label_uniform", True))
        grid.attach(self._uniform, 0, 3, 5, 1)

        # farbig, Größe
        self._color = Gtk.CheckButton(label="Farbpunkt farbig drucken",
                                      active=settings.get("label_paper_color", True))
        self._color.connect("toggled", lambda *_a: self._refresh())
        size_row = Gtk.Box(spacing=4)
        self._scale = Gtk.SpinButton.new_with_range(50, 300, 10)
        self._scale.set_value(settings.get("label_paper_scale", 100))
        self._scale.set_tooltip_text("100 % = je Zeile 6 mm hoch")
        self._scale.connect("value-changed", lambda *_a: self._refresh())
        size_row.append(self._scale)
        size_row.append(Gtk.Label(label="%", margin_end=16))
        self._rows_label = Gtk.Label(label="Zeilen je Etikett")
        size_row.append(self._rows_label)
        self._rows_spin = Gtk.SpinButton.new_with_range(1, lr.MAX_PAPER_ROWS, 1)
        self._rows_spin.set_value(self._rows)
        self._rows_spin.set_tooltip_text("Tracks je Etikett, z. B. alle Tracks einer Plattenseite.")
        self._rows_spin.connect("value-changed", self._on_rows_changed)
        size_row.append(self._rows_spin)
        size_label = Gtk.Label(label="Größe", xalign=0)
        grid.attach(self._color, 0, 4, 5, 1)
        grid.attach(size_label, 0, 5, 1, 1)
        grid.attach(size_row, 1, 5, 4, 1)
        self._uniform.connect("toggled", lambda *_a: self._refresh())

        self._status = _label(selectable=True)
        box.append(self._status)

        buttons = Gtk.Box(spacing=8)
        png = Gtk.Button(label="Als PNG speichern …")
        png.connect("clicked", self._on_save_png)
        spacer = Gtk.Box(hexpand=True)
        self._close = Gtk.Button(label="Schließen")
        self._close.connect("clicked", self._on_close_clicked)
        self._print = Gtk.Button(label="Drucken …")
        self._print.add_css_class("suggested-action")
        self._print.connect("clicked", self._on_print)
        for widget in (png, spacer, self._close, self._print):
            buttons.append(widget)
        box.append(buttons)
        self._update_templates()

        self.connect("close-request", self._on_close_request)
        self._refresh()

    # ---------- Etiketten ----------
    def _renderer(self):
        return lr.LabelRenderer(self._layout, rows=self._rows, mode=self._mode)

    def _items(self):
        """Zeilen der Etiketten: die Tracks oder je Album-Exemplar ein AlbumItem."""
        if self._mode != "albums":
            return self.tracks
        cached = getattr(self, "_album_cache", None)
        if cached is None:
            cached = self._album_cache = lr.album_items(self.tracks)
        return cached

    def _labels(self, renderer):
        """[(Zeilen, Spaltenbreiten)] je Etikett."""
        items = self._items()
        shared = renderer.column_widths(items) if self._uniform.get_active() else None
        return [(group, shared or renderer.column_widths(group))
                for group in lr.pairs(items, renderer.per_label)]

    @property
    def _layout(self):
        return self._layouts[self._mode]

    @_layout.setter
    def _layout(self, layout):
        self._layouts[self._mode] = layout

    def _on_mode_changed(self, drop, _pspec):
        if self._quiet:
            return
        self._mode = lr.MODES[drop.get_selected()][0]
        GLib.idle_add(self._after_template)

    # ---------- Spalten ----------
    @staticmethod
    def _initial_layout(settings):
        if settings.get("label_columns"):
            return lr.normalize_layout(settings["label_columns"])
        layout = lr.default_layout("tracks")
        for entry in layout:                      # Höchstbreiten aus der Zeit vor der Spaltenauswahl
            old = settings.get(f"label_max_{entry['key']}")
            if old and "max" in entry:
                entry["max"] = old
        return layout

    def _fill_columns(self):
        grid = self._columns_box
        child = grid.get_first_child()
        while child is not None:
            grid.remove(child)
            child = grid.get_first_child()
        last = len(self._layout) - 1
        for row, entry in enumerate(self._layout):
            key = entry["key"]
            check = Gtk.CheckButton(label=lr.column_titles(self._mode)[key], active=entry["on"])
            check.connect("toggled", self._on_column_toggled, entry)
            grid.attach(check, 0, row, 1, 1)
            for col, (icon, step, tip) in enumerate((("go-up-symbolic", -1, "Nach vorn"),
                                                     ("go-down-symbolic", 1, "Nach hinten"))):
                button = Gtk.Button(icon_name=icon, has_frame=False, tooltip_text=tip,
                                    sensitive=0 <= row + step <= last)
                button.connect("clicked", self._on_column_move, row, step)
                grid.attach(button, 1 + col, row, 1, 1)
            if "max" in entry:
                box = Gtk.Box(spacing=4)
                box.append(Gtk.Label(label="max."))
                spin = Gtk.SpinButton.new_with_range(10, 150, 5)
                spin.set_value(entry["max"])
                spin.connect("value-changed", self._on_column_max, entry)
                box.append(spin)
                box.append(Gtk.Label(label="mm"))
                grid.attach(box, 3, row, 1, 1)
            if "line" in entry:
                line = Gtk.DropDown.new_from_strings(["oben", "unten"])
                line.set_selected(entry["line"] - 1)
                line.set_tooltip_text("Zeile auf dem Etikett")
                line.connect("notify::selected", self._on_column_line, entry)
                grid.attach(line, 4, row, 1, 1)
            if "variant" in entry:
                choices = lr.VARIANTS[key]
                drop = Gtk.DropDown.new_from_strings([title for _v, title in choices])
                drop.set_selected([v for v, _t in choices].index(entry["variant"]))
                drop.connect("notify::selected", self._on_column_variant, entry)
                grid.attach(drop, 4, row, 1, 1)

    def _on_column_toggled(self, check, entry):
        entry["on"] = check.get_active()
        self._layout_changed()

    def _on_column_move(self, _button, row, step):
        layout = self._layout
        layout[row], layout[row + step] = layout[row + step], layout[row]
        self._fill_columns()
        self._layout_changed()

    def _on_column_max(self, spin, entry):
        entry["max"] = spin.get_value()
        self._layout_changed()

    def _on_column_variant(self, drop, _pspec, entry):
        entry["variant"] = lr.VARIANTS[entry["key"]][drop.get_selected()][0]
        self._layout_changed()

    def _on_column_line(self, drop, _pspec, entry):
        entry["line"] = drop.get_selected() + 1
        self._layout_changed()

    def _on_rows_changed(self, spin):
        if self._quiet:
            return
        self._rows = int(spin.get_value())
        self._layout_changed()

    def _layout_changed(self):
        self._update_templates()
        self._refresh()

    def _columns_summary(self):
        titles = [lr.column_titles(self._mode)[e["key"]] for e in self._layout if e["on"]]
        text = ", ".join(titles) or "keine"
        return text if len(text) <= 60 else text[:57].rsplit(",", 1)[0] + ", …"

    # ---------- Vorlagen ----------
    def _user_templates(self):
        templates = self.settings.get("label_templates")
        return templates if isinstance(templates, dict) else {}

    def _all_templates(self):
        return {**lr.BUILTIN_TEMPLATES, **{k: v for k, v in self._user_templates().items()
                                           if k not in lr.BUILTIN_TEMPLATES}}

    def _current_template(self):
        """Name der Vorlage, die genau der aktuellen Auswahl entspricht, sonst None."""
        for name, template in self._all_templates().items():
            mode = template.get("mode", "tracks")
            if mode == self._mode and lr.normalize_layout(template.get("columns"), mode) == self._layout and \
                    int(template.get("rows", lr.ROWS)) == self._rows:
                return name
        return None

    def _update_templates(self):
        current = self._current_template()
        names = list(self._all_templates())
        self._template_names = names if current else [None] + names
        self._quiet = True
        self._template.set_model(Gtk.StringList.new(
            [n if n else "Eigene Auswahl" for n in self._template_names]))
        self._template.set_selected(self._template_names.index(current))
        self._quiet = False
        self._delete_template.set_sensitive(current in self._user_templates()
                                            and current not in lr.BUILTIN_TEMPLATES)
        self._columns_button.set_label(self._columns_summary())

    def _on_template_selected(self, drop, _pspec):
        if self._quiet:
            return
        name = self._template_names[drop.get_selected()]
        if name is None:
            return
        template = self._all_templates()[name]
        mode = template.get("mode", "tracks")
        self._mode = mode if mode in self._layouts else "tracks"
        self._layout = lr.normalize_layout(template.get("columns"), self._mode)
        self._rows = int(min(max(template.get("rows", lr.ROWS), 1), lr.MAX_PAPER_ROWS))
        self._quiet = True
        self._rows_spin.set_value(self._rows)
        self._mode_drop.set_selected([k for k, _t in lr.MODES].index(self._mode))
        self._quiet = False
        GLib.idle_add(self._after_template)        # Liste nicht im eigenen Signal umbauen

    def _after_template(self):
        self._layout_changed()
        return GLib.SOURCE_REMOVE

    def _on_template_save(self, _widget):
        name = self._template_name.get_text().strip()
        if not name:
            return
        if name in lr.BUILTIN_TEMPLATES:
            self._status.set_label(f"„{name}“ ist eine eingebaute Vorlage – bitte einen anderen Namen wählen.")
            return
        templates = dict(self._user_templates())
        templates[name] = {"mode": self._mode, "columns": [dict(e) for e in self._layout], "rows": self._rows}
        self.settings["label_templates"] = templates
        self.schedule_save()
        self._save_popover.popdown()
        self._status.set_label(f"Vorlage „{name}“ gespeichert.")
        self._update_templates()

    def _on_template_delete(self, _button):
        name = self._current_template()
        templates = dict(self._user_templates())
        if name in templates:
            del templates[name]
            self.settings["label_templates"] = templates
            self.schedule_save()
            self._status.set_label(f"Vorlage „{name}“ gelöscht.")
            self._update_templates()

    def _render_all(self, color):
        renderer = self._renderer()
        return [renderer.render(group, widths, color) for group, widths in self._labels(renderer)]

    def _refresh(self):
        child = self._previews.get_first_child()
        while child is not None:
            self._previews.remove(child)
            child = self._previews.get_first_child()
        surfaces = self._render_all(color=self._color.get_active())   # Vorschau = Druckbild
        for index, surface in enumerate(surfaces, 1):
            picture = Gtk.Picture(paintable=_texture(surface), can_shrink=False,
                                  content_fit=Gtk.ContentFit.FILL, halign=Gtk.Align.START)
            picture.set_size_request(int(surface.get_width() * PREVIEW_SCALE),
                                     int(surface.get_height() * PREVIEW_SCALE))
            frame = Gtk.Frame(child=picture, halign=Gtk.Align.START)
            caption = _label(f"Etikett {index}: {_cm(surface.get_width())}")
            caption.add_css_class("dim-label")
            self._previews.append(caption)
            self._previews.append(frame)
        count = len(surfaces)
        albums = self._mode == "albums"
        self._rows_label.set_visible(not albums)       # Alben: immer ein Exemplar auf zwei Zeilen
        self._rows_spin.set_visible(not albums)
        one, many = ("Exemplar", "Exemplare") if albums else ("Track", "Tracks")
        items = self._items()
        text = f"{len(items)} {one if len(items) == 1 else many}"
        if albums:
            names = {id(i.tracks[0]) for i in items}
            without = sum(1 for i in items if i.copy is None)
            text += f" aus {len(names)} " + ("Album" if len(names) == 1 else "Alben")
        text += f" auf {count} Etikett{'en' if count != 1 else ''}"
        renderer = self._renderer()
        width, height = labelsheet.default_page_size()
        wanted = self._scale.get_value() / 100
        pages, scale = labelsheet.page_count(renderer, self._labels(renderer), wanted, width, height)
        if albums:
            text += " (ein Exemplar je Etikett auf zwei Zeilen)"
        else:
            text += f" ({self._rows} {one if self._rows == 1 else many} je Etikett)"
        text += (f", etwa {pages} Seite{'n' if pages != 1 else ''}. Jedes Etikett bekommt einen grauen "
                 "Rahmen zum Ausschneiden; Papier und Drucker wählst du im Druckdialog.")
        if scale < wanted - 1e-6:
            text += (f"\nDie Etiketten sind breiter als die Seite und werden auf {scale * 100:.0f} % "
                     "verkleinert (kleinere Höchstbreiten oder Querformat helfen).")
        if not self._color.get_active():
            text += " Ohne Farbe wird der Farbpunkt zu einer Graustufe."
        if albums and without:
            text += (f"\n{without} " + ("Album" if without == 1 else "Alben") +
                     " ohne Vinyl, CD oder Tape im Besitz – dort fehlen Label, Kat.-Nr. und Zustand.")
        empty = not any(e["on"] for e in self._layout)
        if empty:
            text += "\nBitte unter „Spalten“ mindestens eine Spalte wählen."
        self._summary.set_label(text)
        self._print.set_sensitive(bool(count) and not empty)

    def _save_settings(self):
        self.settings["label_paper_color"] = self._color.get_active()
        self.settings["label_paper_scale"] = self._scale.get_value()
        self.settings["label_uniform"] = self._uniform.get_active()
        self.settings["label_mode"] = self._mode
        self.settings["label_columns"] = [dict(e) for e in self._layouts["tracks"]]
        self.settings["label_album_columns"] = [dict(e) for e in self._layouts["albums"]]
        self.settings["label_paper_rows"] = self._rows
        self.schedule_save()

    # ---------- Drucken ----------
    def _on_print(self, _button):
        self._print_paper()

    def _print_paper(self, export_pdf=None):
        self._save_settings()
        renderer = self._renderer()
        pages, error = labelsheet.print_labels(self, renderer, self._labels(renderer),
                                               self._scale.get_value() / 100,
                                               self._color.get_active(), export_pdf)
        if error:
            self._status.set_label(error)
        elif pages is not None:
            self._status.set_label(f"An den Drucker gesendet: {pages} Seite{'n' if pages != 1 else ''}. "
                                   "Etiketten an den grauen Linien ausschneiden.")
        self._refresh()

    # ---------- PNG ----------
    def _on_save_png(self, _button):
        dialog = Gtk.FileDialog(title="Etiketten als PNG speichern", initial_name="etiketten.png")

        def done(dlg, result):
            try:
                file = dlg.save_finish(result)
            except GLib.Error:
                return
            try:
                self._write_png(file.get_path())
                self._status.set_label(f"Gespeichert: {file.get_path()}")
            except Exception as err:            # cairo.Error, OSError
                self._status.set_label(f"Speichern fehlgeschlagen: {err}")
        dialog.save(self, None, done)

    def _write_png(self, path):
        """Alle Etiketten untereinander, wie gedruckt."""
        import cairo
        surfaces = self._render_all(color=self._color.get_active())
        width = max(s.get_width() for s in surfaces)
        height = sum(s.get_height() for s in surfaces) + PNG_GAP * (len(surfaces) + 1)
        sheet = cairo.ImageSurface(cairo.FORMAT_RGB24, width + 2 * PNG_GAP, height)
        cr = cairo.Context(sheet)
        cr.set_source_rgb(0.85, 0.85, 0.85)
        cr.paint()
        y = PNG_GAP
        for surface in surfaces:
            cr.set_source_surface(surface, PNG_GAP, y)
            cr.paint()
            y += surface.get_height() + PNG_GAP
        sheet.write_to_png(path)

    # ---------- Schließen ----------
    def _on_close_clicked(self, _button):
        self._save_settings()
        self.destroy()

    def _on_close_request(self, _window):
        self._save_settings()
        return False
