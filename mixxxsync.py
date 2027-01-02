"""Abgleich mit Mixxx in beide Richtungen (ohne GTK; das Fenster steckt in mixxxdialog.py).

Tracks werden über den Dateipfad zugeordnet. Je Track und Feld (Tempo/Beatgrid, Tonart, Bewertung,
Farbe, Cues) entscheidet merge3 anhand des Stands nach dem letzten Abgleich (gespeichert in
mixxx-abgleich.json neben der Mediathek, je Track über die feste Kennung uid), welche Seite
geändert hat. Konflikte (beide geändert) gewinnt die gewählte Seite.

Plan und Ausführung sind über ein Backend (Klasse Backend) auch für Traktor nutzbar
(traktorsync.py): Felder, Vergleichswerte, Übernehmen, Schreiben und Pfade kommen von dort.

Playlists: Unsere Playlists (ohne „Abgleich → Mixxx“) erscheinen in Mixxx als Playlists namens
„Ordner / Playlist“; der Abgleich merkt sich, welche Mixxx-Playlist zu welcher gehört, und gleicht
deren Tracks ebenfalls in beide Richtungen ab. Alle anderen Mixxx-Playlists und die Crates landen
schreibgeschützt unter „Abgleich → Mixxx“.
"""
import json
import os
from dataclasses import dataclass, field, replace
from types import SimpleNamespace

import beatgrid
import keys
import merge3
import mixxxdb
import smooth
from merge3 import MISSING, PULL, PUSH
from models import Cue, HOT_CUE_COUNT

FIELDS = [("tempo", "BPM und Beatgrid"), ("key", "Tonart"), ("rating", "Bewertung"),
          ("color", "Farbe"), ("cues", "Hot Cues, Loops und Haupt-Cue")]
FIELD_LABELS = dict(FIELDS)
IMPORT_FOLDER = "Mixxx"                  # Eintrag unter der Source „Abgleich“
CRATES_FOLDER = "Crates"
NAME_SEPARATOR = " / "
TOLERANCE = 0.002                      # Sekunden: Rundung auf Frames ist viel feiner


# ---------- Vergleichbare Werte ----------
def _bar_mod(t, grid_bpm):
    bar = 4 * 60.0 / grid_bpm
    return round(t % bar, 4)


def tempo_value(bpm, grid):
    """Tempo und Raster als vergleichbarer, speicherbarer Wert (None = keines)."""
    if grid:
        if beatgrid.is_dynamic(grid):
            beats = grid["beats"][grid.get("downbeat", 0) % 4:] or grid["beats"]
            return {"beats": [round(t, 4) for t in beats]}
        first = grid["offset"] + (grid.get("downbeat", 0) % 4) * beatgrid.period(grid)
        return {"bpm": round(float(grid["bpm"]), 4), "first": _bar_mod(first, grid["bpm"])}
    if bpm and bpm > 0:
        return {"bpm": round(float(bpm), 2)}
    return None


def _tempo_eq(a, b):
    if not a or not b:
        return not a and not b
    if "beats" in a or "beats" in b:
        x, y = a.get("beats"), b.get("beats")
        return bool(x and y and len(x) == len(y) and all(abs(p - q) < TOLERANCE for p, q in zip(x, y)))
    if abs(a["bpm"] - b["bpm"]) >= (0.01 if "first" not in a or "first" not in b else 0.001):
        return False
    if ("first" in a) != ("first" in b):
        return False
    if "first" in a:
        bar = 4 * 60.0 / a["bpm"]
        d = abs(a["first"] - b["first"]) % bar
        return min(d, bar - d) < TOLERANCE
    return True


def key_value(parsed):
    return keys.name(*parsed, "musical") if parsed else ""


def cues_value(cues):
    """Hot Cues/Loops A–H und Haupt-Cue (frühester Memory-Cue) als vergleichbare Liste."""
    out = []
    for cue in cues:
        if 0 <= cue.slot < HOT_CUE_COUNT:
            loop = cue.kind == "loop" and cue.end is not None and cue.end > cue.start
            out.append({"s": cue.slot, "k": "loop" if loop else "cue", "t": round(cue.start, 4),
                        "e": round(cue.end, 4) if loop else None, "n": cue.name or "",
                        "c": mixxxdb.cue_color(cue)})
    memory = [c for c in cues if c.slot < 0 and c.kind == "cue"]
    if memory:
        out.append({"s": -1, "k": "cue", "t": round(min(c.start for c in memory), 4), "e": None,
                    "n": "", "c": ""})
    return sorted(out, key=lambda c: (c["s"] < 0, c["s"], c["t"]))


def _cues_eq(a, b):
    a, b = a or [], b or []
    if len(a) != len(b):
        return False
    for x, y in zip(a, b):
        if (x["s"], x["k"], x["n"], x["c"].lower()) != (y["s"], y["k"], y["n"], y["c"].lower()):
            return False
        if abs(x["t"] - y["t"]) >= TOLERANCE:
            return False
        if (x["e"] is None) != (y["e"] is None) or (x["e"] is not None and abs(x["e"] - y["e"]) >= TOLERANCE):
            return False
    return True


EQUAL = {"tempo": _tempo_eq, "cues": _cues_eq}


def ours_values(track):
    return {"tempo": tempo_value(track.bpm, track.grid), "key": key_value(keys.parse(track.musical_key)),
            "rating": int(track.rating or 0), "color": track.color or "", "cues": cues_value(track.cues)}


def theirs_values(mt):
    return {"tempo": tempo_value(mt.bpm, mt.grid), "key": key_value(mt.key), "rating": mt.rating,
            "color": mt.color, "cues": cues_value(mt.cues)}


# ---------- Stand des letzten Abgleichs ----------
def load_base(path, db_path):
    """Gespeicherter Stand; leer, wenn er fehlt oder zu einer anderen Mixxx-Datenbank gehört."""
    try:
        with open(path, encoding="utf-8") as fh:
            data = smooth.load_json(fh)
    except (OSError, ValueError):
        return {"db": db_path, "tracks": {}, "playlists": {}}
    if not isinstance(data, dict) or mixxxdb.norm_path(data.get("db", "")) != mixxxdb.norm_path(db_path):
        return {"db": db_path, "tracks": {}, "playlists": {}}
    data.setdefault("tracks", {})
    data.setdefault("playlists", {})
    return data


def save_base(path, base):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(base, fh, ensure_ascii=False)
    os.replace(tmp, path)


def _inside(path, folder, norm=None):
    """Liegt path im Ordner folder (Groß/klein unter Windows egal)?"""
    norm = norm or mixxxdb.norm_path
    a, b = norm(path), norm(folder).rstrip("/")
    return a.startswith(b + "/")


# ---------- Plan ----------
@dataclass
class FieldAction:
    track: object
    mt: object
    field: str
    action: str                          # PULL oder PUSH
    conflict: bool
    ours: object
    theirs: object


@dataclass
class Plan:
    pairs: list = field(default_factory=list)          # (Track, MixxxTrack)
    actions: list = field(default_factory=list)        # FieldAction
    held: list = field(default_factory=list)           # FieldAction, deren Richtung ausgeschaltet ist
    to_mixxx: list = field(default_factory=list)       # Tracks, die in Mixxx neu angelegt werden
    from_mixxx: list = field(default_factory=list)     # MixxxTracks, die in die Mediathek kommen
    missing_files: int = 0                             # Mixxx-Tracks ohne Datei (bleiben außen vor)
    no_file: int = 0                                   # unsere Tracks, deren Datei hier fehlt
    only_mixxx: int = 0                                # Tracks, die nur Mixxx kennt
    pl_create: list = field(default_factory=list)      # (Pfad-Tupel, Track-ids)
    pl_push: list = field(default_factory=list)        # (Pfad-Tupel, Mixxx-id, Track-ids)
    pl_pull: list = field(default_factory=list)        # (Pfad-Tupel, Mixxx-Track-ids)
    pl_delete: list = field(default_factory=list)      # (Pfad-Text, Mixxx-id)
    pl_conflicts: int = 0
    pl_import: list = field(default_factory=list)      # MixxxPlaylist für „Abgleich → Mixxx“
    pl_import_changed: bool = False                    # „Abgleich → Mixxx“ sähe danach anders aus

    def counts(self):
        pull, push, conflicts = {}, {}, 0
        for a in self.actions:
            target = pull if a.action == PULL else push
            target[a.field] = target.get(a.field, 0) + 1
            conflicts += a.conflict
        return pull, push, conflicts

    def has_changes(self):
        return bool(self.actions or self.to_mixxx or self.from_mixxx or self.pl_create
                    or self.pl_push or self.pl_pull or self.pl_delete or self.pl_import_changed)


def plan(library, our_playlists, mdata, base, opts, existing_import=None, backend=None):
    """opts: fields (Menge der abzugleichenden Felder), data_pull, data_push (Felder holen, schicken; Standard ja. Was
    dadurch liegen bleibt, steht in Plan.held und gilt beim nächsten Mal weiter als geändert), prefer ("ours"/"theirs": wer bei Playlists
    gewinnt, die beide Seiten geändert haben), prefer_fields ({Feld: "ours"/"theirs"}, dasselbe je
    Feld, aus fieldsources), create (fehlende
    Tracks in Mixxx anlegen), import (Tracks, die nur Mixxx kennt: "none" = nicht übernehmen,
    "base" = nur solche unter base_folder, dem Basis-Pfad, "all" = alle), playlists (bool).
    our_playlists: [(Pfad-Tupel, [Track-ids], schreibgeschützt?)] ohne „Abgleich → Mixxx“;
    existing_import: Inhalt des Ordners „Abgleich → Mixxx“ (Knoten wie storage) oder None.
    backend: Backend der Gegenseite (Standard: Mixxx)."""
    backend = backend or MIXXX
    result = Plan()
    by_path = {}
    for mt in mdata.tracks.values():
        key = backend.norm_path(mt.location)
        if key not in by_path or by_path[key].deleted:
            by_path[key] = mt
    matched_mixxx = set()
    fields = [f for f, _l in backend.fields if f in opts.get("fields", ())]
    prefer = opts.get("prefer", "ours")
    wanted = {PULL: opts.get("data_pull", True), PUSH: opts.get("data_push", True)}
    for track in library.values():
        if not track.path:
            continue
        mt = by_path.get(backend.norm_path(track.path))
        if mt is None or mt.deleted:
            if opts.get("create"):
                if os.path.isfile(track.path):
                    result.to_mixxx.append(track)
                else:
                    result.no_file += 1
            continue
        matched_mixxx.add(mt.id)
        result.pairs.append((track, mt))
        old = base["tracks"].get(track.uid, {})
        ours, theirs = backend.ours_values(track), backend.theirs_values(mt)
        for name in fields:
            if name in ("tempo", "cues") and not mt.rate:
                continue                                  # Positionen ohne Samplerate unbekannt
            action, conflict = merge3.decide(old.get(name, MISSING), ours[name], theirs[name],
                                             backend.equal.get(name),
                                             opts.get("prefer_fields", {}).get(name, prefer))
            if action:
                (result.actions if wanted[action] else result.held).append(
                    FieldAction(track, mt, name, action, conflict, ours[name], theirs[name]))
    mode = opts.get("import", "none")
    folder = opts.get("base_folder") or ""
    for mt in mdata.tracks.values():
        if mt.id in matched_mixxx or mt.deleted:
            continue
        result.only_mixxx += 1
        if mode == "base" and not (folder and _inside(mt.location, folder, backend.norm_path)):
            continue                                      # z. B. von einem USB-Stick
        if mode not in ("base", "all"):
            continue
        if os.path.isfile(mt.location):
            result.from_mixxx.append(mt)
        else:
            result.missing_files += 1
    if exports(opts) or imports(opts):
        _plan_playlists(result, library, our_playlists, mdata, base, opts)
    if imports(opts):
        ours_of = {mt.id: t.id for t, mt in result.pairs}
        nodes = import_nodes(result.pl_import, ours_of)
        result.pl_import_changed = bool(result.from_mixxx) or nodes != (existing_import or [])
    return result


def exports(opts):
    """Unsere Playlists nach Mixxx (Änderungen in Mixxx an ihnen kommen zurück)."""
    return bool(opts.get("playlists_export", opts.get("playlists")))


def imports(opts):
    """Übrige Mixxx-Playlists und Crates schreibgeschützt nach „Abgleich → Mixxx“."""
    return bool(opts.get("playlists_import", opts.get("playlists")))


def import_nodes(playlists, ours_of):
    """Knoten für „Abgleich → Mixxx“: Mixxx-Playlists, darunter der Ordner „Crates“."""
    nodes, crates = [], []
    for p in playlists:
        ids = [ours_of[i] for i in p.track_ids if i in ours_of]
        if ids:
            (crates if p.crate else nodes).append({"type": "playlist", "title": p.name, "track_ids": ids})
    if crates:
        nodes.append({"type": "folder", "title": CRATES_FOLDER, "children": crates})
    return nodes


def _plan_playlists(result, library, our_playlists, mdata, base, opts):
    uid_of = {t.id: t.uid for t in library.values()}
    mixxx_uid = {mt.id: t.uid for t, mt in result.pairs}
    present = {t.id for t, _mt in result.pairs} | {t.id for t in result.to_mixxx}   # gibt es in Mixxx
    mixxx_by_id = {p.id: p for p in mdata.playlists if not p.crate}
    managed = base.get("playlists", {})
    prefer = opts.get("prefer", "ours")
    seen = set()
    for path, ids, readonly in (our_playlists if exports(opts) else ()):
        text = NAME_SEPARATOR.join(path)
        seen.add(text)
        entry = managed.get(text)
        mp = mixxx_by_id.get(entry["id"]) if entry else None
        if mp is None:
            if ids:
                result.pl_create.append((path, ids))
            continue
        ours = [uid_of[i] for i in ids if i in present]   # Tracks, die es in Mixxx nicht gibt, zählen nicht
        theirs = [mixxx_uid.get(i, f"mixxx:{i}") for i in mp.track_ids]
        action, conflict = merge3.decide(entry.get("uids", MISSING), ours, theirs, None, prefer)
        result.pl_conflicts += conflict
        if action == PULL and readonly:
            action = PUSH                                 # Import-Ordner ändern sich nur an der Quelle
        if action == PUSH and not mp.locked:
            result.pl_push.append((path, mp.id, ids))
        elif action == PULL:
            result.pl_pull.append((path, mp.track_ids))
    for text, entry in (managed.items() if exports(opts) else ()):
        mp = mixxx_by_id.get(entry.get("id"))
        if text in seen or mp is None or mp.locked:
            continue
        theirs = [mixxx_uid.get(i, f"mixxx:{i}") for i in mp.track_ids]
        if theirs == entry.get("uids"):                   # in Mixxx unverändert: mit entfernen
            result.pl_delete.append((text, mp.id))
    managed_ids = {e.get("id") for e in managed.values()}
    if imports(opts):
        result.pl_import = [p for p in mdata.playlists
                            if p.crate or p.id not in managed_ids]


# ---------- Ausführen ----------
def pull_field(track, name, mt):
    """Übernimmt ein Feld von Mixxx in unseren Track."""
    if name == "tempo":
        if mt.grid:
            track.grid = dict(mt.grid, beats=list(mt.grid["beats"])) if beatgrid.is_dynamic(mt.grid) \
                else dict(mt.grid)
            track.bpm = round(mt.grid["bpm"], 2)
        elif mt.bpm:
            track.apply_changes({"bpm": round(mt.bpm, 2)})
        else:
            track.bpm, track.grid = 0.0, None
    elif name == "key":
        fmt = keys.current_format()
        track.musical_key = keys.name(*mt.key, fmt if fmt != "original" else "musical") if mt.key else ""
    elif name == "rating":
        track.rating = mt.rating
    elif name == "color":
        track.color = mt.color
    elif name == "cues":
        cues = [c for c in track.cues if not 0 <= c.slot < HOT_CUE_COUNT]
        memory = sorted((c for c in cues if c.slot < 0 and c.kind == "cue"), key=lambda c: c.start)
        main = next((c for c in mt.cues if c.slot < 0), None)
        if memory and main is None:
            cues.remove(memory[0])                        # Haupt-Cue in Mixxx entfernt
        elif memory:
            memory[0].start = main.start
        elif main is not None:
            cues.append(Cue("cue", -1, main.start))
        cues.extend(Cue(c.kind, c.slot, c.start, c.end, c.name, c.color)
                    for c in mt.cues if c.slot >= 0)
        track.cues = sorted(cues, key=lambda c: (c.slot < 0, c.slot, c.start))


def push_field(writer, track, name, mixxx_id, rate):
    if name == "tempo":
        writer.set_tempo(mixxx_id, track.bpm, track.grid, rate)
    elif name == "key":
        writer.set_key(mixxx_id, keys.parse(track.musical_key))
    elif name == "rating":
        writer.set_rating(mixxx_id, track.rating)
    elif name == "color":
        writer.set_color(mixxx_id, track.color)
    elif name == "cues":
        main = sorted((c for c in track.cues if c.slot < 0 and c.kind == "cue"), key=lambda c: c.start)
        writer.set_cues(mixxx_id, [c for c in track.cues if 0 <= c.slot < HOT_CUE_COUNT] + main[:1], rate)


def _meta(track):
    return {"title": track.title, "artist": track.artist, "album": track.album,
            "album_artist": track.album_artist, "genre": track.genre,
            "year": (track.date_released or "")[:4], "tracknumber": (track.number or "")[:3],
            "comment": track.comment_with_tags(track.comment or track.catalog_number or "")}


# Vier Schritte, damit das Fenster bedienbar bleibt (siehe busy.py): read_files und write laufen im Hintergrund,
# prepare und finish ändern die Mediathek und gehören in den Hauptthread. Die Gegenseite muss geschlossen sein.
def read_files(the_plan, backend=None, progress=None, cancelled=None):
    """Hintergrund: Länge, Samplerate usw. der Audiodateien, die write() braucht: {Pfad: audio_info}.
    None, wenn abgebrochen wurde."""
    backend = backend or MIXXX
    paths = [t.path for t in the_plan.to_mixxx]
    if backend.needs_rate:
        paths += [a.track.path for a in the_plan.actions if a.action == PUSH and not a.mt.rate]
    paths, infos = list(dict.fromkeys(paths)), {}
    for number, path in enumerate(paths):
        if cancelled is not None and cancelled():
            return None
        if progress is not None:
            progress(f"Lese Audiodateien: {number + 1} von {len(paths)}", number / len(paths))
        infos[path] = mixxxdb.audio_info(path)
    return infos


def _frozen(track):
    """Was write() von einem Track braucht, unabhängig von Änderungen, die inzwischen im Deck passieren."""
    grid = track.grid
    if grid:
        grid = dict(grid, beats=list(grid["beats"])) if beatgrid.is_dynamic(grid) else dict(grid)
    return SimpleNamespace(id=track.id, uid=track.uid, path=track.path, bpm=track.bpm, grid=grid,
                           musical_key=track.musical_key, rating=track.rating, color=track.color,
                           cues=[replace(c) for c in track.cues])


def prepare(the_plan, opts, import_tracks, backend=None):
    """Hauptthread: übernimmt die Werte der Gegenseite in die Mediathek. import_tracks(Pfade) -> neue Tracks
    (schon in der Mediathek). Gibt den Auftrag für write() und finish() zurück."""
    backend = backend or MIXXX
    fields = [f for f, _l in backend.fields if f in opts.get("fields", ())]
    report = {"pull": 0, "push": 0, "created": 0, "imported": 0, "playlists": 0}
    pairs = list(the_plan.pairs)
    for action in the_plan.actions:                      # Mediathek: von Mixxx übernehmen
        if action.action == PULL:
            backend.pull_field(action.track, action.field, action.mt)
            report["pull"] += 1
    if the_plan.from_mixxx:
        by_path = {backend.norm_path(mt.location): mt for mt in the_plan.from_mixxx}
        for track in import_tracks([mt.location for mt in the_plan.from_mixxx]):
            mt = by_path.get(backend.norm_path(track.origin or track.path))
            if mt is None:
                continue
            stem = os.path.splitext(os.path.basename(track.path))[0]
            for prop in ("title", "artist", "album"):      # Datei ohne Tags: Angaben aus Mixxx
                value = getattr(mt, prop)
                if value and (not getattr(track, prop) or prop == "title" and track.title == stem):
                    setattr(track, prop, value)
            for name in fields:
                if name not in ("tempo", "cues") or mt.rate:
                    backend.pull_field(track, name, mt)
            pairs.append((track, mt))
            report["imported"] += 1
    for track, _mt in pairs:
        track.update_summary()
    frozen = {t.id: _frozen(t) for t in [t for t, _mt in pairs] + the_plan.to_mixxx}
    return SimpleNamespace(plan=the_plan, opts=opts, backend=backend, fields=fields, report=report, frozen=frozen,
                           metas={t.id: _meta(t) for t in the_plan.to_mixxx},
                           mixxx_of={t.id: mt.id for t, mt in pairs}, managed={}, values={})


def write(job, base, infos, progress=None):
    """Hintergrund: schreibt in einem Zug in die Datenbank der Gegenseite (infos: aus read_files). Bei einem
    Fehler bleibt sie unverändert."""
    the_plan, backend, report, mixxx_of = job.plan, job.backend, job.report, job.mixxx_of
    pushes = [a for a in the_plan.actions if a.action == PUSH]
    total, done = max(1, len(pushes) + len(the_plan.to_mixxx)), 0

    def step():
        nonlocal done
        done += 1
        if progress is not None and done % 20 == 0:
            progress(f"Schreibe nach {backend.name} …", done / total)

    if progress is not None:
        progress(f"Schreibe nach {backend.name} …", None)
    with backend.writer(base["db"]) as writer:
        for action in pushes:                            # Mixxx: unsere Werte hinüber
            rate = action.mt.rate or infos.get(action.track.path, {}).get("rate", 0)
            backend.push_field(writer, job.frozen[action.track.id], action.field, action.mt.id, rate)
            report["push"] += 1
            step()
        for new in the_plan.to_mixxx:
            track, info = job.frozen[new.id], infos[new.path]
            mixxx_id = writer.add_track(track.path, job.metas[track.id], info)
            for name in job.fields:
                if name not in ("tempo", "cues") or info["rate"] or not backend.needs_rate:
                    backend.push_field(writer, track, name, mixxx_id, info["rate"])
            mixxx_of[track.id] = mixxx_id
            report["created"] += 1
            step()

        managed = dict(base.get("playlists", {}))
        if exports(job.opts):
            for path, ids in the_plan.pl_create:
                text = NAME_SEPARATOR.join(path)
                pid = backend.add_playlist(writer, path)
                writer.set_playlist(pid, text, [mixxx_of[i] for i in ids if i in mixxx_of])
                managed[text] = {"id": pid}
                report["playlists"] += 1
            for path, pid, ids in the_plan.pl_push:
                text = NAME_SEPARATOR.join(path)
                writer.set_playlist(pid, text, [mixxx_of[i] for i in ids if i in mixxx_of])
                report["playlists"] += 1
            for text, pid in the_plan.pl_delete:
                writer.delete_playlist(pid)
                managed.pop(text, None)
                report["playlists"] += 1
        job.managed = managed
    for track in job.frozen.values():                    # für finish(); mit dynamischen Rastern viel Rechnerei
        values = backend.ours_values(track)
        job.values[track.uid] = {name: values[name] for name in job.fields}


def finish(job, base, set_playlist, import_tree):
    """Hauptthread, nach write(): Playlists der Mediathek. set_playlist(Pfad-Tupel, ids, in_mixxx): Tracks der
    Playlist laut Mixxx, unsere Tracks außerhalb von in_mixxx bleiben; import_tree(Knoten) für „Abgleich →
    Mixxx“. Gibt (Bericht-dict, neuer Stand) zurück; im Bericht nennt "present" unsere Track-ids, die es nun
    in Mixxx gibt (für finish_playlists)."""
    the_plan, report, mixxx_of = job.plan, job.report, job.mixxx_of
    ours_of = {mid: tid for tid, mid in mixxx_of.items()}
    if exports(job.opts):
        for path, mixxx_ids in the_plan.pl_pull:
            set_playlist(path, [ours_of[i] for i in mixxx_ids if i in ours_of], set(mixxx_of))
            report["playlists"] += 1
    if imports(job.opts):
        import_tree(import_nodes(the_plan.pl_import, ours_of))

    # neuer Stand: mit den geschriebenen Werten sind beide Seiten gleich
    new_base = {"db": base["db"], "tracks": dict(base.get("tracks", {})), "playlists": {}}
    held = {(a.track.uid, a.field) for a in the_plan.held}      # noch verschieden: bisheriger Stand bleibt
    for uid, values in job.values.items():
        new_base["tracks"][uid] = {**new_base["tracks"].get(uid, {}),
                                   **{name: value for name, value in values.items() if (uid, name) not in held}}
    if exports(job.opts):
        for text, entry in job.managed.items():
            new_base["playlists"][text] = {"id": entry["id"]}
    else:
        new_base["playlists"] = dict(base.get("playlists", {}))
    report["present"] = set(mixxx_of)
    return report, new_base


def finish_playlists(new_base, our_playlists, library, present):
    """Merkt sich die Tracks jeder abgeglichenen Playlist (nach dem Abgleich, beide Seiten gleich).
    present: unsere Track-ids, die es in Mixxx gibt (nur sie stehen auch dort in der Playlist)."""
    uid_of = {t.id: t.uid for t in library.values()}
    for path, ids, _readonly in our_playlists:
        entry = new_base["playlists"].get(NAME_SEPARATOR.join(path))
        if entry is not None:
            entry["uids"] = [uid_of[i] for i in ids if i in present]
    return new_base


class Backend:
    """Was plan() und die Schritte unter „Ausführen“ von der Gegenseite brauchen. Standard (MIXXX): die Mixxx-Datenbank."""

    def __init__(self, name="Mixxx", fields=None, ours=None, theirs=None, equal=None, norm_path=None,
                 pull=None, push=None, writer=None, add_playlist=None, needs_rate=True):
        self.name = name
        self.needs_rate = needs_rate           # Positionen nur mit Samplerate (Mixxx rechnet in Samples)
        self.fields = fields or FIELDS
        self.ours_values = ours or ours_values
        self.theirs_values = theirs or theirs_values
        self.equal = equal if equal is not None else EQUAL
        self.norm_path = norm_path or mixxxdb.norm_path
        self.pull_field = pull or pull_field
        self.push_field = push or push_field
        self.writer = writer or mixxxdb.Writer
        self.add_playlist = add_playlist or (lambda w, path: w.add_playlist(NAME_SEPARATOR.join(path)))


MIXXX = Backend()
