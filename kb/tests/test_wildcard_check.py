"""wildcard_check: unsourced numbers, pins, pages and anecdotes are marked; sourced ones are not."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "app"))
import wildcard_check as w  # noqa: E402

SRC = ("CASE: ECT 65 °C, MAP 30 kPa, idle 700 rpm, lambda 0.991\n"
       "[FSM: ENGINE (DIAGNOSTICS) > 5. ECM I/O Signal, p.401]\n"
       "| Crankshaft position sensor | Signal (+) | B135 | 1 | 0 | -7 — +7 |\n"
       "[CHARM: Engine > Injector > Testing] Injector resistance 11.6-12.4 ohms. Terminal 2 to ground.\n")

class T(unittest.TestCase):
    def test_invented_facts_marked(self):
        a = ("5. CKP dropout\nTest: scope pin 15 on the ECU, it gives 14.0V power. Seen it on 2002 Foresters "
             "with 250k+ miles. See p.212.")
        p = " | ".join(w.check(a, SRC))
        for bit in ("pin 15", "14.0V", "anecdote", "page 212"):
            self.assertIn(bit, p)

    def test_sourced_facts_pass(self):
        a = ("1. Injector winding open when hot\nClue: ECT 65 °C, MAP 30 kPa at 700 rpm.\nTest: resistance "
             "11.6-12.4 ohms at terminal 2 [CHARM: Engine > Injector > Testing]; B135-1 shows -7 to +7 V "
             "[FSM: ECM I/O Signal, p.401].")
        self.assertEqual(w.check(a, SRC), [])

    def test_other_makes_units(self):
        src = "2003 Tahoe 5.3L. [CHARM] Fuel pressure 380-410 kPa (55-62 psi), key on engine off."
        self.assertEqual(w.check("Test: fuel pressure should read 55-62 psi.", src), [])
        self.assertTrue(w.check("Test: fuel pressure should read 45 psi.", src))

    def test_code_digits_do_not_vouch_for_values(self):
        src = "CASE: codes P0012, P0304. Saved 2019. [FSM p.212] Cam timing. | Sensor | B12-3 | 1 |"
        p = " | ".join(w.check("Test: expect 12 V at the solenoid, 304 ohms, 212 kPa.", src))
        for bit in ("12 V", "304 ohms", "212 kPa"):
            self.assertIn(bit, p)
        self.assertEqual(w.check("Test: 1 V", src), [])

    def test_part_phrases(self):
        self.assertEqual(w.part_phrases("Collapsed hydraulic lifter on cylinder 3"), ["hydraulic lifter", "cylinder 3"])
        self.assertEqual(w.part_phrases("Cracked exhaust manifold leaking at the flange"),
                         ["exhaust manifold", "flange"])
        self.assertEqual(w.part_phrases("Intermittent short in the CKP sensor harness"), ["CKP sensor harness"])

    def test_ideas(self):
        a = "**1. Carbon on a valve**\nClue: x\n\n2) Cracked port\nTest: y\n3. Third"
        self.assertEqual([n for n, _ in w.ideas(a)], [1, 2, 3])
        self.assertEqual(w.ideas(a)[0][1], "Carbon on a valve")

if __name__ == "__main__":
    unittest.main()
