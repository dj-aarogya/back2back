"""Einstellungen in eine Datei schreiben und aus einer Datei übernehmen (ohne GTK; Fenster: settingsdialog.py).

Die Datei ist JSON: {"program": "back2back", "type": "settings", "format": 1, "created": …,
"settings": {Gruppe: {Einstellung: Wert}}}. Geschrieben wird nur, was in GROUPS steht. Alles andere bleibt auf dem
Gerät (LOCAL): Anmeldungen und Schlüssel, Fenstergrößen, Audiogerät und Merkposten der Abgleiche.

null heißt: nicht gesetzt, es gilt die Vorgabe. Beim Übernehmen fällt die Einstellung dann auf die Vorgabe zurück,
außer in den Gruppen aus KEEP: Ein dort nicht eingetragener Ordner löscht den hiesigen nicht.
Pfade im Benutzerordner stehen als „~/…“ in der Datei und passen so auch auf einem anderen Rechner.

Übernehmen: read(Datei) -> plan(Werte, Einstellungen) -> apply(Einstellungen, plan, Gruppen).
"""
import datetime
import json
import math
import os
import re
from dataclasses import dataclass, field

import fieldsources
import inventory

FORMAT = 1
PREFIX = "einstellungen-"                          # Stand vor dem Übernehmen, im Ordner backups/


class SettingsError(Exception):
    """Die Datei lässt sich nicht verwenden; der Text ist für den Nutzer."""


# ---------- Prüfungen: passt der Wert zur Einstellung? ----------
def _flag(value):
    return isinstance(value, bool)


def _number(low, high):
    return lambda v: isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and low <= v <= high


def _text(value):
    return isinstance(value, str)


def _choice(*known):
    return lambda v: isinstance(v, str) and v in known


def _texts(value):
    return isinstance(value, list) and all(isinstance(v, str) for v in value)


def _text_lists(value):
    return isinstance(value, dict) and all(_texts(v) for v in value.values())


def _table(value):
    return isinstance(value, dict)


def _text_table(value):
    return isinstance(value, dict) and all(isinstance(v, str) for v in value.values())


def _columns(value):
    return isinstance(value, list) and all(isinstance(v, dict) for v in value)


def _track_table(value):
    return (isinstance(value, dict) and isinstance(value.get("widths") or {}, dict)
            and all(_texts(value.get(k, [])) for k in ("hidden", "order", "expand", "filters")))


def _unit_table(value):
    return (isinstance(value, dict) and isinstance(value.get("widths") or {}, dict)
            and all(_texts(value.get(k, [])) for k in ("columns", "order")))


def _templates(value):
    return (isinstance(value, dict) and all(
        isinstance(v, dict) and _columns(v.get("columns", [])) and _number(1, 1000)(v.get("rows", 1))
        for v in value.values()))


def _path(value):                                  # eigene Funktion: an ihr erkennt man die Pfade
    return isinstance(value, str)


def _paths(value):
    return _text_table(value)


_AUTO = _choice("off", "ask", "auto")

# (Gruppe, Titel, Inhalt, {Einstellung: Prüfung})
GROUPS = (
    ("display", "Anzeige", "Erscheinungsbild, Schriftgröße, Farben, Tonart, genutzte Programme, Seitenleiste", {
        "theme": _choice("system", "light", "dark"), "text_scale": _number(50, 300), "tooltips": _text,
        "key_format": _text, "waveform_scheme": _text, "waveform_colors": _texts, "color_names": _text_table,
        "expert_mode": _flag, "used_parts": _texts, "medium": _choice("vinyl", "digital", "both"),
        "hidden_sources": _texts, "hidden_lists": _text_lists, "source_groups": _text_lists, "split_length": _number(10, 5000)}),
    ("tables", "Tabellen", "Spalten, Breiten, Sortierung und Filter der Tracks und des Inventars", {
        "table": _track_table, "browser_filters": _flag, "inventory_view": _unit_table}),
    ("library", "Mediathek und Import", "Umgang mit Dateien, Import-Regeln, Artist-Ausnahmen, Standorte", {
        "reorganize": _flag, "delete_files": _choice("ask", "trash", "keep"), "default_format": _text,
        "save_covers": _flag, "comment_catalog": _flag, "grouping_label": _flag, "artist_exceptions": _texts, "inventory_locations": _texts,
        "import_rules": _text_table, "import_cleanup": _flag, "purchase_auto": _flag, "backup_keep": _number(1, 100)}),
    ("sync", "Abgleich und Export", "Quellen je Feld, Umfang der Abgleiche, Abgleich beim Start", {
        "field_sources": _text_table, "field_ignore": _table,
        "sync_mixxx": _table, "sync_rekordbox": _table, "sync_rekordbox_modes": _text_table, "sync_traktor": _table,
        "sync_traktor_modes": _text_table, "sync_traktor_both": _table, "traktor_both": _flag,
        "sync_itunes_added": _flag, "sync_itunes_playlists": _flag, "sync_itunes_modes": _text_table,
        "sync_discogs_create": _flag, "mp3_offset_ms": _number(0, 1000),
        "mixxx_autosync": lambda v: isinstance(v, bool) or v == "ask", "rekordbox_auto": _AUTO, "traktor_auto": _AUTO, "itunes_auto": _AUTO,
        "navidrome_auto": _choice("off", "start", "changes"), "navidrome_scan": _flag, "navidrome_ratings": _flag,
        "navidrome_ratings_pull": _flag, "navidrome_ratings_push": _flag, "navidrome_playlists": _flag,
        "tidal_pull": _flag, "tidal_push": _flag, "net_audio_down": _flag, "net_audio_up": _flag,
        "navidrome_import": _flag, "tidal_wishlist": _flag, "net_audio_sync": _flag, "net_prefer": _text,
        "export_copy": _flag, "export_sync": _flag, "itunes_export_auto": _flag}),
    ("deck", "Decks", "Laden, Raster, Loops, Ansicht", {
        "deck_autoplay": _text, "deck_snap": _flag, "deck_analyze_key": _flag, "deck_loop_beats": _number(0, 1024),
        "two_decks": _flag, "decks_minimized": _flag, "deck_zoom": _number(0.1, 600), "deck_remaining": _flag}),
    ("labels", "Etiketten", "Spalten, Papier und eigene Vorlagen", {
        "label_mode": _text, "label_columns": _columns, "label_album_columns": _columns, "label_templates": _templates,
        "label_paper_rows": _number(1, 1000), "label_paper_scale": _number(1, 1000), "label_paper_color": _flag,
        "label_uniform": _flag}),
    ("shortcuts", "Tastenkürzel", "alle geänderten Kürzel", {
        "shortcuts": _text_lists}),
    ("services", "Zugänge", "Adresse und Benutzer von Navidrome, Client-ID von Tidal; ohne Passwörter und Anmeldungen", {
        "navidrome_url": _text, "navidrome_user": _text, "tidal_client_id": _text, "tidal_redirect": _text}),
    ("paths", "Ordner und Dateien", "Basis-Pfad, Import-Ordner, Dateien der DJ-Programme, Netzwerk", {
        "library_folder": _path, "copy_on_import": _flag, "import_folder": _path, "purchase_folders": _paths,
        "vinyl_recordings_folder": _path, "mixxx_db": _path, "rekordbox_xml": _path, "traktor_nml": _path,
        "itunes_xml": _path, "discogs_csv": _path, "net_folder": _path, "net_audio": _path, "export_folder": _path,
        "playlist_export_folder": _path, "playlist_export_paths": _text, "playlist_export_from": _text,
        "playlist_export_to": _text, "itunes_export_folder": _path}),
)
CHECKS = {key: check for _g, _t, _i, checks in GROUPS for key, check in checks.items()}
KEEP = ("services", "paths")                       # „nicht gesetzt“ in der Datei lässt den hiesigen Wert stehen
MERGED = ("inventory_locations", "label_templates")     # kommen zu den hiesigen dazu
# Zugangsdaten: dürfen nie in eine Datei
SECRET = ("discogs_token", "navidrome_auth")
# Bleibt auf dem Gerät (Merkposten, Fenster, Audio); tests/test_settingsfile.py prüft, dass keine Einstellung fehlt
LOCAL = SECRET + (
    "window", "sidebar_width", "browser_height", "collapsed_sources", "volume", "muted", "audio_device",
    "audio_latency", "deck_tempo", "net_device", "setup_done", "grid_check", "field_sources_conflicts",
    "field_sources_backup", "rekordbox_xml_mtime", "traktor_nml_mtime", "itunes_xml_mtime", "mixxx_marks",
    "traktor_marks", "export_marks", "playlist_export_marks", "itunes_export_marks",
    "itunes_export_clean", "itunes_export_error",
    "navidrome_marks", "navidrome_owned",
    "navidrome_folder", "tidal_marks", "tidal_skip", "tidal_keep", "tidal_pushed")


# ---------- Pfade ----------
def short_path(path):
    """Ein Pfad im Benutzerordner als „~/…“ (mit Schrägstrichen, auch unter Windows), sonst unverändert."""
    home = os.path.expanduser("~")
    try:
        inside = path and os.path.isabs(path) and os.path.commonpath([path, home]) == os.path.normpath(home)
    except ValueError:                             # anderes Laufwerk
        inside = False
    if not inside or os.path.normpath(path) == os.path.normpath(home):
        return "~" if inside else path
    return "~/" + os.path.relpath(path, home).replace(os.sep, "/")


def full_path(path):
    if path == "~" or path.startswith("~/"):
        return os.path.join(os.path.expanduser("~"), *[p for p in path[2:].split("/") if p])
    return path


# ---------- Schreiben ----------
def collect(settings, groups=None):
    """{Gruppe: {Einstellung: Wert}} für die Datei; groups: nur diese Gruppen (None = alle)."""
    # die Quellen, wie sie gelten: Solange nichts gewählt ist, leitet jedes Gerät sie aus seinem Stand ab
    table, ignore, _conflicts = fieldsources.load(settings)
    settings = {**settings, **fieldsources.dump(table, ignore)}
    out = {}
    for group, _title, _info, checks in GROUPS:
        if groups is not None and group not in groups:
            continue
        values = out[group] = {}
        for key, check in checks.items():
            value = settings.get(key)
            if value is not None and not check(value):
                value = None                       # unbrauchbar gespeichert: gilt auch hier nicht
            elif check is _path:
                value = short_path(value) if value else None
            elif check is _paths and value:
                value = {name: short_path(path) for name, path in value.items()}
            elif key == "navidrome_url" and value:
                value = re.sub(r"^(\w+://)?[^/@]*@", r"\1", value)      # Name und Passwort in der Adresse
            values[key] = value
    return out


def write(path, settings, groups=None):
    """Schreibt die Einstellungen nach path (erst daneben, dann umbenannt)."""
    data = {"program": "back2back", "type": "settings", "format": FORMAT,
            "created": datetime.datetime.now().isoformat(timespec="seconds"), "settings": collect(settings, groups)}
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2, allow_nan=False)
        fh.write("\n")
    os.replace(tmp, path)


def file_name():
    return f"back2back-einstellungen-{datetime.date.today().isoformat()}.json"


def keep_before(folder, settings, keep):
    """Der Stand vor dem Übernehmen als Datei in folder; die ältesten über keep hinaus fallen weg."""
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, f"{PREFIX}{datetime.datetime.now():%Y%m%d-%H%M%S}.json")
    write(path, settings)
    for old in sorted(f for f in os.listdir(folder) if f.startswith(PREFIX) and f.endswith(".json"))[:-max(1, keep)]:
        try:
            os.remove(os.path.join(folder, old))
        except OSError:
            pass
    return path


# ---------- Lesen ----------
def read(path):
    """{Einstellung: Wert oder None} aus einer Datei; SettingsError, wenn sie keine von Back2Back ist."""
    try:
        with open(path, encoding="utf-8-sig") as fh:
            data = json.load(fh)
    except OSError as err:
        raise SettingsError(f"Die Datei lässt sich nicht lesen: {err.strerror or err}") from err
    except (ValueError, RecursionError) as err:
        raise SettingsError("Das ist keine Einstellungsdatei von Back2Back.") from err
    if not isinstance(data, dict) or data.get("program") != "back2back" or data.get("type") != "settings" \
            or not isinstance(data.get("settings"), dict):
        raise SettingsError("Das ist keine Einstellungsdatei von Back2Back.")
    if not isinstance(data.get("format"), int) or data["format"] > FORMAT:
        raise SettingsError("Die Datei stammt aus einer neueren Version von Back2Back.")
    # die Zuordnung zu Gruppen macht dieses Programm; Unbekanntes und Unpassendes wird übergangen
    return {key: value for values in data["settings"].values() if isinstance(values, dict)
            for key, value in values.items() if key in CHECKS and (value is None or CHECKS[key](value))}


@dataclass
class Group:
    """Was eine Gruppe der Datei hier ändern würde."""
    key: str
    title: str
    info: str
    changes: dict = field(default_factory=dict)    # {Einstellung: neuer Wert, None = Vorgabe}
    missing: list = field(default_factory=list)    # Pfade, die es auf diesem Gerät nicht gibt (bleiben weg)


def _merge(key, here, new):
    if key == "inventory_locations":
        return inventory.locations([], (here if _texts(here) else []) + new)
    return {**(here if isinstance(here, dict) else {}), **new}


def plan(values, settings):
    """[Group] für alles, was in der Datei (values, siehe read) steht; settings bleibt unverändert."""
    groups = []
    for key, title, info, checks in GROUPS:
        group = Group(key, title, info)
        found = False
        for name, check in checks.items():
            if name not in values:
                continue
            found = True
            value, here = values[name], settings.get(name)
            if value is None and (key in KEEP or name in MERGED):
                continue
            if check is _path and value is not None:
                value = full_path(value)
                if not os.path.exists(value):
                    group.missing.append(value)
                    continue
            elif check is _paths and value is not None:
                known = {n: full_path(p) for n, p in value.items()}
                group.missing += [p for p in known.values() if not os.path.exists(p)]
                value = {**(here if isinstance(here, dict) else {}),
                         **{n: p for n, p in known.items() if os.path.exists(p)}}
            elif name in MERGED:
                value = _merge(name, here, value)
            if value != here and not (here is None and value in ([], {}, "")):
                group.changes[name] = value
        # „in den Basis-Pfad kopieren“ gehört zum Basis-Pfad der Datei: ohne ihn bleibt es, wie es hier ist
        folder = values.get("library_folder")
        if not folder or full_path(folder) in group.missing:
            group.changes.pop("copy_on_import", None)
        if found:
            groups.append(group)
    return groups


def apply(settings, groups, chosen=None):
    """Übernimmt die Gruppen aus chosen (Schlüssel, None = alle) in settings."""
    changes = {}
    for group in groups:
        if chosen is None or group.key in chosen:
            changes.update(group.changes)
    if any(changes.get(k, settings.get(k)) != settings.get(k) for k in ("navidrome_url", "navidrome_user")):
        settings.pop("navidrome_auth", None)       # gehört zum bisherigen Server, der neue bekommt sie nicht
    if "field_sources" in changes:
        settings["field_sources_conflicts"] = {}
    for key, value in changes.items():
        if value is None:
            settings.pop(key, None)
        else:
            settings[key] = value
    return changes
