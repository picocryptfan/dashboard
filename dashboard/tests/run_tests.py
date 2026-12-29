"""Tiny test runner: calls every test_* function and reports."""
import sys
import traceback


def run_all(names, title):
    bad = 0
    for name, fn in sorted(names.items()):
        if name.startswith("test_"):
            try:
                fn()
            except Exception:
                bad += 1
                print("FAILED", name)
                traceback.print_exc()
    print(f"{title} tests:", "all passed" if not bad else f"{bad} FAILED")
    sys.exit(bool(bad))
