"""Beatgrids aus Rekordbox mit Tempowechseln und das Tempo, dem Sync folgt."""
import unittest

import beatgrid
import beatsync
import externalsync as ex


def tempos(grid):
    """Tempo in Schritten von 50 ms über den ganzen Track."""
    end = grid["beats"][-1]
    return [beatsync.local_bpm(grid, i * 0.05) for i in range(int(end / 0.05))]


def old_import(sections, total):
    """So entstand das Raster bis 0.2.0-beta.4 (mit überzähligen Beats)."""
    beats = []
    for i, (start, bpm, _b) in enumerate(sections):
        end = sections[i + 1][0] if i + 1 < len(sections) else total
        n = 0
        while start + n * 60.0 / bpm < end - 1e-6:
            beats.append(start + n * 60.0 / bpm)
            n += 1
    return beatgrid.make_dynamic(beats)


class RekordboxTempo(unittest.TestCase):
    # 142 BPM, dann 150: Der Abschnitt ist (gerundet) 64 Beats lang, der nächste beginnt 3 ms zu spät
    SECTIONS = [(0.1, 142.0, 1), (round(0.1 + 64 * 60 / 142.0, 3) + 0.003, 150.0, 1)]

    def test_no_jump_before_a_tempo_change(self):
        grid = ex.grid_from_tempos(self.SECTIONS, 60.0)
        found = tempos(grid)
        self.assertGreater(min(found), 141.0)
        self.assertLess(max(found), 151.0)
        self.assertAlmostEqual(grid["beats"][64], self.SECTIONS[1][0], places=3)

    def test_old_import_did_jump(self):
        gaps = [b - a for a, b in zip(*(lambda b: (b, b[1:]))(old_import(self.SECTIONS, 60.0)["beats"]))]
        self.assertLess(min(gaps), 0.01)

    def test_analysed_beat_by_beat(self):
        """Dynamische Analyse: ein Eintrag je Beat oder Takt, alles auf ms und 0,01 BPM gerundet."""
        for step in (1, 4):
            t, sections, i = 0.2, [], 0
            while t < 60:
                bpm = 142.0 + 1.5 * ((i // 40) % 2) + 0.3 * (i % 3)
                sections.append((round(t, 3), round(bpm, 2), i * step % 4 + 1))
                t += step * 60 / bpm
                i += 1
            grid = ex.grid_from_tempos(sections, 61.0)
            found = tempos(grid)
            self.assertGreater(min(found), 141.0, step)
            self.assertLess(max(found), 145.5, step)
            beats = grid["beats"]
            for n, (start, _bpm, _b) in enumerate(sections):
                self.assertAlmostEqual(beats[n * step], start, places=2)

    def test_uneven_seam_keeps_the_count(self):
        """Der neue Abschnitt beginnt mitten zwischen zwei Beats: Die Zählzeit entscheidet, wie viele es sind."""
        period = 60 / 140.0
        for beats, start_beat in ((8.5, 1), (8.5, 2)):
            sections = [(0.0, 140.0, 1), (beats * period, 120.0, start_beat)]
            grid = ex.grid_from_tempos(sections, 20.0)
            index = min(range(len(grid["beats"])), key=lambda i: abs(grid["beats"][i] - beats * period))
            self.assertEqual(index, 8 if start_beat == 1 else 9)
            found = tempos(grid)
            self.assertTrue(all(abs(b - 140) < 1 or abs(b - 120) < 1 for b in found), (min(found), max(found)))

    def test_constant_stays_constant(self):
        self.assertFalse(beatgrid.is_dynamic(ex.grid_from_tempos([(0.1, 128.0, 1), (30.1, 128.0, 1)], 60)))

    def test_repair_of_grids_already_imported(self):
        for seam in (0.003, 0.05, 0.15):
            sections = [(0.1, 142.0, 1), (round(0.1 + 64 * 60 / 142.0, 3) + seam, 150.0, 1)]
            broken = old_import(sections, 60.0)
            fixed = beatgrid.without_extra_beats(broken)
            self.assertEqual(len(broken["beats"]) - len(fixed["beats"]), 1)
            self.assertIs(beatgrid.without_extra_beats(fixed), fixed)
            self.assertEqual(len(fixed["beats"]), len(ex.grid_from_tempos(sections, 60.0)["beats"]))
        double = beatgrid.make_dynamic([0, .5, 1, 1.5, 1.75, 2, 2.25, 2.5])       # halbe Beat-Längen: echt
        self.assertIs(beatgrid.without_extra_beats(double), double)


if __name__ == "__main__":
    unittest.main()
