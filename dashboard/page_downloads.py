"""Downloads page: which map packs are saved for each region, what's missing, and the running downloads."""
import os
import re
import sqlite3
import subprocess
import threading
import time

from gi.repository import GLib, Gtk

import mapareas
import regions
import store
from geo import tile_center, tile_x, tile_y
from ui import L, IconLabel, button, card, hbox, page_grid, scrolled, steady, vbox

HOME = os.path.expanduser("~")
OSM = f"{HOME}/Maps.OSM"
DEM = f"{HOME}/Maps/terrain/terrarium"
CHS = f"{HOME}/.cache/gridsquare/tiles/chs"
TOPO = f"{HOME}/Charts/Topo-NRCan"
CACHE = f"{HOME}/.cache/gridsquare"
PLAN = f"{CACHE}/download-plan.json"




def chosen_regions():
    """The provinces whose maps are looked at: those that were chosen. Before that, none."""
    d = mapareas.chosen()
    out = mapareas.own("LOOK")        # (name, (S, W, N, E), OSM package id, chart zoom used for the completeness check)
    done = {pkg for *_, pkg, _ in out}
    for name in sorted({*d.get("topo", []), *d.get("charts", [])}):
        pkg = name.lower().replace(" ", "-")
        if name in regions.CANADA and pkg not in done:
            out.append((name, regions.CANADA[name][1], pkg, 11))
    return out


JOBS = [("Topo map sheets", "topo-sheets.service", f"{CACHE}/topo-sheets.status"),
        ("Topo overview and newer edition", "topo-fetch.service", f"{CACHE}/topo-fetch.status"),
        ("Elevation (terrain)", "dem-fetch.service", f"{CACHE}/dem-fetch.status"),
        ("Marine charts", "chart-fetch.service", f"{CACHE}/chart-fetch.status"),
        ("Businesses and addresses", "library-update@places.service", f"{CACHE}/library-places.status"),
        ("Signal library (pictures and recordings)", "library-update@signals.service", f"{CACHE}/library-signals.status")]
if not os.path.exists(f"{os.path.dirname(os.path.abspath(__file__))}/topo_fetch.py"):
    del JOBS[1]                 # it is only for one region


def du(path):
    try:
        out = subprocess.run(["du", "-sb", path], capture_output=True, text=True, timeout=60).stdout
        return int(out.split()[0])
    except Exception:
        return 0


def gb(n):
    return f"{n / 1e9:.1f} GB" if n >= 1e8 else f"{n / 1e6:.0f} MB"


def tile_fraction(root, z, box):
    """How many of the tiles at zoom z inside box are on disk, and how many there are."""
    s, w, n, e = box
    return saved(root, ((z, x, y) for x in range(tile_x(w, z), tile_x(e, z) + 1)
                        for y in range(tile_y(n, z), tile_y(s, z) + 1)))


def saved(root, keys):
    """How many of these tiles (z, x, y) are on disk, and how many there are."""
    have = need = 0
    folders = {}
    for z, x, y in keys:
        if (z, x) not in folders:
            try:
                folders[z, x] = set(os.listdir(f"{root}/{z}/{x}"))
            except OSError:
                folders[z, x] = ()
        need += 1
        have += f"{y}.png" in folders[z, x]
    return have, need


def osm_state(pkg):
    """Share of a region's street map that is saved, or None if we can't tell."""
    d = store.read_json(f"{OSM}/countries_requested.json")
    if d is None:
        return None
    p = d.get(f"north-america/canada/{pkg}")
    if not p:
        return 0.0
    secs = p.get("mapboxgl_country", {}).get("packages", [])
    have = sum(os.path.exists(f"{OSM}/mapboxgl/packages/tiles-section-{s}.sqlite") for s in secs)
    return have / len(secs) if secs else 1.0


def topo_fraction(box):
    """Share of the region's topo sheets that are saved."""
    s, w, n, e = box
    try:
        db = sqlite3.connect(f"file:{TOPO}/sheets-50k.mbtiles?mode=ro", uri=True, timeout=5)
        try:
            need, have = db.execute(
                "SELECT COUNT(*), COUNT(sheets.done) FROM plan LEFT JOIN sheets USING (name) "
                "WHERE (w + e) / 2 BETWEEN ? AND ? AND (s + n) / 2 BETWEEN ? AND ?", (w, e, s, n)).fetchone()
        finally:
            db.close()
    except sqlite3.Error:           # not started yet
        return 0.0
    return have / need if need else 0.0


def on_the_coast(key):
    """Is this chart tile in one of the areas where the downloader gets all of the sea? (Most lakes have no charts.)"""
    z, x, y = key
    lat, lon = tile_center(z, x, y)
    return any(zm and s <= lat <= n and w <= lon <= e for _, (s, w, n, e), zm, _ in mapareas.own("CHARTS"))


def chart_plan():
    """Chart tiles the downloader needs per region (water/coast only); cached, it takes a few seconds."""
    d, want = store.read_json(PLAN, {}), chosen_regions()
    if d.get("v") == 4 and {r[0] for r in want} <= set(d["regions"]):
        return d["regions"]
    import chart_fetch
    out = {}
    for name, box, _, cz in want:
        out[name] = [k for k in chart_fetch.plan_area(*box, chart_fetch.ZMIN, cz) if on_the_coast(k)]
    store.write_json(PLAN, {"v": 4, "regions": out})
    return out


def scan():
    plan = chart_plan()
    rows = []
    for name, box, pkg, cz in chosen_regions():
        st = osm_state(pkg)
        dh, dn = tile_fraction(DEM, 12, box)
        ch, cn = saved(CHS, plan.get(name, ()))
        rows.append({"name": name, "street": st,
                     "topo": topo_fraction(box), "dem": dh / dn if dn else 0,
                     "charts": ch / cn if cn else None, "chart_tiles": (ch, cn)})
    sizes = {"Street maps, search, routing": du(OSM), "Topo maps": du(TOPO), "Elevation": du(DEM),
             "Marine charts": du(CHS), "Satellite": du(f"{HOME}/Maps/satellite"), "Businesses": du(f"{HOME}/Maps/places"), "Addresses": du(f"{HOME}/Maps/addresses"), "Sea depths": du(f"{HOME}/Maps/depths"), "Other regions": du(f"{HOME}/Charts/Packs"), "Signals": du(f"{HOME}/Maps/signals"), "Offline docs": du(f"{HOME}/Kiwix")}
    return rows, sizes


class DownloadsPage:
    def build_downloads_page(self):
        g = page_grid()
        self.dl_grid = Gtk.Grid(column_spacing=18, row_spacing=10)
        self.dl_jobs = vbox(spacing=10)
        self.dl_rows = {}                # service -> its labels, bar and button
        for title, unit, _ in JOBS:
            state, msg = L("", "row-sub", wrap=False), L("", "row-sub")
            bar = Gtk.ProgressBar(hexpand=True, valign=Gtk.Align.CENTER)
            btn = button("Start", lambda u=unit: self.dl_toggle(u), "pill")
            self.dl_rows[unit] = {"state": state, "msg": msg, "bar": bar, "btn": btn, "active": False}
            self.dl_jobs.append(vbox(hbox(L(title, "row-title", hexpand=True), state, btn, spacing=10), bar, msg,
                                     spacing=4))
        self.dl_auto = L("", "row-sub")
        on = Gtk.Switch(active=mapareas.auto(self.state) != "off", valign=Gtk.Align.CENTER)
        on.connect("notify::active", self.on_auto_maps)
        self.dl_jobs.append(hbox(vbox(L("Maps for where I am", "row-title"), self.dl_auto, spacing=2, hexpand=True), on,
                                 spacing=10))
        self.dl_sat = L("", "row-sub")
        self.dl_jobs.append(hbox(vbox(L("Satellite areas", "row-title"), self.dl_sat, spacing=2, hexpand=True),
                                 button("Open", self.dl_open_satellite, "pill"), spacing=10))
        self.dl_sizes = L("", "row-sub", markup=True)
        self.dl_note = L("Checking what's saved…", "row-sub")
        g.attach(card("Running downloads", self.dl_jobs, icon="download"), 0, 0, 2, 1)
        g.attach(card("Saved for offline use, by region", self.dl_grid, self.dl_note,
                      L("Street = OSM Scout map, search and routing. Topo = NRCan 1:50,000 sheets. "
                        "Elevation = hillshade, contours and profiles. Charts = CHS charts (water areas only). "
                        "Street map regions are added in OSM Scout Server.", "row-sub"),
                      hbox(button("Open OSM Scout Server", lambda: subprocess.Popen(
                          ["gtk-launch", "io.github.rinigus.OSMScoutServer"]), "pill"),
                          button("Re-check", self.dl_refresh, "pill"), spacing=8),
                      icon="map"), 0, 1, 2, 1)
        g.attach(card("Disk use", self.dl_sizes, icon="hard_drive"), 0, 2, 2, 1)
        self.dl_busy = False
        self.dl_last = 0
        GLib.timeout_add_seconds(3, steady(self.dl_tick))
        return scrolled(g)

    def dl_tick(self):
        if self.stack.get_visible_child_name() == "downloads":
            self.dl_jobs_update()
            if time.time() - self.dl_last > 900:        # reads every folder, so not often
                self.dl_refresh()
        return True

    def dl_open_satellite(self):
        self.go_page("map")
        self.sat_btn.set_active(True)

    def dl_satellite(self):
        """What is saved of the satellite map, in a line."""
        areas = self.sat_areas.list
        busy = self.sat_areas.now
        if not areas:
            return "None saved yet. On the map: Layers, Satellite, then the area."
        return f"{len(areas)} saved, {gb(sum(a['bytes'] for a in areas))}" + (f". Now {busy['name']}: {self.sat_words(busy)}" if busy else "")

    def on_auto_maps(self, switch, _):
        if switch.get_active() != (mapareas.auto(self.state) != "off"):
            self.set_auto_maps(mapareas.auto({}) if switch.get_active() else "off")

    auto_shown = staticmethod(lambda: None)         # keeps the switch here like the choice in the settings

    def set_auto_maps(self, how):
        """"off", "wifi" or "all" (mapareas.auto)."""
        if how == self.state.get("auto_maps"):
            return
        self.state["auto_maps"] = how
        self.auto_shown()
        if not self.testing:
            self.write_state()                      # now, so that the service reads it
            subprocess.Popen(["systemctl", "--user", "start", "--no-block", "map-around.service"])

    def dl_toggle(self, unit):
        r = self.dl_rows[unit]
        subprocess.Popen(["systemctl", "--user", "stop" if r["active"] else "start", unit])
        r["btn"].set_sensitive(False)                    # until the next update shows what happened

    def dl_jobs_update(self):
        states = subprocess.run(["systemctl", "--user", "is-active", *(j[1] for j in JOBS)],
                                capture_output=True, text=True).stdout.split()
        states += [""] * (len(JOBS) - len(states))       # no such service manager: nothing runs
        self.dl_auto.set_text("Topo maps, elevation and charts come by themselves for wherever the GPS or a "
                              "route takes you in Canada. " + (store.read_line(f"{CACHE}/map-around.status") or ""))
        self.dl_sat.set_text(self.dl_satellite())
        for (title, unit, status), state in zip(JOBS, states):
            r = self.dl_rows[unit]
            msg = store.read_line(status) or "not started"
            r["active"] = state in ("active", "activating")
            r["state"].set_text("running" if r["active"] else "paused / finished")
            again = "Update" if unit.startswith("library") else "Resume" if store.read_line(status) else "Start"
            r["btn"].set_label("Pause" if r["active"] else again)
            r["btn"].set_sensitive(True)
            r["msg"].set_text(msg)
            m = re.search(r"([\d,]+)/([\d,]+)", msg)
            a, b = (int(v.replace(",", "")) for v in m.groups()) if m else (0, 0)
            r["bar"].set_fraction(a / b if b else 0)

    def dl_refresh(self, *_):
        if self.dl_busy:
            return
        self.dl_busy = True
        self.dl_last = time.time()

        def work():
            try:
                res = scan()
            except Exception as e:
                res = e
            GLib.idle_add(self.dl_show, res)
        threading.Thread(target=work, daemon=True).start()

    def dl_show(self, res):
        self.dl_busy = False
        if isinstance(res, Exception):
            self.dl_note.set_text(f"Couldn't check: {res}")
            return False
        rows, sizes = res
        g = self.dl_grid
        while (c := g.get_first_child()):
            g.remove(c)
        for i, h in enumerate(("Region", "Street", "Topo", "Elevation", "Charts")):
            g.attach(L(f"<b>{h}</b>", "body", markup=True, xalign=0), i, 0, 1, 1)

        def cell(f, extra=""):
            if f is None:
                return L("—", "row-sub")
            icon, cls = ("check_circle", "good") if f >= 0.995 else (("incomplete_circle", "fair") if f > 0.005 else ("cancel", "poor"))
            txt = "complete" if f >= 0.995 else (f"{f * 100:.0f}%" if f > 0.005 else "missing")
            c = IconLabel(icon, "", f"body {cls}")
            c.set_markup(f"{txt}{extra}")
            return c
        for r, d in enumerate(rows, 1):
            ch, cn = d["chart_tiles"]
            g.attach(L(d["name"], "body", xalign=0, hexpand=True), 0, r, 1, 1)
            g.attach(cell(d["street"]), 1, r, 1, 1)
            g.attach(cell(d["topo"]), 2, r, 1, 1)
            g.attach(cell(d["dem"]), 3, r, 1, 1)
            g.attach(cell(d["charts"], f"\n<small>{ch:,}/{cn:,} tiles</small>" if cn else ""), 4, r, 1, 1)
        miss = [d["name"] for d in rows if d["topo"] < 0.995]
        self.dl_note.set_text(f"Checked {time.strftime('%H:%M')}. "
                              + (f"Topo maps not complete for: {', '.join(miss)}." if miss else ""))
        self.dl_sizes.set_markup("  ·  ".join(f"{k}: <b>{gb(v)}</b>" for k, v in sizes.items()))
        return False
