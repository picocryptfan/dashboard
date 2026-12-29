"""A made-up finger goes through every page of a test copy: lists must follow it, sliders must go where it goes, the map must move under it, and no
row or key may be touched by scrolling. Only on the invisible screen: tests/offscreen.sh python3 tests/test_finger.py [page,page]"""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
os.environ["TD_TOUR"] = tempfile.mkdtemp()
os.environ["TD_PAGE"] = "map"
os.environ.setdefault("TD_LAYOUT", "chart")
sys.path[:0] = [os.path.join(HERE, ".."), HERE]
import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Graphene", "1.0")
gi.require_version("Adw", "1")
from gi.repository import GLib, Graphene, Gtk
import tour
tour.start = lambda app: None
import gridsquare
from finger import Finger, NotHere

ONLY = sys.argv[1].split(",") if len(sys.argv) > 1 else None
LEAVE = {"tx"}                      # nothing there is touched, not even a slider
app = gridsquare.program()
bad, done = [], {"lists": 0, "sliders": 0, "maps": 0}


def everything(w):
    yield w
    c = w.get_first_child()
    while c:
        if c.get_mapped():
            yield from everything(c)
        c = c.get_next_sibling()


def middle(w, fx=0.5, fy=0.5):
    """A place in w, in the window's own measure; None if something else lies on top of it or it is out of sight."""
    ok, p = w.compute_point(app.win, Graphene.Point().init(w.get_width() * fx, w.get_height() * fy))
    if not ok or not (0 < p.x < app.win.get_width() and 0 < p.y < app.win.get_height()):
        return None
    hit = app.win.pick(p.x, p.y, Gtk.PickFlags.DEFAULT)
    return (p.x, p.y) if hit and (hit == w or hit.is_ancestor(w)) else None


def keeps_it(p):
    """A text field, a slider or a waterfall has its own use for a finger that moves."""
    w = app.win.pick(*p, Gtk.PickFlags.DEFAULT)
    while w:
        if isinstance(w, (Gtk.Editable, Gtk.TextView, Gtk.Range, Gtk.DrawingArea)):
            return True
        w = w.get_parent()
    return False


def rows(area):
    return [w for w in everything(area) if isinstance(w, (Gtk.Button, Gtk.ListBoxRow))]


def drag(finger, a, b, steps=12, ms=16, hold=0):
    """From a to b like a finger: a generator that waits between its steps."""
    finger.down(*a)
    yield 40
    for i in range(1, steps + 1):
        finger.move(a[0] + (b[0] - a[0]) * i / steps, a[1] + (b[1] - a[1]) * i / steps)
        yield ms
    yield hold
    finger.up()


def look(name, finger):
    print("page", name, flush=True)
    page = app.stack.get_visible_child()
    touched = []
    for s in [w for w in everything(page) if isinstance(w, Gtk.ScrolledWindow)]:
        for adj, across in ((s.get_vadjustment(), False), (s.get_hadjustment(), True)):
            more = adj.get_upper() - adj.get_page_size()
            at = next((p for y in (0.6, 0.75, 0.45, 0.85) for x in (0.4, 0.7, 0.15) if (p := middle(s, x, y)) and not keeps_it(p)), None)
            if more < 12 or not at:
                continue
            if adj.get_page_size() < 90:
                bad.append(f"{name}: {adj.get_upper():.0f} are to be read through a slit of {adj.get_page_size():.0f}")
                continue
            ids = [(w, w.connect("clicked" if isinstance(w, Gtk.Button) else "activate", lambda w: touched.append(w))) for w in rows(s)]
            adj.set_value(0)
            yield 150
            far = min(180, (s.get_width() if across else s.get_height()) * 0.5)
            for _again in range(2):             # once more: a page that has just been filled anew went back to its top by itself
                yield from drag(finger, at, (at[0] - far * across, at[1] - far * (not across)))
                yield 700
                went = adj.get_value() - adj.get_lower()
                if went >= min(more, far * 0.5):
                    break
            done["lists"] += 1
            if went < min(more, far * 0.5):
                bad.append(f"{name}: a list of {adj.get_upper():.0f} in {adj.get_page_size():.0f} went only {went:.0f} for a finger's {far:.0f}")
            if touched:
                bad.append(f"{name}: scrolling pressed {len(touched)} thing(s)")
            for w, i in ids:
                w.disconnect(i)
            adj.set_value(0)
            yield 150
    for s in [w for w in everything(page) if isinstance(w, Gtk.Scale) and w.get_sensitive() and w.is_sensitive()]:
        a = s.get_adjustment()
        low, high = a.get_lower(), a.get_upper() - a.get_page_size()
        if high <= low:
            continue
        a.set_value(low + (high - low) * 0.25)
        yield 200
        was = a.get_value()
        box = s.get_range_rect()
        begin, _end = s.get_slider_range()
        ok, p = s.compute_point(app.win, Graphene.Point().init(begin + 6, box.y + box.height / 2))
        if not ok or not middle(s):
            continue
        yield from drag(finger, (p.x, p.y), (p.x + box.width * 0.4, p.y + 5))
        yield 250
        moved = (a.get_value() - was) / (high - low)
        done["sliders"] += 1
        if not 0.25 < moved < 0.55:
            bad.append(f"{name}: a slider went {moved * 100:.0f} % of its way for a finger's 40 % ({s.get_width()} wide)")
        a.set_value(was)
    if name == "map":
        v = app.map.view()
        w, h = v.w, v.h
        ok, p = app.map.compute_point(app.win, Graphene.Point().init(w * 0.6, h * 0.6))
        for _again in range(2):                 # once more: while the first map is being drawn, a touch can get lost
            yield from drag(finger, (p.x, p.y), (p.x - 200, p.y - 100), hold=200)
            yield 900
            n = app.map.view()
            x, y = n.to_px(v.lat, v.lon)
            if abs(x - w / 2) > 1:
                break
        done["maps"] += 1
        if not (-260 < x - w / 2 < -150 and -140 < y - h / 2 < -60):
            bad.append(f"map: it went {x - w / 2:.0f}, {y - h / 2:.0f} for a finger's -200, -100")


def story():
    finger = Finger()
    left = set(ONLY or ()) - {n for _s, n in tour.pages(app)}
    if left:
        bad.append(f"no such page: {', '.join(sorted(left))}")
    for _section, name in tour.pages(app):
        if name in LEAVE or ONLY and name not in ONLY:
            continue
        app.go_page(name)
        yield 900
        calm = []                       # and until it has nothing more to do: a busy screen misses the first touch
        GLib.idle_add(lambda: calm.append(1) and False, priority=GLib.PRIORITY_LOW)
        for _ in range(20):
            if calm:
                break
            yield 200
        was = dict(done)
        yield from look(name, finger)
        print("  ", ", ".join(f"{done[k] - was[k]} {k}" for k in done if done[k] > was[k]) or "nothing that moves", flush=True)
    print(f"{done['lists']} lists, {done['sliders']} sliders, {done['maps']} map")
    print("\n".join(bad) or "finger tests: all passed", flush=True)
    os._exit(1 if bad else 0)


def run(steps):
    try:
        GLib.timeout_add(int(next(steps)), lambda: run(steps) and False)
    except NotHere as e:
        print(f"not tried: {e}")
        os._exit(0)
    except Exception:
        import traceback
        traceback.print_exc()
        os._exit(2)


GLib.timeout_add_seconds(5, lambda: run(story()) and False)
app.run([])
