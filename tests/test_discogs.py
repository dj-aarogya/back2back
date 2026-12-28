"""Discogs-Sammlung zuordnen und übernehmen (erfundene Platten)."""
import dataclasses
import os
import tempfile
import unittest

import discogs
import fieldsources as fs
from models import Copy, Track

CSV = '''Catalog#,Artist,Title,Label,Format,Rating,Released,release_id,CollectionFolder,Date Added,\
Collection Media Condition,Collection Sleeve Condition,Collection Notes
NT001EP,Mara Lindt (2),Night Tram / Depot,Nachttakt,"12"", EP",,2003,101,Kiste 1,2020-01-01 10:00:00,Near Mint (NM or M-),Very Good Plus (VG+),
KR 20LP,Various,Nordlicht,Kreis,"2xLP, Comp",,2008,102,Uncategorized,2020-01-01 10:00:00,Mint (M),,
KR 21EP,Oskar Vahl,Nordlicht,Kreis,"12"", EP",,2010,103,Uncategorized,2020-01-01 10:00:00,,,
KR 21LP,Oskar Vahl,Nordlicht,Kreis,"2xLP, Album",,2010,104,Uncategorized,2020-01-01 10:00:00,,,
KR 22LP,Salt Pier,Nordlicht,Kreis,"2xLP, Album",,2009,105,Uncategorized,2020-01-01 10:00:00,,,
'''


def vinyl(catalog="", label="", **more):
    return Copy(format="vinyl", catalog_number=catalog, label=label, **more)


class Texts(unittest.TestCase):
    def test_condition(self):
        for text, want in (("Near Mint (NM or M-)", "NM"), ("Very Good Plus (VG+)", "VG+"), ("Mint (M)", "M"),
                           ("Generic", "Generic"), ("", "")):
            self.assertEqual(discogs.condition(text), want)

    def test_formats(self):
        for text, want in (("2xLP, Comp", ("vinyl",)), ("CD, EP", ("cd",)), ("LP + CD", ("vinyl", "cd")),
                           ("Cass, Album", ("cassette",)), ("File, FLAC", ("file",)), ("Box, Ltd", ()),
                           ('7"', ("vinyl",)), ('3x12", Album', ("vinyl",)), ("CDr", ("cd",))):
            self.assertEqual(discogs.formats_of(text), want, text)

    def test_names(self):
        self.assertEqual(discogs._clean_name("Foo (2), Bar* & Baz (13)"), "Foo, Bar & Baz")
        self.assertEqual(discogs._first_label("A, B", "1, 2"), ("A", "1"))
        self.assertEqual(discogs._first_label("Foo, Inc.", "X1"), ("Foo, Inc.", "X1"))


class Matching(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder, self.count = folder.name, 0
        self.releases = discogs.read_csv(self.write(CSV))

    def write(self, text):
        path = os.path.join(self.folder, "sammlung.csv")
        with open(path, "w", encoding="utf-8") as file:
            file.write(text)
        return path

    def track(self, artist, title, album, *copies, album_artist=""):
        self.count += 1
        return Track(self.count, title=title, artist=artist, album=album, album_artist=album_artist,
                     copies=list(copies))

    def plan(self, tracks, releases=None, create=False, **primary):
        rules = fs.Policy(fs.dump({**{f: "ours" for f in fs.ALL_FIELDS},
                                   **{k.replace("__", "."): v for k, v in primary.items()}}, {}), "discogs")
        result = discogs.match(releases or self.releases, tracks)
        changes, notes = discogs.plan(result, rules, create)
        return result, changes, notes

    def apply(self, *args, **kwargs):
        result, changes, notes = self.plan(*args, **kwargs)
        for change in changes:
            change.apply()
        for agreed in notes["agreed"]:
            agreed()
        return result

    def test_reading(self):
        self.assertEqual(len(self.releases), 5)
        first = self.releases[0]
        self.assertEqual((first.catalog_number, first.location, first.formats), ("NT001EP", "Kiste 1", ("vinyl",)))
        self.assertEqual(self.releases[1].location, "")             # „Uncategorized“ ist kein Ordner
        with self.assertRaises(ValueError):
            discogs.read_csv(self.write("a,b\n1,2\n"))

    def test_matching_and_second_run(self):
        single = [self.track("Mara Lindt", "Night Tram", "", vinyl()),
                  self.track("Mara Lindt", "Depot", "", vinyl(location="Regal"))]
        two = [self.track("Oskar Vahl", f"v{i}", "Nordlicht", vinyl("KR21 EP"), vinyl("kr21lp"),
                          album_artist="Oskar Vahl") for i in range(3)]
        named = [self.track("Salt Pier", f"s{i}", "Nordlicht", vinyl(), album_artist="Salt Pier") for i in range(2)]
        other = self.track("X", "y", "Z", vinyl("Z1"))
        library = single + two + named + [other]
        result = self.apply(library)
        self.assertEqual(len(result.matched), 4)
        self.assertEqual([u.title for u in result.missing], ["Z"])
        self.assertEqual([t.copies[0].catalog_number for t in single], ["NT001EP"] * 2)
        self.assertEqual([t.copies[0].location for t in single], ["Kiste 1", "Regal"])  # füllt nur Leeres
        self.assertEqual([c.discogs_id for c in two[0].copies], ["103", "104"])
        self.assertEqual({t.copies[0].discogs_id for t in named}, {"105"})
        self.assertEqual(self.plan(library)[1], [])

        for track in named:                                         # die Kennung schlägt Umbenanntes
            track.album, track.copies[0].catalog_number = "Umbenannt", "FALSCH"
        self.assertIn("105", [r.release_id for r, _units in self.plan(library)[0].matched])

    def test_links(self):
        for text in ("https://www.discogs.com/release/105-Salt-Pier-Nordlicht", "discogs.com/de/release/105?x=1",
                     "https://www.discogs.com/Salt-Pier-Nordlicht/release/105", " [r105] ", "r105", "105"):
            self.assertEqual(discogs.parse_id(text), "105", text)
        for text in ("https://www.discogs.com/master/105", "", "Nordlicht 105", "https://example.org/release/105"):
            self.assertEqual(discogs.parse_id(text), "", text)
        track = self.track("X", "y", "Z", vinyl(discogs_id="1", status="sold"), vinyl(discogs_id="2"), Copy())
        self.assertEqual(discogs.link_ids([track, track]), ["2", "1"])

    def test_release_set_by_hand(self):
        def pier():
            return [self.track("Salt Pier", f"s{i}", "Nordlicht", vinyl("KR 22 LP", position="A1"),
                               album_artist="Salt Pier") for i in range(2)]
        for release_id, matched in (("105", 1), ("999", 0), ("", 0)):       # in der CSV, nicht in der CSV, keine
            tracks = pier()
            discogs.link([t.copies[0] for t in tracks], release_id, True, clear_positions=True)
            result = self.apply(tracks)
            self.assertEqual((len(result.matched), len(result.missing)), (matched, 1 - matched), release_id)
            self.assertEqual({(t.copies[0].discogs_id, t.copies[0].position) for t in tracks}, {(release_id, "")})
            self.assertTrue(Copy.from_dict(tracks[0].copies[0].to_dict()).discogs_fixed)
        discogs.link([t.copies[0] for t in tracks], "", False)               # wieder automatisch
        self.assertEqual(len(self.apply(tracks).matched), 1)
        self.assertEqual(tracks[0].copies[0].discogs_id, "105")
        self.assertNotIn("discogs_fixed", Copy().to_dict())

    def test_primary_source_and_changes_by_hand(self):
        tracks = [self.track("Salt Pier", f"s{i}", "Nordlicht", vinyl("KR 22 LP"), album_artist="Salt Pier")
                  for i in range(2)]
        primary = {"physical__catalog_number": "discogs"}
        self.apply(tracks, **primary)
        for track in tracks:
            track.copies[0].catalog_number = "HAND"
        _result, changes, notes = self.plan(tracks, **primary)
        self.assertEqual((changes, len(notes["kept"])), ([], 1))
        notes["kept"][0].change.apply()
        self.assertEqual({t.copies[0].catalog_number for t in tracks}, {"KR 22LP"})

    def test_create_missing_copy(self):
        tracks = [self.track(f"Artist {i}", f"n{i}", "Nordlicht", Copy(), album_artist="Various") for i in range(3)]
        self.assertEqual(self.plan(tracks)[1], [])
        self.apply(tracks, create=True)
        self.assertEqual([c.format for c in tracks[0].copies], ["file", "vinyl"])
        self.assertEqual(self.plan(tracks, create=True)[1], [])

    def test_unclear_changes_nothing(self):
        result, changes, _notes = self.plan([self.track("Oskar Vahl", "a", "Nordlicht", vinyl())])
        self.assertEqual((len(result.unclear), changes, result.missing), (2, [], []))
        result, changes, _notes = self.plan([self.track("Salt Pier", "a", "Nordlicht", vinyl("ANDERS"))])
        self.assertEqual((len(result.unclear), changes), (1, []))

    def test_sold_and_wanted(self):
        result, changes, _notes = self.plan(
            [self.track("Salt Pier", "a", "Nordlicht", vinyl(status="sold"), album_artist="Salt Pier"),
             self.track("Various", "a", "Nordlicht", vinyl(status="wanted"), album_artist="Various")], create=True)
        self.assertEqual((len(result.gone), len(result.wanted), changes), (1, 1, []))

    def test_same_record_twice(self):
        last = self.releases[4]
        twice = [last, dataclasses.replace(last, row=99)]
        result = self.plan([self.track("Salt Pier", "a", "Nordlicht", vinyl(), vinyl())], twice)[0]
        self.assertEqual(len(result.matched), 2)
        self.assertIsNot(result.matched[0][1][0], result.matched[1][1][0])
        result = self.plan([self.track("Salt Pier", "a", "Nordlicht", vinyl())], twice)[0]
        self.assertEqual((len(result.matched), len(result.unknown)), (1, 1))


if __name__ == "__main__":
    unittest.main()
