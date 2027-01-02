"""Bausteine der Abgleich-Dialoge: links die Karte „Von … holen“, rechts „Zu … schicken“, je Zeile ein Schalter mit
der Anzahl der Änderungen; darunter Hinweise mit dem passenden Knopf."""
import gi
gi.require_version("Gtk", "4.0")
from gi.repository import Gtk

FETCH, SEND = "←", "→"


def label(text="", *classes, **props):
    return Gtk.Label(label=text, xalign=0, wrap=True, css_classes=list(classes), **props)


class Row(Gtk.Box):
    """Was übertragen wird (title), eine Erklärung darunter, rechts Anzahl und Schalter. extra: Knopf unter der Erklärung;
    active=None: ohne Schalter, weil es immer dazugehört."""

    def __init__(self, title, note="", active=True, on_change=None, extra=None, tooltip=None):
        super().__init__(spacing=10, css_classes=["sync-row"], tooltip_text=tooltip)
        self._texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True, spacing=1, valign=Gtk.Align.CENTER)
        self._texts.append(label(title))
        self._note = label(note, "dim-label", "caption")
        self._texts.append(self._note)
        self._count = Gtk.Label(valign=Gtk.Align.CENTER, visible=False, xalign=1)
        self.switch = Gtk.Switch(active=active is None or bool(active), valign=Gtk.Align.CENTER)
        if active is None:                              # hält den Platz frei: Die Zahlen stehen untereinander
            self.switch.set_opacity(0)
            self.switch.set_sensitive(False)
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


def direction_card(name, on_switch, states=(True, True, True)):
    """Karte „Zu … schicken“ in einem Fenster, das nur holt: Der Schalter im Kopf wechselt zum Abgleich in beide
    Richtungen; on_switch(Fenster, beide Richtungen?). Die Zeilen sind dieselben wie dort, nur blass: So bleibt die
    Karte beim Umschalten gleich hoch. states: die gemerkten Schalter der Zeilen; light(an) zeigt sie."""
    switch = Gtk.Switch(active=False, tooltip_text=f"Ausgeschaltet bleibt {name}, wie es ist")
    rows = [Row("Track-Daten", "BPM, Tonart, Bewertung, Farbe, Cues", False),
            Row("Neue Tracks", f"die {name} noch nicht kennt", False),
            Row("Meine Playlists", "in beide Richtungen", False, extra=Gtk.MenuButton(label="Auswählen …"))]
    box = card(SEND, f"Zu {name} schicken", *rows, switch=switch)

    def light(on):
        for row, state in zip(rows, states):
            row.set_sensitive(on)
            row.set_active(on and state)
    light(False)
    box.direction, box.light = switch, light
    switch.connect("notify::active", lambda s, _p: on_switch(box.get_root(), s.get_active()))
    return box


def column():
    """Der Inhalt eines Abgleich-Fensters, von oben nach unten."""
    return Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_top=14, margin_bottom=14, margin_start=16,
                   margin_end=16)


def button_row(*buttons):
    """Die Knöpfe unten rechts; was darüber frei bleibt, ist Platz für Hinweise."""
    box = Gtk.Box(spacing=8, halign=Gtk.Align.END, valign=Gtk.Align.END, vexpand=True)
    for button in buttons:
        box.append(button)
    return box


def choose_button(widget, text="", height=300):
    """Knopf „Auswählen …“, der widget (Häkchen) mit einer Erklärung aufklappt."""
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
    if text:
        box.append(label(text, "dim-label", max_width_chars=40))
    box.append(Gtk.ScrolledWindow(child=widget, min_content_height=height, min_content_width=320,
                                  hscrollbar_policy=Gtk.PolicyType.NEVER))
    return Gtk.MenuButton(label="Auswählen …", popover=Gtk.Popover(child=box))


class SyncShell(Gtk.Window):
    """Abgleich-Fenster, das seinen Inhalt an ein schon offenes abgeben kann (show_in). So wechselt die Richtung, ohne
    dass ein Fenster zu- und ein anderes aufgeht. Die Klassen hier sprechen das sichtbare Fenster über shell an.

    Erwartet _box (Inhalt, zuletzt die Zeile mit den Knöpfen), _apply_button und _preview (busy.Preview)."""

    both_ways = False
    spare_lines = 0                                     # Platz für so viele Zeilen Hinweise (_effects) freihalten

    def __init__(self, **props):
        super().__init__(**props)
        self.shell = self                               # das Fenster, in dem der Inhalt steht
        keys = Gtk.ShortcutController()
        keys.add_shortcut(Gtk.Shortcut(trigger=Gtk.ShortcutTrigger.parse_string("Escape"),
                                       action=Gtk.CallbackAction.new(lambda *_a: self.close() or True)))
        self.add_controller(keys)
        self._content = self                            # im sichtbaren Fenster: wessen Inhalt es zeigt
        self._frame = 0                                 # dort auch: Höhe der Titelleiste, falls es sie selbst zeichnet
        self._pages = {}                                # dort auch: {beide Richtungen?: der Inhalt dafür}
        self._page, self._left_text, self.stamp = None, "", None    # stamp: Änderungszeit der gelesenen Datei

    def light(self, on):
        """Die Karte „Zu … schicken“ ein- oder ausgeschaltet zeigen, noch bevor der neue Inhalt da ist."""

    def _accept(self, on):
        """Eingaben annehmen? „Abbrechen“ geht immer."""
        part = self._box.get_first_child()
        while part is not None and part.get_next_sibling() is not None:
            part.set_can_target(on)
            part.set_can_focus(on)
            part = part.get_next_sibling()

    def leave(self, both, text):
        """Gleich kommt der Inhalt für die andere Richtung (both: beide): Das sieht man sofort, text sagt, was läuft."""
        content = self.shell._content
        content._preview.close()
        content._apply_button.set_sensitive(False)
        content._accept(False)
        content.light(both)
        content._left_text = content._summary.get_label()
        content._summary.set_label(text)

    def page(self, both, stamp):
        """Der Inhalt für diese Richtung, wenn er schon einmal zu sehen war und die Datei noch dieselbe ist, sonst None."""
        page = self.shell._pages.get(both)
        return page if page is not None and page.stamp == stamp else None

    def show_in(self, other):
        """Den Inhalt im schon offenen Fenster other zeigen. Es behält Ort und Größe, höher wird es nur, wenn sonst
        etwas fehlte. Ist es inzwischen zu, bleibt es dabei. Der bisherige Inhalt bleibt für den Rückweg erhalten."""
        shell = other.shell
        if not shell.get_mapped():
            self.destroy()
            return
        width, height = shell.get_width(), shell.get_height()
        shell._frame = shell._around()
        before = shell._content
        before._page = shell.get_child()
        shell._pages[before.both_ways] = before
        again = self._page is not None                  # war schon zu sehen
        content = self._page if again else self.get_child()
        if not again and self is not shell:
            self.set_child(None)
            shell.connect("destroy", lambda _w: self.destroy())
        shell.set_child(content)
        shell.set_default_widget(self._apply_button)
        self.shell, shell._content = shell, self
        if again:
            self._accept(True)
            self.light(self.both_ways)
            self._summary.set_label(self._left_text)
            self.direction.set_active(self.both_ways)   # er steht noch so, wie man weggeschaltet hat
            self._preview.resume()                      # Optionen und Mediathek können anders sein als vorhin
        shell.set_default_size(width, max(height, self._needed()))

    def _around(self):
        """Höhe der Titelleiste, falls das Fenster sie selbst zeichnet (Ränder gehören zum Inhalt)."""
        child = self.get_child()
        return self.get_height() - child.get_height() - child.get_margin_top() - child.get_margin_bottom()

    def _needed(self):
        """Nötige Höhe des Inhalts samt Platz für spare_lines Zeilen Hinweise: So springt das Fenster nicht, wenn
        beim Umschalten welche kommen und gehen."""
        width = self.shell.get_width() or self.shell.get_default_size()[0]
        height = self._box.measure(Gtk.Orientation.VERTICAL, width)[1]
        if self.spare_lines:
            line = Gtk.Label(label="X").measure(Gtk.Orientation.VERTICAL, -1)[1]
            used = self._effects.measure(Gtk.Orientation.VERTICAL, width)[1] if self._effects.get_visible() else \
                -self._box.get_spacing()
            height += max(0, self.spare_lines * line - used)
        child = self.shell.get_child()
        if isinstance(child, Gtk.ScrolledWindow) and child.get_max_content_height() > 0:
            height = min(height, child.get_max_content_height())        # sonst höher als der Bildschirm
        if self.shell.get_mapped() and child.get_height():      # 0: eben erst eingesetzt, noch ohne Maße
            self.shell._frame = self.shell._around()
        return height + self.shell._frame

    def present(self):
        if self.spare_lines and not self.get_mapped():
            self.set_default_size(self.get_default_size()[0], self._needed())
        super().present()

    def grow(self):
        """Höher werden, wenn der Inhalt mehr Platz braucht; niedriger wird es dabei nicht."""
        if self.shell.get_mapped() and self._needed() > self.shell.get_height():
            self.shell.set_default_size(self.shell.get_width(), self._needed())

    def close(self):
        if self.shell is self:
            super().close()
        else:
            self.shell.close()

    def shrink(self):
        """Nach dem Zuklappen wieder auf die nötige Höhe schrumpfen (sonst bleibt unten Leere)."""
        self.shell.set_default_size(self.shell.get_width(), self._needed() if self.spare_lines else -1)
        self.shell.queue_resize()
