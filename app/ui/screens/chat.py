"""Screen 3, Brainstorm / chat: chat, debate, chart reads."""
import charm_pics
import json
import os
import re
import sqlite3
import theme as T
import time
from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QLabel, QCheckBox, QHBoxLayout, QLineEdit, QPushButton, QTextEdit, QVBoxLayout, QWidget
from ui_fit import ReflowRow
from ui.config import CFG
from ui import prompts
from ui.context import PAGE, focus_specs, fsm_hits, squeeze
from ui.workers import ChartWorker, WideWorker


_QUESTION_START = re.compile(
    r"^(?:(?:should|could|would|can|will|do)\s+(?:i|you|we|it|this|that|there|the|a|an)\b"
    r"|(?:does|is|are)\s+(?:it|this|that|there|the|a|an|my)\b"
    r"|(?:why|how)\s+(?:is|are|was|were|do|does|did|can|could|should|would|to)\b)",
    re.I,
)


def declarative_notes(msg):
    """Keep only non-question sentences from a chat turn so questions never get logged as repairs."""
    kept = []
    for s in re.split(r"(?<=[.!?])\s+|\n+", " ".join((msg or "").split())):
        s = s.strip()
        if not s or s.endswith("?") or _QUESTION_START.match(s):
            continue
        kept.append(s)
    return " ".join(kept)


class ChatScreen:
    def _chat_view(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        self.txt_chat = QTextEdit()
        self.txt_chat.setReadOnly(True)
        lay.addWidget(self.txt_chat)
        self.lbl_wide = QLabel("")
        self.lbl_wide.setStyleSheet(f"color: {T.AMBER};")
        self.lbl_wide.hide()
        lay.addWidget(self.lbl_wide)
        row = QHBoxLayout()
        self.in_chat = QLineEdit()
        self.in_chat.setPlaceholderText("Ask about the case (it already knows the Intake). /torque <part> and /fsm <words> "
                                        "still work typed")
        self.in_chat.returnPressed.connect(self.act_chat)
        b = QPushButton("SEND")
        b.clicked.connect(self.act_chat)
        row.addWidget(self.in_chat)
        row.addWidget(b)
        self.chk_harder_c = QCheckBox("THINK HARDER")
        self.chk_harder_c.setToolTip("On the deck: chat and debate answers from the deep model (4B, slower) instead of "
                                     "the fast one (1.7B) while ticked. On the PC it changes nothing.")
        row.addWidget(self.chk_harder_c)
        lay.addLayout(row)
        acts = ReflowRow()
        for label, tip, fn in [
            ("COMMON ISSUES", "What this model is known for and at what mileage (NHTSA, recalls, TSBs, forums). "
             "Good for a pre-purchase call", lambda: self._chat_cmd("/common")),
            ("CHARTS", "The manual's diagnostic chart pictures for the case's codes (or codes typed above), read "
             "step by step by the PC's vision model", lambda: self._chat_cmd("/chart")),
            ("WIDE", "Across all cars: what owners of every make confirmed fixed the same code meaning (or the same "
             "symptoms and readings). Runs once; chat, debate, wildcard and the verdict then reason wide, then narrow",
             lambda: self._chat_cmd("/wide")),
            ("DEBATE", "Weighs the competing explanations for the case, or for the question typed above (or end your "
             "text with /debate): evidence for and against each, and the test that settles it",
             lambda: self._chat_cmd("/debate")),
            ("SAVE DEBATE", "Add the last debate to the case, so the verdict sees it", lambda: self._chat_cmd("/save")),
            ("WILDCARD", "Dr. House: 5 unlikely but possible causes", lambda: self._chat_cmd("/wildcard")),
            ("SAVE WILDCARD", "Add the last wildcard ideas to the case, marked as long shots",
             lambda: self._chat_cmd("/savewild")),
            ("CLEAR", "Clear the chat and start it over with the case", self.act_chat_clear),
        ]:
            btn = QPushButton(label)
            btn.setToolTip(tip)
            btn.clicked.connect(fn)
            acts.add(btn)
        lay.addWidget(acts)
        self.stack.addWidget(w)

    def _chat_cmd(self, cmd):
        arg = self.in_chat.text().strip()
        if cmd in ("/torque", "/fsm") and not arg:
            self._say(self.txt_chat, f"Type a part or words first, then tap {'TORQUE' if cmd == '/torque' else 'MANUAL'}.",
                      T.AMBER)
            return
        self.in_chat.setText(f"{cmd} {arg}".strip())
        self.act_chat()

    CHAT_NOTES_MAX = 4000

    def _note_chat(self, msg):
        """Log declarative mechanic statements on the case's notes list (skipping questions)."""
        line = declarative_notes(msg)
        if not line:
            return
        if self._deck_wrote(line):
            self._say(self.txt_chat, "  [note] not added to your notes: it repeats text the deck wrote (a model's idea, "
                      "not something you saw or did)", T.MUTED)
            return
        notes = (self.session.get("chat_notes") or "") + "\n- " + line
        self.session.set("chat_notes", notes.strip()[-self.CHAT_NOTES_MAX:])

    def _deck_wrote(self, line):
        """True when a chat line is (mostly) text the deck itself wrote: a model answer, a saved debate or wildcard,
        a verdict or the across-cars block, pasted or sent back into chat."""
        norm = " ".join(line.lower().split())
        if len(norm) < 40:
            return False
        probe = norm[:120]
        shown = self.txt_chat.toPlainText()
        cut = shown.rfind(line[:60])
        sources = [shown[:cut] if cut >= 0 else shown] + [a for _, a in getattr(self, "chat_hist", [])]
        sources += [getattr(self, "last_wildcard", "") or "", getattr(self, "last_debate", "") or ""]
        sources += [self.session.get(k) or "" for k in ("saved_wildcard", "saved_debate", "final_verdict",
                                                          "wide_evidence", "suspects_json", "earlier_visits")]
        return any(probe in " ".join(src.lower().split()) for src in sources if src)

    def act_chat_clear(self, keep_screen=False):
        if not keep_screen:
            self.txt_chat.clear()
        self.chat_started = False
        self.chat_hist = []

    def act_chat(self):
        msg = self.in_chat.text().strip()
        if not msg or self._busy():
            return
        self.in_chat.clear()
        self._say(self.txt_chat, msg, T.FOREST_TEXT, who="You")

        low = msg.lower()
        m = re.match(r"(?s)(.*\S)\s+(/debate|/wildcard)$", msg.strip(), re.I)
        if m and not m.group(1).startswith("/"):
            self._note_chat(m.group(1))
            msg = f"{m.group(2).lower()} {m.group(1)}"
            low = msg.lower()
        bare = {"/torque": "/torque <part>", "/spec": "/spec <part>", "/fsm": "/fsm <words>",
                "/part": "/part <name or OEM number>", "/q": "/q <question>", "/question": "/question <question>",
                "/fluids": "/fluids <system, e.g. engine oil>", "/fluid": "/fluid <system>"}
        if low in bare:
            self._say(self.txt_chat, f"  usage: {bare[low]}", T.AMBER)
            return
        if low.startswith(("/fluids ", "/fluid ")):
            hits = fsm_hits(self.retriever, msg.split(" ", 1)[1] + " fluid capacity specification", k=2, chars=700)
            if hits:
                self._say_hits(self.txt_chat, hits)
            else:
                self._say(self.txt_chat, "  no manual match")
            return
        if low.startswith(("/torque ", "/spec ")):
            term = re.sub(r"\b(bolts?|nuts?|torque|specs?|for|the)\b", " ", msg.split(" ", 1)[1], flags=re.I)
            term = term.strip() or msg.split(" ", 1)[1]
            rows = focus_specs(term, self.retriever.specs(term, limit=30))[:10] or self.retriever.specs(term)
            self._say(self.txt_chat, "\n".join("  • " + r for r in rows) or "  no spec found", T.OK)
            return
        if low.startswith("/fsm "):
            hits = fsm_hits(self.retriever, msg.split(" ", 1)[1], k=3, chars=700)
            if hits:
                self._say_hits(self.txt_chat, hits)
            else:
                self._say(self.txt_chat, "  no manual match")
            return
        if low.startswith("/part "):
            self._say(self.txt_chat, self.part_text(msg.split(" ", 1)[1].strip()), T.OK)
            return
        if low == "/wide":
            self.act_wide()
            return
        if low == "/wide clear":
            self.session.set("wide_evidence", "")
            self._say(self.txt_chat, "  [✓] wide evidence removed from the case", T.OK)
            return
        if low == "/debate" or low.startswith("/debate "):
            self.act_debate(msg[len("/debate"):].strip())
            return
        if low == "/save":
            if not self.last_debate:
                self._say(self.txt_chat, "  nothing to save: run DEBATE first", T.AMBER)
            else:
                self.session.set("saved_debate", self.last_debate)
                self._say(self.txt_chat, "  [✓] debate saved to the case; the verdict will see it", T.OK)
            return
        if low == "/savewild":
            if not getattr(self, "last_wildcard", ""):
                self._say(self.txt_chat, "  nothing to save: run WILDCARD first", T.AMBER)
            else:
                self.session.set("saved_wildcard", self.last_wildcard)
                self._say(self.txt_chat, "  [✓] wildcard ideas saved to the case as long shots; the verdict will "
                          "weigh them", T.OK)
            return
        if low in ("/chart", "/charts") or low.startswith(("/chart ", "/charts ")):
            self.act_charts(msg.split(" ", 1)[1] if " " in msg else "")
            return
        if low.startswith(("/maintenance", "/maint", "/addmaint")):
            if "severe" in low:
                self.cmb_maint_kind.setCurrentIndex(1)
            self.switch(PAGE["maint"])
            return
        if low == "/common" or low.startswith("/common "):
            self.act_common()
            return
        if low == "/wildcard" or low.startswith("/wildcard "):
            self.act_wildcard(msg[len("/wildcard"):].strip())
            return
        if low.startswith(("/question ", "/q ")):
            q = msg.split(" ", 1)[1]
            self._say(self.txt_chat, "", T.FOREST_TEXT, who="Deck")
            self._run("fast", prompts.quick_question_prompt(q), self.txt_chat,
                      lambda t: None, keep_history=False, check=False)
            return
        if low.startswith("/"):
            self._say(self.txt_chat, "  commands: /maintenance (opens the MAINTENANCE screen), /chart [codes], /common, /torque <part>, /fsm <words>, /fluids <system>, /part <name or number>, /debate [q] (or end your text with /debate), /save, /wildcard [q], /savewild, /wide (across all cars; /wide clear), /q <text>",
                      T.AMBER)
            return

        self.session.log("user", msg)
        self._record("chat", sender="user", message=msg)
        self._note_chat(msg)
        if not self.chat_started:
            self.chat_hist = []
            self.chat_started = True
        recent = " ".join(u for u, _ in self.chat_hist[-2:])

        def go(ctx):
            hist, used = [], 0
            for u, d in reversed(self.chat_hist):
                turn = f"Mechanic: {u}\nYou: {d}"
                if used + len(turn) > 1600:
                    break
                hist.insert(0, turn)
                used += len(turn)
            dc = self._data_check()
            if dc and dc != getattr(self, "_shown_dc", ""):
                self._shown_dc = dc
                self._say(self.txt_chat, dc, T.AMBER)
            prompt = prompts.chat_prompt(self.session.case_summary(), ctx, msg, hist_lines=hist, dc=dc)
            role = "deep" if CFG.get("chat_model", "fast") == "deep" and "deep" not in CFG.get("stand_in", {}) else "fast"
            if self.mgr.home and not self.mgr.pc_why:
                role = "fast"
            else:
                role = self.answer_role(self.chk_harder_c.isChecked())

            def done(t):
                self.session.log(role, t)
                self._record("chat", sender=role, message=t)
                if "[LLM error" not in t:
                    self.chat_hist.append((msg, t.strip()[:600]))

            self._say(self.txt_chat, "", T.FOREST_TEXT, who="Deck")
            self._run(role, prompt, self.txt_chat, done, keep_history=False,
                      max_new_tokens=480 if self.on_pc() else self.deck_cap())

        active_dtcs, q_text = self.session.retrieval_query(f"{recent} {msg}".strip())
        self._lookup(q_text, 5000, go, scraped=True, verified_only=True, dtcs=active_dtcs)

    def _say_free(self, text, color, who=None):
        """Chat output that isn't an answer (the across-cars scan) waits while an answer is streaming, so it is never
        printed in the middle of one."""
        held = self.__dict__.setdefault("_held_chat", [])
        held.append((text, color, who))
        if len(held) == 1:
            self._flush_held()

    def _flush_held(self):
        w = getattr(self, "worker", None)
        if w is not None and w.isRunning() and w is not getattr(self, "_brief_worker", None):
            QTimer.singleShot(400, self._flush_held)
            return
        held, self._held_chat = self.__dict__.get("_held_chat", []), []
        for text, color, who in held:
            if who:
                self._say(self.txt_chat, text, color, who=who)
            else:
                self._say(self.txt_chat, text, color)

    def act_wide(self):
        """/wide: run the cross-make pass again by hand (it also runs by itself when the case is saved)."""
        active_dtcs, q_text = self.session.retrieval_query()
        if not (active_dtcs or q_text or self.session.get("telemetry")):
            self._say(self.txt_chat, "  /wide needs codes, symptoms or live data in the case first.", T.AMBER)
            return
        self._wide_start(auto=False)

    def _wide_start(self, auto):
        """One cross-make pass (app/cross_make.py) off the UI thread. Its scan shows here live, make by make; the
        result is kept with the case (wide_evidence), so chat, /debate, /wildcard, Suspects and the repair plan reason
        from it (wide, then narrow). Then, when the model is free, a short field brief is streamed from it."""
        active_dtcs, q_text = self.session.retrieval_query()
        gen = self._wide_gen = getattr(self, "_wide_gen", 0) + 1
        self._say_free(("  [*] Case saved: looking" if auto else "  [*] Looking")
                       + " across every make's owner reports for the same code meaning / symptoms...", T.MUTED)
        w = WideWorker(self.retriever, active_dtcs, q_text, self.session.get("telemetry") or "",
                       compact=not (self.mgr.home and not self.mgr.pc_why))
        self.wide_workers = [x for x in getattr(self, "wide_workers", []) if x.isRunning()] + [w]
        self.wide_worker = w
        scan = []

        t0 = time.time()
        self.lbl_wide.setText("ACROSS ALL CARS: scanning every make's owner reports...")
        self.lbl_wide.show()

        def progress(make, n):
            if gen == self._wide_gen:
                scan.append(n)
                self.lbl_wide.setText(f"ACROSS ALL CARS: {len(scan)} makes scanned, {sum(scan)} matching threads so far "
                                      f"(last: {make}, {n}) · {time.time() - t0:.0f} s · chat still works meanwhile")

        def done(text):
            if gen != self._wide_gen:
                return
            self.lbl_wide.hide()
            if not text:
                self._say_free("  no owner-confirmed fixes found across makes for this case", T.AMBER)
                return
            self.session.set("wide_evidence", text)
            self.last_case = self.session.case_summary()
            self._say_free(text, T.TEXT, who=f"Across all cars ({sum(scan)} threads, {len(scan)} makes)")
            self._say_free("  [✓] kept with the case: chat, debate, wildcard, Suspects and the repair plan "
                           "use it (/wide clear removes it)", T.OK)
            if hasattr(self, "_suspects_wide_ready"):
                self._suspects_wide_ready()
            if CFG.get("auto_wide_brief", True) and not (self.worker is not None and self.worker.isRunning()) \
                    and not any(x.isRunning() for x in getattr(self, "lookups", [])):
                import workflow
                self._say(self.txt_chat, "", T.FOREST_TEXT, who="Field brief (it stops the moment you ask something)")
                self._run("fast", workflow.brief_prompt(self.session.case_summary(exclude=("wide_evidence",)), text),
                          self.txt_chat, lambda t: None, max_new_tokens=420)
                self._brief_worker = self.worker
        w.progress.connect(progress)
        w.result.connect(done)
        w.start()

    def act_debate(self, question):
        """The competing explanations weighed against the same evidence (no role-played sides).
        Defaults to the deep model (configurable via debate_model). One-off: not added to chat memory."""
        case = self.session.case_summary()
        asked = bool(question)
        question = question or "What is causing the symptoms in this case?"

        def go(ctx):
            prompt = prompts.debate_prompt(case, ctx, question, asked=asked)
            role = CFG.get("debate_model", "deep") if self.on_pc() else self.answer_role(self.chk_harder_c.isChecked())
            self._say(self.txt_chat, "", T.AMBER, who="Debate")
            self._run(role, prompt, self.txt_chat, self._debate_done, keep_history=False)

        active_dtcs, q_text = self.session.retrieval_query(question)
        self._lookup(q_text, 4500, go, dtcs=active_dtcs)

    def _rejected_causes(self):
        """Causes the baked card's source check threw out, for this case's codes and car (and why).
        Read fresh from the kb every time: a rebake replaces the cards. Only /wildcard uses these."""
        codes = list(dict.fromkeys(re.findall(r"\b[PBCU]\d{4}\b", self.session.get("dtcs") or "")))
        kb = CFG.get("kb_db") or ""
        if not codes or not os.path.isfile(kb):
            return []
        sql = "SELECT code, dropped_json FROM dtc_card WHERE code = ?"
        args_car = []
        if CFG.get("kb_model"):
            sql += " AND model = ?"
            args_car.append(CFG["kb_model"])
        if CFG.get("kb_year"):
            sql += " AND ? BETWEEN year_min AND year_max"
            args_car.append(CFG["kb_year"])
        out = []
        try:
            with sqlite3.connect(f"file:{kb}?mode=ro", uri=True) as db:
                for code in dict.fromkeys(codes):
                    for c, dropped in db.execute(sql, [code] + args_car):
                        try:
                            items = json.loads(dropped or "[]")
                        except ValueError:
                            continue
                        for d in items:
                            if isinstance(d, dict) and d.get("cause"):
                                line = f"{c}: {d['cause']} (rejected: {d.get('reason') or 'no reason given'})"
                                if line not in out:
                                    out.append(line)
        except sqlite3.Error:
            return []
        return out[:15]

    def act_charts(self, arg=""):
        """CHARM's diagnostic pages for the codes: text and pictures now, then the PC's reading of each picture
        as it lands (kept in the case for the PC models). Python picks the pages; the model only reads them."""
        codes = list(dict.fromkeys(re.findall(r"\b[PBCU]\d{4}\b", (arg or self.bub_dtcs.text()).upper())))[:3]
        r, db = self.retriever, getattr(self.retriever, "db", None)
        if not codes:
            self._say(self.txt_chat, "  No codes: read the car or type one, e.g. /chart P0301.", T.AMBER)
            return
        if db is None or not hasattr(r, "_veh_filter") or not getattr(r, "vehicle_ids", None):
            self._say(self.txt_chat, "  Pick the car (model and year) on Intake first, so the charts are this car's.",
                      T.AMBER)
            return
        vf, vargs = r._veh_filter("s.id")
        names, done = [], 0
        for code in codes:
            try:
                rows = db.execute(
                    "SELECT s.path, s.body, s.images FROM dtc_procedure p JOIN section s ON s.id=p.section_id "
                    f"JOIN doc d ON d.id=s.doc_id WHERE d.kind='charm' AND p.code=?{vf} GROUP BY s.id ORDER BY s.id "
                    "LIMIT 2", [code] + vargs).fetchall()
            except sqlite3.Error:
                rows = []
            if not rows:
                self._say(self.txt_chat, f"  {code}: no CHARM diagnostic page for this car.", T.AMBER)
                continue
            for path, body, imgs in rows:
                try:
                    figs = [n for n in json.loads(imgs or "[]") if charm_pics.is_charm(n)]
                except ValueError:
                    figs = []
                figs = figs[:int(CFG.get("charm_pics_max") or 8)]
                self._say_hits(self.txt_chat, [(squeeze(r._fmt(path, None, body, 1200, "charm")), figs)])
                names += [(code, path, n) for n in figs if n not in [x[2] for x in names]]
                done += 1
        if not names:
            if done:
                self._say(self.txt_chat, "  These pages have no pictures to read.", T.MUTED)
            return
        self.chart_meta = {n: (code, path, i + 1) for i, (code, path, n) in enumerate(names)}
        if getattr(self, "chart_worker", None) is not None and self.chart_worker.isRunning():
            self.chart_worker.stop_flag.set()
        self.session.set("chart_reads", "")
        self._say(self.txt_chat, f"  Asking the PC to read {len(names)} chart pictures. Readings show here as they "
                  "come; you can keep working.", T.MUTED)
        w = ChartWorker([n for *_, n in names])
        w.result.connect(lambda n, res, w=w: self._chart_read(n, res) if not w.stop_flag.is_set() else None)
        w.note.connect(lambda t, w=w: self._say(self.txt_chat, "  " + t, T.MUTED) if not w.stop_flag.is_set()
                       else None)
        self.chart_worker = w
        w.start()

    def _chart_read(self, name, res):
        code, path, i = self.chart_meta.get(name, ("", "", 0))
        label = f"{code} picture {i} ({path.split(' > ')[-1] if path else 'CHARM'})"
        state = res.get("state")
        if state == "skipped":
            return
        if state == "error":
            self._say(self.txt_chat, f"  {label}: the PC couldn't read it ({res.get('why', '')[:120]}). Tap CHARTS "
                      "to try again.", T.AMBER)
            return
        text = (res.get("text") or "").strip()
        if text.upper().startswith("NOT A CHART"):
            self._say(self.txt_chat, f"  {label}: {text.splitlines()[0][len('NOT A CHART:'):].strip()}", T.MUTED)
            return
        self._say(self.txt_chat, "", T.PURPLE_TEXT, who=f"Chart reading, {label}")
        self._say(self.txt_chat, text)
        bad = res.get("unverified")
        if bad:
            warn = f"Check these numbers on the picture (plain OCR didn't see them): {', '.join(bad[:15])}"
        elif bad is None:
            warn = "Numbers not cross-checked (no plain OCR on the PC for this picture)."
        else:
            warn = "Every number matched plain OCR of the picture."
        self._say(self.txt_chat, "  " + warn + " The picture above is the source.", T.AMBER if bad or bad is None
                  else T.OK)
        reads = self.session.get("chart_reads") or ""
        entry = f"[{code} chart, {path}, picture {i}]\n{text}" + (f"\n(unverified numbers: {', '.join(bad)})" if bad else "")
        self.session.set("chart_reads", (reads + "\n\n" + entry).strip())
