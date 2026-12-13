---
name: session-forensics
description: Inspect, audit, or continue local sessions across Antigravity, DSH, Codex, and Claude Code, including prompts, replies, thinking, tool calls, metrics, errors, and recursive subagents. Use when asked to check another harness session or mine execution traces; exclude workspace code search.
---

# Session Forensics

Inspect local agent sessions across Antigravity (`ag`), DeepSeek Harness (`dsh`), Codex (`codex`), and Claude Code (`claude`) through one deterministic CLI instead of probing dot-directories or grepping compressed logs and SQLite databases by hand.

## Workflow

Resolve this installed skill directory (or run `agent-sessions` if linked in `PATH`). Every lookup is read-only.

```bash
python3 -B scripts/agent_sessions.py doctor
python3 -B scripts/agent_sessions.py list --harness all --query "<topic>" --limit 10 --format md
python3 -B scripts/agent_sessions.py inspect "<id-or-latest>" --harness "<harness>" --depth all --format md
```

### Default forensic bundle

When the user asks to check, audit, debug, or continue a session in another harness, collect the **complete forensic bundle by default** without making the user spell out every field:

1. **Locate** the target session via `list` (or pass `latest` / a fuzzy title directly to `inspect`). Harness aliases from an optional local overlay config (`~/.config/session-forensics/config.json`) resolve automatically (including voice-STT spellings and project nicknames).
2. **Inspect** with `--depth all` so you retrieve:
   - clean user prompts (system reminders filtered out) and assistant replies;
   - thinking/reasoning traces (note explicitly when a harness encrypts or redacts reasoning, e.g. Codex `encrypted_content` or Claude signed empty thinking);
   - tool calls, outputs, and errors;
   - token, latency, retry, and cost metrics;
   - **all child subagents recursively** (prompts, thinking, tool calls, replies, and metrics).
3. **Protect your main context** on large trees: if `list` shows `subagent_count >= 4` or `inspect` output would be bulky, run `dump <target> --out <temp-or-scratch-dir>` and delegate reading `summary.md` + `subagents/*.md` to a cheap read-only subagent (`flash`/`fast`) that returns a grounded synthesis.
4. **Drill down** with `trace <target> --errors-only | --tools-only | --thinking-only | --subagent <id>` instead of re-reading the entire tree.

Read `references/harness-schemas.md` only when troubleshooting a missing log, unexpected schema, or new harness storage version.

## Local user overlay (optional)

Users can tailor `agent-sessions` to their machine without modifying this shareable skill by creating `~/.config/session-forensics/config.json` (or setting `SESSION_FORENSICS_CONFIG`) with:

- `roots`: custom paths for `ag`, `dsh`, `codex`, `claude`;
- `harness_aliases`: custom or voice-STT spellings mapped to `ag|dsh|codex|claude`;
- `project_aliases`: short project nicknames expanded during `--query`;
- `default_depth` / `default_include`: preferred defaults.

## Guardrails

- Never run raw `rg` over `~/.dsh`, `~/.codex`, or `~/.gemini/antigravity` to search sessions: DSH logs are `.zstd`-compressed, 90%+ of Codex history lives only in `thread_history_1.sqlite` (not `sessions/*.jsonl`), and Antigravity `conversations/*.db` are binary protobufs.
- Keep all SQLite reads strictly read-only (`mode=ro`) and never modify harness databases or session locks.
- Keep secret redaction enabled by default (do not pass `--no-redact` unless explicitly needed and authorized).
- Never write `dump` output inside a Git repository; use scratch or temp directories.
