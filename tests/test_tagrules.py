"""Label aus der Gruppierung und Katalognummer aus dem Kommentar beim Lesen der Quellen (tagrules, externalsync)."""
import os
import plistlib
import tempfile
import unittest

import externalsync as ex
import tagrules

REKORDBOX = """<DJ_PLAYLISTS><COLLECTION>
<TRACK TrackID="1" Name="a" Location="file://localhost/a.mp3" Grouping="Gruppe" Comments="CAT 1&#10;mehr" Composer="Vinyl"/>
<TRACK TrackID="2" Name="b" Location="file://localhost/b.mp3" Label="Echt" Grouping="Gruppe"/></COLLECTION></DJ_PLAYLISTS>"""


class Sources(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.addCleanup(tagrules.use, {})
        self.itunes, self.rekordbox = (os.path.join(folder.name, n) for n in ("i.xml", "r.xml"))
        with open(self.itunes, "wb") as file:
            plistlib.dump({"Tracks": {"1": {"Track ID": 1, "Name": "a", "Location": "file:///a.mp3", "Grouping": "Gruppe", "Composer": "Vinyl",
                                            "Comments": "CAT 1\nmehr"}},
                           "Playlists": [{"Name": "datePurchased", "Playlist Persistent ID": "P",
                                          "Playlist Items": [{"Track ID": 1}]}]}, file)
        with open(self.rekordbox, "w", encoding="utf-8") as file:
            file.write(REKORDBOX)

    def read(self):
        return ([(r.label, r.catalog_number) for r in ex.read_itunes(self.itunes).records.values()]
                + [(r.label, r.catalog_number) for r in ex.read_rekordbox(self.rekordbox).records.values()])

    def test_switches(self):
        self.assertEqual(self.read(), [("", ""), ("", ""), ("Echt", "")])
        tagrules.use({"grouping_label": True})
        self.assertEqual(self.read(), [("Gruppe", ""), ("Gruppe", ""), ("Echt", "")])
        tagrules.use({"comment_catalog": True})
        self.assertEqual(self.read(), [("", "CAT 1"), ("", "CAT 1"), ("Echt", "")])
        self.assertEqual(ex.read_itunes(self.itunes).records[1].comment, "CAT 1\nmehr")

    def test_all_playlists_are_playlists(self):
        nodes = ex.playlist_nodes(ex.read_itunes(self.itunes), {1: 7})
        self.assertEqual([(n["title"], n["track_ids"]) for n in nodes], [("datePurchased", [7])])


if __name__ == "__main__":
    unittest.main()
