# Diagnostic Model Fine-Tuning (`finetune/`)

Everything here builds domain datasets, runs multi-stage LoRA/QLoRA fine-tuning (CPT → All-Modes SFT → Stratified On-Policy DPO → Checkpoint Blend), and exports `.rkllm` weights for the Orange Pi 5 (RK3588 NPU). The architecture goal is documented in [docs/FINETUNING_PIPELINE.md](../docs/FINETUNING_PIPELINE.md).

> **Keep evaluation data strictly unseen:** Pass the same `--holdout-threads holdout_threads.json` (and optional `--holdout "make model year"`) flag to `build_clean_cpt_corpus.py`, `build_diag_dataset.py`, and `build_multimode_dataset.py` so every `(make, thread_id)` benchmark thread stays out of Stage 0 CPT, Stage 1 SFT, Stage 2 DPO, `[ACROSS ALL CARS]` hints, and RKLLM calibration.

---

## 1. Quick map & CLI commands

| Script / Notebook | Role | Typical command |
|---|---|---|
| `finetune/build_clean_cpt_corpus.py` | **Stage 0:** clean automotive CPT corpus (~15–30M tokens from confirmed threads, baked DTC cards, FSM operation prose, NHTSA TSBs/recalls, StackExchange ≥3, accepted YouTube walkthroughs) | `venv/bin/python finetune/build_clean_cpt_corpus.py --holdout-threads finetune/data/holdout_threads.json` |
| `finetune/build_diag_dataset.py` | **Base SFT + Contrastive DPO:** multi-make Pass-1/Pass-2/`NEEDS MORE DATA`/Brainstorm dataset (`sft_deep.jsonl`, `sft_fast.jsonl`, `val_multimake.jsonl`, `dpo_*.jsonl`) | `venv/bin/python finetune/build_diag_dataset.py --teacher-api openai --teacher-url http://127.0.0.1:8080/v1 --teacher qwen4-35b-q4 --holdout "2005 honda civic"` |
| `finetune/build_multimode_dataset.py` | **All-Modes v2 SFT + RKLLM Calibration:** imports live app prompts/engines directly using `Qwen4-35B-A3B` (`--thinking`) to generate `sft_deep_v2.jsonl`, `sft_fast_v2.jsonl`, and 512-case `calibration_prompts_v2.json` (`--smoke` for 2-row verification; `--extra-confirmed-suspects N` to top up outcome-verified Suspects rows) | `venv/bin/python finetune/build_multimode_dataset.py --teacher-api openai --teacher-url http://127.0.0.1:8080/v1 --teacher qwen4-35b-q4 --teacher-think-budget 768 --holdout-threads finetune/data/holdout_threads.json` |
| `colab/cyberdeck_colab_multistage_finetune.ipynb` | **Colab A100/L4/H100 full pipeline:** Stage 0 CPT → Stage 1 SFT → Stage 2a Stratified Live On-Policy DPO → Stage 2b DPO → Stage 3 70/30 FP32 Soup Blend | Upload `sft_*_v2.jsonl`, `cpt_clean_automotive.jsonl.gz`, and `app/{faithfulness,wildcard_check,ui/prompts,workflow}.py` to `Cyberdeck_FineTune/data_v2/`, open in Colab, select GPU, **Run all** |
| `finetune/train_sft_dpo.py` | Standalone local QLoRA SFT + DPO trainer | `python finetune/train_sft_dpo.py --base Qwen/Qwen3-4B-Instruct-2507 --name Qwen3-4B-Diag --primary-sft finetune/data/sft_deep_v2.jsonl --dpo-jsonl finetune/data/dpo_deep.jsonl` |
| `finetune/collect_onpolicy_dpo.py` | Standalone stock-model on-policy DPO collector (`verdict` / `chat`) | `python finetune/collect_onpolicy_dpo.py --base <hf_dir> --sft-jsonl finetune/data/sft_deep.jsonl --dpo-out finetune/data/dpo_deep.jsonl --mode deep` |
| `finetune/eval_and_export.py` | Local held-out eval + RKLLM export gate | `python finetune/eval_and_export.py --base <base_dir> --ft <ft_dir> --name Qwen3-4B-Diag --role deep` |
| `tools/export_qwen3_rkllm.py` | Export merged Hugging Face weights → `models/rkllm/<name>_W8A8_RK3588.rkllm` (or `colab/cyberdeck_colab_export_rkllm.ipynb`) | `python tools/export_qwen3_rkllm.py --hf <merged_hf_dir> --name Qwen3-4B-Diag-Pro --quant W8A8_G128 --calib-json finetune/data/calibration_prompts_v2.json` |

> **RK3588 vs. RK3576 quantization:** Orange Pi 5 (`RK3588`) supports 8-bit weights (`W8A8_G128`, `W8A8`). Do **not** export `w4a16_g128` for RK3588 — 4-bit RKLLM weights are for RK3576/RK3562/RV1126B.

---

## 2. Runtime deterministic parity (what Python computes before any LLM runs)

Smaller 4B–9B models fail in the field when training prompts omit the structured blocks the GUI computes at runtime. `finetune/build_multimode_dataset.py` imports the app's actual deterministic modules so training inputs match runtime `app/ui/session.py` (`case_summary()`) and `app/ui/context.py` (`case_context()`):

- **`app/procedures.py` (`procedures.fetch` + `procedures.render`)**: Follows `"refer to DTC X"` cross-references, answers scan-tool code questions in Python (`"Answered from the scan (codes ...): step 18: Yes -> step 23"`), keeps the active landing step verbatim inside the 4K context budget, and adds `[CODES TOGETHER]` when multiple DTCs are present.
- **`app/telemetry_ref.py` (`judge` + `summary`)**: Classifies live PIDs against each make DB's cited healthy zones (`telem_zone`) under the detected operating condition, prepending `- OUT OF ZONE HIGH/LOW ... manual points to: <section>` (`Live data against this car's manual (zones and status worked out by the deck):`).
- **`app/obd_all.py` (`mode06`)**: Injects failed CAN Mode 06 test lines under `Mode 06 on-board tests that failed:`.
- **`app/car_records.py` (`compare_text`)**: Injects longitudinal per-VIN comparison lines under `Same readings at this car's earlier visits (deck's records):`.
- **`app/live_data.py` + `app/drive_file.py` (`drive_summary`)**: Summarizes test-drive time series across cold start, idle, light cruise, and high load (`TEST DRIVE LOG`) with exact DTC appearance timestamps across 12 physical fault patterns.
- **`app/sanity_check.py` (`check` + `block`)**: Flags physically impossible snapshots (`RPM 0` with `MAF > 1`, `VOLTS > 13.6`, or `SPEED > 5`; `ECT > 150 °C`; duplicate conflicting PIDs; out-of-range narrowband O2) via `DATA CHECK` (~12% of primary `SUSPECTS` training rows).
- **`app/cross_make.py` (`CM.block`)**: Injects `[ACROSS ALL CARS]` confirmed-fix mechanisms with thread counts for Brainstorm, `Field brief`, `/debate`, and `SUSPECTS`.
- **Mechanic shop notes**: Includes `THE MECHANIC'S OWN NOTES FROM CHAT (...)` verifying parts already checked or replaced.

---

## 3. SFT v2 mode balance & validation gates

The redesigned 8-screen GUI centers on **Screen 4 (`SUSPECTS`)**, while legacy one-shot `ISSUE 1` verdicts sit on Screen 5 only as a fallback. `build_multimode_dataset.py` mirrors that priority (targeting pre-2012 vehicles across new packs to match CHARM/OBD-II/K-line coverage):

| Dataset / Mode | Prompt Builder | Source Tag(s) | Target Mix | Validation Gates |
|---|---|---|---|---|
| **Primary `4. SUSPECTS`** | `workflow.suspects_prompt(..., most=3)` | `suspects_deck_4k`, `suspects_rerank`, `testdrive_suspects` | **~500 deep rows (~32% of Deep SFT)**: 300 deck (incl. ~12% `DATA CHECK`), 140 rerank (ruled-out, `NONE OF THESE`, confirmed+untested), 60 test-drive | `workflow.parse_suspects`, `first_check`, zero `%` odds, `workflow.coloured()` short-ID verification (`[M1]`/`[O1]`/`[W1]`/`[C1]`), `workflow._explains()` active-DTC coverage, ruled-out non-repeat, `faithfulness.check` |
| **`/debate` & `/wildcard`** | `ui.prompts.debate_prompt`, `wildcard_prompt` | `debate`, `wildcard`, `testdrive_debate`, `brainstorm_debate_wide`, `brainstorm_wildcard_wide` | 100 `/debate` + 100 `/wildcard` + 24 TD debate + 55 simulated Brainstorm wide modes | Exact `IDEA`/`FOR`/`AGAINST`/`COST`/`WHAT SETTLES IT` or 5-idea `Clue`/`Test`; `wildcard_check.check()`, `faithfulness.check` |
| **Repair Guides (`6. SOP`)** | `ui.prompts.sop_prompt` | `sop` | 90 pre-2012 jobs grounded in CHARM/FSM specs | Numbered steps (`>= 4`), zero ungrounded torque/spec values via `faithfulness.check` |
| **Legacy One-Shot & Community** | `verdict_pass1_prompt`, `verdict_pass2_prompt`, `verdict_steps` | Downsampled `sft_deep` (300: all ruled-out traps/stops/Pass-2 + pre-2012 Pass-1), `youtube_deep`, `nocode_deep` (27 makes), `se_deep` (50), `verdict_handoff` (35), `verdict_steps` (25) | Legacy verdict compatibility + opinion-check skepticism without drowning out `SUSPECTS` | `answer_check.check`, `faithfulness.check`, `validate_verdict` |
| **Brainstorm, Field Brief & Customer** | `chat_prompt`, `quick_question_prompt`, `brief_prompt`, `customer_prompt`, `intake_summary_prompt`, `common_issues.PROMPT` | `v1_fast` (450), `youtube_fast`, `nocode_fast`, `se_fast` (150), `field_quick_q` (50), `field_curveball_pivot` (35), `testdrive_fast` (48), `field_brief` (90), `customer_summary` (70), `brainstorm_sim_fast` (110 across 8 angles), `brainstorm_multiturn_fast` (65), `intake_summary` (25), `common_issues` (25) | **~1,380+ Fast SFT rows** | Plain prose bounds (no headings/bullets in chat/brief), `faithfulness.check`, zero `$` prices / raw ref IDs in `field_brief` / `customer_summary`, 3-line strict extract in `intake_summary`, `[NHTSA/TSB/Recall/Forum]` counts in `common_issues` |

---

## 4. Stage 2a stratified on-policy DPO (`colab/`)

In `colab/cyberdeck_colab_multistage_finetune.ipynb`:
- **`MIX_V1_DPO_PAIRS = False`** by default so stale v1 pairs are not blended into fresh v2 rollouts.
- **No prompt truncation:** Prompts are checked against `MAX_LEN` (4096) with `p_len + 256 <= MAX_LEN` instead of truncating the front/back of long prompts.
- **Stratified 190-probe allocation (outcome-keyed Suspects prioritized):** Reserves explicit quotas (`50` `suspects_deck_4k` sorted so `op_confirmed = 1` answer-keyed cases come first, `25` `suspects_rerank`, `15` `testdrive_suspects`, `15` `brainstorm_sim_fast`, `10` `brainstorm_multiturn_fast`, `18` debate, `18` wildcard, `14` short UI helpers, `25` remaining packs) with `max_new_tokens` capped at `1250` for Suspects (`550` otherwise).
- **Live rollout gates (`rollout_failed`):** Enforces `EXPLAINS:` presence and active-DTC coverage (`workflow._explains`), ruled-out non-repeat across `ALREADY TESTED`, source tag validity, `faithfulness.check`, `wildcard_check.check`, `missed_gt_fix` (rejecting top-3 rollouts that miss a verified `op_confirmed` outcome when the chosen answer hit it), `intake_summary` headers, and `common_issues` faithfulness.

> **Evaluation & weights provenance:** Before benchmarking v2, scrub all eval thread IDs via `--holdout-threads` and score the **4-way matrix (`stock 4B` ± RAG vs. `v2 4B` ± RAG)** on the converted `W8A8_G128` `.rkllm` on the Orange Pi 5 against `100+` confirmed repairs. Keep weights trained on manual-derived prose (`charm_theory`) private to your own device; public weight releases must omit manual text and any pre-`robots.txt` scrapes.

---

## 5. Offline ECU emulators, simulators & verification suites

The full offline simulation and evaluation guide lives in **[`sim/README.md`](../sim/README.md)**. Every decoder, deterministic check, and fine-tuned checkpoint can be tested offline without a car or cable:

### Protocol/cable emulators & fleet/app simulators
- **[`sim/fleet_sim.py`](../sim/fleet_sim.py)** ([`kb/tests/test_sim_fleet.py`](../kb/tests/test_sim_fleet.py)) — Pre-dataset 52-make fleet simulator exercising offline VIN decode, `Retriever`, SAE J2012 checks, independent J1979 byte encoding → `obd_all.decode` → `telemetry_ref` → `sanity_check` → `obdb_signals`, and Subaru FreeSSM tables.
- **[`sim/run_sim.py`](../sim/run_sim.py) & [`sim/blind_grade.py`](../sim/blind_grade.py)** — Post-training headless Qt offscreen app harness and blind `0–2` grader comparing base vs. fine-tuned checkpoints on [`cases_set1.json`](../sim/cases_set1.json) and [`cases_set2_blind.json`](../sim/cases_set2_blind.json).
- **[`sim/diagent/`](../sim/diagent/README.md) & [`sim/diagent_model_ab.py`](../sim/diagent_model_ab.py)** — Scripted manual-led agent simulator (`FakeCar` live `watch_live`, deterministic claim checks, `--openai` A/B runner for testing local `llama-server` models).
- **[`sim/scenario.py`](../sim/scenario.py)** — Loads 16 real confirmed-fix multi-make owner threads for interactive verification.
- **[`kb/tests/test_obd_all.py`](../kb/tests/test_obd_all.py)** — Full `pty`-backed ELM327 / multi-ECU emulator wired through live `python-obd` (`ISO 9141-2`, `J1850 VPW`, `CAN`, wideband O2, TCM `7E9`, Mode 06).
- **[`kb/tests/test_obdb.py`](../kb/tests/test_obdb.py)** — PTY CAN ELM327 emulator for `app/obd_all.read_obdb` and `app/obdb_signals.py` Service `21`/`22` header switching and write refusal checks.
- **[`makes/tests/fake_vpw.py`](../makes/tests/fake_vpw.py)** — Simulated OBDLink EX (`STN2230`) on a `J1850 VPW` GM truck with GM Mode `22` PIDs (`python3 makes/gm_live.py --fake scan`).
- **[`kb/tests/test_ssm_live.py`](../kb/tests/test_ssm_live.py)** — Synthetic Subaru SSM2 ECU `0xBF` capability-bitmap builder built from FreeSSM tables ([`app/ssm/freessm_ssm2_tables.json`](../app/ssm/freessm_ssm2_tables.json)).

### Commands to run pre-build & post-training verification

```bash
# 1. Full repository test suite (databases optional; DB tests skip cleanly)
python3 -m pytest

# 2. Offline ECU & OBDb protocol emulators + live telemetry decoding tests
python3 -m pytest kb/tests/test_obd_all.py kb/tests/test_obdb.py kb/tests/test_ssm_live.py kb/tests/test_live_units.py kb/tests/test_telemetry.py

# 3. Diagnostic workflow, citation, wildcard, sanity-check & prompt-gate tests
python3 -m pytest kb/tests/test_workflow.py kb/tests/test_faithfulness.py kb/tests/test_answer_check.py kb/tests/test_sanity_check.py kb/tests/test_wildcard_check.py kb/tests/test_verdict_steps.py

# 4. Pre-build 52-make deterministic sanity sweep (when kb/*.db are present)
python3 sim/fleet_sim.py --makes subaru,honda,toyota --per-make 3

# 5. End-to-end dataset builder smoke check (2 rows/pack, requires local/OpenAI teacher endpoint)
python3 -u finetune/build_multimode_dataset.py --teacher-api openai --teacher-url http://127.0.0.1:8080/v1 --teacher <model_id> --data-dir /tmp/v2_smoke --smoke

# 6. Post-training offscreen Qt eval (base vs. fine-tuned checkpoint on held-out cases)
QT_QPA_PLATFORM=offscreen python3 sim/run_sim.py --kb-dir kb --cases sim/cases_set2_blind.json --backend hf --hf-path <merged_hf_dir> --run ft_v2 --out sim/scratch/ft_v2.jsonl
```

---

## 6. Real-world shop feedback flywheel (`logs/diag_feedback.jsonl`)

Every time you confirm, rule out, re-rank, or submit findings on Screen 4 (`app/ui/screens/suspects.py`), `workflow.log_feedback()` writes a structured JSONL record to `logs/diag_feedback.jsonl` containing the exact prompt, raw model output, `first_check`, per-suspect states/measurements, and `final_confirmed` root causes. Once you accumulate real field sessions, those logged mistakes + confirmed shop fixes give you real-world on-policy DPO pairs for subsequent training rounds.

## 7. v2 and v3 Colab runs (`colab/cyberdeck_colab_hybrid345.ipynb`, `colab/cyberdeck_colab_dpo_v3.ipynb`)

Both notebooks run the same way: put the files they list into `MyDrive/Cyberdeck_FineTune/data_v2/` (the app's
`faithfulness.py`, `wildcard_check.py`, `prompts.py`, `workflow.py`, the training script, and the SFT JSONL files
built by `build_multimode_dataset.py`), attach an L4/A100/H100, and run the cells in order. Finished stages are
found on Drive and skipped, so a disconnected runtime can be restarted from Cell 1.

- **v2** (`finetune/train_v2_a100_fast.py`, run by `cyberdeck_colab_hybrid345.ipynb`): Stage 0 clean automotive CPT,
  Stage 1 all-modes SFT, Stage 2 on-policy DPO (the student's own answers checked by `faithfulness.check` and
  `wildcard_check`), Stage 3 a 70/30 SFT/DPO weight soup. Outputs go to `models_v2/`.
- **v3** (`finetune/train_v3_dpo.py`, run by `cyberdeck_colab_dpo_v3.ipynb`): a stronger DPO, written after the
  140-case held-out test showed v2's DPO had changed only 0.37% of the weights (SFT, DPO and soup scored the same).
  It reuses v2's helpers (the script loads `train_v2_a100_fast.py` from the same Drive folder) and never overwrites
  v2's folders: it writes `<model>_Stage2_DPOv3` and `<model>_Stage3_Soup_v3`.
  - LoRA r64/alpha 128, lr 5e-5, 2 epochs, 10% warmup, plus a small NLL term on the chosen answer (`rpo_alpha`) so the
    stronger preference steps don't drift the output format; the adapter is merged in fp32.
  - A gate after the merge measures how much of the model actually changed and prints greedy answers on a few
    prompts. Below the minimum the run stops before the soup, so a no-op DPO can't ship again.
  - More pairs: each confirmed Suspects case is sampled twice, and a ranking rule prefers answers that put the
    owner's confirmed fix first. v2's checks (format, repeated ruled-out parts, sources, invented numbers, missed
    fix, length) still apply.
  - Qwen3-4B starts from the existing v2 SFT model; Qwen3-1.7B runs CPT and SFT first with v2's settings.
  - Before training, every row is checked against the benchmark threads (`holdout_threads.json` in the same Drive
    folder, same list as `docs/benchmarks/`), and the run stops if any benchmark thread leaked into training.

Results of the v3 run and the soup blend sweep (judge scores, the audit, three cases side by side across the
models, speed and accuracy): [`docs/BLEND_SWEEP_V3.md`](../docs/BLEND_SWEEP_V3.md).
