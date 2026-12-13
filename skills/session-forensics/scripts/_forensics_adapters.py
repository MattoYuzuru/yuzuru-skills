"""Read-only adapters for Antigravity, DSH, Codex, and Claude Code local sessions.

Standard library only (plus optional external `zstd` CLI for compressed logs).
All SQLite databases are opened strictly in read-only URI mode (`mode=ro`).
"""

from __future__ import annotations

import datetime as dt
import glob
import json
import os
import re
import shutil
import sqlite3
import subprocess
from pathlib import Path
from typing import Any

HARNESS_CANONICAL = ("ag", "dsh", "codex", "claude")

BUILTIN_HARNESS_ALIASES: dict[str, str] = {
    "ag": "ag",
    "antigravity": "ag",
    "agy": "ag",
    "dsh": "dsh",
    "deepseek": "dsh",
    "deepseek-harness": "dsh",
    "codex": "codex",
    "openai": "codex",
    "claude": "claude",
    "claude-code": "claude",
    "claudecode": "claude",
    "cc": "claude",
}

SECRET_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----"), "[REDACTED_PRIVATE_KEY]"),
    (re.compile(r"\b(gh[pousr]_[A-Za-z0-9_]{20,})\b"), "[REDACTED_GITHUB_TOKEN]"),
    (re.compile(r"\b(glpat-[A-Za-z0-9_\-]{16,})\b"), "[REDACTED_GITLAB_TOKEN]"),
    (re.compile(r"\b(AIza[0-9A-Za-z_\-]{28,})\b"), "[REDACTED_GOOGLE_API_KEY]"),
    (re.compile(r"\b(sk-(?:proj-|ant-|live-|test-)?[A-Za-z0-9_\-]{20,})\b"), "[REDACTED_API_KEY]"),
    (re.compile(r"(?i)(authorization\s*:\s*bearer\s+)(?!\[REDACTED)[^\s\"'`]+"), r"\1[REDACTED_TOKEN]"),
    (re.compile(r"(?i)(\b(?:api[_-]?key|access[_-]?token|refresh[_-]?token|client[_-]?secret|password|passwd|secret[_-]?key|pat|token)\s*[:=]\s*[\"']?)(?!\[REDACTED)([^\s\"'`,;]{8,})"), r"\1[REDACTED]"),
]

SYSTEM_NOISE_PREFIXES = (
    "<system-reminder>",
    "<system_message>",
    "<local-command-caveat>",
    "<command-name>",
    "<command-message>",
    "<task-notification>",
    "The working directory changed from ",
    "Background subagent ",
    "Team message from ",
    "Time sampled",
)


def redact_text(text: str, enabled: bool = True) -> str:
    if not enabled or not text:
        return text
    out = text
    for pattern, repl in SECRET_PATTERNS:
        out = pattern.sub(repl, out)
    return out


def truncate_text(text: str, limit: int) -> tuple[str, bool]:
    if limit <= 0 or len(text) <= limit:
        return text, False
    return text[:limit] + f"\n... [truncated {len(text) - limit} chars]", True


def iso_from_epoch(value: Any) -> str | None:
    if value is None or value == "":
        return None
    if isinstance(value, str):
        return value
    try:
        num = float(value)
    except (TypeError, ValueError):
        return str(value)
    if num > 1e12:
        num /= 1000.0
    if num <= 0:
        return None
    return dt.datetime.fromtimestamp(num, tz=dt.timezone.utc).isoformat()


def sort_key_ts(ts: str | None) -> str:
    if not ts:
        return ""
    return ts.replace(" ", "T")


def is_system_noise(text: str) -> bool:
    stripped = text.strip()
    if not stripped:
        return True
    lower = stripped.lower()
    for prefix in SYSTEM_NOISE_PREFIXES:
        if lower.startswith(prefix.lower()):
            return True
    return False


def strip_user_request_wrapper(text: str) -> str:
    s = text.strip()
    m = re.search(r"<USER_REQUEST>\s*([\s\S]*?)\s*</USER_REQUEST>", s)
    if m:
        return m.group(1).strip()
    return s


def load_overlay_config(config_path: Path | None = None) -> tuple[dict[str, Any], Path | None]:
    env_path = os.environ.get("SESSION_FORENSICS_CONFIG")
    candidates: list[Path] = []
    if config_path is not None:
        candidates.append(config_path)
    elif env_path:
        candidates.append(Path(env_path).expanduser())
    else:
        xdg = os.environ.get("XDG_CONFIG_HOME")
        if xdg:
            candidates.append(Path(xdg).expanduser() / "session-forensics" / "config.json")
        candidates.append(Path.home() / ".config" / "session-forensics" / "config.json")

    for path in candidates:
        if path.is_file():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    return data, path
            except Exception:
                return {}, path
    return {}, None


def default_roots(config: dict[str, Any]) -> dict[str, Path]:
    cfg_roots = config.get("roots") if isinstance(config.get("roots"), dict) else {}
    home = Path.home()
    mapping = {
        "ag": os.environ.get("AGENT_SESSIONS_AG_DIR") or cfg_roots.get("ag") or str(home / ".gemini" / "antigravity"),
        "dsh": os.environ.get("AGENT_SESSIONS_DSH_DIR") or cfg_roots.get("dsh") or str(home / ".dsh"),
        "codex": os.environ.get("AGENT_SESSIONS_CODEX_DIR") or cfg_roots.get("codex") or str(home / ".codex"),
        "claude": os.environ.get("AGENT_SESSIONS_CLAUDE_DIR") or cfg_roots.get("claude") or str(home / ".claude"),
    }
    return {k: Path(v).expanduser() for k, v in mapping.items()}


def resolve_harness_name(raw: str | None, config: dict[str, Any]) -> str | None:
    if not raw:
        return None
    norm = re.sub(r"\s+", " ", raw.strip().casefold())
    if norm == "all":
        return "all"
    if norm in BUILTIN_HARNESS_ALIASES:
        return BUILTIN_HARNESS_ALIASES[norm]
    user_aliases = config.get("harness_aliases")
    if isinstance(user_aliases, dict):
        for alias, target in user_aliases.items():
            if alias.strip().casefold() == norm and target in HARNESS_CANONICAL:
                return str(target)
    return None


def expand_query_terms(query: str | None, config: dict[str, Any]) -> list[str]:
    if not query or not query.strip():
        return []
    q = query.strip()
    terms = [q.casefold()]
    proj_aliases = config.get("project_aliases")
    if isinstance(proj_aliases, dict):
        q_cf = q.casefold()
        for alias, expanded in proj_aliases.items():
            if alias.strip().casefold() == q_cf:
                if isinstance(expanded, list):
                    terms.extend(str(x).casefold() for x in expanded if x)
                elif isinstance(expanded, str) and expanded:
                    terms.append(expanded.casefold())
    return list(dict.fromkeys(terms))


def matches_any_term(haystack: str, terms: list[str]) -> bool:
    if not terms:
        return True
    low = haystack.casefold()
    return any(term in low for term in terms)


def open_sqlite_ro(db_path: Path) -> sqlite3.Connection:
    # Use immutable=0 (default) with mode=ro so WAL journals remain readable without writes.
    uri = f"file:{db_path.as_posix()}?mode=ro"
    con = sqlite3.connect(uri, uri=True, timeout=5.0)
    con.row_factory = sqlite3.Row
    return con


def read_zstd_lines(path: Path) -> list[str]:
    if path.suffix == ".jsonl":
        return path.read_text(encoding="utf-8", errors="replace").splitlines()
    zstd_bin = shutil.which("zstd")
    if zstd_bin:
        proc = subprocess.run(
            [zstd_bin, "-dc", str(path)],
            capture_output=True,
            text=True,
            errors="replace",
            check=False,
        )
        if proc.returncode == 0:
            return proc.stdout.splitlines()
        raise RuntimeError(f"zstd decompression failed for {path.name}: {proc.stderr.strip()}")
    # Fallback to Python 3.14+ compression.zstd or zstandard if installed
    try:
        from compression import zstd as py_zstd  # type: ignore

        return py_zstd.decompress(path.read_bytes()).decode("utf-8", errors="replace").splitlines()
    except Exception as exc:
        raise RuntimeError(f"cannot decompress {path.name}: install zstd CLI ({exc})") from exc


def extract_text_blocks(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                if item.get("type") in ("text", "input_text", "output_text") and item.get("text"):
                    parts.append(str(item["text"]))
                elif "text" in item and not item.get("type"):
                    parts.append(str(item["text"]))
        return "\n".join(parts)
    if isinstance(content, dict) and "text" in content:
        return str(content["text"])
    return ""


# ---------------------------------------------------------------------------
# 1. Antigravity Adapter
# ---------------------------------------------------------------------------


def ag_doctor(root: Path) -> dict[str, Any]:
    db = root / "conversation_summaries.db"
    brain = root / "brain"
    info: dict[str, Any] = {
        "harness": "ag",
        "root": str(root),
        "available": db.is_file() or brain.is_dir(),
        "db_exists": db.is_file(),
        "brain_dirs": sum(1 for p in brain.iterdir() if p.is_dir()) if brain.is_dir() else 0,
    }
    if db.is_file():
        try:
            con = open_sqlite_ro(db)
            info["total_sessions"] = con.execute("SELECT COUNT(*) FROM conversation_summaries").fetchone()[0]
            info["subagents"] = con.execute(
                "SELECT COUNT(*) FROM conversation_summaries WHERE parent_conversation_id IS NOT NULL AND parent_conversation_id != ''"
            ).fetchone()[0]
            con.close()
        except Exception as exc:
            info["error"] = str(exc)
    return info


def ag_list(
    root: Path,
    terms: list[str],
    project: str | None,
    limit: int,
    include_subagents: bool,
) -> list[dict[str, Any]]:
    db = root / "conversation_summaries.db"
    if not db.is_file():
        return []
    con = open_sqlite_ro(db)
    try:
        fts_ids: set[str] = set()
        if terms:
            try:
                for term in terms:
                    safe = term.replace('"', " ").strip()
                    if not safe:
                        continue
                    rows = con.execute(
                        "SELECT conversation_id FROM conversations_fts WHERE conversations_fts MATCH ? LIMIT 200",
                        (f'"{safe}"',),
                    ).fetchall()
                    fts_ids.update(r["conversation_id"] for r in rows)
            except sqlite3.OperationalError:
                pass

        sub_counts = {
            r["parent_conversation_id"]: r["cnt"]
            for r in con.execute(
                "SELECT parent_conversation_id, COUNT(*) AS cnt FROM conversation_summaries "
                "WHERE parent_conversation_id IS NOT NULL AND parent_conversation_id != '' GROUP BY parent_conversation_id"
            ).fetchall()
        }

        sql = (
            "SELECT conversation_id, title, preview, step_count, last_modified_time, "
            "workspace_uris, status, agent_name, parent_conversation_id, nesting_depth "
            "FROM conversation_summaries ORDER BY last_modified_time DESC"
        )
        items: list[dict[str, Any]] = []
        for row in con.execute(sql):
            parent_id = row["parent_conversation_id"] or ""
            if not include_subagents and parent_id:
                continue
            cid = row["conversation_id"]
            title = row["title"] or ""
            preview = row["preview"] or ""
            ws = row["workspace_uris"] or ""
            if project and project.casefold() not in ws.casefold() and project.casefold() not in title.casefold():
                continue
            if terms and cid not in fts_ids:
                hay = f"{cid} {title} {preview} {ws} {row['agent_name'] or ''}"
                if not matches_any_term(hay, terms):
                    continue
            has_transcript = (root / "brain" / cid / ".system_generated" / "logs" / "transcript.jsonl").is_file()
            items.append(
                {
                    "harness": "ag",
                    "id": cid,
                    "title": title or preview[:80] or "(untitled)",
                    "cwd": ws,
                    "updated_at": row["last_modified_time"],
                    "status": row["status"],
                    "steps": row["step_count"],
                    "parent_id": parent_id or None,
                    "depth": row["nesting_depth"] or 0,
                    "agent_name": row["agent_name"] or None,
                    "subagent_count": sub_counts.get(cid, 0),
                    "has_transcript": has_transcript,
                }
            )
            if len(items) >= limit:
                break
        return items
    finally:
        con.close()


def ag_resolve_target(root: Path, target: str, terms: list[str]) -> str | None:
    db = root / "conversation_summaries.db"
    if not db.is_file():
        return None
    con = open_sqlite_ro(db)
    try:
        if target == "latest":
            row = con.execute(
                "SELECT conversation_id FROM conversation_summaries "
                "WHERE (parent_conversation_id IS NULL OR parent_conversation_id = '') "
                "ORDER BY last_modified_time DESC LIMIT 1"
            ).fetchone()
            return row["conversation_id"] if row else None
        row = con.execute(
            "SELECT conversation_id FROM conversation_summaries WHERE conversation_id = ? LIMIT 1",
            (target,),
        ).fetchone()
        if row:
            return row["conversation_id"]
        row = con.execute(
            "SELECT conversation_id FROM conversation_summaries WHERE conversation_id LIKE ? "
            "ORDER BY last_modified_time DESC LIMIT 1",
            (f"{target}%",),
        ).fetchone()
        if row:
            return row["conversation_id"]
    finally:
        con.close()
    # Fallback to fuzzy search
    hits = ag_list(root, terms or [target.casefold()], None, limit=1, include_subagents=True)
    return hits[0]["id"] if hits else None


def ag_inspect(
    root: Path,
    cid: str,
    depth_remaining: int | None,
    include: set[str],
    max_tool_chars: int,
    max_thinking_chars: int,
    max_items: int,
    expand_truncated: bool,
    redact: bool,
    visited: set[str],
) -> dict[str, Any]:
    visited.add(cid)
    db = root / "conversation_summaries.db"
    meta: dict[str, Any] = {"harness": "ag", "id": cid}
    child_rows: list[dict[str, Any]] = []
    if db.is_file():
        con = open_sqlite_ro(db)
        try:
            row = con.execute(
                "SELECT conversation_id, title, preview, step_count, last_modified_time, "
                "workspace_uris, status, agent_name, parent_conversation_id, nesting_depth "
                "FROM conversation_summaries WHERE conversation_id = ?",
                (cid,),
            ).fetchone()
            if row:
                meta.update(
                    {
                        "title": row["title"] or "",
                        "cwd": row["workspace_uris"] or "",
                        "updated_at": row["last_modified_time"],
                        "status": row["status"],
                        "step_count": row["step_count"],
                        "agent_name": row["agent_name"] or None,
                        "parent_id": row["parent_conversation_id"] or None,
                        "depth": row["nesting_depth"] or 0,
                    }
                )
            child_rows = [
                dict(r)
                for r in con.execute(
                    "SELECT conversation_id, title, agent_name, nesting_depth, step_count, status, last_modified_time "
                    "FROM conversation_summaries WHERE parent_conversation_id = ? ORDER BY last_modified_time ASC",
                    (cid,),
                ).fetchall()
            ]
        finally:
            con.close()

    brain_dir = root / "brain" / cid
    full_path = brain_dir / ".system_generated" / "logs" / "transcript_full.jsonl"
    compact_path = brain_dir / ".system_generated" / "logs" / "transcript.jsonl"
    log_path = full_path if (expand_truncated and full_path.is_file()) else (compact_path if compact_path.is_file() else full_path)

    prompts: list[dict[str, Any]] = []
    replies: list[dict[str, Any]] = []
    thinking: list[dict[str, Any]] = []
    tools: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    models: list[str] = []
    created_at: str | None = None
    in_tok = cache_tok = out_tok = 0
    turns = 0
    thinking_plain = 0
    spawned_from_calls: list[dict[str, Any]] = []

    if log_path.is_file():
        for raw_line in log_path.read_text(encoding="utf-8", errors="replace").splitlines():
            if not raw_line.strip():
                continue
            try:
                rec = json.loads(raw_line)
            except json.JSONDecodeError:
                continue
            step = rec.get("step_index")
            ts = rec.get("created_at")
            if ts and not created_at:
                created_at = ts
            rtype = rec.get("type")

            if rtype == "USER_INPUT":
                turns += 1
                raw_text = strip_user_request_wrapper(str(rec.get("content") or ""))
                if raw_text and "prompts" in include and len(prompts) < max_items:
                    prompts.append({"step": step, "ts": ts, "text": redact_text(raw_text, redact)})

            elif rtype == "PLANNER_RESPONSE":
                model = rec.get("model")
                if model and model not in models:
                    models.append(str(model))
                in_tok += int(rec.get("input_tokens") or 0)
                cache_tok += int(rec.get("cache_read_tokens") or 0)
                out_tok += int(rec.get("output_tokens") or 0)

                th = rec.get("thinking")
                if isinstance(th, str) and th.strip():
                    thinking_plain += 1
                    if "thinking" in include and len(thinking) < max_items:
                        t_txt, trunc = truncate_text(redact_text(th.strip(), redact), max_thinking_chars)
                        thinking.append({"step": step, "ts": ts, "text": t_txt, "truncated": trunc})

                content = rec.get("content")
                if isinstance(content, str) and content.strip():
                    if "replies" in include and len(replies) < max_items:
                        replies.append({"step": step, "ts": ts, "text": redact_text(content.strip(), redact)})

                for tc in rec.get("tool_calls") or []:
                    if not isinstance(tc, dict):
                        continue
                    name = str(tc.get("name") or "")
                    args = tc.get("args") or tc.get("arguments") or {}
                    if name == "invoke_subagent" and isinstance(args, dict):
                        spawned_from_calls.append(
                            {"step": step, "role": args.get("Role"), "type": args.get("TypeName"), "model": args.get("Model")}
                        )
                    if "tools" in include and len(tools) < max_items:
                        args_str = redact_text(json.dumps(args, ensure_ascii=False), redact)
                        args_str, trunc = truncate_text(args_str, max_tool_chars)
                        tools.append({"step": step, "ts": ts, "kind": "call", "name": name, "args": args_str, "truncated": trunc})

            elif rtype in ("GENERIC", "ERROR_MESSAGE"):
                err = rec.get("error")
                status = rec.get("status")
                content = str(rec.get("content") or "")
                trunc_fields = rec.get("truncated_fields") or []
                step_out_file = brain_dir / ".system_generated" / "steps" / str(step) / "output.txt"
                if expand_truncated and trunc_fields and step_out_file.is_file():
                    content = step_out_file.read_text(encoding="utf-8", errors="replace")
                is_err = bool(err) or rtype == "ERROR_MESSAGE" or (isinstance(status, str) and "ERROR" in status.upper())
                if is_err and len(errors) < max_items:
                    e_txt, _ = truncate_text(redact_text(str(err or content), redact), max_tool_chars)
                    errors.append({"step": step, "ts": ts, "status": status, "error": e_txt})
                if "tools" in include and content.strip() and len(tools) < max_items:
                    c_txt, trunc = truncate_text(redact_text(content.strip(), redact), max_tool_chars)
                    entry: dict[str, Any] = {"step": step, "ts": ts, "kind": "result", "status": status, "output": c_txt, "truncated": trunc}
                    if trunc_fields and step_out_file.is_file():
                        entry["full_output_path"] = str(step_out_file)
                    tools.append(entry)

    meta["created_at"] = created_at
    meta["models"] = models
    meta["transcript_path"] = str(log_path) if log_path.is_file() else None

    result: dict[str, Any] = {"meta": meta}
    if "metrics" in include:
        result["metrics"] = {
            "turns": turns,
            "input_tokens": in_tok,
            "cache_read_tokens": cache_tok,
            "output_tokens": out_tok,
            "total_tokens": in_tok + out_tok,
            "errors_count": len(errors),
            "reasoning_plaintext_blocks": thinking_plain,
            "reasoning_encrypted_blocks": 0,
            "subagent_count": len(child_rows),
        }
    if "prompts" in include:
        result["prompts"] = prompts
    if "replies" in include:
        result["replies"] = replies
    if "thinking" in include:
        result["thinking"] = thinking
    if "tools" in include:
        result["tools"] = tools
    result["errors"] = errors

    if "subagents" in include:
        subs: list[dict[str, Any]] = []
        for ch in child_rows:
            child_id = ch["conversation_id"]
            if child_id in visited:
                continue
            if depth_remaining is None or depth_remaining > 0:
                next_depth = None if depth_remaining is None else depth_remaining - 1
                subs.append(
                    ag_inspect(
                        root,
                        child_id,
                        next_depth,
                        include,
                        max_tool_chars,
                        max_thinking_chars,
                        max_items,
                        expand_truncated,
                        redact,
                        visited,
                    )
                )
            else:
                subs.append({"meta": {"harness": "ag", "id": child_id, "agent_name": ch["agent_name"], "status": ch["status"], "truncated_by_depth": True}})
        result["subagents"] = subs
        if spawned_from_calls and not subs:
            result["subagent_spawns_detected"] = spawned_from_calls
    return result


# ---------------------------------------------------------------------------
# 2. DSH (DeepSeek Harness) Adapter
# ---------------------------------------------------------------------------


def _dsh_projcache_dir(root: Path) -> Path:
    return root / "storages" / "session_projcache" / "sessions"


def _dsh_find_session_file(root: Path, sid: str) -> Path | None:
    sessions_root = root / "sessions"
    if not sessions_root.is_dir():
        return None
    candidates = [sid]
    if sid.startswith("session-"):
        candidates.append(sid[len("session-") :])
    else:
        candidates.append(f"session-{sid}")
    for cand in candidates:
        for pat in (f"*/{cand}/session.v4.jsonl.zstd", f"*/{cand}/session.v3.jsonl.zstd", f"*/{cand}/session.v*.jsonl"):
            matches = glob.glob(str(sessions_root / pat))
            if matches:
                return Path(matches[0])
    return None


def dsh_doctor(root: Path) -> dict[str, Any]:
    sdir = root / "sessions"
    pdir = _dsh_projcache_dir(root)
    zstd_files = list(sdir.glob("*/*/session.v*.jsonl*")) if sdir.is_dir() else []
    cache_files = list(pdir.glob("*.json")) if pdir.is_dir() else []
    return {
        "harness": "dsh",
        "root": str(root),
        "available": sdir.is_dir() or pdir.is_dir(),
        "session_files": len(zstd_files),
        "projcache_files": len(cache_files),
        "zstd_cli": shutil.which("zstd") is not None,
    }


def _dsh_parse_projcache(path: Path) -> dict[str, Any] | None:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None
    rec = raw.get("record") or {}
    ident = rec.get("identity") or {}
    rows = rec.get("rows") or {}
    sid = path.stem
    title = (rows.get("title") or {}).get("val") or ""
    stats = (rows.get("sessionStats") or {}).get("val") or {}
    tok = ((rows.get("tokenUsage") or {}).get("val") or {}).get("totals") or {}
    cost = (rows.get("yuzuruSessionCost") or {}).get("val")
    sub_cat = (rows.get("subagentCatalog") or {}).get("val") or {}
    sub_vals = ((sub_cat.get("head") or {}).get("values") or []) if isinstance(sub_cat, dict) else []
    sub_self = (rows.get("subagent") or {}).get("val") or {}
    model_sel = (rows.get("modelSelection") or {}).get("val") or {}
    is_sub = bool(sub_self.get("isSubagent") or sub_self.get("parentSession")) or not sid.startswith("session-")
    return {
        "harness": "dsh",
        "id": sid,
        "title": title or "(untitled)",
        "cwd": ident.get("cwd") or "",
        "created_at": iso_from_epoch(ident.get("createdAt")),
        "updated_at": iso_from_epoch(path.stat().st_mtime),
        "turns": stats.get("turns"),
        "steps": stats.get("steps"),
        "llm_ms": stats.get("llmMs"),
        "tool_ms": stats.get("toolMs"),
        "ttft_ms": stats.get("ttftMs"),
        "tokens": tok,
        "cost": cost,
        "model": model_sel.get("model") if isinstance(model_sel, dict) else None,
        "parent_id": sub_self.get("parentSession") if isinstance(sub_self, dict) else None,
        "is_subagent": is_sub,
        "subagent_count": len(sub_vals),
        "subagent_catalog": sub_vals,
    }


def dsh_list(
    root: Path,
    terms: list[str],
    project: str | None,
    limit: int,
    include_subagents: bool,
) -> list[dict[str, Any]]:
    pdir = _dsh_projcache_dir(root)
    entries: list[dict[str, Any]] = []
    if pdir.is_dir():
        cache_files = sorted(pdir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
        for cf in cache_files:
            parsed = _dsh_parse_projcache(cf)
            if not parsed:
                continue
            if not include_subagents and parsed["is_subagent"]:
                continue
            if project and project.casefold() not in (parsed["cwd"] + " " + parsed["title"]).casefold():
                continue
            if terms:
                hay = f"{parsed['id']} {parsed['title']} {parsed['cwd']} {parsed.get('model') or ''}"
                if not matches_any_term(hay, terms):
                    continue
            entries.append(
                {
                    "harness": "dsh",
                    "id": parsed["id"],
                    "title": parsed["title"],
                    "cwd": parsed["cwd"],
                    "created_at": parsed["created_at"],
                    "updated_at": parsed["updated_at"],
                    "turns": parsed["turns"],
                    "steps": parsed["steps"],
                    "model": parsed["model"],
                    "parent_id": parsed["parent_id"],
                    "subagent_count": parsed["subagent_count"],
                }
            )
            if len(entries) >= limit:
                break
        return entries

    # Fallback without projcache: scan session dirs directly
    sdir = root / "sessions"
    if not sdir.is_dir():
        return []
    files = sorted(sdir.glob("*/*/session.v*.jsonl*"), key=lambda p: p.stat().st_mtime, reverse=True)
    for sf in files:
        sid = sf.parent.name
        is_sub = not sid.startswith("session-")
        if not include_subagents and is_sub:
            continue
        cwd_hint = sf.parent.parent.name.strip("-").replace("-", "/")
        if project and project.casefold() not in cwd_hint.casefold():
            continue
        if terms and not matches_any_term(f"{sid} {cwd_hint}", terms):
            continue
        entries.append(
            {
                "harness": "dsh",
                "id": sid,
                "title": sid,
                "cwd": "/" + cwd_hint,
                "updated_at": iso_from_epoch(sf.stat().st_mtime),
                "subagent_count": 0,
            }
        )
        if len(entries) >= limit:
            break
    return entries


def dsh_resolve_target(root: Path, target: str, terms: list[str]) -> str | None:
    if target == "latest":
        hits = dsh_list(root, [], None, limit=1, include_subagents=False)
        return hits[0]["id"] if hits else None
    if _dsh_find_session_file(root, target) is not None:
        return target
    pdir = _dsh_projcache_dir(root)
    if pdir.is_dir():
        for cf in sorted(pdir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
            if cf.stem.startswith(target) or cf.stem.startswith(f"session-{target}"):
                return cf.stem
    hits = dsh_list(root, terms or [target.casefold()], None, limit=1, include_subagents=True)
    return hits[0]["id"] if hits else None


def dsh_inspect(
    root: Path,
    sid: str,
    depth_remaining: int | None,
    include: set[str],
    max_tool_chars: int,
    max_thinking_chars: int,
    max_items: int,
    redact: bool,
    visited: set[str],
) -> dict[str, Any]:
    visited.add(sid)
    sfile = _dsh_find_session_file(root, sid)
    pc_file = _dsh_projcache_dir(root) / f"{sid}.json"
    pc = _dsh_parse_projcache(pc_file) if pc_file.is_file() else None

    meta: dict[str, Any] = {
        "harness": "dsh",
        "id": sid,
        "title": (pc or {}).get("title") or "",
        "cwd": (pc or {}).get("cwd") or "",
        "created_at": (pc or {}).get("created_at"),
        "updated_at": (pc or {}).get("updated_at"),
        "transcript_path": str(sfile) if sfile else None,
    }
    prompts: list[dict[str, Any]] = []
    replies: list[dict[str, Any]] = []
    thinking: list[dict[str, Any]] = []
    tools: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    models: list[str] = []
    child_entries: dict[str, dict[str, Any]] = {}
    in_tok = out_tok = cache_read = cache_write = reason_tok = 0
    thinking_plain = 0
    turns = 0

    if pc and pc.get("subagent_catalog"):
        for entry in pc["subagent_catalog"]:
            if isinstance(entry, dict) and entry.get("childId"):
                child_entries[str(entry["childId"])] = entry

    if sfile and sfile.is_file():
        lines = read_zstd_lines(sfile)
        for line in lines:
            if not line.strip():
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            rtype = rec.get("type")
            ts = iso_from_epoch(rec.get("time") or rec.get("createdAt"))
            data = rec.get("data") if isinstance(rec.get("data"), dict) else {}

            if rtype == "session":
                meta["created_at"] = meta["created_at"] or iso_from_epoch(rec.get("createdAt"))
                meta["cwd"] = rec.get("cwd") or meta["cwd"]
                meta["parent_id"] = rec.get("parentSession")
                meta["depth"] = rec.get("delegationDepth", 0)
                meta["origin"] = rec.get("origin")
            elif rtype == "session/title":
                if data.get("title"):
                    meta["title"] = str(data["title"])
            elif rtype == "subagent/descriptor":
                meta["agent_name"] = data.get("label") or data.get("name")
                meta["model"] = data.get("agentModel")
                meta["reasoning_effort"] = data.get("agentReasoningEffort")
            elif rtype == "model/selection":
                m = data.get("model")
                if m and str(m) not in models:
                    models.append(str(m))
                if data.get("reasoningEffort"):
                    meta["reasoning_effort"] = data["reasoningEffort"]
            elif rtype == "subagent/catalog":
                cid = data.get("childId")
                if cid:
                    child_entries[str(cid)] = data
            elif rtype == "user/message":
                src_kind = (data.get("source") or {}).get("kind") if isinstance(data.get("source"), dict) else None
                if src_kind in ("working-directory", "system", "subagent", "team", "reminder"):
                    continue
                txt = extract_text_blocks(data.get("content")).strip()
                if not txt or is_system_noise(txt):
                    continue
                turns += 1
                if "prompts" in include and len(prompts) < max_items:
                    prompts.append({"seq": rec.get("seq"), "ts": ts, "text": redact_text(txt, redact)})
            elif rtype == "assistant/message":
                msg = data.get("message") if isinstance(data.get("message"), dict) else {}
                src = msg.get("source") if isinstance(msg.get("source"), dict) else {}
                m = src.get("model")
                if m and str(m) not in models:
                    models.append(str(m))
                usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
                in_tok += int(usage.get("inputTokens") or 0)
                out_tok += int(usage.get("outputTokens") or 0)
                cache_read += int(usage.get("cacheReadTokens") or 0)
                cache_write += int(usage.get("cacheWriteTokens") or 0)
                reason_tok += int(usage.get("reasoningTokens") or 0)
                for block in msg.get("content") or []:
                    if not isinstance(block, dict):
                        continue
                    btype = block.get("type")
                    btext = str(block.get("text") or "").strip()
                    if not btext:
                        continue
                    if btype == "reasoning":
                        thinking_plain += 1
                        if "thinking" in include and len(thinking) < max_items:
                            t_txt, trunc = truncate_text(redact_text(btext, redact), max_thinking_chars)
                            thinking.append({"turn": data.get("turn"), "step": data.get("step"), "ts": ts, "text": t_txt, "truncated": trunc})
                    elif btype == "text":
                        if "replies" in include and len(replies) < max_items:
                            replies.append({"turn": data.get("turn"), "step": data.get("step"), "ts": ts, "text": redact_text(btext, redact)})
            elif rtype == "tool/call":
                if "tools" in include and len(tools) < max_items:
                    args_raw = data.get("arguments")
                    args_str = str(args_raw) if isinstance(args_raw, str) else json.dumps(args_raw, ensure_ascii=False)
                    args_str, trunc = truncate_text(redact_text(args_str, redact), max_tool_chars)
                    tools.append(
                        {
                            "turn": data.get("turn"),
                            "step": data.get("step"),
                            "ts": ts,
                            "kind": "call",
                            "call_id": data.get("callId"),
                            "name": data.get("name"),
                            "args": args_str,
                            "truncated": trunc,
                        }
                    )
            elif rtype == "tool/result":
                msg = data.get("message") if isinstance(data.get("message"), dict) else {}
                is_err = bool(msg.get("isError"))
                out_txt = extract_text_blocks(msg.get("content")).strip()
                if is_err and len(errors) < max_items:
                    e_txt, _ = truncate_text(redact_text(out_txt, redact), max_tool_chars)
                    errors.append({"turn": data.get("turn"), "step": data.get("step"), "ts": ts, "call_id": msg.get("toolCallId"), "error": e_txt})
                if "tools" in include and out_txt and len(tools) < max_items:
                    c_txt, trunc = truncate_text(redact_text(out_txt, redact), max_tool_chars)
                    tools.append(
                        {
                            "turn": data.get("turn"),
                            "step": data.get("step"),
                            "ts": ts,
                            "kind": "result",
                            "call_id": msg.get("toolCallId"),
                            "is_error": is_err,
                            "output": c_txt,
                            "truncated": trunc,
                        }
                    )
            elif rtype == "assistant/attempt":
                if len(errors) < max_items:
                    errors.append({"seq": rec.get("seq"), "ts": ts, "error": "assistant stream attempt failed/retried"})

    meta["models"] = models
    result: dict[str, Any] = {"meta": meta}
    if "metrics" in include:
        pc_tok = (pc or {}).get("tokens") or {}
        result["metrics"] = {
            "turns": (pc or {}).get("turns") or turns,
            "steps": (pc or {}).get("steps"),
            "input_tokens": in_tok or pc_tok.get("uncachedInputTokens", 0),
            "cache_read_tokens": cache_read or pc_tok.get("cacheReadTokens", 0),
            "cache_write_tokens": cache_write or pc_tok.get("cacheWriteTokens", 0),
            "output_tokens": out_tok or pc_tok.get("outputTokens", 0),
            "reasoning_tokens": reason_tok,
            "llm_ms": (pc or {}).get("llm_ms"),
            "tool_ms": (pc or {}).get("tool_ms"),
            "ttft_ms": (pc or {}).get("ttft_ms"),
            "cost": (pc or {}).get("cost"),
            "errors_count": len(errors),
            "reasoning_plaintext_blocks": thinking_plain,
            "reasoning_encrypted_blocks": 0,
            "subagent_count": len(child_entries),
        }
    if "prompts" in include:
        result["prompts"] = prompts
    if "replies" in include:
        result["replies"] = replies
    if "thinking" in include:
        result["thinking"] = thinking
    if "tools" in include:
        result["tools"] = tools
    result["errors"] = errors

    if "subagents" in include:
        subs: list[dict[str, Any]] = []
        for cid, cdata in child_entries.items():
            if cid in visited:
                continue
            child_file = _dsh_find_session_file(root, cid)
            if child_file and (depth_remaining is None or depth_remaining > 0):
                next_depth = None if depth_remaining is None else depth_remaining - 1
                sub_res = dsh_inspect(
                    root,
                    cid,
                    next_depth,
                    include,
                    max_tool_chars,
                    max_thinking_chars,
                    max_items,
                    redact,
                    visited,
                )
                if not sub_res["meta"].get("agent_name") and cdata.get("label"):
                    sub_res["meta"]["agent_name"] = cdata.get("label")
                subs.append(sub_res)
            else:
                subs.append(
                    {
                        "meta": {
                            "harness": "dsh",
                            "id": cid,
                            "agent_name": cdata.get("label") or cdata.get("name"),
                            "mode": cdata.get("mode"),
                            "external_or_missing_local_log": child_file is None,
                            "truncated_by_depth": child_file is not None,
                        }
                    }
                )
        result["subagents"] = subs
    return result


# ---------------------------------------------------------------------------
# 3. Codex Adapter
# ---------------------------------------------------------------------------


def codex_doctor(root: Path) -> dict[str, Any]:
    state_db = root / "state_5.sqlite"
    hist_db = root / "thread_history_1.sqlite"
    info: dict[str, Any] = {
        "harness": "codex",
        "root": str(root),
        "available": state_db.is_file() or hist_db.is_file(),
        "state_db_exists": state_db.is_file(),
        "history_db_exists": hist_db.is_file(),
        "history_db_mb": round(hist_db.stat().st_size / (1024 * 1024), 1) if hist_db.is_file() else 0,
    }
    if state_db.is_file():
        try:
            con = open_sqlite_ro(state_db)
            info["total_threads"] = con.execute("SELECT COUNT(*) FROM threads").fetchone()[0]
            info["spawn_edges"] = con.execute("SELECT COUNT(*) FROM thread_spawn_edges").fetchone()[0]
            con.close()
        except Exception as exc:
            info["error"] = str(exc)
    return info


def _codex_is_subagent_source(source: str | None) -> bool:
    return bool(source and source.strip().startswith("{") and "subagent" in source)


def codex_list(
    root: Path,
    terms: list[str],
    project: str | None,
    limit: int,
    include_subagents: bool,
) -> list[dict[str, Any]]:
    state_db = root / "state_5.sqlite"
    if not state_db.is_file():
        return []
    con = open_sqlite_ro(state_db)
    try:
        edge_counts = {
            r["parent_thread_id"]: r["cnt"]
            for r in con.execute(
                "SELECT parent_thread_id, COUNT(*) AS cnt FROM thread_spawn_edges GROUP BY parent_thread_id"
            ).fetchall()
        }
        sql = (
            "SELECT id, title, cwd, model, reasoning_effort, tokens_used, created_at, updated_at, "
            "source, first_user_message, agent_nickname, agent_role, agent_path, preview, archived "
            "FROM threads ORDER BY updated_at DESC"
        )
        items: list[dict[str, Any]] = []
        for row in con.execute(sql):
            is_sub = _codex_is_subagent_source(row["source"])
            if not include_subagents and is_sub:
                continue
            tid = row["id"]
            title = (row["title"] or row["preview"] or row["first_user_message"] or "").strip()
            title_one = " ".join(title.splitlines())[:120]
            cwd = row["cwd"] or ""
            if project and project.casefold() not in (cwd + " " + title).casefold():
                continue
            if terms:
                hay = f"{tid} {title} {cwd} {row['first_user_message'] or ''} {row['agent_nickname'] or ''} {row['agent_path'] or ''}"
                if not matches_any_term(hay, terms):
                    continue
            items.append(
                {
                    "harness": "codex",
                    "id": tid,
                    "title": title_one or "(untitled)",
                    "cwd": cwd,
                    "created_at": iso_from_epoch(row["created_at"]),
                    "updated_at": iso_from_epoch(row["updated_at"]),
                    "model": row["model"],
                    "reasoning_effort": row["reasoning_effort"],
                    "tokens_used": row["tokens_used"],
                    "is_subagent": is_sub,
                    "agent_name": row["agent_nickname"] or row["agent_path"],
                    "subagent_count": edge_counts.get(tid, 0),
                    "archived": bool(row["archived"]),
                }
            )
            if len(items) >= limit:
                break
        return items
    finally:
        con.close()


def codex_resolve_target(root: Path, target: str, terms: list[str]) -> str | None:
    state_db = root / "state_5.sqlite"
    if not state_db.is_file():
        return None
    con = open_sqlite_ro(state_db)
    try:
        if target == "latest":
            for row in con.execute("SELECT id, source FROM threads ORDER BY updated_at DESC LIMIT 50"):
                if not _codex_is_subagent_source(row["source"]):
                    return row["id"]
            return None
        row = con.execute("SELECT id FROM threads WHERE id = ? LIMIT 1", (target,)).fetchone()
        if row:
            return row["id"]
        row = con.execute("SELECT id FROM threads WHERE id LIKE ? ORDER BY updated_at DESC LIMIT 1", (f"{target}%",)).fetchone()
        if row:
            return row["id"]
    finally:
        con.close()
    hits = codex_list(root, terms or [target.casefold()], None, limit=1, include_subagents=True)
    return hits[0]["id"] if hits else None


def codex_inspect(
    root: Path,
    tid: str,
    depth_remaining: int | None,
    include: set[str],
    max_tool_chars: int,
    max_thinking_chars: int,
    max_items: int,
    redact: bool,
    visited: set[str],
) -> dict[str, Any]:
    visited.add(tid)
    state_db = root / "state_5.sqlite"
    hist_db = root / "thread_history_1.sqlite"

    meta: dict[str, Any] = {"harness": "codex", "id": tid}
    child_ids: list[str] = []
    tokens_used = 0
    if state_db.is_file():
        con = open_sqlite_ro(state_db)
        try:
            row = con.execute(
                "SELECT id, title, cwd, model, reasoning_effort, tokens_used, created_at, updated_at, "
                "source, git_branch, agent_nickname, agent_role, agent_path, rollout_path, attached_thread_parent_id "
                "FROM threads WHERE id = ?",
                (tid,),
            ).fetchone()
            if row:
                tokens_used = int(row["tokens_used"] or 0)
                parent_id = row["attached_thread_parent_id"]
                if not parent_id and _codex_is_subagent_source(row["source"]):
                    try:
                        s_obj = json.loads(row["source"])
                        parent_id = ((s_obj.get("subagent") or {}).get("thread_spawn") or {}).get("parent_thread_id")
                    except Exception:
                        pass
                meta.update(
                    {
                        "title": " ".join((row["title"] or "").splitlines())[:160],
                        "cwd": row["cwd"] or "",
                        "model": row["model"],
                        "reasoning_effort": row["reasoning_effort"],
                        "git_branch": row["git_branch"],
                        "created_at": iso_from_epoch(row["created_at"]),
                        "updated_at": iso_from_epoch(row["updated_at"]),
                        "parent_id": parent_id,
                        "agent_name": row["agent_nickname"] or row["agent_path"],
                        "agent_role": row["agent_role"],
                        "rollout_exists": bool(row["rollout_path"] and Path(row["rollout_path"]).is_file()),
                    }
                )
            for edge in con.execute(
                "SELECT child_thread_id FROM thread_spawn_edges WHERE parent_thread_id = ? ORDER BY rowid ASC",
                (tid,),
            ).fetchall():
                child_ids.append(edge["child_thread_id"])
            for att in con.execute(
                "SELECT id FROM threads WHERE attached_thread_parent_id = ? ORDER BY created_at ASC",
                (tid,),
            ).fetchall():
                if att["id"] not in child_ids:
                    child_ids.append(att["id"])
        finally:
            con.close()

    prompts: list[dict[str, Any]] = []
    replies: list[dict[str, Any]] = []
    thinking: list[dict[str, Any]] = []
    tools: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    turns_count = 0
    total_duration_ms = 0
    reasoning_plain = 0
    reasoning_encrypted = 0

    if hist_db.is_file():
        con = open_sqlite_ro(hist_db)
        try:
            for trow in con.execute(
                "SELECT turn_id, status, error_json, duration_ms, started_at FROM thread_turns WHERE thread_id = ? ORDER BY rollout_ordinal ASC",
                (tid,),
            ).fetchall():
                turns_count += 1
                total_duration_ms += int(trow["duration_ms"] or 0)
                if trow["error_json"] and len(errors) < max_items:
                    errors.append({"turn_id": trow["turn_id"], "ts": iso_from_epoch(trow["started_at"]), "error": redact_text(str(trow["error_json"]), redact)})

            for irow in con.execute(
                "SELECT rollout_ordinal, created_at_ms, item_type, item_json FROM thread_items WHERE thread_id = ? ORDER BY rollout_ordinal ASC",
                (tid,),
            ):
                itype = irow["item_type"]
                ts = iso_from_epoch(irow["created_at_ms"])
                try:
                    item = json.loads(irow["item_json"]) if irow["item_json"] else {}
                except json.JSONDecodeError:
                    continue

                if itype == "userMessage":
                    txt = extract_text_blocks(item.get("content")).strip()
                    if txt and not is_system_noise(txt) and "prompts" in include and len(prompts) < max_items:
                        prompts.append({"ordinal": irow["rollout_ordinal"], "ts": ts, "text": redact_text(txt, redact)})

                elif itype == "agentMessage":
                    txt = str(item.get("text") or "").strip()
                    if txt and "replies" in include and len(replies) < max_items:
                        replies.append({"ordinal": irow["rollout_ordinal"], "ts": ts, "phase": item.get("phase"), "text": redact_text(txt, redact)})

                elif itype == "reasoning":
                    summaries = [str(s) for s in (item.get("summary") or []) if str(s).strip()]
                    contents = [str(c) for c in (item.get("content") or []) if str(c).strip()]
                    joined = "\n".join(summaries + contents).strip()
                    if joined:
                        reasoning_plain += 1
                        if "thinking" in include and len(thinking) < max_items:
                            t_txt, trunc = truncate_text(redact_text(joined, redact), max_thinking_chars)
                            thinking.append({"ordinal": irow["rollout_ordinal"], "ts": ts, "text": t_txt, "truncated": trunc})
                    else:
                        reasoning_encrypted += 1

                elif itype == "commandExecution":
                    cmd = str(item.get("command") or "")
                    status = item.get("status")
                    exit_code = item.get("exitCode")
                    out = str(item.get("aggregatedOutput") or item.get("output") or "")
                    is_err = (exit_code not in (None, 0)) or status in ("failed", "error")
                    if is_err and len(errors) < max_items:
                        e_txt, _ = truncate_text(redact_text(f"exit={exit_code} cmd={cmd}\n{out}", redact), max_tool_chars)
                        errors.append({"ordinal": irow["rollout_ordinal"], "ts": ts, "error": e_txt})
                    if "tools" in include and len(tools) < max_items:
                        c_cmd, _ = truncate_text(redact_text(cmd, redact), max_tool_chars)
                        c_out, trunc = truncate_text(redact_text(out, redact), max_tool_chars)
                        tools.append(
                            {
                                "ordinal": irow["rollout_ordinal"],
                                "ts": ts,
                                "kind": "command",
                                "command": c_cmd,
                                "exit_code": exit_code,
                                "status": status,
                                "output": c_out,
                                "truncated": trunc,
                            }
                        )

                elif itype == "mcpToolCall":
                    name = f"{item.get('server')}.{item.get('tool')}"
                    err = item.get("error")
                    if err and len(errors) < max_items:
                        e_txt, _ = truncate_text(redact_text(f"{name}: {err}", redact), max_tool_chars)
                        errors.append({"ordinal": irow["rollout_ordinal"], "ts": ts, "error": e_txt})
                    if "tools" in include and len(tools) < max_items:
                        args_str, _ = truncate_text(redact_text(json.dumps(item.get("arguments"), ensure_ascii=False), redact), max_tool_chars)
                        res_str, trunc = truncate_text(redact_text(json.dumps(item.get("result"), ensure_ascii=False) if item.get("result") is not None else "", redact), max_tool_chars)
                        tools.append(
                            {
                                "ordinal": irow["rollout_ordinal"],
                                "ts": ts,
                                "kind": "mcp",
                                "name": name,
                                "status": item.get("status"),
                                "args": args_str,
                                "output": res_str,
                                "truncated": trunc,
                            }
                        )

                elif itype == "fileChange":
                    changes = item.get("changes") or []
                    paths = [c.get("path") for c in changes if isinstance(c, dict) and c.get("path")]
                    if "tools" in include and len(tools) < max_items:
                        tools.append({"ordinal": irow["rollout_ordinal"], "ts": ts, "kind": "file_change", "paths": paths})

                elif itype == "webSearch":
                    if "tools" in include and len(tools) < max_items:
                        tools.append({"ordinal": irow["rollout_ordinal"], "ts": ts, "kind": "web_search", "query": redact_text(str(item.get("query") or ""), redact)})

                elif itype == "collabAgentToolCall":
                    for rid in item.get("receiverThreadIds") or []:
                        if rid and rid not in child_ids:
                            child_ids.append(str(rid))
                    if "tools" in include and len(tools) < max_items:
                        p_txt, _ = truncate_text(redact_text(str(item.get("prompt") or ""), redact), max_tool_chars)
                        tools.append({"ordinal": irow["rollout_ordinal"], "ts": ts, "kind": "subagent_call", "name": item.get("tool"), "targets": item.get("receiverThreadIds") or [], "prompt": p_txt})
        finally:
            con.close()

    result: dict[str, Any] = {"meta": meta}
    if "metrics" in include:
        result["metrics"] = {
            "turns": turns_count,
            "duration_ms": total_duration_ms,
            "total_tokens": tokens_used,
            "errors_count": len(errors),
            "reasoning_plaintext_blocks": reasoning_plain,
            "reasoning_encrypted_blocks": reasoning_encrypted,
            "reasoning_note": (
                "Codex stores most reasoning as encrypted_content; only plaintext summaries are readable locally."
                if reasoning_encrypted > 0
                else None
            ),
            "subagent_count": len(child_ids),
        }
    if "prompts" in include:
        result["prompts"] = prompts
    if "replies" in include:
        result["replies"] = replies
    if "thinking" in include:
        result["thinking"] = thinking
    if "tools" in include:
        result["tools"] = tools
    result["errors"] = errors

    if "subagents" in include:
        subs: list[dict[str, Any]] = []
        for cid in child_ids:
            if cid in visited:
                continue
            if depth_remaining is None or depth_remaining > 0:
                next_depth = None if depth_remaining is None else depth_remaining - 1
                subs.append(
                    codex_inspect(
                        root,
                        cid,
                        next_depth,
                        include,
                        max_tool_chars,
                        max_thinking_chars,
                        max_items,
                        redact,
                        visited,
                    )
                )
            else:
                subs.append({"meta": {"harness": "codex", "id": cid, "truncated_by_depth": True}})
        result["subagents"] = subs
    return result


# ---------------------------------------------------------------------------
# 4. Claude Code Adapter
# ---------------------------------------------------------------------------


def _claude_root_files(root: Path) -> list[Path]:
    pdir = root / "projects"
    if not pdir.is_dir():
        return []
    return sorted(pdir.glob("*/*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)


def claude_doctor(root: Path) -> dict[str, Any]:
    pdir = root / "projects"
    roots = _claude_root_files(root)
    sub_count = len(list(pdir.glob("*/*/subagents/*.jsonl"))) if pdir.is_dir() else 0
    return {
        "harness": "claude",
        "root": str(root),
        "available": pdir.is_dir(),
        "root_sessions": len(roots),
        "subagent_files": sub_count,
    }


def _claude_quick_meta(path: Path) -> dict[str, Any]:
    title = ""
    cwd = ""
    model = ""
    first_prompt = ""
    created_at: str | None = None
    try:
        with path.open(encoding="utf-8", errors="replace") as fh:
            for idx, line in enumerate(fh):
                if idx > 80 and (title or first_prompt) and cwd:
                    break
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not created_at and rec.get("timestamp"):
                    created_at = str(rec["timestamp"])
                if not cwd and rec.get("cwd"):
                    cwd = str(rec["cwd"])
                if rec.get("type") == "summary" and rec.get("summary"):
                    title = str(rec["summary"])
                elif rec.get("type") == "user" and not first_prompt:
                    msg = rec.get("message") or {}
                    content = msg.get("content")
                    if isinstance(content, str):
                        cand = content.strip()
                    elif isinstance(content, list):
                        texts = [
                            str(b.get("text") or "").strip()
                            for b in content
                            if isinstance(b, dict) and b.get("type") == "text"
                        ]
                        cand = "\n".join(t for t in texts if t and not is_system_noise(t)).strip()
                    else:
                        cand = ""
                    if cand and not is_system_noise(cand):
                        first_prompt = " ".join(cand.splitlines())[:120]
                elif rec.get("type") == "assistant" and not model:
                    m = (rec.get("message") or {}).get("model")
                    if m:
                        model = str(m)
    except OSError:
        pass
    sub_dir = path.parent / path.stem / "subagents"
    sub_count = len(list(sub_dir.glob("*.jsonl"))) if sub_dir.is_dir() else 0
    return {
        "harness": "claude",
        "id": path.stem,
        "title": title or first_prompt or path.stem,
        "cwd": cwd or path.parent.name,
        "created_at": created_at,
        "updated_at": iso_from_epoch(path.stat().st_mtime),
        "model": model or None,
        "subagent_count": sub_count,
        "path": str(path),
    }


def claude_list(
    root: Path,
    terms: list[str],
    project: str | None,
    limit: int,
    include_subagents: bool,
) -> list[dict[str, Any]]:
    files = _claude_root_files(root)
    if include_subagents:
        pdir = root / "projects"
        if pdir.is_dir():
            files = sorted(
                files + list(pdir.glob("*/*/subagents/*.jsonl")),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
    items: list[dict[str, Any]] = []
    for path in files:
        meta = _claude_quick_meta(path)
        if project and project.casefold() not in (meta["cwd"] + " " + meta["title"] + " " + path.parent.name).casefold():
            continue
        if terms:
            hay = f"{meta['id']} {meta['title']} {meta['cwd']} {path.parent.name}"
            if not matches_any_term(hay, terms):
                continue
        items.append(
            {
                "harness": "claude",
                "id": meta["id"],
                "title": meta["title"],
                "cwd": meta["cwd"],
                "created_at": meta["created_at"],
                "updated_at": meta["updated_at"],
                "model": meta["model"],
                "subagent_count": meta["subagent_count"],
            }
        )
        if len(items) >= limit:
            break
    return items


def _claude_find_file(root: Path, target: str) -> Path | None:
    pdir = root / "projects"
    if not pdir.is_dir():
        return None
    for pat in (f"*/{target}.jsonl", f"*/*/subagents/{target}.jsonl", f"*/*/subagents/agent-{target}.jsonl"):
        hits = list(pdir.glob(pat))
        if hits:
            return hits[0]
    for path in _claude_root_files(root):
        if path.stem.startswith(target):
            return path
    return None


def claude_resolve_target(root: Path, target: str, terms: list[str]) -> str | None:
    if target == "latest":
        files = _claude_root_files(root)
        return files[0].stem if files else None
    found = _claude_find_file(root, target)
    if found:
        return found.stem
    hits = claude_list(root, terms or [target.casefold()], None, limit=1, include_subagents=True)
    return hits[0]["id"] if hits else None


def claude_inspect(
    root: Path,
    sid: str,
    depth_remaining: int | None,
    include: set[str],
    max_tool_chars: int,
    max_thinking_chars: int,
    max_items: int,
    redact: bool,
    visited: set[str],
    explicit_path: Path | None = None,
) -> dict[str, Any]:
    visited.add(sid)
    path = explicit_path or _claude_find_file(root, sid)
    meta: dict[str, Any] = {"harness": "claude", "id": sid, "transcript_path": str(path) if path else None}
    prompts: list[dict[str, Any]] = []
    replies: list[dict[str, Any]] = []
    thinking: list[dict[str, Any]] = []
    tools: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    models: list[str] = []
    in_tok = out_tok = cache_read = cache_create = think_tok = 0
    thinking_plain = thinking_redacted = 0
    turns = 0

    if path and path.is_file():
        meta["updated_at"] = iso_from_epoch(path.stat().st_mtime)
        for idx, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines()):
            if not line.strip():
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            ts = rec.get("timestamp")
            if ts and not meta.get("created_at"):
                meta["created_at"] = str(ts)
            if rec.get("cwd") and not meta.get("cwd"):
                meta["cwd"] = str(rec["cwd"])
            if rec.get("agentId") and not meta.get("agent_name"):
                meta["agent_name"] = str(rec["agentId"])
            rtype = rec.get("type")
            if rtype == "summary" and rec.get("summary"):
                meta["title"] = str(rec["summary"])
            elif rtype == "user":
                msg = rec.get("message") or {}
                content = msg.get("content")
                if isinstance(content, str):
                    txt = content.strip()
                    if txt and not is_system_noise(txt):
                        turns += 1
                        if "prompts" in include and len(prompts) < max_items:
                            prompts.append({"line": idx, "ts": ts, "text": redact_text(txt, redact)})
                elif isinstance(content, list):
                    user_texts: list[str] = []
                    for blk in content:
                        if not isinstance(blk, dict):
                            continue
                        bt = blk.get("type")
                        if bt == "text":
                            t = str(blk.get("text") or "").strip()
                            if t and not is_system_noise(t):
                                user_texts.append(t)
                        elif bt == "tool_result":
                            is_err = bool(blk.get("is_error"))
                            out_txt = extract_text_blocks(blk.get("content")).strip()
                            if is_err and len(errors) < max_items:
                                e_txt, _ = truncate_text(redact_text(out_txt, redact), max_tool_chars)
                                errors.append({"line": idx, "ts": ts, "tool_use_id": blk.get("tool_use_id"), "error": e_txt})
                            if "tools" in include and out_txt and len(tools) < max_items:
                                c_txt, trunc = truncate_text(redact_text(out_txt, redact), max_tool_chars)
                                tools.append({"line": idx, "ts": ts, "kind": "result", "tool_use_id": blk.get("tool_use_id"), "is_error": is_err, "output": c_txt, "truncated": trunc})
                    if user_texts:
                        turns += 1
                        if "prompts" in include and len(prompts) < max_items:
                            prompts.append({"line": idx, "ts": ts, "text": redact_text("\n".join(user_texts), redact)})
            elif rtype == "assistant":
                msg = rec.get("message") or {}
                m = msg.get("model")
                if m and str(m) not in models:
                    models.append(str(m))
                usage = msg.get("usage") if isinstance(msg.get("usage"), dict) else {}
                in_tok += int(usage.get("input_tokens") or 0)
                out_tok += int(usage.get("output_tokens") or 0)
                cache_read += int(usage.get("cache_read_input_tokens") or 0)
                cache_create += int(usage.get("cache_creation_input_tokens") or 0)
                od = usage.get("output_tokens_details") if isinstance(usage.get("output_tokens_details"), dict) else {}
                think_tok += int(od.get("thinking_tokens") or 0)
                for blk in msg.get("content") or []:
                    if not isinstance(blk, dict):
                        continue
                    bt = blk.get("type")
                    if bt == "thinking":
                        t = str(blk.get("thinking") or "").strip()
                        if t:
                            thinking_plain += 1
                            if "thinking" in include and len(thinking) < max_items:
                                t_txt, trunc = truncate_text(redact_text(t, redact), max_thinking_chars)
                                thinking.append({"line": idx, "ts": ts, "text": t_txt, "truncated": trunc})
                        elif blk.get("signature"):
                            thinking_redacted += 1
                    elif bt == "text":
                        t = str(blk.get("text") or "").strip()
                        if t and "replies" in include and len(replies) < max_items:
                            replies.append({"line": idx, "ts": ts, "text": redact_text(t, redact)})
                    elif bt == "tool_use":
                        if "tools" in include and len(tools) < max_items:
                            args_str, trunc = truncate_text(redact_text(json.dumps(blk.get("input"), ensure_ascii=False), redact), max_tool_chars)
                            tools.append({"line": idx, "ts": ts, "kind": "call", "id": blk.get("id"), "name": blk.get("name"), "args": args_str, "truncated": trunc})

    meta["models"] = models
    if not meta.get("title") and prompts:
        meta["title"] = " ".join(prompts[0]["text"].splitlines())[:120]

    sub_files: list[Path] = []
    if path and path.parent.name != "subagents":
        sub_dir = path.parent / path.stem / "subagents"
        if sub_dir.is_dir():
            sub_files = sorted(sub_dir.glob("*.jsonl"), key=lambda p: p.stat().st_mtime)

    result: dict[str, Any] = {"meta": meta}
    if "metrics" in include:
        result["metrics"] = {
            "turns": turns,
            "input_tokens": in_tok,
            "cache_read_tokens": cache_read,
            "cache_creation_tokens": cache_create,
            "output_tokens": out_tok,
            "thinking_tokens": think_tok,
            "errors_count": len(errors),
            "reasoning_plaintext_blocks": thinking_plain,
            "reasoning_encrypted_blocks": thinking_redacted,
            "subagent_count": len(sub_files),
        }
    if "prompts" in include:
        result["prompts"] = prompts
    if "replies" in include:
        result["replies"] = replies
    if "thinking" in include:
        result["thinking"] = thinking
    if "tools" in include:
        result["tools"] = tools
    result["errors"] = errors

    if "subagents" in include:
        subs: list[dict[str, Any]] = []
        for sf in sub_files:
            sub_id = sf.stem
            if sub_id in visited:
                continue
            if depth_remaining is None or depth_remaining > 0:
                next_depth = None if depth_remaining is None else depth_remaining - 1
                subs.append(
                    claude_inspect(
                        root,
                        sub_id,
                        next_depth,
                        include,
                        max_tool_chars,
                        max_thinking_chars,
                        max_items,
                        redact,
                        visited,
                        explicit_path=sf,
                    )
                )
            else:
                subs.append({"meta": {"harness": "claude", "id": sub_id, "truncated_by_depth": True}})
        result["subagents"] = subs
    return result
