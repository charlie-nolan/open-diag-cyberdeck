"""OBDb extended reads (app/obd_all.read_obdb, app/obdb_signals) against a simulated ELM327 on a pty, through the real
python-obd. The make, model, headers, DIDs and values are invented test data, not any real car's definitions.
    python3 -m unittest kb/tests/test_obdb.py
"""
import json
import os
import sqlite3
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(ROOT, "app"))
sys.path.insert(0, HERE)
try:
    import obd  # noqa: E402
except ImportError:
    obd = None
import obd_all  # noqa: E402
import obdb_signals as S  # noqa: E402
from test_obd_all import Fake  # noqa: E402

MAKE, MODEL = "Testmake", "Model X1"
SIGNALS = [
    ("7E0", "7E8", "221A01", "SIG_TEMP", {"len": 8, "add": -40, "max": 215, "min": -40, "unit": "celsius"}, b"\x5A"),
    ("7E0", "7E8", "221A02", "SIG_PRESS", {"len": 16, "div": 10, "max": 6000, "unit": "kilopascal"}, b"\x03\xE8"),
    ("7E0", "7E8", "221A02", "SIG_FLAG", {"bix": 16, "len": 8, "map": {"1": {"description": "On", "value": "ON"}},
                                          "unit": "scalar"}, None),
    ("7B0", "7B8", "211B", "SIG_SPEED", {"len": 8, "max": 50, "unit": "kilometersPerHour"}, b"\xC8"),
    ("7C0", None, "22FF10", "SIG_SILENT", {"len": 8, "max": 255, "unit": "scalar"}, None),
]

def make_db(path, model=MODEL, years=(2010, 2020)):
    db = sqlite3.connect(path)
    db.executescript("""
        CREATE TABLE telem_source_map (id INTEGER PRIMARY KEY, source TEXT NOT NULL, raw_id TEXT NOT NULL, name TEXT,
          address TEXT, nbytes INTEGER, conversion TEXT, raw_unit TEXT, canonical INTEGER NOT NULL DEFAULT 0,
          param TEXT NOT NULL, gate TEXT, origin TEXT NOT NULL, notes TEXT);
        CREATE TABLE telem_capability (id INTEGER PRIMARY KEY, make TEXT NOT NULL, model TEXT, year_min INTEGER,
          year_max INTEGER, engine TEXT, ecu_id TEXT, cable TEXT NOT NULL, protocol TEXT NOT NULL, param TEXT NOT NULL,
          source TEXT NOT NULL, raw_id TEXT NOT NULL, status TEXT NOT NULL, origin TEXT NOT NULL);""")
    for hdr, rax, cmd, sig, fmt, _ in SIGNALS:
        raw = f"Test/{sig}/{hdr}.{cmd}"
        db.execute("INSERT INTO telem_source_map(source,raw_id,name,address,conversion,raw_unit,canonical,param,gate,origin)"
                   " VALUES ('obdb',?,?,?,?,?,1,?,?,'test')", (raw, sig.lower(), S.address(hdr, rax, cmd[:2], cmd[2:]),
                                                               "obdb:" + json.dumps(fmt), S.unit(fmt.get("unit")),
                                                               "obdb." + raw, json.dumps({"tmo": "64"} if hdr == "7B0" else {})))
        db.execute("INSERT INTO telem_capability(make,model,year_min,year_max,cable,protocol,param,source,raw_id,status,"
                   "origin) VALUES (?,?,?,?,'EX','CAN',?,'obdb',?,'defined','test')",
                   (MAKE, model, years[0], years[1], "obdb." + raw, raw))
    db.commit()
    db.close()

class FakeCAN(Fake):
    """The test_obd_all ELM plus header state and service 21/22 answers from SIGNALS."""

    def __init__(self, proto="6"):
        super().__init__(proto, {0x0C: b"\x0B\xB8", 0x05: b"\x7D"})
        self.sh, self.cra = "7DF", None

    def answer(self, c):
        u = c.replace(" ", "").upper()
        if u.startswith("ATSH"):
            self.sh = u[4:]
        if u.startswith("ATCRA"):
            self.cra = u[5:] or None
        if u[:2] in ("21", "22"):
            self.sent.append(c)
            for hdr, rax, cmd, _, _, data in SIGNALS:
                if cmd == u and hdr == self.sh:
                    rid = rax or f"{int(hdr, 16) + 8:03X}"
                    if data is None or (self.cra and self.cra != rid):
                        return "NO DATA"
                    d = bytes((int(cmd[:2], 16) + 0x40,)) + bytes.fromhex(cmd[2:]) + data
                    for h2, r2, c2, _, _, d2 in SIGNALS:
                        if c2 == cmd and h2 == hdr and d2 is not None and d2 is not data:
                            d += d2
                    f = bytes((len(d),)) + d
                    return f"{rid} " + (f + b"\xAA" * (8 - len(f))).hex(" ").upper()
            return "NO DATA"
        return super().answer(c)

class OBDb(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        obd_all.PROTOCOL_FILE = os.path.join(self.tmp.name, "proto")
        obd_all._ANSWERED.clear()
        self.db = os.path.join(self.tmp.name, "testmake.db")
        make_db(self.db)
        self.car = {"make": MAKE, "model": MODEL, "year": 2015}

    def tearDown(self):
        self.tmp.cleanup()

    def run_car(self, proto="6", car=None, **kw):
        if obd is None:
            self.skipTest("python-obd not installed")
        f = FakeCAN(proto)
        conn, why = obd_all.connect(f.port)
        self.assertIsNotNone(conn, why)
        n0 = len(f.sent)
        r = obd_all.read_obdb(conn, car or self.car, self.db, **kw)
        sent = f.sent[n0:]
        conn.close()
        f.stop = True
        return r, sent

    def test_can_reads_decode_and_restore(self):
        r, sent = self.run_car()
        vals = {a: (b, u) for a, b, u in r["values"]}
        self.assertEqual(vals["OBDb sig_temp"], (50.0, "°C"))
        self.assertEqual(vals["OBDb sig_press"], (100.0, "kPa"))
        self.assertNotIn("OBDb sig_speed", vals)
        self.assertNotIn("OBDb sig_silent", vals)
        self.assertEqual(len(r["answered"]), 2)
        self.assertEqual(len(r["silent"]), 3)
        self.assertEqual([x.replace(" ", "") for x in sent[-4:]], ["ATSH7DF", "ATCRA", "ATFCSM0", "ATST32"])
        self.assertIn("ATST64", [x.replace(" ", "") for x in sent])
        for x in sent:
            u = x.replace(" ", "").upper()
            self.assertTrue(obd_all.AT_SETUP.fullmatch(u) or u[:2] in ("21", "22"), u)

    def test_not_can_skipped(self):
        for proto in ("2", "3"):
            r, sent = self.run_car(proto)
            self.assertTrue(r["skipped"])
            self.assertFalse([x for x in sent if x.replace(" ", "")[:2] in ("21", "22") or x.startswith("ATSH")])

    def test_scope(self):
        r, _ = self.run_car(car=dict(self.car, year=2005))
        self.assertTrue(r["skipped"])
        r, _ = self.run_car(car=dict(self.car, model="Other"))
        self.assertTrue(r["skipped"])
        r, _ = self.run_car(car=dict(self.car, model="model-x1 sport"))
        self.assertFalse(r["skipped"])

    def test_drive_asks_only_what_answered(self):
        self.run_car()
        _, sent = self.run_car(only_answered=True)
        reads = {x.replace(" ", "") for x in sent if x.replace(" ", "")[:2] in ("21", "22")}
        self.assertEqual(reads, {"221A01", "221A02"})

    def test_refuses_writes(self):
        class Conn:
            interface = None
        for cmd in ("2E1A0100", "2701", "04", "3101FF00", "1101", "10 03"):
            with self.assertRaises(ValueError):
                obd_all.ask(Conn(), cmd.replace(" ", ""), services=("21", "22"))
        with self.assertRaises(ValueError):
            obd_all.ask(Conn(), "2E1A01", services=("2E",))
        for at in ("ATMA", "ATPP0CSV00", "ATSH7E0;", "ATBRD23", "ATWS"):
            with self.assertRaises(ValueError):
                obd_all._at(Conn(), at)

    def test_decoder(self):
        self.assertEqual(S.decode({"len": 16, "bix": 4, "sign": True}, b"\x0F\xFF\xF0")[0], -1)
        self.assertEqual(S.decode({"len": 8, "nullmin": 0}, b"\x00")[0], None)
        self.assertEqual(S.decode({"len": 8, "weird": 1}, b"\x01")[0], None)
        self.assertEqual(S.frames_payload("7E8101462AABBCCDDEE7E82111223344556677", 3)[:6],
                         bytes.fromhex("62AABBCCDDEE"))

    def test_real_vectors(self):
        """OBDb's own test cases (if kb/obdb/obdb.db is built): the decoder agrees on at least 98 %."""
        p = os.path.join(ROOT, "kb", "obdb", "obdb.db")
        if not os.path.isfile(p):
            self.skipTest("kb/obdb/obdb.db not built")
        row = sqlite3.connect(p).execute("SELECT v FROM obdb_meta WHERE k='vectors'").fetchone()
        if not row:
            self.skipTest("vectors step not run")
        v = json.loads(row[0])
        self.assertGreaterEqual(v["agree"] / max(1, v["agree"] + v["differ"]), 0.98, v)

if __name__ == "__main__":
    unittest.main()
