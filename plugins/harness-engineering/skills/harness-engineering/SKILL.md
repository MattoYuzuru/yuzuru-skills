---
name: harness-engineering
description: Engineer the repository harness, mechanical fitness checks, runtime verification loops, and doc/artifact hygiene. Use when improving agent readiness, enforcing architecture boundaries, fixing test/repo pollution, or reconciling doc drift; exclude pure feature coding.
---

# Harness Engineering

Improve the mechanical environment around coding agents (`Agent = Model + Harness`). Prefer deterministic checks (`exit 2` hooks, linters, structural tests, compact CLIs) over long prose rules.

## Workflow (Hashimoto Ratchet)

1. **Map first:** run `python3 -B scripts/repository_inventory.py <project-root>` (or `scripts/capability_inventory.py` for tools/credentials without exposing secret values) from this skill directory.
2. **Ratchet recurring failures into code:** whenever a bug, layer leak, flaky test, or repo-pollution pattern appears, add a mechanical check that fails loudly (import/layer fitness test, linter, pre-tool hook, or smoke script) instead of adding another prose paragraph.
3. **Keep root instructions as a ~50–100 line map:** root `AGENTS.md` / `README.md` should hold only verified build/test commands, environment invariants, and links to canonical docs. Reconcile doc/code drift against live source and runtime; never blindly assume code or docs are right when they conflict.
4. **Close the runtime verification loop:** ensure tests use isolated temp directories/ports (never writing state DBs or caches into the repo), deterministic synchronization (no `sleep` races), and fast reproducible checks.
5. **Conservative cleanup:** before deleting dead code or files, check dynamic references, configs, and entrypoints; separate confirmed dead artifacts from intentional invariants.

## Guardrails

- Never commit caches, `.pyc`, local DBs, or temp test outputs into a repository (the bundled `PreToolUse` hook `repository_pollution_guard.py` blocks writing transient paths via file tools).
- Never create giant static dumps, speculative abstractions, or heavy indexes without measured need.
- Read-only audits are L0; local harness/test/doc fixes are L1; destructive deletions or credential-system changes require explicit authorization.
