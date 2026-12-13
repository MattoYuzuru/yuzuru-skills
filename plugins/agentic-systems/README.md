# Agentic Systems

## Capabilities

- `agentic-systems`: Tool-surface & output compaction, CLI-first / Code Mode MCP design, atomic disk-backed crash recovery with bounded in-memory buffers, and executable behavioral trajectory evals.
- `delegation-contracts`: High-leverage multi-agent topologies (cheap scout, clean-context verifier, disjoint worktrees, code fan-out) with shared-resource and budget-inheritance invariants.

## Trigger examples

- Design a bounded MCP server and crash-safe long-horizon task runner with behavioral trajectory evals.
- Coordinate parallel git worktrees with isolated ports, databases, and inherited step budgets.

## Non-trigger examples

- Edit Russian prose in a blog article.
- Check Central University LMS homework deadlines.

## External effects

- Architecture, tool design, and eval creation are local reads/writes (L0/L1).
- Delegated workers inherit the parent session's authorization boundaries and never gain extra external permissions.

## Platform support

- Codex, Claude Code, DeepSeek Harness (bundle), and Antigravity (`~/.gemini/config/skills/`).

## Local testing

```bash
python3 -B scripts/validate_plugins.py agentic-systems --strict
```

## Limitations

- Does not embed custom DAG planners or eval runtimes; delegates scheduling to each host's native subagent/workflow primitives.
