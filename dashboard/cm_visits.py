"""What a person sees of the scheduled frequencies (visits.py): the question when a radio is connected for the first time, and the page under Radio, Radios."""
import time

from gi.repository import Adw, GLib, Gtk

import radios
from cm_radio import block
from ui import L, button, clear, hbox, toggle_group, vbox
from upright import Columns, soft, widths
from visits import EVERY, FIRST, KINDS, VisitsKeys, mhz


class VisitsPage(VisitsKeys):
    vs_page = None                              # the radio whose choices the page shows

    def vs_rows(self, k, r, choose):
        """What is fetched, how often, and where the radio goes afterwards. choose(name=value) is told of every touch."""
        s, kinds, out = self.vs_set(r) or FIRST, self.vs_kinds(k, r), []

        def row(words, pick):
            pick.set_valign(Gtk.Align.CENTER)
            out.append(Columns(soft(L(words, "body", wrap=False, hexpand=True)), pick, spacing=16, phone_only=True, narrow=6))
        for kind, name in KINDS:
            if kind in kinds:
                row(name, toggle_group([(str(m), w) for m, w in EVERY[kind]], str(s[kind]), lambda m, kind=kind: m and choose(**{kind: int(m)})))
        hz, mode = r.state.get("hz"), r.state.get("mode")
        always = s.get("back") or ([hz, mode] if hz else None)
        if always:
            row("Then it goes back to", toggle_group([("was", "Where it was"), ("always", mhz(always[0]))], "always" if s.get("back") else "was",
                                                     lambda w: w and choose(back=list(always) if w == "always" else None)))
        row("When", toggle_group([("always", "Always"), ("offline", "Only without internet")], "offline" if s.get("offline") else "always", lambda w: w and choose(offline=w == "offline")))
        return out

    # ------------------------------------------------------------------ asked once for each kind of radio
    def vs_question(self, k, r):
        self.vs_later.add(r.found.key)          # closed without an answer: asked again after the next start
        name, some = r.about.get("name") or r.found.name, {}
        d = Adw.AlertDialog(heading=f"May {name} fetch the weather?", body="It leaves its frequency for some minutes at these times, and comes back. It tells you before, and you can cancel. "
                            "It only listens. If its volume is up, you hear the visit.")
        box = vbox(*self.vs_rows(k, r, some.update), spacing=12)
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
        self.vs_choose(r, on=yes, **some)
        self.vs_fill()
        self.toast("You find this under Radio, Radios, Scheduled frequencies." if yes else "It stays where it is. You can change that under Radio, Radios, Scheduled frequencies.")

    # ------------------------------------------------------------------ the page
    def vs_show(self):
        """Something began or ended."""
        for p in self.cx_pages.values():
            if p.radio.state and p.shape:
                p.say()
        if hasattr(self, "ra_steps") and self.ra_steps.get_visible_child_name() == "visits":
            self.vs_fill()

    def vs_fill(self):
        clear(self.ra_visits)
        able = [(k, r) for k, r in self.conn.radios.items() if self.vs_kinds(k, r)] if hasattr(self, "conn") else []
        if not able:
            self.ra_visits.append(L("No connected radio can do this now. It takes one that is tuned from here, gives its sound to this device, and hears marine VHF in FM or 518 kHz in USB. "
                                    "Connect one under Connect." if self.vs_in_range() else "No marine forecast on VHF and no NAVTEX station is in range here.", "body"))
            return
        k, r = next((x for x in able if x[0] == self.vs_page), able[0])
        s = self.vs_set(r) or FIRST
        left = vbox(spacing=12)
        if len(able) > 1:
            left.append(toggle_group([(str(n), radios.named(f"cx{n}")) for n, _r in able], str(k), lambda n: n and self.vs_turn_to(int(n))))
        sw = Gtk.Switch(active=s["on"], valign=Gtk.Align.CENTER)
        sw.connect("notify::active", lambda w, _p: self.vs_changed(r, on=w.get_active()))
        left.append(hbox(soft(L(f"{radios.named(f'cx{k}')} fetches the weather", "head", wrap=False, hexpand=True)), sw, spacing=12))
        for w in self.vs_rows(k, r, lambda **some: self.vs_changed(r, **some)):
            left.append(w)
        far = [w for kind, w in (("marine", "marine forecast on VHF"), ("navtex", "NAVTEX station")) if kind not in self.vs_in_range()]
        if far:
            left.append(L(f"There is no {far[0]} in range here.", "sm"))
        left.append(L("It isn't sent away within ten minutes after somebody talked with it, or two after a turn of its knob. Its volume and squelch stay as they are.", "sm"))
        widths(left, 660, -1)
        now, right = time.time(), vbox(spacing=8)
        words = self.vs_words(k)
        if words:
            right.append(L(words, "body"))
            if self.vs_trip["stage"] == "there":
                right.append(hbox(button("Back now", self.vs_end_now, "key main"), spacing=8))
        plan = self.vs_coming(k, r, now)
        for v in plan[:6]:
            when = "Now" if v["start"] <= now else time.strftime("%H:%M", time.localtime(v["start"]))
            right.append(hbox(L(when, "num s", wrap=False, width_request=58), L(v["name"][:1].upper() + v["name"][1:], "body", wrap=False, ellipsize=3, hexpand=True),
                              L(mhz(v["hz"] + (1000 if v["kind"] == "navtex" else 0)), "num s", wrap=False), spacing=10))
        if not plan:
            right.append(L("Nothing is chosen, or no station is in range.", "sm"))
        elif not self.vs_trip:
            why = self.vs_blocked(k, r, now)
            right.append(L("Off: these are the times there would be." if not s["on"] else f"It waits: {why}." if why else "Only when there is no internet." if s.get("offline") else "", "sm"))
            if "marine" in [v["kind"] for v in plan] and not r.sending:
                right.append(hbox(button("Fetch the forecast now", lambda: self.vs_fetch_now(k, r), "key"), spacing=8))
        self.ra_visits.append(Columns(left, block("Coming up", right, hexpand=True), spacing=40))

    def vs_turn_to(self, k):
        self.vs_page = k
        GLib.idle_add(lambda: self.vs_fill() and False)

    def vs_changed(self, r, **some):
        self.vs_choose(r, **some)
        GLib.idle_add(lambda: self.vs_fill() and False)         # not while the key that was touched is still at work

    def vs_fetch_now(self, k, r):
        """A finger asked for it: a short notice, and off."""
        now = time.time()
        v = next((v for v in self.vs_coming(k, r, now) if v["kind"] == "marine"), None)
        if v and not self.vs_trip:
            self.vs_notice(k, r, {**v, "start": now, "end": now + v["end"] - v["start"]}, now, 5)
