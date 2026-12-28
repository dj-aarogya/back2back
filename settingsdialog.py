"""Fenster zum Exportieren und Übernehmen von Einstellungen: welche Gruppen? (Datei: settingsfile.py)"""
import gi
gi.require_version("Gtk", "4.0")
from gi.repository import Gio, GLib, Gtk, Pango

import settingsfile


class SettingsFileWindow(Gtk.Window):
    """groups: [settingsfile.Group] beim Übernehmen, None beim Exportieren (alle Gruppen).
    on_ok(Schlüssel der gewählten Gruppen) nach dem Bestätigen; on_review(ebenso): zweiter Knopf im
    Einrichtungs-Assistenten, danach die Seiten prüfen."""

    def __init__(self, parent, on_ok, groups=None, name="", warning="", on_review=None):
        importing = groups is not None
        super().__init__(title="Einstellungen importieren" if importing else "Einstellungen exportieren",
                         transient_for=parent, modal=True, default_width=560)
        self.checks = {}
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, margin_top=16, margin_bottom=16,
                      margin_start=16, margin_end=16)
        box.append(self._text(f"Aus „{name}“ übernehmen:" if importing else "In die Datei schreiben:"))
        for group in groups if importing else [settingsfile.Group(*g[:3]) for g in settingsfile.GROUPS]:
            changes = bool(group.changes) or not importing
            check = Gtk.CheckButton(active=changes, sensitive=changes)
            check.connect("toggled", self._update)
            label = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            title = group.title if changes else f"{group.title} (nichts zu ändern)"
            label.append(Gtk.Label(label=title, xalign=0))
            label.append(self._text(group.info, dim=True))
            if group.missing:
                label.append(self._text("Auf diesem Gerät nicht vorhanden, bleibt weg:\n"
                                        + "\n".join(settingsfile.short_path(p) for p in group.missing), dim=True))
            check.set_child(label)
            self.checks[group.key] = check
            box.append(check)
        if importing:
            notes = ["Der jetzige Stand wird vorher im Sicherungsordner abgelegt."]
            if any({"navidrome_url", "navidrome_user"} & set(g.changes) for g in groups):
                notes.append("Anmeldungen sind nicht enthalten: Bei Navidrome danach das Passwort neu eingeben.")
            box.append(self._text(" ".join(notes), dim=True))
        else:
            box.append(self._text("Passwörter, Anmeldungen und der Discogs-Schlüssel werden nie mitgeschrieben.",
                                  dim=True))
        if warning:
            box.append(self._text(warning))
        cancel = Gtk.Button(label="Abbrechen")
        cancel.connect("clicked", lambda _b: self.close())
        self.ok = Gtk.Button(label="Exportieren …" if not importing else
                             "Übernehmen und fertig" if on_review else "Übernehmen", css_classes=["suggested-action"])
        self.ok.connect("clicked", self._confirm, on_ok)
        self.review = Gtk.Button(label="Übernehmen und prüfen", visible=on_review is not None)
        self.review.connect("clicked", self._confirm, on_review)
        buttons = Gtk.Box(spacing=8, halign=Gtk.Align.END)
        buttons.append(cancel)
        buttons.append(self.review)
        buttons.append(self.ok)
        box.append(buttons)
        self.set_child(box)
        self.set_default_widget(self.ok)
        escape = Gtk.ShortcutController()
        escape.add_shortcut(Gtk.Shortcut.new(Gtk.ShortcutTrigger.parse_string("Escape"),
                                             Gtk.CallbackAction.new(lambda *_a: self.close() or True)))
        self.add_controller(escape)
        self._update()

    @staticmethod
    def _text(text, dim=False):
        label = Gtk.Label(label=text, xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, max_width_chars=60)
        if dim:
            label.add_css_class("dim-label")
        return label

    def chosen(self):
        return [key for key, check in self.checks.items() if check.get_active()]

    def _update(self, *_a):
        for button in (self.ok, self.review):
            button.set_sensitive(bool(self.chosen()))

    def _confirm(self, _button, then):
        chosen = self.chosen()
        self.close()
        then(chosen)


def _dialog(title):
    kind = Gtk.FileFilter(name="Einstellungen (JSON)")
    kind.add_pattern("*.json")
    filters = Gio.ListStore(item_type=Gtk.FileFilter)
    filters.append(kind)
    return Gtk.FileDialog(title=title, filters=filters)


def export(parent, settings, report):
    """Gruppen wählen, Datei wählen, schreiben; report(Text) meldet das Ergebnis."""
    def save(groups):
        dialog = _dialog("Einstellungen exportieren")
        dialog.set_initial_name(settingsfile.file_name())

        def done(dlg, result):
            try:
                path = dlg.save_finish(result).get_path()
            except GLib.Error:                              # abgebrochen
                return
            try:
                settingsfile.write(path, settings, groups)
            except (OSError, ValueError) as err:
                report(f"Der Export ist fehlgeschlagen: {err}")
                return
            report(f"Exportiert: {path}")
        dialog.save(parent, None, done)
    SettingsFileWindow(parent, save).present()


def load(parent, settings, take, report, warning="", on_review=None):
    """Datei wählen, Gruppen wählen; take([Group], gewählte Schlüssel) übernimmt, on_review ebenso (siehe oben)."""
    def done(dlg, result):
        try:
            gfile = dlg.open_finish(result)
        except GLib.Error:                                  # abgebrochen
            return
        try:
            groups = settingsfile.plan(settingsfile.read(gfile.get_path()), settings)
        except settingsfile.SettingsError as err:
            report(str(err))
            return
        review = on_review and (lambda chosen: on_review(groups, chosen))
        SettingsFileWindow(parent, lambda chosen: take(groups, chosen), groups, gfile.get_basename(),
                           warning, review).present()
    _dialog("Einstellungen importieren").open(parent, None, done)
