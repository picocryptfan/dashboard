"""What a person sees of the scheduled frequencies (schedule.py, visits.py, rounds.py, tips.py): the list with a radio for each line, where the radios wait in
between, the question when a radio is connected for the first time, and the antennas with their ranges."""
import time

from gi.repository import Adw, GLib, Gtk, Pango

import radios
import schedule
import tips
import wxgrid
from cm_radio import block
from ui import L, button, clear, dropdown, hbox, keyboard_on_focus, toggle_group, vbox
from upright import Columns, SideList, soft, widths
from visits import FIRST, VisitsKeys, mhz

BECOMES = {"marine": "Recorded and written down. What was clearly heard is drawn on the map by region, also without internet.",
           "navtex": "Written down, message by message, under Weather, Coast radio. Forecasts in it are drawn on the map by region. A new warning is told on any page.",
           "aprs": "Stations, objects and their weather go onto the map.", "ships": "Ships go onto the map, and near ones into the warnings.",
           "aircraft": "Aircraft go onto the map.", "sensors": "Thermometers and other sensors nearby, under Radio, Decode.",
           "voice": "The transceiver goes there and you listen. It isn't written down.", "js8": "Stations and messages through JS8Call.",
           "ft8": "Stations heard through WSJT-X, on the map and the band page.", "wwv": "The numbers for radio conditions, read out at 18 minutes past."}


REPORTS = [(7, "1 week"), (14, "2 weeks"), (30, "1 month"), (90, "3 months")]


def when_words(o, now):
    v = o["next"]
    if o["state"] in ("off", "far", "parked"):
        return {"off": "Off", "far": "Not here", "parked": "All the time"}[o["state"]]
    if not v or o["state"] == "none":
        return "–"
    return "Now" if v["start"] <= now else time.strftime("%H:%M", time.localtime(v["start"]))


class SchedulePage(VisitsKeys):
    sk_kind = sk_shows = sk_told = None         # the line that is chosen; what the page shows of it, and of the radios

    def sk_build(self):
        """The list, and what belongs to the line that was touched."""
        self.sk_rows, self.sk_lines, self.sk_what = {}, vbox(spacing=0), vbox(spacing=10)
        for kind, name in schedule.KINDS:
            parts = [L(name, "body", wrap=False, ellipsize=3, hexpand=True), L("", "num s", wrap=False, xalign=1, width_request=84), L("", "num s", wrap=False, xalign=1, width_request=70),
                     L("", "body", wrap=False, ellipsize=3, width_request=112)]
            told = hbox(*parts[1:], spacing=14)
            row = Gtk.Button(child=Columns(parts[0], told, spacing=14, phone_only=True, narrow=0, margin_start=10, margin_end=10), css_classes=["near-row"])
            row.connect("clicked", lambda _b, kind=kind: self.sk_choose(kind, True))
            row.parts = parts
            self.sk_rows[kind] = row
            self.sk_lines.append(row)
        self.sk_none = L("", "sm")

        def pick(words, choices, now, change):
            ids = [c[0] for c in choices]
            d = dropdown([c[1] for c in choices], ids.index(now) if now in ids else 0, lambda i: change(ids[i]))
            d.set_valign(Gtk.Align.CENTER)
            widths(d, 130, -1)
            return hbox(soft(L(words, "body", wrap=False, hexpand=True)), d, spacing=10, hexpand=True)
        ahead = pick("Internet forecast saved ahead", wxgrid.DAYS, self.settings.get("wx_days", 2), self.set_wx_days)
        ahead.set_tooltip_text("After it ends, the weather map shows what the radios heard")
        kept = pick("Radio reports kept", REPORTS, self.settings.get("report_days", 14), self.on_report_days)
        left = vbox(self.sk_lines, self.sk_none, spacing=6, hexpand=True)
        self.sk_lines.add_css_class("tight")
        right = vbox(self.sk_what, Gtk.Box(vexpand=True), ahead, kept, spacing=6)
        widths(right, 420, -1)
        return Columns(left, right, spacing=36)

    def on_report_days(self, days):
        self.settings["report_days"] = days             # read by the programs that write the reports (store.report_days)
        self.save_settings()

    def sk_last(self):
        """{kind: when it was last there}, by whichever radio."""
        out = self.vs_last()
        for kind, t in (self.rd.last if self.rd else {}).items():
            out[kind] = max(out.get(kind, 0), t)
        return out

    def sk_fill(self):
        """What is due next, and who does it now."""
        if not hasattr(self, "conn"):
            return
        now, there = time.time(), self.radios_there()
        self.sk_seen = {o["kind"]: o for o in schedule.overview(self.settings, there, now, self.home(), self.sk_last(), self.vs_parked())}
        rig = "rig" in there
        for kind, o in self.sk_seen.items():
            row = self.sk_rows[kind]
            _name, hz, when, who = row.parts
            hz.set_text(mhz(o["hz"]).replace(" MHz", "") if o["hz"] else "")
            when.set_text(when_words(o, now))
            who.set_text("" if o["state"] in ("off", "far") else radios.named(o["radio"]) if o["radio"] else "No radio")
            quiet = o["state"] in ("off", "far", "none")
            for w in row.parts:
                (w.add_css_class if quiet else w.remove_css_class)("quiet")
            row.set_visible(kind not in schedule.SHORTWAVE or rig or bool(self.settings.get("rig_seen")))
        self.sk_none.set_text(self.vs_words() or ("" if there else "No radio is connected now. These are the times there would be."))
        shown = [k for k, r in self.sk_rows.items() if r.get_visible()]
        self.sk_choose(self.sk_kind if self.sk_kind in shown else shown[0])

    def sk_choose(self, kind, touched=False):
        self.sk_kind = kind
        for k, row in self.sk_rows.items():
            (row.add_css_class if k == kind else row.remove_css_class)("chosen")
        self.sk_fill_line(self.sk_seen[kind])
        if touched:
            import upright
            upright.see(self.sk_what)

    def sk_fill_line(self, o):
        """How often, which radio, which one otherwise, and what becomes of it."""
        kind, s = o["kind"], schedule.line(self.settings, o["kind"])
        there = self.radios_there()
        who = [r for r in schedule.who(kind)]
        trip, why = self.vs_trip, self.sk_reason(o)
        best = radios.recommend(self.settings, [r for r, why in schedule.able(self.settings, kind, there).items() if not why], schedule.frequency(self.settings, kind) or 0)[0]

        shows = kind, dict(s), o["every"], o["radio"], o["state"], why, best, tuple(who), trip and trip["stage"], bool(o["next"])
        if shows == self.sk_shows:              # looked at every few seconds: an open list or a finger on a key must not lose its widget
            return
        self.sk_shows = shows
        clear(self.sk_what)

        def pick(words, choices, now_, key):
            ids = [c[0] for c in choices]
            d = dropdown([c[1] for c in choices], ids.index(now_) if now_ in ids else 0, lambda i: self.sk_set(kind, **{key: ids[i]}))
            d.set_valign(Gtk.Align.CENTER)
            widths(d, 220, -1)
            return hbox(soft(L(words, "body", wrap=False, hexpand=True)), d, spacing=12)
        self.sk_what.append(L(o["name"], "head"))
        often = toggle_group([(str(m), w) for m, w in schedule.CHOICES[kind]], str(o["every"]), lambda m: m and self.sk_set(kind, every=int(m)))
        self.sk_what.append(SideList(often) if len(schedule.CHOICES[kind]) > 4 else often)
        if kind not in schedule.SHORTWAVE:
            self.sk_what.append(pick("Radio", [("auto", f"Auto: {radios.named(best)}" if best else "Auto")] + [(r, radios.named(r)) for r in who], s.get("radio", "auto"), "radio"))
            if s.get("radio", "auto") != "auto":
                self.sk_what.append(pick("If it isn't there", [("auto", "Any that can"), ("none", "Nobody")] + [(r, radios.named(r)) for r in who if r != s["radio"]], s.get("other", "auto"), "other"))
        self.sk_what.append(L(why, "sm"))
        self.sk_what.append(L(BECOMES[kind], "sm"))
        k = next((int(o["radio"][2:]) for _ in (1,) if (o["radio"] or "") in radios.connected and o["state"] == "due"), None)
        if trip and trip["stage"] == "there":
            self.sk_what.append(hbox(button("Back now", self.vs_end_now, "key main"), spacing=8))
        elif k and kind in self.vs_kinds(k, self.conn.radios.get(k)) and not trip:
            self.sk_what.append(hbox(button("Fetch it now", lambda: self.vs_fetch_now(k, self.conn.radios[k], kind), "key"), spacing=8))
        elif kind in schedule.SHORTWAVE and "rig" in there and o["next"]:
            v = next((t for t in tips.coming(time.time(), self.home(), [schedule.TIPS.get(kind, kind)], True) if t["start"] == o["next"]["start"]), None)
            if v:
                self.sk_what.append(hbox(button("Go there", lambda: self.tips_go(v), "key"), spacing=8))

    def sk_reason(self, o):
        if o["state"] == "far":
            return "No station with this is in range here, as far as the lists know."
        if o["state"] == "parked":
            return f"{radios.The(o['radio'])} hears it all the time, so nobody else goes there."
        if not o["radio"]:
            return o["why"]
        r = o["radio"]
        words = f"{radios.The(r)}: {o['why']}." if not o["why"].endswith(".") else o["why"]
        free = r == "rig" and "It is suggested at the right time." or r in radios.SDR and not self.rounds_on() and f"It isn't on: choose Scheduled for {radios.the(r)} under In between."
        x = self.conn.radios.get(int(r[2:])) if r in radios.connected else None
        if x and not (self.vs_set(x) or FIRST)["on"]:
            free = f"It isn't on: {radios.the(r)} may not leave by itself. That is under In between."
        elif x:
            why = self.vs_blocked(int(r[2:]), x, time.time())
            free = why and f"It waits: {why}."
        return words[:1].upper() + words[1:] + (f" {free}" if free and o["every"] else "")

    def sk_set(self, kind, **some):
        schedule.choose(self.settings, kind, **some)
        self.save_settings()
        self.rd = None if self.rd and self.rd.hop is False else self.rd         # the rounds look at the list anew
        GLib.idle_add(lambda: self.sk_fill() and False)         # not while the key that was touched is still at work

    def vs_fetch_now(self, k, r, kind):
        """A finger asked for it: a short notice, and off."""
        now = time.time()
        v = next((v for v in schedule.coming(self.settings, kind, now, self.home(), 0, f"cx{k}", 24)), None)
        if v and not self.vs_trip:
            self.vs_notice(k, r, [{**v, "start": now, "end": now + schedule.STAY_S[kind]}], now, 5)

    # ------------------------------------------------------------------ asked once for each kind of radio
    def vs_question(self, k, r):
        self.vs_later.add(r.found.key)          # closed without an answer: asked again after the next start
        name, some = r.about.get("name") or r.found.name, {}
        d = Adw.AlertDialog(heading=f"May {name} fetch the weather?", body="It leaves its frequency for some minutes at these times, and comes back. It tells you before, and you can cancel. "
                            "It only listens. If its volume is up, you hear it.")
        box = vbox(spacing=12)
        for kind in self.vs_kinds(k, r):
            often = toggle_group([(str(m), w) for m, w in schedule.CHOICES[kind] if m not in (15, 30)], str(schedule.every(self.settings, kind, f"cx{k}")),
                                 lambda m, kind=kind: m and some.update({kind: int(m)}))
            often.set_valign(Gtk.Align.CENTER)
            box.append(Columns(soft(L(schedule.NAMES[kind], "body", wrap=False, hexpand=True)), often, spacing=16, phone_only=True, narrow=6))
        widths(box, 600, -1)
        d.set_extra_child(box)
        d.set_prefer_wide_layout(True)
        d.add_response("no", "No")
        d.add_response("yes", "Yes, fetch it")
        d.set_response_appearance("yes", Adw.ResponseAppearance.SUGGESTED)
        d.set_close_response("later")
        d.connect("response", lambda _d, a: a in ("yes", "no") and self.vs_answer(k, r, a == "yes", some))
        d.present(self.win)
        return d

    def vs_answer(self, k, r, yes, some):
        for kind, m in some.items() if yes else ():
            schedule.choose(self.settings, kind, every=m)
        self.vs_choose(r, on=yes)
        self.vs_show()
        self.toast("You find this under Radio, Radios, Scheduled frequencies." if yes else "It stays where it is. You can change that under Radio, Radios, In between.")

    def vs_show(self):
        """Something began or ended."""
        for p in self.cx_pages.values():
            if p.radio.state and p.shape:
                p.say()
        if hasattr(self, "ra_steps") and self.ra_steps.get_visible_child_name() == "times":
            self.sk_fill()

    # ------------------------------------------------------------------ in between
    def sk_between(self):
        """Where each radio is while nothing is due, and whether it may leave by itself."""
        self.sk_radios = vbox(spacing=14, hexpand=True)
        now = vbox(L("The receiver now", "body", wrap=False), SideList(self.sdr_job), self.sdr_job_lbl, self.rounds_rest_box, spacing=10, hexpand=True)
        self.sdr_job.set_halign(Gtk.Align.START)
        self.rounds_rest_box.set_margin_top(18)
        return Columns(block("Receivers of this device", now, hexpand=True), block("Connected radios", self.sk_radios, hexpand=True), spacing=48, homogeneous=True)

    def sk_fill_between(self):
        some = list(self.conn.radios.items()) if hasattr(self, "conn") else []
        shows = [(k, r.found.key, radios.named(f"cx{k}"), self.vs_can(k, r), dict(self.vs_set(r) or {}), r.state.get("hz"), r.state.get("mode")) for k, r in some], self.rig.freq is not None, dict(self.settings.get("tips") or {})
        if shows == self.sk_told:
            return
        self.sk_told = shows
        clear(self.sk_radios)

        def switch(on, change):
            w = Gtk.Switch(active=on, valign=Gtk.Align.CENTER)
            w.connect("notify::active", lambda w, _p: change(w.get_active()))
            return w

        def row(words, w):
            w.set_valign(Gtk.Align.CENTER)
            return Columns(soft(L(words, "body", wrap=False, hexpand=True)), w, spacing=14, phone_only=True, narrow=6)
        for k, r in some:
            able, s, hz = self.vs_can(k, r), self.vs_set(r) or FIRST, r.state.get("hz")
            name = radios.named(f"cx{k}")
            if not able:
                self.sk_radios.append(vbox(L(name, "head", wrap=False), L("It can't fetch anything now: for that it has to be tuned from here, give its sound to this device, and hear there with its antenna.", "sm"), spacing=0))
                continue
            always = s.get("back") or ([hz, r.state.get("mode")] if hz else None)
            box = vbox(hbox(vbox(soft(L(name, "head", wrap=False)), L("May leave by itself for what is due. It says so before.", "sm"), spacing=0, hexpand=True),
                            switch(s["on"], lambda on, r=r: self.vs_choose(r, on=on)), spacing=12), spacing=8)
            if always:
                box.append(row("Then it goes back to", toggle_group([("was", "Where it was"), ("always", mhz(always[0]))], "always" if s.get("back") else "was",
                                                                     lambda w, r=r, a=always: w and self.vs_choose(r, back=list(a) if w == "always" else None))))
            box.append(row("When", toggle_group([("always", "Always"), ("offline", "Without internet")], "offline" if s.get("offline") else "always",
                                                 lambda w, r=r: w and self.vs_choose(r, offline=w == "offline"))))
            self.sk_radios.append(box)
        if self.rig.freq is not None or self.settings.get("rig_seen"):
            s = self.settings.get("tips") or {}
            self.sk_radios.append(vbox(L("Transceiver", "head", wrap=False), hbox(soft(L("Suggest what is worth a visit", "body", wrap=False, hexpand=True)), switch(s.get("on", True), lambda on: self.on_tip_set("on", on)), spacing=12),
                                       hbox(soft(L("It may go there by itself", "body", wrap=False, hexpand=True)), switch(s.get("auto", False), lambda on: self.on_tip_set("auto", on)), spacing=12), spacing=8))
        if not self.sk_radios.get_first_child():
            self.sk_radios.append(L("None is connected. Radios come here once they are under Connect.", "sm"))
        else:
            self.sk_radios.append(L("None leaves within ten minutes after somebody talked with it, or two after a turn of its knob. Volume and squelch stay as they are.", "sm"))

    def on_tip_set(self, key, on):
        self.settings.setdefault("tips", {})[key] = on
        self.save_settings()

    # ------------------------------------------------------------------ antennas
    def an_build(self):
        """A row for each radio: which antenna is on it. Below them the user's own antennas are described."""
        self.ra_states, all_ = {}, {**radios.NAMES, **radios.connected}
        kinds = radios.antennas(self.settings)
        ids = [a[0] for a in kinds]
        box = vbox(spacing=14 if len(all_) <= 6 else 6, hexpand=True)
        for r, name in all_.items():
            state = self.ra_states[r] = L("", "sm", wrap=False, ellipsize=Pango.EllipsizeMode.END)
            now = radios.antenna(self.settings, r)[0]
            pick = dropdown([a[1] for a in kinds], ids.index(now) if now in ids else 0, lambda i, r=r: self.on_antenna(r, ids[i]))
            pick.set_valign(Gtk.Align.CENTER)
            widths(pick, 280, -1)
            box.append(Columns(vbox(L(name, "head", wrap=False), state, spacing=0, hexpand=True), pick, spacing=14, phone_only=True, narrow=6))
        mine = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, max_children_per_line=4, column_spacing=8, row_spacing=8, homogeneous=False)
        for i, name, _ranges in kinds[len(radios.ANTENNAS):]:
            mine.append(button(name, lambda i=i: self.an_edit(i), "key"))
        mine.append(button("Describe an antenna", lambda: self.an_edit(None), "key"))
        box.append(mine)
        return box

    def on_antenna(self, r, kind):
        self.settings.setdefault("antennas", {}).setdefault(r, {})["kind"] = kind
        self.save_settings()
        self.ra_fill()

    def an_edit(self, which):
        """Its name, and up to four ranges it was made for."""
        a = next((a for a in self.settings.get("my_antennas") or [] if a["id"] == which), {"name": "", "ranges": []})
        name = keyboard_on_focus(Gtk.Entry(text=a["name"], placeholder_text="Name, e.g. whip on the roof", hexpand=True), self)
        rows, box = [], vbox(name, spacing=10)
        for n in range(radios.MOST):
            had = a["ranges"][n] if n < len(a["ranges"]) else ("", "")
            ends = [keyboard_on_focus(Gtk.Entry(text=f"{x:g}" if x != "" else "", placeholder_text=hint, input_purpose=Gtk.InputPurpose.NUMBER, max_width_chars=8, width_chars=8, hexpand=True), self)
                    for x, hint in zip(had, ("from", "to"))]
            rows.append(ends)
            box.append(hbox(*ends, L("MHz", "unit", wrap=False), spacing=8))
        d = Adw.AlertDialog(heading="Antenna", body="The frequencies it was made for. Dashboard then chooses the right radio, and sends none where its antenna is deaf.")
        d.set_extra_child(box)
        d.add_response("cancel", "Cancel")
        if which:
            d.add_response("delete", "Delete")
            d.set_response_appearance("delete", Adw.ResponseAppearance.DESTRUCTIVE)
        d.add_response("save", "Save")
        d.set_response_appearance("save", Adw.ResponseAppearance.SUGGESTED)
        d.set_close_response("cancel")
        d.connect("response", lambda _d, what: self.an_done(which, what, name.get_text(), [[e.get_text() for e in ends] for ends in rows]))
        d.present(self.win)
        return d

    def an_done(self, which, what, name, typed):
        if what == "delete":
            radios.drop_antenna(self.settings, which)
        elif what == "save":
            ranges, wrong = [], False
            for ends in typed:
                if not any(e.strip() for e in ends):
                    continue
                try:
                    lo, hi = (float(e.replace(",", ".")) for e in ends)
                    ranges.append((min(lo, hi), max(lo, hi)))
                except ValueError:
                    wrong = True
            if wrong or not radios.good(ranges):
                self.toast("Both ends of a range are needed, in MHz: from 144 to 148, for example.")
                if not radios.good(ranges):
                    return
            radios.keep_antenna(self.settings, name or f"{ranges[0][0]:g} to {ranges[0][1]:g} MHz", ranges, which)
        else:
            return
        self.save_settings()
        self.ra_have_new()
