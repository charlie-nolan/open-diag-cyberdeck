"""procedures.py: scan-answered chart steps and chart grouping. Made-up chart rows in the FSM's
"No. | Step | Check | Yes | No" layout; no real car's codes or history (audit 2026-12-12)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "app"))
import procedures as P  # noqa: E402

TOOL = "Does the Select Monitor or OBD-II general scan tool"


def row(n, step, check, yes, no):
    return f"| {n} | {step} | {check} | {yes} | {no} |"


class T(unittest.TestCase):
    def test_any_other_dtc_does_not_count_the_charts_own_code(self):
        steps = {1: ("CHECK ANY OTHER DTC ON DISPLAY.", "Is any other DTC displayed?",
                     "Inspect the relevant DTC. NOTE: it is not necessary to inspect DTC C1234.", "Go to step 2.")}
        own = ("B1500", None)
        self.assertEqual(P.answered(steps, ["B1500"], own=own), {1: "No"})
        self.assertEqual(P.answered(steps, ["B1500", "C1234"], own=own), {1: "No"})     # the listed one is excused
        self.assertEqual(P.answered(steps, ["B1500", "U0100"], own=own), {1: "Yes"})
        # reached through another code's 'refer to' page: that code is not 'another' either
        self.assertEqual(P.answered(steps, ["P0455", "B1500"], own=("B1500", "P0455")), {1: "No"})

    def test_any_other_dtc_without_a_list(self):
        steps = {1: ("CHECK DTC.", "Is any other DTC displayed?", "Go to step 5.", "Go to step 2.")}
        self.assertEqual(P.answered(steps, ["P0128"], own=("P0128", None)), {1: "No"})
        self.assertEqual(P.answered(steps, ["P0128", "P0500"], own=("P0128", None)), {1: "Yes"})

    def test_or_between_codes_means_any(self):
        steps = {3: ("CHECK DTC.", f"{TOOL} indicate DTC P0107, P0108 or P0109?", "Go to step 4.", "Go to step 9."),
                 4: ("CHECK DTC.", f"{TOOL} indicate DTC P0031 and P0037 at the same time?", "Go to step 5.",
                     "Go to step 6.")}
        ans = P.answered(steps, ["P0108"])
        self.assertEqual(ans[3], "Yes")            # one of the 'or' list is enough
        self.assertEqual(ans[4], "No")             # 'and': the tool's own 'or' in its name doesn't make it 'any'
        self.assertEqual(P.answered(steps, ["P0031", "P0037"])[4], "Yes")

    def test_variant_charts_are_not_merged(self):
        a1 = "### X: DTC C0300 SENSOR\n" + "\n".join(row(n, f"CHECK A{n}.", "Is it OK?", f"Go to step {n + 1}.",
                                                          "Repair.") for n in (1, 2, 3))
        a2 = "### X: DTC C0300 SENSOR\n(continued, part 2)\n" + row(4, "CHECK A4.", "Is it OK?", "Done.", "Repair.")
        b1 = "### Y: DTC C0300 SENSOR (OTHER MODULE)\n" + "\n".join(
            row(n, f"CHECK B{n}.", "Is it OK?", f"Go to step {n + 1}.", "Repair.") for n in (1, 2, 3))
        groups = P.charts([a1, a2, b1])
        self.assertEqual(len(groups), 2)
        self.assertEqual(groups[0], [a1, a2])
        _, steps = P.parse(groups[0])
        self.assertEqual([s[0] for _, s in sorted(steps.items())], ["CHECK A1.", "CHECK A2.", "CHECK A3.", "CHECK A4."])

    def test_pin_table_rows_are_not_steps(self):
        body = row(1, "CHECK HARNESS.", "Is it OK?", "Go to step 2.", "Repair.") + "\n| 11 | 12 | 13 | 14 | 15 |"
        self.assertEqual(sorted(P.parse([body])[1]), [1])

    def test_render_notes_other_charts(self):
        proc = {"code": "C0300", "title": "DTC C0300", "head": [], "via": None, "borrowed": "", "other_charts": 1,
                "steps": {1: ("CHECK A.", "Is it OK?", "Done.", "Repair.")}}
        self.assertIn("1 more chart", P.render(proc, ["C0300"]))


if __name__ == "__main__":
    unittest.main()
