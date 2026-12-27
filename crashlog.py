"""Mitschrift bei einem Absturz („segmentation fault“): Python schreibt dann noch auf, was jeder Thread
gerade tat, in die Datei absturz.txt neben der Mediathek. Bleibt sie von einem Absturz übrig, heißt sie
nach dem nächsten Start absturz-alt.txt."""
import faulthandler
import os
import platform
import sys
import time

NAME, OLD_NAME = "absturz.txt", "absturz-alt.txt"
_file = None                    # muss offen bleiben


def start(folder, info=""):
    """Ab jetzt mitschreiben; Rückgabe: Pfad der Mitschrift, falls das Programm zuletzt abgestürzt ist."""
    global _file
    path, old = os.path.join(folder, NAME), os.path.join(folder, OLD_NAME)
    found = None
    try:
        os.makedirs(folder, exist_ok=True)
        if os.path.exists(path):
            with open(path, encoding="utf-8", errors="replace") as file:
                crashed = "Fatal Python error" in file.read() or None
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
