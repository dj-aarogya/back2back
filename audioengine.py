"""Gemeinsame Audio-Engine für alle Decks: eine GStreamer-Pipeline, ein Mixer, eine Ausgabe.

Jedes Deck ist ein Zweig (Datei → Dekoder → Vinyl-Stufe → scaletempo → Lautstärke) am selben Mixer
(audiomixer). Es gibt nur eine Ausgabe und damit nur eine Uhr: Die Decks laufen sampelgenau
gleich schnell, ohne dass eine Ausgabe einer fremden Uhr nachgeführt werden muss (das knackt
oder leiert). Die Audio-Verarbeitung läuft in GStreamers eigenen Threads, nicht in Python.

Der Mixer arbeitet „live“: Er gibt im Takt der Uhr aus und wartet nicht auf Zweige, die gerade
keine Daten liefern (pausierte Decks). Ein Zweig, der springt (Flush-Seek), bekommt am Mixer
einen Versatz (Pad-Offset), sodass seine neuen Daten „ab jetzt“ eingeplant werden.

Die Abspielposition eines Decks ergibt sich aus der Uhr der Pipeline, der Latenz der Ausgabe und
den Segmenten, die der Zweig in den Mixer geschickt hat; so sind die Positionen beider Decks
direkt vergleichbar.
"""
import os
import sys
import threading
import time

import numpy as np

import gi
from gi.repository import GLib

try:
    gi.require_version("Gst", "1.0")
    from gi.repository import Gst
    Gst.init(None)
    HAVE_GST = True
except (ValueError, ImportError):
    Gst = None
    HAVE_GST = False

RATE = 48000                     # Abtastrate der Mischung
# gst-python 1.28 verbietet, einen fremden Puffer direkt zu ändern; ältere kennen den Fehler nicht (leer: fängt nichts)
NOT_WRITABLE = getattr(Gst, "NotWritableMiniObject", ())
# Latenz-Stufen (Experteneinstellung): ms Vorlauf beim Einplanen eines Sprungs (so weit voraus
# muss der Dekoder liefern), ms Vorrat für das Ausgabegerät (clocksync), die Puffergröße, die
# beim Gerät angefragt wird (None: dessen Standard, bei PulseAudio 200 ms), und ms Spielraum am
# Mixer: so lange wartet er auf ein Deck, das unter Last (Rechner beschäftigt) zu spät liefert –
# danach mischt er ohne dessen Ton weiter (Aussetzer)
LATENCY_MODES = {"low": (40, 30, 40, 20), "normal": (80, 60, None, 40), "high": (120, 150, None, 80)}
# macOS: scaletempo liefert dort unregelmäßiger (gemessen auf einem Intel-Mac, GStreamer 1.28: im
# schlechtesten Fall nur 4 ms vor der Zeit am Gerät); mit 40 oder 80 ms Spielraum am Mixer fehlten
# immer wieder Stücke (Knistern, Stottern), mit 150 ms klang es sauber
MIXER_WAIT_MACOS = {"low": 150, "normal": 150, "high": 250}
if sys.platform == "darwin":
    LATENCY_MODES = {mode: values[:3] + (max(values[3], MIXER_WAIT_MACOS[mode]),)
                     for mode, values in LATENCY_MODES.items()}
# Windows (wasapisink, directsoundsink): Das Gerät holt sich seinen ganzen Puffer im Voraus (Standard
# 200 ms). Was später als diese Zeit vor dem Hörbarwerden ankommt, liegt schon hinter der Lesestelle
# und wird ohne Fehlermeldung verworfen – mit 60 ms Vorrat blieb die Wiedergabe ganz stumm. Deshalb
# dort immer ein eigener, kleinerer Puffer und deutlich mehr Vorrat als dieser
DEVICE_SLACK_WINDOWS = 40        # ms zusätzliche Latenz, damit der Mixer den Vorrat auch liefern kann
if sys.platform == "win32":
    LATENCY_MODES = {"low": (40, 110, 40, 20), "normal": (80, 150, 80, 40), "high": (120, 220, 150, 80)}
DEFAULT_LATENCY = "normal"
# Meldungen aus den Streaming-Threads an GTK (Deck bereit, Track zu Ende) mit normaler Priorität.
# Die von idle_add liegt unter der des Neuzeichnens: Zeichnet GTK beim Abspielen ohne Pause
# (vermutlich so unter Windows), kämen sie nie dran – das Deck bliebe stumm, am Ende hielte es nicht an
NOTIFY = GLib.PRIORITY_DEFAULT
# scaletempo setzt den Ton aus Stücken zusammen (Schritt, Überlappung, Suche nach dem besten Anschluss). Mit seinen
# Vorgaben (30 ms, 20 %, 14 ms) ist die Überlappung kürzer als eine Schwingung tiefer Töne, und der Anschluss passt oft
# nicht: Gehaltene Töne und Akkorde leierten, sogar bei Originaltempo. Gemessen an Akkorden, Anteil der Störung: 0 dB, mit
# diesen Werten -80 dB (Originaltempo) bzw. -25 dB (2 % schneller). Dafür schwanken Schläge bei stark geändertem Tempo etwas mehr: bei ±8 % um
# bis zu 9 statt 4 ms, bei Originaltempo gar nicht
STRETCH = {"stride": 60, "overlap": 0.5, "search": 18}
PREROLL = 160                    # ms: so weit vor der Zielstelle beginnt ein Sprung (scaletempo
                                 # blendet die ersten ~110 ms aus der Stille ein; die liegen so im
                                 # Vorlauf, der am Ausgang verworfen wird – ein Cue auf der Kick
                                 # bleibt hörbar)
SEEK_RETRIES, SEEK_RETRY_MS = 20, 50    # abgelehnter Sprung: so oft und in diesem Abstand noch einmal
READY_WAIT = 0.4                 # s: so lange darf ein Dekoder beim Umbau für den ersten Ton brauchen
REQUIRED = ("audiomixer", "uridecodebin", "audioconvert", "audioresample", "volume")


def missing_elements():
    """Namen fehlender GStreamer-Elemente (leer = alles da)."""
    if not HAVE_GST:
        return list(REQUIRED)
    return [name for name in REQUIRED if Gst.ElementFactory.find(name) is None]


def tempo_available():
    """Tempo ändern geht nur mit scaletempo (hält dabei die Tonhöhe)."""
    return HAVE_GST and Gst.ElementFactory.find("scaletempo") is not None


_COPY_ALL = (Gst.BufferCopyFlags.FLAGS | Gst.BufferCopyFlags.TIMESTAMPS | Gst.BufferCopyFlags.META
             | Gst.BufferCopyFlags.MEMORY) if Gst is not None else 0


DRIFT_TOLERANCE = 200                    # ms, siehe _configure_device
MAP_KEEP = 1.5                          # s: so lange nach ihrem Ende bleiben Einträge im Plan (> Latenz)
MAP_LIMIT = 64                          # höchstens so viele Einträge im Plan der Positionen (Channel._map)


def _configure_device(element, ms=None):
    """Audiogerät einstellen (auch in Bins wie autoaudiosink): Puffergröße `ms` (None = Standard)
    und Toleranz beim Nachführen. Das Gerät wird der Systemuhr nachgeführt; ab der halben Toleranz
    Abweichung springt es (hörbar). Der Standard (40 ms) ist zu knapp: Die Zeitangabe von
    PulseAudio, vor allem über PipeWire, schwankt sägezahnartig um 10–20 ms und mehr – das Gerät
    sprang alle paar Sekunden, die Wiedergabe klang zerhackt. Echte Abweichung der Uhren
    (typisch < 0,1 ‰) erreicht 100 ms erst nach einer guten Viertelstunde."""
    if isinstance(element, Gst.Bin):
        for child in element.children:
            _configure_device(child, ms)
        return
    if element.find_property("drift-tolerance") is not None:
        element.set_property("drift-tolerance", DRIFT_TOLERANCE * 1000)
    if ms and element.find_property("buffer-time") is not None:
        element.set_property("buffer-time", ms * 1000)
        if element.find_property("latency-time") is not None:
            element.set_property("latency-time", min(10, ms // 4) * 1000)


def _stretch_rate(rate):
    """Tempo für scaletempo, nie genau 1: bei 1 schaltet es auf Durchreichen, und jeder Wechsel
    zwischen den Betriebsarten verschiebt das Deck um einige 10 ms (Puffer wird verworfen bzw.
    neu gefüllt) – beim Loslassen von Anschieben/Bremsen, an Schleifen. So läuft es immer mit
    derselben Verzögerung. Abweichung: 0,4 ms pro Stunde."""
    return 1.0 + 1e-7 if rate == 1.0 else rate


def stretch_delay(rate, keylock=True):
    """Ausgleich (ns) für eine Verzögerung des Tons durch scaletempo gegenüber dem Plan
    (Segmentanfang, mitgezählter Vorrat). Gemessen mit Klicktracks am Ausgang des Mixers, zwei
    Decks zur selben Zeit gestartet (GStreamer 1.24): Ein Deck mit Keylock liegt ohne Ausgleich
    innerhalb von ±3 ms neben einem ohne Keylock (die Vinyl-Stufe hat keine Verzögerung), je nach
    Tempo und Inhalt; zwei Decks mit Keylock bei 0.92/1.08 um 3 ms, bei 0.84/1.16 um 8 ms. Der
    frühere feste Ausgleich (34,5 ms, je Tempo etwas weniger) plante Decks mit Keylock um so viel zu
    früh ein – das fiel nicht auf, solange beide Decks Keylock hatten, und lag bei verschiedenen
    Tempi weiter daneben (5,6 bzw. 13,6 ms). Deshalb: kein Ausgleich."""
    return 0


class Resampler:
    """Vinyl-Modus (Keylock aus): spielt den Ton schneller bzw. langsamer ab, die Tonhöhe ändert
    sich mit – wie am Plattenspieler. Nimmt das Tempo aus dem Segment (step); je `step`
    Eingangs-Samples kommt ein Ausgangs-Sample. Gefensterte Sinc-Interpolation (16 Stützstellen,
    Kaiser-Fenster, 1024 Zwischenstellen je Sample), beim Schnellerspielen mit tieferer Grenze
    gegen Aliasing; stufenlos über Puffer- und Segmentgrenzen hinweg (Tempowechsel und Schleifen
    ohne Knacken). Verzögerung: 8 Samples (0,17 ms)."""

    HALF = 8                                   # Stützstellen je Seite
    PHASES = 1024

    def __init__(self):
        self.step = 1.0
        self._cutoff = None
        self._table = None
        self._offsets = np.arange(-self.HALF + 1, self.HALF + 1)      # -7 … 8
        self.reset()

    def reset(self):
        self._hist = np.zeros((self.HALF - 1, 2), dtype=np.float32)   # Stille vor dem ersten Sample
        self._pos = float(self.HALF - 1)

    def _weights(self):
        """Tabelle [Zwischenstelle, Stützstelle]; neu bei anderer Grenzfrequenz."""
        cutoff = 0.95 / max(1.0, self.step)
        if self._table is None or abs(cutoff - self._cutoff) > 0.002:
            frac = np.arange(self.PHASES)[:, None] / self.PHASES
            x = self._offsets[None, :] - frac
            # Kaiser-Fenster an der Stelle x (−HALF … HALF)
            beta = 8.0
            arg = np.clip(1.0 - (x / self.HALF) ** 2, 0.0, None)
            window = np.i0(beta * np.sqrt(arg)) / np.i0(beta)
            table = cutoff * np.sinc(cutoff * x) * window
            table /= table.sum(axis=1, keepdims=True)                  # Gleichanteil bleibt
            self._table, self._cutoff = table.astype(np.float32), cutoff
        return self._table

    def process(self, samples):
        """samples: (n, 2) float32 -> umgerechnete (m, 2) float32 (m ≈ n / step)."""
        buf = np.concatenate((self._hist, samples))
        n = len(buf)
        step = self.step
        last = n - 1 - self.HALF                  # größte Lesestelle, für die alle Stützstellen da sind
        count = int(np.floor((last - self._pos) / step)) + 1 if last >= self._pos else 0
        if count > 0:
            p = self._pos + np.arange(count) * step
            i = p.astype(np.int64)
            phase = ((p - i) * self.PHASES).astype(np.int64)
            weights = self._weights()[np.minimum(phase, self.PHASES - 1)]          # (m, 16)
            taps = i[:, None] + self._offsets[None, :]                              # (m, 16)
            # je Kanal getrennt: deutlich schneller als ein gemeinsames einsum über (m, 16, 2)
            left = np.ascontiguousarray(buf[:, 0])
            right = np.ascontiguousarray(buf[:, 1])
            out = np.stack(((weights * left[taps]).sum(axis=1),
                            (weights * right[taps]).sum(axis=1)), axis=1)
            self._pos += count * step
        else:
            out = np.zeros((0, 2), dtype=np.float32)
        keep = int(self._pos) - (self.HALF - 1)   # ab der ersten Stützstelle der nächsten Stelle
        self._hist = buf[keep:]
        self._pos -= keep
        return out.astype(np.float32, copy=False)


CAPS = f"audio/x-raw,format=F32LE,layout=interleaved,channels=2,rate={RATE}"


def _caps():
    return Gst.Caps.from_string(CAPS)


class Engine:
    """Die eine Pipeline. Über get() erreichbar; wird beim ersten Deck aufgebaut."""

    def __init__(self, make_sink):
        self._make_sink = make_sink              # Funktion: Gerätename -> Element oder None
        self._device = ""
        self._channels = set()
        self._players = []                       # Besitzer der Zweige (für Gerätewechsel)
        self._latency = 0
        self.pipeline = None
        self.margin, self.headroom, self._buffer, self._wait = LATENCY_MODES[_latency_mode]
        self._build()

    # ---------- Aufbau ----------
    def _build(self):
        pipeline = Gst.Pipeline.new("decks")
        # force-live: im Takt der Uhr mischen, ohne auf pausierte Zweige zu warten
        mixer = Gst.ElementFactory.make("audiomixer", "mixer")
        if mixer.find_property("force-live") is not None:
            mixer = Gst.parse_launch("audiomixer name=mixer force-live=true")
            live = "false"
        else:                                    # ältere GStreamer: die Live-Quelle gibt den Takt vor
            live = "true"
        # Ein stiller Eingang, der immer läuft. Ohne ihn wäre ein einzelnes Deck der einzige aktive: Der Mixer
        # reichte jeden Sprung (Flush) bis zum Audiogerät durch, leerte dessen Vorrat (rund 0,25 s Stille), und
        # nach dem Anlaufen ging die Uhr des Geräts nach – Sekunden später sprang es noch einmal (Knacken)
        # Fast stumm (-200 dB) statt wave=silence: Reine Stille trüge die Marke „Lücke“, und der Ausgang gäbe sie
        # nicht weiter, sein Vorrat liefe leer. Sie erst hinter dem Mixer zu entfernen (_clear_gap) hieße, dass
        # dort jeder Puffer auf Python wartet
        silence = Gst.parse_bin_from_description(
            f"audiotestsrc is-live={live} wave=sine volume=1e-10 samplesperbuffer=480 ! capsfilter caps={CAPS}", True)
        if mixer.find_property("ignore-inactive-pads") is not None:
            mixer.set_property("ignore-inactive-pads", True)
        # Spielraum: wartet der Mixer kurz auf ein Deck (Pause, Sprung), kommt die Ausgabe
        # trotzdem rechtzeitig – sonst ruckt das andere Deck
        mixer.set_property("latency", self._wait * Gst.MSECOND)
        capsfilter = Gst.ElementFactory.make("capsfilter", None)
        capsfilter.set_property("caps", _caps())
        convert = Gst.ElementFactory.make("audioconvert", None)
        resample = Gst.ElementFactory.make("audioresample", None)
        sink = self._make_sink(self._device) or Gst.ElementFactory.make("autoaudiosink", None)
        # Takt vor dem Ausgang: Audiogeräte nehmen Daten auf Vorrat an (Ringpuffer, oft 200 ms
        # und mehr). Ohne Takt mischte der Mixer so weit voraus – Pause, Cue und Tempo griffen
        # erst nach diesem Vorrat. clocksync gibt nur „headroom“ ms vor der Zeit weiter
        pace = Gst.ElementFactory.make("clocksync", None)
        if pace is not None:
            pace.set_property("ts-offset", -self.headroom * Gst.MSECOND)
        else:
            pace = Gst.ElementFactory.make("identity", None)
        for element in (mixer, capsfilter, convert, resample, pace, sink):
            pipeline.add(element)
        mixer.link(capsfilter)
        capsfilter.link(convert)
        convert.link(resample)
        resample.link(pace)
        pace.link(sink)
        pipeline.add(silence)
        silence.link(mixer)
        if sys.platform == "win32":
            capsfilter.get_static_pad("src").add_probe(Gst.PadProbeType.BUFFER, self._clear_gap)
        bus = pipeline.get_bus()
        bus.add_signal_watch()
        # „Segment fertig“ (Ende einer Schleife) kommt nicht über den Bus: die Pipeline fasst diese
        # Meldungen aller Zweige zusammen; Channel liest stattdessen das Ereignis im eigenen Zweig
        self._bus_ids = [bus.connect("message::error", self._on_error),
                         bus.connect("message::latency", self._on_latency)]
        self.pipeline, self.mixer, self._bus = pipeline, mixer, bus
        # Immer die Systemuhr: clocksync hält die Daten bis kurz vor ihrer Zeit zurück. Eine Uhr,
        # die erst mit den Daten im Gerät läuft (pipewiresink u. a.), stünde dann still – die
        # Ausgabe hinge oder liefe stockend und verzerrt. Das Gerät wird der Systemuhr nachgeführt
        pipeline.use_clock(Gst.SystemClock.obtain())
        pipeline.set_state(Gst.State.READY)
        _configure_device(sink, self._buffer)
        pipeline.set_state(Gst.State.PLAYING)
        self._query_latency()

    @staticmethod
    def _clear_gap(_pad, info):
        """Windows: Stille des Mixers als normalen Ton weitergeben. Bei einem
        als Lücke (GAP) markierten Puffer wartet der Ausgang, bis die Lücke zu hören wäre, und der ganze
        Vorrat ist verbraucht. Was danach kommt, ist zu spät; der Mixer holt hastig auf, findet dabei am
        Deck noch keine Daten und gibt die nächste Lücke aus: Von der Wiedergabe blieben nur Bruchstücke."""
        buffer = info.get_buffer()
        if buffer is not None:
            buffer.unset_flags(Gst.BufferFlags.GAP)
        return Gst.PadProbeReturn.OK

    def _teardown(self):
        if self.pipeline is None:
            return
        self.pipeline.set_state(Gst.State.NULL)
        for handler in self._bus_ids:
            self._bus.disconnect(handler)
        self._bus.remove_signal_watch()
        self.pipeline = None

    def _release_channels(self):
        """Alle Zweige abbauen, solange der Mixer noch läuft. Mit der Pipeline zusammen ginge es nicht
        sicher: Dort hält zuerst der Ausgang an, der Mixer steht, und ein Zweig, der gerade sein
        Tempo ändert (Sync, Seek ohne Flush), wartet auf ihn – das Programm hinge."""
        for channel in list(self._channels):
            channel.release()

    def shutdown(self):
        self._release_channels()
        self._teardown()

    # ---------- Ausgabegerät ----------
    def add_player(self, player):
        if player not in self._players:
            self._players.append(player)

    def remove_player(self, player):
        if player in self._players:
            self._players.remove(player)

    def set_device(self, name):
        """Ausgabegerät wechseln: Pipeline neu aufbauen; die Decks spielen an derselben Stelle weiter."""
        name = name or ""
        if name == self._device:
            return
        self._device = name
        self._rebuild()

    def set_latency_mode(self, mode):
        """Latenz-Stufe wechseln (siehe LATENCY_MODES); baut die Pipeline neu auf."""
        values = LATENCY_MODES.get(mode, LATENCY_MODES[DEFAULT_LATENCY])
        if values == (self.margin, self.headroom, self._buffer, self._wait):
            return
        self.margin, self.headroom, self._buffer, self._wait = values
        self._rebuild()

    def _rebuild(self):
        """Pipeline neu aufbauen; die Decks spielen an derselben Stelle weiter."""
        states = [(player, player._engine_snapshot()) for player in self._players]
        self._release_channels()
        for player, _state in states:
            player._engine_drop()
        self._teardown()
        self._channels.clear()
        self._latency = 0
        self._build()
        # Erst wenn die Ausgabe läuft, kommen die Decks dazu, und zwar nacheinander: Auf dem Mac lieferte
        # beim ersten Wechsel nach dem Programmstart der zweite Dekoder nie Ton, wenn beide zugleich
        # anliefen. Bleibt einer trotzdem stumm, gleich noch einmal neu. Die Sprünge zur Stelle
        # folgen gemeinsam danach (Hauptschleife). Die Wartezeiten sind Obergrenzen
        self.pipeline.get_state(500 * Gst.MSECOND)
        for player, state in states:
            player._engine_restore(state)
            channel = player._channel
            if state is not None and channel is not None and not channel.wait_ready(READY_WAIT):
                print(f"Deck lieferte nach dem Umbau keinen Ton, gleich noch einmal: {channel.describe()}",
                      file=sys.stderr, flush=True)
                player._engine_restore(state)
                if player._channel is not None:
                    player._channel.wait_ready(READY_WAIT)

    # ---------- Zeit ----------
    def running_time(self):
        """Laufzeit der Pipeline in ns (gleiche Basis für alle Zweige); None vor dem Start."""
        clock = self.pipeline.get_clock() if self.pipeline is not None else None
        if clock is None:
            return None
        return clock.get_time() - self.pipeline.get_base_time()

    def base_time(self):
        """Basiszeit der Pipeline (ns, Uhrzeit bei Laufzeit 0); ändert sich, wenn die Laufzeit
        neu beginnt."""
        return self.pipeline.get_base_time() if self.pipeline is not None else 0

    def audible_time(self):
        """Laufzeit, die gerade zu hören ist (Laufzeit minus Latenz der Ausgabe)."""
        now = self.running_time()
        if now is None:
            return None
        if not self._latency:
            self._query_latency()
        return now - self._latency

    def _query_latency(self):
        """Latenz der Ausgabe bestimmen und der Pipeline fest vorgeben. Der Mixer meldet seine
        (Spielraum + Pufferlänge) als „nicht live“, weil kein Zweig live ist – die Pipeline
        rechnete sonst mit 0, und jedes kurze Warten des Mixers käme zu spät beim Ausgang an."""
        latency = 0
        for pad_or_bin in (self.mixer.get_static_pad("src"), self.pipeline):
            query = Gst.Query.new_latency()
            if pad_or_bin.query(query):
                latency = max(latency, query.parse_latency()[1])
        if latency and sys.platform == "win32":  # sonst mischt der Mixer nur knapp vor dem Gerät her
            latency += DEVICE_SLACK_WINDOWS * Gst.MSECOND
        if latency and self.pipeline.get_latency() != latency:
            self.pipeline.set_latency(latency)
            self.pipeline.recalculate_latency()
        self._latency = latency

    def _on_latency(self, _bus, message):
        self.pipeline.recalculate_latency()
        self._query_latency()

    # ---------- Zweige ----------
    def add_channel(self, channel):
        self._channels.add(channel)

    def remove_channel(self, channel):
        self._channels.discard(channel)

    def _channel_of(self, message):
        for channel in self._channels:
            if message.src is channel.bin or message.src.has_ancestor(channel.bin):
                return channel
        return None

    def _on_error(self, _bus, message):
        err, _debug = message.parse_error()
        channel = self._channel_of(message)
        if channel is not None:
            channel.failed(err.message)
        else:                                    # Ausgabe oder Mixer: betrifft alle
            for player in self._players:
                player._engine_failed(err.message)


_engine = None
_latency_mode = DEFAULT_LATENCY


def set_latency_mode(mode):
    """Latenz-Stufe für die Engine (gilt sofort oder beim Aufbau)."""
    global _latency_mode
    _latency_mode = mode if mode in LATENCY_MODES else DEFAULT_LATENCY
    if _engine is not None:
        _engine.set_latency_mode(_latency_mode)


def get(make_sink):
    global _engine
    if _engine is None:
        _engine = Engine(make_sink)
    return _engine


def shutdown():
    global _engine
    if _engine is not None:
        _engine.shutdown()
        _engine = None


class Channel:
    """Ein Zweig der Engine für eine Datei. Angehalten (pausiert, gestoppt, eben geladen) ist der
    Zweig blockiert: Er dekodiert nichts weiter, der Mixer spielt für ihn Stille. Abspielen ist
    immer ein Sprung an die gewünschte Stelle (mit Flush), damit die Daten neu eingeplant werden.

    Schleifen schneidet der Zweig selbst: Der Dekoder läuft ohne Ende; erreicht er das Schleifenende,
    wird dort abgeschnitten und ohne Flush zum Anfang gesprungen. Bis das neue Segment kommt, wird
    verworfen, was der Dekoder noch liefert (MP3-Dekoder geben nach einem Seek erst noch alte
    Frames aus). Ende verschieben oder Schleife beenden braucht so gar keinen Seek.

    Rückrufe (im GTK-Thread): on_eos(), on_error(Text)."""

    def __init__(self, engine, path, on_eos, on_error):
        self.engine = engine
        self._on_eos, self._on_error = on_eos, on_error
        self._lock = threading.Lock()
        # Was wann zu hören ist: [(Laufzeit inkl. Versatz, Position in ns, Tempo)] – ab der Laufzeit
        # läuft die Position mit dem Tempo weiter
        self._map = []
        self._last_segment = None                # zuletzt gesehenes Segment am Ausgang
        self._wrap_from = {}                     # Seek ohne Flush (seqnum) -> Position, bis zu der vorher dekodiert war
        self._flushed = True                     # nächstes Segment bekommt einen neuen Versatz
        self._hold = 0.0                         # Position, solange blockiert / bis es losgeht
        self._block_id = None
        self._ready_event = threading.Event()    # wie _ready, zum Warten (wait_ready)
        self._ready = False                      # erster Puffer ist da: Sprünge möglich
        self._active = False                     # der letzte Sprung soll spielen (nicht angehalten)
        self._pending = None                     # (Position, Tempo, abspielen)
        self._released = False
        self._wrap_thread = None                 # Seek ohne Flush unterwegs (_wrap)
        self._failed_seeks = 0                   # so oft nacheinander hat der Zweig den Sprung abgelehnt
        self._retry_id = 0
        self.sought = 0.0                        # letzter Sprung (time.monotonic)
        self._settling = False                   # gleich folgt ein Sprung: keinen neuen beginnen
        self._out_start, self._out_samples = None, 0   # fortlaufende Zeitstempel seit dem Sprung
        self._out_segment = None                 # Segment am Mixer (das nach dem Sprung)
        self._out_end = None                     # Laufzeit (inkl. Versatz) bis zu der dekodiert ist
        self._in_end = None                      # Position (ns), bis zu der der Dekoder geliefert hat
        self._waiting = False                    # Seek ohne Flush unterwegs: bis zum Segment verwerfen
        self._loop = None                        # (Anfang, Ende) in ns
        self._rate = 1.0
        self._clipping = False                   # eigener, gekürzter Puffer wird weitergegeben
        self._preroll = 0.0                      # Vorlauf (Sekunden Track) des laufenden Sprungs
        self._skip = 0                           # so viele Samples am Ausgang noch verwerfen
        self._audible_from = 0                   # Laufzeit, ab der der Sprung zu hören ist
        self._start_at = None                    # gewünschte Laufzeit der Zielstelle (Sync) oder None
        self._bridge = None                      # Plan-Eintrag, der bis zum Hörbarwerden weiter gilt
        self._trimming = False

        self.bin = Gst.Bin.new(None)
        decode = Gst.ElementFactory.make("uridecodebin", None)
        decode.set_property("uri", GLib.filename_to_uri(os.path.abspath(path), None))
        convert = self._convert = Gst.ElementFactory.make("audioconvert", None)
        resample = Gst.ElementFactory.make("audioresample", None)
        incaps = Gst.ElementFactory.make("capsfilter", None)     # festes Format: Schneiden geht
        incaps.set_property("caps", _caps())                     # nach Samples
        vinyl = Gst.ElementFactory.make("identity", None)        # Vinyl-Stufe (Keylock aus)
        tempo = Gst.ElementFactory.make("scaletempo", None) or Gst.ElementFactory.make("identity", None)
        convert2 = Gst.ElementFactory.make("audioconvert", None)
        resample2 = Gst.ElementFactory.make("audioresample", None)
        capsfilter = Gst.ElementFactory.make("capsfilter", None)
        capsfilter.set_property("caps", _caps())
        self._volume = Gst.ElementFactory.make("volume", None)
        chain = (convert, resample, incaps, vinyl, tempo, convert2, resample2, capsfilter, self._volume)
        self.bin.add(decode)
        for element in chain:
            self.bin.add(element)
        for left, right in zip(chain, chain[1:]):
            left.link(right)
        decode.connect("pad-added", self._on_pad_added, convert.get_static_pad("sink"))
        self._src = Gst.GhostPad.new("src", self._volume.get_static_pad("src"))
        self.bin.add_pad(self._src)
        self._src.add_probe(Gst.PadProbeType.EVENT_DOWNSTREAM | Gst.PadProbeType.EVENT_FLUSH,
                            self._on_event)
        self._src.add_probe(Gst.PadProbeType.BUFFER, self._on_buffer)
        # Vorrat von scaletempo mitzählen: Es leert ihn bei einem Sprung (Flush) nicht, gibt danach
        # also erst alten Ton aus. Hinein gehen Samples, heraus Samples mal Tempo
        self._held = 0.0                         # Samples (Eingang), die scaletempo gerade hält
        self._held_rate = 1.0                    # Tempo, mit dem scaletempo gerade ausgibt
        self._held_start = 0                     # Anfang des Eingangssegments (scaletempo schneidet davor ab)
        self._full = self._stride = float("inf")
        if tempo.get_factory() is not None and tempo.get_factory().get_name() == "scaletempo":
            for name, value in STRETCH.items():
                tempo.set_property(name, value)
            # voller Vorrat (Suchfenster + Schritt + Überlappung) und Schritt, in Samples
            self._stride = tempo.get_property("stride") * RATE / 1000.0
            self._full = (tempo.get_property("search") * RATE / 1000.0 + self._stride
                          + int(self._stride * tempo.get_property("overlap")))
            tempo.get_static_pad("sink").add_probe(
                Gst.PadProbeType.BUFFER | Gst.PadProbeType.EVENT_DOWNSTREAM, self._on_stretch_in)
            tempo.get_static_pad("src").add_probe(
                Gst.PadProbeType.BUFFER | Gst.PadProbeType.EVENT_DOWNSTREAM, self._on_stretch_out)
        # Keylock: scaletempo hält die Tonhöhe. Aus: die Vinyl-Stufe rechnet das Tempo um und gibt
        # scaletempo Tempo 1,0000001 – nicht genau 1: dann reichte es durch und verwürfe beim
        # Zurückschalten seinen Vorrat (der Ton käme um den neu gefüllten Vorrat zu spät). So
        # arbeitet es in beiden Modi gleich, und die Zählung seines Vorrats stimmt weiter. scaletempo
        # schreibt sein Tempo ins Segment (applied_rate); das der Vinyl-Stufe kommt am Ausgang über
        # die Segmentnummer dazu (_vinyl_rates). Umgeschaltet wird mit einem Sprung (Flush):
        # _keylock_next gilt ab dem nächsten Flush, _keylock ist der Stand im Streaming-Thread
        self._keylock = self._keylock_next = True
        self._resampler = Resampler()
        self._map_vinyl = 1.0                    # Tempo der Vinyl-Stufe im zuletzt eingeplanten Segment
        self._vinyl_pushing = False
        self._vinyl_start = 0                    # Anfang des Segments (Zeitstempel umrechnen)
        self._vinyl_rates = {}                   # Segmentnummer -> Tempo der Vinyl-Stufe
        self._vinyl_src = vinyl.get_static_pad("src")
        self._vinyl_src.add_probe(Gst.PadProbeType.BUFFER | Gst.PadProbeType.EVENT_DOWNSTREAM
                                  | Gst.PadProbeType.EVENT_FLUSH, self._on_vinyl)
        self._in = incaps.get_static_pad("src")
        self._in.add_probe(Gst.PadProbeType.BUFFER | Gst.PadProbeType.EVENT_DOWNSTREAM
                           | Gst.PadProbeType.EVENT_FLUSH, self._on_decoded)
        self._block()                            # bis abgespielt wird: nur den ersten Puffer holen

        engine.pipeline.add(self.bin)
        self._mixpad = engine.mixer.request_pad_simple("sink_%u")
        self._src.link(self._mixpad)
        engine.add_channel(self)
        self.bin.sync_state_with_parent()

    @staticmethod
    def _on_pad_added(_decode, pad, target):
        caps = pad.get_current_caps() or pad.query_caps(None)
        if caps is not None and caps.get_size() and caps.get_structure(0).get_name().startswith("audio/"):
            if not target.is_linked():
                pad.link(target)

    # ---------- Blockieren ----------
    def _block(self):
        if self._block_id is None:
            self._block_id = self._src.add_probe(
                Gst.PadProbeType.BLOCK | Gst.PadProbeType.BUFFER | Gst.PadProbeType.BUFFER_LIST,
                self._on_blocked)

    def _unblock(self):
        if self._block_id is not None:
            self._src.remove_probe(self._block_id)
            self._block_id = None

    @property
    def blocked(self):
        return self._block_id is not None

    @property
    def playing(self):
        return self._active and not self.blocked

    def _on_blocked(self, _pad, _info):
        if not self._ready:
            self._ready = True
            self._ready_event.set()
            GLib.idle_add(self._run_pending, priority=NOTIFY)
        return Gst.PadProbeReturn.OK             # bleibt blockiert, bis der Probe entfernt wird

    def wait_ready(self, seconds):
        """Höchstens so lange auf den ersten Puffer des Dekoders warten; False, wenn keiner kam."""
        return self._ready_event.wait(seconds)

    def _run_pending(self):
        pending, self._pending = self._pending, None
        if pending is not None and not self._released:
            self.seek(*pending)
        return GLib.SOURCE_REMOVE

    # ---------- Ereignisse aus dem Zweig (Streaming-Thread) ----------
    def _on_event(self, _pad, info):
        event = info.get_event()
        kind = event.type
        if kind == Gst.EventType.FLUSH_STOP:
            with self._lock:
                self._map = []
                self._last_segment = None
                self._flushed = True
                self._out_start, self._out_samples = None, 0
                self._out_segment = self._out_end = None
                self._skip = 0
        elif kind == Gst.EventType.SEGMENT:
            segment = event.parse_segment().copy()
            with self._lock:
                if self._flushed and self._active:
                    # nach einem Sprung: Segmentanfang „jetzt + Rand“ spielen
                    self._flushed = False
                    now = self.engine.running_time() or 0
                    earliest = now + self.engine.margin * Gst.MSECOND
                    # Die Zielstelle kommt um „target“: frühestens jetzt + Rand, oder zu der Laufzeit,
                    # die seek(at=…) verlangt hat (Sync). Der Vorlauf davor wird am Ausgang verworfen;
                    # kommt der Sprung zu spät für „at“, wird entsprechend mehr verworfen – die
                    # Stelle liegt dann trotzdem genau dort, wo sie zu dieser Zeit sein soll
                    target = self._start_at
                    if target is None or not earliest - 5 * Gst.SECOND < target < earliest + 5 * Gst.SECOND:
                        target = earliest
                    stretch = abs(segment.applied_rate * segment.rate) or 1.0     # scaletempo
                    rate = stretch * self._vinyl_rate(event)                    # insgesamt
                    lead = int(self._preroll / rate * Gst.SECOND)
                    # vor dem neuen Ton kommt, was scaletempo noch vom alten hält (mit dem neuen Tempo)
                    # Mehr als den vollen Vorrat hält scaletempo nie: Kam kurz vor dem Flush noch
                    # ein Puffer hinein, hat es dafür schon einen Schritt gerechnet (und den Vorrat
                    # verkürzt); die Ausgabe ging im Flush verloren und wurde nicht mitgezählt
                    held = max(0.0, self._held)
                    while held >= self._full:
                        held -= self._stride * self._held_rate
                    self._held = held
                    stale = int(held / RATE / stretch * Gst.SECOND)
                    first = max(target, earliest)        # ab hier zu hören
                    start = target - lead - stale        # hier käme das erste Sample nach dem Sprung
                    self._skip = (first - start) * RATE // Gst.SECOND     # alter Ton und Vorlauf
                    self._audible_from = first
                    self._mixpad.set_offset(start - segment.to_running_time(Gst.Format.TIME, segment.position))
                    # zu hören ist der Segmentanfang nach dem alten Ton, um die Verzögerung von
                    # scaletempo später
                    self._map = [(start + stale + stretch_delay(rate, self._keylock), segment.position, rate)]
                    self._map_vinyl = self._vinyl_rate(event)
                    self._last_segment = segment
                    # Bezug ist der Segmentanfang, nicht der Zeitstempel des ersten Puffers: den rechnet
                    # scaletempo aus dem Eingangspuffer, der seinen Vorrat gefüllt hat – je nach dessen
                    # Größe liegt er bis zu einer Pufferlänge (oft 10,7 ms) hinter dem Anfang
                    self._out_start, self._out_samples = segment.position, 0
                    self._out_segment = segment
                elif self._last_segment is not None and self._last_segment.is_equal(segment):
                    # dasselbe Segment noch einmal: verworfene „sticky“ Ereignisse schickt das Pad
                    # vor jedem Puffer erneut
                    return Gst.PadProbeReturn.DROP
                elif not self._flushed:          # Fortsetzung (Schleife, Tempo): nahtlos dahinter
                    # Start = Ende dessen, was schon am Mixer ist (die Puffer werden lückenlos
                    # dahinter gestempelt); die Basis des Segments ist nicht bei jedem Dekoder
                    # fortlaufend (MP3 beginnt nach Seeks ohne Flush wieder bei 0)
                    # scaletempo spielt danach erst seinen Vorrat an bisherigem Ton aus, schon mit dem
                    # neuen Tempo; die neue Stelle kommt, wenn er leer ist. Der Vorrat ist der Abstand
                    # zwischen dem, was hier am Ausgang zu hören ist, und dem, wie weit vorher dekodiert
                    # war. Bei einem Tempowechsel geht der Ton so nahtlos weiter, bei einer Schleife
                    # springt er, wenn der Vorrat aufgebraucht ist
                    stretch = abs(segment.applied_rate * segment.rate) or 1.0
                    rate = stretch * self._vinyl_rate(event)
                    start = self._out_end
                    if start is None:
                        start = segment.to_running_time(Gst.Format.TIME, segment.position) \
                            + self._mixpad.get_offset()
                    here = self._map_at(start)
                    until = self._wrap_from.pop(event.get_seqnum(), None)
                    entries = []
                    if here is not None and until is not None and until > here:
                        # erst der Vorrat (alter Ton): scaletempo streckt ihn schon mit dem neuen
                        # Tempo; umgerechnet hat ihn die Vinyl-Stufe (ohne Keylock) aber noch mit dem alten
                        old = stretch * self._map_vinyl
                        entries.append((start, here, old))
                        start += int((until - here) / old)
                    entries.append((start, segment.position, rate))
                    self._map = self._prune(self._map + entries)
                    self._map_vinyl = self._vinyl_rate(event)
                    self._last_segment = segment
                    # nicht weitergeben: der Mixer bleibt im Segment nach dem Sprung, die Puffer
                    # werden fortlaufend gestempelt (siehe _on_buffer)
                    return Gst.PadProbeReturn.DROP
        elif kind == Gst.EventType.EOS:
            GLib.idle_add(self._emit_eos, priority=NOTIFY)
        return Gst.PadProbeReturn.OK

    def _on_buffer(self, _pad, info):
        """Stempelt die Puffer seit dem letzten Sprung lückenlos hintereinander. scaletempo gibt
        den Ton durchgehend aus, setzt aber an jeder Segmentgrenze (Schleife, Tempowechsel) die
        Zeitstempel neu an – der Mixer sähe Überlappungen und Lücken (hörbare Aussetzer)."""
        buffer = info.get_buffer()
        if buffer is None:
            return Gst.PadProbeReturn.OK
        if self._skip and not self._trimming:      # Vorlauf eines Sprungs verwerfen
            samples = buffer.get_size() // 8
            if samples <= self._skip:
                self._skip -= samples
                if self._out_start is None and buffer.pts not in (-1, Gst.CLOCK_TIME_NONE):
                    self._out_start = buffer.pts
                if self._out_start is not None:
                    self._out_samples += samples   # die Zeit läuft weiter, nur ohne Ton
                return Gst.PadProbeReturn.DROP
            rest = buffer.copy_region(_COPY_ALL, self._skip * 8, (samples - self._skip) * 8)
            rest.pts = buffer.pts
            if self._out_start is None and buffer.pts not in (-1, Gst.CLOCK_TIME_NONE):
                self._out_start = buffer.pts
            if self._out_start is not None:
                self._out_samples += self._skip
            self._skip = 0
            self._trimming = True
            try:
                _pad.push(rest)
            finally:
                self._trimming = False
            return Gst.PadProbeReturn.DROP
        if self._out_start is None:
            self._out_start = buffer.pts
        if self._out_start in (-1, Gst.CLOCK_TIME_NONE):
            return Gst.PadProbeReturn.OK
        samples = buffer.get_size() // 8           # F32LE, 2 Kanäle
        pts = self._out_start + self._out_samples * Gst.SECOND // RATE
        duration = (self._out_samples + samples) * Gst.SECOND // RATE - self._out_samples * Gst.SECOND // RATE
        try:
            buffer.pts, buffer.duration = pts, duration
        except NOT_WRITABLE:
            del buffer                             # sonst gäbe es zwei Besitzer und damit eine Kopie
            with info.writable_object() as writable:
                writable.pts, writable.duration = pts, duration
        self._out_samples += samples
        if self._out_segment is not None:
            end = self._out_segment.to_running_time(Gst.Format.TIME, pts + duration)
            if end not in (-1, Gst.CLOCK_TIME_NONE):
                self._out_end = end + self._mixpad.get_offset()
        return Gst.PadProbeReturn.OK

    def _on_stretch_in(self, _pad, info):
        if info.type & Gst.PadProbeType.BUFFER:
            buffer = info.get_buffer()
            if buffer is not None:
                samples = buffer.get_size() // 8
                if buffer.pts not in (-1, Gst.CLOCK_TIME_NONE) and buffer.pts < self._held_start:
                    samples -= (self._held_start - buffer.pts) * RATE // Gst.SECOND   # wird abgeschnitten
                with self._lock:
                    self._held += max(0, samples)
        elif info.get_event().type == Gst.EventType.SEGMENT:
            self._held_start = info.get_event().parse_segment().start
        return Gst.PadProbeReturn.OK

    def _on_stretch_out(self, _pad, info):
        if info.type & Gst.PadProbeType.BUFFER:
            buffer = info.get_buffer()
            if buffer is not None:
                # Nach jeder Ausgabe hält scaletempo weniger als seinen vollen Vorrat (Suchfenster +
                # Schritt + Überlappung), aber höchstens einen Schritt weniger: Zählfehler (etwa ein
                # MP3-Frame, den scaletempo abschneidet) bleiben so begrenzt
                with self._lock:
                    self._held -= buffer.get_size() // 8 * self._held_rate
                    self._held = min(self._full, max(self._full - self._stride * self._held_rate,
                                                     self._held))
        elif info.get_event().type == Gst.EventType.SEGMENT:
            segment = info.get_event().parse_segment()
            self._held_rate = abs(segment.applied_rate * segment.rate) or 1.0
        return Gst.PadProbeReturn.OK

    def _on_vinyl(self, pad, info):
        """Vinyl-Stufe (Streaming-Thread): bei Keylock aus Tempo umrechnen statt scaletempo."""
        if self._vinyl_pushing:
            return Gst.PadProbeReturn.OK
        if info.type & Gst.PadProbeType.BUFFER:
            if self._keylock:
                return Gst.PadProbeReturn.OK
            buffer = info.get_buffer()
            if buffer is None:
                return Gst.PadProbeReturn.OK
            data = buffer.extract_dup(0, buffer.get_size())
            samples = np.frombuffer(data, dtype=np.float32).reshape(-1, 2)
            out = self._resampler.process(samples)
            if len(out):
                new = Gst.Buffer.new_wrapped(out.tobytes())
                # Zeitstempel im umgerechneten Segment (am Ausgang ohnehin fortlaufend neu gestempelt)
                if buffer.pts not in (-1, Gst.CLOCK_TIME_NONE):
                    new.pts = self._vinyl_start + int((buffer.pts - self._vinyl_start) / self._resampler.step)
                new.duration = len(out) * Gst.SECOND // RATE
                self._push_vinyl(lambda: pad.push(new))
            return Gst.PadProbeReturn.DROP
        event = info.get_event()
        if event.type == Gst.EventType.FLUSH_STOP:
            # erst hier umschalten: alles davor gehört noch zum alten Modus
            with self._lock:
                self._keylock = self._keylock_next
            self._resampler.reset()
            return Gst.PadProbeReturn.OK
        if event.type != Gst.EventType.SEGMENT:
            return Gst.PadProbeReturn.OK
        with self._lock:                         # Fortsetzung ohne Flush: Keylock im Lauf umgeschaltet
            switched, self._keylock = self._keylock != self._keylock_next, self._keylock_next
        if switched:
            self._resampler.reset()
        if not self._keylock:
            segment = event.parse_segment().copy()
            rate = abs(segment.rate) or 1.0
            self._resampler.step = rate
            self._vinyl_start = segment.start
            with self._lock:
                self._vinyl_rates[event.get_seqnum()] = rate
                while len(self._vinyl_rates) > 32:
                    self._vinyl_rates.pop(next(iter(self._vinyl_rates)))
            if segment.stop not in (-1, Gst.CLOCK_TIME_NONE):
                segment.stop = int((segment.stop - segment.start) / rate + segment.start)
            segment.rate = _stretch_rate(1.0)        # scaletempo: strecken um (fast) nichts
            new = Gst.Event.new_segment(segment)
            new.set_seqnum(event.get_seqnum())      # Zuordnung (Schleifen, Tempo) über die Nummer
            self._push_vinyl(lambda: pad.push_event(new))
            return Gst.PadProbeReturn.DROP
        return Gst.PadProbeReturn.OK

    def _vinyl_rate(self, event):
        """Tempo der Vinyl-Stufe für das Segment `event` (1, wenn es nicht durch sie kam). Mit Lock."""
        return self._vinyl_rates.get(event.get_seqnum(), 1.0)

    def _push_vinyl(self, push):
        self._vinyl_pushing = True
        try:
            push()
        finally:
            self._vinyl_pushing = False

    def _on_decoded(self, pad, info):
        """Vor scaletempo (Streaming-Thread): merkt, wie weit der Dekoder ist, schneidet am
        Schleifenende und verwirft nach Seeks ohne Flush bis zum neuen Segment."""
        if info.type & Gst.PadProbeType.BUFFER:
            if self._clipping:
                return Gst.PadProbeReturn.OK
            buffer = info.get_buffer()
            if buffer is None or buffer.pts in (-1, Gst.CLOCK_TIME_NONE):
                return Gst.PadProbeReturn.OK
            pts = buffer.pts
            end = pts + buffer.get_size() // 8 * Gst.SECOND // RATE
            clipped = None
            with self._lock:
                if self._waiting:
                    return Gst.PadProbeReturn.DROP
                loop = self._loop
                if loop is not None and end > loop[1] and pts < loop[1] + Gst.MSECOND:
                    keep = (loop[1] - pts) * RATE // Gst.SECOND if loop[1] > pts else 0
                    if keep > 0:
                        clipped = buffer.copy_region(_COPY_ALL, 0, keep * 8)
                        clipped.pts = pts
                        clipped.duration = keep * Gst.SECOND // RATE
                    self._in_end = loop[1]
                    self._wrap(loop[0])
                elif loop is not None and pts >= loop[1]:
                    # schon hinter dem Ende (Schleife später gesetzt): an die passende Stelle
                    self._in_end = pts
                    self._wrap(loop[0] + (pts - loop[0]) % (loop[1] - loop[0]))
                    return Gst.PadProbeReturn.DROP
                else:
                    self._in_end = end
                    return Gst.PadProbeReturn.OK
            if clipped is not None:
                self._clipping = True
                try:
                    pad.push(clipped)
                finally:
                    self._clipping = False
            return Gst.PadProbeReturn.DROP
        event = info.get_event()
        if event.type == Gst.EventType.FLUSH_STOP:
            with self._lock:
                self._in_end = None
                self._waiting = False
        elif event.type == Gst.EventType.SEGMENT:
            segment = event.parse_segment()
            with self._lock:
                if self._waiting:
                    self._waiting = False
                if self._in_end is not None:     # Seek ohne Flush: bis hierher war dekodiert
                    self._wrap_from[event.get_seqnum()] = self._in_end
                    if len(self._wrap_from) > 16:
                        self._wrap_from.pop(next(iter(self._wrap_from)))
                self._in_end = segment.position
                if abs(segment.rate - _stretch_rate(self._rate)) > 1e-9:
                    # Tempo wurde geändert, während ein Seek unterwegs war: gleich nachholen
                    self._wrap(segment.position)
        return Gst.PadProbeReturn.OK

    def _wrap(self, target):
        """Seek ohne Flush nach `target` (ns) mit dem aktuellen Tempo, aus einem eigenen Thread
        (im Streaming-Thread selbst ginge es nicht). Aufruf mit gehaltenem Lock."""
        # Vor dem ersten Puffer (nicht bereit) nie: Es folgt ohnehin ein Sprung mit dem richtigen Tempo,
        # und ein Seek mitten im Anlaufen des Dekoders kann ihn aus dem Tritt bringen
        if self._released or self._settling or not self._ready:
            return
        self._waiting = True
        rate = _stretch_rate(self._rate)
        self._wrap_thread = threading.Thread(target=self._send_wrap, args=(target, rate), daemon=True)
        self._wrap_thread.start()

    def _send_wrap(self, target, rate):
        ok = self._send_seek(Gst.Event.new_seek(
            rate, Gst.Format.TIME, Gst.SeekFlags.ACCURATE,
            Gst.SeekType.SET, int(target), Gst.SeekType.NONE, -1))
        if not ok:
            with self._lock:
                self._waiting = False

    def _send_seek(self, event):
        """Über das Pad, nicht über das Element: Element.send_event hält dessen Zustandssperre, bis der
        Sprung durch ist. Bei nur einem Deck reicht der Flush bis zur Ausgabe und braucht dort die Sperre
        der Pipeline. Lässt GStreamer die in dem Moment nach dem letzten Flush wieder anlaufen, hält sein
        Thread sie und wartet auf die des Elements: Das Programm stand für immer."""
        return self._volume.get_static_pad("src").send_event(event)

    def _settle(self):
        """Einen Seek ohne Flush (Tempo, Schleife) zu Ende kommen lassen, bevor der Zweig gesperrt,
        neu angefahren oder abgebaut wird. Er wartet auf den Streaming-Thread; hinge der an der Sperre
        oder am vollen Mixer, warteten der nächste Sprung und er gegenseitig aufeinander – das Deck
        oder das ganze Programm stand. Der geleerte Mixer-Eingang nimmt nichts an, der Thread kommt
        also sofort frei; der Sprung danach (mit Flush) öffnet ihn wieder."""
        with self._lock:
            self._settling = True
            wrap = self._wrap_thread
        if wrap is None or not wrap.is_alive():
            return
        self._mixpad.send_event(Gst.Event.new_flush_start())
        self._unblock()
        wrap.join(1.0)

    def _emit_eos(self):
        if not self._released:
            self._on_eos()
        return GLib.SOURCE_REMOVE

    def failed(self, message):
        if not self._released:
            self._on_error(message)

    # ---------- Steuerung (GTK-Thread) ----------
    def seek(self, position, rate=1.0, play=True, at=None, bridge=False):
        """Springt (mit Flush) nach `position` (Sekunden) mit Tempo `rate`. play=False: an der
        Stelle angehalten bleiben. at: Laufzeit der Pipeline (ns, siehe Engine.running_time), zu der
        `position` am Mixer sein soll (für einen Start im Takt eines anderen Decks); None = sofort."""
        position = max(0.0, position)
        self._hold = position
        self.sought = time.monotonic()
        self._cancel_retry()
        with self._lock:
            # bridge: Die Stelle geht nahtlos weiter (Keylock umgeschaltet) – bis der neue Ton zu
            # hören ist, gilt für die Anzeige der bisherige Plan weiter, statt auf die Zielstelle
            # zu springen und dort zu warten
            # Gemerkt in Uhrzeit (Laufzeit + Basiszeit der Pipeline)
            now = self.engine.running_time() if bridge else None
            entry = self._entry(self._map, now) if now is not None else None
            self._bridge = None if entry is None else (
                entry[0] + self.engine.base_time(), entry[1], entry[2])
            self._rate = rate
            # at gilt für den Ton; geplant wird um die Verzögerung von scaletempo früher
            self._start_at = at - stretch_delay(rate, self._keylock_next) if play and at is not None else None
        if not self._ready:
            self._pending = (position, rate, play, at)
            return True
        self._settle()
        self._block()
        with self._lock:
            self._active = play
        self._preroll = min(PREROLL / 1000.0, position) if play else 0.0   # angehalten: wird
        # ohnehin neu gesprungen. Erst springen, dann freigeben: Der Flush verwirft einen noch
        # blockierten alten Puffer – freigegeben davor, käme er ohne Segment am Mixer an
        # („Got data flow before segment event“, kurzer Aussetzer)
        done = self._send_seek(Gst.Event.new_seek(
            _stretch_rate(rate), Gst.Format.TIME, Gst.SeekFlags.FLUSH | Gst.SeekFlags.ACCURATE,
            Gst.SeekType.SET, int((position - self._preroll) * Gst.SECOND), Gst.SeekType.NONE, -1))
        with self._lock:
            self._settling = False
        if not done and self._failed_seeks < SEEK_RETRIES:
            # Abgelehnt (der Dekoder ist noch nicht so weit): gesperrt lassen und gleich noch einmal.
            # Freigegeben hätte der Zweig keinen Plan, und das Deck stünde still, bis man es neu lädt
            self._failed_seeks += 1
            self._retry_id = GLib.timeout_add(SEEK_RETRY_MS, self._retry_seek, position, rate, play, at,
                                              priority=NOTIFY)
            return True
        if self._failed_seeks:
            print(f"Sprung {self._failed_seeks}-mal abgelehnt, {'dann gelungen' if done else 'aufgegeben'}: "
                  f"{self.describe()}", file=sys.stderr, flush=True)
        self._failed_seeks = 0
        if play:
            self._unblock()
        return done

    def _retry_seek(self, position, rate, play, at):
        self._retry_id = 0
        if not self._released:
            self.seek(position, rate, play, at)
        return GLib.SOURCE_REMOVE

    def _cancel_retry(self):
        if self._retry_id:
            GLib.source_remove(self._retry_id)
            self._retry_id = 0

    def set_rate(self, rate):
        """Tempo ohne Unterbrechung ändern (greift, sobald das schon Dekodierte gespielt ist).
        Gibt False zurück, wenn der Zweig nicht läuft (dann gilt es beim nächsten seek)."""
        with self._lock:
            self._rate = rate
            if not self._ready or self.blocked:
                return False
            if self._waiting:                    # das Segment danach holt es nach
                return True
            if self._in_end is None:
                return False
            self._wrap(self._in_end)
        return True

    def set_keylock(self, on):
        """Keylock an (scaletempo) oder aus (Vinyl). Läuft der Zweig, greift es nahtlos wie ein Tempowechsel:
        mit dem nächsten Segment. Gibt False zurück, wenn nicht (dann gilt es beim nächsten seek)."""
        with self._lock:
            if self._keylock_next == bool(on):
                return True
            self._keylock_next = bool(on)
            if not self._ready or self.blocked:
                return False
            if self._waiting:                    # das Segment danach nimmt es mit
                return True
            if self._in_end is None:
                return False
            # Was scaletempo noch vom bisherigen Ton hält, läuft im neuen Modus zu langsam (aus) oder zu schnell
            # (an). Um so viel weiter vorn bzw. hinten geht es weiter: Der Takt bleibt
            held = min(max(self._held, 0.0), self._full)
            shift = int(held / RATE * (self._rate - 1.0) * Gst.SECOND)
            self._wrap(max(0, self._in_end + (shift if not on else -shift)))
        return True

    def set_loop(self, start=None, end=None):
        """Schleife start..end (Sekunden) oder keine (None). Ist der Dekoder schon hinter dem
        Ende, geht es an der Stelle weiter, an der die Schleife jetzt wäre (im Takt)."""
        with self._lock:
            if start is None or end is None or end <= start:
                self._loop = None
                return
            loop = (int(start * Gst.SECOND), int(end * Gst.SECOND))
            self._loop = loop
            if (self._ready and not self.blocked and not self._waiting
                    and self._in_end is not None and self._in_end >= loop[1]):
                self._wrap(loop[0] + (self._in_end - loop[0]) % (loop[1] - loop[0]))

    def pause(self):
        """Anhalten an der Stelle, die gerade zu hören ist."""
        self._hold = self.position()
        self._cancel_retry()
        self._pending = None if self._pending is None else self._pending[:2] + (False, None)
        self._block()                            # erst blockieren, dann leeren (siehe seek)
        self._deactivate()

    def stop(self):
        self._hold = 0.0
        self._cancel_retry()
        self._pending = None
        self._block()
        self._deactivate()

    def _deactivate(self):
        """Den Zweig am Mixer leeren. Ein Pad, das seit dem Flush keine Daten bekommen hat, gilt
        als inaktiv (ignore-inactive-pads): der Mixer wartet dann nicht bei jedem Durchgang auf
        dieses Deck, was die Ausgabe sonst um eine Puffer-Länge verspätet (Ruck im anderen Deck).
        Weiter geht es ohnehin mit einem Sprung (Flush-Seek), der den Dekoder neu startet."""
        with self._lock:
            self._active = False
        if not self._ready:
            return
        # Erst wenn gerade kein Puffer zum Mixer unterwegs ist (die Sperre steht schon): Ein
        # Puffer, der danach am Mixer ankäme, fände dort kein Segment mehr („Got data flow before
        # segment event“). Geleert wird nur der Mixer-Eingang; der Ausgang des Zweigs behält sein
        # Segment, das danach auch wieder an den Mixer geht – ein Segment allein macht den
        # Eingang nicht wieder aktiv
        self._src.add_probe(Gst.PadProbeType.IDLE, self._flush_mixpad)

    def _flush_mixpad(self, _pad, _info):
        """Nur im GTK-Thread leeren. War beim Anhalten noch ein Puffer unterwegs, kommt der Aufruf aus
        dem Streaming-Thread, oft erst durch den Sprung gleich danach (Cue-Taste). Beide leerten dann
        gleichzeitig: Bei nur einem Deck reicht das bis zur Ausgabe, jeder hielt eine Sperre, die der
        andere brauchte, und das Programm stand."""
        if threading.current_thread() is not threading.main_thread():
            GLib.idle_add(self._flush_later, priority=NOTIFY)
            return Gst.PadProbeReturn.REMOVE
        with self._lock:
            skip = self._active or self._released     # inzwischen neu gestartet oder abgebaut
            segment = self._out_segment              # das Segment, das der Mixer zuletzt bekam
        if not skip:
            event = Gst.Event.new_segment(segment) if segment is not None else \
                self._src.get_sticky_event(Gst.EventType.SEGMENT, 0)
            self._mixpad.send_event(Gst.Event.new_flush_start())
            self._mixpad.send_event(Gst.Event.new_flush_stop(True))
            if event is not None:
                self._mixpad.send_event(event)
        return Gst.PadProbeReturn.REMOVE

    def _flush_later(self):
        if self.blocked and not self._released:
            self._deactivate()
        return GLib.SOURCE_REMOVE

    def position(self):
        """Abspielposition in Sekunden, wie sie gerade zu hören ist."""
        if self.blocked or not self._ready:
            return self._hold
        audible = self.engine.audible_time()
        position = None if audible is None else self.position_at(audible)
        return self._hold if position is None else position

    def starting(self):
        """True, solange ein Sprung noch nicht zu hören ist (die Position steht dann still)."""
        if not self._ready:                      # eben geladen: spielt, sobald der Dekoder bereit ist
            return self._pending is not None
        if self.blocked:
            return bool(self._retry_id)          # abgelehnter Sprung, gleich noch einmal
        audible = self.engine.audible_time()
        return audible is None or self.position_at(audible) is None

    def describe(self):
        """Zustand für die Fehlersuche (hängendes Deck)."""
        def state(element):
            result, now, pending = element.get_state(0)
            return f"{now.value_nick}/{pending.value_nick} ({result.value_nick})"
        pipeline = self.engine.pipeline
        now = self.engine.running_time()
        ahead = (self._map[0][0] - now) / Gst.SECOND if self._map and now is not None else 0.0
        return (f"bereit={self._ready} wartet={self._pending is not None} gesperrt={self.blocked} "
                f"geplant={bool(self._map)} in={ahead:.2f}s Zweig={state(self.bin)} "
                f"Ausgabe={state(pipeline) if pipeline is not None else '-'} "
                f"abgelehnt={self._failed_seeks} Ton da={self._in_end is not None} "
                f"Dekoder={'verbunden' if self._linked() else 'nicht verbunden'} hinten={self._behind()}")

    def _linked(self):
        pad = self._convert.get_static_pad("sink")
        return pad is not None and pad.is_linked()

    def _behind(self):
        """Bausteine des Zweigs, die noch nicht laufen (Fehlersuche)."""
        found, elements = [], self.bin.iterate_recurse()
        while True:
            result, element = elements.next()
            if result != Gst.IteratorResult.OK:
                return ",".join(found) or "-"
            now = element.get_state(0)[1]
            if now != Gst.State.PLAYING:
                found.append(f"{element.get_name()}:{now.value_nick}")

    def position_at(self, running):
        """Position (Sekunden), die zur Laufzeit `running` (ns, Pipeline) zu hören ist bzw. sein
        wird – über das jeweilige Segment hochgerechnet. None, solange nichts geplant ist."""
        with self._lock:
            entries = list(self._map)
            audible_from = self._audible_from
            bridge = self._bridge
        current = self._entry(entries, running) if running >= audible_from else None
        if current is None:                       # Sprung noch nicht zu hören
            if bridge is None:                    # nur nach seek(bridge=True)
                return None
            start, position, rate = bridge
            return max(0, position + (running + self.engine.base_time() - start) * rate) / Gst.SECOND
        start, position, rate = current
        return max(0, position + (running - start) * rate) / Gst.SECOND

    def planned_at(self, running):
        """Wie position_at, aber None, solange nach einem Sprung noch kein neuer Plan steht (statt
        der Stelle, an der es ohne den Sprung weiterginge)."""
        with self._lock:
            position = self._map_at(running)
        return None if position is None else max(0, position) / Gst.SECOND

    def _prune(self, entries):
        """Einträge des Plans ohne die schon vergangenen (bis auf den, der gerade gilt). Nicht
        einfach die letzten n: bei schnell folgenden Tempowechseln (Sync mit dynamischem Beatgrid)
        lägen sonst alle n noch in der Zukunft und die Position jetzt wäre unbekannt."""
        # position() fragt um die Latenz der Ausgabe zurück: Einträge bleiben, bis sie mit Abstand
        # hinter dem Hörbaren liegen (audible_time() nicht aus dem Streaming-Thread: fragt evtl. die
        # Pipeline nach der Latenz)
        now = self.engine.running_time()
        if now is not None:
            cutoff = now - int(MAP_KEEP * Gst.SECOND)
            while len(entries) > 1 and entries[1][0] <= cutoff:
                entries = entries[1:]
        return entries[-MAP_LIMIT:]

    @staticmethod
    def _entry(entries, running):
        current = None
        for entry in entries:
            if entry[0] <= running:
                current = entry
        return current

    def _map_at(self, running):
        """Position (ns), die zur Laufzeit zu hören ist; None ohne Plan. Mit Lock aufrufen."""
        current = self._entry(self._map, running)
        if current is None:
            return None
        start, position, rate = current
        return int(position + (running - start) * rate)

    def duration(self):
        ok, value = self._volume.query_duration(Gst.Format.TIME)
        return value / Gst.SECOND if ok and value > 0 else 0.0

    def set_volume(self, value, muted=False):
        self._volume.set_property("volume", max(0.0, value))
        self._volume.set_property("mute", bool(muted))

    def release(self):
        """Zweig abbauen (anderer Track, Gerätewechsel, Ende)."""
        if self._released:
            return
        self._cancel_retry()
        with self._lock:
            self._released = True                # ab hier kein _wrap mehr
        self.engine.remove_channel(self)
        pipeline = self.engine.pipeline
        if pipeline is not None:
            # Wartet der Zweig gerade am Mixer (dessen Vorrat ist voll), kommt er so sofort frei
            self._mixpad.send_event(Gst.Event.new_flush_start())
            self._settle()
        self._unblock()
        if pipeline is not None:
            # Das Leeren hält die Ausgabe an, wenn dieser Zweig der einzige aktive war; GStreamer fährt sie in
            # einem eigenen Thread wieder an, samt allen Zweigen. Träfe es dabei diesen, halb abgebaut, bräche
            # es ab, und die ganze Ausgabe stünde. Gesperrt lässt es ihn aus
            self.bin.set_locked_state(True)
            self.bin.set_state(Gst.State.NULL)
            # Den Mixer-Eingang wieder öffnen, bevor er wegfällt: War dieser Zweig der einzige aktive
            # Eingang, hat der Mixer das Leeren bis zum Ausgang durchgereicht. Ohne das Ende dazu
            # bliebe die ganze Ausgabe stehen, und kein weiterer Track spielte mehr
            self._mixpad.send_event(Gst.Event.new_flush_stop(True))
            self._src.unlink(self._mixpad)
            self.engine.mixer.release_request_pad(self._mixpad)
            pipeline.remove(self.bin)
