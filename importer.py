"""Import von Audiodateien.

Tags liest das optionale Modul `mutagen` (Debian/Mint: sudo apt install python3-mutagen).
Ohne mutagen wird nur der Dateiname als Titel übernommen und nichts kopiert.

Aus jeder Datei entsteht ein Track mit Exemplaren. Zuordnung der Tags:
    Title, Artist, Album, Album Artist, Genre, Track, Compilation, Länge, Initial Key
        -> Titel, Artist, Album, Album-Interpret, Genre, Track-Nr., Compilation, Dauer, Tonart
    Comment       -> Kommentar; auf Wunsch die erste Zeile auch als Katalognummer (siehe tagrules)
    Label         -> Label des Exemplars (ID3 TPUB, FLAC/Ogg LABEL, ORGANIZATION oder PUBLISHER, m4a LABEL; dieselben
                     Tags liest Navidrome); fehlt es, auf Wunsch die Gruppierung (siehe tagrules)
    Katalognummer -> CATALOGNUMBER; fehlt sie, siehe Comment
    Date          -> Erscheinungsdatum des Exemplars und Jahr des Tracks
    Rating        -> Sternebewertung (0 bis 5), siehe rating_from_tag:
                     MP3: POPM-Frame (0–255, Skala wie Windows Media Player/MusicBee),
                     FLAC/Ogg/Opus: RATING (1–5 oder 0–100) bzw. FMPS_RATING (0.0–1.0)
BPM wird nicht aus den Tags gelesen. Die Farbmarkierung hat keinen verbreiteten Standard-Tag
(rekordbox speichert sie nur in seiner eigenen Datenbank bzw. im XML-Export) und wird daher
beim Import von Audiodateien nicht gesetzt.

Optional werden die Dateien in eine Ordnerstruktur kopiert (und bei späteren Änderungen der
Felder in ORGANIZE_FIELDS dort neu einsortiert, siehe organize_tracks):
    Basis/Artist/Album/Track-Nr. - Titel.endung
    Basis/Compilations/Album/Track-Nr. - Titel.endung      (bei Compilations)
"Track-Nr. - " entfällt, wenn keine Track-Nr. gesetzt ist; bei gesetzter Disc-Nr. heißt es
"Disc-Track - " (z. B. "2-05 - Titel"). Als Artist dient der Album-Interpret,
sonst der Artist.
"""
import base64
import datetime
import filecmp
import os
import shutil
import unicodedata
from collections import namedtuple

import artistnames
from models import (RATING_MAX, Copy, Track, normalize_genres, normalize_isrc, normalize_rating,
                    split_comment_tags)
import tagrules
from autolists import normalize_date

AUDIO_SUFFIXES = ("mp3", "flac", "ogg", "oga", "opus", "m4a", "aac", "wav", "aif", "aiff", "wma")

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
FRONT_COVER = 3                      # Bildtyp "Cover (vorne)" in ID3 und FLAC

# AIFF und WAV tragen reine ID3-Tags (ohne die "easy"-Schlüssel): Schlüssel -> ID3-Frame
_ID3_FRAMES = {"title": "TIT2", "artist": "TPE1", "album": "TALB", "albumartist": "TPE2",
               "tracknumber": "TRCK", "grouping": "TIT1", "compilation": "TCMP", "initialkey": "TKEY",
               "discnumber": "TPOS", "isrc": "TSRC", "organization": "TPUB"}
# Label: „organization“ ist bei ID3 TPUB; Picard schreibt „[no label]“ und „[none]“, wenn es keins gibt
LABEL_KEYS = ("label", "organization", "publisher", "label_text")
# Eigene Felder schreiben Programme wie Audacity in ID3 als TXXX mit dem Feldnamen: Schlüssel -> Namen dort
FREE_KEYS = {"catalognumber": ("CATALOGNUMBER",), "label_text": ("LABEL",),
             "albumartist_text": ("ALBUMARTIST", "ALBUM ARTIST")}
_NONE = ("[no label]", "[none]", "none")

ImportResult = namedtuple("ImportResult", "tracks new have_tags problems covers cancelled",
                          defaults=(False,))

# Welche der gelesenen Werte zu allen Exemplaren und nicht zum Track gehören
COPY_KEYS = ("label", "catalog_number", "date_released")

COMPILATIONS_FOLDER = "Compilations"
TRACK_NUMBER_PADDING = 2       # "3" -> "03" im Dateinamen (nur bei reinen Zahlen); 0 = aus

# Änderungen an diesen Feldern eines Tracks verändern seinen Zielpfad
ORGANIZE_FIELDS = ("title", "artist", "album", "album_artist", "compilation", "number", "disc")

_id3_keys_registered = False


def stars_from_popm(value):
    """POPM-Wert (0–255) -> Sterne. Übliche Werte: 1, 64, 128, 196, 255 für 1 bis 5 Sterne."""
    if value <= 0:
        return 0
    for stars, upper in ((1, 31), (2, 95), (3, 159), (4, 223)):
        if value <= upper:
            return stars
    return RATING_MAX


def rating_from_tag(text, scale="auto"):
    """Text eines Bewertungs-Tags -> Sterne 0 bis 5 (0 auch bei Unlesbarem).

    scale: "popm" (0–255), "fmps" (0.0–1.0) oder "auto" für Vorbis-RATING: Werte bis 5 sind
    Sterne, ein Bruch bis 1.0 ist FMPS-artig, größere Werte gelten als Prozent (20 je Stern).
    """
    try:
        number = float(str(text).strip().replace(",", "."))
    except ValueError:
        return 0
    if number != number or number <= 0:          # NaN oder keine Bewertung
        return 0
    if scale == "popm":
        return stars_from_popm(number)
    if scale == "fmps" or (number < 1 or (number == 1.0 and "." in str(text))):
        return normalize_rating(number * RATING_MAX)
    if number <= RATING_MAX:
        return normalize_rating(number)
    return normalize_rating(number / 20)


def _popm_rating(id3, key):
    """Bewertungen aller POPM-Frames (für EasyID3, Schlüssel "popm_rating")."""
    return [str(frame.rating) for frame in id3.getall("POPM")]


def _free_text(id3, key):
    """Werte eines TXXX-Felds (Groß- und Kleinschreibung des Namens egal)."""
    return [str(text) for frame in id3.getall("TXXX") if frame.desc.upper() in FREE_KEYS[key] for text in frame.text]


def _register_id3_keys():
    """EasyID3 kennt "grouping" (TIT1), "comment" (COMM), "initialkey" (TKEY) und die
    Bewertung (POPM) nicht von sich aus."""
    global _id3_keys_registered
    if _id3_keys_registered:
        return
    from mutagen.easyid3 import EasyID3
    EasyID3.RegisterTextKey("grouping", "TIT1")
    EasyID3.RegisterTextKey("initialkey", "TKEY")
    EasyID3.RegisterTXXXKey("artists", "ARTISTS")      # Mehrfachfeld von Picard u. a.
    EasyID3.RegisterKey(
        "comment", lambda id3, key: [t for frame in id3.getall("COMM") for t in frame.text])
    EasyID3.RegisterKey("popm_rating", _popm_rating)
    for key in FREE_KEYS:
        if key not in EasyID3.Get:
            EasyID3.RegisterKey(key, lambda id3, key: _free_text(id3, key))
    try:                                               # m4a: iTunes-Freiform-Atome
        from mutagen.easymp4 import EasyMP4Tags
        for key in ("isrc", "label", "catalognumber"):
            if key not in EasyMP4Tags.Get:
                EasyMP4Tags.RegisterFreeformKey(key, key.upper())
    except ImportError:
        pass
    _id3_keys_registered = True


def _id3_values(tags, key):
    """Werte eines "easy"-Schlüssels aus einem reinen ID3-Tag (AIFF, WAV)."""
    if key == "genre":
        return [g for frame in tags.getall("TCON") for g in frame.genres]
    if key == "comment":
        return [t for frame in tags.getall("COMM") for t in frame.text]
    if key == "artists":
        return [str(t) for frame in tags.getall("TXXX:ARTISTS") for t in frame.text]
    if key in FREE_KEYS:
        return _free_text(tags, key)
    if key == "date":
        frames = tags.getall("TDRC") or tags.getall("TYER")
        return [str(t) for frame in frames for t in frame.text]
    frame_id = _ID3_FRAMES.get(key)
    if frame_id is None:
        return []
    return [str(t) for frame in tags.getall(frame_id) for t in frame.text]


def _value_reader(audio):
    """Funktion Schlüssel -> Liste von Texten für jedes Tag-Format. MP3 (EasyID3), m4a und
    Ogg/FLAC liefern "easy"-Schlüssel selbst, AIFF und WAV nur rohes ID3."""
    from mutagen.id3 import ID3
    tags = getattr(audio, "tags", None)
    if isinstance(tags, ID3):
        return lambda key: _id3_values(tags, key)

    def easy(key):
        raw = audio.get(key)
        return list(raw) if raw else []
    return easy


def can_read_tags():
    try:
        import mutagen  # noqa: F401
    except ImportError:
        return False
    return True


def read_length(path):
    """Länge der Audiodatei in ganzen Sekunden (0: nicht lesbar)."""
    try:
        import mutagen
        return int(round(mutagen.File(path).info.length))
    except Exception:            # kein mutagen, defekte oder unbekannte Datei
        return 0


def _folded_parts(path):
    """Ordner und Dateiname, von hinten, ohne Unterschied bei Groß/Klein und Umlaut-Schreibweise (macOS)."""
    return unicodedata.normalize("NFC", os.path.normpath(path)).casefold().split(os.sep)[::-1]


def match_moved(tracks, files):
    """Ordnet Tracks, deren Datei fehlt, den gefundenen Dateien zu: gleicher Dateiname, bei mehreren entscheiden die
    gleichen Ordner darüber (…/Artist/Album/01 - Intro.mp3). Gibt ([(Track, Datei)], unklare Tracks) zurück."""
    by_name = {}
    for file in files:
        parts = _folded_parts(file)
        by_name.setdefault(parts[0], []).append((file, parts))
    wanted = {}
    for track in tracks:
        parts = _folded_parts(track.path)
        wanted.setdefault(parts[0], {}).setdefault(tuple(parts), []).append(track)

    def common(one, other):
        return next((i for i, (a, b) in enumerate(zip(one, other)) if a != b), min(len(one), len(other)))

    def best(parts, others):
        """Stelle des einzigen, das am weitesten übereinstimmt, sonst None. Mit Auswahl zählt der Name allein nicht."""
        scores = [common(parts, other) for other in others]
        top = max(scores)
        return scores.index(top) if scores.count(top) == 1 else None

    found, unclear = [], []
    for name, paths in wanted.items():
        hits = by_name.get(name)
        if not hits:
            continue
        olds, news = list(paths), [parts for _file, parts in hits]
        for i, old in enumerate(olds):
            hit = best(old, news)
            sure = hit is not None and best(news[hit], olds) == i and (
                len(olds) == len(news) == 1 or common(old, news[hit]) > 1)
            if sure:
                found += [(track, hits[hit][0]) for track in paths[old]]
            else:
                unclear += paths[old]
    return found, unclear


def read_tags(path, strict=False):
    """Gibt (Eigenschaften als dict, mutagen_vorhanden) zurück.

    Schlüssel von Exemplar-Werten stehen in COPY_KEYS, alle anderen gehören zum Track. Ohne Titel-Tag dient der Dateiname als Titel.

    strict: nur, was wirklich in der Datei steht (kein Titel aus dem Dateinamen); ist sie nicht
    lesbar, ValueError.
    """
    props = {} if strict else {"title": os.path.splitext(os.path.basename(path))[0]}
    try:
        import mutagen
    except ImportError:
        return props, False

    try:
        _register_id3_keys()
        audio = mutagen.File(path, easy=True)
    except Exception as err:     # defekte oder nicht lesbare Datei: nur den Dateinamen nehmen
        if strict:
            raise ValueError(str(err)) from err
        return props, True
    if audio is None:
        if strict:
            raise ValueError("unbekanntes Format")
        return props, True

    reader = _value_reader(audio)

    def values(key):
        return [text for text in (str(v).strip() for v in reader(key)) if text]

    def first(key):
        found = values(key)
        return found[0] if found else ""

    for prop, key in (("title", "title"), ("artist", "artist"), ("album", "album"),
                      ("album_artist", "albumartist"), ("musical_key", "initialkey")):
        text = first(key) or (first("albumartist_text") if key == "albumartist" else "")
        if text:
            props[prop] = text

    artists = normalize_genres("; ".join(values("artists")))   # ARTISTS-Tag: ein Wert je Künstler
    if artists:
        props["artists"] = artists

    genre = normalize_genres("; ".join(values("genre")))   # mehrere Werte oder Semikolon-Liste
    if genre:
        props["genre"] = genre

    number = first("tracknumber").split("/")[0].strip()    # "3/12" -> "3", auch "A2"
    if number:
        props["number"] = number

    disc = first("discnumber").split("/")[0].strip()       # "1/2" -> "1"
    if disc:
        props["disc"] = disc

    if first("compilation").casefold() in ("1", "true", "yes", "ja"):
        props["compilation"] = True

    rating = 0
    for key, scale in (("popm_rating", "popm"), ("fmps_rating", "fmps"), ("rating", "auto")):
        for text in values(key):                   # erster Wert mit einer Bewertung zählt
            rating = rating_from_tag(text, scale)
            if rating:
                break
        if rating:
            break
    if rating:
        props["rating"] = rating

    length = getattr(getattr(audio, "info", None), "length", 0)
    if length:
        props["duration"] = int(round(length))

    # --- Exemplare ---
    def of_release(*keys):
        return next((v for key in keys for v in values(key) if v.casefold() not in _NONE), "")

    label = of_release(*LABEL_KEYS) or tagrules.label(first("grouping"))
    if label:
        props["label"] = label

    tags, comment = split_comment_tags(first("comment"))   # Rekordbox-Tags "/* A / B */" abtrennen
    if tags:
        props["tags"] = normalize_genres(";".join(tags))
    if comment:
        props["comment"] = comment
    catalog = of_release("catalognumber") or tagrules.catalog_number(comment)
    if catalog:
        props["catalog_number"] = catalog

    for text in values("isrc"):                    # erste gültige ISRC
        isrc = normalize_isrc(text)
        if isrc:
            props["isrc"] = isrc
            break

    released = normalize_date(first("date")[:10])  # "1969", "1969-09" oder "1969-09-26"
    if released:
        props["year"] = released[:4]              # Erscheinungsjahr des Tracks (Original)
        props["date_released"] = released         # und Erscheinungsdatum der Exemplare

    return props, True


# ---------- Dateien sammeln ----------
def _is_audio(name):
    return os.path.splitext(name)[1].lstrip(".").lower() in AUDIO_SUFFIXES


def _is_hidden(name):
    """Versteckte Dateien und Ordner (".name", z. B. macOS-"._datei.mp3") und __MACOSX."""
    return name.startswith(".") or name == "__MACOSX"


def collect_audio_files(paths):
    """Dateien und Ordner (rekursiv) -> Liste der enthaltenen Audiodateien in fester Reihenfolge.
    Versteckte Dateien und Ordner werden übersprungen."""
    found = []
    for path in paths:
        if os.path.isdir(path):
            for folder, dirs, files in os.walk(path):
                dirs[:] = sorted(d for d in dirs if not _is_hidden(d))
                found.extend(os.path.join(folder, name) for name in sorted(files)
                             if _is_audio(name) and not _is_hidden(name))
        elif _is_audio(path) and not _is_hidden(os.path.basename(path)):
            found.append(path)
    return found


# ---------- Cover aus den Tags ----------
def read_cover(path):
    """Eingebettetes Titelbild (Bytes) aus einer Audiodatei oder None.

    Liest ID3 (MP3, AIFF, WAV: APIC), MP4/M4A (covr), FLAC (Bilder) und Ogg Vorbis/Opus
    (metadata_block_picture). Bevorzugt das Cover vorne, sonst das erste Bild."""
    try:
        import mutagen
        from mutagen.id3 import ID3
        audio = mutagen.File(path)
    except ImportError:
        return None
    except Exception:                 # defekte oder nicht lesbare Datei
        return None
    if audio is None:
        return None

    pictures = []                     # (Bildtyp, Bytes)
    tags = getattr(audio, "tags", None)
    if getattr(audio, "pictures", None):                               # FLAC
        pictures = [(p.type, p.data) for p in audio.pictures]
    elif isinstance(tags, ID3):                                        # MP3, AIFF, WAV
        pictures = [(f.type, f.data) for f in tags.getall("APIC")]
    elif tags is not None and "covr" in tags:                          # MP4/M4A
        pictures = [(FRONT_COVER, bytes(c)) for c in tags["covr"]]
    elif tags is not None and tags.get("metadata_block_picture"):      # Ogg Vorbis/Opus
        try:
            from mutagen.flac import Picture
            pictures = [(p.type, p.data) for p in
                        (Picture(base64.b64decode(b)) for b in tags["metadata_block_picture"])]
        except (ImportError, ValueError):
            return None
    if not pictures:
        return None
    for kind, data in pictures:
        if kind == FRONT_COVER and data:
            return bytes(data)
    return bytes(pictures[0][1]) or None


def save_embedded_cover(data, folder):
    """Legt die Bilddaten als cover.png in `folder` ab, falls dort noch keines liegt.
    Gibt True zurück, wenn ein Cover geschrieben wurde."""
    dest = os.path.join(folder, "cover.png")
    if os.path.exists(dest):
        return False
    try:
        import covers                 # konvertiert jpg usw. in PNG (braucht GTK)
        covers.save_cover_bytes(data, folder)
        return True
    except (ImportError, ValueError):
        if not data.startswith(PNG_SIGNATURE):       # ohne GTK lässt sich nur PNG ablegen
            return False
        try:
            with open(dest + ".tmp", "wb") as fh:
                fh.write(data)
            os.replace(dest + ".tmp", dest)
            return True
        except OSError:
            return False
    except OSError:
        return False


def store_cover(source, track, base=""):
    """Das Titelbild aus den Tags von `source` für den (neuen) Track übernehmen. Liegt seine Datei im
    verwalteten Basis-Pfad `base`, als cover.png neben sie, falls dort noch keine ist; sonst in die
    eigene Ablage (siehe covers.py), der Ordner der Datei bleibt unberührt.
    True, wenn ein Cover übernommen wurde."""
    if base and _inside(track.path, base):
        folder = os.path.dirname(track.path)
        if os.path.exists(os.path.join(folder, "cover.png")):
            return False
        cover = read_cover(source)
        return bool(cover) and save_embedded_cover(cover, folder)
    cover = read_cover(source)
    if not cover:
        return False
    try:
        import covers                 # braucht GTK
        track.cover = covers.store(cover)
        return True
    except (ImportError, ValueError, OSError):
        return False


def _share_cover(track, folder, assign, written):
    """Nach dem Kopieren in den Basis-Pfad: Das eigene Bild des Tracks wird zur cover.png, wenn dort keine
    ist (für Navidrome); es gilt dann für den Ordner. written: Ordner -> dabei geschriebenes Bild."""
    if not track.cover:
        return
    import covers
    try:
        if not os.path.exists(os.path.join(folder, "cover.png")):
            with open(covers.stored_path(track.cover) or "", "rb") as fh:
                if save_embedded_cover(fh.read(), folder):
                    written[folder] = track.cover
    except OSError:                                             # das Bild fehlt in der Ablage
        return
    if written.get(folder) == track.cover:
        assign(track, "cover", "")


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
    disc = track.disc.strip()
    if disc and number:                           # mehrere Discs: "Disc-Track - Titel", z. B. "2-05 - Titel"
        number = f"{disc}-{number}"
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


def organize_track(track, base, before_move=None):
    """Verschiebt die Datei des Tracks an den Zielpfad, der zu seinen Daten passt.

    Nur Dateien unter `base` werden angefasst. Gibt den (neuen) Pfad zurück; der Track selbst
    wird nicht verändert. before_move(alt, neu) direkt vor dem Verschieben. Bei Namensgleichheit mit einer anderen Datei kommt " (2)" an den Namen.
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
    if before_move is not None:
        before_move(src, candidate)
    shutil.move(src, candidate)

    old_folder, new_folder = os.path.dirname(src), os.path.dirname(candidate)
    src_cover = os.path.join(old_folder, "cover.png")
    dest_cover = os.path.join(new_folder, "cover.png")
    if os.path.isfile(src_cover) and not os.path.exists(dest_cover):
        shutil.copy2(src_cover, dest_cover)
    _prune(old_folder, base, new_folder)
    return candidate


def organize_tracks(tracks, base, copy_outside=False, progress=None, cancelled=None, assign=setattr,
                    before_move=None):
    """Sortiert die Dateien der Tracks (soweit sie unter `base` liegen) neu ein und setzt
    track.path. Mit `copy_outside` werden Dateien außerhalb von `base` dorthin kopiert (wie beim
    Import: das Original bleibt, `origin` merkt sich den alten Ort).

    progress(Text, Anteil) vor jeder Datei; cancelled(): True = aufhören. assign(track, Feld,
    Wert) setzt path/origin (im Hintergrund-Thread: sammeln und danach im Hauptthread setzen).
    before_move(alt, neu) direkt vor jedem Verschieben (siehe movelog).

    Gibt (Anzahl verschoben, Anzahl kopiert, Anzahl außerhalb von base oder fehlend,
    Liste von Fehlermeldungen) zurück."""
    moved, copied, outside, problems = 0, 0, 0, []
    shared = {}                                                 # siehe _share_cover
    for number, track in enumerate(tracks):
        if cancelled is not None and cancelled():
            break
        if progress is not None:
            progress(f"{number + 1} von {len(tracks)}: {track.artist} – {track.title}",
                     number / max(len(tracks), 1))
        if not track.path or not os.path.isfile(track.path):
            outside += 1
            continue
        if not _inside(track.path, base):
            if not copy_outside:
                outside += 1
                continue
            try:
                dest = copy_into_library(track.path, track, base)
            except OSError as err:
                problems.append(f"{os.path.basename(track.path)}: {err}")
                continue
            if dest != track.path:
                if not track.origin:
                    assign(track, "origin", track.path)
                assign(track, "path", dest)
                _share_cover(track, os.path.dirname(dest), assign, shared)
                copied += 1
            continue
        try:
            new_path = organize_track(track, base, before_move)
        except OSError as err:
            problems.append(f"{os.path.basename(track.path)}: {err}")
            continue
        if new_path != track.path:
            assign(track, "path", new_path)
            moved += 1
    return moved, copied, outside, problems


# ---------- Import ----------
def import_paths(paths, library, default_format="file", library_folder="",
                 artist_exceptions=artistnames.DEFAULT_EXCEPTIONS, save_covers=True,
                 cover_base="", progress=None, cancelled=None):
    """Legt Tracks für die Dateien an (noch nicht in `library` eingetragen).

    `default_format` ist das Format des Exemplars. Ist `library_folder` gesetzt, werden die Dateien dorthin kopiert (nur wenn Tags
    gelesen werden konnten); der Track zeigt dann auf die Kopie, `origin` merkt sich die Quelle.
    Bereits bekannte Pfade (auch Ursprungspfade) werden nicht neu angelegt.

    Die Künstlerliste (`artists`) kommt aus dem ARTISTS-Tag, sonst aus Artist, Album-Interpret und
    Titel (siehe artistnames; mehrdeutige Trenner wie "&" nur bei bereits bekannten Künstlern).

    Fehlt im Ordner der Datei (nach dem Kopieren: im Zielordner) eine cover.png, wird das in den
    Tags eingebettete Titelbild dort als cover.png abgelegt, aber nur unter library_folder oder cover_base;
    sonst kommt es in die eigene Ablage (siehe store_cover).

    Gibt ein ImportResult zurück: tracks (alle Tracks zu den Pfaden in Reihenfolge), new (davon neu
    angelegte), have_tags (mutagen vorhanden), problems (Fehlermeldungen), covers (Anzahl
    übernommener Cover), cancelled (abgebrochen; dann nur die Dateien bis dahin).

    progress(Text, Anteil) vor jeder Datei; cancelled(): True = aufhören. Ändert nichts an
    `library` und an vorhandenen Tracks, darf also im Hintergrund-Thread laufen.
    """
    known = {}
    for t in library.values():
        for p in (t.path, t.origin):
            if p:
                known.setdefault(p, t)
    next_id = max(library, default=0) + 1
    today = datetime.date.today().isoformat()
    known_names = artistnames.known_artists(library.values())

    tracks, new, problems, have_tags, covers, stopped = [], [], [], True, 0, False
    for number, path in enumerate(paths):
        if cancelled is not None and cancelled():
            stopped = True
            break
        if progress is not None:
            progress(f"{number + 1} von {len(paths)}: {os.path.basename(path)}",
                     number / max(len(paths), 1))
        if path in known:
            tracks.append(known[path])
            continue
        props, ok = read_tags(path)
        have_tags = have_tags and ok

        copy_props = {k: props.pop(k) for k in COPY_KEYS if k in props}

        if not props.get("artist") and props.get("album_artist"):
            props["artist"] = props["album_artist"]           # in den Tags steht nur der Album-Interpret
        if not props.get("artists"):
            names = artistnames.derive_artists(
                props.get("artist", ""), props.get("title", ""), props.get("album_artist", ""),
                props.get("compilation", False), ambiguous="bekannt", known=known_names,
                exceptions=artist_exceptions)
            if names:
                props["artists"] = "; ".join(names)

        track = Track(next_id, path=path, date_added=today,
                      copies=[Copy(format=default_format, **copy_props)], **props)
        known_names.update(track.artist_list())
        if library_folder and ok:
            try:
                dest = copy_into_library(path, track, library_folder)
            except OSError as err:
                problems.append(f"{os.path.basename(path)}: {err}")
            else:
                if dest != path:
                    track.origin = path
                    track.path = dest
        if ok and save_covers and store_cover(path, track, library_folder or cover_base):
            covers += 1
        new.append(track)
        tracks.append(track)
        known[path] = track
        next_id += 1
    return ImportResult(tracks, new, have_tags, problems, covers, stopped)


# ---------- Löschen kopierter Dateien ----------
def managed_paths(tracks, library, base):
    """Dateien, die mit `tracks` aus der Mediathek verschwinden dürfen.

    Das sind nur Dateien unter dem Basis-Pfad `base`, die von keinem anderen Track in `library`
    benutzt werden. Dateien außerhalb des Basis-Pfads gehören nie dazu."""
    if not base:
        return []
    leaving = {id(t) for t in tracks}
    in_use = {t.path for t in library.values() if id(t) not in leaving and t.path}
    paths = []
    for track in tracks:
        path = track.path
        if (path and _inside(path, base) and os.path.isfile(path)
                and path not in in_use and path not in paths):
            paths.append(path)
    return paths


def _delete_file(path):
    """Legt die Datei in den Papierkorb; geht das nicht, wird sie gelöscht. Gibt "trash" oder
    "removed" zurück. Wirft OSError."""
    try:
        from gi.repository import Gio, GLib
        try:
            Gio.File.new_for_path(path).trash(None)
            return "trash"
        except GLib.Error:                        # z. B. Laufwerk ohne Papierkorb
            pass
    except (ImportError, ValueError):
        pass
    os.remove(path)
    return "removed"


def _prune_after_delete(folder, base):
    """Entfernt den Ordner der gelöschten Datei, wenn nichts außer einer cover.png übrig ist
    (diese wird mit gelöscht), und danach leere Elternordner bis hinauf zum Basis-Pfad."""
    base = os.path.abspath(base)
    folder = os.path.abspath(folder)
    try:
        while folder != base and _inside(folder, base):
            names = os.listdir(folder)
            if names == ["cover.png"]:
                os.remove(os.path.join(folder, "cover.png"))
                names = []
            if names:
                break
            os.rmdir(folder)
            folder = os.path.dirname(folder)
    except OSError:
        pass


def delete_files(paths, base):
    """Löscht die Dateien (siehe managed_paths) und räumt leere Ordner auf.

    Gibt (Anzahl in den Papierkorb, Anzahl endgültig gelöscht, Liste von Fehlermeldungen) zurück."""
    trashed, removed, problems = 0, 0, []
    for path in paths:
        if not _inside(path, base):                     # Sicherheitsnetz: nie außerhalb des Basis-Pfads
            continue
        try:
            how = _delete_file(path)
        except OSError as err:
            problems.append(f"{os.path.basename(path)}: {err}")
            continue
        if how == "trash":
            trashed += 1
        else:
            removed += 1
        _prune_after_delete(os.path.dirname(path), base)
    return trashed, removed, problems