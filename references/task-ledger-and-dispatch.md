# Task Ledger, Readiness and Dispatch

## Contents
0. [What Any Ledger Must Answer, and Backend Choice](#0-what-any-ledger-must-answer-and-backend-choice)
1. [Right-Sized Adoption](#1-right-sized-adoption)
2. [Readiness and Task Splitting](#2-readiness-and-task-splitting)
3. [Dispatcher Contract and Run Charter](#3-dispatcher-contract-and-run-charter)
4. [Artifact Separation and Anti-Bloat](#4-artifact-separation-and-anti-bloat)
5. [Recommended Lifecycle, Parking and Card Template](#5-recommended-lifecycle-parking-and-card-template)
6. [Waves for Fan-Outs Touching Shared Contracts](#6-waves-for-fan-outs-touching-shared-contracts)
7. [Compaction and Cold Archive](#7-compaction-and-cold-archive)
8. [Drop-In Repository Skill (`.agents/skills/task-ledger/SKILL.md`)](#8-drop-in-repository-skill-agentsskillstask-ledgerskillmd)

---

## 0. What Any Ledger Must Answer, and Backend Choice

Every project has its own lifecycle, labels and conventions; keep them. The kernel only needs the ledger to answer
these questions mechanically, whatever the states are called:

1. **Runnable**: which tasks may start now without anyone being asked?
2. **Scope**: which paths may each task change (exclusive, and agreed shared touches)?
3. **Tier floor**: who may decide its merge at least (gates, verifier, human)?
4. **Order**: what must finish first?
5. **Outcome**: done, needs a human (with the question), or failed, recorded where humans look?
6. **Accountability**: which human owns it?

Everything else in this reference is a **recommended default**: a lifecycle, field names and conventions that work
well and that the bundled scripts implement. Rename, merge or add states (for example "in design" or "awaiting
deploy"), use labels instead of fields, or keep tasks in a tracker; the scripts adapt through the charter's
`ledger` block (section 3) or can be replaced by the project's own tools.

| Backend | Fits | How it answers the questions |
| --- | --- | --- |
| **File cards** (`docs/tasks/<ID>.md`) | One human directing agents; offline; ledger changes reviewed with code | Frontmatter fields; `task_ledger.py` checks the recommended rules |
| **Team tracker** (the issue system the team already uses) | Several humans; notifications, assignment and review already live there | Labels, structured body sections from a template, typed comments; a small script reads them plus branches |

Choose the tracker once several humans collaborate: people already watch it, and a second ledger would split
status. Keep it machine-checkable: a body template, a closed label vocabulary checked by a script, and a
typed-comment vocabulary. A typical mapping (rename freely):

| Question or event | File cards (recommended) | Tracker (example) |
| --- | --- | --- |
| Runnable | `status: ready` | a "ready" state label |
| Running | dispatcher state | an "in progress" label plus a claim comment naming the worker |
| Needs a human decision | `blocker: "decision: ..."` plus a Decision Needed section | a "needs decision" label plus a structured comment (question, options, recommendation) |
| Needs arbitration | `blocker: "arbitration: ..."` | a "needs arbitration" label the verifier role watches |
| Delivered, awaiting merge or acceptance | `status: in_review` | an "in review" label plus a delivery comment with evidence |
| Done | `status: done` in the merge commit | closed as completed, with a verdict comment |

### Claims for Several Dispatchers (Team)

One dispatcher assigns tasks itself and needs no claims. Several dispatchers sharing one ledger need:

- **Atomic claim**: claiming and recording the claimant is one operation that fails if someone else holds it.
- **Lease**: a claim expires unless renewed; a worker may recover its own stale claims, never another's.
- **Write-scope locks**: an active claim locks the task's paths; reconciliation reports overlaps.
- **Claim scope**: by default a worker claims only its owner's tasks and skips parent epics.
- **Merge rights**: the verifier role needs permission to merge yellow work on the change-request platform;
  red work stays protected (for example, required approval from the area owner).

---

## 1. Right-Sized Adoption

The ledger is part of the kernel for Solo and Team; only its implementation weight changes. Start thin and thicken
only when the thin form breaks.

| Situation | Shape | Mechanism |
|---|---|---|
| **Ad-hoc exploration** | Interactive work not meant to run without the human | The session plan only; promote it to task cards once it should run unattended |
| **Solo** | One human, many agents, runs started by one dispatcher | Task cards with the fields in section 2, `task_ledger.py validate/check`, `dispatch.py` for runs; generate the board only when useful |
| **Team** | Several humans directing agents | The team's tracker answering the questions in section 0; wave plans only for fan-outs touching shared contracts |

---

## 2. Readiness and Task Splitting

A task is **ready** when a worker can finish it without asking anyone. What makes that true is project-specific;
the recommended mechanical floor, which `task_ledger.py` checks as `TL014` on `status: ready`, is:

- an accountable `owner` (Solo: the human);
- exclusive `owned_paths` (`[none]` for read-only work), plus `shared_touches` agreed during alignment;
- a `tier` (`self-merge`, `verifier-merge`, `human-decision`), the floor the run may only raise;
- a filled `Summary (for humans)` section;
- at least one acceptance item, ideally numbered (`AREA-1`) with its verify command.

The human part cannot be checked mechanically: links to the design sections that settle every open choice,
explicit non-goals, and the shared interfaces the task may rely on.

**Splitting a design into tasks** (guidance, not rules):
- One task fits one worker session and one reviewable change.
- Write scopes of tasks meant to run in parallel do not overlap; shared files get their own earlier task, or are
  listed as agreed `shared_touches`.
- Dependencies form a DAG; freeze shared interfaces and error shapes in an earlier task before fanning out.
- Prefer vertical slices with observable acceptance over horizontal layers that only make sense together.
- Cross-owner work is settled with the area owner here, during alignment, not discovered at merge time.

**Path syntax** used by scopes, escalation paths and owners: repository-relative POSIX paths; a plain entry is a
prefix (a directory or a single file); entries with `*`, `?` or `[` are globs in which `*` also crosses `/`.

---

## 3. Dispatcher Contract and Run Charter

### Contract

Any dispatcher, scripted or built from a host's loop feature, must:

1. **Read** runnable tasks from the base branch (not from a human's working tree), skipping tasks that are blocked,
   wait on unfinished dependencies, or overlap running work, in-progress tasks or the human's uncommitted files.
2. **Run each task** in its own branch and workspace: worker, then the verification command, then an independent
   verifier; feed failures back to the worker for a bounded number of fix rounds; send an arbitration request to
   the verifier before a human.
3. **Park instead of guessing**: a decision blocker, uncommitted output, write-scope violations, a verifier that
   does not converge, or a rebase conflict stop the task with its reason.
4. **Decide merges by tier**: take the floor from the base card (the worker can raise it, never lower it), raise it
   from the diff (escalation paths, agreed shared touches, another owner's area not agreed during alignment), merge
   green on the gates' verdict and yellow on the verifier's (notify owners), keep red for its decision-maker.
5. **Merge one at a time on the latest base**: rebase, re-run verification and the verifier if the base moved,
   record completion in the same change, fast-forward the base, remove the workspace and branch.
6. **Stop** starting new tasks on the time budget, a task limit, repeated failures or a stop request; running tasks
   finish within their own timeout, and a timeout kills everything the task started.
7. **Survive interruption**: keep run state outside the tracked tree, stop leftover processes of a dead run,
   resume its tasks in their workspaces, and skip straight to merging work that was already verified.
8. **Report**: one run summary (needs-you first, then awaiting a decision-maker, failed, merged, anomalies, not
   started) and an optional notification on park, failure, verifier merge and finish.

### Reference Implementation: `scripts/dispatch.py`

`python3 <skill-dir>/scripts/dispatch.py plan|run|status|release <ID> [--answer ...]|stop [--clear]` implements the
contract for file cards. Copy it (with `task_ledger.py`) into the project when the project should not depend on
this skill's path, and change it freely. Behaviour worth knowing:

- State, feedback files and run summaries live under the Git common directory (`agent-dispatch/`), never tracked.
- `plan` shows what would start and why the rest would not; it also warns about a missing verifier or guard list.
- A human answers a parked task with `release <ID> --answer "..."`; the worker receives it as `ANSWER_FILE` in the
  reused workspace, which is first rebased onto the latest base.
- `stop` makes a running dispatcher start nothing new and refuses later runs until `stop --clear`.
- `merge_mode: "pr"` treats the remote base (`<remote>/<base_branch>`) as the truth: tasks start from it, work is
  pushed, and the charter's `open_pr` (prints the change-request reference as its last line), `pr_checks` (exit 0
  passed, 2 pending, other failed; polled every `pr_poll_seconds`) and `merge_pr` commands drive any hosting
  platform's CLI. Red work gets an open change request for its decision-maker instead of a kept local branch.
- Lines starting with `LEARN:` in the verifier's output are collected into the run summary for the learning loop.
- When the base branch is checked out (often the human's main checkout), merged work arrives there by
  fast-forward; uncommitted files are left alone, but the working tree does change. Set
  `advance_checked_out_base: false` to leave the fast-forward to the human instead.
- The verification command runs inside the task's workspace, so a task could weaken a check it is judged by:
  guarded paths are red by default for that reason. Path rules cannot tell tightening from loosening; route both
  through a human, or move gate code to a path the run never owns.

Role prompts that follow these contracts are in `assets/prompts/` (planner, worker, verifier); they give goals,
boundaries and experience rather than steps, and `scripts/render_prompt.py <role>` fills in the environment.

**Worker contract** (environment: `TASK_ID`, `TASK_TITLE`, `TASK_FILE`, `TASK_BRANCH`, `WORKSPACE`, `BASE_BRANCH`,
`BASE_REF`, `REPO_ROOT`, `RUN_ID`, `RUN_CHARTER`, `ROUND`, `FEEDBACK_FILE`, `ANSWER_FILE`, `TIER`; change-request
commands also get `PR`, `PR_TITLE`, `PR_BODY_FILE`):
- commit on the task branch; change only the scope paths, its own card and its own notes;
- complete the card the way the project's ledger expects (with the recommended default: tick acceptance, fill
  `summary` and Current Result, set `status: in_review`);
- never lower `tier`; scope and the tier floor are read from the base card anyway;
- to stop, set a decision or arbitration blocker; on a later round read `FEEDBACK_FILE` or `ANSWER_FILE` and clear it.

**Verifier contract** (same environment plus `MODE` = `verify` or `arbitration`, `INCREMENTAL`, `PREVIOUS_FINDINGS`,
`BLOCKER`): exit 0 to pass (in arbitration mode stdout is guidance for the worker), exit 3 to escalate to the area
owner or a human, any other exit to report findings on stdout for a fix round. On later rounds, check only whether
`PREVIOUS_FINDINGS` are closed and whether the fix regressed anything. `LEARN: <summary>` lines in the output feed
the learning loop.

### Run Charter (`.agents/run-charter.json`)

The default charter is committed (it holds no secrets); a one-off run can pass `--charter <file>`. Unknown keys,
wrong types and leftover `<placeholders>` are rejected. Fill in real commands before the first run.

```json
{
  "tasks_dir": "docs/tasks",
  "base_branch": "main",
  "branch_prefix": "task/",
  "workspace_root": "",
  "max_parallel": 2,
  "max_tasks": 10,
  "time_budget_minutes": 240,
  "task_timeout_minutes": 90,
  "merge_tiers": ["self-merge", "verifier-merge"],
  "verifier_on_self_merge": true,
  "max_fix_rounds": 1,
  "stop_after_consecutive_failures": 3,
  "escalate": {
    "verifier-merge": ["<shared entrypoint>", "<shared test fixtures>"],
    "human-decision": ["<contract schemas>", "<deployment config>"]
  },
  "default_guarded": true,
  "owners": {"<area path>": "<owner>"},
  "advance_checked_out_base": true,
  "merge_mode": "local",
  "remote": "origin",
  "pr_poll_seconds": 30,
  "ledger": {
    "runnable": ["ready"],
    "active": ["in_progress"],
    "done": ["done"],
    "on_merge": "done",
    "decision_prefixes": ["decision:"],
    "arbitration_prefixes": ["arbitration:"],
    "strict": true
  },
  "commands": {
    "worker": "<headless agent command that reads $TASK_FILE and commits on the branch>",
    "verify": "<the project's verification command, full scope>",
    "verifier": "<fresh-context agent command following the verifier contract>",
    "workspace_setup": "<frozen dependency install, or empty>",
    "post_merge": "<for example a push, or empty>",
    "notify": "<optional; receives RUN_EVENT, TASK_ID, MESSAGE, SUMMARY_FILE>",
    "open_pr": "<merge_mode pr only: platform CLI that opens a change request from $TASK_BRANCH and prints its reference>",
    "pr_checks": "<merge_mode pr only, optional: exit 0 passed, 2 pending, other failed>",
    "merge_pr": "<merge_mode pr only: platform CLI that merges $PR>"
  }
}
```

Every `<...>` value is a placeholder the dispatcher refuses to run with; replace or delete each one (an empty
`owners` map is fine for Solo). An empty `workspace_root`
means `~/.agent-workspaces/<repo>`, outside the checkout. `default_guarded` adds hook, CI and charter paths to the
red list. The `ledger` block maps the project's own lifecycle: `strict: false` stops applying `task_ledger.py`'s
recommended rules, and `on_merge: ""` leaves the card untouched in the merge commit.

What the charter cannot enforce (forbidden effects such as paid calls, real devices or deployments) belongs in
`AGENTS.md` and in the worker's environment: no ambient credentials beyond what the run is granted.

---

## 4. Artifact Separation and Anti-Bloat

Never turn task cards into shadow design specs or append-only chat diaries:

| Artifact | Path | Owns | Must Never Contain |
|---|---|---|---|
| **Design / Schema** | `docs/design/`, `spec/` | Canonical behavior and contracts (`Why` and `What`) | Task status, assignee, branches |
| **Wave Plan** *(fan-outs touching shared contracts)* | `docs/tasks/waves/<wave>.md` | Batch DAG, frozen contract hashes, exclusive ownership, spec-to-card mapping | Duplicated status columns or discussions |
| **Task Card** | `docs/tasks/<ID>.md` | Execution state, `design_ref`, write scope, acceptance, latest snapshot | Session logs, process IDs, multi-round scope patches |
| **Generated Board** | `docs/tasks/README.md` | Deterministic summary by blocker, status, module | Hand edits or edits from task branches |
| **Run State and Summaries** | Git common dir, `agent-dispatch/` | Who runs what now, run summaries | Anything tracked |

- **140-line snapshot budget**: cards hold current state, not history; deep traces go to
  `docs/tasks/notes/<ID>-<topic>.md` or ignored data.
- **No post-`done` stacking**: never append a second scope round to a finished card; mint a new ID.
- **Settle specs at the source**: a contract gap becomes a blocker; the answer lands in the design, then work resumes.

---

## 5. Recommended Lifecycle, Parking and Card Template

A default that works for many projects and that `task_ledger.py` checks. Adapt it: the dispatcher only needs the
questions in section 0 answered, through the charter's `ledger` mapping.

| Status | Meaning | Mechanical invariants (`task_ledger.py`) |
|---|---|---|
| `draft` | Not yet runnable | None beyond structure |
| `ready` | Runnable without questions | Readiness floor (`TL014`), concrete `next_step`, acceptance items |
| `in_progress` | A human or worker is on it (also how a human registers hands-on work) | `owner`, `owned_paths`, no overlap with other active cards |
| `in_review` | Delivered with evidence; awaiting verification or acceptance | All acceptance checked, `summary` filled, no placeholders |
| `done` | Verified and integrated on the base branch | Empty `blocker`, all `depends_on` done |
| `cancelled` | Superseded or dropped | Empty `blocker`; `summary` names the reason or successor |

**Parking** (recommended convention) keeps `status` and sets `blocker`:
- `blocker: "decision: <question>"` needs human authority and requires a `## Decision Needed` section with
  `- Question:`, `- Options:` and `- Recommendation:` lines (`TL015`), plus evidence and what happens if nobody
  answers.
- `blocker: "arbitration: <what is unclear>"` needs more context, not authority; a verifier tries first.
- Any other blocker text is a plain dependency or environment wait.

**Readiness is not authorization**: paid runs, real hardware and external releases stay blocked until the
charter or the human grants them, whatever the status.

### Card Template (`task_ledger.py new` renders it)

```markdown
---
id: AREA-001
title: One-line behavioral goal
status: draft
module: core
owner: unassigned
reviewer: verifier
depends_on: []
blocker: ""
next_step: Confirm design baseline and assign owner
design_ref: docs/design/<spec>.md#<section> @ <git-sha>
owned_paths: []
shared_touches: []
tier: ""
summary: ""
---

# AREA-001: One-line behavioral goal

## Summary (for humans)

- <summary: what changes, why it matters, how a human will know it is done>

## Goal & Non-Goals

## Read First

## Write Scope

- Exclusive paths, agreed shared paths, and stop conditions (when to park and ask).

## Acceptance Criteria

- [ ] AREA-1: A runnable behavioral check or observable contract, with its verify command.

## Current Result

- Changed: Not started.
- Verified: Not run.
- Unverified: Pending execution.
- Delivery: Unassigned.
```

---

## 6. Waves for Fan-Outs Touching Shared Contracts

Only when several parallel tasks depend on one shared contract:

1. **Freeze the contract first** in its own task (record its hash); downstream workers raise a blocker instead of
   patching frozen files.
2. **Fan out** the dependent tasks with disjoint write scopes; each worker commits on its own task branch.
3. **Integrate** one at a time on the latest base (section 3, step 5) and verify end to end.

Workers never rebuild the generated board on task branches (guaranteed merge conflicts); build it on the base
branch after integration. To onboard an existing ledger with legacy debt, wire
`task_ledger.py check --ratchet-from <base>` into the verification entry so only new broken cards fail.

```markdown
# Wave Plan: <Wave Name>

Orchestrates parallel cards only; never duplicates card status.

| Wave | Cards | Depends On | Notes |
|---|---|---|---|
| 1 Contract freeze | C0-001 | None | Freeze the shared schema; record its hash |
| 2 Parallel work | MOD-001, MOD-002 | C0-001 | Disjoint write scopes |
| 3 Integration | INT-001 | MOD-001, MOD-002 | End-to-end verification on the base |
```

---

## 7. Compaction and Cold Archive

1. **Overwrite, do not append**: on retries, overwrite `Current Result` and `summary` in place; Git holds
   chronology (`TL007` warns above 140 lines).
2. **Graduate knowledge before `done`**: durable decisions and failure modes move into designs, tests, code or
   skills; a card may then be compacted with no loss.
3. **Compact at milestones**: `task_ledger.py archive --milestone <tag>` (`--dry-run` first) folds finished cards
   into `docs/tasks/archive/<tag>.md`; archived `done` IDs still satisfy dependencies and are never reused
   (`TL001`, `TL008`, `TL009`). `TL012` warns above 30 terminal cards; the auditor's `LDG002` above 50 card files.
4. **Quarantine search**: list `docs/tasks/archive/` in `.ignore` so default searches skip it.

---

## 8. Drop-In Repository Skill (`.agents/skills/task-ledger/SKILL.md`)

```markdown
---
name: task-ledger
description: Use when creating, picking up, updating, parking, validating or accepting task cards in docs/tasks/, or when starting, inspecting or stopping an unattended dispatcher run.
---

# Task Ledger and Runs

Status lives only in each card's frontmatter (`docs/tasks/[ID].md`). Never hand-edit `docs/tasks/README.md`.

## Steps

1. **Make a task ready**: fill owner, owned_paths, tier, the human summary and numbered acceptance; settle open
   design choices in the linked design; run `python3 scripts/task_ledger.py validate docs/tasks/[ID].md`.
2. **Work a task** (worker): stay inside owned_paths, shared_touches and your card; commit on the task branch;
   tick acceptance, fill `summary`, overwrite `Current Result` with changed, verified (commands and results) and
   unverified; set `status: in_review`; never lower `tier` or edit scope fields.
3. **Stop for a human**: keep the status, set `blocker: "decision: ..."` and add `## Decision Needed` with
   Question, Options and Recommendation; or `blocker: "arbitration: ..."` when more context would resolve it.
4. **Run unattended**: `python3 scripts/dispatch.py plan`, then `run`; read the run summary it prints; answer a
   parked task with `release [ID] --answer "..."`; `stop` to start no new tasks (`stop --clear` to resume).
5. **Accept** (human): review branches awaiting acceptance, merge them, mark the card done.

## Rules

- Cards stay under 140 lines; deep traces go to `docs/tasks/notes/[ID]-[topic].md`.
- Never stack new scope onto a done card; create a new ID.
- `ready` never authorizes paid calls, real hardware or deployments.
```
