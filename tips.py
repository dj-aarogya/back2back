"""Tooltips ausführlich, kurz oder gar nicht (Einstellung „Anzeige → Tooltips“).

Die Programmteile setzen ihre Tooltips wie gewohnt (tooltip_text=…, set_tooltip_text). Kurz vor dem
Anzeigen ruft GTK auf dem Widget „query-tooltip“ auf; ein Emission-Hook auf diesem Signal ersetzt
den Text dann je nach Modus:
    "full"   der ganze Text
    "short"  nur der erste Satzteil (bis „;“, „:“, „.“ oder „–“) und das Tastenkürzel
    "off"    kein Tooltip

Tastenkürzel: bind(widget, aktion) verknüpft ein Bedienelement mit einer Aktion der
Tastenkürzel-Verwaltung; der Tooltip nennt dann immer die aktuell eingestellte Taste (statt einer
im Text fest eingetragenen wie „(L)“). Ohne Verknüpfung bleibt eine im Text genannte Taste stehen.
Ohne GTK-Abhängigkeit in der Textlogik (short_text, full_text), damit sie testbar ist.
"""
import re
import weakref

MODES = (("full", "Ausführlich"), ("short", "Kurz (Name und Tastenkürzel)"), ("off", "Aus"))
MODE_KEYS = [key for key, _label in MODES]
SETTING = "tooltips"

# Taste in Klammern, wie sie in Tooltips steht: „(L)“, „(,)“, „(Strg+F)“, „(Umschalt+Alt+←)“, „(F1)“
_KEY = r"(?:(?:Strg|Alt|Umschalt|Super)\+)*(?:[A-Za-z0-9,.+\-←→↑↓]|F\d{1,2}|Leertaste|Esc|Eingabe|Entf)"
_KEY_IN_TEXT = re.compile(r"\s*\((" + _KEY + r")\)")
_CLAUSE_END = re.compile(r"(;\s|:\s|\.\s|\s–\s|\s—\s|\n)")

_state = {"mode": "full", "keys": None, "installed": False}
_actions = weakref.WeakKeyDictionary()      # Widget -> Name der Aktion (Tastenkürzel)
_texts = weakref.WeakKeyDictionary()        # Widget -> (ganzer Text, angezeigter Text)


# ---------- Text ----------
def split_key(text):
    """(Text ohne die genannte Taste, Taste oder "")."""
    match = _KEY_IN_TEXT.search(text or "")
    if not match:
        return text or "", ""
    return (text[:match.start()] + text[match.end():]).strip(), match.group(1)


def _first_clause(text):
    match = _CLAUSE_END.search(text)
    return (text[:match.start()] if match else text).strip().rstrip(".")


def full_text(text, key=None):
    """Ganzer Text; ist key gesetzt (aktuelle Taste der verknüpften Aktion), steht sie hinter dem
    ersten Satzteil statt einer im Text fest eingetragenen."""
    if key is None:
        return text
    rest, _old = split_key(text)
    if not key:
        return rest
    match = _CLAUSE_END.search(rest)
    head, tail = (rest[:match.start()], rest[match.start():]) if match else (rest, "")
    return f"{head} ({key}){tail}"


def short_text(text, key=None):
    """Erster Satzteil und Taste (key: aktuelle Taste; None = die im Text genannte)."""
    rest, named = split_key(text)
    key = named if key is None else key
    head = _first_clause(rest) or rest
    return f"{head} ({key})" if key else head


# ---------- Anbindung an GTK ----------
def bind(widget, action):
    """Bedienelement mit einer Aktion der Tastenkürzel-Verwaltung verknüpfen; gibt widget zurück."""
    _actions[widget] = action
    return widget


def set_key_lookup(lookup):
    """lookup(aktion) -> Taste(n) als Text ("" = keine)."""
    _state["keys"] = lookup


def mode():
    return _state["mode"]


def set_mode(new_mode):
    """Modus wechseln; schon angefasste Widgets bekommen ihren ganzen Text zurück."""
    new_mode = new_mode if new_mode in MODE_KEYS else "full"
    if new_mode == _state["mode"]:
        return
    _state["mode"] = new_mode
    restore()


def restore():
    for widget, (full, shown) in list(_texts.items()):
        if widget.get_tooltip_text() in (shown, None):
            widget.set_tooltip_text(full)
    _texts.clear()


def _key_for(widget):
    action = _actions.get(widget)
    if action is None or _state["keys"] is None:
        return None
    try:
        return _state["keys"](action) or ""
    except Exception:                                   # Kürzel-Verwaltung noch nicht bereit
        return None


def _on_query(widget, *_args):
    """Emission-Hook: läuft vor GTKs eigener Anzeige; True = Hook bleibt aktiv."""
    current = widget.get_tooltip_text()
    known = _texts.get(widget)
    if known is not None and current == known[1]:
        full = known[0]
    elif current:
        full = current
    else:
        return True
    key = _key_for(widget)
    shown = {"full": lambda: full_text(full, key), "short": lambda: short_text(full, key),
             "off": lambda: None}[_state["mode"]]()
    if shown != current:
        _texts[widget] = (full, shown)
        widget.set_tooltip_text(shown)                  # None: GTK zeigt nichts an
    return True


def install():
    """Den Hook einmal einrichten (nach Gtk-Init)."""
    if _state["installed"]:
        return
    from gi.repository import GObject, Gtk
    Gtk.Label()                                         # Widget-Klasse initialisieren (Signal bekannt)
    GObject.add_emission_hook(Gtk.Widget, "query-tooltip", _on_query)
    _state["installed"] = True
