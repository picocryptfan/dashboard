"""A newer version of the dashboard: looked for on the project's page, fetched, and put in place of this one.

Nothing is ever installed without a tap. The version before is kept, so that there is a way back. The person's own data and settings
lie elsewhere and stay as they are. A copy without the file VERSION is looked after by hand and is left alone.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import urllib.request

import missing
import store

HERE = os.path.dirname(os.path.abspath(__file__))
WORK = os.path.expanduser("~/.cache/gridsquare/update")
BEFORE = os.path.expanduser("~/.local/share/gridsquare-before")
MOST = 300 << 20                # bytes: more than this is not the dashboard
PARTS = re.compile(r"v?(\d+)\.(\d+)\.(\d+)(?:-(alpha|beta|rc)\.?(\d+))?")


def mine(folder=HERE):
    """The version of this copy, or None when it has none."""
    try:
        with open(f"{folder}/VERSION") as f:
            v = f.read().strip()
    except OSError:
        return None
    return v if PARTS.fullmatch(v) else None


def order(version):
    """To compare versions: 0.1.0-beta.2 < 0.1.0-beta.10 < 0.1.0-rc.1 < 0.1.0 < 0.1.1."""
    m = PARTS.fullmatch(version)
    if not m:
        return ()
    return (int(m[1]), int(m[2]), int(m[3]), {"alpha": 0, "beta": 1, "rc": 2, None: 3}[m[4]], int(m[5] or 0))


def _get(url, most):
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": store.UA}), timeout=40) as r:
        data = r.read(most + 1)
    if len(data) > most:
        raise ValueError("much larger than expected")
    return data


def newer(have, get=_get):
    """The newest release above this version, or None: {"version", "words", "url", "date"}. Who has a finished version isn't offered betas."""
    who = missing.PROJECT.rstrip("/").removeprefix("https://github.com/")
    best = None
    for r in json.loads(get(f"https://api.github.com/repos/{who}/releases?per_page=30", 4 << 20)):
        v = (r.get("tag_name") or "").removeprefix("v")
        if r.get("draft") or not order(v) or order(v) <= order(have) or (order(v)[3] < 3 and order(have)[3] == 3):
            continue
        if best is None or order(v) > order(best["version"]):
            best = {"version": v, "words": (r.get("body") or "").strip(), "date": (r.get("published_at") or "")[:10], "url": f"https://github.com/{who}/archive/refs/tags/{r['tag_name']}.tar.gz"}
    return best


def fetch(release, get=_get):
    """Downloads and unpacks the release; returns its folder. Refuses what isn't a whole dashboard of a newer version."""
    shutil.rmtree(WORK, ignore_errors=True)
    os.makedirs(WORK)
    path = f"{WORK}/new.tar.gz"
    with open(path, "wb") as f:
        f.write(get(release["url"], MOST))
    with tarfile.open(path) as t:
        t.extractall(f"{WORK}/new", filter="data")          # nothing outside this folder, no devices, no odd rights
    os.remove(path)
    inside = os.listdir(f"{WORK}/new")
    top = f"{WORK}/new/{inside[0]}" if len(inside) == 1 else ""
    if not top or not all(os.path.isfile(f"{top}/{f}") for f in ("install.sh", "dashboard/gridsquare.py", "dashboard/VERSION")):
        raise ValueError("this is not a whole dashboard")
    v = mine(f"{top}/dashboard")
    if v != release["version"]:
        raise ValueError(f"it says {v} inside, not {release['version']}")
    r = subprocess.run([sys.executable, "-I", "-m", "compileall", "-q", "-l", f"{top}/dashboard"], capture_output=True, text=True, timeout=300)
    if r.returncode:
        raise ValueError("it can't be read by this computer's Python: " + (r.stdout + r.stderr).strip()[-200:])
    shutil.rmtree(f"{top}/dashboard/__pycache__", ignore_errors=True)
    return top


def put_in(top, here=HERE, before=BEFORE):
    """Keeps this version, then lets the new one install itself. Returns what the installer said. When it fails, this version is there again."""
    if mine(here) != mine(f"{top}/dashboard") or not earlier(before):       # the same again doesn't push out the one before it
        shutil.rmtree(before + ".part", ignore_errors=True)
        shutil.copytree(here, before + ".part", ignore=shutil.ignore_patterns("__pycache__"), symlinks=True)
        shutil.rmtree(before, ignore_errors=True)
        os.rename(before + ".part", before)
    keys = "--with-tabkeys" if os.path.exists(os.path.expanduser("~/.local/share/tabkeys/tabkeys.py")) else "--without-tabkeys"
    try:
        r = subprocess.run(["sh", f"{top}/install.sh", keys], env={**os.environ, "NO_START": "1"}, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=600)
        said = (r.stdout + r.stderr).strip()
        if r.returncode or mine(here) != mine(f"{top}/dashboard"):
            raise RuntimeError(said[-400:] or "the installer stopped")
    except Exception:
        back(here, before)
        raise
    shutil.rmtree(WORK, ignore_errors=True)
    return said


def earlier(before=BEFORE):
    """The version that was here before, when there is a way back to it."""
    return mine(before) if os.path.isfile(f"{before}/gridsquare.py") else None


def back(here=HERE, before=BEFORE):
    """The version before is put in place again. What only the newer one had goes."""
    if not os.path.isfile(f"{before}/gridsquare.py"):
        raise ValueError("no earlier version is kept")
    for path, _dirs, files in os.walk(here):
        for f in files:
            if not os.path.exists(os.path.join(before, os.path.relpath(os.path.join(path, f), here))) and f.endswith((".py", ".css", ".pyc")):
                os.remove(os.path.join(path, f))
    shutil.copytree(before, here, dirs_exist_ok=True, symlinks=True)
