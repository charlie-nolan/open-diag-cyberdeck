#!/usr/bin/env python3
"""Hands-on test scenarios for the Home app: real owner threads with a confirmed fix.

    venv/bin/python tools/scenario.py list        the scenarios: car, codes, symptoms (no answers)
    venv/bin/python tools/scenario.py load N      put scenario N in a separate case file, print how to open it
    venv/bin/python tools/scenario.py answer N    what the owner confirmed fixed it (read after you decide)

load writes only scenario_session.db (never the real case files). In the app press LOAD LAST CASE on Intake.
The scenarios come from logs/verdict_ab*/cases.jsonl, written by tools/verdict_ab.py (seeded picks from the make DBs'
community tables). PICK is a spread across makes; when those ids aren't in your cases file, the first 16 cases are used.
"""
import json
import os
import sqlite3
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB = os.path.join(ROOT, "scenario_session.db")
PICK = ["ford_482", "volkswagen_3342", "honda_347", "subaru_13685", "chevrolet_9964", "bmw_6551", "infiniti_413",
        "audi_729", "subaru_4554", "mazda_4267", "toyota_3271", "volkswagen_1099", "honda_2855", "jeep_2726",
        "nissan_817", "acura_1037"]


def scenarios():
    by = {}
    for d in ("verdict_ab", "verdict_ab_b"):
        p = os.path.join(ROOT, "logs", d, "cases.jsonl")
        if os.path.isfile(p):
            for line in open(p):
                c = json.loads(line)
                by[c["id"]] = c
    picked = [by[i] for i in PICK if i in by]
    return picked or list(by.values())[:16]


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "list"
    sc = scenarios()
    if cmd == "list":
        for n, c in enumerate(sc, 1):
            print(f"{n:2}. {c['year']} {c['make']} {c['model']} | codes {', '.join(c['codes'])} | {c['symptoms'] or '(no symptom given)'}")
        return
    c = sc[int(sys.argv[2]) - 1]
    if cmd == "answer":
        print(f"{c['year']} {c['make']} {c['model']} | {', '.join(c['codes'])}\nOwner's confirmed fix: {c['key_fix']}\n"
              f"Part: {c['key_component']}\nOwner's words: {c.get('key_quote') or ''}\nThread: {c.get('url') or ''}")
        return
    if os.path.exists(DB):
        os.remove(DB)
    db = sqlite3.connect(DB)
    db.execute("CREATE TABLE session_state (key TEXT PRIMARY KEY, value TEXT)")
    v = {"year": str(c["year"]), "make": c["make"], "model": c["model"], "vin": "", "trans": "", "miles": "",
         "engine": c.get("engine") or "", "customer": ""}
    case = {"dtcs": ", ".join(c["codes"]), "symptoms": c["symptoms"]}
    db.executemany("INSERT INTO session_state VALUES (?,?)", [("vehicle_info", json.dumps(v)),
                   ("vehicle", f"{c['year']} {c['make']} {c['model']}"), ("prev_case", json.dumps(case))])
    db.commit()
    db.close()
    print(f"Scenario {sys.argv[2]} ready: {c['year']} {c['make']} {c['model']}, codes {case['dtcs']}.\nOpen the app with:\n"
          f"  cd {ROOT}/app && CYBERDECK_SESSION_DB={DB} ../venv/bin/python cyberdeck_gui.py --home\n"
          "then press LOAD LAST CASE on Intake.")


if __name__ == "__main__":
    main()
