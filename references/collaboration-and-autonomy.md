# Human Contract, Autonomy Boundaries, Verification and Worker Runtime

Agents can only be left alone inside boundaries that humans agreed first. This reference turns that idea into
items to settle and mechanisms to choose from. Every threshold below is an example; derive the project's own.

## Contents
1. [The Human Contract](#1-the-human-contract)
2. [Ownership and Borrowed Authority](#2-ownership-and-borrowed-authority)
3. [Autonomy Tiers and the Escalation Ladder](#3-autonomy-tiers-and-the-escalation-ladder)
4. [Independent Verification](#4-independent-verification)
5. [Unattended Runs and Resident Roles](#5-unattended-runs-and-resident-roles)
6. [Worker Runtime and Per-Person Efficiency](#6-worker-runtime-and-per-person-efficiency)

---

## 1. The Human Contract

Settle these between people before automating. Agents may draft them; humans decide them.

| Item | Question to settle | Mechanism menu (hard to soft) |
| --- | --- | --- |
| **Ownership** | Who is accountable for each area of the repository? | Machine-readable path-to-owner map (`CODEOWNERS` or a table a script parses), automatic review requests by path |
| **Cross-owner changes** | When may an agent edit another owner's area? | Written alignment on the task (direction, boundary, handoff, acceptor) before work; the change then merges in the yellow tier on the verifier's verdict, with the target owner notified; owners who want approval first mark their area red |
| **Document audiences** | Which files are agent context, which are for humans? | Declared in `AGENTS.md` and the docs index; review discipline: owners explain designs in their own words, never forward raw agent prose |
| **Task body shape** | What does a human need, what does an agent need? | Template with a short human summary (goal, why, acceptance in plain words, owner) followed by the agent contract (read-first links, exclusive write scope, numbered acceptance, verify commands, non-goals, tier) |
| **Lifecycle** | Which states exist, who moves a task between them, who closes it? | States in the ledger, typed progress events, closing rules tied to tiers |
| **Autonomy** | What may an agent do alone, what needs an owner, what needs a human decision? | Tier rules evaluated from diff and task metadata (section 3) |
| **Hygiene** | Who removes rot? | Every change leaves touched areas cleaner; obsolete code and docs deleted in the same change; periodic sweeps by the learning loop |

Record each item's **enforcement strength** honestly: *hard* (code blocks it), *semi-hard* (structure or a tool
reports it), *soft* (discipline). Push items toward hard over time; accept that some, like review discipline, stay
soft. A table of "agreement, where it lands in the repository, strength" makes the contract auditable.

## 2. Ownership and Borrowed Authority

- **Owner to task, worker to owner.** Every task has exactly one accountable human. Every autonomous worker runs
  on behalf of one human and, by default, claims only tasks assigned to that human. Widening the claim scope is
  an explicit, recorded choice.
- **Shared knowledge stays shared.** Ownership splits who decides, not who understands: architecture, shared
  contracts and cross-cutting features remain understood by all owners.
- **Cross-owner work** is a two-step protocol: humans align in writing on the task first; the agent then delivers
  in the yellow tier, where the verifier checks the change against that recorded alignment before merging and the
  target owner is notified. Without recorded alignment the change is red. An agent never infers permission from
  the absence of objection.

## 3. Autonomy Tiers and the Escalation Ladder

### Tiers

The tiers answer one question: who decides the merge. Moving that decision from a waiting human to an independent
verifier wherever authority is not needed is what makes automation both fast and safe. Both stages use all three.

| Tier | Typical criteria | Merge decided by |
| --- | --- | --- |
| **Green: self-merge** | Inside the task's own exclusive scope; no change to frozen contract semantics; no guarded files; all gates and delivery evidence pass | The gates and evidence; the worker side merges (the charter may still require a verifier pass) |
| **Yellow: verifier-merge** | Shared entrypoints, shared fixtures, additive interface changes others adapt to; another owner's area under recorded alignment | The independent verifier, judged against the design and the recorded alignment; it merges on a pass, and owners are notified to audit afterwards |
| **Red: human-decision** | Frozen contract semantics, major direction, gate loosening or escape hatches, cost or irreversible or external effects (paid model runs, real hardware, deployments, data deletion), loops that do not converge, a verifier that is unsure | A human; the agent stops and records a decision-ready question |

**Classification**: the tier declared when the task is aligned is a floor. The dispatcher raises it from the diff
using escalation paths (shared entrypoints and fixtures to yellow; guarded files, contract schemas and deployment
config to red) and, in Team, from the ownership map. Nothing lowers a tier during a run. A verifier that cannot
decide escalates to red instead of guessing.

Readiness is not authorization: a task can be fully specified and still require a human for spend or side effects.
A standing authorization (a "charter" for a batch or a resident session) states up front which green and yellow actions
are pre-approved, so agents do not ask per action.

### Escalation Ladder

```text
worker judgment
  -> isolated deep analysis (fresh context, one question, bounded)
     -> arbitration by the verifier or a peer agent (more context, not more authority)
        -> human decision (authority)
```

- Bound every rung, for example by a number of non-converging rounds on the same defect.
- Separate *needs arbitration* (resolvable with more context) from *needs decision* (needs authority). Let the
  verifier screen false blockers before a human sees them. With the recommended file-card convention these are
  `blocker: "arbitration: ..."` and `blocker: "decision: ..."` with a `Decision Needed` entry (`task-ledger-and-dispatch.md` section 5).
- A question to a human is decision-ready: the options, a recommendation, evidence and blast radius, the default
  if no answer comes.

### Closing Rules

Routine tasks may close automatically after independent verification on the integrated revision. Keep open for
human acceptance: parent epics, staged slices, high-risk work, gate changes, environment-gated evidence not yet
run, and anything needing visual or physical sign-off.

## 4. Independent Verification

- **Who**: an independent verifier, often run as a "reviewer" role; never the worker that produced the change.
- **Fresh context**: the verifier does not inherit the author's session.
- **Final artifact**: review the exact revision that will merge, with its executable evidence.
- **Bounded rounds**: round one checks full scope and core invariants; later rounds check only whether prior
  findings are closed and whether the fix diff regressed anything. No open-ended style churn.
- **Separation for risk**: on high-risk tasks the verifier is never the owner or the author.
- **Feed the loop**: preventable findings are emitted as learning signals (see `learning-loop-and-metrics.md`).

## 5. Unattended Runs and Resident Roles

Unattended runs are part of the kernel for Solo and Team alike: humans align design and task scope, workers and
verifiers run the plan without supervision, decisions wait until the human returns. Runs start whenever a batch is
ready, not at a fixed time; continuous dispatch as tasks become ready is the limit case. Check the run preconditions listed under the infrastructure table in `SKILL.md` first (the auditor reports them).

**Charter for a run**: which tiers may merge alone, time budget, parallelism, stop conditions and the commands to
run; forbidden effects live in `AGENTS.md` and in what credentials the worker environment holds. Template and the
dispatcher contract: `task-ledger-and-dispatch.md` section 3.

**Solo implementation**: one dispatcher (`scripts/dispatch.py`, or the host's loop feature meeting the same
contract) assigns tasks itself, so it needs no leases or wake bus.

**Team implementation**: each person's workers share the tracker, so the roles below need atomic claims with
leases, and a cheap gatekeeper avoids every worker polling with a model.

| Role | Job | Key mechanics |
| --- | --- | --- |
| **Gatekeeper** | Decide whether any role needs to wake | Deterministic, no model calls; polls the ledger and version control; deduplicates; wakes only when work exists |
| **Worker** | Claim, implement, deliver | Atomic claim with a lease and write-scope locks; isolated workspace; recovers its own stale claims; skips parent epics; claim scope defaults to its owner's tasks |
| **Verifier** | Verify, merge or close per tiers, arbitrate | Clean context per verification; read-only on the main checkout; unlocks downstream tasks after merge |
| **Learner** | Turn signals into promotions | Incremental from a cursor; tightenings go through the yellow tier, anything that loosens a gate is red |

Humans then appear at four points only: aligning designs and tasks, answering red decisions, auditing yellow merges
after the fact, and final acceptance with the dashboard. Provide a pause or kill switch that also pauses automatic actions when a human
interrupts.

## 6. Worker Runtime and Per-Person Efficiency

The harness can be complete and throughput still low; the last mile is each person's worker.

| Lives in the repository (host-neutral) | Lives in each host's configuration |
| --- | --- |
| Role protocols, launch commands, autonomy tiers | Model routing and fallback chains |
| Per-host adapter notes: how to start headless, permission mode, how skills load | Subagent presets and roles |
| Verification commands and delivery evidence | Approval policy and its audit trail |

**Delegation economics** (inside one worker):
- Work inline when the task is small or tightly coupled; delegate independent slices.
- Keep the leader thin: it plans, freezes seams and integrates.
- Freeze seams before fan-out: ownership of files, interfaces and error shapes, how each slice is verified.
- Run cheap checks inside slices; run the heavy gates once, in the leader, on the integrated result.
- Supervise asynchronously; on rate limits switch model rather than wait.

**Approval friction**: unattended runs need an approval policy that is auditable and fails closed (for example a
rule prefilter plus a judge). If a host can only bypass approvals entirely, compensate with an isolated workspace,
no ambient credentials and the mechanical gates.

**Role prompts**: `assets/prompts/` holds host-neutral planner, worker and verifier prompts written as goals,
boundaries and lessons from practice rather than steps, so the agent keeps its own judgment; its README covers
headless wiring, approval policy, sandbox scope and sessions.

**Measure your own worker**: human inputs per hour of agent work, turns per human input, wall time per task,
rework rate per worker. Compare before and after each runtime change.
