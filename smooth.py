"""Schwere Arbeit, ohne den Ton zu unterbrechen (ohne GTK).

Jedes Stück Ton eines Decks läuft durch Python-Funktionen (audioengine: Schleifen, Tempo, Positionen).
Python lässt immer nur einen Thread rechnen (GIL). Reine Python-Schleifen geben den anderen alle paar
Millisekunden Gelegenheit, einzelne Aufrufe von C-Code aber nicht: json.dumps der ganzen Mediathek,
ET.parse einer großen Datei oder ein voller Durchgang der Speicherbereinigung halten alles an, bis
sie fertig sind, auch aus einem Hintergrund-Thread. Dauert das länger als der Spielraum am Mixer
(audioengine.LATENCY_MODES), setzt der Ton aus.

Deshalb hier dieselben Arbeiten in kleinen Stücken. Neue große Aufrufe dieser Art bitte ebenso.
"""
import gc
import json
import os
import sys
import threading
import time
import traceback
import xml.etree.ElementTree as ET

SWITCH = 0.0005                  # s: so lange darf ein Thread rechnen, wenn ein anderer wartet (Standard 5 ms)
XML_CHUNK = 2048                # Bytes je Aufruf des Parsers
FULL_AFTER = 5                   # volle Bereinigung nach so vielen kleineren, wenn nichts spielt …
FULL_ALWAYS = 500                # … und spätestens dann auch, wenn etwas spielt
WATCH_ENV = "BACK2BACK_STALLS"   # gesetzt: Halte über WATCH_MS auf stderr melden (Fehlersuche bei Aussetzern)
WATCH_MS = 40


def setup():
    """Beim Programmstart, bevor etwas spielt und nachdem die Mediathek geladen ist: Was jetzt da ist, bleibt;
    die Speicherbereinigung sieht es nicht mehr durch. Volle Durchgänge macht nur noch tidy()."""
    sys.setswitchinterval(SWITCH)
    gc.collect()
    gc.freeze()
    first, second, _third = gc.get_threshold()
    gc.set_threshold(first, second, 1_000_000)
    if os.environ.get(WATCH_ENV):
        threading.Thread(target=_watch, daemon=True).start()


def _watch():
    """Meldet, wenn dieser Thread nicht rechtzeitig wieder an die Reihe kommt – dann warten auch die
    Python-Funktionen der Decks –, und wo der Hauptthread gerade steht."""
    main = threading.main_thread().ident
    print(f"Melde Halte über {WATCH_MS} ms", file=sys.stderr, flush=True)
    while True:
        before = time.perf_counter()
        time.sleep(0.005)
        late = (time.perf_counter() - before) * 1000 - 5
        if late > WATCH_MS:
            frames = traceback.extract_stack(sys._current_frames().get(main), limit=4)
            where = " < ".join(f"{os.path.basename(f.filename)}:{f.lineno} {f.name}" for f in reversed(frames))
            print(f"{time.strftime('%H:%M:%S')} Halt {late:.0f} ms, Hauptthread: {where}", file=sys.stderr, flush=True)


def tidy(playing):
    """Regelmäßig aufrufen: volle Speicherbereinigung, möglichst nur, wenn kein Deck läuft."""
    if gc.get_count()[2] >= (FULL_ALWAYS if playing else FULL_AFTER):
        gc.collect()


def parse_xml(path):
    """Wie ET.parse(path), in kleinen Stücken gelesen."""
    parser = ET.XMLParser()
    with open(path, "rb") as fh:
        while chunk := fh.read(XML_CHUNK):
            parser.feed(chunk)
    return ET.ElementTree(parser.close())


def load_json(fh):
    """Wie json.load(fh); die Python-Funktion je Objekt lässt andere Threads dazwischen."""
    return json.loads(fh.read(), object_hook=lambda data: data)


def dump_json(data):
    """Wie json.dumps(data, ensure_ascii=False) für ein dict, dessen Listen Eintrag für Eintrag."""
    encode = json.JSONEncoder(ensure_ascii=False).encode

    def part(value):
        if isinstance(value, list) and value:
            return "[" + ", ".join([encode(item) for item in value]) + "]"
        return encode(value)
    return "{" + ", ".join([f"{encode(key)}: {part(value)}" for key, value in data.items()]) + "}"
