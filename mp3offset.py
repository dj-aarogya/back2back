"""Um wie viel Rekordbox und die Pioneer-Player MP3-Positionen später zählen als GStreamer.

Es hängt vom ersten Bild der Datei ab, gemessen an 350 Tracks (tools/tempocheck.py):
- Kopf von LAME mit gültiger Prüfsumme: 51 ms. Rekordbox zählt das Bild mit dem Kopf und den Vorlauf mit.
- Kopf ohne gültige Prüfsumme (z. B. iTunes): 26 ms, nur das Bild mit dem Kopf.
- ohne Kopf oder mit dem von FFmpeg („Lavc“): gleich.
"""
import os
from functools import lru_cache

from models import MP3_OFFSET_MS

FRAME = 1152 / 44100 * 1000 / MP3_OFFSET_MS      # Anteil des einen Bilds am ganzen Versatz


def is_mp3(path):
    return path.lower().endswith(".mp3")


def read_header(path):
    """Erstes Bild einer MP3: {"rate", "head": "" | "Info" | "Xing" | "VBRI", "encoder", "delay" (Samples), "valid"
    (Prüfsumme)}. None, wenn keins zu erkennen ist."""
    with open(path, "rb") as file:
        data = file.read(10)
        start = 0
        if data[:3] == b"ID3" and len(data) == 10:
            start = 10 + (data[6] << 21 | data[7] << 14 | data[8] << 7 | data[9]) + (10 if data[5] & 0x10 else 0)
        file.seek(start)
        data = file.read(8192)
    sync = next((i for i in range(len(data) - 200) if data[i] == 0xFF and data[i + 1] & 0xE6 == 0xE2
                 and data[i + 2] >> 4 not in (0, 15) and data[i + 2] & 0x0C != 0x0C), None)
    if sync is None:
        return None
    frame = data[sync:]
    mpeg1, mono = frame[1] & 0x18 == 0x18, frame[3] >> 6 == 3
    found = {"rate": (44100, 48000, 32000)[frame[2] >> 2 & 3] // (1 if mpeg1 else 2),
             "head": "", "encoder": "", "delay": 0, "valid": False}
    head = 4 + ((17 if mono else 32) if mpeg1 else (9 if mono else 17))
    if frame[head:head + 4] not in (b"Xing", b"Info"):
        found["head"] = "VBRI" if frame[36:40] == b"VBRI" else ""
        return found
    found["head"] = frame[head:head + 4].decode("ascii")
    flags = frame[head + 7]
    tag = head + 8 + 4 * (flags & 1) + 4 * (flags >> 1 & 1) + 100 * (flags >> 2 & 1) + 4 * (flags >> 3 & 1)
    if len(frame) < tag + 36 or not frame[tag:tag + 4].isalnum():
        return found
    crc = 0
    for byte in frame[:tag + 34]:
        crc ^= byte
        for _bit in range(8):
            crc = crc >> 1 ^ (0xA001 if crc & 1 else 0)
    found.update(encoder=frame[tag:tag + 4].decode("ascii", "replace"),
                 delay=frame[tag + 21] << 4 | frame[tag + 22] >> 4,
                 valid=crc == frame[tag + 34] << 8 | frame[tag + 35])
    return found


@lru_cache(maxsize=None)
def _share(path, _mtime, _size):
    """Anteil am ganzen Versatz (0 bis 1). Eine unlesbare Datei gilt als die häufigste Art."""
    header = read_header(path)
    if header is None:
        return 1.0
    if header["head"] not in ("Info", "Xing") or header["encoder"].startswith("Lav") and header["valid"]:
        return 0.0
    return (1.0 if header["valid"] else FRAME) * 44100 / header["rate"]


def offset_ms(path, full=MP3_OFFSET_MS):
    """So viele ms zählt Rekordbox bei dieser Datei später. full: der Versatz bei MP3s von LAME (Einstellung
    „mp3_offset_ms“); die übrigen richten sich danach."""
    if not is_mp3(path) or not full:
        return 0.0
    try:
        stat = os.stat(path)
        return full * _share(path, stat.st_mtime_ns, stat.st_size)
    except OSError:
        return float(full)
