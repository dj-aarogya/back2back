"""Ein Deck in der echten Engine, Ton in ein fakesink: Die Puffer am Mixer schließen lückenlos aneinander an."""
import os
import tempfile
import time
import unittest

import audioengine
from tests.test_app import tone

Gst = audioengine.Gst


@unittest.skipIf(audioengine.missing_elements(), "GStreamer fehlt")
class Stamps(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = os.path.join(folder.name, "ton.wav")
        tone(path, 440)

        def sink(_name):
            element = Gst.ElementFactory.make("fakesink", None)
            element.set_property("sync", True)
            return element

        self.engine = audioengine.Engine(sink)
        self.addCleanup(self.engine.shutdown)
        self.errors, self.seen = [], []
        self.channel = audioengine.Channel(self.engine, path, lambda *_: None, lambda *a: self.errors.append(a))
        self.engine.add_channel(self.channel)
        # nach _on_buffer angemeldet: sieht, was wirklich zum Mixer geht
        self.channel._src.add_probe(Gst.PadProbeType.BUFFER, self.note)
        self.channel._src.add_probe(Gst.PadProbeType.EVENT_FLUSH, lambda *_: self.seen.append(None)
                                    or Gst.PadProbeReturn.OK)

    def note(self, _pad, info):
        buffer = info.get_buffer()
        self.seen.append((buffer.pts, buffer.duration, buffer.get_size() // 8))
        return Gst.PadProbeReturn.OK

    def run_for(self, seconds):
        context = audioengine.GLib.MainContext.default()
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            context.iteration(False)
            time.sleep(0.005)

    def check(self, at_least=10):
        self.assertEqual(self.errors, [])
        self.assertGreater(sum(s is not None for s in self.seen), at_least)
        for left, right in zip(self.seen, self.seen[1:]):
            if left and right:
                self.assertEqual(left[0] + left[1], right[0])
        for stamp in filter(None, self.seen):
            self.assertAlmostEqual(stamp[1], stamp[2] * Gst.SECOND / audioengine.RATE, delta=2)
        self.seen.clear()

    def test_gapless(self):
        for keylock in (True, False):
            with self.subTest(keylock=keylock):
                self.channel.set_keylock(keylock)
                self.channel.seek(1.0)
                self.run_for(1.0)
                self.assertGreater(self.channel.position(), 1.2)
                self.check()
                self.channel.set_rate(1.05)
                self.run_for(0.8)
                self.check()
                self.channel.set_loop(2.0, 2.25)
                self.channel.seek(2.0, 1.05)
                self.run_for(1.2)
                self.assertLess(self.channel.position(), 2.4)
                self.check()
                self.channel.set_loop()


if __name__ == "__main__":
    unittest.main()
