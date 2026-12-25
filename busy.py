"""Lange Arbeiten im Hintergrund mit Fortschrittsanzeige, damit das Fenster bedienbar bleibt
(sonst meldet das System „Python reagiert nicht“).

run(parent, title, work, done): work(progress, cancelled) läuft in einem eigenen Thread und darf
keine GTK-Widgets und keine angezeigten Tracks ändern (nur Dateien und neue Objekte); was in die
Mediathek muss, gibt work zurück, und done(Ergebnis, Fehler) übernimmt es danach im Hauptthread.
progress(Text, Anteil 0..1 oder None) ist aus dem Thread heraus erlaubt; cancelled() ist True,
sobald „Abbrechen“ gedrückt wurde (work hört dann nach dem laufenden Schritt auf).

Meldungen aus Threads immer mit priority=GLib.PRIORITY_DEFAULT: Die von idle_add liegt unter der des
Neuzeichnens und kommt kaum an die Reihe, wenn GTK beim Abspielen ohne Pause zeichnet (Windows).

Das Fenster erscheint erst nach SHOW_AFTER Sekunden, kurze Arbeiten flackern also nicht.
"""
import threading

import gi
gi.require_version("Gtk", "4.0")
from gi.repository import Gtk, GLib

SHOW_AFTER = 0.4


class ProgressWindow(Gtk.Window):
    def __init__(self, parent, title, cancellable=True):
        super().__init__(title=title, transient_for=parent, modal=True, resizable=False,
                         deletable=cancellable)
        self.set_default_size(460, -1)
        self.cancelled = False
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, margin_top=16,
                      margin_bottom=16, margin_start=20, margin_end=20)
        self._text = Gtk.Label(xalign=0, ellipsize=3, width_chars=48, max_width_chars=60)  # END
        self._bar = Gtk.ProgressBar(show_text=True)
        box.append(self._text)
        box.append(self._bar)
        self._cancel = Gtk.Button(label="Abbrechen", halign=Gtk.Align.END, visible=cancellable)
        self._cancel.connect("clicked", lambda _b: self._on_cancel())
        box.append(self._cancel)
        self.set_child(box)
        self.connect("close-request", self._on_close_request)
        self.finished = False

    def _on_cancel(self):
        self.cancelled = True
        self._cancel.set_sensitive(False)
        self._cancel.set_label("Wird abgebrochen …")

    def _on_close_request(self, _window):
        if self.finished:
            return False
        if self._cancel.get_visible():
            self._on_cancel()
        return True                                 # zu geht es erst, wenn die Arbeit steht

    def update(self, text, fraction):
        if text is not None:
            self._text.set_label(text)
            self._text.set_tooltip_text(text)
        if fraction is None:
            self._bar.pulse()
            self._bar.set_text("")
        else:
            fraction = min(max(float(fraction), 0.0), 1.0)
            self._bar.set_fraction(fraction)
            self._bar.set_text(f"{fraction * 100:.0f} %")


def run(parent, title, work, done, cancellable=True):
    """Startet work im Hintergrund (siehe oben). Gibt das Fortschrittsfenster zurück."""
    window = ProgressWindow(parent, title, cancellable)
    state = {"text": None, "fraction": None, "dirty": False, "shown": False, "over": False}
    lock = threading.Lock()

    def progress(text=None, fraction=None):
        with lock:
            if text is not None:
                state["text"] = text
            state["fraction"] = fraction
            schedule = not state["dirty"]
            state["dirty"] = True
        if schedule:                                # höchstens ein Auftrag in der Warteschlange
            GLib.timeout_add(50, refresh)           # 20-mal je Sekunde genügt

    def refresh():
        with lock:
            text, fraction = state["text"], state["fraction"]
            state["dirty"] = False
        if not state["over"]:
            window.update(text, fraction)
        return GLib.SOURCE_REMOVE

    def show():
        if not state["over"]:
            state["shown"] = True
            window.present()
        return GLib.SOURCE_REMOVE

    def worker():
        try:
            result, error = work(progress, lambda: window.cancelled), None
        except Exception as err:                    # Meldung statt Absturz
            result, error = None, err
        GLib.idle_add(finish, result, error, priority=GLib.PRIORITY_DEFAULT)

    def finish(result, error):
        state["over"] = True
        window.finished = True
        window.destroy()
        done(result, error)
        return GLib.SOURCE_REMOVE

    GLib.timeout_add(int(SHOW_AFTER * 1000), show)
    threading.Thread(target=worker, daemon=True).start()
    return window
