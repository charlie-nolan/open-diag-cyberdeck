#!/usr/bin/env python3
"""List saved visits and flag the ones filed under the wrong car; move one visit to another car. Nothing is deleted.

    venv/bin/python tools/visit_fix.py list                       # every visit in the session DBs, suspects flagged
    venv/bin/python tools/visit_fix.py move DB ID KEY             # dry run: what moving visit ID to car KEY changes
    venv/bin/python tools/visit_fix.py move DB ID KEY --apply     # do it (DB and record files backed up first)

DB is session_active.db (Home app) or session_next.db (app_next). KEY is a 17-character VIN or a no-VIN key as `list`
prints it (NOVIN|customer|year make model). A move changes the visit's car in the session DB and copies it into the new
car's record file; the old record file keeps its copy, marked "moved_to".
"""
import json
import os
import re
import shutil
import sqlite3
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "app"))


def car_of_key(key):
    """(year, make, model) the key itself names: decoded VIN (year, make) or the NOVIN text."""
    if key.startswith("NOVIN|"):
        words = key.split("|", 2)[2].split()
        return (words[0] if words else "", words[1] if len(words) > 1 else "", " ".join(words[2:]))
    try:
        import vehicle_id
        d = vehicle_id.decode_vin(key, os.path.join(ROOT, "kb", "vin.db"), None)
        return (str(d.get("year") or ""), d.get("make") or "", d.get("model") or "")
    except Exception:
        return ("", "", "")


def flag(key, vehicle):
    y, mk, mo = car_of_key(key)
    v = (vehicle or "").lower()
    why = []
    if mk and mk.lower() not in v:
        why.append(f"filed under a {mk} key")
    if y and y not in v:
        why.append(f"key says {y}")
    if mo and key.startswith("NOVIN|") and mo.lower() not in v:
        why.append(f"key says {mo}")
    return "; ".join(why)


def dbs():
    return [p for p in (os.path.join(ROOT, "session_active.db"), os.path.join(ROOT, "session_next.db")) if os.path.isfile(p)]


def _model_words(vehicle):
    m = re.match(r"\s*\d{4}\s+\S+\s+([^(]+)", vehicle or "")
    return m.group(1).strip().lower() if m else ""


def cmd_list():
    for p in dbs():
        db = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
        print(f"== {os.path.basename(p)}")
        rows = []
        for vid, key, started, vehicle, cj in db.execute("SELECT id, vin, started, vehicle, case_json FROM visit ORDER BY id"):
            try:
                c = json.loads(cj or "{}")
            except ValueError:
                c = {}
            rows.append((vid, key or "", started, vehicle or "", c))
        models = {}
        for _, key, _, vehicle, _ in rows:
            models.setdefault(key, []).append(_model_words(vehicle))
        for vid, key, started, vehicle, c in rows:
            why = [flag(key, vehicle)] if flag(key, vehicle) else []
            ms = models.get(key, [])
            mine = _model_words(vehicle)
            if mine and ms.count(mine) < max(ms.count(m) for m in set(ms)):
                why.append("most visits under this key are another model")
            sig = ((c.get("dtcs") or "").strip(), (c.get("symptoms") or "").strip()[:60])
            if sig[0] or sig[1]:
                twins = [str(v2) for v2, k2, _, _, c2 in rows if k2 != key and
                         ((c2.get("dtcs") or "").strip(), (c2.get("symptoms") or "").strip()[:60]) == sig]
                if twins:
                    why.append("same codes and symptoms as visit(s) " + ", ".join(twins) + " under another car")
            f = "; ".join(why)
            print(f"{'!' if f else ' '} {vid:>4} {started} {key} | {vehicle} | {c.get('dtcs') or 'no codes'}"
                  + (f"   <- {f}" if f else ""))


def cmd_move(dbname, vid, key, apply):
    p = os.path.join(ROOT, dbname)
    if not os.path.isfile(p):
        sys.exit(f"no {p}")
    if not (re.fullmatch(r"[A-HJ-NPR-Z0-9]{17}", key) or key.startswith("NOVIN|")):
        sys.exit("KEY must be a 17-character VIN or a NOVIN|... key from `list`")
    db = sqlite3.connect(p)
    row = db.execute("SELECT vin, started, vehicle, case_json FROM visit WHERE id=?", (int(vid),)).fetchone()
    if not row:
        sys.exit(f"no visit {vid} in {dbname}")
    old, started, vehicle, cj = row
    import car_records
    other = db.execute("SELECT vehicle FROM visit WHERE vin=? AND id<>? ORDER BY id DESC LIMIT 1", (key, int(vid))).fetchone()
    new_vehicle = other[0] if other and other[0] else vehicle
    print(f"visit {vid} ({started}, {vehicle}): {old} -> {key}" + (f", vehicle -> {new_vehicle}" if new_vehicle != vehicle else ""))
    print(f"  {dbname}: visit.vin {old} -> {key}")
    print(f"  records: copy into {os.path.basename(car_records.file_for(key))}; "
          f"{os.path.basename(car_records.file_for(old))} keeps its copy marked moved_to")
    if not apply:
        print("dry run (add --apply to move it)")
        return
    stamp = time.strftime("%Y%m%d_%H%M%S")
    shutil.copy2(p, f"{p}.bak-{stamp}")
    with db:
        db.execute("UPDATE visit SET vin=?, vehicle=? WHERE id=?", (key, new_vehicle, int(vid)))
    case = json.loads(cj or "{}")
    tag = "next" if "session_next" in dbname else "home"
    car_records.CarRecords(key).save_visit(f"{tag}:{vid}", new_vehicle, case)
    oldf = car_records.file_for(old)
    if os.path.isfile(oldf):
        shutil.copy2(oldf, f"{oldf}.bak-{stamp}")
        r = sqlite3.connect(oldf)
        for ref in (f"{tag}:{vid}", str(vid)):
            got = r.execute("SELECT case_json, vehicle FROM visit WHERE visit_ref=?", (ref,)).fetchone()
            if got and (ref != str(vid) or got[1] == vehicle):
                c = json.loads(got[0] or "{}")
                c["moved_to"] = key
                with r:
                    r.execute("UPDATE visit SET case_json=? WHERE visit_ref=?", (json.dumps(c), ref))
                break
        r.close()
    print("moved")


def cmd_records():
    """Record files whose plain visit numbers were written by both apps (before visit names carried the app)."""
    import car_records
    seen = {}
    for p in dbs():
        db = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
        for vid, key, vehicle in db.execute("SELECT id, vin, vehicle FROM visit"):
            seen.setdefault((key, str(vid)), []).append(f"{os.path.basename(p)}: {vehicle}")
    for (key, vid), where in sorted(seen.items()):
        if len(where) > 1 and os.path.isfile(car_records.file_for(key)):
            print(f"! {os.path.basename(car_records.file_for(key))} visit {vid} is claimed by both apps: " + " | ".join(where))


def main():
    a = [x for x in sys.argv[1:] if x != "--apply"]
    if not a or a[0] == "list":
        cmd_list()
        cmd_records()
    elif a[0] == "move" and len(a) == 4:
        cmd_move(a[1], a[2], a[3], "--apply" in sys.argv)
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
