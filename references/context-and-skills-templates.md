# Context, Documentation Hygiene & Cross-Harness Templates

Adapt these templates to the project's native stack and scale. Strip any section that does not apply—an `AGENTS.md` with 80 high-signal lines outperforms a 400-line boilerplate file.

---

## 1. Root `AGENTS.md` Templates

### Variant A: Lean / Single-Package Project (CLI, Library, SDK, Single App)

```markdown
# <Project Name> Agent Guide

Priority of truth: current source & tests > this `AGENTS.md` > `.agents/skills/` > active `docs/` > prior memory.

## Working Agreements

- Check `git status --short --branch` before first edit; preserve unrelated changes.
- Make the smallest coherent change within requested scope. Do not reformat or refactor unrelated files.
- Treat pre-existing lint/debt warnings outside your task scope as informational unless asked to clean them up.

## Architecture Invariants

- `<src/domain>` has zero dependencies on `<src/adapters>` or CLI/HTTP transport layers.
- Public API exports are declared exclusively in `<src/index.ts | src/<pkg>/__init__.py | src/lib.rs>`.
- Generated files under `<gen-path>` are never edited by hand; regenerate via `<codegen-command>`.

## Canonical Commands

| Intent | Command |
| --- | --- |
| Install / sync dependencies | `<pnpm install | uv sync | cargo fetch>` |
| Lint & format check | `<pnpm lint | uv run ruff check | cargo clippy>` |
| Typecheck | `<pnpm typecheck | uv run pyright | cargo check>` |
| Unit tests (focused / all) | `<pnpm test <path> | uv run pytest <path> | cargo test>` |

## Autonomy and Runs

- Green (merge on passing checks): inside the task's write scope, no shared contracts or guarded files.
- Yellow (the independent verifier decides and merges): `<shared entrypoints, fixtures, additive interfaces>`.
- Red (stop for the human): paid services, real devices, deployments, data deletion, contract semantics, gate
  loosening, loops that do not converge.
- Never bypass hooks (`--no-verify` or equivalents).
- Tasks: `<docs/tasks/>`; run charter: `<.agents/run-charter.json>`; role prompts: `<.agents/prompts/>`; park with
  `<the project's decision convention>`.

## Validation Rules

- **Docs / comments only**: Verify referenced paths, commands, and links.
- **Behavior / bugfix**: Run formatter/linter + focused unit/integration test reproducing the change.
- **Public API / schema / build**: Run full typecheck + full test suite + regenerate any derived artifacts.
```

### Variant B: Modular App / Multi-Service Monorepo

```markdown
# <Project Name> Agent Guide

Follow the user request within platform safety boundaries, then this guide and any nearer `<module>/AGENTS.md`. Priority of truth: live code/tests/generated contracts > nearest `AGENTS.md` > `.agents/skills/` > active `docs/` > prior memory.

## Work And Ownership

- Before first write, inspect `git status --short --branch` (and `git rev-parse --path-format=absolute --git-dir --git-common-dir` when using linked Git worktrees) and preserve unrelated state.
- Keep edits minimal and scoped. Do not chase historical warnings in untouched modules.
- *(Optional for parallel multi-agent work)* Keep the primary checkout clean for diagnosis/review and implement each task in its own branch and workspace outside the primary checkout (`<workspace-command>`).
- *(When a task ledger exists)* Status lives exclusively in the ledger (`<ledger>`); edit only the task's exclusive write scope, report progress as typed events, and leave shared generated views to the coordinator.

## Autonomy and Runs

- Tiers: green self-merge `<criteria>`; yellow verifier-merge `<criteria, incl. cross-owner work with recorded alignment>`; red human decision `<criteria, incl. cost, real devices, deploys, gate loosening>`.
- Never bypass hooks. Ledger: `<tracker or docs/tasks/>`; run charter: `<path>`; decision entries: `<format>`.

## Ownership & Authority

- Owners: `<path-to-owner map or CODEOWNERS>`. Every task has one accountable owner; a worker claims only its owner's tasks by default.
- Cross-owner edits require written alignment on the task first and go through the target owner's review.

## Module & Dependency Boundaries

- `<apps-or-services>/*` own product behavior and their own persistence state. Never import another app/service's internals or query its tables directly; communicate via `<contracts-or-public-apis>`.
- `<packages-or-libs>/*` hold explicitly declared, acyclic shared domain packages (`apps -> libs -> core`).
- `<core>/*` holds domain-agnostic infrastructure only. Similar business logic in two modules does not automatically belong in `core/`.
- For changes in `<core>/`, `<contracts>/`, lockfiles, auth, or migrations, identify affected consumers, compatibility impact, and rollback steps.

## Authoritative Commands

`<make help | pnpm run | just --list>` is authoritative. Ordinary edits resolve via workspace links without re-installing dependencies.

| Need | Command |
| --- | --- |
| Environment setup / check | `<make setup | make check>` |
| Dependency / workspace sync | `<make sync | pnpm install>` |
| Contract / type generation | `<make codegen>` |
| Lint & format check / fix | `<make lint | make lint-fix>` |
| Affected / unit test gate | `<make test-unit>` |
| Target run / integration test | `<make run TARGET=<name> | make test TARGET=<name>>` |

## Proportional Validation Matrix

Choose validation by **changed behavior**, not directory alone:

| Changed Behavior | Minimum Useful Validation |
| --- | --- |
| Docs / agent guidance | Check referenced file paths, commands, links, and rule consistency |
| Single module logic | Module linter/typecheck + focused behavior tests |
| Shared package / `core` / contract | Regenerate derived types/stubs + shared tests + at least one key consumer |
| Guardrail / CI / build script | Deterministic unit tests + Git diff/snapshot edge-case verification |
| Runtime prompt / template asset | Loader/render tests and output contract checks |

Report actual commands executed, any skipped checks (with reason), and residual risks.

## Task Router

Load skills under `.agents/skills/` on demand by description rather than preloading all:

- Module placement & dependency rules: `<architecture-skill>`
- Coding conventions, API contracts & gate triage: `<standards-skill>`
- Branching, high-risk shared changes & review gates: `<collaboration-skill>`
- Task ledger, wave ownership & handoffs: `<task-ledger-skill>`
```

---

## 2. One Canonical Source for Every Agent Host

Principle: `AGENTS.md` and `.agents/skills/` are the only tracked sources. A host that reads them natively needs
nothing. A host that does not gets the thinnest possible bridge (a one-line pointer file or a whole-directory
symlink), never a copy, so instructions cannot split-brain and skills are not discovered twice. Host support
changes over time: check the host's current documentation before adding a bridge, and remove bridges a host no
longer needs.

| Capability | Canonical tracked source | Bridge, only for a host that cannot read the source natively |
| --- | --- | --- |
| **Repo and nested rules** | `AGENTS.md`, `<module>/AGENTS.md` | Host-named instruction file containing only an import or pointer to `AGENTS.md` |
| **Repo skills** | `.agents/skills/<name>/SKILL.md` | Whole-directory relative symlink from the host's skill path, e.g. `.claude/skills -> ../.agents/skills` |
| **Workspace tool servers** *(optional)* | Sanitized `agent-mcp.example.json` | Each host's local, gitignored configuration generated from the template |

Whole-directory symlink (preferred over per-skill links, so new skills need no extra step):

```bash
mkdir -p .claude && ln -sfn ../.agents/skills .claude/skills
```

If the project forbids host-specific instruction files, say so in `AGENTS.md` so agents do not recreate them.

---

## 3. `docs/README.md` & Current-Truth Contract

Agents frequently grep `docs/` and mistake obsolete design docs or migration plans for current truth. Default to
**deleting** obsolete material: docs state the current design only, and version control holds history. Use an
`archive/` with a banner only for material that must stay readable in the tree (benchmark baselines, regulatory
records). Also separate audiences: agent execution context (rules, skills, task contracts) versus human rationale;
reviewers explain designs themselves instead of forwarding agent-generated prose.

```markdown
# Documentation Conventions

`docs/` holds human-facing architecture rationale (`Why`), system trade-offs, and cross-module designs.

## Separation of Concerns

| Artifact Type | Where It Belongs |
| --- | --- |
| System architecture, `Why`, trade-offs, cross-module specs | `docs/` (diagrams, tables, relative links; avoid giant boilerplate code dumps) |
| Active task cards & parallel wave plans | `docs/tasks/` (execution state & file ownership only; settle design gaps in `docs/`) |
| Module-local operational notes | `<module>/docs/` or `<module>/README.md` |
| Completed migration plans, superseded designs | Deleted (history in version control); `docs/archive/` only when retention is required |
| Compacted task milestones (file ledger only) | `docs/tasks/archive/` |
| Step-by-step Agent SOPs, code skeletons, deterministic check scripts | `.agents/skills/<skill-name>/` |

## Archive Quarantine Banner (Only When Retention Is Required)

Every file kept in `archive/` MUST start with this header so humans and coding agents never treat it as live truth:

> **[ARCHIVED — NOT CURRENT IMPLEMENTATION TRUTH]**
> - **Current source of truth**: `<relative/path/to/code-or-active-doc>`
> - **Archived on**: `YYYY-MM-DD`
> - **Why retained**: `<historical context / benchmark baseline>`
```

---

## 4. Progressive-Disclosure Skill Authoring Rules

| Layer | File | Budget | Design Rule |
| --- | --- | --- | --- |
| **L1** | `SKILL.md` YAML frontmatter (`name`, `description`) | Usually 1–3 sentences, at most 1024 characters | Third-person trigger conditions (`Use when...`) plus trigger keywords. **Never** summarize workflow steps in `description`, or models may act without loading `SKILL.md`. No `<` or `>`. |
| **L2** | `SKILL.md` Markdown body | <500 lines | Imperative step-by-step SOPs; only domain/repo knowledge the LLM cannot infer from general training; explicit pointers to L3 files. |
| **L3** | `references/*.md`, `scripts/*`, `assets/*` | On-demand | Code templates, protocol schemas, and deterministic validators/finalizers. |

---

## 5. `.gitignore` Baseline for Agent-Friendly Repos

Adapt to stack conventions; ensure secrets, local runtime state, and parallel worktrees never pollute commits:

```gitignore
# Secrets & local environment overrides (commit *.example templates instead)
.env
.env.*
!.env.example

# Local indexes, scratch plans, and credentialed host-local overlays.
# Task workspaces live outside the checkout (see architecture-and-isolation-menu.md), so they need no entry here.
# Ignore only host-local state files, not whole host directories: projects may track shared host config there.
.evals/
.agents/plugins/
.claude/settings.local.json
<host-dir>/<local-state-or-credential-file>
docs/local/
docs/plans/
```

### Optional Search Quarantine (`.ignore`)

Keep cold archives out of default `rg`/`fd` code searches while preserving them in Git:

```gitignore
docs/archive/
docs/tasks/archive/
```
