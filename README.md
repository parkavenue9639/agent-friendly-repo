<div align="center">

# agent-friendly-repo

**English** · [简体中文](README.zh-CN.md) · [日本語](README.ja.md)

An agent skill that turns any repository into one where **humans align designs and scope**, while **workers and
independent verifiers carry the work forward on their own**, inside the authority the humans granted.

![License: MIT](https://img.shields.io/badge/license-MIT-1D5C54)
![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-1D5C54)
![Dependencies: none](https://img.shields.io/badge/dependencies-none-1D5C54)
![Agent skill](https://img.shields.io/badge/format-agent%20skill-A2521F)

<img src="docs/images/loop.en.svg" width="900" alt="The loop: humans align design and scope; workers and an independent verifier run the tasks unattended; humans decide on a summary and parked questions; answers and lessons feed the next batch.">

</div>

## Why

The better coding agents get, the busier their humans become: watching long sessions, clicking approvals, answering
the same questions, cleaning up merges that should never have landed. The missing piece is rarely the model. It is
the repository around it: what the agent may touch, who decides when work is good enough, where a question goes
when the agent should stop, and how a mistake turns into a rule.

This skill gives a coding agent that missing piece. Pointed at a new or existing repository, it reads the current
state, finds the gaps, and builds the infrastructure **beside the product code** until the work runs like this:
humans spend their time on design and scope; everything else advances unattended; humans come back to one summary
and a short list of decisions.

## See it run

<img src="docs/images/demo.svg" width="900" alt="Terminal replay of the smoke test: the audit lists missing pieces, the dispatcher plans which tasks start, and the run summary shows a yellow-tier task merged on the independent verifier's verdict.">

<sub>A replay of real output from the smoke test, with some rows omitted and long paths shortened: the audit shows what
is missing, the dispatcher plans what starts, and the run summary shows a yellow-tier task merged on the independent
verifier's verdict.</sub>

## How it works

### The loop: align, run, decide

```mermaid
flowchart LR
    A["<b>Align</b><br/>humans settle design,<br/>task scope and tiers"] --> R["<b>Run</b><br/>dispatcher · workers ·<br/>checks · verifier"]
    R --> D["<b>Decide</b><br/>humans read one summary<br/>and the parked questions"]
    D -- "answers, lessons" --> A
```

Runs are not tied to a time of day. A batch can start the moment it is ready, overlap with the human's own work,
or run continuously. Drafts are never picked up, and a run never starts a task that overlaps files the human is
editing.

### Who decides a merge

Safety and throughput come from the same move: replace "wait for a human" with an **independent verifier**
wherever authority is not needed, and keep humans for what needs authority.

| Tier | Typical scope | Merge decided by |
| --- | --- | --- |
| 🟢 **self-merge** | Inside the task's own scope; no shared contract meaning; no guarded files | The checks and delivery evidence |
| 🟡 **verifier-merge** | Shared entrypoints and fixtures, additive interfaces others adapt to, another owner's area under that owner's recorded agreement | An independent verifier; owners are notified and audit afterwards |
| 🔴 **human-decision** | Contract meaning, direction, loosening checks, cost or irreversible effects, loops that do not converge, a verifier that is unsure | A human; for another owner's area, that owner |

```mermaid
flowchart TD
    A["Worker commits on the task branch"] --> B{"In scope? Checks and<br/>delivery evidence pass?"}
    B -- "no" --> F["Findings back to the worker<br/>(bounded fix rounds)"]
    F --> A
    B -- "yes" --> C["Tier = floor set during alignment,<br/>raised by what the diff touches"]
    C -- "green" --> G["Merge"]
    C -- "yellow" --> V{"Independent verifier"}
    V -- "pass" --> Y["Merge, notify owners"]
    V -- "findings" --> F
    V -- "escalate" --> H
    C -- "red" --> H["Park with a decision-ready<br/>question for a human"]
```

The tier set during alignment is a **floor**: touching shared entrypoints raises it to yellow, touching guarded
files raises it to red, and nothing, including the worker, can lower it.

### What one run looks like

```mermaid
sequenceDiagram
    participant H as Human
    participant D as Dispatcher
    participant W as Worker
    participant V as Verifier
    participant B as Base branch
    H->>D: runnable tasks and a run charter
    D->>W: one task, in its own branch and workspace
    W->>D: commits (or a parked question)
    D->>D: scope check, verification command
    D->>V: final revision and its tier
    V-->>D: pass, findings, or escalate
    D->>B: rebase, re-check, merge one at a time
    D-->>H: run summary, parked questions first
```

## Fixed questions, free answers

Every piece of infrastructure here exists to answer a fixed question. The **answers** belong to each project: every
state name, field, template, prompt and script in this repository is a recommended default to adapt or replace. A
project with its own issue tracker, labels or agent loop keeps them and maps them onto the questions.

The kernel is the same for one human directing many agents (**Solo**) and for several humans (**Team**). Team adds a
human contract (ownership, agreement before agents edit another owner's area) and moves each piece to shared
infrastructure. Every piece starts in its thinnest form and thickens only when the thin form breaks.

## The 13 pieces of infrastructure

| # | Piece | Solo: build to | Team: build to |
| --- | --- | --- | --- |
| I1 | Agent context | Short `AGENTS.md`, skills for recurring procedures, docs with current design only | Ownership summary, per-area routing, link checks |
| I2 | Task ledger and contracts | Anything that answers the ledger questions; default: task cards plus a validator | The team's tracker with templates, closed labels, typed comments |
| I3 | Charter and tiers | Tiers and forbidden effects in `AGENTS.md`; a run charter with budgets and escalation paths | Cross-owner escalation from the ownership map; per-area opt-out |
| I4 | Dispatcher | Reference `dispatch.py` or a host loop; local merges or pull requests | Resident workers, a verifier role, a model-free gatekeeper, leases and locks |
| I5 | Workspace isolation | One task, one branch, one workspace outside the checkout | Orphan audit, teardown by exact name |
| I6 | Verification entry | One command: fast scope on commit, full scope before merge; offline fakes | CI with branch protection, affected-test selection, ratchets |
| I7 | Delivery evidence | Claimed acceptance matched to tests; skipped checks listed | A grow-only record of tested acceptance |
| I8 | Independent verifier | Fresh-context verification of the final revision, bounded rounds, ideally another model | A verifier role that merges yellow work and arbitrates |
| I9 | Gate self-protection | Guarded files are red; loosening is a human decision | Loosening detected mechanically; non-skippable core |
| I10 | Decision queue and summary | Parked tasks state the question, options and a recommendation; one summary per run | Labels, a live dashboard, per-person queues |
| I11 | Learning loop | Lessons promoted code-first: type, check, skill, lesson | Signal collection, a retro role, trend metrics |
| I12 | Human contract | Not needed with one decision-maker | Ownership, cross-owner agreement, document audiences |
| I13 | Worker runtime | Headless command, auditable approval policy, model choice | Tuned per person; host-neutral notes in the repository |

## Getting started

### 1. Install

Clone into a directory your agent host loads skills from, or vendor it into a project:

```sh
git clone https://github.com/parkavenue9639/agent-friendly-repo ~/.agents/skills/agent-friendly-repo
ln -s ~/.agents/skills/agent-friendly-repo ~/.claude/skills/agent-friendly-repo   # hosts that read ~/.claude/skills
```

### 2. Read the repository's state

Ask your agent to make the repository agent-friendly, or run the audit yourself. It rates each piece, names the next
one to build, and says which preconditions for unattended runs it can confirm. A real report from a small project:

```text
$ python3 scripts/audit_repo_harness.py --mode solo /path/to/repo
Kernel readiness (I-items as in SKILL.md):
  I1   Agent context                      ok
  I2   Task ledger and contracts          thin
  I3   Charter and autonomy tiers         ok
  I4   Dispatcher                         ok
  I5   Workspace isolation                ok
  I6   Verification entry and self-test   missing
  I7   Delivery evidence                  by hand  - review: acceptance items tied to runnable checks
  ...
Next to build: I6 Verification entry and self-test (CMD002, GRD001)
Unattended-run preconditions: 3/9 met; unmet: Tasks carry full contracts, Correctness decided by checks
```

### 3a. Existing project: map, adapt, fill gaps

| Often already there | Serves | Adapt, do not replace |
| --- | --- | --- |
| Issue tracker with its own states and labels | I2, I10 | Answer the ledger questions with its labels; map file cards through the charter's `ledger` block |
| CI pipeline, `make check`, hooks | I6 | The verification command is what CI already runs |
| `CODEOWNERS`, team areas | I3, I12 | Becomes the owners map and cross-owner escalation |
| Pull-request review, branch protection | I8, I9 | The verifier merges through the platform (`merge_mode: pr`) |
| An existing agent loop or role skills | I4, I8 | Check them against the dispatcher contract and keep them |

### 3b. New project: the shortest path to a first unattended run

1. `AGENTS.md` with commands, hard rules, the three tiers and forbidden effects.
2. One verification command, wired into the commit hook.
3. `python3 scripts/task_ledger.py init`, then two or three small runnable cards.
4. `assets/prompts/` copied to `.agents/prompts/` and adapted.
5. `.agents/run-charter.json` with worker, verify and verifier commands.
6. `python3 scripts/dispatch.py plan`, then a supervised `run` with a small `max_tasks`.

## Role prompts that leave agents room to think

`assets/prompts/` holds three host-neutral prompts. Each states a **goal**, the **interface** the run relies on,
the **boundaries**, and **lessons from practice**, and deliberately no step-by-step procedure, so the agent keeps
its own judgment.

| Prompt | Role | In one line |
| --- | --- | --- |
| `planner.md` | Turns an aligned design into runnable tasks | Surface every unsettled choice; split for disjoint scopes; the human decides |
| `worker.md` | Delivers one task inside its scope | Read before editing; stop with evidence when the premises break; leave "done" to the integrator |
| `verifier.md` | Judges the final revision with a fresh context | Try to falsify, not redo; findings need a trigger and evidence; escalate when unsure |

`scripts/render_prompt.py` fills a prompt with the run's environment, and `scripts/verdict_exit.py` maps a
verifier's final `VERDICT:` line to the exit code the dispatcher reads.

## Field-tested

Three rounds on a small repository, one task each, worker and verifier on different hosts. All three merged without
human input.

| Round | Task | Worker | Verifier | Outcome |
| --- | --- | --- | --- | --- |
| A | green | Codex CLI | Antigravity | merged on the checks' verdict, 2.5 min |
| B | yellow | Antigravity | OMP-based host | merged on the verifier's verdict, 2.8 min |
| C | green, depends on A | OMP-based host | Codex CLI | merged on the checks' verdict, 2.6 min |

Two verifiers ran negative controls on their own (re-running the new test against the old code). The rounds also
exposed three problems that are now fixed: a CLI that waits for stdin in print mode, agent CLIs that always exit 0,
and a worker that marked its own task done before verification.

## Repository layout

```text
SKILL.md                       the skill: loop, tiers, 13 pieces, how to approach a repository
references/                    loaded on demand: templates, ledger and dispatcher contract, autonomy,
                               isolation, verification, learning loop
assets/prompts/                planner, worker and verifier prompts, host wiring notes
scripts/audit_repo_harness.py  readiness audit
scripts/task_ledger.py         file-card task ledger and its rules
scripts/dispatch.py            reference dispatcher: workspaces, tiers, serialized merges, PR mode
scripts/render_prompt.py       role prompt renderer
scripts/verdict_exit.py        verifier verdict to exit code
scripts/tests/                 unit and end-to-end tests with fake agents
docs/images/                   README diagrams and their generators
```

Scripts need Python 3.9+ and only the standard library; the dispatcher runs on macOS and Linux.

## Status

- Tests: `python3 -m unittest discover -s scripts/tests`.
- Not yet exercised with real agents: parking for a decision, fix rounds, arbitration, several real workers in
  parallel, and pull-request mode against a hosted platform (tested against a local bare remote).
- Agent CLI flags change between releases and accounts; check your host's documentation.

Issues and pull requests are welcome. Please keep changes host-neutral and run the tests.

## License

[MIT](LICENSE)
