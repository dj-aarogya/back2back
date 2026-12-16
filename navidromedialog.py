"""Fenster „Mit Navidrome abgleichen“: Playlists auf einen Navidrome-Server bringen.

Hier nur die Auswahl (wie in der Sidebar) und Abgleichen; Server, Anmeldung und die
Experteneinstellungen (Pfade, Scan) stehen in den Einstellungen, Reiter „Navidrome“.
Ablauf: Anmeldung, Zuordnung der Tracks, Playlists anlegen/ersetzen/löschen, Listen
„Fehlt in Navidrome“ und „Unklar zugeordnet“ unter „Abgleich → Navidrome“ (navidromeapi.py).
"""
import threading
import time
from types import SimpleNamespace

import gi
gi.require_version("Gtk", "4.0")
from gi.repository import Gtk, GLib

import m3uexport as m3u
import navidromeapi as na
from checktree import CheckTree

SCAN_TIMEOUT = 600                       # Sekunden, die höchstens auf den Scan gewartet wird


def _label(text="", **props):
    return Gtk.Label(label=text, xalign=0, wrap=True, **props)


def _plain(track):
    """Die Felder, die die Zuordnung braucht, als einfaches Objekt (für den Hintergrund-Thread)."""
    return SimpleNamespace(id=track.id, path=track.path, artist=track.artist, title=track.title,
                           album=track.album, duration=track.duration)


class NavidromeWindow(Gtk.Window):
    def __init__(self, parent, sources, tracks_of_item, playlists_source, settings, schedule_save,
                 library=None, on_lists=None, skip=None, open_settings=None):
        """sources: die Items der obersten Ebene (wie in der Sidebar); playlists_source: „Playlists“.
        library: alle Tracks (für „Fehlt in Navidrome“); on_lists({Schlüssel: Track-ids}) setzt
        die Listen unter „Abgleich → Navidrome“; skip(item): Einträge, die nicht zur Auswahl stehen;
        open_settings(): öffnet die Einstellungen beim Reiter „Navidrome“."""
        super().__init__(title="Mit Navidrome abgleichen", transient_for=parent, modal=True)
        self.set_default_size(560, 640)
        self.sources, self.tracks_of_item = list(sources), tracks_of_item
        self.playlists_source = playlists_source
        self.settings, self.schedule_save = settings, schedule_save
        self.library = library or {}
        self.on_lists = on_lists
        self._open_settings = open_settings
        self._running = False
        # anfangs nur „Playlists“ angehakt
        self._tree = CheckTree(self.sources, settings.get(na.MARKS_SETTING), on_change=self._refresh,
                               default=lambda source: source is playlists_source, skip=skip)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10,
                      margin_top=14, margin_bottom=14, margin_start=16, margin_end=16)
        server = Gtk.Box(spacing=8)
        self._server = _label(hexpand=True, ellipsize=3)       # Pango.EllipsizeMode.END
        self._server.set_wrap(False)
        settings_button = Gtk.Button(label="Einstellungen …",
                                     tooltip_text="Server, Anmeldung und Pfade (Reiter „Navidrome“)")
        settings_button.connect("clicked", self._on_settings)
        settings_button.set_visible(open_settings is not None)
        server.append(self._server)
        server.append(settings_button)
        box.append(server)
        intro = _label("Die angehakten Einträge werden in Navidrome als Playlists angelegt bzw. "
                       "aktualisiert; nicht mehr angehakte, die von hier stammen, werden gelöscht. "
                       "Andere Playlists in Navidrome bleiben unberührt.")
        intro.add_css_class("dim-label")
        box.append(intro)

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
        self._refresh()

    def _entries(self):
        return m3u.playlist_entries(self.sources, self._tree.checked, self.playlists_source,
                                    self.tracks_of_item)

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

    def _run(self, work, done):
        """work() im Hintergrund, done(Ergebnis, Fehler) danach im Hauptthread."""
        self._running = True
        self._refresh()

        def worker():
            try:
                result, error = work(), None
            except na.NavidromeError as err:
                result, error = None, str(err)
            except Exception as err:                    # unerwartet: Meldung statt Absturz
                result, error = None, f"{type(err).__name__}: {err}"
            GLib.idle_add(finish, result, error)

        def finish(result, error):
            self._running = False
            self._progress.set_visible(False)
            self._refresh()
            done(result, error)
            return GLib.SOURCE_REMOVE

        threading.Thread(target=worker, daemon=True).start()

    def _set_progress(self, text, fraction=None):
        def show():
            self._progress.set_visible(True)
            self._progress.set_text(text)
            if fraction is None:
                self._progress.pulse()
            else:
                self._progress.set_fraction(fraction)
            return GLib.SOURCE_REMOVE
        GLib.idle_add(show)

    def _on_start(self, _button):
        self._remember()
        s = self.settings
        url, user = s.get(na.URL_SETTING, ""), s.get(na.USER_SETTING, "")
        client = na.Client(url, user, s.get(na.AUTH_SETTING))
        entries = [(name, [_plain(t) for t in tracks]) for name, tracks in self._entries()]
        all_tracks = [_plain(t) for t in self.library.values() if t.path]
        mapper = na.path_mapper(s.get(na.FROM_SETTING) or s.get("library_folder") or "",
                                s.get(na.TO_SETTING) or "")   # sonst gleicher Pfad oder Pfadende
        key = na.owner_key(url, user)
        owned_all = dict(s.get(na.OWNED_SETTING) or {})
        owned = dict(owned_all.get(key) or {})
        scan = bool(s.get(na.SCAN_SETTING, False))
        self._status.set_label("")

        def work():
            self._set_progress("Verbinde …")
            client.ping()
            if scan:
                client.start_scan()
                started = time.monotonic()
                time.sleep(1)
                while client.scanning():
                    if time.monotonic() - started > SCAN_TIMEOUT:
                        raise na.NavidromeError("Der Scan dauert zu lange; bitte später erneut abgleichen.")
                    self._set_progress("Navidrome scannt …")
                    time.sleep(1)
            songs = client.songs(lambda n: self._set_progress(f"Lese Tracks aus Navidrome … {n}"))
            info = {}
            matched, missing, ambiguous, real = na.match_tracks(all_tracks, songs, mapper, info)
            done_names = []

            def log(name):
                done_names.append(name)
                self._set_progress(f"Playlists: {name}", len(done_names) / max(len(entries), 1))
            new_owned, report = na.sync_playlists(client, entries, matched, owned, log)
            return {"owned": new_owned, "report": report, "missing": missing, "ambiguous": ambiguous,
                    "real": real, "songs": len(songs), "matched": len(matched),
                    "duplicates": info["duplicates"], "examples": info["examples"]}

        def done(result, error):
            if error:
                self._status.set_label(f"Abgleich fehlgeschlagen: {error}")
                return
            owned_all[key] = result["owned"]
            self.settings[na.OWNED_SETTING] = owned_all
            self.schedule_save()
            if self.on_lists:
                self.on_lists({"missing": result["missing"], "ambiguous": result["ambiguous"]})
            self._status.set_label(self._summary(result))

        self._run(work, done)

    @staticmethod
    def _summary(result):
        r = result["report"]
        parts = [f"{r['created']} angelegt", f"{r['updated']} aktualisiert",
                 f"{r['unchanged']} unverändert"]
        if r["deleted"]:
            parts.append(f"{r['deleted']} gelöscht")
        text = "Playlists: " + ", ".join(parts) + "."
        text += (f" {result['matched']} Tracks zugeordnet (Navidrome hat {result['songs']}),"
                 f" über {'den Pfad' if result['real'] else 'Artist und Titel'}.")
        n = result.get("duplicates", 0)
        if n:
            text += (f" {n} davon {'liegt' if n == 1 else 'liegen'} in Navidrome mehrfach "
                     "(gleiche Aufnahme; genommen wurde die Datei mit dem passendsten Pfad).")
        lists = []
        n = len(result["missing"])
        if n:
            lists.append(f"{n} {'fehlt' if n == 1 else 'fehlen'} in Navidrome")
        n = len(result["ambiguous"])
        if n:
            lists.append(f"{n} {'ist' if n == 1 else 'sind'} unklar zugeordnet")
        if lists:
            text += " " + " und ".join(lists) + " (siehe „Abgleich → Navidrome“)."
        if result["ambiguous"] and not result["real"]:
            text += (" Unklar heißt meist: Navidrome hat die Datei mehrfach (z. B. Original und "
                     "Kopie). Abhilfe: in Navidrome unter „Players“ bei „back2back [Back2Back]“ "
                     "„Report Real Path“ einschalten und erneut abgleichen.")
        n = r["skipped"]
        if n:
            text += (f" {n} Playlist-{'Eintrag' if n == 1 else 'Einträge'} ohne Navidrome-Track "
                     "übersprungen.")
        for local, paths in result.get("examples") or []:
            text += f"\nUnklar: {local}\n  in Navidrome: " + "\n  in Navidrome: ".join(paths)
        for name, message in r["failed"]:
            text += f"\n„{name}“: {message}"
        return text
