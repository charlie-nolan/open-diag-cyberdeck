# Architecture decision records

| ADR | Title |
|---|---|
| [0001](0001-no-code-comments.md) | No code comments; a ratchet keeps the count going down |
| [0002](0002-gui.md) | Home app (app/cyberdeck_gui.py, app/ui/): config, models, case, screens |
| [0003](0003-ssm.md) | Subaru SSM2 over K-line and the OBDLink EX (app/ssm/) |
| [0004](0004-backends.md) | Model backends (app/llm_backend.py) |
| [0005](0005-app.md) | App checks, OBD-II, telemetry and voice (app/) |
| [0006](0006-retrieval.md) | Search and retrieval (kb/kb_retriever.py) |
| [0007](0007-kb.md) | Knowledge DB builders (kb/) |
| [0008](0008-cards.md) | Card baking and forum-fix extraction (card_baking/) |
| [0009](0009-gm.md) | GM / Chevrolet pipeline and live data (makes/) |
| [0011](0011-parts.md) | Parts sourcing and junkyard quotes (parts_sourcing/) |
| [0013](0013-team.md) | Team mode (team/, teamdeck/) |
| [0014](0014-tools.md) | Build and deck tools (tools/) |
| [0015](0015-nhtsa-scrapers.md) | NHTSA and Reddit loaders (kb/sources/) |
| [0016](0016-workflow-wide-then-narrow.md) | 8-screen Suspects-to-Repair-Plan workflow, wide-then-narrow retrieval, and deterministic helpers |
| [0017](0017-qwen4-reasoning-and-distillation.md) | Qwen4 reasoning_budget_tokens control, 8 GB MoE server tuning, and balanced distillation |
