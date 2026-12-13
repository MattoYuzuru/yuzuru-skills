#!/usr/bin/env python3
"""Cross-harness local session forensics CLI (Antigravity, DSH, Codex, Claude Code).

Read-only inspection of local transcripts, thinking/reasoning traces, tool calls,
errors, metrics, and recursive subagent trees. Standard library only.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

sys.dont_write_bytecode = True

# Support running both as direct symlink (~/.local/bin/agent-sessions) and via python3 scripts/agent_sessions.py
_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

from _forensics_adapters import (  # noqa: E402
    HARNESS_CANONICAL,
    ag_doctor,
    ag_inspect,
    ag_list,
    ag_resolve_target,
    claude_doctor,
    claude_inspect,
    claude_list,
    claude_resolve_target,
    codex_doctor,
    codex_inspect,
    codex_list,
    codex_resolve_target,
    default_roots,
    dsh_doctor,
    dsh_inspect,
    dsh_list,
    dsh_resolve_target,
    expand_query_terms,
    load_overlay_config,
    resolve_harness_name,
    sort_key_ts,
)

ALL_SECTIONS = ("prompts", "replies", "thinking", "tools", "metrics", "subagents")


def _emit_json(data: Any, pretty: bool = False) -> None:
    if pretty:
        print(json.dumps(data, ensure_ascii=False, indent=2))
    else:
        print(json.dumps(data, ensure_ascii=False, separators=(",", ":")))


def _err(code: str, message: str, exit_code: int = 1) -> int:
    _emit_json({"ok": False, "error": {"code": code, "message": message}})
    return exit_code


def _selected_harnesses(raw: str | None, config: dict[str, Any]) -> list[str]:
    if not raw or raw.strip().casefold() == "all":
        return list(HARNESS_CANONICAL)
    resolved = resolve_harness_name(raw, config)
    if resolved == "all":
        return list(HARNESS_CANONICAL)
    if resolved in HARNESS_CANONICAL:
        return [resolved]
    raise ValueError(f"unknown harness or alias: {raw}")


def _parse_include(raw: str | None, config: dict[str, Any]) -> set[str]:
    if not raw:
        cfg_inc = config.get("default_include")
        if isinstance(cfg_inc, list) and cfg_inc:
            return {str(x).strip().casefold() for x in cfg_inc if str(x).strip()}
        return set(ALL_SECTIONS)
    if raw.strip().casefold() == "all":
        return set(ALL_SECTIONS)
    parts = {p.strip().casefold() for p in raw.split(",") if p.strip()}
    unknown = parts - set(ALL_SECTIONS)
    if unknown:
        raise ValueError(f"unknown --include sections: {', '.join(sorted(unknown))}")
    return parts


def _parse_depth(raw: str | None, config: dict[str, Any]) -> int | None:
    val = raw if raw is not None else str(config.get("default_depth", "all"))
    if val.strip().casefold() == "all":
        return None
    n = int(val)
    if n < 0:
        raise ValueError("--depth must be 'all' or >= 0")
    return n


def _inspect_one(
    harness: str,
    roots: dict[str, Path],
    sid: str,
    depth: int | None,
    include: set[str],
    max_tool_chars: int,
    max_thinking_chars: int,
    max_items: int,
    expand_truncated: bool,
    redact: bool,
) -> dict[str, Any]:
    visited: set[str] = set()
    if harness == "ag":
        return ag_inspect(
            roots["ag"], sid, depth, include, max_tool_chars, max_thinking_chars, max_items, expand_truncated, redact, visited
        )
    if harness == "dsh":
        return dsh_inspect(
            roots["dsh"], sid, depth, include, max_tool_chars, max_thinking_chars, max_items, redact, visited
        )
    if harness == "codex":
        return codex_inspect(
            roots["codex"], sid, depth, include, max_tool_chars, max_thinking_chars, max_items, redact, visited
        )
    if harness == "claude":
        return claude_inspect(
            roots["claude"], sid, depth, include, max_tool_chars, max_thinking_chars, max_items, redact, visited
        )
    raise ValueError(f"unsupported harness: {harness}")


def _resolve_across(
    harnesses: list[str],
    roots: dict[str, Path],
    target: str,
    config: dict[str, Any],
) -> tuple[str, str] | None:
    query = target[len("latest:") :] if target.startswith("latest:") else target
    terms = expand_query_terms(query, config) if target != "latest" else []
    if target == "latest":
        candidates: list[dict[str, Any]] = []
        for h in harnesses:
            if h == "ag":
                candidates.extend(ag_list(roots["ag"], [], None, 1, False))
            elif h == "dsh":
                candidates.extend(dsh_list(roots["dsh"], [], None, 1, False))
            elif h == "codex":
                candidates.extend(codex_list(roots["codex"], [], None, 1, False))
            elif h == "claude":
                candidates.extend(claude_list(roots["claude"], [], None, 1, False))
        if not candidates:
            return None
        candidates.sort(key=lambda x: sort_key_ts(x.get("updated_at")), reverse=True)
        return str(candidates[0]["harness"]), str(candidates[0]["id"])

    # Pass 1: exact / prefix ID resolution before fuzzy title search
    if not target.startswith("latest:"):
        for h in harnesses:
            if h == "ag":
                db = roots["ag"] / "conversation_summaries.db"
                if db.is_file():
                    rid = ag_resolve_target(roots["ag"], target, [])
                    if rid and (rid == target or rid.startswith(target)):
                        return "ag", rid
            elif h == "dsh":
                rid = dsh_resolve_target(roots["dsh"], target, [])
                if rid and (rid == target or rid.startswith(target) or rid.startswith(f"session-{target}")):
                    return "dsh", rid
            elif h == "codex":
                rid = codex_resolve_target(roots["codex"], target, [])
                if rid and (rid == target or rid.startswith(target)):
                    return "codex", rid
            elif h == "claude":
                rid = claude_resolve_target(roots["claude"], target, [])
                if rid and (rid == target or rid.startswith(target)):
                    return "claude", rid

    # Pass 2: fuzzy query across selected harnesses, newest match wins
    candidates = []
    for h in harnesses:
        if h == "ag":
            candidates.extend(ag_list(roots["ag"], terms, None, 3, True))
        elif h == "dsh":
            candidates.extend(dsh_list(roots["dsh"], terms, None, 3, True))
        elif h == "codex":
            candidates.extend(codex_list(roots["codex"], terms, None, 3, True))
        elif h == "claude":
            candidates.extend(claude_list(roots["claude"], terms, None, 3, True))
    if not candidates:
        return None
    candidates.sort(key=lambda x: sort_key_ts(x.get("updated_at")), reverse=True)
    return str(candidates[0]["harness"]), str(candidates[0]["id"])


def _render_list_md(items: list[dict[str, Any]]) -> str:
    if not items:
        return "_No matching sessions found._"
    lines = ["| Harness | Updated | Subs | ID | Title | CWD |", "|---|---|---:|---|---|---|"]
    for it in items:
        title = str(it.get("title") or "").replace("|", "\\|").replace("\n", " ")[:90]
        cwd = str(it.get("cwd") or "").replace("|", "\\|")[:50]
        upd = str(it.get("updated_at") or "")[:19]
        lines.append(f"| `{it['harness']}` | `{upd}` | {it.get('subagent_count', 0)} | `{it['id']}` | {title} | `{cwd}` |")
    return "\n".join(lines)


def _render_session_md(bundle: dict[str, Any], heading_level: int = 1) -> str:
    h = "#" * min(heading_level, 6)
    meta = bundle.get("meta") or {}
    metrics = bundle.get("metrics") or {}
    lines: list[str] = []
    title = meta.get("title") or meta.get("agent_name") or meta.get("id")
    lines.append(f"{h} [{meta.get('harness', '?')}] {title}")
    lines.append("")
    lines.append(
        f"- **ID:** `{meta.get('id')}` | **Models:** `{meta.get('models') or meta.get('model')}` | "
        f"**Updated:** `{meta.get('updated_at')}` | **CWD:** `{meta.get('cwd') or ''}`"
    )
    if meta.get("parent_id"):
        lines.append(f"- **Parent:** `{meta.get('parent_id')}` | **Role/Name:** `{meta.get('agent_name')}`")
    if meta.get("external_or_missing_local_log"):
        lines.append("- _External or missing local transcript file._")
        return "\n".join(lines)
    if metrics:
        m_parts = [f"{k}={v}" for k, v in metrics.items() if v not in (None, 0, "") or k in ("turns", "errors_count", "subagent_count")]
        lines.append(f"- **Metrics:** {', '.join(m_parts)}")

    prompts = bundle.get("prompts") or []
    if prompts:
        lines.append(f"\n{h}# User Prompts ({len(prompts)})")
        for idx, p in enumerate(prompts, 1):
            lines.append(f"\n**Prompt {idx}** (`{p.get('ts') or ''}`):\n{p.get('text', '')}")

    thinking = bundle.get("thinking") or []
    if thinking:
        lines.append(f"\n{h}# Thinking / Reasoning ({len(thinking)})")
        for idx, t in enumerate(thinking, 1):
            lines.append(f"\n**Thought {idx}** (`{t.get('ts') or ''}`):\n{t.get('text', '')}")

    tools = bundle.get("tools") or []
    if tools:
        lines.append(f"\n{h}# Tool Calls & Outputs ({len(tools)})")
        for t in tools:
            kind = t.get("kind")
            if kind == "call":
                lines.append(f"- **CALL `{t.get('name')}`**: `{t.get('args', '')}`")
            elif kind == "command":
                lines.append(f"- **CMD (exit={t.get('exit_code')})**: `{t.get('command', '')}`\n  Output: `{t.get('output', '')}`")
            elif kind == "mcp":
                lines.append(f"- **MCP `{t.get('name')}` ({t.get('status')})**: args=`{t.get('args', '')}` out=`{t.get('output', '')}`")
            elif kind == "file_change":
                lines.append(f"- **FILES**: {t.get('paths')}")
            elif kind == "web_search":
                lines.append(f"- **SEARCH**: `{t.get('query', '')}`")
            elif kind == "subagent_call":
                lines.append(f"- **SUBAGENT `{t.get('name')}`** -> `{t.get('targets')}`: {t.get('prompt', '')}")
            else:
                ptr = f" (full: `{t['full_output_path']}`)" if t.get("full_output_path") else ""
                lines.append(f"- **RESULT**{ptr}: `{t.get('output', '')}`")

    errors = bundle.get("errors") or []
    if errors:
        lines.append(f"\n{h}# Errors ({len(errors)})")
        for e in errors:
            lines.append(f"- `{e.get('ts') or ''}`: {e.get('error', '')}")

    replies = bundle.get("replies") or []
    if replies:
        lines.append(f"\n{h}# Assistant Replies ({len(replies)})")
        for idx, r in enumerate(replies, 1):
            lines.append(f"\n**Reply {idx}** (`{r.get('ts') or ''}`):\n{r.get('text', '')}")

    subs = bundle.get("subagents") or []
    if subs:
        lines.append(f"\n{h}# Subagents ({len(subs)})")
        for sub in subs:
            lines.append("\n" + _render_session_md(sub, heading_level + 2))
    return "\n".join(lines)


def _count_tree_metrics(bundle: dict[str, Any]) -> dict[str, int]:
    total_nodes = 1
    total_errors = len(bundle.get("errors") or [])
    total_prompts = len(bundle.get("prompts") or [])
    total_tools = len(bundle.get("tools") or [])
    for sub in bundle.get("subagents") or []:
        cm = _count_tree_metrics(sub)
        total_nodes += cm["sessions_in_tree"]
        total_errors += cm["total_errors"]
        total_prompts += cm["total_prompts"]
        total_tools += cm["total_tools"]
    return {
        "sessions_in_tree": total_nodes,
        "total_errors": total_errors,
        "total_prompts": total_prompts,
        "total_tools": total_tools,
    }


def cmd_doctor(args: argparse.Namespace, config: dict[str, Any], config_path: Path | None) -> int:
    roots = default_roots(config)
    payload = {
        "ok": True,
        "overlay_config": str(config_path) if config_path else None,
        "harness_aliases": sorted((config.get("harness_aliases") or {}).keys()) if isinstance(config.get("harness_aliases"), dict) else [],
        "harnesses": {
            "ag": ag_doctor(roots["ag"]),
            "dsh": dsh_doctor(roots["dsh"]),
            "codex": codex_doctor(roots["codex"]),
            "claude": claude_doctor(roots["claude"]),
        },
    }
    _emit_json(payload, pretty=args.pretty)
    return 0


def cmd_list(args: argparse.Namespace, config: dict[str, Any]) -> int:
    try:
        harnesses = _selected_harnesses(args.harness, config)
    except ValueError as exc:
        return _err("INVALID_HARNESS", str(exc))
    roots = default_roots(config)
    terms = expand_query_terms(args.query, config)
    per_limit = args.limit
    all_items: list[dict[str, Any]] = []
    for h in harnesses:
        if h == "ag":
            all_items.extend(ag_list(roots["ag"], terms, args.project, per_limit, args.include_subagents))
        elif h == "dsh":
            all_items.extend(dsh_list(roots["dsh"], terms, args.project, per_limit, args.include_subagents))
        elif h == "codex":
            all_items.extend(codex_list(roots["codex"], terms, args.project, per_limit, args.include_subagents))
        elif h == "claude":
            all_items.extend(claude_list(roots["claude"], terms, args.project, per_limit, args.include_subagents))
    all_items.sort(key=lambda x: sort_key_ts(x.get("updated_at")), reverse=True)
    trimmed = all_items[: args.limit]
    if args.format == "md":
        print(_render_list_md(trimmed))
    else:
        _emit_json({"ok": True, "count": len(trimmed), "sessions": trimmed}, pretty=args.pretty)
    return 0


def cmd_inspect(args: argparse.Namespace, config: dict[str, Any]) -> int:
    try:
        harnesses = _selected_harnesses(args.harness, config)
        include = _parse_include(args.include, config)
        depth = _parse_depth(args.depth, config)
    except ValueError as exc:
        return _err("INVALID_ARGUMENT", str(exc))
    roots = default_roots(config)
    resolved = _resolve_across(harnesses, roots, args.target, config)
    if not resolved:
        return _err("NOT_FOUND", f"No session matched target={args.target!r} in harnesses={harnesses}")
    harness, sid = resolved
    bundle = _inspect_one(
        harness,
        roots,
        sid,
        depth,
        include,
        args.max_tool_chars,
        args.max_thinking_chars,
        args.max_items,
        args.expand_truncated,
        not args.no_redact,
    )
    bundle["tree_summary"] = _count_tree_metrics(bundle)
    if args.format == "md":
        print(_render_session_md(bundle))
    else:
        _emit_json({"ok": True, "session": bundle}, pretty=args.pretty)
    return 0


def cmd_trace(args: argparse.Namespace, config: dict[str, Any]) -> int:
    try:
        harnesses = _selected_harnesses(args.harness, config)
    except ValueError as exc:
        return _err("INVALID_HARNESS", str(exc))
    roots = default_roots(config)
    target = args.subagent or args.target
    resolved = _resolve_across(harnesses, roots, target, config)
    if not resolved:
        return _err("NOT_FOUND", f"No session matched target={target!r}")
    harness, sid = resolved
    include: set[str] = {"metrics"}
    if args.errors_only:
        include.add("tools")
    elif args.tools_only:
        include.add("tools")
    elif args.thinking_only:
        include.add("thinking")
    elif args.prompts_only:
        include.update({"prompts", "replies"})
    else:
        include.update({"prompts", "replies", "thinking", "tools"})

    bundle = _inspect_one(
        harness,
        roots,
        sid,
        0,
        include,
        args.max_tool_chars,
        args.max_thinking_chars,
        args.limit,
        args.expand_truncated,
        not args.no_redact,
    )
    if args.errors_only:
        bundle.pop("tools", None)
    if args.format == "md":
        print(_render_session_md(bundle))
    else:
        _emit_json({"ok": True, "session": bundle}, pretty=args.pretty)
    return 0


def _safe_filename(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("_")[:80] or "session"


def _write_dump_recursive(bundle: dict[str, Any], out_dir: Path, depth: int, index_rows: list[dict[str, Any]]) -> None:
    meta = bundle.get("meta") or {}
    sid = str(meta.get("id") or "unknown")
    label = _safe_filename(meta.get("agent_name") or sid)
    if depth == 0:
        target_md = out_dir / "root.md"
    else:
        sub_dir = out_dir / "subagents"
        sub_dir.mkdir(parents=True, exist_ok=True)
        target_md = sub_dir / f"d{depth}-{label}-{_safe_filename(sid[:16])}.md"

    shallow = dict(bundle)
    subs = shallow.pop("subagents", [])
    target_md.write_text(_render_session_md(shallow, heading_level=1), encoding="utf-8")
    index_rows.append(
        {
            "depth": depth,
            "id": sid,
            "agent_name": meta.get("agent_name"),
            "title": meta.get("title"),
            "file": str(target_md),
            "metrics": bundle.get("metrics"),
            "errors_count": len(bundle.get("errors") or []),
        }
    )
    for sub in subs:
        _write_dump_recursive(sub, out_dir, depth + 1, index_rows)


def cmd_dump(args: argparse.Namespace, config: dict[str, Any]) -> int:
    try:
        harnesses = _selected_harnesses(args.harness, config)
        depth = _parse_depth(args.depth, config)
    except ValueError as exc:
        return _err("INVALID_ARGUMENT", str(exc))
    roots = default_roots(config)
    resolved = _resolve_across(harnesses, roots, args.target, config)
    if not resolved:
        return _err("NOT_FOUND", f"No session matched target={args.target!r}")
    harness, sid = resolved
    bundle = _inspect_one(
        harness,
        roots,
        sid,
        depth,
        set(ALL_SECTIONS),
        args.max_tool_chars,
        args.max_thinking_chars,
        args.max_items,
        args.expand_truncated,
        not args.no_redact,
    )
    out_dir = Path(args.out).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    index_rows: list[dict[str, Any]] = []
    _write_dump_recursive(bundle, out_dir, 0, index_rows)

    (out_dir / "metrics.json").write_text(
        json.dumps({"tree_summary": _count_tree_metrics(bundle), "nodes": index_rows}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    summary_lines = [
        f"# Forensic Dump: [{harness}] `{sid}`",
        "",
        "| Depth | ID | Role/Title | Errors | File |",
        "|---:|---|---|---:|---|",
    ]
    for row in index_rows:
        lbl = str(row.get("agent_name") or row.get("title") or "").replace("|", "\\|")[:60]
        summary_lines.append(f"| {row['depth']} | `{row['id']}` | {lbl} | {row['errors_count']} | `{row['file']}` |")
    (out_dir / "summary.md").write_text("\n".join(summary_lines) + "\n", encoding="utf-8")

    _emit_json(
        {
            "ok": True,
            "harness": harness,
            "id": sid,
            "out_dir": str(out_dir),
            "summary_md": str(out_dir / "summary.md"),
            "metrics_json": str(out_dir / "metrics.json"),
            "files_written": len(index_rows) + 2,
        },
        pretty=args.pretty,
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    sub_common = argparse.ArgumentParser(add_help=False)
    sub_common.add_argument("--config", dest="sub_config", type=Path, default=None, help="Optional overlay config JSON path (default: ~/.config/session-forensics/config.json)")
    sub_common.add_argument("--pretty", dest="sub_pretty", action="store_true", default=False, help="Pretty-print JSON output")

    p = argparse.ArgumentParser(
        prog="agent-sessions",
        description="Read-only cross-harness session forensics for Antigravity, DSH, Codex, and Claude Code.",
    )
    p.add_argument("--config", dest="top_config", type=Path, default=None, help="Optional overlay config JSON path (default: ~/.config/session-forensics/config.json)")
    p.add_argument("--pretty", dest="top_pretty", action="store_true", default=False, help="Pretty-print JSON output")
    sub = p.add_subparsers(dest="command", required=True)

    sub.add_parser("doctor", parents=[sub_common], help="Check detected local harnesses, DB availability, and overlay config")

    p_list = sub.add_parser("list", parents=[sub_common], help="Search and list sessions across local harnesses")
    p_list.add_argument("--harness", default="all", help="all, ag, dsh, codex, claude, or user alias")
    p_list.add_argument("--query", help="Fuzzy query matched against titles, previews, cwd, and FTS")
    p_list.add_argument("--project", help="Filter by workspace/project path substring")
    p_list.add_argument("--limit", type=int, default=15, help="Maximum sessions to return (default: 15)")
    p_list.add_argument("--include-subagents", action="store_true", help="Include child subagent sessions in list")
    p_list.add_argument("--format", choices=("json", "md"), default="json", help="Output format")

    p_insp = sub.add_parser("inspect", parents=[sub_common], help="Extract complete forensic bundle (prompts, replies, thinking, tools, metrics, subagents)")
    p_insp.add_argument("target", help="Session/thread ID, ID prefix, 'latest', or fuzzy title/query")
    p_insp.add_argument("--harness", default="all", help="Harness filter or alias (default: all)")
    p_insp.add_argument("--depth", default=None, help="Subagent recursion depth: 'all' or non-negative integer")
    p_insp.add_argument("--include", default=None, help="Comma-separated: prompts,replies,thinking,tools,metrics,subagents (or 'all')")
    p_insp.add_argument("--max-tool-chars", type=int, default=1200, help="Max chars per tool args/output (default: 1200)")
    p_insp.add_argument("--max-thinking-chars", type=int, default=4000, help="Max chars per thinking block (default: 4000)")
    p_insp.add_argument("--max-items", type=int, default=200, help="Max items per section per session (default: 200)")
    p_insp.add_argument("--expand-truncated", action="store_true", help="Read full Antigravity transcript_full/steps output files")
    p_insp.add_argument("--no-redact", action="store_true", help="Disable secret redaction (use with caution)")
    p_insp.add_argument("--format", choices=("json", "md"), default="json", help="Output format")

    p_tr = sub.add_parser("trace", parents=[sub_common], help="Focused drill-down on errors, tool calls, thinking, or one subagent")
    p_tr.add_argument("target", help="Session/thread ID, 'latest', or query")
    p_tr.add_argument("--harness", default="all", help="Harness filter or alias")
    p_tr.add_argument("--subagent", help="Inspect a specific child subagent ID instead of root")
    p_tr.add_argument("--errors-only", action="store_true", help="Return only errors and metrics")
    p_tr.add_argument("--tools-only", action="store_true", help="Return only tool calls/outputs and metrics")
    p_tr.add_argument("--thinking-only", action="store_true", help="Return only thinking/reasoning blocks")
    p_tr.add_argument("--prompts-only", action="store_true", help="Return only user prompts and assistant replies")
    p_tr.add_argument("--limit", type=int, default=100, help="Max items (default: 100)")
    p_tr.add_argument("--max-tool-chars", type=int, default=2000, help="Max chars per tool output")
    p_tr.add_argument("--max-thinking-chars", type=int, default=6000, help="Max chars per thinking block")
    p_tr.add_argument("--expand-truncated", action="store_true", help="Expand truncated AG step outputs")
    p_tr.add_argument("--no-redact", action="store_true", help="Disable secret redaction")
    p_tr.add_argument("--format", choices=("json", "md"), default="json", help="Output format")

    p_dump = sub.add_parser("dump", parents=[sub_common], help="Write a structured multi-file forensic dump for large session trees")
    p_dump.add_argument("target", help="Session/thread ID, 'latest', or query")
    p_dump.add_argument("--out", required=True, help="Output directory (use scratch/temp, outside repositories)")
    p_dump.add_argument("--harness", default="all", help="Harness filter or alias")
    p_dump.add_argument("--depth", default="all", help="Subagent recursion depth")
    p_dump.add_argument("--max-tool-chars", type=int, default=2000, help="Max chars per tool output")
    p_dump.add_argument("--max-thinking-chars", type=int, default=8000, help="Max chars per thinking block")
    p_dump.add_argument("--max-items", type=int, default=400, help="Max items per section")
    p_dump.add_argument("--expand-truncated", action="store_true", help="Expand truncated AG step outputs")
    p_dump.add_argument("--no-redact", action="store_true", help="Disable secret redaction")
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    args.config = args.sub_config or args.top_config
    args.pretty = bool(args.sub_pretty or args.top_pretty)
    config, config_path = load_overlay_config(args.config)
    if args.command == "doctor":
        return cmd_doctor(args, config, config_path)
    if args.command == "list":
        return cmd_list(args, config)
    if args.command == "inspect":
        return cmd_inspect(args, config)
    if args.command == "trace":
        return cmd_trace(args, config)
    if args.command == "dump":
        return cmd_dump(args, config)
    return _err("UNKNOWN_COMMAND", f"unknown command: {args.command}")


if __name__ == "__main__":
    sys.exit(main())
