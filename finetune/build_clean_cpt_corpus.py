#!/usr/bin/env python3
"""
Build Stage 0 Clean Automotive Continued-Pretraining (CPT) Corpus on CPU (~15-30M tokens).
Excludes raw unconfirmed forum noise and supports optional `--holdout "make model year"` filtering.

Sources (all already audited on disk):
  1. All 86 accepted YouTube master-tech transcripts (South Main Auto, Pine Hollow, ScannerDanner, etc.)
  2. All 11,791 baked DTC cards across top 20 makes
  3. High-signal extracted community threads across all 27 makes (symptoms + tests + ruled-out + fixes)
  4. Filtered diagnostic Mechanics StackExchange accepted Q&As (score >= 3, trivia excluded)
  5. Top NHTSA TSB / Recall / Investigation summaries across all 27 makes
  6. CHARM OEM "Description and Operation / Theory / Symptom Diagnosis" prose across all 27 makes

Output: ~/cyberdeck_finetune/data/cpt_clean_automotive.jsonl ({"text": ..., "source": ...})
"""
import argparse
import json
import os
import random
import re
import sqlite3
import time

KB_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "kb")
YT_DB = os.path.expanduser("~/youtube_cache/youtube_raw.db")
SE_DB = os.path.join(KB_DIR, "stackexchange_qa.db")
OUT_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "cpt_clean_automotive.jsonl")

ALL_MAKES = [
    "subaru", "chevrolet", "toyota", "honda", "ford", "nissan", "jeep", "dodge",
    "hyundai", "kia", "gmc", "mazda", "volkswagen", "acura", "lexus", "bmw",
    "volvo", "audi", "mercedes_benz", "chrysler", "buick", "cadillac", "lincoln",
    "scion", "infiniti", "mitsubishi", "mini",
]

SE_DIAG_TAGS = {
    "diagnostics", "troubleshooting", "misfire", "ignition", "ignition-coil", "spark-plugs",
    "vacuum", "vacuum-leak", "fuel-trim", "obd-ii", "check-engine-light", "electrical",
    "alternator", "battery", "starter", "starting", "no-start", "overheating", "stalling",
    "idle", "rough-idle", "sensor", "oxygen-sensor", "maf-sensor", "fuel-pump", "fuel-injector",
    "noise", "vibration", "head-gasket", "evap", "egr", "thermostat", "abs", "can-bus",
    "wiring", "crankshaft-position-sensor", "camshaft-position-sensor", "brakes", "transmission",
    "suspension", "steering", "clutch", "exhaust", "catalytic-converter", "cooling-system",
}
SE_TRIVIA_RE = re.compile(
    r"^(why (do|don't|does|doesn't|is|are|would|aren't)|can (salt|you use|i put)|"
    r"what is the (point|benefit|difference|purpose)|should i (resurface|rotate|use premium)|"
    r"how to maintain a sometimes)",
    re.I,
)


HOLDOUT_TERMS = []
HOLDOUT_THREADS = set()


def _norm_make_slug(make):
    return re.sub(r"[^a-z0-9]+", "_", (make or "").strip().lower()).strip("_")


def load_holdout_threads(path):
    """Load held-out (make_slug, thread_id) pairs from a JSON file so eval threads stay unseen."""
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


def is_holdout(text, year_range=None):
    if not HOLDOUT_TERMS:
        return False
    low = (text or "").lower()
    if year_range is not None:
        y1, y2 = year_range
        non_year = [t for t in HOLDOUT_TERMS if not t.isdigit()]
        years = [int(t) for t in HOLDOUT_TERMS if t.isdigit()]
        if all(t in low for t in non_year):
            if not years or any((y1 or 0) <= y <= (y2 or 9999) for y in years):
                return True
        return False
    return all(t in low for t in HOLDOUT_TERMS)


def strip_html(text):
    t = re.sub(r"<[^>]+>", " ", text or "")
    t = t.replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", '"').replace("&#39;", "'")
    return re.sub(r"\s+", " ", t).strip()


def parse_json3(path):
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
    return re.sub(r"\s+", " ", " ".join(parts)).strip()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--holdout", default="", help="Space-separated terms to exclude for blind eval (e.g. '2005 honda civic')")
    ap.add_argument("--holdout-threads", default="", help="JSON file of held-out (make, thread_id) eval threads to exclude")
    args = ap.parse_args()
    HOLDOUT_TERMS[:] = [t.lower() for t in args.holdout.split() if t.strip()]
    HOLDOUT_THREADS.clear()
    HOLDOUT_THREADS.update(load_holdout_threads(args.holdout_threads))
    t0 = time.time()
    rng = random.Random(20261202)
    docs = []
    counts = {}

    n_yt = 0
    if os.path.isfile(YT_DB):
        c = sqlite3.connect(f"file:{YT_DB}?mode=ro", uri=True)
        for vid, ch, mk, codes, title, cp in c.execute(
            "SELECT vid, channel, make, codes, title, caption_path FROM video WHERE accepted=1 AND caption_path != ''"
        ):
            if not cp or not os.path.isfile(cp):
                continue
            if is_holdout(f"{mk} {title}"):
                continue
            txt = parse_json3(cp)
            if len(txt) < 400:
                continue
            hdr = f"[Master Tech Diagnostic Walkthrough | {ch or 'Shop'} | {(mk or '').title()} | {title}]\n"
            for i in range(0, len(txt), 3800):
                chunk = txt[i : i + 3800].strip()
                if len(chunk) >= 250:
                    docs.append({"source": "youtube_transcript", "text": hdr + chunk})
                    n_yt += 1
        c.close()
    counts["youtube_chunks"] = n_yt

    n_se = 0
    if os.path.isfile(SE_DB):
        c = sqlite3.connect(f"file:{SE_DB}?mode=ro", uri=True)
        for qid, score, tags, title, qb, ab in c.execute(
            "SELECT q.id, a.score, q.tags, q.title, q.body, a.body "
            "FROM q JOIN a ON q.accepted = a.id WHERE a.score >= 3 ORDER BY a.score DESC"
        ):
            t_clean = (title or "").strip()
            if not t_clean or SE_TRIVIA_RE.match(t_clean):
                continue
            if not (set((tags or "").lower().split()) & SE_DIAG_TAGS):
                continue
            q_txt = strip_html(qb)[:1200]
            a_txt = strip_html(ab)[:2200]
            if len(q_txt) < 60 or len(a_txt) < 100 or is_holdout(f"{t_clean} {q_txt}"):
                continue
            docs.append({
                "source": "stackexchange_diag",
                "text": f"[Automotive Diagnostic Q&A | tags: {tags}]\nQuestion: {t_clean}\n{q_txt}\n\nVerified Answer:\n{a_txt}",
            })
            n_se += 1
        c.close()
    counts["stackexchange_diag"] = n_se

    n_cards = n_comm = n_nhtsa = n_charm = 0
    for make in ALL_MAKES:
        dbp = os.path.join(KB_DIR, f"{make}.db")
        if not os.path.isfile(dbp):
            continue
        c = sqlite3.connect(f"file:{dbp}?mode=ro", uri=True)
        tbls = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}

        if "dtc_card" in tbls:
            cols = {r[1] for r in c.execute("PRAGMA table_info(dtc_card)")}
            body_col = "text" if "text" in cols else ("body" if "body" in cols else None)
            if body_col:
                for code, model, y1, y2, body in c.execute(
                    f"SELECT code, model, year_min, year_max, {body_col} FROM dtc_card WHERE {body_col} IS NOT NULL"
                ):
                    if is_holdout(f"{make} {model or ''}", year_range=(y1, y2)) or is_holdout(f"{make} {model or ''} {body or ''}"):
                        continue
                    if len(body or "") < 120:
                        continue
                    hdr = f"[Diagnostic Card | {make.replace('_',' ').title()} {model or ''} {y1 or ''}-{y2 or ''} | {code}]\n"
                    docs.append({"source": "dtc_card", "text": hdr + body.strip()[:3000]})
                    n_cards += 1

        if "comm_thread" in tbls and "comm_doc" in tbls:
            tids = [
                r[0]
                for r in c.execute(
                    """
                    SELECT t.id, t.year, t.model FROM comm_thread t
                    LEFT JOIN comm_outcome o ON o.thread_id = t.id
                    WHERE (o.op_confirmed = 1 OR t.quality IN ('verified','strong','good','fixed'))
                    ORDER BY coalesce(o.op_confirmed,0) DESC, t.score DESC
                    LIMIT 2500
                    """
                ).fetchall()
                if (make, int(r[0])) not in HOLDOUT_THREADS and not is_holdout(f"{make} {r[1] or ''} {r[2] or ''}")
            ]
            if tids:
                for b in range(0, len(tids), 400):
                    batch = tids[b : b + 400]
                    qmarks = ",".join("?" * len(batch))
                    by_t = {}
                    for tid, kind, txt in c.execute(
                        f"SELECT thread_id, kind, text FROM comm_doc WHERE thread_id IN ({qmarks})", batch
                    ):
                        by_t.setdefault(tid, []).append(txt.strip())
                    for tid in batch:
                        parts = by_t.get(tid) or []
                        joined = "\n".join(parts)[:1800].strip()
                        if len(joined) >= 120 and not is_holdout(f"{make} {joined}"):
                            docs.append({
                                "source": "community_verified",
                                "make": make,
                                "thread_id": int(tid),
                                "text": f"[Verified Community Diagnostic Case | {make.replace('_',' ').title()}]\n{joined}",
                            })
                            n_comm += 1

        if "knowledge" in tbls:
            kcols = {r[1] for r in c.execute("PRAGMA table_info(knowledge)")}
            tcol = "title" if "title" in kcols else "ref"
            bcol = "body" if "body" in kcols else ("text" if "text" in kcols else None)
            mcol = "model" if "model" in kcols else "''"
            y1col = "year_min" if "year_min" in kcols else "0"
            y2col = "year_max" if "year_max" in kcols else "9999"
            if bcol:
                got_k = 0
                for kind, kmodel, ky1, ky2, title, body in c.execute(
                    f"SELECT kind, {mcol}, {y1col}, {y2col}, {tcol}, {bcol} FROM knowledge "
                    f"WHERE kind IN ('tsb','nhtsa_investigation','recall') AND length({bcol}) BETWEEN 140 AND 2400 "
                    f"LIMIT 450"
                ):
                    if got_k >= 350:
                        break
                    if is_holdout(f"{make} {kmodel or ''}", year_range=(ky1, ky2)):
                        continue
                    txt = f"{kmodel or ''} {ky1 or ''}-{ky2 or ''}\n{title or ''}\n{body or ''}".strip()
                    if is_holdout(f"{make} {txt}"):
                        continue
                    docs.append({
                        "source": f"nhtsa_{kind}",
                        "text": f"[Factory {kind.upper()} | {make.replace('_',' ').title()}]\n{(title or '').strip()}\n{(body or '').strip()}"[:1850],
                    })
                    n_nhtsa += 1
                    got_k += 1

        if "section" in tbls:
            scols = {r[1] for r in c.execute("PRAGMA table_info(section)")}
            tcol = "title" if "title" in scols else ("path" if "path" in scols else None)
            bcol = "body" if "body" in scols else ("text" if "text" in scols else ("content" if "content" in scols else None))
            if tcol and bcol:
                sv_excl = ""
                sv_params = []
                non_year_terms = [t for t in HOLDOUT_TERMS if not t.isdigit()]
                years = [int(t) for t in HOLDOUT_TERMS if t.isdigit()]
                model_terms = [t for t in non_year_terms if t != make.lower()]
                if HOLDOUT_TERMS and "section_vehicle" in tbls and "vehicle" in tbls and model_terms and (make.lower() in non_year_terms or len(non_year_terms) == len(model_terms)):
                    conds = ["lower(v.model) LIKE ?" for _ in model_terms]
                    sv_params.extend(f"%{m}%" for m in model_terms)
                    if years:
                        conds.append("v.year IN (" + ",".join("?" * len(years)) + ")")
                        sv_params.extend(years)
                    sv_excl = (
                        " AND NOT EXISTS (SELECT 1 FROM section_vehicle sv JOIN vehicle v ON v.id=sv.vehicle_id "
                        "WHERE sv.section_id=section.id AND " + " AND ".join(conds) + ")"
                    )
                got_s = 0
                for title, body in c.execute(
                    f"SELECT {tcol}, {bcol} FROM section "
                    f"WHERE (lower({tcol}) LIKE '%description and operation%' OR lower({tcol}) LIKE '%theory of operation%' "
                    f"OR lower({tcol}) LIKE '%symptom%' OR lower({tcol}) LIKE '%diagnostic%strategy%') "
                    f"AND length({bcol}) BETWEEN 300 AND 3500{sv_excl} "
                    f"LIMIT 450",
                    sv_params,
                ):
                    if got_s >= 350:
                        break
                    if is_holdout(f"{make} {title} {body}"):
                        continue
                    docs.append({
                        "source": "charm_theory",
                        "text": f"[OEM Service Manual | {make.replace('_',' ').title()} | {title}]\n{(body or '').strip()[:2800]}",
                    })
                    n_charm += 1
                    got_s += 1

        c.close()

    counts.update({"dtc_cards": n_cards, "community_verified": n_comm, "nhtsa_tsb_recall": n_nhtsa, "charm_theory": n_charm})
    rng.shuffle(docs)

    os.makedirs(os.path.dirname(OUT_PATH), exist_ok=True)
    total_chars = 0
    with open(OUT_PATH, "w", encoding="utf-8") as f:
        for d in docs:
            total_chars += len(d["text"])
            f.write(json.dumps(d, ensure_ascii=False) + "\n")

    est_tokens = total_chars / 3.8
    print(f"=== CLEAN CPT CORPUS BUILT in {time.time()-t0:.1f}s ===")
    print(f"  Output      : {OUT_PATH} ({os.path.getsize(OUT_PATH)/1e6:.1f} MB)")
    print(f"  Total docs  : {len(docs):,}")
    print(f"  Est. tokens : ~{est_tokens/1e6:.2f}M tokens ({total_chars:,} chars)")
    print(f"  Breakdown   : {counts}")


if __name__ == "__main__":
    main()
