#!/usr/bin/env python3
"""Open the real cyberdeck window (app/cyberdeck_gui.py) on a llama.cpp model instead of Ollama/RKLLM, for testing a
model with the full app: the make DBs, manual search, cards, community data, source check, all screens.

    venv/bin/python tools/cyberdeck_llamacpp.py [URL]

Start llama-server first (docs/QWEN4.md has the tuned commands for an 8 GB GPU).

The settings are changed in memory only: Home mode on, home_api "llamacpp", home_llamacpp_url = URL (one model for
every role). So it behaves like Home on the PC: 3x manual text, step-by-step Final Diagnosis, local fallback when the
server is down. app/config.json is not edited. To make it permanent, set "home_api": "llamacpp" and
"home_llamacpp_url" in app/config.json instead.
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "app"))
os.chdir(os.path.join(ROOT, "app"))

url = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8080/v1"
sys.argv = [sys.argv[0]]
from ui.config import CFG  # noqa: E402

CFG.update(home=True, home_api="llamacpp", home_llamacpp_url=url)
os.environ.pop("CYBERDECK_HOME", None)
import cyberdeck_gui  # noqa: E402

print(f"cyberdeck Home on llama.cpp at {url} (config.json untouched)", flush=True)
cyberdeck_gui.main()
