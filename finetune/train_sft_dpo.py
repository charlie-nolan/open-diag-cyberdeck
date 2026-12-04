#!/usr/bin/env python3
"""
Two-stage SFT + DPO hyperfine-tuning for Cyberdeck RKLLM models (runs in ~/lora-env):
  Stage 1: QLoRA SFT (r=32, alpha=64, NEFTune=5.0, assistant-only loss, 4096 ctx, enable_thinking=False)
  Stage 2: Merge SFT -> QLoRA DPO (beta=0.1, on-policy + contrast preference pairs)
  Stage 3: Merge DPO into full BF16 HuggingFace weights ready for blind eval + rkllm-toolkit v1.3.1 export.
"""
import argparse
import gc
import json
import os
import random
import shutil
import time
import torch
from datasets import Dataset
from peft import LoraConfig, PeftModel
from transformers import AutoModelForCausalLM, AutoModelForImageTextToText, AutoTokenizer, BitsAndBytesConfig
from trl import DPOConfig, DPOTrainer, SFTConfig, SFTTrainer


def lora_targets(model_path):
    base = ["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"]
    if "qwen3.5" in model_path.lower() or "qwen3_5" in model_path.lower():
        return base + ["in_proj_qkv", "in_proj_z", "in_proj_b", "in_proj_a", "out_proj"]
    return base


def _load_model(model_path, **kwargs):
    if "qwen3.5" in model_path.lower() or "qwen3_5" in model_path.lower():
        return AutoModelForImageTextToText.from_pretrained(model_path, **kwargs)
    return AutoModelForCausalLM.from_pretrained(model_path, **kwargs)


def _tok_len(tok, msgs):
    enc = tok.apply_chat_template(msgs, tokenize=True, enable_thinking=False)
    return len(enc["input_ids"]) if hasattr(enc, "keys") else len(enc)


def load_sft_dataset(tok, primary_path, mix_path, mix_ratio, max_len, seed):
    rng = random.Random(seed)
    prim = [json.loads(ln)["messages"] for ln in open(primary_path, encoding="utf-8") if ln.strip()]
    mix = [json.loads(ln)["messages"] for ln in open(mix_path, encoding="utf-8") if ln.strip()] if mix_path and os.path.isfile(mix_path) else []
    rng.shuffle(mix)
    n_mix = int(len(prim) * mix_ratio)
    combined = prim + mix[:n_mix]
    rng.shuffle(combined)

    rows = []
    dropped = 0
    for m in combined:
        n = _tok_len(tok, m)
        if n <= max_len:
            rows.append({"prompt": m[:-1], "completion": m[-1:], "chat_template_kwargs": {"enable_thinking": False}})
        else:
            dropped += 1
    print(f"[SFT] Loaded {len(rows)} examples (<= {max_len} tok; dropped {dropped} long; primary={len(prim)}, mix={min(len(mix), n_mix)})", flush=True)
    return Dataset.from_list(rows)


def load_dpo_dataset(tok, dpo_path, max_len, seed):
    rng = random.Random(seed)
    raw = [json.loads(ln) for ln in open(dpo_path, encoding="utf-8") if ln.strip()]
    rng.shuffle(raw)
    rows = []
    for r in raw:
        p = tok.apply_chat_template(r["prompt"], tokenize=False, add_generation_prompt=True, enable_thinking=False)
        c = r["chosen"][0]["content"] + tok.eos_token
        j = r["rejected"][0]["content"] + tok.eos_token
        if len(tok.encode(p)) + max(len(tok.encode(c)), len(tok.encode(j))) <= max_len:
            rows.append({"prompt": p, "chosen": c, "rejected": j})
    print(f"[DPO] Loaded {len(rows)} preference pairs (<= {max_len} tok)", flush=True)
    return Dataset.from_list(rows)


def merge_adapter_cpu(base_path, adapter_dir, out_dir, tok):
    print(f"[merge] Merging {adapter_dir} into {base_path} -> {out_dir}", flush=True)
    base = _load_model(base_path, dtype=torch.bfloat16, device_map={"": "cpu"})
    merged = PeftModel.from_pretrained(base, adapter_dir).merge_and_unload()
    if hasattr(merged, "generation_config") and merged.generation_config is not None:
        merged.generation_config.eos_token_id = list(dict.fromkeys([i for i in (tok.eos_token_id, tok.pad_token_id) if isinstance(i, int)]))
    os.makedirs(out_dir, exist_ok=True)
    merged.save_pretrained(out_dir, safe_serialization=True)
    tok.save_pretrained(out_dir)
    del merged, base
    gc.collect()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True, help="Local HF model directory")
    ap.add_argument("--name", required=True, help="Output model name, e.g. Qwen3-4B-Diag")
    ap.add_argument("--primary-sft", required=True)
    ap.add_argument("--mix-sft", default="")
    ap.add_argument("--mix-ratio", type=float, default=0.30)
    ap.add_argument("--dpo-jsonl", default="")
    ap.add_argument("--out-root", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "out"))
    ap.add_argument("--rank", type=int, default=32)
    ap.add_argument("--epochs", type=int, default=2)
    ap.add_argument("--lr", type=float, default=8e-5)
    ap.add_argument("--dpo-lr", type=float, default=1.5e-5)
    ap.add_argument("--max-len", type=int, default=4096)
    ap.add_argument("--seed", type=int, default=20261201)
    a = ap.parse_args()

    work_dir = os.path.join(a.out_root, f"{a.name}_work")
    sft_adapter = os.path.join(work_dir, "sft_adapter")
    sft_merged = os.path.join(work_dir, "sft_merged")
    dpo_adapter = os.path.join(work_dir, "dpo_adapter")
    final_dir = os.path.join(a.out_root, f"{a.name}-hf")
    os.makedirs(work_dir, exist_ok=True)

    tok = AutoTokenizer.from_pretrained(a.base)
    if tok.pad_token is None:
        tok.pad_token = tok.eos_token

    bnb = BitsAndBytesConfig(
        load_in_4bit=True, bnb_4bit_quant_type="nf4",
        bnb_4bit_compute_dtype=torch.bfloat16, bnb_4bit_use_double_quant=True,
    )
    t_mods = lora_targets(a.base)
    peft_cfg = LoraConfig(
        r=a.rank, lora_alpha=a.rank * 2, lora_dropout=0.05, task_type="CAUSAL_LM",
        target_modules=t_mods,
    )

    if not os.path.isfile(os.path.join(sft_merged, "config.json")):
        t0 = time.time()
        ds_sft = load_sft_dataset(tok, a.primary_sft, a.mix_sft, a.mix_ratio, a.max_len, a.seed)
        model = _load_model(a.base, quantization_config=bnb, dtype=torch.bfloat16, device_map={"": 0})
        cfg = SFTConfig(
            output_dir=sft_adapter,
            num_train_epochs=a.epochs,
            learning_rate=a.lr,
            lr_scheduler_type="cosine",
            warmup_steps=10,
            optim="paged_adamw_8bit",
            per_device_train_batch_size=1,
            gradient_accumulation_steps=16,
            gradient_checkpointing=True,
            bf16=True,
            neftune_noise_alpha=5.0,
            logging_steps=10,
            save_strategy="epoch",
            max_length=a.max_len,
            completion_only_loss=True,
            report_to=[],
            seed=a.seed,
        )
        tr = SFTTrainer(model=model, args=cfg, train_dataset=ds_sft, processing_class=tok, peft_config=peft_cfg)
        tr.train()
        tr.save_model(sft_adapter)
        print(f"[{a.name}] SFT finished in {(time.time()-t0)/60:.1f} min", flush=True)
        del tr, model
        gc.collect()
        torch.cuda.empty_cache()
        merge_adapter_cpu(a.base, sft_adapter, sft_merged, tok)

    if a.dpo_jsonl and os.path.isfile(a.dpo_jsonl) and os.path.getsize(a.dpo_jsonl) > 100:
        t1 = time.time()
        ds_dpo = load_dpo_dataset(tok, a.dpo_jsonl, a.max_len, a.seed)
        if len(ds_dpo) >= 20:
            model = _load_model(sft_merged, quantization_config=bnb, dtype=torch.bfloat16, device_map={"": 0})
            dpo_peft = LoraConfig(
                r=16, lora_alpha=32, lora_dropout=0.05, task_type="CAUSAL_LM",
                target_modules=t_mods,
            )
            dpo_cfg = DPOConfig(
                output_dir=dpo_adapter,
                num_train_epochs=1,
                learning_rate=a.dpo_lr,
                lr_scheduler_type="cosine",
                warmup_steps=5,
                optim="paged_adamw_8bit",
                beta=0.1,
                per_device_train_batch_size=1,
                gradient_accumulation_steps=16,
                gradient_checkpointing=True,
                bf16=True,
                max_length=a.max_len,
                logging_steps=5,
                save_strategy="no",
                report_to=[],
                seed=a.seed,
            )
            tr = DPOTrainer(model=model, ref_model=None, args=dpo_cfg, train_dataset=ds_dpo, processing_class=tok, peft_config=dpo_peft)
            tr.train()
            tr.save_model(dpo_adapter)
            print(f"[{a.name}] DPO finished in {(time.time()-t1)/60:.1f} min", flush=True)
            del tr, model
            gc.collect()
            torch.cuda.empty_cache()
            merge_adapter_cpu(sft_merged, dpo_adapter, final_dir, tok)
        else:
            shutil.copytree(sft_merged, final_dir, dirs_exist_ok=True)
    else:
        shutil.copytree(sft_merged, final_dir, dirs_exist_ok=True)

    shutil.rmtree(sft_merged, ignore_errors=True)
    print(f"[{a.name}] FINAL MERGED MODEL READY -> {final_dir}", flush=True)


if __name__ == "__main__":
    main()
