"""While the map follows us it glides: the GPS tells five times a second where we are, and in between the map goes on at our
speed. Every new position only bends that movement a little, so nothing jumps. The graphics chip moves the finished pictures."""
import math
import time

import blackbox

PULL_S = 0.35                   # an error is made good within about this time
TURN_S = 0.45                   # and the map turns into a new course within this
OLD_S = 1.6                     # without a new position for so long: stand still
JUMP_M = 80                     # further off than this: there at once
FPS = 30, 15                    # pictures a second: plugged in, on battery (30 cost about 2 W)


class Glide:
    def __init__(self, map_):
        self.map = map_
        self.ticker = None
        self.fix = None                 # (time, lat, lon, m/s, course)
        self.at = None                  # where the map shows us now
        self.turn_to = None
        self.last = 0.0
        self.gaps, self.noted = [], 0.0         # from picture to picture, for the trip log

    @property
    def on(self):
        return self.ticker is not None

    def wanted(self):
        app = self.map.app
        return not app.saver and app.follow and app.moving() and not app.gps_lost and self.map.get_mapped() and app.state.get("smooth", True) not in (False, "false")

    def new_fix(self, lat, lon, speed, course):
        self.fix = time.monotonic(), lat, lon, speed, course
        if not self.on:
            self.at = lat, lon
            self.last = self.fix[0]
            self.ticker = self.map.add_tick_callback(self.tick)

    def stop(self):
        if self.on:
            self.map.remove_tick_callback(self.ticker)
            self.ticker = None
        self.at = None

    def tick(self, _widget, _clock):
        now = time.monotonic()
        dt = now - self.last
        if dt < 1 / FPS[bool(self.map.app.on_battery)] - 0.004:
            return True
        if not self.wanted() or now - self.fix[0] > OLD_S:
            self.ticker = self.at = None
            return False
        self.last = now
        self.step(now, min(dt, 0.25))
        self.gaps.append(dt)
        if now - self.noted > 30:
            if len(self.gaps) > 100:
                g = sorted(self.gaps)
                blackbox.note("glide", fps=round(len(g) / sum(g), 1), late=sum(x > 0.1 for x in g), longest=round(g[-1], 2))
            self.gaps, self.noted = [], now
        return True

    def step(self, now, dt):
        t, lat, lon, speed, course = self.fix
        k = 111320 * math.cos(math.radians(lat))
        north, east = speed * math.cos(math.radians(course)), speed * math.sin(math.radians(course))
        ahead = now - t
        want = lat + north * ahead / 111320, lon + east * ahead / k
        a, b = self.at
        off = math.hypot((want[0] - a) * 111320, (want[1] - b) * k)
        if off > JUMP_M:
            self.at = want
        else:
            pull = 1 - math.exp(-dt / PULL_S)
            a, b = a + north * dt / 111320, b + east * dt / k
            self.at = a + (want[0] - a) * pull, b + (want[1] - b) * pull
        if self.turn_to is not None:
            by = (self.turn_to - self.map.rot + 180) % 360 - 180
            if abs(by) > 0.05:
                self.map.rot = (self.map.rot + by * (1 - math.exp(-dt / TURN_S))) % 360 or 0.01
                self.map.names_lean()
        self.map.set_center(*self.at)
