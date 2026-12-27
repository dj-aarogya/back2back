"""Mehrere Tracks auf einmal analysieren: fehlendes Beat-Raster (samt Tempo) und fehlende Tonart.

plan(tracks) sagt, was je Track fehlt; analyze(path) rechnet im Hintergrund-Thread (keine Tracks
anfassen); apply(track, result, needs) trägt das Ergebnis danach im Hauptthread ein. Vorhandenes
Raster bzw. vorhandene Tonart bleibt immer unangetastet.
"""
import os

import analysis
import analysisundo
import beatgrid
import keys

KEY_SURE = 0.03          # wie im Deck: darunter gilt die Tonart als unsicher


def needs_of(track):
    """(Raster fehlt, Tonart fehlt) für einen Track."""
    return track.grid is None, not (track.musical_key or "").strip()


def plan(tracks):
    """-> (zu analysieren [(Track, (grid, key))], ohne Datei [Track], schon vollständig: Anzahl)."""
    todo, missing, complete = [], [], 0
    for track in tracks:
        need = needs_of(track)
        if not any(need):
            complete += 1
        elif not track.path or not os.path.isfile(track.path):
            missing.append(track)
        else:
            todo.append((track, need))
    return todo, missing, complete


def analyze(path, progress=None):
    """Dekodiert und analysiert eine Datei; speichert nebenbei die Wellenform im Zwischenspeicher.
    -> dict mit bpm, offset, quality, key (pitch, minor, confidence), duration."""
    samples = analysis.decode_mono(path, progress=progress)
    result = analysis.analyze_samples(samples)
    analysis.save_cached_waveform(path, result["waveform"], result["duration"])
    result.pop("waveform", None)                      # nicht im Speicher halten
    result.pop("beat_env", None)
    return result


def apply(track, result, need):
    """Trägt Raster und/oder Tonart ein, soweit sie fehlen. -> (Raster gesetzt, Tonart gesetzt,
    Tonart unsicher)."""
    need_grid, need_key = need
    before = analysisundo.state(track)
    grid_set = key_set = unsure = False
    if need_grid and track.grid is None and result.get("bpm"):
        track.grid = beatgrid.make_constant(result["bpm"], result["offset"], 0)
        track.bpm = round(track.grid["bpm"], 2)
        grid_set = True
    pitch, minor, confidence = result.get("key") or (None, None, 0.0)
    if need_key and pitch is not None and not (track.musical_key or "").strip():
        fmt = keys.current_format()
        track.musical_key = keys.name(pitch, minor, fmt if fmt != "original" else "musical")
        key_set, unsure = True, confidence < KEY_SURE
    if grid_set or key_set:
        analysisundo.remember(track, before)
        track.update_summary()
    return grid_set, key_set, unsure
