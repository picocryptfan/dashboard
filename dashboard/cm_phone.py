"""The frame on a phone (below upright.PHONE points of width): a short strip on top; instead of the tabs the name of the page, which opens the list of the section's pages; the page
itself, which can be pushed up with a finger; Stop in a row of its own while a radio sends; the sections along the bottom, MOB first. design/phone.md says why."""
from gi.repository import Gtk

import upright
from cm_map import kids, take
from icons import sym
from ui import L, hbox, vbox
from upright import not_on_tablets

STRIP = (126, 84, 62, 0, 0, 52, 0, 40, 0)       # position, compass, speed, clock, weather, GPS, battery, camera, network; 0: the phone shows it itself, or it is one tap away
HALF, WHOLE = 0.46, 0.86                        # of the map: a panel as it opens, and pulled up
MORE = {"mob": 0.62, "place": 0.58, "guide": 0.5}             # what matters most in these is further down


class PhoneFrame:
    ph_on = ph_up = False
    ph_under = 0

    def make_phone_row(self):
        """The name of the page, made with the tabs; seen on a phone only."""
        self.ph_name = L("", "head", wrap=False)
        self.ph_list = vbox(spacing=0, cls="ph-list")
        self.ph_pop = Gtk.Popover(child=self.ph_list, has_arrow=False, halign=Gtk.Align.START, css_classes=["ph-pop"])
        self.ph_key = Gtk.MenuButton(child=hbox(self.ph_name, Gtk.Image(icon_name=sym("expand_more")), spacing=6), popover=self.ph_pop, css_classes=["ph-key"])
        self.ph_pop.connect("map", lambda *_: self.ph_fill())
        self.ph_end = hbox(spacing=0, hexpand=True, halign=Gtk.Align.END)
        self.ph_row = hbox(self.ph_key, self.ph_end, spacing=0, cls="tabs ph-row", visible=False)
        return self.ph_row

    def ph_tabs(self):
        here = self.cm_section_of.get(self.stack.get_visible_child_name() or "map", "map")
        page = self.stack.get_visible_child_name() or "map"
        return [b for b in kids(self.cm_tabs) if self.cm_tab_of.get(b) == here and self.cm_tab_there(b, page)]

    def ph_word(self, b):
        """What stands on a tab."""
        w = b.get_label()
        c = b.get_child()
        while not w and c:
            w = c.get_text() if isinstance(c, Gtk.Label) else None
            c = c.get_first_child()
        return w or ""

    def ph_fill(self):
        for w in list(kids(self.ph_list)):
            self.ph_list.remove(w)
        now = self.cm_tab_now(self.stack.get_visible_child_name())
        for tab in self.ph_tabs():
            b = Gtk.Button(child=L(self.ph_word(tab), "head", wrap=False), css_classes=["on"] if tab is now else [])
            b.connect("clicked", lambda _b, tab=tab: (self.ph_pop.popdown(), tab.emit("clicked")))
            self.ph_list.append(b)
        dark = Gtk.Button(child=hbox(Gtk.Image(icon_name=sym("dark_mode")), L("Dim, warm screen", "head", wrap=False), spacing=10), css_classes=["part"])
        dark.connect("clicked", lambda *_: (self.ph_pop.popdown(), self.cm_dim.emit("clicked")))
        self.ph_list.append(dark)

    def ph_show(self, page, here):
        """Called with every change of the page."""
        on = upright.phone and here != "map"
        self.ph_row.set_visible(on)
        if not upright.phone:
            return
        self.cm_tabs.set_visible(False)
        self.cm_tabs_below.set_visible(False)
        self.ph_name.set_text(self.ph_word(self.cm_tab_now(page)) if page in self.nav_btns else "")
        if hasattr(self, "ph_scroll"):
            self.ph_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.NEVER if here == "map" else Gtk.PolicyType.AUTOMATIC)      # the map wants the finger for itself
            self.ph_scroll.set_kinetic_scrolling(here != "map")
            self.ph_scroll.get_vadjustment().set_value(0)

    def ph_turn(self, on):
        """The frame becomes a phone's, or what it was."""
        self.ph_on = on
        for (c, _wide), narrow in zip(self.cm_cells, STRIP):
            if narrow == 0:
                c.set_visible(not on)
            elif on:
                c.set_size_request(narrow, -1)
        self.compass.set_content_width(76 if on else 150)
        for w in (self.cm_dim, self.fs_btn, *self.cm_side_only):
            w.set_visible(not on)
        if on:
            for w in dict.fromkeys(self.cm_ends.values()):
                take(w)
                self.ph_end.append(w)
                w.set_hexpand(False)
                w.set_margin_start(12 if w is self.cm_ends.get("weather") else 0)
        inside = self.cm_snug.get_parent() is not self.cm_work
        if on and not inside:
            self.cm_work.remove(self.cm_snug)
            self.ph_scroll = Gtk.ScrolledWindow(child=self.cm_snug, hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True)
            self.cm_work.append(self.ph_scroll)
            self.cm_stop_home = self.cm_stop.get_parent()
            self.cm_stop_home.remove_overlay(self.cm_stop)
            self.cm_work.append(self.cm_stop)
            self.cm_stop.set_margin_start(68)           # not over MOB, which stands below it at the left
            self.cm_stop.set_margin_bottom(8)
        elif not on and inside:
            self.ph_scroll.get_child().set_child(None)
            self.cm_work.remove(self.ph_scroll)
            self.cm_work.append(self.cm_snug)
            self.cm_work.remove(self.cm_stop)
            self.cm_stop.set_margin_start(0)
            self.cm_stop.set_margin_bottom(0)
            self.cm_stop_home.add_overlay(self.cm_stop)
        self.cm_snug.phone = on
        self.ph_map(on)

    # ------------------------------------------------------------------ the map: its panels come from below
    def make_more_key(self):
        """What has a key of its own on the tablet and is needed less often."""
        self.ph_more = vbox(spacing=0, cls="ph-list")
        pop = Gtk.Popover(child=self.ph_more, has_arrow=False, position=Gtk.PositionType.LEFT, css_classes=["ph-pop"])
        pop.connect("map", lambda *_: self.ph_fill_more(pop))
        face = vbox(Gtk.Image(icon_name=sym("more_horiz"), pixel_size=32), L("More", wrap=False, xalign=0.5), spacing=1, valign=Gtk.Align.CENTER)
        return not_on_tablets(Gtk.MenuButton(child=face, popover=pop, css_classes=["ph-more"]))

    def ph_fill_more(self, pop):
        for w in list(kids(self.ph_more)):
            self.ph_more.remove(w)
        for name, icon in (("list", "format_list_bulleted"), ("tools", "straighten"), ("course", "navigation")):
            k = self.cm_keys[name]
            b = Gtk.Button(child=hbox(Gtk.Image(icon_name=sym(icon)), L(k.word.get_text(), "head", wrap=False), spacing=12), css_classes=["on"] if k.get_active() else [])
            b.connect("clicked", lambda _b, k=k: (pop.popdown(), k.emit("clicked")))
            self.ph_more.append(b)

    def ph_pull(self):
        """A panel is pulled up to nearly the whole map, and down again, by its upper end."""
        def end(g, _x, y):
            if self.ph_on and abs(y) > 30 and self.ph_up != (y < 0):
                self.ph_up = y < 0
                self.cm_show()
        g = Gtk.GestureDrag(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        g.connect("drag-begin", lambda g, _x, y: None if self.ph_on and y < 70 else g.set_state(Gtk.EventSequenceState.DENIED))
        g.connect("drag-end", end)
        self.cm_side.add_controller(g)
        return g

    def ph_map(self, on):
        for name in ("in", "out", "list", "tools", "course"):
            self.cm_keys[name].set_visible(not on)
        for p in self.cm_panels.values():
            p.set_size_request(-1 if on else p.width, -1)
        self.cm_side.set_halign(Gtk.Align.FILL if on else Gtk.Align.START)
        self.cm_side.set_valign(Gtk.Align.END if on else Gtk.Align.FILL)
        if on and not hasattr(self, "ph_grip"):
            self.ph_grip = self.ph_pull()
        self.cm_show()

    def ph_share(self):
        """How much of the map the open panel takes. With a route on the map the key that starts it has to be on the screen."""
        route = self.cm_now == "place" and self.route and self.route_shown and not self.guiding
        return WHOLE if self.ph_up else 0.74 if route else MORE.get(self.cm_now, HALF)

    def ph_place_panel(self):
        """Gives the open panel its height and lifts what else lies at the bottom of the map; how much of the map is under it."""
        if not self.cm_now:
            self.ph_up = False                  # the next one starts low again
        high = int(self.cm_over.get_height() * self.ph_share()) if self.ph_on and self.cm_now else 0
        if self.ph_on or self.cm_side.get_size_request()[1] > 0:
            self.cm_side.set_size_request(-1, high or -1)
            self.cm_ruler.set_margin_bottom(high)
        self.ph_under = high                    # show_line lifts the speed by it
        if hasattr(self, "cm_key_col"):         # the whole width is the panel's; directions and a recording leave the keys there
            self.cm_key_col.set_visible(not (self.ph_on and self.cm_now and self.cm_now not in self.ALWAYS_BELOW))
        return high


__all__ = ["PhoneFrame"]
