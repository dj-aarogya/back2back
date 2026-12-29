"""Speichern in kleinen Stücken (smooth.write_json), damit der Ton dabei weiterläuft."""
import io
import json
import os
import tempfile
import unittest

import smooth
import storage


class Pieces(io.BytesIO):
    longest = 0

    def write(self, data):
        self.longest = max(self.longest, len(data))
        return super().write(data)


def written(data):
    file = Pieces()
    smooth.write_json(file, data)
    return json.loads(file.getvalue().decode("utf-8")), file.longest


class WriteJson(unittest.TestCase):
    def test_same_content(self):
        track = {"id": 1, "title": "Grün \"x\"\n€", "copies": [{"format": "file"}, {}], "grid": None, "bpm": 1.5}
        many = [dict(track, id=i) for i in range(200)]
        for data in ({}, {"a": {}, "b": [], "c": [[]]}, {"tracks": many, "settings": {"x": {"y": [1, {"z": ()}]}}},
                     {"n": {1: "Zahl als Schlüssel"}},
                     {"playlists": [{"children": [{"track_ids": list(range(500))}, {"track_ids": []}]}] * 3},
                     {"playlists": [{"title": str(i), "track_ids": list(range(i))} for i in range(120)]}):
            expected = json.loads(json.dumps(data))
            self.assertEqual(written({key: list(v) if isinstance(v, list) else v for key, v in data.items()})[0], expected)
            self.assertEqual(json.loads(json.dumps(data)), expected)          # darunter bleibt alles, wie es war

    def test_live_lists_stay(self):
        """storage.snapshot reicht Listen der Tracks selbst weiter."""
        tags, ids = [f"Tag {i}" for i in range(600)], list(range(700))
        written({"tracks": [{"tags": tags}], "sync": {"itunes": {"lists": {"favorites": ids}}}})
        self.assertEqual((len(tags), len(ids)), (600, 700))

    def test_small_pieces_and_freed(self):
        data = {"tracks": [{"title": "ü" * 200, "cues": [{"time": 1.0}] * 5} for _ in range(5000)],
                "sync": {"itunes": {"playlists": [{"children": [{"track_ids": list(range(40000))}]}], "lists": {}}}}
        _back, longest = written(data)
        self.assertLess(longest, 3 * smooth.JSON_CHUNK)
        self.assertEqual(data, {})


class Background(unittest.TestCase):
    def test_finish_reports(self):
        """finish() wartet und meldet den Fehler; ein gelungenes Speichern danach erledigt ihn."""
        with tempfile.TemporaryDirectory() as folder:
            saver = storage.BackgroundSaver()
            saver.save(os.path.join(folder, "fehlt", "x.json"), {"a": 1})
            with self.assertRaises(OSError):
                saver.finish()
            path = os.path.join(folder, "x.json")
            saver.save(path, {"a": 1})
            saver.finish()
            with open(path, encoding="utf-8") as file:
                self.assertEqual(json.load(file), {"a": 1})


if __name__ == "__main__":
    unittest.main()
