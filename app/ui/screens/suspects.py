"""Screen 4, SUSPECTS: the model ranks causes freely from all the evidence, one tab per suspect
with its reasoning, its sources (coloured and checked in Python) and tests to verify it. The mechanic ticks each
confirmed / ruled out / not tested, types what he measured, and submits; the ticked ones become the repair plan.
Logic and prompts: app/workflow.py."""
import html
import json
import re

import answer_check
import faithfulness
import sanity_check
import verdict_steps
import theme as T
import workflow
from PyQt6.QtCore import Qt, QThread, QTimer, pyqtSignal
from PyQt6.QtGui import QKeySequence, QShortcut, QTextCursor
from PyQt6.QtWidgets import (
    QButtonGroup, QCheckBox, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QPushButton, QRadioButton, QTabWidget, QTextEdit,
    QVBoxLayout, QWidget)
from ui_fit import ReflowRow
from ui.config import CFG
from ui.context import PAGE, case_context, ctx_factor
from ui.widgets import BUSY

MARK = {"confirmed": " ✓", "ruled out": " ✗", "not tested": ""}


def owner_tests_block(r, text, codes, cap):
    """[OWNER TESTS]: tests owners of this make ran or were told to run for the same code / symptoms, each with the
    tool, the result, how close the car is, and its link (forum thread, or video at the right second)."""
    path = getattr(r, "kb_path", None)
    if not path or cap < 300:
        return ""
    try:
        import community_ref
        c = community_ref.community(path, code=codes[0] if codes else None, text=text, model=getattr(r, "model", None),
                                    year=getattr(r, "year", None), embed=None, top=6)
    except Exception as e:
        print(f"owner tests skipped: {e}")
        return ""
    lines = ["[OWNER TESTS: what owners did to find the fault; each line says whose car and gives its link]"]
    for t in c.get("tests", []):
        if not t.get("test") or not t.get("url"):
            continue
        lines.append(f"- {t['test']}" + (f" (tool: {t['tool']})" if t.get("tool") else "")
                     + (f" -> {t['result']}" if t.get("result") else "")
                     + f" [{t['status'] or 'mentioned'}; {t['car_match']}] {t['url']}")
    for v in c.get("videos", []):
        lines.append(f"- video: {v['title']} ({v['channel']}; {v['car_match']}): {v['fix']} {v['url']}")
    out, used = [], 0
    for ln in lines:
        if used + len(ln) + 1 > cap:
            break
        out.append(ln)
        used += len(ln) + 1
    return "\n".join(out) if len(out) > 1 else ""


class SuspectCtxWorker(QThread):
    """The evidence for the suspects prompt, off the UI thread: manual + cards + owner reports (case_context), then
    the owner tests."""
    result = pyqtSignal(str)

    def __init__(self, retriever, text, budget, codes, live, include_cross=True):
        super().__init__()
        self.retriever, self.text, self.budget, self.codes, self.live = retriever, text, budget, codes, live
        self.include_cross = include_cross

    def run(self):
        ctx = ""
        try:
            ctx = case_context(self.retriever, self.text, budget=self.budget, scraped=True, dtcs=self.codes,
                               live=self.live, include_cross=self.include_cross)
            tests = owner_tests_block(self.retriever, self.text, self.codes, self.budget // 4)
            ctx = workflow.neutral_headers("\n\n".join(x for x in (ctx, tests) if x))
        except Exception as e:
            print(f"suspects lookup failed: {e}")
        self.result.emit(ctx)


class SuspectsScreen:
    def _suspects_view(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        row = ReflowRow()
        self.b_suspects = b = QPushButton("FIND SUSPECTS (all evidence, ranked)")
        b.setStyleSheet(f"background-color: {T.AMBER}; color: {T.BG};")
        b.setToolTip("The deep model ranks the likely causes from everything: manual, cards, owner reports for this "
                     "model, what was confirmed across other makes, the readings and physics. Not a final diagnosis: "
                     "you test and tick.")
        b.clicked.connect(lambda: self.act_suspects())
        row.add(b)
        b = QPushButton("RE-RANK WITH WHAT I MEASURED")
        b.setToolTip("Keeps every suspect alive that you haven't ruled out, and re-ranks them with your ticks and "
                     "measurements so far (a partial clue is enough). Same evidence, so the PC answers faster.")
        b.clicked.connect(lambda: self.act_suspects(rerank=True))
        row.add(b)
        b = QPushButton("NONE OF THESE: FIND OTHERS")
        b.setToolTip("Keeps what you ticked and measured, and asks for other causes. Ruled-out ones are not listed again.")
        b.clicked.connect(lambda: self.act_suspects(none_of=True))
        row.add(b)
        b = QPushButton("SUBMIT CONFIRMED → REPAIR PLAN  (Ctrl+Enter)")
        b.setStyleSheet(f"background-color: {T.FOREST}; color: {T.TEXT};")
        b.clicked.connect(self.act_suspects_submit)
        row.add(b)
        self.chk_harder_s = QCheckBox("THINK HARDER")
        self.chk_harder_s.setToolTip("On the deck: this answer from the deep model (4B, slower) instead of the fast "
                                     "one (1.7B). On the PC it changes nothing.")
        row.add(self.chk_harder_s)
        lay.addWidget(row)
        legend = QLabel(
            f"Each line's source, checked by the deck: <span style='color:{T.OK}'>■ manual</span> &nbsp; "
            f"<span style='color:{T.AMBER}'>■ owner report / across cars</span> &nbsp; "
            f"<span style='color:{T.TEXT}'>■ this car's data</span> &nbsp; "
            f"<span style='color:{T.GREY}'>■ general practice or no source</span> &nbsp; "
            f"<span style='color:{T.RED}'>■ cited source not found</span>"
            " &nbsp; | &nbsp; keys: 1-9 tab, Alt+C confirmed, Alt+R ruled out, Alt+N not tested")
        legend.setWordWrap(True)
        legend.setTextFormat(Qt.TextFormat.RichText)
        lay.addWidget(legend)
        notes_lbl = QLabel("YOUR NOTES FROM CHAT (the model sees these; delete any line that's wrong):")
        notes_lbl.setWordWrap(True)
        lay.addWidget(notes_lbl)
        self.txt_notes = QPlainTextEdit()
        self.txt_notes.setMaximumHeight(80)
        self.txt_notes.setPlaceholderText("What you type in chat shows up here: parts you replaced, things you checked, "
                                          "your theories. You can also type here.")
        lay.addWidget(self.txt_notes)
        self.lbl_first = QLabel("")
        self.lbl_first.setWordWrap(True)
        self.lbl_first.setTextFormat(Qt.TextFormat.RichText)
        self.lbl_first.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.lbl_first.hide()
        lay.addWidget(self.lbl_first)
        self.lbl_cover = QLabel("")
        self.lbl_cover.setWordWrap(True)
        self.lbl_cover.hide()
        lay.addWidget(self.lbl_cover)
        self.tabs_suspects = QTabWidget()
        self.txt_suspects = QTextEdit()
        self.txt_suspects.setReadOnly(True)
        self.tabs_suspects.addTab(self.txt_suspects, "WORKING")
        lay.addWidget(self.tabs_suspects, 1)
        self.suspects = []
        self._suspect_rows = []
        ctx = Qt.ShortcutContext.WidgetWithChildrenShortcut
        for n in range(1, 10):
            for seq in (str(n), f"Alt+{n}"):
                QShortcut(QKeySequence(seq), w, context=ctx, activated=lambda n=n: self._suspect_tab(n))
        for seq, state in (("Alt+C", "confirmed"), ("Alt+R", "ruled out"), ("Alt+N", "not tested")):
            QShortcut(QKeySequence(seq), w, context=ctx, activated=lambda s=state: self._suspect_set(s))
        for seq in ("Ctrl+Return", "Ctrl+Enter"):
            QShortcut(QKeySequence(seq), w, context=ctx, activated=self.act_suspects_submit)
        self.stack.addWidget(w)


    def _suspects_most(self):
        n = int(CFG.get("suspects_max") or 0)
        if n:
            return n
        return 5 if (self.mgr.home and not self.mgr.pc_why) else 3

    def _suspects_wide_ready(self):
        """Called when the automatic wide pass finishes (ui/screens/chat.py)."""
        if not self.suspects:
            self._say(self.txt_suspects, "[✓] The across-all-cars pass is in. FIND SUSPECTS will use it.", T.MUTED)

    def _feedback(self, action):
        """One line in logs/diag_feedback.jsonl for a round the mechanic acted on (workflow.log_feedback)."""
        rnd = getattr(self, "_suspects_round", None)
        if not self.suspects or not rnd:
            return
        workflow.log_feedback(CFG["feedback_log"], {
            "action": action, "vehicle": self.session.get("vehicle"), "visit_id": self.session.get("visit_id"),
            "model": rnd.get("model"), "case": rnd.get("case"), "prompt": rnd.get("prompt"), "raw_output": rnd.get("raw"),
            "first_check": rnd.get("first"),
            "suspects": [{k: x.get(k) for k in ("name", "state", "result", "rests", "checks", "REPAIR", "PARTS")}
                         for x in self.suspects],
            "final_confirmed": [x["name"] for x in self.suspects if x.get("state") == "confirmed"]})

    def act_suspects(self, none_of=False, rerank=False, _waited=0):
        if self._busy():
            return
        if any(x.isRunning() for x in getattr(self, "wide_workers", [])) and _waited < 90:
            if not _waited:
                self.tabs_suspects.setCurrentWidget(self.txt_suspects)
                self._say(self.txt_suspects, "[*] Waiting for the across-all-cars pass to finish, then ranking...", T.MUTED)
            QTimer.singleShot(1000, lambda: self.act_suspects(none_of, rerank, _waited + 1))
            return
        self._collect_ticks()
        if not self.suspects:
            none_of = rerank = False
        self.session.set("chat_notes", self.txt_notes.toPlainText().strip())
        if self.suspects:
            self._feedback("none_of_these" if none_of else "rerank" if rerank else "new_run")
            self.session.set("suspect_results",
                             workflow.merge_results(self.session.get("suspect_results"),
                                                    workflow.results_text(self.suspects)))
        results = self.session.get("suspect_results") or ""
        case = self.session.case_summary(exclude=("suspect_results",))
        flags = self._data_flags()
        dc = sanity_check.block(flags)
        top = f"{dc}\n\n" if dc else ""
        on_pc = self.mgr.home and not self.mgr.pc_why
        self._reset_suspect_tabs()
        self.txt_suspects.clear()
        self.lbl_first.hide()
        self.lbl_cover.hide()
        if dc:
            self._say(self.txt_suspects, dc, T.AMBER)
        stop = verdict_steps.hard_stop(flags) if not results else ""
        if stop and stop == getattr(self, "_stop_shown", None):
            stop = ""
        self._stop_shown = stop or getattr(self, "_stop_shown", None)
        if stop:
            self._say(self.txt_suspects, "[!] The deck's data check stops here before any model time is spent: a "
                      "reading or code in the case can't be right as entered. Fix it on Intake, or press FIND "
                      "SUSPECTS again to run with the data as it is.", T.PYCHECK)
            self._say(self.txt_suspects, stop)
            return
        waiting = any(x.isRunning() for x in getattr(self, "wide_workers", []))
        self._say(self.txt_suspects, "[*] Gathering the evidence: manual pages, cards, owner reports, owner tests"
                  + (" (the across-all-cars pass is still running; this run goes without it)" if waiting else
                     ", across all cars" if self.session.get("wide_evidence") else "") + "...", T.MUTED)
        active_dtcs, q_text = self.session.retrieval_query()
        if not q_text:
            q_text = (self.session.get("intake_summary") or self.session.get("intake_note") or "")[:300]

        def go(ctx):
            self._llm_idle()
            prompt, refs = workflow.suspects_prompt(top, case, ctx, most=self._suspects_most(), results=results,
                                                    none_of=none_of)
            self._suspects_given, self._suspects_refs = prompt, refs
            self._suspects_retry = False
            self._suspects_round = {"case": case, "prompt": prompt, "model": self.mgr.label("deep")}
            self._say(self.txt_suspects, "[*] Ranking the suspects (the model's working shows here as it writes)...",
                      T.MUTED)
            nc = {}
            if CFG.get("suspects_effort"):
                nc["effort"] = CFG["suspects_effort"]
            if CFG.get("suspects_think_budget") is not None:
                nc["think_budget"] = int(CFG["suspects_think_budget"])
            if CFG.get("suspects_seed", 42) is not None:
                nc["seed"] = int(CFG.get("suspects_seed", 42))
            if nc:
                from ui.models import ThinkingDeepModel
                ThinkingDeepModel.NEXT_CALL = nc
            role = "deep" if on_pc else self.answer_role(self.chk_harder_s.isChecked())
            self._run(role, prompt, self.txt_suspects, self._suspects_done, temperature=0.0,
                      max_new_tokens=3000 if on_pc else self.deck_cap(), check=False)

        key = (case, q_text, tuple(active_dtcs))
        if (rerank or none_of) and getattr(self, "_suspects_ctx", (None, ""))[0] == key:
            go(self._suspects_ctx[1])
            return

        def got(ctx):
            self._suspects_ctx = (key, ctx)
            go(ctx)
        w = SuspectCtxWorker(self.retriever, q_text, int(6000 * ctx_factor()), active_dtcs,
                             self.session.get("telemetry") or "",
                             include_cross=not bool(self.session.get("wide_evidence")))
        self.lookups = [x for x in getattr(self, "lookups", []) if x.isRunning()] + [w]
        self.lbl_llm.setText("GATHERING EVIDENCE...")
        self.lbl_llm.setStyleSheet(BUSY)
        w.result.connect(got)
        w.start()

    def _suspects_done(self, text):
        from ui.models import ThinkingDeepModel
        ThinkingDeepModel.NEXT_CALL = {}
        if "[LLM error" in text or text.strip() == "[stopped]":
            return
        found = workflow.parse_suspects(text)
        whole = [x for x in found if x.get("REPAIR")]
        cut = len(found) - len(whole)
        found = whole
        if len(found) < 2 and (cut or not found) and not getattr(self, "_suspects_retry", True):
            self._suspects_retry = True
            self._say(self.txt_suspects, "[!] The suspect list came back empty or cut off (the model used its room "
                      "thinking). Asking once more with a tight thinking limit...", T.AMBER)
            w = self.worker
            on_pc = self.mgr.home and not self.mgr.pc_why
            use_deep = on_pc and CFG.get("home_api") == "llamacpp" and CFG.get("home_llamacpp_think_deep", True)

            def retry():
                if use_deep:
                    nc = {"think_budget": min(1024, int(CFG.get("suspects_think_budget", 12288)))}
                    if CFG.get("suspects_effort"):
                        nc["effort"] = CFG["suspects_effort"]
                    if CFG.get("suspects_seed", 42) is not None:
                        nc["seed"] = int(CFG.get("suspects_seed", 42))
                    ThinkingDeepModel.NEXT_CALL = nc
                role = "deep" if on_pc else self.answer_role(self.chk_harder_s.isChecked())
                self._run(role, self._suspects_given, self.txt_suspects,
                          self._suspects_done, temperature=0.0, max_new_tokens=3000 if on_pc else self.deck_cap(),
                          check=False)

            self._after_thread(w, retry)
            return
        if not found:
            self._say(self.txt_suspects, "[!] The model didn't use the suspects format, so there are no tabs. Its text "
                      "is above; run FIND SUSPECTS again.", T.AMBER)
            return
        if cut:
            self._say(self.txt_suspects, f"[!] The answer was cut off: {len(found)} complete suspect(s) kept, the "
                      "unfinished one dropped. RE-RANK or FIND SUSPECTS runs it again.", T.AMBER)
        given, refs = getattr(self, "_suspects_given", ""), getattr(self, "_suspects_refs", {})
        colours = {k: getattr(T, k) for k in ("OK", "AMBER", "TEXT", "GREY", "RED")}
        case = {k: self.session.get(k) for k in ("ruled_out", "history", "chat_notes")}
        case["ruled_out"] = "\n".join(x for x in (case["ruled_out"], "\n".join(
            ln for ln in (self.session.get("suspect_results") or "").splitlines() if "RULED OUT" in ln)) if x)
        for s in found:
            body, counts, probs = workflow.coloured(s, given, colours, refs)
            try:
                fp, ok = faithfulness.check(workflow.expand(s["body"], refs), given)
            except Exception as e:
                fp, ok = [f"source check failed: {e}"], {}
            try:
                notes = answer_check.check([dict(s, also=False)], case, self.retriever)
            except Exception:
                notes = []
            s["rests"] = workflow.evidence_line(counts)
            s["html"] = body
            s["checks"] = probs + fp + [re.sub(r"^ISSUE 1\b", "This suspect", n) for n in notes]
            s["values_ok"] = len(ok)
        self.suspects = found
        first = workflow.first_check(text)
        self._first_html = ""
        if first:
            h, _, _ = workflow.checked_line(first, given, refs, colours)
            self._first_html = "<b>FIRST CHECK (splits the top suspects):</b> " + h
        self._suspects_round.update(raw=text, first=first)
        self.session.set("suspects_first", self._first_html)
        self._save_suspects()
        self._build_suspect_tabs()


    def _reset_suspect_tabs(self):
        while self.tabs_suspects.count() > 1:
            self.tabs_suspects.removeTab(0 if self.tabs_suspects.widget(0) is not self.txt_suspects else 1)
        self.tabs_suspects.setTabText(0, "WORKING")
        self._suspect_rows = []

    def _build_suspect_tabs(self):
        self._reset_suspect_tabs()
        first = self.session.get("suspects_first") or ""
        self.lbl_first.setText(first)
        self.lbl_first.setVisible(bool(first))
        self.tabs_suspects.setTabText(0, "FULL TEXT")
        for n, s in enumerate(self.suspects, 1):
            box = QWidget()
            bl = QVBoxLayout(box)
            row = QHBoxLayout()
            grp = QButtonGroup(box)
            radios = {}
            for state, tip in (("not tested", "Alt+N"), ("confirmed", "Alt+C"), ("ruled out", "Alt+R")):
                rb = QRadioButton(state.upper())
                rb.setToolTip(tip)
                rb.setChecked(s.get("state", "not tested") == state)
                rb.toggled.connect(lambda on, i=n - 1, st=state: on and self._suspect_state(i, st))
                grp.addButton(rb)
                row.addWidget(rb)
                radios[state] = rb
            res = QLineEdit(s.get("result", ""))
            res.setPlaceholderText("what you measured or saw (e.g. the reading, the test result)")
            res.textEdited.connect(lambda t, i=n - 1: self._suspect_result(i, t))
            row.addWidget(res, 1)
            bl.addLayout(row)
            t = QTextEdit()
            t.setReadOnly(True)
            bl.addWidget(t, 1)
            self._say(t, f"<b>{n}. {html.escape(s['name'])}</b>", raw=True)
            self._say(t, "Rank rests on: " + (s.get("rests") or "nothing the deck could tie to a source"), T.MUTED)
            self._say(t, s.get("html") or html.escape(s.get("body", "")).replace("\n", "<br>"), raw=True)
            if s.get("checks"):
                self._say(t, "[deck check] verify before trusting:\n" + "\n".join("  • " + c for c in s["checks"]),
                          T.PYCHECK)
            elif s.get("values_ok"):
                self._say(t, f"[deck check] {s['values_ok']} spec/part value(s), all on the pages given.", T.MUTED)
            t.moveCursor(QTextCursor.MoveOperation.Start)
            self.tabs_suspects.insertTab(n - 1, box, "")
            self._suspect_rows.append((radios, res))
            self._suspect_title(n - 1)
        self.tabs_suspects.setCurrentIndex(0)
        self._coverage_refresh()

    def _coverage(self):
        return workflow.coverage_text(workflow.case_items(self.session.get("dtcs"), self.session.get("symptoms")),
                                      self.suspects)

    def _coverage_refresh(self):
        """Under FIRST CHECK: what the confirmed suspects leave unexplained (a second fault shows up here)."""
        text = self._coverage()
        self.lbl_cover.setText(text)
        self.lbl_cover.setStyleSheet(f"color: {T.AMBER if 'NOT yet' in text else T.OK};")
        self.lbl_cover.setVisible(bool(text))

    def _suspect_title(self, i):
        s = self.suspects[i]
        self.tabs_suspects.setTabText(i, f"{i + 1}. {s['name'][:26]}{MARK.get(s.get('state'), '')}")

    def _suspect_state(self, i, state):
        if i < len(self.suspects):
            self.suspects[i]["state"] = state
            self._suspect_title(i)
            self._save_suspects()
            self._coverage_refresh()

    def _suspect_result(self, i, text):
        if i < len(self.suspects):
            self.suspects[i]["result"] = text.strip()

    def _suspect_tab(self, n):
        if n <= len(self.suspects):
            self.tabs_suspects.setCurrentIndex(n - 1)

    def _suspect_set(self, state):
        i = self.tabs_suspects.currentIndex()
        if i < len(self._suspect_rows):
            self._suspect_rows[i][0][state].setChecked(True)

    def _collect_ticks(self):
        for i, (_, res) in enumerate(self._suspect_rows):
            if i < len(self.suspects):
                self.suspects[i]["result"] = res.text().strip()
        if self.suspects:
            self._save_suspects()

    def _save_suspects(self):
        self.session.set("suspects_json", json.dumps(self.suspects))

    def _load_suspects(self):
        """Saved suspects back on screen (app start, or a past visit opened)."""
        try:
            saved = json.loads(self.session.get("suspects_json") or "[]")
        except ValueError:
            saved = []
        if saved == self.suspects and (not saved or self.tabs_suspects.count() > 1):
            return
        self.suspects = saved
        if saved:
            self._build_suspect_tabs()
        else:
            self._reset_suspect_tabs()


    def act_suspects_submit(self):
        self._collect_ticks()
        confirmed = [s for s in self.suspects if s.get("state") == "confirmed"]
        if not confirmed:
            self.tabs_suspects.setCurrentWidget(self.txt_suspects)
            self._say(self.txt_suspects, "[!] Nothing is ticked CONFIRMED yet. Tick the suspect(s) your tests proved, "
                      "or press NONE OF THESE to rerun with what you measured.", T.AMBER)
            return
        self._feedback("submit")
        self.session.set("suspect_results", workflow.merge_results(self.session.get("suspect_results"),
                                                                   workflow.results_text(self.suspects)))
        self._file_visit()
        self.switch(PAGE["verdict"])
        self.act_repair_plan()
