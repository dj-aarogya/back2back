"""Gemeinsame Hilfen für Drag & Drop und Darstellung (CSS, Drag-Karte, Drop-Markierung)."""
import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Graphene", "1.0")
from gi.repository import Gtk, Gdk, GLib, GObject, Graphene, Pango

ACCENT = "#3584e4"
POPOVER_EDGE = 30                   # Rand und Schatten eines Popovers samt etwas Luft

CSS = f"""
/* Das Theme zeichnet Drop-Ziele von sich aus mit einem Rahmen (:drop(active)), hier also um
   die Zelle bzw. den Eintrag unter dem Zeiger. Abgeschaltet, weil unten eigene Markierungen
   (Einfügelinie) genutzt werden. Muss vor den eigenen Regeln stehen, damit diese gewinnen. */
*:drop(active) {{ box-shadow: none; outline: none; }}

/* Drop-Markierungen: Einfügelinie davor/dahinter bzw. Rahmen für "hinein" */
.drop-before {{ box-shadow: inset 0 2px 0 0 {ACCENT}; }}
.drop-after  {{ box-shadow: inset 0 -2px 0 0 {ACCENT}; }}
.drop-into   {{ background-color: alpha({ACCENT}, 0.25);
               box-shadow: inset 0 0 0 2px {ACCENT}; border-radius: 6px; }}
/* Fortschritt einer Arbeit im Hintergrund, oben links über dem Inhalt (busy) */
.b2b-busy    {{ border-radius: 8px; box-shadow: 0 2px 8px alpha(black, 0.35); }}
/* Platz für ein Cover, solange keines da ist (Track-Eigenschaften) */
.b2b-no-cover {{ border: 2px dashed alpha(currentColor, 0.35); border-radius: 8px; }}
.file-drop   {{ box-shadow: inset 0 0 0 3px {ACCENT}; }}

/* Umschalttasten: Akzentfarbe (Klasse suggested-action) = Funktion ist an und wirkt auf Wiedergabe, Einrasten
   oder Trefferliste; ohne Klasse (dunkel) = reine Ansicht; rot = stumm, in jedem Theme */
button.b2b-muted, menubutton.b2b-muted > button {{ background-image: none; background-color: #c01c28;
                                                   color: white; }}
button.b2b-muted:hover, menubutton.b2b-muted > button:hover {{ background-color: #e01b24; }}

/* Key-Taste ohne Keylock: verschobene (klingende) Tonart orange */
button.key-shifted label {{ color: #e5a50a; font-weight: bold; }}

/* Sources der Seitenleiste: Großbuchstaben, damit sie sich von ihren Einträgen abheben */
.navigation-sidebar label.source-title {{ text-transform: uppercase; font-size: 85%; letter-spacing: 1px; }}
/* Dreieck und Platzhalter dafür (der letzte indent) so breit wie das Symbol einer Source: So stehen alle Namen bündig.
   Der erste indent ist der linke Rand aller Zeilen, die übrigen rücken tiefere Ebenen ein. Themen bemaßen das alles
   verschieden */
.clear-switch {{ min-width: 24px; min-height: 24px; padding: 0; opacity: 0.7; }}
.navigation-sidebar treeexpander {{ border-spacing: 8px; padding: 0; }}
.navigation-sidebar treeexpander > expander, .navigation-sidebar treeexpander > indent {{
  min-width: 16px; margin: 0; padding: 0; border: none; -gtk-icon-size: 16px; }}
.navigation-sidebar treeexpander > indent:not(:nth-last-child(2)) {{ min-width: 8px; -gtk-icon-size: 8px; }}
.navigation-sidebar treeexpander > indent:first-child {{ min-width: 4px; -gtk-icon-size: 4px; }}
/* "Einklappen"/"Aufklappen" bei den Sources der Seitenleiste */
.source-toggle {{ padding: 0 6px; min-height: 0; min-width: 0; font-size: smaller; opacity: 0.75; }}
.source-toggle:hover {{ opacity: 1; }}

/* Trennlinien zwischen Seitenleiste, Tabelle, Details und Decks: im dunklen Theme sind die des
   Themes (dunkler als die Flächen) kaum zu sehen; hier aus der Textfarbe abgeleitet */
paned.b2b-main > separator, separator.b2b-line {{ background-image: none;
                                                  background-color: alpha(currentColor, 0.15); }}

/* Abgleich-Dialoge (synccards.py): Karten „holen“ und „schicken“, Hinweise */
.sync-card {{ border: 1px solid alpha(currentColor, 0.16); border-radius: 10px;
              background-color: alpha(currentColor, 0.03); padding-bottom: 4px; }}
.sync-head {{ padding: 6px 12px; min-height: 30px; border-bottom: 1px solid alpha(currentColor, 0.12); margin-bottom: 4px; }}
.sync-row {{ padding: 7px 12px; }}
.sync-arrow {{ font-size: 130%; font-weight: bold; color: {ACCENT}; }}
.sync-count {{ font-weight: bold; }}
.sync-off {{ opacity: 0.55; }}
.sync-hint {{ padding: 8px 12px; border-radius: 8px; background-color: alpha({ACCENT}, 0.14); }}
.sync-hint.sync-warning {{ background-color: alpha(#e01b24, 0.18); }}

/* Platzhalter-Karte am Mauszeiger während eines Drags */
.drag-card   {{ padding: 4px 10px; border-radius: 6px; }}

/* Textmarkierung beim Umbenennen: sichtbar auch in markierten Zeilen und im dunklen Theme */
.navigation-sidebar text selection {{
    color: inherit;
    background-color: alpha(currentColor, 0.35);
}}
"""

_installed = False


def install_css():
    """Registriert die Stile einmalig für die ganze Anwendung (nach dem Start aufrufen)."""
    global _installed
    if _installed:
        return
    provider = Gtk.CssProvider()
    try:
        provider.load_from_string(CSS)                  # GTK >= 4.12
    except AttributeError:
        provider.load_from_data(CSS.encode("utf-8"))
    Gtk.StyleContext.add_provider_for_display(
        Gdk.Display.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
    _installed = True


def set_drag_card(drag, text, icon_name="audio-x-generic-symbolic"):
    """Setzt eine kleine Karte (Icon + Text) als Drag-Symbol. Aufruf im Signal "drag-begin"."""
    card = Gtk.Box(spacing=6)
    card.add_css_class("osd")
    card.add_css_class("drag-card")
    card.append(Gtk.Image.new_from_icon_name(icon_name))
    card.append(Gtk.Label(label=text, ellipsize=Pango.EllipsizeMode.END, max_width_chars=30))
    Gtk.DragIcon.get_for_drag(drag).set_child(card)
    drag.set_hotspot(10, 10)            # Zeiger liegt knapp innerhalb der linken oberen Ecke


def make_popover(parent, menu):
    """Legt ein Kontextmenü-Popover an, das dauerhaft an parent hängt.

    Pro Menü ein eigenes Popover und es nie mit set_menu_model umbestücken: ein umbestücktes
    Popover behält die Größe des vorigen Menüs und schneidet längere ab. Ständig neu angelegte
    und wieder abgehängte Popover führen dagegen zu GTK-Warnungen ("Broken accounting of
    active state"). Vor dem Schließen des Fensters mit unparent() abhängen.
    """
    popover = Gtk.PopoverMenu.new_from_model(menu)
    popover.set_parent(parent)
    popover.set_has_arrow(False)
    popover.set_halign(Gtk.Align.START)
    _fit_short_menu(popover)
    _grow_with_submenu(popover)
    return popover


def _grow_with_submenu(popover):
    """Ein Untermenü schiebt sich an die Stelle des Menüs. Seine Größe bekommt das Popover aber nur, wenn das
    Elternwidget es neu anordnet; eine Liste tut das nicht, und ein längeres Untermenü wäre abgeschnitten."""
    def find(widget):
        child = widget.get_first_child()
        while child is not None:
            found = child if isinstance(child, Gtk.Stack) else find(child)
            if found is not None:
                return found
            child = child.get_next_sibling()
        return None

    def resize(_widget, _clock):
        popover.queue_resize()
        popover.present()
        return stack.get_transition_running()               # mit der Animation wächst die Größe Bild für Bild

    stack = find(popover)
    if stack is not None:
        for signal in ("notify::visible-child", "notify::transition-running"):      # das zweite auch am Ende
            stack.connect(signal, lambda *_a: popover.get_mapped() and popover.add_tick_callback(resize))


def _fit_short_menu(widget):
    """Das ScrolledWindow im PopoverMenu ist mindestens so hoch wie seine (unsichtbare)
    Scrollleiste lang sein muss; ein Menü mit nur einem Eintrag bekäme so unten Leerraum, als
    fehlte ein zweiter. Mit EXTERNAL zählt die Scrollleiste nicht mit (scrollen geht weiter)."""
    child = widget.get_first_child()
    while child is not None:
        if isinstance(child, Gtk.ScrolledWindow):
            hpolicy, _v = child.get_policy()
            child.set_policy(hpolicy, Gtk.PolicyType.EXTERNAL)
            return True
        if _fit_short_menu(child):
            return True
        child = child.get_next_sibling()
    return False


def popup_at(popover, rect, shrink=None):
    """Zeigt das Popover an der Stelle rect (Gdk.Rectangle in Koordinaten seines Elternwidgets).

    Der Aufruf erfolgt erst im Leerlauf, also nachdem GTK die Mausereignisse des Klicks (Auswahl,
    Fokus, Gesten der Liste) fertig verarbeitet hat. Öffnet man das Popover mitten im Ereignis,
    kann GTK den "aktiv"-Zustand von Widgets nicht sauber verbuchen ("Broken accounting of
    active state").

    shrink: Gtk.ScrolledWindow im Popover, der bei wenig Platz niedriger wird. Ist ein Popover zu hoch für den Platz
    über oder unter der Stelle, schließt GTK es sofort wieder, ohne Meldung.
    """
    def show():
        if shrink is not None:
            root = popover.get_parent().get_root()
            ok, point = popover.get_parent().compute_point(root, Graphene.Point().init(rect.x, rect.y))
            space = max(point.y, root.get_height() - point.y) if ok else root.get_height() / 2
            vertical = Gtk.Orientation.VERTICAL
            shrink.set_max_content_height(-1)
            rest = popover.get_child().measure(vertical, -1)[1] - shrink.measure(vertical, -1)[1]
            shrink.set_max_content_height(max(int(space) - rest - POPOVER_EDGE, 60))
        popover.set_pointing_to(rect)
        popover.popup()
        return GLib.SOURCE_REMOVE

    GLib.idle_add(show, priority=GLib.PRIORITY_HIGH_IDLE)        # vor dem Zeichnen (siehe audioengine.NOTIFY)


def check_list(checks, columns=1):
    """Haken für ein Popover in Spalten, von oben nach unten gelesen; als shrink für popup_at."""
    grid = Gtk.Grid(column_spacing=18)
    rows = -(-len(checks) // columns)
    for i, check in enumerate(checks):
        grid.attach(check, i // rows, i % rows, 1, 1)
    return Gtk.ScrolledWindow(child=grid, hscrollbar_policy=Gtk.PolicyType.NEVER, propagate_natural_height=True,
                              propagate_natural_width=True)


def enable_header_drag(view, fill=None):
    """Verschieben und Breite ändern am Kopf einer Gtk.ColumnView, wie man es erwartet.

    Breite: GTK verteilt freien Platz bei jeder Bewegung neu auf die Spalten mit „expand“; die
    gezogene Kante springt dann von der Maus weg, oder andere Spalten wandern. Deshalb werden beim
    Anfassen alle Spalten in ihrer jetzigen Breite festgehalten. Beim Loslassen darf fill wieder den
    Rest füllen, wenn keiner übrig ist (dann wächst sie mit dem Fenster); sonst bleibt er leer.

    Verschieben: Spalten einer Gtk.ColumnView lassen sich am Kopf verschieben – auch dort, wo GTK es selbst
    verhindert: Unter Windows (GTK 4.24) beansprucht der Spaltentitel den Klick schon beim Drücken,
    und das bricht das eben begonnene Ziehen ab. Abgeschaltet wird nur dieses Beanspruchen; Sortieren
    per Klick bleibt, wie es ist."""
    header = view.get_first_child()
    while header is not None and isinstance(header, Gtk.ListView):
        header = header.get_next_sibling()
    if header is None:
        return
    pressed = GObject.signal_lookup("pressed", Gtk.GestureClick)

    def controllers(widget, kind):
        found = widget.observe_controllers()
        return [c for c in (found.get_item(i) for i in range(found.get_n_items())) if isinstance(c, kind)]

    claimed, resizing = [False], [False]

    def on_state(_gesture, _sequence, state):
        claimed[0] = state == Gtk.EventSequenceState.CLAIMED

    def columns():
        found = view.get_columns()
        return [found.get_item(i) for i in range(found.get_n_items())]

    def hold_widths():
        """Alle Spalten auf ihre jetzige Breite festlegen."""
        titles = []
        title = header.get_first_child()
        while title is not None:
            if title.get_visible():
                ok, box = title.compute_bounds(header)
                if ok:
                    titles.append((box.get_x(), round(box.get_width())))
            title = title.get_next_sibling()
        visible = [c for c in columns() if c.get_visible()]
        if len(titles) != len(visible):
            return
        titles.sort()                            # die Kinder stehen nicht immer in Spaltenfolge
        flexible = [c for c in visible if c.get_expand()]
        for column, (_x, width) in zip(visible, titles):
            if column not in flexible and column.get_fixed_width() > 0:
                continue
            if flexible == [column]:             # genauer als der Titel, der nie schmaler als sein Text wird
                rest = view.get_width() - sum(c.get_fixed_width() for c in visible if c is not column)
                width = max(rest, column.get_fixed_width(), 1)
            column.set_fixed_width(width)
        for column in columns():
            if column.get_expand():
                if column.get_fixed_width() <= 0:              # ausgeblendet, noch ohne Breite
                    column.set_fixed_width(180)
                column.set_expand(False)

    def on_end(_gesture, _x, _y):
        claimed[0] = False
        if not resizing[0]:
            return
        resizing[0] = False
        used = sum(c.get_fixed_width() for c in columns() if c.get_visible())
        if fill is not None and used >= view.get_width():
            fill.set_expand(True)

    def on_begin(_gesture, _x, _y):
        # GTK beansprucht die Geste schon beim Drücken nur, wenn eine Spaltenkante getroffen ist
        resizing[0] = claimed[0]
        if resizing[0]:
            hold_widths()
            return
        # läuft vor der Geste des Titels; jedes Mal, weil GTK die Titel beim Verschieben neu anlegt
        title = header.get_first_child()
        while title is not None:
            for click in controllers(title, Gtk.GestureClick):
                if getattr(click, "_b2b_unclaimed", False):
                    continue
                click._b2b_unclaimed = True
                handler = GObject.signal_handler_find(click, GObject.SignalMatchType.ID, pressed, 0,
                                                      None, None, None)
                if handler:
                    GObject.signal_handler_block(click, handler)
            title = title.get_next_sibling()

    for gesture in controllers(header, Gtk.GestureDrag):
        gesture.connect("sequence-state-changed", on_state)
        gesture.connect("drag-begin", on_begin)
        gesture.connect("drag-end", on_end)


def row_of(widget):
    """Die Listenzeile (CSS-Knoten "row") zu einem Widget darin, sonst das Widget selbst."""
    w = widget
    while w is not None and w.get_css_name() != "row":
        w = w.get_parent()
    return widget if w is None else w


class DropIndicator:
    """Merkt sich, welches Widget gerade eine Drop-Markierung (CSS-Klasse) trägt."""

    def __init__(self):
        self._widget = None
        self._css = None

    def show(self, widget, css):
        if widget is self._widget and css == self._css:
            return
        self.clear()
        widget.add_css_class(css)
        self._widget, self._css = widget, css

    def clear(self):
        if self._widget is not None:
            self._widget.remove_css_class(self._css)
        self._widget = self._css = None

def text_drop_target(action):
    """DropTarget für Texte aus der App selbst (Track-Kennungen), der Dateien durchlässt.

    Ein Dateimanager bietet Dateien auch als Text an. Ohne diesen Filter fängt ein Text-Ziel
    (Tabelle, Source-Liste) den Drop ab, lehnt ihn ab, und das Fenster bekommt ihn nie zum
    Importieren."""
    drop = Gtk.DropTarget.new(GObject.TYPE_STRING, action)
    drop.connect("accept", _accept_without_files)
    return drop


def _accept_without_files(target, drop):
    formats = drop.get_formats()
    if formats.contain_gtype(Gdk.FileList) or formats.contain_mime_type("text/uri-list"):
        return False
    return formats.match(target.get_formats())
