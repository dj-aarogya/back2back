"""Vinyl-Aufnahmen aus einem Ordner übernehmen (eigene Digitalisierungen von Platten).

In den Einstellungen kann ein Vinyl-Aufnahmeordner stehen. Neue Audiodateien dort werden so
übernommen (Zuordnung nach Artist und Titel wie bei den Käufen, siehe purchases.same_song):
- Gibt es genau einen passenden Track mit Vinyl-Exemplar und ohne Datei (etwa aus „Vinyl →
  Nicht digitalisiert“), bekommt er die Aufnahme als Datei. Fehlende Angaben kommen aus den Tags;
  ein gesuchtes Vinyl-Exemplar wird zum Exemplar im Besitz.
- Hat ein passender Track schon eine Datei (z. B. den Download zur Platte), gibt es mehrere
  Kandidaten oder passt ein Track ohne Vinyl-Exemplar, wird die Aufnahme übersprungen; die
  Tracks kommen in die Liste „Abgleich → Vinyl-Aufnahmen → Unklar zugeordnet“.
- Passt nichts, wird die Aufnahme ein neuer Track mit einem Vinyl-Exemplar im Besitz (Label,
  Kat.-Nr. und Erscheinungsdatum aus den Tags, Kaufdatum leer).

Der Dateiname wird nicht ausgewertet: Aufnahmen sollten vorher Tags (Artist, Titel, Album …)
bekommen. Welche Dateien schon behandelt wurden, steht in einer Datei je Gerät (wie bei den
Käufen, purchases.load_seen).
"""
import os

from importer import collect_audio_files
from models import Copy
from purchases import FILL_FIELDS, same_song

SETTING = "vinyl_recordings_folder"
SYNC_KIND = "recordings"             # Eintrag unter „Abgleich“ (externalsync.IMPORT_FOLDERS)
TAG_HINT = ("Tipp: Aufnahmen vorher mit Tags versehen (mindestens Artist und Titel, am besten "
            "auch Album und Track-Nr.). Den Dateinamen wertet Back2Back nicht aus; ohne Tags "
            "lassen sich Aufnahmen keiner Platte zuordnen.")


def folder_from(settings):
    """Der eingetragene und vorhandene Aufnahmeordner oder ""."""
    folder = settings.get(SETTING)
    if isinstance(folder, str) and folder.strip():
        folder = os.path.expanduser(folder.strip())
        if os.path.isdir(folder):
            return folder
    return ""


def find_new(folder, seen):
    """Neue Audiodateien im Ordner (rekursiv, ohne versteckte)."""
    return [path for path in collect_audio_files([folder]) if path not in seen]


def has_vinyl(track):
    return any(c.format == "vinyl" and c.status in ("owned", "wanted") for c in track.copies)


def decide(track, library_tracks):
    """Was mit einer neuen Aufnahme geschieht: ("attach", Track), ("skip", [Tracks]) oder
    ("new", None). library_tracks: alle Tracks, auch die in diesem Lauf neu angelegten."""
    matches = [other for other in library_tracks if other is not track and same_song(track, other)]
    if not matches:
        return "new", None
    candidates = [m for m in matches if not m.path and has_vinyl(m)]
    if len(candidates) == 1 and len(matches) == 1:
        return "attach", candidates[0]
    return "skip", matches


def attach(target, recording):
    """Die Aufnahme wird die Datei von target: Pfad, fehlende Angaben; ein gesuchtes
    Vinyl-Exemplar wird zum Exemplar im Besitz (ohne Kaufdatum)."""
    target.path = recording.path
    target.origin = recording.origin
    for name in FILL_FIELDS:
        if not getattr(target, name) and getattr(recording, name):
            setattr(target, name, getattr(recording, name))
    vinyl = [c for c in target.copies if c.format == "vinyl"]
    if not any(c.status == "owned" for c in vinyl):
        wanted = next((c for c in vinyl if c.status == "wanted"), None)
        if wanted is not None:
            wanted.status = "owned"
    target.update_summary()


def vinyl_copy(recording):
    """Exemplar „Vinyl“ im Besitz für eine neue Aufnahme (Label, Kat.-Nr., Erscheinungsdatum aus
    den Tags; kein Kaufdatum)."""
    tagged = recording.copies[0] if recording.copies else Copy()
    return Copy(format="vinyl", status="owned", label=tagged.label,
                catalog_number=tagged.catalog_number, date_released=tagged.date_released)


def untagged(track):
    """Ohne Artist: der Titel kam vermutlich nur aus dem Dateinamen."""
    return not track.artist
