#!/usr/bin/env python3
"""
Export pre-gathered DTC evidence packets for the Top N models x Top K real-world DTCs
across all built kb/<make>.db files, ready for fast parallel card baking on Colab vLLM.

Uses the brand-new merged `comm_*` tables (comm_thread, comm_code, comm_cause, comm_outcome)
alongside FSM/CHARM `dtc_procedure` + `section_ref` and NHTSA/TSB `knowledge_fts`.

Usage:
  ~/subaru_cyberdeck/venv/bin/python ~/subaru_cyberdeck/colab/export_card_packets.py \
      --top-models 100 --top-codes 100 --out ~/colab_cards/top100_packets.jsonl.gz
"""
import argparse
import gzip
import json
import os
import re
import sqlite3
import time

ROOT = os.path.expanduser("~/subaru_cyberdeck")
KB_DIR = os.path.join(ROOT, "kb")

ALL_MAKES = [
    "subaru", "chevrolet", "toyota", "honda", "ford", "nissan", "jeep", "dodge",
    "hyundai", "kia", "gmc", "mazda", "volkswagen", "acura", "lexus", "bmw",
    "volvo", "audi", "mercedes_benz", "chrysler", "buick", "cadillac", "lincoln",
    "scion", "infiniti", "mitsubishi", "mini",
]

FTS_STOP = {
    "the", "and", "detected", "malfunction", "circuit", "system", "range",
    "performance", "problem", "low", "high", "input", "signal", "bank", "too",
}


def norm_model(make_slug, s):
    """Canonical alphanumeric model key: 'F 150' == 'F-150' == 'F150'; 'Mazda 3' == '3'; 'CR V' == 'CR-V'."""
    t = re.sub(r"\b(19[789]\d|20[0-3]\d)\b", " ", (s or "").lower())
    mk = make_slug.replace("_", " ").lower()
    t = re.sub(rf"\b{re.escape(mk)}\b", " ", t)
    return re.sub(r"[^a-z0-9]", "", t)


def has_table(conn, name):
    return conn.execute("SELECT 1 FROM sqlite_master WHERE name=?", (name,)).fetchone() is not None


def fts_terms(code, desc):
    words = [w for w in dict.fromkeys(re.findall(r"[a-z]{3,}", (desc or "").lower())) if w not in FTS_STOP][:4]
    q = f'"{code.lower()}"'
    if words:
        q += " OR (" + " AND ".join(f'"{w}"' for w in words) + ")"
    return q


def fsm_sources(kb, code, vids, budget=7000):
    if not vids:
        return []
    q = ",".join("?" * len(vids))
    rows = kb.execute(
        f"SELECT s.id, s.path, s.page, s.body, d.kind FROM dtc_procedure p "
        f"JOIN section s ON s.id=p.section_id JOIN doc d ON d.id=s.doc_id "
        f"WHERE p.code=? AND p.vehicle_id IN ({q}) GROUP BY s.id ORDER BY d.kind='charm', s.id",
        [code] + vids,
    ).fetchall()
    out, seen, used = [], set(), 0
    for sid, path, page, body, kind in rows:
        refs = [
            kb.execute("SELECT s.id, s.path, s.page, s.body, d.kind FROM section s JOIN doc d ON d.id=s.doc_id WHERE s.id=?", (to,)).fetchone()
            for (to,) in kb.execute("SELECT to_id FROM section_ref WHERE from_id=? AND to_id IS NOT NULL", (sid,))
        ]
        for i, s2 in enumerate([(sid, path, page, body, kind)] + refs):
            if not s2 or s2[0] in seen or used >= budget:
                continue
            seen.add(s2[0])
            text = (s2[3] or "")[:max(400, budget - used)]
            used += len(text)
            out.append({
                "kind": "CHARM" if s2[4] == "charm" else "FSM",
                "label": s2[1] + (f", p.{s2[2]}" if s2[2] else "") + (f" (the {code} procedure refers here)" if i else ""),
                "text": text,
            })
    return out


def comm_forum_counts(kb, make_slug, make_label, code, model, y0, y1, slack=1, min_car=3):
    """Build exact bake_cards-compatible FORUM COUNTS and F-sources from merged comm_* tables."""
    all_key = f"all_{make_label.lower().replace(' ', '_')}"
    if not has_table(kb, "comm_code") or not has_table(kb, "comm_outcome"):
        return {"this_car": [], all_key: [], "ranked": []}, []

    want_key = norm_model(make_slug, model)
    raw_rows = kb.execute(
        """SELECT t.url, t.title, t.model, t.year, o.fix, o.component, o.quote, o.op_confirmed, t.score
           FROM comm_code c
           JOIN comm_thread t ON t.id=c.thread_id
           JOIN comm_outcome o ON o.thread_id=t.id
           WHERE c.code=? AND c.op_had=1 AND o.status IN ('confirmed','claimed')
             AND coalesce(o.component, o.fix, '') != ''""",
        (code,),
    ).fetchall()

    car, allc, parts = {}, {}, {}
    bucket_rows = {}
    for r in raw_rows:
        url, title, tm, ty, fix, comp, quote, op_conf, score = r
        same_car = int(bool(want_key and norm_model(make_slug, tm) == want_key and ty is not None and (y0 - slack) <= ty <= (y1 + slack)))
        bucket = (comp or fix or "").strip().lower()
        if not bucket or bucket in ("other", "unknown", "none"):
            continue
        allc[bucket] = allc.get(bucket, 0) + 1
        if same_car:
            car[bucket] = car.get(bucket, 0) + 1
            if comp:
                parts.setdefault(bucket, set()).add(comp.strip())
        bucket_rows.setdefault(bucket, []).append((*r, same_car))

    def rank_key(b):
        n = car.get(b, 0)
        return (0, -n, b) if n >= min_car else (1, -allc[b], b)

    ranked = sorted(allc, key=rank_key)
    picked = []
    for b in ranked[:6]:
        ex = sorted(bucket_rows[b], key=lambda r: (-(r[9] or 0), -(r[7] or 0), -(r[8] or 0)))[:2]
        for r in ex:
            picked.append((r[0], r[1], r[2], r[3], r[4] or r[5], r[6] or "", b, bool(r[9])))

    counts = {
        "this_car": [
            {"cause": b, "confirmed_fixes": n, "parts": sorted(parts.get(b, []))[:5]}
            for b, n in sorted(car.items(), key=lambda x: -x[1])[:10]
        ],
        all_key: [
            {"cause": b, "confirmed_fixes": n}
            for b, n in sorted(allc.items(), key=lambda x: -x[1])[:10]
        ],
        "ranked": ranked[:8],
    }
    return counts, picked[:10]


def build_packet(kb, make_slug, make_label, model, y0, y1, vids, code, fsm_chars=7000, knowledge_k=5):
    desc = (kb.execute("SELECT description FROM dtc WHERE code=?", (code,)).fetchone() or [None])[0] or ""
    sources = []

    def add(kind, prefix, label, text, url=None):
        sid = f"{prefix}{sum(1 for s in sources if s['id'].startswith(prefix)) + 1}"
        sources.append({"id": sid, "kind": kind, "label": label, "text": text, "url": url})

    for s in fsm_sources(kb, code, vids, fsm_chars):
        add(s["kind"], "S", s["label"], s["text"])

    counts, examples = comm_forum_counts(kb, make_slug, make_label, code, model, y0, y1)
    for url, title, tm, ty, fix, ev, cat, same in examples:
        who = "this car" if same else ("same model, year unknown" if tm and not ty else "another car")
        add(
            "forum", "F",
            f"{tm or '?'} {ty or ''} ({who}) | {title or ''}"[:120],
            f'Fix: {fix}\nCause bucket: {cat}\nQuote: "{ev}"',
            url,
        )

    if has_table(kb, "knowledge") and has_table(kb, "knowledge_fts"):
        try:
            krows = kb.execute(
                """SELECT k.kind, k.model, k.year_min, k.title, k.body, k.url FROM knowledge_fts f
                   JOIN knowledge k ON k.id=f.rowid WHERE knowledge_fts MATCH ? AND upper(k.model)=upper(?)
                   AND coalesce(k.year_max, 9999) >= ? AND coalesce(k.year_min, 0) <= ? AND k.kind != 'forum_fix'
                   ORDER BY k.kind='nhtsa_complaint', bm25(knowledge_fts) LIMIT ?""",
                (fts_terms(code, desc), model, y0, y1, knowledge_k),
            ).fetchall()
            for kind, km, yr, title, body, url in krows:
                add(kind, "K", f"{kind} {km} {yr}: {title}"[:120], (body or "")[:700], url)
        except sqlite3.Error:
            pass

    if not sources:
        return None

    return {
        "id": f"{make_slug}|{model}|{y0}-{y1}|{code}",
        "make_slug": make_slug,
        "make": make_label,
        "model": model,
        "year_min": y0,
        "year_max": y1,
        "code": code,
        "desc": desc,
        "counts": counts,
        "sources": sources,
    }


def main():
    ap = argparse.ArgumentParser(description="Export Top-N model DTC prompt packets for Colab card baking")
    ap.add_argument("--top-models", type=int, default=100)
    ap.add_argument("--top-codes", type=int, default=100)
    ap.add_argument("--out", default=os.path.expanduser("~/colab_cards/top100_packets.jsonl.gz"))
    ap.add_argument("--manifest", default=os.path.expanduser("~/colab_cards/top100_manifest.json"))
    ap.add_argument("--fsm-chars", type=int, default=7000)
    ap.add_argument("--knowledge-k", type=int, default=5)
    a = ap.parse_args()

    t0 = time.time()
    candidates = []
    for slug in ALL_MAKES:
        p = os.path.join(KB_DIR, f"{slug}.db")
        if not os.path.isfile(p):
            continue
        c = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
        cth = {}
        for tm, cnt in c.execute(
            "SELECT model, count(*) FROM comm_thread WHERE model IS NOT NULL AND model!='' GROUP BY model"
        ):
            k = norm_model(slug, tm)
            if k:
                cth[k] = cth.get(k, 0) + cnt
        rows = c.execute(
            "SELECT v.model, min(v.year), max(v.year), count(DISTINCT d.code) as nc "
            "FROM dtc_procedure d JOIN vehicle v ON v.id=d.vehicle_id "
            "GROUP BY v.model HAVING nc >= 20"
        ).fetchall()
        c.close()
        for mod, y0, y1, nc in rows:
            if y1 >= 1996:
                y0 = max(y0, 1996)
            candidates.append((cth.get(norm_model(slug, mod), 0), nc, slug, mod, y0, y1))

    candidates.sort(reverse=True)
    selected = candidates[:a.top_models]

    os.makedirs(os.path.dirname(a.out), exist_ok=True)
    by_make = {}
    for item in selected:
        by_make.setdefault(item[2], []).append(item)

    total_written = 0
    total_skipped_existing = 0
    manifest = []

    with gzip.open(a.out, "wt", encoding="utf-8", compresslevel=6) as gz:
        for slug in ALL_MAKES:
            if slug not in by_make:
                continue
            make_label = slug.replace("_", " ").title()
            kb = sqlite3.connect(f"file:{os.path.join(KB_DIR, slug + '.db')}?mode=ro", uri=True)
            make_code_freq = dict(
                kb.execute("SELECT code, count(*) FROM comm_code WHERE op_had=1 GROUP BY code").fetchall()
            )
            known_dtc = {r[0] for r in kb.execute("SELECT code FROM dtc")}
            existing_cards = set()
            if has_table(kb, "dtc_card"):
                existing_cards = {
                    (r[0].upper(), r[1], r[2], r[3])
                    for r in kb.execute("SELECT model, year_min, year_max, code FROM dtc_card")
                }

            for comm_th, nc_all, _, mod, y0, y1 in by_make[slug]:
                vids = [
                    r[0]
                    for r in kb.execute(
                        "SELECT id FROM vehicle WHERE upper(model)=upper(?) AND year BETWEEN ? AND ?",
                        (mod, y0, y1),
                    )
                ]
                if not vids:
                    continue
                q = ",".join("?" * len(vids))
                proc_codes = [
                    r[0]
                    for r in kb.execute(f"SELECT DISTINCT code FROM dtc_procedure WHERE vehicle_id IN ({q})", vids)
                    if r[0] in known_dtc
                ]
                want_k = norm_model(slug, mod)
                mod_code_freq = {}
                for tm, cd, cnt in kb.execute(
                    "SELECT t.model, c.code, count(*) FROM comm_code c JOIN comm_thread t ON t.id=c.thread_id "
                    "WHERE t.model IS NOT NULL AND t.model!='' AND c.op_had=1 GROUP BY t.model, c.code"
                ):
                    if norm_model(slug, tm) == want_k:
                        mod_code_freq[cd] = mod_code_freq.get(cd, 0) + cnt
                proc_codes.sort(
                    key=lambda cd: (
                        -mod_code_freq.get(cd, 0),
                        -make_code_freq.get(cd, 0),
                        0 if cd.startswith("P0") else (1 if cd.startswith("P") else 2),
                        cd,
                    )
                )
                rw = [cd for cd in proc_codes if mod_code_freq.get(cd, 0) > 0 or make_code_freq.get(cd, 0) > 0 or cd.startswith("P0")]
                chosen = (rw if len(rw) >= 20 else proc_codes)[:a.top_codes]

                written_mod = 0
                for cd in chosen:
                    if (mod.upper(), y0, y1, cd) in existing_cards:
                        total_skipped_existing += 1
                        continue
                    pkt = build_packet(kb, slug, make_label, mod, y0, y1, vids, cd, a.fsm_chars, a.knowledge_k)
                    if pkt:
                        gz.write(json.dumps(pkt, ensure_ascii=False) + "\n")
                        written_mod += 1
                        total_written += 1

                manifest.append({
                    "make": slug, "model": mod, "years": f"{y0}-{y1}",
                    "comm_threads": comm_th, "cards": written_mod,
                })
                print(f"  [{slug:13s}] {mod:24s} {y0}-{y1} -> {written_mod:3d} cards (comm_th={comm_th:,})", flush=True)
            kb.close()

    with open(a.manifest, "w", encoding="utf-8") as mf:
        json.dump({"total_cards": total_written, "models": manifest}, mf, indent=2)

    mb = os.path.getsize(a.out) / (1024 * 1024)
    print(f"\nDONE in {time.time() - t0:.1f}s: {total_written:,} cards across {len(manifest)} models -> {a.out} ({mb:.1f} MB) [skipped {total_skipped_existing} existing]")


if __name__ == "__main__":
    main()
