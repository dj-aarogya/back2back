"""Hauptquelle je Attribut (fieldsources, externalsync): wer überschreibt, was bleibt, was gemerkt wird."""
import unittest

import externalsync as ex
import fieldsources as fs
import importer
import mixxxdialog
from models import Copy, Cue, Track


def policy(source, table, ignore=None):
    return fs.Policy(fs.dump({**{f: "ours" for f in fs.ALL_FIELDS}, **table}, ignore or {}), source)


def new_copy(fmt, label, catalog):
    return Copy(format=fmt, label=label, catalog_number=catalog)


def record(kind="rekordbox", **values):
    return ex.Record(kind, 1, ext_id="9", **values)


def matched(track):
    return ex.MatchResult({1: (track, 99, "x")}, [], [])


def sync(track, rec, rules, shift=None, take=False):
    """Plant und wendet an: ([geänderte Felder], [(Grund, Feld) der gebliebenen], {andere Werte})."""
    changes, notes = ex.plan_rekordbox({1: rec}, matched(track), Cue.from_dict, rules, shift=shift,
                                       format_of=importer.format_from_tag, new_copy=new_copy)
    for agreed in notes["agreed"]:
        agreed()
    for change in changes:
        change.apply()
    if take:
        for kept in notes["kept"]:
            kept.change.apply()
    return ([c.kind for c in changes if c.kind != "id"],
            [(k.reason, k.change.kind) for k in notes["kept"]], notes["other"])


class TrackFields(unittest.TestCase):
    def setUp(self):
        self.rating = policy("rekordbox", {"rating": "rekordbox"})

    def test_primary_overwrites_until_changed_by_hand(self):
        track = Track(1, rating=3)
        self.assertEqual(sync(track, record(rating=4), self.rating)[0], ["rating"])
        self.assertEqual(track.rating, 4)
        self.assertEqual(sync(track, record(rating=4), self.rating), ([], [], {}))
        track.rating = 5
        self.assertEqual(sync(track, record(rating=4), self.rating), ([], [("hand", "rating")], {}))
        self.assertEqual(track.rating, 5)
        sync(track, record(rating=2), self.rating)                  # in der Quelle geändert: gilt wieder
        self.assertEqual(track.rating, 2)

    def test_kept_value_can_be_taken(self):
        track = Track(1, rating=3)
        sync(track, record(rating=2), self.rating)
        track.rating = 0
        self.assertEqual(sync(track, record(rating=2), self.rating, take=True)[1], [("hand", "rating")])
        self.assertEqual(track.rating, 2)

    def test_empty_source_deletes_nothing(self):
        track = Track(1, rating=2)
        self.assertEqual(sync(track, record(rating=0), self.rating), ([], [], {}))
        self.assertEqual(track.rating, 2)

    def test_agreement_is_remembered(self):
        track = Track(1, rating=4)
        self.assertEqual(sync(track, record(rating=4), self.rating)[0], [])
        track.rating = 1
        self.assertEqual(sync(track, record(rating=4), self.rating)[1], [("hand", "rating")])

    def test_other_sources_fill_only_empty_fields(self):
        track = Track(1, rating=1)
        self.assertEqual(sync(track, record(rating=4, genre="Techno"), policy("rekordbox", {})),
                         (["genre"], [], {"rating": 1}))
        self.assertEqual((track.rating, track.genre, track.seen), (1, "Techno", {}))

    def test_ignored_field(self):
        rules = policy("rekordbox", {}, {"rekordbox": ["genre"]})
        self.assertEqual(sync(Track(1), record(genre="Techno"), rules), ([], [], {}))

    def test_changing_the_primary_source_forgets(self):
        track = Track(1, rating=4)
        sync(track, record(rating=4), self.rating)
        track.rating = 5
        self.assertTrue(fs.forget_changed([track], {"rating": "traktor"}, {"rating": "rekordbox"}))
        self.assertEqual(sync(track, record(rating=4), self.rating)[0], ["rating"])

    def test_grid_cues_and_key(self):
        rules = policy("rekordbox", {"dj": "rekordbox", "musical_key": "rekordbox"})
        rec = record(bpm=128.0, grid=dict(offset=.1, bpm=128.0, downbeat=0), key="Am",
                     cues=[Cue("cue", 0, 1.0, None, "x", "#ff0000").to_dict()])
        track = Track(1)
        shift = lambda _track: -.026
        self.assertEqual(sync(track, rec, rules, shift)[0], ["tempo", "cues", "musical_key"])
        self.assertEqual((track.bpm, len(track.cues)), (128, 1))
        self.assertAlmostEqual(track.cues[0].start, .974, places=3)
        self.assertEqual(sync(track, rec, rules, shift), ([], [], {}))
        track.cues.append(Cue("cue", 1, 9.))
        track.musical_key = "8A"                                    # Am, nur anders geschrieben
        self.assertEqual(sync(track, rec, rules, shift), ([], [("hand", "cues")], {}))


class CopyFields(unittest.TestCase):
    def test_file_and_physical_are_separate(self):
        rules = policy("rekordbox", {"file.label": "rekordbox"})
        vinyl, file = Copy("vinyl", label="V"), Copy("file", label="F")
        track = Track(1, copies=[vinyl, file])
        self.assertEqual(sync(track, record(label="N"), rules), (["label"], [], {"label": 1}))
        self.assertEqual((vinyl.label, file.label), ("V", "N"))
        file.label = "H"
        self.assertEqual(sync(track, record(label="N"), rules)[1], [("hand", "label")])

    def test_replaced_copy_is_a_new_one(self):
        rules = policy("rekordbox", {"file.label": "rekordbox"})
        track = Track(1, copies=[Copy("file", label="F")])
        sync(track, record(label="N"), rules)
        track.copies[0] = Copy("file", label="H")
        self.assertEqual(sync(track, record(label="N"), rules)[0], ["label"])

    def test_two_pressings_stay_unless_alike(self):
        rules = policy("rekordbox", {"physical.label": "rekordbox"})
        a, b = Copy("vinyl", label="A"), Copy("vinyl", label="B")
        track = Track(1, copies=[a, b])
        self.assertEqual(sync(track, record(label="C"), rules), ([], [("copies", "label")] * 2, {}))
        self.assertEqual((a.label, b.label), ("A", "B"))
        b.label = "A"
        self.assertEqual(sync(track, record(label="C"), rules)[0], ["label"] * 2)

    def test_itunes_purchase(self):
        track = Track(1, copies=[Copy("file")])
        rec = record("itunes", composer="Vinyl", purchases=[("2020-01-02", "Laden")], favorite=True)
        changes, _notes = ex.plan_itunes({1: rec}, matched(track), policy("itunes", {}),
                                         format_of=importer.format_from_tag, new_copy=new_copy)
        for change in changes:
            change.apply()
        vinyl = [c for c in track.copies if c.format == "vinyl"]
        self.assertEqual([(c.date_purchased, c.merchant) for c in vinyl], [("2020-01-02", "Laden")])
        self.assertTrue(track.favorite)


class Settings(unittest.TestCase):
    def test_new_library(self):
        table, _ignore, conflicts = fs.derive({})
        self.assertEqual((table["rating"], table["dj"]), ("rekordbox", "ours"))
        self.assertFalse(conflicts)

    def test_old_settings_are_taken_over_once(self):
        settings = {"rekordbox_xml": "a", "rekordbox_xml_mtime": 1, "itunes_xml": "c",
                    "sync_itunes_modes": {"genre": "off", "label": "replace"}}
        fs.freeze(settings)
        self.assertIsNone(fs.freeze(settings))

    def test_two_way_options(self):
        old = {"sync_mixxx": {"prefer": "theirs", "fields": ["rating", "key"]}}
        options = mixxxdialog.saved_options(old)
        self.assertEqual(options["prefer"], "theirs")
        options["prefer"] = "ours"
        new = {}
        mixxxdialog.store_options(new, options, legacy=old)
        self.assertEqual(mixxxdialog.saved_options(new)["prefer"], "ours")
        self.assertEqual(mixxxdialog.saved_options(new)["prefer_fields"]["rating"], "theirs")


if __name__ == "__main__":
    unittest.main()
