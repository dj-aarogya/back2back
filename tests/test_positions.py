"""Positionen (A1, B2 …): Exemplar, Etikett, Titellisten von Discogs (erfundene Platten)."""
import io
import json
import unittest
import urllib.error

import discogstracks as dt
import labelrender
from models import Copy, Track


def entry(position, title, duration=0, artist=""):
    return [position, title, duration, artist]


def cache(*entries, rid="1"):
    return {rid: {"fetched": 0, "tracks": list(entries)}}


class Positions(unittest.TestCase):
    def setUp(self):
        self.count = 0

    def track(self, title, *copies, **more):
        self.count += 1
        return Track(self.count, title=title, copies=list(copies) or [Copy(format="vinyl", discogs_id="1")], **more)

    def match(self, tracks, lists, **more):
        result = dt.match(dt.releases_of(tracks), lists, **more)
        return {t.id: e.position for t, _c, e in result.sure}, [u.track.id for u in result.unclear], result

    def test_shown_position(self):
        track = self.track("t", Copy(format="vinyl", position="A1"), Copy(position="7"), number="5")
        self.assertEqual(track.copy_position, "A1")
        track.copies.reverse()
        track.update_summary()
        self.assertEqual(track.copy_position, "7")
        self.assertEqual(labelrender.track_fields(track)["number"], "A1")          # das Etikett klebt auf der Platte
        self.assertEqual(labelrender.track_fields(track, {"number": "file"})["number"], "5")
        track.copies = [Copy()]
        track.update_summary()
        self.assertEqual((track.copy_position, track.label_position()), ("5", "5"))
        track.number = "6"
        self.assertEqual(track.copy_position, "6")

    def test_stored_only_when_set(self):
        self.assertNotIn("position", Copy().to_dict())
        self.assertEqual(Copy.from_dict(Copy(position="B2").to_dict()).position, "B2")

    def test_titles(self):
        tracks = [self.track(t) for t in ("Night Tram (Original Mix)", "Depot - Klee Remix", "Café & Bar", "Nordlciht")]
        sure, unclear, _r = self.match(tracks, cache(
            entry("A1", "Night Tram"), entry("A2", "Night Tram (Dub)"), entry("B1", "Depot (Klee Remix)"),
            entry("B2", "Cafe And Bar"), entry("C1", "Nordlicht")))
        self.assertEqual((sure, unclear), ({1: "A1", 2: "B1", 3: "B2", 4: "C1"}, []))

    def test_other_mix_is_unclear(self):
        lists = cache(entry("A", "Tram (Dub)", 300), entry("B", "Tram (Live)", 400), entry("C", "Part 2"))
        self.assertEqual(self.match([self.track("Tram")], lists)[:2], ({}, [1]))
        self.assertEqual(self.match([self.track("Tram", duration=401)], lists)[0], {2: "B"})
        self.assertEqual(self.match([self.track("Part 1")], lists)[0], {})

    def test_untitled(self):
        lists = cache(entry("A1", "Untitled", 300), entry("A2", "Untitled", 360), entry("B1", "Untitled", 420))
        tracks = [self.track("Untitled", duration=361), self.track("Untitled", number="3"), self.track("Untitled")]
        sure, unclear, _r = self.match(tracks, lists)
        self.assertEqual((sure, unclear), ({1: "A2", 2: "B1"}, [3]))
        twice = [self.track("Untitled", number="1"), self.track("Untitled", number="1")]
        self.assertEqual(self.match(twice, lists)[0], {})                         # derselbe Titel für zwei Tracks

    def test_format_and_artist(self):
        lists = cache(entry("A1", "Tram", 0, "Lindt"), entry("A2", "Tram", 0, "Vahl"), entry("CD1-1", "Tram", 0, "Vahl"))
        self.assertEqual(self.match([self.track("Tram", artist="Vahl")], lists)[0], {1: "A2"})
        disc = self.track("Tram", Copy(format="cd", discogs_id="1"), artist="Vahl")
        self.assertEqual(self.match([disc], lists)[0], {2: "CD1-1"})

    def test_keeps_existing(self):
        track = self.track("Tram", Copy(format="vinyl", discogs_id="1", position="X"))
        lists = cache(entry("A1", "Tram"))
        self.assertEqual(self.match([track], lists)[2].kept, 1)
        sure = self.match([track], lists, replace=True)[2].sure
        self.assertEqual(dt.changes(sure), [])
        found = dt.changes(sure, replace=True)
        old = track.copies
        track.copies = [Copy(format="vinyl")]                                       # inzwischen im Editor ersetzt
        self.assertEqual(dt.changes(sure, replace=True), [])
        found[0].apply()
        self.assertEqual(old[0].position, "A1")


class Styles(unittest.TestCase):
    def test_changes(self):
        copy = Copy(format="vinyl", discogs_id="1")
        tracks = [Track(1, title="a", copies=[copy], tags="dub; Peak"), Track(2, title="b", copies=[copy], genre="Techno"),
                  Track(3, title="c", copies=[Copy(discogs_id="2"), copy])]
        lists = {"1": {"styles": ["Dub", "Deep House"], "tracks": []}, "2": {"styles": ["House"], "tracks": []}, "3": {"tracks": []}}
        self.assertEqual((dt.cached_styles(lists, "3"), dt.cached_styles(lists, "4")), (None, None))
        releases = dt.releases_of(tracks)
        found = dt.style_changes(releases, lists, "genre")
        self.assertEqual({c.track.id: c.new for c in found}, {1: "Dub; Deep House", 3: "Dub; Deep House; House"})
        for change in dt.style_changes(releases, lists, "tags", dt.spellings(tracks)):
            change.apply()
        self.assertEqual([t.tags for t in tracks], ["dub; Peak; Deep House", "dub; Deep House", "dub; Deep House; House"])
        self.assertEqual(dt.style_changes(releases, lists, "tags"), [])
        tracks[0].genre = "Ambient"                                                 # nach der Vorschau geändert
        found[0].apply()
        self.assertEqual((tracks[0].genre, tracks[1].genre), ("Ambient", "Techno"))


class Fetching(unittest.TestCase):
    def test_entries(self):
        found = dt.entries_of({"tracklist": [
            {"type_": "heading", "title": "Seite A", "position": ""},
            {"type_": "track", "position": "A1", "title": "Tram", "duration": "1:02:03",
             "artists": [{"name": "Lindt (2)", "anv": ""}, {"name": "Vahl", "anv": "O. Vahl"}]},
            {"type_": "index", "position": "", "title": "Suite", "sub_tracks": [
                {"type_": "track", "position": "B1.a", "title": "Teil", "duration": "x"}]}]})
        self.assertEqual([(e.position, e.title, e.duration, e.artist) for e in found],
                         [("A1", "Tram", 3723, "Lindt, O. Vahl"), ("B1.a", "Teil", 0, "")])
        self.assertEqual(dt.entries_of({"tracklist": None}), [])

    def fetch(self, answers, ids, token="geheim", known=None, **more):
        now, waits, requests = [0.0], [], []

        def wait(seconds):
            waits.append(seconds)
            now[0] += seconds

        def opener(request, timeout):
            requests.append(request)
            answer = answers.pop(0)
            if isinstance(answer, int):
                raise urllib.error.HTTPError(request.full_url, answer, "x", {}, io.BytesIO())
            return io.BytesIO(json.dumps({"styles": ["Dub"], "tracklist": [{"position": answer, "title": "t"}]}).encode())
        store, saved = known or {}, []
        client = dt.Client(token, wait, opener, lambda: now[0])
        try:
            missing = dt.fetch(ids, store, client, lambda *a: None, lambda: False, lambda: saved.append(len(store)), **more)
        except dt.DiscogsError as err:
            missing = str(err)
        return store, missing, waits, requests, saved

    def test_rate_and_missing(self):
        store, missing, waits, requests, saved = self.fetch(["A1", 404, 429, "B1"], ["1", "2", "3"])
        self.assertEqual((sorted(store), missing, saved), (["1", "3"], ["2"], [2]))
        self.assertEqual(waits, [1, 1, 60, 0])
        self.assertEqual(requests[0].get_header("Authorization"), "Discogs token=geheim")
        again = self.fetch([], ["1", "3"], known=store)
        self.assertEqual((again[1], again[3]), ([], []))                            # nichts doppelt abrufen

    def test_styles_missing_in_old_lists(self):
        old = {"1": {"fetched": 9e9, "tracks": [["A1", "t", 0, ""]]}}
        self.assertEqual(self.fetch([], ["1"], known=dict(old))[3], [])
        store = self.fetch(["A1"], ["1"], known=dict(old), styles=True)[0]
        self.assertEqual(dt.cached_styles(store, "1"), ["Dub"])
        self.assertEqual(self.fetch([], ["1"], known=store, styles=True)[3], [])

    def test_error_keeps_what_is_there(self):
        store, error, _w, _r, saved = self.fetch(["A1", 401], ["1", "2"])
        self.assertIn("Schlüssel", error)
        self.assertEqual((list(store), saved), (["1"], [1]))


if __name__ == "__main__":
    unittest.main()
