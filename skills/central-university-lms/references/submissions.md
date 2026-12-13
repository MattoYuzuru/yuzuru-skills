# Homework Manifests And Verified Writes

Read this reference when exporting pending homework, submitting solutions, commenting, using late days, or grading/rejecting student tasks.

## Pending Export (`export-pending`)

Queries `/api/micro-lms/tasks/student` for `backlog`, `inProgress`, and `reworking` tasks (active courses by default; pass `--include-archived` for archived courses), enriches each with `/api/micro-lms/tasks/{id}`, and emits schema version `1` containing `taskId`, `exerciseId`, `longreadId`, `course`, `theme`, `title`, `type`, `taskUrl`, `condition` (`text`, `links`, `attachments`), `deadline`, `currentState`, `isLateDaysEnabled`, `lateDays`, `solution`, and `snapshot`.

## Completed Submission Manifest (`validate-submissions` / `submit-manifest`)

```json
{
  "schemaVersion": 1,
  "submissions": [
    {
      "taskId": "<task-id-from-export>",
      "solutionUrl": "https://github.com/user/repo",
      "files": ["/optional/local/archive.zip"],
      "expectedState": "inProgress",
      "startIfBacklog": false
    }
  ]
}
```

- `taskId` must be unique; capped at 200 entries.
- `solutionUrl` must be `https://` with no embedded credentials (optional only if `files` or `attachments` is non-empty).
- `validate-submissions` checks schema and local files offline without calling LMS.

## Verified Write Contracts

Every write command enforces `--dry-run` (preflight GET + plan preview) or `--confirm-write` (`--confirm-destructive` for `delete-comment`), executes once without retry, and runs a post-write GET check:

| Command | Method & Endpoint | Payload Shape |
|---|---|---|
| `start-task` | `PUT /api/micro-lms/tasks/{id}/start` | `{}` |
| `submit-solution` / `submit-manifest` | `GET /content/upload-link` -> presigned `PUT` -> `PUT /tasks/{id}/submit` | `{"solutionUrl": "...", "attachments": [...]}` |
| `prolong-deadline` | `PUT /api/micro-lms/tasks/{id}/late-days-prolong` | `{"lateDays": <int>}` |
| `cancel-prolong` | `PUT /api/micro-lms/tasks/{id}/late-days-cancel` | `{}` |
| `add-comment` | `POST /api/micro-lms/tasks/{id}/comments` | `{"content": "...", "path": null, "attachments": [...]}` |
| `edit-comment` | `PUT /api/micro-lms/comments/{commentId}` | `{"content": "..."}` |
| `delete-comment` | `DELETE /api/micro-lms/comments/{commentId}` | — (`destructive`) |
| `evaluate-task` | `PUT /api/micro-lms/tasks/{id}/evaluate` | `{"score": <num>, "scoreSkillLevel": null, "extraScore": null}` |
| `reject-task` | `PUT /api/micro-lms/tasks/{id}/reject` | `{"deadline": "<ISO-8601>", "score": <num>, "scoreSkillLevel": null}` |

File upload flow (`--file`): `GET /api/micro-lms/content/upload-link?directory=tasks/{id}/solutions&filename=...&contentType=...` returns `{url, filename, version}`; upload bytes to the presigned `url` without LMS cookies using `Content-Type`, `Content-Disposition`, and `x-amz-meta-version`.
