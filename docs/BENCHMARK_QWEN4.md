# Qwen4-35B-A3B on the home PC: tuning and a diagnosis A/B (2026-12-04)

Qwen4-35B-A3B was released on 2026-12-03. This page records how it was set up on the home PC, how fast it runs after
tuning, and how it compares with the model Home mode used until now (Qwen3.6-35B-A3B Q4 on Ollama) on real repairs.

Short version: with the make DBs, Qwen4 found the owner-confirmed fix more often than Qwen3.6 in every arm. Adding the
cross-make evidence (`app/cross_make.py`) to a thinking pass was the best arm: the fix ranked first in 12 of 29 cases
and in the top three in 21, against 6 and 15 for the previous setup. A tuned Q4 quant runs at about 40 tokens/s on
an 8 GB card, slightly faster than Qwen3.6.

## Why Qwen4

- Same size class as the model it replaces (35B total, 3B active per token), so it fits the same PC.
- A new architecture (linear + sparse attention, a 20B n-gram embedding table read from disk, a built-in multi-token
  prediction head) that llama.cpp runs with the table left on the SSD: resident memory is about 22 GB for Q4 and
  29 GB for Q6.
- Thinking can be switched per request, so chat stays quick and the deep work (Final Diagnosis, /debate, /wildcard)
  can think first.
- It is not an NPU model: RKLLM 1.3.1 cannot convert it, and it does not fit the Orange Pi's 16 GB. On the deck it
  is reached through Home mode; the deck's own RKLLM models stay as the fallback.

## Setup

- PC: Ryzen 9 5900X, 62 GB DDR4, RTX 3070 8 GB. llama.cpp built from source on 2026-12-04 (the packaged build did
  not know the Qwen4 tokenizer; Ollama needs 0.40.21 or newer for this model).
- Weights: unsloth `Qwen4-35B-A3B-GGUF`, `UD-Q4_K_XL` (24.7 + 11.5 GB), `UD-Q6_K_XL` (30.5 + 21.8 GB) and
  `UD-Q8_K_XL` (40.5 + 21.8 GB). The second file of Q6 and Q8 is the same n-gram table.
- Home mode talks to llama.cpp's `llama-server` when `"home_api": "llamacpp"` is set (or the top-bar MODELS switch
  is on PC LLAMA.CPP); the URL is `home_llamacpp_url`. Ollama stays the default.

Tuned server flags (16k context, one slot):

```sh
llama-server -m Qwen4-35B-A3B-UD-Q4_K_XL-00001-of-00002.gguf -c 16384 -np 1 --jinja \
  -fit on -fitt 640 -fa on -ctk q8_0 -ctv q8_0 -t 8 -tb 12 \
  --lazy-mode off --spec-type draft-mtp --spec-draft-n-max 1 --reasoning auto
# Q6: the same with the Q6 file and --lazy-mode auto (keeps the 21.8 GB table on disk)
```

Sampling follows the model card: thinking 1.0 / top_p 0.95 / top_k 20 / min_p 0; non-thinking 0.7 / 0.8 / 20 / 0 /
presence penalty 1.5.

## Speed tuning

The quants were tuned with a hill-climb: one flag changed per run from the current best, the same six fixed prompts
(512 tokens each, median), cold prefill at 2k and 4k tokens, a control run before and after each candidate, and a
12k-token needle-retrieval gate on the winners.

![Decode speed before and after tuning](benchmarks/qwen4_decode_speed.png)

| Model | First run | Tuned | 12k-token prefill | Peak VRAM | Needle gate |
|---|---|---|---|---|---|
| Qwen4 UD-Q4_K_XL | 35.8 tok/s | 40.0 tok/s (43.6 on code) | 611 tok/s | 7.33 GiB | 3/3 |
| Qwen4 UD-Q6_K_XL | 30.6 tok/s | 33.9 tok/s (37.1 on code) | 498 tok/s | 7.34 GiB | 3/3 |
| Qwen4 UD-Q8_K_XL | 14.75 tok/s | 17.9 tok/s (light tuning only) | not measured | 7.3 GiB | not run |
| Qwen3.6 35B Q4 (Ollama) | 37.2 tok/s | not tuned here | 535 tok/s on 1-2k prompts | | |

What moved the numbers:

- MTP draft depth 1 gave +10-11% (+21-22% on code). Depth 2 and 3 were slower: each extra drafted token widens the set
  of experts the CPU has to run.
- `-fitt 640` with a q8 KV cache: at a 256 MiB margin the MTP head's GPU buffer hit out-of-memory whenever desktop
  VRAM use moved. The q8 KV cache cost no speed.
- Keeping the n-gram table in RAM (`--lazy-mode off`) helps Q4 (+3.7% decode, +7.6% prefill); Q6 keeps it on disk so
  resident memory stays near 24 GiB.
- 8 generation threads and 12 batch threads; an n-gram speculative mode landed inside noise.
- Q8 holds most of its weights in system RAM on this PC and stays far slower, so it was dropped after the first round.

## Diagnosis A/B

**Cases.** 30 owner threads from the community tables of the make DBs where the owner said the fix worked, the owner
had the codes, and the car resolves in that make's DB: 17 makes, at most two cases per make, picked by seed
(`tools/verdict_ab.py cases`). The case given to the model is the car, the owner's codes and the owner's symptoms.
The confirmed fix is the answer key and is never shown. The case's own thread is removed from every lookup. One case
is stopped by the deck's data check in every arm (an unknown maker code), leaving 29.

**Grading.** Rank of the issue that names the part the owner confirmed fixed it (wiring/circuit alone does not count unless wiring was the fix; for multi-part fixes any of the parts); 0 = not listed; raw arms list at most 3. One grader, issue names only; judgement calls are listed in
`docs/benchmarks/qwen4_ab.json` with every per-case rank.

**Arms.** All arms below use the model card's sampling and, where they use the DBs, Home's 3x manual budget
(10,500 characters). "Home steps" is Final Diagnosis as Home runs it for a local model: list causes, check each one,
rank in Python, write up (about 8 calls). "One pass" and "thinking" are a single call where the model ranks. "Raw" is
the bare model with no database text.

![Where the owner-confirmed fix landed](benchmarks/qwen4_fix_rank.png)

| Arm | What it gets | Fix #1 | Top 3 | Top 5 | Time per case | Refused to rank |
|---|---|---|---|---|---|---|
| Qwen3.6 35B Q4, Home steps | current model; DBs, 8 calls | 6 | 15 | 20 | 58 s | 0 |
| Qwen4 Q4, raw | no DBs, 3 guesses | 8 | 17 | n/a | 14 s | 0 |
| Qwen4 Q6, raw | no DBs, 3 guesses | 9 | 17 | n/a | 14 s | 0 |
| Qwen4 Q4, Home steps | DBs, 8 calls, Python ranks | 7 | 18 | 23 | 134 s | 0 |
| Qwen4 Q6, Home steps | DBs, 8 calls, Python ranks | 9 | 19 | 24 | 168 s | 0 |
| Qwen4 Q4, one pass | DBs, model ranks, no thinking | 6 | 16 | 16 | 29 s | 4 |
| Qwen4 Q6, one pass | DBs, model ranks, no thinking | 9 | 16 | 16 | 33 s | 4 |
| Qwen4 Q4, thinking | DBs, one thinking pass | 8 | 16 | 20 | 118 s | 5 |
| Qwen4 Q6, thinking | DBs, one thinking pass | 6 | 19 | 22 | 159 s | 2 |
| Qwen4 Q4, thinking + all-cars evidence | DBs + cross-make block | 12 | 21 | 23 | 166 s | 0 |
| Qwen4 Q4, thinking, min_p 0.05 | DBs, one thinking pass | 8 | 19 | 20 | 124 s | 2 |
| Qwen4 Q4, thinking, all three changes | min_p 0.05, no stop rule, all-cars | 9 | 19 | 22 | 162 s | 0 (1 ran out of thinking room) |

![Time for one Final Diagnosis](benchmarks/qwen4_time_per_diagnosis.png)

### What the results say

- **Qwen4 over Qwen3.6.** In the same Home steps setup Qwen4 has the fix in its top five in 23 (Q4) and 24 (Q6) of 29
  cases against 20.
- **Cross-make evidence is the largest single gain.** The same thinking pass went from 8 / 16 / 20 to 12 / 21 / 23
  when the block of owner-confirmed fixes for the same code meaning on every make was added, and it stopped
  refusing.
- **The "needs more data" stop rule costs cases.** These cases carry no live data, and the one-pass and thinking arms
  refused 2-5 of them, mostly ones other arms solved. Steps mode never refuses.
- **The DBs add reach more than rank.** The raw model matches the DB arms at rank one, but only the DB arms find the
  unusual fixes (aftermarket alarm wiring, a check valve in the boost control line, corroded grounds).
- **Q4 or Q6.** No consistent winner: Q6 is ahead by 1-3 cases in some arms and behind in others. Q4 is about 20%
  faster.
- **min_p 0.05** (a setting suggested for Qwen4 in place of the card's 0) changed nothing at rank one and landed
  within noise elsewhere, so the card's value stays.
- **A failure to guard against:** one thinking run spent its whole token budget thinking and wrote no answer. The app
  now reports that as an error line.

### Confirmation on a fresh set (2026-12-05)

Because the arms above were all tuned against the same 29 cases, the best arm was re-run on 53 new cases from 15
makes (same rules, different seed, none shared with the first set; 2 are stopped by the data check, leaving 51).

| Arm | Fix #1 | Top 3 | Top 5 | Time per case |
|---|---|---|---|---|
| Qwen3.6 Q4, Home steps (previous setup) | 13 (25%) | 26 (51%) | 36 (71%) | 56 s |
| Qwen4 Q4, thinking + cross-make, default reasoning effort | 17 (33%) | 35 (69%) | 41 (80%) | 140 s |
| Qwen4 Q4, thinking + cross-make, low reasoning effort | 16 (31%) | 35 (69%) | 39 (76%) | 91 s |

The gain holds on cases the tuning never saw: about +7 points at rank one and +18 in the top three over the previous
setup. Low reasoning effort gives the same result within noise in two thirds of the time, so it is the app's default
(`home_llamacpp_effort`). On the first set, low effort scored 9 / 21 / 25 at 83 s and Q6 with the same setup
9 / 20 / 23 at 162 s.

### Limits

- 29 cases and one grader: a difference of two or three cases is noise. The ranking of arms, not the third digit, is
  what to take from this.
- Three of the cases cannot be reached from the codes (for example a loose fuel cap behind a random-misfire code).
- Times were measured while other work ran on the PC, and steps mode re-reads the manual text on every call.
- A first round, before the sampling and context were set as above (temperature 0, 3,500-character context, steps
  mode), gave Qwen3.6 Q4 9 / 13 / 19 and Qwen4 Q8 5 / 18 / 22.

### Per case

Rank of the confirmed fix (– = not listed). All twelve arms are in the JSON.

| Car | Codes | Owner's confirmed fix | Qwen3.6 steps | Q4 steps | Q6 steps | Q4 thinking | Q4 thinking + all-cars |
|---|---|---|---|---|---|---|---|
| 1998 Mercedes Benz SLK | P0170, P0302, P0105, P0450 | second cylinder's spark plug and MAF sensor | 3 | 2 | 2 | – | – |
| 2008 Infiniti G37 | P0456 | fuel pump | 2 | 1 | 1 | 2 | 1 |
| 2004 Infiniti G35 | P1168, P1051 | starter | – | – | 5 | 4 | – |
| 2001 Dodge Ram 2500 | P1391 | CKP sensor | 4 | – | 1 | 1 | 1 |
| 2005 Jeep TJ | P0301 | spark plug | 1 | 2 | 2 | 2 | 1 |
| 2003 Jeep TJ | P1494 | starter, master cylinder, slave cylinder | 2 | 2 | 3 | 1 | 2 |
| 2009 Gmc Yukon | P0300 | MAF | – | – | – | 3 | 3 |
| 2003 Audi A4 | P0301 | Alarm wiring | 4 | 3 | 4 | 4 | 4 |
| 2002 Audi A4 | P0302, P0301 | coil pack | 2 | 1 | – | 3 | 1 |
| 2004 Volkswagen Golf | P0299 | Black and white check valve | – | 2 | 2 | 3 | 3 |
| 2009 Volkswagen GTI | P2015, P0507, P0171 | intake manifold | 1 | 2 | 2 | – | 2 |
| 2004 Volvo V70 | P0303, P0193, P0300, P0301 | coils | 2 | 1 | 1 | 1 | 3 |
| 2010 Volvo XC70 | P0116, P0193 | fuel rail pressure sensor | 1 | 1 | 1 | 1 | 1 |
| 2006 Mitsubishi Outlander | P0335 | Crankshaft Sensing Blade | – | – | – | – | – |
| 2007 Honda Element | P2646 | vtec solenoid filter/gasket | 5 | 3 | 5 | 3 | 3 |
| 2003 Honda Element | P2647 | grounding wires | 2 | 4 | 2 | 4 | 2 |
| 1998 Ford Ranger | P0171, P0174 | MAF sensor | 2 | 5 | 1 | – | 1 |
| 2007 Ford Mustang | P0171, P0174 | Mass Airflow Sensor | 1 | 2 | 2 | – | 1 |
| 2007 Subaru Outback | P0500 | ABS wheel sensor | 1 | 2 | 5 | 1 | 1 |
| 2010 Subaru Legacy | P0304 | ignition coils, valve cover gaskets, spark plug tube gaskets | 2 | 1 | 1 | – | 1 |
| 2012 Nissan Frontier | P0101, P0171 | mass airflow sensor | 1 | 2 | 2 | 2 | 2 |
| 2010 Nissan 370z | P0300 | gas tank cap | – | – | – | – | – |
| 2004 Mazda RX8 | P0336 | coils | – | – | – | – | – |
| 2004 Mazda RX8 | P0302 | fuel pump | – | 4 | 2 | – | – |
| 2010 Chevrolet Camaro | P0302 | coil | 2 | 1 | 1 | 1 | 1 |
| 2004 Chevrolet Suburban | P0171, P0174 | fuel filter | – | 3 | 1 | 1 | 1 |
| 1998 Bmw 323is | P0420 | catalytic converter | 4 | 1 | 1 | 1 | 1 |
| 2006 Bmw 330i | P0420 | O2 sensors | 4 | 5 | 4 | 4 | 4 |
| 2008 Hyundai Tucson | P0703 | tail lights | – | 5 | 2 | 3 | 2 |

## What changed in the app

- `app/ui/models.py`, `app/llm_backend.py`, `app/ui/config.py`: Home mode on llama.cpp (`home_api`,
  `home_llamacpp_url`), with the same PC check and deck fallback as Ollama. On llama.cpp the deep role thinks first
  (`home_llamacpp_think_deep`), and Final Diagnosis is then one thinking pass.
- `app/cyberdeck_gui.py`: a MODELS switch in the top bar (deck, PC Ollama, PC llama.cpp) in place of DECK ONLY.
- `app/cross_make.py`, `/wide` in Brainstorm: owner-confirmed fixes for the same code meaning on every make, grouped
  by mechanism, marked as background knowledge. Generic codes are matched by meaning (P0303 also finds P0301 and
  P0300 threads); maker codes stay with their make unless its code list describes them. `"cross_make": "auto"` adds
  the block to lookups when the PC's large context is in use.
- `tools/verdict_ab.py`, `tools/model_ab.py`, `tools/ab_charts.py`: the test harness and the chart script.

## Run it again

```sh
python tools/verdict_ab.py cases --n 30
python tools/verdict_ab.py run qwen3.6:35b-a3b-q4_K_M --mode steps --budget 10500 --sampling qwen
python tools/verdict_ab.py run qwen4-35b-q4 --openai http://127.0.0.1:8080/v1 --mode think --budget 10500 \
    --sampling think --cross
python tools/verdict_ab.py sheet      # issue names per case, for grading
python tools/ab_charts.py             # needs matplotlib
```

---

## Suspects & 8-Screen Workflow Tuning (2026-12-06)

After moving to the 8-screen workflow ([ADR-0016](adr/0016-workflow-wide-then-narrow.md)) and running `Qwen4-35B-A3B` via OpenAI-compatible `llama-server` (`home_api="llamacpp"`), initial Suspects tests revealed that passing coarse `reasoning_effort: "low"` without an explicit `reasoning_budget_tokens` cap allowed long internal thinking chains to consume output tokens and trigger Suspect card truncation.

### Suspects Reasoning-Budget Sweep (5 Multi-Make Cases)

| Configuration | Completion & Integrity | Latency | Notes |
|---|---|---|---|
| Unbounded `reasoning_effort: "low"` *(before `reasoning_budget_tokens` wiring)* | `7` missing `REPAIR` fields, `1` zero-suspect failure (`honda_3113`) | `233.2s` median (`303.9s` max) | Uncapped thinking ran past card generation budget |
| `think_budget=2048` | `3/5` complete (`2/5` cut off) | Reduced vs uncapped | Remaining card cut-offs hit `num_predict` limit |
| **`think_budget=1536` *(shipped `suspects_think_budget` default)*** | **`5/5` complete (`0` cut-offs, `0` bad citations)** | **`87.9–123.5s`** | `honda_3113` `120.7s` (`5/5`), `mercedes_430` `106.0s` (`5/5`), `volvo_466` `87.9s` (`4/4`), `tahoe_03` `112.8s` (`5/5`), `camry_07` `123.5s` (`5/5`) |

### Live Verification Across All 4 Workflow Modes (`qwen4-35b-q4`)

| Workflow Mode | Prompt / Role | Verified Timing & Token Metrics | Quality & Prefix-Cache Result |
|---|---|---|---|
| `suspects_rerank` | `4. SUSPECTS` re-rank (`p2.startswith(p1)`) | `93.5s` / `105.8s`, `prompt_ms ~2404–2439ms` | `bad=0`; verified KV prefix reuse avoids recomputing unchanged manual context |
| `suspects_deck_4k` | `4K Deck` mode (`<= 4096` total tok) | `29.7s` / `29.6s` (`2757` / `2644` total tokens) | `cut=0`, `bad=0`; fits comfortably inside 4K deck NPU budget |
| `customer_summary` | `5. REPAIR PLAN` -> `Office / Customer` tab | `6.7s` / `4.8s` (`138w` / `113w`) | `0` hallucinated `$` prices; plain-English shop summary |
| `field_brief` | `3. BRAINSTORM / CHAT` 1-page Brief | `camry_07` `10.8s` (`212w`) | `0` faithfulness issues |

### Summary of Companion Hardware & Distillation Settings

- **MoE speculative decode & 8 GB VRAM (`llama-server`):** Keep `MTP k=1` (`+10–11%` median, `+21–22%` code; `k=2/3` regresses as the CPU-offloaded expert union grows with $1 - (1 - 8/256)^{k+1}$), set `-fitt 640` + `q8_0` KV cache to prevent `h_nextn` CUDA Graph OOMs (`7.33–7.34 GiB` peak VRAM, passing `3/3` on the 12K-token needle check), and use `--lazy-mode off` on `Q4` (`~40.0 tok/s`) vs `auto` on `Q6` (`~33.6–34.1 tok/s`).
- **Distillation teacher configuration:** `finetune/build_multimode_dataset.py` drives Qwen4 via `--teacher-api openai --teacher-think-budget 768` (`_fast_tb()` capped at `<= 512`, and `0`/`128` fallback for simulated mechanic questions), stripping `<think>` before serialization into the multi-stage edge training set ([FINETUNING_PIPELINE.md](FINETUNING_PIPELINE.md), [ADR-0017](adr/0017-qwen4-reasoning-and-distillation.md)).
