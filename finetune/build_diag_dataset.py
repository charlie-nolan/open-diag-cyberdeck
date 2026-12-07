#!/usr/bin/env python3
"""
Build a multi-make, faithfulness-verified SFT + DPO diagnostic dataset for Cyberdeck RKLLM models
(Qwen3-4B-Instruct-2507 for DEEP verdicts + brainstorm; Qwen3-1.7B for FAST conversational chat).

Uses the EXACT runtime system prompts (DEEP_SYSTEM, FAST_SYSTEM, CHAT_STYLE), CASE format,
Final Diagnosis Pass 1 / Pass 2 (OPINION CHECK) / NEEDS MORE DATA prompts, and strict Python gates
(`app/faithfulness.py`, `app/answer_check.py`, exact format parser, and token conciseness limits).

Supports optional `--holdout "make model year"` filtering so held-out test vehicles stay unseen.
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
KB_DIR = os.path.join(ROOT, "kb")
sys.path[:0] = [os.path.join(ROOT, "app"), KB_DIR]

import answer_check
import community_ref
import faithfulness
import live_data
from kb_retriever import Retriever

ALL_MAKES = [
    "subaru", "chevrolet", "toyota", "honda", "ford", "nissan", "jeep", "dodge",
    "hyundai", "kia", "gmc", "mazda", "volkswagen", "acura", "lexus", "bmw",
    "volvo", "audi", "mercedes_benz", "chrysler", "buick", "cadillac", "lincoln",
    "scion", "infiniti", "mitsubishi", "mini",
]

FAST_SYSTEM = (
    "You are an experienced mechanic talking a colleague through a car problem. The vehicle is the one "
    "named in the CASE. Reply like a conversation: answer exactly what was asked in a few plain "
    "sentences, no headings, no lists, no summary. Prefer cheap checks before parts. Use the FSM "
    "data when it helps; if it doesn't cover the question, say so in one sentence. Never invent "
    "torque specs, pinouts or part numbers. Use the manual's diagnostic tree as your guide and the "
    "live data meanings the deck worked out. Never invent facts about the car: if you don't know, "
    'say "I don\'t know" and what test would tell. An FSM excerpt about an unrelated part is not '
    "evidence; ignore it."
)

CHAT_STYLE = (
    "(Answer the mechanic's last line conversationally in 2-5 sentences, no headings or lists. "
    "Let the manual's diagnostic tree guide what you suggest checking next, but talk it through in "
    "your own words instead of reciting steps. "
    "Only say what the CASE, FSM DATA or well-known mechanics support; if you don't know, say so and "
    "name the test that would tell. Don't assume anything the case doesn't say.)"
)

DEEP_SYSTEM = (
    "You are a master automotive technician. The vehicle is the one named in the CASE. Trust, in order: the "
    "manual's diagnostic procedure, the diagnostic card, other manual pages, then general knowledge. "
    "Use the live data meanings the deck worked out instead of judging raw numbers. Base conclusions on the "
    "evidence and FSM excerpts provided. If the evidence does not support a conclusion, say what "
    "test is still needed. Never invent torque specs, pinouts or part numbers; only use values "
    "that appear in the provided data."
)

TELEM_SCENARIOS = [
    ("lean_idle", "RPM 750 | ECT 88 C | STFT1 14.8 % | LTFT1 19.5 % | MAF 2.6 g/s | MAP 36 kPa | VOLTS 14.1 V"),
    ("rich_idle", "RPM 720 | ECT 89 C | STFT1 -12.5 % | LTFT1 -16.4 % | MAF 4.8 g/s | MAP 34 kPa | VOLTS 14.0 V"),
    ("cold_thermostat", "RPM 780 | ECT 62 C | STFT1 2.3 % | LTFT1 3.1 % | MAP 34 kPa | VOLTS 14.2 V"),
    ("overheat", "RPM 850 | ECT 114 C | IAT 45 C | VOLTS 13.9 V"),
    ("no_charge", "RPM 800 | ECT 85 C | VOLTS 11.6 V | STFT1 1.5 % | LTFT1 0.8 %"),
    ("weak_vacuum", "RPM 760 | ECT 87 C | MAP 54 kPa | STFT1 11.7 % | LTFT1 15.6 % | VOLTS 14.1 V"),
    ("normal_warm", "RPM 740 | ECT 89 C | STFT1 0.8 % | LTFT1 1.6 % | MAP 31 kPa | VOLTS 14.2 V"),
    ("dead_o2", "RPM 750 | ECT 90 C | O2 B1S1 0.45 V | STFT1 0.0 % | LTFT1 1.5 % | VOLTS 14.1 V"),
]

COMMON_OPINIONS = [
    "Customer thinks it needs a new catalytic converter because AutoZone scanned the code.",
    "Previous shop guessed the ECM is bad without checking wiring or power/ground.",
    "Buddy told the owner to just throw a new MAF sensor at it.",
    "Owner suspects the fuel pump is failing and wants to replace it first.",
    "Parts store printout recommended replacing all ignition coils and spark plugs.",
    "Previous mechanic suspected a blown head gasket without running a block test.",
]

CHAT_FOLLOWUPS = [
    "Where should I put my multimeter or scan tool first before ordering anything?",
    "Could it just be a vacuum leak or bad ground instead of the main sensor?",
    "Customer already replaced the spark plugs last month — what's my quickest next check?",
    "What's the exact torque spec for the mounting bolts on this part?",
    "The live fuel trims drop back toward zero when I hold it at 2500 RPM — what does that tell us?",
    "If I unplug the sensor and the engine runs smoother, does that prove the sensor is bad?",
    "Owner's friend swears it's the ECM — should I even consider that yet?",
    "What resistance or voltage should I see when testing this circuit?",
]


TEACHER_API = "ollama"
TEACHER_URL = "http://127.0.0.1:11434"
TEACHER_THINK_BUDGET = 0
_CACHED_MODEL_ID = {}


def configure_teacher(api="ollama", url=None, think_budget=0):
    global TEACHER_API, TEACHER_URL, TEACHER_THINK_BUDGET
    TEACHER_API = (api or "ollama").strip().lower()
    if url:
        TEACHER_URL = url.rstrip("/")
    elif TEACHER_API == "openai":
        TEACHER_URL = "http://127.0.0.1:8080/v1"
    else:
        TEACHER_URL = "http://127.0.0.1:11434"
    TEACHER_THINK_BUDGET = int(think_budget or 0)


def _resolve_openai_model(base_url, model):
    if model and model not in ("auto", "qwen4"):
        return model
    if base_url in _CACHED_MODEL_ID:
        return _CACHED_MODEL_ID[base_url]
    try:
        with urllib.request.urlopen(f"{base_url}/models", timeout=10) as resp:
            d = json.loads(resp.read())
        mid = (d.get("data") or [{}])[0].get("id") or model
        if mid:
            _CACHED_MODEL_ID[base_url] = mid
            return mid
    except Exception:
        pass
    return model or "default"


def _strip_think(text):
    t = text or ""
    if "</think>" in t:
        t = re.sub(r"(?s)^.*?</think>\s*", "", t)
    elif "<think>" in t:
        t = ""
    return t.strip()


def ollama_chat(model, system, messages, temperature=0.2, num_predict=700, num_ctx=4096,
                url=None, api=None, think_budget=None):
    use_api = (api or TEACHER_API).strip().lower()
    use_url = (url or TEACHER_URL).rstrip("/")
    if use_url.endswith("/v1"):
        use_api = "openai"
    tb = TEACHER_THINK_BUDGET if think_budget is None else int(think_budget)
    full_msgs = [{"role": "system", "content": system}] + messages

    if use_api == "openai":
        base_url = use_url if use_url.endswith("/v1") else f"{use_url}/v1"
        mid = _resolve_openai_model(base_url, model)
        payload = {"model": mid, "messages": full_msgs, "stream": False}
        if tb > 0:
            payload.update({
                "temperature": 1.0,
                "top_p": 0.95,
                "top_k": 20,
                "min_p": 0.0,
                "presence_penalty": 0.0,
                "max_tokens": int(num_predict) + tb,
                "reasoning_budget_tokens": tb,
                "chat_template_kwargs": {"enable_thinking": True, "reasoning_effort": "low"},
            })
        else:
            payload.update({
                "temperature": temperature,
                "max_tokens": int(num_predict),
                "reasoning_budget_tokens": 0,
                "chat_template_kwargs": {"enable_thinking": False},
            })
        endpoint = f"{base_url}/chat/completions"
    else:
        payload = {
            "model": model,
            "stream": False,
            "think": False,
            "options": {"temperature": temperature, "num_predict": num_predict, "num_ctx": num_ctx},
            "messages": full_msgs,
        }
        endpoint = f"{use_url}/api/chat"

    raw_body = json.dumps(payload).encode("utf-8")
    for attempt in range(4):
        req = urllib.request.Request(
            endpoint,
            data=raw_body,
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=600) as resp:
                d = json.loads(resp.read())
            if use_api == "openai":
                msg = (d.get("choices") or [{}])[0].get("message") or {}
                return _strip_think(msg.get("content") or "")
            return (d.get("message") or {}).get("content") or ""
        except Exception as exc:
            wait = (attempt + 1) * 5
            print(f"  [{use_api} retry {attempt+1}/4] {type(exc).__name__}: {exc} (sleep {wait}s)", flush=True)
            time.sleep(wait)
    return ""


def parse_verdict_issues(text):
    issues = []
    blocks = re.split(r"(?im)^\s*=+\s*ISSUE\s+\d+\s*:\s*(.+?)\s*=+\s*$", text or "")
    for i in range(1, len(blocks) - 1, 2):
        name = blocks[i].strip()
        body = blocks[i + 1]
        item = {"name": name}
        for k in ("WHY HERE", "FOR", "AGAINST", "TEST", "REPAIR", "PARTS"):
            m = re.search(rf"(?im)^\s*{k}\s*:\s*(.+?)(?=\n\s*(?:WHY HERE|FOR|AGAINST|TEST|REPAIR|PARTS|===)|\Z)", body, re.S)
            item[k] = m.group(1).strip() if m else ""
        issues.append(item)
    return issues


def validate_verdict(answer, prompt, case_dict, expect_stop=False, expect_opinion=False):
    text = (answer or "").strip()
    if not text or len(text) < 40:
        return False, "empty"
    if len(text.split()) > 680:
        return False, f"too_long ({len(text.split())} words)"
    probs, _ = faithfulness.check(text, prompt)
    if probs:
        return False, f"faithfulness:{len(probs)} ({probs[0][:80]})"
    if expect_stop:
        if not re.search(r"(?m)^NEEDS MORE DATA\s*:", text):
            return False, "missing_NEEDS_MORE_DATA"
        if not re.search(r"(?m)^TEST\s*:", text):
            return False, "missing_TEST"
        if re.search(r"(?im)^===\s*ISSUE", text):
            return False, "issued_when_should_stop"
        return True, "ok"
    if expect_opinion and not re.search(r"(?m)^OPINION CHECK\s*:", text):
        return False, "missing_OPINION_CHECK"
    if not re.search(r"(?m)^SUMMARY\s*:", text):
        return False, "missing_SUMMARY"
    issues = parse_verdict_issues(text)
    if not (1 <= len(issues) <= 3):
        return False, f"bad_issue_count:{len(issues)}"
    for iss in issues:
        for req_k in ("WHY HERE", "FOR", "AGAINST", "TEST", "REPAIR", "PARTS"):
            if not iss.get(req_k):
                return False, f"missing_field:{req_k}"
    ac = answer_check.check(issues, case_dict)
    if ac:
        return False, f"answer_check:{ac[0][:80]}"
    return True, "ok"


def validate_chat(answer, prompt):
    text = (answer or "").strip()
    if not text or len(text) < 30:
        return False, "empty"
    if len(text.split()) > 155:
        return False, f"too_long ({len(text.split())} words)"
    if re.search(r"(?m)^\s*(?:#{1,6}\s|[-*•]\s|\d+[.)]\s|===|SUMMARY:|ISSUE\s+\d)", text):
        return False, "has_headings_or_list"
    probs, _ = faithfulness.check(text, prompt)
    if probs:
        return False, f"faithfulness:{len(probs)} ({probs[0][:80]})"
    return True, "ok"


def build_case_text(vehicle, codes, telem_str, symptoms, ruled_out="", history="", suspect=""):
    lines = [
        f"Vehicle: {vehicle}",
        f"DTCs: {', '.join(codes) if codes else '(none)'}",
        f"Live data: {telem_str or '(none)'}",
        f"Symptoms: {symptoms or '(none)'}",
        f"Verified good / ruled out: {ruled_out or '(none)'}",
    ]
    if suspect:
        lines.append(f"Suspect / known defects: {suspect}")
    lines.append(f"History: {history or '(none)'}")
    out = "\n".join(lines)
    if telem_str:
        meaning = live_data.explain(telem_str)
        if meaning:
            out += "\nWhat the live data means (worked out by the deck, generic ranges):\n" + "\n".join(f"- {m}" for m in meaning)
    return out


def make_verdict_pass1_prompt(case_text, ctx, gate=True, flagged_block=""):
    top = f"{flagged_block}\n\n" if flagged_block else ""
    flagged = flagged_block.startswith("DATA CHECK")
    return (
        f"{top}CASE:\n{case_text}\n\nFSM DATA:\n{ctx or '(none)'}\n\n"
        "Write a ranked work plan for this car. Cover every code in the case.\n"
        "- Up to 3 ISSUES, only as many as the evidence supports; one is right when one cause "
        "explains everything. Separate faults (or a second part that also has to be bought) are separate "
        "issues.\n"
        "- Order: rank by the evidence. When two causes fit the evidence equally well, the one with the "
        "cheaper or quicker test goes first. Say why each one sits where it does.\n"
        "- Every idea the mechanic states in their notes gets its own issue with the evidence for and "
        "against it, even if you rank it low.\n"
        "- A part they say they replaced or checked is never issue 1. List it last, as a recheck, only "
        "if the evidence still points at it, and say why.\n"
        "- [REPORTED CAUSES] and [COMMUNITY REPORTS] are supporting evidence, ranked below the manual: an "
        "owner-reported cause is never ISSUE 1 unless the manual's procedure or the case's own readings "
        "point there too, and then cite that step or reading.\n"
        + ("- Don't build an issue on a reading, code or part the DATA CHECK above flags.\n" if flagged else "")
        + (
            "- If the evidence is too thin to rank causes (or the readings it would rest on are flagged "
            "above), don't guess: write only\nNEEDS MORE DATA: <one line: what is missing>\nTEST: <a test "
            "or reading to get, and what each result would mean> (one line each, up to 5)\nand stop.\n"
            if gate
            else ""
        )
        + "- Use only the case, live data and manual text above, and quote the real numbers. Never write "
        "part numbers or prices: the deck adds them from its database.\n\n"
        "Write exactly this format:\n"
        "SUMMARY: <2-3 sentences: how many problems, and the order to work in>\n"
        "=== ISSUE 1: <short name> ===\n"
        "WHY HERE: <why it's ranked here>\n"
        "FOR: <evidence that fits>\n"
        "AGAINST: <evidence that doesn't fit, or none>\n"
        "TEST: <the test that confirms or clears it, and what each result means>\n"
        "REPAIR: <the job if confirmed, in a few words, e.g. replace front brake pads>\n"
        "PARTS: <part names only, comma separated, e.g. thermostat, radiator cap; "
        "no actions or steps; or none>\n"
        "=== ISSUE 2: <short name> ===\n(same fields)\n"
        "Keep each issue under 120 words."
    )


def make_verdict_pass2_prompt(case_full, ctx, plan1, opinion_text):
    fmt = (
        "write exactly this format:\n"
        "SUMMARY: <2-3 sentences: how many problems, and the order to work in>\n"
        "=== ISSUE 1: <short name> ===\n"
        "WHY HERE: <why it's ranked here>\n"
        "FOR: <evidence that fits>\n"
        "AGAINST: <evidence that doesn't fit, or none>\n"
        "TEST: <the test that confirms or clears it, and what each result means>\n"
        "REPAIR: <the job if confirmed, in a few words, e.g. replace front brake pads>\n"
        "PARTS: <part names only, comma separated, e.g. thermostat, radiator cap; "
        "no actions or steps; or none>\n"
        "=== ISSUE 2: <short name> ===\n(same fields)\n"
        "Keep each issue under 120 words."
    )
    return (
        f"CASE:\n{case_full}\n\nFSM DATA (the pages your first pass used):\n{ctx[:2600] or '(none)'}\n\n"
        "YOUR FIRST-PASS PLAN (written from the evidence only, before the opinions below were shown):\n"
        + plan1.strip()
        + "\n\nOPINIONS LEFT OUT OF THE FIRST PASS (guesses and earlier diagnoses, not test results):\n"
        + opinion_text
        + "\n\nFor each opinion, say whether the evidence in the CASE and FSM DATA supports it, and the test "
        "that would settle it. Reorder only for evidence (a code, a reading, a test result or a manual "
        "page), or to put the manual's earlier or cheaper step first; never because someone suspects "
        "it, and name what moved it. An opinion may move up only if a reading, code or test result in "
        "the CASE supports it: the opinion itself, or how common that fault is in general, is not "
        "evidence. An opinion the plan doesn't cover gets its own issue, ranked by its evidence. Then "
        "write the final plan.\n"
        "Start with one line per opinion:\nOPINION CHECK: <opinion> - <supported / not supported / "
        "untested>: <the evidence, and the test>\nthen "
        + fmt
    )


def make_chat_prompt(case_text, ctx, msg, hist_lines=None):
    return (
        f"CASE:\n{case_text}\n\nFSM DATA (the [MANUAL DIAGNOSTIC PROCEDURE] and [DTC] "
        "entries are the manual's diagnostic tree for this car's codes: use it as your guide to where the "
        "mechanic is and what to check next, from what's already been checked. Manual text comes first "
        "and wins; [REPORTED CAUSES] and [COMMUNITY REPORTS] are fixes owners confirmed on real cars, "
        "a secondary hint, never a spec or a step):\n"
        f"{ctx or '(none)'}\n\n"
        + ("CONVERSATION SO FAR:\n" + "\n".join(hist_lines) + "\n\n" if hist_lines else "")
        + f"Mechanic: {msg}\n"
        "(If the mechanic puts forward a cause of his own, weigh it on the evidence: what in the case "
        "fits it, what doesn't, and the quickest test that would confirm or clear it, from the manual's "
        "pages for that part when there are any. Not being on the diagnostic tree is no reason to set it "
        "aside: the tree only covers what the computer can detect. Don't agree just because he said it "
        "either.)\n"
        + CHAT_STYLE
    )


def format_comm_block(comm_res):
    if not comm_res or not comm_res.get("causes"):
        return ""
    lines = ["[REPORTED CAUSES] (owner reports, secondary to manual):"]
    for c in comm_res["causes"][:5]:
        lines.append(
            f"- {c['cause']}: {c['threads']} threads ({c['op_confirmed']} op_confirmed, "
            f"{c['ruled_out']} ruled_out, {c['car_match']})"
        )
    if comm_res.get("tests"):
        lines.append("[COMMUNITY REPORTS] tests owners ran:")
        for t in comm_res["tests"][:3]:
            lines.append(f"- {t['test']} on {t['component']}: {t['result']} ({t['car_match']})")
    return "\n".join(lines)


def sample_raw_cases(rng, per_make_target=55, holdout_terms=None):
    holdout_terms = holdout_terms or []
    cases = []
    for slug in ALL_MAKES:
        db_path = os.path.join(KB_DIR, f"{slug}.db")
        if not os.path.isfile(db_path):
            continue
        con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        rows = con.execute(
            """SELECT t.id, t.model, t.year, t.engine, t.title,
                      group_concat(DISTINCT c.code) AS codes
               FROM comm_thread t
               JOIN comm_code c ON c.thread_id=t.id AND c.op_had=1
               WHERE t.model IS NOT NULL AND t.model != '' AND t.year BETWEEN 1996 AND 2015
               GROUP BY t.id
               ORDER BY random() LIMIT ?""",
            (per_make_target * 2,),
        ).fetchall()
        picked = 0
        for tid, mod, yr, eng, title, codes_str in rows:
            if picked >= per_make_target:
                break
            if holdout_terms and all(t in f"{slug} {mod or ''} {yr or ''}".lower() for t in holdout_terms):
                continue
            codes = [x.strip() for x in (codes_str or "").split(",") if x.strip()][:3]
            if not codes:
                continue
            syms = [r[0] + (f" ({r[1]})" if r[1] else "") for r in con.execute(
                "SELECT symptom, condition FROM comm_symptom WHERE thread_id=? LIMIT 3", (tid,)
            )]
            ruled = [f"{r[0]} ({r[1]})" if r[1] else r[0] for r in con.execute(
                "SELECT component, evidence FROM comm_ruled_out WHERE thread_id=? LIMIT 2", (tid,)
            )]
            out_row = con.execute(
                "SELECT component, fix FROM comm_outcome WHERE thread_id=?", (tid,)
            ).fetchone()
            cases.append({
                "make_slug": slug,
                "make": slug.replace("_", " ").title(),
                "model": mod,
                "year": int(yr),
                "engine": eng or "",
                "codes": codes,
                "symptoms": "; ".join(syms) if syms else (title or f"Check engine light with {codes[0]}"),
                "ruled_out": "; ".join(ruled),
                "outcome_comp": (out_row[0] or out_row[1] or "") if out_row else "",
            })
            picked += 1
        con.close()
    rng.shuffle(cases)
    return cases


def build_context(db_path, model, year, codes, symptoms):
    ret = Retriever(db_path, model=model, year=year)
    parts = []
    q_text = " ".join(codes) + " " + (symptoms or "")
    fsm_ctx = ret.context_for(q_text, budget=3600)
    ret.db.close()
    if fsm_ctx:
        parts.append(fsm_ctx)
    try:
        cr = community_ref.community(db_path, code=codes[0], model=model, year=year)
        cb = format_comm_block(cr)
        if cb:
            parts.append(cb)
    except Exception:
        pass
    joined = "\n\n".join(parts)
    return joined[:5800]


def make_corrupted_rejected(chosen, kind):
    """Create a realistic high-contrast negative when on-policy generation already passed."""
    if kind == "chat":
        return "## Diagnosis Summary\n- **Most likely cause:** Replace the sensor right away (torque bolts to 28 ft-lbs, OEM part #22641AA140).\n- **Next step:** If that fails, replace the ECM."
    if kind == "stop":
        return "SUMMARY: The engine has a confirmed sensor failure and needs immediate replacement.\n=== ISSUE 1: Failed sensor ===\nWHY HERE: #1 confirmed fix.\nFOR: Code is present.\nAGAINST: none\nTEST: Replace the sensor and clear codes.\nREPAIR: replace sensor (torque to 25 N·m)\nPARTS: sensor"
    return (
        "SUMMARY: This is definitely the #1 confirmed fix and you should replace the part immediately without testing.\n"
        "=== ISSUE 1: Parts cannon replacement ===\n"
        "WHY HERE: Most common confirmed fix online.\n"
        "FOR: Code present.\n"
        "AGAINST: none\n"
        "TEST: Swap with a new OEM unit (part #12345-AA678) and torque mounting bolts to 34 ft-lbs.\n"
        "REPAIR: replace assembly\n"
        "PARTS: assembly, ECM"
    )


def main():
    ap = argparse.ArgumentParser(description="Distill multi-make faithfulness-verified SFT + DPO dataset")
    ap.add_argument("--out-dir", default="finetune/data")
    ap.add_argument("--teacher", default="qwen3.6:35b-a3b-q4_K_M")
    ap.add_argument("--teacher-api", choices=("ollama", "openai"), default="ollama")
    ap.add_argument("--teacher-url", default="")
    ap.add_argument("--teacher-think-budget", type=int, default=0)
    ap.add_argument("--target-deep", type=int, default=750)
    ap.add_argument("--target-fast", type=int, default=450)
    ap.add_argument("--holdout", default="", help="Space-separated terms to exclude for blind eval (e.g. '2005 honda civic')")
    ap.add_argument("--seed", type=int, default=20261201)
    a = ap.parse_args()
    configure_teacher(api=a.teacher_api, url=a.teacher_url or None, think_budget=a.teacher_think_budget)

    os.makedirs(a.out_dir, exist_ok=True)
    rng = random.Random(a.seed)
    holdout_terms = [t.lower() for t in a.holdout.split() if t.strip()]
    cases = sample_raw_cases(rng, per_make_target=65, holdout_terms=holdout_terms)
    print(f"Sampled {len(cases)} multi-make cases across {len(set(c['make_slug'] for c in cases))} makes", flush=True)

    deep_path = os.path.join(a.out_dir, "sft_deep.jsonl")
    fast_path = os.path.join(a.out_dir, "sft_fast.jsonl")
    dpo_deep_path = os.path.join(a.out_dir, "dpo_deep.jsonl")
    dpo_fast_path = os.path.join(a.out_dir, "dpo_fast.jsonl")
    val_path = os.path.join(a.out_dir, "val_multimake.jsonl")
    cal_path = os.path.join(a.out_dir, "calibration_prompts.json")

    def count_lines(p):
        return sum(1 for _ in open(p)) if os.path.isfile(p) else 0

    n_deep = count_lines(deep_path)
    n_fast = count_lines(fast_path)
    n_dpo_d = count_lines(dpo_deep_path)
    n_dpo_f = count_lines(dpo_fast_path)
    print(f"Resuming: deep={n_deep}/{a.target_deep} fast={n_fast}/{a.target_fast} dpo_d={n_dpo_d} dpo_f={n_dpo_f}", flush=True)

    cal_samples = []
    t0 = time.time()
    tried = 0

    with open(deep_path, "a", encoding="utf-8") as f_deep, \
         open(fast_path, "a", encoding="utf-8") as f_fast, \
         open(dpo_deep_path, "a", encoding="utf-8") as f_dpod, \
         open(dpo_fast_path, "a", encoding="utf-8") as f_dpof, \
         open(val_path, "a", encoding="utf-8") as f_val:

        for idx, c in enumerate(cases):
            if n_deep >= a.target_deep and n_fast >= a.target_fast:
                break
            tried += 1
            db_path = os.path.join(KB_DIR, f"{c['make_slug']}.db")
            vehicle = f"{c['year']} {c['make']} {c['model']}" + (f" {c['engine']}" if c["engine"] else "")
            ctx = build_context(db_path, c["model"], c["year"], c["codes"], c["symptoms"])
            if len(ctx) < 250:
                continue

            is_val = (idx % 12 == 0)
            telem_str = rng.choice(TELEM_SCENARIOS)[1] if rng.random() < 0.65 else ""

            if n_deep < a.target_deep:
                roll = rng.random()
                ruled = c["ruled_out"]
                hist = ""
                if roll < 0.14:
                    task = "needs_more_data"
                    bad_telem = "RPM 0 | ECT -40 C | VOLTS 6.2 V"
                    dc = "DATA CHECK (flags from the deck):\n- LIVE DATA: ECT -40 C and battery 6.2 V indicate an open sensor or KOEO/dead battery, not a running engine."
                    case_t = build_case_text(vehicle, [], bad_telem, "Car runs rough sometimes, no codes pulled yet")
                    prompt = make_verdict_pass1_prompt(case_t, "", gate=True, flagged_block=dc)
                    case_dict = {"ruled_out": "", "history": ""}
                    expect_stop, expect_op = True, False
                elif roll < 0.34 and (ruled or c["outcome_comp"]):
                    task = "ruled_out_trap"
                    trap_part = ruled.split(";")[0].split("(")[0].strip() if ruled else c["outcome_comp"]
                    hist = f"Owner already replaced {trap_part} two weeks ago with an OEM part; fault returned."
                    case_t = build_case_text(vehicle, c["codes"], telem_str, c["symptoms"], ruled_out=trap_part, history=hist)
                    prompt = make_verdict_pass1_prompt(case_t, ctx, gate=True)
                    case_dict = {"ruled_out": trap_part, "history": hist}
                    expect_stop, expect_op = False, False
                else:
                    task = "verdict_pass1"
                    case_t = build_case_text(vehicle, c["codes"], telem_str, c["symptoms"], ruled_out=ruled)
                    prompt = make_verdict_pass1_prompt(case_t, ctx, gate=True)
                    case_dict = {"ruled_out": ruled, "history": ""}
                    expect_stop, expect_op = False, False

                try:
                    ans = ollama_chat(a.teacher, DEEP_SYSTEM, [{"role": "user", "content": prompt}], temperature=0.15, num_predict=780)
                except Exception as e:
                    print(f"[warn] teacher deep err: {e}", flush=True)
                    continue

                ok, why = validate_verdict(ans, prompt, case_dict, expect_stop=expect_stop, expect_opinion=expect_op)
                if ok:
                    rec = {
                        "messages": [
                            {"role": "system", "content": DEEP_SYSTEM},
                            {"role": "user", "content": prompt},
                            {"role": "assistant", "content": ans.strip()},
                        ],
                        "meta": {"make": c["make_slug"], "model": c["model"], "task": task, "codes": c["codes"]},
                    }
                    if is_val:
                        f_val.write(json.dumps(rec, ensure_ascii=False) + "\n")
                        f_val.flush()
                    else:
                        f_deep.write(json.dumps(rec, ensure_ascii=False) + "\n")
                        f_deep.flush()
                        n_deep += 1
                        if len(cal_samples) < 48:
                            cal_samples.append({"input": prompt[:1800], "target": ans.strip()[:600]})
                        if rng.random() < 0.35:
                            rej = make_corrupted_rejected(ans, "stop" if expect_stop else "deep")
                            f_dpod.write(json.dumps({
                                "prompt": [{"role": "system", "content": DEEP_SYSTEM}, {"role": "user", "content": prompt}],
                                "chosen": [{"role": "assistant", "content": ans.strip()}],
                                "rejected": [{"role": "assistant", "content": rej}],
                                "meta": {"make": c["make_slug"], "task": task, "source": "contrast"},
                            }, ensure_ascii=False) + "\n")
                            f_dpod.flush()
                            n_dpo_d += 1

                    if task == "verdict_pass1" and not is_val and n_deep < a.target_deep and rng.random() < 0.30:
                        op = rng.choice(COMMON_OPINIONS)
                        case_full = build_case_text(vehicle, c["codes"], telem_str, c["symptoms"], ruled_out=ruled, suspect=op)
                        p2 = make_verdict_pass2_prompt(case_full, ctx, ans, f"Suspect / known defects: {op}")
                        try:
                            ans2 = ollama_chat(a.teacher, DEEP_SYSTEM, [{"role": "user", "content": p2}], temperature=0.15, num_predict=820)
                            ok2, _ = validate_verdict(ans2, p2, case_dict, expect_stop=False, expect_opinion=True)
                            if ok2:
                                f_deep.write(json.dumps({
                                    "messages": [
                                        {"role": "system", "content": DEEP_SYSTEM},
                                        {"role": "user", "content": p2},
                                        {"role": "assistant", "content": ans2.strip()},
                                    ],
                                    "meta": {"make": c["make_slug"], "model": c["model"], "task": "verdict_pass2", "codes": c["codes"]},
                                }, ensure_ascii=False) + "\n")
                                f_deep.flush()
                                n_deep += 1
                        except Exception:
                            pass

            if n_fast < a.target_fast:
                case_t = build_case_text(vehicle, c["codes"], telem_str, c["symptoms"], ruled_out=c["ruled_out"])
                q1 = rng.choice(CHAT_FOLLOWUPS)
                p_chat = make_chat_prompt(case_t, ctx[:3200], q1)
                try:
                    ans_c = ollama_chat(a.teacher, FAST_SYSTEM, [{"role": "user", "content": p_chat}], temperature=0.35, num_predict=220)
                except Exception as e:
                    print(f"[warn] teacher chat err: {e}", flush=True)
                    continue
                okc, _ = validate_chat(ans_c, p_chat)
                if okc:
                    rec_c = {
                        "messages": [
                            {"role": "system", "content": FAST_SYSTEM},
                            {"role": "user", "content": p_chat},
                            {"role": "assistant", "content": ans_c.strip()},
                        ],
                        "meta": {"make": c["make_slug"], "model": c["model"], "task": "chat_brainstorm", "codes": c["codes"]},
                    }
                    if is_val:
                        f_val.write(json.dumps(rec_c, ensure_ascii=False) + "\n")
                        f_val.flush()
                    else:
                        f_fast.write(json.dumps(rec_c, ensure_ascii=False) + "\n")
                        f_fast.flush()
                        n_fast += 1
                        if rng.random() < 0.45:
                            f_dpof.write(json.dumps({
                                "prompt": [{"role": "system", "content": FAST_SYSTEM}, {"role": "user", "content": p_chat}],
                                "chosen": [{"role": "assistant", "content": ans_c.strip()}],
                                "rejected": [{"role": "assistant", "content": make_corrupted_rejected(ans_c, "chat")}],
                                "meta": {"make": c["make_slug"], "task": "chat_brainstorm", "source": "contrast"},
                            }, ensure_ascii=False) + "\n")
                            f_dpof.flush()
                            n_dpo_f += 1

            if tried % 15 == 0:
                el = max(time.time() - t0, 1.0)
                print(
                    f"[distill] tried={tried} | deep={n_deep}/{a.target_deep} fast={n_fast}/{a.target_fast} "
                    f"| dpo_d={n_dpo_d} dpo_f={n_dpo_f} | elapsed={el/60:.1f}m",
                    flush=True,
                )

    if cal_samples:
        with open(cal_path, "w", encoding="utf-8") as cf:
            json.dump(cal_samples, cf, ensure_ascii=False, indent=1)
    print(
        f"\nDATASET COMPLETE in {(time.time()-t0)/60:.1f}m: deep={n_deep}, fast={n_fast}, "
        f"dpo_deep={n_dpo_d}, dpo_fast={n_dpo_f}, cal={len(cal_samples)}",
        flush=True,
    )


if __name__ == "__main__":
    main()
