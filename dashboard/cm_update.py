"""System, Settings, Version: which version this is, a newer one, and the way back. update.py does the work."""
import sys
import threading
import time

from gi.repository import GLib, Gtk

import blackbox
import feeds
import rescue
import update
from ui import L, button, clear, hbox, two_taps, vbox

DAY = 86400


class UpdatePage:
    up_found = None             # the newer version, when one was found
    up_report = None            # its key; the form keeps what was typed
    up_doing = ""               # what is going on, or what came of it

    def settings_version(self):
        self.up_box = vbox(spacing=0)
        self.show_version()
        return [L("Version", "title"), self.up_box]

    def show_version(self):
        box = getattr(self, "up_box", None)
        if not box:
            return
        if not self.up_report:
            self.up_report = self.missing_key("Settings", "wrong", "Report a problem")
        elif self.up_report.get_parent():
            self.up_report.get_parent().remove(self.up_report)
        clear(box)
        have, new, before = update.mine(), self.up_found, update.earlier()

        def row(title, sub, *keys):
            for k in keys:
                k.set_valign(Gtk.Align.CENTER)
            box.append(hbox(vbox(L(title, "head"), *([L(sub, "sm")] if sub else []), spacing=0, valign=Gtk.Align.CENTER, hexpand=True), *keys, spacing=12, cls="setting"))

        def report():
            row("Something is wrong?", "Say what happened. It opens as a request on the project's page on GitHub, for you to check and send.", self.up_report)
        if not have:
            row("This copy has no version number", "It is looked after by hand, so it is never changed from the internet.")
            report()
            return
        busy = self.up_doing.endswith("…")
        look = button("Look for a newer one", self.look_for_version, "key small")
        look.set_sensitive(not busy)
        row(f"Dashboard {have}", self.up_doing or "Your settings, tracks, marks and maps stay as they are with every update.", look)
        if new and not busy:
            go = button("Install", None, "key small accent")
            two_taps(go, "Tap again to install", self.install_version)
            row(f"New: {new['version']}", f"Of {new['date']}. The dashboard starts again after it. The version you have is kept.", go)
            box.append(L(new["words"][:1500] or "Nothing was written about it.", "sm", margin_top=10, margin_bottom=10, selectable=False))
        daily = Gtk.Switch(active=self.settings.get("look_for_updates", True), valign=Gtk.Align.CENTER)
        daily.connect("notify::active", lambda s, _p: self.keep_setting("look_for_updates", s.get_active()))
        row("Look once a day", "Asks the project's page on GitHub when there is internet. Nothing is installed without you.", daily)
        report()
        if before and before != have and not busy:
            back = button("Go back", None, "key small")
            two_taps(back, "Tap again to go back", self.version_back)
            row(f"Before: {before}", "Puts the version before in place again.", back)

    def not_now(self):
        """Why the dashboard shouldn't start again at this moment, or ""."""
        return ("while directions are given" if self.guiding else "while a track is recorded" if self.nav.recording else "while a radio sends" if self.tx or self.conn.sending() else
                "while a person overboard is marked" if self.nav.mob else "while the anchor watch is on" if self.nav.anchor else "")

    def look_for_version(self, quiet=False):
        """quiet: the daily look; only a newer version is worth a word."""
        have = update.mine()
        if not have or self.up_doing.endswith("…"):
            return
        self.up_doing = "" if quiet else "Looking…"
        self.show_version()

        def work():
            new, said = None, ""
            try:
                if not feeds.Online.ok():
                    said = "There is no internet right now."
                else:
                    new = update.newer(have)
                    said = "" if new else "This is the newest one."
            except Exception as e:
                blackbox.note("update", what="look", error=repr(e)[:200])
                said = "The project's page didn't answer. Please try again later."
            GLib.idle_add(done, new, said)

        def done(new, said):
            self.up_found, self.up_doing = new, "" if quiet else said
            self.show_version()
            if new and quiet and not self.guiding:
                self.offer(f"Dashboard {new['version']} is there.", "Look", self.open_version)
        threading.Thread(target=work, daemon=True).start()

    def open_version(self):
        self.go_page("settings")
        self.cm_set_keys["Version"].set_active(True)

    def version_job(self, words, job, after):
        """One thing at a time, away from the screen's thread. job() -> None; after: what is said when it worked."""
        why = self.not_now()
        if why:
            self.toast(f"Not {why}")
            return
        self.cx_unless_busy(lambda: self.version_job_now(words, job, after), "Go on")

    def version_job_now(self, words, job, after):
        self.up_doing = words
        self.show_version()

        def work():
            try:
                job()
                said, ok = after, True
            except Exception as e:
                sys.excepthook(*sys.exc_info())
                said, ok = f"It didn't work, and nothing was changed: {e}"[:300], False
            GLib.idle_add(done, said, ok)

        def done(said, ok):
            self.up_doing, self.up_found = said, None if ok else self.up_found
            blackbox.note("update", what=words, ok=ok, said=said[:200])
            self.show_version()
            if ok:
                if self.not_now() or self.conn.busy():      # it began meanwhile: the new one comes with the next start
                    self.toast("Installed. It is used from the next start on.")
                else:
                    self.start_again("Installed. The dashboard starts again.")
        threading.Thread(target=work, daemon=True).start()

    def install_version(self):
        new = self.up_found
        if new:
            self.version_job(f"Fetching and installing {new['version']}…", lambda: update.put_in(update.fetch(new)), f"{new['version']} is installed.")

    def version_back(self):
        self.version_job("Going back…", rescue.back, "The version before is in place again.")

    def daily_version(self):
        """Every hour: whether a day has passed since the last look."""
        if self.settings.get("look_for_updates", True) and update.mine() and time.time() - self.state.get("looked_for_update", 0) > DAY and feeds.Online.ok():
            self.set_state("looked_for_update", round(time.time()))
            self.look_for_version(quiet=True)
        return True
