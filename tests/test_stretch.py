"""Tempo-Stufe: Schläge sitzen im Takt, gehaltene Töne bleiben sauber (stretch.py)."""
import unittest

import numpy as np

from stretch import RATE, Stretcher

NOTES = [f * k for f in (220, 277.2, 329.6) for k in range(1, 7)]
T = np.arange(RATE * 10) / RATE
CHORD = sum(np.sin(2 * np.pi * f * T + i) / (i % 6 + 1) for i, f in enumerate(NOTES))
CHORD *= 0.35 / np.abs(CHORD).max()
BASS = 0.3 * sum(np.sin(2 * np.pi * 55 * k * T) / k for k in (1, 2, 3))
NOISE = np.diff(np.random.default_rng(1).standard_normal(577)) * np.exp(-np.arange(576) / 96)
HIT = NOISE / np.abs(NOISE).max()


def played(samples, rates, block=1024):
    """samples (mono) gestreckt; rates: {Stelle am Eingang (Samples): Tempo}."""
    stretcher, out, samples = Stretcher(), [], np.column_stack((samples, samples)).astype(np.float32)
    places = sorted(rates)
    for start, end in zip(places, places[1:] + [len(samples)]):
        stretcher.set_rate(rates[start])
        out += [stretcher.process(samples[i:min(i + block, end)]) for i in range(start, end, block)]
    return np.concatenate(out + [stretcher.drain()])[:, 0]


def beats(bed):
    """(Ton, Stellen): Kick auf jedem Beat, leise Hi-Hat dazwischen, 124 BPM."""
    sound, places, t = bed.copy(), [], np.arange(RATE // 5) / RATE
    kick = 0.55 * np.sin(2 * np.pi * 52 * t) * np.exp(-t * 18)
    for n, at in enumerate(np.arange(0.35, 9.5, 30 / 124)):
        i = int(at * RATE)
        places.append(i)
        sound[i:i + len(HIT)] += HIT * (0.12 if n % 2 else 0.25)
        if n % 2 == 0:
            sound[i:i + len(kick)] += kick
    return sound, places


def shifts(out, expected):
    """Abstand der Schläge von ihrer Stelle, in ms."""
    found, reach = [], RATE // 25
    for place in expected:
        near = np.diff(out[int(place) - reach:int(place) + reach + len(HIT)])
        found.append((int(np.argmax(np.correlate(near, np.diff(HIT), "valid"))) - reach) * 1000 / RATE)
    return np.array(found)


def noise_db(samples, notes):
    """Anteil neben den Tönen (Leiern, Rauigkeit) in dB."""
    samples = samples[RATE:RATE * 7]
    power = np.abs(np.fft.rfft(samples * np.blackman(len(samples)))) ** 2
    freqs = np.fft.rfftfreq(len(samples), 1 / RATE)
    tones = np.any([np.abs(freqs - note) < 1.5 for note in notes], axis=0)
    return 10 * np.log10(power[~tones & (freqs > 20)].sum() / power[tones].sum())


class Stretch(unittest.TestCase):
    def test_original_tempo_changes_nothing(self):
        sound, _places = beats(CHORD)
        np.testing.assert_array_equal(played(sound, {0: 1.0}), sound.astype(np.float32))

    def test_beats_in_time(self):
        for bed in (CHORD * 0, CHORD, BASS):
            sound, places = beats(bed)
            for rate in (0.7, 0.92, 0.97, 1.001, 1.03, 1.08, 1.3):
                with self.subTest(rate=rate):
                    out = played(sound, {0: rate})
                    self.assertAlmostEqual(len(out), len(sound) / rate, delta=2)
                    off = shifts(out, [p / rate for p in places[1:-1]])
                    self.assertLess(np.abs(off).max(), 1.0, off)

    def test_held_notes(self):
        for rate in (0.96, 1.02, 1.03):
            with self.subTest(rate=rate):
                self.assertLess(noise_db(played(CHORD, {0: rate}), NOTES), -20)
                self.assertLess(noise_db(played(BASS, {0: rate}), (55, 110, 165)), -25)

    def test_tempo_changes(self):
        """Ein neues Tempo gilt genau ab der Stelle, an der es kommt (Sync rechnet damit)."""
        sound, places = beats(CHORD)
        rates = {i * RATE // 5: 1.03 + 0.02 * np.sin(i) for i in range(45)}
        out = played(sound, rates, 480)
        starts = sorted(rates)
        times = np.cumsum([0.0] + [(b - a) / rates[a] for a, b in zip(starts, starts[1:])])
        k = np.searchsorted(starts, places, "right") - 1
        due = [times[j] + (p - starts[j]) / rates[starts[j]] for p, j in zip(places, k)]
        off = shifts(out, due[1:-1])
        self.assertLess(np.abs(off).max(), 1.0, off)


if __name__ == "__main__":
    unittest.main()
