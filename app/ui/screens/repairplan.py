"""Screen 5, REPAIR PLAN: built from the suspects the mechanic ticked CONFIRMED, almost all in
Python. Part 1 (mechanic, or a DIY client): tools, parts, specs, labour time and the manual's procedure as printed,
with its pictures; the search offers up to 3 candidate procedures and the mechanic picks. Part 2: the job packet for
the Office app (what was found, how it was confirmed, the work and parts to quote; Office does the prices).
The per-issue tabs themselves are built by VerdictScreen._build_verdict_tabs, which calls _plan_extras here."""
import html
import json
import os
import re
import time

import charm_pics
import theme as T
import workflow
from PyQt6.QtCore import QUrl
from PyQt6.QtGui import QDesktopServices, QTextCursor
from PyQt6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QTextEdit, QVBoxLayout, QWidget
from ui.config import CFG, ROOT
from ui.context import fsm_hits, part_from_job, squeeze


def procedure_candidates(r, text, k=3, chars=12000):
    """Up to k whole procedures for a job: [(text, [figures])]. The manual splits one job into sections (A: REMOVAL,
    B: INSTALLATION, C: INSPECTION ...) and a search hit is one of them, so each candidate is the hit's whole parent
    (every section under the same heading in the same document, in the manual's order), under the first section's
    page tag. Falls back to the single hits when the DB layout isn't the make-DB one."""
    kb = os.path.expanduser(CFG.get("kb_db") or "")
    if not all(hasattr(r, a) for a in ("search_ids", "_row", "_fmt", "db", "_lock")) or not os.path.isfile(kb):
        return fsm_hits(r, text, k=k, chars=6000)
    img_dir = os.path.join(os.path.dirname(kb), "images")
    out, seen = [], set()
    try:
        for sid in r.search_ids(text, k * 4):
            with r._lock:
                row = r.db.execute("SELECT s.doc_id, s.path, d.kind FROM section s JOIN doc d ON d.id=s.doc_id "
                                   "WHERE s.id=?", (sid,)).fetchone()
            if row is None:
                continue
            doc, path, kind = row
            path = path.split(" — ")[0]
            parent = path.rsplit(" > ", 1)[0] if " > " in path else path
            if (doc, parent) in seen:
                continue
            seen.add((doc, parent))
            esc = parent.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            with r._lock:
                same_car = ("AND (NOT EXISTS (SELECT 1 FROM section_vehicle WHERE section_id=?1) OR id IN (SELECT "
                            "section_id FROM section_vehicle WHERE vehicle_id IN (SELECT vehicle_id FROM section_vehicle "
                            "WHERE section_id=?1))) ")
                sibs = r.db.execute("SELECT id, path, page, body, images FROM section WHERE doc_id=?2 AND "
                                    "(path=?3 OR path LIKE ?4 ESCAPE '\\' OR path LIKE ?5 ESCAPE '\\') " + same_car +
                                    "ORDER BY id LIMIT 40",
                                    (sid, doc, parent, esc + " > %", esc + " — %")).fetchall()
            if not sibs:
                continue
            body, figs, used = [], [], 0
            for _, spath, _, sbody, images in sibs:
                if used + len(sbody) > chars and body:
                    body.append("[... the rest of this procedure is in the manual: " + spath + " ...]")
                    break
                body.append(sbody)
                used += len(sbody)
                for n in (json.loads(images) if images else []):
                    if charm_pics.is_charm(n):
                        figs.append(n)
                        continue
                    f = os.path.join(img_dir, str(doc), os.path.splitext(n)[0] + ".webp")
                    if not os.path.isfile(f):
                        f = charm_pics.fsm_figure(kb, CFG["cache_dir"], doc, n) or f
                    figs.append(f)
            out.append((squeeze(r._fmt(parent, sibs[0][2], "\n\n".join(body), chars + 400, kind)), figs))
            if len(out) == k:
                break
    except Exception as e:
        print(f"procedure candidates fell back to single pages: {type(e).__name__}: {e}")
        return fsm_hits(r, text, k=k, chars=6000)
    return out or fsm_hits(r, text, k=k, chars=6000)


class RepairPlanScreen:
    def _confirmed(self):
        try:
            saved = json.loads(self.session.get("suspects_json") or "[]")
        except ValueError:
            saved = []
        return [s for s in saved if s.get("state") == "confirmed"], [s for s in saved if s.get("state") == "ruled out"]

    def act_repair_plan(self):
        """The confirmed suspects become the plan. No model: the text is put in the saved-verdict format so the
        records, the Office app's pull, the repair guide and the parts screen all read it as before."""
        if self._busy():
            return
        confirmed, _ = self._confirmed()
        self._reset_verdict_tabs()
        self.txt_verdict.clear()
        if not confirmed:
            self._say(self.txt_verdict, "[!] No suspect is ticked CONFIRMED. Go to 4. SUSPECTS, test, tick the one(s) "
                      "your tests proved and press SUBMIT.", T.AMBER)
            return
        cover = self._coverage() if hasattr(self, "_coverage") else ""
        text = workflow.issues_text(confirmed, cover if "NOT yet" in cover else "")
        self._verdict_redo = None
        self._customer_text = ""
        self._say(self.txt_verdict, "[✓] Plan built from the suspects you confirmed (no model wrote this):", T.OK)
        self._say(self.txt_verdict, text)
        if cover:
            self._say(self.txt_verdict, cover, T.AMBER if "NOT yet" in cover else T.OK)
        self._verdict_done(text)


    def _owner_tools(self, job):
        """Tools owners used on this make for the same job, each with whose car and the link (amber: not the manual)."""
        path = getattr(self.retriever, "kb_path", None)
        if not path:
            return []
        try:
            import community_ref
            c = community_ref.community(path, text=job, model=getattr(self.retriever, "model", None),
                                        year=getattr(self.retriever, "year", None), embed=None, top=6)
        except Exception as e:
            print(f"owner tools skipped: {e}")
            return []
        out, seen = [], set()
        for t in c.get("tests", []):
            tool = (t.get("tool") or "").strip()
            if tool and tool.lower() not in seen and tool.lower() not in ("none", "n/a", "na", "-", "unknown") \
                    and t.get("url"):
                seen.add(tool.lower())
                out.append(f"{tool}: used for \"{(t.get('test') or '')[:90]}\" ({t['car_match']}) {t['url']}")
        return out[:6]

    def _plan_extras(self, n, d, job, split, specs, parts):
        """Under one issue's tab: labour time, owner tools, and the candidate manual procedures to pick from."""
        term = job + ("" if d.get("also") else " removal installation")
        hits = procedure_candidates(self.retriever, term)
        s = next((x for x in self._confirmed()[0] if x["name"] == d["name"]), {})
        plan = {"name": d["name"], "repair": job, "why": " ".join((s.get("WHY") or d.get("WHY HERE") or "").split()),
                "confirmed_by": s.get("result") or ("mechanic's test" if s else ""), "suspect": s,
                "labor": workflow.labor_ops(CFG.get("kb_db"), part_from_job(job) or job, CFG.get("kb_model"),
                                            CFG.get("kb_year")),
                "owner_tools": self._owner_tools(job), "specs": list(specs),
                "parts": [f"{name}: " + ("; ".join(f"{pn} {price or ''}".strip() for pn, _, price in rows) if rows
                                         else "no number in the database") for name, rows in parts],
                "hits": hits, "pick": None}
        self._plan[n] = plan
        box = QWidget()
        bl = QVBoxLayout(box)
        bl.setContentsMargins(0, 0, 0, 0)
        lbl = QLabel("MANUAL PROCEDURE: the search finds the right page about 4 times in 5, so pick the one that fits "
                     "this job" if hits else "MANUAL PROCEDURE: no page found for this job (try 6. REPAIR GUIDE with "
                     "other words)")
        lbl.setWordWrap(True)
        bl.addWidget(lbl)
        row = QHBoxLayout()
        view = QTextEdit()
        view.setReadOnly(True)
        btns = []

        def show(k):
            for j, b in enumerate(btns):
                b.setChecked(j == k)
            plan["pick"] = k
            text, figs = hits[k]
            tag = text.split("\n", 1)[0]
            view.clear()
            tools = workflow.tools_from_manual([text])
            self._say(view, "=== TOOLS NAMED ON THIS PAGE (manual, as printed) ===", T.TEXT)
            self._say(view, "\n".join(" • " + ln for ln, _ in tools) or "(the page names none)", T.OK if tools else T.MUTED)
            if plan["owner_tools"]:
                self._say(view, "=== TOOLS OWNERS USED (owner reports, not the manual) ===", T.TEXT)
                self._say(view, "\n".join(" • " + x for x in plan["owner_tools"]), T.AMBER)
            if plan["labor"]:
                self._say(view, "=== LABOUR TIME (database) ===", T.TEXT)
                self._say(view, "\n".join(" • " + x for x in plan["labor"]), T.OK)
            self._say(view, "=== PROCEDURE (manual, as printed) ===", T.TEXT)
            self._say_hits(view, [(text, figs)])
            self._say(view, workflow.credit(tag), T.MUTED)
            view.moveCursor(QTextCursor.MoveOperation.Start)
            plan["tools"] = [ln for ln, _ in tools]
            self._plan_office_refresh()

        for k, (text, _) in enumerate(hits):
            label = re.sub(r"^\[(?:FSM|CHARM):\s*|\]$", "", text.split("\n", 1)[0])
            b = QPushButton(f"{k + 1}: {label[-70:]}")
            b.setCheckable(True)
            b.setToolTip(label)
            b.clicked.connect(lambda _=False, k=k: show(k))
            btns.append(b)
            row.addWidget(b)
        bl.addLayout(row)
        bl.addWidget(view, 1)
        split.addWidget(box)
        split.setSizes([300, 500])
        if hits:
            show(0)


    def _plan_office_tab(self, issues):
        box = QWidget()
        bl = QVBoxLayout(box)
        row = QHBoxLayout()
        b = QPushButton("WRITE THE CUSTOMER EXPLANATION (model)")
        b.setToolTip("Plain-language paragraph per confirmed fault for the customer, written by the chat model from "
                     "your confirmed findings only. Goes into the packet.")
        b.clicked.connect(self.act_customer_text)
        row.addWidget(b)
        b = QPushButton("SAVE REPAIR PACK (HTML)")
        b.setToolTip("Part 1 as one page for you or a DIY client: tools, parts, specs and the manual procedure you "
                     "picked, as printed, with its source and credit line.")
        b.clicked.connect(self.act_save_pack)
        row.addWidget(b)
        row.addStretch(1)
        bl.addLayout(row)
        self.txt_office = QTextEdit()
        self.txt_office.setReadOnly(True)
        bl.addWidget(self.txt_office, 1)
        self.tabs_verdict.insertTab(1, box, "FOR THE OFFICE / CLIENT")
        self._plan_office_refresh()

    def _plan_packet(self):
        try:
            v = json.loads(self.session.get("vehicle_info") or "{}")
        except ValueError:
            v = {}
        confirmed, per = [], {}
        for i, n in enumerate(sorted(self._plan)):
            p = self._plan[n]
            confirmed.append(dict(p["suspect"] or {}, name=p["name"], REPAIR=p["repair"], WHY=p["why"],
                                  result=p["confirmed_by"]))
            proc = p["hits"][p["pick"]][0].split("\n", 1)[0] if p["pick"] is not None and p["hits"] else ""
            per[i] = {"procedure": proc, "labor": p["labor"], "parts": p["parts"]}
        return workflow.office_packet(v, self.session.get("vehicle") or "", confirmed, self._confirmed()[1], per,
                                      getattr(self, "_customer_text", ""))

    def _plan_office_refresh(self):
        """Rebuild the packet (a procedure pick or the customer text changed), show it, keep it with the case and
        write it where the Office app can read it."""
        if not getattr(self, "_plan", None) or getattr(self, "txt_office", None) is None:
            return
        p = self._plan_packet()
        text = workflow.packet_text(p)
        try:
            self.txt_office.clear()
        except RuntimeError:
            return
        self._say(self.txt_office, "This goes to the Office app (Pull from deck records on the job). It has no prices: "
                  "Office does the quote.", T.MUTED)
        self._say(self.txt_office, text)
        self.session.set("office_packet", workflow.packet_json(p))
        self.session.set("office_text", text)
        self._file_visit()
        try:
            folder = os.path.expanduser(CFG.get("packet_dir") or f"{ROOT}/business/deck_packets")
            os.makedirs(folder, exist_ok=True)
            vid = self.session.get("visit_id") or "novisit"
            with open(os.path.join(folder, f"packet_visit_{vid}.json"), "w") as f:
                f.write(workflow.packet_json(p))
        except OSError as e:
            self._say(self.txt_office, f"[!] packet file not written: {e}", T.AMBER)

    def act_customer_text(self):
        if self._busy() or not getattr(self, "_plan", None):
            return
        issues = [dict(name=p["name"], REPAIR=p["repair"], result=p["confirmed_by"]) for _, p in sorted(self._plan.items())]
        prompt = workflow.customer_prompt(self.session.get("vehicle") or "", issues)
        self._say(self.txt_office, "", T.FOREST_TEXT, who="For the customer")

        def done(t):
            if "[LLM error" in t or "[stopped]" in t:
                return
            self._customer_text = re.sub(r"(?s)^.*</think>", "", t).strip()
            self._plan_office_refresh()
        self._run("fast", prompt, self.txt_office, done, max_new_tokens=700)

    def _proc_html(self, text, figs):
        """A manual page as HTML for the pack: text as printed, figures where the text says [fig]."""
        def img(f):
            if charm_pics.is_charm(f):
                f = charm_pics.cache_path(CFG["cache_dir"], f)
            return f"<br><img src='{QUrl.fromLocalFile(f).toString()}'><br>" if os.path.isfile(f) else ""
        charm = [f for f in figs if charm_pics.is_charm(f)]
        plain = [f for f in figs if not charm_pics.is_charm(f)]
        parts = text.split("[fig]")
        body = html.escape(parts[0])
        for i, p in enumerate(parts[1:]):
            body += (img(plain[i]) if i < len(plain) else "") + html.escape(p)
        return "<pre>" + body + "</pre>" + "".join(img(f) for f in charm[:int(CFG.get("charm_pics_max") or 8)])

    def act_save_pack(self):
        if not getattr(self, "_plan", None):
            return
        issues = []
        for _, p in sorted(self._plan.items()):
            hit = p["hits"][p["pick"]] if p["pick"] is not None and p["hits"] else None
            issues.append({"name": p["name"], "why": p["why"], "confirmed_by": p["confirmed_by"],
                           "tools": p.get("tools", []), "owner_tools": p["owner_tools"], "parts": p["parts"],
                           "specs": p["specs"], "labor": p["labor"],
                           "procedure_html": self._proc_html(*hit) if hit else "",
                           "credit": workflow.credit(hit[0].split("\n", 1)[0]) if hit else ""})
        folder = os.path.join(os.path.expanduser(CFG["cache_dir"]), "repair_packs")
        os.makedirs(folder, exist_ok=True)
        car = re.sub(r"[^A-Za-z0-9]+", "_", self.session.get("vehicle") or "car").strip("_")[:40]
        path = os.path.join(folder, f"repair_pack_{time.strftime('%Y%m%d_%H%M')}_{car}.html")
        with open(path, "w") as f:
            f.write(workflow.pack_html(self.session.get("vehicle") or "", issues))
        self.last_pack = path
        self._say(self.txt_office, f"[✓] Repair pack saved: {path}", T.OK)
        if not os.environ.get("CYBERDECK_NO_OPEN"):
            QDesktopServices.openUrl(QUrl.fromLocalFile(path))
