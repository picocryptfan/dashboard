"""HackRF transmit for the Dashboard: APRS, CW, FM voice, and test signals.

Any frequency the HackRF can tune (the owner's choice, for tests into a dummy load). One transmission at a
time; Transmission.stop() ends it at any moment, and it also ends if the dashboard does, because the HackRF
is fed through a pipe from here.

The HackRF's output is low (roughly 1-15 mW depending on band) and is NOT filtered: harmonics and spurs are
strong. Use a band-pass filter (and an amplifier if you want range) before putting it on an antenna.
"""
import shutil
import subprocess
import threading
import time

import numpy as np
from scipy import signal

from apart import apart

FS = 2_400_000          # HackRF TX sample rate (2.4 MS/s = 50 x 48 kHz audio)
AUDIO_FS = 48_000
VOICE_MAX_S = 180       # longest single push-to-talk

# Canadian amateur allocations (Hz), used to label frequencies. 60 m is channelized: excluded.
HAM_BANDS = [(1_800_000, 2_000_000), (3_500_000, 4_000_000), (7_000_000, 7_300_000), (10_100_000, 10_150_000),
             (14_000_000, 14_350_000), (18_068_000, 18_168_000), (21_000_000, 21_450_000),
             (24_890_000, 24_990_000), (28_000_000, 29_700_000), (50_000_000, 54_000_000),
             (144_000_000, 148_000_000), (222_000_000, 225_000_000), (430_000_000, 450_000_000),
             (902_000_000, 928_000_000), (1_240_000_000, 1_300_000_000), (2_300_000_000, 2_450_000_000),
             (3_300_000_000, 3_500_000_000), (5_650_000_000, 5_925_000_000)]


PLACEHOLDER_CALLS = {"", "N0CALL", "NOCALL", "MYCALL", "RXONLY"}


class TxRefused(Exception):
    pass


def is_placeholder(call):
    return (call or "").strip().upper() in PLACEHOLDER_CALLS


HACKRF_RANGE = (1_000_000, 6_000_000_000)


def check_tx(freq_hz):
    """Only checks what the hardware can do; no band or callsign restrictions."""
    if not HACKRF_RANGE[0] <= freq_hz <= HACKRF_RANGE[1]:
        raise TxRefused("The HackRF tunes 1 MHz to 6 GHz.")
    if not shutil.which("hackrf_transfer"):
        raise TxRefused("hackrf_transfer is not installed.")


# ------------------------------------------------------------------ AX.25 / APRS
def _addr(call, last=False, h=False):
    call = call.upper()
    base, _, ssid = call.partition("-")
    b = bytearray((c << 1) for c in base.ljust(6)[:6].encode())
    s = int(ssid) if ssid.isdigit() else 0
    b.append(0x60 | (s << 1) | (0x80 if h else 0) | (1 if last else 0))
    return bytes(b)


def crc16_x25(data):
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ 0x8408 if crc & 1 else crc >> 1
    return (~crc) & 0xFFFF


def ax25_frame(src, info, dest="APZTDB", path=("WIDE1-1", "WIDE2-1")):
    calls = [dest, src] + list(path)
    a = b"".join(_addr(c, last=(i == len(calls) - 1)) for i, c in enumerate(calls))
    body = a + b"\x03\xf0" + info.encode("latin-1", "replace")
    fcs = crc16_x25(body)
    return body + bytes([fcs & 0xFF, fcs >> 8])


def hdlc_bits(frame, pre_flags=40, post_flags=4):
    bits = []
    flag = [0, 1, 1, 1, 1, 1, 1, 0]  # 0x7E LSB first
    for _ in range(pre_flags):
        bits += flag
    ones = 0
    for byte in frame:
        for i in range(8):
            b = (byte >> i) & 1
            bits.append(b)
            if b:
                ones += 1
                if ones == 5:
                    bits.append(0)  # bit stuffing
                    ones = 0
            else:
                ones = 0
    for _ in range(post_flags):
        bits += flag
    # NRZI: 0 = change tone, 1 = keep
    out, state = [], 1
    for b in bits:
        if b == 0:
            state ^= 1
        out.append(state)
    return out


def afsk(bits, fs=AUDIO_FS, baud=1200, mark=1200, space=2200, level=0.8):
    spb = fs / baud
    n = int(len(bits) * spb)
    idx = np.minimum((np.arange(n) / spb).astype(int), len(bits) - 1)
    freq = np.where(np.asarray(bits)[idx] == 1, mark, space)
    phase = 2 * np.pi * np.cumsum(freq) / fs
    pad = np.zeros(int(fs * 0.05))
    return np.concatenate([pad, level * np.sin(phase), pad]).astype(np.float32)


def aprs_position(lat, lon, symbol=">", table="/", comment=""):
    la = f"{int(abs(lat)):02d}{(abs(lat) % 1) * 60:05.2f}{'N' if lat >= 0 else 'S'}"
    lo = f"{int(abs(lon)):03d}{(abs(lon) % 1) * 60:05.2f}{'E' if lon >= 0 else 'W'}"
    return f"={la}{table}{lo}{symbol}{comment[:40]}"


# ------------------------------------------------------------------ modulators
class FmModulator:
    """Audio blocks (float, -1..1, 48 kHz) -> IQ blocks at FS, without clicks between the blocks.
    voice=True: 300-3000 Hz only, pre-emphasis, and a limiter so loud speech can't widen the signal."""

    def __init__(self, deviation=5000.0, voice=False):
        self.dev = deviation
        self.voice = voice
        self.phase = 0.0
        self.up = FS // AUDIO_FS
        self.h = signal.firwin(20 * self.up + 1, 1 / self.up, window=("kaiser", 5.0)) * self.up
        self.tail = np.zeros(20)        # the audio before this block, which the interpolation filter reaches into
        if voice:
            self.band = signal.butter(2, [300, 3000], "bandpass", fs=AUDIO_FS, output="sos")
            self.band_z = np.zeros((len(self.band), 2))
            self.pre = np.array([1, -0.95]) / abs(1 - 0.95 * np.exp(-2j * np.pi * 1000 / AUDIO_FS))  # 1 kHz: x1
            self.pre_z = np.zeros(1)
            self.low = signal.butter(6, 3000, fs=AUDIO_FS, output="sos")
            self.low_z = np.zeros((len(self.low), 2))

    def __call__(self, audio):
        a = np.asarray(audio, dtype=np.float64)
        if self.voice:
            a, self.band_z = signal.sosfilt(self.band, a, zi=self.band_z)
            a, self.pre_z = signal.lfilter(self.pre, [1], a, zi=self.pre_z)
            a, self.low_z = signal.sosfilt(self.low, np.clip(a, -0.9, 0.9), zi=self.low_z)
        buf = np.concatenate([self.tail, a])
        self.tail = buf[-20:]
        fast = signal.upfirdn(self.h, buf, self.up)[20 * self.up: len(buf) * self.up]
        ph = self.phase + 2 * np.pi * self.dev / FS * np.cumsum(fast)
        self.phase = float(ph[-1] % (2 * np.pi))
        return np.exp(1j * ph)


MORSE = {"A": ".-", "B": "-...", "C": "-.-.", "D": "-..", "E": ".", "F": "..-.", "G": "--.", "H": "....",
         "I": "..", "J": ".---", "K": "-.-", "L": ".-..", "M": "--", "N": "-.", "O": "---", "P": ".--.",
         "Q": "--.-", "R": ".-.", "S": "...", "T": "-", "U": "..-", "V": "...-", "W": ".--", "X": "-..-",
         "Y": "-.--", "Z": "--..", "0": "-----", "1": ".----", "2": "..---", "3": "...--", "4": "....-",
         "5": ".....", "6": "-....", "7": "--...", "8": "---..", "9": "----.", "/": "-..-.", "?": "..--..",
         ".": ".-.-.-", ",": "--..--", "=": "-...-"}


def cw_blocks(text, wpm=18):
    """The keyed carrier for text, one dot, dash or pause at a time (5 ms raised-cosine edges)."""
    unit = int(1.2 / wpm * FS)
    ramp = int(0.005 * FS)
    edge = 0.5 - 0.5 * np.cos(np.linspace(0, np.pi, ramp))

    def key(units):
        env = np.ones(units * unit)
        env[:ramp], env[-ramp:] = edge, edge[::-1]
        return env
    dot, dash, gap = key(1), key(3), np.zeros(unit)
    for word in text.upper().split():
        for ch in word:
            for el in MORSE.get(ch, ""):
                yield dot if el == "." else dash
                yield gap
            yield np.zeros(2 * unit)
        yield np.zeros(4 * unit)


def to_int8(iq, level=0.9):
    """Interleaved I and Q, as the HackRF takes them."""
    out = np.empty(len(iq) * 2, dtype=np.int8)
    out[0::2] = np.round(np.real(iq) * 127 * level)
    out[1::2] = np.round(np.imag(iq) * 127 * level)
    return out


# ------------------------------------------------------------------ transmit
class Transmission:
    """One transmission. stop() ends it at any moment, also when it hasn't started yet."""
    busy = threading.Lock()         # there is one HackRF

    def __init__(self, freq, gain=20, amp=False):
        check_tx(freq)
        self.cmd = ["hackrf_transfer", "-t", "-", "-f", str(int(freq)), "-s", str(FS), "-x", str(int(gain)),
                    "-a", "1" if amp else "0"]
        self.stopped = threading.Event()
        self.procs = []
        self.lock = threading.Lock()
        self.ending = threading.Lock()

    def start(self, cmd, **pipes):
        """Start a program that stop() will end."""
        with self.lock:
            if self.stopped.is_set():
                raise TxRefused("Stopped before it started.")
            self.procs.append(subprocess.Popen(cmd, **pipes))
            return self.procs[-1]

    def stop(self):
        """Off the air. Returns at once; join() the returned thread to be sure it has ended."""
        with self.lock:
            self.stopped.set()
            procs = list(self.procs)
        for p in procs:
            p.terminate()               # lets hackrf_transfer switch the transmitter off properly
        t = threading.Thread(target=lambda: [self.end(p) for p in procs])
        t.start()
        return t

    def end(self, p):
        """Make sure a program is gone. stop() and send() both come here: the second one waits until the first is through, so nobody
        says it ended, or starts the next transmission, while the HackRF is still being restarted."""
        with self.ending:
            try:
                p.terminate()
                p.wait(1.5)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait()
                if "hackrf_transfer" in p.args:      # killed, it may have left the transmitter on: restart the HackRF
                    subprocess.run(["hackrf_spiflash", "-R"], capture_output=True, timeout=10)

    def send(self, blocks):
        """Transmit IQ blocks (complex, magnitude up to 1). Returns (ok, message)."""
        if not self.busy.acquire(blocking=False):
            raise TxRefused("Already transmitting.")
        p = None
        try:
            p = self.start(apart(self.cmd), stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            began = time.monotonic()
            try:
                for b in blocks:
                    p.stdin.write(to_int8(b).tobytes())
                    if self.stopped.is_set():
                        break
            except BrokenPipeError:     # it ended by itself, or was stopped
                pass
            try:
                p.stdin.close()
            except BrokenPipeError:
                pass
            if self.stopped.is_set():
                return True, f"stopped after {time.monotonic() - began:.0f} s"
            try:
                p.wait(10)              # it still has to send what it has buffered
            except subprocess.TimeoutExpired:
                return False, "the HackRF didn't finish"
            if p.returncode:
                return False, (p.stderr.read().decode("utf-8", "replace").strip().splitlines() or ["failed"])[-1]
            return True, "sent"
        finally:
            for q in self.procs:
                self.end(q)
            self.busy.release()


def send_aprs(tx, callsign, lat, lon, comment="", symbol=">"):
    info = aprs_position(lat, lon, symbol, "/", comment)
    fm = FmModulator(3500)
    ok, msg = tx.send([fm(afsk(hdlc_bits(ax25_frame(callsign, info))))])
    return ok, f"APRS {info} → {msg}"


def send_cw(tx, callsign, text, wpm=18):
    if callsign.upper() not in text.upper():
        text = f"{text} DE {callsign}"
    ok, msg = tx.send(cw_blocks(text, wpm))
    return ok, f"CW '{text}' → {msg}"


def send_tone(tx, seconds=5.0, tone_hz=1000, carrier=False):
    """Test signal: unmodulated carrier, or FM with a steady audio tone (2.5 kHz deviation)."""
    n = FS // 10                        # 0.1 s, a whole number of tone periods, so it can be repeated
    t = np.arange(n) / FS
    block = np.ones(n) if carrier else np.exp(1j * 2500 / tone_hz * np.sin(2 * np.pi * tone_hz * t))
    ok, msg = tx.send(block for _ in range(round(seconds * 10)))
    return ok, f"{'Carrier' if carrier else 'Tone'} → {msg}"


def send_voice(tx, seconds=VOICE_MAX_S):
    """The microphone, live, until tx.stop() (or the time limit)."""
    def mic():
        rec = tx.start(["pw-cat", "--record", "--raw", "--rate", str(AUDIO_FS), "--channels", "1",
                        "--format", "s16", "-"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        fm = FmModulator(5000, voice=True)
        for _ in range(int(seconds * 20)):
            raw = rec.stdout.read(AUDIO_FS // 20 * 2)       # 50 ms
            if not raw:
                if tx.stopped.is_set():
                    return
                raise TxRefused("no sound from the microphone")
            yield fm(np.frombuffer(raw[:len(raw) // 2 * 2], dtype=np.int16) / 16384)
    ok, msg = tx.send(mic())
    return ok, "Voice → " + (f"stopped at the {seconds // 60}-minute limit" if msg == "sent" else msg)
