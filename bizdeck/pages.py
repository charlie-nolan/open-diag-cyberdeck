"""The pages of the main window. Each page has refresh(); the window calls it when the page is shown."""
import os
import shutil

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QFrame, QGridLayout,
                             QHBoxLayout, QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem,
                             QPlainTextEdit, QSplitter, QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout,
                             QWidget, QDoubleSpinBox, QCheckBox)

from . import charm, db as dbm, docs, mail, records
from .pages_prep import PrepDialog
from .ui import (button, confirm, edit_record, error, fill_table, info, label, money_fmt, row, selected_id, theme)

CLIENT_FIELDS = [("name", "Name", "text", ""), ("phone", "Phone", "text", ""), ("email", "Email", "text", ""),
                 ("address", "Address", "multi", 60), ("notes", "Notes", "multi", 80)]
VEHICLE_FIELDS = [("year", "Year", "text", ""), ("make", "Make", "text", ""), ("model", "Model", "text", ""),
                  ("engine", "Engine", "text", ""), ("vin", "VIN", "text", "17 characters"),
                  ("plate", "Plate", "text", ""), ("miles", "Mileage", "text", ""), ("notes", "Notes", "multi", 60)]
EXPENSE_FIELDS = [("spent", "Date", "date", ""), ("category", "Category", "choice", dbm.EXPENSE_CATEGORIES),
                  ("description", "Description", "text", ""), ("amount", "Amount", "money", ""),
                  ("miles", "Miles (for mileage)", "number", "")]


class Page(QWidget):
    def __init__(self, win):
        super().__init__()
        self.setObjectName("page")
        self.win = win
        self.db = win.db
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(18, 14, 18, 14)
        self.lay.setSpacing(10)

    def refresh(self):
        pass


def card(title, value_widget):
    f = QFrame()
    f.setObjectName("card")
    v = QVBoxLayout(f)
    v.addWidget(label(title, "muted"))
    v.addWidget(value_widget)
    return f


class DashboardPage(Page):
    def __init__(self, win):
        super().__init__(win)
        self.lay.addWidget(label("Today", "h1"))
        self.cards = {}
        grid = QGridLayout()
        for i, (k, t) in enumerate((("hours_week", "Hours this week"), ("open_jobs", "Open jobs"),
                                    ("outstanding", "Owed to you"), ("revenue_month", "Paid this month"),
                                    ("expenses_month", "Spent this month"))):
            w = label("-", "big")
            self.cards[k] = w
            grid.addWidget(card(t, w), i // 3, i % 3)
        self.lay.addLayout(grid)
        self.timer_lbl = label("", "h2")
        self.lay.addWidget(self.timer_lbl)
        self.lay.addWidget(label("Jobs on the board", "h2"))
        self.jobs = QTableWidget()
        self.jobs.doubleClicked.connect(lambda: self.win.open_job(selected_id(self.jobs)))
        self.lay.addWidget(self.jobs, 1)
        self.lay.addWidget(row(button("New job", lambda: self.win.pages["Jobs"].new_job(), primary=True),
                               button("New client", lambda: self.win.pages["Clients"].add_client()),
                               button("Clock in", lambda: self.win.show_page("Time clock")), None))

    def refresh(self):
        s = self.db.summary()
        self.cards["hours_week"].setText(f"{s['hours_week']:.1f} h")
        self.cards["open_jobs"].setText(str(s["open_jobs"]))
        for k in ("outstanding", "revenue_month", "expenses_month"):
            self.cards[k].setText(dbm.money(s[k]))
        r = self.db.running_entry()
        self.timer_lbl.setText(f"Clock running on: {r['title'] or 'no job'} since {r['start']}" if r else
                               "Clock stopped")
        jobs = self.db.jobs(statuses=["approved", "scheduled", "in_progress", "done", "quote"])
        fill_table(self.jobs, jobs, ["Status", "Scheduled", "Client", "Vehicle", "Job"],
                   ["status", "scheduled", "client", "vehicle", "title"],
                   {"vehicle": lambda v, d: self.db.vehicle_label(d)})


class ClientsPage(Page):
    def __init__(self, win):
        super().__init__(win)
        self.lay.addWidget(label("Clients", "h1"))
        self.search = QLineEdit()
        self.search.setPlaceholderText("search name, phone, email, address")
        self.search.textChanged.connect(self.refresh)
        self.lay.addWidget(row(self.search, button("Add client", self.add_client, primary=True),
                               button("Edit", self.edit_client), button("Archive", self.archive_client)))
        split = QSplitter(Qt.Orientation.Horizontal)
        self.table = QTableWidget()
        self.table.itemSelectionChanged.connect(self.show_client)
        split.addWidget(self.table)
        right = QWidget()
        rv = QVBoxLayout(right)
        rv.setContentsMargins(0, 0, 0, 0)
        self.detail = label("", "muted")
        rv.addWidget(self.detail)
        rv.addWidget(label("Vehicles", "h2"))
        self.vehicles = QTableWidget()
        self.vehicles.doubleClicked.connect(self.edit_vehicle)
        rv.addWidget(self.vehicles)
        rv.addWidget(row(button("Add vehicle", self.add_vehicle), button("Edit vehicle", self.edit_vehicle),
                         button("Deck records", self.deck_records), button("Pick record file...", self.pick_record),
                         button("Remove", self.del_vehicle), None))
        rv.addWidget(label("Jobs and invoices", "h2"))
        self.jobs = QTableWidget()
        self.jobs.doubleClicked.connect(lambda: self.win.open_job(selected_id(self.jobs)))
        rv.addWidget(self.jobs)
        rv.addWidget(row(button("New job for client", self.new_job, primary=True),
                         button("Client folder", self.open_folder), button("Email client", self.email), None))
        split.addWidget(right)
        split.setSizes([420, 700])
        self.lay.addWidget(split, 1)

    def refresh(self):
        keep = selected_id(self.table)
        fill_table(self.table, self.db.clients(self.search.text()), ["Name", "Phone", "Email"])
        if keep:
            for r in range(self.table.rowCount()):
                if self.table.item(r, 0).data(Qt.ItemDataRole.UserRole) == keep:
                    self.table.selectRow(r)
        self.show_client()

    def current(self):
        return selected_id(self.table)

    def show_client(self):
        cid = self.current()
        c = self.db.get("client", cid) if cid else None
        if not c:
            self.detail.setText("Select a client, or add one.")
            self.vehicles.setRowCount(0)
            self.jobs.setRowCount(0)
            return
        self.detail.setText(" | ".join(x for x in (c["name"], c["phone"], c["email"], c["address"].replace("\n", ", "),
                                                   c["notes"]) if x))
        fill_table(self.vehicles, self.db.vehicles(cid), ["Year", "Make", "Model", "Plate", "VIN", "Miles"])
        jobs = self.db.jobs(client_id=cid)
        fill_table(self.jobs, jobs, ["Status", "Created", "Job", "Vehicle"], ["status", "created", "title", "vehicle"],
                   {"vehicle": lambda v, d: self.db.vehicle_label(d)})

    def add_client(self):
        v = edit_record(self, "New client", CLIENT_FIELDS)
        if v and v["name"]:
            cid = self.db.add_client(**v)
            self.refresh()
            self.win.refresh_all()
            return cid

    def edit_client(self):
        cid = self.current()
        if not cid:
            return
        v = edit_record(self, "Edit client", CLIENT_FIELDS, self.db.get("client", cid))
        if v and v["name"]:
            self.db.update("client", cid, **v)
            self.refresh()

    def archive_client(self):
        cid = self.current()
        if cid and confirm(self, "Archive this client? Their jobs and invoices stay; they leave the list."):
            self.db.update("client", cid, archived=1)
            self.refresh()

    def add_vehicle(self):
        cid = self.current()
        if not cid:
            return error(self, "Select a client first.")
        v = edit_record(self, "New vehicle", VEHICLE_FIELDS)
        if v:
            v["vin"] = v["vin"].upper()
            self.db.insert("vehicle", client_id=cid, **v)
            self.show_client()

    def edit_vehicle(self):
        vid = selected_id(self.vehicles)
        if not vid:
            return
        v = edit_record(self, "Edit vehicle", VEHICLE_FIELDS, self.db.get("vehicle", vid))
        if v:
            v["vin"] = v["vin"].upper()
            self.db.update("vehicle", vid, **v)
            self.show_client()

    def del_vehicle(self):
        vid = selected_id(self.vehicles)
        if vid and confirm(self, "Remove this vehicle from the client?"):
            try:
                self.db.delete("vehicle", vid)
            except Exception as e:  # noqa: BLE001
                return error(self, f"Can't remove: it has jobs attached. ({e})")
            self.show_client()

    def deck_records(self):
        vid = selected_id(self.vehicles)
        if not vid:
            return error(self, "Select a vehicle.")
        path = records.file_for(self.db.vehicle_with_client(vid), self.db)
        if not path:
            files = records.all_files(self.db)
            return info(self, "No deck record file matched this vehicle (by VIN, or by year + make + model in the "
                              f"file's car table).\nFolder: {records.records_dir(self.db)}\nFiles there: "
                              + (", ".join(os.path.basename(f) for f in files) or "none")
                              + "\n\nClient files > Deck diagnostic records > Link to vehicle picks one by hand.")
        RecordsDialog(self, path, self.db).exec()

    def pick_record(self):
        """Choose the deck's record .db for this vehicle by hand: any file, anywhere."""
        vid = selected_id(self.vehicles)
        if not vid:
            return error(self, "Select a vehicle first.")
        folder = records.records_dir(self.db)
        p, _ = QFileDialog.getOpenFileName(self, "Deck record file for this vehicle",
                                           folder if os.path.isdir(folder) else os.path.expanduser("~"),
                                           "SQLite record files (*.db);;All files (*)")
        if not p:
            return
        s = records.summary(p)
        if s.get("error") or "car" not in s or not s["visits"] and not s["readings"]:
            if not confirm(self, "That file doesn't look like a deck record (no visits or scans in it). Link it anyway?"):
                return
        v = self.db.get("vehicle", vid)
        car = s.get("car", {})
        fields = {"record_file": os.path.basename(p) if os.path.dirname(os.path.abspath(p)) == os.path.abspath(folder) else p}
        if car.get("vin") and not v.get("vin"):
            fields["vin"] = str(car["vin"]).upper()
        for k in ("year", "make", "model", "engine"):
            if car.get(k) and not v.get(k):
                fields[k] = str(car[k])
        self.db.update("vehicle", vid, **fields)
        self.show_client()
        RecordsDialog(self, p, self.db).exec()

    def new_job(self):
        cid = self.current()
        if cid:
            self.win.pages["Jobs"].new_job(client_id=cid)

    def open_folder(self):
        cid = self.current()
        if cid:
            try:
                docs.open_file(self.db.client_dir(cid))
            except RuntimeError as e:
                error(self, str(e))

    def email(self):
        cid = self.current()
        if cid:
            self.win.pages["Email"].compose_to(self.db.get("client", cid))


class RecordsDialog(QDialog):
    def __init__(self, parent, path, db):
        super().__init__(parent)
        self.setWindowTitle("Deck diagnostic records")
        self.resize(900, 650)
        lay = QVBoxLayout(self)
        s = records.summary(path)
        car = s.get("car", {})
        lay.addWidget(label(" ".join(str(car.get(k, "")) for k in ("year", "make", "model", "engine") if car.get(k))
                            + f"   VIN {car.get('vin', car.get('key', ''))}   first seen {car.get('first_seen', '')}"
                            + f"   {len(s['visits'])} visits, {s['readings']} scans", "h2"))
        lay.addWidget(label(path, "muted"))
        tabs = QTabWidget()
        visits = QTableWidget()
        fill_table(visits, s["visits"], ["Started", "Miles", "Verdict"], ["started", "miles", "verdict"])
        visits.setWordWrap(True)
        tabs.addTab(visits, "Visits")
        reads = QTableWidget()
        fill_table(reads, records.readings(path), ["When", "Kind", "Source", "Codes", "Miles", "Out of range"],
                   ["at", "kind", "source", "codes", "miles", "flagged"], {"flagged": lambda v, d: "; ".join(v)})
        tabs.addTab(reads, "Scans")
        chat = QPlainTextEdit()
        chat.setReadOnly(True)
        chat.setPlainText("\n\n".join(f"[{c['at']}] {c['sender']}: {c['message']}" for c in reversed(records.chat(path))))
        tabs.addTab(chat, "Chat")
        lay.addWidget(tabs, 1)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        bb.rejected.connect(self.reject)
        bb.accepted.connect(self.accept)
        lay.addWidget(bb)


class CharmDialog(QDialog):
    """Search this car's CHARM labor/parts rows and tick the ones to add to the job."""

    def __init__(self, parent, db, vehicle, term=""):
        super().__init__(parent)
        self.db, self.vehicle = db, vehicle
        self.setWindowTitle(f"CHARM book times and parts: {db.vehicle_label(vehicle)}")
        self.resize(900, 560)
        lay = QVBoxLayout(self)
        self.term = QLineEdit(term)
        self.term.setPlaceholderText("job words, e.g. timing belt, front brake pads, water pump")
        self.term.returnPressed.connect(self.search)
        lay.addWidget(row(self.term, button("Search", self.search, primary=True)))
        self.note = label("", "muted")
        lay.addWidget(self.note)
        self.table = QTableWidget()
        lay.addWidget(self.table, 1)
        self.rows = []
        bb = QDialogButtonBox()
        bb.addButton("Add ticked lines", QDialogButtonBox.ButtonRole.AcceptRole)
        bb.addButton(QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        if term:
            self.search()

    def search(self):
        term = self.term.text().strip()
        if not term:
            return
        try:
            self.rows = charm.lookup(self.vehicle, term)
        except Exception as e:  # noqa: BLE001
            self.rows = []
            self.note.setText(f"lookup failed: {e}")
            return
        path = charm.make_db(self.vehicle.get("make"))
        self.note.setText(f"{len(self.rows)} rows from {os.path.basename(path) if path else '?'} for this car. Hours are "
                          "CHARM book times; prices are CHARM's list snapshot, check before invoicing."
                          if self.rows else "Nothing in CHARM for those words on this car. Try the part's own name.")
        self.table.setColumnCount(5)
        self.table.setHorizontalHeaderLabels(["Add", "Operation", "Book hours", "OEM part", "List price"])
        self.table.setRowCount(len(self.rows))
        for i, x in enumerate(self.rows):
            chk = QTableWidgetItem()
            chk.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled)
            chk.setCheckState(Qt.CheckState.Unchecked)
            self.table.setItem(i, 0, chk)
            for c, v in enumerate((x["operation"], f"{x['hours']:g}" if x["hours"] else "", x["part_number"],
                                   dbm.money(x["price"]) if x["price"] is not None else ""), 1):
                it = QTableWidgetItem(v)
                it.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
                self.table.setItem(i, c, it)
        self.table.resizeColumnsToContents()
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.verticalHeader().setVisible(False)

    def chosen(self):
        return [x for i, x in enumerate(self.rows) if self.table.item(i, 0).checkState() == Qt.CheckState.Checked]


class JobDialog(QDialog):
    def __init__(self, parent, db, job_id=None, client_id=None):
        super().__init__(parent)
        self.db = db
        self.job_id = job_id
        self.setWindowTitle("Job" if job_id else "New job")
        self.resize(980, 760)
        job = db.get("job", job_id) if job_id else {"client_id": client_id, "status": "quote"}
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.client = QComboBox()
        for c in db.clients():
            self.client.addItem(c["name"], c["id"])
        if job.get("client_id"):
            self.client.setCurrentIndex(max(0, self.client.findData(job["client_id"])))
        self.client.currentIndexChanged.connect(self.fill_vehicles)
        self.vehicle = QComboBox()
        self.title = QLineEdit(job.get("title", ""))
        self.title.setPlaceholderText("e.g. P0302 misfire diagnosis, brake pads + rotors")
        self.status = QComboBox()
        for st in dbm.JOB_STATUSES:
            self.status.addItem(st.replace("_", " "), st)
        self.status.setCurrentIndex(max(0, self.status.findData(job.get("status", "quote"))))
        self.scheduled = QLineEdit(job.get("scheduled", ""))
        self.scheduled.setPlaceholderText("YYYY-MM-DD HH:MM")
        self.location = QLineEdit(job.get("location", ""))
        self.location.setPlaceholderText("where the car is")
        self.miles = QLineEdit(job.get("miles_in", ""))
        self.complaint = QPlainTextEdit(job.get("complaint", ""))
        self.complaint.setMaximumHeight(70)
        self.findings = QPlainTextEdit(job.get("findings", ""))
        self.findings.setMaximumHeight(110)
        self.notes = QPlainTextEdit(job.get("notes", ""))
        self.notes.setMaximumHeight(60)
        form.addRow("Client", row(self.client, button("New client", self.quick_client)))
        form.addRow("Vehicle", row(self.vehicle, button("New vehicle", self.quick_vehicle)))
        form.addRow("Job", self.title)
        form.addRow("Status", row(self.status, QLabel("Scheduled"), self.scheduled, QLabel("Mileage"), self.miles))
        form.addRow("Location", self.location)
        form.addRow("Customer concern", self.complaint)
        form.addRow("Findings", row(self.findings, button("Pull from deck records", self.pull_findings)))
        form.addRow("Private notes", self.notes)
        self.approval = label("", "muted")
        form.addRow("Approval", row(self.approval, button("Record approval", self.record_approval),
                                    button("Add approved change", self.add_change), None))
        lay.addLayout(form)
        lay.addWidget(label("Lines (labor, parts, fees)", "h2"))
        self.lines = QTableWidget(0, 5)
        self.lines.setHorizontalHeaderLabels(["Kind", "Description", "Qty / hours", "Rate", "Taxable"])
        self.lines.horizontalHeader().setStretchLastSection(False)
        self.lines.horizontalHeader().setSectionResizeMode(1, self.lines.horizontalHeader().ResizeMode.Stretch)
        self.lines.verticalHeader().setVisible(False)
        self.lines.itemChanged.connect(self.recalc)
        lay.addWidget(self.lines, 1)
        self.total = label("", "h2")
        lay.addWidget(row(button("CHARM book time + parts", self.charm_lookup, primary=True),
                          button("Labor from time clock", self.labor_from_clock), button("Labor", lambda: self.add_line("labor")),
                          button("Part", lambda: self.add_line("part")), button("Fee", lambda: self.add_line("fee")),
                          button("Discount", lambda: self.add_line("discount")), button("Remove line", self.remove_line),
                          None, self.total))
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.fill_vehicles()
        if job.get("vehicle_id"):
            self.vehicle.setCurrentIndex(max(0, self.vehicle.findData(job["vehicle_id"])))
        for ln in (db.lines(job_id) if job_id else []):
            self.add_line(ln["kind"], ln["description"], ln["qty"], ln["unit_price"], ln["taxable"])
        self.recalc()

    def fill_vehicles(self):
        self.vehicle.clear()
        self.vehicle.addItem("(none)", None)
        for v in self.db.vehicles(self.client.currentData()) if self.client.currentData() else []:
            self.vehicle.addItem(self.db.vehicle_label(v), v["id"])

    def quick_client(self):
        v = edit_record(self, "New client", CLIENT_FIELDS)
        if v and v["name"]:
            cid = self.db.add_client(**v)
            self.client.addItem(v["name"], cid)
            self.client.setCurrentIndex(self.client.count() - 1)

    def quick_vehicle(self):
        if not self.client.currentData():
            return error(self, "Pick a client first.")
        v = edit_record(self, "New vehicle", VEHICLE_FIELDS)
        if v:
            v["vin"] = v["vin"].upper()
            vid = self.db.insert("vehicle", client_id=self.client.currentData(), **v)
            self.fill_vehicles()
            self.vehicle.setCurrentIndex(max(0, self.vehicle.findData(vid)))

    def pull_findings(self):
        vid = self.vehicle.currentData()
        veh = self.db.vehicle_with_client(vid) if vid else None
        path = records.file_for(veh, self.db) if veh else None
        if not path:
            return info(self, "No deck record file for this vehicle (records/<VIN>.db). Set the VIN on the vehicle "
                              "and do a READ CAR in the deck app first.")
        text = records.findings_text(path)
        if not text:
            return info(self, "The record file has no visit verdict yet.")
        cur = self.findings.toPlainText().strip()
        self.findings.setPlainText((cur + "\n\n" if cur else "") + text)

    def charm_lookup(self):
        vid = self.vehicle.currentData()
        veh = self.db.get("vehicle", vid) if vid else None
        if not veh:
            return error(self, "Pick the vehicle first: CHARM rows are per make and model.")
        if not charm.make_db(veh.get("make")):
            return error(self, f"No knowledge DB for {veh.get('make') or 'that make'} on this machine (kb/<make>.db). "
                               "Pull it with deck_pull.sh.")
        d = CharmDialog(self, self.db, veh, self.title.text().strip())
        if d.exec() == QDialog.DialogCode.Accepted:
            for ln in charm.to_lines(d.chosen(), self.db.fnum("hourly_rate")):
                self.add_line(ln["kind"], ln["description"], ln["qty"], ln["unit_price"], ln["taxable"])
            self.lines.clearSelection()

    def add_line(self, kind="labor", desc="", qty=1, price=None, taxable=1):
        if price is None:
            price = self.db.fnum("hourly_rate") if kind == "labor" else 0
        self.lines.blockSignals(True)
        r = self.lines.rowCount()
        self.lines.insertRow(r)
        for c, v in enumerate((kind, desc, f"{float(qty):g}", f"{float(price):.2f}")):
            self.lines.setItem(r, c, QTableWidgetItem(str(v)))
        chk = QTableWidgetItem()
        chk.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled)
        chk.setCheckState(Qt.CheckState.Checked if taxable else Qt.CheckState.Unchecked)
        self.lines.setItem(r, 4, chk)
        self.lines.blockSignals(False)
        self.recalc()
        if not desc:
            self.lines.editItem(self.lines.item(r, 1))

    def labor_from_clock(self):
        if not self.job_id:
            return info(self, "Save the job first, then clock time on it.")
        hours = sum(self.db.entry_hours(e) for e in self.db.entries(self.job_id, unbilled_only=True))
        if hours <= 0:
            return info(self, "No unbilled time on this job.")
        self.add_line("labor", "Labor", self.db.rounded_hours(hours))

    def remove_line(self):
        r = self.lines.currentRow()
        if r >= 0:
            self.lines.removeRow(r)
            self.recalc()

    def get_lines(self):
        out = []
        for r in range(self.lines.rowCount()):
            def t(c):
                it = self.lines.item(r, c)
                return it.text().strip() if it else ""
            try:
                qty, price = float(t(2) or 0), float(t(3).replace("$", "").replace(",", "") or 0)
            except ValueError:
                qty, price = 0, 0
            chk = self.lines.item(r, 4)
            out.append({"kind": t(0) or "labor", "description": t(1), "qty": qty, "unit_price": price,
                        "taxable": 1 if chk and chk.checkState() == Qt.CheckState.Checked else 0})
        return out

    def recalc(self, *_):
        lines = self.get_lines()
        sub, tax, total = self.db.totals(lines, self.db.fnum("tax_rate"))
        self.total.setText(f"Subtotal {dbm.money(sub)}   tax {dbm.money(tax)}   total {dbm.money(total)}")
        self.show_approval(lines)

    def show_approval(self, lines=None):
        job = self.db.get("job", self.job_id) if self.job_id else None
        if not job or not job.get("approved_by"):
            self.approval.setText("Not approved yet. Record how the customer OK'd the estimate (the 10% rule).")
            self.approval.setStyleSheet("")
            return
        ch = self.db.changes(self.job_id)
        text = (f"Approved by {job['approved_by']} ({job['approved_how']}) {job['approved_at']}, up to "
                f"{dbm.money(job['approved_total'])}" + (f", plus {len(ch)} change(s) "
                f"{dbm.money(sum(c['amount'] for c in ch))}" if ch else ""))
        over = self.db.over_estimate(self.job_id, lines if lines is not None else self.get_lines())
        if over:
            text += f".  OVER by {dbm.money(over)} past 10%: get the customer's OK and add it as a change."
            self.approval.setStyleSheet(f"color:{theme.AMBER}")
        else:
            self.approval.setStyleSheet("")
        self.approval.setText(text)

    def record_approval(self):
        if not self.job_id:
            return info(self, "Save the job first.")
        self.db.set_lines(self.job_id, self.get_lines())
        by, ok = QInputDialog.getText(self, "Approval", "Approved by (name):",
                                      text=self.client.currentText() if self.client.currentData() else "")
        if not ok or not by.strip():
            return
        how, ok = QInputDialog.getItem(self, "Approval", "How:", dbm.APPROVAL_METHODS, 0, False)
        if not ok:
            return
        ret = confirm(self, "Return the replaced parts to the customer?", "Replaced parts")
        self.db.approve_job(self.job_id, by.strip(), how, ret)
        self.status.setCurrentIndex(max(0, self.status.findData(self.db.get("job", self.job_id)["status"])))
        self.show_approval()

    def add_change(self):
        if not self.job_id or not self.db.get("job", self.job_id).get("approved_by"):
            return info(self, "Record the approval first.")
        text, ok = QInputDialog.getText(self, "Approved change", "What extra work did they OK?")
        if not ok or not text.strip():
            return
        amt, ok = QInputDialog.getDouble(self, "Approved change", "Amount ($):", 0, -100000, 100000, 2)
        if not ok:
            return
        how, ok = QInputDialog.getItem(self, "Approved change", "How:", dbm.APPROVAL_METHODS, 1, False)
        if ok:
            self.db.add_change(self.job_id, text.strip(), amt, how)
            self.show_approval()

    def save(self):
        f = dict(client_id=self.client.currentData(), vehicle_id=self.vehicle.currentData(),
                 title=self.title.text().strip() or "Job", status=self.status.currentData(),
                 scheduled=self.scheduled.text().strip(), location=self.location.text().strip(),
                 miles_in=self.miles.text().strip(), complaint=self.complaint.toPlainText().strip(),
                 findings=self.findings.toPlainText().strip(), notes=self.notes.toPlainText().strip())
        if self.job_id:
            self.db.update("job", self.job_id, **f)
        else:
            self.job_id = self.db.add_job(**f)
        self.db.set_lines(self.job_id, self.get_lines())
        return self.job_id


class JobsPage(Page):
    def __init__(self, win):
        super().__init__(win)
        self.lay.addWidget(label("Jobs", "h1"))
        self.filter = QComboBox()
        for name, sts in (("Open", ["quote", "approved", "scheduled", "in_progress", "done"]), ("All", None),
                          ("Quotes", ["quote"]), ("In progress", ["in_progress"]), ("Done, not invoiced", ["done"]),
                          ("Invoiced", ["invoiced"]), ("Paid", ["paid"]), ("Cancelled", ["cancelled"])):
            self.filter.addItem(name, sts)
        self.filter.currentIndexChanged.connect(self.refresh)
        self.search = QLineEdit()
        self.search.setPlaceholderText("search")
        self.search.textChanged.connect(self.refresh)
        self.lay.addWidget(row(self.filter, self.search, button("New job", self.new_job, primary=True),
                               button("Open", self.open_job), button("Diagnose", self.diagnose), button("Clock in", self.clock_in),
                               button("Make estimate", lambda: self.make_invoice("quote")),
                               button("Make invoice", lambda: self.make_invoice("invoice")),
                               button("Prepare car DB", self.prepare_db), button("Delete", self.delete)))
        self.table = QTableWidget()
        self.table.doubleClicked.connect(self.open_job)
        self.lay.addWidget(self.table, 1)

    def select(self, job_id):
        for r in range(self.table.rowCount()):
            it = self.table.item(r, 0)
            if it and it.data(Qt.ItemDataRole.UserRole) == job_id:
                self.table.selectRow(r)
                return

    def prepare_db(self, job_id=None):
        """Build this job's car knowledge DB on the PC before the visit (see prepdb.py)."""
        jid = job_id if isinstance(job_id, int) else selected_id(self.table)
        if not jid:
            return error(self, "Select a job (a quote is enough).")
        job = self.db.get("job", jid)
        v = self.db.get("vehicle", job["vehicle_id"]) if job.get("vehicle_id") else None
        if not v:
            return error(self, "The job has no vehicle yet: open it and pick or add the car.")
        PrepDialog(self, self.db, v, job_id=jid).exec()
        self.win.refresh_all()

    def refresh(self):
        jobs = self.db.jobs(statuses=self.filter.currentData(), search=self.search.text())
        for j in jobs:
            sub, tax, tot = self.db.totals(self.db.lines(j["id"]), self.db.fnum("tax_rate"))
            j["total"] = tot
        fill_table(self.table, jobs, ["Status", "Scheduled", "Client", "Vehicle", "Job", "Total"],
                   ["status", "scheduled", "client", "vehicle", "title", "total"],
                   {"vehicle": lambda v, d: self.db.vehicle_label(d), "total": money_fmt})

    def new_job(self, client_id=None):
        d = JobDialog(self, self.db, client_id=client_id)
        if d.exec() == QDialog.DialogCode.Accepted:
            d.save()
            self.win.refresh_all()

    def open_job(self, job_id=None):
        job_id = job_id if isinstance(job_id, int) else selected_id(self.table)
        if not job_id:
            return
        d = JobDialog(self, self.db, job_id=job_id)
        if d.exec() == QDialog.DialogCode.Accepted:
            d.save()
            self.win.refresh_all()

    def diagnose(self):
        jid = selected_id(self.table)
        if not jid:
            return error(self, "Select a job.")
        if not self.db.get("job", jid).get("vehicle_id"):
            return error(self, "The job has no vehicle yet: open it and pick or add the car.")
        self.win.diagnose_job(jid)

    def clock_in(self):
        jid = selected_id(self.table)
        if jid:
            self.db.clock_in(jid)
            self.win.refresh_all()
            self.win.show_page("Time clock")

    def make_invoice(self, kind):
        jid = selected_id(self.table)
        if not jid:
            return error(self, "Select a job.")
        job = self.db.get("job", jid)
        if not job.get("client_id"):
            return error(self, "The job needs a client first.")
        if not self.db.lines(jid):
            return error(self, "The job has no lines yet (open it and add labor/parts).")
        if kind == "invoice":
            unbilled = sum(self.db.entry_hours(e) for e in self.db.entries(jid, unbilled_only=True))
            if unbilled > 0.01 and not confirm(self, f"{unbilled:.2f} unbilled clocked hours on this job aren't on a "
                                                    "labor line yet. Make the invoice anyway?"):
                return
        inv_id = self.db.make_invoice(jid, kind)
        try:
            docs.write_invoice(self.db, inv_id)
        except Exception as e:  # noqa: BLE001
            error(self, f"Invoice saved but the document failed: {e}")
        self.win.refresh_all()
        self.win.show_page("Invoices")
        self.win.pages["Invoices"].select(inv_id)

    def delete(self):
        jid = selected_id(self.table)
        if jid and confirm(self, "Delete this job and its lines and time entries? Invoices made from it stay."):
            self.db.con.execute("DELETE FROM job_line WHERE job_id=?", (jid,))
            self.db.con.execute("DELETE FROM time_entry WHERE job_id=?", (jid,))
            self.db.con.execute("UPDATE invoice SET job_id=NULL WHERE job_id=?", (jid,))
            self.db.con.execute("UPDATE expense SET job_id=NULL WHERE job_id=?", (jid,))
            self.db.con.execute("UPDATE document SET job_id=NULL WHERE job_id=?", (jid,))
            self.db.delete("job", jid)
            self.win.refresh_all()


class TimePage(Page):
    def __init__(self, win):
        super().__init__(win)
        self.lay.addWidget(label("Time clock", "h1"))
        self.clock = label("00:00:00", "big")
        self.running = label("", "muted")
        self.job = QComboBox()
        self.note = QLineEdit()
        self.note.setPlaceholderText("what you're doing (optional)")
        self.start_btn = button("Clock in", self.clock_in, primary=True)
        self.stop_btn = button("Clock out", self.clock_out, stop=True)
        self.lay.addWidget(card("Running", row(self.clock, self.running, None)))
        self.lay.addWidget(row(QLabel("Job"), self.job, self.note, self.start_btn, self.stop_btn))
        self.lay.addWidget(label("Entries", "h2"))
        self.table = QTableWidget()
        self.table.doubleClicked.connect(self.edit_entry)
        self.lay.addWidget(self.table, 1)
        self.lay.addWidget(row(button("Add past entry", self.add_entry), button("Edit", self.edit_entry),
                               button("Delete", self.delete), None))
        self.ticker = QTimer(self)
        self.ticker.timeout.connect(self.tick)
        self.ticker.start(1000)

    def refresh(self):
        keep = self.job.currentData()
        self.job.clear()
        self.job.addItem("(no job)", None)
        for j in self.db.jobs(statuses=["quote", "approved", "scheduled", "in_progress", "done"]):
            self.job.addItem(f"{j['client'] or '?'}: {j['title']}", j["id"])
        if keep:
            self.job.setCurrentIndex(max(0, self.job.findData(keep)))
        rows = self.db.entries()
        for e in rows:
            e["hours"] = round(self.db.entry_hours(e), 2)
            e["billed"] = "yes" if e["billed"] else ""
        fill_table(self.table, rows, ["Start", "End", "Hours", "Job", "Note", "Billed"],
                   ["start", "end", "hours", "title", "note", "billed"])
        self.tick()

    def tick(self):
        r = self.db.running_entry()
        if r:
            secs = int(self.db.entry_hours(r) * 3600)
            self.clock.setText(f"{secs // 3600:02d}:{secs % 3600 // 60:02d}:{secs % 60:02d}")
            self.running.setText(f"{r['title'] or 'no job'} since {r['start']}")
            self.stop_btn.setEnabled(True)
        else:
            self.clock.setText("00:00:00")
            self.running.setText("not running")
            self.stop_btn.setEnabled(False)

    def clock_in(self):
        self.db.clock_in(self.job.currentData(), self.note.text().strip())
        self.note.clear()
        self.win.refresh_all()

    def clock_out(self):
        self.db.clock_out(self.note.text().strip() or None)
        self.note.clear()
        self.win.refresh_all()

    def _fields(self):
        jobs = [(None, "(no job)")] + [(j["id"], f"{j['client'] or '?'}: {j['title']}") for j in self.db.jobs()]
        return [("job_id", "Job", "choice", jobs), ("start", "Start (YYYY-MM-DD HH:MM)", "text", ""),
                ("end", "End (YYYY-MM-DD HH:MM)", "text", ""), ("note", "Note", "text", "")]

    def add_entry(self):
        v = edit_record(self, "Past time entry", self._fields(), {"start": dbm.now(), "end": dbm.now()})
        if v and dbm.parse_dt(v["start"]):
            self.db.insert("time_entry", job_id=v["job_id"], start=v["start"], end=v["end"] or None, note=v["note"])
            self.win.refresh_all()

    def edit_entry(self):
        eid = selected_id(self.table)
        if not eid:
            return
        v = edit_record(self, "Edit time entry", self._fields(), self.db.get("time_entry", eid))
        if v and dbm.parse_dt(v["start"]):
            self.db.update("time_entry", eid, job_id=v["job_id"], start=v["start"], end=v["end"] or None, note=v["note"])
            self.win.refresh_all()

    def delete(self):
        eid = selected_id(self.table)
        if eid and confirm(self, "Delete this time entry?"):
            self.db.delete("time_entry", eid)
            self.win.refresh_all()


class InvoicesPage(Page):
    def __init__(self, win):
        super().__init__(win)
        self.lay.addWidget(label("Invoices and estimates", "h1"))
        self.filter = QComboBox()
        for name, kind, st in (("Unpaid invoices", "invoice", None), ("All invoices", "invoice", "all"),
                               ("Estimates", "quote", "all"), ("Paid", "invoice", "paid"), ("Everything", None, "all")):
            self.filter.addItem(name, (kind, st))
        self.filter.currentIndexChanged.connect(self.refresh)
        self.lay.addWidget(row(self.filter, button("Open document", self.open_doc), button("PDF", self.pdf),
                               button("Email to client", self.email, primary=True),
                               button("Record payment", self.payment), button("Mark sent", lambda: self.set_status("sent")),
                               button("Estimate -> invoice", self.convert), button("Void", lambda: self.set_status("void")),
                               button("Delete", self.delete)))
        self.table = QTableWidget()
        self.table.doubleClicked.connect(self.open_doc)
        self.table.itemSelectionChanged.connect(self.show_detail)
        self.lay.addWidget(self.table, 1)
        self.detail = QPlainTextEdit()
        self.detail.setReadOnly(True)
        self.detail.setMaximumHeight(170)
        self.lay.addWidget(self.detail)

    def refresh(self):
        kind, st = self.filter.currentData()
        rows = self.db.invoices(kind=kind)
        if st is None:
            rows = [r for r in rows if r["status"] in ("draft", "sent")]
        elif st != "all":
            rows = [r for r in rows if r["status"] == st]
        for r in rows:
            r["balance"] = round(r["total"] - r["paid"], 2)
            if r["kind"] == "invoice" and r["status"] in ("draft", "sent") and r["due"] and r["due"] < dbm.today():
                r["status"] = "overdue"
        fill_table(self.table, rows, ["Number", "Kind", "Status", "Issued", "Due", "Client", "Job", "Total", "Balance"],
                   ["number", "kind", "status", "issued", "due", "client", "job_title", "total", "balance"],
                   {"total": money_fmt, "balance": money_fmt})
        self.show_detail()

    def select(self, inv_id):
        for r in range(self.table.rowCount()):
            if self.table.item(r, 0).data(Qt.ItemDataRole.UserRole) == inv_id:
                self.table.selectRow(r)

    def current(self):
        iid = selected_id(self.table)
        return self.db.invoice_full(iid) if iid else None

    def show_detail(self):
        inv = self.current()
        if not inv:
            return self.detail.setPlainText("")
        lines = "\n".join(f"  {docs.line_fields(l)['line.description']:<50} {docs.line_fields(l)['line.qty']:>8} "
                          f"{docs.line_fields(l)['line.unit_price']:>10} {docs.line_fields(l)['line.amount']:>10}"
                          for l in inv["lines"])
        pays = "\n".join(f"  paid {p['paid']} {dbm.money(p['amount'])} {p['method']} {p['note']}" for p in inv["payments"])
        self.detail.setPlainText(f"{inv['number']} for {inv['client']}  {self.db.vehicle_label(inv['vehicle'])}\n{lines}\n"
                                 f"  subtotal {dbm.money(inv['subtotal'])}  tax {dbm.money(inv['tax'])}  total "
                                 f"{dbm.money(inv['total'])}  balance {dbm.money(inv['balance'])}\n{pays}\n"
                                 f"document: {inv['doc_path'] or '(not written yet)'}  pdf: {inv['pdf_path'] or '-'}")

    def ensure_doc(self, inv):
        if not inv["doc_path"] or not os.path.exists(inv["doc_path"]):
            docs.write_invoice(self.db, inv["id"])
            inv = self.db.invoice_full(inv["id"])
        return inv

    def open_doc(self):
        inv = self.current()
        if not inv:
            return
        try:
            inv = self.ensure_doc(inv)
            docs.open_file(inv["doc_path"])
        except Exception as e:  # noqa: BLE001
            error(self, str(e))
        self.refresh()

    def pdf(self, quiet=False):
        inv = self.current()
        if not inv:
            return None
        try:
            inv = self.ensure_doc(inv)
            pdf = docs.to_pdf(inv["doc_path"])
            self.db.update("invoice", inv["id"], pdf_path=pdf)
            self.db.add_document(pdf, kind="pdf", client_id=inv["client_id"], job_id=inv["job_id"])
            if not quiet:
                docs.open_file(pdf)
            self.refresh()
            return pdf
        except Exception as e:  # noqa: BLE001
            error(self, str(e))
            return None

    def email(self):
        inv = self.current()
        if not inv:
            return
        pdf = self.pdf(quiet=True)
        if not pdf:
            return
        s = self.db.settings()
        kind = "estimate" if inv["kind"] == "quote" else "invoice"
        subject = f"{s['business_name'] or s['owner']}: {kind} {inv['number']}"
        body = (f"Hi {inv['client'].split(' ')[0] if inv['client'] else ''},\n\nAttached is {kind} {inv['number']} for "
                f"{inv['job_title'] or 'the work'} on your {self.db.vehicle_label(inv['vehicle']) or 'vehicle'}.\n"
                f"Total: {dbm.money(inv['total'])}" + (f", due {inv['due']}" if inv["due"] else "") + "\n\n"
                + (s["payment_terms"] + "\n\n" if kind == "invoice" else "") + "Thanks,\n" + (s["owner"] or s["business_name"]))
        self.win.pages["Email"].compose(to=inv["client_email"] or "", subject=subject, body=body, attachments=[pdf],
                                        client_id=inv["client_id"], after=lambda: self.set_status("sent", inv["id"]))
        self.win.show_page("Email")

    def payment(self):
        inv = self.current()
        if not inv:
            return
        v = edit_record(self, f"Payment on {inv['number']} (balance {dbm.money(inv['balance'])})",
                        [("amount", "Amount", "money", ""), ("paid", "Date", "date", ""),
                         ("method", "Method", "choice", ["cash", "check", "Venmo", "Zelle", "card", "other"]),
                         ("note", "Note", "text", "")], {"amount": inv["balance"]})
        if v and v["amount"]:
            self.db.add_payment(inv["id"], v["amount"], v["method"], v["note"], v["paid"])
            if confirm(self, "Payment recorded. Email the client a receipt?"):
                self.receipt(inv["id"])
            self.win.refresh_all()

    def receipt(self, inv_id):
        inv = self.db.invoice_full(inv_id)
        s = self.db.settings()
        docs.write_invoice(self.db, inv_id)
        self.select(inv_id)
        pdf = self.pdf(quiet=True)
        body = (f"Hi {inv['client'].split(' ')[0] if inv['client'] else ''},\n\nThanks for your payment of "
                f"{dbm.money(inv['paid'])} on invoice {inv['number']}. " +
                ("It's paid in full." if inv["balance"] <= 0.005 else f"Remaining balance: {dbm.money(inv['balance'])}.") +
                f"\n\nThanks,\n{s['owner'] or s['business_name']}")
        self.win.pages["Email"].compose(to=inv["client_email"] or "", subject=f"Receipt for {inv['number']}", body=body,
                                        attachments=[pdf] if pdf else [], client_id=inv["client_id"])
        self.win.show_page("Email")

    def set_status(self, st, inv_id=None):
        inv_id = inv_id or selected_id(self.table)
        if inv_id:
            self.db.update("invoice", inv_id, status=st)
            self.refresh()

    def convert(self):
        inv = self.current()
        if not inv or inv["kind"] != "quote":
            return error(self, "Select an estimate.")
        if not inv.get("job_id"):
            return error(self, "The estimate's job was deleted.")
        self.db.update("invoice", inv["id"], status="void")
        new = self.db.make_invoice(inv["job_id"], "invoice", inv["notes"])
        docs.write_invoice(self.db, new)
        self.refresh()
        self.select(new)

    def delete(self):
        inv = self.current()
        if inv and inv["status"] in ("draft", "void") and not inv["payments"] and \
                confirm(self, f"Delete {inv['number']}? (Only drafts and voided ones can be deleted.)"):
            self.db.con.execute("DELETE FROM document WHERE path IN (?, ?)", (inv["doc_path"], inv["pdf_path"]))
            self.db.delete("invoice", inv["id"])
            if inv.get("job_id") and inv["kind"] == "invoice":
                self.db.update("job", inv["job_id"], status="done")
                self.db.con.execute("UPDATE time_entry SET billed=0 WHERE job_id=?", (inv["job_id"],))
                self.db.con.commit()
            self.win.refresh_all()
        elif inv:
            error(self, "Only draft or voided invoices without payments can be deleted. Void it instead.")


class ExpensesPage(Page):
    def __init__(self, win):
        super().__init__(win)
        self.lay.addWidget(label("Expenses and mileage", "h1"))
        self.lay.addWidget(label("Keep every receipt: parts you bought for a job, tools, fuel, phone, ads. Mileage "
                                 "at the rate in Settings.", "muted"))
        self.month = label("", "h2")
        self.lay.addWidget(row(button("Add expense", self.add, primary=True), button("Add mileage", self.add_miles),
                               button("Edit", self.edit), button("Attach receipt", self.receipt),
                               button("Open receipt", self.open_receipt), button("Delete", self.delete), None, self.month))
        self.table = QTableWidget()
        self.table.doubleClicked.connect(self.edit)
        self.lay.addWidget(self.table, 1)

    def refresh(self):
        rows = self.db.q("SELECT e.*, j.title FROM expense e LEFT JOIN job j ON j.id=e.job_id ORDER BY e.spent DESC, e.id DESC")
        for r in rows:
            r["receipt"] = "yes" if r["receipt_path"] else ""
        fill_table(self.table, rows, ["Date", "Category", "Description", "Amount", "Miles", "Job", "Receipt"],
                   ["spent", "category", "description", "amount", "miles", "title", "receipt"], {"amount": money_fmt})
        m = dbm.today()[:7]
        tot = sum(r["amount"] for r in rows if (r["spent"] or "").startswith(m))
        mi = sum(r["miles"] or 0 for r in rows if (r["spent"] or "").startswith(m))
        self.month.setText(f"This month: {dbm.money(tot)}, {mi:g} miles")

    def _fields(self):
        jobs = [(None, "(no job)")] + [(j["id"], f"{j['client'] or '?'}: {j['title']}") for j in self.db.jobs()]
        return EXPENSE_FIELDS + [("job_id", "Job", "choice", jobs)]

    def add(self):
        v = edit_record(self, "New expense", self._fields(), {"spent": dbm.today()})
        if v:
            self.db.insert("expense", **v)
            self.win.refresh_all()

    def add_miles(self):
        rate = self.db.fnum("mileage_rate")
        v = edit_record(self, f"Mileage (rate {rate:g} $/mile, set in Settings)",
                        [("spent", "Date", "date", ""), ("miles", "Miles driven", "number", ""),
                         ("description", "Trip", "text", "e.g. to client's house and back")] +
                        [self._fields()[-1]], {"spent": dbm.today()})
        if v and v["miles"]:
            self.db.insert("expense", spent=v["spent"], category="mileage", description=v["description"],
                           amount=round(v["miles"] * rate, 2), miles=v["miles"], job_id=v["job_id"])
            self.win.refresh_all()

    def edit(self):
        eid = selected_id(self.table)
        if not eid:
            return
        v = edit_record(self, "Edit expense", self._fields(), self.db.get("expense", eid))
        if v:
            self.db.update("expense", eid, **v)
            self.win.refresh_all()

    def receipt(self):
        eid = selected_id(self.table)
        if not eid:
            return
        p, _ = QFileDialog.getOpenFileName(self, "Receipt photo or PDF")
        if p:
            d = os.path.join(dbm.DATA_DIR, "receipts")
            os.makedirs(d, exist_ok=True)
            dest = os.path.join(d, f"{eid}_{os.path.basename(p)}")
            shutil.copy2(p, dest)
            self.db.update("expense", eid, receipt_path=dest)
            self.refresh()

    def open_receipt(self):
        e = self.db.get("expense", selected_id(self.table) or 0)
        if e and e["receipt_path"]:
            docs.open_file(e["receipt_path"])

    def delete(self):
        eid = selected_id(self.table)
        if eid and confirm(self, "Delete this expense?"):
            self.db.delete("expense", eid)
            self.win.refresh_all()


class DocumentsPage(Page):
    def __init__(self, win):
        super().__init__(win)
        self.lay.addWidget(label("Client files", "h1"))
        self.client = QComboBox()
        self.client.currentIndexChanged.connect(self.refresh)
        self.lay.addWidget(row(QLabel("Client"), self.client, button("Open", self.open),
                               button("Import file", self.import_file), button("Open folder", self.folder),
                               button("Remove from list", self.remove), None))
        tabs = QTabWidget()
        self.table = QTableWidget()
        self.table.doubleClicked.connect(self.open)
        tabs.addTab(self.table, "Documents")
        rec = QWidget()
        rv = QVBoxLayout(rec)
        rv.addWidget(label("Every per-car record file the deck app has written (READ CAR, test drives, chat, verdicts). "
                           "Matched to a client's vehicle by VIN.", "muted"))
        self.records = QTableWidget()
        self.records.doubleClicked.connect(self.open_record)
        rv.addWidget(self.records, 1)
        rv.addWidget(row(button("View", self.open_record), button("Link to vehicle...", self.link_record), None))
        tabs.addTab(rec, "Deck diagnostic records")
        self.lay.addWidget(tabs, 1)

    def refresh(self):
        keep = self.client.currentData()
        self.client.blockSignals(True)
        self.client.clear()
        self.client.addItem("All clients", None)
        for c in self.db.clients():
            self.client.addItem(c["name"], c["id"])
        self.client.setCurrentIndex(max(0, self.client.findData(keep)))
        self.client.blockSignals(False)
        rows = self.db.documents(client_id=self.client.currentData())
        for r in rows:
            r["exists"] = "" if os.path.exists(r["path"]) else "missing"
        fill_table(self.table, rows, ["Created", "Client", "Kind", "Title", "Path", ""],
                   ["created", "client", "kind", "title", "path", "exists"])
        recs = []
        linked = {}
        for v in self.db.vehicles():
            p = records.file_for(dict(v, client_name=v.get("client", "")), self.db)
            if p:
                linked.setdefault(p, v)
        for p in records.all_files(self.db):
            s = records.summary(p)
            car = s.get("car", {})
            v = linked.get(p)
            recs.append({"id": p, "file": os.path.basename(p), "car": " ".join(str(car.get(k, "")) for k in
                                                                          ("year", "make", "model") if car.get(k)),
                         "customer": car.get("customer", ""), "client": (v or {}).get("client", "(not linked)"),
                         "visits": len(s["visits"]), "last": s["visits"][0]["started"] if s["visits"] else "",
                         "verdict": (s["visits"][0]["verdict"][:80] if s["visits"] else "")})
        fill_table(self.records, recs, ["File", "Car", "Deck customer", "Client here", "Visits", "Last visit", "Last verdict"],
                   ["file", "car", "customer", "client", "visits", "last", "verdict"])

    def open(self):
        d = self.db.get("document", selected_id(self.table) or 0)
        if d:
            try:
                docs.open_file(d["path"])
            except RuntimeError as e:
                error(self, str(e))

    def import_file(self):
        cid = self.client.currentData()
        if not cid:
            return error(self, "Pick a client (not 'All clients') to file it under.")
        p, _ = QFileDialog.getOpenFileName(self, "File to add to the client folder")
        if p:
            dest = os.path.join(self.db.client_dir(cid), os.path.basename(p))
            if os.path.abspath(p) != os.path.abspath(dest):
                shutil.copy2(p, dest)
            self.db.add_document(dest, client_id=cid)
            self.refresh()

    def folder(self):
        cid = self.client.currentData()
        docs.open_file(self.db.client_dir(cid) if cid else os.path.join(dbm.DATA_DIR, "clients"))

    def remove(self):
        did = selected_id(self.table)
        if did and confirm(self, "Remove from the list? The file itself stays on disk."):
            self.db.delete("document", did)
            self.refresh()

    def open_record(self):
        p = selected_id(self.records)
        if p:
            RecordsDialog(self, p, self.db).exec()

    def link_record(self):
        p = selected_id(self.records)
        if not p:
            return
        key = os.path.basename(p)[:-3]
        vehicles = self.db.vehicles()
        names = [f"{v['client']}: {self.db.vehicle_label(v)}" for v in vehicles]
        choice, ok = QInputDialog.getItem(self, "Link record", "This record file belongs to which vehicle?", names, 0, False)
        if ok and choice:
            v = vehicles[names.index(choice)]
            car = records.summary(p).get("car", {})
            fields = {"record_file": os.path.basename(p)}
            vin = car.get("vin") or (key if len(key) == 17 else "")
            if vin and not v.get("vin"):
                fields["vin"] = vin.upper()
            for k in ("year", "make", "model", "engine"):
                if car.get(k) and not v.get(k):
                    fields[k] = car[k]
            self.db.update("vehicle", v["id"], **fields)
            self.refresh()


class EmailPage(Page):
    def __init__(self, win):
        super().__init__(win)
        self.after = None
        self.client_id = None
        self.lay.addWidget(label("Email", "h1"))
        self.status = label("", "warn")
        self.lay.addWidget(self.status)
        tabs = QTabWidget()
        comp = QWidget()
        cv = QVBoxLayout(comp)
        form = QFormLayout()
        self.to = QComboBox()
        self.to.setEditable(True)
        self.subject = QLineEdit()
        self.body = QPlainTextEdit()
        self.attach = QListWidget()
        self.attach.setMaximumHeight(80)
        form.addRow("To", self.to)
        form.addRow("Subject", self.subject)
        cv.addLayout(form)
        cv.addWidget(self.body, 1)
        cv.addWidget(row(QLabel("Attachments"), self.attach, button("Add file", self.add_file),
                         button("Remove", lambda: self.attach.takeItem(self.attach.currentRow()))))
        cv.addWidget(row(button("Send", self.send, primary=True), button("Save as .eml (send from another mail app)", self.save_eml),
                         button("Send waiting emails (outbox)", self.send_waiting), button("Clear", self.clear), None))
        tabs.addTab(comp, "Compose")
        self.sent = QTableWidget()
        tabs.addTab(self.sent, "Sent")
        inbox = QWidget()
        iv = QVBoxLayout(inbox)
        self.inbox_list = QTableWidget()
        self.inbox_list.itemSelectionChanged.connect(self.show_mail)
        self.inbox_body = QPlainTextEdit()
        self.inbox_body.setReadOnly(True)
        iv.addWidget(row(button("Fetch inbox", self.fetch_inbox, primary=True), button("Reply", self.reply),
                         button("Make job from this email", self.make_job), None,
                         QLabel("Website quote requests show as QUOTE; done once a job was made")))
        sp = QSplitter(Qt.Orientation.Vertical)
        sp.addWidget(self.inbox_list)
        sp.addWidget(self.inbox_body)
        iv.addWidget(sp, 1)
        tabs.addTab(inbox, "Inbox")
        self.tabs = tabs
        self.lay.addWidget(tabs, 1)
        self.mails = []

    def refresh(self):
        keep = self.to.currentText()
        self.to.clear()
        for c in self.db.clients():
            if c["email"]:
                self.to.addItem(f"{c['name']} <{c['email']}>", c["email"])
        self.to.setCurrentText(keep)
        self.status.setText("" if mail.configured(self.db) else
                            "Email isn't set up yet: enter your SMTP account in Settings (or use Save as .eml).")
        fill_table(self.sent, self.db.q("SELECT * FROM email_log ORDER BY id DESC LIMIT 200"),
                   ["Sent", "To", "Subject", "Attachments", "Status"], ["sent", "to_addr", "subject", "attachments", "status"])

    def compose(self, to="", subject="", body="", attachments=(), client_id=None, after=None):
        self.to.setCurrentText(to)
        self.subject.setText(subject)
        self.body.setPlainText(body)
        self.attach.clear()
        for a in attachments:
            self.attach.addItem(a)
        self.client_id = client_id
        self.after = after
        self.tabs.setCurrentIndex(0)

    def compose_to(self, client):
        self.compose(to=client.get("email", ""), client_id=client["id"],
                     body=f"Hi {client['name'].split(' ')[0]},\n\n\n\nThanks,\n{self.db.setting('owner') or self.db.setting('business_name')}")
        self.win.show_page("Email")

    def _to_addr(self):
        t = self.to.currentText().strip()
        import re
        m = re.search(r"<([^>]+)>", t)
        return m.group(1) if m else t

    def add_file(self):
        p, _ = QFileDialog.getOpenFileName(self, "Attach")
        if p:
            self.attach.addItem(p)

    def attachments(self):
        return [self.attach.item(i).text() for i in range(self.attach.count())]

    def send(self):
        to = self._to_addr()
        if not to or "@" not in to:
            return error(self, "Enter the client's email address.")
        if not mail.configured(self.db):
            return error(self, "Email isn't set up: fill in the SMTP account in Settings, or use Save as .eml.")
        try:
            mail.send(self.db, to, self.subject.text().strip(), self.body.toPlainText(), self.attachments(),
                      client_id=self.client_id)
        except Exception as e:  # noqa: BLE001
            self.refresh()
            return error(self, f"Not sent: {e}")
        if self.after:
            self.after()
            self.after = None
        info(self, f"Sent to {to}.")
        self.clear()
        self.win.refresh_all()

    def send_waiting(self):
        if not mail.waiting():
            return info(self, "Nothing waiting in business/outbox.")
        sent, failed = mail.send_waiting(self.db)
        info(self, f"Sent {sent} waiting email(s)." + ("\nNot sent:\n" + "\n".join(f"{f}: {e}" for f, e in failed)
                                                        if failed else ""))
        self.refresh()

    def save_eml(self):
        p = mail.save_eml(self.db, self._to_addr(), self.subject.text().strip(), self.body.toPlainText(), self.attachments())
        info(self, f"Saved {p}\nOpen it with Thunderbird or any mail app and press Send.")
        try:
            docs.open_file(p)
        except RuntimeError:
            pass

    def clear(self):
        self.compose()

    def fetch_inbox(self):
        try:
            self.mails = mail.inbox(self.db)
        except Exception as e:  # noqa: BLE001
            return error(self, f"Inbox: {e}")
        for i, m in enumerate(self.mails):
            m["id"] = i
            seen = mail.quote_seen(self.db, m["uid"]) if mail.is_quote_request(m) else None
            m["kind"] = (f"done (job #{seen['job_id']})" if seen else "QUOTE") if mail.is_quote_request(m) else ""
        fill_table(self.inbox_list, self.mails, ["Date", "From", "Subject", "Quote?"], ["date", "from", "subject", "kind"])

    def make_job(self):
        """Website quote request -> client + vehicle + quote job, after a look at what was parsed."""
        i = selected_id(self.inbox_list)
        if i is None or i >= len(self.mails):
            return error(self, "Select an email in the inbox first.")
        m = self.mails[i]
        q = mail.parse_quote_request(m["text"], m["from"])
        if not mail.is_quote_request(m) and not confirm(self, "This doesn't look like a website quote request. Make a job from it anyway?"):
            return
        seen = mail.quote_seen(self.db, m["uid"])
        if seen and not confirm(self, f"A job (#{seen['job_id']}) was already made from this email. Make another?"):
            return
        fields = [("name", "Client name", "text", None), ("phone", "Phone", "text", None), ("email", "Email", "text", None),
                  ("address", "Address / car location", "multi", 50), ("year", "Year", "text", None), ("make", "Make", "text", None),
                  ("model", "Model", "text", None), ("engine", "Engine", "text", None), ("vin", "VIN", "text", None),
                  ("miles", "Miles", "text", None), ("problem", "Problem (customer concern)", "multi", 90),
                  ("when", "When they want it", "text", None)]
        vals = edit_record(self, "Check what the form said", fields, {f[0]: q.get(f[0], "") for f in fields})
        if not vals:
            return
        jid = mail.quote_to_job(self.db, vals, source=f"email {m['date']} {m['subject']}")
        mail.mark_quote(self.db, m["uid"], jid)
        self.win.refresh_all()
        self.win.show_page("Jobs")
        self.win.pages["Jobs"].select(jid)
        info(self, f"Quote job #{jid} made for {vals.get('name') or 'the client'}: it's selected under Jobs.\n"
                   "Press Prepare car DB there to build the car's knowledge DB on the PC before you go.")

    def show_mail(self):
        i = selected_id(self.inbox_list)
        self.inbox_body.setPlainText(self.mails[i]["text"] if i is not None and i < len(self.mails) else "")

    def reply(self):
        i = selected_id(self.inbox_list)
        if i is None:
            return
        m = self.mails[i]
        import re
        addr = re.search(r"<([^>]+)>", m["from"])
        quoted = "\n".join("> " + ln for ln in m["text"].splitlines()[:40])
        self.compose(to=addr.group(1) if addr else m["from"], subject="Re: " + m["subject"],
                     body=f"\n\n\nOn {m['date']} {m['from']} wrote:\n{quoted}")


class ReportsPage(Page):
    def __init__(self, win):
        super().__init__(win)
        self.lay.addWidget(label("Reports", "h1"))
        self.lay.addWidget(row(button("Export ledger to Calc (.ods)", self.export, primary=True),
                               button("Back up the database", self.backup), None))
        self.lay.addWidget(label("By month: money in (payments), money out (expenses), hours clocked, miles", "muted"))
        self.table = QTableWidget()
        self.lay.addWidget(self.table, 1)
        self.lay.addWidget(label("Top clients (paid)", "h2"))
        self.clients = QTableWidget()
        self.lay.addWidget(self.clients, 1)

    def refresh(self):
        fill_table(self.table, self.db.monthly(24), ["Month", "Income", "Expenses", "Net", "Hours", "Miles"],
                   fmt={"income": money_fmt, "expenses": money_fmt, "net": money_fmt})
        rows = self.db.q("SELECT c.name, count(DISTINCT i.id) AS invoices, coalesce(sum(p.amount),0) AS paid FROM client c "
                         "JOIN invoice i ON i.client_id=c.id LEFT JOIN payment p ON p.invoice_id=i.id "
                         "GROUP BY c.id ORDER BY paid DESC LIMIT 20")
        fill_table(self.clients, rows, ["Client", "Invoices", "Paid"], ["name", "invoices", "paid"], {"paid": money_fmt})

    def export(self):
        try:
            p = docs.export_ledger(self.db)
            docs.open_file(p)
            info(self, f"Written {p}")
        except Exception as e:  # noqa: BLE001
            error(self, str(e))

    def backup(self):
        d = os.path.join(dbm.DATA_DIR, "backups")
        os.makedirs(d, exist_ok=True)
        dest = os.path.join(d, f"business_{dbm.now().replace(':', '').replace(' ', '_')}.db")
        import sqlite3
        b = sqlite3.connect(dest)
        self.db.con.backup(b)
        b.close()
        info(self, f"Backed up to {dest}\n(Copy the whole business/ folder to the PC or a USB stick now and then.)")


class SettingsPage(Page):
    FIELDS = [("business_name", "Business name"), ("owner", "Your name"), ("phone", "Phone"), ("email", "Email (shown on invoices)"),
              ("address", "Address"), ("website", "Website"), ("license", "License / UBI / tax number"),
              ("hourly_rate", "Hourly labor rate ($)"), ("tax_rate", "Sales tax rate (%)"), ("tax_label", "Tax label"),
              ("invoice_prefix", "Invoice prefix"), ("quote_prefix", "Estimate prefix"), ("due_days", "Invoice due in (days)"),
              ("round_minutes", "Round labor up to (minutes)"), ("mileage_rate", "Mileage rate ($/mile)"),
              ("payment_terms", "Payment terms (on invoices)"), ("invoice_footer", "Invoice footer"),
              ("estimate_terms", "Estimate authorization wording"), ("warranty", "Warranty (on invoices; blank = none)"),
              ("records_dir", "Deck records folder")]
    MAIL = [("smtp_user", "Email address (login)"), ("from_name", "From name"), ("smtp_host", "SMTP host"),
            ("smtp_port", "SMTP port"), ("imap_host", "IMAP host (inbox)"), ("email_signature", "Signature")]
    PC = [("pc_ssh", "PC ssh target (user@host, key login)"), ("pc_root", "Project folder on the PC"),
          ("car_build_device", "Embedding device on the PC (cuda or cpu)"), ("car_lease_minutes", "Hold the PC GPU for (minutes)"),
          ("car_extract_model", "Ollama model for fresh community extraction"), ("car_extract_hours", "Fresh extraction time box (hours)"),
          ("car_extract_rate", "Extraction speed it plans with (threads/hour)")]

    def __init__(self, win):
        super().__init__(win)
        self.lay.addWidget(label("Settings", "h1"))
        self.w = {}
        tabs = QTabWidget()
        biz = QWidget()
        f = QFormLayout(biz)
        for k, lab in self.FIELDS:
            self.w[k] = QLineEdit()
            f.addRow(lab, self.w[k])
        tabs.addTab(biz, "Business")
        em = QWidget()
        f2 = QFormLayout(em)
        self.provider = QComboBox()
        self.provider.addItem("(custom)")
        for p in mail.PROVIDERS:
            self.provider.addItem(p)
        self.provider.currentTextChanged.connect(self.preset)
        f2.addRow("Provider preset", self.provider)
        for k, lab in self.MAIL:
            self.w[k] = QLineEdit()
            f2.addRow(lab, self.w[k])
        self.security = QComboBox()
        self.security.addItems(["starttls", "ssl", "none"])
        f2.addRow("Security", self.security)
        self.password = QLineEdit()
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        self.password.setPlaceholderText("app password (Gmail: Google account > Security > App passwords)")
        f2.addRow("Password", self.password)
        f2.addRow("", row(button("Send a test email to myself", self.test_mail), None))
        tabs.addTab(em, "Email account")
        pc = QWidget()
        f3 = QFormLayout(pc)
        for k, lab in self.PC:
            self.w[k] = QLineEdit()
            f3.addRow(lab, self.w[k])
        f3.addRow("", label("Prepare car DB (Jobs page) runs tools/build_car_db.sh on this PC over ssh. The deck's "
                            "ssh key must already log in there without a password (it does if deck_pull.sh works).", "muted"))
        tabs.addTab(pc, "PC for car DB builds")
        self.lay.addWidget(tabs, 1)
        self.lay.addWidget(label("Own invoice design: save a Writer file as business/templates/invoice.odt with "
                                 "{{client_name}}, {{number}}, {{total}} ... and one table row with {{line.description}} "
                                 "{{line.qty}} {{line.unit_price}} {{line.amount}}. See README.", "muted"))
        self.lay.addWidget(row(button("Save settings", self.save, primary=True), None))

    def refresh(self):
        s = self.db.settings()
        for k, _ in self.FIELDS + self.MAIL + self.PC:
            self.w[k].setText(str(s.get(k, "")))
        self.security.setCurrentText(s.get("smtp_security", "starttls"))
        self.provider.setCurrentText(s.get("provider", "(custom)"))
        self.password.setText(mail.get_password())

    def preset(self, name):
        if name in mail.PROVIDERS:
            host, port, sec, imap = mail.PROVIDERS[name]
            self.w["smtp_host"].setText(host)
            self.w["smtp_port"].setText(str(port))
            self.w["imap_host"].setText(imap)
            self.security.setCurrentText(sec)

    def save(self):
        for k, _ in self.FIELDS + self.MAIL + self.PC:
            self.db.set_setting(k, self.w[k].text().strip())
        self.db.set_setting("smtp_security", self.security.currentText())
        self.db.set_setting("provider", self.provider.currentText())
        if self.password.text():
            mail.set_password(self.password.text())
        info(self, "Saved.")
        self.win.refresh_all()

    def test_mail(self):
        self.save()
        try:
            mail.send(self.db, self.db.setting("smtp_user"), "Cyberdeck Office test", "If you can read this, email works.")
            info(self, "Sent. Check your inbox.")
        except Exception as e:  # noqa: BLE001
            error(self, f"Failed: {e}")
