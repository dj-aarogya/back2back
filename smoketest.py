"""Selbsttest für gebaute Programme (z. B. den Windows-Build): `Back2Back --smoke-test [Ordner]`.

Startet das Programm normal, prüft nach ein paar Sekunden, ob Wiedergabe (GStreamer samt
Decodern, Tracks nacheinander laden) und Etikettendruck (cairo/Pango) funktionieren, zeichnet ein Testetikett als PNG und beendet
sich. Bericht und PNG landen im angegebenen Ordner (sonst im aktuellen). Exit-Code 0 = alles gut,
1 = Fehler (auch unbehandelte Ausnahmen während des Laufs zählen).
"""
import array
import math
import os
import sys
import tempfile
import time
import traceback
import wave

from gi.repository import GLib

FLAG = "--smoke-test"
DELAY_S = 8
# je Format: Elemente, von denen mindestens eines vorhanden sein muss (Decoder bzw. Demuxer)
DECODERS = {
    "mp3": ("mpg123audiodec", "avdec_mp3", "mfmp3dec"),
    "flac": ("flacdec", "avdec_flac"),
    "wav": ("wavparse",),
    "aiff": ("aiffparse", "avdemux_aiff"),
    "aac/m4a": ("faad", "fdkaacdec", "avdec_aac", "mfaacdec"),
    "m4a-Container": ("qtdemux",),
}


def requested(argv):
    return FLAG in argv


class SmokeTest:
    def __init__(self, argv):
        index = argv.index(FLAG)
        rest = argv[index + 1:]
        self.folder = os.path.abspath(rest[0] if rest and not rest[0].startswith("-") else ".")
        os.makedirs(self.folder, exist_ok=True)
        self.lines, self.failed = [], False
        sys.excepthook = self._excepthook          # Ausnahmen in GTK-Callbacks landen hier

    def _log(self, text, ok=True):
        self.lines.append(("OK    " if ok else "FEHLER") + " " + text)
        if not ok:
            self.failed = True

    def _excepthook(self, *exc):
        self._log("Unbehandelte Ausnahme:\n" + "".join(traceback.format_exception(*exc)), False)

    def install(self, app):
        GLib.timeout_add_seconds(DELAY_S, self._run, app)

    def _run(self, app):
        for name, check in (("Fenster", lambda: self._window(app)), ("GStreamer", self._gstreamer),
                            ("Decks", self._decks), ("Etikettendruck", self._labels)):
            try:
                check()
            except Exception:
                self._log(f"{name}:\n{traceback.format_exc()}", False)
        app.quit()
        return GLib.SOURCE_REMOVE

    def _window(self, app):
        windows = app.get_windows()
        self._log(f"{len(windows)} Fenster offen", bool(windows))

    def _gstreamer(self):
        import player
        Gst = player.Gst
        if Gst is None:
            self._log("GStreamer nicht verfügbar", False)
            return
        self._log(f"GStreamer {Gst.version_string()}")
        for element in ("audiomixer", "scaletempo", "volume", "uridecodebin", "audioconvert",
                        "audioresample", "appsink", "autoaudiosink"):
            self._log(f"Element {element}", Gst.ElementFactory.find(element) is not None)
        for kind, names in DECODERS.items():
            found = [n for n in names if Gst.ElementFactory.find(n) is not None]
            self._log(f"{kind}: {', '.join(found) or 'nichts gefunden'}", bool(found))

    @staticmethod
    def _tone(path, hertz):
        """Zehn Sekunden Sinuston als WAV (44,1 kHz, mono)."""
        samples = array.array("h", (int(8000 * math.sin(2 * math.pi * hertz * i / 44100))
                                    for i in range(44100 * 10)))
        if sys.byteorder == "big":
            samples.byteswap()
        with wave.open(path, "wb") as file:
            file.setnchannels(1)
            file.setsampwidth(2)
            file.setframerate(44100)
            file.writeframes(samples.tobytes())

    def _decks(self):
        """Tracks nacheinander laden und spielen, erst in einem Deck allein, dann in zweien: Läuft
        die Position, und kommt Ton an der Ausgabe an? Ohne Audiogerät (fakesink im Takt der Uhr),
        damit es auch auf Bau-Rechnern geht; die Selbstheilung hängender Decks ist aus, sie würde
        Fehler verdecken."""
        import audioengine
        import player
        from models import Track
        Gst = player.Gst
        if Gst is None:
            return
        heard = [0]

        def count(_pad, info):
            buffer = info.get_buffer()
            heard[0] += any(buffer.extract_dup(0, min(buffer.get_size(), 4096)))
            return Gst.PadProbeReturn.OK

        def make_sink(_name):
            sink = Gst.ElementFactory.make("fakesink", None)
            sink.set_property("sync", True)
            sink.get_static_pad("sink").add_probe(Gst.PadProbeType.BUFFER, count)
            return sink

        def wait(seconds, until=None):
            context, end = GLib.MainContext.default(), time.monotonic() + seconds
            while time.monotonic() < end and not (until and until()):
                context.iteration(False)
                time.sleep(0.002)

        before = player.make_sink, player.REVIVE_AFTER
        audioengine.shutdown()
        player.make_sink, player.REVIVE_AFTER = make_sink, ()
        decks = [player.PlayerBar(), player.PlayerBar()]
        try:
            with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
                tracks = []
                for i, hertz in enumerate((440, 660)):
                    track = Track(f"Ton {hertz} Hz")
                    track.path = os.path.join(folder, f"ton{i}.wav")
                    self._tone(track.path, hertz)
                    tracks.append(track)
                for step, (deck, track) in enumerate(((0, 0), (0, 1), (0, 0), (1, 1), (0, 1), (1, 0)), 1):
                    bar = decks[deck]
                    bar.play_track(tracks[track], 1.0)
                    heard[0] = 0
                    wait(5, lambda: bar.position() > 1.3 and heard[0] >= 5)
                    self._log(f"Deck {'AB'[deck]}, {step}. Laden: Stelle {bar.position():.2f} s, "
                              f"{heard[0]} Puffer mit Ton", bar.position() > 1.3 and heard[0] >= 5)
                for bar in decks:
                    bar.stop()
                audioengine.shutdown()               # Dateien freigeben, bevor der Ordner verschwindet
        finally:
            player.make_sink, player.REVIVE_AFTER = before

    def _labels(self):
        import labelrender as lr
        from models import Track
        tracks = []
        for i, (num, artist, title, bpm, key, color, rating, dur) in enumerate((
                ("A1", "Reemco Beekwilder", "Pulsar (Original Mix)", 128, "8A", "red", 4, 412),
                ("A2", "Ünïcødé Ärtist", "Lights Out", 126.25, "11B", "aqua", 5, 380))):
            track = Track(f"smoke{i}")
            track.number, track.artist, track.title, track.bpm = num, artist, title, bpm
            track.musical_key, track.color, track.rating, track.duration = key, color, rating, dur
            track.genre = "Techno"
            tracks.append(track)
        renderer = lr.LabelRenderer()
        surface = renderer.render(tracks)
        path = os.path.join(self.folder, "smoke-label.png")
        surface.write_to_png(path)
        self._log(f"Testetikett {surface.get_width()} × {surface.get_height()} Punkte -> {path}",
                  surface.get_width() > 0 and surface.get_height() == renderer.height)

    def finish(self, status):
        report = os.path.join(self.folder, "smoke-test.txt")
        with open(report, "w", encoding="utf-8") as file:
            file.write("\n".join(self.lines) + "\n")
        return 1 if self.failed or status else 0
