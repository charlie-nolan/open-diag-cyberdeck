"""dataset hygiene: thread-ID holdout loading, fix-specificity checks, and verified outcome hit matching."""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "finetune"))
import build_clean_cpt_corpus as cpt
import build_multimode_dataset as mmd


class T(unittest.TestCase):
    def test_load_holdout_threads_dict_and_list(self):
        with tempfile.TemporaryDirectory() as td:
            p1 = os.path.join(td, "dict.json")
            with open(p1, "w", encoding="utf-8") as f:
                json.dump({
                    "threads": [
                        {"make": "Audi", "thread_id": 729},
                        {"make": "Mercedes Benz", "tid": "430"},
                        {"id": "mercedes_benz_431"},
                        "subaru_11790",
                    ]
                }, f)
            expected = {
                ("audi", 729),
                ("mercedes_benz", 430),
                ("mercedes_benz", 431),
                ("subaru", 11790),
            }
            self.assertEqual(mmd.load_holdout_threads(p1), expected)
            self.assertEqual(cpt.load_holdout_threads(p1), expected)

            p2 = os.path.join(td, "list.json")
            with open(p2, "w", encoding="utf-8") as f:
                json.dump(["bmw_964", {"make": "ford", "thread_id": 3317}], f)
            self.assertEqual(mmd.load_holdout_threads(p2), {("bmw", 964), ("ford", 3317)})
            self.assertEqual(mmd.load_holdout_threads(os.path.join(td, "missing.json")), set())

    def test_is_specific_fix_filters_vague_placeholders(self):
        self.assertFalse(mmd.is_specific_fix("", ""))
        self.assertFalse(mmd.is_specific_fix("", "took it to the shop"))
        self.assertFalse(mmd.is_specific_fix("coolant system", "mechanic performed repair"))
        self.assertFalse(mmd.is_specific_fix("", "dealer fixed"))
        self.assertTrue(mmd.is_specific_fix("MAF sensor", "replaced MAF sensor"))
        self.assertTrue(mmd.is_specific_fix("coupler connecting the Charge pipe", "reinstalled disconnected coupler"))
        self.assertTrue(mmd.is_specific_fix("ABS module", "Got a second hand abs module"))

    def test_gt_fix_hit_synonyms_and_misses(self):
        sus_abs = [{"name": "ASC-ECU (hydraulic unit) internal valve", "WHY": "C2104 pump fault", "REPAIR": "Replace hydraulic unit"}]
        self.assertTrue(mmd.gt_fix_hit(sus_abs, "ABS module", "Got a second hand abs module"))

        sus_inj = [{"name": "Cylinder 1 injector / fuel delivery fault", "WHY": "Clogged injector", "REPAIR": "Clean or replace fuel injector"}]
        self.assertTrue(mmd.gt_fix_hit(sus_inj, "injectors", "cleaned all 4 injectors"))

        sus_vac = [{"name": "Unmetered air leak in the induction tract", "WHY": "Post-MAF boost or charge leak", "REPAIR": "Reattach hose"}]
        self.assertTrue(mmd.gt_fix_hit(sus_vac, "coupler connecting the Charge pipe", "reinstalled disconnected coupler"))

        sus_ic = [{"name": "Pressurized intake/charge leak (intercooler/boot)", "WHY": "Split intercooler", "REPAIR": "Replace intercooler"}]
        self.assertTrue(mmd.gt_fix_hit(sus_ic, "intercooler", "replaced cracked intercooler"))

        sus_miss = [
            {"name": "EVAP purge flow fault", "WHY": "Purge valve stuck", "REPAIR": "Replace purge valve"},
            {"name": "IAC idle-speed control", "WHY": "Carbon buildup", "REPAIR": "Clean IAC"},
        ]
        self.assertFalse(mmd.gt_fix_hit(sus_miss, "MAF sensor", "replaced MAF sensor"))


if __name__ == "__main__":
    unittest.main()
