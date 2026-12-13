# Harness Engineering

## Capabilities

- `harness-engineering`: Hashimoto ratchet workflow, mechanical fitness checks, doc/code drift reconciliation, and `repository_inventory.py` / `capability_inventory.py`.
- `architecture-and-ui`: Layer boundaries, consistency semantics, zero-downtime expand-contract migrations, `capacity_model.py`, and `contrast_check.py` WCAG + CDP UI verification.
- `PreToolUse` hook (`repository_pollution_guard.py`): blocks writing `.venv`, `node_modules`, `__pycache__`, `.pyc`, and other runtime artifacts via file tools.

## Trigger examples

- Improve repository agent readiness and add mechanical architecture layer checks.
- Plan a zero-downtime expand-contract schema migration and verify UI WCAG contrast.

## Non-trigger examples

- Fix a trivial one-line typo in a README.
- Perform a production load test or security penetration audit.

## External effects

- Inventory, contrast/capacity math, and audits are read-only (L0).
- Harness scripts, test checks, and doc reconciliation are local writes (L1).
- Destructive deletions and credential-system changes require explicit authorization.

## Platform support

- Codex, Claude Code, DeepSeek Harness (bundle), and Antigravity (`~/.gemini/config/skills/`).

## Local testing

```bash
python3 -B -m unittest discover -s plugins/harness-engineering/skills/harness-engineering/scripts/tests
python3 -B -m unittest discover -s plugins/harness-engineering/skills/architecture-and-ui/scripts/tests
python3 -B -m unittest discover -s plugins/harness-engineering/hooks/tests
```

## Limitations

- `repository_pollution_guard.py` intercepts file-writing tools, not arbitrary shell commands.
