# ADR-0016: Office, Manual Viewer and Quick Ask (bizdeck/, manualdeck/, quickask/)

Status: Accepted (recorded 2026-12-12)

## Context

Three sibling apps that sit next to Cyberdeck Home were kept private until now: the shop office app
(`bizdeck/`, "Cyberdeck Office"), the read-only manual viewer (`manualdeck/`) and the one-window question box
(`quickask/`). The office app took over the useful parts of shopdeck (chart walk, interview, repairs with the
manual's procedure, HTML work order) when shopdeck left this repo in the Nov 24 de-bloat. They are published
here so the whole shop workflow (diagnose on the deck, then quote, inspect, invoice in the office) is open.

Their decisions were code comments; comments are banned (ADR-0001), so they are kept here. Each entry names
the file and the function or class; search the file for that name.

## Decisions

### Privacy: what never enters the repo

- All business data lives in `business/` (or `$BIZDECK_DATA`): `business.db` (clients, vehicles, jobs, invoices,
  payments), client folders, receipts, exports, `mail_secret` (mode 600) and `outbox/`. The whole folder is in
  `.gitignore`, as are `records/` and `drives/`.
- Personal settings (business name, address, rates, email account, the build PC's ssh target) are rows in the
  `settings` table of `business.db`, entered in Settings. Code defaults are blank or neutral
  (`bizdeck/db.py` `DEFAULTS`: `pc_ssh` is empty, so *Prepare car DB* refuses until it is set).
- Network addresses come from the git-ignored `app/config.json` (`home_url`, `pic_url`), else 127.0.0.1.
  The CHARM picture LMDB is found through `CHARM_LMDB`; there is no default path.
- The website quote form (`bizdeck/website/quote_form.html`) ships with a placeholder Web3Forms key.
- No manual or CHARM text is stored in these folders: every page, spec, labor time and price is read at run
  time from the user's own `kb/<make>.db`. The two inspection checklists in `bizdeck/data/` are generic
  shop items written for this project; a user can add a licensed checklist under `business/templates/inspections/`.

### Hand-offs between the deck and the office

- Home's Final Diagnosis is saved in the car's record file (`records/<VIN>.db`, `app/car_records.py`).
  `bizdeck/records.py` `_verdict` reads `office_text` (the Repair Plan's job packet) first, then
  `final_verdict`, then older keys, so *Pull from deck records* fills the job's findings.
- `records.file_for` finds a record by VIN, then by year + make + model in the file's own car table (the deck
  names a file by ECU id or `novin_...` when it never saw a VIN), then by a hand link (`vehicle.record_file`).
- The Diagnose page (`bizdeck/pages_diag.py`, core in `bizdeck/diag/`) turns a chart walk and the chosen
  manual procedures into job lines and an HTML work order; parts with no price leave the quote marked
  incomplete (`diag/repair.py` `quote`, `Quote.missing`).
- The Inspection page turns failed and attention items into recommended job lines and a report.

### `bizdeck/db.py`

- Money is stored as REAL dollars. Sales tax is rounded half-up to the cent (`totals` adds a tiny epsilon
  before `round`), so a tax of x.xx5 never rounds down by float error.
- Estimate approval and the 10% rule (from shopdeck): a job may not pass 110% of the approved total (plus
  approved changes) without the customer's OK; each approved change is a `job_change` row.
- Schema changes are added columns on open, so an older `business.db` keeps working.

### `bizdeck/diag/`

- `chart.py`: older manuals (1999-2001) print each step as `10AA2 : CHECK ...` with YES / NO marks that are
  pictures; the converted text keeps the answers but not their labels. Labels are used when they survived;
  otherwise the step is shown as the manual's page text with a jump, never guessed.
- `chart.py`: a NOTE under an answer belongs to that answer; a repeated table header or a continued section
  title is not a new step.
- `kb.py`: the same chart in two chapters that both fit the car (e.g. two engine variants) gives one set of steps.
- `case.py`: a case is written to a temp file and renamed, never a half-written ticket.
- `link.py`: the app runs without python-obd; READ CAR says what is missing. The K-line echo of our own SSM2
  request is skipped before reading the reply.
- `repair.py`: the manual may name a part differently from the job ("front exhaust pipe" for a manifold), so
  any word of the job can match; charts and spec tables are not repair procedures.

### `bizdeck/docs.py`

- LibreOffice may split a `{{name}}` placeholder across text spans; tags inside braces are collapsed first.

### `bizdeck/pages_inspection.py`

- The walk-through asks the PC's Home model first (the deck's small RKLLM models are too limited for it) and
  falls back to RKLLM only when the PC does not answer. A walk-through is capped at about 7 minutes.

### `bizdeck/prepdb.py`

- *Prepare car DB* runs `tools/build_car_db.sh` on the build PC over ssh, detached, so the deck can go offline;
  one `car_prep` row per car is kept for what is on the PC.

### `manualdeck/`

- `gui.py`: pictures are shrunk before drawing (Pi memory); a worker's error goes to the status line, never a crash.
- `pictures.py`: a server that answers with something other than a picture is not cached as one.
- `store.py`: owner threads rank code AND words first, then the code alone, then the words alone. A VIN
  decode's model name maps to the longest DB model that is a whole word of it ('Tahoe 1500').

### `quickask/core.py`

- One NPU model at a time in this small app.
