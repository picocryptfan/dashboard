"""The camera: the dashcam (dashcam.py) with its page, and photos of marked places."""
import os
import subprocess
import sys
import threading
import time

from gi.repository import Gdk, GLib, Gtk

import dashcam
import radio
from icons import sym
from ui import L, button, clear, hbox, spawn, steady, toggle_group, two_taps, vbox

PHOTOS = os.path.expanduser("~/Pictures/Marked places")
SLOW = 3.0              # m/s: from here on we are driving
STAND_S = 300           # so long after we stopped it goes on
NONE = "No camera found. It may be switched off in the device's start-up settings (BIOS), or plug in a USB camera."


class CamPage:
    def start_cam(self):
        self.cam = dashcam.Dashcam(folder=os.path.join(os.environ["TD_TOUR"], "cam") if self.testing else dashcam.FOLDER,
                                   note=self.cam_note, now=dashcam.NOW + (".test.jpg" if self.testing else ""))
        self.cam_bumps = dashcam.Bumps()
        self.cam_list, self.cam_busy, self.cam_byhand = [], False, None         # by hand: True on, False off, until the next stop
        self.cam_moved = self.cam_looked = -1e9
        self.cam_seen = None
        self.cam_look()
        GLib.timeout_add(1000, steady(self.tick_cam))

    @staticmethod
    def cam_note(kind, **what):
        import blackbox
        blackbox.note(kind, **what)

    def cam_look(self):
        """Which cameras there are now."""
        self.cam_looked = time.monotonic()
        self.cam_list = dashcam.cameras()

    def cam_dev(self):
        want = self.state.get("cam_dev")
        return want if want in (d for d, _ in self.cam_list) else dashcam.road_side(self.cam_list)

    def end_cam(self):
        if hasattr(self, "cam"):
            self.cam.stop()

    # ------------------------------------------------------------------ by itself
    def cam_wanted(self, now):
        """Whether it should be recording now."""
        moving = (self.speed or 0) > SLOW and not self.gps_lost and not self.sim
        if moving:
            self.cam_moved = now
        driving = now - self.cam_moved < STAND_S
        if not driving:
            if self.cam_byhand is False:
                self.cam_byhand = None                  # switched off for that trip only
            if self.cam_byhand is None:
                return False
        if self.cam_byhand is not None:
            return self.cam_byhand
        return {"off": False, "plugged": not self.on_battery, "always": True}[self.state.get("cam_when", "plugged")]

    def cam_light(self):
        """Which of dashcam.LOOKS is right now. By the sun, not by the colours chosen for the map."""
        night = self.me and radio.sun_elevation(*self.me, *radio.sun_position()) < -4
        how = self.state.get("cam_night", "bw")
        return how if night and how in dashcam.LOOKS else "day"

    def tick_light(self, now):
        since = self.cam.since                  # read once: its own thread can clear it at any moment
        if not since:                           # it is just starting
            return
        want = (self.cam.dev, since, self.cam_light())
        if want != getattr(self, "cam_lit", None) and now - since > 1:
            self.cam_lit = want

            def work():
                try:
                    dashcam.look(want[0], want[2])
                except (OSError, subprocess.SubprocessError) as e:
                    print("camera settings:", e)
            if not self.testing:
                threading.Thread(target=work, daemon=True).start()

    def tick_cam(self):
        now = time.monotonic()
        want = self.cam_wanted(now)
        if want and not self.cam_list and now - self.cam_looked > 30:
            self.cam_look()
        if not self.cam_busy and want != self.cam.on and (self.cam_list or not want):
            if not want or now - getattr(self, "cam_tried", -1e9) > 30 or self.cam_byhand:
                self.cam_tried = now
                self.cam_switch(want)
        if self.cam.on:
            self.cam.caption(self.cam_words())
            self.tick_light(time.time())
            if self.motion.works and self.motion.shakes and self.state.get("cam_bumps", True) and self.cam_bumps.feed(now, max(self.motion.shakes)) and (self.speed or 0) + 1 > SLOW:
                threading.Thread(target=self.cam.save, kwargs={"minutes": 1, "why": "bump"}, daemon=True).start()
                self.toast("Hard bump: the dashcam keeps this")
            if int(now) % 30 == 0:
                threading.Thread(target=self.cam.tidy, args=(self.state.get("cam_gb", 20),), daemon=True).start()
        self.show_cam()
        return True

    def cam_words(self):
        r = self.matcher.road
        if self.gps_lost or not self.me:            # never an old speed or place as if it were now
            return f"{time.strftime('%Y-%m-%d %H:%M:%S')}\nno GPS"
        place = f"{self.me[0]:.5f} {self.me[1]:.5f}"
        return f"{time.strftime('%Y-%m-%d %H:%M:%S')}   {(self.speed or 0) * 3.6:.0f} km/h\n{r['name'] + '   ' if r and r['name'] else ''}{place}"

    def cam_switch(self, on):
        self.cam_busy = True
        dev = self.cam_dev()

        def work():
            try:
                ok = self.cam.start(dev, **self.cam_quality()) if on else self.cam.stop() or True
            except Exception:
                sys.excepthook(*sys.exc_info())
                ok = False

            def done():
                self.cam_busy = False
                if on and not ok:
                    self.cam_byhand = None
                    self.toast(f"The camera didn't start: {self.cam.why}")
                    self.cam_look()
                self.show_cam()
                return False
            GLib.idle_add(done)
        threading.Thread(target=work, daemon=True).start()

    def cam_quality(self):
        return {"size": "1280x720", "fps": 30, "mbit": 5}

    # ------------------------------------------------------------------ by hand and by voice; what they return is said
    def cam_record(self, on):
        if on and not self.cam_list:
            self.cam_look()
            if not self.cam_list:
                self.toast(NONE)
                return "I found no camera."
        self.cam_byhand = on
        if not self.cam_busy and on != self.cam.on:
            self.cam_switch(on)
        return "The dashcam is recording." if on else "The dashcam is off for this trip."

    def cam_keep(self):
        if not self.cam.on and not self.cam.pieces():
            self.toast("The dashcam has recorded nothing yet")
            return "The dashcam has recorded nothing yet."
        threading.Thread(target=self.cam.save, daemon=True).start()
        self.toast("Keeping the last three minutes")
        return "I'm keeping the last three minutes."

    def cam_photo(self, name=None):
        """A photo of here, as a mark on the map."""
        if not self.cam_list:
            self.cam_look()
        if not self.cam_list:
            self.toast(NONE)
            return "I found no camera."
        if not self.me:
            self.toast("No GPS position yet")
            return "I have no GPS position yet."
        at, dev = self.me, self.cam_dev()
        folder = os.path.join(os.environ["TD_TOUR"], "photos") if self.testing else PHOTOS
        path = f"{folder}/{time.strftime('%Y-%m-%d_%H-%M-%S')}.jpg"

        def work():
            try:
                ok = self.cam.photo(path, dev)
            except (OSError, subprocess.SubprocessError):
                ok = False
            GLib.idle_add(lambda: self.cam_marked(at, path, name) and False if ok else self.toast(f"No photo: {self.cam.why or 'the camera gave none'}"))
        threading.Thread(target=work, daemon=True).start()
        return "Photo taken, and marked on the map."

    def cam_marked(self, at, path, name):
        w = self.nav.add_waypoint(*at, name=name or time.strftime("Photo %b %d, %H:%M"))
        w["photo"] = path
        self.nav.save_waypoints()
        self.toast(f"Photo marked as {w['name']}")
        self.map.queue_draw()

    # ------------------------------------------------------------------ its page
    def build_cam(self):
        """The widgets of the page; cm_tablet.py places them."""
        self.cam_pic = Gtk.Picture(content_fit=Gtk.ContentFit.CONTAIN, height_request=230, css_classes=["cam-pic"])
        self.cam_lbl = L("", "say")
        self.cam_btn = button("Record", lambda: self.cam_record(not self.cam.on), "key main")
        self.cam_keep_btn = button("Keep the last 3 minutes", self.cam_keep, "key")
        self.cam_photo_btn = button("Photo of this place", self.cam_photo, "key")
        self.cam_when = toggle_group([("off", "Never"), ("plugged", "Plugged in"), ("always", "Always")], self.state.get("cam_when", "plugged"), lambda k: self.set_state("cam_when", k))
        self.cam_gb = toggle_group([("10", "10 GB"), ("20", "20 GB"), ("40", "40 GB")], str(self.state.get("cam_gb", 20)), lambda k: self.set_state("cam_gb", int(k)))
        self.cam_bump = Gtk.Switch(active=self.state.get("cam_bumps", True), valign=Gtk.Align.CENTER)
        self.cam_bump.connect("notify::active", lambda s, _p: self.set_state("cam_bumps", s.get_active()))
        self.cam_info = toggle_group([("on", "With information"), ("off", "Picture only")], "on" if self.state.get("cam_info", True) else "off", lambda k: k and self.set_state("cam_info", k == "on"))
        self.cam_dark = toggle_group([("bw", "Black and white"), ("colour", "Colour"), ("day", "As by day")], self.state.get("cam_night", "bw"), lambda k: k and self.set_state("cam_night", k))
        self.cam_last_btn = button("Watch the last 10 minutes", self.cam_watch_last, "key")
        self.cam_which = vbox(spacing=6)
        self.cam_files = vbox(spacing=0)

    def show_cam(self):
        if self.stack.get_visible_child_name() != "cam":
            self.cam_seen = None
            return
        on = self.cam.on
        self.cam_btn.get_child().set_text("Stop" if on else "Record") if isinstance(self.cam_btn.get_child(), Gtk.Label) else self.cam_btn.set_label("Stop" if on else "Record")
        kept = self.cam.kept_pieces()
        if on:
            since = time.strftime("%H:%M", time.localtime(self.cam.since or time.time()))
            self.cam_lbl.set_text(f"Recording since {since}. No sound is recorded.")
            try:
                self.cam_pic.set_paintable(Gdk.Texture.new_from_filename(self.cam.now))
            except GLib.Error:
                pass
        else:
            self.cam_pic.set_paintable(None)
            self.cam_lbl.set_text(NONE if not self.cam_list else self.cam.why or "Not recording.")
        seen = tuple(kept), tuple(self.cam_list), self.cam_dev()
        if seen != self.cam_seen:
            self.cam_seen = seen
            clear(self.cam_files)
            for p in kept[:40]:
                t = time.localtime(dashcam.began(p))
                play = button("Play", lambda p=p: self.cam_play([p]), "key small")
                save = button("Save", lambda p=p: self.cam_export(p), "key small")
                gone = two_taps(button("Delete", None, "key small"), "Tap again", lambda p=p: (self.cam.delete(p), setattr(self, "cam_seen", None)))
                self.cam_files.append(hbox(L(time.strftime("%a %b %d, %H:%M", t) + ("  bump" if "_bump" in p else ""), "body", hexpand=True), play, save, gone, spacing=8, margin_top=4, margin_bottom=4))
            if not kept:
                self.cam_files.append(L("Nothing kept yet.", "sm"))
            clear(self.cam_which)
            if len(self.cam_list) > 1:
                self.cam_which.append(toggle_group([(d, n[:18]) for d, n in self.cam_list[:3]], self.cam_dev(), self.cam_pick))

    def cam_play(self, paths):
        if not self.testing and not spawn(dashcam.player(paths, self.state.get("cam_info", True))):
            self.toast("The video player is missing")

    def cam_watch_last(self):
        ps = self.cam.pieces()
        ps = (ps[:-1] if self.cam.on else ps)[-10:]         # the last one isn't complete while it records
        if ps:
            self.cam_play(ps)
        else:
            self.toast("No complete video yet; it takes a minute")

    def cam_export(self, path):
        info = self.state.get("cam_info", True)
        self.toast("Saving a copy with the information" if info else "Saving a copy, picture only")

        def work():
            try:
                out, why = dashcam.export(path, info, os.path.join(os.environ["TD_TOUR"], "saved") if self.testing else dashcam.SAVED)
            except (OSError, subprocess.SubprocessError) as e:
                out, why = None, str(e)[:80]
            GLib.idle_add(lambda: self.toast("Saved in Videos, Dashcam saved" if out else f"Not saved: {why}") and False)
        threading.Thread(target=work, daemon=True).start()

    def cam_pick(self, dev):
        self.set_state("cam_dev", dev)
        if self.cam.on and self.cam.dev != dev:
            self.cam_switch(False)                  # it starts again by itself with the other one

    # ------------------------------------------------------------------ the photo of a mark
    def make_photo(self):
        self.mark_photo = Gtk.Picture(content_fit=Gtk.ContentFit.COVER, height_request=170, css_classes=["cam-pic"], visible=False)
        tap = Gtk.GestureClick()
        tap.connect("released", lambda *_: spawn(["xdg-open", self.mark_photo.path]))
        self.mark_photo.add_controller(tap)
        self.mark_photo.path = None
        return self.mark_photo

    def show_photo(self):
        w = self.sel_obj if self.sel_kind == "wpt" else None
        path = w.get("photo") if isinstance(w, dict) else None
        if path != self.mark_photo.path:
            self.mark_photo.path = path
            if path and os.path.exists(path):
                def work():
                    try:
                        t = Gdk.Texture.new_from_filename(path)
                    except GLib.Error:
                        return
                    GLib.idle_add(lambda: self.mark_photo.path == path and (self.mark_photo.set_paintable(t), self.mark_photo.set_visible(True)) and False)
                threading.Thread(target=work, daemon=True).start()
        if not path:
            self.mark_photo.set_visible(False)


def rec_sign():
    """In the strip, only while it records."""
    return hbox(Gtk.Image(icon_name=sym("videocam")), spacing=0, halign=Gtk.Align.CENTER)
