#!/usr/bin/env python3
"""
Fill kb/vin.db's wmi table (first 3 VIN characters -> make) from the local NHTSA vPIC database (tools/vpic_setup.sh),
so the deck picks the make DB from a VIN offline for every maker code NHTSA lists, not only the GM ones
chevrolet/make_pipeline.py fetched online. Light vehicles only (passenger car, truck, MPV). A WMI NHTSA lists for
more than one make is left out (the make is picked by hand then). Existing rows are never changed (INSERT OR IGNORE).

    python3 tools/vin_wmi_vpic.py [--db kb/vin.db] [--dry-run]
"""
import argparse
import os
import shutil
import sqlite3
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "app"))
from vehicle_id import canon_make   # noqa: E402

SQL = ("SELECT w.wmi, k.name, coalesce(mf.name,''), vt.name FROM vpic.wmi w JOIN vpic.wmi_make wm ON wm.wmiid=w.id "
       "JOIN vpic.make k ON k.id=wm.makeid LEFT JOIN vpic.manufacturer mf ON mf.id=w.manufacturerid "
       "LEFT JOIN vpic.vehicletype vt ON vt.id=w.vehicletypeid WHERE w.vehicletypeid IN (2,3,7) AND length(w.wmi)=3")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=os.path.join(ROOT, "kb", "vin.db"))
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    out = subprocess.run(["psql", "-d", "vpic", "-XAt", "-F", "\t", "-c", SQL], capture_output=True, text=True)
    if out.returncode:
        sys.exit(f"vPIC not reachable: {out.stderr.strip()[:200]}")
    makes, info = {}, {}
    for line in out.stdout.splitlines():
        wmi, make, mfr, vtype = (line.split("\t") + ["", "", "", ""])[:4]
        makes.setdefault(wmi, set()).add(canon_make(make))
        info[wmi] = (mfr, vtype)
    single = {w: next(iter(m)) for w, m in makes.items() if len(m) == 1}
    print(f"vPIC light-vehicle WMIs: {len(makes)}, one make: {len(single)}, shared: {len(makes) - len(single)}")
    if a.dry_run:
        return
    bak = f"{a.db}.bak-{time.strftime('%Y%m%d_%H%M')}"
    shutil.copy2(a.db, bak)
    with sqlite3.connect(a.db) as c:
        before = c.execute("SELECT count(*) FROM wmi").fetchone()[0]
        c.executemany("INSERT OR IGNORE INTO wmi VALUES (?,?)", sorted(single.items()))
        c.executemany("INSERT OR IGNORE INTO wmi_info VALUES (?,?,?,?,datetime('now'))",
                      [(w, ",".join(sorted(makes[w])), *info[w]) for w in sorted(makes)])
        c.execute("INSERT OR REPLACE INTO meta VALUES ('wmi_vpic', datetime('now'))")
        after = c.execute("SELECT count(*) FROM wmi").fetchone()[0]
    print(f"wmi rows {before} -> {after}; backup {bak}")


if __name__ == "__main__":
    main()
