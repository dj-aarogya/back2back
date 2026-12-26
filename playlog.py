"""Mitschrift für die Fehlersuche: B2B_TRACE=1 schreibt auf die Fehlerausgabe, wann und wodurch die
Wiedergabe startet oder anhält, dazu die Tasten der Decks und Fokuswechsel des Fensters."""
import os
import sys
import time

ON = bool(os.environ.get("B2B_TRACE"))


def note(text):
    if ON:
        print(time.strftime("[%H:%M:%S] ") + text, file=sys.stderr, flush=True)


def playback(player, mode):
    """Neuer Zustand eines Decks und der Weg dorthin (die Aufrufe, der äußerste zuerst)."""
    if not ON:
        return
    calls, frame = [], sys._getframe(2)
    while frame is not None and len(calls) < 8:
        calls.append(f"{os.path.basename(frame.f_code.co_filename)}:{frame.f_lineno} {frame.f_code.co_name}")
        frame = frame.f_back
    note(f"Deck {getattr(player, 'log_name', '?')}: {mode} durch " + " > ".join(reversed(calls)))
