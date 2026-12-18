"""Sammelliste: physische Exemplare zusammentragen (wie ein Warenkorb), dann gemeinsam abgeben
oder bearbeiten.

Ein physisches Exemplar (eine LP, eine CD …) steht als eigener Exemplar-Eintrag an jedem Track
des Albums. Eine Zeile der Sammelliste ist deshalb ein Album-Exemplar:
- Album: Album-Interpret (sonst, ohne Albumnamen, der Interpret) und Albumname; ein Track ohne
  Album ist sein eigenes Album (wie bei den Album-Etiketten).
- Exemplar: Format plus Label, Katalognummer und Erscheinungsdatum. Hat ein Track mehrere
  gleiche Exemplare (zwei gleiche LPs), gehören jeweils das erste, zweite … zusammen; „Anzahl“
  einer Zeile sagt, wie viele davon gemeint sind.

Files gibt es hier nicht (verkaufen lassen sie sich nicht; verlorene pflegt der Trackeditor).
Ein Verkaufswert gilt je Album-Exemplar und steht gleich an allen seinen Tracks; Summen zählen
ihn einmal je Album-Exemplar.

Gespeichert in der Einstellung SETTING als Liste von dicts (siehe entries). Mit SHARED_SETTING
teilt der Netzwerk-Abgleich die Liste mit den anderen Geräten (netsync).
"""
from models import FORMATS, split_amount

SETTING = "collection_list"
SHARED_SETTING = "collection_shared"      # Experteneinstellung: im Netzwerk teilen
PHYSICAL_FORMATS = [(k, label) for k, label in FORMATS if k != "file"]
_PHYSICAL = {k for k, _l in PHYSICAL_FORMATS}
KEY_FIELDS = ("artist", "album", "format", "label", "catalog_number", "released")


# ---------- Alben und Album-Exemplare ----------
def album_key(track):
    name = track.album or track.title or ""
    artist = track.album_artist or ("" if track.album else track.artist) or ""
    return artist.casefold(), name.casefold()


def album_groups(tracks):
    """{Albumschlüssel: [Tracks]} in Mediathek-Reihenfolge."""
    groups = {}
    for track in tracks:
        groups.setdefault(album_key(track), []).append(track)
    return groups


def album_title(tracks):
    """(Interpret, Album) zum Anzeigen."""
    first = tracks[0]
    artists = {t.artist.casefold() for t in tracks if t.artist}
    artist = first.album_artist or (first.artist if len(artists) <= 1 else "Various Artists")
    return artist, first.album or first.title or ""


def copy_signature(copy):
    return (copy.format, copy.label.strip().casefold(), copy.catalog_number.strip().casefold(),
            copy.date_released or "")


def entry_key(entry):
    return tuple(entry[k] for k in KEY_FIELDS)


def _matching(track, entry):
    sig = (entry["format"], entry["label"], entry["catalog_number"], entry["released"])
    return [c for c in track.copies if c.status == "owned" and copy_signature(c) == sig]


def available(group, entry):
    """Wie viele gleiche Album-Exemplare es im Besitz gibt (das Maximum über die Tracks)."""
    return max((len(_matching(t, entry)) for t in group), default=0)


def units(group, entry):
    """[[Exemplare des 1. Album-Exemplars an allen Tracks], [… des 2.], …] bis count."""
    per_track = [_matching(t, entry) for t in group]
    return [[copies[k] for copies in per_track if k < len(copies)] for k in range(entry["count"])
            if any(k < len(copies) for copies in per_track)]


# ---------- Einträge ----------
def entries(settings):
    """Die gültigen Einträge der Sammelliste (Kopie)."""
    out = []
    for raw in settings.get(SETTING) or []:
        if not isinstance(raw, dict) or raw.get("format") not in _PHYSICAL \
                or not all(isinstance(raw.get(k, ""), str) for k in KEY_FIELDS):
            continue
        try:
            count = max(int(raw.get("count") or 1), 1)
        except (TypeError, ValueError):
            count = 1
        value = raw.get("value")
        value = float(value) if isinstance(value, (int, float)) and value >= 0 else None
        entry = {k: raw.get(k, "") for k in KEY_FIELDS}
        entry.update(count=count, value=value)
        out.append(entry)
    return out


def find(items, key):
    return next((e for e in items if entry_key(e) == key), None)


def add(items, track, fmt, groups):
    """Ein Album-Exemplar des Albums von track im Format fmt mehr: das erste Exemplar des Tracks,
    von dem noch nicht alle auf der Liste stehen. True, wenn sich etwas änderte."""
    akey = album_key(track)
    group = groups.get(akey, [track])
    for copy in track.copies:
        if copy.status != "owned" or copy.format != fmt:
            continue
        sig = copy_signature(copy)
        entry = find(items, akey + sig)
        if entry is None:
            items.append(dict(zip(KEY_FIELDS, akey + sig), count=1, value=None))
            return True
        if entry["count"] < available(group, entry):
            entry["count"] += 1
            return True
    return False


def add_tracks(items, tracks, fmt, library_tracks):
    """Für markierte Tracks: je Album höchstens ein Album-Exemplar mehr. Gibt die Zahl zurück."""
    groups = album_groups(library_tracks)
    done, added = set(), 0
    for track in tracks:
        if album_key(track) in done:
            continue
        if add(items, track, fmt, groups):
            done.add(album_key(track))
            added += 1
    return added


def prune(items, library_tracks):
    """Einträge ohne passendes Exemplar im Besitz fallen weg, Anzahlen werden auf das
    Vorhandene begrenzt. Gibt die bereinigte Liste zurück."""
    groups = album_groups(library_tracks)
    out = []
    for entry in items:
        n = available(groups.get((entry["artist"], entry["album"]), []), entry)
        if n:
            out.append(dict(entry, count=min(entry["count"], n)))
    return out


def resolve(items, library_tracks):
    """[(Eintrag, Tracks des Albums, [[Exemplare je Album-Exemplar]])]."""
    groups = album_groups(library_tracks)
    out = []
    for entry in items:
        group = groups.get((entry["artist"], entry["album"]), [])
        found = units(group, entry)
        if found:
            out.append((entry, group, found))
    return out


def copy_count(items):
    """Anzahl der Album-Exemplare."""
    return sum(e["count"] for e in items)


def total_value(items):
    """Summe der eingetragenen Verkaufswerte (einmal je Album-Exemplar)."""
    return sum(e["value"] * e["count"] for e in items if e["value"] is not None)


def dispose_plan(resolved, status, date, rest=None, note=""):
    """[(Exemplar, Werte für Copy.apply)] zum Abgeben. Zeilen mit eigenem Verkaufswert behalten
    ihn; rest (Betrag oder None) wird beim Verkauf auf die Album-Exemplare ohne Wert aufgeteilt.
    Der Wert eines Album-Exemplars steht an allen seinen Tracks."""
    without = [unit for entry, _g, found in resolved if entry["value"] is None for unit in found]
    shares = dict(zip(map(id, without), split_amount(rest, len(without)))) \
        if rest is not None and status == "sold" else {}
    out = []
    for entry, _group, found in resolved:
        for unit in found:
            amount = entry["value"] if entry["value"] is not None else shares.get(id(unit))
            for copy in unit:
                change = {"status": status, "date_gone": date}
                if status == "sold" and amount is not None:
                    change["sale_value"] = amount
                if note:
                    change["note"] = f"{copy.note}; {note}" if copy.note else note
                out.append((copy, change))
    return out
