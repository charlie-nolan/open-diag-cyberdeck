# Talking to the car, and testing without one

A lot of this project never shows up on a screen: the code that talks to the car over a cable, the code that turns
raw bytes into readings a person (or a model) can trust, and the fake cars and adapters that let all of it be tested
on a desk. This page explains what each piece does and why it's there.

The short version of why: I have two real cars to test on, and a third of the project is about cars I don't own. A
bug in the car link either shows wrong numbers (and a model then diagnoses the wrong problem with confidence) or, on
the TESTS screen, sends something to a real ECU. So the car link is small, read-only by default, built on open-source
protocol work, and tested against simulated cars before it touches a real one.

It's also just more convenient. Building and fixing the backend doesn't mean going out to the car, plugging in and
starting the engine every time. A simulated car answers in a second, and the same one answers the same way tomorrow.

## The car link

| File | What it does | Why it's there |
|---|---|---|
| `app/obd_all.py` | Reads every generic OBD-II value the car says it supports, through an ELM/STN adapter (OBDLink EX) and python-obd. The car's own supported-PID bitmaps decide what's asked, for any make. Also mode 06 test results. | A basic scanner shows a handful of PIDs. Asking the car what it supports means the deck gets everything, on any 1996+ car, without a per-make list. A PID with no known formula is kept as raw hex, never given a guessed scaling. |
| `app/ssm/ssm2_capabilities.py` | Decodes a Subaru ECU's SSM2 init reply: which live values, switches, trouble-code blocks and tests this ECU supports. Reads codes and switches over the K-line. | Subaru ECUs say what they support in their own init reply, so the deck doesn't need a definition file for every ROM. Built from FreeSSM's tables and checked against RomRaider's (they agree on 537 of 539 codes). |
| `app/ssm/telemetry_logger.py` | SSM2 live-data poller over a bare KKL cable at 4800 baud. | The cheapest cable gives the most complete Subaru data. This started as an early AI-drafted script that read the wrong addresses (its "-22% fuel trim" was the atmospheric pressure reading); the addresses were corrected against RomRaider's definitions. |
| `app/ssm/ex_ssm2_probe.py` | Gets the OBDLink EX to carry Subaru SSM2 on the K-line. | One cable for every car, if it works. Tested against a simulated ECU; not yet proven on the Forester. |
| `app/ssm_reader.py` | Picks the SSM path for Intake: EX first, KKL as the fallback. Sends only identify (0xBF) and read (0xA8). | READ CAR can't write anything, by construction. |
| `app/ssm/cables.py` | Works out which serial port is which cable when both are plugged in (Linux by-id names, or pyserial's port list on Windows and macOS). | Both cables used to default to the same port, so one always opened the wrong one. |
| `app/ssm/ssm_tests.py` | The Subaru two-way tests on the TESTS screen: actuator tests, clear memory, STOP ALL. Ported from FreeSSM: same checks, same order, same addresses. | Two-way tests are worth having on a diagnostic tool, but only with interlocks: only tests this ECU advertises, test connector in, engine off, confirm each test, 30 s auto-stop, STOP ALL that never asks. Anything else is refused in code. Run on the Forester in test mode. |
| `makes/gm_live.py` | Read-only GM live data through the EX: generic OBD-II plus GM mode $22 PIDs from PCMHammer's open parameter list. | The Tahoe was the second test car and shows how a make's extended data is added from an open source you can check. GM's device-control and unlock commands are never used. |
| `app/drive_file.py` | TEST DRIVE: one JSON line per reading, flushed to disk as it arrives. | A crash or a pulled plug on the road loses at most one reading. |

## Turning numbers into meaning (Python, never a model)

| File | What it does | Why it's there |
|---|---|---|
| `app/telemetry_ref.py` | Converts each cable's raw values into the same named readings, works out the operating condition (idle, cruise, cold start...) and judges each reading against the healthy range from that car's manual, quoting the row it came from. | The same reading means the same thing whichever cable read it, and "in range" comes from the manual, not from a model's memory. |
| `app/live_data.py` | Puts each reading into plain words ("engine still cold", "trims adding fuel") and summarises a test drive by condition. | Models misread raw numbers: given only "12 °C coolant", a model called a cold engine overheating. With the label, it doesn't. |
| `app/sanity_check.py` | DATA CHECK: problems in the case's own data before any model sees it, such as a malformed code, readings that can't both be true, or a value outside what the sensor can physically report. | The models diagnosed impossible data even when told not to. A Python check catches it first. |

## Simulators and testers

Every one of these runs without a car, a cable or any data files, and all of them run in CI on every push.

| File | What it simulates | What it proves |
|---|---|---|
| `kb/tests/test_obd_all.py` | An ELM327 adapter on a pseudo-terminal, answering the way a real one does with headers on. Three cars: an ISO 9141 four-cylinder, a J1850 VPW V8, and a CAN V6 with a wideband O2 sensor, a transmission ECU and PIDs past 5F. | `obd_all.py` works through the real python-obd and a real serial port, on three protocols, with two ECUs answering, multi-frame CAN replies and the slow protocol search. |
| `kb/tests/test_obdb.py` | A CAN ELM327 on a pseudo-terminal that answers service 21/22 reads after the header setup OBDb definitions ask for. | `obd_all.read_obdb` and `obdb_signals.py` decode maker-specific values, drop readings outside their own range, and refuse any write. |
| `makes/tests/fake_vpw.py` | An OBDLink EX on a J1850 VPW GM truck, with real frame layout and CRC. | `gm_live.py` decodes GM frames and never sends a write. |
| `kb/tests/test_ssm_live.py` | Subaru SSM2 init replies with chosen capability bits. | The deck shows only the live values this ECU advertises, and hides the misfire counters when the ECU doesn't have them. |
| `kb/tests/test_live_units.py`, `test_telemetry.py`, `test_zone_parsing.py` | Readings in different units and forms from both cables, and manual range rows. | The same reading converts to the same value and verdict either way, and manual ranges parse correctly. |
| `kb/tests/test_sanity_check.py`, `test_drive_file.py` | Bad case data and interrupted drive files. | DATA CHECK flags what it should, and a drive file survives a crash. |

Earlier, the SSM code was also run against a simulated Subaru ECU (SYS ID A11001 with P0303 and P0304 set). It decoded
67 live values and both codes, and the simulator checked that no command other than a read was sent
(`app/ssm/README.md`).

## Whole-fleet simulation

`sim/fleet_sim.py` runs simulated cars from every make DB you've built through the app's own code, with no car,
cable or model:

    python3 sim/fleet_sim.py [--makes subaru,honda,toyota] [--per-make 6]

For each make it picks a few real cars from that make's own vehicle table, so no one car is built in. For each car it:

- makes a synthetic VIN (the make's real manufacturer prefix, a valid check digit and year code) and checks that the
  app's offline VIN decoder sends it to the right make DB and year;
- picks trouble codes from the car's own diagnostic pages and baked cards, and checks that each one has a description,
  finds its card and pages, and that cylinder, bank and sensor numbers match the SAE code structure;
- looks up a few common specs;
- builds a seeded telemetry scenario (healthy idle, cold start, lean, overheating, not charging, weak vacuum, dead O2
  sensor, open sensor circuit, readings that contradict each other), encodes the values into OBD-II bytes straight
  from the SAE J1979 standard rather than from the app's own tables, then runs those bytes through the same decode,
  units, manual-range judging and DATA CHECK as a real read;
- checks that every OBDb signal for the car decodes at its extremes;
- runs the whole case through DATA CHECK and common issues.

Once per make it also checks that the model names a VIN decode fills in can be picked on Intake, that every baked
card can be reached from some car, and that torque rows agree in N·m and ft-lb. For Subaru it compares the SSM
logger's conversions with FreeSSM's table for the same addresses. The report goes under `logs/`, which stays private
(the VINs are fake, but problem lines quote manual text).

Why: one run touches every make the same way, so a bug that only shows up on a Honda, or on a 1998 VIN, or on a card
nobody can reach, turns up on the desk instead of in someone's driveway. The cars and pages come from the real
databases, so the tests aren't made-up data checking made-up data.

## Testing the diagnosis, not just the link

| Tool | What it does | Why |
|---|---|---|
| `tools/verdict_ab.py` | Picks real owner threads where the owner confirmed the fix, hides the fix, runs the case through the Home app's own code path with a given model, and scores where the real fix lands in the ranking. | Comparing models on real repairs across many makes, not on how an answer sounds. This is how Qwen4 was chosen ([BENCHMARK_QWEN4.md](BENCHMARK_QWEN4.md)). |
| `sim/scenario.py` | Loads one of those real owner threads into the Home app as a case of its own (`list`, `load N`, `answer N`), in a separate case file (point `session_db` in `app/config.json` at it) so your real cases aren't touched. You work the case yourself, then read what the owner said fixed it. | Trying the app by hand on real repairs from many makes, and judging the answer against what actually fixed the car rather than against a case I wrote. |
| `tools/model_ab.py` | Sends a held-out set of prompts to two or more models the way the app does, and measures speed and source-check accuracy. | A quick check before switching a model. |
| `tools/bench_run.py` | Runs a build step and records wall time, CPU, memory and GPU use. | The numbers in [BUILD_ESTIMATES.md](BUILD_ESTIMATES.md). |
| `sim/run_sim.py`, `sim/blind_grade.py` | Runs the real Home app headless on a fixed set of cases with a chosen model, logs every call, then grades the answers without knowing which model wrote them. | Comparing models, or a fine-tuned model against its base, inside the actual app and without bias from the grader. |

These are also how the fine-tuned deck models get checked: the fleet simulation and tests run before training data
is built, and `run_sim.py` and `blind_grade.py` compare the trained model with the base one afterwards. The full list
of simulators and their commands is in [sim/README.md](../sim/README.md); the training side is in
[FINETUNING_PIPELINE.md](FINETUNING_PIPELINE.md#6-offline-ecu-emulators-simulators-tests-and-real-world-feedback).

Limits: the simulated cars use made-up values and only the protocols listed above. They prove the code decodes and
refuses what it should; they don't prove a given real car answers the same way. Real-car use so far is the 2002
Forester (KKL and EX) and the 2003 Tahoe (EX, J1850 VPW).
