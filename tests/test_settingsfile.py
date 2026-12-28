"""Einstellungen exportieren und importieren (settingsfile.py)."""
import glob
import json
import os
import re
import tempfile
import unittest
from unittest import mock

import netsync
import settingsfile as sf

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class SettingsFile(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = os.path.realpath(folder.name)
        for name in ("HOME", "USERPROFILE"):
            patch = mock.patch.dict(os.environ, {name: self.home})
            patch.start()
            self.addCleanup(patch.stop)
        self.file = os.path.join(self.home, "e.json")

    def carry(self, source, target, chosen=None):
        """source exportieren, in target übernehmen; gibt die Gruppen zurück."""
        sf.write(self.file, source)
        groups = sf.plan(sf.read(self.file), target)
        sf.apply(target, groups, chosen)
        return {g.key: g for g in groups}

    def test_every_setting_is_sorted(self):
        """Jede Einstellung im Programm steht in GROUPS oder LOCAL, sonst fehlte sie still in der Datei."""
        found = set(netsync.SHARED_SETTINGS)
        for path in glob.glob(os.path.join(ROOT, "*.py")):
            with open(path, encoding="utf-8") as fh:
                text = fh.read()
            found |= set(re.findall(r'settings(?:\.get\(|\[|\.pop\(|\.setdefault\()"([a-z0-9_]+)"', text))
            for names, values in re.findall(r'^([A-Z_, ]*SETTING) *= *((?:"[a-z0-9_]+"(?:, *)?)+)', text, re.M):
                found |= set(re.findall(r'"([a-z0-9_]+)"', values))
        self.assertGreater(len(found), 80)
        self.assertEqual(found - set(sf.CHECKS) - set(sf.LOCAL), set())
        self.assertEqual(set(sf.CHECKS) & set(sf.LOCAL), set())

    def test_no_secrets(self):
        sf.write(self.file, {"discogs_token": "geheim1", "navidrome_auth": {"salt": "geheim2", "token": "geheim3"},
                             "navidrome_url": "https://ich:geheim4@musik.example/x", "theme": "dark"})
        with open(self.file, encoding="utf-8") as fh:
            text = fh.read()
        self.assertNotIn("geheim", text)
        self.assertIn("https://musik.example/x", text)

    def test_round_trip(self):
        source = {"theme": "dark", "shortcuts": {"stop": ["s"]}, "table": {"widths": {"title": 200}, "hidden": ["bpm"]},
                  "volume": 0.3, "field_sources": {"track.title": "mixxx"}, "deck_loop_beats": 0.5}
        target = {"text_scale": 125, "volume": 0.9, "discogs_token": "x"}
        self.carry(source, target)
        self.assertEqual(target["theme"], "dark")
        self.assertEqual(target["shortcuts"], source["shortcuts"])
        self.assertEqual(target["table"], source["table"])
        self.assertEqual((target["volume"], target["discogs_token"]), (0.9, "x"))
        self.assertNotIn("text_scale", target)                          # dort Vorgabe, also auch hier
        self.assertFalse(any(g.changes for g in self.carry(source, target).values()))

    def test_only_chosen(self):
        target = {}
        self.carry({"theme": "dark", "shortcuts": {"stop": ["s"]}}, target, ["shortcuts"])
        self.assertEqual(target, {"shortcuts": {"stop": ["s"]}})
        sf.write(self.file, {"theme": "dark"}, ["display"])
        self.assertEqual([g.key for g in sf.plan(sf.read(self.file), {})], ["display"])

    def test_paths(self):
        music, gone = os.path.join(self.home, "Musik", "DJ"), os.path.join(self.home, "weg")
        os.makedirs(music)
        source = {"library_folder": music, "copy_on_import": True, "mixxx_db": gone, "import_folder": ""}
        self.assertEqual(sf.collect(source)["paths"]["library_folder"], "~/Musik/DJ")
        target = {"import_folder": "/hier", "mixxx_db": "/hier.sqlite"}
        groups = self.carry(source, target)
        self.assertEqual(target["library_folder"], music)
        self.assertTrue(target["copy_on_import"])
        self.assertEqual((target["import_folder"], target["mixxx_db"]), ("/hier", "/hier.sqlite"))
        self.assertEqual(groups["paths"].missing, [gone])
        for folder in (gone, ""):                                       # ohne Basis-Pfad kein Kopieren und umgekehrt
            for copies in (True, False):
                target = {"library_folder": "/hier", "copy_on_import": not copies}
                self.carry({"library_folder": folder, "copy_on_import": copies}, target)
                self.assertEqual(target, {**target, "library_folder": "/hier", "copy_on_import": not copies})

    def test_merged(self):
        one, two = {"columns": [], "rows": 3}, {"columns": [], "rows": 5}
        target = {"inventory_locations": ["Regal"], "label_templates": {"A": one, "B": one}}
        self.carry({"inventory_locations": ["Keller"], "label_templates": {"B": two}}, target)
        self.assertEqual(target["inventory_locations"], ["Keller", "Regal"])
        self.assertEqual(target["label_templates"], {"A": one, "B": two})

    def test_login_belongs_to_server(self):
        auth = {"salt": "s", "token": "t"}
        target = {"navidrome_url": "https://a", "navidrome_user": "ich", "navidrome_auth": auth}
        self.carry({"navidrome_url": "https://a", "navidrome_user": "ich"}, target)
        self.assertEqual(target["navidrome_auth"], auth)
        self.carry({"navidrome_url": "https://b", "navidrome_user": "ich"}, target)
        self.assertNotIn("navidrome_auth", target)

    def test_bad_values(self):
        data = {"program": "back2back", "type": "settings", "format": 1, "settings": {
            "display": {"theme": "lila", "text_scale": "groß", "tooltips": "off", "expert_mode": 1},
            "neu": {"gibt_es_nicht": 1, "discogs_token": "x"}, "tables": {"table": {"widths": [1]}}, "kaputt": 3}}
        with open(self.file, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        self.assertEqual(sf.read(self.file), {"tooltips": "off"})

    def test_foreign_files(self):
        for text in ("", "[]", "{}", "kein json", '{"tracks": [], "settings": {}}', '{"program": "back2back"}',
                     '{"program": "back2back", "type": "settings", "format": 99, "settings": {}}'):
            with open(self.file, "w", encoding="utf-8") as fh:
                fh.write(text)
            with self.assertRaises(sf.SettingsError):
                sf.read(self.file)
        with open(self.file, "wb") as fh:
            fh.write(b"\xff\xfe\x00")
        with self.assertRaises(sf.SettingsError):
            sf.read(self.file)
        with self.assertRaises(sf.SettingsError):
            sf.read(os.path.join(self.home, "fehlt.json"))

    def test_keep_before(self):
        folder = os.path.join(self.home, "backups")
        os.makedirs(folder)
        for name in ("einstellungen-20200101-000000.json", "einstellungen-20200102-000000.json", "library-1.json"):
            open(os.path.join(folder, name), "w").close()
        path = sf.keep_before(folder, {"theme": "dark"}, 2)
        self.assertEqual(sorted(os.listdir(folder)),
                         ["einstellungen-20200102-000000.json", os.path.basename(path), "library-1.json"])
        self.assertEqual(sf.read(path)["theme"], "dark")


if __name__ == "__main__":
    unittest.main()
