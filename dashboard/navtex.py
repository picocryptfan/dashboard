"""NAVTEX: the written warnings and forecasts that coast stations send on 518, 490 and 4209.5 kHz. Works from sound, without internet.

Every letter is sent twice, a third of a second apart (SITOR-B, ITU-R M.476/M.540). Both copies are weighed together. A letter that isn't clear becomes "_":
nothing is guessed. Reader(rate).feed(sound) gives the messages that ended; Reader.now is the one being received."""
import re
import time

import numpy as np
from scipy import signal

BAUD, SHIFT = 100, 170
FS = 2000                       # samples a second behind the mixer: 20 for each bit
BIT = FS // BAUD
UNCLEAR = "_"
LETTERS = {0x17: "J", 0x1b: "F", 0x1d: "C", 0x1e: "K", 0x27: "W", 0x2b: "Y", 0x2d: "P", 0x2e: "Q", 0x35: "G", 0x39: "M", 0x3a: "X", 0x3c: "V", 0x47: "A", 0x4b: "S", 0x4d: "I", 0x4e: "U",
           0x53: "D", 0x55: "R", 0x56: "E", 0x59: "N", 0x5c: " ", 0x63: "Z", 0x65: "L", 0x69: "H", 0x6c: "\n", 0x71: "O", 0x72: "B", 0x74: "T", 0x78: "\r"}
FIGURES = {**LETTERS, 0x17: "'", 0x1b: "!", 0x1d: ":", 0x1e: "(", 0x27: "2", 0x2b: "6", 0x2d: "0", 0x2e: "1", 0x35: "&", 0x39: ".", 0x3a: "/", 0x3c: ";", 0x47: "-", 0x4b: "", 0x4d: "8", 0x4e: "7",
           0x53: "$", 0x55: "4", 0x56: "3", 0x59: ",", 0x63: '"', 0x65: ")", 0x69: "#", 0x71: "9", 0x72: "?", 0x74: "5"}
LTRS, FIGS, ALPHA, BETA, BLANK, REP = 0x5a, 0x36, 0x0f, 0x33, 0x6a, 0x66
CODES = np.array([c for c in range(128) if bin(c).count("1") == 4])                    # 35 of them, each with four marks and three spaces
SIGNS = np.array([[1 if c >> b & 1 else -1 for b in range(7)] for c in CODES], float)
SUBJECTS = {"A": "Navigational warning", "B": "Weather warning", "C": "Ice report", "D": "Search and rescue, piracy", "E": "Weather forecast", "F": "Pilot service", "G": "AIS", "H": "LORAN",
            "J": "Satellite navigation", "K": "Other navigation aids", "L": "Navigational warning", "T": "Test", "V": "Fishing, notes", "W": "Weather, special", "X": "Special service", "Y": "Special service", "Z": "No messages"}
BEFORE = 1                      # seconds of sound kept in front of the new, for the filters
LONGEST_S = 1200                # a message that never ends is cut off here
GOOD, POOR = 0.86, 0.74         # how well the letters have to fit to start, and to go on; noise alone gives about 0.67


def soften(x, rate, f0):
    """Sound -> which of the two tones is stronger (+1 the higher, -1 the lower), FS times a second."""
    n = np.arange(len(x))
    y = x * np.exp(-2j * np.pi * f0 / rate * n)
    d = rate // FS
    y = signal.upfirdn(signal.firwin(10 * d + 1, 300, fs=rate), y, 1, d)[5:5 + len(x) // d]
    t = np.arange(len(y)) / FS
    box = np.ones(BIT)
    hi, lo = (np.abs(np.convolve(y * np.exp(-2j * np.pi * s * SHIFT / 2 * t), box, "same")) for s in (1, -1))
    level = signal.convolve(hi + lo, np.ones(FS // 4) / (FS // 4), "same") + 1e-12        # it fades: compared with the last moments, so that a hole counts little
    return (hi - lo) / level


def bits_of(d, due=None, begin=0):
    """Follows the clock of the sender. Returns the value of each bit and the place where the next one is due. d before begin only leads up to it."""
    a = np.abs(d)
    if due is None:
        n = min(len(d) - begin, 4 * FS) // BIT * BIT
        due = float(np.argmax(a[begin:begin + n].reshape(-1, BIT).sum(0))) if n else 0.0
    res, at = [], begin + due
    while at + 5 < len(d):
        i = int(round(at))
        res.append(d[i])
        if i >= 4:
            at += min(0.25, max(-0.25, 0.4 * (a[i + 4] - a[i - 4])))
        at += BIT
    return np.array(res), at


def weigh(pair):
    """Seven soft bits -> (code, how well it fits 0..1, how far ahead of the next best)."""
    total = np.abs(pair).sum() + 1e-9
    s = SIGNS @ pair / total
    i = int(np.argmax(s))
    best = s[i]
    s[i] = -9
    return int(CODES[i]), float(best), float(best - s.max())


def fit(b, o):
    """How well the letters fit when the first of a pair starts at bit o."""
    k = (len(b) - o - 42) // 14
    if k < 8:
        return 0.0
    first = b[o:o + 14 * k].reshape(k, 14)[:, :7]
    again = b[o + 35:o + 35 + 14 * k].reshape(k, 14)[:, :7]
    pair = first + again
    # what an idle sender repeats is not a pair, and one code over and over says little
    s = SIGNS @ pair.T / (np.abs(first) + np.abs(again)).sum(1)
    return float(s.max(0).mean()) if len(set(np.argmax(s, 0))) > 3 else 0.0


class Reader:
    def __init__(self, rate, hz=None, f0=None, clock=time.time):
        if rate % FS:
            raise ValueError(f"the sound has to come at a multiple of {FS} a second")
        self.rate, self.hz, self.only, self.clock = rate, hz, f0, clock
        self.f0, self.turned = None, 1          # where the signal is in the sound, and whether its tones are swapped
        self.raw = np.zeros(0)
        self.tried = 0
        self.reset()

    def reset(self):
        self.f0 = None
        self.bits, self.offset, self.fits = np.zeros(0), 0, []
        self.figures, self.text, self.now, self.last = False, "", None, None
        self.due = None

    # ---------------------------------------------------------------- finding it
    def places(self, x):
        """The most likely middles of the two tones."""
        if self.only:
            return [self.only]
        f, p = signal.welch(x, self.rate, nperseg=self.rate // 10, noverlap=0)         # 10 Hz wide each
        p = p / (np.median(p[(f > 200) & (f < 3000)]) + 1e-12)
        side = int(round(SHIFT / 2 / (f[1] - f[0])))
        s = np.minimum(np.roll(p, side), np.roll(p, -side)) * ((f > 300) & (f < 2900))
        found = []
        for i in np.argsort(-s):
            if len(found) == 3 or s[i] < 1.6:
                break
            if all(abs(f[i] - g) > 25 for g in found):
                found.append(float(f[i]))
        return found

    def search(self):
        x = self.raw
        best = (0.0,)
        for f0 in self.places(x):
            for df in (0, -12, 12):
                b, _due = bits_of(soften(x, self.rate, f0 + df))
                for turned in (1, -1):
                    for o in range(14):
                        s = fit(b[-300:] * turned, o)
                        if s > best[0]:
                            best = (s, f0 + df, turned)
                if best[0] > GOOD + 0.06:
                    break
        if best[0] < GOOD:
            return False
        _s, self.f0, self.turned = best
        return True

    # ---------------------------------------------------------------- reading it
    def feed(self, x):
        """Sound of any length. Returns the messages that ended in it."""
        self.raw = np.concatenate([self.raw, np.asarray(x, float)])
        if self.f0 is None:
            self.raw = self.raw[-8 * self.rate:]
            self.tried += len(x)
            if len(self.raw) < 4 * self.rate or self.tried < self.rate:
                return []
            self.tried = 0
            if not self.search():
                return []
            self.raw = np.concatenate([np.zeros(self.rate * BEFORE), self.raw])      # nothing of what led to it is lost
            self.more()
            self.offset = max(range(14), key=lambda o: fit(self.bits[-300:], (o - max(0, len(self.bits) - 300)) % 14))
        elif len(self.raw) < self.rate * (BEFORE + 1):
            return []
        else:
            self.more()
        return self.letters()

    def more(self):
        """The bits of the sound that came, except for the last quarter of a second: that waits for what comes after it."""
        whole = len(self.raw) // (self.rate // 4) * (self.rate // 4)
        d = soften(self.raw[:whole], self.rate, self.f0)
        end = len(d) - FS // 4
        b, at = bits_of(d[:end + 5], None if self.due is None else self.due, FS * BEFORE)
        self.due = at - end
        self.bits = np.concatenate([self.bits, b * self.turned])
        self.raw = self.raw[whole - self.rate // 4 - self.rate * BEFORE:]

    def letters(self):
        done = []
        while len(self.bits) >= self.offset + 42:
            a, b = self.bits[self.offset:self.offset + 7], self.bits[self.offset + 35:self.offset + 42]
            self.offset += 14
            alone, again = weigh(a), weigh(b)
            if alone[1] > 0.8 and again[1] > 0.8 and {alone[0], again[0]} <= {ALPHA, REP, BETA}:         # it idles between two messages
                self.fits.append(1.0)
                continue
            code, good, ahead = weigh(a + b)
            self.fits.append(good if np.abs(a + b).sum() > 0.35 * (np.abs(a) + np.abs(b)).sum() else 0.5)
            if ahead < 0.12:
                c = UNCLEAR
            elif code in (LTRS, FIGS):
                self.figures, c = code == FIGS, ""
            elif code in (ALPHA, BETA, REP, BLANK):
                c = ""
            else:
                c = (FIGURES if self.figures else LETTERS)[code]
            done += self.letter(c)
            if len(self.fits) > 40 and np.mean(self.fits[-40:]) < POOR:
                done += self.end(False)
                self.reset()
                return done
        drop = self.offset - 14
        if drop > 2000:
            drop -= drop % 14
            self.bits, self.offset = self.bits[drop:], self.offset - drop
        self.fits = self.fits[-60:]
        return done

    def letter(self, c):
        if not c:
            return []
        self.text = (self.text + c)[-20000:]
        if self.now is None:
            m = re.search(r"([ZC_]{4}) ?([A-Z_])([A-Z_])([0-9_]{2})[\s_]$", self.text)
            if m and sum(x == y for x, y in zip(m[1], "ZCZC")) >= 3:
                self.text = self.text[:m.start()]
                done = self.end(False)                          # what came before it without a beginning
                self.now = {"station": m[2], "subject": m[3], "number": m[4], "text": "", "at": self.clock(), "hz": self.hz}
                return done
            return self.end(False) if re.search(r"N{4}\s$", self.text) or len(self.text) > 15000 else []        # it was joined in the middle
        self.now["text"] += c
        if re.search(r"N{4}\s*$|(?:\n|\r)[N_]{4}[\r\n]$", self.now["text"]):
            return self.end(True)
        if re.search(r"ZCZC ?[A-Z_]{2}[0-9_]{2}\s$", self.now["text"]):         # the end of the one before was missed
            head = self.now["text"][-12:]
            self.now["text"] = self.now["text"][:self.now["text"].rindex("ZCZC")]
            done = self.end(False)
            self.text = head[:-1]
            return done + self.letter(head[-1])
        return self.end(False) if self.clock() - self.now["at"] > LONGEST_S else []

    def end(self, whole):
        m, self.now = self.now, None
        text = m["text"] if m else self.text
        self.text = ""
        text = tidy(re.sub(r"[N_]{4}\s*$" if whole else r"N{4}\s*$", "", text))
        if len(text.replace(UNCLEAR, "").strip()) < 12:
            return []
        m = m or {"station": "", "subject": "", "number": "", "at": self.clock(), "hz": self.hz}
        return [{**m, "text": text, "whole": whole and bool(m["station"]), "unclear": round(text.count(UNCLEAR) / len(text), 3)}]


def tidy(text):
    """One kind of line end, no empty lines at the ends."""
    lines = [x.rstrip() for x in re.sub(r"\r+\n*|\n+", "\n", text).split("\n")]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def subject(m):
    return SUBJECTS.get(m["subject"], "Message")


# -------------------------------------------------------------------- the other way round, for tests: sound of a made-up station
def encode(text):
    codes, figures = [], False
    back = {v: k for k, v in LETTERS.items()}
    back_f = {v: k for k, v in FIGURES.items() if v and k not in (0x5c, 0x6c, 0x78)}
    for c in text.replace("\n", "\r\n"):
        if c in " \r\n":
            codes.append(back[c])
        elif c in back:
            codes += ([LTRS] if figures else []) + [back[c]]
            figures = False
        else:
            codes += ([] if figures else [FIGS]) + [back_f[c]]
            figures = True
    return codes


def sound(text, rate=12000, f0=1000.0, idle=40, ppm=0, turned=False):
    dx = [REP] * idle + encode(text) + [REP] * 10
    slots = []
    for i, c in enumerate(dx):                      # first copy, and in between the second copy of what went out five places before
        slots += [c, dx[i - 2] if i >= 2 and dx[i - 2] != REP else ALPHA]
    bits = np.array([(c >> b & 1) * 2 - 1 for c in slots for b in range(7)]) * (-1 if turned else 1)
    n = int(len(bits) * rate / BAUD * (1 + ppm * 1e-6))
    f = f0 + bits[np.minimum((np.arange(n) * BAUD / rate / (1 + ppm * 1e-6)).astype(int), len(bits) - 1)] * SHIFT / 2
    return np.sin(2 * np.pi * np.cumsum(f) / rate)
