# Engineering Plugin Catalog

The December 2026 A/B-benchmarked compact core consolidates legacy SDLC persona plugins into three focused, hook-backed packages:

| Plugin | Owns | Hooks / Deterministic Helpers |
|---|---|---|
| `harness-engineering` | Agent-ready repos, Hashimoto ratchet fitness tests, doc/code reconciliation, zero-downtime migrations, capacity math, WCAG/CDP UI verification | `PreToolUse` `repository_pollution_guard.py`; `repository_inventory.py`, `capability_inventory.py`, `capacity_model.py`, `contrast_check.py` |
| `verify-and-ops` | Clean-context adversarial verification, finding validation, app/infra/agentic security review, CI/deploy & rollout safety (L0–L5) | `PreToolUse` Bash hooks `guard_command.py` + `load_target_guard.py` (`hook_shell.py`); `delivery_inventory.py` |
| `agentic-systems` | Bounded MCP/CLI tool surfaces, atomic disk-backed long-horizon state, executable behavioral trajectory evals, and parallel worktree delegation contracts | Native host orchestrators + [delegation-contracts](../../plugins/agentic-systems/skills/delegation-contracts/SKILL.md) |

Each plugin works independently without mandatory waterfall stages. Cross-plugin handoffs use
[artifact-contracts.md](../architecture/artifact-contracts.md).
