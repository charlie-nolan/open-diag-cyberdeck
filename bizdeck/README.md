# Cyberdeck Office (bizdeck)

The business side of the mobile-mechanic cyberdeck: clients, their cars, jobs, a time clock, estimates and
invoices, payments, expenses and mileage, every client's files (including the deck's per-car diagnostic
records), email, and reports. PyQt6, same dark theme as the deck app (`app/theme.py`). No cloud, no account:
one SQLite file.

```
cd ~/open-diag-cyberdeck && venv/bin/python -m bizdeck        # the window
venv/bin/python -m bizdeck --install-icon                   # app-drawer entry (no autostart)
venv/bin/python -m bizdeck --demo                           # play with a throwaway database in /tmp
venv/bin/python bizdeck/tests/test_bizdeck.py && venv/bin/python bizdeck/tests/test_diag.py   # headless tests
```

Needs: PyQt6 (the deck venv has it) and LibreOffice for PDFs and for opening the documents:
`sudo apt install libreoffice-writer libreoffice-calc`. Nothing else.

## How it fits with the other apps

- **From the deck** ([app/README.md](../app/README.md)): Home's Final Diagnosis and the Repair Plan's job packet land in
  the car's record file; *Pull from deck records* on a job brings them in (`records.py`, see *Day to day* below).
- **Diagnose page**: shopdeck's chart walk, now here; it reads the same `kb/<make>.db` the deck builds
  ([kb/README.md](../kb/README.md)).
- **Manual pages**: to read a whole page with its pictures, open it in the [Manual Viewer](../manualdeck/README.md).
- **Parts and book time**: CHARM labor rows and part numbers through `kb/kb_retriever.py`; the deck's parts tools are
  in [parts_sourcing/README.md](../parts_sourcing/README.md).
- **Prepare car DB**: runs `tools/build_car_db.sh` on the PC ([docs/SINGLE_CAR_LAPTOP.md](../docs/SINGLE_CAR_LAPTOP.md)).
- **Theme**: same as the deck (`app/theme.py`).
- Why it is built this way: [docs/adr/0016-office-apps.md](../docs/adr/0016-office-apps.md).

## Where things live

All data is in `~/open-diag-cyberdeck/business/` (set `BIZDECK_DATA` to move it). Keep that folder OUT of git
(client data). Back it up from Reports > Back up, or copy the folder.

```
business/business.db            everything (open with DB Browser for SQLite if you like)
business/clients/<name>_<id>/   each client's folder: invoices (.odt + .pdf), imported files
business/receipts/              expense receipts you attach
business/exports/               ledger_<date>.ods from Reports
business/templates/invoice.odt  your own invoice design (optional, see below)
business/mail_secret            the email app password, mode 600
business/outbox/                .eml files when you send through another mail app
```

## Day to day

1. **Settings** first: business name, phone, address, hourly rate, sales-tax rate (0 if you don't collect it),
   mileage rate, payment terms. Email account tab: pick the provider preset, enter the address and an app
   password, press "Send a test email to myself".
2. **Clients**: add the person and their car. The deck's record file is found by VIN, or by the year + make +
   model in the file's own car table (the deck names a file by ECU id or `novin_...` when it never saw a VIN);
   "Pick record file..." lets you choose the .db by hand, and "Deck records" shows it.
3. **Jobs**: a job is one visit or one piece of work. Status goes quote -> approved -> scheduled -> in progress
   -> done -> invoiced -> paid. Lines are labor (hours x your rate), parts, fees, discounts. "CHARM book time + parts" searches the make DB's CHARM labor table for the job words (or the job
   title) scoped to that car: tick rows and they become labor lines (book hours x your rate) and part lines with
   the OEM part number and CHARM's list price (a snapshot: check it). "Pull from deck
   records" copies the latest verdict, codes and out-of-range readings from the deck app into Findings, which
   prints on the invoice. "Labor from time clock" turns unbilled clocked time into a labor line, rounded up to
   the step in Settings.
4. **Inspection**: pick the job (or a vehicle) and a checklist, then tap Pass / Attn / Fail / N/A down the list;
   measurements (tread 32nds, pad mm, battery V) are judged against the template's thresholds. Tap an item or
   its "?" and the right pane shows the method note and the car's own manual pages from the make DB; "Ask the
   model" has Quick Ask's model talk it through, streamed. "Finish + report" writes a customer report (.odt,
   traffic-light summary, recommendations first) into the client folder; "Email report" sends the PDF; "Add fails
   to job" puts each recommendation on the job as a $0 line to price with the CHARM lookup. Checklists are JSON
   in `bizdeck/data/` (a 79-item multi-point and a 30-item quick check, generic shop items; Identifix and
   Tekmetric's lists are theirs, so type the one you're licensed to use into
   `business/templates/inspections/<name>.json` in the same shape and it appears in the picker).
5. **Time clock**: clock in on a job when you arrive, out when you leave. One clock at a time; starting a new
   one stops the old one. Past entries can be added by hand.
6. **Invoices**: "Make estimate" / "Make invoice" on a job writes `<number>.odt` into the client's folder.
   Open document = edit it in Writer. PDF = LibreOffice headless conversion. Email to client = PDF + a ready
   message. Record payment = partial or full, then an optional receipt email. Estimate -> invoice when they say
   yes. Numbers run INV-2026-0001, EST-2026-0001 (prefixes in Settings).
7. **Expenses**: receipts, tools, fuel, phone, ads, and "Add mileage" (miles x rate).
8. **Client files**: every document per client, import any file (photos, the signed estimate), and the "Deck
   diagnostic records" tab lists every `records/*.db` the deck app wrote with visits, scans and chat, matched to
   clients by VIN ("Link to vehicle" sets the VIN on a car that has none).
9. **Email**: compose to any client, attachments, Sent log, and an Inbox tab (IMAP, read and reply). Without an
   SMTP setup, "Save as .eml" writes a file Thunderbird or any mail app can send.
10. **Reports**: month by month income, expenses, net, hours, miles; top clients; "Export ledger to Calc" writes
   an .ods with Monthly / Invoices / Payments / Expenses / Time / Clients sheets for taxes or an accountant.

## Diagnose (from shopdeck, 2026-11-24)

**Diagnose** (side nav, or select a job on Jobs and press *Diagnose*) is shopdeck's no-model diagnosis, per job. The
car comes from the job's vehicle (make picks `kb/<make>.db`, then model + year; pick the engine when there are several).
State is saved after every change in `business/diag/job_<id>.json`.

1. **Interview**: the factory "Check List for Interview" fields; they print on the work order.
2. **Codes + live**: type codes, or *Read car* (read-only: OBD-II modes 03/07/09/01 on the EX; Subaru SSM2 on the
   KKL cable only when the vehicle's make is Subaru). Live values get the deck app's plain-language notes
   (`app/live_data.py`), marked as general rules of thumb.
3. **Charts**: each code's factory chart. Steps that only ask which codes are set are answered from the scan; a
   measured step takes a typed reading and the manual's own limit decides; Y / N / B (back) / G (go to step, noted as
   your call) / M (manual pages) / J (make repair). Damaged charts show the manual text and page, never a guess.
   Also the manual's symptom tables and the service bulletins for each code.
4. **Notes + theories**: recent work, reused parts, your theory. A reused part shows where the manual says to fit a
   new one, with the page.
5. **Repairs**: a finished chart or a note becomes a repair with its manual procedure (pick from the matches).
   *Add to job* puts each "must be new" line on the job as a $0 part line with its page, and the repair in Findings.
   Book hours and part numbers: the job's *CHARM book time + parts*.
6. **Search manual**: this car's factory manual and CHARM, torque values pulled out of the text.
7. **Work order**: one HTML page in the client's folder: customer report, codes, chart trail (how each answer was
   decided), notes, the job's lines as the quote, parts, factory repair steps with must-be-new lines and torque.

*Copy results to job findings* puts the chart conclusions and your notes in the job's Findings (prints on estimates
and invoices). *Pull from deck records* on a job brings Cyberdeck Home's Final Diagnosis (`final_verdict`), codes and
out-of-range readings from `records/*.db`.

**Estimate approval (the 10% rule)**: on a job, *Record approval* (who, how: signed / text / email / phone / in
person, return replaced parts?) and *Add approved change*. The job shows an amber warning when its total goes more
than 10% past what was approved plus changes. Estimates print the authorization wording (Settings > Estimate
authorization wording), the approval record, the changes and a signature line; invoices print Settings > Warranty
when it is set. **Email > Send waiting emails** sends every .eml in `business/outbox/` (made with *Save as .eml*,
e.g. with no signal at the customer's) and moves them to `outbox/sent/`.

## Website quote requests -> jobs

The site's "Request a quote" form (`website/quote_form.html` in this folder: paste it into the GitHub Pages
index.html and put your Web3Forms access key in) emails the business inbox with the subject
"Quote request from the website". In **Email > Inbox** press *Fetch inbox*: those mails show **QUOTE** in the
last column. Select one, press *Make job from this email*, check the parsed name / phone / car / problem,
and the app makes (or reuses, by email or phone) the client, the vehicle (by VIN, else model + year) and a
**quote** job with the problem as the customer concern and the address as the location. The mail is marked
done with the job number. Any "Field: value" email works too, not just the form.

## Prepare car DB (before the visit)

On **Jobs**, select the quote and press *Prepare car DB*. The dialog shows the exact commands, then *Start on
the PC* sends them over ssh to the PC in **Settings > PC for car DB builds** (user@host, reached over
your LAN or VPN; the deck's key must log in without a password). On the PC this runs
detached, so the deck can go offline:

- `tools/gpu_lease.py hold` (when that tool is installed) keeps background GPU work paused for the build,
- `tools/build_car_db.sh --make .. --model .. --year .. --device cuda --reuse-vectors` builds
  `kb/cars/<make>_<model>_<year>.db` (this car's manual pages, DTCs, NHTSA, cards, telemetry, and the
  community rows already extracted for the make, embedded on the GPU),
- with *fresh extraction* ticked it first runs `kb/car_db.py community-select` + `build_community.py extract`
  on this car's own forum/Reddit threads, time-boxed (Settings: hours, threads/hour, Ollama model), and the
  build loads that instead,
- log: `logs/car_<slug>.log` on the PC, exit code in `logs/car_<slug>.exit`.

*Check status* tails that log (running / done / failed). *Pull to deck* rsyncs the finished DB into
`kb/cars/` here and makes the `kb/cars/<slug>/<make>.db` link the diagnosis app reads when its kb_dir points
at that folder. If the PC already has the car's DB, Start says so and you can pull straight away (or tick
*Rebuild*).

## Your own invoice design in Writer

Design `business/templates/invoice.odt` (and optionally `quote.odt`) in LibreOffice Writer with your logo and
layout. Put placeholders in the text: `{{business_name}} {{owner}} {{phone}} {{email}} {{address}} {{website}}
{{license}} {{kind}} {{number}} {{issued}} {{due}} {{client_name}} {{client_phone}} {{client_email}}
{{client_address}} {{job_title}} {{complaint}} {{findings}} {{vehicle}} {{vin}} {{plate}} {{miles}} {{subtotal}}
{{tax_label}} {{tax}} {{total}} {{paid}} {{balance}} {{notes}} {{payment_terms}} {{footer}}`. Make a table with
ONE row holding `{{line.description}} {{line.qty}} {{line.unit_price}} {{line.amount}}` (and `{{line.kind}}` if
you want); that row is repeated for every line. Type each placeholder in one go so Writer doesn't split it.

## Files

`bizdeck/db.py` schema and all business logic (no Qt), `diag/` shopdeck's chart walk, manual reads, car read and work order (no Qt), `pages_diag.py` the Diagnose page, `docs.py` ODF writer, template filler, PDF, `prepdb.py` + `pages_prep.py` Prepare car DB (ssh to the PC, status, pull), `mail.py`
SMTP/IMAP, `records.py` read-only view of the deck app's `records/*.db`, `ui.py` theme and widgets, `pages.py`
the pages, `gui.py` the window. `tests/test_bizdeck.py` runs headless (sets `QT_QPA_PLATFORM=offscreen`).
