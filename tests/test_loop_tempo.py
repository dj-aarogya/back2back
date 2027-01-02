"""Schleife und ständig neues Tempo (Sync mit dynamischem Raster): Der Plan stimmt mit dem überein, was zu hören ist."""
import os
import random
import tempfile
import time
import unittest

import numpy as np

import audioengine
from tests.test_app import clicks

Gst = audioengine.Gst
RATE = audioengine.RATE


@unittest.skipIf(audioengine.missing_elements(), "GStreamer fehlt")
class LoopTempo(unittest.TestCase):
    def check(self, keylock):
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
        errors, sound, plan = [], [], set()
        channel = audioengine.Channel(engine, path, lambda *_: None, lambda *a: errors.append(a))
        engine.add_channel(channel)
        channel.set_keylock(keylock)
        context = audioengine.GLib.MainContext.default()

        def run_for(seconds):
            end = time.monotonic() + seconds
            while time.monotonic() < end:
                context.iteration(False)
                time.sleep(0.002)

        def buffers(_pad, info):
            buffer = info.get_buffer()
            sound.append((buffer.pts, buffer.extract_dup(0, buffer.get_size())))
            return Gst.PadProbeReturn.OK

        channel.seek(1.0, 1.03)
        run_for(0.5)
        channel._src.add_probe(Gst.PadProbeType.BUFFER, buffers)
        channel.set_loop(2.0, 2.5)                              # der Schlag liegt bei 2,1
        dice = random.Random(3)
        for _ in range(200):
            channel.set_rate(1.03 + dice.uniform(-0.01, 0.01))
            run_for(dice.uniform(0.01, 0.05))
            plan.update(channel._map)
        offset, segment = channel._mixpad.get_offset(), channel._out_segment
        self.assertEqual(errors, [])
        samples = np.frombuffer(b"".join(data for _pts, data in sound), np.float32)[::2]
        first = segment.to_running_time(Gst.Format.TIME, sound[0][0]) + offset
        hits = np.flatnonzero(np.abs(samples) > 0.12)
        starts = hits[np.insert(np.diff(hits) > RATE // 5, 0, True)][1:]
        entries, off = sorted(plan, key=lambda entry: entry[0]), []
        for start in starts:
            running = first + int(start) * Gst.SECOND // RATE
            # bei gleicher Laufzeit gilt der letzte Eintrag; die Schläge liegen nicht an solchen Stellen
            at, position, rate = [entry for entry in entries if entry[0] <= running][-1]
            off.append(((position + (running - at) * rate) / Gst.SECOND - 0.1 + 0.25) % 0.5 - 0.25)
        off = (np.array(off) - np.median(off)) * 1000
        self.assertGreater(len(off), 8)
        self.assertLess(np.abs(off).max(), 2.0, np.round(off, 1))

    def test_keylock(self):
        self.check(True)

    def test_vinyl(self):
        self.check(False)


if __name__ == "__main__":
    unittest.main()
