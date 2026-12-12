"""Inspection page: pick a job (or just a vehicle), pick a checklist, tap Pass / Attention / Fail / N/A down the
list, type measurements (judged against the template's thresholds), see the recommendations build up. The
right-hand pane shows how to check the selected item: the template's one-liner, then the car's own manual pages
from the make DB, and on request the model talking it through (streamed) using those pages."""
import os
import sys
import threading

from PyQt6.QtCore import Qt, QThread, pyqtSignal
from PyQt6.QtWidgets import (QButtonGroup, QComboBox, QFrame, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit,
                             QPushButton, QScrollArea, QSplitter, QTableWidget, QVBoxLayout, QWidget)

from . import charm, db as dbm, docs, inspection
from .pages import Page
from .ui import button, confirm, error, fill_table, info, label, row, selected_id, theme

STATUS_STYLE = {"pass": theme.OK, "attention": theme.AMBER, "fail": theme.RED, "na": theme.GREY}


class HowWorker(QThread):
    text = pyqtSignal(str)
    done = pyqtSignal()

    def __init__(self, vehicle, item, ask_model, who="qwen"):
        super().__init__()
        self.vehicle, self.item, self.ask_model, self.who = vehicle, item, ask_model, who

    def run(self):
        pages = []
        try:
            r = charm.retriever(self.vehicle)
            if r is not None:
                q = f"{self.item.get('search') or self.item['name']} inspection"
                pages = [charm.re.sub(r"-{4,}", "---", h) for h in r.search_fsm(q, k=3, chars=1400)]
                self.text.emit("\n\n".join(pages) if pages else "(nothing close in this make's manual DB)")
            else:
                self.text.emit(f"(no knowledge DB for {self.vehicle.get('make') or 'this make'} on this machine)")
        except Exception as e:  # noqa: BLE001
            self.text.emit(f"(manual lookup failed: {e})")
        if self.ask_model:
            try:
                if dbm.ROOT not in sys.path:
                    sys.path.insert(0, dbm.ROOT)
                from quickask import core
                models = _shared_models(core)
                car = " ".join(str(self.vehicle.get(k) or "") for k in ("year", "make", "model", "engine")).strip()
                prompt = core.build_prompt(self.vehicle.get("make") or "car", car,
                                           f"How do I check '{self.item['name']}' on this car during an inspection, and what "
                                           f"counts as a fail? Template note: {self.item.get('how') or '-'}",
                                           "\n\n".join(pages), [])
                if self.who == "team":
                    self._team(prompt)
                else:
                    m = models.get("fast")
                    self.text.emit(f"\n\n--- {models.label('fast')} ---\n")
                    m.generate(prompt, self.text.emit, keep_history=False, max_new_tokens=350)
            except Exception as e:  # noqa: BLE001
                self.text.emit(f"\n(model unavailable: {e}; Quick Ask's models are used here, see quickask/README.md)")
        self.done.emit()

    def _team(self, prompt):
        """The PC's Team service (teamdeck): Claude leads, Gemini, GPT-OSS and the local Qwen answer with the make
        DB's tools. Only year/make/model/engine go with the question (teamdeck.client.scrub drops VIN and owner)."""
        import time
        from teamdeck import client
        case = client.scrub({"vehicle_info": {k: self.vehicle.get(k) for k in ("year", "make", "model", "engine")}})
        r = client.ask(case, prompt, "fast")
        if r.get("error"):
            self.text.emit(f"\n\n(Team unavailable: {r['error']})")
            return
        self.text.emit("\n\n--- Team (Claude lead; Gemini, GPT-OSS, local Qwen) ---\n")
        at, st = 0, {}
        for _ in range(200):
            st = client.status(r["id"], at)
            for ln in st.get("progress", []):
                self.text.emit(f"[team] {ln.split(' ', 1)[-1]}\n")
            at = st.get("next", at)
            if st.get("state") not in ("queued", "running", None):
                break
            time.sleep(2)
        res = st.get("result") or {}
        self.text.emit("\n" + (res.get("answer") or f"(Team run {st.get('state', 'failed')})"))


_models = None
_models_lock = threading.Lock()


def _shared_models(core):
    global _models
    with _models_lock:
        if _models is None:
            cfg = core.load_config()
            cfg["home"] = True
            _models = core.Models(cfg)
        return _models


class ItemRow(QFrame):
    changed = pyqtSignal()
    picked = pyqtSignal(object)

    def __init__(self, item, result):
        super().__init__()
        self.item, self.result = item, dict(result or {})
        self.setObjectName("card")
        h = QHBoxLayout(self)
        h.setContentsMargins(8, 4, 8, 4)
        self.name = QLabel(item["name"])
        self.name.setMinimumWidth(230)
        self.name.setWordWrap(True)
        h.addWidget(self.name, 2)
        self.value = None
        if item.get("measure"):
            self.value = QLineEdit(str(self.result.get("value", "")))
            self.value.setPlaceholderText(item["measure"])
            self.value.setFixedWidth(90)
            self.value.editingFinished.connect(self._measured)
            h.addWidget(self.value)
        self.group = QButtonGroup(self)
        self.buttons = {}
        for st, txt in (("pass", "Pass"), ("attention", "Attn"), ("fail", "Fail"), ("na", "N/A")):
            b = QPushButton(txt)
            b.setCheckable(True)
            b.setFixedWidth(64)
            b.clicked.connect(lambda _c, s=st: self._set(s))
            self.group.addButton(b)
            self.buttons[st] = b
            h.addWidget(b)
        self.note = QLineEdit(self.result.get("note", ""))
        self.note.setPlaceholderText("note")
        self.note.editingFinished.connect(self._noted)
        h.addWidget(self.note, 2)
        self.how = QPushButton("?")
        self.how.setFixedWidth(34)
        self.how.setToolTip("How do I check this? (manual pages on the right)")
        self.how.clicked.connect(lambda: self.picked.emit(self.item))
        h.addWidget(self.how)
        self._paint()

    def _paint(self):
        st = self.result.get("status", "")
        for s, b in self.buttons.items():
            b.setChecked(s == st)
            b.setStyleSheet(f"background-color: {STATUS_STYLE[s]}; color: #0f1412; font-weight: bold;" if s == st else "")
        self.setStyleSheet(f"QFrame#card {{ border-left: 6px solid {STATUS_STYLE.get(st, theme.AIR_CORPS)}; }}")

    def _set(self, st):
        self.result["status"] = st
        self._paint()
        self.changed.emit()

    def _measured(self):
        v = self.value.text().strip()
        self.result["value"] = v
        j = inspection.judge(self.item, v)
        if j:
            self.result["status"] = j
            self._paint()
        self.changed.emit()

    def _noted(self):
        self.result["note"] = self.note.text().strip()
        self.changed.emit()

    def mousePressEvent(self, e):
        self.picked.emit(self.item)
        super().mousePressEvent(e)


class InspectionPage(Page):
    def __init__(self, win):
        super().__init__(win)
        self.insp_id = None
        self.template = None
        self.rows = []
        self.worker = None
        self.lay.addWidget(label("Inspection", "h1"))
        self.job = QComboBox()
        self.vehicle = QComboBox()
        self.tpl = QComboBox()
        self.miles = QLineEdit()
        self.miles.setPlaceholderText("mileage")
        self.miles.setFixedWidth(100)
        self.open_list = QComboBox()
        self.lay.addWidget(row(QLabel("Job"), self.job, QLabel("or vehicle"), self.vehicle, QLabel("Checklist"), self.tpl,
                               self.miles, button("Start", self.start, primary=True)))
        self.lay.addWidget(row(QLabel("Open inspections"), self.open_list, button("Resume", self.resume),
                               button("Finish + report", self.finish, primary=True), button("Add fails to job", self.to_job),
                               button("Email report", self.email), None))
        self.summary = label("Pick a job or vehicle and press Start.", "h2")
        self.lay.addWidget(self.summary)
        split = QSplitter(Qt.Orientation.Horizontal)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.list_w = QWidget()
        self.list_w.setObjectName("page")
        self.list_lay = QVBoxLayout(self.list_w)
        self.list_lay.setSpacing(4)
        self.scroll.setWidget(self.list_w)
        split.addWidget(self.scroll)
        right = QWidget()
        rv = QVBoxLayout(right)
        rv.setContentsMargins(0, 0, 0, 0)
        self.how_title = label("How to check", "h2")
        rv.addWidget(self.how_title)
        self.how = QPlainTextEdit()
        self.how.setReadOnly(True)
        self.how.setPlaceholderText("Tap an item (or its ?) to see the template's method and the car's manual pages here.")
        rv.addWidget(self.how, 1)
        self.model_pick = QComboBox()
        self.model_pick.addItem("PC Qwen 3.6 35B (MoE)", "qwen")
        self.model_pick.addItem("Team: Claude lead + Gemini, GPT-OSS, Qwen, about 1.5 min", "team")
        self.btn_model = button("Ask the model to talk me through it", self.ask_model)
        rv.addWidget(row(self.model_pick, self.btn_model))
        split.addWidget(right)
        split.setSizes([820, 460])
        self.lay.addWidget(split, 1)
        self.current_item = None

    def refresh(self):
        keep_job, keep_veh = self.job.currentData(), self.vehicle.currentData()
        self.job.blockSignals(True)
        self.job.clear()
        self.job.addItem("(none)", None)
        for j in self.db.jobs(statuses=["quote", "approved", "scheduled", "in_progress", "done"]):
            self.job.addItem(f"{j['client'] or '?'}: {j['title']}", j["id"])
        self.job.setCurrentIndex(max(0, self.job.findData(keep_job)))
        self.job.blockSignals(False)
        self.vehicle.clear()
        self.vehicle.addItem("(from job)", None)
        for v in self.db.vehicles():
            self.vehicle.addItem(f"{v['client']}: {self.db.vehicle_label(v)}", v["id"])
        self.vehicle.setCurrentIndex(max(0, self.vehicle.findData(keep_veh)))
        self.templates = inspection.templates()
        keep_t = self.tpl.currentText()
        self.tpl.clear()
        self.tpl.addItems(list(self.templates))
        if keep_t:
            self.tpl.setCurrentText(keep_t)
        self.open_list.clear()
        for i in self.db.inspections(open_only=True):
            self.open_list.addItem(f"#{i['id']} {i['started']} {i['client'] or ''} {self.db.vehicle_label(i)}", i["id"])

    def start(self):
        job_id, vid = self.job.currentData(), self.vehicle.currentData()
        if not job_id and not vid:
            return error(self, "Pick a job or a vehicle.")
        cid = None
        if vid and not job_id:
            cid = self.db.get("vehicle", vid)["client_id"]
        name = self.tpl.currentText()
        self.insp_id = self.db.start_inspection(name, job_id=job_id, vehicle_id=vid, client_id=cid, miles=self.miles.text().strip())
        self.load(self.insp_id)
        self.refresh()

    def resume(self):
        iid = self.open_list.currentData()
        if iid:
            self.load(iid)

    def load(self, iid):
        insp = self.db.get("inspection", iid)
        self.insp_id = iid
        import json
        self.results = json.loads(insp.get("results_json") or "{}")
        self.templates = inspection.templates()
        self.template = self.templates.get(insp["template"]) or next(iter(self.templates.values()))
        self.veh = self.db.get("vehicle", insp["vehicle_id"]) if insp.get("vehicle_id") else {}
        for r in self.rows:
            r.setParent(None)
        self.rows = []
        while self.list_lay.count():
            w = self.list_lay.takeAt(0).widget()
            if w:
                w.setParent(None)
        section = None
        for it in self.template["items"]:
            if it["section"] != section:
                section = it["section"]
                self.list_lay.addWidget(label(section, "h2"))
            r = ItemRow(it, self.results.get(it["id"]))
            r.changed.connect(self.changed)
            r.picked.connect(self.show_how)
            self.rows.append(r)
            self.list_lay.addWidget(r)
        self.list_lay.addStretch(1)
        self.changed(save=False)

    def changed(self, save=True):
        self.results = {r.item["id"]: r.result for r in self.rows if r.result.get("status") or r.result.get("value") or r.result.get("note")}
        counts, recs = inspection.summary(self.template, self.results)
        self.recs = recs
        self.summary.setText(f"#{self.insp_id} {self.db.vehicle_label(self.veh)}:  {counts['pass']} pass, "
                             f"{counts['attention']} attention, {counts['fail']} fail, {counts['na']} n/a, "
                             f"{counts['unchecked']} to go")
        if save and self.insp_id:
            self.db.save_inspection(self.insp_id, self.results)

    def show_how(self, item):
        self.current_item = item
        self.how_title.setText(f"How to check: {item['name']}")
        self.how.setPlainText((item.get("how") or "(no method note in the template)") +
                              (f"\nTypical thresholds: pass >= {item['ok']} {item.get('measure', '')}, attention >= {item['warn']}, "
                               f"below = fail (edit in the template JSON)" if item.get("ok") is not None else "")
                              + "\n\nLooking up this car's manual pages...")
        self._how(item, ask_model=False)

    def ask_model(self):
        if self.current_item:
            self._how(self.current_item, ask_model=True)

    def _how(self, item, ask_model):
        if self.worker and self.worker.isRunning():
            return
        veh = self.veh or {}
        if not veh:
            vid = self.vehicle.currentData()
            veh = self.db.get("vehicle", vid) if vid else {}
        head = self.how.toPlainText().split("\n\nLooking up", 1)[0].split("\n\n[manual]", 1)[0]
        self.how.setPlainText(head + "\n\n[manual]\n")
        self.worker = HowWorker(veh, item, ask_model, self.model_pick.currentData())
        self.worker.text.connect(lambda t: (self.how.moveCursor(self.how.textCursor().MoveOperation.End),
                                            self.how.insertPlainText(t)))
        self.worker.start()

    def finish(self):
        if not self.insp_id:
            return error(self, "No inspection open.")
        counts, recs = inspection.summary(self.template, self.results)
        if counts["unchecked"] and not confirm(self, f"{counts['unchecked']} items not checked. Finish anyway?"):
            return
        self.db.save_inspection(self.insp_id, self.results, finished=True)
        try:
            path = docs.write_inspection_report(self.db, self.insp_id, self.template, inspection.report_rows(self.template, self.results),
                                                recs, counts)
            docs.open_file(path)
        except Exception as e:  # noqa: BLE001
            return error(self, f"Report failed: {e}")
        self.refresh()
        info(self, f"Report written: {path}\nUse Email report to send the PDF, or Add fails to job to quote the repairs.")

    def to_job(self):
        if not self.insp_id:
            return
        insp = self.db.get("inspection", self.insp_id)
        job_id = insp.get("job_id")
        if not job_id:
            j = self.db.add_job(f"Inspection #{self.insp_id} repairs", client_id=insp.get("client_id"),
                                vehicle_id=insp.get("vehicle_id"), status="quote")
            self.db.update("inspection", self.insp_id, job_id=j)
            job_id = j
        counts, recs = inspection.summary(self.template, self.results)
        new = inspection.job_lines(recs)
        if not new:
            return info(self, "No fails or attention items to add.")
        self.db.set_lines(job_id, self.db.lines(job_id) + new)
        self.win.refresh_all()
        info(self, f"{len(new)} lines added to the job at $0: open the job, set hours and use CHARM book time + parts on each.")
        self.win.open_job(job_id)

    def email(self):
        if not self.insp_id:
            return
        insp = self.db.get("inspection", self.insp_id)
        if not insp.get("doc_path"):
            return error(self, "Finish the inspection first (that writes the report).")
        try:
            pdf = docs.to_pdf(insp["doc_path"])
            self.db.update("inspection", self.insp_id, pdf_path=pdf)
        except Exception as e:  # noqa: BLE001
            return error(self, str(e))
        client = self.db.get("client", insp["client_id"]) if insp.get("client_id") else {}
        s = self.db.settings()
        counts, recs = inspection.summary(self.template, self.results)
        body = (f"Hi {client.get('name', '').split(' ')[0]},\n\nAttached is the inspection report for your "
                f"{self.db.vehicle_label(self.veh)}. {counts['pass']} items passed, {counts['attention']} need attention soon, "
                f"{counts['fail']} need repair." + ("\n\nRecommended now:\n" + "\n".join(f"- {r['action']}" for r in recs if r["status"] == "fail") if any(r["status"] == "fail" for r in recs) else "")
                + f"\n\nHappy to quote any of it.\n\nThanks,\n{s['owner'] or s['business_name']}")
        self.win.pages["Email"].compose(to=client.get("email", ""), subject=f"Inspection report: {self.db.vehicle_label(self.veh)}",
                                        body=body, attachments=[pdf], client_id=insp.get("client_id"))
        self.win.show_page("Email")
