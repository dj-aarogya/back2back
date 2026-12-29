"""Playlists als iTunes-XML: Aufbau, Ordner, fremde Dateien; gelesen auch mit dem eigenen iTunes-Import."""
import os
import plistlib
import tempfile
import unittest
from types import SimpleNamespace

import externalsync
import itunesexport as ie
from models import Track


class Kids(list):
    def get_n_items(self):
        return len(self)

    def get_item(self, i):
        return self[i]


def item(title, kind="playlist", children=None, tracks=()):
    return SimpleNamespace(title=title, kind=kind, children=None if children is None else Kids(children), tracks=tracks)


class ItunesExport(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name
        self.tracks = [Track(1, title="Käse & <Brot>", artist="Ä\x01B", path="/Musik/ä b#1%.mp3", rating=4, bpm=124.5,
                             duration=61, number="5", year="1999", date_added="2022-11-05", favorite=True),
                       Track(2, title="Zwei", path="/Musik/2.mp3", number="A2", disc="²"),
                       Track(3, title="Ohne Datei")]
        one, two, three = self.tracks
        self.top = item("Playlists", "source", [
            item("Sets", "folder", [item("Tief", "folder", [item("Abend", tracks=[two, one, two])]),
                                    item("Abend", tracks=[one, three])]),
            item("Leer", "folder", []), item("Nicht gewählt", tracks=[one]), item("Leere Liste")])
        self.favorites = item("Favoriten", "source", [item("2022", "auto", tracks=[one]), item("2023", "auto")])

    def nodes(self):
        checked = [i for source in (self.top, self.favorites) for i in self.leaves(source) if i.title != "Nicht gewählt"]
        # SimpleNamespace ist nicht hashbar: Liste statt Menge
        return ie.nodes([self.top, self.favorites], checked, self.top, lambda i: i.tracks)

    def leaves(self, node):
        return [leaf for kid in node.children for leaf in self.leaves(kid)] if node.children else [node]

    def test_tree(self):
        def titles(nodes):
            return [n.title if n.children is None else (n.title, titles(n.children)) for n in nodes]
        self.assertEqual(titles(n for n in self.nodes() if n.title != "Leer"),
                         [("Sets", [("Tief", ["Abend"]), "Abend"]), "Leere Liste", ("Favoriten", ["2022"])])

    def test_file(self):
        report = ie.write(self.folder, self.nodes())
        self.assertEqual((report["tracks"], report["missing"], report["changed"]), (2, 1, True))
        self.assertFalse(ie.write(self.folder, self.nodes())["changed"])
        self.assertEqual(os.listdir(self.folder), [ie.FILENAME])
        with open(report["path"], "rb") as fh:
            lists = plistlib.load(fh)["Playlists"]
        seen = set()
        for entry in lists:                                     # Mixxx liest der Reihe nach
            keys = list(entry)
            self.assertLess(keys.index("Name"), keys.index("Playlist ID"))
            if "Playlist Items" in entry:
                self.assertEqual(keys[-1], "Playlist Items")
                self.assertTrue(entry["Playlist Items"])
            self.assertIn(entry.get("Parent Persistent ID", ""), seen | {""})
            seen.add(entry["Playlist Persistent ID"])
        self.assertEqual(len(seen), len(lists))
        self.assertEqual(len({p["Playlist ID"] for p in lists}), len(lists))
        sets = next(p for p in lists if p["Name"] == "Sets")
        self.assertEqual([i["Track ID"] for i in sets["Playlist Items"]], [2, 1])

        data = externalsync.read_itunes(report["path"])         # Hin und zurück
        first = data.records[1]
        self.assertEqual(first.bpm, 0)                          # gerundet wären sie falsch
        self.assertEqual((first.title, first.artist, first.path, first.rating, first.favorite, first.date_added),
                         ("Käse & <Brot>", "ÄB", "/Musik/ä b#1%.mp3", 4, True, "2022-11-05"))
        self.assertEqual(externalsync.playlist_nodes(data, {1: 1, 2: 2})[0], {
            "type": "folder", "title": "Sets", "children": [
                {"type": "folder", "title": "Tief", "children": [
                    {"type": "playlist", "title": "Abend", "track_ids": [2, 1]}]},
                {"type": "playlist", "title": "Abend", "track_ids": [1]}]})

    def test_foreign_file(self):
        path = os.path.join(self.folder, ie.FILENAME)
        with open(path, "w") as fh:
            fh.write("<plist/>")
        with self.assertRaises(ie.ForeignFile):
            ie.write(self.folder, self.nodes())
        with open(path) as fh:
            self.assertEqual(fh.read(), "<plist/>")


if __name__ == "__main__":
    unittest.main()
