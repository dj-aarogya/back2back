"""Sync zweier Decks über ihre Beatgrids (ohne GTK und ohne GStreamer).

Ein Deck folgt dem anderen (dem Master): gleiches gespieltes Tempo und Beats übereinander. Gerechnet
wird mit der „Beat-Phase“: der Beat-Index als Kommazahl (2.25 = ein Viertel nach Beat 2). Liegen
die Beats zweier Decks übereinander, ist der Nachkommaanteil gleich.

Tempo: Das folgende Deck wird so gepitcht, dass es gleich viele Beats pro Minute spielt wie der
Master – oder, wenn das näher liegt, doppelt bzw. halb so viele (ein Track mit 87 BPM zu einem mit
174 BPM wird nicht verdoppelt, sondern läuft im halben Tempo mit). Der Faktor k sagt, wie viele Beats
das folgende Deck je Master-Beat spielt (1, 2 oder 0.5).

Bei dynamischen Rastern (Beats in unregelmäßigen Abständen, z. B. live eingespielt) zählt das Tempo
an der Stelle, an der jedes Deck gerade spielt (local_bpm); k wird einmal aus den mittleren BPM
gewählt. Gerechnet wird dann mit steady(grid): Die Beats solcher Raster sind gemessen und liegen einzeln einige ms
daneben; folgte Sync jedem davon, schwankte der Abstand der Decks hörbar.
"""
import bisect
import math

import numpy as np

FACTORS = (1.0, 2.0, 0.5)
SAME_TEMPO = 0.03               # so weit (Anteil) dürfen Beat-Längen um ein gemeinsames Tempo schwanken
LOCAL_SPAN = 4                  # Beats, über die local_bpm das Tempo an einer Stelle mittelt


SMOOTH = (3, 12)                # so viele Beats davor und danach zählen beim Glätten (steady): je ungenauer, desto mehr
_steady = []                    # [(beats, geglättetes Raster)], die zuletzt gebrauchten


def steady(grid):
    """Das Raster mit geglätteten Beats (dynamisch), sonst unverändert. Beatlisten werden nie verändert, nur ersetzt:
    Dieselbe Liste gibt wieder dasselbe Ergebnis."""
    beats = grid.get("beats") if grid else None
    if not beats or len(beats) < 8:
        return grid
    for known, result in _steady:
        if known is beats:
            return result
    result = {**grid, "beats": smoothed(beats)}
    _steady.append((beats, result))
    del _steady[:-4]
    return result


def smoothed(beats):
    """Jeder Beat auf der Ausgleichsgeraden durch seine Nachbarn. An einem Tempowechsel oder einer Naht (ein kürzerer
    oder längerer Beat) zählen nur die Nachbarn auf derselben Seite."""
    times = np.asarray(beats, float)
    count, gaps = len(times), np.diff(times)
    padded = np.pad(gaps, 3, mode="reflect")
    step = np.median(np.lib.stride_tricks.sliding_window_view(padded, 6), axis=1)      # Abstand um jeden Beat
    noise = 1.4826 * np.median(np.abs(np.diff(times, 2))) / math.sqrt(6)                # Messfehler eines Beats
    # So weit darf ein Nachbar von der erwarteten Stelle liegen; je ferner, desto ungenauer ist die Erwartung
    limit = np.minimum(max(0.006, 4 * noise), 0.15 * step)
    weights, moments, squares = np.ones(count), np.zeros(count), np.zeros(count)
    values, products = np.zeros(count), np.zeros(count)
    # Genau gemessenes kaum glätten: Ein Tempo, das wandert (live gespielt), läge sonst daneben
    reach = int(min(SMOOTH[1], max(SMOOTH[0], round(3000 * noise))))
    for side in (-1, 1):
        alive = np.ones(count, bool)
        for distance in range(1, reach + 1):
            n = side * distance
            index = np.arange(count) + n
            alive &= (index >= 0) & (index < count)
            apart = times[np.clip(index, 0, count - 1)] - times - n * step
            alive &= np.abs(apart) <= limit * (1 + distance / 4)
            weight = alive * (0.5 + 0.5 * math.cos(math.pi * distance / (reach + 1)))
            weights += weight
            moments += weight * n
            squares += weight * n * n
            values += weight * apart
            products += weight * n * apart
    spread = weights * squares - moments ** 2
    shift = np.where(spread > 1e-9, (squares * values - moments * products) / np.maximum(spread, 1e-9), 0.0)
    result = times + shift
    return beats if np.any(np.diff(result) <= 0) else result.tolist()


def looped(grid, loop, t):
    """(Raster, Beats) für ein Deck an der Stelle t, das vielleicht in der Schleife `loop` = (Anfang, Ende) läuft.

    Darin zählt ihre eigene Länge als glatte Zahl von Beats: Liegt das Ende ein paar ms neben dem Raster, rutschte der
    Takt sonst mit jedem Durchlauf weiter, und Sync zöge jedes Mal nach. Beats: Länge der Schleife, 0 ohne
    Schleife; None, wenn sie zu keinem Takt passt (der Versatz sagt dann nichts)."""
    grid = steady(grid)
    if not grid or not loop or not loop[0] - 0.001 <= t <= 2 * loop[1] - loop[0]:
        return grid, 0
    start, end = loop
    first = beat_phase(grid, start)
    length = beat_phase(grid, end) - first
    for step in (1.0, 0.5, 0.25, 0.125):
        count = round(length / step) * step
        if count and abs(length - count) <= max(0.1 * step, 0.01 * count):
            bpm = 60.0 * count / (end - start)
            return {"bpm": bpm, "offset": start - first * 60.0 / bpm}, count
    return grid, None


def seam_step(*jumps):
    """Kleinster gewollter Abstand für phase_error, wenn die Phase an den Nähten um so viele Beats springt: 1 (ganze
    Beats), bei einer Schleife von 1/2 oder 1 1/2 Beats 0.5 …"""
    return next((step for step in (1.0, 0.5, 0.25, 0.125) if all(abs(wrap(jump, step)) < 1e-6 for jump in jumps)), 0.0625)


def beat_phase(grid, t):
    """Beat-Phase zur Zeit t (Sekunden im Track); vor dem ersten und nach dem letzten Beat eines
    dynamischen Rasters mit dem Abstand der äußeren Beats weitergerechnet."""
    beats = grid.get("beats")
    if not beats or len(beats) < 2:
        return (t - grid["offset"]) * grid["bpm"] / 60.0
    i = max(0, min(bisect.bisect_right(beats, t) - 1, len(beats) - 2))
    return i + (t - beats[i]) / (beats[i + 1] - beats[i])


def time_at_phase(grid, phase):
    """Umkehrung von beat_phase: die Zeit (Sekunden) zur Beat-Phase."""
    beats = grid.get("beats")
    if not beats or len(beats) < 2:
        return grid["offset"] + phase * 60.0 / grid["bpm"]
    i = max(0, min(int(math.floor(phase)), len(beats) - 2))
    return beats[i] + (phase - i) * (beats[i + 1] - beats[i])


def shifted_by_beats(grid, t, count):
    """Die Stelle `count` Beats nach (negativ: vor) t, an derselben Stelle zwischen zwei Beats. Läge sie
    vor dem Trackanfang, die erste danach."""
    phase = beat_phase(grid, t) + count
    while time_at_phase(grid, phase) < 0.0:
        phase += 1.0
    return time_at_phase(grid, phase)


def beat_length(grid, t):
    """Länge eines Beats (Sekunden im Track) in der Nähe von t."""
    return time_at_phase(grid, beat_phase(grid, t) + 0.5) - time_at_phase(grid, beat_phase(grid, t) - 0.5)


def local_bpm(grid, t, span=LOCAL_SPAN):
    """Tempo (BPM) an der Stelle t: bei einem dynamischen Raster aus den Beats um t herum (über
    `span` Beats gemittelt, damit auf ms gerundete Beat-Zeiten nicht zittern), sonst das des Rasters.

    Gemittelt wird nur, was zusammenpasst: An einem Tempowechsel zählen die Beats des Abschnitts, in dem t
    liegt, und ein einzelner kürzerer oder längerer Beat an der Naht zählt nicht als Tempo."""
    beats = grid.get("beats")
    if not beats or len(beats) < 2:
        return grid["bpm"]
    phase = beat_phase(grid, t)
    i = max(0, min(int(math.floor(phase)), len(beats) - 2))
    around = [beats[j + 1] - beats[j] for j in range(max(0, i - 2), min(len(beats) - 1, i + 3))]
    middle = sorted(around)[len(around) // 2]
    if middle <= 0:
        return grid["bpm"]
    if max(around) - min(around) > 2 * SAME_TEMPO * middle:      # Naht: nur die passenden Beats
        fitting = [d for d in around if abs(d - middle) <= SAME_TEMPO * middle]
        return 60.0 * len(fitting) / sum(fitting)
    seconds = time_at_phase(grid, phase + span / 2.0) - time_at_phase(grid, phase - span / 2.0)
    return 60.0 * span / seconds if seconds > 0 else grid["bpm"]


def tempo_factor(bpm, master_bpm):
    """k aus FACTORS, mit dem das Deck (Original-BPM `bpm`) am wenigsten gepitcht werden muss, um
    k-mal so viele Beats zu spielen wie der Master (gespielte BPM `master_bpm`)."""
    return min(FACTORS, key=lambda k: abs(math.log(master_bpm * k / bpm)))


def matched_rate(bpm, master_bpm, k):
    """Tempo (1.0 = Original), mit dem das Deck k-mal so viele Beats spielt wie der Master."""
    return master_bpm * k / bpm


def wrap(x, step=1.0):
    """Abstand zum nächsten Vielfachen von `step`, −step/2 bis step/2 (1 = ganze Beats)."""
    return (x + step / 2) % step - step / 2


def phase_error(grid, position, master_grid, master_position, k=1.0, step=1.0):
    """Wie weit das Deck den Beats des Masters voraus ist, in Beats des Decks (−0.5 bis 0.5;
    negativ: hinterher). step: siehe seam_step."""
    return wrap(beat_phase(grid, position) - beat_phase(master_grid, master_position) * k, step)


def aligned_position(grid, position, master_grid, master_position, k=1.0):
    """Die Stelle nahe `position`, an der das Deck im Takt des Masters ist (höchstens ein halber Beat
    entfernt; läge sie vor dem Trackanfang, einen Beat später)."""
    phase = beat_phase(grid, position) - phase_error(grid, position, master_grid, master_position, k)
    t = time_at_phase(grid, phase)
    while t < 0.0:
        phase += 1.0
        t = time_at_phase(grid, phase)
    return t


def correction(error_seconds, time_constant=1.0, limit=0.04):
    """Tempo-Korrektur (z. B. −0.01 = 1 % langsamer), die einen Versatz von `error_seconds` (Echtzeit,
    positiv: voraus) in etwa `time_constant` Sekunden abbaut; höchstens ±limit."""
    return max(-limit, min(limit, -error_seconds / time_constant))
