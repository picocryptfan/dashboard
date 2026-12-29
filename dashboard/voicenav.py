"""Turn-by-turn guidance with offline voice, off-route detection and a trip simulator.
No GTK here: page_map.py drives it once a second and shows what update() returns.
"""
import bisect
import os
import queue
import shutil
import subprocess
import threading
import time

import blackbox
import units
from geo import ahead_on_path, dist_bearing

HERE = os.path.dirname(os.path.abspath(__file__))
VENV_PY = os.path.join(HERE, "venv-tts", "bin", "python")


# ------------------------------------------------------------------ speech
class Speaker:
    """Speaks one phrase at a time, newest wins (stale phrases are dropped)."""
    when_said = None            # called with everything that is said

    def __init__(self):
        self.q = queue.Queue()
        self.proc = None
        self.muted = False
        threading.Thread(target=self._run, daemon=True).start()

    def say(self, text, urgent=False):
        text = units.in_text(text)
        blackbox.note("say", text=text, **({"muted": True} if self.muted else {}))
        if self.when_said:
            self.when_said()
        if self.muted or not text:
            return
        if urgent:                      # drop anything still waiting
            while not self.q.empty():
                try:
                    self.q.get_nowait()
                except queue.Empty:
                    break
        self.q.put((time.time(), text))

    def _start(self):
        if os.path.exists(VENV_PY) and os.path.exists(os.path.join(HERE, "voices")):
            try:
                p = subprocess.Popen([VENV_PY, "-W", "ignore", os.path.join(HERE, "tts_server.py")],
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL, text=True, bufsize=1)
                if p.stdout.readline().strip() == "ready":
                    return p
                p.kill()
            except OSError:
                pass
        return None

    def _run(self):
        while True:
            ts, text = self.q.get()
            if time.time() - ts > 20 or self.muted:      # too old to be useful
                continue
            if self.proc is None or self.proc.poll() is not None:
                self.proc = self._start()
            if self.proc:
                try:
                    self.proc.stdin.write(text.replace("\n", " ") + "\n")
                    self.proc.stdin.flush()
                    self.proc.stdout.readline()
                    continue
                except (OSError, ValueError):
                    self.proc = None
            if shutil.which("espeak-ng"):               # fallback voice
                subprocess.run(["espeak-ng", "-s", "160", text], stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL)


def dist_m(a, b):
    return dist_bearing(*a, *b)[0] * 1000


say_dist, show_dist = units.say_far, units.far


# Valhalla maneuver types -> icon for the banner
_TURNS = {"straight": (1, 2, 3, 7, 8, 17, 22, 25), "sports_score": (4, 5, 6), "turn_slight_right": (9, 18, 20, 23, 37),
          "turn_right": (10,), "turn_sharp_right": (11,), "u_turn_right": (12,), "u_turn_left": (13,), "turn_sharp_left": (14,),
          "turn_left": (15,), "turn_slight_left": (16, 19, 21, 24, 38), "roundabout_right": (26, 27), "directions_boat": (28, 29)}
ARROWS = {n: icon for icon, ns in _TURNS.items() for n in ns}


# ------------------------------------------------------------------ road / trail guidance
def hours(s):
    """11 h 40 min, 25 min"""
    m = max(0, int(round(s / 60)))
    return f"{m // 60} h {m % 60:02d} min" if m >= 60 else f"{m} min" if m else "under 1 min"


class Trip:
    """How long the whole trip takes and how much of it is left.

    On roads and trails the router says how long the rest should take; how much slower or faster we really are is learned on
    the way. On legs (a boat, or a straight line) the usual speed of the last minutes counts. A stop of more than two
    minutes is a rest: it moves the arrival, but isn't counted as driving, and nothing is learned from it."""
    HALF_S, REST_S = 900, 120
    USUAL = {"marine": 5 * 1.852, "direct": 4.0, "trail": 4.0, "road": 60.0}       # km/h until we have moved

    def __init__(self, kind, km, kept=None):
        self.kind, self.km = kind, km
        self.driven = 0.0               # seconds on the way so far, without rests
        self.gone = 0.0                 # km of routes that were replaced on the way
        self.real = self.plan = 600.0   # seconds it took, and seconds it should have taken
        self.kmh = None
        self.last, self.still = None, 0.0
        for k, v in (kept or {}).items():
            setattr(self, k, v)

    def kept(self):
        return {k: getattr(self, k) for k in ("km", "driven", "gone", "real", "plan", "kmh")}

    def replaced(self, left_km, new_km):
        """Another route from here on."""
        self.gone += max(0.0, self.km - left_km)
        self.km, self.last = new_km, None

    def step(self, now, left_km, speed, left_s=None, learn=True):
        """speed in m/s, left_s: what the router says. -> {"left_s", "whole_s", "whole_km", "guess": nothing is known about our speed}"""
        kmh = (speed or 0) * 3.6
        if self.last and 0 < now - self.last[0] < 30:
            dt = now - self.last[0]
            if not (kmh > 2 or self.kind != "road" and kmh > 0.8):
                self.still += dt                                # a red light or a rest? Known when we go on
            else:
                dt, self.still = dt + (self.still if self.still < self.REST_S else 0), 0.0
                self.driven += dt
                k = 0.5 ** (dt / self.HALF_S)
                done = self.last[1] - left_s if left_s is not None and self.last[1] is not None else -1
                if learn and 0 <= done < dt * 5 + 5:
                    self.real, self.plan = self.real * k + dt, self.plan * k + done
                self.kmh = kmh if self.kmh is None else self.kmh + (kmh - self.kmh) * (1 - 0.5 ** (dt / 180))
        self.last = (now, left_s)
        if left_s is not None:
            left = left_s * (max(0.75, min(2.0, self.real / max(1.0, self.plan))) if learn else 1.0)
        else:
            left = left_km / max(0.5, self.kmh or self.USUAL[self.kind]) * 3600
        return {"left_s": left, "whole_s": self.driven + left, "whole_km": self.gone + self.km, "guess": left_s is None and self.kmh is None}


def joined(short, old, j):
    """A route to point j of an old route, and from there on the old one. None if that would mean turning round where they meet.
    A route of a thousand kilometres takes the tablet ten seconds, one back to the road we were on a tenth of one."""
    a, b = short["shape"], old["shape"]
    if len(a) < 2 or j + 1 >= len(b) or not short.get("steps"):
        return None
    # directions over at least 10 m: the last points often lie on each other
    before = next((p for p in reversed(a) if dist_m(p, a[-1]) > 10), a[0])
    after = next((p for p in b[j + 1:] if dist_m(b[j], p) > 10), b[-1])
    turn = abs((dist_bearing(*before, *a[-1])[1] - dist_bearing(*b[j], *after)[1] + 180) % 360 - 180)
    if turn > 60:
        return None
    shift = len(a) - 1 - j
    first = [dict(st) for st in short["steps"][:-1]] or [dict(short["steps"][0])]       # without "you have arrived"
    later = [{**st, "i": st.get("i", 0) + shift} for st in old["steps"] if st.get("i", 0) > j]
    cum = [0.0]
    for p, q in zip(b, b[1:]):
        cum.append(cum[-1] + dist_m(p, q))
    k = max((n for n, st in enumerate(old["steps"]) if st.get("i", 0) <= j), default=0)     # the old step in which they meet
    start = cum[old["steps"][k].get("i", 0)]
    end = cum[old["steps"][k + 1].get("i", 0)] if k + 1 < len(old["steps"]) else cum[-1]
    rest_s = (old["steps"][k].get("s") or 0) * ((end - cum[j]) / (end - start) if end > start else 0)
    first[-1]["s"] = (first[-1].get("s") or 0) + rest_s
    first[-1]["km"] = (first[-1].get("km") or 0) + (end - cum[j]) / 1000
    out = {k: v for k, v in old.items() if k not in ("profile", "hazards", "leg_i", "at_leg", "arrived", "arrived_said")}
    out.update(shape=a + b[j + 1:], steps=first + later, km=short["km"] + (cum[-1] - cum[j]) / 1000,
               s=short["s"] + rest_s + sum(st.get("s") or 0 for st in old["steps"][k + 1:]),
               **{x: short.get(x) or old.get(x) for x in ("ferry", "toll", "highway")})
    return out


class Guide:
    arrived_note = None         # gives what else to say on arrival
    """Follows a Valhalla route (shape + steps). update() once a second with the GPS fix."""

    def __init__(self, route, speaker):
        self.r = route
        self.sp = speaker
        self.shape = route["shape"]
        cum = [0.0]
        for a, b in zip(self.shape, self.shape[1:]):
            cum.append(cum[-1] + dist_m(a, b))
        self.cum = cum
        self.far = 0.0           # furthest point reached, metres along
        self.said = {}           # step index -> set of stages spoken
        self.off_since = None
        self.track, self.beside_since, self.beside_seen = [], None, 0.0       # see beside()
        self.last_reroute = 0
        self.reroutes = 0        # in a row: each one waits longer before the next
        self.arrived = False
        self.started = False
        steps = route.get("steps") or []
        self.step_at = [self.step_pos(st) for st in steps]
        self.after = [0.0] * (len(steps) + 1)       # seconds from the start of a step to the end of the route
        for i in range(len(steps) - 1, -1, -1):
            self.after[i] = self.after[i + 1] + (steps[i].get("s") or 0)

    def go_on(self, far, said, reroutes=0):
        """After a restart of the dashboard: where we were, and what needn't be said again."""
        self.far, self.reroutes, self.started = far, reroutes, True
        self.said = {int(k): set(v) for k, v in said.items()}

    BESIDE_M, BESIDE_S = 700, 420

    def beside(self, now, along, off, speed):
        """Whether we drive along the route, only not on it: on a new highway beside the old road, which the router doesn't know yet.
        That is no reason to calculate again: it would send us to the next small road. Near a turn the usual rule holds, for
        that is where one goes wrong, and so it does when we don't get on along the route, or are too far from it, or for too long."""
        self.track = [x for x in self.track if now - x[0] < 12] + [(now, along, speed)]
        if off <= max(45.0, 25.0 + speed * 2.5) * 0.8 or self.beside_since is None or now - self.beside_seen > 60:
            self.beside_since = now
        self.beside_seen = now
        t0, along0, _ = self.track[0]
        driven = sum(x[2] for x in self.track) / len(self.track) * (now - t0)
        clear = all(not -1000 < at - along < 1500 for at in self.step_at[1:])
        return speed > 16 and off < self.BESIDE_M and clear and now - self.beside_since < self.BESIDE_S and (now - t0 < 3 or along - along0 > 0.7 * driven)

    def left_s(self, along):
        """Seconds from here to the end, as the router reckons: motorways fast, towns slowly."""
        if not self.after[0]:
            return (self.r.get("s") or 0) * max(0.0, 1 - along / self.total_m()) if self.total_m() else 0.0
        i = max(0, bisect.bisect_right(self.step_at, along) - 1)
        a = self.step_at[i]
        b = self.step_at[i + 1] if i + 1 < len(self.step_at) else self.total_m()
        part = min(1.0, max(0.0, (along - a) / (b - a))) if b > a else 1.0
        return self.after[i + 1] + (self.after[i] - self.after[i + 1]) * (1 - part)

    def total_m(self):
        return self.cum[-1]

    def locate(self, me):
        """Nearest point on the route from where we were onwards: (metres along, metres off).
        Never looks behind: driving back the way we came must count as off route."""
        off, i, t = ahead_on_path(self.shape, self.cum, me, self.far)
        along = self.cum[i] + t * (self.cum[i + 1] - self.cum[i])
        self.far = max(self.far, along)
        return along, off

    def step_pos(self, st):
        return self.cum[min(st.get("i", 0), len(self.cum) - 1)]

    def update(self, me, speed):
        """Returns a dict for the banner, and may return need_reroute=True."""
        speed = speed or 0.0
        steps = self.r.get("steps") or []
        along, off = self.locate(me)
        left = max(0.0, self.total_m() - along)
        out = {"off_m": off, "left_m": left, "left_s": self.left_s(along), "need_reroute": False}
        if not self.started:
            self.started = True
            if steps:
                self.sp.say(steps[0].get("pre") or steps[0]["text"])
                self.said[0] = {"far", "near", "now"}
        # off route? allow more slack at speed
        limit = max(45.0, 25.0 + speed * 2.5)
        now = time.time()
        # the destination is often a bit off the road (car park, driveway): that's arriving, not off route
        if (left < 40 and off <= limit) or dist_m(me, self.shape[-1]) < 60 and left < 150:
            out.update(arrow="sports_score", dist=show_dist(left), text="Destination")
            if not self.arrived:
                self.arrived = True
                if "near" not in self.said.get(len(steps) - 1, ()):     # the last step already said it
                    self.sp.say("You have arrived.")
                note = self.arrived_note() if self.arrived_note else ""
                if note:
                    self.sp.say(note)
            return out
        if off > limit and self.beside(now, along, off, speed):
            self.off_since = None
        elif off > limit:
            self.off_since = self.off_since or now
            if now - self.off_since > 6 and now - self.last_reroute > min(300, 15 * 2 ** self.reroutes):
                self.last_reroute = now
                self.reroutes += 1
                out["need_reroute"] = True
                self.sp.say("Recalculating.", urgent=True)
        else:
            self.off_since = None
            if now - self.last_reroute > 60:
                self.reroutes = 0
        # next maneuver ahead of us
        nxt = None
        for k, st in enumerate(steps):
            if k == 0:
                continue
            if self.step_pos(st) > along + 8:
                nxt = k
                break
        if nxt is None:
            out.update(arrow="sports_score", dist=show_dist(left), text="Destination")
            return out
        st = steps[nxt]
        d = self.step_pos(st) - along
        out.update(arrow=ARROWS.get(st.get("type"), "straight"), dist=show_dist(d), text=st["text"])
        if nxt + 1 < len(steps):
            out["then"] = steps[nxt + 1]["text"]
        said = self.said.setdefault(nxt, set())
        fast = speed > 22            # > 80 km/h
        far_d = 2000 if fast else 800 if speed > 12 else 250
        near_d = max(50.0, speed * (10 if fast else 7))         # at 110 km/h 300 m; the voice itself needs two seconds
        mid_d = speed * 22 if fast else 0                       # and once more in between, before an exit begins
        if speed > 12 and d < far_d and d > near_d * 2.5 and "far" not in said:
            said.add("far")
            if d < mid_d + 500:
                said.add("mid")
            a = st.get('alert') or st['text']
            self.sp.say(f"In {say_dist(d)}, {a[:1].lower() + a[1:]}")
        elif near_d + 150 < d <= mid_d and "mid" not in said:
            said.add("mid")
            a = st.get('alert') or st['text']
            self.sp.say(f"In {say_dist(d)}, {a[:1].lower() + a[1:]}", urgent=True)
        elif d <= near_d and "near" not in said:
            said.update({"far", "near"})
            self.sp.say(st.get("pre") or st["text"], urgent=True)
            # say what comes next if it's close behind
            if nxt + 1 < len(steps):
                gap = self.step_pos(steps[nxt + 1]) - self.step_pos(st)
                if gap < max(150, speed * 10) and "Then" not in (st.get("pre") or ""):
                    t2 = steps[nxt + 1].get("succinct") or steps[nxt + 1]["text"]
                    self.sp.say("Then, " + t2[:1].lower() + t2[1:])
                    self.said.setdefault(nxt + 1, set()).add("far")
        # long stretch after a turn: tell how far it goes
        prev = nxt - 1
        if prev > 0 and "post" not in self.said.setdefault(prev, set()) and d > 3000 \
                and steps[prev].get("post") and self.step_pos(steps[prev]) < along:
            self.said[prev].add("post")
            self.sp.say(steps[prev]["post"])
        return out


# ------------------------------------------------------------------ simulator
class Sim:
    """Drives a fake GPS along a line of points at a given speed (m/s). For trying routes at home."""

    def __init__(self, pts, speed_ms):
        self.pts = [tuple(p) for p in pts]
        self.speed = speed_ms
        self.mult = 1
        self.i = 0
        self.pos = self.pts[0]
        self.done = False
        self.last = time.time()

    def step(self):
        now = time.time()
        dt = min(5.0, now - self.last) * self.mult
        self.last = now
        go = self.speed * dt
        crs = None
        while go > 0 and self.i < len(self.pts) - 1:
            b = self.pts[self.i + 1]
            seg = dist_m(self.pos, b)
            crs = dist_bearing(*self.pos, *b)[1] if seg > 0.5 else crs
            if seg <= go:
                go -= seg
                self.pos = b
                self.i += 1
            else:
                f = go / seg
                self.pos = (self.pos[0] + (b[0] - self.pos[0]) * f, self.pos[1] + (b[1] - self.pos[1]) * f)
                go = 0
        if self.i >= len(self.pts) - 1:
            self.done = True
        if crs is None and self.i < len(self.pts) - 1:
            crs = dist_bearing(*self.pos, *self.pts[self.i + 1])[1]
        return {"class": "TPV", "mode": 3, "lat": self.pos[0], "lon": self.pos[1],
                "speed": 0.0 if self.done else self.speed, "track": crs or 0.0, "sim": True}
