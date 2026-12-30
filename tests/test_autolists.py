"""Unterteilung der Sources (autolists.source_nodes)."""
import unittest
from types import SimpleNamespace

import autolists as al


def entry(tid, genres=(), dates=(), label="", released="", rating=0, color=""):
    track = SimpleNamespace(id=tid, genre_list=lambda: list(genres), date_released=released, rating=rating, color=color)
    return al.Entry(track, dates, label)


def shape(specs):
    """[(Titel, ids oder [Kinder])]"""
    return [(s.title, s.ids if s.children is None else shape(s.children)) for s in specs]


class SourceNodes(unittest.TestCase):
    ENTRIES = [entry(1, ["House", "Dub"], ["2024-05-01"], "Warp", "1994-01-01", 5, "red"),
               entry(2, ["house"], ["2023"], "", "1999", 1), entry(3)]

    def nodes(self, *groups, source="favorites"):
        return shape(al.source_nodes(source, self.ENTRIES, groups))

    def test_single(self):
        self.assertEqual(self.nodes("genre"), [("Dub", [1]), ("House", [1, 2]), ("Ohne Genre", [3])])
        self.assertEqual(self.nodes("label"), [("Warp", [1]), ("Ohne Label", [2, 3])])
        self.assertEqual(self.nodes("decade"), [("1990er", [1, 2]), ("Ohne Jahrzehnt", [3])])
        self.assertEqual(self.nodes("rating"), [("5 Sterne", [1]), ("1 Stern", [2]), ("Ohne Bewertung", [3])])
        self.assertEqual([title for title, _ids in self.nodes("color")][-1], "Ohne Farbe")
        self.assertEqual(self.nodes("date"), [("2024", [1]), ("2023", [2]), ("Ohne Datum", [3])])
        self.assertEqual(self.nodes(), [])

    def test_several(self):
        nodes = self.nodes("label", "date")
        self.assertEqual([title for title, _kids in nodes], ["Datum", "Label"])

    def test_genre_years(self):
        self.assertEqual(self.nodes("genre", "genre_years")[1], ("House", [("2024", [1]), ("2023", [2])]))

    def test_formats(self):
        self.assertEqual(self.nodes("date", source="vinyl"), [
            ("2024", [("05 Mai", [("01", [1])])]), ("2023", [("Ohne Monat", [2])]), ("Ohne Kaufdatum", [3])])
        self.assertEqual(self.nodes("date", source="file")[-1], ("Ohne Datum", [3]))

    def test_groups_of(self):
        self.assertEqual(al.groups_of({}, "favorites"), ("genre",))
        self.assertEqual(al.groups_of({"list_groups": {"vinyl": []}}, "vinyl"), ())
        self.assertEqual(al.groups_of({"list_groups": {"vinyl": ["label", "date", "?"]}}, "vinyl"), ("date", "label"))
        self.assertEqual(al.groups_of({"list_groups": "kaputt"}, "cd"), ("date",))


if __name__ == "__main__":
    unittest.main()
