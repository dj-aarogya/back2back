"""Fenster „Mit Navidrome abgleichen“: Playlists auf einen Navidrome-Server bringen.

Hier die Schalter für beide Richtungen, die Auswahl und Abgleichen; Server, Anmeldung und Scan stehen in den Einstellungen unter „Abgleich → Navidrome“.
Der Abgleich selbst läuft über sync() aus main.py (auch beim automatischen Abgleich),
die Logik steht in navidromeapi.py.
"""
import gi
gi.require_version("Gtk", "4.0")
from gi.repository import Gtk, GLib, Pango

import m3uexport as m3u
import navidromeapi as na
from checktree import CheckTree
from synccards import FETCH, SEND, Row, SyncShell, button_row, card, choose_button, column, label, pair
from trackeditor import _available_height


def selection(sources, settings, playlists_source, skip=None, on_change=None):
    """Die gemerkte Auswahl als CheckTree (anfangs nur „Playlists“ angehakt)."""
    return CheckTree(sources, settings.get(na.MARKS_SETTING), on_change=on_change,
                     default=lambda source: source is playlists_source, skip=skip)


def entries(tree, playlists_source, tracks_of_item):
    """[(Name, [Tracks])] der angehakten Einträge."""
    return m3u.playlist_entries(tree.sources, tree.checked, playlists_source, tracks_of_item)


def rows(chosen, on_change=None, extra=None):
    """Die Zeilen der beiden Karten, {Name wie in navidromeapi.choice(): Zeile} (auch in den Einstellungen)."""
    marks = "Nur auf einer Seite geändert: Der Wert geht hinüber. Auf beiden: Es gilt die Hauptquelle (Seite „Quellen“)."
    return {"import": Row("Übrige Playlists", "erscheinen unter „Abgleich → Navidrome“", chosen["import"], on_change,
                          tooltip="Nur lesen: Änderungen daran gehen nicht zurück zu Navidrome"),
            "ratings_pull": Row("Favoriten und Bewertungen", "die du in Navidrome geändert hast", chosen["ratings_pull"],
                                on_change, tooltip=marks),
            "playlists": Row("Meine Playlists", "was im Abgleich-Fenster ausgewählt ist", chosen["playlists"], on_change,
                             extra=extra, tooltip="Ausgeschaltet bleiben deine Playlists in Navidrome, wie sie sind"),
            "ratings_push": Row("Favoriten und Bewertungen", "die du hier geändert hast", chosen["ratings_push"],
                                on_change, tooltip=marks)}


def cards(rows):
    return pair(card(FETCH, "Von Navidrome holen", rows["ratings_pull"], rows["import"]),
                card(SEND, "Zu Navidrome schicken", rows["ratings_push"], rows["playlists"]))


class NavidromeWindow(SyncShell):
    spare_lines = 5                                     # für das Ergebnis

    def __init__(self, parent, sources, tracks_of_item, playlists_source, settings, schedule_save,
                 sync, skip=None, open_settings=None):
        """sources: die Items der obersten Ebene (wie in der Sidebar); playlists_source: „Playlists“.
        sync(entries, progress, done): startet den Abgleich im Hintergrund (False, wenn schon einer
        läuft), done(Ergebnis, Fehlertext) danach; skip(item): Einträge, die nicht zur Auswahl stehen;
        open_settings(): öffnet die Einstellungen auf der Seite „Navidrome“."""
        super().__init__(title="Mit Navidrome abgleichen", transient_for=parent, modal=True)
        self.set_default_size(780, -1)
        self.sources, self.tracks_of_item = list(sources), tracks_of_item
        self.playlists_source = playlists_source
        self.settings, self.schedule_save = settings, schedule_save
        self.sync = sync
        self._open_settings = open_settings
        self._running = self._loading = False
        self._tree = selection(self.sources, settings, playlists_source, skip, on_change=self._refresh)

        box = self._box = column()
        server = Gtk.Box(spacing=8)
        self._server = Gtk.Label(xalign=0, hexpand=True, ellipsize=Pango.EllipsizeMode.END, css_classes=["dim-label"])
        settings_button = Gtk.Button(label="Einstellungen …",
                                     tooltip_text="Server, Anmeldung und Scan (Einstellungen → Navidrome)")
        settings_button.connect("clicked", self._on_settings)
        settings_button.set_visible(open_settings is not None)
        server.append(self._server)
        server.append(settings_button)
        box.append(server)
        self._choose = choose_button(self._tree.widget(), "Diese Einträge werden in Navidrome als Playlists angelegt oder "
                                     "aktualisiert. Nicht mehr ausgewählte, die von hier stammen, werden dort gelöscht.")
        self._rows = rows(na.choice(settings), self._refresh, self._choose)
        box.append(cards(self._rows))
        self._effects = label(selectable=True, visible=False)
        box.append(self._effects)
        self._progress = Gtk.ProgressBar(show_text=True, visible=False)
        box.append(self._progress)

        self._close = Gtk.Button(label="Schließen")
        self._close.connect("clicked", lambda _b: self.close())
        self._apply_button = Gtk.Button(label="Abgleichen", css_classes=["suggested-action"])
        self._apply_button.connect("clicked", self._on_start)
        box.append(button_row(self._close, self._apply_button))
        self.set_child(Gtk.ScrolledWindow(child=box, hscrollbar_policy=Gtk.PolicyType.NEVER,
                                          propagate_natural_height=True,
                                          max_content_height=_available_height(parent, 120)))
        self.connect("close-request", self._on_close_request)
        self.settings_changed()

    # ---------- Zustand ----------
    def settings_changed(self):
        """Nach dem Ändern der Einstellungen: Server-Zeile, Schalter und Knopf neu setzen."""
        s = self.settings
        if na.configured(s):
            self._server.set_label(f"Server: {s.get(na.USER_SETTING)} @ {s.get(na.URL_SETTING)}")
            self._server.set_tooltip_text(self._server.get_label())
        else:
            self._server.set_label("Noch kein Navidrome-Server eingerichtet.")
            self._server.set_tooltip_text(None)
        self._loading = True
        for name, on in na.choice(s).items():
            self._rows[name].set_active(on)
        self._loading = False
        self._refresh()

    def _choice(self):
        return {name: row.get_active() for name, row in self._rows.items()}

    def _show_text(self, text):
        self._effects.set_label(text)
        self._effects.set_visible(bool(text))
        self.grow()

    def _entries(self):
        return entries(self._tree, self.playlists_source, self.tracks_of_item)

    def _refresh(self, *_args):
        if self._loading:
            return
        row = self._rows["playlists"]
        entries = self._entries()
        tracks = {t.id for _n, ts in entries for t in ts}
        row.set_note(f"{len(entries)} ausgewählt, {len(tracks)} Tracks" if entries else "noch keine ausgewählt")
        row.set_count(len(entries) if row.get_active() else None)
        self._choose.set_sensitive(row.get_active())
        for one in self._rows.values():
            one.set_sensitive(not self._running)
        self._apply_button.set_sensitive(na.configured(self.settings) and not self._running
                                         and any(self._choice().values()))

    def _remember(self):
        self.settings[na.MARKS_SETTING] = self._tree.marks()
        chosen = self._choice()
        if chosen != na.choice(self.settings):
            self.settings.update(na.choice_values(chosen))
        self.schedule_save()

    def _on_close_request(self, _window):
        if self._running:
            return True                      # erst fertig werden lassen
        self._remember()
        return False

    def _on_settings(self, _button):
        if self._running:
            return
        self._remember()
        self._open_settings()

    def _set_progress(self, text, fraction=None):
        """Aus dem Hintergrund-Thread: Fortschritt anzeigen."""
        def show():
            self._progress.set_visible(True)
            self._progress.set_text(text)
            if fraction is None:
                self._progress.pulse()
            else:
                self._progress.set_fraction(fraction)
            return GLib.SOURCE_REMOVE
        GLib.idle_add(show, priority=GLib.PRIORITY_DEFAULT)

    def _on_start(self, _button):
        self._remember()
        self._show_text("")

        def done(result, error):
            self._running = False
            self._progress.set_visible(False)
            self._refresh()
            if error:
                self._show_text(f"Abgleich fehlgeschlagen: {error}")
            else:
                self._show_text(na.summary(result))

        if not self.sync(self._entries(), self._set_progress, done):
            self._show_text("Es läuft schon ein Abgleich mit Navidrome; bitte gleich noch einmal.")
            return
        self._running = True
        self._refresh()
