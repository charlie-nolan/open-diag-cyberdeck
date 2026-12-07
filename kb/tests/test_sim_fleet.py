"""Seeded fleet simulation (sim/fleet_sim.py) on a few makes: the app's decode / parse / explain / DATA CHECK
paths must give no FAIL, and the VIN helpers must handle the cases the simulation found. Read-only."""
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "app"))
import vehicle_id as V   # noqa: E402

HARD = {"pid-decode", "live-parse", "live-explain", "sanity", "crash", "resolve", "cards", "ssm", "codes"}

class VinHelpers(unittest.TestCase):
    def test_year_letter_in_position_7_before_2010(self):
        self.assertEqual(V.vin_year("1HGCG56A0WA000000"), 1998)
        self.assertEqual(V.vin_year("5J6RM4H50CL000000"), 2012)
        self.assertEqual(V.vin_year("JF2SF63592G000000"), 2002)

    def test_model_spelling(self):
        self.assertEqual(V.match_model("CR-V", ["", "Civic", "CR V"]), "CR V")
        self.assertEqual(V.match_model("XT6", ["XT", "XT-6"]), "XT-6")
        self.assertEqual(V.match_model("Civic", ["Civic", "Civic Si"]), "Civic")
        self.assertEqual(V.match_model("Foo", ["Bar"]), "")

class Fleet(unittest.TestCase):
    def test_three_makes(self):
        if not os.path.isfile(os.path.join(ROOT, "kb", "subaru.db")):
            self.skipTest("make DBs not on this machine")
        out = tempfile.mkdtemp(prefix="simfleet_")
        subprocess.run([sys.executable, os.path.join(ROOT, "sim", "fleet_sim.py"), "--makes",
                        "subaru,honda,toyota", "--per-make", "3", "--out", out], check=True,
                       capture_output=True, timeout=900)
        rows = [line.rstrip("\n").split("\t") for line in open(os.path.join(out, "problems.tsv"))]
        hard = [r for r in rows if r[3] == "FAIL" and r[2] in HARD]
        self.assertEqual(hard, [])

if __name__ == "__main__":
    unittest.main()
