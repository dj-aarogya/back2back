"""Beatgrid: Rechnen mit Beat-Rastern (ohne GTK und ohne numpy).

Ein Raster ist ein dict:
    {"bpm": 128.0, "offset": 0.213, "downbeat": 0}               konstantes Tempo
    {"bpm": 127.9, "offset": 0.213, "downbeat": 0, "beats": [...]}   dynamisch: Zeiten aller Beats
"offset" ist die Zeit (Sekunden) des Beats mit dem Index 0, "downbeat" der Index (0 bis 3), der
einen Takt beginnt. Bei einem konstanten Raster ist der Index n der Beat zur Zeit offset + n * 60 / bpm
(n darf negativ sein), bei einem dynamischen Raster die Position in der Liste "beats".
"""
import bisect
import dataclasses
import math

BEATS_PER_BAR = 4


def make_constant(bpm, offset, downbeat=0):
    grid = {"bpm": round(float(bpm), 3), "offset": round(float(offset), 4), "downbeat": downbeat % 4}
    return normalize(grid)


def make_dynamic(beats, downbeat=0):
    """Raster aus einer Liste von Beat-Zeiten (Sekunden, aufsteigend)."""
    beats = [round(float(t), 3) for t in beats]
    intervals = sorted(b - a for a, b in zip(beats, beats[1:]) if b > a)
    median = intervals[len(intervals) // 2] if intervals else 0.5
    return {"bpm": round(60.0 / median, 3), "offset": beats[0], "downbeat": downbeat % 4,
            "beats": beats}


def without_extra_beats(grid):
    """Dynamisches Raster ohne überzählige Beats: solche, die dichter als ein halber Beat vor dem nächsten
    stehen. Bis 0.2.0-beta.4 entstanden sie beim Übernehmen aus Rekordbox vor Tempowechseln."""
    if not is_dynamic(grid):
        return grid
    beats, kept = grid["beats"], []
    for i, t in enumerate(beats):
        if 0 < i < len(beats) - 1:
            gap = beats[i + 1] - t
            after = beats[i + 2] - beats[i + 1] if i + 2 < len(beats) else gap
            if gap < 0.5 * (t - beats[i - 1]) and gap < 0.5 * after:
                continue
        kept.append(t)
    if len(kept) == len(beats):
        return grid
    return {**grid, "beats": kept}


def is_dynamic(grid):
    return bool(grid and grid.get("beats"))


def period(grid):
    return 60.0 / grid["bpm"]


def normalize(grid):
    """Hält den Offset eines konstanten Rasters im Bereich [0, Beat-Länge); der Takt bleibt erhalten."""
    if is_dynamic(grid):
        return grid
    p = period(grid)
    m = math.floor(grid["offset"] / p)
    if m:
        grid["offset"] = round(grid["offset"] - m * p, 4)
        grid["downbeat"] = (grid.get("downbeat", 0) + m) % BEATS_PER_BAR
    return grid


def beats_in_range(grid, t0, t1):
    """Alle Beats mit t0 <= Zeit <= t1 als Liste von (Zeit, Index)."""
    if not grid:
        return []
    if is_dynamic(grid):
        beats = grid["beats"]
        i0 = bisect.bisect_left(beats, t0)
        i1 = bisect.bisect_right(beats, t1)
        return [(beats[i], i) for i in range(i0, i1)]
    p = period(grid)
    n0 = math.ceil((t0 - grid["offset"]) / p)
    n1 = math.floor((t1 - grid["offset"]) / p)
    return [(grid["offset"] + n * p, n) for n in range(n0, n1 + 1)]


def bar_position(grid, index):
    """Position des Beats im Takt: 0 ist der Taktanfang (Beat "1")."""
    return (index - grid.get("downbeat", 0)) % BEATS_PER_BAR


def nearest_beat(grid, t):
    """(Zeit, Index) des Beats, der t am nächsten liegt, oder None ohne Raster."""
    if not grid:
        return None
    if is_dynamic(grid):
        beats = grid["beats"]
        i = bisect.bisect_left(beats, t)
        candidates = [j for j in (i - 1, i) if 0 <= j < len(beats)]
        j = min(candidates, key=lambda k: abs(beats[k] - t))
        return beats[j], j
    p = period(grid)
    n = round((t - grid["offset"]) / p)
    return grid["offset"] + n * p, n


def period_at(grid, t):
    """Länge eines Beats (Sekunden) in der Nähe von t."""
    if not is_dynamic(grid):
        return period(grid)
    beats = grid["beats"]
    i = max(1, min(bisect.bisect_left(beats, t), len(beats) - 1))
    return beats[i] - beats[i - 1]


def time_after_beats(grid, t, count):
    """Zeit, die `count` Beats nach dem Beat an der Stelle t liegt (für Loops)."""
    if not is_dynamic(grid):
        return t + count * period(grid)
    beats = grid["beats"]
    _, i = nearest_beat(grid, t)
    j = i + count
    if 0 <= j < len(beats):
        return beats[j]
    edge = beats[-1] if j >= len(beats) else beats[0]
    extra = (j - (len(beats) - 1)) if j >= len(beats) else j
    return edge + extra * period_at(grid, edge)


def shifted(grid, dt):
    """Ganzes Raster um dt Sekunden verschieben."""
    new = dict(grid)
    new["offset"] = round(grid["offset"] + dt, 4)
    if is_dynamic(grid):
        new["beats"] = [round(t + dt, 3) for t in grid["beats"]]
    return new


def shifted_cues(cues, dt):
    """Kopien der Cues und Loops, um dt Sekunden verschoben (nicht vor den Anfang des Tracks)."""
    def move(t):
        return None if t is None else round(max(0.0, t + dt), 4)
    return [dataclasses.replace(c, start=move(c.start), end=move(c.end)) for c in cues]


def with_bpm(grid, new_bpm, anchor_time):
    """Neues konstantes Tempo; der Beat, der anchor_time am nächsten liegt, bleibt, wo er ist,
    und behält seine Taktposition. Ein dynamisches Raster wird dabei zu einem konstanten."""
    anchor, index = nearest_beat(grid, anchor_time)
    pos = bar_position(grid, index)                    # Taktposition des Ankers (0 = Taktanfang)
    p_new = 60.0 / float(new_bpm)
    m = math.floor(anchor / p_new)                     # Index des Ankers relativ zum neuen Offset
    return {"bpm": round(float(new_bpm), 3), "offset": round(anchor - m * p_new, 4),
            "downbeat": (m - pos) % BEATS_PER_BAR}


def with_beat_at(grid, t):
    """Raster so verschieben, dass bei t ein Beat liegt (Tempo bleibt; dynamisch -> konstant)."""
    p = period(grid)
    new = {"bpm": grid["bpm"], "offset": round(t % p, 4), "downbeat": grid.get("downbeat", 0)}
    return new


def with_downbeat_at(grid, t):
    """Der Beat, der t am nächsten liegt, wird Taktanfang."""
    nearest = nearest_beat(grid, t)
    if nearest is None:
        return grid
    new = dict(grid)
    new["downbeat"] = nearest[1] % BEATS_PER_BAR
    return new


def with_downbeat_exactly(grid, t):
    """Das Raster wird so verschoben, dass bei t ein Beat liegt, und dieser Beat wird Taktanfang.
    Tempo und Beat-Abstände bleiben erhalten (auch bei dynamischen Rastern)."""
    nearest = nearest_beat(grid, t)
    if nearest is None:
        return grid
    time_n, index = nearest
    new = shifted(grid, t - time_n)
    new["downbeat"] = index % BEATS_PER_BAR
    return normalize(new)


def to_constant(grid):
    """Dynamisches Raster in ein konstantes mit dem mittleren Tempo umwandeln."""
    if not is_dynamic(grid):
        return grid
    return {"bpm": grid["bpm"], "offset": grid["offset"], "downbeat": grid.get("downbeat", 0)}


def bpm_from_taps(times):
    """Tempo aus den Zeiten (Sekunden) von Tipp-Tastendrücken; None bei weniger als zwei."""
    if len(times) < 2:
        return None
    intervals = [b - a for a, b in zip(times, times[1:]) if b > a]
    if not intervals:
        return None
    mean = sum(intervals) / len(intervals)
    return 60.0 / mean