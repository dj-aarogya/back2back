"""Vorschläge beim Eintippen: was in anderen Tracks schon steht (gegen Tippfehler und doppelte Schreibweisen).

Der untere Teil zeigt sie als kleine Liste unter dem Textfeld: ↓/↑ wählen, Eingabe oder Tab übernimmt, Esc
schließt nur die Liste. Ohne gewählte Zeile wirkt die Eingabetaste wie sonst (Sichern).
"""
import difflib
import unicodedata
from collections import Counter

LIMIT = 8
MIN_SIMILAR = 4                         # so viele Zeichen, bevor auch ähnlich Geschriebenes erscheint
_tracks = [lambda: ()]                  # Funktion, die alle Tracks liefert (siehe use)

PEOPLE = ("artist", "album_artist", "artists")
LISTS = {"genre": "genre_list", "tags": "tag_list"}
COPY_FIELDS = ("label", "merchant", "location", "media_condition", "sleeve_condition")
FIELDS = (*PEOPLE, "album", *LISTS, *COPY_FIELDS)


def use(tracks):
    """tracks(): alle Tracks der Mediathek."""
    _tracks[0] = tracks


def values(name):
    """Counter der vorhandenen Einträge für ein Feld des Track- oder Exemplar-Formulars."""
    found = Counter()
    for track in _tracks[0]():
        if name in PEOPLE:                      # Künstler sind Künstler, egal in welchem Feld
            found.update({track.artist, track.album_artist, *track.artist_list()})
        elif name in LISTS:
            found.update(set(getattr(track, LISTS[name])()))
        elif name in COPY_FIELDS:
            found.update({getattr(copy, name) for copy in track.copies})
        else:
            found[getattr(track, name)] += 1
    del found[""]
    return found


def fold(text):
    """Kleinschreibung ohne Akzente: „Björk“ -> „bjork“."""
    text = unicodedata.normalize("NFKD", text.casefold())
    return " ".join("".join(c for c in text if not unicodedata.combining(c)).split())


class Index:
    """Einträge eines Feldes zum schnellen Suchen."""

    def __init__(self, counts):
        self._entries = [(fold(text), text, count) for text, count in counts.items()]

    def find(self, typed, limit=LIMIT):
        """[(Eintrag, Anzahl)], das Passendste zuerst: am Anfang, am Wortanfang, irgendwo, ähnlich geschrieben."""
        query = fold(typed)
        if not query:
            return []
        ranked = []
        for key, text, count in self._entries:
            if query in key:
                rank = 0 if key.startswith(query) else 1 if f" {query}" in key else 2
                ranked.append((rank, -count, key, text, count))
        if len(query) >= MIN_SIMILAR and len(ranked) < limit:
            ranked += self._similar(query, {row[2] for row in ranked})
        ranked.sort()
        out = [row[3:] for row in ranked[:limit]]
        return [] if [text for text, _count in out] == [typed.strip()] else out

    def _similar(self, query, known):
        matcher = difflib.SequenceMatcher(autojunk=False)
        matcher.set_seq2(query)
        letters, out = set(query), []
        for key, text, count in self._entries:
            if key in known or abs(len(key) - len(query)) > 2 + len(query) // 5 \
                    or len(letters & set(key)) < 0.7 * len(letters):
                continue
            matcher.set_seq1(key)
            if matcher.quick_ratio() >= 0.8 and matcher.ratio() >= 0.8:
                out.append((3, -matcher.ratio(), key, text, count))
        return out


# ---------- Anzeige ----------
def attach(entry, name, cache, many=False):
    """Vorschläge für ein Gtk.Entry. cache: dict für die Einträge je Feld, solange das Formular offen ist.
    many: Im Feld stehen mehrere Einträge mit Semikolon; ergänzt wird der letzte."""
    if name in FIELDS:
        _Popup(entry, name, cache, many)


class _Popup:
    DELAY = 90                          # ms: erst suchen, wenn beim Tippen kurz Ruhe ist

    def __init__(self, entry, name, cache, many):
        from gi.repository import Gtk
        self._gtk, self._entry, self._name, self._cache = Gtk, entry, name, cache
        self._many = many
        self._popover = self._list = None
        self._timer, self._setting = 0, False
        entry.connect("changed", self._on_changed)
        keys = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", self._on_key)
        entry.add_controller(keys)
        focus = Gtk.EventControllerFocus()
        focus.connect("leave", lambda _c: self.hide())
        entry.add_controller(focus)
        entry.connect("unmap", lambda _e: self.hide())
        entry._b2b_suggest = self       # lebt so lange wie das Feld (und für Tests)

    def _on_changed(self, _entry):
        from gi.repository import GLib
        if self._setting or not self._entry.get_state_flags() & self._gtk.StateFlags.FOCUS_WITHIN:
            return
        if self._timer:
            GLib.source_remove(self._timer)
        self._timer = GLib.timeout_add(self.DELAY, self._search)

    def _search(self):
        self._timer = 0
        if self._name not in self._cache:
            self._cache[self._name] = Index(values(self._name))
        self.show(self._cache[self._name].find(self._parts()[1]))
        return False

    def _parts(self):
        """(was davor bleibt, der Eintrag, an dem gerade geschrieben wird)."""
        text = self._entry.get_text()
        if self._many and ";" in text:
            before, _sep, last = text.rpartition(";")
            return before + "; ", last
        return "", text

    def show(self, found):
        Gtk = self._gtk
        if not found:
            self.hide()
            return
        if self._popover is None:
            self._list = Gtk.ListBox(can_focus=False)
            self._list.connect("row-activated", lambda _l, row: self.take(row))
            self._popover = Gtk.Popover(autohide=False, has_arrow=False, can_focus=False, halign=Gtk.Align.START,
                                        position=Gtk.PositionType.BOTTOM, child=self._list)
            self._popover.set_parent(self._entry)
        self._list.remove_all()
        for text, count in found:
            row = Gtk.Box(spacing=16, margin_start=4, margin_end=4)
            row.append(Gtk.Label(label=text, xalign=0, hexpand=True, ellipsize=3, max_width_chars=48))
            row.append(Gtk.Label(label=str(count), css_classes=["dim-label"]))
            row = Gtk.ListBoxRow(child=row, focusable=False)
            row.text = text
            self._list.append(row)
        self._list.unselect_all()
        self._popover.set_size_request(max(200, self._entry.get_width()), -1)
        self._popover.popup()

    def hide(self):
        from gi.repository import GLib
        if self._timer:
            GLib.source_remove(self._timer)
            self._timer = 0
        if self._popover is not None:
            popover, self._popover = self._popover, None
            popover.popdown()
            popover.unparent()

    def take(self, row):
        self._setting = True
        self._entry.set_text(self._parts()[0] + row.text)
        self._setting = False
        self._entry.set_position(-1)
        self.hide()

    def _on_key(self, _controller, key, _code, _state):
        from gi.repository import Gdk
        if self._popover is None:
            return False
        row = self._list.get_selected_row()
        if key in (Gdk.KEY_Down, Gdk.KEY_Up):
            index = (row.get_index() if row else -1) + (1 if key == Gdk.KEY_Down else -1)
            target = self._list.get_row_at_index(index) if index >= 0 else None
            if target is not None or index < 0:
                self._list.select_row(target)
            return True
        if key == Gdk.KEY_Escape:
            self.hide()
            return True
        if row is not None and key in (Gdk.KEY_Return, Gdk.KEY_KP_Enter, Gdk.KEY_Tab):
            self.take(row)
            return key != Gdk.KEY_Tab           # Tab geht danach zum nächsten Feld
        return False
