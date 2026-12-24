"""Hörtest für die Audioausgabe unter macOS (Fehlersuche): spielt eine Audiodatei nacheinander in
mehreren Varianten ab, jeweils mit einem Cue-Druck (Pause + Sprung zurück, dann weiter).

Aufruf im Quellordner, mit der Python-Umgebung aus build-local.sh:
    ~/back2back-build/env/bin/python packaging/macos/audiotest.py /Pfad/zu/einem/track.mp3

Notieren, welche Varianten (A–F) sauber klingen. Hängt eine Variante, schreibt das Skript nach
25 Sekunden auf, wo es steht, und beendet sich."""
import faulthandler
import os
import sys
import time

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, ROOT)

import gi                                                      # noqa: E402
gi.require_version("Gtk", "4.0")
gi.require_version("Gst", "1.0")
from gi.repository import GLib, Gst, Gtk                       # noqa: E402

Gst.init(None)
import audioengine                                             # noqa: E402
import models                                                  # noqa: E402
import player                                                  # noqa: E402

START = 30.0                       # s: ab hier abspielen (Intros sind oft leise)


def _elements(engine):
    """Alle Elemente der Pipeline, auch in Bins (autoaudiosink)."""
    out, todo = [], [engine.pipeline]
    while todo:
        bin_ = todo.pop()
        for child in bin_.children:
            out.append(child)
            if isinstance(child, Gst.Bin):
                todo.append(child)
    return out


def _sinks(engine):
    return [e for e in _elements(engine) if e.find_property("slave-method") is not None]


def _pace(engine):
    return [e for e in _elements(engine) if e.get_factory() and e.get_factory().get_name() == "clocksync"]


def _change(engine, fn):
    """Pipeline anhalten, fn(engine) anwenden, wieder starten."""
    engine.pipeline.set_state(Gst.State.READY)
    engine.pipeline.get_state(5 * Gst.SECOND)
    fn(engine)
    engine.pipeline.set_state(Gst.State.PLAYING)
    engine._query_latency()


def v_default(engine):
    pass


def v_sinkclock(engine):
    """Uhr des Audiogeräts statt der Systemuhr."""
    _change(engine, lambda e: e.pipeline.auto_clock())


def v_noslave(engine):
    """Gerät nicht der Systemuhr nachführen."""
    _change(engine, lambda e: [s.set_property("slave-method", 2) for s in _sinks(e)])   # none


def v_resample(engine):
    """Gerät durch Umrechnen nachführen statt durch Springen."""
    _change(engine, lambda e: [s.set_property("slave-method", 0) for s in _sinks(e)])   # resample


def v_nopace(engine):
    """Ohne Takt vor dem Ausgang (clocksync)."""
    _change(engine, lambda e: [p.set_property("sync", False) for p in _pace(e)])


def v_bigbuffer(engine):
    """Großer Gerätepuffer (400 ms, Abschnitte 20 ms)."""
    def fn(e):
        for s in _sinks(e):
            s.set_property("buffer-time", 400 * 1000)
            s.set_property("latency-time", 20 * 1000)
    _change(engine, fn)


VARIANTS = [
    ("A", "wie in Back2Back", v_default),
    ("B", "Uhr des Audiogeräts statt Systemuhr", v_sinkclock),
    ("C", "Gerät nicht nachführen", v_noslave),
    ("D", "Gerät durch Umrechnen nachführen", v_resample),
    ("E", "ohne Takt vor dem Ausgang", v_nopace),
    ("F", "großer Gerätepuffer", v_bigbuffer),
]


def info():
    print("GStreamer", Gst.version_string(), "| Python", sys.version.split()[0])
    probe = audioengine.get(player.make_sink)
    for s in _sinks(probe):
        names = [p.name for p in s.list_properties()]
        values = {n: s.get_property(n) for n in ("buffer-time", "latency-time", "slave-method",
                                                 "drift-tolerance") if n in names}
        print("Ausgabe:", s.get_factory().get_name(), values)
    clock = probe.pipeline.get_clock()
    print("Uhr der Pipeline:", type(clock).__name__ if clock else None)


def main(path):
    if not os.path.isfile(path):
        sys.exit(f"Datei nicht gefunden: {path}")
    Gtk.init()
    info()
    loop = GLib.MainLoop()
    track = models.Track(1)
    track.path, track.title = path, os.path.basename(path)
    steps = []

    def run_variant(index):
        if index >= len(VARIANTS):
            print("\nFertig. Welche Varianten klangen sauber, und bei welchen gab es Knistern?")
            loop.quit()
            return
        letter, text, fn = VARIANTS[index]
        faulthandler.cancel_dump_traceback_later()
        faulthandler.dump_traceback_later(25, exit=True)
        if audioengine._engine is not None:              # jede Variante mit frischer Pipeline
            audioengine._engine.shutdown()
            audioengine._engine = None
        bar = player.PlayerBar()
        bar.connect("error", lambda _b, msg: print("  FEHLER:", msg))
        engine = audioengine.get(player.make_sink)
        fn(engine)
        print(f"\nVariante {letter}: {text}")
        print("  spielt 6 s …", flush=True)
        bar.play_track(track, START)

        def cue():
            print(f"  Position {bar.position():.1f} s (sollte etwa {START + 6:.0f} sein) – Cue (Pause + zurück) …",
                  flush=True)
            t = time.monotonic()
            bar.toggle()
            bar.seek(START)
            print(f"  … erledigt nach {time.monotonic() - t:.2f} s", flush=True)
            GLib.timeout_add(1500, resume)
            return False

        def resume():
            print("  spielt 4 s weiter …", flush=True)
            bar.toggle()
            GLib.timeout_add(4000, finish)
            return False

        def finish():
            bar.stop()
            bar.shutdown() if hasattr(bar, "shutdown") else None
            steps.append(letter)
            GLib.timeout_add(1500, lambda: run_variant(index + 1) and False)
            return False

        GLib.timeout_add(6000, cue)

    GLib.idle_add(lambda: run_variant(0) and False)
    loop.run()
    faulthandler.cancel_dump_traceback_later()
    if audioengine._engine is not None:
        audioengine._engine.shutdown()


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    faulthandler.enable()
    main(sys.argv[1])
