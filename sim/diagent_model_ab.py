#!/usr/bin/env python3
"""Run diagent's scenario tests (`python3 -m sim.diagent test --agent pc`) with another model as the agent, without
editing any config file. Used for model A/Bs; the result line and log path are diagent's own.

    python3 sim/diagent_model_ab.py MODEL [scenario-name-filters ...]          # an Ollama model
    python3 sim/diagent_model_ab.py --openai http://127.0.0.1:11436/v1 NAME [filters ...]
        # any OpenAI-compatible server (llama.cpp's llama-server), e.g. a model this Ollama can't run yet

The OpenAI path sends the same messages, tools, temperature and think setting as harness.OllamaChat; it only
converts message shapes (tool-call ids, JSON-string arguments) both ways.
"""
import json
import os
import sys
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from sim.diagent import config, harness  # noqa: E402

args = sys.argv[1:]
openai_url = None
if args and args[0] == "--openai":
    openai_url, args = args[1].rstrip("/"), args[2:]
model, filters = args[0], args[1:]

class OpenAIChat:
    def __init__(self, url, model, num_ctx=16384, temperature=0.2, think=False, timeout=600):
        self.url, self.model, self.temperature, self.think, self.timeout = url, model, temperature, think, timeout
        self.name = f"openai:{model}"

    @staticmethod
    def _convert(messages):
        out, pending, n = [], [], 0
        for m in messages:
            m = dict(m)
            if m.get("role") == "assistant" and m.get("tool_calls"):
                tcs = []
                for tc in m["tool_calls"]:
                    f = tc.get("function", tc)
                    n += 1
                    tid = tc.get("id") or f"call_{n}"
                    a = f.get("arguments", {})
                    tcs.append({"id": tid, "type": "function",
                                "function": {"name": f.get("name"), "arguments": a if isinstance(a, str) else json.dumps(a)}})
                    pending.append(tid)
                m["tool_calls"] = tcs
                m["content"] = m.get("content") or ""
            elif m.get("role") == "tool":
                m["tool_call_id"] = pending.pop(0) if pending else f"call_{n}"
                m.pop("tool_name", None)
            out.append(m)
        return out

    def chat(self, messages, tools):
        body = {"model": self.model, "messages": self._convert(messages), "tools": tools, "stream": False,
                "temperature": self.temperature,
                "chat_template_kwargs": {"enable_thinking": bool(self.think)}}
        req = urllib.request.Request(f"{self.url}/chat/completions", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=self.timeout) as r:
            msg = json.loads(r.read())["choices"][0]["message"]
        calls = []
        for tc in msg.get("tool_calls") or []:
            f = tc.get("function", {})
            a = f.get("arguments") or {}
            if isinstance(a, str):
                try:
                    a = json.loads(a)
                except ValueError:
                    a = {"_unparsed": a}
            calls.append({"name": f.get("name"), "arguments": a})
        keep = {"role": "assistant", "content": msg.get("content") or "",
                "tool_calls": [{"id": tc.get("id"), "function": {"name": c["name"], "arguments": c["arguments"]}}
                               for tc, c in zip(msg.get("tool_calls") or [], calls)]}
        return {"content": msg.get("content") or "", "tool_calls": calls, "message": keep}

_load = config.load
config.load = lambda: dict(_load(), home_fast=model, agent_role="home_fast",
                           **({"local_url": openai_url, "home_url": openai_url} if openai_url else {}))
if openai_url:
    harness.ollama_has = lambda url, name, timeout=3: True
    harness.OllamaChat = OpenAIChat
sys.argv = ["sim.diagent", "test", "--agent", "pc", *filters]
from sim.diagent.__main__ import main  # noqa: E402

print(f"agent model: {model}" + (f" via {openai_url}" if openai_url else ""), flush=True)
main()
