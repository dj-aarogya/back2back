"""Selbsttest für gebaute Programme (z. B. den Windows-Build): `Back2Back --smoke-test [Ordner]`.

Startet das Programm normal, prüft nach ein paar Sekunden, ob Wiedergabe (GStreamer samt
Decodern) und Labeldruck (cairo/Pango) funktionieren, zeichnet ein Testlabel als PNG und beendet
sich. Bericht und PNG landen im angegebenen Ordner (sonst im aktuellen). Exit-Code 0 = alles gut,
1 = Fehler (auch unbehandelte Ausnahmen während des Laufs zählen).
"""
import os
import sys
import traceback

from gi.repository import GLib

FLAG = "--smoke-test"
DELAY_S = 8
DECODERS = ("mp3", "flac", "wav", "aiff", "aac")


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
                            ("Labeldruck", self._labels), ("Drucker-Anschlüsse", self._ports)):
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
        for element in ("playbin", "uridecodebin", "audioconvert", "audioresample", "appsink",
                        "autoaudiosink"):
            self._log(f"Element {element}", Gst.ElementFactory.find(element) is not None)
        registry = Gst.Registry.get()
        decoders = [f.get_name() for f in registry.get_feature_list(Gst.ElementFactory)
                    if "Decoder" in (f.get_metadata("klass") or "") and
                    "Audio" in (f.get_metadata("klass") or "")]
        for kind in DECODERS:
            found = [d for d in decoders if kind in d]
            self._log(f"Decoder für {kind}: {', '.join(found[:3]) or 'keiner'}",
                      bool(found) or kind in ("wav", "aiff"))      # wav/aiff brauchen nur Parser

    def _labels(self):
        import labelrender as lr
        import ptouch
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
        surface = renderer.render(tracks, color=True)
        path = os.path.join(self.folder, "smoke-label.png")
        surface.write_to_png(path)
        lines = lr.label_lines(renderer.render(tracks))
        job = ptouch.build_job(lines)
        self._log(f"Testlabel {surface.get_width()} Punkte lang, Auftrag {len(job)} Byte -> {path}",
                  len(lines) == surface.get_width() and job.endswith(b"\x1a"))

    def _ports(self):
        import ptouch
        self._log(f"Serielle Anschlüsse: {', '.join(ptouch.list_ports()) or 'keine'}")

    def finish(self, status):
        report = os.path.join(self.folder, "smoke-test.txt")
        with open(report, "w", encoding="utf-8") as file:
            file.write("\n".join(self.lines) + "\n")
        return 1 if self.failed or status else 0
