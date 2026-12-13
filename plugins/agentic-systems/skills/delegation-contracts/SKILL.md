---
name: delegation-contracts
description: Coordinate subagents, parallel worktrees, and budget/resource isolation for large multi-stream tasks. Use when decomposing parallel work or designing multi-agent dispatchers; exclude small sequential fixes.
---

# Delegation Contracts

Default to **one** frontier agent with clean context for tightly coupled sequential work. Multi-agent overhead only pays off in four shapes:

1. **Cheap scout (`flash`) → strong synthesizer:** isolated read-only exploration, codebase/session audits, or broad research.
2. **Clean-context adversarial verifier:** independent diff/behavior review without implementation history.
3. **Parallel disjoint `git worktree` writers:** strictly non-overlapping file ownership.
4. **Deterministic code fan-out (`run_workflow` / Python):** identical checks or migrations across many independent items.

## Non-negotiable concurrency & budget invariants

- **Freeze interfaces first:** lock schemas/contracts before parallel writes start.
- **Isolate ALL shared runtime resources:** a `git worktree` does **not** isolate TCP ports, SQLite/DB files, Docker containers, volumes, or lockfiles. Assign dynamic/unique ports and per-worker paths, or enforce an explicit lock around shared resources.
- **Inherit budget & recursion depth:** pass explicit `max_depth` and remaining token/step/concurrency budget down the tree; children execute assigned scope and never spawn unbounded recursive planners.
- **Verify the integrated revision:** a child's local pass is not final proof — verify producer-consumer contracts after integration.
