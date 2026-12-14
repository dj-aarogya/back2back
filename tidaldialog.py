"""Fenster zum Tidal-Abgleich: Auswahl der Listen, Vorschau, Anwenden (siehe tidal.py)."""
import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk, GLib

import tidal
from trackeditor import _wrap_dialog


def _label(text="", **kwargs):
    kwargs.setdefault("xalign", 0)
    kwargs.setdefault("wrap", True)
    return Gtk.Label(label=text, **kwargs)


class ProgressWindow(Gtk.Window):
    """Kleines Fenster „Tidal …“ mit Spinner und Abbrechen, solange im Hintergrund geladen wird."""

    def __init__(self, parent, text):
        super().__init__(title="Tidal", transient_for=parent, modal=True, resizable=False)
        self.cancelled = False
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_top=16,
                      margin_bottom=16, margin_start=20, margin_end=20)
        row = Gtk.Box(spacing=12)
        spinner = Gtk.Spinner(spinning=True)
        row.append(spinner)
        self._text = _label(text, width_chars=40)
        row.append(self._text)
        box.append(row)
        cancel = Gtk.Button(label="Abbrechen", halign=Gtk.Align.END)
        cancel.connect("clicked", lambda _b: self.close())
        box.append(cancel)
        self.set_child(box)
        self.connect("close-request", self._on_close)

    def _on_close(self, _window):
        self.cancelled = True
        return False

    def set_text(self, text):
        self._text.set_label(text)
        return GLib.SOURCE_REMOVE


class TidalWindow(Gtk.Window):
    """on_apply(selected, wishlist): selected = Schlüssel der gewählten Listen."""

    def __init__(self, parent, data, library_tracks, settings, on_apply):
        super().__init__(title="Mit Tidal abgleichen", transient_for=parent, modal=True)
        self.set_default_size(620, -1)
        self._data, self._library_tracks, self._on_apply = data, library_tracks, on_apply
        skip = settings.get(tidal.SKIP_SETTING)
        skip = set(skip) if isinstance(skip, list) else set()

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        box.append(_label("Gewählte Listen erscheinen unter „Abgleich → Tidal“. Tracks werden über die "
                          "ISRC zugeordnet, sonst über Artist und Titel."))
        lists_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        self._checks = {}
        for key, title, ids in data["lists"]:
            check = Gtk.CheckButton(label=f"{title}  ({len(ids)})", active=key not in skip)
            check.connect("toggled", lambda _c: self._refresh())
            self._checks[key] = check
            lists_box.append(check)
        scroll = Gtk.ScrolledWindow(child=lists_box, min_content_height=120, max_content_height=320,
                                    propagate_natural_height=True,
                                    hscrollbar_policy=Gtk.PolicyType.NEVER)
        box.append(scroll)
        self._wishlist = Gtk.CheckButton(
            label="Tracks, die nicht in der Mediathek sind, auf die Wunschliste setzen",
            active=bool(settings.get(tidal.WISHLIST_SETTING, True)))
        self._wishlist.connect("toggled", lambda _c: self._refresh())
        box.append(self._wishlist)
        self._summary = _label(selectable=True)
        box.append(self._summary)
        _wrap_dialog(self, box, self._apply)
        self._ok = self.get_default_widget()
        if self._ok is not None:
            self._ok.set_label("Anwenden")
        self._refresh()

    def selected(self):
        return {key for key, check in self._checks.items() if check.get_active()}

    def _refresh(self):
        result = tidal.plan(self._data, self._library_tracks, self.selected())
        matched, new = len(result["matched"]), len(result["new"])
        text = f"In der Mediathek gefunden: {matched} · nicht in der Mediathek: {new}"
        if new:
            text += ("\n→ kommen als „Gesucht“ auf die Wunschliste" if self._wishlist.get_active()
                     else "\n→ werden übergangen (fehlen in den Listen unter „Abgleich → Tidal“)")
        self._summary.set_label(text)

    def _apply(self):
        selected, wishlist = self.selected(), self._wishlist.get_active()
        self.close()
        self._on_apply(selected, wishlist)
