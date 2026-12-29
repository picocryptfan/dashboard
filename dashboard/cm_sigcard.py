"""What signal is this? A question mark stands by every signal in the waterfall; a touch listens to it for some seconds and says beside the
picture what it could be, how sure that is and why. It can be saved under a name of one's own, and then the mark carries that name."""
import json
import os
import subprocess
import sys
import threading
import time

from gi.repository import GLib, Gtk

import sdr_jobs
import sdr_scan
import sigid
import sigmarks
from cm_map import Panel, inset
from sigid import chance
from ui import L, button, clear, hbox, keyboard_on_focus, vbox

HERE = os.path.dirname(os.path.abspath(__file__))
SECONDS = 6


class SignalCard:
    def signal_panel(self):
        self.sc_job, self.sc_out, self.sc_gen = None, None, 0
        self.sc_hz, self.sc_said = L("", "name", wrap=False), L("", "sm")
        self.sc_verdict = L("", "head")
        self.sc_list = vbox(spacing=0)
        self.sc_name = keyboard_on_focus(Gtk.Entry(placeholder_text="Name", hexpand=True, max_length=60), self)
        self.sc_note = keyboard_on_focus(Gtk.Entry(placeholder_text="Note, if you like", hexpand=True, max_length=300), self)
        self.sc_name.connect("activate", lambda *_: self.sc_store())
        self.sc_form = vbox(L("Save it as", "lb"), self.sc_name, self.sc_note, button("Save", self.sc_store, "key main"), spacing=8, visible=False)
        self.sc_save, self.sc_more = button("Save as mine", self.sc_ask_name, "", "star"), button("Compare", self.sc_compare, "", "graphic_eq")
        body = inset(self.sc_hz, self.sc_said, self.sc_verdict, self.sc_form, self.sc_list, spacing=8)
        return Panel("What is this?", body, (self.sc_save, self.sc_more), close=lambda: self.cm_beside("bank"), width=341)

    def sc_state(self, busy):
        self.sc_save.set_sensitive(not busy and bool(self.sc_out and self.sc_out.get("m")))
        self.sc_more.set_sensitive(not busy and bool(self.sc_out and self.sc_out.get("rank")))

    def on_signal_mark(self, mark):
        """A touch on a question mark: some seconds of raw samples, then the sweep goes on while they are looked at."""
        hz, width = int(mark["hz"]), mark["width"]
        self.sc_gen += 1
        gen = self.sc_gen
        self.sc_out = None
        clear(self.sc_list)
        self.sc_form.set_visible(False)
        self.sc_verdict.set_text("")
        self.sc_hz.set_text(f"{hz / 1e6:.4f} MHz")
        self.sc_state(True)
        self.cm_beside("signal")
        if self.testing:
            return
        dev = self.sdr_dev()
        why = "The receiver isn't plugged in." if not dev else sdr_jobs.can_receive(dev, hz)
        if why:
            self.sc_said.set_text(why)
            return
        sweeping = bool(self.wf.proc)
        folder = f"{sdr_jobs.RUN}/what-is-this"
        os.makedirs(folder, exist_ok=True)
        for f in os.listdir(folder):
            os.unlink(f"{folder}/{f}")
        path, rate, beside = f"{folder}/signal.iq", sdr_jobs.iq_rate(dev), sdr_jobs.iq_offset(dev)
        self.sc_said.set_text(f"Listening for {SECONDS} seconds")
        step = (self.wf.hi - self.wf.lo) / 600

        def started(ok, msg):
            if not ok:
                self.sc_said.set_text(f"The receiver didn't start: {msg}")
                return
            GLib.timeout_add(300, wait, time.monotonic() + SECONDS + 12)

        def wait(until):
            if sdr_jobs.unit_active() and time.monotonic() < until:
                return True
            if sweeping and not self.wf.proc and not self.sdr_changing:
                self.wf_again()
            if gen == self.sc_gen:
                self.sc_work({"path": path, "fmt": sdr_scan.IQ_FORMAT[dev], "rate": rate, "offset": -beside, "hz": hz, "secs": SECONDS, "reach": max(12_000, 1.5 * step + width / 2),
                              "keep": folder, "picture": f"{folder}/signal.png"}, gen)
            return False
        self.sdr_start_unit(sdr_jobs.iq_cmd(dev, hz + beside, SECONDS, path), f"iqrec {dev} {hz}", started, restart=False)

    def sc_work(self, job, gen):
        """In a program of its own: some seconds of arithmetic."""
        self.sc_said.set_text("Measuring and comparing")
        self.sc_job = job

        def work():
            out = None
            try:
                r = subprocess.run(["nice", sys.executable, "-I", f"{HERE}/sigid.py", "identify", json.dumps(job)], capture_output=True, text=True, timeout=90)
                out = json.loads(r.stdout.strip().rsplit("\n", 1)[-1])
            except (OSError, ValueError, subprocess.SubprocessError):
                pass
            try:
                os.unlink(job["path"])                      # raw samples are large
            except OSError:
                pass
            GLib.idle_add(self.sc_result, out, gen)
        threading.Thread(target=work, daemon=True).start()

    def sc_result(self, out, gen):
        if gen != self.sc_gen:
            return False
        self.sc_out = out
        clear(self.sc_list)
        self.sc_state(False)
        if not out or not out.get("m"):
            self.sc_said.set_text("It was silent just now. Touch the mark again while it is on." if out else "That didn't work: nothing usable was received.")
            return False
        if out.get("hz"):
            self.sc_hz.set_text(f"{out['hz'] / 1e6:.4f} MHz")
        self.sc_said.set_text(out["said"])
        lib = {s["id"]: s for s in sigid.everything()}
        got = [r for r in out["rank"] if r["id"] in lib][:3]
        best = got[0]["sure"] if got else 0
        self.sc_verdict.set_text("Most likely" if best >= 0.6 else "Unknown" if best < 0.3 else "Not certain")
        if got and best < 0.3:
            self.sc_list.append(L("The nearest in the library", "lb"))
        for r in got:
            s = lib[r["id"]]
            line = hbox(vbox(L(s["name"], "row-title"), L(", ".join(r["why"]) or "little agrees", "row-sub"), spacing=1, hexpand=True), L(chance(r["sure"]), "num", wrap=False, valign=Gtk.Align.START), spacing=10)
            b = Gtk.Button(child=line, css_classes=["flat", "sig-row"])
            b.connect("clicked", lambda _b, s=s: self.sc_compare(s))
            self.sc_list.append(b)
        for e in self.sig_known(out["hz"])[:1] if out.get("hz") else ():
            self.sc_list.append(vbox(L("This frequency is used for", "lb"), L(f"{e[1]}. {e[5]}", "sm"), spacing=1, margin_top=8))
        return False

    # ------------------------------------------------------------------ further with it
    def sc_compare(self, s=None):
        """The Identify page: the pictures side by side, the recording, the text."""
        out, job = self.sc_out, self.sc_job
        self.on_nav("signals")
        self.sig_result(job, out)
        if s:
            self.sig_open(s)

    def sc_ask_name(self):
        self.sc_name.set_text("")
        self.sc_note.set_text("")
        self.sc_form.set_visible(True)
        self.sc_name.grab_focus()

    def sc_store(self):
        name = self.sc_name.get_text().strip()
        if not name:
            self.sc_name.grab_focus()
            return
        out, job = self.sc_out, self.sc_job
        done = sigmarks.save(name, self.sc_note.get_text(), out.get("hz") or job.get("hz"), out["m"], job.get("keep"))
        self.sc_form.set_visible(False)
        if done:
            self.toast(f"Saved as {name}. It carries that name in the waterfall from now on.")
            self.wf.queue_draw()
        elif not self.testing:
            self.toast("It couldn't be saved.")
