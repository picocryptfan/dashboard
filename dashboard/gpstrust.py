"""Can the position be trusted? Looks at everything the receiver says, and at whether it makes sense.
No clock, files or screen of its own, so it can be tested. It only informs: the anchor alarm has its own, stricter checks."""
import math
import statistics

from geo import dist_bearing

ORDER = ["good", "weak", "doubtful", "none"]
ROUGH = 150             # metres: a position no more certain than this is no movement, and nothing is worked out from it
HOLD_S = 20             # a doubt stays on the screen this long after the last sign of it


class Trust:
    def __init__(self):
        self.fixes = []             # (now, lat, lon, speed m/s, accuracy m) of the last 12 s
        self.doubts = {}            # kind -> (what is wrong, until when)
        self.gps_time = None        # (time the receiver gave, when that last changed)
        self.sky = {}
        self.hw = {}
        self.acc = None
        self.last_fix = None
        self.jams = []              # interference readings of the last hour or so, one every few seconds
        self.jam_usual = None       # the middle one: what is normal for this tablet
        self.height_off = self.apart = 0

    # ---------------- what comes in
    def fix(self, now, lat, lon, speed=None, acc=None, gps_time=None, clock=None, height=None, ground=None):
        """gps_time: the receiver's clock as text; clock: difference to the tablet's clock in seconds, if that is known to
        be right; height and ground: metres above the sea by the receiver and by the elevation map."""
        if gps_time is not None:
            if self.gps_time and self.gps_time[0] == gps_time:
                if now - self.gps_time[1] > 5:
                    self.doubt("frozen", "the position is frozen", now)
                return              # the same position once more says nothing new
            self.gps_time = (gps_time, now)
        self.last_fix, self.acc = now, acc
        a = acc or 15
        if self.fixes:
            t0, la, lo, v0, a0 = self.fixes[-1]
            dt = now - t0
            if dt < 30:
                moved = dist_bearing(la, lo, lat, lon)[0] * 1000
                could = max(v0 or 0, speed or 0) * dt * 1.5 + 12 * dt * min(dt, 3) + 2 * max(a, a0) + 25
                if moved > could:
                    self.doubt("jump", f"the position jumped {moved:,.0f} m", now)
                    self.fixes.clear()
        self.fixes.append((now, lat, lon, speed, a))
        self.fixes = [f for f in self.fixes if now - f[0] <= 12]
        t0, la, lo, _, a0 = self.fixes[0]
        if now - t0 >= 9 and all(f[3] is not None for f in self.fixes):     # does it move as fast as it says?
            moved = dist_bearing(la, lo, lat, lon)[0] * 1000
            top = max(f[3] for f in self.fixes) * (now - t0)
            if moved > top * 1.3 + 3 * max(a, a0) + 30:
                self.doubt("drift", "the position drifts without moving", now)
        if clock is not None and abs(clock) > 5:
            self.doubt("clock", f"its clock is {abs(clock):,.0f} s off", now)
        if height is not None and ground is not None and acc is not None and acc < 30:
            off = height - ground                   # a plane is no place for this check, but a tablet in a truck or boat is
            self.height_off = self.height_off + 1 if abs(off) > 150 else 0
            if self.height_off >= 15:
                self.doubt("height", f"its height is {abs(off):,.0f} m off from the land here", now)

    def compare(self, now, here, acc, other):
        """A second receiver's position (lat, lon, accuracy): both can't be right if they are far apart for long."""
        apart = dist_bearing(*here, *other[:2])[0] * 1000
        self.apart = self.apart + 1 if apart > 3 * ((acc or 15) + other[2]) + 30 else 0
        if self.apart >= 5:
            self.doubt("receivers", f"the two GPS receivers are {apart:,.0f} m apart", now)

    def sats(self, sky):
        """gpsd's SKY message, once it lists the satellites."""
        s = sky.get("satellites")
        if s:
            used = [x for x in s if x.get("used")]
            top = sorted((x.get("ss") or 0 for x in used), reverse=True)[:4]
            self.sky = {"seen": sum((x.get("ss") or 0) > 0 for x in s), "used": len(used),
                        "signal": sum(top) / len(top) if top else 0, "hdop": sky.get("hdop"), "list": s}

    def hardware(self, hw):
        if hw:
            if hw.get("ts") == self.hw.get("ts") and self.hw:
                return
            self.hw = hw
            self.jams = self.jams[-800:] + [hw["jam"]]
            self.jam_usual = statistics.median(self.jams) if len(self.jams) >= 24 else None

    def doubt(self, kind, why, now):
        self.doubts[kind] = (why, now + HOLD_S)

    # ---------------- the verdict
    def verdict(self, now):
        """(level, [reasons]). Levels: good, weak (less accurate), doubtful (may be wrong), none."""
        if self.last_fix is None or now - self.last_fix > 10:
            why = []
            if self.hw.get("antenna") in (3, 4):
                why.append("antenna fault")
            if self.hw.get("monitor") == 3:
                why.append("strong radio interference")
            elif self.sky and self.sky["seen"] < 4:
                why.append(f"only {self.sky['seen']} satellites heard: it needs a view of the sky")
            return "none", why or ["no position yet" if self.last_fix is None else "position lost"]
        self.doubts = {k: d for k, d in self.doubts.items() if d[1] > now}
        if self.doubts:
            return "doubtful", [why for why, _ in self.doubts.values()]
        why = []
        if self.sky:
            if self.sky["used"] < 5:
                why.append(f"only {self.sky['used']} satellites")
            if 0 < self.sky["signal"] < 25:
                why.append("weak signals")
            if (self.sky["hdop"] or 0) > 3:
                why.append("satellites close together in the sky")
        if self.hw.get("monitor", 0) >= 2:
            why.append("radio interference")
        elif self.jam_usual is not None and statistics.median(self.jams[-5:]) > self.jam_usual + 40:     # single readings jump about
            why.append("more radio interference than usual")
        if self.acc is not None and self.acc > 25:
            why.append(f"accurate to only {self.acc:.0f} m")
        return ("weak" if why else "good"), why


class Average:
    """A more exact position from many fixes while standing still. Better fixes count more; strays are left out."""

    def __init__(self, seconds=90):
        self.seconds = seconds
        self.points = []            # (now, lat, lon, accuracy)

    def add(self, now, lat, lon, acc):
        self.points.append((now, lat, lon, max(acc or 15, 1)))

    def progress(self, now):
        return min(1.0, (now - self.points[0][0]) / self.seconds) if self.points else 0.0

    def result(self):
        """(lat, lon, spread in metres), or None. The spread is how much single fixes wander, not the error left."""
        if len(self.points) < 5:
            return None
        lats, lons = sorted(p[1] for p in self.points), sorted(p[2] for p in self.points)
        mid = lats[len(lats) // 2], lons[len(lons) // 2]
        east = 111_320 * math.cos(math.radians(mid[0]))
        off = [math.hypot((p[1] - mid[0]) * 111_320, (p[2] - mid[1]) * east) for p in self.points]
        limit = max(3.0, 3 * sorted(off)[len(off) // 2])
        good = [(p, 1 / p[3] ** 2) for p, o in zip(self.points, off) if o <= limit]
        w = sum(k for _, k in good)
        lat, lon = sum(p[1] * k for p, k in good) / w, sum(p[2] * k for p, k in good) / w
        spread = math.sqrt(sum(((p[1] - lat) * 111_320) ** 2 + ((p[2] - lon) * east) ** 2 for p, _ in good) / len(good))
        return lat, lon, spread
