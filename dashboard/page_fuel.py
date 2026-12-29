"""The gas key: the way to a gas station by road, and afterwards back to where we were going. On a trip that is the next one ahead,
otherwise the nearest (by voice, and in the first layout). The second layout's key lists them to pick from (cm_map.py), and there a
closed one is marked: for now (forgotten after CLOSED_H) or for good.

What to go back to is kept in the route itself (route["fuel"]), so it survives a restart like the route does."""
import sys
import threading
import time

import numpy as np

from gi.repository import GLib

import blackbox
import feeds
import places
import search
import voicenav
from geo import dist_bearing

REACHES = 40, 120, 400          # km around us, the next only if there is nothing in the last
MOST = 8                        # so many of them are looked at by road
AHEAD_KM, OFF_KM = 150, 3       # so far along the trip, and so far beside it, a station counts as on the way
DETOUR_S = 480                  # asked by voice it takes the first one that costs less time than this
CLOSED_H = 12                   # "closed now" is forgotten after this
LISTED = 5
TABS = {"gas": ("Gas", ["fuel"], "local_gas_station"), "food": ("Food", ["fastfood", "restaurant"], "restaurant"), "coffee": ("Coffee", ["cafe", "bakery"], "local_cafe"),
        "sleep": ("Hotels, motels and inns", ["hotel"], "hotel"), "rest": ("Rest areas", ["rest", "toilets"], "wc"), "shops": ("Shops and services", [], "shopping_cart")}
SHOPS = {k: (word, kinds) for k, word, kinds in (
    ("groceries", "Groceries", ["supermarket"]), ("convenience", "Convenience", ["convenience"]), ("pharmacy", "Pharmacy", ["pharmacy"]), ("hardware", "Hardware", ["hardware"]),
    ("department", "Department", ["department"]), ("carparts", "Car parts", ["carparts"]), ("garage", "Garage", ["garage"]), ("outdoor", "Outdoor, sports", ["outdoor"]),
    ("electronics", "Electronics", ["electronics"]), ("liquor", "Liquor", ["liquor"]), ("bank", "Bank, cash", ["bank", "atm"]), ("hospital", "Hospital", ["hospital", "clinic"]),
    ("laundry", "Laundry", ["laundry"]), ("camp", "Campground", ["camp"]), ("othershops", "Other shops", ["shop"]))}
# what is asked for under Gas: (words for the key, words for the title, kinds, the mark it must have: places.MARKS, what to say below)
FUELS = {"gas": ("All", "Gas", ["fuel"], "", ""), "diesel": ("Diesel", "Diesel", ["fuel"], "d", "Stations known to sell diesel. Others may have it too."),
         "refill": ("Propane", "Propane filled here", ["propane", "fuel"], "p", "Some want a call first, and fill only in working hours."),
         "exchange": ("Exchange", "Propane cylinder exchange", ["propane", "fuel", "hardware", "department"], "xw", "Full cylinders for empty ones. Usually: this chain does it at most of its places.")}
SPOKEN = {"gas": ("Gas", "gas station"), "diesel": ("Diesel", "station that is known to sell diesel"), "refill": ("Propane", "place that fills propane"),
          "exchange": ("Propane exchange", "propane exchange")}
STOPS = {k: v[:2] for k, v in {**TABS, **SHOPS}.items()} | {k: (v[1], v[2]) for k, v in FUELS.items()}
KNOWN = ("mcdonald", "tim horton", "a&w", "subway", "burger king", "wendy", "harvey", "kfc", "pfk", "st-hubert", "normandin", "ashton", "dairy queen", "mary brown",
         "pizza hut", "domino", "dixie lee", "valentine", "mikes", "cora", "salvator", "popeyes", "taco bell", "starbucks", "robin's", "greco", "swiss chalet")
AT_ONE_PLACE = 3                # of a town full of restaurants the list shows so many


def along(me, shape, stations, far=AHEAD_KM, off=OFF_KM):
    """[(km along the way, station, index in shape)] of those beside the way still ahead of us, the next first."""
    s = np.array(shape, float)
    k = np.array([111.2, 111.2 * np.cos(np.radians(me[0]))])
    xy = (s - me) * k
    at = int(np.argmin((xy ** 2).sum(1)))
    xy = xy[at:]
    km = np.concatenate([[0], np.cumsum(np.hypot(*np.diff(xy, axis=0).T))]) if len(xy) > 1 else np.zeros(1)
    # points at least every 500 m, so that a long straight stretch counts too
    n = np.arange(0, min(km[-1], far) + 0.25, 0.5)
    line = np.stack([np.interp(n, km, xy[:, 0]), np.interp(n, km, xy[:, 1])], 1)
    out = []
    for p in stations(line / k + me):
        d = np.hypot(*(line - (np.array([p["lat"], p["lon"]]) - me) * k).T)
        i = int(np.argmin(d))
        if d[i] <= off and n[i] > 0.7:                  # what we are just passing is too late
            out.append((float(n[i]), p, at + int(np.searchsorted(km, n[i]))))
    out.sort(key=lambda x: x[0])
    good = []
    for x in out:                                       # the same one under another name
        twin = next((g for g in good if dist_bearing(g[1]["lat"], g[1]["lon"], x[1]["lat"], x[1]["lon"])[0] < 0.15
                     or g[1].get("phone") and g[1]["phone"] == x[1].get("phone")), None)
        if not twin:
            good.append(x)
        elif x[1]["weight"] > twin[1]["weight"]:
            good[good.index(twin)] = x
    return sorted(good, key=lambda x: x[0])


def thinned(found):
    """Of many at one place the best few: the ones everybody knows, then fast food, then what is best known here."""
    out = []
    while found:
        here = [x for x in found if x[0] - found[0][0] < 8]
        found = found[len(here):]
        out += sorted(here, key=lambda x: (not any(k in x[1]["name"].lower() for k in KNOWN), x[1]["kind"] != "fastfood", -x[1]["weight"]))[:AT_ONE_PLACE]
    return out


def has(stop):
    """The mark a place must have for this stop, or ""."""
    return FUELS[stop][3] if stop in FUELS else ""


TELLS = {"gas": "dnp", "exchange": "xw"}           # what a row of the list says about a station; the others have what was asked for


def about(p, stop="gas"):
    """What a row of this list says about a place: "Diesel, Fills propane", or when it is open."""
    return places.about(p, TELLS.get(stop, ""), stop in ("refill", "diesel"))


def beside(line, kinds=("fuel",), has=""):
    """The gas stations, or other places, near these points of the way."""
    seen = {}
    for lat, lon in line[::6]:
        for p in places.by_kind(list(kinds), (float(lat), float(lon)), OFF_KM + 1.5, 60 if len(kinds) == 1 else 200, has):
            seen[p["id"]] = p
    return seen.values()


def nearest(me, near, route):
    """(station, route to it) for the one that is reached first. near: the stations, by distance as the crow flies;
    route(place) -> route or None. A station across the river, or back the way we came, may be far by road."""
    best, seen = None, []
    # the same station may be listed twice, once in the wrong spot: the more important entry is the better one
    good = {}
    for p in near:
        k = p.get("phone") or id(p)
        if k not in good or p["weight"] > good[k]["weight"]:
            good[k] = p
    near = [p for p in near if good[p.get("phone") or id(p)] is p]
    for p in near:
        at = p["lat"], p["lon"]
        air = dist_bearing(*me, *at)[0]
        if best and air > best[1]["km"] or len(seen) >= MOST:
            break
        if any(dist_bearing(*at, *q)[0] < 0.15 for q in seen):          # the same one under another name
            continue
        seen.append(at)
        r = route(at)
        if r and (not best or r["s"] < best[1]["s"]):
            best = p, r
    return best


class FuelPage:
    fuel_busy = False
    fuel_still = None           # since when we stand still on the way to a stop

    def fuel_leg(self):
        """What lies behind the way to a station: {"name", "dest", …}, or None."""
        return (self.route or {}).get("fuel") if self.guiding else None

    def on_gas(self, stop="gas"):
        if self.fuel_busy:
            return
        if self.fuel_leg():
            self.fuel_on("Leaving out the stop.")
            return
        if not self.me:
            self.toast("No GPS position yet")
            return
        self.fuel_busy = True
        self.toast(f"Looking for a {SPOKEN[stop][1]}")
        self.fuel_choices(1, lambda found: self.fuel_found(found[0][:2] if found else None, stop=None if stop == "gas" else stop), stop)

    def open_fuel(self, _kind="gas"):
        """The list to pick from; the second layout has it."""
        self.on_gas()

    # ------------------------------------------------------------------ closed ones
    def fuel_closed(self):
        """[lat, lon, name, when it opens again for us (0: never)] of those the user marked."""
        return [c for c in self.state.get("fuel_closed", []) if not c[3] or c[3] > time.time()]

    def is_closed(self, p, extra=()):
        return any(dist_bearing(p["lat"], p["lon"], c[0], c[1])[0] < 0.15 for c in [*self.fuel_closed(), *extra])

    def mark_closed(self, lat, lon, name, good=False):
        """good: for good. On the way there: on to the next one."""
        rest = [c for c in self.fuel_closed() if dist_bearing(lat, lon, c[0], c[1])[0] >= 0.15]
        self.set_state("fuel_closed", [*rest, [lat, lon, name, 0 if good else round(time.time() + CLOSED_H * 3600)]])
        blackbox.note("fuel", what="closed", name=name, good=good)
        f = self.fuel_leg()
        if f and dist_bearing(lat, lon, *self.route["dest"])[0] < 0.15:
            self.fuel_next()

    def fuel_next(self):
        """The one we are going to is closed."""
        if not self.fuel_busy:
            self.fuel_busy = True
            stop = (self.fuel_leg() or {}).get("stop", "gas")
            self.fuel_choices(1, lambda found: self.fuel_found(found[0][:2] if found else None, "gas" if stop in FUELS else "stop", stop), stop)

    def fuel_here(self):
        """(lat, lon, name) of the place that "it's closed" is about: where we are going, or were in the last half hour."""
        f = self.fuel_leg()
        if f:
            return *self.route["dest"], f["name"]
        last = self.state.get("fuel_last")
        return tuple(last[:3]) if last and time.time() - last[3] < 1800 else None

    # ------------------------------------------------------------------ which there are
    def fuel_choices(self, most, done, stop="gas", seen=()):
        """done([(station, route to it, extra seconds or None)]): on a trip those ahead, the next first; otherwise the nearest.
        stop: which of STOPS. seen: numbers of those that were listed before."""
        kinds, mark = STOPS[stop][1], has(stop)
        me, opts = self.me, dict(self.route_opts())
        heading = self.course if self.moving() and (self.speed or 0) > 4 else None
        f = self.fuel_leg()
        trip = self.guiding and not self.sim and self.route_kind(self.route) == "road"
        goal = f.get("dest") if f else self.route["dest"] if trip else None
        shape = None if f or not trip else self.route["shape"]
        # just been at one and asking again: it was no good
        last = self.state.get("fuel_last")
        extra = [last] if stop in FUELS and last and time.time() - last[3] < 1800 else []

        ways = {}                               # the same places are weighed again for every row of the list

        def to(at, *on, head=heading):
            if (at, on) not in ways:
                ways[at, on] = feeds.route([me, at, *on], opts=opts, heading=head, off_highway=not on)[0]
            return ways[at, on]

        def work():
            found = []
            try:
                way = shape or goal and (feeds.route([me, tuple(goal)], opts=opts, heading=heading)[0] or {}).get("shape")
                if way:
                    ahead = along(me, way, lambda line: beside(line, kinds, mark))
                    for _km, p, i in ahead if stop in FUELS else thinned(ahead):
                        if self.is_closed(p, extra) or p["id"] in seen:
                            continue
                        r = to((p["lat"], p["lon"]))
                        j = i                           # a point some km further on the way: what the stop costs until there
                        while j < len(way) - 1 and dist_bearing(*way[i], *way[j])[0] < 5:
                            j += 1
                        past, plain = to((p["lat"], p["lon"]), tuple(way[j])), to(tuple(way[j]))
                        cost = max(0, past["s"] - plain["s"]) if past and plain else None
                        if r and (most > 1 and (cost or 0) < 1500 or cost is not None and cost < DETOUR_S):
                            found.append((p, r, cost))
                        if len(found) >= most:
                            break
                if not found:
                    for reach in REACHES:
                        near = [p for p in places.by_kind(kinds, me, reach, 40, mark) if not self.is_closed(p, extra) and p["id"] not in seen]
                        while near and len(found) < most:
                            best = nearest(me, near, to)
                            if not best:
                                break
                            found.append((*best, None))
                            near = [p for p in near if dist_bearing(p["lat"], p["lon"], best[0]["lat"], best[0]["lon"])[0] > 0.15]
                        if found:
                            break
            except Exception:
                sys.excepthook(*sys.exc_info())
            if most > 1:                                # the names of the towns, for the list
                for p, _r, _c in found:
                    t = search.town_at(p["lat"], p["lon"])
                    p["town"] = t[0].split(",")[0] if t else ""
            GLib.idle_add(lambda: done(found) and False)
        threading.Thread(target=work, daemon=True).start()

    # ------------------------------------------------------------------ several stops
    def stops_left(self):
        """[(lat, lon, name)] of the stops still to come, the one we are going to first."""
        f = self.fuel_leg()
        return [(*self.route["dest"], f["name"]), *((m["lat"], m["lon"], m["name"]) for m in f.get("more", []))] if f else []

    def legs_ahead(self):
        """[(name, km, seconds)] of the ways after the one we are on: from stop to stop, and to where the trip ends. None: not known yet."""
        f = self.fuel_leg()
        if not f:
            return []
        pts = self.stops_left()
        if f.get("dest"):
            pts.append((*f["dest"], f.get("goal") or "Destination"))
        sign = tuple((round(p[0], 5), round(p[1], 5)) for p in pts)
        had = getattr(self, "legs_had", None)
        if had and had[0] == sign and (had[1] is not None or time.monotonic() < had[2]):
            return had[1]
        self.legs_had = (sign, None, time.monotonic() + 60)         # asked; again in a minute when nothing came
        opts = dict(self.route_opts())

        def work():
            got = []
            for a, b in zip(pts, pts[1:]):
                r = feeds.route([a[:2], b[:2]], opts=opts)[0]
                if not r:
                    return
                got.append((b[2], r["km"], r["s"]))

            def done():
                if self.legs_had[0] == sign:
                    self.legs_had = (sign, got, 0)
            GLib.idle_add(done)
        threading.Thread(target=work, daemon=True).start()
        return None

    def arrivals(self, left_s, left_km):
        """[(name, seconds from now, km from now)] for every stop and the end of the trip. Time spent at the stops isn't known. [] without stops."""
        f = self.fuel_leg()
        if not f:
            return []
        rows = [(f["name"], left_s, left_km)]
        legs = self.legs_ahead()
        if legs is None:
            return [*rows, *((m["name"], None, None) for m in f.get("more", [])), *([(f.get("goal") or "Destination", None, None)] if f.get("dest") else [])]
        for name, km, s in legs:
            left_s, left_km = left_s + s, left_km + km
            rows.append((name, left_s, left_km))
        return rows

    def add_stop(self, lat, lon, name, what="stop", stop=None):
        """One more stop: the nearer ones first."""
        f = self.fuel_leg()
        if not f or not self.me:
            self.stop_at(lat, lon, name)
            return
        if self.fuel_busy:
            self.toast("Still working out the last stop")
            return
        if any(dist_bearing(lat, lon, s[0], s[1])[0] < 0.1 for s in self.stops_left()):
            self.toast("Already one of the stops")
            self.speaker.say(f"{name} is already one of the stops.")
            return

        def far(m):
            return dist_bearing(*self.me, m["lat"], m["lon"])[0]
        new = {"lat": lat, "lon": lon, "name": name, "what": what, "stop": stop}
        self.stop_touched = (lat, lon)
        now = {"lat": self.route["dest"][0], "lon": self.route["dest"][1], "name": f["name"], "what": f.get("what", "gas"), "stop": f.get("stop")}
        more = f.setdefault("more", [])
        if far(new) < far(now) and not f.get("there"):
            self.stop_at(lat, lon, name, what, stop, then=now)          # first there, and then to the one we were going to
            return
        i = next((i for i, m in enumerate(more) if far(m) > far(new)), len(more))
        more.insert(i, new)
        self.kept_route = None                  # to be written down again
        blackbox.note("fuel", what="add", name=name)
        self.toast(f"Stop {i + 2}: {name}")
        self.speaker.say(f"{name} is stop {i + 2}.")

    def set_goal(self, lat, lon, name):
        """The place where the whole trip ends from now on. The stops stay."""
        f = self.fuel_leg()
        if f and not f.get("there"):
            trip = f.get("trip") or self.trip.kept()
            f.update(dest=[lat, lon], at=[lat, lon], goal=name, trip=trip, left_km=f.get("left_km", getattr(self, "left_km", self.route["km"])))
            f["more"] = [m for m in f.get("more", []) if dist_bearing(lat, lon, m["lat"], m["lon"])[0] >= 0.1]
            if dist_bearing(lat, lon, *self.route["dest"])[0] < 0.1:        # it was the stop we are going to
                self.fuel_on(None)
            self.kept_route = None
            blackbox.note("fuel", what="goal", name=name)
            self.toast(f"Destination: {name}")
            self.speaker.say(f"The destination is now {name}. Your stops stay.")
            return
        if self.fuel_busy or not self.me:
            return
        self.fuel_busy = True
        old_left = getattr(self, "left_km", self.route["km"])

        def done(r, err):
            self.fuel_busy = False
            if not r:
                self.toast(err or "No route")
                self.speaker.say(f"I found no way to {name}.")
                return
            blackbox.note("fuel", what="goal", name=name, km=round(r["km"], 1))
            self.speaker.say(f"The destination is now {name}, {voicenav.say_dist(r['km'] * 1000)}, about {voicenav.hours(r['s']).replace(' min', ' minutes')}.", urgent=True)
            self.fuel_go(r, ((lat, lon), "point", name), {"trip": self.trip.kept(), "left_km": old_left})
        self.find_route("road", self.me, (lat, lon), done)

    def trip_list(self):
        """Every place of the trip in its order, the last one is where it ends."""
        if not self.guiding or not self.route:
            return []
        f = self.fuel_leg()
        at = self.route["dest"]
        if not f:
            _at, _kind, obj = self.goal or (at, None, None)
            name = obj if isinstance(obj, str) else (obj.get("title") or obj.get("name")) if isinstance(obj, dict) else None
            return [{"lat": at[0], "lon": at[1], "name": name or "Destination", "what": "stop", "stop": None}]
        out = [{"lat": at[0], "lon": at[1], "name": f["name"], "what": f.get("what", "gas"), "stop": f.get("stop")}, *f.get("more", [])]
        if f.get("dest"):
            out.append({"lat": f["dest"][0], "lon": f["dest"][1], "name": f.get("goal") or "Destination", "what": "stop", "stop": None})
        return out

    def set_trip(self, items, touched=None):
        """The trip goes to these places in this order from now on. Only when the first is another one the way must be worked out again."""
        if self.fuel_busy or not items or not self.me:
            return
        f = self.fuel_leg() or {}
        first, end = items[0], items[-1]
        carried = {"trip": f.get("trip") or self.trip.kept(), "left_km": f.get("left_km", getattr(self, "left_km", self.route["km"]))}
        fuel = {"name": first["name"], "what": first["what"], **({"stop": first["stop"]} if first.get("stop") else {}), "dest": [end["lat"], end["lon"]],
                "at": [end["lat"], end["lon"]], "goal": end["name"], "more": items[1:-1], **carried} if len(items) > 1 else None
        if touched:
            self.stop_touched = (touched["lat"], touched["lon"])
        goal = ((first["lat"], first["lon"]), "point", first["name"])

        def told():
            blackbox.note("fuel", what="order", names=[m["name"] for m in items])
            names = [m["name"] for m in items]
            self.speaker.say(f"We are going to {names[0]}." if len(names) == 1 else "First " + ", then ".join(names) + ".")
            self.toast(", then ".join(names))
        if dist_bearing(first["lat"], first["lon"], *self.route["dest"])[0] < 0.1 and not f.get("there"):
            self.route.pop("fuel", None)
            if fuel:
                self.route["fuel"] = fuel
            self.goal = self.selected, self.sel_kind, self.sel_obj = goal
            self.kept_route = None
            told()
            return
        self.fuel_busy = True
        me, opts = self.me, dict(self.route_opts())
        heading = self.course if self.moving() and (self.speed or 0) > 4 else None

        def done(r):
            self.fuel_busy = False
            if not r:
                self.toast("No route")
                self.speaker.say(f"I found no way to {first['name']}. The trip stays as it was.")
                return
            r["dest"] = (first["lat"], first["lon"])
            if fuel:
                r["fuel"] = fuel
            told()
            self.fuel_go(r, goal, None if fuel else dict(carried))

        def work():
            r = feeds.route([me, (first["lat"], first["lon"])], opts=opts, heading=heading, off_highway=True)[0]
            GLib.idle_add(lambda: done(r) and False)
        threading.Thread(target=work, daemon=True).start()

    def go_last(self, lat, lon, name):
        """There after everything else: where the trip ended until now becomes its last stop."""
        new = {"lat": lat, "lon": lon, "name": name, "what": "stop", "stop": None}
        self.set_trip([*self.trip_list(), new], new)

    def drop_stop(self, i):
        """Leave out one of stops_left()."""
        f = self.fuel_leg()
        if f and not i:
            self.fuel_on("Leaving out the stop.")
        elif f and i <= len(f.get("more", [])):
            del f["more"][i - 1]
            self.kept_route = None

    def stop_at(self, lat, lon, name, what="stop", stop=None, then=None):
        """Any other place on the way, treated like a gas station. then: the stop that comes after it."""
        if self.fuel_busy or not self.me:
            return
        self.fuel_busy = True
        me, opts = self.me, dict(self.route_opts())
        heading = self.course if self.moving() and (self.speed or 0) > 4 else None

        def work():
            r = feeds.route([me, (lat, lon)], opts=opts, heading=heading, off_highway=True)[0]
            GLib.idle_add(lambda: self.fuel_found(r and ({"name": name, "lat": lat, "lon": lon}, r), what, stop, then) and False)
        threading.Thread(target=work, daemon=True).start()

    def fuel_found(self, best, what="gas", stop=None, then=None):
        self.fuel_busy = False
        if not best:
            what = SPOKEN.get(stop or "gas", SPOKEN["gas"])[1] if what == "gas" else ""
            self.toast(f"No {what} found" if what else "No route to that stop")
            self.speaker.say(f"I found no {what}." if what else "I found no way to that stop.")
            return
        p, r = best
        old = self.route if self.guiding and not self.sim and self.route_kind(self.route) == "road" else None
        leg = self.fuel_leg()                   # instead of another stop: afterwards still on to where the trip goes
        r["dest"] = (p["lat"], p["lon"])
        r["fuel"] = {"name": p["name"], "what": what, **({"stop": stop} if stop else {})}
        if leg:
            r["fuel"].update({k: leg[k] for k in ("dest", "at", "goal", "trip", "left_km", "more") if k in leg})
            if then:
                r["fuel"]["more"] = [then, *leg.get("more", [])]
        elif old:
            at, _kind, obj = self.goal or (old["dest"], None, None)
            name = obj if isinstance(obj, str) else (obj.get("title") or obj.get("name")) if isinstance(obj, dict) else None
            r["fuel"].update(dest=list(old["dest"]), at=list(at), goal=name, trip=self.trip.kept(), left_km=getattr(self, "left_km", old["km"]))
        blackbox.note("fuel", what="to", name=p["name"], km=round(r["km"], 1))
        self.speaker.say(f"{SPOKEN.get(stop, SPOKEN['gas'])[0] if what == 'gas' else 'Next stop'}: {p['name']}, {voicenav.say_dist(r['km'] * 1000)}, about {voicenav.hours(r['s']).replace(' min', ' minutes')}.", urgent=True)
        self.toast(f"{p['name']}: {voicenav.show_dist(r['km'] * 1000)}")
        self.fuel_go(r, ((p["lat"], p["lon"]), "point", p["name"]))

    def fuel_go(self, r, goal, trip=None):
        """Follow this route from now on."""
        self.route, self.goal = r, goal
        self.selected, self.sel_kind, self.sel_obj = goal
        self.highlight = None
        self.load_profile(r, r["shape"])
        self.start_guide()
        if trip:
            left = trip.pop("left_km")
            self.trip = voicenav.Trip("road", r["km"], trip["trip"])
            self.trip.replaced(left, r["km"])
        self.update_info()
        self.info_rev.set_reveal_child(False)
        if hasattr(self, "show_keys"):
            self.show_keys()
        self.map.queue_draw()

    def fuel_reached(self):
        """Called while guiding to a station. True: we are there."""
        r = self.route
        f = r.get("fuel")
        if not f or f.get("there"):
            return bool(f)
        km = dist_bearing(*self.me, *r["dest"])[0]
        still = (self.speed or 0) < 1
        self.fuel_still = (self.fuel_still or time.monotonic()) if still else None
        parked = km < 0.35 and still and time.monotonic() - self.fuel_still > 25        # somewhere on its lot, not at a light
        if not (self.guide and self.guide.arrived or km < 0.12 and still or parked):
            return False
        f["there"] = True
        blackbox.note("fuel", what="there")
        if f.get("what", "gas") == "gas":
            self.set_state("fuel_last", [*r["dest"], f["name"], round(time.time())])
        if f.get("dest") or f.get("more"):
            self.speaker.say(f"You are at the {'gas station' if f.get('what', 'gas') == 'gas' and f.get('stop') not in ('refill', 'exchange') else 'stop'}. " + self.look_for(r["dest"]) + "After that, the directions go on.")
            self.fuel_on(None)
        else:
            GLib.timeout_add_seconds(4, lambda: self.guiding and self.route is r and self.stop_guide() and False)
        return True

    def look_for(self, at):
        no = self.unsure_at(*at[:2])
        return f"The map does not know the exact house. Look for number {no}. " if no else ""

    def fuel_on(self, say):
        """Back to where we were going before."""
        r = self.route
        f = r["fuel"]
        if self.fuel_busy:
            return
        if f.get("more"):
            self.fuel_more(f, say)
            return
        if not f.get("dest"):
            self.stop_guide()
            return
        self.fuel_busy = True
        if say:
            self.speaker.say(say)
        self.gtext_lbl.set_text("Working out the way on")

        def done(nr, err):
            self.fuel_busy = False
            if not (self.guiding and (self.route or {}).get("fuel") is f):          # ended, or going somewhere else
                return
            if not nr:
                self.toast(err or "No route")
                GLib.timeout_add_seconds(20, lambda: self.fuel_again(f) and False)
                return
            blackbox.note("fuel", what="on", km=round(nr["km"], 1), s=round(time.time()))
            self.fuel_go(nr, (tuple(f["at"]), "point", f.get("goal")), {"trip": dict(f["trip"]), "left_km": f["left_km"]})
        self.find_route("road", self.me, tuple(f["dest"]), done)

    def fuel_more(self, f, say):
        """On to the next of several stops."""
        self.fuel_busy = True
        if say:
            self.speaker.say(say)
        m = f["more"][0]
        me, opts = self.me, dict(self.route_opts())
        heading = self.course if self.moving() and (self.speed or 0) > 4 else None

        def done(r):
            self.fuel_busy = False
            if self.fuel_leg() is not f:                    # ended, or going somewhere else
                return
            if not r:
                self.fuel_tries = getattr(self, "fuel_tries", 0) + 1
                if self.fuel_tries >= 3:                    # there is no way to it
                    self.fuel_tries = 0
                    f["more"].remove(m)
                    self.speaker.say(f"I found no way to {m['name']}. Leaving it out.")
                    self.fuel_on(None)
                else:
                    GLib.timeout_add_seconds(10, lambda: self.fuel_again(f) and False)
                return
            self.fuel_tries = 0
            f["more"].remove(m)
            self.fuel_found((m, r), m["what"], m["stop"])

        def work():
            r = feeds.route([me, (m["lat"], m["lon"])], opts=opts, heading=heading, off_highway=True)[0]
            GLib.idle_add(lambda: done(r) and False)
        threading.Thread(target=work, daemon=True).start()

    def fuel_again(self, f):
        if self.guiding and (self.route or {}).get("fuel") is f:
            self.fuel_on(None)
