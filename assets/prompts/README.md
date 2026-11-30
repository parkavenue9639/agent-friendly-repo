# Role Prompts

Host-neutral starting points for the three agent roles of the loop. Copy them into the project's
`.agents/prompts/` and adapt them: add the project's verification command, ledger conventions and hard rules, and
delete what does not apply. They are defaults, not a contract; the contract is the worker and verifier interface in
`references/task-ledger-and-dispatch.md` section 3.

| Prompt | Role | Used by |
| --- | --- | --- |
| `planner.md` | Drafts runnable tasks from an aligned design; the human promotes them | A human, interactively, during alignment |
| `worker.md` | Finishes one task inside its scope, or stops with a decision-ready question | The dispatcher's `commands.worker` |
| `verifier.md` | Judges the final revision with a fresh context; exit 0 pass, 3 escalate, other findings | The dispatcher's `commands.verifier` |

## Wiring a Headless Agent

`scripts/render_prompt.py <role>` prints the prompt with the dispatcher's environment (`$TASK_FILE`, `$TIER`, ...)
filled in; it reads `.agents/prompts/<role>.md` first and falls back to these files. The charter commands then have
this shape:

```text
worker:   <agent-cli> <headless-flag> <approval-policy> "$(python3 <skill-dir>/scripts/render_prompt.py worker)"
verifier: <agent-cli> <headless-flag> <read-only-policy> "$(python3 <skill-dir>/scripts/render_prompt.py verifier)" 2>&1 | python3 <skill-dir>/scripts/verdict_exit.py
```

Host flags change between releases; check each host's current documentation for its non-interactive mode and its
permission settings. As orientation only: Claude Code runs headless with `claude -p`, Codex CLI with `codex exec`,
Gemini CLI with `gemini -p`.

The verifier must end with the exit code the contract defines. Most agent CLIs exit 0 whenever the session
completes, so the verifier prompt asks for a last line `VERDICT: pass|escalate|findings`, and
`scripts/verdict_exit.py`, piped after the verifier as shown above, turns it into the exit code (pass 0, escalate 3,
anything else or no verdict 1).

### Wiring That Passed a Smoke Test (2026-11-30)

One task per round on a small Python repository, worker and verifier on different hosts, all merged without
human input. Flags change between releases and accounts; treat these as examples, and confirm each host with a
trivial prompt before a real run.

| Host | Worker (writes, commits) | Verifier (read-only) |
| --- | --- | --- |
| Codex CLI | `codex exec --ephemeral -s workspace-write --add-dir "$REPO_ROOT/.git" -C "$WORKSPACE" "<prompt>"` | `codex exec --ephemeral -s read-only -C "$WORKSPACE" "<prompt>"` |
| Antigravity (`agy`) | `agy --dangerously-skip-permissions -p "<prompt>"` (run in the workspace) | `agy --mode plan -p "<prompt>"` |
| LCP (`lcp`, OMP host with an approval guard) | `lcp -p --wait-async --no-session --cwd "$WORKSPACE" "<prompt>"` | `lcp -p --no-session --cwd "$WORKSPACE" "<prompt>"` |

What the test taught:

- A task workspace that is a Git worktree keeps its Git data in the main checkout's `.git`; a workspace-only sandbox
  must also allow that directory, or commits fail.
- Some modes depend on the account (`agy --mode auto` was unavailable and silently fell back); read the CLI's
  warnings in the worker log once.
- The worker must know that the final "done" status is the integrator's; without that line one host marked its own
  card done before verification.
- Verifiers told to check that tests fail without the change did run negative controls on their own.
- A short verifier round cost tens of thousands of tokens on some hosts; budget runs accordingly.

## Approval Policy

Unattended sessions cannot answer permission prompts. Prefer, in order:

1. An auditable policy that auto-approves actions inside the task workspace and fails closed on anything else
   (some hosts support rule files, hooks or a judge model for this).
2. The host's "edits allowed in the workspace" mode, with network and credentials limited.
3. Full bypass only when the workspace is isolated, holds no credentials beyond the run's grant, and the
   mechanical gates decide everything that merges.

The verifier gets a read-only policy wherever the host offers one.

## Runtime Lessons

- **No stdin**: some CLIs wait for piped input in print mode when not attached to a terminal and hang until the
  timeout; the reference dispatcher closes stdin, and hand-written wrappers should redirect `< /dev/null`.
- **Sandbox scope**: the worker must be able to write its workspace (outside the main checkout) and reach the
  services its verification needs (local databases, the issue tracker, package mirrors). A sandbox limited to the
  main checkout makes workers fail in confusing ways; widen it to exactly those, not further.
- **Sessions**: give each resident worker its own session and start a fresh one every few wakes or after a failed
  resume, so context does not grow without bound; a one-shot headless call per task needs no session at all.
- **Output**: keep a machine-readable transcript (stream or JSON output) in the run's log directory; the summary
  points to it when a task fails.
- **Rate limits**: on provider throttling, switch to other configured capacity or finish small tail edits directly
  instead of retrying in a loop.
- **Helpers inside a worker** do not inherit project rules automatically on every host: put the relevant
  `AGENTS.md` rules and the path fence in each helper's prompt.

## Using Different Models

Give the verifier a different model, or at least a different host, than the worker where possible: shared blind
spots are the main weakness of agent-on-agent review.
