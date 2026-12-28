"""Import-Ordner: ein Ordner, dessen Unterordner bestimmen, was aus neuen Dateien wird (ohne GTK).

Regeln (Name des Unterordners direkt im Import-Ordner; Groß- und Kleinschreibung egal):
    Beatport, Bandcamp, Tidal   Kauf bei diesem Händler (siehe purchases.py)
    Vinyl, CD, Tape …           Aufnahme von diesem Tonträger (siehe recordings.py)
    andere, und Dateien direkt im Import-Ordner: File ohne Händler
In den Einstellungen lässt sich je Unterordner etwas anderes festlegen (RULES_SETTING), auch „nicht übernehmen“.
Zusätzlich gelten die einzelnen Ordner früherer Fassungen weiter (je Shop einer und einer für Vinyl-Aufnahmen).

Eine Regel ist "file", "vinyl", "cd", "cassette", "ignore" oder "shop:Name".

Auf Wunsch (CLEANUP_SETTING) kommen Dateien nach dem Import in den Papierkorb, aber nur, wenn im Basis-Pfad
eine Bytes für Bytes gleiche Kopie liegt. Endgültig gelöscht wird hier nie.
"""
import filecmp
import os
import subprocess
import sys
import zipfile

import purchases
import recordings
from importer import _inside, collect_audio_files

SETTING = "import_folder"
RULES_SETTING = "import_rules"                  # {Name in Kleinbuchstaben: Regel}, nur Abweichungen
CLEANUP_SETTING = "import_cleanup"
RECORDED = ("vinyl", "cd", "cassette")
KINDS = (("file", "File ohne Händler"), ("shop", "File vom Händler:"), ("vinyl", "Vinyl-Aufnahme"),
         ("cd", "CD-Aufnahme"), ("cassette", "Tape-Aufnahme"), ("ignore", "nicht übernehmen"))
_SHOP = "shop:"
_KNOWN = {**{key: _SHOP + name for key, name in purchases.SHOPS},
          "vinyl": "vinyl", "cd": "cd", "cds": "cd", "tape": "cassette", "tapes": "cassette",
          "kassette": "cassette", "kassetten": "cassette"}


# ---------- Regeln ----------
def fold(name):
    return name.strip().casefold()


def default_rule(name):
    return _KNOWN.get(fold(name), "file")


def is_known(name, rules):
    """Der Name des Unterordners sagt etwas aus (von selbst oder in den Einstellungen festgelegt)."""
    return fold(name) in _KNOWN or fold(name) in rules


def rules_from(settings):
    raw = settings.get(RULES_SETTING)
    return {k: r for k, r in raw.items() if isinstance(k, str) and isinstance(r, str)} if isinstance(raw, dict) else {}


def rule_of(name, rules):
    rule = rules.get(fold(name), default_rule(name))
    return rule if split(rule)[0] in dict(KINDS) else "file"


def split(rule):
    """Regel -> (Art aus KINDS, Händler)."""
    return ("shop", rule[len(_SHOP):].strip()) if rule.startswith(_SHOP) else (rule, "")


def join(kind, shop=""):
    if kind != "shop":
        return kind
    return _SHOP + shop.strip() if shop.strip() else "file"


def label(rule):
    kind, shop = split(rule)
    return shop if kind == "shop" else dict(KINDS)[kind]


def subfolders(folder):
    """Namen der sichtbaren Unterordner des Import-Ordners."""
    try:
        with os.scandir(folder) as entries:
            return sorted((e.name for e in entries if e.is_dir() and not e.name.startswith(".")), key=str.casefold)
    except OSError:
        return []


# ---------- Suchen ----------
def _folder(value):
    if not isinstance(value, str) or not value.strip():
        return ""
    path = os.path.expanduser(value.strip())
    return path if os.path.isdir(path) else ""


def main_folder(settings):
    return _folder(settings.get(SETTING))


def sources(settings):
    """[(Ordner, Regel)] der eingestellten und vorhandenen Ordner: tiefer liegende zuerst, denn ihre Regel
    geht vor. Unterordner mit Regel „ignore“ sind dabei."""
    found = {}
    folder = main_folder(settings)
    if folder:
        rules = rules_from(settings)
        found[folder] = "file"
        for name in subfolders(folder):
            found[os.path.join(folder, name)] = rule_of(name, rules)
    shops = settings.get(purchases.SETTING)
    for key, name in purchases.SHOPS:
        path = _folder(shops.get(key)) if isinstance(shops, dict) else ""
        if path:
            found[os.path.normpath(path)] = _SHOP + name
    path = _folder(settings.get(recordings.SETTING))
    if path:
        found[os.path.normpath(path)] = "vinyl"
    return sorted(found.items(), key=lambda item: -len(os.path.abspath(item[0])))


def _claim(places, paths_in):
    """[(Regel, Pfad)]: Jeder Pfad gehört zum tiefsten Ordner, der ihn enthält."""
    ignored, seen, out = [], set(), []
    for folder, rule in places:
        if rule == "ignore":
            ignored.append(folder)
            continue
        for path in paths_in(folder):
            if path not in seen and not any(_inside(path, i) for i in ignored):
                seen.add(path)
                out.append((rule, path))
    return out


def _zips(folder):
    for current, dirs, names in os.walk(folder):
        dirs[:] = sorted(d for d in dirs if not d.startswith("."))
        yield from (os.path.join(current, n) for n in sorted(names)
                    if n.lower().endswith(".zip") and not n.startswith("."))


def find_new(places, seen, base=""):
    """Neue Audiodateien und noch nicht entpackte ZIPs: ([(Regel, Pfad)], [(Regel, Pfad)]). Käufe stehen vor
    Aufnahmen. Der Basis-Pfad zählt nicht mit, wenn er in einem der Ordner liegt."""
    skip = bool(base) and any(_inside(base, folder) and not _inside(folder, base) for folder, _rule in places)

    def fresh(paths_in):
        return _claim(places, lambda folder: [p for p in paths_in(folder)
                                              if p not in seen and not (skip and _inside(p, base))])
    files = fresh(lambda folder: collect_audio_files([folder]))
    return sorted(files, key=lambda item: item[0] in RECORDED), fresh(_zips)


def counts(files):
    """[(Beschriftung, Anzahl)] in der Reihenfolge der Dateien."""
    out = {}
    for rule, _path in files:
        out[label(rule)] = out.get(label(rule), 0) + 1
    return list(out.items())


def unknown_names(files, settings):
    """Unterordner mit neuen Dateien, deren Name nichts aussagt."""
    folder, rules = main_folder(settings), rules_from(settings)
    out = []
    for rule, path in files:
        if folder and rule == "file" and _inside(path, folder):
            first, *rest = os.path.relpath(path, folder).split(os.sep)
            if rest and not is_known(first, rules) and first not in out:
                out.append(first)
    return out


# ---------- Merkliste ----------
def load_seen(folder):
    """Schon behandelte Dateien; beim ersten Mal aus den beiden Listen früherer Fassungen."""
    path = seen_file(folder)
    if os.path.exists(path):
        return purchases.load_seen(path)
    return purchases.load_seen(os.path.join(folder, "kaeufe.json")) | \
        purchases.load_seen(os.path.join(folder, "vinyl-aufnahmen.json"))


def seen_file(folder):
    return os.path.join(folder, "import-ordner.json")


# ---------- Aufräumen ----------
_MAC_TRASH = """ObjC.import('Foundation');
function run(argv) {
    return $.NSFileManager.defaultManager.trashItemAtURLResultingItemURLError(
        $.NSURL.fileURLWithPath(argv[0]), null, null) ? 'ok' : 'nein';
}"""


def _can_recycle(path):
    """Windows löscht auf Netzlaufwerken und vielen USB-Sticks endgültig statt in den Papierkorb."""
    if sys.platform != "win32":
        return True
    import ctypes
    drive = os.path.splitdrive(os.path.abspath(path))[0]
    return ctypes.windll.kernel32.GetDriveTypeW(drive + "\\") == 3             # DRIVE_FIXED


def to_trash(path):
    """Legt Datei oder Ordner in den Papierkorb. Wirft OSError, wenn das nicht geht; gelöscht wird nie."""
    if sys.platform == "darwin":                # Gio kennt den Papierkorb des Finders nicht
        done = subprocess.run(["/usr/bin/osascript", "-l", "JavaScript", "-e", _MAC_TRASH, os.path.abspath(path)],
                              capture_output=True, text=True, timeout=60)
        if done.stdout.strip() != "ok":
            raise OSError("kein Papierkorb")
        return
    from gi.repository import Gio, GLib
    if not _can_recycle(path):
        raise OSError("Laufwerk ohne Papierkorb")
    try:
        Gio.File.new_for_path(path).trash(None)
    except GLib.Error as err:
        raise OSError(err.message) from err


def _zip_is_done(path, trashed):
    """Der Ordner eines entpackten ZIP, wenn von dessen Audiodateien keine mehr übrig ist und gerade
    mindestens eine weggelegt wurde, sonst None. Dazu die Namen aller Dateien im ZIP."""
    target = os.path.splitext(path)[0]
    try:
        with zipfile.ZipFile(path) as archive:
            names = [os.path.normpath(os.path.join(target, m.filename)) for m in archive.infolist() if not m.is_dir()]
    except (OSError, zipfile.BadZipFile):
        return None, []
    audio = [n for n in names if collect_audio_files([n])]
    if any(os.path.exists(n) for n in audio) or not any(n in trashed for n in audio):
        return None, []
    return target, names


def clean_up(pairs, places, trash=to_trash):
    """Legt übernommene Dateien in den Papierkorb. pairs: [(Quelle, Kopie im Basis-Pfad)].

    Danach folgen ZIPs, aus denen alles übernommen ist, samt ihrem entpackten Ordner, wenn darin nur noch
    Bilder aus dem ZIP liegen. Leere Ordner verschwinden, die Ordner für Shops und Tonträger bleiben.
    Gibt (weggelegte Pfade, Meldungen) zurück."""
    gone, problems = [], []

    def put(path):
        try:
            trash(path)
        except (OSError, subprocess.SubprocessError) as err:
            problems.append(f"{os.path.basename(path)}: {err}")
            return False
        gone.append(path)
        return True

    for source, copy in pairs:
        try:
            same = not os.path.samefile(source, copy) and filecmp.cmp(source, copy, shallow=False)
        except OSError as err:
            problems.append(f"{os.path.basename(source)}: {err}")
            continue
        if same:
            put(source)
        else:
            problems.append(f"{os.path.basename(source)}: Die Kopie ist nicht gleich.")
    trashed = {os.path.normpath(p) for p in gone}
    folders = {os.path.dirname(p) for p in gone}
    if trashed:
        for _rule, path in _claim(places, _zips):
            target, names = _zip_is_done(path, trashed)
            if target is None or not put(path):
                continue
            left = [os.path.join(d, n) for d, _dirs, files in os.walk(target) for n in files]
            if left and all(os.path.normpath(p) in names for p in left):
                put(target)
    limit = {os.path.abspath(folder) for folder, _rule in places}
    roots = {os.path.abspath(folder) for folder, rule in places     # bleiben, auch wenn sie leer sind
             if rule != "file" or is_known(os.path.basename(folder), {})
             or os.path.dirname(os.path.abspath(folder)) not in limit}
    for folder in folders:
        folder = os.path.abspath(folder)
        try:
            while folder not in roots and any(folder == r or _inside(folder, r) for r in limit):
                os.rmdir(folder)                                # nur leere Ordner; sonst OSError -> Ende
                folder = os.path.dirname(folder)
        except OSError:
            pass
    return gone, problems
