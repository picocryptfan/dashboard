"""Stations that aren't in the log yet, out of what others report and what the own radio decodes: who heard each one, how far that listener is from
here, and how long ago. The nearer the listener, the better the chance to hear it here too. (The idea of a list of what is still missing is known from
Nexus; nothing of its code is in here.)"""
import time

from callsigns import country
from geo import dist_bearing
from mapview import grid_centre

HERE = "this radio"


def plain(call):
    """'EA8AAA' for 'EA8AAA/P', 'DL1AAA' for 'EA8/DL1AAA': whose station it is, wherever it stands."""
    return max((call or "").upper().strip("<> ").split("/"), key=len)


def rows(reports, decoded, calls, own, here):
    """One line for each station that isn't in the log, the likeliest first.

    reports: as PSKReporter gives them; decoded: what the own radio heard (ts, call, grid, snr, freq, band, mode); calls: all callsigns in the log;
    own: the own callsign, here: (lat, lon). A line has the fields of its best report, and call, away (km from here to who heard it, None: not known),
    by (how many heard it) and new (nobody from this country is in the log)."""
    done = {plain(c) for c in calls} | {plain(own)}
    lands = {country(c) for c in calls} | {""}
    heard = {}
    for s in decoded:
        heard.setdefault(plain(s["call"]), []).append({"ts": s["ts"], "tx": s["call"], "tx_loc": s.get("grid") or "", "rx": HERE, "rx_loc": "", "freq": s["freq"], "mode": s["mode"], "snr": s["snr"], "away": 0.0})
    for r in reports:
        if plain(r["rx"]) == plain(own):
            away = 0.0
        else:
            at = grid_centre(r["rx_loc"][:6])
            away = dist_bearing(*here, *at)[0] if at and here else None
        heard.setdefault(plain(r["tx"]), []).append({**r, "away": away})
    out = []
    for call, all_ in heard.items():
        if len(call) < 3 or call in done or not any(c.isdigit() for c in call):
            continue
        best = min(all_, key=lambda r: (r["away"] is None, r["away"] or 0, -r["ts"]))
        land = country(best["tx"])
        out.append({**best, "call": best["tx"], "by": len({r["rx"] for r in all_}), "new": land not in lands})
    return sorted(out, key=lambda r: (r["away"] is None, round((r["away"] or 0) / 50), -r["ts"]))


def ago(ts, now=None):
    m = max(0, ((now or time.time()) - ts) / 60)
    return "now" if m < 1 else f"{m:.0f} min" if m < 90 else f"{m / 60:.0f} h" if m < 36 * 60 else f"{m / 1440:.0f} days"
