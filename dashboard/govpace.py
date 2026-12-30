"""One steady pace for all downloads from the Canadian government's map servers.

Its charts (DFO), topo maps (NRCan) and weather (ECCC) are behind one gate. In the night of 24 December 2026 it took
530 requests a minute for a while, and after about 25,000 it shut this tablet out of all three: 15 minutes closed,
a few minutes open, closed again, even after only 80 requests. So the download programs ask for few but large
pictures (bigtiles.py) and take turns here: turn() before every request, and shut_out() when nothing answers any
more. Then all of them wait, and go slower afterwards.
"""
import fcntl
import json
import os
import socket
import time
import urllib.parse

FILE = os.path.expanduser("~/.cache/gridsquare/gov-pace.json")
GAP, FASTEST, SLOWEST = 8.0, 4.0, 60.0      # seconds between requests
CLOSED = 16 * 60                            # how long the gate stays closed
GOOD = 3600                                 # after this long without trouble: a bit faster again


def _update(change):
    """Run change(data, now) with the file locked, so programs can't take the same turn. Returns its result."""
    os.makedirs(os.path.dirname(FILE), exist_ok=True)
    with open(FILE, "a+") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        f.seek(0)
        now = time.time()
        try:
            d = json.load(f)
            d = {k: float(d[k]) for k in ("gap", "next", "closed", "changed")}
            if d["changed"] > now + 60:             # the clock has been set back
                d["changed"], d["next"], d["closed"] = now, 0.0, 0.0
        except (ValueError, KeyError, TypeError):
            d = {"gap": GAP, "next": 0.0, "closed": 0.0, "changed": now}
        result = change(d, now)
        f.seek(0)
        f.truncate()
        json.dump(d, f)
    return result


def turn(urgent=False):
    """Wait until it's our turn to ask for something. urgent: someone is looking at the map, so don't wait, but let
    the downloads wait longer for it."""
    def take(d, now):
        if now - d["changed"] > GOOD:
            d["gap"], d["changed"] = max(FASTEST, d["gap"] * 0.85), now
        start = now if urgent else max(now, d["next"], d["closed"])
        after = max(d["next"], start) + d["gap"]
        if urgent:                                  # a busy screen mustn't hold up the downloads for long
            after = max(d["next"], min(after, max(now, d["closed"]) + 60))
        d["next"] = after
        return start - now
    wait = _update(take)
    if wait > 0:
        time.sleep(wait)


def closed():
    """Whether the servers have shut us out just now. Only a look: asks for no turn and changes nothing."""
    try:
        with open(FILE) as f:
            return time.time() < float(json.load(f)["closed"]) < time.time() + 2 * CLOSED
    except (OSError, ValueError, KeyError, TypeError):
        return False


_reached, _silent = {}, {}


def there(url, seconds=5, ours=True):
    """A quick look whether this server can be reached, for somebody who is waiting; looks again after 2 minutes. If not, everyone waits as after shut_out().
    ours: one of those behind the gate; any other is left alone for 5 minutes."""
    u = urllib.parse.urlsplit(url)
    if closed() if ours else time.monotonic() - _silent.get(u.hostname, -1e9) < 300:
        return False
    if time.monotonic() - _reached.get(u.hostname, -1e9) < 120:
        return True
    try:
        socket.create_connection((u.hostname, u.port or (443 if u.scheme == "https" else 80)), timeout=seconds).close()
    except OSError:
        if ours:
            shut_out()
        else:
            _silent[u.hostname] = time.monotonic()
        return False
    _reached[u.hostname] = time.monotonic()
    return True


def online():
    try:
        socket.create_connection(("1.1.1.1", 443), timeout=5).close()
        return True
    except OSError:
        return False


def shut_out():
    """The servers don't answer at all any more: everyone waits, and goes slower from then on. Returns when (time)
    to try again. Without internet it's not their doing, so then only a minute."""
    ours = not online()

    def close(d, now):
        if ours:
            d["closed"] = max(d["closed"], now + 60)
        elif d["closed"] < now:                     # (not when another program has just noticed the same)
            d["gap"], d["changed"] = min(d["gap"] * 1.5, SLOWEST), now
            d["closed"] = now + CLOSED
        return d["closed"]
    return _update(close)
