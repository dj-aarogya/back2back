"""Export auf einen USB-Stick im Rekordbox-/Pioneer-Format (ohne GTK).

Schreibt Audiodateien nach /Contents, die Datenbank PIONEER/rekordbox/export.pdb (Tracks,
Playlists, Cover), je Track eine Analysedatei PIONEER/USBANLZ/…/ANLZ0000.DAT und .EXT (Beatgrid,
Cues, Wellenform) sowie die festen Einstelldateien. Der Stick wird mit FAT32 formatiert.
"""
import os
import re
import shutil
import zlib
from dataclasses import dataclass, field
from typing import Optional

import keys
import mp3offset
import pioneerdata
import pioneeranlz as anlz
import pioneerpdb as pdb

# Farbmarkierung des Tracks (models.TRACK_COLORS) -> Farb-ID der export.pdb (0 = keine Farbe)
COLOR_KEYS = ("pink", "red", "orange", "yellow", "green", "aqua", "blue", "purple")
COLOR_IDS = {key: n for n, key in enumerate(COLOR_KEYS, 1)}


def color_rows(color_names):
    """Farbtabelle mit eigenen Namen (dict Schlüssel -> Name); Farben ohne eigenen Namen behalten
    die Zeile der Vorlage. None, wenn es keine eigenen Namen gibt (dann gilt die Vorlage ganz)."""
    names = {k: str(v).strip() for k, v in (color_names or {}).items() if str(v or "").strip()}
    if not any(key in names for key in COLOR_KEYS):
        return None
    template = list(pioneerdata.CONSTANT_ROWS.get(pdb.COLORS, []))
    rows = []
    for n, key in enumerate(COLOR_KEYS, 1):
        if key in names or n > len(template):
            rows.append(pdb.color_row(n, names.get(key) or key.capitalize()))
        else:
            rows.append(template[n - 1])
    return rows
from models import MP3_OFFSET_MS as MP3_SHIFT_MS   # Rekordbox rechnet bei MP3 gut 51 ms später (Referenz-Stick)
MAX_NAME = 48                          # längster Dateiname, den Rekordbox auf dem Stick verwendet
FAT32_LIMIT = 4 * 1024 ** 3 - 1
FILE_TYPES = {".mp3": 1, ".m4a": 4, ".aac": 4, ".flac": 5, ".wav": 11, ".aif": 12, ".aiff": 12}
UNSUPPORTED = (".flac", ".m4a", ".aac")          # XDJ-700/1000 spielen sie nicht
BAD_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


@dataclass
class ExportTrack:
    id: int                            # laufende Nummer auf dem Stick (ab 1)
    src: str                           # Audiodatei in der Mediathek
    title: str = ""
    artist: str = ""
    album: str = ""
    album_artist: str = ""
    genre: str = ""
    label: str = ""
    comment: str = ""
    key: str = ""
    number: int = 0
    disc: int = 0
    year: int = 0
    isrc: str = ""
    bpm: float = 0.0
    duration: float = 0.0              # Sekunden
    date_added: str = ""
    composer: str = ""
    rating: int = 0                    # Sterne 0 bis 5
    color: int = 0                     # Farb-ID: 0 = keine, 1 = Pink … 8 = Lila (models.TRACK_COLORS)
    grid: Optional[dict] = None
    cues: list = field(default_factory=list)       # models.Cue
    cover: str = ""
    sample_rate: int = 44100
    bitrate: int = 0
    depth: int = 16
    source_id: object = None           # Kennung in der Mediathek (für Playlists)


# ---------- Namen ----------
def fat_name(text, fallback="Unbekannt"):
    text = BAD_CHARS.sub("_", (text or "").strip()).strip(" .")
    return text or fallback


def short_filename(name):
    stem, ext = os.path.splitext(name)
    if len(name) > MAX_NAME:
        stem = stem[:MAX_NAME - len(ext)].rstrip(" .")
    return stem + ext


def plan_paths(tracks):
    """Setzt für jeden Track den Pfad auf dem Stick: /Contents/<Künstler>/<Album>/<Datei>."""
    used = set()
    paths = {}
    for t in tracks:
        ext = os.path.splitext(t.src)[1].lower()
        artist = fat_name(t.album_artist or t.artist)
        album = fat_name(t.album, "Singles")
        name = short_filename(fat_name(os.path.splitext(os.path.basename(t.src))[0]) + ext)
        rel = "/Contents/%s/%s/%s" % (artist, album, name)
        n = 2
        while rel.casefold() in used:
            stem, e = os.path.splitext(name)
            rel = "/Contents/%s/%s/%s" % (artist, album, short_filename("%s %d%s" % (stem, n, e)))
            n += 1
        used.add(rel.casefold())
        paths[t.id] = rel
    return paths


def anlz_dir(track_id, path):
    """/PIONEER/USBANLZ/Pxxx/xxxxxxxx: Ordner aus laufender Nummer und Prüfsumme des Pfads."""
    return "/PIONEER/USBANLZ/P%03X/%08X" % (track_id & 0xfff, zlib.crc32(path.encode("utf-8")) & 0xffffffff)


# ---------- Beatgrid und Cues ----------
def usable_grid(grid):
    """Ein Raster mit Tempo größer 0 (ohne das lässt sich nichts ausrechnen)."""
    try:
        return bool(grid) and float(grid.get("bpm", 0)) > 0
    except (TypeError, ValueError):
        return False


def beats_for(grid, duration, shift_ms):
    """Liste (Beat im Takt 1 bis 4, Tempo x 100, ms) für den Tag PQTZ."""
    import beatgrid
    if not usable_grid(grid) or duration <= 0:
        return []
    out = []
    if beatgrid.is_dynamic(grid):
        times = grid["beats"]
        for i, t in enumerate(times):
            nxt = times[i + 1] if i + 1 < len(times) else None
            prev = times[i - 1] if i > 0 else None
            gap = (nxt - t) if nxt is not None else ((t - prev) if prev is not None else 0.0)
            if gap <= 0:                                  # doppelter Beat oder einziger: Tempo des Rasters
                gap = 60.0 / grid["bpm"]
            out.append(((beatgrid.bar_position(grid, i)) + 1, round(6000.0 / gap), round(t * 1000 + shift_ms)))
    else:
        bpm100 = round(grid["bpm"] * 100)
        for t, i in beatgrid.beats_in_range(grid, 0.0, duration + beatgrid.period(grid)):
            out.append((beatgrid.bar_position(grid, i) + 1, bpm100, round(t * 1000 + shift_ms)))
    return [b for b in out if b[2] >= 0]


def cue_specs(cues, grid, shift_ms):
    import beatgrid
    specs = []
    for cue in cues:
        hot = cue.slot + 1 if cue.slot >= 0 else 0
        if hot > 8:
            continue
        start = round(cue.start * 1000 + shift_ms)
        if start < 0:
            continue
        if cue.kind == "loop" and cue.end and cue.end > cue.start:
            beats = None
            if usable_grid(grid):
                length = beatgrid.period_at(grid, cue.start)
                beats = (cue.end - cue.start) / length if length > 0 else None
            specs.append(anlz.CueSpec(hot, start, round(cue.end * 1000 + shift_ms), beats))
        else:
            specs.append(anlz.CueSpec(hot, start))
    return specs


# ---------- Wellenform ----------
def _whiteness(heights):
    return [5 if h < 5 else 4 if h < 7 else 2 for h in heights]


def waveform_columns(waveform, columns, gamma=1.3, scale=26.0, use_rms=True):
    """Fasst die Wellenform (Bilder x 4, uint8, Spitzenwert in Spalte 0) auf ``columns`` Werte
    zusammen (0 bis 1)."""
    import numpy as np
    if waveform is None or len(waveform) == 0:
        return np.zeros(columns)
    v = np.asarray(waveform, dtype=np.float32)[:, 0] / 255.0
    edges = np.linspace(0, len(v), columns + 1)
    out = np.zeros(columns)
    for c in range(columns):
        lo, hi = int(edges[c]), max(int(edges[c]) + 1, int(edges[c + 1]))
        part = v[lo:hi]
        if len(part):
            out[c] = np.sqrt((part ** 2).mean()) if use_rms else part.max()
    return out


def preview_arrays(waveform):
    cols = waveform_columns(waveform, anlz.PREVIEW_COLUMNS)
    heights = [int(min(31, round(26.0 * c ** 1.3))) for c in cols]
    mini = [int(min(15, round(14.0 * c ** 1.3))) for c in waveform_columns(waveform, anlz.MINI_COLUMNS)]
    return (heights, _whiteness(heights)), mini


def detail_arrays(waveform, duration):
    count = max(1, int(round(duration * anlz.DETAIL_PER_SECOND)))
    cols = waveform_columns(waveform, count, use_rms=False)
    heights = [int(min(31, round(28.0 * c ** 1.3))) for c in cols]
    white = [7 if h == 0 else w for h, w in zip(heights, _whiteness(heights))]
    return heights, white


# ---------- Datenbank ----------
class Ids:
    """Vergibt fortlaufende Nummern für Namen (ohne Beachtung der Groß-/Kleinschreibung)."""
    def __init__(self):
        self.items = {}

    def get(self, name):
        if not name:
            return 0
        key = name.casefold()
        if key not in self.items:
            self.items[key] = [len(self.items) + 1, name]
        return self.items[key][0]

    def rows(self):
        return list(self.items.values())


def _digits(text, default=0):
    m = re.match(r"\s*(\d+)", str(text or ""))
    return int(m.group(1)) if m else default


def build_tables(tracks, paths, artwork_ids, playlist_rows, entry_rows):
    genres, artists, labels, keys = Ids(), Ids(), Ids(), Ids()
    albums = {}
    album_rows = []
    track_rows = []
    for i, t in enumerate(tracks):
        path = paths[t.id]
        ext = os.path.splitext(t.src)[1].lower()
        album_artist = t.album_artist or t.artist
        aid = artists.get(album_artist)
        album_id = 0
        if t.album:
            akey = (t.album.casefold(), aid)
            if akey not in albums:
                albums[akey] = len(albums) + 1
                album_rows.append((albums[akey], aid, t.album))
            album_id = albums[akey]
        size = os.path.getsize(t.src) if os.path.exists(t.src) else 0
        base = anlz_dir(t.id, path)
        strings = {
            "date_added": t.date_added[:10], "analyze_date": t.date_added[:10],
            "analyze_path": base + "/ANLZ0000.DAT", "comment": t.comment, "title": t.title,
            "isrc": t.isrc,
            "filename": os.path.basename(path), "file_path": path,
        }
        track_rows.append((t, {
            "sample_rate": t.sample_rate, "composer_id": artists.get(t.composer), "file_size": size,
            "artwork_id": artwork_ids.get(t.id, 0), "key_id": keys.get(t.key), "label_id": labels.get(t.label),
            "bitrate": t.bitrate, "track_number": t.number, "tempo": round(t.bpm * 100),
            "genre_id": genres.get(t.genre), "album_id": album_id, "artist_id": artists.get(t.artist),
            "id": t.id, "disc": t.disc, "year": t.year, "depth": t.depth,
            "duration": int(round(t.duration)), "file_type": FILE_TYPES.get(ext, 1), "strings": strings,
            "rating": t.rating, "color": t.color,
        }))
    tables = {
        pdb.TRACKS: [pdb.track_row(i, d) for i, (t, d) in enumerate(track_rows)],
        pdb.GENRES: [pdb.genre_row(i, n) for i, n in genres.rows()],
        pdb.ARTISTS: [pdb.artist_row(k, i, n) for k, (i, n) in enumerate(artists.rows())],
        pdb.ALBUMS: [pdb.album_row(k, i, a, n) for k, (i, a, n) in enumerate(album_rows)],
        pdb.LABELS: [pdb.label_row(i, n) for i, n in labels.rows()],
        pdb.KEYS: [pdb.key_row(i, n) for i, n in keys.rows()],
        pdb.PLAYLIST_TREE: playlist_rows,
        pdb.PLAYLIST_ENTRIES: entry_rows,
    }
    return tables


def playlist_tables(nodes, by_source):
    """Playlist-Baum (Knoten wie in storage: type, title, children bzw. track_ids) -> Zeilen."""
    tree_rows, entry_rows = [], []
    counter = [0]

    def walk(items, parent):
        for sort, node in enumerate(items):
            counter[0] += 1
            pid = counter[0]
            if node["type"] == "folder":
                tree_rows.append(pdb.playlist_tree_row(pid, parent, sort, node["title"], True))
                walk(node.get("children", []), pid)
            else:
                tree_rows.append(pdb.playlist_tree_row(pid, parent, sort, node["title"], False))
                n = 0
                for source_id in node.get("track_ids", []):
                    track = by_source.get(source_id)
                    if track is not None:
                        n += 1
                        entry_rows.append(pdb.playlist_entry_row(n, track.id, pid))

    walk(nodes, 0)
    return tree_rows, entry_rows


def _write_analysis(root, t, path, waveform_for, mp3_ms):
    shift = round(mp3offset.offset_ms(t.src, mp3_ms))
    wave, duration = (None, t.duration)
    if waveform_for:
        got = waveform_for(t.src)
        if got:
            wave, duration = got
    duration = duration or t.duration
    beats = beats_for(t.grid, duration, shift)
    cues = cue_specs(t.cues, t.grid, shift)
    folder = os.path.join(root, anlz_dir(t.id, path).lstrip("/"))
    os.makedirs(folder, exist_ok=True)
    preview, mini = preview_arrays(wave)
    with open(os.path.join(folder, "ANLZ0000.DAT"), "wb") as fh:
        fh.write(anlz.build_dat(path, beats, preview, mini, cues))
    with open(os.path.join(folder, "ANLZ0000.EXT"), "wb") as fh:
        fh.write(anlz.build_ext(path, detail_arrays(wave, duration), cues))


# ---------- Hauptfunktion ----------
class ExportCancelled(Exception):
    pass


def export(root, tracks, nodes=(), *, waveform_for=None, make_artwork=None, mp3_ms=MP3_SHIFT_MS,
           copy_audio=True, progress=None, cancelled=None, color_names=None):
    """Schreibt den Stick unter ``root``.

    tracks        Liste ExportTrack (ids 1..n)
    nodes         Playlist-Baum mit track_ids = ExportTrack.source_id
    waveform_for  Funktion src -> (Wellenform, Dauer) oder None
    make_artwork  Funktion (Coverdatei, Ziel 80 px, Ziel 240 px) -> bool
    color_names   eigene Farbnamen (dict Schlüssel -> Name) für die Farbtabelle
    Gibt einen Bericht zurück: dict mit copied, skipped, problems.
    """
    report = {"copied": 0, "reused": 0, "problems": [], "tracks": len(tracks),
              "keep": {"audio": set(), "anlz": set(), "artwork": set()}}

    def step(text, done, total):
        if cancelled and cancelled():
            raise ExportCancelled()
        if progress:
            progress(text, done, total)

    paths = plan_paths(tracks)
    total = len(tracks)
    report["keep"]["audio"] = {p.casefold() for p in paths.values()}
    report["keep"]["anlz"] = {anlz_dir(t.id, paths[t.id]).casefold() for t in tracks}
    # Audio kopieren (vorhandene Dateien gleicher Größe bleiben)
    for n, t in enumerate(tracks):
        step(os.path.basename(t.src), n, total * 2)
        size = os.path.getsize(t.src) if os.path.exists(t.src) else -1
        if size < 0:
            report["problems"].append("Datei fehlt: %s" % t.src)
        elif size > FAT32_LIMIT:
            report["problems"].append("Größer als 4 GB (FAT32): %s" % t.src)
        elif copy_audio:
            dest = os.path.join(root, paths[t.id].lstrip("/"))
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            if os.path.exists(dest) and os.path.getsize(dest) == size:
                report["reused"] += 1
            else:
                tmp = dest + ".part"
                shutil.copyfile(t.src, tmp)
                os.replace(tmp, dest)
                report["copied"] += 1
        if os.path.splitext(t.src)[1].lower() in UNSUPPORTED:
            report["problems"].append("Format wird von XDJ-700/1000 nicht gespielt: %s" % os.path.basename(t.src))

    # Cover
    artwork_ids, artwork_rows, covers = {}, [], {}
    for t in tracks:
        if not (t.cover and make_artwork and os.path.isfile(t.cover)):
            continue
        if t.cover not in covers:
            number = len(covers) + 1
            folder = os.path.join(root, "PIONEER", "Artwork", "00001")
            os.makedirs(folder, exist_ok=True)
            small = os.path.join(folder, "a%d.jpg" % number)
            large = os.path.join(folder, "a%d_m.jpg" % number)
            try:
                ok = make_artwork(t.cover, small, large)
            except Exception as exc:                         # Bilddatei defekt
                report["problems"].append("Cover: %s (%s)" % (t.cover, exc))
                ok = False
            covers[t.cover] = number if ok else 0
            if ok:
                report["keep"]["artwork"].update(("/PIONEER/Artwork/00001/a%d.jpg" % number,
                                                  "/PIONEER/Artwork/00001/a%d_m.jpg" % number))
                artwork_rows.append(pdb.artwork_row(number, "/PIONEER/Artwork/00001/a%d.jpg" % number))
        if covers[t.cover]:
            artwork_ids[t.id] = covers[t.cover]

    # Analysedateien (ein Fehler bei einem Track bricht den Export nicht ab)
    for n, t in enumerate(tracks):
        step("Analyse: " + t.title, total + n, total * 2)
        try:
            _write_analysis(root, t, paths[t.id], waveform_for, mp3_ms)
        except Exception as exc:
            report["problems"].append("Analyse fehlgeschlagen für „%s“: %s" % (t.title or t.src, exc))
            try:
                _write_analysis(root, ExportTrack(**{**t.__dict__, "grid": None, "cues": []}),
                                paths[t.id], None, mp3_ms)
            except Exception as exc2:                         # Stick voll o. Ä.: dann ist der Export wirklich gescheitert
                raise RuntimeError("Schreiben der Analysedatei: %s" % exc2) from exc2

    by_source = {t.source_id: t for t in tracks if t.source_id is not None}
    tree_rows, entry_rows = playlist_tables(list(nodes), by_source)
    tables = build_tables(tracks, paths, artwork_ids, tree_rows, entry_rows)
    tables[pdb.ARTWORK] = artwork_rows
    colors = color_rows(color_names)
    if colors is not None:
        tables[pdb.COLORS] = colors
    data = pdb.build_pdb(tables, sequence=7 + len(tracks))
    folder = os.path.join(root, "PIONEER", "rekordbox")
    os.makedirs(folder, exist_ok=True)
    for name, content, sub in (("export.pdb", data, "rekordbox"),
                               ("exportExt.pdb", pioneerdata.FILES["exportExt.pdb"], "rekordbox"),
                               ("DEVSETTING.DAT", pioneerdata.FILES["DEVSETTING.DAT"], ""),
                               ("MYSETTING.DAT", pioneerdata.FILES["MYSETTING.DAT"], ""),
                               ("MYSETTING2.DAT", pioneerdata.FILES["MYSETTING2.DAT"], "")):
        target = os.path.join(root, "PIONEER", sub, name)
        tmp = target + ".part"
        with open(tmp, "wb") as fh:
            fh.write(content)
        os.replace(tmp, target)
    step("Fertig", total * 2, total * 2)
    return report


# ---------- Hilfen für die Anwendung ----------
def audio_info(path):
    """Abtastrate, Bitrate (kbit/s), Bit-Tiefe der Datei; ohne mutagen sinnvolle Vorgaben."""
    info = {"sample_rate": 44100, "bitrate": 0, "depth": 16}
    try:
        import mutagen
        audio = mutagen.File(path)
        meta = audio.info if audio is not None else None
    except Exception:                                  # defekte Datei oder mutagen fehlt
        return info
    if meta is None:
        return info
    info["sample_rate"] = int(getattr(meta, "sample_rate", 0) or 44100)
    depth = int(getattr(meta, "bits_per_sample", 0) or 16)
    info["depth"] = depth
    ext = os.path.splitext(path)[1].lower()
    if ext in (".wav", ".aif", ".aiff", ".flac"):
        channels = int(getattr(meta, "channels", 2) or 2)
        info["bitrate"] = int(info["sample_rate"] * depth * channels / 1000)
    elif str(getattr(meta, "bitrate_mode", "")).endswith("VBR"):
        info["bitrate"] = 0                            # Rekordbox schreibt bei VBR-MP3 eine 0
    else:
        info["bitrate"] = int(round((getattr(meta, "bitrate", 0) or 0) / 1000))
    return info


def make_artwork_pixbuf(cover, small, large):
    """Cover als JPEG in 80 und 240 Pixel (GdkPixbuf)."""
    import gi
    gi.require_version("GdkPixbuf", "2.0")
    from gi.repository import GdkPixbuf
    for target, size in ((large, 240), (small, 80)):
        pixbuf = GdkPixbuf.Pixbuf.new_from_file_at_scale(cover, size, size, True)
        pixbuf.savev(target, "jpeg", ["quality"], ["90"])
    return True


def _year(text):
    m = re.match(r"\s*(\d{4})", text or "")
    return int(m.group(1)) if m else 0


def export_tracks_from_library(tracks):
    """models.Track -> ExportTrack (laufende Nummern ab 1, Reihenfolge wie übergeben)."""
    out = []
    for n, track in enumerate(tracks, 1):
        copy = track.primary_copy()
        genres = track.genre_list()
        owned = [c.format for c in track.copies if c.status == "owned"]
        info = audio_info(track.path) if track.path and os.path.exists(track.path) else {}
        out.append(ExportTrack(
            id=n, src=track.path, title=track.title, artist=track.artist, album=track.album,
            album_artist=track.album_artist, genre=genres[0] if genres else "",
            label=copy.label if copy else "", comment=track.comment_with_tags(
                track.comment or (copy.catalog_number if copy else "")),
            key=keys.convert(track.musical_key), number=_digits(track.number), disc=_digits(track.disc),
            year=_year(track.year or (copy.date_released if copy else "")), bpm=track.bpm, duration=float(track.duration or 0), isrc=track.isrc,
            date_added=track.date_added, grid=track.grid, cues=list(track.cues),
            rating=track.rating, color=COLOR_IDS.get(track.color, 0),
            cover=track.cover_path(), source_id=track.id, **info))
    return out


# ---------- Abgleich: nicht mehr gewünschte Dateien vom Stick entfernen ----------
def find_orphans(root, keep):
    """Dateien, die der Stick enthält, die aber zum letzten Export nicht gehören (nach „keep“ aus
    dem Bericht). Gibt Pfade relativ zum Stick zurück: {"audio": [...], "anlz": [...], "artwork": [...]}.
    Dabei zählt alles unter /Contents, jede Datei dort, auch fremde."""
    found = {"audio": [], "anlz": [], "artwork": []}
    base = os.path.join(root, "Contents")
    for folder, _dirs, files in os.walk(base):
        for name in files:
            rel = "/" + os.path.relpath(os.path.join(folder, name), root).replace(os.sep, "/")
            if rel.casefold() not in keep["audio"]:
                found["audio"].append(rel)
    base = os.path.join(root, "PIONEER", "USBANLZ")
    if os.path.isdir(base):
        for top in os.listdir(base):
            top_path = os.path.join(base, top)
            if not os.path.isdir(top_path):
                continue
            for sub in os.listdir(top_path):
                rel = "/PIONEER/USBANLZ/%s/%s" % (top, sub)
                if rel.casefold() not in keep["anlz"] and os.path.isdir(os.path.join(top_path, sub)):
                    found["anlz"].append(rel)
    base = os.path.join(root, "PIONEER", "Artwork")
    for folder, _dirs, files in os.walk(base):
        for name in files:
            rel = "/" + os.path.relpath(os.path.join(folder, name), root).replace(os.sep, "/")
            if rel not in keep["artwork"]:
                found["artwork"].append(rel)
    for key in found:
        found[key].sort()
    return found


def remove_orphans(root, found):
    """Löscht die gefundenen Dateien und räumt leere Ordner auf. Gibt (Anzahl, Fehler) zurück."""
    real_root = os.path.realpath(root)
    removed, errors = 0, []

    def inside(path):
        return os.path.realpath(path).startswith(real_root + os.sep)

    def prune(folder, stop):
        while folder != stop and inside(folder) and os.path.isdir(folder) and not os.listdir(folder):
            os.rmdir(folder)
            folder = os.path.dirname(folder)

    for rel in found.get("audio", []) + found.get("artwork", []):
        path = os.path.join(root, rel.lstrip("/"))
        top = os.path.join(root, rel.lstrip("/").split("/")[0] if rel.startswith("/Contents") else "PIONEER/Artwork")
        try:
            if inside(path) and os.path.isfile(path):
                os.remove(path)
                removed += 1
                prune(os.path.dirname(path), top)
        except OSError as exc:
            errors.append("%s: %s" % (rel, exc))
    for rel in found.get("anlz", []):
        path = os.path.join(root, rel.lstrip("/"))
        try:
            if inside(path) and os.path.isdir(path):
                shutil.rmtree(path)
                removed += 1
                prune(os.path.dirname(path), os.path.join(root, "PIONEER", "USBANLZ"))
        except OSError as exc:
            errors.append("%s: %s" % (rel, exc))
    return removed, errors