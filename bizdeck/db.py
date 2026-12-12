"""SQLite store for the business: one file, business/business.db. Every table is plain and readable with any
SQLite tool. Money is stored as REAL dollars; times as 'YYYY-MM-DD HH:MM' local strings (sortable, readable)."""
import json
import os
import sqlite3
import time
from datetime import datetime, date

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.environ.get("BIZDECK_DATA") or os.path.join(ROOT, "business")
RECORDS_DIR = os.path.join(ROOT, "records")

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS client (id INTEGER PRIMARY KEY, name TEXT NOT NULL, phone TEXT DEFAULT '',
    email TEXT DEFAULT '', address TEXT DEFAULT '', notes TEXT DEFAULT '', created TEXT, archived INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS vehicle (id INTEGER PRIMARY KEY, client_id INTEGER NOT NULL REFERENCES client(id),
    year TEXT DEFAULT '', make TEXT DEFAULT '', model TEXT DEFAULT '', engine TEXT DEFAULT '', vin TEXT DEFAULT '',
    plate TEXT DEFAULT '', miles TEXT DEFAULT '', notes TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS job (id INTEGER PRIMARY KEY, client_id INTEGER REFERENCES client(id),
    vehicle_id INTEGER REFERENCES vehicle(id), title TEXT NOT NULL, status TEXT DEFAULT 'quote',
    created TEXT, scheduled TEXT DEFAULT '', location TEXT DEFAULT '', complaint TEXT DEFAULT '',
    findings TEXT DEFAULT '', notes TEXT DEFAULT '', miles_in TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS job_line (id INTEGER PRIMARY KEY, job_id INTEGER NOT NULL REFERENCES job(id),
    kind TEXT DEFAULT 'labor', description TEXT DEFAULT '', qty REAL DEFAULT 1, unit_price REAL DEFAULT 0,
    taxable INTEGER DEFAULT 1, sort INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS time_entry (id INTEGER PRIMARY KEY, job_id INTEGER REFERENCES job(id),
    start TEXT NOT NULL, end TEXT, note TEXT DEFAULT '', billed INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS invoice (id INTEGER PRIMARY KEY, number TEXT UNIQUE NOT NULL, kind TEXT DEFAULT 'invoice',
    job_id INTEGER REFERENCES job(id), client_id INTEGER REFERENCES client(id), issued TEXT, due TEXT DEFAULT '',
    lines_json TEXT DEFAULT '[]', subtotal REAL DEFAULT 0, tax_rate REAL DEFAULT 0, tax REAL DEFAULT 0,
    total REAL DEFAULT 0, status TEXT DEFAULT 'draft', notes TEXT DEFAULT '', doc_path TEXT DEFAULT '',
    pdf_path TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS payment (id INTEGER PRIMARY KEY, invoice_id INTEGER NOT NULL REFERENCES invoice(id),
    paid TEXT, amount REAL DEFAULT 0, method TEXT DEFAULT '', note TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS expense (id INTEGER PRIMARY KEY, spent TEXT, category TEXT DEFAULT '',
    description TEXT DEFAULT '', amount REAL DEFAULT 0, miles REAL DEFAULT 0, job_id INTEGER REFERENCES job(id),
    receipt_path TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS document (id INTEGER PRIMARY KEY, client_id INTEGER REFERENCES client(id),
    vehicle_id INTEGER REFERENCES vehicle(id), job_id INTEGER REFERENCES job(id), kind TEXT DEFAULT 'file',
    title TEXT DEFAULT '', path TEXT NOT NULL, created TEXT);
CREATE TABLE IF NOT EXISTS inspection (id INTEGER PRIMARY KEY, job_id INTEGER REFERENCES job(id),
    vehicle_id INTEGER REFERENCES vehicle(id), client_id INTEGER REFERENCES client(id), template TEXT,
    started TEXT, finished TEXT DEFAULT '', miles TEXT DEFAULT '', results_json TEXT DEFAULT '{}',
    notes TEXT DEFAULT '', doc_path TEXT DEFAULT '', pdf_path TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS car_prep (id INTEGER PRIMARY KEY, vehicle_id INTEGER REFERENCES vehicle(id),
    job_id INTEGER REFERENCES job(id), slug TEXT, make TEXT, model TEXT, year TEXT, fresh INTEGER DEFAULT 0,
    started TEXT, state TEXT DEFAULT 'started', detail TEXT DEFAULT '', updated TEXT);
CREATE TABLE IF NOT EXISTS quote_seen (uid TEXT PRIMARY KEY, job_id INTEGER, seen TEXT);
CREATE TABLE IF NOT EXISTS job_change (id INTEGER PRIMARY KEY, job_id INTEGER NOT NULL REFERENCES job(id),
    at TEXT, text TEXT DEFAULT '', amount REAL DEFAULT 0, how TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS email_log (id INTEGER PRIMARY KEY, sent TEXT, to_addr TEXT, subject TEXT,
    body TEXT DEFAULT '', attachments TEXT DEFAULT '', status TEXT DEFAULT '', client_id INTEGER);
"""

APPROVAL_COLS = [("approved_by", "TEXT DEFAULT ''"), ("approved_how", "TEXT DEFAULT ''"),
                 ("approved_at", "TEXT DEFAULT ''"), ("approved_total", "REAL DEFAULT 0"),
                 ("return_parts", "INTEGER DEFAULT 0")]
APPROVAL_METHODS = ["signed estimate", "text", "email", "phone", "in person"]
ESTIMATE_TERMS = ("This is a written estimate of the parts and labor for the work above. I won't charge more than "
                  "10% over this total without your OK first, and any change you approve is written down here with "
                  "the time and how you approved it. Your replaced parts are yours to keep if you ask before the "
                  "work starts.")
JOB_STATUSES = ["quote", "approved", "scheduled", "in_progress", "done", "invoiced", "paid", "cancelled"]
LINE_KINDS = ["labor", "part", "fee", "discount"]
EXPENSE_CATEGORIES = ["parts", "tools", "fuel", "mileage", "supplies", "insurance", "phone", "advertising",
                      "software", "fees", "other"]
DEFAULT_SETTINGS = {
    "business_name": "", "owner": "", "phone": "", "email": "", "address": "", "website": "",
    "license": "", "hourly_rate": "90", "tax_rate": "0", "tax_label": "Sales tax",
    "invoice_prefix": "INV", "quote_prefix": "EST", "due_days": "14", "round_minutes": "15",
    "mileage_rate": "0", "payment_terms": "Payment due within 14 days. Cash, check, Venmo or Zelle accepted.",
    "invoice_footer": "Thank you for your business.", "logo_path": "",
    "estimate_terms": ESTIMATE_TERMS, "warranty": "",
    "smtp_host": "", "smtp_port": "587", "smtp_user": "", "smtp_security": "starttls", "from_name": "",
    "email_signature": "", "records_dir": RECORDS_DIR,
    "pc_ssh": "", "pc_root": "~/open-diag-cyberdeck", "car_build_device": "cuda",
    "car_lease_minutes": "180", "car_extract_model": "qwen3.5:9b", "car_extract_hours": "2", "car_extract_rate": "600",
}


def now():
    return time.strftime("%Y-%m-%d %H:%M")


def today():
    return date.today().isoformat()


def parse_dt(s):
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(s.strip(), fmt)
        except (ValueError, AttributeError):
            pass
    return None


def money(x):
    try:
        return f"${float(x):,.2f}"
    except (TypeError, ValueError):
        return "$0.00"


class DB:
    def __init__(self, path=None):
        self.path = path or os.path.join(DATA_DIR, "business.db")
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        self.con = sqlite3.connect(self.path, timeout=10, check_same_thread=False)
        self.con.row_factory = sqlite3.Row
        self.con.executescript(SCHEMA)
        self.con.execute("PRAGMA foreign_keys=ON")
        cols = {r[1] for r in self.con.execute("PRAGMA table_info(vehicle)")}
        if "record_file" not in cols:
            self.con.execute("ALTER TABLE vehicle ADD COLUMN record_file TEXT DEFAULT ''")
        jcols = {r[1] for r in self.con.execute("PRAGMA table_info(job)")}
        for col, typ in APPROVAL_COLS:
            if col not in jcols:
                self.con.execute(f"ALTER TABLE job ADD COLUMN {col} {typ}")
        self.con.commit()

    def q(self, sql, args=()):
        return [dict(r) for r in self.con.execute(sql, args).fetchall()]

    def one(self, sql, args=()):
        r = self.con.execute(sql, args).fetchone()
        return dict(r) if r else None

    def insert(self, table, **fields):
        cols = ", ".join(fields)
        marks = ", ".join("?" for _ in fields)
        cur = self.con.execute(f"INSERT INTO {table} ({cols}) VALUES ({marks})", tuple(fields.values()))
        self.con.commit()
        return cur.lastrowid

    def update(self, table, rid, **fields):
        sets = ", ".join(f"{k}=?" for k in fields)
        self.con.execute(f"UPDATE {table} SET {sets} WHERE id=?", (*fields.values(), rid))
        self.con.commit()

    def delete(self, table, rid):
        self.con.execute(f"DELETE FROM {table} WHERE id=?", (rid,))
        self.con.commit()

    def get(self, table, rid):
        return self.one(f"SELECT * FROM {table} WHERE id=?", (rid,))

    def setting(self, k, default=None):
        r = self.one("SELECT v FROM settings WHERE k=?", (k,))
        if r is None:
            return DEFAULT_SETTINGS.get(k, default) if default is None else default
        return r["v"]

    def settings(self):
        out = dict(DEFAULT_SETTINGS)
        out.update({r["k"]: r["v"] for r in self.q("SELECT k, v FROM settings")})
        return out

    def set_setting(self, k, v):
        self.con.execute("INSERT OR REPLACE INTO settings VALUES (?, ?)", (k, str(v)))
        self.con.commit()

    def fnum(self, k, default=0.0):
        try:
            return float(self.setting(k))
        except (TypeError, ValueError):
            return default

    def clients(self, search="", archived=False):
        sql = "SELECT * FROM client WHERE archived=?"
        args = [1 if archived else 0]
        if search:
            sql += " AND (name LIKE ? OR phone LIKE ? OR email LIKE ? OR address LIKE ?)"
            args += [f"%{search}%"] * 4
        return self.q(sql + " ORDER BY name COLLATE NOCASE", args)

    def add_client(self, name, **f):
        return self.insert("client", name=name.strip(), created=now(), **f)

    def vehicles(self, client_id=None):
        if client_id is None:
            return self.q("SELECT v.*, c.name AS client FROM vehicle v JOIN client c ON c.id=v.client_id "
                          "ORDER BY c.name, v.year")
        return self.q("SELECT * FROM vehicle WHERE client_id=? ORDER BY year, make", (client_id,))

    def vehicle_label(self, v):
        if not v:
            return ""
        s = " ".join(x for x in (v.get("year"), v.get("make"), v.get("model")) if x)
        if v.get("plate"):
            s += f" [{v['plate']}]"
        return s or (v.get("vin") or f"vehicle {v.get('id')}")

    def vehicle_with_client(self, vid):
        v = self.get("vehicle", vid)
        if v:
            c = self.get("client", v["client_id"])
            v["client_name"] = c["name"] if c else ""
        return v

    def find_vehicle_by_vin(self, vin):
        return self.one("SELECT * FROM vehicle WHERE vin=? COLLATE NOCASE", (vin,))

    def jobs(self, statuses=None, client_id=None, search=""):
        sql = ("SELECT j.*, c.name AS client, v.year, v.make, v.model, v.plate FROM job j "
               "LEFT JOIN client c ON c.id=j.client_id LEFT JOIN vehicle v ON v.id=j.vehicle_id WHERE 1=1")
        args = []
        if statuses:
            sql += f" AND j.status IN ({','.join('?' * len(statuses))})"
            args += list(statuses)
        if client_id:
            sql += " AND j.client_id=?"
            args.append(client_id)
        if search:
            sql += " AND (j.title LIKE ? OR c.name LIKE ? OR j.complaint LIKE ? OR v.model LIKE ?)"
            args += [f"%{search}%"] * 4
        return self.q(sql + " ORDER BY CASE WHEN j.scheduled='' THEN 1 ELSE 0 END, j.scheduled DESC, j.id DESC",
                      args)

    def add_job(self, title, client_id=None, vehicle_id=None, **f):
        return self.insert("job", title=title.strip() or "Job", client_id=client_id, vehicle_id=vehicle_id,
                           created=now(), **f)

    def lines(self, job_id):
        return self.q("SELECT * FROM job_line WHERE job_id=? ORDER BY sort, id", (job_id,))

    def set_lines(self, job_id, lines):
        """Replace a job's lines. lines = [{kind, description, qty, unit_price, taxable}]"""
        self.con.execute("DELETE FROM job_line WHERE job_id=?", (job_id,))
        for i, ln in enumerate(lines):
            self.con.execute("INSERT INTO job_line (job_id, kind, description, qty, unit_price, taxable, sort) "
                             "VALUES (?,?,?,?,?,?,?)",
                             (job_id, ln.get("kind", "labor"), ln.get("description", ""), float(ln.get("qty", 1) or 0),
                              float(ln.get("unit_price", 0) or 0), 1 if ln.get("taxable", 1) else 0, i))
        self.con.commit()

    def running_entry(self):
        return self.one("SELECT t.*, j.title FROM time_entry t LEFT JOIN job j ON j.id=t.job_id "
                        "WHERE t.end IS NULL ORDER BY t.start DESC LIMIT 1")

    def clock_in(self, job_id, note=""):
        if self.running_entry():
            self.clock_out()
        rid = self.insert("time_entry", job_id=job_id, start=now(), note=note)
        if job_id:
            job = self.get("job", job_id)
            if job and job["status"] in ("quote", "approved", "scheduled"):
                self.update("job", job_id, status="in_progress")
        return rid

    def clock_out(self, note=None):
        r = self.running_entry()
        if not r:
            return None
        fields = {"end": now()}
        if note is not None:
            fields["note"] = note
        self.update("time_entry", r["id"], **fields)
        return r["id"]

    def entries(self, job_id=None, unbilled_only=False, since=None):
        sql = "SELECT t.*, j.title FROM time_entry t LEFT JOIN job j ON j.id=t.job_id WHERE 1=1"
        args = []
        if job_id:
            sql += " AND t.job_id=?"
            args.append(job_id)
        if unbilled_only:
            sql += " AND t.billed=0 AND t.end IS NOT NULL"
        if since:
            sql += " AND t.start >= ?"
            args.append(since)
        return self.q(sql + " ORDER BY t.start DESC", args)

    @staticmethod
    def entry_hours(e):
        a, b = parse_dt(e.get("start") or ""), parse_dt(e.get("end") or "") if e.get("end") else datetime.now()
        if not a or not b:
            return 0.0
        return max(0.0, (b - a).total_seconds() / 3600)

    def rounded_hours(self, hours):
        step = self.fnum("round_minutes", 15) / 60
        if step <= 0:
            return round(hours, 2)
        import math
        return round(math.ceil(hours / step - 1e-9) * step, 2)

    def next_number(self, kind="invoice"):
        prefix = self.setting("quote_prefix" if kind == "quote" else "invoice_prefix")
        year = date.today().year
        last = self.one("SELECT number FROM invoice WHERE number LIKE ? ORDER BY number DESC LIMIT 1",
                        (f"{prefix}-{year}-%",))
        n = int(last["number"].rsplit("-", 1)[1]) + 1 if last else 1
        return f"{prefix}-{year}-{n:04d}"

    @staticmethod
    def totals(lines, tax_rate):
        sub = 0.0
        taxable = 0.0
        for ln in lines:
            amt = float(ln.get("qty", 1) or 0) * float(ln.get("unit_price", 0) or 0)
            if ln.get("kind") == "discount":
                amt = -abs(amt)
            sub += amt
            if ln.get("taxable", 1):
                taxable += amt
        tax = round(max(taxable, 0) * float(tax_rate or 0) / 100 + 1e-9, 2)
        return round(sub, 2), tax, round(sub + tax, 2)

    def make_invoice(self, job_id, kind="invoice", notes=""):
        """Build an invoice (or quote) from a job's lines. Returns the invoice id."""
        job = self.get("job", job_id)
        lines = self.lines(job_id)
        tax_rate = self.fnum("tax_rate")
        sub, tax, total = self.totals(lines, tax_rate)
        from datetime import timedelta
        due = (date.today() + timedelta(days=int(self.fnum("due_days", 14)))).isoformat() if kind == "invoice" else ""
        inv_id = self.insert("invoice", number=self.next_number(kind), kind=kind, job_id=job_id,
                             client_id=job["client_id"], issued=today(), due=due,
                             lines_json=json.dumps([{k: ln[k] for k in ("kind", "description", "qty", "unit_price",
                                                                        "taxable")} for ln in lines]),
                             subtotal=sub, tax_rate=tax_rate, tax=tax, total=total, notes=notes)
        if kind == "invoice":
            self.update("job", job_id, status="invoiced")
            self.con.execute("UPDATE time_entry SET billed=1 WHERE job_id=?", (job_id,))
            self.con.commit()
        return inv_id

    def invoices(self, status=None, client_id=None, kind=None):
        sql = ("SELECT i.*, c.name AS client, j.title AS job_title, "
               "(SELECT coalesce(sum(amount),0) FROM payment p WHERE p.invoice_id=i.id) AS paid "
               "FROM invoice i LEFT JOIN client c ON c.id=i.client_id LEFT JOIN job j ON j.id=i.job_id WHERE 1=1")
        args = []
        if status:
            sql += " AND i.status=?"
            args.append(status)
        if client_id:
            sql += " AND i.client_id=?"
            args.append(client_id)
        if kind:
            sql += " AND i.kind=?"
            args.append(kind)
        return self.q(sql + " ORDER BY i.issued DESC, i.id DESC", args)

    def invoice_full(self, inv_id):
        inv = self.one("SELECT i.*, c.name AS client, c.phone AS client_phone, c.email AS client_email, "
                       "c.address AS client_address, j.title AS job_title, j.complaint, j.findings, j.vehicle_id, "
                       "j.miles_in FROM invoice i LEFT JOIN client c ON c.id=i.client_id "
                       "LEFT JOIN job j ON j.id=i.job_id WHERE i.id=?", (inv_id,))
        if not inv:
            return None
        inv["lines"] = json.loads(inv.get("lines_json") or "[]")
        inv["vehicle"] = self.get("vehicle", inv["vehicle_id"]) if inv.get("vehicle_id") else None
        inv["payments"] = self.q("SELECT * FROM payment WHERE invoice_id=? ORDER BY paid", (inv_id,))
        inv["paid"] = round(sum(p["amount"] for p in inv["payments"]), 2)
        inv["balance"] = round(inv["total"] - inv["paid"], 2)
        return inv

    def add_payment(self, invoice_id, amount, method="", note="", paid=None):
        pid = self.insert("payment", invoice_id=invoice_id, paid=paid or today(), amount=float(amount),
                          method=method, note=note)
        inv = self.invoice_full(invoice_id)
        if inv["balance"] <= 0.005:
            self.update("invoice", invoice_id, status="paid")
            if inv.get("job_id"):
                self.update("job", inv["job_id"], status="paid")
        return pid

    def approve_job(self, job_id, by, how, return_parts=False, cap=None):
        """Record how the customer OK'd the estimate. cap: the approved total (default: the job's total now)."""
        if cap is None:
            cap = self.totals(self.lines(job_id), self.fnum("tax_rate"))[2]
        self.update("job", job_id, approved_by=by, approved_how=how, approved_at=now(), approved_total=float(cap),
                    return_parts=1 if return_parts else 0)
        job = self.get("job", job_id)
        if job.get("status") == "quote":
            self.update("job", job_id, status="approved")

    def add_change(self, job_id, text, amount, how):
        return self.insert("job_change", job_id=job_id, at=now(), text=text, amount=float(amount), how=how)

    def changes(self, job_id):
        return self.q("SELECT * FROM job_change WHERE job_id=? ORDER BY at, id", (job_id,))

    def over_estimate(self, job_id, lines=None):
        """How far the job's total is past 110% of what the customer approved (plus approved changes); 0 if not."""
        job = self.get("job", job_id)
        cap = (job or {}).get("approved_total") or 0
        if not cap:
            return 0.0
        allowed = cap + sum(c["amount"] for c in self.changes(job_id))
        total = self.totals(lines if lines is not None else self.lines(job_id), self.fnum("tax_rate"))[2]
        over = total - allowed * 1.10
        return round(over, 2) if over > 0.005 else 0.0

    def inspections(self, open_only=False):
        sql = ("SELECT i.*, c.name AS client, j.title AS job_title, v.year, v.make, v.model, v.plate FROM inspection i "
               "LEFT JOIN client c ON c.id=i.client_id LEFT JOIN job j ON j.id=i.job_id LEFT JOIN vehicle v ON v.id=i.vehicle_id")
        if open_only:
            sql += " WHERE i.finished=''"
        return self.q(sql + " ORDER BY i.id DESC")

    def start_inspection(self, template, job_id=None, vehicle_id=None, client_id=None, miles=""):
        if job_id and not (vehicle_id and client_id):
            j = self.get("job", job_id)
            vehicle_id, client_id = vehicle_id or j.get("vehicle_id"), client_id or j.get("client_id")
        return self.insert("inspection", template=template, job_id=job_id, vehicle_id=vehicle_id, client_id=client_id,
                           started=now(), miles=miles)

    def save_inspection(self, iid, results, finished=False, notes=None):
        f = {"results_json": json.dumps(results)}
        if finished:
            f["finished"] = now()
        if notes is not None:
            f["notes"] = notes
        self.update("inspection", iid, **f)

    def client_dir(self, client_id):
        c = self.get("client", client_id)
        import re
        slug = re.sub(r"[^a-z0-9]+", "_", (c["name"] if c else "unknown").lower()).strip("_")[:40]
        d = os.path.join(DATA_DIR, "clients", f"{slug}_{client_id}")
        os.makedirs(d, exist_ok=True)
        return d

    def add_document(self, path, kind="file", title="", client_id=None, vehicle_id=None, job_id=None):
        return self.insert("document", path=path, kind=kind, title=title or os.path.basename(path),
                           client_id=client_id, vehicle_id=vehicle_id, job_id=job_id, created=now())

    def documents(self, client_id=None, job_id=None):
        sql = "SELECT d.*, c.name AS client FROM document d LEFT JOIN client c ON c.id=d.client_id WHERE 1=1"
        args = []
        if client_id:
            sql += " AND d.client_id=?"
            args.append(client_id)
        if job_id:
            sql += " AND d.job_id=?"
            args.append(job_id)
        return self.q(sql + " ORDER BY d.created DESC", args)

    def summary(self):
        month = date.today().strftime("%Y-%m")
        week_start = (date.today() - __import__("datetime").timedelta(days=date.today().weekday())).isoformat()
        rev_month = self.one("SELECT coalesce(sum(p.amount),0) AS v FROM payment p WHERE p.paid LIKE ?",
                             (month + "%",))["v"]
        outstanding = self.one("SELECT coalesce(sum(i.total - (SELECT coalesce(sum(amount),0) FROM payment p "
                               "WHERE p.invoice_id=i.id)),0) AS v FROM invoice i WHERE i.kind='invoice' "
                               "AND i.status IN ('draft','sent')")["v"]
        exp_month = self.one("SELECT coalesce(sum(amount),0) AS v FROM expense WHERE spent LIKE ?",
                             (month + "%",))["v"]
        hours_week = sum(self.entry_hours(e) for e in self.entries(since=week_start))
        open_jobs = self.one("SELECT count(*) AS v FROM job WHERE status IN "
                             "('quote','approved','scheduled','in_progress','done')")["v"]
        return {"revenue_month": rev_month, "outstanding": outstanding, "expenses_month": exp_month,
                "hours_week": hours_week, "open_jobs": open_jobs}

    def monthly(self, months=12):
        rows = {}
        for r in self.q("SELECT substr(paid,1,7) AS m, sum(amount) AS v FROM payment GROUP BY m"):
            rows.setdefault(r["m"], {})["income"] = r["v"]
        for r in self.q("SELECT substr(spent,1,7) AS m, sum(amount) AS v, sum(miles) AS mi FROM expense GROUP BY m"):
            rows.setdefault(r["m"], {}).update(expenses=r["v"], miles=r["mi"])
        for r in self.q("SELECT substr(start,1,7) AS m, start, end FROM time_entry WHERE end IS NOT NULL"):
            rows.setdefault(r["m"], {})
            rows[r["m"]]["hours"] = rows[r["m"]].get("hours", 0) + self.entry_hours(r)
        out = []
        for m in sorted(rows)[-months:]:
            d = rows[m]
            out.append({"month": m, "income": round(d.get("income", 0), 2), "expenses": round(d.get("expenses", 0), 2),
                        "net": round(d.get("income", 0) - d.get("expenses", 0), 2), "hours": round(d.get("hours", 0), 2),
                        "miles": round(d.get("miles", 0) or 0, 1)})
        return out
