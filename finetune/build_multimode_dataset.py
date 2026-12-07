#!/usr/bin/env python3
"""
Build the Multi-Mode SFT Dataset + 512-Case RKLLM Calibration Pack.
Imports prompts DIRECTLY from `app/ui/prompts.py` & `app/verdict_steps.py`
so there is 100% zero-drift parity between runtime GUI inference and fine-tuning.

Modes generated & gated (`faithfulness.py`, `answer_check.py`, `wildcard_check.py`):
  1. All 86 accepted YouTube master-tech transcripts (Deep Verdict + Fast Brainstorm)
  2. Verified OP-confirmed NO-CODE / symptom-only community fixes across all 27 makes (Deep + Fast)
  3. Filtered diagnostic Mechanics StackExchange Q&As (Deep + Fast, trivia excluded)
  4. /debate competing-explanations mode (exact IDEA/FOR/AGAINST/COST/WHAT SETTLES IT format)
  5. /wildcard ("Dr. House") mode (exact 1..5 / Clue / Test format, gated by wildcard_check.check())
  6. SOP / Repair Procedure mode (real CHARM excerpts + deterministic SPECS, zero invented torques)
  7. verdict_steps micro-prompts (candidates + check) + Saved-Debate/Wildcard handoff verdicts
  8. 512-case multi-mode RKLLM W4A16_G128 `grq` calibration pack (`calibration_prompts_v2.json`)

Supports optional `--holdout "make model year"` filtering to keep evaluation vehicles unseen.
"""
import argparse
import json
import os
import random
import re
import sqlite3
import sys
import time

sys.path[:0] = [os.path.dirname(os.path.abspath(__file__)), os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app"), os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "kb")]
import answer_check
import build_diag_dataset as bdd
import community_ref
import cross_make as CM
import faithfulness
import live_data
from ui import prompts as P
import verdict_steps as VS
import wildcard_check
import workflow as W
from kb_retriever import Retriever

YT_DB = os.path.expanduser("~/youtube_cache/youtube_raw.db")
SE_DB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "kb", "stackexchange_qa.db")
DEFAULT_DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
DATA_DIR = DEFAULT_DATA_DIR
KB_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "kb")

SE_DIAG_TAGS = {
    "diagnostics", "troubleshooting", "misfire", "ignition", "ignition-coil", "spark-plugs",
    "vacuum", "vacuum-leak", "fuel-trim", "obd-ii", "check-engine-light", "electrical",
    "alternator", "battery", "starter", "starting", "no-start", "overheating", "stalling",
    "idle", "rough-idle", "sensor", "oxygen-sensor", "maf-sensor", "fuel-pump", "fuel-injector",
    "noise", "vibration", "head-gasket", "evap", "egr", "thermostat", "abs", "can-bus",
    "wiring", "crankshaft-position-sensor", "camshaft-position-sensor", "brakes", "transmission",
    "suspension", "steering", "clutch", "exhaust", "catalytic-converter", "cooling-system",
}
SE_SYMPTOM_RE = re.compile(
    r"\b(misfire|stumble|stall|no[\s-]?start|won't start|crank|overheat|lean|rich|"
    r"[pbcuv][0-3][0-9a-f]{3}|check engine|cel|tick|knock|clunk|squeal|whine|grind|"
    r"vibrat|shake|shudder|leak|voltage|volt|ohm|resistance|pressure|smoke test|rough|"
    r"hesitat|surge|slip|parasitic|drain|dead|flicker|smell|intermittent|diagnos|troubleshoot)\b",
    re.I,
)
SE_TRIVIA_RE = re.compile(
    r"^(why (do|don't|does|doesn't|is|are|would|aren't)|can (salt|you use|i put)|"
    r"what is the (point|benefit|difference|purpose)|should i (resurface|rotate|use premium)|"
    r"how to maintain a sometimes)",
    re.I,
)
NOCODE_FOLLOWUPS = [
    "No check engine light and zero codes on my scanner — where would you start checking first?",
    "It only acts up intermittently; what quick road-test or driveway check narrows it down fastest?",
    "How do I tell if this is something simple and cheap before I tear into major parts?",
    "What exact sound, feel, or voltage/pressure check confirms the real culprit?",
    "Customer already threw a couple basic parts at it and the symptom is still there — what next?",
]
DEBATE_QUESTIONS = [
    "",
    "Is this more likely an air/vacuum issue or a sensor/electrical fault?",
    "Could it be a failing component itself or a wiring/ground problem feeding it?",
    "Should I suspect an ignition fault or a fuel delivery issue first?",
    "Is this a mechanical failure or a control/solenoid/sensor problem?",
]


HOLDOUT_TERMS = []


def is_holdout(make, text):
    if not HOLDOUT_TERMS:
        return False
    low = f"{make or ''} {text or ''}".lower()
    return all(t in low for t in HOLDOUT_TERMS)


def strip_html(text):
    t = re.sub(r"<[^>]+>", " ", text or "")
    t = t.replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", '"').replace("&#39;", "'")
    return re.sub(r"\s+", " ", t).strip()


def parse_json3(path, max_chars=9500):
    try:
        d = json.load(open(path, encoding="utf-8", errors="ignore"))
    except Exception:
        return ""
    parts = []
    for ev in d.get("events") or []:
        for seg in ev.get("segs") or []:
            t = (seg.get("utf8") or "").replace("\n", " ").strip()
            if t:
                parts.append(t)
    text = re.sub(r"\s+", " ", " ".join(parts)).strip()
    if len(text) <= max_chars:
        return text
    mid_i = len(text) // 2 - 1600
    return f"{text[:3200]} [...] {text[mid_i:mid_i+3200]} [...] {text[-3100:]}"


def validate_chat_v2(answer, prompt):
    text = (answer or "").strip()
    if not text or len(text) < 40:
        return False, "empty"
    if len(text.split()) > 210:
        return False, f"too_long ({len(text.split())}w)"
    if re.search(r"(?m)^\s*(?:#{1,6}\s|[-*•]\s|\d+[.)]\s|===|SUMMARY:|ISSUE\s+\d)", text):
        return False, "has_headings_or_list"
    probs, _ = faithfulness.check(text, prompt)
    if probs:
        return False, f"faithfulness:{len(probs)}"
    return True, "ok"


def validate_debate(answer, prompt):
    text = (answer or "").strip()
    if not text or len(text) < 120 or len(text.split()) > 520:
        return False, f"bad_len ({len(text.split())}w)"
    ideas = re.findall(r"(?im)^\s*IDEA\s*:", text)
    if not (2 <= len(ideas) <= 4):
        return False, f"bad_ideas:{len(ideas)}"
    for req in ("FOR:", "AGAINST:", "COST:", "WHAT SETTLES IT:"):
        if req not in text.upper():
            return False, f"missing_{req}"
    probs, _ = faithfulness.check(text, prompt)
    if probs:
        return False, f"faithfulness:{len(probs)}"
    return True, "ok"


def validate_wildcard(answer, prompt):
    text = (answer or "").strip()
    if not text or len(text) < 150 or len(text.split()) > 620:
        return False, f"bad_len ({len(text.split())}w)"
    items = wildcard_check.ideas(text, n=6)
    if len(items) != 5:
        return False, f"need_5_ideas_got_{len(items)}"
    if len(re.findall(r"(?im)^\s*Clue\s*:", text)) < 4 or len(re.findall(r"(?im)^\s*Test\s*:", text)) < 4:
        return False, "missing_clue_or_test"
    wprobs = wildcard_check.check(text, prompt)
    if wprobs:
        return False, f"wildcard_check:{len(wprobs)} ({wprobs[0][:60]})"
    return True, "ok"


def validate_sop(answer, prompt):
    text = (answer or "").strip()
    if not text or len(text) < 180 or len(text.split()) > 680:
        return False, f"bad_len ({len(text.split())}w)"
    if len(re.findall(r"(?m)^\s*\d+[.)]\s+", text)) < 4:
        return False, "not_numbered"
    probs, _ = faithfulness.check(text, prompt)
    if probs:
        return False, f"faithfulness:{len(probs)}"
    return True, "ok"


def _same_cause(a, b):
    na = re.sub(r"[^a-z0-9]+", " ", (a or "").lower()).strip()
    nb = re.sub(r"[^a-z0-9]+", " ", (b or "").lower()).strip()
    if not na or not nb:
        return False
    if na in nb or nb in na:
        return True
    wa = {w for w in na.split() if len(w) > 2}
    wb = {w for w in nb.split() if len(w) > 2}
    return bool(wa and wb and len(wa & wb) >= max(2, int(round(min(len(wa), len(wb)) * 0.75))))


def validate_suspects(answer, prompt, refs=None, expect_ruled_out=(), max_words=760):
    text = (answer or "").strip()
    if not text or len(text) < 120:
        return False, "empty"
    if len(text.split()) > max_words:
        return False, f"too_long ({len(text.split())}w)"
    if re.search(r"\b\d+(?:-\d+)?\s*%\s*(?:chance|likely|likelihood|probability|odds)\b", text, re.I):
        return False, "has_percentage"
    if not W.first_check(text):
        return False, "missing_first_check"
    parsed = W.parse_suspects(text)
    if not (2 <= len(parsed) <= 5):
        return False, f"bad_suspect_count:{len(parsed)}"
    use_refs = refs if refs is not None else W.refs_from_prompt(prompt)
    fc = W.first_check(text)
    if W.line_source(fc, prompt, use_refs)[0] == "bad":
        return False, "bad_first_check_source"
    colours = {"OK": "g", "AMBER": "a", "TEXT": "t", "GREY": "gr", "RED": "r"}
    for s in parsed:
        if not all((s.get(k) or "").strip() for k in ("WHY", "EVIDENCE", "TESTS", "REPAIR")):
            return False, "missing_suspect_field"
        for ro in expect_ruled_out:
            if _same_cause(ro, s["name"]):
                return False, f"repeated_ruled_out:{s['name'][:40]}"
        _, counts, _ = W.coloured(s, prompt, colours, use_refs)
        if counts.get("bad", 0) > 0:
            return False, f"bad_source_tags:{counts['bad']}"
    fp, _ = faithfulness.check(W.expand(text, use_refs), W.expand(prompt, use_refs))
    if fp:
        return False, f"faithfulness:{len(fp)} ({fp[0][:60]})"
    return True, "ok"


def validate_brief(answer, prompt):
    text = (answer or "").strip()
    w = len(text.split())
    if w < 45 or w > 260:
        return False, f"bad_len ({w}w)"
    if re.search(r"(?m)^\s*(?:#{1,6}\s|[-*•]\s|\d+[.)]\s|===|SUMMARY:|ISSUE\s+\d|SUSPECT\s+\d)", text):
        return False, "has_headings_or_list"
    if re.search(r"\$\s?\d", text) or W.REF_RE.search(text):
        return False, "has_price_or_ref_id"
    probs, _ = faithfulness.check(text, prompt)
    if probs:
        return False, f"faithfulness:{len(probs)}"
    return True, "ok"


def validate_customer(answer, prompt):
    text = (answer or "").strip()
    w = len(text.split())
    if w < 40 or w > 300:
        return False, f"bad_len ({w}w)"
    if re.search(r"(?m)^\s*(?:#{1,6}\s|===)", text):
        return False, "has_headings"
    if re.search(r"\$\s?\d", text) or W.REF_RE.search(text) or W.TAG_RE.search(text):
        return False, "has_price_or_tag"
    return True, "ok"


def _resolve_model_year(db_path, hint):
    """Resolve canonical (model, year) from vehicle table using a free-text vehicle hint."""
    yr = None
    ym = re.search(r"\b(19[89]\d|20[0-2]\d)\b", hint or "")
    if ym:
        yr = int(ym.group(1))
    low = f" {hint or ''} ".lower()
    mod = None
    try:
        con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        models = [r[0] for r in con.execute("SELECT DISTINCT model FROM vehicle WHERE model IS NOT NULL AND model != ''")]
        con.close()
        models.sort(key=len, reverse=True)
        for m in models:
            if len(m) >= 2 and re.search(rf"(?<![a-z0-9]){re.escape(m.lower())}(?![a-z0-9])", low):
                mod = m
                break
    except Exception:
        pass
    return mod, yr


def safe_kb_ctx(make, model_hint, codes, query_text):
    db_path = os.path.join(KB_DIR, f"{make}.db")
    if not make or not os.path.isfile(db_path):
        return ""
    mod, yr = _resolve_model_year(db_path, model_hint)
    if is_holdout(make, f"{yr or ''} {mod or ''} {model_hint or ''}"):
        return ""
    try:
        ret = Retriever(db_path, model=mod, year=yr)
        try:
            q = " ".join(codes or []) + " " + (query_text or "")
            ctx = ret.context_for(q.strip(), budget=2600)
            return (ctx or "").strip()
        finally:
            ret.db.close()
    except Exception as exc:
        print(f"  [kb_ctx err] {make} ({model_hint}): {exc}", flush=True)
        return ""


def _infer_make_model_year(vehicle_str):
    ym = re.search(r"\b(19[89]\d|20[0-2]\d)\b", vehicle_str or "")
    yr = int(ym.group(1)) if ym else None
    low = (vehicle_str or "").lower()
    mk = ""
    for m in sorted(bdd.ALL_MAKES, key=len, reverse=True):
        if re.search(rf"\b{m.replace('_', '[ _]')}\b", low):
            mk = m
            break
    mod = ""
    if mk:
        dbp = os.path.join(KB_DIR, f"{mk}.db")
        if os.path.isfile(dbp):
            mod, db_yr = _resolve_model_year(dbp, vehicle_str)
            yr = yr or db_yr
    return mk, (mod or ""), yr


def _wide_for_case(make, model, year, codes, syms, telem="", exclude_tid=None, cap=1200):
    try:
        dbp = os.path.join(KB_DIR, f"{make}.db") if make else None
        own_db = dbp if (dbp and os.path.isfile(dbp)) else None
        excl = ((own_db, exclude_tid),) if (own_db and exclude_tid) else ()
        return CM.block(
            KB_DIR, codes or [], "" if codes else (syms or ""),
            embed=None, car_model=model or "", car_year=year,
            exclude_threads=excl, cap=cap, own_db=own_db,
            live=telem or "", tests=True, compact=True,
        ) or ""
    except Exception:
        return ""


_DEBATE_TEACHER_SYS = (
    P.DEEP_SYSTEM
    + "\n[FORMATTING RULE: Use exact plain-text headers 'IDEA:', 'FOR:', 'AGAINST:', 'COST:', 'WHAT SETTLES IT:' "
    "without markdown '#' or '**'. Quote numbers and 'X to Y' ranges verbatim.]"
)
_WILDCARD_TEACHER_SYS = (
    P.DEEP_SYSTEM
    + "\n[FORMATTING RULE: Write exactly 5 numbered items '1. <cause>' followed by 'Clue: ...' and 'Test: ...' "
    "without markdown '#' or '**'. Keep total output strictly under 520 words (concise Clue and Test lines). "
    "Tag uncited details '(not in manual)' and cross-car causes '(across cars: mechanism, N threads)'. "
    "Never invent specs, pins, page citations, first-hand anecdotes, or numerical measurements with units not in the prompt.]"
)
_CHAT_HINT = (
    " Keep strictly under 175 words total (3-6 plain sentences, zero bullets or headings); "
    "quote numbers and 'X to Y' ranges verbatim; never invent specs missing from the provided data."
)


def _chat_teacher_sys(ref_note=""):
    base = P.FAST_SYSTEM + _CHAT_HINT
    return _teacher_sys_with_ref(base, ref_note) if ref_note else base


def _fast_tb():
    return min(512, bdd.TEACHER_THINK_BUDGET) if bdd.TEACHER_THINK_BUDGET > 0 else 0


_NOISY_THREAD_RE = re.compile(
    r"\b(whp|awhp|rwhp|dyno|forged internals|closed deck|build thread|bought .* good deal|"
    r"just bought|parting out|sold my|scrapped|totaled|junkyard bound|lol|meme)\b",
    re.I,
)


def _is_clean_diagnostic_thread(title, fix, syms):
    blob = f"{title or ''} {fix or ''} {syms or ''}"
    if _NOISY_THREAD_RE.search(blob):
        return False
    if not syms or len((fix or "").strip()) < 15:
        return False
    return True


def _extract_case_field(case_text, label):
    m = re.search(rf"(?im)^{re.escape(label)}\s*:\s*(.*)$", case_text or "")
    val = (m.group(1) or "").strip() if m else ""
    return "" if val.lower() in ("(none)", "none") else val


def _teacher_sys_with_ref(base_sys, ref_note):
    if not ref_note:
        return base_sys
    return (
        base_sys
        + "\n\n[INTERNAL GRADING REFERENCE — NEVER quote directly or copy blindly; use ONLY to verify "
        + "physical plausibility while keeping every factual claim, rank, and test grounded STRICTLY in "
        + f"CASE and FSM & KNOWLEDGE DATA in the prompt]: {ref_note[:400]}"
    )


def write_jsonl(path, rows):
    with open(path, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


def load_jsonl(path):
    if not os.path.isfile(path):
        return []
    return [json.loads(l) for l in open(path, encoding="utf-8") if l.strip()]


def build_youtube_pack(teacher, rng, limit=0):
    out_d_p = os.path.join(DATA_DIR, "sft_youtube_deep.jsonl")
    out_f_p = os.path.join(DATA_DIR, "sft_youtube_fast.jsonl")
    if os.path.isfile(out_d_p) and len(load_jsonl(out_d_p)) >= (min(40, limit) if limit else 40):
        print(f"[SKIP] YouTube pack already built ({out_d_p})", flush=True)
        return load_jsonl(out_d_p), load_jsonl(out_f_p)

    conn = sqlite3.connect(f"file:{YT_DB}?mode=ro", uri=True)
    rows = conn.execute(
        "SELECT vid, channel, make, codes, title, caption_path FROM video "
        "WHERE accepted=1 AND caption_path IS NOT NULL AND caption_path != '' ORDER BY vid"
    ).fetchall()
    conn.close()
    if limit:
        rows = rows[:limit]

    deep_out, fast_out = [], []
    print(f"\n=== [1/6] YouTube Master-Tech Transcripts ({len(rows)} videos) ===", flush=True)
    for idx, (vid, ch, make, codes_raw, title, cap_path) in enumerate(rows, 1):
        if not os.path.isfile(cap_path) or is_holdout(make, title):
            continue
        transcript = parse_json3(cap_path)
        if len(transcript) < 400:
            continue

        sys_ext = (
            "Extract a structured automotive diagnostic case from this mechanic video transcript. "
            "Return ONLY valid JSON: vehicle (str), dtcs (list of OBD-II codes or []), symptoms (str), "
            "ruled_out (str), live_data (str), tests_and_findings (4-6 factual sentences summarizing tests, "
            "readings, and confirmed root cause/fix). Never invent values not in the transcript."
        )
        raw = bdd.ollama_chat(
            teacher, sys_ext,
            [{"role": "user", "content": f"Channel: {ch}\nTitle: {title}\nMake: {make} | Codes: {codes_raw}\n\n{transcript}"}],
            temperature=0.1, num_predict=550, num_ctx=8192,
        )
        m = re.search(r"\{.*\}", raw, re.S)
        if not m:
            continue
        try:
            ext = json.loads(m.group(0))
        except Exception:
            continue
        if not ext.get("tests_and_findings"):
            continue

        def _as_str(v, default=""):
            if v is None:
                return default
            if isinstance(v, list):
                return ", ".join(str(x).strip() for x in v if x is not None and str(x).strip()) or default
            if isinstance(v, dict):
                return ", ".join(f"{k}: {val}" for k, val in v.items() if val is not None) or default
            return str(v).strip() or default

        veh = _as_str(ext.get("vehicle"), f"{(make or '').title()} vehicle")
        if is_holdout(make, veh):
            continue
        raw_dtcs = ext.get("dtcs") or []
        if isinstance(raw_dtcs, str):
            raw_dtcs = re.findall(r"[PBCUV][0-3][0-9A-F]{3}", raw_dtcs.upper())
        dtcs = [str(c).upper().strip() for c in raw_dtcs if re.match(r"^[PBCUV][0-3][0-9A-F]{3}$", str(c).upper().strip())]
        syms = _as_str(ext.get("symptoms"), title or "")
        ruled = _as_str(ext.get("ruled_out"), "")
        live_str = _as_str(ext.get("live_data"), "")
        findings = _as_str(ext.get("tests_and_findings"), "")

        kb_ctx = safe_kb_ctx(make, veh, dtcs, syms)
        if not kb_ctx:
            continue
        comm_hint = f"[COMMUNITY REPORTS — Shop Observations ({ch})]\nSymptoms/Context: {syms}."
        full_ctx = f"{kb_ctx}\n\n{comm_hint}".strip()

        case_text = bdd.build_case_text(veh, dtcs, live_str, syms, ruled_out=ruled)
        case_dict = {"dtcs": dtcs, "ruled_out": ruled, "history": "", "vehicle": veh}

        p_deep = P.verdict_pass1_prompt("", case_text, full_ctx, most=3, flagged=False, gate=False)
        ans_d = bdd.ollama_chat(teacher, _teacher_sys_with_ref(P.DEEP_SYSTEM, findings), [{"role": "user", "content": p_deep}], temperature=0.2, num_predict=920, num_ctx=4096)
        ok_d, why_d = bdd.validate_verdict(ans_d, p_deep, case_dict, expect_stop=False)
        if ok_d:
            deep_out.append({
                "source": "youtube_deep", "vid": vid, "make": make,
                "messages": [{"role": "system", "content": P.DEEP_SYSTEM}, {"role": "user", "content": p_deep}, {"role": "assistant", "content": ans_d.strip()}],
            })
            write_jsonl(out_d_p, deep_out)

        q = rng.choice(bdd.CHAT_FOLLOWUPS if dtcs else NOCODE_FOLLOWUPS)
        p_fast = P.chat_prompt(case_text, full_ctx, q)
        ans_f = bdd.ollama_chat(teacher, _chat_teacher_sys(findings), [{"role": "user", "content": p_fast}], temperature=0.25, num_predict=360, num_ctx=4096, think_budget=_fast_tb())
        ok_f, why_f = validate_chat_v2(ans_f, p_fast)
        if ok_f:
            fast_out.append({
                "source": "youtube_fast", "vid": vid, "make": make,
                "messages": [{"role": "system", "content": P.FAST_SYSTEM}, {"role": "user", "content": p_fast}, {"role": "assistant", "content": ans_f.strip()}],
            })
            write_jsonl(out_f_p, fast_out)
        print(f"  [YT {idx}/{len(rows)}] {vid} ({(ch or '')[:18]} | {make}) -> d={why_d} f={why_f}", flush=True)

    write_jsonl(out_d_p, deep_out)
    write_jsonl(out_f_p, fast_out)
    return deep_out, fast_out


def build_nocode_pack(teacher, rng, per_make=7, max_total=0):
    out_d_p = os.path.join(DATA_DIR, "sft_nocode_deep.jsonl")
    out_f_p = os.path.join(DATA_DIR, "sft_nocode_fast.jsonl")
    if os.path.isfile(out_d_p) and len(load_jsonl(out_d_p)) >= (max_total or 80):
        print(f"[SKIP] No-code pack already built ({out_d_p})", flush=True)
        return load_jsonl(out_d_p), load_jsonl(out_f_p)

    deep_out, fast_out = [], []
    print(f"\n=== [2/6] Verified NO-CODE Community Fixes across {len(bdd.ALL_MAKES)} makes ===", flush=True)
    for make in bdd.ALL_MAKES:
        if max_total and len(deep_out) >= max_total and len(fast_out) >= max_total:
            break
        dbp = os.path.join(KB_DIR, f"{make}.db")
        if not os.path.isfile(dbp):
            continue
        conn = sqlite3.connect(f"file:{dbp}?mode=ro", uri=True)
        cands = conn.execute(
            """
            SELECT t.id, t.year, t.model, t.engine, t.title, o.fix, o.component, o.quote
            FROM comm_thread t JOIN comm_outcome o ON o.thread_id = t.id
            WHERE o.op_confirmed = 1 AND o.fix IS NOT NULL AND length(o.fix) > 12
              AND NOT EXISTS (SELECT 1 FROM comm_code cc WHERE cc.thread_id = t.id)
              AND EXISTS (SELECT 1 FROM comm_symptom cs WHERE cs.thread_id = t.id)
            ORDER BY t.score DESC, t.n_replies DESC LIMIT 40
            """
        ).fetchall()
        rng.shuffle(cands)
        got_d = got_f = tried_make = 0
        max_cands = 4 if max_total else 15
        for tid, year, model, engine, title, fix, comp, oq in cands:
            if got_d >= per_make and got_f >= per_make:
                break
            if max_total and len(deep_out) >= max_total and len(fast_out) >= max_total:
                break
            if tried_make >= max_cands:
                break
            if is_holdout(make, f"{year} {model} {title}"):
                continue
            syms = [f"{s[0]} ({s[1]})" if s[1] else s[0] for s in conn.execute("SELECT symptom, condition FROM comm_symptom WHERE thread_id=? LIMIT 5", (tid,)) if s[0]]
            tests = [f"{x[0]} [{x[1] or 'check'}] -> {x[2] or x[3] or ''}".strip() for x in conn.execute("SELECT test, tool, result, status FROM comm_test WHERE thread_id=? LIMIT 4", (tid,)) if x[0]]
            ruled = [r[0] for r in conn.execute("SELECT component FROM comm_ruled_out WHERE thread_id=? LIMIT 4", (tid,)) if r[0]]
            sym_str, ruled_str = "; ".join(syms), ", ".join(ruled)
            if not _is_clean_diagnostic_thread(title, fix, sym_str):
                continue
            veh = " ".join(str(x) for x in (year, make.replace("_", " ").title(), model, engine) if x).strip()
            kb_ctx = safe_kb_ctx(make, f"{year or ''} {model or ''}", [], sym_str)
            if not kb_ctx:
                continue
            tried_make += 1
            wide = _wide_for_case(make, model or "", year, [], sym_str, exclude_tid=tid, cap=1100) if rng.random() < 0.70 else ""
            kb_use = kb_ctx[:1900] if wide else kb_ctx
            comm_lines = ["[COMMUNITY REPORTS — Cross-Car Owner Observations (supporting hints only)]", f"Reported symptoms: {sym_str}"]
            if tests:
                comm_lines.append("Diagnostic checks: " + "; ".join(tests))
            if comp and not _NOISY_THREAD_RE.search(comp):
                comm_lines.append(f"Area reported in similar cases: {comp}")
            full_ctx = f"{kb_use}\n\n" + "\n".join(comm_lines)
            case_text = bdd.build_case_text(veh, [], "", sym_str, ruled_out=ruled_str)
            if wide:
                case_text = f"{case_text}\n{wide}"
            case_dict = {"dtcs": [], "ruled_out": ruled_str, "history": "", "vehicle": veh}
            ref = f"Comp={comp}; Fix={fix}"

            if got_d < per_make and (not max_total or len(deep_out) < max_total):
                p_deep = P.verdict_pass1_prompt("", case_text, full_ctx, most=3, flagged=False, gate=False)
                ans_d = bdd.ollama_chat(teacher, _teacher_sys_with_ref(P.DEEP_SYSTEM, ref), [{"role": "user", "content": p_deep}], temperature=0.2, num_predict=920, num_ctx=4096)
                ok_d, why_d = bdd.validate_verdict(ans_d, p_deep, case_dict, expect_stop=False)
                if ok_d:
                    deep_out.append({
                        "source": "nocode_deep", "make": make, "tid": tid,
                        "messages": [{"role": "system", "content": P.DEEP_SYSTEM}, {"role": "user", "content": p_deep}, {"role": "assistant", "content": ans_d.strip()}],
                    })
                    got_d += 1
                    if len(deep_out) % 10 == 0:
                        write_jsonl(out_d_p, deep_out)
                elif max_total:
                    print(f"  [NC deep skip] {make}/{tid}: {why_d}", flush=True)
            if got_f < per_make and (not max_total or len(fast_out) < max_total):
                p_fast = P.chat_prompt(case_text, full_ctx, rng.choice(NOCODE_FOLLOWUPS))
                ans_f = bdd.ollama_chat(teacher, _chat_teacher_sys(ref), [{"role": "user", "content": p_fast}], temperature=0.25, num_predict=360, num_ctx=4096, think_budget=_fast_tb())
                ok_f, why_f = validate_chat_v2(ans_f, p_fast)
                if ok_f:
                    fast_out.append({
                        "source": "nocode_fast", "make": make, "tid": tid,
                        "messages": [{"role": "system", "content": P.FAST_SYSTEM}, {"role": "user", "content": p_fast}, {"role": "assistant", "content": ans_f.strip()}],
                    })
                    got_f += 1
                    if len(fast_out) % 10 == 0:
                        write_jsonl(out_f_p, fast_out)
                elif max_total:
                    print(f"  [NC fast skip] {make}/{tid}: {why_f}", flush=True)
        conn.close()
        print(f"  [NO-CODE {make:14s}] d={got_d} f={got_f}", flush=True)

    write_jsonl(out_d_p, deep_out)
    write_jsonl(out_f_p, fast_out)
    return deep_out, fast_out


def build_stackexchange_pack(teacher, rng, target_d=120, target_f=150):
    out_d_p = os.path.join(DATA_DIR, "sft_se_deep.jsonl")
    out_f_p = os.path.join(DATA_DIR, "sft_se_fast.jsonl")
    if os.path.isfile(out_d_p) and len(load_jsonl(out_d_p)) >= min(60, target_d):
        print(f"[SKIP] StackExchange pack already built ({out_d_p})", flush=True)
        return load_jsonl(out_d_p), load_jsonl(out_f_p)

    conn = sqlite3.connect(f"file:{SE_DB}?mode=ro", uri=True)
    rows = conn.execute(
        "SELECT q.id, a.score, q.tags, q.title, q.body, a.body FROM q JOIN a ON q.accepted = a.id WHERE a.score >= 3 ORDER BY a.score DESC"
    ).fetchall()
    conn.close()

    cands = []
    for qid, score, tags, title, qb, ab in rows:
        tc = (title or "").strip()
        if not tc or SE_TRIVIA_RE.match(tc) or not (set((tags or "").lower().split()) & SE_DIAG_TAGS):
            continue
        q_t, a_t = strip_html(qb), strip_html(ab)
        if len(q_t) < 80 or len(a_t) < 120 or is_holdout("", f"{tc} {q_t}"):
            continue
        if not SE_SYMPTOM_RE.search(f"{tc} {q_t[:400]}"):
            continue
        cands.append((qid, score, tags or "", tc, q_t[:1100], a_t[:1500]))

    pool = cands[:550]
    rng.shuffle(pool)
    deep_out, fast_out = [], []
    print(f"\n=== [3/6] Diagnostic Mechanics StackExchange (candidates={len(cands)}) ===", flush=True)
    for idx, (qid, score, tags, title, qb, ab) in enumerate(pool, 1):
        if len(deep_out) >= target_d and len(fast_out) >= target_f:
            break
        dtcs = sorted(set(re.findall(r"\b[PBCUV][0-3][0-9A-F]{3}\b", f"{title} {qb}".upper())))[:4]
        case_text = bdd.build_case_text("Vehicle described in owner notes", dtcs, "", f"{title}. {qb[:460]}")
        mk_hit = next((m for m in bdd.ALL_MAKES if re.search(rf"\b{m.replace('_', '[ _]')}\b", f"{title} {qb}", re.I)), "")
        kb_ctx = safe_kb_ctx(mk_hit, f"{title} {qb[:180]}", dtcs, title) if mk_hit else ""
        se_note = f"[COMMUNITY REPORTS — Peer Diagnostic Discussion ({tags}, +{score})]\n{ab[:1100]}"
        ctx = f"{kb_ctx}\n\n{se_note}".strip() if kb_ctx else se_note
        case_dict = {"dtcs": dtcs, "ruled_out": "", "history": "", "vehicle": "Vehicle described in owner notes"}

        if len(deep_out) < target_d:
            p_d = P.verdict_pass1_prompt("", case_text, ctx, most=3, flagged=False, gate=False)
            ans_d = bdd.ollama_chat(teacher, P.DEEP_SYSTEM, [{"role": "user", "content": p_d}], temperature=0.2, num_predict=920, num_ctx=4096)
            ok_d, _ = bdd.validate_verdict(ans_d, p_d, case_dict, expect_stop=False)
            if ok_d:
                deep_out.append({
                    "source": "se_deep", "qid": qid,
                    "messages": [{"role": "system", "content": P.DEEP_SYSTEM}, {"role": "user", "content": p_d}, {"role": "assistant", "content": ans_d.strip()}],
                })
                if len(deep_out) % 10 == 0:
                    write_jsonl(out_d_p, deep_out)
        if len(fast_out) < target_f:
            p_f = P.chat_prompt(case_text, ctx, rng.choice(bdd.CHAT_FOLLOWUPS if dtcs else NOCODE_FOLLOWUPS))
            ans_f = bdd.ollama_chat(teacher, _chat_teacher_sys(), [{"role": "user", "content": p_f}], temperature=0.25, num_predict=360, num_ctx=4096, think_budget=_fast_tb())
            ok_f, _ = validate_chat_v2(ans_f, p_f)
            if ok_f:
                fast_out.append({
                    "source": "se_fast", "qid": qid,
                    "messages": [{"role": "system", "content": P.FAST_SYSTEM}, {"role": "user", "content": p_f}, {"role": "assistant", "content": ans_f.strip()}],
                })
                if len(fast_out) % 10 == 0:
                    write_jsonl(out_f_p, fast_out)
        if idx % 25 == 0:
            print(f"  [SE {idx}/{len(pool)}] d={len(deep_out)}/{target_d} f={len(fast_out)}/{target_f}", flush=True)

    write_jsonl(out_d_p, deep_out)
    write_jsonl(out_f_p, fast_out)
    return deep_out, fast_out


def build_debate_wildcard_handoff_pack(teacher, rng, v1_deep, target_debate=120, target_wild=120, target_steps=100, target_handoff=50):
    out_p = os.path.join(DATA_DIR, "sft_modes_deep.jsonl")
    if os.path.isfile(out_p) and len(load_jsonl(out_p)) >= min(200, max(1, target_debate + target_wild)):
        print(f"[SKIP] Debate/Wildcard/Steps/Handoff pack already built ({out_p})", flush=True)
        return load_jsonl(out_p)

    cases = []
    for r in v1_deep:
        meta = r.get("meta") or {}
        if meta.get("task") in ("needs_more_data", "verdict_pass2"):
            continue
        u = r["messages"][1]["content"]
        a_txt = (r["messages"][2]["content"] or "").strip() if len(r["messages"]) >= 3 else ""
        if "DATA CHECK" in u or "NEEDS MORE DATA" in a_txt or "COOLANT_TEMP=-40" in u or "ECT -40 C" in u:
            continue
        m = re.search(r"CASE:\n(.*?)\n\nFSM DATA:\n(.*?)\n\n(?:Write a ranked|YOUR FIRST-PASS)", u, re.S)
        if m:
            cases.append((m.group(1).strip(), m.group(2).strip(), a_txt))
    rng.shuffle(cases)
    out = []
    n_deb = n_wild = n_steps = n_hand = 0

    print(f"\n=== [4/6] Building /debate, /wildcard, verdict_steps & Pass-2 handoffs (pool={len(cases)}) ===", flush=True)
    for idx, (case_text, ctx, plan1_ref) in enumerate(cases, 1):
        if n_deb >= target_debate and n_wild >= target_wild and n_steps >= target_steps and n_hand >= target_handoff:
            break
        ruled_in = _extract_case_field(case_text, "Verified good / ruled out")
        hist_in = _extract_case_field(case_text, "History")
        veh_in = _extract_case_field(case_text, "Vehicle")
        dtcs = re.findall(r"\b[PBCUV][0-3][0-9A-F]{3}\b", case_text.upper())
        case_dict = {"dtcs": dtcs, "ruled_out": ruled_in, "history": hist_in, "vehicle": veh_in}
        wide = ""
        if getattr(P, "WIDE_TAG", "[ACROSS ALL CARS") not in case_text and rng.random() < 0.70:
            mk, mod, yr = _infer_make_model_year(veh_in)
            wide = _wide_for_case(
                mk, mod, yr, dtcs,
                _extract_case_field(case_text, "Symptoms"),
                telem=_extract_case_field(case_text, "Live data"),
                cap=1100,
            )
        case_use = f"{case_text}\n{wide}" if wide else case_text
        ctx_use = ctx[:2200] if wide else ctx

        deb_ans = ""
        if n_deb < target_debate:
            q = rng.choice(DEBATE_QUESTIONS)
            p_deb = P.debate_prompt(case_use, ctx_use, q or "What is causing the symptoms in this case?", asked=bool(q))
            ans = bdd.ollama_chat(teacher, _DEBATE_TEACHER_SYS, [{"role": "user", "content": p_deb}], temperature=0.25, num_predict=750, num_ctx=4096)
            ok, _ = validate_debate(ans, p_deb)
            if ok:
                deb_ans = ans.strip()
                out.append({
                    "source": "debate",
                    "messages": [{"role": "system", "content": P.DEEP_SYSTEM}, {"role": "user", "content": p_deb}, {"role": "assistant", "content": deb_ans}],
                })
                n_deb += 1

        wild_ans = ""
        if n_wild < target_wild:
            p_wild = P.wildcard_prompt(case_use, ctx_use, "What else could this be?")
            ans = bdd.ollama_chat(teacher, _WILDCARD_TEACHER_SYS, [{"role": "user", "content": p_wild}], temperature=0.45, num_predict=820, num_ctx=4096)
            ok, _ = validate_wildcard(ans, p_wild)
            if ok:
                wild_ans = ans.strip()
                out.append({
                    "source": "wildcard",
                    "messages": [{"role": "system", "content": P.DEEP_SYSTEM}, {"role": "user", "content": p_wild}, {"role": "assistant", "content": wild_ans}],
                })
                n_wild += 1

        if n_hand < target_handoff and (deb_ans or wild_ans) and plan1_ref:
            op_parts = []
            if deb_ans:
                op_parts.append("Saved debate (competing explanations weighed, unresolved): " + deb_ans[:900])
            if wild_ans:
                op_parts.append("Saved wildcard ideas (long shots the mechanic wanted kept): " + wild_ans[:900])
            opinions = "\n".join(op_parts)
            fmt = P.verdict_format_block(maint=False)
            p_h = P.verdict_pass2_prompt("", case_use, ctx_use[:2600], plan1_ref, opinions, fmt)
            ans_h = bdd.ollama_chat(teacher, P.DEEP_SYSTEM, [{"role": "user", "content": p_h}], temperature=0.15, num_predict=920, num_ctx=4096)
            ok_h, _ = bdd.validate_verdict(ans_h, p_h, case_dict, expect_stop=False, expect_opinion=True)
            if ok_h:
                out.append({
                    "source": "verdict_handoff",
                    "messages": [{"role": "system", "content": P.DEEP_SYSTEM}, {"role": "user", "content": p_h}, {"role": "assistant", "content": ans_h.strip()}],
                })
                n_hand += 1

        if n_steps < target_steps:
            p_cand = VS.candidates_prompt("", case_text, ctx)
            ans_c = bdd.ollama_chat(teacher, P.DEEP_SYSTEM, [{"role": "user", "content": p_cand}], temperature=0.1, num_predict=350, num_ctx=4096)
            cands = VS.parse_candidates(ans_c)
            if len(cands) >= 2 and not faithfulness.check(ans_c, p_cand)[0]:
                out.append({
                    "source": "verdict_steps_cand",
                    "messages": [{"role": "system", "content": P.DEEP_SYSTEM}, {"role": "user", "content": p_cand}, {"role": "assistant", "content": ans_c.strip()}],
                })
                checked = []
                for c_item in cands[:2]:
                    p_chk = VS.check_prompt("", case_text, ctx, c_item)
                    ans_chk = bdd.ollama_chat(teacher, P.DEEP_SYSTEM, [{"role": "user", "content": p_chk}], temperature=0.1, num_predict=260, num_ctx=4096)
                    parsed = VS.parse_check(ans_chk)
                    if parsed.get("parsed") and not faithfulness.check(ans_chk, p_chk)[0]:
                        c_upd = dict(c_item)
                        c_upd.update(parsed)
                        checked.append(c_upd)
                        if len(checked) == 1:
                            out.append({
                                "source": "verdict_steps_check",
                                "messages": [{"role": "system", "content": P.DEEP_SYSTEM}, {"role": "user", "content": p_chk}, {"role": "assistant", "content": ans_chk.strip()}],
                            })
                if checked:
                    ranked = VS.rank(VS.case_against(checked, {"ruled_out": ruled_in, "history": hist_in}))
                    p_w = VS.write_prompt("", case_text, ctx, ranked, P.verdict_format_block(maint=False), most=3)
                    ans_w = bdd.ollama_chat(teacher, P.DEEP_SYSTEM, [{"role": "user", "content": p_w}], temperature=0.15, num_predict=920, num_ctx=4096)
                    if bdd.validate_verdict(ans_w, p_w, case_dict, expect_stop=False)[0]:
                        out.append({
                            "source": "verdict_steps_write",
                            "messages": [{"role": "system", "content": P.DEEP_SYSTEM}, {"role": "user", "content": p_w}, {"role": "assistant", "content": ans_w.strip()}],
                        })
                n_steps += 1

        if idx % 10 == 0 and out:
            write_jsonl(out_p, out)
        if idx % 20 == 0:
            print(f"  [MODES {idx}/{len(cases)}] debate={n_deb}/{target_debate} wild={n_wild}/{target_wild} steps={n_steps}/{target_steps} handoff={n_hand}/{target_handoff}", flush=True)

    write_jsonl(out_p, out)
    return out


def build_sop_pack(teacher, rng, target_sop=90):
    out_p = os.path.join(DATA_DIR, "sft_sop_deep.jsonl")
    if os.path.isfile(out_p) and len(load_jsonl(out_p)) >= min(50, target_sop):
        print(f"[SKIP] SOP pack already built ({out_p})", flush=True)
        return load_jsonl(out_p)

    jobs = [
        "replace thermostat", "replace ignition coil", "replace spark plugs", "replace alternator",
        "replace mass air flow sensor", "replace oxygen sensor", "replace starter motor",
        "replace water pump", "replace valve cover gasket", "replace intake manifold gasket",
        "replace wheel hub bearing", "replace front brake pads and rotors", "replace PCV valve",
        "replace crankshaft position sensor", "replace camshaft position sensor", "replace fuel pump",
    ]
    out = []
    print(f"\n=== [5/6] Building SOP / Repair Procedures grounded in CHARM SPECS (target={target_sop}) ===", flush=True)
    makes = list(bdd.ALL_MAKES)
    rng.shuffle(makes)
    for make in makes:
        if len(out) >= target_sop:
            break
        dbp = os.path.join(KB_DIR, f"{make}.db")
        if not os.path.isfile(dbp):
            continue
        try:
            con_v = sqlite3.connect(f"file:{dbp}?mode=ro", uri=True)
            vrows = [
                r for r in con_v.execute(
                    "SELECT model, year FROM vehicle WHERE model IS NOT NULL AND model != '' "
                    "AND year BETWEEN 1998 AND 2016 ORDER BY random()"
                )
                if not is_holdout(make, f"{r[1]} {r[0]}")
            ]
            con_v.close()
            mod, yr = (vrows[0][0], vrows[0][1]) if vrows else (None, None)
            ret = Retriever(dbp, model=mod, year=yr)
        except Exception:
            continue
        try:
            rng.shuffle(jobs)
            got_m = 0
            car_tag = f"{yr or ''} {make.replace('_',' ').title()} {mod or ''}".strip()
            for job in jobs:
                if got_m >= 4 or len(out) >= target_sop:
                    break
                hits = ret.search_fsm(f"{job} removal installation", k=3, chars=900) if hasattr(ret, "search_fsm") else []
                if not hits:
                    continue
                fsm_texts = [h[:900] for h in hits[:3] if isinstance(h, str) and not is_holdout(make, h)]
                if not fsm_texts:
                    continue
                specs = (ret.specs(job, limit=12) if hasattr(ret, "specs") else [])[:10]
                p_sop = P.sop_prompt(f"{car_tag} — {job}", fsm_texts, specs)
                ans = bdd.ollama_chat(teacher, P.DEEP_SYSTEM, [{"role": "user", "content": p_sop}], temperature=0.15, num_predict=920, num_ctx=4096)
                ok, _ = validate_sop(ans, p_sop)
                if ok:
                    out.append({
                        "source": "sop", "make": make, "job": job,
                        "messages": [{"role": "system", "content": P.DEEP_SYSTEM}, {"role": "user", "content": p_sop}, {"role": "assistant", "content": ans.strip()}],
                    })
                    got_m += 1
                    if len(out) % 10 == 0:
                        write_jsonl(out_p, out)
        finally:
            ret.db.close()
        print(f"  [SOP {make:14s}] total={len(out)}/{target_sop}", flush=True)

    write_jsonl(out_p, out)
    return out


FIELD_QUICK_QUESTIONS = [
    "Can I safely drive 20 miles home with a flashing check engine light, or am I going to melt the catalytic converter?",
    "I smell sweet maple syrup inside the cab whenever I turn on the defrost and the windshield fogs up — heater core or just a hose?",
    "Is 13.4 volts at idle with the headlights and AC on normal, or is my alternator dying?",
    "What happens if I unplug the MAF sensor while the engine is idling and it suddenly runs smoother — does that prove the MAF is bad?",
    "My battery reads 12.1V sitting overnight and 14.3V running — is that a weak battery or a parasitic draw?",
    "What does white sweet-smelling exhaust smoke on warm idle vs brief condensation puff on a cold morning mean?",
    "If my short-term and long-term fuel trims are +18% at idle but drop right down to +2% at 2500 RPM, what does that prove?",
    "If fuel trims are +15% at idle AND climb even higher to +22% at 2500 RPM under load, is that a vacuum leak or fuel delivery?",
    "Can I pull the fuel pump fuse and crank the engine to clear a flooded cylinder without hurting anything?",
    "How do I do a quick voltage-drop test on a starter circuit with a regular multimeter?",
    "Why would a brand-new ignition coil still misfire on cylinder 2 right after I swapped it in?",
    "My brake pedal feels spongy after bleeding, and slowly sinks to the floor at a red light — air in the lines or bad master cylinder?",
    "There is a loud metallic screech only on cold startup for 5 seconds that goes away when I rev it — belt, tensioner, or starter?",
    "How urgent is a torn outer CV axle boot if it is not clicking on turns yet?",
    "What does a rhythmic thumping noise that gets faster with road speed (not engine RPM) and louder when turning left point to?",
    "What does a loud clunk when shifting from Drive to Reverse or letting off the gas point to?",
    "Can a bad thermostat stuck open cause poor fuel economy and a P0128 code even if the car never overheats?",
    "Why does my AC blow ice cold on the highway but turns warm sitting at a red light?",
    "If I see oil pooled inside the spark plug tubes when pulling the coils, what failed and can that cause a misfire?",
    "What does it mean if the radiator upper hose is scalding hot, the lower hose is ice cold, and the temp gauge is climbing?",
    "How do I tell if a high-pitched whine under the hood is a power steering pump, alternator bearing, or idler pulley using a quick check?",
    "Will disconnecting the battery to clear codes erase useful freeze-frame and fuel-trim data before I diagnose it?",
    "My car cranks strong and fast, has spark, and fires for 2 seconds on brake cleaner sprayed into the intake — what did I just prove?",
    "Why would a car stall only after 20 minutes of driving when fully warm, then restart fine after sitting 30 minutes?",
    "What is the difference between a P0300 random misfire and a single-cylinder P0303 misfire in terms of where to look first?",
    "Can a clogged PCV valve or torn PCV diaphragm cause a lean code, rough idle, and a whistling sound at the oil cap?",
    "How can I tell if an intermittent no-crank is a bad starter solenoid, neutral safety switch, or weak battery ground?",
    "What does dark brown gritty transmission fluid that smells burnt tell me before I decide on a flush vs drain-and-fill?",
    "If my O2 sensor Bank 1 Sensor 2 is mirroring the exact fast waveform of Sensor 1, what does that mean for the cat?",
    "Can an exhaust leak BEFORE the upstream O2 sensor trick the ECU into dumping extra fuel and throwing a lean code?",
    "What does it mean when the coolant overflow tank bubbles steadily while idling with the radiator cap off?",
    "My car pulls hard to the right only when braking, not while coasting — stuck caliper or alignment?",
    "Why would my steering wheel shake at 65 mph on smooth highway even after brand-new brake pads?",
    "If the heater only blows warm air when I rev the engine above 2000 RPM and goes cold at idle, what is going on?",
    "Can a weak fuel pump cause stalling only when the gas tank drops below a quarter tank?",
    "How do I check for a parasitic battery draw using a multimeter without blowing the meter's fuse?",
    "What does it mean if compression is low on two adjacent cylinders (like cylinders 2 and 3) right next to each other?",
    "Why does a wet compression test (adding a teaspoon of oil into the cylinder) tell you rings vs valves?",
    "Can a bad coolant temperature sensor reading -40°F on live data cause hard hot-starts and rich black smoke?",
    "If my ABS, traction control, and brake lights all came on together right after hitting a pothole, where do I look first?",
    "Is it safe to drive a car with a rhythmic knock from the bottom end that gets louder under throttle?",
    "Why would my car hesitate and stumble ONLY in heavy rain or after going through a deep puddle?",
    "What does a sulfurous rotten-egg smell from the exhaust under hard acceleration mean?",
    "If I swap the cylinder 1 and cylinder 3 ignition coils and P0301 stays on cylinder 1, what did I just rule out and what's next?",
    "Can a dirty throttle body cause a hunting/surging idle right after the battery was disconnected?",
    "What does a clicking sound from under the dash when turning the key with bright headlights tell you?",
    "How do I check if a catalytic converter is physically plugged without cutting the exhaust pipe?",
    "Why would an engine burn oil with blue smoke ONLY on morning cold startup and clear up after 10 seconds?",
    "What's the quickest way to tell if a coolant leak is from the water pump weep hole vs a radiator hose?",
    "If my scan tool shows 0 RPM while cranking the engine, what sensor circuit just became suspect #1?",
]

CURVEBALL_PIVOTS = [
    "Hold on, ignore the main code for a second — I just noticed the battery terminals are crusty and voltage drops to 11.8V at idle with headlights on. Should I fix that first?",
    "Wait, can I safely drive this 15 miles home right now or should I tow it?",
    "What if I swap the suspected coil or relay with a matching neighbor — what will that prove?",
    "Quick sanity check: if I smell raw fuel near the exhaust tailpipe while it's stumbling, does that change our first test?",
    "Before I spend a dime on parts, what's the single 2-minute driveway check with zero special tools?",
    "Customer just told me this started right after a shop changed the oil and air filter yesterday — where do I look first?",
]


def build_field_curveballs_pack(teacher, rng, v1_fast, target_q=50, target_pivots=35):
    out_p = os.path.join(DATA_DIR, "sft_field_fast.jsonl")
    if os.path.isfile(out_p) and len(load_jsonl(out_p)) >= min(60, max(1, target_q + target_pivots)):
        print(f"[SKIP] Field curveballs pack already built ({out_p})", flush=True)
        return load_jsonl(out_p)

    out = []
    print(f"\n=== [5b/6] Building Free-Form /q & Driveway Field Curveballs (target={target_q + target_pivots}) ===", flush=True)
    qs = list(FIELD_QUICK_QUESTIONS)
    rng.shuffle(qs)
    for idx, q in enumerate(qs[:target_q], 1):
        p = P.quick_question_prompt(q)
        ans = bdd.ollama_chat(teacher, _chat_teacher_sys(), [{"role": "user", "content": p}], temperature=0.25, num_predict=360, num_ctx=4096, think_budget=_fast_tb())
        ok, _ = validate_chat_v2(ans, p)
        if ok:
            out.append({
                "source": "field_quick_q",
                "messages": [{"role": "system", "content": P.FAST_SYSTEM}, {"role": "user", "content": p}, {"role": "assistant", "content": ans.strip()}],
            })
        if idx % 15 == 0:
            print(f"  [/q {idx}/{target_q}] kept={len(out)}", flush=True)

    pool = list(v1_fast)
    rng.shuffle(pool)
    got_p = 0
    for r in pool:
        if got_p >= target_pivots:
            break
        u = r["messages"][1]["content"]
        m = re.search(r"CASE:\n(.*?)\n\nFSM DATA[^\n]*:\n(.*?)\n\n(?:CONVERSATION|Mechanic:)", u, re.S)
        if not m:
            continue
        case_text, ctx = m.group(1).strip(), m.group(2).strip()
        q = rng.choice(CURVEBALL_PIVOTS)
        p = P.chat_prompt(case_text, ctx, q)
        ans = bdd.ollama_chat(teacher, _chat_teacher_sys(), [{"role": "user", "content": p}], temperature=0.25, num_predict=360, num_ctx=4096, think_budget=_fast_tb())
        ok, _ = validate_chat_v2(ans, p)
        if ok:
            out.append({
                "source": "field_curveball_pivot",
                "messages": [{"role": "system", "content": P.FAST_SYSTEM}, {"role": "user", "content": p}, {"role": "assistant", "content": ans.strip()}],
            })
            got_p += 1
            if len(out) % 10 == 0:
                write_jsonl(out_p, out)
    print(f"  [FIELD CURVEBALLS] total={len(out)} (quick_q={len(out)-got_p}, pivots={got_p})", flush=True)
    write_jsonl(out_p, out)
    return out


def _is_inverted_rich_row(r):
    ms = r.get("messages") or []
    if len(ms) < 3:
        return False
    u = ms[1].get("content") or ""
    a = (ms[2].get("content") or "").lower()
    has_neg_trim = bool(re.search(r"(?:LONG_FUEL_TRIM_1|SHORT_FUEL_TRIM_1|LTFT1|STFT1)[= ]-\d", u))
    if has_neg_trim and ("vacuum leak" in a or re.search(r"\bsees lean\b|\blean condition\b|\bunmetered air\b", a)):
        return True
    return False


def _dedup_cards(ctx_t):
    parts = [p.strip() for p in (ctx_t or "").split("\n\n") if p.strip()]
    seen, kept = set(), []
    for p in parts:
        sig = p[:160]
        if p.startswith("[DIAGNOSTIC CARD") and sig in seen:
            continue
        seen.add(sig)
        kept.append(p)
    return "\n\n".join(kept)


def reformat_v1_deep(rows):
    """Upgrade existing sft_deep system and user prompt wrappers to app/ui/prompts.py and purge inverted rich_idle rows."""
    out, purged = [], 0
    for r in rows:
        if _is_inverted_rich_row(r):
            purged += 1
            continue
        m = [dict(x) for x in r["messages"]]
        if len(m) < 3:
            continue
        m[0]["content"] = P.DEEP_SYSTEM
        u = m[1]["content"]
        m1 = re.match(r"(?s)^(.*?)CASE:\n(.*?)\n\nFSM DATA:\n(.*?)\n\nWrite a ranked work plan for this car\.(.*)$", u)
        if m1:
            top, case_t, ctx_t, tail = m1.group(1), m1.group(2), _dedup_cards(m1.group(3)), m1.group(4)
            flagged = top.startswith("DATA CHECK")
            gate = "NEEDS MORE DATA:" in tail
            maint = "=== ALSO DO: maintenance ===" in tail
            m[1]["content"] = P.verdict_pass1_prompt(top, case_t, ctx_t, most=3, flagged=flagged, gate=gate, maint=maint)
        else:
            m2 = re.match(
                r"(?s)^(.*?)CASE:\n(.*?)\n\nFSM DATA \(the pages your first pass used\):\n(.*?)\n\n"
                r"YOUR FIRST-PASS PLAN .*?:\n(.*?)\n\nOPINIONS LEFT OUT OF THE FIRST PASS .*?:\n(.*?)\n\nFor each opinion",
                u,
            )
            if m2:
                top, case_t, ctx_t, plan1, ops = m2.group(1), m2.group(2), _dedup_cards(m2.group(3)), m2.group(4), m2.group(5)
                fmt = P.verdict_format_block(maint="=== ALSO DO: maintenance ===" in u)
                m[1]["content"] = P.verdict_pass2_prompt(top, case_t, ctx_t, plan1, ops, fmt)
            else:
                m[1]["content"] = u.replace("Keep each issue under 120 words.", "Keep each issue under 130 words.")
        nr = dict(r)
        nr["messages"] = m
        out.append(nr)
    if purged:
        print(f"  [reformat_v1_deep] Purged {purged} inverted-physics rich_idle rows", flush=True)
    return out


def reformat_v1_fast(rows):
    """Upgrade existing sft_fast system and user prompt wrappers to deduplicated prompts.chat_prompt() and purge inverted rows."""
    out, purged = [], 0
    for r in rows:
        if _is_inverted_rich_row(r):
            purged += 1
            continue
        m = [dict(x) for x in r["messages"]]
        if len(m) < 3:
            continue
        m[0]["content"] = P.FAST_SYSTEM
        u = m[1]["content"]
        mf = re.match(r"(?s)^(.*?)CASE:\n(.*?)\n\nFSM DATA[^\n]*:\n(.*?)\n\n(?:CONVERSATION SO FAR:\n(.*?)\n\n)?Mechanic:\s*(.*?)\n\(", u)
        if mf:
            dc = mf.group(1).strip()
            case_t, ctx_t = mf.group(2).strip(), _dedup_cards(mf.group(3).strip())
            hist = [ln for ln in (mf.group(4) or "").splitlines() if ln.strip()]
            msg = mf.group(5).strip()
            m[1]["content"] = P.chat_prompt(case_t, ctx_t, msg, hist_lines=hist or None, dc=dc)
        nr = dict(r)
        nr["messages"] = m
        out.append(nr)
    if purged:
        print(f"  [reformat_v1_fast] Purged {purged} inverted-physics rich_idle rows", flush=True)
    return out


TESTDRIVE_PATTERNS = [
    ("vacuum_leak", ["P0171"], "rough idle; hissing noise under hood; clears up on highway",
     [(0, "", "RPM 1150 | SPEED 0 km/h | LOAD 34 % | ECT 32 C | STFT1 12.0 % | LTFT1 14.5 % | MAF 4.1 g/s | MAP 46 kPa | VOLTS 14.2 V"),
      (180, "P0171", "RPM 740 | SPEED 0 km/h | LOAD 24 % | ECT 88 C | STFT1 9.8 % | LTFT1 15.2 % | MAF 2.3 g/s | MAP 42 kPa | VOLTS 14.1 V"),
      (360, "P0171", "RPM 750 | SPEED 0 km/h | LOAD 25 % | ECT 90 C | STFT1 10.5 % | LTFT1 15.6 % | MAF 2.2 g/s | MAP 43 kPa | VOLTS 14.1 V"),
      (540, "P0171", "RPM 2150 | SPEED 88 km/h | LOAD 42 % | ECT 90 C | STFT1 -1.2 % | LTFT1 4.8 % | MAF 16.5 g/s | MAP 52 kPa | VOLTS 14.1 V"),
      (720, "P0171", "RPM 2300 | SPEED 96 km/h | LOAD 45 % | ECT 91 C | STFT1 -0.8 % | LTFT1 3.9 % | MAF 18.2 g/s | MAP 55 kPa | VOLTS 14.1 V"),
      (900, "P0171", "RPM 3900 | SPEED 105 km/h | LOAD 82 % | ECT 92 C | STFT1 0.5 % | LTFT1 2.1 % | MAF 52.0 g/s | MAP 91 kPa | VOLTS 14.0 V")],
     "Idle fuel trims are heavily positive (+25% total) under high manifold vacuum, then collapse to normal (+3%) at cruise and high load—classic unmetered air / vacuum leak downstream of the MAF."),
    ("weak_fuel_pump", ["P0171", "P0300"], "hesitates and bucks merging onto highway; idles fine",
     [(0, "", "RPM 760 | SPEED 0 km/h | LOAD 22 % | ECT 86 C | STFT1 1.2 % | LTFT1 2.4 % | MAF 3.1 g/s | MAP 33 kPa | VOLTS 14.2 V"),
      (200, "", "RPM 750 | SPEED 0 km/h | LOAD 23 % | ECT 89 C | STFT1 0.8 % | LTFT1 2.8 % | MAF 3.0 g/s | MAP 32 kPa | VOLTS 14.2 V"),
      (420, "P0171", "RPM 2200 | SPEED 92 km/h | LOAD 46 % | ECT 90 C | STFT1 8.6 % | LTFT1 7.9 % | MAF 17.4 g/s | MAP 54 kPa | VOLTS 14.1 V"),
      (640, "P0171 P0300", "RPM 3800 | SPEED 108 km/h | LOAD 84 % | ECT 92 C | STFT1 15.4 % | LTFT1 11.8 % | MAF 49.5 g/s | MAP 93 kPa | VOLTS 14.1 V"),
      (840, "P0171 P0300", "RPM 4100 | SPEED 112 km/h | LOAD 88 % | ECT 93 C | STFT1 17.1 % | LTFT1 12.4 % | MAF 54.2 g/s | MAP 95 kPa | VOLTS 14.0 V")],
     "Trims are completely normal at idle (+3.6%) but climb severely as fuel demand rises (+16.5% cruise, +29.5% under high load with P0300)—classic fuel delivery starvation (weak fuel pump, restricted filter, or failing regulator)."),
    ("skewed_maf", ["P0171", "P0174"], "sluggish acceleration; lean codes on both banks",
     [(0, "", "RPM 740 | SPEED 0 km/h | LOAD 21 % | ECT 88 C | STFT1 2.1 % | LTFT1 3.0 % | MAF 2.8 g/s | MAP 33 kPa | VOLTS 14.2 V"),
      (240, "P0171", "RPM 2100 | SPEED 85 km/h | LOAD 44 % | ECT 90 C | STFT1 6.8 % | LTFT1 8.9 % | MAF 11.2 g/s | MAP 55 kPa | VOLTS 14.1 V"),
      (480, "P0171 P0174", "RPM 2400 | SPEED 98 km/h | LOAD 49 % | ECT 90 C | STFT1 8.4 % | LTFT1 9.7 % | MAF 12.8 g/s | MAP 59 kPa | VOLTS 14.1 V"),
      (720, "P0171 P0174", "RPM 4200 | SPEED 110 km/h | LOAD 85 % | ECT 91 C | STFT1 11.5 % | LTFT1 10.8 % | MAF 26.4 g/s | MAP 92 kPa | VOLTS 14.1 V")],
     "Both banks go progressively leaner with higher airflow while MAF g/s stays abnormally low at high load—points to a contaminated/skewed MAF sensor (or fuel delivery; volumetric efficiency / fuel pressure test separates them)."),
    ("leaking_injector_rich", ["P0172"], "rough idle; fuel smell at tailpipe; hard hot restart",
     [(0, "P0172", "RPM 720 | SPEED 0 km/h | LOAD 24 % | ECT 88 C | STFT1 -10.4 % | LTFT1 -11.8 % | MAF 3.4 g/s | MAP 34 kPa | VOLTS 14.1 V"),
      (220, "P0172", "RPM 710 | SPEED 0 km/h | LOAD 25 % | ECT 90 C | STFT1 -9.6 % | LTFT1 -12.2 % | MAF 3.3 g/s | MAP 34 kPa | VOLTS 14.1 V"),
      (480, "P0172", "RPM 2200 | SPEED 90 km/h | LOAD 43 % | ECT 90 C | STFT1 -1.5 % | LTFT1 -3.2 % | MAF 17.1 g/s | MAP 52 kPa | VOLTS 14.2 V"),
      (720, "P0172", "RPM 3700 | SPEED 104 km/h | LOAD 79 % | ECT 91 C | STFT1 0.2 % | LTFT1 -1.8 % | MAF 48.0 g/s | MAP 89 kPa | VOLTS 14.1 V")],
     "Severely negative trims at idle (-22% pulling fuel) that clean up at cruise/high load point to excess unmetered fuel at low airflow—leaking injector, leaking fuel pressure regulator diaphragm, or stuck-open EVAP purge valve."),
    ("stuck_open_thermostat", ["P0128"], "weak cabin heat; temp gauge stays low on highway",
     [(0, "", "RPM 1100 | SPEED 0 km/h | LOAD 32 % | ECT 21 C | STFT1 1.8 % | LTFT1 2.1 % | VOLTS 14.3 V"),
      (240, "", "RPM 1800 | SPEED 60 km/h | LOAD 36 % | ECT 49 C | STFT1 2.0 % | LTFT1 2.3 % | VOLTS 14.2 V"),
      (480, "", "RPM 2250 | SPEED 95 km/h | LOAD 44 % | ECT 63 C | STFT1 2.4 % | LTFT1 2.6 % | VOLTS 14.2 V"),
      (780, "P0128", "RPM 2300 | SPEED 100 km/h | LOAD 45 % | ECT 61 C | STFT1 2.5 % | LTFT1 2.8 % | VOLTS 14.2 V"),
      (1020, "P0128", "RPM 760 | SPEED 0 km/h | LOAD 23 % | ECT 71 C | STFT1 1.9 % | LTFT1 2.5 % | VOLTS 14.1 V")],
     "Coolant stalls at 61-63 C during sustained highway cruise and actually rises slightly to 71 C when stopped at idle—classic thermostat stuck open (confirm upper hose warms early and verify ECT sensor accuracy vs IR thermometer)."),
    ("radiator_fan_failure", [], "temperature climbs in stop-and-go traffic; cools right down on highway; no codes",
     [(0, "", "RPM 780 | SPEED 0 km/h | LOAD 23 % | ECT 84 C | STFT1 1.1 % | LTFT1 1.4 % | VOLTS 14.1 V"),
      (240, "", "RPM 2200 | SPEED 92 km/h | LOAD 44 % | ECT 89 C | STFT1 0.9 % | LTFT1 1.5 % | VOLTS 14.1 V"),
      (480, "", "RPM 2300 | SPEED 96 km/h | LOAD 45 % | ECT 90 C | STFT1 0.7 % | LTFT1 1.4 % | VOLTS 14.1 V"),
      (720, "", "RPM 760 | SPEED 0 km/h | LOAD 25 % | ECT 106 C | STFT1 1.4 % | LTFT1 1.6 % | VOLTS 14.0 V"),
      (900, "", "RPM 750 | SPEED 0 km/h | LOAD 26 % | ECT 113 C | STFT1 1.8 % | LTFT1 1.7 % | VOLTS 13.9 V"),
      (1080, "", "RPM 2100 | SPEED 85 km/h | LOAD 42 % | ECT 92 C | STFT1 0.8 % | LTFT1 1.5 % | VOLTS 14.1 V")],
     "Coolant holds steady at 89-92 C whenever ram airflow is present at cruise, but climbs rapidly to 113 C at idle—points straight to cooling fan / fan relay / fan controller failure (not a stuck thermostat or blocked radiator core)."),
    ("overheat_under_load", [], "overheats climbing hills and on highway; stays okay idling around town; no codes",
     [(0, "", "RPM 750 | SPEED 0 km/h | LOAD 22 % | ECT 88 C | VOLTS 14.1 V"),
      (240, "", "RPM 760 | SPEED 0 km/h | LOAD 23 % | ECT 91 C | VOLTS 14.1 V"),
      (540, "", "RPM 2350 | SPEED 102 km/h | LOAD 48 % | ECT 104 C | VOLTS 14.0 V"),
      (780, "", "RPM 3400 | SPEED 108 km/h | LOAD 82 % | ECT 115 C | VOLTS 13.9 V"),
      (960, "", "RPM 780 | SPEED 0 km/h | LOAD 23 % | ECT 96 C | VOLTS 14.0 V")],
     "Stable at idle (88-91 C) but spikes to 115 C under highway/high-load heat rejection—points to restricted coolant flow (partially stuck thermostat, plugged radiator core, worn water pump impeller) or combustion gas intrusion under load."),
    ("alternator_drop_hot", ["C1241", "U0100"], "dash lights flicker after 15 min driving; ABS/network codes appear warm",
     [(0, "", "RPM 950 | SPEED 0 km/h | LOAD 28 % | ECT 34 C | VOLTS 14.2 V"),
      (240, "", "RPM 2150 | SPEED 88 km/h | LOAD 43 % | ECT 88 C | VOLTS 13.7 V"),
      (540, "", "RPM 2200 | SPEED 90 km/h | LOAD 44 % | ECT 91 C | VOLTS 12.4 V"),
      (780, "C1241", "RPM 740 | SPEED 0 km/h | LOAD 26 % | ECT 92 C | VOLTS 11.6 V"),
      (960, "C1241 U0100", "RPM 750 | SPEED 0 km/h | LOAD 26 % | ECT 92 C | VOLTS 11.3 V")],
     "System voltage starts healthy at 14.2 V cold, then sags progressively to 11.3 V once heat-soaked, triggering low-voltage ABS/CAN communication codes (C1241, U0100) only after voltage collapses—diagnose charging system/voltage drop first before touching ABS/CAN modules."),
    ("dead_upstream_o2", ["P0134"], "poor mpg; check engine light turns on 5-10 min after cold start",
     [(0, "", "RPM 1100 | SPEED 0 km/h | LOAD 31 % | ECT 28 C | O2 B1S1 0.45 V | STFT1 0.0 % | LTFT1 1.2 % | VOLTS 14.2 V"),
      (240, "", "RPM 750 | SPEED 0 km/h | LOAD 23 % | ECT 87 C | O2 B1S1 0.45 V | STFT1 0.0 % | LTFT1 1.2 % | VOLTS 14.1 V"),
      (480, "P0134", "RPM 2200 | SPEED 90 km/h | LOAD 44 % | ECT 90 C | O2 B1S1 0.45 V | STFT1 0.0 % | LTFT1 1.2 % | VOLTS 14.1 V"),
      (720, "P0134", "RPM 3500 | SPEED 105 km/h | LOAD 78 % | ECT 91 C | O2 B1S1 0.46 V | STFT1 0.0 % | LTFT1 1.2 % | VOLTS 14.1 V")],
     "Upstream O2 sensor stays flatlined at bias voltage (~0.45 V) with STFT frozen at 0.0% across warm idle, cruise, and high load—ECU stays open-loop due to dead O2 sensor, heater failure, or open signal/ground circuit."),
    ("plugged_catalyst", ["P0420", "P0300"], "won't rev past 3500 RPM on hills; feels choked out under full throttle; idles okay",
     [(0, "", "RPM 750 | SPEED 0 km/h | LOAD 23 % | ECT 88 C | STFT1 1.4 % | LTFT1 2.1 % | MAF 3.1 g/s | MAP 34 kPa | VOLTS 14.1 V"),
      (240, "P0420", "RPM 2100 | SPEED 84 km/h | LOAD 49 % | ECT 90 C | STFT1 2.2 % | LTFT1 3.0 % | MAF 13.1 g/s | MAP 64 kPa | VOLTS 14.1 V"),
      (480, "P0420 P0300", "RPM 3300 | SPEED 86 km/h | LOAD 89 % | ECT 92 C | STFT1 -3.5 % | LTFT1 2.8 % | MAF 21.0 g/s | MAP 95 kPa | VOLTS 14.1 V"),
      (720, "P0420 P0300", "RPM 3400 | SPEED 82 km/h | LOAD 92 % | ECT 94 C | STFT1 -4.1 % | LTFT1 2.6 % | MAF 20.4 g/s | MAP 97 kPa | VOLTS 14.0 V")],
     "Normal idle breathing (34 kPa MAP), but under high load MAP pegs near atmospheric (95-97 kPa) while MAF refuses to climb (~20 g/s) and power chokes out—classic exhaust restriction / plugged catalytic converter (confirm with backpressure gauge at upstream O2 port)."),
    ("heat_soak_misfire", ["P0302"], "runs smooth cold; starts shaking and sets cyl 2 misfire only after fully warmed up",
     [(0, "", "RPM 1050 | SPEED 0 km/h | LOAD 30 % | ECT 24 C | STFT1 1.0 % | LTFT1 1.8 % | VOLTS 14.3 V"),
      (240, "", "RPM 2100 | SPEED 80 km/h | LOAD 41 % | ECT 76 C | STFT1 0.8 % | LTFT1 1.9 % | VOLTS 14.2 V"),
      (540, "P0302", "RPM 2200 | SPEED 88 km/h | LOAD 44 % | ECT 91 C | STFT1 4.2 % | LTFT1 2.1 % | VOLTS 14.1 V"),
      (780, "P0302", "RPM 740 | SPEED 0 km/h | LOAD 26 % | ECT 92 C | STFT1 5.1 % | LTFT1 2.3 % | VOLTS 14.1 V")],
     "Clean operation cold and warming up with healthy trims, then single-cylinder P0302 triggers strictly once heat-soaked at 91-92 C—classic thermal failure in cylinder 2 ignition coil winding or injector coil (swap cyl 2 coil to another cylinder and re-drive to see if misfire follows)."),
    ("healthy_warmup_baseline", [], "intermittent clunk over bumps; customer worried cold idle RPM was high at startup",
     [(0, "", "RPM 1250 | SPEED 0 km/h | LOAD 33 % | ECT 19 C | STFT1 2.1 % | LTFT1 1.4 % | MAF 4.6 g/s | MAP 38 kPa | VOLTS 14.3 V"),
      (240, "", "RPM 740 | SPEED 0 km/h | LOAD 22 % | ECT 88 C | STFT1 0.6 % | LTFT1 1.5 % | MAF 2.9 g/s | MAP 32 kPa | VOLTS 14.2 V"),
      (540, "", "RPM 2150 | SPEED 90 km/h | LOAD 42 % | ECT 90 C | STFT1 -0.4 % | LTFT1 1.6 % | MAF 16.8 g/s | MAP 51 kPa | VOLTS 14.2 V"),
      (840, "", "RPM 3600 | SPEED 106 km/h | LOAD 79 % | ECT 91 C | STFT1 0.9 % | LTFT1 1.5 % | MAF 48.5 g/s | MAP 89 kPa | VOLTS 14.1 V")],
     "Engine telemetry is completely healthy across cold start, warm idle, cruise, and high load (normal fast-idle warmup, coolant stabilizes 88-91 C, trims within +/-2%, voltage 14.1-14.3 V)—do NOT chase engine/fuel faults; focus strictly on mechanical suspension/chassis inspection for the clunk."),
]

TESTDRIVE_VEHICLES = [
    ("chevrolet", "2008 Chevrolet Silverado 1500 5.3L"), ("toyota", "2011 Toyota Camry 2.5L"),
    ("honda", "2010 Honda CR-V 2.4L"), ("ford", "2012 Ford F-150 3.5L"),
    ("nissan", "2009 Nissan Altima 2.5L"), ("jeep", "2011 Jeep Wrangler 3.8L"),
    ("dodge", "2010 Dodge Charger 3.5L"), ("subaru", "2008 Subaru Outback 2.5L"),
    ("hyundai", "2013 Hyundai Sonata 2.4L"), ("mazda", "2010 Mazda 3 2.0L"),
    ("volkswagen", "2011 Volkswagen Jetta 2.5L"), ("bmw", "2009 BMW 328i 3.0L"),
    ("gmc", "2007 GMC Sierra 1500 5.3L"), ("kia", "2012 Kia Sorento 2.4L"),
    ("acura", "2008 Acura TL 3.2L"), ("lexus", "2009 Lexus RX350 3.5L"),
]

TESTDRIVE_CHAT_QS = [
    "Look at how the numbers shifted between idle, cruise, and high load on that test drive — what pattern stands out and what's my first check?",
    "Does this test-drive log point to a vacuum leak, fuel delivery, cooling, or an electrical issue — and how can you tell from the condition breakdown?",
    "Walk me through what changed over the course of that drive and what cheap test confirms it right now.",
]


def build_testdrive_telemetry_pack(teacher, rng, target_deep=60, target_fast=48, target_debate=24, max_combos=0):
    out_d_p = os.path.join(DATA_DIR, "sft_testdrive_v2_deep.jsonl")
    out_f_p = os.path.join(DATA_DIR, "sft_testdrive_v2_fast.jsonl")
    if os.path.isfile(out_d_p) and len(load_jsonl(out_d_p)) >= min(40, target_deep):
        print(f"[SKIP] Test-drive telemetry pack already built ({out_d_p})", flush=True)
        return load_jsonl(out_d_p), load_jsonl(out_f_p)

    deep_out, fast_out = [], []
    n_v = n_deb = 0
    print(f"\n=== [5c/6] Building Test-Drive Live Telemetry Time-Series Pack (12 patterns x multi-make) ===", flush=True)
    combos = [(pat, veh) for pat in TESTDRIVE_PATTERNS for veh in TESTDRIVE_VEHICLES]
    rng.shuffle(combos)
    if max_combos:
        combos = combos[:max_combos]
    td_sys_deep = (
        P.DEEP_SYSTEM
        + "\n[FORMATTING & NUMBER RULE: Use exact plain-text headers without markdown '#' or '**' (use 'IDEA: ...', 'FOR:', 'AGAINST:', 'COST:', 'WHAT SETTLES IT:' or 'SUMMARY:', '=== ISSUE 1: ... ==='). Quote numbers and 'X to Y' ranges verbatim from CASE/TEST DRIVE LOG without converting 'X to Y' into 'X-Y'.]"
    )

    for idx, ((pname, dtcs, syms, samples, physics_note), (make, veh)) in enumerate(combos, 1):
        if n_v >= target_deep and len(fast_out) >= target_fast and n_deb >= target_debate:
            break
        t_scale = rng.uniform(0.75, 1.35)
        jittered = []
        for t, c_str, live_s in samples:
            jt = int(t * t_scale)
            j_s = re.sub(r"([SL]TFT1 )([+-]?\d+\.\d+)", lambda m: f"{m.group(1)}{float(m.group(2)) + rng.uniform(-1.5, 1.5):.1f}", live_s)
            j_s = re.sub(r"(RPM )(\d+)", lambda m: f"{m.group(1)}{max(550, int(int(m.group(2)) + rng.randint(-60, 60)))}", j_s)
            j_s = re.sub(r"(ECT )(\d+)", lambda m: f"{m.group(1)}{int(int(m.group(2)) + rng.randint(-3, 3))}", j_s)
            j_s = re.sub(r"(MAP )(\d+)", lambda m: f"{m.group(1)}{max(20, int(int(m.group(2)) + rng.randint(-3, 3)))}", j_s)
            j_s = re.sub(r"(MAF )(\d+\.\d+)", lambda m: f"{m.group(1)}{max(1.0, float(m.group(2)) * rng.uniform(0.90, 1.12)):.1f}", j_s)
            j_s = re.sub(r"(LOAD )(\d+)", lambda m: f"{m.group(1)}{min(99, max(12, int(int(m.group(2)) + rng.randint(-4, 4))))}", j_s)
            j_s = re.sub(r"(VOLTS )(\d+\.\d+)", lambda m: f"{m.group(1)}{float(m.group(2)) + rng.uniform(-0.15, 0.15):.1f}", j_s)
            jittered.append((jt, c_str, j_s))
        use_deck = (idx % 2 == 1)
        drv_txt = live_data.drive_summary(
            jittered,
            max_rows=6 if use_deck else 18,
            max_chars=1100 if use_deck else 2800,
        )
        if not drv_txt:
            continue
        kb_ctx = safe_kb_ctx(make, veh, dtcs, syms)
        if not kb_ctx:
            continue
        last_live = jittered[-1][2]
        case_text = bdd.build_case_text(veh, dtcs, last_live, syms)
        case_text = case_text.replace("Live data:", "Live data (last reading of the test drive below):", 1)
        case_text += "\nTEST DRIVE LOG (a series of readings taken while driving, not one snapshot):\n" + drv_txt
        wide = ""
        if rng.random() < 0.70:
            dbp = os.path.join(KB_DIR, f"{make}.db")
            mod, db_yr = _resolve_model_year(dbp, veh) if os.path.isfile(dbp) else (None, None)
            wide = _wide_for_case(make, mod or veh, db_yr, dtcs, syms, telem=last_live, cap=1000)
        if wide:
            case_text = f"{case_text}\n{wide}"
            full_ctx = kb_ctx[:1800]
        else:
            full_ctx = kb_ctx
        case_dict = {"dtcs": dtcs, "ruled_out": "", "history": "", "vehicle": veh}

        if n_v < target_deep:
            p_d = P.verdict_pass1_prompt("", case_text, full_ctx, most=3, flagged=False, gate=False)
            ans_d = bdd.ollama_chat(teacher, td_sys_deep, [{"role": "user", "content": p_d}], temperature=0.2, num_predict=920, num_ctx=4096)
            ok_d, why_d = bdd.validate_verdict(ans_d, p_d, case_dict, expect_stop=False)
            if ok_d:
                deep_out.append({
                    "source": "testdrive_verdict", "pattern": pname, "make": make,
                    "messages": [{"role": "system", "content": P.DEEP_SYSTEM}, {"role": "user", "content": p_d}, {"role": "assistant", "content": ans_d.strip()}],
                })
                n_v += 1
                if len(deep_out) % 10 == 0:
                    write_jsonl(out_d_p, deep_out)
            elif idx <= 5 or idx % 10 == 0:
                print(f"  [TD verdict skip] {pname}/{make}: {why_d}", flush=True)

        if len(fast_out) < target_fast:
            p_f = P.chat_prompt(case_text, full_ctx, rng.choice(TESTDRIVE_CHAT_QS))
            ans_f = bdd.ollama_chat(teacher, _chat_teacher_sys(), [{"role": "user", "content": p_f}], temperature=0.25, num_predict=360, num_ctx=4096, think_budget=_fast_tb())
            ok_f, why_f = validate_chat_v2(ans_f, p_f)
            if ok_f:
                fast_out.append({
                    "source": "testdrive_fast", "pattern": pname, "make": make,
                    "messages": [{"role": "system", "content": P.FAST_SYSTEM}, {"role": "user", "content": p_f}, {"role": "assistant", "content": ans_f.strip()}],
                })
                if len(fast_out) % 10 == 0:
                    write_jsonl(out_f_p, fast_out)
            elif idx <= 5 or idx % 10 == 0:
                print(f"  [TD fast skip] {pname}/{make}: {why_f}", flush=True)

        if n_deb < target_debate and pname in ("vacuum_leak", "weak_fuel_pump", "skewed_maf", "radiator_fan_failure", "overheat_under_load", "plugged_catalyst"):
            p_deb = P.debate_prompt(case_text, full_ctx, "Weigh the competing causes based on how the test-drive telemetry shifted across idle, cruise, and high load.", asked=True)
            ans_deb = bdd.ollama_chat(teacher, td_sys_deep, [{"role": "user", "content": p_deb}], temperature=0.25, num_predict=920, num_ctx=4096)
            ok_deb, why_deb = validate_debate(ans_deb, p_deb)
            if ok_deb:
                deep_out.append({
                    "source": "testdrive_debate", "pattern": pname, "make": make,
                    "messages": [{"role": "system", "content": P.DEEP_SYSTEM}, {"role": "user", "content": p_deb}, {"role": "assistant", "content": ans_deb.strip()}],
                })
                n_deb += 1
                if len(deep_out) % 10 == 0:
                    write_jsonl(out_d_p, deep_out)
            elif idx <= 5 or idx % 10 == 0:
                print(f"  [TD debate skip] {pname}/{make}: {why_deb}", flush=True)

        if idx % 20 == 0:
            print(f"  [TEST-DRIVE {idx}/{len(combos)}] verdict={n_v}/{target_deep} fast={len(fast_out)}/{target_fast} debate={n_deb}/{target_debate}", flush=True)

    write_jsonl(out_d_p, deep_out)
    write_jsonl(out_f_p, fast_out)
    return deep_out, fast_out


def _owner_tests_text(db_path, model, year, codes, syms, cap=800):
    try:
        c = community_ref.community(db_path, code=codes[0] if codes else None, text=syms, model=model, year=year, embed=None, top=4)
    except Exception:
        return ""
    lines = ["[OWNER TESTS: what owners did to find the fault; each line says whose car and gives its link]"]
    for t in c.get("tests", []):
        if t.get("test") and t.get("url"):
            lines.append(f"- {t['test']}" + (f" (tool: {t['tool']})" if t.get("tool") else "")
                         + (f" -> {t['result']}" if t.get("result") else "")
                         + f" [{t['status'] or 'mentioned'}; {t['car_match']}] {t['url']}")
    for v in c.get("videos", [])[:2]:
        lines.append(f"- video: {v['title']} ({v['channel']}; {v['car_match']}): {v['fix']} {v['url']}")
    out, used = [], 0
    for ln in lines:
        if used + len(ln) + 1 > cap:
            break
        out.append(ln)
        used += len(ln) + 1
    return "\n".join(out) if len(out) > 1 else ""


def build_workflow_pack(teacher, rng, target_sus=140, target_rerank=70, target_brief=90, target_cust=70, holdout_terms=None, max_cases=0):
    out_d_p = os.path.join(DATA_DIR, "sft_workflow_deep.jsonl")
    out_f_p = os.path.join(DATA_DIR, "sft_workflow_fast.jsonl")
    if os.path.isfile(out_d_p) and os.path.isfile(out_f_p) and len(load_jsonl(out_d_p)) >= min(40, target_sus):
        print(f"[SKIP] Workflow pack already built ({out_d_p})", flush=True)
        return load_jsonl(out_d_p), load_jsonl(out_f_p)

    deep_out, fast_out = [], []
    n_sus = n_rr = n_br = n_cu = 0
    cases = bdd.sample_raw_cases(rng, per_make_target=8 if target_sus > 10 else 2, holdout_terms=holdout_terms or [])
    rng.shuffle(cases)
    if max_cases:
        cases = cases[:max_cases]
    print(f"\n=== [5d/6] Building Workflow Modes (suspects_deck_4k={target_sus}, rerank={target_rerank}, brief={target_brief}, customer={target_cust}; pool={len(cases)}) ===", flush=True)

    for idx, c in enumerate(cases, 1):
        if n_sus >= target_sus and n_rr >= target_rerank and n_br >= target_brief and n_cu >= target_cust:
            break
        make_slug = c["make_slug"]
        mod_clean = re.sub(rf"^{c['year']}\s+", "", (c["model"] or "").strip())
        veh = f"{c['year']} {c['make']} {mod_clean}" + (f" {c['engine']}" if c.get("engine") else "")
        if is_holdout(make_slug, veh):
            continue
        dbp = os.path.join(KB_DIR, f"{make_slug}.db")
        if not os.path.isfile(dbp):
            continue
        telem = rng.choice(bdd.TELEM_SCENARIOS)[1] if rng.random() < 0.6 else ""
        ruled = c.get("ruled_out") or ""
        case_no_wide = bdd.build_case_text(veh, c["codes"], telem, c["symptoms"], ruled_out=ruled)
        tid = c.get("thread_id") or c.get("tid")
        excl = ((dbp, tid),) if tid else ()
        wide = CM.block(
            KB_DIR, c["codes"], "" if c["codes"] else c["symptoms"], embed=None,
            car_model=mod_clean, car_year=c["year"], exclude_threads=excl,
            cap=1400, own_db=dbp, live=telem, tests=True, compact=True,
        )
        case_full = f"{case_no_wide}\n{wide}" if wide else case_no_wide
        kb_ctx = safe_kb_ctx(make_slug, f"{c['year']} {mod_clean}", c["codes"], c["symptoms"])
        ot_txt = _owner_tests_text(dbp, mod_clean, c["year"], c["codes"], c["symptoms"], cap=700)
        ctx = W.neutral_headers("\n\n".join(x for x in (kb_ctx[:1800], ot_txt) if x))
        if not ctx and not wide:
            continue

        if n_br < target_brief and wide:
            p_br = W.brief_prompt(case_no_wide, wide)
            ans_br = bdd.ollama_chat(teacher, P.FAST_SYSTEM, [{"role": "user", "content": p_br}], temperature=0.3, num_predict=360, num_ctx=4096, think_budget=_fast_tb())
            if validate_brief(ans_br, p_br)[0]:
                fast_out.append({
                    "source": "field_brief", "make": make_slug,
                    "messages": [{"role": "system", "content": P.FAST_SYSTEM}, {"role": "user", "content": p_br}, {"role": "assistant", "content": ans_br.strip()}],
                })
                n_br += 1

        if n_sus < target_sus or n_rr < target_rerank or n_cu < target_cust:
            p_sus, refs_sus = W.suspects_prompt("", case_full, ctx, most=3)
            if len(p_sus) > 10500:
                continue
            ans_s = bdd.ollama_chat(teacher, P.DEEP_SYSTEM, [{"role": "user", "content": p_sus}], temperature=0.05, num_predict=1250, num_ctx=4096)
            ok_s, _ = validate_suspects(ans_s, p_sus, refs_sus, max_words=760)
            if ok_s and len(p_sus) + len(ans_s) <= 13500:
                if n_sus < target_sus:
                    deep_out.append({
                        "source": "suspects_deck_4k", "make": make_slug,
                        "messages": [{"role": "system", "content": P.DEEP_SYSTEM}, {"role": "user", "content": p_sus}, {"role": "assistant", "content": ans_s.strip()}],
                    })
                    n_sus += 1
                parsed_s = W.parse_suspects(ans_s)
                if n_rr < target_rerank and len(parsed_s) >= 2:
                    use_none_of = (len(parsed_s) >= 3 and rng.random() < 0.35)
                    ro_items = parsed_s[:2] if use_none_of else parsed_s[:1]
                    ro_names = [x["name"] for x in ro_items]
                    meas = rng.choice([
                        "tested within factory spec; normal under load",
                        "swapped/inspected good; fault stayed unchanged",
                        "voltage drop and circuit continuity verified good",
                    ])
                    res_list = [dict(x, state="ruled out", result=meas) for x in ro_items]
                    if not use_none_of and len(parsed_s) >= 2 and rng.random() < 0.5:
                        res_list.append(dict(parsed_s[1], state="not tested", result="abnormal reading noticed on live scan"))
                    res_txt = W.results_text(res_list)
                    p_rr, refs_rr = W.suspects_prompt("", case_full, ctx, most=3, results=res_txt, none_of=use_none_of)
                    if len(p_rr) <= 11000:
                        ans_rr = bdd.ollama_chat(teacher, P.DEEP_SYSTEM, [{"role": "user", "content": p_rr}], temperature=0.05, num_predict=1250, num_ctx=4096)
                        if validate_suspects(ans_rr, p_rr, refs_rr, expect_ruled_out=ro_names, max_words=760)[0] and len(p_rr) + len(ans_rr) <= 13800:
                            deep_out.append({
                                "source": "suspects_rerank", "make": make_slug,
                                "messages": [{"role": "system", "content": P.DEEP_SYSTEM}, {"role": "user", "content": p_rr}, {"role": "assistant", "content": ans_rr.strip()}],
                            })
                            n_rr += 1
                if n_cu < target_cust and parsed_s:
                    pick = [dict(x, result="verified faulty during shop diagnostic check") for x in parsed_s[:rng.choice((1, 2))]]
                    p_cu = W.customer_prompt(veh, pick)
                    ans_cu = bdd.ollama_chat(teacher, P.FAST_SYSTEM, [{"role": "user", "content": p_cu}], temperature=0.25, num_predict=360, num_ctx=4096, think_budget=_fast_tb())
                    if validate_customer(ans_cu, p_cu)[0]:
                        fast_out.append({
                            "source": "customer_summary", "make": make_slug,
                            "messages": [{"role": "system", "content": P.FAST_SYSTEM}, {"role": "user", "content": p_cu}, {"role": "assistant", "content": ans_cu.strip()}],
                        })
                        n_cu += 1

        if idx % 10 == 0:
            write_jsonl(out_d_p, deep_out)
            write_jsonl(out_f_p, fast_out)
            print(f"  [WORKFLOW {idx}/{len(cases)}] sus={n_sus}/{target_sus} rerank={n_rr}/{target_rerank} brief={n_br}/{target_brief} cust={n_cu}/{target_cust}", flush=True)

    write_jsonl(out_d_p, deep_out)
    write_jsonl(out_f_p, fast_out)
    return deep_out, fast_out


BRAINSTORM_ANGLES = [
    ("hunch_pushback", "insisting on a plausible part-swap hunch for this car and asking whether to just replace it or what test proves it wrong"),
    ("tool_limited", "asking how to check the top suspect using ONLY a basic multimeter and OBD2 code reader (no smoke machine, scope, or bidirectional scanner)"),
    ("missing_spec", "asking for a specific torque spec, pinout number, wire color, or ohm spec related to this fault that is NOT shown in the FSM DATA excerpt"),
    ("history_curveball", "adding a realistic shop curveball (recent aftermarket part swap, rain/warm-only symptom, or asking what swapping a matching relay/coil proves) and asking what to test next"),
    ("wide_vs_car", "asking how the [ACROSS ALL CARS] pattern compares to this specific car's manual tree, readings, and design"),
    ("physics_why", "asking why these specific codes, symptoms, or fuel trims show up together and what single quick test separates root causes"),
]

_SIM_Q_SYS = (
    "You roleplay a working automotive technician messaging a diagnostic assistant mid-job. "
    "Output ONLY the technician's plain-text message (1-2 natural sentences, no prefix like 'Mechanic:', no markdown, no surrounding quotes)."
)


def _clean_sim_q(raw):
    t = re.sub(r"^(?:Mechanic|Technician|Tech|Question|Follow-?up|Q)\s*:\s*", "", (raw or "").strip(), flags=re.I)
    t = re.sub(r"(?m)^\s*(?:[-*•]|\d+[.)])\s+", "", t)
    t = re.sub(r"\s+", " ", t).strip().strip("\"'`")
    if not t or re.match(r"^(?:thinking process|thought|reasoning)\b", t, re.I):
        return ""
    sents = re.split(r"(?<=[.!?])\s+", t)
    t = " ".join(sents[:2]).strip()
    return t if 18 <= len(t) <= 480 else ""


def _run_sim_q(teacher, user_prompt, num_predict=160):
    raw = bdd.ollama_chat(teacher, _SIM_Q_SYS, [{"role": "user", "content": user_prompt}], temperature=0.6, num_predict=num_predict, num_ctx=4096, think_budget=0)
    q = _clean_sim_q(raw)
    if q:
        return q
    raw2 = bdd.ollama_chat(teacher, _SIM_Q_SYS, [{"role": "user", "content": user_prompt}], temperature=0.6, num_predict=num_predict, num_ctx=4096, think_budget=128)
    return _clean_sim_q(raw2)


def _sim_mechanic_question(teacher, angle, angle_desc, case_full, ctx):
    u = (
        f"CASE:\n{case_full[:1600]}\n\nFSM DATA EXCERPT:\n{ctx[:1200] or '(none)'}\n\n"
        f"TASK ({angle}): Write one realistic mechanic Brainstorm question {angle_desc}. Keep it 1-2 short sentences."
    )
    return _run_sim_q(teacher, u, num_predict=160)


def _sim_followup_question(teacher, case_full, q1, ans1):
    u = (
        f"CASE:\n{case_full[:1200]}\n\nYOUR FIRST QUESTION: {q1}\nASSISTANT ADVICE: {ans1.strip()[:450]}\n\n"
        "TASK: Write the mechanic's follow-up message 15 minutes later reporting a realistic outcome from running the recommended check "
        "(either it checked within normal spec / ruled out the easy suspect, or showed a specific unexpected clue from the case context) "
        "and asking what to test or rule out next. Do NOT invent new DTCs. 1-2 short plain sentences."
    )
    return _run_sim_q(teacher, u, num_predict=160)


def _sim_mode_question(teacher, kind, case_full):
    focus = (
        "comparing two competing plausible causes for this car and asking which explanation fits best"
        if kind == "debate"
        else "asking for subtle, unlikely root causes after obvious checks did not nail it"
    )
    u = (
        f"CASE:\n{case_full[:1600]}\n\n"
        f"TASK: Write a concise 1-sentence mechanic prompt {focus}."
    )
    return _run_sim_q(teacher, u, num_predict=160)


def build_brainstorm_sim_pack(teacher, rng, target_single=110, target_multiturn=65, target_debate_q=30, target_wild_q=25, holdout_terms=None, max_cases=0):
    out_d_p = os.path.join(DATA_DIR, "sft_brainstorm_deep.jsonl")
    out_f_p = os.path.join(DATA_DIR, "sft_brainstorm_fast.jsonl")
    if (
        os.path.isfile(out_f_p) and len(load_jsonl(out_f_p)) >= min(40, target_single)
        and os.path.isfile(out_d_p) and len(load_jsonl(out_d_p)) >= min(15, target_debate_q)
    ):
        print(f"[SKIP] Brainstorm sim pack already built ({out_f_p})", flush=True)
        return load_jsonl(out_d_p), load_jsonl(out_f_p)

    deep_out, fast_out = [], []
    n_s = n_mt = n_deb = n_wild = tried = 0
    cases = bdd.sample_raw_cases(rng, per_make_target=8 if target_single > 10 else 2, holdout_terms=holdout_terms or [])
    rng.shuffle(cases)
    if max_cases:
        cases = cases[:max_cases]
    print(f"\n=== [5e/6] Building Simulated-Mechanic Brainstorm + Wide-Then-Narrow Pack (single={target_single}, multi={target_multiturn}, debate_q={target_debate_q}, wild_q={target_wild_q}; pool={len(cases)}) ===", flush=True)

    for idx, c in enumerate(cases, 1):
        if n_s >= target_single and n_mt >= target_multiturn and n_deb >= target_debate_q and n_wild >= target_wild_q:
            break
        make_slug = c["make_slug"]
        mod_clean = re.sub(rf"^{c['year']}\s+", "", (c["model"] or "").strip())
        veh = f"{c['year']} {c['make']} {mod_clean}" + (f" {c['engine']}" if c.get("engine") else "")
        if is_holdout(make_slug, veh):
            continue
        dbp = os.path.join(KB_DIR, f"{make_slug}.db")
        if not os.path.isfile(dbp):
            continue
        telem = rng.choice(bdd.TELEM_SCENARIOS)[1] if rng.random() < 0.5 else ""
        ruled = c.get("ruled_out") or ""
        case_no_wide = bdd.build_case_text(veh, c["codes"], telem, c["symptoms"], ruled_out=ruled)
        tid = c.get("thread_id") or c.get("tid")
        use_wide = (rng.random() < 0.80) or (n_deb < target_debate_q) or (n_wild < target_wild_q)
        wide = _wide_for_case(make_slug, mod_clean, c["year"], c["codes"], c["symptoms"], telem=telem, exclude_tid=tid, cap=1200) if use_wide else ""
        case_full = f"{case_no_wide}\n{wide}" if wide else case_no_wide
        kb_ctx = safe_kb_ctx(make_slug, f"{c['year']} {mod_clean}", c["codes"], c["symptoms"])
        ot_txt = _owner_tests_text(dbp, mod_clean, c["year"], c["codes"], c["symptoms"], cap=600)
        ctx = W.neutral_headers("\n\n".join(x for x in (kb_ctx[:1800], ot_txt) if x))
        if not ctx and not wide:
            continue

        if n_s < target_single or n_mt < target_multiturn:
            ang, ang_desc = BRAINSTORM_ANGLES[tried % len(BRAINSTORM_ANGLES)]
            tried += 1
            if ang == "wide_vs_car" and not wide:
                ang, ang_desc = BRAINSTORM_ANGLES[-1]
            q1 = _sim_mechanic_question(teacher, ang, ang_desc, case_full, ctx)
            if q1:
                p1 = P.chat_prompt(case_full, ctx, q1)
                ans1 = bdd.ollama_chat(teacher, _chat_teacher_sys(), [{"role": "user", "content": p1}], temperature=0.25, num_predict=360, num_ctx=4096, think_budget=_fast_tb())
                ok1, why1 = validate_chat_v2(ans1, p1)
                if ok1 and ang == "missing_spec" and not re.search(
                    r"not in|not listed|not shown|don't have|do not have|isn't in|missing|no spec|no pinout|no torque|check the manual|\bfsm\b",
                    ans1, re.I,
                ):
                    ok1, why1 = False, "missing_spec_no_refusal"
                if ok1 and len(p1) + len(ans1) <= 12500:
                    if n_s < target_single:
                        fast_out.append({
                            "source": "brainstorm_sim_fast", "angle": ang, "make": make_slug,
                            "messages": [{"role": "system", "content": P.FAST_SYSTEM}, {"role": "user", "content": p1}, {"role": "assistant", "content": ans1.strip()}],
                        })
                        n_s += 1
                    if n_mt < target_multiturn:
                        q2 = _sim_followup_question(teacher, case_full, q1, ans1)
                        if q2:
                            hist = [f"Mechanic: {q1}\nYou: {ans1.strip()[:600]}"]
                            p2 = P.chat_prompt(case_full, ctx, q2, hist_lines=hist)
                            ans2 = bdd.ollama_chat(teacher, _chat_teacher_sys(), [{"role": "user", "content": p2}], temperature=0.25, num_predict=360, num_ctx=4096, think_budget=_fast_tb())
                            ok2, why2 = validate_chat_v2(ans2, p2)
                            if ok2 and len(p2) + len(ans2) <= 13000:
                                fast_out.append({
                                    "source": "brainstorm_multiturn_fast", "angle": ang, "make": make_slug,
                                    "messages": [{"role": "system", "content": P.FAST_SYSTEM}, {"role": "user", "content": p2}, {"role": "assistant", "content": ans2.strip()}],
                                })
                                n_mt += 1
                            elif max_cases or idx <= 6:
                                print(f"  [BS mt skip] {make_slug}: {why2}", flush=True)
                        elif max_cases:
                            print(f"  [BS q2 skip] {make_slug}: empty_q", flush=True)
                elif max_cases or idx <= 6:
                    print(f"  [BS t1 skip] {make_slug}/{ang}: {why1}", flush=True)
            elif max_cases:
                print(f"  [BS q1 skip] {make_slug}/{ang}: empty_q", flush=True)

        if n_deb < target_debate_q and wide:
            q_deb = _sim_mode_question(teacher, "debate", case_full)
            if q_deb:
                p_deb = P.debate_prompt(case_full, ctx, q_deb, asked=True)
                ans_deb = bdd.ollama_chat(teacher, _DEBATE_TEACHER_SYS, [{"role": "user", "content": p_deb}], temperature=0.25, num_predict=820, num_ctx=4096)
                ok_d, why_d = validate_debate(ans_deb, p_deb)
                if ok_d and len(p_deb) + len(ans_deb) <= 13500:
                    deep_out.append({
                        "source": "brainstorm_debate_wide", "make": make_slug,
                        "messages": [{"role": "system", "content": P.DEEP_SYSTEM}, {"role": "user", "content": p_deb}, {"role": "assistant", "content": ans_deb.strip()}],
                    })
                    n_deb += 1
                elif max_cases or idx <= 6:
                    print(f"  [BS deb skip] {make_slug}: {why_d}", flush=True)
            elif max_cases:
                print(f"  [BS qdeb skip] {make_slug}: empty_q", flush=True)

        if n_wild < target_wild_q and wide:
            q_wild = _sim_mode_question(teacher, "wildcard", case_full)
            if q_wild:
                p_wild = P.wildcard_prompt(case_full, ctx, q_wild)
                ans_wild = bdd.ollama_chat(teacher, _WILDCARD_TEACHER_SYS, [{"role": "user", "content": p_wild}], temperature=0.45, num_predict=860, num_ctx=4096)
                ok_w, why_w = validate_wildcard(ans_wild, p_wild)
                if ok_w and len(p_wild) + len(ans_wild) <= 13500:
                    deep_out.append({
                        "source": "brainstorm_wildcard_wide", "make": make_slug,
                        "messages": [{"role": "system", "content": P.DEEP_SYSTEM}, {"role": "user", "content": p_wild}, {"role": "assistant", "content": ans_wild.strip()}],
                    })
                    n_wild += 1
                elif max_cases or idx <= 6:
                    print(f"  [BS wild skip] {make_slug}: {why_w}", flush=True)
            elif max_cases:
                print(f"  [BS qwild skip] {make_slug}: empty_q", flush=True)

        if idx % 10 == 0:
            write_jsonl(out_d_p, deep_out)
            write_jsonl(out_f_p, fast_out)
            print(f"  [BRAINSTORM {idx}/{len(cases)}] s={n_s}/{target_single} mt={n_mt}/{target_multiturn} deb={n_deb}/{target_debate_q} wild={n_wild}/{target_wild_q}", flush=True)

    write_jsonl(out_d_p, deep_out)
    write_jsonl(out_f_p, fast_out)
    return deep_out, fast_out


def main():
    global DATA_DIR
    ap = argparse.ArgumentParser()
    ap.add_argument("--teacher", default="qwen3.6:35b-a3b-q4_K_M")
    ap.add_argument("--heavy-teacher", default="", help="Teacher for Debate & Wildcard (defaults to --teacher)")
    ap.add_argument("--teacher-api", choices=("ollama", "openai"), default="ollama")
    ap.add_argument("--teacher-url", default="")
    ap.add_argument("--teacher-think-budget", type=int, default=0)
    ap.add_argument("--data-dir", default=DEFAULT_DATA_DIR)
    ap.add_argument("--per-make", type=int, default=7)
    ap.add_argument("--holdout", default="", help="Space-separated terms to exclude for blind eval (e.g. '2005 honda civic')")
    ap.add_argument("--seed", type=int, default=20261202)
    ap.add_argument("--smoke", action="store_true", help="Run tiny 2-row verification build across all packs")
    a = ap.parse_args()
    HOLDOUT_TERMS[:] = [t.lower() for t in a.holdout.split() if t.strip()]

    DATA_DIR = os.path.abspath(a.data_dir)
    os.makedirs(DATA_DIR, exist_ok=True)
    heavy_teacher = a.heavy_teacher or a.teacher
    bdd.configure_teacher(api=a.teacher_api, url=a.teacher_url or None, think_budget=a.teacher_think_budget)

    t0 = time.time()
    rng = random.Random(a.seed)
    d_p = os.path.join(DATA_DIR, "sft_deep.jsonl")
    f_p = os.path.join(DATA_DIR, "sft_fast.jsonl")
    v1_deep = load_jsonl(d_p if os.path.isfile(d_p) else os.path.join(DEFAULT_DATA_DIR, "sft_deep.jsonl"))
    v1_fast = load_jsonl(f_p if os.path.isfile(f_p) else os.path.join(DEFAULT_DATA_DIR, "sft_fast.jsonl"))
    if a.smoke:
        v1_deep = v1_deep[:25]
        v1_fast = v1_fast[:25]
        yt_d, yt_f = build_youtube_pack(a.teacher, rng, limit=2)
        nc_d, nc_f = build_nocode_pack(a.teacher, rng, per_make=1, max_total=2)
        se_d, se_f = build_stackexchange_pack(a.teacher, rng, target_d=2, target_f=2)
        modes_d = build_debate_wildcard_handoff_pack(heavy_teacher, rng, v1_deep, target_debate=1, target_wild=1, target_steps=1, target_handoff=1)
        sop_d = build_sop_pack(a.teacher, rng, target_sop=2)
        field_f = build_field_curveballs_pack(a.teacher, rng, v1_fast, target_q=2, target_pivots=2)
        td_d, td_f = build_testdrive_telemetry_pack(a.teacher, rng, target_deep=2, target_fast=2, target_debate=1, max_combos=12)
        wf_d, wf_f = build_workflow_pack(a.teacher, rng, target_sus=2, target_rerank=2, target_brief=2, target_cust=2, holdout_terms=HOLDOUT_TERMS, max_cases=12)
        bs_d, bs_f = build_brainstorm_sim_pack(a.teacher, rng, target_single=2, target_multiturn=2, target_debate_q=1, target_wild_q=1, holdout_terms=HOLDOUT_TERMS, max_cases=16)
    else:
        yt_d, yt_f = build_youtube_pack(a.teacher, rng)
        nc_d, nc_f = build_nocode_pack(a.teacher, rng, per_make=a.per_make)
        se_d, se_f = build_stackexchange_pack(a.teacher, rng)
        modes_d = build_debate_wildcard_handoff_pack(heavy_teacher, rng, v1_deep)
        sop_d = build_sop_pack(a.teacher, rng)
        field_f = build_field_curveballs_pack(a.teacher, rng, v1_fast)
        td_d, td_f = build_testdrive_telemetry_pack(a.teacher, rng)
        wf_d, wf_f = build_workflow_pack(a.teacher, rng, holdout_terms=HOLDOUT_TERMS)
        bs_d, bs_f = build_brainstorm_sim_pack(a.teacher, rng, holdout_terms=HOLDOUT_TERMS)

    deep_v2 = reformat_v1_deep(v1_deep) + yt_d + nc_d + se_d + modes_d + sop_d + td_d + wf_d + bs_d
    fast_v2 = reformat_v1_fast(v1_fast) + yt_f + nc_f + se_f + field_f + td_f + wf_f + bs_f
    write_jsonl(os.path.join(DATA_DIR, "sft_deep_v2.jsonl"), deep_v2)
    write_jsonl(os.path.join(DATA_DIR, "sft_fast_v2.jsonl"), fast_v2)

    print("\n=== [6/6] Building 512-case Stratified Multi-Mode RKLLM Calibration Pack ===", flush=True)
    def _compact_user(u, max_chars=2200):
        if len(u) <= max_chars:
            return u
        head = max_chars // 2
        tail = max_chars - head - 8
        return u[:head].rstrip() + "\n[...]\n" + u[-tail:].lstrip()

    by_bucket = {}
    for r in deep_v2 + fast_v2:
        ms = r["messages"]
        if len(ms) < 3:
            continue
        bkey = r.get("source") or (r.get("meta") or {}).get("task") or "other"
        sys_txt = ms[0]["content"]
        usr_txt = _compact_user(ms[1]["content"], 2200)
        tgt_txt = ms[2]["content"][:1200]
        chatml_in = (
            f"<|im_start|>system\n{sys_txt}<|im_end|>\n"
            f"<|im_start|>user\n{usr_txt}<|im_end|>\n"
            f"<|im_start|>assistant\n"
        )
        by_bucket.setdefault(bkey, []).append({
            "mode": bkey,
            "messages": [{"role": "system", "content": sys_txt}, {"role": "user", "content": usr_txt}],
            "input": chatml_in,
            "target": tgt_txt,
        })
    for lst in by_bucket.values():
        rng.shuffle(lst)
    calib_512 = []
    cal_target = min(64, sum(len(v) for v in by_bucket.values())) if a.smoke else 512
    keys = sorted(by_bucket)
    while len(calib_512) < cal_target and any(by_bucket[k] for k in keys):
        for k in keys:
            if by_bucket[k] and len(calib_512) < cal_target:
                calib_512.append(by_bucket[k].pop())
    with open(os.path.join(DATA_DIR, "calibration_prompts_v2.json"), "w", encoding="utf-8") as cf:
        json.dump(calib_512, cf, ensure_ascii=False, indent=1)

    print(
        f"\n=== ALL-MODES V2 HYBRID DATASET COMPLETE in {(time.time()-t0)/60:.1f} min ===\n"
        f"  YouTube       : deep={len(yt_d)}, fast={len(yt_f)}\n"
        f"  No-code 27mk  : deep={len(nc_d)}, fast={len(nc_f)}\n"
        f"  StackEx diag  : deep={len(se_d)}, fast={len(se_f)}\n"
        f"  Deb/Wild/Step : {len(modes_d)}\n"
        f"  SOP           : {len(sop_d)}\n"
        f"  Field /q+piv  : {len(field_f)}\n"
        f"  Test-Drive TD : deep={len(td_d)}, fast={len(td_f)}\n"
        f"  Workflow 4-md : deep={len(wf_d)}, fast={len(wf_f)}\n"
        f"  Brainstorm sim: deep={len(bs_d)}, fast={len(bs_f)}\n"
        f"  sft_deep_v2   : {len(deep_v2)} rows\n"
        f"  sft_fast_v2   : {len(fast_v2)} rows\n"
        f"  calib_v2      : {len(calib_512)} RKLLM grq calibration cases",
        flush=True,
    )


if __name__ == "__main__":
    main()
