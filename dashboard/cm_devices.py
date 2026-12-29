"""Set up, GPS and camera: finds what is built in or plugged in, tries it, and shows whether it works. gpsfind.py listens on the ports,
dashcam.py knows the cameras."""
import os
import subprocess
import threading
import time

from gi.repository import Gdk, GLib, Gtk

import dashcam
import gpsfind
import store
from ui import L, button, clear, hbox, vbox

CHECK_S = 90                    # so long the state is asked again after a receiver was given to gpsd


class Devices:
    def devices_page(self, on):
        self.dv_busy, self.dv_until, self.dv_cams = False, 0, {}
        self.dv_say = L("", "num s")
        self.dv_ports, self.dv_eyes = vbox(spacing=0), hbox(spacing=16, homogeneous=True)          # two cameras side by side
        self.dv_again = button("Look again", self.dv_look, "key small", "refresh")
        gps = vbox(hbox(L("GPS receiver", "head", wrap=False, hexpand=True), self.dv_again, spacing=10), self.dv_say, self.dv_ports,
                   L("A phone's position can't be used here. Any receiver on USB can, and the ones built into rugged devices.", "sm"), spacing=10, cls="block", hexpand=True)
        eye = vbox(L("Camera for the road", "head", wrap=False), self.dv_eyes, spacing=10, cls="block", hexpand=True)
        two = Gtk.Grid(column_spacing=32, column_homogeneous=True, vexpand=True, valign=Gtk.Align.START)
        two.attach(gps, 0, 0, 1, 1)
        two.attach(eye, 1, 0, 1, 1)
        return vbox(L("GPS and camera", "title", wrap=False), two, hbox(Gtk.Box(hexpand=True), button("Next", on, "key main"), spacing=10), spacing=12)

    def dv_look(self):
        """Everything again: what gpsd has, the ports, the cameras."""
        if self.dv_busy:
            return
        self.dv_busy = True
        self.dv_again.set_sensitive(False)
        self.dv_say.set_text("Looking")
        clear(self.dv_ports)
        self.dv_cameras()

        def work():
            found, state = [], None
            try:
                state = gpsfind.ask_gpsd(0.7 if self.testing else 2.5)
                held = set((state or {}).get("devices", {}))
                for p in gpsfind.ports():
                    if p["path"] in held or p["stable"] in held:
                        d = state["devices"].get(p["path"]) or state["devices"][p["stable"]]
                        found.append((p, {"held": True, "speed": d.get("bps"), "kind": d.get("driver")}))
                    elif self.testing:
                        found.append((p, {"wrong": "Not looked at in a test"}))
                    elif p["sure"]:
                        found.append((p, gpsfind.probe(p["path"], lambda t, p=p: GLib.idle_add(self.dv_say.set_text, f"{p['name']}, {p['path'][5:]}: {t}"))))
                    else:
                        found.append((p, None))
            finally:
                GLib.idle_add(done, found, state)

        def done(found, state):
            self.dv_busy = False
            self.dv_again.set_sensitive(True)
            works, words = gpsfind.verdict(state)
            new = next((r for _p, r in found if r and r.get("speed") and not r.get("held")), None)
            self.dv_say.set_text(words if works or not new else "A receiver was found. Tap Use it")
            self.dv_list(found)
            return False
        threading.Thread(target=work, daemon=True).start()

    def dv_list(self, found):
        clear(self.dv_ports)
        if not found:
            self.dv_ports.append(L("There is no serial port and no receiver. Plug one in and tap Look again. Without GPS everything else works: you choose your place yourself.", "body"))
        for p, r in found:
            end = Gtk.Box()
            if r is None:
                line, end = "This may be the cable of a radio. Look for a GPS on it?", button("Look here", lambda p=p: self.dv_try(p), "key small")
            elif r.get("held"):
                line = f"In use, {r['kind'] or 'receiver'}" + (f", {r['speed']:,} baud" if r.get("speed") else "")
            elif r.get("speed"):
                line, end = f"{r['kind']} receiver, {r['speed']:,} baud", button("Use it", lambda p=p, r=r: self.dv_use(p, r), "key main small")
            else:
                line = r["wrong"]
            end.set_valign(Gtk.Align.CENTER)
            self.dv_ports.append(hbox(vbox(L(f"{p['name']}, {p['path'][5:]}", "num s", wrap=False, ellipsize=3), L(line, "sm"), spacing=0, hexpand=True), end, spacing=12, cls="setting low"))

    def dv_try(self, p):
        """A port that could be something else, because the person said so."""
        def work():
            r = gpsfind.probe(p["path"], lambda t: GLib.idle_add(self.dv_say.set_text, t))
            GLib.idle_add(lambda: (self.dv_say.set_text("A receiver was found. Tap Use it" if r.get("speed") else "No receiver there"), self.dv_list([(p, r)]), False)[-1])
        if not self.testing:
            threading.Thread(target=work, daemon=True).start()

    def dv_use(self, p, r):
        if self.testing:
            return
        self.dv_say.set_text("Giving it to the position service. The system may ask for your password")

        def work():
            try:
                wrong = gpsfind.hand_over(p["stable"], r["speed"])
            except (OSError, subprocess.SubprocessError) as e:
                wrong = str(e)[:120]
            if wrong:
                GLib.idle_add(self.dv_say.set_text, wrong)
                return
            end = time.monotonic() + CHECK_S
            while time.monotonic() < end:
                state = gpsfind.ask_gpsd(3)
                GLib.idle_add(self.dv_say.set_text, gpsfind.verdict(state)[1])
                if state and (state["tpv"] or {}).get("mode", 0) >= 2:
                    break
                time.sleep(1)
            GLib.idle_add(lambda: self.dv_look() and False)
        threading.Thread(target=work, daemon=True).start()

    # ------------------------------------------------------------------ cameras
    def dv_cameras(self):
        """Each camera with a picture of what it sees now."""
        clear(self.dv_eyes)
        self.cam_look()
        cams = self.cam_list[:2]
        if not cams:
            self.dv_eyes.append(L("There is no camera. Plug one in and tap Look again. Without one everything else works.", "body"))
        for dev, name in cams:
            say, pic = L("Taking a picture", "sm"), Gtk.Picture(content_fit=Gtk.ContentFit.CONTAIN, height_request=150, css_classes=["cam-pic"])
            mine = dev == self.cam_dev()
            key = L("In use", "num s", wrap=False) if mine else button("Use it", lambda d=dev: (self.cam_pick(d), self.dv_cameras()), "key small")
            key.set_valign(Gtk.Align.CENTER)
            self.dv_eyes.append(vbox(hbox(vbox(L(name.split(":")[0], "num s", wrap=False, ellipsize=3), say, spacing=0, hexpand=True), key, spacing=12), pic, spacing=6))
            threading.Thread(target=self.dv_picture, args=(dev, say, pic), daemon=True).start()

    def dv_picture(self, dev, say, pic):
        out, wrong = f"{dashcam.RUN}/truck-camera-{os.path.basename(dev)}{'-test' if store.READONLY else ''}.jpg", None
        on = self.cam.on and self.cam.dev == dev
        try:
            m = dashcam.best(dashcam.ask_modes(dev)) if dev != "test" else ("test", "1280x720", 30)
            wrong = None if on else "It gives no pictures this program can use" if not m else dashcam.test_picture(dev, out)
        except (OSError, subprocess.SubprocessError):
            m, wrong = None, "No picture comes from it"

        def show():
            say.set_text(wrong or (f"It works: {m[1].replace('x', ' by ')}, {m[2]:.0f} pictures a second" if m else "It works") + (", recording now" if on else ""))
            try:
                pic.set_paintable(None if wrong else Gdk.Texture.new_from_filename(self.cam.now if on else out))
            except GLib.Error:
                pass
            pic.set_visible(not wrong)
            if not on and not wrong:
                os.unlink(out)
            return False
        GLib.idle_add(show)
