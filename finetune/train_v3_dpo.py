# === v3: stronger DPO from an existing SFT model (4B), or the full chain with the stronger DPO (1.7B) ===
# Run from cyberdeck_colab_dpo_v3.ipynb (Cell 2). Reuses the helpers of train_v2_a100_fast.py unchanged; nothing
# from v2 is overwritten: v3 writes <OUT>_Stage2_DPOv3 and <OUT>_Stage3_Soup_v3 next to the v2 folders.
#
# What changed from v2 (findings 2026-12-10, TEST_RESULTS_2026-12-10.md):
#  1. v2 DPO changed 0.37% of the bf16 weights (LoRA r16, lr 1e-5, 1 epoch, bf16 merge): SFT, DPO and Soup scored
#     the same. v3: LoRA r64/alpha128, lr 5e-5, 2 epochs, warmup 10%, plus a small NLL term on the chosen answer
#     (rpo_alpha) so stronger preference steps don't drift the format; the adapter is merged in fp32.
#  2. A gate after the merge: share of weights that differ from SFT, and greedy answers on a few prompts. Below
#     MIN_CHANGED the run stops before the soup, so a no-op DPO can't ship again.
#  3. More and better-aimed pairs: every confirmed Suspects case is probed twice (temp 0.8), plus a ranking rule
#     (the owner's fix in the rollout's top 3 but not #1 while the teacher has it #1). A "merged suspect" rule was
#     tried and dropped: 204 of 305 teacher suspect names are "X or Y" style, so it would reject good answers.
#     v2's own checks still apply (format, ruled-out repeats, sources, invented numbers
#     via faithfulness.check, missed fix, length). v2's cached 4B pairs are reused (same SFT model, so on-policy).
#  4. The 140 benchmark threads (holdout_threads.json) are checked against the training rows before anything runs.
import gc, gzip, json, os, random, re, shutil, time
from collections import Counter

V2 = {'__name__': 'v2lib'}          # no TARGETS_TO_RUN here, so v2's run_all_targets() does not start
exec(open(f'{DATA_V2}/train_v2_a100_fast.py', encoding='utf-8').read(), V2)
torch = V2['torch']
Dataset, LoraConfig, PeftModel = V2['Dataset'], V2['LoraConfig'], V2['PeftModel']
SFTTrainer, SFTConfig, DPOTrainer, DPOConfig = V2['SFTTrainer'], V2['SFTConfig'], V2['DPOTrainer'], V2['DPOConfig']
AutoTokenizer, BitsAndBytesConfig, safe_open = V2['AutoTokenizer'], V2['BitsAndBytesConfig'], V2['safe_open']
W = V2['W']
load_model, ckpt_ok, mark_complete, eos_ids_for = V2['load_model'], V2['ckpt_ok'], V2['mark_complete'], V2['eos_ids_for']
merge_and_save, soup_blend_shards, stage_schedule = V2['merge_and_save'], V2['soup_blend_shards'], V2['stage_schedule']
run_stage_with_oom_fallback, lora_targets, tok_len = V2['run_stage_with_oom_fallback'], V2['lora_targets'], V2['tok_len']
rollout_failed, gt_fix_hit, is_specific_fix = V2['rollout_failed'], V2['gt_fix_hit'], V2['is_specific_fix']
MAX_LEN, NUM_WORKERS, vram_gb = V2['MAX_LEN'], V2['NUM_WORKERS'], V2['vram_gb']

SEED = 20261211


# ---------------------------------------------------------------- checks
def check_holdout(rows):
    """Stop if any training row comes from a benchmark thread (holdout_threads.json, same Drive folder)."""
    hp = f'{DATA_V2}/holdout_threads.json'
    if not os.path.isfile(hp):
        print(f'[HOLDOUT] {hp} not found: upload it from data/ to check the 140 benchmark threads stay out', flush=True)
        return
    held = {(t['make'], t['thread_id']) for t in json.load(open(hp, encoding='utf-8'))['threads']}
    bad = [r for r in rows if (r.get('make'), r.get('thread_id')) in held]
    assert not bad, f'{len(bad)} training rows come from benchmark threads, e.g. {bad[0].get("make")} {bad[0].get("thread_id")}'
    print(f'[HOLDOUT] OK: none of {len(rows):,} rows comes from the {len(held)} benchmark threads', flush=True)


def changed_share(a_dir, b_dir):
    """(changed elements, total elements, mean |a-b| over changed) between two checkpoints, shard by shard."""
    changed = total = 0
    abs_sum = 0.0
    for sh in sorted(f for f in os.listdir(a_dir) if f.endswith('.safetensors')):
        with safe_open(os.path.join(a_dir, sh), framework='pt', device='cpu') as fa, \
                safe_open(os.path.join(b_dir, sh), framework='pt', device='cpu') as fb:
            keys_b = set(fb.keys())
            for k in fa.keys():
                ta = fa.get_tensor(k)
                total += ta.numel()
                if k not in keys_b or not ta.is_floating_point():
                    continue
                d = ta.float() - fb.get_tensor(k).float()
                nz = d != 0
                c = int(nz.sum())
                changed += c
                if c:
                    abs_sum += float(d[nz].abs().sum())
    return changed, total, (abs_sum / changed if changed else 0.0)


def gt_rank(parsed, comp, fix):
    """1-3: which of the first three suspects names the owner's fix; 0: none of them."""
    for i, s in enumerate(parsed[:3], 1):
        if gt_fix_hit([s], comp, fix):
            return i
    return 0


def v3_reject_reason(row, prompt_text, gen_text):
    """v2's checks first; then the v3 ranking rule, only for Suspects answers."""
    why = rollout_failed(row.get('source', ''), prompt_text, gen_text, row=row)
    if why or 'suspect' not in (row.get('source') or '').lower():
        return why
    parsed = W.parse_suspects(gen_text)
    comp, fix = row.get('gt_comp', ''), row.get('gt_fix', '')
    if row.get('op_confirmed') and not row.get('data_check') and is_specific_fix(comp, fix):
        want = gt_rank(W.parse_suspects(row['messages'][-1]['content']), comp, fix)
        got = gt_rank(parsed, comp, fix)
        if want == 1 and got > 1:
            return 'rank_low'
    return ''


# ---------------------------------------------------------------- stages 0-1 (only for targets without an SFT model)
def run_cpt_sft(BASE_ID, OUT_NAME, tok, deep_v2, fast_v2, bnb, t_mods, sched):
    """v2's Stage 0 (CPT) and Stage 1 (SFT), same settings, for a model that has none yet (the 1.7B)."""
    cpt_drive, sft_drive = f'{MODELS_V2}/{OUT_NAME}_Stage0_CPT', f'{MODELS_V2}/{OUT_NAME}_Stage1_SFT'
    cpt_local, sft_local = f'/content/{OUT_NAME}_Stage0_CPT', f'/content/{OUT_NAME}_Stage1_SFT'
    if ckpt_ok(sft_drive):
        print(f'[STAGE 1 SKIP] Found complete {sft_drive}', flush=True)
        return sft_drive
    if ckpt_ok(cpt_drive):
        print(f'[STAGE 0 RESUME] Copying completed {cpt_drive}', flush=True)
        shutil.copytree(cpt_drive, cpt_local, dirs_exist_ok=True)
    else:
        print('[STAGE 0] Clean Automotive CPT + SFT replay...', flush=True)
        rng0 = random.Random(20261202)
        cpt_texts = []
        with gzip.open(f'{DATA_V2}/cpt_clean_automotive.jsonl.gz', 'rt', encoding='utf-8') as gz:
            for ln in gz:
                if ln.strip():
                    cpt_texts.append({'text': json.loads(ln)['text'] + tok.eos_token})
        replay = (deep_v2 + fast_v2)[:]
        rng0.shuffle(replay)
        for r in replay[:min(len(replay), max(400, len(cpt_texts) // 15))]:
            t = tok.apply_chat_template(r['messages'], tokenize=False, enable_thinking=False).rstrip('\n')
            if tok.eos_token and t.endswith(tok.eos_token):
                t = t[:-len(tok.eos_token)]
            cpt_texts.append({'text': t})
        rng0.shuffle(cpt_texts)
        cpt_ds = Dataset.from_list(cpt_texts)

        def _build_cpt(bsz, acc):
            m = load_model(BASE_ID, BASE_ID, quantization_config=bnb, dtype=torch.bfloat16, device_map='auto')
            cfg = SFTConfig(output_dir='/content/cpt_ad', num_train_epochs=1, learning_rate=2e-5, lr_scheduler_type='cosine',
                            warmup_steps=30, per_device_train_batch_size=bsz, gradient_accumulation_steps=acc,
                            gradient_checkpointing=True, optim=sched['opt_name'], bf16=True, packing=True, max_length=2048,
                            dataset_text_field='text', dataloader_num_workers=NUM_WORKERS, dataloader_pin_memory=True,
                            logging_steps=25, save_strategy='no', report_to=[], seed=20261202)
            return SFTTrainer(model=m, args=cfg, train_dataset=cpt_ds, processing_class=tok,
                              peft_config=LoraConfig(r=64, lora_alpha=128, lora_dropout=0.05, task_type='CAUSAL_LM',
                                                     target_modules=t_mods)), m

        run_stage_with_oom_fallback('STAGE 0 CPT', sched['cpt_bsz'], _build_cpt, '/content/cpt_ad')
        merge_and_save(BASE_ID, BASE_ID, '/content/cpt_ad', cpt_local, tok, drive_dst=cpt_drive)
        shutil.rmtree('/content/cpt_ad', ignore_errors=True)

    rng1 = random.Random(20261202)
    all_sft = deep_v2 + fast_v2
    rng1.shuffle(all_sft)
    rows = [{'prompt': r['messages'][:-1], 'completion': r['messages'][-1:], 'chat_template_kwargs': {'enable_thinking': False}}
            for r in all_sft if tok_len(tok, r['messages']) <= MAX_LEN]
    print(f'[STAGE 1] SFT examples: {len(rows):,}', flush=True)
    sft_ds = Dataset.from_list(rows)

    def _build_sft(bsz, acc):
        m = load_model(BASE_ID, cpt_local, quantization_config=bnb, dtype=torch.bfloat16, device_map='auto')
        cfg = SFTConfig(output_dir='/content/sft_ad', num_train_epochs=2, learning_rate=5e-5, lr_scheduler_type='cosine',
                        warmup_steps=15, per_device_train_batch_size=bsz, gradient_accumulation_steps=acc,
                        gradient_checkpointing=True, optim=sched['opt_name'], bf16=True, neftune_noise_alpha=5.0,
                        max_length=MAX_LEN, completion_only_loss=True, dataloader_num_workers=NUM_WORKERS,
                        dataloader_pin_memory=True, logging_steps=15, save_strategy='no', report_to=[], seed=20261202)
        return SFTTrainer(model=m, args=cfg, train_dataset=sft_ds, processing_class=tok,
                          peft_config=LoraConfig(r=32, lora_alpha=64, lora_dropout=0.05, task_type='CAUSAL_LM',
                                                 target_modules=t_mods)), m

    run_stage_with_oom_fallback('STAGE 1 SFT', sched['sft_bsz'], _build_sft, '/content/sft_ad')
    merge_and_save(BASE_ID, cpt_local, '/content/sft_ad', sft_local, tok, drive_dst=sft_drive)
    shutil.rmtree('/content/sft_ad', ignore_errors=True)
    shutil.rmtree(cpt_local, ignore_errors=True)
    return sft_drive


# ---------------------------------------------------------------- stage 2a: pairs
def collect_pairs(BASE_ID, OUT_NAME, tok, sft_dir, deep_v2, fast_v2, bnb, gen_bsz):
    cache = f'{MODELS_V2}/{OUT_NAME}_dpo_v3_pairs.jsonl'
    if os.path.isfile(cache) and os.path.getsize(cache) > 1000:
        rows = [json.loads(l) for l in open(cache, encoding='utf-8') if l.strip()]
        print(f'[STAGE 2a RESUME] {len(rows)} cached v3 pairs', flush=True)
        return rows
    rng = random.Random(SEED)
    rows_all = deep_v2 + fast_v2
    confirmed = [r for r in rows_all if r.get('source') == 'suspects_deck_4k' and r.get('op_confirmed')
                 and not r.get('data_check') and is_specific_fix(r.get('gt_comp', ''), r.get('gt_fix', ''))]
    other_susp = [r for r in rows_all if r.get('source') in ('suspects_deck_4k', 'suspects_rerank', 'testdrive_suspects')
                  and r not in confirmed]
    other = [r for r in rows_all if r.get('source') and 'suspect' not in r['source'] and r['source'] != 'verdict_steps_cand']
    rng.shuffle(other_susp)
    rng.shuffle(other)
    # (row, samples): confirmed cases twice (ranking pairs need the owner's fix), other Suspects once, a share of the
    # other modes once so the format and invented-number checks keep pulling on chat, debate, wildcard and SOP.
    probes = [(r, PROBE_SAMPLES_CONFIRMED) for r in confirmed] + [(r, 1) for r in other_susp[:PROBE_OTHER_SUSPECTS]] \
        + [(r, 1) for r in other[:PROBE_OTHER_MODES]]
    prepared = []
    for r, k in probes:
        p_str = tok.apply_chat_template(r['messages'][:-1], tokenize=False, add_generation_prompt=True, enable_thinking=False)
        p_len = len(tok.encode(p_str))
        cap = 1250 if 'suspect' in r.get('source', '') else 550
        if p_len + 256 <= MAX_LEN:
            prepared.append((r, p_str, p_len, min(cap, MAX_LEN - p_len), k))
    prepared.sort(key=lambda x: (x[3], x[2]))
    print(f'[STAGE 2a] {len(prepared)} prompts ({len(confirmed)} confirmed Suspects x{PROBE_SAMPLES_CONFIRMED}), '
          f'temp {PROBE_TEMP}', flush=True)

    gen_eos = eos_ids_for(tok)
    model = load_model(BASE_ID, sft_dir, quantization_config=bnb, dtype=torch.bfloat16, device_map='auto')
    model.eval()
    pairs, reasons, per_prompt = [], Counter(), Counter()
    old_side = tok.padding_side
    tok.padding_side = 'left'
    try:
        for start in range(0, len(prepared), gen_bsz):
            chunk = prepared[start:start + gen_bsz]
            k = max(c[4] for c in chunk)
            try:
                inp = tok([c[1] for c in chunk], return_tensors='pt', padding=True).to(model.device)
                in_len = inp['input_ids'].shape[1]
                with torch.no_grad():
                    out = model.generate(**inp, max_new_tokens=min(max(c[3] for c in chunk), MAX_LEN - in_len),
                                         do_sample=True, temperature=PROBE_TEMP, top_p=0.95, num_return_sequences=k,
                                         eos_token_id=gen_eos, pad_token_id=tok.eos_token_id)
                texts = [[tok.decode(out[i * k + j][in_len:], skip_special_tokens=True).strip() for j in range(k)]
                         for i in range(len(chunk))]
            except (torch.cuda.OutOfMemoryError, RuntimeError):
                torch.cuda.empty_cache()
                texts = []
                for r, p_str, p_len, cap, kk in chunk:
                    one = tok(p_str, return_tensors='pt').to(model.device)
                    with torch.no_grad():
                        o = model.generate(**one, max_new_tokens=cap, do_sample=True, temperature=PROBE_TEMP, top_p=0.95,
                                           num_return_sequences=kk, eos_token_id=gen_eos, pad_token_id=tok.eos_token_id)
                    texts.append([tok.decode(o[j][one['input_ids'].shape[1]:], skip_special_tokens=True).strip()
                                  for j in range(kk)])
            for (r, p_str, _, _, kk), outs in zip(chunk, texts):
                for g in outs[:kk]:
                    why = v3_reject_reason(r, r['messages'][1]['content'], g)
                    if not why or per_prompt[p_str] >= 2:
                        continue
                    chosen, rejected = r['messages'][-1]['content'] + tok.eos_token, g + tok.eos_token
                    if len(tok.encode(p_str)) + max(len(tok.encode(chosen)), len(tok.encode(rejected))) <= MAX_LEN:
                        pairs.append({'prompt': p_str, 'chosen': chosen, 'rejected': rejected, 'why': why.split(':')[0],
                                      'source': r.get('source')})
                        reasons[why.split(':')[0]] += 1
                        per_prompt[p_str] += 1
            done = min(start + gen_bsz, len(prepared))
            if done % 48 < gen_bsz or done == len(prepared):
                print(f'  [OPD {done}/{len(prepared)}] {len(pairs)} pairs {dict(reasons.most_common(8))}', flush=True)
    finally:
        tok.padding_side = old_side
        del model; gc.collect(); torch.cuda.empty_cache()

    v2_cache = f'{MODELS_V2}/{OUT_NAME}_dpo_live_rows_v2_gt.jsonl'
    if REUSE_V2_PAIRS and os.path.isfile(v2_cache):
        seen = {(p['prompt'], p['rejected']) for p in pairs}
        old = [json.loads(l) for l in open(v2_cache, encoding='utf-8') if l.strip()]
        add = [dict(p, why='v2_cache', source='v2') for p in old if (p['prompt'], p['rejected']) not in seen]
        pairs += add
        print(f'  + {len(add)} pairs from the v2 run of this SFT model ({v2_cache})', flush=True)
    with open(cache, 'w', encoding='utf-8') as f:
        for p in pairs:
            f.write(json.dumps(p, ensure_ascii=False) + '\n')
    print(f'[STAGE 2a DONE] {len(pairs)} pairs -> {cache}; reasons {dict(Counter(p["why"] for p in pairs))}', flush=True)
    return pairs


# ---------------------------------------------------------------- stage 2b: DPO, fp32 merge, gate
def merge_fp32(BASE_ID, sft_dir, adapter_dir, out_local, tok):
    base = load_model(BASE_ID, sft_dir, dtype=torch.float32, device_map={'': 'cpu'})
    merged = PeftModel.from_pretrained(base, adapter_dir).merge_and_unload().to(torch.bfloat16)
    if getattr(merged, 'generation_config', None) is not None:
        merged.generation_config.eos_token_id = eos_ids_for(tok)
    shutil.rmtree(out_local, ignore_errors=True)
    merged.save_pretrained(out_local, safe_serialization=True)
    tok.save_pretrained(out_local)
    del merged, base; gc.collect()


def greedy_differs(BASE_ID, tok, a_dir, b_dir, prompts):
    outs = {}
    for d in (a_dir, b_dir):
        m = load_model(BASE_ID, d, dtype=torch.bfloat16, device_map='auto')
        m.eval()
        outs[d] = []
        for p in prompts:
            x = tok(p, return_tensors='pt').to(m.device)
            with torch.no_grad():
                o = m.generate(**x, max_new_tokens=200, do_sample=False, eos_token_id=eos_ids_for(tok),
                               pad_token_id=tok.eos_token_id)
            outs[d].append(tok.decode(o[0][x['input_ids'].shape[1]:], skip_special_tokens=True))
        del m; gc.collect(); torch.cuda.empty_cache()
    return sum(a != b for a, b in zip(outs[a_dir], outs[b_dir]))


def run_dpo_v3(BASE_ID, OUT_NAME, tok, sft_dir, pairs, bnb, t_mods, sched):
    dpo_drive, dpo_local = f'{MODELS_V2}/{OUT_NAME}_Stage2_DPOv3', f'/content/{OUT_NAME}_Stage2_DPOv3'
    if ckpt_ok(dpo_drive):
        print(f'[STAGE 2b SKIP] Found complete {dpo_drive}', flush=True)
        return dpo_drive
    assert len(pairs) >= 50, f'only {len(pairs)} pairs: too few for a DPO run worth shipping'
    random.Random(SEED).shuffle(pairs)
    ds = Dataset.from_list([{'prompt': p['prompt'], 'chosen': p['chosen'], 'rejected': p['rejected']} for p in pairs])
    print(f'[STAGE 2b] DPO v3 on {len(pairs)} pairs: LoRA r{DPO_R}, lr {DPO_LR}, {DPO_EPOCHS} epochs, beta {DPO_BETA}, '
          f'rpo_alpha {DPO_RPO_ALPHA}', flush=True)

    warmup = max(5, int(0.1 * DPO_EPOCHS * len(pairs) / 16))   # ~10% of the optimizer steps (16 pairs per step)

    def _build(bsz, acc):
        m = load_model(BASE_ID, sft_dir, quantization_config=bnb, dtype=torch.bfloat16, device_map='auto')
        kw = dict(output_dir='/content/dpo3_ad', num_train_epochs=DPO_EPOCHS, learning_rate=DPO_LR,
                  lr_scheduler_type='cosine', warmup_steps=warmup, beta=DPO_BETA,
                  per_device_train_batch_size=bsz, gradient_accumulation_steps=acc, gradient_checkpointing=True,
                  optim=sched['opt_name'], bf16=True, max_length=MAX_LEN,
                  dataloader_num_workers=min(2, NUM_WORKERS), dataloader_pin_memory=True, logging_steps=5,
                  save_strategy='no', report_to=[], seed=SEED)
        try:
            cfg = DPOConfig(rpo_alpha=DPO_RPO_ALPHA, **kw)
        except TypeError:
            print('  (this TRL has no rpo_alpha: running plain DPO)', flush=True)
            cfg = DPOConfig(**kw)
        peft = LoraConfig(r=DPO_R, lora_alpha=2 * DPO_R, lora_dropout=0.05, task_type='CAUSAL_LM', target_modules=t_mods)
        return DPOTrainer(model=m, ref_model=None, args=cfg, train_dataset=ds, processing_class=tok, peft_config=peft), m

    run_stage_with_oom_fallback('STAGE 2b DPO v3', sched['dpo_bsz'], _build, '/content/dpo3_ad')
    merge_fp32(BASE_ID, sft_dir, '/content/dpo3_ad', dpo_local, tok)

    changed, total, mean_abs = changed_share(dpo_local, sft_dir)
    share = changed / max(1, total)
    probe = [p['prompt'] for p in pairs if 'suspect' in (p.get('source') or '')][:6] or [p['prompt'] for p in pairs[:6]]
    n_diff = greedy_differs(BASE_ID, tok, sft_dir, dpo_local, probe)
    gate = {'changed_share': round(share, 4), 'mean_abs_change': mean_abs, 'greedy_answers_differ': f'{n_diff}/{len(probe)}',
            'pairs': len(pairs), 'r': DPO_R, 'lr': DPO_LR, 'epochs': DPO_EPOCHS, 'beta': DPO_BETA}
    print(f'[GATE] {gate}  (v2 was 0.0037 changed)', flush=True)
    json.dump(gate, open(f'{dpo_local}/dpo_v3_gate.json', 'w'), indent=1)
    if share < MIN_CHANGED or n_diff == 0:
        raise RuntimeError(f'DPO v3 barely changed the model ({share:.2%} of weights, {n_diff} greedy answers differ). '
                           'Not saving or souping it. Raise DPO_LR or DPO_EPOCHS and rerun this cell.')
    mark_complete(dpo_local)
    shutil.rmtree(dpo_drive, ignore_errors=True)
    shutil.copytree(dpo_local, dpo_drive, dirs_exist_ok=True)
    mark_complete(dpo_drive)
    print(f'  [SAVED TO DRIVE] -> {dpo_drive}', flush=True)
    shutil.rmtree('/content/dpo3_ad', ignore_errors=True)
    return dpo_local


# ---------------------------------------------------------------- driver
def run_v3():
    for target in V3_TARGETS:
        BASE_ID, OUT_NAME, mode = V3[target]
        t0 = time.time()
        use_4bit = vram_gb < 20
        sched = stage_schedule(False, use_4bit, vram_gb)
        bnb = BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type='nf4', bnb_4bit_compute_dtype=torch.bfloat16,
                                 bnb_4bit_use_double_quant=True) if use_4bit else None
        t_mods = lora_targets(BASE_ID)
        print(f'\n================ v3 {OUT_NAME} ({BASE_ID}) mode={mode} 4bit={use_4bit} {sched} ================', flush=True)
        tok = AutoTokenizer.from_pretrained(BASE_ID)
        if tok.pad_token is None:
            tok.pad_token = tok.eos_token
        deep_v2 = [json.loads(l) for l in open(f'{DATA_V2}/sft_deep_v2.jsonl', encoding='utf-8') if l.strip()]
        fast_v2 = [json.loads(l) for l in open(f'{DATA_V2}/sft_fast_v2.jsonl', encoding='utf-8') if l.strip()]
        check_holdout(deep_v2 + fast_v2)

        sft_drive = f'{MODELS_V2}/{OUT_NAME}_Stage1_SFT'
        if mode == 'dpo_only':
            assert ckpt_ok(sft_drive), f'{sft_drive} missing or incomplete: this target needs its v2 SFT model on Drive'
        else:
            sft_drive = run_cpt_sft(BASE_ID, OUT_NAME, tok, deep_v2, fast_v2, bnb, t_mods, sched)
        sft_local = f'/content/{OUT_NAME}_Stage1_SFT'
        shutil.copytree(sft_drive, sft_local, dirs_exist_ok=True)

        pairs = collect_pairs(BASE_ID, OUT_NAME, tok, sft_local, deep_v2, fast_v2, bnb, sched['gen_bsz'])
        dpo_dir = run_dpo_v3(BASE_ID, OUT_NAME, tok, sft_local, pairs, bnb, t_mods, sched)

        soup_drive, soup_local = f'{MODELS_V2}/{OUT_NAME}_Stage3_Soup_v3', f'/content/{OUT_NAME}_Stage3_Soup_v3'
        if BUILD_SOUP_V3 and not ckpt_ok(soup_drive):
            print(f'[STAGE 3] Soup v3 = {SOUP_ALPHA} DPOv3 + {1 - SOUP_ALPHA:.2f} SFT', flush=True)
            soup_blend_shards(dpo_dir, sft_local, soup_local, tok, alpha=SOUP_ALPHA)
            shutil.copytree(soup_local, soup_drive, dirs_exist_ok=True)
            mark_complete(soup_drive)
            print(f'  [SAVED SOUP TO DRIVE] -> {soup_drive}', flush=True)
        for p in (sft_local, f'/content/{OUT_NAME}_Stage2_DPOv3', soup_local, '/root/.cache/huggingface/hub'):
            shutil.rmtree(p, ignore_errors=True)
        print(f'=== v3 {OUT_NAME} done in {(time.time() - t0) / 60:.1f} min ===', flush=True)


if 'V3_TARGETS' in globals():
    run_v3()
