"""Einrichtung beim ersten Start: Medium, genutzte Programme, Tonart-Schreibweise.

Was der Nutzer nicht braucht, wird ausgeblendet (Menüeinträge, Seiten der Einstellungen, Zeilen
der Pfad-Übersicht). In den Einstellungen (Anzeige → Experteneinstellungen) lassen sich einzelne
Teile wieder einblenden; der Assistent kann dort auch erneut gestartet werden.

Einstellungen:
    "used_parts"  Liste der genutzten Teile (PARTS); fehlt sie, gilt alles als genutzt
                  (so ändert sich für bestehende Mediatheken nichts)
    "medium"      "vinyl", "digital" oder "both"
    "setup_done"  der Assistent wurde gezeigt (auch wenn er übersprungen wurde)
"""
import gi
gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gtk

SETTING = "used_parts"
MEDIUM_SETTING = "medium"
DONE_SETTING = "setup_done"

# (Schlüssel, Titel, Erklärung); der Schlüssel ist zugleich die Seite in den Einstellungen,
# soweit es eine gibt
GROUPS = (
    ("DJ-Programme", (
        ("mixxx", "Mixxx", "Tracks, Cues und Playlists mit Mixxx abgleichen"),
        ("rekordbox", "Rekordbox", "Abgleich über die rekordbox.xml"),
        ("traktor", "Traktor", "Abgleich über die collection.nml"),
        ("itunes", "iTunes / Musik", "Bewertungen und Playlists aus der iTunes-Mediathek"))),
    ("Dienste", (
        ("tidal", "Tidal", "Favoriten und Playlists, Wunschliste"),
        ("navidrome", "Navidrome", "eigener Musikserver (Subsonic)"),
        ("purchases", "Download-Shops", "Käufe aus Beatport, Bandcamp & Co. übernehmen"))),
    ("Ausgabe und mehr", (
        ("usb", "USB-Stick für Pioneer-CDJs", "Export im Rekordbox-Format"),
        ("labels", "Etiketten drucken", "Aufkleber für Platten und Hüllen"),
        ("recordings", "Vinyl-Aufnahmen", "digitalisierte Platten übernehmen"),
        ("network", "Mehrere Rechner", "Mediathek im Netzwerk abgleichen"))),
)
PARTS = [key for _group, items in GROUPS for key, _title, _text in items]
PART_TITLES = {key: title for _group, items in GROUPS for key, title, _text in items}
VINYL_PARTS = ("labels", "recordings")          # sinnvoll, wenn Platten im Spiel sind

MEDIA = (("vinyl", "Hauptsächlich Vinyl"), ("digital", "Hauptsächlich digital (Dateien)"),
         ("both", "Beides"))
# Sources der Seitenleiste, die je Medium zunächst ausgeblendet werden (wieder einblenden:
# Einstellungen → Anzeige → Seitenleiste)
HIDDEN_BY_MEDIUM = {"vinyl": ["cd", "cassette"], "digital": ["vinyl", "cd", "cassette", "inventory", "gone"],
                    "both": []}
FORMAT_BY_MEDIUM = {"vinyl": "vinyl", "digital": "file", "both": "file"}


def used(settings, part):
    """Wird der Teil genutzt? (ohne Einstellung: ja)"""
    parts = settings.get(SETTING)
    return not isinstance(parts, list) or part in parts


def default_parts(medium, detected=()):
    """Vorauswahl: gefundene Programme, bei Platten Etiketten und Aufnahmen."""
    parts = set(detected)
    if medium in ("vinyl", "both"):
        parts.update(VINYL_PARTS)
    return [p for p in PARTS if p in parts]


def values(medium, parts, key_format=None):
    """Die Einstellungen, die der Assistent setzt."""
    result = {MEDIUM_SETTING: medium, SETTING: [p for p in PARTS if p in parts], DONE_SETTING: True,
              "default_format": FORMAT_BY_MEDIUM.get(medium, "file"),
              "hidden_sources": list(HIDDEN_BY_MEDIUM.get(medium, []))}
    if key_format:
        result["key_format"] = key_format
    return result


def should_run(settings, track_count):
    """Beim allerersten Start: noch nie gezeigt und die Mediathek ist leer."""
    return not settings.get(DONE_SETTING) and SETTING not in settings and track_count == 0


def detect():
    """Programme, deren Datenbank am üblichen Ort liegt."""
    found = []
    try:
        import mixxxdb
        if mixxxdb.find_db():
            found.append("mixxx")
    except Exception:
        pass
    try:
        import traktorsync
        if traktorsync.find_nml(""):
            found.append("traktor")
    except Exception:
        pass
    return found


class SetupWindow(Gtk.Window):
    """Drei Schritte: Medium und Tonart, Programme, Zusammenfassung.

    on_done(values) bekommt die neuen Einstellungen; beim Überspringen nur {DONE_SETTING: True}."""

    def __init__(self, parent, settings, on_done, detected=None):
        super().__init__(title="Einrichtung", transient_for=parent, modal=True, default_width=620,
                         default_height=640)
        self._on_done = on_done
        self._finished = False
        self._detected = detect() if detected is None else list(detected)
        self._touched = False                  # Programme von Hand geändert: Medium ändert sie nicht mehr

        self._stack = Gtk.Stack(vexpand=True, transition_type=Gtk.StackTransitionType.SLIDE_LEFT_RIGHT)
        self._stack.add_named(self._medium_page(settings), "medium")
        self._stack.add_named(self._parts_page(settings), "parts")
        self._summary = Gtk.Label(xalign=0, yalign=0, wrap=True, selectable=True)
        self._stack.add_named(self._page("Fertig", self._summary), "summary")
        self._steps = ["medium", "parts", "summary"]

        self._back = Gtk.Button(label="Zurück")
        self._back.connect("clicked", lambda _b: self._go(-1))
        self._next = Gtk.Button(label="Weiter", css_classes=["suggested-action"])
        self._next.connect("clicked", lambda _b: self._go(1))
        skip = Gtk.Button(label="Überspringen",
                          tooltip_text="Nichts ändern; alles bleibt eingeblendet. Später: Einstellungen → Anzeige")
        skip.connect("clicked", lambda _b: self._finish(skip=True))
        buttons = Gtk.Box(spacing=8, margin_top=8, margin_bottom=12, margin_start=12, margin_end=12)
        buttons.append(skip)
        buttons.append(Gtk.Box(hexpand=True))
        buttons.append(self._back)
        buttons.append(self._next)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.append(self._stack)
        box.append(Gtk.Separator())
        box.append(buttons)
        self.set_child(box)
        self.connect("close-request", lambda _w: self._finish(skip=True) or False)
        self._update_buttons()

    # ---------- Seiten ----------
    @staticmethod
    def _page(title, *children):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, margin_top=18, margin_bottom=12,
                      margin_start=24, margin_end=24)
        heading = Gtk.Label(xalign=0)
        heading.set_markup(f"<big><b>{title}</b></big>")
        box.append(heading)
        for child in children:
            box.append(child)
        return Gtk.ScrolledWindow(child=box, hscrollbar_policy=Gtk.PolicyType.NEVER)

    @staticmethod
    def _dim(text):
        label = Gtk.Label(label=text, xalign=0, wrap=True)
        label.add_css_class("dim-label")
        return label

    def _medium_page(self, settings):
        import keys
        intro = Gtk.Label(xalign=0, wrap=True, label=(
            "Willkommen bei Back2Back! Ein paar Fragen, damit das Programm von Anfang an nur zeigt, "
            "was du brauchst. Alles lässt sich später in den Einstellungen ändern."))
        self._media = {}
        group = None
        media_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_start=6)
        current = settings.get(MEDIUM_SETTING, "both")
        for key, label in MEDIA:
            check = Gtk.CheckButton(label=label, group=group, active=key == current)
            group = group or check
            check.connect("toggled", self._on_medium)
            self._media[key] = check
            media_box.append(check)
        self._key_format = Gtk.DropDown.new_from_strings([label for _k, label in keys.FORMATS])
        current = settings.get("key_format", keys.DEFAULT_FORMAT)
        self._key_format.set_selected(keys.FORMAT_KEYS.index(current) if current in keys.FORMAT_KEYS else 0)
        key_row = Gtk.Box(spacing=8, margin_start=6)
        key_row.append(Gtk.Label(label="Tonart anzeigen als"))
        key_row.append(self._key_format)
        return self._page("Einrichtung", intro, self._bold("Womit legst du hauptsächlich auf?"), media_box,
                          self._dim("Bestimmt das Format neuer Tracks und welche Bereiche (Vinyl, CD, Tape, "
                                    "Inventar …) die Seitenleiste zeigt."),
                          self._bold("Tonarten"), key_row)

    @staticmethod
    def _bold(text):
        label = Gtk.Label(xalign=0, margin_top=8)
        label.set_markup(f"<b>{text}</b>")
        return label

    def _parts_page(self, settings):
        chosen = settings.get(SETTING)
        if not isinstance(chosen, list):
            chosen = default_parts(self.medium(), self._detected)
        self._parts = {}
        children = [self._dim("Nicht angehakte Programme verschwinden aus den Menüs und den Einstellungen.")]
        for group, items in GROUPS:
            children.append(self._bold(group))
            for key, title, text in items:
                label = title + ("  (gefunden)" if key in self._detected else "")
                caption = Gtk.Label(xalign=0, wrap=True)
                caption.set_markup(f"{GLib.markup_escape_text(label)}  <span alpha=\"60%\" size=\"small\">"
                                   f"{GLib.markup_escape_text(text)}</span>")
                check = Gtk.CheckButton(child=caption, active=key in chosen, margin_start=6)
                check.connect("toggled", lambda _c: setattr(self, "_touched", True))
                self._parts[key] = check
                children.append(check)
        return self._page("Welche Programme nutzt du?", *children)

    # ---------- Ablauf ----------
    def medium(self):
        return next((key for key, check in self._media.items() if check.get_active()), "both")

    def parts(self):
        return [key for key, check in self._parts.items() if check.get_active()]

    def _on_medium(self, check):
        if not check.get_active() or self._touched or not hasattr(self, "_parts"):
            return
        wanted = default_parts(self.medium(), self._detected)
        for key, box in self._parts.items():
            box.set_active(key in wanted)
        self._touched = False                  # das waren keine Änderungen von Hand

    def _go(self, step):
        index = self._steps.index(self._stack.get_visible_child_name()) + step
        if index >= len(self._steps):
            self._finish()
            return
        name = self._steps[max(0, index)]
        if name == "summary":
            self._summary.set_label(self.summary())
        self._stack.set_visible_child_name(name)
        self._update_buttons()

    def _update_buttons(self):
        name = self._stack.get_visible_child_name()
        self._back.set_sensitive(name != self._steps[0])
        self._next.set_label("Fertig" if name == self._steps[-1] else "Weiter")

    def summary(self):
        parts = self.parts()
        medium = dict(MEDIA)[self.medium()]
        hidden = [PART_TITLES[p] for p in PARTS if p not in parts]
        lines = [f"Medium: {medium}",
                 "Genutzt: " + (", ".join(PART_TITLES[p] for p in parts) or "keine weiteren Programme")]
        if hidden:
            lines.append("Ausgeblendet: " + ", ".join(hidden))
        lines.append("")
        lines.append("Ausgeblendete Teile lassen sich in den Einstellungen unter Anzeige → "
                     "Experteneinstellungen einzeln wieder einblenden. Dort startet auch dieser "
                     "Assistent erneut.")
        return "\n".join(lines)

    def result(self):
        import keys
        return values(self.medium(), self.parts(), keys.FORMAT_KEYS[self._key_format.get_selected()])

    def _finish(self, skip=False):
        if self._finished:
            return
        self._finished = True
        self._on_done({DONE_SETTING: True} if skip else self.result())
        self.close()
