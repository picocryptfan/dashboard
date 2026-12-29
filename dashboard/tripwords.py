"""Orders about the stops of a trip, in the many ways people say them ("move it to the second stop", "Montreal last, please").
words(t) -> ("order", "montreal @ 2"), ("drop", "montreal"), ("swap", ""), ("go", …), ("goal", …), ("stations", "mine") or None.
match(name, names) finds the stop that is meant, also when the name was heard a little wrong. No screen, no state: easy to test."""
import difflib
import re
import unicodedata

NUM = {"first": "1", "1st": "1", "next": "1", "one": "1", "1": "1", "second": "2", "2nd": "2", "two": "2", "2": "2", "third": "3", "3rd": "3", "three": "3", "3": "3",
       "fourth": "4", "4th": "4", "four": "4", "4": "4", "fifth": "5", "5th": "5", "five": "5", "5": "5", "last": "last", "final": "last", "end": "last"}
_N = "(" + "|".join(sorted(NUM, key=len, reverse=True)) + ")"
_IT = r"(?:it|that|this|this one|that one|this place|that place|there)"
_STOP = r"(?:stop|spot|place|position|destination)"
# what can also be deleted, cancelled or added, and is no stop
_OTHER = re.compile(r"\b(?:tracks?|way ?points?|marks?|markers?|pins?|recording|anchor|areas?|route|directions?|navigation|trip|everything|all|alarms?|files?|videos?|photos?|"
                    r"layers?|names?|maps?|screen|messages?|frequenc\w+|channels?|download\w*|timers?|reminders?|notes?|hazards?|danger|moose|deer|contacts?|log|logbook|"
                    r"weather|radar|rulers?|grid|sound|voice|music|podcast|camera|dashcam|warnings?|alerts?|brightness|volume)\b")


def _other(x):
    """Something that isn't a stop; an address may well be on a Route."""
    return None if re.match(r"\d+[a-z]? [^\W\d]", x) else _OTHER.search(x)


def _name(x):
    x = re.sub(r"^(?:the |a |an |my |our |to |at |in |on )+", "", x.strip(" .,!?"))
    x = re.sub(r"(?: (?:as|to|on|in|for))?(?: (?:my|the|our|this|a))? (?:trip|route|travels?|list|journey|way|drive|stops?)$", "", x).strip(" .,!?")
    return "it" if re.fullmatch(_IT, x) else x


_DIGIT = {"zero": "0", "oh": "0", "one": "1", "two": "2", "three": "3", "four": "4", "five": "5", "six": "6", "seven": "7", "eight": "8", "nine": "9"}


def digits(t):
    """"one two zero maple drive" -> "120 maple drive": two or more in a row."""
    d = "|".join(_DIGIT)
    return re.sub(rf"\b(?:{d})(?: (?:{d})){{1,5}}\b", lambda m: "".join(_DIGIT[x] for x in m[0].split()), t)


_TENS = {"ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19,
         "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90}


def exit_number(t):
    """"exit one twenty" -> "exit 120", "exit one hundred and five" -> "exit 105"."""
    w = "|".join([*_DIGIT, *_TENS])

    def number(m):
        x = [y for y in re.split(r"[ -]+", m[2]) if y != "and"]
        if all(y in _DIGIT for y in x):
            return f"{m[1]} {''.join(_DIGIT[y] for y in x)}"
        n = 0
        for i, y in enumerate(x):
            v = int(_DIGIT[y]) if y in _DIGIT else _TENS.get(y, 0)
            if y == "hundred":
                n = max(n, 1) * 100
            elif i == 1 and x[0] in _DIGIT and y in _TENS:          # two ninety: 290
                n = n * 100 + v
            else:
                n += v
        return f"{m[1]} {n}"
    return re.sub(rf"\b(exit|sortie)(?: number)? ((?:{w})(?:[ -](?:{w}|hundred|and))*)\b", number, t)


def words(t):
    """t: small letters, without "please" and the like."""
    t = re.sub(r"\b(stock|stalk|stuff)(s?)\b(?= (?:to|at|in|on)\b|$)", r"stop\2", t)
    t = re.sub(r"^(?:and |then |now |also )+", "", t)
    t = exit_number(t)
    t = re.sub(r"^(?:ads?|adds|added|adding) (?=\S)", "add ", t)
    t = re.sub(r"^add ((?:a |an |the |another )?)(?:stock|stalk)\b", r"add \1stop", t)
    t = digits(t)
    m = re.fullmatch(rf"(?:add|put|make|set|insert)(?: in)?(?: (?:a|an|the|my|another|one more))? (?:(new|{_N[1:-1]}) )?stop(?: (?:number )?{_N})?", t)
    if m:                               # where to?
        n = m[1] if m[1] in NUM else m[2]
        return ("order", f"? @ {NUM[n]}") if n else ("go", "?")
    stops = r"(?:the |my |our |these |those |both )?(?:the )?(?:order of )?(?:the |my |our )?(?:two |2 |three )?stops?"
    if re.fullmatch(rf"(?:switch|swap|reverse|flip|change|turn) (?:{stops}|(?:the |my )?order)(?: (?:around|round|over|order))?(?: of (?:the |my |our )?stops)?", t):
        return "swap", ""
    if re.fullmatch(r"(?:what|which|how many|where)(?: are| is)?(?: all)?(?: the| my| our| all)* stops?(?: (?:do|have|are|did) .*)?|where (?:are we|do we|am i|do i) stop(?:ping)?(?: next)?|"
                    r"(?:show|list|read|tell|open|see|say|give)(?: me)?(?: out)?(?: all)?(?: the| my| our)* (?:planned )?stops(?: list)?(?: to me| again)?|(?:the |my |our )?stops|what is (?:the |my |our )?next stop", t):
        return "stations", "mine"
    # out of the trip
    m = re.fullmatch(rf"(?:remove|delete|drop|skip|cancel|forget|leave out|take off|take out|get rid of|erase) (?:the |my |our )?(?:stop )?(?:number )?{_N} (?:stop|one)", t) or \
        re.fullmatch(rf"(?:remove|delete|drop|skip|cancel|forget|leave out|take off|take out|get rid of|erase) (?:the )?stop (?:number )?{_N}", t)
    if m:
        return ("skip", "") if m[1] == "next" else ("drop", NUM[m[1]])
    if re.fullmatch(r"(?:remove|delete|drop|skip|cancel|forget|leave out|take off|take out|get rid of|erase) (?:the |this |that |my |our )?(?:gas |fuel |food )?(?:stop|station|gas|it)", t):
        return "skip", ""
    m = re.fullmatch(r"(?:remove|delete|drop|skip|cancel|forget|leave out|take off|take out|get rid of|erase) (.+?)(?: (?:from|off|out of) .*)?", t) or re.fullmatch(r"(?:take|leave|get) (.+?) (?:off|out)(?: .*)?", t)
    if m and (re.search(r"\bstop\b", m[1]) or not _other(m[1])):
        x = re.sub(r"^(?:the |my |our )?stop (?:in|at|to|for|called) |^(?:the |my |our )| stop$", "", m[1])
        return ("skip", "") if _name(x) in ("it", "stop") else ("drop", _name(x))
    # to a certain place in the order
    to = r"(?:put|make|move|add|set|switch|change|bring|place|have|want|i want|i need|use|insert|swap|go to|go|stop at|stop in|take me to|drive to|head to|do|visit)"
    m = re.fullmatch(rf"{to} (.+?),? (?:(?:as|to|in|at|on|into|be|for|is|number) )*(?:the |my |our |a |number )*{_N}(?: {_STOP})?(?: (?:on|in|of) .*)?", t) or \
        re.fullmatch(rf"{to} (.+?),? (?:(?:as|to|in|at|be) )*(?:the |my |our )*(?:stop|spot|position) (?:number )?{_N}", t) or \
        re.fullmatch(rf"(.+?),? (?:is|should be|comes|goes|as|to be)(?: the| my| our)? {_N}(?: {_STOP})?", t)
    if m and not (re.search(r"destination$", t) and NUM[m[2]] == "last") and not _other(m[1]) and not re.match(r"(?:what|which|who|how|when|where|is)\b", m[1]) and _name(m[1]) \
            and (not m[1].startswith("the ") or re.match(to, t)):
        return "order", f"{_name(m[1])} @ {NUM[m[2]]}"
    m = re.fullmatch(rf"{to} (.+?),? (after|behind|before|ahead of|in front of) (.+)", t)
    if m and not _other(m[1]):
        if re.fullmatch(_IT + "|everything(?: else)?|the others?|all", m[3]):
            return "order", f"{_name(m[1])} @ {'last' if m[2] in ('after', 'behind') else '1'}"
        return "order", f"{_name(m[1])} @ {'after' if m[2] in ('after', 'behind') else 'before'} {_name(m[3])}"
    m = re.fullmatch(r"(?:the |my |our )?(?:new |final |main )*destination (?:is |to )?(?:now )?(.+)", t)
    if m and not re.search(r"\b(?:far|long|away|weather|when|what)\b", m[1]):
        return "goal", _name(m[1])
    # one more
    m = re.fullmatch(r"(?:add|put|make|set|insert|plan|include|i (?:want|need)|we (?:want|need)|give me|have)(?: me)?(?: in)? (?:a |an |another |one more |the )?(?:new )?stop(?: ?over)?(?: (?:to|at|in|for|near|on|by))? (.+)", t) or \
        re.fullmatch(r"(?:(?:i|we) (?:want|need|have|would like|'d like) to |i'd like to |we'd like to |(?:can|could|should) we |we should |we'll |i'll )?(?:make a )?stop(?: over)? (?:at|in|by|near) (.+?)(?: on the way| along the way)?", t)
    if m and _name(m[1]) and not _other(_name(m[1])):
        return "go", _name(m[1])
    m = re.fullmatch(r"(?:add|include|insert) (.+)", t)
    if m and _name(m[1]) and not _other(_name(m[1])) and not re.match(r"(?:a|an|some|new|\d+) (?:track|\d)", m[1]):
        return "go", _name(m[1])
    return None


def plain(x):
    x = "".join(c for c in unicodedata.normalize("NFD", x.lower()) if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9 ]+", " ", x).strip()


def match(name, names):
    """Which of the names is meant: its number, or None. "1" to "5" and "last" count from the front and the back."""
    if name == "last":
        return len(names) - 1 if names else None
    if name.isdigit() and len(name) == 1:
        return int(name) - 1 if 0 < int(name) <= len(names) else None
    want, best = plain(name), (0.0, None)
    for i, n in enumerate(map(plain, names)):
        a, b = set(want.split()), set(n.split())
        if a and a <= b or b and b <= a:
            sure = 1.0
        else:
            sure = max([difflib.SequenceMatcher(None, want, n).ratio(), *(difflib.SequenceMatcher(None, want, w).ratio() for w in b if len(w) > 3)])
        if sure > best[0]:
            best = sure, i
    return best[1] if best[0] >= 0.72 else None


def chosen(t, towns):
    """An answer to "which one?" -> its number, or None. "The second one", "the one in Toronto", "the closest"."""
    t = re.sub(r"^(?:no|yes|yeah|ok|okay|uh|um|please|actually|i want|i meant|i mean|take|use|pick|choose|go with|give me|make it|let's do|the one|that one|dashboard|a dashboard|,| )+\b", "", t.lower().strip(" .!?")).strip(" ,")
    t = re.sub(r"^(?:in|at|from|near|the one in|the) |(?: one| please| instead)+$", "", re.sub(r"^(?:in|at|from|near|the one in|the) ", "", t)).strip()
    if t in ("closest", "nearest", "closer"):
        return 0
    if t in ("farthest", "furthest", "other", "other one") and len(towns) == 2:
        return 1
    x = re.sub(r"^number ", "", t)
    if x in NUM and x not in ("next", "final"):
        i = len(towns) - 1 if NUM[x] == "last" else int(NUM[x]) - 1
        return i if i < len(towns) else None
    return match(t, towns) if t and len(t.split()) < 6 else None


def moved(names, i, where):
    """The new order, as a list of old numbers, when number i goes to where ("1", "last", "after x", "before x"); None: x isn't there."""
    rest = [k for k in range(len(names)) if k != i]
    if where == "last":
        at = len(rest)
    elif where.isdigit():
        at = min(int(where) - 1, len(rest))
    else:
        side, other = where.split(" ", 1)
        j = match(other, [names[k] for k in rest])
        if j is None:
            return None
        at = j + (side == "after")
    return rest[:at] + [i] + rest[at:]
