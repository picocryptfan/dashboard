"""Frequency reference for the Dashboard (Canada-focused, with US/international where useful).

Each entry: (categories, channel/name, MHz, mode, bandwidth, notes, action)
  categories: space-separated tags from CATS
  mode: what to listen with (FM, AM, WFM, USB, LSB, CW, data mode names)
  action: how the play button listens — "fm", "am", "wbfm", "usb", "lsb", or a receiver job
          ("job:ships", "job:aircraft", "job:aprs", "job:sensors"), or None (reference only)
"""

CATS = [("all", "All"), ("fav", "Favourites"), ("emergency", "Emergency"), ("marine", "Marine"), ("air", "Air"), ("ham", "Ham"),
        ("personal", "CB / FRS / GMRS"), ("weather", "Weather & time"), ("data", "Data & digital"),
        ("military", "Military & gov"), ("space", "Space"), ("broadcast", "Broadcast"), ("devices", "ISM & devices")]

CAT_NOTES = {
    "all": "Everything, lowest to highest frequency. Tap play to listen with the SDR (HF needs the HackRF or an "
           "HF-capable dongle). Listening is fine on almost all of these; transmitting needs the right licence.",
    "fav": "Your starred and custom frequencies. Tap the star on any row to add it here, or + to add your own "
           "(repeaters, work channels, friends' simplex). The SDR page scanner can step through these.",
    "emergency": "Distress and safety frequencies. Monitor; transmit only in a real emergency (or with the right "
                 "licence). Anyone may use any frequency to call for help in genuine distress.",
    "marine": "Canadian VHF channels (Canada uses some US 'A' simplex channels and 'B' coast channels). "
              "Transmitting needs a Restricted Operator Certificate – Maritime (ROC-M) and a DSC radio with MMSI.",
    "air": "Voice is AM. Transmitting needs an aeronautical radio operator certificate. Canada: 126.7 en-route, "
           "123.2 uncontrolled-aerodrome default (check the CFS for the local frequency).",
    "ham": "Canadian amateur bands. Your Basic+ (or Basic with Honours for HF) lets you transmit here. "
           "TX sets the frequency on the SDR page.",
    "personal": "Licence-free in Canada: CB (40 ch, 27 MHz, 4 W AM / 12 W PEP SSB) and FRS/GMRS (22 ch, 2 W, "
                "approved radios only). MURS is US-only.",
    "weather": "Canada shut down Weatheradio in March 2026: only US NOAA stations are left on those channels, heard "
               "near the border. Coast guard marine weather continues on VHF 21B / 83B; the Weather page can write it down for you. CHU (Ottawa) and WWV "
               "broadcast exact time on HF, handy to check propagation.",
    "data": "Digital signals the dashboard can decode: AIS ships, ADS-B aircraft, APRS, sensors. Others need extra "
            "software (ACARS, NAVTEX, weather fax).",
    "military": "Listening only. Military aviation voice is AM on UHF 225–400 MHz. Most Canadian police, fire and EMS "
                "radio is encrypted digital (P25/TETRA), so it isn't listed.",
    "space": "ISS, amateur satellites, weather satellites and navigation. Satellites move: pass times matter.",
    "broadcast": "Broadcast bands and notable shortwave. FM uses wide FM (WFM).",
    "devices": "Unlicensed device bands: weather stations, tire sensors, LoRa/Meshtastic, remote controls.",
}

F = []


def add(cats, ch, mhz, mode, bw, notes, action="auto"):
    if action == "auto":
        m = mode.split()[0].lower()
        action = {"nfm": "fm", "fm": "fm", "am": "am", "wfm": "wbfm", "usb": "usb", "lsb": "lsb",
                  "cw": "usb"}.get(m)
    F.append((cats, ch, mhz, mode, bw, notes, action))


def dial(mhz, mode):
    """Where to tune a sideband receiver for this entry: fax and CW are listed by the signal itself, which must
    come out as an audible tone (1.9 kHz for fax, 0.7 kHz for CW)."""
    return round(mhz - (0.0019 if "FAX" in mode else 0.0007 if mode == "CW" else 0), 6)


# ---------------------------------------------------------------- MARINE VHF (Canada)
M = "marine"
for ch, f, note, extra in [
        ("06", 156.300, "Ship-to-ship safety; SAR on-scene", ""),
        ("08", 156.400, "Ship-to-ship (commercial)", ""),
        ("09", 156.450, "Ship-ship / ship-shore; boater calling alternative", ""),
        ("10", 156.500, "Ship-ship, SAR & pollution response", ""),
        ("11", 156.550, "Vessel Traffic Services (VTS)", ""),
        ("12", 156.600, "VTS / port operations", ""),
        ("13", 156.650, "Bridge-to-bridge navigation safety (1 W)", ""),
        ("14", 156.700, "VTS / port operations", ""),
        ("16", 156.800, "DISTRESS, safety and calling — always monitor", " emergency"),
        ("17", 156.850, "Ship-ship / provincial agencies", ""),
        ("19A", 156.950, "Canadian Coast Guard (some areas)", ""),
        ("21B", 161.650, "MCTS Continuous Marine Broadcast — weather (receive only)", " weather"),
        ("22A", 157.100, "Coast Guard liaison", ""),
        ("23B", 161.750, "MCTS Continuous Marine Broadcast — weather, in some other regions (receive only)", " weather"),
        ("24", 161.800, "Public correspondence (coast duplex)", ""),
        ("25B", 161.850, "MCTS Continuous Marine Broadcast — weather, in some other regions (receive only)", " weather"),
        ("26", 161.900, "Public correspondence / MCTS (coast duplex)", ""),
        ("27", 161.950, "Public correspondence (coast duplex)", ""),
        ("28", 162.000, "Public correspondence (coast duplex)", ""),
        ("28B", 162.000, "MCTS Continuous Marine Broadcast — weather, in some other regions (receive only)", " weather"),
        ("67", 156.375, "Ship-ship (commercial / SAR)", ""),
        ("68", 156.425, "Recreational boats — ship-ship & marinas", ""),
        ("69", 156.475, "Recreational boats", ""),
        ("71", 156.575, "Recreational boats / marinas", ""),
        ("72", 156.625, "Ship-ship", ""),
        ("73", 156.675, "Ship-ship / fishing", ""),
        ("74", 156.725, "Ship-ship / fishing", ""),
        ("78A", 156.925, "Recreational / fishing", ""),
        ("83B", 161.775, "MCTS Continuous Marine Broadcast — weather (receive only)", " weather"),
        ("88A", 157.425, "Ship-ship (commercial fishing)", "")]:
    add(M + extra, "Ch " + ch, f, "NFM", "25 kHz", note)
add("marine emergency data", "Ch 70 DSC", 156.525, "DSC 1200 bd", "25 kHz",
    "Digital Selective Calling — distress alerts, no voice", None)
add("marine data emergency", "AIS 1 (87B)", 161.975, "GMSK 9600", "25 kHz",
    "Ship positions; also AIS-SART / MOB beacons → Map", "job:ships")
add("marine data", "AIS 2 (88B)", 162.025, "GMSK 9600", "25 kHz", "Ship positions → Map", "job:ships")
# marine HF / MF
add("marine emergency", "MF distress", 2.182, "USB", "2.8 kHz", "MF distress & calling (voice)")
add("marine emergency data", "MF DSC", 2.1875, "DSC", "0.5 kHz", "MF DSC distress", None)
for f in (4.125, 6.215, 8.291, 12.290, 16.420):
    add("marine emergency", "HF distress", f, "USB", "2.8 kHz", "HF distress & safety voice (GMDSS)")
add("marine", "HF ship-ship 4A", 4.146, "USB", "2.8 kHz", "HF ship-ship")
add("marine", "HF ship-ship 4B", 4.149, "USB", "2.8 kHz", "HF ship-ship")
add("marine", "HF ship-ship 8A", 8.294, "USB", "2.8 kHz", "HF ship-ship")
add("marine data", "NAVTEX (English)", 0.518, "SITOR-B", "0.5 kHz",
    "Navigation & weather warnings in English (needs an LF-capable receiver)", None)
add("marine data", "NAVTEX HF", 4.2095, "SITOR-B (USB)", "0.5 kHz",
    "NAVTEX on shortwave. Weather, Coast radio reads it", "usb")
add("marine data", "NAVTEX (French)", 0.490, "SITOR-B", "0.5 kHz", "National-language NAVTEX (French in Canada)", None)
for f in (4.271, 6.4964, 10.536, 13.510):
    add("marine weather data", "CFH Halifax fax", f, "HF-FAX (USB)", "3 kHz",
        "Canadian Forces weather charts. Not in the list of March 2025 any more: perhaps ended. Tuned 1.9 kHz lower, as fax needs", "usb")
for f in (4.235, 6.3405, 9.110, 12.750):
    add("marine weather data", "NMF Boston fax", f, "HF-FAX (USB)", "3 kHz", "US NWS marine weather-fax charts", "usb")

# ---------------------------------------------------------------- AIR
A = "air"
add("air emergency", "Guard", 121.500, "AM", "25 kHz", "Aviation emergency — ELT tones, distress")
add("air emergency", "SAR on-scene", 123.100, "AM", "25 kHz", "Search & rescue on-scene coordination")
add(A, "Canada en-route", 126.700, "AM", "25 kHz", "VFR position reports in uncontrolled airspace (Canada)")
add(A, "Canada ATF default", 123.200, "AM", "25 kHz", "Uncontrolled aerodromes with no assigned frequency")
add(A, "Air-to-air", 122.750, "AM", "25 kHz", "Air-to-air, private fixed-wing (Canada)")
add(A, "Air-to-air oceanic", 123.450, "AM", "25 kHz", "Air-to-air over oceans/remote (NAT)")
add(A, "Unicom (US)", 122.800, "AM", "25 kHz", "Common US uncontrolled-airport frequency")
add(A, "Air band", 118.000, "AM", "8.33/25 kHz", "Civil VHF aviation voice 118–137 MHz (tower, centre, ATIS)")
add("air data", "ACARS", 131.550, "ACARS 2400 bd", "25 kHz", "Aircraft text datalink (primary worldwide)", "job:acars")
add("air data", "ACARS", 130.025, "ACARS", "25 kHz", "Aircraft datalink (North America)", "job:acars")
add("air data", "ACARS", 130.450, "ACARS", "25 kHz", "Aircraft datalink (North America)", "job:acars")
add("air data", "ACARS", 131.125, "ACARS", "25 kHz", "Aircraft datalink (North America)", "job:acars")
add("air data", "VDL Mode 2", 136.975, "VDL2 D8PSK", "25 kHz", "Aircraft datalink (common signalling channel)",
    "job:vdl2")
add("air data", "ADS-B 1090", 1090.0, "PPM 1 Mbit", "2 MHz", "Aircraft positions → Map", "job:aircraft")
add("air data", "UAT 978", 978.0, "CPFSK", "1.3 MHz", "US-only general-aviation ADS-B", None)
add("air data", "SSR interrogation", 1030.0, "Pulse", "2 MHz", "Ground radar interrogations (reference)", None)
add("air emergency space", "406 MHz beacons", 406.028, "BPSK 400 bd", "3 kHz",
    "COSPAS-SARSAT ELT / EPIRB / PLB distress beacons", None)
for fam, fs in (("NAT-A", (3.016, 5.598, 8.906, 13.306)), ("NAT-B", (2.899, 5.616, 8.864, 13.291)),
                ("NAT-C", (2.872, 5.649, 8.879, 11.336))):
    for f in fs:
        add(A, f"Gander/Shanwick {fam}", f, "USB", "2.8 kHz", "North Atlantic oceanic HF position reports")
for f in (3.485, 6.604, 10.051, 13.270):              # Gander, which took turns with it, ended on 12 June 2025
    add("air weather", "New York VOLMET", f, "USB", "2.8 kHz", "Aviation weather")

# ---------------------------------------------------------------- MILITARY & GOVERNMENT
G = "military"
add(G + " emergency air", "Military Guard", 243.000, "AM", "25 kHz", "UHF military aviation emergency")
add(G + " emergency air", "NATO SAR", 282.800, "AM", "25 kHz", "Joint search & rescue on-scene (UHF)")
add(G + " air", "Mil air band", 225.000, "AM", "25 kHz", "Military aviation voice 225–400 MHz")
add(G + " emergency", "SAR HF", 5.717, "USB", "2.8 kHz", "SAR aircraft / rescue centres (Canada & US)")
add(G, "USCG air-ground", 5.696, "USB", "2.8 kHz", "US Coast Guard aircraft")
for f in (6.754, 15.034):
    add(G + " weather air", "Trenton VOLMET", f, "USB", "2.8 kHz", "Canadian Forces aviation weather broadcast")
for f in (4.724, 6.739, 8.992, 11.175, 13.200, 15.016):
    add(G, "HFGCS", f, "USB", "2.8 kHz", "USAF HF Global Comms — EAM broadcasts (8992 / 11175 busiest)")

# ---------------------------------------------------------------- WEATHER & TIME
W = "weather"
for i, f in enumerate((162.550, 162.400, 162.475, 162.425, 162.450, 162.500, 162.525), 1):
    add(W, f"NOAA WX{i}", f, "NFM", "25 kHz",
        "US weather radio, near the border only (Canada's Weatheradio shut down in March 2026)")
for f in (3.330, 7.850, 14.670):
    add(W, "CHU Ottawa", f, "AM / USB", "3 kHz", "NRC Canadian time signal — voice time each minute", "usb")
for f in (2.5, 5.0, 10.0, 15.0, 20.0, 25.0):
    add(W, "WWV", f, "AM", "6 kHz", "NIST time signal, Fort Collins (also propagation check)")
add(W, "WWVH", 15.0, "AM", "6 kHz", "NIST time signal, Hawaii (shares WWV frequencies)", None)

# ---------------------------------------------------------------- PERSONAL RADIO: CB / FRS / GMRS / MURS
CB = [26.965, 26.975, 26.985, 27.005, 27.015, 27.025, 27.035, 27.055, 27.065, 27.075, 27.085, 27.105, 27.115,
      27.125, 27.135, 27.155, 27.165, 27.175, 27.185, 27.205, 27.215, 27.225, 27.255, 27.235, 27.245, 27.265,
      27.275, 27.285, 27.295, 27.305, 27.315, 27.325, 27.335, 27.345, 27.355, 27.365, 27.375, 27.385, 27.395,
      27.405]
CB_NOTES = {9: ("Emergency & traveller assistance", " emergency"), 19: ("Highway / truckers' channel", ""),
            17: ("Highway (some regions, e.g. parts of Canada north-south roads)", ""),
            36: ("SSB (USB) — long-distance", ""), 37: ("SSB", ""), 38: ("SSB (LSB) calling", ""),
            39: ("SSB", ""), 40: ("SSB", "")}
for n, f in enumerate(CB, 1):
    note, extra = CB_NOTES.get(n, ("General use", ""))
    mode = "LSB" if n == 38 else "USB" if n >= 36 else "AM"
    add("personal" + extra, f"CB {n}", f, mode, "8 kHz" if mode == "AM" else "2.8 kHz", note)
FRS = ([462.5625 + 0.025 * i for i in range(7)] + [467.5625 + 0.025 * i for i in range(7)] +
       [462.550 + 0.025 * i for i in range(8)])
for n, f in enumerate(FRS, 1):
    note, extra = "Licence-free (Canada); ", ""
    if 8 <= n <= 14:
        note += "low-power channels (0.5 W)"
    else:
        note += "2 W"
    if n == 20:
        note += " — informal emergency / travellers' channel"
        extra = " emergency"
    if n == 1:
        note += " — common family/group channel"
    add("personal" + extra, f"FRS/GMRS {n}", round(f, 4), "NFM", "12.5 kHz", note)
for n, f in enumerate((151.820, 151.880, 151.940, 154.570, 154.600), 1):
    add("personal", f"MURS {n}", f, "NFM", "11.25/20 kHz", "US-only licence-free — NOT legal in Canada")
add("personal", "PMR446 1", 446.00625, "NFM", "12.5 kHz", "European licence-free (not legal in Canada)")

# ---------------------------------------------------------------- HAM (Canada)
H = "ham"
for f, b in ((1.840, "160 m"), (3.573, "80 m"), (5.357, "60 m"), (7.074, "40 m"), (10.136, "30 m"),
             (14.074, "20 m"), (18.100, "17 m"), (21.074, "15 m"), (24.915, "12 m"), (28.074, "10 m"),
             (50.313, "6 m"), (144.174, "2 m")):
    add(H + " data", f"FT8 {b}", f, "USB (FT8)", "3 kHz",
        "Weak-signal digital — WSJT-X with the rig, or the SDR via Audio to → Decoder apps")
for f, b in ((3.578, "80 m"), (7.078, "40 m"), (14.078, "20 m"), (21.078, "15 m"), (28.078, "10 m")):
    add(H + " data", f"JS8 {b}", f, "USB (JS8)", "3 kHz", "JS8Call keyboard chat & relay")
for f, b in ((7.0386, "40 m"), (10.1387, "30 m"), (14.0956, "20 m")):
    add(H + " data", f"WSPR {b}", f, "USB (WSPR)", "200 Hz", "Propagation beacons")
add(H + " emergency", "Maritime Mobile Net", 14.300, "USB", "2.8 kHz",
    "IARU emergency centre of activity; maritime mobile & emergency traffic")
add(H + " emergency", "IARU emergency 17 m", 18.160, "USB", "2.8 kHz", "Emergency centre of activity")
add(H + " emergency", "IARU emergency 15 m", 21.360, "USB", "2.8 kHz", "Emergency centre of activity")
add(H, "SSTV 20 m", 14.230, "USB (SSTV)", "3 kHz", "Slow-scan TV pictures")
for f in (14.100, 18.110, 21.150, 24.930, 28.200):
    add(H, "NCDXF beacons", f, "CW", "0.5 kHz", "Worldwide beacons — instant propagation check")
for f, b in ((3.560, "80 m"), (7.030, "40 m"), (14.060, "20 m")):
    add(H, f"QRP CW {b}", f, "CW", "0.5 kHz", "Low-power CW calling")
add(H, "6 m SSB calling", 50.125, "USB", "2.8 kHz", "Sporadic-E openings")
add(H, "6 m FM simplex", 52.525, "NFM", "16 kHz", "FM calling")
add(H, "2 m SSB calling", 144.200, "USB", "2.8 kHz", "Weak-signal VHF")
add(H + " data", "APRS North America", 144.390, "AFSK 1200 (FM)", "16 kHz",
    "Positions, weather, messages → Map APRS layer", "job:aprs")
add(H + " emergency", "2 m FM calling", 146.520, "NFM", "16 kHz", "National simplex calling — monitor while travelling")
add(H, "2 m simplex", 146.550, "NFM", "16 kHz", "Simplex chat")
add(H, "2 m simplex", 147.420, "NFM", "16 kHz", "Simplex chat")
add(H, "1.25 m calling", 223.500, "NFM", "16 kHz", "220 MHz FM calling")
add(H, "70 cm SSB calling", 432.100, "USB", "2.8 kHz", "Weak-signal UHF")
add(H, "70 cm FM calling", 446.000, "NFM", "16 kHz", "UHF simplex calling")
add(H, "33 cm FM calling", 927.500, "NFM", "16 kHz", "902 MHz FM simplex")

# ---------------------------------------------------------------- SPACE
S = "space"
add(S + " ham", "ISS voice", 145.800, "NFM", "16 kHz", "ISS crew contacts / SSTV events (downlink, Doppler ±3 kHz)")
add(S + " ham data", "ISS APRS digi", 145.825, "AFSK 1200 (FM)", "16 kHz", "ISS packet digipeater", "fm")
add(S + " ham", "ISS repeater down", 437.800, "NFM", "16 kHz", "Cross-band repeater downlink (uplink 145.990, PL 67)")
add(S + " ham", "SO-50 down", 436.795, "NFM", "16 kHz", "FM satellite downlink (uplink 145.850, PL 67)")
add(S + " weather data", "METEOR-M LRPT", 137.900, "LRPT QPSK", "120 kHz",
    "Russian weather-satellite images (also 137.100). NOAA APT satellites retired in 2025.", None)
add(S + " weather data", "METEOR-M LRPT", 137.100, "LRPT QPSK", "120 kHz", "Weather-satellite images", None)
add(S + " weather data", "GOES HRIT", 1694.100, "BPSK", "1.2 MHz", "GOES-East/West full-disk images (needs a dish)",
    None)
add(S, "GPS L1", 1575.420, "CDMA", "2 MHz", "GPS — reference only (never transmit)", None)
add(S, "Iridium", 1621.000, "TDMA", "10 MHz", "Satellite phones/messengers 1616–1626.5 MHz", None)
add(S + " data weather", "Radiosondes", 403.000, "GFSK 4800", "10 kHz",
    "Weather balloons (Vaisala RS41) launched twice daily, 400–406 MHz — find the exact frequency on the "
    "waterfall; decoded balloons show on the map", "dec:sonde")

# ---------------------------------------------------------------- BROADCAST
B = "broadcast"
add(B, "AM broadcast", 0.540, "AM", "10 kHz", "530–1700 kHz (CBC, CHU-AM etc.; HackRF is weak below 1 MHz)", None)
add(B, "FM broadcast", 98.100, "WFM", "200 kHz", "88–108 MHz — local stations; play also shows station name (RDS)",
    "dec:rds")
for f, b in ((5.900, "49 m"), (7.300, "41 m"), (9.500, "31 m"), (11.700, "25 m"), (15.200, "19 m")):
    add(B, f"Shortwave {b} band", f, "AM", "10 kHz", "International shortwave broadcast band")

# ---------------------------------------------------------------- ISM & DEVICES
D = "devices"
add(D + " data", "TPMS / remotes", 315.000, "OOK/FSK", "~200 kHz", "Tire-pressure sensors, garage & car remotes (NA)",
    "job:sensors")
add(D + " data", "ISM 433.92", 433.920, "OOK/FSK", "~200 kHz", "Weather stations, thermometers, doorbells → Sensors",
    "job:sensors")
add(D + " data", "Meshtastic (US/CA)", 906.875, "LoRa", "250 kHz", "Default LongFast slot — off-grid text mesh", None)
add(D + " data", "ISM 902–928", 915.000, "various", "26 MHz", "LoRaWAN, smart meters, Z-Wave (908.4) etc.", None)
add(D, "Wi-Fi / Bluetooth", 2440.0, "OFDM/GFSK", "83 MHz", "2.4 GHz ISM (reference)", None)


def fmt(mhz):
    if mhz < 26:           # CB and up are always spoken of in MHz
        k = mhz * 1000
        return f"{k:.1f} kHz" if abs(k - round(k)) > 1e-6 else f"{k:.0f} kHz"
    s = f"{mhz:.4f}".rstrip("0")
    if len(s.split(".")[1]) < 3:
        s = f"{mhz:.3f}"
    return f"{s} MHz"


def fav_entries(favs):
    return [("fav " + f.get("cats", ""), f["name"], f["mhz"], f.get("mode_txt") or f["mode"].upper(),
             f.get("bw", ""), f.get("notes", ""), f["mode"]) for f in favs]


def entries(cat="all", query="", favs=()):
    q = query.lower().strip()
    out = []
    pool = F if cat != "fav" else []
    if cat in ("all", "fav"):
        pool = list(pool) + [e for e in fav_entries(favs) if e[6] and not any(
            x[1] == e[1] and abs(x[2] - e[2]) < 1e-6 for x in F)]
        if cat == "fav":
            pool += [e for e in F if any(abs(e[2] - f["mhz"]) < 1e-6 and e[1] == f["name"] for f in favs)]
    for e in sorted(pool, key=lambda e: e[2]):
        cats, ch, mhz, mode, bw, notes, action = e
        if cat not in ("all", "fav") and cat not in cats.split():
            continue
        if q and q not in f"{ch} {fmt(mhz)} {mhz} {mode} {notes} {cats}".lower():
            continue
        out.append(e)
    return out
