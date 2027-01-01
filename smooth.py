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
JSON_CHUNK, JSON_ITEMS = 32768, 400  # Zeichen je Schreibaufruf; so viele Werte höchstens auf einmal in Text wandeln
FULL_AFTER = 5                   # volle Bereinigung nach so vielen kleineren, wenn nichts spielt …
FULL_ALWAYS = 500                # … und spätestens dann auch, wenn etwas spielt
WATCH_ENV = "BACK2BACK_STALLS"   # gesetzt: Halte über WATCH_MS auf stderr melden (Fehlersuche bei Aussetzern)
WATCH_MS = 40


_SIMPLE = frozenset((int, float, str, bool, type(None)))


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


def write_json(file, data, pause=lambda: None):
    """Wie json.dump(data, file, ensure_ascii=False) für ein dict, in Stücken von etwa JSON_CHUNK Zeichen. file:
    binär geöffnet. Der Text einer großen Mediathek am Stück (zig MB zusammensetzen, umwandeln, freigeben) hielt
    sonst alles an, auf älteren Rechnern um 0,1 s – der Ton setzte aus.

    pause: wird nach jedem Stück gerufen (im Hintergrund: kurz schlafen, damit die Oberfläche Vortritt hat).

    Auch data selbst gibt es Stück für Stück frei: Das dict und die Listen direkt darin sind danach leer. Was
    tiefer liegt, bleibt unberührt, es kann noch zur laufenden Mediathek gehören (z. B. die Tags eines Tracks)."""
    encode = json.JSONEncoder(ensure_ascii=False).encode
    parts, size = [], 0

    def top():
        start = "{"
        for key in list(data):
            yield f"{start}{encode(key)}: "
            start = ", "
            value = data.pop(key)
            if isinstance(value, list) and value:
                value.reverse()                             # von hinten wegnehmen kostet nichts
                comma = "["
                while value:
                    yield comma
                    comma = ", "
                    yield from _json_parts(value.pop(), encode)
                yield "]"
            else:
                yield from _json_parts(value, encode)
        yield "{}" if start == "{" else "}"

    for part in top():
        parts.append(part)
        size += len(part)
        if size >= JSON_CHUNK:
            file.write("".join(parts).encode("utf-8"))
            parts, size = [], 0
            pause()
    file.write("".join(parts).encode("utf-8"))


def _json_parts(value, encode):
    """Text eines Werts in Teilen, ohne ihn zu ändern. Kleines am Stück, das ist schneller."""
    if _count(value, JSON_ITEMS) <= JSON_ITEMS or (
            isinstance(value, dict) and not all(isinstance(key, str) for key in value)):
        yield encode(value)
        return
    if isinstance(value, dict):
        for i, (key, item) in enumerate(value.items()):
            yield f"{', ' if i else '{'}{encode(key)}: "
            yield from _json_parts(item, encode)
        yield "}"
        return
    if flat(value):                                         # Zahlen (Beats, Track-ids), Texte
        for i in range(0, len(value), JSON_ITEMS):
            yield ("," if i else "[") + encode(value[i:i + JSON_ITEMS])[1:-1]
        yield "]"
        return
    for i, item in enumerate(value):
        yield ", " if i else "["
        yield from _json_parts(item, encode)
    yield "]"


def flat(values):
    """Nur einfache Werte in der Liste (Zahlen, Texte …)? Schnell auch bei langen."""
    return _SIMPLE.issuperset(map(type, values))


def _count(value, limit):
    """Zahl der Werte darin, auch in tieferen Ebenen; hört auf, sobald es mehr als limit sind."""
    if not isinstance(value, (dict, list, tuple)):
        return 0
    count = len(value)
    for inner in value.values() if isinstance(value, dict) else value:
        if count > limit:
            break
        if isinstance(inner, (dict, list, tuple)):
            count += _count(inner, limit - count)
    return count
