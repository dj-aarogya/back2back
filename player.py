"""Einfacher Audio-Player auf Basis von GStreamer (playbin).

Abspielen, Pause, Stopp und Springen im Track per Schieberegler. GStreamer läuft in
der GLib-Hauptschleife von GTK, es sind also keine Threads nötig.
Debian/Mint: sudo apt install gir1.2-gstreamer-1.0 gstreamer1.0-plugins-good \
gstreamer1.0-plugins-bad gstreamer1.0-plugins-ugly gstreamer1.0-libav
"""
import os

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


def fmt_time(seconds):
    s = int(seconds)
    return f"{s // 60}:{s % 60:02d}"


class PlayerBar(Gtk.Box):
    """Leiste mit Abspielen/Pause, Stopp, Titelanzeige, Positionsregler und Zeit."""
    __gsignals__ = {
        "error": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
        # Lautstärke oder Stummschaltung wurden vom Nutzer geändert (zum Speichern)
        "settings-changed": (GObject.SignalFlags.RUN_FIRST, None, ()),
    }

    def __init__(self, default_track=None):
        super().__init__(spacing=10, margin_top=6, margin_bottom=6,
                         margin_start=12, margin_end=12)
        self._default_track = default_track     # Funktion: Track für "Abspielen" ohne Titel
        self.track = None
        self._playbin = None
        self._mode = "stopped"                  # "playing", "paused" oder "stopped"
        self._tick_id = 0
        self._duration = 0.0                    # Sekunden
        self._pending_start = None              # Startposition (s), die nach dem Laden angefahren wird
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
        self.title = Gtk.Label(label="Kein Titel", xalign=0, width_chars=28,
                               max_width_chars=28, ellipsize=Pango.EllipsizeMode.END)
        self.elapsed = Gtk.Label(label="0:00", width_chars=5)
        self.total = Gtk.Label(label="0:00", width_chars=5)

        self.scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 1, 1)
        self.scale.set_hexpand(True)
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
            self._playbin.set_property("volume", (self._volume / 100) ** 3)
            self._playbin.set_property("mute", self._muted)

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
        playbin = Gst.ElementFactory.make("playbin", "player")
        if playbin is None:
            self.emit("error", "Das GStreamer-Element „playbin“ fehlt.\n" + GST_HINT)
            return False
        # Albumcover in Tags sind für playbin ein Videostream: ins Leere leiten,
        # damit kein Videofenster aufgeht
        fake = Gst.ElementFactory.make("fakesink", "novideo")
        if fake is not None:
            playbin.set_property("video-sink", fake)
        bus = playbin.get_bus()
        bus.add_signal_watch()
        bus.connect("message::eos", self._on_eos)
        bus.connect("message::error", self._on_bus_error)
        bus.connect("message::async-done", self._on_async_done)
        self._playbin = playbin
        self._apply_volume()
        return True

    def _on_eos(self, bus, message):
        self.stop()

    def _on_async_done(self, bus, message):
        """Pipeline ist bereit: gewünschte Startposition anfahren und losspielen."""
        if self._pending_start is None or message.src != self._playbin:
            return
        start, self._pending_start = self._pending_start, None
        self._playbin.seek_simple(Gst.Format.TIME, Gst.SeekFlags.FLUSH | Gst.SeekFlags.ACCURATE,
                                  int(start * Gst.SECOND))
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

    def seek(self, seconds):
        """Springt zur Position (Sekunden), wenn gerade ein Titel geladen ist."""
        if self._playbin is not None and self._mode != "stopped":
            self._playbin.seek_simple(Gst.Format.TIME, Gst.SeekFlags.FLUSH | Gst.SeekFlags.ACCURATE,
                                      int(max(0.0, seconds) * Gst.SECOND))

    def play_track(self, track, start=0.0):
        """Spielt den Track ab, auf Wunsch ab `start` Sekunden."""
        path = track.path
        if not path or not os.path.isfile(path):
            self.emit("error", "Keine Audiodatei gefunden:\n" + (path or "(kein Pfad hinterlegt)"))
            return
        if not self._ensure_engine():
            return
        self._playbin.set_state(Gst.State.NULL)
        self._playbin.set_property("uri", GLib.filename_to_uri(os.path.abspath(path), None))
        self.track = track
        self.title.set_label(f"{track.artist} – {track.title}" if track.artist else track.title)
        texture = covers.load_texture(track.cover_path())      # cover.png neben der Audiodatei
        if texture is not None:
            self.cover.set_from_paintable(texture)
        else:
            self.cover.set_from_icon_name("audio-x-generic-symbolic")
        self._set_duration(float(track.duration or 0))      # bis GStreamer die echte Länge kennt
        self.scale.set_value(0)
        self.elapsed.set_label("0:00")
        self._pending_start = start if start > 0.05 else None
        # Mit Startposition erst pausiert laden; _on_async_done fährt sie an und startet dann
        self._playbin.set_state(
            Gst.State.PAUSED if self._pending_start is not None else Gst.State.PLAYING)
        self._mode = "playing"
        self._start_ticks()
        self._update_ui()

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
        self._mode = "stopped"
        self.scale.set_value(0)
        self.elapsed.set_label("0:00")
        self._update_ui()

    def shutdown(self):
        """Beim Schließen des Fensters aufrufen."""
        self._stop_ticks()
        if self._playbin is not None:
            self._playbin.set_state(Gst.State.NULL)

    # ---------- Position ----------
    def _on_change_value(self, scale, scroll_type, value):
        if self._playbin is not None and self._mode != "stopped":
            value = max(0.0, min(value, self._duration or value))
            self._playbin.seek_simple(
                Gst.Format.TIME, Gst.SeekFlags.FLUSH | Gst.SeekFlags.ACCURATE,
                int(value * Gst.SECOND))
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
