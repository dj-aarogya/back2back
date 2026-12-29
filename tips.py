"""Tooltips ausführlich, kurz oder gar nicht (Einstellung „Anzeige → Tooltips“).

Die Programmteile setzen ihre Tooltips wie gewohnt (tooltip_text=…, set_tooltip_text). Kurz vor dem
Anzeigen ruft GTK auf dem Widget „query-tooltip“ auf; ein Emission-Hook auf diesem Signal ersetzt
den Text dann je nach Modus:
    "full"   der ganze Text
    "short"  nur der erste Satzteil (bis „;“, „:“, „.“ oder „–“) und das Tastenkürzel;
             reine Bedienhilfen (HELP_ATTR, z. B. an den Wellenformen) entfallen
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
_KEY_PLACEHOLDER = re.compile(r"\{key:(\w+)\}")      # im Text: aktuelle Taste einer Aktion
_CLAUSE_END = re.compile(r"(;\s|:\s|\.\s|\s–\s|\s—\s|\n)")

_state = {"mode": "full", "keys": None, "installed": False}
# Die Angaben hängen als Attribute am Widget: PyGObject hält ein Python-Objekt mit eigenen Attributen
# so lange wie das Widget am Leben (ohne sie kann get_first_child() ein neues liefern, und eine
# schwache Referenz wäre weg).
ACTION_ATTR = "_b2b_tip_action"             # Name der Aktion (Tastenkürzel)
TEXT_ATTR = "_b2b_tip_texts"                # (ganzer Text, angezeigter Text)
HELP_ATTR = "_b2b_tip_help"                 # True: reine Bedienhilfe, entfällt bei „Kurz“
_touched = weakref.WeakSet()                # Widgets mit geändertem Text (für restore)


# Bedienelemente für Beatgrid und Loops (Deck-Details): Beschriftung -> Text
GRID_TIPS = {
    "◀ Beat": "Einen Beat zurück", "Beat ▶": "Einen Beat vor",
    "◀ Takt": "Einen Takt (4 Beats) zurück", "Takt ▶": "Einen Takt (4 Beats) vor",
    "Rückgängig": "Letzte Änderung an Beatgrid oder Cues zurücknehmen",
    "Wiederholen": "Zurückgenommene Änderung wiederholen",
    "BPM ½": "BPM halbieren: wenn die Analyse das doppelte Tempo erkannt hat",
    "BPM 2×": "BPM verdoppeln: wenn die Analyse das halbe Tempo erkannt hat",
    "Tap": "Tap-Tempo: mehrmals im Takt klicken, daraus werden die BPM ermittelt",
    "Analysieren": "Tempo und Raster analysieren: ein festes Tempo für den ganzen Track "
                   "(elektronische Musik)",
    "Dynamisch analysieren": "Tempo und Raster analysieren: das Tempo darf schwanken "
                             "(live gespielte Musik, Disco, Funk)",
    "Raster löschen": "Beatgrid entfernen",
    "Tonart analysieren": "Tonart des Tracks bestimmen",
    "−10 ms": "Raster 10 ms früher", "−1 ms": "Raster 1 ms früher",
    "+1 ms": "Raster 1 ms später", "+10 ms": "Raster 10 ms später",
    "Takt 1 hier": "Taktanfang an die Abspielposition: das Raster wird so verschoben, dass genau hier der erste "
                   "Schlag eines Takts liegt",
    "Loop-In": "Loop-Anfang an der Abspielposition setzen",
    "Loop-Out": "Loop-Ende setzen; mit gesetztem Anfang startet der Loop",
    "Loop an/aus": "Loop an/aus: Auto-Loop mit der eingestellten Länge",
    "Loop ½": "Loop halbieren", "Loop 2×": "Loop verdoppeln",
    "Loop ◀": "Loop um eine Länge nach links verschieben",
    "Loop ▶": "Loop um eine Länge nach rechts verschieben",
    "Reloop": "Letzten Loop erneut starten",
    "◀ M": "Voriger Memory-Cue", "M ▶": "Nächster Memory-Cue",
    "Memory-Cue": "Memory-Cue setzen; löschen, wenn auf Memory-Cue pausiert",
}
SNAP_TIP = ("Auf Beat einrasten: Cues und Loops landen auf dem nächsten Beat, beim Laden steht der "
            "Track am ersten Cue; gilt für beide Decks")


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
    setattr(widget, ACTION_ATTR, action)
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
    for widget in list(_touched):
        full, shown = getattr(widget, TEXT_ATTR)
        delattr(widget, TEXT_ATTR)
        if widget.get_tooltip_text() in (shown, None):
            widget.set_tooltip_text(full)
    _touched.clear()


def _lookup(action):
    try:
        return _state["keys"](action) or "—"
    except Exception:
        return "—"


def _key_for(widget):
    action = getattr(widget, ACTION_ATTR, None)
    if action is None or _state["keys"] is None:
        return None
    try:
        return _state["keys"](action) or ""
    except Exception:                                   # Kürzel-Verwaltung noch nicht bereit
        return None


def _on_query(widget, *_args):
    """Emission-Hook: läuft vor GTKs eigener Anzeige; True = Hook bleibt aktiv."""
    current = widget.get_tooltip_text()
    known = getattr(widget, TEXT_ATTR, None)
    if known is not None and current == known[1]:
        full = known[0]
    elif current:
        full = current
    else:
        return True
    key = _key_for(widget)
    text = full                                         # {key:aktion} -> aktuelle Taste (full bleibt roh)
    if _state["keys"] is not None:
        text = _KEY_PLACEHOLDER.sub(lambda m: _lookup(m.group(1)), full)
    shown = {"full": lambda: full_text(text, key), "short": lambda: short_text(text, key),
             "off": lambda: None}[_state["mode"]]()
    if _state["mode"] == "short" and (shown == _label_of(widget) or getattr(widget, HELP_ATTR, False)):
        shown = None                                    # wiederholt nur die Beschriftung oder ist nur ausführlich nützlich
    if shown != current:
        setattr(widget, TEXT_ATTR, (full, shown))
        _touched.add(widget)
        widget.set_tooltip_text(shown)                  # None: GTK zeigt nichts an
    return True


def _label_of(widget):
    try:
        return widget.get_label() if hasattr(widget, "get_label") else None
    except TypeError:
        return None


def install():
    """Den Hook einmal einrichten (nach Gtk-Init)."""
    if _state["installed"]:
        return
    from gi.repository import GObject, Gtk
    Gtk.Label()                                         # Widget-Klasse initialisieren (Signal bekannt)
    GObject.add_emission_hook(Gtk.Widget, "query-tooltip", _on_query)
    _state["installed"] = True
