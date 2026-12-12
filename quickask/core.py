"""No-Qt core: config (read from app/config.json like the deck app), the make list (kb/<make>.db), the retriever
per make (kb/kb_retriever.py, with vectors when the embedding model is there), the models (app/llm_backend.py:
RKLLM on the deck, Ollama on the PC, or the home PC's Ollama over Tailscale), and the prompt."""
import glob
import json
import os
import platform
import re
import sys
import threading

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "app")
KB = os.path.join(ROOT, "kb")
for p in (APP, KB):
    if p not in sys.path:
        sys.path.insert(0, p)

DEFAULTS = {
    "backend": "auto", "home": False, "home_url": "http://127.0.0.1:11434",
    "rkllm_lib": [f"{ROOT}/rknn-llm/rkllm-runtime/Linux/librkllm_api/aarch64/librkllmrt.so", "/usr/lib/librkllmrt.so"],
    "fast_model": [f"{ROOT}/models/rkllm/Qwen3-1.7B_W8A8_RK3588.rkllm", f"{ROOT}/models/rkllm/qwen2.5-3b-w8a8-rk3588.rkllm"],
    "deep_model": f"{ROOT}/models/rkllm/Qwen3-4B-Instruct-2507_W8A8_RK3588.rkllm",
    "ollama_fast": "qwen3:1.7b", "ollama_deep": "qwen3:4b-instruct-2507-q4_K_M",
    "home_fast": "qwen3.6:35b-a3b-q4_K_M", "home_deep": "qwen3-next:80b-a3b-instruct-q4_K_M",
    "max_context_len": 4096, "home_context_len": 16384, "embed_model": "", "embed_threads": 4, "kb_dir": KB,
    "rerank": {"on": False},
}
NOT_MAKES = {"vin", "romid", "cards", "general", "charm_reads", "eval"}
SYSTEM = ("You are an experienced mechanic answering a colleague's quick question. The make (and the car, when "
          "given) is named in the question header. Answer exactly what was asked in a few plain sentences, no "
          "headings or lists unless asked for steps. Use the MANUAL DATA when it covers the question and say "
          "which part of it you used; if it doesn't cover the question, say so in one sentence and answer from "
          "general mechanics, marked as such. Never invent torque specs, pinouts or part numbers: only values "
          "that appear in the MANUAL DATA. If you don't know, say so and name the test or page that would tell.")
DTC_RE = re.compile(r"\b[PBCU][0-9A-F]{4}\b", re.I)


def load_config():
    cfg = dict(DEFAULTS)
    path = os.path.join(APP, "config.json")
    if os.path.isfile(path):
        try:
            with open(path) as f:
                cfg.update({k: v for k, v in json.load(f).items() if k in DEFAULTS})
        except (OSError, ValueError):
            pass
    if os.environ.get("CYBERDECK_HOME") == "1" or "--home" in sys.argv:
        cfg["home"] = True
    for key in ("rkllm_lib", "fast_model", "deep_model"):
        cands = [cfg[key]] if isinstance(cfg[key], str) else list(cfg[key])
        d = DEFAULTS[key]
        cands += [d] if isinstance(d, str) else d
        cands = [os.path.expanduser(c) for c in cands]
        cfg[key] = next((c for c in cands if os.path.isfile(c)), cands[0])
    if not os.path.isfile(cfg["deep_model"]):
        cfg["deep_model"] = cfg["fast_model"]
    return cfg


def makes(kb_dir=None):
    """[(label, path)] for every kb/<make>.db, General last when kb/general.db exists."""
    kb_dir = kb_dir or KB
    out = []
    for p in sorted(glob.glob(os.path.join(kb_dir, "*.db"))):
        name = os.path.basename(p)[:-3]
        if "." in name or name in NOT_MAKES or name.startswith("."):
            continue
        out.append((name.replace("_", " ").title(), p))
    g = os.path.join(kb_dir, "general.db")
    if os.path.isfile(g):
        out.append(("General (any car)", g))
    return out


def parse_car(text):
    """'2005 Outback 2.5' / 'outback 2005' -> (model, year, engine) best effort; blanks when not given."""
    text = (text or "").strip()
    if not text:
        return None, None, None
    year = re.search(r"\b(19[89]\d|20[0-4]\d)\b", text)
    eng = re.search(r"\b\d\.\dL?\b|\b[A-Z]{2}\d{2,3}[A-Z]?\b", text)
    rest = re.sub(r"\b(19[89]\d|20[0-4]\d)\b|\b\d\.\dL?\b", " ", text)
    if eng and not re.match(r"\d", eng.group(0)):
        rest = rest.replace(eng.group(0), " ")
    model = " ".join(rest.split()).strip() or None
    return model, (year.group(0) if year else None), (eng.group(0) if eng else None)


def find_embed_model(cfg):
    want = (cfg.get("embed_model") or "").strip()
    if want.lower() == "off":
        return ""
    if want:
        return os.path.expanduser(want)
    hubs = [os.environ.get("HF_HUB_CACHE", ""), os.path.expanduser("~/.cache/huggingface/hub")]
    folders = [f"{ROOT}/models/qwen3emb"] + [d for h in hubs if h for d in sorted(
        glob.glob(os.path.join(h, "models--Qwen--Qwen3-Embedding-0.6B", "snapshots", "*")), reverse=True)]
    return next((d for d in folders if os.path.isfile(os.path.join(d, "config.json"))), "")


class Knowledge:
    """One Retriever per (make db, car), made on demand and cached; the embedder is shared."""

    def __init__(self, cfg):
        self.cfg = cfg
        self._cache = {}
        self._embed = None
        self._embed_tried = False
        self.lock = threading.Lock()

    def embedder(self):
        if not self._embed_tried:
            self._embed_tried = True
            d = find_embed_model(self.cfg)
            if d:
                try:
                    import embedder
                    self._embed = embedder.shared(d, threads=self.cfg.get("embed_threads", 4))
                    self._embed.warm()
                except Exception as e:  # noqa: BLE001
                    print(f"vector search off: {e}")
        return self._embed

    def retriever(self, db_path, car=""):
        model, year, engine = parse_car(car)
        key = (db_path, model, year, engine)
        with self.lock:
            if key not in self._cache:
                from kb_retriever import Retriever
                r = Retriever(db_path, model=model, year=year, engine=engine, embed=self.embedder(),
                              rerank=self.cfg.get("rerank"))
                r.kb_path = db_path
                self._cache[key] = r
            return self._cache[key]


def squeeze(t):
    return re.sub(r"-{4,}", "---", t or "")


def context(r, question, budget=3500):
    """Manual data for a question: the retriever's own mix (card + DTC procedure for codes, closest manual pages,
    then other knowledge), plus torque specs when the question asks for them."""
    parts = []
    if re.search(r"\btorque|tighten|ft-?lbs?|n[·.]?m\b|spec\b", question, re.I):
        try:
            specs = r.specs(re.sub(r"\b(torque|spec|specs|tighten|tightening|for|the|what|is|of|on|a)\b", " ", question,
                                   flags=re.I), limit=8)
            if specs:
                parts.append("[TORQUE SPECS as printed]\n" + "\n".join(specs))
        except Exception as e:  # noqa: BLE001
            print(f"specs skipped: {e}")
    try:
        parts.append(squeeze(r.context_for(question, budget=budget - sum(len(p) for p in parts))))
    except Exception as e:  # noqa: BLE001
        parts.append(f"(manual lookup failed: {e})")
    return "\n\n".join(p for p in parts if p.strip())[:budget]


def build_prompt(make, car, question, ctx, history):
    hist, used = [], 0
    for u, d in reversed(history):
        turn = f"Mechanic: {u}\nYou: {d}"
        if used + len(turn) > 1500:
            break
        hist.insert(0, turn)
        used += len(turn)
    head = f"{make}" + (f", {car}" if car else " (no particular model: say when the answer depends on the model or year)")
    return (f"CAR: {head}\n\nMANUAL DATA (this make's service manual pages, CHARM tables, diagnostic cards and "
            f"community notes found for the question; the manual wins):\n{ctx or '(nothing found for this question)'}\n\n"
            + ("CONVERSATION SO FAR:\n" + "\n".join(hist) + "\n\n" if hist else "")
            + f"Mechanic: {question}\n(Answer in 2-6 plain sentences. Name the manual section or table you relied on; "
            "if the MANUAL DATA doesn't cover it, say so first.)")


class Models:
    """fast / deep, loaded on first use. Home mode = the PC's Ollama over Tailscale when it answers, else local."""

    def __init__(self, cfg):
        self.cfg = cfg
        b = cfg["backend"]
        if b == "auto":
            b = "rkllm" if (platform.machine() == "aarch64" and os.path.isfile(cfg["rkllm_lib"])) else "ollama"
        self.backend = b
        self.models = {}
        self.where = {}
        self.lock = threading.RLock()

    def label(self, role):
        return self.where.get(role, "not loaded")

    def get(self, role):
        import llm_backend as lb
        with self.lock:
            if role in self.models:
                return self.models[role]
            temp = 0.4 if role == "fast" else 0.1
            if self.cfg.get("home"):
                have = lb.ollama_models(self.cfg["home_url"])
                name = self.cfg[f"home_{role}"]
                if have and any(h in (name, name + ":latest") for h in have):
                    m = lb.OllamaModel(name, system_prompt=SYSTEM, url=self.cfg["home_url"], temperature=temp,
                                       num_ctx=self.cfg["home_context_len"])
                    self.models[role], self.where[role] = m, f"PC {name}"
                    return m
            if self.backend == "rkllm":
                for other in list(self.models):
                    self.models.pop(other).release()
                path = self.cfg[f"{role}_model"]
                m = lb.RKLLMModel(path, self.cfg["rkllm_lib"], system_prompt=SYSTEM,
                                  max_context_len=self.cfg["max_context_len"], temperature=temp)
                self.where[role] = os.path.basename(path).replace(".rkllm", "")
            else:
                name = self.cfg[f"ollama_{role}"]
                m = lb.OllamaModel(name, system_prompt=SYSTEM, temperature=temp, num_ctx=self.cfg["max_context_len"])
                self.where[role] = f"Ollama {name}"
            self.models[role] = m
            return m

    def abort(self):
        for m in self.models.values():
            try:
                m.abort()
            except Exception:  # noqa: BLE001
                pass


def slash(r, text):
    """/torque <part>, /spec, /fsm <words>, /labor <job>, /dtc <code>: straight from the DB, no model. None if not a command."""
    m = re.match(r"^/(torque|spec|specs|fsm|manual|labor|dtc|code)\s*(.*)$", text.strip(), re.I)
    if not m:
        return None
    cmd, arg = m.group(1).lower(), m.group(2).strip()
    if not arg:
        return f"usage: /{cmd} <words>"
    try:
        if cmd in ("torque", "spec", "specs"):
            rows = r.specs(arg, limit=12)
            return "\n".join(rows) if rows else f"No torque spec for '{arg}' in this make's DB (no guess: ask the manual page with /fsm)."
        if cmd in ("fsm", "manual"):
            hits = r.search_fsm(arg, k=4, chars=1200)
            return "\n\n".join(squeeze(h) for h in hits) if hits else "Nothing close in the manual."
        if cmd == "labor":
            rows = r.labor(arg, limit=10)
            return "\n".join(rows) if rows else "No CHARM labor rows for that."
        if cmd in ("dtc", "code"):
            code = arg.upper().split()[0]
            d = r.dtc(code, chars=4000)
            c = r.card(code) if hasattr(r, "card") else ""
            return "\n\n".join(x for x in (d, c) if x) or f"{code}: not in this make's DB."
    except Exception as e:  # noqa: BLE001
        return f"lookup failed: {e}"
