"""Viewer checks on real make DBs (skipped when a DB isn't on this machine). Read-only: nothing is written.
Run from ~/open-diag-cyberdeck:  venv/bin/python -m unittest discover -s manualdeck/tests -t ."""
import os
import unittest

from manualdeck import render
from manualdeck.pictures import is_picture
from manualdeck.store import KB_DIR, Store

CARS = [("Subaru", "Impreza", 2006, "P0420"), ("Chevrolet", "Tahoe", 2003, "P0300"),
        ("Toyota", "Camry", 2004, "P0171"), ("Honda", "Civic", 2001, "P0401"), ("Ford", "F-150", 2005, "P0455")]


def have(make):
    return os.path.isfile(os.path.join(KB_DIR, make.lower() + ".db"))


class ViewerData(unittest.TestCase):
    def test_cars(self):
        ran = 0
        for make, model, year, code in CARS:
            if not have(make):
                continue
            with self.subTest(make=make):
                s = Store(make)
                m = s.match_model(model)
                if not m or year not in s.years(m):
                    continue
                s.set_car(m, year)
                toc = s.toc()
                self.assertTrue(toc, "a picked car has contents")
                sec = s.section(toc[len(toc) // 2][0])
                self.assertTrue(sec["body"] is not None and sec["path"])
                html = render.section_html(sec, s.figures(sec), {})
                self.assertIn(render.esc(sec["path"]), html)
                self.assertTrue(s.search_manual("removal installation"), "keyword search finds pages")
                desc, rows = s.dtc(code)
                render.dtc_html(code, desc, rows, s.cards_search(code), 0)
                for k in s.knowledge_search("", k=3):
                    self.assertTrue(render.knowledge_html(s.knowledge(k[0])))
                for c in s.cards_search(code, all_models=True)[:2]:
                    self.assertTrue(render.card_html(s.card(*c[:5])))
                nxt = s.neighbour(sec["id"], 1)
                self.assertTrue(nxt is None or nxt != sec["id"])
                s.close()
                ran += 1
        if not ran:
            self.skipTest("no make DBs here")

    def test_owner_threads(self):
        if not have("Subaru"):
            self.skipTest("no subaru.db")
        s = Store("Subaru")
        if not s.has_comm:
            self.skipTest("no owner threads merged")
        s.set_car("Outback", 2005)
        rows = s.community_search("P0420 front pipe")
        self.assertTrue(rows)
        self.assertTrue(render.thread_html(s.thread(rows[0][0])))

    def test_vin_and_unknown_model(self):
        if not have("Chevrolet"):
            self.skipTest("no chevrolet.db")
        s = Store("Chevrolet")
        self.assertEqual(s.match_model("TAHOE"), "Tahoe")
        self.assertEqual(s.match_model("Nope 9000"), "")
        s.set_car(None, None)
        self.assertEqual(s.toc(), [], "a whole make is searched, not listed")


class Render(unittest.TestCase):
    def test_body(self):
        body = "### A: REMOVAL\n1) Remove [fig] the bolt.\n| Part | N·m |\n|---|---|\n| Bolt | 25 |\nSee P0301."
        h, n = render.body_html(body, lambda i: f"<FIG{i}>")
        self.assertEqual(n, 1)
        self.assertIn("<FIG0>", h)
        self.assertIn("<td>Bolt</td>", h)
        self.assertIn('href="dtc:P0301"', h)

    def test_desc_and_pictures(self):
        self.assertEqual(render.clean_desc(", Misfire Detected"), "Misfire Detected")
        self.assertFalse(is_picture(b"<!doctype html>"))
        self.assertTrue(is_picture(b"\x89PNG\r\n\x1a\n"))


if __name__ == "__main__":
    unittest.main()
