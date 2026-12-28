"""Einrichtungs-Assistent: welche Einstellungen er setzt (firstrun.py)."""
import unittest

import fieldsources
import firstrun


class Values(unittest.TestCase):
    def test_medium_only_when_chosen(self):
        first = firstrun.values("vinyl", [])
        self.assertEqual((first["default_format"], first["hidden_sources"]), ("vinyl", ["cd", "cassette"]))
        for settings in ({"medium": "vinyl"}, {"medium": "vinyl", "hidden_sources": ["gone"]}):
            self.assertNotIn("hidden_sources", firstrun.values("vinyl", [], settings=settings))
        self.assertNotIn("default_format", firstrun.values("both", [], settings={"hidden_sources": []}))
        self.assertEqual(firstrun.values("digital", [], settings={"medium": "vinyl"})["default_format"], "file")

    def test_main_source(self):
        for source in ("ours", *firstrun.MAIN_SOURCES):
            settings = fieldsources.dump(fieldsources.only(source), {})
            self.assertEqual(firstrun.main_source(settings), source)
        settings["field_sources"]["title"] = "rekordbox"
        self.assertIsNone(firstrun.main_source(settings))


if __name__ == "__main__":
    unittest.main()
