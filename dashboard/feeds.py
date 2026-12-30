"""Live data feeds for the Dashboard.
Local (offline) first; online sources fill in when there is internet.
  aircraft : readsb JSON (RTL-SDR)  | adsb.lol (online, no key)
  ships    : NMEA AIS on UDP 10111   | Open Waters AIS (online, free, needs a contact in Settings)
  spots    : PSK Reporter query, POTA activator spots (online)
  tides    : CHS IWLS predictions (online, cached 7 days for offline)
  tiles    : OSM street, OpenSeaMap seamarks, ECCC radar/lightning (online, disk cached)
  routing  : OSM Scout Server (offline, local)
  rig      : hamlib rigctld (local)
"""
import json
import os
import queue
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone

from gi.repository import GLib

import battery
import doors
import lastheard
import store
import bigtiles
import glob
import satellite
from geo import km_apart

HOME = os.path.expanduser("~")
CACHE = f"{HOME}/.cache/gridsquare"


def http(url, timeout=20, data=None, headers=None):
    h = {"User-Agent": store.UA}
    h.update(headers or {})
    req = urllib.request.Request(url, data=data, headers=h)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


class Online:
    """Is there internet? Checked in the background, so asking never holds up the screen."""
    state = False
    known = threading.Event()
    start = threading.Lock()

    @classmethod
    def ok(cls):
        if cls.start.acquire(blocking=False):        # first call: never released, so there is one checker
            threading.Thread(target=cls._check, daemon=True).start()
        if threading.current_thread() is not threading.main_thread():
            cls.known.wait(5)                        # background jobs can wait for the first answer
        return cls.state

    @classmethod
    def _check(cls):
        while True:
            try:
                socket.create_connection(("1.1.1.1", 443), timeout=4).close()
                cls.state = True
            except OSError:
                cls.state = False
            cls.known.set()
            time.sleep(30 if cls.state else 10)


# ------------------------------------------------------------------ online raster tiles
CHS_WMS = ("https://egisp.dfo-mpo.gc.ca/arcgis/rest/services/chs/ENC_MaritimeChartService/MapServer/"
           "exts/MaritimeChartService/WMSServer")
NOAA_WMS = "https://gis.charttools.noaa.gov/arcgis/rest/services/MCS/NOAAChartDisplay/MapServer/exts/MaritimeChartService/WMSServer"


def _limits(shallow, safe, deep):
    """Asks a chart server for a new colour at these depths (m)."""
    return "&DISPLAY_PARAMS=" + urllib.parse.quote(json.dumps({"ECDISParameters": {"version": "10.6.2", "DynamicParameters": {"Parameter": [
        {"name": k, "value": v} for k, v in (("ShallowContour", shallow), ("SafetyContour", safe), ("DeepContour", deep))]}}}, separators=(",", ":")))


TILE_SOURCES = {
    "osm": {"url": "https://tile.openstreetmap.org/{z}/{x}/{y}.png", "max_age": 30 * 86400, "maxz": 19},
    "seamark": {"url": "https://tiles.openseamap.org/seamark/{z}/{x}/{y}.png", "max_age": 30 * 86400, "maxz": 18},
    # Canadian Hydrographic Service ENC charts (Open Government Licence; not for navigation)
    "chs": {"wms": "0,1,2,3,4,5,6,7,8,9,10,11,12", "wms_url": CHS_WMS, "max_age": 90 * 86400, "maxz": 17},
    # only the depth areas of the same charts, with a new colour at 2, 5 and 10 m, for boat routes (marine.py): the map's own change at 2 and 30 m.
    # From zoom 13 on the server is told 12 dots an inch: it thinks of a large picture then and takes the harbour charts, which it leaves out otherwise.
    # (Farther out that is too much work for it.)
    "depths": {"wms": "2", "wms_url": CHS_WMS, "max_age": 365 * 86400, "maxz": 13, "close": (13, "&DPI=12"), "more": _limits(2, 5, 10)},
    # the same from the American charts, whose depth areas have limits at 1.8, 3.6 and 5.4 m, or at 2, 5 and 8 m
    "depths_us": {"wms": "2", "wms_url": NOAA_WMS, "pace": False, "max_age": 365 * 86400, "maxz": 13, "close": (13, "&DPI=12"), "more": _limits(1.8, 3.6, 5.4)},
    "radar": {"wms": "RADAR_1KM_RRAI", "max_age": 300, "maxz": 12, "mem_only": True},
    "lightning": {"wms": "Lightning_2.5km_Density", "max_age": 300, "maxz": 12, "mem_only": True},
    **satellite.SOURCES,
}
ECCC_WMS = "https://geo.weather.gc.ca/geomet"
WMS = ("{server}?SERVICE=WMS&VERSION=1.3.0&REQUEST=GetMap&LAYERS={layers}&STYLES=&CRS=EPSG:3857&BBOX={{bbox}}"
       "&WIDTH={{w}}&HEIGHT={{h}}&FORMAT=image/png&TRANSPARENT=TRUE")
BLOCK = 8               # one request to a WMS server gets up to 8 x 8 tiles


def together(src):
    """So many tiles across (and down) come with one request."""
    conf = TILE_SOURCES[src]
    return conf.get("block", BLOCK if "wms" in conf else 1)


GONE = ("chsdepth",)            # pictures that no version uses any more. Beta 10's depths: coarse charts taken for exact ones


def forget_gone():
    """Take away the saved pictures of sources that are gone. Only by their names: anything else in the folder may be the user's."""
    if not store.READONLY:
        for name in set(GONE) - set(TILE_SOURCES):
            shutil.rmtree(f"{CACHE}/tiles/{name}", ignore_errors=True)


class TileFetcher:
    """Disk/memory cached tile downloader with a small worker pool."""

    def __init__(self, on_tile):
        self.on_tile = on_tile
        self.q = queue.PriorityQueue()  # (later, -when, key): what's on screen first, newest requests first
        self.pending = set()
        self.wanted = {}                 # key -> last time the map asked for it
        self.mem = {}
        self.failed = {}
        self.lock = threading.Lock()
        self.src_fail = {}   # consecutive failures per source (server down?)
        self.src_probe = {}
        for _ in range(6):
            threading.Thread(target=self._worker, daemon=True).start()

    def path(self, src, z, x, y):
        return f"{CACHE}/tiles/{src}/{z}/{x}/{y}.{TILE_SOURCES[src].get('ext', 'png')}"

    def saved(self, src, z, x, y):
        for p in self.paths(src, z, x, y):
            try:
                with open(p, "rb") as f:
                    return f.read()
            except OSError:
                pass
        return None

    def paths(self, src, z, x, y):
        """Where it may lie: with the areas saved on purpose, or with what was looked at."""
        keep = TILE_SOURCES[src].get("keep")
        return ([satellite.path(src, z, x, y)] if keep else []) + [self.path(src, z, x, y)]

    def get(self, src, z, x, y, later=False):
        """Return PNG bytes if cached (even stale); queue a refresh when stale/missing (later: not urgent)."""
        conf = TILE_SOURCES[src]
        key = (src, z, x, y)
        now = time.time()
        data, age = None, None
        if conf.get("mem_only"):
            m = self.mem.get(key)
            if m and now - m[0] < 3 * conf["max_age"]:       # an old storm picture is worse than none
                data, age = m[1], now - m[0]
        else:
            for p in self.paths(src, z, x, y):
                try:
                    with open(p, "rb") as f:
                        age = now - os.fstat(f.fileno()).st_mtime
                        data = f.read()
                    break
                except OSError:
                    pass
        if (data is None or age > conf["max_age"]) and Online.ok():
            # server down: only one probe a minute instead of filling the queue with timeouts
            if self.src_fail.get(src, 0) >= 4 and now - self.src_probe.get(src, 0) < 60:
                return data
            self.src_probe[src] = now
            with self.lock:
                if key in self.pending:
                    self.wanted[key] = now
                elif now - self.failed.get(key, 0) > 120:
                    self.wanted[key] = now
                    self.pending.add(key)
                    self.q.put((later, -time.monotonic(), key))
        return data

    def prefetch(self, src, keys, progress=None):
        """Download tiles for offline use in the background, one at a time,
        pausing while the map is busy loading what's on screen."""
        if getattr(self, "prefetching", False):
            return False
        self.prefetching = True
        self.prefetch_stop = False

        done = 0

        def run():
            nonlocal done
            self.prefetch_error = None
            for part in bigtiles.blocks(keys, together(src)):
                todo = [(src, *k) for k in part if not os.path.exists(self.path(src, *k))]
                tries = 0
                while todo and not self.prefetch_stop and Online.ok():
                    while not self.q.empty():
                        time.sleep(0.5)
                    with self.lock:
                        self.pending.update(todo)
                    if self.fetch(todo, notify=False):
                        break
                    tries += 1
                    if tries >= 4:
                        self.prefetch_error = "server"
                        break
                    time.sleep(3 * tries)
                if self.prefetch_stop or self.prefetch_error or not Online.ok():
                    break
                done += len(part)
                if progress:
                    progress(done, len(keys))
                if todo:
                    time.sleep(0.15)

        def whole():
            try:
                run()
            except Exception:                   # a disk that is full, a list half read: it must not count as running for ever
                sys.excepthook(*sys.exc_info())
                self.prefetch_error = "failed"
            self.prefetching = False
            if progress:
                progress(done, len(keys), finished=True)

        threading.Thread(target=whole, daemon=True).start()
        return True

    def clear_queue(self):
        with self.lock:
            while not self.q.empty():
                try:
                    key = self.q.get_nowait()[2]
                except queue.Empty:
                    break
                self.pending.discard(key)
                self.wanted.pop(key, None)

    def _worker(self):
        while True:
            key = self.q.get()[2]
            n = together(key[0])
            if n > 1:
                time.sleep(0.1)                 # the map is still asking for the rest of the screen
            keys = [key]
            with self.lock:
                now = time.time()
                asked = self.wanted.pop(key, None)
                if asked is None:               # another picture has this tile in it, or it was cancelled
                    continue
                if now - asked > 20:            # scrolled away: skip
                    self.pending.discard(key)
                    continue
                if n > 1:
                    def block(k):
                        return k[0], k[1], k[2] // n, k[3] // n
                    keys += [k for k, t in self.wanted.items() if block(k) == block(key) and now - t <= 20]
                    for k in keys[1:]:
                        del self.wanted[k]
            self.fetch(keys)

    def fetch(self, keys, notify=True, timeout=None):
        """Download one tile, or several of one WMS source that fit in one picture. True if they were saved.
        notify: somebody is waiting for them, so they go before the downloads."""
        src = keys[0][0]
        conf = TILE_SOURCES[src]
        try:
            if "wms" in conf:
                url = WMS.format(server=conf.get("wms_url", ECCC_WMS), layers=conf["wms"]) + conf.get("more", "")
                if "close" in conf and keys[0][1] >= conf["close"][0]:
                    url += conf["close"][1]
                tiles = bigtiles.get(url, [k[1:] for k in keys], timeout=timeout or (40 if notify else 90), urgent=notify, pace=conf.get("pace", True))
                files = {(src, *k): bigtiles.png(t) for k, t in tiles.items()}
            elif "picture" in conf:
                tiles = bigtiles.get(conf["picture"], [k[1:] for k in keys], timeout=40, pace=False)
                files = {(src, *k): satellite.finished((src, *k), t) for k, t in tiles.items()}
            else:
                (key,) = keys
                files = {key: http(conf["url"].format(z=key[1], x=key[2], y=key[3]), timeout=12)}
                if not files[key].startswith(b"\x89PNG"):
                    raise ValueError("not png")
            for key, data in files.items():
                self._keep(key, data, conf)
                if notify:
                    self.on_tile(key)
            self.src_fail.pop(src, None)
            return True
        except Exception:
            now = time.time()
            with self.lock:
                self.failed.update((k, now) for k in keys)
                if len(self.failed) > 2000:
                    self.failed = {k: t for k, t in self.failed.items() if now - t < 120}
            self.src_fail[src] = self.src_fail.get(src, 0) + 1
            return False
        finally:
            with self.lock:
                self.pending.difference_update(keys)

    def _keep(self, key, data, conf):
        if conf.get("mem_only"):
            with self.lock:
                self.mem[key] = (time.time(), data)
                if len(self.mem) > 400:
                    for k in sorted(self.mem, key=lambda k: self.mem[k][0])[:100]:
                        del self.mem[k]
            return
        p = self.path(*key)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        tmp = f"{p}.{os.getpid()}.tmp"
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, p)


# ------------------------------------------------------------------ aircraft
class Aircraft(threading.Thread):
    LOCAL = [f"/run/user/{os.getuid()}/readsb/aircraft.json", "/run/readsb/aircraft.json", "/run/dump1090-fa/aircraft.json", "/run/adsb/aircraft.json"]

    def __init__(self, app):
        super().__init__(daemon=True)
        self.app = app
        self.planes = {}
        self.source = "off"
        self.wait = 10                  # seconds between questions to adsb.lol

    def run(self):
        while True:
            if not self.app.layer_on("aircraft"):
                time.sleep(2)
                continue
            got = False
            for p in self.LOCAL:
                try:
                    if time.time() - os.stat(p).st_mtime < 30:
                        with open(p) as f:
                            self.ingest(json.load(f).get("aircraft", []), "RTL-SDR")
                        self.source = "local RTL-SDR"
                        got = True
                        break
                except Exception:       # no such receiver, or half-written data: try the next
                    continue
            if not got and Online.ok():
                lat, lon = self.app.feed_centre()
                try:
                    d = json.loads(http(f"https://api.adsb.lol/v2/point/{lat:.1f}/{lon:.1f}/250"))
                    self.ingest(d.get("ac", []), "adsb.lol")
                    self.source = "online adsb.lol"
                    self.wait = 10
                except Exception as e:
                    self.wait = min(self.wait * 2, 120)     # busy or down: ask less and less often
                    self.source = "online (busy)" if getattr(e, "code", 0) == 429 else "online (error)"
            elif not got:
                self.source = "no receiver / offline"
            net = self.source == "online adsb.lol"           # it has every aircraft around here: one it no longer has is gone
            self.planes = lastheard.kept("plane", self.planes, self.app.state.get("last_heard", "always"), live=lambda o: net and o["src"] == "adsb.lol")
            self.app.feed_updated()
            time.sleep(2 if got else self.wait)

    def ingest(self, acs, src):
        now = time.time()
        for a in acs:
            if "lat" not in a or "lon" not in a:
                continue
            seen = a.get("seen_pos", a.get("seen", 0)) or 0
            alt = a.get("alt_baro")
            self.planes[a["hex"]] = {
                "id": a["hex"], "call": (a.get("flight") or "").strip() or a.get("r") or a["hex"].upper(),
                "lat": a["lat"], "lon": a["lon"], "alt": alt if isinstance(alt, (int, float)) else 0,
                "ground": alt == "ground", "gs": a.get("gs"), "track": a.get("track"),
                "type": a.get("t") or "", "reg": a.get("r") or "", "squawk": a.get("squawk") or "",
                "ts": now - seen, "src": src}


# ------------------------------------------------------------------ AIS
def _sixbit(payload):
    bits = []
    for ch in payload:
        v = ord(ch) - 48
        if v > 40:
            v -= 8
        bits.append(f"{v:06b}")
    return "".join(bits)


def _u(b, s, n):
    return int(b[s:s + n], 2) if len(b) >= s + n else 0


def _i(b, s, n):
    v = _u(b, s, n)
    return v - (1 << n) if v & (1 << (n - 1)) else v


def _txt(b, s, n):
    out = ""
    for i in range(s, s + n, 6):
        c = _u(b, i, 6)
        out += chr(c + 64 if c < 32 else c)
    return out.replace("@", "").strip()


SHIP_TYPES = {range(20, 30): "WIG", range(30, 31): "Fishing", range(31, 33): "Towing", range(33, 34): "Dredging",
              range(34, 35): "Diving", range(35, 36): "Military", range(36, 37): "Sailing",
              range(37, 38): "Pleasure", range(40, 50): "High speed", range(50, 51): "Pilot",
              range(51, 52): "SAR", range(52, 53): "Tug", range(53, 54): "Port tender",
              range(55, 56): "Law enforcement", range(58, 59): "Medical", range(60, 70): "Passenger",
              range(70, 80): "Cargo", range(80, 90): "Tanker", range(90, 100): "Other"}


def ship_type(code):
    for r, n in SHIP_TYPES.items():
        if code in r:
            return n
    return ""


class Ships(threading.Thread):
    UDP_PORT = 10111

    def __init__(self, app):
        super().__init__(daemon=True)
        self.app = app
        self.ships = {}
        self.frag = {}
        self.local_last, self.local_from = 0, "RTL-SDR"
        self.online_status = "no key"
        self.lock = threading.Lock()

    def run(self):
        threading.Thread(target=self.udp_loop, daemon=True).start()
        threading.Thread(target=self.online_loop, daemon=True).start()
        while True:
            time.sleep(10)
            with self.lock:
                self.ships = lastheard.kept("ship", self.ships, self.app.state.get("last_heard", "always"))

    @property
    def source(self):
        parts = []
        if time.time() - self.local_last < 120:
            parts.append(f"local {self.local_from}")
        parts.append(f"Open Waters: {self.online_status}")
        return ", ".join(parts)

    def upd(self, mmsi, **kw):
        with self.lock:
            s = self.ships.setdefault(mmsi, {"id": mmsi, "name": "", "call": "", "type": "", "dest": ""})
            if kw.get("ts") and kw["ts"] < s.get("ts", 0) - 1:              # an older message never moves it back
                kw = {k: v for k, v in kw.items() if k in ("name", "call", "type", "dest")}
            for k, v in kw.items():
                if v not in (None, ""):
                    s[k] = v
        self.app.feed_updated()

    # local NMEA (rtl_ais -> UDP 10111)
    def udp_loop(self):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        while True:
            try:
                s.bind(("0.0.0.0", self.UDP_PORT))
                break
            except OSError:             # another program has the port: it may be closed later
                time.sleep(30)
        while True:
            data, (addr, _port) = s.recvfrom(4096)
            if not doors.welcome("ships", addr, self.app.settings):
                continue
            for line in data.decode("ascii", "replace").splitlines():
                try:
                    self.nmea(line.strip())
                except Exception:       # garbled on the air: one bad message must not end reception
                    continue

    def nmea(self, line, src="RTL-SDR", at=None):
        """at: when it was heard, if that isn't now."""
        if not (line.startswith("!AIVDM") or line.startswith("!AIVDO")):
            return
        f = line.split("*")[0].split(",")
        total, num, seq, payload = int(f[1]), int(f[2]), f[3], f[5]
        if total > 1:
            k = (seq, f[4])
            parts = {} if num == 1 else self.frag.get(k, {})     # part 1 starts a new message
            parts[num] = payload
            self.frag[k] = parts
            if num < total:
                return
            del self.frag[k]
            if sorted(parts) != list(range(1, total + 1)):       # a part was lost
                return
            payload = "".join(parts[i] for i in range(1, total + 1))
        b = _sixbit(payload)
        t = _u(b, 0, 6)
        mmsi = _u(b, 8, 30)
        self.local_last, self.local_from = time.time(), src
        if t in (1, 2, 3):
            lon, lat = _i(b, 61, 28) / 600000, _i(b, 89, 27) / 600000
            if abs(lat) > 90 or abs(lon) > 180:
                return
            sog, cog, hdg = _u(b, 50, 10) / 10, _u(b, 116, 12) / 10, _u(b, 128, 9)
            self.upd(mmsi, lat=lat, lon=lon, sog=sog if sog < 102.3 else None, cog=cog if cog < 360 else None,
                     hdg=hdg if hdg < 360 else None, ts=at or time.time(), src=src)
        elif t == 5:
            self.upd(mmsi, call=_txt(b, 70, 42), name=_txt(b, 112, 120), type=ship_type(_u(b, 232, 8)),
                     dest=_txt(b, 302, 120))
        elif t in (18, 19):
            lon, lat = _i(b, 57, 28) / 600000, _i(b, 85, 27) / 600000
            if abs(lat) > 90 or abs(lon) > 180:
                return
            sog, cog, hdg = _u(b, 46, 10) / 10, _u(b, 112, 12) / 10, _u(b, 124, 9)
            kw = dict(lat=lat, lon=lon, sog=sog if sog < 102.3 else None, cog=cog if cog < 360 else None,
                      hdg=hdg if hdg < 360 else None, ts=at or time.time(), src=src)
            if t == 19:
                kw.update(name=_txt(b, 143, 120), type=ship_type(_u(b, 263, 8)))
            self.upd(mmsi, **kw)
        elif t == 24:
            if _u(b, 38, 2) == 0:
                self.upd(mmsi, name=_txt(b, 40, 120))
            else:
                self.upd(mmsi, type=ship_type(_u(b, 40, 8)), call=_txt(b, 90, 42))

    # Open Waters AIS (openwaters.io): free for personal use, no account needed; their policy
    # requires a User-Agent with a contact, which the user enters in Settings.
    OW_STREAM = "wss://ais.openwaters.io/v1/stream"
    OW_REST = "https://ais.openwaters.io/v1/vessels"

    def ow_agent(self):
        c = (self.app.settings.get("contact") or "").strip()
        return f"TruckDashboard/1.0 ({c})" if c else None

    def online_loop(self):
        try:
            from websockets.sync.client import connect
        except ImportError:
            self.online_status = "websockets missing"
            return
        while True:
            agent = self.ow_agent()
            if not agent or not self.app.layer_on("ships"):
                self.online_status = "add a contact in Settings" if not agent else "layer off"
                time.sleep(5)
                continue
            if not Online.ok():
                self.online_status = "offline"
                time.sleep(15)
                continue
            box = self.app.feed_box()
            (s_, w_), (n_, e_) = box
            # free tier: subscribed area at most 100 square degrees; shrink around the map centre
            if (n_ - s_) * (e_ - w_) > 96:
                cy, cx = (s_ + n_) / 2, (w_ + e_) / 2
                f = (96 / ((n_ - s_) * (e_ - w_))) ** 0.5
                hh, hw = (n_ - s_) * f / 2, (e_ - w_) * f / 2
                s_, n_, w_, e_ = cy - hh, cy + hh, cx - hw, cx + hw
            bb = [round(s_, 3), round(w_, 3), round(n_, 3), round(e_, 3)]
            try:
                self.ow_snapshot(bb, agent)       # ships already in the area, right away
                with connect(self.OW_STREAM, open_timeout=20, user_agent_header=agent) as ws:
                    ws.send(json.dumps({"type": "subscribe", "bbox": [bb]}))
                    self.online_status = "connecting"
                    started = time.time()
                    while self.app.layer_on("ships") and self.app.feed_box() == box:
                        try:
                            m = json.loads(ws.recv(timeout=30))
                        except TimeoutError:
                            continue
                        t = m.get("type")
                        if t == "error":
                            self.online_status = "error: " + str(m.get("message") or m.get("error") or m)[:60]
                            time.sleep(60)
                            break
                        if t in ("welcome", "ack"):
                            self.online_status = "connected"
                        elif t == "event":
                            self.ow_event(m)
                        if time.time() - started > 3600:
                            break
            except Exception as e:
                self.online_status = f"error ({type(e).__name__})"
                time.sleep(30)

    def ow_snapshot(self, bb, agent):
        try:
            d = json.loads(http(f"{self.OW_REST}?bbox={bb[0]},{bb[1]},{bb[2]},{bb[3]}&max_age=30m",
                                timeout=20, headers={"User-Agent": agent}))
        except Exception:
            return
        for f in d.get("features", []):
            p = dict(f.get("properties") or {})
            c = (f.get("geometry") or {}).get("coordinates") or [None, None]
            p["lon"], p["lat"] = c[0], c[1]
            self.ow_event(p)

    def ow_event(self, m):
        mmsi = m.get("mmsi")
        if not mmsi:
            return
        hdg = m.get("heading")
        typ = m.get("type")
        kw = dict(name=(m.get("name") or "").strip(), call=(m.get("callsign") or m.get("call_sign") or "").strip(),
                  dest=(m.get("destination") or "").strip(),
                  type=ship_type(typ) if isinstance(typ, int) else "")
        if m.get("lat") is not None and m.get("lon") is not None:
            kw.update(lat=m["lat"], lon=m["lon"], sog=m.get("sog"), cog=m.get("cog"),
                      hdg=hdg if hdg is not None and hdg < 360 else None, ts=time.time(), src="Open Waters")
        self.upd(mmsi, **kw)


# ------------------------------------------------------------------ PSK Reporter
class PSKReporter:
    URL = "https://retrieve.pskreporter.info/query"

    def __init__(self):
        self.cache = {}         # address asked -> (when, reports)

    def query(self, target, role, band_range, mode, seconds):
        """target: callsign or grid (2/4 chars). role: 'tx' (who heard target), 'rx' (what target heard),
        'both'. Returns (reports, message); reports is None if there is no answer."""
        target = target.strip().upper()
        is_grid = len(target) in (2, 4) and target[:2].isalpha() and (len(target) == 2 or target[2:].isdigit())
        params = {"flowStartSeconds": str(-int(seconds)), "rptlimit": "2000", "noactive": "1",
                  "appcontact": "personal-dashboard"}
        if is_grid:
            params.update(callsign=target, modify="grid")
        elif role == "tx":
            params["senderCallsign"] = target
        elif role == "rx":
            params["receiverCallsign"] = target
        else:
            params["callsign"] = target
        if band_range:
            params["frequency"] = f"{band_range[0]}-{band_range[1]}"
        if mode and mode != "All":
            params["mode"] = mode
        url = self.URL + "?" + urllib.parse.urlencode(params)
        asked, reports = self.cache.get(url, (0, None))
        if time.time() - asked < 300:
            return reports, "cached (PSK Reporter asks for max 1 query / 5 min)"
        if not Online.ok():
            return None, "offline — PSK Reporter needs internet"
        try:
            root = ET.fromstring(http(url, timeout=60))
        except Exception as e:
            return None, f"PSK Reporter error: {e}"
        out = []
        for r in root.iter("receptionReport"):
            a = r.attrib
            try:
                out.append({"tx": a.get("senderCallsign", ""), "tx_loc": a.get("senderLocator", ""),
                            "rx": a.get("receiverCallsign", ""), "rx_loc": a.get("receiverLocator", ""),
                            "freq": int(a.get("frequency") or 0), "mode": a.get("mode", ""),
                            "snr": int(a["sNR"]) if a.get("sNR") not in (None, "") else None,
                            "ts": int(a.get("flowStartSeconds") or 0)})
            except ValueError:
                pass
        self.cache[url] = (time.time(), out)
        store.write_json(f"{CACHE}/psk_last.json", {"url": url, "reports": out, "ts": time.time()})
        return out, f"{len(out)} reports from PSK Reporter"


# ------------------------------------------------------------------ POTA spots
class Pota(threading.Thread):
    def __init__(self, app):
        super().__init__(daemon=True)
        self.app = app
        self.spots = []
        self.status = "waiting"

    def run(self):
        while True:
            if self.app.layer_on("pota") and Online.ok():
                try:
                    d = json.loads(http("https://api.pota.app/spot/activator"))
                    self.spots = [s for s in d if s.get("latitude") is not None]
                    self.status = f"{len(self.spots)} activators"
                    self.app.feed_updated()
                except Exception:
                    self.status = "error"
            time.sleep(120)


# ------------------------------------------------------------------ tides (CHS, in the United States NOAA)
class Tides(threading.Thread):
    API = "https://api-iwls.dfo-mpo.gc.ca/api/v1"
    NOAA = "https://api.tidesandcurrents.noaa.gov"
    FAR_KM = 300                    # a station farther away says nothing about here

    def __init__(self, app):
        super().__init__(daemon=True)
        self.app = app
        os.makedirs(CACHE, exist_ok=True)
        self.st_path = f"{CACHE}/tide_stations.json"
        self.pred_path = f"{CACHE}/tide_predictions.json"
        self.stations = store.read_json(self.st_path, [])
        self.preds = store.read_json(self.pred_path, {})

    def nearest(self, lat, lon, n=3):
        return sorted(self.stations, key=lambda s: km_apart(lat, lon, s["lat"], s["lon"]))[:n]

    def run(self):
        due, at = 0, None               # when to look next (monotonic), and where the last time was for
        while True:
            pos = self.app.wx_home()[:2]
            if time.monotonic() >= due or km_apart(*pos, *at) > 20:
                at = pos
                try:
                    done = self.refresh(pos)
                except Exception:
                    done = False
                due = time.monotonic() + (3 * 3600 if done else 0)
            time.sleep(60)

    def refresh(self, pos):
        """Fetch what is missing or old for the nearest stations. Returns False if some of it failed."""
        if not Online.ok():
            return False
        age = time.time() - (os.stat(self.st_path).st_mtime if os.path.exists(self.st_path) else 0)
        if age > 30 * 86400 or not self.stations:
            d = json.loads(http(f"{self.API}/stations?time-series-code=wlp-hilo", timeout=60))
            american = [s for s in self.stations if s["id"].startswith("noaa:")]
            self.stations = [{"id": s["id"], "name": s["officialName"], "lat": s["latitude"],
                              "lon": s["longitude"]} for s in d] + american
            store.write_json(self.st_path, self.stations)
        if 13 < pos[0] < 73 and pos[1] < -62 and not any(s["id"].startswith("noaa:") for s in self.stations) and km_apart(*pos, *(self.nearest(*pos, 1)[0][k] for k in ("lat", "lon"))) > 60:
            d = json.loads(http(f"{self.NOAA}/mdapi/prod/webapi/stations.json?type=tidepredictions", timeout=60))
            self.stations = self.stations + [{"id": f"noaa:{s['id']}", "name": s["name"].title(), "lat": s["lat"], "lon": s["lng"]} for s in d["stations"]]
            store.write_json(self.st_path, self.stations)
        now = datetime.now(timezone.utc)
        frm = (now - timedelta(hours=12)).strftime("%Y-%m-%dT%H:%M:%SZ")
        to = (now + timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%SZ")
        new, done = {}, True
        for s in self.nearest(*pos, 3):
            cur = self.preds.get(s["id"])
            if cur and time.time() - cur["fetched"] < 12 * 3600:
                continue
            if km_apart(*pos, s["lat"], s["lon"]) > self.FAR_KM:
                continue
            try:
                if s["id"].startswith("noaa:"):
                    d = json.loads(http(f"{self.NOAA}/api/prod/datagetter?station={s['id'][5:]}&product=predictions&datum=MLLW&interval=hilo&units=metric&time_zone=gmt&format=json"
                                        f"&begin_date={now - timedelta(hours=12):%Y%m%d}&range=192", timeout=60))
                    new[s["id"]] = {"fetched": time.time(), "station": s, "events": [(e["t"].replace(" ", "T") + ":00Z", float(e["v"])) for e in d["predictions"]]}
                    continue
                d = json.loads(http(f"{self.API}/stations/{s['id']}/data?time-series-code=wlp-hilo"
                                    f"&from={frm}&to={to}", timeout=60))
                new[s["id"]] = {"fetched": time.time(), "station": s,
                                "events": [(e["eventDate"], e["value"]) for e in d]}
            except Exception:           # one station down must not lose the others
                done = False
        if new:
            self.preds = {**self.preds, **new}
            store.write_json(self.pred_path, self.preds)
            self.app.feed_updated()
        return done

    def summary(self, lat, lon):
        """Nearest station with cached predictions -> (station, dist_km, list of (datetime, m, 'High'/'Low'))."""
        best = None
        for sid, p in self.preds.items():
            s = p["station"]
            d = km_apart(lat, lon, s["lat"], s["lon"])
            if best is None or d < best[1]:
                best = (p, d)
        if not best or best[1] > self.FAR_KM:
            return None
        p, d = best
        ev = [(datetime.fromisoformat(t.replace("Z", "+00:00")), v) for t, v in p["events"]]
        out = []
        for i, (t, v) in enumerate(ev):
            prev = ev[i - 1][1] if i > 0 else None
            nxt = ev[i + 1][1] if i + 1 < len(ev) else None
            ref = prev if prev is not None else nxt
            kind = "High" if ref is not None and v > ref else "Low"
            out.append((t, v, kind))
        return p["station"], d, out


# ------------------------------------------------------------------ OSM Scout Server (offline search & routing)
SCOUT = "http://127.0.0.1:8553"


def geocode(text, lat=None, lon=None):
    q = {"search": text, "limit": "12"}
    url = f"{SCOUT}/v1/search?" + urllib.parse.urlencode(q)
    try:
        d = json.loads(http(url, timeout=60))
    except Exception as e:
        return None, f"Offline search unavailable ({e.__class__.__name__}). Is OSM Scout Server running?"
    res = [{"title": r.get("title", ""), "region": r.get("admin_region", ""), "lat": r["lat"], "lon": r["lng"],
            "type": r.get("type", "")} for r in d if "lat" in r]
    if lat is not None:
        res.sort(key=lambda r: km_apart(lat, lon, r["lat"], r["lon"]))
    return res, ""


def decode_polyline6(s):
    pts, i, lat, lon = [], 0, 0, 0
    while i < len(s):
        for which in (0, 1):
            shift = res = 0
            while True:
                b = ord(s[i]) - 63
                i += 1
                res |= (b & 0x1F) << shift
                shift += 5
                if b < 0x20:
                    break
            d = ~(res >> 1) if res & 1 else res >> 1
            if which == 0:
                lat += d
            else:
                lon += d
        pts.append((lat / 1e6, lon / 1e6))
    return pts


def route(points, costing="auto", opts=None, heading=None, off_highway=False):
    """Offline road/trail route from OSM Scout Server (Valhalla).
    opts: {"vehicle": "car"|"truck"|"motorcycle", "truck": {height, width, length, weight, hazmat},
           "avoid_tolls", "avoid_ferries", "avoid_highways", "shortest", "avoid": [(lat, lon) of closed roads]}
    heading: the way we are driving now (degrees). The route then goes on from there instead of asking us to turn round.
    off_highway: the end isn't on a highway that only passes by it, but where one can stop."""
    opts = opts or {}
    co = {}
    if costing == "auto":
        veh = opts.get("vehicle", "car")
        costing = {"truck": "truck", "motorcycle": "motorcycle"}.get(veh, "auto")
        c = {}
        if opts.get("avoid_tolls"):
            c["use_tolls"] = 0.0
        if opts.get("avoid_ferries"):
            c["use_ferry"] = 0.0
        if opts.get("avoid_highways"):
            c["use_highways"] = 0.0
        if opts.get("shortest"):
            c["shortest"] = True
        if costing == "truck":
            t = opts.get("truck") or {}
            for k in ("height", "width", "length", "weight"):
                if t.get(k):
                    c[k] = float(t[k])
            if t.get("hazmat"):
                c["hazmat"] = True
        co[costing] = c
    body = {"locations": [{"lat": a, "lon": b} for a, b in points], "costing": costing,
            "costing_options": co, "units": "kilometers", "directions_options": {"units": "kilometers"}}
    if heading is not None:
        body["locations"][0].update(heading=round(heading) % 360, heading_tolerance=60)
    if off_highway:
        body["locations"][-1]["search_filter"] = {"max_road_class": "primary", "exclude_ramp": True}
    if opts.get("avoid"):
        body["exclude_locations"] = [{"lat": a, "lon": b} for a, b in opts["avoid"]]
    url = f"{SCOUT}/v2/route?" + urllib.parse.urlencode({"json": json.dumps(body)})
    try:
        d = json.loads(http(url, timeout=120))
    except ValueError:              # it answers in plain words when there is none
        return None, "No way found: no road leads there from here, or the road map of this area isn't on the device."
    except Exception:
        return None, "The route finder on this device isn't answering. Try again in a moment."
    trip = d.get("trip")
    if not trip:
        return None, d.get("error", "No route found.")
    shape, steps = [], []
    for leg in trip["legs"]:
        pts = decode_polyline6(leg["shape"])
        base = len(shape)
        shape += pts
        for m in leg["maneuvers"]:
            i = min(m.get("begin_shape_index", 0), len(pts) - 1)
            steps.append({"text": m["instruction"], "km": m.get("length", 0), "s": m.get("time", 0),
                          "pt": pts[i], "i": base + i, "type": m.get("type"),
                          "alert": m.get("verbal_transition_alert_instruction"),
                          "pre": m.get("verbal_pre_transition_instruction"),
                          "post": m.get("verbal_post_transition_instruction"),
                          "succinct": m.get("verbal_succinct_transition_instruction")})
    s = trip["summary"]
    return {"shape": shape, "steps": steps, "km": s["length"], "s": s["time"], "costing": costing,
            "ferry": s.get("has_ferry"), "toll": s.get("has_toll"), "highway": s.get("has_highway")}, ""


# ------------------------------------------------------------------ rig (hamlib rigctld)
def rig_ranges(port=4532):
    """What the transceiver can receive, [(lowest, highest)] MHz, or None. A connection of its own: the answer has no clear end."""
    said = b""
    with socket.create_connection(("127.0.0.1", port), timeout=3) as s:
        s.settimeout(1)
        s.sendall(b"\\dump_state\n")
        try:
            while more := s.recv(4096):
                said += more
        except TimeoutError:
            pass
    out = []
    for line in said.decode("ascii", "replace").splitlines()[3:]:      # three lines about the radio, then the ranges until one of zeros
        w = line.split()
        if len(w) < 7 or w[:2] == ["0", "0"]:
            break
        out.append((float(w[0]) / 1e6, float(w[1]) / 1e6))
    return out or None


class Rig(threading.Thread):
    PORT = 4532

    def __init__(self, app):
        super().__init__(daemon=True)
        self.app = app
        self.freq = None
        self.mode = None
        self.status = "rigctld not running"
        self.cmdq = queue.Queue()
        self.ranges = None  # [(lowest, highest)] MHz, as the radio's description in Hamlib has it
        self.since = 0      # when its frequency or mode last changed
        self.vd = None      # the radio's supply voltage, if it reports it
        self.vd_ts = 0
        self.vd_ok = True

    def run(self):
        while True:
            try:
                self.ranges = rig_ranges()
                s = socket.create_connection(("127.0.0.1", self.PORT), timeout=3)
            except (OSError, ValueError):
                self.status = "rigctld not running"
            else:
                try:
                    with s, s.makefile("rw") as f:
                        self.talk(f)
                except (OSError, ValueError):       # silent, or no figure. With some radios rigctld never finds back once the cable was out
                    self.status = "the radio isn't answering (off, or unplugged? Then start rigctld again)"
            self.freq = self.mode = None
            self.vd_ok = True
            time.sleep(5)

    def talk(self, f):
        def ask(cmd):
            f.write(cmd + "\n")
            f.flush()
            a = f.readline().strip()
            if cmd == "m" and not a.startswith("RPRT"):
                f.readline()                # the second line of "m" is the bandwidth
            return a
        while not self.cmdq.empty():        # taps from before we were connected must not retune it now
            self.cmdq.get_nowait()
        while True:
            try:
                self.tune(ask, *self.cmdq.get(timeout=1))
            except queue.Empty:
                pass
            freq, mode = int(ask("f")), ask("m")
            if self.vd_ok and time.time() - self.vd_ts > 10:
                try:
                    v = float(ask("l VD_METER"))
                except ValueError:          # 'RPRT -n': this radio doesn't report it
                    v = 0
                self.vd_ok = 5 < v < 40
                if self.vd_ok:
                    self.vd, self.vd_ts = v, time.time()
            self.status = "connected"
            if (freq, mode) != (self.freq, self.mode):
                self.freq, self.mode, self.since = freq, mode, time.time()
                self.app.feed_updated()

    def tune(self, ask, hz, modes):
        """The mode first: some radios move the frequency when it changes. A radio that refuses is said on the screen."""
        memory = ask("\\get_cache")                     # ms: for so long Hamlib repeats what it was told, also when the radio didn't do it

        def fresh(cmd):
            """The answer of the radio itself. Not for good: then every question would take its time."""
            if not memory.isdigit():
                return ask(cmd)
            ask("\\set_cache 0")
            a = ask(cmd)
            ask(f"\\set_cache {memory}")
            return a
        if fresh("t") in ("1", "2", "3"):               # an old radio that can't tell answers "RPRT -11"
            GLib.idle_add(self.app.toast, "The radio is sending: it stays where it is.")
            return
        wrong = []
        # 0: its normal width. Read back, because Hamlib says "done" to a mode it doesn't know, too
        if modes and self.mode not in modes and not any(ask(f"M {m} 0") == "RPRT 0" and fresh("m") == m for m in modes):
            wrong.append(f"doesn't change to {modes[-1]}: set that by hand")
        if ask(f"F {hz}") != "RPRT 0":
            wrong.append(f"didn't take {hz / 1e6:.3f} MHz")
        if wrong:
            GLib.idle_add(self.app.toast, f"The radio {' and '.join(wrong)}.")

    def set_freq(self, hz, *modes):
        """modes: the ones that are right there, in Hamlib's words, the best first; the radio gets the first it has, and keeps the one
        it is on if that is among them. Returns False if there is no radio to tune."""
        if self.freq is None:
            return False
        self.cmdq.put((int(hz), modes))
        return True


# ------------------------------------------------------------------ tablet status
def read(p, default=None):
    try:
        with open(p) as f:
            return f.read().strip()
    except OSError:
        return default


def _out(*cmd):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def battery_status():
    """The battery and charger. Quick enough for the top bar."""
    return battery.look()


CPU = ("x86_pkg_temp", "cpu", "soc", "acpitz")         # the names of its temperature, the best first
CPU_CHIPS = ("coretemp", "k10temp", "zenpower")


def cpu_file(base="/sys/class"):
    """The file with the processor's temperature. Every maker calls it something else."""
    zones = [(read(p) or "", os.path.join(os.path.dirname(p), "temp")) for p in sorted(glob.glob(f"{base}/thermal/thermal_zone*/type"))]
    for want in CPU[:-1]:
        for name, path in zones:
            if want in name.lower():
                return path
    for p in sorted(glob.glob(f"{base}/hwmon/hwmon*/name")):
        if read(p) in CPU_CHIPS and os.path.exists(os.path.join(os.path.dirname(p), "temp1_input")):
            return os.path.join(os.path.dirname(p), "temp1_input")
    return next((path for name, path in zones if name == CPU[-1]), None)


def cpu_temp():
    v = read(cpu_file() or "")
    return int(v) / 1000 if v and v.lstrip("-").isdigit() else None


def clock_by_net(out=None):
    """Whether the internet keeps this clock right, and not this device's own GPS: by chrony, or by what the system says where there is no chrony."""
    out = out or _out
    f = out("chronyc", "-c", "tracking").split(",")
    if len(f) > 13:
        return f[1] != "GPS" and f[13].strip() == "Normal"
    return out("timedatectl", "show", "-p", "NTPSynchronized", "--value").strip() == "yes"


def tablet_status():
    """Everything for the System page. Runs several programs, so never call it on the screen's thread."""
    st = battery_status()
    temps = {}
    for z in glob.glob("/sys/class/thermal/thermal_zone*"):
        t = read(f"{z}/type")
        v = read(f"{z}/temp")
        if t and v and v.lstrip("-").isdigit():
            temps[t] = int(v) / 1000
    st["temps"] = temps
    st["cpu"] = cpu_temp()
    st["heater"] = store.read_json("/run/fzg1-warmup/state")
    st["profile"] = _out("powerprofilesctl", "get").strip()
    for line in _out("chronyc", "-n", "tracking").splitlines():
        if line.startswith("Reference ID"):
            st["clock_ref"] = line.split("(")[-1].rstrip(")") if "(" in line else line.split(":")[1].strip()
        elif line.startswith("System time"):
            st["clock_off"] = line.split(":", 1)[1].strip()
        elif line.startswith("Leap status"):
            st["clock_leap"] = line.split(":", 1)[1].strip()
    wifi = _out("nmcli", "-t", "-f", "active,ssid", "dev", "wifi", "list", "--rescan", "no").splitlines()
    st["wifi"] = next((w[4:].replace("\\:", ":") for w in wifi if w.startswith("yes:")), "")
    if st["wifi"] and os.environ.get("TD_TOUR"):    # a picture taken for others never shows the name of the network
        st["wifi"] = "Truck"
    vfs = os.statvfs(HOME)
    st["disk_free_gb"] = vfs.f_bavail * vfs.f_frsize / 1e9
    st["uptime_h"] = float(read("/proc/uptime", "0").split()[0]) / 3600
    return st
