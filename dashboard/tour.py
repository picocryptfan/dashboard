"""Test run (TD_TOUR=folder): a separate copy of the app walks through every page and map, saves a picture of
each, then closes. It makes up its own GPS position and can't change any saved data (see store.READONLY).

  TD_TOUR_ONLY="weather,marine"            only these pages / map types
  TD_TOUR_PLACES="lat,lon,zoom;..."        other places for the map pictures
  TD_TOUR_NAV="base;lat,lon;lat,lon;mult;shots"   simulate a trip and take pictures on the way
  TD_TOUR_WAIT=3                           so many more pictures of the last page, 8 s apart (with TD_GOING=<folder>: what comes back after a restart)
  TD_TOUR_TAPS=1                           touch the map, places and the close key, with and without directions; prints what is wrong
  TD_TOUR_BENCH=1                          drive 20 s along the route (TD_GOING) with five positions a second; prints what took the time
  TD_TOUR_LOS="lat,lon;lat,lon"            line-of-sight check
  TD_TOUR_ALARM=1                          what the anchor alarm looks like (without the sound)
  TD_TOUR_WX="lat,lon,zoom;hours;base"     the weather map: every kind, then a place on it, then playing
  TD_TOUR_PANELS=1                         layer and list panels, place cards (ship, aircraft), route planning
  TD_TOUR_CHART=1                          every panel's map
  TD_TOUR_LIVE=1                           also ask for real aircraft, ships, APRS and parks: volunteers run those servers, so only when it is about them
  TD_TOUR_HAM=1                            made-up stations, reports and contacts for the amateur pages
  TD_TOUR_WARNED=1                         made-up weather warnings and a marine broadcast that was written down
  TD_TOUR_COLD=1                           a made-up forecast with the longest words and figures: a page that only fits in mild weather doesn't fit
  TD_TOUR_RADIO=1                          made-up signals, messages and sensors on the receiver's pages; or some of its panels: filters,edit
  TD_TOUR_CX=1                             a made-up radio of a connector: every kind of page, connecting, Stop (tests/pretend-radio)
  TD_TOUR_PARTS=1                          the settings part by part, saved maps, an answer, a book (or some of them: hazards,saved)
  TD_TOUR_ASK="question"                   ask the assistant
  TD_TOUR_SEARCH="tim|gas!|..."            type this into the search on the map (!: and press Enter)
  TD_TOUR_POS="lat,lon"                    the made-up position (Toronto)
  TD_TOUR_PACE=1800                        so many thousandths of a second for a picture, 4000 otherwise; for a quick look, not for tests
  TD_STALLS=50                             notes every freeze of the screen over 50 ms in <folder>/stalls.txt
  TD_MEASURE=1                             print how small the window can get, then close
"""
import answers
import battery
import connectors
import feeds
import glob
import heard
import radios
import regions
import overhead
import rocks
import sigid
import smallwin
import json
import math
import os
import sys
import threading
import time
from collections import Counter

from gi.repository import Adw, GLib, Gtk

import voicenav
from datalayers import FROM
from wxlayer import ORDER



def pages(app):
    """[(section, page)] of the layout in use."""
    from cm_shell import SECTIONS
    return [(s[0], p) for s in SECTIONS for p, _ in s[3] if p != "wxmap"]


# a made-up sky: number, height, direction, strength, used
SKY = [{"PRN": n, "gnssid": g, "svid": n if n < 65 else n - 64, "el": e, "az": a, "ss": s, "used": u, "health": 1} for n, g, e, a, s, u in (
    (2, 0, 64, 291, 44, True), (5, 0, 38, 118, 41, True), (7, 0, 22, 47, 33, True), (13, 0, 51, 205, 43, True), (15, 0, 71, 60, 46, True), (18, 0, 15, 330, 27, True),
    (29, 0, 33, 262, 38, True), (30, 0, 9, 88, 19, False), (66, 6, 58, 150, 40, True), (67, 6, 27, 215, 34, True), (76, 6, 44, 20, 37, True), (82, 6, 12, 300, 21, False))]
SCREENS = {"sdr": 7, "radio": 4, "system": 3}       # how many pictures it takes to see the whole page (others: 2)
BASES = "street topo marine satellite online".split()
PLACES = "43.65,-79.38,12;45.42,-75.70,10;43.08,-79.08,14"


def points(text):
    return [tuple(map(float, p.split(","))) for p in text.split(";")]


def start(app):
    if os.environ.get("TD_MEASURE"):
        GLib.timeout_add_seconds(6, print_min_size, app)
    elif os.environ.get("TD_TOUR"):
        try:
            Tour(app)
        except Exception:
            GLib.timeout_add_seconds(1, app.quit)       # a mistake in its settings: no use going on
            raise


def measure(app, name, lat, lon):
    """Points set with the cross, as a finger would; then the shape closed; then one of its points taken up."""
    if name == "measure":
        app.map.set_center(lat, lon, 11.3)
        app.measure_btn.set_active(True)
        for a, b in ((0.02, 0.02), (0.035, 0.07), (-0.02, 0.09)):
            app.on_map_tool_tap(lat + a, lon + b)
            app.on_ms_add()
        app.on_map_tool_tap(lat - 0.045, lon + 0.01)
    elif name == "measured":
        app.on_ms_add()
        app.on_ms_shape()
        app.ms_bring(lat, lon + 0.04)
    else:
        app.on_map_tool_tap(lat + 0.035, lon + 0.07)
        app.ms_bring(lat + 0.05, lon + 0.05)


def frame(app, lat, lon):
    """The frame for keeping a part of the satellite map, with two made-up areas."""
    app.sat_areas.list[:] = [{"id": 1, "name": "Toronto", "box": [lat - 0.02, lon - 0.05, lat + 0.01, lon + 0.02], "z": 14, "n": 400, "have": 400, "bytes": 4.2e6, "on": True},
                             {"id": 2, "name": "Niagara", "box": [43.05, -79.12, 43.11, -78.97], "z": 17, "n": 9000, "have": 3150, "bytes": 41e6, "on": False}]
    app.set_base("satellite")
    app.map.set_center(lat, lon, 13)
    app.sat_btn.set_active(True)
    app.sat_changed()


def bench(app):
    """Where the processor's time goes on the road, for the screen's thread."""
    import cProfile
    import pstats
    sim = voicenav.Sim(app.route["shape"], 30)
    app.fix_at = time.monotonic()
    prof, n, began, whole = cProfile.Profile(), [0], time.thread_time(), time.process_time()
    if not os.environ.get("TD_BENCH_PLAIN"):
        prof.enable()
    steps, last, m_ = [], [None, None], app.map             # how far the map moves from picture to picture, in pixels a second

    def seen(_w, _c):
        x, y = m_.to_screen(*m_.view().to_px(*app.route["shape"][20]))
        now, was = time.monotonic(), last[0]
        if was and (abs(x - was[0]) + abs(y - was[1])) > 0.01:
            steps.append((math.hypot(x - was[0], y - was[1]), now - last[1]))
            last[1] = now
        last[0], last[1] = (x, y), last[1] or now
        return n[0] < 100
    app.map.add_tick_callback(seen)

    def fix():
        n[0] += 1
        for _ in range(1):
            m = sim.step()
        app.fix_at = time.monotonic()
        app.on_gps({**m, "sim": False} if n[0] % 5 else m)
        if n[0] < 100:
            return True
        prof.disable()
        big = sorted(a for a, _ in steps)
        gaps = sorted(b for _, b in steps)
        print(f"bench: {time.thread_time() - began:.1f} s of processor time in 20 s, whole program {time.process_time() - whole:.1f} s; the map moved {len(steps)} times, "
              f"by {big[len(big) // 2]:.1f} px, largest {big[-1]:.1f}; from step to step {gaps[len(gaps) // 2] * 1000:.0f} ms, 1 in 20 over {gaps[int(len(gaps) * .95)] * 1000:.0f} ms, longest {gaps[-1] * 1000:.0f}", flush=True)
        if os.environ.get("TD_BENCH_PLAIN"):
            return False
        pstats.Stats(prof, stream=sys.stdout).sort_stats("tottime").print_stats(22)
        pstats.Stats(prof, stream=sys.stdout).sort_stats("cumulative").print_stats(45)
        sys.stdout.flush()
        return False
    GLib.timeout_add(200, fix)


def taps(app):
    """Nothing may stay marked on the map that can't be put away again."""
    m, wrong = app.map, []

    def settle():
        while GLib.MainContext.default().iteration(False):
            pass

    def tap(x, y):
        m.on_click(None, 1, x, y)
        settle()

    def is_(what, ok):
        if not ok:
            wrong.append(what)
    card = app.info_rev.get_reveal_child
    marked = lambda: bool(app.selected or app.highlight)          # noqa: E731
    app.on_clear()
    x, y = m.get_width() * 0.62, m.get_height() * 0.3
    tap(x, y)
    is_("a tap selects", card() and app.highlight)
    here = app.selected
    tap(*m.view().to_px(*here) if not m.rot else m.to_screen(*m.view().to_px(*here)))
    is_("the same place again puts it away", not card() and not marked())
    tap(x, y)
    app.close_card()
    settle()
    is_("the close key puts it away", not card() and not marked())
    tap(x, y)
    app.plan_btn.set_active(True)
    settle()
    is_("a tool leaves nothing marked", not marked())
    app.plan_btn.set_active(False)
    lat, lon = app.me
    shape = [(lat + i * 0.001, lon) for i in range(60)]
    r = {"shape": shape, "km": 6.6, "s": 500, "costing": "auto", "dest": shape[-1],
         "steps": [{"text": "Drive north.", "km": 6.6, "s": 500, "pt": shape[0], "i": 0, "type": 1}, {"text": "Arrive.", "km": 0, "s": 0, "pt": shape[-1], "i": 59, "type": 4}]}
    app.select(*shape[-1])
    app.route_done(r, "", app.route_n)
    settle()
    is_("the square goes when there is a route", app.route is r and not app.highlight)
    app.start_guide()
    settle()
    tap(x, y)
    is_("a stray touch while guiding changes nothing", app.guiding and not card() and not app.highlight and app.selected == app.goal[0])
    app.select_object("wpt", {"name": "Test", "lat": lat + 0.002, "lon": lon + 0.002, "grid": "", "ts": time.time()})
    settle()
    is_("a place opens while guiding", card() and app.guiding)
    app.close_card()
    settle()
    is_("closing it goes on guiding", app.guiding and app.route is r and not card() and app.selected == app.goal[0])
    app.stop_guide()
    settle()
    is_("after the end the card of the route", card() and app.route is r)
    app.close_card()
    settle()
    is_("closing that one clears the map", not app.route and not marked() and not card())
    print("taps:", "all right" if not wrong else "WRONG: " + "; ".join(wrong), flush=True)


def print_min_size(app):
    """The smallest size each part can shrink to (logical px): the whole window must fit above the taskbar."""
    def least(w, way):
        return w.measure(way, -1)[0]
    whole = app.win.get_content()
    # the longest things the strip ever has to say, all at once ("weak" once pushed the keys off the screen)
    for w, text in ((app.my_grid, "MM88mm88"), (app.my_grid_x, "14,440 ft"), (app.my_sub, "48.888°N 168.888°W"), (app.spd_lbl, "188"), (app.chip_wx, "-28°  WSW 88"),
                    (app.cm_sats, "weak"), (app.chip_bat, "88"), (app.cm_bat_time, "28 h 55"), (app.clock_loc, "20:58"), (app.clock_utc, "20:58Z")):
        w.set_text(text)
    app.cm_bat_time.set_visible(True)
    app.cm_cam_cell.set_visible(True)
    parts = whole.get_child()
    named = ("strip", parts.get_first_child()), ("sections", parts.get_last_child()), ("map", app.stack.get_child_by_name("map")), \
        *((f"panel {n}", p) for n, p in app.cm_panels.items())
    for name, w in (("window", whole), *named):
        print(f"min size {name}: {least(w, Gtk.Orientation.HORIZONTAL)} x {least(w, Gtk.Orientation.VERTICAL)}")
    room = app.stack.get_width()
    for name in dict.fromkeys([p for _, p in pages(app)] + ["gps", "prop", "azimuth", "signals"]):
        page = app.stack.get_child_by_name(name)
        while isinstance(page, (Gtk.ScrolledWindow, Gtk.Viewport)):     # what's inside, not the frame around it
            page = page.get_child()
        need = least(page, Gtk.Orientation.HORIZONTAL)
        print(f"min width page {name}: {need}" + (f"  TOO WIDE for {room}" if need > room else "")
              + f", height {least(page, Gtk.Orientation.VERTICAL)}")
        if need > room and os.environ["TD_MEASURE"] == "2":
            widest(page, room, "  ")
    w, h = least(app.win.get_content(), Gtk.Orientation.HORIZONTAL), least(app.win.get_content(), Gtk.Orientation.VERTICAL)
    if w > 1280 or h > 744:             # the tablet's screen above the taskbar
        print(f"window TOO WIDE or too high: {w} x {h}")
    print("window now:", app.win.get_width(), "x", app.win.get_height(), flush=True)
    app.quit()
    return False


def widest(w, room, pad):
    """Which parts make a page too wide."""
    c = w.get_first_child()
    while c:
        n = c.measure(Gtk.Orientation.HORIZONTAL, -1)[0]
        if n > room * 0.4:
            print(f"{pad}{type(c).__name__} {' '.join(c.get_css_classes())}: {n}")
            widest(c, room, pad + "  ")
        c = c.get_next_sibling()


class Freezes(threading.Thread):
    """TD_STALLS=ms: notes in <dir>/stalls.txt whenever the screen couldn't react for longer, and what it was doing."""

    def __init__(self, path, limit_ms):
        super().__init__(daemon=True)
        self.path, self.limit, self.beat, self.what = path, limit_ms / 1000, time.monotonic(), "start"
        self.main = threading.get_ident()
        GLib.timeout_add(5, self.tick, priority=GLib.PRIORITY_HIGH)

    def tick(self):
        self.beat = time.monotonic()
        return True

    def run(self):
        while True:
            time.sleep(0.008)
            beat = self.beat
            if time.monotonic() - beat < self.limit * 0.5:
                continue
            seen = Counter()
            while self.beat == beat:
                frames = sys._current_frames()
                f, own = frames.pop(self.main, None), []
                if f and f.f_code.co_filename.endswith("threading.py"):         # waiting for another thread: which?
                    own += [f"waits for {t.f_code.co_name}:{t.f_lineno} of {t.f_code.co_filename.rsplit('/', 1)[-1]}" for i, t in frames.items()
                            if i != self.ident and t.f_code.co_name not in ("wait", "select", "poll", "accept", "readinto", "run", "read")]
                while f:
                    if "gridsquare" in f.f_code.co_filename:
                        own.append(f"{os.path.basename(f.f_code.co_filename)}:{f.f_lineno} {f.f_code.co_name}")
                    f = f.f_back
                seen[" < ".join(own[:4]) or "drawing or GTK itself"] += 1
                time.sleep(0.004)
            ms = (self.beat - beat) * 1000
            if ms >= self.limit * 1000 and seen and " finish" not in seen.most_common(1)[0][0]:       # not: saving a test picture
                with open(self.path, "a") as f:
                    f.write(f"{ms:6.0f} ms  {self.what}  |  " + "  //  ".join(f"{100 * n // seen.total()}% {k}" for k, n in seen.most_common(3)) + "\n")


def walk(w):
    """A widget and everything in it."""
    yield w
    c = w.get_first_child()
    while c:
        yield from walk(c)
        c = c.get_next_sibling()


class Tour:
    def __init__(self, app):
        self.freezes = None
        if os.environ.get("TD_STALLS"):
            self.freezes = Freezes(os.path.join(os.environ["TD_TOUR"], "stalls.txt"), int(os.environ["TD_STALLS"]))
            self.freezes.start()
        self.app = app
        self.out = os.environ["TD_TOUR"]
        for pair in filter(None, os.environ.get("TD_TOUR_STATE", "").split(",")):       # "map_colours=dark,topo_sheets=1"
            key, _, value = pair.partition("=")
            app.state[key] = json.loads(value.replace(";", ",")) if value[:1] in "{[" else {"0": False, "1": True}.get(value, value)
        # the widest words and figures, whatever this device's battery is like today: a page that only fits at 55 % doesn't fit
        battery.look = lambda *_: {"ac": True, "bat": "made up", "bat_pct": "100", "watts": 8.9, "held": 60.0, "full": 60.0, "bat_v": 12.2, "bat_status": "Not charging", "bat_health": "100"}
        self.pos = points(os.environ.get("TD_TOUR_POS", "43.6532,-79.3832"))[0]
        self.steps = self.plan()
        self.n = 0
        self.done = False
        self.feed()
        GLib.timeout_add_seconds(1, self.feed)
        GLib.timeout_add_seconds(6, self.step)

    def radio(self):
        """What the receiver's pages look like with something to show."""
        import numpy as np
        app, rng = self.app, np.random.default_rng(1)
        wf, x = app.wf, np.arange(600)
        wf.lo, wf.hi = 155e6, 163e6
        for i in range(140):
            r = rng.normal(-70, 1.6, 600) + 2 * np.sin(x / 70)
            for hz, db, on in ((156.8e6, 30, i % 50 > 20), (161.65e6, 34, True), (161.775e6, 26, True), (156.45e6, 18, i % 70 < 25), (160.2e6, 9, True)):
                if on:
                    r += db * np.exp(-((x - (hz - wf.lo) / 8e6 * 600) / 1.1) ** 2)
            wf.rows.append(r)
            wf.finder.add(r, wf.lo, wf.hi, i * 0.1)
        wf.peak = 161.65e6, -36
        wf.queue_draw()
        now = time.time()
        app.decoded = [(now - 900, "acars", "C-GABC  POSN44.6N077.2W, FL350, ETA CYYZ 2210"), (now - 300, "vdl2", "ACA123  REQ WX CYVR"), (now - 40, "sonde", "S3210456 12,400 m, -61 °C")]
        app.sensors = {"a": {"model": "Acurite-Tower", "id": 1234, "temperature_C": 3.4, "humidity": 81, "battery_ok": 1, "_ts": now - 12},
                       "b": {"model": "Toyota-TPMS", "id": "f1a2", "pressure_PSI": 32.5, "temperature_C": 9.0, "_ts": now - 70}}

    def ham(self):
        """Made-up stations, reports and contacts for the amateur pages."""
        app, now = self.app, time.time()
        far = [("EA8AAA", "IL18", 2), ("G4AAA", "IO91", -7), ("CT1AAA", "IM58", -11), ("W4AAA", "EM73", -3), ("PY2AAA", "GG66", -15), ("I2AAA", "JN45", -18), ("K1AAA", "FN42", 8), ("VE6AAA", "DO33", 12)]
        rows = [(now - 15 * i, c, g, s, 14075200, "20m", "FT8", "wsjtx") for i, (c, g, s) in enumerate(far)]
        app.db.recent = lambda *_: rows
        app.db.version += 1
        app.psk_reports = [{"tx": "VE3AAA", "tx_loc": "FN03", "rx": c, "rx_loc": g, "freq": 14075200, "mode": "FT8", "snr": s, "ts": int(now - 40 * i)} for i, (c, g, s) in enumerate(far)]
        app.show_psk() if hasattr(app, "cm_reports") else None
        log = [{"id": i, "ts": now - 90000 * i, "call": c, "band": "20m", "mode": "FT8", "rst_sent": f"{s:+03d}", "rst_rcvd": "-10", "gridsquare": g, "their_park": "", "my_park": "", "comment": "", "name": "", "my_grid": "FN03"}
               for i, (c, g, s) in enumerate(far * 3)]
        app.logbook.recent = lambda *_: log
        app.logbook.version += 1
        ms = app.mesh
        app.settings.update(mesh_on=True, meshcore_on=True)
        app.mesh_sw.set_active(True), app.core_sw.set_active(True)
        for net, me, people in (("meshtastic", "Truck", [("!a1", "Carl", 43.70, -79.42, 40, ""), ("!a2", "Island base", 43.62, -79.38, 900, "")]),
                                ("meshcore", "Truck core", [("mc:b1", "Anna", 43.66, -79.35, 120, ""), ("mc:b2", "Hill repeater", 43.79, -79.41, 7000, "repeater")])):
            n = ms.nets[net]
            n.status, n.me = "connected", me
            n.nodes = {i: dict(id=i, long=w, lat=la, lon=lo, heard=now - t, kind=k, net=net, snr=6.5) for i, w, la, lo, t, k in people}
        ms.nets["meshcore"].channels = [{"id": "mc#0", "name": "Public"}]
        ms.messages = [{"net": "meshtastic", "dir": "in", "frm": "!a1", "to": "^all", "text": "Road is clear up to the bridge", "ts": now - 900, "snr": 5.25},
                       {"net": "meshcore", "dir": "in", "frm": "Anna", "to": "mc#0", "text": "Fog at the harbour", "ts": now - 400, "snr": 8.0},
                       {"net": "meshcore", "dir": "out", "to": "mc:b1", "text": "On my way", "ts": now - 200, "ok": True}]

    def warned(self):
        """Made-up weather warnings and a marine broadcast that was written down."""
        app = self.app
        end = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + 30000))
        text = "Strong winds that may cause damage are expected.\n\nMaximum wind gusts: 100 km/h along the coast.\nLocations: Toronto Islands.\nTime span: tonight until Saturday morning.\n\n" * 2
        alerts = [{"name": "wind warning", "short": "wind warning", "type": "warning", "area": "Toronto", "expires": end, "here": True, "text": text},
                  {"name": "rainfall warning", "short": "rainfall warning", "type": "warning", "area": "Halton - Peel", "expires": end, "here": False, "text": text},
                  {"name": "special weather statement", "short": "special weather statement", "type": "statement", "area": "Durham Region", "expires": end, "here": False, "text": text}]
        app.weather.alerts = lambda _d=None: alerts
        r = {"zone": "Lake Ontario", "part": "", "warnings": ["gale warning"], "wind": [], "seas": [], "text": "Lake Ontario, gale warning in effect. Wind southwest 35 knots.",
             "sure": True, "heard": 3, "start": 10, "end": 20}
        app.vhf_load = lambda: False
        app.vhf_casts = [{"path": f"/nowhere/{i}", "ts": time.time() - 3600 * i, "channel": "21B", "mhz": 161.65, "site": "Example", "reports": [r, dict(r, sure=False, zone="Lake Erie")]} for i in (1, 7)]

    def cold(self):
        """The coldest week with a storm, whatever the weather is like today."""
        app, now = self.app, time.time() // 3600 * 3600
        iso = lambda t: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))
        words = "Periods of light snow and blowing snow. Wind northwest 70 km/h gusting to 100. Low minus 31. Wind chill minus 41 in the evening and minus 48 overnight. Risk of frostbite."
        city = {"name": "Toronto", "region": "", "updated": iso(now), "km": 0,
                "now": {"cond": "Light Snow and Blowing Snow", "temp": -24.0, "chill": -41, "humidex": None, "hum": 100, "dew": -31.0, "wind": 72, "gust": 108, "dir": "NNW",
                        "kpa": 103.9, "tend": "falling", "vis": 0.8, "station": "Toronto Pearson Int'l Airport", "time": iso(now), "icon": None},
                "hourly": [{"time": iso(now + h * 3600), "temp": -24 - abs(12 - h) * 7 // 12, "cond": "Periods of light snow and blowing snow", "pop": 100, "wind": 70, "gust": 100, "dir": "NW", "icon": None}
                           for h in range(24)], "periods": []}
        for i in range(7):
            day = "Today" if not i else time.strftime("%A", time.localtime(now + i * 86400))
            for name, temp, cls in ((day, -24, "high"), (f"{day} night" if i else "Tonight", -31, "low")):
                city["periods"].append({"name": name, "short": "Periods of light snow and blowing snow", "text": words, "icon": None, "temp": temp, "cls": cls, "pop": 100})
        real = app.fill_weather
        app.fill_weather = lambda d, alerts: real({**d, "city": city}, alerts)

    def tablet_part(self, a):
        """The parts of the settings, and the pages that need something to show first."""
        app = self.app
        if a == "needed":                       # stations that aren't in the log
            self.ham()
            app.logbook.calls = lambda: {"G4AAA", "W4BBB"}
            app.psk_reports = [dict(r, tx=c, tx_loc=g, rx=r["rx"] if i % 3 else "VE3BBB", rx_loc=r["rx_loc"] if i % 3 else "FN25") for i, (r, (c, g)) in enumerate(zip(app.psk_reports, (
                ("ZL1AAA", "RF73"), ("JA1AAA", "PM95"), ("G4AAA", "IO91"), ("OH2AAA", "KP20"), ("PY2AAA", "GG66"), ("W4CCC", "EM73"), ("VK2AAA", "QF56"), ("5B4AAA", "KM64"))))]
            app.go_page("reports")
            app.cm_which.set_active_name("needed")
        elif a in ("you", "you others", "maps", "sound", "warnings", "hazards", "hazards keys", "credits"):
            a, *keys = a.split()
            if keys == ["others"]:
                import doors
                doors.TRIED["ships"] = "192.0.2.7", time.time()
                app.open_settings("You and your station", app.settings_you)
            app.go_page("settings")
            list(app.cm_set_keys.values())[("you", "units", "maps", "sound", "warnings", "hazards", "credits").index(a) + 1].set_active(True)
            if a == "hazards":
                app.settings.update(draft_m=1.2, keel_m=0.6)        # a made-up boat, never the user's
                app.fill_draft()
                app.hz_rows.set_visible(bool(keys))
        elif a.startswith("coast"):             # "coast": a text; "coast fax": what can be chosen for charts, while one comes in
            import sdr_jobs
            app.co_since, sdr_jobs.current_job = time.monotonic(), lambda check=True: "coast rtlsdr"
            app.co_pick.set_active_name("fax" if a != "coast" else "navtex")
            app.go_page("coast")
            if app.co_all:                          # without TD_COAST there may be none
                app.co_open(next(m["path"] for m in app.co_all if m["kind"] == "navtex" and m["subject"] == "A") if a == "coast" else app.co_all[0]["path"])
        elif a.startswith("version"):           # "version": as here; "version new": with a made-up newer one
            import update
            if a != "version":
                update.mine, update.earlier = lambda *_: "0.1.0-beta.2", lambda *_: "0.1.0-beta.1"
                app.up_found = {"version": "0.1.0-beta.3", "date": "2026-12-28", "url": "", "words": "Names on the map are larger.\nDiesel and propane under Stops.\nA waterfall in three levels."}
            app.go_page("settings")
            app.cm_set_keys["Version"].set_active(True)
            app.show_version()
        elif a == "saved":
            app.go_page("downloads")
            app.dl_jobs_update()
            app.dl_show(([{"name": n, "street": 1.0, "topo": t, "dem": 1.0, "charts": c, "chart_tiles": (5, 10)} for n, t, c in
                          (("Alberta", 1, 1), ("British Columbia", 0.92, 1), ("Manitoba", 0.4, 0.83), ("Ontario", 1, 0.49), ("Saskatchewan", 0, 1))],
                         {"Street maps, search, routing": 6.1e9, "Topo maps": 41e9, "Elevation": 9e9, "Marine charts": 12e9, "Offline docs": 61e9}))
            app.dl_show = lambda _res: False                                                        # the real look at the disk comes later
        elif a == "answer":
            app.go_page("ask")
            app.ask_entry.set_text("My truck is stuck in the snow")
            for c in app.ask_cards:
                c.set_visible(True)
            a = answers.howto_answer("stuck-in-snow")
            app.show_sources([{"kind": "web", "title": a["title"], "text": a["from"], "url": a["url"]}])
            app.show_passage(a)
        elif a.startswith("wrong"):
            app.go_page("ask")
            app.cm_wrong(a[6:] or "cold-water")
        elif a == "book":
            app.go_page("docs")
            app.cm_shelf[1:] and app.cm_open_book(app.cm_shelf[1][3])

    def connector(self, a):
        """A radio that exists only on the screen."""
        app = self.app
        if app.conn.folders is None:
            app.settings["connectors"] = []
            app.conn.folders = [os.environ.get("TD_TOUR_CXDIR") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "tests")]
        if a in ("nothing", "connect", "list"):
            app.go_page("radios")
            app.ra_pick.set_active_name("connect")
            app.ra_fill_connect()
        elif a in ("visits", "visits rest", "visit ask", "visit notice"):         # scheduled frequencies: the page, the question, the notice before leaving
            k, r = max(app.conn.radios.items())
            app.go_page("radios")
            if a == "visit ask":
                app.vs_question(k, r)
            else:
                app.vs_choose(r, on=True)
                app.ra_pick.set_active_name("rest" if a == "visits rest" else "times")
                if a == "visit notice":
                    app.vs_fetch_now(k, r, "marine")
        elif a in ("who", "have"):
            app.go_page("radios")
            app.ra_pick.set_active_name(a)
        elif a == "leave":                      # Disconnect, as with a finger: a radio that is busy asks first
            key = max(app.conn.radios)
            end = time.monotonic() + 5
            while time.monotonic() < end and not app.conn.busy():
                GLib.MainContext.default().iteration(False) or time.sleep(0.02)
            app.cx_open(key)
            app.cx_off(app.conn.entry(key))
        elif a in ("marks", "distress", "distress map"):
            la, lo = self.pos
            now = time.time()
            if a == "marks":
                app.go_page("map")
                for k in ("ships", "aprs", "aircraft"):
                    app.set_layer(k, True)
                app.map.set_center(la - 0.03, lo, 12)
                for m in ({"what": "ship", "by": "AIS", "key": "316001234", "name": "NORTHERN EXAMPLE", "lat": la - 0.05, "lon": lo + 0.02, "course": 80, "speed_kn": 8, "at": now - 40},
                          {"what": "station", "by": "APRS", "from": "VE3ABC-9", "lat": la + 0.01, "lon": lo - 0.05, "course": 200, "speed_kn": 30, "at": now - 100},
                          {"what": "object", "by": "APRS", "name": "TEST NET", "lat": la + 0.02, "lon": lo + 0.04, "at": now - 300},
                          {"what": "station", "by": "FT8", "from": "VE3XYZ", "lat": la, "lon": lo, "place": "square", "hz": 14_074_000, "at": now}):
                    app.cx_place(heard.clean({"certain": "yes", **m}, now), "Made-up 1000")
            elif a == "distress":
                app.cx_distress(heard.clean({"what": "distress", "by": "DSC", "key": "316001234", "text": "Flooding", "lat": la - 0.05, "lon": lo + 0.02, "certain": "partly", "at": now}, now), "Made-up 1000")
            else:
                app.cx_sos_show()
        elif a == "full":                       # half a minute of made-up past in the waterfall, for a picture
            import numpy as np
            app.go_page("sdr")
            s = next(iter(app.cx_pages.values())).falls
            with s.lock:
                n, quiet = len(s.rows[-1]), np.median(np.concatenate(s.rows))
                past = [quiet + np.random.normal(0, 2.4, n).astype(np.float32) for _ in range(190)]
                for at, high, on in ((0.25, 34, lambda i: 60 < i % 150 < 120), (0.508, 46, lambda i: i % 95 > 30), (0.675, 22, lambda i: i % 40 > 18), (0.86, 12, lambda i: True)):
                    shape = high * np.exp(-((np.arange(n) - at * n) / 2.4) ** 2)
                    for i, row in enumerate(past):
                        if on(i):
                            row += shape * (0.8 + 0.2 * np.random.random())
                s.rows, s.pic = [*past, *s.rows[-10:]], None
        elif a == "first touch":                # with a real touch, on the invisible screen only
            sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "tests"))
            from finger import Finger, NotHere
            try:
                finger, pages_ = Finger(), next(iter(app.cx_pages.values()))
            except NotHere as e:
                print(f"first touch not tried: {e}", flush=True)
                return
            r = pages_.radio
            stopped = []
            app.conn.stop = lambda: stopped.append(1)
            sends, take, ticks = [False], r.take_state, []

            def heard_state(m):                 # the made-up radio reports every second as a real one does, and says what is pretended here
                ticks.append(sends[0])
                take({**m, "sending": sends[0], "by": "this device"})
            r.take_state = heard_state

            def state(on):
                sends[0] = on
                take({"hz": 146520000, "mode": "FM", "sending": on, "by": "this device"})
                app.cx_changed(r, True)

            def dialog():
                d = Adw.AlertDialog(heading="A question", body="It lies over everything.")
                d.add_response("ok", "OK")
                d.present(app.win)
                self.asked = d

            def dropped():
                smallwin.look(app.win) if smallwin.sending else None
                self.drop = next((w for w in smallwin.inside(app.win) if isinstance(w.get_parent(), Gtk.DropDown) and w.get_parent().get_mapped()), None)
                if self.drop is None:
                    print("first touch: no choice on this page", flush=True)
                else:
                    self.drop.popup()
            app.go_page("add")
            ways = {"nothing": lambda: None, "a short list": lambda: app.pick_from(app.nav_btns["add"], "A list", [Gtk.Label(label="One")]), "a choice": dropped, "a question": dialog}
            steps = []
            for first in (True, False):
                for word, way in ways.items():
                    def tap(word=word, first=first):
                        del stopped[:]
                        ok, at = app.cm_stop.compute_bounds(app.win)
                        finger.tap(at.get_x() + at.get_width() / 2, at.get_y() + at.get_height() / 2)

                    def said(word=word, first=first):
                        print(f"first touch: {word}, opened {'before' if first else 'while'} it sends: {'stopped' if stopped else 'NOT STOPPED'}", flush=True)
                        state(False)
                        if word == "a question":
                            self.asked.force_close()
                    steps += [way, lambda: state(True), tap, said] if first else [lambda: state(True), way, tap, said]

            def step():
                steps.pop(0)()
                if not steps:
                    print("first touch: reports while it sent:", sum(ticks), flush=True)
                    print("first touch: small windows that stay changed:", len(smallwin.tamed), flush=True)
                return bool(steps)
            GLib.timeout_add(300, step)
        elif a.startswith("own"):
            name, (page, _b) = next(iter(app.cx_own.items()))
            if a == "own":
                app.go_page(name)
            elif a == "own away":               # does the page learn that it isn't seen?
                tell = page.tell
                page.tell = lambda **m: (print("own page:", m, flush=True), tell(**m))
                app.go_page("sdr")
                GLib.timeout_add(1500, lambda: app.go_page(name) or False)
            else:
                page.finger(True)
                GLib.timeout_add(900, lambda: print("own page: pressed", page.press, "down", page.down, "repeats go on:", connectors.now() - page.said < 0.4) or page.finger(False))
                GLib.timeout_add(1000, lambda: page.run("document.getElementById('b').click()") or False)
        elif a == "position":                   # the radio's GPS stands in, ours comes back, and the radio is given ours
            e = app.conn.kept()[-1]
            e.update(lends=True, gives=True)
            app.cx_ask_position(e["key"])

            def say(word):
                print(f"position: {word}: {app.me}, {app.fix}", flush=True)
                return False
            self.quiet = True
            app.cx_from.seen.pop("device", None)
            GLib.timeout_add(2400, say, "from the radio")
            GLib.timeout_add(2500, lambda: app.on_gps({"class": "TPV", "mode": 1}) and False)
            GLib.timeout_add(2600, say, "our own says it has none")
            GLib.timeout_add(2700, lambda: app.on_gps({"class": "TPV", "mode": 3, "lat": 43.6, "lon": -79.3, "eph": 4}) and False)
            GLib.timeout_add(3700, say, "our own is back")
        elif a == "log":                        # the switch for the log: the made-up radio says how many stations it was told
            e = app.conn.kept()[-1]
            app.cx_open(e["key"])
            for ms, on in ((300, True), (2200, False)):
                GLib.timeout_add(ms, lambda on=on: (e.update(log=on), app.cx_tell_log(), False)[-1])
            app.logbook.marks = lambda: {("VE3AAA", "20m", "FT8", "FN03"), ("VE3BBB", "20m", "FT8", "FN03")}
            said, toast = [], app.toast
            app.toast = lambda t: (said.append(t), toast(t))
            GLib.timeout_add(3600, lambda: print("log:", said, flush=True))
        elif a == "phone":                      # a made-up phone on this computer: it stands in, ours comes back, then the two disagree
            import socket
            sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "tests"))
            import test_phonegps as made_up
            app.go_page("gps")
            app.g_sw["phone"].set_active(True)
            app.phone.start()
            assert not app.phone.door.use
            app.phone.nets = [("192.168.43.20", "192.168.43.0/24")]
            app.cx_from.apart["phone"].look = lambda km, *_: km if km > 0.2 else None
            self.quiet, u, n = True, socket.socket(socket.AF_INET, socket.SOCK_DGRAM), [0]

            def send():
                n[0] += 1
                t = f"1200{n[0]:02d}.00"
                u.sendto((made_up.gga(t) + "\r\n" + made_up.rmc(t, lat="4341.000", kn="0.0")).encode(), ("127.0.0.1", app.phone.port))
                return n[0] < 14

            def say(word):
                app.show_gps()
                print(f"phone: {word}: {app.me}, {app.fix}; {app.phone.says()}; apart {app.cx_far.get('phone')}, {app.g_from_lbl.get_text()}", flush=True)
                return False
            say("listening")
            app.cx_from.seen.pop("device", None)
            GLib.timeout_add(250, send)
            GLib.timeout_add(900, say, "stands in")
            GLib.timeout_add(1000, lambda: app.on_gps({"class": "TPV", "mode": 2, "lat": 43.1, "lon": -79.3, "eph": 900}) and False)
            GLib.timeout_add(1100, say, "ours is only rough")
            GLib.timeout_add(1200, lambda: app.on_gps({"class": "TPV", "mode": 3, "lat": 43.6532, "lon": -79.3832, "eph": 4}) and False)
            GLib.timeout_add(2300, say, "ours is back")
            GLib.timeout_add(2400, lambda: app.g_from.set_active_name("phone") and False)
            GLib.timeout_add(3200, say, "the phone was chosen")
        elif a == "tap":                        # a channel in a list, a band key, and one that the radio refuses
            for ms, do in ((0, lambda: app.sdr_listen(156_800_000, "fm", name="Channel 16")), (1200, lambda: app.on_band(14_074_000)), (2400, lambda: app.cx_tune("cx1", 5_000_000_000, "am"))):
                GLib.timeout_add(ms, lambda do=do: do() and False)
                GLib.timeout_add(ms + 800, lambda: print("tap:", [(radios.named(f"cx{k}"), r.state.get("hz"), r.state.get("mode")) for k, r in app.conn.radios.items()], app.radio_why, app.ls_lbl.get_text(), flush=True))
        elif a == "pad":                        # typed as the person did who saw it first
            r = app.cx_pages[max(app.cx_pages)]
            r.radio.about["hears"] = [(100e3, 30e6), (50e6, 54e6), (144e6, 148e6)]
            self.popup = r.head.press.get_popover()
            self.popup.popup()
            for d in "7096":
                self.popup.press(d)
        elif a == "settings" and app.cx_pages[max(app.cx_pages)].sheet:
            next(b for b in walk(app.cx_pages[max(app.cx_pages)]) if isinstance(b, Gtk.Button) and any(isinstance(w, Gtk.Label) and w.get_text() == "Settings" for w in walk(b))).emit("clicked")
        elif a in ("settings", "heard"):
            beside = [w for w in walk(app.cx_pages[max(app.cx_pages)]) if isinstance(w, Adw.ToggleGroup) and w.get_toggle_by_name("set" if a == "settings" else "heard")]
            beside[0].set_active_name("set" if a == "settings" else "heard")
        elif a == "hold":                       # made-up: nothing behind it can send
            k = next(k for k, r in app.conn.radios.items() if "send" in r.can)
            r, p = app.conn.radios[k], app.cx_pages[k]
            r.found.page = p.shape = None       # one with a page of its own is talked with there: this is one without
            p.fill()
            key = p.hold_key
            r.tune(146_940_000)                 # a repeater's output: it sends 600 kHz lower, and the key says so
            app.go_page("sdr")
            app.cx_show(str(k))

            def look(word):
                print(f"hold: {word}: sending {r.sending}, Stop {app.cm_stop.get_visible()}, key says {key.word.get_text()!r} {key.why.get_text()!r}", flush=True)
                return False

            def step(ms, do, word):
                GLib.timeout_add(ms, lambda: do() and False)
                GLib.timeout_add(ms + 150, look, word)
            step(700, key.down, "finger down")
            GLib.timeout_add(1900, look, "still down")
            step(2000, key.up, "let go")
            step(2300, key.down, "down again")
            GLib.timeout_add(2700, lambda: time.sleep(1.4) or False)
            GLib.timeout_add(4300, look, "after a screen that stood still for 1.4 s")
            step(4500, key.up, "let go")
            step(4800, key.down, "a third time")
        elif a.startswith("stop"):
            r = next(r for r in app.conn.radios.values() if "send" in r.can)
            take, by = r.take_state, "WSJT-X" if a == "stop" else "this device"
            r.take_state = lambda m: take({**m, "sending": True, "by": by})          # its own reports, one a second, say so too
            r.take_state({"hz": 146520000, "mode": "FM"})
            app.go_page("map" if a == "stop map" else "radio")
        elif a.startswith("program"):           # "program hamlib": what the Connect page says about it, with the list of radios open ("shut": without; "more": the other settings). Nothing of it runs
            app.go_page("radios")
            app.ra_pick.set_active_name("connect")
            app.cx_detail(a.split()[1])
            keys = [w for w in walk(app.cx_right) if isinstance(w, Gtk.Button) and (w.get_child().get_label() if isinstance(w.get_child(), Gtk.Label) else "") == "Pick your radio"]
            if a.endswith(" more"):
                next(w for w in walk(app.cx_right) if isinstance(w, Gtk.Button) and isinstance(w.get_child(), Gtk.Label) and w.get_child().get_label() == "More settings").emit("clicked")
            if keys and len(a.split()) == 2:
                keys[0].emit("clicked")
                end = time.monotonic() + 3
                while time.monotonic() < end:
                    GLib.MainContext.default().iteration(False) or time.sleep(0.02)
                next(w for w in walk(app.cx_right) if isinstance(w, Gtk.SearchEntry)).set_text("icom 7")
        elif a.startswith("load"):
            self.load(a.split(" ")[1])
        else:
            word, *given = a.split(" ")         # or, with TD_TOUR_CXDIR, "of:folder setting=value": somebody else's program for a radio
            f = next(f for f in connectors.find(app.conn.folders) if f.key == (word[3:] if word.startswith("of:") else "pretend-radio"))
            key = app.conn.add(f, dict(g.split("=", 1) for g in given) if word.startswith("of:") else {"kind": a})
            app.cx_start()
            app.go_page("sdr")
            app.cx_show(str(key))

    def load(self, how):
        """What the waterfall costs while directions are given (TD_TOUR_NAV first): the map alone, the radio without its waterfall, then each level. 12 seconds each."""
        import resource
        app = self.app
        if how == "map":
            app.go_page("map")
        else:
            app.state["waterfall"] = how if how != "none" else "calm"
            app.go_page("sdr")
            page = next(iter(app.cx_pages.values()))
            page.shown(True)
            if how == "none":
                page.radio.want("page", ["meter", "supply"])
        beats, fixes, power, was = [], [], [], app.on_gps

        def gps(m):
            if m.get("class") == "TPV":
                fixes.append(time.monotonic())
            return was(m)

        def cpu():
            with open("/proc/stat") as f:
                v = [int(x) for x in f.readline().split()[1:9]]
            u = resource.getrusage(resource.RUSAGE_SELF)
            return time.monotonic(), sum(v) - v[3] - v[4], u.ru_utime + u.ru_stime

        def beat():
            beats.append(time.monotonic())
            if len(beats) % 50 == 0:
                w = [feeds.read(f"{b}/power_now") or "0" for b in glob.glob("/sys/class/power_supply/BAT*")]
                power.append(sum(int(x) for x in w) / 1e6)
            return not beats[1:] or beats[-1] - beats[0] < 10

        def begin():
            app.on_gps = gps
            at = cpu()
            GLib.timeout_add(10, beat)

            def done():
                app.on_gps = was
                now, late = cpu(), sorted((b - a for a, b in zip(beats, beats[1:])), reverse=True)
                each = now[0] - at[0]
                print(f"load {how:6} dashboard {100 * (now[2] - at[2]) / each:3.0f} % of a core, whole device {100 * (now[1] - at[1]) / os.sysconf('SC_CLK_TCK') / each / os.cpu_count():3.0f} %, "
                      f"{sum(power) / max(1, len(power)):.1f} W; loop late: longest {late[0] * 1000:.0f} ms, over 100 ms {sum(x > 0.11 for x in late)}; "
                      f"positions {len(fixes)}, longest gap {max((b - a for a, b in zip(fixes, fixes[1:])), default=0):.2f} s; guiding {app.guiding}", flush=True)
                return False
            GLib.timeout_add(10200, done)
            return False
        GLib.timeout_add(1500, begin)

    def radio_part(self, a):
        """The panels and small windows of the receiver's pages."""
        app = self.app
        if self.popup:
            self.popup.popdown()
            self.popup = None
        app.go_page({"settings": "scan", "typed": "freqs", "rewound": "scan"}.get(a, "sdr"))
        app.rewind_made_up = {"kept_s": 412.0, "behind_s": 0 if a == "rewind" else 95.0, "back": a != "rewind", "paused": a == "sound", "heard": "Channel 16", "heard_at": time.time() - 95}
        if a in ("filters", "sound"):
            app.cm_beside(a)
        elif a == "edit":
            app.cm_beside("bank")
            app.cm_edit_key.set_active(True)
        elif a == "digits":
            app.cm_edit_key.set_active(False)
            self.popup = app.cm_head.press.get_popover()
            self.popup.popup()
            for d in "156.45":
                self.popup.press(d)
        elif a.startswith("mark"):              # a question mark was touched: the answer, or nothing certain, or giving it a name
            m = {"width": 12_000, "db": 31.0, "kind": "fsk", "sure": 0.8, "tones": 2, "shift": 1000, "speed": 1200, "repeat": None, "on": 0.4, "centre": 0}
            app.on_signal_mark({"hz": 161.65e6, "width": 26_000})
            lib = {s["name"]: s["id"] for s in sigid.library()}
            ids = [next((i for n, i in lib.items() if w in n), None) for w in ("Automatic Packet", "Automatic Identification", "POCSAG")]
            v = (0.12, 0.08, 0.02) if a == "mark unknown" else (0.82, 0.07, 0.02)
            why = (["known in this frequency range", "same width", "same speed (1,200 a second)"], ["same width"], ["same kind of modulation"])
            app.sc_job = {"hz": 161.65e6, "picture": ""}
            app.sc_result({"said": sigid.told(m), "m": m, "hz": 161.6502e6, "rank": [{"id": i, "score": s, "sure": s, "why": w} for i, s, w in zip(ids, v, why) if i]}, app.sc_gen)
            if a == "mark name":
                app.sc_ask_name()
        elif a == "receivers":
            app.radios_there = lambda usb=None: {"rtlsdr": [(24, 1766)], "rig": [(0.1, 30)]}      # made up
            app.settings["rounds_on"] = True
            app.go_page("radios")
            app.ra_pick.set_active_name("have")
        elif a == "receivers antenna":
            app.ra_pick.set_active_name("have")
            radios.keep_antenna(app.settings, "Whip on the roof", [(144, 148), (420, 450)])
            app.ra_have_new()
            app.an_edit("a1")
        elif a in ("receivers who", "receivers times", "receivers rest", "receivers short"):
            app.go_page("radios")
            app.ra_pick.set_active_name(a.split()[1])
        elif a == "settings":
            app.cm_scan_settings.set_active(True)
        elif a == "typed":
            app.freq_search.set_text("152.435")

    quiet = False           # no made-up GPS

    def feed(self):
        import gpschip
        if self.quiet:
            return True
        chip = self.app.chip
        if "heard" not in vars(chip):                   # made-up satellites, so no real readings of interference beside them
            real, calm = chip.heard, {"jam": 28, "monitor": 1, "antenna": 2, "noise": 90, "ts": time.time()}
            self.app.trust.hw = calm
            chip.heard, chip.hw = lambda kind, p: None if kind == gpschip.MON_HW else real(kind, p), calm
        self.app.on_gps({"class": "TPV", "mode": 3, "lat": self.pos[0], "lon": self.pos[1], "speed": 1.2 if hasattr(self, "walk_from") else 0, "track": 0})
        self.app.on_gps({"class": "SKY", "uSat": 10, "hdop": 0.9, "satellites": SKY})
        return True

    popup = None            # a small window that is open: the picture is of it

    def plan(self):
        env = os.environ.get
        if env("TD_TOUR_RADIO"):
            self.radio()
        if env("TD_TOUR_HAM"):
            self.ham()
        if env("TD_TOUR_WARNED"):
            self.warned()
        if env("TD_TOUR_COLD"):
            self.cold()
        only = env("TD_TOUR_ONLY", "").split(",") if env("TD_TOUR_ONLY") else [p for _, p in pages(self.app)] + BASES
        steps = []
        for section, name in pages(self.app):
            if name in only or section in only:
                n = SCREENS.get(name, 2) if isinstance(self.app.stack.get_child_by_name(name), Gtk.ScrolledWindow) else 1       # one that doesn't scroll: one picture
                steps += [("page", name, i / max(1, n - 1)) for i in range(n)]
        steps += [("map", base, place) for base in BASES if base in only
                  for place in points(env("TD_TOUR_PLACES") or PLACES)]
        if env("TD_TOUR_RADIO"):
            steps += [("radio", k, None) for k in ("filters", "sound", "edit", "digits", "receivers", "receivers who", "receivers times", "receivers rest", "receivers antenna", "receivers short", "settings", "typed", "rewind", "rewound", "mark", "mark unknown", "mark name") if env("TD_TOUR_RADIO") == "1" or k.split()[0] in env("TD_TOUR_RADIO").split(",")]
        if env("TD_TOUR_CX") and "load" in env("TD_TOUR_CX"):
            base, a, b, mult, shots = env("TD_TOUR_NAV").split(";")
            steps += [("navsetup", base, points(f"{a};{b}")), ("navstart", int(mult), None)]
        if env("TD_TOUR_CX"):
            steps += [("connector", k, None) for k in (env("TD_TOUR_CX").split(",") if env("TD_TOUR_CX") != "1" else ("nothing", "connect", "Everything", "settings", "heard", "Plain", "Receiver", "None", "list", "who", "have", "tap", "stop", "stop map", "hold", "marks", "distress", "distress map"))]
        if env("TD_TOUR_PARTS"):
            steps += [("part", k, None) for k in ("needed", "you", "you others", "maps", "sound", "warnings", "hazards", "hazards keys", "credits", "version", "version new", "coast", "coast fax", "saved", "answer", "wrong", "wrong lightning", "book") if env("TD_TOUR_PARTS") == "1" or k in env("TD_TOUR_PARTS").split(",")]
        if env("TD_TOUR_ASK"):
            steps += [("ask", "q", env("TD_TOUR_ASK"))] + [("wait", i, None) for i in range(5)]
        if env("TD_TOUR_ALARM"):
            steps += [("alarm", "map", None), ("alarm", "radio", None)]
        if env("TD_TOUR_AZIMUTH"):      # reach,place|reach,place…
            steps += [("azimuth", i, x.split(",")) for i, x in enumerate(env("TD_TOUR_AZIMUTH").split("|"))]
        if env("TD_TOUR_PANELS"):
            steps += [("panel", k, None) for k in env("TD_TOUR_PANELS").split(",") if env("TD_TOUR_PANELS") != "1"] or [("panel", k, None) for k in ("layers", "near", "ship", "plane", "plan", "measure", "measured", "frame", "gps", "area", "arealist", "areacard", "mark", "alert", "backup", "restore")]
        if env("TD_TOUR_CHART"):        # 1, or only some of them
            steps += [("chart", k, None) for k in env("TD_TOUR_CHART").split(",") if env("TD_TOUR_CHART") != "1"] or [("chart", k, None) for k in ("search", "layers", "layers radio", "layers marine", "list", "place", "mark", "tools", "plan", "measure", "measured", "measure move", "layers satellite", "frame", "area", "walk", "off", "ways",
                                                   "anchor", "anchored", "line", "compass", "wind", "rec", "recline", "mob", "alarm")]
        if env("TD_TOUR_DATA"):         # base;lat,lon,zoom;lat,lon to tap;layer,layer
            steps += [("data", i, d.split(";")) for i, d in enumerate(env("TD_TOUR_DATA").split("|"))]
        if env("TD_TOUR_SEARCH"):
            steps += [("search", i, t) for i, t in enumerate(env("TD_TOUR_SEARCH").split("|"))]
        if env("TD_TOUR_HAZARDS"):          # 1, or some of them: shoal,shoal2
            steps += [("hazard", k, None) for k in ("pick", "shallow", "around", "shoal", "shoal2", "noway", "unsure", "rocks", "bridges", "lanes", "leave", "ahead", "low", "here", "here2", "here3", "list", "quebec", "warning", "ships", "notice", "harbour", "legend", "legend2", "legend3", "sign", "sign2", "square") if env("TD_TOUR_HAZARDS") == "1" or k in env("TD_TOUR_HAZARDS").split(",")]
        if env("TD_TOUR_HAZARDS") == "here-steps":
            steps.append(("hazard", "here-steps", None))
        if env("TD_TOUR_PROP"):
            steps += [("prop", k, None) for k in ("Europe", "Nearby (to 400 km)", "map")]
        if env("TD_TOUR_WX"):
            steps += [("wx", k, env("TD_TOUR_WX").split(";")) for k in ORDER + ("place", "play", "off")]
        if env("TD_TOUR_SIGNALS"):      # a recording to identify
            steps += [("signals", k, env("TD_TOUR_SIGNALS")) for k in ("library", "identify", "result")]
        if env("TD_TOUR_TRACK") and env("TD_KEPT"):
            steps += [("track", k, None) for k in ("record", "all", "leg", "kept")]
        if env("TD_TOUR_LOS"):
            steps.append(("los", "x", points(env("TD_TOUR_LOS"))))
        if env("TD_TOUR_NAV") and "load" not in (env("TD_TOUR_CX") or ""):
            base, a, b, mult, shots = env("TD_TOUR_NAV").split(";")
            steps += [("navsetup", base, points(f"{a};{b}")), ("navstart", int(mult), None)]
            steps += [("wait", i, None) for i in range(int(shots))]
        if env("TD_TOUR_TAPS"):
            steps.append(("taps", "", None))
        if env("TD_TOUR_HEARD"):                        # a file with things to say, one a line: prints what the dashboard answers
            with open(env("TD_TOUR_HEARD")) as f:
                steps += [("wait", 0, None)] + [("heard", x.strip(), None) for x in f if x.strip()]
        if env("TD_TOUR_BENCH"):
            steps += [("wait", 0, None), ("bench", "", None)] + [("wait", i, None) for i in range(1, 4)]
        steps += [("wait", i, None) for i in range(int(env("TD_TOUR_WAIT") or 0))]
        return steps

    def step(self):
        app = self.app
        if self.n > 0 and not self.done and self.steps[self.n - 1][0] != "heard":        # first a picture of the last step, then come back here
            self.shot(*self.steps[self.n - 1])
            return False
        self.done = False
        if self.n >= len(self.steps):
            app.quit()
            return False
        kind, a, b = self.steps[self.n]
        self.n += 1
        left = app.win.get_visible_dialog() if hasattr(app.win, "get_visible_dialog") else None
        if left:                                # a question of the step before: nobody answers it here, and it would cover every picture that follows
            left.force_close()
        if self.freezes:
            self.freezes.what = f"{kind} {a} {b if isinstance(b, (int, float, str)) else ''}"
        if kind == "taps":
            taps(app)
        if kind == "bench":
            bench(app)
        if kind == "heard":
            if a == "(dark)":                       # as if nobody had touched it for a while
                app.touched_at = app.shown_until = -1e9
                app.tick_saver()
                a = "how is the battery"
                print("dark:", app.dark, "glides:", app.map.glide.wanted(), "asks the internet:", [k for k in ("aircraft", "radar") if app.layers.get(k)], flush=True)
            told, began = [], time.monotonic()
            app.tell = lambda text, keep=True: told.append(text)
            try:
                app.heard(a)
            except Exception as e:
                told.append(f"ERROR {e!r}")
                sys.excepthook(*sys.exc_info())

            def wait():
                if not told and time.monotonic() - began < 5:
                    return True
                print(f"heard: {time.monotonic() - began:4.1f} s  {a}  ->  {told[0] if told else '(nothing)'}", flush=True)
                self.done = True                # no picture of it
                GLib.idle_add(lambda: self.step() and False)
                return False
            GLib.timeout_add(50, wait)
            return False
        if kind == "connector":
            self.connector(a)
            GLib.timeout_add(12500 if a.startswith("load") else {"hold": 5300, "first touch": 11000}.get(a, int(os.environ.get("TD_TOUR_PACE", 4000))), self.step)
            return False
        if kind == "hazard":
            self.hazard(a)
            GLib.timeout_add_seconds(45 if a == "here-steps" else 6 if a in ("around", "quebec", "ships", "notice", "harbour") else 3, self.step)
            return False
        if kind == "data":
            for k in ("wxmap", *FROM):
                app.set_layer(k, k in b[3].split(","))
            if b[0] == "freqs":
                app.go_page("freqs")
                app.freq_search.set_text(b[1])
            else:
                app.go_page("map")
                app.set_base(b[0])
                (la, lo, z), = points(b[1])
                app.map.set_center(la, lo, z)
                if b[2]:
                    (la, lo), = points(b[2])
                    app.select(la, lo)
                    app.look_up(la, lo)
        if kind == "search":
            if not a:
                app.go_page("map")
                app.state["base"] = "street"
                app.map.set_center(*self.pos, 13)
            app.list_btn.set_active(False)
            app.on_clear()
            app.entry.set_text(b.rstrip("!"))
            if b.endswith("!"):
                GLib.timeout_add(600, lambda: app.on_search() and False)
        if kind == "azimuth":
            import azimuth as az
            app.open_azimuth()
            app.az_reach_pick.set_active_name(b[0])
            if len(b) > 2:
                app.az_entry.set_text(b[2])
            if b[1]:
                (name, _, at), *_ = az.find(b[1])
                app.az_choose({"name": name, "at": at})
                app.on_az_keep()
        if kind == "prop":
            if a == "map":
                app.on_reach()
                GLib.timeout_add_seconds(9, self.step)
                return False
            app.open_prop()
            app.pr_set("prop_to", a)
        if kind == "page":
            app.go_page(a)
            pg = app.stack.get_visible_child()
            if isinstance(pg, Gtk.ScrolledWindow):
                adj = pg.get_vadjustment()
                GLib.timeout_add(1500, lambda: adj.set_value((adj.get_upper() - adj.get_page_size()) * b) and False)
        elif kind == "map":
            app.go_page("map")
            app.state["base"] = a
            app.map.set_center(*b)
        elif kind == "ask":
            app.go_page("ask")
            app.ask_entry.set_text(b)
            app.on_ask()
        elif kind == "radio":
            self.radio_part(a)
        elif kind == "part":
            self.tablet_part(a)
        elif kind == "signals":
            if a == "library":
                app.open_signals()
                app.sig_entry.set_text("weather")
            elif a == "identify":
                app.sig_identify({"path": b, "hz": 14_074_000 if "ft8" in b else None})
        elif kind == "track":
            self.track(a)
        elif kind == "alarm":
            app.go_page(a)
            app.map.set_center(*self.pos, 16)
            app.nav.anchor = {"lat": self.pos[0] + 0.0007, "lon": self.pos[1], "radius_m": 40, "ts": 0}
            app.nav.anchor_state = {"state": "drag", "dist_m": 78, "silenced": False,
                                    "msg": "ANCHOR DRAGGING: 78 m from the anchor (limit 40 m)."}
        elif kind == "panel":
            self.panel(app, a)
        elif kind == "chart":
            self.chart(app, a)
        elif kind == "wx":
            place, hours, base = b
            if a == ORDER[0]:
                app.go_page("map")
                app.state["base"] = base
                app.map.set_center(*points(place)[0])
                app.aprs.stations["TEST-1"] = {"call": "TEST-1", "lat": self.pos[0] + 0.3, "lon": self.pos[1] - 0.6,
                                               "ts": time.time(), "via": "radio", "kind": "station", "sym": "Weather station",
                                               "col": (0.2, 0.4, 0.8), "wx": {"wind_kmh": 41, "gust_kmh": 63,
                                                                              "wind_dir": 160, "temp_c": 5.5}}
                app.wx_btn.set_active(True)
                app.wx_scale.set_value(float(hours))
            if a in ORDER:
                app.wx_kinds.set_active_name(a)
            elif a == "place":
                app.wx_scale.set_value(0)
                app.select(*points(place)[0][:2])
            elif a == "play":
                app.on_clear()
                app.play_weather(True)
                self.drawn, app.map.draw_ms = time.monotonic(), []
            else:
                ms = sorted(app.map.draw_ms) or [0]
                print(f"weather playing: {len(ms) / (time.monotonic() - self.drawn):.0f} pictures a second, "
                      f"drawing takes {ms[len(ms) // 2]:.0f} ms (worst {ms[-1]:.0f})", flush=True)
                app.map.draw_ms = None
                app.wx_btn.set_active(False)
        elif kind == "los":
            import los
            app.go_page("map")
            self.pos = b[0]
            self.feed()
            app.map.set_center((b[0][0] + b[1][0]) / 2, (b[0][1] + b[1][1]) / 2, 10)
            app.select(*b[1])
            app.los_done(los.check(b[0], b[1], 2, 30, 146))
        elif kind == "navsetup":
            app.go_page("map")
            app.state["base"] = a
            self.pos = b[0]
            self.feed()
            app.map.set_center(*b[0], 13)
            app.select(*b[1])
            app.on_route()
        elif kind == "navstart":
            app.start_sim()
            if app.sim:
                app.sim.mult = a
                app.sim_btn.set_label(f"Sim {a}×")
            app.map.set_center(*app.me, 15)
        GLib.timeout_add_seconds(2 if kind == "chart" and a not in ("search", "wind", "place") else 4 if kind in ("page", "ask", "navstart", "wx", "panel") else 8, self.step)
        return False

    def chart(self, app, name):
        """One panel after the other. Nothing here is saved: the test copy can't write."""
        lat, lon = self.pos
        if self.popup:
            self.popup.popdown()
            self.popup = None
        app.go_page("map")
        p = app.cm_panels.get(app.cm_now)
        if p and p.measure(Gtk.Orientation.HORIZONTAL, -1)[0] > p.width:
            print(f"panel {app.cm_now} TOO WIDE: {p.measure(Gtk.Orientation.HORIZONTAL, -1)[0]}")
        if name not in ("measured", "measure move"):
            app.map_again()
        if name == "more":                      # on a phone only
            self.popup = app.cm_key_col.get_last_child().get_popover()
            self.popup.popup()
        elif name == "whole":                   # a panel pulled up
            app.ph_up = True
            app.cm_toggle("tools")
        elif name == "search":
            app.map.set_center(lat, lon, 13)
            app.cm_toggle("search")
            app.entry.set_text("hotel")
        elif name.startswith("layers"):
            app.set_base("marine" if "marine" in name else "satellite" if "satellite" in name else "street")
            app.layers_btn.set_active(True)
            if "radio" in name:
                app.cm_layer_pick.set_active_name("radio")
        elif name == "list":
            app.set_base("street")
            app.list_btn.set_active(True)
        elif name == "place":
            app.map.set_center(lat, lon, 11)
            app.select(lat + 0.03, lon - 0.09)
            app.look_up(lat + 0.03, lon - 0.09)
        elif name.startswith("measure"):
            measure(app, name, lat, lon)
        elif name == "frame":
            frame(app, lat, lon)
        elif name in ("mark", "plan", "area"):
            {"mark": app.hazard_btn, "plan": app.plan_btn, "area": app.area_btn}[name].set_active(True)
            for d in ((0.02, 0.02), (0.03, 0.05)):
                app.on_map_tool_tap(lat + d[0], lon + d[1])
        elif name.startswith("station"):            # "station": a gas station's sheet; "station diesel": marked by hand
            import places
            import search
            app.map.set_center(lat, lon, 15)
            app.select_object("place", search.result(places.by_kind(["fuel"], (lat, lon), 20, 1)[0], (lat, lon)), True)
            if " " in name:
                app.mark_station(name.split()[1][0])
        elif name.startswith("stops"):              # "stops", "stops diesel", "stops refill"
            app.open_fuel((name.split() + ["gas"])[1])
            end = time.monotonic() + 9          # the ways to them are worked out
            while time.monotonic() < end and app.cm_fuel_say.get_text().startswith("Looking"):
                GLib.MainContext.default().iteration(False) or time.sleep(0.02)
        elif name in ("tools", "anchor"):
            app.cm_want(name, True)
        elif name.startswith("add"):                # "add own"
            app.go_page("add")
            app.ad_what.set_active_name(name.split()[1] if " " in name else "books")
        elif name.startswith("setup"):              # "setup maps Maine+Ontario"
            _, step, *names = name.split(" ", 2)
            app.go_page("downloads")
            app.dl_setup()
            for n in names[0].split("+") if names else []:
                app.su_buttons[n].set_active(True)
            app.su_go(step)
        elif name.startswith("say "):               # a message at the bottom of the map
            app.toast(name[4:])
        elif name.startswith("missing"):            # after another step: the form of the page that is open, "missing 2" its third one
            if name.startswith("missing problem"):      # the one at the version, "missing problem details" its second step
                app.go_page("settings")
                app.cm_set_keys["Version"].set_active(True)
                app.show_version()
                self.popup = next(p for p in app.cm_missing_pops if p.word != "Something missing?")
            else:
                app.go_page("downloads")
                app.dl_regions()
                self.popup = [p for p in app.cm_missing_pops if p.word == "Something missing?"][int(name[8:] or 0)]
            self.popup.popup()
            if name.endswith("details"):
                self.popup.steps.set_visible_child_name("details")
        elif name.startswith("regions"):            # "regions Maine more"
            region = name[8:].removesuffix(" more").removesuffix(" key")
            app.go_page("downloads")
            app.dl_regions()
            app.rg_steps.set_visible_child_name("names")
            app.rg_group.set_active_name("own" if region == "own" else next((g for g, all_ in regions.groups().items() if region == g or region in all_), "Canada"))
            app.rg_which.set_active_name("more" if name.endswith("more") else "packs")
            if regions.region(region):
                app.rg_open(region)
                if name.endswith(" key"):
                    app.rg_show(view="key")
        elif name == "anchored":
            app.nav.anchor = {"lat": lat + 0.0002, "lon": lon, "radius_m": 60, "ts": time.time()}
            app.nav.anchor_state = {"state": "ok", "dist_m": 22, "silenced": False, "msg": ""}
            app.map.set_center(lat, lon, 16)
            app.cm_want("anchor", True)
        elif name == "compass":
            app.nav.anchor = None
            app.show_compass_menu(None)
        elif name == "wind":
            app.cm_close("compass")
            app.map.set_center(lat, lon, 7)
            app.wx_btn.set_active(True)
        elif name == "rec":
            app.wx_btn.set_active(False)
            import nav
            nav.TRACKS = self.out
            app.map.set_center(lat, lon, 14)
            app.rec_btn.set_active(True)
        elif name in ("walk", "off"):
            import nav
            import dem
            lat, lon = getattr(self, "walk_from", (lat, lon))
            line = [(lat + 0.0009 * i, lon - 0.0012 * i + 0.002 * math.sin(i / 3)) for i in range(60)]
            app.map.set_center(lat + 0.01, lon - 0.01, 14)
            if name == "walk":
                app.rec_btn.set_active(False)
                app.trail = nav.TrailFollow({"name": "Test trail", "pts": [(*p, dem.elevation(*p)) for p in line]})
            app.set_base("topo")
            self.walk_from = lat, lon
            self.pos = line[14] if name == "walk" else (line[14][0], line[14][1] + 0.002)
            self.feed()
            app.tick_trail()
        elif name == "ways":
            app.stop_trail()
            self.pos = lat, lon = getattr(self, "walk_from", (lat, lon))
            self.feed()
            app.select(lat + 0.03, lon - 0.09)
            app.cm_go_by("direct")
        elif name == "recline":
            app.cm_want("tools", True)
        elif name == "mob":
            app.rec_btn.set_active(False)
            app.nav.mob = {"lat": lat + 0.001, "lon": lon - 0.002, "ts": time.time() - 48, "fix_age": 1}
            app.picker.mode = "boat"
            app.update_navchips()
        elif name == "alarm":
            app.nav.mob = None
            app.update_navchips()
            app.nav.anchor = {"lat": lat + 0.0007, "lon": lon, "radius_m": 40, "ts": 0}
            app.nav.anchor_state = {"state": "drag", "dist_m": 78, "silenced": False, "msg": "ANCHOR DRAGGING: 78 m from the anchor (limit 40 m)."}

    def panel(self, app, name):
        lat, lon = self.pos
        if name in ("backup", "restore"):           # on a made-up stick: a folder of the test
            import backup
            stick = f"{self.out}/stick"
            os.makedirs(stick, exist_ok=True)
            backup.sticks = lambda also=(): [{"dev": "/dev/none", "name": "TESTSTICK", "size": 32 << 30, "at": stick}]
            app.go_page("system")
            (app.on_backup if name == "backup" else app.on_restore)()
            return
        if name == "layers":
            app.go_page("map")
            app.state["base"] = "street"
            app.map.set_center(lat, lon, 13)
            app.aprs.stations["TEST-1"] = {"call": "TEST-1", "lat": lat + 0.02, "lon": lon - 0.03, "ts": time.time(), "via": "radio",
                                           "kind": "station", "sym": "Car", "col": (0.2, 0.4, 0.8), "comment": "Test station"}
            app.layers_btn.set_active(True)
        elif name == "near":
            app.open_list("near")
        elif name == "ship":
            app.list_btn.set_active(False)
            app.select_object("ship", {"id": "316000000", "name": "TEST FERRY", "type": "Passenger", "lat": lat - 0.02, "lon": lon,
                                       "sog": 14.2, "cog": 170, "ts": time.time()}, centre=True)
        elif name == "unheard":                     # ships, aircraft and stations of different ages
            app.go_page("map")
            app.list_btn.set_active(False)
            now = time.time()
            for k in ("ships", "aircraft", "aprs"):
                app.layers[k] = True
            sea = {"type": "Cargo", "sog": 11.0, "dest": "TORONTO"}
            app.ships.ships = {1: {**sea, "id": 1, "name": "FRESH ONE", "lat": lat - 0.10, "lon": lon - 0.1, "cog": 120, "ts": now},
                               2: {**sea, "id": 2, "name": "SOME TIME AGO", "lat": lat - 0.16, "lon": lon + 0.02, "cog": 100, "ts": now - 40 * 60},
                               3: {**sea, "id": 3, "name": "LONG AGO", "lat": lat - 0.12, "lon": lon + 0.25, "cog": 300, "ts": now - 9 * 3600}}
            app.aircraft.planes = {"a": {"id": "a", "call": "TEST123", "type": "DH8D", "reg": "C-TEST", "squawk": "1200", "lat": lat + 0.08, "lon": lon - 0.35, "alt": 9000, "gs": 250,
                                         "track": 95, "ground": False, "ts": now - 4 * 60, "src": "RTL-SDR"}}
            car = {"kind": "station", "sym": "Car", "col": (0.2, 0.4, 0.8), "comment": "", "via": "RF"}
            app.aprs.stations = {"CAR-9": {**car, "call": "CAR-9", "lat": lat + 0.02, "lon": lon + 0.05, "course": 60, "speed": 50.0, "ts": now - 12 * 60},
                                 "HOUSE-1": {**car, "call": "HOUSE-1", "lat": lat + 0.06, "lon": lon + 0.12, "course": None, "speed": None, "ts": now - 5 * 3600}}
            app.map.set_center(lat - 0.03, lon + 0.05, 10.6)
            app.select_object("ship", app.ships.ships[2])
        elif name == "plane":
            app.select_object("plane", {"call": "TEST123", "type": "DH8D", "reg": "C-TEST", "lat": lat + 0.02, "lon": lon + 0.02,
                                        "alt": 12000, "gs": 280, "track": 90, "squawk": "1200", "src": "test", "ts": time.time()}, centre=True)
        elif name.startswith("measure"):
            app.go_page("map")
            measure(app, name, lat, lon)
        elif name == "frame":
            app.go_page("map")
            frame(app, lat, lon)
        elif name == "plan":
            app.on_clear()
            app.plan_btn.set_active(True)
        elif name == "gps":
            app.plan_btn.set_active(False)
            sats = [(0, 2, 65, 120, 41, 1), (0, 5, 33, 300, 36, 1), (0, 12, 48, 210, 39, 1), (0, 25, 20, 60, 28, 1), (0, 29, 12, 350, 0, 0),
                    (0, 31, 75, 30, 43, 1), (6, 3, 40, 80, 34, 1), (6, 14, 25, 270, 30, 1), (6, 22, 55, 180, 37, 1), (6, 9, 8, 140, 18, 0),
                    (1, 131, 16, 246, 33, 1), (1, 133, 8, 256, 0, 0)]
            app.on_gps({"class": "SKY", "uSat": 9, "hdop": 0.9, "satellites": [
                {"PRN": n, "svid": n, "gnssid": g, "el": el, "az": az, "ss": ss, "used": bool(u)} for g, n, el, az, ss, u in sats]})
            app.open_gps()
        elif name == "area":
            app.map.set_center(lat, lon, 13)
            app.start_area()
            app.area_kind.set_active_name("shape")
            for a, b in ((0.012, -0.03), (0.015, -0.01), (0.004, -0.006), (0.001, -0.018), (-0.004, -0.028)):
                app.on_map_tool_tap(lat + a, lon + b)
        elif name == "arealist":
            app.on_area_save()
            app.areas.add("circle", [(lat - 0.006, lon + 0.012)], "Marina", 400, "both")
            app.areas.add("line", [(lat + 0.012, lon + 0.004), (lat + 0.006, lon + 0.02), (lat + 0.01, lon + 0.035)], "Harbour line")
            app.open_list("areas")
        elif name == "areacard":
            app.list_btn.set_active(False)
            app.select_object("area", app.areas.items[-2])
        elif name == "mark":
            app.on_waypoint_here()
            app.on_mark_exactly()
        else:
            app.on_area(app.areas.items[-2], "enter")

    def hazard(self, what):
        app = self.app
        app.go_page("map")
        lat, lon = self.pos
        if what == "pick":
            app.set_layer("wxmap", False)
            app.set_base("street")
            app.map.set_center(lat, lon, 11)
            app.hazard_btn.set_active(True)
        elif what == "shallow":
            app.settings["draft_m"] = 1.2
            app.hazard_tap(43.6200, -79.3600)
            app.mark_hazard("shallow")
            app.hazards.change(app.sel_obj, depth_m=0.9, note="Sand bar moves, keep to the east side")
            app.update_info()
            app.map.set_center(43.615, -79.36, 12)
        elif what == "around":
            app.hazards.add("flood", 43.7680, -79.4120, note="Water over the road")
            app.select(43.6540, -79.3810)
            app.on_route()
            app.map.set_center(43.75, -79.42, 10.5)
        elif what == "shoal":
            app.settings.update(draft_m=1.8, keel_m=1.2)
            app.set_base("marine")
            app.select(43.5930, -79.2600)
            app.on_route()
            app.map.set_center(43.62, -79.32, 11.5)
        elif what == "ahead":                       # made-up ones on the track
            app.set_base("marine")
            stones = [{"id": f"t{i}", "rock": k, "name": n, "what": "", "depth": d, "pts": [(43.6200 + 0.001 * (i + 1), -79.3700)], "area": False} for i, (k, n, d) in
                      enumerate((("Wreck", "JANE ROE", 1.2), ("Rock", "", None)))]
            rocks.near, app.picker.mode, app.hz_checked = lambda *_a: stones, "boat", 0
            app.check_hazards(time.time(), 43.6180, -79.3700, 3.6, 0)
        elif what == "low":                         # a made-up one on the track
            app.settings.update(draft_m=1.8, keel_m=1.2, air_m=11.0)
            app.set_base("marine")
            overhead.near = lambda *_a: [{"kind": "Bridge", "name": "MADE UP BRIDGE", "clear": 9.1, "clear_open": None, "opens": False, "band": 1, "area": False,
                                          "pts": [[(43.6200, -79.3730), (43.6200, -79.3670)]]}]
            app.picker.mode, app.hz_checked = "boat", 0
            app.check_hazards(time.time(), 43.6180, -79.3700, 11.0, 0)
        elif what == "leave":                       # a made-up forecast
            import departure
            app.set_base("marine")
            app.settings["cruise_kn"] = 8
            one = {"wind": 22.0, "gust": 31.0, "waves": 1.7, "known": 1.0, "leave": time.time()}
            departure.advise = lambda *_a, **_k: {"now": one, "calmer": {**one, "wind": 8.0, "gust": 11.0, "waves": 0.4, "leave": 1798974000 - time.timezone + 7 * 3600}, "kn": 8}
            app.sea_was = None,
            r, _err = app.water_route(self.pos, (43.5930, -79.2600), 0.0)
            r.update(dest=(43.5930, -79.2600))
            app.route_n += 1
            app.route_done(r, "", app.route_n)
            app.list_btn.set_active(False)
            app.select(43.5930, -79.2600)
            app.map.set_center(43.60, -79.30, 12.5)
        elif what == "here-steps":                  # tests/test_here.py: the key and its list, pressed one after the other
            from cm_map import Tick, kids
            said, app.toast = [], lambda t, *_a, **_k: said.append(t)

            def ticks():
                return [w for w in kids(app.he_list) if isinstance(w, Tick)]

            def line(name):
                print("here:", name, "|", app.he_name, "|", app.he_key.get_visible(), "|", app.he_words.get_text(), "|", app.he_head.get_text(), "|", len(ticks()), "|", ",".join(sorted(app.he_picked)), "|", app.he_get.get_sensitive(), "|",
                      app.he_say.get_text(), "|", said[-1] if said else "", flush=True)

            def guide(on):
                app.guiding = on
            todo = [lambda: app.map.set_center(43.65, -79.38, 10.5), lambda: line("toronto"), lambda: app.he_key.emit("clicked"), lambda: line("open"),
                    lambda: [t.set_active(True) for t in ticks()[1:4]], lambda: line("ticked"), lambda: app.he_get.emit("clicked"), lambda: line("got"),
                    lambda: ticks()[0].set_active(True), lambda: app.map.set_center(40.71, -74.01, 9.5), lambda: line("new york"), lambda: app.map.set_center(43.0, -45.0, 9.5), lambda: line("ocean"),
                    lambda: app.cm_want("here", False), lambda: line("shut"), lambda: app.map.set_center(48.86, 2.35, 9.0), lambda: line("paris"), lambda: app.set_base("marine"), lambda: line("paris at sea"),
                    lambda: guide({}), lambda: guide(True), lambda: line("guided"), lambda: guide(None), lambda: app.map.set_center(48.86, 2.35, 4.0), lambda: line("far out")]

            def go():
                app.he_tick()
                if not app.he_busy and go.wait <= 0:
                    if not todo:
                        app.quit()
                        return False
                    try:
                        todo.pop(0)()
                    except Exception as e:
                        print("here: broken", repr(e), flush=True)
                    go.wait = 4
                go.wait -= 1
                return True
            go.wait = 0
            GLib.timeout_add(60, go)
        elif what in ("here", "here2", "here3"):    # the maps of the region under the map, made up: the key, the list, the list of a whole state
            import mapstate
            rows = [("streets", 1, "saved", None), ("addresses", 0, "missing", 176e6), ("businesses", 1, "saved", None), ("topo", 0.37, "part", 590e6), ("charts", 0.42, "coming", None), ("depths", 0, "missing", 19e6),
                    ("elevation", 0, "waiting", 72e6), ("land", 1, "saved", None), ("sites", 0, "missing", 12e6), ("licences", 0, "missing", 12e6)][:7 if what == "here3" else 10]
            mapstate.rows = lambda _name, _view=None: [{"kind": k, "share": s, "state": "missing" if what == "here3" else st, "size": n, "can": k != "streets", "about": "", "area": what != "here3" and k in mapstate.SERVICE} for k, s, st, n in rows]
            app.set_base("street")
            app.map.set_center(*((40.71, -74.01, 9.5) if what == "here3" else (43.6532, -79.3832, 10.5)))
            app.he_at = app.he_seen = None
            GLib.timeout_add(300, lambda: (app.he_tick(), app.he_tick(), False)[-1])
            if what != "here":
                GLib.timeout_add(900, lambda: (app.he_open(), app.he_pick("topo", True), app.he_fill(), False)[-1])
        elif what in ("legend", "legend2", "legend3"):          # what the signs mean: of the sea chart, the streets, the topographic map
            base, tab, *at = {"legend": ("marine", "Buoys", 43.6300, -79.3650, 13.5), "legend2": ("street", "Places", 43.6532, -79.3832, 15.5), "legend3": ("topo", "Ways", 43.6532, -79.3832, 13.0)}[what]
            app.set_base(base)
            app.map.set_center(*at)
            app.lg_open()
            app.lg_pick(tab)
            GLib.timeout_add(300, lambda: (app.lg_fill(), app.lg_pick(tab), False)[-1])
        elif what in ("sign", "sign2"):             # a finger on a sign of the sea chart; what the chart knows about it is made up
            import seamarks
            buoy, rock = {"x": -79.350219, "y": 43.610697}, {"x": -79.3560, "y": 43.6120}
            chart = {"cellName": "CA000000", "compilationScale": "25000"}
            answer = [{"attributes": {**chart, **a}, "geometry": g} for a, g in (
                ({"objectType": "BOYLAT", "OBJNAM": "T1", "COLOUR": "green", "BOYSHP": "spar (spindle)", "CATLAM": "port-hand lateral mark"}, buoy),
                ({"objectType": "LIGHTS", "COLOUR": "green", "LITCHR": "flashing", "SIGPER": "4", "SIGGRP": "(1)"}, buoy),
                ({"objectType": "UWTROC", "WATLEV": "covers and uncovers", "VALSOU": "-0.6"}, rock),
                ({"objectType": "SOUNDG", "Depth": "8.4"}, {"x": -79.3503, "y": 43.6108}),
                ({"objectType": "DEPARE", "DRVAL1": "5", "DRVAL2": "10"}, {"rings": [[[-80, 43], [-80, 44], [-79, 44], [-79, 43], [-80, 43]]]}))]
            seamarks.offline = lambda la, lo, px: seamarks.explain(answer, la, lo, seamarks.AROUND * px, px)
            app.set_base("marine")
            app.map.set_center(43.6120, -79.3530, 14.5)
            at = buoy if what == "sign" else rock
            GLib.timeout_add(500, lambda: (app.map.on_click(None, 1, *(v + 4 for v in app.map.view().to_px(at["y"], at["x"]))), False)[-1])
        elif what == "square":                      # a finger on nothing in particular: the grid square has a line around it
            app.set_base("marine")
            app.map.set_center(43.6700, -79.4600, 12.2)
            GLib.timeout_add(500, lambda: (app.map.on_click(None, 1, *app.map.view().to_px(43.6850, -79.4400)), False)[-1])
        elif what == "lanes":                       # made-up ones on a route
            app.set_base("marine")
            r, _err = app.water_route(self.pos, (43.5930, -79.2600), 0.0)
            r.update(dest=(43.5930, -79.2600), lanes=[{"what": "across", "km": 4.4, "long": 2.0, "off": 6.0}, {"what": "against", "km": 7.4, "long": 2.2, "off": 80.0}])
            app.route_n += 1
            app.route_done(r, "", app.route_n)
            app.list_btn.set_active(False)
            app.select(43.5930, -79.2600)
            app.map.set_center(43.60, -79.30, 12.5)
        elif what == "bridges":                     # made-up ones on a route
            app.settings.update(draft_m=1.8, keel_m=1.2, air_m=11.0)
            app.set_base("marine")
            r, _err = app.water_route(self.pos, (43.5930, -79.2600), 0.0)
            r.update(dest=(43.5930, -79.2600), over=[{"kind": "Bridge", "name": "MADE UP BRIDGE", "clear": 9.1, "clear_open": None, "opens": False, "some": False, "km": 1.4},
                                                     {"kind": "Bridge", "name": "", "clear": 2.1, "clear_open": 41.1, "opens": True, "some": False, "km": 3.5},
                                                     {"kind": "Power line", "name": "", "clear": 38.7, "clear_open": None, "opens": False, "some": False, "km": 6.0}])
            app.route_n += 1
            app.route_done(r, "", app.route_n)
            app.list_btn.set_active(False)
            app.select(43.5930, -79.2600)
            app.map.set_center(43.60, -79.30, 12.5)
        elif what == "rocks":                       # made-up ones beside a route
            app.settings.update(draft_m=1.8, keel_m=1.2)
            app.set_base("marine")
            app.select(43.5930, -79.2600)
            r, _err = app.water_route(self.pos, (43.5930, -79.2600), 0.0)
            at = [tuple(p + (q - p) * t for p, q in zip(r["shape"][-2], r["shape"][-1])) for t in (0.35, 0.5, 0.62)]
            r.update(dest=(43.5930, -79.2600), rocks=[({"rock": "Rock", "name": "", "what": "", "depth": d, "pts": [(la + 0.0004, lo)]}, m, km)
                                                      for (la, lo), d, m, km in zip(at, (-0.5, 1.4, None), (18, 31, 40), (6.1, 7.4, 8.3))])
            app.route_n += 1
            app.route_done(r, "", app.route_n)
            app.list_btn.set_active(False)
            app.select(43.5930, -79.2600)
            app.map.set_center(43.60, -79.30, 12.5)
        elif what == "shoal2":                      # what the card says when there is no way around one
            app.settings.update(draft_m=1.8, keel_m=1.2)
            app.set_base("marine")
            app.select(43.5930, -79.2600)
            r, _err = app.water_route(self.pos, (43.5930, -79.2600), 0.0)
            r.update(shoal={"at": (43.6150, -79.3500), "least": 2, "km": 0.5}, note="", dest=(43.5930, -79.2600))
            app.route_n += 1
            app.route_done(r, "", app.route_n)
            app.list_btn.set_active(False)
            app.select(43.5930, -79.2600)
        elif what in ("noway", "unsure"):           # the longest things that a boat route can say
            app.settings.update(draft_m=2.1, keel_m=1.5)
            app.set_base("marine")
            app.select(43.5930, -79.2600)
            r, err = app.water_route(self.pos, (43.5930, -79.2600), 0.0) if what == "unsure" else (
                None, "No water route found: the coastline has a way, but on the saved charts it dries at low tide, is land, or is narrower than the map detail.")
            if r:
                r.update(dest=(43.5930, -79.2600), note=" · passes close to shore · 12 ft of water or more on the chart, away from the harbours · for 14.6 nmi the saved charts are too rough "
                         "to tell the depth · for 0.6 nmi no depth is known · for 3.2 nmi single rocks and wrecks aren't known · the start is 1.0 km from open water and the "
                         "destination is 0.9 km from open water: the chart has land or drying flats there, that part isn't checked")
            app.route_n += 1
            app.route_done(r, err, app.route_n)
            app.list_btn.set_active(False)
            app.select(43.5930, -79.2600)
        elif what == "list":
            app.on_clear()
            app.open_list("hazards")
        elif what == "quebec":
            app.list_btn.set_active(False)
            app.map.set_center(45.5, -73.6, 7.2)
            h = next((h for h in app.hazards.all() if h.get("source") == "quebec" and h["kind"] == "flood"), None)
            if h:
                app.select_object("hazard", h)
        elif what in ("ships", "notice", "harbour"):
            app.on_area_ok()
            app.on_clear()
            app.set_base("marine")
            app.map.set_center(*{"ships": (43.5, -79.1, 9.3), "notice": (43.60, -79.30, 11.5), "harbour": (43.63, -79.37, 12)}[what])
            h = next((h for h in app.hazards.all() if h["kind"] == "shallow" and h.get("no") and what == "notice"
                      and 43.2 < h["pts"][0][0] < 43.9 and -79.9 < h["pts"][0][1] < -78.5), None)
            if h:
                app.select_object("hazard", h)
        else:
            app.on_clear()
            app.hazards.told.clear()
            app.check_hazards(time.time(), 43.7660, -79.4300, 20, 85)

    def track(self, what):
        """The track tool, with a made-up ride: a road, a stop, and a loop back on foot."""
        import nav
        import tracks
        app, t0 = self.app, time.time() - 7200
        if what == "record":
            app.go_page("map")
            nav.TRACKS = self.out                       # not among the user's tracks
            app.nav.start_recording()
            app.nav.rec_since -= 1520
            app.nav.track = [(43.70 + i * 2e-4, -79.40 + 0.004 * math.sin(i / 15), 20.0, t0 + i * 3) for i in range(120)]
            app.map.set_center(43.71, -79.40, 13)
            app.tick_rec()
        elif what == "all":
            app.nav.recording = False
            app.tick_rec()
            road = [(43.70 + i * 2e-4, -79.40 + 0.004 * math.sin(i / 15), 20 + 10 * math.sin(i / 20), t0 + i * 2) for i in range(200)]
            walk = [(43.74 + 0.006 * math.sin(i / 60), -79.398 + 0.009 * (1 - math.cos(i / 60)), 25.0, t0 + 1500 + i * 8) for i in range(330)]
            app.open_track({"name": "Fri 25 Dec 2026, 14:05", "path": f"{tracks.FOLDER}/test-only.gpx",
                            "notes": [{"lat": 43.72, "lon": -79.395, "text": "Old bridge, one lane", "ts": t0}],
                            "legs": [{"name": "Leg 1", "note": "", "keep": None, "pts": road}, {"name": "Woods loop", "note": "Wet after rain", "keep": "trail", "pts": walk}]})
        else:
            app.pick_leg(1)
            app.tk_chart.at = 120
            app.on_tk_point(120)
            if what == "kept":
                legs = [{"name": leg["name"], "keep": k, "note": leg["note"], "km": 1.0, "pts": [p[:2] for p in leg["pts"][::6]]} for leg, k in zip(app.tk["legs"], ("road", "trail"))]
                with open(tracks.KEPT, "w") as f:           # TD_KEPT: not the user's own
                    json.dump(legs, f)
                app.close_track()
                app.list_btn.set_active(False)
                app.kept_at = "test"
                app.map.request_render()

    def shot(self, kind, a, b, tries=15):
        detail = f"{b:.2f}" if kind == "page" else f"{b[0]:.2f}_{b[1]:.2f}_z{b[2]}" if kind == "map" else ""
        name = f"{self.n:02d}-{kind}-{a}-{detail}"
        win, clock = self.app.win, self.app.win.get_frame_clock()

        def finish(node):
            if self.freezes:
                self.freezes.what = "(taking the test picture)"
            clock.disconnect(painted)
            if node:
                win.get_native().get_renderer().render_texture(node, None).save_to_png(f"{self.out}/{name}.png")
            elif tries > 1:                 # a busy computer can be late with drawing
                self.shot(kind, a, b, tries - 1)
                return False
            else:
                print("no picture for", name, file=sys.stderr)      # nothing is drawn while the display is off
            self.done = True
            try:
                self.step()
            except Exception:                   # note it and go on with the next one
                sys.excepthook(*sys.exc_info())
                GLib.timeout_add_seconds(1, self.step)
            return False

        def on_paint(_clock):           # just drawn, so nothing is waiting to be redrawn
            snap = Gtk.Snapshot()
            what = self.popup or win
            Gtk.WidgetPaintable.new(what).snapshot(snap, what.get_width(), what.get_height())
            node = snap.to_node()
            if node and not taken:
                taken.append(node)
                GLib.source_remove(late)
                GLib.idle_add(finish, node)
        taken = []
        painted = clock.connect("after-paint", on_paint)
        late = GLib.timeout_add_seconds(16, finish, None)       # the program of the invisible screen now and then stands still for 13 s, once for 46
        win.queue_draw()
