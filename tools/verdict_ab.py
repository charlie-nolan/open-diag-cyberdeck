#!/usr/bin/env python3
"""
Final Diagnosis A/B on real, owner-confirmed repairs across makes, through the Home app's own code path.

    venv/bin/python tools/verdict_ab.py cases [--n 30] [--seed 20261204]
    venv/bin/python tools/verdict_ab.py run NAME [--openai URL | --ollama URL]
    venv/bin/python tools/verdict_ab.py sheet

Cases: owner threads in the make DBs' community tables (comm_*) where the owner said the fix worked
(comm_outcome.op_confirmed=1, status confirmed), the owner had the codes (comm_code.op_had=1), and the car's model
and year resolve in that make's DB. At most --per-make per make, seeded, mixed makes; --exclude MAKE:MODEL:YEAR
(repeatable, or CYBERDECK_AB_EXCLUDE, comma-separated) leaves out cars kept for other tests. Case = vehicle, the owner's codes and symptoms only. The confirmed fix is the answer key and is
never shown to the model.

Held-out: the case's own thread is removed from everything the app would look up (community causes/tests/chains,
raw owner threads, confirmed-fix rows carrying its URL). Baked DTC cards stay as the app has them.

Run = the Home Final Diagnosis in steps (app/ui/screens/verdict.py _verdict_steps, the path the PC uses for a stock
model): sanity_check DATA CHECK, context.case_context(..., 3500, dtcs), verdict_steps candidates -> one check per
candidate -> Python rank -> write-up; DEEP_SYSTEM, temperature 0, the PC token limits. Timings per call.
Output under logs/verdict_ab/.
"""
import argparse
import json
import os
import random
import re
import sqlite3
import sys
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "logs", "verdict_ab")
CASES = os.path.join(OUT, "cases.jsonl")
BAD_FIX = re.compile(r"\b(clear(ed)?|reset|obd reader|scanner|scan tool|code reader|nothing|unknown|dealer)\b", re.I)


def pick_cases(n, seed, per_make, exclude_args=()):
    exclude = set()
    for e in list(exclude_args) + [x for x in os.environ.get("CYBERDECK_AB_EXCLUDE", "").split(",") if x]:
        mk, md, yr = e.split(":")
        exclude.add((mk.strip().lower().replace(" ", "_"), md.strip().lower(), int(yr)))
    sys.path.insert(0, os.path.join(ROOT, "kb"))
    from kb_retriever import Retriever
    rnd = random.Random(seed)
    pool = {}
    for f in sorted(os.listdir(os.path.join(ROOT, "kb"))):
        if not f.endswith(".db"):
            continue
        p = os.path.join(ROOT, "kb", f)
        try:
            c = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
            rows = c.execute(
                "SELECT t.id, t.model, t.year, t.engine, t.url, t.title, o.fix, o.component, o.quote, "
                "group_concat(DISTINCT cc.code) FROM comm_thread t JOIN comm_outcome o ON o.thread_id=t.id "
                "JOIN comm_code cc ON cc.thread_id=t.id AND cc.op_had=1 WHERE o.op_confirmed=1 AND o.status='confirmed' "
                "AND t.year>0 AND coalesce(t.model,'')<>'' AND coalesce(o.component,'')<>'' GROUP BY t.id").fetchall()
            for r in rows:
                syms = [s[0] for s in c.execute(
                    "SELECT symptom FROM comm_symptom WHERE thread_id=? AND who='op' AND coalesce(symptom,'')<>'' "
                    "ORDER BY seg LIMIT 4", (r[0],))]
                pool.setdefault(f, []).append((r, syms))
            c.close()
        except sqlite3.Error:
            continue
    out = []
    makes = sorted(pool)
    rnd.shuffle(makes)
    for f in makes:
        rows = pool[f]
        rnd.shuffle(rows)
        took = 0
        for (tid, model, year, engine, url, title, fix, comp, quote, codes), syms in rows:
            if took >= per_make:
                break
            if BAD_FIX.search(f"{fix} {comp}"):
                continue
            if (f[:-3], model.lower(), int(year)) in exclude:
                continue
            codes = [x for x in (codes or "").split(",") if re.fullmatch(r"[PBCU]\d{4}", x)][:4]
            if not codes:
                continue
            r = Retriever(os.path.join(ROOT, "kb", f), model=model, year=year)
            try:
                r.context_for(" ".join(codes), budget=200)
                ok = bool(r.vehicle_ids)
            except Exception:
                ok = False
            r.db.close()
            if not ok:
                continue
            make = f[:-3].replace("_", " ").title()
            out.append({"id": f"{f[:-3]}_{tid}", "db": f, "thread_id": tid, "url": url, "make": make, "model": model,
                        "year": int(year), "engine": engine or "", "codes": codes, "symptoms": "; ".join(syms),
                        "key_fix": fix, "key_component": comp, "key_quote": quote, "title": title})
            took += 1
        if len(out) >= n:
            break
    os.makedirs(OUT, exist_ok=True)
    with open(CASES, "w") as fh:
        for c in out[:n]:
            fh.write(json.dumps(c) + "\n")
    print(f"{len(out[:n])} cases, {len({c['make'] for c in out[:n]})} makes -> {CASES}")


class Model:
    QWEN_REC = {"temperature": 0.7, "top_p": 0.8, "top_k": 20, "min_p": 0.0, "presence_penalty": 1.5}

    def __init__(self, name, openai=None, ollama=None, sampling="app"):
        self.name, self.openai, self.ollama = name, openai, ollama or "http://127.0.0.1:11434"
        self.rec = self.QWEN_REC if sampling == "qwen" else None
        self.think = sampling == "think"
        if self.think:
            self.rec = {"temperature": 1.0, "top_p": 0.95, "top_k": 20, "min_p": 0.0, "presence_penalty": 0.0}
        if self.rec and os.environ.get("AB_MIN_P"):
            self.rec = dict(self.rec, min_p=float(os.environ["AB_MIN_P"]))

    def __call__(self, system, prompt, max_tokens, temperature=0.0):
        msgs = [{"role": "system", "content": system}, {"role": "user", "content": prompt}]
        t0 = time.time()
        if self.openai:
            body = {"model": self.name, "messages": msgs, "stream": False, "temperature": temperature,
                    "max_tokens": max_tokens, "chat_template_kwargs": {"enable_thinking": self.think}, "cache_prompt": False,
                    **(self.rec or {})}
            req = urllib.request.Request(f"{self.openai}/chat/completions", data=json.dumps(body).encode(),
                                         headers={"Content-Type": "application/json"})
            d = json.loads(urllib.request.urlopen(req, timeout=1800).read())
            text = d["choices"][0]["message"].get("content") or ""
            t = d.get("timings") or {}
            n, tps = t.get("predicted_n", 0), t.get("predicted_per_second", 0)
        else:
            body = {"model": self.name, "messages": msgs, "stream": False, "think": False,
                    "options": {"temperature": temperature, "num_predict": max_tokens, "num_ctx": 16384,
                                **(self.rec or {})}}
            req = urllib.request.Request(f"{self.ollama}/api/chat", data=json.dumps(body).encode(),
                                         headers={"Content-Type": "application/json"})
            d = json.loads(urllib.request.urlopen(req, timeout=1800).read())
            text = d["message"].get("content") or ""
            n, tps = d.get("eval_count", 0), d.get("eval_count", 0) / max(1, d.get("eval_duration", 1)) * 1e9
        return text, {"s": round(time.time() - t0, 1), "tok": n, "tok_s": round(tps, 1)}


def held_out(case):
    """Remove the case's own thread from every community lookup the app makes."""
    import community_ref
    from ui import context
    tid, url = case["thread_id"], (case["url"] or "").split("&t=")[0]
    if not getattr(community_ref, "_ab_orig", None):
        community_ref._ab_orig = (community_ref.thread_ids, community_ref.raw_threads, context.confirmed_fixes)
    ti, rt, cf = community_ref._ab_orig
    community_ref.thread_ids = lambda *a, **k: [i for i in ti(*a, **k) if i != tid]

    def raw(*a, **k):
        d = rt(*a, **k)
        d["threads"] = [x for x in d.get("threads", []) if not (url and url in (x.get("url") or ""))]
        return d
    community_ref.raw_threads = raw
    import cross_make
    if not getattr(cross_make, "_ab_orig", None):
        cross_make._ab_orig = cross_make.gather
    path = os.path.join(ROOT, "kb", case["db"])
    cross_make.gather = lambda kb, codes=(), text="", exclude_threads=(), per_make=200, **kw: cross_make._ab_orig(
        kb, codes, text, tuple(exclude_threads) + ((path, tid),), per_make, **kw)
    context.confirmed_fixes = lambda *a, **k: [x for x in cf(*a, **k) if not (url and url in x)]


RAW_SYSTEM = "You are a master automotive technician."


def run(name, openai, ollama, sampling="app", tag="", mode="steps", budget=3500, cross=False):
    sys.path.insert(0, os.path.join(ROOT, "app"))
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from ui import context
    from ui.config import CFG
    from ui.prompts import DEEP_SYSTEM, verdict_format_block, verdict_pass1_prompt
    import sanity_check
    import verdict_steps as V
    m = Model(name, openai, ollama, sampling)
    CFG["cross_make"] = bool(cross)
    cases = [json.loads(x) for x in open(CASES)]
    path = os.path.join(OUT, re.sub(r"[^\w.-]", "_", name + tag) + ".jsonl")
    done = {json.loads(x)["id"] for x in open(path)} if os.path.isfile(path) else set()
    retr = {}
    for i, case in enumerate(cases):
        if case["id"] in done:
            continue
        held_out(case)
        key = (case["db"], case["model"], case["year"])
        if key not in retr:
            cfg = dict(CFG, kb_db=os.path.join(ROOT, "kb", case["db"]), make=case["make"], kb_model=case["model"],
                       kb_year=case["year"], kb_engine=None)
            retr = {key: context.make_retriever(cfg)}
        r = retr[key]
        vehicle = f"{case['year']} {case['make']} {case['model']}" + (f" {case['engine']}" if case["engine"] else "")
        sess = {"vehicle": vehicle, "dtcs": ", ".join(case["codes"]), "symptoms": case["symptoms"]}
        labels = [("vehicle", "Vehicle"), ("dtcs", "DTCs"), ("telemetry", "Live data"), ("symptoms", "Symptoms"),
                  ("ruled_out", "Verified good / ruled out"), ("suspect", "Suspect / known defects"),
                  ("history", "History"), ("earlier_visits", "Earlier visits to this car (deck's records)"),
                  ("intake_summary", "Intake note summary"),
                  ("maint_selected", "Maintenance the customer approved for this visit"),
                  ("intake_note", "Intake note (raw, as dictated)")]
        case_text = "\n".join(f"{lb}: {sess.get(k) or '(none)'}" for k, lb in labels)
        flags = sanity_check.check(dict(sess, dtcs_raw=sess["dtcs"]), r,
                                   sanity_check.find_ref_db(os.path.join(ROOT, "kb", case["db"]), case["make"]))
        dc = sanity_check.block(flags)
        top = f"{dc}\n\n" if dc else ""
        rec = {"id": case["id"], "model": name, "calls": []}
        stop = V.hard_stop(flags) if mode != "raw" else ""
        if mode == "raw":
            raw = (f"CASE:\n{case_text}\n\nWhat are the most likely causes, most likely first? Give up to 3, "
                   "one per issue, as:\n=== ISSUE 1: <short name of the fault or part> ===\nWHY: <one line>\n"
                   "TEST: <the check that confirms it>")
            text, st = m(RAW_SYSTEM, raw, 1200)
            rec["calls"].append(dict(st, step="raw"))
            rec["final"] = text
        elif stop:
            rec.update(final=stop, ranking="", stopped=True)
        elif mode == "onepass5":
            q = " ".join(case["codes"] + [case["symptoms"]])
            t0 = time.time()
            ctx = context.case_context(r, q, budget, dtcs=case["codes"])
            rec["lookup_s"] = round(time.time() - t0, 1)
            prompt = verdict_pass1_prompt(top, case_text, ctx, most=5, flagged=dc.startswith("DATA CHECK"),
                                          gate=True, maint=False)
            text, st = m(DEEP_SYSTEM, prompt, 2200)
            rec["calls"].append(dict(st, step="onepass5"))
            rec["final"] = text
        elif mode == "think":
            q = " ".join(case["codes"] + [case["symptoms"]])
            t0 = time.time()
            ctx = context.case_context(r, q, budget, dtcs=case["codes"])
            rec["lookup_s"] = round(time.time() - t0, 1)
            prompt = verdict_pass1_prompt(top, case_text, ctx, most=5, flagged=dc.startswith("DATA CHECK"),
                                          gate=not os.environ.get("AB_NO_GATE"), maint=False)
            if os.environ.get("AB_NO_GATE"):
                prompt += ("\nAlways rank the causes from what is known. Where a reading or test result is missing, "
                           "say in SUMMARY which one would help most; never stop without a ranked list.")
            text, st = m(DEEP_SYSTEM, prompt, max(512, min(2200 + 8192, 16384 - int(len(prompt) / 3.2) - 512)))
            rec["calls"].append(dict(st, step="think"))
            rec["final"] = text
        elif mode == "onepass":
            q = " ".join(case["codes"] + [case["symptoms"]])
            t0 = time.time()
            ctx = context.case_context(r, q, budget, dtcs=case["codes"])
            rec["lookup_s"] = round(time.time() - t0, 1)
            prompt = verdict_pass1_prompt(top, case_text, ctx, most=3, flagged=dc.startswith("DATA CHECK"),
                                          gate=True, maint=False)
            text, st = m(DEEP_SYSTEM, prompt, 1200)
            rec["calls"].append(dict(st, step="onepass"))
            rec["final"] = text
        else:
            q = " ".join(case["codes"] + [case["symptoms"]])
            t0 = time.time()
            ctx = context.case_context(r, q, budget, dtcs=case["codes"])
            rec["lookup_s"] = round(time.time() - t0, 1)
            fmt = verdict_format_block(maint=False)
            text, st = m(DEEP_SYSTEM, V.candidates_prompt(top, case_text, ctx), 500)
            rec["calls"].append(dict(st, step="candidates"))
            cands = V.parse_candidates(text)
            rec["candidates"] = text
            if cands:
                for c in cands:
                    t, st = m(DEEP_SYSTEM, V.check_prompt(top, case_text, ctx, c), 300)
                    c.update(V.parse_check(t))
                    rec["calls"].append(dict(st, step="check"))
                ranked = V.rank(V.case_against(cands, {}))
                rec["ranking"] = V.ranking_text(ranked)
                wp = V.write_prompt(top, case_text, ctx, ranked, fmt, 5)
            else:
                rec["ranking"] = ""
                wp = V.write_prompt(top, case_text, ctx, [], fmt, 5)
            text, st = m(DEEP_SYSTEM, wp, 2200)
            rec["calls"].append(dict(st, step="write"))
            rec["final"] = text
        with open(path, "a") as fh:
            fh.write(json.dumps(rec) + "\n")
        tot = sum(c["s"] for c in rec["calls"])
        print(f"{name} {i + 1}/{len(cases)} {case['id']:<24} {len(rec['calls'])} calls {tot:.0f}s", flush=True)


def sheet():
    cases = {c["id"]: c for c in map(json.loads, open(CASES))}
    runs = sorted(f for f in os.listdir(OUT) if f.endswith(".jsonl") and f != "cases.jsonl")
    res = {f: {r["id"]: r for r in map(json.loads, open(os.path.join(OUT, f)))} for f in runs}
    for cid, c in cases.items():
        print(f"\n## {cid}: {c['year']} {c['make']} {c['model']} | {','.join(c['codes'])} | "
              f"{c['symptoms'][:120]}\nKEY: {c['key_fix']} [{c['key_component']}]")
        for f in runs:
            r = res[f].get(cid)
            if not r:
                continue
            issues = re.findall(r"(?im)^\W*=+\s*ISSUE[^\n]*", r.get("final", ""))
            body = "\n   ".join(x.strip()[:110] for x in issues[:5]) or (r.get("ranking") or r.get("final", ""))[:400]
            print(f"- {f[:-6]}:\n   {body}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("cases")
    c.add_argument("--n", type=int, default=30)
    c.add_argument("--seed", type=int, default=20261204)
    c.add_argument("--per-make", type=int, default=2)
    c.add_argument("--exclude", action="append", default=[], metavar="MAKE:MODEL:YEAR")
    r = sub.add_parser("run")
    r.add_argument("name")
    r.add_argument("--openai")
    r.add_argument("--ollama")
    r.add_argument("--sampling", choices=["app", "qwen", "think"], default="app",
                   help="app: the app's temperatures (0 for verdict steps); qwen: Qwen's recommended non-thinking "
                        "sampling (temp 0.7, top_p 0.8, top_k 20, min_p 0, presence_penalty 1.5)")
    r.add_argument("--tag", default="", help="suffix for the output file, e.g. _qwensampling")
    r.add_argument("--cross", action="store_true", help="add the [ACROSS ALL CARS] block (config cross_make)")
    r.add_argument("--budget", type=int, default=3500,
                   help="manual/knowledge characters: 3500 = the deck's size; Home on the PC uses 3x (10500)")
    r.add_argument("--mode", choices=["steps", "onepass", "onepass5", "raw", "think"], default="steps",
                   help="steps: Home PC Final Diagnosis; onepass: the window on an API backend (3 issues); "
                        "raw: the bare model, car + codes + symptoms only, no DB")
    sub.add_parser("sheet")
    a = ap.parse_args()
    if a.cmd == "cases":
        pick_cases(a.n, a.seed, a.per_make, a.exclude)
    elif a.cmd == "run":
        run(a.name, a.openai, a.ollama, a.sampling, a.tag, a.mode, a.budget, a.cross)
    else:
        sheet()
