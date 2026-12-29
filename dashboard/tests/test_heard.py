"""What a connector's radio heard: only what is right gets in, it lands in the right place, an old message never moves a mark back, and a distress call rings."""
import os
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import aprs  # noqa: E402
import feeds  # noqa: E402
import heard  # noqa: E402

NOW = 1_800_000_000


def got(**m):
    return heard.clean({"what": "station", "at": NOW, "by": "APRS", "certain": "yes", **m}, NOW)


assert got(what="ufo") is None and got(at=None) is None and got(at=NOW + 3600) is None and got(at="now") is None and got(at=NOW + 20)["at"] == NOW
d = got(lat=95, lon=10, text=7, course="n", speed_kn=float("nan"), certain="sure")
assert d["lat"] is None and d["text"] == "" and d["course"] is None and d["speed_kn"] is None and d["certain"] == "partly", d
assert got(lat=0, lon=0)["lat"] is None and got(lat=43.6, lon=-79.3)["place"] == "sent"

# a radio's own position
def place(**m):
    return heard.place({"lat": 43.7, "lon": -79.4, "at": NOW, "accuracy_m": 8, "origin": "Little Ear", **m}, NOW)


assert place() == {"class": "TPV", "mode": 2, "lat": 43.7, "lon": -79.4, "eph": 8, "device": "Little Ear"}
assert not any((place(origin="Dashboard"), place(origin=None), place(at=NOW - 30), place(at=None), place(accuracy_m=5000), place(accuracy_m=None), place(lat=0, lon=0), place(lat=91)))

# ships and aircraft
s = heard.ship(got(what="ship", key="316001234", name="NORTHERN EXAMPLE", lat=43.6, lon=-79.3, speed_kn=7.5, course=80), "Little Ear")
assert s == (316001234, {"lat": 43.6, "lon": -79.3, "name": "NORTHERN EXAMPLE", "sog": 7.5, "cog": 80, "ts": NOW, "src": "Little Ear"}), s
assert heard.ship(got(what="ship", name="NO NUMBER", lat=43.6, lon=-79.3), "x") is None and heard.ship(got(what="ship", key=316001234), "x") is None
assert heard.ship(got(what="ship", key="316001234", lat=43.6, lon=-79.3, certain="no"), "x") is None, "received badly: not on the map"
a = heard.aircraft(got(what="aircraft", key="C0FFEE", name="TEST12", lat=43.6, lon=-79.3, speed_kn=300, course=10), "x")
assert a[0] == "c0ffee" and a[1]["call"] == "TEST12" and a[1]["gs"] == 300 and a[1]["ts"] == NOW

# stations, and places that aren't exact
st = heard.station(got(**{"from": "VE3ABC-9"}, lat=43.6, lon=-79.3, speed_kn=10, text="On the road", certain="partly"))
assert st["call"] == "VE3ABC-9" and round(st["speed"], 1) == 18.5 and st["comment"] == "On the road (received with errors, may be wrong)", st
assert heard.station(got(**{"from": "VE3ABC"}, lat=43.6, lon=-79.3, place="square")) is None and heard.station(got(**{"from": "VE3ABC"}, lat=43.6, lon=-79.3, place="list")) is None
assert heard.spot(got(**{"from": "ve3abc"}, by="FT8", lat=43.6, lon=-79.3, place="square", hz=14_074_000)) == ("VE3ABC", "FN03")
assert heard.spot(got(**{"from": "VE3ABC"}, by="FT8", hz=14_074_000)) == ("VE3ABC", None) and heard.spot(got(**{"from": "HELLO THERE"}, by="FT8", hz=1)) is None
assert heard.spot(got(**{"from": "VE3ABC"}, by="FT8", lat=43.6, lon=-79.3, place="list", hz=14_074_000)) == ("VE3ABC", None), "a looked-up place isn't one that was heard"

# distress
yes = got(what="distress", by="DSC", key="316001234", lat=43.6, lon=-79.3, text="Sinking")
assert heard.is_distress(yes) and heard.distress_words(yes)[0] == "Distress call from 316001234. Sinking"
doubt = got(what="distress", by="DSC", certain="no", test=True)
assert heard.is_distress(doubt), "a doubtful test counts as distress"
assert heard.distress_words(doubt)[0] == "Distress call, sender unknown. Received badly, probably wrong"
assert not heard.is_distress(got(what="distress", by="DSC", test=True)) and heard.is_distress(got(what="distress", by="DSC", test="true"))
c = heard.Distress()
assert c.add(yes, NOW) and c.add(yes, NOW + 240) and len(c.calls) == 1, "the same ship again"
assert c.add(doubt, NOW + 250) and len(c.calls) == 2
c.ok(NOW + 300)
assert not c.calls and not c.add({**yes, "at": NOW + 480}, NOW + 480) and c.add({**yes, "at": NOW + 1000}, NOW + 1000), "quiet for ten minutes after OK, then it rings again"
assert not heard.Distress().add(yes, NOW + 4000), "an old one"


# into the dashboard's own lists
class App:
    state = {}
    updates = 0

    def feed_updated(self):
        self.updates += 1


app = App()
ships = feeds.Ships(app)
ships.nmea("!AIVDM,1,1,,B,15M67FC000G?ufbE`FepT@3n00Sa,0*5C", "Little Ear", NOW)
(n, ship), = ships.ships.items()
assert ship["src"] == "Little Ear" and ship["ts"] == NOW and "lat" in ship and ships.local_from == "Little Ear"
where = ship["lat"], ship["lon"]
ships.upd(n, lat=1.0, lon=1.0, ts=NOW - 60, name="LATER KNOWN")
assert (ship["lat"], ship["lon"], ship["ts"], ship["name"]) == (*where, NOW, "LATER KNOWN"), "an older message moved it back"
ships.upd(n, lat=1.0, lon=1.0, ts=NOW + 60)
assert ship["lat"] == 1.0
stations = aprs.APRS.__new__(aprs.APRS)
stations.app, stations.stations, stations.lock = app, {}, threading.Lock()
stations.put(dict(st), "RF")
stations.put({**st, "lat": 10.0, "ts": NOW - 5}, "RF")
assert stations.stations["VE3ABC-9"]["lat"] == 43.6
stations.put({**st, "lat": 43.7, "ts": NOW + 5}, "RF")
assert stations.stations["VE3ABC-9"]["lat"] == 43.7 and len(stations.stations["VE3ABC-9"]["track"]) == 2
stations.ingest("VE3ABC>APRS:!4337.00N/07918.00W-Hello", "RF")
assert stations.stations["VE3ABC"]["comment"] == "Hello" and abs(stations.stations["VE3ABC"]["ts"] - time.time()) < 5
print("heard tests: all passed")
