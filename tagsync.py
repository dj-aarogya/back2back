"""Tags der Audiodateien neu einlesen (ohne GTK; Vorschau in syncdialog.py, Regeln in fieldsources.py).

Beim Import liest importer.read_tags die Tags einmal. Hier kommen sie später noch einmal herein, als
Quelle „Datei-Tags“ wie Rekordbox oder iTunes. Geschrieben wird in die Dateien nichts.

Für die ganze Mediathek werden nur Dateien gelesen, die seit dem letzten Mal anders sind
(Änderungszeit oder Größe). Der Stand liegt je Gerät in einer eigenen Datei: {"rules": Regeln,
"files": {Track-uid: [Änderungszeit, Größe]}}. Haben sich die Regeln für die Datei-Tags geändert
(Hauptquelle, Ausnahmen, Katalognummer aus dem Kommentar), zählt er nicht mehr.
"""
import json
import os

import externalsync as ex
import fieldsources
import importer

SOURCE = fieldsources.FILE_TAGS


def rules(settings):
    """Die Einstellungen, von denen abhängt, was aus den Tags übernommen wird."""
    policy = fieldsources.Policy(settings, SOURCE)
    return {"primary": sorted(f for f, s in policy.table.items() if s == SOURCE),
            "ignored": sorted(policy.ignored_names()), "catalog": bool(importer.COMMENT_AS_CATALOG)}


def load_state(path, settings):
    """{uid: [Änderungszeit, Größe]} des letzten Mals; leer, wenn sich die Regeln geändert haben."""
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict) or data.get("rules") != rules(settings):
        return {}
    return data["files"] if isinstance(data.get("files"), dict) else {}


def save_state(path, settings, files):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump({"rules": rules(settings), "files": files}, fh)
    os.replace(tmp, path)


def _stamp(path):
    try:
        st = os.stat(path)
    except OSError:
        return None
    return [st.st_mtime_ns, st.st_size]


def record(rid, path):
    """Die Tags einer Datei als externalsync.Record. OSError/ValueError, wenn sie nicht lesbar ist."""
    props = importer.read_tags(path, strict=True)[0]
    formats = props.get("formats") or []
    names = ("title", "artist", "album", "album_artist", "artists", "genre", "number", "disc", "compilation",
             "rating", "year", "isrc", "comment", "tags", "label", "catalog_number", "date_released")
    return ex.Record(SOURCE, rid, path=path, key=props.get("musical_key", ""),
                     composer=formats[0] if formats else "", sort_composer=formats[1] if len(formats) > 1 else "",
                     **{n: props[n] for n in names if n in props})


def read(entries, state=None, progress=None, cancelled=None):
    """Liest die Tags. entries: [(Track-id, uid, Pfad)]; state: load_state() oder None (alle lesen).
    Gibt ({Track-id: Record}, {uid: Stand der Datei}, Zahl unveränderter, [Probleme]) zurück; bei
    Abbruch None. Läuft im Hintergrund, ändert nichts an den Tracks."""
    records, stamps, unchanged, problems = {}, {}, 0, []
    for number, (tid, uid, path) in enumerate(entries):
        if cancelled is not None and cancelled():
            return None
        if progress is not None:
            progress(f"{number + 1} von {len(entries)}: {os.path.basename(path)}", number / max(len(entries), 1))
        stamp = _stamp(path)
        if stamp is None:
            problems.append(f"Datei fehlt: {path}")
            continue
        if state is not None and state.get(uid) == stamp:
            unchanged += 1
            continue
        try:
            records[tid] = record(tid, path)
            stamps[uid] = stamp
        except (OSError, ValueError) as err:
            problems.append(f"Nicht lesbar: {path} ({err})")
    return records, stamps, unchanged, problems
