#!/usr/bin/env python3
"""
Build the Multi-Mode SFT Dataset + 512-Case RKLLM Calibration Pack.
Imports prompts DIRECTLY from `app/ui/prompts.py`, `app/workflow.py`, `app/common_issues.py`,
`app/procedures.py`, `app/sanity_check.py`, `app/telemetry_ref.py` & `app/verdict_steps.py`
so there is 100% zero-drift parity between runtime GUI inference and fine-tuning.

Modes generated & gated (`faithfulness.py`, `answer_check.py`, `wildcard_check.py`, `workflow.py`):
  1. Accepted YouTube master-tech transcripts (Deep Verdict + Fast Brainstorm)
  2. Verified OP-confirmed NO-CODE / symptom-only community fixes across all 27 makes (Deep + Fast)
  3. Filtered diagnostic Mechanics StackExchange Q&As (Deep + Fast, trivia excluded)
  4. /debate, /wildcard, verdict_steps micro-prompts & Saved-Debate/Wildcard handoffs
  5. SOP / Repair Procedures grounded in manual SPECS & free-form /q + curveball pivots
  6. Test-Drive time-series logs (idle / cruise / high-load Suspects, Verdicts, Debate, Chat)
  7. Primary 4. SUSPECTS screen (`suspects_deck_4k` incl. DATA CHECK flags, `suspects_rerank` incl.
     ruled-out / NONE OF THESE / confirmed multi-fault, `field_brief`, `customer_summary`) with
     scan-answered `procedures.render()`, `telemetry_ref` zones, Mode 06, `past_readings` & chat notes
  8. Simulated-mechanic Brainstorm (8 angles + multi-turn follow-ups + wide `/debate` & `/wildcard`)
  9. UI fast helpers (`intake_summary` + `/common` NHTSA/TSB/forum facts) & 512-case RKLLM calibration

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
import common_issues
import community_ref
import cross_make as CM
import faithfulness
import live_data
import procedures
import sanity_check
import telemetry_ref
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
HOLDOUT_THREADS = set()

VAGUE_FIX_RE = re.compile(
    r"\b(took (?:it )?to (?:the |a )?shop|mechanic performed repair|dealer fixed|sold (?:the )?car|"
    r"fixed itself|nothing fixed|still broken|no fix yet|unknown|pending)\b",
    re.I,
)

_FIX_GROUP_PATTERNS = {
    "maf": re.compile(r"\b(?:maf|mass\s*air(?:flow)?|air[-\s]?mass)\b", re.I),
    "o2": re.compile(r"\b(?:o2|oxygen|a/f|air[/\s]?fuel|af\s+sensor|lambda|heated\s+oxygen)\b", re.I),
    "cat": re.compile(r"\b(?:catalytic|converter|twc|cats?)\b", re.I),
    "coil_ign": re.compile(r"\b(?:ignition\s+coils?|coils?|spark\s+plugs?|plug\s+wires?|distributors?|igniters?|ignition\s+modules?|rotor|distributor\s+cap)\b", re.I),
    "injector": re.compile(r"\b(?:injectors?|fuel\s+delivery|fuel\s+rail|fuel\s+spray)\b", re.I),
    "fuel_pump": re.compile(r"\b(?:fuel\s+pumps?|fuel\s+pressure|pressure\s+regulators?|fpr|fuel\s+filters?)\b", re.I),
    "vac_air": re.compile(r"\b(?:vacuum\s+leaks?|unmetered\s+air|induction\s+tract|intake\s+leaks?|charge\s+pipes?|intercoolers?|couplers?|intake\s+boots?|intake\s+hoses?|intake\s+tubes?|boost\s+leaks?|turbo\s+hoses?|hose\s+from\s+(?:the\s+)?turbo|pcv|manifold\s+gaskets?|intake\s+gaskets?)\b", re.I),
    "evap": re.compile(r"\b(?:evap|purge|vent\s+valves?|vent\s+solenoids?|canisters?|gas\s+caps?|fuel\s+caps?|filler\s+necks?|tank\s+pressure|ftp\s+sensors?|leak\s+detection)\b", re.I),
    "vvt": re.compile(r"\b(?:vvt|vanos|avcs|vtec|cam\s+phasers?|camshaft\s+adjusters?|oil\s+control\s+valves?|ocv|timing\s+chains?|timing\s+belts?|cam\s+timing)\b", re.I),
    "ckp_cmp": re.compile(r"\b(?:crankshaft|crank\s+sensors?|ckp|camshaft\s+position|cam\s+sensors?|cmp)\b", re.I),
    "ect_therm": re.compile(r"\b(?:coolant\s+temp(?:erature)?|ect\s+sensors?|thermostats?|thermo\s+control)\b", re.I),
    "water_pump": re.compile(r"\b(?:water\s+pumps?|radiators?|cooling\s+fans?)\b", re.I),
    "iac_tb": re.compile(r"\b(?:iac|idle\s+air|throttle\s+bod(?:y|ies)|tps|throttle\s+position|etc|accelerator\s+pedal|app\s+sensors?)\b", re.I),
    "egr": re.compile(r"\b(?:egr|exhaust\s+gas\s+recirculation|dpfe)\b", re.I),
    "abs_wss": re.compile(r"\b(?:abs|asc[-\s]?ecu|vdc|wheel[-\s]?speed|wss|tone\s+rings?|hydraulic\s+units?)\b", re.I),
    "charge_bat": re.compile(r"\b(?:alternators?|batter(?:y|ies)|starters?|charging\s+system|voltage\s+regulators?|fusible\s+links?|fuses?|asd\s+relays?|main\s+relays?|fuel\s+pump\s+relays?|relays?)\b", re.I),
    "knock": re.compile(r"\b(?:knock\s+sensors?)\b", re.I),
    "map_boost": re.compile(r"\b(?:map\s+sensors?|manifold\s+absolute|boost\s+pressure|baro|diverter|wastegate|turbocharger)\b", re.I),
    "sai": re.compile(r"\b(?:sai|secondary\s+air|air\s+pumps?|combi\s+valves?)\b", re.I),
    "brake_sw": re.compile(r"\b(?:brake\s+lights?|brake\s+switch(?:es)?|stop\s*lamps?)\b", re.I),
    "trans": re.compile(r"\b(?:transmissions?|shift\s+solenoids?|torque\s+converters?|tcc|valve\s+bod(?:y|ies)|tcm|neutral\s+safety|range\s+sensors?)\b", re.I),
}

_FIX_STOP = {
    "the", "and", "for", "with", "was", "were", "had", "has", "have", "that", "this", "from",
    "into", "out", "off", "new", "bad", "old", "car", "engine", "issue", "problem", "fixed",
    "fix", "replaced", "replace", "changed", "change", "cleaned", "clean", "check", "checked",
    "tested", "found", "after", "before", "also", "just", "one", "two", "only", "very", "all",
    "not", "but", "its", "they", "them", "when", "then", "now", "got", "put", "back", "down",
    "over", "more", "most", "some", "been", "being", "sensor", "valve", "switch", "control",
    "module", "circuit", "system", "part", "parts", "line", "lines", "wire", "wires", "code",
    "codes", "unit", "assembly", "low", "high", "open", "short", "side", "left", "right",
    "front", "rear", "bank", "fault", "failed", "failing", "coolant", "air", "fuel", "oil",
    "intake", "exhaust", "connecting", "disconnected", "reinstalled", "cracked", "loose",
}


def _norm_make_slug(make):
    return re.sub(r"[^a-z0-9]+", "_", (make or "").strip().lower()).strip("_")


def load_holdout_threads(path):
    """Load held-out (make_slug, thread_id) pairs from JSON so eval threads stay excluded."""
    out = set()
    if not path or not os.path.isfile(path):
        return out
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return out
    items = data.get("threads", []) if isinstance(data, dict) else (data if isinstance(data, list) else [])
    for item in items:
        if isinstance(item, str):
            m = re.match(r"^(.+)_(\d+)$", item.strip())
            if m:
                out.add((_norm_make_slug(m.group(1)), int(m.group(2))))
        elif isinstance(item, dict):
            mk = _norm_make_slug(item.get("make") or item.get("make_slug") or "")
            tid = item.get("thread_id") if item.get("thread_id") is not None else item.get("tid")
            if (not mk or tid is None) and isinstance(item.get("id"), str):
                m = re.match(r"^(.+)_(\d+)$", item["id"].strip())
                if m:
                    mk = mk or _norm_make_slug(m.group(1))
                    if tid is None:
                        tid = int(m.group(2))
            if mk and tid is not None:
                out.add((mk, int(tid)))
    return out


def _holdout_excl(dbp=None, tid=None):
    out = [(dbp, int(tid))] if (dbp and tid is not None) else []
    for hmk, htid in sorted(HOLDOUT_THREADS):
        out.append((os.path.join(KB_DIR, f"{hmk}.db"), htid))
    return tuple(dict.fromkeys(out))


def _fix_groups(text):
    t = text or ""
    return {k for k, pat in _FIX_GROUP_PATTERNS.items() if pat.search(t)}


def _fix_tokens(text):
    return {w for w in re.findall(r"[a-z0-9]{3,}", (text or "").lower()) if w not in _FIX_STOP}


def is_specific_fix(comp, fix):
    """Return True when (comp, fix) names an actionable automotive fix rather than a vague placeholder."""
    c_s = (comp or "").strip()
    f_s = (fix or "").strip()
    if not c_s and len(f_s) < 6:
        return False
    if VAGUE_FIX_RE.search(f_s) and not _fix_tokens(c_s):
        return False
    blob = f"{c_s} {f_s}".strip()
    return bool(_fix_groups(blob) or _fix_tokens(blob))


def gt_fix_hit(parsed, gt_comp, gt_fix):
    """Return True when any top-3 suspect matches the verified component or fix."""
    if not parsed or not is_specific_fix(gt_comp, gt_fix):
        return False
    gt_blob = f"{gt_comp or ''} {gt_fix or ''}"
    gt_grps = _fix_groups(gt_blob)
    gt_comp_toks = _fix_tokens(gt_comp)
    gt_all_toks = _fix_tokens(gt_blob)
    for s in parsed[:3]:
        s_blob = f"{s.get('name', '')} {s.get('WHY', '')} {s.get('REPAIR', '')}"
        if gt_grps and (_fix_groups(s_blob) & gt_grps):
            return True
        st = _fix_tokens(s_blob)
        if gt_comp_toks and (gt_comp_toks & st):
            return True
        if len(gt_all_toks & st) >= 2:
            return True
    return False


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


def validate_suspects(answer, prompt, refs=None, expect_ruled_out=(), max_words=960, skip_dtc_cov=False):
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
        if not all((s.get(k) or "").strip() for k in ("WHY", "EXPLAINS", "EVIDENCE", "TESTS", "REPAIR")):
            return False, "missing_suspect_field"
        for ro in expect_ruled_out:
            if _same_cause(ro, s["name"]):
                return False, f"repeated_ruled_out:{s['name'][:40]}"
        _, counts, _ = W.coloured(s, prompt, colours, use_refs)
        if counts.get("bad", 0) > 0:
            return False, f"bad_source_tags:{counts['bad']}"
    if not skip_dtc_cov and "DATA CHECK" not in (prompt or ""):
        m_dtc = re.search(r"(?im)^DTCs\s*:\s*(.*)$", prompt or "")
        if m_dtc:
            act_codes = list(dict.fromkeys(
                c.upper() for c in re.findall(r"\b[PBCU][0-3][0-9A-F]{3}\b", m_dtc.group(1), re.I)
            ))
            for code in act_codes:
                if not any(W._explains(s, code) for s in parsed):
                    return False, f"uncovered_dtc:{code}"
    fp, _ = faithfulness.check(W.expand(text, use_refs), W.expand(prompt, use_refs))
    if fp:
        return False, f"faithfulness:{len(fp)} ({fp[0][:60]})"
    return True, "ok"


def validate_intake_summary(answer, prompt):
    text = (answer or "").strip()
    w = len(text.split())
    if not text or w < 6 or w > 100:
        return False, f"bad_len ({w}w)"
    for hdr in ("SYMPTOMS:", "PARTS ALREADY REPLACED OR CHECKED:", "WHEN IT HAPPENS:"):
        if not re.search(rf"(?im)^{re.escape(hdr)}", text):
            return False, f"missing_{hdr}"
    probs, _ = faithfulness.check(text, prompt)
    if probs:
        return False, f"faithfulness:{len(probs)}"
    return True, "ok"


def validate_common_issues(answer, prompt):
    text = (answer or "").strip()
    w = len(text.split())
    if not text or w < 40 or w > 300:
        return False, f"bad_len ({w}w)"
    if re.search(r"(?m)^\s*(?:#{1,6}\s|===)", text):
        return False, "has_headings"
    if not re.search(r"\[[^\]]*(?:NHTSA|TSB|Recall|Forum)[^\]]*\]", text, re.I):
        return False, "missing_source_brackets"
    probs, _ = faithfulness.check(text, prompt)
    if probs:
        return False, f"faithfulness:{len(probs)} ({probs[0][:60]})"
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


def _squeeze(t):
    return re.sub(r"-{4,}", "---", t or "")


def _fit(text, room):
    if len(text) <= room:
        return text
    if room < 40:
        return ""
    cut = text[:room]
    nl = cut.rfind("\n")
    if nl > room // 2:
        return cut[:nl]
    return cut[:room - 1].rsplit(" ", 1)[0] + "…"


def safe_kb_ctx(make, model_hint, codes, query_text, budget=2600):
    """Match runtime app/ui/context.py:case_context(): scan-answered procedures.render(), [CODES TOGETHER], cards & FSM hits."""
    db_path = os.path.join(KB_DIR, f"{make}.db")
    if not make or not os.path.isfile(db_path):
        return ""
    mod, yr = _resolve_model_year(db_path, model_hint)
    if is_holdout(make, f"{yr or ''} {mod or ''} {model_hint or ''}"):
        return ""
    try:
        ret = Retriever(db_path, model=mod, year=yr)
        try:
            codes_u = list(dict.fromkeys(
                c.upper() for c in (codes or []) if re.fullmatch(r"[PBCU][0-3][0-9A-F]{3}", (c or "").strip(), re.I)
            ))
            q = (" ".join(codes_u) + " " + (query_text or "")).strip()
            if codes_u and hasattr(ret, "dtc"):
                head = (
                    f"[CODES TOGETHER] {', '.join(codes_u)}: this car has all of them at once; treat them as one problem."
                    if len(codes_u) > 1
                    else ""
                )
                defs, procs, seen = [], [], set()
                for code in codes_u:
                    first = ((ret.dtc(code, chars=0) or "") if hasattr(ret, "dtc") else "").split("\n", 1)[0]
                    if first.startswith("[DTC]"):
                        defs.append(first)
                    p = procedures.fetch(ret, code)
                    key = p["title"] if p else code
                    if key in seen:
                        continue
                    seen.add(key)
                    procs.append((p, code))
                share = int(budget * 0.72 / max(1, len(procs)))
                blocks = []
                for p, code in procs:
                    if p:
                        blocks.append(_squeeze(procedures.render(p, codes_u, share)))
                    else:
                        raw = _squeeze(re.sub(r"(?m)^\|?[\s\-:|]+\|?$|^\[DTC\].*$", "", ret.dtc(code, chars=share) or ""))
                        if raw.strip():
                            blocks.append(f"[MANUAL TEXT for {code}]\n{raw.strip()}")
                cards = []
                if hasattr(ret, "card"):
                    for code in codes_u:
                        c = ret.card(code)
                        if c:
                            c = c.split("Manual procedure outline:", 1)[0].strip()
                            cards.append(c[:max(200, budget // (6 * len(codes_u)))])
                if cards:
                    cards = [(
                        "[REPORTED CAUSES: owner-reported forum and TSB fixes counted for this car. "
                        "Supporting evidence only, ranked by how often owners reported them, not by the manual. "
                        "The manual's procedure above decides the order of work]"
                    )] + cards
                q_extra = " ".join([q] + [d.split(":", 1)[-1] for d in defs])
                pages = (
                    [_squeeze(h) for h in ret.search_fsm(q_extra, k=2) if not any(c in h.split("\n", 1)[0] for c in codes_u)][:1]
                    if hasattr(ret, "search_fsm")
                    else []
                )
                parts = [x for x in [head] + defs + blocks + cards + pages if x]
                out, used = [], 0
                for part in parts:
                    part = _fit(part, budget - used)
                    if part:
                        out.append(part)
                        used += len(part) + 2
                joined = "\n\n".join(out).strip()
                if joined:
                    return joined
            ctx = ret.context_for(q, budget=budget)
            return _squeeze(ctx or "").strip()
        finally:
            ret.db.close()
    except Exception as exc:
        print(f"  [kb_ctx err] {make} ({model_hint}): {exc}", flush=True)
        return ""


def _telemetry_zones_text(dbp, make_slug, mod_clean, year, telem_str, budget=500):
    if not (telem_str and dbp and os.path.isfile(dbp)) or not telemetry_ref.has_tables(dbp):
        return ""
    if is_holdout(make_slug, f"{year or ''} {mod_clean or ''}"):
        return ""
    con = None
    try:
        con = sqlite3.connect(f"file:{dbp}?mode=ro", uri=True)
        con.row_factory = sqlite3.Row
        mod_db, yr_db = _resolve_model_year(dbp, f"{year or ''} {mod_clean or ''}")
        car = {"make": make_slug, "model": mod_db or mod_clean or "", "year": year or yr_db, "db": dbp}
        readings = telemetry_ref.normalize(telemetry_ref.from_live_text(telem_str, "obd01"), "obd01")
        if not readings:
            return ""
        judged = telemetry_ref.judge(readings, car, db=con)
        return telemetry_ref.summary(judged, budget=budget, car=car, db=con) or ""
    except Exception:
        return ""
    finally:
        if con is not None:
            try:
                con.close()
            except Exception:
                pass


def _matching_mode06(codes, rng):
    if not codes:
        return ""
    for c in codes:
        cu = (c or "").upper()
        if re.fullmatch(r"P030[1-8]", cu):
            cyl = int(cu[-1])
            return f"Misfire Cylinder {cyl} Data: EWMA misfire counts for last 10 driving cycles = {rng.randint(12, 34)} (min 0, max 5)"
        if cu in ("P0420", "P0430"):
            bk = 1 if cu == "P0420" else 2
            return f"Catalyst Monitor Bank {bk}: Switching ratio = {rng.uniform(0.74, 0.92):.2f} (min 0, max 0.65)"
        if re.fullmatch(r"P013[0-5]", cu):
            return f"Exhaust Gas Sensor Monitor Bank 1 - Sensor 1: Response time = {rng.uniform(1.8, 3.2):.1f} (min 0, max 1.2)"
        if re.fullmatch(r"P015[0-5]", cu):
            return f"Exhaust Gas Sensor Monitor Bank 2 - Sensor 1: Response time = {rng.uniform(1.8, 3.2):.1f} (min 0, max 1.2)"
        if cu in ("P0442", "P0455", "P0456"):
            return f"EVAP Monitor (0.040\"): Pressure bleed-up = {rng.uniform(2.6, 5.4):.1f} (min 0, max 1.5)"
    return ""


def _matching_past_readings(telem_str, rng):
    if not telem_str:
        return ""
    parsed = dict(live_data.parse(telem_str)) if hasattr(live_data, "parse") else {}
    lines = []
    ltft = parsed.get("ltft1")
    if ltft is None:
        m = re.search(r"(?:LONG_FUEL_TRIM_1|LTFT1)[= ]+([+-]?\d+(?:\.\d+)?)", telem_str)
        ltft = float(m.group(1)) if m else None
    if ltft is not None and ltft >= 10.0:
        lines.append(f"ltft1 now {ltft:g} % (high); earlier 2026-04-12 {rng.uniform(0.6, 2.4):.1f} % (in), 2025-10-05 1.2 % (in)")
    elif ltft is not None and ltft <= -10.0:
        lines.append(f"ltft1 now {ltft:g} % (low); earlier 2026-03-18 {rng.uniform(-1.5, 1.8):.1f} % (in)")
    ect = parsed.get("ect")
    if ect is None:
        m = re.search(r"(?:COOLANT_TEMP|ECT)[= ]+([+-]?\d+(?:\.\d+)?)", telem_str)
        ect = float(m.group(1)) if m else None
    if ect is not None and -30 <= ect <= 68:
        lines.append(f"ect now {ect:g} °C (low); earlier 2026-05-11 {rng.randint(88, 92)} °C (in)")
    elif ect is not None and ect >= 106:
        lines.append(f"ect now {ect:g} °C (high); earlier 2026-05-11 {rng.randint(88, 92)} °C (in)")
    v = parsed.get("ecu_volts")
    if v is None:
        m = re.search(r"VOLTS[= ]+(\d+(?:\.\d+)?)", telem_str)
        v = float(m.group(1)) if m else None
    if v is not None and v <= 12.2:
        lines.append(f"ecu_volts now {v:g} V (low); earlier 2026-06-02 {rng.uniform(14.0, 14.3):.1f} V (in)")
    return "\n".join(lines[:2])


def _mechanic_chat_note(ruled_out, rng):
    if ruled_out and len(ruled_out.strip()) >= 4:
        return rng.choice([
            f"Double-checked {ruled_out.strip()} in the bay and confirmed it is working properly; fault is still present.",
            f"Customer or prior check already verified {ruled_out.strip()} good with no change in the symptom.",
        ])
    return rng.choice([
        "Cleaned battery posts and checked under-hood grounds tight with no green corrosion visible; haven't probed sensor wiring under load yet.",
        "Visual check under hood showed no obvious unplugged connectors or split big hoses at first glance; ready for targeted pin/scan checks.",
    ])


def _build_rich_case(veh, make_slug, mod_clean, year, dbp, codes, telem, syms, ruled_out="", rng=None,
                     allow_zones=True, allow_mode06=True, allow_past=True, allow_notes=True):
    case_text = bdd.build_case_text(veh, codes, telem, syms, ruled_out=ruled_out)
    extra_after_live = []
    if allow_past and telem and rng and rng.random() < 0.25:
        past = _matching_past_readings(telem, rng)
        if past:
            extra_after_live.append(f"Same readings at this car's earlier visits (deck's records): {past}")
    if allow_mode06 and codes and rng and rng.random() < 0.28:
        m06 = _matching_mode06(codes, rng)
        if m06:
            extra_after_live.append(f"Mode 06 on-board tests that failed: {m06}")
    if extra_after_live:
        lines = case_text.splitlines()
        ins_at = next((i + 1 for i, ln in enumerate(lines) if ln.startswith("Live data:")), len(lines))
        lines[ins_at:ins_at] = extra_after_live
        case_text = "\n".join(lines)
    if allow_zones and telem:
        zones = _telemetry_zones_text(dbp, make_slug, mod_clean, year, telem, budget=460)
        if zones:
            case_text += "\nLive data against this car's manual (zones and status worked out by the deck):\n" + zones
    if allow_notes and rng and rng.random() < (0.35 if ruled_out else 0.20):
        note = _mechanic_chat_note(ruled_out, rng)
        case_text += (
            "\nTHE MECHANIC'S OWN NOTES FROM CHAT (their words, newest last; anything they say they "
            "replaced, checked or tested counts as verified unless the case shows otherwise):\n" + note
        )
    return case_text


def _sample_pre2012_cases(rng, per_make_target=30, max_year=2012, require_outcome=False):
    cases = []
    for slug in bdd.ALL_MAKES:
        dbp = os.path.join(KB_DIR, f"{slug}.db")
        if not os.path.isfile(dbp):
            continue
        con = sqlite3.connect(f"file:{dbp}?mode=ro", uri=True)
        out_join = (
            "JOIN comm_outcome o ON o.thread_id=t.id AND o.op_confirmed=1 AND o.fix IS NOT NULL AND length(o.fix) > 8"
            if require_outcome
            else "LEFT JOIN comm_outcome o ON o.thread_id=t.id"
        )
        rows = con.execute(
            f"""SELECT t.id, t.model, t.year, t.engine, t.title,
                       group_concat(DISTINCT c.code) AS codes
                FROM comm_thread t
                {out_join}
                JOIN comm_code c ON c.thread_id=t.id AND c.op_had=1
                WHERE t.model IS NOT NULL AND t.model != '' AND t.year BETWEEN 1996 AND ?
                GROUP BY t.id
                ORDER BY MAX(coalesce(o.op_confirmed, 0)) DESC, (count(DISTINCT c.code) >= 2) DESC, random() LIMIT ?""",
            (int(max_year), per_make_target * 3),
        ).fetchall()
        picked = 0
        for tid, mod, yr, eng, title, codes_str in rows:
            if picked >= per_make_target:
                break
            if (slug, int(tid)) in HOLDOUT_THREADS:
                continue
            if is_holdout(slug, f"{yr} {mod} {title or ''}"):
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
                "SELECT component, fix, op_confirmed FROM comm_outcome WHERE thread_id=?", (tid,)
            ).fetchone()
            gt_comp = (out_row[0] or "").strip() if out_row else ""
            gt_fix = (out_row[1] or "").strip() if out_row else ""
            op_conf = bool(out_row[2]) if out_row else False
            if require_outcome and not (op_conf and is_specific_fix(gt_comp, gt_fix)):
                continue
            cases.append({
                "thread_id": int(tid),
                "make_slug": slug,
                "make": slug.replace("_", " ").title(),
                "model": mod,
                "year": int(yr),
                "engine": eng or "",
                "codes": codes,
                "symptoms": "; ".join(syms) if syms else (title or f"Check engine light with {codes[0]}"),
                "ruled_out": "; ".join(ruled),
                "outcome_comp": gt_comp or gt_fix,
                "gt_comp": gt_comp,
                "gt_fix": gt_fix,
                "op_confirmed": op_conf,
            })
            picked += 1
        con.close()
    rng.shuffle(cases)
    return cases


def _wide_for_case(make, model, year, codes, syms, telem="", exclude_tid=None, cap=1200):
    try:
        dbp = os.path.join(KB_DIR, f"{make}.db") if make else None
        own_db = dbp if (dbp and os.path.isfile(dbp)) else None
        excl = _holdout_excl(own_db, exclude_tid)
        return CM.block(
            KB_DIR, codes or [], "" if codes else (syms or ""),
            embed=None, car_model=model or "", car_year=year,
            exclude_threads=excl, cap=cap, own_db=own_db,
            live=telem or "", tests=True, compact=True,
        ) or ""
    except Exception:
        return ""


def _fast_tb():
    return max(256, min(512, bdd.TEACHER_THINK_BUDGET // 2)) if bdd.TEACHER_THINK_BUDGET > 0 else 0


_SUSPECTS_TEACHER_SYS = (
    P.DEEP_SYSTEM
    + "\n[FORMATTING RULE: Follow the exact SUSPECTS template: start with 'FIRST CHECK: ... <source>', then "
    "'=== SUSPECT 1: ... ===' with fields WHY:, EXPLAINS: (copy every accounted-for DTC code and symptom verbatim "
    "from CASE; ensure active DTCs in CASE are covered across the suspects), EVIDENCE:, AGAINST:, TESTS:, REPAIR:, "
    "PARTS:. Every EVIDENCE and TESTS line MUST end with an exact tag from the prompt ([M1], [O1], [W1], [C1], "
    "(case: ...), or (general practice, not in manual)). No markdown '#', no '**', no percentage odds. "
    "Keep total output strictly under 780 words (1-2 concise sentences per field; max 2-3 short lines under EVIDENCE and TESTS). "
    "Always use exact '=== SUSPECT N: <cause> ===' headers with all 5 required fields WHY:, EXPLAINS:, EVIDENCE:, TESTS:, REPAIR:. "
    "Write RPM as 'RPM 750' matching CASE/TEST DRIVE LOG (never '750 rpm') and quote numbers and 'X to Y' ranges verbatim without converting 'X to Y' into 'X-Y'.]"
)
_DEBATE_TEACHER_SYS = (
    P.DEEP_SYSTEM
    + "\n[FORMATTING RULE: Use exact plain-text headers 'IDEA:', 'FOR:', 'AGAINST:', 'COST:', 'WHAT SETTLES IT:' "
    "without markdown '#' or '**'. Quote numbers and 'X to Y' ranges verbatim. "
    "Keep total output strictly under 440 words (concise, punchy lines).]"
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
_VERDICT_HINT = (
    "\n[FORMATTING RULE: Use exact plain-text headers without markdown '#' or '**' "
    "('SUMMARY:', '=== ISSUE 1: ... ===', 'WHY HERE:', 'FOR:', 'AGAINST:', 'TEST:', 'REPAIR:', 'PARTS:'). "
    "Quote numbers and 'X to Y' ranges verbatim without converting 'X to Y' into 'X-Y'.]"
)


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
        ans_f = bdd.ollama_chat(teacher, _teacher_sys_with_ref(P.FAST_SYSTEM, findings), [{"role": "user", "content": p_fast}], temperature=0.25, num_predict=360, num_ctx=4096)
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
        got_d = got_f = 0
        for tid, year, model, engine, title, fix, comp, oq in cands:
            if got_d >= per_make and got_f >= per_make:
                break
            if (make, int(tid)) in HOLDOUT_THREADS or is_holdout(make, f"{year} {model} {title}"):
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
            comm_lines = ["[COMMUNITY REPORTS — Cross-Car Owner Observations (supporting hints only)]", f"Reported symptoms: {sym_str}"]
            if tests:
                comm_lines.append("Diagnostic checks: " + "; ".join(tests))
            if comp and not _NOISY_THREAD_RE.search(comp):
                comm_lines.append(f"Area reported in similar cases: {comp}")
            full_ctx = f"{kb_ctx}\n\n" + "\n".join(comm_lines)
            case_text = bdd.build_case_text(veh, [], "", sym_str, ruled_out=ruled_str)
            case_dict = {"dtcs": [], "ruled_out": ruled_str, "history": "", "vehicle": veh}
            ref = f"Comp={comp}; Fix={fix}"

            if got_d < per_make:
                p_deep = P.verdict_pass1_prompt("", case_text, full_ctx, most=3, flagged=False, gate=False)
                ans_d = bdd.ollama_chat(teacher, _teacher_sys_with_ref(P.DEEP_SYSTEM, ref), [{"role": "user", "content": p_deep}], temperature=0.2, num_predict=920, num_ctx=4096)
                ok_d, _ = bdd.validate_verdict(ans_d, p_deep, case_dict, expect_stop=False)
                if ok_d:
                    deep_out.append({
                        "source": "nocode_deep", "make": make, "tid": tid,
                        "messages": [{"role": "system", "content": P.DEEP_SYSTEM}, {"role": "user", "content": p_deep}, {"role": "assistant", "content": ans_d.strip()}],
                    })
                    got_d += 1
                    if len(deep_out) % 10 == 0:
                        write_jsonl(out_d_p, deep_out)
            if got_f < per_make:
                p_fast = P.chat_prompt(case_text, full_ctx, rng.choice(NOCODE_FOLLOWUPS))
                ans_f = bdd.ollama_chat(teacher, _teacher_sys_with_ref(P.FAST_SYSTEM, ref), [{"role": "user", "content": p_fast}], temperature=0.25, num_predict=360, num_ctx=4096)
                ok_f, _ = validate_chat_v2(ans_f, p_fast)
                if ok_f:
                    fast_out.append({
                        "source": "nocode_fast", "make": make, "tid": tid,
                        "messages": [{"role": "system", "content": P.FAST_SYSTEM}, {"role": "user", "content": p_fast}, {"role": "assistant", "content": ans_f.strip()}],
                    })
                    got_f += 1
                    if len(fast_out) % 10 == 0:
                        write_jsonl(out_f_p, fast_out)
        conn.close()
        print(f"  [NO-CODE {make:14s}] d={got_d} f={got_f}", flush=True)

    write_jsonl(out_d_p, deep_out)
    write_jsonl(out_f_p, fast_out)
    return deep_out, fast_out


def build_stackexchange_pack(teacher, rng, target_d=50, target_f=150):
    out_d_p = os.path.join(DATA_DIR, "sft_se_deep.jsonl")
    out_f_p = os.path.join(DATA_DIR, "sft_se_fast.jsonl")
    deep_out = load_jsonl(out_d_p)
    fast_out = load_jsonl(out_f_p)
    seen_d = {r.get("qid") for r in deep_out if r.get("qid") is not None}
    seen_f = {r.get("qid") for r in fast_out if r.get("qid") is not None}
    if len(deep_out) >= target_d and len(fast_out) >= target_f:
        print(f"[SKIP] StackExchange pack already built ({out_d_p})", flush=True)
        return deep_out, fast_out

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
    print(f"\n=== [3/6] Diagnostic Mechanics StackExchange (candidates={len(cands)}; resumed d={len(deep_out)}/{target_d} f={len(fast_out)}/{target_f}) ===", flush=True)
    for idx, (qid, score, tags, title, qb, ab) in enumerate(pool, 1):
        if len(deep_out) >= target_d and len(fast_out) >= target_f:
            break
        need_d = len(deep_out) < target_d and qid not in seen_d
        need_f = len(fast_out) < target_f and qid not in seen_f
        if not need_d and not need_f:
            continue
        dtcs = sorted(set(re.findall(r"\b[PBCUV][0-3][0-9A-F]{3}\b", f"{title} {qb}".upper())))[:4]
        case_text = bdd.build_case_text("Vehicle described in owner notes", dtcs, "", f"{title}. {qb[:460]}")
        mk_hit = next((m for m in bdd.ALL_MAKES if re.search(rf"\b{m.replace('_', '[ _]')}\b", f"{title} {qb}", re.I)), "")
        kb_ctx = safe_kb_ctx(mk_hit, f"{title} {qb[:180]}", dtcs, title, budget=2200) if mk_hit else ""
        se_note = f"[COMMUNITY REPORTS — Peer Diagnostic Discussion ({tags}, +{score})]\n{ab[:1100]}"
        ctx = f"{kb_ctx}\n\n{se_note}".strip() if kb_ctx else se_note
        case_dict = {"dtcs": dtcs, "ruled_out": "", "history": "", "vehicle": "Vehicle described in owner notes"}

        if need_d:
            p_d = P.verdict_pass1_prompt("", case_text, ctx, most=3, flagged=False, gate=False)
            ans_d = bdd.ollama_chat(teacher, P.DEEP_SYSTEM + _VERDICT_HINT, [{"role": "user", "content": p_d}], temperature=0.2, num_predict=920, num_ctx=4096)
            ok_d, _ = bdd.validate_verdict(ans_d, p_d, case_dict, expect_stop=False)
            if ok_d:
                deep_out.append({
                    "source": "se_deep", "qid": qid,
                    "messages": [{"role": "system", "content": P.DEEP_SYSTEM}, {"role": "user", "content": p_d}, {"role": "assistant", "content": ans_d.strip()}],
                })
                seen_d.add(qid)
                if len(deep_out) % 10 == 0:
                    write_jsonl(out_d_p, deep_out)
        if need_f:
            p_f = P.chat_prompt(case_text, ctx, rng.choice(bdd.CHAT_FOLLOWUPS if dtcs else NOCODE_FOLLOWUPS))
            ans_f = bdd.ollama_chat(teacher, P.FAST_SYSTEM + _CHAT_HINT, [{"role": "user", "content": p_f}], temperature=0.25, num_predict=360, num_ctx=4096, think_budget=_fast_tb())
            ok_f, _ = validate_chat_v2(ans_f, p_f)
            if ok_f:
                fast_out.append({
                    "source": "se_fast", "qid": qid,
                    "messages": [{"role": "system", "content": P.FAST_SYSTEM}, {"role": "user", "content": p_f}, {"role": "assistant", "content": ans_f.strip()}],
                })
                seen_f.add(qid)
                if len(fast_out) % 10 == 0:
                    write_jsonl(out_f_p, fast_out)
        if idx % 25 == 0:
            print(f"  [SE {idx}/{len(pool)}] d={len(deep_out)}/{target_d} f={len(fast_out)}/{target_f}", flush=True)

    write_jsonl(out_d_p, deep_out)
    write_jsonl(out_f_p, fast_out)
    return deep_out, fast_out


def build_debate_wildcard_handoff_pack(teacher, rng, v1_deep, target_debate=100, target_wild=100, target_steps=25, target_handoff=35):
    out_p = os.path.join(DATA_DIR, "sft_modes_deep.jsonl")
    if os.path.isfile(out_p) and len(load_jsonl(out_p)) >= min(180, max(1, target_debate + target_wild)):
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
        dtcs = re.findall(r"\b[PBCUV][0-3][0-9A-F]{3}\b", case_text.upper())
        case_dict = {"dtcs": dtcs, "ruled_out": ruled_in, "history": hist_in, "vehicle": _extract_case_field(case_text, "Vehicle")}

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

        if n_hand < target_handoff and (deb_ans or wild_ans) and plan1_ref:
            op_parts = []
            if deb_ans:
                op_parts.append("Saved debate (competing explanations weighed, unresolved): " + deb_ans[:900])
            if wild_ans:
                op_parts.append("Saved wildcard ideas (long shots the mechanic wanted kept): " + wild_ans[:900])
            opinions = "\n".join(op_parts)
            fmt = P.verdict_format_block(maint=False)
            p_h = P.verdict_pass2_prompt("", case_text, ctx[:2600], plan1_ref, opinions, fmt)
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
                    "AND year BETWEEN 1996 AND 2012 ORDER BY random()"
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
    ("hyundai", "2011 Hyundai Sonata 2.4L"), ("mazda", "2010 Mazda 3 2.0L"),
    ("volkswagen", "2011 Volkswagen Jetta 2.5L"), ("bmw", "2009 BMW 328i 3.0L"),
    ("gmc", "2007 GMC Sierra 1500 5.3L"), ("kia", "2012 Kia Sorento 2.4L"),
    ("acura", "2008 Acura TL 3.2L"), ("lexus", "2009 Lexus RX350 3.5L"),
]

TESTDRIVE_CHAT_QS = [
    "Look at how the numbers shifted between idle, cruise, and high load on that test drive — what pattern stands out and what's my first check?",
    "Does this test-drive log point to a vacuum leak, fuel delivery, cooling, or an electrical issue — and how can you tell from the condition breakdown?",
    "Walk me through what changed over the course of that drive and what cheap test confirms it right now.",
]


def build_testdrive_telemetry_pack(teacher, rng, target_suspects=60, target_deep=16, target_fast=48, target_debate=24, max_combos=0):
    out_d_p = os.path.join(DATA_DIR, "sft_testdrive_v2_deep.jsonl")
    out_f_p = os.path.join(DATA_DIR, "sft_testdrive_v2_fast.jsonl")
    deep_out = load_jsonl(out_d_p)
    fast_out = load_jsonl(out_f_p)
    n_ts = sum(1 for r in deep_out if r.get("source") == "testdrive_suspects")
    n_v = sum(1 for r in deep_out if r.get("source") == "testdrive_verdict")
    n_deb = sum(1 for r in deep_out if r.get("source") == "testdrive_debate")
    if n_ts >= target_suspects and n_v >= target_deep and n_deb >= target_debate and len(fast_out) >= target_fast:
        print(f"[SKIP] Test-drive telemetry pack already built ({out_d_p})", flush=True)
        return deep_out, fast_out

    print(
        f"\n=== [5c/6] Building Test-Drive Live Telemetry Time-Series Pack "
        f"(suspects={n_ts}/{target_suspects}, verdict={n_v}/{target_deep}, fast={len(fast_out)}/{target_fast}, debate={n_deb}/{target_debate}) ===",
        flush=True,
    )
    combos = [(pat, veh) for pat in TESTDRIVE_PATTERNS for veh in TESTDRIVE_VEHICLES]
    rng.shuffle(combos)
    if max_combos:
        combos = combos[:max_combos]
    td_sys_deep = (
        P.DEEP_SYSTEM
        + "\n[FORMATTING & NUMBER RULE: Use exact plain-text headers without markdown '#' or '**' (use 'IDEA: ...', 'FOR:', 'AGAINST:', 'COST:', 'WHAT SETTLES IT:' or 'SUMMARY:', '=== ISSUE 1: ... ==='). Quote numbers and 'X to Y' ranges verbatim from CASE/TEST DRIVE LOG without converting 'X to Y' into 'X-Y'. Keep DEBATE answers strictly under 440 words and VERDICT answers strictly under 600 words (concise, punchy lines). Write RPM as 'RPM 750' matching CASE/TEST DRIVE LOG (never '750 rpm').]"
    )
    td_sys_fast = P.FAST_SYSTEM + _CHAT_HINT

    for idx, ((pname, dtcs, syms, samples, physics_note), (make, veh)) in enumerate(combos, 1):
        if n_ts >= target_suspects and n_v >= target_deep and len(fast_out) >= target_fast and n_deb >= target_debate:
            break
        if is_holdout(make, veh):
            continue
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
        kb_ctx = safe_kb_ctx(make, veh, dtcs, syms, budget=1800)
        if not kb_ctx:
            continue
        last_live = jittered[-1][2]
        dbp = os.path.join(KB_DIR, f"{make}.db")
        mod, db_yr = _resolve_model_year(dbp, veh) if os.path.isfile(dbp) else (None, None)
        case_text = bdd.build_case_text(veh, dtcs, last_live, syms)
        case_text = case_text.replace("Live data:", "Live data (last reading of the test drive below):", 1)
        zones = _telemetry_zones_text(dbp, make, mod or veh, db_yr, last_live, budget=450)
        if zones:
            case_text += "\nLive data against this car's manual (zones and status worked out by the deck):\n" + zones
        case_text += "\nTEST DRIVE LOG (a series of readings taken while driving, not one snapshot):\n" + drv_txt
        wide = _wide_for_case(make, mod or veh, db_yr, dtcs, syms, telem=last_live, cap=1000) if rng.random() < 0.70 else ""
        if wide:
            case_text = f"{case_text}\n{wide}"
        full_ctx = kb_ctx
        case_dict = {"dtcs": dtcs, "ruled_out": "", "history": "", "vehicle": veh}

        if n_ts < target_suspects:
            td_ot = _owner_tests_text(dbp, mod or veh, db_yr, dtcs, syms, cap=500) if os.path.isfile(dbp) else ""
            td_sus_ctx = W.neutral_headers("\n\n".join(x for x in (kb_ctx, td_ot) if x))
            p_ts, refs_ts = W.suspects_prompt("", case_text, td_sus_ctx, most=3)
            if len(p_ts) <= 10500:
                ans_ts = bdd.ollama_chat(teacher, _SUSPECTS_TEACHER_SYS, [{"role": "user", "content": p_ts}], temperature=0.05, num_predict=1550, num_ctx=4096)
                ok_ts, why_ts = validate_suspects(ans_ts, p_ts, refs_ts, max_words=960)
                if ok_ts and len(p_ts) + len(ans_ts) <= 13500:
                    deep_out.append({
                        "source": "testdrive_suspects", "pattern": pname, "make": make,
                        "messages": [{"role": "system", "content": P.DEEP_SYSTEM}, {"role": "user", "content": p_ts}, {"role": "assistant", "content": ans_ts.strip()}],
                    })
                    n_ts += 1
                    if len(deep_out) % 10 == 0:
                        write_jsonl(out_d_p, deep_out)
                elif idx <= 5 or idx % 10 == 0:
                    print(f"  [TD suspects skip] {pname}/{make}: {why_ts}", flush=True)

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
            ans_f = bdd.ollama_chat(teacher, td_sys_fast, [{"role": "user", "content": p_f}], temperature=0.25, num_predict=360, num_ctx=4096, think_budget=_fast_tb())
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
            print(f"  [TEST-DRIVE {idx}/{len(combos)}] sus={n_ts}/{target_suspects} verdict={n_v}/{target_deep} fast={len(fast_out)}/{target_fast} debate={n_deb}/{target_debate}", flush=True)

    write_jsonl(out_d_p, deep_out)
    write_jsonl(out_f_p, fast_out)
    return deep_out, fast_out


def _owner_tests_text(db_path, model, year, codes, syms, cap=800, exclude_threads=()):
    try:
        c = community_ref.community(
            db_path, code=codes[0] if codes else None, text=syms, model=model, year=year,
            embed=None, top=4, exclude_threads=exclude_threads,
        )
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


_DC_BAD_READINGS = [
    "RPM 0 | SPEED 60 km/h | MAF 4.2 g/s | VOLTS 14.2 V",
    "RPM 780 | ECT 225 C | STFT1 2.1 % | VOLTS 14.1 V",
    "RPM 740 | MAF 0 g/s | MAP 34 kPa | VOLTS 14.1 V",
    "RPM 750 | STFT1 14.8 % | STFT1 -4.2 % | VOLTS 14.1 V",
    "RPM 750 | O2 B1S1 1.9 V | STFT1 2.0 % | VOLTS 14.1 V",
]


def _prepare_workflow_case(c, rng, want_dc=False):
    make_slug = c["make_slug"]
    mod_clean = re.sub(rf"^{c['year']}\s+", "", (c["model"] or "").strip())
    veh = f"{c['year']} {c['make']} {mod_clean}" + (f" {c['engine']}" if c.get("engine") else "")
    dbp = os.path.join(KB_DIR, f"{make_slug}.db")
    if not os.path.isfile(dbp):
        return None
    dc = ""
    telem = rng.choice(bdd.TELEM_SCENARIOS)[1] if rng.random() < 0.6 else ""
    if want_dc:
        bad_telem = rng.choice(_DC_BAD_READINGS)
        try:
            ret_dc = Retriever(dbp, model=mod_clean, year=c["year"])
            try:
                fl_dc = sanity_check.check({"dtcs": ", ".join(c["codes"]), "telemetry": bad_telem}, ret_dc)
            finally:
                ret_dc.db.close()
            cand_dc = sanity_check.block([f for f in fl_dc if f.get("level", "flag") == "flag"])
            if cand_dc.startswith("DATA CHECK"):
                dc = cand_dc
                telem = bad_telem
        except Exception:
            dc = ""
    ruled = c.get("ruled_out") or ""
    case_no_wide = _build_rich_case(
        veh, make_slug, mod_clean, c["year"], dbp, c["codes"], telem, c["symptoms"],
        ruled_out=ruled, rng=rng,
        allow_zones=not dc, allow_mode06=not dc, allow_past=not dc, allow_notes=not dc,
    )
    tid = c.get("thread_id") or c.get("tid")
    excl = _holdout_excl(dbp, tid)
    wide = CM.block(
        KB_DIR, c["codes"], "" if c["codes"] else c["symptoms"], embed=None,
        car_model=mod_clean, car_year=c["year"], exclude_threads=excl,
        cap=1400, own_db=dbp, live="" if dc else telem, tests=True, compact=True,
    )
    case_full = f"{case_no_wide}\n{wide}" if wide else case_no_wide
    kb_ctx = safe_kb_ctx(make_slug, f"{c['year']} {mod_clean}", c["codes"], c["symptoms"], budget=1800)
    ot_excl = ({int(tid)} if tid is not None else set()) | {htid for hmk, htid in HOLDOUT_THREADS if hmk == make_slug}
    ot_txt = _owner_tests_text(dbp, mod_clean, c["year"], c["codes"], c["symptoms"], cap=700, exclude_threads=ot_excl)
    ctx = W.neutral_headers("\n\n".join(x for x in (kb_ctx, ot_txt) if x))
    if not ctx and not wide:
        return None
    return {
        "make_slug": make_slug,
        "veh": veh,
        "tid": int(tid) if tid is not None else None,
        "dc": dc,
        "ruled": ruled,
        "case_no_wide": case_no_wide,
        "wide": wide,
        "case_full": case_full,
        "ctx": ctx,
    }


def _generate_suspects_row(teacher, c, prep):
    top = f"{prep['dc']}\n\n" if prep["dc"] else ""
    p_sus, refs_sus = W.suspects_prompt(top, prep["case_full"], prep["ctx"], most=3)
    if len(p_sus) > 10500:
        return None, None, None
    ans_s = bdd.ollama_chat(teacher, _SUSPECTS_TEACHER_SYS, [{"role": "user", "content": p_sus}], temperature=0.05, num_predict=1550, num_ctx=4096)
    ok_s, _ = validate_suspects(ans_s, p_sus, refs_sus, max_words=960, skip_dtc_cov=bool(prep["dc"]))
    if not (ok_s and len(p_sus) + len(ans_s) <= 13500):
        return None, None, None
    parsed_s = W.parse_suspects(ans_s)
    gt_comp = c.get("gt_comp") or ""
    gt_fix = c.get("gt_fix") or ""
    op_conf = bool(c.get("op_confirmed"))
    if (not prep["dc"]) and op_conf and is_specific_fix(gt_comp, gt_fix):
        if not gt_fix_hit(parsed_s, gt_comp, gt_fix):
            return None, None, None
    row = {
        "source": "suspects_deck_4k",
        "make": prep["make_slug"],
        "thread_id": prep["tid"],
        "data_check": bool(prep["dc"]),
        "op_confirmed": op_conf,
        "gt_comp": gt_comp,
        "gt_fix": gt_fix,
        "messages": [
            {"role": "system", "content": P.DEEP_SYSTEM},
            {"role": "user", "content": p_sus},
            {"role": "assistant", "content": ans_s.strip()},
        ],
    }
    return row, parsed_s, ans_s


def build_workflow_pack(teacher, rng, target_sus=300, target_rerank=140, target_brief=90, target_cust=70, holdout_terms=None, max_cases=0, extra_confirmed=0):
    out_d_p = os.path.join(DATA_DIR, "sft_workflow_deep.jsonl")
    out_f_p = os.path.join(DATA_DIR, "sft_workflow_fast.jsonl")
    deep_out = load_jsonl(out_d_p)
    fast_out = load_jsonl(out_f_p)
    n_sus = sum(1 for r in deep_out if r.get("source") == "suspects_deck_4k")
    n_rr = sum(1 for r in deep_out if r.get("source") == "suspects_rerank")
    n_br = sum(1 for r in fast_out if r.get("source") == "field_brief")
    n_cu = sum(1 for r in fast_out if r.get("source") == "customer_summary")
    n_dc = sum(1 for r in deep_out if r.get("source") == "suspects_deck_4k" and r.get("data_check"))
    seen_wf = set()
    seen_tids = set()
    for r in deep_out:
        if r.get("source") == "suspects_deck_4k":
            if r.get("thread_id") is not None and r.get("make"):
                seen_tids.add((r["make"], int(r["thread_id"])))
            u_txt = (r.get("messages") or [{}])[1].get("content", "")
            mv = re.search(r"(?im)^Vehicle\s*:\s*(.+)$", u_txt)
            ms = re.search(r"(?im)^Symptoms\s*:\s*(.+)$", u_txt)
            seen_wf.add((r.get("make") or "", (mv.group(1) if mv else "").strip(), (ms.group(1) if ms else "").strip()[:80]))
    if n_sus >= target_sus and n_rr >= target_rerank and n_br >= target_brief and n_cu >= target_cust and extra_confirmed <= 0:
        print(f"[SKIP] Workflow pack already built ({out_d_p})", flush=True)
        return deep_out, fast_out

    if not (n_sus >= target_sus and n_rr >= target_rerank and n_br >= target_brief and n_cu >= target_cust):
        cases = _sample_pre2012_cases(rng, per_make_target=30 if target_sus > 10 else 3, max_year=2012)
        rng.shuffle(cases)
        if max_cases:
            cases = cases[:max_cases]
        dc_target = max(1, int(round(target_sus * 0.12)))
        print(
            f"\n=== [5d/6] Building Workflow Modes "
            f"(suspects_deck_4k={n_sus}/{target_sus}, rerank={n_rr}/{target_rerank}, brief={n_br}/{target_brief}, "
            f"customer={n_cu}/{target_cust}, dc_target={dc_target}; pool={len(cases)}) ===",
            flush=True,
        )

        for idx, c in enumerate(cases, 1):
            if n_sus >= target_sus and n_rr >= target_rerank and n_br >= target_brief and n_cu >= target_cust:
                break
            make_slug = c["make_slug"]
            mod_clean = re.sub(rf"^{c['year']}\s+", "", (c["model"] or "").strip())
            veh = f"{c['year']} {c['make']} {mod_clean}" + (f" {c['engine']}" if c.get("engine") else "")
            wf_key = (make_slug, veh.strip(), (c.get("symptoms") or "").strip()[:80])
            tid_c = c.get("thread_id") or c.get("tid")
            if wf_key in seen_wf or (tid_c is not None and (make_slug, int(tid_c)) in seen_tids):
                continue
            if is_holdout(make_slug, veh):
                continue
            want_dc = (n_sus < target_sus and n_dc < dc_target and (n_dc == 0 or rng.random() < 0.14))
            prep = _prepare_workflow_case(c, rng, want_dc=want_dc)
            if not prep:
                continue

            if n_br < target_brief and prep["wide"] and not prep["dc"]:
                p_br = W.brief_prompt(prep["case_no_wide"], prep["wide"])
                brief_sys = P.FAST_SYSTEM + "\n[FORMATTING RULE: Keep strictly under 210 words (4-7 plain sentences, zero bullets, headings, or '$' prices). Quote numbers verbatim.]"
                ans_br = bdd.ollama_chat(teacher, brief_sys, [{"role": "user", "content": p_br}], temperature=0.3, num_predict=360, num_ctx=4096, think_budget=_fast_tb())
                if validate_brief(ans_br, p_br)[0]:
                    fast_out.append({
                        "source": "field_brief", "make": make_slug, "thread_id": prep["tid"],
                        "messages": [{"role": "system", "content": P.FAST_SYSTEM}, {"role": "user", "content": p_br}, {"role": "assistant", "content": ans_br.strip()}],
                    })
                    n_br += 1

            if n_sus < target_sus or (not prep["dc"] and (n_rr < target_rerank or n_cu < target_cust)):
                row_s, parsed_s, _ = _generate_suspects_row(teacher, c, prep)
                if not row_s:
                    continue
                if n_sus < target_sus:
                    deep_out.append(row_s)
                    seen_wf.add(wf_key)
                    if prep["tid"] is not None:
                        seen_tids.add((make_slug, prep["tid"]))
                    n_sus += 1
                    if prep["dc"]:
                        n_dc += 1
                if not prep["dc"] and n_rr < target_rerank and len(parsed_s) >= 2:
                    r_mode = rng.random()
                    meas = rng.choice([
                        "tested within factory spec; normal under load",
                        "swapped/inspected good; fault stayed unchanged",
                        "voltage drop and circuit continuity verified good",
                    ])
                    use_none_of = False
                    if len(parsed_s) >= 3 and r_mode < 0.35:
                        use_none_of = True
                        ro_items = parsed_s[:2]
                        res_list = [dict(x, state="ruled out", result=meas) for x in ro_items]
                    elif r_mode < 0.55:
                        ro_items = []
                        res_list = [
                            dict(parsed_s[0], state="confirmed", result="verified faulty with factory spec test; out of tolerance"),
                            dict(parsed_s[1], state="not tested", result="abnormal voltage/signal observed on live scan"),
                        ]
                    else:
                        ro_items = parsed_s[:1]
                        res_list = [dict(x, state="ruled out", result=meas) for x in ro_items]
                        if rng.random() < 0.5:
                            res_list.append(dict(parsed_s[1], state="not tested", result="abnormal reading noticed on live scan"))
                    ro_names = [x["name"] for x in ro_items] + [
                        re.sub(r"\([^)]*\)", "", x).strip()
                        for x in re.split(r"[;,]+", prep["ruled"] or "")
                        if len(re.sub(r"\([^)]*\)", "", x).strip()) >= 4
                    ]
                    res_txt = W.results_text(res_list)
                    p_rr, refs_rr = W.suspects_prompt("", prep["case_full"], prep["ctx"], most=3, results=res_txt, none_of=use_none_of)
                    if len(p_rr) <= 11000:
                        ans_rr = bdd.ollama_chat(teacher, _SUSPECTS_TEACHER_SYS, [{"role": "user", "content": p_rr}], temperature=0.05, num_predict=1550, num_ctx=4096)
                        if validate_suspects(ans_rr, p_rr, refs_rr, expect_ruled_out=ro_names, max_words=960)[0] and len(p_rr) + len(ans_rr) <= 13800:
                            deep_out.append({
                                "source": "suspects_rerank", "make": make_slug, "thread_id": prep["tid"],
                                "messages": [{"role": "system", "content": P.DEEP_SYSTEM}, {"role": "user", "content": p_rr}, {"role": "assistant", "content": ans_rr.strip()}],
                            })
                            n_rr += 1
                if not prep["dc"] and n_cu < target_cust and parsed_s:
                    pick = [dict(x, result="verified faulty during shop diagnostic check") for x in parsed_s[:rng.choice((1, 2))]]
                    p_cu = W.customer_prompt(prep["veh"], pick)
                    ans_cu = bdd.ollama_chat(teacher, P.FAST_SYSTEM, [{"role": "user", "content": p_cu}], temperature=0.25, num_predict=360, num_ctx=4096, think_budget=_fast_tb())
                    if validate_customer(ans_cu, p_cu)[0]:
                        fast_out.append({
                            "source": "customer_summary", "make": make_slug, "thread_id": prep["tid"],
                            "messages": [{"role": "system", "content": P.FAST_SYSTEM}, {"role": "user", "content": p_cu}, {"role": "assistant", "content": ans_cu.strip()}],
                        })
                        n_cu += 1

            if idx % 10 == 0:
                write_jsonl(out_d_p, deep_out)
                write_jsonl(out_f_p, fast_out)
                print(f"  [WORKFLOW {idx}/{len(cases)}] sus={n_sus}/{target_sus} (dc={n_dc}) rerank={n_rr}/{target_rerank} brief={n_br}/{target_brief} cust={n_cu}/{target_cust}", flush=True)

    if extra_confirmed > 0:
        extra_cases = _sample_pre2012_cases(rng, per_make_target=max(12, extra_confirmed // 10), max_year=2012, require_outcome=True)
        if max_cases:
            extra_cases = extra_cases[:max_cases]
        added = 0
        print(f"\n=== [5d+] Top-Up {extra_confirmed} Verified op_confirmed=1 Suspects Rows (pool={len(extra_cases)}) ===", flush=True)
        for idx_e, c in enumerate(extra_cases, 1):
            if added >= extra_confirmed:
                break
            make_slug = c["make_slug"]
            mod_clean = re.sub(rf"^{c['year']}\s+", "", (c["model"] or "").strip())
            veh = f"{c['year']} {c['make']} {mod_clean}" + (f" {c['engine']}" if c.get("engine") else "")
            wf_key = (make_slug, veh.strip(), (c.get("symptoms") or "").strip()[:80])
            tid_c = c.get("thread_id") or c.get("tid")
            if wf_key in seen_wf or (tid_c is not None and (make_slug, int(tid_c)) in seen_tids):
                continue
            if is_holdout(make_slug, veh):
                continue
            prep = _prepare_workflow_case(c, rng, want_dc=False)
            if not prep:
                continue
            row_s, _, _ = _generate_suspects_row(teacher, c, prep)
            if row_s:
                deep_out.append(row_s)
                seen_wf.add(wf_key)
                if prep["tid"] is not None:
                    seen_tids.add((make_slug, prep["tid"]))
                added += 1
                if added % 5 == 0:
                    write_jsonl(out_d_p, deep_out)
                    print(f"  [CONFIRMED TOPUP {idx_e}/{len(extra_cases)}] added={added}/{extra_confirmed}", flush=True)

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
    ("telemetry_zones", "asking what the deck's OUT OF ZONE / Mode 06 / earlier-visit comparison means and what single test verifies it"),
    ("bidirectional_or_meter", "asking what live scan PID or simple multimeter/swap check isolates the fault on this pre-2012 car"),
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


def build_brainstorm_sim_pack(teacher, rng, target_single=110, target_multiturn=65, target_debate_q=30, target_wild_q=25, max_cases=0):
    out_d_p = os.path.join(DATA_DIR, "sft_brainstorm_deep.jsonl")
    out_f_p = os.path.join(DATA_DIR, "sft_brainstorm_fast.jsonl")
    deep_out = load_jsonl(out_d_p)
    fast_out = load_jsonl(out_f_p)
    n_s = sum(1 for r in fast_out if r.get("source") == "brainstorm_sim_fast")
    n_mt = sum(1 for r in fast_out if r.get("source") == "brainstorm_multiturn_fast")
    n_deb = sum(1 for r in deep_out if r.get("source") == "brainstorm_debate_wide")
    n_wild = sum(1 for r in deep_out if r.get("source") == "brainstorm_wildcard_wide")
    if n_s >= target_single and n_mt >= target_multiturn and n_deb >= target_debate_q and n_wild >= target_wild_q:
        print(f"[SKIP] Brainstorm sim pack already built ({out_f_p})", flush=True)
        return deep_out, fast_out

    tried = n_s
    cases = _sample_pre2012_cases(rng, per_make_target=12 if target_single > 10 else 3, max_year=2012)
    rng.shuffle(cases)
    if max_cases:
        cases = cases[:max_cases]
    print(
        f"\n=== [5e/6] Building Simulated-Mechanic Brainstorm + Wide-Then-Narrow Pack "
        f"(single={n_s}/{target_single}, multi={n_mt}/{target_multiturn}, debate_q={n_deb}/{target_debate_q}, wild_q={n_wild}/{target_wild_q}; pool={len(cases)}) ===",
        flush=True,
    )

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
        telem = rng.choice(bdd.TELEM_SCENARIOS)[1] if rng.random() < 0.55 else ""
        ruled = c.get("ruled_out") or ""
        case_no_wide = _build_rich_case(
            veh, make_slug, mod_clean, c["year"], dbp, c["codes"], telem, c["symptoms"],
            ruled_out=ruled, rng=rng,
        )
        tid = c.get("thread_id") or c.get("tid")
        use_wide = (rng.random() < 0.80) or (n_deb < target_debate_q) or (n_wild < target_wild_q)
        wide = _wide_for_case(make_slug, mod_clean, c["year"], c["codes"], c["symptoms"], telem=telem, exclude_tid=tid, cap=1200) if use_wide else ""
        case_full = f"{case_no_wide}\n{wide}" if wide else case_no_wide
        kb_ctx = safe_kb_ctx(make_slug, f"{c['year']} {mod_clean}", c["codes"], c["symptoms"], budget=1800)
        ot_excl = ({int(tid)} if tid is not None else set()) | {htid for hmk, htid in HOLDOUT_THREADS if hmk == make_slug}
        ot_txt = _owner_tests_text(dbp, mod_clean, c["year"], c["codes"], c["symptoms"], cap=600, exclude_threads=ot_excl)
        ctx = W.neutral_headers("\n\n".join(x for x in (kb_ctx, ot_txt) if x))
        if not ctx and not wide:
            continue

        if n_s < target_single or n_mt < target_multiturn:
            ang, ang_desc = BRAINSTORM_ANGLES[tried % len(BRAINSTORM_ANGLES)]
            tried += 1
            if ang == "wide_vs_car" and not wide:
                ang, ang_desc = BRAINSTORM_ANGLES[-3]
            q1 = _sim_mechanic_question(teacher, ang, ang_desc, case_full, ctx)
            if q1:
                p1 = P.chat_prompt(case_full, ctx, q1)
                ans1 = bdd.ollama_chat(teacher, P.FAST_SYSTEM + _CHAT_HINT, [{"role": "user", "content": p1}], temperature=0.25, num_predict=360, num_ctx=4096, think_budget=_fast_tb())
                ok1, why1 = validate_chat_v2(ans1, p1)
                if ok1 and ang == "missing_spec" and not re.search(
                    r"not in|not listed|not shown|don't have|do not have|isn't in|missing|no spec|no pinout|no torque|check the manual|\bfsm\b",
                    ans1, re.I,
                ):
                    ok1, why1 = False, "missing_spec_no_refusal"
                if ok1 and len(p1) + len(ans1) <= 12500:
                    if n_s < target_single:
                        fast_out.append({
                            "source": "brainstorm_sim_fast", "angle": ang, "make": make_slug, "thread_id": tid,
                            "messages": [{"role": "system", "content": P.FAST_SYSTEM}, {"role": "user", "content": p1}, {"role": "assistant", "content": ans1.strip()}],
                        })
                        n_s += 1
                    if n_mt < target_multiturn:
                        q2 = _sim_followup_question(teacher, case_full, q1, ans1)
                        if q2:
                            hist = [f"Mechanic: {q1}\nYou: {ans1.strip()[:600]}"]
                            p2 = P.chat_prompt(case_full, ctx, q2, hist_lines=hist)
                            ans2 = bdd.ollama_chat(teacher, P.FAST_SYSTEM + _CHAT_HINT, [{"role": "user", "content": p2}], temperature=0.25, num_predict=360, num_ctx=4096, think_budget=_fast_tb())
                            ok2, _ = validate_chat_v2(ans2, p2)
                            if ok2 and len(p2) + len(ans2) <= 13000:
                                fast_out.append({
                                    "source": "brainstorm_multiturn_fast", "angle": ang, "make": make_slug, "thread_id": tid,
                                    "messages": [{"role": "system", "content": P.FAST_SYSTEM}, {"role": "user", "content": p2}, {"role": "assistant", "content": ans2.strip()}],
                                })
                                n_mt += 1

        if n_deb < target_debate_q and wide:
            q_deb = _sim_mode_question(teacher, "debate", case_full)
            if q_deb:
                p_deb = P.debate_prompt(case_full, ctx, q_deb, asked=True)
                ans_deb = bdd.ollama_chat(teacher, _DEBATE_TEACHER_SYS, [{"role": "user", "content": p_deb}], temperature=0.25, num_predict=820, num_ctx=4096)
                if validate_debate(ans_deb, p_deb)[0] and len(p_deb) + len(ans_deb) <= 13500:
                    deep_out.append({
                        "source": "brainstorm_debate_wide", "make": make_slug, "thread_id": tid,
                        "messages": [{"role": "system", "content": P.DEEP_SYSTEM}, {"role": "user", "content": p_deb}, {"role": "assistant", "content": ans_deb.strip()}],
                    })
                    n_deb += 1

        if n_wild < target_wild_q and wide:
            q_wild = _sim_mode_question(teacher, "wildcard", case_full)
            if q_wild:
                p_wild = P.wildcard_prompt(case_full, ctx, q_wild)
                ans_wild = bdd.ollama_chat(teacher, _WILDCARD_TEACHER_SYS, [{"role": "user", "content": p_wild}], temperature=0.45, num_predict=860, num_ctx=4096)
                if validate_wildcard(ans_wild, p_wild)[0] and len(p_wild) + len(ans_wild) <= 13500:
                    deep_out.append({
                        "source": "brainstorm_wildcard_wide", "make": make_slug, "thread_id": tid,
                        "messages": [{"role": "system", "content": P.DEEP_SYSTEM}, {"role": "user", "content": p_wild}, {"role": "assistant", "content": ans_wild.strip()}],
                    })
                    n_wild += 1

        if idx % 10 == 0:
            write_jsonl(out_d_p, deep_out)
            write_jsonl(out_f_p, fast_out)
            print(f"  [BRAINSTORM {idx}/{len(cases)}] s={n_s}/{target_single} mt={n_mt}/{target_multiturn} deb={n_deb}/{target_debate_q} wild={n_wild}/{target_wild_q}", flush=True)

    write_jsonl(out_d_p, deep_out)
    write_jsonl(out_f_p, fast_out)
    return deep_out, fast_out


INTAKE_NOTES_POOL = [
    "Uh 2006 Toyota Camry four cylinder, customer says it shakes pretty bad at red lights in drive and smells a bit like unburned gas, already put new spark plugs and air filter in last week, mostly happens after it warms up for ten minutes.",
    "2009 Honda CR-V 2.4, complaint is slow crank then no start after sitting overnight, battery was swapped two months ago at a parts store, starts fine once jump started and runs normal the rest of the day.",
    "2004 Chevy Silverado 5.3, stalls coming up to stop signs when letting off the throttle, no parts replaced yet, started right after someone unhooked the battery to swap a stereo.",
    "2007 Ford F-150 5.4 three valve, loud ticking on cold startup and rough idle at hot low rpm, oil was changed yesterday with thicker oil, goes quiet above 1800 rpm.",
    "2005 Subaru Outback 2.5 non-turbo, customer says heat blows ice cold at idle at stoplights but warms up when revving down the highway, hasn't changed any parts.",
    "2008 Nissan Altima 2.5, check engine light came on, sluggish merging onto freeway, customer already threw an aftermarket mass airflow sensor on it with no change.",
    "2003 BMW 325i, long crank when hot and shuts off pulling out of a parking spot after grocery shopping, cooled off 30 minutes and started back up.",
    "2010 Jeep Wrangler 3.8, rhythmic humming noise that gets louder turning left around sweeping highway curves, tires were rotated last month.",
    "2006 Volkswagen Jetta 2.5, smells sweet inside the cab when defrost is on and windshield fogs up, happens whenever heater is turned past halfway.",
    "2001 Dodge Ram 1500, brake pedal slowly sinks to the floor while holding it at a traffic light, front calipers and pads were replaced two days ago and bled twice.",
    "2008 Mazda 3, hard 1-2 shift bump only after 20 minutes of stop and go driving, never acts up cold in the morning.",
    "2005 Honda Odyssey, sliding door won't latch and ABS light pops on after hitting bumps on the right front, no work done recently.",
    "2007 Subaru Legacy, customer hears a whistle near the intake and rough idle right after a cold snap.",
    "2004 GMC Sierra, battery light flickers and power steering feels heavy for two seconds turning into a driveway after going through deep rain puddles, serpentine belt looks glazed.",
    "2009 Toyota Corolla, high idle at 1500 rpm after throttle body cleaning, only happens since this morning.",
    "2006 Audi A4 2.0T, sputters hard under boost climbing hills, new coil packs swapped across cylinders 1 and 2 didn't move anything.",
    "2003 Acura TL, harsh clunk going from reverse to drive in the driveway, transmission fluid checked dark brown and burnt.",
    "2011 Kia Sorento, steering wheel shakes around 65 miles per hour on smooth interstate but brakes feel smooth stopping.",
    "2007 Volvo XC70, crank no start in wet rainy mornings, fuel pump fuse and relay clicked and tested good.",
    "2008 Hyundai Sonata, sulfur rotten egg smell under hard throttle and won't rev past 3500 up steep grades, customer bought a cheap upstream oxygen sensor online that did nothing.",
    "2005 Chrysler 300, parasitic drain kills a brand new battery over two days parked in the garage.",
    "2010 Lexus RX350, whining pitch follows engine speed from the passenger front belt area, alternator tested 14.2 volts.",
    "2004 Mitsubishi Lancer, overheating in drive-thru lines, radiator fan doesn't kick on until AC button is pushed.",
    "2009 Mini Cooper, misses badly on cylinder three right after engine hits operating temp, runs dead smooth for the first five minutes cold.",
    "2007 Infiniti G35, takes four or five tries cranking when tank is under a quarter full, runs completely normal with a full tank.",
]


def build_ui_fast_pack(teacher, rng, target_intake=25, target_common=25):
    out_p = os.path.join(DATA_DIR, "sft_uifast_fast.jsonl")
    out = load_jsonl(out_p)
    n_in = sum(1 for r in out if r.get("source") == "intake_summary")
    n_cm = sum(1 for r in out if r.get("source") == "common_issues")
    if n_in >= target_intake and n_cm >= target_common:
        print(f"[SKIP] UI fast pack already built ({out_p})", flush=True)
        return out

    print(f"\n=== [5f/6] Building UI Fast Helpers (intake_summary={n_in}/{target_intake}, common_issues={n_cm}/{target_common}) ===", flush=True)
    seen_notes = {r.get("note_idx") for r in out if r.get("source") == "intake_summary" and r.get("note_idx") is not None}
    notes = list(enumerate(INTAKE_NOTES_POOL))
    rng.shuffle(notes)
    for idx_n, raw_note in notes:
        if n_in >= target_intake:
            break
        if idx_n in seen_notes:
            continue
        p = P.intake_summary_prompt(raw_note)
        ans = bdd.ollama_chat(teacher, P.FAST_SYSTEM, [{"role": "user", "content": p}], temperature=0.1, num_predict=180, num_ctx=4096, think_budget=_fast_tb())
        ok, why = validate_intake_summary(ans, p)
        if ok:
            out.append({
                "source": "intake_summary", "note_idx": idx_n,
                "messages": [{"role": "system", "content": P.FAST_SYSTEM}, {"role": "user", "content": p}, {"role": "assistant", "content": ans.strip()}],
            })
            n_in += 1
            seen_notes.add(idx_n)
            if len(out) % 10 == 0:
                write_jsonl(out_p, out)
        else:
            print(f"  [UIF intake skip] note={idx_n}: {why}", flush=True)

    seen_cars = {(r.get("make"), r.get("model"), r.get("year")) for r in out if r.get("source") == "common_issues"}
    car_pool = []
    for mk in bdd.ALL_MAKES:
        dbp = os.path.join(KB_DIR, f"{mk}.db")
        if not os.path.isfile(dbp):
            continue
        try:
            con = sqlite3.connect(f"file:{dbp}?mode=ro", uri=True)
            rows = con.execute(
                "SELECT model, year_min, count(*) AS cnt FROM knowledge "
                "WHERE kind='nhtsa_complaint' AND model IS NOT NULL AND model != '' "
                "AND year_min BETWEEN 1996 AND 2012 "
                "GROUP BY model, year_min HAVING cnt >= 15 ORDER BY random() LIMIT 5"
            ).fetchall()
            con.close()
            for mod, yr, _ in rows:
                if not is_holdout(mk, f"{yr} {mod}"):
                    car_pool.append((mk, dbp, mod, int(yr)))
        except Exception:
            continue
    rng.shuffle(car_pool)
    for mk, dbp, mod, yr in car_pool:
        if n_cm >= target_common:
            break
        if (mk, mod, yr) in seen_cars:
            continue
        miles = rng.choice((None, 86000, 124000, 158000))
        res = common_issues.gather(dbp, mod, year=yr, miles=miles)
        if res.get("error") or len(res.get("lines") or []) < 5:
            continue
        facts = _fit("\n".join(res["lines"]), 3200)
        if len(facts) < 250:
            continue
        car = f"{yr} {mk.replace('_', ' ').title()} {mod}"
        p = common_issues.PROMPT.format(car=car, mi=f" with {miles:,} miles" if miles else "", scope=res["scope"], facts=facts)
        ans = bdd.ollama_chat(teacher, P.FAST_SYSTEM, [{"role": "user", "content": p}], temperature=0.2, num_predict=360, num_ctx=4096, think_budget=_fast_tb())
        ok, why = validate_common_issues(ans, p)
        if ok:
            out.append({
                "source": "common_issues", "make": mk, "model": mod, "year": yr,
                "messages": [{"role": "system", "content": P.FAST_SYSTEM}, {"role": "user", "content": p}, {"role": "assistant", "content": ans.strip()}],
            })
            n_cm += 1
            seen_cars.add((mk, mod, yr))
            if len(out) % 10 == 0:
                write_jsonl(out_p, out)
        else:
            print(f"  [UIF common skip] {car}: {why}", flush=True)

    write_jsonl(out_p, out)
    return out


def _downsample_v1_deep(rows, rng, max_total=300):
    if len(rows) <= max_total:
        return rows
    keep, p1_pre, p1_post = [], [], []
    for r in rows:
        t = (r.get("meta") or {}).get("task") or r.get("source") or "verdict_pass1"
        if t in ("ruled_out_trap", "needs_more_data", "verdict_pass2"):
            keep.append(r)
        else:
            u = r["messages"][1]["content"] if len(r.get("messages", [])) > 1 else ""
            m = re.search(r"(?im)^Vehicle:\s*(19[89]\d|20[0-2]\d)\b", u)
            if m and int(m.group(1)) <= 2012:
                p1_pre.append(r)
            else:
                p1_post.append(r)
    rng.shuffle(p1_pre)
    rng.shuffle(p1_post)
    need = max(0, max_total - len(keep))
    out = keep + (p1_pre + p1_post)[:need]
    rng.shuffle(out)
    return out


def _scrub_holdout_rows(rows):
    if not HOLDOUT_THREADS:
        return rows
    kept = []
    for r in rows:
        mk = _norm_make_slug(r.get("make") or "")
        tid = r.get("thread_id") if r.get("thread_id") is not None else r.get("tid")
        if tid is None:
            meta = r.get("meta") or {}
            if meta.get("thread_id") is not None or meta.get("tid") is not None:
                tid = meta.get("thread_id") if meta.get("thread_id") is not None else meta.get("tid")
            mk = mk or _norm_make_slug(meta.get("make") or "")
        if tid is not None and mk and (mk, int(tid)) in HOLDOUT_THREADS:
            continue
        kept.append(r)
    return kept


def main():
    global DATA_DIR
    ap = argparse.ArgumentParser()
    ap.add_argument("--teacher", default="qwen4-35b-q4")
    ap.add_argument("--heavy-teacher", default="", help="Teacher for Debate & Wildcard (defaults to --teacher)")
    ap.add_argument("--teacher-api", choices=("ollama", "openai"), default="ollama")
    ap.add_argument("--teacher-url", default="")
    ap.add_argument("--teacher-think-budget", type=int, default=0)
    ap.add_argument("--data-dir", default=DEFAULT_DATA_DIR)
    ap.add_argument("--per-make", type=int, default=7)
    ap.add_argument("--holdout", default="", help="Space-separated terms to exclude for blind eval (e.g. '2005 honda civic')")
    ap.add_argument("--holdout-threads", default="", help="JSON file of held-out (make, thread_id) eval threads to exclude")
    ap.add_argument("--extra-confirmed-suspects", type=int, default=0, help="Append N extra op_confirmed=1 suspects_deck_4k rows gated by gt_fix_hit")
    ap.add_argument("--seed", type=int, default=20261202)
    ap.add_argument("--smoke", action="store_true", help="Run tiny 2-row verification build across all packs")
    a = ap.parse_args()
    HOLDOUT_TERMS[:] = [t.lower() for t in a.holdout.split() if t.strip()]
    HOLDOUT_THREADS.clear()
    HOLDOUT_THREADS.update(load_holdout_threads(a.holdout_threads))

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
        td_d, td_f = build_testdrive_telemetry_pack(a.teacher, rng, target_suspects=2, target_deep=1, target_fast=2, target_debate=1, max_combos=8)
        wf_d, wf_f = build_workflow_pack(a.teacher, rng, target_sus=3, target_rerank=2, target_brief=2, target_cust=2, holdout_terms=HOLDOUT_TERMS, max_cases=16, extra_confirmed=a.extra_confirmed_suspects)
        bs_d, bs_f = build_brainstorm_sim_pack(a.teacher, rng, target_single=2, target_multiturn=2, target_debate_q=1, target_wild_q=1, max_cases=16)
        uif_f = build_ui_fast_pack(a.teacher, rng, target_intake=2, target_common=2)
    else:
        yt_d, yt_f = build_youtube_pack(a.teacher, rng)
        nc_d, nc_f = build_nocode_pack(a.teacher, rng, per_make=a.per_make)
        se_d, se_f = build_stackexchange_pack(a.teacher, rng)
        modes_d = build_debate_wildcard_handoff_pack(heavy_teacher, rng, v1_deep)
        sop_d = build_sop_pack(a.teacher, rng)
        field_f = build_field_curveballs_pack(a.teacher, rng, v1_fast)
        td_d, td_f = build_testdrive_telemetry_pack(a.teacher, rng)
        wf_d, wf_f = build_workflow_pack(a.teacher, rng, holdout_terms=HOLDOUT_TERMS, extra_confirmed=a.extra_confirmed_suspects)
        bs_d, bs_f = build_brainstorm_sim_pack(a.teacher, rng)
        uif_f = build_ui_fast_pack(a.teacher, rng)

    v1_d_kept = _downsample_v1_deep(reformat_v1_deep(v1_deep), rng, max_total=15 if a.smoke else 300)
    deep_v2 = _scrub_holdout_rows(v1_d_kept + yt_d + nc_d + se_d + modes_d + sop_d + td_d + wf_d + bs_d)
    fast_v2 = _scrub_holdout_rows(reformat_v1_fast(v1_fast) + yt_f + nc_f + se_f + field_f + td_f + wf_f + bs_f + uif_f)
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

    n_all_sus = sum(1 for r in deep_v2 if r.get("source") in ("suspects_deck_4k", "suspects_rerank", "testdrive_suspects"))
    print(
        f"\n=== ALL-MODES MULTI-MODE SFT DATASET COMPLETE in {(time.time()-t0)/60:.1f} min ===\n"
        f"  v1_deep kept  : {len(v1_d_kept)} (from {len(v1_deep)})\n"
        f"  YouTube       : deep={len(yt_d)}, fast={len(yt_f)}\n"
        f"  No-code 27mk  : deep={len(nc_d)}, fast={len(nc_f)}\n"
        f"  StackEx diag  : deep={len(se_d)}, fast={len(se_f)}\n"
        f"  Deb/Wild/Step : {len(modes_d)}\n"
        f"  SOP           : {len(sop_d)}\n"
        f"  Field /q+piv  : {len(field_f)}\n"
        f"  Test-Drive TD : deep={len(td_d)}, fast={len(td_f)}\n"
        f"  Workflow 4-md : deep={len(wf_d)}, fast={len(wf_f)}\n"
        f"  Brainstorm sim: deep={len(bs_d)}, fast={len(bs_f)}\n"
        f"  UI fast helper: {len(uif_f)} (intake/common)\n"
        f"  SUSPECTS share: {n_all_sus}/{len(deep_v2)} deep rows ({100.0*n_all_sus/max(1,len(deep_v2)):.1f}%)\n"
        f"  sft_deep_v2   : {len(deep_v2)} rows\n"
        f"  sft_fast_v2   : {len(fast_v2)} rows\n"
        f"  calib_v2      : {len(calib_512)} RKLLM grq calibration cases",
        flush=True,
    )


if __name__ == "__main__":
    main()
