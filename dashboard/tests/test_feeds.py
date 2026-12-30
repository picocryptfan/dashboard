# NEEDS THE DEVICE'S OWN SERVICES (the clock's): no_net.sh leaves it the network
"""Checks of the radio feeds, weather, tides, battery alarm and logbook (no network, no radio, temporary files).
Run: python3 tests/test_feeds.py"""
import shutil
import io
import json
import os
import socket
import struct
import sys
import tempfile
import threading
import time
from datetime import datetime, timedelta, timezone

os.environ.setdefault("TD_TOUR", tempfile.mkdtemp())        # nothing the tests do is saved
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import aprs       # noqa: E402
import feeds      # noqa: E402
import freqdb     # noqa: E402
import govpace    # noqa: E402
import logbook    # noqa: E402
import radio      # noqa: E402
import store      # noqa: E402
import wx         # noqa: E402
from run_tests import run_all  # noqa: E402


govpace.FILE = tempfile.mkdtemp() + "/pace.json"          # not the real downloads' pace


class App:
    me = (43.64, -79.38)
    settings = {}
    updates = 0

    def wx_home(self):
        return *self.me, "", ""

    def feed_updated(self):
        self.updates += 1

    def on_qso_logged(self, rec):
        pass


def wait_for(check, secs=5):
    end = time.monotonic() + secs
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.02)
    return False


# ------------------------------------------------------------------ AIS
def test_ais_position_and_name():
    s = feeds.Ships(App())
    s.nmea("!AIVDM,1,1,,B,177KQJ5000G?tO`K>RA1wUbN0TKH,0*5C")      # the example from the AIS decoding guide
    v = s.ships[477553000]
    assert abs(v["lat"] - 47.58283) < 1e-4 and abs(v["lon"] + 122.34583) < 1e-4, v
    a, b = ("!AIVDM,2,1,1,A,55?MbV02;H;s<HtKR20EHE:0@T4@Dn2222222216L961O5Gf0NSQEp6ClRp8,0*1C",
            "!AIVDM,2,2,1,A,88888888880,2*25")
    s.nmea(a)
    s.nmea(b)
    assert s.ships[351759000]["name"] == "EVER DIADEM", s.ships


def test_ais_survives_garbage():
    s = feeds.Ships(App())
    s.UDP_PORT = free_port()
    threading.Thread(target=s.udp_loop, daemon=True).start()
    out = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)

    def send(t):
        out.sendto(t.encode("latin-1"), ("127.0.0.1", s.UDP_PORT))
    time.sleep(0.2)
    for bad in ("!AIVDM", "!AIVDM,2,5,1,A,xx,0*00", "!AIVDM,x,y,,,,", "!AIVDM,1,1,,B,\xff\xfe\x01,0*00", "!AIVDM,2,2,3,A,8,2*25"):
        send(bad)
    send("!AIVDM,1,1,,B,177KQJ5000G?tO`K>RA1wUbN0TKH,0*5C")
    assert wait_for(lambda: 477553000 in s.ships), "reception ended after a bad message"


def test_strangers_on_the_network():
    """Ship reports and WSJT-X's contacts from another computer count only when somebody allowed it; the device's own programs always do."""
    import doors
    assert doors.own("127.0.0.1") and doors.own("127.0.0.53") and doors.own("::1") and not doors.own("192.0.2.7") and not doors.own("what")
    doors.TRIED.clear()
    assert doors.welcome("ships", "127.0.0.1", {}) and doors.words() == ""
    assert not doors.welcome("ships", "192.0.2.7", {}) and doors.words() == "192.0.2.7 sends ship reports"
    assert not doors.welcome("wsjtx", "192.0.2.8", {"others_feed": False}) and doors.words() == "192.0.2.7 sends ship reports, 192.0.2.8 sends what WSJT-X hears"
    assert doors.welcome("ships", "192.0.2.7", {"others_feed": True})
    keep, doors.own = doors.own, lambda _a: False
    try:
        s = feeds.Ships(App())
        s.UDP_PORT = free_port()
        threading.Thread(target=s.udp_loop, daemon=True).start()
        out, good = socket.socket(socket.AF_INET, socket.SOCK_DGRAM), b"!AIVDM,1,1,,B,177KQJ5000G?tO`K>RA1wUbN0TKH,0*5C"
        time.sleep(0.2)
        out.sendto(good, ("127.0.0.1", s.UDP_PORT))
        time.sleep(0.3)
        assert not s.ships
        s.app.settings = {"others_feed": True}
        out.sendto(good, ("127.0.0.1", s.UDP_PORT))
        assert wait_for(lambda: 477553000 in s.ships)
    finally:
        doors.own = keep
        doors.TRIED.clear()


def free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


# ------------------------------------------------------------------ APRS
def test_aprs_weather_keeps_wind():
    d = aprs.parse("CW1234>APRS,TCPIP*:@251200z4338.40N/07922.80W_220/004g012t035h80b10132")
    assert d["code"] == "_" and d["wx"]["wind_dir"] == 220, d
    assert d["wx"]["wind_kmh"] == 6 and d["course"] is None and d["wx"]["temp_c"] == 1.7, d
    assert abs(d["lat"] - 43.64) < 1e-3
    moving = aprs.parse("VE3XX-9>APRS:!4338.40N/07922.80W>088/036 truck")
    assert moving["course"] == 88 and round(moving["speed"]) == 67 and moving["comment"] == "truck", moving


def test_aprs_area():
    """Stations are asked for around the tablet, not around the map; a new distance goes to the open connection."""
    app = App()
    app.area = (43.638, -79.381, 250)
    app.aprs_area = lambda: app.area
    a = aprs.APRS(app)
    assert a.ask_area() == "filter r/43.6/-79.4/250"
    sent = []
    a.sock = type("Sock", (), {"sendall": lambda self, d: sent.append(d)})()
    app.area = (43.638, -79.381, 1500)
    a.new_area()
    assert sent == [b"#filter r/43.6/-79.4/1500\r\n"] and "1,500 km" in a.is_status
    a.ingest("FAR>APRS,TCPIP*:!4042.00N/07400.00W-", "APRS-IS")           # New York
    a.ingest("NEAR>APRS,TCPIP*:!4338.40N/07922.80W-", "APRS-IS")
    a.ingest("FARRF>APRS,WIDE1-1:!4042.00N/07400.00W-", "RF")
    app.area = (43.638, -79.381, 300)
    a.new_area()
    assert set(a.stations) == {"NEAR", "FARRF"}, a.stations.keys()          # what the radio heard stays


def test_aprs_garbage():
    a = aprs.APRS(App())
    for line in (None, "", ":", "A>B:", "A>B:`", "A>SUUUUU:`\x7f\x00\x01", "A>B:=/", "A>B:;x*", ">:!", "\xff" * 80,
                 "A>B:!4614.40N"):
        a.ingest(line, "RF")
    for frame in (b"", b"\x00" * 16, b"\xff" * 40, bytes(range(100))):
        a.ingest(aprs.ax25_to_tnc2(frame), "RF")
    a.ingest("VE3XX-9>APRS:!4338.40N/07922.80W>088/036", "RF")
    assert "VE3XX-9" in a.stations


# ------------------------------------------------------------------ WSJT-X, JS8Call
class DB:
    def __init__(self):
        self.got = []

    def add(self, *a):
        if a[0]:                        # like SpotDB
            self.got.append(a)


def q(s):
    return struct.pack(">I", len(s)) + s.encode()


def test_wsjtx_survives_garbage():
    radio.WSJTX_PORT = free_port()
    db = DB()
    threading.Thread(target=radio.WSJTXListener(db, lambda k, m: None).run, daemon=True).start()
    out = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    time.sleep(0.2)
    head = struct.pack(">II", 0xADBCCBDA, 2)
    for bad in (b"", b"x", head, head + struct.pack(">I", 2) + b"\xff" * 40, os.urandom(200)):
        out.sendto(bad, ("127.0.0.1", radio.WSJTX_PORT))
    out.sendto(head + struct.pack(">I", 1) + q("WSJT-X") + struct.pack(">Q", 14_074_000) + q("FT8"),
               ("127.0.0.1", radio.WSJTX_PORT))
    out.sendto(head + struct.pack(">I", 2) + q("WSJT-X") + b"\x01" + struct.pack(">IidI", 0, -7, 0.1, 1200) + q("~")
               + q("CQ VE3XX FN03"), ("127.0.0.1", radio.WSJTX_PORT))
    assert wait_for(lambda: db.got), "decodes ended after a bad message"
    assert db.got[0][:4] == ("VE3XX", "FN03", -7, 14_075_200), db.got


def test_js8_survives_garbage():
    radio.JS8_PORT = free_port()
    db = DB()
    threading.Thread(target=radio.JS8Listener(db, lambda k, m: None).run, daemon=True).start()
    out = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    time.sleep(0.2)
    for bad in ('[1]', '"x"', '5', '{', 'null', '{"type":"RX.SPOT","params":[1]}', '{"type":"RX.SPOT","params":{"CALL":5}}'):
        out.sendto(bad.encode(), ("127.0.0.1", radio.JS8_PORT))
    out.sendto(json.dumps({"type": "RX.SPOT", "params": {"CALL": "VE3XX", "GRID": "FN03", "SNR": -3, "FREQ": 7078000}})
               .encode(), ("127.0.0.1", radio.JS8_PORT))
    assert wait_for(lambda: db.got), "decodes ended after a bad message"
    assert db.got[0][:4] == ("VE3XX", "FN03", -3, 7078000), db.got


def test_spots_of_a_busy_day_are_all_there():
    db = radio.SpotDB()
    now = time.time()
    with db.lock:
        db.db.executemany("INSERT INTO spots VALUES (?,?,?,?,?,?,?,?,?)", [
            (now - i, f"N{i % 700}X", "FN03" if i % 2 else "FN04", i % 30 - 20, 14_074_000, "20m", "FT8", "t", "")
            for i in range(12_000)])
        db.db.execute("INSERT INTO spots VALUES (?,?,?,?,?,?,?,?,?)",
                      (now - 80_000, "OLD1", "IO91", -9, 7_074_000, "40m", "FT8", "t", ""))
    st, heat = db.latest(86400)
    assert len(st) == 701 and st[-1]["call"] == "OLD1", len(st)
    assert st[0]["call"] == "N0X" and st[0]["count"] == 18 and st[0]["best"] >= st[0]["snr"], st[0]
    assert set(heat) == {"FN03", "FN04", "IO91"}, heat
    assert [s["call"] for s in db.latest(86400, "40m")[0]] == ["OLD1"]
    assert len(db.recent(3600, 40)) == 40


# ------------------------------------------------------------------ weather, tides
def test_old_alerts_disappear():
    w = wx.Weather(App())
    now = datetime.now(timezone.utc)

    def a(name, end):
        return {"name": name, "text": "", "expires": end, "here": True}
    w.data = {"fetched": time.time() - 6 * 3600, "alerts": [
        a("over", (now - timedelta(hours=1)).isoformat()), a("on", (now + timedelta(hours=1)).isoformat()),
        a("z", (now + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")), a("no end", None)]}
    assert [x["name"] for x in w.alerts()] == ["on", "z", "no end"]
    w.data["fetched"] -= 86400
    assert [x["name"] for x in w.alerts()] == ["on", "z"]


def test_saved_weather_belongs_to_its_place():
    """Driven on without internet: the saved forecast is not the one of the next town, and an old measurement is not "now"."""
    w = wx.Weather(App())
    w.data = {"fetched": time.time(), "lat": 43.65, "lon": -79.38, "city": {"now": {"temp": 5}},
              "alerts": [{"name": "Wind", "text": "", "expires": None, "here": True}, {"name": "Snow", "text": "", "expires": None, "here": False}]}
    near, ottawa = (43.80, -79.50), (45.42, -75.70)
    assert w.away(*near) == 0 and w.now(*near) == {"temp": 5} and [x["name"] for x in w.alerts_here(*near)] == ["Wind"]
    assert 330 < w.away(*ottawa) < 370 and w.now(*ottawa) == {} and w.alerts_here(*ottawa) == []
    w.data["fetched"] -= 4 * 3600
    assert w.now(*near) == {} and w.alerts_here(*near), "a warning stays until it ends"
    w.data = {}
    assert w.away(*ottawa) == 0 and w.now(*near) == {} and w.alerts_here(*near) == []


def test_weather_follows_the_gps():
    """The first update may be for the last known position; a real one 20 km away must not wait 20 minutes."""
    app, at = App(), []
    app.home = lambda: app.me
    w = wx.Weather(app)
    w.fetch = lambda lat, lon, *_place: at.append((lat, lon))
    class Stop(Exception):
        pass

    def sleep(s):
        if len(at) == 1:
            app.me = (44.12, -79.38)        # the GPS found us, 53 km away
        elif len(at) == 2:
            app.me = (44.17, -79.38)        # 6 km more: no need
            naps.append(s)
            if len(naps) == 3:
                raise Stop
    naps, saved_ok, saved_time = [], feeds.Online.ok, wx.time
    feeds.Online.ok = lambda: True
    wx.time = type("T", (), {"sleep": staticmethod(sleep), "monotonic": staticmethod(time.monotonic)})
    try:
        w.run()
    except Stop:
        pass
    finally:
        feeds.Online.ok, wx.time = saved_ok, saved_time
    assert at == [(43.64, -79.38), (44.12, -79.38)], at


def test_a_silent_weather_service():
    """It is asked less and less often, but never less than every 20 minutes."""
    assert [wx.Weather.wait(n) for n in range(6)] == [120, 240, 480, 960, 1200, 1200]
    app, tries, naps, now = App(), [], [], [1000.0]
    w = wx.Weather(app)

    class Stop(Exception):
        pass

    def fetch(*_a):
        tries.append(now[0])
        if len(tries) != 5:                 # the fifth time it answers
            raise OSError

    def sleep(s):
        now[0] += s
        naps.append(s)
        if len(tries) == 7:
            raise Stop
    w.fetch = fetch
    saved_ok, saved_time, feeds.Online.ok = feeds.Online.ok, wx.time, lambda: True
    wx.time = type("T", (), {"sleep": staticmethod(sleep), "monotonic": staticmethod(lambda: now[0])})
    try:
        w.run()
    except Stop:
        pass
    finally:
        feeds.Online.ok, wx.time = saved_ok, saved_time
    assert [round(b - a) for a, b in zip(tries, tries[1:])] == [120, 240, 480, 960, 1200, 120], tries


def test_marine_halves_are_told_apart():
    def loc(name, **k):
        return {"name": {"en": name}, "weatherCondition": k}
    days = [{"name": {"en": "Sunday"}, "value": {"en": "Wind south 15 knots."}}]
    m = wx.parse_marine({"properties": {
        "area": {"value": {"en": "Juan de Fuca Strait"}},
        "regularForecast": {"locations": [loc("Juan de Fuca Strait - eastern half", wind={"en": "Wind west 20"})]},
        "extendedForecast": {"locations": [loc("Juan de Fuca Strait - western half", forecastPeriods=days),
                                           {"weatherCondition": {"forecastPeriods": days}}]}}})
    assert m["regular"][0]["part"] == "eastern half" and m["regular"][0]["wind"] == "Wind west 20"
    assert [e["part"] for e in m["extended"]] == ["western half", ""]


def test_one_tide_station_down():
    t = feeds.Tides(App())
    t.stations = [{"id": i, "name": i, "lat": 43.6 + k / 10, "lon": -79.35} for k, i in enumerate("abc")]
    t.preds = {}
    saved_http, saved_ok, saved_path = feeds.http, feeds.Online.ok, t.st_path
    t.st_path = __file__                # the station list is fresh
    os.utime(__file__)

    def http(url, timeout=0):
        if "/b/" in url:
            raise OSError("down")
        return json.dumps([{"eventDate": "2030-01-01T00:00:00Z", "value": 1.0},
                           {"eventDate": "2030-01-01T06:00:00Z", "value": 0.2}])
    feeds.http, feeds.Online.ok = http, lambda: True
    try:
        assert t.refresh((43.6, -79.35)) is False, "it must try again soon"
        assert set(t.preds) == {"a", "c"}, t.preds
        feeds.http = lambda url, timeout=0: http(url.replace("/b/", "/x/"))
        assert t.refresh((43.6, -79.35)) is True and set(t.preds) == {"a", "b", "c"}
        assert [e[2] for e in t.summary(43.6, -79.35)[2]] == ["High", "Low"]
    finally:
        feeds.http, feeds.Online.ok, t.st_path = saved_http, saved_ok, saved_path


def test_no_answer_is_not_an_empty_answer():
    saved = feeds.Online.ok
    feeds.Online.ok = lambda: False
    try:
        assert feeds.PSKReporter().query("VE3XX", "tx", None, "All", 900)[0] is None
    finally:
        feeds.Online.ok = saved


# ------------------------------------------------------------------ radio, tablet
def test_rig_says_what_is_wrong():
    """No rigctld, and one whose radio was unplugged: it takes the connection and never answers."""
    class Quick(feeds.Rig):
        pass
    saved = feeds.time, feeds.rig_ranges
    said = []

    class Clock:
        time = staticmethod(time.time)

        @staticmethod
        def sleep(s):
            said.append(r.status)
            raise SystemExit
    feeds.time, feeds.rig_ranges = Clock, lambda: None
    try:
        with socket.create_server(("127.0.0.1", 0)) as silent:
            for there in (True, False):
                r = Quick(App())
                r.PORT = silent.getsockname()[1]
                if not there:
                    silent.close()
                try:
                    r.run()
                except SystemExit:
                    pass
    finally:
        feeds.time, feeds.rig_ranges = saved
    assert "isn't answering" in said[0] and said[1] == "rigctld not running", said


def test_rig_ignores_old_taps():
    r = feeds.Rig(App())
    assert r.set_freq(14_074_000) is False, "no radio: nothing to tune"
    r.cmdq.put((7074000, ()))               # left from before the connection
    sent = []

    class Wire(io.StringIO):
        answers = iter(["14250000", "USB", "2400", "13.8", "7074000", "LSB", "2400"])

        def write(self, s):
            sent.append(s.strip())

        def readline(self):
            a = next(self.answers, None)
            if a is None:
                raise OSError("closed")
            return a + "\n"
    try:
        r.talk(Wire())
    except OSError:
        pass
    assert "F 7074000" not in sent and sent[:3] == ["f", "m", "l VD_METER"], sent
    assert (r.freq, r.mode, r.vd, r.status) == (7074000, "LSB", 13.8, "connected"), (r.freq, r.mode, r.vd)
    assert r.set_freq(1) is True


class Radio(io.StringIO):
    """Answers like rigctld. has: the modes it knows."""
    def __init__(self, mode, has, low=0, sly=False):
        super().__init__()
        self.ptt = "0"
        self.sly = sly                      # says "done" to a mode it doesn't have, as Hamlib may
        self.mode, self.has, self.low, self.hz, self.sent, self.out = mode, has, low, 14_250_000, [], []
        self.memory, self.told = 1000, None         # like Hamlib's: a mode it was told is repeated for a second, whatever the radio did

    def write(self, s):
        c, *a = s.split()
        if c.startswith("\\"):
            if c == "\\set_cache":
                self.memory = int(a[0])
            self.out.append(str(self.memory) if c == "\\get_cache" else "RPRT 0")
            return
        self.sent.append(s.strip())
        if c == "M" and self.sly:
            self.told = a[0]
        if c == "M" and a[0] in self.has:
            self.mode = a[0]
            self.hz += 1500                 # some move the frequency along
        elif c == "F" and int(a[0]) >= self.low:
            self.hz = int(a[0])
        elif c == "F" or c == "M" and not self.sly:
            self.out.append("RPRT -9")
            return
        self.out += {"f": [str(self.hz)], "m": [self.told if self.told and self.memory else self.mode, "2400"], "l": ["RPRT -11"], "t": [self.ptt]}.get(c, ["RPRT 0"])

    def readline(self):
        if not self.out:
            raise OSError("closed")
        return self.out.pop(0) + "\n"


def tuned(radio, *modes):
    """One tap on a band key; returns what was said on the screen."""
    said, app = [], App()
    app.toast = said.append
    r, idle = feeds.Rig(app), feeds.GLib.idle_add
    r.freq, r.mode = radio.hz, radio.mode
    feeds.GLib.idle_add = lambda f, *a: f(*a)
    try:
        def ask(cmd):
            radio.write(cmd)
            a = radio.readline().strip()
            if cmd == "m":
                radio.readline()
            return a
        r.set_freq(7_074_000, *modes)
        r.tune(ask, *r.cmdq.get_nowait())
    finally:
        feeds.GLib.idle_add = idle
    return said


def test_what_the_transceiver_says_it_receives():
    s = feeds.socket.create_server(("127.0.0.1", 0))

    def answer():
        c = s.accept()[0]
        assert c.recv(99) == b"\\dump_state\n"
        c.sendall(b"1\n1\n0\n30000.000000 56000000.000000 0x1ff -1 -1 0x3 0x1\n118e6 174e6 0x1ff -1 -1 0x3 0x1\n0 0 0 0 0 0 0\n1800000 2000000 0x1 5 100 0x3 0x1\n0 0 0 0 0 0 0\n")
        time.sleep(1.3)
    threading.Thread(target=answer, daemon=True).start()
    assert feeds.rig_ranges(s.getsockname()[1]) == [(0.03, 56), (118, 174)]


def test_rig_gets_the_mode_before_the_frequency():
    ft8 = "PKTUSB", "USB"
    r = Radio("LSB", {"LSB", "USB", "PKTUSB"})
    assert tuned(r, *ft8) == [] and r.sent == ["t", "M PKTUSB 0", "m", "F 7074000"] and (r.mode, r.hz) == ("PKTUSB", 7_074_000), r.sent
    r = Radio("LSB", {"LSB", "USB"})                    # an older one without a data mode
    assert tuned(r, *ft8) == [] and (r.mode, r.hz) == ("USB", 7_074_000), r.sent
    r = Radio("LSB", {"LSB", "USB"}, sly=True)
    assert tuned(r, *ft8) == [] and (r.mode, r.hz) == ("USB", 7_074_000), r.sent
    r = Radio("USB", {"USB", "PKTUSB"})                 # already right: what the user chose stays
    assert tuned(r, *ft8) == [] and r.sent == ["t", "F 7074000"]
    r = Radio("FM", {"FM"})
    said = tuned(r, *ft8)
    assert r.hz == 7_074_000 and len(said) == 1 and "USB" in said[0], said
    r = Radio("USB", {"USB"}, low=100_000_000)          # a VHF radio
    said = tuned(r, *ft8)
    assert len(said) == 1 and "7.074" in said[0], said
    assert not any(c.startswith("T") for c in r.sent)   # nothing here ever makes it send
    r = Radio("LSB", {"LSB", "USB"})
    r.ptt = "1"                                         # it is sending: hands off
    said = tuned(r, *ft8)
    assert "sending" in said[0] and r.sent == ["t"] and r.hz == 14_250_000, (said, r.sent)
    r = Radio("LSB", {"LSB", "USB"})
    r.ptt = "RPRT -11"                                  # can't tell
    assert tuned(r, *ft8) == [] and r.hz == 7_074_000


def power(**supplies):
    """A made-up /sys/class/power_supply."""
    d = tempfile.mkdtemp()
    for name, files in supplies.items():
        os.makedirs(f"{d}/{name}")
        for k, v in files.items():
            with open(f"{d}/{name}/{k}", "w") as f:
                f.write(f"{v}\n")
    return d


def test_power_on_any_computer():
    import battery
    bat = {"type": "Battery", "present": 1, "capacity": 60, "status": "Discharging", "voltage_now": 11_400_000, "power_now": 9_000_000,
           "energy_now": 30_000_000, "energy_full": 50_000_000, "energy_full_design": 55_000_000}
    off, on = {"type": "Mains", "online": 0}, {"type": "Mains", "online": 1}
    st = battery.look(power(ADP1=off, BAT0=bat))
    assert not st["ac"] and st["bat_pct"] == "60" and st["watts"] == 9 and st["held"] == 30 and st["full"] == 50 and st["bat_health"] == 91, st
    assert battery.plugged(power(ACAD=on, BAT0=bat))
    assert battery.look(power()) == {"ac": True}                                        # a computer without a battery
    usb = {"type": "USB", "online": 1}
    assert battery.plugged(power(AC=off, **{"ucsi-source-psy-USBC000:001": usb}, BAT0=bat))         # charged over USB-C
    mouse = {"type": "Battery", "scope": "Device", "capacity": 5, "status": "Discharging"}
    assert battery.look(power(hidpp_battery_0=mouse)) == {"ac": True} and battery.look(power(hidpp_battery_0=mouse, BAT0=bat))["bat_pct"] == "60"
    assert not battery.plugged(power(BAT0=bat)) and battery.plugged(power(BAT0={**bat, "status": "Charging"}))      # no word about a charger
    amps = {"type": "Battery", "capacity": 50, "status": "Discharging", "voltage_now": 11_000_000, "voltage_min_design": 10_000_000, "current_now": 1_000_000,
            "charge_now": 2_000_000, "charge_full": 4_000_000, "charge_full_design": 5_000_000}
    st = battery.look(power(BAT0=amps))
    assert st["watts"] == 11 and st["held"] == 20 and st["full"] == 40 and st["bat_health"] == 80, st
    two = battery.look(power(AC=off, BAT0=bat, BAT1={**bat, "energy_now": 10_000_000, "status": "Not charging", "power_now": 0}))
    assert two["bat_pct"] == "40" and two["watts"] == 9 and two["bat_status"] == "Discharging", two
    assert battery.look(power(AC=off, BAT0={**bat, "present": 0}))["ac"] is True        # the bay is empty: something else feeds it
    d = tempfile.mkdtemp()
    for path, words in (("thermal/thermal_zone0/type", "acpitz"), ("thermal/thermal_zone0/temp", "20000"), ("hwmon/hwmon0/name", "nvme"), ("hwmon/hwmon0/temp1_input", "30000"),
                        ("hwmon/hwmon1/name", "k10temp"), ("hwmon/hwmon1/temp1_input", "55000")):
        os.makedirs(os.path.dirname(f"{d}/{path}"), exist_ok=True)
        with open(f"{d}/{path}", "w") as f:
            f.write(words)
    assert feeds.cpu_file(d) == f"{d}/hwmon/hwmon1/temp1_input"                         # AMD
    os.makedirs(f"{d}/thermal/thermal_zone1")
    with open(f"{d}/thermal/thermal_zone1/type", "w") as f:
        f.write("cpu-thermal")                                                          # a small board
    assert feeds.cpu_file(d) == f"{d}/thermal/thermal_zone1/temp" and feeds.cpu_file(tempfile.mkdtemp()) is None


def test_receiver_name():
    from gpschip import called
    assert called({"driver": "u-blox", "subtype": "SW 2.01 (75350),HW 00080000"}) == "u-blox M8" and called({"driver": "u-blox"}) == "u-blox"
    assert called({"driver": "SiRF"}) == "SiRF" and called({"driver": "NMEA0183"}) == "" == called({})


def test_tablet_status():
    st = feeds.tablet_status()
    for k in ("ac", "temps", "wifi", "disk_free_gb", "uptime_h", "profile") + (("bat_pct",) if st.get("bat") else ()) + (("clock_leap",) if shutil.which("chronyc") else ()):
        assert k in st, k


# ------------------------------------------------------------------ logbook
def test_activation_and_adif():
    d = tempfile.mkdtemp()
    logbook.EXPORT_DIR = d
    app = App()
    app.settings = {"my_park": "CA-0123", "callsign": "VE3XX"}
    log = logbook.Logbook(app)
    midnight = 1_800_000_000 // 86400 * 86400       # 00:00 UTC, which is 8 pm here: mid-activation
    for i, (when, mode, freq) in enumerate((
            (midnight - 5 * 86400, "SSB", 14_250_000),              # an earlier visit
            (midnight - 3600, "PSK31", 14_070_000), (midnight - 60, "FT4", 14_080_000),
            (midnight + 1800, "FREEDV", 14_236_000), (midnight + 3600, "FM", 446_000_000), (midnight + 3700, "FM", 3))):
        assert log.add(call=f"W{i}AW", ts=when, mode=mode, freq=freq)
    path, n = log.export(park="CA-0123")
    text = open(path).read()
    assert n == 5 and "W0AW" not in text and all(f"W{i}AW" in text for i in range(1, 6)), text
    assert time.strftime("%Y%m%d", time.gmtime(midnight - 3600)) in os.path.basename(path)
    for want in ("<MODE:3>PSK <SUBMODE:5>PSK31", "<MODE:4>MFSK <SUBMODE:3>FT4", "<MODE:12>DIGITALVOICE <SUBMODE:6>FREEDV",
                 "<BAND:4>70CM"):
        assert want in text, want
    assert ">?" not in text, "an unknown band must be left out"
    assert log.export()[1] == 6


def test_fax_and_cw_dial():
    fax = next(e for e in freqdb.F if "CFH" in e[1] and e[2] == 4.271)
    assert freqdb.dial(fax[2], fax[3]) == 4.2691
    assert freqdb.dial(14.060, "CW") == 14.0593 and freqdb.dial(156.8, "NFM") == 156.8


# ------------------------------------------------------------------ downloads
def test_topo_download_leaves_a_missing_tile():
    import sqlite3
    try:
        import topo_fetch as t
    except ImportError:                 # only there for one region
        return
    t.on_battery = lambda: False        # otherwise it waits for the charger
    d = tempfile.mkdtemp()
    t.OUT, t.STATUS = f"{d}/t.mbtiles", f"{d}/status"
    db = t.open_db()
    bad = (8, 80, 91)
    asked = []

    def fetch(part):
        asked.append(len(part))
        return part, None if bad in part else {j: (b"\xff\xd8" + str(j).encode(), False) for j in part}
    t.fetch = fetch
    slept = []
    t.time = type("T", (), {"sleep": staticmethod(slept.append), "time": staticmethod(time.time),
                            "strftime": staticmethod(time.strftime), "localtime": staticmethod(time.localtime)})
    answers, t.bigtiles.answers = t.bigtiles.answers, lambda url: True          # it can be reached: a problem, no shut-out

    class Pool:
        map = staticmethod(map)
    jobs = [(8, 80, y) for y in range(88, 96)]
    try:
        res, missing = t.fetch_level(db, Pool, jobs, [0, 0, 0, 1, "overview"])
    finally:
        t.time, t.bigtiles.answers = time, answers
    assert missing == 1 and set(res) == set(jobs)
    assert t.lookup(db, *bad) is None and t.lookup(db, 8, 80, 90)
    assert asked[0] == 8 and asked.count(1) >= 1 and len(asked) < 20, asked      # first together, then in parts
    assert isinstance(db, sqlite3.Connection)


def test_downloads_share_one_pace():
    saved = govpace.FILE, govpace.time, govpace.online
    govpace.FILE = tempfile.mkdtemp() + "/pace.json"
    slept, clock = [], [1.8e9]
    govpace.time = type("T", (), {"sleep": staticmethod(slept.append), "time": staticmethod(lambda: clock[0])})
    govpace.online = lambda: True

    def waits(n, **kw):
        slept.clear()
        for _ in range(n):
            govpace.turn(**kw)
        return [round(s) for s in slept]
    try:
        assert waits(4) == [8, 16, 24], slept       # four at the same moment, from any program: one after the other
        assert waits(1, urgent=True) == []          # the map on screen doesn't wait
        assert waits(1) == [40]                     # but it did take a turn
        assert waits(30, urgent=True) == [] and waits(1)[0] <= 60           # nor for long, however busy the screen is
        clock[0] += 100
        until = govpace.shut_out()
        assert until == clock[0] + 960 and govpace.shut_out() == until      # the other program noticing the same
        assert waits(2) == [960, 972]               # all wait, and then go slower
        assert waits(1, urgent=True) == []
        clock[0] += 5000                            # an hour without trouble: a bit faster
        assert waits(2) == [10], slept
        govpace.online = lambda: False              # no internet here: that's not the server's doing
        assert govpace.shut_out() == clock[0] + 60
        assert waits(2) == [60, 70]
        clock[0] -= 86400                           # the clock was wrong and has been set back
        assert waits(1) == []
        with open(govpace.FILE, "w") as f:
            f.write("{damaged")
        assert waits(1) == []
    finally:
        govpace.FILE, govpace.time, govpace.online = saved


def test_the_clock_with_and_without_chrony():
    def says(chrony, ntp):
        return lambda *c: chrony if c[0] == "chronyc" else ntp
    by_net = "C0A80001,time.example,2,0,0,0,0,0,0,0,0,0,0,Normal"
    assert feeds.clock_by_net(says(by_net, "")) and not feeds.clock_by_net(says(by_net.replace("time.example", "GPS"), "yes\n"))
    assert not feeds.clock_by_net(says(by_net.replace("Normal", "Not synchronised"), "yes\n"))
    assert feeds.clock_by_net(says("", "yes\n")) and not feeds.clock_by_net(says("", "no\n")) and not feeds.clock_by_net(says("", ""))


assert store.READONLY, "these tests must not save anything"
if __name__ == "__main__":
    run_all(globals(), "feeds")
