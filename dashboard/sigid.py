"""What signal is this? The offline Signal Identification Wiki (sigidwiki.com, packed by the Artemis project), and finding a
received signal in it: measured (width, tones, speed, rhythm), compared by ear with the wiki's recordings, and by frequency.

No GTK here. Library in ~/Maps/signals/db (data.sqlite and media/), the recordings' fingerprints beside it (made once by
`python3 sigid.py prints`). Everything is worked out on the tablet; nothing is sent anywhere."""
import json
import os
import re
import sqlite3
import subprocess
import sys
import time

if __name__ == "__main__":
    os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")      # the pieces run side by side
import numpy as np  # noqa: E402
from scipy import signal  # noqa: E402

if __name__ == "__main__":
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sigmarks  # noqa: E402

HOME = os.path.expanduser("~/Maps/signals")
DB = f"{HOME}/db/data.sqlite"
MEDIA = f"{HOME}/db/media"
PRINTS = f"{HOME}/prints.npz"
FS = 12_000                     # samples/s of everything that is compared by ear
FAR = ("Russia", "China", "Iran", "North Korea", "Japan", "Australia", "Europe", "United Kingdom", "Sweden", "Germany", "France", "Poland", "Asia",
       "Israel", "Finland", "Spain", "South Korea", "South Africa", "Romania", "Italy", "Hungary", "Norway", "Ukraine", "Slovakia")
FAMILY = {"FSK": "fsk", "GFSK": "fsk", "MSK": "fsk", "GMSK": "fsk", "AFSK": "fsk", "C4FM": "fsk", "IFK": "fsk", "CWFSK": "fsk", "PSK": "psk", "QPSK": "psk",
          "BPSK": "psk", "QAM": "psk", "OQPSK": "psk", "D8PSK": "psk", "DQPSK": "psk", "SDPSK": "psk", "DPSK": "psk", "APSK": "psk", "OFDM": "ofdm",
          "SC-FDMA": "ofdm", "CDMA": "ofdm", "DSSS": "ofdm", "AM": "am", "FM": "fm", "CW": "cw", "OOK": "cw", "ASK": "cw", "USB": "ssb", "LSB": "ssb",
          "FMCW": "chirp", "CSS": "chirp", "LFM": "chirp", "FMOP": "chirp", "PPM": "pulse", "Pulse": "pulse", "PWM": "pulse", "PAM": "pulse"}

KIN = {"fsk": {"fm"}, "fm": {"fsk", "ssb"}, "psk": {"ofdm"}, "ofdm": {"psk"}, "ssb": {"fm", "am"}, "am": {"ssb"}, "pulse": {"cw"}, "cw": {"pulse"}}       # easily taken for each other


# ---------------------------------------------------------------------------- the library
_lib = [None, []]


def library():
    """All signals of the wiki: dicts with name, freqs [(lo, hi)], widths, kinds, modes, places, cats, text, repeats [ms]."""
    try:
        made = os.stat(DB).st_mtime_ns
    except OSError:
        return []
    if _lib[0] == made:
        return _lib[1]
    c = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    many = {}
    for table in ("frequency", "bandwidth", "modulation", "mode", "location", "acf"):
        d = many[table] = {}
        for sid, value, note in c.execute(f"SELECT sig_id, value, description FROM {table} ORDER BY rowid"):
            d.setdefault(sid, []).append((value, note or ""))
    cats = {}
    for sid, v in c.execute("SELECT sig_id, value FROM category JOIN categorylabel USING (clb_id) ORDER BY 2"):
        cats.setdefault(sid, []).append(v)
    out = []
    for sid, name, text, url in c.execute("SELECT sig_id, name, description, url FROM signals"):
        hz = [int(v) for v, _n in many["frequency"].get(sid, ()) if v]
        out.append({"id": sid, "name": name, "text": plain(text), "url": url, "freqs": spans(hz), "widths": [float(v) for v, _n in many["bandwidth"].get(sid, ()) if v],
                    "kinds": [v for v, _n in many["modulation"].get(sid, ())], "modes": [v for v, _n in many["mode"].get(sid, ())],
                    "places": [v for v, _n in many["location"].get(sid, ())], "cats": cats.get(sid, []),
                    "repeats": [float(v) for v, _n in many["acf"].get(sid, ()) if v],
                    "picture": f"{MEDIA}/{sid}.png", "sound": f"{MEDIA}/{sid}.ogg"})
    pictures(c, out)
    c.close()
    _lib[:] = made, sorted(out, key=lambda s: s["name"].casefold())
    return _lib[1]


def everything():
    """The library, and what was saved here under a name of its own."""
    return sigmarks.own() + library()


def pictures(c, sigs):
    """The files are named after the document, not the signal."""
    docs = {}
    for doc, sid, ext in c.execute("SELECT doc_id, sig_id, extension FROM documents"):
        docs.setdefault(sid, {})[ext] = f"{MEDIA}/{doc}.{ext}"
    for s in sigs:
        d = docs.get(s["id"], {})
        s["picture"], s["sound"] = d.get("png"), d.get("ogg")


def spans(hz):
    """Two frequencies are the ends of a range, unless they are close together like a pair of channels; more are single ones."""
    if len(hz) == 2 and hz[1] - hz[0] > 200_000 or len(hz) == 2 and hz[0] < 1e6 < hz[1]:
        return [(hz[0], hz[1])]
    return [(f, f) for f in sorted(hz)]


def hertz(hz):
    return f"{hz / 1e9:g} GHz" if hz >= 1e9 else f"{hz / 1e6:g} MHz" if hz >= 1e6 else f"{hz / 1e3:g} kHz" if hz >= 1e3 else f"{hz:g} Hz"


def about(s):
    """The known facts of a signal in a few lines."""
    f = [hertz(a) if a == b else f"{hertz(a)} to {hertz(b)}" for a, b in s["freqs"][:8]]
    rows = [("Where", ", ".join(f) + (f" and {len(s['freqs']) - 8} more" if len(s["freqs"]) > 8 else "")), ("Width", ", ".join(hertz(w) for w in sorted(set(s["widths"]))[:6])),
            ("Modulation", ", ".join(s["kinds"])), ("Listen in", ", ".join(s["modes"])), ("Heard in", ", ".join(s["places"][:6])), ("Used for", ", ".join(s["cats"]))]
    return [(k, v) for k, v in rows if v]


def plain(text):
    """The wiki's markdown as lines to read."""
    t = re.sub(r"&nbsp;", " ", text or "")
    t = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", t)
    t = re.sub(r"[*_`]{1,3}(\S[^*_`]*)[*_`]{1,3}", r"\1", t)
    m = re.match(r"\s*### SUMMARY\s*(.*?)\s*### DETAILS\s*(.*)", t, re.S)
    if m:
        t = m[2] if m[2].startswith(m[1][:60]) else f"{m[1]}\n\n{m[2]}"
    return re.sub(r"\n{3,}", "\n\n", re.sub(r"^#+\s*", "", t, flags=re.M)).strip()


def search(words, cat=None, limit=600):
    """Signals by name, kind, use, or a frequency in MHz ("162.4", "7074 kHz")."""
    words = words.strip().casefold()
    sigs = [s for s in everything() if not cat or cat in s["cats"]]
    m = re.fullmatch(r"([\d.,]+)\s*(hz|khz|mhz|ghz)?", words)
    if m:
        hz = float(m[1].replace(",", ".").strip(".") or 0) * {"hz": 1, "khz": 1e3, "ghz": 1e9}.get(m[2], 1e6)
        near = [(how_near(s, hz), s) for s in sigs]
        return [s for v, s in sorted(near, key=lambda x: -x[0]) if v > 0.3][:limit]
    out = []
    for s in sigs:
        name, rest = s["name"].casefold(), " ".join(s["kinds"] + s["modes"] + s["cats"] + s["places"]).casefold()
        rank = [0 if name.startswith(w) or f"({w})" in name else 1 if w in name else 2 if w in rest else 3 if w in s["text"].casefold() else None for w in words.split()]
        if None not in rank:
            out.append((sum(rank), s["name"].casefold(), s["id"], s))
    return [x[3] for x in sorted(out, key=lambda x: x[:3])][:limit]


def how_near(s, hz):
    """0 to 1: how well a frequency agrees with where a signal is known to be. Unknown: 0.3."""
    if not s["freqs"]:
        return 0.3
    best = 0
    for lo, hi in s["freqs"]:
        if lo == hi:
            off = abs(hz - lo) / max(3000, lo * 3e-5)                       # a channel: within a few kHz
            best = max(best, 1.0 if off <= 1 else 0.45 if abs(hz - lo) < lo * 0.03 else 0)
        elif lo * 0.98 <= hz <= hi * 1.02:
            best = max(best, 0.85 - 0.12 * min(3, np.log10(hi / max(lo, 1) + 1e-9)))        # a wide range says less
    return best


# ---------------------------------------------------------------------------- hearing: fingerprints of a sound
BANDS = np.geomspace(1.0, 180, 41)
LINES = np.geomspace(12, 3000, 97)


def normal(v):
    v = np.nan_to_num(np.asarray(v, np.float32) - np.mean(v))
    return v / (np.linalg.norm(v) + 1e-9)


def listen(x, fs):
    """The fingerprint of a sound: its spectrum, its rhythm, its keying speed and how it repeats. None if there is nothing in it."""
    x = np.asarray(x, np.float32)
    if len(x) < fs * 0.8 or np.max(np.abs(x)) < 1e-4:
        return None
    if fs != FS:
        g = np.gcd(int(fs), FS)
        x = signal.resample_poly(x, FS // g, int(fs) // g).astype(np.float32)
    x = x[:FS * 40] - np.mean(x[:FS * 40])
    x /= np.sqrt(np.mean(x * x)) + 1e-9
    _f, _t, z = signal.stft(x, FS, nperseg=1024, noverlap=768, boundary=None)
    p = np.abs(z) ** 2 + 1e-9                                               # 11.7 Hz, 47 frames/s
    loud = p.sum(0)
    p = p[:, loud >= np.percentile(loud, 30)] if len(loud) > 20 else p      # not the pauses
    s = 10 * np.log10(np.mean(p, 1))
    s = np.convolve(np.clip(s - np.percentile(s, 25), 0, 35), np.ones(3) / 3, "same")
    # rhythm: how loudness and pitch go up and down, 1 to 180 times a second
    e, pitch = envelope(x)
    rate = FS / 32
    rhythm = []
    for v in (np.log(e + 1e-3), pitch):
        n = min(len(v), 8192)
        f, q = signal.welch(v - np.mean(v), rate, nperseg=min(1024, n))
        q = np.log(np.maximum(q, 1e-9))
        rhythm.append(np.array([q[(f >= a) & (f < b)].mean() if ((f >= a) & (f < b)).any() else np.interp((a + b) / 2, f, q) for a, b in zip(BANDS, BANDS[1:])]))
    # keying speed: lines in the spectrum of the squared signal and of the changing frequency
    a = signal.hilbert(x[:FS * 12])
    fr = np.angle(a[1:] * np.conj(a[:-1]))
    keyed = [line_map(v) for v in (np.abs(a) ** 2, np.abs(np.diff(fr)))]
    # repeats: the sound's likeness to itself a little later, up to 2.6 s
    q = np.log(np.abs(signal.stft(x, FS, nperseg=512, noverlap=0, boundary=None)[2]) + 1e-2)
    q = q - q.mean(1, keepdims=True)
    n = min(62, q.shape[1] // 2)
    rep = np.zeros(62, np.float32)
    for k in range(1, n + 1):
        rep[k - 1] = np.sum(q[:, k:] * q[:, :-k]) / (np.sqrt(np.sum(q[:, k:] ** 2) * np.sum(q[:, :-k] ** 2)) + 1e-9)
    return {"spec": normal(s), "loudness": normal(rhythm[0]), "pitch": normal(rhythm[1]), "beat": normal(keyed[0]), "speed": normal(keyed[1]), "repeat": normal(rep)}


def envelope(x):
    """Loudness and mean pitch of a sound, 375 times a second."""
    _f, _t, z = signal.stft(x, FS, nperseg=128, noverlap=96, boundary=None)
    p = np.abs(z) ** 2
    e = p.sum(0)
    return np.sqrt(e), (p * np.arange(len(p))[:, None]).sum(0) / (e + 1e-6)


def line_map(v):
    """How far the spectrum of v stands out from its surroundings, on a logarithmic scale of 12 to 3000 Hz."""
    f, q = signal.welch(v - np.mean(v), FS, nperseg=min(8192, len(v)), noverlap=None)
    q = 10 * np.log10(q + 1e-12)
    q = np.clip(q - signal.medfilt(q, 101), 0, 25)
    at = np.searchsorted(f, LINES)
    return np.array([q[a:max(b, a + 1)].max() if a < len(q) else 0 for a, b in zip(at, at[1:])])


PARTS = {"spec": 0.15, "loudness": 0.36, "pitch": 0.13, "beat": 0.20, "speed": 0.05, "repeat": 0.11}      # tuned on half of the recordings, checked on the others


def shifted(a, b, most=130):
    """The best likeness of the spectra a (one) and b (many, a row each) when tuned up to `most` steps (11.7 Hz) higher or lower."""
    n = 1024
    c = np.fft.irfft(np.fft.rfft(b, n) * np.conj(np.fft.rfft(a, n)), n)
    c = np.concatenate([c[:, -most:], c[:, :most + 1]], 1)
    off = np.abs(np.arange(-most, most + 1))
    return (c * (1 - 0.15 * off / most)).max(1)


def alike(mine, prints):
    """How much a sound is like each recording of the library: {number of the signal: 0 to 1}."""
    total = np.zeros(len(prints["id"]))
    for part, w in PARTS.items():
        b = prints[part]
        total += w * np.clip(shifted(mine[part][:513], b[:, :513]) if part == "spec" else b @ mine[part], 0, 1)
    out = {}
    for sid, v in zip(prints["id"], total):
        out[int(sid)] = max(out.get(int(sid), 0), float(v))
    return out


def read_sound(path, seconds=40, rate=FS, start=0):
    """Any sound file as numbers (by ffmpeg)."""
    r = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-ss", str(start), "-t", str(seconds), "-i", path, "-ac", "1", "-ar", str(rate), "-f", "f32le", "-"],
                       capture_output=True, timeout=60)
    return np.frombuffer(r.stdout, "<f4")


def pieces_of(s):
    """The fingerprints of one signal's recording, in up to three pieces."""
    try:
        x = read_sound(s["sound"])
    except (OSError, subprocess.SubprocessError):
        return []
    n = max(1, min(3, int(len(x) / FS / 6)))
    return [(s["id"], f) for f in (listen(piece, FS) for piece in np.array_split(x, n)) if f]


def make_prints(path=PRINTS):
    """Fingerprints of all the wiki's recordings. Once, some minutes, in the background."""
    import multiprocessing
    sigs = [s for s in library() if s["sound"] and os.path.exists(s["sound"])]
    with multiprocessing.get_context("fork").Pool(3, lambda: os.nice(15)) as pool:
        rows = [r for got in pool.imap(pieces_of, sigs, 4) for r in got]
    np.savez_compressed(path + ".part.npz", id=np.array([r[0] for r in rows]), **{k: np.array([r[1][k] for r in rows], np.float32) for k in PARTS})
    os.replace(path + ".part.npz", path)
    return len(rows)


_prints = [None, None]


def prints():
    try:
        made = os.stat(PRINTS).st_mtime_ns
    except OSError:
        return None
    if _prints[0] != made:
        with np.load(PRINTS) as z:
            _prints[:] = made, {k: z[k] for k in z.files}
    mine = [s for s in sigmarks.own() if set(PARTS) <= set(s["prints"])]
    if not mine:
        return _prints[1]
    return {k: np.concatenate([v, [s["id"] for s in mine] if k == "id" else np.array([s["prints"][k] for s in mine])]) for k, v in _prints[1].items()}


# ---------------------------------------------------------------------------- measuring
def find(iq, fs, near=0.0, reach=None):
    """The signal closest to `near` Hz from the middle: (centre, width, dB above the noise) or None."""
    for n in (4096 if len(iq) >= 65536 else 1024, 32768):
        if n * 6 <= len(iq):
            got = stands_out(iq, fs, near, reach, n)                # a narrow one shows only with a fine eye
            if got:
                return got
    return None


def stands_out(iq, fs, near, reach, n):
    f, p = signal.welch(iq, fs, nperseg=n, noverlap=n // 2, return_onesided=False, detrend=False, window="blackmanharris")
    f, p = np.fft.fftshift(f), np.fft.fftshift(p)
    step = fs / n
    p[np.abs(f) < 2.5 * step] = np.median(p[(np.abs(f) > 3 * step) & (np.abs(f) < 12 * step)])     # the receiver's own spike in the middle
    db = 10 * np.log10(np.convolve(p, np.ones(3) / 3, "same") + 1e-20)
    floor = np.median(db[db <= np.percentile(db, 60)])
    up = db > floor + (6 if n > 1024 else 7)
    edges = np.flatnonzero(np.diff(np.concatenate([[0], up.astype(int), [0]])))
    runs = []
    for a, b in zip(edges[::2], edges[1::2]):
        if runs and (a - runs[-1][1]) * step < max(400, 0.35 * (b - runs[-1][0]) * step, 3 * step):    # tones of one signal
            runs[-1][1] = b
        else:
            runs.append([a, b])
    best = None
    for a, b in runs:
        top = db[a:b].max()
        if b - a < 2 or top - floor < 8:
            continue
        inside = np.flatnonzero(db[a:b] > max(top - 26, floor + 5)) + a             # the skirts don't count
        lo, hi = f[inside[0]] - step / 2, f[inside[-1]] + step / 2
        away = max(0.0, lo - near, near - hi)
        if reach and away > reach:
            continue
        score = top - floor - away / fs * 120
        if best is None or score > best[0]:
            best = score, lo, hi, top - floor
    if not best:
        return None
    _s, lo, hi, over = best
    for a, b in runs:                                               # the other tone of a wide two-tone signal? It is on when this one is off
        c, d = f[a], f[b - 1]
        if (d < lo or c > hi) and max(lo - d, c - hi) < min(15_000, 8 * (hi - lo)) and abs(db[a:b].max() - floor - over) < 5 and 0.4 < (d - c + step) / (hi - lo) < 2.5:
            one, two = (np.abs(nearer(iq[:int(fs)], fs, (u + v) / 2, max((v - u) * 2, 500))[0]) for u, v in ((lo, hi), (c, d)))
            k = min(len(one), len(two))
            if k > 50 and np.corrcoef(one[:k], two[:k])[0, 1] < -0.4:
                lo, hi = min(lo, c), max(hi, d)
    return float((lo + hi) / 2), float(hi - lo), float(over)


def nearer(x, fs, centre, want):
    """The part of the band around `centre`, at a rate of about `want`."""
    x = np.asarray(x) * np.exp(-2j * np.pi * centre / fs * np.arange(len(x))).astype(np.complex64)
    down = max(1, int(fs / want))
    while down > 1:                                                                 # in steps, or the filter gets too long
        d = min(down, 10)
        x = signal.decimate(x, d, ftype="fir")
        fs /= d
        down //= d
    return x, fs


def measure(iq, fs, near=0.0, reach=None):
    """What can be measured of the signal closest to `near` Hz: a dict, or None if there is only noise.
    centre, width [Hz], db, kind (a word of FAMILY's values, or None), tones, shift, speed [per second], on (share of time), repeat [ms], sure 0..1."""
    iq = np.asarray(iq, np.complex64)
    got = find(iq, fs, near, reach)
    if not got:
        return None
    (centre, width, db), rate = got, fs
    x, fs = nearer(iq, fs, centre, max(width * 3, 2400))
    for _again in range(2):                                                         # once more with a finer eye: narrow signals seem wide at first
        closer = find(x, fs, 0.0, max(width, 200))
        if not closer or fs < 700:
            break
        db = max(db, closer[2])
        centre, width = centre + closer[0], closer[1]
        x, fs = nearer(x, fs, closer[0], max(width * 3, 400))
    if width < 60:
        am = sidebands(iq, rate, centre)
        if am:
            return {"centre": am[0], "width": am[1], "db": db, "kind": "am", "tones": None, "shift": None, "speed": None, "sure": am[2], "on": 1.0, "repeat": None,
                    "wobble": 0.0, "carrier": 1.0, "even": am[2]}
    noise = 0.0
    if width * 1.4 < fs:
        n = max(2, int(width * 1.25 / fs * 2048))                                   # how much noise is left beside the signal
        f, p = signal.welch(x, fs, nperseg=2048 if len(x) > 8192 else 256, return_onesided=False, detrend=False)
        beside = p[np.abs(f) > width * 0.75]
        x = signal.sosfiltfilt(signal.butter(5, min(0.95, max(width * 1.2, 40) / fs), output="sos"), x)
        noise = float(np.median(beside) * max(width * 1.2, 40) / (np.mean(np.abs(x) ** 2) + 1e-20)) if len(beside) > 4 and n else 0.0
    m = {"centre": centre, "width": width, "db": db, "kind": None, "tones": None, "shift": None, "speed": None, "sure": 0.0}
    env = np.abs(x)
    slow = max(4, int(fs * 0.004))
    level = np.convolve(env, np.ones(slow) / slow, "same")
    on = level > 0.35 * np.percentile(level, 95)
    m["on"] = float(on.mean())
    m["repeat"] = repeats(level, fs, on)
    keep = on if on.mean() > 0.02 else np.ones(len(x), bool)
    y, e = x[keep], env[keep]
    wobble = float(np.std(e) / (np.mean(e) + 1e-12))                                # of the loudness: 0.05 steady, 0.52 like noise
    wobble = max(0.0, wobble ** 2 - min(0.5, noise) / 2) ** 0.5
    turn = np.angle(y[1:] * np.conj(y[:-1])) * fs / (2 * np.pi)
    carrier, even = carrier_of(y, fs)
    m["speed"] = keying(y, fs)
    k = max(1, int(fs / max(width, 60) / 2.5))
    smooth = np.convolve(turn, np.ones(k) / k, "valid")
    tones, shift, share = tones_of(smooth, width)
    m.update(wobble=wobble, carrier=carrier, even=even)

    def is_a(kind, sure, **more):
        m.update(kind=kind, sure=sure, **more)
        return m
    steps = 2 <= tones <= 16 and share > 0.5 and shift > 12
    if carrier > 0.25 and even > 0.5 and width > 1200:
        am = sidebands(iq, rate, centre)
        if am:
            return is_a("am", am[2], centre=am[0], speed=None)
    if width < 160 and m["speed"] and 0.4 * width < m["speed"] < 1.3 * width and not steps and m["on"] > 0.7:
        return is_a("psk", 0.6)
    if width < 160 and m["on"] < 0.88 and not (steps and wobble < 0.2):
        return is_a("cw", 0.8, speed=None)
    if wobble < 0.24:
        if steps:
            return is_a("fsk", 0.6 + 0.35 * min(1, share), tones=tones, shift=shift)
        if width < 30:
            return is_a("cw", 0.4)                                                  # a bare carrier
        sweep = sweeping(smooth, fs)
        if sweep:
            return is_a("chirp", 0.6, repeat=sweep, speed=None)
        if m["speed"] and m["speed"] < 1.3 * width and carrier < 0.2:
            return is_a("fsk", 0.45)
        return is_a("fm", 0.6, speed=None)
    if m["on"] < 0.15:
        return is_a("pulse", 0.5, speed=None)
    if m["speed"] and 0.3 * width < m["speed"] < 1.4 * width:
        return is_a("psk", 0.6)
    if width > 1500 and wobble > 0.4 and flat(y, fs, width) and m["on"] > 0.9:
        return is_a("ofdm", 0.5, speed=None)
    if 1200 < width < 4500:
        return is_a("ssb", 0.4, speed=None)
    return m


def sidebands(iq, fs, centre):
    """Whether a line is the carrier of an AM signal: (centre, width, how sure). Then what is above it is the mirror of what is below."""
    x, fs = nearer(iq, fs, centre, 16_000)
    if fs < 9000:
        return None
    n = 1 << int(np.log2(len(x)))
    q = np.abs(np.fft.fft(x[:n] * np.hanning(n)))
    line = float(np.fft.fftfreq(n, 1 / fs)[np.argmax(q)])
    x = x * np.exp(-2j * np.pi * line / fs * np.arange(len(x)))
    low = signal.butter(4, 150 / (fs / 2), output="sos")
    x = x * np.exp(-1j * np.angle(signal.sosfiltfilt(low, x)))      # the carrier's phase taken out
    ramp = np.exp(2j * np.pi * 1850 / fs * np.arange(401))
    base = signal.firwin(401, 1650, fs=fs)
    up, down = signal.fftconvolve(x, base * ramp, "valid"), signal.fftconvolve(x, base * np.conj(ramp), "valid")
    same = np.real(np.vdot(up, np.conj(down))) / (np.linalg.norm(up) * np.linalg.norm(down) + 1e-20)        # 1: AM. FM's are mirrored too, but with -1
    if same < 0.3:
        return None
    f, p = signal.welch(x, fs, nperseg=512, return_onesided=False, detrend=False)
    noise = np.median(p[np.abs(f) > 6000])
    wide = np.abs(f[(p > 2 * noise) & (np.abs(f) < 6000)])
    return centre + line, float(2 * max(2000, np.percentile(wide, 97) if len(wide) else 2000)), float(min(1, 0.5 + same / 2))


def carrier_of(y, fs):
    """The share of the power in one steady line near the middle, and how equal the two sides of it are (AM)."""
    n = min(len(y), int(fs * 0.5))
    if n < 256:
        return 0.0, 0.0
    f, p = signal.welch(y, fs, nperseg=n, return_onesided=False, detrend=False)
    f, p = np.fft.fftshift(f), np.fft.fftshift(p)
    i = int(np.argmax(p))
    line = p[max(0, i - 2):i + 3].sum()
    side = min(i - 3, len(p) - i - 4)
    if side < 8:
        return float(line / p.sum()), 0.0
    a, b = p[i - 3 - side:i - 3][::-1], p[i + 4:i + 4 + side]
    m = max(1, side // 60)
    a, b = (np.log(v[:side // m * m].reshape(-1, m).sum(1) + 1e-20) for v in (a, b))
    return float(line / p.sum()), float(np.corrcoef(a, b)[0, 1]) if np.std(a) > 0 and np.std(b) > 0 else 0.0


def tones_of(turn, width):
    """Whether the frequency stays on a few steps: (their number, their distance, the share of time on them)."""
    span = max(width * 1.3, 60)
    h, at = np.histogram(turn, 120, (-span / 2, span / 2))
    h = np.convolve(h, [0.25, 0.5, 0.25], "same")
    peaks, _q = signal.find_peaks(h, height=h.max() * 0.22, prominence=h.max() * 0.15, distance=4)
    if len(peaks) < 2:
        return len(peaks), None, 0.0
    where = (at[peaks] + at[peaks + 1]) / 2
    gaps = np.diff(where)
    if len(gaps) > 1 and gaps.max() > 1.7 * gaps.min():             # not evenly spaced: speech, or noise
        return 0, None, 0.0
    close = np.min(np.abs(turn[:, None] - where[None]), 1) < np.mean(gaps) * 0.25
    return len(peaks), float(np.mean(gaps)), float(close.mean())


def keying(y, fs):
    """Symbols a second: a line in the spectrum of the squared envelope, or of the jumps in frequency. None without a clear one."""
    fr = np.angle(y[1:] * np.conj(y[:-1]))
    best = None
    for v in (np.abs(y) ** 2, np.abs(np.diff(fr)), np.abs(np.angle(np.exp(1j * np.diff(fr)))) ** 0.5):
        n = min(len(v), 65536)
        if n < 700:
            continue
        f, q = signal.welch(v - v.mean(), fs, nperseg=n, noverlap=n // 2)
        q = 10 * np.log10(q + 1e-20)
        over = q - signal.medfilt(q, 301 if len(q) > 1200 else 101)
        over[f < 18] = 0
        i = int(np.argmax(over))
        if over[i] > 13 and (best is None or over[i] > best[0]):
            j = int(round(i / 2))                                   # the line may be the double of the true one
            if f[j] > 18 and over[max(0, j - 2):j + 3].max() > 0.75 * over[i]:
                i = j
            best = over[i], float(f[i])
    return best and best[1]


def repeats(level, fs, on):
    """Milliseconds between bursts that come regularly; else None."""
    if not 0.01 < on.mean() < 0.95:
        return None
    ups = np.flatnonzero(np.diff(on.astype(int)) == 1) / fs * 1000
    gaps = np.diff(ups)
    if len(gaps) < 4:
        return None
    mid = float(np.median(gaps))
    return mid if np.mean(np.abs(gaps - mid) < 0.06 * mid) > 0.7 else None


def sweeping(turn, fs):
    """Milliseconds of one sweep if the frequency runs steadily up or down again and again."""
    k = max(1, int(len(turn) / 60000))
    t = turn[:k * (len(turn) // k)].reshape(-1, k).mean(1)
    rate = fs / k
    n = min(len(t), int(rate * 4))
    t = t[:n] - np.mean(t[:n])
    c = np.fft.irfft(np.abs(np.fft.rfft(t, 2 * n)) ** 2)[:n // 2]
    peaks, _q = signal.find_peaks(c / (c[0] + 1e-12), height=0.55, distance=max(3, int(rate * 0.001)))
    if not len(peaks) or peaks[0] < 8:
        return None
    p = peaks[0]
    if n // p < 4:
        return None
    one = np.median(t[:n // p * p].reshape(-1, p), axis=0)          # the mean sweep; it begins anywhere
    if np.ptp(one) <= 0 or np.corrcoef(np.sort(one), np.arange(p))[0, 1] < 0.965:       # every frequency for the same time
        return None
    k = max(1, p // 24)
    way = np.sign(np.diff(np.convolve(np.concatenate([one, one, one[:k]]), np.ones(k) / k, "valid")[::k]))
    longest = max(len(g) for g in "".join("+" if w > 0 else "-" for w in way).replace("+-", "+ -").replace("-+", "- +").split())
    return float(p / rate * 1000) if longest * k > 0.4 * p else None                     # and one way for a good while


def flat(y, fs, width):
    """Whether the spectrum is a plateau with steep sides, as of many carriers side by side."""
    f, p = signal.welch(y, fs, nperseg=1024, return_onesided=False, detrend=False)
    inside = 10 * np.log10(p[np.abs(f) < width * 0.4] + 1e-20)
    return len(inside) > 8 and np.std(inside) < 2.2


# ---------------------------------------------------------------------------- naming it
KIND_NAMES = {"fsk": "frequency-shift keying", "psk": "phase keying", "ofdm": "many carriers side by side, or noise-like", "am": "AM: a carrier with both sidebands",
              "fm": "FM", "cw": "on-off keyed carrier (Morse or similar)", "ssb": "single sideband", "chirp": "frequency sweeps", "pulse": "pulses"}


# How much each clue counts. Fitted to 230 recordings, half of them sent through a made-up receiver with noise (which of all signals is it?); on the
# half not used for fitting the right one came first in 85 %, without knowing the frequency in 76 %, by sound alone in 83 %. They are other pieces
# of the library's own recordings: signals off the air will be harder.
WEIGHT = {"ear": 18.0, "no recording": -0.9, "near": 2.8, "not near": -1.4, "width": 1.9, "kind": 1.4, "speed": 0.55, "shift": 0.45, "repeat": 0.2}
NONE = {True: 7.7, False: 6.4}          # as strong as "none of these" (with a known frequency, without): one in seven wrong names gets that far


def likeness(v):
    """Likeness 0 to 1 on a scale where the last steps to 1 count for more."""
    return float(np.arctanh(np.clip(v, -0.99, 0.995)))


def rank(hz=None, m=None, sounds=None, limit=8):
    """The likeliest signals: [{sig, score: the chance that it is this one, why [words]}]. hz: where it was heard; m: from measure(); sounds: from alike()."""
    out = []
    usual = likeness(np.percentile(list(sounds.values()), 90)) if sounds else 0
    for s in everything():
        clue, why = {}, []
        if hz:
            v = clue["near"] = how_near(s, hz)
            clue["not near"] = v == 0
            if v >= 0.6:
                why.append("known on this frequency" if v == 1 else "known in this frequency range")
        if m:
            on_air = not m.get("audio") or set(s["modes"]) & {"USB", "LSB", "SSB", "CW"}       # sound from FM or AM: its width isn't that on the air
            if s["widths"] and on_air:
                v = clue["width"] = max(np.exp(-(np.log2(m["width"] / w) / 0.8) ** 2) for w in s["widths"])
                if v > 0.6:
                    why.append("same width")
            if m["kind"] in {FAMILY.get(k) for k in s["kinds"]} and m["kind"] and on_air:
                clue["kind"] = m["sure"]
                why.append("same kind of modulation")
            said = numbers(s)
            if m["speed"] and any(abs(m["speed"] - b) < 0.02 * b for b in said["speed"]):
                clue["speed"] = 1
                why.append(f"same speed ({m['speed']:,.0f} a second)")
            if m["shift"] and any(abs(m["shift"] - b) < 0.08 * b for b in said["shift"]):
                clue["shift"] = 1
                why.append(f"same distance of the tones ({m['shift']:,.0f} Hz)")
            if m["repeat"] and any(abs(m["repeat"] - b) < 0.04 * b for b in s["repeats"]):
                clue["repeat"] = 1
                why.append(f"same rhythm ({m['repeat']:,.0f} ms)")
        if sounds:
            v = sounds.get(s["id"])
            if v is None:
                clue["no recording"] = 1
            else:
                v = clue["ear"] = float(np.clip(likeness(v) - usual, -0.17, 1.0))
                if v > 0.2:
                    why.append("sounds like the recording")
        z = sum(WEIGHT[k] * float(v) for k, v in clue.items())
        if s["places"] and "Worldwide" not in s["places"] and all(p in FAR for p in s["places"]) and hz and hz > 30e6:
            z -= 1.0                                                    # VHF and above doesn't carry from there
        out.append({"sig": s, "z": z, "why": why})
    out.sort(key=lambda r: -r["z"])
    if not out:
        return []
    top = max(out[0]["z"], NONE[bool(hz)])
    every = sum(np.exp(r["z"] - top) for r in out) + np.exp(NONE[bool(hz)] - top)
    for r in out:
        r["score"] = float(np.exp(r["z"] - top) / every)
    return [r for r in out[:limit] if r["why"]]


# Checked with pieces of the library's recordings through a made-up receiver with noise, a third of the signals not in the library at all: of the
# names with a score of 0.5 to 0.7 about six in ten were right, above 0.7 nine in ten and more. Real reception is harder, so the top stays below that.
SURE = [(0, 0), (0.35, 0.3), (0.6, 0.57), (0.8, 0.8), (1, 0.92)]


def sure(score):
    """How often a name with this score is the right one."""
    x, y = zip(*SURE)
    return round(float(np.interp(score, x, y)), 2)


def chance(v):
    """In steps of five: more would only look exact."""
    return "under 5 %" if v < 0.05 else f"{min(95, round(v * 20) * 5)} %"


def numbers(s):
    """Speeds and tone distances that the wiki's text gives for a signal."""
    if "said" not in s:
        t = s["name"] + " " + s["text"]
        n = r"([\d.,]*\d)\s*"
        num = lambda v: float(v.replace(",", ""))                       # noqa: E731
        s["said"] = {"speed": [num(v) for v in re.findall(n + r"(?:bps|bd|baud|bit/s|sym/s|symbols)", t, re.I) if num(v) > 5],
                     "shift": [num(v) for v in re.findall(n + r"Hz\s+(?:shift|spac)", t, re.I)] + [num(v) for v in re.findall(r"(?:shift|spacing)\D{0,12}?" + n + "Hz", t, re.I)]}
    return s["said"]


def told(m):
    """The measurements in words."""
    if not m:
        return "Nothing stands out from the noise here."
    w = m["width"]
    out = [f"{w / 1e6:.2f} MHz wide" if w > 1e6 else f"{w / 1000:.1f} kHz wide" if w > 999 else f"{w:.0f} Hz wide", f"{m['db']:.0f} dB above the noise" if m["db"] < 70 else "no noise"]
    if m["kind"]:
        out.append(("probably " if m["sure"] < 0.55 else "") + KIND_NAMES[m["kind"]])
    if m["tones"] and m["tones"] > 1:
        out.append(f"{m['tones']} tones {m['shift']:,.0f} Hz apart")
    if m["speed"]:
        out.append(f"{m['speed']:,.0f} symbols a second")
    if m["repeat"]:
        out.append(f"repeats every {m['repeat']:,.0f} ms")
    elif m["on"] < 0.8:
        out.append("in bursts")
    return " · ".join(out)


# ---------------------------------------------------------------------------- the whole way, from a recording to names
EAR = {"USB": "usb", "LSB": "usb", "SSB": "usb", "CW": "usb", "NFM": "fm", "FM": "fm", "AM": "am", "WFM": "fm", "DSB": "am"}


def read_iq(path, fmt, rate, offset, secs=8.0, want=240_000):
    """A raw recording (cu8, cs8, cs16) around `offset` Hz from its middle, brought down to about `want` samples a second."""
    kind = {"cu8": np.uint8, "cs8": np.int8, "cs16": np.dtype("<i2")}[fmt]
    full = 32768 if fmt == "cs16" else 128
    raw = np.memmap(path, kind, "r")
    n = min(len(raw) // 2, int(rate * secs))
    down = max(1, int(rate // want))
    taps = signal.firwin(16 * down + 1, 0.85 / down).astype(np.float32) if down > 1 else None
    out, at, size, old = [], 0, 1 << 19, np.zeros(16 * down if down > 1 else 0, np.complex64)
    size -= size % down
    while at < n:
        b = np.asarray(raw[2 * at:2 * min(n, at + size)], np.float32)
        x = (b[::2] + 1j * b[1::2]) / full - ((127.5 + 127.5j) / 128 if fmt == "cu8" else 0)
        x = (x * np.exp(-2j * np.pi * ((offset / rate * (at + np.arange(len(x)))) % 1.0))).astype(np.complex64)
        if down > 1:
            y = np.concatenate([old, x])
            old = y[-16 * down:]
            x = signal.upfirdn(taps, y, 1, down)[16:16 + len(x) // down].astype(np.complex64)
        out.append(x)
        at += size
    return np.concatenate(out) if out else np.zeros(0, np.complex64), rate / down


def as_heard(x, fs, centre, width):
    """A narrow signal as a single-sideband receiver plays it, in the middle of the audio, with no more noise than its width lets in."""
    x, fs = nearer(x, fs, centre, 2 * FS)
    taps = signal.firwin(513, min(0.9 * fs / 2, width * 0.6 + 200), fs=fs)
    x = signal.fftconvolve(x, taps, "same") * np.exp(2j * np.pi * 1500 / fs * np.arange(len(x)))
    n = int(len(x) * FS / fs)
    return np.interp(np.arange(n) * fs / FS, np.arange(len(x)), np.real(x))


def picture_of(x, fs, width, path):
    """A waterfall like those of the wiki: frequency across, time downwards."""
    from PIL import Image
    span = min(fs, max(width * 3, 600))
    x, fs = nearer(x, fs, 0, span * 1.2)
    n = 512 if len(x) > 60_000 else 256 if len(x) > 8000 else 128
    hop = max(1, len(x) // 420)
    rows = np.array([x[i:i + n] for i in range(0, max(1, len(x) - n), hop)][:420])
    z = np.abs(np.fft.fft(rows * np.hanning(n), axis=1)) ** 2 + 1e-12
    db = 10 * np.log10(np.fft.fftshift(z, axes=1))
    db = db[:, np.abs(np.fft.fftshift(np.fft.fftfreq(n, 1 / fs))) <= span / 2]
    lo = np.percentile(db, 30)
    v = np.clip((db - lo) / max(12, np.percentile(db, 99.7) - lo), 0, 1)
    stops = np.array([(0, 6, 10, 30), (0.3, 20, 50, 120), (0.55, 30, 150, 170), (0.78, 240, 200, 70), (1, 255, 255, 235)], float)
    rgb = np.stack([np.interp(v, stops[:, 0], stops[:, k]) for k in (1, 2, 3)], 2).astype(np.uint8)
    Image.fromarray(rgb).resize((560, 360), Image.BILINEAR).save(path)
    return span


def identify(job):
    """job: {"path", "hz" or None, "picture"} and for raw recordings {"fmt", "rate", "offset"}; other files are sound. Returns what the page shows."""
    began = time.time()
    m, sounds, span = clues(job)
    if not m and (job.get("fmt") or not sounds):
        return {"said": told(None) if job.get("fmt") else "There is nothing to hear in this recording.", "rank": [], "m": None, "span": span}
    hz = job.get("hz")
    if hz and m and job.get("fmt"):
        hz += job.get("moved", 0) + m["centre"]
    return {"said": told(m), "m": m, "span": span, "took": round(time.time() - began, 1), "hz": hz,
            "rank": [{"id": r["sig"]["id"], "score": round(r["score"], 3), "sure": sure(r["score"]), "why": r["why"]} for r in rank(hz, m, sounds)]}


def keep(folder, heard, played, m):
    """What is needed to know this signal again, should somebody give it a name: its sound and the fingerprint of it."""
    mode = "usb" if "usb" in heard and heard["usb"] else m and m["kind"] == "am" and heard.get("am") and "am" or next((k for k, v in heard.items() if v), None)
    if not mode:
        return
    np.savez(f"{folder}/signal.npz", mode={"usb": "USB", "fm": "NFM", "am": "AM"}[mode], **heard[mode])
    x, fs = played[mode]
    x = np.asarray(x, np.float32)
    subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-y", "-f", "f32le", "-ar", str(fs), "-ac", "1", "-i", "-", "-ar", "24000", f"{folder}/signal.ogg"],
                   input=(x / (np.abs(x).max() + 1e-9) * 0.7).astype("<f4").tobytes(), timeout=30, check=False)


def clues(job):
    """(the measurements, how much it sounds like each signal of the library, the width of the picture made)."""
    lib = prints()
    heard, sounds, played = {}, None, {}
    if job.get("fmt"):
        if job.get("reach", 0) > 15_000:                                    # only roughly known where it is: look for it in all that was received
            x, fs = read_iq(job["path"], job["fmt"], job["rate"], job["offset"], 1.0, 1e9)
            near = find(x, fs, 0.0, job["reach"])
            if near:
                job["moved"] = near[0]
                job["offset"] += near[0]
        x, fs = read_iq(job["path"], job["fmt"], job["rate"], job["offset"], job.get("secs", 8))
        near = find(x, fs, 0.0, 15_000)
        if near and near[1] > 0.55 * fs:                                    # wider than this look: everything the receiver gave
            x, fs = read_iq(job["path"], job["fmt"], job["rate"], job["offset"], 1.0, 1e9)
        m = measure(x, fs, 0.0, 15_000)
        if m and lib is not None and m["width"] < 40_000:
            import sdr_dsp
            for mode, off in (("usb", m["centre"] - 1500), ("fm", m["centre"]), ("am", m["centre"])):
                if (mode == "usb") == (m["width"] < 4000) or mode == "am" and m["kind"] == "am":
                    if mode == "usb":
                        played[mode] = as_heard(x, fs, m["centre"], m["width"]), FS
                    else:
                        played[mode] = sdr_dsp.Demod(fs, off, mode, max(m["width"] * 1.3, 8000), FS * 2).process(x), FS * 2
                    heard[mode] = listen(*played[mode])
        span = picture_of(x * np.exp(-2j * np.pi * (m["centre"] if m else 0) / fs * np.arange(len(x))), fs, m["width"] if m else 5000, job["picture"])
    else:
        x = read_sound(job["path"], 20, FS, job.get("start", 0))
        if len(x) < FS or np.max(np.abs(x)) < 1e-3:
            return None, None, None
        m = measure(signal.hilbert(x), FS)
        if m:
            m["audio"] = True
        mine = listen(x, FS) if lib is not None else None
        heard = {k: mine for k in ("usb", "fm", "am")}
        played = dict.fromkeys(heard, (x, FS))
        a = signal.hilbert(x)
        span = picture_of(a * np.exp(-2j * np.pi * (m["centre"] if m else 1500) / FS * np.arange(len(a))), FS, m["width"] if m else 1000, job["picture"])
    if job.get("keep"):
        keep(job["keep"], heard, played, m)
    heard = {k: alike(v, lib) for k, v in heard.items() if v}
    if heard:
        sounds = {}
        for s in everything():
            v = [heard[k][s["id"]] for k in {EAR.get(x) for x in s["modes"]} & set(heard) if s["id"] in heard[k]]
            if v:
                sounds[s["id"]] = max(v)
    return m, sounds, span


if __name__ == "__main__":
    if sys.argv[1:] == ["prints"]:
        t = time.time()
        print(make_prints(), "pieces in", round(time.time() - t), "s")
    elif sys.argv[1:2] == ["identify"]:
        print(json.dumps(identify(json.loads(sys.argv[2])), default=float))
