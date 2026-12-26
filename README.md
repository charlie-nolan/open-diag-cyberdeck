# Open Diagnostic Cyberdeck

A self-contained car diagnostic deck built on an Orange Pi 5. Plug it into a car and it works out what the car
is, reads codes and live data, and ranks the likely causes from everything it knows: the factory manual,
owner-confirmed fixes for this car, and the same fault on other makes. Each suspect comes with its sources and the
tests that would confirm or rule it out. You run the tests and tick what you found, and the deck builds the repair
plan from the manual: tools, parts, specs, labor time and the procedure, and **every step, spec and price cites
its source**. Everything runs offline on the deck: local Qwen3 models on the RK3588 NPU, and service-manual
knowledge bases stored as SQLite. When a bigger PC is reachable (over Tailscale, say from a phone hotspot), the
deck can hand the thinking to much larger models running there.

It started on a 2002 Subaru Forester and a 2003 Chevy Tahoe, but nothing is hard-coded for either. There is one
knowledge database per make (`kb/subaru.db`, `kb/chevrolet.db`, ...), and builders exist for 50+ makes.

> **This repository is code only.** It contains no service manuals, no CHARM content, no built databases, no
> scraped forum text and no model weights. The builders in `kb/` make the databases from sources you have the
> right to use. Want to build one yourself? **[docs/BUILD_GUIDE.md](docs/BUILD_GUIDE.md)** walks through it
> from parts list to first scan.

**What's in here.** One app, **Cyberdeck Home** (`app/`, run `cd app && ../venv/bin/python cyberdeck_gui.py`,
add `--home` to use the PC's models). **Team mode** (`teamdeck/` + `team/`) is an optional way to run the same
app with several PC models working each case together. Three sibling apps share its databases: **Cyberdeck
Office** (`bizdeck/`: clients, jobs, estimates, invoices, a Diagnose page that walks the manual's charts into a
work order, multi-point inspections, and *Pull from deck records* to bring Home's Final Diagnosis into a job),
the **Manual Viewer** (`manualdeck/`, read-only, no model) and **Quick Ask** (`quickask/`, one question, one
answer with its manual excerpts). Everything else is the builders that make the databases.

### No Orange Pi? Try it on a laptop with one car

I started this to push the Orange Pi 5 and see what it could do, then experimented with streaming a self-hosted
open-weight model to it from my desktop, and then, since why not, put Claude, agy and Qwen to work together from
my PC. The project was built around the Orange Pi 5, and that's a limiting factor now that they're fairly pricey.
But the streaming versions don't need the Pi: any LLM desktop app, local models on your PC, or an API key will do,
so the app can run on an ordinary laptop and stream the answers. Build a database for just your own car (manual
pages and their pictures in one small file), plug in a USB OBD cable, and try it. The step-by-step guide assumes no experience at all:
**[docs/SINGLE_CAR_LAPTOP.md](docs/SINGLE_CAR_LAPTOP.md)**, with a ready-made laptop setup, tested at a pinned
version of this repo, in **[open-diag-laptop](https://github.com/charlie-nolan/open-diag-laptop)**. Fair warning: it has only been tested on two older cars,
and lots of cars, newer ones especially, may not work.

## How well it works

Scored on 140 real repairs from 25 makes where the owner confirmed the fix, all locked away before any training
(Dec 2026). Each model was asked for its three most likely causes. Each cell is the share of the 140 cases where the
owner's actual fix was among those three (**top 3**) or was the model's first pick (**#1**), with the case count in
brackets. **With evidence** means the model got the app's manual pages, cards and owner reports for that car; **model
alone** means it got only the codes and symptoms. On 140 cases, gaps of about 6 cases (4 points) or fewer are noise.

| Model | Fix in top 3, with evidence | Fix at #1, with evidence | Fix in top 3, model alone | Fix at #1, model alone | Time per answer on the PC (RTX 3070) | Invented numbers in 140 answers |
|---|---|---|---|---|---|---|
| Qwen4-35B-A3B (PC, thinking, Q4) | 72% (101) | 36% (50) | 68% (95) | 30% (42) | 159 s | 18 |
| **Tuned 4B (v3, w 0.3)** | 70% (98) | 33% (46) | 49% (69) | 23% (32) | 18 s | 3 |
| **Tuned 1.7B (v3, w 0.5)** | 65% (91) | 30% (42) | 48% (67) | 16% (23) | 9 s | 2 |
| Stock Qwen3-4B-Instruct-2507 \* | 65% (91) | 29% (40) | 40% (56) | 13% (18) | 18 s | 273 |
| Stock Qwen3-1.7B | 51% (71) | 31% (44) | 27% (38) | 15% (21) | 5 s | 38 |

Times are on the PC, not the deck (see deck speeds below). Qwen4 ran as a Q4 file with thinking on; the other models
ran as Q8 files. \* Stock 4B ran in an earlier round with a 1,300-token answer cap and was cut off on 49 of its 140
answers, which costs it a little; the others had a 2,000-token cap. "Invented numbers" are specs, torques, prices and
part numbers that no page the model was given supports.

With evidence, the tuned 4B is within the noise of Qwen4 (3 cases behind on top 3, 4 at #1), and the tuned 1.7B is
7 cases behind the 4B. Without evidence Qwen4 is far ahead (95 against 69 in the top 3): its advantage is what it
knows without help. Training mostly fixed the stock models' habit of inventing specs. Full method, blend sweep, judge and audit results:
[docs/BLEND_SWEEP_V3.md](docs/BLEND_SWEEP_V3.md). Older rounds: [docs/BENCHMARK_V2_HOLDOUT.md](docs/BENCHMARK_V2_HOLDOUT.md),
[docs/BENCHMARK_RESULTS.md](docs/BENCHMARK_RESULTS.md), [docs/BENCHMARK_QWEN4.md](docs/BENCHMARK_QWEN4.md).

![Full 140-case test](docs/benchmarks/v3_full140_1p7b_vs_4b.png)

**Speed on the deck is a different story.** The times in the table are from the PC's RTX 3070 running GGUF files,
not from the Orange Pi. Measured on the deck's NPU with the app closed (`tools/rkllm_bench.py`, 2026-12-14),
the tuned 1.7B generates about **6.7 tokens/s** and the tuned 4B about **3.1 tokens/s** (both RKLLM `W8A8_G128`),
against about 40 tokens/s for Qwen4 Q4 on the PC ([BENCHMARK_QWEN4.md](docs/BENCHMARK_QWEN4.md)). The deck is slow
but usable: you watch the answer stream in. Full answer times on the deck haven't been measured yet. The accuracy
scores also come from the PC's Q8 files, not from the `.rkllm` files the deck runs.

## The idea: a master mechanic, not just a manual

A service manual tells you how the factory tests for a code. It doesn't tell you that on this engine it's nearly
always the same part, or that the misfire you're chasing shows up exactly like one that owners of other cars
traced to a cracked vacuum line. Think of a mechanic who has been doing this for 40 years: they're far better at
diagnosis than someone who has only ever done oil changes on one car, even if that person has the service manual
in hand. Many faults look the same from car to car, and the more cars you've seen a fault on, the better you reason
about the next one.

That's why the databases are so wide. Next to each make's manuals they hold owner-confirmed fixes from Reddit and
the forums, NHTSA complaints, TSBs and recalls, and baked trouble-code cards, so diagnosis doesn't have to go off
the manual alone. How the work is split:

- **The model ranks the suspects** from all of that evidence, in the order it thinks most likely, and cites what each
  one rests on: a manual page, an owner thread, a card, or the same fault on other makes (`/wide`,
  `app/cross_make.py`). For each suspect it gives the tests that would confirm or rule it out. Python never
  reorders the list.
- **The manual is the final word on exact things**: specs, torque values, part numbers, procedures and the factory
  test steps. Those are looked up, never written by a model.
- **Python checks every source the model cites**, line by line, and colours it by kind: manual, owner, card,
  other makes, or made up (an id, page or count the deck never gave it). See `app/workflow.py` and
  `app/faithfulness.py`.
- **You decide.** The deck ranks and explains. The mechanic runs the tests, ticks each suspect confirmed or ruled
  out, and can have it re-rank with what was measured.

## Design principles

These ideas have been the core of the project since the first version, and every part of the deck follows from them:

- **Keep the model's job small.** Code does everything that has an exact answer: what each live reading means,
  the arithmetic, which diagnostic step applies to the codes you scanned, counting confirmed fixes, checking every
  citation, and the real spec from the manual. The model does the one thing it's good at, which is weighing the
  evidence it's handed and explaining it. That's why a 1.7B or 4B model on a small board is enough.
- **Every answer has to be checkable.** Every suspect, step, spec and price cites its source, and Python checks the
  citations. The manual is the final word on specs and procedures. Owner fixes count only when confirmed, fixes from
  other makes are marked as background, and anything else is labelled as an idea or a claim.
- **Empty beats wrong.** A missing spec costs you a lookup. A wrong torque spec costs you a stripped bolt. When no
  source has the answer, the deck says so.
- **Do the heavy work ahead of time.** The big PC spends GPU hours building databases, search vectors and DTC cards
  so the deck in the field only has to look things up. Everything the deck carries is compressed (8-bit models,
  8-bit vectors, WebP pictures), and the slow 4800-baud car link is worked around, not fought.
- **Offline first.** Everything works on the deck with no connection. A bigger PC is a bonus when it's reachable.
- **You can always skip the AI.** The manual search and spec lookups work with no model at all.

## Why it's more than a code reader

A basic OBD-II scanner tells you a code and maybe a definition. This deck gives the models **the car's live engine
data and all of the databases at the same time**: the factory diagnostic tree, specs, owner-confirmed fixes, TSBs and
complaints, plus what you saw, heard and smelled at intake. That combination is where the deep, useful diagnosis comes
from, especially for faults that are hidden or a bit obscure.

For example, it can read the fuel trims at idle, at cruise and under load and compare them with the O2 sensor
readings, timing advance, MAF/MAP and coolant temperature. That separates a vacuum leak (trims high at idle, normal
under load) from a weak fuel pump or a dirty MAF (the opposite), or catches a sensor that's reading plausibly but wrong.
All of that sits alongside the codes and the manual's own test steps. Python works out what each reading means before
the model sees it, and every conclusion still has to cite its source.

The Chat screen is also useful as a sounding board, like talking the problem over with a mechanic. Throw out your own
theory ("could it be the coil pack?") and it checks the idea against the live data, the factory manual and the
community fixes from Reddit and the forums. It tells you what fits, what doesn't and the quickest test to settle it,
instead of just agreeing with you.

In the author's use this goes well past what a simple OBD-II scanner shows. It's still a diagnostic aid, though:
confirm with the manual's tests before you replace parts.

## Why it's a RAG system

This is a retrieval-augmented generation (RAG) project: the models don't diagnose from what they learned in training.
For every question the deck first searches the make's knowledge base (keyword search plus embeddings), pulls the
matching manual pages, diagnostic trees, spec rows and cards, and hands those to the model with the car's live
data. The model's job is to reason over that evidence and explain it, not to remember facts.

How a question flows from the car and the databases to the model's answer:

```mermaid
flowchart TB
    CAR(["Car"]) -- "KKL cable: Subaru SSM2<br/>OBDLink EX: OBD-II, GM mode 22" --> READ["READ CAR / TEST DRIVE<br/>codes + every supported live reading"]
    YOU(["You: symptoms, notes,<br/>question (typed or dictated)"]) --> Q["Question / case"]

    READ --> VIN["Vehicle ID<br/>VIN → vin.db / vPIC<br/>ECU ID → romid.db"]
    VIN --> PICK["Open kb/&lt;make&gt;.db<br/>scoped to year + model"]

    READ --> NORM["telemetry_ref.normalize<br/>raw bytes → named readings"]
    NORM --> COND["Work out the condition<br/>(idle / cruise / load...)"]
    COND --> JUDGE["judge: each reading vs telem_zone<br/>→ in / low / high + source"]
    PICK --> JUDGE
    JUDGE --> TSUM["Telemetry block<br/>out-of-range first, with where<br/>the manual points"]

    Q --> RET["Retriever (kb_retriever.py)<br/>FTS5 BM25 + vector search, fused"]
    PICK --> RET
    READ -- "DTCs" --> PROC["procedures.py<br/>the code's diagnostic tree,<br/>steps about codes answered in Python"]
    PICK --> PROC

    PROC --> CTX
    RET --> CTX["Case context<br/>1 manual diagnostic tree<br/>2 baked card causes<br/>3 best other manual page<br/>4 confirmed community fixes<br/>5 same fault on other makes (/wide)"]

    TSUM --> PROMPT
    CTX --> PROMPT["Prompt = case summary + live data judged<br/>+ earlier visits + evidence with sources<br/>+ rules: use only this, cite it"]
    HIST[("records/&lt;VIN&gt;.db<br/>this car's past readings,<br/>visits and chat")] -- "same readings last time" --> PROMPT

    PROMPT --> LLM{{"LLM<br/>deck NPU: fine-tuned Qwen3 1.7B<br/>(4B with THINK HARDER)<br/>or home PC: Qwen4 35B, thinking (llama.cpp)<br/>or Qwen3.6 35B / Qwen3-Next 80B (Ollama)"}}
    LLM --> ANS["Answer: chat, suspects,<br/>Repair Guide, with citations"]
    ANS --> PARTS["Parts: names from the repair line →<br/>OEM numbers from labor table → QR codes"]
    ANS --> HIST
    READ --> HIST

    Q -. "/fsm /torque /fluids:<br/>no model at all" .-> RAW["Manual text and spec rows<br/>straight from the DB"]
    PICK -.-> RAW
```

More diagrams (how the databases are built, what's inside each one, what each Brainstorm mode does and saves, how
the Suspects and Repair Plan screens turn a case into a job, the older one-shot Final Diagnosis, and how cards are
baked) are in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md). GitHub draws them from the Mermaid text, so they stay in
step with the code.

It has to be built this way for two reasons:

- **Hallucinations.** A language model asked from memory for a torque spec, a wiring color or the next step of a
  diagnostic chart will often give a confident, plausible and wrong answer. On a car that can mean a stripped bolt or
  a replaced part that was never bad. With retrieval, every fact comes from a real page, and the answer cites it.
  (There's a meme video of a guy standing in the empty engine bay of his car, right where the engine used to be,
  scratching his head while a chatbot tells him: *"Yes, I was wrong. You actually don't need to remove the engine to
  get the battery out! Let's put the engine back in, and I'll show you how to remove the battery!"* This project is
  built so that never happens to you.)
- **Small models on small hardware.** The deck runs 1.7B and 4B models on the Orange Pi's NPU. Models that size can
  reason well over text you give them, but they can't hold the service manuals for decades of cars in their weights.
  Even the 35B and 80B home-PC models don't know spec-level detail reliably. Keeping the knowledge in SQLite
  databases means a small, fast model is enough, and adding a car or a make means loading data, not retraining.

**How well the search works, measured.** On a fixed set of 34 real diagnostic questions, the hybrid keyword +
embedding search puts the right page in the top 3 for 31 of them (up from 25 with the original keyword search), and its mean
reciprocal rank went from 0.63 to 0.85. Across 47 makes, typing a trouble code finds that code's own diagnostic
procedure in the top 3 every time (380 of 380), and spec questions find the right spec about 93% of the time
(`kb/eval_make.py`). That measures the search, not the final diagnosis, but every answer starts from it.

## Built to stay grounded, not to guess

The usual fear with AI is that it confidently makes things up. This project was designed from top to bottom around
that problem:

- **The models answer from the databases, not from memory.** Every question first goes through retrieval over the
  make's knowledge base (manual pages, diagnostic trees, spec tables, cards), and the prompts require the answer to
  come from what was retrieved.
- **The manual is the final word on exact things.** Specs, torque values, part numbers and procedures come from the
  manual tables, never from a model. The model may rank a cause higher than the manual's chart order would when
  owner fixes or other makes back it up, but it has to cite them. Community fixes count only when owners confirmed
  them, and forum ideas are labelled "ideas only".
- **Every step, spec and price cites its source**, so you can open the page and check it yourself.
- **Python does the exact work.** Diagnostic-tree questions about the codes you scanned, and the meaning of each
  live reading, are worked out in code before the model sees them, so the model doesn't do the arithmetic. Every
  reading reaches the model already labelled in range, low or high by Python. Testing showed why that matters:
  given only the raw number, a model read a perfectly normal 12 °C coolant temperature on a cold engine as
  overheating. With the label, it doesn't.
- **Embeddings find the right page** even when your wording doesn't match the manual's. That means the model isn't
  left to fill gaps on its own.
- **Known-bad data is kept out.** Some early helper scripts and data tables were drafted with an AI assistant, and
  checking them against the cite-everything rule showed how much of it was invented: "hand-verified" torque rows
  with no source, an ECU command table with bad checksums and made-up addresses, and wrong live-data addresses.
  One alarming "-22% long-term fuel trim" turned out to be the atmospheric pressure reading. None of it could point
  to a source, so all of it was thrown out. That's the rule doing its job. The deck refuses any ECU write except
  the documented, reversible tests.
- **Empty beats wrong.** When no source gives a spec, a range or a part number, the deck says so instead of filling
  the gap. A spec search never falls back to a loose match, because the wrong part's torque value is worse than none.
- **Chat rebuilds its prompt from scratch every turn**: the case, fresh manual text for the codes, symptoms and the
  question, and only the last few exchanges. Nothing depends on the model's own memory, so a long chat never fills
  up and resets, and a vague follow-up like "explain deeper" can't drag in unrelated manual pages.
- **You can always skip the AI and read the manual yourself.** Typing `/fsm <words>`, `/torque <part>` or
  `/fluids <system>` in Chat returns the manual's own text and spec rows straight from the database, with no model
  involved.

No language model is perfect. But here an answer has to point at a real source, so an unsupported claim is easy to spot
and doesn't quietly turn into a repair step.

---

## What it does

### 1. Identify the car
- Reads the VIN over OBD-II (mode 09), or takes a typed one.
- If there's no VIN (common before 2005), it identifies Subarus from their SSM2 ECU ID through a RomRaider-derived
  ECU table (`kb/romid.db`), and remembers the VIN you type for that ECU next time.
- Decodes the VIN offline with NHTSA's vPIC database (optional local PostgreSQL copy), with a cached online
  fallback. Then it loads that make's knowledge DB, scoped to the right model, year and engine.
- See `app/vehicle_id.py` and `app/VIN_DECODING.md`.

### 2. Read the car
| Cable | What it gets |
|---|---|
| **OBDLink EX** | Generic OBD-II on any 1996+ car: stored and pending codes, **every mode 01 PID the car says it supports** (O2 sensors included), mode 06 test results, VIN. It also talks Subaru SSM2 through the same cable, and GM mode 22 extended PIDs (`makes/gm_live.py`). |
| **Plain KKL cable** | Subaru SSM2 on the K-line (4800 baud): the ECU's own DTC table, the switches, and every live value the ECU advertises in its init-reply capability bits. |

- **TEST DRIVE** repeats the read every 30 s and writes each sample to a crash-safe JSONL drive file.
- Live readings are put into plain words in Python before any model sees them (`app/live_data.py`,
  `app/telemetry_ref.py`), for example "engine still cold" or "trims adding fuel". They're also judged against the
  manual's own specified ranges where the manual has them, and each range quotes the row it came from.
- **Same reading, whichever cable.** The two cables report values in different forms and units. The telemetry
  layer converts both into the same named readings, so the ranges, comparisons and history work the same either way.
  Which cable to use is picked from the car's detected protocol, not from a list of makes.
- Closed manufacturer tools (FORScan and others) get an **OPEN <tool>** launcher button that hands over the
  cable. The deck never extracts or copies their internals.

### 3. Diagnose
**Home app** (`app/cyberdeck_gui.py`, PyQt6, keyboard-first, landscape or portrait). The eight screens follow the
order of a job, from intake to repair:

| Screen | What it does |
|---|---|
| 1. Intake & Scan | Car, codes, symptoms and notes (typed or dictated), READ CAR, TEST DRIVE, LOAD DRIVE FILE |
| 2. Maintenance | A checklist of the routine maintenance the factory schedule calls for over the past 25,000 miles at this car's mileage, read straight from the manual's service-interval pages (no model involved). Tick off what's been done and what you're doing today; the ticks are remembered on the car's next visit |
| 3. Brainstorm / Chat | A brief, conversational back-and-forth that already knows the case. If you propose a cause, it weighs it on the evidence (what fits, what doesn't, the quickest test) instead of just agreeing. `/wide` adds owner-confirmed fixes for the same fault on every make, so chat, debate, wildcard and the suspects reason wide first, then narrow to this car. Other slash commands: `/torque`, `/fluids`, `/fsm`, `/part`, `/common`, `/chart`, `/debate`, `/wildcard`, `/save` and more |
| 4. Suspects | FIND SUSPECTS: the model ranks causes from all the evidence, one tab per suspect, each with its reasoning, its sources (coloured and checked in Python), a coverage check of which codes and symptoms it explains, and the tests to verify it. Tick each one confirmed, ruled out or not tested, type what you measured, and RE-RANK, or ask for others if none fit. Submitting sends the confirmed ones to the repair plan |
| 5. Repair Plan | Built almost entirely in Python from the confirmed suspects: tools, parts, specs, labor time and the manual's procedure as printed, with its pictures (pick from up to three matching procedures). Then a job packet for the Office app and an optional plain-language customer explanation. The older one-shot model verdict (Final Diagnosis, with **THINK HARDER** on a reasoning model) is still a button here |
| 6. Repair Guide | Numbered procedure assembled from manual excerpts, with the manual's pictures shown beside the steps so you can look at the diagram while you read: figures from the factory PDFs are stored on the deck, and CHARM pictures are streamed from the PC's picture server when it's reachable. Specs are always looked up, never generated |
| 7. Parts | OEM part numbers from the make DB, which other models share the part, QR codes for parts-store and junkyard searches, and a junkyard quote (yard price list plus book labor hours) |
| 8. Tests | Two-way tests, locked down (see Safety) |

**Every car gets its own history.** Each car gets its own working SQLite file in `records/`, named by its VIN (or
by the customer name plus year/make/model when no VIN can be read). It keeps every READ CAR and test-drive reading
with its time, each value checked against the manual's normal range for that make (in, low or high, worked out in
Python), every visit with its verdict and maintenance ticks, and the whole chat. Scan the same car again and its
history comes up on the deck: PAST VISITS opens any earlier visit, and the case the models see gets a line comparing
today's values with the same values at earlier visits. Open the file in any SQLite tool (DB Browser for SQLite)
to look back over a car. The files stay on the device that runs the app (`car_records: false` in config turns them
off). It's handy for your own car, friends and family, or repeat customers.

**Common issues.** The COMMON ISSUES button in Chat (`/common`) shows what this model and year is known for, and at
what mileage. It's useful when you start a diagnosis, because knowing what's very common for that car tells you
what to look at early. It's just as handy when you're inspecting a used car before you buy it, so you know exactly
what to give a good once-over. The counts are worked out in Python from the make's database before any
model writes a word: NHTSA owner complaints grouped by system and by the mileage the owner reported, recalls, TSBs
and confirmed forum fixes. The model only puts those numbers into words and never adds a problem of its own
(`app/common_issues.py`).

**A searchable shop manual.** You don't need a diagnosis to use it. Type any part or job into the Repair Guide
tab (or `/fsm` in Chat) and the deck pulls up that car's own factory procedure from CHARM and the service manuals,
with the steps, specs and pictures. It works like a Haynes or Chilton manual you can search, for every make in the
database.

**From diagnosis straight to parts.** Once there's a verdict or repair, the Parts screen pulls the part names out of
the repair line by itself and looks up the OEM part numbers for that exact car in the make's database. It shows which
other models share each part, then puts up a **QR code per part for each store**: O'Reilly, AutoZone, RockAuto and
Row52 junkyard inventory near your ZIP. Scan one with your phone and you're on that part's search page, ready to
check price and stock. There's also a junkyard quote (yard price list plus book labor hours) and a printable parts sheet
with all the codes. `/part <name or number>` does the same from Chat.

### 4. What the model has to work with
The model sees all of these together and weighs them. The list runs from the most exact source to the loosest, and
it's the order of authority for specs and procedures, not an order the ranking has to follow.

1. **The factory diagnostic tree** for the code (DTC procedure), with steps that ask "which codes are set?"
   answered from the scan. The trees are parsed, not pasted: a manual procedure is a big step table (median about
   3,400 characters, up to 18,000), and cutting one to fit a prompt can drop the very steps that matter.
   `app/procedures.py` splits them into whole numbered steps, follows the manual's own "refer to" links
   to other procedures, and fits the steps that matter for this scan into the budget.
2. **Baked DTC cards** (`card_baking/`): one card per trouble code, combining the manual's procedure with real-world
   fixes **scraped from Reddit and owner forums and checked for credibility** before they count:
   - Threads are filtered to likely repair threads. A model then pulls out the car, the code, what fixed it, and
     whether the fix was confirmed: the original poster says it worked, or another owner with the same problem does.
     Suggestions nobody confirmed and unresolved threads don't count as fixes.
   - Every extract must quote the sentence it came from, and a quote that isn't actually in the thread throws the extract out.
   - Causes are ranked by how many owners confirmed them. The card is written with a source id on every claim, then a
     second pass drops any claim its sources don't support (dropped claims are kept for review).
   - Torque values, capacities and part numbers on a card are copied from the manual tables, never written by a model.

   **What card baking is, in plain words:** each card belongs to one diagnostic trouble code (the codes behind a
   check engine light, like P0301) on one car model and year range. When the deck reads that code from the car,
   it pulls that car's card for it. With no code set, no card is used. A manual tells you how to test for a code,
   but not which cause owners actually find most often. A card adds that. On the PC, a small model reads thousands of forum and Reddit threads
   and keeps only fixes the owner confirmed, each backed by a quote that's checked against the thread. Python
   counts those fixes per cause. A bigger model then writes one card per code from the manual's procedure, the
   counts and the TSBs, citing a source for every claim. A second pass throws out any claim its source doesn't
   back up, and Python strips any spec or part number the model wrote and puts in the manual's real ones. It runs
   once per car model (about 6 hours on an RTX 3070), so the deck just looks the card up.

   **Why bake them ahead of time:** the deck's small models have a short context window and little time in the
   field. Reading dozens of raw threads per code would use up that room and invite the model to get lost or invent
   things. A card packs the useful part into a few hundred tokens: what owners actually saw, heard and smelled with
   that code, which causes turned out to be real and how often, and the diagnostic logic for telling them apart
   (what to check first and what each result means). The small model gets real-world context and a reasoning path
   it couldn't build itself, without spending its budget on raw forum text. It also gives the models some room to
   look past the service manual without slipping into made-up answers: every cause on a card is one that real owners
   confirmed, with its source.

   **Where the idea came from:** a question about how the original Pokémon games fit a whole world onto a Game
   Boy, and whether that kind of squeezing could work on the Orange Pi. Writing assembly wouldn't help here: the
   NPU library and SQLite are already native code, and the car's own link is capped at 4800 baud. But the mindset
   carries over: do the heavy work ahead of time on the big machine, compress everything (8-bit models, 8-bit
   search vectors that are 4x smaller), and keep what the small device has to read short. Card baking is that idea
   applied: the RTX 3070 spends hours so the deck can answer in a moment.

   ```mermaid
   flowchart TB
       subgraph J1["Job 1: extract confirmed fixes (small model, Qwen3.5-9B)"]
           TH["Reddit + forum threads<br/>for this make"] --> F["Keyword filter, no model<br/>(codes, symptoms, 'fixed', 'turned out'...)"]
           F --> X{{"Model reads each thread → JSON:<br/>car, codes, fix, part, cause bucket,<br/>confirmed? + a quoted sentence as evidence"}}
           X --> Q{"Is the quote really<br/>in the thread?"}
           Q -- "no" --> NOPE["Not counted as confirmed"]
           Q -- "yes" --> C{"Who confirmed it?"}
           C -- "original poster says it worked<br/>or another owner with the same problem" --> OK[("Confirmed fixes<br/>(work DB)")]
           C -- "only suggested / unresolved" --> NOPE
       end

       subgraph J2["Job 2: bake one card per code (Qwen3.6 35B)"]
           CODES["Every code with a manual procedure<br/>for this model + years<br/>(or 3+ confirmed forum fixes)"] --> GATHER
           OK --> COUNT["Count confirmed fixes per cause, in SQL<br/>this car's count if 3+ owners of it confirmed,<br/>else every model of the make"]
           COUNT --> GATHER["Sources for the code, each with an id<br/>· manual definition + diagnostic procedure (+ its 'refer to' pages)<br/>· cause counts + example threads<br/>· TSBs, recalls, complaints for this car"]
           GATHER --> W{{"Model writes the card as JSON:<br/>summary, causes in count order,<br/>how to check each, test steps.<br/>Every claim cites a source id"}}
           W --> V{{"Second pass, per cause and step:<br/>does the cited source really support it?<br/>yes / partly / no"}}
           V -- "no, or cites nothing real" --> DROP["Dropped, kept in dropped_json<br/>for review (wildcard can see them)"]
           V -- "yes / partly" --> SCRUB["Python scrub: any torque, capacity or<br/>part number the model wrote is replaced<br/>with 'see manual' / 'see parts list'"]
           SCRUB --> ADD["Python adds specs and book labor<br/>copied from the manual tables"]
       end

       ADD --> CARD[("dtc_card in kb/&lt;make&gt;.db<br/>+ keyword index + vectors")]
       CARD --> USE["Given to the model next to the manual's own tree;<br/>specs on it come from the manual tables"]
   ```

   **Why community data belongs next to the manual at all:** factory service manuals are written around the factory's
   own procedures, warranty repairs and liability, for a car that's been maintained by the book. Most cars aren't,
   especially older ones and ones with several previous owners. Skipped services, past repairs and worn parts
   cause problems the manual never describes. Owners and mechanics have also found shortcuts and workarounds the
   manual doesn't mention, like pulling an engine without disconnecting the power steering or the A/C system. The
   community layer brings that real-world experience in, and the manual stays first for specs and test steps.

3. Other manual pages: specs, connector views, component tests, cross-references.
4. **Community reports**: what owners tested, ruled out and fixed, extracted from forum and Reddit threads and
   linked back to manual sections (`kb/build_community.py`). The model can rank a cause on them, with the thread
   cited, and every outcome is labelled **"claimed"**: an owner said it fixed the car, nobody verified it.
   Why it exists, how it differs from the baked cards' filter, and how it was vetted and embedded:
   [docs/COMMUNITY_DATA.md](docs/COMMUNITY_DATA.md).

   **How the threads are read.** Every thread kept by the keyword pass is searchable as raw text. The useful ones
   then get a full read by a local model that pulls out, as structured JSON, the car, the symptoms, each test and
   its result, what was ruled out and why, the suggestions, and the outcome. Every item has to quote the sentence
   it came from, and Python checks the quote is really in the thread.
   - **Which threads:** ones that mention a test, an outcome or a trouble code *and* have at least 3 replies, which
     is 68,770 threads for Subaru and Chevrolet. Threads where the owner reports a fix go first, so the most useful
     ones are done early.
   - **Which model, and why:** a 9B model (Qwen3.5-9B, 4-bit, four parallel requests on the RTX 3070) was tested
     against the 30B model it replaced, on the same threads, with the results graded blind. The 9B made fewer
     mistakes (9 wrong items vs 26), failed the quote check less often (1.1% vs 3.7%), and ran about 4.5x faster
     (691 vs 148 threads an hour). It did return slightly more malformed replies (2.9% vs 0.6%). A lighter "code
     fills the easy fields" mode was faster still but was dropped, because it missed important items. Accuracy decided; speed only counted once accuracy held.
   - **Sharing one GPU:** the run takes about 100 GPU hours, so it works in scheduled windows (7 pm-10 am and
     11 am-4 pm). In between, the extraction stops cleanly, the GPU is handed back, and the picture server and the
     Home models are free for real diagnosis. It resumes where it left off, without losing or repeating threads.
5. NHTSA complaints, TSBs, recalls and investigations; StackExchange Q&A; a general automotive knowledge base.
6. **The same fault on other makes** (`/wide`, `app/cross_make.py`): owner-confirmed fixes for the same code meaning
   on every make, grouped by mechanism and marked as background knowledge. Generic codes are matched by meaning, so
   P0303 also finds P0301 and P0300 threads; maker-specific codes stay with their make. This is the "40 years of
   cars" part: a fault that's rare on your model may be well known on another one built the same way.

Manual sources: Subaru factory service manuals (PDF), Operation CHARM (most makes, up to the early 2010s) and, optionally,
LEMON Manuals for newer cars. See [the build guide](docs/BUILD_GUIDE.md#where-the-manuals-come-from).

Rules the code follows: no hard-coded symptom-to-cause maps, no canned answers. When there's no source, it shows
nothing rather than guessing. Broken chart steps are shown as the page text with a jump to the page, never filled in.

### 5. Models
| Where | Fast | Deep | Think harder | Search |
|---|---|---|---|---|
| Deck (RKLLM on NPU) | Qwen3-1.7B, fine-tuned (v3, w 0.5) | Qwen3-4B, fine-tuned (v3, w 0.3) | the fine-tuned 4B (THINK HARDER) | Qwen3-Embedding-0.6B |
| Home PC (Ollama, `--home`) | Qwen3.6 35B-A3B | Qwen3-Next 80B-A3B Instruct | Qwen3-Next 80B-A3B Thinking | same |
| Home PC (llama.cpp) | Qwen4-35B-A3B | Qwen4-35B-A3B, thinking first (low effort) | same | same |

The top-bar MODELS switch picks DECK, PC OLLAMA or PC LLAMA.CPP. Ollama is still the config default, but on my PC
Home mode runs Qwen4-35B-A3B through llama.cpp, thinking on with the model card's sampling settings and a 12K
thinking budget.

How the deck, tuned and PC models compare is near the top of this page: [How well it works](#how-well-it-works).

The deck models are fine-tuned in four stages (continued pretraining, SFT, DPO, then a weight blend), trained on
Colab and converted to RKLLM with `colab/cyberdeck_colab_export_rkllm.ipynb`
([docs/FINETUNING_PIPELINE.md](docs/FINETUNING_PIPELINE.md), [docs/BLEND_SWEEP_V3.md](docs/BLEND_SWEEP_V3.md)). The
1.7B answers by default and THINK HARDER hands a case to the 4B; both fit in the Orange Pi 5's 16 GB at once.

Home mode falls back to the deck's own models whenever the PC can't be reached. (Speeds quoted anywhere in these docs were measured on an RTX 3070 PC and a 16 GB Orange Pi 5; yours will vary with your hardware.) There's no agent framework:
each model has a fixed job, and Python does the bookkeeping.

### 6. Voice (offline)
"Hey deck" wake word (Vosk, closed phrase list, so shop noise is ignored), dictation into any text box
(whisper.cpp), and spoken answers to quick lookups like "torque for exhaust manifold" (pyttsx3 / espeak-ng /
Piper). Diagnoses and prices stay on screen. See `app/README.md`.

---

## Why an Orange Pi 5

The deck has to run two language models, an embedding model, offline voice, a PyQt app and the car link, all at
once, offline, on a tool battery. The Orange Pi 5 fits that job better than the usual small boards:

- **It has an NPU that runs LLMs.** The RK3588 chip has a 6 TOPS neural processing unit, and Rockchip's RKLLM
  toolkit converts a normal Hugging Face model (Qwen3 here) into a quantized 8-bit `.rkllm` file that runs on it. That
  is a one-time conversion on the PC, not training. The models run on the NPU, which leaves the CPU free for the
  app, search, voice and the car link.
- **16 GB of RAM.** A 1.7B and a 4B model loaded side by side, plus the embedding model and SQLite, need room. 16 GB
  holds them all without swapping.
- **Eight CPU cores** (four fast Cortex-A76, four efficient A55). The voice listener runs on the small cores so
  it never slows the big ones.
- **An M.2 NVMe slot**, so the make databases and manual pictures live on a fast SSD instead of an SD card.
- **Low power.** It runs from a 12 V tool battery through a buck converter.

**Compared with a Raspberry Pi 5:** a great general-purpose board, but it has no NPU of its own, so a language
model runs on the CPU and competes with everything else the deck is doing, unless you add a separate
accelerator board.

**A Raspberry Pi can still work in Home mode.** If the models are always streamed from a desktop running Ollama
(over Tailscale, see Home mode), the board only runs the app, search and the car link, and a Raspberry Pi 5 should
manage that. The cost is offline use: with no NPU there's no model on the deck when the PC can't be reached, so
out in the field you'd be down to the no-model tools (manual search, specs, the diagnostic trees, live data). The
Orange Pi's NPU is what lets the deck keep diagnosing with no connection at all. (This setup hasn't been tested on
a Raspberry Pi yet.)

That also makes it the cheapest way in, and a use for a Raspberry Pi you already have lying around, as long as
you have a desktop with a decent GPU to run the models. Rough minimums (untested, from what the app needs):
- **Raspberry Pi 5 or Pi 4 with 4 GB or more, on 64-bit Raspberry Pi OS:** should run the full app. With 4 GB,
  turn the embedding search off (`"embed_model": "off"`) and use keyword search only;
  with 8 GB the embedding model can run on the Pi's CPU.
- **Pi 3 (1 GB):** marginal. The window and keyword search might run, but slowly, with no room for embeddings.
- **Pi Zero 2 W (512 MB):** not enough memory for the app. It could only ever be a small OBD-to-Wi-Fi bridge, and
  that isn't built.

**Compared with an NVIDIA Jetson Nano:** the original Nano has only 4 GB of memory, shared between the CPU and the
GPU, which isn't enough for a 4B model plus everything else, and its software is stuck on an old Ubuntu. The newer
Jetson Orin Nano is capable, but it costs more and has 8 GB of shared memory, half of what the Orange Pi has.

**The trade-off:** RKLLM is Rockchip's own toolkit, so models need that conversion step, and the board's Linux
images are community-maintained. You need a kernel with NPU driver 0.9.7 or newer for RKLLM 1.3.1 (the build guide
covers this). For this job, that's a fair price for a real NPU and 16 GB.

## Engineering notes

- **One database per make.** The deck only has to hold the makes it will actually see, and each make can be
  rebuilt on its own without touching the others. Adding a make is one command (`tools/make_full.sh <make>`), not a
  project. The builds are resumable, and a lock makes sure only one GPU job runs at a time.
- **Models and databases are modular.** The car knowledge lives in the databases, not in model weights. The
  fine-tuning in `finetune/` teaches the deck models how to reason over that evidence and cite it; the facts still
  come from the databases. So you can swap any model for a bigger, smaller or newer one
  to suit your hardware, and drop in better ones as they come out. On the PC that means changing a model name in
  `app/config.json` (`home_fast`, `home_deep`, `home_think`, any Ollama model). On the deck it means converting the
  new model to RKLLM format (`tools/export_qwen3_rkllm.py`, a one-time conversion, not training) and pointing
  `fast_model` / `deep_model` / `think_model` at it. Databases work the same way: copy in only the makes you need,
  or rebuild one when new data arrives, and the app picks it up. The one exception is the embedding model, which
  is tied to the stored search vectors: change it and you re-run the builder's `embed` step.
- **No per-ECU tables for Subaru live data.** The ECU's own SSM2 init reply carries capability bits that say which
  live values, switches and tests it supports, so the deck reads them straight from the car instead of needing a
  definition file for every ROM. As a cross-check, the trouble-code maps from FreeSSM and RomRaider (the two
  open-source Subaru tools) were compared and agree on 537 of 539 codes.
- **By the numbers** (as built on the author's PC). The raw material is huge:
  - **Manuals:** CHARM service information for 46 makes (decades of cars; 7 rare or non-US makes were dropped Dec 11), about 650 GB of manual pictures, plus
    ten converted factory service manuals for Subarus.
  - **Community:** over a million Reddit and forum threads across 37 makes, with millions of comments (Subaru alone
    is about 88,000 Reddit posts and 767,000 comments). A cheap keyword pass kept 803,000 useful threads, a local
    model read the repair threads for confirmed fixes, and 80,036 Subaru threads are embedded for search.
    The Subaru community database (merged Nov 11 2026) holds 29,899 checked threads: 149,444 cause mentions,
    61,381 tests, 33,578 reasoning chains and 493,649 links to manual sections. How it was built and vetted:
    [docs/COMMUNITY_DATA.md](docs/COMMUNITY_DATA.md).
  - **Government data:** NHTSA TSBs, complaints, recalls and defect investigations for every make (a 2 GB source
    database), plus the NHTSA VIN decoder.
  - **Community extraction:** owner-confirmed fixes, tests and ruled-out parts have been extracted for 27 makes so far.
  - **Cards:** 11,261 baked across 20 makes (Dec 2026). The first were 176 for the 1998-2002 Forester and 1,686 for
    the 2003 Tahoe.

  All of that is boiled down into one plain SQLite file per make that a 16 GB Orange Pi can search offline in a
  moment. All the make databases together come to about 70 GB. The Subaru database, for example, is about 1.2 GB
with its community layer and holds roughly 160,000 manual sections, 6,500 torque
  specs, 46,000 labor and part-number rows, about 18,000 TSBs and 13,500 complaints, with keyword indexes and 8-bit
  search vectors built in. Pictures stay on the PC and are streamed when it's reachable, or shipped as small WebP
  files for the manuals that matter.
- **Playing fair with data sources.** The Row52 junkyard crawler is switched off because Row52's terms forbid
  scrapers, so yard inventory comes from lists you paste or alert emails. Forum threads come from the Wayback Machine's
  public copies, never from the live site. The pipeline checks each forum's robots.txt first and skips any that
  block AI crawlers; the Ultimate Subaru pull ran before that check was added. Closed tools' internals are never extracted.
- **Built for the field.** The finished deck has no touchscreen: everything works from the keyboard, and the
  trackball is a bonus. It runs from a Milwaukee M12 tool battery through a low-voltage cutoff and two buck
  converters, and the screen layout works in landscape or portrait. The dark theme's colours always mean the same
  thing: forest green is your turn, teal is only ever live data, purple is a source or citation, and amber is out
  of spec, always with a word next to it, never colour alone.

## Safety

- **Reading is the default.** READ CAR only sends identify and read requests.
- The only writes are on the **TESTS** screen, behind a TEST MODE switch that starts off on every launch:
  - FreeSSM's Subaru actuator tests. Only the ones this ECU advertises are offered, the test connector must be in,
    the engine must be off, each test asks for confirmation, and each one stops after 30 s.
  - Clear Subaru ECU memory, and OBD-II mode 04 clear codes.
  - STOP ALL, which never asks.
  Anything else is refused in code (`app/ssm/ssm_tests.py`).
- **Never:** flashing, security-access unlocks (UDS $27, GM $AE), adjustments, or commands that aren't documented
  by an open-source project you can check. Please keep it that way in forks.
- This is a hobby project with no warranty (see LICENSE). Check every reading and spec against the factory manual
  before you put a wrench on a car.

---

## Repository map

| Path | What |
|---|---|
| `app/` | **Cyberdeck Home, the main app** (`cyberdeck_gui.py`), LLM backends (RKLLM ctypes, Ollama, llama.cpp / OpenAI-compatible, Claude), retrieval, live data, suspects and repair-plan logic (`workflow.py`), cross-make evidence (`cross_make.py`), source checks, voice, theme |
| `app/ssm/` | Subaru SSM2: telemetry logger, capability decoding, tests, cable detection, SSM-through-EX probe |
| `teamdeck/`, `team/` | Optional Team mode: the Home app with a team (Claude, Gemini, GPT-OSS, local Qwen) as its model; PC service, read-only MCP server, runner ([docs](docs/TEAM_MODE.md)) |
| `bizdeck/` | Cyberdeck Office: clients, jobs, time clock, estimates and invoices, email, reports; Diagnose page (chart walk, repairs, work order), Inspection page, *Prepare car DB*; reads the deck's record files ([README](bizdeck/README.md)). Business data stays in git-ignored `business/` |
| `manualdeck/` | Manual Viewer: read-only FSM + CHARM pages with pictures, bulletins/NHTSA, owner threads and DTC cards per make ([README](manualdeck/README.md)) |
| `quickask/` | Quick Ask: pick a make, ask one question, see the answer beside the manual rows it came from ([README](quickask/README.md)) |
| `kb/` | Knowledge-base builders, retriever, embedder, telemetry and community builders, tests |
| `card_baking/` | Per-DTC card baker (PC GPU): forum/Reddit fix extraction with confirmation and quote checks, then sourced cards |
| `makes/` | The generic per-make pipeline (`make_pipeline.py`), 36 make profiles plus shared Reddit and search profiles, and GM VPW / mode 22 live reader |
| `parts_sourcing/` | Part-number interchange, QR links, junkyard sync and quotes |
| `tools/` | Full per-make builds, deck sync, CHARM picture server, RKLLM model export, status |
| `kb/sources/` | Source loaders: NHTSA flat files + RomRaider (`diag_db.py`), Reddit (`reddit_scrape.py`, `pushshift_load.py`), CHARM LMDB reader (`charm_ingest.py`) |
| `finetune/`, `colab/` | Optional deck-model fine-tuning: dataset parity builders, SFT + DPO scripts, RKLLM export and Colab notebooks ([finetune/README.md](finetune/README.md), [docs/FINETUNING_PIPELINE.md](docs/FINETUNING_PIPELINE.md)) |
| `sim/` | Offline simulators & model evaluation harnesses: 52-make fleet simulator (`fleet_sim.py`), offscreen Qt app harness & blind grader (`run_sim.py`, `blind_grade.py`), UI scenario loader (`scenario.py`), and `diagent/` manual-led test harness ([sim/README.md](sim/README.md)) |

## All documentation

Every README and guide in the repo, in one place.

**Folder READMEs**

| README | What it covers |
|---|---|
| [app/README.md](app/README.md) | The Home app: screens, models and their jobs, config, how to run it |
| [app/ssm/README.md](app/ssm/README.md) | Subaru SSM2 tables from FreeSSM, checked against RomRaider, and what exists online |
| [kb/README.md](kb/README.md) | The per-make knowledge databases: what's in each one and how it's built |
| [makes/README.md](makes/README.md) | The generic per-make build pipeline and make profiles |
| [card_baking/README.md](card_baking/README.md) | Diagnostic cards: one per trouble code, built on the PC from owner-confirmed fixes |
| [parts_sourcing/README.md](parts_sourcing/README.md) | Part-number QR links and junkyard interchange |
| [teamdeck/README.md](teamdeck/README.md) | Team mode: the Home app with a team of models as its brain |
| [bizdeck/README.md](bizdeck/README.md) | Cyberdeck Office: the shop side, and how deck records reach a job |
| [manualdeck/README.md](manualdeck/README.md) | Manual Viewer: browse a car's manual pages without a model |
| [quickask/README.md](quickask/README.md) | Quick Ask: one question against one make's database |
| [finetune/README.md](finetune/README.md) | Fine-tuning the deck models: datasets, training stages, RKLLM export |
| [sim/README.md](sim/README.md) | Simulators, ECU emulators and model test harnesses |
| [sim/diagent/README.md](sim/diagent/README.md) | diagent, the manual-led agent kept as a test harness |
| [docs/adr/README.md](docs/adr/README.md) | Architecture decision records |

**Guides and background (`docs/` and elsewhere)**

| Page | What it covers |
|---|---|
| [docs/BUILD_GUIDE.md](docs/BUILD_GUIDE.md) | Step-by-step build: hardware, OS, models, databases, first scan |
| [docs/SINGLE_CAR_LAPTOP.md](docs/SINGLE_CAR_LAPTOP.md) | One car on any laptop |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | How the databases, models and live data fit together, in diagrams |
| [docs/CAR_LINK_AND_SIMULATORS.md](docs/CAR_LINK_AND_SIMULATORS.md) | The OBD and Subaru SSM scripts, the simulated cars they're tested against, and why each exists |
| [docs/COMMUNITY_DATA.md](docs/COMMUNITY_DATA.md) | Community data: what owners tested, ruled out and fixed, and how it's checked |
| [docs/TEAM_MODE.md](docs/TEAM_MODE.md) | Team mode: what it is, how to run it, results, and how far each make's database is |
| [docs/FINETUNING_PIPELINE.md](docs/FINETUNING_PIPELINE.md) | Why and how the deck models are fine-tuned |
| [docs/BENCHMARK_RESULTS.md](docs/BENCHMARK_RESULTS.md) | First fine-tuning results, and why they deserve caution |
| [docs/BENCHMARK_V2_HOLDOUT.md](docs/BENCHMARK_V2_HOLDOUT.md) | v2 fine-tune on 140 held-out repairs: zero invented numbers, DPO finding |
| [docs/BENCHMARK_QWEN4.md](docs/BENCHMARK_QWEN4.md) | Why Qwen4 is the PC model |
| [docs/BLEND_SWEEP_V3.md](docs/BLEND_SWEEP_V3.md) | v3 training, the SFT/DPO blend sweep, and every model (1.7B, 4B, Qwen4) on 140 held-out repairs |
| [docs/benchmarks/v3_sweep_judge.md](docs/benchmarks/v3_sweep_judge.md) | Blend sweep: per-case judge ranks |
| [docs/benchmarks/v3_sweep_claude_audit.md](docs/benchmarks/v3_sweep_claude_audit.md) | Blend sweep: second grade, manual and database use, invented numbers |
| [docs/benchmarks/v3_sweep_three_cases.md](docs/benchmarks/v3_sweep_three_cases.md) | Blend sweep: three cases side by side across every model |
| [docs/BUILD_ESTIMATES.md](docs/BUILD_ESTIMATES.md) | Rough time and disk size for a single-car build |
| [docs/DESIGN_HISTORY.md](docs/DESIGN_HISTORY.md) | How the design evolved: dead ends and key decisions |
| [app/VIN_DECODING.md](app/VIN_DECODING.md) | How a VIN picks the car and its database |
| [parts_sourcing/INTEGRATION.md](parts_sourcing/INTEGRATION.md) | How parts sourcing plugs into the app |

## Quick start (if you already have the hardware and databases)

```bash
git clone https://github.com/charlie-nolan/open-diag-cyberdeck.git
cd open-diag-cyberdeck && python3 -m venv venv && venv/bin/pip install -r requirements.txt
cp app/config.example.json app/config.json
cd app && ../venv/bin/python cyberdeck_gui.py            # add --home to use the PC's models
```

The checkout can live anywhere: every script and module finds its files relative to its own place in it.
For everything else, see the [build guide](docs/BUILD_GUIDE.md).

## Status

Working: car ID, OBD-II reads through the EX on real cars (a 2003 Tahoe on J1850 VPW), SSM2 live data over KKL on a
2002 Forester, the Home app on the PC and the deck, Home mode (Ollama or llama.cpp), the models on the NPU running
off the tool battery, the fine-tuned 1.7B and 4B deck models (scored on 140 held-out repairs, see
[How well it works](#how-well-it-works)), and builders for 50+ makes. The two-way (actuator) tests also work on the
Forester in test mode, but they aren't a focus.

Not yet proven: SSM2 through the EX, a long field session on the tool battery, and the new Suspects and Repair Plan
screens on real cars. Real-world use so far is two cars, my 2002 Forester and a friend's 2003 Tahoe. The benchmarks
use owner-confirmed fixes from forum threads across many makes, which is broader but noisier, and I'm the only
grader so far.

Photos (placeholders until proper screenshots and screen recordings):

| | |
|---|---|
| ![The deck in the car, OBDLink EX in hand](docs/photos/deck-with-obdlink.jpg) | ![2002 Forester intake: codes and live data read by the deck (VIN blurred)](docs/photos/forester-intake.jpg) |
| ![Forester verdict log, 2026-10-31: P0303/P0304 traced to a dead front O2 sensor](docs/photos/forester-verdict-log.jpg) | ![Forester live data over OBD-II: 17 PIDs](docs/photos/forester-live-data.jpg) |
| ![Maintenance screen for the Forester at 289,160 mi](docs/photos/forester-maintenance.jpg) | ![Power wiring in the case: M12 pack, low-voltage cutoff, buck converters, USB hub](docs/photos/case-power-on.jpg) |
**Team mode** (Nov 2026, optional): teamdeck runs the same Home app, where Claude, Gemini, GPT-OSS and the local
Qwen work each case together with read-only database lookups, and Claude makes the final call. In PC tests it had
half the unsupported numbers of the local models alone. Details: [docs/TEAM_MODE.md](docs/TEAM_MODE.md).
The Subaru database is the furthest along (factory manuals, baked cards, owner threads); Chevrolet has cards and owner
threads; the other makes tested have CHARM and NHTSA data only, so far.

| | |
|---|---|
| ![Team run on the 2002 Forester](docs/photos/team-run-forester.png) | ![Team run on the 2003 Tahoe](docs/photos/team-run-tahoe.png) |

Next: log 10 or more real cars, including ones that aren't mine or a friend's; get a second, blind grader for the
benchmarks; and finish proving the deck itself in the field. Later: a vision pass that reads chart pictures into
walkable steps, real-time parts prices, and more makes' extended live data.

**A real diagnosis.** A friend's 2003 Chevy Tahoe had a dead horn and dead steering-wheel buttons. The plan was to
get the multimeter out and start checking fuses. Instead, describing the symptoms in Brainstorm was enough: the
deck pointed at a failed spiral cable (the clockspring in the steering column), a known problem on that truck that
the author didn't know about. Typing "spiral cable" into the Repair Guide tab then brought up the full replacement
procedure.
Follow-up questions in the same chat explained why the spiral cable tends to fail on that truck, and rated the job
about 7/10 if you're comfortable working around airbags, 8-9/10 if you're not, because of the airbag risk.

## Tests

```bash
venv/bin/python -m pytest                               # every suite (pytest.ini); no data files needed
```

The suite covers the quote checks behind the community data, the telemetry zone parser, unit handling in live
data, NHTSA layout checks, source hashes, OBD-II decoding against simulated adapters, verdict parsing and the
parts tools. Tests that need a database you haven't built skip and say why. GitHub Actions runs it on every
push (`.github/workflows/tests.yml`).

- **Offline ECU / simulator harnesses ([`sim/README.md`](sim/README.md)):** [kb/tests/test_obd_all.py](kb/tests/test_obd_all.py) simulates ELM327 adapters over a `pty` (`ISO 9141`, `J1850 VPW`, `CAN` with Mode 06 and a second ECU), [kb/tests/test_obdb.py](kb/tests/test_obdb.py) simulates CAN OBDb Service `21`/`22` reads, [makes/tests/fake_vpw.py](makes/tests/fake_vpw.py) emulates an OBDLink EX (`STN2230`) on a GM J1850 VPW truck with Mode 22, [kb/tests/test_ssm_live.py](kb/tests/test_ssm_live.py) builds synthetic Subaru SSM2 capability replies from FreeSSM tables, and `sim/` provides [`sim/fleet_sim.py`](sim/fleet_sim.py), [`sim/run_sim.py`](sim/run_sim.py) + [`sim/blind_grade.py`](sim/blind_grade.py), [`sim/scenario.py`](sim/scenario.py), and [`sim/diagent/`](sim/diagent/README.md) for pre-build validation and post-training benchmarks.
- **Fine-tuning & verification guide:** [finetune/README.md](finetune/README.md) documents all training datasets, deterministic runtime-parity injections (`procedures`, `telemetry_ref`, Mode 06, `past_readings`, `sanity_check`), Stage 2a stratified DPO, `logs/diag_feedback.jsonl`, and exact simulator/training verification commands.

## How this was built

Built with AI coding tools (Claude Code, plus local Qwen models). I designed the architecture, set the rules (every
value cites a source, Python computes anything exact, nothing actuates without interlocks), audited the model output,
and tested everything on real vehicles. Shared in case it helps anyone working on the same cars or boards.

How the design evolved, from the first idea to now, including the dead ends and every key decision: **[docs/DESIGN_HISTORY.md](docs/DESIGN_HISTORY.md)**.

## Related projects

- **[open-diag-laptop](https://github.com/charlie-nolan/open-diag-laptop)**: one car on any laptop, pinned to a tested
  version of this repo ([docs/SINGLE_CAR_LAPTOP.md](docs/SINGLE_CAR_LAPTOP.md)).
- **Apps in this repo that share the databases**: [Cyberdeck Office](bizdeck/README.md) (takes the deck's findings
  into a job), [Manual Viewer](manualdeck/README.md), [Quick Ask](quickask/README.md), [Team mode](teamdeck/README.md).
  How they hand off: [app/README.md](app/README.md#other-apps-it-works-with).

**[aligndeck](https://github.com/charlie-nolan/aligndeck)** is a separate app by the same author: wheel alignment
(camber and toe) from printed ChArUco targets and any camera. The spin axis comes from rolling the car, so error in
how the target is mounted on the wheel drops out, and how far to turn each adjuster comes from a guided calibration
on the car. Status: validated against synthetic photos (within 0.03°, 17 tests); the first run on a real car is
still to come.

## License and credits

GPL-3.0-or-later (see `LICENSE`). `app/ssm/freessm_ssm2_tables.json` and the test commands are derived from
[FreeSSM](https://github.com/Comer352L/FreeSSM) (GPL-3), which is why the whole project is GPL.

Also used, not bundled: RomRaider logger definitions, PCMHammer's PID list (GPL-3), NHTSA vPIC / complaints /
TSBs / recalls (public domain), python-OBD, Rockchip rknn-llm, Qwen3 models (Apache-2.0), Vosk, whisper.cpp,
sqlite-vec.

Not affiliated with Subaru, GM, Rockchip, OBDLink or any parts seller. Trademarks belong to their owners.
