"""The Radios page: which radios there are and what their antennas hear, who does what, the scheduled frequencies (cm_schedule.py), and what comes of it all in plain words. The first visit goes through it step by step."""
from gi.repository import Gtk

import radios
import rounds
import schedule
from cm_radio import sheet, take
from ui import L, button, clear, hbox, toggle_group, vbox
from upright import SideList

STEPS = [("short", "In short"), ("have", "Antennas"), ("connect", "Connect"), ("who", "Who does what"), ("times", "Scheduled frequencies"), ("rest", "In between")]
SAYS = {
    "short": "What happens with the radios that are connected now, the way everything is set.",
    "have": "Tell the dashboard what the antenna on each radio is made for. A radio is never sent where its antenna is deaf.",
    "connect": "A small program of its own brings a radio to the dashboard: any kind, from anybody. None starts before you connect it here.",
    "who": "With one radio, that one does everything it can. With several, you decide. Auto takes the best one that is plugged in.",
    "times": "What is on the air at set times, and the radio that fetches it. Touch a line to choose. Nothing here ever sends.",
    "rest": "Where the radios are while nothing is due. Whoever uses a radio by hand comes first."}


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
    if not own:
        pass
    elif not settings.get("rounds_on"):
        out.append(("Receivers", "They only do what you start. Under In between you let them follow the schedule."))
    elif not rest:
        out.append(("Receivers", "They follow the schedule, but none is connected that could rest on anything."))
    else:
        every = rounds.hops(settings, want, sea)
        does_it = {j: schedule.doer(settings, j, there)[0] in own for j in every}
        hop = [f"{rounds.SAYS[j]} every {f'{m // 60} hours' if m > 60 else 'hour' if m == 60 else f'{m} minutes'}" for j, m in every.items() if m and does_it[j] and j != rest]
        out.append(("Receivers", f"The {radios.named(can[rest])} rests on {rounds.SAYS[rest]}" + (f" and looks for {together(hop)}" if hop else "") + ". When you use it, the schedule waits."))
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
        self.ra_have_box = hbox(self.an_build(), spacing=0)
        self.ra_steps.add_named(self.ra_connect(), "connect")
        for w in (self.radio_box, self.mal_row, self.sdr_job, self.sdr_job_lbl, self.rounds_rest_box):
            take(w)
        self.radio_box.set_spacing(5)
        self.ra_steps.add_named(vbox(self.ra_have_box, self.mal_row, spacing=12), "have")
        self.ra_steps.add_named(self.radio_box, "who")
        self.ra_steps.add_named(self.sk_build(), "times")
        self.ra_steps.add_named(self.sk_between(), "rest")
        self.ra_pick = toggle_group(STEPS, None, self.ra_show)
        self.ra_say = L("", "body", hexpand=True)
        self.ra_next = button("Next", self.ra_go_on, "key main")
        self.ra_next.set_valign(Gtk.Align.CENTER)
        page = sheet(SideList(self.ra_pick), hbox(self.ra_say, self.ra_next, spacing=20), self.ra_steps, spacing=10, vexpand=True)
        self.ra_pick.set_active_name("short" if self.settings.get("radios_seen") else "have")
        return page

    def ra_show(self, step):
        if not step:
            return
        self.ra_steps.set_visible_child_name(step)
        self.ra_say.set_text(SAYS.get(step, ""))
        self.ra_next.set_label({"short": "Go through it", "rest": "Done"}.get(step, "Next"))
        self.ra_fill()

    def ra_go_on(self):
        order = [s for s, _w in STEPS]
        i = order.index(self.ra_steps.get_visible_child_name())
        if i == len(order) - 1:
            self.settings["radios_seen"] = True
            self.save_settings()
        self.ra_pick.set_active_name(order[(i + 1) % len(order)])

    def ra_have_new(self):
        """An antenna was described, or a radio came to the list."""
        clear(self.ra_have_box)
        self.ra_have_box.append(self.an_build())
        self.ra_fill()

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
        elif step == "times":
            self.sk_fill()
        elif step == "rest":
            self.sk_fill_between()
        elif step == "connect" and usb is None:
            self.ra_fill_connect()

