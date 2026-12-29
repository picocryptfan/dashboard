"""How much of the map's edge is missing while it moves (test copy of the dashboard, nothing saved).
usage: motion_map.py [BASE] [MARGIN]"""
import os
import sys
import tempfile
import time

os.environ["TD_TOUR"] = tempfile.mkdtemp(); os.environ["TD_PAGE"] = "map"
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import gi
gi.require_version("Gtk", "4.0")
from gi.repository import GLib
import tour
tour.start = lambda app: None
import gridsquare, mapview
if len(sys.argv) > 2:
    mapview.MARGIN = int(sys.argv[2])
BASE = sys.argv[1] if len(sys.argv) > 1 else "street"
renders = [0]
app = gridsquare.Dashboard()
PHASES = [("driving 100 km/h", 14, -6, -6, 12), ("slow drag", 14, 150, 150, 6), ("fast swipe", 14, 700, 400, 3)]
def go():
    m = app.map
    app.state["base"] = BASE
    orig = m.renderer.render
    def render(v, c):
        renders[0] += 1
        return orig(v, c)
    m.renderer.render = render
    todo = list(PHASES)
    def nxt():
        if not todo:
            app.quit(); return False
        name, z, vx, vy, secs = todo.pop(0)
        m.set_center(43.70, -79.65, z)
        def begin():
            st = {"t": time.monotonic(), "end": time.monotonic() + secs, "gap": [], "soft": [], "n": renders[0], "cpu": time.process_time()}
            def tick():
                now = time.monotonic(); dt = now - st["t"]; st["t"] = now
                v = m.view()
                m.set_center(*v.to_ll(v.w / 2 + vx * dt, v.h / 2 + vy * dt))
                v = m.view()
                def missing(sv):
                    x0, y0 = v.to_px(*sv.to_ll(0, 0)); s = 2 ** (v.zoom - sv.zoom)
                    return max(0, x0, y0, v.w - x0 - sv.w * s, v.h - y0 - sv.h * s)
                st["soft"].append(missing(m.picture.view))
                st["gap"].append(min(st["soft"][-1], missing(m.under.view) if m.under else 1e9))
                if now < st["end"]:
                    return True
                g = st["gap"]
                print(f"margin {mapview.MARGIN:3} {BASE:7} {name:17} frames with a gap {sum(x > 0.5 for x in g) * 100 // len(g):3}%  "
                      f"widest {max(g):4.0f} px  softer map {sum(x > 0.5 for x in st['soft']) * 100 // len(g):3}%  redraws {renders[0] - st['n']:3}  cpu {time.process_time() - st['cpu']:.1f} s", flush=True)
                GLib.timeout_add(300, nxt); return False
            GLib.timeout_add(33, tick); return False
        GLib.timeout_add(5000, begin); return False
    nxt(); return False
GLib.timeout_add_seconds(5, go)
app.run([])
