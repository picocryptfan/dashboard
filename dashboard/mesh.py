"""Mesh radios for the dashboard, Meshtastic and MeshCore, each with a radio of its own and both at the same time.
A Net runs one bridge (meshbridge.py, meshcorebridge.py) in its venv; Mesh is both together: one list of nodes and one of messages, each marked with its net."""
import itertools
import json
import os
import subprocess
import threading
import time

from gi.repository import GLib

import meshport
import store

HERE = os.path.dirname(os.path.abspath(__file__))
PY = os.path.join(HERE, "venv-mesh", "bin", "python")
LOG = os.path.expanduser("~/.local/share/gridsquare/mesh-messages.json")
NAMES = {"meshtastic": "Meshtastic", "meshcore": "MeshCore"}


class Net(threading.Thread):
    def __init__(self, app, both, key, script, setting, most):
        super().__init__(daemon=True)
        self.app, self.both, self.key, self.script, self.setting, self.most = app, both, key, script, setting, most
        self.title = NAMES[key]
        self.proc = None
        self.nodes, self.channels = {}, []      # channels: MeshCore's, as {"id", "name"}
        self.status = "off"
        self.me = ""
        self.wanted = None
        self.changed = threading.Event()

    def on(self):
        return bool(self.app.settings.get(f"{self.setting}_on"))

    def target(self):
        return (self.app.settings.get(f"{self.setting}_port") or "auto") if self.on() else None

    def run(self):
        wait, beside = 5, False
        while True:
            t = self.target()
            other = any(n.on() for n in self.both.nets.values() if n is not self)
            died = self.proc is not None and self.proc.poll() is not None
            # switched on beside this one: it has to look again which radio is whose, unless it has its own already
            again = t is not None and t == self.wanted and other != beside and self.status != "connected"
            if t and self.wanted and t == meshport.bare(self.wanted):
                self.wanted = t                     # only the PIN was forgotten
            if t != self.wanted or died or again:
                self.stop()
                if t != self.wanted or again:
                    wait = 5
                elif self.changed.wait(wait):       # it stopped by itself: start it again, less and less often
                    wait = 5
                else:
                    wait = min(300, wait * 2)
                self.wanted, beside = t, other = self.target(), any(n.on() for n in self.both.nets.values() if n is not self)
                if t and os.path.exists(PY):
                    self.start_bridge(t, other)
                elif t:
                    self.status = "the program for it is missing: Library, Add, Programs, Mesh radios"
                else:
                    self.status = "off"
            self.changed.wait(5)
            self.changed.clear()

    def start_bridge(self, t, other):
        pin = (meshport.bluetooth(t) or ("", ""))[1]           # not on the command line, where every program could read it
        self.proc = subprocess.Popen([PY, "-I", os.path.join(HERE, self.script), meshport.bare(t), *(["both"] if other else [])], stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, bufsize=1, env={**os.environ, "MESH_PIN": pin})
        threading.Thread(target=self.read, args=(self.proc,), daemon=True).start()

    def stop(self):
        if self.proc:
            try:
                self.proc.terminate()
                self.proc.wait(timeout=3)
            except Exception:
                self.proc.kill()
        self.proc = None
        self.nodes, self.channels, self.me = {}, [], ""

    def read(self, proc):
        for line in proc.stdout:
            try:
                m = json.loads(line)
            except ValueError:
                continue
            if proc is self.proc:
                self.take(m)
        if proc is self.proc:
            self.status = "its program stopped; starting it again"

    def take(self, m):
        ev = m.get("ev")
        if ev == "status":
            self.status = m.get("text", "")
            if m.get("me"):
                self.me = m["me"]
        elif ev == "send_failed":
            GLib.idle_add(self.app.on_mesh_failed, m.get("text", ""))
        elif ev == "paired":
            GLib.idle_add(self.app.on_mesh_paired, self.setting)
        elif ev == "said":
            GLib.idle_add(self.app.toast, m.get("text", ""))
        elif ev == "nodes":
            self.nodes = {n["id"]: dict(n, net=self.key) for n in m.get("nodes", [])}
        elif ev == "channels":
            self.channels = m.get("channels", [])
        elif ev == "ack":
            self.both.arrived(m)
        elif ev in ("text", "sent"):
            m["dir"], m["net"] = "in" if ev == "text" else "out", self.key
            self.both.add(m)

    def order(self, **c):
        if not self.proc or self.status != "connected":
            return False
        try:
            self.proc.stdin.write(json.dumps(c) + "\n")
            self.proc.stdin.flush()
            return True
        except (OSError, ValueError):
            return False


class Mesh:
    def __init__(self, app):
        self.app = app
        self.lock = threading.Lock()
        self.count = itertools.count(int(time.time()))
        self.messages = store.read_json(LOG, [])[-300:] if not getattr(app, "testing", False) else []
        self.nets = {"meshtastic": Net(app, self, "meshtastic", "meshbridge.py", "mesh", 200),
                     "meshcore": Net(app, self, "meshcore", "meshcorebridge.py", "meshcore", 160)}

    def start(self):
        if getattr(self.app, "testing", False):         # a test never opens a port
            return
        for n in self.nets.values():
            n.start()

    def look_again(self):
        """A switch or a port was changed."""
        for n in self.nets.values():
            n.changed.set()

    @property
    def nodes(self):
        return {i: n for net in self.nets.values() for i, n in net.nodes.items()}

    @property
    def status(self):
        """In a few words, for the System page."""
        on = [n for n in self.nets.values() if n.status != "off"]
        if not on:
            return "off"
        if all(n.status == "connected" for n in on):
            return "connected" if len(on) == 1 else "both connected"
        return ", ".join(f"{n.title} {'connected' if n.status == 'connected' else 'not connected'}" for n in on)

    def add(self, m):
        m["who"], m["whom"] = self.name(m.get("frm")), self.name(m.get("to"))      # still readable when the radio isn't here
        with self.lock:
            self.messages = (self.messages + [m])[-300:]
            self.save()
        if m["dir"] == "in":
            GLib.idle_add(self.app.on_mesh_text, m)

    def arrived(self, a):
        """Whether the message with this number reached the person."""
        with self.lock:
            for m in reversed(self.messages):
                if a.get("mid") and m.get("mid") == a["mid"]:
                    m["ok"] = a.get("ok")
                    self.save()
                    return

    def save(self):
        store.write_json(LOG, self.messages)

    def everyone(self):
        """[(id, name)] of all that can be written to: channels first, then people by the time they were heard."""
        res, several = [], sum(n.on() for n in self.nets.values()) > 1
        for net in self.nets.values():
            if not net.on():
                continue
            beside = f", {net.title}" if several else ""
            res += [(c["id"], c["name"] + beside) for c in net.channels] if net.key == "meshcore" else [("^all", "Everyone" + beside)]
        people = sorted((n for n in self.nodes.values() if not n.get("me") and not n.get("kind")), key=lambda n: -(n.get("heard") or 0))
        return res + [(n["id"], self.name(n["id"]) + (f", {NAMES[n['net']]}" if several else "")) for n in people[:30]] or [("^all", "Everyone")]

    def net_of(self, to):
        return self.nets["meshcore" if to.startswith("mc") else "meshtastic"]

    def too_long(self, text, to):
        """The words for it, or "". In a MeshCore channel your name goes along with each message."""
        net = self.net_of(to)
        most = net.most - (len(net.me.encode()) + 2 if to.startswith("mc#") else 0)
        size = len(text.encode())
        return f"Too long for one message: {size} of {most} bytes." if size > most else ""

    def send(self, text, to="^all"):
        return self.net_of(to).order(cmd="send", text=text, to=to, mid=next(self.count))

    def advert(self):
        return self.nets["meshcore"].order(cmd="advert")

    def name(self, nid):
        nid = nid or ""
        n = self.nodes.get(nid)
        if n:
            return n.get("long") or n.get("short") or nid
        return next((c["name"] for c in self.nets["meshcore"].channels if c["id"] == nid), nid or "?")

    def named(self, m, end):
        """The name at one end of a message: "frm" or "to"."""
        now, then = self.name(m.get(end)), m.get("who" if end == "frm" else "whom")
        return then if then and now == (m.get(end) or "?") else now

    def positioned(self):
        """Those for the map: heard in the last two days; a repeater stands still and calls rarely, so two weeks."""
        now = time.time()
        return [n for n in self.nodes.values() if n.get("lat") is not None and n.get("lon") is not None
                and (not n.get("heard") or now - n["heard"] < 86400 * (14 if n.get("kind") == "repeater" else 2))]
