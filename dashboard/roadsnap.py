"""Which road are we on? Asks the offline router to match the last positions to its road map, a few milliseconds' work.
Only for what is shown: tracks, alarms and marked places always use the real position."""
import json
import math
import threading
import time
import urllib.parse

import feeds

KEEP_S, KEEP_N, STEP_M = 40, 12, 8


def _xy(p, o):
    return (p[1] - o[1]) * 111_320 * math.cos(math.radians(o[0])), (p[0] - o[0]) * 111_320


def project(line, p, ahead_m=0.0):
    """Nearest point on the line to p, which may lie up to ahead_m beyond its end: (lat, lon, metres off, heading)."""
    best = None
    e = 111_320 * math.cos(math.radians(p[0]))
    for i, (a, b) in enumerate(zip(line, line[1:])):
        (ax, ay), (bx, by) = _xy(a, p), _xy(b, p)
        dx, dy = bx - ax, by - ay
        n = math.hypot(dx, dy)
        if n < 0.05:
            continue
        t = max(0.0, -(ax * dx + ay * dy) / n / n)
        t = min(t, 1.0 + (ahead_m / n if i == len(line) - 2 else 0.0))
        x, y = ax + dx * t, ay + dy * t
        d = math.hypot(x, y)
        if best is None or d <= best[2]:
            best = (p[0] + y / 111_320, p[1] + x / e, d, math.degrees(math.atan2(dx, dy)) % 360)
    return best


def turn(a, b):
    """How far b is turned from a, -180 to 180."""
    return (b - a + 540) % 360 - 180


class RoadMatcher(threading.Thread):
    """add() positions; .road tells about the road, place() puts a position on it. Nothing is said when unsure."""

    def __init__(self, ask=None):
        super().__init__(daemon=True)
        self.ask = ask or self.ask_router
        self.points = []            # (now, lat, lon, accuracy)
        self.wake = threading.Event()
        self.road = None            # {name, limit, tunnel, line, off, at}
        self.agreed = 0             # answers in a row that fit

    def add(self, now, lat, lon, acc, course):
        if self.points:
            t, la, lo, _ = self.points[-1]
            if not 0 <= now - t < 15:
                self.points = []
            elif math.hypot(*_xy((lat, lon), (la, lo))) < STEP_M:
                return
        self.course = course
        self.points = [p for p in self.points if now - p[0] <= KEEP_S][-(KEEP_N - 1):] + [(now, lat, lon, acc or 10)]
        if len(self.points) >= 3:
            self.wake.set()

    def forget(self):
        self.points, self.road, self.agreed = [], None, 0

    @staticmethod
    def ask_router(points):
        body = {"shape": [{"lat": p[1], "lon": p[2]} for p in points], "costing": "auto", "shape_match": "map_snap",
                "trace_options": {"gps_accuracy": max(5, min(40, points[-1][3])), "search_radius": 50}}
        return json.loads(feeds.http(f"{feeds.SCOUT}/v2/trace_attributes?" + urllib.parse.urlencode({"json": json.dumps(body)}), timeout=10))

    def judge(self, points, d, course):
        """The road from the router's answer, or None when it doesn't fit well enough."""
        try:
            m = d["matched_points"][-1]
            if m.get("type") == "unmatched" or "edge_index" not in m:
                return None
            edge = d["edges"][m["edge_index"]]
            line = feeds.decode_polyline6(d["shape"])
        except (KeyError, IndexError, TypeError):
            return None
        now, lat, lon, acc = points[-1]
        at = project(line, (lat, lon), 30)
        if not at:
            return None
        off = abs(turn(course, at[3])) if course is not None else 0
        far = max(12, min(acc * 1.2, 30))
        if len(points) > 1 and off < 10 and now - points[-2][0] > 0 and math.hypot(*_xy((lat, lon), points[-2][1:3])) / (now - points[-2][0]) > 20:
            far = max(far, 25)              # on a highway going its way: the map's line may lie beside our lane
        if at[2] > far or off > 40:         # another road, or crossing this one
            return None
        limit = edge.get("speed_limit")
        return {"name": (edge.get("names") or [""])[0], "limit": limit if isinstance(limit, (int, float)) and 0 < limit < 150 else None,
                "tunnel": bool(edge.get("tunnel")), "line": line, "off": at[2], "at": now}

    def step(self):
        pts, course = list(self.points), getattr(self, "course", None)
        if len(pts) < 3:
            return
        r = self.judge(pts, self.ask(pts), course)
        self.agreed = self.agreed + 1 if r else 0
        if r and self.agreed >= 2:
            self.road = r
        elif not r:
            self.road = None

    def run(self):
        while True:
            self.wake.wait()
            self.wake.clear()
            try:
                self.step()
            except Exception:               # the router isn't running or is busy: no road, that's all
                self.road, self.agreed = None, 0
                time.sleep(10)
            time.sleep(0.8)

    def place(self, now, lat, lon, speed, course):
        """(lat, lon, heading) on the road, or None when it isn't certain."""
        r = self.road
        if not r or not 0 <= now - r["at"] < 4:
            return None
        at = project(r["line"], (lat, lon), 20 + (speed or 0) * 4)
        if not at or at[2] > max(15, r["off"] + 12) or course is not None and abs(turn(course, at[3])) > 45:
            return None
        return at[0], at[1], at[3]
