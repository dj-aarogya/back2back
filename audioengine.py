"""Gemeinsame Audio-Engine für alle Decks: eine GStreamer-Pipeline, ein Mixer, eine Ausgabe.

Jedes Deck ist ein Zweig (Datei → Dekoder → scaletempo → Lautstärke) am selben Mixer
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
import threading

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
MARGIN = 80                      # ms: so weit voraus wird ein Zweig nach einem Sprung eingeplant
REQUIRED = ("audiomixer", "uridecodebin", "audioconvert", "audioresample", "volume")


def missing_elements():
    """Namen fehlender GStreamer-Elemente (leer = alles da)."""
    if not HAVE_GST:
        return list(REQUIRED)
    return [name for name in REQUIRED if Gst.ElementFactory.find(name) is None]


def tempo_available():
    """Tempo ändern geht nur mit scaletempo (hält dabei die Tonhöhe)."""
    return HAVE_GST and Gst.ElementFactory.find("scaletempo") is not None


def _stretch_rate(rate):
    """Tempo für scaletempo, nie genau 1: bei 1 schaltet es auf Durchreichen, und jeder Wechsel
    zwischen den Betriebsarten verschiebt das Deck um einige 10 ms (Puffer wird verworfen bzw.
    neu gefüllt) – beim Loslassen von Anschieben/Bremsen, an Schleifen. So läuft es immer mit
    derselben Verzögerung. Abweichung: 0,4 ms pro Stunde."""
    return 1.0 + 1e-7 if rate == 1.0 else rate


def _caps():
    return Gst.Caps.from_string(f"audio/x-raw,format=F32LE,layout=interleaved,channels=2,rate={RATE}")


class Engine:
    """Die eine Pipeline. Über get() erreichbar; wird beim ersten Deck aufgebaut."""

    def __init__(self, make_sink):
        self._make_sink = make_sink              # Funktion: Gerätename -> Element oder None
        self._device = ""
        self._channels = set()
        self._players = []                       # Besitzer der Zweige (für Gerätewechsel)
        self._latency = 0
        self.pipeline = None
        self._build()

    # ---------- Aufbau ----------
    def _build(self):
        pipeline = Gst.Pipeline.new("decks")
        # force-live: im Takt der Uhr mischen, ohne auf pausierte Zweige zu warten
        mixer = Gst.ElementFactory.make("audiomixer", "mixer")
        if mixer.find_property("force-live") is not None:
            mixer = Gst.parse_launch("audiomixer name=mixer force-live=true")
            silence = None
        else:                                    # ältere GStreamer: eine stille Live-Quelle
            silence = Gst.parse_launch("audiotestsrc is-live=true wave=silence")
        if mixer.find_property("ignore-inactive-pads") is not None:
            mixer.set_property("ignore-inactive-pads", True)
        capsfilter = Gst.ElementFactory.make("capsfilter", None)
        capsfilter.set_property("caps", _caps())
        convert = Gst.ElementFactory.make("audioconvert", None)
        resample = Gst.ElementFactory.make("audioresample", None)
        sink = self._make_sink(self._device) or Gst.ElementFactory.make("autoaudiosink", None)
        for element in (mixer, capsfilter, convert, resample, sink):
            pipeline.add(element)
        mixer.link(capsfilter)
        capsfilter.link(convert)
        convert.link(resample)
        resample.link(sink)
        if silence is not None:
            pipeline.add(silence)
            silence.link(mixer)
        bus = pipeline.get_bus()
        bus.add_signal_watch()
        # „Segment fertig“ (Ende einer Schleife) kommt nicht über den Bus: die Pipeline fasst diese
        # Meldungen aller Zweige zusammen; Channel liest stattdessen das Ereignis im eigenen Zweig
        self._bus_ids = [bus.connect("message::error", self._on_error),
                         bus.connect("message::latency", self._on_latency)]
        self.pipeline, self.mixer, self._bus = pipeline, mixer, bus
        pipeline.set_state(Gst.State.PLAYING)

    def _teardown(self):
        if self.pipeline is None:
            return
        self.pipeline.set_state(Gst.State.NULL)
        for handler in self._bus_ids:
            self._bus.disconnect(handler)
        self._bus.remove_signal_watch()
        self.pipeline = None

    def shutdown(self):
        self._teardown()

    # ---------- Ausgabegerät ----------
    def add_player(self, player):
        if player not in self._players:
            self._players.append(player)

    def set_device(self, name):
        """Ausgabegerät wechseln: Pipeline neu aufbauen; die Decks spielen an derselben Stelle weiter."""
        name = name or ""
        if name == self._device:
            return
        self._device = name
        states = [(player, player._engine_snapshot()) for player in self._players]
        for player, _state in states:
            player._engine_drop()
        self._teardown()
        self._channels.clear()
        self._latency = 0
        self._build()
        for player, state in states:
            player._engine_restore(state)

    # ---------- Zeit ----------
    def running_time(self):
        """Laufzeit der Pipeline in ns (gleiche Basis für alle Zweige); None vor dem Start."""
        clock = self.pipeline.get_clock() if self.pipeline is not None else None
        if clock is None:
            return None
        return clock.get_time() - self.pipeline.get_base_time()

    def audible_time(self):
        """Laufzeit, die gerade zu hören ist (Laufzeit minus Latenz der Ausgabe)."""
        now = self.running_time()
        if now is None:
            return None
        if not self._latency:
            self._query_latency()
        return now - self._latency

    def _query_latency(self):
        query = Gst.Query.new_latency()
        if self.pipeline.query(query):
            _live, minimum, _maximum = query.parse_latency()
            self._latency = minimum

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

    Rückrufe (im GTK-Thread): on_eos(), on_error(Text), on_segment_done()."""

    def __init__(self, engine, path, on_eos, on_error, on_segment_done):
        self.engine = engine
        self._on_eos, self._on_error, self._on_segment_done = on_eos, on_error, on_segment_done
        self._lock = threading.Lock()
        self._segments = []                      # [(Start-Laufzeit inkl. Versatz, Segment)]
        self._flushed = True                     # nächstes Segment bekommt einen neuen Versatz
        self._hold = 0.0                         # Position, solange blockiert / bis es losgeht
        self._block_id = None
        self._ready = False                      # erster Puffer ist da: Sprünge möglich
        self._pending = None                     # (Position, Tempo, Schleifenende, abspielen)
        self._released = False
        self._out_start, self._out_samples = None, 0   # fortlaufende Zeitstempel seit dem Sprung
        self._out_segment = None                 # Segment am Mixer (das nach dem Sprung)
        self._out_end = None                     # Laufzeit (inkl. Versatz) bis zu der dekodiert ist
        self._in_end = None                      # Position (ns), bis zu der der Dekoder geliefert hat
        self._pushing = False

        self.bin = Gst.Bin.new(None)
        decode = Gst.ElementFactory.make("uridecodebin", None)
        decode.set_property("uri", GLib.filename_to_uri(os.path.abspath(path), None))
        convert = Gst.ElementFactory.make("audioconvert", None)
        resample = Gst.ElementFactory.make("audioresample", None)
        tempo = Gst.ElementFactory.make("scaletempo", None) or Gst.ElementFactory.make("identity", None)
        convert2 = Gst.ElementFactory.make("audioconvert", None)
        resample2 = Gst.ElementFactory.make("audioresample", None)
        capsfilter = Gst.ElementFactory.make("capsfilter", None)
        capsfilter.set_property("caps", _caps())
        self._volume = Gst.ElementFactory.make("volume", None)
        chain = (convert, resample, tempo, convert2, resample2, capsfilter, self._volume)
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
        convert.get_static_pad("sink").add_probe(
            Gst.PadProbeType.BUFFER | Gst.PadProbeType.EVENT_FLUSH, self._on_decoded)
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

    def _on_blocked(self, _pad, _info):
        if not self._ready:
            self._ready = True
            GLib.idle_add(self._run_pending)
        return Gst.PadProbeReturn.OK             # bleibt blockiert, bis der Probe entfernt wird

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
                self._segments = []
                self._flushed = True
                self._out_start, self._out_samples = None, 0
                self._out_segment = self._out_end = None
        elif kind == Gst.EventType.SEGMENT:
            if self._pushing:                    # das eigene, schon angepasste Segment
                return Gst.PadProbeReturn.OK
            segment = event.parse_segment().copy()
            replace = False
            with self._lock:
                if self._flushed and not self.blocked:
                    # nach einem Sprung: Segmentanfang „jetzt + Rand“ spielen
                    self._flushed = False
                    now = self.engine.running_time() or 0
                    start = now + MARGIN * Gst.MSECOND
                    self._mixpad.set_offset(start - segment.to_running_time(Gst.Format.TIME, segment.position))
                    self._segments = [(start, segment)]
                    self._out_start, self._out_samples = None, 0
                    # ohne Ende weitergeben: das Schleifenende braucht nur der Dekoder, am Mixer
                    # würde es den (neu gestempelten) Ausgang abschneiden
                    replace = segment.stop not in (-1, Gst.CLOCK_TIME_NONE)
                    self._out_segment = segment
                elif self._segments and self._segments[-1][1].is_equal(segment):
                    # dasselbe Segment noch einmal: verworfene „sticky“ Ereignisse schickt das Pad
                    # vor jedem Puffer erneut
                    return Gst.PadProbeReturn.DROP
                elif not self._flushed:          # Fortsetzung (Schleife, Tempo): nahtlos dahinter
                    # die neuen Daten beginnen bei segment.position (bei Seeks ohne Flush liegt
                    # segment.start davor)
                    # Start = Ende dessen, was schon am Mixer ist (die Puffer werden lückenlos
                    # dahinter gestempelt); die Basis des Segments ist nicht bei jedem Dekoder
                    # fortlaufend (MP3 beginnt nach Seeks ohne Flush wieder bei 0)
                    start = self._out_end
                    if start is None:
                        start = segment.to_running_time(Gst.Format.TIME, segment.position) \
                            + self._mixpad.get_offset()
                    self._segments = (self._segments + [(start, segment)])[-8:]
                    # nicht weitergeben: der Mixer bleibt im Segment nach dem Sprung, die Puffer
                    # werden fortlaufend gestempelt (siehe _on_buffer)
                    return Gst.PadProbeReturn.DROP
            if replace:
                segment.stop = Gst.CLOCK_TIME_NONE
                self._pushing = True
                try:
                    self._src.push_event(Gst.Event.new_segment(segment))
                finally:
                    self._pushing = False
                return Gst.PadProbeReturn.DROP
        elif kind == Gst.EventType.SEGMENT_DONE:  # Schleifenende erreicht
            GLib.idle_add(self._emit_segment_done)
        elif kind == Gst.EventType.EOS:
            GLib.idle_add(self._emit_eos)
        return Gst.PadProbeReturn.OK

    def _on_buffer(self, _pad, info):
        """Stempelt die Puffer seit dem letzten Sprung lückenlos hintereinander. scaletempo gibt
        den Ton durchgehend aus, setzt aber an jeder Segmentgrenze (Schleife, Tempowechsel) die
        Zeitstempel neu an – der Mixer sähe Überlappungen und Lücken (hörbare Aussetzer)."""
        buffer = info.get_buffer()
        if buffer is None:
            return Gst.PadProbeReturn.OK
        if self._out_start is None:
            self._out_start = buffer.pts
        if self._out_start in (-1, Gst.CLOCK_TIME_NONE):
            return Gst.PadProbeReturn.OK
        samples = buffer.get_size() // 8           # F32LE, 2 Kanäle
        buffer.pts = self._out_start + self._out_samples * Gst.SECOND // RATE
        buffer.duration = (self._out_samples + samples) * Gst.SECOND // RATE \
            - self._out_samples * Gst.SECOND // RATE
        self._out_samples += samples
        if self._out_segment is not None:
            end = self._out_segment.to_running_time(Gst.Format.TIME, buffer.pts + buffer.duration)
            if end not in (-1, Gst.CLOCK_TIME_NONE):
                self._out_end = end + self._mixpad.get_offset()
        return Gst.PadProbeReturn.OK

    def _on_decoded(self, _pad, info):
        if info.type & Gst.PadProbeType.BUFFER:
            buffer = info.get_buffer()
            if buffer is not None and buffer.pts not in (-1, Gst.CLOCK_TIME_NONE):
                self._in_end = buffer.pts + max(0, buffer.duration if buffer.duration
                                                not in (-1, Gst.CLOCK_TIME_NONE) else 0)
        elif info.get_event().type == Gst.EventType.FLUSH_STOP:
            self._in_end = None
        return Gst.PadProbeReturn.OK

    def _emit_eos(self):
        if not self._released:
            self._on_eos()
        return GLib.SOURCE_REMOVE

    def failed(self, message):
        if not self._released:
            self._on_error(message)

    def _emit_segment_done(self):
        if not self._released:
            self._on_segment_done()
        return GLib.SOURCE_REMOVE

    # ---------- Steuerung (GTK-Thread) ----------
    def seek(self, position, rate=1.0, loop_end=None, play=True):
        """Springt nach `position` (Sekunden) mit Tempo `rate`; mit loop_end bis dorthin (dann
        meldet sich on_segment_done statt EOS). play=False: an der Stelle angehalten bleiben."""
        position = max(0.0, position)
        self._hold = position
        if not self._ready:
            self._pending = (position, rate, loop_end, play)
            return True
        if play:
            self._unblock()
        else:
            self._block()
        flags = Gst.SeekFlags.FLUSH | Gst.SeekFlags.ACCURATE
        stop_type, stop = Gst.SeekType.SET, -1
        if loop_end is not None:
            flags |= Gst.SeekFlags.SEGMENT
            stop = int(loop_end * Gst.SECOND)
        return self._volume.send_event(Gst.Event.new_seek(
            _stretch_rate(rate), Gst.Format.TIME, flags, Gst.SeekType.SET, int(position * Gst.SECOND), stop_type, stop))

    def continue_seek(self, rate, start=None, stop=None, segment=False):
        """Seek ohne Flush (nahtlos): neues Tempo, Schleifenanfang oder -ende. Nur bei laufendem
        Zweig; blockiert würde er warten. Gibt False zurück, wenn es nicht ging."""
        if not self._ready or self.blocked:
            return False
        rate = _stretch_rate(rate)
        if start is None and self._in_end is not None:
            # genau dort weiter, wo der Dekoder steht: ohne Startangabe nimmt mancher Dekoder
            # (MP3) die gerade hörbare Stelle und wiederholte das Stück dazwischen
            start = self._in_end / Gst.SECOND
        flags = Gst.SeekFlags.ACCURATE | (Gst.SeekFlags.SEGMENT if segment else Gst.SeekFlags.NONE)
        start_type = Gst.SeekType.NONE if start is None else Gst.SeekType.SET
        return self._volume.send_event(Gst.Event.new_seek(
            rate, Gst.Format.TIME, flags,
            start_type, int((start or 0) * Gst.SECOND),
            Gst.SeekType.SET, -1 if stop is None else int(stop * Gst.SECOND)))

    def pause(self):
        """Anhalten an der Stelle, die gerade zu hören ist."""
        self._hold = self.position()
        self._pending = None if self._pending is None else self._pending[:3] + (False,)
        self._block()

    def stop(self):
        self._hold = 0.0
        self._pending = None
        self._block()

    def position(self):
        """Abspielposition in Sekunden, wie sie gerade zu hören ist."""
        if self.blocked or not self._ready:
            return self._hold
        audible = self.engine.audible_time()
        position = None if audible is None else self.position_at(audible)
        return self._hold if position is None else position

    def position_at(self, running):
        """Position (Sekunden), die zur Laufzeit `running` (ns, Pipeline) zu hören ist bzw. sein
        wird – über das jeweilige Segment hochgerechnet. None, solange nichts geplant ist."""
        with self._lock:
            segments = list(self._segments)
        current = None
        for start, segment in segments:
            if start <= running:
                current = (start, segment)
        if current is None:                      # Sprung noch nicht zu hören
            return None
        start, segment = current
        inner = segment.to_running_time(Gst.Format.TIME, segment.position) + (running - start)
        position = segment.position_from_running_time(Gst.Format.TIME, max(0, inner))
        if position == Gst.CLOCK_TIME_NONE or position < 0:
            position = segment.stop if segment.stop not in (-1, Gst.CLOCK_TIME_NONE) else segment.position
        stream = segment.to_stream_time(Gst.Format.TIME, position)
        if stream == Gst.CLOCK_TIME_NONE or stream < 0:
            stream = position
        return stream / Gst.SECOND

    def decoded_position(self):
        """Bis wohin der Dekoder schon geliefert hat (Sekunden). Ein Seek ohne Flush setzt genau
        dort an; was davor liegt, wird noch gespielt."""
        if self._in_end is None:
            return self.position()
        return self._in_end / Gst.SECOND

    def next_position(self):
        """Position, an der ein Sprung mit Flush (Beginn bei „jetzt + Rand“) weiterspielen muss,
        damit das Deck im Takt bleibt."""
        now = self.engine.running_time()
        position = None if now is None or self.blocked else self.position_at(now + MARGIN * Gst.MSECOND)
        return self.position() if position is None else position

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
        self._released = True
        self.engine.remove_channel(self)
        pipeline = self.engine.pipeline
        self._unblock()
        if pipeline is not None:
            self.bin.set_state(Gst.State.NULL)
            self._src.unlink(self._mixpad)
            self.engine.mixer.release_request_pad(self._mixpad)
            pipeline.remove(self.bin)
