#!/usr/bin/env python3
"""Stack-agnostic auditor for Agent-Friendly Repository readiness.

Uses Python 3 standard library only so it runs in any repository without
requiring third-party packages. Evaluates design invariants (context budget, single canonical context,
progressive disclosure, ownership, idiomatic commands, automated guardrails with
a merge-time gate, learning loop, and secret safety) rather than forcing one
specific toolstack. It cannot see human agreements; treat results as hints.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

ALLOWED_SKILL_KEYS = {
    "name",
    "description",
    "license",
    "allowed-tools",
    "metadata",
    "compatibility",
}
KEBAB_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


@dataclass(frozen=True)
class CheckResult:
    check_id: str
    pillar: str
    status: str  # PASS | WARN | MISSING | FAIL
    blocking: bool
    summary: str
    required_action: str = ""
    reference: str = ""
    item: str = ""


# The infrastructure items of SKILL.md, the order to build them in, and what this script can see of each.
ITEMS = {
    "I1": "Agent context", "I2": "Task ledger and contracts", "I3": "Charter and autonomy tiers",
    "I4": "Dispatcher", "I5": "Workspace isolation", "I6": "Verification entry and self-test",
    "I7": "Delivery evidence", "I8": "Independent verifier", "I9": "Gate self-protection",
    "I10": "Decision queue and run summary", "I11": "Learning loop", "I12": "Human contract",
    "I13": "Worker runtime",
}
BUILD_ORDER = ["I1", "I6", "I5", "I2", "I3", "I7", "I4", "I8", "I9", "I10", "I11", "I13"]
ITEM_OF = {
    "CTX001": "I1", "CTX002": "I1", "CTX003": "I1", "SKL001": "I1", "SKL002": "I1", "SKL003": "I1",
    "SKL004": "I1", "DOC001": "I1", "LDG000": "I2", "LDG001": "I2", "LDG002": "I2", "RUN001": "I3",
    "TIR001": "I3", "DSP001": "I4", "WSP001": "I5", "CMD001": "I6", "CMD002": "I6", "GRD001": "I6",
    "GRD002": "I6", "GRD003": "I6", "GRD004": "I6", "VRF001": "I8", "LRN001": "I11", "OWN001": "I12",
}
BY_HAND = {
    "I7": "acceptance items tied to runnable checks, and a delivery check",
    "I9": "guarded files, tighten-versus-loosen rule, test-change reasons",
    "I10": "where parked questions and run summaries land, and who reads them",
    "I13": "each person's headless command, approval policy and model choice",
}
# Unattended-run preconditions (SKILL.md) and the items that provide them.
PRECONDITIONS = [
    ("Tasks carry full contracts", ["I2", "I1"]),
    ("Run authority explicit, tiers classifiable", ["I3"]),
    ("Parallel work cannot collide", ["I4", "I5"]),
    ("Correctness decided by checks", ["I6"]),
    ("Done backed by re-checked evidence", ["I7", "I8"]),
    ("The run cannot weaken its checks", ["I9"]),
    ("Effects off unless granted; budget and kill switch", ["I3", "I4"]),
    ("Workers hold no extra credentials", ["I3", "I13"]),
    ("Coming back needs only summary and queue", ["I10"]),
]


def readiness(results: list, mode: str) -> tuple[dict, str, list]:
    """Per item: ok, thin, missing or by hand; the next item to build; precondition states."""
    status: dict[str, str] = {}
    for item in ITEMS:
        found = [r.status for r in results if r.item == item]
        if item == "I12" and mode != "team":
            status[item] = "n/a (solo)"
        elif not found:
            status[item] = "by hand"
        elif any(s in ("MISSING", "FAIL") for s in found):
            status[item] = "missing"
        elif any(s == "WARN" for s in found):
            status[item] = "thin"
        else:
            status[item] = "ok"
    order = (["I12"] if mode == "team" else []) + BUILD_ORDER
    nxt = next((i for i in order if status[i] in ("missing", "thin")), "")
    pre = []
    for name, items in PRECONDITIONS:
        states = [status[i] for i in items]
        verdict = ("unmet" if any(s in ("missing", "thin") for s in states)
                   else "check by hand" if any(s == "by hand" for s in states) else "met")
        pre.append((name, verdict))
    return status, nxt, pre


def _parse_minimal_frontmatter(text: str) -> tuple[dict[str, str] | None, str | None]:
    """Parse top-level YAML keys without requiring PyYAML."""
    if not text.startswith("---\n") and not text.startswith("---\r\n"):
        return None, "Missing opening YAML frontmatter delimiter (---)"
    lines = text.splitlines()
    end_idx = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            end_idx = idx
            break
    if end_idx is None:
        return None, "Missing closing YAML frontmatter delimiter (---)"

    data: dict[str, str] = {}
    current_key: str | None = None
    buffer: list[str] = []

    def flush() -> None:
        nonlocal current_key, buffer
        if current_key is not None:
            val = " ".join(part.strip() for part in buffer if part.strip()).strip()
            if (val.startswith('"') and val.endswith('"')) or (
                val.startswith("'") and val.endswith("'")
            ):
                val = val[1:-1]
            data[current_key] = val
        current_key = None
        buffer = []

    for raw in lines[1:end_idx]:
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if raw[0].isspace():
            if current_key is not None:
                buffer.append(stripped)
            continue
        flush()
        if ":" not in raw:
            return None, f"Malformed frontmatter line: {raw!r}"
        key, rest = raw.split(":", 1)
        current_key = key.strip()
        rest = rest.strip()
        if rest in {">", ">-", "|", "|-", ""}:
            buffer = []
        else:
            buffer = [rest]
    flush()
    return data, None


def infer_size(root: Path) -> str:
    module_dirs = [
        p
        for group in ("services", "apps", "packages", "libs", "modules", "crates")
        if (root / group).is_dir()
        for p in (root / group).iterdir()
        if p.is_dir() and not p.name.startswith(".")
    ]
    ecosystems = sum(
        bool((root / marker).exists())
        for marker in ("pyproject.toml", "go.work", "go.mod", "package.json", "Cargo.toml")
    )
    if len(module_dirs) >= 6 or (len(module_dirs) >= 3 and ecosystems >= 2):
        return "monorepo"
    if (
        len(module_dirs) >= 2
        or (root / "pnpm-workspace.yaml").exists()
        or (root / "go.work").exists()
    ):
        return "modular"
    return "lean"


def infer_mode(root: Path, override: str = "auto") -> tuple[str, str]:
    """Solo = one human directing agents; team = several humans. Heuristic: distinct
    non-bot commit authors in the last 90 days. Override with --mode."""
    if override in {"solo", "team"}:
        return override, "set by --mode"
    try:
        out = subprocess.run(
            ["git", "-C", str(root), "log", "--since=90.days", "--format=%an|%ae"],
            capture_output=True, text=True, timeout=20, check=True,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return "solo", "no readable git history; override with --mode team"
    authors = {
        line.split("|", 1)[1].lower()
        for line in out.splitlines()
        if "|" in line and not re.search(r"\[bot\]|bot@|^(codex|claude|copilot|cursor|devin|gemini|agent)\b", line, re.I)
    }
    mode = "team" if len(authors) >= 2 else "solo"
    return mode, f"{len(authors)} human commit author(s) in 90 days; override with --mode"


def _detect_command_surfaces(root: Path) -> list[str]:
    found: list[str] = []
    for runner in ("Makefile", "justfile", "Justfile", "Taskfile.yml", "Taskfile.yaml"):
        if (root / runner).is_file():
            found.append(runner)

    pkg_json = root / "package.json"
    if pkg_json.is_file():
        try:
            data = json.loads(pkg_json.read_text(encoding="utf-8", errors="replace"))
            if isinstance(data.get("scripts"), dict) and data["scripts"]:
                found.append("package.json#scripts")
        except ValueError:
            pass

    if (root / "Cargo.toml").is_file():
        found.append("Cargo.toml (cargo)")

    pyproject = root / "pyproject.toml"
    if pyproject.is_file():
        py_text = pyproject.read_text(encoding="utf-8", errors="replace")
        for section in ("[tool.poe", "[tool.taskipy", "[tool.hatch.envs", "[tool.nox"):
            if section in py_text:
                found.append(f"pyproject.toml ({section.strip('[')})")
                break

    for mise_name in ("mise.toml", ".mise.toml"):
        mise_file = root / mise_name
        if mise_file.is_file() and "[tasks" in mise_file.read_text(encoding="utf-8", errors="replace"):
            found.append(f"{mise_name}#tasks")

    return found


def _detect_version_pins(root: Path) -> list[str]:
    pins = [
        name
        for name in (
            "mise.toml",
            ".mise.toml",
            ".tool-versions",
            "rust-toolchain.toml",
            "rust-toolchain",
            ".python-version",
            ".nvmrc",
            ".node-version",
            "flake.nix",
        )
        if (root / name).is_file()
    ]
    pkg_json = root / "package.json"
    if pkg_json.is_file():
        try:
            data = json.loads(pkg_json.read_text(encoding="utf-8", errors="replace"))
            if data.get("packageManager") or data.get("engines"):
                pins.append("package.json (packageManager/engines)")
        except ValueError:
            pass
    go_mod = root / "go.mod"
    if go_mod.is_file() and re.search(r"^go\s+\d+\.\d+", go_mod.read_text(encoding="utf-8", errors="replace"), re.M):
        pins.append("go.mod")
    pyproject = root / "pyproject.toml"
    if pyproject.is_file() and "requires-python" in pyproject.read_text(encoding="utf-8", errors="replace"):
        pins.append("pyproject.toml (requires-python)")
    return pins


def _detect_guardrails(root: Path) -> tuple[list[str], list[str]]:
    hook_mechanisms = [
        name
        for name in (".pre-commit-config.yaml", "lefthook.yml", ".lefthook.yml", ".husky")
        if (root / name).exists()
    ]
    git_hook = root / ".git" / "hooks" / "pre-commit"
    if git_hook.is_file():
        hook_mechanisms.append(".git/hooks/pre-commit")

    static_or_ci = [
        name
        for name in (
            "biome.json",
            "biome.jsonc",
            "eslint.config.js",
            "eslint.config.mjs",
            "eslint.config.ts",
            "tsconfig.json",
            "ruff.toml",
            ".golangci.yml",
            ".golangci.yaml",
            "clippy.toml",
            ".importlinter",
            ".dependency-cruiser.js",
            ".dependency-cruiser.cjs",
        )
        if (root / name).exists()
    ]
    static_or_ci.extend(_detect_ci(root))
    if (root / "Cargo.toml").is_file():
        static_or_ci.append("cargo check/clippy")
    pyproject = root / "pyproject.toml"
    if pyproject.is_file():
        py_text = pyproject.read_text(encoding="utf-8", errors="replace")
        if any(k in py_text for k in ("[tool.ruff", "[tool.mypy", "[tool.pyright", "[tool.importlinter")):
            static_or_ci.append("pyproject.toml (lint/typecheck)")
    return hook_mechanisms, static_or_ci


CI_MARKERS = (
    ".github/workflows",
    ".gitlab-ci.yml",
    ".cnb.yml",
    "Jenkinsfile",
    ".circleci",
    "azure-pipelines.yml",
    ".buildkite",
    "bitbucket-pipelines.yml",
    ".drone.yml",
    ".woodpecker.yml",
)


def _detect_ci(root: Path) -> list[str]:
    return [name for name in CI_MARKERS if (root / name).exists()]


def _find_learning_artifacts(root: Path) -> list[str]:
    found: list[str] = []
    # Top-level files plus docs/ only, so large dependency trees are never walked.
    candidates = list(root.glob("*.md"))
    if (root / "docs").is_dir():
        candidates.extend((root / "docs").rglob("*.md"))
    found.extend(
        str(p.relative_to(root))
        for p in candidates
        if re.match(r"(lessons|retro|postmortem)", p.name, re.I) and "archive" not in p.parts
    )
    skills_dir = root / ".agents" / "skills"
    if skills_dir.is_dir():
        found.extend(
            f".agents/skills/{p.name}"
            for p in skills_dir.iterdir()
            if p.is_dir() and re.search(r"retro|lesson|learn", p.name, re.I)
        )
    return found[:3]


def audit_repository(root: Path, mode_override: str = "auto") -> tuple[str, str, str, list[CheckResult]]:
    size = infer_size(root)
    mode, mode_reason = infer_mode(root, mode_override)
    results: list[CheckResult] = []

    # 1. Context & Routing: AGENTS.md + CLAUDE.md bridge
    agents_md = root / "AGENTS.md"
    if not agents_md.is_file():
        results.append(
            CheckResult(
                check_id="CTX001",
                pillar="context",
                status="MISSING",
                blocking=True,
                summary="Root AGENTS.md not found.",
                required_action="Create a concise root AGENTS.md (aim under ~200 lines) with architecture boundaries, canonical commands, ownership/autonomy summary, and proportional validation rules.",
                reference="references/context-and-skills-templates.md",
            )
        )
    else:
        agents_text = agents_md.read_text(encoding="utf-8", errors="replace")
        lines = agents_text.splitlines()
        if len(lines) > 250:
            results.append(
                CheckResult(
                    check_id="CTX002",
                    pillar="context",
                    status="WARN",
                    blocking=False,
                    summary=f"Root AGENTS.md is {len(lines)} lines (>250); risks diluting always-on attention budget.",
                    required_action="Keep root AGENTS.md focused on invariants/commands and move detailed SOPs into .agents/skills/.",
                    reference="references/context-and-skills-templates.md",
                )
            )
        else:
            results.append(
                CheckResult(
                    check_id="CTX001",
                    pillar="context",
                    status="PASS",
                    blocking=False,
                    summary=f"Root AGENTS.md present and within attention budget ({len(lines)} lines).",
                )
            )

    # Host-specific instruction files are optional bridges; only a divergent copy is a problem.
    split_brain = []
    for host_file in ("CLAUDE.md", "GEMINI.md", ".cursorrules"):
        path = root / host_file
        if path.is_file():
            text = path.read_text(encoding="utf-8", errors="replace")
            if "AGENTS.md" not in text or len(text.splitlines()) > 15:
                split_brain.append(host_file)
    if split_brain:
        results.append(
            CheckResult(
                check_id="CTX003",
                pillar="context",
                status="WARN",
                blocking=False,
                summary=f"Host-specific instruction file(s) carry their own rules instead of pointing to AGENTS.md: {', '.join(split_brain)}",
                required_action="Keep AGENTS.md canonical; reduce host files to a one-line pointer/import, or delete them if the host reads AGENTS.md natively.",
                reference="references/context-and-skills-templates.md",
            )
        )
    elif agents_md.is_file():
        results.append(
            CheckResult(
                check_id="CTX003",
                pillar="context",
                status="PASS",
                blocking=False,
                summary="No divergent host-specific instruction files; AGENTS.md is the single canonical source.",
            )
        )

    # Ownership map (Team baseline)
    if mode == "team":
        owner_files = [
            rel
            for rel in ("CODEOWNERS", ".github/CODEOWNERS", "docs/CODEOWNERS", ".gitlab/CODEOWNERS")
            if (root / rel).is_file()
        ]
        agents_mentions_owner = agents_md.is_file() and re.search(
            r"\bowner", agents_md.read_text(encoding="utf-8", errors="replace"), re.I
        )
        if owner_files or agents_mentions_owner:
            results.append(
                CheckResult(
                    check_id="OWN001",
                    pillar="collaboration",
                    status="PASS",
                    blocking=False,
                    summary=f"Ownership is declared ({', '.join(owner_files) or 'AGENTS.md'}).",
                )
            )
        else:
            results.append(
                CheckResult(
                    check_id="OWN001",
                    pillar="collaboration",
                    status="WARN",
                    blocking=False,
                    summary="No ownership map found (CODEOWNERS or an owner section in AGENTS.md).",
                    required_action="Team stage: have the humans agree a path-to-owner map and cross-owner change rule, then record it machine-readably.",
                    reference="references/collaboration-and-autonomy.md",
                )
            )

    # 2. Progressive Disclosure Skills (.agents/skills/*)
    skills_dir = root / ".agents" / "skills"
    if not skills_dir.is_dir():
        if size == "lean":
            results.append(
                CheckResult(
                    check_id="SKL001",
                    pillar="skills",
                    status="PASS",
                    blocking=False,
                    summary="No .agents/skills/ yet; fine for a lean codebase (add skills when a procedure recurs).",
                )
            )
        else:
            is_blocking = size == "monorepo"
            results.append(
                CheckResult(
                    check_id="SKL001",
                    pillar="skills",
                    status="MISSING" if is_blocking else "WARN",
                    blocking=is_blocking,
                    summary=f".agents/skills/ not found for a {size} codebase.",
                    required_action="Extract recurring module/contract/verification SOPs into .agents/skills/<name>/SKILL.md.",
                    reference="references/context-and-skills-templates.md",
                )
            )
    else:
        skill_folders = sorted(p for p in skills_dir.iterdir() if p.is_dir() and not p.name.startswith("."))
        invalid_skills: list[str] = []
        oversized_skills: list[str] = []
        for folder in skill_folders:
            skill_md = folder / "SKILL.md"
            if not skill_md.is_file():
                invalid_skills.append(f"{folder.name}: missing SKILL.md")
                continue
            raw = skill_md.read_text(encoding="utf-8", errors="replace")
            fm, err = _parse_minimal_frontmatter(raw)
            if err or fm is None:
                invalid_skills.append(f"{folder.name}: {err}")
                continue
            extra = set(fm.keys()) - ALLOWED_SKILL_KEYS
            name = fm.get("name", "")
            desc = fm.get("description", "")
            if extra:
                invalid_skills.append(f"{folder.name}: unexpected keys {sorted(extra)}")
            elif not name or not KEBAB_RE.match(name) or len(name) > 64:
                invalid_skills.append(f"{folder.name}: invalid kebab-case name {name!r}")
            elif not desc or len(desc) > 1024 or "<" in desc or ">" in desc:
                invalid_skills.append(f"{folder.name}: invalid/missing description or contains angle brackets")
            line_count = len(raw.splitlines())
            if line_count > 500:
                oversized_skills.append(f"{folder.name} ({line_count} lines)")

        if invalid_skills:
            results.append(
                CheckResult(
                    check_id="SKL002",
                    pillar="skills",
                    status="FAIL",
                    blocking=True,
                    summary=f"Invalid skill frontmatter in {len(invalid_skills)} skill(s): {'; '.join(invalid_skills[:5])}",
                    required_action="Fix SKILL.md YAML frontmatter (kebab-case name, trigger description <=1024 chars without < or >).",
                    reference="references/context-and-skills-templates.md",
                )
            )
        else:
            results.append(
                CheckResult(
                    check_id="SKL002",
                    pillar="skills",
                    status="PASS",
                    blocking=False,
                    summary=f"Validated {len(skill_folders)} repository skill(s) under .agents/skills/.",
                )
            )
        if oversized_skills:
            results.append(
                CheckResult(
                    check_id="SKL003",
                    pillar="skills",
                    status="WARN",
                    blocking=False,
                    summary=f"Skill L2 body exceeds 500-line budget: {', '.join(oversized_skills)}",
                    required_action="Move detailed tables, schemas, or templates into references/ (L3).",
                    reference="references/context-and-skills-templates.md",
                )
            )

        claude_skills_dir = root / ".claude" / "skills"
        dir_linked = claude_skills_dir.is_symlink() and claude_skills_dir.resolve() == skills_dir.resolve()
        if claude_skills_dir.is_dir():
            non_symlinks = [] if dir_linked else [
                p.name
                for p in sorted(claude_skills_dir.iterdir())
                if not p.name.startswith(".") and p.is_dir() and not p.is_symlink()
            ]
            if non_symlinks:
                results.append(
                    CheckResult(
                        check_id="SKL004",
                        pillar="skills",
                        status="WARN",
                        blocking=False,
                        summary=f".claude/skills contains copied entries instead of symlinks: {', '.join(non_symlinks[:5])}",
                        required_action="Replace the copies with one whole-directory symlink: .claude/skills -> ../.agents/skills.",
                        reference="references/context-and-skills-templates.md",
                    )
                )
            else:
                results.append(
                    CheckResult(
                        check_id="SKL004",
                        pillar="skills",
                        status="PASS",
                        blocking=False,
                        summary=".claude/skills resolves to .agents/skills via symlinks without copy drift.",
                    )
                )

    # 3. Docs & Archive Quarantine Hygiene
    docs_dir = root / "docs"
    if docs_dir.is_dir():
        md_count = sum(1 for _ in docs_dir.rglob("*.md"))
        docs_readme = docs_dir / "README.md"
        if docs_readme.is_file():
            results.append(
                CheckResult(
                    check_id="DOC001",
                    pillar="docs",
                    status="PASS",
                    blocking=False,
                    summary="docs/README.md defines documentation ownership and archive hygiene.",
                )
            )
        elif md_count >= 5:
            results.append(
                CheckResult(
                    check_id="DOC001",
                    pillar="docs",
                    status="WARN",
                    blocking=False,
                    summary=f"docs/ contains {md_count} markdown files without a docs/README.md index/archive policy.",
                    required_action="Add docs/README.md separating active specs from docs/archive/ so agents do not implement stale plans.",
                    reference="references/context-and-skills-templates.md",
                )
            )

    # 4. Idiomatic Command Surface & Version Pinning
    surfaces = _detect_command_surfaces(root)
    run_charter = root / ".agents" / "run-charter.json"
    if run_charter.is_file():
        try:
            if (json.loads(run_charter.read_text(encoding="utf-8")).get("commands") or {}).get("verify"):
                surfaces.append("run charter commands.verify")
        except (ValueError, AttributeError):
            pass
    if surfaces:
        results.append(
            CheckResult(
                check_id="CMD001",
                pillar="commands",
                status="PASS",
                blocking=False,
                summary=f"Canonical command surface detected ({', '.join(surfaces)}).",
            )
        )
    else:
        results.append(
            CheckResult(
                check_id="CMD001",
                pillar="commands",
                status="MISSING",
                blocking=True,
                summary="No discoverable command runner or native script manifest detected.",
                required_action="Expose canonical lint/typecheck/test/run commands via package.json scripts, Cargo, Makefile, or justfile.",
                reference="references/architecture-and-isolation-menu.md",
            )
        )

    pins = _detect_version_pins(root)
    if pins:
        results.append(
            CheckResult(
                check_id="CMD002",
                pillar="commands",
                status="PASS",
                blocking=False,
                summary=f"Runtime/toolchain version constraints present ({', '.join(pins[:4])}).",
            )
        )
    else:
        results.append(
            CheckResult(
                check_id="CMD002",
                pillar="commands",
                status="WARN",
                blocking=False,
                summary="No runtime/toolchain version pin detected.",
                required_action="Declare runtime/toolchain versions (e.g., mise.toml, packageManager/engines, rust-toolchain.toml, requires-python).",
                reference="references/architecture-and-isolation-menu.md",
            )
        )

    # 5. Mechanical Guardrails & Secret Hygiene
    hooks, static_or_ci = _detect_guardrails(root)
    if hooks or static_or_ci:
        parts = hooks + static_or_ci[:3]
        results.append(
            CheckResult(
                check_id="GRD001",
                pillar="guardrails",
                status="PASS",
                blocking=False,
                summary=f"Mechanical guardrails detected ({', '.join(parts)}).",
            )
        )
        if not hooks:
            results.append(
                CheckResult(
                    check_id="GRD003",
                    pillar="guardrails",
                    status="WARN",
                    blocking=False,
                    summary="Static checks exist, but no local Git hook runner (lefthook / husky / pre-commit) was detected.",
                    required_action="Solo baseline: wire the verification command (fast scope on commit, full scope before merge) into version-control hooks.",
                    reference="references/guardrails-and-verification-patterns.md",
                )
            )
    else:
        results.append(
            CheckResult(
                check_id="GRD001",
                pillar="guardrails",
                status="MISSING",
                blocking=True,
                summary="No linter, typechecker, git hook, or CI guardrail configuration detected.",
                required_action="Configure stack-native linting/typechecking and automated pre-commit or CI verification.",
                reference="references/guardrails-and-verification-patterns.md",
            )
        )

    if mode == "team" and not _detect_ci(root):
        results.append(
            CheckResult(
                check_id="GRD004",
                pillar="guardrails",
                status="WARN",
                blocking=False,
                summary="Team stage without CI: local hooks can be skipped, so nothing decides at merge time.",
                required_action="Run the same verification entry in CI on the merged tree and protect the main branch with it.",
                reference="references/guardrails-and-verification-patterns.md",
            )
        )

    # Run charter (the authority for unattended runs)
    charter_path = root / ".agents" / "run-charter.json"
    if charter_path.is_file():
        problems: list[str] = []
        try:
            sys.path.insert(0, str(Path(__file__).resolve().parent))
            import dispatch  # noqa: PLC0415 - same directory, optional

            charter, _ = dispatch.load_charter(root, str(charter_path))
            cmds = charter["commands"]
            problems += [f"commands.{k} is empty" for k in ("worker", "verify") if not cmds.get(k)]
            if not cmds.get("verifier"):
                problems.append("no verifier: yellow work will wait for a human")
        except Exception as exc:  # noqa: BLE001 - reported, never raised
            problems.append(str(exc).splitlines()[0])
        results.append(
            CheckResult(
                check_id="RUN001",
                pillar="runs",
                status="WARN" if problems else "PASS",
                blocking=False,
                summary=("Run charter has problems: " + "; ".join(problems[:4])) if problems
                else "Run charter is valid (worker, verify and verifier configured).",
                required_action="Fix .agents/run-charter.json; `dispatch.py plan` shows the same checks." if problems else "",
                reference="references/task-ledger-and-dispatch.md" if problems else "",
            )
        )
    elif mode == "solo":
        results.append(
            CheckResult(
                check_id="RUN001",
                pillar="runs",
                status="WARN",
                blocking=False,
                summary="No run charter (.agents/run-charter.json): unattended runs have no written authority, budget or tiers.",
                required_action="Add a charter (or the equivalent for your dispatcher) before leaving agents alone.",
                reference="references/task-ledger-and-dispatch.md",
            )
        )

    # Autonomy tiers written where agents read them
    tiers_re = re.compile(r"self-merge|verifier-merge|human-decision|green|yellow|red[- ]zone|tier|"
                          r"stop for (the )?human|human decision|绿区|黄区|红区", re.I)
    agents_text_all = agents_md.read_text(encoding="utf-8", errors="replace") if agents_md.is_file() else ""
    results.append(
        CheckResult(
            check_id="TIR001", pillar="runs", blocking=False,
            status="PASS" if tiers_re.search(agents_text_all) else "WARN",
            summary="AGENTS.md states what agents may do alone and what needs a human."
            if tiers_re.search(agents_text_all) else "AGENTS.md does not say who decides merges (tiers) or what stops for a human.",
            required_action="" if tiers_re.search(agents_text_all) else
            "Have the humans write the tiers (gates / verifier / human) and forbidden effects into AGENTS.md.",
            reference="references/collaboration-and-autonomy.md",
        )
    )

    # Dispatcher and verifier wiring: a charter command or role prompts the project adapted
    prompts = root / ".agents" / "prompts"
    charter_cmds: dict = {}
    if charter_path.is_file():
        try:
            charter_cmds = json.loads(charter_path.read_text(encoding="utf-8")).get("commands", {}) or {}
        except (ValueError, AttributeError):
            charter_cmds = {}
    skill_names = [d.name.lower() for d in (root / ".agents" / "skills").glob("*") if d.is_dir()]
    for cid, item_key, role, what, own in (("DSP001", "worker", "worker", "a worker", r"worker|dispatch|loop"),
                                            ("VRF001", "verifier", "verifier", "an independent verifier",
                                             r"verifier|reviewer")):
        # The project's own implementation counts: a charter command, adapted prompts, or a role skill.
        wired = (bool(charter_cmds.get(item_key)) or (prompts / f"{role}.md").is_file()
                 or any(re.search(own, n) for n in skill_names))
        results.append(
            CheckResult(
                check_id=cid, pillar="runs", blocking=False, status="PASS" if wired else "WARN",
                summary=f"{what.capitalize()} is wired (charter command, .agents/prompts/{role}.md or a role skill)."
                if wired else f"No {role} wiring: nothing runs {what} without a human driving it.",
                required_action="" if wired else
                f"Copy assets/prompts/{role}.md into .agents/prompts/, adapt it, and set commands.{item_key} in the charter.",
                reference="assets/prompts/README.md",
            )
        )

    # Task workspaces must not live inside the checkout
    wt = subprocess.run(["git", "-C", str(root), "worktree", "list", "--porcelain"], capture_output=True, text=True)
    inside = []
    if wt.returncode == 0:
        for line in wt.stdout.splitlines():
            if line.startswith("worktree "):
                path = Path(line.split(" ", 1)[1]).resolve()
                if path != root and root in path.parents:
                    inside.append(str(path.relative_to(root)))
    results.append(
        CheckResult(
            check_id="WSP001", pillar="isolation", blocking=False, status="WARN" if inside else "PASS",
            summary=f"Task workspaces inside the checkout: {', '.join(inside[:3])}" if inside
            else "No task workspace lives inside the checkout.",
            required_action="Create task workspaces outside the checkout, temp and synced folders." if inside else "",
            reference="references/architecture-and-isolation-menu.md" if inside else "",
        )
    )

    # Learning loop (baseline in both stages)
    learning = _find_learning_artifacts(root)
    if learning:
        results.append(
            CheckResult(
                check_id="LRN001",
                pillar="learning",
                status="PASS",
                blocking=False,
                summary=f"Learning loop artifact present ({', '.join(learning)}).",
            )
        )
    else:
        results.append(
            CheckResult(
                check_id="LRN001",
                pillar="learning",
                status="WARN",
                blocking=False,
                summary="No lessons log or retrospective skill found; misses are not being promoted into checks.",
                required_action="Add a lessons log with a reviewed-through cursor and a retro procedure that promotes misses code-first (type, check, skill, lesson).",
                reference="references/learning-loop-and-metrics.md",
            )
        )

    gitignore = root / ".gitignore"
    if gitignore.is_file():
        gi_text = gitignore.read_text(encoding="utf-8", errors="replace")
        if ".env" in gi_text:
            results.append(
                CheckResult(
                    check_id="GRD002",
                    pillar="guardrails",
                    status="PASS",
                    blocking=False,
                    summary=".gitignore protects local .env / secret files.",
                )
            )
        else:
            results.append(
                CheckResult(
                    check_id="GRD002",
                    pillar="guardrails",
                    status="WARN",
                    blocking=False,
                    summary=".gitignore does not ignore .env secret files.",
                    required_action="Add .env* (except !.env.example) and local agent overlays to .gitignore.",
                    reference="references/context-and-skills-templates.md",
                )
            )

    # 6. Task Ledger & Multi-Agent Governance (When Present)
    ledger_dirs = [
        rel
        for rel in ("docs/tasks",)
        if (root / rel).is_dir()
        and any(
            p.is_file() and p.suffix == ".md" and p.name not in {"README.md", "TODO.md"}
            for p in (root / rel).iterdir()
        )
    ]
    tracker_templates = [
        rel
        for rel in (".github/ISSUE_TEMPLATE", ".gitlab/issue_templates", ".gitea/ISSUE_TEMPLATE", ".cnb/ISSUE_TEMPLATE")
        if (root / rel).exists()
    ]
    if ledger_dirs or tracker_templates:
        results.append(
            CheckResult(
                check_id="LDG000",
                pillar="ledger",
                status="PASS",
                blocking=False,
                summary=f"Machine-readable task ledger present ({', '.join(ledger_dirs + tracker_templates)}).",
            )
        )
    else:
        results.append(
            CheckResult(
                check_id="LDG000",
                pillar="ledger",
                status="WARN",
                blocking=False,
                summary="No machine-readable task ledger (task files or a tracker issue template); an unattended run has nothing to pick from.",
                required_action=(
                    "Solo: add thin task files with status, depends_on, owned_paths, acceptance and tier, validated by a script. "
                    "Team: add an issue body template with a human summary and an agent contract."
                ),
                reference="references/task-ledger-and-dispatch.md",
            )
        )

    if ledger_dirs:
        ledger_dir = ledger_dirs[0]
        script_candidates = [
            "tools/task_ledger.py",
            "scripts/task_ledger.py",
            ".agents/skills/task-ledger/scripts/task_ledger.py",
            "docs/tools/build_ledger.py",
            "docs/tools/task_ledger.py",
        ]
        found_scripts = [rel for rel in script_candidates if (root / rel).is_file()]
        gate_files: list[Path] = []
        for single in (
            "package.json",
            "Makefile",
            "justfile",
            "Justfile",
            "Taskfile.yml",
            "Taskfile.yaml",
            ".pre-commit-config.yaml",
            "lefthook.yml",
            ".lefthook.yml",
            ".gitlab-ci.yml",
        ):
            p = root / single
            if p.is_file():
                gate_files.append(p)
        for folder in (".husky", ".github/workflows"):
            d = root / folder
            if d.is_dir():
                gate_files.extend(p for p in d.iterdir() if p.is_file())

        script_names = {Path(s).name for s in found_scripts} | {"task_ledger.py", "build_ledger.py"}
        wired_in_gates = any(
            any(name in gf.read_text(encoding="utf-8", errors="replace") for name in script_names)
            for gf in gate_files
        )

        if found_scripts and wired_in_gates:
            results.append(
                CheckResult(
                    check_id="LDG001",
                    pillar="ledger",
                    status="PASS",
                    blocking=False,
                    summary=f"Task ledger ({ledger_dir}) has validator ({found_scripts[0]}) wired into check/CI gates.",
                )
            )
        elif not found_scripts:
            results.append(
                CheckResult(
                    check_id="LDG001",
                    pillar="ledger",
                    status="WARN",
                    blocking=False,
                    summary=f"Task cards found in {ledger_dir}, but no deterministic ledger validator/builder script was detected.",
                    required_action="Copy scripts/task_ledger.py into tools/ or scripts/ and wire `task_ledger.py check --ratchet-from <base>` into canonical check/CI gates (the merge base in CI, not HEAD).",
                    reference="references/task-ledger-and-dispatch.md",
                )
            )
        else:
            results.append(
                CheckResult(
                    check_id="LDG001",
                    pillar="ledger",
                    status="WARN",
                    blocking=False,
                    summary=f"Task ledger ({ledger_dir}) and {found_scripts[0]} exist, but are not wired into canonical check/hook/CI gates.",
                    required_action=f"Wire {found_scripts[0]} check into package.json/Makefile check, Git hooks, or CI so stale boards and broken cards are caught automatically.",
                    reference="references/task-ledger-and-dispatch.md",
                )
            )

        card_files = [
            p
            for p in (root / ledger_dir).iterdir()
            if p.is_file() and p.suffix == ".md" and p.name not in {"README.md", "TODO.md"}
        ]
        if len(card_files) > 50:
            total_lines = sum(
                len(p.read_text(encoding="utf-8", errors="replace").splitlines())
                for p in card_files
            )
            results.append(
                CheckResult(
                    check_id="LDG002",
                    pillar="ledger",
                    status="WARN",
                    blocking=False,
                    summary=(
                        f"Hot task ledger ({ledger_dir}) holds {len(card_files)} card files "
                        f"({total_lines} lines); uncompacted cards bloat context and search noise above 50 files."
                    ),
                    required_action=(
                        "Graduate durable decisions into docs/design/ and compact finished cards via "
                        "`task_ledger.py archive --milestone <slug>`."
                    ),
                    reference="references/task-ledger-and-dispatch.md",
                )
            )

    results = [CheckResult(**{**asdict(r), "item": ITEM_OF.get(r.check_id, "")}) for r in results]
    return size, mode, mode_reason, results


def main() -> int:
    parser = argparse.ArgumentParser(description="Audit repository AI-Agent Harness readiness.")
    parser.add_argument("repo_root", nargs="?", default=".", help="Path to target repository root")
    parser.add_argument("--json", action="store_true", help="Output structured JSON report")
    parser.add_argument("--strict", action="store_true", help="Exit 1 if any blocking check is MISSING or FAIL")
    parser.add_argument(
        "--mode", choices=("auto", "solo", "team"), default="auto",
        help="Collaboration stage: solo (one human directing agents) or team; auto infers from commit authors",
    )
    args = parser.parse_args()

    root = Path(args.repo_root).resolve()
    if not root.is_dir():
        print(f"Error: repository root does not exist: {root}", file=sys.stderr)
        return 2

    size, mode, mode_reason, checks = audit_repository(root, args.mode)
    blocking_failures = [c for c in checks if c.blocking and c.status in {"MISSING", "FAIL"}]
    status, nxt, pre = readiness(checks, mode)

    if args.json:
        payload = {
            "repo_root": str(root),
            "stage": mode,
            "stage_reason": mode_reason,
            "codebase_size": size,
            "blocking_failures": len(blocking_failures),
            "readiness": status,
            "next_to_build": nxt,
            "preconditions": dict(pre),
            "checks": [asdict(c) for c in checks],
        }
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        print(f"=== Agent-Friendly Repo Audit: {root.name} (stage: {mode}, {mode_reason}; codebase: {size}) ===")
        for item in checks:
            badge = {
                "PASS": "[PASS]   ",
                "WARN": "[WARN]   ",
                "MISSING": "[MISSING]",
                "FAIL": "[FAIL]   ",
            }.get(item.status, f"[{item.status}]")
            print(f"  {badge} {item.check_id} ({item.pillar}): {item.summary}")
            if item.required_action and item.status != "PASS":
                print(f"            -> action: {item.required_action}")
                if item.reference:
                    print(f"            -> ref:    {item.reference}")
        print("")
        print("Kernel readiness (I-items as in SKILL.md):")
        for key, name in ITEMS.items():
            note = f"  - review: {BY_HAND[key]}" if status[key] == "by hand" else ""
            print(f"  {key:4} {name:34} {status[key]}{note}")
        if nxt:
            ids = ", ".join(c.check_id for c in checks if c.item == nxt and c.status != "PASS")
            print(f"Next to build: {nxt} {ITEMS[nxt]} ({ids})")
        met = sum(1 for _, v in pre if v == "met")
        print(f"Unattended-run preconditions: {met}/{len(pre)} met; "
              f"unmet: {', '.join(n for n, v in pre if v == 'unmet') or 'none'}; "
              f"check by hand: {', '.join(n for n, v in pre if v == 'check by hand') or 'none'}")
        print(
            f"Summary: total={len(checks)} blocking_issues={len(blocking_failures)} "
            f"warnings={sum(1 for c in checks if c.status == 'WARN')}"
        )

    if args.strict and blocking_failures:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
