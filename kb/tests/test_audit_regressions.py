"""Regression tests for concurrency, cross-make matching, chat notes, and prompt hygiene fixes."""
import importlib.util
import os
import sqlite3
import sys
import tempfile
import threading
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path[:0] = [os.path.join(ROOT, "app")]
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import answer_check
import community_ref
import cross_make as CM
import llm_backend

try:
    from ui import context as ui_context
    from ui import models as ui_models
    from ui.screens import chat as ui_chat
    from ui.screens import repairplan as ui_repairplan
except ImportError:
    ui_context = ui_models = ui_chat = ui_repairplan = None


def _make_comm_db(path, entries):
    con = sqlite3.connect(path)
    con.executescript(
        """
        CREATE TABLE comm_thread (id INTEGER PRIMARY KEY, src TEXT, tid TEXT, url TEXT, title TEXT,
            created INTEGER, score INTEGER, n_replies INTEGER, quality TEXT, model TEXT, year INTEGER, engine TEXT, sub TEXT);
        CREATE TABLE comm_code (thread_id INTEGER, code TEXT, op_had INTEGER, seg INTEGER, who TEXT, quote TEXT);
        CREATE TABLE comm_cause (thread_id INTEGER, cause_key TEXT, label TEXT, role TEXT);
        CREATE TABLE comm_outcome (thread_id INTEGER, component TEXT, fix TEXT, seg INTEGER, quote TEXT);
        CREATE TABLE comm_test (thread_id INTEGER, test TEXT, tool TEXT, component TEXT, result TEXT,
            status TEXT, who TEXT, quote TEXT, id INTEGER, seg INTEGER);
        CREATE TABLE comm_chain (thread_id INTEGER, steps TEXT);
        CREATE TABLE comm_link (kind TEXT, row_id INTEGER, section_id INTEGER, rank INTEGER);
        CREATE TABLE dtc (code TEXT PRIMARY KEY, module TEXT, description TEXT);
        """
    )
    for tid, code, part in entries:
        con.execute(
            "INSERT INTO comm_thread (id, src, tid, url, title, quality, model, year, sub) VALUES (?,?,?,?,?,?,?,?,?)",
            (tid, "f", str(tid), f"https://example.org/{os.path.basename(path)}/{tid}", "t", "ok", "Car", 2008, "sub"),
        )
        con.execute("INSERT INTO comm_code VALUES (?,?,1,0,'op','')", (tid, code))
        con.execute("INSERT INTO comm_cause VALUES (?,?,?,?)", (tid, part, part, "fix_confirmed"))
    con.commit()
    con.close()


class TestAuditRegressions(unittest.TestCase):
    def test_answer_check_clauses_questions_and_new_symptom(self):
        self.assertEqual(
            answer_check._replaced_in("coil", "should I replace the coil?"),
            "",
        )
        self.assertEqual(
            answer_check._replaced_in("misfire", "got a new misfire on cylinder 3"),
            "",
        )
        self.assertEqual(
            answer_check._replaced_in("timing belt", "No record of the timing belt ever being replaced."),
            "",
        )
        self.assertTrue(
            answer_check._replaced_in("starter", "car would not start so I replaced the starter.")
        )
        self.assertTrue(
            answer_check._replaced_in("spark plugs", "idle is not smooth and replaced the spark plugs")
        )
        self.assertTrue(
            answer_check._replaced_in("thermostat", "Thermostat is new (6 months).")
        )

    def test_community_ref_per_thread_and_exclude(self):
        self.assertFalse(hasattr(community_ref, "_VEC_LOADED"))
        self.assertFalse(hasattr(community_ref, "_ANN_READY"))
        with tempfile.TemporaryDirectory() as td:
            dbs = []
            for i in range(10):
                p = os.path.join(td, f"mk{i}.db")
                _make_comm_db(p, [(1, "P0301", "coil"), (2, "P0301", "plugs")])
                dbs.append(p)

            res = community_ref.community(dbs[0], code="P0301", exclude_threads=(1,))
            self.assertEqual(res["threads"], 1)
            self.assertEqual([c["cause"] for c in res["causes"]], ["plugs"])

            c_main, p_main = community_ref._open(dbs[0])
            entry_main = community_ref._cached_entry(c_main, p_main)
            self.assertIsNotNone(entry_main)
            self.assertFalse(entry_main["vec"])
            self.assertIsNone(entry_main["ann"])

            errs = []
            worker_state = {}

            def worker():
                try:
                    c0, p0 = community_ref._open(dbs[0])
                    e0 = community_ref._cached_entry(c0, p0)
                    worker_state["vec_before"] = e0["vec"]
                    e0["vec"] = True
                    e0["ann"] = True
                    if importlib.util.find_spec("sqlite_vec") is not None:
                        c1, p1 = community_ref._open(dbs[1])
                        community_ref._ensure_vec(c1, p1)
                        worker_state["v1"] = c1.execute("SELECT vec_version()").fetchone()[0]
                    for p in dbs[1:]:
                        community_ref._open(p)
                except Exception as exc:
                    errs.append(exc)

            t = threading.Thread(target=worker)
            t.start()
            t.join()
            self.assertEqual(errs, [])
            self.assertEqual(worker_state.get("vec_before"), False)
            self.assertFalse(entry_main["vec"])
            self.assertIsNone(entry_main["ann"])

            second_state = {}

            def worker2():
                try:
                    c0, p0 = community_ref._open(dbs[0])
                    e0 = community_ref._cached_entry(c0, p0)
                    second_state["vec"] = e0["vec"]
                    second_state["ann"] = e0["ann"]
                    if importlib.util.find_spec("sqlite_vec") is not None:
                        community_ref._ensure_vec(c0, p0)
                        second_state["v0"] = c0.execute("SELECT vec_version()").fetchone()[0]
                except Exception as exc:
                    errs.append(exc)

            t2 = threading.Thread(target=worker2)
            t2.start()
            t2.join()
            self.assertEqual(errs, [])
            self.assertFalse(second_state.get("vec"))
            self.assertIsNone(second_state.get("ann"))
            if importlib.util.find_spec("sqlite_vec") is not None:
                self.assertTrue(worker_state.get("v1"))
                self.assertTrue(second_state.get("v0"))

            rows = c_main.execute("SELECT id FROM comm_thread ORDER BY id").fetchall()
            self.assertEqual(rows, [(1,), (2,)])

    def test_cross_make_family_make_dbs_and_header(self):
        o2_low = CM.family("O2 Sensor Circuit Low Voltage")
        ref_low = CM.family("Sensor Reference Voltage 'A' Circuit Low")
        evap_low = CM.family("Evaporative Emissions (EVAP) Fuel Vapor Temperature Sensor Circuit Low Voltage")
        self.assertIn("o2", o2_low)
        self.assertFalse(CM._same(o2_low, ref_low))
        self.assertFalse(CM._same(o2_low, evap_low))
        self.assertTrue(CM._same(CM.family("Cylinder 1 Misfire Detected"), CM.family("Cylinder 3 Misfire Detected")))
        self.assertTrue(CM._same(CM.family("Cylinder 1 Misfire Detected"), CM.family("Random/Multiple Cylinder Misfire Detected")))

        with tempfile.TemporaryDirectory() as d1, tempfile.TemporaryDirectory() as d2:
            CM._DBS = {}
            CM._FAM.clear()
            _make_comm_db(os.path.join(d1, "alpha.db"), [(1, "P0301", "coil")])
            _make_comm_db(os.path.join(d2, "beta.db"), [(1, "P0301", "injector")])
            try:
                m1 = CM.make_dbs(d1)
                m2 = CM.make_dbs(d2)
                self.assertEqual([x[0] for x in m1], ["Alpha"])
                self.assertEqual([x[0] for x in m2], ["Beta"])
                blk = CM.block(d1, ["P0301"], own_db=os.path.join(d1, "alpha.db"), compact=True)
                if blk:
                    self.assertIn("reported fixed", blk)
            finally:
                CM._DBS = {}
                CM._FAM.clear()

    @unittest.skipIf(ui_chat is None, "PyQt6 UI modules not installed")
    def test_chat_declarative_notes_skips_questions(self):
        out = ui_chat.declarative_notes("Replaced the spark plugs yesterday. Should I replace the coil? Could it be a vacuum leak?")
        self.assertEqual(out, "Replaced the spark plugs yesterday.")
        self.assertEqual(ui_chat.declarative_notes("Should I replace the MAF sensor?"), "")
        self.assertEqual(ui_chat.declarative_notes("Should I replace the coil"), "")
        self.assertEqual(ui_chat.declarative_notes("How do I test the EGR valve"), "")
        self.assertEqual(
            ui_chat.declarative_notes("When I swapped coils 3 and 4 the misfire followed."),
            "When I swapped coils 3 and 4 the misfire followed.",
        )
        self.assertEqual(
            ui_chat.declarative_notes("Where the vacuum hose meets the manifold there is a crack."),
            "Where the vacuum hose meets the manifold there is a crack.",
        )
        self.assertEqual(
            ui_chat.declarative_notes("Did a compression test, 150 psi on all 4."),
            "Did a compression test, 150 psi on all 4.",
        )

    @unittest.skipIf(ui_models is None, "PyQt6 UI modules not installed")
    def test_thinking_deep_model_seed_and_context_clamp(self):
        captured = {}

        def fake(self, prompt, on_token, keep_history=False, max_new_tokens=None, temperature=None):
            captured["max_tokens"] = max_new_tokens
            captured["seed"] = self.options.get("seed")
            return "<think>ok</think>DONE"

        orig = llm_backend.OpenAICompatModel.generate
        llm_backend.OpenAICompatModel.generate = fake
        try:
            m = ui_models.ThinkingDeepModel("x", url="http://127.0.0.1:9/v1", key_env="", enable_thinking=True,
                                            template_kwargs=True, effort="low", think_budget=1536)
            ui_models.ThinkingDeepModel.NEXT_CALL = {"seed": 42, "think_budget": 1024}
            res = m.generate("p" * int(m.CTX * 3.5), lambda t: None, max_new_tokens=3000)
            self.assertEqual(res, "DONE")
            self.assertEqual(captured["seed"], 42)
            self.assertEqual(captured["max_tokens"], 64)
            self.assertNotIn("seed", m.options)
        finally:
            ui_models.ThinkingDeepModel.NEXT_CALL = {}
            llm_backend.OpenAICompatModel.generate = orig

    @unittest.skipIf(ui_context is None, "PyQt6 UI modules not installed")
    def test_case_context_skips_duplicate_cross_make(self):
        calls = []
        orig_cross = ui_context.cross_block
        ui_context.cross_block = lambda *a, **k: calls.append(1) or "[ACROSS ALL CARS: dup]"

        class _R:
            kb_path = ""
            embed = None
            model = None
            year = None

            def search_fsm(self, text, k=2, chars=900):
                return ["manual hit"]

            def context_for(self, text, budget=2500):
                return "manual ctx"

        orig_cfg = ui_context.CFG.get("cross_make")
        ui_context.CFG["cross_make"] = True
        try:
            out1 = ui_context.case_context(_R(), "Symptoms: idle\n[ACROSS ALL CARS: background only]\n- coil", budget=2000, scraped=True)
            self.assertEqual(calls, [])
            self.assertNotIn("[ACROSS ALL CARS: dup]", out1)
            out2 = ui_context.case_context(_R(), "Symptoms: idle", budget=2000, scraped=True, include_cross=False)
            self.assertEqual(calls, [])
            self.assertNotIn("[ACROSS ALL CARS: dup]", out2)
        finally:
            ui_context.cross_block = orig_cross
            ui_context.CFG["cross_make"] = orig_cfg

    @unittest.skipIf(ui_repairplan is None, "PyQt6 UI modules not installed")
    def test_procedure_candidates_escapes_like_wildcards(self):
        with tempfile.TemporaryDirectory() as td:
            kbp = os.path.join(td, "test.db")
            con = sqlite3.connect(kbp)
            con.executescript(
                """
                CREATE TABLE doc (id INTEGER PRIMARY KEY, kind TEXT);
                CREATE TABLE section (id INTEGER PRIMARY KEY, doc_id INTEGER, path TEXT, page TEXT, body TEXT, images TEXT);
                CREATE TABLE section_vehicle (section_id INTEGER, vehicle_id INTEGER);
                INSERT INTO doc VALUES (1, 'fsm');
                INSERT INTO section VALUES (10, 1, '100%_Match > Removal', 'p.1', 'Step 1', '[]');
                INSERT INTO section VALUES (11, 1, '100X_Other > Removal', 'p.2', 'Wrong section', '[]');
                """
            )
            con.commit()
            con.close()

            class _FakeR:
                _lock = threading.Lock()
                db = sqlite3.connect(kbp)

                def search_ids(self, text, k):
                    return [10]

                def _row(self, sid):
                    return ("100%_Match > Removal", "p.1", "Step 1", "fsm")

                def _fmt(self, path, page, body, chars, kind):
                    return f"[{path}]\n{body}"

            old_kb = ui_repairplan.CFG.get("kb_db")
            ui_repairplan.CFG["kb_db"] = kbp
            try:
                cands = ui_repairplan.procedure_candidates(_FakeR(), "Match")
                self.assertEqual(len(cands), 1)
                self.assertNotIn("Wrong section", cands[0][0])
            finally:
                ui_repairplan.CFG["kb_db"] = old_kb
                _FakeR.db.close()


if __name__ == "__main__":
    unittest.main()
