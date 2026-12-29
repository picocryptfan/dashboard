"""Radio line of sight between two points over the offline elevation data.
Accounts for earth curvature (k-factor refraction) and the first Fresnel zone."""
import math

import dem
from geo import dist_bearing

R_KM = 6371.0


def check(a, b, h_a=2.0, h_b=10.0, freq_mhz=146.0, k=4 / 3, samples=400):
    """a, b: (lat, lon). h_a/h_b: antenna heights above ground (m).
    Returns dict with arrays (km, terrain+bulge, los line, fresnel radius) and the verdict, or None."""
    D, _ = dist_bearing(*a, *b)
    if D <= 0.01:
        return None
    n = max(20, min(samples, int(D * 1000 / 25)))
    d, terr = [], []
    for i in range(n + 1):
        t = i / n
        e = dem.elevation(a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)
        d.append(D * t)
        terr.append(e)
    known = [e for e in terr if e is not None]
    if len(known) < n * 0.6:
        return None
    last = known[0]
    for i, e in enumerate(terr):      # bridge small gaps
        if e is None:
            terr[i] = last
        else:
            last = e
    terr = [max(0.0, e) for e in terr]     # sea surface for water
    ea, eb = terr[0] + h_a, terr[-1] + h_b
    f_ghz = freq_mhz / 1000
    out_ground, out_los, out_fr = [], [], []
    worst = (float("inf"), 0, 0.0)          # (clearance / fresnel, index, clearance m)
    for i, di in enumerate(d):
        d1, d2 = di, D - di
        bulge = d1 * d2 / (2 * k * R_KM) * 1000           # m
        g = terr[i] + bulge
        line = ea + (eb - ea) * (di / D)
        fr = 17.32 * math.sqrt(d1 * d2 / (f_ghz * D)) if 0 < di < D else 0.0
        out_ground.append(g)
        out_los.append(line)
        out_fr.append(fr)
        if 0 < i < n:
            c = line - g
            ratio = c / fr if fr > 0 else float("inf")
            if ratio < worst[0]:
                worst = (ratio, i, c)
    ratio, wi, clr = worst
    if ratio == float("inf"):
        ratio = 1.0
    if clr < 0:
        verdict, ok = "Blocked", 0
    elif ratio < 0.6:
        verdict, ok = "Marginal (Fresnel zone obstructed)", 1
    else:
        verdict, ok = "Clear line of sight", 2
    # radio horizon distance for each antenna (km)
    horizon = math.sqrt(2 * k * R_KM * h_a / 1000) + math.sqrt(2 * k * R_KM * h_b / 1000)
    t = wi / n
    return {"d": d, "ground": out_ground, "terrain": terr, "los": out_los, "fresnel": out_fr,
            "verdict": verdict, "ok": ok, "worst_km": d[wi], "worst_clear_m": clr, "worst_ratio": ratio,
            "worst_pt": (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t),
            "km": D, "a": tuple(a), "b": tuple(b), "h_a": h_a, "h_b": h_b, "freq": freq_mhz,
            "horizon_km": horizon}
