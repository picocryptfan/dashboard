"""The screen follows the light around it, and learns: whoever sets another brightness gets that one at such light from then on.

Runs beside the dashboard (auto-light.service). In place of the desktop's own automatic, which learned from one dim night that the screen has to
be black in a room by day. Here there is a least brightness for every light, so that can't happen."""
import collections
import glob
import json
import math
import os
import statistics
import subprocess
import time

HOME = os.path.expanduser("~")
LEARNED = f"{HOME}/.config/truck-dashboard-light.json"
SETTINGS, STATE, NIGHT = f"{HOME}/.config/truck-dashboard.json", f"{HOME}/.config/gridsquare.json", f"{HOME}/.cache/night-mode.state"
LUX = (0, 3, 10, 30, 100, 300, 1000, 5000, 20000)
START = (10, 15, 25, 40, 60, 75, 90, 100, 100)          # %, before anything was learned
LEAST = (3, 5, 8, 18, 35, 45, 60, 80, 90)               # % that learning never goes below
EVERY = 2.0                                             # s between two looks
STEP = 7                                                # smaller differences aren't worth a change


def scale(lux):
    return math.log10(max(0.0, lux) + 1)


def between(points, lux):
    x, xs = scale(lux), [scale(v) for v in LUX]
    for i in range(len(xs) - 1):
        if x <= xs[i + 1]:
            k = max(0.0, (x - xs[i]) / (xs[i + 1] - xs[i]))
            return points[i] + k * (points[i + 1] - points[i])
    return float(points[-1])


def learn(points, lux, wanted):
    """The curve with `wanted` % at this light: the points nearby go along, the further away the less, and more light never means a darker screen."""
    change, x = wanted - between(points, lux), scale(lux)
    out = [p + change * max(0.0, 1 - max(0.0, abs(scale(v) - x) - 0.3) / 0.8) for v, p in zip(LUX, points)]
    out = [min(100.0, max(least, p)) for least, p in zip(LEAST, out)]
    near = min(range(len(LUX)), key=lambda i: abs(scale(LUX[i]) - x))
    for i in range(near + 1, len(out)):
        out[i] = max(out[i], out[i - 1])
    for i in range(near - 1, -1, -1):
        out[i] = min(out[i], out[i + 1])
    return out


class Follower:
    """look() is told the light, the brightness and the time, and says which brightness to go to, or None. No screen or sensor here: easy to test."""

    def __init__(self, points=None):
        self.points = list(points or START)
        self.seen = collections.deque(maxlen=5)
        self.ours = None                    # what we set last
        self.theirs = None                  # another value that was found, and since when
        self.held = None                    # the light at which somebody chose a brightness that the curve doesn't have
        self.off_since = None               # how long the screen has been away from where it belongs
        self.rest_until = 0.0
        self.learned = False

    def pause(self, now):
        """The night key or battery saver has the screen: nothing is changed and nothing learned, and not at once afterwards either."""
        self.ours = self.theirs = self.off_since = self.held = None
        self.rest_until = now + 10

    def look(self, lux, bright, now):
        self.seen.append(lux)
        if now < self.rest_until or len(self.seen) < 3:
            return None
        light = statistics.median(self.seen)
        if self.ours is not None and abs(bright - self.ours) > 1.5:
            if not self.theirs or abs(self.theirs[0] - bright) > 1.5:
                self.theirs = bright, now                       # a finger on the slider? wait until it rests
            elif now - self.theirs[1] >= 2 * EVERY - 0.1:
                self.points = learn(self.points, light, bright)
                self.ours, self.theirs, self.off_since, self.learned = bright, None, None, True
                self.held = light
            return None
        self.theirs = None
        if self.held is not None:
            if abs(scale(light) - scale(self.held)) < 0.35:     # still much the same light: what they chose stays
                return None
            self.held = None
        want = round(between(self.points, light))
        if self.ours is None:
            self.ours = bright
        if abs(want - bright) < STEP and not (want in (0, 100) and want != round(bright)):
            self.off_since = None
            return None
        self.off_since = self.off_since if self.off_since is not None else now
        if now - self.off_since < (3 if want > bright else 12):      # brighter soon, darker only when it stays dark: a bridge, a hand
            return None
        self.off_since, self.ours = None, float(want)
        return want


# ---------------------------------------------------------------------------- the device
class Screen:
    NAME, ROOT = "org.kde.ScreenBrightness", "/org/kde/ScreenBrightness"

    def __init__(self):
        from gi.repository import Gio, GLib
        self.Gio, self.GLib = Gio, GLib
        self.bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        self.path = None

    def call(self, path, iface, method, args):
        return self.bus.call_sync(self.NAME, path, iface, method, args, None, self.Gio.DBusCallFlags.NONE, 3000, None)

    def get(self, path, iface, name):
        return self.call(path, "org.freedesktop.DBus.Properties", "Get", self.GLib.Variant("(ss)", (iface, name))).unpack()[0]

    def now(self):
        """% or None. The screen's number can change when another one is plugged in."""
        for again in (False, True):
            try:
                if not self.path:
                    paths = [f"{self.ROOT}/{n}" for n in self.get(self.ROOT, self.NAME, "DisplaysDBusNames")]
                    self.path = next((p for p in paths if self.get(p, self.NAME + ".Display", "IsInternal")), None)
                    if not self.path:
                        return None
                    self.most = self.get(self.path, self.NAME + ".Display", "MaxBrightness") or 10000
                return self.get(self.path, self.NAME + ".Display", "Brightness") * 100 / self.most
            except self.GLib.Error:
                self.path = None
        return None

    def go(self, a, b):
        """In small steps, so that the eye doesn't notice."""
        n = max(1, min(20, round(abs(b - a) / 2)))
        for i in range(1, n + 1):
            try:
                self.call(self.path, self.NAME + ".Display", "SetBrightness", self.GLib.Variant("(iu)", (round((a + (b - a) * i / n) * self.most / 100), 1)))
            except self.GLib.Error:
                return
            time.sleep(0.05)


def sensor():
    for name in sorted(glob.glob("/sys/bus/iio/devices/iio:device*/name")):
        d = os.path.dirname(name)
        if number(name, str) == "als" or os.path.exists(f"{d}/in_illuminance_raw"):
            if number(f"{d}/in_illuminance_raw") is not None:
                return d
    return None


def number(path, kind=float):
    try:
        with open(path) as f:
            return kind(f.read().strip())
    except (OSError, ValueError):
        return None


class Told:
    """A value out of a settings file, read again only when the file changed."""

    def __init__(self, path, key, usual):
        self.path, self.key, self.value, self.made = path, key, usual, None

    def __call__(self):
        try:
            made = os.stat(self.path).st_mtime_ns
            if made != self.made:
                with open(self.path) as f:
                    self.value = json.load(f).get(self.key, self.value if self.made is None else None)
                self.made = made
        except (OSError, ValueError, AttributeError):
            pass
        return self.value


def load():
    try:
        with open(LEARNED) as f:
            p = [float(v) for v in json.load(f)["points"]]
        return p if len(p) == len(LUX) and p == sorted(p) and all(a <= v <= 100 for a, v in zip(LEAST, p)) else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def save(points):
    with open(LEARNED + ".part", "w") as f:
        json.dump({"lux": LUX, "points": [round(p, 1) for p in points]}, f)
    os.replace(LEARNED + ".part", LEARNED)


def main():
    d = sensor()
    if not d:
        print("no light sensor here")
        return
    size, zero = number(f"{d}/in_illuminance_scale") or 1.0, number(f"{d}/in_illuminance_offset") or 0.0
    subprocess.run(["kscreen-doctor", "output.eDP-1.autoBrightness.disable"], capture_output=True, timeout=20, check=False)       # two would quarrel
    screen, f = Screen(), Follower(load())
    on, saver = Told(SETTINGS, "auto_light", True), Told(STATE, "saver", False)
    while True:
        now, raw, bright = time.monotonic(), number(f"{d}/in_illuminance_raw"), None
        if on() is False or saver() or os.path.exists(NIGHT):
            f.pause(now)
        elif raw is not None:
            bright = screen.now()
        if bright is not None:
            to = f.look((raw + zero) * size, bright, now)
            if to is not None:
                print(f"{(raw + zero) * size:.0f} lux: {bright:.0f} to {to} %", flush=True)
                screen.go(bright, to)
            if f.learned:
                f.learned = False
                save(f.points)
                print(f"learned {bright:.0f} % at {(raw + zero) * size:.0f} lux", flush=True)
        time.sleep(EVERY)


if __name__ == "__main__":
    main()
