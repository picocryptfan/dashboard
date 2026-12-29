"""The technical part of "Report a problem": what the dashboard noted when something went wrong, for people who don't know this device. It is made the other way round
than usual: nothing is blacked out, only what can't be personal is put in. From an error: its kind, our own files and functions with their line numbers, and Python's
own words where Python itself said them. Never: what somebody typed, names, call signs, places, paths, addresses, times, the language or the time zone."""
import ast
import builtins
import functools
import glob
import os
import platform
import re

HERE = os.path.dirname(os.path.abspath(__file__))
LOG = os.path.expanduser("~/.cache/gridsquare/errors.log")
SAID_BY_PYTHON = {"TypeError", "AttributeError", "NameError", "UnboundLocalError", "IndexError", "ZeroDivisionError", "RecursionError", "ImportError", "ModuleNotFoundError"}
MOST, FRAMES, SHOWN = 1500, 5, 3        # letters in all; steps of one error, the innermost; errors


@functools.cache
def our_words():
    """The names of functions, variables and modules in our own files, and Python's own. No texts out of them: those have names of places."""
    words = set(dir(builtins)) | {"NoneType"}
    for p in glob.glob(f"{HERE}/*.py"):
        words.add(os.path.basename(p)[:-3])
        try:
            with open(p, encoding="utf8") as f:
                tree = ast.parse(f.read())
        except (OSError, SyntaxError):
            continue
        for n in ast.walk(tree):
            for k in ("id", "attr", "name", "arg", "module"):
                v = getattr(n, k, None)
                if isinstance(v, str):
                    words.update(v.split("."))
    return words


def said(kind, message):
    """Python's words, with everything in quotes that isn't a name out of our program left out, and every number."""
    if kind not in SAID_BY_PYTHON or "\n" in message:
        return ""
    message = re.sub(r"'([^']*)'|\"([^\"]*)\"", lambda m: m[0] if all(w in our_words() for w in (m[1] or m[2] or "?").split(".")) else "…", message)
    message = re.sub(r"\(?(?:/|~|file:|https?:)\S*", "…", message)
    known = our_words() | {"unsupported", "operand", "s", "for", "object", "has", "no", "attribute", "is", "not", "list", "tuple", "string", "index", "out", "of", "range", "must", "be", "or", "a", "an",
                           "and", "to", "the", "from", "with", "takes", "given", "but", "was", "were", "missing", "required", "positional", "argument", "arguments", "keyword", "got", "unexpected", "multiple",
                           "values", "value", "defined", "referenced", "before", "assignment", "cannot", "access", "local", "variable", "where", "it", "associated", "callable", "iterable", "subscriptable",
                           "support", "does", "item", "indices", "integers", "slices", "integer", "real", "number", "division", "by", "zero", "maximum", "recursion", "depth", "exceeded", "module", "named",
                           "import", "name", "can", "only", "concatenate", "unhashable", "type", "between", "instances", "instance", "non", "unpack", "expected", "at", "most", "least", "exactly", "one", "in",
                           "while", "calling", "bad", "operands", "comparison", "partially", "initialized", "likely", "due", "circular", "function", "None"}
    return re.sub(r"[^\W\d_]\w*|\d+(?:\.\d+)?", lambda m: m[0] if m[0] in known else "#" if m[0][0].isdigit() else "…", message)[:200]


def step(path, line, function):
    """One step of an error: "page_cam.py:74 tick_light", or only that it went through somebody else's program."""
    name = os.path.basename(path)
    ours = re.fullmatch(r"[a-z0-9_]+\.py", name) and os.path.exists(os.path.join(HERE, name))
    return f"{name}:{line} {function if function in our_words() or function.startswith('<') else ''}".rstrip() if ours else None


def errors(text):
    """[(how often, "TypeError: what", ["page_cam.py:74 tick_light", …innermost first])], the latest first."""
    found = {}
    for part in re.split(r"^--- .*$", text, flags=re.M):
        last = part.rsplit("Traceback (most recent call last):", 1)
        if len(last) < 2:
            continue
        steps = [s for m in re.finditer(r'^  File "([^"\n]*)", line (\d+), in (\S+)$', last[1], re.M) if (s := step(*m.groups()))]
        end = re.search(r"^([A-Za-z_][\w.]*)(?::[ \t]*(.*))?\Z", last[1].strip().split("\n")[-1])
        kind = end[1].rsplit(".", 1)[-1] if end else "An error"
        kind = kind if kind in our_words() or kind in ("Error", "OperationalError", "DatabaseError") else "An error"
        what = said(kind, (end[2] or "") if end else "")
        key = f"{kind}: {what}" if what else kind, tuple(steps[::-1][:FRAMES])
        found[key] = found.pop(key, 0) + 1                      # the latest goes to the end
    return [(n, what, list(steps)) for (what, steps), n in reversed(found.items())]


def system(version, screen=None):
    """The program, the system and the screen: [line]"""
    out = [f"Dashboard {version or 'without a version'}, Python {platform.python_version()}"]
    try:
        from gi.repository import Adw, Gtk
        out[0] += f", GTK {Gtk.get_major_version()}.{Gtk.get_minor_version()}.{Gtk.get_micro_version()}, libadwaita {Adw.get_major_version()}.{Adw.get_minor_version()}"
    except (ImportError, AttributeError):
        pass
    try:
        name = platform.freedesktop_os_release()
        name = f"{name.get('NAME', 'Linux')} {name.get('VERSION_ID', '')}".strip()
    except OSError:
        name = platform.system()
    desk = [os.environ.get(k, "") for k in ("XDG_CURRENT_DESKTOP", "XDG_SESSION_TYPE")]
    out.append(", ".join([name, platform.machine(), *(d for d in desk if re.fullmatch(r"[A-Za-z:]{1,30}", d)), *([screen] if screen else [])]))
    try:
        gb = os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE") / 2 ** 30
        out.append(f"{os.cpu_count()} processor threads, {gb:.0f} GB of memory")
    except (OSError, ValueError):
        pass
    return out


def report(version, screen=None, log=LOG):
    """The whole text."""
    try:
        with open(log, encoding="utf8", errors="replace") as f:
            f.seek(max(0, os.path.getsize(log) - 300_000))
            text = f.read()
    except OSError:
        text = ""
    out, found = system(version, screen), errors(text)
    for n, what, steps in found[:SHOWN]:
        out.append(f"{'Once' if n == 1 else f'{n} times'}: {what}")
        if steps:
            out.append("  " + " < ".join(steps))
    if not found:
        out.append("No error was noted.")
    elif len(found) > SHOWN:
        out.append(f"{len(found) - SHOWN} other kinds of errors before these")
    return "\n".join(out)[:MOST]
