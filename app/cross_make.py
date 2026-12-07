"""Cross-make community evidence ("wide, then narrow"): what owners of every make confirmed fixed the
same generic code or symptom, grouped by mechanism, so the model can reason from shared physics before it zooms in on
the case's own car. Read-only, stdlib + the app's embedder when given.

Sources: the comm_* tables merged into each kb/<make>.db (build_community.py). Codes are matched by MEANING, not by
number: each code becomes its description (generic SAE codes: python-obd's J2012 table; maker codes:
that make's own dtc table) with cylinder, bank, sensor and letter numbers stripped, so P0303 -> "cylinder misfire
detected" also finds P0301/P0304 and P0300 threads, P0171 finds P0174. Two meanings match when their word sets are
equal or one holds the other (at least MIN_WORDS words). A maker code with no description stays with its own make by
number. Without codes, the symptom text plus the deck's plain-language live-data meanings (live_data.explain, e.g.
"trims adding fuel") pick threads by full-text search in each make, so readings match by meaning, not by value.
Counts are threads, not posts: "fixed" = the owner confirmed or claimed the fix.

Grouping: only causes some owner reported as the fix are grouped (keeps the embedding work small); their labels are merged into mechanisms by the data alone: cosine similarity of the labels' embeddings when
an embedder is given (greedy, threshold SIM), else exact cause keys. No hand-written cause or symptom map (rule 1).
block() renders the evidence for a prompt; exclude_threads keeps a test case's own thread out.
"""
import glob
import os
import re
import sqlite3
import threading

import community_ref

GENERIC_RE = re.compile(r"^[PBCU][02]\d{3}$")
CODE_RE = re.compile(r"^[PBCU][0-9A-F]\d{3}$")
SIM = 0.80
MIN_WORDS = 3
_FAM = {}
_LOCK = threading.RLock()
_DBS = None


def generic_codes(codes):
    return [c.upper() for c in codes or [] if GENERIC_RE.match((c or "").upper())]


def _obd_desc(code):
    try:
        import obd.codes
        return obd.codes.DTC.get(code) or ""
    except Exception:
        return ""


def family(desc):
    """Words of a code's meaning without its numbers: 'Cylinder 3 Misfire Detected' -> {cylinder, misfire, detected}."""
    t = (desc or "").lower()
    t = re.sub(r"\b(cylinder|bank|sensor|circuit|solenoid|switch)\s*#?\s*\d+\b", r"\1", t)
    t = re.sub(r"'[a-h]'|\b[a-h]\b(?=\s|$)|\d+", " ", t)
    return frozenset(w for w in re.findall(r"[a-z]+", t) if len(w) > 1 and w not in ("or", "and", "the", "of", "with"))


def meaning(code, path=None):
    """Description of a code: SAE table for generic codes, else the make DB's own dtc table ('' when unknown)."""
    code = (code or "").upper()
    d = _obd_desc(code) if GENERIC_RE.match(code) else ""
    if not d and path:
        try:
            with community_ref._CONN_LOCK:
                c, _ = community_ref._open(path)
                row = c.execute("SELECT description FROM dtc WHERE code=?", (code,)).fetchone()
            d = (row[0] or "") if row else ""
        except sqlite3.Error:
            d = ""
    return d


def _same(a, b):
    if not a or not b:
        return False
    if a == b:
        return True
    small, big = (a, b) if len(a) <= len(b) else (b, a)
    return len(small) >= MIN_WORDS and small <= big


def _families(path):
    """{code: family} for the codes owners reported in this make DB (cached per file)."""
    if path not in _FAM:
        out = {}
        try:
            with community_ref._CONN_LOCK:
                c, _ = community_ref._open(path)
                codes = [r[0] for r in c.execute("SELECT DISTINCT code FROM comm_code WHERE op_had=1")]
                descs = dict(c.execute("SELECT code, description FROM dtc WHERE coalesce(description,'')<>''"))
            for code in codes:
                code = (code or "").upper()
                if not CODE_RE.match(code):
                    continue
                d = _obd_desc(code) if GENERIC_RE.match(code) else ""
                out[code] = family(d or descs.get(code, ""))
        except sqlite3.Error:
            pass
        _FAM[path] = out
    return _FAM[path]


def make_dbs(kb_dir):
    """Make DBs that carry community tables: [(make, path)]. Cached per process."""
    global _DBS
    with _LOCK:
        if _DBS is None:
            out = []
            for p in sorted(glob.glob(os.path.join(kb_dir, "*.db"))):
                name = os.path.basename(p)[:-3]
                if name.startswith("cards_") or "." in name or name in ("vin", "romid", "nhtsa_all"):
                    continue
                try:
                    c = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
                    ok = c.execute("SELECT 1 FROM sqlite_master WHERE name='comm_cause'").fetchone()
                    c.close()
                except sqlite3.Error:
                    ok = None
                if ok:
                    out.append((name.replace("_", " ").title(), p))
            _DBS = out
        return _DBS


def case_meanings(codes, own_db=None):
    """[(code, description, family)] for the case's codes; a family is empty when the meaning is unknown."""
    out = []
    for code in codes or []:
        code = (code or "").upper()
        if CODE_RE.match(code):
            d = meaning(code, own_db)
            out.append((code, d, family(d)))
    return out


def gather(kb_dir, codes=(), text="", exclude_threads=(), per_make=200, own_db=None):
    """Rows (make, model, year, thread_id, cause_key, label, role, url) from every make's community tables."""
    cm = case_meanings(codes, own_db)
    rows = []
    for make, path in make_dbs(kb_dir):
        try:
            fams = _families(path) if cm else {}
            match = [k for k, f in fams.items() if any(_same(f, cf) for _, _, cf in cm)]
            if own_db and os.path.abspath(path) == os.path.abspath(own_db):
                match += [k for k, _, cf in cm if not cf]
            with community_ref._CONN_LOCK:
                c, _ = community_ref._open(path)
                ids = []
                for code in dict.fromkeys(match):
                    ids += [r[0] for r in c.execute(
                        "SELECT thread_id FROM comm_code WHERE code=? AND op_had=1 LIMIT ?", (code, per_make))]
                if not cm and text:
                    ids = community_ref.thread_ids(c, None, text, None, k=per_make // 4)
                skip = {t for m, t in exclude_threads if m == path}
                ids = [i for i in dict.fromkeys(ids) if i not in skip]
                if not ids:
                    continue
                q = ",".join("?" * len(ids))
                cars = {r[0]: (r[1], r[2], r[3]) for r in c.execute(
                    f"SELECT id, model, year, url FROM comm_thread WHERE id IN ({q})", ids)}
                for tid, key, label, role in c.execute(
                        f"SELECT thread_id, cause_key, label, role FROM comm_cause WHERE thread_id IN ({q})", ids):
                    model, year, url = cars.get(tid, ("", None, ""))
                    rows.append((make, model or "", year, tid, key, label, role, url or ""))
        except sqlite3.Error:
            continue
    return rows


def _groups(keys, labels, embed):
    """key -> group key: greedy merge of cause keys whose label embeddings are close (data-driven)."""
    order = sorted(keys, key=lambda k: -labels[k][1])
    if embed is None or len(order) < 2:
        return {k: k for k in order}
    try:
        import numpy as np
        model = embed._load()
        vecs = model.encode([labels[k][0] for k in order], convert_to_numpy=True, normalize_embeddings=True)
    except Exception:
        return {k: k for k in order}
    heads, out = [], {}
    for i, k in enumerate(order):
        best = None
        for h in heads:
            if float(np.dot(vecs[i], vecs[h])) >= SIM:
                best = h
                break
        if best is None:
            heads.append(i)
            out[k] = k
        else:
            out[k] = order[best]
    return out


def mechanisms(rows, embed=None, top=8, car_model=None, car_year=None, years_window=2):
    """[{mechanism, fixed, suggested, ruled_out, makes, by_make, this_car}] ranked by fixed threads, then makes."""
    fixed_keys = {r[4] for r in rows if r[6] in ("fix_confirmed", "fix_claimed")}
    rows = [r for r in rows if r[4] in fixed_keys]
    labels = {}
    for make, model, year, tid, key, label, role, url in rows:
        n = labels.setdefault(key, [label, 0])
        n[1] += 1
    grp = _groups(list(labels), labels, embed)
    agg = {}
    for make, model, year, tid, key, label, role, url in rows:
        g = agg.setdefault(grp[key], {"fixed": set(), "suggested": set(), "ruled_out": set(), "makes": {},
                                      "this_car": set(), "urls": []})
        if role in ("fix_confirmed", "fix_claimed"):
            g["fixed"].add((make, tid))
            if url and url not in g["urls"] and len(g["urls"]) < 2:
                g["urls"].append(url)
            g["makes"][make] = g["makes"].get(make, 0) + 1
            if car_model and model and model.lower() == car_model.lower() and (
                    not car_year or not year or abs(int(year) - int(car_year)) <= years_window):
                g["this_car"].add((make, tid))
        elif role in ("suggested", "tested"):
            g["suggested"].add((make, tid))
        elif role == "ruled_out":
            g["ruled_out"].add((make, tid))
    out = []
    for g, e in agg.items():
        if not e["fixed"]:
            continue
        out.append({"mechanism": labels[g][0], "fixed": len(e["fixed"]), "suggested": len(e["suggested"]),
                    "ruled_out": len(e["ruled_out"]), "makes": len(e["makes"]),
                    "by_make": sorted(e["makes"].items(), key=lambda kv: -kv[1]), "this_car": len(e["this_car"]),
                    "urls": e["urls"]})
    out.sort(key=lambda x: (-x["fixed"], -x["makes"]))
    return out[:top]


def block(kb_dir, codes=(), text="", embed=None, car_model=None, car_year=None, exclude_threads=(), cap=1500,
          own_db=None, live=""):
    """The [ACROSS ALL CARS] prompt block, or '' when there is nothing confirmed to show. live: the case's live-data
    string; its plain-language meanings join the symptom search when there are no codes."""
    if live and not codes:
        try:
            import live_data
            text = " ".join([text or ""] + live_data.explain(live))
        except Exception:
            pass
    rows = gather(kb_dir, codes, text, exclude_threads, own_db=own_db)
    mech = mechanisms(rows, embed, car_model=car_model, car_year=car_year)
    if not mech:
        return ""
    cm = case_meanings(codes, own_db)
    what = "; ".join(f"{k} ({d.lower()})" if d else k for k, d, _ in cm) if cm else "these symptoms and readings"
    lines = [f"[ACROSS ALL CARS: BACKGROUND KNOWLEDGE ONLY. What owners of every make confirmed fixed {what}, matched "
             "by the code's meaning, not its number. This is general mechanics and troubleshooting experience about how "
             "this fault behaves on cars in general, like a master tech's memory of other jobs. Where this car's own "
             "manual, cards, reports or readings point elsewhere, they win. Where they are silent, a mechanism argued "
             "from this evidence may lead, if this car has the part, with the counts and links cited and the reasoning "
             "spelled out. It is never a spec, a step or a part number, and never a reason to skip the manual's own "
             "test.]"]
    for m in mech:
        mk = ", ".join(f"{k} {v}" for k, v in m["by_make"][:4])
        own = f"; this model/years: {m['this_car']}" if m["this_car"] else ""
        lines.append(f"- {m['mechanism']}: fixed in {m['fixed']} threads across {m['makes']} makes ({mk}){own}; "
                     f"suggested {m['suggested']}, ruled out {m['ruled_out']}"
                     + (f" e.g. {m['urls'][0]}" if m["urls"] else ""))
    out, used = [], 0
    for ln in lines:
        if used + len(ln) + 1 > cap:
            break
        out.append(ln)
        used += len(ln) + 1
    if len(out) < 2:
        return ""
    return "\n".join(out + ["[END ACROSS ALL CARS: background experience; this car's own evidence wins where it speaks]"])
