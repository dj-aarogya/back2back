"""Startet Back2Back mit einer Test-Mediathek und spielt ein Szenario durch (Aufruf aus test_app.py).

    python3 -m tests.appdriver <Szenario> <Ordner>

Ein Szenario ist ein Generator (tests/scenarios.py): „yield Bedingung“ wartet, bis sie einen wahren Wert
liefert, und gibt ihn zurück. Der Ton geht in ein fakesink, das im Takt läuft."""
import gc
import os
import runpy
import sys
import time
import traceback

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PATIENCE = 25.0                         # s: so lange wartet ein yield


class App:
    """Zugriff auf das laufende Programm."""

    def __init__(self, folder):
        self.folder = folder

    def path(self, name):
        return os.path.join(self.folder, name)

    def function(self, name):
        """Funktion aus main.py (auch innere)."""
        return next(f for f in self._objects() if getattr(f, "__name__", "") == name
                    and callable(f) and getattr(f, "__module__", "") == "__main__")

    def objects(self, kind):
        return [o for o in self._objects() if type(o).__name__ == kind]

    @staticmethod
    def _objects():
        gc.unfreeze()                   # smooth.py nimmt Dauerhaftes aus der Speicherbereinigung
        return gc.get_objects()

    @staticmethod
    def window(kind):
        """Das sichtbare Fenster dieser Klasse oder None."""
        from gi.repository import Gtk
        return next((w for w in Gtk.Window.list_toplevels() if type(w).__name__ == kind and w.get_mapped()), None)

    @property
    def library(self):
        return self.objects("TrackBrowser")[0].library


def main(name, folder):
    sys.path.insert(0, ROOT)
    sys.argv = [os.path.join(ROOT, "main.py")]
    import gi
    gi.require_version("Gtk", "4.0")
    from gi.repository import GLib, Gst
    import player
    from tests import scenarios

    def make_sink(_name):
        sink = Gst.ElementFactory.make("fakesink", None)
        sink.set_property("sync", True)
        return sink
    player.make_sink = make_sink

    getattr(getattr(scenarios, name), "before", lambda: None)()      # vor dem Programmstart
    state = {"steps": None, "until": None, "deadline": 0.0}

    def fail(text):
        print(text, file=sys.stderr, flush=True)
        os._exit(1)

    def excepthook(*exc):               # auch Fehler in Signalen und Timern des Programms
        fail("".join(traceback.format_exception(*exc)))
    sys.excepthook = excepthook

    def advance(value=None):
        try:
            state["until"] = state["steps"].send(value)
            state["deadline"] = time.monotonic() + PATIENCE
        except StopIteration:
            print("Szenario fertig", flush=True)
            os._exit(0)

    def tick():
        if state["steps"] is None:
            if App.window("ApplicationWindow") is None:
                return True
            state["steps"] = getattr(scenarios, name)(App(folder))
            advance()
            return True
        value = state["until"]()
        if value:
            advance(value)
        elif time.monotonic() > state["deadline"]:
            frame = state["steps"].gi_frame
            fail(f"{name}: Zeile {frame.f_lineno} in scenarios.py: Bedingung trat nicht ein")
        return True

    GLib.timeout_add(20, tick)
    runpy.run_path(sys.argv[0], run_name="__main__")


if __name__ == "__main__":
    main(*sys.argv[1:3])
