"""Email: send invoices, receipts and notes with attachments over SMTP (Gmail app password, Fastmail, any
provider), read the inbox over IMAP. The password is kept in business/mail_secret (mode 600), never in the DB."""
import email
import email.policy
import imaplib
import os
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr, parsedate_to_datetime

from . import db as dbm

SECRET_PATH = os.path.join(dbm.DATA_DIR, "mail_secret")
PROVIDERS = {
    "Gmail": ("smtp.gmail.com", 587, "starttls", "imap.gmail.com"),
    "Outlook / Hotmail": ("smtp-mail.outlook.com", 587, "starttls", "outlook.office365.com"),
    "Yahoo": ("smtp.mail.yahoo.com", 465, "ssl", "imap.mail.yahoo.com"),
    "Fastmail": ("smtp.fastmail.com", 465, "ssl", "imap.fastmail.com"),
    "iCloud": ("smtp.mail.me.com", 587, "starttls", "imap.mail.me.com"),
    "Proton (Bridge)": ("127.0.0.1", 1025, "starttls", "127.0.0.1"),
}


def get_password():
    try:
        with open(SECRET_PATH) as f:
            return f.read().strip()
    except OSError:
        return ""


def set_password(pw):
    os.makedirs(os.path.dirname(SECRET_PATH), exist_ok=True)
    fd = os.open(SECRET_PATH, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(pw.strip())


def configured(db):
    s = db.settings()
    return bool(s["smtp_host"] and s["smtp_user"] and get_password())


def build(db, to, subject, body, attachments=(), cc=""):
    s = db.settings()
    msg = EmailMessage()
    msg["From"] = formataddr((s["from_name"] or s["business_name"] or s["owner"], s["smtp_user"]))
    msg["To"] = to
    if cc:
        msg["Cc"] = cc
    msg["Subject"] = subject
    sig = s["email_signature"]
    msg.set_content(body + (("\n\n-- \n" + sig) if sig else ""))
    for p in attachments:
        with open(p, "rb") as f:
            data = f.read()
        ext = os.path.splitext(p)[1].lower()
        mt = {".pdf": ("application", "pdf"), ".odt": ("application", "vnd.oasis.opendocument.text"),
              ".ods": ("application", "vnd.oasis.opendocument.spreadsheet"), ".png": ("image", "png"),
              ".jpg": ("image", "jpeg"), ".jpeg": ("image", "jpeg")}.get(ext, ("application", "octet-stream"))
        msg.add_attachment(data, maintype=mt[0], subtype=mt[1], filename=os.path.basename(p))
    return msg


def _deliver(host, port, security, user, pw, msg):
    ctx = ssl.create_default_context()
    if security == "ssl":
        server = smtplib.SMTP_SSL(host, port, timeout=30, context=ctx)
    else:
        server = smtplib.SMTP(host, port, timeout=30)
        server.ehlo()
        if security == "starttls":
            server.starttls(context=ctx)
            server.ehlo()
    with server:
        server.login(user, pw)
        server.send_message(msg)


def send(db, to, subject, body, attachments=(), cc="", client_id=None):
    """Send and log. Raises on failure (and logs the failure). A port/security mismatch (465 wants SSL from the
    first byte, 587 wants STARTTLS) shows up as 'Connection unexpectedly closed': the other way is tried once,
    and when it works the settings are corrected so the next send doesn't need the retry."""
    s = db.settings()
    msg = build(db, to, subject, body, attachments, cc)
    port = int(s["smtp_port"] or 587)
    sec = s["smtp_security"]
    try:
        try:
            _deliver(s["smtp_host"], port, sec, s["smtp_user"], get_password(), msg)
        except (smtplib.SMTPServerDisconnected, ssl.SSLError, ConnectionResetError, smtplib.SMTPNotSupportedError) as e:
            alt_port, alt_sec = (465, "ssl") if sec != "ssl" else (587, "starttls")
            try:
                _deliver(s["smtp_host"], alt_port, alt_sec, s["smtp_user"], get_password(), msg)
            except Exception:  # noqa: BLE001
                raise RuntimeError(f"{e} (tried {sec} on {port}, then {alt_sec} on {alt_port}). Check host, port and "
                                   "that the password is an APP password; if the deck's wifi blocks mail ports, try "
                                   "over Tailscale or Save as .eml)") from e
            db.set_setting("smtp_port", str(alt_port))
            db.set_setting("smtp_security", alt_sec)
        status = "sent"
    except smtplib.SMTPAuthenticationError as e:
        status = f"failed: login refused ({e.smtp_code}). Gmail/Outlook/Yahoo need an app password, not your normal one."
    except Exception as e:  # noqa: BLE001 - every failure is shown to the user
        status = f"failed: {e}"
    db.insert("email_log", sent=dbm.now(), to_addr=to, subject=subject, body=body,
              attachments=";".join(attachments), status=status, client_id=client_id)
    if status != "sent":
        raise RuntimeError(status)
    return True


def save_eml(db, to, subject, body, attachments=(), out_dir=None):
    """Fallback when SMTP isn't set up: write a .eml the desktop mail app can open/send."""
    msg = build(db, to, subject, body, attachments)
    out_dir = out_dir or os.path.join(dbm.DATA_DIR, "outbox")
    os.makedirs(out_dir, exist_ok=True)
    import re
    name = re.sub(r"[^A-Za-z0-9._-]+", "_", subject)[:60] or "mail"
    path = os.path.join(out_dir, f"{dbm.now().replace(':', '').replace(' ', '_')}_{name}.eml")
    with open(path, "wb") as f:
        f.write(bytes(msg))
    return path


def waiting(out_dir=None):
    out_dir = out_dir or os.path.join(dbm.DATA_DIR, "outbox")
    return sorted(os.path.join(out_dir, f) for f in os.listdir(out_dir) if f.endswith(".eml")) \
        if os.path.isdir(out_dir) else []


def send_waiting(db, out_dir=None, deliver=None):
    """Send every .eml saved in business/outbox (Save as .eml, or no signal at the time) through the SMTP
    account; each sent file moves to outbox/sent/. Returns (sent, [(file, error)])."""
    from email import policy
    from email.parser import BytesParser
    s = db.settings()
    deliver = deliver or _deliver
    sent, failed = 0, []
    for path in waiting(out_dir):
        try:
            with open(path, "rb") as f:
                msg = BytesParser(policy=policy.default).parse(f)
            deliver(s["smtp_host"], int(s["smtp_port"] or 587), s["smtp_security"], s["smtp_user"], get_password(), msg)
        except Exception as e:  # noqa: BLE001
            failed.append((os.path.basename(path), str(e)))
            continue
        done = os.path.join(os.path.dirname(path), "sent")
        os.makedirs(done, exist_ok=True)
        os.replace(path, os.path.join(done, os.path.basename(path)))
        db.insert("email_log", sent=dbm.now(), to_addr=str(msg.get("To", "")), subject=str(msg.get("Subject", "")),
                  body="(from outbox)", attachments="", status="sent", client_id=None)
        sent += 1
    return sent, failed


def inbox(db, limit=40, folder="INBOX"):
    """[{uid, date, from, subject, text}] newest first, text only (no attachments pulled)."""
    s = db.settings()
    host = s.get("imap_host") or PROVIDERS.get(s.get("provider", ""), ("", 0, "", ""))[3] or \
        s["smtp_host"].replace("smtp", "imap", 1)
    M = imaplib.IMAP4_SSL(host, 993, timeout=30)
    try:
        M.login(s["smtp_user"], get_password())
        M.select(folder, readonly=True)
        typ, data = M.uid("search", None, "ALL")
        uids = data[0].split()[-limit:]
        out = []
        for uid in reversed(uids):
            typ, msgdata = M.uid("fetch", uid, "(BODY.PEEK[])")
            raw = next((d[1] for d in msgdata if isinstance(d, tuple)), b"")
            m = email.message_from_bytes(raw, policy=email.policy.default)
            body = m.get_body(preferencelist=("plain", "html"))
            text = body.get_content() if body else ""
            if body and body.get_content_type() == "text/html":
                text = html_to_text(text)
            try:
                when = parsedate_to_datetime(m["Date"]).strftime("%Y-%m-%d %H:%M")
            except Exception:  # noqa: BLE001
                when = m["Date"] or ""
            out.append({"uid": uid.decode(), "date": when, "from": str(m["From"] or ""),
                        "subject": str(m["Subject"] or ""), "text": text.strip()})
        return out
    finally:
        try:
            M.logout()
        except Exception:  # noqa: BLE001
            pass


def html_to_text(html):
    """Form services send the fields as an HTML table: a cell break becomes a tab and a row break a newline, so
    'Name | Dana' lines parse like 'Name: Dana'."""
    import html as _html
    import re
    t = re.sub(r"(?is)<(script|style).*?</\1>", " ", html)
    t = re.sub(r"(?i)</t[dh]>", "\t", t)
    t = re.sub(r"(?i)<br\s*/?>|</(tr|p|div|li|h\d|table)>", "\n", t)
    t = re.sub(r"<[^>]+>", " ", t)
    t = _html.unescape(t).replace("\xa0", " ")
    lines = [re.sub(r"[ ]*\t[ \t]*", "\t", ln).strip(" \t") for ln in t.split("\n")]
    return "\n".join(re.sub(r"[ ]{2,}", " ", ln) for ln in lines)


QUOTE_SUBJECT = "quote request"
FIELD_ALIASES = {
    "name": ("name", "your name", "full name", "customer"), "phone": ("phone", "phone number", "tel", "mobile"),
    "email": ("email", "e-mail", "email address", "reply-to", "reply to"), "address": ("address", "location", "where is the car", "car location", "city"),
    "year": ("year",), "make": ("make",), "model": ("model",), "engine": ("engine",), "vin": ("vin",),
    "plate": ("plate", "license plate"), "miles": ("miles", "mileage", "odometer"),
    "vehicle": ("vehicle", "car", "year make model", "year/make/model"),
    "problem": ("problem", "what's wrong", "whats wrong", "issue", "describe", "description", "message", "details", "symptoms", "what do you need"),
    "when": ("when", "preferred time", "availability", "best time"),
}
_VEHICLE_RE = __import__("re").compile(r"^\s*(?P<year>(?:19|20)\d\d)?\s*(?P<make>[A-Za-z][A-Za-z-]+)?\s*(?P<model>.*?)\s*$")


def is_quote_request(msg):
    s = (msg.get("subject") or "").lower()
    return QUOTE_SUBJECT in s or "request a quote" in s or "[quote]" in s


def parse_quote_request(text, from_addr=""):
    """'Field: value' lines (the shape every form-to-email service sends) -> {name, phone, email, year, make,
    model, engine, vin, plate, miles, address, problem, when}. Unknown lines go into problem. Tolerant of
    HTML-ish mail turned to text, '*Name*: x', 'Name - x' and multi-line values."""
    import re
    out = {}
    key = None
    lines = (text or "").replace("\r", "").split("\n")
    lookup = {a: k for k, al in FIELD_ALIASES.items() for a in al}
    for raw in lines:
        line = raw.strip().strip("*_ ")
        if not line:
            key = None
            continue
        m = re.match(r"^([A-Za-z][A-Za-z' /?-]{1,40}?)\s*(?:[:\-=|]|\t)\s*(.*)$", line)
        if m and m.group(1).strip().lower() in lookup:
            key = lookup[m.group(1).strip().lower()]
            val = m.group(2).strip()
            out[key] = (out.get(key, "") + " " + val).strip() if key in out and val else (out.get(key) or val)
            continue
        if key in ("problem", "address", "when") and line:
            out[key] = (out.get(key, "") + "\n" + line).strip()
        elif key is None and line and not re.search(r"(sent via|powered by|unsubscribe|web3forms|formspree)", line, re.I) \
                and "problem" not in out and len(line) > 25:
            out.setdefault("_extra", []).append(line)
    if "vehicle" in out and not (out.get("make") or out.get("model")):
        m = _VEHICLE_RE.match(out["vehicle"])
        if m:
            out["year"] = out.get("year") or (m.group("year") or "")
            out["make"] = out.get("make") or (m.group("make") or "")
            out["model"] = out.get("model") or (m.group("model") or "")
    if not out.get("problem") and out.get("_extra"):
        out["problem"] = "\n".join(out["_extra"])
    out.pop("_extra", None)
    if not out.get("email") and from_addr:
        m = re.search(r"[\w.+-]+@[\w-]+\.[\w.-]+", from_addr)
        if m and not re.search(r"(web3forms|formspree|noreply|no-reply)", m.group(0), re.I):
            out["email"] = m.group(0)
    if out.get("vin"):
        out["vin"] = re.sub(r"[^A-HJ-NPR-Z0-9]", "", out["vin"].upper())
    for k in ("make",):
        if out.get(k):
            out[k] = out[k].strip().title() if out[k].islower() or out[k].isupper() else out[k].strip()
    return out


def quote_to_job(db, q, source=""):
    """Create (or reuse) the client and vehicle and open a quote job from a parsed request. -> job id."""
    name = (q.get("name") or q.get("email") or "Website request").strip()
    client = None
    if q.get("email"):
        client = db.one("SELECT * FROM client WHERE lower(email)=lower(?) AND archived=0", (q["email"],))
    if not client and q.get("phone"):
        digits = __import__("re").sub(r"\D", "", q["phone"])[-7:]
        if digits:
            client = db.one("SELECT * FROM client WHERE replace(replace(replace(phone,'-',''),' ',''),'(','') LIKE ? AND archived=0",
                            (f"%{digits}%",))
    if not client:
        cid = db.add_client(name, phone=q.get("phone", ""), email=q.get("email", ""), address=q.get("address", ""),
                            notes="From the website quote form" + (f" ({source})" if source else ""))
    else:
        cid = client["id"]
        fill = {k: q[k] for k in ("phone", "email", "address") if q.get(k) and not client.get(k)}
        if fill:
            db.update("client", cid, **fill)
    vid = None
    if q.get("vin"):
        v = db.find_vehicle_by_vin(q["vin"])
        vid = v["id"] if v and v["client_id"] == cid else None
    if not vid and (q.get("model") or q.get("make")):
        for v in db.vehicles(cid):
            if (v["model"] or "").lower() == (q.get("model") or "").lower() and (v["year"] or "") == (q.get("year") or v["year"] or ""):
                vid = v["id"]
                break
    if not vid and (q.get("make") or q.get("model") or q.get("vin")):
        vid = db.insert("vehicle", client_id=cid, year=q.get("year", ""), make=q.get("make", ""), model=q.get("model", ""),
                        engine=q.get("engine", ""), vin=q.get("vin", ""), plate=q.get("plate", ""), miles=q.get("miles", ""))
    title = (q.get("problem") or "Quote request").strip().split("\n")[0][:60]
    notes = "\n".join(x for x in (f"Requested: {q['when']}" if q.get("when") else "", f"Source: {source}" if source else "") if x)
    return db.add_job(title, client_id=cid, vehicle_id=vid, status="quote", complaint=q.get("problem", ""),
                      location=q.get("address", ""), notes=notes)


def quote_seen(db, uid):
    return db.one("SELECT * FROM quote_seen WHERE uid=?", (uid,))


def mark_quote(db, uid, job_id):
    db.con.execute("INSERT OR REPLACE INTO quote_seen VALUES (?, ?, ?)", (uid, job_id, __import__("time").strftime("%Y-%m-%d %H:%M")))
    db.con.commit()
