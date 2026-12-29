"""Other regions: the data for the United States and Europe, what there is for each, from whom, and one key to get it. Also a place
for the address of a file or of map tiles that isn't in the list. regions.py knows the sources, packs.py gets and converts."""
import subprocess
import threading
import time

from gi.repository import GLib, Gtk

import packs
import regions
import soundings
import store
from cm_map import css
from cm_missing import MissingKey
from cm_radio import sheet
from page_downloads import gb
from ui import L, button, clear, hbox, steady, toggle_group, two_taps, vbox
from upright import across

SCOUT = "io.github.rinigus.OSMScoutServer"


class RegionsPage(MissingKey):
    def regions_page(self, back):
        self.rg_name, self.rg_view, self.rg_was = None, "packs", None
        self.rg_steps = Gtk.Stack(vexpand=True, hexpand=True, vhomogeneous=False)
        self.rg_title, self.rg_body = L("", "title", wrap=False, hexpand=True, ellipsize=3), vbox(spacing=0, vexpand=True)
        self.rg_which = toggle_group([("packs", "Ready to download"), ("more", "Where to look further")], "packs", lambda k: k and self.rg_show(view=k))
        self.rg_group = toggle_group([*((g, g) for g in regions.groups()), ("own", "Your own map")], "Canada", lambda g: g and (self.rg_names.set_visible_child_name(g), self.rg_fit()))
        self.rg_names, self.rg_counts = Gtk.Stack(vexpand=True, vhomogeneous=False), {}
        for group, all_ in regions.groups().items():
            grid = Gtk.Grid(column_spacing=6, row_spacing=5, column_homogeneous=True, valign=Gtk.Align.START)
            down = -(-len(all_) // 6)
            for i, name in enumerate(all_):
                b, many = Gtk.Button(), L("", "sm", wrap=False)
                b.set_child(hbox(L(name, wrap=False, ellipsize=3, hexpand=True, xalign=0), many, spacing=6))
                css(b, "key small")
                b.connect("clicked", lambda _b, n=name: self.rg_open(n))
                self.rg_counts[name] = many
                b.set_size_request(-1, 42)
                grid.attach(b, i // down, i % down, 1, 1)
            self.rg_names.add_named(grid, group)
        top = hbox(button("Back", back, "key small", "arrow_back"), L("Get maps", "title", wrap=False, hexpand=True, ellipsize=3), self.missing_key("Regions"), self.rg_group, spacing=12)
        self.rg_hint = L("Tap a region to see what is saved, what is missing, and to download it. The number: how many of its maps are on this device.", "sm", wrap=False, ellipsize=3)
        self.rg_steps.add_named(vbox(top, self.rg_hint, self.rg_names, spacing=8), "names")
        top = hbox(button("Regions", lambda: self.rg_steps.set_visible_child_name("names"), "key small", "arrow_back"), self.rg_title, self.missing_key(lambda: f"Regions, {self.rg_name}", "data"), self.rg_which, spacing=12)
        self.rg_steps.add_named(vbox(top, self.rg_body, spacing=6), "one")
        self.rg_status = L("", "sm", wrap=False, ellipsize=3, hexpand=True)
        self.rg_stop = button("Stop", self.rg_stopped, "key small")
        self.rg_stop.set_visible(False)
        self.rg_url = Gtk.Entry(placeholder_text="https://…  a file, or map tiles with {z}/{x}/{y}", hexpand=True, input_purpose=Gtk.InputPurpose.URL)
        self.rg_url.connect("activate", lambda *_: self.rg_get_url())
        self.rg_own_head = L("Your own map", "num s", wrap=False)
        own = vbox(hbox(self.rg_own_head, L("From a file or an address: MBTiles, GeoTIFF, KAP, GPX, KML, GeoJSON, CSV with addresses, ZIP, or a map server", "sm", wrap=False, ellipsize=3, hexpand=True), spacing=12),
                   hbox(button("Choose a file", lambda: self.ad_choose(False), "key small"), L("or", "sm", wrap=False), self.rg_url, button("Get", self.rg_get_url, "key small", "download"), spacing=8),
                   hbox(self.rg_status, self.rg_stop, spacing=12, height_request=42), spacing=4, cls="block")
        GLib.timeout_add_seconds(3, steady(self.rg_tick))
        self.rg_own = own
        self.rg_names.add_named(vbox(*(L(t, "body", xalign=0) for t in (
            "Any map you bought or found can come in, from a stick, from Downloads or straight from the internet. The dashboard looks at what it gets, converts it and puts it in its place.",
            "Charts and maps as pictures (MBTiles, GeoTIFF, KAP): on the marine or the topographic map. GPX, KML and GeoJSON: with your tracks. CSV or GeoJSON with street, number and position: in the address search. ZIP and GZ files are unpacked.",
            "A map server, an address with {z}, {x} and {y} or with BBOX: open the region it is for first, and put the address there.",
            "No idea where to look? Open a region and tap Where to look further: its map office, its sea charts, and what else there is.")), spacing=12, margin_top=8), "own")
        self.rg_steps.connect("notify::visible-child", lambda *_: self.rg_fit())
        self.rg_fit()
        self.rg_count()
        return sheet(self.rg_steps, own, spacing=8, vexpand=True)

    def rg_fit(self):
        """The field for an address only where there is room for it."""
        if hasattr(self, "rg_own"):
            self.rg_own_head.set_text(f"Your own map of {self.rg_name}" if self.rg_steps.get_visible_child_name() == "one" and self.rg_name else "Your own map")
            self.rg_own.set_visible(self.rg_group.get_active_name() == "own" if self.rg_steps.get_visible_child_name() == "names" else self.rg_view == "packs")

    def rg_count(self):
        """What is here of every region, beside its name. Looking takes a moment, so not in the way of the screen."""
        def work():
            out = {}
            for name in self.rg_counts:
                here, there, _ = packs.tally(regions.region(name))
                out[name] = "All" if here == there else f"{here} of {there}" if here else ""
            GLib.idle_add(lambda: [self.rg_counts[n].set_text(t) for n, t in out.items()] and False)
        threading.Thread(target=work, daemon=True).start()

    def rg_group_open(self, group):
        self.rg_group.set_active_name(group)
        self.rg_steps.set_visible_child_name("names")

    def rg_open(self, name):
        self.rg_show(name)
        self.rg_steps.set_visible_child_name("one")

    def rg_take(self, url):
        """A source was tapped. A page opens in the browser; a file or a map server goes into the field, where one more tap gets it."""
        if regions.way(url) == "page":
            if self.testing:
                self.toast(f"Test: {url}")
            else:
                Gtk.UriLauncher.new(url).launch(self.win, None, None, None)
            return
        self.rg_url.set_text(url)
        self.rg_which.set_active_name("packs")
        self.toast("Now tap Get")

    def rg_show(self, name=None, view=None):
        self.rg_name, self.rg_view = name or self.rg_name, view or self.rg_view
        r = regions.region(self.rg_name)
        if not r:
            return
        self.rg_title.set_text(r["name"])
        self.rg_fit()
        clear(self.rg_body)
        if self.rg_view == "more":
            self.rg_more(r)
            return
        if self.rg_view == "key":
            self.rg_key(r)
            return
        q, two = packs.queue(), Gtk.Grid(column_spacing=32, column_homogeneous=True)
        self.rg_body.append(two)
        here, there, miss = packs.tally(r)
        miss = [(k, size) for k, size in miss if ["get", r["name"], k] not in q]
        if miss:
            known = sum(size or 0 for _, size in miss)
            get = button("Get everything missing" + (f", {gb(known)} or more" if known else ""), None, "key small main", "download")
            two_taps(get, "Tap again to start", lambda: self.rg_add(*(["get", r["name"], k] for k, _ in miss)))
        else:
            get = L("Everything that can be downloaded here is saved or on its way", "sm", wrap=False)
        self.rg_body.append(hbox(L(f"{here} of {there} on this device", "num s", wrap=False), L("Big ones wait for the charger. What is saved can be used without internet", "sm", wrap=False, ellipsize=3, hexpand=True), get, spacing=12, margin_top=8))
        offers = packs.offers(r)
        if len(offers) > 8:
            two.add_css_class("tight-rows")
        for i, (kind, whose, about, size, can) in enumerate(offers):
            line = f"{whose}. {about}" + (f", about {gb(size)}" if size else "")
            if packs.have(r, kind):
                end = L("Saved", "num s", wrap=False, width_request=96, xalign=0.5)
            elif ["get", r["name"], kind] in q:
                end = L("Waiting" if q[0] != ["get", r["name"], kind] else "Coming", "num s", wrap=False, width_request=96, xalign=0.5)
            elif can:
                end = button("Get", None, "key small")
                end.set_size_request(96, -1)
                if (size or 0) > 1e9:           # a stray touch shouldn't start that
                    two_taps(end, "Sure?", lambda k=kind: self.rg_get(k))
                else:
                    end.connect("clicked", lambda _b, k=kind: self.rg_get(k))
            elif kind == "streets":
                end = button("Open", lambda: subprocess.Popen(["gtk-launch", SCOUT]), "key small")
                end.set_size_request(96, -1)
            else:
                end = Gtk.Box(width_request=96)
            if kind == "topo" and r["country"] in regions.KEYED and not packs.have(r, kind):
                mine = button("Key", lambda: self.rg_show(view="key"), "key small")
                mine.set_size_request(96, -1)
                end = hbox(mine, end, spacing=6) if can else mine
            end.set_valign(Gtk.Align.CENTER)
            two.attach(hbox(vbox(L(packs.KINDS[kind], "num s", wrap=False), L(line, "sm", wrap=False, ellipsize=3), spacing=0, hexpand=True, valign=Gtk.Align.CENTER), end, spacing=12, cls="setting low"), i % across(2, 1), i // across(2, 1), 1, 1)

    def rg_key(self, r):
        """A map office that gives its map to everybody, but wants to know who asks: the key one gets there goes in here."""
        whose, _url, _z, _licence, page = regions.KEYED[r["country"]]
        entry = Gtk.Entry(text=packs.key(r["country"]), placeholder_text="The key, as you got it", hexpand=True, input_purpose=Gtk.InputPurpose.PASSWORD)
        said = L("It is kept on this device only and goes to nobody but this map office.", "sm", xalign=0)

        def keep(k):
            self.settings["map_keys"] = {**(self.settings.get("map_keys") or {}), r["country"]: k}
            self.save_settings()

        def tried(k, wrong):
            if wrong.startswith("The server doesn't accept"):
                said.set_text(wrong + ". Look whether all of it is there; a new one can take a few minutes until it works.")
            else:
                keep(k)
                self.toast(wrong + ". It is saved" if wrong else "The key works")
                if self.rg_view == "key" and self.rg_name == r["name"]:
                    self.rg_show(view="packs")
            return False

        def go():
            k = "".join(entry.get_text().split())
            if not k:
                keep("")
                self.rg_show(view="packs")
            elif self.testing:
                self.toast("Test: the key isn't tried")
            else:
                said.set_text("Trying it")
                threading.Thread(target=lambda: GLib.idle_add(tried, k, packs.try_key(r["country"], k)), daemon=True).start()
        entry.connect("activate", lambda *_: go())
        self.rg_body.append(vbox(L("A key for the topographic map", "num s", wrap=False),
                                 L(f"The map is free. Its office, {whose}, wants everybody to have a key of their own: make an account there, make a key, and put it in here.", "body", xalign=0),
                                 hbox(entry, button("Save", go, "key small main"), spacing=8),
                                 hbox(button("Get a key", lambda: self.rg_take(page), "key small"), button("Back", lambda: self.rg_show(view="packs"), "key small", "arrow_back"), spacing=8), said, spacing=12))

    def rg_more(self, r):
        """What else there is, in columns, the country's own offices first."""
        seen, g = store.read_json(packs.CHECKED, {}), Gtk.Grid(column_spacing=16, row_spacing=0, column_homogeneous=True)
        many = regions.more(r)
        down = -(-len(many) // (3 if len(many) < 22 else 4))
        gaps = regions.gaps(r)
        if gaps:
            self.rg_body.append(hbox(L("Not found", "num s caution-ink", wrap=False), L(f"{', '.join(gaps).capitalize()}. Have one? Bring it in under Ready to download", "sm", wrap=False, ellipsize=3, hexpand=True), spacing=12, margin_bottom=4))
        for i, (what, _for, whose, url, note) in enumerate(many):
            c = seen.get(whose)
            word = "no answer" if c and not c["ok"] else {"page": "page", "file": "file", "server": "map server"}[regions.way(regions.PAGES.get(whose, url))]
            b = Gtk.Button(tooltip_text=note, child=vbox(hbox(L(what, "num s", wrap=False, ellipsize=3, hexpand=True), L(word, "sm" if not c or c["ok"] else "sm caution-ink", wrap=False), spacing=6),
                                                         L(f"{whose}. {note}", "sm", wrap=False, ellipsize=3), spacing=0))
            css(b, "flat setting low")
            b.connect("clicked", lambda _b, u=regions.PAGES.get(whose, url): self.rg_take(u))
            g.attach(b, i // down, i % down, 1, 1)
        self.rg_body.append(g)
        at = max((v["at"] for v in seen.values()), default=0)
        self.rg_check = button("Ask the servers again", self.rg_ask, "key small", "refresh")
        self.rg_body.append(Gtk.Box(vexpand=True))
        self.rg_body.append(hbox(L("Asked " + time.strftime("%d %b, %H:%M", time.localtime(at)) if at else "Not asked yet", "sm", wrap=False, hexpand=True), self.rg_check, spacing=12))

    def rg_ask(self):
        self.rg_check.set_sensitive(False)
        self.rg_status.set_text("Asking every server for a few bytes")

        def work():
            packs.check()
            GLib.idle_add(lambda: self.rg_view == "more" and self.rg_show() and False)
        threading.Thread(target=work, daemon=True).start()

    # ------------------------------------------------------------------ getting
    def rg_add(self, *jobs):
        if self.testing:
            self.toast(f"Test: {jobs}")
            return
        packs.add(*jobs)
        self.toast("Added to the downloads")
        self.rg_show()

    def rg_get(self, kind):
        self.rg_add(["get", self.rg_name, kind])

    def rg_get_url(self):
        try:
            url = packs.check_url(self.rg_url.get_text())
        except ValueError as e:
            self.rg_status.set_text(str(e).capitalize())
            return
        self.rg_add(["url", url, self.rg_name if self.rg_steps.get_visible_child_name() == "one" else None])

    def rg_stopped(self):
        if not self.testing:
            threading.Thread(target=packs.stop, daemon=True).start()

    def rg_tick(self):
        if not self.rg_steps.get_mapped():
            return True
        q = packs.queue()
        self.rg_stop.set_visible(bool(q))
        now = store.read_line(packs.STATUS) or "Nothing is being downloaded"
        self.rg_status.set_text(now + (f"  ({len(q) - 1} waiting)" if len(q) > 1 else ""))
        if self.rg_was is not None and len(q) != self.rg_was:        # something is finished: the map may use it at once
            self.map.renderer.look_again()
            soundings.block.cache_clear()
            soundings.thinned.cache_clear()
            self.rg_count()
            if self.rg_view == "packs":
                self.rg_show()
        self.rg_was = len(q)
        return True
