---
name: architecture-and-ui
description: Handle high-leverage system architecture, zero-downtime migrations, capacity math, and frontend visual/accessibility verification. Use when making boundary, consistency, migration, or UI quality/a11y decisions; exclude routine coding.
---

# Architecture & UI Verification

Focus only on irreversible boundaries, operational semantics, and verifiable UI defects — skip generic design ceremony.

## Architecture & migrations

1. **Boundaries & fitness:** separate pure domain logic from I/O/transport adapters; enforce layer boundaries mechanically via an automated import/architecture test in the test suite.
2. **Failure & consistency semantics:** for state-mutating paths, explicitly verify atomicity, idempotency keys under concurrent delivery, ordering, timeouts, cancellation, and non-retry of ambiguous external mutations.
3. **Zero-downtime schema/data migrations:** never perform destructive in-place `DROP COLUMN` or breaking renames in a single step. Use **expand → dual-write/backfill → verify/reconcile → switch reads → contract**, with an explicit rollback path.
4. **Capacity math:** run `python3 -B scripts/capacity_model.py` (from this skill directory) when estimating RPS, bandwidth, storage, or availability; separate measured inputs from assumptions.

## Frontend visual & accessibility verification

1. **Color contrast (WCAG AA/AAA):** run `python3 -B scripts/contrast_check.py <fg_hex> <bg_hex>` rather than eyeballing contrast ratios (require >= 4.5:1 normal text, >= 3.0:1 large text/UI components).
2. **Security & DOM hygiene:** never interpolate untrusted text into `innerHTML` / `dangerouslySetInnerHTML`; use `textContent` or strict sanitization.
3. **Real UI evidence:** when a live UI/browser is available, inspect rendered layout, console errors, network failures, and keyboard/ARIA semantics via CDP (`agent-chrome`) and report what was actually observed vs unverified.
