#!/usr/bin/env python3
"""The Malachite as a radio connector (the design is in the project's radio-connector folder): malachite.py does the work with the radio, this
program only translates. Receive only: the radio has no transmitter, so opening its cable is harmless.

Made from the manual and tried with a pretend radio only. Its spectrum isn't calibrated: the levels are right among each other, not in dBm."""
import base64
import json
import os
import queue
import sys
import threading
import time

APP = os.path.dirname(os.path.dirname(os.path.dirname(os.path.realpath(__file__))))
sys.path.insert(0, APP)
import numpy as np  # noqa: E402

import malachite  # noqa: E402
import sdr_dsp  # noqa: E402

LONGEST = 65536                     # bytes in a line, both ways
STREAMS = ("spectrum", "sound", "iq")
SOUND, LOW, STEP, FULL = 24000, -140.0, 0.5, -30.0     # Hz; dBm of byte 0 and of one more; what the loudest signal is taken for
WORDS = {"NFM": "FM", "WFM": "FM", "CWR": "CW"}         # Hamlib's names for what this radio calls otherwise
now = time.monotonic
inbox, outbox = queue.Queue(), queue.Queue()


def tell(**m):
    """A slow Dashboard loses some of the streams and never holds us up; `n` shows it the gap."""
    if m["type"] not in STREAMS or outbox.qsize() < 40:
        outbox.put(m)


def write():
    while True:
        print(json.dumps(outbox.get()), flush=True)


def read():
    f = sys.stdin.buffer
    while line := f.readline(LONGEST + 1):
        if len(line) > LONGEST:
            while line and not line.endswith(b"\n"):
                line = f.readline(LONGEST)
            continue
        try:
            m = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if isinstance(m, dict):
            inbox.put(m)
    inbox.put(None)


def number(x, low, high, other):
    return min(high, max(low, x)) if isinstance(x, (int, float)) and not isinstance(x, bool) and x == x else other


class Stream(threading.Thread):
    """One of the radio's two sound inputs, open only while somebody wants what it gives."""
    def __init__(self, radio, which, what):
        super().__init__(daemon=True)
        self.radio, self.which, self.what, self.over = radio, which, what, threading.Event()
        self.cap = None
        self.start()

    def run(self):
        while not self.over.is_set():
            try:
                self.cap = malachite.Capture(self.radio.found[self.which], self.what)
                self.work()
            except malachite.Problem as e:
                if not self.over.is_set():
                    busy = "busy" in str(e).lower()
                    self.radio.trouble(self.which, "Another part of the dashboard, or another program, is listening with the Malachite." if busy else str(e))
            finally:
                if self.cap:
                    self.cap.close()
            self.over.wait(2)

    def end(self):
        self.over.set()
        if self.cap:
            self.cap.p.terminate()


class Heard(Stream):
    """What the radio itself plays."""
    def work(self):
        from scipy import signal
        rate, n, old = self.cap.rate, 0, None
        g = int(np.gcd(SOUND, rate))
        up, down = SOUND // g, rate // g
        block = max(down, rate // 10 // down * down)
        taps = signal.firwin(20 * max(up, down) + 1, 0.9 / max(up, down)).astype(np.float32) * up
        keep = -(-len(taps) // up // down) * down
        old = np.zeros(keep, np.float32)
        while not self.over.is_set():
            at = time.time()
            x = np.concatenate([old, self.cap.read(block).mean(axis=1)])
            old = x[-keep:]
            y = signal.upfirdn(taps, x, up, down)[keep * up // down:len(x) * up // down]
            self.radio.fine(self.which)
            tell(type="sound", n=n, at=at, rate=SOUND, flat=False, data=base64.b64encode((np.clip(y, -1, 1) * 32767).astype("<i2").tobytes()).decode())
            n += 1


class Raw(Stream):
    """The raw signal: the picture of the spectrum, and the signal itself for who wants it."""
    def work(self):
        rate, wishes = self.cap.rate, self.radio.wishes
        n, m, rows, due = 0, 0, [], 0.0
        block = 8192                                    # 32 kB, in a line of 44 kB
        while not self.over.is_set():
            at, hz = time.time(), self.radio.hz
            c = self.cap.read(block)
            self.radio.fine(self.which)
            x = (c[:, 1] + 1j * c[:, 0] if self.radio.swap else c[:, 0] + 1j * c[:, 1]).astype(np.complex64)
            if "iq" in wishes:
                tell(type="iq", n=m, at=at, hz=hz, rate=rate, data=base64.b64encode((np.clip(np.column_stack([x.real, x.imag]), -1, 1) * 32767).astype("<i2").tobytes()).decode())
                m += 1
            w = wishes.get("spectrum")
            if w is None or self.radio.moving:          # what was sampled while it moved belongs nowhere
                rows = []
                continue
            rows.append(x)
            if now() < due:
                rows = rows[-8:]
                continue
            due = max(now(), due + 1 / w["per_second"]) if due else now()
            nfft = 256
            while nfft < w["points"] and nfft < 4096:
                nfft *= 2
            db = np.asarray(sdr_dsp.psd_db(np.concatenate(rows), nfft)) - 20 * np.log10(nfft / 2) + FULL
            rows, mid = [], nfft // 2
            db[mid - 1:mid + 2] = np.median(np.r_[db[mid - 6:mid - 1], db[mid + 2:mid + 7]])     # a false signal of the receiver itself
            tell(type="spectrum", n=n, at=at, hz=hz, span=rate, low=LOW, step=STEP,
                 points=base64.b64encode(np.clip((db - LOW) / STEP, 0, 255).astype(np.uint8).tobytes()).decode())
            n += 1


class Malachite:
    def __init__(self):
        self.met, self.swap, self.found, self.cat, self.why = False, False, None, None, None
        self.hz, self.mode, self.moved_by, self.moving = None, None, None, False
        self.wishes, self.streams, self.bad = {}, {}, {}
        self.lock = threading.RLock()                   # one at a time asks the radio

    # ------------------------------------------------------------------ the radio, looked after by a thread of its own: opening it can take seconds
    def care(self):
        while True:
            try:
                with self.lock:
                    if self.cat is None:
                        self.open()
                    else:
                        self.look()
            except malachite.Problem as e:
                self.lost(str(e))
            except Exception as e:                      # this thread must not end: nobody would look for the radio any more
                print(f"{type(e).__name__}: {e}", file=sys.stderr, flush=True)
                self.lost("The Malachite stopped answering. Is it still plugged in and switched on?")
            time.sleep(0.5 if self.cat else 2)

    def open(self):
        found = malachite.find()
        if not found:
            raise malachite.Problem("No Malachite is plugged in, or it isn't switched on.")
        cat = malachite.Cat(found["port"])
        hz = cat.frequency()
        if hz is None:
            cat.close()
            raise malachite.Problem("The Malachite doesn't answer on its control port.")
        self.found, self.cat, self.hz, self.mode, self.why = found, cat, hz, self.mode_now(cat), None
        can = ["tune", *(["spectrum", "iq"] if found["iq"] else []), *(["sound"] if found["rx"] else [])]
        if found["iq"] and found["iq"]["rate"] > 200_000:
            can.remove("iq")
        tell(type="radio", name="Malachite", maker="Malahiteam", modes=[m.upper() for m in malachite.MODES], hears=[list(b) for b in malachite.BANDS], sends=[], can=can, controls=[])
        self.state()
        self.serve()

    @staticmethod
    def mode_now(cat):
        m = (cat.ask("m").get("Mode") or "").upper()
        m = WORDS.get(m, m)
        return m if m.lower() in malachite.MODES else None

    def look(self):
        """The knob on the radio still works."""
        hz = self.cat.frequency()
        if hz is None and (hz := self.cat.frequency()) is None:
            raise malachite.Problem("The Malachite stopped answering. Is it still plugged in and switched on?")
        mode = self.mode_now(self.cat) or self.mode
        if (hz, mode) != (self.hz, self.mode):
            self.hz, self.mode, self.moved_by = hz, mode, "radio"
            self.cat.hz, self.cat.mode = hz, (mode or "").lower() or None
            self.state()

    def lost(self, why):
        with self.lock:
            if self.cat:
                self.cat.close()
            self.cat = None
            self.serve()
            if why != self.why:
                self.why = why
                tell(type="radio", name=None, why=why)

    def state(self):
        tell(type="state", at=time.time(), hz=self.hz or 0, mode=self.mode or "", sending=False, controls={}, **({"moved_by": self.moved_by} if self.moved_by else {}))

    def trouble(self, which, why):
        if self.bad.get(which) != why:                  # once, not every two seconds
            self.bad[which] = why
            tell(type="note", text=why)

    def fine(self, which):
        self.bad.pop(which, None)

    def serve(self):
        """Opens and closes the two inputs, by what is wanted."""
        for which, kind, what, words in (("rx", Heard, "sound (RX)", {"sound"}), ("iq", Raw, "raw signal (IQ)", {"spectrum", "iq"})):
            need = bool(self.cat and self.found[which] and words & set(self.wishes))
            if need and which not in self.streams:
                self.streams[which] = kind(self, which, what)
            elif not need and which in self.streams:
                self.streams.pop(which).end()

    # ------------------------------------------------------------------ one function for each message: None when it is done, or why not
    def do_hello(self, m):
        if m.get("speaks") != 1:
            return "This connector speaks version 1 only."
        s = m.get("settings")
        self.swap = isinstance(s, dict) and s.get("mirrored") is True
        if not self.met:
            self.met = True
            threading.Thread(target=self.care, daemon=True).start()

    def do_tune(self, m):
        hz, mode = m["hz"], m.get("mode")
        if not isinstance(hz, (int, float)) or isinstance(hz, bool) or not 0 < hz < 1e11:
            return "That is no frequency."
        if not malachite.receives(hz):
            return f"The Malachite doesn't receive {hz / 1e6:.3f} MHz. It has 10 kHz to 380 MHz and 404 MHz to 2 GHz."
        if mode is not None and str(mode).lower() not in malachite.MODES:
            return f"The Malachite can't be set to {str(mode)[:12]} over the cable."
        with self.lock:
            if not self.cat:
                return self.why or "The Malachite isn't ready yet."
            before, self.moving = self.mode, True
            try:
                self.cat.tune(hz, mode and mode.lower())
                self.hz, self.mode, self.moved_by = int(round(hz)), (mode or self.mode or "").upper() or None, "dashboard"
            except malachite.Problem as e:
                if before and self.cat.mode != before.lower():      # all of it or nothing
                    self.cat.ask(f"M {before} 0")
                    self.cat.mode = before.lower()
                self.cat.hz = None
                return str(e)
            finally:
                self.moving = False
        self.state()

    def do_want(self, m):
        w = {}
        for s in m["list"]:
            s = {"stream": s} if isinstance(s, str) else s
            if s["stream"] == "sound" and s.get("flat"):
                return "The Malachite gives only its own sound, not the plain one from the FM detector."
            if s["stream"] in STREAMS:
                w[s["stream"]] = {"points": number(s.get("points"), 64, 4096, 940), "per_second": number(s.get("per_second"), 0.2, 20, 10)}
        with self.lock:
            anew = "spectrum" in w and "spectrum" not in self.wishes or "iq" in w and "iq" not in self.wishes
            self.wishes = w
            if anew and "iq" in self.streams:           # n begins at 0 again
                self.streams.pop("iq").end()
            self.serve()

    def do_send(self, m):
        return "The Malachite is a receiver: it has no transmitter." if m.get("on") is True else None

    def do_stop(self, m):
        self.state()

    def do_set(self, m):
        return "The Malachite has no such control over the cable."

    def do_position(self, m):
        return "The Malachite has no use for a position."

    def do_time(self, m):
        return "The Malachite's clock can't be set over the cable."

    def do_ping(self, m):
        return None

    def take(self, m):
        kind, i = m.get("type"), m.get("id")
        do = getattr(self, f"do_{kind}", None) if isinstance(kind, str) else None
        try:
            if not do:
                why = "The Malachite doesn't know that message."
            elif not self.met and kind not in ("hello", "stop"):
                why = "Dashboard must say hello first."
            else:
                why = do(m)
        except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
            why = "Something is missing or wrong in that message."
        if isinstance(i, int) and not isinstance(i, bool):
            tell(type="refused", id=i, why=why) if why else tell(type="done", id=i)

    def run(self):
        for work in (read, write):
            threading.Thread(target=work, daemon=True).start()
        while (m := inbox.get()) is not None and m.get("type") != "bye":
            self.take(m)
        for s in list(self.streams.values()):
            s.end()
        if self.cat and self.cat.started:               # Hamlib's service, if it was started here: the receiver pages start their own
            self.cat.started.kill()
        time.sleep(0.2)
        os._exit(0)


if __name__ == "__main__":
    Malachite().run()
