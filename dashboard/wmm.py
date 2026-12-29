"""Offline magnetic declination from the World Magnetic Model (WMM.COF).
Port of NOAA's classic geomag routine. Declination is + east, - west (degrees)."""
import math
import os
from datetime import datetime, timezone

MAXORD = 12


class WMM:
    def __init__(self, path=os.path.join(os.path.dirname(__file__), "WMM.COF")):
        c = [[0.0] * 13 for _ in range(13)]
        cd = [[0.0] * 13 for _ in range(13)]
        with open(path) as f:
            self.epoch = float(f.readline().split()[0])
            for line in f:
                v = line.split()
                if not v or v[0].startswith("9999") or len(v) < 6:
                    break
                n, m = int(v[0]), int(v[1])
                gnm, hnm, dgnm, dhnm = map(float, v[2:6])
                if m <= n:
                    c[m][n] = gnm
                    cd[m][n] = dgnm
                    if m != 0:
                        c[n][m - 1] = hnm
                        cd[n][m - 1] = dhnm
        snorm = [0.0] * 169
        k = [[0.0] * 13 for _ in range(13)]
        fn = [0.0] * 13
        fm = [0.0] * 13
        snorm[0] = 1.0
        for n in range(1, MAXORD + 1):
            snorm[n] = snorm[n - 1] * (2 * n - 1) / n
            j = 2
            for m in range(0, n + 1):
                k[m][n] = ((n - 1) ** 2 - m ** 2) / ((2 * n - 1) * (2 * n - 3))
                if m > 0:
                    flnmj = ((n - m + 1) * j) / (n + m)
                    snorm[n + m * 13] = snorm[n + (m - 1) * 13] * math.sqrt(flnmj)
                    j = 1
                    c[n][m - 1] *= snorm[n + m * 13]
                    cd[n][m - 1] *= snorm[n + m * 13]
                c[m][n] *= snorm[n + m * 13]
                cd[m][n] *= snorm[n + m * 13]
            fn[n] = n + 1
            fm[n] = n
        k[1][1] = 0.0
        self.c, self.cd, self.k, self.fn, self.fm, self.snorm = c, cd, k, fn, fm, snorm

    def declination(self, lat, lon, alt_km=0.0, year=None):
        if year is None:
            d = datetime.now(timezone.utc)
            year = d.year + (d.timetuple().tm_yday - 1) / 365.25
        c, cd, k, fn, fm = self.c, self.cd, self.k, self.fn, self.fm
        p = list(self.snorm)
        dp = [[0.0] * 13 for _ in range(13)]
        tc = [[0.0] * 13 for _ in range(13)]
        sp = [0.0] * 13
        cp = [0.0] * 13
        pp = [0.0] * 13
        cp[0] = 1.0
        pp[0] = 1.0
        p[0] = 1.0
        dt = year - self.epoch
        rlat, rlon = math.radians(lat), math.radians(lon)
        srlon, crlon = math.sin(rlon), math.cos(rlon)
        srlat, crlat = math.sin(rlat), math.cos(rlat)
        srlat2, crlat2 = srlat * srlat, crlat * crlat
        sp[1], cp[1] = srlon, crlon
        a, b, re = 6378.137, 6356.7523142, 6371.2
        a2, b2 = a * a, b * b
        c2 = a2 - b2
        a4, b4 = a2 * a2, b2 * b2
        c4 = a4 - b4
        q = math.sqrt(a2 - c2 * srlat2)
        q1 = alt_km * q
        q2 = ((q1 + a2) / (q1 + b2)) ** 2
        ct = srlat / math.sqrt(q2 * crlat2 + srlat2)
        st = math.sqrt(1.0 - ct * ct)
        r2 = alt_km * alt_km + 2.0 * q1 + (a4 - c4 * srlat2) / (q * q)
        r = math.sqrt(r2)
        dd = math.sqrt(a2 * crlat2 + b2 * srlat2)
        ca = (alt_km + dd) / r
        sa = c2 * crlat * srlat / (r * dd)
        for m in range(2, MAXORD + 1):
            sp[m] = sp[1] * cp[m - 1] + cp[1] * sp[m - 1]
            cp[m] = cp[1] * cp[m - 1] - sp[1] * sp[m - 1]
        aor = re / r
        ar = aor * aor
        br = bt = bp = bpp = 0.0
        for n in range(1, MAXORD + 1):
            ar *= aor
            for m in range(0, n + 1):
                if n == m:
                    p[n + m * 13] = st * p[n - 1 + (m - 1) * 13]
                    dp[m][n] = st * dp[m - 1][n - 1] + ct * p[n - 1 + (m - 1) * 13]
                elif n == 1 and m == 0:
                    p[n + m * 13] = ct * p[n - 1 + m * 13]
                    dp[m][n] = ct * dp[m][n - 1] - st * p[n - 1 + m * 13]
                elif n > 1 and n != m:
                    if m > n - 2:
                        p[n - 2 + m * 13] = 0.0
                        dp[m][n - 2] = 0.0
                    p[n + m * 13] = ct * p[n - 1 + m * 13] - k[m][n] * p[n - 2 + m * 13]
                    dp[m][n] = ct * dp[m][n - 1] - st * p[n - 1 + m * 13] - k[m][n] * dp[m][n - 2]
                tc[m][n] = c[m][n] + dt * cd[m][n]
                if m != 0:
                    tc[n][m - 1] = c[n][m - 1] + dt * cd[n][m - 1]
                par = ar * p[n + m * 13]
                if m == 0:
                    temp1 = tc[m][n] * cp[m]
                    temp2 = tc[m][n] * sp[m]
                else:
                    temp1 = tc[m][n] * cp[m] + tc[n][m - 1] * sp[m]
                    temp2 = tc[m][n] * sp[m] - tc[n][m - 1] * cp[m]
                bt -= ar * temp1 * dp[m][n]
                bp += fm[m] * temp2 * par
                br += fn[n] * temp1 * par
                if st == 0.0 and m == 1:
                    pp[n] = pp[n - 1] if n == 1 else ct * pp[n - 1] - k[m][n] * pp[n - 2]
                    bpp += fm[m] * temp2 * ar * pp[n]
        bp = bpp if st == 0.0 else bp / st
        bx = -bt * ca - br * sa
        by = bp
        return math.degrees(math.atan2(by, bx))
