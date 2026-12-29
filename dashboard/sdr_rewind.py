"""The last ten minutes of what the receiver played, to hear again. Listening (sdr_audio.py) and the scanner (sdr_scan.py) send
their sound through a Player; the dashboard's keys reach it through CTL (rewind_ui.py).

New sound keeps coming in while something older is played, so nothing is missed: "Live" jumps back to now. While the
squelch is closed no sound comes; those pauses aren't kept, so ten minutes of a quiet channel can go back hours.
Another channel means another program: what was heard is handed on in KEPT, which lies in memory and is gone after a restart."""
import json
import os
import sys
import threading
import time

import numpy as np

import sdr_dsp

KEEP_S = 600
CTL = f"{sdr_dsp.RUN}/sdr-rewind.json"
STATUS = f"{sdr_dsp.RUN}/sdr-rewind-status.json"
KEPT = f"{sdr_dsp.RUN}/sdr-heard.npz"


class Rewind:
    def __init__(self, rate, keep_s=KEEP_S, clock=time.time):
        self.rate, self.clock = rate, clock
        self.ring = np.zeros(int(rate * keep_s), dtype=np.int16)
        self.total = 0                  # samples ever put in
        self.at = None                  # the next sample to play, counted the same way; None: live
        self.paused = False
        self.marks = []                 # (sample, time it was heard, which channel): one at every pause
        self.due = 0.0                  # when the next piece has to be played
        self.last = 0.0

    def oldest(self):
        return max(0, self.total - len(self.ring))

    def put(self, pcm, label=""):
        """New sound."""
        now = self.clock()
        if not self.marks or now - self.last > 0.6 or self.marks[-1][2] != label:
            self.marks.append((self.total, now, label))
            if len(self.marks) > 500:
                self.marks = [m for i, m in enumerate(self.marks) if i + 1 == len(self.marks) or self.marks[i + 1][0] > self.oldest()][-5000:]
        self.last = now
        pcm = pcm[-len(self.ring):]
        i = self.total % len(self.ring)
        first = min(len(pcm), len(self.ring) - i)
        self.ring[i:i + first] = pcm[:first]
        self.ring[:len(pcm) - first] = pcm[first:]
        self.total += len(pcm)
        if self.at is not None and self.at < self.oldest():         # paused for so long that it was written over
            self.at = self.oldest()

    def back(self, seconds):
        """That much further back than what is heard now (negative: forward, up to live)."""
        here = self.total if self.at is None else self.at
        want = here - int(seconds * self.rate)
        if want >= self.total:
            self.live()
            return
        if self.at is None:
            self.due = self.clock()
        self.at, self.paused = max(self.oldest(), want), False
        if self.at >= self.total:
            self.live()

    def to(self, seconds):
        """That far behind live."""
        self.back(seconds - (0 if self.at is None else (self.total - self.at) / self.rate))

    def live(self):
        self.at, self.paused = None, False

    def pause(self):
        """Stop here, or go on from here."""
        if self.at is None:
            self.at, self.paused = self.total, True
        else:
            self.paused = not self.paused
        self.due = self.clock()

    def piece(self, a, n):
        """n samples from a on."""
        i = a % len(self.ring)
        out = self.ring[i:i + n]
        return out if len(out) == n else np.concatenate([out, self.ring[:n - len(out)]])

    def play(self):
        """The older sound that is due now (may be empty), at the speed it came in."""
        if self.at is None or self.paused:
            self.due = self.clock()
            return self.ring[:0]
        now = self.clock()
        if now - self.due > 0.5:                # the computer was busy, or asleep: don't pour it all out at once
            self.due = now - 0.1
        n = min(int((now + 0.06 - self.due) * self.rate), self.total - self.at)
        if n <= 0:
            if self.at >= self.total and now - self.last > 0.2:         # heard everything, and nothing new comes
                self.live()
            return self.ring[:0]
        out = self.piece(self.at, n).copy()
        self.at += n
        self.due += n / self.rate
        return out

    def mark(self):
        """(time at which what is heard now came in, its channel)"""
        at = self.total if self.at is None else self.at
        for sample, t, label in reversed(self.marks):
            if sample <= at:
                return t + (at - sample) / self.rate, label
        return self.clock(), ""

    def when(self):
        return self.mark()[0]

    def last_seconds(self, seconds):
        """The newest sound as one piece, to save it."""
        n = min(self.total - self.oldest(), int(seconds * self.rate))
        return self.piece(self.total - n, n)

    def state(self):
        """Everything, to hand it on."""
        kept = self.total - self.oldest()
        first = max((i for i, m in enumerate(self.marks) if m[0] <= self.oldest()), default=0)
        return {"rate": self.rate, "pcm": self.piece(self.oldest(), kept), "marks": json.dumps([[max(0, s - self.oldest()), t if s >= self.oldest() else t + (self.oldest() - s) / self.rate, label]
                                                                                             for s, t, label in self.marks[first:]])}

    def take_over(self, rate, pcm, marks):
        """What an earlier program had heard, before anything new came."""
        if int(rate) != self.rate or self.total:
            return
        pcm = pcm[-len(self.ring):]
        self.ring[:len(pcm)] = pcm
        self.total, self.marks = len(pcm), [tuple(m) for m in json.loads(str(marks))]

    def status(self):
        when, label = self.mark()
        return {"kept_s": round((self.total - self.oldest()) / self.rate, 1), "behind_s": 0 if self.at is None else round((self.total - self.at) / self.rate, 1),
                "back": self.at is not None, "paused": self.paused, "heard_at": round(when, 1) if self.at is not None else None, "heard": label if self.at is not None else ""}


def obey(rewind, ask, save):
    """One command of the dashboard: {"n": 7, "do": "back", "s": 15}. save(path, pcm) writes a recording."""
    do = ask.get("do")
    if do == "back":
        rewind.back(float(ask.get("s", 15)))
    elif do == "to":
        rewind.to(float(ask["s"]))
    elif do == "live":
        rewind.live()
    elif do == "pause":
        rewind.pause()
    elif do == "keep":
        save(ask["path"], rewind.last_seconds(float(ask.get("s", 300))))


class Player:
    """Between the receiver and the loudspeaker: passes the sound on, or plays older sound while the new one is only kept."""

    def __init__(self, rate, out, ctl=CTL, status=STATUS, kept=KEPT, keep_s=KEEP_S):
        """out(pcm): plays a piece of sound."""
        self.rewind, self.out, self.rate = Rewind(rate, keep_s), out, rate
        self.ctl, self.status, self.kept = sdr_dsp.CtlFile(ctl), status, kept
        self.ctl.poll()
        self.done = self.ctl.data.get("n")              # a command from before isn't for us
        fresh = self.ctl.mtime and time.time() - self.ctl.mtime / 1e9 < 10
        self.lock = threading.Lock()
        self.closed = threading.Event()
        self.broken = False                             # the loudspeaker is gone
        try:
            with np.load(kept) as d:
                self.rewind.take_over(d["rate"], d["pcm"], d["marks"])
                if fresh:                               # given while we were starting: the one before us hasn't done it
                    self.done = int(d["n"])
        except (OSError, ValueError, KeyError, EOFError):
            pass
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def put(self, pcm, label=""):
        with self.lock:
            self.rewind.put(pcm, label)
            live = self.rewind.at is None
        if self.broken:
            raise BrokenPipeError
        if live:
            self.out(pcm)

    def _save(self, path, pcm):
        w = sdr_dsp.WavWriter(path, self.rate)
        w.write(pcm)
        w.close()

    def _run(self):
        said = 0.0
        while not self.closed.is_set():
            pcm = None
            with self.lock:
                self.ctl.poll()
                ask = self.ctl.data
                new = ask.get("n") != self.done
                if new:
                    self.done = ask.get("n")
                    try:
                        obey(self.rewind, ask, self._save)
                    except (OSError, ValueError, KeyError, TypeError) as e:
                        print("rewind:", e, file=sys.stderr)
                if self.rewind.at is not None:
                    pcm = self.rewind.play()
                now = time.time()
                tell = {"ts": now, **self.rewind.status()} if new or now - said > 0.4 else None
            if pcm is not None and len(pcm):
                try:
                    self.out(pcm)
                except OSError:
                    self.broken = True
                    return
            if tell:
                said = now
                sdr_dsp.write_json(self.status, tell)
            self.closed.wait(0.02 if pcm is not None else 0.08)

    def close(self):
        """Hand on what was heard."""
        self.closed.set()
        self.thread.join(1)
        try:
            tmp = f"{self.kept}.{os.getpid()}.npz"
            np.savez(tmp, n=self.done or 0, **self.rewind.state())
            os.replace(tmp, self.kept)
        except OSError:
            pass
