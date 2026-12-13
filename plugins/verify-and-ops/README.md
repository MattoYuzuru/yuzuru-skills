# Verify & Ops

## Capabilities

- `verify-and-ops`: Clean-context adversarial falsification, edge-case probing, false-positive rejection, and honest validation reporting.
- `security-review`: Defensive app, infrastructure, and agentic/MCP security review (prompt injection, confused-deputy, path traversal, secrets).
- `deployment-safety`: CI/CD and shell deploy hardening, effect levels (L0–L5), rollback gates, and `delivery_inventory.py`.
- `PreToolUse` Bash hooks (`guard_command.py`, `load_target_guard.py` via `hook_shell.py`): block destructive root/home `rm -rf` and unauthorized non-local load tests.

## Trigger examples

- Independently audit this service for concurrency bugs, security flaws, and deploy script hazards.
- Review an MCP tool adapter for indirect prompt injection and secret leakage.

## Non-trigger examples

- Write a new UI component from scratch.
- Search past Antigravity or Codex chat transcripts.

## External effects

- Reviews and local verification are L0/L1.
- Staging (L3) and production or load/fault tests (L4/L5) require explicit target, envelope, and rollback authorization.

## Platform support

- Codex, Claude Code, DeepSeek Harness (bundle), and Antigravity (`~/.gemini/config/skills/`).

## Local testing

```bash
python3 -B -m unittest discover -s plugins/verify-and-ops/skills/deployment-safety/scripts/tests
python3 -B -m unittest discover -s plugins/verify-and-ops/hooks/tests
```

## Limitations

- Bash hooks inspect shell commands within bounded POSIX grammar; host/container sandboxing remains the primary security boundary.
