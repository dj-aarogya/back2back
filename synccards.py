"""Bausteine der Abgleich-Dialoge: links die Karte „Von … holen“, rechts „Zu … schicken“, je Zeile ein Schalter mit
der Anzahl der Änderungen; darunter Hinweise mit dem passenden Knopf."""
import gi
gi.require_version("Gtk", "4.0")
from gi.repository import Gtk

FETCH, SEND = "←", "→"


def label(text="", *classes, **props):
    return Gtk.Label(label=text, xalign=0, wrap=True, css_classes=list(classes), **props)


class Row(Gtk.Box):
    """Was übertragen wird (title), eine Erklärung darunter, rechts Anzahl und Schalter. extra: Knopf unter der Erklärung."""

    def __init__(self, title, note="", active=True, on_change=None, extra=None, tooltip=None):
        super().__init__(spacing=10, css_classes=["sync-row"], tooltip_text=tooltip)
        self._texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True, spacing=1, valign=Gtk.Align.CENTER)
        self._texts.append(label(title))
        self._note = label(note, "dim-label", "caption")
        self._texts.append(self._note)
        self._count = Gtk.Label(valign=Gtk.Align.CENTER, visible=False, xalign=1)
        self.switch = Gtk.Switch(active=bool(active), valign=Gtk.Align.CENTER)
        self.switch.update_property([Gtk.AccessibleProperty.LABEL], [title])
        self.switch.connect("notify::active", self._on_switch)
        self._on_change = on_change
        self.append(self._texts)
        if extra is not None:
            extra.set_halign(Gtk.Align.START)
            extra.set_margin_top(4)
            self._texts.append(extra)
        self.append(self._count)
        self.append(self.switch)
        self._dim()

    def get_active(self):
        return self.switch.get_active()

    def set_active(self, active):
        self.switch.set_active(active)

    def set_note(self, text):
        self._note.set_label(text)

    def get_count(self):
        return self._count.get_label()

    def set_count(self, count, tooltip=None):
        """Anzahl der Änderungen; None: unbekannt. Ausgeschaltet oder 0 steht sie blass da."""
        self._count.set_visible(count is not None)
        self._count.set_label("" if count is None else f"{count:,}".replace(",", "."))
        self._count.set_css_classes(["sync-count"] if count and self.get_active() else ["dim-label"])
        self._count.set_tooltip_text(tooltip)

    def _dim(self):
        (self._texts.remove_css_class if self.get_active() else self._texts.add_css_class)("sync-off")

    def _on_switch(self, *_args):
        self._dim()
        if self._on_change is not None:
            self._on_change()


def card(arrow, title, *rows, switch=None):
    """Karte mit Überschrift; switch: Schalter im Kopf für die ganze Richtung."""
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["sync-card"], hexpand=True)
    head = Gtk.Box(spacing=10, css_classes=["sync-head"])
    head.append(Gtk.Label(label=arrow, css_classes=["sync-arrow"]))
    head.append(label(title, "heading", hexpand=True))
    if switch is not None:
        switch.set_valign(Gtk.Align.CENTER)
        switch.update_property([Gtk.AccessibleProperty.LABEL], [title])
        head.append(switch)
    box.append(head)
    for row in rows:
        box.append(row)
    return box


def pair(*cards):
    """Die Karten nebeneinander, gleich breit."""
    box = Gtk.Box(spacing=12, homogeneous=True)
    for one in cards:
        box.append(one)
    return box


class Hint(Gtk.Box):
    """Farbig hinterlegter Hinweis, nur sichtbar, solange er etwas zu sagen hat; rechts der passende Knopf."""

    def __init__(self, button=None, on_click=None, warning=False):
        super().__init__(spacing=10, css_classes=["sync-hint"] + (["sync-warning"] if warning else []), visible=False)
        self._label = label(hexpand=True)
        self.append(self._label)
        if on_click is not None:
            self.button = Gtk.Button(label=button, valign=Gtk.Align.CENTER)
            self.button.connect("clicked", lambda _b: on_click())
            self.append(self.button)

    def show_text(self, text):
        self._label.set_label(text or "")
        self.set_visible(bool(text))

    def get_text(self):
        return self._label.get_label()


def direction_card(name, on_switch):
    """Karte „Zu … schicken“ in einem Fenster, das nur holt: Der Schalter im Kopf wechselt zum Abgleich in beide
    Richtungen; on_switch(Fenster, beide Richtungen?)."""
    switch = Gtk.Switch(active=False)
    box = card(SEND, f"Zu {name} schicken", label(
        f"Ausgeschaltet: {name} bleibt, wie es ist. Eingeschaltet gehen auch deine Track-Daten, neue Tracks und "
        f"Playlists an {name}.", "dim-label", "caption", "sync-row"), switch=switch)
    box.direction = switch
    switch.connect("notify::active", lambda s, _p: on_switch(box.get_root(), s.get_active()))
    return box
