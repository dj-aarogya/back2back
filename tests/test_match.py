"""Zuordnung der Einträge aus iTunes, Rekordbox und Traktor zu den Tracks (externalsync.match)."""
import unittest

import externalsync as ex
import fieldsources as fs
import importer
from models import Copy, Track

ITUNES = "/Users/x/Music/iTunes/"


def track(track_id, path, album, duration=300, title="Song", artist="A", formats=("file",), **values):
    return Track(track_id, title=title, artist=artist, album=album, path=path, duration=duration,
                 date_added="2026-12-01", copies=[Copy(format=f) for f in formats], **values)


def rec(rid, path, album, duration=300, title="Song", artist="A", kind="itunes", date_added="2014-09-10", **values):
    return ex.Record(kind, rid, ext_id=f"P{rid}", path=path and ITUNES + path, title=title, artist=artist,
                     album=album, duration=duration, date_added=date_added, **values)


def match(tracks, records):
    r = ex.match(records, tracks)
    return ({rid: t.id for rid, (t, _s, _h) in r.matched.items()},
            {e.rid: [t.id for t in ts] for e, ts in r.ambiguous}, {e.rid: (t.id, why) for e, t, why in r.extras})


def apply(tracks, records):
    changes, _notes = ex.plan_itunes({r.rid: r for r in records}, ex.match(records, tracks), fs.Policy({}, "itunes"),
                                     format_of=importer.format_from_tag,
                                     new_copy=lambda f, l, c: Copy(format=f, label=l, catalog_number=c))
    for change in changes:
        change.apply()


class Match(unittest.TestCase):
    def test_file_type(self):
        """Neben der .aiff liegt in iTunes eine .mp3 mit anderen Angaben: Sie gibt nichts an den Track ab."""
        t = track(1, "/m/A/X/01 Song.aiff", "X")
        records = [rec(1, "A/X/01 Song.mp3", "X", composer="Vinyl", catalog_number="MP3", date_added="2010-01-01"),
                   rec(2, "A/X/01 Song.aiff", "X", composer="File", catalog_number="AIFF")]
        for order in (records, records[::-1]):
            self.assertEqual(match([t], order), ({2: 1}, {}, {1: (1, "anderer Dateityp")}))
        apply([t], records)
        self.assertEqual([(c.format, c.catalog_number) for c in t.copies], [("file", "AIFF")])
        self.assertEqual((t.date_added, t.itunes_id), ("2014-09-10", "P2"))
        self.assertEqual(ex.match(records, [t]).track_ids(), {1: 1, 2: 1})             # Playlists finden ihn
        both = [t, track(2, "/m/A/X/01 Song.mp3", "X")]
        self.assertEqual(match(both, records)[0], {1: 2, 2: 1})
        self.assertEqual(match([track(1, "/m/A/X/01 Song.flac", "X")], records[:1])[0], {1: 1})   # umgewandelt
        self.assertEqual(match([track(1, "/m/x.aif", "X")], records)[0], {2: 1})       # .aif wie .aiff

    def test_albums(self):
        records = [rec(1, "A/X/01 Song.aiff", "X"), rec(2, "A/Comp/07 Song.aiff", "Comp")]
        x, comp = track(1, "/m/a.aiff", "X"), track(2, "/m/b.aiff", "Comp")
        self.assertEqual(match([x, comp], records), ({1: 1, 2: 2}, {}, {}))
        self.assertEqual(match([x], records), ({1: 1}, {}, {2: (1, "anderes Album")}))
        self.assertEqual(match([x], records[1:]), ({}, {2: [1]}, {}))                  # nur mit Zustimmung
        self.assertEqual(match([track(1, "/m/a.aiff", "")], records[1:])[0], {2: 1})
        self.assertEqual(match([track(1, "/m/a.aiff", "Comp (Remastered)")], records[1:])[0], {2: 1})
        self.assertEqual(match([track(1, "/m/a.aiff", "Comp 2")], records[1:])[0], {})
        cd = track(1, "/m/CD1/07 Song.aiff", "Y")
        self.assertEqual(match([cd], [rec(2, "A/CD1/07 Song.aiff", "Comp")])[0], {})

    def test_same_song_on_two_discs(self):
        """Ein Album mit mehreren Tonträgern, ein Stück ist auf beiden: Disc und Track-Nr. entscheiden."""
        for places in ((("1", "1"), ("2", "1")), (("1", "1"), ("2", "5")), (("1", "1"), ("1", "9"))):
            tracks = [track(i, f"/m/{i}.aiff", "X", disc=d, number="0" + n) for i, (d, n) in enumerate(places, 1)]
            records = [rec(i, f"A/X/{d}-0{n} Song.aiff", "X", disc=d, number=n) for i, (d, n) in enumerate(places, 1)]
            self.assertEqual(match(tracks, records[::-1]), ({1: 1, 2: 2}, {}, {}), places)
            self.assertEqual(match(tracks[:1], records), ({1: 1}, {}, {2: (1, "doppelt")}), places)
        lone = track(1, "/m/1.aiff", "X", disc="1", number="4")                        # Disc nur hier eingetragen
        self.assertEqual(match([lone], [rec(1, "A/X/04 Song.aiff", "X", number="4")])[0], {1: 1})

    def test_wrong_id_is_corrected(self):
        records = [rec(1, "A/X/01 Song.aiff", "X"), rec(2, "A/Comp/07 Song.aiff", "Comp")]
        x, comp = track(1, "/m/a.aiff", "X", itunes_id="P2"), track(2, "/m/b.aiff", "Comp")
        self.assertEqual(match([x, comp], records)[0], {1: 1, 2: 2})
        result = ex.match(records[1:], [x, comp])
        self.assertEqual([t.id for t in result.stale], [1])
        apply([x, comp], records[1:])
        self.assertEqual((x.itunes_id, comp.itunes_id), ("", "P2"))

    def test_id_after_renaming(self):
        """Titel, Datei und Album hier geändert: Die Kennung hält, solange nichts besser passt."""
        t = track(1, "/m/neu.aiff", "Anders", itunes_id="P1", artist="B")
        self.assertEqual(match([t], [rec(1, "A/X/01 Song.aiff", "X")])[0], {1: 1})
        t = track(1, "/m/neu.aiff", "X", itunes_id="P1", title="Neu", duration=0)
        self.assertEqual(match([t], [rec(1, "A/X/01 Song.aiff", "X")])[0], {1: 1})

    def test_duplicates_in_the_library(self):
        """Zwei gleich gute Tracks: unklar; nach der Wahl hält die Kennung sie auseinander."""
        tracks = [track(1, "/m/a.aiff", "X"), track(2, "/m/b.aiff", "X")]
        records = [rec(1, "A/X/01 Song.aiff", "X")]
        self.assertEqual(match(tracks, records), ({}, {1: [1, 2]}, {}))
        tracks[1].itunes_id = "P1"
        self.assertEqual(match(tracks, records)[0], {1: 2})

    def test_same_file_twice(self):
        records = [rec(1, "A/X/01 Song.aiff", "X", purchases=[("2014-01-01", "Laden")]), rec(2, "A/X/01 Song.aiff", "X")]
        self.assertEqual(match([track(1, "/m/A/X/01 Song.aiff", "X")], records)[0], {1: 1, 2: 1})

    def test_length(self):
        t = track(1, "/m/a.aiff", "X", duration=340)
        self.assertEqual(match([t], [rec(1, "A/X/01 Song.aiff", "X")]), ({}, {1: [1]}, {}))
        two = [track(1, "/m/a.aiff", "X"), track(2, "/m/b.aiff", "X", duration=400)]     # zwei Fassungen
        self.assertEqual(match(two, [rec(1, "A/X/1.aiff", "X", 400), rec(2, "A/X/2.aiff", "X", 300)])[0], {1: 2, 2: 1})

    def test_only_album_artist(self):
        """Artist fehlt (hier oder dort), es gibt nur den Album-Interpreten."""
        r = rec(1, "V/X/03 Song.aiff", "X", artist="", album_artist="Label Crew", composer="Vinyl", catalog_number="V-1")
        t = track(1, "/m/c.aiff", "X", artist="", album_artist="Label Crew")
        self.assertEqual(match([t], [r])[0], {1: 1})
        apply([t], [r])
        self.assertEqual((t.artist, [(c.format, c.catalog_number) for c in t.copies]),
                         ("Label Crew", [("file", "V-1"), ("vinyl", "V-1")]))
        named = track(1, "/m/c.aiff", "X", artist="Label Crew")
        self.assertEqual(match([named], [r])[0], {1: 1})
        other = track(1, "/m/c.aiff", "X", artist="Jemand", album_artist="Label Crew")
        apply([other], [r])
        self.assertEqual(other.artist, "Jemand")

    def test_leftover_copies(self):
        """File-Exemplar vom Import, iTunes nennt nur Vinyl: wird angeboten, entfernt nur auf Wunsch."""
        def plan(t, composer, ignore=()):
            records = [rec(1, "A/X/01 Song.aiff", "X", composer=composer)]
            rules = fs.Policy(fs.dump(dict.fromkeys(fs.ALL_FIELDS, "ours"), {"itunes": set(ignore)}), "itunes")
            changes, notes = ex.plan_itunes({1: records[0]}, ex.match(records, [t]), rules,
                                            format_of=importer.format_from_tag, new_copy=lambda f, l, c: Copy(format=f))
            for change in changes:
                change.apply()
            return notes["leftover"]
        t = track(1, "/m/A/X/01 Song.aiff", "X", formats=("file", "cd"))
        t.copies[1].location = "Kiste 1"
        left = plan(t, "Vinyl")
        self.assertEqual([(i.copy.format, i.own) for i in left], [("file", False), ("cd", True)])
        self.assertEqual([c.format for c in t.copies], ["file", "cd", "vinyl"])
        left[0].change.apply()
        self.assertEqual([c.format for c in t.copies], ["cd", "vinyl"])
        self.assertEqual(plan(track(1, "/m/A/X/01 Song.aiff", "X"), ""), [])             # iTunes nennt nichts
        only = track(1, "/m/A/X/01 Song.aiff", "X")
        self.assertEqual(plan(only, "Vinyl", ["copies"]), [])                            # Vinyl käme nicht dazu
        ex._leftover(only, only.copies[0], ["vinyl"]).change.apply()
        self.assertEqual(len(only.copies), 1)                                            # nie das letzte

    def test_rekordbox_moved_files(self):
        """Veralteter und aktueller Eintrag zur selben Datei: der aktuelle Pfad gilt."""
        t = track(1, "/m/A/X/01 Song.aiff", "X")
        old = ex.Record("rekordbox", 1, "1", "/alt/01 Song.aiff", "Song", "A", "X", 300, rating=1)
        new = ex.Record("rekordbox", 2, "2", "/neu/A/X/01 Song.aiff", "Song", "A", "X", 300, rating=5)
        self.assertEqual(match([t], [old, new]), ({2: 1}, {}, {1: (1, "doppelt")}))

    def test_nothing_in_common(self):
        self.assertEqual(match([track(1, "/m/A/X/01 Song.aiff", "X")],
                               [rec(1, "B/Y/02 Lied.aiff", "Y", title="Lied", artist="B")]), ({}, {}, {}))
        self.assertEqual(match([track(1, "", "X", formats=("vinyl",))], [rec(1, "A/X/1.aiff", "X", 0)]), ({}, {}, {}))


if __name__ == "__main__":
    unittest.main()
