"""The Coast Guard's transmitters of all of Canada: which channel, which times. coast.json is made from its "Radio Aids to Marine Navigation" (tools/make_coast.py)."""
import json
import os
import time

from geo import km_apart

try:
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "coast.json"), encoding="utf8") as _f:
        _all = json.load(_f)
except (OSError, ValueError):
    _all = {}
EDITION = _all.get("edition", "")
STEADY = [tuple(x) for x in _all.get("steady", ())]         # the forecast on VHF, over and over: (name, channel, lat, lon)
NAVTEX = [tuple(x) for x in _all.get("navtex", ())]         # (letter, kHz, name, lat, lon, language)
VOICE = [tuple(x) for x in _all.get("voice", ())]           # on shortwave at fixed times: (name, kHz, lat, lon, [[UTC, [what]]])
NAVTEX_KM, VOICE_KM = 900, 600          # so far they carry, more by night


def minutes(letter):
    """NAVTEX: each letter has its ten minutes in every four hours, everywhere in the world. Minutes after 00:00 UTC."""
    return (ord(letter) - 65) * 10 if "A" <= letter <= "X" else None


def next_navtex(letter, now=None):
    """The next time this station begins, in seconds since 1970."""
    now = time.time() if now is None else now
    m = minutes(letter)
    if m is None:
        return None
    t = now // 14400 * 14400 + m * 60
    return t if t > now else t + 14400


def navtex_hz(settings):
    """The NAVTEX frequency the user chose on the page, 518 kHz until then."""
    return int(((settings.get("coast") or {}).get("khz") or {}).get("navtex", 518_000))


def navtex_name(letter, khz=518, here=None):
    """The name of the station with this letter, or "": the letters are used again all over the world, so it has to be one that can be heard here."""
    near = sorted((km_apart(*here, la, lo) if here else 0, name) for a, k, name, la, lo, _l in NAVTEX if a == letter and (k == 490) == (khz == 490))
    return near[0][1] if near and near[0][0] < 2 * NAVTEX_KM else ""


def navtex_near(here, now=None):
    """[(km, letter, kHz, name, language, next time)] of the stations in range, the nearest first."""
    if not here:
        return []
    return sorted((round(km), a, khz, name, lang, next_navtex(a, now)) for a, khz, name, la, lo, lang in NAVTEX if (km := km_apart(*here, la, lo)) < NAVTEX_KM)


def voice_next(here, now=None, ahead=3600):
    """[(time, kHz, name, [what], km)]: what begins on shortwave within the next hour, in range."""
    now = time.time() if now is None else now
    found = []
    for name, khz, la, lo, times in VOICE if here else ():
        km = km_apart(*here, la, lo)
        if km > VOICE_KM:
            continue
        for hm, what in times:
            t = now // 86400 * 86400 + int(hm[:2]) * 3600 + int(hm[3:]) * 60
            t += 86400 if t < now else 0
            if t - now <= ahead:
                found.append((t, khz, name, what, round(km)))
    return sorted(found)


# weather fax: NWS, "Worldwide Marine Radiofacsimile Broadcast Schedules", March 2025. (name, call sign, lat, lon, [kHz], how far it carries in km)
FAX = [("Sydney, Canada", "VCO", 46.19, -59.90, (4416, 6915.1), 3000), ("Boston", "NMF", 41.71, -70.50, (4235, 6340.5, 9110, 12750), 5000),
       ("New Orleans", "NMG", 29.88, -89.95, (4317.9, 8503.9, 12789.9, 17146.4), 5000), ("Point Reyes, California", "NMC", 37.92, -122.73, (4346, 8682, 12786, 17151.2, 22527), 6000),
       ("Kodiak, Alaska", "NOJ", 57.78, -152.53, (2054, 4298, 8459, 12412.5), 5000), ("Honolulu", "KVM70", 21.44, -158.09, (9982.5, 11090, 16135), 7000),
       ("Northwood, England", "GYA", 51.5, -0.3, (2618.5, 4610, 8040, 11086.5), 5000), ("Hamburg", "DDH, DDK", 53.68, 9.81, (3855, 7880), 4000), ("Athens", "SVJ4", 37.6, 23.7, (4481, 8105), 3500),
       ("Tokyo", "JMH", 36.2, 139.8, (3622.5, 7795, 13988.5), 6000), ("Charleville, Australia", "VMC", -26.33, 146.27, (2628, 5100, 11030, 13920, 20469), 6000),
       ("Wiluna, Australia", "VMW", -26.33, 120.55, (5755, 7535, 10555, 15615, 18060), 6000)]
FAX_NOTE = {c: "The United States planned to end its fax broadcasts late in 2026." for c in ("NMF", "NMG", "NMC", "NOJ", "KVM70")}


def fax_near(here):
    """The fax stations, the nearest first."""
    return sorted(FAX, key=lambda f: km_apart(*here, f[2], f[3])) if here else list(FAX)


def fax_best(khz, hour):
    """Which of a station's frequencies carries best at this hour (local): low ones by night, high ones by day."""
    want = 9000 if 8 <= hour < 18 else 4500 if hour >= 21 or hour < 5 else 6500
    return min(khz, key=lambda k: abs(k - want))
