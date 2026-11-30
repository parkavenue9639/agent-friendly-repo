# Ratchet Guardrails, Self-Healing Diagnostics & Proportional Verification

Prose rules in `AGENTS.md` decay over long agent trajectories; mechanical checks do not. Choose the **lightest enforcement mechanism** idiomatic to the repository's stack and maturity.

Enforce at points every actor passes (version-control hooks, CI, merge protection), and design each point
assuming the previous one was skipped: guidance is ignored, local hooks are bypassed, so the merge-time gate
decides and the learning loop catches what escaped.

---

## 0. One Verification Entry, Many Scopes

Expose a single verification command; hooks, CI and humans call it with different scopes. The same logic at
every scope removes "passes locally, fails in CI" drift. Budgets below are indicative; set your own and keep
them visible.

| Scope | Trigger | Indicative budget | Coverage |
| --- | --- | --- | --- |
| Staged | Commit hook | Seconds | Staged files, formatter, fast static checks, directly related tests |
| Push | Push hook | A few minutes | Owning packages in full plus downstream related tests, commit-message and guard checks |
| Change request | CI on the change | Around a quarter hour | All affected packages in full, on a clean checkout of the merged tree |
| Mainline | After merge | Longer | Whole repository, with real service dependencies where available |
| Nightly | Schedule | Unbounded | Full matrix, multi-instance integration, slow suites |

Solo starts with two scopes: a fast one in the commit hook and the full one before merge, which the dispatcher runs
when there is no CI. The other rows are the thickened form.

- **Merge serialization**: parallel changes that each pass can still break together. Merge one at a time: rebase
  onto the latest base, re-run the full scope if the base moved, then fast-forward (a merge queue does the same
  in CI).
- Cache passing results by a content hash of each package's closure so unchanged upstreams are not re-run.
- `--list` (or equivalent) prints every check and every escape hatch, so agents never guess.

---

## 1. Implementation Ladder for Architectural Guardrails

Do not write custom AST frameworks when native ecosystem tools already solve the problem; upgrade along this ladder only as scale and legacy debt demand:

| Level | When to Use | Idiomatic Mechanisms by Stack |
| --- | --- | --- |
| **Level 1: Native Compiler, Type & Lint Gates** | Every project | **TS/JS**: TypeScript `strict` + ESLint / Biome (`no-restricted-imports`)<br>**Python**: Ruff + Pyright/Mypy<br>**Rust**: `cargo check` + `clippy` workspace lints<br>**Go**: `go vet` + `golangci-lint` (`depguard`) |
| **Level 2: Declarative Module-Boundary Checkers** | Multi-module or multi-package codebases | **TS/JS**: `dependency-cruiser`, ESLint `boundaries`, or Nx/Turborepo module tags<br>**Python**: `import-linter` / `tach`<br>**JVM/Kotlin**: ArchUnit<br>**Polyglot**: Semgrep rules with remediation messages |
| **Level 3: Git-Snapshot Ratchet Engine (Custom AST Diff)** | Codebases with **existing legacy debt** or cross-cutting invariants (e.g., DB table ownership, async runtime hazards, file-size caps) | Custom parser/AST scanners (`ast`, `go/ast`, `ts-morph`) comparing violation multisets between `before` (`HEAD` / `merge-base`) and `after` (`staged index` / PR tree) |

---

## 2. The Ratchet (Change-Aware) Governance Principle

### Why Ratcheting Matters
Turning on strict rules globally in a mature repo fails on hundreds of existing files—teaching humans and agents to bypass hooks (`--no-verify`) or tempting agents to refactor 30 unrelated files in a 5-line bugfix PR.

Two implementations, pick per rule:
- **Snapshot diff** (below): no baseline file; compares the two trees. Best for counts that move with every change.
- **Baseline file**: a committed count or list per rule that may only go down. Simple and explicit, but merges can
  conflict on it; lowering it is a tightening, raising it is a loosening (section 6).

### Snapshot Diff Model
Compare violation occurrences directly across two Git trees:
- **Local hook**: `before = HEAD`, `after = staged index`
- **CI PR check**: `before = merge-base(target, source)`, `after = PR merge tree`

*(Invariant: Always derive both violations and module/data ownership metadata from the **same** Git snapshot so unstaged worktree edits or un-rebased branches never cause false failures.)*

| State | Meaning | Action |
| --- | --- | --- |
| `introduced` | Count increased in `after` vs `before` | **Block (`exit 1`)** for high-confidence rules; warn for heuristic metrics |
| `existing_debt` | Already present in `before` | **Warn (`exit 0`)**; explicitly instruct Coding Agents **not** to expand task scope to clear unrelated debt |
| `resolved` | Present in `before`, removed in `after` | Positive note in summary (`exit 0`) |

---

## 3. Error Messages as Agent Prompts (Self-Healing Diagnostics)

Cryptic errors (`Error: boundary check failed`) cause agents to guess and loop. Design check outputs for **both human scanability and single-turn agent self-remediation**:

1. **Silence on Success, Context on Failure**: Passing checks should emit a 1-line summary (preserving context window budget). Detailed diagnostics print only for failures or capped warnings.
2. **Five Required Fields on Blocking Findings**:
   - **What & Where**: Rule ID, file path, line/symbol, and concrete offending import/call.
   - **Why**: Which invariant broke (1 sentence).
   - **How to Fix (`required_action`)**: Concrete valid alternative (e.g., *"Import from `@acme/billing` public entrypoint instead of `@acme/billing/internal/...`"*).
   - **Where to Learn (`reference`)**: Exact relative path to `AGENTS.md` section or `.agents/skills/<name>/SKILL.md`.
   - **How to Re-verify (`verify_command`)**: Exact single command to re-test the fix in <5 seconds.

### Unified Hook Summary (When Multiple Checks Exist)
Whether wired via `lefthook.yml`, `.husky`, `.pre-commit-config.yaml`, or a `Makefile`/`package.json` `check` script:
- Run formatters (excluding `.agents/`), boundary/type checks, and fast affected tests in a predictable sequence.
- Print a compact final summary (`Formatting`, `Static/Architecture Gates`, `Tests`) in memory without littering the working tree with report files.
- **Fail closed** if a required checker crashes or fails to parse—never treat an internal tool crash as a passing check.

---

## 4. Proportional & Blast-Radius Verification

Agents verify consistently when the inner-loop test command finishes in seconds:

| Project Scale | Recommended Strategy |
| --- | --- |
| **Small (<10s full suite)** | Run the full unit suite directly; do not add selective-test complexity. |
| **Medium (Multi-package)** | Use built-in ecosystem selectors: `vitest --changed`, `jest --changedSince`, `pnpm --filter ...[origin/main] test`, `nx affected -t test`, `pytest <mapped-test>`. |
| **Large Polyglot Monorepo** | Map staged/PR diffs via workspace dependency graphs: leaf module -> module tests; shared package -> package + transitive consumers; shared contract/core/lockfile -> full core & consumer suites. |

### Local / CI Parity & Escape-Hatch Hygiene
- Run the **same** boundary rules and test-selection logic in CI against the PR's merged tree (`target + source`) so merge-skew bugs cannot slip through.
- If providing a slow-test escape hatch (e.g., `SKIP_TESTS=1` when focused tests already ran), ensure it **only** skips test execution and **never** skips static type/architecture/secret guardrails.

---

## 5. Evidence-Linked Acceptance and Delivery Checks

"Done" must be checkable without trusting the author.

1. **Number acceptance criteria** in designs or task contracts (`<AREA>-<n>`), so they can be referenced from code.
2. **Tie tests to IDs** (in test names or annotations). A ratchet file lists IDs that have passing tests; it only
   grows, so a tested criterion cannot silently lose its test.
3. **Delivery check** before handing over: compare acceptance IDs the task claims against IDs with evidence,
   confirm changed files stay inside the task's exclusive write scope, and list every test skipped because an
   environment (service, credential, device) was missing.
4. **Report honestly**: changed, verified (commands and results), unverified (with reason).

---

## 6. Gates Protect Themselves

An agent under pressure to get green will find the cheapest path, including weakening the gate.

- **Guarded file set**: always-on rules, skills, hook and CI configuration, gate scripts, ratchet baselines,
  allowlists, secret-scanner ignores, shared compiler and test configuration.
- **Tighten versus loosen**: adding guard coverage, lowering a ratchet baseline or locking a newly tested ID flows
  with normal changes. Raising a baseline, narrowing coverage, editing allowlists or changing gate logic requires
  human review, detected mechanically from the diff.
- **Test-weakening guard**: deleting tests, changing expected values or adding skips requires a commit trailer
  with a reason (for example `Test-Change: <why>`), which the gate checks and the learning loop counts.
- **Auditable escape hatches**: a broken gate must never halt all work, so provide a skip trailer, but require
  explicit human consent, record it in history, and count it as a learning signal.
- **Non-skippable core**: a minimal set (secret scanning, forbidden paths) accepts no escape hatch.
- **No bypass of hooks** (`--no-verify` and equivalents) in agent instructions; the merge-time gate catches it
  regardless.

---

## 7. Optional Agent-Side Lifecycle Hooks (Advisory Only)

Agent-specific hooks run only for one host, so they never carry enforcement; anything that must hold belongs in
sections 0-6. Used as advisors they can save turns:

- **Pre-Command Advisory (`PreToolUse`)**: Non-executing command tokenizer spots destructive operations (`git reset --hard`, `git clean -fd`, force-push, recursive delete) and reminds the agent to verify path/ref scope against existing user authorization.
- **Post-Test Triage (`PostToolUse`)**: Triggers on non-zero test runner exits to surface the first failing assertion rather than letting the agent grep noisy logs.
- **Subagent Context Injection (`SubagentStart`)**: Reminds spawned subagents (which may not preload nested `AGENTS.md` files) of target-directory ownership and reporting expectations.
