"""The marine forecast in a NAVTEX message, as Environment Canada writes it for the coast stations: for each region the wind, the waves and what falls, with the
hours in UTC. read(text, at) gives the same kind of report as the spoken forecast (marine_radio.py), so the map draws both alike.

A letter that didn't come through is "_" (navtex.py). A step with one in it is "unclear", never guessed; a name still counts when only one region fits."""
import re
from datetime import datetime, timedelta, timezone

import marine_radio

DIRS = {"N": 0, "NE": 45, "E": 90, "SE": 135, "S": 180, "SW": 225, "W": 270, "NW": 315}
HALF = {"N": "northern half", "S": "southern half", "E": "eastern half", "W": "western half", "NE": "northeastern half", "NW": "northwestern half",
        "SE": "southeastern half", "SW": "southwestern half"}
_VALID = re.compile(r"\bVLD\s+([0-9_]{2}/[0-9_]{2}Z)\s*-\s*([0-9_]{2}/[0-9_]{2}Z)")
_TIME = re.compile(r"([0-9_]{2}/[0-9_]{2}Z)")
_SPAN = re.compile(r"([0-9_]{2}/[0-9_]{2}Z)\s*-\s*([0-9_]{2}/[0-9_]{2}Z)\s*([^.]*)")
_WIND = re.compile(r"(?:(LGT)|(VRB|NE|NW|SE|SW|N|E|S|W)(\d{1,3})(?:-(\d{1,3}))?)\b")
_GUST = re.compile(r"\bG(\d{2,3})\b")
_WAVES = re.compile(r"(\d{1,2}(?:\.\d)?)(?:-(\d{1,2}(?:\.\d)?))?(?![\d/])")
# as in airport reports: with SH (showers), FZ (freezing) and BL (blowing) in front or not
_SNOW, _RAIN = re.compile(r"\b[-+]?(?:SH|BL)?(?:SN|SG|SQ)\w*|\bFLRY\b|\bSNOW\b"), re.compile(r"\b[-+]?(?:SH|FZ)?(?:RA|DZ)\w*|\bTSTM\b|\bRAIN\b|\bSHWRS?\b")


def moment(words, near):
    """"30/19Z" as a time, in the month that brings it nearest to the message; None if a digit is missing."""
    m = re.fullmatch(r"(\d\d)/(\d\d)Z", words)
    if not m or not 1 <= int(m[1]) <= 31 or int(m[2]) > 24:
        return None
    base, found = datetime.fromtimestamp(near, timezone.utc), []
    for months in (-1, 0, 1):
        n = base.year * 12 + base.month - 1 + months
        try:
            found.append(datetime(n // 12, n % 12 + 1, int(m[1]), tzinfo=timezone.utc) + timedelta(hours=int(m[2])))
        except ValueError:
            pass                                # no 31st in that month
    best = min(found, key=lambda d: abs(d.timestamp() - near), default=None)
    return best and datetime.fromtimestamp(best.timestamp())        # local and without a zone, as marine_radio has them


def _known(name, zones):
    """The region this means: exactly, or with lost letters if only one fits."""
    shape = re.compile("".join("." if c == "_" else re.escape(c) for c in " ".join(re.sub(r"[^A-Z_ ]", " ", name).split())))
    fits = [z for z in zones if shape.fullmatch(marine_radio.plain(z).upper())]
    return fits[0] if len(fits) == 1 and name.count("_") <= max(1, len(name) // 6) else None


def regions(line, zones=marine_radio.ZONES):
    """[(region, half)] a heading names: "HECATE STRAIT, JUAN DE FUCA STRAIT-W:"; a name nobody knows is left out."""
    out = []
    for name in line.rstrip(": ").split(","):
        name = " ".join(name.split())
        z = _known(name, zones)
        m = None if z else re.fullmatch(r"(.+?)-(NE|NW|SE|SW|N|E|S|W)", name)
        if m:
            z = _known(m[1], zones)
        if z:
            out.append((z, HALF[m[2]] if m else ""))
    return out


def _steps(body, begins, near, value):
    """[(time, value)]: what is there at first, then each change with its hour in front."""
    out, t = [], begins
    for i, bit in enumerate(_TIME.split(" ".join(body.split()))):
        if i % 2:
            t = moment(bit, near)
        elif bit.strip(" ."):
            v = value(bit.strip(" .")) if t else None
            t = t or (out[-1][0] if out else begins)
            if out and out[-1][0] and t < out[-1][0]:
                t, v = out[-1][0], None         # not in order: a digit came through wrong
            out.append((t, v or {"unclear": bit.strip(" .")}))
    return out


def _wind(words):
    m = _WIND.match(words)
    if not m or "_" in words:
        return None
    if m[1]:
        v = {"kn": 5, "to": 10, "dir": None}
    else:
        a, b = int(m[3]), int(m[4] or m[3])
        if a % 5 or b % 5 or not 5 <= a <= b <= 120:
            return None
        v = {"kn": a, "to": b, "dir": DIRS.get(m[2])}
    gust, rest = _GUST.search(words), words[m.end():].strip(" .")
    return {**v, **({"gust": int(gust[1])} if gust else {}), **({"but": rest} if rest else {})}


def _waves(words):
    m = _WAVES.match(words)
    if not m or "_" in words:
        return None
    a, b = float(m[1]), float(m[2] or m[1])
    return {"m": a, "to": b} if 0 <= a <= b <= 18 and b - a <= 6 else None


def _sky(body, near):
    """[(from, to, {"snow": …, "rain": …, "text": …})]: what falls, and for how long. How much isn't said."""
    out = []
    for a, b, words in _SPAN.findall(" ".join(body.split())):
        t0, t1 = moment(a, near), moment(b, near)
        if t0 and t1 and t0 < t1:
            certain = re.sub(r"\bRISK [^/ ]+", "", words)         # a risk of it isn't it
            out.append((t0, t1, {"snow": bool(_SNOW.search(certain)), "rain": bool(_RAIN.search(certain)), "text": words.strip()}))
    return out


def read(text, at, zones=marine_radio.ZONES):
    """None if there is no such forecast in it, else (valid from, valid until, reports)."""
    text = text.upper().replace("\r", "")
    v = _VALID.search(text)
    begins, until = (moment(v[1], at), moment(v[2], at)) if v else (None, None)
    if not begins or not until or not begins < until:
        return None
    out, waves = {}, False
    wave_from = begins
    blocks = re.split(r"\n(?=[^\n:.]{3,}:[ ]*(?:\n|$)|WAVES\(M\))", text)
    for b in blocks:
        if b.startswith("WAVES(M)"):
            waves = True
            m = _VALID.search(b)
            wave_from = m and moment(m[1], at) or begins
            continue
        head, _, body = b.partition("\n")
        # a heading may go on over the line: "HECATE STRAIT,\nBOWIE:" is cut before its last line
        where = regions(head, zones) if head.rstrip().endswith(":") else []
        body = re.split(r"\n\s*(?:END|NNNN)\b", body)[0]
        for key in where:
            r = out.setdefault(key, {"zone": key[0], "part": key[1], "warnings": [], "wind": [], "seas": [], "sky": [], "text": "", "start": 0, "end": 0})
            r["text"] = (r["text"] + "\n" + b.strip()).strip()
            if waves:
                r["seas"] = _steps(body, wave_from, at, _waves)
                continue
            parts = dict(re.findall(r"^(WNG|WND|VIS):[ ]*(.*?)(?=^[A-Z]{3}:|\Z)", body, re.M | re.S))
            w = " ".join(parts.get("WNG", "").split()).strip(" .")
            if w and w != "NIL" and "_" not in w:
                r["warnings"] = [x.strip().lower() + " warning" for x in re.split(r"[,/]", w)]
            r["wind"] = _steps(parts.get("WND", ""), begins, at, _wind)
            r["sky"] = _sky(parts.get("VIS", ""), at)
    reports = [r for r in out.values() if r["wind"] or r["seas"] or r["sky"]]
    for r in reports:
        r["sure"] = "_" not in r["text"]
        gusts = [s["gust"] for _t, s in r["wind"] if "gust" in s]
        if gusts:
            r["gust"] = max(gusts)
    return (begins.timestamp(), until.timestamp(), reports) if reports else None


def falls(reports_sky, t):
    """What falls at datetime t: {"snow", "rain", "text"} or None."""
    return next((v for a, b, v in reports_sky if a <= t < b and (v["snow"] or v["rain"])), None)
