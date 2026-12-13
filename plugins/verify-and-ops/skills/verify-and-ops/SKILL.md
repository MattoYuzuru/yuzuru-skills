---
name: verify-and-ops
description: Independently verify behavior, reproduce defects, filter false positives, and validate edge cases. Use when asked to review, audit, debug, or prove readiness of code changes; exclude routine greenfield coding.
---

# Adversarial Verification & Ops

Route specialized checks to sibling skills when needed: [security-review](../security-review/SKILL.md) (app, infra, and agentic threats) and [deployment-safety](../deployment-safety/SKILL.md) (CI/CD, deploy scripts, rollouts).

Treat author claims and unit-test passes as hypotheses until verified against intended contracts, real edge cases, and runtime evidence.

## Falsification workflow

1. **Establish intended behavior first:** read specs, docstrings, DB triggers, and callers before calling anything a bug. Do **not** "fix" intentional invariants (rate limits, append-only audit triggers, fail-closed guards).
2. **Probe high-yield failure boundaries:**
   - concurrency, races, check-then-act outside locks/transactions;
   - idempotency, duplicate deliveries, retries after ambiguous 5xx/timeouts;
   - partial failures, non-atomic writes, crash recovery, rollback/cleanup, unbounded in-memory output/history growth;
   - boundary/malformed inputs, stale caches/state, encoding/path escapes.
3. **Classify every finding strictly:**
   - **Confirmed defect:** reproduced or mechanically proven (file:line, trigger, expected vs actual, impact, regression test).
   - **Design risk / missing evidence:** unverified gap stated honestly.
   - **Intentional behavior (rejected non-issue):** explicitly documented so reviewers don't break it.
4. **Honest evidence:** report exact executed commands, exit codes, and pass counts. Distinguish unit, integration, E2E, and production verification; name any untested runtime explicitly.
