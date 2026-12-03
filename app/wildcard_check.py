"""Source check for /wildcard answers (stdlib only).

The ideas may be long shots; the facts under them may not be invented (catches invented parts, pins, and anecdotes not present in the provided sources). This marks, never
deletes: every number with a unit, pin/terminal/connector reference and page cite that is not in the text the model
was given, and every first-hand anecdote (the model has seen no cars). Wording rules only, no part or cause lists.
"""
import re

UNIT = (r"(?:mV|V|kΩ|MΩ|Ω|k ?ohms?|ohms?|mA|A|kPa|psi|inHg|mmHg|%|rpm|°C|°F|N·m|Nm|ft-lbs?|in-lbs?|mm|ms|Hz|g/s|"
        r"miles|mi|km)")
NUM_UNIT = re.compile(rf"(?<![\w.])[+-]?\d+(?:[.,]\d+)?(?:\s*(?:-|–|to)\s*[+-]?\d+(?:[.,]\d+)?)?\s*{UNIT}(?![A-Za-z])")
PIN = re.compile(r"\b(?:pin|terminal|cavity)\s*(?:#|no\.?\s*)?[A-Z]?\d+\b|\b[A-Z]\d{2,3}\s*[-/]\s*\d{1,3}\b"
                 r"|\bconnector\s+[A-Z]?\d+\b", re.I)
PAGE = re.compile(r"\bp(?:age|\.)\s*(\d{1,4})\b", re.I)
FLOAT = re.compile(r"[+-]?\d+(?:[.,]\d+)?")
ANECDOTE = re.compile(r"\b(?:I(?:'ve| have)? (?:seen|fixed|had)|seen (?:it|this) (?:on|in|before|many)|"
                      r"(?:it|this)(?:'s| has) happened before|in my experience|trust me|yes, this works|"
                      r"works every time|every (?:mechanic|tech) knows)\b[^.\n]*", re.I)


NOT_A_VALUE = re.compile(r"\b[PBCU][0-9][0-9A-F]{3}\b|\bp(?:age|\.)\s*\d{1,4}\b|\b(?:19|20)\d\d\b|"
                         r"\b[A-Z0-9]*\d[A-Z0-9]*-[A-Z0-9-]{3,}\b", re.I)


def _nums(text, values_only=False):
    """Numbers in text. values_only: only the ones that can be a reading or a spec (next to a unit, in a
    table cell, or in a range), with codes, page numbers and years left out."""
    text = text or ""
    if values_only:
        text = NOT_A_VALUE.sub(" ", text)
        keep = [m.group(0) for m in NUM_UNIT.finditer(text)]
        for cell in re.findall(r"\|\s*([^|\n]{1,40}?)\s*(?=\|)", text):
            if re.fullmatch(r"[+-]?\d[\d.,]*(?:\s*(?:-|–|—|to)\s*[+-]?\d[\d.,]*)?(?:\s*[^\d\s]{1,6})?", cell):
                keep.append(cell)
        keep += re.findall(r"(?<![\w.])[+-]?\d+(?:[.,]\d+)?\s*(?:-|–|—|to)\s*[+-]?\d+(?:[.,]\d+)?(?![\w-])", text)
        text = " ".join(keep)
    out = set()
    for m in FLOAT.finditer(text):
        try:
            out.add(round(abs(float(m.group(0).replace(",", "."))), 4))
        except ValueError:
            pass
    return out


def _norm(s):
    return re.sub(r"[\s#.\-/]+", "", s.lower())


def check(answer, sources):
    """Problems in answer, as short lines; [] when every fact-shaped item is in sources (the case summary plus the
    manual/card/community text the model was given)."""
    if not answer:
        return []
    known, flat = _nums(sources, values_only=True), _norm(sources or "")
    probs = []
    for m in NUM_UNIT.finditer(answer):
        vals = _nums(m.group(0))
        if vals and not vals <= known:
            probs.append(f"'{m.group(0).strip()}' is not in the case or the manual/owner text it was given")
    for m in PIN.finditer(answer):
        cp = re.match(r"([A-Z]\d{2,3})\s*[-/]\s*(\d{1,3})$", m.group(0).strip(), re.I)
        if cp and re.search(rf"\b{cp.group(1)}\s*\|\s*{cp.group(2)}\s*\|", sources or "", re.I):
            continue
        if _norm(m.group(0)) not in flat:
            probs.append(f"'{m.group(0).strip()}' (pin/connector) is not in the manual text it was given")
    for m in PAGE.finditer(answer):
        if not re.search(rf"p(?:age|\.)\s*{m.group(1)}\b", sources or "", re.I):
            probs.append(f"page {m.group(1)} is not a page it was given")
    for m in ANECDOTE.finditer(answer):
        probs.append(f"anecdote, no source: '{m.group(0).strip()[:70]}'")
    return list(dict.fromkeys(probs))


IDEA = re.compile(r"(?m)^\s*(?:\*\*)?\s*(\d)[.)]\s*(?:\*\*)?\s*(.+?)(?:\*\*)?\s*$")


def ideas(answer, n=5):
    """The numbered cause lines ('1. ...' or '**1. ...**'), for the per-idea manual lookup."""
    return [(int(a), re.sub(r"[*_`]", "", b).strip()) for a, b in IDEA.findall(answer or "")][:n]


FAULT_WORDS = set("short leak leaks fault failure wear crack cracks cracked leaking leaky collapsed stuck sticking seized worn weak failing failed intermittent partial "
                  "partially loose broken bad faulty clogged restricted dirty corroded shorted open chafed pinched "
                  "swollen bent warped slipping slow lazy sluggish marginal degraded contaminated fouled flooded "
                  "frozen binding dragging noisy early late high low excessive insufficient wrong incorrect "
                  "misadjusted misaligned mismatched aftermarket cheap counterfeit a an the its one two".split())
_SPLIT = re.compile(r"\s+(?:on|in|at|from|with|without|due to|because of|causing|caused by|leading to|after|before|"
                    r"during|under|near|behind|inside|into|to|for|of|that|which|and|or|while|when|under)\s+|[,;:()\-–—/]",
                    re.I)


def part_phrases(idea, max_words=4):
    """The noun phrases an idea leans on, for the 'does this car's manual name it' check: the idea split at
    prepositions and punctuation, fault words removed, 1-4 word pieces kept. 'Collapsed hydraulic lifter on
    cylinder 3' -> ['hydraulic lifter', 'cylinder 3']. Wording only; no part list, no cause list."""
    out = []
    for chunk in _SPLIT.split(idea or ""):
        words = [w for w in re.findall(r"[A-Za-z0-9][A-Za-z0-9'.]*", chunk or "")
                 if w.lower() not in FAULT_WORDS]
        words = [w for w in words if len(w) > 2 or w.isdigit()]
        if not words or len(words) > max_words or all(w.isdigit() for w in words):
            continue
        ph = " ".join(words).strip(".")
        if len(ph) >= 4 and ph.lower() not in {x.lower() for x in out}:
            out.append(ph)
    return out
