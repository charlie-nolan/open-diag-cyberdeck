# Quick Ask

One window, no intake: pick a make, type a question, get the deck model's answer built from that make's
knowledge DB (`kb/<make>.db`), with the manual excerpts it was given shown beside the answer so you can check
it. For "what's the torque on a Tahoe water pump bolt" moments when opening a full case is too much.

```
cd ~/open-diag-cyberdeck && venv/bin/python -m quickask          # deck models (RKLLM on the Pi, Ollama on the PC)
venv/bin/python -m quickask --home                             # the PC's big Ollama models over Tailscale
venv/bin/python -m quickask --install-icon                     # app-drawer entry
venv/bin/python quickask/tests/test_quickask.py                # headless tests
```

- **Make**: every `kb/<make>.db` the deck has, plus "General (any car)" when `kb/general.db` exists.
- **Car (optional)**: "2005 Outback 2.5" or "2003 Tahoe 5.3" scopes the manual rows to that model/year/engine
  the same way Intake does. Empty = the whole make; the model is told to say when the answer depends on the model.
- **Deeper model**: the 4B (deck) or the 80B instruct (Home) instead of the fast model.
- **Lookups without the model**: `/torque <part>`, `/fsm <words>`, `/labor <job>`, `/dtc <code>`, and the
  "Manual only" button. These print the DB rows as stored, never a guess.
- The last few exchanges are kept in the prompt (not in the model's memory), so follow-ups work; the make
  change or Clear starts over.

Works with: the [Home app](../app/README.md) (open a full case when the question grows), the
[Manual Viewer](../manualdeck/README.md) (browse the page the answer cites) and the [Office app](../bizdeck/README.md).
Databases: [kb/README.md](../kb/README.md). Decisions: [ADR-0016](../docs/adr/0016-office-apps.md).

Reads `app/config.json` for the same model paths, backend and Home settings as the deck app, and uses
`app/llm_backend.py`, `kb/kb_retriever.py` and `kb/embedder.py` (vectors when `models/qwen3emb` is there).
No file of the deck app is changed. Same no-bias rule: nothing symptom->cause is in the code; the retriever's
synonyms are the only vocabulary help.
