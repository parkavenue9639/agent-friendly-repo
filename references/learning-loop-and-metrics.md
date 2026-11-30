# Decision View, Learning Loop, Anti-Rot and Harness Metrics

Every miss should leave the harness harder to miss again. Without this layer, rule text grows, the same bugs
recur, and nobody can tell whether the harness is working.

## 0. The Decision View: Run Summary and Decision Queue

Coming back to a finished or running batch is where human attention is spent, so it must be cheap: the human
should need only these two views, whenever they look.

**Run summary** (one per unattended run, written by the dispatcher; `dispatch.py` prints its path and keeps it under
the Git common directory):
- Charter in force, start and end time, budget used against budget granted.
- Merged: task, change, evidence verdict, review verdict.
- Parked: task, tier that stopped it, link to its question.
- Failed or abandoned: task, last gate failure, whether a retry is safe.
- Anomalies: gate escape hatches requested, stop conditions hit, mainline state at the end.

**Decision queue entry** (one per parked task, wherever the project's ledger keeps it; with the recommended file-card
convention, `blocker: "decision: ..."` plus a `Decision Needed` section, see `task-ledger-and-dispatch.md` section 5):
- The question in one sentence, the options, the agent's recommendation and why, the evidence, the blast radius,
  and what happens if nobody answers (usually: stays parked).
- Separate "needs arbitration" (more context would resolve it; a reviewer should try first) from "needs decision"
  (needs human authority). Only the second should reach the human.

Every answer that reveals a missing rule or check is a learning signal (section 1).

---

## 1. Signals

Collect deterministically, incrementally from a cursor (the last reviewed commit, recorded in the lessons file),
so each run is cheap and idempotent. Deduplicate against learning changes already open.

| Signal | What it suggests |
| --- | --- |
| Fix or revert commits shortly after a merge on the same paths | A check or test was missing at delivery |
| High-churn files touched by many tasks | Unclear ownership, missing abstraction, or a hotspot needing a guard |
| Escape-hatch use (skip trailers, allowlist edits, test-change trailers) | A gate is wrong, too slow, or too narrow |
| Drift: paths, commands or rules named in docs and skills that no longer exist | Context rot |
| Verifier-flagged preventable findings (`LEARN:` lines collected in run summaries) | An invariant the author could not see |
| Tasks bounced back more than once | Unclear contract or missing local verification |

## 2. Promotion Ladder (Hard to Soft)

Encode each preventable miss in the same change that fixes it, at the hardest feasible level:

| Level | Form | Example |
| --- | --- | --- |
| 1. Type or API | Misuse cannot compile or be constructed | Branded scope types; one atomic port that checks authority and state together; fakes strict by default |
| 2. Deterministic check | The verification entry rejects it on first recurrence | Path-to-guard mapping, layer rule, lint rule, ratchet, shared contract suite |
| 3. Skill rule | Procedure an agent loads for that area | One line in the relevant skill, OS- and agent-neutral |
| 4. Lessons log | Domain semantics no check can see | Dated entry with evidence and the promotion considered |

Write every rule independent of operating system, directory location and agent product; concrete environments
appear only as evidence.

## 3. Trim Prose Once Mechanized

When a check reliably catches something, delete the prose that asked agents to avoid it. Skills say *how*;
checks say *must*. Rule text shrinking over time is a health signal.

## 4. Anti-Rot Routine

- **Per change**: remove what the change made obsolete (code, shims, flags, docs) in the same change.
- **Continuously**: link and path checks over docs and skills; skill drift is a failing check, not a warning.
- **Periodically**: garbage-collect merged branches and workspaces; compact or delete finished ledger entries after
  graduating durable decisions into designs, code or skills.
- **Never** keep "was / used to / now" history in docs; version control owns chronology.

## 5. Harness Metrics

Pick a few, show trends, derive them read-only from the ledger and version control.

| Dimension | Metric | Healthy direction |
| --- | --- | --- |
| Human attention | Human inputs per accepted change; per hour of agent work; size of the queue waiting on humans | Down |
| Flow | Lead time (median and p90); accepted changes per week | Lead time down, throughput steady or up |
| Quality | Rework rate (tasks bounced at least once); post-merge fix or revert rate; lesson recurrence | Down |
| Gate health | Escape-hatch count; gate latency against budget; flaky-test rate | Down, within budget |
| Worker efficiency | Unattended hours per human input; turns per task; approval friction | Unattended hours up, others down |

Beware Goodhart: a falling rework rate with falling throughput may mean tasks are being split trivially. Read
metrics together and report the limits of the data (single person, short window, partial instrumentation).

## 6. Evolving the Harness Itself

- Harness files (always-on rules, skills, hook and CI configuration, gate scripts, allowlists) are guarded:
  loosening needs human review.
- Change the harness design first, prove interception and pass-through in an isolated workspace, and update the
  affected rules and skills in the same change.
- Give harness behaviors their own acceptance IDs and tests so the harness cannot silently regress.
