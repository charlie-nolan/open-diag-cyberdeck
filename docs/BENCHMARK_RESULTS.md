# Fine-tuning results, v1 (multi-make holdout)

> **v2 results:** see [BENCHMARK_V2_HOLDOUT.md](BENCHMARK_V2_HOLDOUT.md) (140 held-out repairs, 2026-12-10).

> **v1 snapshot note:** These are the initial **v1** results (`qwen3.6` teacher, ~1,000 examples, pre-v2-OPD). The **v2** pipeline in [FINETUNING_PIPELINE.md](FINETUNING_PIPELINE.md) switches the teacher to **`Qwen4-35B-A3B` (`--thinking`)**, enforces zero-leakage thread-ID holdouts (`--holdout-threads`), gates confirmed Suspects outcomes (`gt_fix_hit`), adds `missed_gt_fix` rejection to Stage 2 DPO, and targets a 4-way on-deck `.rkllm` (`W8A8_G128`) fix-rank evaluation (`stock 4B` ± RAG vs. `v2 4B` ± RAG) on `100+` held-out cases.

These are the first results from the fine-tuning pipeline in [FINETUNING_PIPELINE.md](FINETUNING_PIPELINE.md). A stock
Qwen3-4B was compared with two fine-tuned versions of it on 35 held-out cases from 21 makes: 18 Final Diagnosis
cases, 7 "ruled-out trap" cases and 10 Brainstorm chats. None of the held-out cars were in the training data.

Read the limits at the end before the numbers. The short version: the fine-tuned models clearly follow the app's
grounding rules better, but the main score is the same check the training data was filtered by, and I'm the only
person who has graded any of it.

![Scorecard for models A, B and C](benchmarks/benchmark_abc_scorecard.png)

## What was compared

| Label | Model | Where it was trained | Training |
|---|---|---|---|
| A | `Qwen/Qwen3-4B-Instruct-2507`, stock | not trained | none |
| B | `Qwen3-4B-Diag`, v1 SFT + DPO | RTX 3070 8 GB, about 121 min (79 SFT + 42 DPO) | 4-bit QLoRA, rank 32 SFT / 16 DPO |
| C | `Qwen3-4B-Diag-BF16`, v1 SFT + DPO | Colab A100 80 GB, about 34 min (25 SFT + 9 DPO) | BF16 LoRA, rank 64 SFT / 32 DPO |
| D | `Qwen3.5-9B-Diag-BF16`, v1 SFT + DPO | Colab A100 80 GB, about 46 min (34 SFT + 11 DPO) | BF16 LoRA, rank 64 SFT / 32 DPO; training curve only, not scored |

A, B and C were all run the same way for scoring: 4-bit NF4, greedy decoding, thinking off. The training set was
about 1,000 examples.

## Rule checks

Each answer was run through the app's own checks: `faithfulness.check` (numbers and specs must appear in the
evidence), `answer_check`, the expected format, and a length limit. An answer passes only if it clears all of them.

![Rule checks and judge results](benchmarks/benchmark_abc_gates_and_judge.png)

| Model | All 35 | Diagnosis + traps (25) | Diagnosis (18) | Traps (7) | Chat (10) | Avg words, deep answers | Why answers failed |
|---|---|---|---|---|---|---|---|
| A: stock | 18 (51%) | 10 (40%) | 7 (39%) | 3 (43%) | 8 (80%) | 231 | faithfulness 17 |
| B: 3070 QLoRA | 32 (91%) | 22 (88%) | 17 (94%) | 5 (71%) | 10 (100%) | 404 | faithfulness 3 |
| C: A100 BF16 | 30 (86%) | 20 (80%) | 14 (78%) | 6 (86%) | 10 (100%) | 358 | faithfulness 4, missing field 1 |

The stock model wrote numbers that weren't in the evidence (pressures, resistances, temperatures) in 17 of 35
answers. The fine-tuned models did it in 3 (B) and 4 (C).

## Blind pairwise judges

Each pair of answers was shown to a judge model with the full prompt (8,192 tokens, nothing cut) in a random order.

| Judge | Matchup | Left wins | Right wins | Ties |
|---|---|---|---|---|
| `qwen3.6:35b-a3b-q4_K_M` | B vs A | 21 | 14 | 0 |
| `qwen3.6:35b-a3b-q4_K_M` | C vs A | 25 | 10 | 0 |
| `qwen3.6:35b-a3b-q4_K_M` | B vs C | 26 | 9 | 0 |
| `gemma4:12b` | B vs C | 10 | 7 | 18 |

The main judge is the same model that wrote the training answers (the default teacher in
`finetune/build_diag_dataset.py`), so it may favour answers that sound like its own. Gemma, a different model family,
only judged B against C.

## QLoRA vs BF16

Both fine-tunes beat the stock model. The 4-bit QLoRA run (B) scored a little better than the BF16 run (C) when both
were run in 4-bit: 32 vs 30 on the rule checks, 26-9 with the Qwen judge and 10-7 with Gemma. C did better on the trap
cases (6 vs 5 of 7) and gave shorter chat answers. Two possible reasons, neither tested on its own:

- QLoRA trains through the 4-bit weights, so it loses less when the model is later run in 4-bit.
- Rank 64 on about 1,000 examples may be more capacity than the data supports. C's training loss went lower (0.678 vs
  0.766) but its long diagnosis answers were less consistent (14 vs 17 of 18).

This is why the v2 pipeline adds more data, Stage 0 pretraining and a lower learning rate.

## Training curves

![Training loss curves](benchmarks/benchmark_training_curves.png)

- The 9B model started where the 4B finished: 0.776 SFT loss at step 10. It got down to 0.472 SFT loss, and the DPO
  loss went to 0.0002, in 46 minutes on an A100. A DPO loss that close to zero usually means the pairs were easy to
  tell apart, not that the model is done learning.
- A Colab problem found on the way: shutting the runtime down right after copying to Google Drive ended the VM
  before Drive finished writing, which left the 18 GB 9B checkpoint missing all its weight files. The notebooks now
  call `drive.flush_and_unmount()` before `runtime.unassign()` and check that the weight files are over 100 MB.

## Estimated deck speed (simulated, not measured)

These times were not measured on a board. They are token counts from the Qwen3 tokenizer on the last held-out
question of each kind, multiplied by assumed NPU speeds: 38 tokens/s prefill and 6.8 tokens/s output for an RK3588
`w8a8_g128` 4B model, and 52 / 12.5 for an RK3576 `w4a16_g128` model. I don't own an RK3576.

**Measured since (2026-12-14):** on the deck, with the app closed (`tools/rkllm_bench.py`), a fine-tuned 4B
`W8A8_G128` generates about **3.1 tokens/s**, less than half the 6.8 assumed here, and the fine-tuned 1.7B about
6.7 tokens/s. The simulated RK3588 times below are too optimistic for the 4B.

![Simulated NPU time per answer](benchmarks/benchmark_op5_npu_speed.png)

| Model | Last chat answer | Last diagnosis (stock: 3 passes, fine-tuned: 1) |
|---|---|---|
| A: stock | 192 tokens, about 41 s RK3588 / 25 s RK3576 | 401 tokens over 3 passes, about 127 s / 77 s |
| B: 3070 QLoRA | 149 tokens, about 35 s / 21 s | 472 tokens in 1 pass, about 83 s / 48 s |
| C: A100 BF16 | 102 tokens, about 28 s / 17 s | 462 tokens in 1 pass, about 82 s / 47 s |

The saving comes from the fine-tuned models answering Final Diagnosis in one pass, where the stock model needs the
three-step `verdict_steps` flow.

## Limits

- The rule checks that score the models are the same checks used to filter the training data and pick the DPO
  pairs. Part of the jump from 51% to 91% is the model learning to pass those checks, which is not the same as
  diagnosing better.
- 35 cases is small. A difference of two or three cases is noise.
- None of these scores check whether the diagnosis was right. The rule checks look at grounding and format, and the
  judges compare two answers with each other, not with the fix that actually worked.
- One human grader (me), and the main judge model is also the teacher.
- What would make this stronger: a second, blind grader; scoring on owner-confirmed fixes (fix rank, as in
  [BENCHMARK_QWEN4.md](BENCHMARK_QWEN4.md)) rather than the rule checks, keeping in mind that an owner's reported
  fix is noisy too (owners sometimes credit the last part they changed); and timing a fine-tuned model on the deck.

## Converting checkpoints in Colab

[colab/cyberdeck_colab_export_rkllm.ipynb](../colab/cyberdeck_colab_export_rkllm.ipynb) turns merged Hugging Face
checkpoints into `.rkllm` files without slow CPU calibration on a desktop:

- It sets up a Python 3.11 environment with `uv`, since Rockchip's wheel is built for 3.11 and Colab runs 3.13.
- It installs `rkllm-toolkit` 1.3.1, the version that matches the deck's `librkllmrt.so`.
- It targets the RK3588 with `w8a8_g128` or `w8a8` by default (`TARGET_PLATFORM = 'RK3576'` switches to
  `w4a16_g128`), calibrates with 32 prompts rendered through the model's chat template, runs on the Colab GPU (or on a
  high-RAM CPU runtime with at least 58 GB for the 9B), and calls `drive.flush_and_unmount()` before shutting down.
