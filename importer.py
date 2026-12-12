"""Import von Audiodateien.

Tags liest das optionale Modul `mutagen` (Debian/Mint: sudo apt install python3-mutagen).
Ohne mutagen wird nur der Dateiname als Titel übernommen und nichts kopiert.

Aus jeder Datei entsteht ein Track mit Exemplaren. Zuordnung der Tags:
    Title, Artist, Album, Album Artist, Genre, Track, Compilation, Länge, Initial Key
        -> Titel, Artist, Album, Album-Interpret, Genre, Track-Nr., Compilation, Dauer, Tonart
    Composer      -> Format eines Exemplars (vinyl, cd, file, cassette)
    Sort Composer -> Format eines weiteren Exemplars (entfällt, wenn gleich dem Composer).
                     Lässt sich der Text keinem Format zuordnen, bekommt das erste Exemplar den
                     Status "Andere" und der Text kommt in dessen Notizen.
    Grouping      -> Label der Exemplare
    Comment       -> Katalognummer der Exemplare (erste Zeile)
    Date          -> Erscheinungsdatum der Exemplare
BPM wird nicht aus den Tags gelesen.

Optional werden die Dateien in eine Ordnerstruktur kopiert (und bei späteren Änderungen der
Felder in ORGANIZE_FIELDS dort neu einsortiert, siehe organize_tracks):
    Basis/Artist/Album/Track-Nr. - Titel.endung
    Basis/Compilations/Album/Track-Nr. - Titel.endung      (bei Compilations)
"Track-Nr. - " entfällt, wenn keine Track-Nr. gesetzt ist. Als Artist dient der Album-Interpret,
sonst der Artist.
"""
import datetime
import filecmp
import os
import shutil

from models import Copy, Track, normalize_genres
from autolists import normalize_date

# Schreibweisen in den Tags -> interner Schlüssel des Formats
FORMAT_ALIASES = {
    "vinyl": "vinyl", "lp": "vinyl", "schallplatte": "vinyl",
    "cd": "cd",
    "file": "file", "datei": "file",
    "cassette": "cassette", "kassette": "cassette", "tape": "cassette",
}

AUDIO_SUFFIXES = ("mp3", "flac", "ogg", "oga", "opus", "m4a", "aac", "wav", "aif", "aiff", "wma")

# Welche der gelesenen Werte zu allen Exemplaren und nicht zum Track gehören
COPY_KEYS = ("label", "catalog_number", "date_released")

COMPILATIONS_FOLDER = "Compilations"
TRACK_NUMBER_PADDING = 2       # "3" -> "03" im Dateinamen (nur bei reinen Zahlen); 0 = aus

# Änderungen an diesen Feldern eines Tracks verändern seinen Zielpfad
ORGANIZE_FIELDS = ("title", "artist", "album", "album_artist", "compilation", "number")

_id3_keys_registered = False


def format_from_tag(text):
    """Tag-Text -> Schlüssel eines Formats, oder "" wenn nicht erkannt."""
    return FORMAT_ALIASES.get(text.strip().casefold(), "")


def _register_id3_keys():
    """EasyID3 kennt "grouping" (TIT1), "comment" (COMM) und "initialkey" (TKEY) nicht von sich aus."""
    global _id3_keys_registered
    if _id3_keys_registered:
        return
    from mutagen.easyid3 import EasyID3
    EasyID3.RegisterTextKey("grouping", "TIT1")
    EasyID3.RegisterTextKey("initialkey", "TKEY")
    EasyID3.RegisterKey(
        "comment", lambda id3, key: [t for frame in id3.getall("COMM") for t in frame.text])
    _id3_keys_registered = True


def read_tags(path):
    """Gibt (Eigenschaften als dict, mutagen_vorhanden) zurück.

    Schlüssel von Exemplar-Werten stehen in COPY_KEYS, "formats" ist die Liste der Formate der
    Exemplare, "first_copy" (dict) enthält Abweichungen nur für das erste Exemplar. Alle anderen
    Schlüssel gehören zum Track.
    """
    props = {"title": os.path.splitext(os.path.basename(path))[0]}
    try:
        import mutagen
    except ImportError:
        return props, False

    try:
        _register_id3_keys()
        audio = mutagen.File(path, easy=True)
    except Exception:            # defekte oder nicht lesbare Datei: nur den Dateinamen nehmen
        return props, True
    if audio is None:
        return props, True

    def values(key):
        raw = audio.get(key)
        return [str(v).strip() for v in raw if str(v).strip()] if raw else []

    def first(key):
        found = values(key)
        return found[0] if found else ""

    for prop, key in (("title", "title"), ("artist", "artist"), ("album", "album"),
                      ("album_artist", "albumartist"), ("musical_key", "initialkey")):
        text = first(key)
        if text:
            props[prop] = text

    genre = normalize_genres("; ".join(values("genre")))   # mehrere Werte oder Semikolon-Liste
    if genre:
        props["genre"] = genre

    number = first("tracknumber").split("/")[0].strip()    # "3/12" -> "3", auch "A2"
    if number:
        props["number"] = number

    if first("compilation").casefold() in ("1", "true", "yes", "ja"):
        props["compilation"] = True

    length = getattr(getattr(audio, "info", None), "length", 0)
    if length:
        props["duration"] = int(round(length))

    # --- Exemplare ---
    label = first("grouping")
    if label:
        props["label"] = label

    lines = first("comment").splitlines()          # Kommentar: nur die erste Zeile
    if lines and lines[0].strip():
        props["catalog_number"] = lines[0].strip()

    released = normalize_date(first("date")[:10])  # "1969", "1969-09" oder "1969-09-26"
    if released:
        props["date_released"] = released

    formats = []
    composer_format = format_from_tag(first("composer"))
    if composer_format:
        formats.append(composer_format)
    sort_composer = first("composersort")
    sort_format = format_from_tag(sort_composer)
    if sort_format:
        if sort_format not in formats:
            formats.append(sort_format)
    elif sort_composer:                            # nicht zuordenbar: erstes Exemplar "Andere"
        props["first_copy"] = {"status": "other", "note": sort_composer}
    if formats:
        props["formats"] = formats
    return props, True


# ---------- Dateien sammeln ----------
def _is_audio(name):
    return os.path.splitext(name)[1].lstrip(".").lower() in AUDIO_SUFFIXES


def collect_audio_files(paths):
    """Dateien und Ordner (rekursiv) -> Liste der enthaltenen Audiodateien in fester Reihenfolge."""
    found = []
    for path in paths:
        if os.path.isdir(path):
            for folder, dirs, files in os.walk(path):
                dirs.sort()
                found.extend(os.path.join(folder, name) for name in sorted(files) if _is_audio(name))
        elif _is_audio(path):
            found.append(path)
    return found


# ---------- Kopieren in die Ordnerstruktur ----------
def sanitize(name, fallback):
    """Dateisystemtauglicher Name: kein "/" und keine Steuerzeichen, keine Punkte/Leerzeichen am Rand."""
    cleaned = "".join("_" if ch == "/" or ord(ch) < 32 else ch for ch in (name or ""))
    return cleaned.strip(" .")[:120] or fallback


def destination_path(base, track, suffix, fallback_title):
    """Zielpfad nach Basis/Artist/Album/Track-Nr. - Titel.endung (bzw. Compilations/…)."""
    if track.compilation:
        top = COMPILATIONS_FOLDER
    else:
        top = sanitize(track.album_artist or track.artist, "Unbekannter Artist")
    album = sanitize(track.album, "Unbekanntes Album")
    title = sanitize(track.title, fallback_title)
    number = track.number.strip()
    if number and TRACK_NUMBER_PADDING and number.isdigit():
        number = number.zfill(TRACK_NUMBER_PADDING)
    name = f"{sanitize(number, '')} - {title}" if number else title
    return os.path.join(base, top, album, name + suffix)


def _inside(path, folder):
    try:
        return os.path.commonpath([os.path.abspath(path), os.path.abspath(folder)]) \
            == os.path.abspath(folder)
    except ValueError:
        return False


def copy_into_library(src, track, base):
    """Kopiert src in die Ordnerstruktur unter base und gibt den Zielpfad zurück.

    Liegt die Datei schon unter base, bleibt sie, wo sie ist. Gibt es am Ziel bereits eine
    identische Datei, wird sie verwendet, eine abweichende Datei mit gleichem Namen bleibt
    erhalten ("… (2).endung"). Eine cover.png neben der Quelle wird mitgenommen.
    Wirft OSError, wenn das Kopieren scheitert.
    """
    if _inside(src, base):
        return src
    stem = os.path.splitext(os.path.basename(src))[0]
    dest = destination_path(base, track, os.path.splitext(src)[1].lower(), stem)
    os.makedirs(os.path.dirname(dest), exist_ok=True)

    candidate, n = dest, 2
    while os.path.exists(candidate):
        if filecmp.cmp(src, candidate, shallow=False):
            return candidate
        root, ext = os.path.splitext(dest)
        candidate = f"{root} ({n}){ext}"
        n += 1
    shutil.copy2(src, candidate)

    src_cover = os.path.join(os.path.dirname(src), "cover.png")
    dest_cover = os.path.join(os.path.dirname(candidate), "cover.png")
    if os.path.isfile(src_cover) and not os.path.exists(dest_cover):
        shutil.copy2(src_cover, dest_cover)
    return candidate


def _prune(folder, base, new_folder):
    """Räumt den alten Ordner auf: ein nur noch übrig gebliebenes cover.png, das am neuen Ort
    identisch vorliegt, wird gelöscht; leere Ordner werden bis hinauf zur Basis entfernt.
    Es werden nie andere Dateien gelöscht."""
    folder = os.path.abspath(folder)
    base = os.path.abspath(base)
    cover = os.path.join(folder, "cover.png")
    new_cover = os.path.join(new_folder, "cover.png")
    try:
        if (os.listdir(folder) == ["cover.png"] and os.path.isfile(new_cover)
                and filecmp.cmp(cover, new_cover, shallow=False)):
            os.remove(cover)
        while folder != base and _inside(folder, base):
            os.rmdir(folder)                      # nur leere Ordner; sonst OSError -> Ende
            folder = os.path.dirname(folder)
    except OSError:
        pass


def organize_track(track, base):
    """Verschiebt die Datei des Tracks an den Zielpfad, der zu seinen Daten passt.

    Nur Dateien unter `base` werden angefasst. Gibt den (neuen) Pfad zurück; der Track selbst
    wird nicht verändert. Bei Namensgleichheit mit einer anderen Datei kommt " (2)" an den Namen.
    Eine cover.png wird mitkopiert und der alte Ordner aufgeräumt. Wirft OSError.
    """
    src = track.path
    stem = os.path.splitext(os.path.basename(src))[0]
    dest = destination_path(base, track, os.path.splitext(src)[1].lower(), stem)

    candidate, n = dest, 2
    while os.path.exists(candidate) and os.path.abspath(candidate) != os.path.abspath(src):
        root, ext = os.path.splitext(dest)
        candidate = f"{root} ({n}){ext}"
        n += 1
    if os.path.abspath(candidate) == os.path.abspath(src):
        return src                                # liegt schon richtig

    os.makedirs(os.path.dirname(candidate), exist_ok=True)
    shutil.move(src, candidate)

    old_folder, new_folder = os.path.dirname(src), os.path.dirname(candidate)
    src_cover = os.path.join(old_folder, "cover.png")
    dest_cover = os.path.join(new_folder, "cover.png")
    if os.path.isfile(src_cover) and not os.path.exists(dest_cover):
        shutil.copy2(src_cover, dest_cover)
    _prune(old_folder, base, new_folder)
    return candidate


def organize_tracks(tracks, base):
    """Sortiert die Dateien der Tracks (soweit sie unter `base` liegen) neu ein und setzt
    track.path. Gibt (Anzahl verschoben, Anzahl außerhalb von base oder fehlend,
    Liste von Fehlermeldungen) zurück."""
    moved, outside, problems = 0, 0, []
    for track in tracks:
        if not track.path or not _inside(track.path, base) or not os.path.isfile(track.path):
            outside += 1
            continue
        try:
            new_path = organize_track(track, base)
        except OSError as err:
            problems.append(f"{os.path.basename(track.path)}: {err}")
            continue
        if new_path != track.path:
            track.path = new_path
            moved += 1
    return moved, outside, problems


# ---------- Import ----------
def import_paths(paths, library, default_format="file", library_folder=""):
    """Legt Tracks für die Dateien an (noch nicht in `library` eingetragen).

    `default_format` ist das Format des Exemplars, wenn weder Composer noch Sort Composer eines
    nennen. Ist `library_folder` gesetzt, werden die Dateien dorthin kopiert (nur wenn Tags
    gelesen werden konnten); der Track zeigt dann auf die Kopie, `origin` merkt sich die Quelle.
    Bereits bekannte Pfade (auch Ursprungspfade) werden nicht neu angelegt.

    Gibt (alle Tracks zu den Pfaden in Reihenfolge, davon neu angelegte, mutagen_vorhanden,
    Liste von Fehlermeldungen) zurück.
    """
    known = {}
    for t in library.values():
        for p in (t.path, t.origin):
            if p:
                known.setdefault(p, t)
    next_id = max(library, default=0) + 1
    today = datetime.date.today().isoformat()

    tracks, new, problems, have_tags = [], [], [], True
    for path in paths:
        if path in known:
            tracks.append(known[path])
            continue
        props, ok = read_tags(path)
        have_tags = have_tags and ok

        first_copy = props.pop("first_copy", {})
        formats = props.pop("formats", None) or [default_format]
        copy_props = {k: props.pop(k) for k in COPY_KEYS if k in props}
        copies = [Copy(format=fmt, **copy_props) for fmt in formats]
        for name, value in first_copy.items():
            setattr(copies[0], name, value)

        track = Track(next_id, path=path, date_added=today, copies=copies, **props)
        if library_folder and ok:
            try:
                dest = copy_into_library(path, track, library_folder)
            except OSError as err:
                problems.append(f"{os.path.basename(path)}: {err}")
            else:
                if dest != path:
                    track.origin = path
                    track.path = dest
        new.append(track)
        tracks.append(track)
        known[path] = track
        next_id += 1
    return tracks, new, have_tags, problems

def import_library(librarypath, library, default_format="file", library_folder=""):
    """ read paths of the tracks contained in the iTunes-Library.xml and import them """
    paths = [];
    tracks, new, have_tags, problems = import_paths(paths)
    """ read playlists from iTunes-Library and import them  """
    playlists = []
    return tracks, new, have_tags, playlists, problems
