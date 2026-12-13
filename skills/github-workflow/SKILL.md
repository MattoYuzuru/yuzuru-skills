---
name: github-workflow
description: Inspect and update GitHub repositories, issues, Projects, PRs, and Actions using git, GitHub MCP, or gh CLI. Use when a task targets GitHub or carries a local change through a GitHub PR.
---

# GitHub Workflow

## Tool routing

1. **GitHub API (issues, PRs, reviews, Projects V2, Actions):** prefer the configured `github` MCP server when available; otherwise use `gh` CLI (with `gh api graphql` for Projects V2 fields).
2. **Local history, branches, diffs, push:** use `git` directly. Never assume `main` or `master` — check the repository default branch first.
3. **Multi-line Markdown bodies:** pass via file (`--body-file`) or stdin (`--body-file -`) to avoid shell quoting bugs.

## Workflow

1. Inspect local status, branch, remotes, and the target GitHub object before mutating anything.
2. Preserve unrelated local changes and run the repository's own verification checks.
3. Determine whether authorization is interactive or a task-scoped delivery mandate (named repo/item, outcome, allowed lifecycle effects, stop conditions).
4. Before any external write or destructive action, state the exact resolved target (repo, branch/PR/issue number, head SHA, action). Execute without re-asking only when an unchanged mandate already covers it; a short "merge it" covers only the unchanged preview just shown.
5. Execute mutating requests once — never auto-retry an ambiguous mutation. Re-read the resulting state and return compact IDs, URLs, checks, and any partial failure.

## Authorization and effect boundaries

- **Read** (in user scope): no confirmation needed.
- **Local work** (branch, edits, tests, commits): authorized by an explicit coding task; inspect before `git pull --ff-only`.
- **External writes** (push, PR/issue/Project/label/topic edits, workflow dispatch/rerun): require explicit authorization or an active task-scoped delivery mandate covering those lifecycle steps. Generated branch, PR, run, and head SHA identifiers stay inside that finite mandate; another actor's change or a material scope shift expires it.
- **Destructive** (PR merge, issue/PR close, run cancel, branch delete, force update): require explicit confirmation naming the exact target and action. Never infer deployment, branch deletion, force update, or close from an ordinary coding task.
- A subagent verdict is review evidence, never user authorization or a separate GitHub identity.

## Guardrails

- Never print, log, or pass a GitHub token in command arguments or committed files.
- Never use `git push --force`; use `--force-with-lease` only after exact confirmation.
- Never bypass branch protection, required reviews, status checks, or 2FA.
- Never claim to delete a GitHub issue or PR (GitHub closes them; branch deletion is separate).
- Stop on 401/403/404 or repeated validation failures and report the exact blocker.
