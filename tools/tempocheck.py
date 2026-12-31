"""Prüft die Tempo-Analyse an der eigenen Musik: rechnet Tracks neu und vergleicht sie mit den Rastern aus Rekordbox.

    python3 tools/tempocheck.py [--anzahl 200] [--xml rekordbox.xml] [--liste tracks.csv]

Liest nur, ändert weder Mediathek noch Dateien. Die Ausgabe enthält nur Zahlen; Dateinamen stehen allein in der Liste,
die mit --liste entsteht. Abbrechen (Strg+C) zeigt das Ergebnis bis dahin.
"""
import argparse
import csv
import json
import multiprocessing
import os
import random
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")

import numpy as np                                                                  # noqa: E402

import analysis                                                                     # noqa: E402
import beatgrid                                                                     # noqa: E402
from models import MP3_OFFSET_MS                                                    # noqa: E402

RATIOS = (("1/2", 1 / 2), ("2/3", 2 / 3), ("3/4", 3 / 4), ("4/5", 4 / 5), ("5/4", 5 / 4), ("4/3", 4 / 3),
          ("3/2", 3 / 2), ("2x", 2.0))
EXACT, CLOSE = "genau", "knapp daneben"
MIN_DURATION = 60.0
# Zum Ausprobieren neben der eingebauten Fassung: Vorliebe beim halben oder doppelten Tempo (Mitte in BPM) und woraus
# die Lage der Beats kommt
TEMPO_TRIALS = (130, 140, 150)
PHASE_NAMES = ("bisher (Bässe)", "neu (Schläge)", "alle Einsätze", "Bässe und alle", "Mitten", "Bässe und Mitten",
               "alle drei")


def old_tempo(env, fps=analysis.FPS, bpm_min=70.0, bpm_max=180.0):
    """Die grobe Schätzung bis 0.2.0-beta.5, zum Vergleich."""
    x = env - env.mean()
    n = len(x)
    spectrum = np.fft.rfft(x, 2 * n)
    ac = np.fft.irfft(spectrum * np.conj(spectrum))[:n]
    if ac[0] <= 0:
        return 120.0
    ac = ac / ac[0]
    lags = np.arange(max(2, int(fps * 60.0 / bpm_max)), min(n // 2, int(fps * 60.0 / bpm_min) + 1))
    score = ac[lags].copy()
    for multiple, weight in ((2, 0.5), (3, 0.33), (4, 0.25)):
        idx = lags * multiple
        ok = idx < n
        score[ok] += weight * ac[idx[ok]]
    score *= np.exp(-0.5 * np.log2(60.0 * fps / lags / 120.0) ** 2)
    k = int(np.argmax(score))
    lag = float(lags[k])
    if 0 < k < len(lags) - 1:
        a, b, c = score[k - 1], score[k], score[k + 1]
        if a - 2 * b + c != 0:
            lag += 0.5 * (a - c) / (a - 2 * b + c)
    return 60.0 * fps / lag


def is_mp3(path):
    return path.lower().endswith(".mp3")


def mp3_kind(path):
    """Art der MP3 nach ihrem ersten Bild: ohne Kopf, mit Xing/Info-Kopf, dieser mit Angaben des Encoders (Vorlauf in
    Samples, Prüfsumme). Davon könnte abhängen, um wie viel Rekordbox später zählt."""
    with open(path, "rb") as file:
        data = file.read(10)
        start = 0
        if data[:3] == b"ID3" and len(data) == 10:
            start = 10 + (data[6] << 21 | data[7] << 14 | data[8] << 7 | data[9]) + (10 if data[5] & 0x10 else 0)
        file.seek(start)
        data = file.read(8192)
    sync = next((i for i in range(len(data) - 200) if data[i] == 0xFF and data[i + 1] & 0xE6 == 0xE2
                 and data[i + 2] >> 4 not in (0, 15) and data[i + 2] & 0x0C != 0x0C), None)
    if sync is None:
        return "nicht erkannt"
    frame = data[sync:]
    mpeg1, mono = frame[1] & 0x18 == 0x18, frame[3] >> 6 == 3
    rate = (44100, 48000, 32000)[frame[2] >> 2 & 3] // (1 if mpeg1 else 2)
    head = 4 + ((17 if mono else 32) if mpeg1 else (9 if mono else 17))
    if frame[head:head + 4] not in (b"Xing", b"Info"):
        return f"{rate} Hz, " + ("VBRI-Kopf" if frame[36:40] == b"VBRI" else "ohne Kopf")
    flags = frame[head + 7]
    tag = head + 8 + 4 * (flags & 1) + 4 * (flags >> 1 & 1) + 100 * (flags >> 2 & 1) + 4 * (flags >> 3 & 1)
    if len(frame) < tag + 36 or not frame[tag:tag + 4].isalnum():
        return f"{rate} Hz, Kopf ohne Encoder"
    crc = 0
    for byte in frame[:tag + 34]:
        crc ^= byte
        for _bit in range(8):
            crc = crc >> 1 ^ (0xA001 if crc & 1 else 0)
    valid = crc == frame[tag + 34] << 8 | frame[tag + 35]
    name = frame[tag:tag + 4].decode("ascii", "replace")
    return (f"{rate} Hz, {name}, Vorlauf {frame[tag + 21] << 4 | frame[tag + 22] >> 4}, "
            f"Prüfsumme {'stimmt' if valid else 'falsch'}")


def verdict(bpm, reference, duration):
    """„genau“: Das Raster läuft bis zum Ende höchstens einen Viertelbeat weg. „knapp daneben“: gleiches Tempo, es
    läuft aber weg. Sonst das Verhältnis der Tempi („2/3“ …) oder „anders“."""
    if abs(bpm - reference) * duration / 60.0 <= 0.25:
        return EXACT
    ratio = bpm / reference
    if abs(ratio - 1) <= 0.03:
        return CLOSE
    name, value = min(RATIOS, key=lambda r: abs(np.log(ratio / r[1])))
    return name if abs(ratio / value - 1) <= 0.03 else "anders"


def phase_error(offset, reference_offset, bpm):
    """Abstand der Beats zum Raster in Beats, -0,5 bis 0,5."""
    return ((offset - reference_offset) * bpm / 60.0 + 0.5) % 1.0 - 0.5


def middle_error(bpm, offset, grid, duration):
    """phase_error in der Mitte des Tracks: Am Anfang zählte sonst mit, was sich bis dahin am Tempo unterscheidet."""
    beat = round((duration / 2 - offset) * bpm / 60.0)
    return phase_error(offset + beat * 60.0 / bpm, grid["offset"], grid["bpm"])


def check(job):
    """(Pfad, Raster aus Rekordbox) -> Ergebnis als dict oder Fehlertext."""
    path, grid = job
    analysis.background_priority()
    try:
        samples = analysis.decode_mono(path)
        onsets = analysis.spectral_features(samples)[:3]
        env, low, mid = (analysis.prepare_onset(onset) for onset in onsets)
        hits = analysis.hit_onset(low, mid)
        duration = len(samples) / analysis.SR
        found = {}
        for name, coarse in (("alt", old_tempo(env)), ("neu", analysis.estimate_tempo(env, env_low=low))):
            bpm = analysis.refine_grid(env, coarse, env_hit=hits)[0]
            found[name] = (bpm, verdict(bpm, grid["bpm"], duration))
        trials = {name: verdict(analysis.estimate_tempo(env, env_low=low, centre=name), grid["bpm"], duration)
                  for name in TEMPO_TRIALS}
        phases = {}
        if found["neu"][1] == EXACT:
            parts = [curve / (curve.max() or 1.0) for curve in (low, env, mid)]
            curves = (low, hits, env, parts[0] + parts[1], mid, parts[0] + parts[2], sum(parts))
            for name, curve in zip(PHASE_NAMES, curves):
                bpm, phase, _quality, _used = analysis.refine_grid(env, found["neu"][0], env_hit=curve)
                phases[name] = middle_error(bpm, phase - analysis.ONSET_DELAY, grid, duration)
        return path, {"soll": grid["bpm"], "dauer": duration, "mp3": mp3_kind(path) if is_mp3(path) else "", "tempo": trials, "lage": phases, **found}, ""
    except Exception as err:                                    # eine kaputte Datei hält die Prüfung nicht auf
        return path, None, str(err) or type(err).__name__


def jobs(records, library, mp3_ms=MP3_OFFSET_MS):
    """-> ([(Pfad, Raster)], {Grund: Anzahl}). Bei MP3 zählt Rekordbox um mp3_ms später. Verschobene Dateien findet der Dateiname in der Mediathek."""
    by_name = {}
    for track in library:
        path = track.get("path") or ""
        by_name.setdefault(os.path.basename(path).casefold(), []).append((path, track.get("duration") or 0))
    found, skipped = {}, {"ohne Raster": 0, "mit Tempowechsel": 0, "zu kurz": 0, "Datei nicht gefunden": 0}
    for record in records:
        if not record.grid:
            skipped["ohne Raster"] += 1
        elif beatgrid.is_dynamic(record.grid):
            skipped["mit Tempowechsel"] += 1
        elif 0 < record.duration < MIN_DURATION:
            skipped["zu kurz"] += 1
        else:
            path = record.path
            if not os.path.isfile(path):
                name = path.replace("\\", "/").rsplit("/", 1)[-1].casefold()
                here = {p for p, duration in by_name.get(name, ())
                        if abs(duration - record.duration) <= 2 and os.path.isfile(p)}
                path = here.pop() if len(here) == 1 else ""
            if path:
                shift = mp3_ms / 1000.0 if is_mp3(path) else 0.0
                found[path] = {**record.grid, "offset": record.grid["offset"] - shift}
            else:
                skipped["Datei nicht gefunden"] += 1
    return sorted(found.items(), key=lambda j: j[0]), skipped


def report(results, failed, mp3_ms=MP3_OFFSET_MS):
    """Zusammenfassung als Text, ohne Namen und Pfade."""
    if not results:
        return f"Kein Track geprüft ({failed} nicht lesbar)."
    total = len(results)
    kinds = [EXACT, CLOSE] + [name for name, _v in RATIOS] + ["anders"]
    lines = [f"{total} Tracks geprüft, {failed} nicht lesbar", "", f"{'':16}{'bisher':>14}{'neu':>14}"]
    for kind in kinds:
        counts = [sum(r[which][1] == kind for r in results) for which in ("alt", "neu")]
        if any(counts):
            lines.append(f"{kind:16}" + "".join(f"{n:6} ({100 * n / total:3.0f} %)" for n in counts))
    lines += ["", "Neu, nach Tempo in Rekordbox (richtig = genau oder knapp daneben):"]
    for low in range(0, 260, 20):
        group = [r for r in results if low <= r["soll"] < low + 20]
        if group:
            right = sum(r["neu"][1] in (EXACT, CLOSE) for r in group)
            lines.append(f"  {low:3}–{low + 20:3} BPM: {right} von {len(group)}")
    lines += ["", "Vorliebe beim halben oder doppelten Tempo (richtiges / halbes / doppeltes Tempo):"]
    for name in TEMPO_TRIALS:
        found = [r["tempo"][name] for r in results]
        lines.append(f"  {name} {sum(v in (EXACT, CLOSE) for v in found):4} / {found.count('1/2')} / {found.count('2x')}")
    phases = [r for r in results if r["lage"]]
    if phases:
        lines += ["", "Lage der Beats bei genauem Tempo (passend / verschoben / zwischen den Beats, mittlere Abweichung "
                  "der passenden):"]
        for name in PHASE_NAMES:
            errors = [(r["lage"][name], r["soll"]) for r in phases]
            fits = [e * 60000 / bpm for e, bpm in errors if abs(e) <= 0.1]
            lines.append(f"  {name:16} {len(fits):4} / {sum(0.1 < abs(e) < 0.4 for e, _b in errors)} / "
                         f"{sum(abs(e) >= 0.4 for e, _b in errors)}, {np.median(fits) if fits else 0:+.0f} ms")
        lines += ["", "Abweichung in Zehntelbeats:"]
        for title, mp3 in (("MP3", True), ("übrige", False)):
            for name in PHASE_NAMES[:2]:
                errors = [round(r["lage"][name] * 10) for r in phases if bool(r["mp3"]) == mp3]
                lines.append(f"  {title}, {name}: " + (", ".join(f"{i / 10:+.1f}: {errors.count(i)}" for i in range(-5, 6)
                                                               if i in errors) or "–"))
        lines += ["", "So viele ms zählt Rekordbox später als Back2Back (gerundet auf 10, ohne grobe Abweichungen):"]
        kinds = {}
        for r in phases:
            error = r["lage"][PHASE_NAMES[1]]
            if abs(error) < 0.25:
                kinds.setdefault(r["mp3"], []).append((mp3_ms if r["mp3"] else 0) - error * 60000 / r["soll"])
        for kind, shifts in sorted(kinds.items(), key=lambda k: -len(k[1])):
            steps = [round(s / 10) * 10 for s in shifts]
            lines.append(f"  {kind or 'keine MP3'} ({len(shifts)}, Mitte {np.median(shifts):.0f}): "
                         + ", ".join(f"{s}: {steps.count(s)}" for s in sorted(set(steps))))
    wrong = [f"{r['soll']:.1f}→{r['neu'][0]:.1f}" for r in results if r["neu"][1] not in (EXACT, CLOSE)]
    if wrong:
        lines += ["", "Neu noch falsch (Rekordbox→Back2Back): " + ", ".join(sorted(wrong)[:60])]
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description="Tempo-Analyse mit den Rastern aus Rekordbox vergleichen (liest nur)")
    parser.add_argument("--anzahl", type=int, default=200, help="so viele zufällige Tracks (0 = alle)")
    parser.add_argument("--xml", help="rekordbox.xml (sonst die aus den Einstellungen)")
    parser.add_argument("--liste", help="Ergebnis je Track in diese CSV-Datei schreiben")
    args = parser.parse_args()

    import externalsync
    import storage
    library_file = storage.default_path()
    library = {}
    if os.path.isfile(library_file):
        with open(library_file, encoding="utf-8") as file:
            library = json.load(file)
    xml = args.xml or (library.get("settings") or {}).get("rekordbox_xml") or ""
    if not os.path.isfile(xml):
        sys.exit("Keine rekordbox.xml gefunden. Bitte angeben: --xml /pfad/rekordbox.xml")
    if args.liste and os.path.exists(args.liste):
        sys.exit(f"{args.liste} gibt es schon. Bitte einen anderen Namen wählen.")
    mp3_ms = float((library.get("settings") or {}).get("mp3_offset_ms", MP3_OFFSET_MS))
    todo, skipped = jobs(externalsync.read_rekordbox(xml).records.values(), library.get("tracks") or [], mp3_ms)
    print(f"In Rekordbox mit festem Raster und Datei: {len(todo)}. Nicht dabei: "
          + (", ".join(f"{n} {reason}" for reason, n in skipped.items() if n) or "–"))
    if args.anzahl and len(todo) > args.anzahl:
        todo = random.Random(1).sample(todo, args.anzahl)       # bei jedem Lauf dieselben
    results, rows, failed, start = [], [], 0, time.time()
    workers = max(1, (os.cpu_count() or 2) // 2)
    pool = multiprocessing.get_context("spawn").Pool(workers)
    try:
        for i, (path, result, error) in enumerate(pool.imap_unordered(check, todo), 1):
            if result is None:
                failed += 1
                rows.append((path, "", "", "", "", "", error))
            else:
                results.append(result)
                rows.append((path, result["soll"], round(result["alt"][0], 2), result["alt"][1],
                             round(result["neu"][0], 2), result["neu"][1], ""))
            left = (time.time() - start) / i * (len(todo) - i)
            print(f"\r{i} von {len(todo)}, noch etwa {left / 60:.0f} min ", end="", file=sys.stderr, flush=True)
    except KeyboardInterrupt:
        print("\nAbgebrochen, Ergebnis bis hierhin:", file=sys.stderr)
    finally:
        pool.terminate()
        pool.join()
    print("\n" + report(results, failed, mp3_ms))
    if args.liste:
        with open(args.liste, "x", newline="", encoding="utf-8") as file:
            writer = csv.writer(file, delimiter=";")
            writer.writerow(("Datei", "Rekordbox", "bisher", "Urteil", "neu", "Urteil", "Fehler"))
            writer.writerows(sorted(rows))


if __name__ == "__main__":
    main()
