"""Sync mit dynamischen Rastern: Messfehler einzelner Beats fallen kaum ins Gewicht, echte Tempowechsel bleiben."""
import unittest

import numpy as np

import beatsync


def beats(bpm):
    """Beatzeiten zu den Tempi der einzelnen Beats."""
    return 0.4 + np.concatenate(([0.0], np.cumsum(60.0 / np.asarray(bpm, float))))


class Steady(unittest.TestCase):
    def check(self, true, noise, limit):
        for seed in range(5):
            measured = [round(float(t), 3) for t in true + np.random.default_rng(seed).normal(size=len(true)) * noise / 1000]
            off = np.abs(np.array(beatsync.smoothed(measured)) - true) * 1000
            self.assertLess(off.max(), limit)
            self.assertLess(np.sqrt((off ** 2).mean()), 0.5 * noise + 0.4)

    def test_noise(self):
        self.check(beats(np.full(400, 128.0)), 3, 5)
        self.check(beats(np.full(400, 128.0)), 8, 14)

    def test_drifting_tempo(self):
        true = beats(120 + 3 * np.sin(np.arange(400) / 40))
        self.check(true, 3, 7)
        self.check(true, 0, 1)

    def test_tempo_jump(self):
        true = beats(np.r_[np.full(100, 120.0), np.full(100, 126.0)])
        off = np.abs(np.array(beatsync.smoothed([round(float(t), 3) for t in true])) - true)
        self.assertLess(off.max(), 0.002)

    def test_seam(self):
        """Ein einzelner halber Beat: Davor und danach bleibt alles, wo es ist."""
        gaps = np.full(200, 0.5)
        gaps[90] = 0.25
        true = np.cumsum(gaps)
        self.assertLess(np.abs(np.array(beatsync.smoothed(true.tolist())) - true).max(), 0.001)

    def test_looped(self):
        grid = {"bpm": 120.0, "offset": 0.1}
        for length, beats in ((2.0, 4), (1.992, 4), (0.252, 0.5), (0.75, 1.5), (0.0625, 0.125)):
            own, found = beatsync.looped(grid, (4.1, 4.1 + length), 4.2)
            self.assertEqual(found, beats)
            self.assertAlmostEqual(beatsync.beat_phase(own, 4.1), 8)
            self.assertAlmostEqual(beatsync.beat_phase(own, 4.1 + length), 8 + beats)
        self.assertIsNone(beatsync.looped(grid, (4.1, 4.78), 4.2)[1])
        self.assertEqual(beatsync.looped(grid, (4.1, 6.1), 3.0), (grid, 0))       # noch davor
        self.assertEqual(beatsync.looped(grid, None, 3.0), (grid, 0))
        for jumps, step in (((0, 0), 1), ((4, 2), 1), ((1, 0.5), 0.5), ((0, 1.5), 0.5), ((0.25, 4), 0.25)):
            self.assertEqual(beatsync.seam_step(*jumps), step)

    def test_cached_and_constant(self):
        constant = {"bpm": 120.0, "offset": 0.1}
        self.assertIs(beatsync.steady(constant), constant)
        self.assertIsNone(beatsync.steady(None))
        grid = {"bpm": 120.0, "offset": 0.1, "beats": [i / 2 for i in range(50)]}
        self.assertIs(beatsync.steady(grid), beatsync.steady(grid))
        self.assertIsNot(beatsync.steady(grid), beatsync.steady({**grid, "beats": list(grid["beats"])}))


if __name__ == "__main__":
    unittest.main()
