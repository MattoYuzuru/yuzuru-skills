---
name: central-university-lms
description: Inspect, export, and update Central University LMS courses, tasks, grades, schedules, attendance, and review queues at my.centraluniversity.ru. Use when working with the user's authenticated LMS account; exclude public university web pages and generic LMS design.
---

# Central University LMS

## Overview

Operate the user's LMS via a zero-dependency Python 3.10+ stdlib HTTPS client in `scripts/lms.py`
with compact JSON output by default (`--pretty` for indented output). Resolve the installed skill
directory first and run commands from it.

Playwright is optional and required only for interactive `login` or DOM/traffic fallbacks.

## Routing

| Intent | Read | Run | Effect |
|---|---|---|---|
| Set up auth, CDP sync, or TLS CA | `references/environment.md` | `session-check`, `sync-session`, `login` | read / local setup |
| Courses, tasks, deadlines, grades, schedule, attendance | `references/discovery.md` | `list-courses`, `my-tasks`, `deadlines`, `performance`, `timetable`, `attendance`, `me` | read |
| Inspect one task or download attachments | `references/discovery.md` | `task-details`, `download-attachment`, `course-overview`, `course-progress` | read / local write |
| Inspect reviewer queue or managed courses | `references/discovery.md` | `managed-courses`, `review-queue` | read |
| Export pending work or validate manifest | `references/submissions.md` | `export-pending`, `validate-submissions` | read / local write |
| Start/submit HW, prolong deadline, comment, grade/reject | `references/submissions.md` | `start-task`, `submit-solution`, `submit-manifest`, `prolong-deadline`, `cancel-prolong`, `add-comment`, `edit-comment`, `evaluate-task`, `reject-task` | write |
| Delete a task comment | `references/submissions.md` | `delete-comment` | destructive |
| Diagnose API or DOM changes | `references/discovery.md` | `api-health`, `discover-api`, `observe-action`, `snapshot`, `deadlines-dom` | read / diagnostic |

Read only the selected row's reference.

## Authentication

All API reads, downloads, and writes run directly with `python3` using a local `storage-state.json`
outside any repository, or an opt-in loopback Chrome DevTools session (`--cdp-url` or
`CENTRAL_UNIVERSITY_LMS_CDP_URL`):

```bash
python3 scripts/lms.py session-check
# Import cookies from an already logged-in local Chrome DevTools session:
python3 scripts/lms.py sync-session --cdp-url http://127.0.0.1:<port>
# Or bootstrap optional Playwright once for headed browser login:
python3 scripts/bootstrap.py
<venv-python> scripts/lms.py login
```

Never establish or refresh a session headlessly or bypass SSO, 2FA, or CAPTCHA. On `reauth_required`,
ask the user to re-authenticate via `login` or refresh their browser session and run `sync-session`.

## Read Workflow

```bash
python3 scripts/lms.py me
python3 scripts/lms.py list-courses --state published
python3 scripts/lms.py my-tasks --pending --limit 30
python3 scripts/lms.py deadlines --pending --limit 20
python3 scripts/lms.py performance
python3 scripts/lms.py course-progress <course_id> --tasks
python3 scripts/lms.py task-details --task-id <task_id>
python3 scripts/lms.py download-attachment --task-id <task_id> --scope exercise --output ./attachments
python3 scripts/lms.py timetable
python3 scripts/lms.py attendance
python3 scripts/lms.py review-queue --url 'https://my.centraluniversity.ru/learn/tasks/students-tasks?pageNumber=0&pageSize=10'
```

`task-details` accepts either `--task-id <id>` or `<longread_id> [--exercise-id <id>]`.
`review-queue` derives `reviewer` from `/api/micro-lms/students/me` and ignores any `reviewer`
query parameter in pasted URLs.

## Homework Sync And Write Workflow

Export unfinished homework (`backlog`, `inProgress`, `reworking`) to a private `0600` JSON file:

```bash
python3 scripts/lms.py export-pending --output pending-homework.json
python3 scripts/lms.py validate-submissions completed-homework.json
```

Preview every mutation first with `--dry-run` (runs preflight GET without changing LMS state),
then execute once after explicit user authorization with `--confirm-write` (or
`--confirm-destructive` for `delete-comment`):

```bash
python3 scripts/lms.py submit-solution <task_id> --url 'https://...' --dry-run
python3 scripts/lms.py submit-solution <task_id> --url 'https://...' --confirm-write
python3 scripts/lms.py submit-manifest completed-homework.json --dry-run
python3 scripts/lms.py submit-manifest completed-homework.json --confirm-write
python3 scripts/lms.py add-comment <task_id> --text "Ready for review" --confirm-write
python3 scripts/lms.py prolong-deadline <task_id> --days 2 --confirm-write
python3 scripts/lms.py evaluate-task <task_id> --score 10 --confirm-write
python3 scripts/lms.py reject-task <task_id> --score 4 --deadline '2026-12-20T20:59:00+00:00' --confirm-write
python3 scripts/lms.py delete-comment <comment_id> --task-id <task_id> --confirm-destructive
```

All mutations run once with no automatic retry and perform a post-write GET verification.

## Guardrails

- Access only the user's own authenticated LMS account with consent.
- Keep storage state, pending exports, observations, and manifests outside repositories (`0600`).
- Never print cookies, auth headers, or student PII (`/api/student-hub/students/me`, email, INN, SNILS, phone).
- Restrict API calls strictly to `https://my.centraluniversity.ru/api/` with cross-origin redirects blocked; download/upload presigned object-storage URLs without sending LMS cookies.
- Never execute writes without `--dry-run` preview and explicit user authorization (`--confirm-write` / `--confirm-destructive`). After an ambiguous timeout/5xx, read task state rather than retrying.

## Output

Report compact course/task titles, ISO 8601 deadlines, status, scores, direct task URLs, attachment
filenames, and `truncated` / `totalCount` / `verified` flags. Mark DOM fallback results as inferred.
