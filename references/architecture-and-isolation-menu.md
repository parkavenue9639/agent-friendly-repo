# Architecture Legibility, Self-Testability & Cognitive Offloading Menu

Choose patterns from this menu based on **what the project actually is**. Never force distributed-systems machinery onto a library, CLI, or monolith.

---

## 1. Making Topology Self-Explaining Across Project Archetypes

Agents navigate by directory names, module exports, and type signatures before reading prose. Pick the layout matching the project archetype:

| Project Archetype | Legible Directory & Boundary Pattern | Key Agent-Friendly Invariant |
| --- | --- | --- |
| **Library / SDK / CLI** | `src/core/` (pure logic) <- `src/adapters/` (I/O, FS, HTTP) <- `src/cli/` or public `index`; `tests/`; `examples/` | Pure core has zero I/O imports; public surface is exported from one explicit barrel/root file. |
| **Full-Stack Web / AI App** | `apps/web`, `apps/api` (or `src/app`, `src/server`), `packages/domain`, `packages/ui`, `packages/contracts` | Shared schemas (Zod / TypeBox / OpenAPI / GraphQL) live in one place; UI never imports server DB internals. |
| **Modular Monolith** | `modules/<domain>/{api.ts, service/, repo/, internal/}` + `shared/infra/` | Cross-module calls go strictly through each module's public `api` facade; modules never touch another module's tables/internals. |
| **Multi-Service / Polyglot Monorepo** | `contracts/` (schemas), `core/` (pure infra), `libs/` (opt-in domain pkgs), `services/*` (deployable units) | Acyclic DAG (`services -> libs -> core`, all `-> contracts`); generated stubs gitignored and rebuilt via one command; cross-cutting context (`trace_id`, `tenant`) stays in transport headers/interceptors. |

### Zero-Rebuild Iteration & Concurrency Rule
- Wire workspace packages via live source resolution (`pnpm` `workspace:*` + TS source conditions, Python `uv` editable workspaces, `go.work`, Rust `Cargo` workspace) so agents never debug stale compiled `dist/` outputs after editing a shared module.
- Keep `install`/`sync` explicit, and run test/lint/dev commands in frozen/no-sync mode so parallel agent tasks cannot corrupt shared environment state.

---

## 2. Parallel Workspace Isolation

When several agents or sessions work at once, each task gets its own branch and its own workspace (for Git, a
linked worktree). Provide one command that creates and removes them, and let it enforce these rules:

- **Location**: outside the main checkout (tools that scan the checkout, such as watchers, test runners and search,
  otherwise pick up other tasks' files), not in the OS temp directory (cleaned periodically or on reboot), and not
  in cloud-synced or real-time-scanned folders (small-file I/O stalls hooks and tests).
- **Environment**: install dependencies per workspace from a shared content store (hard links or copy-on-write),
  frozen and offline where possible; never symlink another workspace's dependency or virtualenv directory. Copy
  ignored local configuration only on explicit opt-in.
- **Shared version-control state**: linked worktrees share hooks and config. A hook installer that records the
  installing workspace's path breaks when that workspace is removed; reinstall from a kept checkout. Tests that
  create temporary repositories must clear inherited version-control environment variables and disable hooks.
- **Cleanup**: remove a task's workspace and local branch as soon as its change is on the mainline and the tree is
  clean. Tear down task-scoped containers, networks, volumes and images by exact name; never run global prune
  commands or touch shared resources.
- **Audit**: a report-only command lists misplaced, orphaned or merged-but-unremoved workspaces.

---

## 3. Deterministic Scaffolding vs. Copy-Paste Drift

Once a codebase has 3+ peer modules, routes, or services following a standard structure, agents asked to "add a new X" will copy-paste the nearest existing directory—propagating outdated conventions and accidental couplings.

- **Lightweight option (a few peer modules)**: Provide a minimal skeleton or checklist inside `.agents/skills/new-<module>/` showing exact files and exports required.
- **Automated option (many peer modules or frequent additions)**: Provide a deterministic generator (`pnpm gen:module <name>`, `make new-pkg NAME=<name>`, etc.) that creates compliant layers, manifest entries, and a runnable starter test, backed by a CI smoke test ensuring the generator itself never rots.

---

## 4. Designing a Fast, Isolated Agent Self-Verification Loop

**Core Principle**: A coding agent's reliability drops sharply when it cannot execute and verify its changes locally in seconds. Choose the simplest isolation mechanism that gives realistic feedback:

| System Dependency | Preferred Local Agent Verification Pattern (Default) | Heavy / Distributed Fallback *(Only When Required)* |
| --- | --- | --- |
| **Pure Logic / Compilers / Parsers** | Deterministic table-driven unit tests + golden/snapshot fixtures (`insta`, `vitest` snapshots, `pytest`). | N/A |
| **Relational / Cache / Queue State** | Ephemeral in-process or containerized stores per test run (SQLite/PGlite, `fakeredis`, or Testcontainers via Docker) + deterministic seed scripts. | Isolated dev schema/prefix per branch or worktree against a shared staging DB. |
| **Third-Party / LLM / Payment APIs** | Recorded HTTP cassettes (VCR/Polly/MSW) or contract-validated fake servers; never require live paid/prod keys for inner-loop unit tests. | Bounded smoke suite gated behind an explicit opt-in flag (`RUN_LIVE_SMOKE=1`). |
| **UI / Browser Flows** | Component tests + Playwright/Cypress headless smoke scripts against an ephemeral local dev server, returning console/network errors cleanly. | Preview deployment URL verification in PR CI. |
| **Large Microservice Mesh (10+ services)** | Contract tests + single-service startup with mocked upstream/downstream clients. | **Context/Header Traffic Lanes** *(only if a shared dev cluster already exists)*: boot only the modified service locally and route requests carrying a developer/agent header (e.g. `x-dev-env: <id>`) to the local instance while guarding against committing personal lane IDs. |

### Readable Runtime Output
- Keep production logs structured (JSON), but pipe local dev/test runs through a concise human/agent-readable formatter (or clean reporter flags like `pytest --tb=short`) so a single request does not dump 50KB of noisy JSON into the agent's context window.

---

## 5. Cognitive Offloading & External Tool (MCP) Discipline

### LLM for Semantics, Scripts for Determinism
Do not spend LLM tokens—or risk arithmetic/formatting hallucinations—on deterministic clerical work:
- **Anti-pattern**: Asking an agent to count 80 log occurrences, compute file hashes, manually renumber migration IDs, or hand-maintain cross-referenced JSON ledgers.
- **Harness pattern (`Source Facts + Deterministic Finalizer`)**: Have the agent produce minimal, irreducible semantic findings (e.g., root-cause symbol, causal hypothesis, verified file:line) and invoke a small script (`scripts/...`) to compute counts, coverage, formatting, or schema validation.

### Bounded External Tools & MCP Hygiene *(When Applicable)*
If connecting agents to external systems (observability, read-only DBs, issue trackers, code graphs):
1. **Sanitized Config Templates**: Commit `agent-mcp.example.json` (using `<TOKEN>` placeholders or external credential helpers); keep live tokens out of Git.
2. **Privilege Separation**: Separate read-only diagnostic tools (auto-approvable) from mutating external actions (PR comments, ticket creation, deployments—requiring explicit user authorization).
3. **Bounded Queries & Honest Uncertainty**: Enforce explicit target environment, time bounds, and result limits on diagnostic queries. Always distinguish *tool/network failure* (`UNKNOWN / DEGRADED`) from *system health*—never let an agent report "no errors found" when a query timed out or lacked permissions.
