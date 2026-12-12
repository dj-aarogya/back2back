"""Schreiber für die Rekordbox-Datenbank export.pdb (DeviceSQL), ohne GTK.

Aufbau (aus echten Rekordbox-Sticks abgeleitet, Seitengröße 4096, little endian):
  Seite 0       Dateikopf mit 20 Tabellenverweisen (Typ, Reserveseite, erste Seite, letzte Seite)
  je Tabelle    eine Indexseite (listet die Datenseiten), dann die Datenseiten, dann eine leere Reserveseite
  Datenseite    40 Byte Kopf, ab 0x28 der Heap mit den Zeilen; am Seitenende je 16 Zeilen ein Block
                (36 Byte: 16 Zeilenoffsets in umgekehrter Reihenfolge, Anwesenheitsbits, Änderungsbits)

Die Zeilenformate stehen in den Funktionen ``*_row``. Strings sind DeviceSQL-Strings (dstring).
"""
import struct

import pioneerdata

PAGE = 4096
HEAP = 0x28
EMPTY = 0x1ffffff8

# Tabellentypen in der Reihenfolge des Dateikopfs
TRACKS, GENRES, ARTISTS, ALBUMS, LABELS, KEYS, COLORS, PLAYLIST_TREE, PLAYLIST_ENTRIES = range(9)
ARTWORK, COLUMNS, HISTORY = 13, 16, 19
TABLE_COUNT = 20
FLAGS_DATA = 0x24

# Bei Rekordbox beobachtete Voreinstellungen unbekannter Felder
TRACK_BITMASK = 0x700
TRACK_UNKNOWN_14 = 0
TRACK_UNKNOWN_18 = 4955
TRACK_UNKNOWN_1A = 51601


# ---------- Strings ----------
def dstring(text):
    """DeviceSQL-String: kurzes ASCII (Längenbyte), langes ASCII (0x40) oder UTF-16 (0x90)."""
    text = text or ""
    if text.isascii():
        raw = text.encode("ascii")
        if len(raw) <= 126:
            return bytes([((len(raw) + 1) << 1) | 1]) + raw
        return struct.pack("<BHB", 0x40, len(raw) + 4, 0) + raw
    raw = text.encode("utf-16-le")
    return struct.pack("<BHB", 0x90, len(raw) + 4, 0) + raw


def pad4(data):
    return data + b"\0" * (-len(data) % 4)


# ---------- Zeilen ----------
def genre_row(row_id, name):
    return pad4(struct.pack("<I", row_id) + dstring(name))


label_row = genre_row


def color_row(color_id, name):
    """Zeile der Farbtabelle (wie in den Vorlagen: 5 Nullbytes, ID, Nullbyte, Name)."""
    return pad4(b"\0" * 5 + struct.pack("<HB", color_id, 0) + dstring(name))


def key_row(row_id, name):
    return pad4(struct.pack("<II", row_id, row_id) + dstring(name))


def artist_row(index, row_id, name):
    s = dstring(name)
    shift = (index * 0x20) & 0xffff
    if len(s) < 0x80:
        return pad4(struct.pack("<HHIBB", 0x60, shift, row_id, 3, 10) + s)
    return pad4(struct.pack("<HHIBBH", 0x64, shift, row_id, 3, 0, 12) + s)


def album_row(index, row_id, artist_id, name):
    s = dstring(name)
    shift = (index * 0x20) & 0xffff
    head = struct.pack("<HHIIII", 0x80, shift, 0, artist_id, row_id, 0)
    if len(s) < 0x80:
        return pad4(head + struct.pack("<BB", 3, 22) + s)
    head = struct.pack("<HHIIII", 0x84, shift, 0, artist_id, row_id, 0)
    return pad4(head + struct.pack("<BBH", 3, 0, 24) + s)


def playlist_tree_row(row_id, parent, sort, name, is_folder):
    return pad4(struct.pack("<IIIII", parent, 0, sort, row_id, 1 if is_folder else 0) + dstring(name))


def playlist_entry_row(entry, track_id, playlist_id):
    return struct.pack("<III", entry, track_id, playlist_id)


def artwork_row(row_id, path):
    return pad4(struct.pack("<I", row_id) + dstring(path))


STRING_NAMES = ("isrc", "texter", "u2", "u3", "u4", "message", "kuvo", "autoload", "u8", "u9",
                "date_added", "release_date", "mix_name", "u13", "analyze_path", "analyze_date",
                "comment", "title", "u18", "filename", "file_path")
STRING_DEFAULTS = {"u2": "1", "u3": "\x01", "u4": "\x02"}


def track_row(index, t):
    """Eine Track-Zeile. ``t`` ist ein dict mit den Zahlenfeldern (sample_rate, composer_id,
    file_size, artwork_id, key_id, orig_artist, label_id, remixer, bitrate, track_number, tempo
    (BPM x 100), genre_id, album_id, artist_id, id, disc, plays, year, depth, duration (s), color,
    rating, file_type) und ``strings`` (Name -> Text)."""
    strings = dict(STRING_DEFAULTS)
    strings.update(t.get("strings", {}))
    head = struct.pack(
        "<HHIIIIIHH" + "I" * 12 + "HHHHHHBBHH",
        0x24, (index * 0x20) & 0xffff, TRACK_BITMASK, t["sample_rate"], t.get("composer_id", 0), t["file_size"],
        TRACK_UNKNOWN_14, TRACK_UNKNOWN_18, TRACK_UNKNOWN_1A,
        t.get("artwork_id", 0), t.get("key_id", 0), t.get("orig_artist", 0), t.get("label_id", 0),
        t.get("remixer", 0), t.get("bitrate", 0), t.get("track_number", 0), t.get("tempo", 0),
        t.get("genre_id", 0), t.get("album_id", 0), t.get("artist_id", 0), t["id"],
        t.get("disc", 0), t.get("plays", 0), t.get("year", 0), t.get("depth", 16), t.get("duration", 0),
        41, t.get("color", 0), t.get("rating", 0), t["file_type"], 3)
    # struct: die 3 Felder 0x14/0x18/0x1a sind oben als I, H, H gepackt; das Format oben muss genau
    # 0x5e Byte ergeben
    assert len(head) == 0x5e, len(head)
    body = b""
    offsets = []
    base = 0x5e + 42
    for name in STRING_NAMES:
        offsets.append(base + len(body))
        body += dstring(strings.get(name, ""))
    return pad4(head + struct.pack("<21H", *offsets) + body)


# ---------- Seiten ----------
def _data_page(page_index, table_type, next_page, rows, sequence, flags=FLAGS_DATA):
    """Eine Datenseite aus fertigen Zeilen (bytes). Gibt die 4096 Byte zurück."""
    n = len(rows)
    page = bytearray(PAGE)
    offsets, pos = [], 0
    for row in rows:
        offsets.append(pos)
        page[HEAP + pos:HEAP + pos + len(row)] = row
        pos += len(row)
    used = pos
    groups = (n + 15) // 16
    free = PAGE - HEAP - used - (2 * n + 4 * groups)
    assert free >= 0, "Seite zu voll"
    struct.pack_into("<IIIII", page, 0, 0, page_index, table_type, next_page, sequence)
    packed = (n & 0x1fff) | (n << 13)
    page[0x18:0x1b] = packed.to_bytes(3, "little")
    page[0x1b] = flags
    struct.pack_into("<HHHHHH", page, 0x1c, free, used, n, 0, 0, 0)
    for g in range(groups):
        base = PAGE - g * 36
        chunk = offsets[g * 16:(g + 1) * 16]
        flags_bits = (1 << len(chunk)) - 1
        for k, off in enumerate(chunk):
            struct.pack_into("<H", page, base - 6 - 2 * k, off)
        struct.pack_into("<HH", page, base - 4, flags_bits, flags_bits)
    return bytes(page)


def _index_page(page_index, table_type, first_data, data_pages, sequence):
    """Indexseite: nennt die Datenseiten (Seitennummer << 3)."""
    assert len(data_pages) < 1000, "zu viele Datenseiten für eine Indexseite"
    page = bytearray(PAGE)
    struct.pack_into("<IIIII", page, 0, 0, page_index, table_type, first_data, sequence)
    page[0x1b] = 0x64
    struct.pack_into("<I", page, 0x1c, 0)
    struct.pack_into("<HH", page, 0x20, 0x1fff, 0x1fff)
    struct.pack_into("<HH", page, 0x24, 0x3ec, len(data_pages))
    struct.pack_into("<IIII", page, 0x28, page_index, first_data, 0x03ffffff, 0)
    struct.pack_into("<HH", page, 0x38, len(data_pages), 0x1fff)
    entries = [(p << 3) for p in data_pages]
    entries += [EMPTY] * (1019 - 15 - len(entries))
    struct.pack_into("<%dI" % len(entries), page, 0x3c, *entries)
    return bytes(page)


def split_pages(rows):
    """Verteilt Zeilen auf Seiten (je so viele, wie hineinpassen)."""
    pages, current, used = [], [], 0
    for row in rows:
        need = len(row) + 2
        extra = 4 if len(current) % 16 == 0 else 0
        if current and (used + need + extra > PAGE - HEAP or len(current) >= 0x1fff):
            pages.append(current)
            current, used = [], 0
            extra = 4
        current.append(row)
        used += need + extra
    if current:
        pages.append(current)
    return pages


def build_pdb(tables, sequence=100):
    """Baut export.pdb. ``tables`` bildet den Tabellentyp auf eine Liste fertiger Zeilen ab
    (fehlende Typen sind leer; Farben und Spaltenlisten kommen aus den festen Vorlagen, die Farben
    nur, wenn ``tables`` keine eigenen enthält)."""
    tables = dict(tables)
    for kind, rows in pioneerdata.CONSTANT_ROWS.items():
        if kind != COLORS or kind not in tables:
            tables[kind] = list(rows)
    pages = [None]                                  # Seite 0 wird am Ende gefüllt
    entries = []
    constant_seq = {COLORS: 2, COLUMNS: 3, 17: 4, 18: 5, PLAYLIST_TREE: 6}
    seq = max(sequence, 7)
    for kind in range(TABLE_COUNT):
        rows = tables.get(kind, [])
        index_no = len(pages)
        chunks = split_pages(rows)
        data_nos = [index_no + 1 + i for i in range(len(chunks))]
        empty_no = index_no + 1 + len(chunks)
        table_seq = constant_seq.get(kind, seq)
        pages.append(None)                          # Indexseite, unten gefüllt
        for i, chunk in enumerate(chunks):
            nxt = data_nos[i + 1] if i + 1 < len(chunks) else empty_no
            pages.append(_data_page(data_nos[i], kind, nxt, chunk, table_seq))
        pages.append(bytes(PAGE))                   # leere Reserveseite
        first_data = data_nos[0] if data_nos else empty_no
        pages[index_no] = _index_page(index_no, kind, first_data, data_nos, table_seq)
        last = data_nos[-1] if data_nos else index_no
        entries.append((kind, empty_no, index_no, last))
    header = bytearray(PAGE)
    struct.pack_into("<7I", header, 0, 0, PAGE, TABLE_COUNT, len(pages), 5, seq, 0)
    for i, entry in enumerate(entries):
        struct.pack_into("<4I", header, 28 + 16 * i, *entry)
    pages[0] = bytes(header)
    return b"".join(pages)


# ---------- Lesen (für Tests) ----------
def read_pdb(data):
    """Liest eine export.pdb zurück: {Tabellentyp: [(vorhanden, Zeilenbytes bis Seitenende...)]}.
    Gibt pro Tabelle eine Liste von (Seite, Zeilenindex, vorhanden, Offset in der Datei) zurück."""
    plen = struct.unpack_from("<I", data, 4)[0]
    ntab = struct.unpack_from("<I", data, 8)[0]
    result = {}
    for i in range(ntab):
        kind, empty, first, last = struct.unpack_from("<4I", data, 28 + 16 * i)
        rows, page_no, seen = [], first, set()
        while page_no not in seen and page_no * plen < len(data):
            seen.add(page_no)
            p = data[page_no * plen:(page_no + 1) * plen]
            nxt = struct.unpack_from("<I", p, 12)[0]
            packed = int.from_bytes(p[0x18:0x1b], "little")
            n = packed & 0x1fff
            if not (p[0x1b] & 0x40):
                for g in range((n + 15) // 16):
                    base = plen - g * 36
                    present = struct.unpack_from("<H", p, base - 4)[0]
                    for k in range(min(16, n - g * 16)):
                        off = struct.unpack_from("<H", p, base - 6 - 2 * k)[0]
                        rows.append((page_no, g * 16 + k, bool(present >> k & 1),
                                     page_no * plen + HEAP + off))
            if page_no == last:
                break
            page_no = nxt
        result[kind] = rows
    return result