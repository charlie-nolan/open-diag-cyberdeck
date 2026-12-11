"""part_match on synthetic CHARM-style catalogs for several makes (rows made up for the test, same path layout as
kb/<make>.db), plus the same kind of checks on the real make DBs when they are on this machine.

    cd /path/to/parts_sourcing && python3 -m unittest tests.test_part_match -v
"""
import os
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from parts_sourcing import interchange, part_match  # noqa: E402

KB_SCHEMA = """
CREATE TABLE vehicle (id INTEGER PRIMARY KEY, model TEXT NOT NULL, chassis TEXT, year INTEGER NOT NULL, engine TEXT,
  transmission TEXT, market TEXT NOT NULL DEFAULT 'USDM');
CREATE TABLE section (id INTEGER PRIMARY KEY, doc_id INTEGER, path TEXT, body TEXT);
CREATE TABLE section_vehicle (vehicle_id INTEGER, section_id INTEGER, PRIMARY KEY (vehicle_id, section_id));
CREATE TABLE labor (id INTEGER PRIMARY KEY, section_id INTEGER NOT NULL, operation TEXT NOT NULL, hours REAL,
  part_number TEXT, price TEXT, raw TEXT NOT NULL);
"""
E = "Engine, Cooling and Exhaust > Engine"
C = "Engine, Cooling and Exhaust > Cooling System"
P = "Powertrain Management > Computers and Control Systems"
F = "Powertrain Management > Fuel Delivery and Air Induction"
S = "Steering and Suspension > Suspension"
X = "Engine, Cooling and Exhaust > Exhaust System"

CATALOGS = {
    "subaru": (("Outback", 2003, "F4-2.5L SOHC"), [
        (f"{E} > Exhaust Manifold Gasket > Part > Manifold Gasket", "TEST-S001"),
        (f"{E} > Intake Manifold Gasket > Part > Manifold Gasket", "TEST-S002"),
        (f"{E} > Valve Cover Gasket > Right", "TEST-S003"),
        (f"{E} > Valve Cover Gasket > Left", "TEST-S004"),
        (f"{C} > Water Pump > Part > Water Pump", "TEST-S005"),
        (f"{C} > Thermostat > Part > Thermostat", "TEST-S006"),
        (f"{P} > Oxygen Sensor > Front", "TEST-S007"),
        (f"{P} > Oxygen Sensor > Rear", "TEST-S008"),
        (f"{P} > Knock Sensor > Part > Knock Sensor", "TEST-S009"),
        (f"{P} > Air Flow Meter > Sensor > Mass Air Flow Sensor", "TEST-S010"),
    ]),
    "chevrolet": (("Silverado 1500", 2004, "V8-5.3L VIN T"), [
        (f"{E} > Exhaust Manifold Gasket > Part > Exhaust Manifold Gaskets", "TEST-C001"),
        (f"{E} > Oil Pan Gasket > Part > Oil Pan Gasket", "TEST-C002"),
        (f"{F} > Fuel Pump > Part > Fuel Pump", "TEST-C003"),
        (f"{F} > Fuel Pump Relay > Part > Fuel Pump Relay", "TEST-C004"),
        (f"{C} > Radiator Hose > Part > Upper Hose", "TEST-C005"),
        (f"{C} > Radiator Hose > Part > Lower Hose", "TEST-C006"),
        (f"2 Ton 4WD V8-6.0L VIN U > {P} > Crankshaft Position Sensor > Part > Crankshaft Position Sensor", "TEST-C007"),
    ]),
    "toyota": (("Camry", 2005, "L4-2.4L (2AZ-FE)"), [
        (f"{E} > Intake Manifold Gasket > Part > Left", "TEST-T001"),
        (f"{E} > Intake Manifold Gasket > Part > Right", "TEST-T002"),
        (f"{C} > Water Pump > Part > Water Pump", "TEST-T003"),
        (f"{E} > Timing Chain Tensioner > Part > Timing Chain Tensioner", "TEST-T004"),
        (f"{X} > Exhaust Gasket > Part > Front Pipe Gasket", "TEST-T005"),
    ]),
    "honda": (("Civic", 2004, "L4-1.7L"), [
        (f"{E} > Valve Cover Gasket > Part > Valve Cover Gasket", "TEST-H001"),
        (f"{S} > Control Arm Bushing > 3 Door > Front", "TEST-H002"),
        (f"{S} > Control Arm Bushing > 2 Door, 4 Door > Front", "TEST-H003"),
        (f"{C} > Radiator > Radiator Components > Part > Gasket, Drain (Denso)", "TEST-H004"),
        (f"{C} > Engine - Coolant Temperature Sensor > Part > Sensor Assembly Water Temperature", "TEST-H005"),
    ]),
    "ford": (("F 150", 2004, "V8-5.4L"), [
        (f"{E} > Exhaust Manifold Gasket > Part > Exhaust Manifold Gasket", "TEST-F001"),
        ("Brakes and Traction Control > Disc Brake System > Brake Pad > Part > Front Pads", "TEST-F002"),
        ("Brakes and Traction Control > Disc Brake System > Brake Pad > Part > Rear Pads", "TEST-F003"),
        (f"{C} > Coolant Temperature Sensor > Switch (For Computer) > Part > Coolant Temp Sensor", "TEST-F004"),
    ]),
}
OTHER_CAR = ("Other", 1990, "L4-1.0L")


def make_kb(path, car, rows):
    con = sqlite3.connect(path)
    con.executescript(KB_SCHEMA)
    vid = con.execute("INSERT INTO vehicle(model,year,engine) VALUES (?,?,?)", car).lastrowid
    other = con.execute("INSERT INTO vehicle(model,year,engine) VALUES (?,?,?)", OTHER_CAR).lastrowid
    con.execute("INSERT INTO section VALUES (1,1,'p','x')")
    con.execute("INSERT INTO section VALUES (2,1,'q','x')")
    con.execute("INSERT INTO section_vehicle VALUES (?,1)", (vid,))
    con.execute("INSERT INTO section_vehicle VALUES (?,2)", (other,))
    for op, pn in rows:
        con.execute("INSERT INTO labor(section_id,operation,part_number,price,raw) VALUES (1,?,?,?,?)",
                    (op, pn, "10.00", f"x | OEM | {pn} | 10.00"))
        con.execute("INSERT INTO labor(section_id,operation,hours,raw) VALUES (1,?,?,?)",
                    (op.rsplit(" > ", 1)[0] + " > Replace > Both", 1.0, "x"))
    for op, pn in ((f"{E} > Exhaust Manifold Gasket > Part > Manifold Gasket", "TEST-O901"),
                   (f"{E} > Intake Manifold Gasket > Part > Manifold Gasket", "TEST-O902")):
        con.execute("INSERT INTO labor(section_id,operation,part_number,price,raw) VALUES (2,?,?,?,?)",
                    (op, pn, "1.00", "x"))
    con.commit()
    con.close()


class Synthetic(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.db = {}
        for make, (car, rows) in CATALOGS.items():
            cls.db[make] = os.path.join(cls.tmp.name, f"{make}.db")
            make_kb(cls.db[make], car, rows)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def top(self, make, query, engine=None):
        model, year, _ = CATALOGS[make][0]
        rows = part_match.match(self.db[make], query, model, year, engine)
        return rows[0]["part_number"] if rows else None

    def test_normalize(self):
        self.assertEqual(part_match.normalize("Exhaust Manifold Gaskets"), ["exhaust", "manifold", "gasket"])
        self.assertEqual(part_match.normalize("Bushings & Assemblies"), ["bushing", "and", "assembly"])
        self.assertEqual(part_match.normalize("Gas, Glass, Switches, Chassis"), ["gas", "glass", "switch", "chassis"])

    def test_plurals(self):
        self.assertEqual(self.top("subaru", "exhaust manifold gaskets"), "TEST-S001")
        self.assertEqual(self.top("chevrolet", "fuel pumps"), "TEST-C003")
        self.assertEqual(self.top("toyota", "water pumps"), "TEST-T003")
        self.assertEqual(self.top("honda", "valve cover gaskets"), "TEST-H001")

    def test_word_order(self):
        self.assertEqual(self.top("subaru", "gasket, exhaust manifold"), "TEST-S001")
        self.assertEqual(self.top("chevrolet", "gasket for the exhaust manifold"), "TEST-C001")
        self.assertEqual(self.top("toyota", "tensioner, timing chain"), "TEST-T004")

    def test_extra_words_and_qualifiers(self):
        self.assertEqual(self.top("subaru", "leaking exhaust manifold gaskets (x2)"), "TEST-S001")
        self.assertEqual(self.top("subaru", "rear oxygen sensor"), "TEST-S008")
        self.assertEqual(self.top("subaru", "front oxygen sensor"), "TEST-S007")
        self.assertEqual(self.top("chevrolet", "upper radiator hose"), "TEST-C005")
        self.assertEqual(self.top("chevrolet", "lower radiator hoses"), "TEST-C006")
        self.assertEqual(self.top("ford", "rear brake pads"), "TEST-F003")
        self.assertEqual(self.top("toyota", "new left intake manifold gasket"), "TEST-T001")

    def test_catalog_words_only(self):
        self.assertEqual(self.top("subaru", "MAF sensor"), "TEST-S010")
        self.assertIn(self.top("subaru", "upstream o2 sensor"), ("TEST-S007", "TEST-S008"))
        self.assertEqual(self.top("subaru", "front o2 sensor"), "TEST-S007")
        self.assertEqual(self.top("chevrolet", "crank shaft position sensor"), "TEST-C007")
        self.assertEqual(self.top("ford", "coolant temp sensor"), "TEST-F004")
        self.assertEqual(self.top("honda", "radiator drain gasket"), "TEST-H004")

    def test_shorter_subset_fallback(self):
        rows = part_match.match(self.db["toyota"], "front exhaust pipe gaskets", "Camry", 2005)
        self.assertEqual(rows[0]["part_number"], "TEST-T005")
        self.assertTrue(rows[0]["full"])
        rows = part_match.match(self.db["toyota"], "exhaust manifold gasket", "Camry", 2005)
        self.assertEqual([r["part_number"] for r in rows], ["TEST-T005"])
        self.assertFalse(rows[0]["full"])

    def test_other_part_never_stands_in(self):
        self.assertIsNone(self.top("chevrolet", "intake manifold gasket"))
        self.assertIsNone(self.top("toyota", "exhaust manifold bolts"))
        self.assertIsNone(self.top("honda", "spark plugs"))
        rows = part_match.match(self.db["subaru"], "exhaust manifold gasket", "Outback", 2003)
        self.assertEqual([r["part_number"] for r in rows], ["TEST-S001"])

    def test_car_scope(self):
        self.assertEqual(self.top("subaru", "exhaust manifold gasket"), "TEST-S001")
        rows = part_match.match(self.db["subaru"], "exhaust manifold gasket", *OTHER_CAR[:2])
        self.assertEqual([r["part_number"] for r in rows], ["TEST-O901"])
        rows = part_match.match(self.db["subaru"], "exhaust manifold gasket")
        self.assertEqual({r["part_number"] for r in rows}, {"TEST-S001", "TEST-O901"})
        self.assertEqual(part_match.match(self.db["ford"], "rear brake pads", "F-150", 2004)[0]["part_number"],
                         "TEST-F003")

    def test_names_and_picks(self):
        got = part_match.names(self.db["subaru"], "valve cover gaskets", "Outback", 2003)
        self.assertEqual(got[0]["name"], "Valve Cover Gasket")
        self.assertEqual(got[0]["count"], 2)
        got = part_match.names(self.db["honda"], "coolant temp sensor", "Civic", 2004)
        self.assertEqual(len(got), 1)
        self.assertTrue(got[0]["name"].startswith("Engine - Coolant Temperature Sensor"))
        self.assertTrue(got[0]["loose"])
        self.assertEqual(part_match.best_name(self.db["honda"], ["coolant temp sensor"], "Civic", 2004)[0], "")
        self.assertEqual(part_match.names(self.db["chevrolet"], "glow plug relay", "Silverado 1500", 2004), [])

    def test_best_name_from_repair_lines(self):
        def best(make, line):
            model, year, _ = CATALOGS[make][0]
            return part_match.best_name(self.db[make], part_match.part_phrases(line), model, year)[0]
        self.assertEqual(best("subaru", "Re-torque exhaust manifold nuts to spec and replace gaskets"),
                         "Exhaust Manifold Gasket")
        self.assertEqual(best("subaru", "Replace water pump and thermostat; refill coolant"), "Water Pump")
        self.assertEqual(best("chevrolet", "Exhaust manifold gasket replacement, both sides"), "Exhaust Manifold Gasket")
        self.assertEqual(best("toyota", "Replace the timing chain tensioner (see bulletin)"), "Timing Chain Tensioner")
        self.assertEqual(best("honda", "Worn lower control arm bushings"), "Control Arm Bushing")
        self.assertEqual(best("ford", "Install new rear brake pads and bleed the brakes"), "Brake Pad")

    def test_every_plan_part(self):
        plan = [{"PARTS": "exhaust manifold gaskets (x2), front oxygen sensor, upper radiator hose\n\nNOTE: not a part",
                 "REPAIR": "Replace both exhaust manifold gaskets and the water pump; retorque the nuts"},
                {"PARTS": "none", "REPAIR": "Install a new fuel pump and inspect the wiring"}]
        want = {
            "subaru": {"exhaust manifold gaskets": "TEST-S001", "front oxygen sensor": "TEST-S007",
                       "upper radiator hose": None, "water pump": "TEST-S005", "fuel pump": None},
            "chevrolet": {"exhaust manifold gaskets": "TEST-C001", "front oxygen sensor": None,
                          "upper radiator hose": "TEST-C005", "water pump": None, "fuel pump": "TEST-C003"},
            "toyota": {"exhaust manifold gaskets": "TEST-T005", "front oxygen sensor": None,
                       "upper radiator hose": None, "water pump": "TEST-T003", "fuel pump": None},
            "ford": {"exhaust manifold gaskets": "TEST-F001", "front oxygen sensor": None,
                     "upper radiator hose": None, "water pump": None, "fuel pump": None},
        }
        for make, expect in want.items():
            model, year, _ = CATALOGS[make][0]
            with self.subTest(make=make):
                rows = part_match.plan_parts(self.db[make], plan, model, year)
                self.assertEqual({r["wording"]: r["part_number"] for r in rows}, expect)
                for r in rows:
                    self.assertEqual(r["name"] is None, r["part_number"] is None)

    def test_plan_parts_one_row_per_number(self):
        plan = [{"PARTS": "coolant temperature sensor; engine coolant temperature sensor", "REPAIR": ""},
                {"PARTS": "valve cover gaskets", "REPAIR": "replace the valve cover gasket"}]
        rows = part_match.plan_parts(self.db["honda"], plan, "Civic", 2004)
        self.assertEqual([r["part_number"] for r in rows], ["TEST-H005", "TEST-H001"])
        self.assertEqual(rows[0]["wording"], "coolant temperature sensor; engine coolant temperature sensor")

    def test_plan_part_that_fits_several_names(self):
        rows = part_match.plan_parts(self.db["subaru"], [{"PARTS": "", "REPAIR": "Replace the gaskets and the water pump"}],
                                     "Outback", 2003)
        self.assertEqual([(r["wording"], r["part_number"], r["several"]) for r in rows],
                         [("gaskets", None, True), ("water pump", "TEST-S005", False)])
        self.assertIn("Exhaust Manifold Gasket", rows[0]["picks"])

    def test_plan_items(self):
        items = part_match.plan_items([{"PARTS": "- Spark plugs\n- ignition coil (x4)\nN/A",
                                        "REPAIR": "Re-torque the intake bolts and replace gaskets"}])
        self.assertEqual([i["wording"] for i in items], ["Spark plugs", "ignition coil", "gaskets"])
        self.assertIn("gaskets, intake bolts", items[2]["phrases"])

    def test_parts_for_job_uses_matcher(self):
        rows = interchange.parts_for_job(self.db["chevrolet"], "exhaust manifold gaskets", "Silverado 1500", 2004)
        self.assertEqual([r[0] for r in rows], ["TEST-C001"])
        self.assertIn("Exhaust Manifold Gasket", rows[0][1])


KB_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "kb")
REAL = [
    ("subaru", "Outback", 2002, "front o2 sensor", "Oxygen Sensor"),
    ("subaru", "Impreza", 2002, "timing belts", "Timing Belt"),
    ("chevrolet", "Silverado", 2004, "fuel pumps", "Fuel Pump"),
    ("chevrolet", "Silverado", 2004, "upper radiator hoses", "Radiator Hose"),
    ("toyota", "Camry", 2005, "intake manifold gaskets", "Intake Manifold Gasket"),
    ("honda", "Civic", 2004, "valve cover gaskets", "Valve Cover Gasket"),
    ("ford", "F-150", 2004, "gasket, exhaust manifold", "Exhaust Manifold Gasket"),
    ("ford", "F-150", 2004, "rear brake pads", "Brake Pad"),
]


@unittest.skipUnless(all(os.path.exists(os.path.join(KB_DIR, f"{m}.db")) for m in {r[0] for r in REAL}),
                     "make DBs not on this machine")
class RealDBs(unittest.TestCase):
    def test_real_catalogs(self):
        for make, model, year, query, want in REAL:
            with self.subTest(make=make, query=query):
                rows = part_match.match(os.path.join(KB_DIR, f"{make}.db"), query, model, year)
                self.assertTrue(rows, f"{make} {model} {year}: nothing for {query!r}")
                self.assertTrue(rows[0]["full"])
                self.assertTrue(rows[0]["name"].startswith(want), rows[0]["name"])


if __name__ == "__main__":
    unittest.main()
