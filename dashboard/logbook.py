"""QSO logbook for the Dashboard.

* Auto-logs QSOs that WSJT-X (LoggedADIF, UDP type 12) and JS8Call (LOG.QSO) report.
* Manual entries from the dashboard (phone/CW/anything).
* Stamps every QSO with your GPS grid / position and current POTA park (if set).
* ADIF export (whole log, or one park activation for POTA upload).
* Can be merged with another full copy of the log (the companion app, a radio's stick). The rules: radio-connector/logbook.md. In short: a log is a set of
  entries, each with an id that never changes, kept and handed on exactly as they were written (table "part", fields as in ADIF). Entries are never melted
  together: which of them are one contact is worked out from the set, and the result is the table "qso", which all pages read. So the order in which copies
  meet can't matter. A deleted contact stays as a mark, and a version that loses is kept in the table "kept".
Stored in ~/.local/share/gridsquare/logbook.db (sqlite).
"""
import calendar
import collections
import hashlib
import json
import os
import re
import threading
import time
import uuid
from datetime import datetime, timezone

import geo
import radio
import store

DB = os.path.expanduser("~/.local/share/gridsquare/logbook.db")
EXPORT_DIR = os.path.expanduser("~/Documents/Logs")

FIELDS = ["ts", "call", "band", "freq", "mode", "rst_sent", "rst_rcvd", "gridsquare", "name", "qth",
          "comment", "my_grid", "my_lat", "my_lon", "my_park", "their_park", "source", "station_callsign", "more"]           # more: fields of other programs that we don't know, as JSON
LOCAL = ("my_lat", "my_lon", "source")          # what stays on this device

SHARED = {"uuid": "TEXT", "rev": "INTEGER DEFAULT 1", "changed": "REAL", "gone": "INTEGER DEFAULT 0", "aka": "TEXT DEFAULT ''"}      # aka: other ids of the same contact, sorted, with spaces between
ID, REV, CHANGED, AKA, GONE = "APP_OPENPMR_UUID", "APP_OPENPMR_REV", "APP_OPENPMR_CHANGED", "APP_OPENPMR_AKA", "APP_OPENPMR_GONE"
SAME_S = 120            # the same station on the same band and mode, begun less than this after another: one contact
ASK_FROM = 20           # more deletions at once than this wait for a person

# modes that ADIF files as a kind of another mode
SUBMODES = {**dict.fromkeys(("USB", "LSB"), "SSB"), **dict.fromkeys(("PSK31", "PSK63", "PSK125", "QPSK31"), "PSK"),
            **dict.fromkeys(("FT4", "JS8", "FST4", "Q65"), "MFSK"),
            **dict.fromkeys(("FREEDV", "C4FM", "DMR", "DSTAR"), "DIGITALVOICE")}
ACTIVATION_GAP = 12 * 3600      # a longer pause than this at a park means another activation


def parse_adif(text):
    """Return a list of dicts (lower-case field names) from ADIF text."""
    recs, cur = [], {}
    i = 0
    eoh = re.search(r"<eoh>", text, re.I)
    if eoh:
        i = eoh.end()
    tag = re.compile(r"<([A-Za-z0-9_]+)(?::(\d+)(?::[A-Za-z])?)?>")
    while True:
        m = tag.search(text, i)
        if not m:
            break
        name = m.group(1).lower()
        if name == "eor":
            if cur:
                recs.append(cur)
            cur = {}
            i = m.end()
            continue
        n, at = int(m.group(2) or 0), m.end()
        value = text[at:at + n]
        if not value.isascii():                 # some programs count letters, others (and we) bytes: what leads to the next field is right
            short = value.encode()[:n].decode("utf8", "ignore")
            if re.match(r"\s*(<|$)", text[at + len(short):]) and len(short.encode()) == n:
                value = short
        cur[name] = value
        i = at + len(value)
    if cur:
        recs.append(cur)
    return recs


def adif_ts(rec):
    d = rec.get("qso_date", "")
    t = (rec.get("time_on", "") + "000000")[:6]
    try:
        return datetime.strptime(d + t, "%Y%m%d%H%M%S").replace(tzinfo=timezone.utc).timestamp()
    except ValueError:
        return time.time()


def digest(e):
    """SHA-256 of an entry, the same on every computer that has it: every field but the id and the revision, sorted by name, NAME=value and a line feed."""
    return hashlib.sha256("".join(f"{k}={e[k]}\n" for k in sorted(e, key=str.encode) if k not in (ID, REV)).encode()).hexdigest()


def rank(e):
    """Of two versions of one entry the larger one wins: the one changed later, a contact before a deletion, the higher revision."""
    return changed(e), GONE not in e, revision(e)


def changed(e):
    return int(e[CHANGED])


def revision(e):
    return int(e[REV])


def also(e):
    return set(e.get(AKA, "").split())


def join(a, b):
    """Two versions of the entry with this id. The names only grow; versions of the same rank are taken together field by field, the filled or the larger value."""
    a, b = sorted((a, b), key=rank, reverse=True)
    new = {k: max(a.get(k, ""), b.get(k, ""), key=str.encode) for k in {**a, **b}} if rank(a) == rank(b) else dict(a)
    names = also(a) | also(b)
    if names:
        new[AKA] = " ".join(sorted(names))
    return new


def together(parts):
    """The entries in groups, each group one contact: linked by a name, or the same call, band and mode and less than SAME_S from one to the next."""
    up = {}

    def top(x):
        while up.setdefault(x, x) != x:
            up[x] = x = up[up[x]]
        return x
    kinds = collections.defaultdict(list)
    for e in parts:
        for i in also(e):
            up[top(i)] = top(e[ID])
        kinds[kind(e)].append((start(e), e[ID]))
    for rows in kinds.values():
        rows.sort()
        for (t, i), (u, j) in zip(rows, rows[1:]):
            if u - t < SAME_S:
                up[top(i)] = top(j)
    groups = collections.defaultdict(list)
    for e in parts:
        groups[top(e[ID])].append(e)
    return groups.values()


def shown(group):
    """What a person sees of the entries that are one contact, as columns. After a deletion only what was changed at that time or later counts. The corrected ones
    go first, then the later change, then the smaller id: the first gives its fields, and the others fill the gaps, but not with what the person had seen then."""
    ids = {i for e in group for i in (e[ID], *also(e))}
    out = {"uuid": min(ids), "aka": " ".join(sorted(ids - {min(ids)})), "rev": max(map(revision, group)), "changed": max(map(changed, group))}
    deleted = max((changed(e) for e in group if GONE in e), default=0)
    live = sorted((e for e in group if GONE not in e and changed(e) >= deleted), key=lambda e: (revision(e) == 1, -changed(e), e[ID]))
    if not live:
        return {**columns(max((e for e in group if GONE in e), key=lambda e: (rank(e), e[ID]))), **out, "gone": 1}
    use = [e for i, e in enumerate(live) if not any(e[ID] in also(p) and changed(p) >= changed(e) for p in live[:i])]
    new = {}
    for e in use:
        have, band = set(new), new.get("BAND", e.get("BAND", "")).upper()
        new.update({k: v for k, v in e.items() if k not in have and not any(k in p and p & have for p in PAIRS) and (k != "FREQ" or e.get("BAND", "").upper() == band)})
    first = use[0] if revision(use[0]) > 1 else min(use, key=start)
    return {**columns({**new, "QSO_DATE": first["QSO_DATE"], "TIME_ON": first.get("TIME_ON", "")}), **out, "gone": 0}


PAIRS = {"MODE", "SUBMODE"}, {"SIG", "SIG_INFO"}, {"MY_SIG", "MY_SIG_INFO"}      # one thing in two fields: a gap is filled with both or not at all


def kind(e):
    """What has to be equal for two entries to be the same contact, besides the time."""
    mode = (e.get("SUBMODE") or e.get("MODE") or "").upper()
    return e["CALL"].upper(), e.get("BAND", "").lower(), "SSB" if mode in ("USB", "LSB") else mode


def start(e):
    return calendar.timegm(time.strptime(e["QSO_DATE"] + (e.get("TIME_ON", "") + "000000")[:6], "%Y%m%d%H%M%S"))


def sound(e, make_id=False):
    """An entry as it came, with the names in capitals and without empty fields; None if it is damaged, or no contact. make_id: it comes from another program and
    gets an id made from what it says, so reading a file twice gives the same."""
    try:
        e = {k.upper(): v for k, v in e.items() if isinstance(v, str) and v.strip()}
        if not e["CALL"].strip() or not re.fullmatch(r"[0-9]{8}", e["QSO_DATE"]) or not re.fullmatch(r"([0-9]{4}([0-9]{2})?)?", e.get("TIME_ON", "")) or start(e) <= 0:
            return None
        if make_id and ID not in e:
            c = columns(e)
            return written({**c, "source": None}, str(uuid.uuid5(OURS, f"{c['call']} {c['band'] or ''} {c['mode']} {int(c['ts'])}")), 1, int(c["ts"]))
        e = {REV: "1", CHANGED: str(start(e)), **e}
        return e if e[ID] == str(uuid.UUID(e[ID])) and 1 <= revision(e) < 1e9 and 0 < changed(e) < 1e11 and all(i == str(uuid.UUID(i)) for i in also(e)) else None
    except (KeyError, ValueError, TypeError, AttributeError, OverflowError):
        return None


def written(c, uid, rev, at, aka=(), gone=False):
    """An entry written here, from columns: the one form of every value that is agreed for the SHA-256."""
    t, hz, mode = time.gmtime(c["ts"]), c.get("freq"), (c.get("mode") or "").upper()
    e = {"CALL": c["call"].upper(), "QSO_DATE": time.strftime("%Y%m%d", t), "TIME_ON": time.strftime("%H%M%S", t), "BAND": (c.get("band") or "").strip("?").upper(),
         "FREQ": f"{round(hz) / 1e6:.6f}".rstrip("0").rstrip(".") if hz else "", "MODE": SUBMODES.get(mode, "" if mode == "OTHER" else mode), "SUBMODE": mode if mode in SUBMODES else "",
         "GRIDSQUARE": (c.get("gridsquare") or "").upper(), "MY_GRIDSQUARE": (c.get("my_grid") or "").upper(), "STATION_CALLSIGN": (c.get("station_callsign") or "").upper(),
         **{k.upper(): c.get(k) for k in ("rst_sent", "rst_rcvd", "name", "qth", "comment")}}
    if c.get("my_park"):
        e.update(MY_SIG="POTA", MY_SIG_INFO=c["my_park"])
    if c.get("their_park"):
        e.update(SIG="POTA", SIG_INFO=c["their_park"])
    e = {**{k.upper(): v for k, v in json.loads(c.get("more") or "{}").items()}, **{k: v for k, v in e.items() if v}}
    e = {k: re.sub(r"\r?\n", "\r\n", str(v).strip()) for k, v in e.items()}
    e.update({ID: uid, REV: str(rev), CHANGED: str(int(at)), AKA: " ".join(sorted(set(aka) - {uid})), GONE: "Y" if gone else ""})
    return {k: v for k, v in e.items() if v}


KNOWN = {"CALL", "BAND", "FREQ", "MODE", "SUBMODE", "RST_SENT", "RST_RCVD", "GRIDSQUARE", "NAME", "QTH", "COMMENT", "MY_GRIDSQUARE", "STATION_CALLSIGN", "QSO_DATE", "TIME_ON",
         "MY_SIG", "MY_SIG_INFO", "SIG", "SIG_INFO", "POTA_REF", "MY_POTA_REF", ID, REV, CHANGED, AKA, GONE}
OURS = uuid.UUID("6f1d5a52-8c1e-4b63-9a43-0a7a1f3f2c11")


def grid(g):
    return g[:4].upper() + g[4:6].lower() + g[6:] if g else None


def columns(e):
    """The fields of an entry as the pages want them."""
    try:
        freq = int(round(float(e.get("FREQ") or 0) * 1e6)) or None
    except ValueError:
        freq = None
    out = {k: e.get(k.upper()) for k in ("rst_sent", "rst_rcvd", "name", "qth", "comment", "station_callsign")}
    out.update(ts=float(start(e)), call=e["CALL"].upper().strip(), freq=freq, band=e.get("BAND", "").lower().strip() or (band_for(freq) if freq else None) or None,
               mode=(e.get("SUBMODE") or e.get("MODE") or "").upper().strip() or None, gridsquare=grid(e.get("GRIDSQUARE")), my_grid=grid(e.get("MY_GRIDSQUARE")),
               their_park=e.get("POTA_REF") or (e.get("SIG_INFO") if e.get("SIG", "").upper() == "POTA" else None),
               my_park=e.get("MY_POTA_REF") or (e.get("MY_SIG_INFO") if e.get("MY_SIG", "").upper() == "POTA" else None))
    if out["station_callsign"] == "NOCALL":     # what export() writes when no call sign is set
        out["station_callsign"] = None
    more = {k: v for k, v in sorted(e.items()) if k not in KNOWN}
    return {**dict.fromkeys(FIELDS), **out, "more": json.dumps(more, ensure_ascii=False, sort_keys=True) if more else None}


def band_for(freq_hz):
    band = radio.band_of(freq_hz)
    return "" if band == "?" else band


class TooMany(Exception):
    """A merge would delete so many contacts that a person has to say yes first."""


def old_version(v):
    """(id, columns, deleted) of what stands in the table "kept"; before 29 December 2026 it had columns."""
    return (v[ID], columns(v), GONE in v) if ID in v else (v["uuid"], {**dict.fromkeys(FIELDS), **{k: v[k] for k in FIELDS if k in v}}, v["gone"])


class Logbook:
    def __init__(self, app=None, path=None):
        self.app = app
        self.lock = threading.Lock()
        self.version, self.on_change = 0, None  # on_change: called after every change, in whatever thread made it
        self.db = store.open_db(path or DB)
        self.db.execute(f"CREATE TABLE IF NOT EXISTS qso (id INTEGER PRIMARY KEY, {', '.join(FIELDS)})")
        self.db.execute("CREATE INDEX IF NOT EXISTS qso_ts ON qso(ts)")
        have = {c[1] for c in self.db.execute("PRAGMA table_info(qso)")}
        for k, what in {**dict.fromkeys(FIELDS, ""), **SHARED}.items():
            if k not in have:
                self.db.execute(f"ALTER TABLE qso ADD COLUMN {k} {what}")
        for (i, ts) in self.db.execute("SELECT id, ts FROM qso WHERE uuid IS NULL").fetchall():        # from before there were ids
            self.db.execute("UPDATE qso SET uuid=?, rev=1, changed=?, gone=0, aka='' WHERE id=?", (str(uuid.uuid4()), ts, i))
        for k in FIELDS:
            self.db.execute(f"UPDATE qso SET {k}=NULL WHERE {k}=''")
        self.db.execute("CREATE UNIQUE INDEX IF NOT EXISTS qso_uuid ON qso(uuid)")
        self.db.execute("CREATE TABLE IF NOT EXISTS kept (at REAL, uuid TEXT, version TEXT)")
        # row: the uuid of the contact it is shown in; local: what isn't handed on
        self.db.execute("CREATE TABLE IF NOT EXISTS part (uuid TEXT PRIMARY KEY, call TEXT, row TEXT, fields TEXT, local TEXT)")
        self.db.execute("CREATE INDEX IF NOT EXISTS part_call ON part(call)")
        self.db.execute("CREATE INDEX IF NOT EXISTS kept_uuid ON kept(uuid)")
        self.db.execute("CREATE TABLE IF NOT EXISTS named (uuid TEXT, by TEXT, PRIMARY KEY (uuid, by))")           # by: the entry that has this other name
        if not self.db.execute("SELECT 1 FROM part").fetchone():        # a log from before 29 December 2026 had only the contacts
            for r in self._rows():
                if r["call"] and r["ts"] and r["ts"] > 0:
                    at = max(int(r["changed"] or r["ts"]), 1)
                    self._write(written(r, r["uuid"], r["rev"] or 1, at, (r["aka"] or "").split(), r["gone"]), {k: r[k] for k in LOCAL if r[k]})
            self._show([e[ID] for e in self._parts()])
        self.db.commit()

    # where am I / what park am I in
    def my_context(self):
        app = self.app
        ctx = {"my_grid": "", "my_lat": None, "my_lon": None, "my_park": "", "station_callsign": ""}
        if app is None:
            return ctx
        if getattr(app, "me", None):
            ctx["my_lat"], ctx["my_lon"] = app.me
            ctx["my_grid"] = geo.to_grid(*app.me, 6)
        ctx["my_park"] = (app.settings.get("my_park") or "").upper()
        ctx["station_callsign"] = (app.settings.get("callsign") or "").upper()
        return ctx

    def add(self, **q):
        rec = {k: q.get(k) for k in FIELDS}
        rec["ts"] = rec["ts"] or time.time()
        rec["call"] = (rec["call"] or "").upper().strip()
        if not rec["call"]:
            return False
        for k, v in self.my_context().items():
            if not rec.get(k):
                rec[k] = v
        if rec.get("freq") and not rec.get("band"):
            rec["band"] = band_for(rec["freq"])
        with self.lock:
            # WSJT-X sends both type 5 and 12 and some apps double-send: skip duplicates within 2 min
            dup = self.db.execute("SELECT 1 FROM qso WHERE gone=0 AND call=? AND abs(ts-?)<120 AND ifnull(mode,'')=?",
                                  (rec["call"], rec["ts"], rec.get("mode") or "")).fetchone()
            if dup:
                return False
            rec = {k: None if v == "" else v for k, v in rec.items()}
            deleted = max((changed(e) for e in self._parts("WHERE call=?", (rec["call"],)) if GONE in e), default=0)        # typed anew at once after a deletion: it counts
            new = written(rec, str(uuid.uuid4()), 1, max(int(time.time()), deleted))
            self._write(new, {k: rec[k] for k in LOCAL if rec[k]})
            self._show([new[ID]])
            self.db.commit()
            self.version += 1
        self._told()
        if self.app is not None:
            self.app.on_qso_logged(rec)
        return True

    def add_adif(self, text, source):
        n = 0
        for r in parse_adif(text):
            try:
                freq = int(float(r.get("freq", "0")) * 1e6)
            except ValueError:
                freq = 0
            mode = r.get("submode") or r.get("mode") or ""
            n += self.add(ts=adif_ts(r), call=r.get("call"), band=(r.get("band") or "").lower() or None,
                          freq=freq or None, mode=mode, rst_sent=r.get("rst_sent"), rst_rcvd=r.get("rst_rcvd"),
                          gridsquare=r.get("gridsquare"), name=r.get("name"), qth=r.get("qth"),
                          comment=r.get("comment"), their_park=r.get("pota_ref") or r.get("sig_info"),
                          source=source)
        return n

    def delete(self, qid):
        with self.lock:
            for r in self._rows("WHERE id=? AND gone=0", (qid,)):
                self._person(r, r, gone=True)               # it stays as a mark: a gap would be filled again by the other copies
            self.db.commit()
        self._told()

    def correct(self, qid, **values):
        """A person corrected the contact with this id of recent()."""
        with self.lock:
            for r in self._rows("WHERE id=? AND gone=0", (qid,)):
                self._person(r, {**r, **values})
            self.db.commit()
        self._told()

    def _person(self, row, new, gone=False):
        """What a person did to a shown contact, written once: under its smallest id, with all its others, and later than every version that can be seen here."""
        ids = {row["uuid"], *row["aka"].split()}
        parts = [e for i in ids for e in self._parts("WHERE uuid=?", (i,))]
        e = written(new, row["uuid"], max(map(revision, parts)) + 1, max(int(time.time()), *(changed(p) + 1 for p in parts)), ids, gone)
        self._take(e)
        self._show([e[ID]])
        self.version += 1

    def _told(self):
        if self.on_change:
            self.on_change()

    # ------------------------------------------------------------------ what was deleted or replaced
    def past(self, limit=200):
        """What can be put back: deleted contacts, and earlier versions that say something else than the contact does now. Rows like those of recent(), with a word in "past"."""
        with self.lock:
            now = self._rows()
            olds = self.db.execute("SELECT rowid, at, version FROM kept ORDER BY at DESC LIMIT 5000").fetchall()
            rows = [{**r, **self._last(r), "id": f"gone {r['uuid']}", "past": "Deleted", "at": r["changed"] or 0} for r in now if r["gone"]]
        known, seen = {i: r for r in now for i in (r["uuid"], *r["aka"].split())}, set()
        for i, at, text in olds:
            uid, v, gone = old_version(json.loads(text))
            r = known.get(uid)
            what = tuple(v.get(k) for k in FIELDS)
            if r and not gone and not r["gone"] and (r["uuid"], what) not in seen and any(v.get(k) and v[k] != r[k] for k in FIELDS if k not in ("ts", "more", *LOCAL)):
                seen.add((r["uuid"], what))
                rows.append({**dict.fromkeys(FIELDS), **v, "id": f"kept {i}", "past": "Earlier", "at": at})
        return sorted(rows, key=lambda r: -r["at"])[:limit]

    def _last(self, row):
        """What a deleted contact said last, as columns: what its deletion says, or a correction kept here that says something else, because whoever deleted it never saw it."""
        ids = sorted({row["uuid"], *row["aka"].split()})
        olds = [json.loads(t) for (t,) in self.db.execute(f"SELECT version FROM kept WHERE uuid IN ({', '.join('?' * len(ids))})", ids)]
        olds = [e for e in olds if ID in e and GONE not in e]
        if not olds:
            return {}
        c = columns(max(olds, key=rank))
        other = {k: v for k, v in c.items() if k not in LOCAL and v is not None and v != row[k] and (k != "ts" or len(ids) == 1)}
        return {} if not other else {k: v for k, v in c.items() if k not in LOCAL} if len(ids) == 1 else other

    def put_back(self, i):
        """i: the "id" of a row of past(). It becomes the newest version, so it also wins in the other copies."""
        what, _, key = i.partition(" ")
        with self.lock:
            if what == "kept":
                old = self.db.execute("SELECT version FROM kept WHERE rowid=?", (key,)).fetchone()
                key, new, _gone = old_version(json.loads(old[0])) if old else ("", None, 0)
            now = self._row(key)
            if not now:
                return False
            self._person(now, {**now, **self._last(now)} if what == "gone" else new)
            self.db.commit()
        self._told()
        return True

    def load(self, text):
        """The contacts of an ADIF file, merged in: (how many it has, how many entries changed here)."""
        recs = []
        for r in parse_adif(text):
            r = {k.upper(): v.strip() for k, v in r.items()}
            if ID in r and r.get("OPERATOR") == r.get("STATION_CALLSIGN"):
                r.pop("OPERATOR", None)         # export() wrote it for programs that ask for it
            if r.get("STATION_CALLSIGN") == "NOCALL":
                del r["STATION_CALLSIGN"]
            e = sound(r, True) or sound({k: v for k, v in r.items() if not k.startswith("APP_OPENPMR_")}, True)
            if e and GONE not in e:             # deletions are never in a file
                recs.append(e)
        with self.lock:
            there = {i: r for r in self._rows("WHERE gone=0") for i in (r["uuid"], *r["aka"].split())}

        def same(e):                            # a contact of several entries is one in a file: nothing new in it
            c, r = columns(e), there.get(e[ID])
            return r and also(e) <= {r["uuid"], *r["aka"].split()} and all(c[k] == r[k] for k in FIELDS if k not in LOCAL)
        return len(recs), self.merge([e for e in recs if not same(e)])

    def marks(self):
        """[call, band, mode, grid] of all contacts, repeats left out: all that a radio's page gets to see."""
        with self.lock:
            rows = self.db.execute("SELECT DISTINCT call, band, mode, gridsquare FROM qso WHERE gone=0").fetchall()
        return {(c, (b or "").lower().strip("?"), (m or "").upper(), (g or "").upper()) for c, b, m, g in rows}

    # ------------------------------------------------------------------ the entries, and the contacts they make
    def _rows(self, where="", args=()):
        cols = ["id"] + FIELDS + list(SHARED)
        return [dict(zip(cols, r)) for r in self.db.execute(f"SELECT {', '.join(cols)} FROM qso {where}", args)]

    def _row(self, i):
        """The contact that has the entry with this id, or is called so."""
        return next(iter(self._rows("WHERE uuid IN (SELECT row FROM part WHERE uuid=? OR uuid IN (SELECT by FROM named WHERE uuid=?))", (i, i))), None)

    def _parts(self, where="", args=()):
        return [json.loads(t) for (t,) in self.db.execute(f"SELECT fields FROM part {where}", args)]

    def _write(self, e, local=None):
        text = json.dumps(e, ensure_ascii=False)
        if self.db.execute("UPDATE part SET call=?, fields=? WHERE uuid=?", (e["CALL"].upper(), text, e[ID])).rowcount == 0:
            self.db.execute("INSERT INTO part VALUES (?, ?, NULL, ?, ?)", (e[ID], e["CALL"].upper(), text, json.dumps(local) if local else None))
        self.db.execute("DELETE FROM named WHERE by=?", (e[ID],))
        self.db.executemany("INSERT OR IGNORE INTO named VALUES (?, ?)", [(i, e[ID]) for i in also(e)])

    def _take(self, e):
        """Takes in one version of one entry. True: something changed."""
        old = next(iter(self._parts("WHERE uuid=?", (e[ID],))), None)
        new = join(old, e) if old else e
        if old and GONE in old and GONE not in e and rank(e) < rank(old):       # a correction that whoever deleted the contact never saw: it can be put back
            self._keep(e)
        if new == old:
            return False
        if old:
            self._keep(old)
        self._write(new)
        return True

    def _keep(self, e):
        text = json.dumps(e, ensure_ascii=False)
        if not self.db.execute("SELECT 1 FROM kept WHERE uuid=? AND version=?", (e[ID], text)).fetchone():      # an old stick brings it every time
            self.db.execute("INSERT INTO kept VALUES (?, ?, ?)", (time.time(), e[ID], text))

    def _show(self, ids):
        """Works out anew the contacts that have to do with these entries: the same station, or linked by a name."""
        todo, parts, calls = set(ids), {}, set()
        while todo:
            i = todo.pop()
            for uid, call, row, text, local in self.db.execute("SELECT uuid, call, row, fields, local FROM part WHERE uuid=? OR uuid IN (SELECT by FROM named WHERE uuid=?)", (i, i)).fetchall():
                if uid in parts:
                    continue
                e = json.loads(text)
                parts[uid] = e, row, json.loads(local or "{}")
                todo |= {uid, *also(e)}
                if call not in calls:
                    calls.add(call)
                    todo |= {u for (u,) in self.db.execute("SELECT uuid FROM part WHERE call=?", (call,))}
                todo -= {uid}
        numbers = {}
        for row in {row for _e, row, _l in parts.values() if row} | set(parts):          # set(parts): from before there were entries
            numbers.update(self.db.execute("SELECT uuid, id FROM qso WHERE uuid=?", (row,)))
            self.db.execute("DELETE FROM qso WHERE uuid=?", (row,))
        cols, new = ["id"] + FIELDS + list(SHARED), []
        for group in together([e for e, _r, _l in parts.values()]):
            c = shown(group)
            mine = sorted(e[ID] for e in group)
            for i in mine:
                c.update({k: v for k, v in parts[i][2].items() if c.get(k) is None})
            c["id"] = next((n for n in (numbers.pop(u, None) for u in (c["uuid"], *(parts[i][1] for i in mine))) if n), None)       # the pages know a contact by its number
            new.append(c)
            self.db.executemany("UPDATE part SET row=? WHERE uuid=?", [(c["uuid"], i) for i in mine])
        new.sort(key=lambda c: c["id"] is None)          # those that get a new number last
        self.db.executemany(f"INSERT INTO qso ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})", [[c.get(k) for k in cols] for c in new])

    # ------------------------------------------------------------------ with other copies of the log
    def everything(self, uuids=None):
        """The entries as another copy needs them, deleted ones too; all, or those with these ids."""
        with self.lock:
            return self._parts() if uuids is None else [e for u in uuids for e in self._parts("WHERE uuid=?", (u,))]

    def months(self):
        """{"2026-12": (number, SHA-256 over the sorted lines "id:rev:SHA-256 of the entry")}: only months that differ have to be compared further."""
        by = collections.defaultdict(list)
        for e in self.everything():
            by[f"{e['QSO_DATE'][:4]}-{e['QSO_DATE'][4:6]}"].append(f"{e[ID]}:{e[REV]}:{digest(e)}")
        return {m: (len(v), hashlib.sha256("\n".join(sorted(v)).encode()).hexdigest()) for m, v in by.items()}

    def merge(self, records, yes=False, keep=False):
        """Takes in entries of another copy. Returns how many changed here. Nothing at all is changed if it raises.
        yes: a person has agreed to many deletions. keep: a person said that they were not meant to go."""
        clean = [e for e in map(sound, records) if e]           # damaged on the way: the next comparison asks for it again
        with self.lock:
            try:
                alive = self._rows("WHERE gone=0")
                new = [e[ID] for e in clean if self._take(e)]
                self._show(new)
                still = {i for r in self._rows("WHERE gone=0") for i in (r["uuid"], *r["aka"].split())} if new else None
                lost = [r for r in alive if not still & {r["uuid"], *r["aka"].split()}] if new else []
                if len(lost) > ASK_FROM and not yes and not keep:
                    raise TooMany(len(lost))
                for r in lost if keep else ():
                    self._person(self._row(r["uuid"]), r)
                self.db.commit()
            except BaseException:
                self.db.rollback()
                raise
            self.version += bool(new)
        if new:
            self._told()
        return len(new)

    def insist(self, records):
        """A person said that what these records delete was not meant to go: ours become the newer versions, and all else in them is taken in."""
        return self.merge(records, keep=True)

    def rejoin(self, other):
        """This is the log out of a backup, other the one that was in use until now: what was logged or corrected since the backup stays, and what was deleted
        since then comes back. Returns how many changed here."""
        n = self.insist(other.everything())
        with self.lock:
            for uid, local in other.db.execute("SELECT uuid, local FROM part WHERE local IS NOT NULL").fetchall():
                self.db.execute("UPDATE part SET local=? WHERE uuid=? AND local IS NULL", (local, uid))
            self.db.executemany("INSERT INTO kept SELECT ?1, ?2, ?3 WHERE NOT EXISTS (SELECT 1 FROM kept WHERE uuid=?2 AND version=?3)", other.db.execute("SELECT at, uuid, version FROM kept").fetchall())
            self._show([e[ID] for e in self._parts()])
            self.db.commit()
        return n

    def recent(self, limit=200, since=None):
        cols = ["id"] + FIELDS + ["uuid", "rev", "changed", "aka"]
        q = f"SELECT {', '.join(cols)} FROM qso WHERE gone=0"
        args = []
        if since:
            q += " AND ts>=?"
            args.append(since)
        q += " ORDER BY ts DESC LIMIT ?"
        args.append(limit)
        with self.lock:
            return [dict(zip(cols, r)) for r in self.db.execute(q, args)]

    def stats(self):
        with self.lock:
            total = self.db.execute("SELECT count(*) FROM qso WHERE gone=0").fetchone()[0]
            day0 = time.time() - (time.time() % 86400)
            today = self.db.execute("SELECT count(*) FROM qso WHERE gone=0 AND ts>=?", (day0,)).fetchone()[0]
            grids = self.db.execute("SELECT count(DISTINCT substr(gridsquare,1,4)) FROM qso "
                                    "WHERE gone=0 AND gridsquare IS NOT NULL AND gridsquare!=''").fetchone()[0]
            parks = self.db.execute("SELECT my_park, count(*) FROM qso WHERE gone=0 AND my_park!='' AND ts>=? "
                                    "GROUP BY my_park", (day0,)).fetchall()
        return {"total": total, "today": today, "grids": grids, "parks_today": parks}

    def worked(self, call):
        with self.lock:
            return self.db.execute("SELECT count(*) FROM qso WHERE gone=0 AND call=?", (call.upper(),)).fetchone()[0]

    def calls(self):
        """All callsigns in the log."""
        with self.lock:
            return {c for c, in self.db.execute("SELECT DISTINCT call FROM qso WHERE gone=0")}

    def activation(self, park):
        """The contacts of the latest activation of this park, oldest first."""
        rows = []
        for r in self.recent(1_000_000):
            if (r["my_park"] or "").upper() == park.upper():
                if rows and rows[-1]["ts"] - r["ts"] > ACTIVATION_GAP:
                    break
                rows.append(r)
        return rows[::-1]

    def export(self, park=None):
        """Write the latest activation of a park, or the whole log. Returns (file, number of contacts)."""
        rows = self.activation(park) if park else self.recent(1_000_000)[::-1]
        os.makedirs(EXPORT_DIR, exist_ok=True)
        mycall = (self.app.settings.get("callsign") if self.app else "") or "NOCALL"
        stamp = time.strftime("%Y%m%d-%H%M", time.gmtime())
        day = time.strftime("%Y%m%d", time.gmtime(rows[0]["ts"] if rows else None))
        name = (f"{mycall.replace('/', '-')}@{park.replace('/', '-')}-{day}.adi" if park
                else f"logbook-{stamp}.adi")
        path = os.path.join(EXPORT_DIR, name)

        def f(k, v):
            return f"<{k}:{len(v.encode())}>{v} "
        with open(path, "w", newline="") as out:
            out.write(f"Dashboard log export\n{f('ADIF_VER', '3.1.4')}{f('PROGRAMID', 'Dashboard')}<EOH>\n")
            for r in rows:
                e = written({**r, "station_callsign": r["station_callsign"] or mycall}, r["uuid"], r["rev"], r["changed"], r["aka"].split())
                e.setdefault("OPERATOR", mycall)
                out.write("".join(f(k, v) for k, v in e.items()) + "<EOR>\n")
        return path, len(rows)
