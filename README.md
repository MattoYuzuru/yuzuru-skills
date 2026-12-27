# Yuzuru Engineering Extensions

Yuzuru is a cross-agent extension monorepo for Codex, Claude Code, DeepSeek Harness, and Antigravity. It ships portable standalone
Agent Skills, three compact hook-backed plugins, thin vendor adapters, deterministic
helpers, repository marketplaces, schemas, hooks, eval contracts, and a safe local CLI.

Canonical behavior lives in each skill package. Claude agents and hooks, Codex UI metadata, dual
manifests, and marketplaces adapt that behavior without maintaining independent prompt copies.

## Quickstart

```bash
git clone https://github.com/MattoYuzuru/yuzuru-skills.git
cd yuzuru-skills
./install.sh

yuzuru list
yuzuru skill install search-workflow
yuzuru marketplace add --agent codex
yuzuru marketplace add --agent claude
yuzuru plugin install harness-engineering --agent codex
yuzuru plugin install harness-engineering --agent claude

# DeepSeek Harness uses its native profile manager; see the distribution guide.
pnpm dsh plugin --profile web add "$PWD/skills" "$PWD/plugins/harness-engineering"
```

`install.sh` links `yuzuru` into `${YUZURU_BIN_DIR:-~/.local/bin}`. It does not
install or enable capabilities by itself.

Standalone skills use managed symlinks in `~/.agents/skills` and `~/.claude/skills`; override them
with `YUZURU_CODEX_SKILLS_DIR` and `YUZURU_CLAUDE_SKILLS_DIR`. Plugins remain under their native
manager, which owns installed and enabled state.

## Everyday commands

```bash
yuzuru list --kind skill
yuzuru list --kind plugin
yuzuru plugin list --agent claude
yuzuru plugin inspect harness-engineering
yuzuru skill validate all --strict
yuzuru plugin validate all --strict
yuzuru validate --strict

yuzuru update
yuzuru marketplace update --agent codex
yuzuru marketplace update --agent claude
yuzuru plugin disable harness-engineering --agent claude
yuzuru plugin uninstall harness-engineering --agent claude
yuzuru doctor
yuzuru doctor --repair
```

Claude exposes non-interactive plugin enable/disable commands. Current Codex exposes this control in
the interactive `/plugins` view; `yuzuru plugin enable|disable ... --agent codex` reports
`interaction_required` and never rewrites Codex configuration.

Updates refuse a dirty tree and use only `git pull --ff-only`. They never reset, stash, merge,
rebase, re-enable plugins, or overwrite unmanaged installations.

## Plugin catalog

| Plugin | Purpose |
|---|---|
| `harness-engineering` | Repository harness readiness, mechanical fitness checks, zero-downtime migrations, WCAG/CDP UI verification, and blocking `PreToolUse` pollution guard. |
| `verify-and-ops` | Clean-context adversarial verification, classic + agentic security review, CI/deploy safety, and `PreToolUse` Bash destructive/load-target guards. |
| `agentic-systems` | Bounded MCP/CLI tool surfaces, atomic disk-backed long-horizon state, executable trajectory evals, and conflict-free parallel delegation contracts. |

Each package under `plugins/<id>/` has one logical identity, thin host manifests and a DSH bundle, a primary skill plus focused supporting skills, hooks or scripts where deterministic enforcement adds value, README, and eval contract. No package relies on symlinks outside its directory.

## Standalone skill catalog

| Skill | Purpose |
|---|---|
| `central-university-lms` | Headless LMS inspection and safe homework/status/review workflows. |
| [`dsh-plugin-style`](skills/dsh-plugin-style/SKILL.md) | DeepSeek Harness SVG icons, localized display names and package metadata. |
| `github-workflow` | GitHub repositories, issues, pull requests, Projects, and Actions via `git`, `github` MCP, or `gh` CLI. |
| `gitlab-workflow` | GitLab repositories, merge requests, discussions, pipelines, and fork delivery. |
| `google-ai-search` | Token-efficient public research with Google Search grounding. |
| `local-model-discovery` | Discover, inspect, and verify specialist local inference models with hardware/memory fit checks and Hugging Face artifact inspection. |
| `russian-editorial-style` | Evidence-aware Russian editing with deterministic invariant checking. |
| `scientific-evidence` | Keyless paper search, version/notice checks, and bounded scientific section/table retrieval. |
| `search-workflow` | Fast routing across local source, `ast-grep`, `jq`/`yq`, `rga`, and multi-worktree roots. |
| `session-forensics` | Read-only cross-harness session inspection across Antigravity, DSH, Codex, and Claude Code (prompts, thinking, tools, metrics, recursive subagents). |
| `workstation-dev` | Local Docker/toolchain diagnosis, coordinated checks, and fresh test evidence. |

Existing skill paths are unchanged. Managed stale links caused by moving the clone can be diagnosed
and repaired with `yuzuru doctor --repair`; unmanaged files and symlinks are never replaced.

## Marketplaces, profiles, and lifecycle

The catalogs are committed source files:

- Codex: `.agents/plugins/marketplace.json`;
- Claude Code: `.claude-plugin/marketplace.json`.

Native equivalents and enable/disable/uninstall details are in
[Marketplace installation](docs/distribution/marketplaces.md). Version resolution and the canonical
per-plugin version source are in [Releasing](docs/distribution/releasing.md). No cache, enabled state,
credentials, or user configuration belongs in Git.

DeepSeek Harness installs the config-only `package.json` bundles from `skills/` and each
`plugins/<id>/` through `dsh plugin --profile`. Each bundle mounts exactly one isolated
`dsh-skill-filesystem` provider and references canonical skill files without copying them.

## Authoring and validation

Start at [docs/NAVIGATOR.md](docs/NAVIGATOR.md). It routes to repository architecture, standalone
skill authoring, plugin packaging, scripts, hooks, MCP policy, schemas, testing, distribution,
security, and contribution workflow. Root [AGENTS.md](AGENTS.md) stays deliberately compact.

```bash
yuzuru skill new my-skill \
  --description "Perform a bounded workflow. Use when the user requests that workflow." \
  --resources scripts,references
yuzuru plugin new my-plugin \
  --description "Package a bounded capability for supported agents." \
  --trigger "the user requests this concrete workflow"

python3 scripts/smoke_scripts.py
python3 scripts/run_tests.py
python3 scripts/run_evals.py
yuzuru validate --strict
```

Runtime state uses XDG configuration/cache/data locations (with platform-appropriate home
fallbacks), temporary directories, or native plugin data directories. Normal commands must not
create environments, dependency caches, logs, reports, indexes, screenshots, or bytecode inside the
clone.

## Instruction refresh

The [October 2026 review](docs/research/frontier-refresh-2026-10.md) covers every skill and explains
current model differences, retained domain controls, and measured limits. See
[model guidance](docs/authoring/model-guidance.md) for authoring and [testing](docs/testing.md) for
implicit-selection cases, observed-run scoring, and private local usage summaries.

## Trust model

Read-only inspection is the default. External writes, production changes, destructive cleanup, and
load/fault testing require explicit scope and authorization appropriate to their impact. Scripts
bound output, avoid credential output, validate targets, and offer dry runs for writes where
applicable. See the [trust model](docs/security/trust-model.md) and
[effect levels](docs/security/effect-model.md).
