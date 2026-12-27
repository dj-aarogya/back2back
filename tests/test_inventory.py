"""Inventar: Exemplar-Einträge der Tracks zu Album-Exemplaren zusammenfassen."""
import unittest

import inventory
from models import Copy, Track

FULL = {"label": "L", "catalog_number": "C1"}


def units(*copies, album="X"):
    """copies: je Track eine Liste von Exemplaren; Rückgabe: [(Format, Kat.-Nr., Tracktitel)]."""
    tracks = [Track(i, title=str(i), artist="A", album=album, album_artist="A",
                    copies=[Copy(**{"format": "vinyl", **values}) for values in found])
              for i, found in enumerate(copies, 1)]
    return [(u.format, u.value("catalog_number") or "", "".join(t.title for t in u.tracks), u)
            for u in inventory.build_units(tracks)]


def short(*copies):
    return sorted(u[:3] for u in units(*copies))


class Units(unittest.TestCase):
    def test_release_dates_do_not_split(self):
        self.assertEqual(short([{**FULL, "date_released": "1999"}], [{**FULL, "date_released": "2001"}], [FULL]),
                         [("vinyl", "C1", "123")])

    def test_gaps_do_not_split(self):
        self.assertEqual(short([FULL], [{"label": "L"}], [{"catalog_number": "c1 "}], [{}]), [("vinyl", "C1", "1234")])
        self.assertEqual(short([{}], [FULL]), [("vinyl", "C1", "12")])
        self.assertEqual(short([{}], [{}]), [("vinyl", "", "12")])

    def test_catalog_numbers_split(self):
        other = {"label": "L", "catalog_number": "C2"}
        self.assertEqual(short([FULL], [other]), [("vinyl", "C1", "1"), ("vinyl", "C2", "2")])
        self.assertEqual(short([FULL], [other], [{"label": "L"}]),                # offen, zu welchem es gehört
                         [("vinyl", "", "3"), ("vinyl", "C1", "1"), ("vinyl", "C2", "2")])

    def test_formats_and_status(self):
        cd = {**FULL, "format": "cd"}
        self.assertEqual(short([FULL, cd], [FULL, cd], [cd]), [("cd", "C1", "123"), ("vinyl", "C1", "12")])
        self.assertEqual(len(units([FULL], [{**FULL, "status": "sold"}])), 2)

    def test_two_equal_copies(self):
        self.assertEqual(short([FULL, FULL], [FULL, FULL], [FULL]), [("vinyl", "C1", "12"), ("vinyl", "C1", "123")])
        self.assertEqual(sorted(u[3].index for u in units([FULL, FULL], [FULL, FULL])), [0, 1])
        self.assertEqual(short([FULL, {}]), [("vinyl", "", "1"), ("vinyl", "C1", "1")])

    def test_two_pressings(self):
        """Gleiche Katalognummer, zwei Pressungen an jedem Track: nach dem Datum, egal in welcher Reihenfolge."""
        old, new = {**FULL, "date_released": "1999"}, {**FULL, "date_released": "2015"}
        for tracks in ([old, new], [new, old]), ([old], [new, old], [new]):
            found = {frozenset(c.date_released for c in u[3].copies) for u in units(*tracks)}
            self.assertEqual(found, {frozenset(["1999"]), frozenset(["2015"])})

    def test_every_entry_once(self):
        import random
        rng = random.Random(3)
        for _round in range(300):
            copies = [[{"format": rng.choice(("vinyl", "cd")), "label": rng.choice(("", "L", "M")),
                        "catalog_number": rng.choice(("", "C1", "C2")), "date_released": rng.choice(("", "1999", "2015"))}
                       for _ in range(rng.randint(0, 3))] for _ in range(rng.randint(1, 6))]
            found = [u[3] for u in units(*copies)]
            self.assertEqual(sum(len(u.copies) for u in found), sum(map(len, copies)))
            for unit in found:
                self.assertEqual(len({id(t) for t in unit.tracks}), len(unit.tracks))
                self.assertTrue(all(any(c is own for own in t.copies) for t, c in zip(unit.tracks, unit.copies)))
                for name in ("label", "catalog_number"):
                    self.assertLessEqual(len({getattr(c, name) for c in unit.copies} - {""}), 1)


if __name__ == "__main__":
    unittest.main()
