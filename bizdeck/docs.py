"""LibreOffice documents without LibreOffice's Python: invoices/quotes as .odt (Writer) and ledgers as .ods
(Calc) are written straight as ODF zip files, so they open in LibreOffice (or OpenOffice) on the deck and can
be edited there. PDF comes from `soffice --headless --convert-to pdf`.

Own template: put business/templates/invoice.odt (or quote.odt) designed in Writer with placeholders such as
{{business_name}}, {{client_name}}, {{number}}, {{total}} and ONE table row holding {{line.description}},
{{line.qty}}, {{line.unit_price}}, {{line.amount}}; that row is repeated per line. Without a template the built-in
layout below is used."""
import html
import os
import re
import shutil
import subprocess
import zipfile
from datetime import datetime

from . import db as dbm

TEMPLATE_DIR = os.path.join(dbm.DATA_DIR, "templates")
MANIFEST = """<?xml version="1.0" encoding="UTF-8"?>
<manifest:manifest xmlns:manifest="urn:oasis:names:tc:opendocument:xmlns:manifest:1.0" manifest:version="1.3">
 <manifest:file-entry manifest:full-path="/" manifest:media-type="{mime}"/>
 <manifest:file-entry manifest:full-path="content.xml" manifest:media-type="text/xml"/>
 <manifest:file-entry manifest:full-path="styles.xml" manifest:media-type="text/xml"/>
</manifest:manifest>"""
NS = ('xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
      'xmlns:style="urn:oasis:names:tc:opendocument:xmlns:style:1.0" '
      'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" '
      'xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0" '
      'xmlns:fo="urn:oasis:names:tc:opendocument:xmlns:xsl-fo-compatible:1.0" '
      'xmlns:svg="urn:oasis:names:tc:opendocument:xmlns:svg-compatible:1.0" office:version="1.3"')


def esc(s):
    return html.escape(str(s if s is not None else ""), quote=False)


def para(text, style="P"):
    """A paragraph; newlines become line breaks, tabs become tabs."""
    parts = []
    for i, line in enumerate(str(text or "").split("\n")):
        if i:
            parts.append("<text:line-break/>")
        parts.append(esc(line).replace("\t", "<text:tab/>"))
    return f'<text:p text:style-name="{style}">{"".join(parts)}</text:p>'


def _write_odf(path, mime, content_xml, styles_xml):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with zipfile.ZipFile(path, "w") as z:
        z.writestr(zipfile.ZipInfo("mimetype"), mime, compress_type=zipfile.ZIP_STORED)
        z.writestr("META-INF/manifest.xml", MANIFEST.format(mime=mime), compress_type=zipfile.ZIP_DEFLATED)
        z.writestr("content.xml", content_xml, compress_type=zipfile.ZIP_DEFLATED)
        z.writestr("styles.xml", styles_xml, compress_type=zipfile.ZIP_DEFLATED)


ODT_STYLES = f"""<?xml version="1.0" encoding="UTF-8"?>
<office:document-styles {NS}>
 <office:font-face-decls><style:font-face style:name="Liberation Sans" svg:font-family="'Liberation Sans'"/></office:font-face-decls>
 <office:styles>
  <style:default-style style:family="paragraph"><style:paragraph-properties fo:margin-bottom="0.08cm"/>
   <style:text-properties style:font-name="Liberation Sans" fo:font-size="10pt"/></style:default-style>
  <style:style style:name="P" style:family="paragraph"/>
  <style:style style:name="H1" style:family="paragraph"><style:paragraph-properties fo:margin-bottom="0.2cm"/>
   <style:text-properties fo:font-size="20pt" fo:font-weight="bold"/></style:style>
  <style:style style:name="H2" style:family="paragraph"><style:paragraph-properties fo:margin-top="0.4cm" fo:margin-bottom="0.1cm"/>
   <style:text-properties fo:font-size="12pt" fo:font-weight="bold"/></style:style>
  <style:style style:name="B" style:family="paragraph"><style:text-properties fo:font-weight="bold"/></style:style>
  <style:style style:name="R" style:family="paragraph"><style:paragraph-properties fo:text-align="end"/></style:style>
  <style:style style:name="RB" style:family="paragraph"><style:paragraph-properties fo:text-align="end"/>
   <style:text-properties fo:font-weight="bold"/></style:style>
  <style:style style:name="Small" style:family="paragraph"><style:text-properties fo:font-size="8pt" fo:color="#555555"/></style:style>
 </office:styles>
 <office:automatic-styles>
  <style:page-layout style:name="pm1"><style:page-layout-properties fo:page-width="8.5in" fo:page-height="11in"
   fo:margin-top="0.7in" fo:margin-bottom="0.7in" fo:margin-left="0.75in" fo:margin-right="0.75in"/></style:page-layout>
 </office:automatic-styles>
 <office:master-styles><style:master-page style:name="Standard" style:page-layout-name="pm1"/></office:master-styles>
</office:document-styles>"""

ODT_AUTO = """<office:automatic-styles>
  <style:style style:name="T" style:family="table"><style:table-properties style:width="7in" table:align="margins"/></style:style>
  <style:style style:name="Tw" style:family="table-column"><style:table-column-properties style:column-width="3.7in"/></style:style>
  <style:style style:name="Tn" style:family="table-column"><style:table-column-properties style:column-width="1.1in"/></style:style>
  <style:style style:name="Th" style:family="table-cell"><style:table-cell-properties fo:background-color="#1f4a4f" fo:padding="0.06cm" fo:border="0.5pt solid #1f4a4f"/></style:style>
  <style:style style:name="Tc" style:family="table-cell"><style:table-cell-properties fo:padding="0.06cm" fo:border="0.5pt solid #bbbbbb"/></style:style>
  <style:style style:name="Tt" style:family="table-cell"><style:table-cell-properties fo:padding="0.06cm" fo:border="none"/></style:style>
  <style:style style:name="PH" style:family="paragraph"><style:text-properties fo:color="#ffffff" fo:font-weight="bold"/></style:style>
  <style:style style:name="PHR" style:family="paragraph"><style:paragraph-properties fo:text-align="end"/><style:text-properties fo:color="#ffffff" fo:font-weight="bold"/></style:style>
 </office:automatic-styles>"""


def cell(text, style="Tc", pstyle="P"):
    return f'<table:table-cell table:style-name="{style}" office:value-type="string">{para(text, pstyle)}</table:table-cell>'


def invoice_fields(db, inv):
    """Everything a template can use, as {{name}} strings."""
    s = db.settings()
    veh = inv.get("vehicle") or {}
    f = {
        "business_name": s["business_name"] or s["owner"], "owner": s["owner"], "phone": s["phone"],
        "email": s["email"], "address": s["address"], "website": s["website"], "license": s["license"],
        "kind": "ESTIMATE" if inv["kind"] == "quote" else "INVOICE", "number": inv["number"],
        "issued": inv["issued"], "due": inv.get("due") or "", "client_name": inv.get("client") or "",
        "client_phone": inv.get("client_phone") or "", "client_email": inv.get("client_email") or "",
        "client_address": inv.get("client_address") or "", "job_title": inv.get("job_title") or "",
        "complaint": inv.get("complaint") or "", "findings": inv.get("findings") or "",
        "vehicle": db.vehicle_label(veh), "vin": veh.get("vin", ""), "plate": veh.get("plate", ""),
        "miles": inv.get("miles_in") or veh.get("miles", ""), "subtotal": dbm.money(inv["subtotal"]),
        "tax_label": f"{s['tax_label']} ({inv['tax_rate']:g}%)" if inv["tax_rate"] else s["tax_label"],
        "tax": dbm.money(inv["tax"]), "total": dbm.money(inv["total"]), "paid": dbm.money(inv.get("paid", 0)),
        "balance": dbm.money(inv.get("balance", inv["total"])), "notes": inv.get("notes") or "",
        "payment_terms": s["payment_terms"], "footer": s["invoice_footer"],
        "estimate_terms": s.get("estimate_terms") or "", "warranty": s.get("warranty") or "",
        "approval": approval_text(db, inv),
    }
    return f


def approval_text(db, inv):
    """'Approved by X (text) on <time> up to $N' plus approved changes, for a job's estimate; '' when none."""
    job = db.get("job", inv["job_id"]) if inv.get("job_id") else None
    if not job or not job.get("approved_by"):
        return ""
    out = [f"Approved by {job['approved_by']} ({job.get('approved_how') or ''}) on {job.get('approved_at') or ''}, "
           f"up to {dbm.money(job.get('approved_total') or 0)}"
           + (", replaced parts to be returned" if job.get("return_parts") else "") + "."]
    for c in db.changes(job["id"]):
        out.append(f"Change approved {c['at']}: {c['text']} ({dbm.money(c['amount'])}, {c['how']})")
    return "\n".join(out)


def line_fields(ln):
    qty = float(ln.get("qty", 1) or 0)
    price = float(ln.get("unit_price", 0) or 0)
    amt = qty * price * (-1 if ln.get("kind") == "discount" else 1)
    return {"line.kind": ln.get("kind", ""), "line.description": ln.get("description", ""),
            "line.qty": f"{qty:g}" + (" hr" if ln.get("kind") == "labor" else ""),
            "line.unit_price": dbm.money(price), "line.amount": dbm.money(amt), "line.amount_raw": amt}


def built_in_invoice_xml(db, inv):
    f = invoice_fields(db, inv)
    body = [para(f["business_name"], "H1")]
    for k in ("address", "phone", "email", "website", "license"):
        if f[k]:
            body.append(para(f[k]))
    body.append(para(f"{f['kind']} {f['number']}", "H2"))
    body.append(para(f"Date: {f['issued']}" + (f"\tDue: {f['due']}" if f["due"] else "")))
    body.append(para("Bill to", "H2"))
    body.append(para("\n".join(x for x in (f["client_name"], f["client_address"], f["client_phone"],
                                            f["client_email"]) if x)))
    if f["vehicle"] or f["vin"]:
        body.append(para("Vehicle", "H2"))
        body.append(para("\n".join(x for x in (f["vehicle"], f"VIN {f['vin']}" if f["vin"] else "",
                                                f"Mileage {f['miles']}" if f["miles"] else "") if x)))
    if f["complaint"]:
        body.append(para("Customer concern", "H2"))
        body.append(para(f["complaint"]))
    if f["findings"]:
        body.append(para("Findings", "H2"))
        body.append(para(f["findings"]))
    body.append(para("Work and parts", "H2"))
    rows = ['<table:table table:name="Lines" table:style-name="T">'
            '<table:table-column table:style-name="Tw"/><table:table-column table:style-name="Tn"/>'
            '<table:table-column table:style-name="Tn"/><table:table-column table:style-name="Tn"/>',
            "<table:table-row>" + cell("Description", "Th", "PH") + cell("Qty", "Th", "PHR") +
            cell("Rate", "Th", "PHR") + cell("Amount", "Th", "PHR") + "</table:table-row>"]
    for ln in inv["lines"]:
        lf = line_fields(ln)
        rows.append("<table:table-row>" + cell(lf["line.description"]) + cell(lf["line.qty"], "Tc", "R") +
                    cell(lf["line.unit_price"], "Tc", "R") + cell(lf["line.amount"], "Tc", "R") + "</table:table-row>")
    for label, val, bold in (("Subtotal", f["subtotal"], False), (f["tax_label"], f["tax"], False),
                             ("Total", f["total"], True)) + \
            ((("Paid", f["paid"], False), ("Balance due", f["balance"], True)) if inv.get("paid") else ()):
        rows.append("<table:table-row>" + cell("", "Tt") + cell("", "Tt") +
                    cell(label, "Tt", "RB" if bold else "R") + cell(val, "Tt", "RB" if bold else "R") +
                    "</table:table-row>")
    rows.append("</table:table>")
    body += rows
    if f["notes"]:
        body.append(para("Notes", "H2"))
        body.append(para(f["notes"]))
    if inv["kind"] == "quote":
        body.append(para("Customer authorization", "H2"))
        if f["estimate_terms"]:
            body.append(para(f["estimate_terms"]))
        body.append(para(f"[ ] I authorize the work above, up to {f['total']}.\n[ ] Return my replaced parts to me.\n"
                         "[ ] I don't want a written estimate (waiver)."))
        if f["approval"]:
            body.append(para(f["approval"]))
        body.append(para("\n\nCustomer signature and date: ______________________________"))
    else:
        if f["warranty"]:
            body.append(para("Warranty", "H2"))
            body.append(para(f["warranty"]))
    if f["payment_terms"]:
        body.append(para(f["payment_terms"], "Small"))
    if f["footer"]:
        body.append(para(f["footer"]))
    return (f'<?xml version="1.0" encoding="UTF-8"?><office:document-content {NS}>{ODT_AUTO}'
            f'<office:body><office:text>{"".join(body)}</office:text></office:body></office:document-content>')


def fill_template(template_path, out_path, fields, lines):
    """Copy an .odt/.ods template, replacing {{field}} placeholders and repeating the row holding {{line.*}}."""
    with zipfile.ZipFile(template_path) as zin:
        items = {n: zin.read(n) for n in zin.namelist()}
    xml = items["content.xml"].decode("utf-8")
    xml = re.sub(r"\{\{(?:<[^>]+>)*([\w.]+)(?:<[^>]+>)*\}\}", r"{{\1}}", xml)
    row_re = re.compile(r"<table:table-row\b(?:(?!</table:table-row>).)*\{\{line\.(?:(?!</table:table-row>).)*"
                        r"</table:table-row>", re.S)
    m = row_re.search(xml)
    if m:
        proto = m.group(0)
        rows = "".join(_sub(proto, line_fields(ln)) for ln in lines)
        xml = xml[:m.start()] + rows + xml[m.end():]
    xml = _sub(xml, fields)
    with zipfile.ZipFile(out_path, "w") as zout:
        for n, data in items.items():
            if n == "content.xml":
                data = xml.encode("utf-8")
            zout.writestr(n, data, compress_type=zipfile.ZIP_STORED if n == "mimetype" else zipfile.ZIP_DEFLATED)


def _sub(xml, fields):
    def rep(m):
        v = fields.get(m.group(1))
        return para(v)[len('<text:p text:style-name="P">'):-len("</text:p>")] if v is not None else m.group(0)
    return re.sub(r"\{\{([\w.]+)\}\}", rep, xml)


def write_invoice(db, inv_id, out_dir=None):
    """Write <number>.odt for an invoice/quote into the client's folder (or out_dir). Returns the path."""
    inv = db.invoice_full(inv_id)
    out_dir = out_dir or (db.client_dir(inv["client_id"]) if inv.get("client_id") else dbm.DATA_DIR)
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, f"{inv['number']}.odt")
    tpl = os.path.join(TEMPLATE_DIR, "quote.odt" if inv["kind"] == "quote" else "invoice.odt")
    if not os.path.exists(tpl) and inv["kind"] == "quote":
        tpl = os.path.join(TEMPLATE_DIR, "invoice.odt")
    if os.path.exists(tpl):
        fill_template(tpl, path, invoice_fields(db, inv), inv["lines"])
    else:
        _write_odf(path, "application/vnd.oasis.opendocument.text", built_in_invoice_xml(db, inv), ODT_STYLES)
    db.update("invoice", inv_id, doc_path=path)
    db.add_document(path, kind=inv["kind"], title=f"{inv['number']}.odt", client_id=inv.get("client_id"),
                    job_id=inv.get("job_id"))
    return path


STATUS_COLOUR = {"Pass": "#3e7a55", "Attention": "#b8860b", "Fail": "#c4544a", "N/A": "#888888", "": "#888888"}


def write_inspection_report(db, insp_id, template, rows, recs, counts):
    """<client folder>/inspection_<id>_<date>.odt: header, traffic-light summary, recommendations first, then
    every item by section with its result."""
    insp = db.get("inspection", insp_id)
    s = db.settings()
    client = db.get("client", insp["client_id"]) if insp.get("client_id") else {}
    veh = db.get("vehicle", insp["vehicle_id"]) if insp.get("vehicle_id") else {}
    body = [para(s["business_name"] or s["owner"], "H1")]
    for k in ("address", "phone", "email"):
        if s[k]:
            body.append(para(s[k]))
    body.append(para("VEHICLE INSPECTION REPORT", "H2"))
    body.append(para(f"Date: {insp['started']}" + (f"\tMileage: {insp['miles']}" if insp["miles"] else "")))
    body.append(para(f"Customer: {client.get('name', '')}\nVehicle: {db.vehicle_label(veh)}"
                     + (f"\nVIN: {veh.get('vin')}" if veh and veh.get("vin") else "")))
    body.append(para(f"Checklist: {template['name']}", "Small"))
    body.append(para(f"Passed {counts['pass']}   Needs attention {counts['attention']}   Failed {counts['fail']}"
                     f"   Not applicable {counts['na']}" + (f"   Not checked {counts['unchecked']}" if counts["unchecked"] else ""), "B"))
    if recs:
        body.append(para("Recommendations", "H2"))
        body.append('<table:table table:name="Recs" table:style-name="T"><table:table-column table:style-name="Tn"/>'
                    '<table:table-column table:style-name="Tw"/><table:table-column table:style-name="Tn"/>'
                    '<table:table-column table:style-name="Tn"/>')
        body.append("<table:table-row>" + cell("Result", "Th", "PH") + cell("Recommendation", "Th", "PH") +
                    cell("Item", "Th", "PH") + cell("Measured", "Th", "PH") + "</table:table-row>")
        for r in recs:
            body.append("<table:table-row>" + cell(("FAIL" if r["status"] == "fail" else "Attention")) + cell(r["action"]) +
                        cell(r["item"] + (f" ({r['note']})" if r["note"] else "")) +
                        cell(f"{r['value']} {r['unit']}".strip() if r["value"] else "") + "</table:table-row>")
        body.append("</table:table>")
    body.append(para("All items", "H2"))
    body.append('<table:table table:name="Items" table:style-name="T"><table:table-column table:style-name="Tn"/>'
                '<table:table-column table:style-name="Tw"/><table:table-column table:style-name="Tn"/>'
                '<table:table-column table:style-name="Tn"/>')
    body.append("<table:table-row>" + cell("Section", "Th", "PH") + cell("Item", "Th", "PH") + cell("Result", "Th", "PH") +
                cell("Measured / note", "Th", "PH") + "</table:table-row>")
    for sec, item, st, val, note in rows:
        body.append("<table:table-row>" + cell(sec) + cell(item) + cell(st) + cell(" ".join(x for x in (val, note) if x)) +
                    "</table:table-row>")
    body.append("</table:table>")
    if insp.get("notes"):
        body.append(para("Notes", "H2"))
        body.append(para(insp["notes"]))
    body.append(para("Pass = within normal limits today. Attention = wearing or due soon; plan for it. Fail = needs repair "
                     "now, or a safety item. Measurements are as found at the time of inspection.", "Small"))
    if s["invoice_footer"]:
        body.append(para(s["invoice_footer"]))
    xml = (f'<?xml version="1.0" encoding="UTF-8"?><office:document-content {NS}>{ODT_AUTO}'
           f'<office:body><office:text>{"".join(body)}</office:text></office:body></office:document-content>')
    out_dir = db.client_dir(insp["client_id"]) if insp.get("client_id") else dbm.DATA_DIR
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, f"inspection_{insp_id}_{insp['started'][:10]}.odt")
    _write_odf(path, "application/vnd.oasis.opendocument.text", xml, ODT_STYLES)
    db.update("inspection", insp_id, doc_path=path)
    db.add_document(path, kind="inspection", client_id=insp.get("client_id"), vehicle_id=insp.get("vehicle_id"),
                    job_id=insp.get("job_id"))
    return path


ODS_STYLES = f"""<?xml version="1.0" encoding="UTF-8"?><office:document-styles {NS}><office:styles>
 <style:default-style style:family="table-cell"><style:text-properties style:font-name="Liberation Sans" fo:font-size="10pt"/></style:default-style>
</office:styles></office:document-styles>"""


def write_ods(path, sheets):
    """sheets = {name: [[cell, ...], ...]}; numbers become numeric cells, the first row is bold."""
    out = []
    for name, rows in sheets.items():
        out.append(f'<table:table table:name="{esc(name)}">')
        ncols = max((len(r) for r in rows), default=1)
        out.append(f'<table:table-column table:number-columns-repeated="{ncols}" table:default-cell-style-name="Default"/>')
        for i, row in enumerate(rows):
            out.append("<table:table-row>")
            for v in row:
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    out.append(f'<table:table-cell office:value-type="float" office:value="{v}"><text:p>{v}</text:p></table:table-cell>')
                else:
                    out.append(f'<table:table-cell office:value-type="string">{para(v, "B" if i == 0 else "P")}</table:table-cell>')
            out.append("</table:table-row>")
        out.append("</table:table>")
    content = (f'<?xml version="1.0" encoding="UTF-8"?><office:document-content {NS}><office:automatic-styles>'
               '<style:style style:name="B" style:family="paragraph"><style:text-properties fo:font-weight="bold"/></style:style>'
               '<style:style style:name="P" style:family="paragraph"/></office:automatic-styles>'
               f'<office:body><office:spreadsheet>{"".join(out)}</office:spreadsheet></office:body></office:document-content>')
    _write_odf(path, "application/vnd.oasis.opendocument.spreadsheet", content, ODS_STYLES)
    return path


def export_ledger(db, path=None):
    """The whole business as a Calc workbook: invoices, payments, expenses, time, clients, monthly summary."""
    path = path or os.path.join(dbm.DATA_DIR, "exports", f"ledger_{datetime.now():%Y-%m-%d}.ods")
    sheets = {
        "Monthly": [["Month", "Income", "Expenses", "Net", "Hours", "Miles"]] +
                   [[m["month"], m["income"], m["expenses"], m["net"], m["hours"], m["miles"]] for m in db.monthly(120)],
        "Invoices": [["Number", "Kind", "Client", "Job", "Issued", "Due", "Subtotal", "Tax", "Total", "Paid", "Status"]] +
                    [[i["number"], i["kind"], i["client"] or "", i["job_title"] or "", i["issued"], i["due"], i["subtotal"],
                      i["tax"], i["total"], i["paid"], i["status"]] for i in db.invoices()],
        "Payments": [["Date", "Invoice", "Amount", "Method", "Note"]] +
                    [[p["paid"], p["number"], p["amount"], p["method"], p["note"]] for p in
                     db.q("SELECT p.*, i.number FROM payment p JOIN invoice i ON i.id=p.invoice_id ORDER BY p.paid")],
        "Expenses": [["Date", "Category", "Description", "Amount", "Miles", "Job"]] +
                    [[e["spent"], e["category"], e["description"], e["amount"], e["miles"], e["title"] or ""] for e in
                     db.q("SELECT e.*, j.title FROM expense e LEFT JOIN job j ON j.id=e.job_id ORDER BY e.spent")],
        "Time": [["Start", "End", "Hours", "Job", "Note", "Billed"]] +
                [[t["start"], t["end"] or "", round(db.entry_hours(t), 2), t["title"] or "", t["note"], t["billed"]]
                 for t in db.entries()],
        "Clients": [["Name", "Phone", "Email", "Address", "Vehicles"]] +
                   [[c["name"], c["phone"], c["email"], c["address"],
                     "; ".join(db.vehicle_label(v) for v in db.vehicles(c["id"]))] for c in db.clients()],
    }
    return write_ods(path, sheets)


def soffice():
    return shutil.which("soffice") or shutil.which("libreoffice")


def to_pdf(path, out_dir=None, timeout=90):
    """Convert with LibreOffice headless. Returns the PDF path or raises RuntimeError."""
    exe = soffice()
    if not exe:
        raise RuntimeError("LibreOffice not installed (sudo apt install libreoffice-writer libreoffice-calc)")
    out_dir = out_dir or os.path.dirname(path)
    env = dict(os.environ, HOME=os.environ.get("HOME", "/tmp"))
    r = subprocess.run([exe, "--headless", "--norestore", "--convert-to", "pdf", "--outdir", out_dir, path],
                       capture_output=True, text=True, timeout=timeout, env=env)
    pdf = os.path.join(out_dir, os.path.splitext(os.path.basename(path))[0] + ".pdf")
    if not os.path.exists(pdf):
        raise RuntimeError("PDF conversion failed: " + (r.stderr or r.stdout or "no output").strip()[-400:])
    return pdf


def open_file(path):
    """Open in LibreOffice (ODF files) or the desktop's default app, detached."""
    if path.lower().endswith((".odt", ".ods", ".docx", ".xlsx")) and soffice():
        cmd = [soffice(), path]
    elif shutil.which("xdg-open"):
        cmd = ["xdg-open", path]
    else:
        raise RuntimeError("no program to open " + path)
    subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
