"""Unterteilung der Sources (autolists.source_nodes)."""
import unittest
from types import SimpleNamespace

import autolists as al


def entry(tid, genres=(), dates=(), released="", rating=0, color=""):
    track = SimpleNamespace(id=tid, genre_list=lambda: list(genres), date_released=released, rating=rating, color=color)
    return al.Entry(track, dates)


def shape(specs):
    """[(Titel, ids oder [Kinder])]"""
    return [(s.title, s.ids if s.children is None else shape(s.children)) for s in specs]


def sizes(specs):
    """[(Titel, Anzahl oder [Kinder])]"""
    return [(s.title, len(s.ids) if s.children is None else sizes(s.children)) for s in specs]


class SourceNodes(unittest.TestCase):
    ENTRIES = [entry(1, ["House", "Dub"], ["2024-05-01"], "1994-01-01", 5, "red"),
               entry(2, ["house"], ["2023"], "1999", 1), entry(3)]

    def nodes(self, *groups, source="favorites"):
        return shape(al.source_nodes(source, self.ENTRIES, groups))

    def test_single(self):
        self.assertEqual(self.nodes("genre"), [("Dub", [1]), ("House", [1, 2]), ("Ohne Genre", [3])])
        self.assertEqual(self.nodes("released", "split"), [("1990er", [1, 2]), ("Ohne Erscheinungsjahr", [3])])
        self.assertEqual(self.nodes("rating"), [("5 Sterne", [1]), ("1 Stern", [2]), ("Ohne Bewertung", [3])])
        self.assertEqual(self.nodes("color")[-1][0], "Ohne Farbe")
        self.assertEqual(self.nodes("date"), [("2024", [1]), ("2023", [2]), ("Ohne Datum", [3])])
        self.assertEqual(self.nodes("date", source="vinyl")[-1], ("Ohne Kaufdatum", [3]))
        self.assertEqual(self.nodes("split"), [])

    def test_several(self):
        self.assertEqual([title for title, _kids in self.nodes("rating", "date")], ["Datum", "Bewertung"])

    def test_long_lists(self):
        many = [entry(i, ["House"], [f"2024-{i % 2 + 1:02d}-01" if i < 150 else "2023-01-01"],
                      "1994" if i % 2 else "1991-03-01") for i in range(160)] + [entry(200, ["Dub"], ["2024"])]
        self.assertEqual(sizes(al.source_nodes("library", many, ("genre", "split"))), [
            ("Dub", 1), ("House", [("2024", [("02 Februar", 75), ("01 Januar", 75)]), ("2023", 10)])])
        self.assertEqual(sizes(al.source_nodes("library", many, ("genre",))), [("Dub", 1), ("House", 160)])
        self.assertEqual(sizes(al.source_nodes("library", many, ("released", "split")))[0],
                         ("1990er", [("1994", 80), ("1991", 80)]))
        self.assertEqual(sizes(al.source_nodes("vinyl", many, ("date",))), [("2024", 151), ("2023", 10)])

    def test_no_single_step(self):
        """Eine Stufe mit nur einem Eintrag entfällt."""
        year = [entry(i, ["House"], [f"2024-{i % 2 + 1:02d}"]) for i in range(120)]
        self.assertEqual(sizes(al.source_nodes("library", year, ("genre", "split"))),
                         [("House", [("02 Februar", 60), ("01 Januar", 60)])])
        month = [entry(i, ["House"], ["2024-05"]) for i in range(120)]
        self.assertEqual(sizes(al.source_nodes("library", month, ("genre", "split"))), [("House", 120)])

    def test_groups_of(self):
        self.assertEqual(al.groups_of({}, "favorites"), ("genre", "split"))
        self.assertEqual(al.groups_of({"source_groups": {"vinyl": []}}, "vinyl"), ())
        self.assertEqual(al.groups_of({"source_groups": {"vinyl": ["rating", "date", "?"]}}, "vinyl"), ("date", "rating"))
        self.assertEqual(al.groups_of({"source_groups": "kaputt"}, "cd"), ("date", "split"))


if __name__ == "__main__":
    unittest.main()
