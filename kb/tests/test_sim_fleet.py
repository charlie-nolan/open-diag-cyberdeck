"""tools/sim_fleet.py without any knowledge DB: its synthetic VINs and its J1979 encoder against the app's decoders.
    python -m pytest kb/tests/test_sim_fleet.py
"""
import os
import random
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import sim_fleet as S  # noqa: E402


class SimFleetTest(unittest.TestCase):
    def test_vins_have_valid_check_digit_and_year(self):
        rng = random.Random(7)
        for wmi, year in (("1HG", 2005), ("JF1", 2002), ("1GN", 2003), ("WBA", 2015)):
            vin = S.make_vin(rng, wmi, year)
            self.assertEqual(len(vin), 17)
            self.assertTrue(S.V.check_digit_ok(vin), vin)
            self.assertEqual(S.V.decode_vin(vin)["year"], year, vin)

    def test_every_scenario_round_trips_through_obd_decode(self):
        rng = random.Random(20261201)
        for name in sorted(set(S.SCENARIOS)):
            truth, _ = S.scenario(rng, name)
            line, errs = S.build_line(truth)
            self.assertEqual(errs, [], name)
            self.assertTrue(line, name)

    def test_no_make_dbs_means_no_makes(self):
        self.assertEqual(S.available_makes(os.path.join(ROOT, "no_such_kb_dir")), [])


if __name__ == "__main__":
    unittest.main()
