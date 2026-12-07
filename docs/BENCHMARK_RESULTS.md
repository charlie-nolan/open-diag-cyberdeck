# Domain Fine-Tuning Benchmark Results (v1 Multi-Make Holdout)

Blind evaluation of domain-tuned offline diagnostic models against the un-tuned stock base model on held-out multi-make diagnostic cases (`35` total cases across `21` makes: `18` Final Diagnosis Verdicts, `7` Ruled-Out Traps, and `10` Brainstorm Chats; zero training overlap).

![A / B / C Executive Scorecard](benchmarks/benchmark_abc_scorecard.png)

## 1. Contenders Evaluated

| Label | Model & Training Regime | Hardware & Time | Precision / LoRA Rank |
|---|---|---|---|
| **A — Pure Stock Base** | `Qwen/Qwen3-4B-Instruct-2507` (un-tuned) | Baseline | Stock weights |
| **B — Local 8 GB GPU QLoRA** | `Qwen3-4B-Diag` (v1 SFT + DPO) | RTX 3070 8 GB (`120.9 min`: 78.6m SFT + 42.3m DPO) | 4-bit NF4 QLoRA (`r=32` SFT / `r=16` DPO) |
| **C — Colab A100 Full-BF16** | `Qwen3-4B-Diag-BF16` (v1 SFT + DPO) | Colab A100-80GB (`33.8 min`: 24.7m SFT + 8.6m DPO) | Full BF16 (`r=64` SFT / `r=32` DPO) |
| **D — Colab A100 9B (Training Curve)** | `Qwen3.5-9B-Diag-BF16` (v1 SFT + DPO) | Colab A100-80GB (`46.1 min`: 33.7m SFT + 11.2m DPO) | Full BF16 (`r=64` SFT / `r=32` DPO) |

All evaluated contenders (`A`, `B`, `C`) were inferred identically in 4-bit NF4 (`do_sample=False`, `enable_thinking=False`) to mirror 4-bit edge NPU deployment.

---

## 2. Deterministic Grounding & Format Gates + Full-Prompt Blind Judges

![Blind Multi-Make Diagnostic Benchmark](benchmarks/benchmark_abc_gates_and_judge.png)

### Deterministic Gate Breakdown (`faithfulness.check` + `answer_check` + exact format + conciseness)

| Model | Overall Strict Pass | Deep (Verdict + Trap) | Final Diagnosis (18) | Ruled-Out Traps (7) | Brainstorm Chat (10) | Avg Deep Words | Failure Reasons |
|---|---:|---:|---:|---:|---:|---:|---|
| **A: Pure Stock Base (`Qwen3-4B`)** | **18/35 (51.4%)** | 10/25 (40.0%) | 7/18 (38.9%) | 3/7 (42.9%) | 8/10 (80.0%) | 231 | `faithfulness(17)` |
| **B: Local RTX 3070 QLoRA (`r=32`)** | **32/35 (91.4%)** | 22/25 (88.0%) | **17/18 (94.4%)** | 5/7 (71.4%) | **10/10 (100%)** | 404 | `faithfulness(3)` |
| **C: Colab A100 Full-BF16 (`r=64`)** | **30/35 (85.7%)** | 20/25 (80.0%) | 14/18 (77.8%) | **6/7 (85.7%)** | **10/10 (100%)** | 358 | `faithfulness(4), missing_field(1)` |

- **82% reduction in hallucinated specifications:** Stock `Qwen3-4B` invented ungrounded numbers (`100 psi`, `48-55 psi`, `10-15 ohms`, `0.5-1.5 Ω`, `100°F`) on **17/35 (48.6%)** of holdout cases. Fine-tuning cut grounding violations to **3/35** (`B`) and **4/35** (`C`), while pushing Brainstorm Chat compliance to **10/10 (100%)** on both fine-tuned runs.

### Full-Prompt Dual Blind Pairwise Judges (8,192-Token Un-Truncated Context, Coin-Flip Shuffled)

| Judge Model | Matchup | Left Wins | Right Wins | Ties |
|---|---|---:|---:|---:|
| `qwen3.6:35b-a3b-q4_K_M` (35B MoE) | **B (3070 QLoRA)** vs **A (Stock Base)** | **21** | 14 | 0 |
| `qwen3.6:35b-a3b-q4_K_M` (35B MoE) | **C (A100 BF16)** vs **A (Stock Base)** | **25** | 10 | 0 |
| `qwen3.6:35b-a3b-q4_K_M` (35B MoE) | **B (3070 QLoRA)** vs **C (A100 BF16)** | **26** | 9 | 0 |
| `gemma4:12b` (Independent Non-Qwen) | **B (3070 QLoRA)** vs **C (A100 BF16)** | **10** | 7 | 18 |

> **Engineering insight (QLoRA `r=32` vs Full-BF16 `r=64` on 1,012 examples):** Both fine-tuned runs strongly outperformed the stock base model, yet **4-bit QLoRA (`r=32`) edged out Full-BF16 (`r=64`)** under 4-bit evaluation (`32/35` vs `30/35` strict pass, `26-9` on the 35B judge, `10-7` on Gemma 4 12B). Two effects explain this:
> 1. **Quantization-aware adaptation:** QLoRA adapts directly through 4-bit quantized weights, reducing post-training quantization mismatch when inferred in 4-bit.
> 2. **Adapter capacity vs corpus size:** Doubling LoRA rank (`r=64`) in full BF16 on ~1,000 examples pushed training loss lower (`0.678` vs `0.766`) with slightly higher variance on long structured verdicts (`14/18` vs `17/18`), though `C` was stronger on Ruled-Out Traps (`6/7` vs `5/7`) and produced tighter Brainstorm answers. This directly informs the multi-stage v2 pipeline (larger corpus + Stage 0 CPT + conservative learning rate).

---

## 3. Training Convergence Across Hardware & Scale

![Domain Fine-Tuning Convergence](benchmarks/benchmark_training_curves.png)

- **`Qwen3.5-9B-Diag-BF16` convergence:** Starting from step 10, `Qwen3.5-9B` was already at **`0.776`** SFT loss (where 4B finished after 2 full epochs) and converged cleanly to **`0.472`** minimum SFT loss (`0.479` at step 120) and **`0.0002`** DPO loss in **`46.1 min`** total on A100-80GB.
- **Colab Drive FUSE flush fix:** During the initial A100 run, calling `runtime.unassign()` immediately after `shutil.copytree()` terminated the VM before Google Drive's asynchronous FUSE cache flushed the 18 GB `Qwen3.5-9B` safetensors shards (leaving only `config.json` and `train_meta.json` on Drive). All Colab notebooks (`colab/cyberdeck_colab_multistage_finetune.ipynb` and `colab/cyberdeck_colab_export_rkllm.ipynb`) now call `drive.flush_and_unmount()` before `runtime.unassign()` and verify `> 100 MB` shard sizes before skipping checkpoints.

---

## 4. Simulated Rockchip NPU Latency (1-Shot `-Diag` vs Stock 3-Pass)

Using exact Qwen3 tokenizer counts on the final holdout question of each category, comparing the two validated Rockchip deployment profiles (`RK3588 W8A8_G128`: `~4.6–4.8 GB`, `38 tok/s` prefill / `6.8 tok/s` decode; and `RK3576 W4A16_G128` [4-bit NPU]: `~2.5 GB`, `52 tok/s` prefill / `12.5 tok/s` decode — note live `rkllm-toolkit v1.3.1` verification confirmed `w4a16_g128` is supported on `RK3576`/`RK3562`, while `RK3588` supports `w8a8`/`w8a8_g128`/`w8a8_g256`/`w8a8_g512`):

![Simulated Orange Pi 5 RK3588 NPU Latency](benchmarks/benchmark_op5_npu_speed.png)

| Model | Final Brainstorm Chat (1-Shot) | Final Deep Verdict (Stock 3-Pass vs Diag 1-Shot) |
|---|---:|---:|
| **A: Stock Base (`Qwen3-4B`)** | `192 tok` → `40.9s` (`RK3588 W8A8`) / `24.6s` (`RK3576 W4A16`) | `401 tok` (3-pass) → `127.2s` (`RK3588 W8A8`) / `77.0s` (`RK3576 W4A16`) |
| **B: Local 3070 QLoRA (`r=32`)** | `149 tok` → `34.6s` (`RK3588 W8A8`) / `21.2s` (`RK3576 W4A16`) | `472 tok` (1-shot) → `83.3s` (`RK3588 W8A8`) / `47.9s` (`RK3576 W4A16`) |
| **C: Colab A100 BF16 (`r=64`)** | `102 tok` → `27.7s` (`RK3588 W8A8`) / `17.4s` (`RK3576 W4A16`) | `462 tok` (1-shot) → `81.8s` (`RK3588 W8A8`) / `47.1s` (`RK3576 W4A16`) |

Eliminating stock multi-step `verdict_steps` with fine-tuned **1-shot `-Diag` verdicts** cuts `RK3588 W8A8` end-to-end verdict wait time from **`127.2s` → `81.8s–83.3s`** on `RK3588` (and `77.0s → 47.1s–47.9s` on `RK3576 W4A16_G128`) alongside a **+40 percentage-point jump** in strict grounding pass rate.

---

## 5. Batch RKLLM v1.3.1 Conversion on Colab

To convert merged Hugging Face checkpoints into Orange Pi 5 `.rkllm` binaries without hitting slow CPU calibration on desktop hardware, use [colab/cyberdeck_colab_export_rkllm.ipynb](../colab/cyberdeck_colab_export_rkllm.ipynb):

- Creates an isolated **Python 3.11** environment via `uv` (bridging Colab's Python 3.13 kernel to Rockchip's `cp311` wheel).
- Installs the exact **`rkllm-toolkit==1.3.1`** (`release-v1.3.1`) wheel matching the deck's `librkllmrt.so`.
- Targets `RK3588` **`W8A8_G128`** / **`W8A8`** (`normal`) by default (with `TARGET_PLATFORM = 'RK3576'` available for `W4A16_G128` + `grq`), renders 32 domain calibration prompts through each model's own ChatML template, uses `device="cuda"` on Colab GPUs (or `float32` on High-RAM CPU with >=58 GB RAM for 9B), and calls `drive.flush_and_unmount()` before shutdown.
