"""Tastenkürzel des Hauptfensters.

Die Kürzel gelten nur, solange kein Textfeld den Fokus hat; in Eingabefeldern (auch beim Umbenennen
in der Seitenleiste) tippt man ganz normal. SHORTCUTS enthält die Standardbelegung; was der Nutzer
geändert hat, steht in den Einstellungen ("shortcuts": Aktion -> Tasten) und gewinnt. Tasten stehen
in der GTK-Schreibweise, z. B. "<Shift>1", "odiaeresis" (ö). Die ShortcutManager-Klasse hängt die
Kürzel an das Fenster und lässt sie sich zur Laufzeit ändern; ShortcutPanel ist die Seite in den Einstellungen dazu.
"""
import sys

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, Gtk

import playlog

# (Beschriftung, Tasten, Aktion). Mehrere Tasten für dieselbe Aktion sind gleichwertig.
SHORTCUTS = [
    ("Abspielen / Pause", ["space"], "play_pause"),
    ("Stopp", [], "stop"),
    ("Cue-Taste (Cue setzen / zum Cue springen / abspielen)", ["c"], "cue_button"),
    # Feste Tasten je Deck, unabhängig von der Deck-Wahl (wie zwei CDJs: Cue über Play)
    ("Cue Deck A", ["r"], "cue_a"),
    ("Abspielen / Pause Deck A", ["f"], "play_a"),
    ("Cue Deck B", ["t"], "cue_b"),
    ("Abspielen / Pause Deck B", ["g"], "play_b"),
    ("Memory-Cue setzen", ["m"], "memory_add"),
    ("Voriger Memory-Cue", ["comma"], "memory_prev"),
    ("Nächster Memory-Cue", ["period"], "memory_next"),
    ("Hot Cue A–H setzen oder springen", [str(n) for n in range(1, 9)], "hot_cue"),
    ("Hot Cue A–H löschen", [f"<Shift>{n}" for n in range(1, 9)], "hot_cue_delete"),
    ("Loop an/aus (Auto-Loop)", ["l"], "loop_toggle"),
    ("Loop-In setzen", ["i"], "loop_in"),
    ("Loop-Out setzen (startet den Loop)", ["o"], "loop_out"),
    ("Loop halbieren", ["j"], "loop_halve"),
    ("Loop verdoppeln", ["k"], "loop_double"),
    ("Loop nach links verschieben", ["<Control>Left"], "loop_left"),
    ("Loop nach rechts verschieben", ["<Control>Right"], "loop_right"),
    ("Letzten Loop erneut starten", ["<Shift>l"], "reloop"),
    ("Beat zurück", ["<Alt>Left"], "beat_back"),
    ("Beat vor", ["<Alt>Right"], "beat_forward"),
    ("Takt zurück", ["<Alt><Shift>Left"], "bar_back"),
    ("Takt vor", ["<Alt><Shift>Right"], "bar_forward"),
    ("Tap-Tempo", ["<Shift>t"], "tap"),
    ("Takt 1 hier (Raster an die Abspielposition)", ["<Shift>g"], "downbeat"),
    ("Auf Beat einrasten an/aus (beide Decks)", ["q"], "snap"),
    ("Keylock an/aus (angewähltes Deck)", ["<Shift>k"], "keylock"),
    ("Passend zum laufenden Deck an/aus", ["<Shift>p"], "match"),
    ("Sync des aktiven Decks an/aus", ["s"], "sync"),
    ("Details des aktiven Decks ein-/ausblenden (Bearbeiten-Modus)", ["d"], "toggle_deck"),
    ("Decks minimieren / groß zeigen", ["<Shift>d"], "minimize_decks"),
    ("Ein Deck / zwei Decks", ["<Shift>x"], "two_decks"),
    ("Markierten Track in Deck A laden", ["<Shift>a"], "load_a"),
    ("Markierten Track in Deck B laden", ["<Shift>b"], "load_b"),
    ("Aktives Deck wechseln (A/B)", ["x"], "switch_deck"),
    ("Wellenform hineinzoomen", ["plus"], "zoom_in"),
    ("Wellenform herauszoomen", ["minus"], "zoom_out"),
    ("Rückgängig", ["<Control>z"], "undo"),
    ("Wiederholen", ["<Control><Shift>z"], "redo"),
    ("Tastenkürzel anzeigen", ["F1"], "help"),
    ("Eigenschaften der markierten Tracks bearbeiten", ["<Control>i"], "edit_tracks"),
    ("Etiketten drucken", ["<Control>p"], "labels"),
    ("Einstellungen öffnen", ["<Control>comma"], "preferences"),
    # Menüs der Kopfleiste (Experteneinstellung; die Kürzel stehen auch in den Menüs)
    ("Dateien importieren", ["<Control>o"], "import_files"),
    ("Ordner importieren", ["<Control><Shift>o"], "import_folders"),
    ("Import-Ordner übernehmen", [], "take_purchases"),
    ("Neuer Track", ["<Control>n"], "new_track"),
    ("Mit Rekordbox abgleichen", [], "sync_rekordbox"),
    ("Mit Traktor abgleichen", [], "sync_traktor"),
    ("Mit iTunes abgleichen", [], "sync_itunes"),
    ("Mit Mixxx abgleichen", [], "sync_mixxx"),
    ("Mit Tidal abgleichen", [], "sync_tidal"),
    ("Mit Navidrome abgleichen", [], "sync_navidrome"),
    ("Discogs-Sammlung übernehmen", [], "sync_discogs"),
    ("Titelpositionen von Discogs holen", [], "discogs_positions"),
    ("Im Netzwerk abgleichen", [], "sync_network"),
    ("Datei-Tags neu einlesen", [], "read_tags"),
    ("Fehlende Dateien suchen", [], "find_missing"),
    ("Auf USB-Stick (Pioneer) exportieren", [], "export_usb"),
    ("Playlists als M3U exportieren", [], "export_m3u"),
    ("Playlists als iTunes-XML exportieren", [], "export_itunes"),
]

# macOS: Befehlstaste (⌘, in GTK „Meta“) statt Strg, wie Mac-Programme es gewohnt sind
MAC = sys.platform == "darwin"
PRIMARY = "<Meta>" if MAC else "<Control>"
if MAC:
    SHORTCUTS = [(d, [k.replace("<Control>", PRIMARY) for k in keys], n) for d, keys, n in SHORTCUTS]


def primary(key):
    """Kürzel mit der Haupt-Modifikatortaste: „<Control>f“, unter macOS „<Meta>f“ (⌘F)."""
    return PRIMARY + key

# Aktionen der Menüs -> Programmteil (firstrun.PARTS) oder None; ungenutzte Teile: Kürzel ohne Wirkung
MENU = {"import_files": None, "import_folders": None, "take_purchases": "purchases",
        "new_track": None, "sync_rekordbox": "rekordbox",
        "sync_traktor": "traktor", "sync_itunes": "itunes",
        "sync_mixxx": "mixxx", "sync_tidal": "tidal", "sync_navidrome": "navidrome",
        "sync_network": "network", "find_missing": None, "read_tags": None, "sync_discogs": None,
        "discogs_positions": None, "export_usb": "usb", "export_m3u": None, "export_itunes": None}

PARTS = {**MENU, "labels": "labels"}         # Aktion -> Programmteil (None: immer da)

# Diese Aktionen gehören zu ganzen Tastengruppen (die Taste bestimmt den Slot) und sind nicht änderbar
FIXED = ("hot_cue", "hot_cue_delete")

# Diese Aktionen brauchen Tastendruck UND Loslassen bzw. die genaue Taste (Umschalt+Zahl); sie laufen
# nicht über den ShortcutController, sondern über einen eigenen Tastendruck-Controller. Ihre
# Funktionen sind Paare (gedrückt, losgelassen); losgelassen darf None sein.
RAW = ("cue_button", "cue_a", "cue_b", "hot_cue", "hot_cue_delete")

# Decks bedienen: gilt auch, während Mediathek und Menüs gesperrt sind (busy). Nicht dabei ist, was
# Tracks lädt, das Beatgrid ändert, zurücknimmt oder Fenster und Bereiche öffnet
PLAYING = ("play_pause", "stop", "cue_button", "cue_a", "cue_b", "play_a", "play_b", "memory_add",
           "memory_prev", "memory_next", "hot_cue", "hot_cue_delete", "loop_toggle", "loop_in", "loop_out",
           "loop_halve", "loop_double", "loop_left", "loop_right", "reloop", "beat_back", "beat_forward",
           "bar_back", "bar_forward", "snap", "keylock", "sync", "switch_deck", "zoom_in", "zoom_out",
           "minimize_decks", "two_decks")

# Diese Aktionen gelten auch, wenn ein Textfeld den Fokus hat (dort haben ihre Tasten keine Bedeutung)
EVERYWHERE = ("preferences",)
# Kürzel für Menüs (MENU, dazu Etiketten und Einstellungen): mit Strg gelten sie auch in Textfeldern


def default_keys(name):
    return next(keys for _d, keys, n in SHORTCUTS if n == name)


class Active:
    """Stellvertreter für das gerade aktive Deck bzw. seinen Player: leitet jeden Zugriff an
    current() weiter, damit die Kürzel immer auf das aktive Deck wirken."""

    def __init__(self, current):
        self._current = current

    def __getattr__(self, name):
        return getattr(self._current(), name)


def make_actions(deck, player, toggle_deck, show_help, open_preferences, open_labels=None,
                 load_deck=None, switch_deck=None, zoom=None, sync=None, menu=None, snap=None,
                 deck_at=None, keylock=None, match=None, minimize=None, two_decks=None, edit=None):
    """Ordnet jeder Aktion eine Funktion zu. Aktionen mit mehreren Tasten bekommen die Taste.
    deck und player dürfen Active-Stellvertreter sein. menu: {Aktion aus MENU: Funktion ohne Argument}.
    deck_at(index): Deck A (0) bzw. B (1) unabhängig von der Deck-Wahl, None wenn nicht sichtbar."""
    menu = menu or {}

    def fixed(index, method):
        def run(key):
            target = deck_at(index) if deck_at else None
            if target is not None:
                getattr(target, method)()
        return run

    def hot(key):
        deck.hot_press(int(key) - 1)

    def hot_delete(key):
        deck.delete_hot_cue(int(key.replace("<Shift>", "")) - 1)

    return {
        "play_pause": lambda key: deck.play_pause(),
        "stop": lambda key: player.stop(),
        "cue_button": (lambda key: deck.cue_press(), lambda key: deck.cue_release()),
        "cue_a": (fixed(0, "cue_press"), fixed(0, "cue_release")),
        "cue_b": (fixed(1, "cue_press"), fixed(1, "cue_release")),
        "play_a": fixed(0, "play_pause"),
        "play_b": fixed(1, "play_pause"),
        "memory_add": lambda key: deck.add_memory_cue(),
        "memory_prev": lambda key: deck.jump_memory(-1),
        "memory_next": lambda key: deck.jump_memory(1),
        "hot_cue": (hot, lambda key: deck.cue_release()),
        "hot_cue_delete": (hot_delete, None),
        "loop_toggle": lambda key: deck.toggle_loop(),
        "loop_in": lambda key: deck.set_loop_in(),
        "loop_out": lambda key: deck.set_loop_out(),
        "loop_halve": lambda key: deck.resize_loop(0.5),
        "loop_double": lambda key: deck.resize_loop(2.0),
        "loop_left": lambda key: deck.move_loop(-1),
        "loop_right": lambda key: deck.move_loop(1),
        "reloop": lambda key: deck.reloop(),
        "beat_back": lambda key: deck.jump_beats(-1),
        "beat_forward": lambda key: deck.jump_beats(1),
        "bar_back": lambda key: deck.jump_beats(-4),
        "bar_forward": lambda key: deck.jump_beats(4),
        "tap": lambda key: deck.tap(),
        "downbeat": lambda key: deck.downbeat_here(),
        "snap": lambda key: snap and snap(),
        "keylock": lambda key: keylock and keylock(),
        "match": lambda key: match and match(),
        "sync": lambda key: sync and sync(),
        "toggle_deck": lambda key: toggle_deck(),
        "load_a": lambda key: load_deck and load_deck(0),
        "load_b": lambda key: load_deck and load_deck(1),
        "minimize_decks": lambda key: minimize and minimize(),
        "two_decks": lambda key: two_decks and two_decks(),
        "switch_deck": lambda key: switch_deck and switch_deck(),
        "zoom_in": lambda key: zoom and zoom(0.8),
        "zoom_out": lambda key: zoom and zoom(1.25),
        "undo": lambda key: deck.undo(),
        "redo": lambda key: deck.redo(),
        "help": lambda key: show_help(),
        "edit_tracks": lambda key: edit and edit(),
        "labels": lambda key: open_labels and open_labels(),
        "preferences": lambda key: open_preferences(),
        **{name: (lambda key, f=menu.get(name): f and f()) for name in MENU},
    }


def _shown(settings, name):
    """Gehört die Aktion zu keinem oder zu einem genutzten Programmteil?"""
    import firstrun                                     # erst hier: firstrun braucht kein shortcuts
    part = PARTS.get(name)
    return part is None or firstrun.used(settings, part)


# ---------- Schreibweise ----------
_KEY_NAMES = {"space": "Leertaste", "comma": ",", "period": ".", "odiaeresis": "Ö",
              "adiaeresis": "Ä", "udiaeresis": "Ü", "Left": "←", "Right": "→", "Up": "↑",
              "Down": "↓", "Return": "Eingabe", "Escape": "Esc", "BackSpace": "Rücktaste",
              "Tab": "Tab", "minus": "-", "plus": "+"}
_MODIFIERS = (("<Control>", "Strg+"), ("<Alt>", "Alt+"), ("<Shift>", "Umschalt+"),
              ("<Super>", "Super+"), ("<Meta>", "Meta+"))
if MAC:                                            # Mac-Schreibweise: ⌃⌥⇧⌘
    _MODIFIERS = (("<Control>", "⌃"), ("<Alt>", "⌥"), ("<Shift>", "⇧"), ("<Meta>", "⌘"),
                  ("<Super>", "⌘"))


def pretty(key):
    """"<Control><Shift>z" -> "Strg+Umschalt+Z"."""
    text = key
    prefix = ""
    for tag, name in _MODIFIERS:
        if tag in text:
            prefix += name
            text = text.replace(tag, "")
    text = _KEY_NAMES.get(text, text.upper() if len(text) == 1 else text)
    return prefix + text


def pretty_keys(keys):
    if not keys:
        return "—"
    if len(keys) > 3:
        return f"{pretty(keys[0])} … {pretty(keys[-1])}"
    return "  oder  ".join(pretty(k) for k in keys)


def canon(key):
    """Kanonische Schreibweise einer Taste, damit "<Shift><Control>z" und "<Control><Shift>z"
    als gleich erkannt werden."""
    try:
        result = Gtk.accelerator_parse(key)
        ok, keyval, mods = result if len(result) == 3 else (True,) + tuple(result)
        if ok and keyval:
            return Gtk.accelerator_name(keyval, mods)
    except Exception:
        pass
    return key


def key_from_event(keyval, keycode, state, layout=0):
    """Taste und Modifikatoren eines Tastendrucks als GTK-Schreibweise ("<Shift>1"); "" bei einem
    reinen Modifikator oder einer ungültigen Kombination."""
    mods = state & (Gdk.ModifierType.SHIFT_MASK | Gdk.ModifierType.CONTROL_MASK
                    | Gdk.ModifierType.ALT_MASK | Gdk.ModifierType.META_MASK)
    base = keyval
    try:                                           # Taste ohne Umschalt ("1" statt "exclam")
        display = Gdk.Display.get_default()
        ok, translated, _group, _level, _consumed = display.translate_key(
            keycode, Gdk.ModifierType(0), layout)
        if ok and translated:
            base = translated
    except Exception:
        pass
    base = Gdk.keyval_to_lower(base)
    if not Gtk.accelerator_valid(base, mods):
        return ""
    return Gtk.accelerator_name(base, mods)


# ---------- Verwaltung ----------
class ShortcutManager:
    """Hängt die Kürzel an das Fenster, liest Änderungen aus den Einstellungen und kann sie zur
    Laufzeit ändern. on_change() wird nach jeder Änderung aufgerufen (z. B. zum Speichern)."""

    def __init__(self, window, actions, settings, on_change=None):
        self.window, self.actions, self.settings, self._on_change = window, actions, settings, on_change
        self._controller = Gtk.ShortcutController()
        self._controller.set_scope(Gtk.ShortcutScope.GLOBAL)
        self._controller.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        window.add_controller(self._controller)
        self._added = []
        self._only = None                             # nur diese Aktionen (None: alle), siehe set_only
        self._held = {}                               # Tastencode -> Funktion beim Loslassen (oder None)
        keys = Gtk.EventControllerKey()
        keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", self._on_key_pressed)
        keys.connect("key-released", self._on_key_released)
        window.add_controller(keys)
        window.connect("notify::is-active", self._on_active_changed)
        self._reload()

    # --- Tabelle ---
    def _overrides(self):
        data = self.settings.get("shortcuts")
        return data if isinstance(data, dict) else {}

    def default_keys(self, name):
        return default_keys(name)

    def table(self):
        """[(Beschriftung, Tasten, Aktion)] mit den Änderungen des Nutzers."""
        overrides = self._overrides()
        rows = []
        for description, keys, name in SHORTCUTS:
            custom = overrides.get(name)
            if name not in FIXED and isinstance(custom, list) and all(isinstance(k, str) for k in custom):
                keys = custom
            rows.append((description, list(keys), name))
        return rows

    def keys_of(self, name):
        return next(keys for _d, keys, n in self.table() if n == name)

    def is_custom(self, name):
        return name in self._overrides()

    def owner_of(self, key, exclude=None):
        """Aktion, die `key` schon belegt (außer `exclude`), sonst None."""
        wanted = canon(key)
        for _description, keys, name in self.table():
            if name != exclude and any(canon(k) == wanted for k in keys):
                return name
        return None

    def description_of(self, name):
        return next(d for d, _k, n in SHORTCUTS if n == name)

    # --- Ändern ---
    def set_keys(self, name, keys):
        if name in FIXED:
            return
        keys = list(dict.fromkeys(keys))
        overrides = dict(self._overrides())
        if [canon(k) for k in keys] == [canon(k) for k in self.default_keys(name)]:
            overrides.pop(name, None)
        else:
            overrides[name] = keys
        if overrides:
            self.settings["shortcuts"] = overrides
        else:
            self.settings.pop("shortcuts", None)
        self._reload()
        if self._on_change:
            self._on_change()

    def assign(self, name, key, add=False):
        current = self.keys_of(name)
        self.set_keys(name, current + [key] if add else [key])

    def remove_key(self, name, key):
        wanted = canon(key)
        self.set_keys(name, [k for k in self.keys_of(name) if canon(k) != wanted])

    def reset(self, name):
        self.set_keys(name, self.default_keys(name))

    def snapshot(self):
        """Stand der Änderungen des Nutzers, für restore()."""
        return {name: list(keys) for name, keys in self._overrides().items()}

    def restore(self, snapshot):
        if snapshot:
            self.settings["shortcuts"] = {name: list(keys) for name, keys in snapshot.items()}
        else:
            self.settings.pop("shortcuts", None)
        self._reload()
        if self._on_change:
            self._on_change()

    def reset_all(self):
        self.settings.pop("shortcuts", None)
        self._reload()
        if self._on_change:
            self._on_change()

    # --- Einhängen ---
    def _allowed(self, name):
        return self._only is None or name in self._only

    def _run(self, name, function, key, everywhere=False):
        if not self._allowed(name):
            return False
        if not everywhere and isinstance(self.window.get_focus(), Gtk.Editable):   # Texteingabe hat Vorrang
            return False
        function(key)
        return True

    # --- Tasten mit Loslassen (RAW) ---
    def _on_key_pressed(self, controller, keyval, keycode, state):
        if keycode in self._held:                      # Tastenwiederholung beim Halten
            return True
        if isinstance(self.window.get_focus(), Gtk.Editable):
            return False
        playlog.note(f"Taste {Gdk.keyval_name(keyval)} (Code {keycode})")
        layout = 0
        event = controller.get_current_event()
        if event is not None and hasattr(event, "get_layout"):
            layout = event.get_layout()
        key = key_from_event(keyval, keycode, state, layout)
        if not key:
            return False
        wanted = canon(key)
        for _description, keys, name in self.table():
            if name not in RAW or not self._allowed(name):
                continue
            for configured in keys:
                if canon(configured) == wanted:
                    press, release = self.actions[name]
                    press(configured)
                    self._held[keycode] = (lambda r=release, k=configured: r(k)) if release else None
                    return True
        return False

    def _on_key_released(self, _controller, _keyval, keycode, _state):
        if keycode in self._held:
            release = self._held.pop(keycode)
            playlog.note(f"Taste mit Code {keycode} losgelassen")
            if release:
                release()

    def set_only(self, names=None):
        """Nur diese Aktionen zulassen (während einer Arbeit im Hintergrund, siehe busy); None: alle."""
        self._only = names

    def _on_active_changed(self, window, _param):
        playlog.note("Fenster aktiv" if window.is_active() else "Fenster nicht mehr aktiv")
        if not window.is_active():                     # Fokus weg: gehaltene Tasten gelten als losgelassen
            self._release_held()

    def _release_held(self):
        held, self._held = self._held, {}
        for release in held.values():
            if release:
                release()

    def _reload(self):
        for shortcut in self._added:
            self._controller.remove_shortcut(shortcut)
        self._added = []
        for _description, keys, name in self.table():
            if name in RAW:
                continue
            function = self.actions[name]
            for key in keys:
                trigger = Gtk.ShortcutTrigger.parse_string(key)
                if trigger is None:
                    continue
                everywhere = name in EVERYWHERE or (
                    (name in MENU or name in ("labels", "edit_tracks")) and ("<Control>" in key or PRIMARY in key))
                action = Gtk.CallbackAction.new(
                    lambda widget, args, n=name, f=function, k=key, e=everywhere: self._run(n, f, k, e))
                shortcut = Gtk.Shortcut.new(trigger, action)
                self._controller.add_shortcut(shortcut)
                self._added.append(shortcut)


def attach(window, keys_of, actions, active):
    """Einige Kürzel des Hauptfensters auch in einem anderen Fenster: actions {Aktion: Funktion(Taste)}, nur solange
    active() gilt und weder ein Textfeld noch eine aufgeklappte Auswahl den Fokus hat. Für Aktionen aus RAW darf es
    ein Paar sein: (gedrückt, losgelassen)."""
    held = {}                                          # Tastencode -> Funktion beim Loslassen (oder None)

    def run(function, key):
        focus = window.get_focus()
        if not active() or isinstance(focus, Gtk.Editable) or focus is not None and focus.get_ancestor(Gtk.Popover):
            return False
        function(key)
        return True

    controller = Gtk.ShortcutController(propagation_phase=Gtk.PropagationPhase.CAPTURE)
    slots = {}                                         # Tasten mit Umschalt+Zahl: wie im ShortcutManager
    for name, function in actions.items():
        for key in keys_of(name):
            if name in RAW:
                slots[canon(key)] = (function, key)
                continue
            trigger = Gtk.ShortcutTrigger.parse_string(key)
            if trigger is not None:
                controller.add_shortcut(Gtk.Shortcut.new(trigger, Gtk.CallbackAction.new(
                    lambda _w, _a, f=function, k=key: run(f, k))))
    window.add_controller(controller)

    def pressed(controller, keyval, keycode, state):
        if keycode in held:                            # Tastenwiederholung beim Halten
            return True
        event = controller.get_current_event()
        layout = event.get_layout() if event is not None and hasattr(event, "get_layout") else 0
        found = slots.get(canon(key_from_event(keyval, keycode, state, layout)))
        if found is None:
            return False
        function, key = found
        press, release = function if isinstance(function, tuple) else (function, None)
        if not run(press, key):
            return False
        held[keycode] = release
        return True

    def released(*codes):
        for code in codes:
            release = held.pop(code, None)
            if release:
                release()
    keys = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.CAPTURE)
    keys.connect("key-pressed", pressed)
    keys.connect("key-released", lambda _c, _keyval, keycode, _state: released(keycode))
    window.add_controller(keys)
    window.connect("notify::is-active", lambda w, _p: w.is_active() or released(*list(held)))


# ---------- Fenster ----------
def show_help_window(parent, manager, on_customize):
    """Fenster mit allen Tastenkürzeln und dem Zugang zum Anpassen."""
    window = Gtk.Window(title="Tastenkürzel", transient_for=parent, modal=True)
    grid = Gtk.Grid(row_spacing=6, column_spacing=24, margin_top=16, margin_bottom=8,
                    margin_start=16, margin_end=16)
    rows = [(d, k, n) for d, k, n in manager.table()
            if _shown(manager.settings, n) and (n not in MENU or k)]
    for row, (description, keys, _name) in enumerate(rows):
        grid.attach(Gtk.Label(label=description, xalign=0), 0, row, 1, 1)
        key_label = Gtk.Label(label=pretty_keys(keys), xalign=0)
        key_label.add_css_class("monospace")
        grid.attach(key_label, 1, row, 1, 1)
    note = Gtk.Label(label="Die Kürzel gelten nicht, solange ein Textfeld den Fokus hat "
                           "(außer Menü-Kürzel mit Strg).",
                     xalign=0, margin_start=16, margin_bottom=8)
    note.add_css_class("dim-label")
    customize = Gtk.Button(label="Anpassen …", halign=Gtk.Align.END,
                           margin_start=16, margin_end=16, margin_bottom=16)

    def open_editor(_button):
        window.close()
        on_customize()

    customize.connect("clicked", open_editor)
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
    box.append(Gtk.ScrolledWindow(child=grid, min_content_height=300, max_content_height=560,
                                  propagate_natural_height=True,
                                  hscrollbar_policy=Gtk.PolicyType.NEVER))
    box.append(note)
    box.append(customize)
    window.set_child(box)
    window.present()


class ShortcutPanel(Gtk.Box):
    """Tastenkürzel ändern (Seite der Einstellungen): je Aktion Ändern (Taste drücken),
    Hinzufügen, Entfernen, Zurücksetzen. Änderungen gelten sofort."""

    def __init__(self, manager, expert_switch=None, part_used=None):
        """expert_switch: die Kürzel der Menüs nur im Expertenmodus zeigen (expert.ExpertSwitch). part_used(Programmteil):
        nach den Haken im Fenster, sonst gelten die gesicherten Einstellungen; nach einer Änderung refresh() rufen."""
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self._manager = manager
        self._part_used = part_used
        hint = Gtk.Label(label="Änderungen gelten sofort; „Abbrechen“ der Einstellungen macht sie "
                               "rückgängig.",
                         xalign=0, wrap=True)
        hint.add_css_class("dim-label")
        self.append(hint)
        self._rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self._menu_rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        heading = Gtk.Label(xalign=0, margin_top=12)
        heading.set_markup("<b>Menüs</b>")
        menu_section = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        menu_section.append(heading)
        menu_section.append(self._menu_rows)
        if expert_switch is not None:
            expert_switch.only(menu_section, lambda: any(manager.is_custom(n) for n in MENU))
            self._expert = expert_switch
        else:
            self._expert = None
        both = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, margin_end=12)
        both.append(self._rows)
        both.append(menu_section)
        self.append(Gtk.ScrolledWindow(child=both, vexpand=True, min_content_height=380,
                                       hscrollbar_policy=Gtk.PolicyType.NEVER))
        reset_all = Gtk.Button(label="Alle auf Standard", halign=Gtk.Align.START)
        reset_all.connect("clicked", lambda _b: (self._manager.reset_all(), self._rebuild()))
        self.append(reset_all)
        self._rebuild()

    def refresh(self):
        self._rebuild()

    def _shown(self, name):
        if self._part_used is None:
            return _shown(self._manager.settings, name)
        return PARTS.get(name) is None or self._part_used(PARTS[name])

    def _rebuild(self):
        for box in (self._rows, self._menu_rows):
            child = box.get_first_child()
            while child is not None:
                following = child.get_next_sibling()
                box.remove(child)
                child = following
        for description, keys, name in self._manager.table():
            if not self._shown(name):
                continue
            row = Gtk.Box(spacing=8)
            row.append(Gtk.Label(label=description, xalign=0, hexpand=True, wrap=True))
            key_label = Gtk.Label(label=pretty_keys(keys), xalign=0, width_chars=22)
            key_label.add_css_class("monospace")
            row.append(key_label)
            if name in FIXED:
                fixed = Gtk.Label(label="fest", width_chars=14, xalign=0)
                fixed.add_css_class("dim-label")
                row.append(fixed)
            else:
                change = Gtk.Button(label="Ändern …", tooltip_text="Ersetzt die Tasten durch eine neue")
                change.connect("clicked", lambda _b, n=name: self._capture(n, add=False))
                add = Gtk.Button(label="＋", tooltip_text="Weitere Taste für diese Aktion")
                add.connect("clicked", lambda _b, n=name: self._capture(n, add=True))
                clear = Gtk.Button(label="✕", tooltip_text="Alle Tasten dieser Aktion entfernen",
                                   sensitive=bool(keys))
                clear.connect("clicked", lambda _b, n=name: self._set(n, []))
                reset = Gtk.Button(label="↺", tooltip_text="Standard wiederherstellen",
                                   sensitive=self._manager.is_custom(name))
                reset.connect("clicked", lambda _b, n=name: (self._manager.reset(n), self._rebuild()))
                for button in (change, add, clear, reset):
                    row.append(button)
            (self._menu_rows if name in MENU else self._rows).append(row)
        if self._expert is not None:
            self._expert.update()                       # eigene Kürzel zeigen die Menüs

    def _set(self, name, keys):
        self._manager.set_keys(name, keys)
        self._rebuild()

    # --- Taste aufnehmen ---
    def _capture(self, name, add):
        window = Gtk.Window(title="Taste drücken", transient_for=self.get_root(), modal=True)
        label = Gtk.Label(
            label=f"Neue Taste für „{self._manager.description_of(name)}“ drücken.\n"
                  "Esc bricht ab.", margin_top=20, margin_bottom=20, margin_start=30, margin_end=30)
        window.set_child(label)
        controller = Gtk.EventControllerKey()
        controller.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)

        def pressed(ctrl, keyval, keycode, state):
            if keyval == Gdk.KEY_Escape:
                window.close()
                return True
            layout = 0
            event = ctrl.get_current_event()
            if event is not None and hasattr(event, "get_layout"):
                layout = event.get_layout()
            key = key_from_event(keyval, keycode, state, layout)
            if not key:                                 # nur Umschalt/Strg/Alt gedrückt
                return True
            window.close()
            self._assign(name, key, add)
            return True

        controller.connect("key-pressed", pressed)
        window.add_controller(controller)
        window.present()

    def _assign(self, name, key, add):
        owner = self._manager.owner_of(key, exclude=name)
        manager = self._manager

        def do():
            manager.assign(name, key, add)
            self._rebuild()

        if owner is None:
            do()
            return
        dialog = Gtk.AlertDialog()
        what = pretty(key)
        owner_text = manager.description_of(owner)
        if owner in FIXED:
            dialog.set_message(f"{what} ist fest belegt")
            dialog.set_detail(f"Die Taste gehört zu „{owner_text}“ und lässt sich nicht ändern.")
            dialog.set_buttons(["OK"])
            dialog.show(self.get_root())
            return
        dialog.set_message(f"{what} ist schon belegt")
        dialog.set_detail(f"Die Taste gehört zu „{owner_text}“. Umbelegen nimmt sie dort weg.")
        dialog.set_buttons(["Abbrechen", "Umbelegen"])
        dialog.set_cancel_button(0)
        dialog.set_default_button(0)

        def chosen(dlg, result):
            try:
                index = dlg.choose_finish(result)
            except Exception:
                return
            if index == 1:
                manager.remove_key(owner, key)
                do()

        dialog.choose(self.get_root(), None, chosen)