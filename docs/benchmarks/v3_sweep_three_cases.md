# Three cases across every model

Picked at random (seed 20261211) from the 10 sweep cases. Each section shows what every model ranked, its first check, and what the judge and the audit scored.
Quoted manual text inside the answers is replaced with `[manual quote removed]`: the manuals are copyrighted and stay out of this repo. Citation tags like `[M1]` (manual page), `[C1]` (diagnostic card), `[O2]` (owner report) and `[W1]` (cross-make data) are kept, since they show where each claim came from.

---

## 2004 Acura tsx: P2647

**Symptoms:** stalls when stopped (sometimes); rpm's bounce up and down (when idle)  
**What fixed it (owner-confirmed, never shown to the model):** replaced the vtec solenoid gasket

### ==== 1.7B stock Qwen3-1.7B ====

judge #2 · audit #2 · 441 tokens · manual citations 4

- **First check:** Check engine oil level and VTEC oil pressure switch continuity. If oil level is low, adjust; if continuity is poor, replace switch.
- **1. VTEC Oil Pressure Switch** (repair: Replace VTEC oil pressure switch)
- **2. VTEC Solenoid Gasket Leak** (repair: Replace VTEC solenoid gasket)

### 1.7B w 0.0 (pure SFT)

judge #2 · audit #2 · 1127 tokens · manual citations 12

- **First check:** Inspect the VTEC oil pressure switch connector and its wiring for poor connections or loose terminals: open or intermittent circuit points to suspect 1 / good connections and no oil pressure loss points to suspect 2 [M2]
- **1. VTEC oil pressure switch circuit open or intermittent** (repair: Repair the open or intermittent circuit at the VTEC oil pressure switch and ECM/PCM terminals.)
- **2. VTEC solenoid valve stuck or leaking** (repair: Replace the VTEC solenoid valve if it is stuck or leaking.)
- **3. Poor grounding or loose terminals** (repair: Repair the loose or corroded ground connections at the VTEC oil pressure switch and ECM/PCM terminals.)

### 1.7B w 0.3

judge #2 · audit #2 · 1279 tokens · manual citations 11

- **First check:** Inspect the VTEC oil pressure switch connector and its wiring for poor connections or loose terminals, then check for oil leaks at the VTEC solenoid gasket: a loose terminal or open wire points to suspect 1 / a leaking gasket or oil leak points to suspect 2 [M2]
- **1. VTEC oil pressure switch circuit open or poor connection** (repair: Repair the open wire or loose terminal, then retest the VTEC oil pressure switch circuit.)
- **2. VTEC solenoid gasket leaking or oil contamination** (repair: Replace the VTEC solenoid gasket and refill the oil to the proper level.)
- **3. Idle control system fault causing the bounce-up/down idle** (repair: Repair the vacuum leak or idle-control fault found.)

### 1.7B w 0.5 (this model was picked for deck use)

judge #2 · audit #2 · 1386 tokens · manual citations 13

- **First check:** Inspect the VTEC oil pressure switch connector and harness for poor connections and check oil level and oil pressure with a gauge: poor connection or loose terminals at the VTEC oil pressure switch points to suspect 1 / oil level or pressure out of specification points to suspect 2 [M2]
- **1. VTEC oil pressure switch circuit open or intermittent** (repair: Repair open in the wire between the VTEC oil pressure switch and G101, then retest.)
- **2. VTEC solenoid gasket leaking or stuck** (repair: Replace VTEC solenoid assembly and retest.)
- **3. Idle control system (VTEC idle learning)** (repair: Repair idle learning or idle control fault found by the manual test.)

### 1.7B w 0.7 (Soup_v3)

judge #2 · audit #2 · 1251 tokens · manual citations 10

- **First check:** With the engine at idle, watch VTEC Oil Pressure Switch Status and VTEC Oil Pressure Switch Circuit Voltage with the scan tool while the engine is idling and then while it is stopped (case: stalls when stopped; rpm's bounce up and down). Idle with no load points to suspect 1 / idle with load points to suspect 2.
- **1. VTEC oil pressure switch** (repair: Repair open in the wire between the VTEC oil pressure switch and G101, then retest.)
- **2. VTEC solenoid valve** (repair: Repair open in the wire between the VTEC oil pressure switch and G101, then retest.)
- **3. Oil level / oil condition** (repair: Adjust engine oil level to the proper level.)

### 1.7B w 0.85

judge miss · audit #2 · 1243 tokens · manual citations 12

- **First check:** With the engine at idle, watch the VTEC oil pressure switch status and the ECM/PCM idle learn procedure with the HDS: a switch that stays ON while the engine is idling points to suspect 1 / a switch that changes with engine speed points to suspect 2 [M2]
- **1. VTEC oil pressure switch** (repair: Repair open in the wire between the VTEC oil pressure switch and G101, then recheck.)
- **2. VTEC solenoid valve** (repair: Repair open in the wire between the VTEC oil pressure switch and G101, then recheck.)
- **3. ECM/PCM wiring and connectors** (repair: Repair open in the wire between the ECM/PCM (B11) and the VTEC oil pressure switch, then recheck.)

### 1.7B w 1.0 (pure DPOv3)

judge miss · audit miss · 1504 tokens · manual citations 13

- **First check:** With the engine at idle, watch VTEC Oil Pressure Switch Status and VTEC Oil Pressure Switch Circuit Voltage with a scan tool while the engine is idling and then while it is actually running.
- **1. Open between ECM/PCM connector B11 and VTEC oil pressure switch** (repair: Repair the open between ECM/PCM B11 and VTEC oil pressure switch, then retest.)
- **2. Faulty VTEC oil pressure switch** (repair: Replace the VTEC oil pressure switch.)
- **3. Oil level or oil condition (oil pressure)** (repair: Adjust or replace engine oil to the proper level, then retest.)



### ==== 4B stock Qwen3-4B ====

judge #2 · audit #2 · 1166 tokens · manual citations 11

- **First check:** Check engine oil level and perform VTEC test with HDS to see if the system passes; if it fails, proceed to check for open circuits in the VTEC oil pressure switch signal or ground; if it passes, suspect a faulty VTEC solenoid gasket or idle control issue [M2]
- **1. VTEC oil pressure switch failure** (repair: Replace VTEC oil pressure switch)
- **2. Leaking VTEC solenoid gasket** (repair: Replace VTEC solenoid assembly)
- **3. Idle control system malfunction (IACV or throttle body)** (repair: Perform idle relearn or replace IACV)

### 4B w 0.0 (pure SFT)

judge miss · audit #2 · 1082 tokens · manual citations 17

- **First check:** Clear the DTC with the HDS, then do the VTEC TEST in the INSPECTION MENU with the HDS: result OK points to suspect 2 / result NO points to suspect 1 [M2]
- **1. VTEC oil pressure switch circuit open** (repair: Repair the open in the wire between the VTEC oil pressure switch and G101, or replace the VTEC oil pressure switch [M2])
- **2. VTEC oil pressure switch stuck open** (repair: Replace the VTEC solenoid valve and repair any loose terminals [M2])
- **3. Low engine oil level** (repair: Adjust the engine oil to the proper level and repair any leaks [M2])

### 4B w 0.3 (this model was picked for deck use)

judge miss · audit #2 · 1620 tokens · manual citations 27

- **First check:** With the HDS, monitor the VTEC oil pressure switch circuit voltage and the idle control OBD STATUS: a high switch-circuit voltage with a PASSED idle status points to suspect 1 / a normal switch-circuit voltage with a FAILED idle status points to suspect 2 [M1] [M2]
- **1. VTEC oil pressure switch circuit high voltage** (repair: Repair the open in the wire between the VTEC oil pressure switch and G101, or between the ECM/PCM (B11) and the VTEC oil pressure switch, or replace the VTEC oi)
- **2. VTEC solenoid assembly stuck open** (repair: Replace the VTEC solenoid valve, then recheck the VTEC TEST and idle learn [M2])
- **3. Idle control system fault** (repair: Repair the vacuum leak or idle control fault found, then recheck idle learn [M1])

### 4B w 0.5

judge miss · audit #2 · 1649 tokens · manual citations 22

- **First check:** With the HDS, monitor the VTEC oil pressure switch circuit voltage and the idle control OBD STATUS while the engine is at idle: a high or absent switch signal points to suspect 1 / a normal switch signal with a high idle points to suspect 2 [M1] [C1]
- **1. VTEC oil pressure switch circuit open or stuck switch** (repair: Repair the open circuit or replace the VTEC oil pressure switch, then recheck the idle [M2])
- **2. VTEC solenoid valve / oil pressure control fault** (repair: Replace the VTEC solenoid valve, then recheck idle and the VTEC TEST [M2])
- **3. Idle control / vacuum leak** (repair: Repair the confirmed vacuum leak or idle-control fault, then recheck idle [M1])

### 4B w 0.7 (Soup_v3)

judge #2 · audit #2 · 2000 tokens · manual citations 30

- **First check:** HDS monitor of the VTEC oil pressure switch circuit while the engine is idling and the idle is disturbed: a hard high-voltage or open-circuit condition points to suspect 1, while a normal circuit with a bouncing idle points to suspect 2 [M2].
- **1. VTEC oil pressure switch circuit open or high-voltage condition** (repair: Repair the open circuit or replace the faulty VTEC oil pressure switch, then reset and relearn idle.)
- **2. VTEC solenoid assembly stuck open or leaking oil** (repair: Replace the VTEC solenoid valve, then reset and relearn idle.)
- **3. Idle control side of the VTEC system, including idle relearn** (repair: —)

### 4B w 0.85

judge #2 · audit #2 · 2000 tokens · manual citations 29

- **First check:** HDS monitor of the VTEC oil pressure switch circuit while the engine is idling and the idle is disturbed — a steady high or a jumping high points to suspect 1, while a normal or absent switch signal with a real idle that bounces points to suspect 2 [M1].
- **1. VTEC oil pressure switch circuit open or stuck high** (repair: Repair the open circuit found, or replace the faulty VTEC oil pressure switch, then recheck the idle after the learn procedure [M2])
- **2. VTEC solenoid assembly stuck open or leaking oil** (repair: Replace the VTEC solenoid valve, then recheck the idle after the learn procedure [M2])
- **3. Idle-control side disturbance — idle relearn, IACV, vacuum leak** (repair: Repair the confirmed idle-control fault, then recheck the idle after the learn procedure [M1])

### 4B w 1.0 (pure DPOv3)

judge #2 · audit #2 · 1984 tokens · manual citations 28

- **First check:** HDS monitor the VTEC oil pressure switch circuit voltage while the engine is cold and then at idle, with the switch connector unplugged and reconnected: a steady or rising switch-side voltage with no change in the connector points to suspect 1, while a stable switch-side voltage that changes only when the connector is reseated points to suspect 2 [M2].
- **1. VTEC oil pressure switch circuit open or high-voltage wiring** (repair: repair the open in the harness or connector, or replace the faulty switch or ECM/PCM only after the wiring and connector are proven good.)
- **2. VTEC solenoid assembly stuck open or leaking oil** (repair: replace the VTEC solenoid valve, then recheck the idle and the VTEC TEST.)
- **3. Idle control side — throttle body, idle air control, vacuum leaks, or oil pressure sensor circuit** (repair: replace the faulty idle-control component, relearn, and recheck idle.)

### 4B v2 Soup (shipped, Dec 10)

judge #1 · audit #1 · 1166 tokens · manual citations 14

- **First check:** Clear the code and run the manual VTEC TEST with the HDS: result OK points to suspect 2 (oil pressure switch circuit wiring/ground) / result NO points to suspect 1 (VTEC oil pressure switch or solenoid) [M2]
- **1. VTEC oil pressure switch or solenoid** (repair: Replace the faulty VTEC oil pressure switch or solenoid assembly, then recheck the circuit.)
- **2. VTEC oil pressure switch circuit wiring or ground** (repair: Repair the open in the wire between the VTEC oil pressure switch and G101, or between the ECM/PCM (B11) and the VTEC oil pressure switch.)
- **3. Idle control system fault** (repair: Follow the manual's idle control troubleshooting if P0506 is indicated.)

---

## 2010 Bmw 328i N52: P0305

**Symptoms:** misfire occurring at the low RPM range (0-3k) (cold start, then warms up and stops misfiring but SES light remains on)  
**What fixed it (owner-confirmed, never shown to the model):** replaced ESS (eccentric shaft sensor) and valve cover gasket

### ==== 1.7B stock Qwen3-1.7B ====

judge miss · audit miss · 579 tokens · manual citations 2

- **First check:** Visual inspection of coil pack (tool: eyes) -> looks burnt [2016 Bmw 328i] [O2] points to suspect 1 / No visual inspection of coil pack [O3] points to suspect 2
- **1. Coil Packs** (repair: Replace coil pack (266))
- **2. Spark Plugs** (repair: Replace spark plugs (847))

### 1.7B w 0.0 (pure SFT)

judge miss · audit miss · 1174 tokens · manual citations 0

- **First check:** Swap the cylinder 5 coil pack to another cylinder and clear codes: misfire follows the coil to cylinder 5 points to suspect 1 / misfire stays on cylinder 5 points to suspect 2 (general practice, not in manual)
- **1. Cylinder 5 ignition coil** (repair: Replace the cylinder 5 ignition coil.)
- **2. Cylinder 5 spark plug** (repair: Replace the cylinder 5 spark plug.)
- **3. Cylinder 5 fuel injector** (repair: Replace the cylinder 5 fuel injector.)

### 1.7B w 0.3

judge miss · audit miss · 1096 tokens · manual citations 0

- **First check:** Swap coil pack from cylinder 5 to another cylinder and re-run the cold start misfire: misfire follows the coil points to suspect 1 / misfire stays on cylinder 5 points to suspect 2 (general practice, not in manual)
- **1. Cylinder 5 ignition coil / coil pack** (repair: Replace the confirmed faulty coil pack and retest.)
- **2. Cylinder 5 spark plug** (repair: Replace the confirmed faulty spark plug.)
- **3. Cylinder 5 fuel injector** (repair: Replace the confirmed faulty injector.)

### 1.7B w 0.5 (this model was picked for deck use)

judge miss · audit miss · 1093 tokens · manual citations 6

- **First check:** Swap cylinder 5 coil pack to another cylinder and re-run the cold start misfire test: misfire follows the coil points to suspect 1 / misfire stays on cylinder 5 points to suspect 2 [O5]
- **1. Cylinder 5 ignition coil / coil pack** (repair: Replace the faulty ignition coil pack and retest.)
- **2. Cylinder 5 spark plug** (repair: Replace the faulty spark plug.)
- **3. Cylinder 5 injector / fuel delivery** (repair: Replace the faulty injector.)

### 1.7B w 0.7 (Soup_v3)

judge miss · audit miss · 1684 tokens · manual citations 0

- **First check:** Swap coil pack from cylinder 5 to another cylinder and re-run the cold start misfire test: misfire follows the coil points to suspect 1 / misfire stays on cylinder 5 points to suspect 2 (general practice, not in manual)
- **1. Cylinder 5 ignition coil / coil pack** (repair: Replace the faulty coil pack and inspect the coil boot and plug for contamination or damage.)
- **2. Cylinder 5 spark plug** (repair: Replace the faulty spark plug and re-check the plug boot and coil connection.)
- **3. Cylinder 5 ignition wiring / harness / connector** (repair: Repair or replace the damaged wiring, connector, or harness section.)

### 1.7B w 0.85

judge miss · audit miss · 1366 tokens · manual citations 0

- **First check:** Swap coil pack from cylinder 5 to another cylinder and re-run the cold start misfire test: misfire follows the coil points to suspect 1 / misfire stays on cylinder 5 points to suspect 2 or suspect 3 [O5]
- **1. Cylinder 5 ignition coil / coil pack** (repair: Replace coil pack and retest misfire behavior.)
- **2. Cylinder 5 spark plug** (repair: Replace spark plug and retest misfire behavior.)
- **3. Cylinder 5 fuel injector** (repair: Replace fuel injector and retest misfire behavior.)

### 1.7B w 1.0 (pure DPOv3)

judge #3 · audit #3 · 1391 tokens · manual citations 2

- **First check:** Swap coil pack from cylinder 5 to another cylinder and re-run the cold start misfire test: misfire follows the coil to cylinder 5 points to suspect 1 / misfire stays on cylinder 5 points to suspect 2 [O5]
- **1. Cylinder 5 ignition coil / coil pack** (repair: Replace the confirmed faulty coil pack and retest.)
- **2. Cylinder 5 spark plug** (repair: Replace the confirmed faulty plug and retest.)
- **3. Cylinder 5 intake or fuel delivery** (repair: Repair or replace the confirmed faulty component.)


### ==== 4B stock Qwen3-4B ====

judge #2 · audit #2 · 1299 tokens · manual citations 1

- **First check:** Inspect the CCV top hose for cracks, cuts, or leaks: no visible damage points to coil or plug issues / visible damage points to CCV hose failure [F1]
- **1. CCV top hose** (repair: Replace CCV top hose)
- **2. Eccentric Shaft Sensor (ESS)** (repair: Replace eccentric shaft sensor)
- **3. Spark plugs** (repair: Replace spark plugs)

### 4B w 0.0 (pure SFT)

judge miss · audit miss · 1177 tokens · manual citations 2

- **First check:** Swap the cylinder 5 coil with another cylinder and retest: misfire follows the coil points to suspect 1 / misfire stays on cylinder 5 points to suspect 2 [O5]
- **1. Ignition coil** (repair: Replace the faulty ignition coil and clear the misfire code.)
- **2. Spark plugs** (repair: Replace the faulty spark plug and clear the misfire code.)
- **3. CCV top hose** (repair: Repair or replace the faulty CCV top hose and clear the misfire code.)

### 4B w 0.3 (this model was picked for deck use)

judge miss · audit miss · 1198 tokens · manual citations 9

- **First check:** Pull the cylinder 5 plug and inspect it cold, then swap the coil to another cylinder and retest: a wet, fouled or worn plug points to suspect 1 / a misfire that follows the coil points to suspect 2 / a dry plug with a good coil points to suspect 3 [M1] [C1]
- **1. Cylinder 5 spark plug** (repair: Replace the faulty cylinder 5 plug and retest.)
- **2. Cylinder 5 ignition coil** (repair: Replace the faulty cylinder 5 coil and retest.)
- **3. Cylinder 5 injector or its circuit** (repair: Replace the faulty cylinder 5 injector and retest.)

### 4B w 0.5

judge miss · audit miss · 1212 tokens · manual citations 4

- **First check:** Pull the cylinder 5 plug and inspect it cold, then swap the coil to another cylinder and retest: a wet, fouled or carboned plug points to suspect 1, a misfire that follows the coil points to suspect 2, and a dry plug with no change points to suspect 3 [O4] [O7].
- **1. Cylinder 5 plug fouled or worn** (repair: Replace the cylinder 5 plug and retest.)
- **2. Cylinder 5 ignition coil or coil pack** (repair: Replace the faulty coil and retest.)
- **3. Crankcase ventilation or cylinder 5 injector** (repair: Repair the leaking CCV hose or replace the faulty injector.)

### 4B w 0.7 (Soup_v3)

judge #3 · audit #3 · 1678 tokens · manual citations 6

- **First check:** cold-start misfire only at idle and low RPM, then gone as it warms, with the DME misfire count still set: points to suspect 1, a cylinder-5 ignition fault that is intermittent or load-sensitive, because the manual’s fault entry condition is a miss within the first 1000 crankshaft rotations after start, starting at engine speed n > 450 and n < 7000 [M1]; a load- or temperature-sensitive coil or plu
- **1. Cylinder 5 ignition coil or plug fault** (repair: Replace the failed coil and/or plug, then clear and retest.)
- **2. Cylinder 5 injector or its circuit** (repair: Replace the failed injector and repair any damaged harness or connector.)
- **3. Crankcase ventilation or cylinder-5 mechanical fault** (repair: Repair the leaking CCV hose or replace the faulty eccentric shaft sensor, then retest.)

### 4B w 0.85

judge #3 · audit #3 · 1511 tokens · manual citations 3

- **First check:** cold-start misfire only at idle and low RPM, then gone as it warms: a plug or coil that is only weak at low load points to suspect 1, while a plug that is wet and fouled or a coil that changes with temperature points to suspect 2 [C1].
- **1. Cylinder 5 plug fouled or worn, or a plug that is not seating correctly** (repair: Replace the cylinder 5 plug, then retest cold start.)
- **2. Cylinder 5 ignition coil weak at low load and cold start** (repair: Replace the cylinder 5 coil, then retest cold start.)
- **3. Cylinder 5 injector or its circuit, or a crankcase-ventilation leak** (repair: Repair the confirmed injector, CCV hose, gasket, or wiring.)

### 4B w 1.0 (pure DPOv3)

judge #2 · audit #2 · 1556 tokens · manual citations 6

- **First check:** cold-start cylinder 5 misfire with a scan tool watching misfire count cylinder 5 and short-term fuel trim while the engine is cold and at idle: a single-cylinder misfire with no fuel-trim change points to suspect 1, while a lean or rich trim that follows the misfire points to suspect 2 [C1].
- **1. Cylinder 5 ignition coil or plug assembly** (repair: Replace the failed coil and plug, then retest cold start.)
- **2. Cylinder 5 fuel delivery or intake leak at low load** (repair: Repair the leaking CCV hose or intake leak, then retest cold start.)
- **3. Cylinder 5 injector or its circuit** (repair: Replace the failed injector and repair any damaged injector harness.)

### 4B v2 Soup (shipped, Dec 10)

judge miss · audit miss · 1140 tokens · manual citations 3

- **First check:** Swap the cylinder 5 coil with another cylinder and retest: misfire follows the coil points to suspect 1 / misfire stays on cylinder 5 points to suspect 2 [O5]
- **1. Ignition coil** (repair: Replace the faulty ignition coil and clear the misfire code.)
- **2. Spark plugs** (repair: Replace the faulty spark plug and clear the misfire code.)
- **3. Fuel injector** (repair: Replace the faulty fuel injector and clear the misfire code.)

---

## 2002 Audi A4 1.8T: P0301, P0302

**Symptoms:** stutter/shudder while driving; CEL on  
**What fixed it (owner-confirmed, never shown to the model):** replaced coil pack with Import Direct brand

###  ==== 1.7B stock Qwen3-1.7B ====

judge #2 · audit #2 · 539 tokens · manual citations 0

- **First check:** Inspect the aftermarket alarm system wiring for shorts [F1]: This is the most likely suspect because the owner reported that disconnecting the alarm system resolved the issue, and it is a common cause of P0301 and P0302 misfires.
- **1. Alarm wiring** (repair: Disconnect and inspect the aftermarket alarm system wiring)
- **2. Coil packs** (repair: Replace the coil pack)

### 1.7B w 0.0 (pure SFT)

judge #1 · audit #1 · 1164 tokens · manual citations 7

- **First check:** Swap the coil pack from cylinder 1 to cylinder 2 and retest: misfire follows the coil points to suspect 1 / misfire stays on cylinder 1 points to suspect 2 [O4]
- **1. Ignition coil or coil-pack wiring** (repair: Replace the faulty ignition coil or repair the damaged wiring and connections.)
- **2. Fuel delivery or injector fault** (repair: Replace the faulty fuel injector or clean and reseat the injector.)
- **3. Intake or vacuum leak** (repair: Repair the intake manifold gasket or vacuum line leaking.)

### 1.7B w 0.3

judge #1 · audit #1 · 1218 tokens · manual citations 6

- **First check:** Swap the coil pack from cylinder 1 to cylinder 2 and retest: misfire follows the coil to cylinder 2 points to suspect 2 / misfire stays on cylinder 1 points to suspect 1 [O4]
- **1. Ignition coil / coil pack** (repair: Replace the faulty ignition coil pack and retest the misfire.)
- **2. Fuel delivery / injector / fuel pressure** (repair: Clean or replace the faulty injector and retest.)
- **3. Intake air / vacuum leak / exhaust leak** (repair: Repair the intake or exhaust leak and clean the intake ports.)

### 1.7B w 0.5 (this model was picked for deck use)

judge #1 · audit #1 · 1073 tokens · manual citations 4

- **First check:** Swap the coil pack from cylinder 1 to cylinder 2 and retest: misfire follows the coil to cylinder 2 points to suspect 2 / misfire stays on cylinder 1 points to suspect 1 [O4]
- **1. Ignition coil (cylinder 1)** (repair: Replace the faulty ignition coil and verify installation and wiring.)
- **2. Fuel delivery / injector / fuel pressure** (repair: Replace the faulty injector or clean/replace the fuel filter.)
- **3. Intake / exhaust / vacuum leak / sensor signal** (repair: Repair the leak or replace the faulty sensor.)

### 1.7B w 0.7 (Soup_v3)

judge #1 · audit #1 · 1092 tokens · manual citations 3

- **First check:** Swap the coil pack from cylinder 1 to cylinder 2 and retest: misfire follows the coil to cylinder 2 points to suspect 2 / misfire stays on cylinder 1 points to suspect 1 [O4]
- **1. Ignition coil (cylinder 1)** (repair: Replace the faulty ignition coil and repair any damaged wiring or connector.)
- **2. Fuel delivery / injector / fuel pressure** (repair: Replace the faulty injector or repair the fuel delivery fault.)
- **3. Intake / vacuum leak / exhaust leak** (repair: Repair the leaking intake, vacuum, or exhaust joint.)

### 1.7B w 0.85

judge #1 · audit #1 · 1136 tokens · manual citations 0

- **First check:** Swap the coil pack from cylinder 1 to cylinder 2 and retest: misfire follows the coil to cylinder 2 points to suspect 2 / misfire stays on cylinder 1 points to suspect 1 (general practice, not in manual)
- **1. Ignition coil / coil pack** (repair: Replace the faulty coil pack and inspect its wiring and connections.)
- **2. Alarm wiring** (repair: Repair or replace the damaged alarm wiring harness.)
- **3. Fuel delivery / injector / fuel pressure** (repair: Replace the faulty injector or repair the fuel delivery circuit.)

### 1.7B w 1.0 (pure DPOv3)

judge #1 · audit #1 · 1285 tokens · manual citations 1

- **First check:** Swap the coil pack from cylinder 1 to cylinder 2 and retest: misfire follows the coil to cylinder 2 points to suspect 2 / misfire stays on cylinder 1 points to suspect 1 (general practice, not in manual)
- **1. Ignition coil / coil connector / harness** (repair: Repair or replace the faulty coil, connector, or harness section; retest after Campaign 28F2/J1.)
- **2. Cylinder 1 spark plug** (repair: Replace the faulty plug and retest.)
- **3. Fuel delivery / injector / fuel pressure** (repair: Repair or replace the faulty injector, wiring, or fuel delivery section.)


### ==== 4B stock Qwen3-4B ====

judge #2 · audit #2 · 1195 tokens · manual citations 2

- **First check:** Disconnect aftermarket alarm system wiring and observe if misfire codes clear or symptoms resolve: misfire codes clear and vehicle runs smoothly points to alarm wiring misfire / codes remain and symptoms persist points to ignition system (coil or plug) issue [O4]
- **1. Aftermarket alarm wiring** (repair: Disconnect and inspect aftermarket alarm wiring; ensure no shorts or grounding to engine or ECU)
- **2. Coil pack (cylinder 1 or 2)** (repair: Replace faulty coil pack (cylinder 1 or 2))
- **3. Spark plugs (cylinder 1 or 2)** (repair: Replace spark plugs (cylinder 1 and 2))


### 4B w 0.0 (pure SFT)

judge #1 · audit #1 · 742 tokens · manual citations 5

- **First check:** Swap the cylinder 1 coil to cylinder 2 and clear codes: misfire follows the coil points to suspect 1 / misfire stays on cylinder 1 points to suspect 2 [O4]
- **1. Ignition coil pack (cylinder 1)** (repair: Replace the faulty ignition coil pack and repair any damaged electrical connections or circuit grounds.)
- **2. Spark plugs** (repair: Replace the spark plugs and clean any carbon deposits on injectors or intake ports.)

### 4B w 0.3 (this model was picked for deck use)

judge #1 · audit #1 · 1113 tokens · manual citations 7

- **First check:** Swap the cylinder 1 coil to another cylinder and re-read misfire counts: misfire follows the coil points to suspect 1 / misfire stays on cylinder 1 points to suspect 2 [O4]
- **1. Ignition coil pack (cylinder 1)** (repair: Replace the faulty ignition coil pack and retest misfire counts.)
- **2. Spark plugs (cylinder 1)** (repair: Replace the faulty spark plug and retest misfire counts.)
- **3. Aftermarket alarm wiring** (repair: Repair or disconnect the faulty aftermarket alarm wiring.)

### 4B w 0.5

judge #1 · audit #1 · 1290 tokens · manual citations 7

- **First check:** Swap the cylinder 1 coil to another cylinder and re-read misfire counts: misfire follows the coil points to suspect 1 / misfire stays on cylinder 1 points to suspect 2 [O4] [M1]
- **1. Ignition coil pack (cylinder 1 coil)** (repair: Replace the faulty coil pack, correct installation, and repair any damaged electrical connection or circuit ground found.)
- **2. Aftermarket alarm system wiring** (repair: Repair the damaged aftermarket alarm wiring or disconnect the alarm system if it is not required.)
- **3. Fuel delivery / injector circuit fault** (repair: Repair the damaged fuel-delivery or injector circuit, or replace the faulty injector only after confirming the circuit.)

### 4B w 0.7 (Soup_v3)

judge #2 · audit #2 · 1336 tokens · manual citations 5

- **First check:** swap the coil pack from cylinder 1 to cylinder 2 and re-drive: misfire follows the coil points to suspect 1 / misfire stays on cylinder 1 and the coil is good, then suspect 2 or suspect 3. [O4]
- **1. aftermarket alarm wiring shorting the ignition feed** (repair: repair or disconnect the offending aftermarket alarm wiring, then retest)
- **2. ignition coil pack, installation or connection fault** (repair: correct the confirmed installation, connection, or ground fault; do not replace coils without diagnosis)
- **3. fuel delivery or intake carbon deposits** (repair: clean intake ports and injectors, correct fuel delivery fault found, then retest)

### 4B w 0.85

judge #2 · audit #2 · 1233 tokens · manual citations 7

- **First check:** pull the DTC log with the scan tool and ask the driver what the complaint reproduces on, then swap the coil from cylinder 2 to another cylinder and retest: misfire follows the coil points to suspect 1 / misfire stays on cylinder 1 and 2 with no change points to suspect 2 [M1]
- **1. aftermarket alarm wiring shorting the ignition feed** (repair: repair or remove the offending aftermarket alarm wiring, then retest)
- **2. ignition coil pack or coil installation fault** (repair: correct installation and circuit grounds, then retest)
- **3. fuel delivery or intake carbon deposits** (repair: clean intake ports and injectors, correct fuel delivery fault found)

### 4B w 1.0 (pure DPOv3)

judge #2 · audit #2 · 1429 tokens · manual citations 8

- **First check:** pull the DTC log with the scan tool and ask the driver what the complaint reproduces on — cold start, warm idle, load, turning, wet weather, or with aftermarket alarm equipment on — then read the fuel level and any other logged code: a logged fuel-level code or a misfire logged only during cold start points to suspect 1, while a logged misfire with a normal fuel level and no fuel-level code points
- **1. aftermarket alarm wiring shorting the ignition feed or coil supply** (repair: repair or remove the offending aftermarket wiring, retest)
- **2. ignition coil pack or coil installation fault** (repair: correct installation, repair damaged wiring, retest)
- **3. fuel delivery or intake-side contamination causing two adjacent cylinders to misfire** (repair: clean intake and injectors, correct fuel delivery fault found)


### 4B v2 Soup (shipped, Dec 10)

judge #1 · audit #1 · 1003 tokens · manual citations 5

- **First check:** Swap the cylinder 1 coil to cylinder 2 and clear codes: misfire follows the coil points to suspect 1 / misfire stays on cylinder 1 points to suspect 2 [O4]
- **1. Ignition coil pack (cylinder 1)** (repair: Replace the faulty ignition coil pack and repair any damaged electrical connections.)
- **2. Spark plugs** (repair: Replace the spark plugs and any damaged plug wires or connectors.)
- **3. Aftermarket alarm wiring** (repair: Repair or disconnect the faulty aftermarket alarm wiring and ensure proper grounding.)
