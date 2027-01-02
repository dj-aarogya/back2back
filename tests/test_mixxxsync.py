"""Abgleich mit Mixxx: die Schritte nach der Vorschau gegen eine kleine Datenbank."""
import os
import sqlite3
import tempfile
import unittest

import m3uexport
import mixxxdb
import mixxxsync
import traktorsync
from models import Cue, Track

OPTIONS = {"fields": {"tempo", "key", "rating", "color", "cues"}, "prefer": "ours", "create": True, "import": "none",
           "playlists_export": True, "playlists_import": True}
TABLES = """
CREATE TABLE settings (name TEXT, value TEXT);
INSERT INTO settings VALUES ('mixxx.schema.version', '39');
CREATE TABLE track_locations (id INTEGER PRIMARY KEY, location TEXT, filename TEXT, directory TEXT, filesize INTEGER,
    fs_deleted INTEGER, needs_verification INTEGER);
CREATE TABLE library (id INTEGER PRIMARY KEY, artist TEXT, title TEXT, album TEXT, album_artist TEXT, year TEXT, genre TEXT,
    tracknumber TEXT, location INTEGER, comment TEXT, duration REAL, bitrate INTEGER, samplerate INTEGER, channels INTEGER,
    filetype TEXT, datetime_added TEXT, mixxx_deleted INTEGER, played INTEGER, timesplayed INTEGER, rating INTEGER, bpm REAL,
    header_parsed INTEGER, source_synchronized_ms INTEGER, bpm_lock INTEGER, cuepoint INTEGER, key TEXT, key_id INTEGER,
    color INTEGER, beats BLOB, beats_version TEXT, beats_sub_version TEXT, keys BLOB, keys_version TEXT,
    keys_sub_version TEXT);
CREATE TABLE cues (id INTEGER PRIMARY KEY, track_id INTEGER, type INTEGER, position REAL, length REAL, hotcue INTEGER,
    label TEXT, color INTEGER);
CREATE TABLE Playlists (id INTEGER PRIMARY KEY, name TEXT, position INTEGER, hidden INTEGER, date_created TEXT,
    date_modified TEXT, locked INTEGER);
CREATE TABLE PlaylistTracks (id INTEGER PRIMARY KEY, playlist_id INTEGER, track_id INTEGER, position INTEGER,
    pl_datetime_added TEXT);
CREATE TABLE crates (id INTEGER PRIMARY KEY, name TEXT, locked INTEGER);
CREATE TABLE crate_tracks (crate_id INTEGER, track_id INTEGER);
"""


def make_db(path, known=()):
    """Leere Mixxx-Datenbank; known: [(Pfad, Bewertung)] schon vorhandener Tracks."""
    db = sqlite3.connect(path)
    db.executescript(TABLES)
    for i, (location, rating) in enumerate(known, 1):
        db.execute("INSERT INTO track_locations (id, location, fs_deleted) VALUES (?, ?, 0)", (i, location))
        db.execute("INSERT INTO library (id, title, location, rating, samplerate, mixxx_deleted) VALUES (?, 'x', ?, ?, 44100, 0)",
                   (i, i, rating))
    db.commit()
    db.close()


class MixxxSteps(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db = os.path.join(folder.name, "mixxxdb.sqlite")
        self.library = {}
        for i in (1, 2, 3):
            path = os.path.join(folder.name, f"{i}.mp3")
            open(path, "w").close()
            self.library[i] = Track(i, title=f"T{i}", path=path, bpm=120.0, grid={"bpm": 120.0, "offset": 0.1},
                                    cues=[Cue("cue", 0, 1.0)])
        make_db(self.db, [(self.library[1].path, 4)])
        self.lists = [(("Abend",), [1, 2], False)]
        self.info = mixxxdb.audio_info
        self.addCleanup(setattr, mixxxdb, "audio_info", self.info)
        mixxxdb.audio_info = lambda _path: {"duration": 9, "bitrate": 320, "rate": 44100, "channels": 2}

    def plan(self, base):
        return mixxxsync.plan(self.library, self.lists, mixxxdb.read(self.db), base, OPTIONS)

    def test_steps(self):
        base = mixxxsync.load_base("", self.db)
        plan = self.plan(base)
        shares = []
        infos = mixxxsync.read_files(plan, progress=lambda _text, share: shares.append(share))
        self.assertEqual(sorted(infos), sorted(self.library[i].path for i in (2, 3)))
        self.assertEqual(shares, [0.0, 0.5])
        job = mixxxsync.prepare(plan, OPTIONS, None)
        self.assertEqual(self.library[1].rating, 4)
        self.library[2].cues[0].start = 5.0                 # im Deck verschoben, während geschrieben wird
        mixxxsync.write(job, base, infos)
        report, base = mixxxsync.finish(job, base, None, lambda _nodes: None)
        base = mixxxsync.finish_playlists(base, self.lists, self.library, report["present"])
        self.assertEqual((report["created"], report["pull"], report["playlists"]), (2, 1, 1))
        there = {t.title: t for t in mixxxdb.read(self.db).tracks.values()}
        self.assertEqual(there["T2"].cues[0].start, 1.0)
        again = self.plan(base)                             # nur die spätere Änderung geht noch hinüber
        self.assertEqual([(a.track.id, a.field, a.action) for a in again.actions], [(2, "cues", mixxxsync.PUSH)])
        self.assertFalse(again.to_mixxx or again.pl_push or again.pl_pull or again.pl_create)

    def sync(self, base, **changed):
        """Ein ganzer Abgleich; gibt (Plan, neuer Stand) zurück."""
        opts = {**OPTIONS, **changed}
        plan = mixxxsync.plan(self.library, self.lists, mixxxdb.read(self.db), base, opts)
        job = mixxxsync.prepare(plan, opts, None)
        mixxxsync.write(job, base, mixxxsync.read_files(plan))
        report, new = mixxxsync.finish(job, base, lambda *_a: None, lambda _nodes: None)
        return plan, mixxxsync.finish_playlists(new, self.lists, self.library, report["present"])

    def test_one_direction(self):
        """Was wegen einer ausgeschalteten Richtung liegen bleibt, geht nicht verloren und gilt nicht als Konflikt."""
        _plan, base = self.sync(mixxxsync.load_base("", self.db))
        self.library[1].rating = 2                          # hier geändert
        with sqlite3.connect(self.db) as con:               # dort geändert
            con.execute("UPDATE library SET rating = 5 WHERE title = 'T2'")
        plan, base = self.sync(base, data_push=False)
        self.assertEqual([(a.track.id, a.action) for a in plan.held], [(1, mixxxsync.PUSH)])
        self.assertEqual((self.library[1].rating, self.library[2].rating), (2, 5))
        there = {t.title: t.rating for t in mixxxdb.read(self.db).tracks.values()}
        self.assertEqual(sorted(there.values()), [0, 4, 5], there)
        plan, base = self.sync(base, data_pull=False)       # beim nächsten Mal wieder mit
        self.assertEqual([(a.track.id, a.action, a.conflict) for a in plan.actions], [(1, mixxxsync.PUSH, False)])
        self.assertEqual(sorted(t.rating for t in mixxxdb.read(self.db).tracks.values()), [0, 2, 5])
        self.assertFalse(self.sync(base)[0].has_changes())

    def test_nothing_sent(self):
        """Nur holen beim ersten Abgleich: Später gilt das eigene weiter als noch nicht verglichen."""
        base = mixxxsync.load_base("", self.db)
        plan, base = self.sync(base, data_push=False, create=False, playlists=False)
        self.assertEqual({a.field for a in plan.held}, {"tempo", "cues"})
        self.assertEqual(set(base["tracks"][self.library[1].uid]) & {"tempo", "cues"}, set())
        again = self.plan(base)
        self.assertEqual({(a.field, a.action) for a in again.actions}, {("tempo", "push"), ("cues", "push")})

    def test_cancelled(self):
        plan = self.plan(mixxxsync.load_base("", self.db))
        self.assertIsNone(mixxxsync.read_files(plan, cancelled=lambda: True))
        self.assertEqual(self.library[1].rating, 0)

    def test_failed_write(self):
        base = mixxxsync.load_base("", self.db)
        plan = self.plan(base)
        job = mixxxsync.prepare(plan, OPTIONS, None)
        with self.assertRaises(KeyError):                   # Angaben zu einer Datei fehlen
            mixxxsync.write(job, base, {self.library[2].path: mixxxdb.audio_info("")})
        self.assertEqual(len(mixxxdb.read(self.db).tracks), 1)

    @unittest.skipIf(os.sep == "\\", "„\\“ trennt unter Windows Ordner")
    def test_backslash_in_name(self):
        """„\\“ im Ordnernamen bleibt; ein Eintrag mit „/“ aus früheren Versionen wird berichtigt."""
        folder = os.path.join(os.path.dirname(self.db), "AC\\DC")
        os.mkdir(folder)
        for i, track in self.library.items():
            track.path = os.path.join(folder, f"{i}.mp3")
            open(track.path, "w").close()
        os.remove(self.db)
        make_db(self.db, [(self.library[1].path.replace("\\", "/"), 0)])
        base = mixxxsync.load_base("", self.db)
        plan = self.plan(base)
        self.assertEqual(len(plan.to_mixxx), 3)
        job = mixxxsync.prepare(plan, OPTIONS, None)
        mixxxsync.write(job, base, mixxxsync.read_files(plan))
        there = mixxxdb.read(self.db).tracks
        self.assertEqual({t.location for t in there.values()}, {t.path for t in self.library.values()})
        self.assertEqual(there[1].location, self.library[1].path)       # derselbe Eintrag wie vorher
        self.assertFalse(self.plan(base).to_mixxx)

    @unittest.skipIf(os.sep == "\\", "„\\“ trennt unter Windows Ordner")
    def test_backslash_other_exports(self):
        self.assertEqual(m3uexport.make_path_mapper("/m")("/m/AC\\DC/1.mp3"), "AC\\DC/1.mp3")
        self.assertEqual(m3uexport.make_path_mapper("/m", "replace", "/m", "/n")("/m/AC\\DC/1.mp3"), "/n/AC\\DC/1.mp3")
        self.assertEqual(traktorsync.location_of("/Users/x/AC\\DC/1.mp3")[1:], ("/:Users/:x/:AC\\DC/:", "1.mp3"))
        self.assertEqual(traktorsync.location_of("C:\\Musik\\1.mp3"), ("C:", "/:Musik/:", "1.mp3"))


if __name__ == "__main__":
    unittest.main()
