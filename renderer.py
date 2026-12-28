"""Auf alter Intel-Grafik ohne Grafiktreiber zeichnen (nur Linux, vor dem Laden von GTK).

GTK 4 zeichnet Fenster über OpenGL. Auf einer Intel HD 4000 (Ubuntu 24.04, GTK 4.14, Mesa 25.2) stürzte dabei
der Treiber ab, meist nach dem Bearbeiten von Tracks. Diese Chips (bis etwa 2014) teilen sich einen eigenen
Treiber in Mesa („crocus“). Dort zeichnet GTK deshalb mit cairo auf dem Prozessor, das reicht für die Decks aus.
Wer GSK_RENDERER selbst setzt (z. B. GSK_RENDERER=ngl), behält seine Wahl."""
import glob
import os
import sys

INTEL = 0x8086
_OLD = {0x2972, 0x2982, 0x2992, 0x29a2, 0x2a02, 0x2a12, 0x2a42, 0x2e02, 0x2e12, 0x2e22, 0x2e32, 0x2e42, 0x2e92,
        0x0042, 0x0046,                                                         # erste Core-Generation
        0x0102, 0x0106, 0x010a, 0x0112, 0x0116, 0x0122, 0x0126,                 # HD 2000, 3000
        0x0152, 0x0156, 0x015a, 0x0162, 0x0166, 0x016a,                         # HD 2500, 4000
        0x0155, 0x0157, 0x0f30, 0x0f31, 0x0f32, 0x0f33}                         # Bay Trail


def is_old_intel(vendor, device):
    if vendor != INTEL:
        return False
    haswell = device >> 8 in (0x04, 0x0a, 0x0c, 0x0d) and (device >> 4) & 15 <= 2 and device & 15 in (2, 6, 10, 11, 14)
    return device in _OLD or haswell                                            # Haswell: HD 4200 bis 5200


def _cards(root):
    for folder in glob.glob(os.path.join(root, "card[0-9]*", "device")):
        try:
            with open(os.path.join(folder, "vendor"), encoding="ascii") as vendor, \
                    open(os.path.join(folder, "device"), encoding="ascii") as device:
                yield int(vendor.read(), 16), int(device.read(), 16)
        except (OSError, ValueError):               # Anschlüsse (card0-HDMI-A-1) und andere ohne Kennung
            continue


def choose(environ=os.environ, root="/sys/class/drm", platform=sys.platform):
    """Setzt GSK_RENDERER=cairo, wenn alte Intel-Grafik steckt und nichts gewählt ist. True, wenn gesetzt."""
    if platform != "linux" or environ.get("GSK_RENDERER") or not any(is_old_intel(*card) for card in _cards(root)):
        return False
    environ["GSK_RENDERER"] = "cairo"
    return True
