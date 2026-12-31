"""The Radios page: which radios there are and what their antennas hear, who does what, the rounds of the receiver, suggestions for the
transceiver, and what comes of it all in plain words. The first visit goes through it step by step."""
import time

from gi.repository import Gtk

import radios
import rounds
import tips
from cm_radio import block, sheet, take
from ui import L, button, clear, hbox, keyboard_on_focus, toggle_group, vbox
from upright import Columns, SideList, soft, widths

STEPS = [("short", "In short"), ("have", "Antennas"), ("connect", "Connect"), ("who", "Who does what"), ("rounds", "Rounds"), ("visits", "Scheduled frequencies"), ("tips", "Suggestions")]
SAYS = {
    "short": "What happens with the radios that are connected now, the way everything is set.",
    "have": "Tell the dashboard what the antenna on each radio is made for. A radio is never sent where its antenna is deaf.",
    "connect": "A small program of its own brings a radio to the dashboard: any kind, from anybody. None starts before you connect it here.",
    "who": "With one radio, that one does everything it can. With several, you decide. Auto takes the best one that is plugged in.",
    "rounds": "A receiver can rest on one thing and look at others every so often, so the map stays fresh. When you use it yourself, the rounds wait. A transceiver takes no part: for that there are Scheduled frequencies.",
    "visits": "A connected radio can leave its frequency for some minutes, fetch the weather, and come back. It says so before, and you can cancel. It never sends.",
    "tips": "What only the transceiver can hear, the dashboard can suggest at the right time. The transceiver stays where you put it, unless you allow more here."}


def mhz(x):
    return f"{x:,.0f}" if x >= 100 else f"{x:g}"


def hearing(ranges):
    if ranges is None:
        return "everything"
    return " and ".join(f"{mhz(lo)} to {mhz(hi)} MHz" for lo, hi in ranges) or "nothing: its antenna doesn't match it"


def together(words):
    return ", ".join(words[:-1]) + " and " + words[-1] if len(words) > 1 else "".join(words)


def in_short(settings, there, sea, visits=()):
    """[(title, sentence)]: what happens with these settings and the radios that are connected now. visits: sentences of visits.short()."""
    if not there:
        return [("No radio is connected", "Plug one in, and it says here what it will do. You can set everything up already.")]
    others, does = settings.get("radio_others", True), {r: [] for r in there}
    words = {"listen": "plays the channels you tap", "bands": "takes the amateur band keys", "look": "shows the spectrum, scans and identifies signals",
             "marine": "writes down the marine forecast"}
    asks = []
    for task, w in words.items():
        want = radios.choice(settings, task)
        if want == "ask" and len(radios.able(task, there)) > 1:
            asks.append({"listen": "a channel", "bands": "an amateur band"}[task])
            continue
        r = radios.pick(task, want, there, hz=radios.MARINE_HZ if task == "marine" else None, others=others)[0]
        if r:
            does[r].append(w)
    own = radios.receivers(there)
    can = {j: radios.pick("marine" if j == "marine" else "follow", radios.choice(settings, "marine" if j == "marine" else "follow"), own,
                          radios.MARINE_HZ if j == "marine" else rounds.JS8[0] if j == "js8" else (settings.get("rounds_channel") or {}).get("hz") if j == "channel" else None,
                          j if j in radios.JOB_HZ else None, others)[0] for j in (*rounds.STAY, "js8", "channel")}
    can = {j: r for j, r in can.items() if r and (j != "channel" or settings.get("rounds_channel"))}
    want = settings.get("rounds_rest", "auto")
    rest = rounds.resting(want, sea, can)
    out = [(radios.named(r), f"Hears {hearing(there[r])}. It {together(does[r])}." if does[r] else f"Hears {hearing(there[r])}. Nothing is set for it.") for r in there]
    if asks:
        out.append(("You are asked", f"which radio to use when you tap {' or '.join(asks)}."))
    if not settings.get("rounds_on"):
        out.append(("Rounds", "Off. The receiver only does what you start."))
    elif not rest:
        out.append(("Rounds", "On, but no receiver is connected that could make them."))
    else:
        every = rounds.hops(settings.get("rounds_every"), want, sea)
        hop = [f"{rounds.SAYS[j]} every {f'{m // 60} hours' if m > 60 else 'hour' if m == 60 else f'{m} minutes'}" for j, m in every.items() if m and j in can and j != rest]
        out.append(("Rounds", f"The {radios.named(can[rest])} rests on {rounds.SAYS[rest]}" + (f" and looks for {together(hop)}" if hop else "") + ". When you use it, the rounds wait."))
    if "rig" in there:
        t, i = settings.get("tips") or {}, list(there).index("rig")
        out[i] = out[i][0], out[i][1] + " It stays where you put it" + (
            "." if not t.get("on", True) else "; when nobody used it for ten minutes, it may visit what is due by itself, and come back." if t.get("auto")
            else "; what is worth a visit, the dashboard only suggests.")
    out += [("Scheduled frequencies", v) for v in visits]
    out.append(("Sending", "None of this ever makes a radio send. Only your finger does."))
    return out


class RadiosPage:
    def radios_page(self):
        self.ra_steps = Gtk.Stack(vexpand=True, hexpand=True, vhomogeneous=False, hhomogeneous=False)
        self.ra_words = vbox(spacing=14)
        self.ra_steps.add_named(self.ra_words, "short")
        self.ra_have_box = hbox(self.ra_have(), spacing=0)
        self.ra_steps.add_named(self.ra_connect(), "connect")
        for w in (self.radio_box, self.mal_row, self.sdr_job, self.sdr_job_lbl, self.rounds_rest_box, self.rounds_hops_box):
            take(w)
        self.radio_box.set_spacing(5)
        self.ra_steps.add_named(vbox(self.ra_have_box, self.mal_row, spacing=12), "have")
        self.ra_steps.add_named(self.radio_box, "who")
        now = vbox(L("The receiver now", "body", wrap=False), SideList(self.sdr_job), self.sdr_job_lbl, self.rounds_rest_box, spacing=10)
        self.sdr_job.set_halign(Gtk.Align.START)
        self.rounds_rest_box.set_margin_top(18)
        for w in (now, self.rounds_hops_box):
            w.set_hexpand(True)
        self.ra_steps.add_named(Columns(now, self.rounds_hops_box, spacing=48, homogeneous=True), "rounds")
        self.ra_visits = vbox()
        self.ra_steps.add_named(self.ra_visits, "visits")
        self.ra_steps.add_named(self.ra_tips(), "tips")
        self.ra_pick = toggle_group(STEPS, None, self.ra_show)
        self.ra_say = L("", "body", hexpand=True)
        self.ra_next = button("Next", self.ra_go_on, "key main")
        self.ra_next.set_valign(Gtk.Align.CENTER)
        page = sheet(SideList(self.ra_pick), hbox(self.ra_say, self.ra_next, spacing=20), self.ra_steps, spacing=14, vexpand=True)
        self.ra_pick.set_active_name("short" if self.settings.get("radios_seen") else "have")
        return page

    def ra_show(self, step):
        if not step:
            return
        self.ra_steps.set_visible_child_name(step)
        self.ra_say.set_text(SAYS.get(step, ""))
        self.ra_next.set_label({"short": "Go through it", "tips": "Done"}.get(step, "Next"))
        self.ra_fill()

    def ra_go_on(self):
        order = [s for s, _w in STEPS]
        i = order.index(self.ra_steps.get_visible_child_name())
        if i == len(order) - 1:
            self.settings["radios_seen"] = True
            self.save_settings()
        self.ra_pick.set_active_name(order[(i + 1) % len(order)])

    def ra_fill(self, usb=None):
        """What depends on the radios that are plugged in now."""
        if not hasattr(self, "rig"):                        # the pages are built before the radios are asked
            return
        step, there = self.ra_steps.get_visible_child_name(), self.radios_there(usb)
        if step == "short":
            clear(self.ra_words)
            for title, words in in_short(self.settings, there, self.state.get("base") == "marine", self.vs_short()):
                self.ra_words.append(vbox(L(title, "head", wrap=False), L(words, "body"), spacing=2))
        elif step == "have":
            for r, l in self.ra_states.items():
                own = self.rig.ranges if r == "rig" else self.cx_ranges(r) if r in radios.connected else None
                l.set_text(("Connected" if r in there else "Not connected") + (f". Hears {hearing(radios.reach(self.settings, r, own))}" if own or r in radios.OWN or r in there else ""))
        elif step == "tips":
            self.ra_fill_tips(there)
        elif step == "visits":
            self.vs_fill()
        elif step == "connect" and usb is None:
            self.ra_fill_connect()

    # ------------------------------------------------------------------ 1: radios and antennas
    def ra_have(self):
        self.ra_states, self.ra_own = {}, {}
        all_ = {**radios.NAMES, **radios.connected}
        box = vbox(spacing=16 if len(all_) <= 6 else 6, hexpand=True)
        for r, name in all_.items():
            kind, _range = radios.antenna(self.settings, r)
            a = (self.settings.get("antennas") or {}).get(r) or {}
            state = self.ra_states[r] = L("", "sm", wrap=False, ellipsize=3)
            ends = [keyboard_on_focus(Gtk.Entry(text=f"{a[k]:g}" if a.get(k) else "", placeholder_text=hint, input_purpose=Gtk.InputPurpose.NUMBER, max_width_chars=6, width_chars=6), self)
                    for k, hint in (("lo", "from"), ("hi", "to"))]
            for e in ends:
                e.connect("changed", lambda _e, r=r: self.on_antenna(r))
            own = self.ra_own[r] = hbox(*ends, L("MHz", "unit", wrap=False), spacing=6, valign=Gtk.Align.CENTER)
            own.ends = ends
            own.set_visible(kind == "own")
            pick = toggle_group(radios.ANTENNAS, kind, lambda k, r=r: k and self.on_antenna(r, k))
            pick.set_valign(Gtk.Align.CENTER)
            box.append(Columns(vbox(L(name, "head", wrap=False), state, spacing=0, hexpand=True), own, pick, spacing=14, phone_only=True))
        return box

    def on_antenna(self, r, kind=None):
        def number(e):
            try:
                return max(0.0, float(e.get_text().replace(",", ".")))
            except ValueError:
                return None
        a = self.settings.setdefault("antennas", {}).setdefault(r, {})
        a["kind"] = kind or a.get("kind", "all")
        a["lo"], a["hi"] = map(number, self.ra_own[r].ends)
        self.ra_own[r].set_visible(a["kind"] == "own")
        self.save_settings()
        self.ra_fill()

    # ------------------------------------------------------------------ 4: suggestions
    def ra_tips(self):
        s = self.settings.get("tips") or {}

        def switch(key, on):
            sw = Gtk.Switch(active=s.get(key, on), valign=Gtk.Align.CENTER)
            sw.connect("notify::active", lambda w, _p: self.on_tip_set(key, w.get_active()))
            return sw
        rows = [hbox(soft(L("Suggest what is worth a visit now", "body", wrap=False, hexpand=True)), switch("on", True), spacing=12)]
        rows += [hbox(soft(L(name, "body", wrap=False, hexpand=True)), switch(k, True), spacing=12) for k, name in tips.KINDS]
        rows += [hbox(vbox(soft(L("The transceiver may go there by itself", "body", wrap=False)), L("When nobody used it for ten minutes, never while it sends. It says so before, and comes back after.", "sm"),
                           spacing=0, hexpand=True), switch("auto", False), spacing=12)]
        self.ra_next_tips = vbox(spacing=6)
        left = vbox(*rows, spacing=8)
        widths(left, 560, -1)
        return Columns(left, block("Coming up", self.ra_next_tips, hexpand=True), spacing=40)

    def on_tip_set(self, key, on):
        self.settings.setdefault("tips", {})[key] = on
        self.save_settings()
        self.ra_fill()

    def ra_fill_tips(self, there):
        clear(self.ra_next_tips)
        now, rig = time.time(), "rig" in there
        # without a transceiver: what there would be for one
        all_ = tips.fitting(tips.coming(now, self.home(), self.tip_kinds(), False), there if rig else {**there, "rig": radios.reach(self.settings, "rig")})
        for t in all_[:7]:
            when = "Now" if t["start"] <= now else time.strftime("%H:%M", time.localtime(t["start"]))
            row = hbox(L(when, "num s", wrap=False, width_request=58), L(t["name"], "body", wrap=False, ellipsize=3, hexpand=True), L(f"{t['hz'] / 1e6:.3f}", "num s", wrap=False), spacing=10)
            if rig:
                row.append(button("Go", lambda t=t: self.tips_go(t), "key small"))
            self.ra_next_tips.append(row)
        self.ra_next_tips.append(L("Tap Go to visit one at any time." if rig and all_ else "No transceiver is connected now. This is what there would be for one." if all_ else
                                   "Nothing that only the transceiver could hear.", "sm"))
