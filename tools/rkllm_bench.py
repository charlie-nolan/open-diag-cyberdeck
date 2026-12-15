#!/usr/bin/env python3
"""Time each .rkllm model on the deck's NPU by itself, outside the app: the same short prompt, 128 new tokens.
Prints load time, wait for the first token and the streaming rate per model, so a slow app answer can be told
apart from a slow model file.

    cd ~/subaru_cyberdeck && venv/bin/python tools/rkllm_bench.py              # every models/rkllm/*.rkllm
    cd ~/subaru_cyberdeck && venv/bin/python tools/rkllm_bench.py FILE ...     # just these
"""
import glob
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "app"))
from llm_backend import RKLLMModel  # noqa: E402

LIBS = [os.path.join(ROOT, "rknn-llm/rkllm-runtime/Linux/librkllm_api/aarch64/librkllmrt.so"), "/usr/lib/librkllmrt.so"]
PROMPT = "Explain in plain words what a catalytic converter does and how a mechanic tests one."


def bench(path, lib):
    t = time.time()
    m = RKLLMModel(path, lib, system_prompt="You are a helpful mechanic.", max_context_len=4096)
    load = time.time() - t
    first, n = [None], [0]

    def tok(_):
        if first[0] is None:
            first[0] = time.time()
        n[0] += 1
    t0 = time.time()
    m.generate(PROMPT, tok, max_new_tokens=128)
    end = time.time()
    m.release()
    rate = (n[0] - 1) / (end - first[0]) if first[0] and n[0] > 1 else 0.0
    print(f"{os.path.basename(path)}: load {load:.1f} s, first token {(first[0] or end) - t0:.1f} s, "
          f"{n[0]} pieces, {rate:.1f} pieces/s", flush=True)


def main():
    lib = next((p for p in LIBS if os.path.isfile(p)), None)
    if not lib:
        sys.exit("librkllmrt.so not found")
    files = sys.argv[1:] or sorted(glob.glob(os.path.join(ROOT, "models/rkllm/*.rkllm")))
    for f in files:
        try:
            bench(f, lib)
        except Exception as e:
            print(f"{os.path.basename(f)}: failed: {e}", flush=True)


if __name__ == "__main__":
    main()
