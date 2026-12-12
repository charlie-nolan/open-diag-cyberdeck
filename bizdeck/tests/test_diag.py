"""The shopdeck features brought into the office app: Diagnose page (chart walk, notes, repairs, work order),
estimate approval with the 10% rule, the outbox, and Home's Final Diagnosis reaching a job's findings.
Run from the project root: PYTHONPATH=. python bizdeck/tests/test_diag.py (chart tests need kb/subaru.db)."""
import json
import os
import sqlite3
import sys
import tempfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
TMP = tempfile.mkdtemp(prefix="bizdeck_diag_test_")
os.environ["BIZDECK_DATA"] = os.path.join(TMP, "business")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from bizdeck import charm, db as dbm, docs, mail, records  # noqa: E402

SUBARU = charm.make_db("Subaru")
_n = [0]


def make_db():
    _n[0] += 1
    db = dbm.DB(os.path.join(TMP, "business", f"b{_n[0]}.db"))
    db.set_setting("hourly_rate", "100")
    db.set_setting("tax_rate", "10")
    return db


def job_for(db, year, make, model, engine=""):
    cid = db.add_client("Test Client", email="client@example.com")
    vid = db.insert("vehicle", client_id=cid, year=year, make=make, model=model, engine=engine)
    return db.add_job(f"{year} {model} check", client_id=cid, vehicle_id=vid, complaint="light on")


def test_vehicle_match():
    if not SUBARU:
        return print("skip test_vehicle_match (no kb/subaru.db)")
    from bizdeck.diag.desk import JobDiag
    d = JobDiag(SUBARU, 900)
    assert [v.label for v in d.vehicles("outback", "2005")]
    assert len(d.vehicles("Legacy", "2005")) >= 2
    assert d.vehicles("Impreza", "2002")
    assert d.vehicles("Forester", "1890") == [] and d.vehicles("", "2002") == []


def test_walks_on_several_cars():
    """Load each code's chart on a spread of cars; walk every walkable one by answering until it ends, and
    check the trail says how each answer was decided."""
    if not SUBARU:
        return print("skip test_walks_on_several_cars")
    from bizdeck.diag.desk import JobDiag
    cases = [("Outback", 2005, ["P0420", "P0171", "P0128"]), ("Impreza", 2002, ["P0335", "P0500"]),
             ("Forester", 1999, ["P0301", "P0505"]), ("Legacy", 2005, ["P0441"])]
    walked = 0
    for i, (model, year, codes) in enumerate(cases):
        d = JobDiag(SUBARU, 1000 + i)
        vehs = d.vehicles(model, year)
        assert vehs, (model, year)
        d.set_car(vehs[0])
        d.set_codes(codes)
        for ch, _codes in d.chart_groups():
            if not ch or not ch.ok:
                continue
            w = d.walk(ch)
            for _ in range(60):
                if w.result or not w.step():
                    break
                w.answer("No")
            assert all(a.how in ("scan", "measured", "mechanic") for a in w.trail)
            d.save_walk(ch, w)
            walked += 1
            again = d.walk(ch)
            assert [a.step for a in again.trail] == [a.step for a in w.trail]
    assert walked >= 3, walked


def test_repair_work_order_and_job_lines():
    if not SUBARU:
        return print("skip test_repair_work_order_and_job_lines")
    from bizdeck.diag.desk import JobDiag
    db = make_db()
    jid = job_for(db, "2005", "Subaru", "Outback")
    db.set_lines(jid, [{"kind": "labor", "description": "Diagnosis", "qty": 1, "unit_price": 100}])
    d = JobDiag(SUBARU, jid)
    d.set_car(d.vehicles("Outback", 2005)[0])
    d.case.interview["complaint"] = "light on"
    d.add_note("reused water pump gasket", "reused")
    hits = d.reuse_check("water pump gasket")
    assert hits and all(sec.source for sec, _ in hits)
    rep = d.add_repair(d.repair_from_text("Front exhaust pipe", "your call"))
    from bizdeck.diag import repair as R
    rep.procedures.append(R.procedure_candidates(d.kb, d.veh, "front exhaust pipe", limit=3)[0].id)
    lines = d.office_lines(rep)
    assert all(ln["kind"] == "part" and ln["unit_price"] == 0 and "p." in ln["description"] for ln in lines)
    out = d.work_order(os.path.join(TMP, "wo"), billing={"lines": db.lines(jid), "subtotal": 100, "tax": 0,
                                                         "total": 100, "tax_label": "Tax"})
    html = open(out).read()
    assert "Diagnosis" in html and "Repair instructions" in html and "light on" in html
    assert "Front exhaust pipe" in html


def test_approval_ten_percent():
    db = make_db()
    jid = job_for(db, "2010", "Honda", "Civic")
    db.set_lines(jid, [{"kind": "labor", "description": "Brakes", "qty": 2, "unit_price": 100}])
    db.approve_job(jid, "Pat", "text")
    j = db.get("job", jid)
    assert j["status"] == "approved" and j["approved_total"] == 220
    assert db.over_estimate(jid) == 0
    db.set_lines(jid, [{"kind": "labor", "description": "Brakes", "qty": 2.2, "unit_price": 100}])
    assert db.over_estimate(jid) == 0
    db.set_lines(jid, [{"kind": "labor", "description": "Brakes", "qty": 3, "unit_price": 100}])
    assert db.over_estimate(jid) == 88.0
    db.add_change(jid, "rotors too", 110, "phone")
    assert db.over_estimate(jid) == 0
    inv = db.make_invoice(jid, "quote")
    full = db.invoice_full(inv)
    txt = docs.approval_text(db, full)
    assert "Approved by Pat (text)" in txt and "rotors too" in txt
    xml = docs.built_in_invoice_xml(db, full)
    assert "Customer authorization" in xml and "10%" in xml and "signature" in xml


def test_outbox_send_waiting():
    db = make_db()
    out = os.path.join(TMP, "outbox_t")
    mail.save_eml(db, "client@example.com", "Estimate EST-1", "hello", out_dir=out)
    mail.save_eml(db, "client@example.com", "Invoice INV-1", "hello", out_dir=out)
    got = []
    sent, failed = mail.send_waiting(db, out_dir=out, deliver=lambda *a: got.append(a[-1]["Subject"]))
    assert sent == 2 and not failed and mail.waiting(out) == [] and len(got) == 2

    def boom(*a):
        raise OSError("no network")
    mail.save_eml(db, "client@example.com", "Receipt", "x", out_dir=out)
    sent, failed = mail.send_waiting(db, out_dir=out, deliver=boom)
    assert sent == 0 and failed and len(mail.waiting(out)) == 1


def test_home_final_diagnosis_reaches_findings():
    """The deck app saves Final Diagnosis as case['final_verdict']; the office's Pull from deck records reads it."""
    p = os.path.join(TMP, "rec.db")
    con = sqlite3.connect(p)
    con.executescript("""CREATE TABLE car (k TEXT PRIMARY KEY, v TEXT);
    CREATE TABLE visit (visit_ref TEXT PRIMARY KEY, started TEXT, updated TEXT, vehicle TEXT, miles TEXT, case_json TEXT);
    CREATE TABLE reading (id INTEGER PRIMARY KEY, t REAL, kind TEXT, visit_ref TEXT, drive_id TEXT, source TEXT,
        codes TEXT, live TEXT, miles TEXT);
    CREATE TABLE reading_value (reading_id INTEGER, key TEXT, value REAL, unit TEXT, status TEXT, low REAL, high REAL,
        citation TEXT);
    CREATE TABLE chat (id INTEGER PRIMARY KEY, t REAL, visit_ref TEXT, sender TEXT, message TEXT);""")
    con.execute("INSERT INTO visit VALUES ('7','2026-11-20 10:00','2026-11-20 10:30','2004 Chevrolet Tahoe','',?)",
                (json.dumps({"final_verdict": "<think>x</think>=== ISSUE 1: EVAP purge valve stuck open",
                             "dtcs": "P0455 P0442"}),))
    con.commit()
    con.close()
    txt = records.findings_text(p)
    assert txt.startswith("=== ISSUE 1: EVAP purge") and "<think>" not in txt and "P0455" in txt


def test_diagnose_page_gui():
    from PyQt6.QtWidgets import QApplication
    from bizdeck import gui
    app = QApplication.instance() or QApplication([])
    db = make_db()
    jid = job_for(db, "2005", "Subaru", "Outback") if SUBARU else job_for(db, "2004", "Nomake", "Thing")
    win = gui.MainWindow(db)
    win.show()
    win.diagnose_job(jid)
    app.processEvents()
    page = win.pages["Diagnose"]
    assert page.job.currentData() == jid
    if not SUBARU:
        assert "No knowledge DB" in page.car.text()
        return win.close()
    assert page.d and page.d.veh
    page.codes_in.setText("P0420 P0171")
    page.type_codes()
    assert page.chart_list.count() >= 3
    page.open_chart(page.chart_list.item(0))
    for _ in range(40):
        if not (page.w and page.w.step()):
            break
        page.answer("No")
    assert page.walk_view.toPlainText()
    page.note_text.setText("reused water pump gasket")
    page.add_note()
    assert "reused water pump gasket" in page.note_list.item(page.note_list.count() - 1).text()
    page.q.setText("front exhaust pipe")
    page.search()
    assert page.hits.count() > 0
    page.show_hit(0)
    assert page.hit_view.toPlainText()
    for i in range(page.tabs.count()):
        page.tabs.setCurrentIndex(i)
        app.processEvents()
    win.close()


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
    print("all passed")
