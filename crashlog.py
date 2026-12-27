"""Mitschrift bei einem Absturz („segmentation fault“) und wenn die Oberfläche hängt: Python schreibt dann noch auf, was jeder Thread
gerade tat, in die Datei absturz.txt neben der Mediathek. Steht nach dem Ende etwas darin,
heißt sie nach dem nächsten Start absturz-alt.txt."""
import faulthandler
import os
import platform
import sys
import time

NAME, OLD_NAME = "absturz.txt", "absturz-alt.txt"
HANG = 8.0                      # s ohne alive(): dann gilt die Oberfläche als hängen geblieben
MARKS = ("Fatal Python error", "Timeout (")      # so beginnt faulthandler bei Absturz und Hänger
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
