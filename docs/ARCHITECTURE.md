# How the databases, the models and live data fit together

Seven diagrams: how the databases are built (on the PC, once), what is inside a make's database, what
happens on the deck every time you ask a question, what each Brainstorm/Chat mode does and saves, how the
Suspects and Repair Plan screens turn the case into a job, how the older one-shot Final Diagnosis builds its plan,
and how the per-code cards are baked. GitHub draws them from the Mermaid text below.

The short version: **the models never answer from memory.** Python reads the car, judges every reading against
the manual's ranges and pulls the right pages out of SQLite. The model gets that evidence, from this car's manual,
owner fixes and the same fault on other makes, to reason over and rank, and it has to cite it. Specs and
procedures always come from the manual.

## 1. Building the databases (PC, offline)

```mermaid
flowchart LR
    subgraph SRC["Raw sources (downloaded by you, never in this repo)"]
        CHARM["CHARM / Operation CHARM<br/>service info, all makes"]
        FSM["Factory service manual PDFs<br/>(+ optional LEMON manuals)"]
        NHTSA["NHTSA: TSBs, complaints,<br/>recalls, investigations"]
        FORUM["Reddit + forum threads<br/>(Wayback Machine copies),<br/>Mechanics StackExchange"]
        RR["RomRaider / FreeSSM defs,<br/>OBD-II PID tables"]
        VPIC["NHTSA vPIC VIN data"]
        BOOKS["Public-domain repair books<br/>(Army/Navy manuals, EPA, Wikipedia)"]
    end

    subgraph BUILD["Builders (kb/, makes/, card_baking/)"]
        B1["build_subaru_kb.py<br/>charm · fsm · diag · labor"]
        B2["add_nhtsa.py · add_investigations.py<br/>add_stackexchange.py"]
        B3["build_community.py<br/>extract fixes (local LLM),<br/>audit for credibility"]
        B4["bake_cards.sh<br/>one card per DTC"]
        B5["build_telemetry.py<br/>healthy zones from the manual"]
        B6["build_general_kb.py"]
        B7["makes/make_pipeline.py<br/>every other make from a profile:<br/>same steps, one command per make"]
        EMB["embed<br/>Qwen3-Embedding-0.6B<br/>int8 vectors"]
    end

    subgraph OUT["Finished databases (copied to the deck)"]
        MK[("kb/&lt;make&gt;.db<br/>one per make")]
        TH[("kb/&lt;make&gt;.threads.db<br/>raw community threads")]
        ID[("kb/vin.db · kb/romid.db<br/>vehicle ID")]
        GEN[("kb/general.db<br/>general repair books")]
    end

    CHARM --> B1
    FSM --> B1
    NHTSA --> B2
    FORUM --> B3
    B3 --> B4
    RR --> B5
    RR --> ID
    VPIC --> ID
    B1 --> MK
    B2 --> MK
    B3 --> MK
    B3 --> TH
    B4 --> MK
    B5 --> MK
    BOOKS --> B6 --> GEN
    CHARM --> B7
    NHTSA --> B7
    FORUM --> B7
    B7 --> MK
    B7 --> B3
    EMB -. "vectors for search" .-> MK
    EMB -.-> TH
    EMB -.-> GEN
```

## 2. Inside one make's database (`kb/<make>.db`)

```mermaid
flowchart TB
    subgraph MANUAL["Manual layer (the final word on specs and procedures)"]
        S["section<br/>every manual page, with its path<br/>and pictures"]
        SV["section_vehicle<br/>which years/models a page covers"]
        DTC["dtc + dtc_procedure<br/>code definitions and the<br/>step-by-step diagnostic trees"]
        SP["spec<br/>torque, capacities, clearances"]
        LAB["labor<br/>book hours + OEM part numbers"]
    end
    subgraph TEL["Telemetry layer"]
        TP["telem_param + telem_source_map<br/>how each cable's raw value becomes<br/>one named reading"]
        TC["telem_condition<br/>idle, cruise, load, warm-up..."]
        TZ["telem_zone<br/>healthy range per condition,<br/>each row quoting its manual page"]
        TPA["telem_path<br/>where the manual sends you<br/>when a reading is out of range"]
    end
    subgraph COMM["Second-hand layer (evidence the model can rank on, cited)"]
        CARD["dtc_card<br/>likely causes per code,<br/>counted from audited fixes"]
        KN["knowledge<br/>TSBs, recalls, complaints,<br/>confirmed forum fixes"]
    end
    subgraph SEARCH["Search indexes"]
        FTS["FTS5 keyword indexes<br/>(BM25)"]
        VEC["sqlite-vec tables<br/>embedding vectors"]
    end
    S --- SV
    S --- FTS
    S --- VEC
    SP --- FTS
    KN --- FTS
    KN --- VEC
    CARD --- FTS
    CARD --- VEC
    TZ --- TC
    TZ --- TPA
    TPA -. "points to" .-> S
```

## 3. Diagnosing on the deck (every question)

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

## 4. The Brainstorm / Chat screen: each mode, and what gets saved

Everything you type goes in one box. What happens next depends on how the line starts. Nothing a slash command
returns is saved on its own. Debate and wildcard results are kept only when you tap SAVE.

```mermaid
flowchart TB
    IN(["You type in the Brainstorm box"]) --> WHICH{"How does it start?"}

    %% ---- lookups with no model
    WHICH -- "/torque · /spec" --> TQ["Spec rows for that part<br/>from the make DB's spec table"]
    WHICH -- "/fsm · /fluids" --> FS["Best matching manual pages<br/>(keywords + embeddings),<br/>with their pictures"]
    TQ --> NOSAVE1["Shown on screen.<br/>No model, nothing saved"]
    FS --> NOSAVE1

    %% ---- normal chat
    WHICH -- "plain text" --> C1["Logged: the case notes list<br/>+ this car's chat record"]
    C1 --> C2["Look up evidence for the codes, symptoms,<br/>last questions and this message:<br/>manual tree first, then cards and<br/>owner-confirmed fixes only"]
    C2 --> C3["Prompt: case summary + live data judged<br/>+ evidence + last few exchanges<br/>+ 'weigh the mechanic's own theory:<br/>what fits, what doesn't, quickest test'"]
    C3 --> C4{{"Chat model<br/>deck: fine-tuned 1.7B (4B with THINK HARDER)<br/>home: Qwen4 35B (llama.cpp) or Qwen3.6 35B (Ollama)"}}
    C4 --> C5["Short conversational answer"]
    C5 --> C6["Answer logged to this car's chat record<br/>and kept for the next turn's context"]

    %% ---- debate
    WHICH -- "/debate [question]<br/>or text ending in /debate" --> D1["Look up evidence for the case + question<br/>(manual, cards, TSBs, forum fixes)"]
    D1 --> D2{{"Fast model"}}
    D2 --> D3["2-3 explanations, each with FOR,<br/>AGAINST and COST, then<br/>WHAT SETTLES IT. No winner picked"]
    D3 --> D4{"SAVE DEBATE?"}

    %% ---- wildcard
    WHICH -- "/wildcard [question]" --> W1["Gather long shots: case + 3 forum fixes<br/>(unverified) + causes the card's<br/>source check rejected, with why"]
    W1 --> W2{{"Deep model,<br/>high temperature"}}
    W2 --> W3["5 unlikely but possible causes,<br/>each with its clue in the case<br/>and a cheap test"]
    W3 --> W4{"SAVE WILDCARD?"}

    %% ---- saving
    D4 -- "no" --> GONE["Stays on screen only,<br/>never reaches the verdict"]
    W4 -- "no" --> GONE
    D4 -- "yes (/save)" --> CASE["This job's case<br/>(the open visit)"]
    W4 -- "yes (/savewild)<br/>marked as long shots" --> CASE
    C1 -- "your messages" --> NOTES["YOUR NOTES FROM CHAT<br/>(editable list)"]
    NOTES --> CASE

    CASE --> FD["Suspects (and the older Final Diagnosis)<br/>read the whole case: saved debate weighed<br/>as unresolved, saved wildcard weighed only<br/>if the evidence backs it"]
    CASE -- "filed with the visit<br/>(at intake, maintenance and verdict)" --> REC[("records/&lt;VIN&gt;.db<br/>this car's file:<br/>visit + case, readings, chat")]
    C6 --> REC
    REC -. "next time this car is scanned:<br/>past visits + same readings then vs now" .-> C3
```

## 5. Suspects and Repair Plan: from the whole case to a job

The main flow since Dec 2026 (`app/workflow.py`, `app/ui/screens/suspects.py`, `app/ui/screens/repairplan.py`). The
model ranks; Python checks the sources and builds the plan; the mechanic decides.

```mermaid
flowchart TB
    CASE(["The whole case<br/>codes, live data judged, symptoms,<br/>notes, saved debate / wildcard"]) --> EV["Evidence, each with a short source id<br/>manual tree and pages · baked card ·<br/>owner threads and owner tests ·<br/>same fault on other makes (/wide)"]
    EV --> RANK{{"Model ranks the suspects<br/>in its own likelihood order,<br/>citing ids, with tests to verify each"}}
    RANK --> CHECK["Python, per line: is the cited id, page<br/>or count one the deck gave out?<br/>colour by kind (manual, owner, card,<br/>other makes) or flag as made up"]
    CHECK --> COV["Coverage check: which codes and<br/>symptoms each suspect explains"]
    COV --> TABS["One tab per suspect<br/>(Python never reorders them)"]
    TABS --> YOU(["Mechanic tests, ticks confirmed /<br/>ruled out / not tested, types results"])
    YOU -- "RE-RANK WITH WHAT I MEASURED<br/>or NONE OF THESE" --> RANK
    YOU -- "SUBMIT CONFIRMED" --> PLAN["Repair Plan, almost all Python<br/>tools, parts, specs, labor time,<br/>the manual's procedure as printed<br/>(pick from up to 3), with pictures"]
    PLAN --> PACK["Job packet for the Office app<br/>+ optional customer explanation (model)<br/>+ repair pack (HTML)"]
    PLAN --> REC[("records/&lt;VIN&gt;.db")]
```

## 6. The older one-shot Final Diagnosis

Still on the Repair Plan screen as MODEL VERDICT (the old way), with THINK HARDER.

```mermaid
flowchart TB
    BTN(["MODEL VERDICT (the old way)"]) --> NOTES["Your edits to YOUR NOTES FROM CHAT<br/>are saved first (your version wins)"]
    NOTES --> CASE["The whole case<br/>vehicle · codes · live data judged against the manual ·<br/>test-drive log · symptoms · what's ruled out ·<br/>earlier visits + same readings then vs now ·<br/>saved debate · saved wildcard (long shots) ·<br/>chart readings · maintenance picked for today · chat notes"]
    CASE --> LOOK["Look up evidence for the case<br/>(bigger budget on the PC than the deck)<br/>1 manual diagnostic tree per code<br/>2 baked card causes<br/>3 best other manual page<br/>4 owner threads last, labelled 'ideas only'"]
    LOOK --> PROMPT["Prompt: case + evidence + rules<br/>· up to 5 issues on the PC, 3 on the deck<br/>· likeliest and cheapest to confirm first, say why<br/>· every idea in your notes gets its own issue, for and against<br/>· a part you already replaced is never issue 1<br/>· quote real numbers; never write part numbers or prices"]

    PROMPT --> TH{"THINK HARDER<br/>ticked?"}
    TH -- "no" --> DEEP{{"Deep model writes the plan<br/>deck: fine-tuned Qwen3 4B<br/>home: Qwen4 35B (llama.cpp) or Qwen3-Next 80B (Ollama)"}}
    TH -- "yes" --> DRAFT{{"Deep model writes a draft"}}
    DRAFT --> REV{{"Thinking model reviews the draft<br/>against the same case and manual text.<br/>Changes only what the evidence says is wrong,<br/>and says why. Reasoning shown, then hidden"}}
    REV -- "didn't finish or failed" --> KEEP["Draft kept,<br/>marked 'unchecked'"]
    REV -- "finished" --> PLAN
    KEEP --> PLAN
    DEEP --> PLAN["Plan in a fixed format<br/>SUMMARY, then per issue:<br/>WHY HERE · FOR · AGAINST · TEST · REPAIR · PARTS<br/>(+ ALSO DO: maintenance)"]

    PLAN --> PARSE["Python splits it into tabs"]
    PARSE --> SUM["SUMMARY tab<br/>order to work in + work order<br/>+ everything to buy"]
    PARSE --> ISS["One tab per issue"]
    PARSE --> FULL["FULL TEXT tab"]

    ISS --> PN["Part numbers for each PARTS name<br/>from the make DB (CHARM labor/parts tables),<br/>never from the model"]
    ISS --> SPC["Specs for the repair<br/>from the spec table"]
    ISS --> MAN["Manual removal/installation pages<br/>with pictures"]
    ISS --> BTNS["REPAIR GUIDE FOR THIS ·<br/>PARTS + PRICES FOR THIS"]

    PLAN --> SAVE["Verdict saved to the case"]
    SAVE --> PARTSTAB["Parts tab pre-filled with<br/>issue 1's first part → QR codes"]
    SAVE --> REC[("records/&lt;VIN&gt;.db<br/>visit filed with the verdict")]
```

## 7. Card baking: one sourced card per trouble code

Done once per car model on the PC (about 6 hours per model on an RTX 3070), so the deck only has to look the
card up. Two jobs: pull confirmed fixes out of forum threads, then write and check one card per code.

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

### What Python does vs. what the model does

| Python (exact, never a model) | The model (reasoning over what it's handed) |
|---|---|
| Decodes the cable's raw bytes into readings | Explains what the evidence means together |
| Works out the operating condition and judges each reading against the manual's range | Weighs your theory: what fits, what doesn't, quickest test |
| Answers diagnostic-tree steps that only ask which codes are set | Names the tests that would confirm or rule out each suspect |
| Finds the pages (keywords + embeddings) | Ranks the suspects, in its own order, from all the evidence |
| Checks every source id, page and count the model cites, and colours it by kind | Writes the repair steps from the retrieved procedure |
| Looks up specs, torques and part numbers | Cites the page for every step and number |
| Compares today's readings with earlier visits | |
