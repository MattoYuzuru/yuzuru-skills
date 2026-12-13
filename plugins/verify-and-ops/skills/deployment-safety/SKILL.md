---
name: deployment-safety
description: Audit and harden CI/CD pipelines, deployment scripts, rollouts, and load/fault envelopes. Use when changing delivery workflows, deploy scripts, or release gates; exclude ordinary local feature edits.
---

# Deployment & Ops Safety

Inspect actual pipeline/script files (`python3 -B scripts/delivery_inventory.py <root>` from this skill directory) and distinguish local dry checks from hosted execution.

## Non-negotiable deploy checks

1. **Shell safety:** enforce `set -euo pipefail`, quote every variable (`"${VAR:?must be set}"`), ban `rm -rf $UNSET/*`, ban `curl | sh`, and ban `git push --force`.
2. **Migration ordering:** schema expansion and backfill must complete and verify *before* switching traffic or removing legacy columns/paths.
3. **Supply chain & pinning:** pin external images/actions/dependencies; avoid leaking secrets in CI logs or fork PRs.
4. **Effect levels & rollback:** read-only inspection is L0; local edits are L1; staging is L3; production mutations or load/fault tests (L4/L5) require explicit authorization naming target, rate/duration envelope, stop conditions, monitoring, and verified rollback/restoration.

## Mechanical hooks

This plugin ships two `PreToolUse` Bash hooks (`guard_command.py` and `load_target_guard.py` via `hook_shell.py`) that block destructive root/home `rm -rf` and unauthorized non-localhost load tests automatically.
