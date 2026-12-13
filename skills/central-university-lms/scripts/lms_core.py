"""Pure validation, normalization, cookie, and manifest helpers for Central University LMS."""

from __future__ import annotations

import http.cookiejar
import ipaddress
import json
import math
import os
import re
import time
import urllib.parse
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path
from typing import Any


API_BASE = "https://my.centraluniversity.ru"
ALLOWED_COOKIE_DOMAINS = {
    "my.centraluniversity.ru",
    ".my.centraluniversity.ru",
    ".centraluniversity.ru",
}
PENDING_STATES = {"backlog", "inprogress", "reworking"}
FINISHED_STATES = {
    "completed",
    "evaluated",
    "failed",
    "graded",
    "passed",
    "review",
    "submitted",
}
DESCRIPTION_CHAR_CAP = 12_000
MAX_ATTACHMENT_BYTES = 100 * 1024 * 1024


class LmsError(RuntimeError):
    """Domain error with a machine-readable error code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def _config_root() -> Path:
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA") or str(Path.home() / ".config")
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base).expanduser()


def default_state_path(*, for_write: bool = False) -> Path:
    """Return the portable storage-state path outside any repository."""
    override = os.environ.get("CENTRAL_UNIVERSITY_LMS_STATE")
    if override:
        return Path(override).expanduser()
    primary = _config_root() / "central-university-lms" / "storage-state.json"
    if for_write or primary.exists():
        return primary
    legacy = Path("~/.config/yuzuru-codex-skills/central-university-lms/storage-state.json").expanduser()
    return legacy if legacy.exists() else primary


def resolve_state_path(value: str | None, *, for_write: bool = False) -> Path:
    return Path(value).expanduser() if value else default_state_path(for_write=for_write)


def resolve_lms_url(value: str, *, require_api: bool = False) -> str:
    """Resolve and validate a target URL against the exact LMS HTTPS origin."""
    url = urllib.parse.urljoin(f"{API_BASE}/", value)
    parsed = urllib.parse.urlsplit(url)
    expected = urllib.parse.urlsplit(API_BASE)
    if parsed.scheme != "https" or parsed.netloc != expected.netloc:
        raise LmsError("invalid_target", "Only https://my.centraluniversity.ru is allowed.")
    if require_api and not parsed.path.startswith("/api/"):
        raise LmsError("invalid_target", "Only Central University /api/ endpoints are allowed.")
    if parsed.username or parsed.password or parsed.fragment:
        raise LmsError("invalid_target", "Credentials and fragments are not allowed in LMS URLs.")
    return url


def resolve_cdp_url(value: str) -> str:
    """Validate that a Chrome DevTools CDP endpoint targets loopback HTTP only."""
    parsed = urllib.parse.urlsplit(value.strip())
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "http" or host not in {"127.0.0.1", "localhost", "::1"}:
        raise LmsError("invalid_target", "CDP URL must use http://127.0.0.1:<port> or http://localhost:<port>.")
    if parsed.port is None or not 1 <= parsed.port <= 65535:
        raise LmsError("invalid_target", "CDP URL must include a valid TCP port.")
    if parsed.username or parsed.password or parsed.query or parsed.fragment or parsed.path not in {"", "/"}:
        raise LmsError("invalid_target", "CDP URL must be a bare loopback origin without credentials, paths, or query.")
    host_part = f"[{host}]" if ":" in host else host
    return f"http://{host_part}:{parsed.port}"


def resolve_presigned_url(value: str) -> str:
    """Validate an HTTPS presigned object-storage URL and reject loopback/private IP literals."""
    parsed = urllib.parse.urlsplit(value.strip())
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or not host or parsed.username or parsed.password or parsed.fragment:
        raise LmsError("invalid_target", "Presigned URL must be a clean HTTPS URL without credentials.")
    if host in {"localhost", "localhost.localdomain"} or host.endswith(".local"):
        raise LmsError("invalid_target", "Refusing loopback or local presigned target.")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return value.strip()
    if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved:
        raise LmsError("invalid_target", "Refusing private or loopback IP presigned target.")
    return value.strip()


def sanitized_request_url(value: str) -> str | None:
    """Keep an LMS API path and query parameter names while dropping values."""
    try:
        url = resolve_lms_url(value, require_api=True)
    except LmsError:
        return None
    parsed = urllib.parse.urlsplit(url)
    names = sorted({key for key, _ in urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)})
    suffix = f"?{'&'.join(names)}" if names else ""
    return f"{parsed.path}{suffix}"


def review_queue_page(value: str) -> dict[str, int | str | None]:
    """Parse a 0-based reviewer-queue URL into bounded API paging parameters.

    The reviewer identity is deliberately excluded: callers must derive it from
    the authenticated LMS account rather than trusting a URL query parameter.
    """
    url = resolve_lms_url(value)
    parsed = urllib.parse.urlsplit(url)
    if parsed.path != "/learn/tasks/students-tasks":
        raise LmsError("invalid_target", "Expected an LMS reviewer-queue URL.")
    query = urllib.parse.parse_qs(parsed.query)

    def bounded_int(name: str, default: int, minimum: int, maximum: int) -> int:
        raw = query.get(name, [str(default)])[0]
        try:
            parsed_value = int(raw)
        except (TypeError, ValueError) as exc:
            raise LmsError("invalid_target", f"{name} must be an integer.") from exc
        if not minimum <= parsed_value <= maximum:
            raise LmsError("invalid_target", f"{name} must be between {minimum} and {maximum}.")
        return parsed_value

    page_number = bounded_int("pageNumber", 0, 0, 10_000)
    page_size = bounded_int("pageSize", 10, 1, 100)
    sort_property = query.get("sortProperty", [None])[0]
    if sort_property is not None and (not isinstance(sort_property, str) or not sort_property.isidentifier()):
        raise LmsError("invalid_target", "sortProperty must be an identifier.")
    sort_direction = query.get("sortDirection", [None])[0]
    if sort_direction is not None and sort_direction not in {"-1", "1"}:
        raise LmsError("invalid_target", "sortDirection must be -1 or 1.")
    return {
        "pageNumber": page_number,
        "pageSize": page_size,
        "offset": page_number * page_size,
        "sortProperty": sort_property,
        "sortDirection": sort_direction,
    }


def course_longread_url(course_id: object, theme_id: object, longread_id: object) -> str | None:
    if course_id is None or theme_id is None or longread_id is None:
        return None
    return f"{API_BASE}/learn/courses/view/actual/{course_id}/themes/{theme_id}/longreads/{longread_id}"


def reviewer_task_url(task_id: object) -> str | None:
    if task_id is None:
        return None
    return f"{API_BASE}/learn/tasks/students-tasks/{task_id}"


def redacted_shape(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): redacted_shape(child) for key, child in sorted(value.items())}
    if isinstance(value, list):
        return [redacted_shape(value[0])] if value else []
    if value is None:
        return None
    if isinstance(value, bool):
        return "<boolean>"
    if isinstance(value, (int, float)):
        return "<number>"
    return "<string>"


def is_unfinished(task: dict[str, Any]) -> bool:
    """Return True when a student task still requires action or resubmission."""
    state = str(task.get("state") or "").casefold()
    if state == "reworking":
        return True
    if task.get("submitAt") or task.get("evaluateAt"):
        return False
    return state not in FINISHED_STATES


class DescriptionParser(HTMLParser):
    """Extract readable text and links from an LMS rich-text description."""

    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self.links: list[str] = []

    def handle_data(self, data: str) -> None:
        self.parts.append(data)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "a":
            href = dict(attrs).get("href")
            if href:
                self.links.append(href)

    def text(self) -> str:
        return " ".join(" ".join(self.parts).split())


def description_fields(view_content: object, *, max_chars: int = DESCRIPTION_CHAR_CAP) -> dict[str, Any]:
    """Return bounded text and unique links from JSON-encoded rich-text viewContent."""
    try:
        payload = json.loads(view_content) if isinstance(view_content, str) else view_content
    except json.JSONDecodeError:
        payload = {}
    html = payload.get("description", "") if isinstance(payload, dict) else ""
    parser = DescriptionParser()
    if isinstance(html, str):
        parser.feed(html)
    full_text = parser.text()
    truncated = len(full_text) > max_chars
    links = list(dict.fromkeys(parser.links))
    return {
        "text": full_text[:max_chars] if truncated else full_text,
        "truncated": truncated,
        "links": links[:100],
    }


def compact_attachments(value: object) -> list[dict[str, object]]:
    """Normalize both current LMS attachment DTOs and legacy attachment records."""
    if not isinstance(value, list):
        return []
    attachments: list[dict[str, object]] = []
    keys = ("id", "name", "filename", "mediaType", "length", "size", "version", "url", "downloadUrl")
    for item in value:
        if not isinstance(item, dict):
            continue
        compact = {key: item[key] for key in keys if key in item and item[key] is not None}
        if compact:
            attachments.append(compact)
    return attachments


def event_summary(event: object) -> dict[str, object]:
    """Summarize a task timeline event while omitting embedded student PII."""
    if not isinstance(event, dict):
        return {"type": "unknown"}
    content = event.get("content") if isinstance(event.get("content"), dict) else {}
    details: dict[str, object] = {
        key: content[key]
        for key in ("state", "score", "extraScore", "deadline", "maxScore", "startDate", "solutionUrl", "lateDays")
        if key in content and content[key] is not None
    }
    attachments = compact_attachments(content.get("attachments"))
    if attachments:
        details["attachments"] = attachments
    return {
        "at": event.get("occurredOn"),
        "type": event.get("type"),
        "actor": event.get("actorName") or None,
        "details": details,
    }


def comment_summary(comment: object) -> dict[str, object]:
    """Summarize a task comment using sender.name without leaking sender email/PII."""
    if not isinstance(comment, dict):
        return {"message": str(comment)}
    sender = comment.get("sender") if isinstance(comment.get("sender"), dict) else {}
    author = sender.get("name") or comment.get("authorName") or comment.get("actorName")
    if not author and isinstance(comment.get("author"), str):
        author = comment.get("author")
    return {
        "id": comment.get("id"),
        "at": comment.get("createdAt") or comment.get("createdOn") or comment.get("date"),
        "updatedAt": comment.get("updatedAt"),
        "deletedAt": comment.get("deletedAt"),
        "author": author,
        "message": comment.get("content") or comment.get("message") or comment.get("text"),
        "attachments": compact_attachments(comment.get("attachments")),
    }


def student_task_summary(task: object) -> dict[str, object]:
    """Normalize an item from GET /api/micro-lms/tasks/student."""
    if not isinstance(task, dict):
        return {"taskId": None, "state": "unexpected-task-item"}
    course = task.get("course") if isinstance(task.get("course"), dict) else {}
    theme = task.get("theme") if isinstance(task.get("theme"), dict) else {}
    longread = task.get("longread") if isinstance(task.get("longread"), dict) else {}
    exercise = task.get("exercise") if isinstance(task.get("exercise"), dict) else {}
    activity = exercise.get("activity") if isinstance(exercise.get("activity"), dict) else {}
    reviewer = task.get("reviewer") if isinstance(task.get("reviewer"), dict) else {}
    return {
        "taskId": task.get("id"),
        "exerciseId": exercise.get("id"),
        "longreadId": longread.get("id"),
        "course": {
            "id": course.get("id"),
            "name": course.get("name"),
            "isArchived": course.get("isArchived"),
        },
        "theme": {"id": theme.get("id"), "name": theme.get("name")},
        "title": exercise.get("name") or longread.get("name"),
        "type": exercise.get("type"),
        "state": task.get("state"),
        "score": task.get("score"),
        "maxScore": exercise.get("maxScore"),
        "extraScore": task.get("extraScore"),
        "activity": activity.get("name"),
        "activityWeight": activity.get("weight"),
        "deadline": task.get("deadline") or exercise.get("deadline"),
        "submittedAt": task.get("submitAt"),
        "evaluatedAt": task.get("evaluateAt"),
        "rejectedAt": task.get("rejectAt"),
        "isLateDaysEnabled": task.get("isLateDaysEnabled"),
        "lateDays": task.get("lateDays"),
        "reviewer": reviewer.get("name") or None,
        "taskUrl": course_longread_url(course.get("id"), theme.get("id"), longread.get("id")),
    }


def review_queue_item(task: object) -> dict[str, object]:
    """Return the minimal task information required by its assigned reviewer."""
    if not isinstance(task, dict):
        return {"taskId": None, "status": "unexpected-task-item"}
    course = task.get("course") if isinstance(task.get("course"), dict) else {}
    theme = task.get("theme") if isinstance(task.get("theme"), dict) else {}
    longread = task.get("longread") if isinstance(task.get("longread"), dict) else {}
    exercise = task.get("exercise") if isinstance(task.get("exercise"), dict) else {}
    student = task.get("student") if isinstance(task.get("student"), dict) else {}
    student_name = " ".join(
        str(student.get(key)).strip()
        for key in ("lastName", "firstName", "middleName")
        if student.get(key)
    )
    task_id = task.get("id")
    return {
        "taskId": task_id,
        "taskUrl": reviewer_task_url(task_id),
        "longreadUrl": course_longread_url(course.get("id"), theme.get("id"), longread.get("id")),
        "course": {"id": course.get("id"), "name": course.get("name")},
        "theme": theme.get("name"),
        "longread": longread.get("name"),
        "task": exercise.get("name") or longread.get("name"),
        "type": exercise.get("type"),
        "student": student_name or None,
        "deadline": task.get("deadline") or exercise.get("deadline"),
        "submittedAt": task.get("submitAt"),
        "status": task.get("state"),
        "score": task.get("score"),
        "maxScore": exercise.get("maxScore"),
    }


def compact_course_overview(overview: object) -> dict[str, object]:
    """Strip large HTML rich-text blobs from course overview while keeping structure and IDs."""
    if not isinstance(overview, dict):
        return {"overview": overview}
    themes = []
    for theme in overview.get("themes", []) or []:
        if not isinstance(theme, dict):
            continue
        longreads = []
        for lr in theme.get("longreads", []) or []:
            if not isinstance(lr, dict):
                continue
            exercises = []
            for ex in lr.get("exercises", []) or []:
                if not isinstance(ex, dict):
                    continue
                act = ex.get("activity") if isinstance(ex.get("activity"), dict) else {}
                exercises.append(
                    {
                        "id": ex.get("id"),
                        "name": ex.get("name"),
                        "type": ex.get("type"),
                        "maxScore": ex.get("maxScore"),
                        "deadline": ex.get("deadline"),
                        "activity": act.get("name"),
                        "weight": act.get("weight"),
                    }
                )
            longreads.append(
                {
                    "id": lr.get("id"),
                    "name": lr.get("name"),
                    "type": lr.get("type"),
                    "exercises": exercises,
                }
            )
        themes.append({"id": theme.get("id"), "name": theme.get("name"), "longreads": longreads})
    return {
        "id": overview.get("id"),
        "name": overview.get("name"),
        "state": overview.get("state"),
        "isArchived": overview.get("isArchived"),
        "themes": themes,
    }


def task_details_payload(
    task: dict[str, Any],
    events: object,
    comments: object,
    *,
    is_reviewer_view: bool = False,
    events_limit: int = 50,
    comments_limit: int = 50,
) -> dict[str, Any]:
    """Assemble a PII-safe, complete task detail payload from task, events, and comments."""
    exercise = task.get("exercise") if isinstance(task.get("exercise"), dict) else {}
    course = task.get("course") if isinstance(task.get("course"), dict) else {}
    theme = task.get("theme") if isinstance(task.get("theme"), dict) else {}
    longread = task.get("longread") if isinstance(task.get("longread"), dict) else {}
    solution = task.get("solution") if isinstance(task.get("solution"), dict) else {}
    activity = exercise.get("activity") if isinstance(exercise.get("activity"), dict) else {}
    reviewer = task.get("reviewer") if isinstance(task.get("reviewer"), dict) else {}

    description = description_fields(exercise.get("viewContent"))
    exercise_url = exercise.get("exerciseUrl")
    if exercise_url and exercise_url not in description["links"]:
        description["links"].append(exercise_url)
    description["attachments"] = compact_attachments(exercise.get("attachments"))

    events_list = [event_summary(e) for e in events] if isinstance(events, list) else []
    comments_list = [comment_summary(c) for c in comments] if isinstance(comments, list) else []

    task_id = task.get("id")
    longread_url = course_longread_url(course.get("id"), theme.get("id"), longread.get("id"))
    output: dict[str, Any] = {
        "url": reviewer_task_url(task_id) if is_reviewer_view else longread_url,
        "longreadUrl": longread_url,
        "reviewerUrl": reviewer_task_url(task_id),
        "task": {
            "id": task_id,
            "exerciseId": exercise.get("id"),
            "longreadId": longread.get("id"),
            "name": exercise.get("name") or longread.get("name"),
            "type": task.get("type") or exercise.get("type"),
            "state": task.get("state"),
            "createdAt": task.get("createdAt"),
            "startedAt": task.get("startedAt"),
            "submittedAt": task.get("submitAt"),
            "rejectedAt": task.get("rejectAt"),
            "evaluatedAt": task.get("evaluateAt"),
            "isLateDaysEnabled": task.get("isLateDaysEnabled"),
            "lateDays": task.get("lateDays"),
            "isSkillLevelEnabled": task.get("isSkillLevelEnabled"),
            "timer": exercise.get("timer"),
            "quizId": exercise.get("quizId"),
            "quizSessionId": task.get("quizSessionId"),
        },
        "description": description,
        "solution": {
            "type": solution.get("type"),
            "url": solution.get("solutionUrl"),
            "attachments": compact_attachments(solution.get("attachments")),
            "answers": solution.get("answers"),
        },
        "information": {
            "deadline": task.get("deadline") or exercise.get("deadline"),
            "status": task.get("state"),
            "activity": activity.get("name"),
            "activityWeight": activity.get("weight"),
            "score": task.get("score"),
            "scoreSkillLevel": task.get("scoreSkillLevel"),
            "maxScore": exercise.get("maxScore"),
            "extraScore": task.get("extraScore"),
            "reviewer": reviewer.get("name") or None,
            "course": {"id": course.get("id"), "name": course.get("name"), "isArchived": course.get("isArchived")},
            "theme": {"id": theme.get("id"), "name": theme.get("name")},
        },
        "eventsCount": len(events_list),
        "eventsTruncated": len(events_list) > events_limit,
        "events": events_list[:events_limit],
        "commentsCount": len(comments_list),
        "commentsTruncated": len(comments_list) > comments_limit,
        "comments": comments_list[:comments_limit],
    }
    return output


def validate_submission_manifest(payload: object) -> list[dict[str, Any]]:
    """Validate a finite submission manifest (<=200 entries) offline."""
    if not isinstance(payload, dict):
        raise LmsError("invalid_manifest", "Submission manifest must be a JSON object.")
    if payload.get("schemaVersion") != 1:
        raise LmsError("invalid_manifest", "Submission manifest schemaVersion must be 1.")
    submissions = payload.get("submissions")
    if not isinstance(submissions, list) or not submissions:
        raise LmsError("invalid_manifest", "Submission manifest must contain a non-empty submissions array.")
    if len(submissions) > 200:
        raise LmsError("invalid_manifest", "Submission manifest is limited to 200 entries.")

    normalized: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, item in enumerate(submissions):
        if not isinstance(item, dict):
            raise LmsError("invalid_manifest", f"submissions[{index}] must be an object.")
        task_id = str(item.get("taskId") or "").strip()
        if not task_id:
            raise LmsError("invalid_manifest", f"submissions[{index}].taskId is required.")
        if task_id in seen:
            raise LmsError("invalid_manifest", f"Duplicate taskId: {task_id}.")
        seen.add(task_id)

        raw_url = item.get("solutionUrl")
        solution_url = str(raw_url).strip() if raw_url is not None else ""
        attachments = item.get("attachments") or []
        files = item.get("files") or []
        if not isinstance(attachments, list) or not isinstance(files, list):
            raise LmsError("invalid_manifest", f"submissions[{index}] attachments/files must be arrays.")

        if solution_url or (not attachments and not files):
            parsed = urllib.parse.urlsplit(solution_url)
            if parsed.scheme != "https" or not parsed.netloc or parsed.username or parsed.password:
                raise LmsError(
                    "invalid_manifest",
                    f"submissions[{index}].solutionUrl must be an HTTPS URL without credentials.",
                )

        clean_attachments: list[dict[str, Any]] = []
        for att in attachments:
            if not isinstance(att, dict) or not att.get("filename") or not att.get("name"):
                raise LmsError(
                    "invalid_manifest",
                    f"submissions[{index}].attachments entries must include filename and name.",
                )
            clean_attachments.append(
                {
                    "version": att.get("version"),
                    "filename": str(att["filename"]),
                    "name": str(att["name"]),
                    "length": att.get("length"),
                    "mediaType": att.get("mediaType") or "file",
                }
            )

        clean_files: list[str] = []
        for file_path in files:
            if not isinstance(file_path, str) or not file_path.strip():
                raise LmsError("invalid_manifest", f"submissions[{index}].files entries must be file paths.")
            clean_files.append(file_path.strip())

        normalized.append(
            {
                "taskId": task_id,
                "solutionUrl": solution_url or None,
                "attachments": clean_attachments,
                "files": clean_files,
                "expectedState": str(item["expectedState"]) if item.get("expectedState") is not None else None,
                "startIfBacklog": bool(item.get("startIfBacklog", False)),
            }
        )
    return normalized


def validate_score_bounds(
    score: float,
    max_score: float | None,
    *,
    extra_score: float | None = None,
) -> None:
    """Validate score and optional extraScore before evaluate/reject mutations."""
    if not math.isfinite(score) or score < 0:
        raise LmsError("invalid_input", "score must be a finite non-negative number.")
    if max_score is not None and score > max_score:
        raise LmsError("invalid_input", f"score ({score}) exceeds exercise maxScore ({max_score}).")
    if extra_score is not None:
        if not math.isfinite(extra_score) or extra_score < 0:
            raise LmsError("invalid_input", "extraScore must be a finite non-negative number.")
        if max_score is not None and extra_score > max_score:
            raise LmsError("invalid_input", f"extraScore ({extra_score}) exceeds exercise maxScore ({max_score}).")


def validate_iso_deadline(value: str) -> str:
    """Validate an ISO 8601 timestamp with an explicit timezone offset or Z suffix."""
    text = value.strip()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:\d{2})", text):
        raise LmsError(
            "invalid_input",
            "deadline must be ISO 8601 with timezone (e.g. 2026-12-20T20:59:00+00:00 or ...Z).",
        )
    normalized = text[:-1] + "+00:00" if text.endswith("Z") else text
    try:
        datetime.fromisoformat(normalized)
    except ValueError as exc:
        raise LmsError("invalid_input", f"Invalid ISO 8601 deadline: {exc}") from exc
    return text


def build_submit_payload(
    *,
    solution_url: str | None = None,
    attachments: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build the verified coding-task submission payload expected by PUT /tasks/{id}/submit."""
    atts = list(attachments or [])
    if solution_url:
        return {"solutionUrl": solution_url, "attachments": atts}
    if atts:
        return {"attachments": atts}
    raise LmsError("invalid_input", "Provide --url or at least one attachment/file to submit.")


def build_evaluate_payload(
    score: float,
    *,
    skill_level: str | None = None,
    extra_score: float | None = None,
) -> dict[str, Any]:
    """Build the verified payload expected by PUT /tasks/{id}/evaluate."""
    return {
        "score": score,
        "scoreSkillLevel": skill_level,
        "extraScore": extra_score,
    }


def build_reject_payload(
    score: float,
    deadline: str,
    *,
    skill_level: str | None = None,
) -> dict[str, Any]:
    """Build the verified payload expected by PUT /tasks/{id}/reject."""
    return {
        "deadline": validate_iso_deadline(deadline),
        "score": score,
        "scoreSkillLevel": skill_level,
    }


def build_comment_payload(
    content: str,
    *,
    attachments: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build the verified payload expected by POST /tasks/{id}/comments."""
    text = content.strip()
    if not text and not attachments:
        raise LmsError("invalid_input", "Comment text or attachment is required.")
    return {
        "content": text,
        "path": None,
        "attachments": list(attachments or []),
    }


def safe_output_path(base_dir: Path, raw_name: str) -> Path:
    """Resolve an output file path inside base_dir, rejecting path traversal."""
    root = base_dir.expanduser().resolve()
    leaf = Path(raw_name.replace("\\", "/")).name.strip()
    if not leaf or leaf in {".", ".."}:
        raise LmsError("invalid_target", f"Unsafe attachment filename: {raw_name!r}")
    candidate = (root / leaf).resolve()
    try:
        candidate.relative_to(root)
    except ValueError as exc:
        raise LmsError("invalid_target", f"Resolved path escapes target directory: {candidate}") from exc
    return candidate


def filter_lms_cookies(cookies: list[dict[str, Any]], *, now: float | None = None) -> list[dict[str, Any]]:
    """Keep only non-expired cookies applicable to https://my.centraluniversity.ru."""
    current = time.time() if now is None else now
    kept: list[dict[str, Any]] = []
    for item in cookies:
        if not isinstance(item, dict):
            continue
        domain = str(item.get("domain") or "").lower()
        name = str(item.get("name") or "")
        if not name or domain not in ALLOWED_COOKIE_DOMAINS:
            continue
        expires = item.get("expires")
        if isinstance(expires, (int, float)) and expires > 0 and expires <= current:
            continue
        kept.append(
            {
                "name": name,
                "value": str(item.get("value") or ""),
                "domain": domain,
                "path": str(item.get("path") or "/"),
                "expires": float(expires) if isinstance(expires, (int, float)) else -1,
                "httpOnly": bool(item.get("httpOnly", False)),
                "secure": bool(item.get("secure", False)),
                "sameSite": str(item.get("sameSite") or "Lax"),
            }
        )
    return kept


def storage_state_to_cookiejar(payload: object) -> http.cookiejar.CookieJar:
    """Load Playwright storage-state cookies into a stdlib CookieJar."""
    if not isinstance(payload, dict) or not isinstance(payload.get("cookies"), list):
        raise LmsError("invalid_state", "Storage state JSON must contain a cookies array.")
    jar = http.cookiejar.CookieJar()
    for item in filter_lms_cookies(payload["cookies"]):
        expires = int(item["expires"]) if item["expires"] > 0 else None
        domain = item["domain"]
        cookie = http.cookiejar.Cookie(
            version=0,
            name=item["name"],
            value=item["value"],
            port=None,
            port_specified=False,
            domain=domain,
            domain_specified=domain.startswith("."),
            domain_initial_dot=domain.startswith("."),
            path=item["path"],
            path_specified=True,
            secure=item["secure"],
            expires=expires,
            discard=expires is None,
            comment=None,
            comment_url=None,
            rest={"HttpOnly": None} if item["httpOnly"] else {},
            rfc2109=False,
        )
        jar.set_cookie(cookie)
    return jar


def cookies_to_storage_state(cookies: list[dict[str, Any]], *, origins: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Serialize filtered LMS cookies into Playwright-compatible storageState JSON."""
    return {
        "cookies": filter_lms_cookies(cookies),
        "origins": list(origins or []),
    }


def cookiejar_to_lms_cookies(jar: http.cookiejar.CookieJar) -> list[dict[str, Any]]:
    """Extract filtered LMS cookies from a CookieJar back into storage-state dicts."""
    raw = []
    for c in jar:
        raw.append(
            {
                "name": c.name,
                "value": c.value,
                "domain": c.domain,
                "path": c.path,
                "expires": float(c.expires) if c.expires is not None else -1,
                "httpOnly": "HttpOnly" in getattr(c, "_rest", {}),
                "secure": bool(c.secure),
                "sameSite": "Lax",
            }
        )
    return filter_lms_cookies(raw)


def write_private_json(path: Path, payload: object) -> None:
    """Atomically write JSON with 0600 permissions outside repositories."""
    path = path.expanduser().resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        os.replace(temporary, path)
        if os.name != "nt":
            os.chmod(path, 0o600)
    finally:
        temporary.unlink(missing_ok=True)
