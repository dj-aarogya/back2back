"""tools/rastercheck.py: Raster aus der Zeit mit festen 51 ms werden erkannt und vom Abgleich berichtigt."""
import os
import tempfile
import unittest
from urllib.parse import quote

import externalsync as ex
from models import Track
from tests.test_mp3offset import mp3
from tools import rastercheck

SETTINGS = {"field_sources": {"dj": "rekordbox"}}


class Raster(unittest.TestCase):
    def test_old_offset(self):
        rows, tracks = [], []
        with tempfile.TemporaryDirectory() as folder:
            for i, (name, content) in enumerate((("Ohne", mp3(head=bytes(4))), ("Lame", mp3(lame=True))), 1):
                path = os.path.join(folder, name + ".mp3")
                with open(path, "wb") as file:
                    file.write(content)
                rows.append(f'<TRACK TrackID="{i}" Name="{name}" AverageBpm="128.00" Location="file://localhost{quote(path)}">'
                            '<TEMPO Inizio="0.200" Bpm="128.00" Metro="4/4" Battito="1"/></TRACK>')
                tracks.append(Track(i, title=name, path=path, bpm=128.0,
                                    grid={"bpm": 128.0, "offset": 0.149, "downbeat": 0}))
            xml = os.path.join(folder, "r.xml")
            with open(xml, "w", encoding="utf-8") as file:
                file.write(f"<DJ_PLAYLISTS><COLLECTION>{''.join(rows)}</COLLECTION></DJ_PLAYLISTS>")
            text = rastercheck.report(tracks, SETTINGS, ex.read_rekordbox(xml))
        self.assertIn("MP3, Versatz 0 ms: noch mit den alten 51 ms: 1\n", text)
        self.assertIn("MP3, Versatz 51 ms: liegt richtig: 1\n", text)
        self.assertIn("würde ändern: 1 Raster", text)
        self.assertNotIn("Lame", text)


if __name__ == "__main__":
    unittest.main()
