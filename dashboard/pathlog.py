"""The path we took, kept on this tablet only (never in the backup), so there is always a way back.
Points are gathered and written every half minute; anything older than a month is removed."""
import os
import sqlite3
import threading
import time

import store
from geo import dist_bearing

FILE = os.path.expanduser("~/.local/share/gridsquare/path.db")
KEEP_DAYS = 30
GAP_S, GAP_KM = 900, 2          # after this the line is broken: we don't know what was between
STOP_S = 4 * 3600               # a stop this long ends a trip


class Trace:
    def __init__(self, path=FILE):
        self.path = path
        self.lock = threading.Lock()
        self.new = []
        self.last = None
        self.recent = []            # today's points for the map: (lat, lon, ele, ts)
        self.write_at = time.monotonic()
        self.failed = False
        try:
            with self.open() as db:
                if not store.READONLY:
                    db.execute("DELETE FROM p WHERE ts < ?", (time.time() - KEEP_DAYS * 86400,))
                self.recent = db.execute("SELECT lat, lon, ele, ts FROM p WHERE ts > ? ORDER BY ts",
                                         (time.time() - 86400,)).fetchall()
        except sqlite3.Error:
            self.failed = True
        self.pieces = split(self.recent, short=True)        # the same in unbroken lines, kept up to date
        if self.recent:
            self.last = self.recent[-1]

    def open(self):
        if store.READONLY:
            return sqlite3.connect(f"file:{self.path}?mode=ro", uri=True) if os.path.exists(self.path) else self.make(":memory:")
        return self.make(self.path)

    @staticmethod
    def make(path):
        db = sqlite3.connect(path, timeout=10)
        db.execute("CREATE TABLE IF NOT EXISTS p (ts REAL PRIMARY KEY, lat REAL, lon REAL, ele REAL)")
        return db

    def add(self, lat, lon, ele, acc, now):
        """A real position that can be trusted. Kept only when we really moved."""
        if self.last:
            moved = dist_bearing(self.last[0], self.last[1], lat, lon)[0] * 1000
            if moved < max(10, min(acc or 10, 40)) or now <= self.last[3]:
                return False
        self.last = (lat, lon, ele, now)
        self.recent.append(self.last)
        split([self.last], self.pieces, short=True)
        if self.recent[0][3] < now - 86400 - 600:           # not at every point: that means going through all of them
            self.recent = [r for r in self.recent if r[3] >= now - 86400]
            self.pieces = split(self.recent, short=True)
        self.new.append(self.last)
        if time.monotonic() - self.write_at > 30:
            self.write_at = time.monotonic()
            threading.Thread(target=self.flush, daemon=True).start()
        return True

    def flush(self):
        with self.lock:
            rows, self.new = self.new, []
            if not rows or store.READONLY:
                return
            try:
                with self.open() as db:
                    db.executemany("INSERT OR IGNORE INTO p (lat, lon, ele, ts) VALUES (?, ?, ?, ?)", rows)
                self.failed = False
            except sqlite3.Error:
                self.new = rows + self.new
                self.failed = True

    def erase(self):
        with self.lock:
            self.new, self.recent, self.pieces, self.last = [], [], [], None
            if not store.READONLY:
                db = self.open()
                with db:
                    db.execute("DELETE FROM p")
                db.execute("VACUUM")

    def lines(self):
        """Today's path in unbroken pieces, for the map."""
        return [p for p in self.pieces if len(p) > 1]

    def trip(self):
        """The way we came since the last long stop: {name, pts}, or None if there isn't one."""
        self.flush()
        try:
            with self.open() as db:
                rows = db.execute("SELECT lat, lon, ele, ts FROM p WHERE ts > ? ORDER BY ts DESC",
                                  (time.time() - 3 * 86400,)).fetchall()
        except sqlite3.Error:
            rows = self.recent[::-1]
        pts = rows[:1]
        for r in rows[1:]:
            if pts[-1][3] - r[3] > STOP_S:
                break
            pts.append(r)
        if len(pts) < 3:
            return None
        pts.reverse()
        return {"name": "Way back, since " + time.strftime("%a %H:%M", time.localtime(pts[0][3])), "pts": pts}


def split(rows, out=None, short=False):
    """Points in unbroken lines. out: lines that these points continue. short: also a line of one point, which may still grow."""
    out = [] if out is None else out
    for r in rows:
        if out:
            q = out[-1][-1]
            late = r[3] - q[3] > GAP_S
            # two points of a path are nearly always close together: then there is nothing to work out
            if (late or abs(r[0] - q[0]) > 0.005 or abs(r[1] - q[1]) > 0.005) and dist_bearing(q[0], q[1], r[0], r[1])[0] > (0.2 if late else GAP_KM):
                out.append([])
        else:
            out.append([])
        out[-1].append(r)
    return out if short else [p for p in out if len(p) > 1]
