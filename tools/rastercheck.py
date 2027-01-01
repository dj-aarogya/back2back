"""Zeigt, wie die Raster der Mediathek zu denen aus Rekordbox liegen und was der nächste Abgleich daran ändern würde.

    python3 tools/rastercheck.py [--xml rekordbox.xml]

Liest nur, ändert weder Mediathek noch Dateien und nennt nur Zahlen, keine Namen und Pfade.
"""
import argparse
import collections
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import beatgrid                                                                     # noqa: E402
import externalsync as ex                                                           # noqa: E402
import fieldsources                                                                 # noqa: E402
import mp3offset                                                                    # noqa: E402
import storage                                                                      # noqa: E402
from mixxxsync import EQUAL, tempo_value                                            # noqa: E402
from models import MP3_OFFSET_MS, Copy, Cue, Track                                   # noqa: E402


def load(path):
    """(Tracks, Einstellungen) aus der Mediathek, ohne Oberfläche."""
    data = storage._read(path)
    tracks = []
    for entry in data.get("tracks") or []:
        props = {k: v for k, v in entry.items() if k in storage.TRACK_FIELDS}
        tracks.append(Track(int(entry["id"]), uid=entry.get("uid"), grid=beatgrid.without_extra_beats(entry.get("grid")),
                            copies=[Copy.from_dict(c) for c in entry.get("copies") or []],
                            cues=[Cue.from_dict(c) for c in entry.get("cues") or []], seen=entry.get("seen"), **props))
    return tracks, data.get("settings") or {}


def kind_of(path):
    """Art der Datei, soweit sie für den Versatz zählt."""
    if not os.path.isfile(path):
        return "Datei fehlt"
    if not mp3offset.is_mp3(path):
        return "keine MP3"
    return f"MP3, Versatz {mp3offset.offset_ms(path):.0f} ms"


def state(track, record, shift):
    """Wie das Raster hier zu dem aus Rekordbox liegt. shift: Sekunden, um die der Abgleich es jetzt verschiebt."""
    if not record.grid:
        return "in Rekordbox kein Raster"
    if not track.grid:
        return "hier kein Raster"
    here = tempo_value(track.bpm, track.grid)

    def like(seconds):
        grid = beatgrid.normalize(beatgrid.shifted(record.grid, seconds)) if seconds else record.grid
        return EQUAL["tempo"](here, tempo_value(record.bpm, grid))
    if like(shift):
        return "liegt richtig"
    if like(-MP3_OFFSET_MS / 1000):
        return "noch mit den alten 51 ms"
    if like(0.0):
        return "ohne Versatz"
    if beatgrid.is_dynamic(record.grid) != beatgrid.is_dynamic(track.grid):
        return "nur eins mit Tempowechsel"
    return "anderes Tempo" if abs(track.bpm - record.bpm) > 0.02 else "gleiches Tempo, andere Lage"


def report(tracks, settings, data):
    result = ex.match(data.records.values(), tracks)
    policy = fieldsources.Policy(settings, "rekordbox")
    full = float(settings.get("mp3_offset_ms", MP3_OFFSET_MS))

    def shift(track):
        return -mp3offset.offset_ms(track.path, full) / 1000.0
    pairs = [(track, ex.best_record(hits)[0]) for track, hits in ex.by_track(data.records, result).values()]
    counts = collections.Counter((kind_of(t.path), state(t, r, shift(t))) for t, r in pairs)
    changes, notes = ex.plan_rekordbox(data.records, result, Cue.from_dict, policy, shift=shift)
    kinds = ex.count_kinds(changes)
    lines = [f"Hauptquelle für DJ-Daten: {policy.table.get('dj')}"
             + (", BPM und Raster werden aber ignoriert" if policy.ignored("tempo") else ""),
             f"MP3-Zeitkorrektur: {full:g} ms", f"Einträge in Rekordbox: {len(data.records)}, Tracks hier: {len(tracks)}, "
             f"zugeordnet: {len(pairs)}, unklar: {len(result.ambiguous)}", "", "Raster hier gegenüber Rekordbox:"]
    for kind in sorted({k for k, _s in counts}):
        lines.append(f"  {kind}: " + ", ".join(f"{s}: {n}" for (k, s), n in counts.most_common() if k == kind))
    kept = collections.Counter((k.reason, k.change.kind) for k in notes["kept"])
    lines += ["", "Der nächste Abgleich würde ändern: "
              f"{kinds.get('tempo', 0)} Raster, {kinds.get('cues', 0)} mal Cues",
              f"Bliebe als von Hand geändert: {kept['hand', 'tempo']} Raster, {kept['hand', 'cues']} mal Cues",
              f"Bliebe, weil eine andere Quelle Vorrang hat: {notes['other'].get('tempo', 0)} Raster, "
              f"{notes['other'].get('cues', 0)} mal Cues"]
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description="Raster der Mediathek mit denen aus Rekordbox vergleichen (liest nur)")
    parser.add_argument("--xml", help="rekordbox.xml (sonst die aus den Einstellungen)")
    args = parser.parse_args()
    try:
        tracks, settings = load(storage.default_path())
    except (OSError, ValueError) as err:
        sys.exit(f"Mediathek nicht lesbar: {err}")
    xml = args.xml or settings.get("rekordbox_xml") or ""
    if not os.path.isfile(xml):
        sys.exit("Keine rekordbox.xml gefunden. Bitte angeben: --xml /pfad/rekordbox.xml")
    print(report(tracks, settings, ex.read_rekordbox(xml)))


if __name__ == "__main__":
    main()
