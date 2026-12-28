"""Import-Ordner: Regeln, Suche und Aufräumen."""
import os
import shutil
import tempfile
import unittest
import zipfile

import importfolder as im
import purchases
import recordings
from models import Copy, Track


class ImportFolder(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = folder.name
        self.trashed = []

    def file(self, name, data=b"ton"):
        path = os.path.join(self.root, *name.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as fh:
            fh.write(data)
        return path

    def names(self, items):
        return {os.path.relpath(path, self.root).replace(os.sep, "/"): rule for rule, path in items}

    def places(self, **more):
        return im.sources({im.SETTING: os.path.join(self.root, "rein"), **more})

    def trash(self, path):
        self.trashed.append(os.path.relpath(path, self.root).replace(os.sep, "/"))
        shutil.rmtree(path) if os.path.isdir(path) else os.remove(path)

    def test_rules(self):
        self.assertEqual([im.rule_of(n, {"juno": "shop:Juno", "cd": "ignore", "x": "quatsch"})
                          for n in ("BEATPORT", "Tape", "Album", "Juno", "CD", "x")],
                         ["shop:Beatport", "cassette", "file", "shop:Juno", "ignore", "file"])
        self.assertEqual((im.split("shop:Juno"), im.join("shop", " "), im.label("shop:Juno")), (("shop", "Juno"), "file", "Juno"))

    def test_find(self):
        for name in ("rein/a.mp3", "rein/Beatport/b.mp3", "rein/vinyl/EP/c.wav", "rein/Album/d.mp3", "rein/Alt/e.mp3",
                     "rein/Alt/z.zip", "rein/Album/y.zip", "rein/basis/f.mp3", "rein/.weg/g.mp3", "platten/h.wav"):
            self.file(name)
        os.makedirs(os.path.join(self.root, "rein", "Laden", "Neu"))
        self.file("rein/Laden/Neu/i.mp3")
        settings = {im.SETTING: os.path.join(self.root, "rein"), im.RULES_SETTING: {"alt": "ignore"},
                    purchases.SETTING: {"tidal": os.path.join(self.root, "rein", "Laden", "Neu")},
                    recordings.SETTING: os.path.join(self.root, "platten")}
        files, zips = im.find_new(im.sources(settings), {os.path.join(self.root, "rein", "a.mp3")},
                                  os.path.join(self.root, "rein", "basis"))
        self.assertEqual(self.names(files), {"rein/Beatport/b.mp3": "shop:Beatport", "rein/vinyl/EP/c.wav": "vinyl",
                                             "rein/Album/d.mp3": "file", "platten/h.wav": "vinyl",
                                             "rein/Laden/Neu/i.mp3": "shop:Tidal"})
        self.assertEqual(self.names(zips), {"rein/Album/y.zip": "file"})
        self.assertTrue(all(rule == "vinyl" for rule, _path in files[-2:]))         # Aufnahmen zuletzt
        self.assertEqual(im.unknown_names(files, settings), ["Album"])

    def test_clean_up(self):
        """Nur gleiche Kopien; leere Album-Ordner verschwinden, bekannte Ordner bleiben."""
        same, other = self.file("rein/Beatport/EP/a.mp3"), self.file("rein/Album/b.mp3")
        pairs = [(same, self.file("basis/a.mp3")), (other, self.file("basis/b.mp3", b"anders")),
                 (other, os.path.join(self.root, "basis", "fehlt.mp3")), (same, same)]
        gone, problems = im.clean_up(pairs, self.places(), self.trash)
        self.assertEqual((gone, len(problems), self.trashed), ([same], 3, ["rein/Beatport/EP/a.mp3"]))
        self.assertEqual(sorted(os.listdir(os.path.join(self.root, "rein"))), ["Album", "Beatport"])
        self.assertEqual(os.listdir(os.path.join(self.root, "rein", "Beatport")), [])

    def test_no_trash(self):
        source, copy = self.file("rein/a.mp3"), self.file("basis/a.mp3")

        def refuse(_path):
            raise OSError("kein Papierkorb")
        self.assertEqual(im.clean_up([(source, copy)], self.places(), refuse), ([], ["a.mp3: kein Papierkorb"]))
        self.assertTrue(os.path.exists(source))

    def test_zip(self):
        """Das ZIP folgt erst, wenn alles daraus weg ist; eigene Dateien im Ordner bleiben."""
        path = os.path.join(self.root, "rein", "EP.zip")
        self.file("rein/leer.txt")
        with zipfile.ZipFile(path, "w") as archive:
            for name in ("1.mp3", "2.mp3", "cover.jpg", "heft.pdf"):
                archive.writestr(name, name)
        folder = purchases.extract_zip(path)
        pairs = [(os.path.join(folder, n), self.file("basis/" + n, n.encode())) for n in ("1.mp3", "2.mp3")]
        im.clean_up(pairs[:1], self.places(), self.trash)
        self.assertEqual(self.trashed, ["rein/EP/1.mp3"])
        im.clean_up(pairs[1:], self.places(), self.trash)
        self.assertEqual(self.trashed[1:], ["rein/EP/2.mp3", "rein/EP.zip", "rein/EP"])

        self.trashed.clear()
        shutil.copy(self.file("quelle.zip", b""), path)
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("1.mp3", "1.mp3")
        purchases.extract_zip(path)
        self.file("rein/EP/notiz.txt")
        im.clean_up(pairs[:1], self.places(), self.trash)
        self.assertEqual(self.trashed, ["rein/EP/1.mp3", "rein/EP.zip"])
        self.assertTrue(os.path.exists(os.path.join(folder, "notiz.txt")))

    def test_seen_from_before(self):
        purchases.save_seen(os.path.join(self.root, "kaeufe.json"), {"a"})
        purchases.save_seen(os.path.join(self.root, "vinyl-aufnahmen.json"), {"b"})
        self.assertEqual(im.load_seen(self.root), {"a", "b"})
        purchases.save_seen(im.seen_file(self.root), {"c"})
        self.assertEqual(im.load_seen(self.root), {"c"})

    def test_recording_of_other_media(self):
        tape = Track(1, artist="A", title="T", copies=[Copy(format="cassette", status="wanted")])
        new = Track(2, path="t.wav", artist="A", title="T")
        self.assertEqual(recordings.decide(new, [tape], "cassette"), ("attach", tape))
        self.assertEqual(recordings.decide(new, [tape], "vinyl"), ("skip", [tape]))
        self.assertEqual(recordings.decide(new, [tape], "cassette", [tape]), ("skip", [tape]))
        recordings.attach(tape, new, "cassette")
        self.assertEqual((tape.path, tape.copies[0].status), ("t.wav", "owned"))


if __name__ == "__main__":
    unittest.main()
