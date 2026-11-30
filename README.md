# agent-friendly-repo

An agent skill for turning any repository, new or existing, into one where humans spend their time aligning
designs and task scope, while workers and independent verifiers carry the work forward on their own inside the
authority the humans granted.

It is written for coding agents (Claude Code, Codex CLI, Antigravity, and other hosts that read `SKILL.md`
skills): the agent loads `SKILL.md`, reads the repository's state, and adds the missing pieces of infrastructure
beside the product code.

## The idea in one screen

**The loop: align, run, decide.** Humans settle the design and what each task may touch. A dispatcher starts
runnable tasks; workers implement them in isolated workspaces; checks and an independent verifier decide; work
merges according to its tier; anything that needs a human parks with a question they can answer quickly. Humans
come back whenever they like and read one summary. Runs are not tied to a time of day.

**Who decides a merge.**

| Tier | Typical scope | Decided by |
| --- | --- | --- |
| Green: self-merge | Inside the task's own scope | The checks and delivery evidence |
| Yellow: verifier-merge | Shared entrypoints, additive interfaces, another owner's area under that owner's recorded agreement | An independent verifier; owners audit afterwards |
| Red: human-decision | Contract meaning, direction, loosening checks, cost or irreversible effects, unclear cases | A human |

The tier set during alignment is a floor: what the diff touches can raise it, nothing lowers it.

**Fixed questions, free answers.** What each piece of infrastructure must guarantee is fixed (for example, the
task ledger must tell which tasks are runnable, what each may touch, who decides its merge, what comes first, how
it ended, and who owns it). How a project answers is its own: every state name, template, prompt and script here is
a recommended default to adapt or replace.

**One kernel, two stages.** Solo (one human directing many agents) and Team (several humans) share the same kernel;
Team adds a human contract (ownership, cross-owner agreement) and heavier shared infrastructure.

## What is inside

```text
SKILL.md                      the skill: core loop, tiers, 13 infrastructure items, how to approach a repository
references/                   loaded on demand: AGENTS.md templates, ledger and dispatcher contract, autonomy and
                              review, isolation, verification and gate protection, learning loop and metrics
assets/prompts/               planner, worker and verifier prompts (goals, boundaries, lessons; no scripted steps)
scripts/audit_repo_harness.py readiness audit: rates the 13 items, names the next one to build
scripts/task_ledger.py        file-card task ledger and its readiness, decision and tier rules
scripts/dispatch.py           reference single dispatcher: workspaces, tiers, serialized merges, PR mode, run summary
scripts/render_prompt.py      fills a role prompt with the dispatcher's environment
scripts/verdict_exit.py       maps a verifier's `VERDICT:` line to the dispatcher's exit-code contract
scripts/tests/                unit and end-to-end tests with fake agents
```

Scripts need Python 3.9+ and only the standard library. The dispatcher runs on macOS and Linux.

## Install

Clone it into a directory your agent host reads skills from, for example:

```sh
git clone https://github.com/parkavenue9639/agent-friendly-repo ~/.agents/skills/agent-friendly-repo
# hosts that read ~/.claude/skills:
ln -s ~/.agents/skills/agent-friendly-repo ~/.claude/skills/agent-friendly-repo
```

Or vendor it into a project under `.agents/skills/agent-friendly-repo`.

## Use

Ask your agent to make the repository agent-friendly, or start from the audit yourself:

```sh
python3 scripts/audit_repo_harness.py /path/to/repo            # add --mode solo|team if the guess is wrong
```

A first unattended run in a Solo project usually needs: an `AGENTS.md` with commands, hard rules and the three
tiers; one verification command; two or three runnable task cards (`scripts/task_ledger.py init` / `new`); the role
prompts copied to `.agents/prompts/`; a run charter at `.agents/run-charter.json`; then

```sh
python3 scripts/dispatch.py plan     # what would start, and why the rest would not
python3 scripts/dispatch.py run      # a supervised small batch first
```

See `SKILL.md` and `references/task-ledger-and-dispatch.md` for the charter format and the worker and verifier
contracts, and `assets/prompts/README.md` for wiring headless agent CLIs.

## Status

- Unit and end-to-end tests: `python3 -m unittest discover -s scripts/tests`.
- Smoke-tested with real agents: Codex CLI, Antigravity and an OMP-based host, each acting as worker and as
  verifier for another, on a small repository; all three rounds merged without human input.
- Not yet exercised with real agents: parking for a human decision, fix rounds, arbitration, several real workers in
  parallel, and pull-request mode against a hosted platform (tested against a local bare remote).
- Agent CLI flags change between releases and accounts; check your host's documentation.

## License

MIT
