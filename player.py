"""Einfacher Audio-Player auf Basis von GStreamer (playbin).

Abspielen, Pause, Stopp und Springen im Track per Schieberegler. GStreamer läuft in
der GLib-Hauptschleife von GTK, es sind also keine Threads nötig.
Debian/Mint: sudo apt install gir1.2-gstreamer-1.0 gstreamer1.0-plugins-good \
gstreamer1.0-plugins-bad gstreamer1.0-plugins-ugly gstreamer1.0-libav
"""
import os
import time

import gi
gi.require_version("Gtk", "4.0")
from gi.repository import Gtk, GLib, GObject, Pango

import covers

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


def output_devices():
    """Audio-Ausgabegeräte, die GStreamer kennt: [(Name, Gst.Device)], gleiche Namen durchnummeriert."""
    if not HAVE_GST:
        return []
    monitor = Gst.DeviceMonitor.new()
    monitor.add_filter("Audio/Sink", None)
    result, seen = [], {}
    for device in monitor.get_devices() or []:     # fragt die Geräte ab, ohne den Monitor zu starten
        name = device.get_display_name() or "Gerät"
        seen[name] = seen.get(name, 0) + 1
        result.append((name if seen[name] == 1 else f"{name} ({seen[name]})", device))
    return result


def make_sink(name):
    """Ausgabe-Element für das Gerät `name`; None für den Systemstandard oder wenn es fehlt."""
    for device_name, device in output_devices() if name else ():
        if device_name == name:
            return device.create_element(None)
    return None


def _smooth_slaving(_bin, _sub, element):
    """Muss eine Audioausgabe einer fremden Uhr folgen, dann per Resampling statt per Sprung."""
    if element.find_property("slave-method") is not None:
        Gst.util_set_object_arg(element, "slave-method", "resample")    # ohne GstAudio-Typelib


def fmt_time(seconds):
    s = int(seconds)
    return f"{s // 60}:{s % 60:02d}"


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
        self._playbin = None
        self._device = ""                       # Ausgabegerät (leer = Systemstandard)
        self._gain = 1.0                        # zusätzlicher Faktor, z. B. vom Crossfader
        self._rate = 1.0                        # Tempo (1.0 = Originaltempo, 1.08 = +8 %)
        self._keylock = True                    # Tonhöhe beim Ändern des Tempos halten
        self._shown = None                      # (Position, Zeitpunkt) der geglätteten Anzeige
        self._mode = "stopped"                  # "playing", "paused" oder "stopped"
        self._tick_id = 0
        self._duration = 0.0                    # Sekunden
        self._pending_start = None              # Startposition (s), die nach dem Laden angefahren wird
        self._loop = None                       # aktive Schleife: (Start, Ende) in Sekunden
        self._loop_exit_from = None             # Ende einer eben beendeten Schleife (siehe clear_loop)
        self._volume = 80                       # 0-100 (Regler, wahrnehmungsnah umgerechnet)
        self._muted = False
        self._loading = False                   # unterdrückt Signale bei programmatischem Setzen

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
        if self._playbin is not None:
            # Regler 0-100 -> Faktor 0-1; kubisch, weil Lautstärke logarithmisch wahrgenommen wird
            self._playbin.set_property("volume", (self._volume / 100) ** 3 * self._gain)
            self._playbin.set_property("mute", self._muted)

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
    def _ensure_engine(self):
        if self._playbin is not None:
            return True
        if not HAVE_GST:
            self.emit("error", GST_HINT)
            return False
        playbin = Gst.ElementFactory.make("playbin", None)
        if playbin is None:
            self.emit("error", "Das GStreamer-Element „playbin“ fehlt.\n" + GST_HINT)
            return False
        # Jede Pipeline läuft auf der Uhr ihrer Ausgabe, ohne Nachführen: Eine gemeinsame Systemuhr
        # zwingt die Ausgabe zum Nachführen, per Sprung („skew“, knackt) oder per Resampling (leiert,
        # sobald der Rechner beschäftigt ist). Zwei Decks auf demselben Gerät takten ohnehin mit
        # derselben Soundkarte; Abweichungen gleicht später der Sync aus. Falls eine Ausgabe doch
        # einer fremden Uhr folgen muss, dann wenigstens per Resampling.
        playbin.connect("deep-element-added", _smooth_slaving)
        # Albumcover in Tags sind für playbin ein Videostream: ins Leere leiten,
        # damit kein Videofenster aufgeht
        fake = Gst.ElementFactory.make("fakesink", "novideo")
        if fake is not None:
            playbin.set_property("video-sink", fake)
        self._playbin = playbin
        self._apply_keylock()
        bus = playbin.get_bus()
        bus.add_signal_watch()
        bus.connect("message::eos", self._on_eos)
        bus.connect("message::error", self._on_bus_error)
        bus.connect("message::async-done", self._on_async_done)
        bus.connect("message::segment-done", self._on_segment_done)
        self._playbin = playbin
        self._apply_sink()
        self._apply_volume()
        return True

    def set_output_device(self, name):
        """Ausgabegerät wählen (Name aus output_devices(), leer = Systemstandard). Ein geladener
        Track spielt an derselben Stelle auf dem neuen Gerät weiter."""
        name = name or ""
        if name == self._device:
            return
        self._device = name
        self._rebuild(self._apply_sink)

    def _rebuild(self, change):
        """Pipeline anhalten, `change()` anwenden (audio-sink und audio-filter lassen sich nur so
        tauschen) und den Track an derselben Stelle weiterspielen. Eine Schleife bleibt erhalten."""
        if self._playbin is None:
            return                                  # gilt beim ersten Abspielen
        mode, track, loop = self._mode, self.track, self._loop
        position = self.position() if mode != "stopped" else 0.0
        self._playbin.set_state(Gst.State.NULL)
        change()
        if track is not None and mode != "stopped":
            self.play_track(track, position, play=mode == "playing")
            if loop is not None:
                self._loop = loop                   # _on_async_done setzt sie wieder
                self.emit("loop-changed")
        else:
            self._mode = "stopped"

    # ---------- Tempo ----------
    @property
    def rate(self):
        return self._rate

    @property
    def keylock(self):
        return self._keylock

    @staticmethod
    def keylock_available():
        return HAVE_GST and Gst.ElementFactory.find("scaletempo") is not None

    def set_rate(self, rate):
        """Tempo setzen (1.0 = Original). Ohne Unterbrechung: der neue Wert greift, sobald der
        bereits dekodierte Puffer abgespielt ist (Bruchteile einer Sekunde)."""
        rate = max(0.25, min(4.0, float(rate)))
        if abs(rate - self._rate) < 1e-6:
            return
        self._rate = rate
        if self._playbin is None or self._mode == "stopped" or self._pending_start is not None:
            return                                  # gilt beim nächsten Anfahren
        if self._mode != "playing":
            # Pausiert hängt der Datenstrom in der Ausgabe fest; ein Seek ohne Flush würde warten
            self._seek_to(self.position())
            return
        flags = Gst.SeekFlags.ACCURATE
        stop = -1
        if self._loop is not None:
            flags |= Gst.SeekFlags.SEGMENT
            stop = int(self._loop[1] * Gst.SECOND)
        if not self._playbin.seek(rate, Gst.Format.TIME, flags, Gst.SeekType.NONE, 0,
                                  Gst.SeekType.SET, stop):
            self._seek_to(self.position())          # Rückfall: kurzer Sprung an dieselbe Stelle

    def set_keylock(self, on):
        """Tonhöhe beim Ändern des Tempos halten (scaletempo) oder wie Vinyl mitziehen."""
        on = bool(on)
        if on == self._keylock:
            return
        self._keylock = on
        self._rebuild(self._apply_keylock)

    def _apply_keylock(self):
        element = Gst.ElementFactory.make("scaletempo", None) if self._keylock else None
        self._playbin.set_property("audio-filter", element)

    def _seek_to(self, seconds):
        """Springt (mit Flush) an die Stelle; behält das Tempo und eine aktive Schleife."""
        if self._loop is not None and self._loop[0] <= seconds < self._loop[1]:
            self._segment_seek(seconds, self._loop[1], flush=True)
            return
        self._playbin.seek(self._rate, Gst.Format.TIME, Gst.SeekFlags.FLUSH | Gst.SeekFlags.ACCURATE,
                           Gst.SeekType.SET, int(seconds * Gst.SECOND), Gst.SeekType.SET, -1)

    def _apply_sink(self):
        """Gewähltes Gerät an playbin hängen; fehlt es, spielt der Systemstandard."""
        sink = make_sink(self._device)
        self._playbin.set_property("audio-sink", sink)

    def _on_eos(self, bus, message):
        self.stop()

    def _on_async_done(self, bus, message):
        """Pipeline ist bereit: gewünschte Startposition anfahren und losspielen."""
        if self._pending_start is None or message.src != self._playbin:
            return
        start, self._pending_start = self._pending_start, None
        self._seek_to(start)
        if self._mode == "playing":
            self._playbin.set_state(Gst.State.PLAYING)

    def _on_bus_error(self, bus, message):
        err, _debug = message.parse_error()
        self.stop()
        self.emit("error", f"Wiedergabe fehlgeschlagen:\n{err.message}")

    # ---------- Steuerung ----------
    @property
    def mode(self):
        """"playing", "paused" oder "stopped"."""
        return self._mode

    def position(self):
        """Aktuelle Abspielposition in Sekunden (0, solange nichts geladen ist)."""
        if self._playbin is None or self._mode == "stopped":
            return 0.0
        ok, position = self._playbin.query_position(Gst.Format.TIME)
        return position / Gst.SECOND if ok else 0.0

    def display_position(self):
        """Position für die Anzeige: gleichmäßig weiterlaufend. Die Ausgabe meldet ihre Position in
        Schüben; dazwischen wird mit dem Tempo hochgerechnet und sanft an die Meldung angeglichen.
        Sprünge (Seek, Loop) werden sofort übernommen."""
        raw = self.position()
        now = time.monotonic()
        if self._mode != "playing" or self._shown is None:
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
        if self._playbin is None or self._mode == "stopped":
            return
        seconds = max(0.0, seconds)
        if self._loop is not None:
            start, end = self._loop
            if start <= seconds < end:
                self._segment_seek(seconds, end, flush=True)
                return
            self.clear_loop()
        self._seek_to(seconds)

    # ---------- Schleifen ----------
    def _segment_seek(self, position, end, flush):
        """Spielt ab `position` bis `end`; am Ende meldet GStreamer "Segment fertig" statt EOS."""
        flags = Gst.SeekFlags.SEGMENT | Gst.SeekFlags.ACCURATE
        if flush:
            flags |= Gst.SeekFlags.FLUSH
        self._playbin.seek(self._rate, Gst.Format.TIME, flags, Gst.SeekType.SET,
                           int(position * Gst.SECOND), Gst.SeekType.SET, int(end * Gst.SECOND))

    def set_loop(self, start, end, from_position=None):
        """Lässt start..end in einer Schleife laufen. Die Wiedergabe setzt bei `from_position`
        (Standard: aktuelle Position) fort; liegt sie außerhalb, beginnt sie am Schleifenanfang."""
        if (self._playbin is None or self._mode == "stopped" or end <= start + 0.005
                or self.track is None):
            return
        position = self.position() if from_position is None else from_position
        if not start <= position < end:
            position = start
        self._loop = (start, end)
        self._loop_exit_from = None
        self._segment_seek(position, end, flush=True)
        self.emit("loop-changed")

    def clear_loop(self):
        """Beendet die Schleife; die Wiedergabe läuft an der aktuellen Stelle normal weiter."""
        if self._loop is None:
            return
        end = self._loop[1]
        self._loop = None
        self._loop_exit_from = end
        if self._playbin is not None and self._mode != "stopped":
            # Nur das Ende der laufenden Schleife aufheben (Stopp = -1: bis zum Ende des Titels);
            # ohne Flush, damit die Wiedergabe ohne Unterbrechung weiterläuft
            ok = self._playbin.seek(self._rate, Gst.Format.TIME, Gst.SeekFlags.ACCURATE,
                                    Gst.SeekType.NONE, 0, Gst.SeekType.SET, -1)
            if not ok:                                  # Rückfall: kurzer Sprung an dieselbe Stelle
                self._playbin.seek(self._rate, Gst.Format.TIME,
                                   Gst.SeekFlags.FLUSH | Gst.SeekFlags.ACCURATE,
                                   Gst.SeekType.SET, int(self.position() * Gst.SECOND),
                                   Gst.SeekType.SET, -1)
        self.emit("loop-changed")

    def _on_segment_done(self, bus, message):
        """Ende der Schleife erreicht: ohne Flush zurück zum Anfang (nahtlos)."""
        if message.src != self._playbin:
            return
        if self._loop is not None:
            start, end = self._loop
            self._segment_seek(start, end, flush=False)
        elif self._loop_exit_from is not None:
            # Die Schleife wurde genau am Segmentende beendet: ohne Pause hinter dem Ende weiterspielen
            end, self._loop_exit_from = self._loop_exit_from, None
            self._playbin.seek(self._rate, Gst.Format.TIME, Gst.SeekFlags.ACCURATE,
                               Gst.SeekType.SET, int(end * Gst.SECOND), Gst.SeekType.SET, -1)

    def load_track(self, track, start=0.0):
        """Lädt den Track pausiert (z. B. zum Bearbeiten), auf Wunsch an der Position `start`."""
        self.play_track(track, start, play=False)

    def play_track(self, track, start=0.0, play=True):
        """Spielt den Track ab, auf Wunsch ab `start` Sekunden; mit play=False nur geladen."""
        path = track.path
        if not path or not os.path.isfile(path):
            self.emit("error", "Keine Audiodatei gefunden:\n" + (path or "(kein Pfad hinterlegt)"))
            return
        if not self._ensure_engine():
            return
        self._playbin.set_state(Gst.State.NULL)
        self._playbin.set_property("uri", GLib.filename_to_uri(os.path.abspath(path), None))
        changed = track is not self.track
        self._loop = None
        self._loop_exit_from = None
        self.track = track
        text = f"{track.artist} – {track.title}" if track.artist else track.title
        self.title.set_label(text)
        self.title.set_tooltip_text(text or None)       # voller Name, falls gekürzt
        texture = covers.load_texture(track.cover_path())      # cover.png neben der Audiodatei
        if texture is not None:
            self.cover.set_from_paintable(texture)
        else:
            self.cover.set_from_icon_name("audio-x-generic-symbolic")
        self._set_duration(float(track.duration or 0))      # bis GStreamer die echte Länge kennt
        self.scale.set_value(0)
        self.elapsed.set_label("0:00")
        # Abweichendes Tempo gilt erst mit einem Seek: dann auch bei Start 0 anfahren
        self._pending_start = start if (start > 0.05 or self._rate != 1.0) else None
        # Mit Startposition (oder nur geladen) erst pausiert; _on_async_done fährt die Position
        # an und startet dann, falls abgespielt werden soll
        self._playbin.set_state(
            Gst.State.PAUSED if (self._pending_start is not None or not play) else Gst.State.PLAYING)
        self._mode = "playing" if play else "paused"
        self._start_ticks()
        self._update_ui()
        if changed:
            self.emit("track-changed")
        self.emit("loop-changed")

    def toggle(self):
        """Abspielen / Pause. Ohne geladenen Titel wird der markierte (sonst erste) gespielt."""
        if self.track is None or self._playbin is None:
            track = self._default_track() if self._default_track else None
            if track is not None:
                self.play_track(track)
            return
        if self._mode == "playing":
            self._playbin.set_state(Gst.State.PAUSED)
            self._mode = "paused"
        elif self._mode == "stopped" and self._rate != 1.0:
            self._pending_start = 0.0               # Tempo mit dem ersten Seek setzen
            self._playbin.set_state(Gst.State.PAUSED)
            self._mode = "playing"
            self._start_ticks()
        else:                                   # pausiert oder gestoppt
            self._playbin.set_state(Gst.State.PLAYING)
            self._mode = "playing"
            self._start_ticks()
        self._update_ui()

    def stop(self):
        if self._playbin is None:
            return
        self._playbin.set_state(Gst.State.NULL)
        self._pending_start = None
        had_loop, self._loop = self._loop is not None, None
        self._loop_exit_from = None
        self._mode = "stopped"
        self.scale.set_value(0)
        self.elapsed.set_label("0:00")
        self._update_ui()
        if had_loop:
            self.emit("loop-changed")

    def shutdown(self):
        """Beim Schließen des Fensters aufrufen."""
        self._stop_ticks()
        if self._playbin is not None:
            self._playbin.set_state(Gst.State.NULL)

    # ---------- Position ----------
    def _on_change_value(self, scale, scroll_type, value):
        if self._playbin is not None and self._mode != "stopped":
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

    def _tick(self):
        if self._mode == "stopped" or self._playbin is None:
            self._tick_id = 0
            return GLib.SOURCE_REMOVE
        ok, duration = self._playbin.query_duration(Gst.Format.TIME)
        if ok and duration > 0:
            self._set_duration(duration / Gst.SECOND)
        ok, position = self._playbin.query_position(Gst.Format.TIME)
        if ok:
            seconds = position / Gst.SECOND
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