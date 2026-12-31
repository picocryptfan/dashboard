"""Map widget for the Dashboard: draws every live layer over the rendered base map."""
import math
import os
import threading
import time

from gi.repository import Gdk, GLib, Gsk, Gtk
import cairo

import blackbox
import datalayers
from glide import Glide
import feeds
import icons
import mapstyle
import lastheard
import radio
import satellite
import units
import wxheard
import wxlayer
from engine import Renderer, View
from geo import destination, from_grid, to_grid
from icons import FONT
from mapmaker import MapMaker
from page_measure import rgba, words
from picture import Picture, covers, fills, point, rect
from ui import steady


def snr_colour(snr):
    if snr is None:
        return (0.5, 0.5, 0.5)
    t = max(0.0, min(1.0, (snr + 24) / 34.0))
    if t < 0.5:
        return (0.1, 0.3 + 0.9 * t, 1.0 - 0.6 * t)
    return (min(1.0, 2 * (t - 0.5) + 0.3), 0.75 - 0.6 * (t - 0.5), 0.1)


def gc_points(lat1, lon1, lat2, lon2, n=48):
    p1, l1, p2, l2 = map(math.radians, (lat1, lon1, lat2, lon2))
    d = 2 * math.asin(math.sqrt(min(1, math.sin((p2 - p1) / 2) ** 2 +
                                    math.cos(p1) * math.cos(p2) * math.sin((l2 - l1) / 2) ** 2)))
    if d < 1e-9:
        return [(lat1, lon1), (lat2, lon2)]
    out = []
    for i in range(n + 1):
        f = i / n
        a = math.sin((1 - f) * d) / math.sin(d)
        b = math.sin(f * d) / math.sin(d)
        x = a * math.cos(p1) * math.cos(l1) + b * math.cos(p2) * math.cos(l2)
        y = a * math.cos(p1) * math.sin(l1) + b * math.cos(p2) * math.sin(l2)
        z = a * math.sin(p1) + b * math.sin(p2)
        out.append((math.degrees(math.atan2(z, math.hypot(x, y))), math.degrees(math.atan2(y, x))))
    return out


def grid_centre(g):
    try:
        b = from_grid(g)
    except Exception:
        b = None
    if not b:
        return None
    return (b[0] + b[2]) / 2, (b[1] + b[3]) / 2


# ------------------------------------------------------------------ map widget

DEBUG_LOG = os.path.expanduser("~/.cache/gridsquare/map-debug.log")


def debug_log(msg):
    try:
        os.makedirs(os.path.dirname(DEBUG_LOG), exist_ok=True)
        if os.path.exists(DEBUG_LOG) and os.path.getsize(DEBUG_LOG) > 2_000_000:
            os.replace(DEBUG_LOG, DEBUG_LOG + ".old")
        with open(DEBUG_LOG, "a") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg.rstrip() + "\n")
    except OSError:
        pass

OVER = 64           # and what lies on top of it this far
CALM_S = 1.0, 2.0   # what lies on top is drawn again this often while we drive or data comes in: plugged in, on battery
def shape(*points):
    b = Gsk.PathBuilder.new()
    b.move_to(*points[0])
    for p in points[1:]:
        b.line_to(*p)
    b.close()
    return b.to_path()


def disc(r):
    b = Gsk.PathBuilder.new()
    b.add_circle(point(0, 0), r)
    return b.to_path()




def pen(width):
    s = Gsk.Stroke.new(width)
    s.set_line_join(Gsk.LineJoin.ROUND)
    return s


WHITE, BLUE = Gdk.RGBA(1, 1, 1, 1), Gdk.RGBA(0.1, 0.4, 1.0, 1)
TAILS = {"path": [(pen(5), Gdk.RGBA(1, 1, 1, 0.7)), (pen(2.5), Gdk.RGBA(0.1, 0.45, 0.85, 0.85))],      # as page_gps.draw_areas and draw_nav have them
         "rec": [(pen(4), Gdk.RGBA(0.85, 0.15, 0.55, 0.9))]}
ARROW = [(shape((0, -22), (9, 4), (0, -2), (-9, 4)), how, colour) for how, colour in ((Gsk.Stroke.new(4), WHITE), (None, BLUE))]      # our own position
DOT = [(disc(18), Gdk.RGBA(0.1, 0.4, 1.0, 0.25)), (disc(8.5), WHITE), (disc(7), BLUE)]
MARGIN = 256        # the map picture reaches this far past the screen (px), so there is map there when it moves
SEA = {dark: Gdk.RGBA(*mapstyle.colours((dark, False, 1))["water"], 1) for dark in (False, True)}      # where there is no map yet
STREAKS = {"fine": 0.030, "smooth": 0.046, "calm": 0.063}         # seconds between two pictures of the moving wind, as fine as the waterfalls (cx_water)


class MapArea(Gtk.DrawingArea):
    def __init__(self, app):
        super().__init__(hexpand=True, vexpand=True)
        self.app = app
        st = app.state
        self.lat, self.lon, self.zoom = st.get("lat", 43.65), st.get("lon", -79.38), st.get("zoom", 9.0)
        self.covered = 0, 0
        self.rulers = None, None            # what they show, and their picture
        self.ruler_zero = None              # where on the screen they begin
        self.credit = ""                    # whose pictures the satellite map shows
        self.renderer = Renderer()
        self.renderer.fetcher = feeds.TileFetcher(lambda k: GLib.idle_add(self._tile_arrived))
        threading.Thread(target=feeds.forget_gone, daemon=True).start()
        self.maker = MapMaker(self._render_done, self._tile_arrived, debug_log)
        self.picture = None                 # the map: a Picture; its `what` is the options it was drawn with
        self.under = self.under_opts = None         # a coarser one of a larger area, seen where that has gaps
        self.land = None                    # the land on it, while the weather map needs to know
        self.over = None                    # everything on top of the map: a cairo surface as big as the screen,
        self.over_pic = None                # and the finished picture of it
        self.over_stale = True              # something on it changed
        self.over_at = self.over_cost = 0.0     # when it was last drawn, and how long that took (s)
        self.over_due = None                # (timer, when): it will be drawn again
        self.over_old = False               # something on it changed a little: that can wait, see CALM_S
        self.over_rot = 0.0                 # how the map was turned when it was drawn
        self.mark_kind = None               # how our own position was last shown
        self.labels, self.label_scale = {}, 1.0     # see label()
        self.dark = False
        self.asked = 0                      # number of the last request to the map maker
        self.render_due = False             # a redraw is about to start
        self.render_started = None          # when the one in progress started (monotonic)
        self.render_view = self.render_opts = None      # what that one will show
        self.render_quick = False           # it is drawing just the screen, before the picture with the margin
        self.must_render = True             # something changed: having a picture of this place isn't enough
        self.refresh_pending = False        # do it again when it finishes
        self.unfinished_since = None        # waiting for a finished redraw since then
        self.starved = False
        self._bounds = View(self.lat, self.lon, self.zoom, 1280, 700).bounds()
        self.tile_redraw_due = False
        self.drag_origin = None
        self.dragged = False
        self.hits = []
        self.guessing = False
        self.rot = 0.0          # map rotation (deg): course-up when the app sets it
        self.turn = 0           # and what the names in the picture were drawn for
        self.connect("resize", lambda *a: self.request_render())
        self.connect("map", lambda *a: self.request_render())
        drag = Gtk.GestureDrag()
        drag.connect("drag-begin", self.on_drag_begin)
        drag.connect("drag-update", self.on_drag_update)
        drag.connect("drag-end", self.on_drag_end)
        self.add_controller(drag)
        zoom = Gtk.GestureZoom()
        zoom.connect("begin", self.on_pinch_begin)
        zoom.connect("scale-changed", self.on_pinch)
        zoom.connect("end", self.on_pinch_end)
        zoom.connect("cancel", self.on_pinch_end)
        self.add_controller(zoom)
        # not grouped with drag: grouping stops scale-changed from firing
        self.pinching = False
        click = Gtk.GestureClick()
        click.connect("released", self.on_click)
        self.add_controller(click)
        scroll = Gtk.EventControllerScroll(flags=Gtk.EventControllerScrollFlags.VERTICAL)
        scroll.connect("scroll", self.on_scroll)
        self.add_controller(scroll)
        self.weather = wxlayer.WeatherLayer(wxheard.Heard(app.forecast, app.vhf_on_map, lambda: getattr(app, "vhf_issues", None)))
        self.ticker = None
        self.glide = Glide(self)
        self.tails = {}             # "path", "rec": (its points, how many of them are in the picture on top)
        self.moved_at = 0.0
        self.draw_ms = None         # a list: note how long each picture takes (test runs)
        GLib.timeout_add_seconds(60, self._minute)
        GLib.timeout_add_seconds(2, steady(self._watchdog))

    def _minute(self):
        L = self.app.layers
        if L.get("greyline") or L.get("radar") or L.get("lightning"):
            self.request_render(refresh=True)
        return True

    def animate(self, on):
        """Keep redrawing for the moving weather. It pauses by itself while the map isn't visible."""
        if on and self.ticker is None:
            self.ticker = self.add_tick_callback(self._animate)
        elif not on and self.ticker is not None:
            self.remove_tick_callback(self.ticker)
            self.ticker = None

    def _animate(self, _widget, clock):
        now = clock.get_frame_time() / 1e6
        # rain and snow fall at the pace of the screen, that costs next to nothing; streaks need half of it, and a third on battery (they took 70 % of a core)
        if now - self.moved_at >= (0.005 if self.weather.falling() else STREAKS[self.app.cx_water()]):
            dt = min(now - self.moved_at, 0.2)
            self.moved_at = now
            self.app.hurry()
            self.app.step_weather(dt)
            self.weather.move(self.view(), dt)
            self.show_again()
        return True

    def queue_draw(self):
        """Something on top of the map changed: draw that again."""
        self.over_stale = True
        self.show_again()

    def refresh_soon(self):
        """Something on top changed, but nobody is waiting for it: other stations, aircraft, or we moved along a little."""
        self.over_old = True
        self.show_again()

    def position_moved(self):
        """A new GPS position. Our own arrow is placed by the graphics chip; the rest of what lies on top moves along with the
        map and is drawn again now and then. Drawing all of it five times a second took half the processor."""
        s = self.app.shown
        kind = s and s[2], self.app.moving(), self.app.gps_lost
        if kind != self.mark_kind or kind[0] == "estimated":
            self.mark_kind = kind
            self.queue_draw()
        else:
            self.refresh_soon()

    def show_again(self):
        """The map or the weather moved; what's on top only moves along."""
        Gtk.Widget.queue_draw(self)

    def _tile_arrived(self):
        if not self.tile_redraw_due:
            self.tile_redraw_due = True
            GLib.timeout_add(400, self._tile_redraw)
        return False

    def _tile_redraw(self):
        self.tile_redraw_due = False
        self.request_render(refresh=True)
        return False

    def vsize(self):
        """Size of the (unrotated) map plane; a square covering the screen when rotated."""
        w, h = self.get_width(), self.get_height()
        if self.rot:
            d = int(math.ceil(math.hypot(w, h))) + 2
            return d, d
        return w, h

    def view(self):
        return View(self.lat, self.lon, self.zoom, *self.vsize())

    def to_view(self, x, y):
        """Screen point -> map-plane point (undoes course-up rotation)."""
        if not self.rot:
            return x, y
        w, h = self.get_width(), self.get_height()
        vw, vh = self.vsize()
        a = math.radians(self.rot)
        dx, dy = x - w / 2, y - h / 2
        return vw / 2 + dx * math.cos(a) - dy * math.sin(a), vh / 2 + dx * math.sin(a) + dy * math.cos(a)

    def to_screen(self, x, y):
        """The other way around."""
        vw, vh = self.vsize()
        a = math.radians(-self.rot)
        dx, dy = x - vw / 2, y - vh / 2
        return (self.get_width() / 2 + dx * math.cos(a) - dy * math.sin(a),
                self.get_height() / 2 + dx * math.sin(a) + dy * math.cos(a))

    def delta_to_view(self, dx, dy):
        if not self.rot:
            return dx, dy
        a = math.radians(self.rot)
        return dx * math.cos(a) - dy * math.sin(a), dx * math.sin(a) + dy * math.cos(a)

    def set_rotation(self, deg):
        deg = (deg or 0) % 360
        if deg and self.rot and self.glide.on:              # it turns by itself, a little with every picture
            return
        if abs(((deg - self.rot) + 180) % 360 - 180) < 0.5:
            return
        self.rot = deg
        self.request_render(moved=True)

    def set_center(self, lat, lon, zoom=None):
        """Put a place in the middle of the part of the map that is free (see set_free)."""
        self.lat = max(min(lat, 85.0), -85.0)
        self.lon = ((lon + 180) % 360) - 180
        if zoom is not None:
            self.zoom = max(1.0, min(zoom, 17.0))
        dx, dy = self.delta_to_view(*self.beside())
        if dx or dy:
            v = self.view()
            self.lat, self.lon = v.to_ll(v.w / 2 - dx, v.h / 2 - dy)
        self.request_render(moved=True)

    def set_free(self, left=0, below=0):
        """How much of the map a panel at the left and a ruler at the bottom cover."""
        self.covered = left, below

    def beside(self):
        """From the middle of the map to where the place that matters belongs, on screen: the middle of the free part, and
        well below it while the map turns with a course that is being followed, because what matters then lies ahead."""
        left, below = self.covered
        ahead = 0.2 * self.get_height() if self.rot and self.app.follow else 0
        return left / 2, ahead - below / 2

    def near_focus(self, lat, lon):
        """Whether a place is where set_center would put it."""
        x, y = self.to_screen(*self.view().to_px(lat, lon))
        dx, dy = self.beside()
        return math.hypot(x - self.get_width() / 2 - dx, y - self.get_height() / 2 - dy) < 12

    def bring_into_view(self, lat, lon):
        """Move the map only if the place lies under the panel or the ruler, or off the screen."""
        x, y = self.to_screen(*self.view().to_px(lat, lon))
        left, below = self.covered
        if not (left + 24 < x < self.get_width() - 24 and 24 < y < self.get_height() - below - 24):
            self.set_center(lat, lon)

    def zoom_at(self, dz, x=None, y=None):
        v = self.view()
        if x is None:
            x, y = v.w / 2, v.h / 2
        else:
            x, y = self.to_view(x, y)
        lat, lon = v.to_ll(x, y)
        self.zoom = max(1.0, min(self.zoom + dz, 17.0))
        v2 = self.view()
        nx, ny = v2.to_px(lat, lon)
        self.lat, self.lon = v2.to_ll(v2.w / 2 + (nx - x), v2.h / 2 + (ny - y))
        self.request_render(moved=True)

    def request_render(self, refresh=False, moved=False):
        """Redraw the map picture in the background.
        moved=True: only the position or zoom changed, so a picture that already covers it will do.
        refresh=True (new tiles arrived, timers): never cancel a redraw in progress, just redo it once it
        finishes, or a stream of tiles could restart it forever."""
        self.show_again()
        if refresh and self.render_started:
            self.refresh_pending = True
            return
        if not moved:
            self.must_render = True
        if not self.render_due:
            self.render_due = True
            GLib.timeout_add(80, self._start_render)

    def follow_to(self, lat, lon):
        """Keep the map centred on a moving position; a redraw only when it moved enough to see."""
        if self.app.dark:                       # the screen is off: no pictures for nobody
            return
        if self.glide.wanted() and self.app.course is not None:
            self.glide.turn_to = self.app.course if self.app.state.get("course_up") else None
            self.glide.new_fix(lat, lon, self.app.speed or 0, self.app.course)
            return
        x, y = self.view().to_px(lat, lon)
        vw, vh = self.vsize()
        dx, dy = self.delta_to_view(*self.beside())
        if math.hypot(x - vw / 2 - dx, y - vh / 2 - dy) >= 1:
            self.set_center(lat, lon)

    @property
    def bounds_now(self):
        """(south, west, north, east) on screen as of the last redraw. A plain value: any thread may read it."""
        return self._bounds

    NAMES_OFF = 12          # so many degrees may the names lean before they are drawn anew

    def names_turn(self):
        """How far the map is turned, for the names on it: they are part of its picture, and shall be upright."""
        if abs((self.rot - self.turn + 180) % 360 - 180) > self.NAMES_OFF or not self.rot:
            self.turn = round(self.rot) % 360
        return self.turn

    LARGE = 1.25

    def names_big(self):
        """How much larger than usual the names are: the person's choice, or by itself, large while directions are given."""
        how = self.app.state.get("names_size", "auto")
        return self.LARGE if how == "large" or how != "normal" and self.app.guiding else 1.0

    def names_lean(self):
        """While the map turns by itself: new names when these lean too much."""
        if abs((self.rot - self.turn + 180) % 360 - 180) > self.NAMES_OFF and not self.render_started and not self.render_due:
            self.request_render(moved=True)

    @staticmethod
    def but_turn(opts):
        """The picture underneath has no names."""
        return {k: x for k, x in (opts or {}).items() if k != "turn"}

    def _start_render(self):
        self.render_due = False
        v = self.view()
        if v.w < 2 or v.h < 2:
            return False
        self._bounds = v.bounds()
        opts = {"base": self.app.state.get("base", "street"), "greyline": self.app.layers.get("greyline", False),
                "land": self.weather.kind == "waves",
                "overlays": {k for k in ("seamark", "radar", "lightning") if self.app.layers.get(k)},
                "terrain": {k for k in ("hillshade", "contours", "slope") if self.app.layers.get(k)},
                "data": self.app.data_on(), "dark": self.app.map_dark(), "sheets": self.app.state.get("topo_sheets", False), "names": self.app.state.get("sat_names", True),
                "mine": self.app.kept_at if self.app.layers.get("mine") else None,
                "big": self.names_big(), "turn": self.names_turn(), "scale": float(os.environ.get("TD_SCALE", 0)) or self.get_native().get_surface().get_scale()}
        self.credit = satellite.credit(round(v.zoom + math.log2(opts["scale"])), self._bounds) if opts["base"] == "satellite" else ""
        self.app.state["map_scale"] = opts["scale"]         # for map_around.py, which draws tiles ahead
        have = self.picture
        if not self.must_render:            # only moved: perhaps the picture we have, or are making, is enough
            if self.render_started and self.render_opts == opts:
                if covers(self.render_view, v, MARGIN / 2):
                    return False
                if self.render_quick and self.render_view.zoom == v.zoom:
                    self.refresh_pending = True     # nearly done: show that first, or steady movement shows nothing
                    return False
            elif not self.render_started and have and have.what == opts and covers(have.view, v, MARGIN / 2):
                self.app.save_state()
                return False
        self.must_render = False
        self.refresh_pending = False        # whatever it was for, this redraw includes it
        wide = View(v.lat, v.lon, v.zoom, v.w + 2 * MARGIN, v.h + 2 * MARGIN, MARGIN)
        # the screen has gaps or shows something else: draw just the screen first, that is quicker
        self.render_quick = not have or self.but_turn(have.what) != self.but_turn(opts) or not covers(have.view, v)
        jobs = [v, wide] if self.render_quick else [wide]
        # underneath lies a coarser picture of sixteen times the area: while moving fast there is a softer map at the edges, not a gap
        if not (self.under and self.but_turn(self.under_opts) == self.but_turn(opts) and 0.9 < v.zoom - self.under.view.zoom < 3.1 and fills(self.under.view, v, 2)) and v.zoom > 3:
            jobs.append(View(v.lat, v.lon, max(1.5, v.zoom - 2), v.w, v.h, plain=True))
        self.render_view, self.render_opts = wide, opts
        if not self.unfinished_since:
            self.render_gap = self.why_gap(have, v, opts) if self.render_quick else ""
        self.asked = self.maker.ask(jobs, opts)
        self.render_started = time.monotonic()
        if not self.unfinished_since:
            self.unfinished_since = self.render_started

        return False

    @staticmethod
    def why_gap(have, v, opts):
        """For the trip log: why the picture we have doesn't fill the screen."""
        if not have:
            return "no picture"
        if have.what != opts:
            return "changed: " + ", ".join(sorted(k for k in opts if have.what.get(k) != opts[k]))
        if have.view.zoom != v.zoom:
            return f"zoom {have.view.zoom:.2f} to {v.zoom:.2f}"
        x, y = v.to_px(have.view.lat, have.view.lon)
        return f"moved {abs(x - v.w / 2):.0f}, {abs(y - v.h / 2):.0f} px of {(have.view.w - v.w) / 2:.0f}"

    def _render_done(self, number, pic, land, view, last):
        if number != self.asked:            # an old redraw: a newer one is on its way
            return False
        self.render_quick = False
        self.render_started = None if last else time.monotonic()
        if pic and view.plain:
            self.under, self.under_opts = pic, self.render_opts
            self.show_again()
        elif pic:
            if self.unfinished_since:
                blackbox.note("map", s=round(time.monotonic() - self.unfinished_since, 2), z=round(view.zoom, 1), **({"gap": self.render_gap} if self.render_gap else {}))
            self.unfinished_since = None
            self.starved = False
            self.picture, self.land = pic, land
            self.show_again()
            self.app.save_state()
        if self.refresh_pending and (last or not covers(self.render_view, self.view())):
            self.refresh_pending = False
            self.request_render()
        return False

    def _watchdog(self):
        """A redraw that hasn't finished in 10 s: ask again, and log what the map maker was doing."""
        now = time.monotonic()
        if self.render_started and (now - self.render_started > 10 or not self.maker.running()):
            debug_log("render stalled; what the map maker was doing follows" if self.maker.running()
                      else "the map maker had ended: starting it again")
            self.maker.stuck()
            self.render_started = None
            self.request_render()
        if self.unfinished_since and now - self.unfinished_since > 30 and not self.starved:
            self.starved = True
            debug_log("no finished redraw for 30 s: starting the map maker again")
            self.maker.stuck(stop=True)
        return True

    # ---------------- drawing
    def do_snapshot(self, snap):
        """The map, the weather and what's on top, placed by the graphics chip (see picture.py)."""
        t0 = time.monotonic()
        w, h = self.get_width(), self.get_height()
        if w < 2 or h < 2:
            return
        v = self.view()
        snap.push_clip(rect(0, 0, w, h))
        snap.append_color(SEA[self.app.map_dark() or self.app.state.get("base") == "satellite"], rect(0, 0, w, h))
        if self.under and not (self.picture and fills(self.picture.view, v)) and self.but_turn(self.under_opts) == self.but_turn(self.picture.what if self.picture else self.render_opts):
            self.weather.on_map(snap, v, w, h, self.rot, self.under)
        if self.picture:
            self.weather.on_map(snap, v, w, h, self.rot, self.picture)
        if self.app.layers.get("reach"):
            self.app.reach.draw(snap, v, lambda pic: self.weather.on_map(snap, v, w, h, self.rot, pic))
        self.weather.draw(snap, v, w, h, self.rot, self.land)
        self.place_overlay(snap, v, w, h)
        if self.app.layers.get("ruler", True):
            self.draw_rulers(snap, v, w, h)
        if self.credit:
            words(snap, self, self.credit, self.covered[0] + 8, h - self.covered[1] - (30 if self.app.layers.get("ruler", True) else 9), 8.5, (1, 1, 1, 0.92), (0, 0, 0, 0.45), 0)
        tool = getattr(self.app, "map_tool", None)
        if tool == "measure":
            self.app.draw_measure(snap, self, v, w, h)
        elif tool == "frame":
            self.app.draw_frame(snap, self, v, w, h)
        snap.pop()
        if self.draw_ms is not None:
            self.draw_ms.append((time.monotonic() - t0) * 1000)

    RULER_NEAR_M, RULER_NEAR_PX = 20, 28

    def draw_rulers(self, snap, v, w, h):
        """How far it is on the map: marks up the left side and along the bottom, counted from where we are when that is in sight,
        else from the lower left corner. They stand still: only when we are clearly somewhere else on the screen do they move."""
        app, left, below = self.app, self.covered[0], self.covered[1]
        per_px = self.m_per_px(v, v.lat)
        zero = float(left), float(h - below)
        here = app.shown[:2] if app.shown else app.me
        if here:
            x, y = v.to_px(*here)
            if self.rot:
                x, y = self.to_screen(x, y)
            if left <= x <= w and 0 <= y <= h - below:
                zero = x, y
        size, near = (w, h, left, below), max(self.RULER_NEAR_PX, self.RULER_NEAR_M / per_px)
        was = self.ruler_zero
        if was and was[0] == size and math.hypot(zero[0] - was[1][0], zero[1] - was[1][1]) <= min(near, 60):
            zero = was[1]
        else:
            self.ruler_zero = size, zero
        dark = app.map_dark() or app.state.get("base") == "satellite"
        far, n, unit, parts = units.ruler(per_px, app.state.get("base") == "marine")
        what = size, round(zero[0]), round(zero[1]), round(far / per_px), n, unit, dark
        if what != self.rulers[0]:
            own = Gtk.Snapshot()
            self.make_rulers(own, w, h - below, left, round(zero[0]), round(zero[1]), far / per_px, n, unit, parts, dark)
            self.rulers = what, own.to_node()
        if self.rulers[1]:
            snap.append_node(self.rulers[1])

    def make_rulers(self, snap, w, h, left, x0, y0, gap, n, unit, parts, dark):
        ink, halo = ((0.95, 0.97, 0.97, 1), (0.05, 0.08, 0.09, 0.85)) if dark else ((0.05, 0.08, 0.09, 1), (1, 1, 1, 0.9))

        def mark(x, y, wide, high):
            snap.append_color(rgba(halo), rect(x - 1, y - 1, wide + 2, high + 2))
            snap.append_color(rgba(ink), rect(x, y, wide, high))

        def label(text, x, y, align=0.5):
            for dx, dy in ((-1, -1), (1, -1), (-1, 1), (1, 1), (0, -1.4), (0, 1.4), (-1.4, 0), (1.4, 0)):
                words(snap, self, text, x + dx, y + dy, 11, halo, align=align)
            words(snap, self, text, x, y, 11, ink, align=align)
        step = gap / parts
        for along, zero, end in ((True, x0, w), (False, y0, h)):
            begin = left if along else 0
            for i in range(math.ceil((begin - zero) / step), math.floor((end - zero) / step) + 1):
                p, big = zero + i * step, i % parts == 0
                long = 9 if big else 5
                if p < begin + 12 if along else p > end - 12:          # the corner stays free
                    continue
                mark(*((p - 0.75, h - long, 1.5, long) if along else (left, p - 0.75, long, 1.5)))
                k = abs(i // parts) * n
                text = f"{k:,.6g} {unit}" if abs(i) == parts else f"{k:,.6g}"          # the unit once on either side of us is enough
                if big and along and begin + 40 < p < end - 24:
                    label(text, p, h - 17)
                elif big and not along and 9 < p < end - 30:
                    label(text, left + 13, p, 0)

    def place_overlay(self, snap, v, w, h):
        """Everything on top of the map: drawn again when it changed. While the map is being moved it moves along,
        and is drawn again a few times a second."""
        scale = self.get_native().get_surface().get_scale()
        what = w, h, scale
        old, now = self.over_pic, time.monotonic()
        k = off = turn = 0
        if old:
            k = 2 ** (v.zoom - old.view.zoom)
            x, y = v.to_px(old.view.lat, old.view.lon)
            off, turn = math.hypot(x - v.w / 2, y - v.h / 2), (self.rot - self.over_rot + 180) % 360 - 180
        if not old or old.what != what:
            wait = 0
        elif self.over_stale or off > OVER * 0.8 or abs(turn) > 5 or k != 1:
            wait = max(0.08, 4 * self.over_cost) - (now - self.over_at)
        elif self.over_old or off > 0.5 or turn:
            wait = max(3.0 if self.glide.on else 6.0 if self.app.saver else 0, CALM_S[self.app.on_battery], 4 * self.over_cost) - (now - self.over_at)
        else:
            wait = None
        if wait is not None and wait > 0:
            if not self.over_due or self.over_due[1] > now + wait + 0.03:
                if self.over_due:
                    GLib.source_remove(self.over_due[0])
                self.over_due = GLib.timeout_add(int(wait * 1000) + 1, self.overlay_due), now + wait
        elif wait is not None:
            size = math.ceil((w + 2 * OVER) * scale), math.ceil((h + 2 * OVER) * scale)
            if self.over is None or (self.over.get_width(), self.over.get_height()) != size:
                self.over = cairo.ImageSurface(cairo.FORMAT_ARGB32, *size)
            self.over.set_device_scale(scale, scale)
            cr = cairo.Context(self.over)
            cr.set_operator(cairo.OPERATOR_CLEAR)
            cr.paint()
            cr.set_operator(cairo.OPERATOR_OVER)
            self.over_stale = self.over_old = False
            d = math.ceil(math.hypot(w + 2 * OVER, h + 2 * OVER)) + 2
            wide = View(v.lat, v.lon, v.zoom, *((d, d) if self.rot else (w + 2 * OVER, h + 2 * OVER)))
            self.paint(cr, wide, w + 2 * OVER, h + 2 * OVER)
            # its picture may be a little larger than that: a whole number of the screen's own dots
            self.over_pic = old = Picture(self.over, View(v.lat, v.lon, v.zoom, size[0] / scale, size[1] / scale), what)
            self.over_rot, self.over_plane = self.rot, wide
            self.over_at = time.monotonic()
            self.over_cost = self.over_at - now
            k, turn = 1, 0
        x, y = v.to_px(old.view.lat, old.view.lon)
        if self.rot:
            x, y = self.to_screen(x, y)
        snap.save()
        snap.translate(point(x, y))
        if turn:
            snap.rotate(-turn)
        snap.append_texture(old.texture, rect(-(w / 2 + OVER) * k, -(h / 2 + OVER) * k, old.view.w * k, old.view.h * k))
        snap.restore()
        if self.glide.on and self.glide.at:
            self.place_tail(snap, v)
        self.place_mark(snap, v)

    def place_tail(self, snap, v):
        """The newest bit of the way behind us, up to the arrow: with every picture, while the rest of the line waits for the
        next drawing of what lies on top."""
        L = self.app.layers
        for kind, on in (("path", L.get("path")), ("rec", True)):
            t = self.tails.get(kind) if on else None
            if not t or not 0 < t[1] <= len(t[0]) or t[0][t[1] - 1] is None:
                continue
            pts = [(p[0], p[1]) for p in t[0][max(t[1] - 1, len(t[0]) - 60):]] + [self.glide.at]
            b = Gsk.PathBuilder.new()
            for i, p in enumerate(pts):
                x, y = v.to_px(*p)
                if self.rot:
                    x, y = self.to_screen(x, y)
                if i == 0:
                    if math.hypot(x - self.get_width() / 2, y - self.get_height() / 2) > 3000:
                        break                           # far away: another piece
                    b.move_to(x, y)
                else:
                    b.line_to(x, y)
            else:
                path = b.to_path()
                for stroke, colour in TAILS[kind]:
                    snap.append_stroke(path, stroke, colour)

    def place_mark(self, snap, v):
        """Where we are: an arrow while we move, otherwise a dot. (Lost or estimated positions: draw_overlays.)"""
        app = self.app
        if not app.me or app.gps_lost:
            return
        lat, lon, kind, *_ = app.shown or (*app.me, "gps")
        if kind == "estimated":
            return
        if self.glide.on and self.glide.at:
            lat, lon = self.glide.at
        x, y = v.to_px(lat, lon)
        if self.rot:
            x, y = self.to_screen(x, y)
        snap.save()
        snap.translate(point(x, y))
        if app.moving():
            snap.rotate(app.course - self.rot)
            for path, how, colour in ARROW:
                snap.append_stroke(path, how, colour) if how else snap.append_fill(path, Gsk.FillRule.WINDING, colour)
        else:
            for path, colour in DOT:
                snap.append_fill(path, Gsk.FillRule.WINDING, colour)
        snap.restore()

    def overlay_due(self):
        self.over_due = None
        self.over_at = 0.0
        self.queue_draw()
        return False

    def paint(self, cr, v, w, h):
        """All layers on top of the map and the weather."""
        self.ts_now = time.time()
        self.dark = self.app.map_dark()
        scale = cr.get_target().get_device_scale()[0]
        if scale != self.label_scale:
            self.labels.clear()
            self.label_scale = scale
        if self.rot:
            cr.translate(w / 2, h / 2)
            cr.rotate(-math.radians(self.rot))
            cr.translate(-v.w / 2, -v.h / 2)
        Lr = self.app.layers
        self.hits = []
        self.guessing = False       # is anything on the map moved on by its last course and speed?
        self.placed = []
        if Lr.get("heat"):
            self.draw_heat(cr, v)
        if Lr.get("grid", True):
            self.draw_grid(cr, v)
        if self.app.route:
            self.draw_route(cr, v)
        if Lr.get("psk") and self.app.psk_reports:
            self.draw_psk(cr, v)
        if Lr.get("paths"):
            self.draw_paths(cr, v)
        if Lr.get("spots"):
            self.draw_spots(cr, v)
        if Lr.get("tides"):
            self.draw_tides(cr, v)
        if Lr.get("pota"):
            self.draw_pota(cr, v)
        if Lr.get("ships"):
            self.draw_ships(cr, v)
        if Lr.get("aircraft"):
            self.draw_aircraft(cr, v)
        if Lr.get("muf"):
            self.draw_muf(cr, v)
        if Lr.get("aprs"):
            self.draw_aprs(cr, v)
        if Lr.get("mesh"):
            self.draw_mesh(cr, v)
        if Lr.get("sondes"):
            self.draw_sondes(cr, v)
        if Lr.get("sats"):
            self.draw_sats(cr, v)
        if self.weather.kind:
            self.draw_heard(cr, v)
            self.draw_reports(cr, v)
        if Lr.get("waypoints", True):
            self.draw_waypoints(cr, v)
        self.draw_found(cr, v)
        self.app.draw_areas(cr, v)
        if Lr.get("hazards", True):
            self.app.draw_hazards(cr, v)
        self.draw_nav(cr, v)
        self.draw_overlays(cr, v)

    def onscreen(self, v, x, y, m=30):
        return -m <= x <= v.w + m and -m <= y <= v.h + m

    def text(self, cr, x, y, s, rgb=(0.1, 0.1, 0.15), size=12, declutter=True):
        w, h = self.label(None, 0, 0, s, rgb, size)
        box = (x, y - h - 2, x + w + 4, y + 3)
        if declutter:
            if any(box[0] < b[2] and b[0] < box[2] and box[1] < b[3] and b[1] < box[3] for b in self.placed):
                return
            self.placed.append(box)
        if self.rot:   # keep labels upright on a rotated (course-up) map
            cr.save()
            cr.translate(x, y)
            cr.rotate(math.radians(self.rot))
            self.label(cr, 0, 0, s, rgb, size)
            cr.restore()
        else:
            self.label(cr, x, y, s, rgb, size)

    def label(self, cr, x, y, s, rgb, size, alpha=1, halo=0.88):
        """Write s with a white edge, on the dark map with a dark one. Labels are kept as small pictures: most are there again
        next time. Returns its width and height; without cr nothing is drawn."""
        key = s, rgb, size, alpha, halo, self.dark
        got = self.labels.get(key)
        if not got:
            if len(self.labels) > 3000:
                self.labels.clear()
            scale = self.label_scale
            c = cairo.Context(cairo.ImageSurface(cairo.FORMAT_A8, 1, 1))
            c.select_font_face(FONT, cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
            c.set_font_size(size)
            e = c.text_extents(s)
            surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, math.ceil((e.width + 6) * scale), math.ceil((e.height + 6) * scale))
            surf.set_device_scale(scale, scale)
            c = cairo.Context(surf)
            c.select_font_face(FONT, cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
            c.set_font_size(size)
            c.move_to(3 - e.x_bearing, 3 - e.y_bearing)
            c.text_path(s)
            c.set_source_rgba(*((0.04, 0.04, 0.05) if self.dark else (1, 1, 1)), halo)
            c.set_line_width(3)
            c.stroke_preserve()
            c.set_source_rgba(*(mapstyle.at_night(rgb) if self.dark else rgb), alpha)
            c.fill()
            got = self.labels[key] = surf, e.x_bearing - 3, e.y_bearing - 3, e.width, e.height
        surf, dx, dy, w, h = got
        if cr:
            k = self.label_scale
            x, y = x + dx, y + dy
            if not self.rot:                    # on whole dots of the screen, or it looks blurred
                x, y = round(x * k) / k, round(y * k) / k
            cr.set_source_surface(surf, x, y)
            cr.paint()
        return w, h

    def gc_line(self, cr, v, a, b, n=40):
        prev = None
        for lat, lon in gc_points(*a, *b, n):
            x, y = v.to_px(lat, lon)
            if prev is None or abs(x - prev[0]) > v.w / 2:
                cr.move_to(x, y)
            else:
                cr.line_to(x, y)
            prev = (x, y)
        cr.stroke()

    def draw_heat(self, cr, v):
        for g, snr in self.app.heat.items():
            b = from_grid(g)
            if not b:
                continue
            x0, y0 = v.to_px(b[2], b[1])
            x1, y1 = v.to_px(b[0], b[3])
            if x1 < 0 or y1 < 0 or x0 > v.w or y0 > v.h:
                continue
            cr.set_source_rgba(*snr_colour(snr), 0.38)
            cr.rectangle(x0, y0, x1 - x0, y1 - y0)
            cr.fill()

    def draw_route(self, cr, v):
        pts = self.app.route["shape"]
        for width, ink in ((9, (1, 1, 1, 0.9)), (6, (0.1, 0.35, 0.95, 0.9))):
            cr.set_line_width(width)
            cr.set_line_join(cairo.LINE_JOIN_ROUND)
            cr.set_line_cap(cairo.LINE_CAP_ROUND)
            cr.set_source_rgba(*ink)
            datalayers.line(cr, v, pts)
            cr.stroke()
        r = self.app.route
        if r.get("marine") or r.get("direct"):
            # numbered turn points; active leg in magenta like a chartplotter
            ai = r.get("leg_i") or 0
            L = r["legs"][ai] if ai < len(r["legs"]) else None
            if L:
                cr.set_source_rgba(0.85, 0.1, 0.75, 0.95)
                cr.set_line_width(5)
                cr.move_to(*v.to_px(*L["from"])); cr.line_to(*v.to_px(*L["to"])); cr.stroke()
            for i, p in enumerate(pts[1:-1], start=1):
                x, y = v.to_px(*p)
                cr.set_source_rgb(1, 1, 1)
                cr.arc(x, y, 7, 0, 2 * math.pi); cr.fill()
                cr.set_source_rgb(0.1, 0.35, 0.95)
                cr.set_line_width(2.5)
                cr.arc(x, y, 7, 0, 2 * math.pi); cr.stroke()
                if v.zoom >= 9:
                    self.text(cr, x + 9, y - 6, str(i), (0.1, 0.2, 0.6), 11, declutter=False)
        for rock, _m, _km in r.get("rocks", ())[:60] if v.zoom >= 10 else ():         # those it passes too close
            x, y = v.to_px(*rock["pts"][0])
            if self.onscreen(v, x, y):
                for width, ink in ((5, (0.1, 0.1, 0.1, 0.8)), (2.5, (1, 0.65, 0.1, 1))):
                    cr.set_line_width(width)
                    cr.set_source_rgba(*ink)
                    cr.new_sub_path()
                    cr.arc(x, y, 9, 0, 2 * math.pi)
                    cr.stroke()
        x, y = v.to_px(*pts[-1])
        cr.set_source_rgb(0.1, 0.35, 0.95)
        cr.arc(x, y, 10, 0, 2 * math.pi)
        cr.fill()
        cr.set_source_rgb(1, 1, 1)
        cr.arc(x, y, 4, 0, 2 * math.pi)
        cr.fill()

    def draw_paths(self, cr, v):
        if not self.app.me:
            return
        cr.set_line_width(1.6)
        for sp in self.app.stations:
            c = grid_centre(sp["grid"])
            if c:
                cr.set_source_rgba(*radio.BAND_COLOUR.get(sp["band"], (0.3, 0.3, 0.3)), 0.55)
                self.gc_line(cr, v, self.app.me, c)

    def dot(self, cr, x, y, rgb, r=6.5):
        cr.set_source_rgb(1, 1, 1)
        cr.arc(x, y, r + 1.5, 0, 2 * math.pi)
        cr.fill()
        cr.set_source_rgb(*rgb)
        cr.arc(x, y, r, 0, 2 * math.pi)
        cr.fill()

    def draw_spots(self, cr, v):
        for sp in self.app.stations:
            c = grid_centre(sp["grid"])
            if not c:
                continue
            x, y = v.to_px(*c)
            if not self.onscreen(v, x, y):
                continue
            self.hits.append((x, y, "spot", sp))
            self.dot(cr, x, y, snr_colour(sp["snr"]))
            self.text(cr, x + 10, y + 4, f"{sp['call']} {sp['snr']:+d}")

    def draw_psk(self, cr, v):
        target = self.app.psk_target
        reports = self.app.psk_reports
        cr.set_line_width(1.2)
        pts = {}
        for r in reports:
            a, b = grid_centre(r["tx_loc"][:6]), grid_centre(r["rx_loc"][:6])
            if not a or not b:
                continue
            band = radio.band_of(r["freq"])
            if len(reports) <= 600:
                cr.set_source_rgba(*radio.BAND_COLOUR.get(band, (0.4, 0.4, 0.4)), 0.35)
                self.gc_line(cr, v, a, b, 24)
            # the "other end" relative to the searched station gets the dot
            if target and r["tx"].upper() == target:
                key, pos, call = ("rx", r["rx"]), b, r["rx"]
            elif target and r["rx"].upper() == target:
                key, pos, call = ("tx", r["tx"]), a, r["tx"]
            else:
                key, pos, call = ("tx", r["tx"]), a, r["tx"]
            if key not in pts or (r["snr"] or -99) > (pts[key][2]["snr"] or -99):
                pts[key] = (pos, call, r)
        for (kind, _), (pos, call, r) in pts.items():
            x, y = v.to_px(*pos)
            if not self.onscreen(v, x, y):
                continue
            self.hits.append((x, y, "psk", r))
            self.dot(cr, x, y, snr_colour(r["snr"]), 5.5)
            if v.zoom >= 4 or len(pts) < 60:
                self.text(cr, x + 8, y + 4, f"{call} {r['snr']:+d}" if r["snr"] is not None else call, size=11)

    def draw_tides(self, cr, v):
        if v.zoom < 9:
            return
        south, west, north, east = v.bounds()
        for s in self.app.tides.stations:
            if not (south <= s["lat"] <= north and west <= s["lon"] <= east):
                continue
            x, y = v.to_px(s["lat"], s["lon"])
            self.hits.append((x, y, "tide", s))
            cr.set_source_rgb(1, 1, 1)
            cr.rectangle(x - 7, y - 7, 14, 14)
            cr.fill()
            cr.set_source_rgb(0.05, 0.35, 0.75)
            cr.rectangle(x - 6, y - 6, 12, 12)
            cr.fill()
            cr.set_source_rgb(1, 1, 1)
            cr.select_font_face(FONT, cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
            cr.set_font_size(11)
            cr.move_to(x - 3.5, y + 3.5)
            cr.show_text("T")
            if v.zoom >= 12:
                self.text(cr, x + 9, y + 4, s["name"], (0.05, 0.3, 0.65), 11)

    def draw_pota(self, cr, v):
        for s in self.app.pota.spots:
            x, y = v.to_px(s["latitude"], s["longitude"])
            if not self.onscreen(v, x, y):
                continue
            self.hits.append((x, y, "pota", s))
            cr.set_source_rgb(1, 1, 1)
            cr.move_to(x, y - 10); cr.line_to(x - 8, y + 6); cr.line_to(x + 8, y + 6); cr.close_path()
            cr.fill()
            cr.set_source_rgb(0.1, 0.55, 0.2)
            cr.move_to(x, y - 8); cr.line_to(x - 6, y + 4.5); cr.line_to(x + 6, y + 4.5); cr.close_path()
            cr.fill()
            self.text(cr, x + 9, y + 4, f"{s['activator']} {s.get('frequency', '')}", (0.05, 0.4, 0.1), 11)

    def arrow(self, cr, x, y, deg, size, rgb, kind="ship", hollow=False):
        cr.save()
        cr.translate(x, y)
        cr.rotate(math.radians(deg or 0))
        if kind == "ship":
            cr.move_to(0, -size); cr.line_to(size * 0.55, size * 0.7); cr.line_to(0, size * 0.35)
            cr.line_to(-size * 0.55, size * 0.7); cr.close_path()
        else:  # aircraft
            s = size
            cr.move_to(0, -s); cr.line_to(s * 0.15, -s * 0.3); cr.line_to(s, s * 0.1); cr.line_to(s, s * 0.3)
            cr.line_to(s * 0.15, 0); cr.line_to(s * 0.12, s * 0.6); cr.line_to(s * 0.4, s * 0.85)
            cr.line_to(s * 0.4, s); cr.line_to(0, s * 0.85); cr.line_to(-s * 0.4, s); cr.line_to(-s * 0.4, s * 0.85)
            cr.line_to(-s * 0.12, s * 0.6); cr.line_to(-s * 0.15, 0); cr.line_to(-s, s * 0.3)
            cr.line_to(-s, s * 0.1); cr.line_to(-s * 0.15, -s * 0.3); cr.close_path()
        cr.set_source_rgb(1, 1, 1)
        cr.set_line_width(1.5 if hollow else 3)
        (cr.fill_preserve if hollow else cr.stroke_preserve)()
        cr.set_source_rgb(*rgb)
        (cr.stroke if hollow else cr.fill)()
        cr.restore()

    def unheard(self, cr, v, x, y, o, state, course, size, rgb, kind, label, named):
        """Not heard for a while: only an outline. One that is estimated has a dashed line from where it was last heard."""
        if state == "guess":
            self.guessing = True
            hx, hy = v.to_px(o["lat"], o["lon"])
            cr.set_dash([5, 5])
            cr.set_line_width(1.5)
            cr.set_source_rgba(*rgb, 0.75)
            cr.move_to(hx, hy); cr.line_to(x, y); cr.stroke()
            cr.set_dash([])
            cr.arc(hx, hy, 2.5, 0, 2 * math.pi); cr.fill()
        if kind == "spot" or course is None:
            cr.arc(x, y, size * 0.6, 0, 2 * math.pi)
            cr.set_source_rgba(1, 1, 1, 0.8); cr.fill_preserve()
            cr.set_source_rgb(*rgb); cr.set_line_width(1.5); cr.stroke()
        else:
            self.arrow(cr, x, y, course, size, rgb, kind, hollow=True)
        if named:
            self.text(cr, x + 12, y + 4, label, (0.35, 0.35, 0.4), 11)

    SHIP_COL = {"Cargo": (0.2, 0.6, 0.2), "Tanker": (0.8, 0.1, 0.1), "Passenger": (0.1, 0.3, 0.9),
                "Fishing": (0.9, 0.5, 0.1), "Pleasure": (0.7, 0.2, 0.8), "Sailing": (0.7, 0.2, 0.8),
                "Tug": (0.2, 0.7, 0.8), "SAR": (1.0, 0.8, 0.0), "Law enforcement": (0.1, 0.1, 0.4)}

    def draw_ships(self, cr, v):
        with self.app.ships.lock:
            ships = list(self.app.ships.ships.values())
        now = time.time()
        for s in ships:
            if "lat" not in s:
                continue
            la, lo, state, age = lastheard.place("ship", s, now)
            x, y = v.to_px(la, lo)
            if not self.onscreen(v, x, y):
                continue
            self.hits.append((x, y, "ship", s))
            if state != "heard":
                self.unheard(cr, v, x, y, s, state, s.get("cog"), 10, self.SHIP_COL.get(s.get("type"), (0.45, 0.45, 0.5)), "ship",
                             (s.get("name") or str(s["id"])) + lastheard.tag(state, age), v.zoom >= 9)
                continue
            hd = s.get("hdg") if s.get("hdg") is not None else s.get("cog")
            moving = (s.get("sog") or 0) > 0.5
            col = self.SHIP_COL.get(s.get("type"), (0.45, 0.45, 0.5))
            if moving and self.app.state.get("base") == "marine" and s.get("cog") is not None:
                ex, ey = v.to_px(*destination(s["lat"], s["lon"], s["cog"], (s.get("sog") or 0) * 1.852 * 0.2))
                cr.set_source_rgba(*col, 0.8)
                cr.set_line_width(2)
                cr.move_to(x, y); cr.line_to(ex, ey); cr.stroke()
            if moving or hd is not None:
                self.arrow(cr, x, y, hd, 10, col, "ship")
            else:
                self.dot(cr, x, y, col, 5)
            if v.zoom >= 9:
                self.text(cr, x + 10, y + 4, s.get("name") or str(s["id"]), (0.1, 0.2, 0.4), 11)

    def draw_aircraft(self, cr, v):
        now = time.time()
        for a in list(self.app.aircraft.planes.values()):
            la, lo, state, age = lastheard.place("plane", a, now)
            x, y = v.to_px(la, lo)
            if not self.onscreen(v, x, y):
                continue
            self.hits.append((x, y, "plane", a))
            if state != "heard":
                self.unheard(cr, v, x, y, a, state, a.get("track"), 11, (0.3, 0.35, 0.45), "plane", a["call"] + lastheard.tag(state, age), v.zoom >= 7)
                continue
            alt = a.get("alt") or 0
            t = max(0, min(1, alt / 40000))
            col = (0.9 - 0.7 * t, 0.3 + 0.3 * (1 - abs(t - 0.5) * 2), 0.2 + 0.7 * t)
            if a.get("ground"):
                col = (0.4, 0.4, 0.4)
            self.arrow(cr, x, y, a.get("track"), 11, col, "plane")
            if v.zoom >= 6:
                fl = "GND" if a.get("ground") else f"FL{alt // 100:03d}" if alt >= 18000 else f"{alt} ft"
                self.text(cr, x + 12, y + 4, f"{a['call']} {fl}", (0.15, 0.15, 0.3), 11)

    def draw_muf(self, cr, v):
        cr.select_font_face(FONT, cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        cr.set_font_size(13)
        for m in self.app.prop.get("muf", []):
            x, y = v.to_px(m["lat"], m["lon"])
            if not self.onscreen(v, x, y, 40):
                continue
            lbl = f"MUF {m['mufd']:.0f}"
            ext = cr.text_extents(lbl)
            box = (x - ext.width / 2 - 4, y - 9, x + ext.width / 2 + 4, y + 9)
            if any(box[0] < b[2] and b[0] < box[2] and box[1] < b[3] and b[1] < box[3] for b in self.placed):
                continue
            self.placed.append(box)
            self.hits.append((x, y, "muf", m))
            cr.set_source_rgba(0.15, 0.1, 0.35, 0.85)
            cr.rectangle(*box[:2], box[2] - box[0], 18)
            cr.fill()
            cr.set_source_rgb(1, 1, 1)
            cr.move_to(x - ext.width / 2, y + 4)
            cr.show_text(lbl)

    def draw_grid(self, cr, v):
        s, w, n, e = v.bounds()
        levels = [(20.0, 10.0, 2), (2.0, 1.0, 4), (1 / 12, 1 / 24, 6), (1 / 120, 1 / 240, 8)]
        px_per_deg = v.size / 360
        visible = [Lv for Lv in levels if Lv[0] * px_per_deg >= 70] or [levels[0]]
        finest = visible[-1]
        for Lv in visible:
            dw, dh, chars = Lv
            major = Lv is not finest
            if (e - w) / dw > 400:
                continue
            cr.set_source_rgba(0.78, 0.12, 0.25, 0.65 if major else 0.3)
            cr.set_line_width(1.5 if major else 0.7)
            lon = math.floor((w + 180) / dw) * dw - 180
            while lon <= e:
                x, _ = v.to_px(0, lon)
                cr.move_to(round(x) + 0.5, 0); cr.line_to(round(x) + 0.5, v.h)
                lon += dw
            lat = math.floor((s + 90) / dh) * dh - 90
            while lat <= n:
                _, y = v.to_px(lat, 0)
                cr.move_to(0, round(y) + 0.5); cr.line_to(v.w, round(y) + 0.5)
                lat += dh
            cr.stroke()
        dw, dh, chars = finest
        cell_w = dw * px_per_deg
        idx = levels.index(finest)
        cr.select_font_face(FONT, cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        if idx > 0:  # big faint name of the enclosing square
            pw, ph, pch = levels[idx - 1]
            cr.set_font_size(max(26, min(80, pw * px_per_deg / 6)))
            lon = math.floor((w + 180) / pw) * pw - 180
            while lon <= e:
                lat = math.floor((s + 90) / ph) * ph - 90
                while lat <= n:
                    label = to_grid(lat + ph / 2, lon + pw / 2, pch)
                    cx, cy = v.to_px((max(lat, s) + min(lat + ph, n)) / 2, (max(lon, w) + min(lon + pw, e)) / 2)
                    ext = cr.text_extents(label)
                    cr.save()
                    cr.translate(cx, cy)
                    cr.rotate(math.radians(self.rot))
                    cr.move_to(-ext.width / 2, ext.height / 2)
                    cr.set_source_rgba(0.6, 0.05, 0.15, 0.35 if self.dark else 0.13)
                    cr.show_text(label)
                    cr.restore()
                    lat += ph
                lon += pw
        # small corner labels only when cells are big enough to read without clutter
        if cell_w < 110 or (e - w) / dw * (n - s) / dh > 400:
            return
        size = 11 if cell_w < 220 else 12
        lon = math.floor((w + 180) / dw) * dw - 180
        while lon <= e:
            lat = math.floor((s + 90) / dh) * dh - 90
            while lat <= n:
                x, y = v.to_px(lat + dh, lon)
                name = to_grid(lat + dh / 2, lon + dw / 2, chars)
                if self.rot:                    # upright, in the corner that is at the top left now
                    a = math.radians(self.rot)
                    corners = [v.to_px(lat + i * dh, lon + j * dw) for i in (0, 1) for j in (0, 1)]
                    x, y = min(corners, key=lambda p: (p[0] * math.cos(a) + p[1] * math.sin(a)) * 0.6 + p[1] * math.cos(a) - p[0] * math.sin(a))
                    cr.save()
                    cr.translate(x, y)
                    cr.rotate(a)
                    self.label(cr, 5, size + 8, name, (0.65, 0.05, 0.2), size, 0.6, 0.5)
                    cr.restore()
                else:
                    self.label(cr, x + 5, y + size + 4, name, (0.65, 0.05, 0.2), size, 0.6, 0.5)
                lat += dh
            lon += dw

    def draw_found(self, cr, v):
        """Pins for the results of a search, the best one on top."""
        for r in reversed(self.app.pins()):
            x, y = v.to_px(r["lat"], r["lon"])
            if self.onscreen(v, x, y):
                self.hits.append((x, y, "place", r))
                icons.sign(cr, r.get("icon") or "location_on", x, y, 14, (0.80, 0.30, 0.05))
                if v.zoom >= 9:
                    self.text(cr, x + 18, y + 5, r["title"][:32], (0.45, 0.16, 0.02), 13)

    def draw_aprs(self, cr, v):
        with self.app.aprs.lock:
            sts = list(self.app.aprs.stations.values())
        taken = set()
        now = time.time()
        for st in sts:
            la, lo, state, age = lastheard.place("aprs", st, now)
            x, y = v.to_px(la, lo)
            if not self.onscreen(v, x, y):
                continue
            if v.zoom < 9:                                      # thousands of stations: one sign for each spot is enough
                spot = (int(x / 9), int(y / 9))
                if spot in taken:
                    continue
                taken.add(spot)
            if len(st.get("track") or []) > 1 and v.zoom >= 8:
                cr.set_source_rgba(*st["col"], 0.5)
                cr.set_line_width(2)
                for i, (la, lo) in enumerate(st["track"]):
                    tx, ty = v.to_px(la, lo)
                    (cr.move_to if i == 0 else cr.line_to)(tx, ty)
                cr.stroke()
            if self.weather.kind and "wind_kmh" in (st.get("wx") or {}):
                continue                                    # draw_reports shows it with its wind
            self.hits.append((x, y, "aprs", st))
            if state == "guess" or age > 3600:              # fixed ones report every half hour: they aren't late before that
                self.unheard(cr, v, x, y, st, state, st.get("course"), 9, st["col"], "ship" if state == "guess" else "spot", st["call"] + lastheard.tag(state, age), v.zoom >= 8)
                continue
            if st.get("course") is not None and (st.get("speed") or 0) > 3:
                self.arrow(cr, x, y, st["course"], 9, st["col"], "ship")
            else:
                cr.set_source_rgb(1, 1, 1)
                cr.rectangle(x - 6.5, y - 6.5, 13, 13)
                cr.fill()
                cr.set_source_rgb(*st["col"])
                cr.rectangle(x - 5, y - 5, 10, 10)
                cr.fill()
            if v.zoom >= 7:
                lbl = st["call"]
                wxd = st.get("wx") or {}
                if "temp_c" in wxd:
                    lbl += f" {wxd['temp_c']:.0f}°C"
                self.text(cr, x + 9, y + 4, lbl, (0.35, 0.1, 0.45), 11)

    def draw_heard(self, cr, v):
        """Marine forecast areas heard on VHF, at the time shown: their outline and value. Dashed: not confirmed."""
        kind = self.weather.kind
        for a in self.app.vhf_on_map(kind, self.weather.shown_time()):
            val = a["value"]
            falls = kind in ("rain", "snow")
            gust = a["report"].get("gust") if kind == "gust" else None
            col = (0.25, 0.45, 0.75) if falls else wxlayer.colour(kind, val["to"] if kind == "waves" else (gust or val["to"]) * 1.852)
            for ring in a["rings"]:
                for i, p in enumerate(ring):
                    (cr.line_to if i else cr.move_to)(*v.to_px(*p))
                cr.close_path()
            for width, rgb in ((6, (1, 1, 1)), (3.2, col)):
                cr.set_source_rgba(*rgb, 0.9)
                cr.set_line_width(width)
                cr.set_dash([] if a["sure"] else [12, 8])
                cr.stroke_preserve()
            cr.new_path()
            cr.set_dash([])
            x, y = v.to_px(a["lat"], a["lon"])
            if not self.onscreen(v, x, y):
                continue
            self.hits.append((x, y, "vhf", a))
            if falls:
                self.text(cr, x + 6, y + 5, "Snow and rain" if val["snow"] and val["rain"] else "Snow" if val["snow"] else "Rain", (0.1, 0.1, 0.15), 14)
                continue
            if val.get("dir") is not None:
                self.arrow(cr, x, y, val["dir"] + 180, 17, col, "ship")
            lo = val["m"] if kind == "waves" else val["kn"]
            unit = "m" if kind == "waves" else "kn"
            label = (f"{lo:g}" if lo == val["to"] else f"{lo:g}–{val['to']:g}") + (f" ({gust})" if gust else "") + f" {unit}"
            self.text(cr, x + 18, y + 5, label, (0.1, 0.1, 0.15), 14)

    def draw_reports(self, cr, v):
        """Weather measured nearby and received by radio, on top of the forecast (which it may contradict)."""
        if self.weather.shown_time() - self.ts_now > 3600:
            return
        f, unit = (1 / 1.852, "kn") if self.app.in_knots() else (1, "km/h")
        for r in self.app.wx_reports:
            x, y = v.to_px(r["lat"], r["lon"])
            if not self.onscreen(v, x, y):
                continue
            self.hits.append((x, y, "report", r))
            col = wxlayer.colour("wind", r.get("wind", 0))
            if r.get("wind", 0) >= 1 and "dir" in r:
                self.arrow(cr, x, y, r["dir"] + 180, 15, col, "ship")
            else:
                self.dot(cr, x, y, col, 8)
            label = f"{r['wind'] * f:.0f}" + (f" ({r['gust'] * f:.0f})" if r.get("gust", 0) > r["wind"] else "") + f" {unit}" \
                if "wind" in r else f"{r['temp']:.0f} °C" if "temp" in r else r["name"]
            self.text(cr, x + 16, y + 5, label, (0.1, 0.1, 0.15), 13)

    def draw_mesh(self, cr, v):
        mesh = getattr(self.app, "mesh", None)
        if not mesh:
            return
        for n in mesh.positioned():
            x, y = v.to_px(n["lat"], n["lon"])
            if not self.onscreen(v, x, y):
                continue
            o = dict(n, kind="mesh")
            self.hits.append((x, y, "mesh", o))
            self.dot(cr, x, y, (1, 0.67, 0.25) if n.get("me") else (0.36, 0.62, 0.84) if n.get("net") == "meshcore" else (0.40, 0.73, 0.42), 6)
            if v.zoom >= 7:
                self.text(cr, x + 9, y + 4, n.get("short") or n.get("long") or n["id"], (0.1, 0.35, 0.15), 11)

    def draw_sondes(self, cr, v):
        for sd in list(getattr(self.app, "sondes", {}).values()):
            tr = sd.get("track") or []
            if len(tr) > 1:
                cr.set_source_rgba(0.85, 0.2, 0.6, 0.6)
                cr.set_line_width(2)
                for i, (la, lo) in enumerate(tr):
                    tx, ty = v.to_px(la, lo)
                    (cr.move_to if i == 0 else cr.line_to)(tx, ty)
                cr.stroke()
            x, y = v.to_px(sd["lat"], sd["lon"])
            if not self.onscreen(v, x, y):
                continue
            self.hits.append((x, y, "sonde", sd))
            self.dot(cr, x, y, (0.85, 0.2, 0.6), 6)
            self.text(cr, x + 9, y + 4, f"{sd['id']} {sd.get('alt', 0) / 1000:.1f} km", (0.5, 0.05, 0.3), 11)

    def draw_sats(self, cr, v):
        trk = getattr(self.app, "sattrack", None)
        if not trk or not trk.sats:
            return
        now = time.time()
        cache = getattr(self, "_sat_cache", None)
        if not cache or now - cache[0] > 20:
            items = []
            for s in trk.sats:
                sp = s.subpoint(now)
                if not sp:
                    continue
                track = [s.subpoint(now + dt) for dt in range(-600, 3001, 60)]
                items.append((s, sp, [t for t in track if t], s.footprint_km(now)))
            self._sat_cache = cache = (now, items)
        for s, sp, track, fp in cache[1]:
            col = (0.75, 0.3, 0.95)
            # ground track (split at the antimeridian)
            cr.set_source_rgba(*col, 0.45)
            cr.set_line_width(1.6)
            cr.set_dash([6, 5])
            prev = None
            for la, lo, _ in track:
                x, y = v.to_px(la, lo)
                if prev is None or abs(lo - prev) > 180:
                    cr.move_to(x, y)
                else:
                    cr.line_to(x, y)
                prev = lo
            cr.stroke()
            cr.set_dash([])
            # footprint
            if v.zoom <= 7:
                cr.set_source_rgba(*col, 0.10)
                for i in range(73):
                    la2, lo2 = destination(sp[0], sp[1], i * 5, fp)
                    x, y = v.to_px(la2, lo2)
                    (cr.move_to if i == 0 else cr.line_to)(x, y)
                cr.close_path()
                cr.fill_preserve()
                cr.set_source_rgba(*col, 0.35)
                cr.set_line_width(1)
                cr.stroke()
            x, y = v.to_px(sp[0], sp[1])
            if not self.onscreen(v, x, y):
                continue
            self.hits.append((x, y, "sat", {"name": s.name, "lat": sp[0], "lon": sp[1], "alt": sp[2], "sat": s}))
            self.dot(cr, x, y, col, 7)
            self.text(cr, x + 10, y + 4, s.name, (0.35, 0.1, 0.5), 11.5)

    def draw_waypoints(self, cr, v):
        for w in self.app.nav.waypoints:
            x, y = v.to_px(w["lat"], w["lon"])
            if not self.onscreen(v, x, y):
                continue
            self.hits.append((x, y, "wpt", w))
            mob = w.get("kind") == "mob"
            col = (0.9, 0.1, 0.1) if mob else (0.95, 0.6, 0.05)
            cr.set_source_rgb(1, 1, 1)
            cr.set_line_width(2)
            cr.move_to(x, y); cr.line_to(x, y - 22); cr.stroke()
            cr.set_source_rgb(0.15, 0.15, 0.15)
            cr.set_line_width(1.6)
            cr.move_to(x, y); cr.line_to(x, y - 22); cr.stroke()
            cr.move_to(x, y - 22); cr.line_to(x + 14, y - 17); cr.line_to(x, y - 12); cr.close_path()
            cr.set_source_rgb(*col)
            cr.fill_preserve()
            cr.set_source_rgb(1, 1, 1)
            cr.set_line_width(1.2)
            cr.stroke()
            if v.zoom >= 8:
                self.text(cr, x + 16, y - 12, w["name"], (0.45, 0.25, 0.0), 11)

    def draw_nav(self, cr, v):
        nav = self.app.nav
        self.app.draw_open_track(cr, v, self.hits)
        self.tails["rec"] = (nav.track, len(nav.track)) if nav.track and nav.recording and not nav.paused else None
        if nav.track:
            cr.set_source_rgba(0.85, 0.15, 0.55, 0.9)
            cr.set_line_width(4)
            cr.set_line_join(cairo.LINE_JOIN_ROUND)
            for piece in nav.track_pieces():
                datalayers.line(cr, v, piece)
            cr.stroke()
        if nav.anchor:
            a = nav.anchor
            x, y = v.to_px(a["lat"], a["lon"])
            r = a["radius_m"] / self.m_per_px(v, a["lat"])
            cr.arc(x, y, max(r, 6), 0, 2 * math.pi)
            alarm = nav.anchor_alarm
            cr.set_source_rgba(*((0.9, 0.1, 0.1) if alarm else (0.1, 0.5, 0.9)), 0.18)
            cr.fill_preserve()
            cr.set_source_rgba(*((0.9, 0.1, 0.1) if alarm else (0.1, 0.4, 0.85)), 0.9)
            cr.set_line_width(2.5)
            cr.set_dash([8, 5])
            cr.stroke()
            cr.set_dash([])
            icons.draw(cr, "anchor", x, y, 22, (0.05, 0.2, 0.5), halo=(1, 1, 1, 0.88))
        if nav.mob and self.app.me:
            x, y = v.to_px(nav.mob["lat"], nav.mob["lon"])
            mx, my = v.to_px(*self.app.me)
            cr.set_source_rgba(0.95, 0.1, 0.1, 0.9)
            cr.set_line_width(4)
            cr.move_to(mx, my); cr.line_to(x, y); cr.stroke()
            pulse = 14 + 6 * math.sin(self.ts_now * 4)
            cr.arc(x, y, pulse, 0, 2 * math.pi)
            cr.set_source_rgba(1, 0.1, 0.1, 0.35)
            cr.fill()
            self.dot(cr, x, y, (0.95, 0.05, 0.05), 8)
            self.text(cr, x + 14, y + 5, "MAN OVERBOARD", (0.8, 0.0, 0.0), 14, declutter=False)

    NICE_NM = (0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10, 20, 50)
    NICE_KM = (0.1, 0.2, 0.5, 1, 2, 5, 10, 20, 50, 100)

    def m_per_px(self, v, lat):
        return 40075016.7 * math.cos(math.radians(lat)) / v.size

    def draw_trail(self, cr, v):
        app = self.app
        tr = app.trail
        if tr:
            pts = tr.pts
            done_i = (getattr(tr, "last", None) or {}).get("idx", 0)
        elif app.sel_kind == "gpx" and app.sel_obj:
            pts = [(p[0], p[1]) for p in app.sel_obj["pts"]]
            done_i = 0
        else:
            return
        cr.set_line_join(cairo.LINE_JOIN_ROUND)
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        for seg, ink, width in ((pts[:done_i + 1], (0.55, 0.35, 0.75, 0.45), 5),
                                 (pts[done_i:], (0.55, 0.15, 0.85, 0.95), 6)):
            if len(seg) < 2:
                continue
            cr.set_source_rgba(1, 1, 1, 0.9)
            cr.set_line_width(width + 3)
            datalayers.line(cr, v, seg)
            cr.stroke_preserve()
            cr.set_source_rgba(*ink)
            cr.set_line_width(width)
            cr.stroke()
        self.dot(cr, *v.to_px(*pts[0]), (0.1, 0.65, 0.3), 7)
        self.dot(cr, *v.to_px(*pts[-1]), (0.85, 0.15, 0.15), 7)

    def draw_tools(self, cr, v):
        app = self.app
        self.draw_trail(cr, v)
        app.draw_los_map(cr, v)
        marine_ = app.state.get("base") == "marine"
        unit, ukm, nice = ("nmi", 1.852, self.NICE_NM) if marine_ else ("km", 1.0, self.NICE_KM)
        # range rings around own position
        if app.me and app.layers.get("rings"):
            x, y = v.to_px(*app.me)
            mpp = self.m_per_px(v, app.me[0])
            step = next((r for r in nice if r * ukm * 1000 / mpp >= 90), nice[-1])
            cr.set_line_width(1.6)
            for k in (1, 2, 3):
                rad = k * step * ukm * 1000 / mpp
                cr.set_source_rgba(0.85, 0.1, 0.6, 0.85)
                cr.set_dash([6, 5])
                cr.arc(x, y, rad, 0, 2 * math.pi)
                cr.stroke()
                cr.set_dash([])
                self.text(cr, x + 4, y - rad - 3, f"{k * step:g} {unit}", (0.6, 0.05, 0.45), 11, declutter=False)
        # route being planned (tap points)
        if app.map_tool == "plan" and app.plan_pts:
            pts = ([app.me] if app.me else []) + app.plan_pts
            cr.set_source_rgba(0.85, 0.1, 0.75, 0.95)
            cr.set_line_width(4)
            cr.set_dash([12, 6])
            for i, p in enumerate(pts):
                (cr.move_to if i == 0 else cr.line_to)(*v.to_px(*p))
            cr.stroke()
            cr.set_dash([])
            for i, p in enumerate(app.plan_pts, start=1):
                x, y = v.to_px(*p)
                cr.set_source_rgb(1, 1, 1)
                cr.arc(x, y, 9, 0, 2 * math.pi); cr.fill()
                cr.set_source_rgb(0.85, 0.1, 0.75)
                cr.set_line_width(3)
                cr.arc(x, y, 9, 0, 2 * math.pi); cr.stroke()
                self.text(cr, x + 11, y - 7, str(i), (0.55, 0.0, 0.5), 13, declutter=False)

    def draw_overlays(self, cr, v):
        app = self.app
        self.draw_tools(cr, v)
        card = app.info_rev.get_reveal_child()      # what is selected is marked for as long as its card is open
        if app.highlight and card:
            s, w, n, e = app.highlight
            x0, y0 = v.to_px(n, w)
            x1, y1 = v.to_px(s, e)
            cr.rectangle(x0, y0, x1 - x0, y1 - y0)          # only a line around it: what lies in the square stays as clear as before
            cr.set_source_rgba(1.0, 0.55, 0.1, 0.9)
            cr.set_line_width(1.6)
            cr.stroke()
        if app.selected and (card or app.route):
            x, y = v.to_px(*app.selected)
            if app.me and not app.route:
                cr.set_source_rgba(1.0, 0.45, 0.0, 0.9)
                cr.set_line_width(3)
                self.gc_line(cr, v, app.me, app.selected, 64)
            if app.sel_kind == "chart":         # a ring around the sign: a dot would cover what was asked about
                for wide, rgb in ((5, (1, 1, 1)), (2.6, (0.85, 0.1, 0.1))):
                    cr.set_source_rgb(*rgb)
                    cr.set_line_width(wide)
                    cr.arc(x, y, 20, 0, 2 * math.pi)
                    cr.stroke()
            else:
                cr.set_source_rgb(0.85, 0.1, 0.1)
                cr.arc(x, y, 9, 0, 2 * math.pi)
                cr.fill()
                cr.set_source_rgb(1, 1, 1)
                cr.arc(x, y, 3.5, 0, 2 * math.pi)
                cr.fill()
        if app.me and app.state.get("base") == "marine" and app.speed and app.speed > 0.25 \
                and app.course is not None:
            # course-over-ground predictor: where we'll be in 6 and 12 minutes
            kmh = app.speed * 3.6
            x0, y0 = v.to_px(*app.me)
            p12 = destination(*app.me, app.course, kmh * 0.2)
            x1, y1 = v.to_px(*p12)
            cr.set_source_rgba(0.05, 0.05, 0.1, 0.85)
            cr.set_line_width(2.5)
            cr.move_to(x0, y0); cr.line_to(x1, y1); cr.stroke()
            for frac in (0.5, 1.0):
                px_, py_ = x0 + (x1 - x0) * frac, y0 + (y1 - y0) * frac
                cr.arc(px_, py_, 3.5, 0, 2 * math.pi); cr.fill()
        if app.me:
            lat, lon, kind, err, course = app.shown or (*app.me, "gps", None, None)
            x, y = v.to_px(lat, lon)
            if kind == "estimated":
                self.draw_estimate(cr, v, x, y, lat, err, course)
            elif app.gps_lost:            # grey cross: this is only where we were
                cr.set_source_rgb(0.45, 0.45, 0.45)
                cr.arc(x, y, 9, 0, 2 * math.pi)
                cr.fill()
                self.text(cr, x + 14, y + 5, "last GPS position", (0.7, 0.0, 0.0), 13, declutter=False)

    def draw_estimate(self, cr, v, x, y, lat, err, course):
        """The GPS is silent, in a tunnel for example: a hollow arrow with the area we should be in."""
        cr.new_path()
        cr.arc(x, y, max(16, err / self.m_per_px(v, lat)), 0, 2 * math.pi)
        cr.set_source_rgba(0.1, 0.4, 1.0, 0.10)
        cr.fill_preserve()
        cr.set_source_rgba(0.1, 0.4, 1.0, 0.7)
        cr.set_line_width(2)
        cr.set_dash([7, 5])
        cr.stroke()
        cr.set_dash([])
        cr.save()
        cr.translate(x, y)
        cr.rotate(math.radians(course))
        cr.move_to(0, -22); cr.line_to(9, 4); cr.line_to(0, -2); cr.line_to(-9, 4); cr.close_path()
        cr.set_source_rgb(1, 1, 1)
        cr.fill_preserve()
        cr.set_source_rgb(0.1, 0.4, 1.0)
        cr.set_line_width(2.5)
        cr.stroke()
        cr.restore()
        self.text(cr, x + 16, y + 5, f"estimated, ±{err:.0f} m", (0.05, 0.25, 0.7), 13, declutter=False)

    # ---------------- input
    def on_drag_begin(self, g, x, y):
        self.drag_origin = (self.lat, self.lon)
        self.dragged = False

    def on_drag_update(self, g, dx, dy):
        if abs(dx) + abs(dy) > 8:
            self.dragged = True
            self.app.follow_btn.set_active(False)
        if self.pinching or not self.dragged or self.drag_origin is None:
            return
        v = View(*self.drag_origin, self.zoom, *self.vsize())
        dx, dy = self.delta_to_view(dx, dy)
        self.lat, self.lon = v.to_ll(v.w / 2 - dx, v.h / 2 - dy)
        self.request_render(moved=True)

    def on_drag_end(self, g, dx, dy):
        if self.dragged:
            self.request_render(moved=True)

    def on_pinch_begin(self, g, seq):
        self.pinch_zoom = self.zoom
        self.pinching = True
        self.dragged = True
        self.app.follow = False

    def on_pinch_end(self, g, *a):
        self.pinching = False
        self.drag_origin = None   # don't jump back to the pre-pinch pan
        self.request_render(moved=True)

    def on_pinch(self, g, scale):
        ok, x, y = g.get_bounding_box_center()
        self.zoom_at(self.pinch_zoom + math.log2(max(scale, 0.01)) - self.zoom, x if ok else None, y if ok else None)

    def on_scroll(self, c, dx, dy):
        ev = c.get_current_event()
        x = y = None
        if ev:
            ok, x, y = ev.get_position()
            if not ok:
                x = y = None
        self.zoom_at(-0.5 * dy, x, y)
        return True

    def on_click(self, g, n, x, y):
        if self.dragged:
            self.dragged = False
            return
        sx, sy = x, y
        x, y = self.to_view(x, y)
        if getattr(self.app, "map_tool", None):   # route planning / bearing tool takes the tap
            self.app.on_map_tool_tap(*self.view().to_ll(x, y))
            return
        if n == 2:
            self.zoom_at(1.0, sx, sy)
            return
        best = None
        mx = my = 0                             # they were noted when what lies on top was last drawn
        if self.over_pic:
            old = self.over_pic.view
            cx, cy = self.view().to_px(old.lat, old.lon)
            mx, my = cx - self.over_plane.w / 2, cy - self.over_plane.h / 2
        for hx, hy, kind, obj in self.hits:
            d = math.hypot(hx + mx - x, hy + my - y)
            if d < 26 and (best is None or d < best[0]):
                best = (d, kind, obj)
        app = self.app
        open_card = app.info_rev.get_reveal_child()
        if best:
            if open_card and best[2] is app.sel_obj:        # the same thing again: put it away
                app.close_card()
            else:
                app.select_object(best[1], best[2])
        elif app.guiding:                                   # a stray touch on the way changes nothing
            if open_card:
                app.close_card()
        elif open_card and app.selected and not app.route_shown and math.dist((x, y), self.view().to_px(*app.selected)) < 26:
            app.close_card()                                # the marked place again
        else:
            where = self.view().to_ll(x, y)
            self.app.select(*where)
            self.app.look_up(*where)
