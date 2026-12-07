"""
Tests for app/cross_make.py (cross-make evidence, codes matched by meaning) and Home mode on llama.cpp.
    python -m pytest kb/tests/test_cross_make.py

The makes, parts and threads are synthetic and drawn at random, so no car, code or cause is special.
"""
import os
import random
import sqlite3
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "app"))
import cross_make as X  # noqa: E402

RND = random.Random(11)
PART_A, PART_B = RND.sample(["widget sensor", "flux valve", "sprocket relay", "gizmo harness", "quark pump"], 2)
CYL = RND.sample(range(1, 7), 2)
MAKER_CODE = f"P1{RND.randint(100, 999)}"


def make_db(path, threads, dtc=()):
    c = sqlite3.connect(path)
    c.executescript("""
        CREATE TABLE comm_thread (id INTEGER PRIMARY KEY, src TEXT, tid TEXT, sub TEXT, url TEXT, title TEXT,
            created INTEGER, score INTEGER, n_replies INTEGER, quality TEXT, model TEXT, year INTEGER, engine TEXT);
        CREATE TABLE comm_code (thread_id INTEGER, code TEXT, op_had INTEGER, seg INTEGER, who TEXT, quote TEXT);
        CREATE TABLE comm_cause (thread_id INTEGER, cause_key TEXT, label TEXT, role TEXT);
        CREATE TABLE dtc (code TEXT PRIMARY KEY, module TEXT, description TEXT);
    """)
    for i, (code, part, role, model, year) in enumerate(threads, 1):
        c.execute("INSERT INTO comm_thread (id, src, tid, url, title, quality, model, year) VALUES (?,?,?,?,?,?,?,?)",
                  (i, "t", str(i), f"https://example.org/{os.path.basename(path)}/{i}", "t", "ok", model, year))
        c.execute("INSERT INTO comm_code VALUES (?,?,1,0,'op','')", (i, code))
        c.execute("INSERT INTO comm_cause VALUES (?,?,?,?)", (i, part, part, role))
    c.executemany("INSERT INTO dtc VALUES (?,?,?)", [(k, "engine", d) for k, d in dtc])
    c.commit()
    c.close()


class Meaning(unittest.TestCase):
    def test_family_drops_numbers(self):
        a = X.family(f"Cylinder {CYL[0]} Misfire Detected")
        b = X.family(f"Cylinder {CYL[1]} Misfire Detected")
        self.assertEqual(a, b)
        self.assertNotIn(str(CYL[0]), " ".join(a))

    def test_same_needs_enough_words(self):
        self.assertTrue(X._same(frozenset("cylinder misfire detected".split()),
                                frozenset("random multiple cylinder misfire detected".split())))
        self.assertFalse(X._same(frozenset(["sensor"]), frozenset("oxygen sensor circuit low".split())))
        self.assertFalse(X._same(frozenset(), frozenset(["sensor"])))

    def test_generic_codes(self):
        self.assertEqual(X.generic_codes(["p0301", "P1234", "P2187", "U1000", "bad"]), ["P0301", "P2187"])


class CrossMake(unittest.TestCase):
    def setUp(self):
        try:
            import obd.codes  # noqa: F401
        except ImportError:
            self.skipTest("python-obd not installed (the generic code meanings come from it)")
        self.dir = tempfile.mkdtemp()
        X._DBS = None
        X._FAM.clear()
        make_db(os.path.join(self.dir, "alpha.db"), [
            (f"P030{CYL[0]}", PART_A, "fix_confirmed", "Model A", 2005),
            (f"P030{CYL[0]}", PART_B, "suggested", "Model A", 2005),
            (MAKER_CODE, PART_B, "fix_confirmed", "Model A", 2005)])
        make_db(os.path.join(self.dir, "beta.db"), [
            (f"P030{CYL[1]}", PART_A, "fix_confirmed", "Model B", 2010),
            (MAKER_CODE, PART_A, "fix_confirmed", "Model B", 2010)])

    def tearDown(self):
        X._DBS = None
        X._FAM.clear()

    def test_generic_code_pools_by_meaning(self):
        own = os.path.join(self.dir, "beta.db")
        rows = X.gather(self.dir, [f"P030{CYL[1]}"], own_db=own)
        self.assertEqual({r[0] for r in rows}, {"Alpha", "Beta"})
        mech = X.mechanisms(rows, car_model="Model B", car_year=2010)
        self.assertEqual(mech[0]["mechanism"], PART_A)
        self.assertEqual((mech[0]["fixed"], mech[0]["makes"], mech[0]["this_car"]), (2, 2, 1))

    def test_maker_code_without_meaning_stays_with_its_make(self):
        own = os.path.join(self.dir, "beta.db")
        rows = X.gather(self.dir, [MAKER_CODE], own_db=own)
        self.assertEqual({r[0] for r in rows}, {"Beta"})

    def test_exclude_and_block(self):
        own = os.path.join(self.dir, "beta.db")
        text = X.block(self.dir, [f"P030{CYL[1]}"], own_db=own, exclude_threads=((own, 1),))
        self.assertIn("BACKGROUND KNOWLEDGE ONLY", text)
        self.assertIn("1 threads across 1 makes", text)
        self.assertIn("https://example.org/alpha.db/1", text)
        self.assertEqual(X.block(self.dir, ["P0999"], own_db=own), "")

    def test_owner_tests_and_compact(self):
        c = sqlite3.connect(os.path.join(self.dir, "alpha.db"))
        c.execute("CREATE TABLE comm_test (thread_id INTEGER, test TEXT, tool TEXT, result TEXT, status TEXT, score INTEGER)")
        c.execute("INSERT INTO comm_test VALUES (1, 'spray intake runner', 'carb cleaner', 'rpm jumps', 'ran', 10)")
        c.commit()
        c.close()
        text = X.block(self.dir, [f"P030{CYL[1]}"], own_db=os.path.join(self.dir, "beta.db"), tests=True, compact=True)
        self.assertIn("[ACROSS ALL CARS: background only.", text)
        self.assertIn("test an owner ran: spray intake runner (tool: carb cleaner) -> rpm jumps", text)
        self.assertIn("confirmed by the owner afterwards", text)


class HomeLlamaCpp(unittest.TestCase):
    def test_thinking_deep_strips_thinking_and_uses_card_sampling(self):
        try:
            from ui import models as M
        except Exception as e:
            self.skipTest(f"app modules not importable here: {e}")
        import llm_backend
        seen = {}

        def fake(self, prompt, on_token, keep_history=False, max_new_tokens=None, temperature=None):
            seen.update(n=max_new_tokens, t=temperature, opts=dict(self.options),
                        extra=dict(getattr(self, "template_extra", {})), think=self.think)
            return "<think>\nworking\n</think>\n\nANSWER"
        orig = llm_backend.OpenAICompatModel.generate
        llm_backend.OpenAICompatModel.generate = fake
        try:
            m = M.ThinkingDeepModel("x", url="http://127.0.0.1:9/v1", key_env="", enable_thinking=True,
                                    template_kwargs=True, effort="low", think_budget=1536)
            out = m.generate("p" * 3200, lambda t: None, max_new_tokens=2200, temperature=0.0)
            M.ThinkingDeepModel.NEXT_CALL = {"effort": "medium", "think_budget": 1024}
            out2 = m.generate("p" * 3200, lambda t: None, max_new_tokens=2200, temperature=0.0)
            after_opts = dict(m.options)
            after_extra = dict(getattr(m, "template_extra", {}))
        finally:
            llm_backend.OpenAICompatModel.generate = orig
        self.assertEqual(out, "ANSWER")
        self.assertEqual(out2, "ANSWER")
        self.assertEqual(seen["t"], 1.0)
        self.assertEqual(seen["opts"]["top_p"], 0.95)
        self.assertEqual(seen["opts"]["reasoning_budget_tokens"], 1024)
        self.assertEqual(seen["extra"]["reasoning_effort"], "medium")
        self.assertNotIn("reasoning_budget_tokens", after_opts)
        self.assertEqual(after_extra, {})
        self.assertTrue(seen["think"])
        self.assertLessEqual(seen["n"], m.CTX)
        self.assertGreater(seen["n"], 2200)


if __name__ == "__main__":
    unittest.main()
