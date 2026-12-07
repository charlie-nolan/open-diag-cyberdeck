# Offline Simulators, ECU Emulators & Evaluation Harnesses (`sim/`)

Everything here tests, stresses, and benchmarks the diagnostic pipeline **without needing a physical car, adapter cable, or paid cloud calls** (except optional blind judging with `claude -p`).

For dataset builders, runtime parity engines, and Colab multi-stage training commands, see **[`finetune/README.md`](../finetune/README.md)** and **[`docs/FINETUNING_PIPELINE.md`](../docs/FINETUNING_PIPELINE.md)**.

---

## 1. Simulator & Emulator Inventory

| Component | Path | What It Simulates / Tests | Typical Command |
|---|---|---|---|
| **52-Make Fleet Simulator** | [`sim/fleet_sim.py`](fleet_sim.py) & [`kb/tests/test_sim_fleet.py`](../kb/tests/test_sim_fleet.py) | Samples vehicles across all make DBs, generates valid check-digit VINs, decodes/resolves `Retriever` code/card/spec lookups, runs SAE J2012 conflict checks, encodes J1979 bytes independently through `obd_all.decode` → `live_data` → `telemetry_ref.judge` → `sanity_check` → `obdb_signals` → `common_issues`, and checks Subaru FreeSSM conversions | `python3 sim/fleet_sim.py [--makes subaru,honda,toyota] [--per-make 6]` |
| **Headless Qt App Simulator & Blind Grader** | [`sim/run_sim.py`](run_sim.py), [`sim/blind_grade.py`](blind_grade.py), [`cases_set1.json`](cases_set1.json), [`cases_set2_blind.json`](cases_set2_blind.json) | Launches `CyberdeckApp` under `QT_QPA_PLATFORM=offscreen`, fills Intake from 20+20 held-out test cases, executes `DATA CHECK`, runs model inference (`ollama`, `claude`, or local Hugging Face `hf` 4-bit checkpoint), logs retrieval/citation/timing telemetry, and blind-grades shuffled A/B outputs `0–2` | `QT_QPA_PLATFORM=offscreen python3 sim/run_sim.py --kb-dir kb --cases sim/cases_set2_blind.json --backend hf --hf-path <model_dir> --run ft_v2 --out sim/scratch/ft_v2.jsonl` |
| **Hands-On Multi-Make GUI Scenario Loader** | [`sim/scenario.py`](scenario.py) | Loads 16 seeded, real confirmed-fix multi-make forum threads into an isolated `scenario_session.db` for manual interactive walkthroughs and answer checking | `python3 sim/scenario.py list` / `load N` / `answer N` |
| **Manual-Led Agent & `FakeCar` Harness** | [`sim/diagent/`](diagent/README.md) & [`sim/diagent_model_ab.py`](diagent_model_ab.py) | Standalone manual-led tool-calling agent simulator (`FakeCar` time-series `watch_live`, `ScriptedHuman`, `ScriptedModel`, unit/number claim gate, OpenAI/llama.cpp A/B runner). Kept cleanly isolated here while `app/` remains the single production GUI | `python3 -m sim.diagent test` / `python3 sim/diagent_model_ab.py --openai http://127.0.0.1:8080/v1 <model>` |
| **PTY ELM327 Multi-Protocol Emulator** | [`kb/tests/test_obd_all.py`](../kb/tests/test_obd_all.py) | Virtual serial `pty` wired through live `python-obd` and `app/obd_all.py`: `ISO 9141-2`, `J1850 VPW`, CAN (`ISO 15765-4`) multi-frame ISO-TP, wideband O2, PIDs past `0x5F`, TCM (`7E9`), and Mode 06 decoding | `python3 -m pytest kb/tests/test_obd_all.py` |
| **OBDb CAN Extended-PID Emulator** | [`kb/tests/test_obdb.py`](../kb/tests/test_obdb.py) | PTY CAN ELM327 answering Service `21`/`22` header-switched (`ATSH`/`ATCRA`/`ATFCSM`) requests through `app/obd_all.read_obdb` and `app/obdb_signals.py`, plus out-of-range gating and write-command refusal checks | `python3 -m pytest kb/tests/test_obdb.py` |
| **OBDLink EX `STN2230` J1850 VPW Emulator** | [`makes/tests/fake_vpw.py`](../makes/tests/fake_vpw.py) | Pure-Python GM J1850 VPW CRC-framed adapter (`68 6A F1` Mode 01/03/07/09 VIN + `6C 10 F1` GM Mode `22` enhanced PIDs and `0x7F` negative responses) | `python3 makes/gm_live.py --fake scan` |
| **Subaru SSM2 Capability Emulator** | [`kb/tests/test_ssm_live.py`](../kb/tests/test_ssm_live.py) | Synthetic SSM2 `0xBF` capability bitmaps built from FreeSSM tables ([`app/ssm/freessm_ssm2_tables.json`](../app/ssm/freessm_ssm2_tables.json)) testing `ssm2_capabilities` and `ssm_reader` | `python3 -m pytest kb/tests/test_ssm_live.py` |

---

## 2. How Simulators Tie Into Fine-Tuning

The offline simulator suite closes the loop around **[`finetune/README.md`](../finetune/README.md)** before dataset generation and after Colab training:

1. **Before building training data (`finetune/build_multimode_dataset.py`):**
   - Run `python3 -m pytest` (exercising `test_obd_all.py`, `test_obdb.py`, `test_ssm_live.py`, `test_workflow.py`, `test_faithfulness.py`, `test_wildcard_check.py`, `test_sanity_check.py`) to guarantee protocol decoders, deterministic manual parsers, and hallucination/unit validators are green.
   - If you have local make databases built, run `python3 sim/fleet_sim.py` across all makes to catch VIN year-code edge cases, `telem_zone` mis-parses, `DATA CHECK` false positives, or SAE description conflicts **before** teachers distill them into SFT rows.
2. **After Colab SFT + Stratified On-Policy DPO (`colab/cyberdeck_colab_multistage_finetune.ipynb`):**
   - Benchmark the merged checkpoint offscreen inside the real Qt app against base weights using `sim/run_sim.py` (`--backend hf` or `--backend ollama`), then blind-score shuffled A/B outputs with `sim/blind_grade.py`.
   - Stress-test strict number/unit/step grounding in tool-calling loops against a local `llama-server` using `sim/diagent_model_ab.py --openai http://127.0.0.1:8080/v1 <model>`.
   - Walk real multi-make confirmed cases manually in the UI via `sim/scenario.py`, while field usage logs real shop confirm/rule-out sessions to `logs/diag_feedback.jsonl` for the next DPO round.
