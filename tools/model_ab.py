#!/usr/bin/env python3
"""
A/B two (or more) Ollama models on the Home app's own settings: speed and source-check accuracy.

    venv/bin/python tools/model_ab.py MODEL [MODEL ...] [--n 30] [--url http://127.0.0.1:11434] [--out DIR]
    venv/bin/python tools/model_ab.py NAME --openai http://127.0.0.1:11436/v1

Prompts: a held-out multi-make set (--val JSONL of {messages, meta.task, meta.make}; ours had 21 makes; chat,
verdict pass 1 and ruled-out-trap rows). Each prompt is sent the way app/ui/models.py sends a Home request:
the row's own system prompt, fast role temperature 0.4, num_ctx = home_context_len (16384), think off.
The same prompts in the same order go to every model; each model is warmed up once first (load time apart).

Per answer: time to first token (client clock), decode tok/s and prompt tok/s (Ollama's own counters),
and app/faithfulness.check against the prompt (specs, torques, prices and part numbers that no given page holds).
Output: <out>/<model>.jsonl (answers + numbers) and <out>/summary.md. Read-only apart from that.
"""
import argparse
import json
import os
import statistics
import sys
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "app"))
import faithfulness  # noqa: E402

VAL = os.environ.get("CYBERDECK_AB_VAL", "")


def ask_openai(url, model, system, prompt, temp, max_tokens):
    """Same request over an OpenAI-compatible server (llama-server); speed from its own 'timings' block."""
    msgs = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": prompt}]
    payload = {"model": model, "messages": msgs, "stream": True, "temperature": temp, "max_tokens": max_tokens,
               "chat_template_kwargs": {"enable_thinking": False}, "stream_options": {"include_usage": True}}
    req = urllib.request.Request(f"{url}/chat/completions", data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"})
    t0, ttft, parts, tim = time.time(), None, [], {}
    with urllib.request.urlopen(req, timeout=1800) as r:
        for raw in r:
            line = raw.decode("utf-8", "replace").strip()
            if not line.startswith("data:") or line == "data: [DONE]":
                continue
            d = json.loads(line[5:])
            tim = d.get("timings") or tim
            for c in d.get("choices") or []:
                tok = (c.get("delta") or {}).get("content") or ""
                if tok:
                    ttft = ttft if ttft is not None else time.time() - t0
                    parts.append(tok)
    return {"answer": "".join(parts), "ttft_s": round(ttft or 0, 2), "wall_s": round(time.time() - t0, 2),
            "out_tok": tim.get("predicted_n", 0), "tok_s": round(tim.get("predicted_per_second", 0), 1),
            "prompt_tok": tim.get("prompt_n", 0), "prompt_tok_s": round(tim.get("prompt_per_second", 0), 1),
            "draft_n": tim.get("draft_n"), "draft_accepted": tim.get("draft_n_accepted")}


def ask(url, model, system, prompt, num_ctx, temp, max_tokens, openai=None):
    if openai:
        return ask_openai(openai, model, system, prompt, temp, max_tokens)
    msgs = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": prompt}]
    payload = {"model": model, "messages": msgs, "stream": True, "think": False,
               "options": {"temperature": temp, "num_predict": max_tokens, "num_ctx": num_ctx}}
    req = urllib.request.Request(f"{url}/api/chat", data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"})
    t0, ttft, parts, last = time.time(), None, [], {}
    with urllib.request.urlopen(req, timeout=1800) as r:
        for line in r:
            if not line.strip():
                continue
            d = json.loads(line)
            if d.get("error"):
                raise RuntimeError(d["error"])
            tok = d.get("message", {}).get("content", "")
            if tok:
                ttft = ttft if ttft is not None else time.time() - t0
                parts.append(tok)
            if d.get("done"):
                last = d
                break
    ec, ed = last.get("eval_count", 0), last.get("eval_duration", 0) or 1
    pc, pd = last.get("prompt_eval_count", 0), last.get("prompt_eval_duration", 0) or 1
    return {"answer": "".join(parts), "ttft_s": round(ttft or 0, 2), "wall_s": round(time.time() - t0, 2),
            "out_tok": ec, "tok_s": round(ec / ed * 1e9, 1), "prompt_tok": pc, "prompt_tok_s": round(pc / pd * 1e9, 1)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("models", nargs="+")
    ap.add_argument("--url", default="http://127.0.0.1:11434")
    ap.add_argument("--n", type=int, default=30, help="prompts (spread over chat/verdict/trap rows)")
    ap.add_argument("--num-ctx", type=int, default=16384)
    ap.add_argument("--max-tokens", type=int, default=1024)
    ap.add_argument("--val", default=VAL, help="prompt set (JSONL); default $CYBERDECK_AB_VAL")
    ap.add_argument("--openai", help="OpenAI-compatible base URL (llama-server), e.g. http://127.0.0.1:11436/v1")
    ap.add_argument("--out", default=os.path.join(ROOT, "logs", "model_ab", time.strftime("%Y%m%d_%H%M")))
    a = ap.parse_args()
    if not a.val:
        ap.error("--val (or CYBERDECK_AB_VAL) is required")
    rows = [json.loads(x) for x in open(a.val)]
    by = {}
    for r in rows:
        by.setdefault(r["meta"]["task"], []).append(r)
    pick, i = [], 0
    while len(pick) < min(a.n, len(rows)):
        for t in sorted(by):
            if i < len(by[t]) and len(pick) < a.n:
                pick.append(by[t][i])
        i += 1
    os.makedirs(a.out, exist_ok=True)
    summary = []
    for model in a.models:
        ask(a.url, model, "", "Say OK.", a.num_ctx, 0.4, 4, a.openai)
        res = []
        with open(os.path.join(a.out, model.replace("/", "_").replace(":", "_") + ".jsonl"), "w") as f:
            for k, r in enumerate(pick):
                sysm = next((m["content"] for m in r["messages"] if m["role"] == "system"), "")
                user = next(m["content"] for m in r["messages"] if m["role"] == "user")
                out = ask(a.url, model, sysm, user, a.num_ctx, 0.4, a.max_tokens, a.openai)
                probs, found = faithfulness.check(out["answer"], user)
                out.update(task=r["meta"]["task"], make=r["meta"].get("make"), flags=len(probs), backed=len(found),
                           problems=probs)
                res.append(out)
                f.write(json.dumps(out) + "\n")
                f.flush()
                print(f"{model} {k + 1}/{len(pick)} {out['task']:<16} ttft {out['ttft_s']:>6}s "
                      f"{out['tok_s']:>5} tok/s flags {out['flags']}", flush=True)
        med = lambda key: statistics.median(x[key] for x in res)
        summary.append((model, med("ttft_s"), med("tok_s"), med("prompt_tok_s"), sum(x["flags"] for x in res),
                        sum(x["backed"] for x in res), sum(1 for x in res if x["flags"]), len(res),
                        round(statistics.mean(x["out_tok"] for x in res))))
    with open(os.path.join(a.out, "summary.md"), "w") as f:
        f.write("| model | TTFT s (median) | decode tok/s | prompt tok/s | unsourced items | sourced items | "
                "answers with a flag | avg answer tokens |\n|---|---|---|---|---|---|---|---|\n")
        for s in summary:
            f.write(f"| {s[0]} | {s[1]} | {s[2]} | {s[3]} | {s[4]} | {s[5]} | {s[6]}/{s[7]} | {s[8]} |\n")
    print(open(os.path.join(a.out, "summary.md")).read())


if __name__ == "__main__":
    main()
