# Google Colab GPUs & Antigravity Onboarding Guide (`colab/`)

> How to unlock Colab GPUs, multi-TB Google Drive storage, and Google Antigravity using your Google account — then run Community DB Extraction, Top-100 DTC Card Baking, 4-Stage Fine-Tuning (`Qwen3-4B-Diag-Pro` & `Qwen3.5-9B-Diag-Pro`), and `RK3588` / `RK3576` RKLLM Export in the cloud.

If you still need to build your verified training & calibration datasets locally first, start in [../finetune/README.md](../finetune/README.md).

---

## 1. Google Antigravity + Gemini Tiers & Google Colab GPUs (Read This First!)

Most people using Gemini in a web browser do not realize that their consumer **Google AI** plan unlocks **both**:
1. **[Google Antigravity](https://antigravity.google)** — Google's agentic IDE, `agy` CLI, Antigravity 2.0 Desktop app, and [Python SDK](https://github.com/google-antigravity/antigravity-sdk-python) you can use to clone, explore, customize, and run workflows in this repository.
2. **[Google Colab](https://colab.research.google.com)** — Cloud Jupyter runtimes with **T4, L4, A100, and H100 GPUs** plus **multi-terabyte Google Drive** storage included directly in many Google AI subscriptions (no separate AWS/RunPod credit card setup required).

> [!IMPORTANT]
> **Personal `@gmail.com` accounts vs Work/School Google Workspace:**
> Consumer **Google AI Plus / Pro / Ultra** plans and their bundled Antigravity quotas + Colab Compute Units require a **personal `@gmail.com` Google account**. Managed work or school Google Workspace accounts use Gemini Enterprise / Google Cloud billing instead.
>
> *Note: Monthly prices, compute-unit allocations, quota refresh windows, and regional availability change over time — check current terms on [antigravity.google](https://antigravity.google), Google One, and [colab.research.google.com](https://colab.research.google.com).*

### Account & Compute Tiers at a Glance

| Plan / Option | Typical Price | Antigravity Access | Bundled Colab Compute Units & Storage | Best For in This Repo |
| --- | --- | --- | --- | --- |
| **Google Free** | `` `$0/mo` `` | Weekly quota refresh | Free best-effort **T4** sessions (`0` paid units) | Trying `cyberdeck_colab_extract.ipynb`, inspecting notebooks, light T4 experiments |
| **Google AI Plus** | `` `~$4.99/mo` `` | Expanded access | `` `~50` `` Colab compute units/mo | Occasional extraction runs or baking DTC cards |
| **Google AI Pro** *(Sweet Spot)* | `` `$19.99/mo` `` *(or `` `~$199.99/yr` ``)* | **5-hour rolling refresh** | `` `~200` `` Colab compute units/mo + `` `5 TB` `` Google Drive *(roughly `~65 hrs` L4 or `~19 hrs` A100 per 100 units)* | Full 4-stage multi-mode fine-tuning of **both** `4B` and `9B` + `RK3588` / `RK3576` RKLLM export |
| **Google AI Ultra 5x** | `` `$99.99/mo` `` | 5x Antigravity quota | `` `1,000` `` Colab compute units/mo + `` `20 TB` `` Drive + `` `$40` `` API credits | Heavy iteration across both `4B` & `9B`, full multi-make forum extraction batches |
| **Google AI Ultra 20x** | `` `$199.99/mo` `` | 20x Antigravity quota | `` `2,000` `` Colab compute units/mo + `` `30 TB` `` Drive + `` `$100` `` API credits | Power users & full shop multi-model experimentation |
| **Standalone Colab** *(no AI plan needed)* | `` `$9.99` `` PAYG / `` `$9.99/mo` `` Pro / `` `$49.99/mo` `` Pro+ | Standard free Antigravity | **Pay-As-You-Go:** `100` units (90-day expiry); **Pro:** `100` units/mo; **Pro+:** `600` units/mo + background execution | One-off weekend training or export run if you do not want a recurring Gemini plan |

### 5-Minute Setup Walkthrough

1. Sign into [antigravity.google](https://antigravity.google) with your **personal `@gmail.com` account** (or open [colab.research.google.com](https://colab.research.google.com) directly with the same account).
2. Clone this repository locally and generate your training/calibration JSONLs (see [../finetune/README.md](../finetune/README.md)), or stage your community extraction inputs with `stage_strategy_a.sh`.
3. Upload the staged folder to **Google Drive** under the same `@gmail.com` account.
4. Open the `.ipynb` notebook in [colab.research.google.com](https://colab.research.google.com), choose `Runtime -> Change runtime type -> GPU` (`L4`, `A100`, or `H100`; or `T4 + High-RAM` for the 9B T4 notebook), mount Drive when prompted, and run the cells top to bottom.

---

## 2. Complete Inventory of All 11 Files in `colab/`

This folder supports three distinct cloud workflows:

### A. Community Forum Extraction & Pre-Baked DTC Cards (No-NPU / Stock App Speedup)

| File | Role | Notes |
| --- | --- | --- |
| [`stage_strategy_a.sh`](stage_strategy_a.sh) | Local staging script (`STAGE_DIR`, default `cache/colab_upload_to_drive/inputs`) | Packages raw forum threads & config cleanly for upload to Google Drive |
| [`colab_worker.py`](colab_worker.py) | Standalone Colab GPU extraction worker with verification gates (`quote_in`, `numbers_in`, `year_ok`, `validate`, `sync_file_atomic`) | Extracts clean fix JSONLs while dropping hallucinated quotes/years |
| [`cyberdeck_colab_extract.ipynb`](cyberdeck_colab_extract.ipynb) | Colab notebook driving `colab_worker.py` across GPUs | Strategy A community extraction notebook |
| [`import_and_build_local.py`](import_and_build_local.py) | Local PC importer (`import_make`, `ensure_comm_indexes`, `run_tables`, `run_embed_and_merge`) | Imports Colab-extracted JSONLs into local `kb/<make>.db` and rebuilds indexes/embeddings |
| [`export_card_packets.py`](export_card_packets.py) | Exports Top-N models × Top-K real DTC evidence packets (`build_packet`, `fsm_sources`, `comm_forum_counts`) | Pre-gathers FSM + community evidence locally so Colab only has to bake summary cards |
| [`cyberdeck_colab_bake_cards.ipynb`](cyberdeck_colab_bake_cards.ipynb) | Parallel Colab notebook that bakes verified `top100_cards.jsonl` DTC summary cards | Speeds up cold lookups on handheld cyberdecks |
| [`import_baked_cards.py`](import_baked_cards.py) | Imports `top100_cards.jsonl` back into `kb/<make>.db` (`render_card`) | Merges baked cards locally with atomic DB updates |

### B. Multi-Stage Fine-Tuning Notebooks

| Notebook | Recommended Hardware | Target Models | What It Does |
| --- | --- | --- | --- |
| [`cyberdeck_colab_multistage_finetune.ipynb`](cyberdeck_colab_multistage_finetune.ipynb) *(Recommended)* | **A100 40/80GB** or **L4** (with Google Drive checkpoints) | `Qwen3-4B-Diag-Pro` (`Qwen/Qwen3-4B-Instruct-2507`) & `Qwen3.5-9B-Diag-Pro` (`Qwen/Qwen3.5-9B`) | Full 4-stage pipeline: **Stage 0 CPT -> Stage 1 All-Modes SFT v2 -> Stage 2 Live On-Policy DPO -> Stage 3 Model Soup** |
| [`cyberdeck_colab_finetune_rkllm.ipynb`](cyberdeck_colab_finetune_rkllm.ipynb) | **L4 / A100 / H100** | `4B` / `9B` BF16 LoRA | Simpler BF16 SFT + DPO notebook when you want fewer stages |
| [`cyberdeck_colab_finetune_t4_9b.ipynb`](cyberdeck_colab_finetune_t4_9b.ipynb) | **T4 + High-RAM** | `Qwen3.5-9B` | Memory-tuned 4-bit QLoRA recipe for free/entry T4 + High-RAM runtimes |

### C. Edge NPU Conversion (`RK3588` & `RK3576`)

| Notebook | Runtime Requirement | What It Does |
| --- | --- | --- |
| [`cyberdeck_colab_export_rkllm.ipynb`](cyberdeck_colab_export_rkllm.ipynb) | Colab Linux x86_64 + High-RAM (no GPU strictly required for static quant, CPU/RAM heavy) | Installs `rkllm-toolkit==1.3.1` in an isolated Python 3.11 `uv` venv and batch-exports merged HF weights into `.rkllm` models calibrated on `calibration_prompts_v2.json` |

---

## 3. Google Drive Folder Layout & Crash-Safe Resuming

Colab sessions can disconnect after long runs, and compute units continue ticking until the runtime disconnects. `cyberdeck_colab_multistage_finetune.ipynb` protects both your progress and your compute budget:

```text
MyDrive/cyberdeck_finetune/          # Configurable Drive workspace root
├── inputs/
│   ├── cpt_clean_automotive.jsonl.gz    # From finetune/build_clean_cpt_corpus.py
│   ├── sft_v2_train.jsonl               # From finetune/build_multimode_dataset.py
│   ├── sft_v2_eval.jsonl                # Holdout/eval split
│   ├── dpo_train.jsonl                  # Corrupted + base DPO seeds (if used)
│   └── calibration_prompts_v2.json      # 512-case 28-mode RKLLM calibration pack
└── runs/<model_slug>/
    ├── stage0_cpt/                      # Stage 0 LoRA + .COMPLETE marker
    ├── stage1_sft/                      # Stage 1 merged weights + .COMPLETE marker
    ├── stage2_opd_dpo/                  # 180 live probe rollouts + DPO LoRA + .COMPLETE
    └── stage3_soup_merged/              # Final 0.70 DPO + 0.30 SFT FP32-blended HF weights
```

**Built-in safeguards in the multistage notebook:**
- **`.COMPLETE` stage markers:** If Colab times out mid-run, re-running skips completed stages automatically and picks up at the next incomplete stage.
- **Clean Drive flushing & auto-unassign:** Calls `drive.flush_and_unmount()` so merged `safetensors` shards are never half-written to Drive, with optional `runtime.unassign()` at completion to stop spending Colab Compute Units immediately once the export/merge finishes.

---

## 4. Deep Walkthrough: `cyberdeck_colab_multistage_finetune.ipynb`

By default, the notebook sets:
```python
TARGETS_TO_RUN = ['qwen3-4b', 'qwen3.5-9b']
```
mapping `Qwen/Qwen3-4B-Instruct-2507` -> **`Qwen3-4B-Diag-Pro`** and `Qwen/Qwen3.5-9B` -> **`Qwen3.5-9B-Diag-Pro`**.

### Stage 0 — Continued Pretraining (CPT) with SFT Replay
- **Hyperparameters:** `r=64`, `lora_alpha=128`, `lr=2e-5`.
- **What happens:** Adapts base token statistics to real automotive repair terminology (`cpt_clean_automotive.jsonl.gz`) while mixing in SFT replay examples so the model does not lose instruction-following behavior before Stage 1 begins.

### Stage 1 — All-Modes SFT v2
- **Hyperparameters:** `r=32`, `lora_alpha=64`, `lr=5e-5`, `epochs=2`, `neftune_noise_alpha=5.0`, `completion_only_loss=True`, `MAX_LEN=4096`.
- **Architecture awareness:** `Qwen3.5-9B` uses hybrid linear attention (**DeltaNet**) layers alongside standard attention, so LoRA injection explicitly covers DeltaNet projection modules (`in_proj_qkv`, `in_proj_z`, `in_proj_b`, `in_proj_a`, `out_proj`) in addition to MLP projections — omitting those starves DeltaNet blocks of diagnostic adaptation.
- **`completion_only_loss=True` & `MAX_LEN=4096`:** Trains strictly on assistant tokens while fitting long `[R1]`..`[Rn]` RAG contexts and Suspects re-rank histories cleanly inside the edge NPU window.

### Stage 2 — Live On-Policy DPO (OPD + DPO)
- **Hyperparameters:** `r=16`, `lora_alpha=32`, `lr=1e-5`, `beta=0.1`.
- **Why on-policy matters:** Static offline DPO pairs only contrast *synthetic* corruptions against teacher answers. Stage 2 first runs **180 live probe rollouts** from the actual Stage 1 student model across all workflow & chat modes (`suspects*`, `field_brief`, `customer_summary`, `brainstorm_*`, `debate`, `wildcard`, `verdict_handoff`, etc.) and grades them using the repo's deterministic verifiers (`app/faithfulness.py`, `app/wildcard_check.py`, `app/workflow.py`).
- Any live rollout that drops a citation, invents an ungrounded spec, leaks `$` pricing in a Customer Summary, or breaks card format becomes the **actual on-policy rejected response** paired directly against the verified `chosen` response!

### Stage 3 — Model Soup (`0.70` DPO + `0.30` SFT)
- **What happens:** Aggressive DPO alignment can slightly curb open-ended recall or make responses terse on borderline cases. Stage 3 merges the Stage 2 DPO weights (`0.70`) and Stage 1 SFT weights (`0.30`) **shard by shard with FP32 accumulation** on CPU/RAM before saving BF16 `safetensors` shards.
- **Result:** Retains DPO's strict citation faithfulness and format compliance while restoring SFT's smooth diagnostic prose and multi-angle breadth.

---

## 5. Exporting to RKLLM v1.3.1 & Choosing `4B` vs `9B` (`RK3588` vs `RK3576`)

Once `stage3_soup_merged/` is on Google Drive, run [`cyberdeck_colab_export_rkllm.ipynb`](cyberdeck_colab_export_rkllm.ipynb):
- Installs **`rkllm-toolkit==1.3.1`** inside an isolated Python 3.11 `uv` virtual environment (keeping Colab's system Python dependencies clean).
- Configures `max_context=4096` and calibrates quantization scales using `calibration_prompts_v2.json` (all 512 stratified 28-mode prompts built by [../finetune/README.md](../finetune/README.md)).

### Which Model & SoC Target Should You Export?

| Deck Hardware | Recommended Quantization | Best Model Choice | Practical Role in the Shop |
| --- | --- | --- | --- |
| **RK3588** *(16 GB RAM, e.g., Orange Pi 5 / Radxa Rock 5)* | `w8a8_g128` or `w8a8` with `normal` optimization | **Both `Qwen3-4B-Diag-Pro` and `Qwen3.5-9B-Diag-Pro`** | Use `4B` for snappy Brainstorm/Quick Chat and `9B` when you want heavier deep reasoning on Suspects/Debate offline |
| **RK3576** *(8 GB compact deck)* | `w4a16_g128` with `grq` quantization | **`Qwen3-4B-Diag-Pro`** | Fits comfortably alongside OS, PySide6 UI, SQLite/vector DBs, and audio/Whisper without swapping |

**Why train both `4B` and `9B`?** Training them back-to-back from the same validated Stage 0–3 Drive folder only adds modest compute units, gives `RK3576` (8 GB) and `RK3588` (16 GB) decks an optimal binary from one dataset build, and lets `RK3588` decks pair `4B` (fast chat) with `9B` (deep suspects) cleanly.

---

## Related Docs

- [../finetune/README.md](../finetune/README.md) — Building CPT corpora, all 9 SFT packs, Qwen4 teacher config, and `calibration_prompts_v2.json`
- [../docs/FINETUNING_PIPELINE.md](../docs/FINETUNING_PIPELINE.md) — High-level mode routing and multi-stage architecture
- [../docs/BENCHMARK_RESULTS.md](../docs/BENCHMARK_RESULTS.md) & [../docs/BENCHMARK_QWEN4.md](../docs/BENCHMARK_QWEN4.md) — Hardware & latency benchmarks
- [../docs/COMMUNITY_DATA.md](../docs/COMMUNITY_DATA.md) — How community forum DBs complement FSM manuals
