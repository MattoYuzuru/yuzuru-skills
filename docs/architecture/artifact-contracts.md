# Artifact and Handoff Contracts

Schemas live in `schemas/artifacts/`; valid copyable examples live in `assets/artifacts/`. Use them
when an artifact crosses plugin boundaries, drives a material decision, or supports a completion
claim. Tiny tasks may use a short paragraph or checklist instead of verbose metadata.

## Proportionality

- Small focused change: objective, checks, result, limitations.
- Multi-file feature: artifact metadata plus acceptance criteria and evidence bundle.
- Architecture, migration, deployment, or release: metadata, decisions, work package, and evidence.
- High-risk or long-lived work: stable IDs, owners, assumptions, unresolved questions, and explicit
  supersession.

## Handoffs

| Producer | Typical consumer | Contract |
|---|---|---|
| `harness-engineering` | all workflows | Navigation, mechanical fitness checks, migration/UI verification, repo hygiene |
| `agentic-systems` | `verify-and-ops` | Tool boundaries, crash-safe disk state, behavioral evals, parallel worktree scopes |
| `verify-and-ops` | `harness-engineering` / caller | Confirmed defects vs intentional invariants, security findings, deploy/rollback checks |

When artifacts disagree, identify status, recency, evidence, and ownership. Do not silently select
one. Correct or supersede the wrong artifact and record the resolution.

## Parallel delegation and execution traces

Use [delegation-contracts](../../plugins/agentic-systems/skills/delegation-contracts/SKILL.md)
with each host's native subagent/workflow primitives rather than maintaining bespoke JSON DAG files.
Inspect cross-harness execution traces and metrics via [session-forensics](../../skills/session-forensics/SKILL.md)
(`agent-sessions`). Mutable dumps and trace outputs always belong outside package and repository roots.
