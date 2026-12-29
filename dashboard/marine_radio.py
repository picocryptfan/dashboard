"""Turns the words of a marine weather broadcast (VHF 21B, 25B, 28B, 83B) into forecasts for the map.

parse() takes what the speech recognition wrote down. Radio speech gets misheard, so nothing is guessed:
  * a forecast belongs to a zone only if that zone's name was said; otherwise it is kept as "zone not clear"
  * winds must be steps of 5 knots, as these forecasts always are, and waves must be believable
  * a change that wasn't understood is marked "not clear" and never skipped, or the wind would look too low
  * a forecast that seems to start again without a zone name belongs to a zone whose name was missed
  * the broadcast repeats: when a zone is heard twice, only what was the same both times counts as sure
Every report keeps its exact words and where they are in the recording, so they can be read and played back.
"""
import json
import os
import re
import time
import unicodedata
from datetime import datetime, timedelta
from difflib import SequenceMatcher

from geo import km_apart

FOLDER = os.path.expanduser("~/.cache/gridsquare/marine-radio")        # where marine_listen.py keeps what it heard
with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "marine_zones.json")) as _f:
    SHAPES = json.load(_f)["zones"]         # the official zones of all of Canada
ZONES = list(SHAPES)
PARTS = ["eastern half", "western half", "northern half", "southern half", "northwestern half", "southeastern half",
         "northeastern half", "southwestern half"]
HEARD_KM = 900          # a broadcast speaks of the zones around here


def near(here, km=HEARD_KM):
    """The zones a broadcast heard here can be about: some names of far ones ("Central", "Banks") are ordinary words. here: (lat, lon) or None."""
    return [z for z in ZONES if not here or any(km_apart(*here, *p) < km for rings in SHAPES[z].values() for r in rings for p in r[::6])]


ALIKE = 0.78            # how alike two spellings must be ("Hecate Street" is Hecate Strait)
DIRS = {"north": 0, "northeast": 45, "east": 90, "southeast": 135, "south": 180, "southwest": 225, "west": 270,
        "northwest": 315}
UNITS = {w: i for i, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen "
                                    "fourteen fifteen sixteen seventeen eighteen nineteen".split())}
TENS = {w: 10 * i for i, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)}
DAYS = "monday tuesday wednesday thursday friday saturday sunday".split()
_DIR = r"(north|south)?[ -]?(east|west|north|south)(?:erly)?"
_CHANGES = r"increas(?:ing|es|e)|diminish(?:ing|es|e)|becoming|buildings?|subsiding|veering|backing|easing|rising"
_WIND = re.compile(r"\s*(?:to )?(?:(light)\b|" + _DIR + r"\s+(\d+)\b(?:\s*(?:to|-)\s*(\d+)\b)?)")
_SEAS = re.compile(r"\s*(?:to |for |near |about )?(\d+(?:\.\d)?)\b(?:\s*(?:to|-)\s*(\d+(?:\.\d)?)\b)?")
_SPLIT = re.compile(r"\b(?:" + _CHANGES + r"|then|into|and(?= (?:to|for)\b))(?:\s+(?:" + _CHANGES + r"))?\b")
_GUST = re.compile(r"gust(?:s|ing)?\s+(?:to|of|up to)\s+(\d+)")
_WARNING = re.compile(r"(?:a )?((?:strong wind|gale|storm|hurricane force wind|freezing spray) (?:warning|watch))")
# what a sentence is about; the first word can be misheard ("Rain's increasing to south 50 knots")
_ABOUT_SEAS = re.compile(r"(?:seas?|waves?)\b|.*\b(?:buildings?|subsiding|met(?:re|er)s?)\b.*\d|.*\d.*\bmet(?:re|er)s?\b")
_ABOUT_WIND = re.compile(r"winds?\b|.*\b(?:increas|diminish|veering|backing|gust|knots).*\d|.*\d.*\b(?:knots|gusts)\b")
_ABOUT_SKY = re.compile(r".*\b(?:rain|snow|fog|showers?|flurries|drizzle|visibility|patch\w*|freezing|ice|cloudy|"
                        r"temperatures?|weather|forecasts?|outlook|synopsis|warnings?|low|high|ridge|trough)\b")
_BODY = re.compile(r"\b(?:strong wind|gale|storm|hurricane|freezing spray|winds?|seas?|waves)\b", re.I)
_ANEW = re.compile(r"(?:winds?|seas?|waves?)\s+(?:light\b|\d|" + _DIR + r"\b)")
_WHEN = re.compile(r"\b(?:(early|late|near|by)\s+)?(?:(this|" + "|".join(DAYS) + r")\s+)?"
                   r"(midnight|noon|overnight|morning|afternoon|evening|tonight)s?\b"
                   r"(?:\s+(" + "|".join(DAYS) + r"))?")


def digits(text):
    """Lower case, with spoken numbers as digits: "Thirty-five knots" -> "35 knots"."""
    words, out = re.findall(r"[a-z']+|\d+(?:\.\d+)?|[.,;:-]", text.lower()), []
    i = 0
    while i < len(words):
        w = words[i]
        if w in TENS:
            n = TENS[w]
            j = i + 1 + (i + 1 < len(words) and words[i + 1] == "-")
            if j < len(words) and 0 < UNITS.get(words[j], 0) < 10:
                n, i = n + UNITS[words[j]], j
            out.append(str(n))
        elif w in UNITS:
            out.append(str(UNITS[w]))
        else:
            out.append(w)
        i += 1
    text = re.sub(r"\s+([.,;:])", r"\1", " ".join(out))
    return re.sub(r"\b(?:lakes?|lanes?|lades?)(?= (?:this|overnight|" + "|".join(DAYS) + r")\b)", "late", text)


def alike(a, b):
    return SequenceMatcher(None, a, b).ratio()


_TOWARDS = re.compile(r"\b(?:north|south)?(?:east|west|north|south)|\bmid\b")


def plain(name):
    name = unicodedata.normalize("NFD", name.lower().replace("-", " "))
    return " ".join(re.sub(r"[^a-z ]", "", name).split())


def _zone(names, words):
    """(zone, how many words it took) for the name the words start with, None if they start with none.
    The zone is None if two names are about equally likely, or if it isn't the direction that was said."""
    found = []
    for name in names:
        p = plain(name)
        n = len(p.split())
        likely = [(alike(p, " ".join(words[:k])), -abs(k - n), k) for k in (n - 1, n, n + 1) if 0 < k <= len(words)]
        if likely and max(likely)[0] >= ALIKE:
            found.append((max(likely)[0], name, max(likely)[2]))
    if not found:
        return None
    found.sort(key=lambda x: -x[0])
    best, name, k = found[0]
    sure = best == 1 or len(found) == 1 or best - found[1][0] >= 0.05
    same = _TOWARDS.findall(plain(name)) == _TOWARDS.findall(" ".join(words[:k]))       # "Southeast Coast" isn't Southwest
    return (name if sure and same else None), k


def _part(words):
    """Which half these words name: one of PARTS, "?" if that isn't clear, or None if they name no half."""
    if len(words) > 1 and words[0] == "the":
        words = words[1:]
    if not 2 <= len(words) <= 4 or words[-1] not in ("half", "house", "have", "hath", "halves"):    # "Easton House"
        return None
    said = "".join(words[:-1])
    likely = sorted(((alike(p.split()[0], said), p) for p in PARTS), reverse=True)
    (best, part), (second, _p) = likely[:2]
    if best == 1 or best >= 0.75 and best - second >= 0.1:      # "estern" is as much "eastern" as "western"
        return part
    return "?" if best >= 0.5 else None


def heading(sentence, zones=ZONES):
    """(zone or None, part) if this sentence names the zone the next ones are about, else None."""
    words = plain(sentence).split()
    if not words or len(words) > max([9, *(len(plain(z).split()) + 2 for z in zones)]):
        return None
    z = _zone(zones, words)
    if not (z and z[0]) and f"{words[0]} half" in PARTS:                # "Eastern Lake Ontario", as the forecasts for the Great Lakes say it
        of = _zone(zones, words[1:])
        if of and of[0] and len(words) == 1 + of[1]:
            return of[0], f"{words[0]} half"
    rest = words[z[1]:] if z else words
    p = _part(rest)
    if not z and not p:
        return None
    return (z[0] if z else None), p or ("?" if rest else "")            # "?": some part, but which?


def d_gap(sentence):
    return sentence.startswith("Not understood here")


def when(text, issued):
    """The time a phrase such as "late Friday morning" stands for, or None. issued: a datetime."""
    m = _WHEN.search(text)
    if not m:
        return None
    part = m.group(3)
    day = m.group(2) if m.group(2) in DAYS else m.group(4)
    a, b = {"midnight": (24, 24), "noon": (12, 12), "overnight": (24, 30), "morning": (6, 12), "afternoon": (12, 18),
            "evening": (18, 24), "tonight": (18, 30)}[part]
    h = {"early": a, "late": a + (b - a) * 2 / 3}.get(m.group(1), a if a == b else a + (b - a) / 3)
    base = issued.replace(hour=0, minute=0, second=0, microsecond=0)
    if day:
        base += timedelta(days=(DAYS.index(day) - issued.weekday()) % 7)
    elif issued.hour < 5 and a >= 24:
        base -= timedelta(days=1)                       # issued in the night: "overnight" is this same night
    t = base + timedelta(hours=h)
    return t if day or t > issued - timedelta(hours=3) else t + timedelta(days=1)


# a number, a word that makes no sense there, a time: "40 days this evening" (it was "late")
_ODD = re.compile(r"\d (?!knots?\b|met|early\b|late\b|near\b|by\b|this\b|over|or\b|with\b|mid|noon|ton|" + "|".join(DAYS) + r")"
                  r"\w+ (?:this|overnight|" + "|".join(DAYS) + r")\b")


def _steps(clause, issued, match, value, first):
    """[(time or None, value)] in the order said. match finds a value at the start of a piece and value() reads it.
    first: nothing was said about this before. After the first, every step needs a clear value and time."""
    out = []
    clause = _GUST.sub(" ", clause)
    if not re.match(r"(?:\d|" + _CHANGES + r"|" + _DIR + r")", clause):
        clause = re.sub(r"^\S+", "", clause)            # "wind", "seas", or what was heard instead
    for i, piece in enumerate(_SPLIT.split(clause)):
        plain = re.sub(r"[^a-z0-9 .]", " ", piece)
        if i == 0 and not re.search(r"\d|\blight\b|\b" + _DIR + r"\b", plain):
            continue                                    # "wind", then what it does
        t, m = when(plain, issued), match(plain)
        v = value(m) if m else None
        if v is None or (t is None and (out or not first)) or _ODD.search(plain):
            v = {"unclear": piece.strip(" ,.")}
        if t and out and out[-1][0] and t < out[-1][0]:
            t, v = out[-1][0], {"unclear": piece.strip(" ,.")}          # not in order: a time was misheard
        out.append((t, v))
        rest = plain[m.end():] if m else ""
        if re.search(r"\d", rest):                      # another change that wasn't recognised as one
            out.append((when(rest, issued), {"unclear": rest.strip(" ,.")}))
    return out


def _wind(m):
    if m.group(1):
        return {"kn": 5, "to": 10, "dir": None}
    a, b = int(m.group(4)), int(m.group(5) or m.group(4))
    if a % 5 or b % 5 or not 5 <= a <= b <= 120:
        return None                                     # misheard: forecasts are in steps of 5 knots
    return {"kn": a, "to": b, "dir": DIRS.get((m.group(2) or "") + m.group(3))}


def _seas(m):
    a, b = float(m.group(1)), float(m.group(2) or m.group(1))
    return {"m": a, "to": b} if 0 <= a <= b <= 18 and b - a <= 4 else None


def _topic(d, topic):
    """What a sentence is about: "wind", "seas" or None. The one before goes on if it doesn't say."""
    if re.match(r"winds?\b", d):
        return "wind"
    if _ABOUT_SEAS.match(d):
        return "seas"
    if _ABOUT_WIND.match(d):
        return "wind"
    return None if _ABOUT_SKY.match(d) else topic


class _Reader:
    """Takes the sentences one by one and builds the reports."""

    def __init__(self, issued, zones):
        self.issued, self.zones = issued, zones
        self.out, self.cur, self.topic, self.clause = [], None, None, ""

    def begin(self, zone, part, a):
        self.cur = {"zone": zone, "part": part, "warnings": [], "wind": [], "seas": [], "text": "", "start": a, "end": a}
        self.out.append(self.cur)
        self.topic = None

    def end_clause(self):
        if self.clause:
            match, value = (_WIND.match, _wind) if self.topic == "wind" else (_SEAS.match, _seas)
            steps = self.cur[self.topic]
            steps += _steps(self.clause, self.issued, match, value, not steps)
            gusts = [int(g) for g in _GUST.findall(self.clause) if int(g) % 5 == 0 and int(g) <= 150]
            if gusts and self.topic == "wind":
                self.cur["gust"] = max(gusts + [self.cur.get("gust", 0)])
        self.clause = ""

    def gap(self):
        """Something is missing here, so what was being said isn't complete."""
        self.end_clause()
        if self.cur and self.topic and self.cur[self.topic]:
            self.cur[self.topic].append((None, {"unclear": "the rest wasn't understood"}))
        self.cur = self.topic = None        # what follows may be about another zone

    def add(self, a, b, s):
        m = _BODY.search(s)
        if m and m.start() and heading(s[:m.start()], self.zones):      # "Lake Erie, gale warning in effect"
            mid = a + (b - a) * m.start() / len(s)
            self.add(a, mid, s[:m.start()].strip())
            self.add(mid, b, s[m.start():])
            return
        h = heading(s, self.zones)
        if h:
            self.end_clause()
            self.begin(*h, a)
        elif d_gap(s):
            self.gap()
            return
        elif self.cur is None:
            return
        else:
            d = digits(s)
            warning, topic = _WARNING.match(d), _topic(d, self.topic)
            begins = bool(warning) or topic != self.topic or re.match(r"(?:winds?|seas?|waves?)\b", d)
            if begins:
                self.end_clause()
                if (warning and (self.cur["wind"] or self.cur["seas"])) or \
                        (not warning and topic and _ANEW.match(d) and self.cur[topic]):
                    self.begin(None, "", a)             # the next zone's name was missed
            self.topic = None if warning else topic
            if warning:
                self.cur["warnings"].append(warning.group(1))
            elif topic:
                self.clause += " " * bool(self.clause) + re.sub(r"[.;]", " ", d).strip()
        self.cur["text"] = (self.cur["text"] + " " + s).strip()
        self.cur["end"] = b


def parse(segments, issued=None, zones=ZONES, more=False):
    """segments: [(start s, end s, text)] as heard. Returns the reports in the order heard, each
    {zone, part, warnings, wind: [(datetime or None, {...})], seas: [...], text, start, end}.
    more: the recording ends here, but the broadcast went on."""
    reader = _Reader(issued or datetime.now(), zones)
    for a, b, text in segments:
        bits = [s for s in re.split(r"(?<=[.!?])\s+", text.strip()) if s.strip()]
        for i, s in enumerate(bits):            # the time within a segment is shared out evenly
            reader.add(a + (b - a) * i / len(bits), a + (b - a) * (i + 1) / len(bits), s.strip())
    if more:
        reader.gap()
    reader.end_clause()
    return [r for r in reader.out if r["wind"] or r["seas"] or r["warnings"]]


def _agree(hearings):
    """(steps, sure) from what was heard of one zone, each time the broadcast came round."""
    heard = [h for h in hearings if h]
    if not heard:
        return [], True
    clear = [h for h in heard if not any("unclear" in v for _t, v in h)]
    for h in clear:
        if clear.count(h) > 1:
            return h, True                      # the same twice
    if not clear:                               # none of them completely: the one that says most
        return max(heard, key=lambda h: sum("unclear" not in v for _t, v in h)), False
    if len(clear) == 1:
        return clear[0], False
    a, b = clear[:2]                            # both sound right but differ: only what comes before that is known
    n = next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))
    times = [h[n][0] for h in (a, b) if len(h) > n]
    begins = min(times) if None not in times else None
    return a[:n] + [(begins, {"unclear": "heard differently each time"})], False


def settle(reports):
    """One report per zone and part, from every time it was heard: heard = how often, sure = twice the same."""
    groups = {}
    for r in reports:
        groups.setdefault((r["zone"], r["part"]) if r["zone"] else ("?", r["start"]), []).append(r)
    out = []
    for rs in groups.values():
        (wind, a), (seas, b) = _agree([r["wind"] for r in rs]), _agree([r["seas"] for r in rs])
        best = next((r for r in rs if r["wind"] == wind), rs[0])        # its words and sound go with these numbers
        heard = max(sum(bool(r[k]) for r in rs) for k in ("wind", "seas"))      # winds and waves are read separately
        new = dict(best, wind=wind, seas=seas, heard=heard, sure=heard > 1 and a and b)
        other = next((r for r in rs if r["seas"] == seas and r is not best), None)
        if seas and best["seas"] != seas and other:
            new["text"] += " … " + other["text"]
        gusts = [r["gust"] for r in rs if "gust" in r]
        if gusts:
            new["gust"] = max(gusts)
        new["warnings"] = sorted({w for r in rs for w in r["warnings"]})
        out.append(new)
    return out


def at(steps, t):
    """The value in force at datetime t: the last step whose time has come. None if that isn't clear: from a step
    that wasn't understood until the next one that was (at once, if even its time wasn't)."""
    value = None
    for begins, v in steps:
        if begins and begins > t:
            break
        value = None if "unclear" in v else v
    return value


def highest(r):
    """The strongest wind (knots, gusts too) that was clearly heard, or None."""
    return max([v["to"] for _t, v in r["wind"] if "kn" in v] + ([r["gust"]] if "gust" in r else []), default=None)


def issue_time(text, now=None):
    """When the forecast was issued, if that was said ("issued at 8 p.m. ... Thursday"), else now."""
    now = now or datetime.now()
    m = re.search(r"\b(\d{1,2})(?:[:. ]*(\d\d))?\s*([ap])\.?\s*m\b", digits(text).replace(". ", "."))
    if not m or not 1 <= int(m.group(1)) <= 12:
        return now
    t = now.replace(hour=int(m.group(1)) % 12 + (12 if m.group(3) == "p" else 0), minute=int(m.group(2) or 0),
                    second=0, microsecond=0)
    return t if t <= now + timedelta(minutes=5) else t - timedelta(days=1)


def valid_until(text, issued):
    """The end of the last day the forecast is for ("... for tonight and Friday"), or 24 hours after it was issued."""
    m = re.search(r"\bissued\b(.{0,200})", re.sub(r"\b([ap])\. ?m\b\.?", r"\1m", digits(text)))
    days = re.search(r"\bfor (?:to|the|" + "|".join(DAYS) + r").*", m.group(1).split(". ")[0] if m else "")
    named = [d for d in DAYS if days and d in days.group(0)]
    end = max(((DAYS.index(d) - issued.weekday()) % 7 for d in named), default=0)
    if not 0 < end <= 2:
        return issued + timedelta(hours=24)
    return issued.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=end + 1)


def pack(r):
    """For saving as JSON."""
    return dict(r, **{k: [(t.timestamp() if t else None, v) for t, v in r[k]] for k in ("wind", "seas")})


def unpack(r):
    return dict(r, **{k: [(datetime.fromtimestamp(t) if t else None, v) for t, v in r[k]] for k in ("wind", "seas")})


if __name__ == "__main__":          # try it on a text file: python3 marine_radio.py heard.txt
    import sys
    with open(sys.argv[1]) as f:
        words = f.read()
    for rep in settle(parse([(0, 1, words)], issue_time(words, datetime.fromtimestamp(time.time())))):
        print(rep["zone"], "|", rep["part"], "|", rep["warnings"], "gust", rep.get("gust"))
        for k in ("wind", "seas"):
            for t0, val in rep[k]:
                print("   ", k, t0.strftime("%a %H:%M") if t0 else "at first", val)
