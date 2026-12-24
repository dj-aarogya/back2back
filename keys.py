"""Tonarten: erkennen (Camelot, Open Key, Notenschreibweise in vielen Varianten) und einheitlich
darstellen. Ohne GTK.

Gespeichert wird die Tonart eines Tracks so, wie sie kam (Tags, Rekordbox, Analyse); angezeigt
wird sie im eingestellten Format (Einstellung „key_format“, siehe set_format):
  "original"  wie gespeichert
  "musical"   Am, E, F#m, Bb …
  "camelot"   8A, 12B …
  "openkey"   1m, 5d …
"""
import re

FORMATS = [("original", "Wie gespeichert"), ("musical", "Notenschreibweise (Am, E)"),
           ("camelot", "Camelot (8A, 12B)"), ("openkey", "Open Key (1m, 5d)")]
FORMAT_KEYS = [key for key, _ in FORMATS]
DEFAULT_FORMAT = "original"

# Tonhöhenklasse 0 = C … 11 = B; Schreibweise wie in DJ-Software üblich
MAJOR_NAMES = ("C", "Db", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B")
MINOR_NAMES = ("Cm", "C#m", "Dm", "Ebm", "Em", "Fm", "F#m", "Gm", "G#m", "Am", "Bbm", "Bm")
_NOTE_PITCH = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11, "H": 11}
_NOTE = re.compile(
    r"^([A-H])\s*(#|♯|b|♭|is|es|s)?[\s-]*(m|min|minor|moll|maj|major|dur)?$", re.IGNORECASE)
_NUMBERED = re.compile(r"^0?(\d{1,2})\s*([ABab]|[mdMD])$")

_format = DEFAULT_FORMAT


def parse(text):
    """Tonart -> (Tonhöhenklasse 0–11, Moll?) oder None, wenn nicht erkennbar.
    "8A" -> (9, True), "1d" -> (0, False), "F# minor" -> (6, True), "Es-Dur" -> (3, False)."""
    raw = str(text or "").strip()
    match = _NUMBERED.match(raw)
    if match and 1 <= int(match.group(1)) <= 12:
        number, letter = int(match.group(1)), match.group(2).upper()
        if letter in "MD":                                  # Open Key 1d = C = Camelot 8B
            number, letter = (number + 6) % 12 + 1, ("A" if letter == "M" else "B")
        minor = letter == "A"
        return (number * 7 + (1 if minor else 4)) % 12, minor   # Camelot 8A = Am, 8B = C
    match = _NOTE.match(raw)
    if not match:
        return None
    note, accidental, mode = match.groups()
    pitch = _NOTE_PITCH[note.upper()]
    accidental = (accidental or "").lower()
    if accidental in ("#", "♯", "is"):
        pitch += 1
    elif accidental in ("b", "♭", "es", "s"):
        pitch -= 1
    return pitch % 12, (mode or "").lower() in ("m", "min", "minor", "moll")


def name(pitch, minor, fmt="musical"):
    """(Tonhöhenklasse, Moll?) im Format fmt ("musical", "camelot" oder "openkey")."""
    if fmt in ("camelot", "openkey"):
        number = ((pitch - (9 if minor else 0)) * 7 + 7) % 12 + 1     # Camelot: C = Am = 8
        if fmt == "camelot":
            return f"{number}{'A' if minor else 'B'}"
        return f"{(number + 4) % 12 + 1}{'m' if minor else 'd'}"     # Open Key: 8A = 1m
    return (MINOR_NAMES if minor else MAJOR_NAMES)[pitch % 12]


def convert(text, fmt=None):
    """Tonart im Format fmt (Standard: eingestelltes Format); Unbekanntes bleibt unverändert."""
    fmt = fmt or _format
    if fmt == "original" or not text:
        return text or ""
    parsed = parse(text)
    return name(*parsed, fmt) if parsed else str(text)


def set_format(fmt):
    global _format
    _format = fmt if fmt in FORMAT_KEYS else DEFAULT_FORMAT


def current_format():
    return _format


def sort_key(text):
    """Sortierschlüssel nach Quintenzirkel (Camelot-Reihenfolge), Unbekanntes ans Ende."""
    parsed = parse(text)
    if parsed is None:
        return (1, 0, str(text or "").casefold())
    number = int(name(*parsed, "camelot")[:-1])
    return (0, number, 0 if parsed[1] else 1)


def semitones(rate):
    """Verschiebung der Tonhöhe in Halbtönen bei Tempo `rate` ohne Keylock (+6 % ≈ +1)."""
    import math
    return 12.0 * math.log2(rate) if rate > 0 else 0.0


def transpose(text, steps, fmt=None):
    """Tonart um `steps` Halbtöne verschoben, im Format fmt (Standard: eingestelltes; bei „wie
    gespeichert“ in der Schreibweise der gespeicherten Tonart). "" wenn nicht erkennbar."""
    parsed = parse(text)
    if parsed is None:
        return ""
    fmt = fmt or _format
    if fmt == "original":
        match = _NUMBERED.match(str(text).strip())
        fmt = ("openkey" if match.group(2).upper() in "MD" else "camelot") if match else "musical"
    pitch, minor = parsed
    return name((pitch + steps) % 12, minor, fmt)
