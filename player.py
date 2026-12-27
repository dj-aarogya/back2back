"""Audio-Player (ein Deck) auf Basis von GStreamer.

Abspielen, Pause, Stopp, Springen, Schleifen und Tempo. Alle Player spielen über die gemeinsame
Engine (audioengine): eine Pipeline, ein Mixer, eine Ausgabe, damit mehrere Decks exakt gleich
schnell laufen. Gesteuert wird aus der GLib-Hauptschleife von GTK.
Debian/Mint: sudo apt install gir1.2-gstreamer-1.0 gstreamer1.0-plugins-good \
gstreamer1.0-plugins-bad gstreamer1.0-plugins-ugly gstreamer1.0-libav
"""
import os
import sys
import time

import gi
gi.require_version("Gtk", "4.0")
from gi.repository import Gtk, GLib, GObject, Pango

import audioengine
import covers
import playlog

try:
    gi.require_version("Gst", "1.0")
    from gi.repository import Gst
    Gst.init(None)
    HAVE_GST = True
except (ValueError, ImportError):
    Gst = None
    HAVE_GST = False

GST_HINT = ("GStreamer ist nicht installiert. Unter Debian/Mint: sudo apt install "
            "gir1.2-gstreamer-1.0 gstreamer1.0-plugins-good gstreamer1.0-plugins-bad "
            "gstreamer1.0-plugins-ugly gstreamer1.0-libav")


DEVICE_SETTING = "audio_device"       # Name des Ausgabegeräts, leer = Systemstandard (nur dieses Gerät)
LATENCY_SETTING = "audio_latency"     # Latenz-Stufe der Wiedergabe (low/normal/high, nur dieses Gerät)
LATENCY_CHOICES = (("low", "Niedrig"), ("normal", "Normal"), ("high", "Hoch"))


def set_latency_mode(mode):
    """Latenz-Stufe der Wiedergabe (gilt für alle Decks; siehe audioengine.LATENCY_MODES)."""
    if HAVE_GST:
        audioengine.set_latency_mode(mode)


def _pulse_sinks():
    """Ausgabegeräte über PulseAudio (auch der Pulse-Dienst von PipeWire): Liste, oder None ohne
    Pulse-Server. Vorrang vor dem allgemeinen Gerätemonitor: Unter PipeWire liefert der nur noch
    PipeWire-Geräte, und deren pipewiresink läuft im Takt der Decks nicht sauber (zu schnell,
    verzerrt, hängt beim Start; Absturz beim Gerätewechsel im Geräteanbieter von PipeWire 1.0)."""
    factory = Gst.DeviceProviderFactory.find("pulsedeviceprovider")
    provider = factory.get() if factory is not None else None
    if provider is None:
        return None
    devices = [d for d in provider.get_devices() or [] if d.has_classes("Audio/Sink")]
    return devices or None


def output_devices():
    """Audio-Ausgabegeräte, die GStreamer kennt: [(Name, Gst.Device)], gleiche Namen durchnummeriert."""
    if not HAVE_GST:
        return []
    devices = _pulse_sinks()
    if devices is None:
        monitor = Gst.DeviceMonitor.new()
        monitor.add_filter("Audio/Sink", None)
        devices = monitor.get_devices() or []       # fragt die Geräte ab, ohne den Monitor zu starten
    result, seen = [], {}
    for device in devices:
        name = device.get_display_name() or "Gerät"
        seen[name] = seen.get(name, 0) + 1
        result.append((name if seen[name] == 1 else f"{name} ({seen[name]})", device))
    return result


def make_sink(name):
    """Ausgabe-Element für das Gerät `name`; None, wenn es fehlt (dann autoaudiosink). Für den
    Systemstandard pulsesink, wenn ein Pulse-Server läuft: autoaudiosink nähme je nach System
    pipewiresink (siehe _pulse_sinks)."""
    if not name:
        if Gst.ElementFactory.find("pulsesink") is not None and _pulse_sinks() is not None:
            return Gst.ElementFactory.make("pulsesink", None)
        return None
    for device_name, device in output_devices():
        if device_name == name:
            return device.create_element(None)
    return None


def fmt_time(seconds):
    s = int(seconds)
    return f"{s // 60}:{s % 60:02d}"


REVIVE_AFTER = (1.5, 4.0, 8.0)    # Sekunden, nach denen ein hängendes Deck neu geladen wird
TITLE_CHARS = 28                  # Breite der Titelanzeige in Zeichen, wenn genug Platz ist
TITLE_MIN_CHARS = 10              # so schmal darf sie bei Platzmangel werden
SCALE_MIN_WIDTH = 200             # Mindestbreite des Positionsbalkens in Pixeln (samt Rändern)

class PlayerBar(Gtk.Box):
    """Leiste mit Abspielen/Pause, Stopp, Titelanzeige, Positionsregler und Zeit."""
    __gsignals__ = {
        "error": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
        # Lautstärke oder Stummschaltung wurden vom Nutzer geändert (zum Speichern)
        "settings-changed": (GObject.SignalFlags.RUN_FIRST, None, ()),
        # Ein anderer Track wurde geladen (self.track)
        "track-changed": (GObject.SignalFlags.RUN_FIRST, None, ()),
        # Eine Schleife wurde gesetzt, geändert oder beendet (self.loop)
        "loop-changed": (GObject.SignalFlags.RUN_FIRST, None, ()),
    }

    def __init__(self, default_track=None):
        super().__init__(spacing=10, margin_top=6, margin_bottom=6,
                         margin_start=12, margin_end=12)
        self._default_track = default_track     # Funktion: Track für "Abspielen" ohne Titel
        self.track = None
        self._loaded_path = None                # Datei von track beim Laden (track.path kann sich ändern)
        self._channel = None                    # Zweig in der gemeinsamen Engine
        self._device = ""                       # Ausgabegerät (leer = Systemstandard)
        self._gain = 1.0                        # zusätzlicher Faktor, z. B. vom Crossfader
        self._rate = 1.0                        # Tempo (1.0 = Originaltempo, 1.08 = +8 %)
        self._keylock = True                    # aus: Vinyl-Modus, die Tonhöhe ändert sich mit
        self._shown = None                      # (Position, Zeitpunkt) der geglätteten Anzeige
        self._mode = "stopped"                  # "playing", "paused" oder "stopped"
        self._tick_id = 0
        self._duration = 0.0                    # Sekunden
        self._loop = None                       # aktive Schleife: (Start, Ende) in Sekunden
        self._volume = 80                       # 0-100 (Regler, wahrnehmungsnah umgerechnet)
        self._muted = False
        self._loading = False                   # unterdrückt Signale bei programmatischem Setzen
        # Sync: Funktion(Position) -> (Position, Laufzeit, Tempo) oder None. Ist sie gesetzt, beginnt
        # jedes Abspielen (Play, Cue, Sprung) an der gelieferten Stelle zur gelieferten Laufzeit der
        # Engine mit dem gelieferten Tempo
        self.sync_start = None
        self._revived = 0                       # so oft neu geladen, weil es nicht in Gang kam (_revive)
        self._jumped = None                     # letzter jump(): (Zweig, Uhrzeit ns, Zielstelle)

        self.play_button = Gtk.Button(icon_name="media-playback-start-symbolic",
                                      tooltip_text="Abspielen")
        self.play_button.connect("clicked", lambda b: self.toggle())
        self.stop_button = Gtk.Button(icon_name="media-playback-stop-symbolic",
                                      tooltip_text="Stopp")
        self.stop_button.connect("clicked", lambda b: self.stop())

        self.cover = Gtk.Image(pixel_size=44, icon_name="audio-x-generic-symbolic")
        # Titel: bis zu TITLE_CHARS Zeichen breit, bei Platzmangel bis TITLE_MIN_CHARS (dann mit "…");
        # er gibt vor dem Positionsbalken nach, der nie schmaler als SCALE_MIN_WIDTH wird
        self.title = Gtk.Label(label="Kein Titel", xalign=0, width_chars=TITLE_MIN_CHARS,
                               max_width_chars=TITLE_CHARS, ellipsize=Pango.EllipsizeMode.END)
        self.elapsed = Gtk.Label(label="0:00", width_chars=5)
        self.total = Gtk.Label(label="0:00", width_chars=5)

        self.scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 1, 1)
        self.scale.set_hexpand(True)
        self.scale.set_size_request(SCALE_MIN_WIDTH, -1)
        self.scale.set_draw_value(False)
        # "change-value" kommt nur bei Eingaben des Nutzers, nicht bei set_value()
        self.scale.connect("change-value", self._on_change_value)

        self.mute_button = Gtk.ToggleButton(icon_name="audio-volume-high-symbolic",
                                            tooltip_text="Stumm")
        self.mute_button.connect("toggled", self._on_mute_toggled)
        self.volume_scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 100, 1)
        self.volume_scale.set_draw_value(False)
        self.volume_scale.set_size_request(100, -1)
        self.volume_scale.set_tooltip_text("Lautstärke")
        self.volume_scale.set_value(self._volume)
        self.volume_scale.connect("value-changed", self._on_volume_changed)

        for widget in (self.play_button, self.stop_button, self.cover, self.title,
                       self.elapsed, self.scale, self.total,
                       self.mute_button, self.volume_scale):
            self.append(widget)
        self._update_ui()
        self._update_volume_icon()

    # ---------- Lautstärke ----------
    @property
    def volume(self):
        return self._volume

    @property
    def muted(self):
        return self._muted

    def set_volume(self, value):
        """Lautstärke 0-100 setzen (ohne settings-changed zu senden)."""
        self._volume = max(0, min(100, int(value)))
        self._loading = True
        self.volume_scale.set_value(self._volume)
        self._loading = False
        self._apply_volume()
        self._update_volume_icon()

    def set_muted(self, muted):
        self._muted = bool(muted)
        self._loading = True
        self.mute_button.set_active(self._muted)
        self._loading = False
        self._apply_volume()
        self._update_volume_icon()

    def _apply_volume(self):
        if self._channel is not None:
            # Regler 0-100 -> Faktor 0-1; kubisch, weil Lautstärke logarithmisch wahrgenommen wird
            self._channel.set_volume((self._volume / 100) ** 3 * self._gain, self._muted)

    def set_gain(self, gain):
        """Zusätzlicher Lautstärkefaktor 0–1 (Crossfader), unabhängig vom Regler."""
        gain = max(0.0, min(1.0, float(gain)))
        if abs(gain - self._gain) > 1e-4:
            self._gain = gain
            self._apply_volume()

    def _update_volume_icon(self):
        if self._muted or self._volume == 0:
            icon = "audio-volume-muted-symbolic"
        elif self._volume < 34:
            icon = "audio-volume-low-symbolic"
        elif self._volume < 67:
            icon = "audio-volume-medium-symbolic"
        else:
            icon = "audio-volume-high-symbolic"
        self.mute_button.set_icon_name(icon)

    def _on_volume_changed(self, scale):
        if self._loading:
            return
        self._volume = int(scale.get_value())
        if self._muted and self._volume > 0:        # Regler bewegen hebt die Stummschaltung auf
            self.set_muted(False)
        self._apply_volume()
        self._update_volume_icon()
        self.emit("settings-changed")

    def _on_mute_toggled(self, button):
        if self._loading:
            return
        self._muted = button.get_active()
        self._apply_volume()
        self._update_volume_icon()
        self.emit("settings-changed")

    # ---------- Engine ----------
    # Alle Player teilen sich eine Pipeline (audioengine): je Track ein Zweig am gemeinsamen Mixer.
    def _engine(self):
        if not HAVE_GST:
            self.emit("error", GST_HINT)
            return None
        missing = audioengine.missing_elements()
        if missing:
            self.emit("error", "GStreamer-Elemente fehlen: " + ", ".join(missing) + "\n" + GST_HINT)
            return None
        engine = audioengine.get(make_sink)
        engine.add_player(self)
        return engine

    def _new_channel(self, path):
        engine = self._engine()
        if engine is None:
            return None
        channel = audioengine.Channel(engine, path, self._on_eos, self._on_channel_error)
        self._channel = channel
        channel.set_keylock(self._keylock)
        self._apply_volume()
        return channel

    def _drop_channel(self):
        if self._channel is not None:
            self._channel.release()
            self._channel = None

    def set_output_device(self, name):
        """Ausgabegerät wählen (Name aus output_devices(), leer = Systemstandard). Gilt für alle
        Decks (eine gemeinsame Ausgabe); geladene Tracks spielen an derselben Stelle weiter."""
        name = name or ""
        if name == self._device:
            return
        self._device = name
        if HAVE_GST and not audioengine.missing_elements():
            audioengine.get(make_sink).set_device(name)

    # vom Gerätewechsel der Engine aufgerufen
    def _engine_snapshot(self):
        if self.track is None or self._mode == "stopped" or self._channel is None:
            return None
        return self.track, self._mode, self.position(), self._loop

    def _engine_drop(self):
        self._channel = None                     # die Pipeline wird ohnehin neu gebaut

    def _engine_restore(self, state):
        if state is None:
            if self.track is not None:
                self._mode = "stopped"
                self._update_ui()
            return
        track, mode, position, loop = state
        self._loop = loop
        self._start(track, position, play=mode == "playing", keep_loop=True)

    def _engine_failed(self, message):
        self.stop()
        self.emit("error", f"Wiedergabe fehlgeschlagen:\n{message}")

    # ---------- Tempo ----------
    @property
    def rate(self):
        return self._rate

    @property
    def keylock(self):
        return self._keylock

    @staticmethod
    def keylock_available():
        """Keylock abschalten (Vinyl-Modus): die Engine rechnet das Tempo dann selbst um."""
        return audioengine.HAVE_GST

    @staticmethod
    def tempo_available():
        return audioengine.tempo_available()

    def set_rate(self, rate):
        """Tempo setzen (1.0 = Original). Beim Abspielen ohne Unterbrechung: der neue Wert greift,
        sobald der bereits dekodierte Puffer gespielt ist (Bruchteile einer Sekunde)."""
        rate = max(0.25, min(4.0, float(rate)))
        if not self.tempo_available():
            rate = 1.0
        if abs(rate - self._rate) < 1e-6:
            return
        self._rate = rate
        if self._channel is None or self._mode != "playing":
            return                                  # gilt beim nächsten Abspielen
        if not self._channel.set_rate(rate):
            self._seek_to(self.position())          # Rückfall: kurzer Sprung an dieselbe Stelle

    def set_keylock(self, on):
        """Keylock an (Tonhöhe bleibt) oder aus (Vinyl). Beim Abspielen geht es an derselben
        Stelle im neuen Modus weiter (kurzer Sprung, im Takt wie beim Sync-Start)."""
        on = bool(on)
        if on == self._keylock:
            return
        self._keylock = on
        if self._channel is None:
            return
        self._channel.set_keylock(on)
        if self._mode == "playing":
            self._resume_here()

    def _resume_here(self):
        """Mit Flush an die aktuelle Stelle springen (Keylock umgeschaltet). Spielt ein anderes
        Deck, setzt der Ton im Takt dort wieder ein, wo er ohne Sprung wäre: Die Stelle wird für
        den Zeitpunkt nach dem Vorlauf der Engine vorausberechnet. Allein geht es sofort weiter
        (die Laufzeit der Pipeline beginnt dann neu, ein Zeitpunkt davor gälte nicht mehr)."""
        channel = self._channel
        now = channel.engine.running_time()
        at = None if now is None else now + channel.engine.margin * 1_000_000   # wie jeder Sprung
        position = channel.position_at(at) if at is not None else None
        if position is None:
            self._seek_to(self.position())
            return
        if not channel.engine.others_playing(channel):
            at = None
        channel.set_loop(*(self._loop or (None, None)))
        channel.seek(position, self._rate, True, at, bridge=True)

    def _seek_to(self, seconds, play=None):
        """Springt (mit Flush) an die Stelle; behält Tempo, Schleife und Abspielzustand."""
        if self._channel is None:
            return
        play = self._mode == "playing" if play is None else play
        at = None
        if play and self.sync_start is not None:
            synced = self.sync_start(seconds)
            if synced is not None:
                seconds, at, self._rate = synced
                seconds = max(0.0, seconds)
        self._channel.set_loop(*(self._loop or (None, None)))
        self._channel.seek(seconds, self._rate, play, at)

    def _on_eos(self):
        self.stop()

    def _on_channel_error(self, message):
        self.stop()
        self.emit("error", f"Wiedergabe fehlgeschlagen:\n{message}")

    # ---------- Steuerung ----------
    @property
    def mode(self):
        """"playing", "paused" oder "stopped"."""
        return self._mode

    def running_time(self):
        """Laufzeit der gemeinsamen Engine (ns; gleiche Uhr für alle Decks) oder None."""
        if self._channel is None:
            return None
        return self._channel.engine.running_time()

    def start_delay(self):
        """So viele ns nach running_time() kann ein Start frühestens zu hören sein."""
        if self._channel is None:
            return 0
        return self._channel.engine.margin * 1_000_000

    def position_at(self, running):
        """Position (Sekunden), die zur Laufzeit `running` am Mixer ist – auch kurz in der Zukunft;
        None, wenn das Deck nicht spielt oder der Start noch nicht so weit ist."""
        if self._channel is None or self._mode != "playing" or running is None:
            return None
        return self._channel.position_at(running)

    def audible_time(self):
        """Laufzeit der Engine (ns), die gerade zu hören ist, oder None."""
        if self._channel is None:
            return None
        return self._channel.engine.audible_time()

    def position(self):
        """Aktuelle Abspielposition in Sekunden (0, solange nichts geladen ist)."""
        if self._channel is None or self._mode == "stopped":
            return 0.0
        return self._channel.position()

    def display_position(self):
        """Position für die Anzeige: gleichmäßig weiterlaufend. Die Uhr der Ausgabe springt je nach
        Gerät in kleinen Schüben; dazwischen wird mit dem Tempo hochgerechnet und sanft an die
        Meldung angeglichen. Sprünge (Seek, Loop) werden sofort übernommen."""
        raw = self.position()
        now = time.monotonic()
        if self._mode != "playing" or self._shown is None or (
                self._channel is not None and self._channel.starting()):
            # vor dem Hörbarwerden nicht hochrechnen: sonst liefe die Anzeige vor und würde
            # zurückgezogen (wirkt wie verschlepptes Anlaufen)
            self._shown = (raw, now)
            return raw
        last, then = self._shown
        predicted = last + (now - then) * self._rate
        shown = raw if abs(raw - predicted) > 0.25 else predicted + (raw - predicted) * 0.08
        self._shown = (shown, now)
        return shown

    @property
    def duration(self):
        return self._duration

    @property
    def loop(self):
        """Aktive Schleife als (Start, Ende) in Sekunden oder None."""
        return self._loop

    def seek(self, seconds):
        """Springt zur Position (Sekunden), wenn gerade ein Titel geladen ist.

        Ein Sprung innerhalb der aktiven Schleife behält sie, ein Sprung hinaus beendet sie."""
        if self._channel is None or self._mode == "stopped":
            return
        seconds = max(0.0, seconds)
        if self._loop is not None and not self._loop[0] <= seconds < self._loop[1]:
            self._loop = None
            self.emit("loop-changed")
        self._seek_to(seconds)

    def jump(self, move):
        """Sprung im laufenden Takt: move(Stelle) -> Zielstelle. Beim Abspielen wird für den Moment
        gerechnet, in dem der Ton umschaltet; bis dahin läuft die Anzeige weiter. Der Takt (auch zum
        anderen Deck) bleibt so erhalten. Angehalten: Sprung von der aktuellen Stelle aus."""
        channel = self._channel
        if channel is None or self._mode == "stopped":
            return
        now = channel.engine.running_time() if self._mode == "playing" else None
        if now is None or channel.blocked:
            self.seek(move(self.position()))
            return
        at = now + channel.engine.margin * 1_000_000
        clock = at + channel.engine.base_time()          # Uhrzeit: gilt auch, wenn die Laufzeit neu beginnt
        here = channel.planned_at(at)
        if here is None:                                 # der vorige Sprung ist noch unterwegs
            if self._jumped is None or self._jumped[0] is not channel:
                self.seek(move(self.position()))
                return
            _channel, then, target = self._jumped
            here = target + (clock - then) / 1e9 * self._rate
        target = max(0.0, move(here))
        if self._loop is not None and not self._loop[0] <= target < self._loop[1]:
            self._loop = None
            self.emit("loop-changed")
        self._jumped = (channel, clock, target)
        channel.set_loop(*(self._loop or (None, None)))
        channel.seek(target, self._rate, True, at if channel.engine.others_playing(channel) else None,
                     bridge=True)

    # ---------- Schleifen ----------
    def set_loop(self, start, end, from_position=None):
        """Lässt start..end in einer Schleife laufen. Die Wiedergabe setzt bei `from_position`
        (Standard: aktuelle Position) fort; liegt sie außerhalb, beginnt sie am Schleifenanfang."""
        if (self._channel is None or self._mode == "stopped" or end <= start + 0.005
                or self.track is None):
            return
        position = self.position() if from_position is None else from_position
        # in der Nähe (eben gesetzt, halbiert, verdoppelt): ohne Unterbrechung und im Takt – der
        # Zweig schneidet am Ende selbst und springt, wenn er schon dahinter ist, an die Stelle,
        # an der die Schleife jetzt wäre. Weiter weg (Loop-Cue anderswo): hinspringen
        nearby = start - 0.5 <= position <= end + (end - start) + 0.05
        if not start <= position < end:
            position = start
        self._loop = (start, end)
        if self._mode == "playing" and nearby:
            self._channel.set_loop(start, end)
        else:
            self._seek_to(position)
        self.emit("loop-changed")

    def clear_loop(self):
        """Beendet die Schleife; die Wiedergabe läuft an der aktuellen Stelle normal weiter."""
        if self._loop is None:
            return
        self._loop = None
        if self._channel is not None:
            self._channel.set_loop(None)            # kein Seek nötig: es wird nur nicht mehr geschnitten
        self.emit("loop-changed")

    def load_track(self, track, start=0.0):
        """Lädt den Track pausiert (z. B. zum Bearbeiten), auf Wunsch an der Position `start`."""
        self.play_track(track, start, play=False)

    def play_track(self, track, start=0.0, play=True):
        """Spielt den Track ab, auf Wunsch ab `start` Sekunden; mit play=False nur geladen."""
        path = track.path
        if not path or not os.path.isfile(path):
            self.emit("error", "Keine Audiodatei gefunden:\n" + (path or "(kein Pfad hinterlegt)"))
            return
        changed = track is not self.track or path != self._loaded_path
        self._loop = None
        if not self._start(track, start, play):
            return
        text = f"{track.artist} – {track.title}" if track.artist else track.title
        self.title.set_label(text)
        self.title.set_tooltip_text(text or None)       # voller Name, falls gekürzt
        texture = covers.load_texture(track.cover_path())      # cover.png neben der Audiodatei
        if texture is not None:
            self.cover.set_from_paintable(texture)
        else:
            self.cover.set_from_icon_name("audio-x-generic-symbolic")
        self._set_duration(float(track.duration or 0))      # bis GStreamer die echte Länge kennt
        self.scale.set_value(start)
        self.elapsed.set_label(fmt_time(start))
        if changed:
            self.emit("track-changed")
        self.emit("loop-changed")

    def _start(self, track, start, play, keep_loop=False):
        """Neuen Zweig für den Track anlegen und an `start` anfahren (abspielen oder angehalten)."""
        self._drop_channel()
        channel = self._new_channel(track.path)
        if channel is None:
            return False
        self.track, self._loaded_path = track, track.path
        if not keep_loop:
            self._loop = None
        self._mode = "playing" if play else "paused"
        playlog.playback(self, self._mode)
        self._seek_to(start, play)
        self._start_ticks()
        self._update_ui()
        return True

    def toggle(self):
        """Abspielen / Pause. Ohne geladenen Titel wird der markierte (sonst erste) gespielt."""
        if self.track is None or self._channel is None:
            track = self.track or (self._default_track() if self._default_track else None)
            if track is not None:
                self.play_track(track)
            return
        if self._mode == "playing":
            self._channel.pause()
            self._mode = "paused"
        else:                                   # pausiert: weiter an derselben Stelle; gestoppt: von vorn
            position = self._channel.position() if self._mode == "paused" else 0.0
            self._mode = "playing"
            self._seek_to(position, True)
            self._start_ticks()
        playlog.playback(self, self._mode)
        self._update_ui()

    def stop(self):
        if self._channel is None:
            return
        self._channel.stop()
        self._channel.set_loop(None)
        had_loop, self._loop = self._loop is not None, None
        self._mode = "stopped"
        playlog.playback(self, self._mode)
        self.scale.set_value(0)
        self.elapsed.set_label("0:00")
        self._update_ui()
        if had_loop:
            self.emit("loop-changed")

    def release(self):
        """Dieser Player wird nicht mehr gebraucht; die anderen laufen weiter."""
        self._stop_ticks()
        if self._channel is not None:
            self._channel.engine.remove_player(self)
        self._drop_channel()

    def shutdown(self):
        """Beim Schließen des Fensters aufrufen."""
        self._stop_ticks()
        self._drop_channel()
        audioengine.shutdown()

    # ---------- Position ----------
    def _on_change_value(self, scale, scroll_type, value):
        if self._channel is not None and self._mode != "stopped":
            value = max(0.0, min(value, self._duration or value))
            self.seek(value)
            self.elapsed.set_label(fmt_time(value))
        return False                            # Regler darf den Wert übernehmen

    def _set_duration(self, seconds):
        if seconds <= 0 or abs(seconds - self._duration) < 0.5:
            return
        self._duration = seconds
        self.scale.set_range(0, seconds)
        self.total.set_label(fmt_time(seconds))

    def _start_ticks(self):
        if not self._tick_id:
            self._tick_id = GLib.timeout_add(250, self._tick)

    def _stop_ticks(self):
        if self._tick_id:
            GLib.source_remove(self._tick_id)
            self._tick_id = 0

    def _revive(self):
        """Ein Deck, das spielen soll und nicht in Gang kommt, an derselben Stelle neu laden (sonst
        hinge es, bis man den Track von Hand neu lädt). Gibt es dreimal, mit wachsender Geduld:
        Dateien auf langsamen Laufwerken brauchen auch ohne Fehler etwas."""
        channel = self._channel
        if self._mode != "playing" or not channel.starting():
            self._revived = 0
            return False
        tries = self._revived
        if tries >= len(REVIVE_AFTER) or time.monotonic() - channel.sought < REVIVE_AFTER[tries]:
            return False
        print(f"Deck kam nicht in Gang, wird neu geladen ({tries + 1}.): {channel.describe()}",
              file=sys.stderr, flush=True)
        self._start(self.track, channel.position(), play=True, keep_loop=True)
        self._revived = tries + 1
        return True

    def _tick(self):
        if self._mode == "stopped" or self._channel is None:
            self._tick_id = 0
            return GLib.SOURCE_REMOVE
        if self._revive():
            return GLib.SOURCE_CONTINUE
        self._set_duration(self._channel.duration())
        seconds = self._channel.position()
        self.scale.set_value(seconds)
        self.elapsed.set_label(fmt_time(seconds))
        return GLib.SOURCE_CONTINUE

    # ---------- Anzeige ----------
    def _update_ui(self):
        playing = self._mode == "playing"
        self.play_button.set_icon_name(
            "media-playback-pause-symbolic" if playing else "media-playback-start-symbolic")
        self.play_button.set_tooltip_text("Pause" if playing else "Abspielen")
        self.stop_button.set_sensitive(self._mode != "stopped")
        self.scale.set_sensitive(self._mode != "stopped")