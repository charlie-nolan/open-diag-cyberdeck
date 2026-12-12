"""Diagnose: shopdeck's no-model diagnosis inside the office app, per job. The factory chart walk (scan-answered
and measured steps, the trail of how each answer was decided), the interview checklist, read-only car reads,
the mechanic's notes with the reused-part check, manual search with torque values, and the printable work order.
Everything shown is manual text with its page, a reading judged by the manual's own limit, or the mechanic's call."""
import html
import os
import re
import sys
import time

from PyQt6.QtCore import Qt, QThread, pyqtSignal
from PyQt6.QtGui import QKeySequence, QShortcut
from PyQt6.QtWidgets import (QComboBox, QFormLayout, QInputDialog, QLineEdit, QListWidget, QListWidgetItem,
                             QSplitter, QTabWidget, QTextBrowser, QVBoxLayout, QWidget)

from . import charm, db as dbm, docs
from .diag import chart as C, link as L, repair as R
from .diag.case import INTERVIEW
from .diag.desk import JobDiag
from .pages import Page
from .ui import button, confirm, error, info, label, row, theme

KIND_LABEL = {"history": "Recent work", "reused": "Reused part", "hypothesis": "Your theory", "note": "Note"}


def _e(x):
    return html.escape(str(x if x is not None else ""))


def render(body, cells=" | "):
    out = []
    for line in body.splitlines():
        s = line.strip()
        if not s or C.SEP_RE.match(s) or s.startswith("(continued"):
            continue
        if s == "[fig]":
            out.append("   [figure in the manual]")
            continue
        if s.startswith("|"):
            s = cells.join(p for p in (C.clean(x) for x in s.strip("|").split("|")) if p)
        else:
            s = C.clean(s.lstrip("#").strip())
        if s:
            out.append(s)
    return out


def short(sec):
    if sec.kind == "charm":
        return " > ".join(x.strip() for x in sec.path.split(">")[-3:]) + "   (CHARM)"
    return f"{sec.path}   (factory manual p.{sec.page})" if sec.page else f"{sec.path}   ({sec.source})"


def H(text, colour=None, bold=False, size=None):
    style = (f"color:{colour};" if colour else "") + ("font-weight:bold;" if bold else "") + \
            (f"font-size:{size};" if size else "")
    return f"<div style='{style}'>{_e(text)}</div>"


def src(text):
    return H(text, theme.PURPLE_TEXT)


def body_html(lines):
    return "<pre style='white-space:pre-wrap;font-family:monospace'>" + _e("\n".join(lines)) + "</pre>"


def live_notes(live):
    """Plain-language notes on live readings from the deck app's app/live_data.py (general, not the manual's)."""
    try:
        app_dir = os.path.join(dbm.ROOT, "app")
        if app_dir not in sys.path:
            sys.path.insert(0, app_dir)
        import live_data
        return live_data.explain(" | ".join(f"{k} {v:g} {u}" for k, (v, u) in live.items()))
    except Exception:
        return []


class ReadWorker(QThread):
    done = pyqtSignal(dict)

    def __init__(self, kb, ssm):
        super().__init__()
        self.kb, self.ssm = kb, ssm

    def run(self):
        try:
            res = L.read_car(self.kb, ssm=self.ssm)
        except Exception as e:  # noqa: BLE001
            res = {"codes": [], "pending": [], "vin": "", "live": {}, "log": [f"read failed: {e}"], "via": ""}
        self.done.emit(res)


class DiagPage(Page):
    def __init__(self, win):
        super().__init__(win)
        self.d = None
        self.ch = None
        self.w = None
        self.worker = None
        self.lay.addWidget(label("Diagnose (factory manual, no model)", "h1"))
        self.job = QComboBox()
        self.job.currentIndexChanged.connect(self.load_job)
        self.engine = QComboBox()
        self.engine.currentIndexChanged.connect(self.pick_engine)
        self.lay.addWidget(row(QWidgetLabel("Job"), self.job, QWidgetLabel("Engine"), self.engine,
                               button("Open job", self.open_job), button("Copy results to job findings", self.to_findings),
                               None))
        self.car = label("", "muted")
        self.lay.addWidget(self.car)
        self.tabs = QTabWidget()
        self.lay.addWidget(self.tabs, 1)
        self._build_interview()
        self._build_codes()
        self._build_walk()
        self._build_notes()
        self._build_repairs()
        self._build_search()
        self._build_print()

    def refresh(self):
        cur = self.job.currentData()
        self.job.blockSignals(True)
        self.job.clear()
        self.job.addItem("(pick a job with a vehicle)", None)
        for j in self.db.jobs(statuses=["quote", "approved", "scheduled", "in_progress", "done"]):
            if j.get("vehicle_id"):
                self.job.addItem(f"{j['title']}  ·  {self.db.vehicle_label(j)}  ·  {j.get('client') or ''}", j["id"])
        self.job.setCurrentIndex(max(0, self.job.findData(cur)))
        self.job.blockSignals(False)
        if self.job.currentData() != (self.d.job_id if self.d else None):
            self.load_job()

    def open_for(self, job_id):
        self.refresh()
        i = self.job.findData(job_id)
        if i < 0:
            self.job.addItem(f"job {job_id}", job_id)
            i = self.job.count() - 1
        self.job.setCurrentIndex(i)

    def load_job(self, *_):
        self.d, self.ch, self.w = None, None, None
        self.engine.blockSignals(True)
        self.engine.clear()
        self.engine.blockSignals(False)
        jid = self.job.currentData()
        if not jid:
            self.car.setText("Pick a job. The car comes from the job's vehicle (make, model, year).")
            return self.redraw()
        job = self.db.get("job", jid)
        veh = self.db.get("vehicle", job["vehicle_id"]) if job.get("vehicle_id") else None
        path = charm.make_db((veh or {}).get("make"))
        if not path:
            self.car.setText(f"No knowledge DB for {(veh or {}).get('make') or 'this make'} on this machine "
                             "(kb/<make>.db). Pull it with deck_pull.sh.")
            return self.redraw()
        self.d = JobDiag(path, jid)
        c = self.d.case
        if not c.vin and veh.get("vin"):
            c.vin = veh["vin"]
        if not c.mileage:
            c.mileage = job.get("miles_in") or veh.get("miles") or ""
        if not c.interview.get("complaint") and job.get("complaint"):
            c.interview["complaint"] = job["complaint"]
        vehs = self.d.vehicles(veh.get("model"), veh.get("year"))
        picked = self.d.restore_car(vehs)
        self.engine.blockSignals(True)
        for v in vehs:
            self.engine.addItem(v.engine, v.engine)
        if picked:
            self.engine.setCurrentIndex(max(0, self.engine.findData(picked.engine)))
            self.d.set_car(picked)
        self.engine.blockSignals(False)
        if not picked:
            self.car.setText(f"The {os.path.basename(path)} manuals have no {veh.get('year')} {veh.get('model')}. "
                             "Check the vehicle's model and year spelling on the client's car.")
        else:
            cov = self.d.kb.coverage(picked)
            self.car.setText(f"{picked.label}   ·   " + "; ".join(f"{r['title']} ({r['n']} pages)" for r in cov[:3]))
        self.redraw()

    def pick_engine(self, *_):
        if not self.d:
            return
        for v in self.d.vehicles(self.d.case.model, self.d.case.year):
            if v.engine == self.engine.currentData():
                self.d.set_car(v)
                self.ch = self.w = None
                self.redraw()

    def open_job(self):
        if self.d:
            self.win.open_job(self.d.job_id)
            self.load_job()

    def to_findings(self):
        if not self.d:
            return
        text = self.d.findings_text()
        if not text:
            return info(self, "No finished chart or note yet.")
        job = self.db.get("job", self.d.job_id)
        cur = (job.get("findings") or "").strip()
        if text in cur:
            return info(self, "Already in the job's findings.")
        self.db.update("job", self.d.job_id, findings=(cur + "\n\n" if cur else "") + text)
        info(self, "Added to the job's Findings (prints on the estimate and invoice).")

    def need(self):
        if not self.d or not self.d.veh:
            error(self, "Pick a job whose vehicle is in this make's manuals first.")
            return False
        return True

    def redraw(self):
        self.fill_interview()
        self.show_codes()
        self.fill_charts()
        self.fill_notes()
        self.fill_repairs()

    def _build_interview(self):
        w = QWidget()
        f = QFormLayout(w)
        self.iv = {}
        for k, text in INTERVIEW:
            e = QLineEdit()
            e.editingFinished.connect(self.save_interview)
            self.iv[k] = e
            f.addRow(text, e)
        f.addRow(label("From the factory 'Check List for Interview'. Saved as you leave each box; prints on the "
                       "work order.", "muted"))
        self.tabs.addTab(w, "1 Interview")

    def fill_interview(self):
        for k, e in self.iv.items():
            e.setText((self.d.case.interview.get(k) or "") if self.d else "")
            e.setEnabled(bool(self.d))

    def save_interview(self):
        if self.d:
            self.d.case.interview = {k: e.text().strip() for k, e in self.iv.items()}
            self.d.save()

    def _build_codes(self):
        w = QWidget()
        v = QVBoxLayout(w)
        self.codes_in = QLineEdit()
        self.codes_in.setPlaceholderText("type codes, e.g. P0171 P0128, then Enter")
        self.codes_in.returnPressed.connect(self.type_codes)
        self.read_btn = button("Read car (read-only)", self.read_car, primary=True)
        v.addWidget(row(self.codes_in, button("Set codes", self.type_codes), self.read_btn,
                        button("Pending -> stored", self.pending_to_stored), button("Clear", self.clear_codes)))
        self.codes_view = QTextBrowser()
        v.addWidget(self.codes_view, 1)
        self.tabs.addTab(w, "2 Codes + live")

    def show_codes(self):
        if not self.d:
            self.codes_view.setHtml("")
            return
        c, kb = self.d.case, self.d.kb
        self.codes_in.setText(" ".join(c.codes))
        h = [H("Stored trouble codes", bold=True)]
        h += [H(f"  {code}  {kb.dtc_name(code)}") for code in c.codes] or [H("  none", theme.MUTED)]
        if c.pending:
            h += [H("Pending (seen once, not confirmed yet)", bold=True)]
            h += [H(f"  {code}  {kb.dtc_name(code)}") for code in c.pending]
        if c.code_source:
            h.append(H(f"from: {c.code_source}", theme.MUTED))
        if c.live:
            h += [H("Live data (last read)", bold=True)]
            h += [H(f"  {k}: {v:g} {u}", theme.AQUA) for k, (v, u) in c.live.items()]
            notes = live_notes(c.live)
            if notes:
                h += [H("General rules of thumb (not the manual's numbers):", theme.MUTED)] + [H("  " + n) for n in notes]
        self.codes_view.setHtml("".join(h))

    def type_codes(self):
        if self.need():
            self.d.set_codes(re.split(r"[\s,]+", self.codes_in.text()), "typed")
            self.redraw()

    def pending_to_stored(self):
        if self.need():
            c = self.d.case
            self.d.set_codes(c.codes + c.pending, c.code_source + " + pending")
            self.redraw()

    def clear_codes(self):
        if self.need() and confirm(self, "Clear the codes on this job (not on the car)?"):
            self.d.case.pending = []
            self.d.set_codes([], "")
            self.redraw()

    def read_car(self):
        if not self.need() or self.worker:
            return
        self.read_btn.setText("Reading (key on, up to 20 s)...")
        self.read_btn.setEnabled(False)
        make = (self.db.get("vehicle", self.db.get("job", self.d.job_id)["vehicle_id"]) or {}).get("make", "")
        self.worker = ReadWorker(self.d.kb, ssm="subaru" in make.lower())
        self.worker.done.connect(self.read_done)
        self.worker.start()

    def read_done(self, res):
        self.worker = None
        self.read_btn.setText("Read car (read-only)")
        self.read_btn.setEnabled(True)
        if not self.d:
            return
        c = self.d.case
        if res["codes"] or res["pending"] or res["via"]:
            self.d.set_codes(res["codes"], f"{res['via']} at {time.strftime('%m-%d %H:%M')}")
            c.pending = [x for x in res["pending"] if x not in res["codes"]]
            c.live = res["live"]
            if res["vin"] and not c.vin:
                c.vin = res["vin"]
            self.d.save()
        self.redraw()
        info(self, "\n".join(res["log"]) or "Done.")

    def _build_walk(self):
        w = QWidget()
        v = QVBoxLayout(w)
        split = QSplitter()
        self.chart_list = QListWidget()
        self.chart_list.setWordWrap(True)
        self.chart_list.itemActivated.connect(self.open_chart)
        self.chart_list.itemClicked.connect(self.open_chart)
        self.walk_view = QTextBrowser()
        split.addWidget(self.chart_list)
        split.addWidget(self.walk_view)
        split.setSizes([330, 800])
        v.addWidget(split, 1)
        self.reading = QLineEdit()
        self.reading.setPlaceholderText("reading(s) for a measured step, e.g. 13.2 or 0.4 0.5 0.9, then Enter")
        self.reading.returnPressed.connect(self.measure)
        v.addWidget(row(button("Yes (Y)", lambda: self.answer("Yes"), primary=True), button("No (N)", lambda: self.answer("No")),
                        self.reading, button("Back a step (B)", self.undo), button("Go to step (G)", self.jump),
                        button("Manual pages (M)", self.chart_pages), button("Make repair (J)", self.make_repair)))
        v.addWidget(label("Keys work while the chart list or the step text has focus: Y, N, B, G, M, J.", "muted"))
        for key, fn in (("Y", lambda: self.answer("Yes")), ("N", lambda: self.answer("No")), ("B", self.undo),
                        ("G", self.jump), ("M", self.chart_pages), ("J", self.make_repair)):
            for target in (self.chart_list, self.walk_view):
                s = QShortcut(QKeySequence(key), target)
                s.setContext(Qt.ShortcutContext.WidgetShortcut)
                s.activated.connect(fn)
        self.tabs.addTab(w, "3 Charts")

    def fill_charts(self):
        self.chart_list.clear()
        self.acts = []
        if not self.d or not self.d.veh:
            self.walk_view.setHtml("")
            return
        c = self.d.case
        for ch, codes in self.d.chart_groups():
            if ch is None:
                self._item(f"{', '.join(codes)}: no procedure for this code in this car's manuals", ("none", None))
                continue
            wk = c.walks.get(self.d.key(ch), {})
            state = ("done: " + wk["result"][:40]) if wk.get("result") else (
                f"at step {wk['trail'][-1]['step']}" if wk.get("trail") else "not started")
            tag = "" if ch.ok else ("  [manual text only]" if ch.sections[0].kind == "fsm" else "  [CHARM]")
            self._item(f"{', '.join(codes)}: {ch.title[:50]}{tag}  ({state})", ("chart", ch))
        self._item("Symptoms without codes: the manual's general tables", ("symptoms", None))
        for code in c.codes:
            if self.d.kb.bulletins(self.d.veh, code):
                self._item(f"Service bulletins for {code}", ("tsb", code))
        self.draw_walk()

    def _item(self, text, act):
        self.chart_list.addItem(QListWidgetItem(text))
        self.acts.append(act)

    def open_chart(self, item):
        kind, what = self.acts[self.chart_list.row(item)]
        if kind == "chart":
            self.ch = what
            self.w = self.d.walk(what) if what.ok else None
            if not what.ok:
                return self.chart_pages()
            self.draw_walk()
        elif kind == "symptoms":
            self.ch = self.w = None
            secs = self.d.kb.symptom_tables(self.d.veh)
            more = [s for s in self.d.kb.search(self.d.veh, "Engine Trouble in General", kind="fsm", limit=6)
                    if "trouble in general" in s.path.lower()]
            if not secs and not more:
                return self.walk_view.setHtml(H("No general diagnostic table in this car's manual.", theme.MUTED))
            h = [H("The manual's symptom tables: parts to check, in the manual's order", bold=True)]
            for s in secs:
                h += [src(s.source), body_html(render(s.body, cells=" "))]
            for s in more:
                h += [H(s.path, bold=True), src(s.source), body_html(render(s.body))]
            self.walk_view.setHtml("".join(h))
        elif kind == "tsb":
            self.ch = self.w = None
            h = []
            for s in self.d.kb.bulletins(self.d.veh, what):
                h += [H(s.path.split(">")[-1].strip(), bold=True), src(s.source), body_html(render(s.body))]
            self.walk_view.setHtml("".join(h))

    def draw_walk(self):
        ch, w = self.ch, self.w
        if not ch or not w:
            if not ch:
                self.walk_view.setHtml(H("Pick a chart on the left (Enter or click).", theme.MUTED))
            return
        h = [H(ch.title + (f"   (the manual's page for {ch.via} says to use this chart)" if ch.via else ""), bold=True),
             src(ch.source)]
        if ch.head and ch.head[0] == C.ORDER_NOTE:
            h.append(H("YES/NO taken from the printed order (this manual prints them as pictures).", theme.MUTED))
        if w.trail:
            h.append(H("So far", bold=True))
        for a in w.trail:
            st = ch.steps.get(a.step)
            if a.answer == "jump":
                h.append(H(f"  {a.step:>2}  -> {a.detail} (your call)", theme.AMBER))
                continue
            how = {"scan": "from the scan", "measured": "measured", "mechanic": "you"}[a.how]
            h.append(H(f"  {a.step:>2}  {st.title[:70]}  ->  {a.answer}  ({how}{': ' + a.detail if a.detail else ''})",
                       theme.OK if a.how != "mechanic" else None))
        st = w.step()
        if st:
            h += [H(f"STEP {st.n}   {st.title}", theme.FOREST_TEXT, True, "16px"), body_html(st.instructions),
                  H(f"?  {st.question}", bold=True)]
            if st.limit:
                h.append(H(f"limit: {st.limit.describe()}. Type the reading below and the deck decides.", theme.FOREST_TEXT))
            h += [H(f"Yes ->  {st.yes.text}"), H(f"No  ->  {st.no.text}")]
        elif w.broken_step():
            bs = w.broken_step()
            h += [H(f"STEP {bs.n}   (didn't convert cleanly)", theme.AMBER, True), body_html(bs.raw),
                  H(f"This step's question or answers were lost in conversion, so the deck won't answer it. Read step "
                    f"{bs.n} on the manual page ({ch.source}), do the check, then press G and type the step the manual "
                    "sends you to (M shows the full text).", theme.AMBER)]
        elif w.result:
            kind = w.result.kind
            head = {"action": "THE MANUAL SAYS", "other_code": "THE MANUAL SAYS: CHECK THE OTHER CODE(S) FIRST",
                    "intermittent": "NOTHING FAULTY RIGHT NOW (intermittent)", "end": "END OF CHART"}[kind]
            h += [H(head, theme.AMBER if kind == "action" else theme.FOREST_TEXT, True), H(w.result.text)]
            if kind == "action":
                h.append(H("Press J to make this a repair (manual procedure, must-be-new parts), then add it to the job.",
                           theme.FOREST_TEXT))
            if w.result.step:
                h.append(H(f"Then the chart continues at step {w.result.step}: press B and answer again after the repair.",
                           theme.MUTED))
        self.walk_view.setHtml("".join(h))
        self.walk_view.verticalScrollBar().setValue(self.walk_view.verticalScrollBar().maximum())

    def _after(self):
        self.d.save_walk(self.ch, self.w)
        self.draw_walk()
        cur = self.chart_list.currentRow()
        self.fill_charts()
        self.chart_list.setCurrentRow(cur)

    def answer(self, ans):
        if self.w and self.w.step():
            self.w.answer(ans)
            self._after()

    def measure(self):
        if not (self.w and self.w.step()):
            return
        if not self.w.step().limit:
            return info(self, "This check has no single limit to compare a reading with: answer Yes or No.")
        ans, why = self.w.measure(self.reading.text())
        self.reading.clear()
        if not ans:
            return info(self, why)
        self._after()

    def undo(self):
        if self.w:
            self.w.undo()
            self._after()

    def jump(self):
        if not self.w:
            return
        n, ok = QInputDialog.getInt(self, "Go to step", "Step number (your call; it's noted on the job):", 1, 1, 999)
        if ok:
            if not self.w.jump(n):
                return info(self, f"There's no step {n}.")
            self._after()

    def chart_pages(self):
        ch = self.ch
        if not ch:
            return
        h = [H(ch.title, bold=True), src(ch.source)]
        if ch.problems:
            h.append(H("This chart didn't convert cleanly, so it can't be walked step by step here: "
                       + "; ".join(ch.problems[:4]) + ". Follow it from the manual text below or the printed page. "
                       "J makes a repair in your own words.", theme.AMBER))
        for s in ch.sections:
            h += [src(f"— {s.source} —"), body_html(render(s.body))]
        self.walk_view.setHtml("".join(h))

    def make_repair(self):
        if not self.ch:
            return
        if self.w and self.w.result:
            if self.w.result.kind == "other_code":
                return info(self, "The manual says to diagnose the other code(s) first: open them from the list.")
            rep = self.d.repair_from_walk(self.ch, self.w)
        else:
            t, ok = QInputDialog.getText(self, "Repair", "What's the repair (your words)?")
            if not ok or not t.strip():
                return
            rep = self.d.repair_from_text(t.strip(), f"{self.ch.source}: {self.ch.title} (read from the manual text)")
        self.d.add_repair(rep)
        self.fill_repairs()
        self.tabs.setCurrentIndex(4)
        if not rep.procedures:
            self.attach_procedure()

    def _build_notes(self):
        w = QWidget()
        v = QVBoxLayout(w)
        self.note_kind = QComboBox()
        for k, text in (("history", "Recent work done on the car"), ("reused", "A part that was reused"),
                        ("hypothesis", "Your theory of the cause"), ("note", "Anything else")):
            self.note_kind.addItem(text, k)
        self.note_text = QLineEdit()
        self.note_text.setPlaceholderText("e.g. reused exhaust gasket, new spark plugs last week")
        self.note_text.returnPressed.connect(self.add_note)
        v.addWidget(row(self.note_kind, self.note_text, button("Add note", self.add_note, primary=True)))
        split = QSplitter()
        self.note_list = QListWidget()
        self.note_list.currentRowChanged.connect(self.show_note)
        self.note_view = QTextBrowser()
        split.addWidget(self.note_list)
        split.addWidget(self.note_view)
        split.setSizes([360, 760])
        v.addWidget(split, 1)
        v.addWidget(row(button("Test as your theory", self.note_theory), button("Make repair", self.note_repair),
                        button("Delete note", self.del_note), None))
        self.tabs.addTab(w, "4 Notes + theories")

    def fill_notes(self):
        self.note_list.clear()
        for n in (self.d.case.notes if self.d else []):
            self.note_list.addItem(f"{KIND_LABEL.get(n.kind, n.kind)}: {n.text}")
        self.note_view.setHtml("")

    def add_note(self):
        t = self.note_text.text().strip()
        if t and self.need():
            self.d.add_note(t, self.note_kind.currentData())
            self.note_text.clear()
            self.fill_notes()
            self.note_list.setCurrentRow(self.note_list.count() - 1)

    def _note(self):
        r = self.note_list.currentRow()
        return self.d.case.notes[r] if self.d and 0 <= r < len(self.d.case.notes) else None

    def show_note(self, *_):
        n = self._note()
        if not n:
            return
        h = [H(f"{KIND_LABEL.get(n.kind, n.kind)}: {n.text}", bold=True)]
        if n.kind in ("reused", "history") and self.d.veh:
            hits = self.d.reuse_check(n.text)
            if hits:
                h.append(H("Where the manual says to use a new one:", theme.AMBER, True))
                for sec, said in hits:
                    h.append(H(f"  {R.topic_name(sec)}"))
                    h.append(src(f"  {sec.source}"))
                    h += [H(f'     "{x}"') for x in said]
                h.append(H("The manual only says to replace it; it doesn't say what happens if you don't. If you "
                           "suspect it, test it as your theory.", theme.MUTED))
            else:
                h.append(H("The manual's procedures for that don't mention replacing it with a new one (try the "
                           "manual's part name).", theme.MUTED))
        if n.kind == "hypothesis":
            h.append(H("Your call, not the manual's. Check it with the manual's inspection for the part, and keep the "
                       "factory chart open: its own steps may already cover it.", theme.MUTED))
        self.note_view.setHtml("".join(h))

    def note_theory(self):
        n = self._note()
        if n:
            t, ok = QInputDialog.getText(self, "Your theory", "Theory:", text=f"{n.text} is causing the fault")
            if ok and t.strip():
                self.d.add_note(t.strip(), "hypothesis")
                self.fill_notes()

    def note_repair(self):
        n = self._note()
        if n and self.need():
            self.d.add_repair(self.d.repair_from_text(n.text, f"your call: {KIND_LABEL.get(n.kind, n.kind).lower()} '{n.text}'"))
            self.fill_repairs()
            self.tabs.setCurrentIndex(4)
            self.attach_procedure()

    def del_note(self):
        r = self.note_list.currentRow()
        if self.d and 0 <= r < len(self.d.case.notes) and confirm(self, "Delete this note?"):
            self.d.case.notes.pop(r)
            self.d.save()
            self.fill_notes()

    def _build_repairs(self):
        w = QWidget()
        v = QVBoxLayout(w)
        split = QSplitter()
        self.rep_list = QListWidget()
        self.rep_list.currentRowChanged.connect(self.show_repair)
        self.rep_view = QTextBrowser()
        split.addWidget(self.rep_list)
        split.addWidget(self.rep_view)
        split.setSizes([360, 760])
        v.addWidget(split, 1)
        v.addWidget(row(button("Attach manual procedure", self.attach_procedure),
                        button("Add to job (must-be-new parts)", self.repair_to_job, primary=True),
                        button("Remove repair", self.del_repair), None))
        v.addWidget(label("Book hours and part numbers: open the job and use 'CHARM book time + parts'. Must-be-new "
                          "parts go on the job as $0 part lines with their page, to price.", "muted"))
        self.tabs.addTab(w, "5 Repairs")

    def fill_repairs(self):
        self.rep_list.clear()
        for j in (self.d.case.jobs if self.d else []):
            self.rep_list.addItem(f"{j.title}   ({len(j.procedures)} manual procedure{'s' if len(j.procedures) != 1 else ''})")
        self.rep_view.setHtml("")

    def _rep(self):
        r = self.rep_list.currentRow()
        return self.d.case.jobs[r] if self.d and 0 <= r < len(self.d.case.jobs) else None

    def show_repair(self, *_):
        j = self._rep()
        if not j:
            return
        h = [H(j.title, bold=True), H(j.reason, theme.MUTED)]
        if not j.procedures:
            h.append(H("No manual procedure attached yet.", theme.AMBER))
        for sid in j.procedures:
            for s in self.d.kb.topic_sections(sid):
                h += [H(s.title, bold=True), src(s.source)]
                new = R.must_be_new(s)
                if new:
                    h.append(H("must be new: " + " / ".join(new), theme.AMBER))
                for what, val in R.torque_lines(s):
                    h.append(H(f"torque  {val}   {what[:90]}", theme.FOREST_TEXT))
                h.append(body_html(render(s.body)))
        self.rep_view.setHtml("".join(h))

    def attach_procedure(self):
        j = self._rep() or (self.d.case.jobs[-1] if self.d and self.d.case.jobs else None)
        if not j or not self.need():
            return
        text = j.title
        while True:
            cands = R.procedure_candidates(self.d.kb, self.d.veh, text, limit=14)
            items = [f"{R.topic_name(s)}   ({s.source})" for s in cands] + ["Search with other words..."]
            pick, ok = QInputDialog.getItem(self, "Attach manual procedure", f"Procedures for '{text}':", items, 0, False)
            if not ok:
                return
            if pick == items[-1]:
                text, ok = QInputDialog.getText(self, "Search", "The manual's words for the job:", text=text)
                if not ok or not text.strip():
                    return
                continue
            sec = cands[items.index(pick)]
            if sec.id not in j.procedures:
                j.procedures.append(sec.id)
            self.d.save()
            r = self.d.case.jobs.index(j)
            self.fill_repairs()
            self.rep_list.setCurrentRow(r)
            return

    def repair_to_job(self):
        j = self._rep()
        if not j:
            return error(self, "Select a repair.")
        lines = self.db.lines(self.d.job_id)
        have = {ln["description"] for ln in lines}
        new = [ln for ln in self.d.office_lines(j) if ln["description"] not in have]
        self.db.set_lines(self.d.job_id, [{k: ln[k] for k in ("kind", "description", "qty", "unit_price", "taxable")}
                                          for ln in lines] + new)
        job = self.db.get("job", self.d.job_id)
        line = f"Repair: {j.title} ({j.reason})"
        if line not in (job.get("findings") or ""):
            self.db.update("job", self.d.job_id, findings=((job.get("findings") or "").strip() + "\n" + line).strip())
        info(self, f"Added to the job: {len(new)} must-be-new part line(s) and the repair in Findings. Open the job "
                   "for CHARM book time and prices.")

    def del_repair(self):
        r = self.rep_list.currentRow()
        if self.d and 0 <= r < len(self.d.case.jobs) and confirm(self, "Remove this repair from the diagnosis?"):
            self.d.case.jobs.pop(r)
            self.d.save()
            self.fill_repairs()

    def _build_search(self):
        w = QWidget()
        v = QVBoxLayout(w)
        self.q = QLineEdit()
        self.q.setPlaceholderText("search this car's factory manual and CHARM (e.g. front exhaust pipe torque)")
        self.q.returnPressed.connect(self.search)
        v.addWidget(row(self.q, button("Search", self.search, primary=True)))
        split = QSplitter()
        self.hits = QListWidget()
        self.hits.currentRowChanged.connect(self.show_hit)
        self.hit_view = QTextBrowser()
        split.addWidget(self.hits)
        split.addWidget(self.hit_view)
        split.setSizes([420, 700])
        v.addWidget(split, 1)
        self.tabs.addTab(w, "6 Search manual")
        self._hits = []

    def search(self):
        t = self.q.text().strip()
        if not t or not self.need():
            return
        self._hits = self.d.kb.search(self.d.veh, t, limit=30) or self.d.kb.search(self.d.veh, t, limit=30, any_word=True)
        self.hits.clear()
        for s in self._hits:
            self.hits.addItem(short(s))
        if not self._hits:
            self.hit_view.setHtml(H("Nothing found: try the manual's words.", theme.MUTED))

    def show_hit(self, r):
        if not 0 <= r < len(self._hits):
            return
        s = self._hits[r]
        h = [H(s.path, bold=True), src(s.source)]
        for what, val in R.torque_lines(s):
            h.append(H(f"torque  {val}   {what[:90]}", theme.FOREST_TEXT))
        h.append(body_html(render(s.body)))
        self.hit_view.setHtml("".join(h))

    def _build_print(self):
        w = QWidget()
        v = QVBoxLayout(w)
        v.addWidget(label("One printable page: the customer's report, codes, the chart trail (how each answer was "
                          "decided), your notes, the job's lines as the quote, the parts list, and the factory repair "
                          "steps with must-be-new lines and torque values. Saved in the client's folder.", "muted"))
        v.addWidget(row(button("Make work order", self.work_order, primary=True), None))
        v.addStretch(1)
        self.tabs.addTab(w, "7 Work order")

    def work_order(self):
        if not self.need():
            return
        job = self.db.get("job", self.d.job_id)
        client = self.db.get("client", job["client_id"]) if job.get("client_id") else None
        self.d.case.customer = (client or {}).get("name", "")
        lines = self.db.lines(self.d.job_id)
        sub, tax, total = self.db.totals(lines, self.db.fnum("tax_rate"))
        billing = {"lines": lines, "subtotal": sub, "tax": tax, "total": total,
                   "tax_label": self.db.setting("tax_label") or "Tax"}
        out = self.db.client_dir(job["client_id"]) if job.get("client_id") else os.path.join(dbm.DATA_DIR, "workorders")
        path = self.d.work_order(out, billing=billing)
        self.db.add_document(path, kind="workorder", title=f"Work order: {job['title']}",
                             client_id=job.get("client_id"), vehicle_id=job.get("vehicle_id"), job_id=job["id"])
        try:
            docs.open_file(path)
        except Exception as e:  # noqa: BLE001
            info(self, f"Saved {path} (could not open it: {e})")


def QWidgetLabel(text):
    return label(text)
