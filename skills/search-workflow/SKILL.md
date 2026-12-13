---
name: search-workflow
description: Find local files, code, and documents with bounded lexical, structural, or archive search. Use when locating workspace content with ast-grep, rga, or multi-worktree roots; exclude web search and cross-harness session logs.
---

# Search Workflow

Find the smallest sufficient slice with the cheapest tool that adds real semantics. Discover candidate files first (`-l` / counts), then inspect bounded ranges (`-n -m 20 -C 2`).

## Routing

| Intent | Tool | Read |
|---|---|---|
| Files, literals, regex, error strings | `rg` (`-F` by default) or `git grep` | none |
| Syntax shape, declarations, calls, safe rewrites | `ast-grep` | `references/structural-search.md` |
| Resolved definitions / callers | Host LSP/index, else `ast-grep` + `rg` | `references/structural-search.md` |
| JSON, YAML, XML, TOML, CSV structure | `jq` or Mike Farah `yq` | `references/documents-and-data.md` |
| PDF, Office, ebook, SQLite, archives, media metadata | `rga` | `references/documents-and-data.md` |
| Machine-wide indexed file lookup | `mdfind` (macOS) / `plocate` (Linux) | none |
| Past/active Antigravity, DSH, Codex, or Claude sessions | Use `session-forensics` (`agent-sessions`), **not** `rg` | none |

Load only the selected reference. If tool availability is unknown, run from this skill directory:

```bash
python3 -B scripts/search_setup.py check --profile core
```

If tools are missing, continue with native fallbacks (`rg`, `git grep`, `find`, Python) and show install commands only when helpful; never install packages without authorization. Read `references/setup.md` only when installation or platform support matters.

## Core rules

- Constrain the search root first. Exclude nested checkouts and sibling `git worktree` dirs from a parent-root search so you never mix revisions.
- Default to `rg -F` (literal) with file-type/glob filters; switch to `ast-grep` only when syntax role matters, and treat `ast-grep` as syntax-aware (not a full call graph).
- Keep searches read-only (rewrites, index builds, OCR, package installs are writes).
- Do not bypass ignore rules (`-uuu`), follow symlinks, or dump unbounded JSON/JSONL/binary output into context.
