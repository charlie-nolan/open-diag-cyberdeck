# Blend sweep: judge results

Each cell is the rank (1-3) at which the model named the part the owner confirmed fixed the car; `·` means it wasn't in the top 3.
The grader is gemma4:12b running locally with a fixed rule: the first suspect whose name, REPAIR or PARTS line names the confirmed part counts. A wiring or circuit suspect only counts if wiring was the fix, and a vague system name ("fuel delivery problem") doesn't count.

## At a 2,000-token cap (answers had room to finish)

| model | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 | 10 | top 3 | #1 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1.7B w 0.0 (pure SFT) | 2 | 1 | · | · | 3 | · | 1 | 2 | 3 | 1 | **7** | 3 |
| 1.7B w 0.3 | 1 | 1 | · | 3 | 3 | · | 1 | 2 | 3 | 1 | **8** | 4 |
| 1.7B w 0.5 | 1 | 1 | · | · | · | · | 1 | 2 | 3 | 1 | **6** | 4 |
| 1.7B w 0.7 (Soup_v3) | · | 1 | · | · | · | · | 1 | 2 | 3 | 1 | **5** | 3 |
| 1.7B w 0.85 | 1 | 1 | · | · | · | · | 1 | · | 3 | 1 | **5** | 4 |
| 1.7B w 1.0 (pure DPOv3) | · | 1 | 3 | · | 3 | · | 1 | · | 3 | 1 | **6** | 3 |
| 1.7B stock Qwen3-1.7B | · | 2 | · | 1 | · | · | 2 | 2 | 2 | 1 | **6** | 2 |
| 4B w 0.0 (pure SFT) | · | 1 | · | 2 | · | · | · | · | 1 | 1 | **4** | 3 |
| 4B w 0.3 | 3 | 1 | · | 3 | · | · | 3 | · | 1 | 1 | **6** | 3 |
| 4B w 0.5 | 3 | 1 | · | 3 | 3 | · | 3 | · | 2 | 1 | **7** | 2 |
| 4B w 0.7 (Soup_v3) | 3 | 2 | 3 | 2 | 3 | · | · | 2 | 2 | 1 | **8** | 1 |
| 4B w 0.85 | 3 | 2 | 3 | 2 | 3 | · | 2 | 2 | 2 | 1 | **9** | 1 |
| 4B w 1.0 (pure DPOv3) | 3 | 2 | 2 | 1 | · | · | 3 | 2 | 1 | 1 | **8** | 3 |
| 4B stock Qwen3-4B | · | 2 | 2 | 1 | · | · | 2 | 2 | 2 | 1 | **7** | 2 |
| 4B v2 Soup (shipped, Dec 10) | · | 1 | · | 3 | · | · | 3 | 1 | 1 | 1 | **6** | 4 |

## At the old 1,300-token cap

| model | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 | 10 | top 3 | #1 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1.7B w 0.0 (pure SFT) | 2 | 1 | · | · | 3 | · | 1 | 2 | 3 | 1 | **7** | 3 |
| 1.7B w 0.3 | 1 | 1 | · | 3 | 3 | · | 1 | 2 | 3 | 1 | **8** | 4 |
| 1.7B w 0.5 | 1 | 1 | · | · | · | · | 1 | 2 | 3 | 1 | **6** | 4 |
| 1.7B w 0.7 (Soup_v3) | · | 1 | · | 3 | · | · | 1 | 2 | 3 | 1 | **6** | 3 |
| 1.7B w 0.85 | 1 | 1 | · | · | · | · | 1 | · | 3 | 1 | **5** | 4 |
| 1.7B w 1.0 (pure DPOv3) | · | 1 | · | · | 3 | · | 1 | · | 3 | 1 | **5** | 3 |
| 1.7B stock Qwen3-1.7B | · | 2 | · | 1 | · | · | 2 | 2 | 2 | 1 | **6** | 2 |
| 4B w 0.0 (pure SFT) | · | 1 | · | 2 | · | · | · | · | 1 | 1 | **4** | 3 |
| 4B w 0.3 | 3 | 1 | · | 3 | · | · | 3 | · | 1 | 1 | **6** | 3 |
| 4B w 0.5 | 3 | 1 | · | 3 | · | · | 3 | · | 2 | 1 | **6** | 2 |
| 4B w 0.7 (Soup_v3) | 3 | 2 | · | 2 | 3 | · | · | 2 | 2 | 1 | **7** | 1 |
| 4B w 0.85 | 3 | 2 | · | 2 | 3 | · | 2 | 2 | 2 | 1 | **8** | 1 |
| 4B w 1.0 (pure DPOv3) | 3 | 2 | 2 | 1 | · | · | 1 | 2 | 1 | 1 | **8** | 4 |
| 4B stock Qwen3-4B | · | 2 | 2 | 1 | · | · | 2 | 2 | 2 | 1 | **7** | 2 |
| 4B v2 Soup (shipped, Dec 10) | · | 1 | · | 3 | · | · | 3 | 1 | 1 | 1 | **6** | 4 |

Case key:

1. 2004 Acura TL P0300: owner's fix was *Rehoused wires in new connectors from wiring harnesses*
2. 2002 Audi A4 1.8T P0301/P0302: owner's fix was *replaced coil pack with Import Direct brand*
3. 2010 Bmw 328i N52 P0305: owner's fix was *replaced ESS (eccentric shaft sensor) and valve cover gasket*
4. 2009 Buick Buick Lucerne P0010: owner's fix was *replaced VVT solenoid*
5. 2008 Cadillac Cadillac STS 3.6 di P0300/P0305/P0306: owner's fix was *loose PCV hose*
6. 2012 Chevrolet Camaro 3.6 P0191: owner's fix was *installed original gas cap*
7. 2000 Dodge Dakota 4.7 P0320: owner's fix was *Replaced camshaft sensor harness*
8. 2004 Acura tsx P2647: owner's fix was *replaced the vtec solenoid gasket*
9. 2011 Acura Acura TSX P0303: owner's fix was *replaced ignition coils*
10. 2008 Acura TL P2138: owner's fix was *tightened APP sensor*

Case 6 (gas cap clearing a fuel-rail code) and case 3 (eccentric shaft sensor behind a single-cylinder misfire) are long shots: almost nothing in the symptoms points at the real fix.
