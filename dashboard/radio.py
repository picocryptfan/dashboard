"""Radio side of Grid Square: WSJT-X / JS8Call listeners, spot database,
propagation data (offline greyline, cached online solar + ionosonde MUF)."""
import calendar
import json
import math
import os
import re
import socket
import struct
import threading
import time
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

import doors
import store

HOME = os.path.expanduser("~")
DATA = f"{HOME}/.local/share/gridsquare"
CACHE = f"{HOME}/.cache/gridsquare"
WSJTX_PORT = 2237
WSJTX_MCAST = "224.0.0.73"
JS8_PORT = 2242

BANDS = [  # name, low Hz, high Hz, colour
    ("160m", 1_800_000, 2_000_000, (0.55, 0.0, 0.55)),
    ("80m", 3_500_000, 4_000_000, (0.35, 0.2, 0.9)),
    ("60m", 5_250_000, 5_450_000, (0.2, 0.45, 1.0)),
    ("40m", 7_000_000, 7_300_000, (0.0, 0.65, 0.95)),
    ("30m", 10_100_000, 10_150_000, (0.0, 0.7, 0.6)),
    ("20m", 14_000_000, 14_350_000, (0.1, 0.7, 0.1)),
    ("17m", 18_068_000, 18_168_000, (0.55, 0.75, 0.0)),
    ("15m", 21_000_000, 21_450_000, (0.9, 0.75, 0.0)),
    ("12m", 24_890_000, 24_990_000, (1.0, 0.5, 0.0)),
    ("10m", 28_000_000, 29_700_000, (0.95, 0.2, 0.1)),
    ("6m", 50_000_000, 54_000_000, (0.85, 0.0, 0.4)),
    ("2m", 144_000_000, 148_000_000, (0.5, 0.3, 0.2)),
    ("1.25m", 222_000_000, 225_000_000, (0.6, 0.45, 0.3)),
    ("70cm", 430_000_000, 450_000_000, (0.75, 0.6, 0.45)),
    ("33cm", 902_000_000, 928_000_000, (0.6, 0.6, 0.6)),
    ("23cm", 1_240_000_000, 1_300_000_000, (0.8, 0.8, 0.8)),
]
BAND_COLOUR = {b[0]: b[3] for b in BANDS}


def band_of(freq):
    for name, lo, hi, _ in BANDS:
        if lo <= freq <= hi:
            return name
    return "?"


GRID_RE = re.compile(r"^[A-R]{2}[0-9]{2}([a-xA-X]{2})?$")
CALL_RE = re.compile(r"^[A-Z0-9/]*[0-9][A-Z0-9/]*$")


def parse_ft_message(msg):
    """Return (sender_call, grid_or_None) from an FT8/FT4/etc. message."""
    t = [x.strip("<>") for x in msg.upper().split()]
    if not t:
        return None, None
    grid = t[-1] if GRID_RE.match(t[-1]) and t[-1] != "RR73" else None
    if t[0] == "CQ":
        rest = t[1:-1] if grid else t[1:]
        cands = [x for x in rest if CALL_RE.match(x) and len(x) >= 3]
        return (cands[-1] if cands else None), grid
    if len(t) >= 2:
        c = t[1]
        return (c if CALL_RE.match(c) and len(c) >= 3 else None), grid
    return None, None


# ------------------------------------------------------------------ database
KEEP_S = 30 * 86400     # how long heard stations are kept


class SpotDB:
    def __init__(self, path=None):
        self.db = store.open_db(path or f"{DATA}/spots.db")
        self.lock = threading.Lock()
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS spots (ts REAL, call TEXT, grid TEXT, snr INTEGER,
                freq INTEGER, band TEXT, mode TEXT, src TEXT, msg TEXT);
            CREATE INDEX IF NOT EXISTS spots_ts ON spots(ts);
            CREATE TABLE IF NOT EXISTS grids (call TEXT PRIMARY KEY, grid TEXT, ts REAL);
        """)
        self.db.execute("DELETE FROM spots WHERE ts<?", (time.time() - KEEP_S,))
        self.db.commit()
        self.version = 0

    def known_grid(self, call):
        with self.lock:
            r = self.db.execute("SELECT grid FROM grids WHERE call=?", (call,)).fetchone()
        return r[0] if r else None

    def add(self, call, grid, snr, freq, mode, src, msg="", at=None):
        if not call:
            return
        now = at or time.time()
        with self.lock:
            if grid:
                self.db.execute("INSERT OR REPLACE INTO grids VALUES (?,?,?)", (call, grid, now))
            else:
                r = self.db.execute("SELECT grid FROM grids WHERE call=?", (call,)).fetchone()
                grid = r[0] if r else None
            if not grid:
                return
            self.db.execute("INSERT INTO spots VALUES (?,?,?,?,?,?,?,?,?)",
                            (now, call, grid, snr, freq, band_of(freq), mode, src, msg))
            self.db.commit()
            self.version += 1

    def recent(self, seconds, limit):
        """The last reports, newest first: (ts, call, grid, snr, freq, band, mode, src)."""
        with self.lock:
            return self.db.execute("SELECT ts, call, grid, snr, freq, band, mode, src FROM spots WHERE ts>? "
                                   "ORDER BY ts DESC LIMIT ?", (time.time() - seconds, limit)).fetchall()

    def latest(self, seconds, band=None):
        """Returns (each station's last report, newest first; the best SNR in each 4-character grid)."""
        where, args = "ts>?", [time.time() - seconds]
        if band and band != "All":
            where += " AND band=?"
            args.append(band)
        with self.lock:
            # with a single max(), SQLite takes the other columns from the row that has it
            last = self.db.execute(f"SELECT max(ts), call, grid, snr, freq, band, mode, src, count(*) FROM spots "
                                   f"WHERE {where} GROUP BY call ORDER BY 1 DESC", args).fetchall()
            best = dict(self.db.execute(f"SELECT call, max(snr) FROM spots WHERE {where} GROUP BY call", args))
            heat = dict(self.db.execute(f"SELECT substr(grid,1,4), max(snr) FROM spots WHERE {where} GROUP BY 1",
                                        args))
        keys = ("ts", "call", "grid", "snr", "freq", "band", "mode", "src", "count")
        return [{**dict(zip(keys, r)), "best": best[r[1]]} for r in last], heat


# ------------------------------------------------------------------ WSJT-X UDP
class QReader:
    def __init__(self, b):
        self.b, self.o = b, 0

    def u32(self):
        v = struct.unpack_from(">I", self.b, self.o)[0]; self.o += 4; return v

    def i32(self):
        v = struct.unpack_from(">i", self.b, self.o)[0]; self.o += 4; return v

    def u64(self):
        v = struct.unpack_from(">Q", self.b, self.o)[0]; self.o += 8; return v

    def f64(self):
        v = struct.unpack_from(">d", self.b, self.o)[0]; self.o += 8; return v

    def boolean(self):
        v = self.b[self.o] != 0; self.o += 1; return v

    def utf8(self):
        n = self.u32()
        if n == 0xFFFFFFFF:
            return ""
        v = self.b[self.o:self.o + n].decode("utf-8", "replace"); self.o += n; return v


def wait_for_port(sock, host, port, status):
    """Bind the socket, waiting for the port if another program has it."""
    while True:
        try:
            sock.bind((host, port))
            status(f"listening UDP {port}")
            return
        except OSError as e:
            status(f"port {port} busy ({e.strerror})")
            time.sleep(30)


class WSJTXListener(threading.Thread):
    def __init__(self, db, status_cb, settings=None):
        super().__init__(daemon=True)
        self.db, self.status_cb, self.settings = db, status_cb, settings if settings is not None else {}
        self.dial = {}   # client id -> (dial freq, mode)
        self.on_log = None  # callable(adif_text, source)

    def run(self):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
        except (AttributeError, OSError):
            pass
        wait_for_port(s, "", WSJTX_PORT, lambda msg: self.status_cb("wsjtx", f"WSJT-X: {msg}"))
        # WSJT-X may send to a multicast address, on the tablet itself ("lo") or on the network, which may
        # not be up yet: keep trying to join
        todo = {"127.0.0.1", "0.0.0.0"}
        s.settimeout(30)
        while True:
            for a in list(todo):
                try:
                    s.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP,
                                 socket.inet_aton(WSJTX_MCAST) + socket.inet_aton(a))
                    todo.remove(a)
                except OSError:
                    pass
            try:
                data, (addr, _port) = s.recvfrom(65535)
                if doors.welcome("wsjtx", addr, self.settings):
                    self.handle(data)
            except TimeoutError:
                continue
            except Exception:           # not from WSJT-X, or damaged: keep listening
                continue

    def handle(self, data):
        r = QReader(data)
        if r.u32() != 0xADBCCBDA:
            return
        r.u32()
        mtype = r.u32()
        cid = r.utf8()
        if mtype == 1:  # Status
            dial = r.u64()
            mode = r.utf8()
            self.dial[cid] = (dial, mode)
            self.status_cb("wsjtx", f"WSJT-X: {dial / 1e6:.3f} MHz {mode}")
        elif mtype == 2:  # Decode
            r.boolean()
            r.u32()
            snr = r.i32()
            r.f64()
            df = r.u32()
            mode = r.utf8()
            msg = r.utf8()
            dial, dmode = self.dial.get(cid, (0, ""))
            call, grid = parse_ft_message(msg)
            self.db.add(call, grid, snr, dial + df, dmode or mode, cid or "WSJT-X", msg)
        elif mtype == 12 and self.on_log:  # LoggedADIF
            self.on_log(r.utf8(), cid or "WSJT-X")


# ------------------------------------------------------------------ JS8Call UDP API
class JS8Listener(threading.Thread):
    def __init__(self, db, status_cb):
        super().__init__(daemon=True)
        self.db, self.status_cb = db, status_cb
        self.on_log = None  # callable(adif_text, source)

    def run(self):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        wait_for_port(s, "127.0.0.1", JS8_PORT, lambda msg: self.status_cb("js8", f"JS8Call: {msg}"))
        while True:
            data, _ = s.recvfrom(65535)
            for line in data.decode("utf-8", "replace").splitlines():
                try:
                    self.handle(json.loads(line))
                except Exception:       # not from JS8Call, or damaged: keep listening
                    continue

    def handle(self, m):
        t = m.get("type", "")
        p = m.get("params", {}) or {}
        if t in ("RX.SPOT", "RX.DIRECTED", "RX.ACTIVITY"):
            call = (p.get("CALL") or p.get("FROM") or "").upper().strip()
            grid = (p.get("GRID") or "").strip()
            grid = grid if GRID_RE.match(grid[:6] if len(grid) >= 6 else grid[:4]) else ""
            snr = p.get("SNR")
            freq = int(p.get("FREQ") or 0) or int(p.get("DIAL") or 0) + int(p.get("OFFSET") or 0)
            if call and snr is not None:
                self.db.add(call, grid[:6] or None, int(snr), freq, "JS8", "JS8Call", m.get("value", ""))
        elif t == "LOG.QSO" and self.on_log:
            adif = m.get("value") or ""
            if "<call:" not in adif.lower():  # build a minimal ADIF record from params
                def f(k, v):
                    v = str(v or "")
                    return f"<{k}:{len(v)}>{v}" if v else ""
                on = int(p.get("UTC.ON") or p.get("UTC") or time.time() * 1000) / 1000
                tt = time.gmtime(on)
                adif = (f("call", p.get("CALL")) + f("gridsquare", p.get("GRID")) +
                        f("freq", f"{int(p.get('FREQ') or 0) / 1e6:.6f}" if p.get("FREQ") else "") +
                        f("mode", p.get("MODE") or "JS8") + f("submode", p.get("SUBMODE")) +
                        f("rst_sent", p.get("RPT.SENT")) + f("rst_rcvd", p.get("RPT.RECV")) +
                        f("name", p.get("NAME")) + f("comment", p.get("COMMENTS")) +
                        f("qso_date", time.strftime("%Y%m%d", tt)) + f("time_on", time.strftime("%H%M%S", tt)) +
                        "<eor>")
            self.on_log(adif, "JS8Call")
        elif t == "STATION.STATUS" or t == "RIG.FREQ":
            dial = p.get("DIAL") or p.get("FREQ")
            if dial:
                self.status_cb("js8", f"JS8Call: {int(dial) / 1e6:.3f} MHz")


# ------------------------------------------------------------------ sun / greyline
def sun_position(ts=None):
    """Return (declination_deg, subsolar_lon_deg) for a UNIX time."""
    d = datetime.fromtimestamp(ts or time.time(), timezone.utc)
    n = (d - datetime(2000, 1, 1, 12, tzinfo=timezone.utc)).total_seconds() / 86400
    L = math.radians((280.460 + 0.9856474 * n) % 360)
    g = math.radians((357.528 + 0.9856003 * n) % 360)
    lam = L + math.radians(1.915) * math.sin(g) + math.radians(0.020) * math.sin(2 * g)
    eps = math.radians(23.439 - 0.0000004 * n)
    dec = math.asin(math.sin(eps) * math.sin(lam))
    ra = math.atan2(math.cos(eps) * math.sin(lam), math.cos(lam))
    gmst = (18.697374558 + 24.06570982441908 * n) % 24
    sublon = (math.degrees(ra) - gmst * 15 + 540) % 360 - 180
    return math.degrees(dec), sublon


def sun_elevation(lat, lon, dec, sublon):
    la, de = math.radians(lat), math.radians(dec)
    h = math.radians(lon - sublon)
    return math.degrees(math.asin(math.sin(la) * math.sin(de) + math.cos(la) * math.cos(de) * math.cos(h)))


# ------------------------------------------------------------------ online propagation (cached)
class PropData(threading.Thread):
    SOLAR = "https://www.hamqsl.com/solarxml.php"
    KC2G = "https://prop.kc2g.com/api/stations.json"

    def __init__(self, cb):
        super().__init__(daemon=True)
        self.cb = cb
        self.path = f"{CACHE}/propagation.json"
        self.data = store.read_json(self.path, {})

    def fetch(self, url):
        req = urllib.request.Request(url, headers={"User-Agent": store.UA})
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.read()

    def space_weather(self):
        return space_weather(lambda name: self.fetch("https://services.swpc.noaa.gov/" + name))

    def run(self):
        self.cb(self.data)
        while True:
            changed = False
            try:
                root = ET.fromstring(self.fetch(self.SOLAR))
                sd = root.find("solardata")
                g = lambda k: (sd.findtext(k) or "").strip()
                self.data["solar"] = {k: g(k) for k in ("updated", "solarflux", "aindex", "kindex",
                                                        "xray", "sunspots", "geomagfield", "signalnoise")}
                self.data["solar"]["bands"] = [
                    {"band": b.get("name"), "time": b.get("time"), "cond": (b.text or "").strip()}
                    for b in sd.iter("band") if b.get("name")]
                self.data["solar"]["vhf"] = [
                    {"name": p.get("name"), "loc": p.get("location"), "cond": (p.text or "").strip()}
                    for p in sd.iter("phenomenon")]
                self.data["solar_fetched"] = time.time()
                changed = True
            except Exception:
                pass
            try:
                stations = json.loads(self.fetch(self.KC2G))
                now = datetime.now(timezone.utc)
                out = []
                for s in stations:
                    try:
                        t = datetime.fromisoformat(s["time"]).replace(tzinfo=timezone.utc)
                        if (now - t).total_seconds() > 3 * 3600 or s.get("mufd") is None:
                            continue
                        lon = float(s["station"]["longitude"])
                        lon = lon - 360 if lon > 180 else lon
                        out.append({"lat": float(s["station"]["latitude"]), "lon": lon,
                                    "name": s["station"]["name"], "mufd": s["mufd"],
                                    "fof2": s.get("fof2"), "time": s["time"]})
                    except (KeyError, ValueError, TypeError):
                        continue
                self.data["muf"] = out
                self.data["muf_fetched"] = time.time()
                changed = True
            except Exception:
                pass
            try:
                self.data["space"] = self.space_weather()
                self.data["space_fetched"] = time.time()
                changed = True
            except Exception:
                pass
            if changed:
                store.write_json(self.path, self.data)
                self.cb(self.data)
            time.sleep(1800 if changed else 60)


def space_weather(get):
    """NOAA's space weather, from their small data files. get(name): the file's contents."""
    stamp = lambda t: calendar.timegm(time.strptime(t[:19].replace(" ", "T"), "%Y-%m-%dT%H:%M:%S"))      # noqa: E731
    out = {"kp": [[stamp(r["time_tag"]), float(r["kp"]), r["observed"]]
                  for r in json.loads(get("products/noaa-planetary-k-index-forecast.json")) if r.get("kp") is not None]}
    now = json.loads(get("products/noaa-scales.json"))["0"]
    out["scales"] = {k: (now.get(k) or {}).get("Scale") for k in "RSG"}
    for name, key, field in (("products/summary/solar-wind-speed.json", "wind", "proton_speed"),
                             ("products/summary/solar-wind-mag-field.json", "bz", "bz_gsm")):
        out[key] = (json.loads(get(name)) or [{}])[0].get(field)
    flare = (json.loads(get("json/goes/primary/xray-flares-latest.json")) or [{}])[0]
    out["flare_now"] = flare.get("current_class")
    if flare.get("max_class") and flare.get("max_time"):
        out["flare_max"], out["flare_at"] = flare["max_class"], stamp(flare["max_time"])
    out["drap"] = absorption_table(get("text/drap_global_frequencies.txt").decode("ascii", "replace"))
    return out


def k_index(prop):
    """The latest measured K index: NOAA's, else the one HamQSL passes on; None if unknown. The same on every page."""
    seen = [k for _t, k, what in (prop.get("space") or {}).get("kp") or [] if what == "observed"]
    if seen and time.time() - prop.get("space_fetched", 0) < 6 * 3600:
        return seen[-1]
    try:
        return float((prop.get("solar") or {}).get("kindex"))
    except (TypeError, ValueError):
        return None


def absorption_table(text):
    """NOAA's table of the highest frequency (MHz) that is weakened, by latitude and longitude; None if it is all 0."""
    rows = [r for r in text.splitlines() if r.strip() and not r.startswith("#")]
    lon = [float(v) for v in rows[0].split()]
    lat, mhz = [], []
    for r in rows[1:]:
        if "|" in r:
            a, b = r.split("|")
            lat.append(float(a))
            mhz.append([float(v) for v in b.split()])
    if not lat or any(len(r) != len(lon) for r in mhz):
        raise ValueError("not the table we know")
    return {"lat": lat, "lon": lon, "mhz": mhz} if any(map(any, mhz)) else None


def sun_events(lat, lon, day_ts=None):
    """Return dict of local-day events (UNIX ts): dawn, sunrise, sunset, dusk (None if no crossing)."""
    lt = time.localtime(day_ts or time.time())
    midnight = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1))
    ev = {"dawn": None, "sunrise": None, "sunset": None, "dusk": None}
    prev = None
    for m in range(0, 24 * 60 + 1, 2):
        t = midnight + m * 60
        dec, sub = sun_position(t)
        el = sun_elevation(lat, lon, dec, sub)
        if prev is not None:
            for name_up, name_dn, thr in (("sunrise", "sunset", -0.833), ("dawn", "dusk", -6.0)):
                if prev[1] < thr <= el and ev[name_up] is None:
                    ev[name_up] = prev[0] + (t - prev[0]) * (thr - prev[1]) / (el - prev[1])
                elif prev[1] >= thr > el and ev[name_dn] is None:
                    ev[name_dn] = prev[0] + (t - prev[0]) * (prev[1] - thr) / (prev[1] - el)
        prev = (t, el)
    return ev
