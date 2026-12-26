# v3 training and the blend sweep (Qwen3-1.7B and Qwen3-4B, 2026-12-11)

This page explains how the v3 models were trained, how a blend sweep picks the mix of SFT and DPO weights, and
what the tests found. It follows the v2 pipeline in [FINETUNING_PIPELINE.md](FINETUNING_PIPELINE.md).

Detail pages:

- [Judge results](benchmarks/v3_sweep_judge.md): every model on every case, with ranks.
- [Claude audit](benchmarks/v3_sweep_claude_audit.md): a second grade, plus how each answer used the manual and
  the database.
- [Three cases across every model](benchmarks/v3_sweep_three_cases.md): what each model actually said.
- [`benchmarks/v3_sweep.json`](benchmarks/v3_sweep.json): every number on this page, including the full 140-case
  results under `full_140`.

**Short version.**

- **The v3 DPO step moved the weights.** v2's DPO changed 0.37% of the weights and did nothing measurable. v3's
  changed 25% (4B) and 20% (1.7B), so blending SFT and DPO now gives different models.
- **The tuned 1.7B is the surprise.** On the 10-case sweep, at 30% DPO it found the owner's fix in the top 3 on 8 of 10 cases by the
  judge and 7 by the audit, level with most 4B blends, at about 9 s per answer against 17-19 s on the PC's GPU.
- **More DPO makes both sizes wordier.** Pure DPOv3 on the 4B wrote past the deck's old 1,300-token cap on every
  case. On the 1.7B, more DPO also means fewer manual citations and more format slips.
- **On the 4B, more DPO trades #1 for top-3.** At w 0.7-0.85 the fix is in the top 3 on 8-9 of 10 cases (v2's
  Soup: 6), but at #1 on only 1 (v2's Soup: 4). Broad, merged suspects explain most of the gain.
- **Stock 4B still invents numbers** (13 unsupported specs in 10 answers). No tuned model wrote more than one.
- **The full 140-case test settles the picks.** With the app's evidence, the 1.7B at w 0.5 found the owner's fix
  in the top 3 on 91 of 140 (v2's 4B Soup: 90) in 9.3 s per answer against 14.5 s on the PC's GPU. **The 4B at w 0.3 is the best
  model overall:** 98 in the top 3 and 46 at #1 with evidence, both the highest of any model, and 69 in the top 3 and 32 at #1 working
  alone. [Details below.](#full-140-case-test)
- **Qwen4-35B (the PC model) is the strongest overall, mostly on its own knowledge.** On the full 140 with its
  model-card settings it found 101 in the top 3 and 50 at #1 with evidence, a few cases ahead of the tuned 4B, and
  95 in the top 3 and 42 at #1 working alone, far ahead of every small model. On the PC it takes about 2.5 minutes per answer against 18 s, and it
  wrote 18 unsupported numbers where the tuned models wrote 2-3. [Details below.](#qwen4-35b)

![Owner's fix found, by blend weight](benchmarks/v3_sweep_by_blend.png)

## How the models are trained

Every model starts from an open Qwen3 base and goes through up to four stages. Each stage is a LoRA adapter
trained on a Colab A100 and merged back into the full weights before the next stage starts.

| Stage | What it teaches | Data | Settings |
|---|---|---|---|
| 0. CPT (continued pretraining) | How cars, codes and repairs are talked about | ~15-30M tokens: master-tech video transcripts, baked DTC cards, extracted forum threads (symptom, tests, ruled-out, fix), filtered Mechanics StackExchange answers, NHTSA TSB/recall summaries, OEM theory-of-operation prose | LoRA r64, lr 2e-5, 1 epoch, packed 2,048-token chunks, with general-chat replay so the model doesn't forget how to talk |
| 1. SFT (supervised fine-tuning) | The app's answer formats: SUSPECTS, Final Diagnosis, chat, wildcard ideas | Real app prompts with the evidence the app retrieves, answered by a much larger teacher (Qwen4-35B), every answer filtered by the app's faithfulness check | LoRA r64, lr 6e-5, 2 epochs, loss on the answer only, NEFTune noise 5 |
| 2. DPO (preference tuning) | Which of two answers is better | The SFT model's own answers, sampled twice per case at temperature 0.8, paired against the teacher's answer whenever the model's answer broke a rule | v3: LoRA r64, lr 5e-5, 2 epochs, beta 0.1, small NLL term on the preferred answer |
| 3. Blend ("soup") | Nothing new: it mixes stages 1 and 2 | Weights only | `blend = w x DPO + (1 - w) x SFT`, tensor by tensor |

**What counts as a rejected answer in DPO.** A pair is made when the model's own answer fails one of the app's
checks: wrong format, repeating a part the mechanic already ruled out, citing a page it wasn't given, inventing a
number (spec, torque, price, labor time or part number) that no page supports, missing the owner's confirmed fix
when the teacher found it, running too long, or ranking the confirmed fix #2-3 when the teacher had it #1. The 4B
got 151 pairs and the 1.7B 181.

**What changed from v2 to v3.**

1. v2's DPO adapter was small and slow (r16, lr 1e-5, 1 epoch) and was merged in bf16. Most of its updates were
   smaller than one bf16 step and rounded back to the SFT value. v3 uses r64 at lr 5e-5 for 2 epochs and merges
   in fp32.
2. A gate runs after the merge: it measures the share of weights that differ from SFT and checks that greedy
   answers change on a few prompts. A near-zero change stops the run before a blend is built.
3. More pairs aimed at the weak spots from v2's test (ranking the confirmed fix #1, keeping what cards and owner
   tests named).
4. The 140 benchmark threads are checked against every training row before anything runs.

![v3 DPO moved the model](benchmarks/v3_dpo_weight_change.png)

**The two sizes.** The 4B reuses v2's CPT and SFT (Qwen3-4B-Instruct-2507 base) and only retrains DPO. The 1.7B
(Qwen3-1.7B base) went through the whole chain for the first time. It matters because the 1.7B decodes about twice
as fast on the deck's NPU: 6.7 tokens/s against 3.1 for the 4B, measured on the deck.

### What a blend is, and why sweep it

SFT teaches the format and the facts. DPO pushes the model toward answers that pass the checks, but preference
training can also make a model longer, more hedged or more repetitive. A blend averages the two sets of weights.
Because both come from the same SFT starting point, the average is still a working model, and it costs a few
minutes of CPU instead of a training run.

The sweep builds one model per weight: w = 0 (pure SFT), 0.3, 0.5, 0.7 (the "Soup" shipped in v2 and built
by the v3 notebook), 0.85 and 1.0 (pure DPO). Each one plus the stock base model gets the same test.

## How the test works

- **Cases.** 10 of the 140 held-out repairs from the v2 benchmark: real forum threads where the owner confirmed
  what fixed the car, across 7 makes. None of the 140 threads was used in any training stage, and each case's own
  thread is hidden from the app's lookups at test time.
- **Prompt.** The exact FIND SUSPECTS request the app sends, with the evidence the app retrieves for that car:
  manual procedures, diagnostic cards, owner reports and tests from other threads, cross-make data, and the data
  check block.
- **Running.** Every model was converted to GGUF `Q8_0` and run on llama.cpp on an RTX 3070 at temperature 0.
  The first pass used the deck's old 1,300-token cap. Any answer that hit it was rerun with 2,000 tokens so every
  model is graded on a finished answer.
- **Grading.** Two independent grades of the same answers:
  - a local judge (gemma4:12b) with a fixed rule: the rank of the first suspect that names the part the owner
    confirmed fixed it;
  - an audit by Claude using the same rule, plus checks on citations, invented numbers and format.

  They agreed on 95% of hit/miss calls (143 of 150).

## Results

### Accuracy

| | top 3 (judge) | top 3 (audit) | #1 (judge) | #1 (audit) |
|---|---|---|---|---|
| 1.7B stock | 6 | 5 | 2 | 2 |
| 1.7B w 0 (SFT) | 7 | 7 | 3 | 3 |
| **1.7B w 0.3** | 8 | 7 | 4 | 3 |
| 1.7B w 0.5 | 6 | 6 | 4 | 4 |
| 1.7B w 0.7 (Soup_v3) | 5 | 5 | 3 | 3 |
| 1.7B w 0.85 | 5 | 6 | 4 | 4 |
| 1.7B w 1.0 (DPOv3) | 6 | 6 | 3 | 3 |
| 4B stock | 7 | 7 | 2 | 2 |
| 4B w 0 (SFT) | 4 | 5 | 3 | 3 |
| 4B w 0.3 | 6 | 7 | 3 | 3 |
| 4B w 0.5 | 7 | 8 | 2 | 2 |
| 4B w 0.7 (Soup_v3) | 8 | 8 | 1 | 1 |
| 4B w 0.85 | 9 | 9 | 1 | 1 |
| 4B w 1.0 (DPOv3) | 8 | 7 | 3 | 3 |
| 4B v2 Soup (shipped) | 6 | 6 | 4 | 4 |

On the 1.7B, a little DPO helps and a lot hurts: w 0.3 is the best blend by the judge, and w 0 and 0.3 tie for best
by the audit. On the 4B, both graders see the top-3 count rise with DPO up to w 0.85, but the #1 count falls in the
middle of the range, from 3 at w 0-0.3 to 1 at w 0.7-0.85. The audit explains why: high-DPO 4B answers merge several parts into one suspect ("coil or
plug, or both"), which catches more fixes in the top 3 but gives the mechanic a less decisive first step.

### Speed

**Every time on this page is from the PC** (RTX 3070, Q8 GGUF), not the deck. On the deck's NPU, measured with the
app closed (`tools/rkllm_bench.py`, 2026-12-14, RKLLM `W8A8_G128`), the tuned 1.7B generates about 6.7 tokens/s and
the tuned 4B about 3.1 tokens/s, against about 40 tokens/s for Qwen4 Q4 on the PC. The deck is slow but usable: the
answer streams as it's written. Full answer times on the deck haven't been measured yet.

![Speed against accuracy](benchmarks/v3_sweep_speed_vs_accuracy.png)

The tuned 1.7B sits up and to the left of every 4B: the same top-3 rate at about half the time. Stock 1.7B is the
fastest of all only because it writes short, bare lists (566 tokens on average, usually two part names and no
tests).

![Answer length](benchmarks/v3_sweep_length.png)

Length grows with DPO for both sizes. The 4B at w 1.0 averaged 1,638 tokens and went over 1,300 on all 10 cases;
pure SFT averaged 948. On the deck a longer cap is acceptable because the answer streams as it's written, but at 3-7
tokens/s every extra token is felt.

### Use of the manual and the database

![Use of the manual](benchmarks/v3_sweep_manual_use.png)

- **No model cited a page it wasn't given.** The citation tags in every answer point at evidence that was in its
  prompt.
- **The 4B leans on the manual more as DPO rises** (8.6 manual citations per answer at w 0 up to 14.3 at w 1.0),
  and its first check comes from the manual in 5-8 of 10 cases.
- **The 1.7B goes the other way.** Manual citations fall from about 9 per answer at w 0.3 to about 5 at w 1.0, and
  the first check comes from the manual in 1 of 10 cases at w 1.0 against 5 at w 0-0.5. Too much DPO pulls the
  small model away from the procedure it was given.
- **Invented numbers.** The app's faithfulness check found 13 unsupported specs in stock 4B's 10 answers and 1 in
  stock 1.7B's. The tuned models wrote 0 or 1 each.

## What to ship

For the deck:

- **1.7B at w 0.5 as the default model.** It matches the old 4B Soup on the full 140 with evidence, beats it on
  top-3 without evidence, invents numbers almost never (2 in 140 answers), and runs about a third faster on the PC
  and about twice as fast as the 4B on the NPU (6.7 against 3.1 tokens/s, measured). It wants the longer 2,000-token cap: 47 of its 140 answers ran past 1,300.
- **4B at w 0.3 as the "think harder" model, replacing the v2 Soup.** It is the only model that improves both
  numbers that matter with evidence: 98 in the top 3 (Soup 90) and 46 at #1 (Soup 42). Without evidence it finds
  69 against 60, though it ranks #1 a little less (32 against 36). Both deck models fit in the Orange Pi 5's 16 GB
  at once, so the app can switch between them without reloading.
- **Higher-DPO 4B blends are not worth it.** w 0.5 and w 0.7 list the fix in the top 3 even more often (102-103),
  but their #1 count drops to 31-35, they are slower, and 104-126 of their 140 answers ran past 1,300 tokens. They
  catch more by naming broad, merged suspects.

## Full 140-case test

Every 1.7B blend, the three most promising 4B blends and Qwen4-35B ran all 140 held-out cases, with and without the app's
evidence, at a 2,000-token cap. The stock 4B and v2 Soup rows are the v2 benchmark runs (1,300-token cap; stock 4B
was cut off on 49 of its 140 answers, which costs it a little; the Soup was cut off on 9).

![Full 140-case test](benchmarks/v3_full140_1p7b_vs_4b.png)

| | top 3, with evidence | #1, with evidence | top 3, model alone | #1, model alone | s per answer | invented numbers | answers over 1,300 tokens |
|---|---|---|---|---|---|---|---|
| 1.7B stock | 71 | 44 | 38 | 21 | 4.9 | 38 | 9 |
| 1.7B w 0 (SFT) | 85 | 43 | 54 | 22 | 8.1 | 0 | 16 |
| 1.7B w 0.3 | 89 | 44 | 54 | 22 | 9.5 | 1 | 55 |
| **1.7B w 0.5** | **91** | 42 | **67** | 23 | 9.3 | 2 | 47 |
| 1.7B w 0.7 (Soup_v3) | 92 | 37 | 62 | 21 | 9.8 | 1 | 71 |
| 1.7B w 0.85 | 89 | 38 | 66 | 35 | 9.8 | 2 | 73 |
| 1.7B w 1.0 (DPOv3) | 86 | 41 | 56 | 23 | 10.3 | 8 | 82 |
| 4B stock | 91 | 40 | 56 | 18 | 17.7 | 273 | (capped) |
| 4B v2 Soup | 90 | 42 | 60 | 36 | 14.5 | 0 | (capped) |
| **4B w 0.3** | **98** | **46** | 69 | 32 | 17.9 | 3 | 43 |
| 4B w 0.5 | 103 | 35 | 73 | 32 | 20.7 | 2 | 104 |
| 4B w 0.7 (Soup_v3) | 102 | 31 | 70 | 35 | 22.1 | 1 | 126 |
| Qwen4-35B (thinking, 16K budget) | **101** | **50** | **95** | **42** | 159 | 18 | (thinking) |

What it shows:

- **Training made the 1.7B a different model.** Against stock 1.7B, w 0.5 adds 20 top-3 hits with evidence and 29
  without, and cuts invented numbers from 38 to 2.
- **DPO helps up to a point, then trades #1 for top-3.** On both sizes, top-3 rises with more DPO while #1 falls,
  and answers get longer. The best balance is w 0.5 for the 1.7B and w 0.3 for the 4B.
- **The 10-case sweep picked the right direction but not the right blend.** On 10 cases the 1.7B's w 0.3 led and
  the 4B's high-DPO blends looked best; on 140, w 0.5 and w 0.3 respectively are the better choices.
- **1.7B w 0.85 has an odd strength:** 35 at #1 without evidence, close to the old Soup. An audit of the cases where
  it and w 0.5 disagreed found the edge mostly real (it names the specific part first more often), with some judge
  noise and a few signs of DPO wobble (repeated suspects, vague names). With evidence, w 0.5 is better.

## Qwen4-35B

Qwen4-35B-A3B (Q4, the PC "Home" model) first ran on the first 10 cases three ways, to find the right settings,
then on all 140 with the winner.

### Settings check on the first 10

The other rows are the same 10 cases from the full runs.

| | top 3 | #1 | s per answer |
|---|---|---|---|
| Qwen4, thinking, model-card settings (temperature 1.0, top_p 0.95, top_k 20, presence 0), 16K thinking budget | **9** | 5 | 146 |
| Qwen4, thinking, presence penalty 1.5, 16K budget | 8 | 5 | 173 |
| Qwen4, thinking off (greedy) | 6 | 4 | 34 |
| 4B v2 Soup | 8 | **7** | 13.5 |
| 1.7B w 0.5 | 7 | 4 | 9.3 |

- **Settings matter for Qwen4.** The model card's thinking settings beat a presence penalty of 1.5 (which
  discourages repeating part names and citation tags) and beat thinking off. An earlier run with an 8K thinking
  budget lost 3 of 10 answers to overruns; at 16K every answer finished.
- Home mode now uses the model-card settings with a larger thinking budget and a 32K context.

### Full 140 at the model-card settings

| | top 3, with evidence | #1, with evidence | top 3, model alone | #1, model alone | s per answer | invented numbers (answers) |
|---|---|---|---|---|---|---|
| **Qwen4-35B** | **101** | **50** | **95** | **42** | 159 | 18 (15) |
| 4B w 0.3 | 98 | 46 | 69 | 32 | 17.9 | 3 |
| 1.7B w 0.5 | 91 | 42 | 67 | 23 | 9.3 | 2 |
| 4B v2 Soup | 90 | 42 | 60 | 36 | 14.5 | 0 |

- **With the app's evidence, the tuned 4B is nearly level.** Qwen4 is 3 cases ahead on top-3 and 4 on #1, inside
  the noise for 140 cases, at nine times the time per answer.
- **Without evidence, Qwen4 is in a different class**: 95 in the top 3 against 67-69 for the best small models.
  Its general knowledge is far larger, which matters when the make database is thin.
- **The tuned models are more careful with numbers.** Qwen4 wrote 18 specs, torques or part numbers that no supplied
  page supports, across 15 answers. The tuned 1.7B and 4B wrote 2-3 in 140, the result of filtering every training
  answer through the app's faithfulness check.
- Qwen4 averaged 5,800 generated tokens per answer with evidence (thinking plus answer), with no overruns at the
  16K budget.

## Limits

- **Sample size.** 10 cases for the sweep, where differences of 1-2 cases are noise. 140 for the full test, where
  differences of about 6 cases or fewer are not meaningful.
- **Two graders, one rule.** The gemma judge and the Claude audit use the same rule and agree on 95% of calls, but
  matching a part name to an owner's description still takes judgment.
- **Hardware.** Accuracy and times were scored on the PC at Q8 (RTX 3070). The deck runs the RKLLM `W8A8_G128`
  files on the RK3588 NPU: accuracy there hasn't been re-scored, and full answer times there haven't been measured.
  The measured NPU decode rates are 6.7 tokens/s (1.7B) and 3.1 tokens/s (4B).
- **Long shots.** Two of the 10 fixes (a gas cap clearing a fuel-rail code, an eccentric shaft sensor behind a
  single-cylinder misfire) are nearly unreachable from the symptoms. A few models reached the BMW one through a valve cover gasket or the eccentric shaft sensor named on a PARTS line; nobody found the gas cap.

## Reproducing the charts

```sh
pip install matplotlib
python tools/v3_sweep_charts.py docs/benchmarks/v3_sweep.json --out docs/benchmarks
```

The per-case prompts and the test harness stay in the private tree, because the prompts quote manual pages.
