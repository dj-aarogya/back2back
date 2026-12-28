"""Aufnahmen übernehmen: eigene Digitalisierungen von Vinyl, CD und Tape aus dem Import-Ordner.

Neue Audiodateien in den Unterordnern für Tonträger (siehe importfolder.py) werden so
übernommen (Zuordnung nach Artist und Titel wie bei den Käufen, siehe purchases.same_song):
- Gibt es genau einen passenden Track mit einem Exemplar dieses Formats und ohne Datei (etwa aus
  „Vinyl → Nicht digitalisiert“), bekommt er die Aufnahme als Datei. Fehlende Angaben kommen aus
  den Tags; ein gesuchtes Exemplar wird zum Exemplar im Besitz.
- Hat ein passender Track schon eine Datei (z. B. den Download zur Platte), gibt es mehrere
  Kandidaten oder passt ein Track ohne Exemplar dieses Formats, wird die Aufnahme übersprungen; die
  Tracks kommen in die Liste „Abgleich → Aufnahmen → Unklar zugeordnet“.
- Passt nichts, wird die Aufnahme ein neuer Track mit einem Exemplar im Besitz (Label,
  Kat.-Nr. und Erscheinungsdatum aus den Tags, Kaufdatum leer).

Der Dateiname wird nicht ausgewertet: Aufnahmen sollten vorher Tags (Artist, Titel, Album …)
bekommen.
"""
from models import Copy
from purchases import FILL_FIELDS, same_song

SETTING = "vinyl_recordings_folder"  # eigener Ordner aus früheren Fassungen
SYNC_KIND = "recordings"             # Eintrag unter „Abgleich“ (externalsync.IMPORT_FOLDERS)
TAG_HINT = ("Tipp: Aufnahmen vorher mit Tags versehen (mindestens Artist und Titel, am besten "
            "auch Album und Track-Nr.). Den Dateinamen wertet Back2Back nicht aus; ohne Tags "
            "lassen sich Aufnahmen nichts zuordnen.")


def has_format(track, fmt):
    return any(c.format == fmt and c.status in ("owned", "wanted") for c in track.copies)


def decide(track, library_tracks, fmt="vinyl", taken=()):
    """Was mit einer neuen Aufnahme geschieht: ("attach", Track), ("skip", [Tracks]) oder
    ("new", None). library_tracks: alle Tracks, auch die in diesem Lauf neu angelegten.
    fmt: Tonträger; taken: Tracks, die in diesem Lauf schon eine Datei bekommen."""
    matches = [other for other in library_tracks if other is not track and same_song(track, other)]
    if not matches:
        return "new", None
    candidates = [m for m in matches if not m.path and has_format(m, fmt) and m not in taken]
    if len(candidates) == 1 and len(matches) == 1:
        return "attach", candidates[0]
    return "skip", matches


def attach(target, recording, fmt="vinyl"):
    """Die Aufnahme wird die Datei von target: Pfad, fehlende Angaben; ein gesuchtes
    Exemplar dieses Formats wird zum Exemplar im Besitz (ohne Kaufdatum)."""
    target.path = recording.path
    target.origin = recording.origin
    for name in FILL_FIELDS:
        if not getattr(target, name) and getattr(recording, name):
            setattr(target, name, getattr(recording, name))
    copies = [c for c in target.copies if c.format == fmt]
    if not any(c.status == "owned" for c in copies):
        wanted = next((c for c in copies if c.status == "wanted"), None)
        if wanted is not None:
            wanted.status = "owned"
    target.update_summary()


def recorded_copy(recording, fmt="vinyl"):
    """Exemplar des Tonträgers im Besitz für eine neue Aufnahme (Label, Kat.-Nr., Erscheinungsdatum aus
    den Tags; kein Kaufdatum)."""
    tagged = recording.copies[0] if recording.copies else Copy()
    return Copy(format=fmt, status="owned", label=tagged.label,
                catalog_number=tagged.catalog_number, date_released=tagged.date_released)


def untagged(track):
    """Ohne Artist: der Titel kam vermutlich nur aus dem Dateinamen."""
    return not track.artist
