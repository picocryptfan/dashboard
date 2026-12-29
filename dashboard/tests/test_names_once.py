"""The Dashboard is put together from many classes: a name that two of them set up for different things breaks both.
(26 December: the trip keeper and the trails both had kept_at, so the whole map was drawn anew every ten seconds.)"""
import ast
import collections
import glob
import os
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def first_values():
    """{name: {file: [value, …]}} of what the page classes and the window itself set on self when they start."""
    out = collections.defaultdict(lambda: collections.defaultdict(list))
    window = next(c for c in ast.parse(open(HERE + "/gridsquare.py").read()).body if isinstance(c, ast.ClassDef) and c.name == "Dashboard")
    parts = {"Dashboard"} | {b.id if isinstance(b, ast.Name) else b.attr for b in window.bases}
    begun = {n.attr for n in ast.walk(window) if isinstance(n, ast.Attribute) and n.attr.startswith("start_")}
    for path in sorted(glob.glob(HERE + "/page_*.py")) + [HERE + "/gridsquare.py"]:
        for c in ast.parse(open(path).read()).body:
            if not isinstance(c, ast.ClassDef) or c.name not in parts:
                continue
            for f in c.body:
                if isinstance(f, ast.FunctionDef) and (f.name == "__init__" or f.name.startswith("build_") or f.name in begun):
                    for n in ast.walk(f):
                        for t in (n.targets if isinstance(n, ast.Assign) else ()):
                            for x in (t.elts if isinstance(t, ast.Tuple) else (t,)):
                                if isinstance(x, ast.Attribute) and isinstance(x.value, ast.Name) and x.value.id == "self":
                                    out[x.attr][os.path.basename(path) + ":" + c.name].append(n.lineno)
    return out


def set_on_self(path, only=None):
    """{name} of what the classes in a file set on self, anywhere."""
    out = set()
    for c in ast.parse(open(path).read()).body:
        if isinstance(c, ast.ClassDef) and (only is None or c.name == only):
            for n in ast.walk(c):
                for t in (n.targets if isinstance(n, ast.Assign) else ()):
                    for x in (t.elts if isinstance(t, ast.Tuple) else (t,)):
                        if isinstance(x, ast.Attribute) and isinstance(x.value, ast.Name) and x.value.id == "self":
                            out.add(x.attr)
    return out


def connected_clashes():
    """28 December: the radios of connectors set self.speaker, which was the voice of the directions."""
    mine = set_on_self(HERE + "/cm_connect.py", "Connected") - {"ls_on", "ls_cur", "fix"}   # on purpose: a receiver that played is ended; where a lent position is from
    assert "conn" in mine
    others = [p for p in glob.glob(HERE + "/*.py") if os.path.basename(p).startswith(("page_", "cm_", "gridsquare", "sdr_ui", "rounds", "tips")) and not p.endswith("cm_connect.py")]
    theirs = {os.path.basename(p): set_on_self(p) for p in others}
    return {n: [p for p, names in theirs.items() if n in names] for n in sorted(mine) if any(n in names for names in theirs.values())}


if __name__ == "__main__":
    assert "going_at" in first_values() and "kept_at" in first_values()         # it does look where the clash was
    twice = {k: dict(v) for k, v in first_values().items() if len(v) > 1}
    for k, v in twice.items():
        print(k, v)
    clash = connected_clashes()
    print("names tests:", f"{len(twice)} set up twice" if twice else f"taken by the radios of connectors: {clash}" if clash else "all passed")
    sys.exit(bool(twice or clash))
