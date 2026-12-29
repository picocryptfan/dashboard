"""One full logbook on each computer: ids, deletions that stay deleted, and copies that come to the same result whatever the order."""
import atexit
import itertools
import os
import random
import shutil
import sqlite3
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import logbook  # noqa: E402

TOP = tempfile.mkdtemp()
atexit.register(shutil.rmtree, TOP, True)
N = itertools.count()
open_db = logbook.store.open_db


def unhurried(path):
    """Hundreds of logbooks and thousands of saves: none of them has to wait for a disk."""
    db = open_db(path)
    db.execute("PRAGMA synchronous=OFF")
    return db


logbook.store.open_db = unhurried


def book(path=None):
    logbook.DB = path or f"{TOP}/{next(N)}.db"
    return logbook.Logbook()


def seen(b):
    """The entries, and what is shown of them."""
    return sorted(map(logbook.digest, b.everything())), sorted([r[k] for k in r if k != "id" and k not in logbook.LOCAL] for r in b._rows())


def swap(*books):
    for _ in range(2):
        for a in books:
            for b in books:
                if a is not b:
                    b.merge(a.everything())


def kept(b):
    return b.db.execute("SELECT uuid, version FROM kept").fetchall()


def add(b, call, ts, **k):
    assert b.add(call=call, ts=ts, **{"band": "20m", "mode": "FT8", **k})
    return next(r for r in b.recent(9999) if r["call"] == call and r["ts"] == ts)


def test_an_old_file():
    p = f"{TOP}/old.db"
    db = sqlite3.connect(p)
    db.execute(f"CREATE TABLE qso (id INTEGER PRIMARY KEY, {', '.join(logbook.FIELDS)})")
    db.executemany("INSERT INTO qso (ts, call) VALUES (?, ?)", [(1e9, "VE3AAA"), (1.1e9, "VE3BBB")])
    db.commit()
    db.close()
    ids = {r["uuid"] for r in book(p).recent()}
    assert len(ids) == 2 and None not in ids and {r["uuid"] for r in book(p).recent()} == ids, "an id never changes"


def test_both_ways_and_once():
    a, b = book(), book()
    add(a, "VE3AAA", 1e9)
    add(b, "VE3BBB", 1e9)
    swap(a, b)
    assert seen(a) == seen(b) and len(a.recent()) == 2 and a.months() == b.months()
    assert a.merge(b.everything()) == 0, "nothing new changes nothing"


def test_deleted_stays_deleted():
    a, b, c = book(), book(), book()
    q = add(a, "VE3AAA", 1e9)
    swap(a, b, c)
    a.delete(q["id"])
    swap(a, b, c)
    assert not b.recent() and not c.recent() and b.stats()["total"] == 0 and b.worked("VE3AAA") == 0 and seen(a) == seen(c)
    assert add(a, "VE3AAA", 1e9), "it can be logged anew"


def test_logged_by_two_programs():
    a, b = book(), book()
    add(a, "VE3AAA", 1e9, mode="USB", name="Ann")
    add(b, "VE3AAA", 1e9 + 50, mode="SSB", gridsquare="FN03")
    old = b.everything()
    swap(a, b)
    (r,), (s,) = a.recent(), b.recent()
    assert r["name"] == s["name"] == "Ann" and r["gridsquare"] == "FN03" and seen(a) == seen(b)
    a.merge(old)
    assert len(a.recent()) == 1, "an older copy doesn't bring it back"
    add(a, "VE3AAA", 1e9 + 500, mode="SSB")
    a.merge([])
    assert len(a.recent()) == 2


def version(b, call, **k):
    """A person corrects it."""
    b.correct(next(r for r in b.recent() if r["call"] == call)["id"], **k)


def two_ids(**k):
    """The same contact in two copies, the first with the smaller id."""
    while True:
        a, b = book(), book()
        x, y = add(a, "VE3AAA", 1e9, **k), add(b, "VE3AAA", 1e9 + 10)
        if x["uuid"] < y["uuid"]:
            return a, b


def test_a_correction_on_the_larger_id():
    a, b = two_ids(rst_sent="-10", name="Ann")
    version(b, "VE3AAA", rst_sent="-05")
    swap(a, b)
    (r,) = a.recent()
    assert r["rst_sent"] == "-05" and r["name"] == "Ann" and seen(a) == seen(b), r


def test_groups_that_overlap():
    a, b, c = book(), book(), book()
    add(a, "VE3AAA", 1e9)
    add(b, "VE3AAA", 1e9 + 10, name="Ann")
    add(c, "VE3AAA", 1e9 + 20, gridsquare="FN03")
    one, two = book(), book()
    for k, parts in ((one, (a, b)), (two, (a, c))):
        for p in parts:
            k.merge(p.everything())
    assert one.months() != two.months()
    swap(one, two)
    (r,) = one.recent()
    assert (r["name"], r["gridsquare"]) == ("Ann", "FN03") and seen(one) == seen(two) and len(r["aka"].split()) == 2 and len(one.everything()) == 3


def test_an_old_stick():
    for first in (True, False):
        a, b = two_ids()
        if not first:
            a, b = b, a
        stick = b.everything()
        a.delete(a.recent()[0]["id"])
        a.merge(stick)
        assert not a.recent(), "the old stick brought it back"
        swap(a, b)
        assert not b.recent() and seen(a) == seen(b)
        add(a, "VE3AAA", 1e9 + 5, name="Bo")      # deleted because it was wrong, and typed again
        swap(a, b)
        assert [r["name"] for r in b.recent()] == ["Bo"] and seen(a) == seen(b)
    a, b = two_ids()
    one = book()
    one.merge(a.everything() + b.everything())   # joined here, and deleted elsewhere under one of its ids
    b.delete(b.recent()[0]["id"])
    swap(one, b)
    assert not one.recent() and seen(one) == seen(b), "joining is no correction: it doesn't outweigh a deletion"


def test_many_deletions_ask():
    a, b = book(), book()
    for i in range(30):
        add(a, f"VE3A{chr(65 + i % 26)}{i}", 1e9 + i * 1000)
    swap(a, b)
    for r in a.recent(99):
        a.delete(r["id"])
    before = seen(b)
    try:
        b.merge(a.everything())
        raise SystemExit("nobody was asked")
    except logbook.TooMany as e:
        assert e.args[0] == 30 and seen(b) == before, "nothing may have changed"
    c = book()
    c.merge(b.everything())
    c.insist(a.everything())
    assert len(c.recent(99)) == 30
    a2 = book()
    a2.merge(a.everything())
    a2.merge(c.everything())
    assert len(a2.recent(99)) == 30 and seen(a2) == seen(c), "a no goes back to the copy where they were deleted"
    b.merge(a.everything(), yes=True)
    assert not b.recent() and b.db.execute("SELECT count(*) FROM kept").fetchone()[0] >= 30


def test_put_back():
    a, b = two_ids(rst_sent="-10")
    swap(a, b)
    a.delete(a.recent()[0]["id"])
    swap(a, b)
    (p,) = [p for p in b.past() if p["past"] == "Deleted"]
    assert b.put_back(p["id"]) and not b.put_back("gone nobody") and not b.put_back("kept 99999")
    swap(a, b)
    assert a.recent()[0]["rst_sent"] == "-10" and seen(a) == seen(b) and not [p for p in a.past() if p["past"] == "Deleted"]
    version(a, "VE3AAA", rst_sent="+99")
    (p,) = a.past()
    assert p["past"] == "Earlier" and p["rst_sent"] == "-10"
    a.put_back(p["id"])
    swap(a, b)
    assert b.recent()[0]["rst_sent"] == "-10" and seen(a) == seen(b)


def test_files():
    a = book()
    logbook.EXPORT_DIR = TOP
    a.add(call="VE3AAA", ts=1e9, band="20m", mode="FT8", freq=14_074_000, name="Zoë Éloïse", comment="a < b", my_park="CA-0001", their_park="CA-0002", more='{"TX_PWR": "5"}')
    a.add(call="VE3BBB", ts=1.1e9, band="2m", mode="USB", rst_sent="59")
    path, n = a.export()
    text = open(path).read()
    assert n == 2 and a.load(text) == (2, 0), "its own file changes nothing"
    b = book()
    assert b.load(text) == (2, 2) and b.load(text) == (2, 0)
    x, y = a.recent(), b.recent()
    for k in ("ts", "call", "band", "freq", "mode", "name", "comment", "my_park", "their_park", "rst_sent", "uuid", "rev"):
        assert [q[k] or None for q in x] == [q[k] or None for q in y], (k, x, y)
    a.delete(x[0]["id"])
    a.load(text)
    assert len(a.recent()) == 1, "an old file doesn't bring a deleted one back"
    other = "by another program <EOH> <CALL:6>ve3ccc <QSO_DATE:8:D>20200101 <TIME_ON:4>1200 <BAND:3>40M <MODE:3>SSB <NAME:3>Zoë <TX_PWR:1>5 <EOR><CALL:6>VE3DDD<EOR>"
    assert b.load(other) == (1, 1) and b.load(other) == (1, 0)
    q = b.recent()[-1] if b.recent()[-1]["call"] == "VE3CCC" else next(q for q in b.recent() if q["call"] == "VE3CCC")
    assert (q["name"], q["band"], q["more"]) == ("Zoë", "40m", '{"TX_PWR": "5"}'), q


def test_the_list_for_a_page():
    import json

    import loglist
    a = book()
    for i in range(3000):
        a.add(call=f"VE3{i:04d}", ts=1e9 + 1000 * i, band="20m", mode="FT8", gridsquare="FN03", name="secret")
    a.add(call="VE30000", ts=1.5e9, band="20m", mode="FT8", gridsquare="FN03")
    t = loglist.Teller()
    assert t.update("p", False, a.marks(), 65536) == []
    ms = t.update("p", True, a.marks(), 65536)
    assert len(ms) > 1 and [m["part"] for m in ms] == list(range(1, ms[0]["of"] + 1)) and sum(len(m["contacts"]) for m in ms) == 3000
    assert all(len(json.dumps(m, separators=(",", ":"))) + 1 <= 65536 and "secret" not in json.dumps(m) for m in ms)
    assert t.update("p", True, a.marks(), 65536) == []
    a.add(call="VE3ZZZ", ts=1.6e9, band="40M", mode="ft8")
    (m,) = t.update("p", True, a.marks(), 65536)
    assert m == {"type": "log", "count": 2, "add": [["VE3ZZZ", "40m", "FT8", ""]]}
    a.delete(a.recent(1)[0]["id"])
    assert "contacts" in t.update("p", True, a.marks(), 65536)[0]
    assert t.update("p", False, a.marks(), 65536) == [{"type": "log", "contacts": [], "off": True}] and t.update("p", False, set(), 65536) == []
    t.update("p", True, a.marks(), 65536)
    assert t.update("q", True, a.marks(), 65536)[0]["part"] == 1, "a new start begins at part 1"
    assert loglist.Teller().update("p", True, set(), 65536) == [{"type": "log", "count": 1, "part": 1, "of": 1, "contacts": []}]


def test_damaged():
    a = book()
    add(a, "VE3AAA", 1e9)
    good = a.everything()[0]
    b = book()
    for bad in ({}, None, 5, {**good, logbook.ID: "x"}, {**good, logbook.REV: "many"}, {**good, "QSO_DATE": "20260231"}, {**good, "TIME_ON": "12:00"}, {**good, "CALL": " "},
                {**good, logbook.AKA: "no id"}, {**good, "CALL": ["x"]}, {**good, logbook.REV: "-1"}, {**good, logbook.CHANGED: "1e400"}, {**good, logbook.ID: good[logbook.ID].upper()}):
        assert b.merge([bad]) == 0
    assert b.merge([good]) == 1


def test_any_order():
    for seed in range(120):
        rnd = random.Random(seed)
        books = [book() for _ in range(3)]
        for _ in range(25):
            b = rnd.choice(books)
            do = rnd.random()
            if do < 0.6:
                b.add(call=f"VE3{rnd.choice('ABC')}", ts=1e9 + rnd.randrange(0, 1500), band="20m", mode=rnd.choice(("USB", "SSB", "FT8")), name=rnd.choice((None, "Ann", "Bo")))
            elif do < 0.75 and b.recent():
                b.delete(rnd.choice(b.recent())["id"])
            elif do < 0.82 and b.recent():
                version(b, rnd.choice(b.recent())["call"], **rnd.choice(({"comment": str(rnd.random())}, {"band": "40m"}, {"ts": 1e9 + rnd.randrange(0, 1500)}, {"name": None})))
            else:
                b.merge(rnd.choice(books).everything())
        for _ in range(5):
            for a, b in rnd.sample(list(itertools.permutations(books, 2)), 6):
                b.merge(a.everything())
        assert seen(books[0]) == seen(books[1]) == seen(books[2]), seed
        for b in books:
            assert b.merge(books[0].everything()) == 0, "it has to come to rest"
        every = [r for b in books for r in b.everything()]
        rnd.shuffle(every)
        one = book()                            # one by one, in any order, some of them twice
        for r in every:
            one.merge([r], yes=True)
        assert seen(one) == seen(books[0]) and one.months() == books[0].months(), seed


def test_a_correction_the_deleter_never_saw():
    a, b = book(), book()
    add(a, "VE3AAA", 1e9)
    swap(a, b)
    b.correct(b.recent()[0]["id"], name="Ann", comment="from Toronto")
    a.delete(a.recent()[0]["id"])
    (e,) = a.everything()
    a.merge([{**e, logbook.CHANGED: str(int(e[logbook.CHANGED]) + 9)}])          # deleted a little later than corrected
    for _ in range(3):
        a.merge(b.everything())                 # the correction arrives, and is beaten
    assert not a.recent() and len(kept(a)) == len(set(kept(a))), "each is kept once"
    assert a.put_back(a.past()[0]["id"]) and a.recent()[0]["name"] == "Ann", "it comes back as it was corrected"
    swap(a, b)
    assert b.recent()[0]["comment"] == "from Toronto" and seen(a) == seen(b)


def test_a_log_from_before():
    """Until beta 3 there were only the contacts."""
    p = f"{TOP}/beta3.db"
    db = sqlite3.connect(p)
    db.execute(f"CREATE TABLE qso (id INTEGER PRIMARY KEY, {', '.join(logbook.FIELDS)}, uuid TEXT, rev INTEGER DEFAULT 1, changed REAL, gone INTEGER DEFAULT 0, aka TEXT DEFAULT '')")
    a, b, c = (f"00000000-0000-4000-8000-00000000000{x}" for x in "abc")
    q = "INSERT INTO qso (ts, call, band, freq, mode, gridsquare, my_lat, uuid, rev, changed, gone, aka) VALUES (?, ?, '20m', 14074000, 'FT8', 'fn03', 43.6, ?, ?, ?, ?, ?)"
    db.executemany(q, [(1e9 + 0.7, "VE3AAA", a, 1, 1e9 + 0.7, 0, b), (1.1e9, "VE3BBB", c, 2, 1.2e9, 1, "")])
    db.execute("CREATE TABLE kept (at REAL, uuid TEXT, version TEXT)")
    db.execute("INSERT INTO kept VALUES (1.0e9, ?, ?)", (b, '{"uuid": "%s", "ts": 1000000000.0, "call": "VE3AAA", "band": "20m", "mode": "FT8", "name": "Bo", "gone": 0, "rev": 1, "changed": 1e9, "aka": ""}' % b))
    db.commit()
    db.close()
    for _ in range(2):
        x = book(p)
        (r,) = x.recent()
        assert (r["uuid"], r["aka"], r["ts"], r["my_lat"], r["id"], r["gridsquare"]) == (a, b, 1e9, 43.6, 1, "FN03"), r
        assert sorted(e[logbook.ID] for e in x.everything()) == [a, c] and {p["past"] for p in x.past()} == {"Deleted", "Earlier"}
    x.put_back(next(p for p in x.past() if p["past"] == "Earlier")["id"])
    (r,) = x.recent()
    assert (r["name"], r["uuid"], r["id"], r["my_lat"]) == ("Bo", a, 1, 43.6), r
    x.put_back(next(p for p in x.past() if p["past"] == "Deleted")["id"])
    assert {r["call"] for r in x.recent()} == {"VE3AAA", "VE3BBB"}


def test_what_a_person_does_counts_in_that_order():
    """Also with a clock that is wrong, and in the same second."""
    b = book()
    q = add(b, "VE3AAA", 1e9)
    real, logbook.time.time = logbook.time.time, lambda: 1000.0                     # a clock at the beginning of 1970
    try:
        for i in range(5):
            b.delete(b.recent()[0]["id"])
            assert not b.recent()
            b.put_back(b.past()[0]["id"])
            b.correct(b.recent()[0]["id"], name=f"Ann {i}")
            assert b.recent()[0]["name"] == f"Ann {i}" and b.recent()[0]["id"] == q["id"], "the pages know it by its number"
    finally:
        logbook.time.time = real


for name, fn in list(globals().items()):
    if name.startswith("test_"):
        fn()
        print("ok ", name)
print("one log: all passed")
