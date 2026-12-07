"""parts_sourcing.row52 (search links a person opens, ids learned from pasted links) and interchange.donors."""
import json
import os
import tempfile
import unittest

from parts_sourcing import row52
from parts_sourcing.interchange import Fit, Interchange, donors


class TestRow52(unittest.TestCase):
    def setUp(self):
        self.path = os.path.join(tempfile.mkdtemp(), "ids.json")
        with open(self.path, "w") as f:
            json.dump({"makes": {"Subaru": 226}, "models": {"Subaru": {"Forester": 4149}}}, f)
        self.t = row52.ids(self.path)

    def test_search_url(self):
        u = row52.search_url("Subaru", "12345", [2002, 2005, 2008], "Forester", table=self.t)
        self.assertIn("Year=2002-2008", u)
        self.assertIn("ModelId=4149", u)
        self.assertIn("MakeId=226", u)
        u = row52.search_url("Subaru", "12345", [2003], "Baja", table=self.t)
        self.assertIn("ModelId=&", u)
        self.assertIn("Year=2003&", u)
        self.assertIsNone(row52.search_url("Honda", "12345", [2004], table=self.t))

    def test_search_url_without_zip(self):
        u = row52.search_url("Subaru", "", [2004], "Forester", table=self.t)
        self.assertIn("ZipCode=&", u)
        self.assertTrue(u.endswith("Distance="))

    def test_learn(self):
        got = row52.learn("https://row52.com/Search/?YMMorVin=YMM&Year=2004&MakeId=12&ModelId=345&V1=J", "Honda",
                          "Civic", path=self.path)
        self.assertEqual(got, {"make": "Honda", "MakeId": 12, "model": "Civic", "ModelId": 345})
        self.assertIn("ModelId=345", row52.search_url("Honda", "1", [2004], "Civic", table=row52.ids(self.path)))
        with self.assertRaises(ValueError):
            row52.learn("https://example.com/?MakeId=1", "X", path=self.path)
        with self.assertRaises(ValueError):
            row52.learn("https://row52.com/Search/?ModelId=1", "X", path=self.path)

    def test_donors(self):
        ic = Interchange("1", "1", fits=[Fit("Forester", 2002, "F4-2.5L SOHC", "1", "exact"),
                                         Fit("Forester", 2003, "F4-2.5L SOHC", "1", "exact"),
                                         Fit("Outback", 2004, "H6-3.0L", "1", "family")])
        d = donors(ic)
        self.assertEqual([x["model"] for x in d], ["Forester", "Outback"])
        self.assertEqual(d[0]["years_text"], "2002-2003")


if __name__ == "__main__":
    unittest.main()


class TestLocalSettings(unittest.TestCase):
    def test_local_file_overrides_shared(self):
        from parts_sourcing.settings import HERE, LOCAL_NAME, raw
        d = tempfile.mkdtemp()
        with open(os.path.join(d, "sourcing.json"), "w") as f:
            json.dump({"home_zip": "", "yard_radius_miles": 100, "alert_mail": {"user": "", "folder": "INBOX"}}, f)
        self.assertEqual(raw(os.path.join(d, "sourcing.json"))["home_zip"], "")
        with open(os.path.join(d, LOCAL_NAME), "w") as f:
            json.dump({"home_zip": "12345", "alert_mail": {"user": "me@example.com"}}, f)
        cfg = raw(os.path.join(d, "sourcing.json"))
        self.assertEqual((cfg["home_zip"], cfg["yard_radius_miles"]), ("12345", 100))
        self.assertEqual(cfg["alert_mail"], {"user": "me@example.com", "folder": "INBOX"})

    def test_shipped_settings_have_no_location(self):
        from parts_sourcing.settings import HERE, LOCAL_NAME, raw
        with open(os.path.join(HERE, "sourcing.json")) as f:
            self.assertEqual(json.load(f)["home_zip"], "")
