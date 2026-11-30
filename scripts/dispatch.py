#!/usr/bin/env python3
"""Reference dispatcher for unattended runs over file task cards (the Solo form of the kernel).

One dispatcher per repository assigns tasks itself, so no leases are needed. It reads runnable cards
from the base branch, respects dependencies and disjoint write scopes, runs a worker, the verification
command and an independent verifier in an isolated workspace per task, and merges one at a time after
re-verifying on the latest base. Who decides a merge follows the task's tier, raised (never lowered)
by what the diff touches:

  self-merge      green   the gates decide (plus the verifier unless the charter turns that off)
  verifier-merge  yellow  the independent verifier decides; area owners are notified
  human-decision  red     kept for a human; for another owner's area, that owner

The card lifecycle is the project's own: the charter's `ledger` block maps the project's status
names and parking conventions onto the few questions the dispatcher needs answered. The defaults
follow the recommended scheme of `task_ledger.py`. With `merge_mode: pr` the base of truth is the remote branch: work is pushed and
merged through change requests via the charter's open_pr / pr_checks / merge_pr commands (environment adds PR,
PR_TITLE, PR_BODY_FILE; pr_checks exits 0 passed, 2 pending, other failed), so any hosting platform works.
Python 3.9+ standard library only (POSIX).

Subcommands: plan, run, status, release, stop.

Worker contract (environment: TASK_ID, TASK_TITLE, TASK_FILE, TASK_BRANCH, WORKSPACE, BASE_BRANCH,
REPO_ROOT, RUN_ID, RUN_CHARTER, ROUND, FEEDBACK_FILE, ANSWER_FILE, TIER):
  - commit on the task branch; touch only owned_paths, shared_touches, its own card and its notes;
  - complete the card the way the project's ledger expects;
  - never lower `tier`; scope and the tier floor come from the base card anyway;
  - to stop, set `blocker` with a decision or arbitration prefix (charter `ledger`); on a later round
    read FEEDBACK_FILE / ANSWER_FILE and clear the blocker.

Verifier contract (same environment plus MODE=verify|arbitration, INCREMENTAL, PREVIOUS_FINDINGS, BLOCKER):
  exit 0 = pass (in arbitration mode: stdout is guidance for the worker); exit 3 = escalate to the
  area owner or a human; any other exit = findings on stdout, fed back to the worker for a fix round.
"""

from __future__ import annotations

import argparse
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from contextlib import contextmanager
from dataclasses import dataclass, field
import datetime as dt
import fcntl
import fnmatch
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import task_ledger as tl  # noqa: E402

TIER_ORDER = ("self-merge", "verifier-merge", "human-decision")
VERIFIER_ESCALATE_CODE = 3
OUTPUT_TAIL = 4000
HANDLED_STATES = {"running", "parked", "failed", "awaiting"}
# Paths whose change can weaken the run's own checks; always red unless the charter opts out.
DEFAULT_GUARDED = [
    ".agents/run-charter.json", ".githooks", ".husky", "lefthook.yml", ".lefthook.yml",
    ".pre-commit-config.yaml", ".github/workflows", ".gitlab-ci.yml",
]
COMMAND_KEYS = ("worker", "verify", "verifier", "workspace_setup", "post_merge", "notify",
                "open_pr", "pr_checks", "merge_pr")
LEDGER_DEFAULTS = {
    "runnable": ["ready"],          # statuses a run may start
    "active": ["in_progress"],      # statuses whose write scope is locked
    "done": ["done"],               # statuses that satisfy dependencies
    "on_merge": "done",             # status written in the merge commit ("" leaves the card as is)
    "decision_prefixes": ["decision:"],
    "arbitration_prefixes": ["arbitration:"],
    "strict": True,                 # apply task_ledger.py's rules (skip cards with findings, check completion)
}
DEFAULT_CHARTER: dict = {
    "tasks_dir": "docs/tasks",
    "base_branch": "main",
    "branch_prefix": "task/",
    "workspace_root": "",
    "max_parallel": 2,
    "max_tasks": 10,
    "time_budget_minutes": 240,
    "task_timeout_minutes": 90,
    "merge_tiers": ["self-merge", "verifier-merge"],
    "verifier_on_self_merge": True,
    "max_fix_rounds": 1,
    "stop_after_consecutive_failures": 3,
    "escalate": {"verifier-merge": [], "human-decision": []},
    "default_guarded": True,
    "owners": {},
    "advance_checked_out_base": True,
    "merge_mode": "local",          # local: fast-forward the base here; pr: push and merge through change requests
    "remote": "origin",
    "pr_poll_seconds": 30,
    "ledger": dict(LEDGER_DEFAULTS),
    "commands": {k: "" for k in COMMAND_KEYS},
}
NESTED = ("commands", "escalate", "ledger")
PLACEHOLDER_RE = re.compile(r"<[A-Za-z][^<>]{2,}>")


class CharterError(Exception):
    pass


# --------------------------------------------------------------------------- small helpers


def now_iso() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def git(args: list[str], cwd: Path, check: bool = True) -> subprocess.CompletedProcess:
    proc = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)
    if check and proc.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed in {cwd}: {proc.stderr.strip() or proc.stdout.strip()}")
    return proc


def norm(path: str) -> str:
    """One path syntax everywhere: relative POSIX path, no leading ./ or /, no trailing /."""
    p = path.strip().replace("\\", "/").lstrip("/")
    return tl.normalize_repo_path(p) if p else p


def norm_paths(paths: list[str]) -> list[str]:
    return [norm(p) for p in paths if p.strip() and p.strip().lower() not in tl.EMPTY_TOKENS]


def path_matches(path: str, pattern: str) -> bool:
    """Patterns are path prefixes (a directory or a file), or fnmatch globs where `*` also crosses `/`."""
    pattern = norm(pattern)
    if any(ch in pattern for ch in "*?["):
        return fnmatch.fnmatchcase(path, pattern)
    return path == pattern or path.startswith(pattern + "/")


def overlaps(a: list[str], b: list[str]) -> bool:
    return any(tl.paths_overlap(x, y) for x in a for y in b)


def raise_tier(tier: str, level: str) -> str:
    return level if TIER_ORDER.index(level) > TIER_ORDER.index(tier) else tier


def split_z(output: str) -> list[str]:
    return [p for p in output.split("\0") if p]


def set_frontmatter_value(text: str, key: str, value: str) -> str:
    end = text.find("\n---", 4)
    head, rest = text[: end + 1], text[end + 1 :]
    pattern = re.compile(rf"^{re.escape(key)}:.*$", re.M)
    head = pattern.sub(f"{key}: {value}", head, count=1) if pattern.search(head) else head + f"{key}: {value}\n"
    return head + rest


def pid_alive(pid: object) -> bool:
    if not isinstance(pid, int) or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def kill_group(pgid: object) -> None:
    if not isinstance(pgid, int) or pgid <= 0:
        return
    for sig, pause in ((signal.SIGTERM, 3.0), (signal.SIGKILL, 0.0)):
        try:
            os.killpg(pgid, sig)
        except OSError:
            return
        deadline = time.time() + pause
        while time.time() < deadline:
            try:
                os.killpg(pgid, 0)
            except OSError:
                return
            time.sleep(0.1)


def run_shell(cmd: str, cwd: Path, env: dict, timeout: float, on_start=None) -> tuple[int, str]:
    """Run a shell command in its own process group so a timeout kills everything it started."""
    # stdin is closed: some agent CLIs wait for piped input in print mode and would hang until the timeout.
    proc = subprocess.Popen(cmd, shell=True, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True, start_new_session=True)
    if on_start:
        on_start(proc.pid)
    try:
        out, _ = proc.communicate(timeout=max(1.0, timeout))
        return proc.returncode, (out or "")[-OUTPUT_TAIL:]
    except subprocess.TimeoutExpired:
        kill_group(proc.pid)
        out, _ = proc.communicate()
        return 124, f"[timeout after {int(timeout)}s]\n{(out or '')[-OUTPUT_TAIL:]}"


# --------------------------------------------------------------------------- charter


def _is_str_list(value: object) -> bool:
    return isinstance(value, list) and all(isinstance(v, str) for v in value)


def validate_charter(c: dict) -> list[str]:
    errors: list[str] = []
    unknown = sorted(set(c) - set(DEFAULT_CHARTER))
    if unknown:
        errors.append(f"unknown key(s): {', '.join(unknown)}")
    for key in ("tasks_dir", "base_branch", "branch_prefix", "workspace_root"):
        if not isinstance(c.get(key), str):
            errors.append(f"{key} must be a string")
    for key, low in (("max_parallel", 1), ("max_tasks", 1), ("max_fix_rounds", 0),
                     ("stop_after_consecutive_failures", 1)):
        if not isinstance(c.get(key), int) or isinstance(c.get(key), bool) or c[key] < low:
            errors.append(f"{key} must be an integer >= {low}")
    if c.get("merge_mode") not in ("local", "pr"):
        errors.append("merge_mode must be local or pr")
    if not isinstance(c.get("remote"), str) or not c.get("remote"):
        errors.append("remote must be a non-empty string")
    for key in ("time_budget_minutes", "task_timeout_minutes", "pr_poll_seconds"):
        if not isinstance(c.get(key), (int, float)) or isinstance(c.get(key), bool) or c[key] <= 0:
            errors.append(f"{key} must be a positive number")
    for key in ("verifier_on_self_merge", "default_guarded", "advance_checked_out_base"):
        if not isinstance(c.get(key), bool):
            errors.append(f"{key} must be true or false")
    tiers = c.get("merge_tiers")
    if not isinstance(tiers, list) or any(t not in ("self-merge", "verifier-merge") for t in tiers):
        errors.append("merge_tiers must be a list drawn from self-merge, verifier-merge (red never merges alone)")
    esc = c.get("escalate")
    if not isinstance(esc, dict) or set(esc) - {"verifier-merge", "human-decision"} or not all(
            _is_str_list(v) for v in esc.values()):
        errors.append('escalate must be {"verifier-merge": [paths], "human-decision": [paths]}')
    owners = c.get("owners")
    if not isinstance(owners, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in owners.items()):
        errors.append('owners must map path prefixes to owner names, e.g. {"services/billing": "alice"}')
    led = c.get("ledger")
    if not isinstance(led, dict) or set(led) - set(LEDGER_DEFAULTS):
        errors.append(f"ledger accepts only the keys {', '.join(LEDGER_DEFAULTS)}")
    else:
        for key in ("runnable", "active", "done", "decision_prefixes", "arbitration_prefixes"):
            if not _is_str_list(led.get(key)):
                errors.append(f"ledger.{key} must be a list of strings")
        if not isinstance(led.get("on_merge"), str) or not isinstance(led.get("strict"), bool):
            errors.append("ledger.on_merge must be a string and ledger.strict true or false")
    cmds = c.get("commands")
    if not isinstance(cmds, dict) or set(cmds) - set(COMMAND_KEYS) or not all(isinstance(v, str) for v in cmds.values()):
        errors.append(f"commands must be strings under the keys {', '.join(COMMAND_KEYS)}")
    else:
        for key, value in cmds.items():
            if PLACEHOLDER_RE.search(value):
                errors.append(f"commands.{key} still contains a template placeholder: {value!r}")
    if isinstance(c.get("workspace_root"), str) and PLACEHOLDER_RE.search(c["workspace_root"]):
        errors.append("workspace_root still contains a template placeholder")
    leftovers = [v for v in (esc or {}).values() if isinstance(v, list) for v in v if isinstance(v, str)]
    leftovers += [x for kv in (owners or {}).items() for x in kv if isinstance(x, str)] if isinstance(owners, dict) else []
    if any(PLACEHOLDER_RE.search(v) for v in leftovers):
        errors.append("escalate or owners still contain template placeholders")
    return errors


def load_charter(root: Path, path_arg: str | None) -> tuple[dict, Path | None]:
    charter = json.loads(json.dumps(DEFAULT_CHARTER))
    path = Path(path_arg).expanduser().resolve() if path_arg else root / ".agents" / "run-charter.json"
    if not path.is_file():
        if path_arg:
            raise CharterError(f"charter not found: {path}")
        return charter, None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise CharterError(f"{path} is not valid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise CharterError(f"{path} must contain a JSON object")
    for key in NESTED:
        if isinstance(data.get(key), dict):
            merged = dict(charter[key])
            merged.update(data.pop(key))
            charter[key] = merged
    charter.update(data)
    errors = validate_charter(charter)
    if errors:
        raise CharterError(f"invalid charter {path}:\n  - " + "\n  - ".join(errors))
    return charter, path


def workspace_root(root: Path, charter: dict) -> Path:
    configured = charter.get("workspace_root", "").strip()
    p = Path(os.path.expanduser(configured)) if configured else Path.home() / ".agent-workspaces" / root.name
    p = p.resolve()
    if p == root or root in p.parents:
        raise CharterError(f"workspace_root {p} is inside the checkout {root}; choose a directory outside it")
    return p


def base_ref(charter: dict) -> str:
    """Where truth lives: the local base branch, or the remote one when changes merge through change requests."""
    if charter["merge_mode"] == "pr":
        return f"{charter['remote']}/{charter['base_branch']}"
    return charter["base_branch"]


def fetch_base(root: Path, charter: dict) -> None:
    if charter["merge_mode"] == "pr":
        git(["fetch", "--quiet", charter["remote"], charter["base_branch"]], root, check=False)


def guarded_patterns(charter: dict) -> list[str]:
    extra = list(charter["escalate"].get("human-decision", []))
    return (DEFAULT_GUARDED + extra) if charter["default_guarded"] else extra


def has_prefix(text: str, prefixes: list[str]) -> bool:
    low = text.strip().lower()
    return any(low.startswith(p.lower()) for p in prefixes)


# --------------------------------------------------------------------------- state (cross-process safe)


class State:
    """Dispatcher-local state under the Git common dir: never committed, shared by worktrees."""

    def __init__(self, root: Path):
        common = Path(git(["rev-parse", "--git-common-dir"], root).stdout.strip())
        self.dir = (common if common.is_absolute() else (root / common)).resolve() / "agent-dispatch"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.path = self.dir / "state.json"
        self.thread_lock = threading.Lock()

    @contextmanager
    def _locked(self):
        with self.thread_lock, open(self.dir / "state.lock", "a+") as fh:
            fcntl.flock(fh, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(fh, fcntl.LOCK_UN)

    def _load(self) -> dict:
        if self.path.is_file():
            try:
                return json.loads(self.path.read_text(encoding="utf-8"))
            except ValueError:
                pass
        return {"tasks": {}}

    @property
    def tasks(self) -> dict:
        with self._locked():
            return self._load().get("tasks", {})

    def get(self, task_id: str) -> dict:
        return dict(self.tasks.get(task_id, {}))

    def set(self, task_id: str, **fields) -> None:
        with self._locked():
            data = self._load()
            entry = data.setdefault("tasks", {}).setdefault(task_id, {})
            for key, value in fields.items():
                if value is None:
                    entry.pop(key, None)
                else:
                    entry[key] = value
            entry["updated"] = now_iso()
            tmp = self.path.with_name(f"state.{os.getpid()}.{threading.get_ident()}.tmp")
            tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
            tmp.replace(self.path)

    def recover_interrupted(self) -> list[str]:
        """Tasks left 'running' by a dispatcher that is gone: stop their leftover processes, resume later."""
        recovered = []
        for tid, entry in self.tasks.items():
            if entry.get("state") == "running" and not pid_alive(entry.get("dispatcher_pid")):
                kill_group(entry.get("pgid"))
                self.set(tid, state="interrupted", pgid=None)
                recovered.append(tid)
        return recovered


@contextmanager
def run_lock(state: State):
    lock = state.dir / "run.lock"
    for _ in range(2):
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            break
        except FileExistsError:
            try:
                pid = int(lock.read_text().strip() or 0)
            except (OSError, ValueError):
                pid = 0
            if pid_alive(pid):
                raise CharterError(f"another dispatcher (pid {pid}) is running in this repository")
            lock.unlink(missing_ok=True)
    else:
        raise CharterError("could not acquire the run lock")
    os.write(fd, str(os.getpid()).encode())
    os.close(fd)
    try:
        yield
    finally:
        lock.unlink(missing_ok=True)


# --------------------------------------------------------------------------- selection


@dataclass
class Selection:
    start: list = field(default_factory=list)
    skipped: list = field(default_factory=list)  # (task_id, reason)


def human_locked_paths(root: Path, base: str, ref: str) -> list[str]:
    """The human's uncommitted files, and what their current branch changes, are off limits to the run."""
    paths: list[str] = []
    tokens = split_z(git(["status", "--porcelain", "-z"], root, check=False).stdout)
    i = 0
    while i < len(tokens):
        entry = tokens[i]
        paths.append(norm(entry[3:]))
        if entry[:1] in ("R", "C") and i + 1 < len(tokens):
            paths.append(norm(tokens[i + 1]))
            i += 1
        i += 1
    head = git(["rev-parse", "--abbrev-ref", "HEAD"], root, check=False).stdout.strip()
    if head and head != base:
        diff = git(["diff", "--name-only", "--no-renames", "-z", f"{ref}...HEAD"], root, check=False).stdout
        paths.extend(norm(p) for p in split_z(diff))
    return paths


def select(root: Path, charter: dict, state: State, busy_paths: list[str], slots: int,
           exclude: frozenset = frozenset()) -> Selection:
    sel = Selection()
    led = charter["ledger"]
    base, ref, tasks_dir = charter["base_branch"], base_ref(charter), norm(charter["tasks_dir"])
    cards, findings, _, _, archived = tl.load_git_ledger(root, tasks_dir, ref)
    blocking: dict[str, set[str]] = {}
    if led["strict"]:
        for f in findings:
            if f.blocking:
                blocking.setdefault(f.card_id, set()).add(f.check_id)
    states = state.tasks
    done = {c.id for c in cards if c.status in led["done"]}
    done |= {cid for cid, st in archived.items() if st in led["done"]}
    done |= {cid for cid, e in states.items() if e.get("state") == "merged"}
    taken = list(busy_paths)
    taken += [p for c in cards if c.status in led["active"] for p in norm_paths(c.owned_paths + c.shared_touches)]
    human = human_locked_paths(root, base, ref)
    for card in sorted(cards, key=lambda c: c.id):
        if card.status not in led["runnable"] or card.id in exclude:
            continue
        entry = states.get(card.id, {})
        scope = norm_paths(card.owned_paths + card.shared_touches)
        waiting = [d for d in card.depends_on if d not in done]
        if entry.get("state") in HANDLED_STATES:
            sel.skipped.append((card.id, f"already {entry['state']}: {entry.get('reason', '')} (release to retry)"))
        elif card.blocker:
            sel.skipped.append((card.id, f"blocked: {card.blocker}"))
        elif card.id in blocking:
            sel.skipped.append((card.id, f"ledger findings {', '.join(sorted(blocking[card.id]))}"))
        elif not scope:
            sel.skipped.append((card.id, "no write scope declared (owned_paths)"))
        elif waiting:
            sel.skipped.append((card.id, f"waiting on {', '.join(waiting)}"))
        elif overlaps(scope + [f"{tasks_dir}/{card.id}.md"], human):
            sel.skipped.append((card.id, "write scope or card overlaps the human's uncommitted work"))
        elif overlaps(scope, taken):
            sel.skipped.append((card.id, "write scope overlaps running or in-progress work"))
        elif len(sel.start) >= slots:
            sel.skipped.append((card.id, "waiting for a free slot"))
        else:
            sel.start.append(card)
            taken.extend(scope)
    return sel


# --------------------------------------------------------------------------- one task


@dataclass
class Outcome:
    task_id: str
    title: str
    state: str  # merged | awaiting | parked | failed
    reason: str
    detail: str = ""
    branch: str = ""


class Dispatcher:
    def __init__(self, root: Path, charter: dict, charter_path: Path | None, state: State):
        self.root = root
        self.charter = charter
        self.led = charter["ledger"]
        self.charter_path = charter_path
        self.state = state
        self.base = charter["base_branch"]
        self.base_ref = base_ref(charter)
        self.pr_mode = charter["merge_mode"] == "pr"
        self.last_fetch = 0.0
        self.tasks_dir = norm(charter["tasks_dir"])
        self.ws_root = workspace_root(root, charter)
        self.run_id = f"{dt.datetime.now().strftime('%Y%m%dT%H%M%S')}-{os.getpid()}"
        self.merge_lock = threading.Lock()
        self.started_at = time.time()
        self.deadline = self.started_at + float(charter["time_budget_minutes"]) * 60
        self.feedback_dir = state.dir / "feedback" / self.run_id
        self.feedback_dir.mkdir(parents=True, exist_ok=True)
        self.anomalies: list[str] = []
        self.learnings: list[str] = []

    # -- environment and processes

    def env_for(self, card, ws: Path, **extra: str) -> dict:
        env = dict(os.environ)
        env.update(
            TASK_ID=card.id, TASK_TITLE=card.title, TASK_FILE=str(ws / self.tasks_dir / f"{card.id}.md"),
            TASK_BRANCH=self.charter["branch_prefix"] + card.id, WORKSPACE=str(ws), BASE_BRANCH=self.base, BASE_REF=self.base_ref,
            REPO_ROOT=str(self.root), RUN_ID=self.run_id, RUN_CHARTER=str(self.charter_path or ""),
            ROUND="0", FEEDBACK_FILE="", ANSWER_FILE="", TIER="", MODE="", INCREMENTAL="0",
            PREVIOUS_FINDINGS="", BLOCKER="",
        )
        env.update(extra)
        return env

    def shell(self, card, cmd: str, cwd: Path, env: dict) -> tuple[int, str]:
        """Running tasks are bounded by the task timeout; the run budget only stops new starts."""
        timeout = float(self.charter["task_timeout_minutes"]) * 60
        return run_shell(cmd, cwd, env, timeout, on_start=lambda pid: self.state.set(card.id, pgid=pid))

    def write_file(self, name: str, text: str) -> str:
        path = self.feedback_dir / name
        path.write_text(text, encoding="utf-8")
        return str(path)

    # -- workspace

    def prepare_workspace(self, card) -> tuple[Path, bool]:
        ws = self.ws_root / card.id
        branch = self.charter["branch_prefix"] + card.id
        self.ws_root.mkdir(parents=True, exist_ok=True)
        if ws.is_dir() and (ws / ".git").exists():
            return ws, True
        exists = git(["rev-parse", "--verify", "--quiet", f"refs/heads/{branch}"], self.root, check=False).returncode == 0
        git(["worktree", "add", str(ws), branch] if exists else ["worktree", "add", "-b", branch, str(ws), self.base_ref],
            self.root)
        setup = self.charter["commands"].get("workspace_setup")
        if setup:
            code, out = self.shell(card, setup, ws, self.env_for(card, ws))
            if code != 0:
                raise RuntimeError(f"workspace_setup failed ({code}): {out[-500:]}")
        return ws, exists

    def remove_workspace(self, ws: Path, branch: str) -> None:
        if git(["worktree", "remove", "--force", str(ws)], self.root, check=False).returncode != 0:
            self.anomalies.append(f"could not remove workspace {ws}")
        git(["branch", "-D", branch], self.root, check=False)

    # -- inspection

    def ws_card(self, card_id: str, ws: Path):
        path = ws / self.tasks_dir / f"{card_id}.md"
        text = path.read_text(encoding="utf-8")
        card, findings = tl.load_and_validate_card(card_id, text, str(path), self.tasks_dir)
        return card, findings, text, path

    def changed_files(self, ws: Path) -> list[str]:
        out = git(["diff", "--name-only", "--no-renames", "-z", f"{self.base_ref}...HEAD"], ws).stdout
        return [norm(p) for p in split_z(out)]

    def is_own_note(self, card, path: str) -> bool:
        notes = f"{self.tasks_dir}/notes/{card.id}"
        return path in (f"{self.tasks_dir}/{card.id}.md", f"{notes}.md") or path.startswith(f"{notes}-")

    def foreign_owner(self, card, path: str) -> str:
        best, who = -1, ""
        for prefix, name in (self.charter.get("owners") or {}).items():
            pre = norm(prefix)
            if path_matches(path, pre) and len(pre) > best:
                best, who = len(pre), name
        return who if who and who != card.owner else ""

    def out_of_scope(self, card, ws: Path) -> list[str]:
        """Changed files outside the base card's owned paths and agreed shared touches."""
        allowed = norm_paths(card.owned_paths + card.shared_touches)
        return [f for f in self.changed_files(ws)
                if not self.is_own_note(card, f) and not any(tl.paths_overlap(f, a) for a in allowed)]

    def decider(self, card, ws: Path) -> str:
        others = sorted({self.foreign_owner(card, f) for f in self.changed_files(ws)} - {""})
        return " and ".join(others) if others else (card.owner or "a human")

    def tier_for(self, card, ws: Path) -> tuple[str, str]:
        """Floor from the base card; the worker may raise it, the diff raises it, nothing lowers it."""
        tier = card.tier if card.tier in TIER_ORDER else "human-decision"
        why = "declared" if card.tier in TIER_ORDER else "no valid tier on the base card"
        ws_card = self.ws_card(card.id, ws)[0]
        if ws_card is not None and ws_card.tier in TIER_ORDER and raise_tier(tier, ws_card.tier) != tier:
            tier, why = ws_card.tier, "raised by the worker"
        changed = self.changed_files(ws)
        rules = (("verifier-merge", self.charter["escalate"].get("verifier-merge", [])),
                 ("human-decision", guarded_patterns(self.charter)))
        for level, patterns in rules:
            hits = sorted({f for f in changed for p in patterns if path_matches(f, p)})
            if hits and raise_tier(tier, level) != tier:
                tier, why = level, f"touches {', '.join(hits[:5])}"
        shared = norm_paths(card.shared_touches)
        shared_hits = [f for f in changed if any(tl.paths_overlap(f, s) for s in shared)]
        if shared_hits and raise_tier(tier, "verifier-merge") != tier:
            tier, why = "verifier-merge", f"touches agreed shared paths {', '.join(shared_hits[:5])}"
        unaligned = [f for f in self.out_of_scope(card, ws) if self.foreign_owner(card, f)]
        if unaligned:
            owners = sorted({self.foreign_owner(card, f) for f in unaligned})
            tier = "human-decision"
            why = f"change in the area of {', '.join(owners)} not agreed during alignment: {', '.join(unaligned[:5])}"
        return tier, why

    def completion_problems(self, card_id: str, ws: Path) -> list[str]:
        """With the strict ledger, the card must be valid in its merged status before the gates run."""
        if not self.led["strict"] or not self.led["on_merge"]:
            return []
        _, _, text, path = self.ws_card(card_id, ws)
        final = set_frontmatter_value(text, "status", self.led["on_merge"])
        _, findings = tl.load_and_validate_card(card_id, final, str(path), self.tasks_dir)
        return [f"{f.check_id}: {f.message}" for f in findings if f.blocking]

    # -- gates

    def gates(self, card, ws: Path, round_no: int, incremental: bool = False,
              previous: str = "") -> tuple[str, str] | None:
        cmds = self.charter["commands"]
        tier, _ = self.tier_for(card, ws)
        env = self.env_for(card, ws, ROUND=str(round_no), TIER=tier, MODE="verify",
                           INCREMENTAL="1" if incremental else "0", PREVIOUS_FINDINGS=previous)
        code, out = self.shell(card, cmds["verify"], ws, env)
        if code != 0:
            return "verify", out
        if cmds.get("verifier") and (tier != "self-merge" or self.charter["verifier_on_self_merge"]):
            code, out = self.shell(card, cmds["verifier"], ws, env)
            self.learnings += [f"{card.id}: {ln.strip()[6:].strip()}" for ln in out.splitlines()
                               if ln.strip().startswith("LEARN:")]
            if code == VERIFIER_ESCALATE_CODE:
                return "escalate", out
            if code != 0:
                return "verifier", out
        return None

    # -- pipeline

    def run_task(self, card) -> Outcome:
        branch = self.charter["branch_prefix"] + card.id
        entry = self.state.get(card.id)
        try:
            ws, resumed = self.prepare_workspace(card)
        except Exception as exc:  # noqa: BLE001 - reported as a failed task
            return Outcome(card.id, card.title, "failed", f"workspace: {exc}")
        self.state.set(card.id, state="running", branch=branch, workspace=str(ws), run=self.run_id,
                       dispatcher_pid=os.getpid(), reason="", answer=None)
        if resumed and git(["rebase", self.base_ref], ws, check=False).returncode != 0:
            git(["rebase", "--abort"], ws, check=False)
            return Outcome(card.id, card.title, "parked",
                           "conflict while refreshing the resumed task on the latest base", "", branch)
        answer = self.write_file(f"{card.id}-answer.txt", entry["answer"]) if entry.get("answer") else ""
        head = git(["rev-parse", "HEAD"], ws).stdout.strip()
        if resumed and not answer and entry.get("verified_head") == head:
            return self.finalize(card, ws, branch)  # verified earlier; only the merge was left

        cmds = self.charter["commands"]
        rounds = 1 + int(self.charter["max_fix_rounds"])
        feedback, previous = "", ""
        for round_no in range(1, rounds + 1):
            last = round_no == rounds
            env = self.env_for(card, ws, ROUND=str(round_no), FEEDBACK_FILE=feedback, ANSWER_FILE=answer,
                               TIER=card.tier)
            code, out = self.shell(card, cmds["worker"], ws, env)
            if code != 0:
                return Outcome(card.id, card.title, "failed", f"worker exited {code}", out[-1500:], branch)
            if git(["status", "--porcelain"], ws).stdout.strip():
                return Outcome(card.id, card.title, "parked", "worker left uncommitted changes", "", branch)
            ws_card, _, ws_text, _ = self.ws_card(card.id, ws)
            if ws_card is not None and ws_card.blocker:
                text = ws_card.blocker
                if has_prefix(text, self.led["decision_prefixes"]):
                    entry_text = tl.find_decision_section(ws_text.split("\n---", 1)[-1]) or ""
                    return Outcome(card.id, card.title, "parked", text, entry_text, branch)
                if has_prefix(text, self.led["arbitration_prefixes"]) and cmds.get("verifier") and not last:
                    code, guide = self.shell(card, cmds["verifier"], ws, self.env_for(
                        card, ws, MODE="arbitration", BLOCKER=text, TIER=card.tier))
                    if code == 0:
                        feedback = self.write_file(f"{card.id}-arbitration{round_no}.txt", guide)
                        continue
                return Outcome(card.id, card.title, "parked", text, "", branch)
            if git(["rev-list", "--count", f"{self.base_ref}..HEAD"], ws).stdout.strip() == "0":
                return Outcome(card.id, card.title, "failed", "worker produced no commits", out[-800:], branch)
            stray = [f for f in self.out_of_scope(card, ws) if not self.foreign_owner(card, f)]
            if stray:
                return Outcome(card.id, card.title, "parked", "write scope exceeded (the contract was wrong)",
                               "\n".join(stray[:20]), branch)
            problems = self.completion_problems(card.id, ws)
            failure = ("card", "The card is not complete yet:\n" + "\n".join(problems)) if problems \
                else self.gates(card, ws, round_no, previous=previous)
            if failure is None:
                self.state.set(card.id, verified_head=git(["rev-parse", "HEAD"], ws).stdout.strip())
                return self.finalize(card, ws, branch)
            if failure[0] == "escalate":
                return Outcome(card.id, card.title, "awaiting", f"verifier escalated: needs {self.decider(card, ws)}",
                               failure[1][-1500:], branch)
            feedback = self.write_file(f"{card.id}-round{round_no}.txt", failure[1])
            if failure[0] == "verifier":
                previous = feedback
            if last:
                state, reason = {
                    "verify": ("failed", "verification failed"),
                    "card": ("parked", "card is not complete"),
                }.get(failure[0], ("parked", f"arbitration: verifier not satisfied after {rounds} round(s)"))
                return Outcome(card.id, card.title, state, reason, failure[1][-1500:], branch)
        return Outcome(card.id, card.title, "failed", "no round completed", "", branch)

    def finalize(self, card, ws: Path, branch: str) -> Outcome:
        tier, why = self.tier_for(card, ws)
        if tier == "verifier-merge" and not self.charter["commands"].get("verifier"):
            return Outcome(card.id, card.title, "awaiting",
                           f"tier verifier-merge ({why}) but no verifier is configured; branch kept", "", branch)
        if tier not in self.charter["merge_tiers"]:
            who = self.decider(card, ws) if tier == "human-decision" else "a human"
            reason = f"tier {tier} ({why}) needs {who}"
            if self.pr_mode:
                return self.deliver_pr(card, ws, branch, tier, merge=False, reason=reason) or Outcome(
                    card.id, card.title, "awaiting", reason, "", branch)
            return Outcome(card.id, card.title, "awaiting", f"{reason}; branch kept", "", branch)
        return self.merge(card, ws, branch, tier)

    # -- change requests (merge_mode: pr)

    def fetch(self, force: bool = False) -> None:
        if self.pr_mode and (force or time.time() - self.last_fetch > 60):
            fetch_base(self.root, self.charter)
            self.last_fetch = time.time()

    def pr_body(self, card, tier: str) -> str:
        decided = {"self-merge": "the gates", "verifier-merge": "the independent verifier"}.get(tier, "a human")
        return (f"Task {card.id}: {card.title}\n\nTier: {tier}; merge decided by {decided}.\n"
                f"Card: {self.tasks_dir}/{card.id}.md\nRun: {self.run_id}\n")

    def deliver_pr(self, card, ws: Path, branch: str, tier: str, merge: bool, reason: str = "") -> Outcome | None:
        """Push, open (or reuse) the change request, wait for its checks, merge it. None means merged."""
        cmds, remote = self.charter["commands"], self.charter["remote"]
        if git(["push", "--force-with-lease", remote, f"HEAD:refs/heads/{branch}"], ws, check=False).returncode != 0:
            return Outcome(card.id, card.title, "parked", f"could not push {branch} to {remote}", "", branch)
        env = self.env_for(card, ws, TIER=tier, PR_TITLE=f"{card.id}: {card.title}",
                           PR_BODY_FILE=self.write_file(f"{card.id}-pr.md", self.pr_body(card, tier)))
        pr = self.state.get(card.id).get("pr", "")
        if not pr:
            code, out = self.shell(card, cmds["open_pr"], ws, env)
            lines = [ln.strip() for ln in out.splitlines() if ln.strip()]
            if code != 0 or not lines:
                return Outcome(card.id, card.title, "parked", "could not open the change request", out[-1500:], branch)
            pr = lines[-1]
            self.state.set(card.id, pr=pr)
        env["PR"] = pr
        if not merge:
            return Outcome(card.id, card.title, "awaiting", f"{reason}; change request {pr} is open", "", branch)
        if cmds.get("pr_checks"):
            deadline = time.time() + float(self.charter["task_timeout_minutes"]) * 60
            while True:
                code, out = self.shell(card, cmds["pr_checks"], ws, env)
                if code == 0:
                    break
                if code != 2 or time.time() > deadline:
                    what = "checks failed" if code != 2 else "checks did not finish in time"
                    return Outcome(card.id, card.title, "parked", f"{what} on {pr}", out[-1500:], branch)
                time.sleep(float(self.charter["pr_poll_seconds"]))
        code, out = self.shell(card, cmds["merge_pr"], ws, env)
        if code != 0:
            return Outcome(card.id, card.title, "awaiting", f"merging {pr} failed; it stays open", out[-1500:], branch)
        self.state.set(card.id, pr=None, merged_pr=pr)
        self.fetch(force=True)
        return None

    def merge(self, card, ws: Path, branch: str, tier: str) -> Outcome:
        with self.merge_lock:  # one merge at a time, always on the latest base
            self.fetch(force=True)
            old_head = git(["rev-parse", "HEAD"], ws).stdout.strip()
            if git(["rebase", self.base_ref], ws, check=False).returncode != 0:
                git(["rebase", "--abort"], ws, check=False)
                return Outcome(card.id, card.title, "parked", "rebase conflict with the latest base", "", branch)
            if git(["rev-parse", "HEAD"], ws).stdout.strip() != old_head:
                # The earlier verdicts covered another revision: re-check this one.
                failure = self.gates(card, ws, 0, incremental=True)
                if failure is not None:
                    state = "awaiting" if failure[0] == "escalate" else "parked"
                    return Outcome(card.id, card.title, state,
                                   f"{failure[0]} after rebasing onto the latest base", failure[1][-1500:], branch)
                tier = self.tier_for(card, ws)[0]
                if tier not in self.charter["merge_tiers"]:
                    return Outcome(card.id, card.title, "awaiting", f"tier became {tier} after rebase", "", branch)
            ws_card, _, text, path = self.ws_card(card.id, ws)
            target = self.led["on_merge"]
            if target and (ws_card is None or ws_card.status != target):
                problems = self.completion_problems(card.id, ws)
                if problems:
                    return Outcome(card.id, card.title, "parked", "card is not complete",
                                   "\n".join(problems[:10]), branch)
                path.write_text(set_frontmatter_value(text, "status", target), encoding="utf-8")
                readme = ws / self.tasks_dir / "README.md"
                if readme.is_file():  # keep a generated board in step on the base branch
                    cards, _, lang, archived = tl.load_directory_ledger(ws / self.tasks_dir)
                    readme.write_text(tl.render_board(cards, lang, archived_count=len(archived)), encoding="utf-8")
                git(["add", "-A", self.tasks_dir], ws)
                git(["commit", "-m", f"chore(ledger): mark {card.id} {target}"], ws)
            if self.pr_mode:
                failed = self.deliver_pr(card, ws, branch, tier, merge=True)
                if failed is not None:
                    return failed
            else:
                moved, note = self.advance_base(git(["rev-parse", "HEAD"], ws).stdout.strip())
                if not moved:
                    return Outcome(card.id, card.title, "awaiting", note, "", branch)
            post = self.charter["commands"].get("post_merge")
            if post:
                code, out = self.shell(card, post, self.root, self.env_for(card, ws, TIER=tier))
                if code != 0:
                    self.anomalies.append(f"post_merge failed after {card.id}: {out[-300:]}")
        self.remove_workspace(ws, branch)
        if tier == "verifier-merge":
            self.notify("verifier_merged", card.id, f"{card.id} merged on the verifier's verdict; audit afterwards")
        decided_by = {"self-merge": "gates", "verifier-merge": "verifier"}[tier]
        return Outcome(card.id, card.title, "merged", f"merged ({tier}, decided by {decided_by})", "", "")

    def advance_base(self, new_head: str) -> tuple[bool, str]:
        checked_out_at, current = None, None
        for line in git(["worktree", "list", "--porcelain"], self.root).stdout.splitlines():
            if line.startswith("worktree "):
                current = line.split(" ", 1)[1]
            elif line == f"branch refs/heads/{self.base}":
                checked_out_at = current
        if checked_out_at:
            if not self.charter["advance_checked_out_base"]:
                return False, (f"verified; {self.base} is checked out at {checked_out_at}, "
                               f"run `git merge --ff-only {new_head[:12]}` there")
            ok = git(["merge", "--ff-only", new_head], Path(checked_out_at), check=False).returncode == 0
            return ok, "" if ok else f"verified, but fast-forwarding {self.base} at {checked_out_at} failed (local edits?)"
        old = git(["rev-parse", f"refs/heads/{self.base}"], self.root).stdout.strip()
        if git(["merge-base", "--is-ancestor", old, new_head], self.root, check=False).returncode != 0:
            return False, f"verified, but {self.base} moved in a non-fast-forward way"
        ok = git(["update-ref", f"refs/heads/{self.base}", new_head, old], self.root, check=False).returncode == 0
        return ok, "" if ok else f"verified, but updating {self.base} failed"

    # -- notifications and summary

    def notify(self, event: str, task_id: str, message: str, summary: str = "") -> None:
        cmd = self.charter["commands"].get("notify")
        if cmd:
            env = dict(os.environ, RUN_EVENT=event, TASK_ID=task_id, MESSAGE=message, SUMMARY_FILE=summary,
                       RUN_ID=self.run_id)
            run_shell(cmd, self.root, env, 60)

    def write_summary(self, outcomes: list[Outcome], not_started: list, started: str, stop_reason: str,
                      recovered: list[str]) -> Path:
        runs = self.state.dir / "runs"
        runs.mkdir(exist_ok=True)
        path = runs / f"{self.run_id}.md"
        groups: dict[str, list[Outcome]] = {"parked": [], "awaiting": [], "failed": [], "merged": []}
        for o in outcomes:
            groups.setdefault(o.state, []).append(o)
        used = (time.time() - self.started_at) / 60
        lines = [
            f"# Run {self.run_id}", "",
            f"- Charter: {self.charter_path or 'defaults'}",
            f"- Started {started}, ended {now_iso()}; stop reason: {stop_reason}",
            f"- Time used: {used:.1f} of {float(self.charter['time_budget_minutes']):g} minutes",
            f"- Base `{self.base_ref}` at {git(['rev-parse', '--short', self.base_ref], self.root).stdout.strip()}",
            f"- Merged {len(groups['merged'])}, awaiting a decision-maker {len(groups['awaiting'])}, "
            f"parked {len(groups['parked'])}, failed {len(groups['failed'])}",
        ]
        if recovered:
            lines.append(f"- Resumed after an interrupted run: {', '.join(recovered)}")
        titles = {"parked": "Needs you: decisions and blockers", "awaiting": "Awaiting a decision-maker",
                  "failed": "Failed", "merged": "Merged"}
        for key in ("parked", "awaiting", "failed", "merged"):
            if groups.get(key):
                lines += ["", f"## {titles[key]}", ""]
                for o in groups[key]:
                    where = f" (branch `{o.branch}`)" if o.branch else ""
                    lines.append(f"- **{o.task_id}** {o.title}: {o.reason}{where}")
                    if o.detail.strip():
                        lines += ["", "  ```text"] + [f"  {ln}" for ln in o.detail.strip().splitlines()[:40]] + ["  ```"]
        if self.anomalies:
            lines += ["", "## Anomalies", ""] + [f"- {a}" for a in self.anomalies]
        if self.learnings:
            lines += ["", "## Learning signals (from the verifier)", ""] + [f"- {s}" for s in dict.fromkeys(self.learnings)]
        if not_started:
            lines += ["", "## Not started", ""] + [f"- {tid}: {reason}" for tid, reason in not_started]
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return path

    # -- loop

    def run(self) -> Path:
        recovered = self.state.recover_interrupted()
        started = now_iso()
        stop_file = self.state.dir / "STOP"
        outcomes: list[Outcome] = []
        handled: set[str] = set()
        running: dict[Future, object] = {}
        started_count, consecutive_failures = 0, 0
        stop_reason = "no more runnable tasks"
        with ThreadPoolExecutor(max_workers=int(self.charter["max_parallel"])) as pool:
            while True:
                halt = None
                if stop_file.exists():
                    halt = "stop requested"
                elif time.time() >= self.deadline:
                    halt = "time budget exhausted (running tasks were allowed to finish)"
                elif started_count >= int(self.charter["max_tasks"]):
                    halt = "task limit reached"
                elif consecutive_failures >= int(self.charter["stop_after_consecutive_failures"]):
                    halt = "too many consecutive failures"
                if halt is None:
                    busy = [p for c in running.values() for p in norm_paths(c.owned_paths + c.shared_touches)]
                    slots = min(int(self.charter["max_parallel"]) - len(running),
                                int(self.charter["max_tasks"]) - started_count)
                    self.fetch()
                    sel = select(self.root, self.charter, self.state, busy, max(0, slots), exclude=frozenset(handled))
                    for card in sel.start:
                        self.state.set(card.id, state="running", reason="", run=self.run_id,
                                       dispatcher_pid=os.getpid())
                        running[pool.submit(self.run_task, card)] = card
                        handled.add(card.id)
                        started_count += 1
                else:
                    stop_reason = halt
                if not running:
                    break
                done, _ = wait(list(running), timeout=5, return_when=FIRST_COMPLETED)
                for fut in done:
                    card = running.pop(fut)
                    try:
                        outcome = fut.result()
                    except Exception as exc:  # noqa: BLE001
                        outcome = Outcome(card.id, card.title, "failed", f"dispatcher error: {exc}")
                    outcomes.append(outcome)
                    self.state.set(outcome.task_id, state=outcome.state, reason=outcome.reason,
                                   branch=outcome.branch or None, pgid=None)
                    consecutive_failures = consecutive_failures + 1 if outcome.state == "failed" else 0
                    if outcome.state in {"parked", "failed", "awaiting"}:
                        self.notify(outcome.state, outcome.task_id, outcome.reason)
        final = select(self.root, self.charter, self.state, [], 10 ** 6, exclude=frozenset(handled))
        not_started = [(c.id, f"ready but not started: {stop_reason}") for c in final.start] + [
            s for s in final.skipped if not s[1].startswith("already ")]
        summary = self.write_summary(outcomes, not_started, started, stop_reason, recovered)
        self.notify("finished", "", stop_reason, str(summary))
        return summary


# --------------------------------------------------------------------------- CLI


def check_base(root: Path, charter: dict) -> None:
    fetch_base(root, charter)
    ref = base_ref(charter)
    full = f"refs/remotes/{ref}" if charter["merge_mode"] == "pr" else f"refs/heads/{ref}"
    if git(["rev-parse", "--verify", "--quiet", full], root, check=False).returncode != 0:
        raise CharterError(f"base '{ref}' does not exist; set base_branch (and remote) in the charter")


def run_warnings(charter: dict) -> list[str]:
    cmds = charter["commands"]
    notes = []
    if not cmds.get("worker"):
        notes.append("commands.worker is empty: nothing can run")
    if not cmds.get("verify"):
        notes.append("commands.verify is empty: runs are refused without a verification command")
    if not cmds.get("verifier"):
        notes.append("commands.verifier is empty: yellow tasks will wait for a human")
    if charter["merge_mode"] == "pr" and not (cmds.get("open_pr") and cmds.get("merge_pr")):
        notes.append("merge_mode is pr but commands.open_pr or commands.merge_pr is empty: runs are refused")
    if not guarded_patterns(charter):
        notes.append("no human-decision escalation paths: gate files are not protected from the run")
    return notes


def cmd_plan(args, root, charter, charter_path, state) -> int:
    check_base(root, charter)
    sel = select(root, charter, state, [], int(charter["max_parallel"]))
    print(f"Charter: {charter_path or 'defaults (no .agents/run-charter.json)'}")
    print(f"Base: {base_ref(charter)} (merge_mode {charter['merge_mode']}); "
          f"workspaces under {workspace_root(root, charter)}")
    for note in run_warnings(charter):
        print(f"  warning: {note}")
    for card in sel.start:
        print(f"  START {card.id}  {card.title}  [tier={card.tier or 'unset'}]")
    for tid, reason in sel.skipped:
        print(f"  skip  {tid}  {reason}")
    if not sel.start and not sel.skipped:
        print("  (no runnable tasks)")
    return 0


def cmd_run(args, root, charter, charter_path, state) -> int:
    check_base(root, charter)
    cmds = charter["commands"]
    if not cmds.get("worker") or not cmds.get("verify"):
        print("Refusing to run: the charter needs commands.worker and commands.verify.", file=sys.stderr)
        return 2
    if charter["merge_mode"] == "pr" and not (cmds.get("open_pr") and cmds.get("merge_pr")):
        print("Refusing to run: merge_mode pr needs commands.open_pr and commands.merge_pr.", file=sys.stderr)
        return 2
    if (state.dir / "STOP").exists():
        print("Refusing to run: a stop request is in place (clear it with `stop --clear`).", file=sys.stderr)
        return 3
    with run_lock(state):
        summary = Dispatcher(root, charter, charter_path, state).run()
    print(f"Run summary: {summary}")
    return 0


def cmd_status(args, root, charter, charter_path, state) -> int:
    tasks = state.tasks
    if not tasks:
        print("No dispatcher state yet.")
    for tid, entry in sorted(tasks.items()):
        st = entry.get("state", "")
        if st == "running" and not pid_alive(entry.get("dispatcher_pid")):
            st = "interrupted"
        print(f"{tid:16} {st:12} {entry.get('reason', '')}")
    if (state.dir / "STOP").exists():
        print("Stop request in place.")
    runs = sorted((state.dir / "runs").glob("*.md")) if (state.dir / "runs").is_dir() else []
    if runs:
        print(f"Latest summary: {runs[-1]}")
    return 0


def cmd_release(args, root, charter, charter_path, state) -> int:
    entry = state.get(args.task_id)
    if not entry:
        print(f"No state for {args.task_id}.")
        return 1
    if entry.get("state") == "running" and pid_alive(entry.get("dispatcher_pid")):
        print(f"{args.task_id} is running; stop the dispatcher first.", file=sys.stderr)
        return 1
    answer = Path(args.answer_file).read_text(encoding="utf-8") if args.answer_file else (args.answer or "")
    if args.drop_branch:
        if entry.get("workspace"):
            git(["worktree", "remove", "--force", entry["workspace"]], root, check=False)
        git(["branch", "-D", charter["branch_prefix"] + args.task_id], root, check=False)
    state.set(args.task_id, state="released", reason="released by human", answer=answer or None,
              verified_head=None if args.drop_branch or answer else entry.get("verified_head"))
    kept = "" if args.drop_branch else " Its branch and workspace are reused"
    told = "; the worker receives your answer in ANSWER_FILE" if answer else ""
    print(f"Released {args.task_id}.{kept}{told}.")
    return 0


def cmd_stop(args, root, charter, charter_path, state) -> int:
    stop = state.dir / "STOP"
    if args.clear:
        stop.unlink(missing_ok=True)
        print("Stop request cleared.")
    else:
        stop.write_text(now_iso())
        print("Stop requested: a running dispatcher starts no new tasks; new runs are refused until `stop --clear`.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Reference dispatcher for unattended agent runs (Solo form).")
    parser.add_argument("--repo", default=".", help="Path inside the target repository")
    parser.add_argument("--charter", help="Charter JSON (default: <repo>/.agents/run-charter.json)")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("plan", help="Show what a run would start now and why the rest would not")
    sub.add_parser("run", help="Run under the charter")
    sub.add_parser("status", help="Show dispatcher state")
    rel = sub.add_parser("release", help="Let a parked/failed/awaiting task be picked again")
    rel.add_argument("task_id")
    rel.add_argument("--answer", help="The human's answer, passed to the worker as ANSWER_FILE")
    rel.add_argument("--answer-file", help="Read the answer from a file")
    rel.add_argument("--drop-branch", action="store_true", help="Discard its branch and workspace")
    stop = sub.add_parser("stop", help="Kill switch: start no new tasks")
    stop.add_argument("--clear", action="store_true", help="Remove the stop request")
    return parser


def main() -> int:
    args = build_parser().parse_args()
    try:
        root = Path(git(["rev-parse", "--show-toplevel"], Path(args.repo).resolve()).stdout.strip())
        charter, charter_path = load_charter(root, args.charter)
        state = State(root)
        handler = {"plan": cmd_plan, "run": cmd_run, "status": cmd_status, "release": cmd_release, "stop": cmd_stop}
        return handler[args.cmd](args, root, charter, charter_path, state)
    except (CharterError, RuntimeError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
