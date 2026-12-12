"""Headless tests: database flow, ODF output opens in LibreOffice (converts to PDF), template fill, records view,
GUI smoke under QT_QPA_PLATFORM=offscreen. Run: python -m pytest tests -q (or python tests/test_bizdeck.py)."""
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import time
import zipfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
TMP = tempfile.mkdtemp(prefix="bizdeck_test_")
os.environ["BIZDECK_DATA"] = os.path.join(TMP, "business")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from bizdeck import db as dbm, docs, mail, records  # noqa: E402

dbm.DATA_DIR = os.environ["BIZDECK_DATA"]
docs.TEMPLATE_DIR = os.path.join(dbm.DATA_DIR, "templates")
mail.SECRET_PATH = os.path.join(dbm.DATA_DIR, "mail_secret")


_n = [0]


def make_db():
    _n[0] += 1
    db = dbm.DB(os.path.join(TMP, "business", f"business{_n[0]}.db"))
    db.set_setting("business_name", "Example Mobile Mechanic")
    db.set_setting("owner", "Sam Owner")
    db.set_setting("hourly_rate", "95")
    db.set_setting("tax_rate", "10.3")
    db.set_setting("mileage_rate", "0.70")
    return db


def seed(db):
    cid = db.add_client("Dana Example", phone="555-555-0100", email="dana@example.com", address="1 Main St\nSpringfield")
    vid = db.insert("vehicle", client_id=cid, year="2005", make="Subaru", model="Outback", engine="EJ253",
                    vin="4S4BP61C657300001", plate="ABC123", miles="187000")
    jid = db.add_job("P0171 lean code diagnosis", client_id=cid, vehicle_id=vid, complaint="rough idle, CEL",
                     status="approved")
    return cid, vid, jid


def test_job_time_invoice_payment():
    db = make_db()
    cid, vid, jid = seed(db)
    db.clock_in(jid)
    assert db.get("job", jid)["status"] == "in_progress"
    db.con.execute("UPDATE time_entry SET start=? WHERE end IS NULL", (f"{dbm.today()} 09:00",))
    db.con.commit()
    db.con.execute("UPDATE time_entry SET end=? WHERE end IS NULL", (f"{dbm.today()} 10:20",))
    db.con.commit()
    hours = sum(db.entry_hours(e) for e in db.entries(jid, unbilled_only=True))
    assert abs(hours - 1.3333) < 0.01
    assert db.rounded_hours(hours) == 1.5
    db.set_lines(jid, [{"kind": "labor", "description": "Diagnosis + water pump", "qty": 1.5, "unit_price": 95},
                       {"kind": "part", "description": "Water pump kit", "qty": 1, "unit_price": 42.5},
                       {"kind": "discount", "description": "Neighbor discount", "qty": 1, "unit_price": 10, "taxable": 0}])
    sub, tax, total = db.totals(db.lines(jid), 10.3)
    assert sub == 175.0 and abs(tax - 19.06) < 0.001 and total == round(sub + tax, 2)
    q = db.make_invoice(jid, "quote")
    assert db.get("invoice", q)["number"].startswith("EST-")
    inv = db.make_invoice(jid, "invoice")
    full = db.invoice_full(inv)
    assert full["number"].startswith("INV-") and full["total"] == total and full["client"] == "Dana Example"
    assert db.get("job", jid)["status"] == "invoiced"
    assert all(e["billed"] for e in db.entries(jid))
    assert db.next_number("invoice").endswith("-0002")
    db.add_payment(inv, 100, "cash")
    assert db.invoice_full(inv)["balance"] == round(total - 100, 2)
    db.add_payment(inv, total - 100, "Venmo")
    assert db.get("invoice", inv)["status"] == "paid" and db.get("job", jid)["status"] == "paid"
    s = db.summary()
    assert abs(s["revenue_month"] - total) < 0.01 and s["outstanding"] == 0
    db.insert("expense", spent=dbm.today(), category="mileage", description="to Dana", amount=14.0, miles=20)
    m = db.monthly()[-1]
    assert m["expenses"] == 14.0 and m["miles"] == 20 and m["hours"] > 1.3
    return db, inv


def test_documents_and_pdf():
    db, inv = test_job_time_invoice_payment()
    path = docs.write_invoice(db, inv)
    assert path.endswith(".odt") and os.path.exists(path)
    with zipfile.ZipFile(path) as z:
        assert z.read("mimetype") == b"application/vnd.oasis.opendocument.text"
        xml = z.read("content.xml").decode()
    assert "Water pump kit" in xml and "Example Mobile Mechanic" in xml and "Balance due" in xml
    ledger = docs.export_ledger(db)
    with zipfile.ZipFile(ledger) as z:
        assert b"Dana Example" in z.read("content.xml")
    os.makedirs(docs.TEMPLATE_DIR, exist_ok=True)
    tpl_xml = (f'<?xml version="1.0" encoding="UTF-8"?><office:document-content {docs.NS}><office:body><office:text>'
               '<text:p>{{business_name}} {{kind}} {{number}} for {{client_name}}</text:p>'
               '<table:table table:name="T"><table:table-row><table:table-cell><text:p>{{line.description}}</text:p>'
               '</table:table-cell><table:table-cell><text:p>{{line.amount}}</text:p></table:table-cell></table:table-row>'
               '<table:table-row><table:table-cell><text:p>Total {{total}}</text:p></table:table-cell></table:table-row>'
               '</table:table></office:text></office:body></office:document-content>')
    docs._write_odf(os.path.join(docs.TEMPLATE_DIR, "invoice.odt"), "application/vnd.oasis.opendocument.text",
                    tpl_xml, docs.ODT_STYLES)
    path2 = docs.write_invoice(db, inv, out_dir=os.path.join(TMP, "tpl_out"))
    with zipfile.ZipFile(path2) as z:
        xml2 = z.read("content.xml").decode()
    assert xml2.count("<table:table-row>") == 4 and "{{" not in xml2 and "Neighbor discount" in xml2
    if docs.soffice():
        pdf = docs.to_pdf(path)
        assert os.path.getsize(pdf) > 1000
        pdf2 = docs.to_pdf(path2)
        assert os.path.getsize(pdf2) > 500
        pdf3 = docs.to_pdf(ledger)
        assert os.path.getsize(pdf3) > 500
    return db


def test_records_view():
    rec_dir = os.path.join(TMP, "records")
    os.makedirs(rec_dir, exist_ok=True)
    p = os.path.join(rec_dir, "4S4BP61C657300001.db")
    con = sqlite3.connect(p)
    con.executescript("""
    CREATE TABLE car (k TEXT PRIMARY KEY, v TEXT);
    CREATE TABLE visit (visit_ref TEXT PRIMARY KEY, started TEXT, updated TEXT, vehicle TEXT, miles TEXT, case_json TEXT);
    CREATE TABLE reading (id INTEGER PRIMARY KEY, t REAL, kind TEXT, visit_ref TEXT, drive_id TEXT, source TEXT, codes TEXT, live TEXT, miles TEXT);
    CREATE TABLE reading_value (reading_id INTEGER, key TEXT, value REAL, unit TEXT, status TEXT, low REAL, high REAL, citation TEXT);
    CREATE TABLE chat (id INTEGER PRIMARY KEY, t REAL, visit_ref TEXT, sender TEXT, message TEXT);""")
    con.executemany("INSERT INTO car VALUES (?,?)", [("key", "4S4BP61C657300001"), ("year", "2005"), ("make", "Subaru"),
                                                     ("model", "Outback"), ("customer", "Dana")])
    con.execute("INSERT INTO visit VALUES ('v1','2026-11-01 10:00','2026-11-01 11:00','2005 Subaru Outback','187000',?)",
                (json.dumps({"verdict": "Vacuum leak at the intake boot; P0171", "codes": "P0171"}),))
    con.execute("INSERT INTO reading VALUES (1, ?, 'read', 'v1', '', 'ssm', 'P0171', 'ect 92', '187000')", (time.time(),))
    con.execute("INSERT INTO reading_value VALUES (1, 'stft', 18.0, '%', 'high', -10, 10, 'FSM p.12')")
    con.execute("INSERT INTO chat VALUES (1, ?, 'v1', 'Alex', 'checked intake boot')", (time.time(),))
    con.commit()
    con.close()
    db = make_db()
    db.set_setting("records_dir", rec_dir)
    veh = {"vin": "4S4BP61C657300001", "year": "2005", "make": "Subaru", "model": "Outback"}
    assert records.file_for(veh, db) == p
    s = records.summary(p)
    assert s["visits"][0]["verdict"].startswith("Vacuum leak") and s["readings"] == 1
    txt = records.findings_text(p)
    assert "P0171" in txt and "stft 18 % (high)" in txt
    assert len(records.all_files(db)) == 1
    p2 = os.path.join(rec_dir, "A2WC522B.db")
    shutil.copy(p, p2)
    c2 = sqlite3.connect(p2)
    c2.execute("UPDATE car SET v='A2WC522B' WHERE k='key'")
    c2.execute("INSERT INTO car VALUES ('year','2003'),('model','Tahoe'),('make','Chevrolet') "
               "ON CONFLICT(k) DO UPDATE SET v=excluded.v")
    c2.commit(); c2.close()
    tahoe = {"vin": "", "year": "2003", "make": "Chevrolet", "model": "Tahoe", "client_name": "Dana"}
    assert records.file_for(tahoe, db) == p2
    assert records.file_for({"vin": "", "year": "2003", "make": "Chevrolet", "model": "Silverado"}, db) is None
    assert records.file_for({"record_file": "A2WC522B.db"}, db) == p2
    assert records.file_for({"vin": "4S4BP61C657300001", "year": "", "make": "", "model": ""}, db) == p
    assert "record_file" in db.get("vehicle", db.insert("vehicle", client_id=db.add_client("X"), year="2003"))


def test_mail_build_and_eml():
    db = make_db()
    db.set_setting("smtp_user", "me@example.com")
    db.set_setting("from_name", "Alex")
    pdf = os.path.join(TMP, "x.pdf")
    with open(pdf, "wb") as f:
        f.write(b"%PDF-1.4 test")
    msg = mail.build(db, "dana@example.com", "Invoice", "hi", [pdf])
    assert msg["To"] == "dana@example.com" and any(p.get_filename() == "x.pdf" for p in msg.iter_attachments())
    p = mail.save_eml(db, "dana@example.com", "Invoice INV-1", "hi", [pdf])
    assert os.path.exists(p) and not mail.configured(db)
    db.set_setting("smtp_host", "mail.example.com"); db.set_setting("smtp_port", "465"); db.set_setting("smtp_security", "starttls")
    tried = []

    def fake_deliver(host, port, security, user, pw, msg):
        tried.append((port, security))
        if security != "ssl":
            import smtplib
            raise smtplib.SMTPServerDisconnected("Connection unexpectedly closed")
    old = mail._deliver
    mail._deliver = fake_deliver
    try:
        assert mail.send(db, "dana@example.com", "t", "b") is True
        assert tried == [(465, "starttls"), (465, "ssl")]
        assert db.setting("smtp_security") == "ssl" and db.setting("smtp_port") == "465"
        assert db.q("SELECT status FROM email_log")[-1]["status"] == "sent"
    finally:
        mail._deliver = old
    mail.set_password("secret")
    assert oct(os.stat(mail.SECRET_PATH).st_mode)[-3:] == "600"
    os.remove(mail.SECRET_PATH)


def test_charm_lines():
    from bizdeck import charm
    lines = ["[CHARM labor] Engine, Cooling > Water Pump > Replace: 1.8 h, part 21111AA000, $45.10",
             "[CHARM labor] Engine > Water Pump > Gasket > Replace: 2.3 h",
             "[CHARM part] Engine > Water Pump > Gasket: part 21114AA000, $12.50",
             "garbage line"]
    rows = [charm.parse(x) for x in lines]
    assert rows[3] is None and rows[0]["hours"] == 1.8 and rows[0]["part_number"] == "21111AA000" and rows[0]["price"] == 45.1
    assert rows[1]["part_number"] == "" and rows[2]["kind"] == "part" and rows[2]["price"] == 12.5
    out = charm.to_lines([r for r in rows if r], 95)
    assert out[0] == {"kind": "labor", "description": "Water Pump > Replace (OEM 21111AA000)", "qty": 1.8,
                      "unit_price": 95, "taxable": 1}
    assert out[1]["kind"] == "part" and "21111AA000" in out[1]["description"] and out[1]["unit_price"] == 45.1
    assert out[2]["qty"] == 2.3 and out[3]["description"].endswith("part 21114AA000")
    assert charm.make_db("Nowhere Motors") is None
    from PyQt6.QtWidgets import QApplication
    from bizdeck import pages
    app = QApplication.instance() or QApplication([])

    class R:
        def labor(self, term, limit=8):
            return lines[:3]
    saved = charm.retriever, charm.make_db
    charm.retriever = lambda v: R()
    charm.make_db = lambda m: "/tmp/subaru.db"
    try:
        db = make_db()
        d = pages.CharmDialog(None, db, {"make": "Subaru", "year": "2005", "model": "Outback"}, "water pump")
    finally:
        charm.retriever, charm.make_db = saved
    assert d.table.rowCount() == 3
    d.table.item(0, 0).setCheckState(Qt_checked())
    assert len(d.chosen()) == 1 and d.chosen()[0]["hours"] == 2.3


def Qt_checked():
    from PyQt6.QtCore import Qt
    return Qt.CheckState.Checked


def test_inspection():
    from bizdeck import inspection
    t = inspection.templates()
    assert any("Multi-point" in k for k in t) and any("Quick" in k for k in t)
    mpi = next(v for k, v in t.items() if "Multi-point" in k)
    assert len(mpi["items"]) >= 70 and all("id" in i and "section" in i for i in mpi["items"])
    tread = next(i for i in mpi["items"] if i["name"] == "LF tread depth")
    assert inspection.judge(tread, "7") == "pass" and inspection.judge(tread, "4") == "attention" and inspection.judge(tread, "2") == "fail"
    assert inspection.judge(tread, "") == "" and inspection.judge(mpi["items"][0], "5") == ""
    results = {tread["id"]: {"status": "fail", "value": "2"}, mpi["items"][0]["id"]: {"status": "pass"},
               mpi["items"][1]["id"]: {"status": "attention", "note": "ABS lamp on"}}
    counts, recs = inspection.summary(mpi, results)
    assert counts["pass"] == 1 and counts["fail"] == 1 and counts["attention"] == 1 and counts["unchecked"] == len(mpi["items"]) - 3
    assert recs[0]["status"] == "fail" and "Replace tire" in recs[0]["action"] and recs[1]["note"] == "ABS lamp on"
    lines = inspection.job_lines(recs)
    assert len(lines) == 2 and "2 32nds" in lines[0]["description"] and lines[0]["unit_price"] == 0
    db = make_db()
    cid, vid, jid = seed(db)
    iid = db.start_inspection(mpi["name"], job_id=jid, miles="187000")
    insp = db.get("inspection", iid)
    assert insp["vehicle_id"] == vid and insp["client_id"] == cid
    db.save_inspection(iid, results, finished=True)
    path = docs.write_inspection_report(db, iid, mpi, inspection.report_rows(mpi, results), recs, counts)
    with zipfile.ZipFile(path) as z:
        xml = z.read("content.xml").decode()
    assert "VEHICLE INSPECTION REPORT" in xml and "Replace tire" in xml and "LF tread depth" in xml and "ABS lamp on" in xml
    if docs.soffice():
        assert os.path.getsize(docs.to_pdf(path)) > 1000
    from PyQt6.QtWidgets import QApplication
    from bizdeck import gui
    app = QApplication.instance() or QApplication([])
    win = gui.MainWindow(db)
    win.show()
    win.show_page("Inspection")
    pg = win.pages["Inspection"]
    pg.job.setCurrentIndex(1)
    pg.tpl.setCurrentText(mpi["name"])
    pg.start()
    assert pg.insp_id and len(pg.rows) == len(mpi["items"])
    r0 = pg.rows[0]
    r0._set("fail")
    tr = next(r for r in pg.rows if r.item["name"] == "LF tread depth")
    tr.value.setText("5")
    tr._measured()
    assert tr.result["status"] == "attention"
    assert "2 fail" not in pg.summary.text() and "1 fail" in pg.summary.text() and "1 attention" in pg.summary.text()
    import json
    assert json.loads(db.get("inspection", pg.insp_id)["results_json"])[r0.item["id"]]["status"] == "fail"
    pg.show_how(tr.item)
    pg.worker.wait(5000)
    app.processEvents()
    assert "How to check: LF tread depth" in pg.how_title.text()
    pg.load(pg.insp_id)
    assert pg.rows[0].result["status"] == "fail"
    win.close()


def test_gui_smoke():
    from PyQt6.QtWidgets import QApplication
    from bizdeck import gui, pages
    app = QApplication.instance() or QApplication([])
    db = make_db()
    cid, vid, jid = seed(db)
    db.set_lines(jid, [{"kind": "labor", "description": "Diag", "qty": 1, "unit_price": 95}])
    win = gui.MainWindow(db)
    win.show()
    for name, _ in gui.PAGES:
        win.show_page(name)
        app.processEvents()
    win.resize(853, 1230)
    app.processEvents()
    assert win.nav.width() == 80
    win.pages["Clients"].table.selectRow(0)
    app.processEvents()
    assert win.pages["Clients"].vehicles.rowCount() == 1
    d = pages.JobDialog(win, db, job_id=jid)
    assert d.lines.rowCount() == 1 and "total" in d.total.text()
    d.add_line("part", "gasket", 1, 40)
    d.save()
    assert len(db.lines(jid)) == 2
    win.show_page("Jobs")
    win.pages["Jobs"].table.selectRow(0)
    win.pages["Jobs"].make_invoice("invoice")
    assert db.invoices() and win.pages["Invoices"].current()
    win.pages["Invoices"].show_detail()
    assert "gasket" in win.pages["Invoices"].detail.toPlainText()
    win.show_page("Client files")
    win.pages["Client files"].refresh()
    win.close()


QUOTE_HTML = """<html><body><table>
<tr><td><b>Name</b></td><td>Pat Example</td></tr>
<tr><td>Phone</td><td>(555) 555-0199</td></tr>
<tr><td>Email</td><td>pat@example.com</td></tr>
<tr><td>Year</td><td>2004</td></tr><tr><td>Make</td><td>chevrolet</td></tr><tr><td>Model</td><td>Tahoe</td></tr>
<tr><td>VIN</td><td>1gnek13t14r-000001</td></tr>
<tr><td>Address</td><td>12 Pine St, Springfield</td></tr>
<tr><td>Problem</td><td>Check engine light, P0300 and it shakes at idle.<br>Started last week.</td></tr>
<tr><td>When</td><td>Weekend mornings</td></tr></table><p>Sent via Web3Forms</p></body></html>"""


def test_quote_request_to_job():
    db = make_db()
    text = mail.html_to_text(QUOTE_HTML)
    q = mail.parse_quote_request(text, "Website <noreply@web3forms.com>")
    assert q["name"] == "Pat Example" and q["email"] == "pat@example.com" and q["phone"] == "(555) 555-0199"
    assert q["year"] == "2004" and q["make"] == "Chevrolet" and q["model"] == "Tahoe" and q["vin"] == "1GNEK13T14R000001"
    assert "P0300" in q["problem"] and "Started last week" in q["problem"] and q["when"] == "Weekend mornings"
    assert "Web3Forms" not in q["problem"]
    q2 = mail.parse_quote_request("Name: Sam Example\nVehicle: 2005 Subaru Outback\nPhone: 555-555-0100\n"
                                  "Message: Brakes grinding\nand pulls left", "sam@example.com")
    assert (q2["year"], q2["make"], q2["model"]) == ("2005", "Subaru", "Outback") and "pulls left" in q2["problem"]
    assert q2["email"] == "sam@example.com"
    assert mail.is_quote_request({"subject": "Quote request from the website"}) and not mail.is_quote_request({"subject": "hi"})
    jid = mail.quote_to_job(db, q, source="test")
    job = db.get("job", jid)
    assert job["status"] == "quote" and job["title"].startswith("Check engine light") and job["location"].startswith("12 Pine")
    c = db.get("client", job["client_id"])
    assert c["name"] == "Pat Example" and c["email"] == "pat@example.com"
    v = db.get("vehicle", job["vehicle_id"])
    assert v["make"] == "Chevrolet" and v["vin"] == "1GNEK13T14R000001"
    jid2 = mail.quote_to_job(db, dict(q, email="", name="Pat"), source="test")
    j2 = db.get("job", jid2)
    assert j2["client_id"] == job["client_id"] and j2["vehicle_id"] == job["vehicle_id"]
    assert len(db.clients()) == 1
    mail.mark_quote(db, "u1", jid)
    assert mail.quote_seen(db, "u1")["job_id"] == jid and mail.quote_seen(db, "u2") is None


def test_prepdb():
    from bizdeck import prepdb
    db = make_db()
    cid, vid, jid = seed(db)
    v = db.get("vehicle", vid)
    assert prepdb.slug("Land Rover", "Range Rover Sport", "2008") == "land_rover_range_rover_sport_2008"
    assert prepdb.car_ok(dict(v, year="")) and prepdb.car_ok(dict(v, year="02")) and not prepdb.car_ok(v)
    db.set_setting("pc_ssh", "user@buildpc")
    s = db.settings()
    slug, script = prepdb.pipeline(v, s)
    assert slug == "subaru_outback_2005" and "tools/build_car_db.sh --make Subaru --model Outback --year 2005" in script
    assert "--device cuda --reuse-vectors" in script and "gpu_lease.py hold 180" in script and "community-select" not in script
    _, fresh = prepdb.pipeline(v, s, fresh=True, rebuild=True)
    assert "community-select --work-dir" in fresh and "--model Outback --year 2005" in fresh and "qwen3.5:9b" in fresh
    assert "--community-work" in fresh and ".db.old_" in fresh
    _, cpu = prepdb.pipeline(v, dict(s, car_build_device="cpu"))
    assert "gpu_lease" not in cpu and "--device cpu" in cpu
    calls = []
    answers = {"STARTED": "STARTED", "EXIT": "EXIT:\nDB:\nRUN:12345\nLOG:yes\n---\n2026-11-12 09:00 == one-car DB"}

    def fake(cmd, timeout=30, input_text=None):
        calls.append((cmd, input_text))
        if cmd[0] == "rsync":
            os.makedirs(prepdb.LOCAL_CARS, exist_ok=True)
            open(os.path.join(prepdb.LOCAL_CARS, "subaru_outback_2005.db"), "wb").write(b"x" * 10)
            return 0, ""
        return 0, fake.reply
    fake.reply = "STARTED"
    prepdb.RUN = fake
    prepdb.LOCAL_CARS = os.path.join(TMP, "kb", "cars")
    ok, msg, pid = prepdb.start(db, v, job_id=jid)
    assert ok and "Started" in msg and db.get("car_prep", pid)["state"] == "started"
    cmd, sent = calls[-1]
    assert cmd[0] == "ssh" and cmd[-2] == s["pc_ssh"] and "<<'EOS'" in sent and "setsid nohup" in sent and "build_car_db.sh" in sent
    fake.reply = "ALREADY RUNNING"
    ok2, msg2, _ = prepdb.start(db, v)
    assert not ok2 and "already running" in msg2
    fake.reply = "EXISTS"
    ok3, msg3, pid3 = prepdb.start(db, v)
    assert not ok3 and "Pull to deck" in msg3 and pid3 == pid and len(prepdb.preps(db, vehicle_id=vid)) == 1
    assert "EXISTS" in calls[-1][1] and "EXISTS" not in prepdb.start_script("x", "", s, rebuild=True)
    prep = db.get("car_prep", pid)
    fake.reply = answers["EXIT"]
    state, tail = prepdb.status(db, prep)
    assert state == "running" and "one-car DB" in tail
    fake.reply = "EXIT:0\nDB:123456\nRUN:\nLOG:yes\n---\nfinished"
    assert prepdb.status(db, prep)[0] == "done"
    fake.reply = "EXIT:1\nDB:\nRUN:\nLOG:yes\n---\nboom"
    assert prepdb.status(db, prep)[0].startswith("failed")
    assert prepdb.parse_status("EXIT:\nDB:\nRUN:\nLOG:\n---\n")[0] == "not started"
    ok, msg = prepdb.pull(db, prep)
    assert ok and os.path.islink(os.path.join(prepdb.LOCAL_CARS, "subaru_outback_2005", "subaru.db"))
    assert db.get("car_prep", pid)["state"] == "on the deck"
    from PyQt6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from bizdeck import pages_prep
    d = pages_prep.PrepDialog(None, db, v, job_id=jid)
    assert "on the deck" in d.state.text()
    d.fresh.setChecked(True)
    d.preview()
    assert "community-select" in d.log.toPlainText()
    d.close()


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
    shutil.rmtree(TMP, ignore_errors=True)
    print("all passed")
