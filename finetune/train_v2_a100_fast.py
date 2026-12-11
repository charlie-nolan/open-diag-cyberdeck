# === A100/GPU-OPTIMIZED Stage 0 -> 1 -> 2 -> 3 Pipeline (drop-in replacement for Cell 2) ===
import gc, gzip, json, os, random, re, shutil, subprocess, sys, time
import torch
from datasets import Dataset
from peft import LoraConfig, PeftModel
from safetensors import safe_open
from safetensors.torch import save_file
from transformers import AutoModelForCausalLM, AutoModelForImageTextToText, AutoTokenizer, BitsAndBytesConfig
from trl import SFTTrainer, SFTConfig, DPOTrainer, DPOConfig
import faithfulness, prompts as P, wildcard_check, workflow as W

torch.backends.cuda.matmul.allow_tf32 = True
torch.backends.cudnn.allow_tf32 = True

vram_gb = torch.cuda.get_device_properties(0).total_memory / 1e9
gpu_name = torch.cuda.get_device_name(0)
MAX_LEN = 4096
NUM_WORKERS = min(4, max(2, os.cpu_count() or 2))


def lora_targets(base_id):
    base = ['q_proj', 'k_proj', 'v_proj', 'o_proj', 'gate_proj', 'up_proj', 'down_proj']
    if 'qwen3.5' in base_id.lower() or 'qwen3_5' in base_id.lower():
        return base + ['in_proj_qkv', 'in_proj_z', 'in_proj_b', 'in_proj_a', 'out_proj']
    return base


def tok_len(tok, msgs):
    enc = tok.apply_chat_template(msgs, tokenize=True, enable_thinking=False)
    return len(enc['input_ids']) if hasattr(enc, 'keys') else len(enc)


def ckpt_ok(d):
    if not (os.path.isfile(f'{d}/config.json') and os.path.isfile(f'{d}/.COMPLETE')):
        return False
    idx_p = f'{d}/model.safetensors.index.json'
    if os.path.isfile(idx_p):
        shards = sorted(set(json.load(open(idx_p, encoding='utf-8')).get('weight_map', {}).values()))
        return bool(shards) and all(os.path.isfile(f'{d}/{s}') and os.path.getsize(f'{d}/{s}') > 100_000_000 for s in shards)
    return os.path.isfile(f'{d}/model.safetensors') and os.path.getsize(f'{d}/model.safetensors') > 100_000_000


def mark_complete(d):
    with open(f'{d}/.COMPLETE', 'w') as mf:
        mf.write('ok\n')
    subprocess.run(['sync'], check=False)


def load_model(base_id, path, **kw):
    cls = AutoModelForImageTextToText if ('qwen3.5' in base_id.lower() or 'qwen3_5' in base_id.lower()) else AutoModelForCausalLM
    if kw.get('device_map') != {'': 'cpu'} and 'attn_implementation' not in kw:
        try:
            return cls.from_pretrained(path, attn_implementation='sdpa', **kw)
        except (TypeError, ValueError):
            pass
    return cls.from_pretrained(path, **kw)


def eos_ids_for(tok):
    ids = [tok.eos_token_id, tok.pad_token_id]
    im_end = tok.convert_tokens_to_ids('<|im_end|>')
    if isinstance(im_end, int) and im_end != tok.unk_token_id:
        ids.append(im_end)
    return list(dict.fromkeys(i for i in ids if isinstance(i, int)))


def merge_and_save(base_id, base_path, adapter_dir, out_local, tok, drive_dst=None):
    base = load_model(base_id, base_path, dtype=torch.bfloat16, device_map={'': 'cpu'})
    merged = PeftModel.from_pretrained(base, adapter_dir).merge_and_unload()
    if hasattr(merged, 'generation_config') and merged.generation_config is not None:
        merged.generation_config.eos_token_id = eos_ids_for(tok)
    shutil.rmtree(out_local, ignore_errors=True)
    merged.save_pretrained(out_local, safe_serialization=True)
    tok.save_pretrained(out_local)
    mark_complete(out_local)
    del merged, base; gc.collect()
    if drive_dst:
        shutil.rmtree(drive_dst, ignore_errors=True)
        shutil.copytree(out_local, drive_dst, dirs_exist_ok=True)
        mark_complete(drive_dst)
        print(f'  [SAVED TO DRIVE] -> {drive_dst}', flush=True)


def soup_blend_shards(dpo_dir, sft_dir, out_dir, tok, alpha=0.70):
    shutil.rmtree(out_dir, ignore_errors=True)
    os.makedirs(out_dir, exist_ok=True)
    for fn in os.listdir(dpo_dir):
        if fn.endswith('.json') or fn.endswith('.jinja') or fn == '.COMPLETE':
            if fn != '.COMPLETE':
                shutil.copy2(os.path.join(dpo_dir, fn), os.path.join(out_dir, fn))
    shards = sorted(fn for fn in os.listdir(dpo_dir) if fn.endswith('.safetensors'))
    for sh in shards:
        p2, p1 = os.path.join(dpo_dir, sh), os.path.join(sft_dir, sh)
        out_sd = {}
        with safe_open(p2, framework='pt', device='cpu') as f2:
            f1 = safe_open(p1, framework='pt', device='cpu') if os.path.isfile(p1) else None
            k1s = set(f1.keys()) if f1 is not None else set()
            for k in f2.keys():
                t2 = f2.get_tensor(k)
                if k in k1s and t2.is_floating_point():
                    t1 = f1.get_tensor(k)
                    if not torch.equal(t2, t1):
                        out_sd[k] = (alpha * t2.float() + (1.0 - alpha) * t1.float()).to(t2.dtype)
                        continue
                out_sd[k] = t2
            if f1 is not None:
                del f1
        save_file(out_sd, os.path.join(out_dir, sh), metadata={'format': 'pt'})
        del out_sd; gc.collect()
    tok.save_pretrained(out_dir)
    mark_complete(out_dir)


def stage_schedule(is_large, use_4bit, vram):
    opt_name = 'paged_adamw_8bit' if use_4bit else 'adamw_torch_fused'
    if is_large:
        cpt_bsz = 4 if vram >= 70 else 2 if vram >= 35 else 1
        sft_bsz = 2 if vram >= 35 else 1
        dpo_bsz = 2 if vram >= 70 else 1
        gen_bsz = 8 if vram >= 70 else 4 if vram >= 35 else 2
    else:
        cpt_bsz = 8 if vram >= 70 else 4 if vram >= 35 else 2
        sft_bsz = 4 if vram >= 70 else 2 if vram >= 35 else 1
        dpo_bsz = 2 if vram >= 35 else 1
        gen_bsz = 12 if vram >= 70 else 8 if vram >= 35 else 4
    return {
        'opt_name': opt_name,
        'cpt_bsz': cpt_bsz,
        'sft_bsz': sft_bsz,
        'dpo_bsz': dpo_bsz,
        'gen_bsz': gen_bsz,
    }


def run_stage_with_oom_fallback(stage_name, init_bsz, build_fn, adapter_dir):
    bsz = max(1, int(init_bsz))
    while True:
        grad_acc = max(1, 16 // bsz)
        tr = model = None
        try:
            tr, model = build_fn(bsz, grad_acc)
            tr.train()
            tr.save_model(adapter_dir)
            del tr, model; gc.collect(); torch.cuda.empty_cache()
            return bsz
        except torch.cuda.OutOfMemoryError:
            del tr, model; gc.collect(); torch.cuda.empty_cache()
            shutil.rmtree(adapter_dir, ignore_errors=True)
            if bsz <= 1:
                raise
            next_bsz = max(1, bsz // 2)
            print(f'  [{stage_name} OOM] bsz={bsz} exceeded VRAM -> retrying with bsz={next_bsz}, grad_acc={max(1, 16 // next_bsz)}', flush=True)
            bsz = next_bsz


VAGUE_FIX_RE = re.compile(r'\b(took (?:it )?to (?:the |a )?shop|mechanic performed repair|dealer fixed|sold (?:the )?car|fixed itself|nothing fixed|still broken|no fix yet|unknown|pending)\b', re.I)
_FIX_GROUP_PATTERNS = {
    'maf': re.compile(r'\b(?:maf|mass\s*air(?:flow)?|air[-\s]?mass)\b', re.I),
    'o2': re.compile(r'\b(?:o2|oxygen|a/f|air[/\s]?fuel|af\s+sensor|lambda|heated\s+oxygen)\b', re.I),
    'cat': re.compile(r'\b(?:catalytic|converter|twc|cats?)\b', re.I),
    'coil_ign': re.compile(r'\b(?:ignition\s+coils?|coils?|spark\s+plugs?|plug\s+wires?|distributors?|igniters?|ignition\s+modules?|rotor|distributor\s+cap)\b', re.I),
    'injector': re.compile(r'\b(?:injectors?|fuel\s+delivery|fuel\s+rail|fuel\s+spray)\b', re.I),
    'fuel_pump': re.compile(r'\b(?:fuel\s+pumps?|fuel\s+pressure|pressure\s+regulators?|fpr|fuel\s+filters?)\b', re.I),
    'vac_air': re.compile(r'\b(?:vacuum\s+leaks?|unmetered\s+air|induction\s+tract|intake\s+leaks?|charge\s+pipes?|intercoolers?|couplers?|intake\s+boots?|intake\s+hoses?|intake\s+tubes?|boost\s+leaks?|turbo\s+hoses?|hose\s+from\s+(?:the\s+)?turbo|pcv|manifold\s+gaskets?|intake\s+gaskets?)\b', re.I),
    'evap': re.compile(r'\b(?:evap|purge|vent\s+valves?|vent\s+solenoids?|canisters?|gas\s+caps?|fuel\s+caps?|filler\s+necks?|tank\s+pressure|ftp\s+sensors?|leak\s+detection)\b', re.I),
    'vvt': re.compile(r'\b(?:vvt|vanos|avcs|vtec|cam\s+phasers?|camshaft\s+adjusters?|oil\s+control\s+valves?|ocv|timing\s+chains?|timing\s+belts?|cam\s+timing)\b', re.I),
    'ckp_cmp': re.compile(r'\b(?:crankshaft|crank\s+sensors?|ckp|camshaft\s+position|cam\s+sensors?|cmp)\b', re.I),
    'ect_therm': re.compile(r'\b(?:coolant\s+temp(?:erature)?|ect\s+sensors?|thermostats?|thermo\s+control)\b', re.I),
    'water_pump': re.compile(r'\b(?:water\s+pumps?|radiators?|cooling\s+fans?)\b', re.I),
    'iac_tb': re.compile(r'\b(?:iac|idle\s+air|throttle\s+bod(?:y|ies)|tps|throttle\s+position|etc|accelerator\s+pedal|app\s+sensors?)\b', re.I),
    'egr': re.compile(r'\b(?:egr|exhaust\s+gas\s+recirculation|dpfe)\b', re.I),
    'abs_wss': re.compile(r'\b(?:abs|asc[-\s]?ecu|vdc|wheel[-\s]?speed|wss|tone\s+rings?|hydraulic\s+units?)\b', re.I),
    'charge_bat': re.compile(r'\b(?:alternators?|batter(?:y|ies)|starters?|charging\s+system|voltage\s+regulators?|fusible\s+links?|fuses?|asd\s+relays?|main\s+relays?|fuel\s+pump\s+relays?|relays?)\b', re.I),
    'knock': re.compile(r'\b(?:knock\s+sensors?)\b', re.I),
    'map_boost': re.compile(r'\b(?:map\s+sensors?|manifold\s+absolute|boost\s+pressure|baro|diverter|wastegate|turbocharger)\b', re.I),
    'sai': re.compile(r'\b(?:sai|secondary\s+air|air\s+pumps?|combi\s+valves?)\b', re.I),
    'brake_sw': re.compile(r'\b(?:brake\s+lights?|brake\s+switch(?:es)?|stop\s*lamps?)\b', re.I),
    'trans': re.compile(r'\b(?:transmissions?|shift\s+solenoids?|torque\s+converters?|tcc|valve\s+bod(?:y|ies)|tcm|neutral\s+safety|range\s+sensors?)\b', re.I),
}
_FIX_STOP = {
    'the', 'and', 'for', 'with', 'was', 'were', 'had', 'has', 'have', 'that', 'this', 'from',
    'into', 'out', 'off', 'new', 'bad', 'old', 'car', 'engine', 'issue', 'problem', 'fixed',
    'fix', 'replaced', 'replace', 'changed', 'change', 'cleaned', 'clean', 'check', 'checked',
    'tested', 'found', 'after', 'before', 'also', 'just', 'one', 'two', 'only', 'very', 'all',
    'not', 'but', 'its', 'they', 'them', 'when', 'then', 'now', 'got', 'put', 'back', 'down',
    'over', 'more', 'most', 'some', 'been', 'being', 'sensor', 'valve', 'switch', 'control',
    'module', 'circuit', 'system', 'part', 'parts', 'line', 'lines', 'wire', 'wires', 'code',
    'codes', 'unit', 'assembly', 'low', 'high', 'open', 'short', 'side', 'left', 'right',
    'front', 'rear', 'bank', 'fault', 'failed', 'failing', 'coolant', 'air', 'fuel', 'oil',
    'intake', 'exhaust', 'connecting', 'disconnected', 'reinstalled', 'cracked', 'loose',
}


def _fix_groups(text):
    return {k for k, pat in _FIX_GROUP_PATTERNS.items() if pat.search(text or '')}


def _fix_tokens(text):
    return {w for w in re.findall(r'[a-z0-9]{3,}', (text or '').lower()) if w not in _FIX_STOP}


def is_specific_fix(comp, fix):
    c_s, f_s = (comp or '').strip(), (fix or '').strip()
    if not c_s and len(f_s) < 6:
        return False
    if VAGUE_FIX_RE.search(f_s) and not _fix_tokens(c_s):
        return False
    blob = f'{c_s} {f_s}'.strip()
    return bool(_fix_groups(blob) or _fix_tokens(blob))


def gt_fix_hit(parsed, gt_comp, gt_fix):
    if not parsed or not is_specific_fix(gt_comp, gt_fix):
        return False
    gt_blob = f'{gt_comp or ""} {gt_fix or ""}'
    gt_grps = _fix_groups(gt_blob)
    gt_comp_toks = _fix_tokens(gt_comp)
    gt_all_toks = _fix_tokens(gt_blob)
    for s in parsed[:3]:
        s_blob = f"{s.get('name', '')} {s.get('WHY', '')} {s.get('REPAIR', '')}"
        if gt_grps and (_fix_groups(s_blob) & gt_grps):
            return True
        st = _fix_tokens(s_blob)
        if gt_comp_toks and (gt_comp_toks & st):
            return True
        if len(gt_all_toks & st) >= 2:
            return True
    return False


def rollout_failed(source, prompt_text, gen_text, row=None):
    t = (gen_text or '').strip()
    if not t or len(t) < 40:
        return 'empty'
    s_low = (source or '').lower()
    w = len(t.split())
    if 'suspect' in s_low:
        if re.search(r'\b\d+(?:-\d+)?\s*%\s*(?:chance|likely|likelihood|probability|odds)\b', t, re.I):
            return 'has_percentage'
        if not W.first_check(t):
            return 'missing_first_check'
        parsed = W.parse_suspects(t)
        if not (2 <= len(parsed) <= 5) or any(not all((s.get(k) or '').strip() for k in ('WHY', 'EXPLAINS', 'EVIDENCE', 'TESTS', 'REPAIR')) for s in parsed):
            return 'bad_suspects'
        if 'ALREADY TESTED' in prompt_text:
            at_blk = prompt_text.split('ALREADY TESTED', 1)[1].splitlines()
            ro_names = [ln[2:].split(': RULED OUT', 1)[0].strip() for ln in at_blk if ln.startswith('- ') and ': RULED OUT' in ln]
            for rn in ro_names:
                na = re.sub(r'[^a-z0-9]+', ' ', rn.lower()).strip()
                wa = {x for x in na.split() if len(x) > 2}
                for s in parsed:
                    nb = re.sub(r'[^a-z0-9]+', ' ', (s.get('name') or '').lower()).strip()
                    wb = {x for x in nb.split() if len(x) > 2}
                    if na and nb and (na in nb or nb in na or (wa and wb and len(wa & wb) >= max(2, int(round(min(len(wa), len(wb)) * 0.75))))):
                        return f'repeated_ruled_out:{s["name"][:35]}'
        refs = W.refs_from_prompt(prompt_text)
        colours = {'OK': 'g', 'AMBER': 'a', 'TEXT': 't', 'GREY': 'gr', 'RED': 'r'}
        for s in parsed:
            _, cnt, _ = W.coloured(s, prompt_text, colours, refs)
            if cnt.get('bad', 0) > 0:
                return f'bad_source:{cnt["bad"]}'
        if 'DATA CHECK' not in prompt_text:
            m_dtc = re.search(r'(?im)^DTCs\s*:\s*(.*)$', prompt_text)
            if m_dtc:
                act_codes = list(dict.fromkeys(c.upper() for c in re.findall(r'\b[PBCU][0-3][0-9A-F]{3}\b', m_dtc.group(1), re.I)))
                for code in act_codes:
                    if not any(W._explains(s, code) for s in parsed):
                        return f'uncovered_dtc:{code}'
        probs, _ = faithfulness.check(W.expand(t, refs), W.expand(prompt_text, refs))
        if probs:
            return f'faithfulness:{len(probs)}'
        if w > 960:
            return 'too_long'
        if s_low == 'suspects_deck_4k' and row and not row.get('data_check') and row.get('op_confirmed') and is_specific_fix(row.get('gt_comp', ''), row.get('gt_fix', '')):
            chosen_parsed = W.parse_suspects(row['messages'][-1]['content'])
            if gt_fix_hit(chosen_parsed, row.get('gt_comp', ''), row.get('gt_fix', '')) and not gt_fix_hit(parsed[:3], row.get('gt_comp', ''), row.get('gt_fix', '')):
                return 'missed_gt_fix'
        return ''
    if s_low == 'intake_summary':
        for hdr in ('SYMPTOMS:', 'PARTS ALREADY REPLACED OR CHECKED:', 'WHEN IT HAPPENS:'):
            if not re.search(rf'(?im)^{re.escape(hdr)}', t):
                return f'missing_{hdr}'
        return 'too_long' if w > 110 else ''
    if s_low == 'common_issues':
        probs, _ = faithfulness.check(t, prompt_text)
        if probs:
            return f'faithfulness:{len(probs)}'
        return 'too_long' if w > 320 else ''
    if s_low == 'customer_summary':
        if '$' in t or W.REF_RE.search(t) or re.search(r'(?m)^\s*(?:#{1,6}\s|===)', t):
            return 'bad_customer_fmt'
        return 'too_long' if w > 320 else ''
    if 'wildcard' in s_low:
        if len(wildcard_check.ideas(t, n=6)) != 5:
            return 'bad_wildcard_count'
        wp = wildcard_check.check(t, prompt_text)
        return f'wildcard_check:{len(wp)}' if wp else ''
    probs, _ = faithfulness.check(t, prompt_text)
    if probs:
        return f'faithfulness:{len(probs)}'
    if 'debate' in s_low:
        if 'WHAT SETTLES IT:' not in t.upper() or len(re.findall(r'(?im)^\s*IDEA\s*:', t)) < 2:
            return 'bad_debate_fmt'
        return 'too_long' if w > 540 else ''
    if s_low == 'sop':
        if len(re.findall(r'(?m)^\s*\d+[.)]\s+', t)) < 4:
            return 'sop_not_numbered'
        return 'too_long' if w > 680 else ''
    if 'fast' in s_low or s_low in ('field_quick_q', 'field_brief'):
        if re.search(r'(?m)^\s*(?:#{1,6}\s|[-*\u2022]\s|\d+[.)]\s|===|SUMMARY:|ISSUE\s+\d)', t):
            return 'chat_has_list'
        return 'too_long' if w > (260 if s_low == 'field_brief' else 220) else ''
    if 'SUMMARY:' in prompt_text and not re.search(r'(?m)^SUMMARY\s*:', t) and not re.search(r'(?m)^NEEDS MORE DATA\s*:', t):
        return 'missing_summary'
    if w > 680:
        return 'too_long'
    return ''


def run_all_targets():
    for TARGET in TARGETS_TO_RUN:
        BASE_ID, OUT_NAME = TARGETS[TARGET]
        t_start = time.time()
        is_large = ('8b' in TARGET or '9b' in TARGET)
        use_4bit = (vram_gb < 45) if is_large else (vram_gb < 20)
        sched = stage_schedule(is_large, use_4bit, vram_gb)
        opt_name = sched['opt_name']
        cpt_bsz, sft_bsz, dpo_bsz, gen_bsz = sched['cpt_bsz'], sched['sft_bsz'], sched['dpo_bsz'], sched['gen_bsz']
        t_mods = lora_targets(BASE_ID)
        bnb = BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type='nf4', bnb_4bit_compute_dtype=torch.bfloat16, bnb_4bit_use_double_quant=True) if use_4bit else None
        print(
            f'\n================ {OUT_NAME} ({BASE_ID}) | 4bit={use_4bit} | optim={opt_name} | '
            f'cpt_bsz={cpt_bsz} | sft_bsz={sft_bsz} | gen_bsz={gen_bsz} | dpo_bsz={dpo_bsz} | tf32+sdpa | targets={len(t_mods)} ================',
            flush=True,
        )

        tok = AutoTokenizer.from_pretrained(BASE_ID)
        if tok.pad_token is None:
            tok.pad_token = tok.eos_token
        gen_eos = eos_ids_for(tok)

        deep_v2 = [json.loads(l) for l in open(f'{DATA_V2}/sft_deep_v2.jsonl') if l.strip()]
        fast_v2 = [json.loads(l) for l in open(f'{DATA_V2}/sft_fast_v2.jsonl') if l.strip()]

        cpt_drive = f'{MODELS_V2}/{OUT_NAME}_Stage0_CPT'
        sft_drive = f'{MODELS_V2}/{OUT_NAME}_Stage1_SFT'
        dpo_drive = f'{MODELS_V2}/{OUT_NAME}_Stage2_DPO'
        soup_drive = f'{MODELS_V2}/{OUT_NAME}_Stage3_Soup'
        cpt_local = f'/content/{OUT_NAME}_Stage0_CPT'
        sft_local = f'/content/{OUT_NAME}_Stage1_SFT'
        dpo_local = f'/content/{OUT_NAME}_Stage2_DPO'
        soup_local = f'/content/{OUT_NAME}_Stage3_Soup'

        if ckpt_ok(sft_drive) and ckpt_ok(dpo_drive) and (not BUILD_SOUP_BLEND or ckpt_ok(soup_drive)):
            print(f'[ALL STAGES COMPLETE] Skipping {OUT_NAME}', flush=True)
            continue

        # ---------------- STAGE 0: Clean Automotive CPT ----------------
        if RUN_STAGE0_CPT:
            if ckpt_ok(sft_drive):
                print('[STAGE 0 SKIP] Downstream Stage 1 already complete; skipping Stage 0 copy', flush=True)
            elif ckpt_ok(cpt_drive):
                print(f'[STAGE 0 RESUME] Copying completed {cpt_drive}', flush=True)
                shutil.copytree(cpt_drive, cpt_local, dirs_exist_ok=True)
            else:
                print('[STAGE 0] Clean Automotive CPT (~15.5M tokens + SFT replay)...', flush=True)
                rng0 = random.Random(20261202)
                cpt_texts = []
                with gzip.open(f'{DATA_V2}/cpt_clean_automotive.jsonl.gz', 'rt', encoding='utf-8') as gz:
                    for ln in gz:
                        if ln.strip():
                            cpt_texts.append({'text': json.loads(ln)['text'] + tok.eos_token})
                replay = (deep_v2 + fast_v2)[:]
                rng0.shuffle(replay)
                for r in replay[:min(len(replay), max(400, len(cpt_texts) // 15))]:
                    tr_txt = tok.apply_chat_template(r['messages'], tokenize=False, enable_thinking=False).rstrip('\n')
                    if tok.eos_token and tr_txt.endswith(tok.eos_token):
                        tr_txt = tr_txt[:-len(tok.eos_token)]
                    cpt_texts.append({'text': tr_txt})
                rng0.shuffle(cpt_texts)
                print(f'  CPT docs (with replay): {len(cpt_texts):,}', flush=True)
                cpt_ds = Dataset.from_list(cpt_texts)

                def _build_cpt(cur_bsz, cur_acc):
                    m = load_model(BASE_ID, BASE_ID, quantization_config=bnb, dtype=torch.bfloat16, device_map='auto')
                    peft = LoraConfig(r=64, lora_alpha=128, lora_dropout=0.05, task_type='CAUSAL_LM', target_modules=t_mods)
                    cfg = SFTConfig(
                        output_dir='/content/cpt_ad', num_train_epochs=1, learning_rate=2e-5,
                        lr_scheduler_type='cosine', warmup_steps=30, per_device_train_batch_size=cur_bsz,
                        gradient_accumulation_steps=cur_acc, gradient_checkpointing=True, optim=opt_name,
                        bf16=True, packing=True, max_length=2048, dataset_text_field='text',
                        dataloader_num_workers=NUM_WORKERS, dataloader_pin_memory=True,
                        logging_steps=25, save_strategy='no', report_to=[], seed=20261202,
                    )
                    tr = SFTTrainer(model=m, args=cfg, train_dataset=cpt_ds, processing_class=tok, peft_config=peft)
                    return tr, m

                run_stage_with_oom_fallback('STAGE 0 CPT', cpt_bsz, _build_cpt, '/content/cpt_ad')
                merge_and_save(BASE_ID, BASE_ID, '/content/cpt_ad', cpt_local, tok, drive_dst=cpt_drive)
                shutil.rmtree('/content/cpt_ad', ignore_errors=True)
                shutil.rmtree('/root/.cache/huggingface/hub', ignore_errors=True)
            stage1_base = cpt_local
        else:
            stage1_base = BASE_ID

        # ---------------- STAGE 1: All-Modes SFT v2 ----------------
        if ckpt_ok(sft_drive):
            print(f'[STAGE 1 SKIP] Found complete {sft_drive}', flush=True)
            if not ckpt_ok(dpo_drive):
                shutil.copytree(sft_drive, sft_local, dirs_exist_ok=True)
        else:
            rng1 = random.Random(20261202)
            all_sft = deep_v2 + fast_v2
            rng1.shuffle(all_sft)
            sft_rows = []
            dropped = 0
            for r in all_sft:
                if tok_len(tok, r['messages']) <= MAX_LEN:
                    sft_rows.append({'prompt': r['messages'][:-1], 'completion': r['messages'][-1:], 'chat_template_kwargs': {'enable_thinking': False}})
                else:
                    dropped += 1
            print(f'[STAGE 1] All-Modes SFT v2 examples: {len(sft_rows):,} (dropped {dropped} > {MAX_LEN} tok)', flush=True)
            sft_ds = Dataset.from_list(sft_rows)

            def _build_sft(cur_bsz, cur_acc):
                m = load_model(BASE_ID, stage1_base, quantization_config=bnb, dtype=torch.bfloat16, device_map='auto')
                peft = LoraConfig(r=32, lora_alpha=64, lora_dropout=0.05, task_type='CAUSAL_LM', target_modules=t_mods)
                cfg = SFTConfig(
                    output_dir='/content/sft_ad', num_train_epochs=2, learning_rate=5e-5,
                    lr_scheduler_type='cosine', warmup_steps=15, per_device_train_batch_size=cur_bsz,
                    gradient_accumulation_steps=cur_acc, gradient_checkpointing=True, optim=opt_name,
                    bf16=True, neftune_noise_alpha=5.0, max_length=MAX_LEN, completion_only_loss=True,
                    dataloader_num_workers=NUM_WORKERS, dataloader_pin_memory=True,
                    logging_steps=15, save_strategy='no', report_to=[], seed=20261202,
                )
                tr = SFTTrainer(model=m, args=cfg, train_dataset=sft_ds, processing_class=tok, peft_config=peft)
                return tr, m

            run_stage_with_oom_fallback('STAGE 1 SFT', sft_bsz, _build_sft, '/content/sft_ad')
            merge_and_save(BASE_ID, stage1_base, '/content/sft_ad', sft_local, tok, drive_dst=sft_drive)
            shutil.rmtree('/content/sft_ad', ignore_errors=True)
        if RUN_STAGE0_CPT:
            shutil.rmtree(cpt_local, ignore_errors=True)

        # ---------------- STAGE 2: Live On-Policy Critique + Fresh DPO ----------------
        if ckpt_ok(dpo_drive):
            print(f'[STAGE 2 SKIP] Found complete {dpo_drive}', flush=True)
        else:
            dpo_rows = []
            live_cache = f'{MODELS_V2}/{OUT_NAME}_dpo_live_rows_v2_gt.jsonl'
            if RUN_STAGE2_LIVE_OPD and os.path.isfile(live_cache) and os.path.getsize(live_cache) > 1000:
                dpo_rows = [json.loads(l) for l in open(live_cache) if l.strip()]
                print(f'[STAGE 2a RESUME] Loaded {len(dpo_rows)} cached live pairs from Drive', flush=True)
            elif RUN_STAGE2_LIVE_OPD:
                print(f'[STAGE 2a] Collecting batched live on-policy rollouts (gen_bsz={gen_bsz}) across Deep + Fast modes...', flush=True)
                rng2 = random.Random(20261202)
                probe_sources = {
                    'suspects_deck_4k', 'suspects_rerank', 'testdrive_suspects', 'field_brief', 'customer_summary',
                    'intake_summary', 'common_issues',
                    'debate', 'wildcard', 'verdict_handoff', 'youtube_deep', 'nocode_deep', 'sop',
                    'testdrive_verdict', 'testdrive_debate', 'youtube_fast', 'nocode_fast', 'se_fast',
                    'field_quick_q', 'field_curveball_pivot', 'testdrive_fast',
                    'brainstorm_sim_fast', 'brainstorm_multiturn_fast', 'brainstorm_debate_wide', 'brainstorm_wildcard_wide',
                }
                probe_groups = [
                    ({'suspects_deck_4k'}, 50),
                    ({'suspects_rerank'}, 25),
                    ({'testdrive_suspects'}, 15),
                    ({'brainstorm_sim_fast'}, 15),
                    ({'brainstorm_multiturn_fast'}, 10),
                    ({'debate', 'brainstorm_debate_wide', 'testdrive_debate'}, 18),
                    ({'wildcard', 'brainstorm_wildcard_wide'}, 18),
                    ({'field_brief', 'customer_summary', 'intake_summary', 'common_issues'}, 14),
                    ({'sop', 'testdrive_fast', 'field_quick_q', 'field_curveball_pivot', 'youtube_deep', 'youtube_fast', 'nocode_deep', 'nocode_fast', 'se_fast', 'verdict_handoff'}, 25),
                ]
                eligible = [r for r in deep_v2 + fast_v2 if r.get('source') in probe_sources]
                rng2.shuffle(eligible)
                eligible.sort(key=lambda r: (0 if (r.get('source') == 'suspects_deck_4k' and not r.get('data_check') and r.get('op_confirmed') and is_specific_fix(r.get('gt_comp', ''), r.get('gt_fix', ''))) else 1))
                picked_ids = set()
                probe_pool = []
                for srcs_g, quota in probe_groups:
                    cnt_g = 0
                    for idx_e, row_e in enumerate(eligible):
                        if idx_e in picked_ids or row_e.get('source') not in srcs_g:
                            continue
                        probe_pool.append(row_e)
                        picked_ids.add(idx_e)
                        cnt_g += 1
                        if cnt_g >= quota:
                            break
                for idx_e, row_e in enumerate(eligible):
                    if len(probe_pool) >= 190:
                        break
                    if idx_e not in picked_ids:
                        probe_pool.append(row_e)
                        picked_ids.add(idx_e)

                prepared = []
                n_long = 0
                for r in probe_pool:
                    p_str = tok.apply_chat_template(r['messages'][:-1], tokenize=False, add_generation_prompt=True, enable_thinking=False)
                    p_len = len(tok.encode(p_str))
                    if p_len + 256 > MAX_LEN:
                        n_long += 1
                        continue
                    gen_cap = 1250 if 'suspect' in r.get('source', '').lower() else 550
                    prepared.append((r, p_str, p_len, gen_cap))
                prepared.sort(key=lambda x: (x[3], x[2]))

                gen_model = load_model(BASE_ID, sft_local, quantization_config=bnb, dtype=torch.bfloat16, device_map='auto')
                gen_model.eval()
                n_fail = 0
                n_gt_miss = 0
                done_cnt = 0
                old_pad_side = tok.padding_side
                try:
                    tok.padding_side = 'left'
                    for start in range(0, len(prepared), gen_bsz):
                        chunk = prepared[start:start + gen_bsz]
                        gen_texts = []
                        try:
                            inp = tok([c[1] for c in chunk], return_tensors='pt', padding=True).to(gen_model.device)
                            in_len = inp['input_ids'].shape[1]
                            cap_chunk = min(max(c[3] for c in chunk), max(256, MAX_LEN - in_len))
                            with torch.no_grad():
                                out_ids = gen_model.generate(
                                    **inp, max_new_tokens=cap_chunk, do_sample=True, temperature=0.5,
                                    top_p=0.9, eos_token_id=gen_eos, pad_token_id=tok.eos_token_id,
                                )
                            gen_texts = [tok.decode(out_ids[j][in_len:], skip_special_tokens=True).strip() for j in range(len(chunk))]
                        except (torch.cuda.OutOfMemoryError, RuntimeError):
                            torch.cuda.empty_cache()
                            gen_texts = []
                            for r_i, p_str_i, p_len_i, gcap_i in chunk:
                                inp_i = tok(p_str_i, return_tensors='pt').to(gen_model.device)
                                with torch.no_grad():
                                    out_i = gen_model.generate(
                                        **inp_i, max_new_tokens=min(gcap_i, MAX_LEN - p_len_i), do_sample=True,
                                        temperature=0.5, top_p=0.9, eos_token_id=gen_eos, pad_token_id=tok.eos_token_id,
                                    )
                                gen_texts.append(tok.decode(out_i[0][inp_i['input_ids'].shape[1]:], skip_special_tokens=True).strip())

                        for (r, p_str, _, _), gen_txt in zip(chunk, gen_texts):
                            why = rollout_failed(r.get('source', ''), r['messages'][1]['content'], gen_txt, row=r)
                            if why:
                                chosen = r['messages'][-1]['content'] + tok.eos_token
                                rejected = gen_txt + tok.eos_token
                                if len(tok.encode(p_str)) + max(len(tok.encode(chosen)), len(tok.encode(rejected))) <= MAX_LEN:
                                    dpo_rows.append({'prompt': p_str, 'chosen': chosen, 'rejected': rejected})
                                    n_fail += 1
                                    if why == 'missed_gt_fix':
                                        n_gt_miss += 1
                        done_cnt += len(chunk)
                        if done_cnt % 32 < len(chunk) or done_cnt == len(prepared):
                            print(f'  [OPD {done_cnt}/{len(prepared)}] caught {n_fail} fresh on-policy mistakes (gt_miss={n_gt_miss})', flush=True)
                finally:
                    tok.padding_side = old_pad_side
                    del gen_model; gc.collect(); torch.cuda.empty_cache()
                with open(live_cache, 'w', encoding='utf-8') as lf:
                    for dr in dpo_rows:
                        lf.write(json.dumps(dr, ensure_ascii=False) + '\n')
                print(f'  [STAGE 2a DONE] Collected {n_fail} live on-policy pairs (gt_miss={n_gt_miss}) -> {live_cache} (skipped {n_long} prompts too long for MAX_LEN)', flush=True)

            for dfile in (['dpo_deep.jsonl', 'dpo_fast.jsonl'] if MIX_V1_DPO_PAIRS else []):
                dp = f'{DRIVE_DIR}/data/{dfile}'
                if os.path.isfile(dp):
                    sys_target = P.FAST_SYSTEM if 'fast' in dfile else P.DEEP_SYSTEM
                    for r in [json.loads(l) for l in open(dp) if l.strip()]:
                        pr = [dict(x) for x in r['prompt']]
                        if pr and pr[0].get('role') == 'system':
                            pr[0]['content'] = sys_target
                        p_str = tok.apply_chat_template(pr, tokenize=False, add_generation_prompt=True, enable_thinking=False)
                        c, j = r['chosen'][0]['content'] + tok.eos_token, r['rejected'][0]['content'] + tok.eos_token
                        if len(tok.encode(p_str)) + max(len(tok.encode(c)), len(tok.encode(j))) <= MAX_LEN:
                            dpo_rows.append({'prompt': p_str, 'chosen': c, 'rejected': j})
            random.Random(20261202).shuffle(dpo_rows)
            if len(dpo_rows) >= 10:
                print(f'[STAGE 2b] Running Fresh On-Policy DPO on {len(dpo_rows)} pairs...', flush=True)
                dpo_ds = Dataset.from_list(dpo_rows)

                def _build_dpo(cur_bsz, cur_acc):
                    m = load_model(BASE_ID, sft_local, quantization_config=bnb, dtype=torch.bfloat16, device_map='auto')
                    peft = LoraConfig(r=16, lora_alpha=32, lora_dropout=0.05, task_type='CAUSAL_LM', target_modules=t_mods)
                    cfg = DPOConfig(
                        output_dir='/content/dpo_ad', num_train_epochs=1, learning_rate=1e-5,
                        lr_scheduler_type='cosine', warmup_steps=5, beta=0.1, per_device_train_batch_size=cur_bsz,
                        gradient_accumulation_steps=cur_acc, gradient_checkpointing=True, optim=opt_name,
                        bf16=True, max_length=MAX_LEN, dataloader_num_workers=min(2, NUM_WORKERS),
                        dataloader_pin_memory=True, logging_steps=10, save_strategy='no', report_to=[], seed=20261202,
                    )
                    tr = DPOTrainer(model=m, ref_model=None, args=cfg, train_dataset=dpo_ds, processing_class=tok, peft_config=peft)
                    return tr, m

                run_stage_with_oom_fallback('STAGE 2b DPO', dpo_bsz, _build_dpo, '/content/dpo_ad')
                merge_and_save(BASE_ID, sft_local, '/content/dpo_ad', dpo_local, tok, drive_dst=dpo_drive)
                shutil.rmtree('/content/dpo_ad', ignore_errors=True)
            else:
                print(f'[STAGE 2b SKIP] Too few DPO pairs ({len(dpo_rows)}); keeping Stage 1 SFT as Stage 2 output.', flush=True)
                shutil.copytree(sft_drive if os.path.isdir(sft_drive) else sft_local, dpo_drive, dirs_exist_ok=True)
                mark_complete(dpo_drive)

        # ---------------- STAGE 3: Shard-by-Shard FP32 70/30 Model Soup ----------------
        if BUILD_SOUP_BLEND and not ckpt_ok(soup_drive):
            print('[STAGE 3] Building shard-by-shard FP32 70/30 Stage2_DPO + Stage1_SFT Soup...', flush=True)
            src2 = dpo_local if ckpt_ok(dpo_local) else dpo_drive
            src1 = sft_local if ckpt_ok(sft_local) else sft_drive
            soup_blend_shards(src2, src1, soup_local, tok, alpha=0.70)
            shutil.rmtree(soup_drive, ignore_errors=True)
            shutil.copytree(soup_local, soup_drive, dirs_exist_ok=True)
            mark_complete(soup_drive)
            print(f'  [SAVED SOUP TO DRIVE] -> {soup_drive}', flush=True)
            shutil.rmtree(soup_local, ignore_errors=True)

        for p in (cpt_local, sft_local, dpo_local, soup_local, '/root/.cache/huggingface/hub'):
            shutil.rmtree(p, ignore_errors=True)
        print(f'=== FINISHED {OUT_NAME} ALL STAGES in {(time.time()-t_start)/60:.1f} min ===', flush=True)


if __name__ != '__main__' or 'TARGETS_TO_RUN' in globals():
    if 'TARGETS_TO_RUN' in globals():
        run_all_targets()
