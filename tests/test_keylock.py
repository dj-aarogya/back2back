"""Keylock im Lauf umschalten: keine Pause, und die Schläge bleiben im Takt."""
import os
import tempfile
import time
import unittest

import numpy as np

import audioengine
from tests.test_app import clicks

Gst = audioengine.Gst
RATE = audioengine.RATE


@unittest.skipIf(audioengine.missing_elements(), "GStreamer fehlt")
class Keylock(unittest.TestCase):
    def beats(self, rate):
        """Spielt Schläge (120 BPM) mit Tempo rate, schaltet dreimal um; liefert ihre Zeiten (s) am Mixer."""
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = os.path.join(folder.name, "schlag.wav")
        clicks(path, 120, 0.1, seconds=20)

        def sink(_name):
            element = Gst.ElementFactory.make("fakesink", None)
            element.set_property("sync", True)
            return element

        engine = audioengine.Engine(sink)
        self.addCleanup(engine.shutdown)
        errors, flushes, sound = [], [], []
        channel = audioengine.Channel(engine, path, lambda *_: None, lambda *a: errors.append(a))
        engine.add_channel(channel)
        context = audioengine.GLib.MainContext.default()

        def run_for(seconds):
            end = time.monotonic() + seconds
            while time.monotonic() < end:
                context.iteration(False)
                time.sleep(0.005)

        def buffers(_pad, info):
            buffer = info.get_buffer()
            sound.append((buffer.pts, buffer.extract_dup(0, buffer.get_size())))
            return Gst.PadProbeReturn.OK

        channel.seek(1.0, rate)
        run_for(0.7)
        channel._src.add_probe(Gst.PadProbeType.EVENT_FLUSH, lambda *_: flushes.append(1) or Gst.PadProbeReturn.OK)
        channel._src.add_probe(Gst.PadProbeType.BUFFER, buffers)
        run_for(1.0)
        for on in (False, True, False):
            self.assertTrue(channel.set_keylock(on))
            run_for(1.3)
        channel.pause()
        self.assertEqual((errors, flushes), ([], []))
        ends = [pts + len(data) // 8 * Gst.SECOND // RATE for pts, data in sound]
        self.assertLess(max(abs(right[0] - end) for end, right in zip(ends, sound[1:])), 1000)   # lückenlos
        loud = np.abs(np.frombuffer(b"".join(data for _pts, data in sound), np.float32)[::2]) > 0.12
        hits = np.flatnonzero(loud)
        starts = hits[np.insert(np.diff(hits) > RATE // 5, 0, True)] / RATE
        return starts

    def test_seamless(self):
        for rate in (1.0, 1.08, 0.92):
            with self.subTest(rate=rate):
                starts = self.beats(rate)
                starts = starts[1:]                             # der erste kann angeschnitten sein
                self.assertGreater(len(starts), 6)
                late = starts - np.arange(len(starts)) * 0.5 / rate
                late = np.abs(late - np.median(late))
                # Fällt das Umschalten genau auf einen Schlag, darf dieser eine ein paar ms daneben liegen
                self.assertLess(late.max(), 0.005, np.round(late * 1000, 1))
                self.assertLessEqual((late > 0.002).sum(), 3, np.round(late * 1000, 1))


if __name__ == "__main__":
    unittest.main()
