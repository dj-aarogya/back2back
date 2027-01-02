"""Tempo ändern ohne andere Tonhöhe (Keylock), ohne GTK und GStreamer.

Der Ton läuft unverändert durch; nur an einzelnen Stellen springt die Wiedergabe mit einer kurzen Überblendung ein Stück vor
oder zurück. Dadurch liegt sie bis zu MAX ms neben der Stelle, an der sie dem Tempo nach sein müsste. Zwei Arten von
Überblendung bauen das ab:

- Kurz vor jedem deutlichen Anschlag (Kick, Hi-Hat) genau auf null: Der Schlag sitzt im Takt, auch gegen ein anderes Deck, und
  er überdeckt die Überblendung.
- Dazwischen erst, wenn es nötig wird, und wo die Wellen zusammenpassen: Gehaltene Töne und Akkorde leiern nicht.

scaletempo von GStreamer kennt keine Anschläge. Je nach Einstellung leierten gehaltene Töne, oder Schläge rutschten für einige
Takte um bis zu 20 ms weg und sprangen zurück (zwei Decks im Sync liefen hörbar auseinander).

Bei Originaltempo kommt heraus, was hineingeht, Sample für Sample."""
import numpy as np

RATE = 48000


def _ms(value):
    return int(value * RATE / 1000)


STEP = _ms(5)                   # so viel auf einmal weiter, wenn nichts zu tun ist
EARLY = _ms(4)                  # ab diesem Versatz überblenden, wenn es sehr gut passt …
MAX = _ms(12)                   # … ab diesem an der besten Stelle, die es gibt (reicht für Töne ab 42 Hz)
MATCH = 0.995                   # „passt sehr gut“: Ähnlichkeit der beiden Stücke
LONG = _ms(25)                  # Überblendung zwischen Anschlägen
SHORT, SOFT = _ms(3), _ms(10)   # … vor einem lauten, vor einem leisen Anschlag
LEAST = _ms(0.5)                # darunter lohnt vor einem Anschlag keine Überblendung
COARSE = 6                      # Suche nach der besten Stelle: erst jedes sechste Sample
GUARD = _ms(0.5)                # Abstand der Überblendung zum Anschlag
HOP = _ms(2.5)                  # Raster der Suche nach Anschlägen
APART = 20                      # Anschläge mindestens so viele HOP auseinander
MEMORY = 400                    # so viele HOP zurück reicht der Vergleich mit dem Lautesten
AHEAD = LONG + MAX + SOFT + 2 * STEP + 3 * HOP      # so viel Ton muss voraus da sein


class Stretcher:
    def __init__(self, rate=1.0):
        self.reset(rate)

    def reset(self, rate=1.0):
        self._buf = np.zeros((0, 2), np.float32)
        self._mono = np.zeros(0, np.float32)
        self._base = 0                          # Stelle (Samples am Eingang) des ersten Samples im Puffer
        self._in = 0                            # so viel ist angekommen
        self._out = 0                           # so viel ist ausgegeben
        self._pos = 0                           # Stelle, die als Nächstes ausgegeben wird
        self._plan = [(0, 0.0, rate)]           # ab Eingangsstelle, Ausgangsstelle: Tempo
        self._high = np.zeros(0)                # Lautstärke der Höhen und insgesamt je HOP
        self._full = np.zeros(0)
        self._hop0 = 0                          # Nummer des ersten HOP darin
        self._last_sample = 0.0
        self._onsets = []                       # [(Eingangsstelle, laut?)]
        self._last_onset = -APART
        self._passed = -RATE                    # letzter ausgegebener Anschlag (Eingangsstelle)

    @property
    def held(self):
        """Samples am Eingang, die noch nicht dran waren."""
        return self._in - self._wanted(self._out)

    @property
    def left(self):
        """So viele Samples kommen noch heraus, bis alles gespielt ist, was schon da ist (mit dem jeweiligen Tempo)."""
        return self._due(self._in) - self._out

    def set_rate(self, rate):
        """Neues Tempo ab dem nächsten Sample am Eingang; was schon da ist, läuft noch mit dem bisherigen."""
        start, out, old = self._plan[-1]
        if self._in == start:
            self._plan[-1] = (start, out, rate)
        else:
            self._plan.append((self._in, out + (self._in - start) / old, rate))

    def _wanted(self, out):
        """Stelle am Eingang, die zur Ausgangsstelle dem Tempo nach dran ist."""
        for start, at, rate in reversed(self._plan):
            if out >= at:
                return start + (out - at) * rate
        start, at, rate = self._plan[0]
        return start + (out - at) * rate

    def _due(self, place):
        """Umkehrung von _wanted."""
        for start, at, rate in reversed(self._plan):
            if place >= start:
                return at + (place - start) / rate
        start, at, rate = self._plan[0]
        return at + (place - start) / rate

    # ---------- Eingang ----------
    def process(self, samples):
        """samples: (n, 2) float32 -> was ausgegeben werden kann, (m, 2) float32."""
        if len(samples):
            mono = samples[:, 0] + 0.7 * samples[:, 1]      # nicht L+R: Gegenphasiges löschte sich aus
            self._buf = np.concatenate((self._buf, samples))
            self._mono = np.concatenate((self._mono, mono))
            self._in += len(samples)
            self._listen()
        out = []
        while self._pos + AHEAD <= self._in and self._wanted(self._out) + AHEAD <= self._in:
            out.append(self._next())
        self._forget()
        return np.concatenate(out) if out else np.zeros((0, 2), np.float32)

    def drain(self):
        """Den Rest ausgeben (Ende des Tracks, Umschalten des Keylocks); danach ist der Stretcher leer."""
        count = max(0, int(round(self._due(self._in))) - self._out)
        have = self._in - self._pos
        target = self._in - count               # von hier an reicht der Ton genau bis zum Ende
        out = []
        if target != self._pos and target >= self._base and count > 0:
            size = min(LONG, count, have)
            out.append(self._fade(target, size))
            count -= size
        out.append(self._copy(min(count, self._in - self._pos)))
        rate = self._plan[-1][2]
        self.reset(rate)
        return np.concatenate(out)

    def _forget(self):
        keep = min(self._pos, int(self._wanted(self._out))) - 2 * MAX - LONG
        drop = keep - self._base
        if drop > RATE // 10:
            self._buf, self._mono, self._base = self._buf[drop:], self._mono[drop:], keep
        while len(self._plan) > 1 and self._plan[1][1] <= self._out:
            self._plan.pop(0)

    def _listen(self):
        """Neue Anschläge: Die Höhen oder die Lautstärke steigen plötzlich."""
        first = self._hop0 + len(self._full)
        count = (self._in - first * HOP) // HOP
        if count <= 0:
            return
        piece = self._mono[first * HOP - self._base:(first + count) * HOP - self._base]
        high = np.diff(piece, prepend=self._last_sample)
        self._last_sample = piece[-1]
        self._high = np.concatenate((self._high, np.sqrt((high.reshape(count, HOP) ** 2).mean(1)) + 1e-5))
        self._full = np.concatenate((self._full, np.sqrt((piece.reshape(count, HOP) ** 2).mean(1)) + 1e-4))
        for i in range(len(self._full) - count, len(self._full)):
            hop = self._hop0 + i
            if i < 12 or hop - self._last_onset < APART:
                continue
            high, full, before = self._high[i], self._full[i], self._full[i - 12:i].max()
            recent = self._high[i - 12:i]               # 30 ms: mindestens eine Schwingung tiefer Töne
            sharp = (high > 2.5 * recent.mean() and high > 1.6 * recent.max()
                     and high > 0.15 * self._high[max(0, i - MEMORY):i + 1].max())
            loud = full > 2.2 * before and full > 0.3 * self._full[max(0, i - MEMORY):i + 1].max()
            if sharp or loud:
                start = max(self._base, (hop - 1) * HOP)
                edge = np.abs(np.diff(self._mono[start - self._base:(hop + 1) * HOP - self._base]))
                self._onsets.append((start + int(np.argmax(edge > 0.3 * edge.max())), full > 1.5 * before))
                self._last_onset = hop
        extra = len(self._full) - MEMORY - 12
        if extra > MEMORY:
            self._high, self._full, self._hop0 = self._high[extra:], self._full[extra:], self._hop0 + extra

    # ---------- Ausgang ----------
    def _copy(self, count):
        start = self._pos - self._base
        self._pos += count
        self._out += count
        return self._buf[start:start + count]

    def _fade(self, place, count):
        """Über count Samples zur Stelle place überblenden."""
        old, new = self._pos - self._base, place - self._base
        weight = (0.5 - 0.5 * np.cos(np.pi * (np.arange(count, dtype=np.float32) + 0.5) / count))[:, None].astype(np.float32)
        self._pos = place + count
        self._out += count
        return self._buf[old:old + count] * (1 - weight) + self._buf[new:new + count] * weight

    def _next(self):
        wanted = self._wanted(self._out)
        off = self._pos - wanted
        while self._onsets and (self._pos >= self._onsets[0][0] or wanted >= self._onsets[0][0]):
            self._passed = self._onsets.pop(0)[0]
        room = 1 << 60                              # Platz bis zum nächsten Anschlag
        if self._onsets:
            onset, masked = self._onsets[0]
            size = SHORT if masked else SOFT
            until = int(round(self._due(onset))) - self._out
            room = min(until, onset - self._pos) - size - GUARD     # was zuerst kommt: er selbst oder seine Zeit
            if room <= STEP:
                return self._before_onset(onset, until, size, max(0, room))
        rate = self._rate_now()
        size = LONG if abs(rate - 1.0) < 0.12 else LONG // 2
        if abs(off) > EARLY and room > size + STEP:
            place = self._match(wanted, off, size, rate)
            if place is not None:
                return self._fade(place, size)
        return self._copy(STEP)

    def _rate_now(self):
        return next(rate for _start, at, rate in reversed(self._plan) if self._out >= at or at == self._plan[0][1])

    def _before_onset(self, onset, until, size, wait):
        """Bis zum Anschlag: Er kommt genau dann, wenn er dran ist."""
        out = [self._copy(wait)] if wait else []
        until -= wait
        place = onset - until                       # von hier an stimmt der Abstand zum Anschlag
        size = min(size, until, onset - self._pos)
        if abs(place - self._pos) >= LEAST and size > 0 and place >= self._base:
            out.append(self._fade(place, size))
        rest = onset - self._pos + 2 * GUARD        # den Anschlag selbst nicht anrühren
        out.append(self._copy(max(1, rest)))
        return np.concatenate(out)

    def _match(self, wanted, off, size, rate):
        """Die Stelle, zu der die Wiedergabe am besten springt, oder None, wenn es noch warten kann."""
        middle = int(wanted + (rate - 1.0) * size / 2)      # während der Überblendung geht es weiter
        low, high = middle - MAX, middle + MAX
        if off > 0:                                 # zurück, aber nicht noch einmal über den letzten Anschlag
            low, high = max(low, self._passed + 2 * GUARD), min(high, self._pos - int(off / 2))
        else:
            low = max(low, self._pos - int(off / 2))
        low, high = max(low, self._base), min(high, self._in - size)
        if high <= low:
            return None
        piece = self._mono[self._pos - self._base:self._pos - self._base + size]
        near = self._mono[low - self._base:high - self._base + size]
        rough, _like = self._best(near[::COARSE], piece[::COARSE])      # erst grob, das spart viel Rechnen
        first = max(0, (rough - 2) * COARSE)
        best, like = self._best(near[first:first + 4 * COARSE + size], piece)
        return low + first + best if like > MATCH or abs(off) >= MAX else None

    @staticmethod
    def _best(near, piece):
        """(Stelle in near, an der piece am besten passt, Ähnlichkeit dort)."""
        size = len(piece)
        power = np.concatenate(((0.0,), np.cumsum(near.astype(np.float64) ** 2)))
        norm = np.sqrt(np.maximum(power[size:] - power[:-size], 0.0) * float((piece ** 2).sum())) + 1e-6
        like = np.correlate(near, piece, "valid") / norm
        best = int(np.argmax(like))
        return best, like[best]
