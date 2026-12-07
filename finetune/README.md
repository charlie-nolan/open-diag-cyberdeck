# Diagnostic Fine-Tuning & Calibration Handbook (`finetune/`)

> How Open Diagnostic Cyberdeck builds verified multi-mode training sets from local Factory Service Manuals (FSMs) and community repair threads, distills balanced reasoning from `Qwen4-35B-A3B` via `llama-server`, and calibrates `Qwen3-4B-Diag-Pro` and `Qwen3.5-9B-Diag-Pro` for RKLLM NPUs.

If you want to run the training stages on cloud GPUs after building your dataset locally, continue to [../colab/README.md](../colab/README.md). For the high-level architecture of the 4-stage pipeline, see [../docs/FINETUNING_PIPELINE.md](../docs/FINETUNING_PIPELINE.md) and [ADR-0017](../docs/adr/0017-qwen4-reasoning-and-distillation.md).

---

## 1. Why Fine-Tune When You Already Have RAG?

Open Diagnostic Cyberdeck works **out of the box** without any fine-tuning by pairing FTS5/vector RAG over per-make SQLite knowledge bases (`kb/<make>.db`) with deterministic citation and faithfulness checkers ([../app/faithfulness.py](../app/faithfulness.py)).

So why train a model at all? Because small edge-quantized models (`4B` and `9B` parameters running inside a strict `4096`-token RKLLM context window on an RK3588 or RK3576 deck) fail in repeatable structural ways even when given the exact right manual pages:

1. **Format drift under tight token budgets:** Dropping required `SUSPECT` / `CHECK` / `REPAIR` card fields, overflowing the `4K Deck` budget, or inventing verbose preambles before getting to the first check.
2. **Citation laziness or numeric hallucination:** Substituting memorized torque values, pin numbers, resistance specs, or clearances instead of quoting `[R1]`..`[Rn]` excerpts — or fabricating a spec when the excerpt does not have it.
3. **Rubber-stamping hunches:** Agreeing with a mechanic's questionable parts-swap guess instead of checking live telemetry, shared physics, and cheaper non-destructive verification tests first.
4. **Tunnel vision on generic codes:** Failing to weigh cross-make failure patterns on shared OBD-II DTCs (e.g., `P0171` intake/MAF/fuel-delivery mechanics or `P0420` upstream-before-cat checks) before narrowing to the target chassis.

Fine-tuning here is **not** meant to cram factory service manuals into LoRA weights — **facts still come from RAG at runtime**. Instead, multi-stage fine-tuning teaches **diagnostic discipline, format obedience, citation faithfulness, refusal/missing-spec honesty, and wide-then-narrow reasoning**.

---

## 2. Pipeline Overview

```mermaid
flowchart TD
    KB["Local Knowledge Bases (kb/*.db, Transcripts, SE Threads)"] --> CPT["build_clean_cpt_corpus.py<br/>(Stage 0 Clean CPT Corpus, CPU-only)"]
    KB --> V1["build_diag_dataset.py<br/>(v1 Multi-Make SFT + Corrupted DPO)"]
    V1 --> V2["build_multimode_dataset.py<br/>(9 Multi-Mode SFT Packs + v1 Reformat)"]
    KB --> V2
    TEACH["Qwen4-35B-A3B Teacher<br/>(llama-server :8080/v1 or Ollama)"] --> V1
    TEACH --> V2
    V2 --> GATE{"Deterministic Verifiers<br/>faithfulness / wildcard_check / workflow"}
    GATE --> SFT["Train / Eval JSONL +<br/>calibration_prompts_v2.json (512 cases)"]
    CPT --> COLAB["Multi-Stage Training<br/>(Colab Notebook or train_sft_dpo.py)"]
    SFT --> COLAB
    COLAB --> RKLLM["RKLLM v1.3.1 Export<br/>(eval_and_export.py or Colab Exporter)"]
```

---

## 3. Script Inventory (`finetune/`)

Every script in this directory has a distinct role:

| Script | Purpose | Runs On | Key CLI Flags & Outputs |
| --- | --- | --- | --- |
| [`build_clean_cpt_corpus.py`](build_clean_cpt_corpus.py) | Builds Stage 0 Continued-Pretraining automotive domain text (`~15–30M` tokens) stripped of boilerplate and holdout cars | CPU | `--holdout`; uses `is_holdout()`, `strip_html()`, `parse_json3()` |
| [`build_diag_dataset.py`](build_diag_dataset.py) | Generates v1 multi-make SFT + corrupted DPO pairs (`sft_train.jsonl`, `sft_eval.jsonl`, `dpo_*.jsonl`) | PC + Teacher | `--out-dir`, `--teacher`, `--teacher-api`, `--teacher-url`, `--teacher-think-budget`, `--target-deep 750`, `--target-fast 450`, `--holdout`, `--seed` |
| [`build_multimode_dataset.py`](build_multimode_dataset.py) | Builds all **9** v2 mode packs + reformatted v1 rows + 512-case stratified RKLLM calibration set | PC + Teacher | `--teacher`, `--heavy-teacher`, `--teacher-api`, `--teacher-url`, `--teacher-think-budget`, `--data-dir`, `--per-make 7`, `--holdout`, `--seed`, `--smoke` |
| [`collect_onpolicy_dpo.py`](collect_onpolicy_dpo.py) | Runs a stock base model (`4B` or `1.7B`) over prompts to collect real on-policy DPO failure examples (`chosen` vs actual model errors) | Local GPU | Loads base model via `_load_model()` and writes on-policy DPO pairs |
| [`train_sft_dpo.py`](train_sft_dpo.py) | Local two-stage SFT + DPO LoRA training + CPU adapter merge (`merge_adapter_cpu`) | Local GPU | `--sft`, `--dpo`, LoRA target discovery (`lora_targets`) |
| [`eval_and_export.py`](eval_and_export.py) | Runs blind A/B evaluation (`blind_judge_ab`) and exports W8A8 `.rkllm` bundles via `rkllm-toolkit` v1.3.1 (`export_rkllm`) | Linux x86_64 GPU/CPU | `run_eval_model()`, `blind_judge_ab()`, `export_rkllm()` |

### How `build_diag_dataset.py` Structures v1 & Teacher Transport

`build_diag_dataset.py` also acts as the shared teacher-client module imported by `build_multimode_dataset.py`:
- **`configure_teacher(api, url, think_budget)` & `ollama_chat(...)`:** Routes teacher generations either to a native Ollama server (`--teacher-api ollama`) or an OpenAI-compatible `llama.cpp` `llama-server` endpoint (`--teacher-api openai --teacher-url http://127.0.0.1:8080/v1`), resolving model IDs via `_resolve_openai_model()` and stripping internal reasoning blocks with `_strip_think()`.
- **Two-pass Verdict prompts (`make_verdict_pass1_prompt`, `make_verdict_pass2_prompt`) & Chat (`make_chat_prompt`):** Formats FSM + community blocks (`build_context`, `format_comm_block`) and verifies every answer with `validate_verdict()` and `validate_chat()`.
- **Corrupted DPO negatives (`make_corrupted_rejected`):** Synthesizes structured failure modes (bad citations, hallucinated specs, broken headings) alongside on-policy DPO rollouts.

---

## 4. The 9 Multi-Mode SFT Packs (`build_multimode_dataset.py`)

Real shop usage hits **every** workflow screen — not just Verdict cards. `build_multimode_dataset.py` builds 9 specialized packs covering 26 explicit `source` buckets plus the reformatted v1 deep and fast Verdict buckets (`28` total calibration buckets):

| # | Builder & Defaults | Source Keys Emitted | Wide Injection | Why This Pack Exists |
| --- | --- | --- | --- | --- |
| 1 | `build_youtube_pack(teacher, rng, limit=0)` | `youtube_deep`, `youtube_fast` | Target + transcript | Turns vetted diagnostic video transcripts into structured FSM-grounded workflows and fast Q&A |
| 2 | `build_nocode_pack(teacher, rng, per_make=7, max_total=0)` | `nocode_deep`, `nocode_fast` | **`~70%` wide** (`max_cands` 15 full / 4 smoke) | Many real problems show up with symptoms only (`0` OBD-II codes); forces mechanism reasoning without DTC crutches |
| 3 | `build_stackexchange_pack(teacher, rng, target_d=120, target_f=150)` | `se_deep`, `se_fast` | Case + FSM | Clean peer-reviewed Q&A from Mechanics StackExchange for crisp, practical shop troubleshooting |
| 4 | `build_debate_wildcard_handoff_pack(teacher, rng, v1_deep, target_debate=120, target_wild=120, target_steps=100, target_handoff=50)` | `debate`, `wildcard`, `verdict_steps_cand`, `verdict_steps_check`, `verdict_steps_write`, `verdict_handoff` | **`~70%` wide** | Trains adversarial stress-testing (`/debate`), creative yet grounded alternatives (`/wildcard`), 3-step decomposition, and Verdict-to-SOP handoffs |
| 5 | `build_sop_pack(teacher, rng, target_sop=90)` | `sop` | FSM excerpt | Produces step-by-step repair guides anchored strictly to manual torque, clearance, and sequence rules |
| 6 | `build_field_curveballs_pack(teacher, rng, v1_fast, target_q=50, target_pivots=35)` | `field_quick_q`, `field_curveball_pivot` | Case + measurement pivot | Teaches the model to abandon an initial hypothesis gracefully when a mechanic measures something contradictory |
| 7 | `build_testdrive_telemetry_pack(teacher, rng, target_deep=60, target_fast=48, target_debate=24, max_combos=0)` | `testdrive_verdict`, `testdrive_fast`, `testdrive_debate` | **`~70%` wide** | Teaches live OBD-II PID correlation across **10 synthetic telemetry fault signatures** (`TESTDRIVE_PATTERNS`) |
| 8 | `build_workflow_pack(teacher, rng, target_sus=140, target_rerank=70, target_brief=90, target_cust=70, holdout_terms=None, max_cases=0)` | `suspects_deck_4k`, `suspects_rerank`, `field_brief`, `customer_summary` | Per-case KB + wide | Trains Screens 3–5 directly via `app/workflow.py` (`brief_prompt`, `suspects_prompt`, `customer_prompt`, `parse_suspects`) |
| 9 | `build_brainstorm_sim_pack(teacher, rng, target_single=110, target_multiturn=65, target_debate_q=30, target_wild_q=25, holdout_terms=None, max_cases=0)` | `brainstorm_sim_fast`, `brainstorm_multiturn_fast`, `brainstorm_debate_wide`, `brainstorm_wildcard_wide` | **`~80%` wide** | Simulates real shop chatter across **5 `BRAINSTORM_ANGLES`** (`single` + 2-turn `CONVERSATION SO FAR:` follow-ups) |

### Telemetry Fault Signatures in `TESTDRIVE_PATTERNS` (10 Patterns)

`build_testdrive_telemetry_pack()` synthesizes realistic multi-frame idle/load/highway logs across 10 classic physical faults so the model learns to read STFT/LTFT, MAF, MAP, ECT, O2, and charging voltage rather than guessing from codes alone:
- `vacuum_leak` (high idle trims recovering under cruise load)
- `weak_fuel_pump` (starvation under sustained load / RPM)
- `skewed_maf` (airflow sensor drift distorting load & fuel trims)
- `leaking_injector_rich` (negative fuel trims & hot restart / rich signature)
- `stuck_open_thermostat` (slow warm-up / low ECT under airflow)
- `radiator_fan_failure` (idle overheat recovering at road speed)
- `overheat_under_load` (coolant temperature climbing under sustained throttle)
- `alternator_drop_hot` (voltage sag when heat-soaked under electrical load)
- `dead_upstream_o2` (flat/unresponsive upstream sensor biasing loop control)
- `plugged_catalyst` (breathing constriction / MAP & load anomalies under throttle)

### Simulated-Mechanic `BRAINSTORM_ANGLES` (5 Angles)

To stop the `4B`/`9B` student from sounding robotic in Screen 3 (`3. BRAINSTORM / CHAT`), `build_brainstorm_sim_pack()` uses the teacher in a separate simulation call (`_sim_mechanic_question`, `_sim_followup_question`, `_sim_mode_question`) to write realistic shop questions along 5 angles before answering them with full KB citations:
1. `hunch_pushback` — Mechanic pushes a plausible part-swap hunch; model explains what cheap test proves or disproves it first.
2. `tool_limited` — Mechanic only has a basic multimeter and code reader (no scope, smoke machine, or bidirectional scan tool).
3. `missing_spec` — Mechanic asks for a torque, pinout, wire color, or ohm spec **not present** in the retrieved FSM excerpt; model refuses to invent it.
4. `history_curveball` — Mechanic adds recent aftermarket parts, rain/warm-only symptoms, or prior repair history.
5. `wide_vs_car` — Mechanic challenges a cross-make pattern against the specific car's layout/differences.

---

## 5. Wide-Then-Narrow Injection & Zero-Leakage Teacher Discipline

Three guardrails ensure the fine-tuned model stays honest:

1. **Same-thread exclusion in wide retrieval (`_wide_for_case()`):** When pulling cross-make evidence via `app/cross_make.py` (`CM.block(..., exclude_threads=excl, tests=True, compact=True)`), the source community thread itself is explicitly excluded (`exclude_threads`) so the dataset never leaks the ground-truth post into its own prompt.
2. **Hinted teacher vs clean student prompts (`_teacher_sys_with_ref()`, `_chat_teacher_sys()`):** During dataset synthesis, the teacher can be shown the verified outcome hint so it avoids hallucinating plausible-sounding wrong physics. **That hint is stripped when saving the training example**: every student SFT row uses the clean runtime system prompt from `app/ui/prompts.py` (`DEEP_SYSTEM` / `FAST_SYSTEM`).
3. **Strict blind holdouts (`--holdout`, `is_holdout()`):** Passing `--holdout "2005 honda civic"` (or any space-separated terms) excludes matching records from **Stage 0 CPT, v1/v2 SFT, and calibration** so downstream A/B evaluation tests genuine generalization rather than memorization.
4. **Noisy thread filtering (`_is_clean_diagnostic_thread()`):** Drops dyno/brag/build/part-out/meme threads and ultra-short fixes (`< 15` chars) before prompting the teacher.

---

## 6. Deterministic Verifier Gates

Every generated teacher completion is treated as untrusted until it passes deterministic Python checks before entering `sft_v2_train.jsonl` / `sft_v2_eval.jsonl`:

- **Citation & numeric grounding:** [../app/faithfulness.py](../app/faithfulness.py) (`check`) verifies cited `[R#]` / `[FSM p.#]` numbers and units against retrieved excerpts.
- **Wildcard grounding:** [../app/wildcard_check.py](../app/wildcard_check.py) (`check`) ensures non-obvious ideas stay physically coherent and free of invented specs.
- **Response structure & workflow parsing:** `app/answer_check.py` plus [../app/workflow.py](../app/workflow.py) (`parse_suspects`, `first_check`, `tests_of`, `refs_from_prompt`), alongside per-mode validators inside `build_multimode_dataset.py`:
  - `validate_chat_v2()`
  - `validate_debate()`
  - `validate_wildcard()`
  - `validate_sop()`
  - `validate_suspects()`
  - `validate_brief()`
  - `validate_customer()` (rejects leaked `$` pricing, enforces concise customer-friendly framing)

---

## 7. Qwen4 Teacher Config & Balanced Thinking Budgets

When using `Qwen4-35B-A3B` via `llama-server` (`--teacher-api openai --teacher-url http://127.0.0.1:8080/v1`), unbounded thinking dramatically slows generation and wastes tokens. `build_diag_dataset.py` and `build_multimode_dataset.py` therefore implement explicit per-call `reasoning_budget_tokens`:

- **Deep / Workflow / Suspects / Debate / Wildcard calls:** use `--teacher-think-budget` directly (recommended `--teacher-think-budget 768` for dataset generation — crisp reasoning without runaway latency).
- **Fast / Brief / Customer / Brainstorm / Curveball calls:** use `_fast_tb()`, which caps thinking at `min(512, TEACHER_THINK_BUDGET)` (or `0` if `--teacher-think-budget <= 0`).
- **Simulated mechanic questions (`_run_sim_q()`):** try `think_budget=0` (`reasoning_budget_tokens: 0`) first so the synthetic user prompt writes directly without thinking overhead; if the reply comes back empty or too short, `_run_sim_q()` automatically retries with `think_budget=128`.
- **Clean student outputs (`_strip_think()`):** Any `<think>...</think>` trace emitted by the teacher is stripped **before** validation and serialization so small `4B`/`9B` edge models learn compact, immediate answers tailored to a `4096`-token context.

For the live server tuning behind `Qwen4-35B-A3B` (`MTP k=1`, `-fitt 640`, `q8_0` KV cache, `1536` runtime Suspects budget), see [../docs/BENCHMARK_QWEN4.md](../docs/BENCHMARK_QWEN4.md) and [../docs/adr/0017-qwen4-reasoning-and-distillation.md](../docs/adr/0017-qwen4-reasoning-and-distillation.md).

---

## 8. 512-Case Stratified RKLLM Calibration Pack (`calibration_prompts_v2.json`)

Quantizing activations to `w8a8_g128` (`RK3588`) or `w4a16_g128` (`RK3576`) without representative prompts causes attention/FFN activation clipping on unfamiliar prompt shapes (for example, long `[R1]` Suspects blocks or 2-turn `CONVERSATION SO FAR:` transcripts).

At the end of `build_multimode_dataset.py`, `main()` collects examples across **all** mode buckets (`deep_v2 + fast_v2`, spanning the 26 explicit v2 `source` keys plus reformatted v1 deep/fast buckets), truncates oversized users cleanly via `_compact_user(..., 2200)`, renders exact ChatML (`<|im_start|>system...<|im_end|>...<|im_start|>assistant`), and **round-robin samples** `512` balanced prompts (`64` when `--smoke` is set) into `calibration_prompts_v2.json`.

---

## 9. Copy-Paste CLI Workflows

Run commands from the repository root (`PYTHONPATH=app:.` where scripts import `app` modules, or check `--help` on each script):

```bash
# 1. Stage 0 Clean Automotive CPT Corpus (CPU-only, excludes blind holdout vehicles)
python3 finetune/build_clean_cpt_corpus.py \
  --holdout "2005 honda civic"

# 2. v1 Dataset Build via Qwen4 llama-server (balanced 768 think budget)
python3 finetune/build_diag_dataset.py \
  --teacher Qwen4-35B-Q4 \
  --teacher-api openai \
  --teacher-url http://127.0.0.1:8080/v1 \
  --teacher-think-budget 768 \
  --holdout "2005 honda civic" \
  --out-dir finetune/data

# 3. Quick 2-row verification smoke test across all 9 v2 packs (~64 calibration prompts)
python3 finetune/build_multimode_dataset.py \
  --teacher Qwen4-35B-Q4 \
  --teacher-api openai \
  --teacher-url http://127.0.0.1:8080/v1 \
  --teacher-think-budget 768 \
  --data-dir finetune/data \
  --smoke

# 4. Full v2 All-Modes Build (9 packs + v1 reformat + 512-case calibration_prompts_v2.json)
python3 finetune/build_multimode_dataset.py \
  --teacher Qwen4-35B-Q4 \
  --teacher-api openai \
  --teacher-url http://127.0.0.1:8080/v1 \
  --teacher-think-budget 768 \
  --data-dir finetune/data \
  --holdout "2005 honda civic"
```

### Next Steps

- **Train in the cloud (recommended for L4 / A100 / H100):** Upload your generated `finetune/data/` artifacts to Google Drive and follow [../colab/README.md](../colab/README.md).
- **Or train/eval on a local Linux workstation:** Review `finetune/collect_onpolicy_dpo.py`, `finetune/train_sft_dpo.py`, and `finetune/eval_and_export.py` (`--help`) for local LoRA training, blind A/B grading, and `rkllm-toolkit==1.3.1` export.
