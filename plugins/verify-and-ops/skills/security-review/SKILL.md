---
name: security-review
description: Perform defensive application, infrastructure, and agentic security reviews. Use when auditing trust boundaries, untrusted inputs, shell/CI scripts, secrets, or AI tool/MCP surfaces; exclude offensive exploitation.
---

# Security Review (App, Infra & Agentic)

Validate reachability and concrete impact against real trust boundaries before confirming a vulnerability.

## Classic app & infra boundaries

- **Injection & execution:** SQLi, command injection, unquoted shell variables (`rm -rf $VAR/*`), `curl | sh`, unsafe deserialization, XSS (`innerHTML`).
- **Filesystem & network:** path traversal (`os.path.join` without `resolve().is_relative_to(root)` and symlink checks), SSRF, open redirects forwarding auth headers.
- **Auth & secrets:** missing authn/authz/IDOR, secrets leaked into logs/exceptions/command args/repos, over-broad CI permissions or unpinned actions.

## Agentic & MCP security boundaries

- **Indirect prompt injection:** untrusted text from webhooks, issues, web pages, PRs, or MCP responses must be framed strictly as untrusted data (never interpolated into instruction/system envelopes) and bounded in size.
- **Confused-deputy & tool chaining:** enforce path/target/effect allowlists in deterministic tool code, not prompt text.
- **Output & secret hygiene:** redact tokens/headers before returning tool outputs or error logs to model context; enforce bounded truncation with metadata (`truncated: true`).
- **Sandbox reality:** prompt rules and approval dialogs are not security boundaries; real isolation requires OS/container sandboxes and deterministic `exit 2` hooks.
