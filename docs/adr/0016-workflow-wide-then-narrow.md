# ADR-0016: 8-Screen Suspects-to-Repair-Plan Workflow & Wide-Then-Narrow Cross-Make Retrieval

- **Status:** Accepted
- **Date:** 2026-12-06
- **Related:** [ADR-0002 (GUI)](0002-gui.md), [ADR-0017 (Qwen4 Reasoning & Distillation)](0017-qwen4-reasoning-and-distillation.md), [../../app/workflow.py](../../app/workflow.py), [../../app/cross_make.py](../../app/cross_make.py)

---

## Context

Three bottlenecks surfaced as diagnostic cases grew beyond simple single-code lookups:

1. **Single-shot Verdict overload:** Generating an entire ranked diagnosis, test plan, parts list, and customer explanation in one monolithic pass overwhelmed edge `4B`/`9B` models (and burned 200+ seconds even on large MoE models). When a single field truncated or one check changed after touching the car, the entire prompt had to be rebuilt and re-evaluated from scratch.
2. **Same-make tunnel vision on generic codes:** Restricting community lookups strictly to the vehicle's own make missed cross-make shared physics on generic OBD-II codes (`P0171` intake/MAF/fuel mechanics, `P0420` upstream-O2/exhaust leaks before condemning a converter, `P0300` secondary ignition vs fuel starvation).
3. **Unstable citations, expensive KV cache misses, and manual bloat:** Long raw manual chunk headers inflated prompts past the `4096`-token RKLLM deck ceiling, inconsistent label formats caused citation drops, and inserting field test results in the *middle* of the Suspects prompt invalidated `llama.cpp` prompt KV-cache reuse.

---

## Decision

### 1. Guided 8-Screen Diagnostic Workflow (`app/ui/context.py`)

Formalize the Cyberdeck UI around 8 sequential workspace tabs defined in `SCREENS` (`app/ui/context.py`), moving the mechanic cleanly from raw intake to shop/customer handoff while preserving backward compatibility:

| # | Screen Key | Tab Label | Primary Purpose & Key Controls |
| --- | --- | --- | --- |
| 1 | `intake` | `1. INTAKE & SCAN` | Vehicle selection, VIN/make/model/year, OBD-II scan import, symptoms & freeze frame |
| 2 | `maint` | `2. MAINTENANCE` | Mileage service intervals, fluid capacities, maintenance lookups |
| 3 | `chat` | `3. BRAINSTORM / CHAT` | Interactive shop brainstorm with `_wide_start` cross-make opening, `/debate`, `/wildcard`, and 1-page Field Brief (`brief_prompt`) |
| 4 | `suspects` | `4. SUSPECTS` | Evidence-ranked hypothesis cards (`SuspectsScreen`, `SuspectCtxWorker`): `FIND SUSPECTS (all evidence, ranked)`, `RE-RANK WITH WHAT I MEASURED`, `NONE OF THESE: FIND OTHERS`, `SUBMIT CONFIRMED → REPAIR PLAN  (Ctrl+Enter)` |
| 5 | `verdict` | `5. REPAIR PLAN` | **Dual Screen 5** hosting both `RepairPlanScreen` (`BUILD REPAIR PLAN FROM CONFIRMED SUSPECTS`, per-issue FSM procedure candidates `procedure_candidates(r, text, k=3, chars=12000)`, `_owner_tools`, CHARM `labor_ops()`, plus an **`Office / Customer` tab** with `WRITE THE CUSTOMER EXPLANATION (model)` and `SAVE REPAIR PACK (HTML)` / Office job-packet export) **and** legacy `VerdictScreen` (`MODEL VERDICT (the old way)`) with `REPAIR GUIDE →` and `PARTS →` shortcuts |
| 6 | `sop` | `6. REPAIR GUIDE (SOP)` | Step-by-step FSM-grounded removal/install procedure checklist |
| 7 | `parts` | `7. PARTS` | Confirmed parts, part-number references, and fasteners |
| 8 | `tests` | `8. TESTS` | Bidirectional / active two-way scan-tool tests and verification checks |

### 2. Wide-Then-Narrow Cross-Make Retrieval (`app/cross_make.py`)

Add [`app/cross_make.py`](../../app/cross_make.py) (`generic_codes`, `family`, `meaning`, `gather`, `mechanisms`, `owner_tests`, `block`):
- Whenever generic OBD-II codes or symptom queries are present and enabled (`auto_wide`, `auto_wide_brief`, `cross_make` in `app/ui/config.py`), `CM.block()` queries **across all make DBs first**, groups confirmed fixes by shared physical mechanism, and extracts concise owner verification tests (`owner_tests()`).
- Retrieved cross-make evidence is presented *before* or *alongside* target-make FSM procedures and make-specific threads so the model reasons from universal physics ("wide") down to chassis-specific pinouts, specs, and quirks ("narrow").

### 3. Evidence-on-Merits Weighting

Rather than hard-coding "FSM always beats community" or "community always beats telemetry," Suspects and Brainstorm prompts direct the model to weigh **measured live telemetry & physical check results first**, followed by FSM fault trees/specs and corroborated cross-make/make-specific mechanism frequency — letting a real smoke test, fuel-pressure gauge, or scope trace overturn prior frequency assumptions cleanly.

### 4. Deterministic Prompt, Citation & Packet Helpers (`app/workflow.py`)

Extract prompt construction, parsing, formatting, and office/customer export out of the Qt UI into stdlib-friendly helpers in [`app/workflow.py`](../../app/workflow.py):
- **Short deterministic `[R1]`..`[Rn]` references (`stamp`, `expand`, `refs_from_prompt`, `line_source`):** Normalize heterogeneous manual and community headers (`neutral_headers`) and label every evidence excerpt `[R1]`..`[Rn]` so small models cite reliably in 4 tokens instead of duplicating long file paths.
- **KV-cache prefix reuse on re-rank:** `suspects_prompt()` places the retrieved KB/vehicle evidence prefix first and appends measurement updates at the end so the re-rank prompt satisfies `p2.startswith(p1)`, allowing `llama-server` to reuse the KV cache across `RE-RANK WITH WHAT I MEASURED` iterations (`prompt_ms` stays near ~2.4s instead of recomputing the full prefix).
- **`4K Deck` mode (`suspects_max`):** Setting `suspects_max = 0` automatically picks `5` candidates on a PC backend and `3` on a `4096`-token handheld cyberdeck so prompts and answers stay strictly inside `4096` tokens without truncation.
- **Structured card parsing & feedback (`parse_suspects`, `first_check`, `tests_of`, `coverage`, `merge_results`, `pack_html`, `log_feedback`):** Enables deterministic UI checklists, faithfulness audits, HTML shop/customer packs, and preference logging.
- **Shop handoff & CHARM normalization (`tools_from_manual`, `labor_ops`, `customer_prompt`, `office_packet`, `packet_text`, `packet_json`):** Normalizes cryptic CHARM labor operation abbreviations into clear descriptions, exports structured JSON/text job packets to `packet_dir`, and strictly forbids `$` pricing hallucinations in customer explanations.

---

## Consequences

- **Faster, more reliable iteration in the bay:** Confirming 1–2 tests re-ranks Suspects rapidly via KV prefix reuse without throwing away already-verified evidence, and Screen 5 turns confirmed suspects directly into tools, procedures, CHARM labor ops, HTML repair packs, and clean customer summaries.
- **Portable testability & fine-tuning parity:** Because `app/workflow.py` and `app/cross_make.py` contain zero Qt dependencies, `finetune/build_multimode_dataset.py` uses the **exact same** production prompt builders (`suspects_prompt`, `brief_prompt`, `customer_prompt`, `CM.block`) when generating training examples (`workflow` & `brainstorm_sim` packs) and Stage 2 OPD grading probes.
- **Complexity tradeoff:** Introducing Screens 3–5 adds workflow state (`_confirmed`, `_owner_tools`, re-rank measurements) compared to a single-click Verdict. Preserving `VerdictScreen` (`MODEL VERDICT (the old way)`) on Screen 5 avoids breaking mechanics who prefer a one-shot deep pass.
