"""Radio connectors: small programs, each for one kind of radio, that talk with the dashboard over their standard input and output,
one JSON message a line. This is the dashboard's side of "Radio connectors for Dashboard", draft 2: it finds them, asks once, starts, watches, restarts and ends them,
and it carries the held button and Stop. No screen in here.

Nothing but a finger starts a sending: hold() is called by a key that is touched, still() by the timer of the main loop while the finger stays.
It ends by itself when any part in between stands still. Every waiting time is of a clock that stands still during suspend (time.monotonic)."""
import collections
import contextlib
import glob
import hashlib
import itertools
import json
import math
import os
import subprocess
import threading
import time

from apart import apart

FOLDERS = [os.path.expanduser("~/.local/share/radio-connectors"), "/usr/share/radio-connectors",
           os.path.join(os.path.dirname(os.path.abspath(__file__)), "own-connectors")]      # your own copy wins; the last ones come with the dashboard
OWN = FOLDERS[-1]
KEEP = os.path.expanduser("~/.local/share/radio-keep")            # a folder for each program, where it may keep things
SPEAKS = (1,)
LONGEST = 65536                                 # bytes in a line, both ways
STREAMS = ("meter", "spectrum", "sound", "iq", "supply", "position", "time", "heard")
AGAIN = (1, 2, 5, 10, 30)                       # seconds until a connector that ended is started again
CRASHES, WITHIN = 5, 600                        # so many in so many seconds, and it is left alone
BUSY = 30                                       # so long it counts as busy after it last said so: one that hangs holds up nobody
REPEAT_MS = 250                                 # the held key says so often that the finger is still there
now = time.monotonic


def words(x, most=200):
    """A text from a connector, or ""."""
    return " ".join(x.split())[:most] if isinstance(x, str) else ""


def number(x, low=-math.inf, high=math.inf):
    return x if isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) and low <= x <= high else None


def ranges(x):
    """[(lowest, highest)] in Hz."""
    return [(r[0], r[1]) for r in x if isinstance(r, list) and len(r) == 2 and None not in (number(r[0], 0), number(r[1], 0)) and r[0] < r[1]][:200] if isinstance(x, list) else []


class Found:
    """A folder with a connector.json. wrong: why it can't be used, or ""."""
    def __init__(self, folder):
        self.folder, self.key, self.wrong = folder, os.path.basename(folder), ""
        self.name, self.about, self.run, self.speaks, self.settings, self.page, self.internet, self.licence = self.key, "", [], [], [], None, [], ""
        self.listen = []                        # the words that make it unable to send, if it has any
        self.ours = os.path.dirname(folder) == OWN
        try:
            with open(f"{folder}/connector.json", encoding="utf8") as f:
                c = json.loads(f.read(LONGEST))
            self.name, self.about, self.licence = words(c.get("name"), 60) or self.key, words(c.get("about")), words(c.get("licence"), 60)
            self.run = [x for x in c["run"] if isinstance(x, str)]
            self.listen = [x for x in c.get("listen", []) if isinstance(x, str)]
            self.speaks = [x for x in c.get("speaks", []) if isinstance(x, int)]
            self.settings = [s for s in c.get("settings", []) if isinstance(s, dict) and isinstance(s.get("id"), str)][:30]
            self.internet = [words(x) for x in c.get("internet", []) if words(x)][:30]
            p = c.get("page")
            if isinstance(p, dict) and isinstance(p.get("file"), str):
                inside = os.path.realpath(f"{folder}/{p['file']}")
                if inside.startswith(os.path.realpath(folder) + os.sep) and os.path.isfile(inside):
                    self.page = {"name": words(p.get("name"), 30) or self.name, "file": os.path.relpath(inside, os.path.realpath(folder))}
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            self.wrong = "Its connector.json can't be read."
        if not self.wrong and not self.run:
            self.wrong = "Its connector.json doesn't say what to run."
        if not self.wrong and not self.version:
            self.wrong = f"{self.name} needs an update." if max(self.speaks, default=0) < min(SPEAKS) else "The dashboard needs an update for it."

    @property
    def version(self):
        return max(set(self.speaks) & set(SPEAKS), default=0)

    def command(self):
        """The words that start it. A program that lies in its own folder is meant by its name alone, too: the system would only look among its own."""
        own = os.path.join(self.folder, self.run[0])
        return [own if os.sep not in self.run[0] and os.path.isfile(own) and os.access(own, os.X_OK) else self.run[0], *self.run[1:]]

    def sign(self):
        """What the person said yes to: another program or another address on the internet, and it is asked again."""
        return hashlib.sha256(json.dumps([self.folder, self.run, self.internet, *([self.listen] if self.listen else [])]).encode()).hexdigest()[:24]

    def defaults(self):
        return {s["id"]: s.get("default") for s in self.settings}


def find(folders=None):
    """[Found] by name; of two with the same folder name the first counts."""
    res = {}
    for d in folders or FOLDERS:
        for f in sorted(glob.glob(f"{glob.escape(d)}/*/connector.json")):
            c = Found(os.path.dirname(f))
            res.setdefault(c.key, c)
    return sorted(res.values(), key=lambda c: c.name.lower())


HERE = ("this screen", "this device", "dashboard")          # how a connector says that a sending was started here


class Radio:
    """One running connector, which is one radio. tell(what, radio, message) is called by its threads: "radio", "state", "ended", "status", "note", "page" and the streams."""
    def __init__(self, found, settings, tell, presses=None, manners=None, only_listen=False):
        self.found, self.settings, self.tell = found, {**found.defaults(), **settings}, tell
        self.manners = {"language": "en", "units": ["km", "m"], **(manners or {})}      # units: see units.words()
        self.presses = presses or itertools.count(1)
        self.only_listen = only_listen and bool(found.listen)       # it is started so that it can't send, and nothing here asks it to
        self.status, self.why = "off", ""       # off, starting, running, waiting, ended, given up; why: in words
        self.last_word, self.reader = "", None  # its last note since it was started; the thread that reads what it says
        self.about, self.state, self.can = {}, {}, frozenset()
        self.sending = False
        self.notes = collections.deque(maxlen=200)
        self.wishes, self.resting, self.wanted = {}, False, None
        self.press = None                       # (number, whether it sends) of the finger on the key
        self.touch, self.halt = 0, None         # the last touch its program was told of; (that number, when, whether it was said) at the last Stop
        self.lock, self.wake = threading.RLock(), threading.Event()
        self.proc, self.out, self.filled = None, collections.deque(), threading.Condition()
        self.asked, self.pings, self.ids = {}, {}, itertools.count(1)
        self.counts, self.stop_at, self.over = {}, None, False
        self.work = None                        # what it is busy with: ({"why", "interrupt", "part"}, when it said so last)
        self.goal = None                        # (Hz, until when, then) of the last tuning, until the radio says it is there
        self.crashes, self.tries, self.began, self.next = [], 0, 0, None
        self.thread = None

    # ------------------------------------------------------------------ for the pages
    def start(self):
        with self.lock:
            if self.thread and self.thread.is_alive():
                return
            self.over, self.crashes, self.tries, self.next = False, [], 0, now()
            self.thread = threading.Thread(target=self.watch, daemon=True)
            self.thread.start()

    def try_again(self):
        with self.lock:
            self.crashes, self.tries, self.next = [], 0, now()
        self.start()
        self.wake.set()

    def busy(self):
        """{"why", "interrupt", "part"} while something runs in the radio that shouldn't be cut off, else None."""
        work = self.work
        return work[0] if work and self.proc and now() - work[1] < BUSY else None

    def careful(self):
        """Whether ending it now would do harm, as with a radio's firmware half written."""
        work = self.busy()
        return bool(work) and not work["interrupt"]

    def end(self, wait=4.0):
        """Says goodbye; what is still there after 4 seconds is ended. Not so while ending it would do harm: then it finishes first, and is ended when it is through and still there."""
        self.over = True
        self.wake.set()
        p = self.proc
        if p:
            self.put({"type": "bye"}, last=True)
            try:
                p.wait(wait)
            except subprocess.TimeoutExpired:
                if self.careful():
                    threading.Thread(target=self.finish, args=(p, wait), daemon=True).start()
                else:
                    self.kill(p)
        self.set_status("off")

    def finish(self, p, wait):
        while self.careful() and p.poll() is None:
            time.sleep(0.2)
        try:
            p.wait(wait)
        except subprocess.TimeoutExpired:
            self.kill(p)

    def ask(self, kind, then=None, **m):
        """Sends a message that gets an answer: then(ok, why)."""
        with self.lock:
            if self.status != "running":
                gone = True
            else:
                gone, i = False, next(self.ids)
                self.asked[i] = (then, now())
        if gone:
            if then:
                then(False, "The radio isn't connected.")
            return
        self.put({"type": kind, "id": i, **m})

    def tune(self, hz, mode=None, then=None):
        """then(ok, why) once the radio says that it is there, refuses, or hasn't moved after 3 seconds. A newer tuning takes the place of this one."""
        with self.lock:
            goal = self.goal = (hz, now() + 3, then)

        def answer(ok, why):
            if not ok:
                self.arrived(goal, False, why)
            else:
                self.there()
        self.ask("tune", answer, hz=hz, **({"mode": mode} if mode else {}))

    def there(self):
        """Radios have steps: near counts."""
        goal, hz = self.goal, self.state.get("hz")
        if goal and hz is not None and abs(hz - goal[0]) <= (5000 if goal[0] > 3e7 else 500):
            self.arrived(goal, True, "")

    def arrived(self, goal, ok, why):
        with self.lock:
            if goal is None or self.goal is not goal:
                return
            self.goal = None
        if goal[2]:
            goal[2](ok, why)

    def want(self, who, streams):
        """who: the part of the dashboard that needs them; an empty list when it doesn't any more. A stream is a word, or {"stream": word, wishes}."""
        with self.lock:
            self.wishes[who] = list(streams)
        self.say_wants()

    def rest(self, on):
        """The screen is off: nothing that is only drawn. Sound, position and the stations heard go on."""
        self.resting = on
        self.say_wants()

    def wants(self):
        """All wishes together: of two for the same stream, the greater numbers."""
        res = {}
        for who, s in [(w, s) for w, some in self.wishes.items() for s in some]:
            s = {"stream": s} if isinstance(s, str) else dict(s)
            if s["stream"] not in self.can or self.resting and who == "page" or s.get("flat") and "flat" not in self.can:
                continue
            a = res.setdefault(s["stream"], {})
            for k, v in s.items():
                if k != "stream":
                    a[k] = max(a.get(k, v), v)
        return [{"stream": k, **v} if v else k for k, v in sorted(res.items())]

    def say_wants(self):
        with self.lock:
            w = self.wants()
            if self.status != "running" or w == self.wanted:
                return
            asked = {x if isinstance(x, str) else x["stream"] for x in w}
            self.counts = {k: n for k, n in self.counts.items() if k in asked}
            before, self.wanted = self.wanted, w

            def answer(ok, _why):
                if not ok and self.wanted is w:     # refused: what ran before goes on
                    self.wanted = before
            self.ask("want", answer, list=w)        # still under the lock: a page and the reader may both be here, and the order must stay the same on the way out

    # ------------------------------------------------------------------ the held key and Stop
    def hold(self, then=None):
        """A finger touched "Hold to talk". Gives the number of this press."""
        with self.lock:
            n = next(self.presses)
            self.press = (n, not self.only_listen)
        if self.only_listen:
            if then:
                then(False, "This radio is set to only listen.")
            return n
        def answer(ok, why):
            if not ok:
                self.press_over(n)
            if then:
                then(ok, why)
        self.ask("send", answer, press=n, on=True)
        return n

    def still(self, n):
        """The finger is still there: every quarter of a second, from the main loop. False: this press is over, there is nothing to repeat."""
        if self.press != (n, True):
            return False
        if not self.out:                        # one that waits behind others would come late: then it had better not come
            self.put({"type": "send", "press": n, "on": True})
        return True

    def release(self, n):
        self.press_over(n)
        self.ask("send", press=n, on=False)

    def press_over(self, n):
        with self.lock:
            if self.press and self.press[0] == n:
                self.press, self.let_go = (n, False), now()

    def stop(self):
        """Ends whatever is being sent. No answer within a second, and the connector is ended: its radio then goes quiet by itself."""
        with self.lock:
            if self.press:
                self.press, self.let_go = (self.press[0], False), now()
            if self.proc is None:
                return
            self.halt = self.touch, now(), False
            # One that is still opening its cable can't say yet what the radio does. One whose firmware is being written doesn't send, and mustn't be ended for a slow answer.
            if self.status == "running" and (self.sending or not self.careful()):
                self.stop_at = now()
            i = next(self.ids)
            self.asked[i] = (self.stopped, now())
        self.put({"type": "stop", "id": i}, first=True)
        self.wake.set()

    def page_over(self):
        """Its own page died, or is loaded anew: what was started from this screen has nobody left who sees it or ends it."""
        if self.sending and (self.state.get("by") or "").lower() in HERE:
            self.stop()

    def again(self, by):
        """On the air once more, started from this screen, and no finger has touched anything since Stop: a text that is handed over word by word, say. Then Stop still counts."""
        with self.lock:
            touch, at, told = self.halt or (None, 0, True)
            if touch != self.touch or by.lower() not in HERE:
                return
            late = now() - at > 0.5             # sooner, and it may be what Stop has just ended, told late
        self.stop()
        self.halt = touch, at, told or late
        if late and not told:
            self.tell("note", self, {"text": "The radio went on the air again by itself after Stop. It was stopped again."})

    def stopped(self, ok, why):
        """A radio whose own key is held down can't be ended by its program, and starting that anew changes nothing: the owner is told. What our key began gets no such patience."""
        with self.lock:
            if ok or self.stop_at is None or not self.sending or self.ours:
                return
            self.stop_at = None
        self.tell("note", self, {"text": why or "The radio goes on sending: its own key is held down."})

    def record(self, way, line):
        """For a try with a real radio: every line both ways with the steady clock, when TD_RADIO_RECORD names a folder. Long ones are cut. What the radio's own page says
        and the settings stay out of it: a call sign, a grid, a code can be in them."""
        folder = os.environ.get("TD_RADIO_RECORD")
        if folder:
            try:
                what = json.loads(line)
            except ValueError:
                what = None
            if isinstance(what, dict) and (what.get("type") == "hello" or what.get("type") == "page" and "data" in what):
                line = b"(%b, %d bytes)" % (what["type"].encode(), len(line))
            with contextlib.suppress(OSError), open(f"{folder}/{self.found.key}.txt", "ab") as f:
                f.write(b"%.3f %s %s\n" % (now(), way, line.rstrip(b"\n")[:400]))

    # ------------------------------------------------------------------ the program
    def set_status(self, status, why=""):
        if (status, why) != (self.status, self.why):
            self.status, self.why = status, why
            self.tell("status", self, {"status": status, "why": why})

    def watch(self):
        """The life of the program: started, asked every few seconds whether it is there, started again."""
        while not self.over:
            p = self.proc
            if p is None:
                if self.next is None:
                    self.wake.wait(5)
                elif now() >= self.next:
                    self.launch()
                else:
                    self.wake.wait(max(0.01, self.next - now()))
                self.wake.clear()
                continue
            if p.poll() is not None:
                self.reader.join(1)             # its last words may still be on the way
                self.gone(p, meant=p.returncode == 0 and self.last_word)
                continue
            why = self.overdue()
            if why:
                self.notes.append(f"Dashboard: {why}")
                self.kill(p)
                self.gone(p, why)
                continue
            self.ping()
            self.wake.wait(0.1 if self.sending or self.stop_at or self.goal else 0.5)
            self.wake.clear()

    def launch(self):
        self.set_status("starting")
        try:
            p = subprocess.Popen(apart(self.found.command() + (self.found.listen if self.only_listen else []), self.found.folder), cwd=self.found.folder, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        except (OSError, ValueError) as e:
            self.notes.append(f"Dashboard: {e}")
            self.gone(None, f"{self.found.name} can't be started.")
            return
        with self.lock:
            self.asked, self.pings, self.counts, self.stop_at, self.wanted, self.press = {}, {}, {}, None, None, None
            self.about, self.state, self.can, self.sending, self.began = {}, {}, frozenset(), False, now()
            self.last_word, self.work = "", None
            self.out.clear()
            self.proc = p
        for work in (self.read_notes, self.write, self.read):
            self.reader = threading.Thread(target=work, args=(p,), daemon=True)
            self.reader.start()
        self.greet()

    def greet(self):
        with self.lock:
            i = next(self.ids)
            self.asked[i] = (self.met, now())
            self.pings[i] = now()               # the greeting has to be answered in time too
        keep = os.path.join(KEEP, self.found.key)
        try:
            os.makedirs(keep, mode=0o700, exist_ok=True)
        except OSError:
            keep = None
        self.put({"type": "hello", "id": i, "speaks": self.found.version, "program": "Dashboard", "settings": self.settings, "folder": keep, **self.manners})

    def behave(self, **manners):
        """Other units or another language: it is greeted again."""
        if any(self.manners.get(k) != v for k, v in manners.items()):
            self.manners.update(manners)
            if self.status == "running":
                self.greet()

    def met(self, ok, why):
        if ok:
            self.wanted = None
            self.set_status("running")
            self.say_wants()
        else:
            self.why = why
            self.kill(self.proc)

    def gone(self, p, why="", meant=""):
        """It ended, or was ended. It is started again, later each time, and after five times left alone.
        meant: it said why and ended without an error, like when the other end was switched off. Then a person has to do something first, and it is left alone."""
        with self.lock:
            if p is not None and p is not self.proc:
                return
            asked, self.asked, self.proc, self.work = self.asked, {}, None, None
            was, self.sending, self.press, self.stop_at = self.sending, False, None, None
            goal = self.goal
            with self.filled:
                self.filled.notify_all()
            if now() - self.began > WITHIN:
                self.tries = 0
            self.crashes = [t for t in self.crashes if now() - t < WITHIN] + [now()]
            up = len(self.crashes) >= CRASHES
            self.next = None if up or meant else now() + AGAIN[min(self.tries, len(AGAIN) - 1)]
            self.tries += 1
            why = why or meant or self.why or next((n for n in reversed(self.notes) if n), "") or f"{self.found.name} ended by itself."
        if was:
            self.tell("ended", self, {"ended": "gone", "held": True})
        self.arrived(goal, False, "The radio isn't connected.")
        for then, _ in asked.values():
            if then and then != self.met:
                then(False, "The radio isn't connected.")
        if not self.over:
            self.set_status("ended" if meant else "given up" if up else "waiting", why)

    @staticmethod
    def kill(p):
        """Only the program that was started, not its group: a guard it brought along must outlive it and end the sending."""
        try:
            p.kill()
            p.wait(2)
        except (OSError, AttributeError, subprocess.TimeoutExpired):
            pass

    def overdue(self):
        """Why it has to be ended, or ""."""
        t = now()
        with self.lock:
            patience = 5 if self.sending and not self.ours else 1
            if self.stop_at is not None and t > self.stop_at + patience:
                return f"It didn't say within {'a second' if patience == 1 else '5 seconds'} that the sending has ended."
            limit = 2 if self.sending else 10
            oldest = min(self.pings.values(), default=t)
            if t - max(oldest, self.since if self.sending else 0) > limit:
                return f"It didn't answer for {limit} seconds."
            late = [i for i, (then, at) in self.asked.items() if i not in self.pings and t - at > 10]
            late = [self.asked.pop(i)[0] for i in late]
            goal = self.goal if self.goal and t > self.goal[1] else None
        self.arrived(goal, False, "The radio didn't answer.")
        for then in late:
            if then:
                then(False, "The radio didn't answer.")
        return ""

    since = 0                                   # when the sending began
    let_go = 0                                  # when the finger last left our key
    ours = True                                 # whether our key began it. Not so: a key on the radio itself, or another program
    pinged = 0

    def ping(self):
        if self.status == "running" and now() - self.pinged >= (1 if self.sending else 5):
            self.pinged = now()
            with self.lock:
                i = next(self.ids)
                self.asked[i], self.pings[i] = (None, now()), now()
            self.put({"type": "ping", "id": i})

    # ------------------------------------------------------------------ the two pipes
    def put(self, m, first=False, last=False):
        """Never waits: a thread of its own writes. first: Stop goes past everything that waits."""
        if m["type"] in ("send", "page") and (m.get("on") or m.get("down")):
            self.touch = max(self.touch, m["press"])
        line = json.dumps(m, separators=(",", ":")).encode() + b"\n"
        if len(line) > LONGEST:
            return
        with self.filled:
            (self.out.appendleft if first else self.out.append)(line)
            if last:
                self.out.append(None)
            self.filled.notify()

    def write(self, p):
        while True:
            with self.filled:
                while not self.out and self.proc is p:
                    self.filled.wait(5)
                if self.proc is not p:
                    return
                line = self.out[0]              # it stays until it is written: still() sees that something waits
            try:
                if line is None:
                    p.stdin.close()
                    return
                p.stdin.write(line)
                p.stdin.flush()
                self.record(b">", line)
            except (OSError, ValueError):       # it has ended; watch() sees that
                return
            with self.filled:
                if self.out and self.proc is p:
                    try:
                        self.out.remove(line)
                    except ValueError:
                        pass

    def read_notes(self, p):
        while line := p.stderr.readline(2000):
            self.notes.append(words(line.decode("utf8", "replace"), 300))

    def read(self, p):
        f = p.stdout
        while line := f.readline(LONGEST + 1):
            if len(line) > LONGEST:
                while line and not line.endswith(b"\n"):
                    line = f.readline(LONGEST)
                self.notes.append("Dashboard: a line was too long and was skipped.")
                continue
            self.record(b"<", line)
            try:
                m = json.loads(line)
            except (ValueError, RecursionError):
                continue
            if p is self.proc and isinstance(m, dict) and isinstance(m.get("type"), str):
                try:
                    self.take(m)
                except (KeyError, TypeError, ValueError, OverflowError) as e:
                    self.notes.append(f"Dashboard: a message couldn't be used ({m['type'][:20]}: {type(e).__name__}).")
        self.wake.set()

    def take(self, m):
        kind = m["type"]
        if kind in ("done", "refused"):
            i = m.get("id")
            with self.lock:
                then, _ = self.asked.pop(i, (None, 0)) if isinstance(i, int) else (None, 0)
                self.pings.pop(i, None) if isinstance(i, int) else None
            if then:
                then(kind == "done", words(m.get("why")) or ("" if kind == "done" else "The radio refused."))
        elif kind == "radio":
            self.take_radio(m)
        elif kind == "state":
            self.take_state(m)
        elif kind in STREAMS:
            self.take_stream(kind, m)
        elif kind == "page":
            self.tell("page", self, m)
        elif kind == "busy":
            on = m.get("on") is True
            self.work = ({"why": words(m.get("why")) or "The radio is busy.", "interrupt": m.get("interrupt") is not False, "part": number(m.get("part"), 0, 1)}, now()) if on else None
            self.tell("busy", self, self.busy())
        elif kind == "note" and words(m.get("text")):
            self.last_word = words(m["text"])
            self.tell("note", self, {"text": self.last_word})

    def take_radio(self, m):
        a = {"name": words(m.get("name"), 60), "maker": words(m.get("maker"), 60), "why": words(m.get("why")), "serial": words(m.get("serial"), 60),
             "modes": [words(x, 12) for x in m.get("modes") or [] if words(x, 12)][:40], "hears": ranges(m.get("hears")), "sends": ranges(m.get("sends")),
             "controls": [c for c in m.get("controls") or [] if isinstance(c, dict) and isinstance(c.get("id"), str) and c.get("kind") in ("number", "switch", "choice")][:40],
             "shares": m.get("shares")}
        with self.lock:
            self.about = a
            self.can = frozenset(x for x in m.get("can") or [] if isinstance(x, str)) if a["name"] else frozenset()
            if self.only_listen:
                self.can, a["sends"] = self.can - {"send"}, []
        self.tell("radio", self, a)
        self.say_wants()

    def take_state(self, m):
        with self.lock:
            s = {"at": number(m.get("at")), "hz": number(m.get("hz"), 0), "mode": words(m.get("mode"), 12), "width": number(m.get("width"), 0), "sending": m.get("sending") is True,
                 "sends_on": number(m.get("sends_on"), 0) or None,          # there only while it would send on another frequency than the one shown
                 "by": words(m.get("by"), 60), "ended": words(m.get("ended"), 20), "moved_by": words(m.get("moved_by"), 20), "used_at": number(m.get("used_at")),
                 "controls": m["controls"] if isinstance(m.get("controls"), dict) else {}}
            was, self.sending, self.state = self.sending, s["sending"], s
            if s["sending"] and not was:
                self.since, self.pinged = now(), 0          # asked at once, and every second from now on
                self.ours = self.press is not None and (self.press[1] or now() - self.let_go < 3)      # a short tap: it may say so after the finger is gone
            held = bool(self.press and self.press[1])
            if not s["sending"]:
                self.stop_at = None
                if was and held:
                    self.press = (self.press[0], False)
        self.there()
        self.tell("state", self, s)
        if s["sending"] and not was:
            self.again(s["by"])
        if was and not s["sending"]:
            self.tell("ended", self, {"ended": s["ended"], "held": held})
        self.wake.set()

    def by_hand(self):
        """Whether a person moved the radio last. What it can't tell counts as a person's."""
        return self.state.get("moved_by") not in ("dashboard", "program")

    def take_stream(self, kind, m):
        """lost: how many messages of this stream are missing before this one. With other wishes it counts from 0 again, while some with the old ones are still on their way."""
        with self.lock:
            if not any(kind == (x if isinstance(x, str) else x["stream"]) for x in self.wanted or []):
                return
            n, seen = m.get("n"), self.counts.get(kind)
            m["lost"] = 0
            if isinstance(n, int):
                m["lost"] = n - seen - 1 if seen is not None and n > seen else max(0, n)
                self.counts[kind] = n
        self.tell(kind, self, m)


class Connectors:
    """All of them. settings: the dashboard's own, where "connectors" is a list of {"key", "folder", "yes", "on", "settings", "listen"}: one for each radio, so two radios can use the same program."""
    def __init__(self, settings, tell, folders=None, **manners):
        self.settings, self.tell, self.folders, self.manners = settings, tell, folders, manners
        self.presses, self.radios = itertools.count(1), {}          # radios: {key: Radio}
        self.leaving = []                                           # those that were disconnected and may still be finishing something
        self.talking = None                                         # (radio, press): only one finger counts at a time

    def kept(self):
        return self.settings.setdefault("connectors", [])

    def agreed(self, entry, found):
        return entry.get("yes") == found.sign()

    def only_listens(self, entry, found):
        """A program that can be kept from sending is, until the person says otherwise."""
        return bool(found.listen) and (entry or {}).get("listen") is not False

    def add(self, found, settings=None, listen=True):
        """The person said yes to this connector. Gives its key; start() starts it."""
        key = max((e.get("key", 0) for e in self.kept()), default=0) + 1
        self.kept().append({"key": key, "folder": found.key, "yes": found.sign(), "on": True, "settings": settings or {}, **({"listen": listen} if found.listen else {})})
        return key

    def entry(self, key):
        return next((e for e in self.kept() if e.get("key") == key), None)

    def drop(self, key):
        """Ends this radio's connector, in a thread, as it may take 4 seconds. forget() takes it off the list as well."""
        if self.talking and self.talking[0] is self.radios.get(key):
            self.talking = None
        r = self.radios.pop(key, None)
        if r:
            self.leaving = [x for x in self.leaving if x.proc and x.proc.poll() is None] + [r]
            threading.Thread(target=r.end).start()

    def forget(self, key):
        self.drop(key)
        self.settings["connectors"] = [e for e in self.kept() if e.get("key") != key]

    def start(self):
        """Starts those that are switched on and agreed to. Gives the others that are on: they have to be asked for again."""
        there, ask = {f.key: f for f in find(self.folders)}, []
        for e in self.kept():
            f, i = there.get(e.get("folder")), e.get("key")
            if not e.get("on") or i in self.radios:
                continue
            if f is None or f.wrong or not self.agreed(e, f):
                ask.append((i, f))
                continue
            self.radios[i] = Radio(f, e.get("settings") or {}, self.tell, self.presses, self.manners, self.only_listens(e, f))
            self.radios[i].start()
        return ask

    def behave(self, **manners):
        self.manners.update(manners)
        for r in list(self.radios.values()):
            r.behave(**manners)

    def sending(self):
        return [r for r in self.radios.values() if r.sending]

    def busy(self, keys=None):
        """[(radio, what it is busy with)]: of all, those that are finishing after they were disconnected too, or only of these."""
        some = [r for k, r in list(self.radios.items()) if keys is None or k in keys] + (self.leaving if keys is None else [])
        return [(r, w) for r in some if (w := r.busy()) and r.proc.poll() is None]

    def stop(self):
        """The red key: every radio, whoever started it. Those that say they are quiet are told too: they may have just been asked to send."""
        self.talking = None
        for r in list(self.radios.values()):
            r.stop()

    def quiet(self, wait=2.0):
        """Before the computer sleeps: a guard program sleeps too and couldn't end anything. True: all radios say that they don't send."""
        self.stop()
        end = now() + wait
        while now() < end:
            if not any(r.sending or r.stop_at is not None for r in self.radios.values()):
                return True
            time.sleep(0.02)
        return False

    def hold(self, radio, then=None):
        """A finger on "Hold to talk". None: another one is on it already."""
        if self.talking and self.talking[0].press == (self.talking[1], True):
            return None
        n = radio.hold(then)
        self.talking = (radio, n)
        return n

    def end(self):
        """The dashboard ends: all at the same time, so it takes 4 seconds at most."""
        jobs = [threading.Thread(target=r.end) for r in self.radios.values()]
        for j in jobs:
            j.start()
        for j in jobs:
            j.join()
        self.radios = {}
