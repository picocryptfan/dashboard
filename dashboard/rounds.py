"""Rounds of a dedicated receiver: it rests on one thing and hops every so often to others, so the map stays fresh. Only receivers do
this; a transceiver stays on what the user sets by hand. Whoever uses the receiver by hand comes first: the rounds wait until it is free."""
import threading
import time

from gi.repository import GLib

import radios
import schedule
import sdr_banks
import sdr_jobs
import store
import upright
from coast import navtex_hz
from ui import L, toggle_group, vbox

STAY = {"ships": 120, "aprs": 180, "aircraft": 40, "sensors": 90, "marine": 15 * 60}        # s; the forecast ends by itself
HOPS = ("ships", "aprs", "aircraft", "sensors", "marine")                   # how often: schedule.py
RESTS = [("auto", "Auto"), ("aprs", "APRS"), ("ships", "Ships"), ("aircraft", "Aircraft"), ("js8", "JS8"), ("navtex", "NAVTEX"), ("channel", "Channel")]
SAYS = {"ships": "ships", "aprs": "APRS", "aircraft": "aircraft", "sensors": "sensors", "marine": "the marine forecast", "js8": "JS8", "navtex": "NAVTEX", "channel": "your channel"}
REST_S = 180                    # the resting place gets at least this between two hops
FREE_S = 15                     # this long after the user is done with the receiver
JS8 = 14_078_000, 7_078_000     # by day, by night


class Rounds:
    """Where the receiver should be. Knows nothing of radios or the screen."""
    def __init__(self, last=None):
        self.at, self.hop, self.since, self.until = None, False, 0, None       # until: a station that is on the air at its own time
        self.last, self.empty = dict(last or {}), {}        # when each hop was last done; how often in a row nothing was heard

    def go(self, now, job, hop=False, until=None):
        self.at, self.hop, self.since, self.until = job, hop, now, until
        return job

    def next(self, now, rest, every, can, gone=False, heard=lambda job, since: True, timed=None):
        """rest: a job or None; every: {job: minutes}; can: jobs a receiver is there for; gone: the job has ended by itself.
        timed: (job, end) of a station that is on the air now: it doesn't wait, so the receiver goes there at once, except out of the middle of a forecast."""
        if timed and timed[0] in can and timed[0] != rest and self.at != timed[0] and (self.at != "marine" or gone):
            if self.hop:
                self.last[self.at] = now
            return self.go(now, timed[0], True, timed[1])
        if self.hop:
            if self.until and timed and timed[0] == self.at:
                self.until = timed[1]                       # the next station begins as this one ends
            if self.at in can and not gone and (now < self.until if self.until else now - self.since < STAY[self.at]):
                return self.at
            self.last[self.at] = now
            # where nothing is heard (no ships inland) it looks less and less often
            self.empty[self.at] = 0 if heard(self.at, self.since) else min(self.empty.get(self.at, 0) + 1, 2)
            return self.go(now, rest)
        if self.at != rest:                                 # the first time, or another resting place
            first = self.at is None
            self.go(now, rest)
            if not first:
                return rest
        elif rest and now - self.since < REST_S:
            return rest
        late = {j: (now - self.last.get(j, 0)) / (m * 60 * 2 ** self.empty.get(j, 0)) for j, m in every.items() if m and j in can and j != rest}
        j = max(late, key=late.get, default=None)
        return self.go(now, j, True) if j and late[j] >= 1 else rest


def resting(want, sea, can):
    """What it rests on: the user's choice if a receiver can do that, or what is most useful here."""
    auto = ("ships", "aprs") if sea else ("aprs", "ships")
    return next((j for j in ((want,) if want != "auto" else ()) + auto if j in can), None)


def hops(settings, want, sea):
    """{job: minutes}. On the water, resting on ships, it leaves them only for the forecast."""
    e = {j: schedule.every(settings, j) for j in HOPS}
    return {"marine": e["marine"]} if sea and want in ("auto", "ships") else e


def kind(job):
    """'listen rtlsdr 146520000 fm speaker' -> ("listen", 146520000)"""
    w = job.split()
    return (w[0], int(w[2]) if w[0] == "listen" and len(w) > 2 else None) if w else None


class RoundsKeys:
    """The part of the dashboard that makes the rounds."""
    rd, rd_ours, rd_busy, rd_started, rd_says, rd_new = None, None, 0, 0, "", True

    def rounds_on(self):
        return bool(self.settings.get("rounds_on"))

    def rounds_set(self, on):
        self.settings["rounds_on"] = on
        self.save_settings()
        self.rd = self.rd_ours = None
        self.rd_busy, self.rd_new = 0, False
        if on:
            self.rd_says = "Starting with the schedule."
            for j in ("aprs", "ships"):
                self.set_layer(j, True)
            self.rounds_tick()

    def rounds_making(self):
        """On, and the receiver is at work for them, not for the user."""
        return self.rounds_on() and self.rd_ours is not None

    def rounds_tick(self):
        """Every ten seconds. What runs is asked beside, not on the screen's thread."""
        if self.rounds_on() and not self.sdr_changing and not store.READONLY:
            threading.Thread(target=lambda: GLib.idle_add(self.rounds_go, sdr_jobs.current_job()), daemon=True).start()
        return True

    def rounds_go(self, job, now=None):
        now = now or time.time()
        if not self.rounds_on() or self.sdr_changing:
            return False
        cur = kind(job)
        if self.rd_new and cur:                             # the dashboard was restarted in the middle of a round
            if cur[0] in STAY:
                self.rd_ours = cur
            elif cur[0] == "coast" and hasattr(self, "co_rest") and (self.settings.get("rounds_rest") == "navtex" or self.rounds_timed(now, self.radios_there())):
                self.rd_ours = cur
                self.co_listen()
        self.rd_new = False
        if self.tx or self.wf.proc or cur and cur != self.rd_ours:
            self.rd = self.rd_ours = None
            self.rd_busy = now
            self.rd_says = "The schedule waits: you are using the receiver. It goes on when you stop."
            return False
        if now - self.rd_busy < FREE_S or not cur and now - self.rd_started < FREE_S:
            return False
        there, js8 = self.radios_there(), JS8[not 7 <= time.localtime(now).tm_hour < 19]
        ch = self.settings.get("rounds_channel")
        what = {**{j: ("follow", None) for j in ("ships", "aprs", "aircraft", "sensors")}, "marine": ("marine", radios.MARINE_HZ), "js8": ("follow", js8),
                **({"navtex": ("follow", navtex_hz(self.settings))} if hasattr(self, "co_rest") else {})}
        if ch:
            what["channel"] = "follow", ch["hz"]
        can, others = {}, self.settings.get("radio_others", True)
        for j, (task, hz) in what.items():                  # what a receiver here could do at all: to rest there
            r = radios.pick(task, radios.choice(self.settings, task), radios.receivers(there), hz, j if j in STAY and j != "marine" else None, others)[0]
            if r:
                can[j] = r
        if not self.rd:
            self.rd = Rounds({"marine": max((c.get("ts") or 0 for c in self.vhf_casts), default=0)})
        sea, want = self.state.get("base") == "marine", self.settings.get("rounds_rest", "auto")
        was, rest = self.rd.at, resting(want, sea, can)
        for j in (*HOPS, "navtex"):                         # the hops are for whoever the list says: a connected radio, perhaps
            if j != rest and j in what:
                r = schedule.doer(self.settings, j, there)[0]
                can.pop(j, None)
                if r in radios.SDR:
                    can[j] = r
        j = self.rd.next(now, rest, hops(self.settings, want, sea), can, cur is None and was is not None, self.rounds_heard, self.rounds_timed(now, there))
        if j is None:
            self.rd_says = "The schedule waits for a receiver: none is plugged in." if not can else "Nothing to do: choose something to rest on."
        elif j != was or cur is None:
            self.rounds_start(j, can[j], js8 if j == "js8" else ch, sea, now)
        return False

    def rounds_timed(self, now, there):
        """("navtex", end) while a station in range is on the air at its time, and a receiver here is the one for it."""
        if schedule.doer(self.settings, "navtex", there)[0] not in radios.SDR:
            return None
        v = next((v for v in schedule.coming(self.settings, "navtex", now, self.home(), hours=1) if v["start"] <= now < v["end"] - 60), None)
        return v and ("navtex", v["end"])

    def rounds_start(self, j, dev, tune, sea, now):
        self.rd_started = now
        self.rd_says = f"Scheduled: {'now' if self.rd.hop else 'resting on'} {SAYS[j]}, with the {radios.named(dev)}."
        self.rd_ours = ("listen", tune["hz"] if j == "channel" else tune) if j in ("channel", "js8") else ("coast" if j == "navtex" else j, None)

        def done(ok, msg):
            if not ok:
                self.rd_says = f"Couldn't start {SAYS[j]}: {msg}"
        if j == "channel":
            self.sdr_listen(tune["hz"], tune["mode"], tune.get("bw"), name=tune.get("name"), dev=dev)
        elif j == "js8":
            cmd = sdr_jobs.listen_cmd(dev, tune, "usb", sdr_banks.DEFAULT_BW["usb"], 0, self.rx_opts(), "apps")
            self.sdr_start_unit(cmd, f"listen {dev} {tune} usb apps", done)
        elif j == "navtex":
            self.co_rest(dev, done)
        elif j == "marine":
            self.marine_start(dev, done, 7 if sea else None)
        else:
            self.run_sdr([j, dev], lambda r: done(r.returncode == 0, r.stdout.strip()))

    def rounds_heard(self, job, since):
        if job == "ships":
            return self.ships.local_last > since
        if job == "aprs":
            return any(s["ts"] > since and s.get("via") == "RF" for s in list(self.aprs.stations.values()))
        return True

    # ------------------------------------------------------------------ the choices
    def rounds_choices(self):
        """Where it rests. How often it goes to the others is in the list of scheduled frequencies."""
        s = self.settings
        self.rounds_note = L("", "sm")
        self.rounds_rest_box = vbox(upright.Columns(L("Rests on", "body", wrap=False, hexpand=True), upright.SideList(toggle_group(RESTS, s.get("rounds_rest", "auto"), self.on_rounds_rest)),
                                                         spacing=14, phone_only=True, narrow=6),
                                    self.rounds_note, spacing=6)
        self.rounds_words()
        return self.rounds_rest_box

    def on_rounds_rest(self, rest):
        if not rest:
            return
        if rest == "channel":                               # the one that is set under Listen now
            try:
                hz = int(round(float(self.ls_freq.get_text().replace(",", ".")) * 1e6))
            except ValueError:
                self.toast("Set the channel under Listen first.")
                hz = 156_800_000
            self.settings["rounds_channel"] = {"hz": hz, "mode": sdr_banks.MODES[self.ls_mod.get_selected()]}
        self.settings["rounds_rest"] = rest
        self.save_settings()
        self.rounds_words()

    def rounds_words(self):
        rest, ch = self.settings.get("rounds_rest", "auto"), self.settings.get("rounds_channel") or {}
        self.rounds_note.set_text({
            "auto": "APRS on land. With the marine map open: ships, left only for the forecast.",
            "js8": "JS8Call has to be open, with SDR Audio as its input. Takes the HackRF or the Malachite.",
            "navtex": f"Written warnings and forecasts for ships, on {navtex_hz(self.settings) / 1000:g} kHz. The RTL stick doesn't hear that. They are kept under Weather, Coast radio.",
            "channel": f"{ch.get('hz', 0) / 1e6:.4f} MHz {ch.get('mode', '').upper()}: to change it, set another under Listen and tap Channel again.",
        }.get(rest, "The receiver goes back there after every hop."))
