"""A scheduled frequency with the made-up radio as a program of its own (tests/pretend-radio), the real reader of NAVTEX and the real listener for the marine
forecast: there, the sound arrives, and back. Nothing sends. Writes into folders of its own."""
import os
import sys
import tempfile
import threading
import time
import types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.dirname(HERE), HERE]
import gi  # noqa: E402
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import GLib  # noqa: E402

import connectors  # noqa: E402
import marine_feed  # noqa: E402
import radios  # noqa: E402
import visits  # noqa: E402
from run_tests import run_all  # noqa: E402

N = types.SimpleNamespace
kept = tempfile.TemporaryDirectory()
connectors.KEEP = kept.name
marine_feed.SETTLE_S, marine_feed.TRY_S = 0.2, 1


class App(visits.VisitsKeys):
    vhf_feed = co_feed = flat_feed = None
    vs_even_now, guiding, vhf_casts, nav = True, False, [], N(mob=None)

    def __init__(self, **chosen):
        self.top, self.said, self.states, self.loud = tempfile.TemporaryDirectory(), [], [], 0
        self.co_folder, self.settings, self.offers = f"{self.top.name}/coast", {}, []
        self.conn = connectors.Connectors({}, self.tell, [HERE])
        found = next(f for f in connectors.find([HERE]) if f.name == "Made-up radio")
        self.k = self.conn.add(found)
        self.conn.start()
        self.r = self.conn.radios[self.k]
        radios.connected[f"cx{self.k}"] = "Made-up radio"
        self.vs_begin()
        self.settings.update(visits={self.r.found.key: {**visits.FIRST, "on": True, **chosen}}, schedule={"lines": {k: {"every": 0} for k in visits.FETCHES}})
        self.until(lambda: self.r.status == "running" and self.r.state.get("hz"), 10)
        self.home_at = self.r.state["hz"], self.r.state["mode"]

    def tell(self, what, radio, m):
        if what == "state":
            self.states.append(m["hz"])
        elif what == "sound":
            self.loud += 1
            for f in (self.co_feed, self.vhf_feed):
                if f and f.radio is radio:
                    f.put(m)

    def until(self, true, seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if true():
                return
            GLib.MainContext.default().iteration(False) or time.sleep(0.02)
        raise AssertionError((self.r.status, self.r.why, self.r.state, self.said, self.offers))

    def save_settings(self):
        pass

    def home(self):
        return 43.65, -79.38

    def radios_there(self):
        return {f"cx{self.k}": self.r.about.get("hears")}

    def toast(self, text):
        self.said.append(text)

    def offer(self, text, key, go, seconds=30):
        self.offers.append(text)

    def vs_show(self):
        pass

    def rounds_making(self):
        return False

    def rounds_heard(self, kind, since):
        return True

    def co_listen(self):
        pass

    def co_stop(self):
        f, self.co_feed = self.co_feed, None
        f.radio.want("coast", [])
        f.end()
        self.reader = f

    def vhf_from_radio(self, dev):
        self.vhf_feed = marine_feed.Listener(self.r, "FM", 0.05, f"{self.top.name}/marine", ["21B", "23B"], lambda base: None)
        self.vhf_feed.start()

    def close(self):
        self.conn.end()


def test_navtex_with_a_real_program():
    a = App()
    try:
        now = time.time()
        a.vs_notice(a.k, a.r, [{"id": "x", "kind": "navtex", "name": "NAVTEX from First", "hz": 518_000, "start": now, "end": now + 5}], now, 1)
        a.until(lambda: a.r.state["hz"] == 517_000 and a.r.state["mode"] == "USB", 8)
        a.until(lambda: a.loud > 5, 5)
        assert a.co_feed and os.path.isdir(a.co_folder)
        a.vs_tick(now + 3)
        assert a.vs_trip
        a.vs_tick(now + 6)
        a.until(lambda: (a.r.state["hz"], a.r.state["mode"]) == a.home_at, 5)
        assert a.vs_trip is None and a.co_feed is None
        a.until(lambda: a.reader.over(), 5)
        a.until(lambda: not any(t.name.startswith("coast") for t in threading.enumerate()), 5)
    finally:
        a.close()


def test_the_forecast_with_a_real_program():
    a = App()
    try:
        now = time.time()
        a.vs_notice(a.k, a.r, [{"id": "x", "kind": "marine", "name": "the marine forecast", "hz": 161_750_000, "start": now, "end": now + 900}], now, 1)
        a.until(lambda: any(161e6 < h < 162.1e6 for h in a.states), 8)
        a.until(lambda: a.vhf_feed.over(), 25)
        a.vs_tick(now + 20)
        a.until(lambda: (a.r.state["hz"], a.r.state["mode"]) == a.home_at, 5)
        assert a.vs_trip is None and len(a.offers) == 1, a.offers
    finally:
        a.close()


if __name__ == "__main__":
    run_all(globals(), "scheduled frequencies with a program")
