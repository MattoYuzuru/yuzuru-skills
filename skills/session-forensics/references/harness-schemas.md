# Cross-Harness Session Storage Reference

Use this reference only when diagnosing missing sessions, schema changes, or parser edge cases.

## Antigravity (`ag`)

- **Default root:** `~/.gemini/antigravity` (`AGENT_SESSIONS_AG_DIR`)
- **Fast index:** `conversation_summaries.db` (SQLite WAL, open with `mode=ro`):
  - `conversation_summaries`: `conversation_id`, `title`, `preview`, `step_count`, `last_modified_time`, `workspace_uris`, `status`, `agent_name`, `parent_conversation_id`, `nesting_depth`.
  - `conversations_fts`: FTS5 index over titles and conversation text.
- **Transcripts:** `brain/<conversation_id>/.system_generated/logs/transcript.jsonl` (compact) and `transcript_full.jsonl` (full). Truncated tool outputs live at `brain/<id>/.system_generated/steps/<step>/output.txt`.
- **Record types:** `USER_INPUT`, `PLANNER_RESPONSE` (`model`, `input_tokens`, `cache_read_tokens`, `output_tokens`, plaintext `thinking`, `content`, `tool_calls[{name, args}]`), `GENERIC`, `ERROR_MESSAGE`, `SYSTEM_MESSAGE`.
- **Subagent linkage:** `conversation_summaries.parent_conversation_id = <parent_id>` (recursive).
- **Gotchas:** Do not parse binary protobufs in `conversations/*.db`; `tool_calls` uses key `args`.

## DeepSeek Harness (`dsh`)

- **Default root:** `~/.dsh` (`AGENT_SESSIONS_DSH_DIR`)
- **Fast index:** `storages/session_projcache/sessions/<session_id>.json` (uncompressed JSON with `record.identity` and `record.rows`: `title`, `sessionStats`, `tokenUsage`, `yuzuruSessionCost`, `subagent`, `subagentCatalog`, `modelSelection`).
- **Transcripts:** `sessions/<encoded_cwd>/<session_id>/session.v4.jsonl.zstd` (or `v3`), zstd-compressed. Root sessions are normally `session-<uuid>`; subagents are often bare `<uuid>`.
- **Record types:** `session`, `session/title`, `model/selection`, `subagent/descriptor`, `subagent/catalog` (`childId`, `mode`, `label`, `name`), `user/message`, `assistant/message` (`content` blocks with plaintext `reasoning` and `text`, plus `usage`), `tool/call`, `tool/result`, `assistant/attempt`.
- **Subagent linkage:** `subagent/catalog` in parent and `session.parentSession` in child; external hub agents (`mode: "external"`) may not have local DSH transcripts.
- **Gotchas:** Plain `rg` misses `.zstd` files; filter `user/message` where `source.kind` is `working-directory`/`system`/`subagent`/`team` or content begins with `<system-reminder>`.

## Codex (`codex`)

- **Default root:** `~/.codex` (`AGENT_SESSIONS_CODEX_DIR`)
- **Fast index:** `state_5.sqlite` (WAL, `mode=ro`): `threads` (`id`, `title`, `cwd`, `model`, `reasoning_effort`, `tokens_used`, `created_at`, `updated_at`, `source`, `first_user_message`, `agent_nickname`, `agent_path`, `rollout_path`, `attached_thread_parent_id`) and `thread_spawn_edges` (`parent_thread_id`, `child_thread_id`).
- **Transcripts:** `thread_history_1.sqlite` (often >1 GB — always query indexed `WHERE thread_id = ?` in `mode=ro`): `thread_turns` and `thread_items` (`userMessage`, `agentMessage`, `reasoning`, `commandExecution`, `mcpToolCall`, `fileChange`, `webSearch`, `collabAgentToolCall`, `subAgentActivity`).
- **Subagent linkage:** `thread_spawn_edges.parent_thread_id`, `threads.attached_thread_parent_id`, and `collabAgentToolCall.receiverThreadIds`.
- **Gotchas:** Most `rollout_path` JSONL files are pruned from `sessions/`; always read `thread_history_1.sqlite`. Reasoning is mostly stored as `encrypted_content`; only non-empty `summary[]` entries are readable locally.

## Claude Code (`claude`)

- **Default root:** `~/.claude` (`AGENT_SESSIONS_CLAUDE_DIR`)
- **Transcripts:** `projects/<encoded_cwd>/<session_id>.jsonl` and `projects/<encoded_cwd>/<session_id>/subagents/agent-*.jsonl`.
- **Record types:** `summary`, `user` (contains both human text prompts and `tool_result` blocks plus `<system-reminder>` notices), `assistant` (`model`, `usage`, `content` blocks `thinking`, `text`, `tool_use`).
- **Gotchas:** Signed empty `thinking` blocks (`thinking: ""` with `signature`) indicate redacted reasoning and are counted separately from plaintext thinking.
