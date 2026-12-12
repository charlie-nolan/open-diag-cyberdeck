"""Match a part name as people write it ('exhaust manifold gaskets', 'gasket, exhaust manifold', 'MAF sensor') to
the part names in one car's own CHARM parts catalog (labor rows with an OEM part number in kb/<make>.db).

Only the catalog's own words are used: no synonym table, no part list, nothing make- or car-specific.

    normalize(text)                      lowercase singular tokens
    match(kb_db, query, model, year, engine)   ranked catalog rows: name, part number, price, score, full
    names(kb_db, query, model, year, engine)   ranked distinct catalog names (for a search box and its picks)
    best_name(kb_db, phrases, model, year, engine)   (best catalog name or '', ranked picks) over several phrases

A row is "full" when every word of the query that the catalog knows is in its name and the query's head noun is
its head noun too. match() returns only full rows when there are any; otherwise the closest rows that still carry
the query's head noun (a shorter subset: 'exhaust manifold gasket' -> 'Exhaust Gasket'). Nothing comes back when
the catalog has no part with the head noun: empty beats wrong.
"""
import functools
import math
import os
import re
import sqlite3

from .interchange import is_part_number, pn_from_raw

FILLER = frozenset(
    "a an the of for with and or to on in at from by as is are be it its this that new oem genuine replacement "
    "replace replaced replacing install installed reinstall renew repair repaired check inspect clean test order "
    "buy fix leaking leak leaky bad faulty failed failing broken worn cracked damaged blown loose stuck noisy "
    "possible probably likely suspect suspected cyl cylinder qty quantity x".split())
SOFT = frozenset(
    "left right front rear upper lower inner outer inside outside side center centre middle bank both lh rh "
    "driver passenger set kit assembly assy complete pair each one two three four no number all".split())
STRUCTURAL = re.compile(r"(?i)^(?:parts?|replace|r\s*&\s*r|remove\s*(?:&|and)\s*replace|standard hours|notes?|"
                        r"to (?:r\s*&\s*r|replace)\b.*|order by .*|includes?:.*)$")
KEEP_S = ("ss", "us", "is", "ys")


def singular(w):
    if len(w) <= 3 or w.endswith(KEEP_S) or not w.endswith("s"):
        return w
    if w.endswith("ies") and len(w) > 4:
        return w[:-3] + "y"
    if w.endswith(("ches", "shes", "sses", "xes", "zes")):
        return w[:-2]
    return w[:-1]


def normalize(text):
    """Lowercase singular word tokens: 'Exhaust Manifold Gaskets (x2)' -> ['exhaust', 'manifold', 'gasket', 'x2']."""
    t = (text or "").lower().replace("&", " and ")
    return [singular(w) for w in re.findall(r"[a-z0-9]+", t)]


def _soft(w):
    return w in SOFT or w[:1].isdigit() or bool(re.fullmatch(r"x\d+", w))


def _segments(op):
    return [s.strip() for s in (op or "").split(" > ") if s.strip()]


@functools.lru_cache(maxsize=8)
def _make_info(kb_db, mtime):
    """(top-level categories, every word in the make's parts catalog). Categories come from the data: first path
    segments that also follow a vehicle prefix somewhere ('2 Ton Van V8 > Powertrain Management > ...'); every first
    segment when no row has a prefix."""
    con = sqlite3.connect(f"file:{kb_db}?mode=ro", uri=True)
    try:
        firsts, later, vocab = set(), set(), set()
        for (op,) in con.execute("SELECT DISTINCT operation FROM labor WHERE part_number IS NOT NULL OR price IS NOT NULL"):
            segs = _segments(op)
            if segs:
                firsts.add(segs[0])
                later.update(segs[1:3])
                vocab.update(normalize(op))
    finally:
        con.close()
    cats = firsts & later
    return frozenset(cats or firsts), frozenset(vocab)


class Catalog(list):
    """[Entry] for one car, with the whole make's catalog words in .vocab."""
    vocab = frozenset()


def _seg_head(seg):
    """A catalog name's head noun: the last word before any comma or bracket ('Gasket, Drain (Denso)' -> 'gasket',
    'Exhaust Manifold Gaskets' -> 'gasket')."""
    first = re.split(r"[,(]", seg, maxsplit=1)[0]
    words = [w for w in normalize(first) if not _soft(w) and w not in FILLER]
    return words[-1] if words else ""


class Entry:
    __slots__ = ("op", "pn", "price", "core", "ctx", "seq", "head", "name", "key", "group")

    def __init__(self, op, pn, price, cats):
        segs = _segments(op)
        cat = next((i for i, s in enumerate(segs) if s in cats), 0)
        end = cat + 2 if len(segs) - (cat + 2) >= 2 else min(cat + 1, max(len(segs) - 1, 0))
        ctx_segs, rest = segs[:end], [s for s in segs[end:] if not STRUCTURAL.match(s)]
        rest = rest or segs[end:] or segs[-1:]
        self.op, self.pn, self.price = op, pn, price
        self.seq = [w for s in rest for w in normalize(s) if w not in FILLER]
        self.core = frozenset(w for w in self.seq if not _soft(w))
        self.ctx = frozenset(w for s in ctx_segs[cat + 1:] for w in normalize(s) if w not in FILLER) - self.core
        group = rest[0]
        gw = set(normalize(group))
        self.group = frozenset(w for w in normalize(group) if not _soft(w) and w not in FILLER)
        self.head = {h for h in [_seg_head(group)] if h}
        detail, key_detail = [], []
        for s in rest[1:]:
            sw = [w for w in normalize(s) if w not in FILLER]
            if not sw or set(sw) <= gw:
                continue
            detail.append(s)
            new = [w for w in sw if w not in gw and not _soft(w)]
            if new:
                key_detail.append(s)
                h = _seg_head(s)
                if h:
                    self.head.add(h)
        self.name = " · ".join([group] + detail)
        self.key = " · ".join([group] + key_detail)


def _car_vehicle_ids(con, model, year, engine):
    if not (model and year):
        return None
    rows = con.execute("SELECT id, engine FROM vehicle WHERE lower(replace(replace(model, '-', ''), ' ', '')) = ? "
                       "AND year = ?", (re.sub(r"[\s-]", "", str(model).lower()), int(year))).fetchall()
    ids = [i for i, _ in rows]
    if engine and ids:
        want = set(re.findall(r"\d\.\d|[a-z]{1,3}\d{2,4}[a-z]?", engine.lower()))
        keep = [i for i, e in rows if want and want & set(re.findall(r"\d\.\d|[a-z]{1,3}\d{2,4}[a-z]?", (e or "").lower()))]
        return keep, ids
    return ids, ids


def _rows(con, where, args, limit):
    sql = ("SELECT DISTINCT l.operation, l.part_number, l.raw, l.price FROM labor l "
           "WHERE (l.part_number IS NOT NULL OR l.price IS NOT NULL)" + where + f" LIMIT {int(limit)}")
    out = []
    for op, pn, raw, price in con.execute(sql, args):
        pn = pn if is_part_number(pn) else pn_from_raw(raw)
        if pn:
            out.append((op, pn.replace(" ", "").upper(), price))
    return out


def catalog(kb_db, model=None, year=None, engine=None, query=""):
    """[Entry] for one car (model + year, engine when it narrows the list), else for the whole make DB pre-filtered
    by the query's words."""
    kb_db = os.path.expanduser(kb_db)
    cats, vocab = _make_info(kb_db, os.path.getmtime(kb_db))
    con = sqlite3.connect(f"file:{kb_db}?mode=ro", uri=True)
    try:
        ids = _car_vehicle_ids(con, model, year, engine)
        rows = []
        if ids is not None:
            for vids in ([ids[0], ids[1]] if ids[0] != ids[1] else [ids[0]]):
                if not vids:
                    continue
                q = ",".join("?" * len(vids))
                rows = _rows(con, f" AND l.section_id IN (SELECT section_id FROM section_vehicle WHERE vehicle_id IN ({q}))",
                             list(vids), 20000)
                if rows:
                    break
        else:
            stems = sorted({w[:-1] if len(w) > 4 else w for w in normalize(query)
                            if w not in FILLER and not _soft(w) and len(w) >= 3})
            if stems:
                rows = _rows(con, " AND (" + " OR ".join("lower(l.operation) LIKE ?" for _ in stems) + ")",
                             [f"%{s}%" for s in stems], 20000)
    finally:
        con.close()
    out = Catalog(Entry(op, pn, price, cats) for op, pn, price in rows)
    out.vocab = vocab
    return out


def _query(text, vocab, make_vocab=frozenset()):
    """(core words, soft words, head word) of a query. The head noun is the last core word of the first chunk;
    chunks are split at commas and at 'for/of/on/to/from', so 'gasket, exhaust manifold' and 'gasket for the
    exhaust manifold' have head 'gasket'. Two words the catalog writes as one ('crank shaft' -> 'crankshaft') are
    joined; one word the catalog writes as two is split. Brackets are notes and are dropped. A word the make's
    catalog never uses counts only when it is the head or the word right before it ('maf sensor'); elsewhere it is a
    soft word ('upstream o2 sensor')."""
    text = re.sub(r"\([^)]*\)?", " ", text or "")
    chunks = re.split(r",|;|\s(?:for|of|on|to|from)\s", " " + text.lower() + " ")
    toks_by_chunk = []
    for ch in chunks:
        toks = [w for w in normalize(ch) if w not in FILLER]
        i, out = 0, []
        while i < len(toks):
            if i + 1 < len(toks) and toks[i] + toks[i + 1] in vocab and toks[i] not in vocab:
                out.append(toks[i] + toks[i + 1])
                i += 2
                continue
            w = toks[i]
            if w not in vocab and not _soft(w):
                split = next(((w[:k], w[k:]) for k in range(3, len(w) - 2) if w[:k] in vocab and w[k:] in vocab), None)
                if split:
                    out.extend(split)
                    i += 1
                    continue
            out.append(w)
            i += 1
        toks_by_chunk.append(out)
    head = next((ch_core[-1] for ch_core in ([w for w in ch if not _soft(w)] for ch in toks_by_chunk) if ch_core), "")
    first = next(([w for w in ch if not _soft(w)] for ch in toks_by_chunk if any(not _soft(w) for w in ch)), [])
    near = first[-2] if len(first) > 1 else ""
    flat = [w for ch in toks_by_chunk for w in ch]
    core, soft = [], []
    for w in dict.fromkeys(flat):
        if _soft(w) or (w not in vocab and w not in make_vocab and w not in (head, near)):
            soft.append(w)
        else:
            core.append(w)
    return core, soft, head


def _acronym(word, seq, head=""):
    """True when the catalog name spells the word with the first letters of consecutive words ('maf' ->
    'mass air flow'), right before the query's head noun when the word isn't the head itself. Digits in a short
    word are left out ('o2' -> the word before the head starts with 'o')."""
    letters = re.sub(r"\d", "", word)
    if not letters.isalpha() or len(word) > 5 or len(letters) < (1 if letters != word else 2):
        return False
    initials, n = "".join(w[0] for w in seq), len(letters)
    for i in range(len(seq) - n + 1):
        if initials[i:i + n] == letters and (not head or head == word or (i + n < len(seq) and seq[i + n] == head)):
            return True
    return False


def _score(e, core, soft, head, weight, known):
    """(score, full, head_ok, matched) or None when the row is no answer: a partial row whose own part name has a
    word the query doesn't (it names another part: 'Intake Manifold Gasket' for 'exhaust manifold gasket')."""
    got, missing = 0.0, 0.0
    matched = []
    for w in core:
        wt = weight(w)
        if w in e.core or (w not in known and _acronym(w, e.seq, head)):
            got += wt
            matched.append(w)
        elif w in e.ctx:
            got += 0.3 * wt
            missing += 0.7 * wt
        else:
            missing += wt
    total = got + missing
    cov = got / total if total else 0.0
    head_ok = (not head) or head in e.head or (head not in known and _acronym(head, e.seq, head))
    full = head_ok and len(matched) == len(core)
    if not full and len(matched) < len(core) and e.group - set(core):
        return None
    extra = len(e.core - set(core))
    q_soft = [w for w in soft if w in SOFT]
    soft_hit = sum(w in e.seq for w in q_soft) / len(q_soft) if q_soft else 0.0
    seq_core = [w for w in e.seq if w in set(core)]
    contiguous = 1.0 if len(core) > 1 and " ".join(core) in " ".join(seq_core) else 0.0
    score = cov + 0.1 * soft_hit + 0.05 * contiguous - 0.02 * extra
    if not head_ok:
        score *= 0.4
    return score, full, head_ok, matched


def _rank(entries, query, loose=False):
    """[(score, full, matched words, Entry)] best first. With loose, when nothing passes, rows whose own head noun is
    the query's head, that share one more of its words and miss only words the make's catalog never uses come back
    (full False, score under 0.34) so a person can pick: the query had a word the catalog doesn't use ('coolant temp sensor' where the catalog says 'Sensor Assembly
    Water Temperature')."""
    if not entries:
        return []
    df = {}
    for e in entries:
        for w in e.core:
            df[w] = df.get(w, 0) + 1
    known = set(df) | {w for e in entries for w in e.ctx}
    core, soft, head = _query(query, known, getattr(entries, "vocab", frozenset()))
    if not core:
        return []
    n = len(entries)
    avg = sum(math.log(1 + n / (1 + d)) for d in df.values()) / max(len(df), 1)

    def weight(w):
        return math.log(1 + n / (1 + df[w])) if w in df else avg

    if head and head not in known and not any(_acronym(head, e.seq) for e in entries):
        return []
    out = []
    for e in entries:
        got = _score(e, core, soft, head, weight, known)
        if got is None:
            continue
        score, full, head_ok, matched = got
        if head_ok and score >= 0.34:
            out.append((score, full, matched, e))
    out.sort(key=lambda x: (-x[1], -x[0], len(x[3].name), x[3].pn))
    if any(f for _, f, _, _ in out):
        out = [x for x in out if x[1]]
    if not out and loose and head:
        q_soft = [w for w in soft if w in SOFT]
        others = set(core) - {head}
        make_vocab = getattr(entries, "vocab", frozenset()) | known
        out = [(0.2 + 0.1 * (sum(w in e.seq for w in q_soft) / len(q_soft) if q_soft else 0.0), False, [head], e)
               for e in entries if head in e.head and others & (e.core | e.ctx)
               and all(w not in make_vocab for w in others - e.core)]
        out.sort(key=lambda x: (-x[0], len(x[3].name), x[3].pn))
    return out


def match(kb_db, query, model=None, year=None, engine=None, limit=12):
    """Ranked catalog rows for a part name on one car: [{name, operation, part_number, price, score, full,
    matched}], one per part number."""
    q = (query or "").strip()
    if not q:
        return []
    out, seen = [], set()
    for score, full, matched, e in _rank(catalog(kb_db, model, year, engine, q), q):
        if e.pn in seen:
            continue
        seen.add(e.pn)
        out.append({"name": e.name, "key": e.key, "operation": e.op, "part_number": e.pn, "price": e.price,
                    "score": round(score, 3), "full": full, "matched": matched})
        if len(out) >= limit:
            break
    return out


def names(kb_db, query, model=None, year=None, engine=None, limit=8, entries=None):
    """Ranked distinct catalog names for a part name on one car: [{name, score, full, loose, count}] where count is
    how many part numbers sit under that name and loose marks a name that only shares the head noun."""
    q = (query or "").strip()
    if not q:
        return []
    if entries is None:
        entries = catalog(kb_db, model, year, engine, q)
    best = {}
    for score, full, _, e in _rank(entries, q, loose=True):
        cur = best.get(e.key)
        if cur is None:
            best[e.key] = {"name": e.key, "score": round(score, 3), "full": full, "loose": score < 0.34,
                           "pns": {e.pn}}
        else:
            cur["pns"].add(e.pn)
    out = sorted(best.values(), key=lambda d: (-d["full"], -d["score"], len(d["name"])))
    for d in out:
        d["count"] = len(d.pop("pns"))
    return out[:limit]


def best_name(kb_db, phrases, model=None, year=None, engine=None, limit=8):
    """The catalog name to put in a part search box for a list of part phrases (most trusted first, e.g. the
    plan's PARTS items, then the object of its REPAIR line), and the other candidates as picks.
    Returns (name or '', [{name, score, full, loose, count, phrase}]). Between
    equals the earlier phrase wins. The name is '' when the best pick only shares the head noun (loose).
    When the best name's variants ('Bushing · 3 Door', 'Bushing · 2 Door, 4 Door') are also picks, the name is their
    shared part name, so the search lists every variant's part number. The earlier phrase wins, even with a
    closest-name match; a one-word phrase that fits several names ('gaskets')
    comes after every phrase that names one part."""
    phrases = [p.strip() for p in phrases if p and p.strip()]
    if not phrases:
        return "", []
    entries = None
    if model and year:
        entries = catalog(kb_db, model, year, engine)
    picks, seen = [], {}
    for rank, p in enumerate(phrases):
        found = names(kb_db, p, model, year, engine, limit=limit, entries=entries)
        vague = len([w for w in normalize(p) if w not in FILLER and not _soft(w)]) < 2 and len(found) > 1
        for d in found:
            d["phrase"], d["order"], d["vague"] = p, rank, vague
            old = seen.get(d["name"])
            if old is None:
                seen[d["name"]] = d
                continue
            keep, other = (d, old) if (d["full"], d["score"]) > (old["full"], old["score"]) else (old, d)
            if not other["vague"] and (keep["vague"] or other["order"] < keep["order"]):
                keep["phrase"], keep["order"] = other["phrase"], other["order"]
            keep["vague"] = keep["vague"] and other["vague"]
            seen[d["name"]] = keep
    picks = sorted(seen.values(), key=lambda d: (d["loose"], d["vague"], d["order"], -d["full"], -d["score"],
                                                 len(d["name"])))
    for d in picks:
        d.pop("order", None)
    if not picks or picks[0]["loose"]:
        return "", picks[:limit]
    name = picks[0]["name"]
    group = name.split(" · ")[0]
    if group != name and any(d is not picks[0] and not d["loose"] and d["name"].split(" · ")[0] == group for d in picks):
        name = group
    return name, picks[:limit]


BUY_VERBS = ("replace", "renew", "install", "fit", "swap", "change", "order", "buy", "new")
ACTION = re.compile(r"(?i)^\s*(?:re-?)?(?:replace|renew|install|reinstall|fit|swap|change|order|buy|remove|repair|"
                    r"rebuild|clean|inspect|check|test|tighten|torque|adjust|reseal|resurface|flush|bleed|refill|"
                    r"top up|lubricate|reconnect|secure|fix|machine|drain|fill|reset|clear|verify|retighten|"
                    r"re-?torque)\b")
TAIL = re.compile(r"(?i)\s+(?:if|as needed|per|with|to spec|to|on|at|for|from|in|using|because|so)\b.*$")


def _clauses(text):
    """(buy, plain, other) object phrases of a repair line: objects of clauses that buy a part ('replace',
    'install', ...), plain noun phrases, and objects of other actions ('retorque the nuts')."""
    t = re.sub(r"\([^)]*\)", " ", text or "")
    verbs = ACTION.pattern.replace("(?i)^\\s*", "", 1)
    clauses = re.split(r"(?i)[;:.]|,(?=\s*(?:and\s+|then\s+)?" + verbs + r")|\s+(?:and then|then|and|&)\s+(?=" + verbs + r")",
                       t)
    buy, plain, other = [], [], []
    for c in clauses:
        c = c.strip()
        verb = ACTION.match(c)
        obj = ACTION.sub("", c, count=1) if verb else c
        obj = TAIL.sub("", obj)
        for o in re.split(r"(?i)\s+(?:and|&|or)\s+|\s*,\s*|\s*/\s*", obj):
            words = [w for w in re.findall(r"[A-Za-z0-9][A-Za-z0-9-]*", o) if singular(w.lower()) not in FILLER]
            if not words:
                continue
            o = " ".join(words)
            v = verb.group(0).strip().lower() if verb else ""
            if verb is None:
                plain.append(o)
            elif v in BUY_VERBS or re.sub(r"^re-?", "", v) in BUY_VERBS:
                buy.append(o)
            else:
                other.append(o)
    return buy, plain, other


def _completed(p, others):
    """A one-word phrase ('gaskets') with the other phrases' words after a comma, else None."""
    core = [w for w in normalize(p) if w not in FILLER and not _soft(w)]
    if len(core) != 1:
        return None
    rest = [w for q in others if q != p for w in q.split() if singular(w.lower()) != core[0]]
    return p + ", " + " ".join(dict.fromkeys(rest)) if rest else None


def part_phrases(text):
    """Part phrases a repair line names, for the catalog match: the object of each clause, clauses that buy a part
    ('replace', 'install', ...) first, then plain noun phrases, then the rest ('retorque the nuts'). A one-word object
    ('gaskets') also comes back with the line's other nouns after a comma ('gaskets, exhaust manifold nuts'), so the
    match can use them without them becoming the head noun."""
    buy, plain, other = _clauses(text)
    phrases = list(dict.fromkeys(buy + plain + other))
    out = []
    for p in phrases:
        c = _completed(p, phrases)
        if c:
            out.append(c)
        out.append(p)
    return list(dict.fromkeys(out))


NONE_WORDS = ("none", "n/a", "na", "-", "none needed", "nothing", "no parts", "none required")


def plan_items(issues):
    """Every part a repair plan names: [{wording, phrases}], one per part. issues are dicts with the plan's PARTS
    text (comma/line separated) and REPAIR line. Each PARTS item is a part; so is each thing a REPAIR line says to
    replace/install that no PARTS item already names (all its words in an earlier part: 'gaskets' after 'exhaust
    manifold gaskets'). phrases are what part_match tries, best first; a one-word part also gets the words of the
    line's other actions ('replace gaskets' + 'retorque the exhaust manifold nuts')."""
    items, seen = [], set()

    def add(wording, context):
        key = frozenset(w for w in normalize(wording) if w not in FILLER and not _soft(w))
        if not key or any(key <= k for k in seen):
            return
        seen.add(key)
        phrases = [wording]
        c = _completed(wording, context)
        if c:
            phrases.append(c)
        items.append({"wording": wording, "phrases": phrases})

    for d in issues:
        field = re.split(r"\n\s*\n", (d.get("PARTS") or "").strip(), maxsplit=1)[0]
        named = []
        for raw in re.split(r"[,;\n]", field):
            raw = re.sub(r"\([^)]*\)?", " ", raw).strip(" .-*•\t")
            if not raw or raw.lower() in NONE_WORDS:
                continue
            raw = ACTION.sub("", raw, count=1).strip() or raw
            words = [w for w in raw.split() if singular(w.lower()) not in FILLER or w.lower() in ("and", "of")]
            if words:
                named.append(" ".join(words))
        buy, _, other = _clauses(d.get("REPAIR") or "")
        context = other
        for w in named:
            add(w, context)
        for w in buy:
            add(w, context)
    return items


def plan_parts(kb_db, issues, model=None, year=None, engine=None):
    """Every part of a repair plan on one car's catalog: [{wording, name, part_number, price, more, full}] in plan
    order. name/part_number are None when the car's catalog has no such part. more counts the other part numbers
    under the same name (sides, engines); the plan's own words pick the first ('rear', 'left'). Parts that come out
    as the same part number are one row, their wordings joined. A one-word part that fits several catalog names
    ('gaskets') gets no number: several is True and picks lists the names to choose from."""
    rows, by_pn = [], {}
    for it in plan_items(issues):
        name, picks = best_name(kb_db, it["phrases"], model, year, engine)
        found = []
        vague = bool(picks) and picks[0].get("vague")
        if name and not vague:
            first = match(kb_db, it["wording"], model, year, engine)
            found = first if first and first[0]["full"] and first[0]["key"].startswith(name) else []
            found = found or match(kb_db, name, model, year, engine)
        if not found:
            rows.append({"wording": it["wording"], "name": None, "part_number": None, "price": None, "more": 0,
                         "full": False, "picks": [d["name"] for d in picks], "several": vague})
            continue
        top = found[0]
        if top["part_number"] in by_pn:
            by_pn[top["part_number"]]["wording"] += "; " + it["wording"]
            continue
        row = {"wording": it["wording"], "name": name, "catalog": top["name"], "part_number": top["part_number"],
               "price": top["price"], "more": len(found) - 1, "full": top["full"], "picks": [], "several": False}
        by_pn[top["part_number"]] = row
        rows.append(row)
    return rows
