"""Anhören mit Klicks, genaues Dekodieren ab einer Stelle, Cues verschieben (ohne Fenster)."""
import os
import tempfile
import unittest
import wave

import numpy as np

import analysis
import beatgrid
from models import Cue

try:
    from gridpage import with_clicks
except (ImportError, RuntimeError):                  # ohne Anzeige
    with_clicks = None


class GridPage(unittest.TestCase):
    @unittest.skipIf(with_clicks is None, "braucht GTK")
    def test_clicks_on_the_beats(self):
        out = with_clicks(np.zeros(44100 * 3, dtype=np.float32), 10.0, beatgrid.make_constant(120, 0.1))
        loud = np.flatnonzero(np.abs(out) > 0.05)
        starts = [loud[0]] + [b for a, b in zip(loud, loud[1:]) if b - a > 2000]
        for at, beat in zip(starts, (10.1, 10.6, 11.1, 11.6, 12.1, 12.6)):
            self.assertAlmostEqual(10 + at / 44100, beat, delta=0.0005)
        self.assertEqual(len(starts), 6)
        with_clicks(np.zeros(100, dtype=np.float32), 0.099, beatgrid.make_constant(120, 0.1))   # Klick am Rand

    def test_decode_from_position(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "a.wav")
            samples = np.zeros(44100 * 10, dtype="<i2")
            samples[44100 * 5] = 30000
            with wave.open(path, "wb") as file:
                file.setparams((1, 2, 44100, 0, "NONE", ""))
                file.writeframes(samples.tobytes())
            part = analysis.decode_mono(path, 44100, start=4.2, length=2.0)
            self.assertEqual(len(part), 88200)
            self.assertAlmostEqual(int(np.argmax(np.abs(part))) / 44100, 0.8, delta=0.0002)
            self.assertAlmostEqual(len(analysis.decode_mono(path, 44100, start=9.0, length=60.0)) / 44100, 1.0, delta=0.01)
            self.assertEqual(len(analysis.decode_mono(path, 44100)), 441000)

    def test_unreadable_file(self):
        """Fehlt die Datei oder ist sie kein Ton, kommt ein Fehler (früher wartete das Dekodieren endlos)."""
        with tempfile.TemporaryDirectory() as folder:
            broken = os.path.join(folder, "kaputt.mp3")
            with open(broken, "w") as file:
                file.write("kein Ton")
            for path in (broken, os.path.join(folder, "fehlt.wav")):
                self.assertRaises(RuntimeError, analysis.decode_mono, path)

    def test_shift_cues(self):
        cues = [Cue(start=1.0), Cue(kind="loop", start=0.01, end=2.0, name="x")]
        moved = beatgrid.shifted_cues(cues, -0.02)
        self.assertEqual([(c.start, c.end, c.name) for c in moved], [(0.98, None, ""), (0.0, 1.98, "x")])
        self.assertEqual(cues[0].start, 1.0)


if __name__ == "__main__":
    unittest.main()
