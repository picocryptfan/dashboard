"""Navigation tools: waypoints, GPX track recording, trip computer, anchor, man overboard.
All offline. Waypoints in ~/.local/share/gridsquare/waypoints.json, tracks as GPX in ~/Tracks.
"""
import os
import subprocess
import threading
import time
from datetime import datetime, timezone

import anchor_watch
import geo
import players
import store

DATA = os.path.expanduser("~/.local/share/gridsquare")
WPT = f"{DATA}/waypoints.json"
TRIP = f"{DATA}/trip.json"
TRACKS = os.path.expanduser("~/Tracks")
ALARM_SOUND = "/usr/share/sounds/freedesktop/stereo/alarm-clock-elapsed.oga"
WARN_SOUND = "/usr/share/sounds/freedesktop/stereo/dialog-warning.oga"


def play(sound, repeat=1):
    def go():
        path = sound
        if not os.path.exists(path):            # not every Linux has these sounds: then the anchor alarm's own
            path = anchor_watch.sound_file()
        for _ in range(repeat):
            players.play(path, timeout=30)
    threading.Thread(target=go, daemon=True).start()


def notify(title, body, critical=False):
    try:
        subprocess.Popen(["notify-send", "-a", "Dashboard", "-u", "critical" if critical else "normal",
                          title, body], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:                             # not installed: the page says it anyway
        pass


SURE_M = 25                 # metres: only from a position this good is a speed the fastest one of the trip


class Nav:
    sure_kmh = 0            # the speed a second ago, if the position was good

    def __init__(self, app):
        self.app = app
        test = getattr(app, "testing", False)               # a test picture shows nobody's own places
        self.waypoints = store.read_json(WPT, [], precious=True) if not test else []
        self.trip = store.read_json(TRIP, {}) if not test else {}
        self.trip.setdefault("km", 0.0)
        self.trip.setdefault("moving_s", 0.0)
        self.trip.setdefault("max_kmh", 0.0)
        self.trip.setdefault("start", time.time())
        self.trip.setdefault("odo", 0.0)
        self.last_fix = None
        self.trip_fix = None
        self.recording = False
        self.track = []          # [(lat, lon, ele, ts)] of current recording
        self.track_file, self.track_error = None, False
        self.breaks = set()      # numbers of the points before which the line is broken (a pause, no GPS)
        self.paused, self.leg_n, self.leg_at, self.rec_since, self.notes = False, 1, 0, 0.0, []       # leg_at: its first point
        # the anchor outlives the dashboard: anchor_watch.py guards it, this is only the display
        self.anchor = None if store.READONLY else store.read_json(anchor_watch.ANCHOR, precious=True)
        self.anchor_state = {"state": "ok", "msg": "", "dist_m": None, "silenced": False}
        self.anchor_seen = time.monotonic()      # when the watch last showed it was alive
        self.backup_siren = None
        self.mob = None          # {"lat","lon","ts"}
        self.last_trip_save = 0
        if self.anchor:
            self.start_watch()

    # ------------------------------------------------ waypoints
    def save_waypoints(self):
        store.write_json(WPT, self.waypoints, precious=True, indent=1)

    def add_waypoint(self, lat, lon, name=None, kind="flag"):
        n = len(self.waypoints) + 1
        w = {"name": name or f"WPT {n:03d}", "lat": lat, "lon": lon, "ts": time.time(), "kind": kind,
             "grid": geo.to_grid(lat, lon, 6)}
        self.waypoints.append(w)
        self.save_waypoints()
        return w

    def remove_waypoint(self, w):
        if w in self.waypoints:
            self.waypoints.remove(w)
            self.save_waypoints()

    # ------------------------------------------------ track recording (GPX written incrementally)
    def start_recording(self):
        """True if the track file could be created."""
        self.track, self.breaks, self.notes = [], set(), []
        self.paused, self.leg_n, self.leg_at, self.rec_since = False, 1, 0, time.time()
        self.track_error = False
        self.track_file = f"{TRACKS}/track-{time.strftime('%Y%m%d-%H%M%S')}.gpx"
        try:
            os.makedirs(TRACKS, exist_ok=True)
            with open(self.track_file, "x") as f:
                f.write(self._gpx_head())
                f.write(self._gpx_tail())
        except OSError:
            return False
        self.recording = True
        return True

    def record_on(self, path, paused=False, since=None):
        """Go on with a recording after the dashboard has started again. The track file itself says what was recorded."""
        got = recorded(path)
        if not got:
            return False
        self.track, self.breaks, self.leg_n, self.leg_at, whole = got
        self.track_file, self.track_error, self.paused = path, False, paused
        self.notes = store.read_json(path + ".notes", [])
        self.rec_since = since or (self.track[0][3] if self.track else time.time())
        if whole is not None:               # the power went off while a point was being written
            try:
                with open(path + ".tmp", "w") as f:
                    f.write(whole)
                os.replace(path + ".tmp", path)
            except OSError:
                return False
        self.recording = True
        return True

    def stop_recording(self):
        n, self.recording = len(self.track), False
        self.track, self.breaks = [], set()             # the editor shows it from now on
        return self.track_file, n

    def _gpx_head(self):
        return ('<?xml version="1.0" encoding="UTF-8"?>\n<gpx version="1.1" creator="Dashboard" '
                'xmlns="http://www.topografix.com/GPX/1/1">\n<trk><name>'
                + os.path.basename(self.track_file)[:-4] + '</name><trkseg>\n')

    @staticmethod
    def _gpx_tail():
        return "</trkseg></trk>\n</gpx>\n"

    def pause(self, on):
        """While it is paused nothing is recorded; afterwards a new piece begins."""
        self.paused = on
        if not on:
            self._new_piece()

    def _new_piece(self):
        if self.track and len(self.track) not in self.breaks:
            self.breaks.add(len(self.track))
            self._write("</trkseg><trkseg>\n")

    def new_leg(self):
        """What follows is a leg of its own. False if the last one has only just begun."""
        if len(self.track) - self.leg_at < 2:
            return False
        self.leg_at = len(self.track)
        self.leg_n += 1
        self._write(f"</trkseg></trk>\n<trk><name>Leg {self.leg_n}</name><trkseg>\n")
        if len(self.track) not in self.breaks:
            self._append_point(*self.track[-1])         # it begins where the other one ended
        return True

    def add_note(self, lat, lon, text):
        """Kept beside the track until the recording ends."""
        self.notes.append({"lat": lat, "lon": lon, "text": text, "ts": time.time()})
        store.write_json(self.track_file + ".notes", self.notes)

    def _append_point(self, lat, lon, ele, ts):
        t = datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        line = f'<trkpt lat="{lat:.7f}" lon="{lon:.7f}">' + (f"<ele>{ele:.1f}</ele>" if ele is not None else "") \
            + f"<time>{t}</time></trkpt>\n"
        self._write(line)

    def _write(self, line):
        tail = self._gpx_tail()
        try:
            with open(self.track_file, "r+") as f:
                f.seek(0, os.SEEK_END)
                f.seek(f.tell() - len(tail))
                f.write(line + tail)
                f.truncate()
            self.track_error = False
        except OSError:
            self.track_error = True          # the REC chip turns red

    def track_km(self):
        return sum(geo.dist_bearing(*a[:2], *b[:2])[0] for i, (a, b) in enumerate(zip(self.track, self.track[1:]), 1) if i not in self.breaks)

    def track_pieces(self):
        at = [0, *sorted(self.breaks), len(self.track)]
        return [self.track[a:b] for a, b in zip(at, at[1:]) if b - a > 1]

    # ------------------------------------------------ anchor / MOB
    def start_watch(self):
        """Start the separate anchor watch (or restart it so it picks up a new anchor)."""
        subprocess.Popen(["systemctl", "--user", "restart", "anchor-watch.service"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def drop_anchor(self, lat, lon, radius_m, by="device"):
        """True if the anchor watch has been set."""
        a = {"lat": lat, "lon": lon, "radius_m": radius_m, "from": by, "ts": time.time()}
        if not store.write_json(anchor_watch.ANCHOR, a, precious=True):
            return False
        self.anchor = a
        self.anchor_seen = time.monotonic()
        self.anchor_state = {"state": "ok", "msg": "", "dist_m": 0.0, "silenced": False}
        if not store.READONLY:
            self.start_watch()
        return True

    def raise_anchor(self):
        if not store.READONLY:
            try:
                os.unlink(anchor_watch.ANCHOR)       # the watch sees this and ends
            except FileNotFoundError:
                pass
        self.anchor = None
        self.check_anchor()

    def check_anchor(self):
        """Every second: read what the watch says. If the watch itself has gone quiet, sound the alarm here."""
        dead = False
        if self.anchor and not store.READONLY:
            now = time.monotonic()
            st = store.read_json(anchor_watch.STATUS)
            if st and 0 <= now - st.get("at", 0) < 5:
                self.anchor_seen = now
                self.anchor_state = st
            dead = now - self.anchor_seen > 10
            if dead:
                self.anchor_state = {"state": "dead", "dist_m": None, "silenced": anchor_watch.silenced(now),
                                     "msg": "The anchor watch program has stopped. Trying to start it again."}
                if now - getattr(self, "watch_kicked", 0) > 15:
                    self.watch_kicked = now
                    self.start_watch()
        if dead and not self.anchor_state["silenced"]:
            if not self.backup_siren:
                self.backup_siren = anchor_watch.Siren()
                self.backup_siren.start()
            self.backup_siren.on.set()
        elif self.backup_siren:
            self.backup_siren.on.clear()

    @property
    def anchor_alarm(self):
        return bool(self.anchor) and self.anchor_state["state"] != "ok"

    def man_overboard(self):
        """Mark the last real GPS position (never a simulated one). Returns None if there has never been one."""
        if not self.last_fix:
            return None
        lat, lon, ts = self.last_fix
        self.mob = {"lat": lat, "lon": lon, "ts": time.time(), "fix_age": time.time() - ts}
        self.add_waypoint(lat, lon, name="MOB " + time.strftime("%H:%M:%S"), kind="mob")
        play(ALARM_SOUND, 2)
        return self.mob

    def clear_mob(self):
        self.mob = None

    # ------------------------------------------------ GPS fix hook (GTK thread)
    def on_fix(self, lat, lon, speed, alt, rough=False, acc=None):
        """A real position from the receiver (the simulator never calls this). rough: it may be far off, so it doesn't count as movement.
        acc: how far off, in metres. The first seconds of a weak position come with any speed at all."""
        now = time.time()
        kmh = (speed or 0) * 3.6
        self.last_fix = (lat, lon, now)
        if rough:
            self.trip_fix, self.sure_kmh = None, 0
            return
        if self.trip_fix and 0 <= now - self.trip_fix[2] < 0.9:         # once a second is enough for the rest
            return
        if self.trip_fix:
            plat, plon, pts = self.trip_fix
            d = geo.dist_bearing(plat, plon, lat, lon)[0]
            dt = now - pts
            # count distance only when actually moving (filters GPS jitter while parked)
            if kmh > 3 and d < 0.5 * max(dt, 1) and dt < 120:
                self.trip["km"] += d
                self.trip["odo"] += d
                self.trip["moving_s"] += dt
            sure = kmh if (acc or 0) <= SURE_M and dt < 5 else 0
            self.trip["max_kmh"] = max(self.trip["max_kmh"], min(sure, self.sure_kmh))      # two in a row, or it was a slip of the receiver
            self.sure_kmh = sure
        self.trip_fix = self.last_fix
        if self.recording and not self.paused:
            last = self.track[-1] if self.track else None
            if last and now - last[3] > 300:            # no position for minutes: we don't know the way between
                self._new_piece()
            if not last or geo.dist_bearing(last[0], last[1], lat, lon)[0] > 0.01 or now - last[3] > 60:
                self.track.append((lat, lon, alt, now))
                self._append_point(lat, lon, alt, now)
        if now - self.last_trip_save > 60:
            self.last_trip_save = now
            self.save_trip()

    def reset_trip(self):
        odo = self.trip.get("odo", 0.0)
        self.trip = {"km": 0.0, "moving_s": 0.0, "max_kmh": 0.0, "start": time.time(), "odo": odo}
        self.save_trip()

    def save_trip(self):
        store.write_json(TRIP, self.trip)

    def avg_kmh(self):
        return self.trip["km"] / (self.trip["moving_s"] / 3600) if self.trip["moving_s"] > 60 else 0.0


def recorded(path):
    """What a recording's own file holds: (points, numbers of the points before which the line is broken, leg number, first
    point of that leg, the file's text if it had to be repaired or None). None if it isn't there."""
    import re
    import xml.etree.ElementTree as ET
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            text = f.read()
    except OSError:
        return None
    whole = None
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        end = max(text.rfind("</trkpt>\n") + 9, text.rfind("<trkseg>\n") + 9)      # up to the last thing that is complete
        if end < 9 or "<trk>" not in text:
            return None
        whole = text[:end] + Nav._gpx_tail()
        whole = re.sub(r"</trkseg></trk>\s*</trkseg></trk>", "</trkseg></trk>", whole)
        try:
            root = ET.fromstring(whole)
        except ET.ParseError:
            return None
    ns = root.tag.split("}")[0] + "}" if root.tag.startswith("{") else ""
    pts, breaks, n, leg_at = [], set(), 0, 0
    for trk in root.iterfind(f"{ns}trk"):
        n, leg_at = n + 1, len(pts)
        for k, seg in enumerate(trk.iterfind(f"{ns}trkseg")):
            first = True
            for p in seg.iterfind(f"{ns}trkpt"):
                ele, t = p.find(f"{ns}ele"), p.find(f"{ns}time")
                try:
                    ts = datetime.strptime(t.text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()
                    here = float(p.get("lat")), float(p.get("lon")), float(ele.text) if ele is not None else None, ts
                except (AttributeError, TypeError, ValueError):
                    continue
                if first:
                    first = False
                    if pts and k == 0 and here[:2] == pts[-1][:2]:       # a leg begins with the last point of the one before
                        continue
                    if pts:
                        breaks.add(len(pts))
                pts.append(here)
    return (pts, breaks, max(1, n), leg_at, whole) if n else None


# ------------------------------------------------------------------ GPX trails to follow
def list_gpx():
    """GPX files the user can follow: ~/Tracks plus ~/Downloads and ~/Documents."""
    out = []
    for d in (TRACKS, os.path.expanduser("~/Downloads"), os.path.expanduser("~/Documents")):
        try:
            for f in os.listdir(d):
                if f.lower().endswith(".gpx"):
                    p = os.path.join(d, f)
                    out.append((os.path.getmtime(p), p))
        except OSError:
            pass
    return [p for _, p in sorted(out, reverse=True)]


def read_gpx(path):
    """Track/route points from a GPX file: dict(name, pts=[(lat, lon, ele|None)])."""
    import xml.etree.ElementTree as ET
    try:
        root = ET.parse(path).getroot()
    except Exception:
        return None
    ns = root.tag.split("}")[0] + "}" if root.tag.startswith("{") else ""
    name = None
    for t in ("trk", "rte", "metadata"):
        el = root.find(f"{ns}{t}/{ns}name")
        if el is not None and el.text:
            name = el.text.strip()
            break
    pts = []
    for tag in ("trk/" + ns + "trkseg/" + ns + "trkpt", "rte/" + ns + "rtept"):
        for p in root.iterfind(f"{ns}{tag}"):
            try:
                ele = p.find(f"{ns}ele")
                pts.append((float(p.get("lat")), float(p.get("lon")),
                            float(ele.text) if ele is not None and ele.text else None))
            except (TypeError, ValueError):
                pass
        if pts:
            break
    if len(pts) < 2:
        return None
    return {"name": name or os.path.splitext(os.path.basename(path))[0], "pts": pts, "path": path}


class TrailFollow:
    """Follow a GPX trail: progress, distance off-trail, distance/climb remaining."""

    def __init__(self, trail, reverse=False):
        pts = list(reversed(trail["pts"])) if reverse else list(trail["pts"])
        self.name = trail["name"]
        self.pts = [(p[0], p[1]) for p in pts]
        self.ele = [p[2] for p in pts]
        self.cum = [0.0]           # metres
        for i in range(1, len(self.pts)):
            self.cum.append(self.cum[-1] + geo.dist_bearing(*self.pts[i - 1], *self.pts[i])[0] * 1000)
        self.km = self.cum[-1] / 1000
        self.far = None           # how far along we are, metres; None until the first position
        self.off_since = None
        self.alarmed = False

    def update(self, me):
        """Returns dict(off_m, idx, left_km, brg_back, done) for position me."""
        found = (1e9, 0, 0.0)
        if self.far is not None:            # normally we're on this stretch or a bit further on
            found = geo.ahead_on_path(self.pts, self.cum, me, self.far)
        if found[0] > 40:                   # first position, walking back, or a shortcut: search everything
            found = min(found, geo.on_path(self.pts, me, slack_m=30))
        off, i, t = found
        along = self.cum[i] + (self.cum[i + 1] - self.cum[i]) * t
        self.far = along if found[0] > 40 or self.far is None else max(self.far, along)
        a, b = self.pts[i], self.pts[i + 1]
        near = (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)
        brg = geo.dist_bearing(*me, *(near if off > 20 else b))[1]    # off the trail: shortest way back to it
        climb = 0.0
        prev = None
        for e in self.ele[i + 1:]:
            if e is None:
                continue
            if prev is not None and e > prev:
                climb += e - prev
            prev = e
        return {"off_m": off, "idx": i, "left_km": self.km - along / 1000, "brg": brg,
                "climb_left": climb if any(e is not None for e in self.ele) else None,
                "done": self.km * 1000 - along < 30}
