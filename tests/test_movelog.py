"""Verschobene Dateien wiederfinden, wenn das Programm vor dem Sichern endete."""
import os
import tempfile
import unittest
from types import SimpleNamespace

import importer
import movelog


class MoveLog(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = temp.name
        self.base = os.path.join(self.folder, "musik")

    def track(self, name, **fields):
        path = os.path.join(self.base, "Alt", "Album", name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as file:
            file.write(name)
        return SimpleNamespace(**{**dict(path=path, origin="", title=name[:-4], artist="Neu", album_artist="", album="Album",
                                         number="", disc="", compilation=False), **fields})

    def move(self, tracks):
        """Verschieben, ohne dass die Tracks die neuen Pfade bekommen."""
        result = importer.organize_tracks(tracks, self.base, assign=lambda *_a: None,
                                          before_move=lambda old, new: movelog.note(self.folder, old, new))
        self.assertEqual(result[3], [])
        return result[0]

    def test_recover_after_crash(self):
        tracks = [self.track("a.mp3"), self.track("b.mp3"), self.track("c.mp3", artist="Alt")]
        self.assertEqual(self.move(tracks), 2)
        self.assertFalse(os.path.exists(tracks[0].path))
        self.assertEqual(movelog.recover(self.folder, tracks), 2)
        self.assertEqual(tracks[0].path, os.path.join(self.base, "Neu", "Album", "a.mp3"))
        self.assertTrue(all(os.path.isfile(t.path) for t in tracks))
        self.assertEqual(movelog.recover(self.folder, tracks), 0)
        movelog.clear(self.folder)
        self.assertFalse(os.path.exists(os.path.join(self.folder, movelog.NAME)))

    def test_moved_twice_and_broken_line(self):
        track = self.track("a.mp3")
        old = track.path
        self.move([track])
        track.path, track.artist = os.path.join(self.base, "Neu", "Album", "a.mp3"), "Noch neuer"
        self.move([track])
        with open(os.path.join(self.folder, movelog.NAME), "a", encoding="utf-8") as file:
            file.write('["abgebro')
        track.path = old
        self.assertEqual(movelog.recover(self.folder, [track]), 1)
        self.assertEqual(track.path, os.path.join(self.base, "Noch neuer", "Album", "a.mp3"))

    def test_noted_but_not_moved(self):
        track = self.track("a.mp3")
        movelog.note(self.folder, track.path, track.path + ".neu")
        self.assertEqual(movelog.recover(self.folder, [track]), 0)
        self.assertTrue(os.path.isfile(track.path))


if __name__ == "__main__":
    unittest.main()
