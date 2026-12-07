# ADR-0017: Qwen4 `reasoning_budget_tokens` Control, 8 GB MoE Server Tuning & Balanced Multi-Stage Distillation

- **Status:** Accepted
- **Date:** 2026-12-06
- **Related:** [ADR-0016 (8-Screen Workflow)](0016-workflow-wide-then-narrow.md), [../BENCHMARK_QWEN4.md](../BENCHMARK_QWEN4.md), [../FINETUNING_PIPELINE.md](../FINETUNING_PIPELINE.md), [../../finetune/README.md](../../finetune/README.md), [../../colab/README.md](../../colab/README.md)

---

## Context

Using `Qwen4-35B-A3B` (256-expert Mixture-of-Experts with 8 active routed experts + 1 shared expert) via `llama.cpp` `llama-server` serves two critical roles in this project:
1. **Home-shop PC backend (`home_api="llamacpp"`):** Serving heavy Brainstorm, Suspects, Re-Rank, Field Brief, and Customer Explanation requests over LAN/localhost from a consumer workstation GPU (`8 GB` VRAM + system RAM).
2. **High-signal teacher for edge distillation:** Synthesizing verified multi-mode SFT and OPD data (`finetune/build_diag_dataset.py` & `finetune/build_multimode_dataset.py`) for `4B` (`Qwen3-4B-Diag-Pro`) and `9B` (`Qwen3.5-9B-Diag-Pro`) RKLLM edge models.

Two severe failure modes blocked naive deployment:
- **Unbounded OpenAI `reasoning_effort` Latency & Card Truncation:** Before explicit token-budget wiring, sending `reasoning_effort: "low"` left Qwen4 free to think far past the useful reasoning sweet spot — burning `233.2s` median (`303.9s` max) on Suspects while causing `7` missing `REPAIR` fields and `1` zero-suspect failure (`honda_3113`) due to output budget exhaustion.
- **8 GB VRAM OOMs & Speculative Decode Regressions:** Running MoE speculative Multi-Token Prediction (`MTP`) with default speculative depths (`k=2/3`) and oversized CUDA-Graph fit margins (`h_nextn` allocations) either OOMed an 8 GB GPU or *reduced* tokens/sec because CPU-offloaded expert routing had to union active experts across all draft tokens.

---

## Decision

### 1. Explicit `reasoning_budget_tokens` Over Coarse `reasoning_effort` (`app/ui/models.py`, `app/ui/config.py`)

Wire explicit integer token caps (`home_llamacpp_think_budget`, `suspects_think_budget`) into `ThinkingDeepModel` (`reasoning_budget_tokens` in OpenAI-compatible `llama-server` requests) instead of relying solely on coarse `"low"`/`"medium"` labels:
- **Suspects default = `1536` (`suspects_think_budget: 1536`):** Validated in a 5-case live sweep: `2048` improved quality over unbounded runs but still cut off `2/5` cases (`3/5` complete), whereas **`1536`** delivered **`5/5` complete, `0` cut-offs, `0` bad citations**, in **`87.9–123.5s`** per full multi-make case (`honda_3113`, `mercedes_430`, `volvo_466`, `tahoe_03`, `camry_07`).
- **Fast modes (`0`):** Brainstorm quick chats, Customer summaries, and synthetic helper steps can pass `0` to suppress `<think>` latency entirely.

### 2. MoE + 8 GB VRAM `llama-server` Configuration

Standardize the `llama-server` runtime configuration verified in [../BENCHMARK_QWEN4.md](../BENCHMARK_QWEN4.md):
- **`MTP k=1` only:** Enables `+10–11%` median decode speedup (`+21–22%` on structured/code output), whereas `k=2` or `k=3` regresses because the union of CPU-offloaded routed experts grows as:

$$
1 - \left(1 - \frac{8}{256}\right)^{k+1}
$$

- **VRAM guardrails (`-fitt 640` + `q8_0` KV cache):** Prevents `h_nextn` MTP CUDA Graph OOMs on `8 GB` cards, keeping peak VRAM bounded around `7.33–7.34 GiB` while preserving a passing `3/3` 12K-token needle retrieval gate.
- **Quant-specific `--lazy-mode`:** Use `--lazy-mode off` on `Q4` (`~40.0 tok/s`) and `auto` on `Q6` (`~33.6–34.1 tok/s`).

### 3. Balanced Distillation into `4B` and `9B` Edge Students

Distill Qwen4's grounded diagnostic habits without importing heavyweight chain-of-thought bloat into `4096`-context RKLLM models:
- **Teacher API & tiered budgets (`finetune/build_diag_dataset.py`, `finetune/build_multimode_dataset.py`):** Support `--teacher-api openai --teacher-url http://127.0.0.1:8080/v1 --teacher-think-budget 768`. Deep/workflow/debate/wildcard tasks use `--teacher-think-budget` (`768`); fast/brief/customer/brainstorm tasks cap thinking via `_fast_tb()` (`min(512, budget)` when `> 0`, else `0`); simulated mechanic question generation (`_run_sim_q`) attempts `think_budget=0` first and falls back to `128` only if the output is empty or too short.
- **Strip teacher `<think>` before serialization:** `_strip_think()` removes internal chain-of-thought traces before running deterministic verifiers (`app/faithfulness.py`, `app/wildcard_check.py`, `app/workflow.py`) so saved student targets emit crisp, direct answers immediately.
- **4-Stage Cloud Pipeline (`colab/cyberdeck_colab_multistage_finetune.ipynb`):** Adapt automotive vocabulary with Stage 0 CPT (`r=64` + SFT replay) -> Stage 1 All-Modes SFT v2 (`r=32`, `neftune_noise_alpha=5.0`, `completion_only_loss=True`, `MAX_LEN=4096`, DeltaNet target coverage on `Qwen3.5-9B`) -> Stage 2 Live OPD+DPO across 180 multi-mode student rollouts -> Stage 3 Model Soup (`0.70` DPO + `0.30` SFT FP32-blended weights), exporting both `Qwen3-4B-Diag-Pro` (`RK3576` & fast `RK3588`) and `Qwen3.5-9B-Diag-Pro` (deep `RK3588`).

---

## Consequences

- **Predictable production latencies:** Unbounded reasoning stalls and Suspects card cut-offs are eliminated on `8 GB` workstation GPUs.
- **Clean transfer to tiny NPU targets:** Distilling verified, stripped completions across all 28 runtime buckets keeps `4B` and `9B` edge exports compact, fast, and faithful without needing runtime `<think>` tokens on the cyberdeck.
- **Hardware assumptions recorded:** MoE `--lazy-mode`, `-fitt`, and `MTP k=1` settings are tuned specifically around `256`-expert MoE + `8 GB` VRAM constraints; GPUs with `>= 16–24 GB` VRAM can keep more experts resident and tune `-fitt` upward.
