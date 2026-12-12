"""CHARM book labor times and OEM part numbers/prices from the make's knowledge DB (kb/<make>.db), through the
deck's own kb/kb_retriever.py so the car scoping and ranking are the same as the diagnosis app's. Read-only."""
import os
import re
import sys
import threading

from . import db as dbm

KB_DIR = os.path.join(dbm.ROOT, "kb")
_cache = {}
_lock = threading.Lock()
LINE_RE = re.compile(r"^\[CHARM (labor|part)\] (.+?): (.*)$")


def make_db(make):
    """kb/<make>.db for a vehicle's make ('Land Rover' -> land_rover.db), or None."""
    if not make:
        return None
    name = re.sub(r"[^a-z0-9]+", "_", make.strip().lower()).strip("_")
    for cand in (name, name.replace("_", "")):
        p = os.path.join(KB_DIR, f"{cand}.db")
        if os.path.isfile(p):
            return p
    return None


def retriever(vehicle):
    """A kb_retriever.Retriever scoped to the vehicle's model/year/engine, cached; None without a make DB."""
    path = make_db((vehicle or {}).get("make"))
    if not path:
        return None
    key = (path, vehicle.get("model"), vehicle.get("year"), vehicle.get("engine"))
    with _lock:
        if key not in _cache:
            if KB_DIR not in sys.path:
                sys.path.insert(0, KB_DIR)
            from kb_retriever import Retriever
            year = re.sub(r"\D", "", str(vehicle.get("year") or ""))[:4] or None
            try:
                _cache[key] = Retriever(path, model=vehicle.get("model") or None, year=year,
                                        engine=vehicle.get("engine") or None, embed=None, rerank=None)
            except Exception:
                _cache[key] = Retriever(path, embed=None, rerank=None)
        return _cache[key]


def parse(line):
    """'[CHARM labor] Engine > Water Pump > Replace: 1.8 h, part 21111AA, $45.10' -> dict."""
    m = LINE_RE.match(line.strip())
    if not m:
        return None
    kind, op, rest = m.groups()
    hours = re.search(r"([\d.]+) h\b", rest)
    part = re.search(r"part (\S+)", rest)
    price = re.search(r"\$([\d,]+(?:\.\d+)?)", rest)
    return {"kind": kind, "operation": op, "short": " > ".join(op.split(" > ")[-2:]),
            "hours": float(hours.group(1)) if hours else None, "part_number": part.group(1).rstrip(",") if part else "",
            "price": float(price.group(1).replace(",", "")) if price else None, "line": line}


def lookup(vehicle, term, limit=25):
    """[{kind, operation, short, hours, part_number, price}] for a job phrase, labor rows first."""
    r = retriever(vehicle)
    if r is None:
        return []
    rows = [parse(x) for x in r.labor(term, limit=limit)]
    rows = [x for x in rows if x]
    rows.sort(key=lambda x: (x["kind"] != "labor", -(x["hours"] or 0)))
    return rows


def specs(vehicle, term, limit=8):
    r = retriever(vehicle)
    return r.specs(term, limit=limit) if r is not None else []


def to_lines(rows, hourly_rate):
    """CHARM rows -> job lines. Labor: qty = book hours at the shop rate. Part: the OEM number in the description,
    CHARM's list price when it has one (check it: the list is a snapshot), else 0 to fill in."""
    out = []
    for x in rows:
        if x["kind"] == "labor" and x["hours"]:
            desc = x["short"] + (f" (OEM {x['part_number']})" if x["part_number"] else "")
            out.append({"kind": "labor", "description": desc, "qty": x["hours"], "unit_price": hourly_rate, "taxable": 1})
            if x["part_number"]:
                out.append({"kind": "part", "description": f"{x['short'].split(' > ')[0]} part {x['part_number']}",
                            "qty": 1, "unit_price": x["price"] or 0, "taxable": 1})
        elif x["part_number"]:
            out.append({"kind": "part", "description": f"{x['short']} part {x['part_number']}", "qty": 1,
                        "unit_price": x["price"] or 0, "taxable": 1})
    return out
