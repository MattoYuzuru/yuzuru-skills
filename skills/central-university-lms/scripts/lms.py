#!/usr/bin/env python3
"""Central University LMS CLI for portable reads, downloads, sync, and verified writes."""

from __future__ import annotations

import argparse
import json
import mimetypes
import sys
import urllib.parse
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from _lms_transport import LmsHttpClient, fetch_cdp_cookies
from lms_core import (
    API_BASE,
    MAX_ATTACHMENT_BYTES,
    LmsError,
    build_comment_payload,
    build_evaluate_payload,
    build_reject_payload,
    build_submit_payload,
    compact_attachments,
    compact_course_overview,
    comment_summary,
    cookies_to_storage_state,
    course_longread_url,
    description_fields,
    is_unfinished,
    resolve_state_path,
    review_queue_item,
    review_queue_page,
    safe_output_path,
    student_task_summary,
    task_details_payload,
    validate_score_bounds,
    validate_submission_manifest,
    write_private_json,
)


DEFAULT_URL = f"{API_BASE}/learn/courses/view/actual/all"
DEFAULT_REVIEW_QUEUE_URL = f"{API_BASE}/learn/tasks/students-tasks"


def print_json(data: object, *, pretty: bool = False, stream: Any = sys.stdout) -> None:
    if pretty:
        print(json.dumps(data, ensure_ascii=False, indent=2), file=stream)
    else:
        print(json.dumps(data, ensure_ascii=False, separators=(",", ":")), file=stream)


def _timeout_sec(args: argparse.Namespace) -> float:
    return max(1.0, float(getattr(args, "timeout", 30000)) / 1000.0)


def _client(args: argparse.Namespace) -> LmsHttpClient:
    return LmsHttpClient.resolve(
        storage_state=getattr(args, "storage_state", None),
        cdp_url=getattr(args, "cdp_url", None),
    )


def _split_multi(values: list[str] | None) -> list[str]:
    if not values:
        return []
    out: list[str] = []
    for raw in values:
        for part in str(raw).split(","):
            cleaned = part.strip()
            if cleaned:
                out.append(cleaned)
    return out


def _longread_task(client: LmsHttpClient, longread_id: str, exercise_id: str | None, *, timeout: float) -> dict[str, Any]:
    materials = client.get(f"/api/micro-lms/longreads/{longread_id}/materials", {"limit": 10000, "offset": 0}, timeout=timeout)
    items = materials.get("items", []) if isinstance(materials, dict) else []
    candidates = [item for item in items if isinstance(item, dict) and item.get("taskId")]
    if exercise_id:
        candidates = [item for item in candidates if str(item.get("id")) == str(exercise_id)]
    if len(candidates) != 1:
        available = [
            {"exerciseId": item.get("id"), "name": item.get("name"), "taskId": item.get("taskId")}
            for item in candidates
        ]
        hint = "Provide --exercise-id." if candidates else "No assigned task was found in this longread."
        raise LmsError("ambiguous_target", f"Expected exactly one task. {hint} Available: {available}")
    return candidates[0]


def _require_write_gate(args: argparse.Namespace, *, destructive: bool = False) -> bool:
    """Return True for dry-run, False for confirmed execution, or raise confirmation_required."""
    if getattr(args, "dry_run", False):
        return True
    flag = "confirm_destructive" if destructive else "confirm_write"
    flag_cli = "--confirm-destructive" if destructive else "--confirm-write"
    if not getattr(args, flag, False):
        raise LmsError(
            "confirmation_required",
            f"Pass --dry-run to preview or {flag_cli} after explicit user authorization.",
        )
    return False


def _media_type_for_mime(mime: str) -> str:
    lower = mime.lower()
    if lower.startswith("image"):
        return "image"
    if lower.startswith("video"):
        return "video"
    if lower.startswith("audio"):
        return "audio"
    return "file"


def _inspect_local_files(file_paths: list[str]) -> list[dict[str, Any]]:
    specs: list[dict[str, Any]] = []
    for raw in file_paths:
        path = Path(raw).expanduser().resolve()
        if not path.is_file():
            raise LmsError("invalid_input", f"Attachment file not found: {path}")
        size = path.stat().st_size
        if size <= 0:
            raise LmsError("invalid_input", f"Attachment file is empty: {path}")
        if size > MAX_ATTACHMENT_BYTES:
            raise LmsError("attachment_too_large", f"Attachment exceeds {MAX_ATTACHMENT_BYTES} bytes: {path}")
        guessed, _ = mimetypes.guess_type(path.name)
        mime = guessed or "application/octet-stream"
        specs.append(
            {
                "path": path,
                "name": path.name,
                "length": size,
                "mime": mime,
                "mediaType": _media_type_for_mime(mime),
            }
        )
    return specs


def _upload_file_specs(
    client: LmsHttpClient,
    specs: list[dict[str, Any]],
    *,
    directory: str,
    timeout: float,
) -> list[dict[str, Any]]:
    uploaded: list[dict[str, Any]] = []
    for spec in specs:
        path: Path = spec["path"]
        link_info = client.get(
            "/api/micro-lms/content/upload-link",
            {"directory": directory, "filename": spec["name"], "contentType": spec["mime"]},
            timeout=timeout,
        )
        if not isinstance(link_info, dict) or not link_info.get("url") or not link_info.get("filename"):
            raise LmsError("upload_error", f"Upload link endpoint returned unexpected response for {spec['name']}.")
        disposition = (
            "inline"
            if spec["mime"] == "application/pdf"
            else f'attachment; filename="{urllib.parse.quote(spec["name"])}"'
        )
        client.upload_presigned(
            str(link_info["url"]),
            path.read_bytes(),
            content_type=spec["mime"],
            content_disposition=disposition,
            version=link_info.get("version"),
            timeout=max(timeout, 60.0),
        )
        uploaded.append(
            {
                "version": link_info.get("version"),
                "filename": link_info["filename"],
                "name": spec["name"],
                "length": spec["length"],
                "mediaType": spec["mediaType"],
            }
        )
    return uploaded


# --- Session & Diagnostics ---


def cmd_sync_session(args: argparse.Namespace) -> dict[str, object]:
    import os

    cdp = args.cdp_url or os.environ.get("CENTRAL_UNIVERSITY_LMS_CDP_URL")
    if not cdp:
        raise LmsError("invalid_input", "Provide --cdp-url or set CENTRAL_UNIVERSITY_LMS_CDP_URL.")
    cookies = fetch_cdp_cookies(cdp, timeout=min(5.0, _timeout_sec(args)))
    if not cookies:
        raise LmsError("reauth_required", f"No LMS cookies found in CDP session at {cdp}.")
    target_path = resolve_state_path(args.storage_state, for_write=True)
    existing_origins: list[dict[str, Any]] = []
    if target_path.exists():
        try:
            loaded = json.loads(target_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict) and isinstance(loaded.get("origins"), list):
                existing_origins = loaded["origins"]
        except Exception:
            pass
    write_private_json(target_path, cookies_to_storage_state(cookies, origins=existing_origins))

    client = LmsHttpClient.from_storage_state(target_path, cdp_url=cdp)
    me = client.get("/api/micro-lms/students/me", timeout=_timeout_sec(args))
    return {
        "status": "synced",
        "storageState": str(target_path),
        "cookieCount": len(cookies),
        "verified": isinstance(me, dict) and bool(me.get("id")),
        "lateDaysBalance": me.get("lateDaysBalance") if isinstance(me, dict) else None,
    }


def cmd_session_check(args: argparse.Namespace) -> dict[str, object]:
    client = _client(args)
    timeout = _timeout_sec(args)
    me = client.get("/api/micro-lms/students/me", timeout=timeout)
    courses = client.get(
        "/api/micro-lms/courses/student",
        {"limit": 1, "offset": 0, "state": "published"},
        timeout=timeout,
    )
    return {
        "status": "ready",
        "source": client.source,
        "lateDaysBalance": me.get("lateDaysBalance") if isinstance(me, dict) else None,
        "publishedCourseCount": ((courses or {}).get("paging") or {}).get("totalCount"),
    }


def cmd_me(args: argparse.Namespace) -> dict[str, object]:
    """Return non-PII study summary and notification counts."""
    client = _client(args)
    timeout = _timeout_sec(args)
    me = client.get("/api/micro-lms/students/me", timeout=timeout)
    if not isinstance(me, dict):
        raise LmsError("invalid_response", "Unexpected response from /api/micro-lms/students/me.")
    notif_summary: object = None
    try:
        notif_summary = client.get("/api/notification-hub/notifications/in-app/stats", timeout=timeout)
    except LmsError:
        notif_summary = None
    return {
        "studyLevel": me.get("studyLevel"),
        "studyStartYear": me.get("studyStartYear"),
        "lateDaysBalance": me.get("lateDaysBalance"),
        "notifications": notif_summary,
    }


def cmd_api_health(args: argparse.Namespace) -> dict[str, object]:
    client = _client(args)
    timeout = _timeout_sec(args)
    checks = []
    me = client.get("/api/micro-lms/students/me", timeout=timeout)
    checks.append({"endpoint": "students-me", "ok": isinstance(me, dict) and bool(me.get("id"))})
    overview = client.get(f"/api/micro-lms/courses/{args.course_id}/overview", timeout=timeout)
    checks.append({"endpoint": "course-overview", "ok": isinstance(overview, dict)})
    material = _longread_task(client, args.longread_id, args.exercise_id, timeout=timeout)
    checks.append({"endpoint": "longread-materials", "ok": True})
    task_id = material["taskId"]
    task = client.get(f"/api/micro-lms/tasks/{task_id}", timeout=timeout)
    checks.append({"endpoint": "task", "ok": isinstance(task, dict)})
    events = client.get(f"/api/micro-lms/tasks/{task_id}/events", timeout=timeout)
    checks.append({"endpoint": "task-events", "ok": isinstance(events, list)})
    comments = client.get(f"/api/micro-lms/tasks/{task_id}/comments", timeout=timeout)
    checks.append({"endpoint": "task-comments", "ok": isinstance(comments, list)})
    perf = client.get("/api/micro-lms/performance/student", {"isArchived": "false"}, timeout=timeout)
    checks.append({"endpoint": "performance-student", "ok": isinstance(perf, dict) and "courses" in perf})
    return {
        "status": "ok" if all(c["ok"] for c in checks) else "unexpected-response",
        "source": client.source,
        "courseId": args.course_id,
        "longreadId": args.longread_id,
        "taskId": task_id,
        "checks": checks,
    }


# --- Student Reads ---


def _compact_course(course: dict[str, Any]) -> dict[str, Any]:
    settings = course.get("settings") if isinstance(course.get("settings"), dict) else {}
    return {
        "id": course.get("id"),
        "name": course.get("name"),
        "category": course.get("category"),
        "state": course.get("state"),
        "isArchived": course.get("isArchived"),
        "commitLevel": course.get("commitLevel"),
        "skillLevel": settings.get("skillLevel"),
        "syllabusUrl": settings.get("syllabusUrl"),
        "timeChannelUrl": settings.get("timeChannelUrl"),
    }


def _fetch_courses_for_state(
    client: LmsHttpClient,
    state: str,
    *,
    limit: int | None,
    offset: int,
    timeout: float,
) -> tuple[list[dict[str, Any]], int]:
    page_size = min(limit or 50, 100)
    items: list[dict[str, Any]] = []
    cur_offset = offset
    total_count = 0
    while True:
        body = client.get(
            "/api/micro-lms/courses/student",
            {"limit": page_size, "offset": cur_offset, "state": state},
            timeout=timeout,
        )
        page_items = body.get("items", []) if isinstance(body, dict) else []
        paging = body.get("paging", {}) if isinstance(body, dict) else {}
        total_count = int(paging.get("totalCount", len(items) + len(page_items)))
        items.extend(x for x in page_items if isinstance(x, dict))
        cur_offset += page_size
        if not page_items or (limit is not None and len(items) >= limit) or len(items) >= total_count:
            break
    if limit is not None:
        items = items[:limit]
    return items, total_count


def cmd_list_courses(args: argparse.Namespace) -> dict[str, object]:
    client = _client(args)
    timeout = _timeout_sec(args)
    states = ["published", "archived"] if args.state == "all" else [args.state]
    seen_ids: set[object] = set()
    collected: list[dict[str, Any]] = []
    total_count = 0
    for st in states:
        items, count = _fetch_courses_for_state(
            client, st, limit=args.limit, offset=args.offset, timeout=timeout
        )
        total_count += count
        for item in items:
            cid = item.get("id")
            if cid in seen_ids:
                continue
            seen_ids.add(cid)
            if args.category and str(item.get("category") or "").casefold() != args.category.casefold():
                continue
            collected.append(item)
    if args.limit is not None:
        truncated = len(collected) > args.limit or total_count > len(collected)
        collected = collected[: args.limit]
    else:
        truncated = False
    out_items = collected if args.raw else [_compact_course(item) for item in collected]
    return {"totalCount": total_count, "count": len(out_items), "truncated": truncated, "items": out_items}


def cmd_course_overview(args: argparse.Namespace) -> dict[str, object]:
    client = _client(args)
    body = client.get(f"/api/micro-lms/courses/{args.course_id}/overview", timeout=_timeout_sec(args))
    return body if args.raw else compact_course_overview(body)


def cmd_course_progress(args: argparse.Namespace) -> dict[str, object]:
    client = _client(args)
    timeout = _timeout_sec(args)
    progress = client.get(f"/api/micro-lms/courses/{args.course_id}/student/progress", timeout=timeout)
    activities = client.get(f"/api/micro-lms/courses/{args.course_id}/activities-performance", timeout=timeout)
    result: dict[str, object] = {
        "courseId": args.course_id,
        "progress": progress,
        "activitiesPerformance": activities,
    }
    if args.tasks:
        result["studentPerformance"] = client.get(
            f"/api/micro-lms/courses/{args.course_id}/student-performance", timeout=timeout
        )
    return result


def cmd_performance(args: argparse.Namespace) -> dict[str, object]:
    client = _client(args)
    timeout = _timeout_sec(args)
    if args.course_id:
        return {
            "courseId": args.course_id,
            "activitiesPerformance": client.get(
                f"/api/micro-lms/courses/{args.course_id}/activities-performance", timeout=timeout
            ),
            "studentPerformance": client.get(
                f"/api/micro-lms/courses/{args.course_id}/student-performance", timeout=timeout
            ),
        }
    body = client.get(
        "/api/micro-lms/performance/student",
        {"isArchived": "true" if args.archived else "false"},
        timeout=timeout,
    )
    courses = body.get("courses", []) if isinstance(body, dict) else []
    bounded = courses[: args.limit]
    return {
        "isArchived": bool(args.archived),
        "totalCount": len(courses),
        "count": len(bounded),
        "truncated": len(courses) > args.limit,
        "courses": bounded,
    }


def _fetch_student_tasks(
    client: LmsHttpClient,
    *,
    states: list[str],
    course_id: str | None,
    include_archived: bool,
    sort_property: str = "deadline",
    sort_direction: str = "1",
    timeout: float,
) -> list[dict[str, Any]]:
    params: dict[str, object] = {"sortProperty": sort_property, "sortDirection": sort_direction}
    if states:
        params["state"] = states
    raw = client.get("/api/micro-lms/tasks/student", params, timeout=timeout)
    tasks = raw if isinstance(raw, list) else []
    filtered: list[dict[str, Any]] = []
    for item in tasks:
        if not isinstance(item, dict):
            continue
        course = item.get("course") if isinstance(item.get("course"), dict) else {}
        if not include_archived and course.get("isArchived") is True:
            continue
        if course_id and str(course.get("id")) != str(course_id):
            continue
        filtered.append(item)
    return filtered


def cmd_my_tasks(args: argparse.Namespace) -> dict[str, object]:
    client = _client(args)
    timeout = _timeout_sec(args)
    states = _split_multi(args.state)
    if args.pending and not states:
        states = ["backlog", "inProgress", "reworking"]
    tasks = _fetch_student_tasks(
        client,
        states=states,
        course_id=args.course_id,
        include_archived=args.include_archived,
        sort_property=args.sort,
        sort_direction=args.sort_direction,
        timeout=timeout,
    )
    if args.pending:
        tasks = [t for t in tasks if is_unfinished(t)]
    bounded = tasks[: args.limit]
    return {
        "totalCount": len(tasks),
        "count": len(bounded),
        "truncated": len(tasks) > args.limit,
        "items": [student_task_summary(item) for item in bounded],
    }


def cmd_deadlines(args: argparse.Namespace) -> dict[str, object]:
    client = _client(args)
    timeout = _timeout_sec(args)
    if args.from_overview:
        return _deadlines_from_overview(client, args, timeout=timeout)

    states = ["backlog", "inProgress", "reworking"] if args.pending else []
    tasks = _fetch_student_tasks(
        client,
        states=states,
        course_id=args.course_id,
        include_archived=args.include_archived,
        sort_property="deadline",
        sort_direction="1",
        timeout=timeout,
    )
    now_iso = datetime.now(timezone.utc).isoformat()
    matches: list[dict[str, Any]] = []
    for task in tasks:
        if args.pending and not is_unfinished(task):
            continue
        summary = student_task_summary(task)
        deadline = summary.get("deadline")
        if not deadline:
            continue
        if not args.include_past and str(deadline) < now_iso:
            continue
        matches.append(summary)
    matches.sort(key=lambda item: str(item.get("deadline") or "9999"))
    bounded = matches[: args.limit]
    return {
        "totalCount": len(matches),
        "count": len(bounded),
        "truncated": len(matches) > args.limit,
        "matches": bounded,
    }


def _deadlines_from_overview(client: LmsHttpClient, args: argparse.Namespace, *, timeout: float) -> dict[str, object]:
    courses_body = client.get(
        "/api/micro-lms/courses/student",
        {"limit": 100, "offset": 0, "state": "published"},
        timeout=timeout,
    )
    matches: list[dict[str, object]] = []
    for course in (courses_body or {}).get("items", []):
        cid = course.get("id")
        if args.course_id and str(cid) != str(args.course_id):
            continue
        overview = client.get(f"/api/micro-lms/courses/{cid}/overview", timeout=timeout)
        for theme in (overview or {}).get("themes", []):
            for longread in theme.get("longreads", []):
                for ex in longread.get("exercises", []):
                    deadline = ex.get("deadline")
                    if not deadline:
                        continue
                    matches.append(
                        {
                            "courseId": cid,
                            "courseName": course.get("name"),
                            "theme": theme.get("name"),
                            "longread": longread.get("name"),
                            "longreadId": longread.get("id"),
                            "exerciseId": ex.get("id"),
                            "exercise": ex.get("name"),
                            "maxScore": ex.get("maxScore"),
                            "activity": (ex.get("activity") or {}).get("name"),
                            "deadline": deadline,
                            "taskUrl": course_longread_url(cid, theme.get("id"), longread.get("id")),
                        }
                    )
    if not args.include_past:
        now = datetime.now(timezone.utc).isoformat()
        matches = [m for m in matches if str(m["deadline"]) >= now]
    matches.sort(key=lambda m: str(m["deadline"]))
    bounded = matches[: args.limit]
    return {"totalCount": len(matches), "count": len(bounded), "truncated": len(matches) > args.limit, "matches": bounded}


def cmd_task_details(args: argparse.Namespace) -> dict[str, object]:
    client = _client(args)
    timeout = _timeout_sec(args)
    if args.task_id:
        task_id = args.task_id
    elif args.longread_id:
        material = _longread_task(client, args.longread_id, args.exercise_id, timeout=timeout)
        task_id = material["taskId"]
    else:
        raise LmsError("invalid_input", "Provide <longread_id> or --task-id <task_id>.")

    task = client.get(f"/api/micro-lms/tasks/{task_id}", timeout=timeout)
    if not isinstance(task, dict):
        raise LmsError("invalid_response", f"Unexpected response for task {task_id}.")
    events = client.get(f"/api/micro-lms/tasks/{task_id}/events", timeout=timeout)
    comments = client.get(f"/api/micro-lms/tasks/{task_id}/comments", timeout=timeout)
    return task_details_payload(
        task,
        events,
        comments,
        is_reviewer_view=args.reviewer,
        events_limit=args.events_limit,
        comments_limit=args.comments_limit,
    )


def cmd_download_attachment(args: argparse.Namespace) -> dict[str, object]:
    client = _client(args)
    timeout = _timeout_sec(args)
    out_target = Path(args.output).expanduser()

    targets: list[dict[str, Any]] = []
    if args.filename:
        targets.append(
            {
                "filename": args.filename,
                "version": args.version,
                "name": Path(args.filename).name,
                "scope": "direct",
            }
        )
    elif args.task_id:
        task = client.get(f"/api/micro-lms/tasks/{args.task_id}", timeout=timeout)
        if not isinstance(task, dict):
            raise LmsError("invalid_response", f"Task {args.task_id} not found.")
        exercise = task.get("exercise") if isinstance(task.get("exercise"), dict) else {}
        solution = task.get("solution") if isinstance(task.get("solution"), dict) else {}
        if args.scope in {"exercise", "all"}:
            for item in compact_attachments(exercise.get("attachments")):
                if item.get("filename"):
                    targets.append({**item, "scope": "exercise"})
        if args.scope in {"solution", "all"}:
            for item in compact_attachments(solution.get("attachments")):
                if item.get("filename"):
                    targets.append({**item, "scope": "solution"})
        if args.scope in {"comment", "all"}:
            comments = client.get(f"/api/micro-lms/tasks/{args.task_id}/comments", timeout=timeout)
            for comment in comments if isinstance(comments, list) else []:
                for item in compact_attachments((comment or {}).get("attachments") if isinstance(comment, dict) else []):
                    if item.get("filename"):
                        targets.append({**item, "scope": "comment"})
    else:
        raise LmsError("invalid_input", "Provide --task-id <id> or --filename <remote_path>.")

    if not targets:
        return {"status": "empty", "count": 0, "files": []}

    single_file_dest = bool(args.filename) and out_target.suffix != "" and not out_target.is_dir()
    base_dir = out_target.parent if single_file_dest else out_target
    base_dir.mkdir(parents=True, exist_ok=True)

    downloaded: list[dict[str, object]] = []
    used_paths: set[Path] = set()
    for index, item in enumerate(targets[: args.limit], start=1):
        params: dict[str, object] = {"filename": item["filename"]}
        if item.get("version"):
            params["version"] = item["version"]
        link_resp = client.get("/api/micro-lms/content/download-link", params, timeout=timeout)
        presigned = link_resp.get("url") if isinstance(link_resp, dict) else None
        if not presigned:
            raise LmsError("download_error", f"No presigned URL returned for {item['filename']}.")
        raw_name = out_target.name if single_file_dest else str(item.get("name") or item["filename"])
        dest = safe_output_path(base_dir, raw_name)
        if not single_file_dest and dest in used_paths:
            dest = safe_output_path(base_dir, f"{dest.stem}_{item['scope']}_{index}{dest.suffix}")
        used_paths.add(dest)
        size = client.download_presigned(str(presigned), dest, timeout=max(timeout, 60.0))
        downloaded.append({"scope": item["scope"], "name": dest.name, "path": str(dest), "bytes": size})

    return {
        "status": "downloaded",
        "count": len(downloaded),
        "truncated": len(targets) > args.limit,
        "files": downloaded,
    }


def cmd_timetable(args: argparse.Namespace) -> dict[str, object]:
    client = _client(args)
    raw = client.get("/api/micro-lms/students/me/timetables", timeout=_timeout_sec(args))
    courses = raw if isinstance(raw, list) else []
    items: list[dict[str, object]] = []
    for course in courses:
        if not isinstance(course, dict):
            continue
        cid = course.get("courseId")
        if args.course_id and str(cid) != str(args.course_id):
            continue
        events_out = []
        for row in course.get("eventRows", []) or []:
            if not isinstance(row, dict):
                continue
            cal = row.get("calendarEvent") if isinstance(row.get("calendarEvent"), dict) else {}
            events_out.append(
                {
                    "eventType": row.get("eventType") or cal.get("eventType"),
                    "row": row.get("eventRowNumber"),
                    "schedule": cal.get("schedule"),
                    "format": cal.get("format"),
                    "location": cal.get("location"),
                    "hosts": cal.get("hosts"),
                }
            )
        items.append({"courseId": cid, "courseName": course.get("courseName"), "events": events_out})
    bounded = items[: args.limit]
    return {"totalCount": len(items), "count": len(bounded), "truncated": len(items) > args.limit, "items": bounded}


def cmd_attendance(args: argparse.Namespace) -> dict[str, object]:
    client = _client(args)
    timeout = _timeout_sec(args)
    if args.course_id:
        return client.get(f"/api/micro-lms/attendance/learn/courses/{args.course_id}", timeout=timeout)
    raw = client.get(
        "/api/micro-lms/attendance/learn/courses",
        {"isArchived": "true" if args.archived else "false"},
        timeout=timeout,
    )
    items = raw if isinstance(raw, list) else []
    bounded = items[: args.limit]
    return {"totalCount": len(items), "count": len(bounded), "truncated": len(items) > args.limit, "items": bounded}


def _pending_manifest_item(task: dict[str, Any]) -> dict[str, Any]:
    course = task.get("course") if isinstance(task.get("course"), dict) else {}
    theme = task.get("theme") if isinstance(task.get("theme"), dict) else {}
    longread = task.get("longread") if isinstance(task.get("longread"), dict) else {}
    exercise = task.get("exercise") if isinstance(task.get("exercise"), dict) else {}
    solution = task.get("solution") if isinstance(task.get("solution"), dict) else {}
    description = description_fields(exercise.get("viewContent"))
    exercise_url = exercise.get("exerciseUrl")
    if exercise_url and exercise_url not in description["links"]:
        description["links"].append(exercise_url)
    description["attachments"] = compact_attachments(exercise.get("attachments"))
    return {
        "taskId": str(task.get("id") or ""),
        "exerciseId": str(exercise.get("id") or ""),
        "longreadId": str(longread.get("id") or ""),
        "course": {"id": course.get("id"), "name": course.get("name"), "isArchived": course.get("isArchived")},
        "theme": {"id": theme.get("id"), "name": theme.get("name")},
        "title": exercise.get("name") or longread.get("name"),
        "type": task.get("type") or exercise.get("type"),
        "taskUrl": course_longread_url(course.get("id"), theme.get("id"), longread.get("id")),
        "condition": description,
        "deadline": task.get("deadline") or exercise.get("deadline"),
        "currentState": task.get("state"),
        "isLateDaysEnabled": task.get("isLateDaysEnabled"),
        "lateDays": task.get("lateDays"),
        "solution": {
            "type": solution.get("type"),
            "url": solution.get("solutionUrl"),
            "attachments": compact_attachments(solution.get("attachments")),
        },
        "snapshot": {
            "state": task.get("state"),
            "submittedAt": task.get("submitAt"),
            "rejectedAt": task.get("rejectAt"),
            "evaluatedAt": task.get("evaluateAt"),
        },
    }


def cmd_export_pending(args: argparse.Namespace) -> dict[str, object]:
    client = _client(args)
    timeout = _timeout_sec(args)
    candidates = _fetch_student_tasks(
        client,
        states=["backlog", "inProgress", "reworking"],
        course_id=args.course_id,
        include_archived=args.include_archived,
        sort_property="deadline",
        sort_direction="1",
        timeout=timeout,
    )
    unfinished = [t for t in candidates if is_unfinished(t)]
    truncated = len(unfinished) > args.limit
    selected = unfinished[: args.limit]
    items: list[dict[str, Any]] = []
    for stub in selected:
        detail = client.get(f"/api/micro-lms/tasks/{stub['id']}", timeout=timeout)
        if isinstance(detail, dict) and is_unfinished(detail):
            items.append(_pending_manifest_item(detail))
    items.sort(key=lambda item: (str(item.get("deadline") or "9999"), str(item.get("title") or "")))
    payload = {
        "schemaVersion": 1,
        "kind": "central-university-pending-homework",
        "generatedAt": datetime.now(timezone.utc).isoformat(),
        "source": API_BASE,
        "scannedTasks": len(candidates),
        "count": len(items),
        "truncated": truncated,
        "items": items,
    }
    if args.output:
        output = Path(args.output)
        write_private_json(output, payload)
        return {
            "status": "saved",
            "output": str(output.expanduser().resolve()),
            "count": len(items),
            "truncated": truncated,
        }
    return payload


def cmd_validate_submissions(args: argparse.Namespace) -> dict[str, object]:
    path = Path(args.manifest).expanduser()
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise LmsError("invalid_manifest", f"Submission manifest not found: {path}") from exc
    except json.JSONDecodeError as exc:
        raise LmsError("invalid_manifest", f"Submission manifest is not valid JSON: {exc}") from exc
    submissions = validate_submission_manifest(payload)
    for entry in submissions:
        if entry["files"]:
            _inspect_local_files(entry["files"])
    return {
        "status": "valid",
        "effect": "local-validation-only",
        "count": len(submissions),
        "submissions": submissions,
    }


# --- Reviewer Reads ---


def cmd_managed_courses(args: argparse.Namespace) -> dict[str, object]:
    client = _client(args)
    timeout = _timeout_sec(args)
    if args.slim:
        raw = client.get(
            "/api/micro-lms/courses/slim",
            {"ignoreUserAssignment": "false", "courseStates": _split_multi(args.state) or ["published"]},
            timeout=timeout,
        )
        items = raw if isinstance(raw, list) else []
        bounded = items[: args.limit]
        return {"totalCount": len(items), "count": len(bounded), "truncated": len(items) > args.limit, "items": bounded}
    states = _split_multi(args.state) or ["draft", "published"]
    body = client.get(
        "/api/micro-lms/courses",
        {"offset": args.offset, "limit": args.limit, "state": states},
        timeout=timeout,
    )
    items = body.get("items", []) if isinstance(body, dict) else []
    paging = body.get("paging", {}) if isinstance(body, dict) else {}
    total = int(paging.get("totalCount", len(items)))
    return {
        "totalCount": total,
        "count": len(items),
        "truncated": args.offset + len(items) < total,
        "items": [_compact_course(c) for c in items if isinstance(c, dict)],
    }


def cmd_review_queue(args: argparse.Namespace) -> dict[str, object]:
    page = review_queue_page(args.url)
    page_number = args.page if args.page is not None else int(page["pageNumber"])  # type: ignore[arg-type]
    page_size = args.limit if args.limit is not None else int(page["pageSize"])  # type: ignore[arg-type]
    if page_number < 0 or page_size < 1 or page_size > 100:
        raise LmsError("invalid_target", "page must be >= 0 and limit must be between 1 and 100.")
    offset = page_number * page_size
    sort_property = args.sort_property if args.sort_property is not None else page["sortProperty"]
    sort_direction = args.sort_direction if args.sort_direction is not None else page["sortDirection"]

    client = _client(args)
    timeout = _timeout_sec(args)
    reviewer = client.get("/api/micro-lms/students/me", timeout=timeout)
    if not isinstance(reviewer, dict) or not reviewer.get("id"):
        raise LmsError("invalid_response", "LMS did not return the authenticated reviewer identity.")

    params: dict[str, object] = {
        "limit": page_size,
        "offset": offset,
        "reviewer": reviewer["id"],
    }
    if sort_property:
        params["sortProperty"] = sort_property
    if sort_direction:
        params["sortDirection"] = sort_direction
    if args.course_id:
        params["course"] = args.course_id
    if args.exercise_id:
        params["exercise"] = args.exercise_id
    if args.student_id:
        params["student"] = args.student_id
    states = _split_multi(args.state)
    if states:
        params["state"] = states

    body = client.get("/api/micro-lms/tasks", params, timeout=timeout)
    items = body.get("items", []) if isinstance(body, dict) else []
    paging = body.get("paging", {}) if isinstance(body, dict) and isinstance(body.get("paging"), dict) else {}
    total_count = paging.get("totalCount", len(items))
    output_items = [review_queue_item(task) for task in items if isinstance(task, dict)]
    queue_url = f"{API_BASE}/learn/tasks/students-tasks?pageNumber={page_number}&pageSize={page_size}"
    if sort_property:
        queue_url += f"&sortProperty={sort_property}"
    if sort_direction:
        queue_url += f"&sortDirection={sort_direction}"
    return {
        "queueUrl": queue_url,
        "pageNumber": page_number,
        "pageSize": page_size,
        "totalCount": total_count,
        "count": len(output_items),
        "truncated": isinstance(total_count, int) and offset + len(output_items) < total_count,
        "items": output_items,
    }


# --- Guarded Write & Destructive Commands ---


def _compact_task_state(task: dict[str, Any]) -> dict[str, Any]:
    sol = task.get("solution") if isinstance(task.get("solution"), dict) else {}
    return {
        "id": task.get("id"),
        "state": task.get("state"),
        "score": task.get("score"),
        "extraScore": task.get("extraScore"),
        "scoreSkillLevel": task.get("scoreSkillLevel"),
        "deadline": task.get("deadline"),
        "lateDays": task.get("lateDays"),
        "submittedAt": task.get("submitAt"),
        "evaluatedAt": task.get("evaluateAt"),
        "rejectedAt": task.get("rejectAt"),
        "solutionUrl": sol.get("solutionUrl"),
        "attachments": compact_attachments(sol.get("attachments")),
    }


def _submit_one(
    client: LmsHttpClient,
    *,
    task_id: str,
    solution_url: str | None,
    attachments: list[dict[str, Any]],
    file_paths: list[str],
    expected_state: str | None,
    start_if_backlog: bool,
    dry_run: bool,
    timeout: float,
) -> dict[str, Any]:
    if solution_url:
        parsed = urllib.parse.urlsplit(solution_url.strip())
        if parsed.scheme != "https" or not parsed.netloc or parsed.username or parsed.password:
            raise LmsError("invalid_input", "--url must be an HTTPS URL without credentials.")
        solution_url = solution_url.strip()

    file_specs = _inspect_local_files(file_paths)
    before = client.get(f"/api/micro-lms/tasks/{task_id}", timeout=timeout)
    if not isinstance(before, dict):
        raise LmsError("invalid_response", f"Task {task_id} was not returned as a JSON object.")
    current_state = str(before.get("state") or "")
    if expected_state and current_state.casefold() != expected_state.casefold():
        raise LmsError(
            "state_mismatch",
            f"Task {task_id} is in state {current_state!r}, expected {expected_state!r}.",
        )
    will_start = start_if_backlog and current_state.casefold() == "backlog"
    preview_payload = {
        "solutionUrl": solution_url,
        "attachments": attachments + [{"name": s["name"], "length": s["length"], "mediaType": s["mediaType"]} for s in file_specs],
    }
    if dry_run:
        return {
            "status": "dry_run",
            "effect": "write",
            "taskId": task_id,
            "willStartFirst": will_start,
            "method": "PUT",
            "path": f"/api/micro-lms/tasks/{task_id}/submit",
            "before": _compact_task_state(before),
            "plannedPayload": preview_payload,
        }

    if will_start:
        client.mutate("PUT", f"/api/micro-lms/tasks/{task_id}/start", {}, timeout=timeout)

    uploaded = _upload_file_specs(client, file_specs, directory=f"tasks/{task_id}/solutions", timeout=timeout)
    payload = build_submit_payload(solution_url=solution_url, attachments=list(attachments) + uploaded)
    client.mutate("PUT", f"/api/micro-lms/tasks/{task_id}/submit", payload, timeout=timeout)

    after = client.get(f"/api/micro-lms/tasks/{task_id}", timeout=timeout)
    after_snap = _compact_task_state(after if isinstance(after, dict) else {})
    after_atts = {a.get("filename") for a in after_snap.get("attachments", []) if isinstance(a, dict)}
    url_ok = (solution_url is None) or (after_snap.get("solutionUrl") == solution_url)
    files_ok = all(item["filename"] in after_atts for item in uploaded)
    return {
        "status": "applied",
        "effect": "write",
        "verified": bool(url_ok and files_ok),
        "taskId": task_id,
        "before": _compact_task_state(before),
        "after": after_snap,
    }


def cmd_start_task(args: argparse.Namespace) -> dict[str, object]:
    dry_run = _require_write_gate(args)
    client = _client(args)
    timeout = _timeout_sec(args)
    before = client.get(f"/api/micro-lms/tasks/{args.task_id}", timeout=timeout)
    if not isinstance(before, dict):
        raise LmsError("invalid_response", f"Task {args.task_id} not found.")
    path = f"/api/micro-lms/tasks/{args.task_id}/start"
    if dry_run:
        return {
            "status": "dry_run",
            "effect": "write",
            "method": "PUT",
            "path": path,
            "before": _compact_task_state(before),
            "payload": {},
        }
    client.mutate("PUT", path, {}, timeout=timeout)
    after = client.get(f"/api/micro-lms/tasks/{args.task_id}", timeout=timeout)
    after_snap = _compact_task_state(after if isinstance(after, dict) else {})
    return {
        "status": "applied",
        "effect": "write",
        "verified": after_snap.get("state") != "backlog",
        "before": _compact_task_state(before),
        "after": after_snap,
    }


def cmd_submit_solution(args: argparse.Namespace) -> dict[str, object]:
    dry_run = _require_write_gate(args)
    if not args.url and not args.file:
        raise LmsError("invalid_input", "Provide --url <https-url> and/or --file <path>.")
    client = _client(args)
    return _submit_one(
        client,
        task_id=args.task_id,
        solution_url=args.url,
        attachments=[],
        file_paths=args.file or [],
        expected_state=args.expected_state,
        start_if_backlog=args.start_if_backlog,
        dry_run=dry_run,
        timeout=_timeout_sec(args),
    )


def cmd_submit_manifest(args: argparse.Namespace) -> dict[str, object]:
    dry_run = _require_write_gate(args)
    path = Path(args.manifest).expanduser()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise LmsError("invalid_manifest", f"Submission manifest not found: {path}") from exc
    except json.JSONDecodeError as exc:
        raise LmsError("invalid_manifest", f"Submission manifest is not valid JSON: {exc}") from exc

    entries = validate_submission_manifest(raw)
    client = _client(args)
    timeout = _timeout_sec(args)

    results: list[dict[str, Any]] = []
    if dry_run:
        for entry in entries:
            results.append(
                _submit_one(
                    client,
                    task_id=entry["taskId"],
                    solution_url=entry["solutionUrl"],
                    attachments=entry["attachments"],
                    file_paths=entry["files"],
                    expected_state=entry["expectedState"],
                    start_if_backlog=entry["startIfBacklog"],
                    dry_run=True,
                    timeout=timeout,
                )
            )
        return {"status": "dry_run", "effect": "write", "count": len(results), "results": results}

    succeeded = 0
    failed = 0
    for entry in entries:
        try:
            res = _submit_one(
                client,
                task_id=entry["taskId"],
                solution_url=entry["solutionUrl"],
                attachments=entry["attachments"],
                file_paths=entry["files"],
                expected_state=entry["expectedState"],
                start_if_backlog=entry["startIfBacklog"],
                dry_run=False,
                timeout=timeout,
            )
            results.append(res)
            succeeded += 1
        except LmsError as exc:
            # Never retry an ambiguous or failed batch write automatically.
            results.append({"status": "error", "taskId": entry["taskId"], "code": exc.code, "error": str(exc)})
            failed += 1
            break
    return {
        "status": "applied" if failed == 0 else "partial_failure",
        "effect": "write",
        "total": len(entries),
        "succeeded": succeeded,
        "failed": failed,
        "results": results,
    }


def cmd_prolong_deadline(args: argparse.Namespace) -> dict[str, object]:
    dry_run = _require_write_gate(args)
    client = _client(args)
    timeout = _timeout_sec(args)
    before = client.get(f"/api/micro-lms/tasks/{args.task_id}", timeout=timeout)
    me = client.get("/api/micro-lms/students/me", timeout=timeout)
    if not isinstance(before, dict):
        raise LmsError("invalid_response", f"Task {args.task_id} not found.")
    if not before.get("isLateDaysEnabled"):
        raise LmsError("invalid_state", f"Late days are not enabled for task {args.task_id}.")
    balance = me.get("lateDaysBalance") if isinstance(me, dict) else None
    if isinstance(balance, int) and args.days > balance:
        raise LmsError("invalid_input", f"Requested {args.days} late days exceeds balance ({balance}).")

    path = f"/api/micro-lms/tasks/{args.task_id}/late-days-prolong"
    payload = {"lateDays": args.days}
    if dry_run:
        return {
            "status": "dry_run",
            "effect": "write",
            "method": "PUT",
            "path": path,
            "lateDaysBalance": balance,
            "before": _compact_task_state(before),
            "payload": payload,
        }
    client.mutate("PUT", path, payload, timeout=timeout)
    after = client.get(f"/api/micro-lms/tasks/{args.task_id}", timeout=timeout)
    after_snap = _compact_task_state(after if isinstance(after, dict) else {})
    return {
        "status": "applied",
        "effect": "write",
        "verified": after_snap.get("lateDays") != before.get("lateDays") or after_snap.get("deadline") != before.get("deadline"),
        "before": _compact_task_state(before),
        "after": after_snap,
    }


def cmd_cancel_prolong(args: argparse.Namespace) -> dict[str, object]:
    dry_run = _require_write_gate(args)
    client = _client(args)
    timeout = _timeout_sec(args)
    before = client.get(f"/api/micro-lms/tasks/{args.task_id}", timeout=timeout)
    if not isinstance(before, dict):
        raise LmsError("invalid_response", f"Task {args.task_id} not found.")
    path = f"/api/micro-lms/tasks/{args.task_id}/late-days-cancel"
    if dry_run:
        return {"status": "dry_run", "effect": "write", "method": "PUT", "path": path, "before": _compact_task_state(before), "payload": {}}
    client.mutate("PUT", path, {}, timeout=timeout)
    after = client.get(f"/api/micro-lms/tasks/{args.task_id}", timeout=timeout)
    after_snap = _compact_task_state(after if isinstance(after, dict) else {})
    return {
        "status": "applied",
        "effect": "write",
        "verified": after_snap.get("lateDays") in {None, 0},
        "before": _compact_task_state(before),
        "after": after_snap,
    }


def cmd_add_comment(args: argparse.Namespace) -> dict[str, object]:
    dry_run = _require_write_gate(args)
    file_specs = _inspect_local_files(args.file or [])
    if not (args.text and args.text.strip()) and not file_specs:
        raise LmsError("invalid_input", "Provide --text and/or --file.")

    client = _client(args)
    timeout = _timeout_sec(args)
    task = client.get(f"/api/micro-lms/tasks/{args.task_id}", timeout=timeout)
    if not isinstance(task, dict):
        raise LmsError("invalid_response", f"Task {args.task_id} not found.")

    path = f"/api/micro-lms/tasks/{args.task_id}/comments"
    if dry_run:
        return {
            "status": "dry_run",
            "effect": "write",
            "method": "POST",
            "path": path,
            "task": _compact_task_state(task),
            "plannedPayload": {
                "content": (args.text or "").strip(),
                "attachments": [{"name": s["name"], "length": s["length"], "mediaType": s["mediaType"]} for s in file_specs],
            },
        }

    uploaded: list[dict[str, Any]] = []
    if file_specs:
        upload_dir = f"tasks/{args.task_id}/comments/{uuid.uuid4()}"
        uploaded = _upload_file_specs(client, file_specs, directory=upload_dir, timeout=timeout)

    payload = build_comment_payload(args.text or "", attachments=uploaded)
    created = client.mutate("POST", path, payload, timeout=timeout)
    comments = client.get(path, timeout=timeout)
    comment_list = comments if isinstance(comments, list) else []
    created_id = created.get("id") if isinstance(created, dict) else None
    found = next((c for c in comment_list if isinstance(c, dict) and (created_id is None or c.get("id") == created_id)), None)
    return {
        "status": "applied",
        "effect": "write",
        "verified": found is not None,
        "comment": comment_summary(found or created),
    }


def cmd_edit_comment(args: argparse.Namespace) -> dict[str, object]:
    dry_run = _require_write_gate(args)
    text = args.text.strip()
    if not text:
        raise LmsError("invalid_input", "--text must not be empty.")
    client = _client(args)
    timeout = _timeout_sec(args)
    comments = client.get(f"/api/micro-lms/tasks/{args.task_id}/comments", timeout=timeout)
    existing = next(
        (c for c in (comments if isinstance(comments, list) else []) if isinstance(c, dict) and str(c.get("id")) == str(args.comment_id)),
        None,
    )
    if existing is None:
        raise LmsError("not_found", f"Comment {args.comment_id} was not found on task {args.task_id}.")
    path = f"/api/micro-lms/comments/{args.comment_id}"
    payload = {"content": text}
    if dry_run:
        return {
            "status": "dry_run",
            "effect": "write",
            "method": "PUT",
            "path": path,
            "before": comment_summary(existing),
            "payload": payload,
        }
    client.mutate("PUT", path, payload, timeout=timeout)
    after_list = client.get(f"/api/micro-lms/tasks/{args.task_id}/comments", timeout=timeout)
    after = next(
        (c for c in (after_list if isinstance(after_list, list) else []) if isinstance(c, dict) and str(c.get("id")) == str(args.comment_id)),
        None,
    )
    return {
        "status": "applied",
        "effect": "write",
        "verified": isinstance(after, dict) and after.get("content") == text,
        "before": comment_summary(existing),
        "after": comment_summary(after),
    }


def cmd_delete_comment(args: argparse.Namespace) -> dict[str, object]:
    dry_run = _require_write_gate(args, destructive=True)
    client = _client(args)
    timeout = _timeout_sec(args)
    comments = client.get(f"/api/micro-lms/tasks/{args.task_id}/comments", timeout=timeout)
    existing = next(
        (c for c in (comments if isinstance(comments, list) else []) if isinstance(c, dict) and str(c.get("id")) == str(args.comment_id)),
        None,
    )
    if existing is None:
        raise LmsError("not_found", f"Comment {args.comment_id} was not found on task {args.task_id}.")
    path = f"/api/micro-lms/comments/{args.comment_id}"
    if dry_run:
        return {
            "status": "dry_run",
            "effect": "destructive",
            "method": "DELETE",
            "path": path,
            "target": comment_summary(existing),
        }
    client.mutate("DELETE", path, timeout=timeout)
    after_list = client.get(f"/api/micro-lms/tasks/{args.task_id}/comments", timeout=timeout)
    after = next(
        (c for c in (after_list if isinstance(after_list, list) else []) if isinstance(c, dict) and str(c.get("id")) == str(args.comment_id)),
        None,
    )
    verified = after is None or bool(after.get("deletedAt"))
    return {
        "status": "applied",
        "effect": "destructive",
        "verified": verified,
        "before": comment_summary(existing),
        "after": comment_summary(after) if after else None,
    }


def cmd_evaluate_task(args: argparse.Namespace) -> dict[str, object]:
    dry_run = _require_write_gate(args)
    client = _client(args)
    timeout = _timeout_sec(args)
    before = client.get(f"/api/micro-lms/tasks/{args.task_id}", timeout=timeout)
    if not isinstance(before, dict):
        raise LmsError("invalid_response", f"Task {args.task_id} not found.")
    if args.expected_state and str(before.get("state") or "").casefold() != args.expected_state.casefold():
        raise LmsError("state_mismatch", f"Task {args.task_id} is {before.get('state')!r}, expected {args.expected_state!r}.")
    exercise = before.get("exercise") if isinstance(before.get("exercise"), dict) else {}
    max_score = exercise.get("maxScore")
    validate_score_bounds(args.score, float(max_score) if max_score is not None else None, extra_score=args.extra_score)
    if before.get("isSkillLevelEnabled") and not args.skill_level:
        raise LmsError("invalid_input", "Task has skill levels enabled; pass --skill-level.")

    path = f"/api/micro-lms/tasks/{args.task_id}/evaluate"
    payload = build_evaluate_payload(args.score, skill_level=args.skill_level, extra_score=args.extra_score)
    if dry_run:
        return {
            "status": "dry_run",
            "effect": "write",
            "method": "PUT",
            "path": path,
            "before": _compact_task_state(before),
            "payload": payload,
        }
    client.mutate("PUT", path, payload, timeout=timeout)
    after = client.get(f"/api/micro-lms/tasks/{args.task_id}", timeout=timeout)
    after_snap = _compact_task_state(after if isinstance(after, dict) else {})
    return {
        "status": "applied",
        "effect": "write",
        "verified": after_snap.get("score") == args.score and after_snap.get("state") == "evaluated",
        "before": _compact_task_state(before),
        "after": after_snap,
    }


def cmd_reject_task(args: argparse.Namespace) -> dict[str, object]:
    dry_run = _require_write_gate(args)
    client = _client(args)
    timeout = _timeout_sec(args)
    before = client.get(f"/api/micro-lms/tasks/{args.task_id}", timeout=timeout)
    if not isinstance(before, dict):
        raise LmsError("invalid_response", f"Task {args.task_id} not found.")
    if args.expected_state and str(before.get("state") or "").casefold() != args.expected_state.casefold():
        raise LmsError("state_mismatch", f"Task {args.task_id} is {before.get('state')!r}, expected {args.expected_state!r}.")
    exercise = before.get("exercise") if isinstance(before.get("exercise"), dict) else {}
    max_score = exercise.get("maxScore")
    validate_score_bounds(args.score, float(max_score) if max_score is not None else None)
    payload = build_reject_payload(args.score, args.deadline, skill_level=args.skill_level)

    path = f"/api/micro-lms/tasks/{args.task_id}/reject"
    if dry_run:
        return {
            "status": "dry_run",
            "effect": "write",
            "method": "PUT",
            "path": path,
            "before": _compact_task_state(before),
            "payload": payload,
        }
    client.mutate("PUT", path, payload, timeout=timeout)
    after = client.get(f"/api/micro-lms/tasks/{args.task_id}", timeout=timeout)
    after_snap = _compact_task_state(after if isinstance(after, dict) else {})
    return {
        "status": "applied",
        "effect": "write",
        "verified": after_snap.get("state") == "reworking",
        "before": _compact_task_state(before),
        "after": after_snap,
    }


# --- CLI Setup ---


def positive_int(value: str) -> int:
    parsed = int(value)
    if parsed <= 0:
        raise argparse.ArgumentTypeError("must be greater than zero")
    return parsed


def non_negative_int(value: str) -> int:
    parsed = int(value)
    if parsed < 0:
        raise argparse.ArgumentTypeError("must be zero or greater")
    return parsed


def add_common(parser: argparse.ArgumentParser, *, browser: bool = False, default_headless: bool = True) -> None:
    parser.add_argument("--storage-state", help="Override storage-state JSON path.")
    parser.add_argument("--cdp-url", help="Opt-in loopback CDP endpoint (e.g. http://127.0.0.1:9223).")
    parser.add_argument("--timeout", type=positive_int, default=30000, help="Request/browser timeout in ms.")
    parser.add_argument("--pretty", action="store_true", help="Pretty-print JSON output.")
    if browser:
        parser.add_argument("--url", default=DEFAULT_URL)
        mode = parser.add_mutually_exclusive_group()
        mode.add_argument("--headless", dest="headless", action="store_true")
        mode.add_argument("--headed", dest="headless", action="store_false")
        parser.set_defaults(headless=default_headless)


def add_write_flags(parser: argparse.ArgumentParser, *, destructive: bool = False) -> None:
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--dry-run", action="store_true", help="Run preflight checks and print planned mutation without executing.")
    if destructive:
        group.add_argument("--confirm-destructive", action="store_true", help="Execute once after exact target confirmation.")
    else:
        group.add_argument("--confirm-write", action="store_true", help="Execute once after explicit user authorization.")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Central University LMS CLI helper")
    sub = parser.add_subparsers(dest="command", required=True)

    # Session & diagnostics
    add_common(sub.add_parser("login"), browser=True, default_headless=False)
    add_common(sub.add_parser("sync-session"))
    add_common(sub.add_parser("session-check"))
    add_common(sub.add_parser("me"))

    health_p = sub.add_parser("api-health")
    add_common(health_p)
    health_p.add_argument("course_id")
    health_p.add_argument("longread_id")
    health_p.add_argument("--exercise-id")

    # Student reads
    courses_p = sub.add_parser("list-courses")
    add_common(courses_p)
    courses_p.add_argument("--state", choices=["published", "archived", "all"], default="published")
    courses_p.add_argument("--category")
    courses_p.add_argument("--limit", type=positive_int)
    courses_p.add_argument("--offset", type=non_negative_int, default=0)
    courses_p.add_argument("--raw", action="store_true")

    overview_p = sub.add_parser("course-overview")
    add_common(overview_p)
    overview_p.add_argument("course_id")
    overview_p.add_argument("--raw", action="store_true")

    progress_p = sub.add_parser("course-progress")
    add_common(progress_p)
    progress_p.add_argument("course_id")
    progress_p.add_argument("--tasks", action="store_true")

    perf_p = sub.add_parser("performance")
    add_common(perf_p)
    perf_p.add_argument("--course-id")
    perf_p.add_argument("--archived", action="store_true")
    perf_p.add_argument("--limit", type=positive_int, default=50)

    tasks_p = sub.add_parser("my-tasks")
    add_common(tasks_p)
    tasks_p.add_argument("--state", action="append")
    tasks_p.add_argument("--pending", action="store_true")
    tasks_p.add_argument("--course-id")
    tasks_p.add_argument("--include-archived", action="store_true")
    tasks_p.add_argument("--sort", default="deadline")
    tasks_p.add_argument("--sort-direction", choices=["1", "-1"], default="1")
    tasks_p.add_argument("--limit", type=positive_int, default=50)

    deadlines_p = sub.add_parser("deadlines")
    add_common(deadlines_p)
    deadlines_p.add_argument("--limit", type=positive_int, default=50)
    deadlines_p.add_argument("--course-id")
    deadlines_p.add_argument("--pending", action="store_true")
    deadlines_p.add_argument("--include-past", action="store_true")
    deadlines_p.add_argument("--include-archived", action="store_true")
    deadlines_p.add_argument("--from-overview", action="store_true")

    details_p = sub.add_parser("task-details")
    add_common(details_p)
    details_p.add_argument("longread_id", nargs="?")
    details_p.add_argument("--task-id")
    details_p.add_argument("--exercise-id")
    details_p.add_argument("--reviewer", action="store_true")
    details_p.add_argument("--events-limit", type=positive_int, default=50)
    details_p.add_argument("--comments-limit", type=positive_int, default=50)

    dl_p = sub.add_parser("download-attachment")
    add_common(dl_p)
    dl_p.add_argument("--task-id")
    dl_p.add_argument("--filename")
    dl_p.add_argument("--version")
    dl_p.add_argument("--scope", choices=["exercise", "solution", "comment", "all"], default="exercise")
    dl_p.add_argument("--output", required=True)
    dl_p.add_argument("--limit", type=positive_int, default=20)

    tt_p = sub.add_parser("timetable")
    add_common(tt_p)
    tt_p.add_argument("--course-id")
    tt_p.add_argument("--limit", type=positive_int, default=50)

    att_p = sub.add_parser("attendance")
    add_common(att_p)
    att_p.add_argument("--course-id")
    att_p.add_argument("--archived", action="store_true")
    att_p.add_argument("--limit", type=positive_int, default=50)

    export_p = sub.add_parser("export-pending")
    add_common(export_p)
    export_p.add_argument("--limit", type=positive_int, default=100)
    export_p.add_argument("--course-id")
    export_p.add_argument("--include-archived", action="store_true")
    export_p.add_argument("--output", help="Write a private 0600 JSON manifest instead of stdout.")

    val_p = sub.add_parser("validate-submissions")
    val_p.add_argument("manifest")
    val_p.add_argument("--pretty", action="store_true")

    # Reviewer reads
    mc_p = sub.add_parser("managed-courses")
    add_common(mc_p)
    mc_p.add_argument("--state", action="append")
    mc_p.add_argument("--slim", action="store_true")
    mc_p.add_argument("--limit", type=positive_int, default=50)
    mc_p.add_argument("--offset", type=non_negative_int, default=0)

    rq_p = sub.add_parser("review-queue")
    add_common(rq_p)
    rq_p.add_argument("--url", default=DEFAULT_REVIEW_QUEUE_URL)
    rq_p.add_argument("--page", type=non_negative_int)
    rq_p.add_argument("--limit", type=positive_int)
    rq_p.add_argument("--sort-property")
    rq_p.add_argument("--sort-direction", choices=["1", "-1"])
    rq_p.add_argument("--course-id")
    rq_p.add_argument("--exercise-id")
    rq_p.add_argument("--student-id")
    rq_p.add_argument("--state", action="append")

    # Guarded writes
    start_p = sub.add_parser("start-task")
    add_common(start_p)
    start_p.add_argument("task_id")
    add_write_flags(start_p)

    sub_p = sub.add_parser("submit-solution")
    add_common(sub_p)
    sub_p.add_argument("task_id")
    sub_p.add_argument("--url")
    sub_p.add_argument("--file", action="append")
    sub_p.add_argument("--expected-state")
    sub_p.add_argument("--start-if-backlog", action="store_true")
    add_write_flags(sub_p)

    subm_p = sub.add_parser("submit-manifest")
    add_common(subm_p)
    subm_p.add_argument("manifest")
    add_write_flags(subm_p)

    prolong_p = sub.add_parser("prolong-deadline")
    add_common(prolong_p)
    prolong_p.add_argument("task_id")
    prolong_p.add_argument("--days", type=positive_int, required=True)
    add_write_flags(prolong_p)

    cprolong_p = sub.add_parser("cancel-prolong")
    add_common(cprolong_p)
    cprolong_p.add_argument("task_id")
    add_write_flags(cprolong_p)

    addc_p = sub.add_parser("add-comment")
    add_common(addc_p)
    addc_p.add_argument("task_id")
    addc_p.add_argument("--text")
    addc_p.add_argument("--file", action="append")
    add_write_flags(addc_p)

    editc_p = sub.add_parser("edit-comment")
    add_common(editc_p)
    editc_p.add_argument("comment_id")
    editc_p.add_argument("--task-id", required=True)
    editc_p.add_argument("--text", required=True)
    add_write_flags(editc_p)

    delc_p = sub.add_parser("delete-comment")
    add_common(delc_p)
    delc_p.add_argument("comment_id")
    delc_p.add_argument("--task-id", required=True)
    add_write_flags(delc_p, destructive=True)

    eval_p = sub.add_parser("evaluate-task")
    add_common(eval_p)
    eval_p.add_argument("task_id")
    eval_p.add_argument("--score", type=float, required=True)
    eval_p.add_argument("--extra-score", type=float)
    eval_p.add_argument("--skill-level")
    eval_p.add_argument("--expected-state")
    add_write_flags(eval_p)

    rej_p = sub.add_parser("reject-task")
    add_common(rej_p)
    rej_p.add_argument("task_id")
    rej_p.add_argument("--score", type=float, required=True)
    rej_p.add_argument("--deadline", required=True, help="ISO 8601 deadline with timezone.")
    rej_p.add_argument("--skill-level")
    rej_p.add_argument("--expected-state")
    add_write_flags(rej_p)

    # Browser DOM / discovery fallbacks
    add_common(sub.add_parser("snapshot"), browser=True)
    ddom_p = sub.add_parser("deadlines-dom")
    add_common(ddom_p, browser=True)
    ddom_p.add_argument("--limit", type=positive_int, default=50)

    disc_p = sub.add_parser("discover-api")
    add_common(disc_p, browser=True, default_headless=False)
    disc_p.add_argument("--seconds", type=positive_int, default=20)
    disc_p.add_argument("--limit", type=positive_int, default=100)

    obs_p = sub.add_parser("observe-action")
    add_common(obs_p, browser=True, default_headless=False)
    obs_p.add_argument("--seconds", type=positive_int, default=60)
    obs_p.add_argument("--limit", type=positive_int, default=20)
    obs_p.add_argument("--output")
    obs_p.add_argument("--confirm-write-observation", action="store_true")

    return parser


def _dispatch(args: argparse.Namespace) -> dict[str, object]:
    browser_commands = {"login", "snapshot", "deadlines-dom", "discover-api", "observe-action"}
    if args.command in browser_commands:
        import _lms_browser

        return getattr(_lms_browser, args.command.replace("-", "_"))(args)

    handlers = {
        "sync-session": cmd_sync_session,
        "session-check": cmd_session_check,
        "me": cmd_me,
        "api-health": cmd_api_health,
        "list-courses": cmd_list_courses,
        "course-overview": cmd_course_overview,
        "course-progress": cmd_course_progress,
        "performance": cmd_performance,
        "my-tasks": cmd_my_tasks,
        "deadlines": cmd_deadlines,
        "task-details": cmd_task_details,
        "download-attachment": cmd_download_attachment,
        "timetable": cmd_timetable,
        "attendance": cmd_attendance,
        "export-pending": cmd_export_pending,
        "validate-submissions": cmd_validate_submissions,
        "managed-courses": cmd_managed_courses,
        "review-queue": cmd_review_queue,
        "start-task": cmd_start_task,
        "submit-solution": cmd_submit_solution,
        "submit-manifest": cmd_submit_manifest,
        "prolong-deadline": cmd_prolong_deadline,
        "cancel-prolong": cmd_cancel_prolong,
        "add-comment": cmd_add_comment,
        "edit-comment": cmd_edit_comment,
        "delete-comment": cmd_delete_comment,
        "evaluate-task": cmd_evaluate_task,
        "reject-task": cmd_reject_task,
    }
    return handlers[args.command](args)


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    try:
        result = _dispatch(args)
        print_json(result, pretty=bool(getattr(args, "pretty", False)))
        return 0
    except LmsError as exc:
        print_json({"error": str(exc), "code": exc.code}, pretty=bool(getattr(args, "pretty", False)), stream=sys.stderr)
        return 1
    except Exception as exc:
        print_json({"error": str(exc), "code": "unexpected_error"}, pretty=bool(getattr(args, "pretty", False)), stream=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
