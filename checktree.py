"""Auswahl von Sidebar-Einträgen mit Häkchen (USB-Export, Mixxx-Abgleich, Einstellungen).

CheckTree kennt die Häkchen auch ohne Fenster (z. B. beim automatischen Abgleich): Widgets
entstehen erst mit widget(), Kinder erst beim Aufklappen. Gemerkt werden die Häkchen als
{Pfad: angehakt}; der Pfad sind die Titel von der Source bis zum Eintrag, mit SEPARATOR verbunden.
"""
import gi
gi.require_version("Gtk", "4.0")
from gi.repository import Gtk

SEPARATOR = "\x1f"


def children(item, skip=None):
    store = item.children
    kids = [] if store is None else [store.get_item(i) for i in range(store.get_n_items())]
    return [k for k in kids if not (skip and skip(k))]


class CheckTree:
    """sources: die Items der obersten Ebene (wie in der Sidebar).

    marks: gemerkte Häkchen (siehe oben) oder None. Neue Einträge sind angehakt, wenn ihre schon
    bekannten Geschwister es sind (bzw., ohne solche, der Eintrag darüber); eine noch unbekannte
    Source ist angehakt, wenn default(source) es sagt. skip(item): Einträge, die fehlen sollen.
    on_change() wird nach jedem Klick gerufen."""

    def __init__(self, sources, marks=None, default=None, skip=None, on_change=None):
        self.sources = list(sources)
        self._skip = skip
        self._default = default or (lambda _source: True)
        self.on_change = on_change
        self.parent = {}
        stack = [(s, None) for s in self.sources]
        while stack:
            item, parent = stack.pop()
            self.parent[item] = parent
            stack.extend((c, item) for c in self.children(item))
        self.checked = set()
        self._buttons = {}                      # Item -> CheckButton (nur die schon erzeugten)
        self._updating = False
        self._restore(marks)

    def children(self, item):
        return children(item, self._skip)

    # ---------- Abfragen ----------
    def path(self, item):
        names = []
        while item is not None:
            names.append(item.title)
            item = self.parent.get(item)
        return SEPARATOR.join(reversed(names))

    def all_items(self):
        stack = list(self.sources)
        while stack:
            item = stack.pop()
            yield item
            stack.extend(self.children(item))

    def top_checked(self):
        """Angehakte Einträge, deren Eltern nicht angehakt sind."""
        return [i for i in self.all_items()
                if i in self.checked and (self.parent.get(i) is None or self.parent[i] not in self.checked)]

    def partial(self, item):
        """Gemischt: nicht angehakt, aber mindestens ein Eintrag darunter (Strich in der Checkbox)."""
        if item in self.checked:
            return False
        stack = list(self.children(item))
        while stack:
            child = stack.pop()
            if child in self.checked:
                return True
            stack.extend(self.children(child))
        return False

    def marks(self):
        return {self.path(i): i in self.checked for i in self.all_items()}

    # ---------- Widget ----------
    def widget(self):
        tree = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        for source in self.sources:
            tree.append(self._build(source))
        only = tree.get_first_child()
        if len(self.sources) == 1 and isinstance(only, Gtk.Expander):
            only.set_expanded(True)                        # es gibt nichts anderes auszusuchen
        return tree

    def _build(self, item):
        kids = self.children(item)
        check = Gtk.CheckButton(label=item.title, active=item in self.checked,
                                inconsistent=self.partial(item))
        self._buttons[item] = check
        check.connect("toggled", self._on_toggled, item)
        if not kids:
            return check
        expander = Gtk.Expander()
        expander.set_label_widget(check)
        holder = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, margin_start=18)
        expander.set_child(holder)
        built = []

        def on_expand(exp, _pspec):
            if exp.get_expanded() and not built:           # Kinder erst beim Aufklappen erzeugen
                built.append(True)
                for child in self.children(item):
                    holder.append(self._build(child))

        expander.connect("notify::expanded", on_expand)
        return expander

    def _on_toggled(self, check, item):
        if self._updating:
            return
        self.set(item, check.get_active())
        if self.on_change:
            self.on_change()

    # ---------- Häkchen setzen ----------
    def set(self, item, value):
        """Haken setzen: für den ganzen Teilbaum, danach die Eltern neu bestimmen."""
        self._updating = True
        try:
            self._set_down(item, value)
            parent = self.parent.get(item)
            while parent is not None:
                self._apply(parent, all(c in self.checked for c in self.children(parent)))
                button = self._buttons.get(parent)
                if button is not None:
                    button.set_inconsistent(self.partial(parent))
                parent = self.parent.get(parent)
        finally:
            self._updating = False

    def _set_down(self, item, value):
        self._apply(item, value)
        for child in self.children(item):
            self._set_down(child, value)

    def _apply(self, item, value):
        if value:
            self.checked.add(item)
        else:
            self.checked.discard(item)
        button = self._buttons.get(item)
        if button is not None:
            button.set_inconsistent(False)          # ganzer Teilbaum gleich: nicht gemischt
            if button.get_active() != value:
                button.set_active(value)

    def _restore(self, marks):
        marks = dict(marks) if isinstance(marks, dict) else {}
        cache = {}

        def default(item):
            if item in cache:
                return cache[item]
            path = self.path(item)
            if path in marks:
                value = bool(marks[path])
            else:
                parent = self.parent.get(item)
                known = [marks[p] for p in (self.path(c) for c in self.children(parent)) if p in marks] \
                    if parent is not None else []
                if known:
                    value = any(known)
                elif parent is not None:
                    value = default(parent)
                else:
                    value = bool(self._default(item))
            cache[item] = value
            return value

        def settle(item):                                  # Blätter laut default, Ordner aus den Kindern
            kids = self.children(item)
            value = all([settle(c) for c in kids]) if kids else default(item)
            self._apply(item, value)
            return value

        self._updating = True
        try:
            for source in self.sources:
                settle(source)
        finally:
            self._updating = False
