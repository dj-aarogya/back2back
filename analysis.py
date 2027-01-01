"""Audioanalyse: Wellenform, Tempo, Beat-Raster und Tonart.

Benötigt numpy (Debian/Mint: sudo apt install python3-numpy) und zum Dekodieren GStreamer.
Gerechnet wird mit 22 kHz Mono und 100 Bildern pro Sekunde (ein Bild = 10 ms).

Ablauf: decode_mono() -> analyze_samples() liefert Wellenform, Onset-Verlauf und ein konstantes
Raster (Tempo plus Zeit des ersten Beats) sowie die Tonart (estimate_key). dynamic_beats()
verfolgt auf Wunsch die einzelnen Beats, wenn das Tempo schwankt.
"""
import hashlib
import os

import numpy as np

SR = 22000                 # Abtastrate der Analyse
HOP = 220                  # Schrittweite in Samples: 100 Bilder pro Sekunde
FPS = SR / HOP
NFFT = 1024

# Frequenzbereiche als FFT-Bin-Grenzen (Bin = SR / NFFT = 21,5 Hz): tief, mittel, hoch
BANDS = ((1, 12), (12, 140), (140, NFFT // 2 + 1))
BAND_FLUX_WEIGHTS = (1.5, 1.0, 0.5)         # Tiefen (Bassdrum) zählen für das Tempo am meisten
# Zeitversatz zwischen dem Maximum des Onset-Verlaufs und dem tatsächlichen Einsatz (Sekunden);
# mit synthetischen Klicks ausgemessen (siehe Tests)
ONSET_DELAY = -0.0085
HIT_MIN_QUALITY = 2.0         # ab dieser Schärfe bestimmen die Schläge (hit_onset) die Lage der Beats


# ---------- Dekodieren ----------
def background_priority():
    """Den aufrufenden Thread niedriger einplanen (nur Linux): Dekodieren und Analysieren sollen
    der Wiedergabe keine Rechenzeit wegnehmen, sonst setzt der Ton unter Last aus."""
    try:
        import threading
        os.setpriority(os.PRIO_PROCESS, threading.get_native_id(), 10)
    except (AttributeError, OSError):
        pass


def decode_mono(path, rate=SR, progress=None, start=0.0, length=None):
    """Dekodiert eine Audiodatei mit GStreamer zu Mono-float32 mit der Abtastrate `rate`, auf Wunsch
    nur `length` Sekunden ab `start`.

    progress(sekunden) wird gelegentlich aufgerufen. Wirft RuntimeError, wenn GStreamer fehlt oder
    die Datei nicht gelesen werden kann.
    """
    try:
        import gi
        gi.require_version("Gst", "1.0")
        from gi.repository import Gst
    except (ImportError, ValueError) as err:
        raise RuntimeError("GStreamer ist nicht installiert (gir1.2-gstreamer-1.0).") from err
    Gst.init(None)

    uri = Gst.filename_to_uri(os.path.abspath(path)) if hasattr(Gst, "filename_to_uri") else None
    if uri is None:
        from gi.repository import GLib
        uri = GLib.filename_to_uri(os.path.abspath(path), None)
    pipeline = Gst.parse_launch(
        f'uridecodebin uri="{uri}" ! audioconvert ! audioresample ! '
        f'audio/x-raw,format=F32LE,channels=1,rate={rate} ! appsink name=sink sync=false')
    sink = pipeline.get_by_name("sink")
    bus, error = pipeline.get_bus(), None
    chunks, total = [], 0
    limit = None if length is None else int(round(length * rate))
    # Etwas früher einsteigen und nach Zeitstempel schneiden; der erste Puffer nach dem Sprung zählt nicht:
    # Bei m4a enthält er bis zu 20 ms Ton von vor der Stelle, die er angibt
    lead = start - 0.25
    surplus = int(round(start * rate)) if lead <= 0 else None     # so viele Samples vorn weg
    try:
        if lead > 0:
            pipeline.set_state(Gst.State.PAUSED)
            pipeline.get_state(10 * Gst.SECOND)
            pipeline.seek_simple(Gst.Format.TIME, Gst.SeekFlags.FLUSH | Gst.SeekFlags.ACCURATE,
                                 int(lead * Gst.SECOND))
        pipeline.set_state(Gst.State.PLAYING)
        while True:
            sample = sink.emit("try-pull-sample", Gst.SECOND // 2)
            if sample is None:
                # Fehlt die Datei oder ist sie unlesbar, kommt nur eine Fehlermeldung und nie ein Ende
                error = bus.pop_filtered(Gst.MessageType.ERROR)
                if error is not None or sink.get_property("eos"):
                    break
                continue
            buffer = sample.get_buffer()
            if surplus is None:
                surplus = -1
                continue
            if surplus < 0:
                surplus = max(0, int(round((start - buffer.pts / Gst.SECOND) * rate)))
            ok, info = buffer.map(Gst.MapFlags.READ)
            if ok:
                chunks.append(np.frombuffer(bytes(info.data), dtype=np.float32).copy())
                buffer.unmap(info)
                total += len(chunks[-1])
                if progress and len(chunks) % 200 == 0:
                    progress(total / rate)
                if limit is not None and total >= surplus + limit:
                    break
        error = error or bus.pop_filtered(Gst.MessageType.ERROR)
        if error is not None and not chunks:
            raise RuntimeError(error.parse_error()[0].message)
    finally:
        pipeline.set_state(Gst.State.NULL)
    if not chunks:
        raise RuntimeError("Die Datei enthält kein lesbares Audio.")
    return np.concatenate(chunks)[surplus:][:limit]


# ---------- Spektrum, Wellenform, Onset-Verlauf ----------
def spectral_features(samples):
    """Gibt (onset, onset_low, onset_mid, bands) zurück.

    onset:     Verlauf der Einsätze (positive Änderung des Spektrums, gewichtet nach Bändern),
               ein Wert pro Bild
    onset_low: dasselbe nur für die tiefen Frequenzen (Bassdrum, Bass)
    onset_mid: dasselbe nur für die mittleren (Anschlag der Bassdrum, Snare)
    bands:     Form (Bilder, 3) mit der Lautstärke je Band (tief, mittel, hoch)
    """
    window = np.hanning(NFFT).astype(np.float32)
    padded = np.pad(samples.astype(np.float32), (NFFT // 2, NFFT // 2))
    frames = np.lib.stride_tricks.sliding_window_view(padded, NFFT)[::HOP]
    n = len(frames)
    onset = np.zeros(n, dtype=np.float32)
    onset_low = np.zeros(n, dtype=np.float32)
    onset_mid = np.zeros(n, dtype=np.float32)
    bands = np.zeros((n, len(BANDS)), dtype=np.float32)
    prev = None
    chunk = 2048
    for start in range(0, n, chunk):
        block = np.asarray(frames[start:start + chunk]) * window
        mag = np.abs(np.fft.rfft(block, axis=1)).astype(np.float32) * (4.0 / NFFT)
        logmag = np.log1p(mag * 50.0)
        diff = np.empty_like(logmag)
        diff[0] = logmag[0] - prev if prev is not None else 0.0
        diff[1:] = logmag[1:] - logmag[:-1]
        prev = logmag[-1]
        np.maximum(diff, 0.0, out=diff)
        for b, ((lo, hi), weight) in enumerate(zip(BANDS, BAND_FLUX_WEIGHTS)):
            onset[start:start + len(block)] += weight * diff[:, lo:hi].sum(axis=1)
            bands[start:start + len(block), b] = np.sqrt((mag[:, lo:hi] ** 2).sum(axis=1))
        onset_low[start:start + len(block)] = diff[:, BANDS[0][0]:BANDS[0][1]].sum(axis=1)
        onset_mid[start:start + len(block)] = diff[:, BANDS[1][0]:BANDS[1][1]].sum(axis=1)
    return onset, onset_low, onset_mid, bands


def make_waveform(samples, bands):
    """Wellenform als uint8-Feld (Bilder, 4): Spitzenwert, tief, mittel, hoch (je 0 bis 255)."""
    n = len(bands)
    peaks = np.abs(samples).astype(np.float32)
    peaks = np.pad(peaks, (HOP // 2, n * HOP))[:n * HOP].reshape(n, HOP).max(axis=1)
    data = np.empty((n, 4), dtype=np.float32)
    data[:, 0] = peaks
    data[:, 1:] = np.sqrt(bands)                    # Wurzel: leise Anteile werden sichtbarer
    for c in range(4):
        scale = np.percentile(data[:, c], 99.5) if n else 1.0
        data[:, c] = np.clip(data[:, c] / (scale or 1.0), 0.0, 1.0)
    return (data * 255.0).astype(np.uint8)


def prepare_onset(onset, fps=FPS):
    """Zieht den lokalen Mittelwert ab (Fenster 1 s) und schneidet Negatives ab."""
    win = max(3, int(fps))
    kernel = np.ones(win, dtype=np.float32) / win
    local_mean = np.convolve(onset, kernel, mode="same")
    env = np.maximum(onset - local_mean, 0.0)
    return env


def hit_onset(env_low, env_mid):
    """Verlauf der Schläge: Einsätze, die tief und in der Mitte zugleich kommen, zählen doppelt. Das tut die Bassdrum mit
    ihrem Anschlag; ein Bass zwischen den Beats ist nur tief, eine Stimme nur weiter oben."""
    return env_low / (env_low.max() or 1.0) + env_mid / (env_mid.max() or 1.0)


# ---------- Tempo und Raster ----------
def _autocorrelation(env):
    x = np.convolve(env, (0.25, 0.5, 0.25), mode="same")           # etwas breitere Spitzen: Swing, von Hand gespielt
    x = x - x.mean()
    n = len(x)
    spectrum = np.fft.rfft(x, 2 * n)
    ac = np.fft.irfft(spectrum * np.conj(spectrum))[:n]
    return ac / ac[0] if ac[0] > 0 else None


def estimate_tempo(env, fps=FPS, bpm_min=70.0, bpm_max=180.0, env_low=None, centre=140.0):
    """Grobes Tempo (BPM) aus der Autokorrelation des Onset-Verlaufs (env_low: der tiefen Frequenzen, zählt halb mit).

    Ein Beat dauert selten eine ganze Zahl von Bildern (135 BPM: 44,4). Die Abstände laufen deshalb in Zwanzigstelbildern;
    auf ganze gerundet gewann sonst leicht 2/3 des Tempos (90 BPM: 66,7), dessen Vielfache zufällig besser fallen.
    Am meisten zählt, ob sich die Musik nach einem und nach zwei Takten wiederholt: Rhythmen gegen den Beat tun das nicht.
    """
    ac = _autocorrelation(env)
    if ac is None:
        return 120.0
    low = _autocorrelation(env_low) if env_low is not None else None
    if low is not None:
        ac = ac + 0.5 * low
    lags = np.arange(int(fps * 1200.0 / bpm_max), int(fps * 1200.0 / bpm_min) + 2) / 20.0
    frames = np.arange(len(ac))
    score = np.zeros(len(lags))
    for beats, weight in ((1, 0.5), (2, 0.5), (4, 1.0), (8, 1.0)):
        score += weight * np.interp(lags * beats, frames, ac, right=0.0)
    bpm = 60.0 * fps / lags
    score *= np.exp(-0.5 * np.log2(bpm / centre) ** 2)   # halbes oder doppeltes Tempo: lieber um centre
    return float(bpm[int(np.argmax(score))])


def _fold(env_up, bpm, fps_up):
    """Faltet den Verlauf auf eine Beat-Länge und gibt (Histogramm, Länge in Bildern) zurück."""
    period = 60.0 * fps_up / bpm
    bins = int(round(period))
    pos = np.arange(len(env_up)) % period
    idx = np.minimum((pos / period * bins).astype(np.int64), bins - 1)
    hist = np.bincount(idx, weights=env_up, minlength=bins)
    kernel = np.array([1, 2, 3, 2, 1], dtype=np.float64)
    kernel /= kernel.sum()
    padded = np.concatenate([hist[-2:], hist, hist[:2]])             # zyklisch glätten
    smooth = np.convolve(padded, kernel, mode="valid")
    return smooth, period


def refine_grid(env, bpm0, env_hit=None, fps=FPS, upsample=4):
    """Feintuning von Tempo und Phase des konstanten Rasters.

    Sucht das Tempo (um bpm0 herum), bei dem die Einsätze am besten auf ein gleichmäßiges
    Raster fallen. Die Phase (wo die Beats liegen) bestimmt, wenn möglich, der Verlauf der
    Schläge (env_hit, siehe hit_onset): Bassdrums liegen auf dem Beat, Hi-Hats und Bässe oft dazwischen.
    Gibt (bpm, Zeit des ersten Beats in Sekunden, Güte, Schläge_verwendet) zurück.
    """
    n = len(env)
    grid = np.arange(n * upsample) / upsample
    env_up = np.interp(grid, np.arange(n), env)
    fps_up = fps * upsample

    def score(bpm):
        smooth, period = _fold(env_up, bpm, fps_up)
        k = int(np.argmax(smooth))
        return smooth[k], k, period, smooth

    best = (-1.0, bpm0)
    for bpm in np.arange(bpm0 * 0.97, bpm0 * 1.03, 0.05):             # grob
        value = score(bpm)[0]
        if value > best[0]:
            best = (value, bpm)
    centre = best[1]
    fine = np.arange(centre - 0.06, centre + 0.0601, 0.002)            # fein
    values = np.array([score(bpm)[0] for bpm in fine])
    good = np.flatnonzero(values >= 0.998 * values.max())            # bei kurzen Tracks liegen viele gleichauf:
    best = (values.max(), float(fine[good].mean()))                  # die Mitte davon

    value, k, period, smooth = score(best[1])
    quality = float(value / (smooth.mean() or 1.0))
    hit_used = False
    if env_hit is not None:
        smooth_hit, _ = _fold(np.interp(grid, np.arange(n), env_hit), best[1], fps_up)
        if smooth_hit.max() / (smooth_hit.mean() or 1.0) >= HIT_MIN_QUALITY:
            smooth, k = smooth_hit, int(np.argmax(smooth_hit))
            hit_used = True
    phase = (k + 0.5) / len(smooth) * period / fps_up                 # Sekunden
    return float(best[1]), phase, quality, hit_used


def analyze_samples(samples, bpm_range=(70.0, 180.0)):
    """Komplette Analyse: Wellenform, Onset-Verlauf und konstantes Raster.

    Gibt ein dict zurück: duration, waveform (uint8, Bilder x 4), bpm, offset (Zeit des ersten
    Beats, Sekunden), quality, key = (Tonhöhenklasse, Moll?, Sicherheit) sowie beat_env, den
    Onset-Verlauf für dynamic_beats(): der der
    Schläge, wenn diese die Lage der Beats bestimmt haben, sonst der gesamte.
    """
    onset, onset_low, onset_mid, bands = spectral_features(samples)
    env = prepare_onset(onset)
    env_low = prepare_onset(onset_low)
    env_hit = hit_onset(env_low, prepare_onset(onset_mid))
    coarse = estimate_tempo(env, bpm_min=bpm_range[0], bpm_max=bpm_range[1], env_low=env_low)
    bpm, phase, quality, hit_used = refine_grid(env, coarse, env_hit=env_hit)
    period = 60.0 / bpm
    offset = (phase - ONSET_DELAY) % period
    key_pitch, key_minor, key_confidence = estimate_key(samples)
    return {"duration": len(samples) / SR, "waveform": make_waveform(samples, bands),
            "beat_env": env_hit if hit_used else env, "bpm": bpm, "offset": offset,
            "quality": quality, "key": (key_pitch, key_minor, key_confidence)}


# ---------- Tonart ----------
KEY_NFFT = 8192                 # 2,7 Hz je Bin: reicht ab etwa 60 Hz für Halbtöne
KEY_HOP = 4096
KEY_FMIN, KEY_FMAX = 55.0, 1050.0   # A1 bis C6; höher stören vor allem Obertöne (5. = Dur-Terz)
KEY_BASS_MAX = 250.0                # der Bass spielt meist den Grundton: zählt doppelt
# Tonart-Profile (Gewicht je Tonstufe ab dem Grundton): Durchschnitt der Profile von
# Krumhansl-Kessler und Temperley, je auf Summe 1 gebracht
_KK_MAJOR = (6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88)
_KK_MINOR = (6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17)
_TP_MAJOR = (5.0, 2.0, 3.5, 2.0, 4.5, 4.0, 2.0, 4.5, 2.0, 3.5, 1.5, 4.0)
_TP_MINOR = (5.0, 2.0, 3.5, 4.5, 2.0, 4.0, 2.0, 4.5, 3.5, 2.0, 1.5, 4.0)


def _profile(*profiles):
    total = np.zeros(12)
    for p in profiles:
        p = np.asarray(p, dtype=np.float64)
        total += p / p.sum()
    return total


KEY_PROFILES = (_profile(_KK_MAJOR, _TP_MAJOR), _profile(_KK_MINOR, _TP_MINOR))


def _chroma_matrix(sr, nfft):
    """Verteilt die FFT-Bins auf die 12 Tonhöhenklassen (C = 0), mit dreieckigem Übergang
    zwischen Nachbartönen; Bins außerhalb KEY_FMIN–KEY_FMAX zählen nicht."""
    freqs = np.arange(nfft // 2 + 1) * sr / nfft
    matrix = np.zeros((nfft // 2 + 1, 12))
    valid = (freqs >= KEY_FMIN) & (freqs <= KEY_FMAX)
    midi = 69.0 + 12.0 * np.log2(np.maximum(freqs, 1e-6) / 440.0)
    for semitone_offset in (-1, 0, 1):
        target = np.round(midi) + semitone_offset
        weight = np.maximum(0.0, 1.0 - np.abs(midi - target))
        matrix[np.arange(len(freqs)), (target.astype(int) % 12)] += np.where(valid, weight, 0.0)
    return matrix


def chromagram(samples, sr=SR):
    """Mittleres Chroma (12 Werte, Summe 1) über das ganze Stück. Je Bild wird das Spektrum
    logarithmisch gestaucht und um seinen gleitenden Mittelwert über die Frequenz bereinigt, damit
    Schlagzeug und Rauschen (breitbandig) weniger zählen als Töne (schmale Spitzen)."""
    samples = np.asarray(samples, dtype=np.float32)
    if len(samples) < KEY_NFFT:
        return np.zeros(12)
    window = np.hanning(KEY_NFFT).astype(np.float32)
    frames = np.lib.stride_tricks.sliding_window_view(samples, KEY_NFFT)[::KEY_HOP]
    matrix = _chroma_matrix(sr, KEY_NFFT)
    freqs = np.arange(KEY_NFFT // 2 + 1) * sr / KEY_NFFT
    matrix = matrix + matrix * (freqs < KEY_BASS_MAX)[:, None]
    half = 15                                           # gleitender Mittelwert über 31 Bins
    total = np.zeros(12)
    for start in range(0, len(frames), 256):
        block = np.asarray(frames[start:start + 256]) * window
        mag = np.abs(np.fft.rfft(block, axis=1))
        logmag = np.log1p(mag * 10.0)
        padded = np.pad(logmag, ((0, 0), (half + 1, half)), mode="edge")
        sums = np.cumsum(padded, axis=1)
        background = (sums[:, 2 * half + 1:] - sums[:, :-2 * half - 1]) / (2 * half + 1)
        peaks = np.maximum(logmag - background, 0.0)
        chroma = peaks @ matrix                         # Bilder x 12
        norms = chroma.sum(axis=1, keepdims=True)
        loud = norms[:, 0] > 1e-6
        total += (chroma[loud] / norms[loud]).sum(axis=0)
    return total / total.sum() if total.sum() > 0 else total


def key_from_chroma(chroma):
    """Chroma -> (Tonhöhenklasse, Moll?, Sicherheit). Sicherheit = Abstand der besten zur
    zweitbesten Korrelation (0 = unsicher, ab etwa 0,1 recht klar); (None, None, 0) ohne Töne."""
    chroma = np.asarray(chroma, dtype=np.float64)
    if not chroma.any():
        return None, None, 0.0
    scores = []
    for minor, profile in enumerate(KEY_PROFILES):
        for pitch in range(12):
            r = np.corrcoef(chroma, np.roll(profile, pitch))[0, 1]
            scores.append((r, pitch, bool(minor)))
    scores.sort(reverse=True)
    best, second = scores[0], scores[1]
    return best[1], best[2], float(best[0] - second[0])


def estimate_key(samples, sr=SR):
    """Tonart eines Stücks: (Tonhöhenklasse 0 = C … 11 = B, Moll?, Sicherheit)."""
    return key_from_chroma(chromagram(samples, sr))


# ---------- Dynamisches Raster ----------
def dynamic_beats(env, bpm, fps=FPS, tightness=60.0):
    """Verfolgt die einzelnen Beats (Programmierung nach Ellis) und gibt ihre Zeiten zurück.

    `tightness` bestimmt, wie streng sich die Abstände am Tempo `bpm` orientieren (größer = starrer).
    """
    local = env / (float(env.std()) or 1.0)
    local = np.convolve(local, [0.25, 0.5, 0.25], mode="same")
    n = len(local)
    period = 60.0 * fps / bpm
    wmin, wmax = int(round(period / 2)), int(round(2 * period))
    win = np.arange(wmin, wmax + 1)
    cost = -tightness * np.log(win / period) ** 2

    pad = wmax
    cum = np.zeros(n + pad)
    back = np.full(n, -1, dtype=np.int64)
    for i in range(n):
        j = pad + i
        cand = cum[j - win] + cost
        k = int(np.argmax(cand))
        best = cand[k]
        if best > 0:
            cum[j] = local[i] + best
            back[i] = i - win[k]
        else:                                        # neuer Anfang der Kette
            cum[j] = local[i]
    last = int(np.argmax(cum[pad:]))
    frames = []
    while last >= 0:
        frames.append(last)
        last = int(back[last])
    frames.reverse()

    times = []
    for f in frames:                                  # Spitze auf Zehntelbild genau
        offset = 0.0
        if 0 < f < n - 1:
            a, b, c = env[f - 1], env[f], env[f + 1]
            denom = a - 2 * b + c
            if denom != 0:
                offset = float(np.clip(0.5 * (a - c) / denom, -1.0, 1.0))
        times.append((f + offset) / fps - ONSET_DELAY)
    return times


def extend_beats(beats, duration):
    """Setzt eine Beat-Liste vor dem ersten und nach dem letzten Beat im mittleren Abstand fort."""
    if len(beats) < 2:
        return beats
    intervals = sorted(b - a for a, b in zip(beats, beats[1:]))
    median = intervals[len(intervals) // 2]
    result = list(beats)
    t = result[0] - median
    while t >= 0:
        result.insert(0, t)
        t -= median
    t = result[-1] + median
    while t <= duration:
        result.append(t)
        t += median
    return result


def fit_constant(beats):
    """Bestes konstantes Raster zu einer Beat-Liste: (bpm, offset, größte Abweichung in Sekunden)."""
    idx = np.arange(len(beats))
    slope, intercept = np.polyfit(idx, beats, 1)
    deviation = float(np.max(np.abs(np.asarray(beats) - (intercept + slope * idx))))
    return 60.0 / float(slope), float(intercept), deviation


# ---------- Zwischenspeicher für Wellenformen ----------
def cache_dir():
    base = os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache")
    folder = os.path.join(base, "back2back", "waveforms")
    os.makedirs(folder, exist_ok=True)
    return folder


def _cache_file(path):
    try:
        stat = os.stat(path)
    except OSError:
        return None
    key = f"{os.path.abspath(path)}|{stat.st_mtime_ns}|{stat.st_size}"
    return os.path.join(cache_dir(), hashlib.sha1(key.encode("utf-8")).hexdigest() + ".npz")


def load_cached_waveform(path):
    """(Wellenform, Dauer) aus dem Zwischenspeicher oder None."""
    file = _cache_file(path)
    if file and os.path.isfile(file):
        try:
            with np.load(file) as data:
                return data["waveform"], float(data["duration"])
        except (OSError, ValueError, KeyError):
            return None
    return None


def save_cached_waveform(path, waveform, duration):
    file = _cache_file(path)
    if file:
        try:
            np.savez_compressed(file, waveform=waveform, duration=duration)
        except OSError:
            pass