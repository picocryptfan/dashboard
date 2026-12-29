"""The tablet's motion sensors as a helper for the GPS: knows when we stand still, bridges short gaps such as tunnels, and
learns the compass error of the vehicle. Whatever it works out is only for the screen and the directions, never for alarms or tracks."""
import glob
import math
import os
import threading
import time

import numpy as np

from geo import destination
from roadsnap import turn


class Motion(threading.Thread):
    """Reads gyroscope and accelerometer. yaw: how far we have turned (degrees, sign unknown); quiet_s: how long nothing moved."""

    def __init__(self):
        super().__init__(daemon=True)
        self.yaw = 0.0
        self.quiet_since = None
        self.rate_dps = 0.0
        self.works = False
        self.turning = False        # the app wants the gyroscope (it costs a little power)
        self.g = None
        self.shakes = []

    @property
    def shake(self):
        return sum(self.shakes) / max(1, len(self.shakes))

    @property
    def quiet_s(self):
        return time.monotonic() - self.quiet_since if self.quiet_since else 0.0

    def open(self):
        """The sensors get new numbers after every sleep."""
        fds = {}
        for d in sorted(glob.glob("/sys/bus/iio/devices/iio:device*")):
            try:
                with open(f"{d}/name") as f:
                    kind = {"gyro_3d": "anglvel", "accel_3d": "accel"}.get(f.read().strip())
                if kind and kind not in fds:
                    with open(f"{d}/in_{kind}_scale") as f:
                        scale = float(f.read())
                    fds[kind] = (scale, [os.open(f"{d}/in_{kind}_{a}_raw", os.O_RDONLY) for a in "xyz"])
            except (OSError, ValueError):
                pass
        return fds

    @staticmethod
    def read(what):
        scale, fds = what
        return [int(os.pread(f, 32, 0)) * scale for f in fds]

    def sample(self, now, dt, acc, gyro):
        """acc in m/s2, gyro in rad/s (or None), dt since the last one."""
        self.g = acc if self.g is None else [g + 0.05 * (a - g) for g, a in zip(self.g, acc)]
        n = math.hypot(*self.g) or 1.0
        shake = math.hypot(*(a - g for a, g in zip(acc, self.g)))
        self.shakes = self.shakes[-15:] + [shake]
        if gyro:
            self.rate_dps = math.degrees(sum(w * g for w, g in zip(gyro, self.g)) / n)      # around the vertical
            if 0 < dt < 1:
                self.yaw += self.rate_dps * dt
        # lying on a table with the fan running it measures 0.2, walking gives 1 to 3 (m/s2); the gyroscope drifts by 0.8
        calm = len(self.shakes) > 8 and self.shake < 0.5 and shake < 1.5 and abs(self.rate_dps) < 2.5
        self.quiet_since = (self.quiet_since or now) if calm else None

    def run(self):
        fds, last = {}, 0.0
        while True:
            try:
                if "accel" not in fds:
                    fds = self.open()
                    if "accel" not in fds:
                        self.works = False
                        time.sleep(30)
                        continue
                gyro = self.read(fds["anglvel"]) if self.turning and "anglvel" in fds else None
                acc = self.read(fds["accel"])
                now = time.monotonic()
                self.sample(now, now - last, acc, gyro)
                last, self.works = now, True
                time.sleep(0.05 if self.turning else 0.25)
            except (OSError, ValueError):               # the tablet slept
                for _, group in fds.values():
                    for f in group:
                        try:
                            os.close(f)
                        except OSError:
                            pass
                fds, self.works, self.quiet_since = {}, False, None
                time.sleep(2)


class Bridge:
    """Estimates where a vehicle is while the GPS is silent: same speed, turning as the gyroscope says.
    It first learns from driving which way round and how strongly the gyroscope counts."""

    def __init__(self):
        self.S = np.zeros((2, 2))           # for: course change = gain * gyro change + drift * time
        self.v = np.zeros(2)
        self.ref = None                     # (now, course, yaw) to compare with
        self.last = None                    # last good fix: (now, lat, lon, speed, course, acc, yaw)
        self.est = None

    @property
    def gain_drift(self):
        """(gain, drift in degrees a second), or None until enough turns were seen."""
        if self.S[0, 0] < 1200:             # about two street corners
            return None
        g, b = np.linalg.solve(self.S + np.diag([1.0, 5.0]), self.v)
        return (float(g), float(b)) if 0.75 < abs(g) < 1.25 and abs(b) < 3 else None

    def fix(self, now, lat, lon, speed, course, acc, yaw):
        self.est = None
        if speed is None or course is None:
            self.last = self.ref = None
            return
        self.last = (now, lat, lon, speed, course, acc or 10, yaw)
        if speed < 4:
            self.ref = None
        elif self.ref is None or now - self.ref[0] > 3:
            self.ref = (now, course, yaw)
        elif now - self.ref[0] >= 0.95:
            dt, dc, dy = now - self.ref[0], turn(self.ref[1], course), yaw - self.ref[2]
            if abs(dc) < 60 and abs(dy) < 60:
                x = np.array([dy, dt])
                self.S = self.S * 0.9995 + np.outer(x, x)
                self.v = self.v * 0.9995 + x * dc
            self.ref = (now, course, yaw)

    def estimate(self, now, yaw, tunnel=False):
        """(lat, lon, course, uncertainty in metres), or None when there is no gap or it has become a guess."""
        if not self.last:
            return None
        t0, lat, lon, speed, course, acc, yaw0 = self.last
        age = now - t0
        if age < 2.5 or speed < 4 or age > (240 if tunnel else 60):
            return None
        if self.est is None:
            self.est = [t0, lat, lon, course, 0.0, yaw0]
        e = self.est
        k = self.gain_drift
        while now - e[0] > 0.01:
            dt = min(now - e[0], 0.5)
            part = dt / (now - e[0])
            dy = (yaw - e[5]) * part
            if k:
                e[3] = (e[3] + k[0] * dy + k[1] * dt) % 360
            e[1], e[2] = destination(e[1], e[2], e[3], speed * dt / 1000)[:2]
            e[4] += speed * dt
            e[0] += dt
            e[5] += dy
        err = acc + e[4] * (0.10 if k else 0.25)
        return (e[1], e[2], e[3], err) if err < (600 if tunnel else 250) else None


    def settle(self, lat, lon, heading):
        """The road map says where across the road we are, and which way it goes."""
        if self.est:
            self.est[1], self.est[2] = lat, lon
            self.est[3] = (self.est[3] + 0.3 * turn(self.est[3], heading)) % 360


class Still:
    """While the sensors say nothing moves, the shown position settles instead of wandering."""

    def __init__(self):
        self.n, self.lat, self.lon, self.away = 0, 0.0, 0.0, 0

    def place(self, lat, lon, acc, speed, quiet_s):
        """(lat, lon) to show, or None to show the real one."""
        if quiet_s < 3 or (speed or 0) > 0.6:
            self.n = self.away = 0
            return None
        if self.n:
            off = math.hypot((lat - self.lat) * 111_320, (lon - self.lon) * 111_320 * math.cos(math.radians(lat)))
            self.away = self.away + 1 if off > max(15, 1.5 * (acc or 10)) else 0
            if self.away > 5:                       # the GPS insists: it knows better
                self.n = self.away = 0
        self.n = min(self.n + 1, 300)
        self.lat += (lat - self.lat) / self.n
        self.lon += (lon - self.lon) / self.n
        return self.lat, self.lon


class Deviation:
    """The compass error for each heading, learned by comparing with the GPS course while driving straight.
    The classic form for a vehicle: a fixed part plus parts that follow the heading once and twice around."""

    def __init__(self, bins=None):
        ok = isinstance(bins, list) and len(bins) == 24 and all(isinstance(b, list) and len(b) == 3 for b in bins)
        self.bins = [list(b) for b in bins] if ok else [[0.0, 0.0, 0.0] for _ in range(24)]      # sum of sin, cos, weight
        self.odd = 0
        self.fit = None
        self.solve()

    def solve(self):
        used = [(math.radians(i * 15 + 7.5), s, c, w) for i, (s, c, w) in enumerate(self.bins) if w >= 3]
        self.fit = None
        if sum(w for *_, w in used) < 20:
            return
        mid = math.degrees(math.atan2(sum(s for _, s, _, _ in used), sum(c for _, _, c, _ in used)))
        rows, y, W = [], [], []
        for h, s, c, w in used:
            rows.append([1, math.sin(h), math.cos(h), math.sin(2 * h), math.cos(2 * h)])
            y.append(turn(mid, math.degrees(math.atan2(s, c))))
            W.append(min(w, 20))
        A, W = np.array(rows), np.array(W)
        # parts that few headings speak for stay small
        prior = np.diag([0.01, 1.0, 1.0, 6.0, 6.0]) * 2
        self.fit = mid, np.linalg.solve(A.T @ (A * W[:, None]) + prior, A.T @ (W * np.array(y)))

    def correction(self, heading):
        """Degrees to add to the compass at this heading, or None if not learned yet."""
        if not self.fit:
            return None
        h = math.radians(heading)
        return turn(0, self.fit[0] + float(np.dot(self.fit[1], [1, math.sin(h), math.cos(h), math.sin(2 * h), math.cos(2 * h)])))

    def learn(self, heading, course):
        """One second of driving straight. True when the learned table changed enough to be saved."""
        err = turn(heading, course)
        known = self.correction(heading)
        if known is not None and abs(turn(known, err)) > 25:
            self.odd += 1
            if self.odd < 15:
                return False
            self.__init__()                         # the tablet sits differently now: start afresh
        self.odd = 0
        b = self.bins[int(heading // 15) % 24]
        if b[2] >= 60:                              # recent driving counts more
            b[:] = [x * 0.98 for x in b]
        b[0] += math.sin(math.radians(err))
        b[1] += math.cos(math.radians(err))
        b[2] += 1
        self.solve()
        return int(b[2]) % 5 == 0

    def headings(self):
        """How many of the eight main directions are known."""
        return len({((i * 15 + 7.5) // 45) for i, b in enumerate(self.bins) if b[2] >= 3})
