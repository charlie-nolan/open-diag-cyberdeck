# Blend sweep: Claude audit

A second, independent grade of the same 150 answers (15 models x 10 cases) by Claude, plus checks on how each answer used the evidence. The audit reads each suspect list against the owner's fix with the same rule as the judge, but judges meaning ("CMP actuator solenoid" = "VVT solenoid"; "coil connector" counts for a connector fix).

**Agreement:** the audit and the gemma judge made the same hit/miss call on 143 of 150 answers (95%). Most disagreements are borderline names: a "vacuum leak" suspect for a loose PCV hose, "coil or wiring fault" for a coil-connector fix, or a camshaft sensor named when the fix was its harness. A first audit pass missed parts named only on a suspect's PARTS line; those were regraded by the same rule the judge uses (any part of a multi-part fix counts).

## Rank of the owner's fix (audit)

| model | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 | 10 | top 3 | #1 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1.7B w 0.0 (pure SFT) | 2 | 1 | · | · | 3 | · | 1 | 2 | 3 | 1 | **7** | 3 |
| 1.7B w 0.3 | · | 1 | · | 3 | 3 | · | 1 | 2 | 3 | 1 | **7** | 3 |
| 1.7B w 0.5 | 1 | 1 | · | · | · | · | 1 | 2 | 3 | 1 | **6** | 4 |
| 1.7B w 0.7 (Soup_v3) | · | 1 | · | · | · | · | 1 | 2 | 3 | 1 | **5** | 3 |
| 1.7B w 0.85 | 1 | 1 | · | · | · | · | 1 | 2 | 3 | 1 | **6** | 4 |
| 1.7B w 1.0 (pure DPOv3) | · | 1 | 3 | · | 3 | · | 1 | · | 3 | 1 | **6** | 3 |
| 1.7B stock Qwen3-1.7B | · | 2 | · | 1 | · | · | · | 2 | 2 | 1 | **5** | 2 |
| 4B w 0.0 (pure SFT) | · | 1 | · | 2 | · | · | · | 2 | 1 | 1 | **5** | 3 |
| 4B w 0.3 | 3 | 1 | · | 3 | · | · | 3 | 2 | 1 | 1 | **7** | 3 |
| 4B w 0.5 | 3 | 1 | · | 2 | 3 | · | 3 | 2 | 2 | 1 | **8** | 2 |
| 4B w 0.7 (Soup_v3) | 3 | 2 | 3 | 2 | 3 | · | · | 2 | 2 | 1 | **8** | 1 |
| 4B w 0.85 | 3 | 2 | 3 | 2 | 3 | · | 2 | 2 | 2 | 1 | **9** | 1 |
| 4B w 1.0 (pure DPOv3) | 3 | 2 | 2 | 1 | · | · | · | 2 | 1 | 1 | **7** | 3 |
| 4B stock Qwen3-4B | · | 2 | 2 | 1 | · | · | 2 | 2 | 2 | 1 | **7** | 2 |
| 4B v2 Soup (shipped, Dec 10) | · | 1 | · | 2 | · | · | 3 | 1 | 1 | 1 | **6** | 4 |

Case numbers match the key in [the judge results](v3_sweep_judge.md).

## How each model used the evidence

| model | avg tokens | over 1,300 | manual citations / answer | first check from the manual | invented numbers | citations to pages it wasn't given | format slips |
|---|---|---|---|---|---|---|---|
| 1.7B w 0.0 (pure SFT) | 1122 | 1/10 | 8.1 | 5/10 | 0 | 0 | — |
| 1.7B w 0.3 | 1332 | 3/10 | 9.0 | 5/10 | 0 | 0 | — |
| 1.7B w 0.5 | 1204 | 2/10 | 8.7 | 5/10 | 0 | 0 | — |
| 1.7B w 0.7 (Soup_v3) | 1248 | 2/10 | 6.9 | 3/10 | 0 | 0 | — |
| 1.7B w 0.85 | 1266 | 3/10 | 4.7 | 2/10 | 0 | 0 | 1 with 4 suspects |
| 1.7B w 1.0 (pure DPOv3) | 1406 | 6/10 | 5.2 | 1/10 | 0 | 0 | 1 unparseable, 2 with 4 suspects |
| 1.7B stock Qwen3-1.7B | 566 | 0/10 | 3.4 | 0/10 | 1 | 0 | — |
| 4B w 0.0 (pure SFT) | 948 | 0/10 | 8.6 | 5/10 | 0 | 0 | — |
| 4B w 0.3 | 1209 | 3/10 | 11.0 | 6/10 | 1 | 0 | — |
| 4B w 0.5 | 1347 | 5/10 | 11.0 | 7/10 | 0 | 1 | — |
| 4B w 0.7 (Soup_v3) | 1490 | 9/10 | 12.6 | 7/10 | 0 | 0 | — |
| 4B w 0.85 | 1510 | 8/10 | 12.0 | 7/10 | 1 | 0 | — |
| 4B w 1.0 (pure DPOv3) | 1638 | 10/10 | 14.3 | 8/10 | 0 | 0 | — |
| 4B stock Qwen3-4B | 1260 | 2/10 | 6.0 | 5/10 | 13 | 0 | — |
| 4B v2 Soup (shipped, Dec 10) | 995 | 0/10 | 8.5 | 5/10 | 0 | 0 | — |

- **Invented numbers** come from the app's own faithfulness check: every spec, torque, pressure, price, labor time and part number in the answer is looked up in the pages the model was given. Stock 4B wrote 13 that no page supports; every tuned model wrote at most one.
- **Manual citations** count `[M#]` tags that point at a manual page in the prompt. **First check from the manual** means the very first test the model tells the mechanic to do cites a manual page.

## What the audit noticed

- **More DPO makes answers longer and vaguer.** At w 0.7 and up, the 4B starts merging parts into one suspect ("coil or plug, or both", "connector, harness, or sensor signal"). That helps the top-3 count, because a broad suspect catches more fixes, but it hurts #1 and makes the first check less decisive. Pure SFT names one part per suspect.
- **High-DPO 4B blends trust owner anecdotes too much.** On the Audi coil case, w 0.7, 0.85 and 1.0 all ranked an aftermarket-alarm wiring theory from an owner thread above the coil pack, which was the actual fix.
- **The 1.7B gets worse with more DPO, not better.** Manual citations drop from about 9 per answer at w 0.3 to about 5 at w 1.0. The first check comes from the manual in 5 of 10 cases at w 0-0.5 and in 1 of 10 at w 1.0, and w 1.0 produced one answer with no parseable suspects and two with four.
- **Stock models are short and blunt.** Stock 1.7B usually lists two bare part names with no tests ("Spark Plugs / Replace spark plugs"), copies typos from the evidence, and once left REPAIR empty. It is fast because it says little.
- **The SFT habit of quoting the manual's own step order survives** in every tuned model. None cited a page it wasn't given.
