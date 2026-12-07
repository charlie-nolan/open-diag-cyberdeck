"""sourcing.json, the parts-sourcing settings shared by the package and its modules.

sourcing.local.json next to it (git-ignored) overrides any key, so your ZIP and yards stay on your machine."""
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
LOCAL_NAME = "sourcing.local.json"


def _merge(base, over):
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _merge(base[k], v)
        else:
            base[k] = v
    return base


def raw(path=None):
    """sourcing.json with sourcing.local.json from the same folder laid over it; {} when neither exists."""
    path = path or os.path.join(HERE, "sourcing.json")
    cfg = {}
    for p in (path, os.path.join(os.path.dirname(os.path.abspath(path)), LOCAL_NAME)):
        try:
            with open(p) as f:
                _merge(cfg, json.load(f))
        except FileNotFoundError:
            pass
    return cfg


def settings(path=None):
    """sourcing.json (+ local overrides); its relative DB paths are relative to the checkout."""
    cfg = raw(path)
    for k in ("kb_db", "yards_db"):
        if cfg.get(k):
            cfg[k] = os.path.join(ROOT, os.path.expanduser(cfg[k]))
    return cfg
