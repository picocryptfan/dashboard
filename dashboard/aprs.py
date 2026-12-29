"""APRS receive for the Dashboard.

Sources (both receive-only, nothing is ever transmitted):
  * Direwolf KISS TCP on 127.0.0.1:8001 (radio + sound card, works offline)
  * APRS-IS (rotate.aprs2.net:14580, read-only login, only the stations within a set distance of the tablet)
Parses uncompressed, compressed and Mic-E positions, objects and items, weather.
"""
import re
import socket
import threading
import time

import lastheard
from geo import km_apart

APRS_IS = ("rotate.aprs2.net", 14580)
KISS = ("127.0.0.1", 8001)
EXPIRE = 2 * 3600
RANGE_KM = (250, 2000)          # how far around the tablet stations are asked for: at least (and at first), at most

# symbol code (primary table) -> (short name, colour)
SYMBOLS = {
    ">": ("car", (0.85, 0.2, 0.2)), "k": ("truck", (0.85, 0.2, 0.2)), "u": ("truck", (0.85, 0.2, 0.2)),
    "v": ("van", (0.85, 0.2, 0.2)), "j": ("jeep", (0.85, 0.2, 0.2)), "R": ("RV", (0.85, 0.2, 0.2)),
    "<": ("motorcycle", (0.85, 0.2, 0.2)), "b": ("bike", (0.85, 0.2, 0.2)), "[": ("hiker", (0.9, 0.45, 0.1)),
    "s": ("boat", (0.1, 0.45, 0.9)), "Y": ("yacht", (0.1, 0.45, 0.9)), "C": ("canoe", (0.1, 0.45, 0.9)),
    "-": ("home", (0.3, 0.6, 0.3)), "_": ("weather", (0.1, 0.6, 0.7)), "#": ("digipeater", (0.2, 0.6, 0.2)),
    "&": ("gateway", (0.5, 0.3, 0.7)), "r": ("repeater", (0.5, 0.3, 0.7)), "'": ("aircraft", (0.3, 0.3, 0.6)),
    "^": ("aircraft", (0.3, 0.3, 0.6)), "O": ("balloon", (0.8, 0.3, 0.6)), "y": ("yagi", (0.3, 0.6, 0.3)),
    "a": ("ambulance", (0.9, 0.1, 0.1)), "f": ("fire truck", (0.9, 0.1, 0.1)), "!": ("emergency", (1, 0, 0)),
}


ALT_SYMBOLS = {
    "#": ("digipeater", (0.2, 0.6, 0.2)), "&": ("gateway", (0.5, 0.3, 0.7)), "a": ("ARES/club", (0.5, 0.3, 0.7)),
    "r": ("repeater", (0.5, 0.3, 0.7)), "_": ("weather", (0.1, 0.6, 0.7)), "s": ("boat", (0.1, 0.45, 0.9)),
    ">": ("car", (0.85, 0.2, 0.2)), "k": ("SUV/ATV", (0.85, 0.2, 0.2)), "u": ("truck", (0.85, 0.2, 0.2)),
    "-": ("home", (0.3, 0.6, 0.3)), "j": ("work zone", (0.9, 0.45, 0.1)), "!": ("emergency", (1, 0, 0)),
    "n": ("node", (0.5, 0.3, 0.7)), "A": ("box", (0.45, 0.45, 0.5)), "'": ("crash site", (1, 0, 0)),
}


def symbol_info(table, code):
    if table == "/":
        return SYMBOLS.get(code, ("station", (0.45, 0.45, 0.5)))
    return ALT_SYMBOLS.get(code, ("station", (0.45, 0.45, 0.5)))


def _uncomp(s):
    """'4903.50N/07201.75W-' style. Returns lat, lon, table, code, rest or None."""
    m = re.match(r"(\d{2})([\d ]{2}\.[\d ]{2})([NS])(.)(\d{3})([\d ]{2}\.[\d ]{2})([EW])(.)", s)
    if not m:
        return None
    lat = int(m.group(1)) + float(m.group(2).replace(" ", "0")) / 60
    lon = int(m.group(5)) + float(m.group(6).replace(" ", "0")) / 60
    if m.group(3) == "S":
        lat = -lat
    if m.group(7) == "W":
        lon = -lon
    return lat, lon, m.group(4), m.group(8), s[19:]


def _b91(s):
    v = 0
    for c in s:
        v = v * 91 + ord(c) - 33
    return v


def _comp(s):
    """Compressed position '/YYYYXXXX$csT'."""
    if len(s) < 13:
        return None
    table = s[0]
    if not (table in "/\\" or table.isalnum()):
        return None
    try:
        lat = 90 - _b91(s[1:5]) / 380926.0
        lon = -180 + _b91(s[5:9]) / 190463.0
    except Exception:
        return None
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None
    code = s[9]
    cs = s[10:12]
    course = speed = None
    if cs[0] != " " and 0 <= ord(cs[0]) - 33 <= 89:
        course = (ord(cs[0]) - 33) * 4
        speed = (1.08 ** (ord(cs[1]) - 33) - 1) * 1.852  # knots -> km/h
    return lat, lon, table, code, s[13:], course, speed


def _mic_e(dest, info):
    dest = dest.split("-")[0]
    if len(dest) < 6 or len(info) < 9:
        return None
    digs = []
    for c in dest[:6]:
        if c.isdigit():
            digs.append(int(c))
        elif "A" <= c <= "J":
            digs.append(ord(c) - 65)
        elif "P" <= c <= "Y":
            digs.append(ord(c) - 80)
        elif c in "KLZ":
            digs.append(0)
        else:
            return None
    lat = digs[0] * 10 + digs[1] + (digs[2] * 10 + digs[3] + (digs[4] * 10 + digs[5]) / 100) / 60
    north = "P" <= dest[3] <= "Z"
    off100 = "P" <= dest[4] <= "Z"
    west = "P" <= dest[5] <= "Z"
    d = ord(info[1]) - 28
    if off100:
        d += 100
    if 180 <= d <= 189:
        d -= 80
    elif 190 <= d <= 199:
        d -= 190
    m = ord(info[2]) - 28
    if m >= 60:
        m -= 60
    h = ord(info[3]) - 28
    lon = d + (m + h / 100) / 60
    sp = (ord(info[4]) - 28) * 10 + (ord(info[5]) - 28) // 10
    if sp >= 800:
        sp -= 800
    cse = ((ord(info[5]) - 28) % 10) * 100 + ord(info[6]) - 28
    if cse >= 400:
        cse -= 400
    lat = lat if north else -lat
    lon = -lon if west else lon
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None
    return lat, lon, info[8], info[7], info[9:], cse or None, sp * 1.852


def _cse_spd(rest, code):
    if code == "_":                     # a weather station: these numbers are its wind
        return None, None, rest
    m = re.match(r"(\d{3})/(\d{3})", rest)
    if m and m.group(1) != "000":
        return int(m.group(1)), int(m.group(2)) * 1.852, rest[7:]
    return None, None, rest


def _weather(rest):
    w = {}
    for k, pat in (("wind_dir", r"^(\d{3})/"), ("wind", r"^\d{3}/(\d{3})"), ("gust", r"g(\d{3})"),
                   ("temp", r"t(-?\d{2,3})"), ("hum", r"h(\d{2})"), ("baro", r"b(\d{5})"), ("rain", r"r(\d{3})")):
        m = re.search(pat, rest)
        if m:
            w[k] = int(m.group(1))
    if "temp" in w:
        w["temp_c"] = round((w["temp"] - 32) * 5 / 9, 1)
    if "wind" in w:
        w["wind_kmh"] = round(w["wind"] * 1.609)
    if "gust" in w:
        w["gust_kmh"] = round(w["gust"] * 1.609)
    if "rain" in w:
        w["rain_mm_h"] = round(w["rain"] * 0.254, 1)        # hundredths of an inch in the last hour
    if "hum" in w and w["hum"] == 0:
        w["hum"] = 100
    if "baro" in w:
        w["baro_kpa"] = w["baro"] / 100
    return w


def parse(line):
    """Parse a TNC2 line 'SRC>DEST,PATH:info'. Returns dict or None."""
    try:
        head, info = line.split(":", 1)
        src, rest = head.split(">", 1)
        dest = rest.split(",")[0]
        path = rest.split(",")[1:]
    except ValueError:
        return None
    if not info:
        return None
    name = src
    t = info[0]
    pos = None
    kind = "station"
    if t in "!=/@":
        body = info[1:]
        if t in "/@":
            body = body[7:]  # timestamp
        pos = _uncomp(body)
        if pos:
            lat, lon, table, code, rest_ = pos
            cse, spd, rest_ = _cse_spd(rest_, code)
            pos = (lat, lon, table, code, rest_, cse, spd)
        else:
            pos = _comp(body)
    elif t in "`'":
        pos = _mic_e(dest, info)
    elif t == ";" and len(info) > 18:
        name = info[1:10].strip()
        kind = "object" if info[10] == "*" else "killed"
        body = info[18:]
        p = _uncomp(body)
        if p:
            cse, spd, r_ = _cse_spd(p[4], p[3])
            pos = (p[0], p[1], p[2], p[3], r_, cse, spd)
        else:
            pos = _comp(body)
    elif t == ")":
        m = re.match(r"\)([^!_]{3,9})([!_])(.*)", info)
        if m:
            name, body = m.group(1).strip(), m.group(3)
            kind = "object" if m.group(2) == "!" else "killed"
            p = _uncomp(body)
            pos = (p[0], p[1], p[2], p[3], p[4], None, None) if p else _comp(body)
    if not pos:
        return None
    lat, lon, table, code, comment, cse, spd = pos
    sname, col = symbol_info(table, code)
    d = {"call": name, "src": src, "lat": lat, "lon": lon, "table": table, "code": code,
         "kind": kind, "sym": sname, "col": col, "course": cse, "speed": spd,
         "comment": re.sub(r"[^\x20-\x7e]", "", comment or "")[:120].strip(),
         "path": ",".join(path), "ts": time.time()}
    if code == "_":
        w = d["wx"] = _weather(comment or "")
        if cse is not None:             # compressed position: the wind is where course and speed would be
            w.update(wind_dir=cse, wind_kmh=round(spd))
            d["course"] = d["speed"] = None
    return d


# ---------------------------------------------------------------- AX.25 / KISS
def _ax25_addr(b):
    call = "".join(chr(c >> 1) for c in b[:6]).strip()
    ssid = (b[6] >> 1) & 0x0F
    return call + (f"-{ssid}" if ssid else ""), bool(b[6] & 0x80), bool(b[6] & 0x01)


def ax25_to_tnc2(frame):
    if len(frame) < 16:
        return None
    dest, _, _ = _ax25_addr(frame[0:7])
    src, _, last = _ax25_addr(frame[7:14])
    path, i = [], 14
    while not last and i + 7 <= len(frame):
        a, h, last = _ax25_addr(frame[i:i + 7])
        path.append(a + ("*" if h else ""))
        i += 7
    if i + 2 > len(frame) or frame[i] != 0x03 or frame[i + 1] != 0xF0:
        return None
    info = frame[i + 2:].decode("latin-1", "replace").rstrip("\r\n")
    return f"{src}>{','.join([dest] + path)}:{info}"


class APRS(threading.Thread):
    def __init__(self, app):
        super().__init__(daemon=True)
        self.app = app
        self.stations = {}
        self.lock = threading.Lock()
        self.rf_status = "Direwolf not running"
        self.is_status = "off"
        self.sock = None            # the connection to the internet server
        self.asked = None           # the area asked for there: (lat, lon, km)

    def run(self):
        threading.Thread(target=self.kiss_loop, daemon=True).start()
        threading.Thread(target=self.is_loop, daemon=True).start()
        while True:
            time.sleep(60)
            cut, net = time.time() - EXPIRE, self.is_status.startswith("connected")       # those from the internet come again within that time
            with self.lock:
                there = {k: v for k, v in self.stations.items() if v["kind"] != "killed"}
                self.stations = lastheard.kept("aprs", there, self.app.state.get("last_heard", "always"), live=lambda o: net and o["via"] != "RF" and o["ts"] < cut)

    @property
    def status(self):
        return f"RF: {self.rf_status} · Internet: {self.is_status}"

    def ingest(self, line, via):
        try:
            d = parse(line) if line else None
        except Exception:               # garbled on the air: one bad packet must not end reception
            return
        if d:
            self.put(d, via)

    def put(self, d, via):
        """A station that was heard. An older message never moves it back."""
        d["via"] = via
        with self.lock:
            old = self.stations.get(d["call"])
            if old and old.get("via") == "RF" and via != "RF" and time.time() - old["ts"] < 600:
                return  # prefer the RF copy
            if old and old["ts"] > d["ts"]:
                return
            if old and old.get("track") is not None:
                d["track"] = old["track"]
            else:
                d["track"] = []
            if not old or abs(old["lat"] - d["lat"]) + abs(old["lon"] - d["lon"]) > 1e-4:
                d["track"] = (d["track"] + [(d["lat"], d["lon"])])[-40:]
            self.stations[d["call"]] = d
        self.app.feed_updated()

    def kiss_loop(self):
        while True:
            try:
                with socket.create_connection(KISS, timeout=5) as s:
                    s.settimeout(None)
                    self.rf_status = "Direwolf connected"
                    buf = b""
                    while True:
                        d = s.recv(4096)
                        if not d:
                            break
                        buf += d
                        while buf.count(b"\xc0") >= 2:
                            st = buf.index(b"\xc0")
                            en = buf.index(b"\xc0", st + 1)
                            fr, buf = buf[st + 1:en], buf[en:]
                            if not fr or fr[0] & 0x0F != 0:
                                continue
                            fr = fr[1:].replace(b"\xdb\xdc", b"\xc0").replace(b"\xdb\xdd", b"\xdb")
                            self.ingest(ax25_to_tnc2(fr), "RF")
            except OSError:
                pass
            self.rf_status = "Direwolf not running"
            time.sleep(15)

    def ask_area(self):
        """Tell the server which stations to send. It knows only roughly where the tablet is (0.1 degree)."""
        lat, lon, km = self.app.aprs_area()
        old, self.asked = self.asked, (round(lat, 1), round(lon, 1), int(km))
        self.is_status = f"connected, {self.asked[2]:,} km around you (receive only)"
        if old and self.asked[2] < old[2]:              # a smaller area: what is outside it goes
            with self.lock:
                for k in [k for k, v in self.stations.items()
                          if v.get("via") == "APRS-IS" and km_apart(lat, lon, v["lat"], v["lon"]) > km + 10]:
                    del self.stations[k]
        return "filter r/{:.1f}/{:.1f}/{}".format(*self.asked)

    def new_area(self):
        """The area has been changed, or we have moved: the open connection gets the new one."""
        if self.sock:
            try:
                self.sock.sendall(f"#{self.ask_area()}\r\n".encode())
            except OSError:
                pass                # the reading side notices and connects again

    def is_loop(self):
        import feeds
        while True:
            if not (self.app.layer_on("aprs") and feeds.Online.ok()):
                self.is_status = "off" if not self.app.layer_on("aprs") else "offline"
                time.sleep(3)
                continue
            try:
                with socket.create_connection(APRS_IS, timeout=15) as s:
                    # receive only, so without the callsign
                    s.sendall(f"user RXONLY pass -1 vers TruckDashboard 1.0 {self.ask_area()}\r\n".encode())
                    s.settimeout(60)
                    self.sock = s
                    for raw in s.makefile("rb"):
                        line = raw.decode("latin-1", "replace").strip()
                        if line and not line.startswith("#"):
                            self.ingest(line, "APRS-IS")
                        if not self.app.layer_on("aprs"):
                            break
                        lat, lon, km = self.app.aprs_area()
                        if km_apart(*self.asked[:2], lat, lon) > km / 5:
                            self.new_area()
            except OSError:
                self.is_status = "connection failed"
            self.sock = None
            time.sleep(5)
