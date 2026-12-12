"""Druck auf den Brother P-touch Cube PT-P300BT (Bluetooth, Raster-Befehlssatz).

Ohne GTK. Ablauf eines Druckauftrags:
  1. Verbindung öffnen: COM-Port (Windows: die beim Koppeln angelegte „ausgehende“ serielle
     Bluetooth-Schnittstelle, z. B. COM5), Gerätedatei (Linux: /dev/rfcomm0) oder direkt die
     Bluetooth-Adresse („AA:BB:CC:DD:EE:FF“, RFCOMM-Kanal 1).
  2. Status abfragen (32 Byte): Band eingelegt, kein Fehler, Bandbreite.
  3. Druckparameter, Modus, Kompression, dann je Rasterzeile 16 Byte (128 Punkte quer zum Band,
     180 dpi), PackBits-komprimiert. Am Ende 0x1A = drucken und Band vorschieben.
  4. Statusmeldungen lesen, bis „Druck fertig“ (oder Fehler) kommt.

Das Bild wird hier als Liste von Spalten übergeben (siehe raster_lines_from_rows): Spalte 0 wird
zuerst gedruckt. Auf 12-mm-Band sind nur die mittleren 64 Punkte (9 mm) bedruckbar.
"""
import os
import re
import struct
import sys
import time

DPI = 180
LINE_DOTS = 128                     # Druckkopf: Punkte je Rasterzeile
LINE_BYTES = LINE_DOTS // 8
PRINT_HEIGHT = 64                   # bedruckbare Punkte auf 12-mm-Band (mittig)
MAX_LENGTH_MM = 499                 # längstes Label laut Brother
MAX_LINES = int(MAX_LENGTH_MM * DPI / 25.4)
LEAD_MM = 25                        # Band, das vor jedem Druck ungenutzt durchläuft (ca.)
SPEED_MM_S = 20                     # Druckgeschwindigkeit (ca.)
STATUS_SIZE = 32

ERROR_TEXTS = (
    "Band ersetzen", "Erweiterungspuffer voll", "Übertragungsfehler", "Übertragungspuffer voll",
    "Deckel offen", "Überhitzt oder abgebrochen", "Vorschubfehler", "Systemfehler",
    "Kein Band eingelegt", "Bandende", "Schneidemesser blockiert", "Akku schwach",
    "Drucker wird benutzt", "Drucker nicht eingeschaltet", "Überspannung", "Lüfterfehler",
)
STATUS_REPLY, STATUS_DONE, STATUS_ERROR, STATUS_OFF, STATUS_NOTIFY, STATUS_PHASE = 0, 1, 2, 4, 5, 6

BT_ADDRESS = re.compile(r"^[0-9A-Fa-f]{2}([:-][0-9A-Fa-f]{2}){5}$")


class PrinterError(Exception):
    pass


# ---------- Bild -> Rasterdaten ----------
def mm_to_dots(mm):
    return int(round(mm * DPI / 25.4))


def dots_to_mm(dots):
    return dots * 25.4 / DPI


def raster_lines_from_rows(rows, width):
    """rows: Liste von PRINT_HEIGHT (oder weniger) Zeilen des Labelbilds, jede ein bytes-artiges
    Objekt mit width Werten (wahr = schwarz). Zeile 0 ist oben (= Bandkante oben beim Lesen).
    Ergebnis: eine Rasterzeile (16 Byte) je Bildspalte, das Bild mittig im Druckkopf."""
    height = len(rows)
    if height > PRINT_HEIGHT:
        raise ValueError("Bild höher als der bedruckbare Bereich")
    offset = (LINE_DOTS - height) // 2
    lines = []
    for x in range(width):
        bits = 0
        for y in range(height):
            if rows[y][x]:
                bits |= 1 << (LINE_DOTS - 1 - (offset + y))     # erstes Bit = höchstes Bit
        lines.append(bits.to_bytes(LINE_BYTES, "big"))
    return lines


def packbits(data):
    """TIFF-PackBits: Läufe gleicher Bytes als (1-n, Byte), sonst (n-1, n Bytes); n ≤ 128."""
    out = bytearray()
    i, n = 0, len(data)
    while i < n:
        run = 1
        while i + run < n and run < 128 and data[i + run] == data[i]:
            run += 1
        if run >= 2:
            out.append((1 - run) & 0xFF)
            out.append(data[i])
            i += run
            continue
        start = i                       # wörtliche Folge bis zum nächsten Lauf (≥ 2 gleiche)
        i += 1
        while i < n and i - start < 128 and not (i + 1 < n and data[i] == data[i + 1]):
            i += 1
        out.append(i - start - 1)
        out.extend(data[start:i])
    return bytes(out)


def unpackbits(data):
    """Gegenstück zu packbits (für Tests)."""
    out, i = bytearray(), 0
    while i < len(data):
        h = data[i]
        i += 1
        if h < 128:
            out.extend(data[i:i + h + 1])
            i += h + 1
        elif h > 128:
            out.extend(data[i:i + 1] * (257 - h))
            i += 1
    return bytes(out)


# ---------- Befehle ----------
def cmd_invalidate():
    return b"\x00" * 64


def cmd_reset():
    return b"\x1b@"


def cmd_raster_mode():
    return b"\x1bia\x01"


def cmd_status_request():
    return b"\x1biS"


def cmd_print_parameters(media_type, width_mm, length_mm, lines):
    """ESC i z: gültige Felder Breite | Qualität | Wiederanlauf; Länge 0 = Endlosband."""
    return b"\x1biz" + struct.pack("<4BI2B", 0x04 | 0x40 | 0x80, media_type, width_mm,
                                   length_mm, lines, 0, 0)


def cmd_advanced_mode(chaining=False):
    return b"\x1biK" + bytes([0 if chaining else 0x08])


def cmd_mode(auto_cut=False, mirror=False):
    return b"\x1biM" + bytes([(0x40 if auto_cut else 0) | (0x80 if mirror else 0)])


def cmd_margin(dots):
    return b"\x1bid" + struct.pack("<H", dots)


def cmd_compression(on=True):
    return b"M" + bytes([2 if on else 0])


def cmd_line(line, compress=True):
    if not any(line):
        return b"Z"
    data = packbits(line) if compress else bytes(line)
    return b"G" + struct.pack("<H", len(data)) + data


def cmd_print_feed():
    return b"\x1a"


def build_job(lines, status=None, margin=0, compress=True):
    """Befehlsfolge eines Labels (ohne die vorangestellte Statusabfrage)."""
    if not lines:
        raise ValueError("leeres Label")
    if len(lines) > MAX_LINES:
        raise PrinterError(f"Label zu lang: {dots_to_mm(len(lines)) / 10:.1f} cm "
                           f"(höchstens 49,9 cm)".replace(".", ","))
    media_type = status.tape_type if status else 0x01
    width_mm = status.tape_width if status and status.tape_width else 12
    parts = [cmd_invalidate(), cmd_reset(), cmd_raster_mode(),
             cmd_print_parameters(media_type, width_mm, 0, len(lines)),
             cmd_advanced_mode(False), cmd_mode(False, False), cmd_margin(margin),
             cmd_compression(compress)]
    parts.extend(cmd_line(line, compress) for line in lines)
    parts.append(cmd_print_feed())
    return b"".join(parts)


# ---------- Status ----------
class Status:
    """Die 32 Byte einer Statusmeldung, ausgewertet."""

    def __init__(self, data):
        if len(data) != STATUS_SIZE or data[0] != 0x80:
            raise PrinterError("Ungültige Statusantwort vom Drucker")
        self.raw = bytes(data)
        self.model = data[4]
        self.error = struct.unpack(">H", data[8:10])[0]
        self.tape_width = data[10]
        self.tape_type = data[11]
        self.tape_length = data[17]
        self.status_type = data[18]
        self.phase_type = data[19]
        self.phase = struct.unpack(">H", data[20:22])[0]
        self.notification = data[22]

    def errors(self):
        return [text for bit, text in enumerate(ERROR_TEXTS) if self.error & (1 << bit)]

    def ready(self):
        return not self.error and self.phase_type == 0 and self.phase == 0

    def describe(self):
        if self.error:
            return ", ".join(self.errors())
        if self.status_type == STATUS_OFF:
            return "Drucker ausgeschaltet"
        tape = f"{self.tape_width} mm Band" if self.tape_width else "kein Band erkannt"
        return tape if self.ready() else f"{tape}, Drucker beschäftigt"


# ---------- Verbindung ----------
class _PosixPort:
    """Gerätedatei (z. B. /dev/rfcomm0) mit Lese-Zeitlimit über select."""

    def __init__(self, path):
        self.fd = os.open(path, os.O_RDWR | getattr(os, "O_NOCTTY", 0))

    def write(self, data):
        view = memoryview(data)
        while view:
            view = view[os.write(self.fd, view):]

    def read(self, size, timeout):
        import select
        buf, end = bytearray(), time.monotonic() + timeout
        while len(buf) < size:
            left = end - time.monotonic()
            if left <= 0 or not select.select([self.fd], [], [], left)[0]:
                break
            chunk = os.read(self.fd, size - len(buf))
            if not chunk:
                break
            buf.extend(chunk)
        return bytes(buf)

    def close(self):
        os.close(self.fd)


class _WindowsPort:
    """COM-Port über die Windows-API (ohne Zusatzpakete), mit Lese-Zeitlimits."""

    def __init__(self, name):
        import ctypes
        from ctypes import wintypes
        self._k32 = k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateFileW.restype = wintypes.HANDLE
        k32.CreateFileW.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                    wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
        for fn in ("ReadFile", "WriteFile"):
            getattr(k32, fn).argtypes = (wintypes.HANDLE, wintypes.LPVOID, wintypes.DWORD,
                                         ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID)
        k32.SetCommTimeouts.argtypes = (wintypes.HANDLE, wintypes.LPVOID)
        k32.CloseHandle.argtypes = (wintypes.HANDLE,)
        k32.PurgeComm.argtypes = (wintypes.HANDLE, wintypes.DWORD)
        self._ct, self._wt = ctypes, wintypes
        path = name if name.startswith("\\\\") else "\\\\.\\" + name
        handle = k32.CreateFileW(path, 0xC0000000, 0, None, 3, 0, None)   # lesen+schreiben, vorhanden
        if handle in (None, ctypes.c_void_p(-1).value):
            raise OSError(ctypes.get_last_error(), f"{name} lässt sich nicht öffnen", name)
        self.handle = handle
        k32.PurgeComm(handle, 0x0008 | 0x0004)          # alte Empfangs-/Sendedaten verwerfen
        self._timeout_ms = None

    def _set_timeout(self, timeout):
        ms = max(1, int(timeout * 1000))
        if ms == self._timeout_ms:
            return
        # ReadIntervalTimeout, ReadTotalMultiplier, ReadTotalConstant, WriteMultiplier, WriteConstant
        timeouts = (self._wt.DWORD * 5)(0, 0, ms, 0, 30000)
        if not self._k32.SetCommTimeouts(self.handle, self._ct.byref(timeouts)):
            raise OSError(self._ct.get_last_error(), "Zeitlimits für den COM-Port nicht setzbar")
        self._timeout_ms = ms

    def write(self, data):
        self._set_timeout(self._timeout_ms / 1000 if self._timeout_ms else 5)
        data = bytes(data)
        while data:
            done = self._wt.DWORD()
            buf = self._ct.create_string_buffer(data, len(data))
            if not self._k32.WriteFile(self.handle, buf, len(data), self._ct.byref(done), None):
                raise OSError(self._ct.get_last_error(), "Senden an den Drucker fehlgeschlagen")
            if not done.value:
                raise OSError(0, "Drucker nimmt keine Daten an (Zeitüberschreitung)")
            data = data[done.value:]

    def read(self, size, timeout):
        buf, end = bytearray(), time.monotonic() + timeout
        while len(buf) < size:
            left = end - time.monotonic()
            if left <= 0:
                break
            self._set_timeout(left)
            chunk = self._ct.create_string_buffer(size - len(buf))
            done = self._wt.DWORD()
            if not self._k32.ReadFile(self.handle, chunk, size - len(buf), self._ct.byref(done), None):
                raise OSError(self._ct.get_last_error(), "Lesen vom Drucker fehlgeschlagen")
            buf.extend(chunk.raw[:done.value])
        return bytes(buf)

    def close(self):
        self._k32.CloseHandle(self.handle)


class _SerialPort:
    """pyserial, falls installiert (ersetzt die beiden obigen Varianten)."""

    def __init__(self, name):
        import serial
        self.port = serial.Serial(name, timeout=1, write_timeout=30)
        self.port.reset_input_buffer()

    def write(self, data):
        self.port.write(data)
        self.port.flush()

    def read(self, size, timeout):
        self.port.timeout = timeout
        return self.port.read(size)

    def close(self):
        self.port.close()


class _BluetoothSocket:
    """Direkte RFCOMM-Verbindung zur Bluetooth-Adresse (Windows und Linux, falls Python das kann)."""

    def __init__(self, address, channel=1):
        import socket
        if not hasattr(socket, "AF_BLUETOOTH"):
            raise PrinterError("Diese Python-Version kann keine Bluetooth-Verbindung aufbauen. "
                               "Bitte den COM-Port des gekoppelten Druckers angeben.")
        self.sock = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_STREAM, socket.BTPROTO_RFCOMM)
        self.sock.settimeout(15)
        self.sock.connect((address.replace("-", ":"), channel))

    def write(self, data):
        self.sock.settimeout(30)
        self.sock.sendall(data)

    def read(self, size, timeout):
        import socket
        buf, end = bytearray(), time.monotonic() + timeout
        while len(buf) < size:
            left = end - time.monotonic()
            if left <= 0:
                break
            self.sock.settimeout(left)
            try:
                chunk = self.sock.recv(size - len(buf))
            except socket.timeout:
                break
            if not chunk:
                break
            buf.extend(chunk)
        return bytes(buf)

    def close(self):
        self.sock.close()


def open_port(name):
    """„COM5“, „/dev/rfcomm0“ oder eine Bluetooth-Adresse -> Verbindung mit write/read/close."""
    name = (name or "").strip()
    if not name:
        raise PrinterError("Kein Anschluss angegeben")
    try:
        if BT_ADDRESS.match(name):
            return _BluetoothSocket(name)
        try:
            import serial  # noqa: F401
        except ImportError:
            serial = None
        if serial is not None:
            return _SerialPort(name)
        if sys.platform == "win32":
            return _WindowsPort(name)
        return _PosixPort(name)
    except PrinterError:
        raise
    except Exception as err:            # OSError, serial.SerialException …
        raise PrinterError(f"Verbindung zu {name} fehlgeschlagen: {err}") from err


def list_ports():
    """Vorhandene serielle Anschlüsse (Windows: aus der Registry; sonst rfcomm-Geräte)."""
    ports = []
    if sys.platform == "win32":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DEVICEMAP\SERIALCOMM") as key:
                i = 0
                while True:
                    try:
                        ports.append(str(winreg.EnumValue(key, i)[1]))
                    except OSError:
                        break
                    i += 1
        except (ImportError, OSError):
            pass
        ports.sort(key=lambda p: int(re.sub(r"\D", "", p) or 0))
    else:
        ports = sorted(f"/dev/{n}" for n in os.listdir("/dev") if n.startswith("rfcomm"))
    return ports


class Printer:
    """Eine geöffnete Verbindung zum PT-P300BT."""

    def __init__(self, port_name):
        self.port = open_port(port_name)

    def close(self):
        try:
            self.port.close()
        except OSError:
            pass

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.close()

    def status(self, attempts=4):
        """Fragt den Status ab; Bluetooth-Verbindungen antworten beim ersten Mal manchmal nicht."""
        for _attempt in range(attempts):
            self.port.write(cmd_invalidate() + cmd_reset() + cmd_status_request())
            data = self.port.read(STATUS_SIZE, 3)
            if len(data) == STATUS_SIZE:
                return Status(data)
        raise PrinterError("Der Drucker antwortet nicht (eingeschaltet und gekoppelt?)")

    def print_label(self, lines, margin=0, timeout=None, cancelled=lambda: False):
        """Druckt ein Label (Liste von Rasterzeilen) und wartet auf die Fertigmeldung."""
        status = self.status()
        if not status.ready():
            raise PrinterError("Drucker nicht bereit: " + status.describe())
        if not status.tape_width:
            raise PrinterError("Kein Band eingelegt")
        self.port.write(build_job(lines, status, margin))
        if timeout is None:
            timeout = 30 + (LEAD_MM + dots_to_mm(len(lines))) / SPEED_MM_S * 2
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if cancelled():
                return
            data = self.port.read(STATUS_SIZE, 1)
            if len(data) < STATUS_SIZE:
                continue
            reply = Status(data)
            if reply.error or reply.status_type == STATUS_ERROR:
                raise PrinterError("Druckerfehler: " + (", ".join(reply.errors()) or "unbekannt"))
            if reply.status_type == STATUS_OFF:
                raise PrinterError("Drucker hat sich ausgeschaltet")
            if reply.status_type == STATUS_DONE:
                return
        raise PrinterError("Keine Fertigmeldung vom Drucker (Zeitüberschreitung)")
