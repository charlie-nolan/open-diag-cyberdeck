"""The new diagnosis workflow's logic, no Qt and no model calls, so it can be tested alone.

  SUSPECTS: the model ranks causes freely from ALL the evidence it was given (manual, cards, owner reports,
  across-all-cars, readings, physics), each with its reasoning, its sources and tests to verify it. The mechanic ticks
  each suspect confirmed / ruled out / not tested and types what he measured. No percentages.
  REPAIR PLAN: built in Python from the ticked suspects. Manual text, specs and part numbers come from the DB as
  printed, never from the model. A job packet goes to the Office app.

Python's part here (rule 3: the manual is the final arbiter, the human decides): every evidence and test line is
coloured by where it says it comes from, and that source is checked against the text the model was actually given.
Nothing in this file names a part, a code or a cause (rule 1): prompts carry the format only.
"""
import html
import json
import re
import time

URL_RE_ = re.compile(r"https?://[^\s)\],]+")
FIELDS = ("WHY", "EXPLAINS", "EVIDENCE", "AGAINST", "TESTS", "REPAIR", "PARTS")
STATES = ("not tested", "confirmed", "ruled out")



def brief_prompt(case_text, wide):
    """The short field brief streamed in Brainstorm after the automatic wide pass."""
    return (
        f"CASE:\n{case_text}\n\n{wide}\n\n"
        "Write a short field brief for the mechanic, 4-7 plain sentences, no headings or lists: what this fault usually "
        "turns out to be across cars according to the [ACROSS ALL CARS] counts above (name the top mechanisms with "
        "their thread counts), which of those this car's own data in CASE supports or speaks against, and the one or "
        "two cheapest checks to start with. Background only: no part numbers, no specs, no final answer."
    )


REF_RE = re.compile(r"\[([MOWC]\d+)\]")
_PROC_RE = re.compile(r"(?m)^(\[MANUAL DIAGNOSTIC PROCEDURE:[^\n]*)$")
_CARD_RE = re.compile(r"(?m)^(\[(?:CARD|DIAGNOSTIC CARD)[^\n]*)$")
_TIER_CLAUSES = (
    (". Primary source: follow its steps in order.]", ". The manual's own test steps for this code.]"),
    (". Primary source: the manual's text for this code.]", ". The manual's text for this code.]"),
    ("; they suggest what to test, the manual confirms]", "]"),
    (" Supporting evidence only, ranked by how often owners reported them, not by the manual. The manual's procedure "
     "above decides the order of work]", " Ranked by how often owners reported them.]"))


def neutral_headers(ctx):
    for a, b in _TIER_CLAUSES:
        ctx = (ctx or "").replace(a, b)
    return ctx
_TAGLINE_RE = re.compile(r"(?m)^(\s*\[(?:FSM|CHARM)\s*:[^\]\n]+\])[ \t]*$")
_WIDELINE_RE = re.compile(r"(?m)^- (?!\[W\d+\])([^:\n]+): (fixed in \d+ threads)")


def stamp(text):
    """Give every source in the text a short id, so the model cites [M2] instead of copying an 80-character page tag
    or link (fewer tokens, no typos on small models). Manual page tags get '= [M1]', each across-all-cars mechanism
    line starts with [W1], each link is replaced by [O1]. -> (text, refs); refs maps the id to what it stands for."""
    refs, back = {}, {}

    def new(kind, what):
        if (kind, what) not in back:
            back[(kind, what)] = f"{kind}{sum(1 for k in refs if k[0] == kind) + 1}"
            refs[back[(kind, what)]] = what
        return back[(kind, what)]
    text = _WIDELINE_RE.sub(lambda m: f"- [{new('W', m.group(1).strip() + ': ' + m.group(2))}] {m.group(1)}: {m.group(2)}",
                            text or "")
    text = _TAGLINE_RE.sub(lambda m: f"{m.group(1)} = [{new('M', m.group(1).strip())}]", text)
    text = _PROC_RE.sub(lambda m: f"{m.group(1)} = [{new('M', m.group(1).strip()[:110])}]", text)
    text = _CARD_RE.sub(lambda m: f"{m.group(1)} = [{new('C', m.group(1).strip()[:110])}]", text)
    text = URL_RE_.sub(lambda m: f"[{new('O', m.group(0).rstrip('.'))}]", text)
    return text, refs


def expand(text, refs):
    """The model's text with each id replaced by what it stands for (for the page-by-page source check)."""
    return REF_RE.sub(lambda m: refs.get(m.group(1), m.group(0)) if m.group(1)[0] in "MOC" else m.group(0), text or "")


def refs_from_prompt(prompt_text):
    """Reconstruct stamp() refs {id: what} from an already-stamped suspects prompt."""
    evidence = (prompt_text or "").split("\nList the suspects for this car's problem", 1)[0]
    refs = {}
    for m in re.finditer(r"(?m)^(.+?)\s*=\s*\[(M\d+|C\d+)\]\s*$", evidence):
        refs[m.group(2)] = m.group(1).strip()
    for m in re.finditer(r"(?m)^-\s*\[(W\d+)\]\s*([^:\n]+:\s*fixed in \d+ threads)", evidence):
        refs[m.group(1)] = m.group(2).strip()
    for oid in re.findall(r"\[(O\d+)\]", evidence):
        refs.setdefault(oid, f"[{oid}]")    # the link itself was replaced in the prompt; only the id is known
    return refs


def suspects_prompt(top, case_text, ctx, most=5, results="", none_of=False):
    """Ranked suspects from all evidence, weighed freely. results: what the mechanic already tested on this screen.
    -> (prompt, refs). Everything above ALREADY TESTED stays byte-identical between rounds on the same case, so a
    llama.cpp server reuses its cached prefix on a re-rank."""
    done = (f"ALREADY TESTED OR MEASURED BY THE MECHANIC ON THIS CAR (facts, they outrank every report):\n{results}\n\n"
            if results else "")
    again = ("The mechanic tested the earlier list and none of those was the fault. Do not list a ruled-out cause "
             "again. Use what he measured to find causes the first list missed.\n" if none_of else
             "Re-rank with what he measured: a ruled-out cause is not listed again, a confirmed one stays first, and "
             "a measurement on an untested one moves it up or down.\n" if results else "")
    body, refs = stamp(f"{top}CASE:\n{case_text}\n\nEVIDENCE (manual pages, cards, owner reports, across all cars):\n"
                       f"{ctx or '(none)'}\n\n")
    return (
        f"{body}"
        "List the suspects for this car's problem, most likely first. This is not a final diagnosis: the mechanic "
        "tests them and decides.\n"
        "- Weigh ALL the evidence freely: the manual, cards, owner reports for this model, what was confirmed across "
        "other makes, the readings, and physics. No source outranks another by its kind; rank by how well the whole "
        "picture fits this case. Go wide first (what produces these codes/symptoms on any car), then narrow to what "
        "this car's design, readings and history allow.\n"
        "- Always list suspects, even when the evidence is thin: never answer that more data is needed instead of a "
        "list. When evidence is thin, say in WHY what is missing and make the TESTS the ones that would supply it.\n"
        f"- Up to {most} suspects, at least 2 unless one cause plainly explains everything. Never list something the case says is "
        "verified good, just replaced, or ruled out by a test, unless evidence shows that new part itself failed.\n"
        "- No percentages or odds. Say in WHY what puts it at this rank.\n"
        "- Keep it tight so the whole list fits: WHY 2-4 sentences, at most 4 EVIDENCE lines, 2 AGAINST lines and 3 "
        "TESTS per suspect, one line each. Decide once and write the list; do not deliberate at length first.\n"
        "- Every EVIDENCE and TESTS line ends with its source, written exactly one of these ways:\n"
        "  [M1]  a manual page: the id printed after its tag above\n"
        "  [O1]  an owner report or video: the id that stands where its link was; add whose car (year make model)\n"
        "  [W1]  a line of [ACROSS ALL CARS]: the id at its start\n"
        "  [C1]  a diagnostic card: the id printed after its [CARD] line\n"
        "  (case: <the code, reading or note>)\n"
        "  (general practice, not in manual)\n"
        "- Tests may come from the manual, from owner reports or videos in the text above, or from general practice. "
        "Each test says what result confirms the suspect and what result clears it. Quote an expected value only if "
        "it is printed in the text above, with that source.\n"
        "- FIRST CHECK is the one quickest check that separates the top suspects from each other, with what each "
        "result points to.\n"
        "- Never write part numbers or prices (the deck looks them up).\n\n"
        "Write exactly this format:\n"
        "FIRST CHECK: <the check>: <result A> points to suspect <n> / <result B> points to suspect <n> <source>\n"
        "=== SUSPECT 1: <short name> ===\n"
        "WHY: <2-4 sentences of reasoning: the mechanism, and why it ranks here>\n"
        "EXPLAINS: <which of the case's codes and symptoms this cause accounts for, copied as written in CASE, comma "
        "separated; leave out the ones it does not account for>\n"
        "EVIDENCE:\n- <fact that fits> <source>\n- <fact that fits> <source>\n"
        "AGAINST:\n- <fact that doesn't fit> <source>   (or: none)\n"
        "TESTS:\n1. <test>: <result that confirms> / <result that clears> <source>\n2. ...\n"
        "REPAIR: <the job if confirmed, in a few words>\n"
        "PARTS: <part names only, comma separated; or none>\n"
        "=== SUSPECT 2: <short name> ===\n(same fields)\n\n"
        f"{done}{again}"
    ), refs


def customer_prompt(vehicle, issues):
    """Plain-language explanation for the client, from the confirmed findings only."""
    lines = []
    for i, s in enumerate(issues, 1):
        lines.append(f"{i}. {s['name']}. Repair: {s.get('REPAIR') or '(not named)'}."
                     + (f" Found by: {s['result']}." if s.get("result") else ""))
    return (
        f"VEHICLE: {vehicle}\nCONFIRMED FINDINGS (tested and confirmed by the mechanic):\n" + "\n".join(lines) + "\n\n"
        "Explain these findings to the car's owner in plain language, one short paragraph per finding: what the part "
        "does, what is wrong with it, what happens if it is left, and what the repair involves. No jargon, no numbers, "
        "prices, part numbers or specs, and nothing that is not in the findings above."
    )



def parse_suspects(text):
    """[{name, WHY, EVIDENCE, AGAINST, TESTS, REPAIR, PARTS, body}] from the suspects format; [] when it wasn't used."""
    text = re.sub(r"(?s)^.*</think>", "", text or "")
    blocks = re.split(r"(?m)^[\s#*_]*=+\s*\**\s*SUSPECT\s*\d+\s*[:.\-]?\s*([^\n=]*?)\s*\**\s*=+[\s*_]*$", text)
    out = []
    names = "|".join(FIELDS)
    # A field starts a line: 'WHY:', '**Why:**', '## REPAIR:'. Behind a list dash only the capitalised name counts
    # ('- PARTS: ...'), so a test or evidence line such as '- Parts: none needed' stays inside its field.
    rx = re.compile(rf"(?m)^[\s*_#]*(?:(?i:({names}))|-[\s*_#]*({names}))\s*\**\s*:[ \t*_]*")
    for name, body in zip(blocks[1::2], blocks[2::2]):
        d = {"name": name.strip(" *") or f"suspect {len(out) + 1}", "body": body.strip(), "state": STATES[0], "result": ""}
        hits = list(rx.finditer(body))
        for i, m in enumerate(hits):
            end = hits[i + 1].start() if i + 1 < len(hits) else len(body)
            d[(m.group(1) or m.group(2)).upper()] = body[m.end():end].strip()
        out.append(d)
    return out


def first_check(text):
    """The FIRST CHECK line(s) written above suspect 1 ('' when the model wrote none)."""
    text = re.sub(r"(?s)^.*</think>", "", text or "")
    head = re.split(r"(?m)^[\s#*_]*=+\s*\**\s*SUSPECT\s*\d+", text)[0]
    m = re.search(r"(?is)FIRST CHECK\s*\**\s*:\s*(.+)", head)
    return " ".join(m.group(1).split()) if m else ""


def tests_of(s):
    """The suspect's test lines, one per test."""
    lines, cur = [], ""
    for ln in (s.get("TESTS") or "").splitlines():
        if re.match(r"\s*(?:\d+[.)]|[-•*])\s+", ln):
            if cur:
                lines.append(cur)
            cur = re.sub(r"^\s*(?:\d+[.)]|[-•*])\s+", "", ln).strip()
        elif ln.strip():
            cur = (cur + " " + ln.strip()).strip()
    if cur:
        lines.append(cur)
    return lines


TAG_RE = re.compile(r"\[(FSM|CHARM)\s*:\s*([^\]]+)\]")
OWNER_RE = re.compile(r"\((?:owner|owner thread|owner report|video|youtube|forum)\s*:\s*([^)]*)\)", re.I)
WIDE_RE = re.compile(r"\(across cars\s*:\s*([^)]*)\)", re.I)
CASE_RE = re.compile(r"\(case\s*:\s*([^)]*)\)", re.I)
GEN_RE = re.compile(r"\((?:general practice|not in manual|physics)[^)]*\)", re.I)
URL_RE = URL_RE_
KINDS = {"manual": ("manual", "OK"), "card": ("diagnostic card (forum/TSB fixes)", "AMBER"), "owner": ("owner report", "AMBER"), "wide": ("across cars", "AMBER"),
         "case": ("this car's data", "TEXT"), "general": ("general practice, not in manual", "GREY"),
         "none": ("no source given", "GREY"), "bad": ("SOURCE NOT FOUND", "RED")}


def _norm(s):
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()


def line_source(line, given, refs=None):
    """(kind, note) for one evidence/test line. given: everything the model was shown; refs: the ids stamp() gave out.
    An id, page, link or cross-car count that was never given is 'bad': the model made the source up."""
    ids = REF_RE.findall(line)
    if ids:
        missing = [i for i in ids if i not in (refs or {})]
        if missing:
            return "bad", f"[{missing[0]}] is not an id the deck gave out"
        return {"M": "manual", "O": "owner", "W": "wide", "C": "card"}[ids[0][0]], ""
    g = _norm(given)
    m = TAG_RE.search(line)
    if m:
        page = re.search(r",?\s*p\.?\s*(\d+)\s*$", m.group(2))
        path = _norm(re.sub(r",?\s*p\.?\s*\d+\s*$", "", m.group(2)))
        head = " ".join(path.split()[:8])
        if head and head in g:
            if page and not re.search(rf"{re.escape(head)}[a-z0-9 ]*? p {page.group(1)}\b", g):
                return "bad", f"that page is not p.{page.group(1)} in the pages given"
            return "manual", ""
        return "bad", f"page [{m.group(1)}: {m.group(2).strip()[:60]}] is not among the pages given"
    m = OWNER_RE.search(line)
    if m:
        urls = URL_RE.findall(m.group(1)) or URL_RE.findall(line)
        if not urls:
            return "bad", "owner report cited without its link"
        if any(u.rstrip(".") in given for u in urls):
            return "owner", ""
        return "bad", f"link {urls[0][:60]} is not in the reports given"
    m = WIDE_RE.search(line)
    if m:
        n = re.search(r"(\d+)\s*threads?", m.group(1))
        wide = [ln for ln in given.splitlines() if ln.startswith("- ") and "fixed in" in ln]
        words = set(_norm(re.sub(r"\d+\s*threads?", "", m.group(1))).split())
        for ln in wide:
            mech = set(_norm(REF_RE.sub("", ln).split(":", 1)[0]).split())
            if words and len(words & mech) >= max(1, min(len(words), len(mech)) // 2):
                if n is None or re.search(rf"fixed in {n.group(1)} threads", ln):
                    return "wide", ""
                return "bad", f"the across-cars count for this mechanism is not {n.group(1)} threads"
        return "bad", "this mechanism is not in the across-all-cars list given"
    if CASE_RE.search(line):
        return "case", ""
    if GEN_RE.search(line):
        return "general", ""
    if URL_RE.search(line):
        return ("owner", "") if any(u.rstrip(".") in given for u in URL_RE.findall(line)) else \
            ("bad", "link is not in the reports given")
    return "none", ""


def _refs_shown(line, refs):
    """' [M1] = the page tag' for each id on the line, so the mechanic sees the page or link itself."""
    return "; ".join(f"[{i}] = {refs[i]}" for i in dict.fromkeys(REF_RE.findall(line))
                     if i in (refs or {}) and refs[i] != f"[{i}]")      # a link rebuilt from a prompt has no target


def checked_line(line, given, refs, colours):
    """One line as HTML with its checked source: (html, kind, note)."""
    esc = html.escape
    kind, note = line_source(line, given, refs)
    label, ckey = KINDS[kind]
    c = colours.get(ckey, "#cccccc")
    shown = _refs_shown(line, refs)
    tail = f" <span style='color:{c}'>[{esc(label)}{': ' + esc(note) if note else ''}{'; ' + esc(shown) if shown else ''}]</span>"
    return f"<span style='color:{c}'>&#9632;</span> {esc(line.strip())}{tail}", kind, note


def coloured(s, given, colours, refs=None):
    """HTML for one suspect: fields in order, every EVIDENCE / AGAINST / TESTS line coloured by its checked source.
    colours: {name: '#rrggbb'} (theme.py). Returns (html, counts by kind, problems)."""
    out, counts, probs = [], {}, []
    esc = html.escape
    for key in FIELDS:
        val = s.get(key)
        if not val:
            continue
        if key in ("EVIDENCE", "AGAINST", "TESTS"):
            out.append(f"<b>{key}:</b>")
            for ln in val.splitlines():
                if not ln.strip():
                    continue
                if key == "AGAINST" and _norm(ln) in ("none", ""):
                    out.append(esc(ln))
                    continue
                h, kind, note = checked_line(ln, given, refs, colours)
                counts[kind] = counts.get(kind, 0) + 1
                out.append(h)
                if kind == "bad":
                    probs.append(f"{key.lower()} line cites a source the deck can't find: {note}")
        else:
            out.append(f"<b>{key}:</b> " + esc(val).replace("\n", "<br>"))
    if not any(s.get(k) for k in FIELDS):
        out.append(esc(s.get("body", "")).replace("\n", "<br>"))
    return "<br>".join(out), counts, probs


def evidence_line(counts):
    """'3 manual, 2 owner report, 1 no source given': what the rank rests on, instead of a percentage."""
    order = ("manual", "case", "card", "owner", "wide", "general", "none", "bad")
    return ", ".join(f"{counts[k]} {KINDS[k][0]}" for k in order if counts.get(k))



_CODE_RE = re.compile(r"\b[PBCU][0-9A-F]\d{3}\b", re.I)
_SMALL = {"the", "and", "a", "an", "of", "on", "in", "at", "to", "when", "is", "it", "with", "or", "no", "not", "from"}


def case_items(dtcs, symptoms):
    """What a diagnosis has to account for: each code, and each symptom as the mechanic wrote it (split at commas,
    semicolons and line ends)."""
    codes = list(dict.fromkeys(c.upper() for c in _CODE_RE.findall(dtcs or "")))
    syms = [x.strip() for x in re.split(r"[,;\n]+", symptoms or "") if len(x.strip()) > 2]
    return codes + list(dict.fromkeys(syms))


def _explains(suspect, item):
    text = (suspect.get("EXPLAINS") or "").lower()
    if _CODE_RE.fullmatch(item):
        return item.lower() in text
    words = [w for w in _norm(item).split() if w not in _SMALL]
    have = set(_norm(text).split())
    return bool(words) and sum(w in have for w in words) >= max(1, round(len(words) * 0.6))


def coverage(items, suspects):
    """Which case items the CONFIRMED suspects say they explain. -> (explained {item: [names]}, unexplained [items],
    offers {unexplained item: [names of suspects not ruled out that say they explain it]}). Only wording is matched
    (a code by its number, a symptom by its own words): what explains what is the model's claim, shown to the mechanic."""
    conf = [s for s in suspects if s.get("state") == "confirmed"]
    open_ = [s for s in suspects if s.get("state") not in ("confirmed", "ruled out")]
    explained, unexplained, offers = {}, [], {}
    for it in items:
        by = [s["name"] for s in conf if _explains(s, it)]
        if by:
            explained[it] = by
        else:
            unexplained.append(it)
            offers[it] = [s["name"] for s in open_ if _explains(s, it)]
    return explained, unexplained, offers


def coverage_text(items, suspects):
    """One or two plain lines for the screen and the plan; '' until something is confirmed or when the case has no items."""
    if not items or not any(s.get("state") == "confirmed" for s in suspects):
        return ""
    explained, unexplained, offers = coverage(items, suspects)
    if not unexplained:
        return "Coverage: the confirmed fault(s) account for every code and symptom in the case."
    parts = []
    for it in unexplained:
        parts.append(it + (f" (open suspect that claims it: {', '.join(offers[it])})" if offers[it] else
                           " (no open suspect claims it)"))
    return "Coverage: NOT yet explained by what you confirmed: " + "; ".join(parts) + "."


def results_text(suspects):
    """What the mechanic settled on the Suspects screen, for the next prompt and the case."""
    lines = []
    for s in suspects:
        if s.get("state") in ("confirmed", "ruled out") or s.get("result"):
            lines.append(f"- {s['name']}: {(s.get('state') or STATES[0]).upper()}"
                         + (f"; measured/seen: {s['result']}" if s.get("result") else ""))
    return "\n".join(lines)


def merge_results(old, new):
    """Results from earlier rounds plus this round's (a suspect's newest line wins)."""
    seen, out = set(), []
    for ln in (new or "").splitlines() + (old or "").splitlines():
        key = _norm(ln.split(":", 1)[0])
        if ln.strip() and key not in seen:
            seen.add(key)
            out.append(ln)
    return "\n".join(out)


def issues_text(confirmed, note=""):
    """The confirmed suspects in the old verdict's ISSUE format, so everything that reads final_verdict (records,
    the Office app's 'Pull from deck records', the repair and parts screens) keeps working."""
    n = len(confirmed)
    out = [f"SUMMARY: {n} confirmed fault{'s' * (n != 1)}, confirmed by the mechanic's own tests on the Suspects "
           "screen: " + "; ".join(s["name"] for s in confirmed) + "." + (" " + note if note else "")]
    for i, s in enumerate(confirmed, 1):
        out.append(f"=== ISSUE {i}: {s['name']} ===")
        out.append("WHY HERE: " + " ".join((s.get("WHY") or "confirmed by test").split()))
        if s.get("EVIDENCE"):
            out.append("FOR: " + " ".join(s["EVIDENCE"].split()))
        out.append("TEST: confirmed by the mechanic" + (f": {s['result']}" if s.get("result") else ""))
        out.append("REPAIR: " + (s.get("REPAIR") or s["name"]))
        out.append("PARTS: " + (s.get("PARTS") or "none"))
    return "\n".join(out)


# Tool nouns. Words that are also instructions or places are only taken in their tool sense: 'press' as a machine
# ('hydraulic press', 'press tool'), not 'Press the release tab'; 'stand' as 'jack stand', not 'Stand the vehicle';
# 'driver' as a tool, not 'driver side' / 'driver's seat'.
TOOL_LINE = re.compile(r"(?i)\b(special tools?|ST\s*[:(]?\s*\d|socket|wrench|puller|installer|remover|gauge|tester|"
                       r"scan tool|multimeter|voltmeter|ohmmeter|torque wrench|adapter|compressor|pliers|"
                       r"(?:hydraulic|arbor|bench|shop)\s+press|press\s+(?:tool|plate)|"
                       r"(?:jack|engine|axle|safety|support)\s+stands?|"
                       r"(?<!press the )(?<!push the )jack(?!\s+up\b)|"
                       r"(?:bearing|seal|bushing|pin|punch|impact|screw)\s*driver|driver(?!'s|s'|\s+(?:side|seat|door|window)))\b")


def tools_from_manual(pages):
    """Lines of the chosen manual pages that name a tool, as printed, each with its page tag.
    pages: [text beginning with its '[FSM: ...]' tag line]. -> [(line, tag)]"""
    out, seen = [], set()
    for text in pages:
        tag, _, body = text.partition("\n")
        for ln in body.splitlines():
            ln = ln.strip(" -•*\t")
            if 8 <= len(ln) <= 220 and TOOL_LINE.search(ln) and _norm(ln) not in seen:
                seen.add(_norm(ln))
                out.append((ln, tag))
    return out[:20]


_LABOR_FILLER = {"replace", "remove", "install", "clean", "inspect", "repair", "check", "test", "assembly", "unit"}
_LABOR_ABBREV = {
    "maf": ("mass air flow", "air flow meter", "air flow"),
    "o2": ("oxygen",),
    "iac": ("idle air control",),
    "tps": ("throttle position",),
    "ect": ("coolant temperature", "coolant temp"),
    "ckp": ("crankshaft position",),
    "cmp": ("camshaft position",),
    "pcv": ("positive crankcase ventilation", "crankcase ventilation"),
    "egr": ("exhaust gas recirculation",),
    "map": ("manifold absolute pressure", "manifold pressure"),
    "evap": ("evaporative",),
    "abs": ("anti-lock",),
    "vvt": ("variable valve timing",),
    "vct": ("variable camshaft timing",),
    "cat": ("catalytic converter",),
    "app": ("accelerator pedal",),
}


def _word_re(w):
    """w as a whole word (or its plural): 'cat' finds 'cat' / 'cats', never 'indicator' or 'lubricate'."""
    return re.compile(rf"(?<![a-z0-9]){re.escape(w)}(?:s|es)?(?![a-z0-9])")


def _labor_query(con, words, model=None, year=None):
    sql = ("SELECT DISTINCT l.operation, l.hours FROM labor l WHERE l.hours IS NOT NULL AND "
           + " AND ".join("lower(l.operation) LIKE ?" for _ in words))
    args = [f"%{w}%" for w in words]
    if model and year:
        sql += (" AND l.section_id IN (SELECT sv.section_id FROM section_vehicle sv JOIN vehicle v "
                "ON v.id = sv.vehicle_id WHERE v.model = ? AND v.year = ?)")
        args += [model, year]
    rows = con.execute(sql + " LIMIT 2000", args).fetchall()          # LIKE only narrows; words are matched below
    res = [_word_re(w) for w in words]
    return [r for r in rows if all(rx.search((r[0] or "").lower()) for rx in res)]


def _labor_rank(op, words):
    """Best match first: fewest words in the operation that the job didn't ask for, then the shorter name."""
    ow = [w for w in re.findall(r"[a-z0-9]+", op.lower()) if w not in _LABOR_FILLER]
    extra = sum(1 for w in ow if not any(_word_re(q).fullmatch(w) for q in words))
    return (extra, len(op))


def labor_ops(kb_db, term, model=None, year=None, limit=4):
    """CHARM labour-time rows for a job on one car, as printed: ['<operation>: 1.2 h [CHARM labor table]']."""
    import os
    import sqlite3
    raw_words = [w for w in re.findall(r"[a-z0-9]{2,}", (term or "").lower()) if w not in _LABOR_FILLER][:5]
    words = [w for w in raw_words if len(w) >= 3 or w in _LABOR_ABBREV]
    if not words or not kb_db or not os.path.isfile(os.path.expanduser(kb_db)):
        return []
    candidates = []
    for w in words:                     # the spelled-out names first: CHARM writes "Mass Air Flow", not "MAF"
        if w in _LABOR_ABBREV:
            rest = [x for x in words if x != w]
            for syn in _LABOR_ABBREV[w]:
                cand = (syn.split() + rest)[:6]
                candidates.append(cand)
                if "sensor" in cand and len(cand) > 2:
                    candidates.append([x for x in cand if x != "sensor"])
    candidates.append(words)
    rows, used = [], words
    try:
        con = sqlite3.connect(f"file:{os.path.expanduser(kb_db)}?mode=ro", uri=True)
        try:
            for cand in candidates:
                rows = _labor_query(con, cand, model=model, year=year)
                if rows:
                    used = cand
                    break
        finally:
            con.close()
    except sqlite3.Error:
        return []
    rows.sort(key=lambda r: _labor_rank(r[0], used))
    return [f"{op}: {h:g} h [CHARM labor table]" for op, h in rows[:limit]]


def pack_html(vehicle, issues, title="Repair pack"):
    """The mechanic's / DIY client's repair pack as one HTML page. issues: [{name, why, confirmed_by, tools, owner_tools,
    parts, specs, labor, procedure_html, credit}]; all values are DB text as printed, already chosen on screen."""
    e = html.escape
    out = ["<!doctype html><meta charset='utf-8'><title>" + e(title) + "</title>",
           "<style>body{font-family:sans-serif;max-width:900px;margin:2em auto;line-height:1.45}h2{border-bottom:2px solid #444}"
           ".src{color:#555;font-size:.85em}.owner{color:#8a5a00}img{max-width:100%}pre{white-space:pre-wrap;font-family:inherit}"
           "</style>", f"<h1>{e(title)}: {e(vehicle)}</h1><p class='src'>Made {time.strftime('%Y-%m-%d %H:%M')}. Faults "
           "below were confirmed by the mechanic's own tests. Procedure text, specs and part numbers are copied from the "
           "service manual data as printed.</p>"]
    for i, x in enumerate(issues, 1):
        out.append(f"<h2>{i}. {e(x['name'])}</h2>")
        if x.get("why"):
            out.append(f"<p>{e(x['why'])}</p>")
        out.append(f"<p><b>Confirmed by:</b> {e(x.get('confirmed_by') or 'the mechanic')}</p>")
        for head, key, cls in (("Tools named in the manual", "tools", ""), ("Tools owners used (owner reports, not the "
                               "manual)", "owner_tools", "owner"), ("Parts", "parts", ""), ("Specs", "specs", ""),
                               ("Labour time", "labor", "")):
            if x.get(key):
                out.append(f"<h3>{head}</h3><ul class='{cls}'>" + "".join(f"<li>{e(v)}</li>" for v in x[key]) + "</ul>")
        if x.get("procedure_html"):
            out.append("<h3>Procedure (service manual, as printed)</h3>" + x["procedure_html"])
        if x.get("credit"):
            out.append(f"<p class='src'>{e(x['credit'])}</p>")
    return "\n".join(out)


def log_feedback(path, record):
    """One line per Suspects round the mechanic acted on (submit, re-rank, none of these): the case, the prompt, the
    model's raw answer, each suspect's tick and measurement. Local file; later the fine-tune set's real examples
    (confirmed = right, ruled out = a real wrong answer). Never raises."""
    try:
        import os
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a") as f:
            f.write(json.dumps(dict(record, t=time.strftime("%Y-%m-%d %H:%M:%S"))) + "\n")
    except OSError as e:
        print(f"feedback log not written: {e}")


def credit(tag):
    """Source and credit line for a manual page handed to a client (manual text is fine with the
    citation and credit to its owner)."""
    m = TAG_RE.search(tag or "")
    if not m:
        return ""
    kind = "factory service manual" if m.group(1) == "FSM" else "service manual data (CHARM)"
    return (f"Source: {m.group(2).strip()} ({kind}). Text and pictures belong to the vehicle's manufacturer / the "
            "manual's publisher; reproduced here only for this repair on this vehicle.")


def office_packet(vehicle_info, vehicle, confirmed, ruled_out, per_issue, customer_text=""):
    """The job packet for the Office app (bizdeck): what was found, what was tested, the labour operations and parts
    to quote. No prices decided here; Office does the money. per_issue: {index: {procedure, labor, parts, specs}}."""
    issues = []
    for i, s in enumerate(confirmed):
        x = per_issue.get(i, {})
        issues.append({"name": s["name"], "repair": s.get("REPAIR") or s["name"],
                       "why": " ".join((s.get("WHY") or "").split()),
                       "confirmed_by": s.get("result") or "mechanic's test",
                       "tests_offered": tests_of(s),
                       "manual_procedure": x.get("procedure", ""),
                       "labor_ops": x.get("labor", []), "parts": x.get("parts", [])})
    return {"kind": "cyberdeck_job_packet", "version": 1, "made": time.strftime("%Y-%m-%d %H:%M"),
            "vehicle": vehicle, "vehicle_info": vehicle_info, "issues": issues,
            "ruled_out": [{"name": s["name"], "result": s.get("result", "")} for s in ruled_out],
            "customer_explanation": customer_text}


def packet_text(p):
    """The packet as plain text for the Office app's Findings box."""
    out = [f"JOB PACKET  {p['vehicle']}  ({p['made']})", ""]
    for i, x in enumerate(p["issues"], 1):
        out.append(f"{i}. {x['name']}")
        out.append(f"   Work called for: {x['repair']}")
        out.append(f"   Confirmed by: {x['confirmed_by']}")
        if x["manual_procedure"]:
            out.append(f"   Manual procedure: {x['manual_procedure']}")
        for op in x["labor_ops"]:
            out.append(f"   Labour: {op}")
        for part in x["parts"]:
            out.append(f"   Part: {part}")
    if p["ruled_out"]:
        out += ["", "Tested and ruled out:"]
        out += [f" - {r['name']}" + (f": {r['result']}" if r["result"] else "") for r in p["ruled_out"]]
    if p.get("customer_explanation"):
        out += ["", "For the customer:", p["customer_explanation"].strip()]
    return "\n".join(out)


def packet_json(p):
    return json.dumps(p, indent=2)
