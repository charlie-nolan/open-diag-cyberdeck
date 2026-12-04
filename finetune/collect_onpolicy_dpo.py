#!/usr/bin/env python3
"""
Collect real on-policy DPO preference pairs by running the stock base model (4B or 1.7B)
on a stratified subset of teacher-verified SFT prompts. Any response that fails faithfulness,
breaks format, uses lists in chat, or rambles (>1.35x teacher length) becomes a real on-policy
`rejected` sample paired against the 35B teacher's verified `chosen` sample.
"""
import argparse
import json
import os
import random
import re
import sys
import torch
from transformers import AutoModelForCausalLM, AutoModelForImageTextToText, AutoTokenizer, BitsAndBytesConfig

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from build_diag_dataset import validate_chat, validate_verdict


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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True, help="Local HF model path")
    ap.add_argument("--sft-jsonl", required=True)
    ap.add_argument("--dpo-out", required=True)
    ap.add_argument("--mode", choices=("deep", "fast"), required=True)
    ap.add_argument("--max-samples", type=int, default=200)
    ap.add_argument("--seed", type=int, default=20261201)
    a = ap.parse_args()

    rows = [json.loads(ln) for ln in open(a.sft_jsonl, encoding="utf-8") if ln.strip()]
    rng = random.Random(a.seed)
    rng.shuffle(rows)
    sample = rows[:a.max_samples]

    tok = AutoTokenizer.from_pretrained(a.base)
    if tok.pad_token is None:
        tok.pad_token = tok.eos_token
    eos_ids = list(dict.fromkeys([i for i in (tok.eos_token_id, tok.pad_token_id) if isinstance(i, int)]))
    bnb = BitsAndBytesConfig(
        load_in_4bit=True, bnb_4bit_quant_type="nf4",
        bnb_4bit_compute_dtype=torch.bfloat16, bnb_4bit_use_double_quant=True,
    )
    model = _load_model(a.base, quantization_config=bnb, dtype=torch.bfloat16, device_map={"": 0})
    model.eval()

    added = 0
    max_new = 720 if a.mode == "deep" else 180
    with open(a.dpo_out, "a", encoding="utf-8") as fout:
        for i, rec in enumerate(sample, 1):
            msgs = rec["messages"]
            prompt_msgs = msgs[:-1]
            chosen_text = msgs[-1]["content"]
            user_prompt = prompt_msgs[-1]["content"]
            task = (rec.get("meta") or {}).get("task", "")

            text_in = tok.apply_chat_template(prompt_msgs, tokenize=False, add_generation_prompt=True, enable_thinking=False)
            inp = tok(text_in, return_tensors="pt", truncation=True, max_length=3400).to(model.device)
            with torch.no_grad():
                out = model.generate(**inp, max_new_tokens=max_new, do_sample=False,
                                     eos_token_id=eos_ids, pad_token_id=tok.eos_token_id)
            gen = tok.decode(out[0][inp["input_ids"].shape[1]:], skip_special_tokens=True).strip()

            if a.mode == "fast":
                ok, why = validate_chat(gen, user_prompt)
            else:
                case_dict = {
                    "ruled_out": _extract_case_field(user_prompt, "Verified good / ruled out"),
                    "history": _extract_case_field(user_prompt, "History"),
                }
                ok, why = validate_verdict(
                    gen, user_prompt, case_dict,
                    expect_stop=(task == "needs_more_data"),
                    expect_opinion=(task == "verdict_pass2"),
                )
            bloated = (len(gen.split()) > max(620 if a.mode == "deep" else 220, int(len(chosen_text.split()) * 1.8)))
            if (not ok or bloated) and gen and gen != chosen_text:
                fout.write(json.dumps({
                    "prompt": prompt_msgs,
                    "chosen": [{"role": "assistant", "content": chosen_text}],
                    "rejected": [{"role": "assistant", "content": gen}],
                    "meta": {"source": "on_policy", "why": why if not ok else "bloated", "task": task},
                }, ensure_ascii=False) + "\n")
                fout.flush()
                added += 1
            if i % 25 == 0 or i == len(sample):
                print(f"[onpolicy-{a.mode}] {i}/{len(sample)} | collected {added} real failure pairs", flush=True)

    del model
    torch.cuda.empty_cache()
    print(f"[onpolicy-{a.mode}] Done: +{added} on-policy DPO pairs -> {a.dpo_out}", flush=True)


if __name__ == "__main__":
    main()
