#!/usr/bin/env python3
"""
Convert Qwen3 Hugging Face models to .rkllm for the Orange Pi 5 (RK3588 NPU).

Runs on the x86-64 Linux desktop, NOT on the Pi, inside the venv that has rkllm-toolkit
installed (the toolkit wheel must be the same version as the Pi runtime: v1.3.1).

  python tools/export_qwen3_rkllm.py                 # all presets (fast + deep + think)
  python tools/export_qwen3_rkllm.py --only fast     # just Qwen3-1.7B
  python tools/export_qwen3_rkllm.py --hf Qwen/Qwen3-8B --name Qwen3-8B   # any other model

Output goes to models/rkllm/<name>_W8A8_RK3588.rkllm, which is where
app/config.json looks. Copy that folder to the Pi.

RAM: float32 export needs roughly 4-5x the model's fp16 size in system RAM
(1.7B ~ 16 GB, 4B ~ 32 GB). Use --dtype bfloat16 if the desktop runs out of memory.
"""
import argparse
import json
import os
import random
import sqlite3
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PRESETS = {
    "fast": ("Qwen/Qwen3-1.7B", "Qwen3-1.7B"),
    "deep": ("Qwen/Qwen3-4B-Instruct-2507", "Qwen3-4B-Instruct-2507"),
    "think": ("Qwen/Qwen3-4B-Thinking-2507", "Qwen3-4B-Thinking-2507"),
    "8b": ("Qwen/Qwen3-8B", "Qwen3-8B"),
    "9b": ("Qwen/Qwen3.5-9B", "Qwen3.5-9B"),
}
QUESTIONS = [
    "What does this section of the service manual say, and what should I check first?",
    "Summarise the procedure below as numbered steps.",
    "Which parts and specs are mentioned below?",
    "Based on the manual excerpt below, what is the most likely cause and the next test?",
]


def chat(user, hf_id="", tok=None):
    if tok is not None:
        return tok.apply_chat_template(
            [{"role": "system", "content": "You are an automotive diagnostic assistant."},
             {"role": "user", "content": user}],
            tokenize=False, add_generation_prompt=True, enable_thinking=False,
        )
    low = (hf_id or "").lower()
    is_4b_nont = ("instruct" in low and "2507" in low) or ("qwen3-4b-diag" in low)
    tail = "" if is_4b_nont else "<think>\n\n</think>\n\n"
    return (f"<|im_start|>system\nYou are an automotive diagnostic assistant.<|im_end|>\n"
            f"<|im_start|>user\n{user}<|im_end|>\n<|im_start|>assistant\n{tail}")


def _ckpt_complete(local):
    if not os.path.isfile(os.path.join(local, "config.json")):
        return False
    idx_p = os.path.join(local, "model.safetensors.index.json")
    if os.path.isfile(idx_p):
        shards = set(json.load(open(idx_p, encoding="utf-8")).get("weight_map", {}).values())
        return bool(shards) and all(
            os.path.isfile(os.path.join(local, s)) and os.path.getsize(os.path.join(local, s)) > 100_000_000
            for s in shards
        )
    single = os.path.join(local, "model.safetensors")
    return os.path.isfile(single) and os.path.getsize(single) > 100_000_000


def build_calibration(path, knowledge_db, n=48, hf_id="", tok=None):
    """Quantization calibration set from real FSM text, so RKLLM scales fit this domain."""
    samples = []
    if os.path.isfile(knowledge_db):
        con = sqlite3.connect(f"file:{knowledge_db}?mode=ro", uri=True)
        rows = con.execute("SELECT content FROM manual_chunks WHERE length(content) > 400 "
                           "ORDER BY random() LIMIT ?", (n,)).fetchall()
        con.close()
        for (content,) in rows:
            text = content[:1200]
            cut = len(text) // 2
            samples.append({"input": chat(f"{random.choice(QUESTIONS)}\n\n{text[:cut]}", hf_id=hf_id, tok=tok),
                            "target": text[cut:]})
    if not samples:
        print(f"  (no {knowledge_db}; using a tiny generic calibration set)")
        for q in ("How do I read a trouble code with a scan tool?", "How do I check fuel trims?",
                  "What does a coolant temperature sensor do?"):
            samples.append({"input": chat(q, hf_id=hf_id, tok=tok), "target": "Start with the cheapest checks first."})
    with open(path, "w") as f:
        json.dump(samples, f, ensure_ascii=False, indent=1)
    print(f"  calibration set: {len(samples)} samples -> {path}")


def _prepare_model_calib(raw_json, model_dir, out_json, hf_id):
    try:
        from transformers import AutoTokenizer
        tok = AutoTokenizer.from_pretrained(model_dir)
    except Exception:
        tok = None
    data = json.load(open(raw_json, encoding="utf-8"))
    if not data or not isinstance(data, list):
        return raw_json
    if "messages" in data[0]:
        rendered = []
        for row in data[:64]:
            ms = row.get("messages") or []
            if len(ms) >= 2 and tok is not None:
                inp = tok.apply_chat_template(ms[:2], tokenize=False, add_generation_prompt=True, enable_thinking=False)
            elif len(ms) >= 2:
                inp = chat(ms[1].get("content", ""), hf_id=hf_id)
            else:
                inp = row.get("input", "")
            rendered.append({"input": inp, "target": (row.get("target") or "")[:600]})
        with open(out_json, "w", encoding="utf-8") as cf:
            json.dump(rendered, cf, ensure_ascii=False, indent=1)
        return out_json
    return raw_json


def export(hf_id, name, args, dataset):
    from rkllm.api import RKLLM

    plat = args.platform.upper()
    if plat == "RK3588" and args.quant.lower().startswith("w4a16"):
        print("  ERROR: RK3588 supports only w8a8 / w8a8_g128 / w8a8_g256 / w8a8_g512 (w4a16* is RK3576 only).")
        return 1
    qtag = args.quant.upper()
    out = os.path.join(args.out, f"{name}_{qtag}_{args.platform}.rkllm")
    if os.path.isfile(out) and not args.force:
        print(f"  exists, skipping (use --force to rebuild): {out}")
        return 0
    local = hf_id if os.path.isdir(hf_id) else os.path.join(args.hf_dir, name)
    if not _ckpt_complete(local):
        from huggingface_hub import snapshot_download
        print(f"  downloading {hf_id} -> {local}")
        snapshot_download(repo_id=hf_id, local_dir=local)

    cal_for_model = _prepare_model_calib(dataset, local, os.path.join(args.out, f".calib_{name}.json"), hf_id)
    algo = args.algo or ("grq" if (plat != "RK3588" and args.quant.lower().startswith("w4")) else "normal")
    llm = RKLLM()
    ret = llm.load_huggingface(model=local, model_lora=None, device=args.device, dtype=args.dtype,
                               custom_config=None, load_weight=True)
    if ret != 0:
        print(f"  load failed ({ret})")
        return ret
    ret = llm.build(do_quantization=True, optimization_level=1, quantized_dtype=args.quant.lower(),
                    quantized_algorithm=algo, target_platform=args.platform, num_npu_core=3,
                    extra_qparams=None, dataset=cal_for_model, hybrid_rate=0, max_context=args.max_context)
    if ret != 0:
        print(f"  build failed ({ret})")
        return ret
    ret = llm.export_rkllm(out)
    print(f"  {'wrote ' + out if ret == 0 else 'export failed (%d)' % ret}")
    return ret


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--only", choices=sorted(PRESETS), help="export just one preset")
    ap.add_argument("--hf", help="Hugging Face model id or local merged HF folder")
    ap.add_argument("--name", help="output name for --hf (default: last part of the id)")
    ap.add_argument("--out", default=f"{ROOT}/models/rkllm")
    ap.add_argument("--hf-dir", default=f"{ROOT}/models/hf")
    ap.add_argument("--knowledge-db", default=f"{ROOT}/test_subaru_knowledge.db")
    ap.add_argument("--calib-json", help="optional custom JSON calibration dataset (skips knowledge-db sampling)")
    ap.add_argument("--quant", default="W8A8_G128", help="RKLLM quantized_dtype (RK3588: W8A8, w8a8_g128; RK3576: w4a16_g128)")
    ap.add_argument("--algo", default="", help="RKLLM quantized_algorithm (default: grq for w4* on RK3576, else normal)")
    ap.add_argument("--device", default="cpu", choices=["cpu", "cuda"])
    ap.add_argument("--dtype", default="float32", choices=["float32", "float16", "bfloat16"])
    ap.add_argument("--platform", default="RK3588")
    ap.add_argument("--max-context", type=int, default=4096)
    ap.add_argument("--force", action="store_true", help="rebuild even if the .rkllm exists")
    args = ap.parse_args()

    try:
        import importlib
        importlib.import_module("rkllm.api")
    except ImportError:
        sys.exit("rkllm-toolkit is not installed in this Python. Activate the venv that has it "
                 "(pip install rkllm_toolkit-1.3.1-*.whl from rknn-llm/rkllm-toolkit/).")

    if args.hf:
        jobs = [(args.hf, args.name or args.hf.rstrip("/").split("/")[-1])]
    else:
        jobs = [PRESETS[args.only]] if args.only else list(PRESETS.values())

    os.makedirs(args.out, exist_ok=True)
    os.makedirs(args.hf_dir, exist_ok=True)
    dataset = args.calib_json or os.path.join(args.out, "data_quant.json")
    if not args.calib_json:
        build_calibration(dataset, args.knowledge_db)

    failed = 0
    for hf_id, name in jobs:
        print(f"== {hf_id}")
        failed += export(hf_id, name, args, dataset) != 0
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
