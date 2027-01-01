"""Versatz zwischen Rekordbox und GStreamer je nach Art der MP3 (mp3offset)."""
import os
import tempfile
import unittest

import mp3offset


def mp3(head=b"Info", encoder=b"LAME3.100", lame=False, rate=0, tag=b""):
    """Erstes Bild einer MP3 (320 kbit/s, Stereo). lame: mit gültiger Prüfsumme; rate: 0 = 44100, 1 = 48000 Hz."""
    frame = bytes((0xFF, 0xFB, 0xE0 | rate << 2, 0)) + bytes(32) + head + bytes((0, 0, 0, 15)) + bytes(112)
    frame += encoder.ljust(21, b"\0") + bytes((576 >> 4, 0)) + bytes(11)
    crc = 0
    for byte in frame:
        crc ^= byte
        for _bit in range(8):
            crc = crc >> 1 ^ (0xA001 if crc & 1 else 0)
    return tag + frame + (crc if lame else crc ^ 1).to_bytes(2, "big") + bytes(400)


class Offset(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = os.path.join(folder.name, "a.mp3")

    def offset(self, content, **options):
        with open(self.path, "wb") as file:
            file.write(content)
        os.utime(self.path, ns=(hash(content) & 0xFFFFFFFF, hash(content) & 0xFFFFFFFF))
        return round(mp3offset.offset_ms(self.path, **options), 1)

    def test_kinds(self):
        tag = b"ID3\3\0\0\0\0\2\0" + bytes(256)
        for content, expected in (
                (mp3(lame=True), 51), (mp3(lame=True, tag=tag), 51), (mp3(lame=True, rate=1), 46.9),
                (mp3(encoder=b"iTun"), 26.1), (mp3(head=b"Xing", encoder=b""), 26.1),
                (mp3(encoder=b"Lavc60", lame=True), 0), (mp3(head=bytes(4)), 0), (b"", 51)):
            self.assertEqual(self.offset(content), expected, content[:200])

    def test_setting_and_other_files(self):
        self.assertEqual(self.offset(mp3(encoder=b"iTun"), full=0), 0)
        self.assertEqual(self.offset(mp3(lame=True), full=60), 60)
        self.assertEqual(mp3offset.offset_ms("/gibt/es/nicht.mp3"), 51)
        self.assertEqual(mp3offset.offset_ms("/gibt/es/nicht.flac"), 0)


if __name__ == "__main__":
    unittest.main()
