#!/usr/bin/env python3
"""Listens to the Coast Guard's continuous marine broadcast on VHF and writes down the forecast. Works offline.

Two programs, so the receiver is free again as soon as the recording is over:
  * the recorder finds the channel that comes in best and saves the sound (.raw);
  * the writer follows that file, cuts it at pauses, has Whisper write down each piece, and hands the words to
    marine_radio.py. What wasn't clear then gets a second try with a better, slower model. It keeps one .json (the
    words, where they are in the recording, and the forecasts found) and one .opus sound file per broadcast in
    ~/.cache/gridsquare/marine-radio/.
Receive only.

usage: python3 -I marine_listen.py record DEVICE [minutes]     DEVICE: rtlsdr | hackrf | malachite
       python3 -I marine_listen.py write FILE                  FILE: without its ending; also to finish one that was cut off
       python3 -I marine_listen.py test RECORDING.wav FOLDER   (16 kHz mono; a recording instead of the radio)
"""
import fcntl
import glob
import os
import re
import select
import signal
import subprocess
import sys
import tempfile
import threading
import time
import wave
from datetime import datetime

import numpy as np
from scipy import signal as dsp

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import coast                            # noqa: E402
import marine_radio                     # noqa: E402
import store                            # noqa: E402
from geo import km_apart                # noqa: E402

FOLDER = marine_radio.FOLDER
STATE = os.path.expanduser("~/.config/gridsquare.json")
MODELS = f"{HERE}/models"
RATE = 16000
MINUTES = 12                            # long enough to hear most broadcasts twice
SILENT = 20         # s without any sound data: the receiver hangs
KEEP = 12                               # so many broadcasts stay however old they are; more for as many days as chosen
CHANNELS = {"21B": 161.650, "23B": 161.750, "25B": 161.850, "28B": 162.000, "83B": 161.775}
CHANNELS_WEST = {"WX1": 162.550, "WX2": 162.400, "WX3": 162.475}         # the west coast sends on these too
ALL = {**CHANNELS, **CHANNELS_WEST}
SITES = coast.STEADY                    # known transmitters: (name, channel, latitude, longitude)

def prompt(here=None):
    """Names and words to expect: those of the sea areas around here. No numbers and no half sentences: they turn up in the result as if they were said."""
    def far(z):
        return min((km_apart(*here, *p) for rings in marine_radio.SHAPES[z].values() for ring in rings for p in ring[::8]), default=1e9)
    near = sorted(marine_radio.SHAPES, key=far)[:5] if here else ["Lake Ontario", "Strait of Georgia", "Hecate Strait"]
    names = " ".join(f"{z.replace(' - ', ' ')}{half}." for z, half in zip(near, (", eastern half", ", western half", "", "", "")))
    return (f"Environment Canada marine forecast. {names} Storm warning. Gale warning. Knots. Metres. Veering. Backing. "
            "Diminishing. Subsiding. Flurries. Fog patches.")


# words these broadcasts are made of: a piece with few of them is French, or wasn't understood
COMMON = set("wind winds knots seas metres meters increasing diminishing becoming building subsiding veering backing "
             "north northeast east southeast south southwest west northwest southerly westerly northerly easterly "
             "warning effect gale storm strong forecast marine tonight morning afternoon evening overnight midnight "
             "noon late early near to and the in of then with gusts rain snow fog patches showers flurries half "
             "eastern western visibility freezing spray issued by environment canada at for on from atlantic eastern pacific standard "
             "daylight time january february march april may june july august september october november december".split()
             + marine_radio.DAYS + list(marine_radio.UNITS) + list(marine_radio.TENS)
             + [w for z in marine_radio.ZONES for w in marine_radio.plain(z).split() if len(w) > 3])


def status(where, state, text):
    """Tell the dashboard. where: the broadcast's files, or the folder."""
    folder = where if os.path.isdir(where) else os.path.dirname(where)
    store.write_json(f"{folder}/status.json", {"state": state, "text": text, "ts": time.time()})
    print(text, flush=True)


# ---------------------------------------------------------------- sound
def hiss(x):
    """0..1: how much of the raw sound is above speech. The weaker the station, the more."""
    if len(x) < 1024:
        return 1.0
    p = np.abs(np.fft.rfft(x[:len(x) // 1024 * 1024].reshape(-1, 1024) * np.hanning(1024), axis=1)) ** 2
    p = p.mean(axis=0)
    f = np.fft.rfftfreq(1024, 1 / RATE)
    return float(p[f > 4500].sum() / max(p[f > 200].sum(), 1e-12))


def only_static(x):
    """Is there no station at all? Without one, an FM receiver's output takes all values equally often, which gives
    1.8 here; a voice, however weak, has peaks and pauses (5 and more)."""
    x = x - x.mean() if len(x) else x
    power = (x ** 2).mean() if len(x) else 0
    return power < 1e-9 or (x ** 4).mean() / power ** 2 < 2.4


SPEAKS = 1.5                            # speaking(): from here on it is a voice


def speaking(x):
    """How much a voice stands out of the noise, for sound that a radio has filtered already, where only_static() can't tell: a voice has loud moments and
    pauses (3 and more, the clearer the more), noise and tones stay as they are (about 1.1). 0: silence, such as a closed squelch."""
    if len(x) < RATE or not (x ** 2).mean() > 1e-9:
        return 0.0
    e = loudness(x - x.mean(), width=3)
    lo, hi = np.percentile(e, (10, 90))
    return float(min(hi / max(lo, 1e-9), 1000))


class Voice:
    """Makes the receiver's raw output sound like a voice: marine radio boosts the high tones 6 dB per octave when
    sending, so they are turned down again here, and most of the hiss with them. Keeps going between pieces."""

    def __init__(self, filtered=False):
        """filtered: it comes from a radio that has done all that already."""
        high = dsp.butter(2, 250, "high", fs=RATE, output="sos")
        low = dsp.butter(6, 3300, "low", fs=RATE, output="sos")
        a = np.exp(-2 * np.pi * 300 / RATE)
        self.sos = np.vstack([high, low] + ([] if filtered else [[[1 - a, 0, 0, 1, -a, 0]]]))
        self.state = np.zeros((len(self.sos), 2))

    def __call__(self, x):
        if not len(x):
            return x
        y, self.state = dsp.sosfilt(self.sos, x, zi=self.state)
        return y.astype(np.float32)


def louder(x):
    """The same loudness for every recording."""
    top = np.percentile(np.abs(x), 99) if len(x) else 0
    return np.clip(x * min(0.5 / max(top, 1e-6), 200), -1, 1)


def loudness(x, step=320, width=15):
    """Loudness every 20 ms, smoothed over 0.3 s."""
    e = (x[:len(x) // step * step].reshape(-1, step) ** 2).mean(axis=1)
    return np.sqrt(np.convolve(e, np.ones(width) / width, "same"))


class Splitter:
    """Cuts the sound into pieces of LO to HI seconds, each time at the quietest moment."""
    LO, HI = 7, 13

    def __init__(self):
        self.x, self.start = np.zeros(0, np.float32), 0.0

    def feed(self, x):
        self.x = np.concatenate([self.x, x])
        out = []
        while len(self.x) >= self.HI * RATE:
            e = loudness(self.x[:self.HI * RATE])
            a = self.LO * 50
            out.append(self._cut((a + int(np.argmin(e[a:-10]))) * 320))
        return out

    def rest(self):
        return [self._cut(len(self.x))] if len(self.x) > RATE else []

    def _cut(self, n):
        piece = (self.start, self.start + n / RATE, self.x[:n])
        self.x, self.start = self.x[n:], self.start + n / RATE
        return piece


def write_wav(path, x):
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes((np.clip(x, -1, 1) * 32767).astype("<i2").tobytes())


# ---------------------------------------------------------------- words
def understood(text, seconds):
    """Whether these words can be the whole of that many seconds of an English broadcast."""
    words = re.findall(r"[a-z']+", text.lower())
    if not words:
        return False
    known = sum(w in COMMON for w in words) / len(words)
    return known >= 0.5 and len(re.findall(r"\w+", text)) / seconds >= 1.2


class Writer:
    """Turns pieces of sound into words with Whisper."""

    def __init__(self):
        self.dir = tempfile.TemporaryDirectory(prefix="marine-radio-")
        self.prompt = prompt((store.read_json(STATE, {}) or {}).get("last_me"))

    def run(self, x, model, *extra):
        path = f"{self.dir.name}/piece.wav"
        write_wav(path, np.concatenate([np.zeros(RATE // 5), x, np.zeros(RATE // 3)]))
        r = subprocess.run(["whisper-cli", "-m", f"{MODELS}/ggml-{model}.en-q5_1.bin", "-t", "4", "-np", "-nt",
                            "--prompt", self.prompt, *extra, "-f", path], capture_output=True, text=True, timeout=600)
        return re.sub(r"\[[^\]]*\]|\([^)]*\)", "", " ".join(r.stdout.split())).strip()     # "[BLANK_AUDIO]", "(static)"

    def write(self, x, model="base"):
        """(words, whether that seems to be all that was said). "base" keeps up with the radio; "small" takes about
        three times as long and hears the small words better."""
        text = self.run(x, model)
        return text, understood(text, len(x) / RATE)


def segments(pieces):
    """[(start, end, words)] for marine_radio.parse. What follows a piece that wasn't understood can't be told
    apart from the zone before it, so it has to wait for the next zone name."""
    out = []
    for p in pieces:
        out.append((p["start"], p["end"], p["text"] if p["ok"] else "Not understood here."))
    return out


# ---------------------------------------------------------------- the writer
def recording(raw):
    """Is the recorder still writing this file? (It holds a lock on it, which is gone if it crashed too.)"""
    try:
        fcntl.flock(raw, fcntl.LOCK_SH | fcntl.LOCK_NB)
        fcntl.flock(raw, fcntl.LOCK_UN)
        return False
    except OSError:
        return True


def hole(base, second):
    """Sound was lost at this second of the recording. In a file of its own, for the writer has the other."""
    with open(base + ".holes", "a") as f:
        f.write(f"{second:.2f}\n")


def holes(base):
    try:
        with open(base + ".holes") as f:
            return [float(x) for x in f.read().split()]
    except (OSError, ValueError):
        return []


def digest(info):
    words = " ".join(p["text"] for p in info["pieces"])
    issued = marine_radio.issue_time(words, datetime.fromtimestamp(info["ts"]))
    found = marine_radio.settle(marine_radio.parse(segments(info["pieces"]), issued, marine_radio.near((store.read_json(STATE, {}) or {}).get("last_me")), more=True))
    info["issued"], info["until"] = issued.timestamp(), marine_radio.valid_until(words, issued).timestamp()
    info["reports"] = [marine_radio.pack(r) for r in found]


def write(base):
    """Write down what is said in base.raw, while it is being recorded or afterwards. Goes on where it was if it was
    cut off (by an empty battery, say)."""
    info = store.read_json(base + ".json", {})
    ready = bool(info.get("filtered"))                  # by the radio
    writer, voice, cut = Writer(), Voice(ready), Splitter()
    was = info["pieces"][-1]["end"] if info["pieces"] else 0
    with open(base + ".raw", "rb") as raw:
        raw.seek(round(was * RATE) * 2)
        while True:
            going = recording(raw)                      # (asked before reading, or the last bit could be missed)
            data = raw.read(RATE * 2 * 30)
            if len(data) % 2:
                raw.seek(-1, 1)
                data = data[:-1]
            pieces = cut.feed(voice(pcm(data)))
            if not data and not going:
                pieces = cut.rest()
            for a, b, x in pieces:
                a, b = a + was, b + was
                sound = pcm(os.pread(raw.fileno(), len(x) * 2, round(a * RATE) * 2))        # as it was received
                text, ok = ("", False) if (speaking(sound) < 1.3 if ready else only_static(sound)) else writer.write(louder(x))
                torn = any(a - 0.1 <= h <= b + 0.1 for h in holes(base))        # its words may belong to two sentences
                info["pieces"].append({"start": round(a, 1), "end": round(b, 1), "text": text, "ok": ok and not torn, **({"torn": True} if torn else {})})
                digest(info)
                store.write_json(base + ".json", info, precious=True)
                if not recording(raw):
                    left = (os.path.getsize(base + ".raw") / 2 / RATE - b) / 60
                    status(base, "writing", "Writing down what was said" + (f": {left:.0f} min of it to go" if left >= 1 else ""))
            if not data:
                if not going:
                    break
                time.sleep(1)
        listen_again(base, info, raw, writer)
    keep_sound(base, info)
    info["done"] = True
    store.write_json(base + ".json", info, precious=True)
    n = len({(r["zone"], r["part"]) for r in info["reports"] if r["zone"]})
    status(base, "done", f"Heard the forecast for {n} area{'s' if n != 1 else ''} on {info['channel']}" if n else
           f"No forecast could be made out on {info['channel']}")
    tidy(os.path.dirname(base))


def unclear(report):
    return report["zone"] is None or report["part"] == "?" or any("unclear" in v for k in ("wind", "seas") for _t, v in report[k])


def clearness(info):
    """More is better: what is known of areas with a clear name, less what isn't clear."""
    n = 0
    for r in info["reports"]:
        steps = [v for k in ("wind", "seas") for _t, v in r[k]]
        bad = sum("unclear" in v for v in steps)
        n += -1 if r["zone"] is None or r["part"] == "?" else 1 + len(steps) - 2 * bad
    return n


def listen_again(base, info, raw, writer):
    """Have the slower, better model write down once more what wasn't all clear."""
    todo = [p for p in info["pieces"] if not p["ok"] and p["text"]]
    for r in info["reports"]:
        if unclear(r):              # from a bit earlier: its name may be what wasn't understood
            todo += [p for p in info["pieces"] if p["end"] > r["start"] - 5 and p["start"] < r["end"] and p not in todo]
    todo = sorted((p for p in todo if not p.get("torn")), key=lambda p: p["start"])         # what is missing doesn't come back
    for i, p in enumerate(todo):
        status(base, "writing", f"Listening again to what wasn't clear: {len(todo) - i} parts to go")
        a, before = round(p["start"] * RATE), min(RATE, round(p["start"] * RATE))       # the filter needs a run-up
        x = pcm(os.pread(raw.fileno(), (round(p["end"] * RATE) - a + before) * 2, (a - before) * 2))
        text, ok = writer.write(louder(Voice(info.get("filtered"))(x)[before:]), "small")
        if ok and text != p["text"]:
            old, was = dict(p), clearness(info)
            p.update(text=text, ok=True)
            digest(info)
            if clearness(info) < was:           # it isn't always better
                p.update(old)
                digest(info)
            store.write_json(base + ".json", info, precious=True)


def keep_sound(base, info):
    """A small sound file with a clear voice, instead of the raw one."""
    with open(base + ".raw", "rb") as f:
        data = f.read()
    x = louder(Voice(info.get("filtered"))(pcm(data[:len(data) // 2 * 2])))
    r = subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "s16le", "-ar", str(RATE), "-ac", "1",
                        "-i", "-", "-c:a", "libopus", "-b:a", "24k", base + ".opus"], capture_output=True,
                       input=(x * 32767).astype("<i2").tobytes())
    if r.returncode == 0 and os.path.getsize(base + ".opus"):
        os.unlink(base + ".raw")
        info["sound"] = os.path.basename(base) + ".opus"


def tidy(folder, days=None):
    first = time.strftime("%Y%m%d-%H%M%S", time.localtime(time.time() - (days or store.report_days()) * 86400))
    for old in sorted(glob.glob(f"{folder}/2*.json"))[:-KEEP]:
        if os.path.basename(old) >= first:
            break
        for f in glob.glob(glob.escape(old[:-5]) + ".*"):
            os.unlink(f)


# ---------------------------------------------------------------- radio
def receiver(dev, channel, **how):
    if dev == "malachite":
        return subprocess.Popen(["python3", "-I", f"{HERE}/malachite.py", "sound", str(int(ALL[channel] * 1e6)), "fm",
                                 "--rate", str(RATE)], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, **how)
    return subprocess.Popen(["rx_fm", "-d", f"driver={dev}", "-f", str(int(ALL[channel] * 1e6)), "-M", "fm",
                             "-s", str(RATE), "-"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, **how)


def close(proc):
    proc.terminate()
    try:
        proc.wait(5)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()


def pcm(data):
    return np.frombuffer(data, "<i2").astype(np.float32) / 32768


def best_channel(dev, open_receiver=receiver):
    """The channel that comes in best, or None if all are empty. Takes about 4 s for each."""
    found, heard = {}, 0
    for ch, mhz in ALL.items():
        if ch not in near_channels():
            continue
        status(FOLDER, "searching", f"Looking for the broadcast: {ch} ({mhz:.3f} MHz)")
        p = open_receiver(dev, ch)
        timer = threading.Timer(12, p.kill)         # a receiver that gives nothing
        timer.start()
        data = p.stdout.read(3 * RATE * 2)
        timer.cancel()
        close(p)
        if len(data) >= 2 * RATE * 2:
            heard += 1
            x = pcm(data[RATE:len(data) // 2 * 2])  # without the click at the start
            if not only_static(x):
                found[ch] = hiss(x)
    if not heard:
        raise RuntimeError("the receiver gave no sound")
    return min(found, key=found.get) if found else None


def near_channels():
    """Those of the transmitters in range; all of the usual ones when none is known here."""
    here = (store.read_json(STATE, {}) or {}).get("last_me")
    return {ch for _n, ch, la, lo in SITES if km_apart(*here, la, lo) < 200} or set(CHANNELS) if here else set(CHANNELS)


def nearest_site(channel):
    here = (store.read_json(STATE, {}) or {}).get("last_me")
    near = [(km_apart(*here, la, lo), name) for name, ch, la, lo in SITES if ch == channel] if here else []
    return min(near)[1] if near and min(near)[0] < 150 else None


def begin(channel, site, folder=FOLDER, **more):
    """Start a broadcast: returns (its files without the ending, the open and locked .raw file)."""
    os.makedirs(folder, exist_ok=True)
    base = f"{folder}/{time.strftime('%Y%m%d-%H%M%S')}-{channel}"
    store.write_json(base + ".json", {"channel": channel, "mhz": ALL[channel], "site": site, "ts": time.time(),
                                      "pieces": [], "reports": [], "sound": None, **more}, precious=True)
    raw = open(base + ".raw", "wb")
    fcntl.flock(raw, fcntl.LOCK_EX)
    return base, raw


def writer_command(base):
    """In a unit of its own: it goes on when the receiver is wanted for something else, and can't be started twice."""
    return ["systemd-run", "--user", "--collect", "--quiet", f"--unit=marine-writer-{os.path.basename(base)}",
            "-p", "Nice=5", sys.executable, "-I", os.path.abspath(__file__), "write", base]


def copy_sound(p, raw, end, tell):
    """From the receiver into the file until the time is up, it is stopped, or nothing comes any more."""
    told = 0
    while time.time() < end and select.select([p.stdout], [], [], SILENT)[0]:
        data = p.stdout.read(RATE)
        if not data:
            break                                   # stopped, or the receiver was unplugged
        raw.write(data)
        raw.flush()
        if time.time() - told > 5:
            told = time.time()
            tell()


def listening(base, where, minutes):
    n = len([r for r in (store.read_json(base + ".json", {}) or {}).get("reports", []) if r["zone"]])
    status(base, "listening", f"Listening to {where}: {max(0, minutes):.0f} min to go, {n} area{'s' if n != 1 else ''} so far")


def record(dev, minutes):
    ch = best_channel(dev)
    if not ch:
        status(FOLDER, "nothing", "No marine broadcast could be received here. A higher antenna, or being nearer the "
               "coast, helps.")
        return
    site = nearest_site(ch)
    base, raw = begin(ch, site)
    subprocess.run(writer_command(base), timeout=20)
    where = f"{ch} ({ALL[ch]:.3f} MHz)" + (f", probably {site}" if site else "")
    end = time.time() + minutes * 60

    def tell():
        listening(base, where, (end - time.time()) / 60)
    p = receiver(dev, ch, bufsize=0)                # (unbuffered, or select() doesn't know what is waiting)
    signal.signal(signal.SIGTERM, lambda *_: p.terminate())
    copy_sound(p, raw, end, tell)
    close(p)
    raw.close()
    status(base, "writing", "Writing down what was said")


def main():
    cmd, a = sys.argv[1], sys.argv[2:]
    if cmd == "write":
        write(a[0].removesuffix(".json"))
    elif cmd == "test":
        base, raw = begin("83B", "test", a[1])
        with wave.open(a[0]) as w:
            raw.write(w.readframes(w.getnframes()))
        raw.close()
        write(base)
    elif cmd == "record":
        try:
            record(a[0], float(a[1]) if len(a) > 1 else MINUTES)
        except (OSError, RuntimeError, subprocess.SubprocessError) as e:
            status(FOLDER, "failed", f"Couldn't listen: {e}")


if __name__ == "__main__":
    main()
