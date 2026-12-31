"""The marine forecast with the sound of a connected radio (connectors.py) instead of a receiver of this device. The radio is only tuned and listened to, never
made to send. It goes to the channel that comes in best, stays there until the time is up, and goes back to where it was.

marine_listen.py does the writing, in a program of its own. Its rule stays: nothing is guessed. Where sound was lost on the way, that spot counts as not
understood, or the beginning of one sentence and the end of another would make a wind that nobody forecast."""
import base64
import subprocess
import threading
import time
from fractions import Fraction

import numpy as np
from scipy import signal as dsp

import marine_listen as ml

TUNE_S, SETTLE_S, TRY_S = 5, 1.0, 5         # how long a radio may take to tune, to get quiet after it, and how long each channel is heard
AWAY_HZ = 6000                              # further than this from the channel: somebody tuned it to something else
OF = {"ended": "The radio is gone, so the recording ends here.", "moved": "The radio was tuned to something else, so the recording ends here.",
      "quiet": "No sound comes from the radio any more, so the recording ends here."}


class Resample:
    """Sound at any rate into marine_listen's, piece by piece without a seam."""
    def __init__(self, rate):
        f = Fraction(ml.RATE, int(rate)).limit_denominator(1000)
        self.up, self.down = f.numerator, f.denominator
        self.pad = self.down * (10 * max(self.up, self.down) // (self.up * self.down) + 2)         # what the filter sees on either side
        self.x = np.zeros(self.pad, np.float32)

    def __call__(self, x):
        if self.up == self.down:
            return x
        self.x = np.concatenate([self.x, x])
        n = (len(self.x) - 2 * self.pad) // self.down * self.down
        if n <= 0:
            return np.zeros(0, np.float32)
        y = dsp.resample_poly(self.x[:n + 2 * self.pad], self.up, self.down)
        a = self.pad * self.up // self.down
        self.x = self.x[n:]
        return y[a:a + n * self.up // self.down].astype(np.float32)


class Listener:
    """start() returns at once; what goes on is in status.json, as with a receiver. tune(hz, then) tunes the radio, as Radio.tune does: then(ok, why)."""
    def __init__(self, radio, mode, minutes=ml.MINUTES, folder=ml.FOLDER, channels=None, write=None):
        self.radio, self.mode, self.minutes, self.folder = radio, mode, minutes, folder
        self.channels = channels or [c for c in ml.ALL if c in ml.near_channels()]
        self.write = write or (lambda base: subprocess.run(ml.writer_command(base), timeout=20))
        self.parts, self.came, self.stopped = [], threading.Condition(), False
        self.rate, self.fit, self.channel, self.reached = 0, None, None, None         # reached: the last channel it really went to
        self.thread = threading.Thread(target=self.run, daemon=True)

    def start(self):
        self.was = self.radio.state.get("hz"), self.radio.state.get("mode")
        self.radio.want("marine", ["sound"])
        self.thread.start()

    def over(self):
        return not self.thread.is_alive()

    def stop(self):
        with self.came:
            self.stopped = True
            self.came.notify()

    # ------------------------------------------------------------------ the sound
    def put(self, m):
        """From the thread that reads the radio's program: never waits."""
        rate, data = m.get("rate"), base64.b64decode(m["data"])
        if not isinstance(rate, (int, float)) or not 4000 <= rate <= 192000 or len(data) % 2:
            return
        with self.came:
            self.parts.append((int(rate), m.get("lost", 0) > 0 or self.radio.sending, m.get("flat") is True, data))
            if len(self.parts) > 1200:                  # a disk that stands still
                del self.parts[:600]
                self.parts[0] = (self.parts[0][0], True, *self.parts[0][2:])
            self.came.notify()

    def take(self, wait):
        """(sound at our rate, whether something is missing before it, whether it is unfiltered) or None."""
        with self.came:
            if not self.parts and not self.stopped:
                self.came.wait(wait)
            if not self.parts or self.stopped:
                return None
            rate, hole, flat, data = self.parts.pop(0)
        if rate != self.rate:
            self.rate, self.fit = rate, Resample(rate)
        return self.fit(ml.pcm(data)), hole, flat

    def gone(self):
        """Why it can't go on, or None."""
        r = self.radio
        if self.stopped:
            return "stopped"
        if r.status != "running" or not r.about.get("name") or "sound" not in r.can:
            return "ended"
        hz = r.state.get("hz")
        return "moved" if self.channel and hz and not r.sending and abs(hz - ml.ALL[self.channel] * 1e6) > AWAY_HZ else None

    # ------------------------------------------------------------------ one after another
    def go_to(self, channel):
        said, answer = threading.Event(), []
        self.channel = None                             # on its way
        self.radio.tune(int(round(ml.ALL[channel] * 1e6)), self.mode, lambda ok, why: (answer.append((ok, why)), said.set()))
        said.wait(TUNE_S)
        ok, why = answer[0] if answer else (False, "The radio didn't answer.")
        if ok:
            self.channel = self.reached = channel
        return ok, why

    def hear(self, seconds):
        out, n, end = [], 0, time.monotonic() + seconds + 3
        while n < seconds * ml.RATE and time.monotonic() < end and not self.gone():
            got = self.take(0.5)
            if got:
                out.append(got[0])
                n += len(got[0])
        return np.concatenate(out) if out else np.zeros(0, np.float32)

    def best(self):
        """(the channel where somebody speaks most clearly or None, why not)"""
        found, why, sound = {}, "", False
        for ch in self.channels:
            ml.status(self.folder, "searching", f"Looking for the broadcast: {ch} ({ml.ALL[ch]:.3f} MHz)")
            ok, no = self.go_to(ch)
            if self.stopped or self.radio.status != "running":
                return None, ""
            if not ok:
                why = no
                continue
            with self.came:
                self.parts.clear()                      # still from the channel before
            self.hear(SETTLE_S)
            x = self.hear(TRY_S)
            if len(x) < ml.RATE * TRY_S / 2:
                continue
            sound = True
            clear = ml.speaking(x)
            if clear >= ml.SPEAKS:
                found[ch] = clear
        if found:
            return max(found, key=found.get), ""
        return None, ("No marine broadcast could be received here. A higher antenna, or being nearer the coast, helps." if sound
                      else why or "No sound comes from the radio.")

    def run(self):
        try:
            self.work()
        except Exception as e:                          # the page has to say something, whatever it was
            ml.status(self.folder, "failed", f"Couldn't listen: {e}")
            raise
        finally:
            self.radio.want("marine", [])
            self.back()

    def work(self):
        ch, why = self.best()
        if ch and ch != self.channel:
            ok, why = self.go_to(ch)
            ch = ch if ok else None
        if not ch:
            ml.status(self.folder, "nothing", why or ("Stopped." if self.stopped else "The radio is gone."))
            return
        with self.came:
            self.parts.clear()
        self.hear(SETTLE_S)
        site, first = ml.nearest_site(ch), None
        while first is None and not self.gone():
            first = self.take(0.5)
        if first is None:
            ml.status(self.folder, "nothing", OF.get(self.gone(), "Stopped."))
            return
        base, raw = ml.begin(ch, site, self.folder, filtered=not first[2])
        try:
            self.write(base)
            ended = self.record(base, raw, f"{ch} ({ml.ALL[ch]:.3f} MHz)" + (f", probably {site}" if site else ""), first)
        finally:
            raw.close()
        ml.status(base, "writing", f"{OF[ended]} Writing down what was said" if ended in OF else "Writing down what was said")

    def record(self, base, raw, where, first):
        end, told, last, n, got = time.monotonic() + self.minutes * 60, 0, time.monotonic(), 0, first
        while time.monotonic() < end:
            why = self.gone()
            if why:
                return why
            if got:
                x, hole, _flat = got
                if hole:
                    ml.hole(base, n / ml.RATE)
                raw.write((np.clip(x, -1, 1) * 32767).astype("<i2").tobytes())
                raw.flush()
                n, last = n + len(x), time.monotonic()
            elif self.radio.sending:                    # nothing is heard meanwhile; the first piece after it is marked
                last = time.monotonic()
            elif time.monotonic() - last > ml.SILENT:
                return "quiet"
            if time.monotonic() - told > 5:
                told = time.monotonic()
                ml.listening(base, where, (end - told) / 60)
            got = self.take(0.5)
        return None

    def back(self):
        """To where it was, if it still stands where it was put and nobody is using it."""
        hz, mode = self.was
        if hz and self.reached and self.gone() in (None, "stopped") and not self.radio.sending and self.at():
            self.radio.tune(int(hz), mode or None)

    def at_hz(self):
        """The channel it went to last, in Hz, or None."""
        return ml.ALL[self.reached] * 1e6 if self.reached else None

    def at(self):
        return abs((self.radio.state.get("hz") or 0) - ml.ALL[self.reached] * 1e6) <= AWAY_HZ
