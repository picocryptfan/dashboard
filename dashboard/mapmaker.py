"""Makes the map pictures in a program of its own, so that the screen stays smooth meanwhile.

MapMaker is the dashboard's side. The other side is this file run as a program: it reads one request per line and
answers with files in memory, which the dashboard takes over without copying them.
"""
import glob
import json
import os
import signal
import subprocess
import sys
import threading
import time
import traceback

SHM = os.environ.get("XDG_RUNTIME_DIR") or "/tmp"


def plain(opts):
    """The options for the coarse picture underneath: a dot for a dot is enough, but the tiles are those the map uses anyway."""
    return {**opts, "plain": True, "scale": 1, "tiles": opts.get("scale", 1), "land": False}


class MapMaker:
    """done(number, picture, land, view, last) and tile() are called in the main thread; log(text) from any."""

    def __init__(self, done, tile, log):
        self.done, self.tile, self.log = done, tile, log
        self.number = 0
        self.jobs = {}                      # number of the request -> its views and options
        self.p = None
        self.lock = threading.Lock()

    def running(self):
        return self.p is not None and self.p.poll() is None

    def start(self):
        env = {k: v for k, v in os.environ.items() if k not in ("WAYLAND_DISPLAY", "DISPLAY")}     # it has no window
        self.p = subprocess.Popen([sys.executable, os.path.abspath(__file__)], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, text=True, env=env)
        threading.Thread(target=self._read, args=(self.p,), daemon=True).start()

    def ask(self, views, opts):
        """Make pictures of these views, one after the other, instead of what was asked before. Returns a number."""
        with self.lock:
            self.number += 1
            self.jobs = {self.number: (views, opts)}
            line = json.dumps({"n": self.number, "views": [[v.lat, v.lon, v.zoom, v.w, v.h, v.margin, v.plain] for v in views],
                               "opts": {k: sorted(o) if isinstance(o, set) else o for k, o in opts.items()}}) + "\n"
            for _ in range(2):
                if not self.running():
                    self.start()
                try:
                    self.p.stdin.write(line)
                    self.p.stdin.flush()
                    break
                except OSError:             # it ended just now
                    self.p.wait(2)
            return self.number

    def stuck(self, stop=False):
        """It takes too long: have it write down what it is doing, or end it (the next request starts a new one)."""
        if self.running():
            self.p.send_signal(signal.SIGKILL if stop else signal.SIGUSR1)

    def _read(self, p):
        from gi.repository import GLib
        from picture import Picture
        for line in p.stdout:
            try:
                a = json.loads(line)
            except ValueError:
                continue
            if "tile" in a:
                GLib.idle_add(self.tile)
                continue
            if "log" in a:
                self.log(a["log"])
            views, opts = self.jobs.get(a["n"], (None, None))
            pics = []
            if views and views[a["i"]].plain:
                opts = plain(opts)
            for f in a["files"]:
                try:
                    data = GLib.MappedFile.new(f["path"], False).get_bytes()
                    os.unlink(f["path"])
                    pics.append(Picture((data, f["w"], f["h"], f["stride"], f["format"]), views[a["i"]], opts) if views else None)
                except (GLib.Error, OSError):
                    pics.append(None)
            pics += [None] * (2 - len(pics))
            if views:
                GLib.idle_add(self.done, a["n"], *pics, views[a["i"]], a["i"] == len(views) - 1)
        p.wait()
        for f in glob.glob(f"{SHM}/truck-map-{p.pid}-*"):
            os.unlink(f)


# ------------------------------------------------------------------ the other side
def main():
    import faulthandler
    os.nice(5)                              # the screen goes first
    from collections import deque

    import feeds
    from engine import Renderer, View
    log = open(os.path.expanduser("~/.cache/gridsquare/map-debug.log"), "a")
    faulthandler.register(signal.SIGUSR1, file=log, all_threads=True)
    r = Renderer()
    say = threading.Lock()
    last_tile = [0.0]

    def answer(**a):
        with say:
            sys.stdout.write(json.dumps(a) + "\n")
            sys.stdout.flush()

    def tile(_key):
        if time.monotonic() - last_tile[0] > 0.2:
            last_tile[0] = time.monotonic()
            answer(tile=1)
    r.fetcher = feeds.TileFetcher(tile)
    todo, there = deque(maxlen=1), threading.Event()
    now = [threading.Event()]               # set: the request being worked on is no longer wanted
    count = [0]

    def put(surf):
        count[0] += 1
        path = f"{SHM}/truck-map-{os.getpid()}-{count[0]}"
        surf.flush()
        with open(path, "wb") as f:
            f.write(surf.get_data())
        return {"path": path, "w": surf.get_width(), "h": surf.get_height(), "stride": surf.get_stride(),
                "format": int(surf.get_format())}

    def work():
        while True:
            there.wait()
            there.clear()
            if not todo:
                continue
            q, cancel = todo.pop()
            opts = {k: set(o) if isinstance(o, list) else o for k, o in q["opts"].items()}
            if not feeds.Online.ok():
                r.fetcher.clear_queue()
            for i, view in enumerate(q["views"]):
                v, t0, files, more = View(*view), time.monotonic(), [], {}
                r.opts = plain(opts) if v.plain else opts
                try:
                    surf = r.render(v, cancel)
                    land = surf and r.opts.get("land") and r.land(surf, v, cancel)
                    if cancel.is_set():
                        break
                    files = [put(s) for s in (surf, land) if s]
                except Exception:           # go on with the next, but record what happened
                    more["log"] = "render error\n" + traceback.format_exc()
                if time.monotonic() - t0 > 6:
                    more["log"] = (f"slow render {time.monotonic() - t0:.1f}s base={opts['base']} z={v.zoom:.1f} "
                                   f"at {v.lat:.3f},{v.lon:.3f}{' (with margin)' if v.margin else ''}")
                answer(n=q["n"], i=i, files=files, **more)
    threading.Thread(target=work, daemon=True).start()
    for line in sys.stdin:                  # it ends when the dashboard does
        now[0].set()
        now[0] = threading.Event()
        todo.append((json.loads(line), now[0]))
        there.set()
    for f in glob.glob(f"{SHM}/truck-map-{os.getpid()}-*"):
        os.unlink(f)
    os._exit(0)


if __name__ == "__main__":
    main()
