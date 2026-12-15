#!/usr/bin/env python3
"""Mark chat notes that are copies of the deck's own output (a wildcard idea, a debate, a verdict or a model answer
sent back into chat) so the models stop reading them as the mechanic's findings. Nothing is deleted: such a line
gets the prefix "[copied from a deck answer, not the mechanic's words]". Looks in the session DBs (open case and
every saved visit) and in the per-car record files.

    venv/bin/python tools/relabel_copied_notes.py            # dry run: lists what it would mark
    venv/bin/python tools/relabel_copied_notes.py --apply    # marks them (each file is backed up first, *.bak-<time>)
"""
import glob
import json
import os
import shutil
import sqlite3
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TAG = "[copied from a deck answer, not the mechanic's words] "
MODEL_KEYS = ("saved_wildcard", "saved_debate", "final_verdict", "wide_evidence", "suspects_json")


def norm(s):
    return " ".join((s or "").lower().split())


def deck_text(db):
    """Everything the deck's models wrote that this DB holds, normalized."""
    out = []
    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "chat_log" in tables:
        out += [m for (m,) in db.execute("SELECT message FROM chat_log WHERE sender NOT IN ('user', 'mechanic')")]
    if "chat" in tables:
        out += [m for (m,) in db.execute("SELECT message FROM chat WHERE sender NOT IN ('user', 'mechanic')")]
    if "session_state" in tables:
        out += [v for k, v in db.execute("SELECT key, value FROM session_state") if k in MODEL_KEYS]
    if "visit" in tables:
        for (cj,) in db.execute("SELECT case_json FROM visit"):
            try:
                c = json.loads(cj or "{}")
            except ValueError:
                continue
            out += [c.get(k) or "" for k in MODEL_KEYS]
    return " \n ".join(norm(x) for x in out if x)


def relabel(notes, text):
    lines, hits = [], []
    for ln in (notes or "").split("\n"):
        body = ln[2:] if ln.startswith("- ") else ln
        n = norm(body)
        if len(n) >= 40 and not body.startswith(TAG) and n[:120] in text:
            hits.append(body[:90])
            ln = "- " + TAG + body
        lines.append(ln)
    return "\n".join(lines), hits


def main():
    apply = "--apply" in sys.argv
    files = [p for p in [os.path.join(ROOT, "session_active.db"), os.path.join(ROOT, "session_next.db")] if os.path.isfile(p)]
    files += sorted(glob.glob(os.path.join(ROOT, "records", "*.db")))
    for path in files:
        db = sqlite3.connect(path)
        text = deck_text(db)
        changes = []
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "session_state" in tables:
            row = db.execute("SELECT value FROM session_state WHERE key='chat_notes'").fetchone()
            if row:
                new, hits = relabel(row[0], text)
                if hits:
                    changes.append(("UPDATE session_state SET value=? WHERE key='chat_notes'", (new,), "open case", hits))
        if "visit" in tables:
            key = "visit_ref" if "visit_ref" in [c[1] for c in db.execute("PRAGMA table_info(visit)")] else "id"
            for vid, cj in db.execute(f"SELECT {key}, case_json FROM visit").fetchall():
                try:
                    c = json.loads(cj or "{}")
                except ValueError:
                    continue
                new, hits = relabel(c.get("chat_notes"), text)
                if hits:
                    c["chat_notes"] = new
                    changes.append((f"UPDATE visit SET case_json=? WHERE {key}=?", (json.dumps(c), vid), f"visit {vid}", hits))
        for _, _, where, hits in changes:
            for h in hits:
                print(f"{os.path.basename(path)} {where}: {h}")
        if apply and changes:
            shutil.copy2(path, f"{path}.bak-{time.strftime('%Y%m%d_%H%M%S')}")
            with db:
                for sql, args, _, _ in changes:
                    db.execute(sql, args)
        db.close()
    print("marked" if apply else "dry run (add --apply to mark them)")


if __name__ == "__main__":
    main()
