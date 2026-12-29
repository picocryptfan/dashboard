"""What is under way, kept on disk so that it goes on after a restart, a crash or a flat battery: directions, a track being
recorded, a trail being followed, a person overboard, a route being planned, a measurement. No GTK here; page_going.py knows
what to keep and puts it back. (The anchor watch is a program of its own and doesn't need this.)

Four files in FOLDER: "now" is small and written every few seconds while something is under way; "route" and "trail" can be
large and are written when there is another one; "tries" counts starts that didn't last."""
import json
import os
import queue
import threading

import store

FOLDER = os.environ.get("TD_GOING") or os.path.expanduser("~/.local/share/gridsquare/going")
ON = not store.READONLY or bool(os.environ.get("TD_GOING"))         # a test run has nothing to do with the real trip
GUIDE_S = 6 * 3600              # directions start again by themselves if the dashboard wasn't away for longer than this
REST_S = 24 * 3600              # the rest comes back after a night, too
DERIVED = ("profile", "hazards", "leg_i", "at_leg", "arrived", "arrived_said")      # of a route: worked out again, or kept in "now"


def plain(o):
    """For json: numbers and lists of numpy, sets."""
    return o.tolist() if hasattr(o, "tolist") else sorted(o) if isinstance(o, (set, frozenset)) else str(o)


def route_to_keep(r):
    return {k: v for k, v in r.items() if k not in DERIVED}


def route_again(d):
    """The route as it was: json knows no tuples, and places are compared as tuples."""
    d["shape"] = [tuple(p) for p in d["shape"]]
    d["dest"] = tuple(d.get("dest") or d["shape"][-1])
    for leg in d.get("legs") or ():
        leg["from"], leg["to"] = tuple(leg["from"]), tuple(leg["to"])
    for st in d.get("steps") or ():
        st["pt"] = tuple(st["pt"])
    return d


class Keep:
    """Writes in the background: the screen never waits for the disk."""

    def __init__(self, folder=None, on=None):
        self.folder, self.on = folder or FOLDER, ON if on is None else on
        self.jobs = queue.Queue()
        self.failed = False
        if self.on:
            os.makedirs(self.folder, exist_ok=True)
            threading.Thread(target=self._run, daemon=True).start()

    def path(self, name):
        return f"{self.folder}/{name}.json"

    def read(self, name, default=None):
        return (store.read_json(self.path(name)) or default) if self.on else default

    def put(self, name, what):
        """what must not be changed afterwards. None: nothing of that kind is under way any more."""
        if self.on:
            self.jobs.put((name, what))

    def _run(self):
        while True:
            name, what = self.jobs.get()
            try:
                self._write(name, what)
                self.failed = False
            except (OSError, TypeError, ValueError):
                self.failed = True
            finally:
                self.jobs.task_done()

    def _write(self, name, what):
        path = self.path(name)
        if what is None:
            if os.path.exists(path):
                os.unlink(path)
            return
        text = json.dumps(what, default=plain)
        with open(path + ".tmp", "w") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(path + ".tmp", path)

    def wait(self, seconds=3.0):
        """Before the program ends: until everything is written."""
        if self.on:
            t = threading.Thread(target=self.jobs.join, daemon=True)
            t.start()
            t.join(seconds)
