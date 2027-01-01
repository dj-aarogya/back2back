"""Datei-Tags neu einlesen (tagsync) mit echten Audiodateien; braucht ffmpeg und mutagen."""
import os
import shutil
import subprocess
import tempfile
import unittest

import covers
import externalsync as ex
import fieldsources as fs
import importer
import tagrules
import tagsync
from tests.test_covers import png

try:
    import mutagen
    import mutagen.flac
except ImportError:
    mutagen = None

PNG = png(4)
PRIMARY = ("rating", "title", "genre", "artists", "physical.label", "musical_key")


@unittest.skipUnless(mutagen and shutil.which("ffmpeg"), "braucht ffmpeg und mutagen")
class FileTags(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name
        importer._register_id3_keys()
        self.addCleanup(tagrules.use, {})
        self.files = [self.sound(n) for n in ("a.mp3", "b.flac", "c.wav", "d.m4a", "e.aiff")]
        self.broken = os.path.join(self.folder, "x.mp3")
        with open(self.broken, "w", encoding="utf-8") as file:
            file.write("nix")
        self.tag(self.files[0], title="T", artist="A", genre=["House", "Techno"], date="1999-05",
                 grouping="Lab", initialkey="Am", composer="Vinyl", composersort="Bach, Johann")
        self.tag(self.files[1], title="F", artist="B", artists=["B", "C"], rating="4")
        self.settings = fs.dump({**{f: "ours" for f in fs.ALL_FIELDS},
                                 **{f: fs.FILE_TAGS for f in PRIMARY}}, {})
        self.tracks = importer.import_paths(self.files + [self.broken], {}).new

    def sound(self, name):
        path = os.path.join(self.folder, name)
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=d=1", path], check=True)
        return path

    @staticmethod
    def tag(path, **tags):
        file = mutagen.File(path, easy=True)
        if file.tags is None:
            file.add_tags()
        for name, value in tags.items():
            file[name] = value
        file.save()

    @staticmethod
    def free(path, **fields):
        """Eigene Felder als TXXX, wie Audacity sie in MP3, AIFF und WAV schreibt."""
        from mutagen.id3 import TXXX
        file = mutagen.File(path)
        if file.tags is None:
            file.add_tags()
        for name, value in fields.items():
            file.tags.add(TXXX(encoding=1, desc=name, text=[value]))
        file.save(v2_version=3)

    def read(self, state=None):
        by_id = {t.id: t for t in self.tracks}
        records, stamps, unchanged, problems = tagsync.read(
            [(t.id, t.uid, t.path) for t in self.tracks], state)
        changes, notes = ex.plan_tags(
            records, ex.MatchResult({i: (by_id[i], 99, "") for i in records}, [], []),
            fs.Policy(self.settings, fs.FILE_TAGS))
        for agreed in notes["agreed"]:
            agreed()
        for change in changes:
            change.apply()
        return changes, notes, stamps, unchanged, problems

    def test_fresh_import_agrees_with_the_tags(self):
        changes, notes, _stamps, _unchanged, problems = self.read()
        self.assertEqual((changes, notes["kept"], notes["other"], len(problems)), ([], [], {}, 1))

    def test_label_and_catalog_number_only_on_request(self):
        copies = lambda: [(c.format, c.status, c.label, c.catalog_number) for c in self.tracks[0].copies]
        self.assertEqual(copies(), [("file", "owned", "", "")])              # der Komponist ist kein Format
        state = tagsync.rules(self.settings)
        tagrules.use({"grouping_label": True, "comment_catalog": True})
        self.assertNotEqual(tagsync.rules(self.settings), state)              # liest auch unveränderte Dateien neu
        self.read()
        self.assertEqual(copies(), [("file", "owned", "Lab", "")])
        self.assertEqual(tagrules.catalog_number("\n CAT 1 \nmehr"), "CAT 1")

    def test_own_label_tags(self):
        """Label und Katalognummer aus ihren eigenen Tags, in jedem Format; sie gehen Gruppierung und Kommentar vor."""
        from mutagen.id3 import TPUB
        mp3, flac, wav, m4a, aiff = self.files
        self.tag(mp3, organization="Warp")
        self.free(mp3, CATALOGNUMBER="WAP 1", LABEL="Freifeld", ALBUMARTIST="Freifeld")
        self.tag(flac, label=["[no label]"], publisher="Ninja", catalognumber="[none]")
        self.tag(m4a, label="Planet Mu", catalognumber="ZIQ 3")
        for path in (wav, aiff):
            file = mutagen.File(path)
            if file.tags is None:
                file.add_tags()
            file.tags.add(TPUB(encoding=3, text=["Hyperdub"]))
            file.save()
            self.free(path, CATALOGNUMBER="HDB 4")
        tagrules.use({"grouping_label": True})
        found = [(p.get("label"), p.get("catalog_number")) for p, _ok in map(importer.read_tags, self.files)]
        self.assertEqual(found, [("Warp", "WAP 1"), ("Ninja", None), ("Hyperdub", "HDB 4"), ("Planet Mu", "ZIQ 3"),
                                 ("Hyperdub", "HDB 4")])
        self.read()                                                         # auch in eine vorhandene Mediathek
        self.assertEqual([(c.label, c.catalog_number) for c in self.tracks[0].copies], [("Warp", "WAP 1")])

    def test_free_text_fields(self):
        """Label und Album-Interpret aus Audacity stehen in Freifeldern; ein leeres Feld zählt nicht."""
        mp3, _flac, wav, _m4a, aiff = self.files
        for path in (mp3, wav, aiff):
            self.free(path, ALBUMARTIST="Various Artists", Label="Hyperdub", CATALOGNUMBER="", MEDIA="Vinyl")
            props = importer.read_tags(path)[0]
            self.assertEqual((props["album_artist"], props["label"], props.get("catalog_number")),
                             ("Various Artists", "Hyperdub", None))
        self.tag(mp3, albumartist="Echt")
        self.assertEqual(importer.read_tags(mp3)[0]["album_artist"], "Echt")

    def test_no_cover_outside_the_managed_folder(self):
        """cover.png entsteht nur im Basis-Pfad; sonst kommt das Bild in die eigene Ablage."""
        covers.set_store(os.path.join(self.folder, "ablage"))
        self.addCleanup(covers.set_store, "")
        file = mutagen.File(self.files[1])
        picture = mutagen.flac.Picture()
        picture.data, picture.type, picture.mime = PNG, 3, "image/png"
        file.add_picture(picture)
        file.save()
        beside = os.path.join(self.folder, "cover.png")
        base = os.path.join(self.folder, "basis")
        result = importer.import_paths([self.files[1]], {}, library_folder=base)
        self.assertEqual((result.covers, result.new[0].cover), (1, ""))
        self.assertTrue(result.new[0].cover_path().startswith(base))
        self.assertFalse(os.path.exists(beside))
        blocked = os.path.join(self.folder, "datei")
        with open(blocked, "w", encoding="utf-8"):
            pass
        result = importer.import_paths([self.files[1]], {}, library_folder=os.path.join(blocked, "x"))
        self.assertEqual((result.covers, len(result.problems)), (1, 1))
        for options in ({"cover_base": base}, {}):
            track = importer.import_paths([self.files[1]], {}, **options).new[0]
            with open(track.cover_path(), "rb") as file:
                self.assertEqual(file.read(), PNG)
        self.assertFalse(os.path.exists(beside))
        self.assertEqual(os.listdir(covers.store_folder()), [track.cover])          # gleiche Bilder nur einmal

    def test_only_changed_files_are_read(self):
        stamps = self.read()[2]
        path = os.path.join(self.folder, "stand.json")
        tagsync.save_state(path, self.settings, stamps)
        self.assertEqual(self.read(tagsync.load_state(path, self.settings))[3], 5)
        self.assertEqual(tagsync.load_state(
            path, {**self.settings, "field_ignore": {fs.FILE_TAGS: ["genre"]}}), {})  # andere Regeln: alles neu

        self.tag(self.files[0], title="Ein neuer Titel", genre=["House"], artist="Neu")
        self.tracks[1].rating = 2
        self.assertEqual(self.read(stamps)[3], 4)
        first = self.tracks[0]
        self.assertEqual((first.title, first.genre, first.artist), ("Ein neuer Titel", "House", "A"))
        self.assertEqual([k.change.kind for k in self.read()[1]["kept"]], ["rating"])

    def test_missing_title_tag_changes_nothing(self):
        self.tracks[2].title = "von Hand"
        self.assertEqual(self.read()[0], [])
        self.assertEqual(self.tracks[2].title, "von Hand")


if __name__ == "__main__":
    unittest.main()
