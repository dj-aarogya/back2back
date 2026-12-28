"""Käufe aus Download-Ordnern übernehmen (Beatport, Bandcamp, Tidal).

Für jeden Shop kann in den Einstellungen ein Download-Ordner stehen. Neue Audiodateien dort
werden als Kauf übernommen: ein Exemplar „File“ im Besitz mit dem Shop als Händler und dem
Dateidatum als Kaufdatum. Steht derselbe Track gesucht auf der Wunschliste (gleiche ISRC, sonst
gleicher Artist und Titel), wird dessen Exemplar „Gesucht“ zum Kauf, statt einen neuen Track
anzulegen. Liegt er schon in der Mediathek (gleiche ISRC oder Artist, Titel und Dauer), wird nur
das Exemplar um Händler und Kaufdatum ergänzt, wenn diese fehlen.

Bandcamp liefert Alben als ZIP: Archive werden neben sich in einen gleichnamigen Ordner entpackt
(nur Audiodateien und Bilder).

Welche Dateien schon behandelt wurden, steht in einer Datei je Gerät (siehe load_seen): So
kommt ein aus der Mediathek gelöschter Kauf nicht beim nächsten Mal wieder.
"""
import datetime
import json
import os
import re
import zipfile

from importer import AUDIO_SUFFIXES, collect_audio_files
from models import Copy

SHOPS = (("beatport", "Beatport"), ("bandcamp", "Bandcamp"), ("tidal", "Tidal"))
SHOP_NAMES = dict(SHOPS)
SETTING = "purchase_folders"          # {Shop: Ordner}
AUTO_SETTING = "purchase_auto"        # beim Start übernehmen
IMAGE_SUFFIXES = ("jpg", "jpeg", "png")
DURATION_TOLERANCE = 3                # Sekunden: gleicher Track schon in der Mediathek


# ---------- Zustand ----------
def load_seen(path):
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return set()
    seen = data.get("seen") if isinstance(data, dict) else None
    return {p for p in seen if isinstance(p, str)} if isinstance(seen, list) else set()


def save_seen(path, seen):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump({"seen": sorted(seen)}, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def folders_from(settings):
    """[(Shop, Ordner)] der eingetragenen und vorhandenen Download-Ordner."""
    raw = settings.get(SETTING)
    raw = raw if isinstance(raw, dict) else {}
    out = []
    for key, _name in SHOPS:
        folder = raw.get(key)
        if isinstance(folder, str) and folder.strip() and os.path.isdir(os.path.expanduser(folder)):
            out.append((key, os.path.expanduser(folder.strip())))
    return out


# ---------- Suchen ----------
def _safe_members(archive, target):
    """Einträge eines ZIP, die nach target entpackt werden dürfen (keine Pfade nach außen)."""
    root = os.path.realpath(target)
    for info in archive.infolist():
        if info.is_dir():
            continue
        suffix = info.filename.rsplit(".", 1)[-1].lower() if "." in info.filename else ""
        if suffix not in AUDIO_SUFFIXES and suffix not in IMAGE_SUFFIXES:
            continue
        dest = os.path.realpath(os.path.join(target, info.filename))
        if dest.startswith(root + os.sep):
            yield info


def extract_zip(path):
    """Entpackt ein Album-ZIP in einen Ordner neben dem Archiv. Gibt den Ordner zurück (None,
    wenn das Archiv defekt ist oder keine Audiodateien enthält)."""
    target = os.path.splitext(path)[0]
    try:
        with zipfile.ZipFile(path) as archive:
            members = list(_safe_members(archive, target))
            if not any(m.filename.rsplit(".", 1)[-1].lower() in AUDIO_SUFFIXES for m in members):
                return None
            for member in members:
                archive.extract(member, target)
    except (OSError, zipfile.BadZipFile, RuntimeError):     # RuntimeError: verschlüsselt
        return None
    return target


def find_new(folders, seen):
    """Neue Dateien: [(Shop, Pfad)] und noch nicht entpackte ZIPs [(Shop, Pfad)]."""
    files, zips = [], []
    for shop, folder in folders:
        for current, dirs, names in os.walk(folder):
            dirs[:] = sorted(d for d in dirs if not d.startswith("."))
            for name in sorted(names):
                path = os.path.join(current, name)
                if path in seen or name.startswith("."):
                    continue
                if name.lower().endswith(".zip"):
                    zips.append((shop, path))
        for path in collect_audio_files([folder]):
            if path not in seen:
                files.append((shop, path))
    return files, zips


# ---------- Zuordnen ----------
_MIX = re.compile(r"\s*[\(\[](original mix|original)[\)\]]\s*$", re.IGNORECASE)


def _key(text):
    text = _MIX.sub("", text or "")
    return re.sub(r"\W+", " ", text.casefold()).strip()


def same_song(a, b):
    """Artist und Titel gleich (ohne „(Original Mix)“, Groß-/Kleinschreibung, Satzzeichen)."""
    return bool(_key(a.title)) and _key(a.title) == _key(b.title) and _key(a.artist) == _key(b.artist)


def find_wanted(track, candidates):
    """Der gesuchte Track zu einem gekauften (ISRC vor Artist und Titel) oder None."""
    if track.isrc:
        for other in candidates:
            if other.isrc == track.isrc:
                return other
    matches = [other for other in candidates if not (other.isrc and track.isrc) and same_song(track, other)]
    return matches[0] if len(matches) == 1 else None


def find_existing(track, library_tracks):
    """Derselbe Track schon in der Mediathek (mit Datei): gleiche ISRC, sonst Artist, Titel und
    ungefähr gleiche Dauer."""
    for other in library_tracks:
        if not other.path:
            continue
        if track.isrc and other.isrc:
            if track.isrc == other.isrc:
                return other
            continue
        if same_song(track, other) and track.duration and other.duration and \
                abs(track.duration - other.duration) <= DURATION_TOLERANCE:
            return other
    return None


def purchase_date(path):
    try:
        return datetime.date.fromtimestamp(os.path.getmtime(path)).isoformat()
    except OSError:
        return datetime.date.today().isoformat()


def purchase_copy(track, shop, date):
    """Exemplar „File“ im Besitz aus dem Kauf (Label und Katalognummer aus den Tags)."""
    tagged = track.copies[0] if track.copies else Copy()
    return Copy(format="file", status="owned", merchant=SHOP_NAMES.get(shop, shop),
                date_purchased=date, label=tagged.label, catalog_number=tagged.catalog_number,
                date_released=tagged.date_released)


FILL_FIELDS = ("album", "album_artist", "artists", "genre", "number", "disc", "bpm", "musical_key",
               "duration", "year", "isrc", "cover")


def fulfil(wanted, bought, shop, date):
    """Macht aus dem gesuchten Track den gekauften: Datei und fehlende Angaben übernehmen,
    gesuchte Exemplare „File“ werden zum Kauf (andere gesuchte Formate bleiben)."""
    wanted.path = bought.path
    wanted.origin = bought.origin
    for name in FILL_FIELDS:
        if not getattr(wanted, name) and getattr(bought, name):
            setattr(wanted, name, getattr(bought, name))
    copies = [c for c in wanted.copies if not (c.status == "wanted" and c.format == "file")]
    wanted.copies = copies + [purchase_copy(bought, shop, date)]
    wanted.update_summary()


def complete(existing, shop, date):
    """Ergänzt beim schon vorhandenen Track Händler und Kaufdatum des Exemplars „File“, wenn sie
    fehlen. Gibt True zurück, wenn sich etwas geändert hat."""
    for copy in existing.copies:
        if copy.format == "file" and copy.status == "owned":
            if copy.merchant or copy.date_purchased:
                return False
            copy.merchant = SHOP_NAMES.get(shop, shop)
            copy.date_purchased = date
            existing.update_summary()
            return True
    return False
