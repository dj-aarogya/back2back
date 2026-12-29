"""Ein einzelnes Deck springt: Die Ausgabe läuft weiter, statt sich bis zum Audiogerät zu leeren."""
import os
import tempfile
import time
import unittest

import audioengine
from tests.test_app import tone

Gst = audioengine.Gst


@unittest.skipIf(audioengine.missing_elements(), "GStreamer fehlt")
class OneDeck(unittest.TestCase):
    def test_jump_does_not_flush_the_output(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = os.path.join(folder.name, "ton.wav")
        tone(path, 440)

        def sink(_name):
            element = Gst.ElementFactory.make("fakesink", None)
            element.set_property("sync", True)
            return element

        engine = audioengine.Engine(sink)
        self.addCleanup(engine.shutdown)
        errors, flushes, stamps, gaps = [], [], [], []
        channel = audioengine.Channel(engine, path, lambda *_: None, lambda *a: errors.append(a))
        engine.add_channel(channel)

        def buffers(_pad, info):
            buffer = info.get_buffer()
            stamps.append((buffer.pts, buffer.duration))
            gaps.append(buffer.has_flags(Gst.BufferFlags.GAP))
            return Gst.PadProbeReturn.OK

        # hinter dem Mixer, nach _clear_gap
        pad = engine.mixer.get_static_pad("src").get_peer().get_parent_element().get_static_pad("src")
        pad.add_probe(Gst.PadProbeType.EVENT_FLUSH, lambda *_: flushes.append(1) or Gst.PadProbeReturn.OK)
        pad.add_probe(Gst.PadProbeType.BUFFER, buffers)
        context = audioengine.GLib.MainContext.default()

        def run_for(seconds):
            end = time.monotonic() + seconds
            while time.monotonic() < end:
                context.iteration(False)
                time.sleep(0.005)

        base = engine.base_time()
        for keylock, position in ((True, 1.0), (False, 3.0), (True, 5.0)):
            channel.set_keylock(keylock)
            channel.seek(position)
            run_for(0.8)
            self.assertGreater(channel.position(), position + 0.3)
        channel.pause()
        run_for(0.5)
        self.assertEqual((errors, flushes, engine.base_time()), ([], [], base))
        self.assertGreater(len(stamps), 100)                    # auch angehalten geht Stille hinaus
        self.assertFalse(any(gaps))
        for left, right in zip(stamps, stamps[1:]):
            self.assertAlmostEqual(left[0] + left[1], right[0], delta=2)


if __name__ == "__main__":
    unittest.main()
