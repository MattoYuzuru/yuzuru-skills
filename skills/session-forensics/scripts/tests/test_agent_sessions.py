"""Credential-free unit tests for session-forensics (agent_sessions.py)."""

from __future__ import annotations

import json
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parents[1]
CLI = SCRIPTS_DIR / "agent_sessions.py"


def _write_jsonl(path: Path, records: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n", encoding="utf-8")


def _build_ag_fixture(root: Path) -> None:
    root.mkdir(parents=True, exist_ok=True)
    db = root / "conversation_summaries.db"
    con = sqlite3.connect(db)
    con.execute(
        """
        CREATE TABLE conversation_summaries (
            conversation_id TEXT PRIMARY KEY,
            title TEXT,
            preview TEXT,
            step_count INTEGER,
            last_modified_time TEXT,
            workspace_uris TEXT,
            status TEXT,
            agent_name TEXT,
            parent_conversation_id TEXT,
            nesting_depth INTEGER
        )
        """
    )
    con.execute(
        "INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            "ag-root-1",
            "VPN Debug Root",
            "Check VPN routes",
            4,
            "2026-12-13 10:00:00+00:00",
            '["file:///tmp/demo"]',
            "CASCADE_RUN_STATUS_IDLE",
            "",
            "",
            0,
        ),
    )
    con.execute(
        "INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            "ag-sub-1",
            "",
            "",
            2,
            "2026-12-13 10:01:00+00:00",
            "",
            "CASCADE_RUN_STATUS_IDLE",
            "Network Scout",
            "ag-root-1",
            1,
        ),
    )
    con.commit()
    con.close()

    _write_jsonl(
        root / "brain" / "ag-root-1" / ".system_generated" / "logs" / "transcript.jsonl",
        [
            {"step_index": 0, "type": "USER_INPUT", "created_at": "2026-12-13T10:00:00Z", "content": "<USER_REQUEST>\nFix VPN with token=ghp_12345678901234567890123456\n</USER_REQUEST>"},
            {
                "step_index": 1,
                "type": "PLANNER_RESPONSE",
                "created_at": "2026-12-13T10:00:05Z",
                "model": "gemini-4-neon",
                "input_tokens": 1200,
                "cache_read_tokens": 800,
                "output_tokens": 150,
                "thinking": "Need to inspect routing table first.",
                "content": "Launching network scout.",
                "tool_calls": [{"name": "invoke_subagent", "args": {"Role": "Network Scout", "TypeName": "self"}}],
            },
            {
                "step_index": 2,
                "type": "GENERIC",
                "status": "ERROR",
                "created_at": "2026-12-13T10:00:10Z",
                "content": "truncated preview",
                "error": "route failed",
                "truncated_fields": ["content"],
            },
        ],
    )
    step_out = root / "brain" / "ag-root-1" / ".system_generated" / "steps" / "2" / "output.txt"
    step_out.parent.mkdir(parents=True, exist_ok=True)
    step_out.write_text("FULL STEP OUTPUT LINE", encoding="utf-8")

    _write_jsonl(
        root / "brain" / "ag-sub-1" / ".system_generated" / "logs" / "transcript.jsonl",
        [
            {"step_index": 0, "type": "USER_INPUT", "created_at": "2026-12-13T10:00:12Z", "content": "Inspect routes"},
            {
                "step_index": 1,
                "type": "PLANNER_RESPONSE",
                "created_at": "2026-12-13T10:00:15Z",
                "model": "gemini-flash",
                "input_tokens": 300,
                "output_tokens": 50,
                "thinking": "Checked netstat.",
                "content": "Route bypass confirmed.",
            },
        ],
    )


def _build_dsh_fixture(root: Path) -> None:
    proj_dir = root / "storages" / "session_projcache" / "sessions"
    proj_dir.mkdir(parents=True, exist_ok=True)
    pc = {
        "record": {
            "identity": {"formatVersion": 4, "createdAt": 1797158000000, "cwd": "/tmp/vpn-proj"},
            "rows": {
                "title": {"val": "DSH VPN Audit"},
                "sessionStats": {"val": {"turns": 1, "steps": 3, "llmMs": 5000, "toolMs": 1000, "ttftMs": 400}},
                "tokenUsage": {"val": {"totals": {"uncachedInputTokens": 200, "outputTokens": 90, "cacheReadTokens": 1000, "cacheWriteTokens": 0}}},
                "subagentCatalog": {"val": {"head": {"values": [{"childId": "dsh-sub-1", "label": "Route Checker", "mode": "continuable"}]}}},
                "subagent": {"val": {}},
                "modelSelection": {"val": {"model": "deepseek-v4"}},
            },
        }
    }
    (proj_dir / "session-dsh-1.json").write_text(json.dumps(pc), encoding="utf-8")

    root_records = [
        {"type": "session", "version": 4, "id": "session-dsh-1", "createdAt": 1797158000000, "cwd": "/tmp/vpn-proj", "delegationDepth": 0},
        {"type": "user/message", "seq": 1, "time": 1797158001000, "data": {"source": {"kind": "working-directory"}, "content": [{"type": "text", "text": "The working directory changed from /a to /b"}]}},
        {"type": "user/message", "seq": 2, "time": 1797158002000, "data": {"source": {"kind": "user"}, "content": [{"type": "text", "text": "Audit VPN config"}]}},
        {
            "type": "assistant/message",
            "seq": 3,
            "time": 1797158005000,
            "data": {
                "turn": 1,
                "step": 1,
                "usage": {"inputTokens": 200, "outputTokens": 90, "cacheReadTokens": 1000, "reasoningTokens": 40},
                "message": {
                    "source": {"model": "deepseek-v4"},
                    "content": [{"type": "reasoning", "text": "Inspecting wg0."}, {"type": "text", "text": "Found stale route."}],
                },
            },
        },
        {"type": "subagent/catalog", "seq": 4, "time": 1797158006000, "data": {"childId": "dsh-sub-1", "label": "Route Checker", "mode": "continuable"}},
    ]
    sub_records = [
        {"type": "session", "version": 4, "id": "dsh-sub-1", "createdAt": 1797158006000, "cwd": "/tmp/vpn-proj", "parentSession": "session-dsh-1", "delegationDepth": 1},
        {"type": "subagent/descriptor", "seq": 1, "time": 1797158006100, "data": {"label": "Route Checker", "agentModel": "qwen4-max"}},
        {"type": "user/message", "seq": 2, "time": 1797158006200, "data": {"source": {"kind": "user"}, "content": [{"type": "text", "text": "Verify wg0 routes"}]}},
        {"type": "assistant/message", "seq": 3, "time": 1797158007000, "data": {"turn": 1, "step": 1, "message": {"source": {"model": "qwen4-max"}, "content": [{"type": "reasoning", "text": "Subagent thought"}, {"type": "text", "text": "Subagent ok"}]}}},
    ]

    zstd = shutil.which("zstd")
    for folder, recs in [("session-dsh-1", root_records), ("dsh-sub-1", sub_records)]:
        d = root / "sessions" / "--tmp-vpn-proj--" / folder
        d.mkdir(parents=True, exist_ok=True)
        raw_jsonl = d / "session.v4.jsonl"
        _write_jsonl(raw_jsonl, recs)
        if zstd:
            subprocess.run([zstd, "-q", "-f", str(raw_jsonl), "-o", str(d / "session.v4.jsonl.zstd")], check=True)
            raw_jsonl.unlink()


def _build_codex_fixture(root: Path) -> None:
    root.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(root / "state_5.sqlite")
    con.execute(
        """
        CREATE TABLE threads (
            id TEXT PRIMARY KEY, title TEXT, cwd TEXT, model TEXT, reasoning_effort TEXT,
            tokens_used INTEGER, created_at INTEGER, updated_at INTEGER, source TEXT,
            first_user_message TEXT, git_branch TEXT, agent_nickname TEXT, agent_role TEXT,
            agent_path TEXT, preview TEXT, rollout_path TEXT, attached_thread_parent_id TEXT,
            archived INTEGER
        )
        """
    )
    con.execute("CREATE TABLE thread_spawn_edges (parent_thread_id TEXT, child_thread_id TEXT, status TEXT)")
    con.execute(
        "INSERT INTO threads VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        ("cx-root-1", "Check CU homework", "/tmp/cu", "gpt-6.2-sol", "medium", 5000, 1797160000, 1797160500, "vscode", "Check CU homework", "main", None, None, None, "Check CU", "/nonexistent.jsonl", None, 0),
    )
    con.execute(
        "INSERT INTO threads VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        ("cx-sub-1", "", "/tmp/cu", "gpt-6.2-sol", "xhigh", 1200, 1797160100, 1797160300, '{"subagent":{"thread_spawn":{"parent_thread_id":"cx-root-1","depth":1}}}', "Grade tests", "main", "Halley", "grader", "/root/grader", "", "/nonexistent2.jsonl", None, 0),
    )
    con.execute("INSERT INTO thread_spawn_edges VALUES ('cx-root-1', 'cx-sub-1', 'open')")
    con.commit()
    con.close()

    hcon = sqlite3.connect(root / "thread_history_1.sqlite")
    hcon.execute("CREATE TABLE thread_turns (thread_id TEXT, turn_id TEXT, rollout_ordinal INTEGER, status TEXT, error_json TEXT, duration_ms INTEGER, started_at INTEGER)")
    hcon.execute("CREATE TABLE thread_items (thread_id TEXT, turn_id TEXT, item_id TEXT, rollout_ordinal INTEGER, created_at_ms INTEGER, item_type TEXT, item_json TEXT)")
    hcon.execute("INSERT INTO thread_turns VALUES ('cx-root-1', 't1', 1, 'completed', NULL, 2500, 1797160000)")
    hcon.execute("INSERT INTO thread_turns VALUES ('cx-sub-1', 't2', 1, 'completed', NULL, 1000, 1797160100)")
    items = [
        ("cx-root-1", "t1", "i1", 1, 1797160001000, "userMessage", json.dumps({"content": [{"type": "text", "text": "Check CU homework"}]})),
        ("cx-root-1", "t1", "i2", 2, 1797160002000, "reasoning", json.dumps({"summary": [], "content": []})),
        ("cx-root-1", "t1", "i3", 3, 1797160003000, "reasoning", json.dumps({"summary": ["Inspecting gradle test output"], "content": []})),
        ("cx-root-1", "t1", "i4", 4, 1797160004000, "commandExecution", json.dumps({"command": "./gradlew test", "exitCode": 1, "status": "failed", "aggregatedOutput": "Test failed"})),
        ("cx-root-1", "t1", "i5", 5, 1797160005000, "agentMessage", json.dumps({"text": "Found 1 failing test."})),
        ("cx-sub-1", "t2", "i6", 1, 1797160101000, "userMessage", json.dumps({"content": [{"type": "text", "text": "Grade tests"}]})),
        ("cx-sub-1", "t2", "i7", 2, 1797160102000, "agentMessage", json.dumps({"text": "Grader confirmed missing null check."})),
    ]
    hcon.executemany("INSERT INTO thread_items VALUES (?,?,?,?,?,?,?)", items)
    hcon.commit()
    hcon.close()


def _build_claude_fixture(root: Path) -> None:
    proj = root / "projects" / "-tmp-botai"
    _write_jsonl(
        proj / "cl-root-1.jsonl",
        [
            {"type": "summary", "summary": "BotAI SRE Fix", "timestamp": "2026-12-12T12:00:00Z", "cwd": "/tmp/botai"},
            {"type": "user", "timestamp": "2026-12-12T12:00:01Z", "message": {"role": "user", "content": [{"type": "text", "text": "<system-reminder>ignore me</system-reminder>"}, {"type": "text", "text": "Fix BotAI pipeline"}]}},
            {
                "type": "assistant",
                "timestamp": "2026-12-12T12:00:05Z",
                "message": {
                    "model": "claude-opus-5-5",
                    "usage": {"input_tokens": 100, "output_tokens": 60, "cache_read_input_tokens": 400},
                    "content": [
                        {"type": "thinking", "thinking": "", "signature": "SIG123"},
                        {"type": "thinking", "thinking": "Checking CI workflow.", "signature": "SIG456"},
                        {"type": "tool_use", "id": "tu1", "name": "Bash", "input": {"command": "pytest"}},
                        {"type": "text", "text": "Pipeline fixed."},
                    ],
                },
            },
            {"type": "user", "timestamp": "2026-12-12T12:00:08Z", "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "tu1", "is_error": False, "content": [{"type": "text", "text": "10 passed"}]}]}},
        ],
    )
    _write_jsonl(
        proj / "cl-root-1" / "subagents" / "agent-sub1.jsonl",
        [
            {"type": "user", "agentId": "sub1", "timestamp": "2026-12-12T12:00:02Z", "message": {"role": "user", "content": "Research BotAI flake"}},
            {"type": "assistant", "agentId": "sub1", "timestamp": "2026-12-12T12:00:04Z", "message": {"model": "claude-sonnet-5-5", "content": [{"type": "text", "text": "Race condition in fixture."}]}},
        ],
    )


class AgentSessionsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="session_forensics_test_"))
        self.roots = {
            "ag": self.tmp / "ag",
            "dsh": self.tmp / "dsh",
            "codex": self.tmp / "codex",
            "claude": self.tmp / "claude",
        }
        _build_ag_fixture(self.roots["ag"])
        _build_dsh_fixture(self.roots["dsh"])
        _build_codex_fixture(self.roots["codex"])
        _build_claude_fixture(self.roots["claude"])
        self.cfg_path = self.tmp / "config.json"
        self.cfg_path.write_text(
            json.dumps(
                {
                    "roots": {k: str(v) for k, v in self.roots.items()},
                    "harness_aliases": {"globcode": "claude", "кода": "claude", "дипсик": "dsh"},
                    "project_aliases": {"цу": ["cu", "central-university"]},
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _run(self, *args: str) -> dict:
        proc = subprocess.run(
            [sys.executable, "-B", str(CLI), "--config", str(self.cfg_path), *args],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, f"stderr={proc.stderr}\nstdout={proc.stdout}")
        return json.loads(proc.stdout)

    def test_help_without_config(self) -> None:
        proc = subprocess.run([sys.executable, "-B", str(CLI), "--help"], capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0)
        self.assertIn("agent-sessions", proc.stdout)

    def test_doctor_all_four(self) -> None:
        res = self._run("doctor")
        self.assertTrue(res["ok"])
        for h in ("ag", "dsh", "codex", "claude"):
            self.assertTrue(res["harnesses"][h]["available"])
        # Also verify flags work after subcommand
        proc = subprocess.run(
            [sys.executable, "-B", str(CLI), "doctor", "--config", str(self.cfg_path), "--pretty"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout)["overlay_config"], str(self.cfg_path))

    def test_list_and_stt_aliases(self) -> None:
        res = self._run("list", "--harness", "all", "--limit", "10")
        self.assertEqual(res["count"], 4)
        # STT alias for Claude
        cl = self._run("list", "--harness", "Globcode")
        self.assertEqual(cl["count"], 1)
        self.assertEqual(cl["sessions"][0]["harness"], "claude")
        # Project alias expansion
        cu = self._run("list", "--query", "цу")
        self.assertEqual(cu["count"], 1)
        self.assertEqual(cu["sessions"][0]["id"], "cx-root-1")

    def test_ag_inspect_recursive_redaction_and_expand(self) -> None:
        res = self._run("inspect", "ag-root-1", "--harness", "ag", "--expand-truncated")
        sess = res["session"]
        self.assertIn("[REDACTED_GITHUB_TOKEN]", sess["prompts"][0]["text"])
        self.assertNotIn("ghp_1234567890", sess["prompts"][0]["text"])
        self.assertEqual(len(sess["subagents"]), 1)
        self.assertEqual(sess["subagents"][0]["meta"]["id"], "ag-sub-1")
        self.assertIn("FULL STEP OUTPUT LINE", json.dumps(sess["tools"]))

    def test_dsh_inspect_filters_noise_and_expands_subagent(self) -> None:
        res = self._run("inspect", "session-dsh-1", "--harness", "дипсик")
        sess = res["session"]
        self.assertEqual(len(sess["prompts"]), 1)
        self.assertEqual(sess["prompts"][0]["text"], "Audit VPN config")
        self.assertEqual(sess["thinking"][0]["text"], "Inspecting wg0.")
        self.assertEqual(len(sess["subagents"]), 1)
        self.assertEqual(sess["subagents"][0]["replies"][0]["text"], "Subagent ok")

    def test_codex_inspect_sqlite_and_encrypted_reasoning_count(self) -> None:
        res = self._run("inspect", "cx-root-1", "--harness", "codex")
        sess = res["session"]
        self.assertEqual(sess["metrics"]["reasoning_plaintext_blocks"], 1)
        self.assertEqual(sess["metrics"]["reasoning_encrypted_blocks"], 1)
        self.assertEqual(len(sess["errors"]), 1)
        self.assertEqual(len(sess["subagents"]), 1)
        self.assertEqual(sess["subagents"][0]["meta"]["agent_name"], "Halley")

    def test_claude_inspect_filters_system_reminder_and_expands_subagent(self) -> None:
        res = self._run("inspect", "cl-root-1", "--harness", "кода")
        sess = res["session"]
        self.assertEqual(len(sess["prompts"]), 1)
        self.assertEqual(sess["prompts"][0]["text"], "Fix BotAI pipeline")
        self.assertEqual(sess["metrics"]["reasoning_plaintext_blocks"], 1)
        self.assertEqual(sess["metrics"]["reasoning_encrypted_blocks"], 1)
        self.assertEqual(len(sess["subagents"]), 1)
        self.assertEqual(sess["subagents"][0]["replies"][0]["text"], "Race condition in fixture.")

    def test_dump_writes_structured_files(self) -> None:
        out_dir = self.tmp / "dump-out"
        res = self._run("dump", "ag-root-1", "--harness", "ag", "--out", str(out_dir))
        self.assertTrue(res["ok"])
        self.assertTrue((out_dir / "summary.md").is_file())
        self.assertTrue((out_dir / "root.md").is_file())
        self.assertTrue((out_dir / "metrics.json").is_file())
        self.assertEqual(len(list((out_dir / "subagents").glob("*.md"))), 1)


if __name__ == "__main__":
    unittest.main()
