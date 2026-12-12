"""Multi-point inspection logic (no Qt): templates, judging a measurement, recommendations, job lines, report rows.
Templates are JSON files: the two shipped in bizdeck/data/ plus any in business/templates/inspections/ (same
shape; you can type in a checklist you are licensed to use). Each item: section, name, how, optional measure
(unit), ok/warn thresholds (value >= ok passes, >= warn is attention, below fails; typical shop numbers, edit
them), fail_action / warn_action (what the report recommends), search (words that find the manual page)."""
import glob
import json
import os

from . import db as dbm

DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
USER_DIR = os.path.join(dbm.DATA_DIR, "templates", "inspections")
STATUSES = ["pass", "attention", "fail", "na"]
LABEL = {"pass": "Pass", "attention": "Attention", "fail": "Fail", "na": "N/A", "": "not checked"}


def templates():
    """{name: {name, items, path}} shipped first, then the user's."""
    out = {}
    for p in sorted(glob.glob(os.path.join(DATA_DIR, "*.json"))) + sorted(glob.glob(os.path.join(USER_DIR, "*.json"))):
        try:
            with open(p) as f:
                t = json.load(f)
            t["path"] = p
            for i, it in enumerate(t["items"]):
                it.setdefault("id", f"{os.path.basename(p)[:-5]}:{i}")
            out[t.get("name") or os.path.basename(p)] = t
        except (OSError, ValueError, KeyError) as e:
            print(f"inspection template {p} skipped: {e}")
    return out


def judge(item, value):
    """Status from a measurement against the item's thresholds, or '' when it can't be judged."""
    try:
        v = float(str(value).replace(",", ".").split("/")[0])
    except (TypeError, ValueError):
        return ""
    ok, warn = item.get("ok"), item.get("warn")
    if ok is None:
        return ""
    if v >= ok:
        return "pass"
    if warn is not None and v >= warn:
        return "attention"
    return "fail"


def recommendation(item, status):
    if status == "fail":
        return item.get("fail_action") or f"Repair: {item['name']}"
    if status == "attention":
        return item.get("warn_action") or item.get("fail_action") or f"Monitor: {item['name']}"
    return ""


def summary(template, results):
    """results = {item_id: {status, value, note}} -> counts and the recommendation list in template order."""
    counts = {s: 0 for s in STATUSES}
    counts["unchecked"] = 0
    recs = []
    for it in template["items"]:
        r = results.get(it["id"], {})
        st = r.get("status", "")
        if st in counts:
            counts[st] += 1
        else:
            counts["unchecked"] += 1
        if st in ("fail", "attention"):
            recs.append({"status": st, "section": it["section"], "item": it["name"], "value": r.get("value", ""),
                         "unit": it.get("measure", ""), "note": r.get("note", ""), "action": recommendation(it, st),
                         "search": it.get("search", it["name"])})
    recs.sort(key=lambda x: x["status"] != "fail")
    return counts, recs


def job_lines(recs, only_fail=False):
    """Recommendations -> job lines at 0 cost (fill in hours/parts, or use the CHARM lookup on each)."""
    return [{"kind": "labor", "description": f"{r['action']} ({r['item']}" + (f": {r['value']} {r['unit']}" if r["value"] else "") + ")",
             "qty": 0, "unit_price": 0, "taxable": 1} for r in recs if r["status"] == "fail" or not only_fail]


def report_rows(template, results):
    """[(section, item, status label, value, note)] for the customer report, every item."""
    rows = []
    for it in template["items"]:
        r = results.get(it["id"], {})
        val = f"{r.get('value', '')} {it.get('measure', '')}".strip() if r.get("value") else ""
        rows.append((it["section"], it["name"], LABEL.get(r.get("status", ""), ""), val, r.get("note", "")))
    return rows
