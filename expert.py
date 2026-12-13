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
