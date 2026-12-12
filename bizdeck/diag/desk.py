"""Diagnosis for one office job, without screen code: the factory chart walk, interview, codes, notes and the
work order. Ported from shopdeck's Desk; billing stays in bizdeck's own job lines and invoices.
State is one JSON per job: business/diag/job_<id>.json."""
import os
import re
import time

from . import chart as C
from . import repair as R
from .case import Case, Note, home
from .kb import KB, Vehicle


def _norm(s):
    return re.sub(r"[^a-z0-9]+", "", str(s or "").lower())


def match_vehicles(kb, model, year):
    """The kb's Vehicles for a typed model/year ('outback', '2005'), or [] when the manual set lacks the car."""
    want = _norm(model)
    if not want:
        return []
    names = kb.models()
    hit = [m for m in names if _norm(m) == want] or [m for m in names if want.startswith(_norm(m)) or _norm(m).startswith(want)]
    y = re.sub(r"\D", "", str(year or ""))[:4]
    if not hit or not y:
        return []
    m = sorted(hit, key=len)[-1]
    if int(y) not in [int(x) for x in kb.years(m) if str(x).isdigit()]:
        return []
    return kb.vehicles(m, int(y))


class JobDiag:
    def __init__(self, kb_path, job_id):
        if not kb_path or not os.path.isfile(kb_path):
            raise FileNotFoundError(f"no knowledge database at {kb_path}")
        self.kb = KB(kb_path)
        self.job_id = job_id
        path = os.path.join(home(), f"job_{job_id}.json")
        self.case = Case.load(path) if os.path.isfile(path) else Case(id=f"job_{job_id}")
        self.veh = None
        self._charts = {}

    def save(self):
        self.case.save()

    def vehicles(self, model, year):
        return match_vehicles(self.kb, model, year)

    def set_car(self, veh: Vehicle):
        self.veh = veh
        self.case.model, self.case.year, self.case.engine = veh.model, veh.year, veh.engine
        self._charts = {}
        self.save()

    def restore_car(self, vehs):
        """Pick the saved engine among the matches; the first when none was saved."""
        for v in vehs:
            if v.engine == self.case.engine:
                self.veh = v
                return v
        self.veh = vehs[0] if vehs else None
        return self.veh

    def set_codes(self, codes, source="typed"):
        clean = []
        for c in codes:
            c = c.strip().upper()
            if C.CODE_RE.fullmatch(c) and c not in clean:
                clean.append(c)
        self.case.codes = clean
        self.case.code_source = source
        self._charts = {}
        self.save()

    def charts(self):
        if not self.veh:
            return {}
        for code in self.case.codes:
            if code not in self._charts:
                ch = C.load(self.kb, self.veh, code)
                for other in self._charts.values():
                    if ch and other and other.title == ch.title and other.source == ch.source:
                        ch = other
                        break
                self._charts[code] = ch
        return {c: self._charts[c] for c in self.case.codes if c in self._charts}

    def chart_groups(self):
        out = []
        for code, ch in self.charts().items():
            for g in out:
                if g[0] is ch and ch is not None:
                    g[1].append(code)
                    break
            else:
                out.append((ch, [code]))
        for ch, codes in list(out):
            for alt in (ch.alternates if ch else []):
                out.append((alt, codes))
        return out

    def key(self, ch):
        if not ch:
            return ""
        return (ch.via or ch.code) + (f"#{ch.variant}" if ch.variant else "")

    def walk(self, ch):
        w = C.Walk(ch, self.case.codes)
        for a in self.case.walks.get(self.key(ch), {}).get("trail", []):
            if w.current is None:
                break
            if a["how"] == "scan":
                continue
            if a["answer"] == "jump":
                w.jump(int(re.search(r"\d+", a["detail"]).group(0)))
                continue
            if w.current == a["step"]:
                w.answer(a["answer"], a["how"], a.get("detail", ""))
        return w

    def save_walk(self, ch, w):
        self.case.walks[self.key(ch)] = {
            "chart": ch.title, "source": ch.source, "trail": [vars(a) for a in w.trail],
            "result": w.result.text if w.result else "", "result_kind": w.result.kind if w.result else "",
            "at": time.time()}
        self.save()

    def repair_from_text(self, title, reason, from_sections=(), text_for_refs=""):
        j = R.Job(title=title, reason=reason)
        for sec in R.resolve_refs(self.kb, list(from_sections), text_for_refs or title):
            if sec.id not in j.procedures:
                j.procedures.append(sec.id)
        return j

    def repair_from_walk(self, ch, w):
        last = w.trail[-1] if w.trail else None
        reason = f"{ch.source}: {ch.title}" + (f", step {last.step} ({last.answer})" if last else "")
        title = re.split(r"(?<=\.)\s|;|<Ref", w.result.text)[0].strip(" .") or "Repair"
        return self.repair_from_text(title, reason, ch.sections, w.result.text)

    def add_repair(self, job):
        self.case.jobs.append(job)
        self.save()
        return job

    def must_be_new(self, job):
        out = []
        for sid in job.procedures:
            for sec in self.kb.topic_sections(sid):
                for line in R.must_be_new(sec):
                    out.append((sec, line))
        return out

    def office_lines(self, job):
        """bizdeck job lines for a repair: one $0 part line per 'must be new' rule, with its page, to price."""
        out, seen = [], set()
        for sec, line in self.must_be_new(job):
            if line in seen:
                continue
            seen.add(line)
            out.append({"kind": "part", "description": f"{line} ({sec.source})", "qty": 1, "unit_price": 0,
                        "taxable": 1})
        return out

    def findings_text(self):
        """The chart results and the mechanic's notes, for the job's Findings box."""
        parts = []
        for walk in self.case.walks.values():
            if walk.get("result"):
                parts.append(f"{walk['chart']} ({walk['source']}): {walk['result']}")
        for n in self.case.notes:
            if n.kind in ("hypothesis", "history", "reused"):
                parts.append(f"Mechanic's {n.kind}: {n.text}")
        return "\n".join(parts)

    def add_note(self, text, kind):
        self.case.notes.append(Note(text, kind))
        self.save()

    def reuse_check(self, part_text):
        if not self.veh:
            return []
        out = []
        for cand in R.procedure_candidates(self.kb, self.veh, part_text, limit=6):
            lines = []
            for sec in self.kb.topic_sections(cand.id):
                lines += [l for l in R.must_be_new(sec) if _mentions(l, part_text)]
            if lines:
                out.append((cand, lines))
        return out

    def work_order(self, out_dir, billing=None):
        charts = {self.key(ch): ch for ch, _ in self.chart_groups() if ch}
        from .report import work_order
        return work_order(self.case, self.kb, charts, out_dir, billing=billing)


def _mentions(line, part_text):
    words = [w for w in re.findall(r"[a-z]{3,}", part_text.lower()) if w not in {"the", "and", "new", "old", "reused"}]
    low = line.lower()
    return any(w.rstrip("s") in low for w in words)
