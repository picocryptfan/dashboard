"""Recorded tracks: divided into legs, changed, and kept on the map as own trails and roads. No GTK in here.

A track is a GPX file any other program can read: every leg is a <trk> with its name, its note (<desc>) and, if it stays on the map,
its <type> (trail or road); notes at a place are <wpt>. In memory:
  {"name", "path", "legs": [{"name", "note", "keep": None | "trail" | "road", "pts": [(lat, lon, ele | None, time | None)]}],
   "notes": [{"lat", "lon", "text", "ts"}]}
The file as it was recorded is kept once in ~/Tracks/.originals before the first change.
"""
import glob
import json
import os
import shutil
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from xml.sax.saxutils import escape

import store
import units
from geo import dist_bearing

FOLDER = os.path.expanduser("~/Tracks")
ORIGINALS = f"{FOLDER}/.originals"
KEPT = os.environ.get("TD_KEPT") or os.path.expanduser("~/.local/share/gridsquare/own-trails.json")      # all kept legs, for the map maker
STOP_S, STOP_M = 240, 45            # staying this long within this distance is a stop: a new leg begins after it
MOST_LEGS = 40
SMALL_M = 60                        # shorter pieces between two stops are no leg


def m_apart(a, b):
    return dist_bearing(a[0], a[1], b[0], b[1])[0] * 1000


# ------------------------------------------------------------------ files
def _when(text):
    try:
        return datetime.fromisoformat(text.strip().replace("Z", "+00:00")).timestamp()
    except (AttributeError, ValueError):
        return None


def load(path):
    """The track in a GPX file, or None if there is none in it."""
    try:
        root = ET.parse(path).getroot()
    except (OSError, ET.ParseError, ValueError):
        return None
    ns = root.tag.split("}")[0] + "}" if root.tag.startswith("{") else ""

    def text(el, tag):
        t = el.find(ns + tag)
        return (t.text or "").strip() if t is not None else ""

    def points(it):
        out = []
        for p in it:
            try:
                out.append((float(p.get("lat")), float(p.get("lon")), float(text(p, "ele")) if text(p, "ele") else None, _when(text(p, "time") or None)))
            except (TypeError, ValueError):
                pass
        return out
    base = os.path.splitext(os.path.basename(path))[0]
    legs = []
    for t in root.iterfind(f"{ns}trk"):
        for seg in t.iterfind(f"{ns}trkseg"):
            pts = points(seg.iterfind(f"{ns}trkpt"))
            if len(pts) > 1:
                keep = text(t, "type").lower()
                legs.append({"name": text(t, "name"), "note": text(t, "desc"), "keep": keep if keep in ("trail", "road") else None, "pts": pts})
    for t in root.iterfind(f"{ns}rte"):
        pts = points(t.iterfind(f"{ns}rtept"))
        if len(pts) > 1:
            legs.append({"name": text(t, "name"), "note": text(t, "desc"), "keep": None, "pts": pts})
    if not legs:
        return None
    notes = []
    for w in root.iterfind(f"{ns}wpt"):
        for p in points([w]):
            notes.append({"lat": p[0], "lon": p[1], "text": text(w, "desc") or text(w, "name"), "ts": p[3]})
    notes += store.read_json(path + ".notes", [])               # written during the recording
    meta = root.find(f"{ns}metadata")
    name = text(meta, "name") if meta is not None else ""
    return {"name": name or (legs[0]["name"] if len(legs) == 1 else "") or base, "path": path, "legs": legs, "notes": notes}


def _points(pts, tag):
    for la, lo, ele, ts in pts:
        yield (f'<{tag} lat="{la:.7f}" lon="{lo:.7f}">' + (f"<ele>{ele:.1f}</ele>" if ele is not None else "")
               + (f"<time>{datetime.fromtimestamp(ts, timezone.utc):%Y-%m-%dT%H:%M:%SZ}</time>" if ts else "") + f"</{tag}>\n")


def gpx(doc):
    out = ['<?xml version="1.0" encoding="UTF-8"?>\n<gpx version="1.1" creator="Dashboard" xmlns="http://www.topografix.com/GPX/1/1">\n'
           f"<metadata><name>{escape(doc['name'])}</name></metadata>\n"]
    for n in doc["notes"]:
        when = f"<time>{datetime.fromtimestamp(n['ts'], timezone.utc):%Y-%m-%dT%H:%M:%SZ}</time>" if n.get("ts") else ""
        out.append(f'<wpt lat="{n["lat"]:.7f}" lon="{n["lon"]:.7f}">{when}<name>{escape(n["text"][:30])}</name><desc>{escape(n["text"])}</desc></wpt>\n')
    for leg in doc["legs"]:
        out.append(f"<trk><name>{escape(leg['name'])}</name>" + (f"<desc>{escape(leg['note'])}</desc>" if leg["note"] else "")
                   + (f"<type>{leg['keep']}</type>" if leg["keep"] else "") + "<trkseg>\n")
        out += _points(leg["pts"], "trkpt")
        out.append("</trkseg></trk>\n")
    out.append("</gpx>\n")
    return "".join(out)


def save(doc, folder=None):
    """Write the track; what was recorded is set aside before the first change. False: it couldn't be written."""
    path = doc["path"]
    try:
        if os.path.exists(path):
            first = os.path.join(folder or ORIGINALS, os.path.basename(path))
            if not os.path.exists(first):
                os.makedirs(os.path.dirname(first), exist_ok=True)
                shutil.copy2(path, first)
        with open(path + ".part", "w", encoding="utf-8") as f:
            f.write(gpx(doc))
            f.flush()
            os.fsync(f.fileno())
        os.replace(path + ".part", path)
        if os.path.exists(path + ".notes"):
            os.remove(path + ".notes")              # they are in the track now
        return True
    except OSError:
        return False


def remove(path):
    """Delete a track: into the folder of the originals, so that it can still be got back by hand."""
    os.makedirs(ORIGINALS, exist_ok=True)
    first = os.path.join(ORIGINALS, os.path.basename(path))
    if os.path.exists(first):
        os.remove(path)
    else:
        os.replace(path, first)


def ours(path):
    """Whether it is one of the recorded tracks (others are looked at and followed, but not changed)."""
    return os.path.dirname(os.path.abspath(path)) == FOLDER


# ------------------------------------------------------------------ legs
def name_legs(doc):
    """Legs without a name of their own are numbered."""
    n = 0
    for leg in doc["legs"]:
        n += 1
        if not leg["name"] or leg["name"].startswith("Leg ") and leg["name"][4:].isdigit() or leg["name"].startswith("track-"):
            leg["name"] = f"Leg {n}"
    return doc


def divide(leg, stop_s=STOP_S):
    """A leg divided at its stops, without the time standing still; [leg] if there were none."""
    pts = leg["pts"]
    if any(p[3] is None for p in pts):
        return [leg]
    parts, start, i = [], 0, 0
    while i < len(pts) - 1:
        j = i
        while j + 1 < len(pts) and m_apart(pts[i], pts[j + 1]) < STOP_M:
            j += 1
        if pts[j][3] - pts[i][3] >= stop_s or j == i and pts[i + 1][3] - pts[i][3] >= stop_s:
            parts.append(pts[start:i + 1])
            start = i = max(j, i + 1)
        else:
            i += 1
    parts.append(pts[start:])
    parts = [p for p in parts if len(p) > 1 and sum(m_apart(a, b) for a, b in zip(p, p[1:])) >= SMALL_M]
    if len(parts) > MOST_LEGS:
        return divide(leg, stop_s * 2)
    return [{**leg, "name": "", "pts": p} for p in parts] if len(parts) > 1 else [{**leg, "pts": parts[0]}] if parts else [leg]


def finish(path):
    """A recording has ended: load it, divided into legs at the stops. None if nothing was recorded."""
    doc = load(path)
    if doc:
        if doc["name"].startswith("Leg "):
            doc["name"] = os.path.splitext(os.path.basename(path))[0]
        doc["legs"] = [part for leg in doc["legs"] for part in divide(leg)]
        name_legs(doc)
        ts = doc["legs"][0]["pts"][0][3]
        if ts and doc["name"].startswith("track-"):
            doc["name"] = time.strftime("%a %d %b %Y, %H:%M", time.localtime(ts))
    return doc


def snapshot(doc):
    """To undo a change: points never change, so this is quick and small."""
    return {**doc, "legs": [dict(leg) for leg in doc["legs"]], "notes": [dict(n) for n in doc["notes"]]}


def cut(doc, i, k):
    """Leg i in two at its point k. False at the very ends."""
    leg = doc["legs"][i]
    if not 0 < k < len(leg["pts"]) - 1:
        return False
    old = leg["name"]
    doc["legs"][i:i + 1] = [{**leg, "pts": leg["pts"][:k + 1]}, {**leg, "pts": leg["pts"][k:], "name": "" if old.startswith("Leg ") else f"{old} (2)", "note": ""}]
    name_legs(doc)
    return True


def join(doc, i):
    """Leg i and the next one become one."""
    if i + 1 >= len(doc["legs"]):
        return False
    a, b = doc["legs"][i], doc["legs"][i + 1]
    pts = a["pts"] + (b["pts"][1:] if a["pts"][-1] == b["pts"][0] else b["pts"])
    doc["legs"][i:i + 2] = [{**a, "pts": pts, "note": "\n".join(x for x in (a["note"], b["note"]) if x), "keep": a["keep"] or b["keep"]}]
    name_legs(doc)
    return True


# ------------------------------------------------------------------ figures
def curve(pts):
    """(kilometres, km/h or None, seconds since the start or None) at every point. The speed is that over about ten seconds
    around it: from one point to the next it would jump about with the errors of the GPS."""
    km = [0.0]
    for a, b in zip(pts, pts[1:]):
        km.append(km[-1] + m_apart(a, b) / 1000)
    if any(p[3] is None for p in pts):
        return km, None, None
    t = [p[3] - pts[0][3] for p in pts]
    speed, a, b, n = [], 0, 0, len(pts)
    for i in range(n):
        while a < i and t[i] - t[a + 1] >= 5:
            a += 1
        b = max(b, i)
        while b < n - 1 and t[b] - t[i] < 5:
            b += 1
        lo = a if a < i or i == 0 else i - 1
        dt = t[b] - t[lo]
        speed.append((km[b] - km[lo]) / dt * 3600 if dt > 0 else 0.0)
    return km, speed, t


def figures(pts):
    """{"km", "s", "moving_s", "avg", "top", "climb"}; without times only the length and the climb."""
    km, speed, t = curve(pts)
    out = {"km": km[-1], "s": None, "moving_s": None, "avg": None, "top": None, "climb": climb(pts)}
    if t:
        moving = sum(b - a for a, b, ka, kb in zip(t, t[1:], km, km[1:]) if b > a and (kb - ka) / (b - a) * 3600 > 1.0)
        out.update(s=t[-1], moving_s=moving, avg=km[-1] / moving * 3600 if moving > 5 else 0.0, top=max(speed))
    return out


def climb(pts):
    """Metres climbed, without the wander of the GPS height (steps under 5 m)."""
    up, low = 0.0, None
    for p in pts:
        e = p[2]
        if e is None:
            continue
        if low is None or e < low:
            low = e
        elif e - low >= 5:
            up, low = up + e - low, e
    return up


def lasted(s):
    """"1 h 05 min", "12 min", "40 s"."""
    return f"{s // 3600:.0f} h {s % 3600 // 60:02.0f} min" if s >= 3600 else f"{s / 60:.0f} min" if s >= 90 else f"{s:.0f} s"


def told(f):
    """Those figures in words."""
    out = [units.far(f['km'] * 1000) ]
    if f["s"] is not None:
        out += [lasted(f["s"]), f"average {units.fast(f['avg'])}, top {units.fast(f['top'])}"]
    if f["climb"] >= 10:
        out.append(f"climb {units.height(f['climb'])}")
    return " · ".join(out)


# ------------------------------------------------------------------ own trails and roads on the map
def thin(pts, step_m=6):
    """Fewer points: those nearly on a straight line go (Douglas-Peucker, without recursion)."""
    import numpy as np
    if len(pts) < 3:
        return [p[:2] for p in pts]
    a = np.array([p[:2] for p in pts]) * (111200, 111200 * np.cos(np.radians(pts[0][0])))
    keep, todo = {0, len(pts) - 1}, [(0, len(pts) - 1)]
    while todo:
        i, j = todo.pop()
        if j - i < 2:
            continue
        d, p = a[j] - a[i], a[i + 1:j] - a[i]
        n = np.hypot(*d)
        off = np.abs(p[:, 0] * d[1] - p[:, 1] * d[0]) / n if n > 1 else np.hypot(p[:, 0], p[:, 1])
        k = int(off.argmax())
        if off[k] > step_m:
            keep.add(i + 1 + k)
            todo += [(i, i + 1 + k), (i + 1 + k, j)]
    return [(round(pts[i][0], 6), round(pts[i][1], 6)) for i in sorted(keep)]


def gather(folder=FOLDER, dest=KEPT):
    """Collect the kept legs of all tracks into one small file for the map. Returns them."""
    out = []
    for path in sorted(glob.glob(f"{folder}/*.gpx")):
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                if "<type>" not in f.read():            # quick: most tracks have none
                    continue
        except OSError:
            continue
        doc = load(path)
        for i, leg in enumerate(doc["legs"] if doc else ()):
            if leg["keep"]:
                out.append({"name": "" if leg["name"].startswith("Leg ") and leg["name"][4:].isdigit() else leg["name"], "note": leg["note"],
                            "keep": leg["keep"], "path": path, "leg": i, "km": round(figures(leg["pts"])["km"], 2), "pts": thin(leg["pts"])})
    if not store.READONLY:
        store.write_json(dest, out)
    return out


_kept = [None, []]


def kept(path=KEPT):
    """The kept legs as last gathered. Read again only when they changed."""
    try:
        made = os.stat(path).st_mtime_ns
    except OSError:
        return []
    if _kept[0] != (path, made):
        try:
            with open(path) as f:
                _kept[:] = (path, made), json.load(f)
        except (OSError, ValueError):
            return []
    return _kept[1]
