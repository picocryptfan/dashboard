"""Long trip mode: everything that matters goes on (position, track, directions, alarms, marks), on as little power as possible.

The screen is the largest user: it is dimmed, and dark after a minute without a touch. It comes on for a touch, for anything
the tablet has to say, and for alarms. The map moves in steps, the GPS reports once a second instead of five times, nothing is
fetched, and on request Wi-Fi is off. When the mode ends, everything is as it was before."""
import subprocess
import threading
import time

from gi.repository import GLib

import blackbox
import desk
from ui import steady

LIGHT = 35                      # percent
DARK_S = 60                     # without a touch
SAY_S = 20                      # so long the screen stays on for something that is said
ASKING = ("aircraft", "ships", "aprs", "radar", "lightning", "wxmap", "pota", "psk", "muf", "seamark", "sats")      # they ask the internet or a receiver, or move
TIMERS = ("map-around.timer", "reports.timer")


def run(*a):
    try:
        return subprocess.run(a, capture_output=True, text=True, timeout=15).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


class SaverPage:
    saver = False
    dark = False                # the screen is off
    darkens = True              # it can be switched off from here
    dark_at = shown_until = 0.0
    touched_at = 0.0

    def start_saver(self):
        self.touched_at = time.monotonic()
        self.speaker.when_said = lambda: GLib.idle_add(lambda: self.saver_show(SAY_S) and False)
        if self.state.get("saver") and not self.testing:
            self.set_saver(True, again=True)
        GLib.timeout_add(1000, steady(self.tick_saver))

    def set_saver(self, on, again=False):
        """again: it was on when the dashboard ended; what to go back to is known already."""
        if on == self.saver:
            return
        self.saver = on
        self.touched_at = time.monotonic()
        if on:
            if not again:
                self.state["saver_was"] = {"light": None if self.testing else desk.light(), "layers": [k for k in ASKING if self.layers.get(k)],
                                           "wifi": not self.testing and "enabled" in run("nmcli", "radio", "wifi")}
            for k in ASKING:
                if self.layers.get(k):
                    self.set_layer(k, False)
            work = self.saver_begins
        else:
            if self.dark:
                self.saver_show(5)
            for k in (self.state.get("saver_was") or {}).get("layers", ()):
                self.set_layer(k, True)
            work = self.saver_ends
        self.set_state("saver", on)
        self.map.glide.stop()
        self.map.queue_draw()
        if not self.testing:
            threading.Thread(target=work, args=(dict(self.state.get("saver_was") or {}), bool(self.state.get("saver_wifi"))), daemon=True).start()
        self.darkens = desk.can_darken()
        self.toast(("Long trip mode: the screen goes dark after a minute; touch it to see the map" if self.darkens else "Long trip mode: the screen is dimmed") if on else "Long trip mode is off")
        self.refresh_topbar()

    @staticmethod
    def saver_begins(_was, no_wifi):
        desk.set_light(LIGHT)
        run("systemctl", "--user", "stop", *TIMERS)
        if no_wifi:
            run("nmcli", "radio", "wifi", "off")

    @staticmethod
    def saver_ends(was, _no_wifi):
        desk.screen(True)
        desk.set_light(was.get("light") or 70)
        run("systemctl", "--user", "start", *TIMERS)
        if was.get("wifi"):
            run("nmcli", "radio", "wifi", "on")

    # ------------------------------------------------------------------ the screen
    def saver_touch(self):
        self.touched_at = time.monotonic()

    def tick_saver(self):
        if not self.saver:
            return True
        now = time.monotonic()
        alarm = self.alarm_bar.get_visible() or self.area_banner.get_visible() or bool(self.nav.mob) or bool(getattr(self, "cx_sos_rings", 0))
        if self.dark:
            if alarm:
                self.saver_show(60)
        elif self.darkens and not alarm and now - self.touched_at > DARK_S and now > self.shown_until:
            self.saver_dark()
        return True

    def saver_dark(self):
        self.dark, self.dark_at = True, time.monotonic()
        blackbox.note("screen", on=False)
        self.map.glide.stop()
        if not self.testing:
            threading.Thread(target=desk.screen, args=(False,), daemon=True).start()

        def seen(_w, _clock):
            """The desktop asks for no pictures while the screen is off: when it does again, somebody has touched it."""
            if self.dark and time.monotonic() - self.dark_at > 3:
                self.saver_touch()
                self.saver_lit()
            return self.dark
        self.map.add_tick_callback(seen)

    def saver_lit(self):
        self.dark = False
        blackbox.note("screen", on=True, after=round(time.monotonic() - self.dark_at))
        if self.follow and self.shown:
            self.map.set_center(*self.shown[:2])
        self.map.queue_draw()

    def saver_show(self, seconds):
        """Something wants to be seen."""
        self.shown_until = max(self.shown_until, time.monotonic() + seconds)
        if self.dark:
            self.saver_lit()
            if not self.testing:
                threading.Thread(target=desk.screen, args=(True,), daemon=True).start()
