# Prompts, fine-tuning and RKLLM export

Status: the v3 fine-tunes are the deck models: Qwen3-1.7B (blend w 0.5) by default and Qwen3-4B (blend w 0.3)
behind THINK HARDER, picked on 140 held-out repairs ([BLEND_SWEEP_V3.md](BLEND_SWEEP_V3.md)). Scores so far are from
the PC at Q8; NPU runs on the deck are still to do.

Why fine-tune at all: the stock 4B models did run on the Orange Pi's NPU off battery, but their answers were rigid.
They followed the prompt's rules so literally that they stopped reasoning past the manual page in front of them. The goal
is a deck model that reasons more freely across the evidence (the manual, the baked cards, owner fixes from many
makes) while still citing a source for every spec, step and part number.

This page covers two linked pieces of work (with CLI commands, mode targets and offline emulator tests documented in [finetune/README.md](../finetune/README.md)):

1. All runtime prompts moved into one file, `app/ui/prompts.py`, before any training, so the app and the training
   data use the same text.
2. A training pipeline in `finetune/` and `colab/`: continued pretraining, then supervised fine-tuning (SFT) over
   every app mode, then preference training (DPO) on the model's own mistakes, then export to RKLLM for the deck.

## 1. Why the prompts were redone first

The prompts had grown one screen at a time. A model fine-tuned on them would have learned their problems too, so
all 11 places the app calls a model were checked first. Four problems came up:

- Length. Small models either rambled (slow on the NPU, and more room to invent things) or, when held to 2-5
  sentences, were too shallow next to the PC models. Brainstorm now asks for 3-6 sentences: why, the cheapest test
  that settles it, and what each result means. Final Diagnosis gets about 130 words per issue.
- Repeated rules. The same grounding rules were sent three times per chat turn, about 250-350 tokens out of a 4,096
  token NPU context. They are now sent once, and that room goes to manual text and live data.
- Prompts that contradicted each other. `/debate` ran under the chat system prompt ("no headings, no lists") while
  its own prompt asked for IDEA / FOR / AGAINST / COST / WHAT SETTLES IT. `/q` was told about "the vehicle named in
  the CASE" when there was no case. `/debate` now runs on the deep model with the deep system prompt, and `/q` has
  its own prompt.
- Missing handoffs. Saved debate and wildcard notes were added to the case without telling Final Diagnosis how to
  weigh them, and Final Diagnosis assumed there was always a trouble code. Both are handled now.

Both the app screens and `finetune/` import prompts from `app/ui/prompts.py`, `app/workflow.py` and `app/common_issues.py`, so training and use see the same text.

| Mode | Prompt builder | Model role | Notes |
|---|---|---|---|
| Intake summary | `intake_summary_prompt` | fast, temperature 0.1 | Three-line summary of a dictated note |
| Quick question `/q` | `quick_question_prompt` | fast | No case attached |
| Common issues `/common` | `common_issues.PROMPT` | fast | Summarizes deterministic NHTSA complaints, recalls, TSBs and forum-fix counts in brackets |
| Brainstorm / chat | `chat_prompt` | fast | Rules sent once per turn; wide-then-narrow when `[ACROSS ALL CARS]` is present |
| Field brief | `workflow.brief_prompt` | fast | 4-7 sentence cross-make pattern + local case sanity check |
| `/debate` | `debate_prompt` | deep | Weighs 2-3 causes and names the test that separates them, without picking a winner |
| `/wildcard` | `wildcard_prompt` | deep, temperature 0.7 | Five unlikely but physically possible causes, each cited or marked "not in manual", checked by `app/wildcard_check.py` |
| `4. SUSPECTS` & Re-rank | `workflow.suspects_prompt` | deep | Primary workflow: ranked causes with `FIRST CHECK`, `EXPLAINS`, `[M1]`/`[O1]`/`[W1]`/`[C1]` short-ID tags, `DATA CHECK` handling, plus ruled-out / `NONE OF THESE` / confirmed re-ranking |
| Customer summary | `workflow.customer_prompt` | fast | Plain-language summary of confirmed shop findings without prices, IDs or specs |
| Final Diagnosis (legacy) | `verdict_pass1_prompt`, `verdict_pass2_prompt` | deep, temperature 0 | Works with no codes; one pass for fine-tuned models, the step-by-step `app/verdict_steps.py` for stock models |
| Repair procedure | `sop_prompt` | deep | Specs come only from the database; "see FSM" when there's none |

## 2. Which RKLLM formats fit which board

From the `rkllm-toolkit` 1.3.1 documentation: the RK3588 (Orange Pi 5) takes 8-bit weights (`w8a8`, and the
group-wise `w8a8_g128`, `w8a8_g256`, `w8a8_g512`). The 4-bit `w4a16_g128` format is for the RK3576, RK3562 and
RV1126B only.

- On the Orange Pi 5 (RK3588, 16 GB) a 4B model in `w8a8` or `w8a8_g128` is about 4.6-4.8 GB. A 9B model is about
  9.6 GB, so it can only be loaded by swapping it with the fast model.
- The RK3576 export option exists in the scripts for other boards. I don't own an RK3576, so nothing here has been
  run on one.

## 3. The training stages

```mermaid
flowchart LR
    S0["Stage 0: continued pretraining\nfinetune/build_clean_cpt_corpus.py"]
    S1["Stage 1: SFT over every mode\nfinetune/build_multimode_dataset.py"]
    S2["Stage 2: DPO on the model's own mistakes\ncolab/cyberdeck_colab_multistage_finetune.ipynb"]
    S3["Stage 3: checkpoint blend + RKLLM export\ntools/export_qwen3_rkllm.py"]
    S0 --> S1 --> S2 --> S3
```

The training data comes from the 27 makes that have community data extracted so far (the `ALL_MAKES` list in
`finetune/build_diag_dataset.py`), not from all 46 make databases. In addition to optional single-vehicle `--holdout`
filtering, pass `--holdout-threads holdout_threads.json` across both `build_clean_cpt_corpus.py` and
`build_multimode_dataset.py` so every `(make, thread_id)` benchmark case is excluded from Stage 0 CPT, Stage 1 SFT,
Stage 2 DPO, `[ACROSS ALL CARS]` cross-make snippets, and RKLLM calibration — without that thread-ID blocklist, eval
threads drawn from the same community tables leak verbatim through Stage 0 CPT.

### Stage 0: continued pretraining

`finetune/build_clean_cpt_corpus.py` builds a corpus of roughly 15-30 million tokens (the script's own estimate) from
sources that have already been checked:

- community threads where the owner confirmed the fix (symptoms, tests, what was ruled out, the fix)
- baked DTC cards (`colab/export_card_packets.py`, `colab/cyberdeck_colab_bake_cards.ipynb`, `colab/import_baked_cards.py`)
- the "description and operation", theory and symptom sections of the manuals
- NHTSA TSBs, recalls and investigations
- accepted Mechanics StackExchange answers with a score of 3 or more
- YouTube diagnostic walkthrough transcripts that were reviewed and accepted (`kb/ingest_youtube.py`)

Raw, unconfirmed forum replies are left out on purpose, because a small model trained on them picks up the habit of
guessing parts. The learning rate is low (2e-5) and SFT examples are mixed back in, one for every 15 pretraining documents (at
least 400), about 6% of the documents in the mix. That way the model learns how faults behave across makes without
losing its ability to follow instructions. (Earlier versions of this page said 10%; the notebook has always used
one in 15.)

### Stage 1: SFT over every mode

`finetune/build_multimode_dataset.py` writes training examples for `4. SUSPECTS` (initial pass, re-rank, `NONE OF THESE`, confirmed multi-fault, `DATA CHECK` flagged-sensor cases, and test-drive Suspects), Brainstorm (including simulated mechanic turns, multi-turn test follow-ups, `Field brief`, `Customer summary`, `intake_summary`, and `/common`), `/debate`, `/wildcard`, SOP repair procedures, test-drive logs, YouTube transcripts, 27-make no-code cases, StackExchange diagnostics, and downsampled legacy `ISSUE 1` verdicts (all ruled-out traps, `NEEDS MORE DATA`, Pass-2 opinion checks, plus pre-2012 Pass-1 rows). New packs skew toward 1996-2012 vehicles to match CHARM/OBD-II/K-line coverage and weight `SUSPECTS` to roughly a third of Deep SFT instead of letting legacy `ISSUE 1` verdicts dominate.

To eliminate train-vs-runtime drift, the builder calls the app's deterministic Python context engines directly:

- `app/procedures.py` (`procedures.fetch()` + `procedures.render()`): follows `"refer to DTC X"`, answers scan code checks in Python, preserves the active landing step inside the 4K budget, and adds `[CODES TOGETHER]`.
- `app/telemetry_ref.py`: injects per-car manual `OUT OF ZONE HIGH/LOW ... manual points to:` lines alongside `live_data.drive_summary()` time series.
- `app/obd_all.py`, `app/car_records.py`, and `app/sanity_check.py`: injects decoded CAN `Mode 06` failures, longitudinal per-VIN earlier-visit comparisons, `DATA CHECK` sensor-physics flags, and mechanic chat notes.

All modes are trained together in one shuffled pass, because training one mode after another made the model forget the earlier formats. In v2, the stronger **`Qwen4-35B-A3B` (`--thinking`, via OpenAI-compatible `llama-server`)** is the default `--teacher` (replacing v1 `qwen3.6:35b-a3b-q4_K_M`, which can still be selected explicitly with `--teacher` / `--teacher-api ollama`). Every example has to pass `app/faithfulness.py`, `app/answer_check.py`, `app/wildcard_check.py`, or `app/workflow.py` (`EXPLAINS:` active-DTC coverage, ruled-out non-repeat, and short-ID tag resolution) before it goes in. For `suspects_deck_4k`, `op_confirmed = 1` threads are prioritized (`--extra-confirmed-suspects` can append additional verified rows), and blind teacher generations whose top 3 miss a specific confirmed outcome (`gt_fix_hit`) are dropped rather than regenerated with hidden fix hints so the student never learns to rationalize conclusions unsupported by prompt evidence.

### Stage 2: DPO on the model's own mistakes

After Stage 1, the new model answers a **stratified 190-probe set** (`50` `suspects_deck_4k` prioritizing `op_confirmed = 1` answer-keyed rows, `25` `suspects_rerank`, `15` `testdrive_suspects`, plus Brainstorm, Debate, Wildcard, and short UI helpers). Answers that fail `faithfulness.check()`, `wildcard_check.check()`, `EXPLAINS:` active-DTC coverage, `ALREADY TESTED` ruled-out compliance, or `missed_gt_fix` (failing to put the confirmed outcome in the top 3 when the chosen answer did) become the "rejected" side of a pair, and the teacher's checked answer for the same prompt is the "chosen" side (`colab/cyberdeck_colab_multistage_finetune.ipynb`, DPO beta 0.1). The first version collected its pairs from the stock model instead (`finetune/collect_onpolicy_dpo.py`), which go stale once Stage 1 has changed the model's habits.

Two bugs in the Stage 2 cell were fixed on 2026-12-07, so the Stage 2 checkpoints trained before that date
include both:

- The old first-version pairs (`data/dpo_deep.jsonl`, `data/dpo_fast.jsonl`) were still being mixed in with the
  fresh ones. They are now off unless `MIX_V1_DPO_PAIRS = True`.
- Prompts were cut to 3,200 tokens from the end before the model answered, so on a long prompt the model never saw
  the end of the question or the start of its own turn, and its "rejected" answer was written to a different prompt
  than the one stored in the pair. Prompts are no longer cut: one too long to leave room for an answer within
  `MAX_LEN` is skipped and counted. The live pairs are cached under a new file name so old ones are not reused.

### Stage 3: blend and export

The Stage 1 and Stage 2 checkpoints are saved, along with a 70/30 blend of the two. `tools/export_qwen3_rkllm.py`
converts the chosen one to `.rkllm`, calibrated with 512 prompts from the app's own modes (built by
`finetune/build_multimode_dataset.py`), rendered through the model's own chat template (`--calib-json`).

## 4. A caution about the results, evaluation plan & weights provenance

- **Rule checks vs. diagnosis accuracy:** The gates above (`faithfulness`, `answer_check`, `wildcard_check`) are used to filter training data, pick format-based DPO pairs, and score v1. A model trained to pass a check passes it more often, whether or not it diagnoses better, which is why v2 adds `gt_fix_hit` gating in SFT and `missed_gt_fix` rejection in Stage 2a DPO.
- **Zero-leakage holdout & v2 4-way `.rkllm` benchmark:** Before benchmarking v2, every evaluation `(make, thread_id)` must be scrubbed from CPT, SFT, DPO, and calibration via `--holdout-threads`. The planned v2 experiment tests the exact **4-way matrix** (`stock 4B` with/without RAG and `v2 4B` with/without RAG, plus `v2 9B`) on `100+` held-out confirmed repairs, scored by deterministic part-name fix-rank (`gt_fix_hit` + human spot-check), **measured on the converted `W8A8_G128` `.rkllm` on the Orange Pi 5** rather than only PC BF16 weights. Offline simulators (`sim/fleet_sim.py`, `sim/cases_set*.json`) are protocol/regression harnesses, not substitutes for real-repair benchmarks.
- **Private vs. public weights provenance:** Stage 0 CPT includes OEM manual "Description & Operation" theory prose (`charm_theory`) intended solely for private on-device weights. Any publicly distributed weights must exclude manual-derived text and any data pulled prior to `robots.txt` enforcement.

## 5. Results and export

- Results: [BENCHMARK_RESULTS.md](BENCHMARK_RESULTS.md).
- Converting checkpoints to `.rkllm` in Colab: [colab/cyberdeck_colab_export_rkllm.ipynb](../colab/cyberdeck_colab_export_rkllm.ipynb).

## 6. Offline ECU emulators, simulators, tests and real-world feedback

- **Full simulator & evaluation suite ([`sim/README.md`](../sim/README.md)):**
  - **Pre-dataset 52-make fleet validation:** [`sim/fleet_sim.py`](../sim/fleet_sim.py) (`kb/tests/test_sim_fleet.py`) validates offline VIN decoding, `Retriever`, SAE J2012 structure, J1979/OBDb PID decoding, `telemetry_ref` zones, `sanity_check`, and FreeSSM tables across makes.
  - **Post-training Qt & tool-loop evaluation:** [`sim/run_sim.py`](../sim/run_sim.py) runs headless offscreen Intake → Diagnosis benchmarks with [`sim/blind_grade.py`](../sim/blind_grade.py); [`sim/diagent_model_ab.py`](../sim/diagent_model_ab.py) A/B-tests local models in [`sim/diagent/`](../sim/diagent/README.md); [`sim/scenario.py`](../sim/scenario.py) loads 16 confirmed multi-make cases for UI walkthroughs.
  - **Offline ECU / adapter emulators:** [`kb/tests/test_obd_all.py`](../kb/tests/test_obd_all.py) (`pty`-backed ELM327 + CAN/VPW/ISO-9141 + Mode 06 + multi-ECU), [`kb/tests/test_obdb.py`](../kb/tests/test_obdb.py) (PTY CAN OBDb Service `21`/`22`), [`makes/tests/fake_vpw.py`](../makes/tests/fake_vpw.py) (simulated OBDLink EX / `STN2230` on J1850 VPW with GM Mode `22`), and [`kb/tests/test_ssm_live.py`](../kb/tests/test_ssm_live.py) (synthetic Subaru SSM2 `0xBF` capability-bit frames).
- **Shop feedback loop (`logs/diag_feedback.jsonl`):** Every confirm/rule-out/re-rank round in Screen 4 (`app/ui/screens/suspects.py`) logs the prompt, raw model output, ticks and `final_confirmed` fault via `workflow.log_feedback()` for future DPO/SFT refinement. Full training and verification commands live in [finetune/README.md](../finetune/README.md).
