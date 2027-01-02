import datetime
import filecmp
import hashlib
import json
import os
import shutil
import sys
import threading
from copy import deepcopy

import gi

import renderer
renderer.choose()                       # vor dem Laden von GTK
gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gtk, Gdk, Gio, GLib

import analysisundo
import artistnames
import coverinput
import covers
import crashlog
import busy
import inventory
import inventorydialogs
import inventoryview
import autolists
import importer
import importfolder
import settingsfile
import shortcuts
import matching
import storage
import suggest
import synccards
import syncdialog
import merge3
import mixxxdb
import mixxxdialog
import mixxxsync
import movelog
import traktorsync
import firstrun
import tips
import waveform
import netdialog
import netsync
import purchases
import recordings
import tidal
import tidaldialog
import exportdialog
import itunesexport
import itunesexportdialog
import m3udialog
import navidromeapi as na
import navidromedialog
import discogs
import discogsdialog
import positionsdialog
import externalsync
import tagrules
import tagsync
import fieldsources
import keys
import labelprint
import labelrender
import smoketest
import smooth
import theme
from analysisbar import AnalysisBar
from deck import Deck
import deckcontrols
from deckcontrols import DeckControls
from dnd import install_css
from player import DEVICE_SETTING, LATENCY_SETTING, PlayerBar, set_latency_mode
import models
from models import Copy, Track, normalize_genres
from preferences import PreferencesWindow
from checktree import SEPARATOR, CheckTree
from sourcelist import (SourceList, LIBRARY, PLAYLISTS, SYNC, INVENTORY, SOURCE_LABELS, HIDDEN_SETTING, HIDDEN_LISTS_SETTING, is_import_item,
                        is_inside, TRACK_DND_PREFIX)
from trackbrowser import COPY_TAKEOVER, TrackBrowser
from trackeditor import TrackEditor, _available_height

DATA_FILE = storage.default_path()
NAVIDROME_DELAY = 60                    # Sekunden Ruhe nach einer Änderung bis zum Auto-Abgleich
DECK_MIN_HEIGHT = 380                   # Deck-Panel: Höhe, ab der es nicht mehr scrollt
DECK_SMALLEST = 120                     # … und mindestens so hoch, auch auf kleinen Bildschirmen

# Diese Sources bekommen eine Ordnerstruktur Jahr/Monat/Tag nach dem Kaufdatum der Exemplare
# (bei File-Exemplaren ohne Kaufdatum gilt das Datum, an dem der Track hinzugefügt wurde).
DATE_SOURCES = autolists.FORMAT_SOURCES
UNDIGITIZED_SOURCES = ("vinyl", "cd", "cassette")              # bekommen „Nicht digitalisiert“
SWITCH_MS = 250                         # so lange gleitet ein Schalter höchstens
FILE_CHECK_DELAY_MS = 2000                                      # Prüfung der Dateien nach Änderungen
# Wo Listen der Seitenleiste angehakt sein können: (Einstellung mit den Häkchen, Name)
LIST_USERS = (("mixxx_marks", "Mixxx"), ("traktor_marks", "Traktor"), ("navidrome_marks", "Navidrome"),
              ("tidal_marks", "Tidal"), ("export_marks", "USB-Export"), ("playlist_export_marks", "Playlist-Export"),
              (itunesexport.MARKS_SETTING, "iTunes-XML"))
# Track-Felder, die weder Listen noch Gruppen der Seitenleiste bestimmen (siehe TrackBrowser.depends_on)
LISTS_IGNORE = frozenset(("number", "title", "comment", "isrc", "year"))

def as_int(value, default):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def apply_deck_settings(deck, settings):
    """Beat-Einrasten und Länge der Auto-Loop aus den Einstellungen."""
    deck.snap = bool(settings.get("deck_snap", True))
    deck.analyze_key = bool(settings.get("deck_analyze_key", True))
    beats = as_float(settings.get("deck_loop_beats"), 4.0)
    if beats > 0:
        deck.loop_beats = int(beats) if beats == int(beats) else beats


def as_float(value, default):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


APP_ID = "com.wellenwandler.Back2Back"


def install_icon():
    """Programm-Icon aus icons/hicolor (neben main.py, im Windows-Paket unter _MEIPASS) für alle
    Fenster. Für Menü und Taskleiste unter Linux sorgt packaging/linux (Starter mit derselben
    Kennung wie die Anwendung)."""
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    icons = os.path.join(base, "icons")
    display = Gdk.Display.get_default()
    if display is not None and os.path.isdir(icons):
        Gtk.IconTheme.get_for_display(display).add_search_path(icons)
    Gtk.Window.set_default_icon_name(APP_ID)


def on_activate(app):
    install_css()
    install_icon()
    settings = storage.load_settings(DATA_FILE)     # Fenster, Spalten, Lautstärke, Importordner …
    models.set_color_names(settings.get("color_names"))  # eigene Farbnamen, vor dem Aufbau der Tabelle
    keys.set_format(settings.get("key_format"))                 # Tonart-Darstellung
    theme.apply(settings.get("theme"))                          # hell, dunkel oder wie das System
    waveform.set_colors(waveform.colors_from(settings))         # Farben der Wellenform
    tips.install()                                              # Tooltips ausführlich/kurz/aus
    tips.set_mode(settings.get(tips.SETTING, "full"))
    theme.set_text_scale(settings.get("text_scale", 100))      # Schriftgröße (z. B. für 5K-Monitore)
    tagrules.use(settings)
    covers.set_store(os.path.join(os.path.dirname(DATA_FILE), covers.STORE_FOLDER))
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
            sl.clear_source(SYNC)
            library = None
    if library is None:
        library = {}                                            # leer starten
    else:
        moved = movelog.recover(os.path.dirname(DATA_FILE), library.values())
        try:
            if moved:
                print(f"{moved} verschobene Datei(en) wiedergefunden: Das Programm endete vor dem Sichern")
                storage.save(DATA_FILE, library, sl, settings)
            movelog.clear(os.path.dirname(DATA_FILE))
        except OSError as err:
            print("Speichern fehlgeschlagen:", err)

    suggest.use(library.values)
    browser = TrackBrowser(library)
    player = PlayerBar()
    player.set_volume(settings.get("volume", 80))
    player.set_muted(settings.get("muted", False))
    set_latency_mode(settings.get(LATENCY_SETTING, "normal"))
    player.set_output_device(settings.get(DEVICE_SETTING, ""))  # greift beim ersten Abspielen

    deck = Deck(player)                                         # Cues, Loops und Raster des geladenen Tracks
    # Deck B (zum Vorbereiten von Übergängen): Lautstärke, Stummschaltung und Ausgabegerät wie
    # Deck A, gemischt wird mit dem Crossfader. Die Player dienen nur als Wiedergabe; bedient werden
    # sie über die Deck-Leiste (mixview), ohne numpy/Cairo über die Leiste von Player A.
    player_b = PlayerBar()
    player_b.set_volume(player.volume)
    player_b.set_muted(player.muted)
    player_b.set_output_device(settings.get(DEVICE_SETTING, ""))
    deck_b = Deck(player_b)
    decks, players = (deck, deck_b), (player, player_b)
    player.log_name, player_b.log_name = "A", "B"               # für die Mitschrift (playlog)
    active = {"index": 0}                                       # Deck für Editor und Tastenkürzel

    def reset_decks():
        for d in decks:
            d.reset()

    def notify_decks():
        for d in decks:
            d.notify()

    for d in decks:
        apply_deck_settings(d, settings)
    GLib.timeout_add(15, lambda: [d.poll() for d in decks] and True)    # Auto-Loops beim Überschreiten ihres Anfangs
    deck_toggle = Gtk.ToggleButton(label="Details", tooltip_text="Details des aktiven Decks: Cues, Loops, Beatgrid, Analyse (D)")
    # vexpand=False: sonst gibt das Panel (dessen Inhalt Platz beansprucht) dem Revealer einen
    # Anteil am freien Platz, und die Tabelle schließt nicht mehr bündig mit der Player-Leiste ab
    deck_revealer = Gtk.Revealer(transition_type=Gtk.RevealerTransitionType.SLIDE_UP,
                                 vexpand=False, valign=Gtk.Align.END)
    deck_error = None
    mix_view = None

    def on_mix_volume(value, muted):
        for p in players:
            p.set_volume(value)
            p.set_muted(muted)
        settings["volume"], settings["muted"] = value, muted
        save_when_quiet()

    def on_mix_tempo(index, tempo):
        values = list(settings.get("deck_tempo") or [{}, {}])[:2]
        values += [{}] * (2 - len(values))
        values[index] = tempo
        settings["deck_tempo"] = values                         # nur auf diesem Gerät
        save_when_quiet()

    def on_mix_drop(index, text):
        """Tracks aus der Tabelle auf eine Deck-Spur gezogen: den ersten dort laden."""
        if not isinstance(text, str) or not text.startswith(TRACK_DND_PREFIX):
            return False
        ids = [int(s) for s in text[len(TRACK_DND_PREFIX):].split(",") if s.isdigit()]
        lib = browser.library
        tracks = [lib[i] for i in ids if i in lib]
        if not tracks:
            return False
        GLib.idle_add(lambda: on_deck_requested(None, tracks, index) and False, priority=GLib.PRIORITY_DEFAULT)   # nach dem Drop
        return True

    def on_mix_window(seconds):
        settings["deck_zoom"] = seconds                         # nur auf diesem Gerät
        save_when_quiet()

    def on_mix_remaining(on):
        settings["deck_remaining"] = on                         # nur auf diesem Gerät
        save_when_quiet()

    def on_mix_mode(_m, two):
        settings["two_decks"] = two                             # nur auf diesem Gerät
        save_when_quiet()

    def on_mix_minimized(_m, on):
        settings["decks_minimized"] = on                        # nur auf diesem Gerät
        save_when_quiet()

    try:
        from deckpanel import CUE_LIST_FULL, CUE_LIST_SMALL, DeckPanel                         # braucht numpy und Cairo
        from mixview import MixView
        deck_panels = [DeckPanel(d, p) for d, p in zip(decks, players)]
        mix_view = MixView(list(zip(decks, players)), deck_panels,
                           two=settings.get("two_decks", True), details=deck_toggle,
                           volume=player.volume, muted=player.muted, on_volume=on_mix_volume,
                           tempo=settings.get("deck_tempo") or (), on_tempo=on_mix_tempo,
                           window=settings.get("deck_zoom", 8.0), on_window=on_mix_window,
                           on_drop=on_mix_drop, remaining=settings.get("deck_remaining", False),
                           on_remaining=on_mix_remaining, minimized=settings.get("decks_minimized", False))
        mix_view.connect("active-changed", lambda _m, i: active.update(index=i))
        mix_view.connect("mode-changed", on_mix_mode)
        mix_view.connect("minimized-changed", on_mix_minimized)
        deck_scroll = Gtk.ScrolledWindow(
            child=mix_view.editors, min_content_height=DECK_MIN_HEIGHT, max_content_height=640,
            propagate_natural_height=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        # Ist es zu niedrig, scrollt der ganze Bereich; sonst schrumpfen erst die Cue-Listen auf eine Zeile
        deck_scroll.get_child().set_vscroll_policy(Gtk.ScrollablePolicy.NATURAL)
        deck_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        deck_box.append(Gtk.Separator(css_classes=["b2b-line"]))   # Trennlinie zur Tabelle
        deck_box.append(deck_scroll)
        deck_revealer.set_child(deck_box)
        bottom_bar = mix_view                                   # die Decks statt einer Player-Leiste
    except ImportError as err:
        deck_error = str(err)
        player.append(DeckControls(deck, player))               # Rückfall: Leiste von Player A
        player.append(deck_toggle)
        bottom_bar = player

    group_state = {"entries": {}}                               # zuletzt eingeordnete Tracks je Source

    def refresh_groups():
        """Die Listen unter den Sources (siehe autolists.groups_of) und "Abgegeben" aus allen Tracks neu ableiten."""
        gone = []
        entries = group_state["entries"] = {key: [] for key in autolists.GROUPED_SOURCES}
        undigitized = {}                                        # Format: Tracks ohne Audiodatei
        wanted = []                                             # Tracks mit gesuchtem Exemplar
        tagged = []                                             # (Tags, Track-id)
        for track in library.values():
            if track.tags:
                tagged.append((track.tag_list(), track.id))
            for copy in track.copies:
                if copy.status == "owned":
                    if copy.format in autolists.FORMAT_SOURCES:
                        entries[copy.format].append(autolists.Entry(track, (track.copy_date(copy),)))
                    if not track.path and copy.format in UNDIGITIZED_SOURCES:
                        ids = undigitized.setdefault(copy.format, [])
                        if track.id not in ids:
                            ids.append(track.id)
                elif copy.status != "wanted":
                    gone.append((copy.status, copy.date_gone, track.id))
            if track.has_wanted_copy():
                wanted.append(track.id)
            if track.is_wanted():                               # nur auf der Wunschliste
                continue
            entry = autolists.Entry(track, track.acquisition_dates())
            entries["library"].append(entry)
            if track.favorite:
                entries["favorites"].append(entry)
        gone.sort(key=lambda entry: entry[1] or "", reverse=True)   # innerhalb der Listen: neueste zuerst
        # Standorte: benutzte und angelegte; jeder benutzte bleibt als Liste, bis man ihn entfernt
        locations = inventory.locations(library.values(), settings.get(inventory.LOCATIONS_SETTING) or [])
        if locations != settings.get(inventory.LOCATIONS_SETTING):
            settings[inventory.LOCATIONS_SETTING] = locations
        limit = autolists.limit_of(settings)
        grouped = {key: autolists.source_nodes(key, found, autolists.groups_of(settings, key), limit)
                   for key, found in entries.items()}
        sl.rebuild_groups(grouped, gone, undigitized=undigitized, wanted=wanted, favorites=bool(entries["favorites"]),
                          tag_specs=autolists.tag_nodes(tagged), locations=locations, limit=limit)

    if autolists.GROUPS_SETTING not in settings:                # Mediatheken von früher behalten ihre Favoriten-Listen
        settings[autolists.GROUPS_SETTING] = dict(autolists.OLD_GROUPS) if library else {}
    sl.set_groups_source(lambda key: autolists.groups_of(settings, key))
    sl.set_hidden_lists(settings.get(HIDDEN_LISTS_SETTING))
    refresh_groups()
    hidden = settings.get(HIDDEN_SETTING)
    if isinstance(hidden, list):                                # von Hand ausgeblendete Sources
        sl.set_hidden_sources([key for key in hidden if isinstance(key, str)])
    collapsed = settings.get("collapsed_sources")
    if isinstance(collapsed, list):                             # zuletzt eingeklappte Sources
        sl.set_collapsed([key for key in collapsed if isinstance(key, str)])

    # ---- Speichern: 1 s nach der letzten Änderung und beim Schließen ----
    pending = {"id": 0, "quiet": False, "timer": False, "changed": False}   # quiet: siehe save_when_quiet
    saved_hooks = []                                            # nach jedem Speichern gerufen
    closing_hooks = []                                          # beim Schließen, vor dem letzten Speichern

    def do_save(background=False):
        """Speichern. background: nur der Schnappschuss im Hauptthread, Schreiben im Hintergrund
        (geplantes Speichern nach Änderungen); sonst sofort und erst danach zurück."""
        pending["id"], pending["quiet"], pending["changed"] = 0, False, True
        for hook in saved_hooks:
            hook()
        try:
            if background:
                storage.save_in_background(DATA_FILE, library, sl, settings)
            else:
                storage.save(DATA_FILE, library, sl, settings)
        except OSError as err:
            print("Speichern fehlgeschlagen:", err)
        return GLib.SOURCE_REMOVE

    def save_now():
        """Sofort speichern (wirft OSError); vor dem Merken eines Abgleich-Stands nötig."""
        if pending["id"]:
            GLib.source_remove(pending["id"])
            pending["id"] = 0
        pending["changed"] = True
        storage.save(DATA_FILE, library, sl, settings)

    def save_ahead():
        """Stand festhalten und im Hintergrund schreiben. Was erst danach geschehen darf, läuft in einem eigenen
        Thread und beginnt mit storage.background.finish(): Auf eine beschäftigte Festplatte kann das Umbenennen
        der Datei Sekunden warten, das Fenster stünde so lange."""
        if pending["id"]:
            GLib.source_remove(pending["id"])
            pending["id"] = 0
        pending["changed"] = True
        storage.save_in_background(DATA_FILE, library, sl, settings)

    def save_edit():
        """Von Hand Bearbeitetes gleich im Hintergrund sichern, bevor die Ansicht neu aufgebaut wird: Es
        ist dann auch da, wenn dabei etwas schiefgeht."""
        if pending["id"]:
            GLib.source_remove(pending["id"])
        do_save(background=True)

    def schedule_save(*_args):
        if pending["id"]:
            GLib.source_remove(pending["id"])
        pending["id"], pending["changed"] = GLib.timeout_add_seconds(1, do_save, True), True

    def save_when_quiet():
        """Deck-Einstellungen (Tempo, Keylock, Lautstärke …) sichern, sobald nichts spielt: Gespeichert wird immer
        die ganze Mediathek, das muss nicht bei jedem Handgriff während der Wiedergabe sein. Speichert vorher
        etwas anderes oder schließt das Fenster, gehen sie mit."""
        def check():
            if pending["quiet"] and any(p.mode == "playing" for p in players):
                return GLib.SOURCE_CONTINUE
            if pending["quiet"]:
                schedule_save()
            pending["timer"] = False
            return GLib.SOURCE_REMOVE
        pending["quiet"] = True
        if not pending["timer"]:
            pending["timer"] = True
            GLib.timeout_add_seconds(2, check)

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
        settings["browser_filters"] = filters_setting()
        settings["table"] = browser.table_state()

    def on_close(_win):
        for p in players:
            p.shutdown()
        analysis_bar.finish()
        sl.shutdown()
        browser.shutdown()
        inventory_view.shutdown()
        remember_window_state()
        if pending["id"]:
            GLib.source_remove(pending["id"])
        for hook in closing_hooks:
            hook()
        do_save()                                               # immer, wegen Fenster und Spalten
        return False                                            # Fenster darf schließen

    win.connect("close-request", on_close)

    # ---- Änderungen an der Mediathek ----
    def lists_depend_on(names):
        """Bestimmen diese Felder der Tracks eine Liste oder Gruppe der Seitenleiste?"""
        by_year = any(autolists.RELEASED in autolists.groups_of(settings, key) for key in autolists.GROUPED_SOURCES)
        return not LISTS_IGNORE.issuperset(names) or by_year and "year" in names

    def library_changed(check_files=True, save=True, tracks=None):
        """Nach Import, Bearbeiten oder Löschen: Datumsgruppen und Ansicht neu aufbauen.
        check_files: danach prüfen, ob die Audiodateien noch da sind (nicht nötig, wenn sich nur
        Angaben wie Favorit oder Tags geändert haben). save: gleich speichern (nicht nötig nach save_edit).
        tracks: nur diese haben sich geändert (geht bei einer großen Mediathek schneller)."""
        if check_files:                     # allgemeine Änderung: Suchtext/Filterwerte neu ableiten
            for track in library.values() if tracks is None else tracks:
                track.forget_derived()
        refresh_groups()
        if check_files:
            schedule_file_check()
        item = sl.selected_item() or browser.context
        if item is not None and item.key == INVENTORY:
            pass                                                # refresh_inventory zeigt es neu
        elif item is not None:
            browser.show_item(item, keep_selection=True)
        else:
            browser.clear()
        refresh_inventory()
        if save:
            schedule_save()

    def show_info(message, detail=""):
        dialog = Gtk.AlertDialog()
        dialog.set_message(message)
        dialog.set_detail(detail)
        dialog.set_buttons(["OK"])
        dialog.show(win)

    def delete_from_library(tracks, with_files=False):
        ids = {t.id for t in tracks}
        folder = settings.get("library_folder", "")
        files = importer.managed_paths(tracks, library, folder) if with_files else []
        for p in players:
            if p.track is not None and p.track in tracks:
                p.stop()                                        # läuft gerade einer der Tracks
        for tid in ids:
            library.pop(tid, None)
        sl.remove_track_refs(ids)                               # aus allen Playlists
        library_changed()                                       # leere Gruppen verschwinden
        if files:
            trashed, removed, problems = importer.delete_files(files, folder)
            notes = []
            if removed:
                notes.append(f"{removed} Datei(en) ließen sich nicht in den Papierkorb legen und "
                             "wurden endgültig gelöscht.")
            notes.extend(f"Fehlgeschlagen: {problem}" for problem in problems[:5])
            if notes:
                show_info(f"{trashed} Datei(en) in den Papierkorb gelegt", "\n".join(notes))

    def organize(tracks, announce=False):
        """Sortiert Dateien unter dem Basis-Pfad passend zu ihren Daten neu ein (im Hintergrund,
        mit Fortschritt; danach wird die Ansicht neu aufgebaut).

        announce=False (nach dem Bearbeiten): nur bei Fehlern eine Meldung.
        announce=True (von Hand ausgelöst): immer eine Zusammenfassung.
        """
        folder = settings.get("library_folder", "")
        if not folder:
            if announce:
                show_info("Kein Basis-Pfad gesetzt", "Lege ihn in den Einstellungen fest.")
            return
        tracks = list(tracks)
        assigned = []

        def work(progress, cancelled):
            return importer.organize_tracks(
                tracks, folder, copy_outside=announce, progress=progress, cancelled=cancelled,
                assign=lambda track, name, value: assigned.append((track, name, value)),
                before_move=lambda old, new: movelog.note(os.path.dirname(DATA_FILE), old, new))

        def done(result, error):
            for track, name, value in assigned:                 # erst jetzt, im Hauptthread
                setattr(track, name, value)
            if assigned:                                        # an den Listen ändert ein anderer Pfad nichts
                schedule_save()                                 # bis dahin kennt movelog die neuen Orte
                schedule_file_check()
                show_covers()
            if error is not None:
                show_info("Einsortieren fehlgeschlagen", str(error))
                return
            moved, copied, outside, problems = result
            if problems or announce:
                notes = []
                if copied:
                    notes.append(f"{copied} Datei(en) von außerhalb in den Basis-Pfad kopiert "
                                 "(die Originale bleiben liegen).")
                if outside:
                    notes.append(f"{outside} Datei(en) fehlen und wurden übersprungen."
                                 if announce else
                                 f"{outside} Datei(en) liegen außerhalb des Basis-Pfads oder fehlen "
                                 "und wurden nicht angefasst.")
                if panel.cancelled:
                    notes.append("Abgebrochen; die übrigen Dateien bleiben, wo sie sind.")
                notes.extend(f"Fehlgeschlagen: {problem}" for problem in problems[:5])
                title = (f"{moved + copied} Datei(en) im Basis-Pfad geordnet" if announce
                         else f"{moved} Datei(en) neu einsortiert")
                show_info(title, "\n".join(notes))

        panel = busy.run("Dateien einsortieren", work, done)

    # ---- Raster und Cues nach einem Wechsel der Audiodatei: Liste „Abgleich → Dateien → Raster prüfen“ ----
    def grid_checks():
        """ids der Tracks, deren Raster und Cues noch zu prüfen sind."""
        return [tid for tid in settings.get("grid_check") or [] if tid in library]

    def set_grid_check(tracks, needed):
        ids = {t.id for t in tracks}
        settings["grid_check"] = [i for i in grid_checks() if i not in ids] + (sorted(ids) if needed else [])
        show_file_lists()
        schedule_save()

    def same_file(old, new):
        try:
            return bool(old) and (os.path.samefile(old, new) or filecmp.cmp(old, new, shallow=False))
        except OSError:                                         # die alte gibt es nicht mehr
            return False

    def only_moved(track, old):
        """Datei nur umgezogen? Die alte gibt es nicht mehr, Dateiname und Länge sind gleich. Vor dem Übernehmen der
        neuen Länge fragen."""
        if not old or os.path.exists(old) or os.path.basename(old).casefold() != os.path.basename(track.path).casefold():
            return False
        length = importer.read_length(track.path)
        return bool(length and track.duration and abs(length - track.duration) <= 1)

    def on_grid_checked(_browser, tracks):
        set_grid_check(tracks, False)

    def reload_decks(track):
        """Der Track hat eine andere Audiodatei: angehaltene Decks laden sie; laufende spielen weiter."""
        for p, d in zip(players, decks):
            if p.track is track and p.mode != "playing" and os.path.isfile(track.path or ""):
                p.load_track(track, start=d.load_start(track))

    def ask_grid_check(track):
        dialog = Gtk.AlertDialog()
        dialog.set_message("Raster und Cues prüfen?")
        dialog.set_detail(f"„{track.title}“ hat jetzt eine andere Audiodatei. Beginnt sie früher oder später als die "
                          "alte, liegen Beatgrid, Cues und Loops daneben.\n\n„Später“: Der Track steht unter "
                          "„Abgleich → Dateien → Raster prüfen“.")
        dialog.set_buttons(["Später", "Jetzt prüfen"])
        dialog.set_cancel_button(0)
        dialog.set_default_button(1)

        def done(dlg, result):
            try:
                choice = dlg.choose_finish(result)
            except GLib.Error:
                return
            if choice == 1:
                edit_tracks([track], show_grid=True)
        dialog.choose(win, None, done)

    def managed_base():
        """Der Basis-Pfad, wenn Back2Back die Dateien dorthin kopiert und dort verwaltet, sonst ""."""
        return settings.get("library_folder", "") if settings.get("copy_on_import") else ""

    def show_covers():
        """Ein Bild hat sich geändert oder ist dazugekommen: alle Ansichten neu."""
        browser.refresh_covers()
        inventory_view.refresh_cells()
        return GLib.SOURCE_REMOVE

    def cover_album(track):
        """Das eigene Bild von track für die übrigen Tracks seines Albums (im Basis-Pfad gilt dort cover.png)."""
        base = managed_base()
        for other in covers.album_mates(track, library.values()):
            if not (base and other.path and importer._inside(other.path, base)):
                other.cover = track.cover

    def edit_tracks(tracks, show_grid=False, siblings=None):
        """siblings: (Tracks der angezeigten Liste, Stelle), damit der Editor darin blättern kann."""
        def needs_check(track):
            return track.id in grid_checks()

        def apply(changes):
            tracks = editor.tracks                              # beim Blättern immer wieder ein anderer
            single = tracks[0] if len(tracks) == 1 else None
            if single is not None and needs_check(single) and editor.grid_checked:
                set_grid_check(tracks, False)
            if editor.open_deck:
                GLib.idle_add(open_free_deck, single, priority=GLib.PRIORITY_DEFAULT)
            if not changes:
                if editor.cover_changed:                        # nur die cover.png im Basis-Pfad
                    show_covers()
                return
            before = single.path if single is not None else None
            if editor.cover_changed:
                GLib.idle_add(show_covers, priority=GLib.PRIORITY_DEFAULT)
            analyzed_before = analysisundo.state(single) if editor.analyzed else None
            for track in tracks:
                track.apply_changes(changes)
            if editor.cover_for_album:
                cover_album(single)
            if analyzed_before is not None:
                analysisundo.remember(single, analyzed_before)
            new_file = "path" in changes and single.path and not (
                same_file(before, single.path) or only_moved(single, before))
            if new_file:
                single.duration = importer.read_length(single.path) or single.duration
                if (single.grid or single.cues) and not editor.grid_checked:
                    set_grid_check(tracks, True)
                    if not editor.stepping:                     # sonst steht er unter „Raster prüfen“
                        ask_grid_check(single)
            if "path" in changes:
                reload_decks(single)
            if "grid" in changes or "cues" in changes:
                for p, d in zip(players, decks):
                    if p.track is single:
                        d.refresh()
            if (settings.get("reorganize", True)
                    and any(name in importer.ORGANIZE_FIELDS for name in changes)):
                organize(tracks)                                # Dateien folgen den neuen Daten
            save_edit()
            if not lists_depend_on(changes) and not browser.depends_on(changes):
                refresh_inventory()
            else:
                library_changed(save=False, tracks=tracks)          # Exemplare bestimmen die Gruppen

        editor = TrackEditor(win, tracks, apply, sound=lambda: (player.volume, player.muted), needs_check=needs_check,
                             show_grid=show_grid or len(tracks) == 1 and needs_check(tracks[0]),
                             cover_base=managed_base(), siblings=siblings if len(tracks) == 1 else None,
                             on_step=browser.mark_track, snap=decks[0].snap,
                             pause_decks=pause_decks, keys_of=lambda name: shortcut_manager.keys_of(name))
        editor.present()

    def pause_decks():
        """Laufende Decks anhalten (für das Vorhören im Track-Editor); lief eines?"""
        running = [p for p in players if p.mode == "playing"]
        for p in running:
            p.toggle()
        return bool(running)

    def open_free_deck(track):
        """In ein Deck laden, das nicht läuft (zuerst Deck A)."""
        two = mix_view is not None and mix_view.two
        free = [i for i, p in enumerate(players[:2 if two else 1]) if p.mode != "playing" or p.track is track]
        if not free:
            show_info("Die Decks laufen" if two else "Das Deck läuft", "Halte ein Deck an und öffne den Track dann per "
                      "Rechtsklick → „In Deck laden“. Gesichert ist alles.")
        else:
            index = next((i for i in free if players[i].track is track), free[0])
            on_deck_requested(None, [track], index)
            deck_toggle.set_active(True)
        return GLib.SOURCE_REMOVE

    def new_track(_button=None):
        ctx = browser.context
        fmt = ctx.key if ctx is not None and ctx.key in DATE_SOURCES else "file"
        track = Track(max(library, default=0) + 1, title="Neuer Track",
                      date_added=datetime.date.today().isoformat(), copies=[Copy(format=fmt)])

        def apply(changes):
            track.apply_changes(changes)
            library[track.id] = track
            if editor.cover_for_album:
                cover_album(track)
            if ctx is not None and ctx.kind == "playlist":      # in der Playlist gleich mit anlegen
                ctx.track_ids.append(track.id)
            library_changed()

        editor = TrackEditor(win, [track], apply, title="Neuer Track", cover_base=managed_base())
        editor.present()

    def do_import(paths):
        """Importiert Dateien (Ordner werden durchsucht), egal ob per Dialog oder Drag & Drop."""
        ctx = browser.context
        fallback = settings.get("default_format", "file")
        source = (ctx.key if ctx is not None and ctx.key in DATE_SOURCES
                  else fallback if fallback in DATE_SOURCES else "file")
        wants_copy = bool(settings.get("copy_on_import"))
        folder = settings.get("library_folder", "") if wants_copy else ""
        options = dict(default_format=source, library_folder=folder,
                       artist_exceptions=artistnames.exceptions_from(settings),
                       save_covers=bool(settings.get("save_covers", True)))

        def work(progress, cancelled):
            progress("Suche Audiodateien …", None)
            files = importer.collect_audio_files(paths)
            if not files:
                return None
            return importer.import_paths(files, library, progress=progress, cancelled=cancelled,
                                         **options)

        def done(result, error):
            if error is not None:
                show_info("Import fehlgeschlagen", str(error))
            elif result is None:
                show_info("Keine Audiodateien gefunden",
                          "Unterstützt: " + ", ".join(importer.AUDIO_SUFFIXES))
            else:
                finish_import(result, ctx, source, wants_copy, folder)

        busy.run("Dateien importieren", work, done)

    def finish_import(result, ctx, source, wants_copy, folder):
        """Importierte Tracks in die Mediathek (und die offene Playlist) übernehmen."""
        tracks, new, have_tags, problems = (result.tracks, result.new, result.have_tags,
                                            result.problems)
        for track in new:
            if track.id in library:                             # inzwischen vergeben (Import lief im Hintergrund)
                track.id = max(library) + 1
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

        notes = [f"Format der Exemplare: "
                 f"{SOURCE_LABELS.get(source, source)} (änderbar über „Eigenschaften …“)."]
        if len(tracks) > len(new):
            notes.append(f"{len(tracks) - len(new)} Datei(en) waren schon in der Mediathek.")
        if in_playlist:
            notes.append(f"{in_playlist} Track(s) in die Playlist „{ctx.title}“ aufgenommen.")
        if result.covers:
            notes.append(f"{result.covers} Cover aus den Tags übernommen.")
        if wants_copy and not folder:
            notes.append("Nicht kopiert: In den Einstellungen ist kein Basis-Pfad gesetzt.")
        elif folder and have_tags:
            notes.append(f"{copied} Datei(en) nach „{folder}“ kopiert.")
        notes.extend(f"Kopieren fehlgeschlagen: {problem}" for problem in problems[:5])
        if not have_tags:
            notes.append("Ohne das Modul mutagen (python3-mutagen) wurden nur die "
                         "Dateinamen als Titel übernommen" + (" und nichts kopiert." if folder else "."))
        if result.cancelled:
            notes.append("Abgebrochen; die übrigen Dateien wurden nicht importiert.")
        show_info(f"{len(new)} Track(s) importiert", "\n".join(notes))

    backup_folder = os.path.join(os.path.dirname(DATA_FILE), "backups")

    def make_backup():
        """Speichert sofort und legt eine Kopie der Datenbank in backups/ ab (die letzten 10 bleiben)."""
        if pending["id"]:
            GLib.source_remove(pending["id"])
        do_save()
        return copy_backup()

    def copy_backup():
        """Kopie der zuletzt gespeicherten Datenbank (auch aus einem anderen Thread, nach save_ahead)."""
        storage.background.finish()
        folder = backup_folder
        os.makedirs(folder, exist_ok=True)
        stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        target = os.path.join(folder, f"library-{stamp}.json")
        shutil.copy2(DATA_FILE, target)
        for old in sorted(f for f in os.listdir(folder) if f.startswith("library-"))[:-max(1, as_int(settings.get("backup_keep"), 10))]:
            try:
                os.remove(os.path.join(folder, old))
            except OSError:
                pass
        return target

    def apply_sync(kind, changes, nodes, options):
        try:
            backup = make_backup()
        except OSError as err:
            show_info("Abgleich abgebrochen", f"Die Sicherung ist fehlgeschlagen: {err}")
            return False
        for change in changes:
            change.apply()
        for track in {t.id: t for c in changes for t in c.tracks}.values():
            track.update_summary()
        moved = {t.id: t for c in changes if c.kind in importer.ORGANIZE_FIELDS for t in c.tracks}
        if moved and settings.get("reorganize", True):
            organize(list(moved.values()))                      # Dateien folgen den neuen Daten
        made = ""
        if options.get("lists") is not None:
            sl.set_sync_lists(kind, options["lists"])           # „Fehlt in …“, „Unklar zugeordnet“
        if options.get("playlists"):                            # „Abgleich → …“ aktualisieren
            folder = sl.import_folder(kind, create=bool(nodes))
            if folder is not None:
                diff = externalsync.diff_playlists(storage._export_nodes(folder), nodes)
                sl.sync_tree(folder, nodes)
                made = f"\n{diff.summary()} („Abgleich → {folder.title}“)."
        reset_decks()                                           # geladene Tracks: Cues/Raster neu zeigen
        library_changed()
        counts = {}
        for change in changes:
            counts[change.kind] = counts.get(change.kind, 0) + 1
        show_info("Abgleich angewendet",
                  (", ".join(sorted(f"{externalsync.FIELD_LABELS.get(k, k)}: {v}"
                                    for k, v in counts.items() if k != "id"))
                   or "Keine Track-Änderungen.") + made +
                  f"\nSicherung vorher: {backup}")

    def sources_agreed():
        """Der erste gemerkte Stand erweitert das Format der Mediathek: vorher sichern."""
        if not settings.get(fieldsources.BACKUP_SETTING):
            try:
                make_backup()
            except OSError as err:
                print("Sicherung vor der Umstellung fehlgeschlagen:", err)
                return
            settings[fieldsources.BACKUP_SETTING] = True
        schedule_save()

    def open_sources(window, after):
        open_preferences(tab="sources", parent=window, after=after)

    # ---- Tags der Audiodateien neu einlesen ----
    tags_state_file = os.path.join(os.path.dirname(DATA_FILE), "tags-stand.json")

    def read_tags(tracks=None, everything=False):
        """tracks: diese Tracks; ohne Angabe die ganze Mediathek, aber nur seit dem letzten Mal
        geänderte Dateien (everything: alle)."""
        if not importer.can_read_tags():
            show_info("Tags nicht lesbar", "Dafür fehlt das Python-Modul mutagen.")
            return
        whole = tracks is None
        by_id = {t.id: t for t in (library.values() if whole else tracks) if t.path}
        if not by_id:
            show_info("Keine Audiodateien", "Keiner dieser Tracks hat eine Audiodatei.")
            return
        entries = [(t.id, t.uid, t.path) for t in by_id.values()]
        state = tagsync.load_state(tags_state_file, settings) if whole and not everything else None

        def done(result, error):
            if error is not None:
                show_info("Tags neu einlesen fehlgeschlagen", str(error))
                return
            if result is None:                                  # abgebrochen
                return
            records, stamps, unchanged, problems = result
            if unchanged and not records:
                offer_all(unchanged, problems)
                return
            if not records:
                show_info("Keine Datei lesbar", "\n".join(problems[:10]))
                return

            def remember():
                files = tagsync.load_state(tags_state_file, settings)
                files.update(stamps)
                known = {t.uid for t in library.values()}
                try:
                    tagsync.save_state(tags_state_file, settings, {u: s for u, s in files.items() if u in known})
                except OSError as err:
                    print("Stand der Datei-Tags nicht gespeichert:", err)
            syncdialog.show_tags(win, by_id, records, unchanged, problems, show_info, apply_sync,
                                 settings, sources_agreed, open_sources, remember)
        busy.run("Tags neu einlesen", lambda progress, cancelled: tagsync.read(
            entries, state, progress, cancelled), done)

    def offer_all(unchanged, problems):
        dialog = Gtk.AlertDialog()
        dialog.set_message("Keine geänderten Dateien")
        dialog.set_detail(f"{unchanged} Datei(en) sind seit dem letzten Einlesen unverändert."
                          + (f" {len(problems)} fehlen oder sind nicht lesbar." if problems else ""))
        dialog.set_buttons(["Schließen", "Alle neu lesen"])
        dialog.set_cancel_button(0)
        dialog.set_default_button(0)

        def chosen(dlg, result):
            try:
                if dlg.choose_finish(result) == 1:
                    read_tags(everything=True)
            except GLib.Error:
                pass
        dialog.choose(win, None, chosen)

    def traktor_card():
        """Karte „Zu Traktor schicken“ mit den gemerkten Schaltern."""
        saved = mixxxdialog.saved_options(settings, mixxxdialog.traktor_side())
        return synccards.direction_card("Traktor", traktor_direction,
                                        (saved["data_push"], saved["create"], saved["playlists_export"]))

    def start_sync(kind, path=None, auto=False, into=None):
        def existing_playlists(kind):
            folder = sl.import_folder(kind)
            return storage._export_nodes(folder) if folder is not None else None

        def unchanged(was_auto):
            schedule_save()                                     # Stand der XML-Datei merken
            if was_auto and not auto_quiet.get("quiet"):
                show_info(f"Automatisch mit {syncdialog.TITLES[kind]} abgeglichen",
                          f"Nichts zu übernehmen: die Mediathek ist auf dem Stand der "
                          f"{syncdialog.XML_NAMES[kind]}.")

        syncdialog.start(win, kind, library, show_info, apply_sync, settings,
                         existing_playlists=existing_playlists, path=path, auto=auto,
                         on_unchanged=unchanged, on_agreed=sources_agreed, open_sources=open_sources,
                         direction=traktor_card() if kind == "traktor" else None,
                         into=into)

    def start_discogs():
        discogsdialog.start(win, library, show_info, apply_sync, settings, sources_agreed, open_sources)

    def open_positions():
        positionsdialog.PositionsWindow(
            win, library, browser._selected_tracks(), os.path.dirname(DATA_FILE), settings,
            lambda changes: apply_sync("discogs", changes, [], {}), schedule_save).present()

    auto_quiet = {"quiet": True}                                # beim Start: „nichts zu tun“ nicht melden

    def check_xml(kind):
        """Beim Start: Ist die gemerkte rekordbox.xml, collection.nml bzw. iTunes-Mediathek neuer als beim letzten
        Abgleich? Je nach Einstellung mit Fenster (Vorschau) oder ohne Fenster abgleichen. Traktor in beide Richtungen
        vergleicht immer: Geändert haben kann sich auch etwas in Back2Back."""
        mode = syncdialog.auto_mode(settings, kind)
        if mode != "off" and kind == "traktor" and traktor_both_ways():
            path = traktorsync.find_nml(settings.get(syncdialog.TRAKTOR_XML_SETTING, ""))
            if path:
                auto_traktor(path, window=mode == "ask")
            return GLib.SOURCE_REMOVE
        if mode == "off" or not syncdialog.xml_is_newer(settings, kind):
            return GLib.SOURCE_REMOVE
        path = syncdialog.saved_xml(settings, kind)
        start_sync(kind, path=path, auto=mode == "auto")       # "ask": Fenster mit Vorschau
        return GLib.SOURCE_REMOVE

    def notice_sources():
        """Einmalig die Hauptquellen aus den früheren Einstellungen festhalten und melden, wenn dabei
        mehrere Quellen bei denselben Attributen Vorrang hatten."""
        conflicts = fieldsources.freeze(settings)
        if conflicts is None:
            return GLib.SOURCE_REMOVE
        schedule_save()
        if not conflicts:
            return GLib.SOURCE_REMOVE
        dialog = Gtk.AlertDialog()
        dialog.set_message("Je Attribut eine Hauptquelle")
        dialog.set_detail("Bisher hatten beim Abgleich mehrere Quellen Vorrang bei: "
                          + ", ".join(fieldsources.LABELS[f] for f in conflicts)
                          + ". Es galt die zuletzt abgeglichene, und die ist jetzt eingestellt. "
                          "Unter Einstellungen → Quellen kannst du das ändern.")
        dialog.set_buttons(["Später", "Quellen öffnen"])
        dialog.set_cancel_button(0)
        dialog.set_default_button(1)

        def chosen(dlg, result):
            try:
                if dlg.choose_finish(result) == 1:
                    open_preferences(tab="sources")
            except GLib.Error:
                pass
        dialog.choose(win, None, chosen)
        return GLib.SOURCE_REMOVE

    # ---- Abgleich mit Mixxx ----
    mixxx_base_file = os.path.join(os.path.dirname(DATA_FILE), "mixxx-abgleich.json")

    def mixxx_tree(more=None, marks=None, side=mixxxdialog.MIXXX):
        """Auswahl der Einträge, die als Playlists nach Mixxx gehen (Häkchen wie beim Stick-Export).
        Standard: alles unter „Playlists“; „Abgleich → Mixxx“ fehlt. more: auch die übrigen Sources
        (Experteneinstellung „Weitere Listen zeigen“); None = wie gespeichert. side: Mixxx oder
        Traktor (eigene Häkchen, ohne „Abgleich → Traktor“)."""
        playlists = sl.sources[PLAYLISTS]
        if more is None:
            more = mixxxdialog.saved_options(settings, side)["more_lists"]
        return CheckTree(
            sl.visible_sources(include_hidden=True) if more else [playlists],
            settings.get(side.marks) if marks is None else marks,
            default=lambda source: source is playlists,
            skip=lambda item: (item.parent_item is sl.sources[SYNC]
                               and item.title == side.import_folder))        # „Abgleich → Mixxx“

    def traktor_tree(more=None, marks=None):
        return mixxx_tree(more, marks, mixxxdialog.traktor_side())

    def our_playlists(tree=None):
        """[(Pfad-Tupel, Track-ids, schreibgeschützt?)] der angehakten Einträge (siehe mixxx_tree).
        Playlists stehen mit ihrem Pfad unter „Playlists“; andere Einträge (Favoriten, Formate …)
        mit dem Titel ihrer Source vorn und nur in Richtung Mixxx."""
        tree = tree or mixxx_tree()
        playlists = sl.sources[PLAYLISTS]
        out = []

        def walk(item, path, inside):
            kids = tree.children(item)
            if inside:
                if item.kind == "playlist" and item in tree.checked:
                    out.append((path, list(item.track_ids), is_import_item(item)))
            elif not kids and item in tree.checked:
                ids = [t.id for t in browser._tracks_for(item)]
                if ids:
                    out.append((path, ids, True))
            for child in kids:
                walk(child, path + (child.title,), inside)

        for source in tree.sources:
            if source is playlists:
                for child in tree.children(source):
                    walk(child, (child.title,), True)
            else:
                walk(source, (source.title,), False)
        return out

    def playlist_at(path):
        item = sl.sources[PLAYLISTS]
        for title in path:
            store = item.children
            item = next((store.get_item(i) for i in range(store.get_n_items())
                         if store.get_item(i).title == title), None)
            if item is None or item.children is None and title != path[-1]:
                return None
        return item if item is not None and item.kind == "playlist" else None

    def start_mixxx():
        path = mixxxdb.find_db(settings.get("mixxx_db", ""))
        if path:
            open_mixxx(path)
            return
        dialog = Gtk.FileDialog(title="Mixxx-Datenbank (mixxxdb.sqlite) wählen")
        filters = Gio.ListStore.new(Gtk.FileFilter)
        sqlite_filter = Gtk.FileFilter(name="Mixxx-Datenbank")
        sqlite_filter.add_pattern("*.sqlite")
        filters.append(sqlite_filter)
        dialog.set_filters(filters)

        def done(dlg, result):
            try:
                gfile = dlg.open_finish(result)
            except GLib.Error:
                return
            if gfile.get_path():
                settings["mixxx_db"] = gfile.get_path()
                schedule_save()
                open_mixxx(gfile.get_path())

        dialog.open(win, None, done)

    def read_mixxx(path, then, title="Mixxx-Datenbank nicht lesbar"):
        """Liest die Mixxx-Datenbank im Hintergrund; then(mdata) danach im Hauptthread."""
        def done(mdata, error):
            if error is not None:
                show_info(title, f"{path}\n{error}")
            else:
                then(mdata)
        busy.run("Mixxx-Datenbank lesen", lambda progress, _c: (
            progress("Lese die Mixxx-Datenbank …", None), mixxxdb.read(path))[1], done,
            cancellable=False)

    def show_preview(window, title, only_changes=False, into=None):
        """Vorschau im Hintergrund berechnen, dann das Fenster zeigen (bzw. title mit dem Fehler).
        into: schon offenes Fenster, das den Inhalt übernimmt."""
        def ready(error):
            if error is None and only_changes and not window.has_changes():
                window.destroy()
            elif error is None and into is not None:
                window.show_in(into)
            elif error is None:
                window.present()
            else:
                window.destroy()
                if into is not None:
                    into.close()
                show_info(title, str(error))
        window.prepare(ready)

    def open_mixxx(path, only_changes=False):
        """only_changes: Das Fenster kommt nur, wenn es etwas abzugleichen gibt (beim Programmstart)."""
        def show(mdata):
            base = mixxxsync.load_base(mixxx_base_file, path)
            folder = sl.import_folder("mixxx")
            show_preview(mixxxdialog.MixxxWindow(
                win, library, mixxx_tree, our_playlists, mdata, base, settings,
                lambda plan, opts: apply_mixxx(plan, opts, base), mixxxdb.is_running,
                storage._export_nodes(folder) if folder is not None else None, on_stored=schedule_save,
                open_sources=open_sources),
                "Abgleich mit Mixxx fehlgeschlagen", only_changes)
        read_mixxx(path, show)

    def auto_mixxx(announce=False, window=False):
        """Mit den gemerkten Optionen abgleichen, ohne Fenster: beim Programmstart und gleich nach
        dem Einschalten in den Einstellungen (announce: auch melden, wenn nichts zu tun war).
        window: stattdessen das Fenster mit der Vorschau öffnen, wenn es etwas abzugleichen gibt."""
        path = mixxxdb.find_db(settings.get("mixxx_db", ""))
        title = "Automatischer Abgleich mit Mixxx übersprungen"
        if not path:
            show_info(title, "Keine Mixxx-Datenbank gefunden (Einstellungen → Abgleich → Mixxx).")
        elif mixxxdb.is_running():
            show_info(title, "Mixxx läuft. Bitte Mixxx beenden und von Hand abgleichen.")
        elif window:
            open_mixxx(path, only_changes=True)
        else:
            read_mixxx(path, lambda mdata: sync_silently(
                mdata, mixxxsync.load_base(mixxx_base_file, path), mixxxdialog.MIXXX, two_way("mixxx"), announce), title)
        return GLib.SOURCE_REMOVE

    def auto_traktor(path, window=False):
        """Beim Programmstart in beide Richtungen abgleichen, wie auto_mixxx."""
        if traktorsync.is_running():
            show_info("Automatischer Abgleich mit Traktor übersprungen",
                      "Traktor läuft. Bitte Traktor beenden und von Hand abgleichen.")
        elif window:
            open_traktor_both(path, only_changes=True)
        else:
            def go(data):
                backend = traktorsync.make_backend(data)
                sync_silently(data, mixxxsync.load_base(traktor_base_file, path), mixxxdialog.traktor_side(backend),
                              two_way("traktor", backend))
            read_traktor(path, go, "Automatischer Abgleich mit Traktor übersprungen")

    def sync_silently(data, base, side, way, announce=False):
        """Ohne Fenster mit den gemerkten Optionen abgleichen. side: mixxxdialog.Side, way: two_way(...)."""
        name = way["name"]
        opts = mixxxdialog.saved_options(settings, side)
        folder = sl.import_folder(way["kind"])
        args = (dict(library), our_playlists(way["tree"]()), data, base, opts,
                storage._export_nodes(folder) if folder is not None else None, way["backend"])

        def planned(plan, error):
            if error is not None:
                show_info(f"Automatischer Abgleich mit {name} fehlgeschlagen", str(error))
            elif plan.has_changes():
                apply_mixxx(plan, opts, base, auto=True, side=way)
            elif announce:
                show_info(f"Automatisch mit {name} abgeglichen",
                          "Nichts zu übernehmen: beide Seiten stimmen überein.")
        busy.run(f"Mit {name} abgleichen", lambda progress, _c: (
            progress("Vergleiche mit der Mediathek …"), mixxxsync.plan(*args))[1], planned, cancellable=False)

    def two_way(kind, backend=None):
        """Was beim Abgleich in beide Richtungen je Gegenseite anders ist (Mixxx oder Traktor)."""
        if kind == "traktor":
            return {"kind": kind, "name": "Traktor", "running": traktorsync.is_running,
                    "base_file": traktor_base_file, "tree": traktor_tree, "backend": backend,
                    "backup": lambda base: traktorsync.backup(base["db"], os.path.join(backup_folder, "traktor"))}
        return {"kind": "mixxx", "name": "Mixxx", "running": mixxxdb.is_running, "base_file": mixxx_base_file,
                "tree": mixxx_tree, "backend": None,
                "backup": lambda base: mixxxdb.backup(base["db"], os.path.join(backup_folder, "mixxx"))}

    def apply_mixxx(plan, opts, base, auto=False, side=None):
        """Neue Tracks aus Mixxx erst im Hintergrund lesen (Fortschritt), dann abgleichen.
        side: two_way(...) der Gegenseite (Standard Mixxx)."""
        side = side or two_way("mixxx")
        name = side["name"]
        if side["running"]():
            show_info("Abgleich abgebrochen", f"{name} läuft. Bitte {name} beenden und erneut abgleichen.")
            return
        paths = [mt.location for mt in plan.from_mixxx]
        if not paths:
            execute_mixxx(plan, opts, base, [], auto, side)
            return
        # Die Dateien bleiben, wo Mixxx bzw. Traktor sie kennt; verwaltet Back2Back einen Basis-Pfad, liegt
        # nur dort eine cover.png daneben
        options = dict(default_format=settings.get("default_format", "file"),
                       artist_exceptions=artistnames.exceptions_from(settings),
                       cover_base=settings.get("library_folder", "") if settings.get("copy_on_import") else "",
                       save_covers=bool(settings.get("save_covers", True)))

        def done(result, error):
            if error is not None:
                show_info(f"Abgleich mit {name} fehlgeschlagen", f"Neue Tracks nicht lesbar: {error}")
            else:
                execute_mixxx(plan, opts, base, result.new, auto, side)
        busy.run(f"Neue Tracks aus {name}", lambda progress, _c: importer.import_paths(
            paths, library, progress=progress, **options), done, cancellable=False)

    def execute_mixxx(plan, opts, base, new_tracks, auto=False, side=None):
        side = side or two_way("mixxx")
        name, kind = side["name"], side["kind"]
        if side["running"]():
            show_info("Abgleich abgebrochen", f"{name} läuft. Bitte {name} beenden und erneut abgleichen.")
            return
        save_ahead()
        title, state = f"Mit {name} abgleichen", {}

        # Hintergrund: Sicherung und Audiodateien; bis hierher ist nichts geändert, Abbrechen also möglich
        def read(progress, cancelled):
            progress("Sichere die Mediathek …", None)
            state["backup"] = copy_backup()
            progress(f"Sichere die Daten von {name} …", None)
            return side["backup"](base), mixxxsync.read_files(plan, side["backend"], progress, cancelled)

        def was_read(result, error):
            if error is not None:
                show_info("Abgleich abgebrochen", f"Die Sicherung ist fehlgeschlagen: {error}")
                return
            their_backup, infos = result
            if infos is None:                                   # abgebrochen
                return
            job = mixxxsync.prepare(plan, opts, import_tracks, side["backend"])
            reset_decks()
            state.update(job=job, their_backup=their_backup, playlists=our_playlists(side["tree"]()))

            def write(progress, _cancelled):
                if side["running"]():                           # inzwischen gestartet
                    raise OSError(f"{name} läuft.")
                mixxxsync.write(job, base, infos, progress)
            busy.run(title, write, written, cancellable=False)

        def import_tracks(_paths):
            for track in new_tracks:                            # schon im Hintergrund gelesen
                if track.id in library:
                    track.id = max(library) + 1
                library[track.id] = track
            return new_tracks

        def set_playlist(path, ids, in_mixxx):
            item = playlist_at(path)
            if item is None:
                return
            keep = [i for i in item.track_ids if i not in in_mixxx and i not in ids]
            if item.track_ids != ids + keep:
                item.track_ids = ids + keep
                sl.emit("playlist-changed", item)

        def import_tree(nodes):
            folder = sl.import_folder(kind, create=bool(nodes))
            if folder is not None:
                sl.sync_tree(folder, nodes)

        def written(_result, error):
            job, backup, their_backup = state["job"], state["backup"], state["their_backup"]
            if error is not None:
                library_changed()
                show_info(f"Abgleich mit {name} fehlgeschlagen",
                          f"{error}\n{name} blieb unverändert; Sicherungen: {backup}, {their_backup}")
                return
            report, new_base = mixxxsync.finish(job, base, set_playlist, import_tree)
            # Geschrieben ist der Inhalt von vorhin; nur die aus der Gegenseite geholten Playlists sind neuer
            pulled = {path for path, _ids in plan.pl_pull}
            lists = [entry for entry in state["playlists"] if entry[0] not in pulled] \
                + [entry for entry in our_playlists(side["tree"]()) if entry[0] in pulled]
            new_base = mixxxsync.finish_playlists(new_base, lists, library, report["present"])
            sl.set_sync_lists(kind, {"missing": [t.id for t in library.values()
                                                 if t.id not in report["present"] and not t.is_wanted()]})
            if kind == "traktor":                                   # die eigene Änderung ist kein „neuer Stand“
                try:
                    settings[syncdialog.TRAKTOR_XML_SETTING] = base["db"]
                    settings[syncdialog.TRAKTOR_MTIME_SETTING] = os.path.getmtime(base["db"])
                except OSError:
                    pass
            library_changed()

            def finished(_result, error):
                if error is not None:
                    print(f"Mediathek oder Stand des {name}-Abgleichs nicht gespeichert:", error)
                show_info(f"Automatisch mit {name} abgeglichen" if auto else f"Abgleich mit {name} angewendet",
                          f"Aus {name} übernommen: {report['pull']} Feld(er), nach {name} geschrieben: "
                          f"{report['push']} Feld(er)\nNeu in {name}: {report['created']} · neu in der "
                          f"Mediathek: {report['imported']} · Playlists geändert: {report['playlists']}\n"
                          f"Sicherungen vorher: {backup}\n{their_backup}")

            def save_state(progress, _cancelled):
                progress("Speichere den Stand des Abgleichs …", None)
                storage.background.finish()                     # erst die Mediathek, dann der Stand
                mixxxsync.save_base(side["base_file"], new_base)
            save_ahead()
            busy.run(title, save_state, finished, cancellable=False)

        busy.run(title, read, was_read)

    # ---- Abgleich mit Traktor in beide Richtungen (collection.nml) ----
    traktor_base_file = os.path.join(os.path.dirname(DATA_FILE), "traktor-abgleich.json")

    def traktor_both_ways():
        """Zuletzt gewählte Richtung; ohne Wahl beide, wenn schon einmal so abgeglichen wurde."""
        return settings.get(syncdialog.TRAKTOR_BOTH_SETTING, os.path.exists(traktor_base_file))

    def traktor_direction(window, both):
        """Schalter im Kopf von „Zu Traktor schicken“: tauscht den Inhalt des Fensters."""
        if window._content.both_ways == both:
            return                                              # der Schalter zieht nur nach
        settings[syncdialog.TRAKTOR_BOTH_SETTING] = both
        schedule_save()
        path = traktorsync.find_nml(settings.get(syncdialog.TRAKTOR_XML_SETTING, ""))
        page = window.page(both, os.path.getmtime(path) if path else None)
        if page is not None:
            page.show_in(window)
            return
        window.leave(both, "Lese die Traktor-Sammlung …")

        def read():
            if window.get_mapped():
                start_traktor(into=window)
            return GLib.SOURCE_REMOVE
        GLib.timeout_add(SWITCH_MS, read)                       # erst den Schalter zu Ende gleiten lassen

    def start_traktor(into=None):
        """into: schon offenes Abgleich-Fenster, das den neuen Inhalt übernimmt."""
        def go(path):
            if traktor_both_ways():
                open_traktor_both(path, into=into)
            else:
                start_sync("traktor", path=path, into=into)
        path = traktorsync.find_nml(settings.get(syncdialog.TRAKTOR_XML_SETTING, ""))
        if path:
            go(path)
            return
        if into is not None:
            into.close()
            into = None
        dialog = Gtk.FileDialog(title="Traktor-Sammlung (collection.nml) wählen")
        filters = Gio.ListStore.new(Gtk.FileFilter)
        nml_filter = Gtk.FileFilter(name="Traktor-Sammlung")
        nml_filter.add_suffix("nml")
        filters.append(nml_filter)
        dialog.set_filters(filters)

        def done(dlg, result):
            try:
                gfile = dlg.open_finish(result)
            except GLib.Error:
                return
            if gfile.get_path():
                settings[syncdialog.TRAKTOR_XML_SETTING] = gfile.get_path()
                schedule_save()
                go(gfile.get_path())

        dialog.open(win, None, done)

    def read_traktor(path, then, title="collection.nml nicht lesbar", failed=None):
        """Liest die collection.nml im Hintergrund; then(Daten) danach im Hauptthread, failed() bei einem Fehler."""
        def done(data, error):
            if error is not None:
                if failed is not None:
                    failed()
                show_info(title, f"{path}\n{error}")
            else:
                then(data)
        busy.run("collection.nml lesen", lambda progress, _c: (
            progress("Lese die collection.nml …", None), traktorsync.read(path))[1], done,
            cancellable=False)

    def open_traktor_both(path, only_changes=False, into=None):
        """only_changes: siehe open_mixxx; into: siehe show_preview."""
        def show(data):
            base = mixxxsync.load_base(traktor_base_file, path)
            backend = traktorsync.make_backend(data)
            side = mixxxdialog.traktor_side(backend)
            folder = sl.import_folder("traktor")
            show_preview(mixxxdialog.MixxxWindow(
                win, library, traktor_tree, our_playlists, data, base, settings,
                lambda plan, opts: apply_mixxx(plan, opts, base, side=two_way("traktor", backend)),
                traktorsync.is_running, storage._export_nodes(folder) if folder is not None else None,
                side=side, on_direction=traktor_direction, on_stored=schedule_save,
                open_sources=open_sources),
                "Abgleich mit Traktor fehlgeschlagen", only_changes, into)
        read_traktor(path, show, failed=into.close if into is not None else None)

    # ---- Abgleich → Dateien: Tracks, deren Audiodatei nicht (mehr) da ist ----
    file_check = {"id": 0, "generation": 0, "lost": []}

    def schedule_file_check(delay=FILE_CHECK_DELAY_MS):
        """Prüft kurz nach der letzten Änderung im Hintergrund, welche Dateien fehlen."""
        if file_check["id"]:
            GLib.source_remove(file_check["id"])
        file_check["id"] = GLib.timeout_add(delay, start_file_check)

    def start_file_check(done=None):
        file_check["id"] = 0
        file_check["generation"] += 1
        generation = file_check["generation"]
        paths = [(t.id, t.path) for t in library.values() if t.path]

        def work():
            lost = [tid for tid, path in paths if not os.path.isfile(path)]
            GLib.idle_add(finish, lost, priority=GLib.PRIORITY_DEFAULT)

        def finish(lost):
            if generation == file_check["generation"]:          # sonst kommt ein neueres Ergebnis
                set_lost(lost)
                if done is not None:
                    done(lost)
            return GLib.SOURCE_REMOVE

        threading.Thread(target=work, daemon=True).start()
        return GLib.SOURCE_REMOVE

    def set_lost(lost):
        file_check["lost"] = lost
        show_file_lists()

    def show_file_lists():
        """„Datei fehlt“ und „Raster prüfen“ in der Seitenleiste."""
        lists = {"lost": file_check["lost"], "check": grid_checks()}
        folder = sl.import_folder("files")
        current = sl.sync_lists(folder) if folder is not None else {}
        if any(sorted(current.get(k, [])) != sorted(ids) for k, ids in lists.items()):   # sonst bliebe die Auswahl nicht stehen
            sl.set_sync_lists("files", lists)
            if not any(lists.values()) and folder is not None:
                sl.remove_item(folder)

    def find_missing():
        """Fehlende Dateien in einem Ordner (Voreinstellung: Basis-Pfad) suchen und die Pfade umstellen, wo die
        Zuordnung eindeutig ist (importer.match_moved)."""
        dialog = Gtk.FileDialog(title="Fehlende Dateien suchen in …")
        start = settings.get("library_folder", "")
        if start and os.path.isdir(start):
            dialog.set_initial_folder(Gio.File.new_for_path(start))

        def chosen(dlg, result):
            try:
                gfile = dlg.select_folder_finish(result)
            except GLib.Error:
                return
            start_file_check(done=lambda lost: search(gfile.get_path(), lost))

        dialog.select_folder(win, None, chosen)

    def search(root, lost):
        if not lost:
            show_info("Fehlende Dateien suchen", "Alle Audiodateien sind vorhanden.")
            return
        tracks = [library[tid] for tid in lost if tid in library]

        def work():
            files = [os.path.join(folder, name) for folder, _dirs, files in os.walk(root) for name in files]
            found, unclear = importer.match_moved(tracks, files)
            lengths = {path: importer.read_length(path) for _track, path in found}
            GLib.idle_add(finish, found, unclear, lengths, priority=GLib.PRIORITY_DEFAULT)

        def finish(found, unclear, lengths):
            moved, unclear, differ = len(found), len(unclear), []
            for track, path in found:
                length = lengths[path]
                track.path = path
                if length and track.duration and abs(length - track.duration) > 1:
                    track.duration = length
                    if track.grid or track.cues:
                        differ.append(track)
                reload_decks(track)
            rest = len(lost) - moved
            if differ:
                set_grid_check(differ, True)
            if moved:
                library_changed()
            detail = f"Wiedergefunden: {moved} · weiterhin fehlend: {rest}"
            if unclear:
                detail += (f"\n{unclear} davon mehrdeutig (gleicher Dateiname mehrfach, auch die Ordner entscheiden es nicht) – bitte im "
                           "Track-Editor von Hand zuordnen.")
            if differ:
                detail += (f"\nAndere Länge als bisher: {len(differ)} – Beatgrid und Cues können daneben liegen. "
                           "Diese Tracks stehen unter „Abgleich → Dateien → Raster prüfen“.")
            show_info("Fehlende Dateien gesucht", detail)
            return GLib.SOURCE_REMOVE

        threading.Thread(target=work, daemon=True).start()

    # ---- Import-Ordner: Käufe und Aufnahmen (importfolder.py) ----
    data_folder = os.path.dirname(DATA_FILE)
    taking = {"busy": False}

    def take_purchases(ask=True):
        """Neue Dateien im Import-Ordner übernehmen. ask: erst nachfragen und auch melden, wenn nichts
        Neues da ist (sonst nur melden, was übernommen wurde)."""
        title = "Import-Ordner übernehmen"
        if taking["busy"]:
            if ask:
                show_info(title, "Die Übernahme läuft gerade.")
            return GLib.SOURCE_REMOVE
        places = importfolder.sources(settings)
        if not places:
            if ask:
                open_preferences(tab="purchases",               # übernimmt neue Ordner nach dem Sichern von selbst
                                 hint="Wähle den Import-Ordner. Nach „Sichern“ geht es mit dem Übernehmen weiter.")
            return GLib.SOURCE_REMOVE
        base = settings.get("library_folder", "")
        seen = importfolder.load_seen(data_folder)
        files, zips = importfolder.find_new(places, seen, base)
        if zips:
            for _rule, path in zips:
                purchases.extract_zip(path)
                seen.add(path)
            files, _zips = importfolder.find_new(importfolder.sources(settings), seen, base)
        if not files:
            remember_seen(seen)
            if ask:
                show_info(title, "Im Import-Ordner ist nichts Neues.")
            return GLib.SOURCE_REMOVE
        if not ask:
            process_import(files, seen, announce=False)
            return GLib.SOURCE_REMOVE
        lines = [" · ".join(f"{label}: {n}" for label, n in importfolder.counts(files))]
        unknown = importfolder.unknown_names(files, settings)
        if unknown:
            lines.append("Ohne Zuordnung (gelten als File ohne Händler): " + ", ".join(unknown[:8])
                         + (" …" if len(unknown) > 8 else "")
                         + ". Festlegen: Einstellungen → Import-Ordner.")
        lines.append("„Übernehmen“ erfüllt passende Tracks der Wunschliste, gibt Tracks ohne Datei ihre Aufnahme "
                     "und legt die übrigen neu an. „Als bekannt merken“ übernimmt nichts, z. B. für ältere "
                     "Käufe, die schon anders in der Mediathek sind.")
        if any(rule in importfolder.RECORDED for rule, _path in files):
            lines.append(recordings.TAG_HINT)
        if cleans_up():
            lines.append("Übernommene Dateien kommen danach in den Papierkorb.")
        dialog = Gtk.AlertDialog()
        dialog.set_message(f"{len(files)} neue Datei(en) im Import-Ordner")
        dialog.set_detail("\n\n".join(lines))
        dialog.set_buttons(["Abbrechen", "Als bekannt merken", "Übernehmen"])
        dialog.set_cancel_button(0)
        dialog.set_default_button(2)

        def done(dlg, result):
            try:
                choice = dlg.choose_finish(result)
            except GLib.Error:
                return
            if choice == 1:
                seen.update(path for _rule, path in files)
                remember_seen(seen)
            elif choice == 2:
                process_import(files, seen, announce=True)
        dialog.choose(win, None, done)
        return GLib.SOURCE_REMOVE

    def cleans_up():
        return bool(settings.get(importfolder.CLEANUP_SETTING) and settings.get("copy_on_import")
                    and settings.get("library_folder"))

    def remember_seen(seen):
        try:
            purchases.save_seen(importfolder.seen_file(data_folder), seen)
        except OSError as err:
            print("Liste der übernommenen Dateien nicht gespeichert:", err)

    def process_import(files, seen, announce):
        """Dateien lesen, zuordnen und kopieren im Hintergrund; danach im Hauptthread übernehmen."""
        if taking["busy"]:
            return
        taking["busy"] = True
        rule_of = {path: rule for rule, path in files}
        base = settings.get("library_folder", "") if settings.get("copy_on_import") else ""
        exceptions = artistnames.exceptions_from(settings)
        save_covers = settings.get("save_covers", True)
        everything = list(library.values())
        wanted_tracks = [t for t in everything if t.has_wanted_copy()]
        owned_tracks = [t for t in everything if not t.is_wanted()]

        def work(progress, cancelled):
            result = importer.import_paths(
                [path for _rule, path in files], library, default_format="file",
                artist_exceptions=exceptions, save_covers=False, progress=progress, cancelled=cancelled)
            steps, problems, new_tracks, taken = [], list(result.problems), [], []
            for number, track in enumerate(result.new):
                progress(f"Übernehme {number + 1} von {len(result.new)}: {track.artist} – {track.title}",
                         number / max(len(result.new), 1))
                source = track.path
                kind, shop = importfolder.split(rule_of.get(source, "file"))
                date = purchases.purchase_date(source)
                if kind in importfolder.RECORDED:
                    step, other = recordings.decide(track, everything + new_tracks, kind, taken)
                    if step == "skip":
                        steps.append(("skip", other, track, kind, shop, date))
                        continue
                else:
                    other = purchases.find_wanted(track, wanted_tracks)
                    step = "fulfil" if other is not None else "add"
                    existing = None if other is not None else purchases.find_existing(
                        track, owned_tracks + new_tracks)
                    if existing is not None:                    # schon da (z. B. früher von Hand importiert)
                        steps.append(("complete", existing, track, kind, shop, date))
                        continue
                if base:                                        # wie beim Import: in den Basis-Pfad
                    try:
                        dest = importer.copy_into_library(source, track, base)
                    except OSError as err:
                        problems.append(f"{os.path.basename(source)}: {err}")
                    else:
                        if dest != source:
                            track.origin, track.path = source, dest
                if save_covers:
                    importer.store_cover(source, track, base)
                if other is None:
                    new_tracks.append(track)
                else:                                           # nicht zweimal erfüllen bzw. zuordnen
                    taken.append(other)
                    if other in wanted_tracks:
                        wanted_tracks.remove(other)
                steps.append((step, other, track, kind, shop, date))
            return result, steps, problems

        def done(outcome, error):
            taking["busy"] = False
            if error is not None:
                show_info("Import-Ordner übernehmen fehlgeschlagen", str(error))
                return
            finish_import_folder(files, seen, announce, *outcome)

        busy.run("Import-Ordner übernehmen", work, done)

    def finish_import_folder(files, seen, announce, result, steps, problems):
        added, fulfilled, attached, skipped, unclear, copied = [], [], [], [], [], []
        duplicates, completed, recorded = 0, 0, 0
        for step, other, track, kind, shop, date in steps:
            if step == "complete":
                duplicates += 1
                completed += purchases.complete(other, shop, date)
                continue
            if step == "skip":
                skipped.append((track, other))
                continue
            if step == "fulfil":
                purchases.fulfil(other, track, shop, date)
                fulfilled.append(other)
            elif step == "attach":
                recordings.attach(other, track, kind)
                attached.append(other)
            else:                                               # "add" (Kauf) oder "new" (Aufnahme)
                track.copies = [recordings.recorded_copy(track, kind) if step == "new"
                                else purchases.purchase_copy(track, shop, date)]
                recorded += step == "new"
                track.update_summary()
                if track.id in library:                         # inzwischen vergeben
                    track.id = max(library) + 1
                library[track.id] = track
                added.append(track)
            if track.origin:
                copied.append((other or track, track.origin, track.path))
        for _track, others in skipped:                          # nach dem Anlegen: Ids stehen fest
            unclear += [t.id for t in others if t.id in library and t.id not in unclear]
        if unclear:
            folder = sl.import_folder(recordings.SYNC_KIND)
            before = sl.sync_lists(folder).get("ambiguous", []) if folder is not None else []
            sl.set_sync_lists(recordings.SYNC_KIND,
                              {"ambiguous": before + [i for i in unclear if i not in before]})
        if result.cancelled:                                    # nicht gelesene Dateien bleiben „neu“
            done_paths = {p for t in result.tracks for p in (t.path, t.origin) if p}
            files = [(rule, path) for rule, path in files if path in done_paths]
        seen.update(path for _rule, path in files)
        remember_seen(seen)
        if added or fulfilled or attached or completed or unclear:
            library_changed()
        quiet = not announce and not (added or fulfilled or attached or skipped)

        lines = [f"Neu in der Mediathek: {len(added)}" + (f", davon {recorded} aus Aufnahmen" if recorded else "")]
        for text, tracks in (("Von der Wunschliste gekauft", fulfilled),
                             ("Aufnahme für vorhandene Tracks", attached)):
            if tracks:
                lines.append(f"{text}: {len(tracks)}")
                lines += [f"  {t.artist} – {t.title}" for t in tracks[:10]]
        if duplicates:
            lines.append(f"Gleicher Track schon in der Mediathek (nicht doppelt angelegt): {duplicates}"
                         + (f", davon {completed} um Händler und Kaufdatum ergänzt" if completed else ""))
        if skipped:
            lines.append(f"Aufnahmen übersprungen (Track hat schon eine Datei oder Zuordnung unklar): {len(skipped)} "
                         "– siehe „Abgleich → Aufnahmen → Unklar zugeordnet“")
            lines += [f"  {os.path.basename(track.path)}" for track, _others in skipped[:10]]
        known = len(files) - len(result.new)
        if known > 0:
            lines.append(f"Schon in der Mediathek: {known}")
        bare = sum(1 for _s, _o, track, kind, _shop, _d in steps
                   if kind in importfolder.RECORDED and recordings.untagged(track))
        if bare:
            lines.append(f"Aufnahmen ohne Artist-Tag: {bare}. " + recordings.TAG_HINT)
        lines += problems[:5]

        def report():
            if not quiet:
                show_info("Import-Ordner übernommen" if announce else "Import-Ordner automatisch übernommen",
                          "\n".join(lines))
        if copied and cleans_up():
            clean_import_folder(copied, seen, lines, report)
        else:
            report()

    def clean_import_folder(copied, seen, lines, report):
        """Übernommene Dateien in den Papierkorb legen; vorher ist die Mediathek mit den Kopien gesichert."""
        save_ahead()
        places = importfolder.sources(settings)
        taking["busy"] = True

        def work(progress, _cancelled):
            try:
                storage.background.finish()
            except OSError as err:
                raise OSError(f"Das Sichern der Mediathek schlug fehl ({err}), alle Dateien bleiben liegen") from err
            progress("Lege übernommene Dateien in den Papierkorb …", None)
            return importfolder.clean_up([(source, dest) for _t, source, dest in copied], places)

        def done(outcome, error):
            taking["busy"] = False
            if error is not None:
                lines.append(f"Aufräumen fehlgeschlagen: {error}")
                report()
                return
            gone, problems = outcome
            for track, source, _dest in copied:
                if source in gone and track.origin == source:
                    track.origin = ""                           # dort kann später eine andere Datei liegen
            seen.difference_update(gone)
            remember_seen(seen)
            schedule_save()
            if gone:
                lines.append(f"In den Papierkorb gelegt: {len(gone)}")
            if problems:
                lines.append(f"Im Import-Ordner geblieben: {len(problems)}")
                lines.extend(f"  {problem}" for problem in problems[:5])
            report()
        busy.run("Import-Ordner aufräumen", work, done, cancellable=False)

    # ---- Abgleich mit Tidal ----
    tidal_token_file = os.path.join(os.path.dirname(DATA_FILE), "tidal-anmeldung.json")

    def start_tidal(retry=True, resumed=False):
        """resumed: kommt gerade aus den Einstellungen (nicht gleich wieder dorthin)."""
        client_id = (settings.get(tidal.CLIENT_SETTING) or "").strip()
        if not client_id:
            if not resumed:
                open_preferences(tab="tidal", then=lambda: start_tidal(resumed=True),
                                 hint="Trage die Client-ID aus dem Tidal-Entwicklerportal ein. Nach „Sichern“ geht es mit dem "
                                      "Abgleich weiter.")
            return
        tokens = tidal.load_tokens(tidal_token_file)
        if not tokens.get("refresh_token"):
            tidal_login(client_id, lambda: start_tidal(retry=False))
            return
        client = tidal.Client(client_id, tokens,
                              on_tokens=lambda t: tidal.save_tokens(tidal_token_file, t))
        progress = tidaldialog.ProgressPanel("Verbindung zu Tidal …")
        progress.present()

        def work():
            try:
                data = tidal.load_all(client, lambda text: GLib.idle_add(progress.set_text, text, priority=GLib.PRIORITY_DEFAULT))
            except tidal.LoginRequired as err:
                GLib.idle_add(failed, err, True, priority=GLib.PRIORITY_DEFAULT)
                return
            except tidal.TidalError as err:
                GLib.idle_add(failed, err, False, priority=GLib.PRIORITY_DEFAULT)
                return
            GLib.idle_add(loaded, data, priority=GLib.PRIORITY_DEFAULT)

        def failed(err, login):
            progress.close()
            if progress.cancelled:
                return GLib.SOURCE_REMOVE
            if login and retry:                                 # Anmeldung abgelaufen: neu anmelden
                tidal.forget_tokens(tidal_token_file)
                tidal_login(client_id, lambda: start_tidal(retry=False))
            else:
                show_info("Abgleich mit Tidal fehlgeschlagen", str(err))
            return GLib.SOURCE_REMOVE

        def loaded(data):
            progress.close()
            if not progress.cancelled:
                tree = tidal_tree()
                tidaldialog.TidalWindow(win, data, list(library.values()), settings,
                                        lambda *choice: apply_tidal(data, tree, *choice),
                                        push_tree=tree).present()
            return GLib.SOURCE_REMOVE

        threading.Thread(target=work, daemon=True).start()

    def tidal_login(client_id, then):
        """Anmeldung im Browser (PKCE); then() danach, wenn sie geklappt hat."""
        redirect = (settings.get(tidal.REDIRECT_SETTING) or "").strip() or tidal.REDIRECT_DEFAULT
        try:
            tidal.redirect_port(redirect)
        except tidal.TidalError as err:
            show_info("Anmeldung bei Tidal", str(err))
            return
        verifier, challenge = tidal.new_pkce()
        state = tidal.secrets.token_urlsafe(16)
        url = tidal.authorize_url(client_id, redirect, challenge, state)
        progress = tidaldialog.ProgressPanel(
            "Bitte im Browser bei Tidal anmelden und den Zugriff erlauben …")
        progress.present()

        def open_browser():
            try:
                Gio.AppInfo.launch_default_for_uri(url, None)
            except GLib.Error:
                import webbrowser
                webbrowser.open(url)
            return GLib.SOURCE_REMOVE

        def work():
            try:
                code = tidal.wait_for_code(redirect, state, lambda: progress.cancelled,
                                           ready=lambda: GLib.idle_add(open_browser, priority=GLib.PRIORITY_DEFAULT))
                tokens = tidal.exchange_code(client_id, redirect, code, verifier)
                tidal.save_tokens(tidal_token_file, tokens)
            except (tidal.TidalError, OSError) as err:
                GLib.idle_add(done, err, priority=GLib.PRIORITY_DEFAULT)
                return
            GLib.idle_add(done, None, priority=GLib.PRIORITY_DEFAULT)

        def done(err):
            cancelled = progress.cancelled
            progress.close()
            if err is not None:
                if not cancelled:
                    show_info("Anmeldung bei Tidal fehlgeschlagen", str(err))
            else:
                then()
            return GLib.SOURCE_REMOVE

        threading.Thread(target=work, daemon=True).start()

    def tidal_tree():
        """Auswahl der Playlists, die nach Tidal gehen (anfangs keine); „Abgleich → Tidal“ fehlt."""
        return CheckTree(
            sl.visible_sources(include_hidden=True), settings.get(tidal.MARKS_SETTING),
            default=lambda source: False,
            skip=lambda item: (item.parent_item is sl.sources[SYNC]
                               and item.title == externalsync.IMPORT_FOLDERS["tidal"]))

    def apply_tidal(data, tree, selected, wishlist, pull, push):
        """selected: Schlüssel der Listen, die geholt werden; pull, push: Ist eine Richtung aus, bleibt dort alles."""
        pushed = settings.get(tidal.PUSHED_SETTING)
        pushed = pushed if isinstance(pushed, dict) else {}
        settings[tidal.SKIP_SETTING] = [key for key, _t, _ids in data["lists"] if key not in selected]
        settings[tidal.KEEP_SETTING] = [key for key in selected if key in pushed.values()]
        settings[tidal.WISHLIST_SETTING] = wishlist
        settings.update({tidal.PULL_SETTING: pull, tidal.PUSH_SETTING: push})
        ids, summary = pull_tidal(data, selected, wishlist) if pull else ({}, "")
        outgoing = []
        if tree is not None:
            settings[tidal.MARKS_SETTING] = tree.marks()
        schedule_save()
        if tree is not None and push:
            outgoing = [(" / ".join(path), [library[i] for i in track_ids if i in library])
                        for path, track_ids, _ro in our_playlists(tree)]
        if not outgoing:
            show_info("Abgleich mit Tidal angewendet", summary)
            return
        known = {track.id: tid for tid, track in tidal.plan(
            data, list(library.values()), {key for key, _t, _ids in data["lists"]})["matched"].items()}
        known.update({track_id: tid for tid, track_id in ids.items()})
        existing = {key for key, _t, _ids in data["lists"]}
        client_id = (settings.get(tidal.CLIENT_SETTING) or "").strip()
        if tidal.can_write(tidal.load_tokens(tidal_token_file)):
            push_tidal(client_id, outgoing, known, pushed, existing, summary)
        else:                                                   # alte Anmeldung ohne Schreibrecht
            tidal_login(client_id, lambda: push_tidal(client_id, outgoing, known, pushed, existing, summary))

    def pull_tidal(data, selected, wishlist):
        """Holt die Listen; gibt ({Tidal-id: Track-id}, Text) zurück."""
        result = tidal.plan(data, list(library.values()), selected)
        ids = {tid: track.id for tid, track in result["matched"].items()}
        created = []
        if wishlist:
            next_id = max(library, default=0) + 1
            for tt in result["new"]:
                track = Track(next_id, copies=[Copy(format="file", status="wanted", note="Tidal")],
                              **tidal.wanted_track_props(tt))
                library[track.id] = track
                ids[tt.id] = track.id
                created.append(track)
                next_id += 1
        nodes = [{"type": "playlist", "title": title,
                  "track_ids": list(dict.fromkeys(ids[tid] for tid in tids if tid in ids))}
                 for title, tids in result["lists"]]
        folder = sl.import_folder("tidal", create=bool(nodes))
        if folder is not None:
            sl.sync_tree(folder, nodes)
            if not nodes:
                sl.remove_item(folder)
        library_changed()
        return ids, (f"Listen unter „Abgleich → Tidal“: {len(nodes)}\n"
                     f"In der Mediathek gefunden: {len(result['matched'])}\n"
                     + (f"Neu auf der Wunschliste: {len(created)}" if wishlist
                        else f"Nicht in der Mediathek (übergangen): {len(result['new'])}"))

    def push_tidal(client_id, outgoing, known, pushed, existing, summary):
        client = tidal.Client(client_id, tidal.load_tokens(tidal_token_file),
                              on_tokens=lambda t: tidal.save_tokens(tidal_token_file, t))
        progress = tidaldialog.ProgressPanel("Playlists nach Tidal schreiben …")
        progress.present()

        def work():
            try:
                client.me()
                new_pushed, report = tidal.push(client, outgoing, known, pushed, existing,
                                                lambda text: GLib.idle_add(progress.set_text, text, priority=GLib.PRIORITY_DEFAULT))
            except tidal.TidalError as err:
                GLib.idle_add(done, None, None, err, priority=GLib.PRIORITY_DEFAULT)
                return
            GLib.idle_add(done, new_pushed, report, None, priority=GLib.PRIORITY_DEFAULT)

        def done(new_pushed, report, err):
            progress.close()
            if err is not None:
                show_info("Playlists nach Tidal schreiben fehlgeschlagen",
                          f"{summary}\n\nNach Tidal: {err}".strip())
                return GLib.SOURCE_REMOVE
            settings[tidal.PUSHED_SETTING] = new_pushed
            schedule_save()
            lines = ([summary, ""] if summary else []) + [
                     f"Nach Tidal geschrieben: neu {report['created']} · ersetzt {report['updated']} · "
                     f"unverändert {report['unchanged']}"]
            for name, tracks in report["missing"].items():
                lines.append(f"„{name}“: {len(tracks)} Track(s) ohne Treffer in Tidal, z. B. "
                             + ", ".join(f"{t.artist} – {t.title}" for t in tracks[:3]))
            show_info("Abgleich mit Tidal angewendet", "\n".join(lines))
            return GLib.SOURCE_REMOVE

        threading.Thread(target=work, daemon=True).start()

    # ---- Abgleich im Netzwerk ----
    net_base_file = os.path.join(os.path.dirname(DATA_FILE), "netz-abgleich.json")

    def net_paths():
        """(Austauschordner, Audio-Ordner im Netzwerk, Basis-Pfad dieses Geräts)."""
        folder = settings.get("net_folder", "") or ""
        return folder, netsync.audio_folder(settings), settings.get("library_folder", "") or ""

    def net_jobs(plan, with_audio, folder, audio, base_path):
        """with_audio: (Audiodateien holen?, Audiodateien schicken?)"""
        records = plan.merged["tracks"]
        return (netsync.cover_plan(records, covers.store_folder(), folder)
                + [job for job in (netsync.audio_plan(records, base_path, audio) if any(with_audio) else [])
                   if with_audio[1 if job.upload else 0]])

    def start_net(fresh=False, resumed=False):
        """fresh: den gemeinsamen Stand neu anlegen, als hätte dieses Gerät noch nie abgeglichen. resumed: kommt gerade
        aus den Einstellungen (nicht gleich wieder dorthin)."""
        folder, audio, base_path = net_paths()
        if not folder:
            problem = "Wähle den Austauschordner."
        elif not os.path.isabs(folder):
            problem = f"Der Austauschordner „{folder}“ braucht den vollständigen Pfad, zum Beispiel /mnt/nas/Back2Back."
        elif not os.path.isdir(folder):
            problem = (f"Der Austauschordner „{folder}“ ist gerade nicht erreichbar. Verbinde die Freigabe oder wähle einen "
                       "anderen Ordner.")
        else:
            problem = ""
        if problem and not resumed:
            open_preferences(tab="network", then=lambda: start_net(resumed=True),
                             hint=problem + " Nach „Sichern“ geht es mit dem Abgleich weiter.")
        elif problem and folder:                                # ohne Ordner gesichert: bewusst keiner
            show_info("Im Netzwerk abgleichen", problem)
        if problem:
            return
        device = netsync.device_name(settings)
        base = {} if fresh else netsync.read_json(net_base_file) or {}
        if base.get("tracks") and not os.path.lexists(os.path.join(folder, netsync.STATE_FILE)):
            ask_net_fresh(folder)                               # sonst gälte alles als im Netzwerk gelöscht
            return

        def make_plan(prefer):
            tracks, nodes, shared = dict(library), storage._export_nodes(sl.sources[PLAYLISTS]), dict(settings)

            def work():
                try:
                    remote = netsync.shared_state(folder)
                except OSError as err:
                    raise OSError("Der gemeinsame Stand ist beschädigt oder gerade nicht erreichbar.\n"
                                  f"{err}\nÄltere Stände liegen dort im Ordner „{netsync.BACKUP_FOLDER}“.") from err
                if remote is None:
                    if base.get("tracks"):
                        raise OSError("Der gemeinsame Stand im Austauschordner ist nicht mehr da. Ist die Freigabe noch verbunden?")
                    remote = netsync.empty_state()
                local = netsync.local_state(tracks, nodes, shared, base_path, audio)
                return netsync.plan(local, remote, base, prefer)
            return work

        def audio_jobs(plan, with_audio):
            return net_jobs(plan, with_audio, folder, audio, base_path)

        show_preview(netdialog.NetWindow(
            win, folder, device, settings, make_plan,
            lambda *call: apply_net(folder, audio, base_path, device, *call),
            audio_jobs, not base, on_copied=lambda: (library_changed(), show_covers()),
            find_orphans=lambda plan: netsync.find_orphans(plan.merged["tracks"], audio, folder, importer.AUDIO_SUFFIXES),
            move_orphans=lambda paths, progress: netsync.move_orphans(paths, folder, audio, device,
                                                                      importer.AUDIO_SUFFIXES, progress),
            on_stored=schedule_save),
            "Im Netzwerk abgleichen")

    def ask_net_fresh(folder):
        dialog = Gtk.AlertDialog()
        dialog.set_message("Kein gemeinsamer Stand im Austauschordner")
        dialog.set_detail(f"Dieses Gerät hat schon abgeglichen, in „{folder}“ liegt davon aber nichts. Meist ist die "
                          "Freigabe gerade nicht verbunden. Verbinde sie und öffne den Abgleich noch einmal.\n\n"
                          "„Neu anfangen“ ist richtig, wenn der Ordner gewechselt hat oder geleert wurde: Dann kommt die "
                          "ganze Mediathek neu dorthin. Hier wird nichts gelöscht.")
        dialog.set_buttons(["Abbrechen", "Neu anfangen"])
        dialog.set_cancel_button(0)
        dialog.set_default_button(0)

        def done(dlg, result):
            try:
                choice = dlg.choose_finish(result)
            except GLib.Error:
                return
            if choice == 1:
                start_net(fresh=True)
        dialog.choose(win, None, done)

    def remove_from_playlists(item, ids):
        for i in range(item.children.get_n_items()):
            child = item.children.get_item(i)
            if child.kind == "playlist" and any(t in ids for t in child.track_ids):
                child.track_ids = [t for t in child.track_ids if t not in ids]
                sl.emit("playlist-changed", child)
            elif child.children is not None:
                remove_from_playlists(child, ids)

    def apply_net(folder, audio, base_path, device, plan, with_audio, say, done):
        """Übernimmt den Plan; done((Text, Kopieraufträge)) oder done(None) bei Abbruch. Was die Freigabe braucht, läuft im
        Hintergrund: Bei großen Mediatheken dauert es dort Minuten. say(Text): woran es gerade arbeitet."""
        state_file = os.path.join(folder, netsync.STATE_FILE)

        def background(work, then):
            def run():
                try:
                    result, error = work(), None
                except Exception as err:                        # sonst bliebe das Fenster gesperrt
                    result, error = None, err
                GLib.idle_add(lambda: then(result, error) and False, priority=GLib.PRIORITY_DEFAULT)
            threading.Thread(target=run, daemon=True).start()

        def failed(title, text, locked=True):
            if locked:
                background(lambda: netsync.release_lock(folder, device), lambda *_a: None)
            show_info(title, text)
            done(None)

        def prepare():
            netsync.acquire_lock(folder, device)
            try:
                remote = netsync.read_json(state_file) or {}
                if remote.get("updated") != plan.remote_info.get("updated"):
                    return remote.get("device") or "ein anderes Gerät"
                netsync.backup_remote(folder)
                return None
            except Exception:
                netsync.release_lock(folder, device)
                raise

        def prepared(other, error):
            if isinstance(error, netsync.LockError):
                failed("Netzwerk-Abgleich nicht möglich", f"{error}\nBitte später erneut versuchen.", locked=False)
            elif error is not None:
                failed("Netzwerk-Abgleich nicht möglich", f"Austauschordner nicht beschreibbar: {error}", locked=False)
            elif other is not None:
                failed("Netzwerk-Abgleich abgebrochen",
                       f"Inzwischen hat „{other}“ abgeglichen. Bitte den Abgleich erneut öffnen.")
            else:
                try:
                    backup = make_backup()
                    take_over()
                    save_now()                                  # erst die Mediathek, dann die Stände
                except Exception as err:
                    failed("Netzwerk-Abgleich fehlgeschlagen", f"{err}")
                    return
                reset_decks()
                library_changed()
                say("Schreibe den gemeinsamen Stand …")
                background(write, lambda jobs, err: written(jobs, err, backup))

        def take_over():
            records = plan.merged["tracks"]
            by_uid = {t.uid: t for t in library.values()}
            for uid, changes in plan.pull.items():
                if uid in by_uid:
                    netsync.apply_record(by_uid[uid], changes, base_path, audio)
            for uid in plan.new_local:
                track = Track(max(library, default=0) + 1, uid=uid)
                netsync.apply_record(track, records[uid], base_path, audio)
                library[track.id] = track
            gone = {by_uid[uid].id for uid in plan.delete_local if uid in by_uid}
            for track_id in gone:
                library.pop(track_id, None)
            if plan.playlists == merge3.PULL:
                id_of = {t.uid: t.id for t in library.values()}
                sl.clear_source(PLAYLISTS)
                storage._import_nodes(sl, netsync.playlists_with_ids(plan.merged["playlists"], id_of), None)
            elif gone:
                remove_from_playlists(sl.sources[PLAYLISTS], gone)
            if gone:
                sl.remove_track_refs(gone)                      # auch „Abgleich → …“
            if plan.settings_pull:
                table_before = fieldsources.load(settings)[0]
                settings.update(plan.settings_pull)
                fieldsources.forget_changed(library.values(), table_before, fieldsources.load(settings)[0])
                apply_shared_settings()

        def write():
            try:
                netsync.write_json(state_file, dict(plan.merged, format=netsync.FORMAT, device=device,
                                                    updated=netsync.now_text()))
                netsync.write_json(net_base_file, plan.merged)
            finally:
                netsync.release_lock(folder, device)
            GLib.idle_add(lambda: say("Vergleiche die Audiodateien …") and False, priority=GLib.PRIORITY_DEFAULT)
            return net_jobs(plan, with_audio, folder, audio, base_path)

        def written(jobs, error, backup):
            if error is not None:
                failed("Netzwerk-Abgleich fehlgeschlagen", f"{error}", locked=False)
                return
            pulled, pushed = plan.track_changes()
            done((f"Abgeglichen: {pulled} Track-Änderung(en) vom Netzwerk, {pushed} ins Netzwerk"
                  + (", Playlists " + ("übernommen" if plan.playlists == merge3.PULL else "geschrieben")
                     if plan.playlists else "")
                  + (f", {len(plan.settings_pull)} Einstellung(en) übernommen" if plan.settings_pull else "")
                  + f".\nSicherung vorher: {backup}", jobs))

        say("Lese den gemeinsamen Stand …")
        background(prepare, prepared)

    def apply_shared_settings():
        """Nach Übernahme geteilter Einstellungen: Farben, Tonart, Deck und Kürzel neu anwenden."""
        models.set_color_names(settings.get("color_names"))
        browser.refresh_color_names()
        if keys.current_format() != settings.get("key_format", keys.DEFAULT_FORMAT):
            keys.set_format(settings.get("key_format"))
            browser.refresh_keys()
        for d in decks:
            apply_deck_settings(d, settings)
        notify_decks()
        shortcut_manager._reload()
        sl.set_hidden_sources(settings.get(HIDDEN_SETTING) or [])
        sl.set_hidden_lists(settings.get(HIDDEN_LISTS_SETTING))

    def open_export(_button=None):
        exportdialog.ExportWindow(
            win, library, sl.visible_sources(include_hidden=True), browser._tracks_for,
            sl.sources.get(PLAYLISTS), settings, schedule_save).present()

    def skip_navidrome_lists(item):
        return (item.parent_item is sl.sources[SYNC]
                and item.title == externalsync.IMPORT_FOLDERS["navidrome"])

    # ---- Navidrome: Abgleich von Hand (Fenster) und automatisch ----
    navi_state_file = os.path.join(os.path.dirname(DATA_FILE), "navidrome-abgleich.json")
    navi = {"busy": False, "timer": 0, "fingerprint": None}

    def navidrome_entries():
        tree = navidromedialog.selection(sl.visible_sources(include_hidden=True), settings,
                                         sl.sources.get(PLAYLISTS), skip_navidrome_lists)
        return navidromedialog.entries(tree, sl.sources.get(PLAYLISTS), browser._tracks_for)

    def navidrome_fingerprint():
        """Prüfsumme über alles, was der Abgleich nach Navidrome bringt (Auswahl, Playlists,
        Favoriten, Bewertungen): nach Änderungen nur abgleichen, wenn sie sich geändert hat."""
        digest = hashlib.sha1()
        for name, tracks in navidrome_entries():
            digest.update(f"{name}\0{[t.id for t in tracks]}\n".encode())
        for track in library.values():
            if track.path and (track.favorite or track.rating):
                digest.update(f"{track.id}:{int(track.favorite)}{track.rating};".encode())
        return digest.hexdigest()

    def load_navidrome_state(key):
        try:
            with open(navi_state_file, encoding="utf-8") as fh:
                data = json.load(fh).get(key) or {}
            return {int(tid): (bool(v[0]), int(v[1])) for tid, v in data.items()}
        except (OSError, ValueError, AttributeError, TypeError, IndexError):
            return {}

    def save_navidrome_state(key, base):
        try:
            with open(navi_state_file, encoding="utf-8") as fh:
                data = json.load(fh)
            data = data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            data = {}
        data[key] = {str(tid): [fav, stars] for tid, (fav, stars) in base.items()}
        tmp = navi_state_file + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        os.replace(tmp, navi_state_file)

    def navidrome_sync(entries, progress=None, done=None):
        """Abgleich im Hintergrund; done(Ergebnis, Fehler) danach im Hauptthread (Fehler: die
        NavidromeError). False, wenn schon einer läuft oder kein Server eingerichtet ist."""
        if navi["busy"] or not na.configured(settings):
            return False
        navi["busy"] = True
        url, user = settings.get(na.URL_SETTING, ""), settings.get(na.USER_SETTING, "")
        client = na.Client(url, user, settings.get(na.AUTH_SETTING))
        key = na.owner_key(url, user)
        owned_all = dict(settings.get(na.OWNED_SETTING) or {})
        plain_entries = [(name, [na.plain(t) for t in tracks]) for name, tracks in entries]
        tracks = [na.plain(t) for t in library.values() if t.path]
        options = {"scan": bool(settings.get(na.SCAN_SETTING, False)),
                   **na.choice(settings),
                   "theirs_win": tuple(fieldsources.Policy(settings, "navidrome").primary(f)
                                       for f in ("favorite", "rating"))}
        base = load_navidrome_state(key)

        def work():
            try:
                result, error = na.run(client, plain_entries, tracks, dict(owned_all.get(key) or {}),
                                       base, options, progress), None
            except na.NavidromeError as err:
                result, error = None, err
            except Exception as err:                            # unerwartet: Meldung statt Absturz
                result, error = None, na.NavidromeError(f"{type(err).__name__}: {err}")
            GLib.idle_add(finish, result, error, priority=GLib.PRIORITY_DEFAULT)

        def finish(result, error):
            navi["busy"] = False
            if result is not None:
                owned_all[key] = result["owned"]
                settings[na.OWNED_SETTING] = owned_all
                apply_navidrome(result, key)
                navi["fingerprint"] = navidrome_fingerprint()
            if done is not None:
                done(result, error)
            return GLib.SOURCE_REMOVE

        threading.Thread(target=work, daemon=True).start()
        return True

    def apply_navidrome(result, key):
        """Ergebnis übernehmen: Listen, Playlists aus Navidrome, Favoriten und Bewertungen."""
        sl.set_sync_lists("navidrome", {"missing": result["missing"], "ambiguous": result["ambiguous"]})
        imported = result.get("imported")
        nodes = [{"type": "playlist", "title": name, "track_ids": ids}
                 for name, ids in (imported or {}).get("lists", [])]
        folder = sl.import_folder("navidrome", create=bool(nodes))
        if folder is not None:
            sl.sync_tree(folder, nodes)
            if folder.children.get_n_items() == 0:
                sl.remove_item(folder)
        ratings = result.get("ratings")
        if ratings:
            for tid, (fav, stars) in ratings["here"].items():
                track = library.get(tid)
                if track is not None:
                    track.favorite, track.rating = fav, stars
        library_changed()
        if ratings:
            def save_state(progress, _cancelled):
                progress("Speichere den Stand des Abgleichs …", None)
                storage.background.finish()                     # erst die Mediathek, dann der Stand
                save_navidrome_state(key, ratings["base"])

            def saved(_result, error):
                if error is not None:
                    print("Mediathek oder Stand des Navidrome-Abgleichs nicht gespeichert:", error)
            save_ahead()
            busy.run("Mit Navidrome abgleichen", save_state, saved, cancellable=False)

    def auto_navidrome(announce=False):
        """Automatischer Abgleich mit der gemerkten Auswahl, ohne Fenster. Ist der Server nicht
        erreichbar (z. B. unterwegs), bleibt es still; andere Fehler werden gemeldet."""
        navi["timer"] = 0

        def done(result, error):
            if error is not None:
                if announce or not error.offline:
                    show_info("Automatischer Abgleich mit Navidrome fehlgeschlagen", str(error))
                else:
                    print("Navidrome nicht erreichbar:", error)
            elif announce:
                show_info("Mit Navidrome abgeglichen", na.summary(result))

        if not navidrome_sync(navidrome_entries(), done=done) and not navi["busy"]:
            if announce:
                show_info("Automatischer Abgleich mit Navidrome",
                          "Bitte zuerst in den Einstellungen („Abgleich → Navidrome“) den Server eintragen.")
        return GLib.SOURCE_REMOVE

    def navidrome_after_save():
        """Nach Änderungen (beim Speichern): in einer Minute abgleichen, wenn sich etwas für
        Navidrome geändert hat."""
        if settings.get(na.AUTO_SETTING) != "changes" or not na.configured(settings) \
                or not firstrun.used(settings, "navidrome"):
            return
        if navi["timer"]:
            GLib.source_remove(navi["timer"])

        def check():
            navi["timer"] = 0
            if navi["busy"]:                                    # später noch einmal
                navi["timer"] = GLib.timeout_add_seconds(NAVIDROME_DELAY, check)
            elif navidrome_fingerprint() != navi["fingerprint"]:
                auto_navidrome()
            return GLib.SOURCE_REMOVE
        navi["timer"] = GLib.timeout_add_seconds(NAVIDROME_DELAY, check)

    saved_hooks.append(navidrome_after_save)

    def open_navidrome(_button=None):
        """Playlists mit einem Navidrome-Server abgleichen (Server usw. in den Einstellungen)."""
        window = navidromedialog.NavidromeWindow(
            win, sl.visible_sources(include_hidden=True), browser._tracks_for,
            sl.sources.get(PLAYLISTS), settings, schedule_save, navidrome_sync,
            skip=skip_navidrome_lists,
            open_settings=lambda: open_preferences(tab="navidrome", parent=window,
                                                   after=window.settings_changed))
        window.present()

    def open_playlist_export(_button=None):
        m3udialog.PlaylistExportWindow(
            win, sl.visible_sources(include_hidden=True), browser._tracks_for,
            sl.sources.get(PLAYLISTS), settings, schedule_save,
            skip=skip_navidrome_lists).present()

    # ---- Playlists als iTunes-XML (z. B. für Mixxx), von Hand (Fenster) und beim Beenden ----
    # clean: Die Datei war beim letzten Beenden aktuell. Fehlt die Notiz (Absturz, Fehler), entsteht sie beim Beenden neu
    itunes_xml = {"thread": None, "clean": settings.pop(itunesexport.CLEAN_SETTING, None) is True}

    def write_itunes(nodes, done):
        """Im Hintergrund schreiben, danach done(Bericht, Fehler) im Hauptthread. False, wenn es gerade schon läuft."""
        if itunes_xml["thread"] is not None:
            return False
        folder = settings.get(itunesexport.FOLDER_SETTING) or ""

        def work():
            try:
                result = itunesexport.write(folder, nodes), None
            except Exception as err:                            # Meldung statt Absturz
                result = None, err
            GLib.idle_add(finish, *result, priority=GLib.PRIORITY_DEFAULT)

        def finish(report, error):
            itunes_xml["thread"] = None
            done(report, error)
            return GLib.SOURCE_REMOVE

        itunes_xml["thread"] = threading.Thread(target=work, daemon=True)
        itunes_xml["thread"].start()
        return True

    def itunes_nodes():
        playlists = sl.sources.get(PLAYLISTS)
        sources = sl.visible_sources(include_hidden=True)
        tree = itunesexportdialog.selection(sources, settings, playlists)
        return itunesexport.nodes(sources, tree.checked, playlists, browser._tracks_for)

    def finish_itunes():
        """Beim Beenden, wenn eingeschaltet und etwas geändert ist: Danach startet man oft Mixxx, und das liest die Datei
        nur beim Start. Ein Fehler steht beim nächsten Start im Hinweis, jetzt sähe ihn niemand mehr."""
        if itunes_xml["thread"] is not None:
            itunes_xml["thread"].join()
        folder = settings.get(itunesexport.FOLDER_SETTING)
        if not (settings.get(itunesexport.AUTO_SETTING) and folder):
            return
        if pending["changed"] or not itunes_xml["clean"] or not os.path.exists(os.path.join(folder, itunesexport.FILENAME)):
            try:
                itunesexport.write(folder, itunes_nodes())
            except Exception as err:                            # das Speichern danach darf nicht ausfallen
                print("iTunes-XML nicht geschrieben:", err)
                settings[itunesexport.ERROR_SETTING] = str(err)
                return
        settings[itunesexport.CLEAN_SETTING] = True

    closing_hooks.append(finish_itunes)

    def tell_itunes():
        """Nach dem Start: Hat das Schreiben beim letzten Beenden nicht geklappt?"""
        error = settings.pop(itunesexport.ERROR_SETTING, None)
        if error:
            schedule_save()
            show_info("Playlists (iTunes-XML) beim letzten Beenden nicht aktualisiert", str(error))

    def open_itunes_export(_button=None):
        itunesexportdialog.ItunesExportWindow(
            win, sl.visible_sources(include_hidden=True), browser._tracks_for,
            sl.sources.get(PLAYLISTS), settings, schedule_save, write_itunes).present()

    def show_settings(before):
        """Zeigt die geänderten Einstellungen in der Oberfläche; before: Kopie von settings vor der Änderung."""
        fieldsources.forget_changed(library.values(), fieldsources.load(before)[0], fieldsources.load(settings)[0])
        models.set_color_names(settings.get("color_names"))
        browser.refresh_color_names()
        theme.apply(settings.get("theme"))
        waveform.set_colors(waveform.colors_from(settings))
        tips.set_mode(settings.get(tips.SETTING, "full"))
        fill_menus()
        theme.set_text_scale(settings.get("text_scale", 100))
        tagrules.use(settings)
        sl.set_hidden_sources(settings.get(HIDDEN_SETTING) or [])
        sl.set_hidden_lists(settings.get(HIDDEN_LISTS_SETTING))
        if keys.current_format() != settings.get("key_format", keys.DEFAULT_FORMAT):
            keys.set_format(settings.get("key_format"))
            browser.refresh_keys()
            notify_decks()
        if any(before.get(k) != settings.get(k) for k in ("deck_snap", "deck_loop_beats", "deck_analyze_key")):
            for d in decks:                                     # nur wenn geändert (Deck-Wahl bleibt sonst)
                apply_deck_settings(d, settings)
            notify_decks()
        browser.set_organize_enabled(bool(settings.get("library_folder")))
        if any(before.get(k) != settings.get(k) for k in (autolists.GROUPS_SETTING, autolists.LIMIT_SETTING, "color_names")):
            library_changed(check_files=False, save=False)

    def import_settings(groups, chosen):
        """Übernimmt Einstellungen aus einer Datei (settingsfile.plan) und zeigt sie sofort. Der Stand davor liegt
        danach im Sicherungsordner (dessen Pfad ist das Ergebnis). Abgeglichen wird dabei nichts."""
        remember_window_state()                                 # Spalten, wie sie gerade sind
        kept = settingsfile.keep_before(backup_folder, settings, as_int(settings.get("backup_keep"), 10))
        before = dict(settings)
        changes = settingsfile.apply(settings, groups, chosen)
        table, units = deepcopy(settings.get("table")), deepcopy(settings.get("inventory_view"))
        show_settings(before)
        if "shortcuts" in changes:
            shortcut_manager.restore(settings.get("shortcuts"))
        if "table" in changes:
            browser.apply_table_state(table) if table else browser.reset_columns()
        if "browser_filters" in changes:
            shown = settings.get("browser_filters", True)
            if filters_before["value"] is not None:             # für das offene Deck eingeklappt
                filters_before["value"] = shown
            else:
                browser.set_filters_visible(shown)
        if "inventory_view" in changes:
            inventory_view.apply_state(units)
        if mix_view is not None:
            for key, default, show in (("two_decks", True, mix_view.set_two),
                                       ("decks_minimized", False, mix_view.set_minimized),
                                       ("deck_zoom", 8.0, mix_view.set_window),
                                       ("deck_remaining", False, mix_view.set_remaining)):
                if key in changes:
                    show(settings.get(key, default))
        schedule_save()
        return kept

    def open_preferences(_button=None, tab="general", parent=None, after=None, notice="", hint="", then=None):
        """parent: Fenster, über dem die Einstellungen erscheinen; after(): nach jedem Übernehmen und Sichern. hint, then:
        Hinweis auf der Seite und was nach dem Sichern weitergeht."""
        def take_file(groups, chosen):
            try:
                text = f"Übernommen. Der Stand davor: {import_settings(groups, chosen)}"
            except OSError as err:                              # Sicherung ging nicht: nichts geändert
                text = f"Nicht übernommen, die Sicherung des jetzigen Stands ist fehlgeschlagen: {err}"
            open_preferences(tab="backups", parent=parent, after=after, notice=text)

        def apply(values):
            auto_before = syncdialog.auto_mode(settings, "mixxx")
            navi_auto_before = settings.get(na.AUTO_SETTING, "off")
            import_before = importfolder.sources(settings)
            before = dict(settings)
            settings.update(values)
            show_settings(before)
            set_latency_mode(settings.get(LATENCY_SETTING, "normal"))
            for p in players:
                p.set_output_device(settings.get(DEVICE_SETTING, ""))
            schedule_save()
            if any(rule != "ignore" for _f, rule in set(importfolder.sources(settings)) - set(import_before)):
                GLib.idle_add(take_purchases)                   # neuer Import-Ordner oder neue Regel: gleich ansehen
            if syncdialog.auto_mode(settings, "mixxx") == "auto" and auto_before == "off":      # gleich zum ersten Mal abgleichen
                GLib.idle_add(lambda: auto_mixxx(announce=True))
            if settings.get(na.AUTO_SETTING, "off") != "off" and navi_auto_before == "off" \
                    and na.configured(settings):
                GLib.idle_add(lambda: auto_navidrome(announce=True))   # gleich zum ersten Mal
            if after is not None:
                after()

        PreferencesWindow(parent or win, settings, apply, shortcut_manager, tab, backup_folder,
                          mixxx_tree, traktor_both_ways(), sl.hideable_sources(), backup_now=make_backup,
                          lost_lists=lost_lists, on_setup=open_setup, on_import=take_file, notice=notice,
                          hint=hint, then=then).present()

    def open_setup():
        """Einrichtungs-Assistent (firstrun): Einstellungen aus einer Datei oder Schritt für Schritt."""
        def done(values):
            before = dict(settings)
            settings.update(values)
            show_settings(before)
            schedule_save()

        def take_file(groups, chosen):
            try:
                import_settings(groups, chosen)
            except OSError as err:                              # Sicherung ging nicht: nichts geändert
                return f"Nicht übernommen, die Sicherung des jetzigen Stands ist fehlgeschlagen: {err}"

        first_sync = {"mixxx": "sync_mixxx", "rekordbox": "sync_rekordbox", "traktor": "sync_traktor",
                      "itunes": "sync_itunes", "tidal": "sync_tidal", "navidrome": "sync_navidrome",
                      "purchases": "take_purchases"}
        def first_sync_of(part):
            """Erster Abgleich aus dem Assistenten: mit dem dort eingetragenen Pfad, ohne Dateiwahl."""
            path = syncdialog.saved_xml(settings, part) if part in syncdialog.XML_KEYS else None
            if path:
                start_sync(part, path=path)
            else:
                run_menu(first_sync[part])

        ready = {"tidal": lambda: bool((settings.get(tidal.CLIENT_SETTING) or "").strip()),
                 "navidrome": lambda: na.configured(settings)}
        firstrun.SetupWindow(
            win, settings, done, start_sync=first_sync_of,
            open_settings=lambda window, tab, after: open_preferences(tab=tab, parent=window, after=after),
            service_ready=lambda part: part in ready and ready[part](), take_file=take_file).present()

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

    def import_folders(_button=None):
        """Ganze Ordner importieren (samt Unterordnern); der Dateidialog kann nur eines von
        beidem, Dateien oder Ordner, auswählen."""
        dialog = Gtk.FileDialog(title="Ordner importieren")

        def done(dlg, result):
            try:
                folders = dlg.select_multiple_folders_finish(result)
            except GLib.Error:                                  # abgebrochen
                return
            do_import([folders.get_item(i).get_path() for i in range(folders.get_n_items())
                       if folders.get_item(i).get_path()])

        dialog.select_multiple_folders(win, None, done)

    def on_delete_requested(_w, tracks):
        """Rückfrage vor dem Löschen. Liegen Dateien der Tracks im Basis-Pfad, entscheidet die
        Einstellung „delete_files“: nachfragen (Standard), in den Papierkorb legen oder behalten."""
        n = len(tracks)
        dialog = Gtk.AlertDialog()
        dialog.set_message("Aus der Mediathek löschen?" if n == 1
                           else f"{n} Tracks aus der Mediathek löschen?")
        files = importer.managed_paths(tracks, library, settings.get("library_folder", ""))
        mode = settings.get("delete_files", "ask") if files else "keep"
        detail = ("Die Auswahl wird auch aus allen Playlists entfernt. "
                  "Das lässt sich nicht rückgängig machen.")
        if mode == "ask":
            detail += (f"\n\n{len(files)} Audiodatei(en) der Auswahl liegen im Basis-Pfad. Sollen sie "
                       "in den Papierkorb gelegt oder beibehalten werden?")
            buttons = ["Abbrechen", "Dateien behalten", "Dateien löschen"]
        else:
            if mode == "trash":
                detail += (f"\n\n{len(files)} Audiodatei(en) im Basis-Pfad werden in den Papierkorb "
                           "gelegt.")
            buttons = ["Abbrechen", "Löschen"]
        dialog.set_detail(detail)
        dialog.set_buttons(buttons)
        dialog.set_cancel_button(0)
        dialog.set_default_button(0)

        def done(dlg, result):
            try:
                choice = dlg.choose_finish(result)
            except GLib.Error:                                  # Dialog geschlossen
                return
            if choice == 0:
                return
            with_files = (choice == 2) if mode == "ask" else mode == "trash"
            delete_from_library(tracks, with_files)

        dialog.choose(win, None, done)

    # ---- Verbindungen ----
    def on_item_selected(_w, item):
        if item is not None and item.key == INVENTORY:
            shown = main_stack.get_visible_child() is inventory_view
            main_stack.set_visible_child(inventory_view)
            if shown:                                           # nur ein anderer Standort
                inventory_view.set_location(sl.location_of(item))
            else:
                refresh_inventory(entering=True)
            return
        main_stack.set_visible_child(browser)
        browser.show_item(item)

    sl.connect("item-selected", on_item_selected)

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

    def on_hidden_changed(_sl):
        settings[HIDDEN_SETTING] = sl.hidden_sources()
        schedule_save()

    sl.connect("hidden-changed", on_hidden_changed)

    def on_hidden_lists_changed(_sl):
        settings[HIDDEN_LISTS_SETTING] = sl.hidden_lists()
        schedule_save()

    sl.connect("hidden-lists-changed", on_hidden_lists_changed)

    def lost_lists(chosen, limit=None):
        """Hinweis, wenn durch andere Unterteilungen (chosen: {Source: Schlüssel}) oder eine andere Höchstlänge Listen wegfallen, die für einen
        Abgleich oder Export angehakt sind, sonst ""."""
        users = []
        limit_now = autolists.limit_of(settings)
        limit = limit or limit_now
        for source, groups in chosen.items():
            groups = autolists.groups_of({autolists.GROUPS_SETTING: {source: groups}}, source)
            now = autolists.groups_of(settings, source)
            if groups == now and (limit == limit_now or autolists.SPLIT not in now):
                continue
            entries = group_state["entries"].get(source, ())
            left = {SEPARATOR.join((SOURCE_LABELS[source], *path)) for path in
                    set(autolists.node_paths(autolists.source_nodes(source, entries, now, limit_now)))
                    - set(autolists.node_paths(autolists.source_nodes(source, entries, groups, limit)))}
            for key, name in LIST_USERS:
                marks = settings.get(key)
                if name not in users and isinstance(marks, dict) and any(marks.get(path) is True for path in left):
                    users.append(name)
        if not users:
            return ""
        return (f"Davon fallen Listen weg, die hier angehakt sind: {', '.join(users)}. Prüfe dort danach die Häkchen. "
                "Beim nächsten Abgleich können die bisherigen Playlists im anderen Programm verschwinden.")

    def on_groups_requested(_sl, source, chosen):
        def apply():
            saved = settings.get(autolists.GROUPS_SETTING)
            settings[autolists.GROUPS_SETTING] = {**(saved if isinstance(saved, dict) else {}), source: list(chosen)}
            library_changed(check_files=False)

        warning = lost_lists({source: chosen})
        if not warning:
            apply()
            return
        dialog = Gtk.AlertDialog()
        dialog.set_message(f"„{SOURCE_LABELS[source]}“ anders unterteilen?")
        dialog.set_detail(warning)
        dialog.set_buttons(["Abbrechen", "Umstellen"])
        dialog.set_cancel_button(0)
        dialog.set_default_button(0)

        def done(dlg, result):
            try:
                choice = dlg.choose_finish(result)
            except GLib.Error:
                return
            if choice == 1:
                apply()
        dialog.choose(win, None, done)

    sl.connect("groups-requested", on_groups_requested)

    # ---- Tags in der ganzen Mediathek umbenennen oder entfernen (Rechtsklick unter „Tags“) ----
    def tagged_tracks(tag):
        key = tag.casefold()
        return [t for t in library.values() if any(x.casefold() == key for x in t.tag_list())]

    def change_tag(old, new):
        if models.rename_tag(library.values(), old, new):
            library_changed()

    def ask_tag_rename(tag):
        count = len(tagged_tracks(tag))
        dialog = Gtk.Window(title="Tag umbenennen", modal=True, resizable=False, transient_for=win)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, margin_top=14,
                      margin_bottom=14, margin_start=14, margin_end=14)
        box.append(Gtk.Label(xalign=0, label=f"„{tag}“ in {count} Track{'' if count == 1 else 's'} "
                                             "umbenennen in:"))
        entry = Gtk.Entry(text=tag, width_chars=32, activates_default=True)
        box.append(entry)
        hint = Gtk.Label(xalign=0, wrap=True, max_width_chars=44)
        hint.add_css_class("dim-label")
        box.append(hint)
        buttons = Gtk.Box(spacing=8, halign=Gtk.Align.END)
        cancel = Gtk.Button(label="Abbrechen")
        ok = Gtk.Button(label="Umbenennen", css_classes=["suggested-action"])
        buttons.append(cancel)
        buttons.append(ok)
        box.append(buttons)
        dialog.set_child(box)
        dialog.set_default_widget(ok)
        known = {t.casefold(): t for t in browser.all_tags()}

        def update(*_a):
            new = models.clean_tag(entry.get_text())
            other = known.get(new.casefold()) if new.casefold() != tag.casefold() else None
            hint.set_label(f"„{other}“ gibt es schon: beide Tags werden zusammengeführt." if other
                           else "")
            hint.set_visible(bool(other))
            ok.set_label("Zusammenführen" if other else "Umbenennen")
            ok.set_sensitive(bool(new) and new != tag)

        def apply(*_a):
            new = models.clean_tag(entry.get_text())
            if not new or new == tag:
                return
            dialog.close()
            change_tag(tag, new)

        entry.connect("changed", update)
        ok.connect("clicked", apply)
        cancel.connect("clicked", lambda *_a: dialog.close())
        update()
        dialog.present()
        entry.grab_focus()
        inst_tag_dialog["window"] = dialog              # für Tests

    inst_tag_dialog = {}

    def ask_tag_remove(tag):
        count = len(tagged_tracks(tag))
        dialog = Gtk.AlertDialog()
        dialog.set_message(f"Tag „{tag}“ entfernen?")
        dialog.set_detail(f"Der Tag wird aus {count} Track{'' if count == 1 else 's'} entfernt. "
                          "Die Tracks selbst bleiben.")
        dialog.set_buttons(["Abbrechen", "Entfernen"])
        dialog.set_cancel_button(0)
        dialog.set_default_button(0)

        def done(dlg, result):
            try:
                choice = dlg.choose_finish(result)
            except GLib.Error:
                return
            if choice == 1:
                change_tag(tag, "")

        dialog.choose(win, None, done)

    def on_tag_requested(_sl, action, tag):
        (ask_tag_rename if action == "rename" else ask_tag_remove)(tag)

    sl.connect("tag-requested", on_tag_requested)
    browser.connect("playlist-edited", schedule_save)
    # Favoriten, Exemplare, Tags ändern Listen der Seitenleiste; die Dateien bleiben dieselben
    browser.connect("tracks-edited", lambda w, tracks: library_changed(check_files=False))
    browser.connect("tracks-retouched", schedule_save)              # Bewertung, Farbe: nur speichern

    def on_organize_requested(_w, tracks):
        organize(tracks, announce=True)
        library_changed()

    browser.connect("organize-requested", on_organize_requested)

    def on_analysis_requested(_w, tracks):
        """Raster (mit Tempo) und Tonart im Hintergrund für alle markierten Tracks ermitteln, bei denen sie fehlen."""
        reason = analysis_bar.add(tracks)
        if reason:
            show_info("Nichts zu analysieren", reason)

    def may_apply_analysis():
        """Jetzt Ergebnisse eintragen? Nicht während einer Arbeit, die die Mediathek sperrt, und nicht, solange ein
        Fenster (Track-Editor, Abgleich …) mit den bisherigen Werten rechnet."""
        return not busy.running() and not any(w is not win and w.get_visible() for w in Gtk.Window.list_toplevels())

    def on_analysis_applied(tracks):
        for d in decks:
            if d.track in tracks:
                d.refresh()

    def on_analysis_finished(changed):
        if changed:                                             # erst jetzt: Unterwegs sprängen die Zeilen
            library_changed(check_files=False, save=False)

    analysis_bar = AnalysisBar(lambda track: library.get(track.id) is track, may_apply_analysis, on_analysis_applied,
                               schedule_save, on_analysis_finished, show_info)

    def on_analysis_undo(_w, tracks):
        changed = [t for t in tracks if analysisundo.undo(t)]
        for d in decks:
            if d.track in changed:
                d.refresh()
        if changed:
            library_changed(check_files=False)

    browser.connect("analysis-requested", on_analysis_requested)
    browser.connect("analysis-undo-requested", on_analysis_undo)
    browser.connect("grid-checked", on_grid_checked)
    browser.grid_checks = grid_checks
    browser.connect("tags-requested", lambda _w, tracks: read_tags(tracks))
    browser.set_organize_enabled(bool(settings.get("library_folder")))

    def on_artists_requested(_w, tracks):
        """Künstlerliste aus Artist, Album-Interpret und Titel ableiten (erweiterte Stufe)."""
        exceptions = artistnames.exceptions_from(settings)
        derived = {}
        for track in tracks:
            names = artistnames.derive_artists(
                track.artist, track.title, track.album_artist, track.compilation,
                ambiguous=True, exceptions=exceptions)
            derived[track.id] = "; ".join(names)
        changes = [t for t in tracks if derived[t.id] != t.artists]
        overwritten = sum(1 for t in changes if t.artists)

        def apply(merge):
            """merge=True: vorhandene Einträge behalten, Abgeleitetes ergänzen."""
            for track in changes:
                if merge and track.artists:
                    track.artists = normalize_genres(f"{track.artists}; {derived[track.id]}")
                else:
                    track.artists = derived[track.id]
            library_changed()

        if not changes:
            show_info("Nichts zu ändern", "Die Künstlerlisten stimmen schon mit der Ableitung überein.")
        elif not overwritten:
            apply(False)
        else:
            dialog = Gtk.AlertDialog()
            dialog.set_message("Vorhandene Künstlerlisten überschreiben?")
            dialog.set_detail(f"Bei {overwritten} der {len(changes)} betroffenen Tracks ist die Liste "
                              "schon gefüllt. „Ergänzen“ behält die vorhandenen Einträge und fügt "
                              "die abgeleiteten hinzu, „Überschreiben“ ersetzt die Liste durch die "
                              "Ableitung.")
            dialog.set_buttons(["Abbrechen", "Ergänzen", "Überschreiben"])
            dialog.set_cancel_button(0)
            dialog.set_default_button(1)

            def done(dlg, result):
                try:
                    choice = dlg.choose_finish(result)
                except GLib.Error:
                    return
                if choice in (1, 2):
                    apply(merge=choice == 1)
            dialog.choose(win, None, done)

    browser.connect("artists-requested", on_artists_requested)

    def all_tracks():
        return list(library.values())

    # ---- Inventar (inventory.py, inventoryview.py, inventorydialogs.py) ----
    def refresh_inventory(entering=False):
        """Inventar auffrischen, wenn es zu sehen ist. entering: gerade dorthin gewechselt (bei einer
        großen Mediathek mit Ladehinweis)."""
        inventory_view.set_locations(settings.get(inventory.LOCATIONS_SETTING) or [])
        if main_stack.get_visible_child() is inventory_view:
            inventory_view.set_location(sl.location_of(sl.selected_item()))
            if entering:
                inventory_view.load(all_tracks)
            else:
                inventory_view.show_tracks(all_tracks())

    def units_touched(units):
        for track in inventory.tracks_of(units):
            track.update_summary()
        save_edit()
        library_changed(save=False)

    def on_inventory_edit(units):
        copies = [c for u in units for c in u.copies]

        def done(changes):
            for copy in copies:
                copy.apply(changes)
            units_touched(units)

        inventorydialogs.CopiesEditor(win, copies, done, albums=len(units)).present()

    def on_inventory_dispose(units):
        resolved = inventory.resolved([u for u in units if u.status == "owned"])
        if not resolved:
            return

        def done(plan):
            for copy, change in plan:
                copy.apply(change)
            units_touched(units)

        inventorydialogs.DisposeDialog(win, resolved, done).present()

    def on_inventory_show(units):
        tracks = inventory.tracks_of(units)
        if sl.select_source(LIBRARY) and not browser.select_tracks(tracks):
            show_info("Tracks nicht in der Mediathek",
                      "Die Tracks stehen nur auf der Wunschliste (Source „Mediathek“ zeigt sie nicht).")

    def on_inventory_add(units, fmt):
        """Den Tracks jeder Zeile ein neues Exemplar im Format fmt geben; Label, Kat.-Nr.,
        Erscheinungsdatum, Kaufdatum und Händler kommen vom Exemplar der Zeile."""
        for unit in units:
            for track, copy in zip(unit.tracks, unit.copies):
                values = {name: getattr(copy, name) for name in COPY_TAKEOVER}
                track.copies.append(Copy(format=fmt, **values))
        units_touched(units)

    def set_location(units, name):
        for unit in units:
            for copy in unit.copies:
                copy.location = name
        units_touched(units)

    def on_inventory_locate(units, name):
        if name == inventoryview.NEW_LOCATION:
            ask_location_name("", lambda new: (add_location(new), set_location(units, new)))
        else:
            set_location(units, name)

    def add_location(name):
        names = settings.get(inventory.LOCATIONS_SETTING) or []
        settings[inventory.LOCATIONS_SETTING] = inventory.locations([], names + [name])

    def ask_location_name(old, on_name):
        """Fragt nach dem Namen eines Standorts (neu: old ""); on_name(Name) nach OK."""
        known = {inventory.location_key(n): n for n in settings.get(inventory.LOCATIONS_SETTING) or []}
        dialog = Gtk.Window(title="Standort umbenennen" if old else "Neuer Standort", modal=True,
                            resizable=False, transient_for=win)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, margin_top=14,
                      margin_bottom=14, margin_start=14, margin_end=14)
        box.append(Gtk.Label(xalign=0, label=f"„{old}“ umbenennen in:" if old else
                             "Name des Standorts (z. B. Stapel Flohmarkt, Kiste 3, Regal A):"))
        entry = Gtk.Entry(text=old, width_chars=32, activates_default=True)
        box.append(entry)
        hint = Gtk.Label(xalign=0, wrap=True, max_width_chars=44, visible=False)
        hint.add_css_class("dim-label")
        box.append(hint)
        buttons = Gtk.Box(spacing=8, halign=Gtk.Align.END)
        cancel = Gtk.Button(label="Abbrechen")
        ok = Gtk.Button(label="Umbenennen" if old else "Anlegen", css_classes=["suggested-action"])
        buttons.append(cancel)
        buttons.append(ok)
        box.append(buttons)
        dialog.set_child(box)
        dialog.set_default_widget(ok)

        def update(*_a):
            new = inventory.clean_location(entry.get_text())
            other = known.get(inventory.location_key(new))
            same = inventory.location_key(new) == inventory.location_key(old)
            merge = bool(old) and other is not None and not same
            hint.set_label(f"„{other}“ gibt es schon: beide Standorte werden zusammengeführt." if merge
                           else "")
            hint.set_visible(merge)
            ok.set_label("Zusammenführen" if merge else ("Umbenennen" if old else "Anlegen"))
            ok.set_sensitive(bool(new) and new != old)

        def apply(*_a):
            new = inventory.clean_location(entry.get_text())
            if not new or new == old:
                return
            dialog.close()
            if inventory.location_key(new) != inventory.location_key(old):
                new = known.get(inventory.location_key(new), new)    # vorhandene Schreibweise
            on_name(new)

        entry.connect("changed", update)
        ok.connect("clicked", apply)
        cancel.connect("clicked", lambda *_a: dialog.close())
        update()
        dialog.present()
        entry.grab_focus()
        inst_location_dialog["window"] = dialog         # für Tests

    inst_location_dialog = {}

    def copies_at(name):
        key = inventory.location_key(name)
        return [c for t in library.values() for c in t.copies if inventory.location_key(c.location) == key]

    def rename_location(old, new):
        for copy in copies_at(old):
            copy.location = new
        names = [n for n in settings.get(inventory.LOCATIONS_SETTING) or []
                 if inventory.location_key(n) != inventory.location_key(old)]
        settings[inventory.LOCATIONS_SETTING] = inventory.locations([], names + [new])
        library_changed()
        sl.select_location(new)

    def remove_location(name):
        count = len({id(t) for t in library.values() for c in t.copies
                     if inventory.location_key(c.location) == inventory.location_key(name)})

        def apply():
            for copy in copies_at(name):
                copy.location = ""
            settings[inventory.LOCATIONS_SETTING] = [
                n for n in settings.get(inventory.LOCATIONS_SETTING) or []
                if inventory.location_key(n) != inventory.location_key(name)]
            library_changed()

        if not count:
            apply()
            return
        dialog = Gtk.AlertDialog()
        dialog.set_message(f"Standort „{name}“ entfernen?")
        dialog.set_detail(f"Die Exemplare an {count} Track{'' if count == 1 else 's'} verlieren diesen "
                          "Standort. Die Exemplare selbst bleiben.")
        dialog.set_buttons(["Abbrechen", "Entfernen"])
        dialog.set_cancel_button(0)
        dialog.set_default_button(0)

        def done(dlg, result):
            try:
                choice = dlg.choose_finish(result)
            except GLib.Error:
                return
            if choice == 1:
                apply()

        dialog.choose(win, None, done)

    def on_location_requested(_sl, action, name):
        if action == "new":
            ask_location_name("", lambda new: (add_location(new), library_changed(), sl.select_location(new)))
        elif action == "rename":
            ask_location_name(name, lambda new: rename_location(name, new))
        elif action == "remove":
            remove_location(name)

    sl.connect("location-requested", on_location_requested)
    sl.connect("location-dropped", lambda _sl, name: inventory_view.drag_units
               and set_location(inventory_view.drag_units, name))

    def on_inventory_requested(_w, tracks):
        """Track-Kontextmenü „Im Inventar zeigen“: die Album-Exemplare der Tracks markieren."""
        if sl.select_source(INVENTORY):
            inventory_view.reveal_tracks(tracks)

    browser.connect("inventory-requested", on_inventory_requested)

    def on_inventory_labels(units):
        """Etiketten für genau die markierten Album-Exemplare (Inhalt „Alben“)."""
        albums = [labelrender.AlbumItem(u.tracks, u.copies[0]) for u in units]
        labelprint.LabelPrintWindow(win, inventory.tracks_of(units), settings, schedule_save,
                                    albums=albums).present()

    def on_inventory_discogs(units, show):
        if show:
            # höchstens fünf Seiten auf einmal
            for release_id in list(dict.fromkeys(filter(None, (u.value("discogs_id") for u in units))))[:5]:
                Gtk.show_uri(win, discogs.page_url(release_id), Gdk.CURRENT_TIME)
        else:
            inventorydialogs.DiscogsLinkDialog(win, units[0], lambda: units_touched(units)).present()

    def on_inventory_positions(units):
        inventorydialogs.PositionsDialog(win, units[0], lambda: units_touched(units)).present()

    def copy_cover_to_folders(unit):
        """Das Bild der Platte als cover.png in die Ordner ihrer Audiodateien; Vorhandenes erst nach Rückfrage."""
        source = next((path for kind, path in covers.unit_sources(unit) if kind == "file" and os.path.isfile(path)), "")
        folders = covers.folders_of(unit.tracks)
        if not source or not folders:
            show_info("Cover nicht kopiert", "Zu diesem Exemplar gibt es kein eigenes Cover." if not source else
                      "Zu den Tracks dieses Exemplars gibt es keine Audiodateien.")
            return

        def copy():
            try:
                covers.copy_to_folders(source, folders)
            except OSError as err:
                show_info("Cover nicht kopiert", str(err))
            show_covers()
        there = [f for f in folders if os.path.exists(os.path.join(f, covers.COVER_NAME))]
        if not there:
            copy()
            return
        dialog = Gtk.AlertDialog()
        dialog.set_message("Vorhandene cover.png ersetzen?")
        dialog.set_detail("\n".join(there[:5] + ([f"… und {len(there) - 5} weitere"] if len(there) > 5 else [])))
        dialog.set_buttons(["Abbrechen", "Ersetzen"])
        dialog.set_cancel_button(0)
        dialog.set_default_button(1)

        def done(dlg, result):
            try:
                if dlg.choose_finish(result) == 1:
                    copy()
            except GLib.Error:
                pass
        dialog.choose(win, None, done)

    def set_inventory_cover(units, data):
        """Bilddaten als Cover der Exemplare; leer = entfernen."""
        try:
            name = covers.store(data) if data else ""
        except OSError as err:
            cover_failed(str(err))
            return
        for unit in units:
            for copy in unit.copies:
                copy.cover = name
        save_edit()                                             # sonst hängt nichts von den Bildern ab
        show_covers()

    def cover_failed(text):
        show_info("Cover nicht übernommen", text)

    def on_inventory_cover(units, action):
        def assign(data):
            set_inventory_cover(units, data)
        if action == "choose":
            coverinput.choose(win, assign, cover_failed)
        elif action == "paste":
            coverinput.paste(win, assign, cover_failed)
        elif action == "folder":
            copy_cover_to_folders(units[0])
        else:
            assign(b"")

    def on_inventory_drop(unit, value):
        """Ein Bild wird zum Cover der Zeile; andere Dateien werden importiert wie überall im Fenster."""
        paths = [f.get_path() for f in value.get_files() if f.get_path()] if isinstance(value, Gdk.FileList) else []
        if paths and not all(coverinput.is_image(p) for p in paths):
            do_import(paths)
        elif unit is None:
            cover_failed("Bitte das Bild auf eine Zeile ziehen.")
        else:
            coverinput.read_value(value, lambda data: set_inventory_cover([unit], data), cover_failed)

    inventory_view = inventoryview.InventoryView(settings, schedule_save, on_inventory_edit,
                                                 on_inventory_dispose, on_inventory_show,
                                                 on_inventory_add, on_inventory_locate,
                                                 on_inventory_labels, on_inventory_discogs, on_inventory_cover,
                                                 on_inventory_positions, on_inventory_drop)

    def on_deck_requested(_w, tracks, index):
        """Track in Deck A (0) oder B (1) laden (pausiert) und das Deck aktiv machen. Ohne die
        Deck-Leiste (numpy/Cairo fehlen) gibt es nur Deck A, dann klappt der Editor auf."""
        track = tracks[0]
        if not track.path or not os.path.isfile(track.path):
            show_info("Keine Audiodatei", "Der Track hat keine (auffindbare) Audiodatei.")
            return
        if mix_view is None:
            index = 0
        elif index == 1:
            mix_view.set_two(True)                              # Deck B einblenden
        target = players[index]
        if target.track is not track:
            target.load_track(track, start=decks[index].load_start(track))   # pausiert laden
        if mix_view is not None:
            mix_view.set_active(index)
        else:
            deck_toggle.set_active(True)

    browser.connect("deck-requested", on_deck_requested)

    def on_track_activated(_w, track):
        """Doppelklick: in Deck A laden, läuft es, in Deck B. Ein laufendes Deck wird nie ersetzt, außer
        bei nur einem Deck. Ob es gleich losgeht, sagt die Einstellung „deck_autoplay“."""
        if not track.path or not os.path.isfile(track.path):
            show_info("Keine Audiodatei", "Der Track hat keine (auffindbare) Audiodatei.")
            return
        two = mix_view is not None and mix_view.two
        running = [p.mode == "playing" for p in players[:2 if two else 1]]
        if two and all(running):
            show_info("Beide Decks laufen", "Halte ein Deck an, oder lade den Track per Rechtsklick → "
                                            "„In Deck laden“ in ein laufendes.")
            return
        index = running.index(False) if two else 0
        autoplay = settings.get("deck_autoplay", "off")
        play = autoplay == "always" or autoplay == "alone" and not (two and any(running))
        target = players[index]
        if target.track is not track:
            target.play_track(track, start=decks[index].load_start(track), play=play)
        elif play and target.mode != "playing":
            target.toggle()
        if mix_view is not None:
            mix_view.set_active(index)

    def load_selected(index):
        tracks = browser._selected_tracks()
        if tracks:
            on_deck_requested(browser, tracks, index)

    def on_labels_requested(_w, tracks):
        labelprint.LabelPrintWindow(win, tracks, settings, schedule_save).present()

    browser.connect("labels-requested", on_labels_requested)

    def open_labels(*_):
        """Etiketten für das Markierte der gezeigten Tabelle. Ist nichts markiert, erst fragen: Die Liste kann die
        ganze Mediathek sein."""
        if main_stack.get_visible_child() is inventory_view:
            marked, shown, start = inventory_view.selected_units(), inventory_view.visible_units(), on_inventory_labels
            names = "Exemplar", "Exemplare"
        else:
            marked = browser._selected_tracks()
            shown = [] if marked else [browser.selection.get_item(i) for i in range(browser.selection.get_n_items())]
            names = "Track", "Tracks"

            def start(tracks):
                on_labels_requested(browser, tracks)
        if marked:
            start(marked)
            return
        if not shown:
            return
        dialog = Gtk.AlertDialog()
        dialog.set_message("Es ist nichts markiert")
        dialog.set_detail(f"Etiketten für die ganze angezeigte Liste drucken ({len(shown)} "
                          f"{names[len(shown) != 1]})?")
        dialog.set_buttons(["Abbrechen", "Ganze Liste"])
        dialog.set_cancel_button(0)
        dialog.set_default_button(0)

        def done(dlg, result):
            try:
                choice = dlg.choose_finish(result)
            except GLib.Error:
                return
            if choice == 1:
                start(shown)
        dialog.choose(win, None, done)

    # Bei offenem Deck sind die Filtertabellen eingeklappt (mehr Platz); beim Schließen kommen sie
    # wieder, wenn sie vorher offen waren. Gespeichert wird der Zustand ohne Deck.
    filters_before = {"value": None}

    def filters_setting():
        if filters_before["value"] is not None and not browser.filters_visible:
            return filters_before["value"]
        return browser.filters_visible

    def fold_filters(deck_open):
        if deck_open and filters_before["value"] is None:
            filters_before["value"] = browser.filters_visible
            if browser.filters_visible:
                browser.set_filters_visible(False)
        elif not deck_open and filters_before["value"] is not None:
            before, filters_before["value"] = filters_before["value"], None
            if before and not browser.filters_visible:
                browser.set_filters_visible(True)

    edit_state = {"on": False, "busy": False}

    def fit_details(*_args):
        """Bearbeiten-Modus (Details offen): Die Details bekommen den Platz. Passt die Tabelle mit wenigstens
        drei Zeilen (Mindesthöhe) noch neben Details mit kurzen Cue-Listen, bleibt sie mit der Seitenleiste
        stehen, und die Listen wachsen mit ihren Cues, bis nur noch diese Mindesthöhe frei ist. Sonst (kleine
        Bildschirme) verschwinden beide, und die Details füllen das Fenster und scrollen bei Bedarf in sich.
        Gerechnet wird mit der jetzigen Fensterhöhe: Ein größeres Mindestmaß würde das Fenster über
        den Bildschirm wachsen lassen (und es aus der Maximierung holen)."""
        if deck_error is not None or edit_state["busy"]:
            return
        edit_state["busy"] = True
        try:
            _layout_edit_mode(deck_toggle.get_active())
        finally:
            edit_state["busy"] = False

    def _layout_edit_mode(on):
        def low(widget):
            return widget.measure(Gtk.Orientation.VERTICAL, -1)[0]
        edit_state["on"] = on
        if not on:                                              # Liste zusammenstellen: wie gewohnt
            main_stack.set_visible(True)
            sidebar.set_visible(True)
            deck_revealer.set_vexpand(False)
            deck_revealer.set_valign(Gtk.Align.END)
            deck_scroll.set_vexpand(False)
            deck_scroll.set_max_content_height(640)
            deck_scroll.set_min_content_height(DECK_MIN_HEIGHT)
            return
        height = win.get_height() or 0
        if height <= 0 or height > _available_height(win, 0):
            height = _available_height(win, 40)
        # Fenster ohne Tabelle und Details: Kopfleiste, Decks, Trennlinien, Rahmen
        main_stack.set_visible(True)
        shown = deck_revealer.get_reveal_child()
        base = low(win) - low(paned) + (2 if shown else 0)
        # Höhe der ganzen Details bei der Breite, die sie mit Seitenleiste hätten (die Cue-Listen
        # stehen je nach Breite neben- oder untereinander)
        width = (win.get_width() or 1000) - paned.get_position() - 24

        def needed(limit):                                      # bei höchstens so hohen Cue-Listen
            for panel in deck_panels:
                panel.set_cue_limit(limit)
            return mix_view.editors.measure(Gtk.Orientation.VERTICAL, max(400, width))[1] + 2
        table = low(main_stack)                                 # Suchzeile, Kopf, 3 Zeilen, Statuszeile
        room = height - base
        with_table = room - needed(CUE_LIST_SMALL) >= table
        small, limit = CUE_LIST_SMALL, CUE_LIST_FULL
        details = needed(limit)
        if with_table and room - details < table:               # die größten Listen, die noch passen
            while limit - small > 8:
                middle = (small + limit) // 2
                small, limit = (middle, limit) if room - needed(middle) >= table else (small, middle)
            details = needed(small)
        main_stack.set_visible(with_table)
        sidebar.set_visible(with_table)
        deck_revealer.set_vexpand(not with_table)
        deck_revealer.set_valign(Gtk.Align.END if with_table else Gtk.Align.FILL)
        deck_scroll.set_vexpand(not with_table)
        deck_scroll.set_max_content_height(-1)
        if with_table:                                          # Details ganz, die Tabelle nimmt den Rest
            deck_scroll.set_min_content_height(max(DECK_SMALLEST, details - 2))
        else:                                                   # Details füllen, scrollen bei Bedarf
            deck_scroll.set_min_content_height(DECK_SMALLEST)

    def on_deck_toggled(button):
        if deck_error is not None and button.get_active():
            button.set_active(False)
            show_info("Deck nicht verfügbar",
                      f"{deck_error}\n\nBenötigt: sudo apt install python3-numpy python3-gi-cairo")
            return
        if button.get_active() and deck_error is None:
            fold_filters(True)                      # beim Schließen erst, wenn das Deck weg ist
        fit_details()
        deck_revealer.set_reveal_child(button.get_active())

    deck_toggle.connect("toggled", on_deck_toggled)
    if mix_view is not None:                    # Deck B dazu/weg, Fenstergröße: neu aufteilen
        mix_view.connect("mode-changed", lambda *_a: fit_details())
        refit = {"id": 0}

        def fit_soon():                         # Cues dazu oder weg: einmal, wenn alles aufgebaut ist
            def fit():
                refit["id"] = 0
                if edit_state["on"]:
                    fit_details()
                return GLib.SOURCE_REMOVE
            if edit_state["on"] and not refit["id"]:
                refit["id"] = GLib.idle_add(fit)
        for panel in deck_panels:
            panel.on_rows = fit_soon
        for prop in ("maximized", "fullscreened", "default-height"):
            win.connect(f"notify::{prop}", lambda *_a: GLib.idle_add(
                lambda: (edit_state["on"] and fit_details()) and False))
    deck_revealer.connect("notify::child-revealed",
                          lambda r, _p: None if r.get_child_revealed() else fold_filters(False))

    # Änderungen am Deck speichern; die Tabelle (BPM) kurz danach auffrischen
    table_refresh = {"id": 0}

    def refresh_table():
        table_refresh["id"] = 0
        if browser.context is not None:
            browser.show_item(browser.context, keep_selection=True)
        return GLib.SOURCE_REMOVE

    def on_deck_dirty():
        schedule_save()
        if table_refresh["id"]:
            GLib.source_remove(table_refresh["id"])
        table_refresh["id"] = GLib.timeout_add(1500, refresh_table)

    for d in decks:
        d.connect(on_dirty=on_deck_dirty)

    def set_snap(value):
        """Einrasten für beide Decks an/aus (Taste Q, Kürzel), gespeichert als „deck_snap“."""
        for d in decks:
            d.snap = bool(value)
        settings["deck_snap"] = bool(value)
        schedule_save()
        notify_decks()

    deckcontrols.SNAP["set"] = set_snap

    # Aktionen der Menüs der Kopfleiste (auch als Tastenkürzel, siehe shortcuts.MENU)
    menu_functions = {
        "import_files": import_files, "import_folders": import_folders,
        "take_purchases": take_purchases, "new_track": new_track,
        "sync_rekordbox": lambda: start_sync("rekordbox"), "sync_traktor": start_traktor,
        "sync_itunes": lambda: start_sync("itunes"),
        "sync_mixxx": start_mixxx, "sync_tidal": start_tidal, "sync_navidrome": open_navidrome,
        "sync_network": start_net, "find_missing": find_missing, "read_tags": read_tags,
        "sync_discogs": start_discogs, "discogs_positions": open_positions, "export_usb": open_export,
        "export_m3u": open_playlist_export, "export_itunes": open_itunes_export, "labels": open_labels}
    menu_parts = shortcuts.PARTS

    def run_menu(name):
        """Menüeintrag oder sein Kürzel; ungenutzte Programmteile (firstrun) bleiben ohne Wirkung."""
        part = menu_parts.get(name)
        if part is None or firstrun.used(settings, part):
            menu_functions[name]()

    def edit_selected():
        """Strg+I: das Markierte der gezeigten Tabelle bearbeiten."""
        if main_stack.get_visible_child() is inventory_view:
            inventory_view.edit_selected()
        else:
            browser.edit_selected()

    # Tastenkürzel (gelten nicht in Textfeldern)
    shortcut_manager = shortcuts.ShortcutManager(win, shortcuts.make_actions(
        shortcuts.Active(lambda: decks[active["index"]]), shortcuts.Active(lambda: players[active["index"]]),
        toggle_deck=lambda: deck_toggle.set_active(not deck_toggle.get_active()),
        show_help=lambda: shortcuts.show_help_window(
            win, shortcut_manager, lambda: open_preferences(tab="shortcuts")),
        edit=edit_selected, open_preferences=lambda: open_preferences(), open_labels=lambda: run_menu("labels"),
        load_deck=load_selected,
        switch_deck=lambda: mix_view and mix_view.two and mix_view.set_active(1 - active["index"]),
        minimize=lambda: mix_view and mix_view.set_minimized(not mix_view.minimized),
        two_decks=lambda: mix_view and mix_view.set_two(not mix_view.two),
        zoom=lambda factor: mix_view and mix_view.zoom(factor),
        sync=lambda: mix_view and mix_view.toggle_sync(active["index"]),
        snap=lambda: set_snap(not decks[0].snap),
        keylock=lambda: mix_view is not None and mix_view.strips[active["index"]].keylock.set_active(
            not mix_view.strips[active["index"]].keylock.get_active()),
        deck_at=lambda i: decks[i] if i == 0 or (mix_view is not None and mix_view.two) else None,
        match=lambda: browser.match_button.set_active(not browser.match_button.get_active()),
        menu={name: (lambda n=name: run_menu(n)) for name in shortcuts.MENU}),
        settings, lambda: (schedule_save(), fill_menus()))
    tips.set_key_lookup(lambda name: "  oder  ".join(
        shortcuts.pretty(k) for k in shortcut_manager.keys_of(name)))
    browser.connect("delete-requested", on_delete_requested)
    browser.connect("edit-requested", lambda w, tracks: edit_tracks(tracks, siblings=browser.siblings()))
    browser.connect("track-activated", on_track_activated)

    # „Passend“: Bezug ist das laufende Deck (Regel in matching.Follower); geprüft wird nur,
    # solange „Passend“ an ist. Das Tempo zählt auf 0,1 BPM, damit Pitch-Bewegungen nicht bei
    # jedem Schritt neu filtern.
    match_follow = matching.Follower()
    match_timer = {"id": 0}

    def match_reference():
        count = 2 if (mix_view is not None and mix_view.two) else 1
        states = [(players[i].mode == "playing", players[i].track) for i in range(count)]
        index = match_follow.update(states, active["index"])
        if index is None:
            return None
        player = players[index]
        bpm, key = matching.sounding(player.track, player.rate, player.keylock)
        return matching.Reference(index, player.track, round(bpm, 1), key)

    def match_tick():
        browser.set_match_reference(match_reference())
        return True

    def on_match_toggled(_browser, on):
        if on and not match_timer["id"]:
            match_tick()
            match_timer["id"] = GLib.timeout_add(250, match_tick)
        elif not on and match_timer["id"]:
            GLib.source_remove(match_timer["id"])
            match_timer["id"] = 0
    browser.connect("match-toggled", on_match_toggled)
    for p in players:
        p.connect("error", lambda w, msg: show_info("Wiedergabe nicht möglich", msg))

    def on_player_settings(_w):
        settings["volume"] = player.volume
        settings["muted"] = player.muted
        player_b.set_volume(player.volume)                      # Deck B folgt der Lautstärke von A
        player_b.set_muted(player.muted)
        schedule_save()

    player.connect("settings-changed", on_player_settings)

    # ---- Layout ----
    header = Gtk.HeaderBar()
    header_widgets = []                                         # Bedienbares darin

    # Menüleiste: (Titel, Abschnitte mit (Beschriftung, Aktion)); die Einträge füllt fill_menus
    menus = [
        ("_Datei", [[("Dateien importieren …", "import_files"), ("Ordner importieren …", "import_folders"),
                     ("Import-Ordner übernehmen …", "take_purchases")],
                    [("Neuer Track …", "new_track")],
                    [("Einstellungen …", "preferences")], [("Beenden", "quit")]]),
        ("_Abgleich", [[("Mit Rekordbox abgleichen …", "sync_rekordbox"),
                        ("Mit Traktor abgleichen …", "sync_traktor"),
                        ("Mit iTunes abgleichen …", "sync_itunes"),
                        ("Mit Mixxx abgleichen …", "sync_mixxx"),
                        ("Mit Tidal abgleichen …", "sync_tidal"),
                        ("Mit Navidrome abgleichen …", "sync_navidrome"),
                        ("Discogs-Sammlung übernehmen …", "sync_discogs"),
                        ("Titelpositionen von Discogs holen …", "discogs_positions")],
                       [("Im Netzwerk abgleichen …", "sync_network")],
                       [("Datei-Tags neu einlesen …", "read_tags"),
                        ("Fehlende Dateien suchen …", "find_missing")]]),
        ("_Export", [[("USB-Stick (Pioneer) …", "export_usb"), ("Playlists (M3U) …", "export_m3u"),
                      ("Playlists (iTunes-XML, für Mixxx) …", "export_itunes")],
                     [("Etiketten drucken …", "labels")]]),
        ("_Hilfe", [[("Tastenkürzel …", "help"), ("Einrichtungs-Assistent …", "setup")]])]
    menu_extra = {"preferences": lambda: open_preferences(), "quit": lambda: win.close(),
                  "help": lambda: shortcut_manager.actions["help"](None), "setup": lambda: open_setup()}
    menu_actions = Gio.SimpleActionGroup()
    menu_models = []
    menu_bar_model = Gio.Menu()
    for title, sections in menus:
        model = Gio.Menu()
        menu_models.append((model, sections))
        menu_bar_model.append_submenu(title, model)
        for _text, name in (entry for section in sections for entry in section):
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", lambda _a, _p, n=name: menu_extra[n]() if n in menu_extra else run_menu(n))
            menu_actions.add_action(action)
    win.insert_action_group("menu", menu_actions)

    def fill_menus():
        """Einträge mit ihren aktuellen Tastenkürzeln, ohne ungenutzte Programmteile (firstrun)."""
        for model, sections in menu_models:
            model.remove_all()
            for section in sections:
                part = Gio.Menu()
                for text, name in section:
                    if menu_parts.get(name) is not None and not firstrun.used(settings, menu_parts[name]):
                        continue
                    item = Gio.MenuItem.new(text, f"menu.{name}")
                    keys = shortcut_manager.keys_of(name) if name not in ("quit", "setup") else []
                    if keys:
                        item.set_attribute_value("accel", GLib.Variant.new_string(keys[0]))
                    part.append_item(item)
                if part.get_n_items():
                    model.append_section(None, part)

    fill_menus()
    menu_bar = Gtk.PopoverMenuBar.new_from_model(menu_bar_model)
    header.pack_start(menu_bar)
    header_widgets.append(menu_bar)
    win.set_titlebar(header)

    sidebar = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
    sidebar.append(Gtk.ScrolledWindow(child=sl, vexpand=True))
    sidebar_done = Gtk.Button(label="Fertig", visible=False, margin_top=6, margin_bottom=6, margin_start=6, margin_end=6,
                              tooltip_text="Auswahl beenden: Einträge ohne Häkchen sind ausgeblendet (Esc)",
                              css_classes=["suggested-action"])
    sidebar_done.connect("clicked", lambda _b: sl.set_editing(False))
    sl.connect("editing-changed", lambda _sl: sidebar_done.set_visible(sl.editing))
    sidebar.append(sidebar_done)
    # Das Deck sitzt unter der Tabelle (so breit wie sie), die Seitenleiste behält ihre volle Höhe
    browser.set_vexpand(True)
    right = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
    main_stack = Gtk.Stack(vexpand=True, transition_type=Gtk.StackTransitionType.NONE)
    main_stack.add_child(browser)
    main_stack.add_child(inventory_view)
    right.append(main_stack)
    for key in ("collection_list", "collection_shared"):          # vom früheren Stapel
        settings.pop(key, None)
    refresh_inventory()                                         # Standort-Menüs
    right.append(deck_revealer)
    paned = Gtk.Paned(start_child=sidebar, end_child=right)
    paned.set_position(as_int(settings.get("sidebar_width"), 240))
    paned.set_resize_start_child(False)
    paned.set_shrink_start_child(False)
    paned.set_vexpand(True)
    paned.add_css_class("b2b-main")                             # Trennlinie (dnd.CSS)
    browser.set_position(as_int(settings.get("browser_height"), 200))   # Höhe der Filtertabellen
    browser.set_filters_visible(settings.get("browser_filters", True))  # ein- oder ausgeklappt
    browser.apply_table_state(settings.get("table"))                    # Spaltenbreiten, Sortierung

    def on_table_changed(_w):
        settings["table"] = browser.table_state()                       # gleich sichern, nicht erst beim Schließen
        settings["browser_filters"] = filters_setting()
        schedule_save()

    browser.connect("table-changed", on_table_changed)

    root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
    root.append(analysis_bar)
    root.append(paned)
    root.append(Gtk.Separator(css_classes=["b2b-line"]))
    root.append(bottom_bar)

    def on_block(on):
        """Während einer Arbeit im Hintergrund: Menüs, Details und Importieren per Drop aus; Decks und
        Fensterknöpfe bleiben bedienbar."""
        details = mix_view.detail_buttons if mix_view is not None else [deck_toggle]
        for widget in [*header_widgets, *details]:
            widget.set_can_target(not on)
            widget.set_can_focus(not on)
        for name in menu_actions.list_actions():
            menu_actions.lookup_action(name).set_enabled(not on or name == "quit")
        shortcut_manager.set_only(shortcuts.PLAYING if on else None)
        drop_files.set_propagation_phase(Gtk.PropagationPhase.NONE if on else Gtk.PropagationPhase.BUBBLE)

    win.set_child(busy.install(win, root, paned, on_block))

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

        GLib.idle_add(later, priority=GLib.PRIORITY_DEFAULT)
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

    # Speicherbereinigung so, dass sie den Ton nicht unterbricht (siehe smooth)
    # Als timeout_add, nicht idle_add: Das liegt unter dem Zeichnen und kam nie dran, wenn ein Bild länger dauert als
    # der Bildschirm bis zum nächsten (Zeichnen ohne Grafikkarte)
    GLib.timeout_add(100, lambda: smooth.setup() and False)
    GLib.timeout_add_seconds(20, lambda: smooth.tidy(any(p.mode == "playing" for p in players)) or True)
    GLib.timeout_add(50, select_first)                            # erst nach dem ersten Zeichnen
    if firstrun.should_run(settings, len(library)) and not smoketest.requested(sys.argv):
        GLib.timeout_add(400, lambda: open_setup() and False)    # erster Start: Einrichtung
    mixxx_mode = syncdialog.auto_mode(settings, "mixxx")
    if mixxx_mode != "off":
        GLib.timeout_add(500, lambda: auto_mixxx(window=mixxx_mode == "ask"))                       # nach dem ersten Zeichnen
    if settings.get(na.AUTO_SETTING, "off") != "off" and firstrun.used(settings, "navidrome") and na.configured(settings):
        GLib.timeout_add(1000, auto_navidrome)
    GLib.timeout_add(300, lambda: tell_itunes() and False)
    GLib.timeout_add(200, notice_sources)                          # Quellen mit Widersprüchen?
    waiting = ["rekordbox", "traktor", "itunes"]                # neuere rekordbox.xml, collection.nml, iTunes-Mediathek?

    def check_next():
        """Eins nach dem anderen, sonst rechnete der zweite Abgleich mit dem Stand vor dem ersten."""
        windows = (syncdialog.SyncWindow, mixxxdialog.MixxxWindow, firstrun.SetupWindow)
        if not busy.running() and not any(isinstance(w, windows) and w.get_visible() for w in Gtk.Window.list_toplevels()):
            check_xml(waiting.pop(0))
        return bool(waiting)
    GLib.timeout_add(700, check_next)
    schedule_file_check(800)                                    # „Abgleich → Dateien → Datei fehlt“
    if settings.get(purchases.AUTO_SETTING) and firstrun.used(settings, "purchases"):
        GLib.timeout_add(1500, lambda: take_purchases(ask=False))

def on_startup(_app):
    """Einmal je Programm (nicht, wenn nur das laufende nach vorn geholt wird)."""
    display = Gdk.Display.get_default()
    crash = crashlog.start(os.path.dirname(DATA_FILE), " · ".join((
        f"GTK {Gtk.get_major_version()}.{Gtk.get_minor_version()}.{Gtk.get_micro_version()}",
        "PyGObject " + ".".join(map(str, gi.version_info[:3])), type(display).__name__ if display else "keine Anzeige",
        *(f"{name}={os.environ[name]}" for name in ("XDG_CURRENT_DESKTOP", "GSK_RENDERER", "GTK_IM_MODULE", "GTK_A11Y")
          if os.environ.get(name)))))
    if crash:
        print("Back2Back ist beim letzten Mal abgestürzt oder hängen geblieben. Mitschrift:", crash, file=sys.stderr, flush=True)
    crashlog.alive()
    GLib.timeout_add_seconds(2, lambda: crashlog.alive() or True)


app = Gtk.Application(application_id=APP_ID)
app.connect("startup", on_startup)
app.connect("activate", on_activate)
if smoketest.requested(sys.argv):                               # Selbsttest des gebauten Programms
    smoke = smoketest.SmokeTest(sys.argv)
    smoke.install(app)
    sys.exit(smoke.finish(app.run([sys.argv[0]])))
app.run()