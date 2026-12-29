"""Weather fax: charts that coast stations and weather services send on shortwave, line by line. Works from sound, without internet.

Black and white are two tones (1500 and 2300 Hz). A chart begins with a start tone (300 changes a second) and half a minute of lines with one short pulse, which show
where the edge is; it ends with 450 changes a second. 120 lines a minute, index of cooperation 576: that is what weather services use (WMO-No. 386).
Reader(rate).feed(sound) gives the charts that ended; Reader.chart is the one being received."""
import time

import numpy as np
from scipy import signal

BLACK, WHITE = 1500, 2300
MIDDLE, SWING = (BLACK + WHITE) / 2, (WHITE - BLACK) / 2
WIDE = 1810                     # dots in a line: 576 times pi
LINE_S = 0.5
LONGEST_S = 1500                # no chart takes 25 minutes; the stop tone was missed then
START, STOP = 300, 450          # changes a second
PHASING_S = 45                  # so long the pulse is waited for
LEAST = 60                      # lines: less isn't a chart


def shades(x, rate, state):
    """Sound -> how white it is (0 black, 1 white), at a lower rate. state: a dict that keeps what the next piece needs."""
    if not state:
        d = next(k for k in range(rate // 6000, 0, -1) if rate % k == 0)
        state.update(d=d, taps=signal.firwin(8 * d + 1, 900, fs=rate), old=np.zeros(8 * d), n=0, last=1 + 0j)
    d, taps = state["d"], state["taps"]
    n = len(x) // d * d
    x = x[:n]
    y = x * np.exp(-2j * np.pi * MIDDLE / rate * ((state["n"] + np.arange(n)) % rate))
    state["n"] = (state["n"] + n) % rate
    y = np.concatenate([state["old"], y])
    state["old"] = y[len(y) - 8 * d:]
    z = signal.upfirdn(taps, y, 1, d)[8:8 + n // d]
    f = np.angle(z * np.conj(np.concatenate([[state["last"]], z[:-1]]))) * (rate / d) / (2 * np.pi)
    state["last"] = z[-1] if len(z) else state["last"]
    return np.clip((f + SWING) / (2 * SWING), -0.25, 1.25)


def tone(v, fs, changes):
    """How much of the changing in this second is at that pace, 0..1."""
    v = v - v.mean()
    p = np.abs(np.fft.rfft(v * np.hanning(len(v)))) ** 2
    k = int(round(changes * len(v) / fs))
    return float(p[k - 4:k + 5].sum() / (p[2:].sum() + 1e-9))


def pulse(v, period):
    """Where the short pulse of the phasing lines is (0..1 of a line), or None. It may be white on black or black on white."""
    k = int(len(v) // period)
    if k < 8:
        return None
    at = (np.arange(k)[:, None] * period + np.arange(200) * period / 200).astype(int)
    rows = v[at]
    m = np.median(rows, 0)
    dark = np.median(m) < 0.5
    on = m > 0.5 if dark else m < 0.5
    if not 4 <= on.sum() <= 24 or np.mean(np.abs(rows - m)) > 0.25:
        return None
    a = np.angle(np.sum(np.exp(2j * np.pi * np.flatnonzero(on) / 200)))
    return float(a / (2 * np.pi) % 1)


class Chart:
    def __init__(self, at, edge, hz):
        self.at, self.edge, self.hz = at, edge, hz          # edge: whether the start of the lines is known
        self.rows, self.whole = [], False
        self.ppm = 0


class Reader:
    def __init__(self, rate, hz=None, clock=time.time):
        self.rate, self.hz, self.clock = rate, hz, clock
        self.state, self.v, self.fs = {}, np.zeros(0), None
        self.chart, self.phase, self.since = None, "waiting", 0         # waiting, phasing, chart
        self.over = 0

    def feed(self, x):
        self.v = np.concatenate([self.v, shades(np.asarray(x, float), self.rate, self.state)])
        self.fs = self.rate / self.state["d"]
        done = []
        while True:
            fs = int(self.fs)
            if self.phase == "waiting":
                if len(self.v) < fs:
                    return done
                if tone(self.v[:fs], self.fs, START) > 0.5:
                    self.phase, self.since = "phasing", 0
                self.v = self.v[fs // 2:]
            elif self.phase == "phasing":
                if len(self.v) < 10 * fs:
                    return done
                if tone(self.v[:fs], self.fs, START) > 0.3:
                    self.v = self.v[fs // 2:]
                    continue
                p = pulse(self.v[:10 * fs], self.fs * LINE_S)
                self.since += 1
                if p is not None:
                    line = self.fs * LINE_S
                    self.v = self.v[int(p * line):]
                    self.begin(True)
                elif self.since > PHASING_S:
                    self.phase = "waiting"
                else:
                    self.v = self.v[fs:]
            else:
                line = self.fs * LINE_S
                if len(self.v) < self.over + line + 2:
                    return done
                at = self.over + (np.arange(WIDE) + 0.5) * line / WIDE - 0.5
                self.chart.rows.append(np.interp(at, np.arange(len(self.v)), self.v).astype(np.float32))
                self.over += line
                drop = int(self.over)
                if drop > 1:
                    self.tail = np.concatenate([self.tail, self.v[:drop]])[-fs:]
                    self.v, self.over = self.v[drop:], self.over - drop
                if len(self.tail) == fs and tone(self.tail, self.fs, STOP) > 0.5:
                    self.chart.rows = self.chart.rows[:-2]          # those hold the stop tone
                    done += self.end(True)
                elif len(self.tail) == fs and len(self.chart.rows) > 20 and tone(self.tail, self.fs, START) > 0.5:
                    done += self.end(False)                         # the next one begins: the stop was missed
                    self.phase = "phasing"
                elif len(self.chart.rows) * LINE_S > LONGEST_S:
                    done += self.end(False)

    def begin(self, edge=False):
        """edge False: from the middle, because the person says so."""
        self.phase, self.over, self.since = "chart", 0, 0
        self.tail = np.zeros(0)
        self.chart = Chart(self.clock(), edge, self.hz)

    def end(self, whole=False):
        c, self.chart, self.phase = self.chart, None, "waiting"
        if c and c.edge:                # the rest of the lines with only the pulse
            side = WIDE // 60
            only = 0
            while only < min(70, len(c.rows)) and abs(np.mean(np.r_[c.rows[only][:side], c.rows[only][-side:]]) - (m := np.mean(c.rows[only][120:-120]))) > 0.5 and np.mean(np.abs(c.rows[only][120:-120] - m)) < 0.25:
                only += 1
            del c.rows[:only]
        if not c or len(c.rows) < LEAST:
            return []
        c.whole = whole
        return [c]


def straight(rows):
    """The clocks of the sender and of the receiver differ a little, and the chart leans over. Returns by how many dots a line."""
    a = rows[:, :WIDE // 5 * 5].reshape(len(rows), -1, 5).mean(2)
    a = a - a.mean(1, keepdims=True)
    n = len(a)
    cols = np.arange(a.shape[1])

    def sharp(lean):
        k = (cols[None, :] + np.round(np.arange(n) * lean / 5).astype(int)[:, None]) % a.shape[1]
        return float(np.sum(np.diff(np.take_along_axis(a, k, 1).mean(0)) ** 2))         # upright edges are the sharpest
    flat = sharp(0)
    most = 0.0003 * WIDE                    # 300 millionths
    tries = np.arange(-most, most + 1e-9, 5 / n)
    s = [sharp(t) for t in tries]
    best = float(tries[int(np.argmax(s))])
    for step in (2 / n, 0.8 / n):
        near = [best + k * step for k in (-2, -1, 0, 1, 2)]
        best = max(near, key=sharp)
    return best if sharp(best) > 1.15 * flat else 0.0


def picture(chart, lean=None):
    """The chart as an array of greys (0 black .. 255 white), upright, with its edge at the edge."""
    rows = np.array(chart.rows)
    if len(rows) > 100:
        lean = straight(rows) if lean is None else lean
        if lean:
            x = np.arange(WIDE)
            rows = np.array([np.interp((x + i * lean) % WIDE, np.arange(WIDE + 1), np.append(r, r[0])) for i, r in enumerate(rows)])
    if not chart.edge and len(rows) > 100:              # the edge is in the middle of the widest strip where nothing happens
        quiet = np.std(rows, 0)
        quiet = np.convolve(np.concatenate([quiet[-20:], quiet, quiet[:20]]), np.ones(41) / 41, "valid")
        still = quiet < np.quantile(quiet, 0.02) * 1.5 + 0.01
        best, run, twice = (0, 0), 0, np.concatenate([still, still])
        for i, s in enumerate(twice):
            run = run + 1 if s else 0
            if run > best[0]:
                best = run, i
        if 10 < best[0] < WIDE:
            rows = np.roll(rows, -((best[1] - best[0] // 2) % WIDE), 1)
    some = rows[::3, ::3]
    low, high = np.quantile(some, 0.01), np.quantile(some, 0.9)             # tuned a little beside: black and white are where they are
    if high - low < 0.3:
        low, high = 0.0, 1.0
    return (np.clip((rows - low) / (high - low), 0, 1) * 255).astype(np.uint8)


# -------------------------------------------------------------------- the other way round, for tests
def sound(page, rate=12000, ppm=0, off=0, stop=True, start=True, white_pulse=True):
    """page: greys 0..1, WIDE dots in a line."""
    n = int(rate * LINE_S * (1 + ppm * 1e-6) * 2) / 2
    square = lambda s, pace: (np.sin(2 * np.pi * pace * np.arange(int(s * rate)) / rate) > 0).astype(float)             # noqa: E731
    bar = np.full(WIDE, 0.0 if white_pulse else 1.0)
    bar[:WIDE // 40] = bar[-WIDE // 40:] = 1.0 if white_pulse else 0.0
    lines = np.concatenate([np.repeat(bar[None], 60, 0) if start else np.zeros((0, WIDE)), page])
    total = int(len(lines) * rate * LINE_S * (1 + ppm * 1e-6))
    at = np.arange(total) / (rate * LINE_S * (1 + ppm * 1e-6))
    k = at.astype(int)
    v = lines[np.minimum(k, len(lines) - 1), np.minimum(((at - k) * WIDE).astype(int), WIDE - 1)]
    del n
    v = np.concatenate([square(5, START) if start else np.zeros(0), v, square(5, STOP) if stop else np.zeros(0), np.zeros(int(rate * 3))])
    return np.sin(2 * np.pi * np.cumsum(BLACK + off + v * (WHITE - BLACK)) / rate)
