"""Bedient das echte Programm (Szenarien in scenarios.py), je Test ein eigener Prozess mit eigenem Datenordner.

Braucht eine Anzeige, ohne Bildschirm: xvfb-run -a python3 -m unittest"""
import json
import math
import os
import struct
import plistlib
import shutil
import subprocess
import sys
import tempfile
import unittest
import wave
from xml.sax.saxutils import quoteattr

import cairo
import numpy as np

import fieldsources
from tests.test_mixxxsync import make_db

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RATE = 44100


def tone(path, hertz, seconds=20):
    period = [int(9000 * math.sin(2 * math.pi * hertz * i / RATE)) for i in range(RATE // 10)]
    with wave.open(path, "wb") as file:
        file.setnchannels(1)
        file.setsampwidth(2)
        file.setframerate(RATE)
        file.writeframes(struct.pack(f"<{len(period)}h", *period) * (seconds * 10))


def clicks(path, bpm, offset, seconds=20):
    """Kurze Bassdrums im Takt, die erste nach `offset` Sekunden."""
    t = np.arange(seconds * RATE) / RATE
    since = np.where(t < offset, 9.0, (t - offset) % (60.0 / bpm))
    sound = 0.8 * np.sin(2 * np.pi * 60 * since) * np.exp(-since * 25) + 0.3 * np.random.default_rng(1).normal(
        size=len(t)) * np.exp(-since * 200)
    with wave.open(path, "wb") as file:
        file.setparams((1, 2, RATE, 0, "NONE", ""))
        file.writeframes((np.clip(sound, -1, 1) * 30000).astype("<i2").tobytes())


def rekordbox(paths):
    tracks = "".join(
        f'<TRACK TrackID="{i}" Name="Track {i}" Artist="Artist {i}" Genre="Techno" TotalTime="20" Rating="153" '
        f'AverageBpm="120.00" Location={quoteattr("file://localhost" + path)}/>' for i, path in enumerate(paths, 1))
    return ('<?xml version="1.0"?><DJ_PLAYLISTS Version="1.0.0"><COLLECTION Entries="3">' + tracks +
            '</COLLECTION><PLAYLISTS><NODE Type="0" Name="ROOT" Count="1"><NODE Name="Abend" Type="1" KeyType="0" '
            'Entries="1"><TRACK Key="1"/></NODE></NODE></PLAYLISTS></DJ_PLAYLISTS>')


def traktor(paths, ratings):
    entries = "".join(
        f'<ENTRY TITLE="Track {i}" ARTIST="Artist {i}"><LOCATION DIR={quoteattr(os.path.dirname(path).replace("/", "/:") + "/:")} '
        f'FILE={quoteattr(os.path.basename(path))} VOLUME="" VOLUMEID=""/><INFO PLAYTIME="20" RANKING="{rating}"/></ENTRY>'
        for i, (path, rating) in enumerate(zip(paths, ratings), 1))
    return ('<?xml version="1.0" encoding="UTF-8" standalone="no" ?><NML VERSION="19"><HEAD COMPANY="x" PROGRAM="Traktor"/>'
            f'<COLLECTION ENTRIES="{len(paths)}">{entries}</COLLECTION></NML>')


@unittest.skipUnless(sys.platform == "linux" and (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")),
                     "braucht eine Anzeige (xvfb-run -a …)")
class Scenarios(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.folder = folder.name
        self.paths = [self.path(f"ton{i}.wav") for i in (1, 2, 3)]
        for i, path in enumerate(self.paths[:2]):                   # die dritte Datei fehlt
            tone(path, 440 + 220 * i)

    def path(self, name):
        return os.path.join(self.folder, name)

    def write(self, name, text):
        os.makedirs(os.path.dirname(self.path(name)), exist_ok=True)
        with open(self.path(name), "w", encoding="utf-8") as file:
            file.write(text)

    def play(self, scenario, primary=None, **settings):
        """Szenario im eigenen Prozess. primary: {Attribut: Hauptquelle}, sonst überall die Mediathek."""
        sources = fieldsources.dump({**{f: "ours" for f in fieldsources.ALL_FIELDS}, **(primary or {})}, {})
        tracks = [{"id": i, "uid": f"u{i}", "path": path, "artist": f"Artist {i}", "title": f"Track {i}",
                   "album": f"Album {i}", "duration": 20, "bpm": 120, "rating": 5 if i == 2 else 0,
                   "date_added": "2020-01-01", "grid": {"bpm": 120.0, "offset": 0.1},
                   "copies": [{"format": "file"}, {"format": "vinyl", "catalog_number": "" if i == 1 else f"C{i}"}]}
                  for i, path in enumerate(self.paths, 1)]
        self.write("data/back2back/library.json", json.dumps({"tracks": tracks, "playlists": [], "settings": {
            "setup_done": True, "rekordbox_auto": "off", "deck_autoplay": "always", **sources, **settings}}))
        os.makedirs(self.path("run"), mode=0o700)
        env = dict(os.environ, HOME=self.folder, XDG_DATA_HOME=self.path("data"), XDG_CONFIG_HOME=self.path("config"),
                   XDG_CACHE_HOME=self.path("cache"), GSK_RENDERER="cairo", GTK_A11Y="none",
                   GSETTINGS_BACKEND="memory")
        done = subprocess.run([sys.executable, "-m", "tests.appdriver", scenario, self.folder], cwd=ROOT, env=env,
                              capture_output=True, text=True, timeout=120)
        self.assertEqual(done.returncode, 0, done.stderr[-3000:])
        self.assertIn("Szenario fertig", done.stdout)

    def test_grid_page(self):
        clicks(self.path("neu.wav"), 120, 0.350)                    # dieselbe Musik, 250 ms später
        shutil.copy(self.paths[0], self.path("gleich.wav"))
        self.play("grid_page")

    def test_step_through_tracks(self):
        self.play("step_through_tracks")

    def test_cue_lists_grow(self):
        self.play("cue_lists_grow")

    def test_sources_page(self):
        self.play("sources_page")

    def test_settings_file(self):
        self.play("settings_file", navidrome_url="https://a", navidrome_auth={"salt": "s", "token": "geheim"},
                  discogs_token="geheim")

    def test_setup_assistant(self):
        self.play("setup_assistant", hidden_sources=["cd"], default_format="cd", traktor_auto="auto")

    def test_edit_cues(self):
        self.play("edit_cues")

    def test_deck_settings_wait(self):
        self.play("deck_settings_wait")

    def test_cue_before_start(self):
        self.play("cue_before_start")

    def test_downbeat_here(self):
        self.play("downbeat_here")

    def test_grid_page_keys(self):
        self.play("grid_page_keys")

    def test_empty_deck(self):
        self.play("empty_deck")

    def test_itunes_export(self):
        self.play("itunes_export", itunes_export_error="Laufwerk fehlt")

    def test_column_menus(self):
        self.play("column_menus")

    def test_tempo_popover_keeps_shortcuts(self):
        self.play("tempo_popover_keeps_shortcuts")

    def test_bpm_buttons_keep_shortcuts(self):
        self.play("bpm_buttons_keep_shortcuts")

    def test_slow_drawing(self):
        self.play("slow_drawing")

    def test_cue_while_playing(self):
        self.play("cue_while_playing")

    def test_edit_is_saved(self):
        self.play("edit_is_saved")

    def test_background_analysis(self):
        self.paths += [self.path("ton4.wav"), self.path("ton5.wav")]
        for path in self.paths[3:]:
            clicks(path, 120, 0.1)
        self.play("background_analysis")

    def test_undo_analysis(self):
        for path in self.paths[:2]:
            clicks(path, 126, 0.2)
        self.play("undo_analysis")

    def test_found_file_differs(self):
        os.makedirs(self.path("woanders"))
        tone(self.path("woanders/ton3.wav"), 500, seconds=12)
        self.play("found_file_differs")

    def test_file_moved_by_hand(self):
        self.play("file_moved_by_hand")

    def test_auto_mixxx(self):
        make_db(self.path("mixxxdb.sqlite"), [(self.paths[0], 4)])
        self.play("auto_mixxx", mixxx_autosync=True, mixxx_db=self.path("mixxxdb.sqlite"))

    def test_auto_mixxx_window(self):
        make_db(self.path("mixxxdb.sqlite"), [(self.paths[0], 4)])
        self.play("auto_mixxx_window", mixxx_autosync="ask", mixxx_db=self.path("mixxxdb.sqlite"))

    def test_unused_parts(self):
        make_db(self.path("mixxxdb.sqlite"), [(self.paths[0], 4)])
        self.play("unused_parts", mixxx_autosync=True, mixxx_db=self.path("mixxxdb.sqlite"),
                  used_parts=["traktor", "purchases"])

    def test_mixxx_store_choice(self):
        make_db(self.path("mixxxdb.sqlite"))
        self.play("mixxx_store_choice", mixxx_db=self.path("mixxxdb.sqlite"))

    def test_sync_rekordbox(self):
        self.write("rekordbox.xml", rekordbox(self.paths))
        self.play("sync_rekordbox")

    def test_sync_kept_values(self):
        self.write("rekordbox.xml", rekordbox(self.paths))
        self.play("sync_kept_values", {"rating": "rekordbox"})

    def test_close_while_calculating(self):
        self.write("rekordbox.xml", rekordbox(self.paths))
        self.play("close_while_calculating")

    def test_broken_file(self):
        self.write("kaputt.xml", "<nix")
        self.play("broken_file")

    def test_sync_discogs(self):
        self.write("discogs.csv", "Catalog#,Artist,Title,Label,Format,Rating,Released,release_id,CollectionFolder,"
                   'Date Added\nNT001,Artist 1,Album 1,Nachttakt,"12"" EP",,2003,101,Kiste,2020-01-01 10:00:00\n')
        self.play("sync_discogs")

    def test_table_columns(self):
        self.play("table_columns", table={"order": ["position", "title", "cover", "artist"], "hidden": ["artist"],
                                          "widths": {"title": 111}, "expand": [],
                                          "sorts": [{"column": "bpm", "descending": True}]})

    def test_import_folder(self):
        for number, name in enumerate(("Vinyl/platte.wav", "Beatport/kauf.wav", "Neu/lose.wav", "Alt/nicht.wav")):
            os.makedirs(os.path.dirname(self.path(f"rein/{name}")))
            tone(self.path(f"rein/{name}"), 300 + 50 * number, seconds=1)
        self.play("import_folder", import_folder=self.path("rein"), import_rules={"alt": "ignore"},
                  library_folder=self.path("basis"), copy_on_import=True, import_cleanup=True)

    def test_discogs_positions(self):
        self.play("discogs_positions")

    def test_discogs_link(self):
        self.play("discogs_link")

    def test_inventory_keeps_rows(self):
        self.play("inventory_keeps_rows")

    def test_cover_for_several(self):
        self.play("cover_for_several")

    def test_edit_mixed_comment(self):
        self.play("edit_mixed_comment")

    def test_edit_copies(self):
        self.play("edit_copies")

    def test_number_edit_is_light(self):
        self.play("number_edit_is_light")

    def test_cover_to_folder(self):
        self.play("cover_to_folder")

    def test_enter_positions(self):
        self.play("enter_positions")

    def test_mixxx_settings(self):
        self.play("mixxx_settings")

    def test_expert_settings(self):
        self.play("expert_settings")

    def test_group_lists(self):
        self.play("group_lists")

    def test_sidebar_aligned(self):
        self.play("sidebar_aligned")

    def test_take_over_playlists(self):
        self.play("take_over_playlists")

    def test_hide_lists(self):
        self.play("hide_lists")

    def test_labels_ask_first(self):
        self.play("labels_ask_first")

    def test_settings_apply(self):
        self.play("settings_apply")

    def test_traktor_settings(self):
        self.play("traktor_settings")

    def test_sync_traktor_both_ways(self):
        self.write("collection.nml", traktor(self.paths[:2], (204, 0)))
        self.play("sync_traktor_both_ways")

    def test_sync_tidal(self):
        self.play("sync_tidal")

    def test_sync_navidrome(self):
        self.play("sync_navidrome", navidrome_url="http://127.0.0.1:9", navidrome_user="ich",
                  navidrome_auth={"salt": "a", "token": "b"})

    def test_sync_network(self):
        self.play("sync_network", net_folder=self.path("netz"), net_audio_sync=False)

    def test_sync_network_orphans(self):
        self.play("sync_network_orphans", net_folder=self.path("netz"), library_folder=self.folder)

    def test_sync_from_settings(self):
        self.play("sync_from_settings")

    def test_sync_network_list(self):
        os.makedirs(self.path("netz"))
        self.play("sync_network_list", net_folder=self.path("netz"), library_folder=self.folder)

    def test_sync_network_slow(self):
        os.makedirs(self.path("netz"))
        self.play("sync_network_slow", net_folder=self.path("netz"), library_folder=self.folder)

    def test_sync_network_not_mounted(self):
        os.makedirs(self.path("netz"))
        self.play("sync_network_not_mounted", net_folder=self.path("netz"), net_audio="Music", library_folder=self.folder)

    def test_sync_itunes_unclear(self):
        entries = [{"Track ID": 10 + i, "Persistent ID": f"P{i}", "Name": "Track 1", "Artist": "Artist 1",
                    "Album": album, "Total Time": 20000, "Genre": "Dub", "Location": f"file:///Users/x/{album}/{i}.mp3"}
                   for i, album in enumerate(("Best of", "Sampler"), 1)]
        with open(self.path("itunes.xml"), "wb") as file:
            plistlib.dump({"Tracks": {str(e["Track ID"]): e for e in entries}, "Playlists": [
                {"Name": "Abend", "Playlist Persistent ID": "L1", "Playlist Items": [{"Track ID": 12}]}]}, file)
        self.play("sync_itunes_unclear")

    def test_read_tags(self):
        self.play("read_tags", {"title": fieldsources.FILE_TAGS})

    def test_menus(self):
        self.play("menus")

    def test_auto_traktor_both(self):
        self.write("collection.nml", traktor(self.paths[:2], (204, 0)))
        make_db(self.path("mixxxdb.sqlite"), [(self.paths[0], 0)])
        path = self.path("collection.nml")
        self.play("auto_traktor_both", traktor_nml=path, traktor_nml_mtime=os.path.getmtime(path) + 100, traktor_both=True,
                  traktor_auto="auto", mixxx_autosync=True, mixxx_db=self.path("mixxxdb.sqlite"))

    def test_traktor_direction(self):
        self.write("collection.nml", traktor(self.paths[:2], (204, 0)))
        self.play("traktor_direction", traktor_nml=self.path("collection.nml"))

    def test_cover_views(self):
        cover = cairo.ImageSurface(cairo.FORMAT_RGB24, 300, 300)
        cover.write_to_png(self.path("cover.png"))
        self.play("cover_views")

    def test_cover_store(self):
        for name, colour in (("rot.png", (1, 0, 0)), ("blau.png", (0, 0, 1))):
            image = cairo.ImageSurface(cairo.FORMAT_RGB24, 60, 60)
            context = cairo.Context(image)
            context.set_source_rgb(*colour)
            context.paint()
            image.write_to_png(self.path(name))
        self.play("cover_store")

    def test_sync_over_tempo_change(self):
        self.play("sync_over_tempo_change")

    def test_decks(self):
        self.play("decks")


if __name__ == "__main__":
    unittest.main()
