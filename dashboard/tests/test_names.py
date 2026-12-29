"""The program is made of many classes put together: no two of them may use one name for different things."""
import glob
import os
import re

HERE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
MIXED = re.search(r"^class Dashboard\(([^)]*)\)", open(f"{HERE}/gridsquare.py").read(), re.M | re.S).group(1).replace("\n", " ").replace(" ", "").split(",")
SHARED = {"cm_ends", "cm_pages", "cm_open"}


def test_no_name_twice():
    where = {}
    for path in glob.glob(f"{HERE}/cm_*.py"):
        text = open(path).read()
        names = re.findall(r"^    def (cm_\w+)", text, re.M)
        for line in re.findall(r"^\s+((?:self\.cm_\w+(?:, |, self| = )?)+.*? = )", text, re.M):
            names += re.findall(r"self\.(cm_\w+)(?=[,\s])", line)
        for n in set(names) - SHARED:
            where.setdefault(n, set()).add(os.path.basename(path))
    twice = {n: sorted(f) for n, f in where.items() if len(f) > 1}
    assert not twice, twice


def test_no_page_hides_another():
    """The pages of the first layout: a function with a name that another page has too would never be called."""
    where = {}
    for path in glob.glob(f"{HERE}/page_*.py") + [f"{HERE}/sdr_ui.py"]:
        for cls, body in re.findall(r"^class (\w+)[^\n]*:\n((?:(?:[ ]+[^\n]*)?\n)+)", open(path).read(), re.M):
            if cls in MIXED:
                for n in re.findall(r"^    def (\w+)", body, re.M):
                    where.setdefault(n, set()).add(cls)
    twice = {n: sorted(c) for n, c in where.items() if len(c) > 1}
    assert len(where) > 300 and not twice, twice


def test_no_value_twice():
    """Two pages of the first layout that keep different things under one name: the later one wins, the other shows nothing."""
    import ast
    same = {"draft_pts", "highlight", "selected", "sel_kind", "sel_obj", "route", "sim", "trail", "trail_state", "tk", "tk_at", "tk_leg", "psk_reports", "psk_target",
            "speed", "course", "me", "gps_lost",
            "trip", "goal", "kept_route", "plan_pts", "ms_pts", "ms_closed"}             # one thing, used by several pages on purpose; the last six are set again after a restart
    where = {}
    for path in glob.glob(f"{HERE}/page_*.py") + [f"{HERE}/sdr_ui.py"]:
        for cls in ast.parse(open(path).read()).body:
            if isinstance(cls, ast.ClassDef) and cls.name in MIXED:
                for n in ast.walk(cls):
                    for x in n.targets if isinstance(n, ast.Assign) else []:
                        for y in x.elts if isinstance(x, ast.Tuple) else [x]:
                            if isinstance(y, ast.Attribute) and isinstance(y.value, ast.Name) and y.value.id == "self":
                                where.setdefault(y.attr, set()).add(cls.name)
    twice = {n: sorted(c) for n, c in where.items() if len(c) > 1 and n not in same}
    assert len(where) > 300 and not twice, twice


if __name__ == "__main__":
    test_no_value_twice()
    test_no_name_twice()
    test_no_page_hides_another()
    print("names: ok")
