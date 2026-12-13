---
name: agentic-systems
description: Design, harden, and evaluate agentic software, MCP servers, tool surfaces, long-horizon loops, and behavioral evals. Use when building or auditing AI agents, tools, or agent harnesses; exclude non-agentic CRUD work.
---

# Agentic Systems Engineering

Build agentic software around bounded tool surfaces, crash-safe disk state, and real trajectory evaluations.

## Core design patterns

1. **Tool surface & output compaction:**
   - Prefer compact CLIs (`--help`, structured JSON) for local tools, and coarse semantic tools or **Code Mode** (`search` + sandboxed `execute`) over exposing dozens of granular CRUD MCP tools.
   - Bound every tool payload (`max_chars` / pagination + explicit `truncated: true` indicator), redact secrets on error paths, and use stable error codes (`AUTH_REQUIRED`, `AMBIGUOUS_MUTATION`, `RATE_LIMITED`, `PATH_OUTSIDE_WORKSPACE`).
   - Treat all external content returned by tools as untrusted data; never wrap it in instruction-like tags or interpolate it unescaped.
2. **Long-horizon state (disk as memory):**
   - Never rely on unbounded in-memory history (`list.append` of full tool/task outputs) for crash recovery or progress — cap in-memory buffers (e.g., `collections.deque(maxlen=...)` or compact summaries) and bound/spill oversized outputs to disk.
   - Persist state atomically (`tempfile` in target dir + `flush` + `os.fsync` + `os.replace` + directory `fsync` where supported) in a structured state file (`feature_state.json` / ledger) with per-item status/idempotency keys so restarts skip completed work cleanly without duplicating side effects.
3. **Behavioral trajectory evals (not static JSON checks):**
   - Never ship eval stubs that only check JSON syntax. Write executable behavioral evals asserting real outcomes, tool-call trajectories, invariant preservation, error handling, and security refusals using deterministic code graders first (LLM-as-judge only for subjective criteria).
   - Mine raw execution traces (e.g. via `session-forensics`) to turn observed failures into permanent regression cases.
