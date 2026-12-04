"""Unit tests covering the runtime, grounding, telemetry, and hardware safety audit fixes."""
import os
import sqlite3
import sys
import threading
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path[:0] = [os.path.join(ROOT, "app"), os.path.join(ROOT, "app", "ssm")]
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import answer_check
import faithfulness
import live_data
import llm_backend
import ssm_tests
import verdict_steps

try:
    from ui import context as ui_context
except ImportError:
    ui_context = None


class _FakeCaps:
    sys_id = b"\xa2\x10\x11"
    has_actuator_tests = True
    has_test_mode = False

    def actuator_tests_reference(self):
        return [{"title": "Fuel pump relay", "addr": 0x61, "addr_bit": 1}]


class _FakeLink:
    def __init__(self):
        self.writes = []

    def write(self, payload):
        self.writes.append(payload)
        return bytes([0xF8, payload[4]])

    def close(self):
        pass


class _FakeRetriever:
    def __init__(self):
        self.db = sqlite3.connect(":memory:")
        self.db.executescript(
            "CREATE TABLE doc(id INTEGER PRIMARY KEY, kind TEXT);"
            "CREATE TABLE section(id INTEGER PRIMARY KEY, doc_id INTEGER, body TEXT);"
            "CREATE TABLE dtc_procedure(code TEXT, section_id INTEGER);"
        )
        self.model = None
        self.year = None
        self.cards = []
        self.dtcs = []
        self.fsm_queries = []

    def close(self):
        self.db.close()

    def _veh_filter(self, col="s.id"):
        return "", []

    def card(self, code):
        self.cards.append(code)
        return f"[CARD] {code} causes"

    def dtc(self, code, chars=1500):
        self.dtcs.append(code)
        return f"[DTC] {code}: diag"

    def search_fsm(self, text, k=2):
        self.fsm_queries.append(text)
        return ["[FSM: Fuel Trim Diagnostics, p.12]\nInspect intake vacuum lines."]

    def context_for(self, text, budget=2500):
        return "[FSM: Base Diagnostics, p.5]\nCheck basics."


class TestAuditFixes(unittest.TestCase):
    def test_ssm_stop_during_preflight_blocks_start(self):
        link = _FakeLink()
        tests = ssm_tests.SubaruTests(link, caps=_FakeCaps())
        in_preflight = threading.Event()
        release_preflight = threading.Event()

        def slow_preflight():
            in_preflight.set()
            release_preflight.wait(2.0)

        tests.preflight = slow_preflight
        errs = []

        def starter():
            try:
                tests.start(0)
            except Exception as e:
                errs.append(e)

        t = threading.Thread(target=starter)
        t.start()
        self.assertTrue(in_preflight.wait(2.0))
        self.assertTrue(tests.stop())
        release_preflight.set()
        t.join(2.0)
        self.assertEqual(len(errs), 1)
        self.assertIsInstance(errs[0], ssm_tests.Refused)
        actuator_bit_writes = [p for p in link.writes if len(p) >= 5 and p[4] != 0x00]
        self.assertEqual(actuator_bit_writes, [])

    def test_answer_check_two_char_and_chat_notes(self):
        issues = [{"PARTS": "knock sensor", "name": "Knock sensor", "also": False}]
        case_o2 = {"ruled_out": "O2 sensor tested normal", "history": "", "chat_notes": ""}
        self.assertEqual(answer_check.check(issues, case_o2, None), [])

        issues_o2 = [{"PARTS": "front O2 sensor", "name": "Front O2 sensor", "also": False}]
        case_notes = {
            "ruled_out": "",
            "history": "",
            "chat_notes": "Replaced the front O2 sensor yesterday with OEM unit.",
        }
        notes = answer_check.check(issues_o2, case_notes, None)
        self.assertEqual(len(notes), 1)
        self.assertIn("chat notes", notes[0])

    def test_verdict_steps_multiline_opinion_candidates(self):
        opinions = (
            "Saved debate (competing explanations weighed, unresolved):\n"
            "IDEA: Vacuum leak at intake gasket\n"
            "FOR: high idle trims\n"
            "AGAINST: smoke test not run yet\n"
            "COST: quick\n"
            "Saved wildcard ideas (long shots the mechanic wanted kept):\n"
            "1. Cracked brake booster hose\n"
            "Clue: hissing when braking\n"
            "Test: pinch booster hose at idle\n"
            "SOURCE CHECK (Python, not the model):\n"
            "  1. closest manual page: [FSM: Intake]\n"
            "  ! fake item in source check\n"
        )
        cands = verdict_steps.opinion_candidates(opinions)
        self.assertEqual(len(cands), 2)
        self.assertIn("Vacuum leak at intake gasket", cands[0]["name"])
        self.assertIn("FOR: high idle trims", cands[0]["name"])
        self.assertIn("Cracked brake booster hose", cands[1]["name"])
        self.assertIn("Clue: hissing when braking", cands[1]["name"])
        self.assertFalse(any("source check" in c["name"].lower() or "fake item" in c["name"].lower() for c in cands))

    def test_faithfulness_think_strip_and_citations(self):
        prompt = (
            "CASE:\nDTC P0171\n\n"
            "FSM DATA:\n"
            "[FSM: Fuel System, p.12]\n"
            "Fuel rail pressure spec 43 psi. Torque valve bolts to 18 N·m."
        )
        ans = (
            "<think>Maybe 99 N·m or part #99999AA000?</think>\n"
            "Set fuel pressure to 43 psi per [FSM: Fuel System, p.99]."
        )
        probs, found = faithfulness.check(ans, prompt)
        self.assertTrue(any("not on the page it cites" in p for p in probs))
        self.assertFalse(any("99" in p or "99999" in p for p in probs))
        ans_mismatch = "Torque valve bolts to 18 N·m per [FSM: Exhaust Manifold, p.12]."
        probs2, _ = faithfulness.check(ans_mismatch, prompt)
        self.assertTrue(any("not on the page it cites" in p for p in probs2))
        rep = faithfulness.format_report([], {"18 N·m": "FSM: Fuel System, p.12"})
        self.assertIn("1 spec/part/price item(s), all on the pages given", rep)

    def test_live_data_bank2_obd2_aliases_and_cap(self):
        txt = (
            "RPM 750 | COOLANT_TEMP 89 C | SHORT_FUEL_TRIM_2 8.5 % | LONG_FUEL_TRIM_2 11.2 % | "
            "INTAKE_PRESSURE 35 kPa | O2_B2S1 0.44 V | CONTROL_MODULE_VOLTAGE 14.1 V"
        )
        parsed = live_data.parse(txt)
        self.assertAlmostEqual(parsed["stft2"], 8.5)
        self.assertAlmostEqual(parsed["ltft2"], 11.2)
        self.assertAlmostEqual(parsed["o2b2"], 0.44)
        self.assertAlmostEqual(parsed["map"], 35.0)
        self.assertAlmostEqual(parsed["volts"], 14.1)
        explained = "\n".join(live_data.explain(txt))
        self.assertIn("Bank 2 front O2", explained)
        self.assertIn("Total fuel trim bank 2", explained)

        samples = [
            (i * 30, "P0171", f"SPEED {10 + i} km/h | RPM {800 + i * 50} | LOAD 35 % | ECT 90 C | "
                              f"STFT1 5.0 % | LTFT1 12.0 % | STFT2 4.0 % | LTFT2 10.5 % | VOLTS 14.1 V")
            for i in range(25)
        ]
        drv = live_data.drive_summary(samples, max_rows=10, max_chars=700)
        self.assertLessEqual(len(drv), 700)
        self.assertIn("average bank 2 total trim", drv)

    def test_needs_think_tag_heuristic(self):
        self.assertFalse(llm_backend._needs_think_tag("Qwen3-4B-Diag_W8A8_RK3588.rkllm"))
        self.assertFalse(llm_backend._needs_think_tag("Qwen3-4B-Instruct-2507.rkllm"))
        self.assertTrue(llm_backend._needs_think_tag("Qwen3.5-9B-Diag_W8A8_RK3588.rkllm"))
        self.assertTrue(llm_backend._needs_think_tag("Qwen3-8B-W4A16.rkllm"))

    @unittest.skipIf(ui_context is None, "ui.context requires PyQt6")
    def test_case_context_active_dtc_scoping(self):
        r1 = _FakeRetriever()
        self.addCleanup(r1.close)
        out_none = ui_context.case_context(r1, "Symptom P0171 lean idle", budget=1500, scraped=False, dtcs=[])
        self.assertEqual(r1.dtcs, [])
        self.assertTrue(out_none)

        r2 = _FakeRetriever()
        self.addCleanup(r2.close)
        ui_context.case_context(r2, "Mentioned P0300 earlier, check P0171", budget=1500, scraped=False, dtcs=["P0171"])
        self.assertEqual(set(r2.dtcs), {"P0171"})

        r3 = _FakeRetriever()
        self.addCleanup(r3.close)
        text = (
            "DTCs: P0171\n"
            "Symptoms: rough idle, no P0300 today\n"
            "Verified good / ruled out: no P0420 catalytic converter fine\n"
            "History: fixed P0128 thermostat last year\n"
            "Earlier visits to this car (deck's records): saw P0455 in summer"
        )
        ui_context.case_context(r3, text, budget=1500, scraped=False, dtcs=None)
        self.assertEqual(set(r3.dtcs), {"P0171"})


if __name__ == "__main__":
    unittest.main()
