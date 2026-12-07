# Cyberdeck Prompt Architecture, Multi-Stage Fine-Tuning & RKLLM Edge Deployment

This document explains the architectural reasoning behind two coupled upgrades to the Open Diagnostic Cyberdeck:
1. **Unifying and rebalancing all runtime prompts (`app/ui/prompts.py` + `app/workflow.py`)** before fine-tuning so every screen, verifier, and model role reinforces the others.
2. **A multi-stage domain post-training and edge-quantization pipeline** (`CPT -> All-Modes SFT v2 -> Live On-Policy Critique & DPO -> 0.70/0.30 Model Soup -> RKLLM W8A8_G128 / W8A8`) tailored specifically to running offline on an Orange Pi 5 (`RK3588` NPU; with `RK3576` `W4A16_G128` support).

> **Hands-on Guides:** For script-by-script dataset internals and Qwen4 teacher flags, see [finetune/README.md](../finetune/README.md). For Google Antigravity + Gemini tier eligibility, Colab GPU setup, and cloud notebooks, see [colab/README.md](../colab/README.md). For runtime Qwen4 tuning decisions, see [ADR-0017](adr/0017-qwen4-reasoning-and-distillation.md).

---

## 1. Why the Prompts Were Redesigned Before Fine-Tuning (`app/ui/prompts.py`)

The original GUI prompts evolved piecemeal before the 27-make diagnostic database existed, before multi-make DTC card baking, and before custom fine-tuning was planned. Auditing all 11 LLM call sites exposed four structural flaws that would have been baked into any fine-tuned weights if left unfixed:

1. **Speed vs. Depth Mismatch:** Un-tuned edge models tended to either ramble into slow, hallucinated essays on the RK3588 NPU or—when constrained to 2-5 terse sentences—produce answers too shallow compared to streaming larger models from a desktop PC. Rebalancing Brainstorm to **3-6 dense mechanic sentences** (explaining *why* briefly, naming the cheapest decisive test first, and stating what each outcome proves) and expanding verdict issue budgets to ~130 words gives thorough shop-floor guidance without NPU latency bloat.
2. **Duplicate Prefill Bloat (~250 wasted tokens/turn):** `FAST_SYSTEM`, `CHAT_STYLE`, and inline chat wrappers repeated the same grounding rules three times on every turn, consuming precious 4096-token NPU context and slowing time-to-first-token. Consolidating into a single concise `app/ui/prompts.py` frees ~250-350 tokens per turn for actual OEM manual procedures, live OBD-II readings, and verified owner fixes.
3. **System/User Prompt Collisions:** `/debate` previously ran on the `fast` role under `FAST_SYSTEM` (*"plain sentences, no headings, no lists"*), directly contradicting its own user prompt (`IDEA / FOR / AGAINST / COST / WHAT SETTLES IT`). Similarly, `/q` general questions ran under `FAST_SYSTEM`'s *"vehicle named in the CASE"* instruction despite having no `CASE` attached.
4. **Train/Inference Drift & Missing Mode Handoffs:** `Saved debate` and `Saved wildcard` notes were appended to `case_summary()` without telling Final Diagnosis how to weigh them, and Final Diagnosis assumed OBD-II DTCs were always present (`"Cover every code"`). Putting every prompt template in `app/ui/prompts.py`—imported directly by both the PyQt6 UI screens and `finetune/`—guarantees exact byte-for-byte parity between training and deployment.

### Unified Mode Routing & Prompt Contract

| Mode | Prompt Builder | Role | Design Reasoning |
|---|---|---|---|
| **Intake Summary** | `intake_summary_prompt` | `fast` (`temp=0.1`) | Deterministic 3-line extraction from voice transcription |
| **Quick Question `/q`** | `quick_question_prompt` | `fast` | Decoupled from vehicle `CASE` for impromptu field questions |
| **Brainstorm / Chat & Sim** | `chat_prompt` | `fast` (`brainstorm_sim_fast`, `brainstorm_multiturn_fast`) | Deduplicated rules + 5-angle simulated mechanic Q&A (`BRAINSTORM_ANGLES`) & 2-turn `CONVERSATION SO FAR:` follow-ups with ~80% wide injection |
| **Field Brief (`3. BRAINSTORM / CHAT`)** | `brief_prompt` (`app/workflow.py`) | `fast` (`field_brief`) | Concise 1-page shop handoff summary grounded in `[R1]`..`[Rn]` |
| **`/debate`** | `debate_prompt` | **`deep`** (`debate`, `brainstorm_debate_wide`, `testdrive_debate`) | Moved to `DEEP_SYSTEM` so the larger model weighs competing causes + decisive separating test without picking a winner; includes ~70–80% wide injection |
| **`/wildcard`** | `wildcard_prompt` | `deep` (`wildcard`, `brainstorm_wildcard_wide`, `temp=0.7`) | 5 unlikely-but-physically-possible causes grounded in `[R#]`/`[FSM/CHARM]` citations or explicit `(not in manual)` tags; checked by `wildcard_check.py` |
| **Suspects / Re-Rank (`4K Deck`)** | `suspects_prompt` (`app/workflow.py`) | `deep` (`suspects_deck_4k`, `suspects_rerank`, `suspects_think_budget=1536`) | Wide-then-narrow cross-make mechanisms (`app/cross_make.py`) + target FSM/threads numbered `[R1]`..`[Rn]`, evidence-on-merits ranking, and KV prefix reuse (`p2.startswith(p1)`) |
| **Customer Explanation (`5. REPAIR PLAN`)** | `customer_prompt` (`app/workflow.py`) | `fast` (`customer_summary`) | Plain-English explanation for the `Office / Customer` tab; strictly forbids fabricated `$` prices |
| **Final Diagnosis *(Legacy Screen 5)*** | `verdict_pass1_prompt` / `verdict_pass2_prompt` | `deep` (`temp=0.0`) | First-class no-code/symptom-only diagnosis, explicit `Saved debate` & `Saved wildcard` weighing rules, and automatic **1-shot verdicts** for fine-tuned `*-Diag*` models (`_steps_mode` keeps multi-step `verdict_steps` for stock un-tuned models) |
| **Repair SOP** | `sop_prompt` | `deep` (`sop`) | Grounded strictly in deterministic DB `SPECS` (`see FSM` whenever a spec is missing) |

---

## 2. Offline Orange Pi 5 Split (`RK3588` `W8A8_G128` / `W8A8` vs `RK3576` `W4A16_G128`)

Hardware verification against Rockchip `rkllm-toolkit==1.3.1` confirms that **RK3588 NPU supports 8-bit group-wise / channel-wise weights (`w8a8`, `w8a8_g128`, `w8a8_g256`, `w8a8_g512` with `normal` calibration)**, whereas `w4a16_g128` (`grq`) is supported on **RK3576 / RK3562 / RV1126B only**:

- **RK3588 4B Deck Pair (~4.6–4.8 GB per model on 16 GB Orange Pi 5):**
  - **`fast` / `deep` (`Qwen3-4B-Diag_W8A8_G128_RK3588.rkllm` or `W8A8`, ~4.6–4.8 GB):** ~6.2–6.8 tok/s decode; handles Intake Summary, Brainstorm Chat, `/q`, `/common`, 1-Shot Final Diagnosis, and Repair SOPs.
  - **`deep` alternative (`Qwen3.5-9B-Diag_W8A8_G128_RK3588.rkllm`, ~9.6 GB):** Heavyweight 1-Shot Final Diagnosis / `/debate` / `/wildcard` (~2.8 tok/s decode, swapped against `fast` on 16 GB RAM).
- **RK3576 (`W4A16_G128` + `grq`):** Runs `4B (~2.5 GB)` + `9B (~5.4 GB)` resident simultaneously (~7.9 GB total).

---

## 3. Multi-Stage Domain Fine-Tuning & Edge-NPU Pipeline

The training pipeline combines four complementary stages—each chosen to solve a specific failure mode of small offline diagnostic models:

```mermaid
flowchart LR
    S0["Stage 0: Curated Automotive CPT\n(~15.3M clean tokens + 10% replay)\nfinetune/build_clean_cpt_corpus.py"]
    S1["Stage 1: Multi-Mode SFT\n(Verdict, Chat, Debate, Wildcard,\nSOP, verdict_steps, Field /q)\nfinetune/build_multimode_dataset.py"]
    S2["Stage 2: Live On-Policy Critique\n& Fresh DPO\n(faithfulness + wildcard_check)"]
    S3["Stage 3: Checkpoint Soup (70/30)\n+ 512-Case RKLLM Export\ntools/export_qwen3_rkllm.py"]
    S0 --> S1 --> S2 --> S3
```

### Stage 0 — Curated Domain-Adaptive Continued Pretraining (`finetune/build_clean_cpt_corpus.py`)
- **Why curated CPT instead of raw unfiltered forum dumps:** Training next-token prediction on unconfirmed forum replies teaches small 4B-9B models bad parts-cannon habits and wrong guesses. Instead, Stage 0 packs strictly high-signal, audited automotive sources across 27 makes (with held-out evaluation vehicles strictly excluded):
  - Verified / OP-confirmed extracted community diagnostic threads (symptoms, tests performed, ruled-out parts, confirmed fixes)
  - Baked multi-make DTC diagnostic cards (`colab/export_card_packets.py` + `colab/cyberdeck_colab_bake_cards.ipynb` + `colab/import_baked_cards.py`)
  - OEM service manual *"Description & Operation / Theory / Symptom Diagnosis"* sections
  - NHTSA TSBs, recalls, and defect investigations
  - Peer-reviewed diagnostic Mechanics StackExchange Q&As (accepted, `score >= 3`, general trivia filtered out)
  - Accepted master-tech YouTube diagnostic walkthrough transcripts
- **Why gentle LR (`2e-5`) + 10% SFT replay:** Bakes cross-vehicle failure priors (how ignition coils, vacuum leaks, fuel trims, grounds, and chronic platform defects behave across makes) into the weights without eroding instruction-following fidelity.

### Stage 1 — Multi-Mode SFT with Baked-In Debate, Wildcard & Workflow Logic (`finetune/build_multimode_dataset.py`)
- **Why train all modes together in one shuffled stage:** Running a separate community-talk pass *after* structured verdict tuning causes catastrophic forgetting and format drift. Shuffling all **9** v2 packs (`youtube`, `nocode`, `stackexchange`, `debate_wildcard_handoff`, `sop`, `field_curveballs`, `testdrive_telemetry` across `10` physical patterns, `workflow`, and `brainstorm_sim` across `5` simulated-mechanic `BRAINSTORM_ANGLES`) together with reformatted v1 records in one Stage 1 pass—using the exact prompts from `app/ui/prompts.py`, `app/workflow.py`, `app/cross_make.py`, and `app/verdict_steps.py`—teaches clean context switching: natural mechanic reasoning in Brainstorm / `/q`, cross-make wide-then-narrow synthesis (`~70–80%` wide injection), and strict structured rigor in Suspects, Field Brief, Customer Summary, and Repair SOPs.
- **Qwen4 Teacher Configuration & Balanced Thinking Budgets:** `build_multimode_dataset.py` drives `Qwen4-35B-A3B` via `--teacher-api openai` (`llama-server`) with balanced `--teacher-think-budget` (`768` for deep/workflow/debate/wildcard calls, `_fast_tb()` capped at `<= 512` for fast/brief/customer/chat calls, and `0` with `128` fallback in `_run_sim_q()`), stripping `<think>` traces before saving crisp direct answers for edge models.
- **Hard verification gates:** Every training sample must pass `app/faithfulness.py`, `app/answer_check.py`, `app/wildcard_check.py`, or `app/workflow.py` (`parse_suspects`, `validate_brief`, `validate_customer`, etc.) before entering the dataset.

### Stage 2 — Live On-Policy Student Critique & Fresh DPO (`colab/cyberdeck_colab_multistage_finetune.ipynb`)
- **Why live on-policy critique after Stage 1:** Static preference pairs collected from an un-tuned stock model quickly go stale once CPT and SFT reshape the model's behavior. Stage 2 runs **180 live probe rollouts** from the newly merged Stage 1 model itself across all workflow and chat modes (`suspects*`, `field_brief`, `customer_summary`, `brainstorm_*`, `debate`, `wildcard`, `verdict_handoff`, `sop`, No-Code), flags every remaining hallucination, ungrounded number, fabricated `$` price, or formatting slip programmatically with `faithfulness.check()`, `wildcard_check.check()`, and `workflow`, pairs those live failures (`rejected`) against verified teacher gold answers (`chosen`), and runs fresh DPO (`r=16`, `lora_alpha=32`, `lr=1e-5`, `beta=0.1`) targeting *that exact model's* residual weaknesses.

### Stage 3 — Edge-NPU Checkpoint Blending & 512-Case Stratified RKLLM Calibration (`colab/cyberdeck_colab_export_rkllm.ipynb`)
- **Why optimize explicitly for RKLLM deployment:** Quantizing to edge NPU precision can erode BF16 accuracy if calibrated on mismatched chat templates or generic text. Stage 3 saves `Stage1_SFT`, `Stage2_DPO`, and a shard-by-shard FP32-accumulated `0.70` DPO + `0.30` SFT **Model Soup** blend (preserving DPO strictness without sacrificing SFT breadth), then exports `Qwen3-4B-Diag-Pro` and `Qwen3.5-9B-Diag-Pro` to `W8A8_G128` / `W8A8` (`RK3588`) or `W4A16_G128` (`RK3576`) using **`calibration_prompts_v2.json` — a 512-case stratified multi-mode calibration pack** spanning **28 buckets** (26 explicit v2 `source` modes + reformatted v1 deep/fast) rendered through each model's ChatML template.

---

## 4. Deeper Documentation, Notebooks & Benchmarks

- **Dataset Scripts & Teacher Details:** [finetune/README.md](../finetune/README.md) — deep handbook covering all 6 scripts, all 9 SFT packs, zero-leakage wide-then-narrow exclusions, verifiers, and `calibration_prompts_v2.json`.
- **Google Antigravity + Gemini Tiers & Colab GPUs:** [colab/README.md](../colab/README.md) — onboarding guide for Gemini Pro/Ultra users, Drive checkpoint layout, 4-stage training (`cyberdeck_colab_multistage_finetune.ipynb`), and batch RKLLM v1.3.1 export (`cyberdeck_colab_export_rkllm.ipynb`).
- **Blind Multi-Make Benchmark Results & Charts:** [BENCHMARK_RESULTS.md](BENCHMARK_RESULTS.md) & [BENCHMARK_QWEN4.md](BENCHMARK_QWEN4.md) — v1 blind holdout comparison (`Stock Base` vs `Local QLoRA` vs `Colab A100 BF16`) and Qwen4 Suspects/workflow tuning (`1536` think budget, `MTP k=1`, `-fitt 640`).
- **Design Decisions:** [ADR-0016](adr/0016-workflow-wide-then-narrow.md) & [ADR-0017](adr/0017-qwen4-reasoning-and-distillation.md).
