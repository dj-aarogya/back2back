"""„Passend“: Tracks, die zum laufenden Deck passen (Tonart und Tempo).

Der Bezug ist ein Deck: das laufende. Laufen beide, bleibt es beim bisherigen, damit die Liste
mitten im Übergang nicht springt; stoppt es, wechselt der Bezug zum weiterlaufenden. Läuft keins,
gilt das zuletzt gelaufene (am Anfang das nicht angewählte).
"""
from collections import namedtuple

import keys

TOLERANCES = (3, 6, 10)               # Tempo-Bereich in Prozent; 0 = Tempo egal
KEY_MODES = (("harmonic", "Harmonisch (gleich, ±1, Parallel-Tonart)"),
             ("same", "Nur gleiche Tonart"), ("any", "Tonart egal"))
DEFAULTS = {"tolerance": 6, "halfdouble": False, "key": "harmonic"}

# Bezug: Deck (0/1), Track, klingendes Tempo (BPM, 0 = unbekannt), klingende Tonart ("" = unbekannt)
Reference = namedtuple("Reference", "deck track bpm key")


def options(raw):
    """Gespeicherte Einstellungen, auf gültige Werte gebracht."""
    raw = raw if isinstance(raw, dict) else {}
    tolerance = raw.get("tolerance", DEFAULTS["tolerance"])
    key = raw.get("key", DEFAULTS["key"])
    return {"tolerance": tolerance if tolerance in TOLERANCES + (0,) else DEFAULTS["tolerance"],
            "halfdouble": bool(raw.get("halfdouble", DEFAULTS["halfdouble"])),
            "key": key if key in dict(KEY_MODES) else DEFAULTS["key"]}


def track_bpm(track):
    """Tempo des Tracks: Beatgrid, sonst das gespeicherte BPM (0 = unbekannt)."""
    grid = getattr(track, "grid", None)
    if isinstance(grid, dict):
        try:
            bpm = float(grid.get("bpm") or 0)
        except (TypeError, ValueError):
            bpm = 0
        if bpm > 0:
            return bpm
    return float(getattr(track, "bpm", 0) or 0)


def sounding(track, rate, keylock):
    """(klingendes Tempo, klingende Tonart) eines Tracks im Deck."""
    bpm = track_bpm(track) * rate
    key = track.musical_key or ""
    if key and not keylock:
        steps = round(keys.semitones(rate))
        if steps:
            key = keys.transpose(key, steps, "camelot")
    return bpm, key


def _camelot(key):
    parsed = keys.parse(key)
    if parsed is None:
        return None
    text = keys.name(*parsed, "camelot")
    return int(text[:-1]), text[-1]


def compatible_keys(key, mode):
    """Camelot-Tonarten, die zu key passen ([(Nummer, Buchstabe)], die eigene zuerst); None = egal."""
    if mode == "any":
        return None
    own = _camelot(key)
    if own is None:
        return []
    if mode == "same":
        return [own]
    number, letter = own
    return [own, ((number - 2) % 12 + 1, letter), (number % 12 + 1, letter),
            (number, "B" if letter == "A" else "A")]


def bpm_range(bpm, tolerance):
    """(von, bis) oder None, wenn das Tempo egal oder unbekannt ist."""
    if not tolerance or bpm <= 0:
        return None
    return bpm * (1 - tolerance / 100), bpm * (1 + tolerance / 100)


def matcher(ref, opts):
    """Funktion track -> passt?; None, wenn nichts zu prüfen ist (kein Bezug)."""
    if ref is None:
        return None
    wanted = compatible_keys(ref.key, opts["key"])
    wanted = None if wanted is None else set(wanted)
    span = bpm_range(ref.bpm, opts["tolerance"])
    factors = (1.0, 0.5, 2.0) if opts["halfdouble"] else (1.0,)

    def matches(track):
        if track is ref.track:
            return False
        if wanted is not None and _camelot(track.musical_key) not in wanted:
            return False
        if span is not None:
            bpm = track_bpm(track)
            if not any(span[0] <= bpm * f <= span[1] for f in factors):
                return False
        return True
    return matches


def describe(ref, opts, count):
    """Hinweiszeile (Pango-Markup)."""
    from gi.repository import GLib
    esc = GLib.markup_escape_text
    if ref is None:
        return "<b>Passend</b> – kein Track in den Decks"
    deck = "AB"[ref.deck]
    title = ref.track.title or "Ohne Titel"
    shown_key = keys.convert(ref.key) if ref.key else "Tonart ?"
    if keys.current_format() == "original" and ref.key:
        parsed = keys.parse(ref.key)
        shown_key = keys.name(*parsed, "musical") if parsed else ref.key
    bpm = f"{ref.bpm:.1f} BPM".replace(".", ",") if ref.bpm > 0 else "BPM ?"
    parts = [f"<b>Passend zu Deck {deck}</b> – {esc(title)} ({esc(shown_key)}, {bpm})"]
    wanted = compatible_keys(ref.key, opts["key"])
    if wanted:
        fmt = keys.current_format()
        fmt = "musical" if fmt == "original" else fmt
        names = [keys.name(*keys.parse(f"{n}{l}"), fmt) for n, l in wanted]
        parts.append("Tonart " + ", ".join(esc(n) for n in names))
    elif wanted == []:
        parts.append("Tonart unbekannt: nur Tempo")
    span = bpm_range(ref.bpm, opts["tolerance"])
    if span:
        text = f"Tempo {span[0]:.1f}–{span[1]:.1f} BPM (±{opts['tolerance']} %)".replace(".", ",")
        if opts["halfdouble"]:
            text += ", auch halb/doppelt"
        parts.append(text)
    parts.append(f"{count} Track{'' if count == 1 else 's'}")
    return "  ·  ".join(parts)


class Follower:
    """Merkt sich das Bezugsdeck nach der Regel oben. update() mit dem Zustand der Decks
    [(läuft?, Track oder None)] und dem angewählten Deck; liefert den Index oder None."""

    def __init__(self):
        self.deck = None

    def update(self, states, active):
        playing = [i for i, (running, track) in enumerate(states) if running and track is not None]
        if self.deck is not None and self.deck in playing:
            return self.deck                               # läuft weiter: bleibt
        if playing:
            self.deck = playing[0]
            return self.deck
        if self.deck is not None and self.deck < len(states) and states[self.deck][1] is not None:
            return self.deck                               # zuletzt gelaufen
        loaded = [i for i, (_r, track) in enumerate(states) if track is not None]
        if not loaded:
            return None
        others = [i for i in loaded if i != active]       # am Anfang: das nicht angewählte
        self.deck = (others or loaded)[0]
        return self.deck
