# Fine-tuning results, v2 (140 held-out repairs, 2026-12-10)

This page scores the v2 fine-tune of Qwen3-4B against the stock model and the two v1 tunes on 140 real repairs that
were locked away before training. It follows [BENCHMARK_RESULTS.md](BENCHMARK_RESULTS.md) (v1) and the v2 pipeline in
[FINETUNING_PIPELINE.md](FINETUNING_PIPELINE.md).

**Short version.**

- With the app's evidence in the prompt, every 4B finds the owner's fix about equally often: 71-81% in the top 3.
  The differences are inside the noise for 110 cases.
- **v2 never states a number it wasn't given.** Across 140 answers, the stock 4B wrote 273 specs, torques, prices,
  labor times and part numbers that no supplied page backs up. v2 wrote none.
- Without evidence (the model alone), the tunes rank the right fix first about twice as often as stock: 31-36 against 18.
  The domain knowledge from CPT and SFT is real.
- The DPO stage barely changed the weights (0.37% of them), so SFT-only, DPO-only and the 70/30 Soup score the same.
  DPO needs a proper retrain before blend ratios mean anything.
- The Soup is now the deck's 4B, converted to RKLLM `W8A8_G128` for the RK3588 NPU. It hasn't been scored on the
  deck yet.

![Owner's fix in the top 3](benchmarks/v2_top3_with_evidence.png)

## The models

| Label | What it is | Training |
|---|---|---|
| Stock Qwen3-4B | `Qwen/Qwen3-4B-Instruct-2507` | none |
| v1 QLoRA (3070) | v1 SFT + DPO | 4-bit QLoRA r32 on an RTX 3070 |
| v1 BF16 (Colab) | v1 SFT + DPO | BF16 LoRA r64 on a Colab A100 |
| v2 SFT only | `Qwen3-4B-Diag-Pro_Stage1_SFT` | CPT, then SFT (Qwen4-35B teacher) |
| v2 DPO only | `Qwen3-4B-Diag-Pro_Stage2_DPO` | the SFT model, then DPO (LoRA r16, lr 1e-5, 1 epoch, beta 0.1) |
| **v2 Soup (shipped)** | `Qwen3-4B-Diag-Pro_Stage3_Soup` | 0.7 x DPO + 0.3 x SFT, weight average |

## How the test works

- **Cases.** 140 forum threads where the owner confirmed what fixed the car, from many makes and model years. They
  are listed in `holdout_threads.json` and were removed from CPT, SFT, DPO and calibration data before training
  (`--holdout-threads`). The case's own thread is also hidden from every lookup at test time.
- **Prompt.** The same FIND SUSPECTS request the app's SUSPECTS screen sends. The *with evidence* arm includes what
  the app retrieves for that car: manual pages, owner tests from other threads, cross-car data and the DATA CHECK
  block. The *no evidence* arm sends only the symptoms, codes and car.
- **Running.** Every 4B was a GGUF `Q8_0` on llama.cpp (RTX 3070), at temperature 0 with 1,300 new tokens, the
  deck's cap.
- **Score.** The rank (1, 2 or 3) of the owner's confirmed fix in the model's top three suspects, or "not listed".
  A local grader (gemma4:12b) scored all six models. A blind hand grade (answers shuffled and unlabelled) of four of
  them agreed with it on 91-95% of hit/miss calls.
- **Long shots.** 30 of the 140 fixes can't be reached from the symptoms (for example an infotainment reset, or a
  gas cap that cleared an unrelated code). Top-3 rates use the other 110 "fair" cases. The rank chart below includes
  all 140.

## Where the fix landed

![Rank of the owner's fix](benchmarks/v2_fix_rank.png)

The tuned models put the fix at #1 slightly more often than stock (41-43 against 40) and list it slightly less often
overall. On 140 cases that trade is noise. Ranking is the weak spot for every model: about 77% of fair cases are in
the top 3, but only about 30% of all cases at #1.

## What the tune learned without help

![Fix ranked #1 with and without evidence](benchmarks/v2_first_with_without_evidence.png)

With the evidence removed, stock's #1 count falls from 40 to 18. The v2 Soup keeps 36, the best of the six. This
arm shows what the model knows on its own, which matters when the deck runs offline with a thin make database.

## Invented numbers

![Unsourced numbers](benchmarks/v2_unsourced_numbers.png)

`app/faithfulness.py` checks every spec, torque, price, labor time and part number in an answer against the pages the
model was given. Stock fails in 104 of its 140 answers. v1 cut that to 18-24. v2 is at zero, with one slip from
SFT-only. This was the main goal of the v2 dataset filtering (`faithfulness.check` on every SFT target, plus
rejected answers in DPO), and it holds on cars the model never saw.

## Cost per answer

![Time per answer and cut-offs](benchmarks/v2_time_and_cutoffs.png)

Stock writes the longest answers. It hit the 1,300-token cap on 49 of 140, so a third of its lists were cut short.
The tunes run 12-15 s per answer on the PC at Q8. On the deck that time scales with NPU decode speed, measured since at about 3.1 tokens/s for a fine-tuned 4B ([BLEND_SWEEP_V3.md](BLEND_SWEEP_V3.md#speed)); see also the simulated
[speed chart](benchmarks/benchmark_op5_npu_speed.png).

## Why SFT, DPO and Soup tie

![Share of weights changed by each stage](benchmarks/v2_stage_weight_change.png)

Comparing the four checkpoints element by element (4.02 B bf16 values):

- CPT to SFT: 58.5% of the values changed. SFT trained.
- SFT to DPO: 0.37% changed, with a mean absolute change of about 1e-9.
- The Soup equals 0.7 x DPO + 0.3 x SFT exactly.

The DPO adapter was small (r16) and slow (lr 1e-5, 1 epoch), and it was merged into bf16 weights. bf16 has about three
significant digits, so most of DPO's updates were smaller than one bf16 step and rounded back to the SFT value. Q8 and
W8A8 quantization then remove most of what was left. A 0/30/50/70/100% blend sweep on these weights would test five
copies of one model.

**For the next run:**

1. Make DPO move the model: LoRA r32-64 at lr ~5e-5 for 2 epochs, or full-parameter DPO at 5e-6 to 2e-5.
2. After merging, check the share of changed values and stop the run if it is near zero. Merge in fp32 and compare
   before casting to bf16.
3. Aim the pairs at what this test found weak:
   - ranking the confirmed fix #1-2;
   - keeping causes that a DTC card or an owner test named;
   - never merging two parts into one suspect;
   - keeping the zero-invented-numbers behaviour.
4. Pick the blend on a separate dev split. These 140 stay a final score only.

## Blind grade on the v1 set

![Blind grade, 35-case A/B/C set](benchmarks/v2_abc_blind.png)

On the 35-case set from the v1 page (Final Diagnosis, ruled-out traps and chat), graded blind:

- Both v1 tunes score 86%, v2 69% and stock 59%.
- v2 is the best at chat. It loses points on multi-issue verdicts: it reports one issue where the case had two, or
  says "needs more data" where a good guess existed.
- That set uses the older Final Diagnosis format, which v2's data de-emphasized in favour of SUSPECTS.

The automatic pairwise judge (gemma4:12b) preferred stock on this set, which the blind grade didn't support. Use it only
for narrow yes/no checks like the hit/miss above, not for picking the better answer.

## Larger model check (10 cases only)

Qwen4-35B-A3B (Q4, thinking on at low effort, the Home-mode PC model) was run on the first 10 cases:

- With evidence it found 5 of 10, against 7 for v2.
- Three of its misses were thinking overruns that produced no answer. On the 7 it answered, it found 5, the same as v2.
- It invented no numbers, and it took 54-281 s per answer against 11-17 s.

Ten cases decide nothing. They show the deck's 4B is not far behind for this task.

## Limits

- **Sample size.** 140 cases, 110 fair. Differences of about 6 cases or fewer in the top-3 chart are not meaningful.
- **Grading.** Ranks come from one automatic grader, spot-checked by one blind hand grade. Part names are matched by
  meaning ("coil pack" = "ignition coil"), which takes judgment.
- **Hardware.** Everything was scored on the PC at Q8. The shipped deck file is RKLLM `W8A8_G128`, so results on the
  NPU may differ slightly. A deck rerun is still to do.
- **The 9B.** Not trained yet. It will get this same test.

## Reproducing the charts

```sh
pip install matplotlib
python tools/holdout_charts.py docs/benchmarks/holdout_v2.json --out docs/benchmarks
```

`docs/benchmarks/holdout_v2.json` holds every number on this page. The per-case answers and the test harness stay in
the private tree, because the prompts quote manual pages.
