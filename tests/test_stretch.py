"""Klang der Tempo-Stufe: Gehaltene Akkorde bleiben sauber (audioengine.STRETCH)."""
import unittest

import numpy as np

import audioengine
from audioengine import RATE, Gst

NOTES = [f * k for f in (220, 277.2, 329.6) for k in range(1, 7)]


def stretched(samples, rate, options):
    """samples (mono) mit scaletempo im Tempo `rate` abgespielt."""
    pipeline = Gst.parse_launch(f"appsrc name=in format=time caps={audioengine.CAPS} ! scaletempo name=tempo ! "
                                "appsink name=out sync=false")
    for name, value in options.items():
        pipeline.get_by_name("tempo").set_property(name, value)
    source, sink, done = pipeline.get_by_name("in"), pipeline.get_by_name("out"), []

    def with_rate(pad, info):
        event = info.get_event()
        if event.type != Gst.EventType.SEGMENT or done:
            return Gst.PadProbeReturn.OK
        done.append(True)
        segment = event.parse_segment().copy()
        segment.rate = rate
        pad.push_event(Gst.Event.new_segment(segment))
        return Gst.PadProbeReturn.DROP
    source.get_static_pad("src").add_probe(Gst.PadProbeType.EVENT_DOWNSTREAM, with_rate)
    pipeline.set_state(Gst.State.PLAYING)
    data = np.column_stack((samples, samples)).astype(np.float32)
    for start in range(0, len(data) - 1024, 1024):
        buffer = Gst.Buffer.new_wrapped(data[start:start + 1024].tobytes())
        buffer.pts, buffer.duration = start * Gst.SECOND // RATE, 1024 * Gst.SECOND // RATE
        source.emit("push-buffer", buffer)
    source.emit("end-of-stream")
    out = []
    while (sample := sink.emit("pull-sample")) is not None:
        buffer = sample.get_buffer()
        out.append(np.frombuffer(buffer.extract_dup(0, buffer.get_size()), np.float32)[::2])
    pipeline.set_state(Gst.State.NULL)
    return np.concatenate(out)


def noise_db(samples):
    """Anteil neben den Tönen des Akkords (Leiern, Rauigkeit) in dB."""
    samples = samples[RATE:RATE * 6]
    power = np.abs(np.fft.rfft(samples * np.blackman(len(samples)))) ** 2
    freqs = np.fft.rfftfreq(len(samples), 1 / RATE)
    tones = np.any([np.abs(freqs - note) < 1.5 for note in NOTES], axis=0)
    return 10 * np.log10(power[~tones & (freqs > 20)].sum() / power[tones].sum())


@unittest.skipUnless(audioengine.tempo_available(), "scaletempo fehlt")
class Stretch(unittest.TestCase):
    def test_held_chord(self):
        t = np.arange(RATE * 8) / RATE
        chord = 0.1 * sum(np.sin(2 * np.pi * f * t + i) / (i % 6 + 1) for i, f in enumerate(NOTES))
        for rate, limit in ((1.0, -60), (1.02, -20), (0.96, -18)):
            with self.subTest(rate=rate):
                noise = noise_db(stretched(chord, audioengine._stretch_rate(rate), audioengine.STRETCH))
                self.assertLess(noise, limit)


if __name__ == "__main__":
    unittest.main()
