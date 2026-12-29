#!/usr/bin/env python3
"""Malachite (Malahit) DSP receivers on USB. Receive only: the radio has no transmitter.

Over one cable the radio is a sound card and a serial port:
  "Malahit RX"   what the radio itself plays (it does the AM/FM/SSB)
  "Malahit IQ"   the raw signal around the tuned frequency, as wide as its panorama (192 kHz)
  "Malahit CAT"  frequency and mode. Hamlib does this part (its model 2049, "Malachite DSP"): its service rigctld is
                 started when first needed and keeps the connection, so changing the frequency takes 0.3 s. Other programs
                 can use the radio at the same time: "Hamlib NET rigctl", 127.0.0.1:4534.

Built from the manual; not yet tried with a real one. What isn't documented is looked up on the device (rates, sample
format) or can be set (which way round I and Q are).

usage: python3 -I malachite.py find                                what is plugged in, for looking into problems
       python3 -I malachite.py sound HZ MODE [--rate R] [--bw B]   the radio's own sound, 16-bit mono, to stdout
       python3 -I malachite.py demod HZ MODE [--rate R] [--bw B]   the same, but worked out here from the raw signal
       python3 -I malachite.py iq HZ [--secs S] [--out FILE]       the raw signal (cs16)
       python3 -I malachite.py sweep LO_HZ HI_HZ BIN_HZ            spectrum, as rtl_power prints it
"""
import argparse
import glob
import json
import os
import re
import signal as sig
import socket
import subprocess
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import numpy as np  # noqa: E402

NAME = re.compile(r"mala(hit|chit)", re.I)
BANDS = ((10_000, 380_000_000), (404_000_000, 2_000_000_000))       # what the DSP2 receives, from its manual
MODES = ("lsb", "usb", "cw", "fm", "am")            # what can be chosen over the cable; there is none for broadcast FM
MODEL, BAUD = 2049, 19200
SERVICE = 4534              # its own TCP port: rigctld for a transceiver is at 4532 (feeds.Rig)
RATE = 192_000              # the raw signal, unless the device says otherwise
USABLE = 0.78               # of the raw signal's width: the edges are weaker
OFFSET = 24_000             # tune this far beside a signal, to keep it off the middle, where there is a false one
FORMATS = {"S16_LE": 2, "S24_3LE": 3, "S32_LE": 4}
SETTINGS = os.path.expanduser("~/.config/truck-dashboard.json")
RUN = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
STATUS = f"{RUN}/malachite.json"


class Problem(Exception):
    """Something to tell the user, in plain words."""


def mirrored():
    """The setting for a radio that gives I and Q the other way round."""
    try:
        with open(SETTINGS) as f:
            return bool(json.load(f).get("malachite_mirrored"))
    except (OSError, ValueError, AttributeError):
        return False


def note(**what):
    """For the dashboard: what the radio is on, or what went wrong."""
    try:
        with open(STATUS + ".new", "w") as f:
            json.dump({"ts": time.time(), **what}, f)
        os.replace(STATUS + ".new", STATUS)
    except OSError:
        pass


def receives(hz):
    return any(lo <= hz <= hi for lo, hi in BANDS)


# ---------------------------------------------------------------------------- finding it
def _read(path):
    try:
        with open(path, errors="replace") as f:
            return f.read().strip()
    except OSError:
        return ""


def usb_names(d):
    """Everything a USB device calls itself: its own name and those of its parts."""
    return [n for n in [_read(f"{d}/product"), _read(f"{d}/manufacturer")]
            + [_read(p) for p in sorted(glob.glob(f"{d}/*:*/interface"))] if n]


def usb_device(root="/"):
    """The folder in /sys of the receiver, or None."""
    for d in sorted(glob.glob(f"{root}/sys/bus/usb/devices/*")):
        if ":" not in os.path.basename(d) and any(NAME.search(n) for n in usb_names(d)):
            return os.path.realpath(d)
    return None


def parse_stream(text):
    """The Capture part of /proc/asound/cardN/streamM -> {'rate', 'format', 'channels'} of its best setting, or None."""
    part = re.search(r"^Capture:(.*?)(?=^\S|\Z)", text, re.S | re.M)
    best = None
    for alt in re.split(r"Altset \d+", part.group(1))[1:] if part else []:
        fmt = re.search(r"Format:\s*(\S+)", alt)
        ch = re.search(r"Channels:\s*(\d+)", alt)
        rates = re.search(r"Rates:\s*(.+)", alt)
        nums = [int(x) for x in re.findall(r"\d+", rates.group(1))] if rates else []
        if fmt and ch and nums and fmt.group(1) in FORMATS:
            d = {"rate": max(nums), "format": fmt.group(1), "channels": int(ch.group(1))}
            if best is None or (d["rate"], d["channels"]) > (best["rate"], best["channels"]):
                best = d
    return best


def find(root="/"):
    """{'names', 'iq', 'rx', 'port'} of the receiver that is plugged in, or None. iq and rx: {'hw', 'rate', 'format', 'channels'}."""
    if root == "/" and os.environ.get("TD_MALACHITE"):              # tests: a pretend radio
        with open(os.environ["TD_MALACHITE"]) as f:
            return json.load(f)
    dev = usb_device(root)
    if not dev:
        return None
    streams = []
    for card in sorted(glob.glob(f"{root}/sys/class/sound/card*")):
        if not (os.path.realpath(card) + "/").startswith(dev + "/"):
            continue
        n = re.sub(r"\D", "", os.path.basename(card))
        for p in sorted(glob.glob(f"{root}/proc/asound/card{n}/stream*")):
            s = parse_stream(_read(p) + "\n")
            if s:
                streams.append({"hw": f"hw:{n},{re.sub(r'[^0-9]', '', os.path.basename(p))}", **s})
    wide = [s for s in streams if s["channels"] == 2]
    iq = max(wide, key=lambda s: s["rate"]) if wide else None
    rest = [s for s in streams if s is not iq]
    if iq and not rest and iq["rate"] < 96_000:         # a single, narrow one is the sound, not the raw signal
        iq, rest = None, [iq]
    ports = [t for t in sorted(glob.glob(f"{root}/sys/class/tty/tty[AU]*")) if (os.path.realpath(t) + "/").startswith(dev + "/")]
    return {"names": usb_names(dev), "iq": iq, "rx": rest[0] if rest else None,
            "port": f"/dev/{os.path.basename(ports[0])}" if ports else None}


# ---------------------------------------------------------------------------- tuning it
def stop(pid):
    """End a service of ours. One that waits for a radio that is gone doesn't listen to a polite request for long."""
    try:
        for how in (sig.SIGTERM, sig.SIGKILL):
            os.kill(pid, how)
            for _ in range(20):
                try:
                    if os.waitpid(pid, os.WNOHANG)[0]:
                        return
                except ChildProcessError:           # started by the program before this one
                    pass
                os.kill(pid, 0)
                time.sleep(0.05)
    except OSError:                                 # it is gone
        pass


class Cat:
    """The radio's control port, through Hamlib's service."""

    def __init__(self, port):
        if not port:
            raise Problem("The Malachite's control port (CAT) isn't there. Unplug it and plug it in again.")
        self.port = port
        self.lock = threading.Lock()
        self.hz = self.mode = self.f = self.started = self.pid = None      # started: the service, if it was this program that started it
        try:
            plugged = os.stat(port).st_ctime        # changes when the radio is plugged in again
        except OSError as e:
            raise Problem(f"The Malachite's control port can't be opened: {e.strerror}")
        self.about = {"port": port, "plugged": plugged, "at": int(os.environ.get("TD_MALACHITE_SERVICE", SERVICE))}
        if not self.join():
            self.start()
        self.ask("\\set_cache 0")                    # what it is on now, not what Hamlib remembers: the radio has a knob

    def join(self):
        """Use the service that is running, if it is the one for this radio and the radio still answers."""
        try:
            with open(f"{RUN}/malachite-cat-{self.about['at']}.json") as f:
                old = json.load(f)
            with open(f"/proc/{old['pid']}/cmdline") as f:
                ours = f"-m\0{MODEL}\0" in f.read()
        except (OSError, ValueError, KeyError):
            return False
        if not ours:
            return False
        if {k: old.get(k) for k in self.about} == self.about and self.connect() and self.frequency():
            self.pid = old["pid"]
            return True
        stop(old["pid"])
        return False

    def connect(self):
        try:
            self.f = socket.create_connection(("127.0.0.1", self.about["at"]), 4).makefile("rw")
            return True
        except OSError:
            return False

    def start(self):
        # Hamlib would try a silent radio for half a minute; over USB an answer comes at once or not at all
        cmd = ["rigctld", "-m", str(MODEL), "-r", self.port, "-s", str(BAUD), "-C", "timeout=1000,retry=1", "-T", "127.0.0.1", "-t", str(self.about["at"])]
        try:
            p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        except FileNotFoundError:
            raise Problem("Hamlib isn't installed (its program rigctld is missing), so the Malachite can't be tuned.")
        until = time.monotonic() + 6             # it takes 1.7 s with a radio that answers
        while time.monotonic() < until and p.poll() is None:
            if self.connect():
                if not self.frequency():            # the service starts without the radio too
                    break
                self.started, self.pid = p, p.pid
                with open(f"{RUN}/malachite-cat-{self.about['at']}.json", "w") as f:
                    json.dump({"pid": p.pid, **self.about}, f)
                return
            time.sleep(0.05)
        p.kill()
        p.wait()
        raise Problem("The Malachite doesn't answer on its control port. Is it switched on, and is no other program using it?")

    def ask(self, cmd):
        """What Hamlib answers, by name; "RPRT" is 0 if it went well."""
        with self.lock:
            got = {"RPRT": -6}
            try:
                self.f.write(f"+{cmd}\n")
                self.f.flush()
                for line in self.f:
                    if line.startswith("RPRT"):
                        got["RPRT"] = int(line.split()[1])
                        break
                    k, _, v = line.partition(":")
                    got[k.strip()] = v.strip()
            except (OSError, ValueError):
                pass
            return got

    def frequency(self):
        a = self.ask("f")
        return int(float(a["Frequency"])) if a["RPRT"] == 0 and a.get("Frequency") else None

    def tune(self, hz, mode=None, sure=True):
        """sure: look whether the radio took it (0.25 s more)."""
        hz = int(round(hz))
        if not receives(hz):
            raise Problem(f"The Malachite doesn't receive {hz / 1e6:.3f} MHz (it has 10 kHz to 380 MHz and 404 MHz to 2 GHz).")
        if mode and mode != self.mode:
            if self.ask(f"M {mode.upper()} 0")["RPRT"]:
                raise Problem(f"The Malachite didn't change to {mode.upper()}.")
            self.mode = mode
        if hz == self.hz:
            return
        for _ in range(3):
            bad = self.ask(f"F {hz}")["RPRT"]
            now = None if bad else self.frequency() if sure else hz
            if now is not None and abs(now - hz) <= 1000:
                self.hz = hz
                return
        raise Problem("The Malachite stopped answering. Is it still plugged in and switched on?" if now is None else
                      f"The Malachite stayed on {now / 1e6:.4f} MHz instead of {hz / 1e6:.4f} MHz.")

    def close(self):
        """The service stays, for the next one. Not when the radio was unplugged: with some radios Hamlib then runs at full load for good."""
        try:
            self.f.close()
        except OSError:             # it is gone, with something still unsaid
            pass
        if self.pid and not os.path.exists(self.port):
            stop(self.pid)


# ---------------------------------------------------------------------------- hearing it
def to_floats(data, fmt):
    """Bytes of a sound card -> numbers from -1 to 1."""
    if fmt == "S16_LE":
        return np.frombuffer(data, "<i2").astype(np.float32) / 32768
    if fmt == "S32_LE":
        return (np.frombuffer(data, "<i4") / 2147483648).astype(np.float32)
    b = np.frombuffer(data, np.uint8).reshape(-1, 3).astype(np.int32)
    return ((((b[:, 0] << 8) | (b[:, 1] << 16) | (b[:, 2] << 24)) / 2147483648)).astype(np.float32)


class Capture:
    """One of the radio's sound inputs, through arecord (straight from the device: nothing resamples it)."""

    def __init__(self, stream, what):
        if not stream:
            raise Problem(f"The Malachite's {what} isn't there. Unplug it and plug it in again.")
        self.rate, self.fmt, self.ch = stream["rate"], stream["format"], stream["channels"]
        self.size = FORMATS[self.fmt] * self.ch
        self.p = subprocess.Popen(["arecord", "-q", "-D", stream["hw"], "-t", "raw", "-f", self.fmt, "-r", str(self.rate),
                                   "-c", str(self.ch), "--buffer-time=500000"], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.what = what

    def read(self, n):
        """n samples: floats, one column for each channel."""
        data = self.p.stdout.read(n * self.size)
        if len(data) < n * self.size:
            why = (self.p.stderr.read() or b"").decode("utf-8", "replace").strip().splitlines()
            raise Problem(f"The Malachite's {self.what} stopped" + (f": {why[-1][:120]}" if why else ". Is it still plugged in?"))
        return to_floats(data, self.fmt).reshape(-1, self.ch)

    def skip(self, secs):
        self.read(max(1, int(self.rate * secs)))

    def close(self):
        self.p.terminate()
        try:
            self.p.wait(2)
        except subprocess.TimeoutExpired:
            self.p.kill()


class Source:
    """The raw signal for the scanner, the spectrum and the decoders; tune/read/clock/close like the other receivers."""
    BUFFERED = 0.1          # s of sound that may still be from before a change

    def __init__(self, swap=False, found=None):
        found = found or find()
        if not found:
            raise Problem("No Malachite is plugged in.")
        self.cat = Cat(found["port"])
        try:
            self.cap = Capture(found["iq"], "raw signal (IQ)")
        except Problem:
            self.cat.close()
            raise
        self.rate = float(self.cap.rate)
        self.swap = swap
        self.center = None

    def clock(self):
        return time.time()

    def tune(self, hz):
        if hz == self.center:
            return
        t = time.monotonic()
        self.cat.tune(hz, sure=self.center is None)     # a spectrum changes frequency all the time: only the first is checked
        self.center = hz
        self.cap.skip(time.monotonic() - t + self.BUFFERED)

    def read(self, n):
        x = self.cap.read(n)
        return (x[:, 1] + 1j * x[:, 0] if self.swap else x[:, 0] + 1j * x[:, 1]).astype(np.complex64)

    def close(self):
        self.cap.close()
        self.cat.close()


# ---------------------------------------------------------------------------- the commands
def _out(x):
    sys.stdout.buffer.write((np.clip(x, -1, 1) * 32767).astype("<i2").tobytes())
    sys.stdout.buffer.flush()


def _watch(cat):
    """The knob on the radio still works: what it is on goes into a small file, for the dashboard."""
    last = None
    while True:
        time.sleep(1.5)
        try:
            hz = cat.frequency()
        except Exception:           # unplugged: the sound ends too, and says so
            return
        if hz and hz != last:
            last = hz
            note(hz=hz)


def cmd_sound(hz, mode, rate):
    from scipy import signal
    found = find()
    if not found:
        raise Problem("No Malachite is plugged in.")
    cat = Cat(found["port"])
    cat.tune(hz, mode)
    cap = Capture(found["rx"], "sound (RX)")
    threading.Thread(target=_watch, args=(cat,), daemon=True).start()
    g = np.gcd(int(rate), cap.rate)
    up, down = int(rate) // g, cap.rate // g
    block = max(down, int(cap.rate * 0.04) // down * down)
    if up == down:
        while True:
            _out(cap.read(block).mean(axis=1))
    # whole blocks with the end of the one before in front, so there is no click where they meet
    taps = signal.firwin(20 * max(up, down) + 1, 0.9 / max(up, down)).astype(np.float32) * up
    keep = -(-len(taps) // up // down) * down
    old = np.zeros(keep, np.float32)
    while True:
        x = np.concatenate([old, cap.read(block).mean(axis=1)])
        old = x[-keep:]
        _out(signal.upfirdn(taps, x, up, down)[keep * up // down:len(x) * up // down])


def cmd_demod(hz, mode, rate, bw, swap):
    import sdr_dsp
    src = Source(swap)
    off = 0 if mode == "wbfm" else -OFFSET              # broadcast FM fills the whole width
    src.tune(hz - off)
    dem = sdr_dsp.Demod(src.rate, off, mode, bw, rate)
    while True:
        _out(dem.process(src.read(int(src.rate * 0.05))))


def cmd_iq(hz, secs, path, swap):
    src = Source(swap)
    src.tune(hz)
    left = int(src.rate * secs) if secs else None
    out = open(path, "wb") if path else sys.stdout.buffer
    try:
        while left is None or left > 0:
            n = int(src.rate * 0.05) if left is None else min(left, int(src.rate * 0.05))
            x = src.read(n)
            out.write((np.clip(np.column_stack([x.real, x.imag]), -1, 1) * 32767).astype("<i2").tobytes())
            left = None if left is None else left - n
    finally:
        out.flush()
        src.close()


def sweep_plan(lo, hi, rate):
    """The frequencies to stop at to see lo..hi, and how much of each stop is used. The false signal in the middle of
    one stop is covered by its neighbours only if they overlap, so it is left out instead."""
    use = rate * USABLE
    n = max(1, int(np.ceil((hi - lo) / use)))
    step = (hi - lo) / n
    return [lo + step * (i + 0.5) for i in range(n)], step


def cmd_sweep(lo, hi, bin_hz, swap):
    import sdr_dsp
    src = Source(swap)
    stops, width = sweep_plan(lo, hi, src.rate)
    nfft = int(2 ** np.ceil(np.log2(src.rate / min(bin_hz, src.rate / 64))))
    f = (np.arange(nfft) - nfft // 2) * src.rate / nfft
    use = np.abs(f) <= width / 2
    while True:
        for c in stops:
            src.tune(c)
            db = np.asarray(sdr_dsp.psd_db(src.read(int(src.rate * 0.08)), nfft))
            mid = nfft // 2
            db[mid - 1:mid + 2] = np.median(np.r_[db[mid - 6:mid - 1], db[mid + 2:mid + 7]])
            v = db[use]
            print(time.strftime("%Y-%m-%d, %H:%M:%S"), f"{c + f[use][0]:.0f}", f"{c + f[use][-1]:.0f}", f"{src.rate / nfft:.3f}", 1,
                  ", ".join(f"{x:.1f}" for x in v), sep=", ", flush=True)


def main():
    sig.signal(sig.SIGTERM, lambda *_: sys.exit(0))
    sig.signal(sig.SIGPIPE, sig.SIG_DFL)
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("find")
    for name in ("sound", "demod"):
        p = sub.add_parser(name)
        p.add_argument("hz", type=float)
        p.add_argument("mode", choices=[*MODES, "wbfm"])
        p.add_argument("--rate", type=int, default=24000)
        p.add_argument("--bw", type=float)
        p.add_argument("--swap", action="store_true")
    p = sub.add_parser("iq")
    p.add_argument("hz", type=float)
    p.add_argument("--secs", type=float)
    p.add_argument("--out")
    p.add_argument("--swap", action="store_true")
    p = sub.add_parser("sweep")
    for x in ("lo", "hi", "bin"):
        p.add_argument(x, type=float)
    p.add_argument("--swap", action="store_true")
    a = ap.parse_args()
    swap = getattr(a, "swap", False) or mirrored()
    try:
        if a.cmd == "find":
            print(json.dumps(find(), indent=1))
        elif a.cmd == "sound" and a.mode in MODES:
            cmd_sound(a.hz, a.mode, a.rate)
        elif a.cmd in ("sound", "demod"):
            cmd_demod(a.hz, "usb" if a.mode == "cw" else a.mode, a.rate, a.bw, swap)
        elif a.cmd == "iq":
            cmd_iq(a.hz, a.secs, a.out, swap)
        else:
            cmd_sweep(a.lo, a.hi, a.bin, swap)
    except Problem as e:
        print("malachite:", e, file=sys.stderr)
        note(problem=str(e))
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
