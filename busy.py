"""Lange Arbeiten im Hintergrund mit Fortschrittsanzeige, damit das Fenster bedienbar bleibt
(sonst meldet das System „Python reagiert nicht“).

run(title, work, done): work(progress, cancelled) läuft in einem eigenen Thread und darf
keine GTK-Widgets und keine angezeigten Tracks ändern (nur Dateien und neue Objekte); was in die
Mediathek muss, gibt work zurück, und done(Ergebnis, Fehler) übernimmt es danach im Hauptthread.
progress(Text, Anteil 0..1 oder None) ist aus dem Thread heraus erlaubt; cancelled() ist True,
sobald „Abbrechen“ gedrückt wurde (work hört dann nach dem laufenden Schritt auf).

Meldungen aus Threads immer mit priority=GLib.PRIORITY_DEFAULT: Die von idle_add liegt unter der des
Neuzeichnens und kommt kaum an die Reihe, wenn GTK beim Abspielen ohne Pause zeichnet (Windows).

Die Anzeige liegt oben links im Hauptfenster (install), nahe den Menüs, aus denen die Arbeiten kommen; ein
eigenes Fenster setzt jeder Fenstermanager woanders hin. Solange sie da ist, sind Mediathek und Menüs
gesperrt; die Decks bleiben bedienbar. done muss deshalb mit inzwischen geänderten Cues und Loops
der geladenen Tracks zurechtkommen (Tracks kommen in der Zeit keine dazu und keine weg). Sie erscheint erst nach SHOW_AFTER Sekunden, kurze Arbeiten flackern also nicht.
"""
import threading

import gi
gi.require_version("Gtk", "4.0")
from gi.repository import Gtk, GLib, Pango

SHOW_AFTER = 0.4

_host = {}                       # siehe install()
_running = set()                 # laufende Arbeiten (deren Anzeigen), auch die noch nicht gezeigten


def running():
    """Läuft gerade eine Arbeit? Auch zwischen zwei Schritten: done zählt noch dazu."""
    return bool(_running)


def install(window, content, blocked, on_block):
    """Hauptfenster vorbereiten: content kommt in ein Overlay (Rückgabe), darüber die Anzeigen.
    blocked: der Teil davon, der währenddessen keine Eingaben annimmt; on_block(True/False): das
    Übrige (Kopfleiste, Kürzel) sperren und freigeben."""
    overlay = Gtk.Overlay(child=content)
    stack = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin_top=8, margin_start=8,
                    halign=Gtk.Align.START, valign=Gtk.Align.START, visible=False)
    overlay.add_overlay(stack)
    _host.update(window=window, blocked=blocked, stack=stack, on_block=on_block, focus=None)
    return overlay


def _block(on):
    blocked, window = _host["blocked"], _host["window"]
    if on:
        _host["focus"] = window.get_focus()
        window.set_focus(None)                      # nicht weiter ins Suchfeld tippen
    blocked.set_can_target(not on)
    blocked.set_can_focus(not on)
    _host["on_block"](on)
    _host["stack"].set_visible(on)
    if not on:
        focus, _host["focus"] = _host["focus"], None
        if focus is not None and focus.get_root() is window and window.get_focus() is None:
            focus.grab_focus()


class ProgressPanel(Gtk.Frame):
    """Titel, Text, Balken und „Abbrechen“, oben links im Hauptfenster."""

    def __init__(self, title, cancellable=True):
        super().__init__(css_classes=["background", "b2b-busy"])
        self.cancelled = False
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, margin_top=12,
                      margin_bottom=12, margin_start=16, margin_end=16)
        box.append(Gtk.Label(label=title, xalign=0, css_classes=["heading"]))
        self._text = Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END, width_chars=48,
                               max_width_chars=48)
        self._bar = Gtk.ProgressBar(show_text=True)
        box.append(self._text)
        box.append(self._bar)
        self._cancel = Gtk.Button(label="Abbrechen", halign=Gtk.Align.END, visible=cancellable)
        self._cancel.connect("clicked", lambda _b: self._on_cancel())
        box.append(self._cancel)
        self.set_child(box)
        self._fraction = None
        self._pulse_id = 0

    def present(self):
        stack = _host["stack"]
        if stack.get_first_child() is None:
            _block(True)
        stack.append(self)
        self._cancel.grab_focus()
        self._pulse_id = GLib.timeout_add(150, self._pulse)

    def close(self):
        if self._pulse_id:
            GLib.source_remove(self._pulse_id)
            self._pulse_id = 0
        stack = _host["stack"]
        if self.get_parent() is stack:
            focus = _host["window"].get_focus()
            if focus is not None and focus.is_ancestor(self):
                _host["window"].set_focus(None)     # sonst sucht GTK selbst ein neues Ziel
            stack.remove(self)
            if stack.get_first_child() is None:
                _block(False)

    def _pulse(self):
        if self._fraction is None:                  # Dauer unbekannt: zeigen, dass es weitergeht
            self._bar.pulse()
        return GLib.SOURCE_CONTINUE

    def _on_cancel(self):
        self.cancelled = True
        self._cancel.set_sensitive(False)
        self._cancel.set_label("Wird abgebrochen …")

    def update(self, text, fraction):
        if text is not None and text != self._text.get_label():
            self._text.set_label(text)
            self._text.set_tooltip_text(text)
        if fraction is None:
            self._fraction = None
            self._bar.set_text("")
        else:
            fraction = min(max(float(fraction), 0.0), 1.0)
            self._fraction = fraction
            self._bar.set_fraction(fraction)
            self._bar.set_text(f"{fraction * 100:.0f} %")


def run(title, work, done, cancellable=True):
    """Startet work im Hintergrund (siehe oben). Gibt die Anzeige zurück."""
    panel = ProgressPanel(title, cancellable)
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
            panel.update(text, fraction)
        return GLib.SOURCE_REMOVE

    def show():
        if not state["over"]:
            state["shown"] = True
            panel.present()
        return GLib.SOURCE_REMOVE

    def worker():
        try:
            result, error = work(progress, lambda: panel.cancelled), None
        except Exception as err:                    # Meldung statt Absturz
            result, error = None, err
        GLib.idle_add(finish, result, error, priority=GLib.PRIORITY_DEFAULT)

    def finish(result, error):
        state["over"] = True
        panel.close()
        try:
            done(result, error)
        finally:
            _running.discard(panel)
        return GLib.SOURCE_REMOVE

    _running.add(panel)
    GLib.timeout_add(int(SHOW_AFTER * 1000), show)
    threading.Thread(target=worker, daemon=True).start()
    return panel


class Preview:
    """Rechnet die Vorschau eines Fensters im Hintergrund, damit es beim Ändern der Optionen nicht stockt.

    prepare() (Hauptthread) liest Optionen und Widgets und gibt die Rechnung zurück; die läuft im
    Thread (gleiche Regeln wie work oben), show(Ergebnis, Fehler) danach wieder im Hauptthread. Es läuft immer nur
    eine Rechnung; kommt währenddessen refresh(), wird danach mit den neuen Optionen noch einmal gerechnet und
    erst das gezeigt. waiting(): es wird gerechnet, „Anwenden“ sperren."""

    def __init__(self, prepare, show, waiting):
        self._prepare, self._show, self._waiting = prepare, show, waiting
        self.running = False
        self._again = self._closed = False

    def open(self, window, title, then):
        """Zum ersten Mal rechnen, mit Anzeige im Hauptfenster; danach then(Fehler oder None)."""
        self.running = True
        work = self._prepare()

        def done(result, error):
            self.running = False
            if error is None:
                self._show(result, None)
                window.connect("destroy", lambda _w: self.close())
                window.connect("close-request", lambda _w: self.close())
            then(error)
        run(title, lambda progress, _c: (progress("Vergleiche mit der Mediathek …"), work())[1], done,
            cancellable=False)

    def close(self):
        """Fenster zu: Ergebnisse nicht mehr zeigen."""
        self._closed = True

    def resume(self):
        """Nach close() doch wieder: neu rechnen und zeigen."""
        self._closed = False
        self.refresh()

    def refresh(self):
        if self._closed:
            return
        if self.running:
            self._again = True
            return
        self.running, self._again = True, False
        self._waiting()
        work = self._prepare()

        def worker():
            try:
                result, error = work(), None
            except Exception as err:
                result, error = None, err
            GLib.idle_add(finish, result, error, priority=GLib.PRIORITY_DEFAULT)

        def finish(result, error):
            self.running = False
            if self._closed:
                return GLib.SOURCE_REMOVE
            if self._again:
                self.refresh()
            else:
                self._show(result, error)
            return GLib.SOURCE_REMOVE
        threading.Thread(target=worker, daemon=True).start()
