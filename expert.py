"""Experteneinstellungen: selten gebrauchte, sehr spezielle Optionen.

Sie stecken dort, wo sie hingehören, in einem zugeklappten Bereich „Experteneinstellungen“.
Wer einen davon aufklappt, schaltet den Expertenmodus ein: alle Bereiche im selben Fenster
klappen mit auf, und das gilt auch beim nächsten Öffnen (Einstellung „expert_mode“).
Weicht ein verborgener Wert vom Standard ab, sagt das die Überschrift des Bereichs.
"""
import gi
gi.require_version("Gtk", "4.0")
from gi.repository import Gtk

KEY = "expert_mode"
TITLE = "Experteneinstellungen"


class ExpertGroup:
    """Die Expertenbereiche eines Fensters; sie klappen gemeinsam auf und zu.

    on_toggle(expanded) wird gerufen, wenn der Nutzer einen Bereich auf- oder zuklappt."""

    def __init__(self, expanded=False, on_toggle=None):
        self.expanded = bool(expanded)
        self._on_toggle = on_toggle
        self._sections = []                 # (Expander, Label, changed-Funktion oder None)
        self._syncing = False

    def section(self, *children, changed=None):
        """Ein aufklappbarer Bereich mit den Widgets children.

        changed(): True, wenn ein Wert darin vom Standard abweicht (steht dann in der Überschrift)."""
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin_top=6, margin_start=18)
        for child in children:
            box.append(child)
        label = Gtk.Label(xalign=0)
        expander = Gtk.Expander(child=box, expanded=self.expanded, label_widget=label,
                                tooltip_text="Selten gebrauchte Einstellungen; aufgeklappt bleiben "
                                             "sie es überall (Expertenmodus)")
        expander.connect("notify::expanded", self._on_expanded)
        self._sections.append((expander, label, changed))
        self.update()
        return expander

    def open(self):
        """Alle Bereiche aufklappen."""
        for expander, _label, _changed in self._sections:
            expander.set_expanded(True)

    def watch(self, widget, signal):
        """Überschriften neu setzen, wenn widget signal sendet (z. B. „toggled“)."""
        widget.connect(signal, lambda *_a: self.update())

    def update(self):
        for _expander, label, changed in self._sections:
            differs = bool(changed and changed())
            label.set_markup(f"<b>{TITLE}</b>" + (
                "  <small>(vom Standard abweichend)</small>" if differs else ""))

    def _on_expanded(self, expander, _pspec):
        if self._syncing:
            return
        self.expanded = expander.get_expanded()
        self._syncing = True
        try:
            for other, _label, _changed in self._sections:
                if other is not expander:
                    other.set_expanded(self.expanded)
        finally:
            self._syncing = False
        if self._on_toggle is not None:
            self._on_toggle(self.expanded)


class ExpertSwitch:
    """Ein Schalter für alle Experteneinstellungen eines Fensters mit Seitenleiste (Einstellungen).

    Expertenwidgets werden mit only() angemeldet. Zu sehen sind sie bei eingeschaltetem Schalter und wenn ihr Wert
    vom Standard abweicht (und when() es erlaubt). Was so erschienen ist, bleibt bis zum nächsten Umschalten stehen,
    auch wenn man es auf den Standard zurückstellt: Sonst verschwände es beim Klicken unter der Maus."""

    MARK = "Experteneinstellung, weicht vom Standard ab"

    def __init__(self, active=False):
        self.active = bool(active)
        self._items = []
        self._ready = False
        self._listeners = []
        self.switch = Gtk.Switch(active=self.active, valign=Gtk.Align.CENTER)
        self.switch.connect("notify::active", self._on_switch)

    def widget(self):
        box = Gtk.Box(spacing=8)
        label = Gtk.Label(label=TITLE)
        box.append(label)
        box.append(self.switch)
        box.set_tooltip_text("Selten gebrauchte Einstellungen auf allen Seiten ein- oder ausblenden; "
                             "was vom Standard abweicht, ist immer zu sehen")
        return box

    def only(self, widget, changed=None, when=None):
        """widget nur im Expertenmodus zeigen oder wenn changed(): Der Wert weicht vom Standard ab."""
        self._items.append(_ExpertItem(widget, changed or (lambda: False), when or (lambda: True)))
        self.update()
        return widget

    def watch(self, widget, signal):
        widget.connect(signal, lambda *_a: self.update())

    def on_toggle(self, function):
        """function(active) nach jedem Umschalten (z. B. für andere Beschriftungen)."""
        self._listeners.append(function)
        function(self.active)

    def ready(self):
        """Das Fenster ist aufgebaut, alle Werte sind eingetragen: Ab jetzt bleibt stehen, was erschienen ist."""
        self._ready = True
        self.update()

    def hidden(self):
        """Die Expertenwidgets, die gerade nicht zu sehen sind."""
        return [item.widget for item in self._items if not item.widget.get_visible()]

    def update(self):
        for item in self._items:
            changed = bool(item.changed())
            item.kept = self._ready and not self.active and (item.kept or changed)
            item.widget.set_visible(bool((self.active or changed or item.kept) and item.when()))
            item.mark(changed and not self.active)

    def _on_switch(self, switch, _pspec):
        self.active = switch.get_active()
        for item in self._items:
            item.kept = False
        self.update()
        for function in self._listeners:
            function(self.active)


class _ExpertItem:
    def __init__(self, widget, changed, when):
        self.widget, self.changed, self.when = widget, changed, when
        self.kept = False                   # ohne Schalter erschienen, bleibt bis zum Umschalten
        self._marked, self._tooltip = False, None

    def mark(self, on):
        """Im Tooltip sagen, warum das Widget ohne Expertenmodus zu sehen ist."""
        if on == self._marked:
            return
        self._marked = on
        if on:
            self._tooltip = self.widget.get_tooltip_text()
        self.widget.set_tooltip_text("\n".join(filter(None, (self._tooltip, ExpertSwitch.MARK))) if on else self._tooltip)
