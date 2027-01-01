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
            ("Dub", 1), ("House", 160)])                            # Genres teilen sich nicht nach Jahren
        rated = [entry(e.track.id, dates=e.dates, rating=5) for e in many[:160]]
        self.assertEqual(sizes(al.source_nodes("library", rated, ("rating", "split"))), [
            ("5 Sterne", [("2024", [("02 Februar", 75), ("01 Januar", 75)]), ("2023", 10)])])
        self.assertEqual(sizes(al.source_nodes("library", rated, ("rating", "split"), 160)), [("5 Sterne", 160)])
        self.assertEqual(sizes(al.source_nodes("library", many, ("genre",))), [("Dub", 1), ("House", 160)])
        self.assertEqual(sizes(al.source_nodes("library", many, ("released", "split")))[0],
                         ("1990er", [("1994", 80), ("1991", 80)]))
        self.assertEqual(sizes(al.source_nodes("vinyl", many, ("date",))), [("2024", 151), ("2023", 10)])

    def test_no_single_step(self):
        """Eine Stufe mit nur einem Eintrag entfällt."""
        year = [entry(i, dates=[f"2024-{i % 2 + 1:02d}"], rating=5) for i in range(120)]
        self.assertEqual(sizes(al.source_nodes("library", year, ("rating", "split"))),
                         [("5 Sterne", [("02 Februar", 60), ("01 Januar", 60)])])
        month = [entry(i, dates=["2024-05"], rating=5) for i in range(120)]
        self.assertEqual(sizes(al.source_nodes("library", month, ("rating", "split"))), [("5 Sterne", 120)])

    def test_long_genre(self):
        """Ein langes Genre teilt sich nach den weiteren Genres; kein Track geht dabei verloren."""
        kinds = [["House", "Deep House"]] * 6 + [["dub", "house", "deep house"]] * 3 + [["House", "Rare"], ["House", "Odd"]] + [["House"]] * 4
        entries = [entry(i, genres, ["2024"]) for i, genres in enumerate(kinds)]
        entries.append(entries[0])                                  # zweites Exemplar desselben Tracks
        nodes = al.source_nodes("vinyl", entries, ("genre", "split"), 14)
        self.assertEqual(sizes(nodes), [("Deep House", 9), ("dub", 3), ("House", [
            ("Deep House", 9), ("dub", 3), ("Weitere Genres", 2), ("Nur House", 4)]), ("Odd", 1), ("Rare", 1)])
        self.assertEqual({tid for kid in nodes[2].children for tid in kid.ids}, set(range(15)))
        self.assertEqual(sizes(al.source_nodes("vinyl", entries, ("genre", "split"), 15))[2], ("House", 15))
        self.assertEqual(sizes(al.source_nodes("vinyl", entries, ("genre",), 14))[2], ("House", 15))
        # Jeder Track steht unter jedem seiner Genres, auch in „Weitere Genres“; ein einziges seltenes heißt beim Namen
        kinds = [["House", "Trance"], ["House", "Trance", "Techno"], ["House", "Techno", "Rare"]] + [["House", "Techno"]] * 9
        for last, rest in ((["House"], ("Rare", 1)), (["House", "Techno", "Odd"], ("Weitere Genres", 2))):
            entries = [entry(i, genres) for i, genres in enumerate(kinds + [last])]
            house = next(n for n in al.source_nodes("file", entries, ("genre", "split"), 10) if n.title == "House")
            found = sizes(house.children)
            self.assertIn(("Trance", 2), found)
            self.assertIn(("Techno", 11 + (len(last) > 1)), found)
            self.assertIn(rest, found)
        same = [entry(i, ["House", "Dub"]) for i in range(20)]      # nur ein Eintrag: keine Stufe
        self.assertEqual(sizes(al.source_nodes("vinyl", same, ("genre", "split"), 10)), [("Dub", 20), ("House", 20)])

    def test_limit_of(self):
        self.assertEqual([al.limit_of({"split_length": v}) for v in (None, "x", True, 250, 1, 1e9)],
                         [99, 99, 99, 250, 10, 5000])

    def test_groups_of(self):
        self.assertEqual(al.groups_of({}, "favorites"), ("genre", "split"))
        self.assertEqual(al.groups_of({"source_groups": {"vinyl": []}}, "vinyl"), ())
        self.assertEqual(al.groups_of({"source_groups": {"vinyl": ["rating", "date", "?"]}}, "vinyl"), ("date", "rating"))
        self.assertEqual(al.groups_of({"source_groups": "kaputt"}, "cd"), ("date", "split"))


if __name__ == "__main__":
    unittest.main()
