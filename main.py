import datetime
import os

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gtk, Gdk, Gio, GLib

import autolists
import importer
import storage
from dnd import install_css
from player import PlayerBar
from models import Copy, Track
from preferences import PreferencesWindow
from sourcelist import SourceList, LIBRARY, PLAYLISTS, SOURCE_LABELS, is_inside
from trackbrowser import TrackBrowser
from trackeditor import TrackEditor

DATA_FILE = storage.default_path()

# Diese Sources bekommen eine Ordnerstruktur Jahr/Monat/Tag nach dem Kaufdatum der Exemplare
# (bei File-Exemplaren ohne Kaufdatum gilt das Datum, an dem der Track hinzugefügt wurde).
DATE_SOURCES = ("vinyl", "cd", "cassette", "file")

def as_int(value, default):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def on_activate(app):
    install_css()
    settings = storage.load_settings(DATA_FILE)     # Fenster, Spalten, Lautstärke, Importordner …
    geometry = settings.get("window")
    if not isinstance(geometry, dict):
        geometry = {}
    win = Gtk.ApplicationWindow(application=app, title="Back2Back")
    win.set_default_size(as_int(geometry.get("width"), 1000), as_int(geometry.get("height"), 640))
    if geometry.get("maximized"):
        win.maximize()

    sl = SourceList()

    # ---- Daten laden (oder Beispieldaten) ----
    library = None
    if os.path.exists(DATA_FILE):
        try:
            library = storage.load(DATA_FILE, sl)
        except (OSError, ValueError, KeyError, TypeError) as err:
            print("Laden fehlgeschlagen:", err)
            os.replace(DATA_FILE, DATA_FILE + ".broken")       # nichts überschreiben
            print("Defekte Datei gesichert als", DATA_FILE + ".broken")
            sl.clear_source(PLAYLISTS)                          # evtl. halb geladene Playlists
            library = None
    if library is None:
        library, next_id = {}, 1
#        library = demo_library()
#        demo_playlists(sl)

    browser = TrackBrowser(library)
    player = PlayerBar(default_track=browser.current_track)
    player.set_volume(settings.get("volume", 80))
    player.set_muted(settings.get("muted", False))

    def refresh_groups():
        """Datumsordner und "Abgegeben" aus den Exemplaren aller Tracks neu ableiten."""
        owned, gone, all_rows, favorites = [], [], [], []
        for track in library.values():
            for copy in track.copies:
                if copy.status == "owned":
                    date = copy.date_purchased or (track.date_added if copy.format == "file" else "")
                    owned.append((copy.format, date, track.id))
                else:
                    gone.append((copy.status, track.id))
            dates = track.acquisition_dates()
            all_rows.extend((date, track.id) for date in dates or [""])
            if track.favorite:
                favorites.append((dates, track.genre_list(), track.id))
        sl.rebuild_groups(owned, gone, DATE_SOURCES,
                          library_specs=autolists.time_nodes(all_rows),
                          favorite_specs=autolists.favorites_nodes(favorites))

    refresh_groups()
    collapsed = settings.get("collapsed_sources")
    if isinstance(collapsed, list):                             # zuletzt eingeklappte Sources
        sl.set_collapsed([key for key in collapsed if isinstance(key, str)])

    # ---- Speichern: 1 s nach der letzten Änderung und beim Schließen ----
    pending = {"id": 0}

    def do_save():
        pending["id"] = 0
        try:
            storage.save(DATA_FILE, library, sl, settings)
        except OSError as err:
            print("Speichern fehlgeschlagen:", err)
        return GLib.SOURCE_REMOVE

    def schedule_save(*_args):
        if pending["id"]:
            GLib.source_remove(pending["id"])
        pending["id"] = GLib.timeout_add_seconds(1, do_save)

    def remember_window_state():
        """Fenstergröße, Breite der Seitenleiste, Höhe der Filtertabellen und Spalten merken."""
        geometry = settings.get("window")
        if not isinstance(geometry, dict):
            geometry = settings["window"] = {}
        if win.is_maximized():
            geometry["maximized"] = True                        # die Größe davor bleibt erhalten
        else:
            geometry.update(width=win.get_width(), height=win.get_height(), maximized=False)
        settings["collapsed_sources"] = sl.collapsed_sources()
        settings["sidebar_width"] = paned.get_position()
        settings["browser_height"] = browser.get_position()
        settings["table"] = browser.table_state()

    def on_close(_win):
        player.shutdown()
        sl.shutdown()
        browser.shutdown()
        remember_window_state()
        if pending["id"]:
            GLib.source_remove(pending["id"])
        do_save()                                               # immer, wegen Fenster und Spalten
        return False                                            # Fenster darf schließen

    win.connect("close-request", on_close)

    # ---- Änderungen an der Mediathek ----
    def library_changed():
        """Nach Import, Bearbeiten oder Löschen: Datumsgruppen und Ansicht neu aufbauen."""
        refresh_groups()
        item = sl.selected_item() or browser.context
        if item is not None:
            browser.show_item(item, keep_selection=True)
        else:
            browser.clear()
        schedule_save()

    def show_info(message, detail=""):
        dialog = Gtk.AlertDialog()
        dialog.set_message(message)
        dialog.set_detail(detail)
        dialog.set_buttons(["OK"])
        dialog.show(win)

    def delete_from_library(tracks):
        ids = {t.id for t in tracks}
        for tid in ids:
            library.pop(tid, None)
        sl.remove_track_refs(ids)                               # aus allen Playlists
        library_changed()                                       # leere Gruppen verschwinden

    def organize(tracks, announce=False):
        """Sortiert Dateien unter dem Basis-Pfad passend zu ihren Daten neu ein.

        announce=False (nach dem Bearbeiten): nur bei Fehlern eine Meldung.
        announce=True (von Hand ausgelöst): immer eine Zusammenfassung.
        """
        folder = settings.get("library_folder", "")
        if not folder:
            if announce:
                show_info("Kein Basis-Pfad gesetzt", "Lege ihn in den Einstellungen fest.")
            return
        moved, outside, problems = importer.organize_tracks(tracks, folder)
        if problems or announce:
            notes = []
            if outside:
                notes.append(f"{outside} Datei(en) liegen außerhalb des Basis-Pfads oder fehlen "
                             "und wurden nicht angefasst.")
            notes.extend(f"Fehlgeschlagen: {problem}" for problem in problems[:5])
            show_info(f"{moved} Datei(en) neu einsortiert", "\n".join(notes))

    def edit_tracks(tracks):
        def apply(changes):
            if not changes:
                return
            for track in tracks:
                track.apply_changes(changes)
            if (settings.get("reorganize", True)
                    and any(name in importer.ORGANIZE_FIELDS for name in changes)):
                organize(tracks)                                # Dateien folgen den neuen Daten
            library_changed()                                   # Exemplare bestimmen die Gruppen

        TrackEditor(win, tracks, apply).present()

    def new_track(_button=None):
        ctx = browser.context
        fmt = ctx.key if ctx is not None and ctx.key in DATE_SOURCES else "file"
        track = Track(max(library, default=0) + 1, title="Neuer Track",
                      date_added=datetime.date.today().isoformat(), copies=[Copy(format=fmt)])

        def apply(changes):
            track.apply_changes(changes)
            library[track.id] = track
            if ctx is not None and ctx.kind == "playlist":      # in der Playlist gleich mit anlegen
                ctx.track_ids.append(track.id)
            library_changed()

        TrackEditor(win, [track], apply, title="Neuer Track").present()

    def do_import(paths):
        """Importiert Dateien (Ordner werden durchsucht), egal ob per Dialog oder Drag & Drop."""
        files = importer.collect_audio_files(paths)
        if not files:
            show_info("Keine Audiodateien gefunden",
                      "Unterstützt: " + ", ".join(importer.AUDIO_SUFFIXES))
            return
        # Neue Tracks bekommen die Source, in der du gerade bist (sonst "File"),
        # sofern der Tag "Composer" keine nennt
        ctx = browser.context
        source = ctx.key if ctx is not None and ctx.key in DATE_SOURCES else "file"
        wants_copy = bool(settings.get("copy_on_import"))
        folder = settings.get("library_folder", "") if wants_copy else ""
        tracks, new, have_tags, problems = importer.import_paths(
            files, library, default_format=source, library_folder=folder)
        for track in new:
            library[track.id] = track
        copied = sum(1 for track in new if track.origin)

        in_playlist = 0
        if ctx is not None and ctx.kind == "playlist":          # in die offene Playlist aufnehmen
            for track in tracks:
                if track.id not in ctx.track_ids:
                    ctx.track_ids.append(track.id)
                    in_playlist += 1
        if new or in_playlist:
            library_changed()

        notes = [f"Format des Exemplars, wenn der Tag „Composer“ keines nennt: "
                 f"{SOURCE_LABELS.get(source, source)} (änderbar über „Eigenschaften …“)."]
        if len(tracks) > len(new):
            notes.append(f"{len(tracks) - len(new)} Datei(en) waren schon in der Mediathek.")
        if in_playlist:
            notes.append(f"{in_playlist} Track(s) in die Playlist „{ctx.title}“ aufgenommen.")
        if wants_copy and not folder:
            notes.append("Nicht kopiert: In den Einstellungen ist kein Basis-Pfad gesetzt.")
        elif folder and have_tags:
            notes.append(f"{copied} Datei(en) nach „{folder}“ kopiert.")
        notes.extend(f"Kopieren fehlgeschlagen: {problem}" for problem in problems[:5])
        if not have_tags:
            notes.append("Ohne das Modul mutagen (python3-mutagen) wurden nur die "
                         "Dateinamen als Titel übernommen" + (" und nichts kopiert." if folder else "."))
        show_info(f"{len(new)} Track(s) importiert", "\n".join(notes))

    def open_preferences(_button=None):
        def apply(values):
            settings.update(values)
            schedule_save()

        PreferencesWindow(win, settings, apply).present()

    def import_files(_button=None):
        dialog = Gtk.FileDialog(title="Audiodateien importieren")
        audio = Gtk.FileFilter(name="Audiodateien")
        for suffix in importer.AUDIO_SUFFIXES:
            audio.add_suffix(suffix)
        filters = Gio.ListStore(item_type=Gtk.FileFilter)
        filters.append(audio)
        dialog.set_filters(filters)
        dialog.set_default_filter(audio)

        def done(dlg, result):
            try:
                files = dlg.open_multiple_finish(result)
            except GLib.Error:                                  # abgebrochen
                return
            do_import([files.get_item(i).get_path() for i in range(files.get_n_items())
                       if files.get_item(i).get_path()])

        dialog.open_multiple(win, None, done)

    def on_delete_requested(_w, tracks):
        n = len(tracks)
        dialog = Gtk.AlertDialog()
        dialog.set_message("Aus der Mediathek löschen?" if n == 1
                           else f"{n} Tracks aus der Mediathek löschen?")
        dialog.set_detail("Die Auswahl wird auch aus allen Playlists entfernt. "
                          "Das lässt sich nicht rückgängig machen.")
        dialog.set_buttons(["Abbrechen", "Löschen"])
        dialog.set_cancel_button(0)
        dialog.set_default_button(0)

        def done(dlg, result):
            try:
                choice = dlg.choose_finish(result)
            except GLib.Error:                                  # Dialog geschlossen
                return
            if choice == 1:
                delete_from_library(tracks)

        dialog.choose(win, None, done)

    # ---- Verbindungen ----
    sl.connect("item-selected", lambda w, item: browser.show_item(item))

    def on_playlist_changed(_w, playlist):
        # anzeigen, falls die Playlist (oder ein Ordner darüber) gerade offen ist
        if browser.context is not None and is_inside(playlist, browser.context):
            browser.show_item(browser.context, keep_selection=True)
        schedule_save()

    def on_removed(_w, item):
        if browser.context is not None and is_inside(browser.context, item):
            browser.clear()
        schedule_save()

    sl.connect("playlist-changed", on_playlist_changed)
    sl.connect("item-removed", on_removed)
    sl.connect("item-renamed", schedule_save)
    sl.connect("structure-changed", schedule_save)
    browser.connect("playlist-edited", schedule_save)
    browser.connect("tracks-edited", lambda w, tracks: library_changed())   # Favoriten ändern Listen

    def on_organize_requested(_w, tracks):
        organize(tracks, announce=True)
        library_changed()

    browser.connect("organize-requested", on_organize_requested)

    def on_analyze_requested(_w, tracks):
        if not tracks:
            return
        # Check if we have a valid track with path
        track = tracks[0]
        if not track.path or not os.path.isfile(track.path):
            show_info("Keine Audiodatei", "Der Track hat keine (auffindbare) Audiodatei.")
            return
        try:
            from analysiswindow import AnalysisWindow           # braucht numpy und Cairo
        except ImportError as err:
            show_info("Analyse nicht verfügbar",
                      f"{err}\n\nBenötigt: sudo apt install python3-numpy python3-gi-cairo")
            return

        def apply(changes):
            track.apply_changes(changes)
            library_changed()

        # For multiple tracks, we'll analyze the first one and provide a way to analyze others
        if len(tracks) == 1:
            AnalysisWindow(win, track, player, apply).present()
        else:
            # Show info about batch analysis - for now just analyze the first track
            # In a more advanced implementation, we could create a batch analysis window
            dialog = Gtk.AlertDialog()
            dialog.set_message(f"{len(tracks)} Tracks ausgewählt")
            dialog.set_detail("Die Analyse wird nur für den ersten Track gestartet. " +
                            "Möchtest du alle Tracks analysieren?")
            dialog.set_buttons(["Abbrechen", "Nur ersten", "Alle"])
            dialog.set_default_button(1)
            dialog.set_cancel_button(0)

            def done(dlg, result):
                try:
                    choice = dlg.choose_finish(result)
                except GLib.Error:                                  # Dialog geschlossen
                    return
                if choice == 1:  # Only first track
                    AnalysisWindow(win, track, player, apply).present()
                elif choice == 2:  # All tracks (batch analysis) - show info about limitation
                    show_info("Batch-Analysis", 
                            f"Analyse für {len(tracks)} Tracks wird gestartet. " +
                            "Die Analyse wird nacheinander durchgeführt, um Ressourcen zu sparen.")
                    _analyze_tracks_sequential(tracks, player, apply)
            
            dialog.choose(win, None, done)
        
    def _analyze_tracks_sequential(tracks, player, apply_callback):
        """Analyze multiple tracks sequentially in a background thread"""
        import threading
        import time
        
        def analyze_worker():
            # Process each track sequentially to avoid resource issues
            for i, track in enumerate(tracks):
                if not track.path or not os.path.isfile(track.path):
                    continue
                
                try:
                    # Load and analyze the track using the existing analysis functions
                    from analysis import decode_mono, analyze_samples
                    import analysis
                    import beatgrid
                    
                    def progress(seconds):
                        pass  # Simple progress indicator
                    
                    samples = decode_mono(track.path, progress=progress)
                    result = analyze_samples(samples)
                    
                    # Apply the results to the track
                    if result:
                        # Create a simple grid for the track
                        grid = beatgrid.make_constant(result["bpm"], result["offset"])
                        cues = []
                        
                        # Update the track with analysis data
                        changes = {"grid": grid, "cues": cues}
                        track.apply_changes(changes)
                        
                except Exception as err:
                    print(f"Error analyzing track {track.id}: {err}")
                    continue
                
                # Add a small delay to allow UI updates and prevent blocking
                time.sleep(0.1)
            
            # Refresh the browser after batch analysis
            GLib.idle_add(library_changed)
        
        # Start the batch analysis in a background thread
        threading.Thread(target=analyze_worker, daemon=True).start()

    browser.connect("analyze-requested", on_analyze_requested)
    browser.connect("delete-requested", on_delete_requested)
    browser.connect("edit-requested", lambda w, tracks: edit_tracks(tracks))
    browser.connect("track-activated", lambda w, t: player.play_track(t))
    player.connect("error", lambda w, msg: show_info("Wiedergabe nicht möglich", msg))

    def on_player_settings(_w):
        settings["volume"] = player.volume
        settings["muted"] = player.muted
        schedule_save()

    player.connect("settings-changed", on_player_settings)

    # ---- Layout ----
    header = Gtk.HeaderBar()
    import_button = Gtk.Button(label="Importieren …")
    import_button.connect("clicked", import_files)
    new_button = Gtk.Button(label="Neuer Track …")
    new_button.connect("clicked", new_track)
    prefs_button = Gtk.Button(icon_name="preferences-system-symbolic", tooltip_text="Einstellungen")
    prefs_button.connect("clicked", open_preferences)
    header.pack_start(import_button)
    header.pack_start(new_button)
    header.pack_end(prefs_button)
    win.set_titlebar(header)

    sidebar = Gtk.ScrolledWindow(child=sl)
    paned = Gtk.Paned(start_child=sidebar, end_child=browser)
    paned.set_position(as_int(settings.get("sidebar_width"), 240))
    paned.set_resize_start_child(False)
    paned.set_shrink_start_child(False)
    paned.set_vexpand(True)
    browser.set_position(as_int(settings.get("browser_height"), 200))   # Höhe der Filtertabellen
    browser.apply_table_state(settings.get("table"))                    # Spaltenbreiten, Sortierung

    root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
    root.append(paned)
    root.append(Gtk.Separator())
    root.append(player)
    win.set_child(root)

    # Audiodateien und Ordner aus dem Dateimanager auf das Fenster ziehen = importieren
    drop_files = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY)

    def files_enter(_target, _x, _y):
        root.add_css_class("file-drop")
        return Gdk.DragAction.COPY

    def files_leave(_target):
        root.remove_css_class("file-drop")

    def files_drop(_target, value, _x, _y):
        root.remove_css_class("file-drop")
        paths = [f.get_path() for f in value.get_files() if f.get_path()]
        if not paths:
            return False

        def later():                                            # nach dem Ende des Drops starten
            do_import(paths)
            return GLib.SOURCE_REMOVE

        GLib.idle_add(later)
        return True

    drop_files.connect("enter", files_enter)
    drop_files.connect("leave", files_leave)
    drop_files.connect("drop", files_drop)
    root.add_controller(drop_files)
    win.present()

    # ---- Start: Mediathek anzeigen und markieren ----
    browser.show_item(sl.sources[LIBRARY])                      # Anzeige direkt befüllen

    def select_first():
        sl.selection.set_selected(0)                            # Markierung in der Sidebar
        return GLib.SOURCE_REMOVE

    GLib.idle_add(select_first)                                 # erst nach dem ersten Zeichnen


app = Gtk.Application(application_id="com.wellenwandler.Back2Back")
app.connect("activate", on_activate)
app.run()
