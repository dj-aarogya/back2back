"""Netzwerk-Abgleich: ein Hauptgerät mit Basis-Pfad, ein zweites ohne eigene Audiodateien."""
import errno
import os
import shutil
import tempfile
import unicodedata
import unittest
from unittest import mock

import importer
import netsync
from models import Track


class TwoDevices(unittest.TestCase):
    def setUp(self):
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.folder = os.path.join(holder.name, "netz")
        self.audio = os.path.join(self.folder, "Musik")
        os.makedirs(self.audio)

    def put(self, *names):
        for name in names:
            path = os.path.join(self.audio, *name.split("/"))
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as file:
                file.write(name)

    def state(self, *names):
        records = {name: {"loc": {"rel": name}} for name in names}
        netsync.write_json(os.path.join(self.folder, netsync.STATE_FILE), {"tracks": records, "device": "A"})
        return records

    def orphans(self, records):
        found = netsync.find_orphans(records, self.audio, self.folder, importer.AUDIO_SUFFIXES)
        return [os.path.relpath(path, self.audio).replace(os.sep, "/") for path, _size in found]

    def move(self, *names):
        return netsync.move_orphans([os.path.join(self.audio, *n.split("/")) for n in names], self.folder, self.audio,
                                    "A", importer.AUDIO_SUFFIXES)

    def test_own_settings_stay(self):
        """Ein Gerät ohne Basis-Pfad schaltet das Kopieren beim Import nirgends ab (auch nicht über alte Stände)."""
        remote = {"tracks": {}, "playlists": [], "settings": {"copy_on_import": False, "reorganize": False}}
        local = netsync.local_state({}, [], {"copy_on_import": True, "reorganize": True}, "/basis")
        plan = netsync.plan(local, remote, {"settings": {"copy_on_import": True, "reorganize": True}})
        self.assertEqual(plan.settings_pull, {"reorganize": False})

    def test_plays_from_network(self):
        track = Track(1, uid="u")
        netsync.apply_record(track, {"loc": {"rel": "A/eins.mp3"}}, "", self.audio)
        self.assertEqual(track.path, os.path.join(self.audio, "A", "eins.mp3"))

    def test_audio_folder(self):
        """Ein Name ohne Pfad ist ein Unterordner im Austauschordner, nicht einer im Startordner des Programms."""
        for value, folder in ((None, "Musik"), ("", "Musik"), ("Music", "Music"), (self.audio, self.audio)):
            self.assertEqual(netsync.audio_folder({"net_folder": self.folder, "net_audio": value}),
                             os.path.join(self.folder, folder))

    def test_names_for_shares(self):
        """Zeichen, die Windows-Freigaben ablehnen: dort ein ähnlicher Name, überall sonst der echte."""
        rel = 'A: B/Wo? "Da" Vol./x | y.mp3'
        base = os.path.join(os.path.dirname(self.folder), "basis")
        source = os.path.join(base, *rel.split("/"))
        os.makedirs(os.path.dirname(source))
        for path in (source, os.path.join(os.path.dirname(source), "cover.png")):
            with open(path, "w", encoding="utf-8") as file:
                file.write("x")
        records = {"u": {"loc": {"rel": rel}}}
        jobs = netsync.audio_plan(records, base, self.audio)
        self.assertEqual([j.upload for j in jobs], [True, True])
        for job in jobs:
            self.assertFalse(set(':"|?*<>\\') & set(os.path.relpath(job.target, self.audio)), job.target)
        self.assertEqual(netsync.copy_audio(jobs).problems, [])
        self.assertEqual(netsync.audio_plan(records, base, self.audio), [])      # und jetzt gleich
        self.assertEqual(self.orphans(records), [])
        # ein Gerät ohne eigene Dateien spielt von dort und meldet keinen neuen Ort
        track = Track(1, uid="u")
        netsync.apply_record(track, {"loc": {"rel": rel}}, "", self.audio)
        self.assertEqual(track.path, jobs[0].target)
        local = netsync.local_state({1: track}, [], {}, "", self.audio)
        shared = {"tracks": {"u": dict(netsync.track_record(track, ""), loc={"rel": rel})}}
        plan = netsync.plan(local, shared, shared)
        self.assertEqual((plan.push, plan.pull, plan.merged["tracks"]["u"]["loc"]), ({}, {}, {"rel": rel}))
        self.assertEqual(netsync.plan(local, netsync.empty_state(), shared).delete_local, ["u"])
        # zurück auf ein anderes Gerät: dort wieder mit dem echten Namen
        other = base + "2"
        netsync.copy_audio(netsync.audio_plan(records, other, self.audio))
        self.assertTrue(os.path.exists(os.path.join(other, *rel.split("/"))))

    def test_names_already_there(self):
        """Nimmt die Freigabe die Zeichen an, bleiben vorhandene Dateien, wie sie heißen."""
        self.put("A: B/eins?.mp3")
        base = os.path.join(os.path.dirname(self.folder), "basis")
        records = {"u": {"loc": {"rel": "A: B/eins?.mp3"}}}
        self.assertEqual([(j.upload, j.source) for j in netsync.audio_plan(records, base, self.audio)],
                         [(False, os.path.join(self.audio, "A: B", "eins?.mp3"))])
        self.assertEqual(self.orphans(records), [])

    def test_compare_reads_folders(self):
        """Der Vergleich fragt das Laufwerk je Ordner, nicht je Datei; andere Schreibweisen gelten als dieselbe Datei."""
        names = [f"A/{i}.mp3" for i in range(50)]
        self.put(*names)
        records = {n: {"loc": {"rel": n}} for n in names + [f"B/{i}.mp3" for i in range(50)]}
        with mock.patch.object(os, "stat", side_effect=AssertionError("einzeln gefragt")):
            self.assertEqual(len(netsync.audio_plan(records, self.folder + "-leer", self.audio)), 50)
        files, real = netsync.Listing(), os.path.join(self.audio, "A", "1.mp3")
        with mock.patch.object(os, "stat", lambda path: path):
            self.assertEqual(files.stat(os.path.join(self.audio, "A", "1.MP3")), real[:-3] + "MP3")

    def library(self, *names):
        """(Basis-Pfad mit diesen Dateien, Einträge dazu)"""
        base = os.path.join(os.path.dirname(self.folder), "basis")
        for name in names:
            path = os.path.join(base, *name.split("/"))
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as file:
                file.write(name)
        return base, {n: {"loc": {"rel": n}} for n in names if not n.endswith(".png")}

    def compare(self, records, base, **how):
        """([(Datei, hinauf?)], FileList, Aufträge, angesehene Ordner der Freigabe)"""
        scan, seen = os.scandir, []

        def scandir(path):
            if str(path).startswith(self.audio):
                seen.append(os.path.relpath(path, self.audio))
            return scan(path)
        with mock.patch.object(os, "scandir", scandir):
            jobs, files = netsync.compare_audio(records, base, self.audio, **how)
        return [(j.rel, j.upload) for j in jobs], files, jobs, sorted(seen)

    def test_file_list(self):
        base, records = self.library("A/1.mp3", "A/cover.png", "B/2.mp3", 'C: "x"/3.mp3')
        found, files, jobs, seen = self.compare(records, base)      # noch keine Liste: alles ansehen
        self.assertEqual(sorted(found), [("A/1.mp3", True), ("A/cover.png", True), ("B/2.mp3", True), ('C: "x"/3.mp3', True)])
        self.assertTrue(files.complete and len(seen) == 4 and not files.due())
        self.assertEqual(netsync.copy_audio(jobs, files=files).count, 4)
        found, files, _jobs, seen = self.compare(records, base)
        self.assertEqual((found, seen, files.complete), ([], [], False))        # ohne einen Blick auf die Freigabe
        with open(os.path.join(base, "B", "2.mp3"), "a", encoding="utf-8") as file:
            file.write("neu")                                       # hier geändert: nur dort nachsehen
        found, files, jobs, seen = self.compare(records, base)
        self.assertEqual((found, seen), ([("B/2.mp3", True)], ["B"]))
        self.put("B/2.mp3neu")
        os.replace(os.path.join(self.audio, "B", "2.mp3neu"), os.path.join(self.audio, "B", "2.mp3"))
        os.utime(os.path.join(self.audio, "B", "2.mp3"), (4e9, 4e9))
        self.assertEqual(netsync.copy_audio(jobs, files=files).count, 0)        # dort inzwischen neuer: nicht überschreiben
        self.assertEqual(self.compare(records, base)[0], [("B/2.mp3", False)])
        # von Hand auf der Freigabe gelöscht: erst die gründliche Prüfung merkt es
        os.remove(os.path.join(self.audio, "A", "1.mp3"))
        self.assertNotIn(("A/1.mp3", True), self.compare(records, base)[0])
        self.assertIn(("A/1.mp3", True), self.compare(records, base, thorough=True)[0])
        self.assertIn(("A/1.mp3", True), self.compare(records, base)[0])        # und ab da auch die Liste

    def test_file_list_of_others(self):
        """Ein zweites Gerät holt, was fehlt; gleichzeitig geschriebene Einträge bleiben beide erhalten."""
        base, records = self.library("A/1.mp3", "A/2.mp3")
        _found, files, jobs, _seen = self.compare(records, base)
        other = netsync.FileList(self.audio)
        other.put("B/fremd.mp3", os.stat(os.path.join(base, "A", "1.mp3")))
        other.save()
        netsync.copy_audio(jobs, files=files)
        self.assertEqual(sorted(k for k, v in netsync.FileList(self.audio).files.items() if v), ["A/1.mp3", "A/2.mp3", "B/fremd.mp3"])
        second = base + "2"
        found, files, jobs, _seen = self.compare(records, second)
        self.assertEqual(found, [("A/1.mp3", False), ("A/2.mp3", False)])
        netsync.copy_audio(jobs, files=files)
        self.assertEqual(self.compare(records, second)[::3], ([], []))
        self.assertNotIn("B/fremd.mp3", netsync.FileList(self.audio).files)     # gehört zu keinem Track
        self.assertIsNone(netsync.compare_audio(records, second, self.audio, thorough=True, cancelled=lambda: True))

    def test_broken_file_list(self):
        base, records = self.library("A/1.mp3")
        for content in ("{kaputt", "[]", '{"checked": 5, "files": {"A/1.mp3": "x"}}',
                        '{"checked": "2026-01-01T00:00:00", "files": {"A/1.mp3": ["x"]}}'):
            with open(os.path.join(self.audio, netsync.LIST_FILE), "w", encoding="utf-8") as file:
                file.write(content)
            self.assertEqual(self.compare(records, base)[0], [("A/1.mp3", True)])
        self.assertTrue(netsync.FileList(self.audio).due())         # zuletzt vor über 30 Tagen

    def jobs(self):
        self.put("A/1.mp3", "A/2.mp3", "A/3.mp3")
        target = os.path.join(os.path.dirname(self.folder), "ziel")
        return target, [netsync.AudioJob(os.path.join(self.audio, "A", n), os.path.join(target, "A", n), True, 7)
                        for n in ("1.mp3", "2.mp3", "3.mp3")]

    def test_full_disk_stops(self):
        target, jobs = self.jobs()
        jobs.append(netsync.AudioJob(jobs[0].source, os.path.join(target, "hier.mp3"), False, 7))   # andere Richtung
        copyfile, tried = shutil.copyfile, []

        def limited(source, goal):
            tried.append(goal)
            copyfile(source, goal)
            if goal.endswith("2.mp3.teil"):
                raise OSError(errno.ENOSPC, "No space left on device")
        with mock.patch.object(shutil, "copyfile", limited):
            result = netsync.copy_audio(jobs)
        self.assertEqual((result.count, result.problems, result.full, result.skipped), (2, [], [os.path.join(target, "A")], 2))
        self.assertEqual(len(tried), 3)
        self.assertEqual(os.listdir(os.path.join(target, "A")), ["1.mp3"])      # nichts Angefangenes

    def test_room(self):
        target, jobs = self.jobs()
        same, short = netsync.check_room(jobs)
        self.assertEqual((same, short), (os.path.dirname(self.folder), []))      # beides auf einem Laufwerk
        usage = mock.Mock(total=100, free=20)
        with mock.patch.object(shutil, "disk_usage", return_value=usage):
            self.assertEqual(netsync.check_room(jobs)[1], [netsync.Shortage(os.path.dirname(self.folder), 21, 20)])
            usage.free = 21
            self.assertEqual(netsync.check_room(jobs)[1], [])
            usage.total = usage.free = 0
            self.assertEqual(netsync.check_room(jobs)[1], [])                    # Freigabe ohne Angabe
        self.assertEqual(netsync.check_room([]), ("", []))

    def test_unreadable_state(self):
        self.assertIsNone(netsync.shared_state(self.folder))
        with open(os.path.join(self.folder, netsync.STATE_FILE), "w", encoding="utf-8") as file:
            file.write("{kaputt")
        with self.assertRaises(OSError):
            netsync.shared_state(self.folder)

    def test_find_orphans(self):
        umlaut = "A/Zoë.mp3"
        self.put("A/neu.mp3", "A/alt.mp3", "A/cover.png", "#recycle/x.mp3", "A/._neu.mp3", unicodedata.normalize("NFD", umlaut), "B/GROSS.mp3")
        records = self.state("A/neu.mp3", umlaut, "B/gross.mp3")
        self.assertEqual(self.orphans(records), ["A/alt.mp3"])
        self.assertEqual(self.orphans({}), [])                      # leerer Stand: nichts anbieten
        with self.assertRaises(OSError):
            netsync.find_orphans(records, self.audio + "-weg", self.folder, importer.AUDIO_SUFFIXES)

    def test_move_orphans(self):
        self.put("A/neu.mp3", "A/alt.mp3", "C/Album/weg.mp3", "C/Album/cover.png", "D/doch.mp3")
        self.state("A/neu.mp3", "D/doch.mp3")                       # „doch“ kam inzwischen dazu
        count, target, problems = self.move("A/alt.mp3", "C/Album/weg.mp3", "D/doch.mp3")
        self.assertEqual((count, problems), (2, []))
        moved = sorted(os.path.relpath(os.path.join(root, name), target).replace(os.sep, "/")
                       for root, _dirs, files in os.walk(target) for name in files)
        self.assertEqual(moved, ["A/alt.mp3", "C/Album/cover.png", "C/Album/weg.mp3"])
        self.assertEqual(sorted(os.listdir(self.audio)), ["A", "D"])
        self.assertTrue(os.path.exists(os.path.join(self.folder, "entfernt", ".ndignore")))
        self.assertFalse(os.path.exists(os.path.join(self.folder, netsync.LOCK_FILE)))

    def test_locked(self):
        self.put("A/alt.mp3", "A/neu.mp3")
        self.state("A/neu.mp3")
        netsync.acquire_lock(self.folder, "B")
        with self.assertRaises(netsync.LockError):
            self.move("A/alt.mp3")
        self.assertTrue(os.path.exists(os.path.join(self.audio, "A", "alt.mp3")))


if __name__ == "__main__":
    unittest.main()
