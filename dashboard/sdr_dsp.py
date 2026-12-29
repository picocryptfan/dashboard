"""DSP for the SDR page: audio noise-filter chain, channel demodulators, channel power, crash-safe WAV writer.

No GTK here; used by sdr_audio.py (rx_fm audio filter pipe) and sdr_scan.py (scanner / IQ replay).
Audio is float32 in -1..1 internally, int16 on the wire.
"""
import json
import os
import struct
import time

import numpy as np
from scipy import signal

RUN = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
AUDIO_CTL = f"{RUN}/sdr-audio.json"       # filter settings + record path (written by the dashboard)
AUDIO_STATUS = f"{RUN}/sdr-audio-status.json"
NOISE = f"{RUN}/sdr-noise.json"           # the last learned noise profile
MIN_FREE = 1_000_000_000                  # recordings stop when the disk has less than this left
DEFAULT_BW = {"fm": 16_000, "am": 10_000, "wbfm": 200_000, "usb": 3_000, "lsb": 3_000}

FILTER_DEFAULTS = {"dc": True, "nb": False, "hp": 0, "lp": 0, "notch": False, "notch_hz": 1000,
                   "notch_auto": False, "nr": False, "nr_amount": 0.7, "nr_learn": 0, "gain": 1.0,
                   "record": None}


# ---------------------------------------------------------------------------- WAV writer
def free_path(path):
    """path, or if that exists already, the same name with -2, -3..."""
    base, ext = os.path.splitext(path)
    n = 1
    while os.path.exists(path):
        n += 1
        path = f"{base}-{n}{ext}"
    return path


class WavWriter:
    """16-bit mono WAV whose header is rewritten every second, so a killed process still leaves a valid file.
    Never overwrites a file. Stops by itself when the disk is nearly full or the file reaches WAV's 4 GB."""

    def __init__(self, path, rate):
        self.rate = int(rate)
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        self.path = free_path(path)
        self.f = open(self.path, "xb")
        self.n = 0
        self._hdr()
        self.checked = time.time()

    def _hdr(self):
        d = self.n * 2
        self.f.seek(0)
        self.f.write(b"RIFF" + struct.pack("<I", 36 + d) + b"WAVEfmt " +
                     struct.pack("<IHHIIHH", 16, 1, 1, self.rate, self.rate * 2, 2, 16) + b"data" + struct.pack("<I", d))
        self.f.seek(0, 2)

    def write(self, pcm16):
        if not self.f:
            return
        b = np.asarray(pcm16, dtype="<i2").tobytes()
        self.f.write(b)
        self.n += len(b) // 2
        if time.time() - self.checked > 1:
            self.checked = time.time()
            self._hdr()
            self.f.flush()
            s = os.statvfs(self.path)
            if s.f_bavail * s.f_frsize < MIN_FREE or self.n * 2 > 4_000_000_000:
                self.close()

    @property
    def seconds(self):
        return self.n / self.rate

    def close(self):
        if self.f:
            self._hdr()
            self.f.close()
            self.f = None


def to_pcm16(x):
    return (np.clip(x, -1, 1) * 32767).astype(np.int16)


# ---------------------------------------------------------------------------- audio filter chain
class AudioChain:
    """DC removal, impulse noise blanker, high/low-pass, notch (manual or auto), spectral-gate noise reduction.

    process() accepts any length and returns the same number of samples (the spectral gate adds two
    hops of delay, ~20 ms at 24 kHz). Settings may be changed at any time with configure().
    profile: file that keeps the learned noise, so a new station or scan hit doesn't learn it again."""

    def __init__(self, rate, cfg=None, profile=None):
        self.rate = int(rate)
        self.profile = profile
        self.cfg = dict(FILTER_DEFAULTS)
        self.hop = 256 if rate <= 32000 else 512
        self.nfft = self.hop * 2
        self.win = np.sqrt(np.hanning(self.nfft + 1)[:-1]).astype(np.float32)   # sqrt-Hann, 50 % overlap = COLA
        self._reset_spectral()
        self.noise = None                                # learned / tracked noise magnitude per bin
        self.learn = []                                  # frames collected while learning a noise profile
        self.learn_frames = 0
        self.psm = None                                  # smoothed magnitude
        self.min_hist = []                               # for adaptive noise-floor tracking
        self.gain_prev = None
        self.dc_x = self.dc_y = 0.0
        self.nb_rms = 0.05
        self.sos = None
        self.zi = None
        self.notch_ba = None
        self.notch_zi = None
        self.notch_found = None
        self.spec_acc = None
        self.spec_n = 0
        self.spectral_on = False
        self.configure(cfg or {})

    def _reset_spectral(self):
        self.inbuf = np.zeros(0, np.float32)
        self.prev = np.zeros(self.hop, np.float32)       # last half-frame of input (STFT)
        self.ola = np.zeros(self.hop, np.float32)        # overlap-add tail
        self.outbuf = np.zeros(self.hop, np.float32)     # processed, not returned yet: the constant delay

    def configure(self, cfg):
        old = dict(self.cfg)
        self.cfg.update({k: v for k, v in cfg.items() if k in FILTER_DEFAULTS})
        c = self.cfg
        if (c["hp"], c["lp"]) != (old["hp"], old["lp"]) or self.sos is None:
            self._design_bp()
        if ((c["notch"], c["notch_hz"], c["notch_auto"]) != (old["notch"], old["notch_hz"], old["notch_auto"])
                or (c["notch"] and self.notch_ba is None)):
            if not c["notch_auto"]:
                self.notch_found = None
            self._design_notch(self.notch_found if c["notch_auto"] else c["notch_hz"])
        if c["nr_learn"] and c["nr_learn"] != old["nr_learn"] and not self._load_noise():
            self.learn = []
            self.learn_frames = int(1.5 * self.rate / self.hop)   # 1.5 s of audio becomes the noise profile

    def _load_noise(self):
        try:
            with open(self.profile) as f:
                d = json.load(f)
            if [d["id"], d["rate"]] != [self.cfg["nr_learn"], self.rate]:
                return False
            self.noise = np.array(d["noise"], np.float32)
            return len(self.noise) == self.nfft // 2 + 1
        except (OSError, TypeError, ValueError, KeyError):
            return False

    def _design_bp(self):
        ny = self.rate / 2
        hp, lp = float(self.cfg["hp"] or 0), float(self.cfg["lp"] or 0)
        parts = []
        if 20 <= hp < ny * 0.8:
            parts.append(signal.butter(4, hp / ny, "highpass", output="sos"))
        if 300 <= lp < ny * 0.95:
            parts.append(signal.butter(6, lp / ny, "lowpass", output="sos"))
        if parts:
            self.sos = np.vstack(parts)
            self.zi = np.zeros((self.sos.shape[0], 2))
        else:
            self.sos = np.zeros((0, 6))
            self.zi = None

    def _design_notch(self, hz):
        hz = float(hz or 0)       # auto mode with nothing found yet -> no notch
        if self.cfg["notch"] and 50 <= hz < self.rate / 2 * 0.9:
            b, a = signal.iirnotch(hz, 12, self.rate)
            self.notch_ba = (b, a)
            self.notch_zi = np.zeros(2)
        else:
            self.notch_ba = None

    # -- per-sample stages (vectorised over a block)
    def _dc(self, x):
        # one-pole DC blocker y[n] = x[n] - x[n-1] + R y[n-1]
        r = 0.995
        y, zf = signal.lfilter([1, -1], [1, -r], x, zi=[self.dc_y * r - self.dc_x])
        self.dc_x, self.dc_y = (float(x[-1]), float(y[-1])) if len(x) else (self.dc_x, self.dc_y)
        return y.astype(np.float32)

    def _nb(self, x):
        # blank short impulses (ignition / switching clicks) that jump far above the running level
        a = np.abs(x)
        rms = float(np.sqrt(np.mean(x * x)) + 1e-6)
        self.nb_rms = 0.9 * self.nb_rms + 0.1 * rms
        thr = max(6 * self.nb_rms, 0.08)
        bad = a > thr
        if bad.any():
            bad = np.convolve(bad.astype(np.float32), np.ones(5, np.float32), "same") > 0   # widen a little
            x = x.copy()
            x[bad] = 0.0
        return x

    def _stft_frame(self, frame):
        """frame: nfft samples (windowed inside). Returns processed nfft samples (windowed) for overlap-add."""
        spec = np.fft.rfft(frame * self.win)
        mag = np.abs(spec).astype(np.float32)
        if self.cfg["notch"] and self.cfg["notch_auto"]:
            self.spec_acc = mag if self.spec_acc is None else self.spec_acc + mag
            self.spec_n += 1
        if not self.cfg["nr"]:
            return frame * self.win * self.win      # identity path (sqrt-Hann^2 sums to 1 with 50 % overlap)
        if self.learn_frames > 0:
            self.learn.append(mag)
            self.learn_frames -= 1
            if self.learn_frames == 0 and self.learn:
                self.noise = np.mean(self.learn, axis=0) * 1.2
                self.min_hist = []
                if self.profile:
                    write_json(self.profile, {"id": self.cfg["nr_learn"], "rate": self.rate,
                                              "noise": self.noise.tolist()})
        elif not self.cfg.get("nr_learn"):
            # adaptive: minimum statistics on the smoothed magnitude over ~1.5 s (bias-corrected)
            self.psm = mag if self.psm is None else 0.8 * self.psm + 0.2 * mag
            self.min_hist.append(self.psm)
            keep = max(8, int(1.5 * self.rate / self.hop))
            if len(self.min_hist) > keep:
                self.min_hist.pop(0)
            est = np.min(self.min_hist, axis=0) * 1.7
            self.noise = est if self.noise is None else 0.8 * self.noise + 0.2 * est
        if self.noise is None:
            return frame * self.win * self.win
        amt = float(self.cfg["nr_amount"])
        g = 1.0 - amt * 1.5 * self.noise / (mag + 1e-9)
        g = np.clip(g, 0.08 + 0.3 * (1 - amt), 1.0)
        # smooth across frequency and time to keep "musical noise" down
        g = np.convolve(g, np.ones(3) / 3, "same")
        if self.gain_prev is not None and len(self.gain_prev) == len(g):
            g = np.maximum(g, 0.6 * self.gain_prev)
        self.gain_prev = g
        return np.fft.irfft(spec * g, self.nfft).astype(np.float32) * self.win

    def _auto_notch(self):
        if self.spec_n < int(self.rate / self.hop):          # once a second
            return
        m = self.spec_acc / self.spec_n
        self.spec_acc, self.spec_n = None, 0
        f = np.fft.rfftfreq(self.nfft, 1 / self.rate)
        band = (f > 150) & (f < min(4000, self.rate / 2 * 0.9))
        if not band.any():
            return
        idx = np.flatnonzero(band)
        k = idx[np.argmax(m[idx])]
        if m[k] > 8 * np.median(m[idx]):                     # a steady tone ~18 dB above the rest
            hz = float(f[k])
            if self.notch_found is None or abs(hz - self.notch_found) > 15:
                self.notch_found = hz
                self._design_notch(hz)

    def process(self, x):
        x = np.asarray(x, np.float32)
        if not len(x):
            return x
        c = self.cfg
        if c["dc"]:
            x = self._dc(x)
        if c["nb"]:
            x = self._nb(x)
        if self.zi is not None and len(self.sos):
            x, self.zi = signal.sosfilt(self.sos, x, zi=self.zi)
            x = x.astype(np.float32)
        if self.notch_ba is not None:
            x, self.notch_zi = signal.lfilter(*self.notch_ba, x, zi=self.notch_zi)
            x = x.astype(np.float32)
        if c["nr"] or (c["notch"] and c["notch_auto"]):
            x = self._spectral(x)
            if c["notch"] and c["notch_auto"]:
                self._auto_notch()
            self.spectral_on = True
        elif self.spectral_on:
            self.spectral_on = False
            self._reset_spectral()
        return (x * float(c["gain"])).astype(np.float32)

    def _spectral(self, x):
        self.inbuf = np.concatenate([self.inbuf, x])
        out = [self.outbuf]
        h = self.hop
        while len(self.inbuf) >= h:
            cur = self.inbuf[:h]
            self.inbuf = self.inbuf[h:]
            y = self._stft_frame(np.concatenate([self.prev, cur]))
            out.append(self.ola + y[:h])
            self.ola = y[h:].copy()
            self.prev = cur
        res = np.concatenate(out)
        self.outbuf = res[len(x):]
        return res[:len(x)]


# ---------------------------------------------------------------------------- demodulators
class Demod:
    """Complex baseband at `rate_in`, channel at `offset` Hz -> audio at `rate_out` (FM/AM/USB/LSB/WBFM).

    Stateful across calls (continuous phase and filter states). Click-free when rate_in is a multiple of
    48 kHz (240 kHz for WBFM); other rates are resampled block by block."""

    def __init__(self, rate_in, offset, mode="fm", bw=None, rate_out=None):
        self.mode = mode
        self.rate_in = float(rate_in)
        self.offset = float(offset)
        # SSB: centre the 0-3 kHz sideband on 0 Hz before the channel filter (shifted back in audio())
        self.mix = self.offset + {"usb": 1500, "lsb": -1500}.get(mode, 0)
        self.bw = float(bw or DEFAULT_BW[mode])
        self.rate_out = int(rate_out or (48000 if mode == "wbfm" else 24000))
        mid = 240_000 if mode == "wbfm" else 48_000
        self.d1 = max(1, int(round(self.rate_in / mid)))          # stage 1 decimation
        self.rate_mid = self.rate_in / self.d1
        self.phase = 0.0
        ny = self.rate_in / 2
        if self.d1 > 1:   # polyphase FIR decimator; length k*d1+1 keeps the output grid aligned across blocks
            k = max(8, int(np.ceil(300 / self.d1)))
            self.h1 = signal.firwin(k * self.d1 + 1, min(0.42 * self.rate_mid / ny, 0.9),
                                    window=("kaiser", 8)).astype(np.float32)
            self.hist = np.zeros(len(self.h1) - 1, np.complex64)
        else:
            self.h1 = None
        self.osc = {}
        chan = min(self.bw / 2, 0.45 * self.rate_mid)
        self.sos2 = signal.butter(6, chan / (self.rate_mid / 2), output="sos")
        self.z2 = np.zeros((self.sos2.shape[0], 2), complex)
        self.last = 1 + 0j
        self.ssb_phase = 0.0
        self.agc = None         # the running level, from the first block on
        self.dc = None
        if mode == "wbfm":
            a = np.exp(-1 / (self.rate_mid * 75e-6))
            self.deemp = ([1 - a], [1, -a])
            self.deemp_z = np.zeros(1)
        else:
            self.deemp = None
        cut = min(0.45 * self.rate_out, 15000 if mode == "wbfm" else 4000 if mode == "fm" else 3500)
        self.post_sos = signal.butter(6, cut / (self.rate_mid / 2), output="sos")
        self.post_z = np.zeros((self.post_sos.shape[0], 2))
        r = self.rate_mid / self.rate_out
        self.d2 = int(round(r)) if abs(r - round(r)) < 1e-6 and r >= 1 else 0   # 0 = non-integer, resample
        self.k2 = 0
        self.res_up, self.res_down = _ratio(self.rate_out, self.rate_mid)

    def channel(self, iq):
        """Mix the channel to 0 Hz, filter and decimate to rate_mid. Returns complex samples."""
        n = len(iq)
        w = -2 * np.pi * self.mix / self.rate_in
        osc = self.osc.get(n)
        if osc is None:
            osc = self.osc[n] = np.exp(1j * w * np.arange(n)).astype(np.complex64)
            if len(self.osc) > 8:
                self.osc = {n: osc}
        x = np.asarray(iq, np.complex64) * (osc * np.complex64(np.exp(1j * self.phase)))
        self.phase = float((self.phase + w * n) % (2 * np.pi))
        if self.h1 is not None:
            d, L1 = self.d1, len(self.h1) - 1
            buf = np.concatenate([self.hist, x])
            m = (len(buf) - 1 - L1) // d + 1 if len(buf) > L1 else 0     # outputs available
            if m <= 0:
                self.hist = buf
                x = np.zeros(0, np.complex64)
            else:
                y = signal.upfirdn(self.h1, buf[:L1 + (m - 1) * d + 1], 1, d)
                x = y[L1 // d: L1 // d + m]
                self.hist = buf[m * d:]
        x, self.z2 = signal.sosfilt(self.sos2, x, zi=self.z2)
        return x

    def audio(self, x):
        """Demodulate channel samples from channel() -> float32 audio at rate_out."""
        if not len(x):
            return np.zeros(0, np.float32)
        m = self.mode
        if m in ("fm", "wbfm"):
            prev = np.concatenate([[self.last], x[:-1]])
            self.last = x[-1]
            a = np.angle(x * np.conj(prev)) * self.rate_mid / (2 * np.pi * (75_000 if m == "wbfm" else 5_000))
            if self.deemp:
                a, self.deemp_z = signal.lfilter(*self.deemp, a, zi=self.deemp_z)
        elif m == "am":
            env = np.abs(x)
            mean = float(np.mean(env))
            self.dc = mean if self.dc is None else 0.99 * self.dc + 0.01 * mean
            a = self._level(env - self.dc)
        else:   # usb / lsb: shift by -/+1.5 kHz so the sideband is centred, low-pass (sos2), shift back, real part
            sign = 1 if m == "usb" else -1
            n = len(x)
            w = sign * 2 * np.pi * 1500 / self.rate_mid
            ph = self.ssb_phase + w * np.arange(n)
            self.ssb_phase = float((self.ssb_phase + w * n) % (2 * np.pi))
            a = self._level(np.real(x * np.exp(1j * ph)))
        a, self.post_z = signal.sosfilt(self.post_sos, np.asarray(a, np.float64), zi=self.post_z)
        if self.d2 == 1:
            pass
        elif self.d2:
            n = len(a)
            a = a[self.k2::self.d2]
            self.k2 = (self.k2 - n) % self.d2
        else:
            a = signal.resample_poly(a, self.res_up, self.res_down)
        return a.astype(np.float32)

    def _level(self, a):
        """Automatic volume for AM and SSB."""
        peak = max(float(np.max(np.abs(a))), 1e-9)
        self.agc = peak if self.agc is None else 0.95 * self.agc + 0.05 * peak
        return a / (self.agc * 2.5)

    def process(self, iq):
        return self.audio(self.channel(iq))


def _ratio(out, inp):
    from fractions import Fraction
    fr = Fraction(int(round(out)), int(round(inp))).limit_denominator(1000)
    return fr.numerator, fr.denominator


# ---------------------------------------------------------------------------- channel power
def psd_db(iq, nfft=2048):
    """Averaged power spectrum (dB), fftshifted, of complex samples."""
    n = (len(iq) // nfft) * nfft
    if n == 0:
        nfft = max(64, 1 << int(np.log2(max(len(iq), 64))))
        n = (len(iq) // nfft) * nfft
        if n == 0:
            return np.full(nfft, -200.0)
    w = np.hanning(nfft).astype(np.float32)
    seg = iq[:n].reshape(-1, nfft) * w
    p = np.mean(np.abs(np.fft.fft(seg, axis=1)) ** 2, axis=0)
    return 10 * np.log10(np.fft.fftshift(p) + 1e-20)


def channel_snr(psd, rate, offsets, bws, dc_excl=2000):
    """SNR (dB above the median floor) of each channel at offsets (Hz from centre) with bandwidths.
    Bins within dc_excl Hz of the tuned centre (the RTL-SDR DC spike) are left out of the measurement."""
    n = len(psd)
    floor = float(np.median(psd))
    dc_lo, dc_hi = int(n / 2 - dc_excl / rate * n), int(n / 2 + dc_excl / rate * n) + 1
    out = []
    for off, bw in zip(offsets, bws):
        c = int(round(off / rate * n + n / 2))
        half = max(1, int(bw / 2 / rate * n))
        lo, hi = max(0, c - half), min(n, c + half + 1)
        if hi <= lo:
            out.append(-99.0)
            continue
        idx = np.arange(lo, hi)
        keep = idx[(idx < dc_lo) | (idx >= dc_hi)]
        lin = np.mean(10 ** (psd[keep if len(keep) else idx] / 10))
        out.append(float(10 * np.log10(lin + 1e-20) - floor))
    return out, floor


# ---------------------------------------------------------------------------- control file helpers
class CtlFile:
    """Re-reads a JSON control file when its mtime changes."""

    def __init__(self, path, defaults=None):
        self.path = path
        self.mtime = None
        self.data = dict(defaults or {})

    def poll(self):
        try:
            m = os.stat(self.path).st_mtime_ns
        except OSError:
            return False
        if m == self.mtime:
            return False
        self.mtime = m
        try:
            with open(self.path) as f:
                self.data.update(json.load(f))
            return True
        except (OSError, ValueError):
            return False


def write_json(path, d):
    tmp = f"{path}.{os.getpid()}.tmp"
    try:
        with open(tmp, "w") as f:
            json.dump(d, f)
        os.replace(tmp, path)
    except OSError:
        pass
