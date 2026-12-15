"""fit_prompt: a prompt too long for the deck's context loses whole manual blocks from the end of its data section
(then the middle of the case), never the question, the conversation or the instructions."""
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "app"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from ui.context import fit_prompt  # noqa: E402
    from ui import prompts  # noqa: E402
except Exception:
    fit_prompt = None


@unittest.skipIf(fit_prompt is None, "app ui not importable (PyQt6 missing?)")
class FitPrompt(unittest.TestCase):
    def build(self, n_blocks=6, case_len=60):
        case = "Vehicle: 2010 Toyota Camry\nDTCs: P0128\n" + "Symptoms: slow warm-up. " * case_len
        ctx = "\n\n".join(f"[MANUAL BLOCK {i}] " + "text " * 300 for i in range(n_blocks))
        return prompts.chat_prompt(case, ctx, "where did that number come from?",
                                   hist_lines=["Mechanic: what is it\nYou: probably the thermostat"])

    def test_short_prompt_unchanged(self):
        p = self.build(1, 2)
        self.assertEqual(fit_prompt(p, len(p) + 10), p)

    def test_long_prompt_keeps_question_and_history(self):
        p = self.build()
        room = 7000
        f = fit_prompt(p, room)
        self.assertLessEqual(len(f), room)
        self.assertIn("where did that number come from?", f)
        self.assertIn("CONVERSATION SO FAR", f)
        self.assertIn("[MANUAL BLOCK 0]", f)
        self.assertNotIn("[MANUAL BLOCK 5]", f)
        self.assertIn("left out", f)

    def test_case_cut_when_data_is_not_enough(self):
        p = self.build(1, 400)
        f = fit_prompt(p, 6000)
        self.assertLessEqual(len(f), 6000)
        self.assertIn("where did that number come from?", f)


if __name__ == "__main__":
    unittest.main()
