"""Keeps what is under way (going.py) and puts it back when the dashboard starts again."""
import os
import threading
import time

from gi.repository import GLib

import awake
import going
import nav
import store
import tracks
from ui import steady

EVERY_S = 10            # how often the progress is written while something is under way; anything new at once
STEADY_S = 20           # a start that lasts this long was a good one


class GoingOn:
    def start_going(self):
        """At the end of the start: put back what was under way, then keep it."""
        self.keep = going.Keep()
        self.awake = awake.Awake()
        self.kept_route = self.kept_trail = self.kept_sign = None
        self.going_at = 0
        tries = self.keep.read("tries", 0)
        was = self.keep.read("now")
        if was and tries >= 3:                          # it may be what makes the dashboard fail
            was = None
            self.toast("What was under way couldn't be put back.")
        self.keep.put("tries", tries + 1)
        GLib.timeout_add_seconds(STEADY_S, lambda: self.keep.put("tries", 0) and False)
        if not was:
            GLib.timeout_add(1000, steady(self.tick_going))
            return

        def work():
            route = trail = None
            try:
                route, trail = self.keep.read("route"), self.keep.read("trail")
                route = going.route_again(route) if route else None
                if route:
                    self.route_hazards(route)           # here, where it can't hold up the screen
            except Exception:
                import sys
                sys.excepthook(*sys.exc_info())

            def back():
                try:
                    self.go_on(was, route, trail)
                finally:
                    GLib.timeout_add(1000, steady(self.tick_going))
                return False
            GLib.idle_add(back)
        threading.Thread(target=work, daemon=True).start()

    # ------------------------------------------------------------------ keeping
    def tick_going(self):
        self.keep_going()
        if not self.testing:
            why = ("Man overboard" if self.nav.mob else "Directions" if self.guiding else "Following a trail" if self.trail else
                   "Recording a track" if self.nav.recording and not self.nav.paused else None)
            if self.saver:                      # it puts the screen off by itself, without locking it
                self.awake.want(why or "Long trip mode", screen=True)
            else:
                self.awake.want(why, screen=why != "Recording a track")
        return True

    def going_now(self):
        """(what is under way, what of it must be written at once when it changes)"""
        n, r, tr = self.nav, self.route, self.trail
        now = {}
        if r:
            g = self.guide
            now["guide"] = {"on": bool(self.guiding and not self.sim), "leg": None if self.sim else r.get("at_leg"), "trip": self.trip.kept() if self.trip and not self.sim else None,
                            **({"far": g.far, "said": {k: sorted(v) for k, v in g.said.items()}, "reroutes": g.reroutes} if g and not self.sim else {})}
            at, kind, obj = self.goal
            now["goal"] = {"at": at, "name": obj if isinstance(obj, str) else (obj.get("title") or obj.get("name") or obj.get("call")) if isinstance(obj, dict) else None}
        if n.recording:
            now["rec"] = {"file": n.track_file, "paused": n.paused, "since": n.rec_since}
        if tr:
            now["trail"] = {"far": tr.far}
        if n.mob:
            now["mob"] = n.mob
        if self.map_tool == "plan" and self.plan_pts:
            now["plan"] = list(self.plan_pts)
        if self.ms_pts:
            now["measure"] = {"pts": list(self.ms_pts), "closed": self.ms_closed, "open": self.map_tool == "measure"}
        if now and self.follow:
            now["follow"] = True
        sign = (id(r), self.guiding, bool(self.sim), n.track_file if n.recording else None, n.paused, id(tr), str(n.mob), len(now.get("plan", ())), str(now.get("measure")), self.follow)
        return now, sign

    def keep_going(self, last=False):
        if self.route is not self.kept_route:
            self.kept_route = self.route
            self.keep.put("route", going.route_to_keep(self.route) if self.route else None)
        if self.trail is not self.kept_trail:
            t = self.kept_trail = self.trail
            self.keep.put("trail", {"name": t.name, "pts": [(*p, e) for p, e in zip(t.pts, t.ele)]} if t else None)
        now, sign = self.going_now()
        if sign != self.kept_sign or now and (last or time.monotonic() - self.going_at > EVERY_S):
            self.kept_sign, self.going_at = sign, time.monotonic()
            self.keep.put("now", {"ts": time.time(), **now} if now else None)

    def end_going(self):
        """The dashboard ends."""
        if getattr(self, "kept_sign", None) is not None:        # before that nothing has been put back yet: leave it as it is
            self.keep_going(last=True)
        if hasattr(self, "keep"):
            self.keep.wait()

    # ------------------------------------------------------------------ putting it back
    def go_on(self, was, route, trail):
        away = max(0.0, time.time() - was.get("ts", 0))
        told = []
        for part in (self.mob_again, self.rec_again, self.trail_again, self.route_again, self.points_again):
            try:
                told.append(part(was, away, route, trail))
            except Exception:                           # one that fails must not keep the others from coming back
                import sys
                sys.excepthook(*sys.exc_info())
        if was.get("follow") and away < going.GUIDE_S:
            self.follow_btn.set_active(True)
        told = [x for x in told if x]
        if told:
            self.toast(". ".join(told))
        self.update_navchips()
        self.map.queue_draw()

    def mob_again(self, was, away, *_):
        m = was.get("mob")
        if m and time.time() - m["ts"] < going.REST_S:
            self.nav.mob = m
            return "Man overboard is still marked"

    def rec_again(self, was, away, *_):
        rec = was.get("rec")
        if not rec:
            return None
        if away > going.REST_S / 2 or not self.nav.record_on(rec["file"], rec["paused"], rec["since"]):
            def work():
                doc = tracks.finish(rec["file"]) if os.path.exists(rec["file"]) else None
                if doc and not store.READONLY:
                    tracks.save(doc)
            threading.Thread(target=work, daemon=True).start()
            return "The last recording has ended. It is in the list of tracks"
        self.rec_btn.set_active(True)
        self.rec_pause.get_child().set_text("Go on" if self.nav.paused else "Pause")
        self.tick_rec()
        return "The recording is paused" if self.nav.paused else "Recording goes on"

    def trail_again(self, was, away, _route, trail):
        if not (trail and was.get("trail")) or away > going.REST_S:
            return None
        t = self.trail = nav.TrailFollow(trail)
        t.far = was["trail"].get("far")
        self.trail_chip.set_visible(True)
        self.tick_trail()
        return f"Following {t.name}"

    def route_again(self, was, away, route, _trail):
        if not route or away > going.REST_S:
            return None
        g, goal = was.get("guide") or {}, was.get("goal") or {}
        self.route = route
        self.goal = (tuple(goal.get("at") or route["dest"]), "point", goal.get("name"))
        if not route.get("marine"):
            self.load_profile(route, route["shape"])
        self.selected, self.sel_kind, self.sel_obj = self.goal
        self.highlight = None
        self.update_info()
        if not (g.get("on") and away < going.GUIDE_S):
            return None
        self.start_guide(again={**g, "away": away})
        return "The directions go on"

    def points_again(self, was, away, *_):
        """What was being planned or measured."""
        m, plan = was.get("measure"), was.get("plan")
        if away > going.REST_S:
            return
        if m:
            self.ms_pts, self.ms_closed = [tuple(p) for p in m["pts"]], m["closed"]
            if m["open"]:
                self.measure_btn.set_active(True)
            self.ms_done()
        if plan:
            self.plan_btn.set_active(True)
            self.plan_pts = [tuple(p) for p in plan]
            self.update_plan_lbl()
