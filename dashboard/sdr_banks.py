"""Frequency memory banks for the SDR page: named banks of memories, lockouts, CHIRP CSV import/export.

Stored in ~/.local/share/gridsquare/freqbanks.json:
  {"version": 1, "banks": [{"name": str, "memories": [memory, ...]}], "lockouts": [hz, ...]}
A memory: {"name", "hz", "mode" (fm|am|wbfm|usb|lsb), "bw" (Hz), "squelch" (0-300, rx_fm scale; 0 = page
default), "duplex" ("", "+", "-", "split", "off"), "offset" (Hz), "tone_mode" ("", "Tone", "TSQL", "DTCS",
"Cross"), "rtone", "ctone" (Hz), "dtcs" (int), "dtcs_pol" ("NN"), "notes", "skip" (bool)}.
Pure Python (no GTK) so it can be unit-tested.
"""
import csv
import io
import os

import freqdb
import sdr_dsp
import store

PATH = os.path.expanduser("~/.local/share/gridsquare/freqbanks.json")
MODES = ["fm", "am", "wbfm", "usb", "lsb"]
DEFAULT_BW = {**sdr_dsp.DEFAULT_BW, "fm": 25_000}
BW_CHOICES = [3_000, 6_000, 10_000, 12_500, 16_000, 25_000, 200_000]
CHIRP_COLS = ["Location", "Name", "Frequency", "Duplex", "Offset", "Tone", "rToneFreq", "cToneFreq", "DtcsCode",
              "DtcsPolarity", "RxDtcsCode", "CrossMode", "Mode", "TStep", "Skip", "Power", "Comment", "URCALL",
              "RPT1CALL", "RPT2CALL", "DVCODE"]
CTCSS = [67.0, 69.3, 71.9, 74.4, 77.0, 79.7, 82.5, 85.4, 88.5, 91.5, 94.8, 97.4, 100.0, 103.5, 107.2, 110.9,
         114.8, 118.8, 123.0, 127.3, 131.8, 136.5, 141.3, 146.2, 151.4, 156.7, 159.8, 162.2, 165.5, 167.9, 171.3,
         173.8, 177.3, 179.9, 183.5, 186.2, 189.9, 192.8, 196.6, 199.5, 203.5, 206.5, 210.7, 218.1, 225.7, 229.1,
         233.6, 241.8, 250.3, 254.1]

# (freqdb channel name, MHz) picked for the starter bank, in this order
STARTER = [("Ch 16", 156.800), ("Ch 09", 156.450), ("Ch 68", 156.425), ("Ch 21B", 161.650), ("Ch 83B", 161.775),
           ("2 m FM calling", 146.520), ("70 cm FM calling", 446.000), ("FRS/GMRS 1", 462.5625),
           ("FRS/GMRS 3", 462.6125), ("FRS/GMRS 20", 462.675), ("Guard", 121.500), ("CB 9", 27.065),
           ("CB 19", 27.185)]


def memory(name, hz, mode="fm", bw=None, squelch=0, notes="", **kw):
    m = {"name": str(name or "").strip() or f"{hz / 1e6:.4f}", "hz": int(round(hz)),
         "mode": mode if mode in MODES else "fm", "bw": int(bw or DEFAULT_BW.get(mode, 25_000)),
         "squelch": int(squelch or 0), "duplex": "", "offset": 0, "tone_mode": "", "rtone": 88.5, "ctone": 88.5,
         "dtcs": 23, "dtcs_pol": "NN", "notes": str(notes or ""), "skip": False}
    for k, v in kw.items():
        if k in m:
            m[k] = v
    return m


def tone_text(m):
    t = m.get("tone_mode") or ""
    if t == "Tone":
        return f"Tone {m.get('rtone', 88.5):.1f}"
    if t == "TSQL":
        return f"TSQL {m.get('ctone', 88.5):.1f}"
    if t == "DTCS":
        return f"DCS {int(m.get('dtcs', 23)):03d}"
    if t == "Cross":
        return "Cross tone"
    return ""


def describe(m):
    """One-line summary: '146.5200 MHz · FM 16 kHz · TSQL 100.0 · +600k'."""
    parts = [f"{m['hz'] / 1e6:.4f} MHz", f"{m['mode'].upper()} {m['bw'] / 1000:g} kHz"]
    if tone_text(m):
        parts.append(tone_text(m))
    if m.get("duplex") in ("+", "-") and m.get("offset"):
        parts.append(f"{m['duplex']}{m['offset'] / 1e6:g} MHz")
    if m.get("squelch"):
        parts.append(f"sq {m['squelch']}")
    return " · ".join(parts)


def lookup_name(hz, tol=1500):
    """Name of a freqdb entry at this frequency (for naming quick saves), or ''."""
    best = None
    for e in freqdb.F:
        d = abs(e[2] * 1e6 - hz)
        if d <= tol and (best is None or d < best[0]):
            best = (d, e)
    return best[1][1] if best else ""


def guess_mode(hz):
    if 88e6 <= hz <= 108e6:
        return "wbfm"
    if 118e6 <= hz <= 137e6 or 225e6 <= hz <= 400e6 or 26.9e6 <= hz <= 27.41e6:
        return "am"
    if hz < 30e6:
        return "usb"
    return "fm"


class Banks:
    def __init__(self, path=PATH):
        self.path = path
        self.data = {"version": 1, "banks": [], "lockouts": []}
        self.load()

    # ---------------------------------------------------------------- persistence
    def load(self):
        d = store.read_json(self.path, precious=True)
        if isinstance(d, dict) and isinstance(d.get("banks"), list):
            self.data = d
            self.data.setdefault("lockouts", [])
            for b in self.data["banks"]:
                b["memories"] = [memory(**m) if "hz" in m else m for m in b.get("memories", [])]
        if not self.data["banks"]:
            self.data["banks"].append(starter_bank())
            self.save()

    def save(self):
        store.write_json(self.path, self.data, precious=True, indent=1)

    # ---------------------------------------------------------------- banks
    @property
    def banks(self):
        return self.data["banks"]

    def names(self):
        return [b["name"] for b in self.banks]

    def get(self, name):
        for b in self.banks:
            if b["name"] == name:
                return b
        return None

    def unique_name(self, name):
        base, n, out = name.strip() or "Bank", 2, name.strip() or "Bank"
        while self.get(out):
            out = f"{base} {n}"
            n += 1
        return out

    def add_bank(self, name):
        b = {"name": self.unique_name(name), "memories": []}
        self.banks.append(b)
        self.save()
        return b

    def rename_bank(self, old, new):
        b = self.get(old)
        new = new.strip()
        if not b or not new:
            return None
        if new != old:
            b["name"] = self.unique_name(new)
        self.save()
        return b["name"]

    def delete_bank(self, name):
        self.data["banks"] = [b for b in self.banks if b["name"] != name]
        self.save()

    # ---------------------------------------------------------------- memories
    def add_memory(self, bank, m):
        b = self.get(bank) or self.add_bank(bank)
        b["memories"].append(m)
        self.save()
        return len(b["memories"]) - 1

    def update_memory(self, bank, idx, m):
        b = self.get(bank)
        if b and 0 <= idx < len(b["memories"]):
            b["memories"][idx] = m
            self.save()

    def delete_memory(self, bank, idx):
        b = self.get(bank)
        if b and 0 <= idx < len(b["memories"]):
            del b["memories"][idx]
            self.save()

    def find(self, bank, hz, tol=500):
        b = self.get(bank)
        for i, m in enumerate(b["memories"] if b else []):
            if abs(m["hz"] - hz) <= tol:
                return i
        return -1

    # ---------------------------------------------------------------- lockouts (scanner skip list)
    def locked(self, hz, tol=500):
        return any(abs(hz - x) <= tol for x in self.data["lockouts"])

    def toggle_lockout(self, hz, tol=500):
        """Returns True if now locked out."""
        lo = self.data["lockouts"]
        if self.locked(hz, tol):
            self.data["lockouts"] = [x for x in lo if abs(hz - x) > tol]
            res = False
        else:
            lo.append(int(round(hz)))
            res = True
        self.save()
        return res

    def clear_lockouts(self):
        self.data["lockouts"] = []
        self.save()

    # ---------------------------------------------------------------- CHIRP CSV
    def import_chirp(self, path, bank_name=None):
        with open(path, newline="", encoding="utf-8-sig") as f:
            mems, skipped = parse_chirp(f.read())
        name = bank_name or os.path.splitext(os.path.basename(path))[0]
        b = self.add_bank(name)
        b["memories"] = mems
        self.save()
        return b["name"], len(mems), skipped

    def export_chirp(self, bank, folder=os.path.expanduser("~/Documents")):
        b = self.get(bank)
        os.makedirs(folder, exist_ok=True)
        safe = "".join(c if c.isalnum() or c in "-_ " else "_" for c in bank).strip() or "bank"
        path = sdr_dsp.free_path(os.path.join(folder, f"{safe}.csv"))
        with open(path, "w", newline="") as f:
            f.write(to_chirp(b["memories"] if b else []))
        return path


def starter_bank():
    mems = []
    for name, mhz in STARTER:
        e = next((x for x in freqdb.F if x[1] == name and abs(x[2] - mhz) < 1e-4), None)
        if not e:
            continue
        _, ch, f, _, bw, notes, action = e
        mode = action if action in MODES else "fm"
        bw_hz = {"fm": 12_500 if "12.5" in bw else 25_000 if "25" in bw else 16_000}.get(mode, DEFAULT_BW[mode])
        label = ("Marine " + ch) if ch.startswith("Ch ") else {"Guard": "Air Guard 121.5"}.get(ch, ch)
        mems.append(memory(label, f * 1e6, mode, bw_hz, notes=notes))
    return {"name": "Starter", "memories": mems}


def _f(v, default=0.0):
    try:
        return float(str(v).strip())
    except ValueError:
        return default


def parse_chirp(text):
    """CHIRP CSV text -> (memories, number of rows skipped). Columns are found by header name."""
    rows = list(csv.DictReader(io.StringIO(text)))
    out, skipped = [], 0
    for r in rows:
        r = {(k or "").strip(): (v or "").strip() for k, v in r.items() if k}
        mhz = _f(r.get("Frequency", ""), 0)
        if mhz <= 0:
            skipped += 1
            continue
        cm = r.get("Mode", "FM").upper()
        mode = {"FM": "fm", "NFM": "fm", "WFM": "wbfm", "AM": "am", "NAM": "am", "USB": "usb", "LSB": "lsb",
                "CW": "usb", "CWR": "lsb"}.get(cm, "fm")
        bw = {"NFM": 12_500, "NAM": 6_000, "CW": 3_000}.get(cm, DEFAULT_BW[mode])
        tm = r.get("Tone", "")
        out.append(memory(r.get("Name", "") or f"{mhz:.4f}", mhz * 1e6, mode, bw, notes=r.get("Comment", ""),
                          duplex=r.get("Duplex", "") if r.get("Duplex", "") in ("+", "-", "split", "off") else "",
                          offset=int(round(_f(r.get("Offset", "0")) * 1e6)),
                          tone_mode=tm if tm in ("Tone", "TSQL", "DTCS", "Cross") else "",
                          rtone=_f(r.get("rToneFreq", ""), 88.5), ctone=_f(r.get("cToneFreq", ""), 88.5),
                          dtcs=int(_f(r.get("DtcsCode", ""), 23)), dtcs_pol=r.get("DtcsPolarity", "") or "NN",
                          skip=r.get("Skip", "").upper() == "S"))
    return out, skipped


def to_chirp(mems):
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\r\n")
    w.writerow(CHIRP_COLS)
    for i, m in enumerate(mems):
        mode = {"wbfm": "WFM", "am": "AM", "usb": "USB", "lsb": "LSB"}.get(
            m["mode"], "NFM" if m.get("bw", 25_000) <= 12_500 else "FM")
        notes = m.get("notes", "").replace("\n", " ")
        w.writerow([i + 1, m["name"][:32], f"{m['hz'] / 1e6:.6f}", m.get("duplex", ""),
                    f"{m.get('offset', 0) / 1e6:.6f}", m.get("tone_mode", ""), f"{m.get('rtone', 88.5):.1f}",
                    f"{m.get('ctone', 88.5):.1f}", f"{int(m.get('dtcs', 23)):03d}", m.get("dtcs_pol", "NN"),
                    f"{int(m.get('dtcs', 23)):03d}", "Tone->Tone", mode, "5.00", "S" if m.get("skip") else "",
                    "5.0W", notes, "", "", "", ""])
    return buf.getvalue()


def range_channels(start_hz, stop_hz, step_hz, limit=20000):
    """Channel list for a band-range scan."""
    if step_hz <= 0 or stop_hz < start_hz:
        return []
    n = min(int((stop_hz - start_hz) // step_hz) + 1, limit)
    return [int(round(start_hz + i * step_hz)) for i in range(n)]
