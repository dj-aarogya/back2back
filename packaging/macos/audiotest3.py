"""Messung für die Audioausgabe unter macOS (Fehlersuche): spielt einen erzeugten Sinuston über die
Engine der Decks und misst, was dabei passiert.

  1. Aufnahme in eine Datei statt aufs Gerät: ist die Mischung selbst sauber?
  2. Wiedergabe aufs Gerät: wie knapp kommen die Daten an, wie lange brauchen die Python-Teile?
  3. wie 2, aber scaletempo nur durchreichend (Tempo genau 1)
  4. wie 2, ohne Back2Back-Code zwischen Dekoder und Mixer (nur zum Vergleich)

Aufruf im Quellordner:  ~/back2back-build/env/bin/python packaging/macos/audiotest3.py
Bei 2–4 hinhören: knistert der Sinuston?"""
import faulthandler
import os
import sys
import tempfile
import time

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, ROOT)

import gi                                                      # noqa: E402
gi.require_version("Gtk", "4.0")
gi.require_version("Gst", "1.0")
from gi.repository import GLib, Gst, Gtk                       # noqa: E402

Gst.init(None)
import numpy as np                                             # noqa: E402
import audioengine                                             # noqa: E402
import models                                                  # noqa: E402
import player                                                  # noqa: E402

SECONDS = 8
TMP = tempfile.mkdtemp(prefix="b2b-audiotest3-")
SINE = os.path.join(TMP, "sinus.wav")
RECORD = os.path.join(TMP, "aufnahme.raw")
_original_make_sink = player.make_sink
_original_stretch = audioengine._stretch_rate


def make_sine():
    pipe = Gst.parse_launch(
        "audiotestsrc wave=sine freq=440 volume=0.5 num-buffers=1300 "
        "! audio/x-raw,rate=44100,channels=2 ! audioconvert ! wavenc ! filesink location=" + SINE)
    pipe.set_state(Gst.State.PLAYING)
    pipe.get_bus().timed_pop_filtered(30 * Gst.SECOND, Gst.MessageType.EOS | Gst.MessageType.ERROR)
    pipe.set_state(Gst.State.NULL)


def glitches(path):
    """Störstellen in einer Aufnahme des Sinus (S16LE, Stereo)."""
    x = np.fromfile(path, dtype="<i2")
    x = x[: len(x) // 2 * 2].reshape(-1, 2)[:, 0].astype(float) / 32768
    loud = np.nonzero(np.abs(x) > 0.05)[0]
    if len(loud) == 0:
        return None, 0.0
    x = x[loud[0] + 2000: loud[-1] - 2000]
    d2 = np.abs(np.diff(x, 2))
    limit = 3 * 0.5 * (2 * np.pi * 440 / 48000) ** 2 * 1.2
    bad = np.nonzero(d2 > limit)[0]
    return ((int(np.sum(np.diff(bad) > 50)) + 1) if len(bad) else 0), len(x) / 48000


# ---------- Zeitmessung der Python-Teile ----------
TIMES = {}
PROBES = ("_on_buffer", "_on_stretch_in", "_on_stretch_out", "_on_vinyl", "_on_decoded", "_on_event")


def _timed(name, fn):
    def wrapper(self, *args):
        t = time.perf_counter()
        try:
            return fn(self, *args)
        finally:
            entry = TIMES.setdefault(name, [0, 0.0, 0.0])
            dt = time.perf_counter() - t
            entry[0] += 1
            entry[1] += dt
            entry[2] = max(entry[2], dt)
    return wrapper


for _name in PROBES:
    if hasattr(audioengine.Channel, _name):
        setattr(audioengine.Channel, _name, _timed(_name, getattr(audioengine.Channel, _name)))


def _sink_of(engine):
    out, todo = [], [engine.pipeline]
    while todo:
        for child in todo.pop().children:
            if isinstance(child, Gst.Bin):
                todo.append(child)
            elif child.find_property("slave-method") is not None:
                out.append(child)
    return out[0] if out else None


def watch_sink(engine, stats):
    """Misst am Eingang des Audiogeräts, wie viel Zeit jedem Puffer noch bleibt."""
    sink = _sink_of(engine)
    if sink is None:
        return

    def probe(pad, info):
        buffer = info.get_buffer()
        event = pad.get_sticky_event(Gst.EventType.SEGMENT, 0)
        clock = engine.pipeline.get_clock()
        if buffer is None or event is None or clock is None or buffer.pts == Gst.CLOCK_TIME_NONE:
            return Gst.PadProbeReturn.OK
        running = event.parse_segment().to_running_time(Gst.Format.TIME, buffer.pts)
        now = clock.get_time() - engine.pipeline.get_base_time()
        slack = (running + engine.pipeline.get_latency() - now) / Gst.MSECOND
        stats.append(slack)
        return Gst.PadProbeReturn.OK

    sink.get_static_pad("sink").add_probe(Gst.PadProbeType.BUFFER, probe)


def report(stats):
    if TIMES:
        print("  Python-Teile (Aufrufe, gesamt ms, längster ms):")
        for name, (calls, total, longest) in sorted(TIMES.items(), key=lambda kv: -kv[1][1]):
            print(f"    {name:16} {calls:6} {total * 1000:8.1f} {longest * 1000:7.2f}")
    if stats:
        s = np.array(stats[20:] or stats)
        print(f"  Zeit bis zur Ausgabe je Puffer: kleinste {s.min():.1f} ms, Mittel {s.mean():.1f} ms, "
              f"zu spät: {int(np.sum(s < 0))} von {len(s)}")


def run(title, setup, record=False, done=None):
    TIMES.clear()
    stats = []
    print(f"\n{title}", flush=True)
    faulthandler.cancel_dump_traceback_later()
    faulthandler.dump_traceback_later(SECONDS + 25, exit=True)
    if audioengine._engine is not None:
        audioengine._engine.shutdown()
        audioengine._engine = None
    setup()
    if record:
        player.make_sink = lambda name: Gst.parse_bin_from_description(
            f"audioconvert ! audio/x-raw,format=S16LE,channels=2 ! filesink location={RECORD} sync=true", True)
    else:
        player.make_sink = _original_make_sink
    bar = player.PlayerBar()
    bar.connect("error", lambda _b, msg: print("  FEHLER:", msg))
    engine = audioengine.get(player.make_sink)
    if not record:
        watch_sink(engine, stats)
    track = models.Track(1)
    track.path, track.title = SINE, "Sinus"
    bar.play_track(track, 0.0)

    def finish():
        if record:
            import shutil
            shutil.copy(RECORD, RECORD + ".fertig")
        print(f"  Position nach {SECONDS} s: {bar.position():.1f} s")
        bar.stop()
        if record:
            count, length = glitches(RECORD + ".fertig")
            print("  Aufnahme still" if count is None else
                  f"  Aufnahme: {length:.1f} s Ton, Störstellen: {count}")
        report(stats)
        GLib.timeout_add(1500, lambda: done() and False)
        return False

    GLib.timeout_add(SECONDS * 1000, finish)


def setup_normal():
    audioengine._stretch_rate = _original_stretch


def setup_passthrough():
    audioengine._stretch_rate = lambda rate: rate


def main():
    Gtk.init()
    make_sine()
    print("GStreamer", Gst.version_string(), "| Python", sys.version.split()[0])
    loop = GLib.MainLoop()
    plan = [
        ("1) Aufnahme in eine Datei (nicht hörbar)", setup_normal, True),
        ("2) Sinus über die Decks aufs Gerät – knistert es?", setup_normal, False),
        ("3) wie 2, scaletempo nur durchreichend – knistert es?", setup_passthrough, False),
    ]

    def step(i=0):
        if i >= len(plan):
            plain()
            return
        title, setup, record = plan[i]
        run(title, setup, record, lambda: step(i + 1))

    def plain():
        print("\n4) Sinus ohne Back2Back-Code (wie Hörtest 2) – knistert es?", flush=True)
        pipe = Gst.parse_launch(
            f"uridecodebin uri={GLib.filename_to_uri(SINE, None)} ! audioconvert ! audioresample "
            "! audio/x-raw,format=F32LE,layout=interleaved,channels=2,rate=48000 "
            "! audiomixer force-live=true latency=40000000 ! audioconvert ! audioresample "
            "! clocksync ts-offset=-60000000 ! autoaudiosink")
        pipe.set_state(Gst.State.PLAYING)

        def end():
            pipe.set_state(Gst.State.NULL)
            print("\nFertig. Bitte die ganze Ausgabe schicken und sagen, bei welchen Teilen (2, 3, 4) "
                  "der Sinus geknistert hat.")
            loop.quit()
            return False
        GLib.timeout_add(SECONDS * 1000, end)

    GLib.idle_add(lambda: step() and False)
    loop.run()
    faulthandler.cancel_dump_traceback_later()
    if audioengine._engine is not None:
        audioengine._engine.shutdown()


if __name__ == "__main__":
    faulthandler.enable()
    main()
