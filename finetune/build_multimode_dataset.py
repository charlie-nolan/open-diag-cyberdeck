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
import faithfulness
import live_data
from ui import prompts as P
import verdict_steps as VS
import wildcard_check
from kb_retriever import Retriever

YT_DB = os.path.expanduser("~/youtube_cache/youtube_raw.db")
SE_DB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "kb", "stackexchange_qa.db")
DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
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


def safe_kb_ctx(make, model_hint, codes, query_text):
    db_path = os.path.join(KB_DIR, f"{make}.db")
    if not make or not os.path.isfile(db_path):
        return ""
    try:
        ret = Retriever(db_path)
        try:
            q = " ".join(codes) + " " + (query_text or "")
            ctx = ret.context_for(q.strip(), model=model_hint or None, max_chars=2600)
            return (ctx or "").strip()
        finally:
            ret.close()
    except Exception:
        return ""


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
    if os.path.isfile(out_d_p) and len(load_jsonl(out_d_p)) >= 40:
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

        veh = (ext.get("vehicle") or f"{(make or '').title()} vehicle").strip()
        if is_holdout(make, veh):
            continue
        dtcs = [c.upper().strip() for c in (ext.get("dtcs") or []) if re.match(r"^[PBCUV][0-3][0-9A-F]{3}$", str(c).upper().strip())]
        syms = (ext.get("symptoms") or title or "").strip()
        ruled = (ext.get("ruled_out") or "").strip()
        live_str = (ext.get("live_data") or "").strip()
        findings = (ext.get("tests_and_findings") or "").strip()

        kb_ctx = safe_kb_ctx(make, veh, dtcs, syms)
        comm_block = f"[COMMUNITY REPORTS — Verified Shop Diagnostic Case ({ch})]\n{findings}"
        full_ctx = f"{kb_ctx}\n\n{comm_block}".strip() if kb_ctx else comm_block

        case_text = bdd.build_case_text(veh, dtcs, live_str, syms, ruled_out=ruled)
        case_dict = {"dtcs": dtcs, "ruled_out": ruled, "vehicle": veh}

        p_deep = P.verdict_pass1_prompt("", case_text, full_ctx, most=3, flagged=False, gate=False)
        ans_d = bdd.ollama_chat(teacher, P.DEEP_SYSTEM, [{"role": "user", "content": p_deep}], temperature=0.2, num_predict=920, num_ctx=4096)
        ok_d, why_d = bdd.validate_verdict(ans_d, p_deep, case_dict, expect_stop=False)
        if ok_d:
            deep_out.append({
                "source": "youtube_deep", "vid": vid, "make": make,
                "messages": [{"role": "system", "content": P.DEEP_SYSTEM}, {"role": "user", "content": p_deep}, {"role": "assistant", "content": ans_d.strip()}],
            })

        q = rng.choice(bdd.CHAT_FOLLOWUPS if dtcs else NOCODE_FOLLOWUPS)
        p_fast = P.chat_prompt(case_text, full_ctx, q)
        ans_f = bdd.ollama_chat(teacher, P.FAST_SYSTEM, [{"role": "user", "content": p_fast}], temperature=0.25, num_predict=360, num_ctx=4096)
        ok_f, why_f = validate_chat_v2(ans_f, p_fast)
        if ok_f:
            fast_out.append({
                "source": "youtube_fast", "vid": vid, "make": make,
                "messages": [{"role": "system", "content": P.FAST_SYSTEM}, {"role": "user", "content": p_fast}, {"role": "assistant", "content": ans_f.strip()}],
            })
        print(f"  [YT {idx}/{len(rows)}] {vid} ({(ch or '')[:18]} | {make}) -> d={why_d} f={why_f}", flush=True)

    write_jsonl(out_d_p, deep_out)
    write_jsonl(out_f_p, fast_out)
    return deep_out, fast_out


def build_nocode_pack(teacher, rng, per_make=7):
    out_d_p = os.path.join(DATA_DIR, "sft_nocode_deep.jsonl")
    out_f_p = os.path.join(DATA_DIR, "sft_nocode_fast.jsonl")
    if os.path.isfile(out_d_p) and len(load_jsonl(out_d_p)) >= 80:
        print(f"[SKIP] No-code pack already built ({out_d_p})", flush=True)
        return load_jsonl(out_d_p), load_jsonl(out_f_p)

    deep_out, fast_out = [], []
    print(f"\n=== [2/6] Verified NO-CODE Community Fixes across {len(bdd.ALL_MAKES)} makes ===", flush=True)
    for make in bdd.ALL_MAKES:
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
        got_d = got_f = 0
        for tid, year, model, engine, title, fix, comp, oq in cands:
            if got_d >= per_make and got_f >= per_make:
                break
            if is_holdout(make, f"{year} {model} {title}"):
                continue
            syms = [f"{s[0]} ({s[1]})" if s[1] else s[0] for s in conn.execute("SELECT symptom, condition FROM comm_symptom WHERE thread_id=? LIMIT 5", (tid,)) if s[0]]
            tests = [f"{x[0]} [{x[1] or 'check'}] -> {x[2] or x[3] or ''}".strip() for x in conn.execute("SELECT test, tool, result, status FROM comm_test WHERE thread_id=? LIMIT 4", (tid,)) if x[0]]
            ruled = [r[0] for r in conn.execute("SELECT component FROM comm_ruled_out WHERE thread_id=? LIMIT 4", (tid,)) if r[0]]
            if not syms:
                continue
            veh = " ".join(str(x) for x in (year, make.replace("_", " ").title(), model, engine) if x).strip()
            sym_str, ruled_str = "; ".join(syms), ", ".join(ruled)
            kb_ctx = safe_kb_ctx(make, model or "", [], sym_str)
            comm_lines = [f"[COMMUNITY REPORTS — Confirmed No-Code Fix ({veh})]", f"Reported symptoms: {sym_str}"]
            if tests:
                comm_lines.append("Diagnostic checks: " + "; ".join(tests))
            if ruled:
                comm_lines.append("Ruled out: " + ruled_str)
            comm_lines.append(f"Confirmed root cause / fix ({comp or 'verified'}): {fix}")
            if oq:
                comm_lines.append(f"Owner report: {oq[:220]}")
            full_ctx = f"{kb_ctx}\n\n" + "\n".join(comm_lines) if kb_ctx else "\n".join(comm_lines)
            case_text = bdd.build_case_text(veh, [], "", sym_str, ruled_out=ruled_str)
            case_dict = {"dtcs": [], "ruled_out": ruled_str, "vehicle": veh}

            if got_d < per_make:
                p_deep = P.verdict_pass1_prompt("", case_text, full_ctx, most=3, flagged=False, gate=False)
                ans_d = bdd.ollama_chat(teacher, P.DEEP_SYSTEM, [{"role": "user", "content": p_deep}], temperature=0.2, num_predict=920, num_ctx=4096)
                ok_d, _ = bdd.validate_verdict(ans_d, p_deep, case_dict, expect_stop=False)
                if ok_d:
                    deep_out.append({
                        "source": "nocode_deep", "make": make, "tid": tid,
                        "messages": [{"role": "system", "content": P.DEEP_SYSTEM}, {"role": "user", "content": p_deep}, {"role": "assistant", "content": ans_d.strip()}],
                    })
                    got_d += 1
            if got_f < per_make:
                p_fast = P.chat_prompt(case_text, full_ctx, rng.choice(NOCODE_FOLLOWUPS))
                ans_f = bdd.ollama_chat(teacher, P.FAST_SYSTEM, [{"role": "user", "content": p_fast}], temperature=0.25, num_predict=360, num_ctx=4096)
                ok_f, _ = validate_chat_v2(ans_f, p_fast)
                if ok_f:
                    fast_out.append({
                        "source": "nocode_fast", "make": make, "tid": tid,
                        "messages": [{"role": "system", "content": P.FAST_SYSTEM}, {"role": "user", "content": p_fast}, {"role": "assistant", "content": ans_f.strip()}],
                    })
                    got_f += 1
        conn.close()
        print(f"  [NO-CODE {make:14s}] d={got_d} f={got_f}", flush=True)

    write_jsonl(out_d_p, deep_out)
    write_jsonl(out_f_p, fast_out)
    return deep_out, fast_out


def build_stackexchange_pack(teacher, rng, target_d=120, target_f=150):
    out_d_p = os.path.join(DATA_DIR, "sft_se_deep.jsonl")
    out_f_p = os.path.join(DATA_DIR, "sft_se_fast.jsonl")
    if os.path.isfile(out_d_p) and len(load_jsonl(out_d_p)) >= 60:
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
        ctx = f"[COMMUNITY REPORTS — Peer-Reviewed Master Tech Answer (StackExchange +{score}, {tags})]\n{ab}"
        case_dict = {"dtcs": dtcs, "ruled_out": "", "vehicle": "Vehicle described in owner notes"}

        if len(deep_out) < target_d:
            p_d = P.verdict_pass1_prompt("", case_text, ctx, most=3, flagged=False, gate=False)
            ans_d = bdd.ollama_chat(teacher, P.DEEP_SYSTEM, [{"role": "user", "content": p_d}], temperature=0.2, num_predict=920, num_ctx=4096)
            ok_d, _ = bdd.validate_verdict(ans_d, p_d, case_dict, expect_stop=False)
            if ok_d:
                deep_out.append({
                    "source": "se_deep", "qid": qid,
                    "messages": [{"role": "system", "content": P.DEEP_SYSTEM}, {"role": "user", "content": p_d}, {"role": "assistant", "content": ans_d.strip()}],
                })
        if len(fast_out) < target_f:
            p_f = P.chat_prompt(case_text, ctx, rng.choice(bdd.CHAT_FOLLOWUPS if dtcs else NOCODE_FOLLOWUPS))
            ans_f = bdd.ollama_chat(teacher, P.FAST_SYSTEM, [{"role": "user", "content": p_f}], temperature=0.25, num_predict=360, num_ctx=4096)
            ok_f, _ = validate_chat_v2(ans_f, p_f)
            if ok_f:
                fast_out.append({
                    "source": "se_fast", "qid": qid,
                    "messages": [{"role": "system", "content": P.FAST_SYSTEM}, {"role": "user", "content": p_f}, {"role": "assistant", "content": ans_f.strip()}],
                })
        if idx % 25 == 0:
            print(f"  [SE {idx}/{len(pool)}] d={len(deep_out)}/{target_d} f={len(fast_out)}/{target_f}", flush=True)

    write_jsonl(out_d_p, deep_out)
    write_jsonl(out_f_p, fast_out)
    return deep_out, fast_out


def build_debate_wildcard_handoff_pack(teacher, rng, v1_deep, target_debate=120, target_wild=120, target_steps=100, target_handoff=50):
    out_p = os.path.join(DATA_DIR, "sft_modes_deep.jsonl")
    if os.path.isfile(out_p) and len(load_jsonl(out_p)) >= 200:
        print(f"[SKIP] Debate/Wildcard/Steps/Handoff pack already built ({out_p})", flush=True)
        return load_jsonl(out_p)

    cases = []
    for r in v1_deep:
        u = r["messages"][1]["content"]
        m = re.search(r"CASE:\n(.*?)\n\nFSM DATA:\n(.*?)\n\n(?:Write a ranked|YOUR FIRST-PASS)", u, re.S)
        if m:
            cases.append((m.group(1).strip(), m.group(2).strip()))
    rng.shuffle(cases)
    out = []
    n_deb = n_wild = n_steps = n_hand = 0

    print(f"\n=== [4/6] Building /debate, /wildcard, verdict_steps & handoff modes (pool={len(cases)}) ===", flush=True)
    for idx, (case_text, ctx) in enumerate(cases, 1):
        if n_deb >= target_debate and n_wild >= target_wild and n_steps >= target_steps and n_hand >= target_handoff:
            break

        deb_ans = ""
        if n_deb < target_debate:
            q = rng.choice(DEBATE_QUESTIONS)
            p_deb = P.debate_prompt(case_text, ctx, q or "What is causing the symptoms in this case?", asked=bool(q))
            ans = bdd.ollama_chat(teacher, P.DEEP_SYSTEM, [{"role": "user", "content": p_deb}], temperature=0.25, num_predict=750, num_ctx=4096)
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
            p_wild = P.wildcard_prompt(case_text, ctx, "What else could this be?")
            ans = bdd.ollama_chat(teacher, P.DEEP_SYSTEM, [{"role": "user", "content": p_wild}], temperature=0.45, num_predict=820, num_ctx=4096)
            ok, _ = validate_wildcard(ans, p_wild)
            if ok:
                wild_ans = ans.strip()
                out.append({
                    "source": "wildcard",
                    "messages": [{"role": "system", "content": P.DEEP_SYSTEM}, {"role": "user", "content": p_wild}, {"role": "assistant", "content": wild_ans}],
                })
                n_wild += 1

        if n_hand < target_handoff and (deb_ans or wild_ans):
            extra = ""
            if deb_ans:
                extra += "\nSaved debate (competing explanations weighed, unresolved):\n" + deb_ans[:900]
            if wild_ans:
                extra += "\nSaved wildcard ideas (long shots; unproven, weigh against the evidence):\n" + wild_ans[:900]
            h_case = case_text + extra
            dtcs = re.findall(r"\b[PBCUV][0-3][0-9A-F]{3}\b", case_text.upper())
            p_h = P.verdict_pass1_prompt("", h_case, ctx, most=3, flagged=False, gate=False)
            ans_h = bdd.ollama_chat(teacher, P.DEEP_SYSTEM, [{"role": "user", "content": p_h}], temperature=0.15, num_predict=920, num_ctx=4096)
            ok_h, _ = bdd.validate_verdict(ans_h, p_h, {"dtcs": dtcs, "ruled_out": "", "vehicle": ""}, expect_stop=False)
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
                p_chk = VS.check_prompt("", case_text, ctx, cands[0])
                ans_chk = bdd.ollama_chat(teacher, P.DEEP_SYSTEM, [{"role": "user", "content": p_chk}], temperature=0.1, num_predict=260, num_ctx=4096)
                parsed = VS.parse_check(ans_chk)
                if parsed.get("parsed") and not faithfulness.check(ans_chk, p_chk)[0]:
                    out.append({
                        "source": "verdict_steps_check",
                        "messages": [{"role": "system", "content": P.DEEP_SYSTEM}, {"role": "user", "content": p_chk}, {"role": "assistant", "content": ans_chk.strip()}],
                    })
                n_steps += 1

        if idx % 20 == 0:
            print(f"  [MODES {idx}/{len(cases)}] debate={n_deb}/{target_debate} wild={n_wild}/{target_wild} steps={n_steps}/{target_steps} handoff={n_hand}/{target_handoff}", flush=True)

    write_jsonl(out_p, out)
    return out


def build_sop_pack(teacher, rng, target_sop=90):
    out_p = os.path.join(DATA_DIR, "sft_sop_deep.jsonl")
    if os.path.isfile(out_p) and len(load_jsonl(out_p)) >= 50:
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
            ret = Retriever(dbp)
        except Exception:
            continue
        try:
            rng.shuffle(jobs)
            got_m = 0
            for job in jobs:
                if got_m >= 4 or len(out) >= target_sop:
                    break
                hits = ret.search_fsm(f"{job} removal installation", limit=3) if hasattr(ret, "search_fsm") else []
                if not hits:
                    continue
                fsm_texts = [f"[FSM: {h.get('title','')}]\n{(h.get('body') or h.get('text') or '')[:850]}" for h in hits[:3] if not is_holdout(make, str(h))]
                if not fsm_texts:
                    continue
                specs = (ret.specs(job, limit=12) if hasattr(ret, "specs") else [])[:10]
                p_sop = P.sop_prompt(f"{make.replace('_',' ').title()} — {job}", fsm_texts, specs)
                ans = bdd.ollama_chat(teacher, P.DEEP_SYSTEM, [{"role": "user", "content": p_sop}], temperature=0.15, num_predict=920, num_ctx=4096)
                ok, _ = validate_sop(ans, p_sop)
                if ok:
                    out.append({
                        "source": "sop", "make": make, "job": job,
                        "messages": [{"role": "system", "content": P.DEEP_SYSTEM}, {"role": "user", "content": p_sop}, {"role": "assistant", "content": ans.strip()}],
                    })
                    got_m += 1
        finally:
            ret.close()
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
    if os.path.isfile(out_p) and len(load_jsonl(out_p)) >= 60:
        print(f"[SKIP] Field curveballs pack already built ({out_p})", flush=True)
        return load_jsonl(out_p)

    out = []
    print(f"\n=== [5b/6] Building Free-Form /q & Driveway Field Curveballs (target={target_q + target_pivots}) ===", flush=True)
    qs = list(FIELD_QUICK_QUESTIONS)
    rng.shuffle(qs)
    for idx, q in enumerate(qs[:target_q], 1):
        p = P.quick_question_prompt(q)
        ans = bdd.ollama_chat(teacher, P.FAST_SYSTEM, [{"role": "user", "content": p}], temperature=0.25, num_predict=360, num_ctx=4096)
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
        ans = bdd.ollama_chat(teacher, P.FAST_SYSTEM, [{"role": "user", "content": p}], temperature=0.25, num_predict=360, num_ctx=4096)
        ok, _ = validate_chat_v2(ans, p)
        if ok:
            out.append({
                "source": "field_curveball_pivot",
                "messages": [{"role": "system", "content": P.FAST_SYSTEM}, {"role": "user", "content": p}, {"role": "assistant", "content": ans.strip()}],
            })
            got_p += 1
    print(f"  [FIELD CURVEBALLS] total={len(out)} (quick_q={len(out)-got_p}, pivots={got_p})", flush=True)
    write_jsonl(out_p, out)
    return out


def reformat_v1_deep(rows):
    """Align existing sft_deep system and user prompt wrappers with app/ui/prompts.py."""
    out = []
    for r in rows:
        m = [dict(x) for x in r["messages"]]
        if len(m) < 3:
            continue
        m[0]["content"] = P.DEEP_SYSTEM
        u = m[1]["content"]
        m1 = re.match(r"(?s)^(.*?)CASE:\n(.*?)\n\nFSM DATA:\n(.*?)\n\nWrite a ranked work plan for this car\.(.*)$", u)
        if m1:
            top, case_t, ctx_t, tail = m1.group(1), m1.group(2), m1.group(3), m1.group(4)
            flagged = top.startswith("DATA CHECK")
            gate = "NEEDS MORE DATA:" in tail
            maint = "=== ALSO DO: maintenance ===" in tail
            m[1]["content"] = P.verdict_pass1_prompt(top, case_t, ctx_t, most=3, flagged=flagged, gate=gate, maint=maint)
        else:
            u2 = u.replace("Keep each issue under 120 words.", "Keep each issue under 130 words.")
            m[1]["content"] = u2
        nr = dict(r)
        nr["messages"] = m
        out.append(nr)
    return out


def reformat_v1_fast(rows):
    """Align existing sft_fast system and user prompt wrappers with prompts.chat_prompt()."""
    out = []
    for r in rows:
        m = [dict(x) for x in r["messages"]]
        if len(m) < 3:
            continue
        m[0]["content"] = P.FAST_SYSTEM
        u = m[1]["content"]
        mf = re.match(r"(?s)^(.*?)CASE:\n(.*?)\n\nFSM DATA[^\n]*:\n(.*?)\n\n(?:CONVERSATION SO FAR:\n(.*?)\n\n)?Mechanic:\s*(.*?)\n\(", u)
        if mf:
            dc = mf.group(1).strip()
            case_t, ctx_t = mf.group(2).strip(), mf.group(3).strip()
            hist = [ln for ln in (mf.group(4) or "").splitlines() if ln.strip()]
            msg = mf.group(5).strip()
            m[1]["content"] = P.chat_prompt(case_t, ctx_t, msg, hist_lines=hist or None, dc=dc)
        nr = dict(r)
        nr["messages"] = m
        out.append(nr)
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


def build_testdrive_telemetry_pack(teacher, rng, target_deep=60, target_fast=48, target_debate=24):
    out_d_p = os.path.join(DATA_DIR, "sft_testdrive_v2_deep.jsonl")
    out_f_p = os.path.join(DATA_DIR, "sft_testdrive_v2_fast.jsonl")
    if os.path.isfile(out_d_p) and len(load_jsonl(out_d_p)) >= 40:
        print(f"[SKIP] Test-drive telemetry pack already built ({out_d_p})", flush=True)
        return load_jsonl(out_d_p), load_jsonl(out_f_p)

    deep_out, fast_out = [], []
    n_v = n_deb = 0
    print(f"\n=== [5c/6] Building Test-Drive Live Telemetry Time-Series Pack (12 patterns x multi-make) ===", flush=True)
    combos = [(pat, veh) for pat in TESTDRIVE_PATTERNS for veh in TESTDRIVE_VEHICLES]
    rng.shuffle(combos)

    for idx, ((pname, dtcs, syms, samples, physics_note), (make, veh)) in enumerate(combos, 1):
        if n_v >= target_deep and len(fast_out) >= target_fast and n_deb >= target_debate:
            break
        jittered = []
        for t, c_str, live_s in samples:
            j_s = re.sub(
                r"([SL]TFT1 )([+-]?\d+\.\d+)",
                lambda m: f"{m.group(1)}{float(m.group(2)) + rng.uniform(-0.8, 0.8):.1f}",
                live_s,
            )
            j_s = re.sub(
                r"\b(RPM|LOAD|ECT|MAF|MAP) (\d+(?:\.\d+)?)",
                lambda m: f"{m.group(1)} {float(m.group(2)) * rng.uniform(0.96, 1.04):.{1 if '.' in m.group(2) else 0}f}",
                j_s,
            )
            jittered.append((t, c_str, j_s))
        drv_txt = live_data.drive_summary(jittered, max_rows=10, max_chars=1800)
        if not drv_txt:
            continue
        case_text = bdd.build_case_text(veh, dtcs, "", syms) + "\nTest drive:\n" + drv_txt
        kb_ctx = safe_kb_ctx(make, veh, dtcs, syms)
        full_ctx = kb_ctx or ""
        case_dict = {"dtcs": dtcs, "ruled_out": "", "vehicle": veh}

        if n_v < target_deep:
            p_d = P.verdict_pass1_prompt("", case_text, full_ctx, most=3, flagged=False, gate=False)
            ans_d = bdd.ollama_chat(teacher, P.DEEP_SYSTEM, [{"role": "user", "content": p_d}], temperature=0.2, num_predict=920, num_ctx=4096)
            ok_d, _ = bdd.validate_verdict(ans_d, p_d, case_dict, expect_stop=False)
            if ok_d:
                deep_out.append({
                    "source": "testdrive_verdict", "pattern": pname, "make": make, "reference": physics_note,
                    "messages": [{"role": "system", "content": P.DEEP_SYSTEM}, {"role": "user", "content": p_d}, {"role": "assistant", "content": ans_d.strip()}],
                })
                n_v += 1

        if len(fast_out) < target_fast:
            p_f = P.chat_prompt(case_text, full_ctx, rng.choice(TESTDRIVE_CHAT_QS))
            ans_f = bdd.ollama_chat(teacher, P.FAST_SYSTEM, [{"role": "user", "content": p_f}], temperature=0.25, num_predict=360, num_ctx=4096)
            ok_f, _ = validate_chat_v2(ans_f, p_f)
            if ok_f:
                fast_out.append({
                    "source": "testdrive_fast", "pattern": pname, "make": make, "reference": physics_note,
                    "messages": [{"role": "system", "content": P.FAST_SYSTEM}, {"role": "user", "content": p_f}, {"role": "assistant", "content": ans_f.strip()}],
                })

        if n_deb < target_debate and pname in ("vacuum_leak", "weak_fuel_pump", "skewed_maf", "radiator_fan_failure", "overheat_under_load", "plugged_catalyst"):
            p_deb = P.debate_prompt(case_text, full_ctx, "Weigh the competing causes based on how the test-drive telemetry shifted across idle, cruise, and high load.", asked=True)
            ans_deb = bdd.ollama_chat(teacher, P.DEEP_SYSTEM, [{"role": "user", "content": p_deb}], temperature=0.25, num_predict=920, num_ctx=4096)
            ok_deb, _ = validate_debate(ans_deb, p_deb)
            if ok_deb:
                deep_out.append({
                    "source": "testdrive_debate", "pattern": pname, "make": make, "reference": physics_note,
                    "messages": [{"role": "system", "content": P.DEEP_SYSTEM}, {"role": "user", "content": p_deb}, {"role": "assistant", "content": ans_deb.strip()}],
                })
                n_deb += 1

        if idx % 20 == 0:
            print(f"  [TEST-DRIVE {idx}/{len(combos)}] verdict={n_v}/{target_deep} fast={len(fast_out)}/{target_fast} debate={n_deb}/{target_debate}", flush=True)

    write_jsonl(out_d_p, deep_out)
    write_jsonl(out_f_p, fast_out)
    return deep_out, fast_out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--teacher", default="qwen3.6:35b-a3b-q4_K_M")
    ap.add_argument("--heavy-teacher", default="qwen3.6:35b-a3b-q4_K_M", help="Teacher for Debate & Wildcard (can use qwen3-next:80b-a3b-instruct-q4_K_M)")
    ap.add_argument("--per-make", type=int, default=7)
    ap.add_argument("--holdout", default="", help="Space-separated terms to exclude for blind eval (e.g. '2005 honda civic')")
    ap.add_argument("--seed", type=int, default=20261202)
    a = ap.parse_args()
    HOLDOUT_TERMS[:] = [t.lower() for t in a.holdout.split() if t.strip()]

    t0 = time.time()
    rng = random.Random(a.seed)
    v1_deep = load_jsonl(os.path.join(DATA_DIR, "sft_deep.jsonl"))
    v1_fast = load_jsonl(os.path.join(DATA_DIR, "sft_fast.jsonl"))

    yt_d, yt_f = build_youtube_pack(a.teacher, rng)
    nc_d, nc_f = build_nocode_pack(a.teacher, rng, per_make=a.per_make)
    se_d, se_f = build_stackexchange_pack(a.teacher, rng)
    modes_d = build_debate_wildcard_handoff_pack(a.heavy_teacher, rng, v1_deep)
    sop_d = build_sop_pack(a.teacher, rng)
    field_f = build_field_curveballs_pack(a.teacher, rng, v1_fast)
    td_d, td_f = build_testdrive_telemetry_pack(a.teacher, rng)

    deep_v2 = reformat_v1_deep(v1_deep) + yt_d + nc_d + se_d + modes_d + sop_d + td_d
    fast_v2 = reformat_v1_fast(v1_fast) + yt_f + nc_f + se_f + field_f + td_f
    write_jsonl(os.path.join(DATA_DIR, "sft_deep_v2.jsonl"), deep_v2)
    write_jsonl(os.path.join(DATA_DIR, "sft_fast_v2.jsonl"), fast_v2)

    print("\n=== [6/6] Building 512-case Multi-Mode RKLLM Calibration Pack ===", flush=True)
    calib_pool = []
    for r in deep_v2 + fast_v2:
        ms = r["messages"]
        if len(ms) >= 3:
            calib_pool.append({"input": ms[1]["content"][:3200], "target": ms[2]["content"][:1600]})
    rng.shuffle(calib_pool)
    calib_512 = calib_pool[:512]
    with open(os.path.join(DATA_DIR, "calibration_prompts_v2.json"), "w", encoding="utf-8") as cf:
        json.dump(calib_512, cf, indent=1)

    print(
        f"\n=== ALL-MODES V2 HYBRID DATASET COMPLETE in {(time.time()-t0)/60:.1f} min ===\n"
        f"  YouTube       : deep={len(yt_d)}, fast={len(yt_f)}\n"
        f"  No-code 27mk  : deep={len(nc_d)}, fast={len(nc_f)}\n"
        f"  StackEx diag  : deep={len(se_d)}, fast={len(se_f)}\n"
        f"  Deb/Wild/Step : {len(modes_d)}\n"
        f"  SOP           : {len(sop_d)}\n"
        f"  Field /q+piv  : {len(field_f)}\n"
        f"  Test-Drive TD : deep={len(td_d)}, fast={len(td_f)}\n"
        f"  sft_deep_v2   : {len(deep_v2)} rows\n"
        f"  sft_fast_v2   : {len(fast_v2)} rows\n"
        f"  calib_v2      : {len(calib_512)} RKLLM grq calibration cases",
        flush=True,
    )


if __name__ == "__main__":
    main()
