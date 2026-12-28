"""Mitschrift bei einem Absturz („segmentation fault“) und wenn die Oberfläche hängt: Python schreibt dann noch auf, was jeder Thread
gerade tat, in die Datei absturz.txt neben der Mediathek. Steht nach dem Ende etwas darin,
heißt sie nach dem nächsten Start absturz-alt.txt."""
import ctypes
import faulthandler
import os
import platform
import shutil
import subprocess
import sys
import threading
import time

NAME, OLD_NAME = "absturz.txt", "absturz-alt.txt"
HANG = 8.0                      # s ohne alive(): dann gilt die Oberfläche als hängen geblieben
MARKS = ("Fatal Python error", "Timeout (")      # so beginnt faulthandler bei Absturz und Hänger
NATIVE_AFTER = 20.0             # s: dann hält gdb (falls installiert, nur Linux) auch die Stelle in GTK fest
_last = [0.0]                   # letzter Aufruf von alive()
_file = None                    # muss offen bleiben


def start(folder, info=""):
    """Ab jetzt mitschreiben; Rückgabe: Pfad der Mitschrift, falls das Programm zuletzt abgestürzt ist oder hing."""
    global _file
    path, old = os.path.join(folder, NAME), os.path.join(folder, OLD_NAME)
    found = None
    try:
        os.makedirs(folder, exist_ok=True)
        if os.path.exists(path):
            with open(path, encoding="utf-8", errors="replace") as file:
                text = file.read()
                crashed = any(mark in text for mark in MARKS)
            if crashed:
                os.replace(path, old)
                found = old
        _file = open(path, "w", encoding="utf-8")
        _file.write(f"Gestartet {time.strftime('%Y-%m-%d %H:%M:%S')} · Python {platform.python_version()} · "
                    f"{platform.system()} {platform.release()}{' · ' + info if info else ''}\n")
        _file.flush()
        faulthandler.enable(_file, all_threads=True)
    except (OSError, ValueError, RuntimeError) as err:
        print("Keine Absturz-Mitschrift:", err, file=sys.stderr)
    return found


def alive():
    """Regelmäßig aus der Hauptschleife aufrufen. Bleibt der nächste Aufruf HANG Sekunden aus, schreibt ein
    Thread ohne Python auf, wo alle anderen gerade stehen, und das alle HANG Sekunden: So ist zu sehen, ob es
    an einer Stelle wartet oder im Kreis läuft."""
    if _file is not None:
        faulthandler.dump_traceback_later(HANG, repeat=True, file=_file)
        first, _last[0] = not _last[0], time.monotonic()
        if first and sys.platform == "linux":
            threading.Thread(target=_watch, daemon=True).start()


def _watch():
    """Wartet im Hintergrund auf einen Hänger; je Programmlauf eine Aufnahme mit gdb."""
    while time.monotonic() - _last[0] < NATIVE_AFTER:
        time.sleep(min(2.0, NATIVE_AFTER / 4))
    try:
        native_trace()
    except (OSError, subprocess.SubprocessError) as err:
        print("Keine Aufnahme mit gdb:", err, file=sys.stderr, flush=True)


def native_trace():
    """Aufrufe in C (GTK, Treiber) aller Threads in die Mitschrift. Das Programm steht dabei kurz still."""
    gdb = shutil.which("gdb")
    if gdb is None:
        _file.write("gdb ist nicht installiert, daher ohne die Stelle in GTK (sudo apt install gdb)\n")
        _file.flush()
        return
    commands = ["set debuginfod enabled off", "set pagination off", "thread apply 1 bt 60", "thread apply all bt 25",
                "info sharedlibrary"]
    # Die Shell wartet, bis der Kindprozess dieses Programm untersuchen darf (Ubuntu erlaubt es sonst nicht)
    child = subprocess.Popen(["sh", "-c", 'read _go; exec "$@"', "sh", gdb, "-nx", "-batch", "-p", str(os.getpid()),
                              *(part for command in commands for part in ("-ex", command))],
                             stdin=subprocess.PIPE, stdout=_file, stderr=subprocess.STDOUT)
    allow = ctypes.CDLL(None).prctl
    allow(0x59616d61, ctypes.c_ulong(child.pid), 0, 0, 0)       # PR_SET_PTRACER
    try:
        child.stdin.write(b"\n")
        child.stdin.close()
        child.wait(90)
    finally:
        if child.poll() is None:
            child.kill()
        allow(0x59616d61, ctypes.c_ulong(0), 0, 0, 0)
