# Central University LMS API And Discovery

Read this reference before adding endpoints or diagnosing LMS frontend/API changes.

## Verified Read Endpoints

All endpoints run over HTTPS against `https://my.centraluniversity.ru` with saved session cookies and strict redirect blocking.

| Endpoint | Purpose | Notes |
|---|---|---|
| `GET /api/micro-lms/students/me` | Authenticated student/reviewer id, study level, `lateDaysBalance` | Omit `lastName`/`firstName`/`universityEmail`/`timeAccount` from outputs |
| `GET /api/micro-lms/courses/student?limit=&offset=&state=` | Student courses (`published`, `archived`) | Returns `items[]` and `paging.totalCount` |
| `GET /api/micro-lms/courses/{id}/overview` | Themes -> longreads -> exercises | Stripped to compact structure by default (`--raw` for full JSON) |
| `GET /api/micro-lms/courses/{id}/exercises` | Flat course exercise list with theme/longread ids | Fast alternative to walking themes |
| `GET /api/micro-lms/courses/{id}/student/progress` | Earned, remaining, and max course score | Combined with activities performance in `course-progress` |
| `GET /api/micro-lms/courses/{id}/activities-performance` | Activity weights, averages, totals, blocker flags | Used by `course-progress` and `performance` |
| `GET /api/micro-lms/courses/{id}/student-performance` | Per-task scores, normalized scores, blockers | Use `performance --course-id <id>` |
| `GET /api/micro-lms/performance/student?isArchived=` | Transcript ("Ведомости") across semesters/courses | Includes `semesterNumber`, `total`, `blockerScore`, blocker flags |
| `GET /api/micro-lms/tasks/student` | All student tasks across courses | Supports repeatable `state`, `sortProperty=deadline`, `sortDirection=1`; includes `course.isArchived` |
| `GET /api/micro-lms/longreads/{id}/materials?limit=10000` | Material and `taskId` mapping inside a longread | Used when resolving from a longread URL |
| `GET /api/micro-lms/tasks/{id}` | Full task, `exercise.attachments`, `solution`, scores | Redact embedded `student` PII before reporting |
| `GET /api/micro-lms/tasks/{id}/events` | Task status/deadline/score history | Omit student PII in `taskCreated` payloads |
| `GET /api/micro-lms/tasks/{id}/comments` | Task comments and attachments | Author lives in `sender.name`; omit `sender.email`/`id` |
| `GET /api/micro-lms/content/download-link?filename=&version=` | Presigned download URL for exercise/solution/comment attachments | Fetch presigned target without LMS cookies |
| `GET /api/micro-lms/students/me/timetables` | Course timetable (`Мои пары`) | Event types, schedule, format, location, hosts |
| `GET /api/micro-lms/attendance/learn/courses?isArchived=` | Attendance summary (`Посещаемость`); `/{courseId}` for one course | — |
| `GET /api/micro-lms/courses?offset=&limit=&state=` | Managed/taught courses (`draft`, `published`) | Also `/api/micro-lms/courses/slim` |
| `GET /api/micro-lms/tasks?offset=&limit=&reviewer=&...` | Reviewer grading queue | UI URLs use **0-based** `pageNumber=0`; derive `reviewer` from `/students/me` |
| `GET /api/notification-hub/notifications/in-app/stats` | Unread notification category flags | Optional summary in `me` |

Do not print or log `GET /api/student-hub/students/me` (contains INN, SNILS, phone, personal data).

## Task States

Observed student task states in `my.centraluniversity.ru`:
- Pending action: `backlog`, `inProgress`, `reworking` (returned for revision — stays unfinished even when prior `submitAt`/`evaluateAt` exist).
- Completed/non-pending: `submitted`, `review`, `evaluated`, `failed`, `completed`, `graded`, `passed`.

## DOM Fallback

Only use Playwright commands (`discover-api`, `observe-action`, `snapshot`, `deadlines-dom`) after an API route returns unexpected errors or 404s. Mark DOM-extracted data as inferred.
