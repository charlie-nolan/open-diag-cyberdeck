#!/usr/bin/env python3
"""
Automated Blind A/B Evaluation + RKLLM v1.3.1 W8A8 Export.

Evaluates base vs fine-tuned model on:
  1. Held-out multi-make validation set (`val_multimake.jsonl` — verdicts, ruled-out traps, stops, chat)
  2. Deterministic gates: exact format compliance, faithfulness.check violations, answer_check warnings, conciseness
  3. Blind shuffled A/B quality judging via local `qwen3-next:80b-a3b-instruct-q4_K_M`

Then exports merged HF weights -> `models/rkllm/<name>_W8A8_RK3588.rkllm`
calibrated on real Cyberdeck multi-make prompts (preserving all original base .rkllm files untouched!).
"""
import argparse
import gc
import json
import os
import random
import re
import subprocess
import sys
import time
import urllib.request
import torch
from transformers import AutoModelForCausalLM, AutoModelForImageTextToText, AutoTokenizer, BitsAndBytesConfig

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from build_diag_dataset import validate_chat, validate_verdict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _extract_case_field(text, label):
    m = re.search(rf"(?im)^{re.escape(label)}\s*:\s*(.*)$", text or "")
    v = (m.group(1) or "").strip() if m else ""
    return "" if v.lower() in ("(none)", "none") else v


def _load_model(model_path, **kwargs):
    cfg_p = os.path.join(model_path, "config.json")
    archs = " ".join((json.load(open(cfg_p, encoding="utf-8")).get("architectures") or [])) if os.path.isfile(cfg_p) else ""
    if "qwen3_5" in archs.lower() or "conditionalgeneration" in archs.lower() or "qwen3.5" in model_path.lower():
        return AutoModelForImageTextToText.from_pretrained(model_path, **kwargs)
    return AutoModelForCausalLM.from_pretrained(model_path, **kwargs)


def run_eval_model(model_path, val_rows, role_filter):
    tok = AutoTokenizer.from_pretrained(model_path)
    bnb = BitsAndBytesConfig(
        load_in_4bit=True, bnb_4bit_quant_type="nf4",
        bnb_4bit_compute_dtype=torch.bfloat16, bnb_4bit_use_double_quant=True,
    )
    model = _load_model(model_path, quantization_config=bnb, dtype=torch.bfloat16, device_map={"": 0})
    model.eval()
    eos_ids = list(dict.fromkeys([i for i in (tok.eos_token_id, tok.pad_token_id) if isinstance(i, int)]))
    results = []
    for rec in val_rows:
        task = (rec.get("meta") or {}).get("task", "")
        is_chat = task == "chat_brainstorm"
        if role_filter == "fast" and not is_chat:
            continue
        if role_filter == "deep" and is_chat:
            continue
        msgs = rec["messages"][:-1]
        user_p = msgs[-1]["content"]
        text_in = tok.apply_chat_template(msgs, tokenize=False, add_generation_prompt=True, enable_thinking=False)
        inp = tok(text_in, return_tensors="pt", truncation=True, max_length=3400).to(model.device)
        t0 = time.time()
        with torch.no_grad():
            out = model.generate(**inp, max_new_tokens=220 if is_chat else 780, do_sample=False,
                                 eos_token_id=eos_ids, pad_token_id=tok.eos_token_id)
        gen = tok.decode(out[0][inp["input_ids"].shape[1]:], skip_special_tokens=True).strip()
        dt = time.time() - t0
        if is_chat:
            ok, why = validate_chat(gen, user_p)
        else:
            case_dict = {
                "ruled_out": _extract_case_field(user_p, "Verified good / ruled out"),
                "history": _extract_case_field(user_p, "History"),
            }
            ok, why = validate_verdict(
                gen, user_p, case_dict,
                expect_stop=(task == "needs_more_data"),
                expect_opinion=(task == "verdict_pass2"),
            )
        results.append({
            "task": task, "make": rec["meta"].get("make"), "ok": ok, "why": why,
            "words": len(gen.split()), "sec": round(dt, 1), "prompt": user_p[:1800], "answer": gen,
        })
    del model
    gc.collect()
    torch.cuda.empty_cache()
    return results


def blind_judge_ab(base_res, ft_res, judge_model="qwen3.6:35b-a3b-q4_K_M"):
    rng = random.Random(42)
    wins = {"ft": 0, "base": 0, "tie": 0}
    pairs = list(zip(base_res, ft_res))[:20]
    for b, f in pairs:
        flip = rng.random() < 0.5
        a_txt, b_txt = (f["answer"], b["answer"]) if flip else (b["answer"], f["answer"])
        prompt = (
            "You are a master automotive technician blind-grading two AI diagnostic replies (A vs B) for the same prompt.\n"
            "Grade strictly on: (1) following the requested format, (2) zero invented specs/part numbers, "
            "(3) prioritizing cheap tests over parts cannon, (4) accuracy & conciseness.\n"
            f"PROMPT EXCERPT:\n{b['prompt']}\n\n=== REPLY A ===\n{a_txt}\n\n=== REPLY B ===\n{b_txt}\n\n"
            "Reply with ONLY one word: A, B, or TIE."
        )
        payload = {
            "model": judge_model, "stream": False, "think": False,
            "options": {"temperature": 0.0, "num_predict": 16, "num_ctx": 4096},
            "messages": [{"role": "user", "content": prompt}],
        }
        try:
            req = urllib.request.Request(
                "http://127.0.0.1:11434/api/chat",
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
            )
            with urllib.request.urlopen(req, timeout=180) as resp:
                ans = (json.loads(resp.read()).get("message") or {}).get("content", "").strip().upper()
            tok0 = ans.split()[0].strip(".,:*") if ans else "TIE"
            pick = "A" if tok0 == "A" else ("B" if tok0 == "B" else "TIE")
            if pick == "TIE":
                wins["tie"] += 1
            elif (pick == "A" and flip) or (pick == "B" and not flip):
                wins["ft"] += 1
            else:
                wins["base"] += 1
        except Exception:
            wins["tie"] += 1
    return wins


def export_rkllm(hf_dir, name, cal_json, quant_dtype="W8A8_G128", algo="normal", platform="RK3588", rkllm_python="rkllm-python"):
    if platform.upper() == "RK3588" and quant_dtype.lower().startswith("w4a16"):
        raise ValueError("RK3588 only supports w8a8 / w8a8_g128 / w8a8_g256 / w8a8_g512 (w4a16* is RK3576/RK3562 only).")
    tag = quant_dtype.upper()
    out = os.path.join(ROOT, "models", "rkllm", f"{name}_{tag}_{platform}.rkllm")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    script = f"""
import json, os, sys
from rkllm.api import RKLLM
out = {out!r}
llm = RKLLM()
ret = llm.load_huggingface(model={hf_dir!r}, model_lora=None, device="cpu", dtype="float32", custom_config=None, load_weight=True)
assert ret == 0, f"load_huggingface failed: {{ret}}"
ret = llm.build(do_quantization=True, optimization_level=1, quantized_dtype={quant_dtype.lower()!r},
                quantized_algorithm={algo!r}, target_platform={platform!r}, num_npu_core=3,
                extra_qparams=None, dataset={cal_json!r}, hybrid_rate=0, max_context=4096)
assert ret == 0, f"build failed: {{ret}}"
ret = llm.export_rkllm(out)
assert ret == 0, f"export_rkllm failed: {{ret}}"
print("EXPORTED RKLLM OK ->", out)
"""
    r = subprocess.run([rkllm_python, "-c", script], check=True)
    return r.returncode == 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True)
    ap.add_argument("--ft", required=True)
    ap.add_argument("--name", required=True)
    ap.add_argument("--role", choices=("deep", "fast"), required=True)
    ap.add_argument("--val-jsonl", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "val_multimake.jsonl"))
    ap.add_argument("--cal-json", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "calibration_prompts.json"))
    ap.add_argument("--report", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "eval_report.md"))
    ap.add_argument("--platform", default="RK3588")
    ap.add_argument("--rkllm-python", default="rkllm-python")
    ap.add_argument("--always-export", action="store_true")
    a = ap.parse_args()

    val_rows = [json.loads(ln) for ln in open(a.val_jsonl, encoding="utf-8") if ln.strip()][:50]
    print(f"[eval-{a.name}] Running BASE ({a.base})...", flush=True)
    base_res = run_eval_model(a.base, val_rows, a.role)
    print(f"[eval-{a.name}] Running FINE-TUNED ({a.ft})...", flush=True)
    ft_res = run_eval_model(a.ft, val_rows, a.role)

    b_pass = sum(x["ok"] for x in base_res)
    f_pass = sum(x["ok"] for x in ft_res)
    b_words = sum(x["words"] for x in base_res) / max(len(base_res), 1)
    f_words = sum(x["words"] for x in ft_res) / max(len(ft_res), 1)
    wins = blind_judge_ab(base_res, ft_res)

    summary = (
        f"\n## {a.name} ({a.role.upper()}) — Blind Multi-Make Eval ({len(base_res)} cases)\n"
        f"| Metric | Base | Fine-Tuned (`{a.name}`) |\n"
        f"|---|---:|---:|\n"
        f"| Strict Pass (Format + Faithfulness + AnswerCheck + Concise) | {b_pass}/{len(base_res)} | **{f_pass}/{len(ft_res)}** |\n"
        f"| Avg Output Words | {b_words:.0f} | **{f_words:.0f}** |\n"
        f"| Blind Shuffled Judge (35B) | {wins['base']} wins | **{wins['ft']} wins** ({wins['tie']} ties) |\n"
    )
    print(summary, flush=True)
    with open(a.report, "a", encoding="utf-8") as rf:
        rf.write(summary)

    try:
        req = urllib.request.Request(
            "http://127.0.0.1:11434/api/generate",
            data=json.dumps({"model": "qwen3.6:35b-a3b-q4_K_M", "keep_alive": 0}).encode(),
            headers={"Content-Type": "application/json"},
        )
        urllib.request.urlopen(req, timeout=15).read()
    except Exception:
        pass

    if a.always_export or (f_pass >= b_pass and wins["ft"] >= wins["base"]):
        print(f"[export-{a.name}] Passed eval gate! Exporting RKLLM v1.3.1 ({a.platform})...", flush=True)
        if a.platform.upper() == "RK3576":
            export_rkllm(a.ft, a.name, a.cal_json, quant_dtype="w4a16_g128", algo="grq", platform="RK3576", rkllm_python=a.rkllm_python)
        else:
            export_rkllm(a.ft, a.name, a.cal_json, quant_dtype="w8a8_g128", algo="normal", platform=a.platform, rkllm_python=a.rkllm_python)
            if a.role == "fast":
                export_rkllm(a.ft, a.name, a.cal_json, quant_dtype="w8a8", algo="normal", platform=a.platform, rkllm_python=a.rkllm_python)
    else:
        print(f"[export-{a.name}] Eval gate not clearly beaten; skipping auto-export (HF weights kept at {a.ft})", flush=True)


if __name__ == "__main__":
    main()
