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
    """Ein Schalter für alle Experteneinstellungen eines Fensters mit Reitern (Einstellungen).

    Expertenwidgets werden mit only() angemeldet und sind nur bei eingeschaltetem Schalter zu
    sehen (und wenn when() es erlaubt). Je Reiter gibt note(page) einen Hinweis, der erscheint,
    solange der Schalter aus ist und ein ausgeblendeter Wert dort vom Standard abweicht."""

    def __init__(self, active=False):
        self.active = bool(active)
        self._items = []                    # (Widget, when oder None)
        self._changed = {}                  # Reiter -> [changed-Funktionen]
        self._notes = {}                    # Reiter -> Hinweis-Label
        self._listeners = []
        self.switch = Gtk.Switch(active=self.active, valign=Gtk.Align.CENTER)
        self.switch.connect("notify::active", self._on_switch)

    def widget(self):
        box = Gtk.Box(spacing=8)
        label = Gtk.Label(label=TITLE)
        box.append(label)
        box.append(self.switch)
        box.set_tooltip_text("Selten gebrauchte Einstellungen in allen Reitern ein- oder ausblenden")
        return box

    def note(self, page):
        """Hinweiszeile: Symbol, Text und ein Knopf, der die Experteneinstellungen einblendet."""
        box = Gtk.Box(spacing=8, css_classes=["card"])
        icon = Gtk.Image(icon_name="dialog-warning-symbolic", margin_start=8)
        label = Gtk.Label(label="Ausgeblendete Experteneinstellungen in diesem Reiter weichen vom "
                                "Standard ab.", xalign=0, wrap=True, hexpand=True,
                          margin_top=6, margin_bottom=6)
        show = Gtk.Button(label="Einblenden", valign=Gtk.Align.CENTER, margin_end=6)
        show.connect("clicked", lambda _b: self.switch.set_active(True))
        for widget in (icon, label, show):
            box.append(widget)
        self._notes[page] = box
        self.update()
        return box

    def only(self, widget, page=None, changed=None, when=None):
        """widget nur im Expertenmodus zeigen; changed() meldet eine Abweichung vom Standard."""
        self._items.append((widget, when))
        if changed is not None:
            self._changed.setdefault(page, []).append(changed)
        self.update()
        return widget

    def watch(self, widget, signal):
        widget.connect(signal, lambda *_a: self.update())

    def on_toggle(self, function):
        """function(active) nach jedem Umschalten (z. B. für andere Beschriftungen)."""
        self._listeners.append(function)
        function(self.active)

    def update(self):
        for widget, when in self._items:
            widget.set_visible(self.active and (when is None or bool(when())))
        for page, label in self._notes.items():
            label.set_visible(not self.active and any(f() for f in self._changed.get(page, [])))

    def _on_switch(self, switch, _pspec):
        self.active = switch.get_active()
        self.update()
        for function in self._listeners:
            function(self.active)
