---
name: gitlab-workflow
description: Inspect GitLab projects, merge requests, discussions, and pipelines through REST. Use when a task targets GitLab, including authorized branch, MR, or discussion updates.
---

# GitLab Workflow

Use `scripts/gitlab_api.py` (from this installed skill directory) for all GitLab REST calls so PATs stay out of prompts and logs. Run `python3 -B scripts/gitlab_api.py --help` or `<subcommand> --help` for full flags.

## Auth and target

- Token lookup order: `GITLAB_TOKEN`, `GITLAB_PAT`, `~/.gitlab_token` (narrowest required scope; `api` for full MR writes).
- Default host: `https://gitlab.com`; override with exact HTTPS `GITLAB_HOST`. Cross-origin redirects are rejected to protect the PAT.
- Pass projects as namespace paths (`group/subgroup/repo`); the helper URL-encodes them.

## Subcommands

- **Read (`effect: read`):** `auth-check`, `repo-info`, `tree`, `file-raw`, `file-outline`, `commit-list`, `commit-read`, `mr-list`, `mr-read`, `mr-comments`, `mr-diff`, `pipeline-list`, `pipeline-jobs`, `job-trace`, `code-search`. (`file-raw` and `job-trace` are bounded by default and report `truncated`.)
- **Write (`--dry-run` then `--confirm-write`):** `fork-create`, `mr-create`, `mr-note-create`, `mr-discussion-reply`.
- **Destructive (`--dry-run` then `--confirm-destructive`):** `mr-discussion-resolve [--unresolve]`.

## MR comments and fork delivery

- **Comments/threads are immediately public:** run `mr-note-create`, `mr-discussion-reply`, or `mr-discussion-resolve` only when the user explicitly asked for that action — never post or resolve proactively during a review.
- **Fork delivery workflow:** inspect default branch -> `fork-create` -> local clone/branch -> match repo commit style (`git log --oneline -n 10`) -> test, commit, push to fork -> `mr-create` targeting upstream. Never add `Co-Authored-By: Claude/Codex` or AI-attribution trailers.

## Guardrails

- Preview mutations with `--dry-run` and execute once; the helper never auto-retries writes.
- Do not push directly to upstream, force-push, delete branches, close/approve MRs, or create repositories without explicit confirmation naming the exact target and action.
- Treat 401/403/404 as access/token blockers; never print tokens or store them in repositories.
