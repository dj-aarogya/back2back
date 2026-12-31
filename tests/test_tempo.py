"""Tempo-Erkennung an künstlichen Rhythmen mit bekanntem Tempo und das Prüfprogramm tools/tempocheck.py."""
import os
import subprocess
import sys
import tempfile
import unittest
import wave
from types import SimpleNamespace
from urllib.parse import quote

import numpy as np

import analysis
from tools import tempocheck

SR = analysis.SR
# Schläge je Takt in 16teln: Bassdrum, Snare, Hi-Hat, Bass
HOUSE = ((0, 4, 8, 12), (4, 12), (2, 6, 10, 14), (2, 3, 6, 7, 10, 11, 14, 15))
AGAINST = ((0, 4, 8, 12), (), (2, 10), (0, 3, 6, 9, 12))        # Bass im Dreiviertel-Abstand gegen den Beat
BREAK = ((0, 2, 10, 11), (4, 7, 9, 12, 15), range(0, 16, 2), (0, 3, 10))


def rhythm(pattern, bpm, seconds=60, offset=0.2):
    rng = np.random.default_rng(1)
    t = np.arange(int(SR * 0.2)) / SR
    noise = rng.standard_normal(len(t))
    sounds = (np.sin(2 * np.pi * 55 * t) * np.exp(-t * 15), 0.5 * noise * np.exp(-t * 25),
              0.2 * np.diff(noise, append=0) * np.exp(-t * 80), 0.5 * np.sin(2 * np.pi * 90 * t) * np.exp(-t * 12))
    out = 0.005 * rng.standard_normal(int(SR * (seconds + 1)))
    step = 15.0 / bpm
    for bar in range(int((seconds - offset) / (16 * step))):
        for steps, sound in zip(pattern, sounds):
            for s in steps:
                i = int((offset + (bar * 16 + s) * step) * SR)
                out[i:i + len(sound)] += sound
    return (0.8 * out / np.abs(out).max()).astype(np.float32)


class Tempo(unittest.TestCase):
    def analyze(self, pattern, bpm):
        return analysis.analyze_samples(rhythm(pattern, bpm))["bpm"]

    def test_beat_between_two_frames(self):
        """Fiel der Beat zwischen zwei Bilder, kamen 2/3 oder die Hälfte des Tempos heraus (134,9 -> 89,7)."""
        for bpm in (118.4, 134.9, 138.2, 141.6):
            with self.subTest(bpm=bpm):
                self.assertAlmostEqual(self.analyze(HOUSE, bpm), bpm, delta=0.05)

    def test_rhythm_against_the_beat(self):
        for pattern, bpm in ((AGAINST, 118.4), (AGAINST, 134.9), (BREAK, 104.7), (BREAK, 125.0)):
            with self.subTest(bpm=bpm):
                self.assertAlmostEqual(self.analyze(pattern, bpm), bpm, delta=0.05)

    def test_fast_breaks(self):
        """Drum and Bass kam mit halbem Tempo heraus."""
        self.assertAlmostEqual(self.analyze(((0, 10), (4, 12), range(0, 16, 2), (0, 10)), 174), 174, delta=0.05)

    def test_beats_not_on_the_bass(self):
        """Ein Bass zwischen den Schlägen verschiebt das Raster nicht um einen halben Beat."""
        for pattern in (HOUSE, AGAINST):
            result = analysis.analyze_samples(rhythm(pattern, 128, offset=0.3))
            error = tempocheck.phase_error(result["offset"], 0.3, 128)
            self.assertLess(abs(error), 0.05, pattern)

    def test_silence_and_short(self):
        for samples in (np.zeros(SR * 3, np.float32), rhythm(HOUSE, 120, 2)):
            self.assertTrue(60 < analysis.analyze_samples(samples)["bpm"] < 190)


class Check(unittest.TestCase):
    def test_verdict(self):
        for bpm, expected in ((120.02, "genau"), (120.4, "knapp daneben"), (80, "2/3"), (60, "1/2"), (103, "anders")):
            self.assertEqual(tempocheck.verdict(bpm, 120, 300), expected)
        self.assertAlmostEqual(tempocheck.phase_error(0.49, 0.0, 120), -0.02)

    def test_moved_files(self):
        with tempfile.TemporaryDirectory() as folder:
            here = os.path.join(folder, "A.wav")
            open(here, "w", encoding="utf-8").close()
            grid = {"bpm": 120.0, "offset": 0.0, "downbeat": 0}

            def record(path, duration=200, grid=grid):
                return SimpleNamespace(path=path, duration=duration, grid=grid)
            todo, skipped = tempocheck.jobs(
                [record("/alt/a.wav"), record("/alt/weg.wav"), record(here, grid=None),
                 record(here, grid={**grid, "beats": [0, 1]}), record(here, 10)], [{"path": here, "duration": 201}])
            self.assertEqual((todo, list(skipped.values())), ([(here, grid)], [1, 1, 1, 1]))
            mp3 = os.path.join(folder, "B.MP3")                     # hier zählt Rekordbox später
            open(mp3, "w", encoding="utf-8").close()
            self.assertAlmostEqual(tempocheck.jobs([record(mp3)], [])[0][0][1]["offset"], -0.051)

    def test_mp3_kind(self):
        frame = bytes((0xFF, 0xFB, 0xE0, 0x00))
        lame = b"Info" + bytes((0, 0, 0, 15)) + bytes(112) + b"LAME3.100" + bytes(12) + bytes((576 >> 4, 0)) + bytes(13)
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "a.mp3")
            for content, expected in (
                    (frame + bytes(400), "44100 Hz, ohne Kopf"),
                    (frame + bytes(32) + lame + bytes(400), "44100 Hz, LAME, Vorlauf 576, Prüfsumme falsch"),
                    (frame + bytes(32) + b"Xing" + bytes(400), "44100 Hz, Kopf ohne Encoder"), (b"", "nicht erkannt")):
                for tag in (b"", b"ID3\3\0\0\0\0\2\0" + bytes(256)):
                    with open(path, "wb") as file:
                        file.write(tag + content)
                    self.assertEqual(tempocheck.mp3_kind(path), expected)

    @unittest.skipUnless(sys.platform == "linux", "braucht GStreamer aus dem System")
    def test_whole_run(self):
        """Der Aufruf im Terminal: nennt nur Zahlen, ändert nichts."""
        with tempfile.TemporaryDirectory() as folder:
            name = os.path.join(folder, "Geheimer Titel.wav")
            with wave.open(name, "wb") as file:
                file.setparams((1, 2, SR, 0, "NONE", ""))
                file.writeframes((rhythm(HOUSE, 134.9, 61) * 32767).astype("<i2").tobytes())
            xml = os.path.join(folder, "r.xml")
            with open(xml, "w", encoding="utf-8") as file:
                file.write('<DJ_PLAYLISTS><COLLECTION><TRACK TrackID="1" Name="x" TotalTime="62" '
                           f'Location="file://localhost{quote(name)}"><TEMPO Inizio="0.2" Bpm="134.90" Metro="4/4" '
                           'Battito="1"/></TRACK></COLLECTION></DJ_PLAYLISTS>')
            done = subprocess.run([sys.executable, tempocheck.__file__, "--xml", xml], capture_output=True, text=True,
                                  timeout=60, env={**os.environ, "HOME": folder, "XDG_DATA_HOME": folder})
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("1 Tracks geprüft, 0 nicht lesbar", done.stdout)
        self.assertRegex(done.stdout, r"genau +0 \(  0 %\) +1 \(100 %\)")
        self.assertRegex(done.stdout, r"neu \(Schläge\) +1 / 0 / 0")
        self.assertNotIn("Geheim", done.stdout)


if __name__ == "__main__":
    unittest.main()
