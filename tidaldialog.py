"""Fenster zum Tidal-Abgleich: Auswahl der Listen, Vorschau, Anwenden (siehe tidal.py)."""
import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk, GLib, Pango

import busy
import tidal
from synccards import FETCH, SEND, Row, SyncShell, button_row, card, choose_button, column, label, pair


class ProgressPanel(busy.ProgressPanel):
    """Anzeige „Tidal“ mit Abbrechen, solange im Hintergrund geladen wird."""

    def __init__(self, text):
        super().__init__("Tidal")
        self._text.set_ellipsize(Pango.EllipsizeMode.NONE)
        self._text.set_wrap(True)
        self.update(text, None)

    def set_text(self, text):
        self.update(text, None)
        return GLib.SOURCE_REMOVE


def rows(settings, on_change=None, choose_lists=None, choose=None):
    """Die drei Zeilen der beiden Karten, {Einstellung: Zeile} (auch in den Einstellungen)."""
    chosen = "was im Abgleich-Fenster ausgewählt ist"
    return {tidal.PULL_SETTING: Row("Playlists und Lieblingstracks", chosen, settings.get(tidal.PULL_SETTING, True),
                                    on_change, extra=choose_lists,
                                    tooltip="Ausgeschaltet bleibt „Abgleich → Tidal“, wie es ist"),
            tidal.WISHLIST_SETTING: Row("Wunschliste", "was in der Mediathek fehlt, kommt als „Gesucht“ dazu",
                                        settings.get(tidal.WISHLIST_SETTING, True), on_change,
                                        tooltip="Ausgeschaltet werden diese Tracks übergangen und fehlen in den Listen"),
            tidal.PUSH_SETTING: Row("Meine Playlists", chosen, settings.get(tidal.PUSH_SETTING, True), on_change,
                                    extra=choose, tooltip="Ausgeschaltet bleiben deine Playlists in Tidal, wie sie sind")}


def cards(rows):
    return pair(card(FETCH, "Von Tidal holen", rows[tidal.PULL_SETTING], rows[tidal.WISHLIST_SETTING]),
                card(SEND, "Zu Tidal schicken", rows[tidal.PUSH_SETTING]))


class TidalWindow(SyncShell):
    """on_apply(selected, wishlist, pull, push): selected = Schlüssel der gewählten Listen; pull, push: die beiden
    Richtungen. push_tree: checktree.CheckTree der Playlists, die nach Tidal geschrieben werden."""

    spare_lines = 3

    def __init__(self, parent, data, library_tracks, settings, on_apply, push_tree):
        super().__init__(title="Mit Tidal abgleichen", transient_for=parent, modal=True)
        self.set_default_size(780, -1)
        self._data, self._library_tracks, self._on_apply = data, library_tracks, on_apply
        skip = settings.get(tidal.SKIP_SETTING)
        skip = set(skip) if isinstance(skip, list) else set()
        keep = settings.get(tidal.KEEP_SETTING)
        keep = set(keep) if isinstance(keep, list) else set()
        pushed = settings.get(tidal.PUSHED_SETTING)
        pushed_ids = set(pushed.values()) if isinstance(pushed, dict) else set()
        self._push_tree = push_tree
        push_tree.on_change = self._refresh

        box = self._box = column()
        self._summary = label("", "dim-label", tooltip_text="Tracks werden über die ISRC zugeordnet, sonst über Artist und "
                                                            "Titel")
        box.append(self._summary)
        lists = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        self._checks = {}
        for key, title, ids in data["lists"]:
            mine = key in pushed_ids                            # von hier nach Tidal geschrieben
            check = Gtk.CheckButton(label=f"{title}  ({len(ids)})" + ("  – aus Back2Back" if mine else ""),
                                    active=key in keep or (key not in skip and not mine))
            check.connect("toggled", lambda _c: self._refresh())
            self._checks[key] = check
            lists.append(check)
        self._choose_lists = choose_button(lists, "Diese Listen erscheinen unter „Abgleich → Tidal“.")
        self._choose = choose_button(push_tree.widget(), "Diese Playlists werden in Tidal angelegt oder ersetzt, nicht "
                                     "öffentlich und mit der Beschreibung „Aus Back2Back“. Was Tidal nicht hat, fehlt dort.")
        found = rows(settings, self._refresh, self._choose_lists, self._choose)
        self._pull, self._wishlist, self._push = found.values()
        box.append(cards(found))
        self._effects = label(selectable=True, visible=False)
        box.append(self._effects)
        cancel = Gtk.Button(label="Abbrechen")
        cancel.connect("clicked", lambda _b: self.close())
        self._apply_button = Gtk.Button(label="Abgleichen", css_classes=["suggested-action"])
        self._apply_button.connect("clicked", lambda _b: self._apply())
        box.append(button_row(cancel, self._apply_button))
        self.set_child(box)
        self.set_default_widget(self._apply_button)
        self._refresh()

    def selected(self):
        return {key for key, check in self._checks.items() if check.get_active()}

    def _refresh(self, *_args):
        pull, push, selected = self._pull.get_active(), self._push.get_active(), self.selected()
        result = tidal.plan(self._data, self._library_tracks, selected)
        found, new = len(result["matched"]), len(result["new"])
        self._summary.set_label(f"{found + new} Tracks in den gewählten Listen, {found} davon in der Mediathek. Nichts wird "
                                "geändert, bis du auf „Abgleichen“ klickst.")
        self._pull.set_note(f"{len(selected)} von {len(self._checks)} ausgewählt" if self._checks else
                            "noch keine vorhanden")
        self._pull.set_count(len(selected) if pull else None)
        self._choose_lists.set_sensitive(pull and bool(self._checks))
        self._wishlist.set_sensitive(pull)
        self._wishlist.set_count(new if pull and self._wishlist.get_active() else None)
        leaves = [i for i in self._push_tree.all_items() if not self._push_tree.children(i)]
        count = sum(i in self._push_tree.checked for i in leaves)
        self._push.set_note(f"{count} ausgewählt" if count else "noch keine ausgewählt")
        self._push.set_count(count if push else None)
        self._choose.set_sensitive(push)
        text = "" if pull or push and count else "Nichts zu tun: " + (
            "Wähle aus, welche Playlists zu Tidal gehen." if push else "Beide Richtungen sind ausgeschaltet.")
        self._effects.set_label(text)
        self._effects.set_visible(bool(text))
        self._apply_button.set_sensitive(not text)
        self.grow()

    def _apply(self):
        choice = (self.selected(), self._wishlist.get_active(), self._pull.get_active(), self._push.get_active())
        self.close()
        self._on_apply(*choice)
