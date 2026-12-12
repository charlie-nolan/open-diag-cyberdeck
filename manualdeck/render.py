"""
HTML for the viewer pane (QTextBrowser's subset of HTML). Pure functions, no Qt, so they can be tested.
Links use made-up schemes the window handles: sec:<id>, dtc:<code>, kb:<id>, th:<id>, card:<src>|<code>|<model>|<y0>|<y1>,
pic:<name>. Pictures are drawn from document resources named img:<name> that the window adds.
"""
import html
import re
import urllib.parse

from manualdeck.store import KNOWLEDGE_KINDS

import theme as C

FIG_RE = re.compile(r"\[fig\]")
ALT_RE = re.compile(r'<img\s+alt="([^"]*)"\s*/?>', re.I)
DTC_LINK_RE = re.compile(r"\b([PCBU][0-3][0-9A-F]{3})\b")


def esc(s):
    return html.escape(str(s if s is not None else ""), quote=True)


def q(s):
    return urllib.parse.quote(str(s), safe="")


def clean_desc(s):
    """DTC descriptions in some CHARM builds start with ', ' (an empty first field). Shown without it."""
    return re.sub(r"^[\s,;:]+", "", s or "")


def chip(text, colour):
    return f'<span style="color:{colour}; border:1px solid {colour};">&nbsp;{esc(text)}&nbsp;</span>'


def _inline(s):
    """One escaped line: **bold**, the manual's picture descriptions, trouble codes as links."""
    s = esc(s)
    s = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", s)
    s = re.sub(r"&lt;img\s+alt=&quot;(.*?)&quot;\s*/?&gt;",
               lambda m: f'<i style="color:{C.MUTED}">[picture: {m.group(1)}]</i>', s)
    s = re.sub(r"&lt;br\s*/?&gt;", "<br>", s)
    s = DTC_LINK_RE.sub(lambda m: f'<a href="dtc:{m.group(1)}">{m.group(1)}</a>', s)
    return s


def _table(rows):
    out = [f'<table border="1" cellspacing="0" cellpadding="4" style="border-color:{C.AIR_CORPS};">']
    first = True
    for cells in rows:
        if all(re.fullmatch(r":?-{2,}:?", c.strip()) for c in cells if c.strip()) and any(cells):
            continue
        tag = "th" if first else "td"
        out.append("<tr>" + "".join(f"<{tag}>{_inline(c.strip())}</{tag}>" for c in cells) + "</tr>")
        first = False
    out.append("</table>")
    return "".join(out)


def _cells(line):
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|"):
        s = s[:-1]
    return s.split("|")


def body_html(body, fig_html):
    """A section body as HTML. fig_html(i) gives the i-th figure's HTML for each [fig] mark (or '')."""
    out, table, n_fig = [], [], 0
    lines = (body or "").split("\n")

    def flush():
        if table:
            out.append(_table(table))
            table.clear()

    for line in lines:
        s = line.strip()
        is_row = s.startswith("|") or s.count(" | ") >= 2
        if is_row:
            table.append(_cells(s))
            continue
        flush()
        if not s:
            out.append("<br>")
            continue
        parts = FIG_RE.split(s)
        if len(parts) > 1:
            seg = []
            for i, p in enumerate(parts):
                if p.strip():
                    seg.append(_inline(p))
                if i < len(parts) - 1:
                    seg.append(fig_html(n_fig))
                    n_fig += 1
            out.append("".join(seg) + "<br>")
            continue
        m = re.match(r"(#{1,6})\s+(.*)", s)
        if m:
            lvl = min(len(m.group(1)) + 1, 5)
            out.append(f"<h{lvl} style='color:{C.FOREST_TEXT}'>{_inline(m.group(2))}</h{lvl}>")
        else:
            out.append(_inline(s) + "<br>")
    flush()
    return "".join(out), n_fig


def page(title, source, body):
    return (f"<div style='font-family:sans-serif'>"
            f"<h2 style='color:{C.TEXT}'>{esc(title)}</h2>"
            f"<p>{source}</p>{body}</div>")


def section_html(sec, figs, img_names, pic_note=""):
    """figs: store.figures(sec). img_names: {figure name: resource name} for pictures that can be drawn now."""
    used = set()

    def fig(i):
        if i >= len(figs) or figs[i][2]:
            return ""
        name = figs[i][0]
        used.add(name)
        if name in img_names:
            return f'<br><a href="pic:{q(name)}"><img src="img:{q(name)}"></a><br>'
        return f'<br><i style="color:{C.GREY}">[figure {esc(name)}: file not on this machine]</i><br>'

    body, _ = body_html(sec["body"], fig)
    if sec["kind"] == "charm":
        src = chip("CHARM", C.PURPLE_TEXT)
    else:
        src = chip("FSM", C.PURPLE_TEXT) + f" {esc(sec['doc_title'])}" + (f", page {sec['page']}" if sec["page"] else "")
    if sec.get("part") and sec["part"] > 1:
        src += f" &nbsp;<span style='color:{C.MUTED}'>(part {sec['part']} of a split procedure)</span>"
    head = [src, f"<br><span style='color:{C.MUTED}'>{esc(sec['path'])}</span>"]
    if sec.get("cars"):
        cars = ", ".join(f"{esc(m)} {a}" + (f"-{b}" if b != a else "") for m, a, b in sec["cars"])
        head.append(f"<br><span style='color:{C.MUTED}'>Applies to: {cars}</span>")
    if sec.get("codes"):
        head.append("<br>Codes on this page: " + " ".join(f'<a href="dtc:{c}">{c}</a>' for c in sec["codes"]))
    extra = []
    rest = [f for f in figs if f[0] not in used]
    if rest:
        extra.append(f"<h3 style='color:{C.FOREST_TEXT}'>Pictures ({len(rest)})</h3>")
        for name, _, is_charm in rest:
            if name in img_names:
                extra.append(f'<a href="pic:{q(name)}"><img src="img:{q(name)}"></a><br><br>')
            else:
                why = pic_note if is_charm else "file not on this machine"
                extra.append(f'<i style="color:{C.GREY}">[{esc(name)}: {esc(why or "loading...")}]</i><br>')
    if sec.get("labor"):
        extra.append(f"<h3 style='color:{C.FOREST_TEXT}'>Labor and parts rows</h3>")
        extra.append(_table([["Operation", "Hours", "Part number", "Price"]] +
                            [[str(x if x is not None else "") for x in r] for r in sec["labor"]]))
    if sec.get("refs"):
        extra.append(f"<h3 style='color:{C.FOREST_TEXT}'>Referenced pages</h3>")
        for text, to in sec["refs"]:
            extra.append((f'<a href="sec:{to}">{esc(text)}</a>' if to else
                          f"{esc(text)} <i style='color:{C.GREY}'>(page not found in the DB)</i>") + "<br>")
    title = sec["title"] if sec["kind"] != "charm" else sec["path"].split(" > ")[-1]
    return page(title, "".join(head), body + "".join(extra))


def list_html(title, note, rows):
    """rows: [(href or '', text)]"""
    items = "".join((f'<a href="{h}">{esc(t)}</a>' if h else esc(t)) + "<br>" for h, t in rows)
    return page(title, f"<span style='color:{C.MUTED}'>{esc(note)}</span>", items or "<i>Nothing found.</i>")


def sec_line(row):
    sid, kind, path, page_ = row[:4]
    return ("CHARM: " if kind == "charm" else "FSM: ") + path + (f" (p.{page_})" if page_ else "")


def dtc_html(code, desc, rows, cards, n_threads):
    out = [f"<b>{esc(clean_desc(desc))}</b><br>" if desc else
           f"<i style='color:{C.GREY}'>No definition for {esc(code)} in this make's DB.</i><br>"]
    out.append(f"<h3 style='color:{C.FOREST_TEXT}'>Manual pages for this code ({len(rows)})</h3>")
    out += [f'<a href="sec:{r[0]}">{esc(sec_line(r))}</a><br>' for r in rows] or \
        [f"<i style='color:{C.GREY}'>No procedure linked to this code for the picked car.</i><br>"]
    if cards:
        out.append(f"<h3 style='color:{C.FOREST_TEXT}'>Baked cards</h3>")
        out += [f'<a href="{card_href(c)}">{esc(c[5] or c[1])} ({esc(c[2])} {c[3]}-{c[4]})</a><br>' for c in cards]
    if n_threads:
        out.append(f'<br><a href="comm:{q(code)}">Owner threads that mention {esc(code)} ({n_threads})</a>')
    return page(code, chip("TROUBLE CODE", C.AMBER), "".join(out))


def card_href(c):
    return "card:" + "|".join(q(x) for x in c[:5])


def knowledge_html(k):
    kinds = dict(KNOWLEDGE_KINDS)
    yrs = f"{k['year_min']}" + (f"-{k['year_max']}" if k.get("year_max") and k["year_max"] != k["year_min"] else "")
    src = chip(kinds.get(k["kind"], k["kind"]), C.PURPLE_TEXT) + f" {esc(k['ref'] or '')}"
    src += f"<br><span style='color:{C.MUTED}'>{esc(k['model'] or '')} {esc(yrs)}</span>"
    if k.get("miles"):
        src += f"<br><span style='color:{C.MUTED}'>Failed at {k['miles']:,} miles" + \
            (f", {esc(k['fail_date'])}" if k.get("fail_date") else "") + "</span>"
    if k.get("url"):
        src += f'<br><a href="{esc(k["url"])}">{esc(k["url"])}</a>'
    if k["kind"] == "forum_fix":
        src += f"<br><i style='color:{C.AMBER}'>Forum fix: one owner's report, not the manual.</i>"
    body, _ = body_html(k["body"], lambda i: "")
    return page(k["title"], src, body)


def thread_html(t):
    yr = f"{t['year'] or ''} {t['model'] or ''} {t['engine'] or ''}".strip()
    src = chip("OWNER THREAD", C.PURPLE_TEXT) + f" {esc(t['src'])} {esc(t['sub'] or '')}"
    src += f"<br><span style='color:{C.MUTED}'>{esc(yr)}" + (f", {esc(t['mileage'])}" if t.get("mileage") else "") + \
        f", {t['n_replies'] or 0} replies</span>"
    if t.get("url"):
        src += f'<br><a href="{esc(t["url"])}">{esc(t["url"])}</a>'
    src += f"<br><i style='color:{C.AMBER}'>What owners said, extracted by a model. Check it against the manual.</i>"
    h = lambda s: f"<h3 style='color:{C.FOREST_TEXT}'>{s}</h3>"   # noqa: E731
    out = []
    o = t.get("outcome")
    if o and (o[0] or o[1]):
        out.append(h("Outcome"))
        out.append(f"<b>{esc(o[0] or o[1])}</b> ({esc(o[2] or 'status unknown')}"
                   + (", confirmed by the owner" if o[3] else "") + ")"
                   + (f"<br>Came back: {esc(o[4])}" if o[4] else "")
                   + (f"<br><i>&ldquo;{esc(o[5])}&rdquo;</i>" if o[5] else "") + "<br>")
    if t.get("codes"):
        out.append(h("Codes") + " ".join(f'<a href="dtc:{esc(c[0])}">{esc(c[0])}</a>' for c in t["codes"]) + "<br>")
    if t.get("symptoms"):
        out.append(h("Symptoms") + "".join(f"&bull; {esc(s)}" + (f" ({esc(c)})" if c else "") + "<br>"
                                           for s, c, _ in t["symptoms"]))
    if t.get("tests"):
        out.append(h("Tests done"))
        for test, tool, comp, res, status, who, quote in t["tests"]:
            out.append(f"&bull; {esc(test or comp or '')}" + (f" [{esc(tool)}]" if tool else "")
                       + (f": {esc(res)}" if res else "") + (f" ({esc(status)})" if status else "")
                       + (f" <span style='color:{C.MUTED}'>{esc(who)}</span>" if who else "") + "<br>")
    if t.get("ruled_out"):
        out.append(h("Ruled out") + "".join(f"&bull; {esc(c)}" + (f": {esc(e)}" if e else "") + "<br>"
                                            for c, e, _, _ in t["ruled_out"]))
    if t.get("suggestions"):
        out.append(h("Suggested by replies (not confirmed)") +
                   "".join(f"&bull; {esc(c)}" + (f": {esc(r)}" if r else "") + "<br>" for c, r, _, _ in t["suggestions"]))
    if t.get("manual"):
        out.append(h("Manual pages linked to the fix") +
                   "".join(f'<a href="sec:{i}">{esc(p)}</a>' + (f" (p.{pg})" if pg else "") + "<br>"
                           for i, p, pg in t["manual"]))
    if t.get("raw"):
        raw = esc(t["raw"]).replace("\n", "<br>")
        out.append(h("Original thread") + f"<span style='color:{C.MUTED}'>{raw}</span>")
    return page(t["title"] or "(no title)", src, "".join(out))


def card_html(c):
    src = chip("BAKED CARD", C.PURPLE_TEXT) + f" {esc(c['model'])} {c['year_min']}-{c['year_max']}" + \
        (f" {esc(c['engine'])}" if c.get("engine") else "")
    src += (f"<br><i style='color:{C.AMBER}'>Forum/TSB summary made by {esc(c.get('llm_model') or 'a model')}"
            + (f" on {esc((c.get('built_at') or '')[:10])}" if c.get("built_at") else "")
            + ". The manual's procedure comes first.</i>")
    body = esc(c["text"]).replace("\n", "<br>")
    body = DTC_LINK_RE.sub(lambda m: f'<a href="dtc:{m.group(1)}">{m.group(1)}</a>', body)
    out = [body]
    if c.get("sources"):
        out.append(f"<h3 style='color:{C.FOREST_TEXT}'>Sources</h3>")
        for s in c["sources"]:
            lab = f"[{esc(s.get('id', ''))}] {esc(s.get('kind', ''))}: {esc(s.get('label', ''))}"
            out.append((f'{lab} <a href="{esc(s["url"])}">link</a>' if s.get("url") else lab) + "<br>")
    return page(clean_desc(c["title"]) or c["code"], src, "".join(out))


def lines_html(title, note, lines):
    """Spec and labor results (already formatted strings with their source in [brackets])."""
    rows = []
    for s in lines:
        m = re.match(r"\[([^\]]*)\]\s*(.*)", s)
        rows.append(f"<span style='color:{C.PURPLE_TEXT}'>[{esc(m.group(1))}]</span> {esc(m.group(2))}<br>"
                    if m else esc(s) + "<br>")
    return page(title, f"<span style='color:{C.MUTED}'>{esc(note)}</span>",
                "".join(rows) or f"<i style='color:{C.GREY}'>No match. Nothing is shown rather than a guess.</i>")
