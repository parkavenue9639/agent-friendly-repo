"""Tests for the skill's scripts. Run: python3 -m unittest discover -s <skill-dir>/scripts/tests"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import task_ledger as tl  # noqa: E402

PY = sys.executable


def clean_env(**extra: str) -> dict:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(LEFTHOOK="0", HUSKY="0", GIT_CONFIG_NOSYSTEM="1", **extra)
    return env


def sh(args: list[str], cwd: Path, check: bool = True) -> subprocess.CompletedProcess:
    proc = subprocess.run(args, cwd=cwd, env=clean_env(), capture_output=True, text=True)
    if check and proc.returncode != 0:
        raise AssertionError(f"{args} failed: {proc.stdout}\n{proc.stderr}")
    return proc


def card_text(card_id: str, *, status: str = "ready", owned: str = "src/{id}", tier: str = "self-merge",
              depends: str = "[]", owner: str = "me", summary_section: bool = True, shared: str = "[]",
              blocker: str = '""', decision: str = "") -> str:
    owned_paths = f"[{owned.format(id=card_id)}]" if owned else "[]"
    summary = "## Summary (for humans)\n\n- Adds a file so the test can see it.\n\n" if summary_section else ""
    return textwrap.dedent(f"""\
        ---
        id: {card_id}
        title: Test card {card_id}
        status: {status}
        module: core
        owner: {owner}
        reviewer: verifier
        depends_on: {depends}
        blocker: {blocker}
        next_step: Implement it
        design_ref: docs/design/x.md
        owned_paths: {owned_paths}
        shared_touches: {shared.format(id=card_id)}
        tier: {tier}
        summary: ""
        ---

        # {card_id}: Test card

        """) + summary + textwrap.dedent("""\
        ## Goal & Non-Goals

        Add one file.

        ## Read First

        - nothing

        ## Write Scope

        - Exclusive paths: src

        ## Acceptance Criteria

        - [ ] T-1: the file exists (`test -f`).

        ## Current Result

        - Changed: Not started.
        - Verified: Not run.
        - Unverified: Pending execution.
        - Delivery: Unassigned.
        """) + decision


WORKER = textwrap.dedent('''\
    import os, re, subprocess, sys, time
    from pathlib import Path
    mode = sys.argv[1]
    tid, card = os.environ["TASK_ID"], Path(os.environ["TASK_FILE"])
    feedback, answer = os.environ.get("FEEDBACK_FILE", ""), os.environ.get("ANSWER_FILE", "")
    text = card.read_text()

    def setfm(key, value):
        global text
        text = re.sub(rf"^{key}:.*$", f"{key}: {value}", text, count=1, flags=re.M)

    def complete(tick=True):
        global text
        setfm("status", "in_review")
        if tick:
            setfm("summary", '"Adds the file"')
            text = text.replace("- [ ]", "- [x]")
            text = re.sub(r"## Current Result.*", "## Current Result\\n\\n- Changed: added file.\\n"
                          "- Verified: test -f.\\n- Unverified: none.\\n- Delivery: branch.\\n", text, flags=re.S)

    def write(rel):
        target = Path(rel)
        target.mkdir(parents=True, exist_ok=True)
        (target / "out.txt").write_text("done\\n")

    if mode == "block" or (mode == "answer" and not answer):
        setfm("blocker", '"decision: choose the storage engine"')
        text += "\\n## Decision Needed\\n\\n- Question: which engine?\\n- Options: A or B\\n- Recommendation: A\\n"
    elif mode == "arbitrate" and not feedback:
        setfm("blocker", '"arbitration: the spec is ambiguous"')
    else:
        setfm("blocker", '""')
        text = re.sub(r"\\n## Decision Needed.*?(?=\\n## |\\Z)", "", text, flags=re.S)
        if mode == "slow":
            time.sleep(2)
        if mode == "lower":
            setfm("tier", "self-merge")
        if mode == "rename":
            Path(f"src/{tid}").mkdir(parents=True, exist_ok=True)
            subprocess.run(["git", "mv", "README.md", f"src/{tid}/README.md"], check=True)
        if mode == "hang":
            subprocess.Popen(["sh", "-c", f"sleep 3; touch {os.environ['REPO_ROOT']}/../late-{tid}"])
            time.sleep(30)
        write({"stray": f"elsewhere/{tid}", "foreign": f"other/{tid}", "shared": f"shared/{tid}"}.get(mode, f"src/{tid}"))
        complete(tick=not (mode == "sloppy" and not feedback))
    card.write_text(text)
    if mode != "nocommit":
        subprocess.run(["git", "add", "-A"], check=True)
        if subprocess.run(["git", "diff", "--cached", "--quiet"]).returncode != 0:
            subprocess.run(["git", "commit", "-qm", f"feat({tid}): work"], check=True)
''')


class RepoCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="afr-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        sh(["git", "init", "-q", "-b", "main"], self.repo)
        sh(["git", "config", "user.email", "t@example.invalid"], self.repo)
        sh(["git", "config", "user.name", "Test Human"], self.repo)
        sh(["git", "config", "core.hooksPath", "/dev/null"], self.repo)
        (self.repo / "docs" / "tasks").mkdir(parents=True)
        (self.repo / "src").mkdir()
        (self.repo / "src" / ".keep").write_text("")
        (self.repo / "README.md").write_text("x\n")
        self.worker = self.tmp / "worker.py"
        self.worker.write_text(WORKER)

    def add_cards(self, **cards: str) -> None:
        for cid, text in cards.items():
            (self.repo / "docs" / "tasks" / f"{cid}.md").write_text(text)
        sh(["git", "add", "-A"], self.repo)
        sh(["git", "commit", "-qm", "cards"], self.repo)

    def charter(self, mode: str = "ok", verify: str = "true", verifier: str = "true", **over) -> Path:
        data = {
            "workspace_root": str(self.tmp / "ws"),
            "max_parallel": 2,
            "time_budget_minutes": 5,
            "task_timeout_minutes": 2,
            "commands": {"worker": f"{PY} {self.worker} {mode}", "verify": verify, "verifier": verifier},
        }
        data.update(over)
        path = self.tmp / "charter.json"
        path.write_text(json.dumps(data))
        return path

    def dispatch(self, *args: str, charter: Path | None = None) -> subprocess.CompletedProcess:
        cmd = [PY, str(SCRIPTS / "dispatch.py"), "--repo", str(self.repo)]
        if charter:
            cmd += ["--charter", str(charter)]
        return subprocess.run(cmd + list(args), cwd=self.repo, env=clean_env(), capture_output=True, text=True)

    def state(self) -> dict:
        return json.loads((self.repo / ".git" / "agent-dispatch" / "state.json").read_text())["tasks"]

    def main_card(self, cid: str) -> str:
        return sh(["git", "show", f"main:docs/tasks/{cid}.md"], self.repo).stdout

    def summary(self, proc: subprocess.CompletedProcess) -> str:
        return Path(proc.stdout.strip().split("Run summary: ")[-1]).read_text()


class LedgerRules(unittest.TestCase):
    def findings(self, text: str, cid: str = "A-1") -> set[str]:
        _, found = tl.load_and_validate_card(cid, text, f"docs/tasks/{cid}.md", "docs/tasks")
        return {f.check_id for f in found if f.blocking}

    def test_ready_card_needs_full_contract(self):
        self.assertIn("TL014", self.findings(card_text("A-1", tier="")))
        self.assertIn("TL014", self.findings(card_text("A-1", summary_section=False)))
        self.assertIn("TL014", self.findings(card_text("A-1", owner="unassigned")))
        self.assertNotIn("TL014", self.findings(card_text("A-1")))

    def test_invalid_tier_rejected(self):
        self.assertIn("TL013", self.findings(card_text("A-1", tier="yolo")))

    def test_decision_blocker_needs_decision_entry(self):
        blocker = '"decision: pick the engine"'
        self.assertIn("TL015", self.findings(card_text("A-1", blocker=blocker)))
        entry = "\n## Decision Needed\n\n- Question: which?\n- Options: A, B\n- Recommendation: A\n"
        self.assertNotIn("TL015", self.findings(card_text("A-1", blocker=blocker, decision=entry)))
        numbered = "\n### Decision Needed\n\n1. Question: which?\n2. Options: A, B\n3. Recommendation: A\n"
        self.assertNotIn("TL015", self.findings(card_text("A-1", blocker=blocker, decision=numbered)))
        self.assertNotIn("TL015", self.findings(card_text("A-1", blocker='"arbitration: unclear spec"')))

    def test_new_card_template_is_valid_draft(self):
        self.assertEqual(self.findings(tl.render_task_template("A-1", "t", "core", "en")), set())


class DispatcherCore(RepoCase):
    def test_plan_respects_dependencies_overlap_and_human_files(self):
        self.add_cards(**{
            "A-1": card_text("A-1"),
            "A-2": card_text("A-2", depends="[A-1]"),
            "A-3": card_text("A-3", owned="src/A-1"),
            "A-4": card_text("A-4", owned="src/human"),
            "A-5": card_text("A-5", owned="src/中文"),
        })
        for d in ("human", "中文"):
            (self.repo / "src" / d).mkdir()
            (self.repo / "src" / d / "wip.txt").write_text("uncommitted\n")
        out = self.dispatch("plan", charter=self.charter()).stdout
        self.assertIn("START A-1", out)
        self.assertIn("A-2  waiting on A-1", out)
        self.assertIn("A-3  write scope overlaps", out)
        self.assertIn("A-4  write scope or card overlaps the human", out)
        self.assertIn("A-5  write scope or card overlaps the human", out)

    def test_run_merges_and_unlocks_dependents(self):
        self.add_cards(**{"A-1": card_text("A-1"), "A-2": card_text("A-2", depends="[A-1]")})
        proc = self.dispatch("run", charter=self.charter())
        self.assertEqual(proc.returncode, 0, proc.stderr)
        st = self.state()
        self.assertEqual((st["A-1"]["state"], st["A-2"]["state"]), ("merged", "merged"))
        self.assertIn("status: done", self.main_card("A-2"))
        self.assertFalse((self.tmp / "ws" / "A-1").exists())
        self.assertIn("## Merged", self.summary(proc))

    def test_generated_board_stays_in_step(self):
        self.add_cards(**{"A-1": card_text("A-1")})
        sh([PY, str(SCRIPTS / "task_ledger.py"), "build", "--tasks-dir", "docs/tasks"], self.repo)
        sh(["git", "add", "-A"], self.repo)
        sh(["git", "commit", "-qm", "board"], self.repo)
        self.dispatch("run", charter=self.charter())
        self.assertEqual(self.state()["A-1"]["state"], "merged")
        check = sh([PY, str(SCRIPTS / "task_ledger.py"), "check", "--tasks-dir", "docs/tasks"], self.repo, check=False)
        self.assertEqual(check.returncode, 0, check.stdout)

    def test_project_specific_lifecycle_via_charter(self):
        self.add_cards(**{"A-1": card_text("A-1", status="todo")})
        charter = self.charter(ledger={"runnable": ["todo"], "done": ["shipped"], "on_merge": "shipped",
                                       "strict": False})
        self.dispatch("run", charter=charter)
        self.assertEqual(self.state()["A-1"]["state"], "merged")
        self.assertIn("status: shipped", self.main_card("A-1"))


class DispatcherTiers(RepoCase):
    def test_worker_cannot_lower_its_tier(self):
        self.add_cards(**{"A-1": card_text("A-1", tier="human-decision")})
        self.dispatch("run", charter=self.charter(mode="lower"))
        self.assertEqual(self.state()["A-1"]["state"], "awaiting")

    def test_escalated_path_is_merged_by_the_verifier(self):
        self.add_cards(**{"A-1": card_text("A-1")})
        charter = self.charter(verifier='test "$TIER" = verifier-merge', escalate={"verifier-merge": ["src/A-1"]})
        self.dispatch("run", charter=charter)
        entry = self.state()["A-1"]
        self.assertEqual(entry["state"], "merged", entry)
        self.assertIn("decided by verifier", entry["reason"])

    def test_agreed_shared_touch_is_yellow(self):
        self.add_cards(**{"A-1": card_text("A-1", shared="[shared/{id}]")})
        self.dispatch("run", charter=self.charter(mode="shared", verifier='test "$TIER" = verifier-merge'))
        self.assertIn("decided by verifier", self.state()["A-1"]["reason"])

    def test_unaligned_change_in_another_owners_area_goes_to_that_owner(self):
        self.add_cards(**{"A-1": card_text("A-1")})
        self.dispatch("run", charter=self.charter(mode="foreign", owners={"other": "bob"}))
        entry = self.state()["A-1"]
        self.assertEqual(entry["state"], "awaiting")
        self.assertIn("needs bob", entry["reason"])

    def test_verifier_can_escalate(self):
        self.add_cards(**{"A-1": card_text("A-1", tier="verifier-merge")})
        self.dispatch("run", charter=self.charter(verifier="exit 3"))
        self.assertIn("verifier escalated", self.state()["A-1"]["reason"])

    def test_verifier_rejection_on_yellow_parks_for_arbitration(self):
        self.add_cards(**{"A-1": card_text("A-1", tier="verifier-merge")})
        self.dispatch("run", charter=self.charter(verifier="false"))
        entry = self.state()["A-1"]
        self.assertEqual(entry["state"], "parked")
        self.assertIn("arbitration", entry["reason"])

    def test_guarded_glob_escalates_to_human(self):
        self.add_cards(**{"A-1": card_text("A-1")})
        self.dispatch("run", charter=self.charter(escalate={"human-decision": ["src/*/out.txt"]}))
        self.assertIn("human-decision", self.state()["A-1"]["reason"])

    def test_yellow_without_verifier_waits(self):
        self.add_cards(**{"A-1": card_text("A-1", tier="verifier-merge")})
        self.dispatch("run", charter=self.charter(verifier=""))
        self.assertIn("no verifier is configured", self.state()["A-1"]["reason"])

    def test_green_can_skip_verifier_when_charter_says_so(self):
        self.add_cards(**{"A-1": card_text("A-1")})
        self.dispatch("run", charter=self.charter(verifier="false", verifier_on_self_merge=False))
        self.assertEqual(self.state()["A-1"]["state"], "merged")


class DispatcherSafety(RepoCase):
    def test_rename_out_of_scope_is_caught(self):
        self.add_cards(**{"A-1": card_text("A-1")})
        self.dispatch("run", charter=self.charter(mode="rename"))
        entry = self.state()["A-1"]
        self.assertEqual(entry["state"], "parked")
        self.assertIn("write scope exceeded", entry["reason"])

    def test_write_scope_violation_parks(self):
        self.add_cards(**{"A-1": card_text("A-1")})
        self.dispatch("run", charter=self.charter(mode="stray"))
        self.assertIn("write scope exceeded", self.state()["A-1"]["reason"])

    def test_failed_verification_fails_after_fix_round(self):
        self.add_cards(**{"A-1": card_text("A-1")})
        self.dispatch("run", charter=self.charter(verify="false"))
        entry = self.state()["A-1"]
        self.assertEqual(entry["state"], "failed")
        self.assertIn("verification failed", entry["reason"])

    def test_incomplete_card_goes_back_to_the_worker(self):
        self.add_cards(**{"A-1": card_text("A-1")})
        self.dispatch("run", charter=self.charter(mode="sloppy"))
        self.assertEqual(self.state()["A-1"]["state"], "merged")

    def test_uncommitted_worker_output_parks(self):
        self.add_cards(**{"A-1": card_text("A-1")})
        self.dispatch("run", charter=self.charter(mode="nocommit"))
        self.assertIn("uncommitted", self.state()["A-1"]["reason"])

    def test_timeout_kills_the_whole_process_group(self):
        self.add_cards(**{"A-1": card_text("A-1")})
        self.dispatch("run", charter=self.charter(mode="hang", task_timeout_minutes=0.02))
        self.assertEqual(self.state()["A-1"]["state"], "failed")
        time.sleep(3.5)
        self.assertFalse((self.tmp / "late-A-1").exists(), "a child of the timed-out worker survived")

    def test_budget_does_not_kill_running_tasks(self):
        self.add_cards(**{"A-1": card_text("A-1")})
        self.dispatch("run", charter=self.charter(mode="slow", time_budget_minutes=0.01))
        self.assertEqual(self.state()["A-1"]["state"], "merged")


class DispatcherHumanLoop(RepoCase):
    def test_decision_parks_then_answer_resumes(self):
        self.add_cards(**{"A-1": card_text("A-1")})
        before = sh(["git", "rev-parse", "main"], self.repo).stdout
        proc = self.dispatch("run", charter=self.charter(mode="answer"))
        self.assertEqual(self.state()["A-1"]["state"], "parked")
        self.assertEqual(sh(["git", "rev-parse", "main"], self.repo).stdout, before)
        text = self.summary(proc)
        self.assertIn("decision: choose the storage engine", text)
        self.assertNotIn("decision: decision:", text)
        self.assertIn("Recommendation: A", text)
        self.assertIn("already parked", self.dispatch("plan", charter=self.charter()).stdout)
        self.dispatch("release", "A-1", "--answer", "Use A", charter=self.charter())
        self.dispatch("run", charter=self.charter(mode="answer"))
        self.assertEqual(self.state()["A-1"]["state"], "merged")

    def test_arbitration_goes_to_the_verifier_first(self):
        self.add_cards(**{"A-1": card_text("A-1")})
        self.dispatch("run", charter=self.charter(mode="arbitrate"))
        self.assertEqual(self.state()["A-1"]["state"], "merged")

    def test_stop_request_is_honoured_until_cleared(self):
        self.add_cards(**{"A-1": card_text("A-1")})
        self.dispatch("stop", charter=self.charter())
        refused = self.dispatch("run", charter=self.charter())
        self.assertEqual(refused.returncode, 3)
        self.dispatch("stop", "--clear", charter=self.charter())
        self.dispatch("run", charter=self.charter())
        self.assertEqual(self.state()["A-1"]["state"], "merged")


class ChangeRequestMode(RepoCase):
    """merge_mode pr against a bare remote; 'merging' a change request is a fast-forward push of the branch."""

    def setUp(self) -> None:
        super().setUp()
        self.remote = self.tmp / "remote.git"
        sh(["git", "init", "-q", "--bare", "-b", "main", str(self.remote)], self.tmp)
        sh(["git", "remote", "add", "origin", str(self.remote)], self.repo)

    def push_main(self) -> None:
        sh(["git", "push", "-q", "origin", "main"], self.repo)

    def pr_charter(self, checks: str = "true", **over) -> Path:
        cmds = {"open_pr": 'echo "opened"; echo "PR-$TASK_ID"', "pr_checks": checks,
                "merge_pr": 'test "$PR" = "PR-$TASK_ID" && git push -q origin "HEAD:refs/heads/$BASE_BRANCH"'}
        path = self.charter(merge_mode="pr", pr_poll_seconds=0.2, **over)
        data = json.loads(path.read_text())
        data["commands"].update(cmds)
        path.write_text(json.dumps(data))
        return path

    def remote_card(self, cid: str) -> str:
        return sh(["git", "--git-dir", str(self.remote), "show", f"main:docs/tasks/{cid}.md"], self.tmp).stdout

    def test_green_work_merges_through_the_change_request(self):
        self.add_cards(**{"A-1": card_text("A-1"), "A-2": card_text("A-2", depends="[A-1]")})
        self.push_main()
        local_before = sh(["git", "rev-parse", "main"], self.repo).stdout
        proc = self.dispatch("run", charter=self.pr_charter())
        self.assertEqual(proc.returncode, 0, proc.stderr)
        st = self.state()
        self.assertEqual((st["A-1"]["state"], st["A-2"]["state"]), ("merged", "merged"), st)
        self.assertEqual(st["A-1"].get("merged_pr"), "PR-A-1")
        self.assertIn("status: done", self.remote_card("A-2"))
        self.assertEqual(sh(["git", "rev-parse", "main"], self.repo).stdout, local_before)

    def test_red_work_gets_an_open_change_request(self):
        self.add_cards(**{"A-1": card_text("A-1", tier="human-decision")})
        self.push_main()
        self.dispatch("run", charter=self.pr_charter())
        entry = self.state()["A-1"]
        self.assertEqual(entry["state"], "awaiting")
        self.assertIn("change request PR-A-1 is open", entry["reason"])
        self.assertNotIn("status: done", self.remote_card("A-1"))

    def test_failing_platform_checks_park_the_task(self):
        self.add_cards(**{"A-1": card_text("A-1")})
        self.push_main()
        self.dispatch("run", charter=self.pr_charter(checks="exit 1"))
        self.assertIn("checks failed on PR-A-1", self.state()["A-1"]["reason"])

    def test_pending_checks_are_polled(self):
        self.add_cards(**{"A-1": card_text("A-1")})
        self.push_main()
        flag = self.tmp / "ci-done"
        checks = f'if [ -f {flag} ]; then exit 0; else touch {flag}; exit 2; fi'
        self.dispatch("run", charter=self.pr_charter(checks=checks))
        self.assertEqual(self.state()["A-1"]["state"], "merged")


class VerifierSignals(RepoCase):
    def test_learning_lines_reach_the_summary(self):
        self.add_cards(**{"A-1": card_text("A-1")})
        proc = self.dispatch("run", charter=self.charter(verifier='echo "LEARN: add a guard for X"; exit 0'))
        self.assertIn("A-1: add a guard for X", self.summary(proc))


class PromptRendering(unittest.TestCase):
    def test_role_prompts_render_with_the_environment(self):
        for role in ("planner", "worker", "verifier"):
            out = subprocess.run([PY, str(SCRIPTS / "render_prompt.py"), role], capture_output=True, text=True,
                                 env=clean_env(TASK_FILE="/x/T-9.md", BASE_REF="origin/main", REPO_ROOT="/nowhere"))
            self.assertEqual(out.returncode, 0, out.stderr)
            self.assertNotIn("$TASK_FILE", out.stdout)
            if role != "planner":
                self.assertIn("/x/T-9.md", out.stdout)


class CharterValidation(RepoCase):
    def test_bad_charters_are_rejected_clearly(self):
        self.add_cards(**{"A-1": card_text("A-1")})
        cases = {
            "unknown key": {"max_paralel": 3},
            "placeholder": {"commands": {"worker": "<headless agent command>", "verify": "true"}},
            "red merge": {"merge_tiers": ["human-decision"]},
            "string escalate": {"escalate": {"human-decision": "docs"}},
        }
        for name, data in cases.items():
            with self.subTest(name):
                path = self.tmp / f"{name.replace(' ', '-')}.json"
                path.write_text(json.dumps(data))
                proc = self.dispatch("plan", charter=path)
                self.assertEqual(proc.returncode, 2, proc.stdout)
                self.assertIn("invalid charter", proc.stderr)
                self.assertNotIn("Traceback", proc.stderr)

    def test_documented_charter_template_cannot_run_unedited(self):
        self.add_cards(**{"A-1": card_text("A-1")})
        doc = (SCRIPTS.parent / "references" / "task-ledger-and-dispatch.md").read_text()
        block = doc.split("### Run Charter", 1)[1].split("```json", 1)[1].split("```", 1)[0]
        path = self.tmp / "doc-charter.json"
        path.write_text(block)
        proc = self.dispatch("plan", charter=path)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("placeholder", proc.stderr)

    def test_run_needs_a_verification_command(self):
        self.add_cards(**{"A-1": card_text("A-1")})
        self.assertEqual(self.dispatch("run", charter=self.charter(verify="")).returncode, 2)


class AuditChecks(RepoCase):
    def audit(self, *args: str) -> str:
        return subprocess.run([PY, str(SCRIPTS / "audit_repo_harness.py"), *args, str(self.repo)],
                              env=clean_env(), capture_output=True, text=True).stdout

    def test_mode_override_and_team_checks(self):
        (self.repo / "AGENTS.md").write_text("# Guide\n")
        out = self.audit("--mode", "team")
        self.assertIn("stage: team", out)
        self.assertIn("OWN001", out)
        self.assertIn("LDG000", out)

    def test_run_charter_is_checked(self):
        (self.repo / "AGENTS.md").write_text("# Guide\n")
        self.assertIn("[WARN]    RUN001", self.audit("--mode", "solo"))
        (self.repo / ".agents").mkdir()
        (self.repo / ".agents" / "run-charter.json").write_text(json.dumps(
            {"commands": {"worker": "w", "verify": "v", "verifier": "r"}}))
        self.assertIn("[PASS]    RUN001", self.audit("--mode", "solo"))

    def test_readiness_names_the_next_item_to_build(self):
        out = self.audit("--mode", "solo")
        self.assertIn("Kernel readiness", out)
        self.assertIn("Next to build: I1 Agent context", out)
        (self.repo / "AGENTS.md").write_text("# Guide\nGreen: self-merge when checks pass. Red: stop for the human.\n")
        report = json.loads(subprocess.run(
            [PY, str(SCRIPTS / "audit_repo_harness.py"), "--json", "--mode", "solo", str(self.repo)],
            env=clean_env(), capture_output=True, text=True).stdout)
        self.assertEqual(report["readiness"]["I12"], "n/a (solo)")
        self.assertEqual(report["readiness"]["I7"], "by hand")
        self.assertIn("I3", {c["item"] for c in report["checks"] if c["check_id"] == "TIR001"})

    def test_role_skills_count_as_wiring(self):
        (self.repo / ".agents" / "skills" / "reviewer").mkdir(parents=True)
        (self.repo / ".agents" / "skills" / "reviewer" / "SKILL.md").write_text(
            "---\nname: reviewer\ndescription: Use when reviewing.\n---\nbody\n")
        self.assertIn("[PASS]    VRF001", self.audit())

    def test_directory_symlink_bridge_passes(self):
        (self.repo / ".agents" / "skills" / "foo").mkdir(parents=True)
        (self.repo / ".agents" / "skills" / "foo" / "SKILL.md").write_text(
            "---\nname: foo\ndescription: Use when foo.\n---\nbody\n")
        (self.repo / ".claude").mkdir()
        os.symlink("../.agents/skills", self.repo / ".claude" / "skills")
        (self.repo / "CLAUDE.md").write_text("Rules of my own\n")
        out = self.audit()
        self.assertIn("[PASS]    SKL004", out)
        self.assertIn("[WARN]    CTX003", out)


if __name__ == "__main__":
    unittest.main()
