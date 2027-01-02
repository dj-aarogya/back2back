"""Kaufdaten, Exemplare und der Austausch im Netzwerk."""
import unittest

import merge3
import navidromeapi
import netsync
from models import Copy, Cue, Track


def copy(fmt, date="", status="owned"):
    return Copy(format=fmt, date_purchased=date, status=status)


class Dates(unittest.TestCase):
    ADDED = "2026-12-01"

    def track(self, *copies, path=""):
        return Track(1, title="t", path=path, date_added=self.ADDED, copies=list(copies))

    def test_acquisition_dates(self):
        for track, want in (
                (self.track(copy("vinyl")), []),                    # Tonträger ohne Kaufdatum: unbekannt
                (self.track(copy("file")), [self.ADDED]),           # Datei ohne Kaufdatum: hinzugefügt am
                (self.track(copy("vinyl", "2015"), copy("file"), path="/a"), ["2015"]),
                (self.track(copy("vinyl"), copy("file")), [self.ADDED]),
                (self.track(copy("vinyl"), path="/a"), [self.ADDED]),
                (self.track(copy("vinyl", "2015"), copy("cd", "2018")), ["2015", "2018"]),
                (self.track(copy("vinyl", "2015", "sold")), ["2015"]),
                (self.track(copy("vinyl", "2015", "sold"), copy("file")), [self.ADDED]),
                (self.track(copy("vinyl", "2015", "wanted")), []),
                (self.track(), [self.ADDED])):
            with self.subTest(copies=track.copies, path=track.path):
                self.assertEqual(track.acquisition_dates(), want)

    def test_copy_date(self):
        track = self.track(copy("vinyl"), copy("file"))
        self.assertEqual([track.copy_date(c) for c in track.copies], ["", self.ADDED])


class CopyIds(unittest.TestCase):
    def test_uid_only_when_needed(self):
        track = Track(1, copies=[Copy("vinyl")])
        self.assertNotIn("uid", track.copies[0].to_dict())
        track.copy_uid(track.copies[0])
        again = Copy.from_dict(track.copies[0].to_dict())
        self.assertEqual(again.uid, "1")
        self.assertEqual(again, Copy("vinyl"))                      # Kennung zählt beim Vergleich nicht
        self.assertEqual(Copy.from_dict(Copy("vinyl", discogs_id="5").to_dict()).discogs_id, "5")


class Network(unittest.TestCase):
    def test_older_state_without_new_fields(self):
        """Ein Stand aus einer älteren Version (ohne die neueren Felder) löscht sie hier nicht."""
        track = Track(1, copies=[Copy("vinyl")])
        track.copy_uid(track.copies[0])
        track.seen, track.tags, track.comment = {"rekordbox": {"rating": "x"}}, "A", "k"
        new = netsync.track_record(track, "")
        old = {k: v for k, v in new.items() if k not in ("seen", "tags", "comment")}
        state = lambda rec: {"tracks": {track.uid: rec}, "playlists": [], "settings": {}}
        plan = netsync.plan(state(new), state(old), state(new))
        netsync.apply_record(track, plan.pull.get(track.uid, {}), "")
        self.assertEqual((track.tags, track.comment, track.copies[0].uid), ("A", "k", "1"))
        self.assertTrue(track.seen)

    def test_changes_go_both_ways(self):
        track = Track(1, title="T", rating=1)
        base = netsync.track_record(track, "")
        state = lambda rec: {"tracks": {track.uid: rec}, "playlists": [], "settings": {}}
        plan = netsync.plan(state({**base, "rating": 4}), state({**base, "genre": "House"}), state(base))
        self.assertEqual(plan.pull[track.uid], {"genre": "House"})
        self.assertEqual(plan.push[track.uid], {"rating": 4})
        self.assertFalse(plan.conflicts)

    def test_conflict_follows_the_choice(self):
        self.assertEqual(merge3.decide(1, 2, 3, None, "ours"), (merge3.PUSH, True))
        self.assertEqual(merge3.decide(1, 2, 3, None, "theirs"), (merge3.PULL, True))
        self.assertEqual(merge3.decide(1, 2, 2), (None, False))

    def test_navidrome_ratings(self):
        states = {"s": {"starred": None, "userRating": 2}}
        plan = lambda *more: navidromeapi.plan_ratings({1: (False, 4)}, {1: "s"}, states, {1: (False, 3)}, *more)[0]
        self.assertEqual(plan(), {})
        self.assertEqual(plan((False, True)), {1: (False, 2)})

    def test_navidrome_one_direction(self):
        """Was wegen einer ausgeschalteten Richtung liegen bleibt, ist beim nächsten Mal wieder dabei."""
        states = {"s": {"starred": "x", "userRating": 3}}       # dort: Favorit gesetzt; hier: Sterne geändert
        plan = lambda base, **how: navidromeapi.plan_ratings({1: (False, 4)}, {1: "s"}, states, base, **how)
        self.assertEqual(plan({1: (False, 3)}), ({1: (True, 4)}, {}, {"s": 4}, {1: (True, 4)}))
        self.assertEqual(plan({1: (False, 3)}, pull=False), ({}, {}, {"s": 4}, {1: (False, 4)}))
        here, star, rate, base = plan({1: (False, 3)}, push=False)
        self.assertEqual((here, star, rate, base), ({1: (True, 4)}, {}, {}, {1: (True, 3)}))
        self.assertEqual(navidromeapi.plan_ratings({1: (True, 4)}, {1: "s"}, states, base)[2], {"s": 4})

    def test_prepared(self):
        """▥ ▼ in der Tabelle: meldet sich beim Zuweisen und auf Zuruf nach Änderungen in der Liste."""
        track, seen = Track(1, cues=[Cue("cue", 0, 1.0)]), []
        track.connect("notify::prepared", lambda t, _p: seen.append(t.prepared))
        self.assertEqual(track.prepared, 2)
        track.grid = {"bpm": 120.0, "offset": 0.0}
        track.grid = {"bpm": 121.0, "offset": 0.0}
        track.cues.clear()
        track.show_prepared()
        track.apply_changes({"grid": None})
        self.assertEqual(seen, [3, 1, 0])


if __name__ == "__main__":
    unittest.main()
