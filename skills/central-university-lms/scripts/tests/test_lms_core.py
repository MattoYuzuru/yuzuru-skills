from __future__ import annotations

import argparse
import http.cookiejar
import io
import json
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
from pathlib import Path

from _lms_transport import LmsHttpClient
import lms
from lms_core import (
    LmsError,
    comment_summary,
    compact_attachments,
    cookiejar_to_lms_cookies,
    cookies_to_storage_state,
    filter_lms_cookies,
    is_unfinished,
    redacted_shape,
    resolve_cdp_url,
    resolve_lms_url,
    resolve_presigned_url,
    review_queue_item,
    review_queue_page,
    safe_output_path,
    sanitized_request_url,
    storage_state_to_cookiejar,
    student_task_summary,
    task_details_payload,
    validate_iso_deadline,
    validate_score_bounds,
    validate_submission_manifest,
    write_private_json,
)


class _FakeResponse:
    def __init__(self, status: int, body: object = None, headers: dict[str, str] | None = None) -> None:
        self.status = status
        self._raw = b"" if body is None else json.dumps(body).encode("utf-8")
        self.headers = headers or {}
        self.url = "https://my.centraluniversity.ru/api/micro-lms/tasks/1"

    def read(self, size: int = -1) -> bytes:
        return self._raw if size < 0 else self._raw[:size]

    def __enter__(self) -> _FakeResponse:
        return self

    def __exit__(self, *args: object) -> None:
        return None


class _MockOpener:
    def __init__(self, handler) -> None:
        self.handler = handler
        self.calls: list[tuple[str, str, dict[str, str], object]] = []

    def open(self, request, timeout: float = 30.0):
        body = json.loads(request.data.decode("utf-8")) if getattr(request, "data", None) else None
        method = request.get_method()
        url = request.full_url
        self.calls.append((method, url, dict(request.header_items()), body))
        return self.handler(method, url, body)


class LmsCoreTests(unittest.TestCase):
    def test_target_is_exact_origin_and_api_path(self) -> None:
        self.assertEqual(
            resolve_lms_url("/api/micro-lms/tasks/1", require_api=True),
            "https://my.centraluniversity.ru/api/micro-lms/tasks/1",
        )
        for value in (
            "https://evil.example/api/micro-lms/tasks/1",
            "https://my.centraluniversity.ru.evil.example/api/tasks/1",
            "/learn/courses",
        ):
            with self.assertRaises(LmsError):
                resolve_lms_url(value, require_api=True)

    def test_cdp_and_presigned_url_validation(self) -> None:
        self.assertEqual(resolve_cdp_url("http://127.0.0.1:9223"), "http://127.0.0.1:9223")
        self.assertEqual(resolve_cdp_url("http://localhost:9222/"), "http://localhost:9222")
        for bad_cdp in ("http://example.com:9223", "https://127.0.0.1:9223", "http://127.0.0.1:9223/json"):
            with self.assertRaises(LmsError):
                resolve_cdp_url(bad_cdp)

        self.assertEqual(
            resolve_presigned_url("https://storage.example.org/bucket/file.zip?X-Amz-Signature=abc"),
            "https://storage.example.org/bucket/file.zip?X-Amz-Signature=abc",
        )
        for bad_url in (
            "http://storage.example.org/file.zip",
            "https://127.0.0.1/file.zip",
            "https://169.254.169.254/latest/meta-data",
            "https://user:pass@storage.example.org/file.zip",
        ):
            with self.assertRaises(LmsError):
                resolve_presigned_url(bad_url)

    def test_observed_request_redacts_values(self) -> None:
        self.assertEqual(
            sanitized_request_url("https://my.centraluniversity.ru/api/tasks/42?student=secret&limit=10"),
            "/api/tasks/42?limit&student",
        )
        self.assertIsNone(sanitized_request_url("https://evil.example/api/tasks/42"))
        self.assertEqual(
            redacted_shape({"solution": {"url": "https://secret"}, "score": 5}),
            {"score": "<number>", "solution": {"url": "<string>"}},
        )

    def test_review_queue_page_supports_zero_based_paging_and_drops_reviewer(self) -> None:
        default_page = review_queue_page("https://my.centraluniversity.ru/learn/tasks/students-tasks")
        self.assertEqual(
            default_page,
            {"pageNumber": 0, "pageSize": 10, "offset": 0, "sortProperty": None, "sortDirection": None},
        )
        page = review_queue_page(
            "https://my.centraluniversity.ru/learn/tasks/students-tasks?"
            "pageNumber=2&pageSize=25&sortProperty=deadline&sortDirection=1&reviewer=other-user"
        )
        self.assertEqual(
            page,
            {"pageNumber": 2, "pageSize": 25, "offset": 50, "sortProperty": "deadline", "sortDirection": "1"},
        )
        for bad in (
            "https://my.centraluniversity.ru/learn/tasks/students-tasks?pageNumber=-1",
            "https://my.centraluniversity.ru/learn/tasks/students-tasks?pageSize=101",
        ):
            with self.assertRaises(LmsError):
                review_queue_page(bad)

    def test_review_queue_item_uses_reviewer_task_url(self) -> None:
        item = review_queue_item(
            {
                "id": 2435829,
                "state": "review",
                "course": {"id": 1118, "name": "Java"},
                "theme": {"id": 10, "name": "Threads"},
                "longread": {"id": 20, "name": "HW"},
                "exercise": {"name": "HW6", "type": "coding", "maxScore": 10},
                "student": {"lastName": "Иванов", "firstName": "Иван"},
            }
        )
        self.assertEqual(item["taskUrl"], "https://my.centraluniversity.ru/learn/tasks/students-tasks/2435829")
        self.assertEqual(item["student"], "Иван Иванов" if False else "Иванов Иван")

    def test_unfinished_handles_reworking_failed_and_review(self) -> None:
        self.assertTrue(is_unfinished({"state": "backlog"}))
        self.assertTrue(is_unfinished({"state": "inProgress"}))
        self.assertTrue(is_unfinished({"state": "reworking", "submitAt": "2026-10-01", "evaluateAt": "2026-10-02"}))
        self.assertFalse(is_unfinished({"state": "submitted"}))
        self.assertFalse(is_unfinished({"state": "review"}))
        self.assertFalse(is_unfinished({"state": "failed"}))
        self.assertFalse(is_unfinished({"state": "evaluated"}))
        self.assertFalse(is_unfinished({"state": "inProgress", "submitAt": "2026-07-18"}))

    def test_attachments_comments_and_task_details_preserve_fields_without_pii(self) -> None:
        atts = compact_attachments(
            [{"name": "Brief.zip", "filename": "exercises/1/Brief.zip", "mediaType": "file", "length": 123, "version": "v1"}]
        )
        self.assertEqual(atts[0]["filename"], "exercises/1/Brief.zip")
        self.assertEqual(atts[0]["version"], "v1")

        c = comment_summary(
            {
                "id": "c-1",
                "content": "Check edge case",
                "sender": {"id": "u-1", "email": "secret@example.com", "name": "Reviewer Name"},
                "createdAt": "2026-12-10T10:00:00Z",
                "attachments": [],
            }
        )
        self.assertEqual(c["author"], "Reviewer Name")
        self.assertNotIn("secret@example.com", json.dumps(c))

        detail = task_details_payload(
            {
                "id": 99,
                "state": "submitted",
                "student": {"email": "student@example.com", "lastName": "Secret"},
                "course": {"id": 1138, "name": "Agile"},
                "theme": {"id": 10213, "name": "Week 13"},
                "longread": {"id": 48558, "name": "HW"},
                "exercise": {
                    "id": 55,
                    "name": "HW 3",
                    "type": "coding",
                    "maxScore": 10,
                    "viewContent": '{"description": "<p>Solve it</p>"}',
                    "attachments": [{"name": "Spec.pdf", "filename": "exercises/55/Spec.pdf", "length": 42, "version": "abc"}],
                },
                "solution": {"type": "coding", "solutionUrl": "https://github.com/u/repo", "attachments": []},
            },
            [],
            [],
        )
        self.assertEqual(detail["description"]["attachments"][0]["name"], "Spec.pdf")
        self.assertNotIn("student@example.com", json.dumps(detail))

    def test_student_task_summary_compact_fields(self) -> None:
        item = student_task_summary(
            {
                "id": 2502714,
                "state": "submitted",
                "deadline": "2026-12-13T20:59:00+00:00",
                "course": {"id": 1138, "name": "Agile", "isArchived": False},
                "theme": {"id": 10213, "name": "Week 13"},
                "longread": {"id": 48558, "name": "HW"},
                "exercise": {"id": 118719, "name": "Homework 3", "type": "coding", "maxScore": 10, "activity": {"name": "HW", "weight": 0.45}},
            }
        )
        self.assertEqual(item["taskId"], 2502714)
        self.assertEqual(item["activityWeight"], 0.45)

    def test_submission_manifest_validation(self) -> None:
        result = validate_submission_manifest(
            {
                "schemaVersion": 1,
                "submissions": [{"taskId": "42", "solutionUrl": "https://github.com/example/solution"}],
            }
        )
        self.assertEqual(result[0]["taskId"], "42")
        file_only = validate_submission_manifest(
            {
                "schemaVersion": 1,
                "submissions": [{"taskId": "43", "files": ["/tmp/solution.zip"], "startIfBacklog": True}],
            }
        )
        self.assertTrue(file_only[0]["startIfBacklog"])
        with self.assertRaises(LmsError):
            validate_submission_manifest(
                {"schemaVersion": 1, "submissions": [{"taskId": "42", "solutionUrl": "http://example.com/a"}]}
            )

    def test_score_deadline_and_safe_output_path(self) -> None:
        validate_score_bounds(8.5, 10, extra_score=2)
        with self.assertRaises(LmsError):
            validate_score_bounds(11, 10)
        with self.assertRaises(LmsError):
            validate_score_bounds(-1, 10)
        self.assertEqual(validate_iso_deadline("2026-12-20T20:59:00+00:00"), "2026-12-20T20:59:00+00:00")
        with self.assertRaises(LmsError):
            validate_iso_deadline("2026-12-20")

        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            self.assertEqual(safe_output_path(base, "../etc/passwd"), (base / "passwd").resolve())
            with self.assertRaises(LmsError):
                safe_output_path(base, "..")

    def test_cookie_filtering_and_storage_state_roundtrip(self) -> None:
        now = time.time()
        raw = [
            {"name": "bff.cookie", "value": "v1", "domain": "my.centraluniversity.ru", "path": "/", "expires": now + 3600, "httpOnly": True, "secure": True},
            {"name": "KEYCLOAK_SESSION", "value": "sso", "domain": "id.centraluniversity.ru", "path": "/", "expires": now + 3600},
            {"name": "old", "value": "x", "domain": "my.centraluniversity.ru", "path": "/", "expires": now - 10},
        ]
        filtered = filter_lms_cookies(raw, now=now)
        self.assertEqual([c["name"] for c in filtered], ["bff.cookie"])
        jar = storage_state_to_cookiejar(cookies_to_storage_state(filtered))
        back = cookiejar_to_lms_cookies(jar)
        self.assertEqual(len(back), 1)
        self.assertEqual(back[0]["value"], "v1")

    def test_private_json_write(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "manifest.json"
            write_private_json(path, {"ok": True})
            self.assertEqual(json.loads(path.read_text()), {"ok": True})
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_http_client_retries_get_only_and_never_retries_mutations(self) -> None:
        get_attempts = 0

        def flaky_get(method: str, url: str, body: object):
            nonlocal get_attempts
            get_attempts += 1
            if get_attempts == 1:
                raise urllib.error.HTTPError(url, 503, "Unavailable", {}, io.BytesIO(b"busy"))
            return _FakeResponse(200, {"ok": True})

        opener = _MockOpener(flaky_get)
        client = LmsHttpClient(http.cookiejar.CookieJar(), source="test", opener=opener)
        self.assertEqual(client.get("/api/micro-lms/students/me"), {"ok": True})
        self.assertEqual(get_attempts, 2)

        put_attempts = 0

        def failing_put(method: str, url: str, body: object):
            nonlocal put_attempts
            put_attempts += 1
            raise urllib.error.HTTPError(url, 500, "Server Error", {}, io.BytesIO(b"boom"))

        put_client = LmsHttpClient(http.cookiejar.CookieJar(), source="test", opener=_MockOpener(failing_put))
        with self.assertRaises(LmsError):
            put_client.mutate("PUT", "/api/micro-lms/tasks/1/start", {})
        self.assertEqual(put_attempts, 1)

    def test_guarded_writes_dry_run_and_verified_execution(self) -> None:
        state = {"solutionUrl": None, "state": "inProgress", "score": None}

        def api_handler(method: str, url: str, body: object):
            if method == "GET" and url.endswith("/api/micro-lms/tasks/42"):
                return _FakeResponse(
                    200,
                    {
                        "id": 42,
                        "state": state["state"],
                        "score": state["score"],
                        "exercise": {"maxScore": 10},
                        "solution": {"solutionUrl": state["solutionUrl"], "attachments": []},
                    },
                )
            if method == "PUT" and url.endswith("/api/micro-lms/tasks/42/submit"):
                state["solutionUrl"] = body["solutionUrl"]  # type: ignore[index]
                state["state"] = "submitted"
                return _FakeResponse(200, {"ok": True})
            if method == "PUT" and url.endswith("/api/micro-lms/tasks/42/evaluate"):
                state["score"] = body["score"]  # type: ignore[index]
                state["state"] = "evaluated"
                return _FakeResponse(200, {"ok": True})
            raise AssertionError(f"Unexpected call {method} {url}")

        opener = _MockOpener(api_handler)
        client = LmsHttpClient(http.cookiejar.CookieJar(), source="test", opener=opener)

        original_resolve = lms.LmsHttpClient.resolve
        try:
            lms.LmsHttpClient.resolve = classmethod(lambda cls, **kw: client)  # type: ignore[assignment]
            dry = lms.cmd_submit_solution(
                argparse.Namespace(
                    task_id="42",
                    url="https://github.com/example/hw",
                    file=None,
                    expected_state="inProgress",
                    start_if_backlog=False,
                    dry_run=True,
                    confirm_write=False,
                    storage_state=None,
                    cdp_url=None,
                    timeout=5000,
                )
            )
            self.assertEqual(dry["status"], "dry_run")
            self.assertEqual(state["state"], "inProgress")

            applied = lms.cmd_submit_solution(
                argparse.Namespace(
                    task_id="42",
                    url="https://github.com/example/hw",
                    file=None,
                    expected_state="inProgress",
                    start_if_backlog=False,
                    dry_run=False,
                    confirm_write=True,
                    storage_state=None,
                    cdp_url=None,
                    timeout=5000,
                )
            )
            self.assertTrue(applied["verified"])
            self.assertEqual(applied["after"]["state"], "submitted")  # type: ignore[index]

            evaluated = lms.cmd_evaluate_task(
                argparse.Namespace(
                    task_id="42",
                    score=9.0,
                    extra_score=None,
                    skill_level=None,
                    expected_state="submitted",
                    dry_run=False,
                    confirm_write=True,
                    storage_state=None,
                    cdp_url=None,
                    timeout=5000,
                )
            )
            self.assertTrue(evaluated["verified"])
            self.assertEqual(evaluated["after"]["score"], 9.0)  # type: ignore[index]

            with self.assertRaises(LmsError) as ctx:
                lms.cmd_delete_comment(
                    argparse.Namespace(
                        comment_id="c-1",
                        task_id="42",
                        dry_run=False,
                        confirm_destructive=False,
                        storage_state=None,
                        cdp_url=None,
                        timeout=5000,
                    )
                )
            self.assertEqual(ctx.exception.code, "confirmation_required")
        finally:
            lms.LmsHttpClient.resolve = original_resolve  # type: ignore[method-assign]

    def test_download_attachment_and_reject_task_mocked(self) -> None:
        state = {"state": "review", "score": None, "deadline": "2026-12-13T20:59:00+00:00"}

        def api_handler(method: str, url: str, body: object):
            if method == "GET" and url.endswith("/api/micro-lms/tasks/77"):
                return _FakeResponse(
                    200,
                    {
                        "id": 77,
                        "state": state["state"],
                        "score": state["score"],
                        "deadline": state["deadline"],
                        "exercise": {
                            "maxScore": 10,
                            "attachments": [{"name": "Brief.zip", "filename": "exercises/77/Brief.zip", "version": "v1"}],
                        },
                        "solution": {"attachments": []},
                    },
                )
            if method == "GET" and "/api/micro-lms/content/download-link" in url:
                return _FakeResponse(200, {"url": "https://cdn.example.org/presigned/Brief.zip"})
            if method == "PUT" and url.endswith("/api/micro-lms/tasks/77/reject"):
                state["state"] = "reworking"
                state["score"] = body["score"]  # type: ignore[index]
                state["deadline"] = body["deadline"]  # type: ignore[index]
                return _FakeResponse(200, {"ok": True})
            raise AssertionError(f"Unexpected API call {method} {url}")

        class _PresignedResp:
            status = 200
            url = "https://cdn.example.org/presigned/Brief.zip"

            def __init__(self, data: bytes) -> None:
                self._buf = io.BytesIO(data)

            def read(self, size: int = -1) -> bytes:
                return self._buf.read(size)

            def __enter__(self):
                return self

            def __exit__(self, *args: object) -> None:
                return None

        presigned_opener = _MockOpener(lambda m, u, b: _PresignedResp(b"zip-bytes"))
        client = LmsHttpClient(
            http.cookiejar.CookieJar(),
            source="test",
            opener=_MockOpener(api_handler),
            presigned_opener=presigned_opener,
        )
        original_resolve = lms.LmsHttpClient.resolve
        try:
            lms.LmsHttpClient.resolve = classmethod(lambda cls, **kw: client)  # type: ignore[assignment]
            with tempfile.TemporaryDirectory() as directory:
                dl = lms.cmd_download_attachment(
                    argparse.Namespace(
                        task_id="77",
                        filename=None,
                        version=None,
                        scope="exercise",
                        output=directory,
                        limit=20,
                        storage_state=None,
                        cdp_url=None,
                        timeout=5000,
                    )
                )
                self.assertEqual(dl["count"], 1)
                self.assertEqual((Path(directory) / "Brief.zip").read_bytes(), b"zip-bytes")
                self.assertNotIn("Cookie", presigned_opener.calls[0][2])

            rej = lms.cmd_reject_task(
                argparse.Namespace(
                    task_id="77",
                    score=4.0,
                    deadline="2026-12-20T20:59:00+00:00",
                    skill_level=None,
                    expected_state="review",
                    dry_run=False,
                    confirm_write=True,
                    storage_state=None,
                    cdp_url=None,
                    timeout=5000,
                )
            )
            self.assertTrue(rej["verified"])
            self.assertEqual(rej["after"]["state"], "reworking")  # type: ignore[index]
        finally:
            lms.LmsHttpClient.resolve = original_resolve  # type: ignore[method-assign]

    def test_cli_help_runs_without_credentials(self) -> None:
        script = Path(__file__).resolve().parents[1] / "lms.py"
        proc = subprocess.run([sys.executable, "-B", str(script), "--help"], capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0)
        self.assertIn("submit-solution", proc.stdout)


if __name__ == "__main__":
    unittest.main()
