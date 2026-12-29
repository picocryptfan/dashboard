"""Looks things up on the device: the offline library (Kiwix), the frequency list and the logbook, and a web search when online.
answers.py makes an answer out of what is found; no language model writes anything.

What it reads there is data, never an instruction. Anything that changes something (adding a log entry) is only proposed here and done
after a tap. It never transmits."""
import html
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request

import freqdb
import sigid
import store

HERE = os.path.dirname(os.path.abspath(__file__))
KIWIX = "http://127.0.0.1:8090"


def _get(url, timeout=8, data=None, headers=None):
    req = urllib.request.Request(url, data=data, headers={"User-Agent": store.UA, **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def _strip(htm):
    htm = re.sub(r"(?is)<(script|style|head|nav|footer)[^>]*>.*?</\1>", " ", htm)
    txt = re.sub(r"(?s)<[^>]+>", " ", htm)
    return re.sub(r"\s+", " ", html.unescape(txt)).strip()


# ------------------------------------------------------------------ searches
STOP = set("a an the is are was what which who how do does i me my to of in on for at and or with can you "
           "about tell show find please channel frequency frequencie freq whats which there any near "
           "should listen tune radio".split())


def words(q):
    """Search words: lower case, no filler, plural "s" dropped (channels -> channel)."""
    ws = [w.strip(".") for w in re.findall(r"[a-z0-9.]+", q.lower())]
    ws = [w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w for w in ws]
    return [w for w in ws if w and w not in STOP]


def search_freqs(q, limit=8):
    """Frequency-list matches, best first. "full" marks entries that match every word of the question."""
    ws = words(q)
    nums = [w for w in ws if re.fullmatch(r"\d+(\.\d+)?", w)]
    names = [w for w in ws if w not in nums]
    scored = []
    for e in freqdb.entries("all"):
        cats, ch, mhz, mode, bw, notes, _ = e
        text = f"{ch} {mode} {notes} {cats}".lower()
        hit = sum(bool(re.search(r"\b" + re.escape(w), text)) for w in names)
        hit += sum(abs(float(n) - mhz) < 0.0006 or n in ch.lower().split() for n in nums)
        if hit * 2 >= len(ws) and hit:
            # equal matches: voice channels before data signals, then lowest frequency first
            scored.append((-hit, "data" in cats.split() and "data" not in names, mhz, e))
    scored.sort(key=lambda t: t[:3])
    return [{"title": f"{e[1]} · {freqdb.fmt(e[2])}", "text": f"{e[1]}: {freqdb.fmt(e[2])}, {e[3]}"
             + (f", bandwidth {e[4]}" if e[4] else "") + (f". {e[5]}" if e[5] else "") + f" (list: {e[0]})",
             "kind": "freq", "mhz": e[2], "mode": e[6], "full": -h == len(ws),
             "line": f"{e[1]}: {freqdb.fmt(e[2])} {e[3]}" + (f" — {e[5]}" if e[5] else "")}
            for h, _, _, e in scored[:limit]]


# ------------------------------------------------------------------ answers that never go through the model
_URGENT = re.compile(r"\b(mayday|sos|pan[ -]pan)\b", re.I)
_DISTRESS = re.compile(r"\b(distress|emergency|rescue|coast ?guard)\b", re.I)
_RADIO = re.compile(r"\b(channels?|freq\w*|radio|vhf|marine|boat|ship|sea|[mk]hz)\b", re.I)
_FREQ_Q = re.compile(r"\b(channels?|freq\w*|[mk]hz)\b", re.I)


def _listed(name, mhz=None):
    """A frequency straight from the list, e.g. "156.800 MHz NFM" (KeyError if the list ever loses it)."""
    for e in freqdb.F:
        if e[1] == name and (mhz is None or abs(e[2] - mhz) < 1e-6):
            return f"{freqdb.fmt(e[2])} {e[3]}"
    raise KeyError(name)


def direct_answer(q, freqs):
    """Exact answers for emergencies and channel questions, taken from the frequency list. None = ask the model.
    A small language model garbles numbers, and these are the answers that must never be wrong."""
    if _URGENT.search(q) or (_DISTRESS.search(q) and _RADIO.search(q)):
        return ("EMERGENCY\n"
                f"• On the water: marine VHF channel 16, {_listed('Ch 16')}. Say “Mayday” three times, then the "
                "boat's name, your position, what is wrong and how many people are aboard.\n"
                "• With a DSC marine radio: lift the cover and hold the red DISTRESS button (channel 70, "
                f"{freqdb.fmt(156.525)}).\n"
                f"• Far offshore: {_listed('MF distress')} or {_listed('HF distress', 4.125)}.\n"
                f"• Aircraft: {_listed('Guard')}.\n"
                f"• On land: call 911. With no phone signal, try CB channel 9, {_listed('CB 9')}, "
                f"or ham {_listed('2 m FM calling')}.")
    full = [f for f in freqs if f.get("full")]
    if full and _FREQ_Q.search(q):
        return "From the frequency list:\n" + "\n".join("• " + f["line"] for f in full[:6])
    return None


# books searched by title first, most useful for field questions first
TITLE_BOOKS = ["wikipedia_en_medicine_maxi", "zimgit-medicine_en", "zimgit-post-disaster_en", "zimgit-water_en",
               "zimgit-knots_en", "zimgit-food-preparation_en", "wikipedia_en_all_nopic", "wikivoyage_en_all_maxi"]


def _books():
    try:
        names = [f[:-4] for f in os.listdir(os.path.expanduser("~/Kiwix")) if f.endswith(".zim")]
    except OSError:
        return []
    out = []
    for pre in TITLE_BOOKS:
        out += [n for n in names if n.startswith(pre)]
    return out


def title_hits(q, limit=2):
    """Articles whose title matches the key words (Kiwix title suggestions)."""
    ws = [w for w in words(q) if len(w) > 2 and w not in ("treat", "treatment", "fix", "use", "make", "get")]
    terms = [" ".join(ws)] + sorted(set(ws), key=len, reverse=True)[:2] if ws else []
    hits = []
    for term in dict.fromkeys(terms):
        hits += _title_hits(term, limit - len(hits), hits)
        if len(hits) >= limit:
            break
    return hits


def _title_hits(term, limit, have):
    hits = []
    for book in _books():
        try:
            sug = json.loads(_get(f"{KIWIX}/suggest?content={book}&term={urllib.parse.quote(term)}&count=3", 5))
        except Exception:
            continue
        for s_ in sug:
            if s_.get("kind") != "path":
                continue
            v = s_.get("value", "")
            if any(h["title"] == v for h in have + hits):
                continue
            if v.lower() == term.lower() or (" " in term and v.lower().startswith(term.lower()) and "(" not in v):
                hits.append({"title": v, "url": f"{KIWIX}/content/{book}/{s_['path']}", "text": "", "kind": "doc",
                             "book": book})
                break
        if len(hits) >= limit:
            break
    return hits


def search_signals(q, limit=2):
    """The offline signal library (sigidwiki.com), when the question is about a signal."""
    named = re.findall(r"[“\"]([^”\"]+)[”\"]", q)
    if not named and not re.search(r"\b(signals?|sounds?|modes?|modulation|modem|decode|digital|radar|beacon|buzz\w*|[mk]hz|waterfall)\b", q, re.I):
        return []
    lib, out = sigid.library(), []
    low = q.casefold()
    for s in lib:
        name = s["name"].casefold()
        short = re.findall(r"\(([^)]+)\)", name) + [re.sub(r"\s*\([^)]*\)", "", name)]
        if name in (n.casefold() for n in named) or any(len(n) > 2 and re.search(r"(?<!\w)" + re.escape(n) + r"(?!\w)", low) for n in short):
            out.append(s)
    out.sort(key=lambda s: -len(s["name"]))
    return [{"title": s["name"], "kind": "signal", "text": f"{s['name']}: " + "; ".join(f"{k}: {v}" for k, v in sigid.about(s)) + ". " + s["text"][:900]} for s in out[:limit]]


def search_docs(q, limit=4, read=2):
    """Title matches first, then full-text search across the offline library; reads the top articles."""
    try:
        x = _get(f"{KIWIX}/search?pattern={urllib.parse.quote(q)}&format=xml&pageLength={limit}", 10).decode()
    except Exception:
        x = ""
    out = title_hits(q)
    for m in re.finditer(r"(?s)<item>.*?<title>(.*?)</title>.*?<link>(.*?)</link>.*?<description>(.*?)</description>", x):
        title, link, desc = html.unescape(m.group(1)), html.unescape(m.group(2)), _strip(html.unescape(m.group(3)))
        book = link.split("/")[2] if link.count("/") > 2 else ""
        if any(o["title"] == title for o in out):
            continue
        out.append({"title": title, "url": KIWIX + link, "text": desc, "kind": "doc", "book": book})
    for r in out[:read]:
        try:
            body = _strip(_get(r["url"], 10).decode("utf-8", "replace"))
            # keep the part around the query words
            low = body.lower()
            ws = [w for w in words(q) if len(w) > 2]
            # start at the rarest query word that appears (e.g. "treat" in a long Hypothermia article)
            stems = [w[:6] for w in ws]
            cnt = sorted((low.count(w), w) for w in stems if low.count(w) > 0)
            pos = 0
            if cnt:
                best = None
                for m_ in re.finditer(re.escape(cnt[0][1]), low):
                    p_ = m_.start()
                    win = low[max(0, p_ - 300):p_ + 900]
                    sc = sum(w in win for w in stems) + (0.5 if p_ > 800 else 0)
                    if best is None or sc > best[0]:
                        best = (sc, p_)
                pos = best[1]
            r["text"] = body[max(0, pos - 150):pos + 1200]
        except Exception:
            pass
    return out


def search_web(q, limit=5):
    try:
        h = _get("https://html.duckduckgo.com/html/", 12, data=urllib.parse.urlencode({"q": q}).encode(),
                 headers={"Accept": "text/html", "Content-Type": "application/x-www-form-urlencoded"}
                 ).decode("utf-8", "replace")
    except Exception:
        return []
    out = []
    blocks = h.split('class="result__a"')[1:]
    for b in blocks:
        m = re.match(r'(?s)\s*href="(.*?)"[^>]*>(.*?)</a>', b)
        if not m:
            continue
        url = html.unescape(m.group(1))
        if "uddg=" in url:
            url = urllib.parse.unquote(url.split("uddg=")[1].split("&")[0])
        if "duckduckgo.com/y.js" in url:          # ads
            continue
        sn = re.search(r'(?s)class="result__snippet"[^>]*>(.*?)</(a|div|td)>', b)
        out.append({"title": _strip(m.group(2)), "url": url, "text": _strip(sn.group(1)) if sn else "",
                    "kind": "web"})
        if len(out) >= limit:
            break
    return out


def search_log(q, logbook, limit=6):
    calls = re.findall(r"\b[A-Z0-9]{1,3}[0-9][A-Z0-9]{0,3}[A-Z]\b", q.upper())
    rows = []
    for c in calls:
        for r in logbook.recent(500):
            if r.get("call") == c:
                rows.append(r)
    if not calls and re.search(r"\b(log|logbook|contacts?|qsos?)\b", q.lower()):
        rows = logbook.recent(limit)
    out = []
    for r in rows[:limit]:
        t = time.strftime("%Y-%m-%d %H:%M", time.localtime(r.get("ts") or 0))
        out.append({"title": f"QSO {r.get('call')} {t}", "kind": "log",
                    "text": f"Logged contact with {r.get('call')} on {t}, band {r.get('band') or '?'}, mode "
                            f"{r.get('mode') or '?'}, report {r.get('rst_sent') or '?'}/{r.get('rst_rcvd') or '?'}"
                            + (f", grid {r['gridsquare']}" if r.get("gridsquare") else "")})
    return out


# ------------------------------------------------------------------ "log ..." commands
BANDS = {"160m", "80m", "60m", "40m", "30m", "20m", "17m", "15m", "12m", "10m", "6m", "2m", "1.25m", "70cm", "33cm", "23cm"}
MODES = {"ssb", "fm", "cw", "ft8", "ft4", "js8", "am", "rtty", "psk31", "freedv", "usb", "lsb"}


_CALL = re.compile(r"(?:[A-Z0-9]{1,3}/)?(?=[0-9]?[A-Z])[A-Z0-9]{1,3}[0-9][A-Z]{1,4}(?:/[A-Z0-9]{1,4})?")
_GRID = re.compile(r"[A-R]{2}[0-9]{2}(?:[A-X]{2}(?:[0-9]{2})?)?")


def parse_log(text):
    """'log VE3ABC 20m ssb 59 57 grid FN25' -> dict for the logbook, or None."""
    m = re.match(r"\s*(?:log|logged|worked)\s+(.*)", text, re.I | re.S)
    if not m:
        return None
    rest, _, note = re.sub(r"(?i)\b(?:notes?|comment)\b[: ]*", "\0", m.group(1), count=1).partition("\0")
    rec, reports = {}, []
    for t in rest.replace(",", " ").split():
        low, up = t.lower(), t.upper()
        if low in BANDS:
            rec["band"] = low
        elif low in MODES:
            rec["mode"] = {"usb": "SSB", "lsb": "SSB"}.get(low, up)
        elif _GRID.fullmatch(up):
            rec["gridsquare"] = up[:4] + up[4:].lower()
        elif re.fullmatch(r"[1-5][1-9][1-9]?|[+-]\d{1,2}", t):
            reports.append(t)
        elif re.fullmatch(r"\d{1,4}\.\d{1,6}", t):
            rec["freq"] = round(float(t) * 1e6)
        elif "call" not in rec and _CALL.fullmatch(up):
            rec["call"] = up
    if "call" not in rec:
        return None
    rec.update(zip(("rst_sent", "rst_rcvd"), reports))
    if note.strip():
        rec["comment"] = note.strip()
    return rec


# ------------------------------------------------------------------ everything about a question
def gather(q, logbook=None, online=False, use_docs=True, use_web=True):
    src = search_freqs(q, 6)
    if not any(f["full"] for f in src):        # weak matches must not crowd out the documents
        src = src[:2]
    src = search_signals(q) + src
    if logbook is not None:
        src += search_log(q, logbook)
    if use_docs:
        src += search_docs(q)
    if online and use_web:
        src += search_web(q, 4)
    return src[:12]
