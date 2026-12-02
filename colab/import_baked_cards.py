#!/usr/bin/env python3
"""
Import Colab-baked DTC cards (`top100_cards.jsonl`) into local `kb/<make>.db` files.

For each card:
  1. Fetches verbatim torque/fluid specs (`r.specs()`) and book labor (`r.labor()`) directly
     from the local `kb/<make>.db` (never LLM-written!).
  2. Renders the exact `text` format used by `card_baking/bake_cards.py`.
  3. Writes `kb/cards_<make>.db`, merges cleanly with `INSERT OR REPLACE` into `kb/<make>.db`
     (preserving any previously baked cards like 1998-2002 Forester!), rebuilds `dtc_card_fts`,
     embeds missing `dtc_card` vectors, and updates `kb/<make>.ann.db`.
"""
import argparse
import json
import os
import sqlite3
import subprocess
import sys
import time

ROOT = os.path.expanduser("~/subaru_cyberdeck")
KB_DIR = os.path.join(ROOT, "kb")
PY = os.path.join(ROOT, "venv/bin/python")
sys.path.insert(0, KB_DIR)
from kb_retriever import Retriever

CARD_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS dtc_card (
  code TEXT NOT NULL, model TEXT NOT NULL, year_min INTEGER NOT NULL, year_max INTEGER NOT NULL,
  engine TEXT, title TEXT NOT NULL, text TEXT NOT NULL, card_json TEXT NOT NULL, sources_json TEXT NOT NULL,
  forum_counts_json TEXT, dropped_json TEXT, llm_model TEXT, built_at TEXT,
  UNIQUE (code, model, year_min, year_max)
);
"""


def has_table(conn, name):
    return conn.execute("SELECT 1 FROM sqlite_master WHERE name=?", (name,)).fetchone() is not None


def render_card(code, desc, card, sources, specs, labor):
    by_id = {s["id"]: s for s in sources}
    for item in card["causes"] + card["fsm_steps"]:
        item["sources"] = [i for i in item["sources"] if i in by_id]
    out = [f"{code}: {desc}", card["summary"], ""]
    if card["causes"]:
        out.append("Owner-reported causes, most often reported first (not the manual's order):")
        for n, c in enumerate(card["causes"], 1):
            mark = "" if c.get("support", "yes") == "yes" else " (partly supported)"
            out.append(f"{n}. {c['cause']}{mark} [{', '.join(c['sources'])}]")
            out.append(f"   Why: {c['why']}")
            out.append(f"   Check: {c['how_to_check']}")
            if c.get("live_data"):
                out.append(f"   Watch: {'; '.join(c['live_data'])}")
    if card["fsm_steps"]:
        out += ["", "Manual procedure outline:"]
        out += [f"- {s['step']} [{', '.join(s['sources'])}]" for s in card["fsm_steps"]]
    if specs:
        out += ["", "Specs (from the manual, as printed):"] + [f"- {x}" for x in specs]
    if labor:
        out += ["", "Book labor / parts (CHARM):"] + [f"- {x}" for x in labor]
    if card.get("caution"):
        out += ["", f"Caution: {card['caution']}"]
    cited = {i for c in card["causes"] for i in c["sources"]} | {i for s in card["fsm_steps"] for i in s["sources"]}
    out += ["", "Sources:"]
    for i in sorted(cited, key=lambda x: (x[0], int(x[1:]))):
        s = by_id[i]
        out.append(f"[{i}] {s['label']}" + (f" {s['url']}" if s.get("url") else ""))
    return "\n".join(out)


def main():
    ap = argparse.ArgumentParser(description="Import Colab-baked DTC cards into kb/<make>.db")
    ap.add_argument("--cards-jsonl", required=True, help="Downloaded top100_cards.jsonl from Drive")
    ap.add_argument("--skip-embed", action="store_true")
    a = ap.parse_args()

    by_make = {}
    with open(a.cards_jsonl, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            r = json.loads(line)
            if r.get("status") != "ok":
                continue
            by_make.setdefault(r["make_slug"], {})[r["id"]] = r

    print(f"Loaded {sum(len(v) for v in by_make.values()):,} cards across {len(by_make)} makes.", flush=True)
    for slug, items in sorted(by_make.items()):
        db_path = os.path.join(KB_DIR, f"{slug}.db")
        if not os.path.isfile(db_path):
            print(f"[{slug}] Missing {db_path}, skipping", flush=True)
            continue
        t0 = time.time()
        cards_db = os.path.join(KB_DIR, f"cards_{slug}.db")
        cout = sqlite3.connect(cards_db)
        cout.executescript(CARD_SCHEMA_SQL)

        kb_ro = sqlite3.connect(db_path, timeout=60)
        has_labor = has_table(kb_ro, "labor")
        kb_ro.close()

        rets = {}
        rows_to_insert = []
        for rec in items.values():
            sk = (rec["model"], rec["year_max"])
            if sk not in rets:
                if len(rets) >= 8:
                    old = next(iter(rets))
                    rets.pop(old).db.close()
                rets[sk] = Retriever(db_path, model=sk[0], year=sk[1])
            ret = rets[sk]
            specs, labor = [], []
            for c in rec["card"]["causes"][:3]:
                try:
                    specs += ret.specs(c["cause"], limit=2)
                except Exception:
                    pass
                if has_labor:
                    try:
                        labor += ret.labor(c["cause"], limit=2)
                    except Exception:
                        pass
            specs = list(dict.fromkeys(specs))[:6]
            labor = list(dict.fromkeys(labor))[:6]
            text = render_card(rec["code"], rec["desc"], rec["card"], rec["sources"], specs, labor)
            rows_to_insert.append((
                rec["code"], rec["model"], rec["year_min"], rec["year_max"], None,
                f"{rec['code']}: {rec['desc']}", text,
                json.dumps(rec["card"], ensure_ascii=False),
                json.dumps(rec["sources"], ensure_ascii=False),
                json.dumps(rec["counts"], ensure_ascii=False),
                json.dumps(rec["dropped"], ensure_ascii=False),
                rec.get("llm_model", ""), rec.get("built_at", ""),
            ))

        for ret in rets.values():
            ret.db.close()
        rets.clear()

        cout.executemany("INSERT OR REPLACE INTO dtc_card VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", rows_to_insert)
        cout.commit()
        cout.close()

        kb_rw = sqlite3.connect(db_path, timeout=120)
        kb_rw.executescript(CARD_SCHEMA_SQL)
        kb_rw.execute(
            "CREATE VIRTUAL TABLE IF NOT EXISTS dtc_card_fts USING fts5(title, text, content='dtc_card', tokenize='porter unicode61')"
        )
        kb_rw.executemany(
            "INSERT OR REPLACE INTO dtc_card(code, model, year_min, year_max, engine, title, text, "
            "card_json, sources_json, forum_counts_json, dropped_json, llm_model, built_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            rows_to_insert,
        )
        kb_rw.execute("INSERT INTO dtc_card_fts(dtc_card_fts) VALUES ('rebuild')")
        kb_rw.commit()
        total_now = kb_rw.execute("SELECT count(*) FROM dtc_card").fetchone()[0]
        kb_rw.close()
        inserted = len(rows_to_insert)
        print(f"[{slug}] Merged {inserted:,} cards (total in kb/{slug}.db = {total_now:,}) in {time.time() - t0:.1f}s", flush=True)

        if not a.skip_embed:
            build_kb = os.path.join(KB_DIR, "build_subaru_kb.py")
            if os.path.isfile(build_kb):
                print(f"[{slug}] Embedding dtc_card vectors...", flush=True)
                subprocess.run([PY, build_kb, "--db", db_path, "embed", "--missing", "--only", "dtc_card"])
            ann = os.path.join(KB_DIR, "ann_index.py")
            if os.path.isfile(ann):
                subprocess.run([PY, ann, "build", db_path])


if __name__ == "__main__":
    main()
