"""Fenster „Navidrome“: Playlists auf einen Navidrome-Server bringen.

Zwei Wege, Auswahl der Einträge wie in der Sidebar:
- Server (API): Anmeldung, Zuordnung der Tracks, Playlists anlegen/ersetzen/löschen, Listen
  „Fehlt in Navidrome“ und „Unklar zugeordnet“ unter „Abgleich → Navidrome“ (navidromeapi.py).
- Dateien (M3U): Playlist-Dateien in einen Ordner, den Navidrome beim Scan einliest (navidrome.py).
"""
import os
import threading
import time
from types import SimpleNamespace

import gi
gi.require_version("Gtk", "4.0")
from gi.repository import Gtk, Gio, GLib

import navidrome as nd
import navidromeapi as na
from checktree import CheckTree

METHODS = (("api", "Server (API)"), ("m3u", "Dateien (M3U)"))
METHOD_SETTING = "navidrome_method"
SCAN_TIMEOUT = 600                       # Sekunden, die höchstens auf den Scan gewartet wird


def _label(text="", **props):
    return Gtk.Label(label=text, xalign=0, wrap=True, **props)


def _plain(track):
    """Die Felder, die die Zuordnung braucht, als einfaches Objekt (für den Hintergrund-Thread)."""
    return SimpleNamespace(id=track.id, path=track.path, artist=track.artist, title=track.title,
                           album=track.album, duration=track.duration)


class NavidromeWindow(Gtk.Window):
    def __init__(self, parent, sources, tracks_of_item, playlists_source, settings, schedule_save,
                 library=None, on_lists=None, skip=None, method=None):
        """sources: die Items der obersten Ebene (wie in der Sidebar); playlists_source: „Playlists“.
        library: alle Tracks (für „Fehlt in Navidrome“); on_lists({Schlüssel: Track-ids}) setzt
        die Listen unter „Abgleich → Navidrome“; skip(item): Einträge, die nicht zur Auswahl stehen;
        method: "api" oder "m3u" (sonst wie zuletzt)."""
        super().__init__(title="Navidrome", transient_for=parent, modal=True)
        self.set_default_size(640, 720)
        self.sources, self.tracks_of_item = list(sources), tracks_of_item
        self.playlists_source = playlists_source
        self.settings, self.schedule_save = settings, schedule_save
        self.library = library or {}
        self.on_lists = on_lists
        self._folder = settings.get(nd.FOLDER_SETTING, "") or ""
        self._running = False
        # anfangs nur „Playlists“ angehakt
        self._tree = CheckTree(self.sources, settings.get(nd.MARKS_SETTING), on_change=self._refresh,
                               default=lambda source: source is playlists_source, skip=skip)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10,
                      margin_top=14, margin_bottom=14, margin_start=16, margin_end=16)
        top = Gtk.Box(spacing=12)
        top.append(Gtk.Label(label="Weg", xalign=0))
        self._method = Gtk.DropDown.new_from_strings([label for _k, label in METHODS])
        method = method or settings.get(METHOD_SETTING, "api")
        self._method.set_selected([k for k, _l in METHODS].index(method) if method in dict(METHODS) else 0)
        self._method.connect("notify::selected", lambda *_a: self._update_method())
        top.append(self._method)
        box.append(top)
        self._intro = _label()
        box.append(self._intro)

        scroller = Gtk.ScrolledWindow(child=self._tree.widget(), vexpand=True, min_content_height=200,
                                      has_frame=True)
        box.append(scroller)
        self._count = _label()
        box.append(self._count)

        self._api_box = self._build_api(settings)
        self._m3u_box = self._build_m3u(settings)
        box.append(self._api_box)
        box.append(self._m3u_box)

        self._progress = Gtk.ProgressBar(show_text=True, visible=False)
        box.append(self._progress)
        self._status = _label(selectable=True)
        box.append(self._status)

        buttons = Gtk.Box(spacing=8, halign=Gtk.Align.END)
        self._close = Gtk.Button(label="Schließen")
        self._close.connect("clicked", lambda _b: self.close())
        self._start = Gtk.Button(css_classes=["suggested-action"])
        self._start.connect("clicked", self._on_start)
        buttons.append(self._close)
        buttons.append(self._start)
        box.append(buttons)
        self.set_child(box)
        self.connect("close-request", self._on_close_request)
        self._update_method()

    # ---------- Aufbau ----------
    def _build_api(self, settings):
        grid = Gtk.Grid(row_spacing=8, column_spacing=12)
        self._url = Gtk.Entry(text=settings.get(na.URL_SETTING, "") or "", hexpand=True,
                              placeholder_text="z. B. http://192.168.1.20:4533")
        self._user = Gtk.Entry(text=settings.get(na.USER_SETTING, "") or "")
        has_auth = bool((settings.get(na.AUTH_SETTING) or {}).get("token"))
        self._password = Gtk.PasswordEntry(
            show_peek_icon=True, hexpand=True,
            placeholder_text="(gespeichert)" if has_auth else "")
        self._test = Gtk.Button(label="Verbindung prüfen")
        self._test.connect("clicked", self._on_test)
        for entry in (self._url, self._user):
            entry.connect("changed", lambda *_a: self._refresh())
        for row, (text, widget) in enumerate((("Server", self._url), ("Benutzer", self._user),
                                              ("Passwort", self._password))):
            grid.attach(Gtk.Label(label=text, xalign=1), 0, row, 1, 1)
            grid.attach(widget, 1, row, 1, 1)
        grid.attach(self._test, 2, 2, 1, 1)

        self._base = settings.get("library_folder", "") or ""     # Basis-Pfad als Vorgabe
        self._from_api = Gtk.Entry(text=settings.get(nd.FROM_SETTING, "") or "", hexpand=True,
                                   placeholder_text=self._base or "z. B. /Volumes/Musik")
        self._to_api = Gtk.Entry(text=settings.get(nd.TO_SETTING, "") or "", hexpand=True,
                                 placeholder_text="z. B. /music")
        grid.attach(Gtk.Label(label="Pfad hier", xalign=1), 0, 3, 1, 1)
        grid.attach(self._from_api, 1, 3, 2, 1)
        grid.attach(Gtk.Label(label="auf dem Server", xalign=1), 0, 4, 1, 1)
        grid.attach(self._to_api, 1, 4, 2, 1)

        self._scan = Gtk.CheckButton(label="Vorher neue Dateien scannen lassen (wartet, bis Navidrome fertig ist)",
                                     active=bool(settings.get(na.SCAN_SETTING, False)))
        note = _label("Zugeordnet wird über Artist, Titel, Dauer und Album. Genauer geht es über den "
                      "Pfad: dazu in Navidrome unter „Players“ bei „back2back [Back2Back]“ „Report "
                      "Real Path“ einschalten (erscheint nach dem ersten Abgleich). Die Pfade müssen "
                      "dann meist nicht angegeben werden; nur wenn Ordner und Dateinamen auf dem "
                      "Server anders heißen, hier den Anfang ersetzen (leer = Basis-Pfad).")
        note.add_css_class("dim-label")
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.append(grid)
        box.append(self._scan)
        box.append(note)
        return box

    def _build_m3u(self, settings):
        grid = Gtk.Grid(row_spacing=8, column_spacing=12)
        self._folder_label = _label(self._folder or "(noch kein Ordner gewählt)", hexpand=True,
                                    selectable=True)
        choose = Gtk.Button(label="Ordner wählen …")
        choose.connect("clicked", self._choose_folder)
        grid.attach(Gtk.Label(label="Playlist-Ordner", xalign=1), 0, 0, 1, 1)
        grid.attach(self._folder_label, 1, 0, 1, 1)
        grid.attach(choose, 2, 0, 1, 1)

        self._mode = Gtk.DropDown.new_from_strings([label for _k, label in nd.PATH_MODES])
        keys = [k for k, _l in nd.PATH_MODES]
        mode = settings.get(nd.MODE_SETTING, "relative")
        self._mode.set_selected(keys.index(mode) if mode in keys else 0)
        self._mode.connect("notify::selected", lambda *_a: self._update_mode())
        grid.attach(Gtk.Label(label="Pfade", xalign=1), 0, 1, 1, 1)
        grid.attach(self._mode, 1, 1, 2, 1)

        self._from = Gtk.Entry(text=settings.get(nd.FROM_SETTING, "") or "", hexpand=True,
                               placeholder_text="z. B. /Volumes/Musik")
        self._to = Gtk.Entry(text=settings.get(nd.TO_SETTING, "") or "", hexpand=True,
                             placeholder_text="z. B. /music")
        self._from_label = Gtk.Label(label="hier", xalign=1)
        self._to_label = Gtk.Label(label="auf dem Server", xalign=1)
        grid.attach(self._from_label, 0, 2, 1, 1)
        grid.attach(self._from, 1, 2, 2, 1)
        grid.attach(self._to_label, 0, 3, 1, 1)
        grid.attach(self._to, 1, 3, 2, 1)
        self._mode_note = _label()
        self._mode_note.add_css_class("dim-label")
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.append(grid)
        box.append(self._mode_note)
        self._update_mode()
        return box

    # ---------- Zustand ----------
    def _method_key(self):
        return METHODS[self._method.get_selected()][0]

    def _mode_key(self):
        return nd.PATH_MODES[self._mode.get_selected()][0]

    def _update_method(self):
        api = self._method_key() == "api"
        if hasattr(self, "_shown_method") and self._shown_method != api:   # Pfadangaben mitnehmen
            pairs = ((self._from, self._from_api), (self._to, self._to_api))
            for m3u_entry, api_entry in pairs:
                src, dst = (m3u_entry, api_entry) if api else (api_entry, m3u_entry)
                dst.set_text(src.get_text())
        self._shown_method = api
        self._api_box.set_visible(api)
        self._m3u_box.set_visible(not api)
        self._start.set_label("Abgleichen" if api else "Exportieren")
        self._intro.set_label(
            "Die angehakten Einträge werden in Navidrome als Playlists angelegt bzw. aktualisiert; "
            "nicht mehr angehakte, die von hier stammen, werden gelöscht. Andere Playlists in "
            "Navidrome bleiben unberührt. Aus „Ordner › Playlist“ wird „Ordner – Playlist“."
            if api else
            "Die angehakten Einträge werden als Playlist-Dateien (M3U) in einen Ordner geschrieben, "
            "den Navidrome beim nächsten Scan einliest. Aus „Ordner › Playlist“ wird „Ordner – Playlist“.")
        self._status.set_label("")
        self._refresh()

    def _update_mode(self):
        replace = self._mode_key() == "replace"
        for widget in (self._from, self._to, self._from_label, self._to_label):
            widget.set_visible(replace)
        self._mode_note.set_label(
            "Für Musik auf einem anderen Rechner: Pfade, die hier mit dem ersten Anfang beginnen, "
            "bekommen in der Playlist den zweiten (wie Navidrome den Ordner sieht)." if replace else
            "Der Playlist-Ordner muss im Musikordner von Navidrome liegen, im selben "
            "Verzeichnisbaum wie die Audiodateien (z. B. eine gemeinsame Freigabe).")

    def _entries(self):
        return nd.playlist_entries(self.sources, self._tree.checked, self.playlists_source,
                                   self.tracks_of_item)

    def _refresh(self):
        entries = self._entries()
        tracks = {t.id for _n, ts in entries for t in ts}
        self._count.set_label(f"{len(entries)} Playlist(s) mit {len(tracks)} Track(s)")
        if self._method_key() == "api":
            ready = bool(self._url.get_text().strip() and self._user.get_text().strip())
        else:
            ready = bool(entries) and bool(self._folder)
        self._start.set_sensitive(ready and not self._running)

    def _remember(self):
        s = self.settings
        s[nd.MARKS_SETTING] = self._tree.marks()
        s[METHOD_SETTING] = self._method_key()
        s[nd.FOLDER_SETTING] = self._folder
        s[nd.MODE_SETTING] = self._mode_key()
        if self._method_key() == "api":
            s[nd.FROM_SETTING] = self._from_api.get_text().strip()
            s[nd.TO_SETTING] = self._to_api.get_text().strip()
        else:
            s[nd.FROM_SETTING] = self._from.get_text().strip()
            s[nd.TO_SETTING] = self._to.get_text().strip()
        s[na.URL_SETTING] = na.normalize_url(self._url.get_text())
        s[na.USER_SETTING] = self._user.get_text().strip()
        s[na.SCAN_SETTING] = self._scan.get_active()
        self.schedule_save()

    def _on_close_request(self, _window):
        if self._running:
            return True                      # erst fertig werden lassen
        self._remember()
        return False

    def _choose_folder(self, _button):
        dialog = Gtk.FileDialog(title="Playlist-Ordner für Navidrome wählen")
        if self._folder and os.path.isdir(self._folder):
            dialog.set_initial_folder(Gio.File.new_for_path(self._folder))

        def done(dlg, result):
            try:
                folder = dlg.select_folder_finish(result)
            except Exception:                   # abgebrochen
                return
            if folder is not None and folder.get_path():
                self._folder = folder.get_path()
                self._folder_label.set_label(self._folder)
                self._refresh()

        dialog.select_folder(self, None, done)

    # ---------- Server (API) ----------
    def _client(self):
        """Client mit eingegebenem Passwort (neues Token) oder dem gespeicherten Token."""
        password = self._password.get_text()
        auth = na.make_auth(password) if password else self.settings.get(na.AUTH_SETTING)
        if not auth:
            raise na.NavidromeError("Bitte das Passwort eingeben.")
        return na.Client(self._url.get_text(), self._user.get_text().strip(), auth), bool(password)

    def _store_auth(self, client, new):
        if new:
            self.settings[na.AUTH_SETTING] = client.auth
            self._password.set_text("")
            self._password.set_property("placeholder-text", "(gespeichert)")
        self._remember()

    def _run(self, work, done):
        """work() im Hintergrund, done(Ergebnis, Fehler) danach im Hauptthread."""
        self._running = True
        self._refresh()
        self._test.set_sensitive(False)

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
            self._test.set_sensitive(True)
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

    def _on_test(self, _button):
        try:
            client, new = self._client()
        except na.NavidromeError as err:
            self._status.set_label(str(err))
            return
        self._status.set_label("Verbinde …")

        def done(result, error):
            if error:
                self._status.set_label(error)
                return
            kind, version = result
            self._store_auth(client, new)
            self._status.set_label(f"Verbunden mit {kind.capitalize()} {version}".strip() + ".")

        self._run(client.ping, done)

    def _on_start(self, _button):
        self._remember()
        if self._method_key() == "m3u":
            self._export_m3u()
            return
        try:
            client, new = self._client()
        except na.NavidromeError as err:
            self._status.set_label(str(err))
            return
        entries = [(name, [_plain(t) for t in tracks]) for name, tracks in self._entries()]
        all_tracks = [_plain(t) for t in self.library.values() if t.path]
        path_from = self._from_api.get_text().strip() or self._base
        path_to = self._to_api.get_text().strip()
        mapper = (nd.make_path_mapper("", "replace", path_from, path_to) if path_from and path_to
                  else None)                    # ohne Server-Pfad: gleicher Pfad oder Pfadende
        key = na.owner_key(self._url.get_text(), self._user.get_text().strip())
        owned_all = dict(self.settings.get(na.OWNED_SETTING) or {})
        owned = dict(owned_all.get(key) or {})
        scan = self._scan.get_active()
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
            self._store_auth(client, new)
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

    # ---------- Dateien (M3U) ----------
    def _export_m3u(self):
        mapper = nd.make_path_mapper(self._folder, self._mode_key(), self._from.get_text().strip(),
                                     self._to.get_text().strip())
        try:
            report = nd.export(self._folder, self._entries(), mapper)
        except OSError as err:
            self._status.set_label(f"Fehler: {err}")
            return
        text = (f"{report['playlists']} Playlist(s) exportiert: {report['written']} geschrieben, "
                f"{report['unchanged']} unverändert")
        if report["removed"]:
            text += f", {report['removed']} nicht mehr ausgewählte entfernt"
        text += "."
        if report["skipped"]:
            reason = ("ohne Audiodatei oder außerhalb von „hier“" if self._mode_key() == "replace"
                      else "ohne Audiodatei oder auf einem anderen Laufwerk")
            n = report["skipped"]
            text += f" {n} {'Eintrag' if n == 1 else 'Einträge'} übersprungen ({reason})."
        self._status.set_label(text)
