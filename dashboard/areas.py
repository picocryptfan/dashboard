"""Area alerts: circles, shapes of any form and lines drawn on the map, and whether we went in, out or across.
Works on positions only, without a clock or screen of its own, so it can be tested."""
import math
import os
import time

import store

FILE = os.path.expanduser("~/.local/share/gridsquare/areas.json")
WHEN = {"enter": "Entering", "leave": "Leaving", "both": "Both"}
WORDS = {"enter": "You are now inside", "leave": "You left", "cross": "You crossed"}
SURE_S = 1.0            # must be on the other side at least this long


def _flat(pts, lat, lon):
    """Points in metres east and north of (lat, lon)."""
    e = 111_320 * math.cos(math.radians(lat))
    return [((p[1] - lon) * e, (p[0] - lat) * 111_320) for p in pts]


def _to_segment(a, b):
    """Distance from (0, 0) to the segment a-b."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    n = dx * dx + dy * dy
    t = 0.0 if n == 0 else max(0.0, min(1.0, -(a[0] * dx + a[1] * dy) / n))
    return math.hypot(a[0] + t * dx, a[1] + t * dy)


def _side(a, b, p):
    return (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0]) >= 0


def crossings(a, b, line):
    """How many times the way from a to b crosses the line."""
    return sum(_side(a, b, p) != _side(a, b, q) and _side(p, q, a) != _side(p, q, b) for p, q in zip(line, line[1:]))


def where(area, lat, lon):
    """(inside, metres to the edge). For a line: (False, metres to the line)."""
    pts = _flat(area["pts"], lat, lon)
    if area["kind"] == "circle":
        d = math.hypot(*pts[0])
        return d < area["radius_m"], abs(d - area["radius_m"])
    if area["kind"] == "line":
        return False, min(_to_segment(p, q) for p, q in zip(pts, pts[1:]))
    ring = pts + pts[:1]
    inside = False
    for (x0, y0), (x1, y1) in zip(ring, ring[1:]):
        if (y0 > 0) != (y1 > 0) and x0 - y0 * (x1 - x0) / (y1 - y0) > 0:
            inside = not inside
    return inside, min(_to_segment(p, q) for p, q in zip(ring, ring[1:]))


def size_m(area):
    """Half its smaller side: how much room there is inside."""
    if area["kind"] == "circle":
        return area["radius_m"]
    pts = _flat(area["pts"], *area["pts"][0])
    w, h = (max(p[i] for p in pts) - min(p[i] for p in pts) for i in (0, 1))
    return max(w, h) if area["kind"] == "line" else min(w, h) / 2


def label_at(area):
    """Where its name goes on the map."""
    pts = area["pts"]
    if area["kind"] == "line":
        return tuple(pts[len(pts) // 2])
    return sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts)


def describe(area):
    n = len(area["pts"])
    if area["kind"] == "circle":
        r = area["radius_m"]
        shape = f"Circle, {r:,.0f} m" if r < 1000 else f"Circle, {r / 1000:,.1f} km"
    else:
        shape = "Line" if area["kind"] == "line" else f"Shape with {n} corners"
    what = {"line": "when you cross it"}.get(area["kind"]) or {
        "enter": "when you enter", "leave": "when you leave", "both": "when you enter or leave"}[area["when"]]
    return f"{shape} · alerts {what}" if area.get("on", True) else f"{shape} · off"


class Areas:
    def __init__(self, path=FILE):
        self.path = path
        self.items = store.read_json(path, [], precious=True)
        self.state = {}             # area id -> what is known since the program started

    def save(self):
        store.write_json(self.path, self.items, precious=True, indent=1)

    def add(self, kind, pts, name="", radius_m=None, when="enter", **more):
        n = 1 + max([a["id"] for a in self.items], default=0)
        a = {"id": n, "name": name.strip() or f"{'Line' if kind == 'line' else 'Area'} {n}", "kind": kind,
             "pts": [[round(p[0], 7), round(p[1], 7)] for p in pts], "when": when, "on": True, **more}
        if kind == "circle":
            a["radius_m"] = radius_m
        self.items.append(a)
        self.save()
        return a

    def remove(self, area):
        self.items = [a for a in self.items if a["id"] != area["id"]]
        self.state.pop(area["id"], None)
        self.save()

    def turn(self, area, on):
        area["on"] = on
        area.pop("inside", None)        # starts afresh: no alert for what happened while it was off
        self.state.pop(area["id"], None)
        self.save()

    def update(self, now, lat, lon, acc=None):
        """Returns [(area, "enter" / "leave" / "cross")] for this new position."""
        out = []
        for a in self.items:
            if not a.get("on", True):
                continue
            inside, edge = where(a, lat, lon)
            clear = edge > min(acc or 10, 25, size_m(a) / 4)        # beyond doubt on this side of the edge
            st = self.state.setdefault(a["id"], {})
            if a["kind"] == "line":
                if "last" in st:
                    st["n"] += crossings(st["last"], (lat, lon), a["pts"])
                else:
                    st["n"] = 0
                st["last"] = (lat, lon)
                if clear:
                    if st["n"] % 2 and st.get("known"):
                        out.append((a, "cross"))
                    st["n"], st["known"] = 0, True
                continue
            was = a.get("inside")
            if inside == was or not clear:
                st.pop("since", None)
                continue
            if now - st.setdefault("since", now) < SURE_S and was is not None:
                continue
            st.pop("since")
            a["inside"] = inside
            self.save()
            if was is not None:
                what = "enter" if inside else "leave"
                if a["when"] in (what, "both"):
                    out.append((a, what))
        return out


class GridWatch:
    """Says when we are in another grid square, but not again and again along its edge."""

    def __init__(self, to_grid, digits=6):
        self.to_grid, self.digits, self.now = to_grid, digits, None

    def update(self, lat, lon):
        d = 0.0004                      # about 40 m
        if len({self.to_grid(lat + a, lon + b, self.digits) for a in (-d, d) for b in (-d, d)}) != 1:
            return None
        g = self.to_grid(lat, lon, self.digits)
        was, self.now = self.now, g
        return g if was is not None and g != was else None


def message(area, what):
    return f"{WORDS[what]} {area['name']}", time.strftime("%H:%M")
