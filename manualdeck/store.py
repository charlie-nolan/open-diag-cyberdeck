"""
Read-only access to one make's knowledge DB (kb/<make>.db) for the manual viewer. Standard library only, so it
runs on the deck as well as the PC. Every DB is opened mode=ro; nothing here writes to kb/.

Searching reuses kb/kb_retriever.Retriever without an embedder (keyword + exact code/identifier lookups, scoped
to the picked car), so no model is loaded and the viewer starts fast on the Pi.
"""
import json
import os
import re
import sqlite3
import threading

ROOT = os.path.expanduser(os.environ.get("CYBERDECK_ROOT", os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
KB_DIR = os.path.join(ROOT, "kb")
for _p in (os.path.join(ROOT, "kb"), os.path.join(ROOT, "app")):
    if _p not in os.sys.path:
        os.sys.path.insert(0, _p)

import vehicle_id                      # noqa: E402  (app/)
from kb_retriever import Retriever, DTC_RE   # noqa: E402  (kb/)

KNOWLEDGE_KINDS = [("tsb", "Service bulletins"), ("recall", "Recalls"), ("nhtsa_complaint", "NHTSA complaints"),
                   ("nhtsa_investigation", "NHTSA investigations"), ("forum_fix", "Forum fixes"),
                   ("stackexchange", "StackExchange")]


def ro(path):
    c = sqlite3.connect(f"file:{path}?mode=ro", uri=True, check_same_thread=False)
    try:
        c.execute("PRAGMA query_only=1")
        c.execute("PRAGMA cache_size=-16384")
    except sqlite3.Error:
        pass
    return c


def has_table(c, name):
    return c.execute("SELECT 1 FROM sqlite_master WHERE name=?", (name,)).fetchone() is not None


def fts_words(text):
    """Plain words -> a safe FTS5 query (every word, prefix on the last). '' when nothing usable."""
    ws = re.findall(r"[A-Za-z0-9]+", text or "")
    if not ws:
        return ""
    return " ".join(f'"{w}"' for w in ws[:12])


class Store:
    """One make's DB plus the car picked in the viewer. All methods hold one lock: the GUI calls them from a
    worker thread and sqlite connections must not be used by two threads at once."""

    def __init__(self, make, kb_dir=KB_DIR):
        self.make = make
        self.kb_dir = kb_dir
        self.path, ok = vehicle_id.kb_path_for(make, kb_dir)
        if not ok:
            raise FileNotFoundError(f"no knowledge DB for {make} in {kb_dir}")
        self.db = ro(self.path)
        self.lock = threading.RLock()
        self.model = self.year = self.engine = None
        self.r = Retriever(self.path)
        self.vehicle_ids = None
        slug = os.path.splitext(os.path.basename(self.path))[0]
        p = os.path.join(kb_dir, f"cards_{slug}.db")
        self.cards_db = ro(p) if os.path.isfile(p) else None
        p = os.path.join(kb_dir, f"{slug}.threads.db")
        self.threads_db = ro(p) if os.path.isfile(p) else None
        self.has_comm = has_table(self.db, "comm_thread")
        self.has_cards = has_table(self.db, "dtc_card")

    def close(self):
        for c in (self.db, self.cards_db, self.threads_db, getattr(self.r, "db", None)):
            try:
                c and c.close()
            except sqlite3.Error:
                pass

    def models(self):
        with self.lock:
            return [r[0] for r in self.db.execute("SELECT DISTINCT model FROM vehicle ORDER BY model")]

    def years(self, model):
        with self.lock:
            return [r[0] for r in self.db.execute(
                "SELECT DISTINCT year FROM vehicle WHERE upper(model)=upper(?) ORDER BY year DESC", (model,))]

    def engines(self, model, year):
        with self.lock:
            return [r[0] for r in self.db.execute(
                "SELECT DISTINCT engine FROM vehicle WHERE upper(model)=upper(?) AND year=? AND engine IS NOT NULL "
                "ORDER BY engine", (model, year))]

    def match_model(self, name):
        """The DB's own spelling of a model name from a VIN decode ('OUTBACK' -> 'Outback'), or ''."""
        if not name:
            return ""
        ms = self.models()
        low = name.strip().lower()
        for m in ms:
            if m.lower() == low:
                return m
        norm = lambda x: re.sub(r"[^a-z0-9]", "", x.lower())   # noqa: E731  'F-150' = 'F 150'
        for m in ms:
            if norm(m) == norm(name):
                return m
        words = re.sub(r"[^a-z0-9]+", " ", low)
        cand = [m for m in ms if re.search(rf"\b{re.escape(re.sub(r'[^a-z0-9]+', ' ', m.lower()).strip())}\b", words)]
        return max(cand, key=len) if cand else ""

    def set_car(self, model=None, year=None, engine=None):
        with self.lock:
            self.model, self.year, self.engine = model or None, int(year) if year else None, engine or None
            try:
                self.r.db.close()
            except sqlite3.Error:
                pass
            self.r = Retriever(self.path, model=self.model, year=self.year, engine=self.engine)
            self.vehicle_ids = self.r.vehicle_ids

    def car_label(self):
        bits = [str(self.year or ""), self.make, self.model or "(all models)", self.engine or ""]
        return " ".join(b for b in bits if b)

    def toc(self):
        """[(section id, doc kind, doc title, path, page)] of the picked car's pages, in reading order.
        [] when no model+year is picked (a whole make can be over a million pages: search it instead)."""
        if not self.vehicle_ids:
            return []
        q = ",".join("?" * len(self.vehicle_ids))
        with self.lock:
            return self.db.execute(
                "SELECT s.id, d.kind, d.title, s.path, s.page FROM section s JOIN doc d ON d.id=s.doc_id "
                f"WHERE s.id IN (SELECT section_id FROM section_vehicle WHERE vehicle_id IN ({q})) "
                "ORDER BY d.kind='charm', d.id, s.id", self.vehicle_ids).fetchall()

    def section(self, sid):
        with self.lock:
            row = self.db.execute(
                "SELECT s.id, s.doc_id, d.kind, d.title, s.chapter, s.topic, s.title, s.path, s.part, s.page, s.body, "
                "s.images, s.fsm_code FROM section s JOIN doc d ON d.id=s.doc_id WHERE s.id=?", (sid,)).fetchone()
            if not row:
                return None
            keys = ("id doc_id kind doc_title chapter topic title path part page body images fsm_code").split()
            out = dict(zip(keys, row))
            try:
                out["images"] = json.loads(out["images"] or "[]")
            except ValueError:
                out["images"] = []
            out["refs"] = self.db.execute("SELECT ref_text, to_id FROM section_ref WHERE from_id=?",
                                          (sid,)).fetchall()
            out["cars"] = self.db.execute(
                "SELECT v.model, min(v.year), max(v.year) FROM section_vehicle sv JOIN vehicle v ON v.id=sv.vehicle_id "
                "WHERE sv.section_id=? GROUP BY v.model ORDER BY v.model LIMIT 12", (sid,)).fetchall()
            out["codes"] = [r[0] for r in self.db.execute(
                "SELECT DISTINCT code FROM dtc_procedure WHERE section_id=? LIMIT 20", (sid,))]
            if has_table(self.db, "labor"):
                out["labor"] = self.db.execute(
                    "SELECT operation, hours, part_number, price FROM labor WHERE section_id=? LIMIT 200",
                    (sid,)).fetchall()
            return out

    def neighbour(self, sid, step):
        """The next (+1) or previous (-1) page of the same document, inside the picked car when one is picked."""
        with self.lock:
            doc = self.db.execute("SELECT doc_id FROM section WHERE id=?", (sid,)).fetchone()
            if not doc:
                return None
            cmp, order = (">", "ASC") if step > 0 else ("<", "DESC")
            vf, args = "", []
            if self.vehicle_ids:
                q = ",".join("?" * len(self.vehicle_ids))
                vf = f" AND id IN (SELECT section_id FROM section_vehicle WHERE vehicle_id IN ({q}))"
                args = list(self.vehicle_ids)
            row = self.db.execute(f"SELECT id FROM section WHERE doc_id=? AND id {cmp} ?{vf} ORDER BY id {order} LIMIT 1",
                                  [doc[0], sid] + args).fetchone()
            return row[0] if row else None

    def figures(self, sec):
        """[(name, local file or None, is_charm)] for a section's pictures. FSM figures are files on disk
        (kb/images/<doc>/<stem>.webp from ship_images.py, else the converted manual's folder on the PC);
        CHARM pictures come from the picture server and its cache (see pictures.py)."""
        out = []
        for n in sec.get("images") or []:
            if not isinstance(n, str):
                continue
            if n.startswith("/images/"):
                out.append((n, None, True))
                continue
            stem = os.path.splitext(n)[0]
            cands = [os.path.join(self.kb_dir, "images", str(sec["doc_id"]), stem + ".webp"),
                     os.path.join(ROOT, "test_batch_out", re.sub(r"\.md$", "", sec["doc_title"] or ""), n)]
            out.append((n, next((p for p in cands if os.path.isfile(p)), None), False))
        return out

    def search_manual(self, text, k=40):
        """[(section id, kind, path, page)], best first: trouble-code pages, then keyword/identifier matches."""
        with self.lock:
            ids = self.r.search_ids(text, k)
            if not ids:
                return []
            q = ",".join("?" * len(ids))
            rows = {r[0]: r for r in self.db.execute(
                f"SELECT s.id, d.kind, s.path, s.page FROM section s JOIN doc d ON d.id=s.doc_id WHERE s.id IN ({q})", ids)}
            return [rows[i] for i in ids if i in rows]

    def dtc(self, code):
        """(description or '', [(section id, kind, path, page)]) for one trouble code on the picked car."""
        code = code.strip().upper()
        with self.lock:
            d = self.db.execute("SELECT description, module FROM dtc WHERE code=?", (code,)).fetchone()
            vf, args = self.r._veh_filter()
            rows = self.db.execute(
                "SELECT DISTINCT s.id, doc.kind, s.path, s.page FROM dtc_procedure p JOIN section s ON s.id=p.section_id "
                f"JOIN doc ON doc.id=s.doc_id WHERE p.code=?{vf} ORDER BY doc.kind='charm', s.id LIMIT 200",
                [code] + args).fetchall()
            desc = (f"{d[0]}" + (f" ({d[1]})" if d[1] else "")) if d else ""
            return desc, rows

    def specs(self, text, limit=40):
        with self.lock:
            return self.r.specs(text, limit=limit)

    def labor(self, text, limit=40):
        with self.lock:
            return self.r.labor(text, limit=limit) if has_table(self.db, "labor") else []

    def knowledge_search(self, text, kinds=None, all_models=False, k=60):
        """[(id, kind, ref, model, year_min, year_max, title)]. Empty text lists the car's newest rows."""
        with self.lock:
            if (text or "").strip():
                ids = self.r.knowledge_ids(text, k, kinds=kinds, all_models=all_models)
            else:
                where, args = self.r._knowledge_scope(kinds, all_models)
                ids = [r[0] for r in self.db.execute(
                    "SELECT k.id FROM knowledge k" + (" WHERE " + " AND ".join(where) if where else "")
                    + " ORDER BY coalesce(k.year_min,0) DESC, k.id DESC LIMIT ?", args + [k])]
            if not ids:
                return []
            q = ",".join("?" * len(ids))
            rows = {r[0]: r for r in self.db.execute(
                f"SELECT id, kind, ref, model, year_min, year_max, title FROM knowledge WHERE id IN ({q})", ids)}
            return [rows[i] for i in ids if i in rows]

    def knowledge(self, kid):
        with self.lock:
            r = self.db.execute("SELECT id, kind, ref, model, year_min, year_max, title, body, url, confirmed "
                                "FROM knowledge WHERE id=?", (kid,)).fetchone()
            if not r:
                return None
            out = dict(zip("id kind ref model year_min year_max title body url confirmed".split(), r))
            if r[1] == "nhtsa_complaint" and has_table(self.db, "nhtsa_miles"):
                m = self.db.execute("SELECT miles, fail_date FROM nhtsa_miles WHERE ref=?", (r[2],)).fetchone()
                if m:
                    out["miles"], out["fail_date"] = m
            return out

    def _car_where(self, years_window=2):
        where, args = [], []
        if self.model:
            where.append("upper(t.model)=upper(?)")
            args.append(self.model)
            if self.year:
                where.append("t.year BETWEEN ? AND ?")
                args += [self.year - years_window, self.year + years_window]
        return where, args

    def community_search(self, text, all_models=False, k=60):
        """[(thread id, title, model, year, fix or '', status or '', n codes)]: what owners tested and fixed."""
        if not self.has_comm:
            return []
        with self.lock:
            where, wargs = ([], []) if all_models else self._car_where()
            text = (text or "").strip()
            codes = list(dict.fromkeys(c.upper() for c in DTC_RE.findall(text)))
            q = fts_words(DTC_RE.sub(" ", text))
            ids = []
            for use_codes, use_q in ((codes, q), (codes, ""), ([], q)) if (codes and q) else ((codes, q),):
                for i in self._comm_ids(use_codes, use_q, where, wargs, k):
                    if i not in ids:
                        ids.append(i)
                if len(ids) >= k:
                    break
            ids = ids[:k]
            if not ids:
                return []
            qm = ",".join("?" * len(ids))
            rows = {r[0]: r for r in self.db.execute(
                "SELECT t.id, t.title, t.model, t.year, o.fix, o.status, "
                "(SELECT count(*) FROM comm_code c WHERE c.thread_id=t.id) FROM comm_thread t "
                f"LEFT JOIN comm_outcome o ON o.thread_id=t.id WHERE t.id IN ({qm})", ids)}
            return [rows[i] for i in ids if i in rows]

    def _comm_ids(self, codes, q, where, wargs, k):
        sql, args, order = "SELECT t.id FROM comm_thread t", [], " ORDER BY t.n_replies DESC"
        if codes:
            sql += (" JOIN (SELECT DISTINCT thread_id FROM comm_code WHERE code IN "
                    f"({','.join('?' * len(codes))})) cc ON cc.thread_id=t.id")
            args += codes
        if q:
            sql += (" JOIN (SELECT d.thread_id tid, min(bm25(comm_doc_fts)) sc FROM comm_doc_fts f JOIN comm_doc d "
                    "ON d.id=f.rowid WHERE comm_doc_fts MATCH ? GROUP BY d.thread_id) m ON m.tid=t.id")
            args.append(q)
            order = " ORDER BY m.sc"
        sql += (" WHERE " + " AND ".join(where) if where else "") + order + " LIMIT ?"
        try:
            return [r[0] for r in self.db.execute(sql, args + wargs + [k])]
        except sqlite3.OperationalError:
            return []

    def thread(self, tid):
        """One owner thread: what was extracted from it, plus its original text when the threads file is here."""
        with self.lock:
            t = self.db.execute("SELECT id, src, tid, sub, url, title, created, n_replies, quality, model, year, engine, "
                                "transmission, mileage FROM comm_thread WHERE id=?", (tid,)).fetchone()
            if not t:
                return None
            out = dict(zip("id src tid sub url title created n_replies quality model year engine transmission "
                           "mileage".split(), t))
            q = lambda sql: self.db.execute(sql, (tid,)).fetchall()   # noqa: E731
            out["outcome"] = self.db.execute("SELECT fix, component, status, op_confirmed, came_back, quote "
                                             "FROM comm_outcome WHERE thread_id=?", (tid,)).fetchone()
            out["codes"] = q("SELECT code, op_had, quote FROM comm_code WHERE thread_id=?")
            out["symptoms"] = q("SELECT symptom, condition, quote FROM comm_symptom WHERE thread_id=? ORDER BY seg")
            out["tests"] = q("SELECT test, tool, component, result, status, who, quote FROM comm_test "
                             "WHERE thread_id=? ORDER BY seg")
            out["ruled_out"] = q("SELECT component, evidence, who, quote FROM comm_ruled_out WHERE thread_id=? ORDER BY seg")
            out["suggestions"] = q("SELECT component, reason, who, score FROM comm_suggestion WHERE thread_id=? "
                                   "ORDER BY score DESC")
            out["manual"] = q("SELECT DISTINCT s.id, s.path, s.page FROM comm_link l JOIN section s ON s.id=l.section_id "
                              "WHERE l.kind='outcome' AND l.row_id=? ORDER BY l.rank LIMIT 5")
            out["raw"] = ""
            if self.threads_db is not None:
                r = self.threads_db.execute("SELECT text FROM raw_thread WHERE src=? AND tid=?",
                                            (out["src"], out["tid"])).fetchone()
                out["raw"] = r[0] if r else ""
            return out

    def _card_dbs(self):
        dbs = []
        if self.cards_db is not None:
            dbs.append(("cards file", self.cards_db))
        if self.has_cards:
            dbs.append(("make DB", self.db))
        return dbs

    def cards_search(self, text, all_models=False, k=80):
        """[(source, code, model, year_min, year_max, title)]. A card in both files is listed once
        (the separate cards file wins: it is the newer bake)."""
        out, seen = [], set()
        text = (text or "").strip()
        codes = [c.upper() for c in DTC_RE.findall(text)]
        with self.lock:
            for src, c in self._card_dbs():
                where, args = [], []
                if self.model and not all_models:
                    where.append("upper(model)=upper(?)")
                    args.append(self.model)
                    if self.year:
                        where.append("? BETWEEN year_min AND year_max")
                        args.append(self.year)
                if codes:
                    where.append(f"code IN ({','.join('?' * len(codes))})")
                    args += codes
                elif text:
                    like = [w for w in re.findall(r"[A-Za-z0-9]{3,}", text)][:6]
                    for w in like:
                        where.append("(title LIKE ? OR text LIKE ?)")
                        args += [f"%{w}%", f"%{w}%"]
                rows = c.execute("SELECT code, model, year_min, year_max, title FROM dtc_card"
                                 + (" WHERE " + " AND ".join(where) if where else "")
                                 + " ORDER BY code, model, year_min LIMIT ?", args + [k]).fetchall()
                for r in rows:
                    key = tuple(r[:4])
                    if key not in seen:
                        seen.add(key)
                        out.append((src,) + tuple(r))
        return out[:k]

    def card(self, src, code, model, year_min, year_max):
        c = dict(self._card_dbs()).get(src)
        if c is None:
            return None
        with self.lock:
            r = c.execute("SELECT code, model, year_min, year_max, engine, title, text, sources_json, llm_model, "
                          "built_at FROM dtc_card WHERE code=? AND model=? AND year_min=? AND year_max=?",
                          (code, model, year_min, year_max)).fetchone()
        if not r:
            return None
        out = dict(zip("code model year_min year_max engine title text sources llm_model built_at".split(), r))
        try:
            out["sources"] = json.loads(out["sources"] or "[]")
        except ValueError:
            out["sources"] = []
        return out

    def counts(self):
        """What this make's DB holds, for the status line."""
        with self.lock:
            n = lambda sql: (self.db.execute(sql).fetchone() or [0])[0]   # noqa: E731
            out = {"pages": n("SELECT count(*) FROM section"), "bulletins etc.": n("SELECT count(*) FROM knowledge")}
            if self.has_comm:
                out["owner threads"] = n("SELECT count(*) FROM comm_thread")
            nc = 0
            for _, c in self._card_dbs():
                nc = max(nc, (c.execute("SELECT count(*) FROM dtc_card").fetchone() or [0])[0])
            if nc:
                out["cards"] = nc
            return out


def makes(kb_dir=KB_DIR):
    return vehicle_id.available_makes(kb_dir)


def decode_vin(vin):
    vin_db = os.path.join(KB_DIR, "vin.db")
    cache = os.path.join(ROOT, "cache", "vin_nhtsa.json")
    return vehicle_id.decode_vin(vin, vin_db if os.path.isfile(vin_db) else None,
                                 cache if os.path.isfile(cache) else None)


__all__ = ["Store", "makes", "decode_vin", "KNOWLEDGE_KINDS"]
