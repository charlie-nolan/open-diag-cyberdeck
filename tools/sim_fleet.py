#!/usr/bin/env python3
"""
Seeded fleet simulation: sample cars from every make DB in kb/ and run them through the app's own code paths,
without a car or a cable. Read-only: opens the DBs read-only and never talks to a port or an ECU.

    venv/bin/python tools/sim_fleet.py [--seed 20261201] [--per-make 6] [--makes honda,toyota] [--out DIR]

Per car (picked from the make DB's own vehicle table, so nothing is tied to one car):
  vin        a synthetic VIN (real WMI for the make from NHTSA vPIC when the local vPIC is there, else the app's
             built-in list; valid check digit and year code) -> vehicle_id.decode_vin offline -> same make DB, same year
  resolve    kb_retriever.Retriever(db, model, year, engine) finds the car's vehicle rows
  codes      3 codes from the car's own diagnostic pages, 2 from its baked cards, 2 structured SAE codes:
             Retriever.dtc() text, a description (dtc table or the page's own line), SAE J2012 structure check
             (cylinder / bank / sensor numbers), Retriever.card() finds the baked card, context_for() returns pages
  specs      Retriever.specs() for a few common jobs
  telemetry  a seeded scenario (healthy warm idle, cold start, lean, overheat, no charge, weak vacuum, dead O2,
             open sensor, contradictory readings): physical truth -> J1979 bytes (encoded here from the standard,
             not from the app's tables) -> obd_all.decode -> the live line read_all builds -> live_data.parse /
             explain, telemetry_ref.normalize / judge (the make DB's cited zones), sanity_check.check_live
  obdb       obd_all.obdb_signals for the car: every format decodes at its extremes without an error (skipped
             when this checkout has no OBDb reader)
  case       sanity_check.check on the whole simulated case; common_issues.gather
Per make once: vPIC model names vs the DB's model names (what the VIN fills in vs what Intake can select),
baked cards no car row can reach, torque rows whose N·m and ft-lb disagree.
Subaru once: the SSM logger's conversions vs FreeSSM's table for the same addresses.

Output: <out>/report.md (per-make table + problems), problems.tsv, cars.jsonl. Everything stays under logs/ (private:
VINs are synthetic, but the problem lines quote manual text).
"""
import argparse
import collections
import datetime
import glob
import json
import os
import random
import re
import shutil
import sqlite3
import subprocess
import sys
import time
import traceback

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KB = os.path.join(ROOT, "kb")
sys.path[:0] = [os.path.join(ROOT, "app"), KB]

import vehicle_id as V          # noqa: E402
import obd_all                  # noqa: E402
import live_data                # noqa: E402
import telemetry_ref as T       # noqa: E402
import sanity_check             # noqa: E402
import common_issues            # noqa: E402
try:
    import obdb_signals         # noqa: E402
except ImportError:
    obdb_signals = None
from kb_retriever import Retriever   # noqa: E402

VIN_CHARS = "ABCDEFGHJKLMNPRSTUVWXYZ0123456789"
VIN_LETTERS = "ABCDEFGHJKLMNPRSTUVWXYZ"


class Log:
    def __init__(self):
        self.rows = []

    def add(self, make, car, area, level, msg):
        self.rows.append((make, car, area, level, msg))


NOT_A_MAKE_DB = {"general", "vin", "romid", "nhtsa_all", "stackexchange_qa", "charm_reads", "yards", "cards"}
MAKE_DISPLAY = {"bmw": "BMW", "gmc": "GMC", "srt": "SRT", "ud": "UD", "mercedes_benz": "Mercedes-Benz",
                "land_rover": "Land Rover", "mitsubishi_fuso": "Mitsubishi Fuso", "mini": "Mini"}


def available_makes(kb_dir):
    """The makes that have a knowledge DB in kb_dir, Subaru first, the rest alphabetical."""
    out = set()
    for f in glob.glob(os.path.join(kb_dir, "*.db")):
        n = os.path.basename(f)[:-3]
        if n in NOT_A_MAKE_DB or "." in n or n.startswith(("bake_work", "cards", "_")):
            continue
        out.add(MAKE_DISPLAY.get(n, n.replace("_", " ").title()))
    return sorted(out, key=lambda m: (m != "Subaru", m))


def check_digit(vin16):
    """The 9th character for a VIN whose 9th position is a placeholder (49 CFR 565.15)."""
    trans = {**{str(d): d for d in range(10)}, **dict(zip("ABCDEFGH", range(1, 9))),
             **dict(zip("JKLMN", range(1, 6))), "P": 7, "R": 9, **dict(zip("STUVWXYZ", range(2, 10)))}
    w = [8, 7, 6, 5, 4, 3, 2, 10, 0, 9, 8, 7, 6, 5, 4, 3, 2]
    s = sum(trans[c] * k for c, k in zip(vin16, w))
    return "X" if s % 11 == 10 else str(s % 11)


def make_vin(rng, wmi, year, pos7_letter=None):
    """Synthetic 17-char VIN: real WMI, random VDS, year code, valid check digit. Position 7 follows the
    2010+ rule (letter from 2010) unless pos7_letter says otherwise."""
    codes = "ABCDEFGHJKLMNPRSTVWXY123456789"
    yc = codes[(year - 1980) % 30]
    letter = (year >= 2010) if pos7_letter is None else pos7_letter
    vds = [rng.choice(VIN_CHARS) for _ in range(3)]
    p7 = rng.choice(VIN_LETTERS) if letter else rng.choice("0123456789")
    p8 = rng.choice(VIN_CHARS)
    tail = [rng.choice(VIN_CHARS)] + [rng.choice("0123456789") for _ in range(6)]
    v = list(wmi + "".join(vds) + p7 + p8 + "0" + yc + "".join(tail))
    v[8] = check_digit(v)
    return "".join(v)


def vpic(sql):
    if not shutil.which("psql"):
        return None
    try:
        out = subprocess.run(["psql", "-d", "vpic", "-XAt", "-F", "\t", "-c", sql], capture_output=True, text=True,
                             timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    if out.returncode:
        return None
    return [line.split("\t") for line in out.stdout.splitlines() if line]


def vpic_make_names(label):
    """NHTSA's spellings of the make (vPIC make table)."""
    n = label.upper().replace("-", " ")
    return {label.upper(), n, n.replace(" ", "-")}


def wmis_for(label):
    """[(wmi, source)] real WMIs of light vehicles for this make: vPIC (passenger car, truck, MPV, US/JP/KR/EU
    assembly prefixes), else the app's built-in table."""
    names = "','".join(x.replace("'", "") for x in vpic_make_names(label))
    rows = vpic("SELECT DISTINCT w.wmi FROM vpic.wmi w JOIN vpic.wmi_make wm ON wm.wmiid=w.id JOIN vpic.make k "
                f"ON k.id=wm.makeid WHERE upper(k.name) IN ('{names}') AND w.vehicletypeid IN (2,3,7) "
                "AND length(w.wmi)=3 ORDER BY 1") or []
    out = [(r[0], "vpic") for r in rows if r[0][0] in "12345JKSWYZV"]
    if not out:
        out = [(w, "builtin") for w, m in V.WMI.items() if m.lower() == label.lower()]
    return out


def vpic_models(label):
    names = "','".join(x.replace("'", "") for x in vpic_make_names(label))
    rows = vpic("SELECT DISTINCT m.name FROM vpic.make_model mm JOIN vpic.make k ON k.id=mm.makeid JOIN vpic.model m "
                f"ON m.id=mm.modelid WHERE upper(k.name) IN ('{names}')")
    return None if rows is None else {r[0] for r in rows}


def norm_model(s):
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def sae_expect(code):
    """What SAE J2012 fixes about a generic powertrain code's wording, by its number alone: (kind, number) pairs
    such as ('cyl', 4), ('bank', 2), ('sensor', 1), ('lean', None). [] when the code isn't one of these families."""
    c = code.upper()
    if not re.fullmatch(r"P0[0-9A-F]{3}", c) or not c[2:].isdigit():
        return []
    n = int(c[2:])
    if 301 <= n <= 312:
        return [("cyl", n - 300)]
    if 201 <= n <= 212:
        return [("cyl", n - 200)]
    if n in (171, 172):
        return [("bank", 1), ("lean" if n == 171 else "rich", None)]
    if n in (174, 175):
        return [("bank", 2), ("lean" if n == 174 else "rich", None)]
    if n in (420, 421):
        return [("bank", 1)]
    if n in (430, 431):
        return [("bank", 2)]
    if 130 <= n <= 141:
        return [("bank", 1), ("sensor", 1 if n <= 135 else 2)]
    if 150 <= n <= 161:
        return [("bank", 2), ("sensor", 1 if n <= 155 else 2)]
    return []


SAE_CODES = ["P0171", "P0172", "P0174", "P0175", "P0420", "P0430", "P0131", "P0133", "P0136", "P0141", "P0151",
             "P0153", "P0300", "P0301", "P0302", "P0303", "P0304", "P0305", "P0306", "P0201", "P0202", "P0204"]


def sae_conflict(code, desc):
    """The first number/word in the description that contradicts the code's SAE structure, or ''."""
    d = (desc or "").lower()
    for kind, num in sae_expect(code):
        if kind == "cyl":
            got = re.findall(r"(?:cylinder|cyl\.?|#)\s*(?:no\.?\s*)?(\d{1,2})\b", d)
            if got and all(int(g) != num for g in got):
                return f"says cylinder {','.join(got)}, SAE number means cylinder {num}"
        elif kind == "bank":
            got = re.findall(r"bank\s*(\d)", d)
            if got and all(int(g) != num for g in got):
                return f"says bank {','.join(got)}, SAE number means bank {num}"
        elif kind == "sensor":
            got = re.findall(r"sensor\s*(\d)\b", d)
            if got and all(int(g) != num for g in got):
                return f"says sensor {','.join(got)}, SAE number means sensor {num}"
        elif kind in ("lean", "rich"):
            other = "rich" if kind == "lean" else "lean"
            if other in d and kind not in d:
                return f"says {other}, SAE number means {kind}"
    return ""


def page_desc(code, text):
    """The description the car's own diagnostic page gives for the code: the rest of the first line that names it
    ('DTC P0171 SYSTEM TOO LEAN (BANK 1)', '... (DTC) P0171: The fuel system is too lean.'), or the next line when
    the code ends its line ('DTC B1077:' then 'Wiper Auto-Stop ...'). Page paths and headers are skipped; OCR'd 'O'
    for '0' is allowed in the code."""
    pat = re.escape(code).replace("0", "[0O]")
    lines = [x.strip() for x in (text or "").splitlines()]
    for i, line in enumerate(lines):
        if line.startswith("[") or ">" in line:
            continue
        m = re.search(rf"\b{pat}\b(.*)", line, re.I)
        if not m:
            continue
        rest = m.group(1).strip(" .:-–")
        if not rest and i + 1 < len(lines):
            rest = lines[i + 1].strip(" .:-–")
        if len(re.findall(r"[A-Za-z]{3,}", rest)) >= 2 and not re.match(r"(?i)(and|or)\b", rest):
            return rest[:140]
    return ""


def _b1(x):
    return bytes([max(0, min(255, int(round(x))))])


def _b2(x):
    x = max(0, min(65535, int(round(x))))
    return bytes([x >> 8, x & 255])


ENC = {
    0x04: lambda v: _b1(v * 255 / 100), 0x05: lambda v: _b1(v + 40), 0x06: lambda v: _b1(v * 128 / 100 + 128),
    0x07: lambda v: _b1(v * 128 / 100 + 128), 0x0B: lambda v: _b1(v), 0x0C: lambda v: _b2(v * 4),
    0x0D: lambda v: _b1(v), 0x0E: lambda v: _b1((v + 64) * 2), 0x0F: lambda v: _b1(v + 40),
    0x10: lambda v: _b2(v * 100), 0x11: lambda v: _b1(v * 255 / 100), 0x33: lambda v: _b1(v),
    0x42: lambda v: _b2(v * 1000), 0x2F: lambda v: _b1(v * 255 / 100), 0x46: lambda v: _b1(v + 40),
    0x0A: lambda v: _b1(v / 3), 0x1F: lambda v: _b2(v), 0x44: lambda v: _b2(v * 32768),
    0x3C: lambda v: _b2((v + 40) * 10), 0x5C: lambda v: _b1(v + 40),
}
RES = {0x04: 0.4, 0x06: 0.8, 0x07: 0.8, 0x0E: 0.5, 0x10: 0.01, 0x11: 0.4, 0x2F: 0.4, 0x42: 0.001, 0x44: 0.0001,
       0x3C: 0.1, 0x0C: 0.25}
KEY = {0x04: "load", 0x05: "ect", 0x06: "stft", 0x07: "ltft", 0x0B: "map", 0x0C: "rpm", 0x0D: "speed",
       0x0E: "timing", 0x0F: "iat", 0x10: "maf", 0x11: "tps", 0x33: "baro", 0x42: "ecu_volts", 0x14: "o2"}


def u(rng, a, b, nd=1):
    return round(rng.uniform(a, b), nd)


def warm_idle(rng):
    return {0x0C: u(rng, 650, 800, 0), 0x05: u(rng, 86, 98, 0), 0x06: u(rng, -3, 3), 0x07: u(rng, -4, 4),
            0x0B: u(rng, 28, 36, 0), 0x11: u(rng, 0, 2), 0x04: u(rng, 18, 30), 0x10: u(rng, 2.0, 4.5, 2),
            0x0F: u(rng, 20, 40, 0), 0x0D: 0, 0x0E: u(rng, 6, 16), 0x33: u(rng, 97, 101, 0),
            0x42: u(rng, 13.8, 14.5, 2), 0x14: u(rng, 0.15, 0.85, 2), 0x2F: u(rng, 20, 90)}


def scenario(rng, name):
    """(truth {pid: value}, expect) for one scenario. expect: words live_data.explain must say ('say'), must not
    say ('not'), whether sanity_check must flag live data ('flag'), and the reading the fault is in ('key')."""
    t = warm_idle(rng)
    healthy_not = ["outside the usual", "near the limit", "overheating", "not charging", "overcharging",
                   "weak vacuum", "stuck near 0", "low for an idle", "high for a warm idle"]
    if name == "healthy":
        return t, {"not": healthy_not, "flag": False}
    if name == "cold_start":
        t.update({0x05: u(rng, 5, 30, 0), 0x0C: u(rng, 1050, 1500, 0), 0x06: 0.0})
        return t, {"say": ["cold", "open loop"], "not": ["overheating"], "flag": False, "key": "ect"}
    if name == "lean":
        t.update({0x07: u(rng, 16, 25), 0x06: u(rng, 5, 10)})
        return t, {"say": ["adding fuel"], "not": ["overheating"], "flag": False, "key": "ltft"}
    if name == "overheat":
        t.update({0x05: u(rng, 117, 125, 0)})
        return t, {"say": ["overheating"], "flag": False, "key": "ect"}
    if name == "no_charge":
        t.update({0x42: u(rng, 12.1, 12.8, 2)})
        return t, {"say": ["not charging"], "flag": False, "key": "ecu_volts"}
    if name == "weak_vacuum":
        t.update({0x0B: u(rng, 48, 55, 0)})
        return t, {"say": ["weak vacuum"], "flag": False, "key": "map"}
    if name == "dead_o2":
        t.update({0x14: 0.02})
        return t, {"say": ["stuck near 0"], "flag": False, "key": "o2"}
    if name == "open_sensor":
        t.update({0x05: 215})
        return t, {"flag": True, "key": "ect"}
    if name == "contradiction":
        t.update({0x0C: 0, 0x10: u(rng, 3, 6, 2)})
        return t, {"flag": True, "key": "rpm"}
    raise ValueError(name)


SCENARIOS = ["healthy", "healthy", "cold_start", "lean", "overheat", "no_charge", "weak_vacuum", "dead_o2",
             "open_sensor", "contradiction"]


def build_line(truth):
    """Encode -> obd_all.decode -> the line read_all writes (key values first, Volts after them).
    Returns (line, decode_errors)."""
    errs, vals = [], {}
    for pid, v in truth.items():
        if pid == 0x14:
            data = bytes([max(0, min(255, round(v * 200))), 0x80])
        else:
            data = ENC[pid](v)
        got = obd_all.decode(pid, data, obd_all.O2_2BANK, False)
        if not got or isinstance(got[0][1], str):
            errs.append(f"PID {pid:02X}: no value decoded from {data.hex()}")
            continue
        label, val, unit = got[0]
        tol = RES.get(pid, 1.0) if pid != 0x14 else 0.005
        if abs(val - v) > tol + 1e-9:
            errs.append(f"PID {pid:02X} {label}: encoded {v}, decoded {val} {unit}")
        vals[pid] = got
    first = [p for p in vals if obd_all._rank(p)[0] == 0]
    out = []
    for p in first:
        out += vals[p]
    volts = vals.pop(0x42, None)
    if volts:
        out.append(("Volts", volts[0][1], "V"))
    out += [x for p in vals if p not in first for x in vals[p]]
    return " | ".join(f"{a} {b} {c}".rstrip() for a, b, c in out), errs


def pick_cars(db, rng, n):
    rows = db.execute("SELECT v.id, v.model, v.year, v.engine, (SELECT count(*) FROM dtc_procedure d WHERE "
                      "d.vehicle_id=v.id) FROM vehicle v").fetchall()
    by = collections.defaultdict(list)
    for vid, model, year, engine, npages in rows:
        by[(model, year)].append((engine, npages))
    keys = sorted(by)
    with_pages = [k for k in keys if any(p for _, p in by[k])]
    rng.shuffle(with_pages)
    rest = [k for k in keys if k not in with_pages]
    rng.shuffle(rest)
    chosen = (with_pages[: max(1, n - 1)] + rest[:1] + with_pages[n - 1:])[:n] if with_pages else rest[:n]
    cars = []
    for model, year in chosen:
        engines = [e for e, _ in by[(model, year)] if e]
        cars.append({"model": model, "year": year, "engine": rng.choice(sorted(set(engines))) if engines else None})
    return cars


def per_make_checks(label, path, db, log, rng):
    vm = vpic_models(label)
    dbm = sorted({r[0] for r in db.execute("SELECT DISTINCT model FROM vehicle")})
    if vm is not None and dbm:
        exact = {x.lower() for x in vm}
        normd = {norm_model(x): x for x in vm}
        mism = [(m, normd[norm_model(m)]) for m in dbm if m.lower() not in exact and norm_model(m) in normd]
        if mism:
            ex = ", ".join(f"'{a}' vs vPIC '{b}'" for a, b in mism[:4])
            log.add(label, "", "model-name", "WARN", f"{len(mism)} of {len(dbm)} models are spelled differently "
                    f"from NHTSA's name, so a VIN-decoded model won't select in Intake: {ex}")
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='dtc_card'").fetchone():
        n_cards = db.execute("SELECT count(*) FROM dtc_card").fetchone()[0]
        lost = db.execute("SELECT c.model, count(*) FROM dtc_card c WHERE NOT EXISTS (SELECT 1 FROM vehicle v WHERE "
                          "upper(v.model)=upper(c.model) AND v.year BETWEEN c.year_min AND c.year_max) "
                          "GROUP BY c.model").fetchall()
        if lost:
            log.add(label, "", "cards", "FAIL", f"{sum(n for _, n in lost)} of {n_cards} baked cards match no car "
                    f"in the DB (model/years): " + ", ".join(f"{m} ({n})" for m, n in lost[:5]))
    bad = db.execute("SELECT count(*), sum(1) FROM spec WHERE kind='torque' AND value_si>0 AND value_us>0 AND "
                     "unit_us IN ('ft-lb','in-lb') AND abs(value_si / (value_us * CASE unit_us WHEN 'ft-lb' THEN "
                     "1.3558 ELSE 0.11298 END) - 1) > 0.15").fetchone()[0]
    tot = db.execute("SELECT count(*) FROM spec WHERE kind='torque' AND value_si>0 AND value_us>0").fetchone()[0]
    if bad:
        ex = db.execute("SELECT value_si, unit_si, value_us, unit_us, substr(raw,1,70) FROM spec WHERE kind='torque' "
                        "AND value_si>0 AND value_us>0 AND unit_us IN ('ft-lb','in-lb') AND abs(value_si / (value_us * "
                        "CASE unit_us WHEN 'ft-lb' THEN 1.3558 ELSE 0.11298 END) - 1) > 0.15 LIMIT 1").fetchone()
        log.add(label, "", "specs", "WARN", f"{bad} of {tot} torque rows: N·m and ft-lb/in-lb values disagree "
                f">15% (e.g. {ex[0]} {ex[1]} vs {ex[2]} {ex[3]}: '{ex[4]}')")
    wm = wmis_for(label)
    vdb = os.path.join(KB, "vin.db")
    if wm:
        ok = [w for w, _ in wm if V.kb_path_for(V.decode_vin(make_vin(rng, w, 2005), vdb)["make"], KB)[0] == path]
        if len(ok) < len(wm):
            missing = [w for w, _ in wm if w not in ok]
            log.add(label, "", "vin", "WARN", f"offline VIN decode knows {len(ok)} of {len(wm)} of this make's light-"
                    f"vehicle WMIs ({wm[0][1]}); unknown e.g. {', '.join(missing[:6])}: make must be picked by hand")
    else:
        log.add(label, "", "vin", "WARN", "no WMI known for this make (vPIC or built-in): VIN can't pick this DB")
    return wm


def ssm_check(log):
    """telemetry_logger's SSM conversions vs FreeSSM's measuring-block table for the same address."""
    sys.path.insert(0, os.path.join(ROOT, "app", "ssm"))
    try:
        import telemetry_logger as TL
    except Exception as e:
        log.add("Subaru", "", "ssm", "FAIL", f"telemetry_logger import: {e}")
        return
    blocks = json.load(open(os.path.join(ROOT, "app", "ssm", "freessm_ssm2_tables.json")))["measuring_blocks"]
    by = {}
    for b in blocks:
        a = b.get("addr_high") if b.get("addr_high") is not None else b.get("addr_low")
        by.setdefault(a, b)

    def fs(formula, x):
        v = float(x)
        for op, num in re.findall(r"([*/+-])\s*(\d+(?:\.\d+)?)", formula or ""):
            n = float(num)
            v = v * n if op == "*" else v / n if op == "/" else v + n if op == "+" else v - n
        return v
    checked = 0
    for col, addr, n, conv in TL.PARAMS:
        b = by.get(addr)
        if not b or not b.get("formula"):
            continue
        for raw in (0, 64, 128, 200, 255) if n == 1 else (0x0320, 0x0BB8, 0x1F40):
            data = bytes([raw]) if n == 1 else bytes([raw >> 8, raw & 255])
            mine, theirs = conv(data), fs(b["formula"], raw)
            if abs(mine - theirs) > max(1.0, abs(theirs) * 0.02):
                log.add("Subaru", "", "ssm", "FAIL", f"SSM {col} @0x{addr:02X} raw {raw}: logger {mine}, FreeSSM "
                        f"'{b['title']}' {b['formula']} -> {round(theirs, 3)} {b.get('unit')}")
                break
        checked += 1
    log.add("Subaru", "", "ssm", "INFO", f"{checked} SSM logger conversions compared with FreeSSM")


def run_car(label, path, car, rng, log, scen, wm, summary):
    tag = f"{car['year']} {car['model']}" + (f" {car['engine']}" if car["engine"] else "")
    rec = {"make": label, "car": tag, "scenario": scen}
    vdb = os.path.join(KB, "vin.db")
    if wm and car["year"] >= 1981:
        vin = make_vin(rng, rng.choice(wm)[0], car["year"])
        d = V.decode_vin(vin, vdb)
        p, _ = V.kb_path_for(d["make"], KB)
        rec["vin_ok"] = p == path and d["year"] == car["year"]
        if p != path:
            log.add(label, tag, "vin", "WARN", f"VIN {vin[:3]}… decoded make '{d['make'] or '?'}' (not this DB)")
        elif d["year"] != car["year"]:
            log.add(label, tag, "vin", "FAIL", f"VIN year code '{vin[9]}' (pos 7 '{vin[6]}') decoded {d['year']}, "
                    f"car is {car['year']}")
    r = Retriever(path, model=car["model"], year=car["year"], engine=car["engine"], embed=None)
    if not r.vehicle_ids:
        log.add(label, tag, "resolve", "FAIL", "Retriever found no vehicle rows for this model/year/engine")
        return rec
    ids = ",".join(map(str, r.vehicle_ids))
    own = [x[0] for x in r.db.execute(f"SELECT DISTINCT code FROM dtc_procedure WHERE vehicle_id IN ({ids}) "
                                      "ORDER BY code").fetchall()]
    cards = [x[0] for x in r.db.execute("SELECT DISTINCT code FROM dtc_card WHERE upper(model)=upper(?) AND ? BETWEEN "
                                        "year_min AND year_max ORDER BY code", (car["model"], car["year"])).fetchall()] \
        if r.db.execute("SELECT 1 FROM sqlite_master WHERE name='dtc_card'").fetchone() else []
    pick = rng.sample(own, min(3, len(own))) + rng.sample(cards, min(2, len(cards))) + rng.sample(SAE_CODES, 2)
    pick = list(dict.fromkeys(pick))
    rec.update(codes=pick, n_pages=len(own), n_cards=len(cards))
    summary["codes"] += len(pick)
    if not own:
        log.add(label, tag, "codes", "WARN", "no diagnostic pages (dtc_procedure) for this car")
    for code in pick:
        try:
            txt = r.dtc(code, chars=1500)
        except Exception as e:
            log.add(label, tag, "codes", "FAIL", f"Retriever.dtc({code}) crashed: {e!r}")
            continue
        has_page = code in own
        row = r.db.execute("SELECT description FROM dtc WHERE code=?", (code,)).fetchone()
        desc_db = (row[0] or "") if row else ""
        desc_pg = page_desc(code, txt) if has_page else ""
        desc = desc_db or desc_pg
        if has_page:
            summary["paged"] += 1
            summary["desc"] += bool(desc)
            summary["desc_db"] += bool(desc_db)
            if len(txt) < 80:
                log.add(label, tag, "codes", "FAIL", f"{code}: car has a page but Retriever.dtc gave {len(txt)} chars")
        for name, d in (("dtc table", desc_db), ("page", desc_pg)):
            bad = sae_conflict(code, d)
            if bad:
                log.add(label, tag, "codes", "FAIL", f"{code} {name} description '{d[:70]}' {bad}")
        if code in cards:
            c = r.card(code)
            if not c:
                log.add(label, tag, "cards", "FAIL", f"{code}: baked card exists for {car['model']} {car['year']} but "
                        "Retriever.card() returned nothing")
            else:
                summary["cards_ok"] += 1
        if has_page:
            try:
                ctx = r.context_for(f"{code} {desc}", budget=2500)
                if code not in ctx.upper().replace("O", "0") and code.replace("0", "O") not in ctx.upper():
                    log.add(label, tag, "codes", "WARN", f"{code}: context_for() text doesn't name the code")
            except Exception as e:
                log.add(label, tag, "codes", "FAIL", f"context_for({code}) crashed: {e!r}")
    found = 0
    for job in ("spark plug", "oil drain plug", "wheel lug nut", "intake manifold"):
        try:
            found += bool(r.specs(job))
        except Exception as e:
            log.add(label, tag, "specs", "FAIL", f"specs('{job}') crashed: {e!r}")
    rec["specs_jobs"] = found
    truth, exp = scenario(rng, scen)
    line, errs = build_line(truth)
    for e in errs:
        log.add(label, tag, "pid-decode", "FAIL", e)
    parsed = live_data.parse(line)
    for pid, k in ((0x0C, "rpm"), (0x05, "ect"), (0x06, "stft"), (0x07, "ltft"), (0x0B, "map"), (0x11, "tps"),
                   (0x42, "volts")):
        if pid in truth and (k not in parsed or abs(parsed[k] - truth[pid]) > max(1.0, RES.get(pid, 1))):
            log.add(label, tag, "live-parse", "FAIL", f"live_data.parse lost or misread {k}: truth {truth[pid]}, "
                    f"parsed {parsed.get(k)} from the read_all line")
    expl = " ".join(live_data.explain(line)).lower()
    for w in exp.get("say", []):
        if w not in expl:
            log.add(label, tag, "live-explain", "FAIL", f"[{scen}] explain() doesn't say '{w}'")
    for w in exp.get("not", []):
        if w in expl:
            log.add(label, tag, "live-explain", "FAIL", f"[{scen}] explain() says '{w}' for a healthy reading")
    flags = sanity_check.check_live(line, r)
    if exp["flag"] and not flags:
        log.add(label, tag, "sanity", "FAIL", f"[{scen}] DATA CHECK didn't flag the impossible reading")
    if not exp["flag"] and flags:
        log.add(label, tag, "sanity", "FAIL", f"[{scen}] DATA CHECK flagged plausible data: {flags[0]['item']}: "
                f"{flags[0]['reason'][:90]}")
    car_d = {"make": label, "model": car["model"], "year": car["year"], "engine": car["engine"], "db": path}
    try:
        readings = T.normalize(T.from_live_text(line, "obd01"), "obd01")
        judged = T.judge(readings, car_d)
        zoned = [j for j in judged if j["status"] in ("in", "low", "high")]
        summary["zoned"] += len(zoned)
        summary["readings"] += len(judged)
        for j in zoned:
            if scen in ("healthy", "cold_start") and j["status"] != "in" and j["key"] != exp.get("key"):
                log.add(label, tag, "zones", "WARN", f"[{scen}] healthy {j['key']} {j['value']} {j['unit']} judged "
                        f"{j['status']} vs zone {j['low']}..{j['high']} ({j['condition']}) from "
                        f"{(j['citation'] or '')[:80]}: '{(j['quote'] or '')[:80]}'")
            if scen not in ("healthy", "cold_start") and j["key"].startswith(exp.get("key", "?")) and j["status"] == "in":
                log.add(label, tag, "zones", "WARN", f"[{scen}] faulty {j['key']} {j['value']} {j['unit']} judged in "
                        f"zone {j['low']}..{j['high']} ({j['condition']}) from {(j['citation'] or '')[:80]}")
    except Exception as e:
        log.add(label, tag, "zones", "FAIL", f"normalize/judge crashed: {e!r}")
    try:
        if obdb_signals is None or not hasattr(obd_all, "obdb_signals"):
            raise LookupError("no OBDb reader in this checkout")
        sigs = obd_all.obdb_signals(car_d, path)
        n_sig = sum(len(v) for v in sigs.values())
        never = 0
        for addr, lst in sigs.items():
            for raw_id, name, fmt, unit, gate in lst:
                nbytes = (int(fmt.get("bix", 0)) + int(fmt["len"]) + 7) // 8 + 1
                vals = []
                for fill in (0x00, 0x40, 0x80, 0xFF):
                    v, _ = obdb_signals.decode(fmt, bytes([fill]) * nbytes)
                    vals.append(v)
                if "map" not in fmt and all(v is not None and not obdb_signals.in_range(fmt, v) for v in vals):
                    never += 1
        rec["obdb"] = n_sig
        if never:
            log.add(label, tag, "obdb", "WARN", f"{never} of {n_sig} OBDb signals decode outside their own range at "
                    "every test fill (scaling or range suspect)")
    except LookupError:
        rec["obdb"] = None
    except Exception as e:
        log.add(label, tag, "obdb", "FAIL", f"obdb_signals crashed: {e!r}")
    try:
        case = {"dtcs": ", ".join(pick), "telemetry": line, "symptoms": "", "history": ""}
        fl = sanity_check.check(case, r)
        wrong = [f for f in fl if f["kind"] == "code" and f.get("level", "flag") == "flag" and
                 f["item"] in own]
        for f in wrong:
            log.add(label, tag, "sanity", "FAIL", f"DATA CHECK flagged {f['item']} although the car has its page: "
                    f"{f['reason'][:80]}")
    except Exception as e:
        log.add(label, tag, "sanity", "FAIL", f"sanity_check.check crashed: {e!r}")
    try:
        ci = common_issues.gather(path, car["model"], car["year"])
        if ci.get("error"):
            log.add(label, tag, "common", "WARN", f"common_issues: {ci['error'][:90]}")
    except Exception as e:
        log.add(label, tag, "common", "FAIL", f"common_issues.gather crashed: {e!r}")
    r.db.close()
    return rec


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=20261201)
    ap.add_argument("--per-make", type=int, default=6)
    ap.add_argument("--makes", default="")
    ap.add_argument("--out", default="")
    a = ap.parse_args()
    out = a.out or os.path.join(ROOT, "logs", "sim_fleet", datetime.datetime.now().strftime("%Y%m%d_%H%M"))
    os.makedirs(out, exist_ok=True)
    log = Log()
    makes = available_makes(KB)
    if a.makes:
        want = {m.strip().lower() for m in a.makes.split(",")}
        makes = [m for m in makes if m.lower() in want or V.slug(m) in want]
    cars_out = open(os.path.join(out, "cars.jsonl"), "w")
    stats = {}
    t0 = time.time()
    vdb = os.path.join(KB, "vin.db")
    rng0 = random.Random(a.seed)
    for wmi, yr in (("1HG", 1998), ("1G1", 2004), ("JT2", 1995)):
        v = make_vin(rng0, wmi, yr, pos7_letter=True)
        got = V.decode_vin(v, vdb)["year"]
        if got != yr:
            log.add("(all)", "", "vin", "WARN", f"a {yr} VIN with a letter in position 7 decodes as {got} "
                    "(the 2010+ rule applied to an older car)")
            break
    if any(m == "Subaru" for m in makes):
        ssm_check(log)
    for label in makes:
        path, ok = V.kb_path_for(label, KB)
        rng = random.Random(f"{a.seed}:{label}")
        st = collections.Counter()
        try:
            db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
            if not db.execute("SELECT count(*) FROM vehicle").fetchone()[0]:
                log.add(label, "", "resolve", "FAIL", "DB has no vehicle rows")
                stats[label] = st
                continue
            wm = per_make_checks(label, path, db, log, rng)
            cars = pick_cars(db, rng, a.per_make)
            db.close()
        except Exception as e:
            log.add(label, "", "db", "FAIL", f"opening/inspecting DB failed: {e!r}")
            stats[label] = st
            continue
        for i, car in enumerate(cars):
            scen = SCENARIOS[(i + rng.randrange(len(SCENARIOS))) % len(SCENARIOS)]
            st["cars"] += 1
            try:
                rec = run_car(label, path, car, rng, log, scen, wm, st)
                cars_out.write(json.dumps(rec) + "\n")
            except Exception as e:
                log.add(label, f"{car['year']} {car['model']}", "crash", "FAIL",
                        f"{e!r} at {traceback.extract_tb(e.__traceback__)[-1].name}")
        stats[label] = st
        print(f"{label}: {st['cars']} cars, {time.time() - t0:.0f}s", file=sys.stderr, flush=True)
    cars_out.close()
    with open(os.path.join(out, "problems.tsv"), "w") as f:
        for row in log.rows:
            f.write("\t".join(str(x) for x in row) + "\n")
    write_report(out, a, makes, stats, log, time.time() - t0)
    print(os.path.join(out, "report.md"))


def write_report(out, a, makes, stats, log, secs):
    by = collections.defaultdict(lambda: collections.Counter())
    for make, car, area, level, msg in log.rows:
        if level in ("FAIL", "WARN"):
            by[make][(level, area)] += 1
    lines = [f"# Fleet simulation, seed {a.seed}, {a.per_make} cars per make, {secs:.0f} s", "",
             "| Make | Cars | Code pages with a description | Cards found | Readings with a cited zone | FAIL | WARN | "
             "Verdict |", "|---|---|---|---|---|---|---|---|"]
    for m in makes:
        s = stats.get(m, collections.Counter())
        fails = sum(n for (lv, _), n in by[m].items() if lv == "FAIL")
        warns = sum(n for (lv, _), n in by[m].items() if lv == "WARN")
        verdict = "FAIL" if fails else ("WARN" if warns else "PASS")
        lines.append(f"| {m} | {s['cars']} | {s['desc']}/{s['paged']} (dtc table {s['desc_db']}) | {s['cards_ok']} | "
                     f"{s['zoned']}/{s['readings']} | {fails} | {warns} | {verdict} |")
    lines += ["", "## Problems by area", ""]
    areas = collections.Counter((lv, area) for _, _, area, lv, _ in log.rows if lv in ("FAIL", "WARN"))
    for (lv, area), n in areas.most_common():
        ex = next(f"{mk} {car}: {msg}" for mk, car, ar, l2, msg in log.rows if ar == area and l2 == lv)
        lines.append(f"- {lv} {area} x{n}: e.g. {ex[:260]}")
    lines += ["", "## Notes", ""] + [f"- {mk}: {msg}" for mk, car, area, lv, msg in log.rows if lv == "INFO"]
    open(os.path.join(out, "report.md"), "w").write("\n".join(lines) + "\n")


if __name__ == "__main__":
    main()
