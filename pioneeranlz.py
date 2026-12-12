"""Schreiber für die Analysedateien (ANLZ0000.DAT und .EXT) des Pioneer-Sticks, ohne GTK.

Format (aus echten Rekordbox-Sticks abgeleitet, alles big endian): Kopf "PMAI", danach Tags mit
je vier Zeichen Name, Kopflänge und Gesamtlänge. Die DAT-Datei enthält Pfad, Raster, Vorschau-
Wellenform und Cues (Hot Cue A bis C, Memory Cues), die EXT-Datei die detaillierte Wellenform und
alle Cues im erweiterten Format.
"""
import struct

NO_LOOP = 0xffffffff
PREVIEW_COLUMNS = 400            # PWAV
MINI_COLUMNS = 100               # PWV2
DETAIL_PER_SECOND = 150          # PWV3
HOT_CUES_IN_DAT = 3


def _tag(name, header_extra, body):
    header = name.encode("ascii") + struct.pack(">II", 12 + len(header_extra), 12 + len(header_extra) + len(body))
    return header + header_extra + body


def _file(tags):
    body = b"".join(tags)
    head = b"PMAI" + struct.pack(">II", 28, 28 + len(body)) + bytes.fromhex("00000001000100000001000000000000")
    return head + body


# ---------- einzelne Tags ----------
def ppth(path):
    raw = (path + "\0").encode("utf-16-be")
    return _tag("PPTH", struct.pack(">I", len(raw)), raw)


def pvbr():
    """Suchtabelle für VBR-MP3: Rekordbox schreibt sie nur dort; bei uns immer Nullen."""
    return _tag("PVBR", struct.pack(">I", 0), bytes(1604))


def pqtz(beats):
    """Beatgrid. ``beats`` = Liste (Beat im Takt 1 bis 4, Tempo x 100, Zeit in ms)."""
    body = b"".join(struct.pack(">HHI", n, bpm, ms) for n, bpm, ms in beats)
    return _tag("PQTZ", struct.pack(">III", 0, 0x80000, len(beats)), body)


def pwav(heights, whiteness):
    """Vorschau-Wellenform: 400 Spalten, je Höhe 0 bis 31 und Helligkeit 0 bis 7."""
    assert len(heights) == PREVIEW_COLUMNS
    body = bytes(((w & 7) << 5) | (h & 31) for h, w in zip(heights, whiteness))
    return _tag("PWAV", struct.pack(">II", PREVIEW_COLUMNS, 0x10000), body)


def pwv2(heights):
    """Kleine Vorschau-Wellenform (100 Spalten, Höhe 0 bis 15)."""
    assert len(heights) == MINI_COLUMNS
    return _tag("PWV2", struct.pack(">II", MINI_COLUMNS, 0x10000), bytes(h & 15 for h in heights))


def pwv3(heights, whiteness):
    """Detaillierte Wellenform, 150 Spalten pro Sekunde."""
    body = bytes(((w & 7) << 5) | (h & 31) for h, w in zip(heights, whiteness))
    return _tag("PWV3", struct.pack(">IIHH", 1, len(heights), 0x960000 >> 16, 0), body)


# ---------- Cues ----------
class CueSpec:
    """Ein Cue für den Export: hot = 0 für Memory Cue, sonst 1 bis 8; Zeiten in ms."""
    def __init__(self, hot, start_ms, end_ms=None, beats=None):
        self.hot = hot
        self.start = int(start_ms)
        self.end = None if end_ms is None else int(end_ms)
        self.beats = beats            # Länge des Loops in Beats (nur Loops)

    @property
    def is_loop(self):
        return self.end is not None


def _loop_fraction(beats):
    """Loop-Länge als Bruch (Zähler, Nenner) wie bei Rekordbox: 16/1, 1/2 …"""
    if not beats or beats <= 0:
        return 0, 0
    if beats >= 1:
        return max(1, round(beats)), 1
    return 1, max(1, round(1 / beats))


def _pcpt(cue, first, last):
    kind = 2 if cue.is_loop else 1
    body = struct.pack(">IIIHHBBHII", cue.hot, 0, 0x10000, first, last, kind, 0, 0x3e8,
                       cue.start, NO_LOOP if cue.end is None else cue.end) + bytes(16)
    return b"PCPT" + struct.pack(">II", 0x1c, 0x38) + body


def _pcob(kind, entries):
    """kind 1 = Hot Cues, 0 = Memory Cues. ``entries`` sind fertige PCPT-Tags."""
    last = 1 if (kind == 0 and entries) else 0xffffffff
    header = struct.pack(">IHHI", kind, 0, len(entries), last)
    return b"PCOB" + struct.pack(">II", 24, 24 + sum(len(e) for e in entries)) + header + b"".join(entries)


def _pco2(kind, entries):
    header = struct.pack(">IHH", kind, len(entries), 0)
    return b"PCO2" + struct.pack(">II", 20, 20 + sum(len(e) for e in entries)) + header + b"".join(entries)


def _pcp2(cue, color):
    """Cue im erweiterten Format (88 Byte). ``color`` = (Byte 45, Byte 46) bei Hot Cues, sonst None."""
    numer, denom = _loop_fraction(cue.beats) if cue.is_loop else (0, 0)
    body = bytearray(76)
    struct.pack_into(">IBBHII", body, 0, cue.hot, 2 if cue.is_loop else 1, 0, 0x3e8, cue.start,
                     NO_LOOP if cue.end is None else cue.end)
    body[16] = 0
    body[17] = 1
    struct.pack_into(">HH", body, 24, numer, denom)
    if color:
        body[33], body[34] = color
    return b"PCP2" + struct.pack(">II", 16, 88) + bytes(body)


HOT_COLOR = (0x1a, 0xff)
HOT_LOOP_COLOR = (0xff, 0x8c)


def _memory_entries(cues):
    """Memory Cues absteigend nach Zeit, untereinander verkettet (vorheriger/nächster Eintrag)."""
    ordered = sorted(cues, key=lambda c: -c.start)
    out = []
    for i, cue in enumerate(ordered):
        first = i - 1 if i > 0 else 0xffff
        last = i + 1 if i + 1 < len(ordered) else 0xffff
        out.append(_pcpt(cue, first, last))
    return out


def _hot_entries(cues):
    ordered = sorted(cues, key=lambda c: -c.hot)
    return [_pcpt(c, 0xffff, 0xffff) for c in ordered]


def cue_tags_dat(cues):
    hot = [c for c in cues if 1 <= c.hot <= HOT_CUES_IN_DAT]
    memory = [c for c in cues if c.hot == 0]
    return [_pcob(1, _hot_entries(hot)), _pcob(0, _memory_entries(memory))]


def cue_tags_ext(cues):
    hot = [c for c in cues if c.hot >= 1]
    hot_ext = [c for c in hot if c.hot > HOT_CUES_IN_DAT]
    memory = [c for c in cues if c.hot == 0]
    tags = [_pcob(1, _hot_entries(hot_ext)), _pcob(0, [])]
    ordered = sorted(hot, key=lambda c: -c.hot)
    tags.append(_pco2(1, [_pcp2(c, HOT_LOOP_COLOR if c.is_loop else HOT_COLOR) for c in ordered]))
    tags.append(_pco2(0, [_pcp2(c, None) for c in sorted(memory, key=lambda c: -c.start)]))
    return tags


# ---------- ganze Dateien ----------
def build_dat(path, beats, preview, mini, cues):
    """preview = (Höhen, Helligkeit) mit 400 Werten, mini = 100 Höhen."""
    tags = [ppth(path), pvbr(), pqtz(beats), pwav(*preview), pwv2(mini)] + cue_tags_dat(cues)
    return _file(tags)


def build_ext(path, detail, cues):
    """detail = (Höhen, Helligkeit) mit 150 Werten pro Sekunde."""
    tags = [ppth(path), pwv3(*detail)] + cue_tags_ext(cues)
    return _file(tags)


# ---------- Lesen (für Tests) ----------
def read_tags(data):
    assert data[:4] == b"PMAI"
    head, total = struct.unpack(">II", data[4:12])
    pos, out = head, []
    while pos < total:
        name = data[pos:pos + 4].decode("ascii")
        hlen, tlen = struct.unpack(">II", data[pos + 4:pos + 12])
        out.append((name, pos, hlen, tlen))
        pos += tlen
    return out