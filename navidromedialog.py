"""Fenster „Mit Navidrome abgleichen“: Playlists auf einen Navidrome-Server bringen.

Hier nur die Auswahl (wie in der Sidebar) und Abgleichen; Server, Anmeldung und die
Experteneinstellungen (Abgleich, Scan) stehen in den Einstellungen unter „Abgleich → Navidrome“.
Der Abgleich selbst läuft über sync() aus main.py (auch beim automatischen Abgleich),
die Logik steht in navidromeapi.py.
"""
import gi
gi.require_version("Gtk", "4.0")
from gi.repository import Gtk, GLib

import m3uexport as m3u
import navidromeapi as na
from checktree import CheckTree


def _label(text="", **props):
    return Gtk.Label(label=text, xalign=0, wrap=True, **props)


def selection(sources, settings, playlists_source, skip=None, on_change=None):
    """Die gemerkte Auswahl als CheckTree (anfangs nur „Playlists“ angehakt)."""
    return CheckTree(sources, settings.get(na.MARKS_SETTING), on_change=on_change,
                     default=lambda source: source is playlists_source, skip=skip)


def entries(tree, playlists_source, tracks_of_item):
    """[(Name, [Tracks])] der angehakten Einträge."""
    return m3u.playlist_entries(tree.sources, tree.checked, playlists_source, tracks_of_item)


class NavidromeWindow(Gtk.Window):
    def __init__(self, parent, sources, tracks_of_item, playlists_source, settings, schedule_save,
                 sync, skip=None, open_settings=None):
        """sources: die Items der obersten Ebene (wie in der Sidebar); playlists_source: „Playlists“.
        sync(entries, progress, done): startet den Abgleich im Hintergrund (False, wenn schon einer
        läuft), done(Ergebnis, Fehlertext) danach; skip(item): Einträge, die nicht zur Auswahl stehen;
        open_settings(): öffnet die Einstellungen auf der Seite „Navidrome“."""
        super().__init__(title="Mit Navidrome abgleichen", transient_for=parent, modal=True)
        self.set_default_size(560, 640)
        self.sources, self.tracks_of_item = list(sources), tracks_of_item
        self.playlists_source = playlists_source
        self.settings, self.schedule_save = settings, schedule_save
        self.sync = sync
        self._open_settings = open_settings
        self._running = False
        self._tree = selection(self.sources, settings, playlists_source, skip, on_change=self._refresh)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10,
                      margin_top=14, margin_bottom=14, margin_start=16, margin_end=16)
        server = Gtk.Box(spacing=8)
        self._server = _label(hexpand=True, ellipsize=3)       # Pango.EllipsizeMode.END
        self._server.set_wrap(False)
        settings_button = Gtk.Button(label="Einstellungen …",
                                     tooltip_text="Server, Anmeldung und Abgleich (Einstellungen → Navidrome)")
        settings_button.connect("clicked", self._on_settings)
        settings_button.set_visible(open_settings is not None)
        server.append(self._server)
        server.append(settings_button)
        box.append(server)
        self._intro = _label()
        self._intro.add_css_class("dim-label")
        box.append(self._intro)

        scroller = Gtk.ScrolledWindow(child=self._tree.widget(), vexpand=True, min_content_height=200,
                                      has_frame=True)
        box.append(scroller)
        self._count = _label()
        box.append(self._count)
        self._progress = Gtk.ProgressBar(show_text=True, visible=False)
        box.append(self._progress)
        self._status = _label(selectable=True)
        box.append(self._status)

        buttons = Gtk.Box(spacing=8, halign=Gtk.Align.END)
        self._close = Gtk.Button(label="Schließen")
        self._close.connect("clicked", lambda _b: self.close())
        self._start = Gtk.Button(label="Abgleichen", css_classes=["suggested-action"])
        self._start.connect("clicked", self._on_start)
        buttons.append(self._close)
        buttons.append(self._start)
        box.append(buttons)
        self.set_child(box)
        self.connect("close-request", self._on_close_request)
        self.settings_changed()

    # ---------- Zustand ----------
    def settings_changed(self):
        """Nach dem Ändern der Einstellungen: Server-Zeile und Knopf neu setzen."""
        s = self.settings
        if na.configured(s):
            self._server.set_label(f"Server: {s.get(na.USER_SETTING)} @ {s.get(na.URL_SETTING)}")
            self._server.set_tooltip_text(self._server.get_label())
        else:
            self._server.set_label("Noch kein Navidrome-Server eingerichtet.")
            self._server.set_tooltip_text(None)
        text = ("Die angehakten Einträge werden in Navidrome als Playlists angelegt bzw. aktualisiert; "
                "nicht mehr angehakte, die von hier stammen, werden gelöscht.")
        if s.get(na.IMPORT_SETTING, True):
            text += (" Deine übrigen Playlists in Navidrome erscheinen hier unter "
                     "„Abgleich → Navidrome“.")
        else:
            text += " Andere Playlists in Navidrome bleiben unberührt."
        if s.get(na.RATINGS_SETTING, True):
            text += " Favoriten und Bewertungen werden in beide Richtungen abgeglichen."
        self._intro.set_label(text)
        self._refresh()

    def _entries(self):
        return entries(self._tree, self.playlists_source, self.tracks_of_item)

    def _refresh(self):
        entries = self._entries()
        tracks = {t.id for _n, ts in entries for t in ts}
        self._count.set_label(f"{len(entries)} Playlist(s) mit {len(tracks)} Track(s)")
        self._start.set_sensitive(na.configured(self.settings) and not self._running)

    def _remember(self):
        self.settings[na.MARKS_SETTING] = self._tree.marks()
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
        self._status.set_label("")

        def done(result, error):
            self._running = False
            self._progress.set_visible(False)
            self._refresh()
            if error:
                self._status.set_label(f"Abgleich fehlgeschlagen: {error}")
            else:
                self._status.set_label(na.summary(result))

        if not self.sync(self._entries(), self._set_progress, done):
            self._status.set_label("Es läuft schon ein Abgleich mit Navidrome; bitte gleich noch einmal.")
            return
        self._running = True
        self._refresh()
