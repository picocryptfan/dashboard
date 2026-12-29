"""The logbook cases that Dashboard and OpenPMR's companion app both run (logbook-cases.json says how)."""
import atexit
import itertools
import json
import os
import random
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import logbook  # noqa: E402

TOP = tempfile.mkdtemp()
atexit.register(shutil.rmtree, TOP, True)
N = itertools.count()
open_db = logbook.store.open_db
FIELDS = {"CALL": "call", "BAND": "band", "NAME": "name", "COMMENT": "comment", "RST_SENT": "rst_sent", "RST_RCVD": "rst_rcvd", "GRIDSQUARE": "gridsquare", "APP_OPENPMR_UUID": "uuid",
          "APP_OPENPMR_AKA": "aka", "SUBMODE": "mode", "MODE": "mode", "TIME_ON": "ts", "QSO_DATE": "ts"}


def unhurried(path):
    """Hundreds of logbooks and thousands of saves: none of them has to wait for a disk."""
    db = open_db(path)
    db.execute("PRAGMA synchronous=OFF")
    return db


logbook.store.open_db = unhurried


def book():
    logbook.DB = f"{TOP}/{next(N)}.db"
    return logbook.Logbook()


def compare(books, expect):
    want = sorted(expect, key=lambda r: r["APP_OPENPMR_UUID"])
    for n, b in enumerate(books):
        have = sorted(b.recent(999), key=lambda r: r["uuid"])
        assert len(have) == len(want), f"copy {n + 1} shows {len(have)} contacts, not {len(want)}"
        for h, w in zip(have, want):
            as_columns = {**logbook.columns(w), "uuid": w["APP_OPENPMR_UUID"], "aka": w.get("APP_OPENPMR_AKA", "")}
            for f in w:
                if f in FIELDS:
                    a, b_ = h[FIELDS[f]] or "", as_columns[FIELDS[f]] or ""
                    assert a == b_, f"copy {n + 1}, {f}: {a!r}, not {b_!r}"
                elif f != "APP_OPENPMR_REV":
                    assert json.loads(h["more"] or "{}").get(f) == w[f], f"copy {n + 1}: {f} got lost"


def check(case, order):
    books = [book() for _ in case["copies"]]
    for b, recs in zip(books, case["copies"]):
        b.merge(recs)
    asked = False
    for _ in range(5):
        for i, j in order:
            all_there = books[i].everything()
            try:
                changed = books[j].merge(all_there)
            except logbook.TooMany:
                asked = True
                assert len(books[j].recent(999)) == len(case["copies"][j]), "it changed something before anybody said yes"
                changed = books[j].merge(all_there, yes=True)
    assert not changed, "it doesn't come to rest"
    assert asked == bool(case.get("asks")), "a person was asked" if asked else "nobody was asked"
    compare(books, case["expect"])
    if case.get("put_back"):
        b = books[case["put_back"]["copy"] - 1]
        (p,) = [p for p in b.past() if p["past"] == "Deleted"]
        assert b.put_back(p["id"])
        for i, j in order * 2:
            books[j].merge(books[i].everything())
        compare(books, case["put_back"]["expect"])
    assert all(b.months() == books[0].months() for b in books), "the monthly lines differ"
    for b in books:
        b.db.close()
    for f in os.listdir(TOP):                   # thousands of small files otherwise
        os.unlink(f"{TOP}/{f}")


with open(f"{HERE}/logbook-cases.json", encoding="utf8") as f:
    data = json.load(f)
cases = data["cases"]
assert data["format"] == 2
wrong = 0
for case in cases:
    pairs = list(itertools.permutations(range(len(case["copies"])), 2))
    orders = list(itertools.permutations(pairs))
    for order in orders if len(orders) < 150 else random.Random(1).sample(orders, 150):
        try:
            check(case, order)
        except AssertionError as e:
            print(f"WRONG {case['name']}, order {order}: {e}")
            wrong += 1
            break
    else:
        print("ok ", case["name"])
lines = []
for i, s in enumerate(data["sums"]):
    assert logbook.digest(s["entry"]) == s["sha256"], s
    lines.append({**s["entry"], logbook.ID: f"00000000-0000-4000-8000-{i:012d}"})
b = book()
b.merge(lines)
assert b.months() == {"2026-07": (len(lines), data["month"])}, b.months()
for s in data["forms"]:
    e = logbook.written(s["logged"], "x", 1, 1)
    assert {k: v for k, v in e.items() if not k.startswith("APP_OPENPMR_")} == s["written"], e
assert data["modes"] == logbook.SUBMODES
assert not wrong, f"{wrong} of {len(cases)}"
print(f"logbook cases: all {len(cases)} passed, and {len(data['sums'])} sums")
