"""Read the deck app's per-car history files (records/<VIN>.db, see app/car_records.py) for the client-file
view: visits with their verdicts, readings with out-of-range values, and chat. Read-only, never writes."""
import glob
import json
import re
import os
import sqlite3

from . import db as dbm


def records_dir(db=None):
    return (db.setting("records_dir") if db else None) or dbm.RECORDS_DIR


def all_files(db=None):
    return sorted(glob.glob(os.path.join(records_dir(db), "*.db")))


def file_for(vehicle, db=None):
    """The record file for a vehicle row. The deck names a file by VIN when it had one, else by the ECU id it
    read or novin_<customer>_<car>. So: the file linked by hand (vehicle.record_file), then <VIN>.db, then any
    file whose car table carries that VIN, then one whose car table says the same year+make+model (and the
    customer's name when there is more than one such car)."""
    vehicle = vehicle or {}
    folder = records_dir(db)
    linked = (vehicle.get("record_file") or "").strip()
    if linked:
        p = linked if os.path.isabs(linked) else os.path.join(folder, linked)
        if os.path.exists(p):
            return p
    vin = (vehicle.get("vin") or "").strip().upper()
    if vin and os.path.exists(os.path.join(folder, f"{vin}.db")):
        return os.path.join(folder, f"{vin}.db")
    want = [str(vehicle.get(k) or "").strip().lower() for k in ("year", "make", "model")]
    want = [w for w in want if w]
    by_vin, by_car = None, []
    for p in all_files(db):
        car = summary(p).get("car", {})
        if vin and str(car.get("vin", "")).strip().upper() == vin:
            by_vin = p
            break
        have = " ".join(str(car.get(k, "")) for k in ("year", "make", "model", "customer")).lower()
        if want and all(w in have for w in want):
            by_car.append((p, str(car.get("customer", "")).lower()))
    if by_vin:
        return by_vin
    if len(by_car) > 1 and vehicle.get("client_name"):
        name = vehicle["client_name"].lower().split()[0]
        by_car = [x for x in by_car if name in x[1]] or by_car
    return by_car[0][0] if by_car else None


def _con(path):
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5)
    con.row_factory = sqlite3.Row
    return con


def summary(path):
    """{car: {...}, visits: [...], readings: n, chat: n}"""
    out = {"path": path, "car": {}, "visits": [], "readings": 0, "chat": 0}
    try:
        con = _con(path)
        out["car"] = {r["k"]: r["v"] for r in con.execute("SELECT k, v FROM car")}
        for r in con.execute("SELECT visit_ref, started, updated, vehicle, miles, case_json FROM visit ORDER BY started DESC"):
            try:
                case = json.loads(r["case_json"] or "{}")
            except json.JSONDecodeError:
                case = {}
            out["visits"].append({"visit_ref": r["visit_ref"], "started": r["started"], "updated": r["updated"],
                                  "vehicle": r["vehicle"], "miles": r["miles"], "case": case,
                                  "verdict": _verdict(case)})
        out["readings"] = con.execute("SELECT count(*) FROM reading").fetchone()[0]
        out["chat"] = con.execute("SELECT count(*) FROM chat").fetchone()[0]
        con.close()
    except sqlite3.Error as e:
        out["error"] = str(e)
    return out


def _verdict(case):
    for k in ("office_text", "final_verdict", "verdict", "final_diagnosis", "diagnosis", "summary"):
        v = case.get(k)
        if isinstance(v, str) and v.strip():
            return re.sub(r"<think>.*?</think>", "", v, flags=re.S).strip()
        if isinstance(v, dict):
            s = v.get("summary") or v.get("text")
            if s:
                return str(s).strip()
    return ""


def readings(path, limit=50):
    rows = []
    try:
        con = _con(path)
        for r in con.execute("SELECT id, datetime(t,'unixepoch','localtime') AS at, kind, source, codes, miles, visit_ref "
                             "FROM reading ORDER BY t DESC LIMIT ?", (limit,)):
            vals = con.execute("SELECT key, value, unit, status, low, high FROM reading_value WHERE reading_id=? "
                               "ORDER BY key", (r["id"],)).fetchall()
            flagged = [f"{v['key']} {v['value']:g}{' ' + v['unit'] if v['unit'] else ''} ({v['status']})"
                       for v in vals if v["status"] in ("low", "high") and v["value"] is not None]
            rows.append({**dict(r), "values": [dict(v) for v in vals], "flagged": flagged})
        con.close()
    except sqlite3.Error:
        pass
    return rows


def chat(path, limit=200):
    try:
        con = _con(path)
        rows = [dict(r) for r in con.execute("SELECT datetime(t,'unixepoch','localtime') AS at, sender, message, "
                                             "visit_ref FROM chat ORDER BY t DESC LIMIT ?", (limit,))]
        con.close()
        return rows
    except sqlite3.Error:
        return []


def findings_text(path, visit_ref=None):
    """Text for a job's Findings box: the latest (or given) visit's verdict plus codes and flagged values."""
    s = summary(path)
    visits = s["visits"]
    if visit_ref:
        visits = [v for v in visits if v["visit_ref"] == visit_ref] or visits
    if not visits:
        return ""
    v = visits[0]
    parts = []
    if v["verdict"]:
        parts.append(v["verdict"])
    case = v["case"]
    for k in ("codes", "dtcs", "symptoms", "maint_selected"):
        x = case.get(k)
        if x:
            parts.append(f"{k}: {x if isinstance(x, str) else ', '.join(map(str, x))}")
    reads = [r for r in readings(path, 20) if not visit_ref or r["visit_ref"] == v["visit_ref"]]
    if reads:
        r = reads[0]
        if r["codes"]:
            parts.append(f"Scan {r['at']}: codes {r['codes']}")
        if r["flagged"]:
            parts.append("Out of range: " + "; ".join(r["flagged"]))
    return "\n".join(parts)
