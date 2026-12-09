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
_DBS = {}
_GENERIC_FAMILY = frozenset(
    "circuit sensor low high voltage input output control signal range performance malfunction "
    "open short intermittent erratic bank system fault detected reserved by electrical stuck on "
    "off too rich lean".split()
)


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
    t = re.sub(r"'[a-h]'|\b[a-h]\b(?=\s|$)|(?<![a-z])\d+", " ", t)
    return frozenset(
        w for w in re.findall(r"[a-z0-9]+", t)
        if len(w) > 1 and not w.isdigit() and w not in ("or", "and", "the", "of", "with")
    )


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
    if a <= {"by", "reserved"} or b <= {"by", "reserved"}:
        return False
    if a == b:
        return True
    small, big = (a, b) if len(a) <= len(b) else (b, a)
    return len(small) >= MIN_WORDS and small <= big and bool(small - _GENERIC_FAMILY)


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
    """Make DBs that carry community tables: [(make, path)]. Cached per process and kb_dir."""
    global _DBS
    key = os.path.abspath(kb_dir or "")
    with _LOCK:
        if not isinstance(_DBS, dict):
            _DBS = {}
        if key not in _DBS:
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
            _DBS[key] = out
        return _DBS[key]


def case_meanings(codes, own_db=None):
    """[(code, description, family)] for the case's codes; a family is empty when the meaning is unknown."""
    out = []
    for code in codes or []:
        code = (code or "").upper()
        if CODE_RE.match(code):
            d = meaning(code, own_db)
            out.append((code, d, family(d)))
    return out


def gather(kb_dir, codes=(), text="", exclude_threads=(), per_make=200, own_db=None, progress=None):
    """Rows (make, model, year, thread_id, cause_key, label, role, url) from every make's community tables.
    progress(make, n_threads) is called after each make that has matching threads (the app shows it live)."""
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
                if progress:
                    progress(make, len(ids))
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
        g = agg.setdefault(grp[key], {"fixed": set(), "confirmed": set(), "suggested": set(), "ruled_out": set(), "makes": {},
                                      "this_car": set(), "urls": [], "threads": {}})
        if role in ("fix_confirmed", "fix_claimed"):
            g["fixed"].add((make, tid))
            if role == "fix_confirmed":
                g["confirmed"].add((make, tid))
            g["threads"][(make, tid)] = (model, year, url)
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
        out.append({"mechanism": labels[g][0], "fixed": len(e["fixed"]), "confirmed": len(e["confirmed"]),
                    "suggested": len(e["suggested"]),
                    "ruled_out": len(e["ruled_out"]), "makes": len(e["makes"]),
                    "by_make": sorted(e["makes"].items(), key=lambda kv: -kv[1]), "this_car": len(e["this_car"]),
                    "urls": e["urls"], "threads": e["threads"]})
    out.sort(key=lambda x: (-x["fixed"], -x["confirmed"], -x["makes"]))
    return out[:top]


def owner_tests(kb_dir, mech, per=2, own_make=None, car_model=None):
    """For each mechanism: tests owners actually ran in the threads where that fix was confirmed, own model first.
    {mechanism: [{test, tool, result, make, model, year, url}]}; read from each make's comm_test (status 'ran')."""
    paths = dict(make_dbs(kb_dir))
    out = {}
    for m in mech:
        got = []
        by_make = {}
        for (make, tid), info in m.get("threads", {}).items():
            by_make.setdefault(make, {})[tid] = info
        for make, th in by_make.items():
            path = paths.get(make)
            if not path:
                continue
            try:
                with community_ref._CONN_LOCK:
                    c, _ = community_ref._open(path)
                    q = ",".join("?" * len(th))
                    rows = c.execute(f"SELECT thread_id, test, tool, result FROM comm_test WHERE status='ran' AND "
                                     f"coalesce(test,'')<>'' AND thread_id IN ({q}) ORDER BY score DESC", list(th)).fetchall()
            except sqlite3.Error:
                continue
            for tid, test, tool, result in rows:
                model, year, url = th[tid]
                got.append({"test": test, "tool": tool or "", "result": result or "", "make": make,
                            "model": model or "", "year": year, "url": url or ""})
        got.sort(key=lambda t: (not (car_model and t["model"].lower() == car_model.lower()),
                                not (own_make and t["make"].lower() == own_make.lower())))
        seen, keep = set(), []
        for t in got:
            k = re.sub(r"\W+", " ", t["test"].lower()).strip()
            if k not in seen:
                seen.add(k)
                keep.append(t)
        out[m["mechanism"]] = keep[:per]
    return out


def block(kb_dir, codes=(), text="", embed=None, car_model=None, car_year=None, exclude_threads=(), cap=1500,
          own_db=None, live="", progress=None, tests=False, compact=False):
    """The [ACROSS ALL CARS] prompt block, or '' when there is nothing confirmed to show. live: the case's live-data
    string; its plain-language meanings join the symptom search when there are no codes. compact: the short header
    and at most 4 mechanisms, for the deck's 4k-context models."""
    if live and not codes:
        try:
            import live_data
            text = " ".join([text or ""] + live_data.explain(live))
        except Exception:
            pass
    rows = gather(kb_dir, codes, text, exclude_threads, own_db=own_db, progress=progress)
    mech = mechanisms(rows, embed, car_model=car_model, car_year=car_year)
    if not mech:
        return ""
    own_make = next((m for m, p in make_dbs(kb_dir) if own_db and os.path.abspath(p) == os.path.abspath(own_db)), None)
    if compact:
        mech = mech[:4]
    ran = owner_tests(kb_dir, mech, per=1 if compact else 2, own_make=own_make, car_model=car_model) if tests else {}
    cm = case_meanings(codes, own_db)
    what = "; ".join(f"{k} ({d.lower()})" if d else k for k, d, _ in cm) if cm else "these symptoms and readings"
    if compact:
        lines = [f"[ACROSS ALL CARS: background only. What owners of every make reported fixed for {what} (confirmed counts shown per line). This car's own "
                 "manual and readings win where they speak; never a spec, step or part number.]"]
    else:
        lines = [f"[ACROSS ALL CARS: BACKGROUND KNOWLEDGE ONLY. What owners of every make reported fixed for {what} (confirmed counts shown per line), matched "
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
                     f"{m.get('confirmed', 0)} of them confirmed by the owner afterwards; "
                     f"suggested {m['suggested']}, ruled out {m['ruled_out']}"
                     + (f" e.g. {m['urls'][0]}" if m["urls"] else ""))
        for t in ran.get(m["mechanism"], []):
            car = " ".join(str(x) for x in (t["year"] or "", t["make"], t["model"]) if x)
            lines.append(f"    test an owner ran: {t['test']}" + (f" (tool: {t['tool']})" if t["tool"] else "")
                         + (f" -> {t['result']}" if t["result"] else "") + f" [{car}] {t['url']}".rstrip())
    out, used = [], 0
    for ln in lines:
        if used + len(ln) + 1 > cap:
            break
        out.append(ln)
        used += len(ln) + 1
    if len(out) < 2:
        return ""
    return "\n".join(out + ["[END ACROSS ALL CARS: background experience; this car's own evidence wins where it speaks]"])
