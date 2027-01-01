"""Umgezogene Dateien wiederfinden (importer.match_moved)."""
import os
import unittest
from types import SimpleNamespace

import importer


def path(*parts):
    return os.path.join(os.sep, *parts)


class MatchMoved(unittest.TestCase):
    def match(self, old, new):
        tracks = [SimpleNamespace(path=p) for p in old]
        found, unclear = importer.match_moved(tracks, new)
        return {t.path: file for t, file in found}, [t.path for t in unclear]

    def test_moved_base(self):
        """Der ganze Basis-Ordner ist umgezogen: Gleiche Dateinamen in vielen Alben sind trotzdem eindeutig."""
        names = [(a, b, "01 - Intro.mp3") for a in ("Eins", "Zwei") for b in ("Best Of", "Live")]
        old, new = [path("alt", *n) for n in names], [path("neu", "Musik", *n) for n in names]
        self.assertEqual(self.match(old, new[::-1]), (dict(zip(old, new)), []))

    def test_one_missing(self):
        """Fehlt eine der gleichnamigen Dateien wirklich, bekommt ihr Track nicht die des anderen Albums."""
        old = [path("alt", "Eins", "Best Of", "Intro.mp3"), path("alt", "Zwei", "Best Of", "Intro.mp3")]
        new = [path("neu", "Eins", "Best Of", "Intro.mp3")]
        self.assertEqual(self.match(old, new), ({old[0]: new[0]}, [old[1]]))

    def test_unclear(self):
        old = [path("alt", "Intro.mp3")]
        new = [path("neu", "a", "Intro.mp3"), path("neu", "b", "Intro.mp3")]
        self.assertEqual(self.match(old, new), ({}, old))
        self.assertEqual(self.match([path("alt", "a", "Intro.mp3"), path("alt", "b", "Intro.mp3")],
                                    [path("neu", "Intro.mp3")])[0], {})

    def test_single_by_name(self):
        """Nur eine Datei dieses Namens: Der Ordner ist gleich, auch Groß/Klein und die Umlaut-Schreibweise."""
        old, new = path("alt", "x", "Ko\u0308ln.MP3"), path("neu", "y", "K\u00f6ln.mp3")
        self.assertEqual(self.match([old], [new]), ({old: new}, []))
        self.assertEqual(self.match([old], [path("neu", "Bonn.mp3")]), ({}, []))


if __name__ == "__main__":
    unittest.main()
