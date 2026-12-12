"""workflow.py: parsing, source colours, ticks, plan text, packet. No Qt, no model. Mixed makes on purpose.
    python3 -m unittest kb/tests/test_workflow.py"""
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "app"))
import workflow as W  # noqa: E402

GIVEN = """CASE:
Vehicle: 2003 Chevrolet Tahoe
DTCs: P0171, P0174
- Intake manifold gasket leak: fixed in 41 threads across 9 makes (Chevrolet 12, Ford 8); suggested 3, ruled out 1 e.g. https://example.org/t/1
EVIDENCE:
[CHARM: Engine > Fuel Trim > Diagnostic Aids, p.12]
Fuel pressure 55-62 psi key on engine off.
[OWNER TESTS]
- smoke test at the intake (tool: smoke machine) -> leak at rear runner [ran; same model] https://example.org/t/9
"""
ANSWER = """thinking...</think>
=== SUSPECT 1: Intake manifold gasket leak ===
WHY: Both banks lean at idle and better at speed points at unmetered air shared by both banks.
EVIDENCE:
- Fuel pressure spec to rule the pump out [CHARM: Engine > Fuel Trim > Diagnostic Aids, p.12]
- Common fix (across cars: intake manifold gasket leak, 41 threads)
- Both bank codes set (case: P0171 and P0174)
- A made up page [FSM: Engine > Nonexistent Page, p.99]
AGAINST:
- none
TESTS:
1. Smoke test the intake: smoke at a runner confirms / no smoke clears (owner: 2004 Chevrolet Tahoe, https://example.org/t/9)
2. Spray test around the gasket: idle change confirms (general practice, not in manual)
3. Check a link that was never given (owner: 2001 Ford F150, https://nowhere.example/x)
REPAIR: replace intake manifold gasket
PARTS: intake manifold gasket
=== SUSPECT 2: MAF sensor reading low ===
WHY: Second most common across cars.
EVIDENCE:
- Count is wrong (across cars: intake manifold gasket leak, 500 threads)
TESTS:
1. Compare MAF g/s at idle to the expected value
REPAIR: clean or replace MAF sensor
PARTS: MAF sensor
"""


class T(unittest.TestCase):
    def setUp(self):
        self.s = W.parse_suspects(ANSWER)

    def test_parse(self):
        self.assertEqual([x["name"] for x in self.s], ["Intake manifold gasket leak", "MAF sensor reading low"])
        self.assertEqual(self.s[0]["REPAIR"], "replace intake manifold gasket")
        self.assertEqual(len(W.tests_of(self.s[0])), 3)
        self.assertEqual(W.parse_suspects("no format here"), [])

    def test_sources(self):
        kinds = [W.line_source(ln, GIVEN)[0] for ln in self.s[0]["EVIDENCE"].splitlines()]
        self.assertEqual(kinds, ["manual", "wide", "case", "bad"])
        kinds = [W.line_source(ln, GIVEN)[0] for ln in self.s[0]["TESTS"].splitlines()]
        self.assertEqual(kinds, ["owner", "general", "bad"])
        self.assertEqual(W.line_source(self.s[1]["EVIDENCE"], GIVEN)[0], "bad")
        self.assertEqual(W.line_source(self.s[1]["TESTS"], GIVEN)[0], "none")

    def test_coloured(self):
        body, counts, probs = W.coloured(self.s[0], GIVEN, {"OK": "#0f0", "AMBER": "#fa0", "RED": "#f00"})
        self.assertEqual(counts["bad"], 2)
        self.assertEqual(len(probs), 2)
        self.assertIn("#f00", body)
        self.assertNotIn("%", W.evidence_line(counts))

    def test_ticks_and_plan(self):
        self.s[0].update(state="confirmed", result="smoke at rear runner")
        self.s[1].update(state="ruled out", result="MAF 4.1 g/s at idle")
        res = W.results_text(self.s)
        self.assertIn("CONFIRMED; measured/seen: smoke at rear runner", res)
        self.assertIn("RULED OUT", res)
        merged = W.merge_results("- MAF sensor reading low: NOT TESTED\n- Old one: RULED OUT", res)
        self.assertEqual(merged.count("MAF sensor reading low"), 1)
        self.assertIn("Old one", merged)
        text = W.issues_text([self.s[0]])
        self.assertIn("=== ISSUE 1: Intake manifold gasket leak ===", text)
        self.assertIn("REPAIR: replace intake manifold gasket", text)
        p = W.office_packet({"vin": ""}, "2003 Chevrolet Tahoe", [self.s[0]], [self.s[1]],
                            {0: {"procedure": "[CHARM: x]", "labor": ["Intake gasket R&R: 2.1 h"], "parts": ["gasket: 123"]}})
        t = W.packet_text(p)
        self.assertIn("Labour: Intake gasket R&R: 2.1 h", t)
        self.assertIn("Tested and ruled out", t)
        self.assertNotIn("$", t)

    def test_prompt_has_no_car_or_cause(self):
        p, refs = W.suspects_prompt("", "CASE", "CTX", most=4, results="- x: RULED OUT", none_of=True)
        self.assertIn("No percentages", p)
        self.assertIn("ALREADY TESTED", p)
        p0, _ = W.suspects_prompt("", "CASE", "CTX", most=4)
        self.assertTrue(p.startswith(p0))
        for word in ("Forester", "Subaru", "gasket", "P0303", "P0304", "misfire"):
            self.assertNotIn(word, p)

    def test_ids(self):
        text, refs = W.stamp(GIVEN)
        self.assertEqual(refs["M1"], "[CHARM: Engine > Fuel Trim > Diagnostic Aids, p.12]")
        self.assertEqual(refs["O2"], "https://example.org/t/9")
        self.assertTrue(refs["W1"].startswith("Intake manifold gasket leak"))
        self.assertNotIn("https://", text)
        self.assertEqual(W.line_source("- spec [M1]", text, refs)[0], "manual")
        self.assertEqual(W.line_source("1. smoke test [O2] (2004 Chevrolet Tahoe)", text, refs)[0], "owner")
        self.assertEqual(W.line_source("- common [W1]", text, refs)[0], "wide")
        self.assertEqual(W.line_source("- invented [M7]", text, refs)[0], "bad")
        self.assertEqual(W.line_source("- wrong page [CHARM: Engine > Fuel Trim > Diagnostic Aids, p.99]", GIVEN)[0], "bad")
        self.assertIn("p.12]", W.expand("55-62 psi [M1]", refs))
        self.assertEqual(W.first_check("FIRST CHECK: watch trims at 2500 rpm: drop points to 1 / stay points to 2 [W1]\n"
                                       "=== SUSPECT 1: a ===\nWHY: x")[:11], "watch trims")

    def test_coverage(self):
        items = W.case_items("P0171 (stored), P0174, P0301", "rough idle when warm; stalls cold")
        self.assertEqual(items, ["P0171", "P0174", "P0301", "rough idle when warm", "stalls cold"])
        a = {"name": "A", "state": "confirmed", "EXPLAINS": "P0171, P0174, rough idle when warm"}
        b = {"name": "B", "state": "not tested", "EXPLAINS": "P0301 and the cold stalls"}
        c = {"name": "C", "state": "ruled out", "EXPLAINS": "P0301"}
        ex, un, offers = W.coverage(items, [a, b, c])
        self.assertEqual(un, ["P0301", "stalls cold"])
        self.assertEqual(offers["P0301"], ["B"])
        self.assertIn("NOT yet explained", W.coverage_text(items, [a, b, c]))
        b["state"] = "confirmed"
        self.assertIn("every code and symptom", W.coverage_text(items, [a, b, c]))
        self.assertEqual(W.coverage_text(items, [dict(a, state="not tested")]), "")

    def test_tools_and_credit(self):
        tools = W.tools_from_manual(["[FSM: 2005 Legacy > Brakes, p.3]\nRemove the caliper.\nUse ST 18360AA010 wrench to hold the hub.\n"])
        self.assertEqual(len(tools), 1)
        self.assertIn("belong to", W.credit("[FSM: 2005 Legacy > Brakes, p.3]"))

    def test_refs_from_prompt_and_diag_card(self):
        prompt, orig_refs = W.suspects_prompt(
            "",
            "Vehicle: 2003 Chevrolet Tahoe\nDTCs: P0171",
            "[DIAGNOSTIC CARD P0171]\nCheck trims\n\n[CHARM: Engine > MAF, p.4]\nSPEC\n\n"
            "[ACROSS ALL CARS]\n- Intake manifold gasket leak: fixed in 41 threads across 9 makes e.g. https://example.org/t/1",
            most=4,
        )
        self.assertEqual(orig_refs["C1"], "[DIAGNOSTIC CARD P0171]")
        rebuilt = W.refs_from_prompt(prompt)
        for k in ("M1", "C1", "O1", "W1"):
            self.assertIn(k, rebuilt)
        self.assertEqual(W.line_source("- card [C1]", prompt, rebuilt)[0], "card")
        self.assertEqual(W.line_source("- manual [M1]", prompt, rebuilt)[0], "manual")
        self.assertEqual(W.line_source("- wide [W1]", prompt, rebuilt)[0], "wide")
        self.assertEqual(W.line_source("1. owner check [O1]", prompt, rebuilt)[0], "owner")

    def test_labor_ops_abbreviations(self):
        import sqlite3
        import tempfile
        with tempfile.NamedTemporaryFile(suffix=".db") as tf:
            con = sqlite3.connect(tf.name)
            con.execute("CREATE TABLE vehicle (id INTEGER PRIMARY KEY, model TEXT, year INTEGER)")
            con.execute("CREATE TABLE section_vehicle (section_id INTEGER, vehicle_id INTEGER)")
            con.execute("CREATE TABLE labor (section_id INTEGER, operation TEXT, hours REAL)")
            con.execute("INSERT INTO vehicle VALUES (1, 'Tahoe', 2003)")
            con.execute("INSERT INTO section_vehicle VALUES (10, 1)")
            con.execute("INSERT INTO labor VALUES (10, 'Mass Air Flow Sensor Replace', 0.5)")
            con.commit()
            con.close()
            hits = W.labor_ops(tf.name, "replace MAF sensor", model="Tahoe", year=2003)
            self.assertEqual(hits, ["Mass Air Flow Sensor Replace: 0.5 h [CHARM labor table]"])


    def test_audit_20261212(self):
        # a test line '- Parts: ...' stays in TESTS; a capitalised '- PARTS:' is the field
        t = ("=== SUSPECT 1: Vacuum leak ===\nWHY: w\nTESTS:\n1. smoke test: smoke / none (general practice, not in "
             "manual)\n- Parts: none needed (case: note)\n**Repair:** fix it\n- PARTS: hose")
        d = W.parse_suspects(t)[0]
        self.assertIn("Parts: none needed", d["TESTS"])
        self.assertEqual((d["REPAIR"], d["PARTS"]), ("fix it", "hose"))
        # tool lines: nouns, not instructions
        got = [ln for ln, _ in W.tools_from_manual(["[FSM: X]\nPress the release tab.\nRemove the driver side panel."
                                                     "\nSupport the engine with a jack stand.\nUse a hydraulic press."])]
        self.assertEqual(got, ["Support the engine with a jack stand.", "Use a hydraulic press."])
        # card ids are expanded for the source check; a link id rebuilt from a prompt shows no fake target
        self.assertEqual(W.expand("[C1]", {"C1": "[CARD x]"}), "[CARD x]")
        self.assertEqual(W._refs_shown("a [O1]", {"O1": "[O1]"}), "")

    def test_labor_whole_words(self):
        import sqlite3
        import tempfile
        d = tempfile.mkdtemp()
        db = os.path.join(d, "m.db")
        con = sqlite3.connect(db)
        con.execute("CREATE TABLE labor (operation TEXT, hours REAL, section_id INTEGER)")
        con.executemany("INSERT INTO labor VALUES (?,?,1)", [
            ("Suspension > Lubricate > Chassis", 0.8), ("Maintenance > Indicator Reset", 0.2),
            ("Exhaust > Catalytic Converter > Replace", 1.4), ("Steering > Tie Rod Boot", 1.5),
            ("Engine > Piston Ring > Replace > One Cylinder", 15.0), ("Engine > Piston Ring > Replace", 14.0)])
        con.commit()
        con.close()
        self.assertEqual(W.labor_ops(db, "cat"), ["Exhaust > Catalytic Converter > Replace: 1.4 h [CHARM labor table]"])
        self.assertTrue(W.labor_ops(db, "piston ring")[0].startswith("Engine > Piston Ring > Replace: 14"))
        self.assertFalse([x for x in W.labor_ops(db, "ring") if "Steering" in x])


if __name__ == "__main__":
    unittest.main()
