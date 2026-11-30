#!/usr/bin/env python3
"""Stack-agnostic task ledger manager and guardrail validator for AI-agent workflows.

Uses Python 3 standard library only so it can be run or copied into any repository
without installing third-party dependencies.

Subcommands:
  init       Initialize <tasks-dir> with templates, subdirectories, and README.md
  new        Create a new atomic task card from template (fails if ID already exists)
  validate   Worker-safe single-card check (never reads or writes README.md)
  build      Validate cards + DAG/ownership invariants and regenerate README.md
  check      Full ledger gate (cards + DAG + concurrency collisions + board sync)
  archive    Compact eligible done/cancelled cards into archive/<milestone>.md
"""

from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import asdict, dataclass
import json
from pathlib import Path
import re
import subprocess
import sys

VALID_STATUSES = ("draft", "ready", "in_progress", "in_review", "done", "cancelled")
OPEN_STATUSES = ("in_progress", "in_review", "ready", "draft")
ID_RE = re.compile(r"^[A-Za-z0-9]+(?:-[A-Za-z0-9]+)+$")
MILESTONE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
ARCHIVED_ROW_RE = re.compile(
    r"^\|\s*(?:`([A-Za-z0-9]+(?:-[A-Za-z0-9]+)+)`|\[([A-Za-z0-9]+(?:-[A-Za-z0-9]+)+)\]\([^)]+\))\s*\|\s*`(done|cancelled)`\s*\|"
)
FENCE_RE = re.compile(r"^(```|~~~).*?^\1[ \t]*$", re.M | re.S)
H2_RE = re.compile(r"^##[ \t]+(.+?)[ \t]*$", re.M)
CHECKBOX_RE = re.compile(r"^[ \t]*[-*][ \t]+\[([ xX])\][ \t]+", re.M)

ALLOWED_KEYS = frozenset(
    {
        "id",
        "title",
        "status",
        "module",
        "owner",
        "reviewer",
        "depends_on",
        "blocker",
        "next_step",
        "design_ref",
        "owned_paths",
        "shared_touches",
        "summary",
        "tier",
    }
)
LIST_KEYS = frozenset({"depends_on", "owned_paths", "shared_touches"})
# Autonomy tier: what an unattended run may do with this card. Optional; empty means "decide before running".
# Who decides the merge: the gates (green), an independent verifier (yellow), or a human (red).
TIER_VALUES = frozenset({"self-merge", "verifier-merge", "human-decision"})
REQUIRED_KEYS = ("id", "title", "status", "module")
EMPTY_TOKENS = frozenset({"", "none", "无", "n/a", "-"})
UNASSIGNED_TOKENS = frozenset({"", "unassigned", "待分配", "tbd", "none", "无", "<owner>"})
UNSET_NEXT_TOKENS = frozenset({"", "tbd", "none", "无", "<next-step>"})
UNSET_SUMMARY_TOKENS = frozenset({"", "none", "无", "tbd", "<summary>"})
PLACEHOLDER_SUBSTRINGS = ("<tbd>", "not started.", "未开始。", "<changed>", "<verified>")

REQUIRED_SECTIONS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("Goal & Non-Goals", ("goal & non-goals", "goal and non-goals", "要做什么")),
    ("Read First", ("read first", "先读什么")),
    ("Write Scope", ("write scope", "修改范围")),
    ("Acceptance Criteria", ("acceptance criteria", "怎样算完成", "完成条件")),
    ("Current Result", ("current result", "当前结果")),
)
# Optional sections, required only by the readiness (TL014) and decision (TL015) rules.
SUMMARY_SECTION_ALIASES = ("summary (for humans)", "summary", "一句话说明")
DECISION_SECTION_ALIASES = ("decision needed", "待决")
DECISION_FIELDS = (("question", "问题"), ("options", "选项"), ("recommendation", "建议"))
# Recommended blocker prefixes: "decision:" needs human authority; "arbitration:" needs more context (a verifier
# tries first). Projects may use their own; the dispatcher reads them from its charter.
DECISION_PREFIXES = ("decision:", "决策：", "决策:")
DECISION_HEADING_RE = re.compile(r"^(#{2,3})\s*(decision needed|待决)\s*$", re.I | re.M)


def find_decision_section(body: str) -> str | None:
    """Text of a `## Decision Needed` (or `###`) section, up to the next heading of the same or higher level."""
    match = DECISION_HEADING_RE.search(body)
    if not match:
        return None
    level = len(match.group(1))
    rest = body[match.end():]
    end = re.search(rf"^#{{1,{level}}}\s", rest, re.M)
    return rest[: end.start()].strip() if end else rest.strip()

STATUS_LABELS = {
    "en": {
        "blocked": "Blocked (Needs Attention)",
        "in_progress": "In Progress",
        "in_review": "In Review",
        "ready": "Ready",
        "draft": "Draft",
        "done": "Done",
        "cancelled": "Cancelled",
    },
    "zh": {
        "blocked": "受阻需介入",
        "in_progress": "进行中",
        "in_review": "待验收",
        "ready": "可开始",
        "draft": "待准备",
        "done": "已完成",
        "cancelled": "已取消",
    },
}

MAX_CARD_LINES = 140
MAX_HOT_TERMINAL_CARDS = 30
TEMPLATE_SKIP_FILES = frozenset({"README.md", "TODO.md"})
ARCHIVED_BANNER_HEADING = "> **[ARCHIVED TASK CARD — NOT CURRENT IMPLEMENTATION TRUTH]**"


def parse_archived_registry_text(text: str) -> dict[str, str]:
    archived: dict[str, str] = {}
    for line in text.splitlines():
        m = ARCHIVED_ROW_RE.match(line.strip())
        if not m:
            continue
        card_id = m.group(1) or m.group(2)
        status = m.group(3)
        if card_id:
            archived[card_id] = status
    return archived


def load_archived_registry(tasks_dir: Path) -> dict[str, str]:
    archive_dir = tasks_dir / "archive"
    if not archive_dir.is_dir():
        return {}
    archived: dict[str, str] = {}
    for path in sorted(archive_dir.glob("*.md")):
        if path.name == "README.md":
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        archived.update(parse_archived_registry_text(text))
    return archived


@dataclass(frozen=True)
class Finding:
    check_id: str
    card_id: str
    blocking: bool
    message: str
    fix: str = ""
    verify_cmd: str = ""
    ratchet_state: str = ""  # introduced | existing_debt


@dataclass
class TaskCard:
    id: str
    title: str
    status: str
    module: str
    owner: str
    reviewer: str
    depends_on: list[str]
    blocker: str
    next_step: str
    design_ref: str
    owned_paths: list[str]
    shared_touches: list[str]
    summary: str
    tier: str
    body: str
    line_count: int
    raw_path: str
    raw_frontmatter: dict[str, object]


def _unquote(val: str) -> str:
    val = val.strip()
    if len(val) >= 2 and ((val[0] == '"' and val[-1] == '"') or (val[0] == "'" and val[-1] == "'")):
        return val[1:-1]
    return val


def _split_inline_list(expr: str) -> tuple[list[str] | None, str | None]:
    inner = expr[1:-1].strip()
    if not inner:
        return [], None
    items: list[str] = []
    cur: list[str] = []
    quote: str | None = None
    for ch in inner:
        if quote:
            cur.append(ch)
            if ch == quote:
                quote = None
            continue
        if ch in ("'", '"'):
            quote = ch
            cur.append(ch)
        elif ch == ",":
            token = _unquote("".join(cur))
            if token:
                items.append(token)
            cur = []
        else:
            cur.append(ch)
    if quote is not None:
        return None, f"Unclosed quote in inline list: {expr!r}"
    token = _unquote("".join(cur))
    if token:
        items.append(token)
    return items, None


def parse_frontmatter(text: str) -> tuple[dict[str, object] | None, str, str | None]:
    """Parse minimal YAML frontmatter without external packages."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return None, text, "Missing opening YAML frontmatter delimiter '---' on line 1."

    end_idx: int | None = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            end_idx = idx
            break
    if end_idx is None:
        return None, text, "Missing closing YAML frontmatter delimiter '---'."

    data: dict[str, object] = {}
    current_list_key: str | None = None
    for raw in lines[1:end_idx]:
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if raw[0].isspace():
            if current_list_key is not None and stripped.startswith("-"):
                item_val = _unquote(stripped[1:])
                lst = data[current_list_key]
                assert isinstance(lst, list)
                if item_val:
                    lst.append(item_val)
                continue
            return None, text, f"Unsupported indented YAML line: {raw!r}"

        current_list_key = None
        if ":" not in raw:
            return None, text, f"Malformed YAML frontmatter line (missing ':'): {raw!r}"
        key, rest = raw.split(":", 1)
        key = key.strip()
        rest = rest.strip()
        if not key:
            return None, text, f"Empty key in frontmatter line: {raw!r}"

        if rest == "":
            if key in LIST_KEYS:
                data[key] = []
                current_list_key = key
            else:
                data[key] = ""
        elif rest.startswith("[") and rest.endswith("]"):
            parsed_list, err = _split_inline_list(rest)
            if err or parsed_list is None:
                return None, text, err or "Invalid inline list"
            data[key] = parsed_list
        else:
            data[key] = _unquote(rest)

    body = "\n".join(lines[end_idx + 1 :]).lstrip("\n")
    return data, body, None


def _normalize_blocker(val: str) -> str:
    cleaned = val.strip()
    if cleaned.lower() in EMPTY_TOKENS:
        return ""
    return cleaned


def _extract_sections(body: str) -> dict[str, str]:
    clean = FENCE_RE.sub(lambda m: "\n" * m.group(0).count("\n"), body)
    matches = list(H2_RE.finditer(clean))
    sections: dict[str, str] = {}
    for idx, match in enumerate(matches):
        heading = match.group(1).strip().lower()
        start = match.end()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(clean)
        sections[heading] = clean[start:end].strip()
    return sections


def _find_section(sections: dict[str, str], aliases: tuple[str, ...]) -> str | None:
    for alias in aliases:
        if alias in sections:
            return sections[alias]
    return None


def normalize_repo_path(path_str: str) -> str:
    p = path_str.strip()
    while p.startswith("./"):
        p = p[2:]
    if p != ".":
        p = p.rstrip("/")
    return p


def paths_overlap(p1: str, p2: str) -> bool:
    if p1 == "." or p2 == ".":
        return True
    return p1 == p2 or p1.startswith(p2 + "/") or p2.startswith(p1 + "/")


def load_and_validate_card(
    stem: str, text: str, rel_path: str, tasks_dir_str: str
) -> tuple[TaskCard | None, list[Finding]]:
    findings: list[Finding] = []
    verify_card_cmd = f"python3 scripts/task_ledger.py validate {rel_path}"

    fm, body, err = parse_frontmatter(text)
    if err or fm is None:
        findings.append(
            Finding(
                check_id="TL002",
                card_id=stem,
                blocking=True,
                message=f"Malformed YAML frontmatter: {err}",
                fix="Start card with valid YAML frontmatter enclosed by '---' lines.",
                verify_cmd=verify_card_cmd,
            )
        )
        return None, findings

    unknown_keys = sorted(set(fm.keys()) - ALLOWED_KEYS)
    if unknown_keys:
        findings.append(
            Finding(
                check_id="TL002",
                card_id=stem,
                blocking=True,
                message=f"Unknown frontmatter key(s): {', '.join(unknown_keys)}.",
                fix=f"Use only supported keys: {', '.join(sorted(ALLOWED_KEYS))}.",
                verify_cmd=verify_card_cmd,
            )
        )

    for k in REQUIRED_KEYS:
        v = fm.get(k)
        if not isinstance(v, str) or not v.strip():
            if k == "id":
                findings.append(
                    Finding(
                        check_id="TL001",
                        card_id=stem,
                        blocking=True,
                        message="Missing required frontmatter key 'id'.",
                        fix=f"Add `id: {stem}` to frontmatter.",
                        verify_cmd=verify_card_cmd,
                    )
                )
            else:
                findings.append(
                    Finding(
                        check_id="TL002",
                        card_id=stem,
                        blocking=True,
                        message=f"Missing or empty required frontmatter key '{k}'.",
                        fix=f"Set a non-empty string value for `{k}`.",
                        verify_cmd=verify_card_cmd,
                    )
                )

    for lk in LIST_KEYS:
        if lk in fm and not isinstance(fm[lk], list):
            findings.append(
                Finding(
                    check_id="TL002",
                    card_id=stem,
                    blocking=True,
                    message=f"Frontmatter key '{lk}' must be a YAML list.",
                    fix=f"Write `{lk}: []` or `{lk}: [item1, item2]`.",
                    verify_cmd=verify_card_cmd,
                )
            )

    for sk in ALLOWED_KEYS - LIST_KEYS:
        if sk in fm and isinstance(fm[sk], list):
            findings.append(
                Finding(
                    check_id="TL002",
                    card_id=stem,
                    blocking=True,
                    message=f"Frontmatter key '{sk}' must be a scalar string, not a list.",
                    fix=f"Replace list with a single string value for `{sk}`.",
                    verify_cmd=verify_card_cmd,
                )
            )

    tier = fm.get("tier")
    if isinstance(tier, str) and tier.strip() and tier.strip() not in TIER_VALUES:
        findings.append(
            Finding(
                check_id="TL013",
                card_id=stem,
                blocking=True,
                message=f"Invalid tier '{tier.strip()}'.",
                fix=f"Use one of: {', '.join(sorted(TIER_VALUES))}.",
                verify_cmd=verify_card_cmd,
            )
        )

    card_id = str(fm.get("id", "")).strip()
    if card_id:
        if card_id != stem:
            findings.append(
                Finding(
                    check_id="TL001",
                    card_id=stem,
                    blocking=True,
                    message=f"Frontmatter id '{card_id}' does not match filename '{stem}.md'.",
                    fix=f"Set `id: {stem}` or rename the file to '{card_id}.md'.",
                    verify_cmd=verify_card_cmd,
                )
            )
        elif not ID_RE.match(card_id):
            findings.append(
                Finding(
                    check_id="TL001",
                    card_id=stem,
                    blocking=True,
                    message=f"Card id '{card_id}' must use '<PREFIX>-<NUM>' format (e.g. CORE-001).",
                    fix="Use hyphenated alphanumeric ID such as 'CORE-001' or 'C0-010'.",
                    verify_cmd=verify_card_cmd,
                )
            )

    status = str(fm.get("status", "")).strip()
    if status and status not in VALID_STATUSES:
        findings.append(
            Finding(
                check_id="TL002",
                card_id=stem,
                blocking=True,
                message=f"Invalid status '{status}'. Must be one of: {', '.join(VALID_STATUSES)}.",
                fix=f"Set `status` to one of {', '.join(VALID_STATUSES)}; put outcome notes in `summary`.",
                verify_cmd=verify_card_cmd,
            )
        )

    card = TaskCard(
        id=card_id or stem,
        title=str(fm.get("title", "")).strip() if isinstance(fm.get("title", ""), str) else "",
        status=status,
        module=str(fm.get("module", "")).strip() if isinstance(fm.get("module", ""), str) else "",
        owner=str(fm.get("owner", "unassigned")).strip()
        if isinstance(fm.get("owner", "unassigned"), str)
        else "",
        reviewer=str(fm.get("reviewer", "verifier")).strip()
        if isinstance(fm.get("reviewer", "verifier"), str)
        else "",
        depends_on=[str(x).strip() for x in fm.get("depends_on", [])]
        if isinstance(fm.get("depends_on"), list)
        else [],
        blocker=_normalize_blocker(str(fm.get("blocker", "")))
        if isinstance(fm.get("blocker", ""), str)
        else "",
        next_step=str(fm.get("next_step", "")).strip()
        if isinstance(fm.get("next_step", ""), str)
        else "",
        design_ref=str(fm.get("design_ref", "")).strip()
        if isinstance(fm.get("design_ref", ""), str)
        else "",
        owned_paths=[str(x).strip() for x in fm.get("owned_paths", [])]
        if isinstance(fm.get("owned_paths"), list)
        else [],
        shared_touches=[str(x).strip() for x in fm.get("shared_touches", [])]
        if isinstance(fm.get("shared_touches"), list)
        else [],
        summary=str(fm.get("summary", "")).strip()
        if isinstance(fm.get("summary", ""), str)
        else "",
        tier=str(fm.get("tier", "")).strip() if isinstance(fm.get("tier", ""), str) else "",
        body=body,
        line_count=len(text.splitlines()),
        raw_path=rel_path,
        raw_frontmatter=fm,
    )

    sections = _extract_sections(body)
    missing_sections = [
        canonical for canonical, aliases in REQUIRED_SECTIONS if _find_section(sections, aliases) is None
    ]
    if missing_sections:
        findings.append(
            Finding(
                check_id="TL003",
                card_id=stem,
                blocking=True,
                message=f"Missing required H2 section(s): {', '.join(missing_sections)}.",
                fix=f"Add H2 headings for: {', '.join(missing_sections)}.",
                verify_cmd=verify_card_cmd,
            )
        )

    # TL004: Ownership & next-step completeness
    if status in {"in_progress", "in_review", "done"}:
        if card.owner.lower() in UNASSIGNED_TOKENS:
            findings.append(
                Finding(
                    check_id="TL004",
                    card_id=stem,
                    blocking=True,
                    message=f"Status '{status}' requires a concrete `owner` (got {card.owner!r}).",
                    fix="Set `owner` to the assigned agent/person handle.",
                    verify_cmd=verify_card_cmd,
                )
            )
        if not card.owned_paths:
            findings.append(
                Finding(
                    check_id="TL004",
                    card_id=stem,
                    blocking=True,
                    message=f"Status '{status}' requires non-empty `owned_paths` (use `[none]` for read-only tasks).",
                    fix="List exclusive paths in `owned_paths`, or `[none]` for read-only work.",
                    verify_cmd=verify_card_cmd,
                )
            )

    if status in {"ready", "in_progress", "in_review"} or card.blocker:
        if card.next_step.lower() in UNSET_NEXT_TOKENS:
            findings.append(
                Finding(
                    check_id="TL004",
                    card_id=stem,
                    blocking=True,
                    message="Active or blocked cards require a concrete `next_step`.",
                    fix="Set `next_step` to one concrete action to advance or unblock this card.",
                    verify_cmd=verify_card_cmd,
                )
            )

    # TL005: Completion & honesty invariants
    ac_body = _find_section(sections, REQUIRED_SECTIONS[3][1]) or ""
    cr_body = _find_section(sections, REQUIRED_SECTIONS[4][1]) or ""
    if status and status not in {"draft", "cancelled"}:
        if not CHECKBOX_RE.search(ac_body):
            findings.append(
                Finding(
                    check_id="TL005",
                    card_id=stem,
                    blocking=True,
                    message=f"Status '{status}' requires at least one `- [ ]` / `- [x]` item under Acceptance Criteria.",
                    fix="Add verifiable behavioral checklist items under Acceptance Criteria.",
                    verify_cmd=verify_card_cmd,
                )
            )

    if status in {"in_review", "done"}:
        clean_body = FENCE_RE.sub("", body)
        marks = CHECKBOX_RE.findall(clean_body)
        unchecked_count = sum(1 for m in marks if m == " ")
        checked_count = sum(1 for m in marks if m.lower() == "x")
        if unchecked_count > 0:
            findings.append(
                Finding(
                    check_id="TL005",
                    card_id=stem,
                    blocking=True,
                    message=f"Status '{status}' has {unchecked_count} unchecked `- [ ]` item(s).",
                    fix="Verify and check off all `- [x]` criteria, or move unresolved scope to a new card.",
                    verify_cmd=verify_card_cmd,
                )
            )
        if checked_count == 0:
            findings.append(
                Finding(
                    check_id="TL005",
                    card_id=stem,
                    blocking=True,
                    message=f"Status '{status}' has no checked `- [x]` acceptance criteria.",
                    fix="Check off verified acceptance criteria (`- [x]`).",
                    verify_cmd=verify_card_cmd,
                )
            )
        if card.summary.lower() in UNSET_SUMMARY_TOKENS:
            findings.append(
                Finding(
                    check_id="TL005",
                    card_id=stem,
                    blocking=True,
                    message=f"Status '{status}' requires a one-line `summary`.",
                    fix="Summarize the verified deliverable and check scope in `summary`.",
                    verify_cmd=verify_card_cmd,
                )
            )
        cr_lower = cr_body.lower()
        found_placeholders = [ph for ph in PLACEHOLDER_SUBSTRINGS if ph in cr_lower]
        if found_placeholders:
            findings.append(
                Finding(
                    check_id="TL005",
                    card_id=stem,
                    blocking=True,
                    message=f"Current Result still contains template placeholder(s): {', '.join(found_placeholders)}.",
                    fix="Fill Changed, Verified, Unverified, and Delivery with actual evidence.",
                    verify_cmd=verify_card_cmd,
                )
            )

    if status == "done" and card.blocker:
        findings.append(
            Finding(
                check_id="TL005",
                card_id=stem,
                blocking=True,
                message=f"Card marked 'done' still has non-empty `blocker`: {card.blocker!r}.",
                fix="Resolve and clear `blocker` (`\"\"`) before marking `done`.",
                verify_cmd=verify_card_cmd,
            )
        )

    # TL014: Definition of Ready - a worker must be able to start without asking.
    if status == "ready":
        missing: list[str] = []
        if card.owner.lower() in UNASSIGNED_TOKENS:
            missing.append("an accountable `owner`")
        if not card.owned_paths:
            missing.append("`owned_paths` (use `[none]` for read-only work)")
        if card.tier not in TIER_VALUES:
            missing.append("`tier`")
        summary_body = _find_section(sections, SUMMARY_SECTION_ALIASES)
        if summary_body is None or not summary_body.strip() or "<summary" in summary_body.lower():
            missing.append("a filled `Summary (for humans)` section")
        if missing:
            findings.append(
                Finding(
                    check_id="TL014",
                    card_id=stem,
                    blocking=True,
                    message=f"Card is 'ready' but not runnable without questions; missing: {'; '.join(missing)}.",
                    fix="Complete the contract (write scope, tier, human summary, acceptance) or keep `status: draft`.",
                    verify_cmd=verify_card_cmd,
                )
            )

    # TL015: A parked card that needs a human decision carries a decision-ready entry.
    if card.blocker.lower().startswith(DECISION_PREFIXES):
        decision_body = (find_decision_section(body) or "").lower()
        absent = [
            en for en, zh in DECISION_FIELDS
            if not re.search(rf"^\s*(?:[-*]|\d+[.)])?\s*\**({en}|{zh})\**\s*[:：]\s*\S", decision_body, re.M)
        ]
        if absent:
            findings.append(
                Finding(
                    check_id="TL015",
                    card_id=stem,
                    blocking=True,
                    message=f"Blocker asks for a human decision but the `Decision Needed` section lacks: {', '.join(absent)}.",
                    fix="Add `## Decision Needed` with `- Question:`, `- Options:` and `- Recommendation:` lines (plus evidence and the default if nobody answers).",
                    verify_cmd=verify_card_cmd,
                )
            )

    # TL006: Cancellation hygiene
    if status == "cancelled":
        if card.blocker:
            findings.append(
                Finding(
                    check_id="TL006",
                    card_id=stem,
                    blocking=True,
                    message="Cancelled card must have empty `blocker`.",
                    fix="Clear `blocker` when cancelling a card.",
                    verify_cmd=verify_card_cmd,
                )
            )
        if card.summary.lower() in UNSET_SUMMARY_TOKENS:
            findings.append(
                Finding(
                    check_id="TL006",
                    card_id=stem,
                    blocking=True,
                    message="Cancelled card must explain cancellation reason or superseding card ID in `summary`.",
                    fix="Set `summary` to e.g. 'Superseded by CORE-004' or cancellation reason.",
                    verify_cmd=verify_card_cmd,
                )
            )

    # TL007: Anti-bloat snapshot budget
    if card.line_count > MAX_CARD_LINES:
        findings.append(
            Finding(
                check_id="TL007",
                card_id=stem,
                blocking=False,
                message=f"Card is {card.line_count} lines (budget: <= {MAX_CARD_LINES}); risks turning ledger into a session log.",
                fix=f"Move deep traces/benchmarks to {tasks_dir_str}/notes/{stem}-<topic>.md or split follow-up work into a new card.",
                verify_cmd=verify_card_cmd,
            )
        )

    return card, findings


def check_graph_and_concurrency(
    cards: list[TaskCard],
    tasks_dir_str: str,
    archived_status: dict[str, str] | None = None,
    max_done: int = MAX_HOT_TERMINAL_CARDS,
) -> list[Finding]:
    findings: list[Finding] = []
    by_id = {c.id: c for c in cards}
    archived_map = archived_status or {}
    verify_all_cmd = f"python3 scripts/task_ledger.py check --tasks-dir {tasks_dir_str}"

    # TL001 (cold archive collision): card ID must never be reused after archiving
    for card in cards:
        if card.id in archived_map:
            findings.append(
                Finding(
                    check_id="TL001",
                    card_id=card.id,
                    blocking=True,
                    message=(
                        f"Card ID '{card.id}' already exists in cold archive with status '{archived_map[card.id]}' (IDs are never reused)."
                    ),
                    fix=(
                        f"Mint a new incremental card ID with `task_ledger.py new` and remove duplicate {tasks_dir_str}/{card.id}.md."
                    ),
                    verify_cmd=verify_all_cmd,
                )
            )

    # TL008: Dependency existence + acyclicity (checks hot cards + archived registry)
    for card in cards:
        for dep in card.depends_on:
            if dep not in by_id and dep not in archived_map:
                findings.append(
                    Finding(
                        check_id="TL008",
                        card_id=card.id,
                        blocking=True,
                        message=f"`depends_on` references missing card '{dep}'.",
                        fix=f"Create {tasks_dir_str}/{dep}.md or fix the card ID in `depends_on`.",
                        verify_cmd=verify_all_cmd,
                    )
                )

    color: dict[str, int] = {}  # 0=unvisited, 1=visiting, 2=done

    def dfs(cid: str, stack: list[str]) -> None:
        state = color.get(cid, 0)
        if state == 2:
            return
        if state == 1:
            cycle_start = stack.index(cid)
            cycle = " -> ".join(stack[cycle_start:] + [cid])
            findings.append(
                Finding(
                    check_id="TL008",
                    card_id=cid,
                    blocking=True,
                    message=f"Dependency cycle detected: {cycle}.",
                    fix="Break the cycle in `depends_on` so tasks form a DAG.",
                    verify_cmd=verify_all_cmd,
                )
            )
            return
        color[cid] = 1
        stack.append(cid)
        for dep in sorted(by_id[cid].depends_on):
            if dep in by_id:
                dfs(dep, stack)
        stack.pop()
        color[cid] = 2

    for cid in sorted(by_id):
        if color.get(cid, 0) == 0:
            dfs(cid, [])

    # TL009: Topological status consistency (zombie foundation guard, incl. cold archive)
    for card in cards:
        if card.status == "done":
            for dep_id in card.depends_on:
                dep_status = by_id[dep_id].status if dep_id in by_id else archived_map.get(dep_id)
                if dep_status is not None and dep_status != "done":
                    findings.append(
                        Finding(
                            check_id="TL009",
                            card_id=card.id,
                            blocking=True,
                            message=(
                                f"Card is 'done' while dependency '{dep_id}' is '{dep_status}'."
                            ),
                            fix=(
                                f"Accept/finish '{dep_id}' first, or update `depends_on` if '{dep_id}' was cancelled."
                            ),
                            verify_cmd=verify_all_cmd,
                        )
                    )
        elif card.status == "in_progress" and not card.blocker:
            for dep_id in card.depends_on:
                dep_status = by_id[dep_id].status if dep_id in by_id else archived_map.get(dep_id)
                if dep_status is not None and dep_status not in {"in_review", "done"}:
                    findings.append(
                        Finding(
                            check_id="TL009",
                            card_id=card.id,
                            blocking=True,
                            message=(
                                f"Unblocked card is 'in_progress' while dependency '{dep_id}' is '{dep_status}'."
                            ),
                            fix=(
                                f"Wait until '{dep_id}' reaches 'in_review'/'done', or record a `blocker` on '{card.id}'."
                            ),
                            verify_cmd=verify_all_cmd,
                        )
                    )

    # TL010: Concurrent in_progress write-set collision check
    active = sorted((c for c in cards if c.status == "in_progress" and not c.blocker), key=lambda c: c.id)
    for i, c1 in enumerate(active):
        p1_list = [normalize_repo_path(p) for p in c1.owned_paths if p.strip().lower() not in EMPTY_TOKENS]
        for c2 in active[i + 1 :]:
            p2_list = [normalize_repo_path(p) for p in c2.owned_paths if p.strip().lower() not in EMPTY_TOKENS]
            overlaps = sorted(
                {
                    f"{p1} <-> {p2}"
                    for p1 in p1_list
                    for p2 in p2_list
                    if p1 and p2 and paths_overlap(p1, p2)
                }
            )
            if overlaps:
                findings.append(
                    Finding(
                        check_id="TL010",
                        card_id=c2.id,
                        blocking=True,
                        message=(
                            f"Concurrent `in_progress` cards '{c1.id}' and '{c2.id}' have overlapping `owned_paths`: "
                            + ", ".join(overlaps)
                        ),
                        fix=(
                            "Serialize one card behind `depends_on` / `blocker`, or narrow `owned_paths` so parallel workers do not collide."
                        ),
                        verify_cmd=verify_all_cmd,
                    )
                )

    # TL012: Hot-set terminal card entropy warning
    if max_done >= 0:
        terminal_count = sum(1 for c in cards if c.status in {"done", "cancelled"})
        if terminal_count > max_done:
            findings.append(
                Finding(
                    check_id="TL012",
                    card_id="_ledger",
                    blocking=False,
                    message=(
                        f"Hot ledger contains {terminal_count} done/cancelled card(s) (budget: <= {max_done}); stale context is accumulating."
                    ),
                    fix=(
                        f"Compact completed cards into cold archive: python3 scripts/task_ledger.py archive --milestone <slug> --tasks-dir {tasks_dir_str}"
                    ),
                    verify_cmd=verify_all_cmd,
                )
            )

    return findings


def _cell(text: str) -> str:
    cleaned = " ".join((text or "").splitlines()).strip()
    if not cleaned or cleaned.lower() in EMPTY_TOKENS:
        return "—"
    return cleaned.replace("|", "\\|")


def _sort_key(card: TaskCard) -> tuple[str, int, str]:
    prefix, _, tail = card.id.partition("-")
    num = int(tail) if tail.isdigit() else 10**9
    return (prefix, num, card.id)


def render_board(cards: list[TaskCard], lang: str, archived_count: int = 0) -> str:
    labels = STATUS_LABELS[lang]
    if lang == "zh":
        lines = [
            "# 任务列表",
            "",
            "> 本页由 `task_ledger.py build` 自动生成，请勿手改。执行态只写在各任务卡的 YAML frontmatter 中；子工作区仅校验单卡，由汇总人统一生成本页。",
            "",
        ]
        counts = (
            f"受阻 {sum(1 for c in cards if c.blocker and c.status not in {'done', 'cancelled'})} · "
            f"进行中 {sum(1 for c in cards if c.status == 'in_progress')} · "
            f"待验收 {sum(1 for c in cards if c.status == 'in_review')} · "
            f"可开始 {sum(1 for c in cards if c.status == 'ready')} · "
            f"待准备 {sum(1 for c in cards if c.status == 'draft')} · "
            f"已完成 {sum(1 for c in cards if c.status == 'done')} · "
            f"已取消 {sum(1 for c in cards if c.status == 'cancelled')}"
        )
        lines += [f"共 {len(cards)} 张：{counts}。"]
        if archived_count > 0:
            lines.append(
                f"冷存归档 {archived_count} 张历史已完成/取消任务卡，详见 [archive/README.md](archive/README.md)。"
            )
        lines.append("")
    else:
        lines = [
            "# Task Board",
            "",
            "> Generated by `task_ledger.py build` — do not edit by hand. Status lives exclusively in each card's YAML frontmatter; workers validate single cards only and the coordinator rebuilds this board.",
            "",
        ]
        counts = (
            f"Blocked {sum(1 for c in cards if c.blocker and c.status not in {'done', 'cancelled'})} · "
            f"In Progress {sum(1 for c in cards if c.status == 'in_progress')} · "
            f"In Review {sum(1 for c in cards if c.status == 'in_review')} · "
            f"Ready {sum(1 for c in cards if c.status == 'ready')} · "
            f"Draft {sum(1 for c in cards if c.status == 'draft')} · "
            f"Done {sum(1 for c in cards if c.status == 'done')} · "
            f"Cancelled {sum(1 for c in cards if c.status == 'cancelled')}"
        )
        lines += [f"Total {len(cards)} cards: {counts}."]
        if archived_count > 0:
            lines.append(
                f"Cold archive: {archived_count} historical completed/cancelled card(s) compacted in [archive/README.md](archive/README.md)."
            )
        lines.append("")

    blocked = sorted(
        (c for c in cards if c.blocker and c.status not in {"done", "cancelled"}),
        key=lambda c: (OPEN_STATUSES.index(c.status) if c.status in OPEN_STATUSES else 99, _sort_key(c)),
    )
    if blocked:
        hdr = (
            "| 任务 | 目标 | 原状态 | 负责人 | 阻塞原因 | 下一步 |"
            if lang == "zh"
            else "| Task | Goal | Status | Owner | Blocker | Next Step |"
        )
        lines += [f"## {labels['blocked']}", "", hdr, "|---|---|---|---|---|---|"]
        for c in blocked:
            lines.append(
                f"| [{c.id}]({c.id}.md) | {_cell(c.title)} | `{c.status}` | {_cell(c.owner)} | {_cell(c.blocker)} | {_cell(c.next_step)} |"
            )
        lines.append("")

    for st in OPEN_STATUSES:
        group = sorted((c for c in cards if c.status == st and not c.blocker), key=_sort_key)
        if not group:
            continue
        hdr = (
            "| 任务 | 目标 | 模块 | 负责人 | 下一步 |"
            if lang == "zh"
            else "| Task | Goal | Module | Owner | Next Step |"
        )
        lines += [f"## {labels[st]}", "", hdr, "|---|---|---|---|---|"]
        for c in group:
            lines.append(
                f"| [{c.id}]({c.id}.md) | {_cell(c.title)} | {_cell(c.module)} | {_cell(c.owner)} | {_cell(c.next_step)} |"
            )
        lines.append("")

    done_cards = sorted((c for c in cards if c.status == "done"), key=_sort_key)
    lines += [f"## {labels['done']}", ""]
    if done_cards:
        modules: list[str] = []
        for c in done_cards:
            mod = c.module or "General"
            if mod not in modules:
                modules.append(mod)
        for mod in sorted(modules):
            hdr = "| 任务 | 目标 | 结论 |" if lang == "zh" else "| Task | Goal | Summary |"
            lines += [f"### {mod}", "", hdr, "|---|---|---|"]
            for c in done_cards:
                if (c.module or "General") == mod:
                    lines.append(f"| [{c.id}]({c.id}.md) | {_cell(c.title)} | {_cell(c.summary)} |")
            lines.append("")
    else:
        lines += ["_None yet._" if lang == "en" else "_暂无。_", ""]

    cancelled_cards = sorted((c for c in cards if c.status == "cancelled"), key=_sort_key)
    if cancelled_cards:
        hdr = "| 任务 | 目标 | 取消或取代说明 |" if lang == "zh" else "| Task | Goal | Reason / Superseded By |"
        lines += [f"## {labels['cancelled']}", "", hdr, "|---|---|---|"]
        for c in cancelled_cards:
            lines.append(f"| [{c.id}]({c.id}.md) | {_cell(c.title)} | {_cell(c.summary)} |")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def render_task_template(
    card_id: str = "AREA-001",
    title: str = "One-line behavioral goal",
    module: str = "core",
    lang: str = "en",
) -> str:
    if lang == "zh":
        return f"""---
id: {card_id}
title: {title}
status: draft
module: {module}
owner: unassigned
reviewer: verifier
depends_on: []
blocker: ""
next_step: 确认设计与改动边界后分配负责人
design_ref: docs/design/<spec>.md#<section> @ <git-sha>
owned_paths: []
shared_touches: []
tier: ""
summary: ""
---

# {card_id}：{title}

## 一句话说明

- <summary：改什么、为什么重要、人怎么判断已完成>

## 要做什么

说明交付的外部行为与改动产物；用一句话明确非目标（不做什么）。

## 先读什么

- 链接设计章节或接口定义（不要复制整份设计）。

## 修改范围

- 独占路径：`<path/to/dir-or-file>`
- 遇到即停：<例如"需要改动契约语义"或"设计与现状不符">，此时挂起提问，不要自行处理
- 共用文件协调：无（或列出需协调的公共文件）

## 怎样算完成

- [ ] AREA-1：列出一条可运行的验证行为或断言（不绑定内部实现细节），并写明验证命令。
- [ ] 相关检查命令（lint / typecheck / test）通过，边界诚实标注。

## 当前结果

- 改动：未开始。
- 检查：未运行。
- 尚未验证：待执行。
- 交付位置：未定。
"""
    return f"""---
id: {card_id}
title: {title}
status: draft
module: {module}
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

# {card_id}: {title}

## Summary (for humans)

- <summary: what changes, why it matters, how a human will know it is done>

## Goal & Non-Goals

Describe the observable deliverable and explicitly state what is out of scope.

## Read First

- Link specific design doc sections or contracts (do not duplicate specs here).

## Write Scope

- Exclusive paths: `<path/to/dir-or-file>`
- Stop if: <for example "the contract's meaning would change" or "the design and code disagree">; park and ask
- Shared touches: none (or list shared files requiring coordinator sign-off)

## Acceptance Criteria

- [ ] AREA-1: A runnable behavioral check or observable contract, with its verify command.
- [ ] Relevant lint, typecheck, and test gates pass with honest scope boundaries.

## Current Result

- Changed: Not started.
- Verified: Not run.
- Unverified: Pending execution.
- Delivery: Unassigned.
"""


def render_wave_template(lang: str) -> str:
    if lang == "zh":
        return """# 波次计划：<Wave Name>

本页仅负责多卡并发编排，不维护每张卡的状态列（状态只写在各自任务卡的 YAML frontmatter 中）。

## 1. 目标与非目标

- **目标**：一句话说明本波次交付的端到端能力。
- **非目标**：明确本波次不修改的边界模块或外部流程。

## 2. 批次与依赖（DAG）

| 批次 | 任务卡 | 前置依赖 | 并行说明 |
|---|---|---|---|
| Wave 1（契约冻结） | `[C0-001](../C0-001.md)` | 无 | 冻结并全仓签认后再启动 Wave 2 |
| Wave 2（独立并行） | `[MOD-001](../MOD-001.md)`, `[MOD-002](../MOD-002.md)` | `C0-001` | 各自在独立 worktree 执行 |
| Wave 3（集成验收） | `[INT-001](../INT-001.md)` | `MOD-001`, `MOD-002` | 汇总人合并后跑端到端检查 |

## 3. 文件独占所有权与契约冻结基线

| 文件 / 目录 | 主所有卡 | 冻结 SHA-256（契约卡适用） | 协调规则 |
|---|---|---|---|
| `docs/schema/<contract>.json` | `C0-001` | `<sha256>` | 冻结后修改需通知所有消费方并开增量卡 |
| `packages/<mod-a>/` | `MOD-001` | — | 独占修改；禁止在子分支运行 `task_ledger.py build` |

## 4. 设计条款到验收卡映射

| 设计条款 | 主要验收卡 | 授权边界（如适用） |
|---|---|---|
| `<spec.md#section>` | `MOD-001`, `INT-001` | 真实模型 / 真机 / 发布动作须单独授权 |
"""
    return """# Wave Plan: <Wave Name>

This file orchestrates parallel cards only. Never duplicate card status columns here (status lives exclusively in each card's YAML frontmatter).

## 1. Scope & Non-Goals

- **Goal**: One-sentence summary of the end-to-end capability delivered by this wave.
- **Non-Goals**: Boundaries, untouched loops, or deferred capabilities explicitly out of scope.

## 2. Wave DAG

| Wave | Cards | Depends On | Parallelism Notes |
|---|---|---|---|
| Wave 1 (Contract Freeze) | `[C0-001](../C0-001.md)` | None | Freeze schema/contracts and gather consumer sign-offs before Wave 2 |
| Wave 2 (Parallel Workers) | `[MOD-001](../MOD-001.md)`, `[MOD-002](../MOD-002.md)` | `C0-001` | Run in isolated git worktrees; never touch `README.md` |
| Wave 3 (Integration Gate) | `[INT-001](../INT-001.md)` | `MOD-001`, `MOD-002` | Coordinator merges branches, runs `build`, and verifies E2E |

## 3. Exclusive File Ownership & Freeze Baseline

| Path / Directory | Primary Owner Card | Frozen SHA-256 (Contracts) | Coordination Rule |
|---|---|---|---|
| `docs/schema/<contract>.json` | `C0-001` | `<sha256>` | Downstream workers raise a `blocker` rather than patching frozen files |
| `packages/<mod-a>/` | `MOD-001` | — | Exclusive write scope; worker runs `task_ledger.py validate` only |

## 4. Spec-to-Card Acceptance Matrix

| Spec Section | Primary Verification Card | Authorization Boundary (If Any) |
|---|---|---|
| `<spec.md#section>` | `MOD-001`, `INT-001` | Paid runs / hardware / deploys require explicit user approval |
"""


def detect_lang(tasks_dir: Path, card_texts: list[str], requested: str) -> str:
    if requested in ("en", "zh"):
        return requested
    readme = tasks_dir / "README.md"
    if readme.is_file() and "# 任务列表" in readme.read_text(encoding="utf-8", errors="replace")[:120]:
        return "zh"
    for text in card_texts:
        if any(zh in text for zh in ("## 要做什么", "## 怎样算完成", "## 当前结果")):
            return "zh"
    return "en"


def load_directory_ledger(
    tasks_dir: Path,
    requested_lang: str = "auto",
    max_done: int = MAX_HOT_TERMINAL_CARDS,
) -> tuple[list[TaskCard], list[Finding], str, dict[str, str]]:
    cards: list[TaskCard] = []
    findings: list[Finding] = []
    texts: list[str] = []

    if not tasks_dir.is_dir():
        findings.append(
            Finding(
                check_id="TL000",
                card_id="_ledger",
                blocking=True,
                message=f"Tasks directory does not exist: {tasks_dir}",
                fix=f"Run `python3 scripts/task_ledger.py init --tasks-dir {tasks_dir}`.",
            )
        )
        return cards, findings, ("en" if requested_lang == "auto" else requested_lang), {}

    card_files = sorted(
        p
        for p in tasks_dir.iterdir()
        if p.is_file() and p.suffix == ".md" and p.name not in TEMPLATE_SKIP_FILES
    )
    for path in card_files:
        text = path.read_text(encoding="utf-8", errors="replace")
        texts.append(text)
        card, card_findings = load_and_validate_card(path.stem, text, str(path), str(tasks_dir))
        findings.extend(card_findings)
        if card is not None:
            cards.append(card)

    lang = detect_lang(tasks_dir, texts, requested_lang)
    archived_status = load_archived_registry(tasks_dir)
    findings.extend(
        check_graph_and_concurrency(
            cards, str(tasks_dir), archived_status=archived_status, max_done=max_done
        )
    )
    return cards, findings, lang, archived_status


def load_git_ledger(
    repo_root: Path,
    rel_tasks_dir: str,
    git_ref: str,
    requested_lang: str = "auto",
    max_done: int = MAX_HOT_TERMINAL_CARDS,
) -> tuple[list[TaskCard], list[Finding], str, str | None, dict[str, str]]:
    clean_rel = rel_tasks_dir.strip("/")
    verify_ref = subprocess.run(
        ["git", "rev-parse", "--verify", git_ref],
        cwd=repo_root,
        capture_output=True,
        text=True,
    )
    if verify_ref.returncode != 0:
        raise RuntimeError(f"Invalid git ref {git_ref!r}: {verify_ref.stderr.strip()}")

    ls = subprocess.run(
        ["git", "ls-tree", "--name-only", git_ref, f"{clean_rel}/"],
        cwd=repo_root,
        capture_output=True,
        text=True,
    )
    if ls.returncode != 0:
        raise RuntimeError(f"git ls-tree failed: {ls.stderr.strip()}")

    cards: list[TaskCard] = []
    findings: list[Finding] = []
    texts: list[str] = []
    readme_text: str | None = None

    for rel_file in sorted(ls.stdout.splitlines()):
        if not rel_file.endswith(".md"):
            continue
        name = Path(rel_file).name
        show = subprocess.run(
            ["git", "show", f"{git_ref}:{rel_file}"],
            cwd=repo_root,
            capture_output=True,
            text=True,
        )
        if show.returncode != 0:
            raise RuntimeError(f"git show {git_ref}:{rel_file} failed: {show.stderr.strip()}")
        if name == "README.md":
            readme_text = show.stdout
            continue
        if name in TEMPLATE_SKIP_FILES:
            continue
        texts.append(show.stdout)
        card, card_findings = load_and_validate_card(Path(name).stem, show.stdout, rel_file, clean_rel)
        findings.extend(card_findings)
        if card is not None:
            cards.append(card)

    archived_status: dict[str, str] = {}
    ls_arch = subprocess.run(
        ["git", "ls-tree", "--name-only", git_ref, f"{clean_rel}/archive/"],
        cwd=repo_root,
        capture_output=True,
        text=True,
    )
    if ls_arch.returncode == 0:
        for rel_arch in sorted(ls_arch.stdout.splitlines()):
            if not rel_arch.endswith(".md") or Path(rel_arch).name == "README.md":
                continue
            show_arch = subprocess.run(
                ["git", "show", f"{git_ref}:{rel_arch}"],
                cwd=repo_root,
                capture_output=True,
                text=True,
            )
            if show_arch.returncode == 0:
                archived_status.update(parse_archived_registry_text(show_arch.stdout))

    lang = requested_lang
    if lang == "auto":
        if readme_text and "# 任务列表" in readme_text[:120]:
            lang = "zh"
        elif any(any(zh in t for zh in ("## 要做什么", "## 怎样算完成")) for t in texts):
            lang = "zh"
        else:
            lang = "en"

    if cards or archived_status or readme_text is not None:
        findings.extend(
            check_graph_and_concurrency(
                cards, clean_rel, archived_status=archived_status, max_done=max_done
            )
        )
    return cards, findings, lang, readme_text, archived_status


def _print_findings(findings: list[Finding]) -> None:
    for f in findings:
        tag = f.ratchet_state.upper() if f.ratchet_state else ("FAIL" if f.blocking else "WARN")
        print(f"  [{tag:13s}] {f.check_id} ({f.card_id}): {f.message}")
        if f.fix:
            print(f"                  -> fix: {f.fix}")
        if f.verify_cmd:
            print(f"                  -> verify: {f.verify_cmd}")


def cmd_init(args: argparse.Namespace) -> int:
    tasks_dir = Path(args.tasks_dir)
    lang = "en" if args.lang == "auto" else args.lang
    (tasks_dir / "templates").mkdir(parents=True, exist_ok=True)
    (tasks_dir / "waves").mkdir(parents=True, exist_ok=True)
    (tasks_dir / "notes").mkdir(parents=True, exist_ok=True)

    task_tpl = tasks_dir / "templates" / "task.md"
    wave_tpl = tasks_dir / "templates" / "wave-plan.md"
    readme_path = tasks_dir / "README.md"

    written: list[str] = []
    if args.force or not task_tpl.exists():
        task_tpl.write_text(render_task_template(lang=lang), encoding="utf-8")
        written.append(str(task_tpl))
    if args.force or not wave_tpl.exists():
        wave_tpl.write_text(render_wave_template(lang=lang), encoding="utf-8")
        written.append(str(wave_tpl))
    if args.force or not readme_path.exists():
        cards, _, _, archived_status = load_directory_ledger(tasks_dir, lang)
        readme_path.write_text(
            render_board(cards, lang, archived_count=len(archived_status)), encoding="utf-8"
        )
        written.append(str(readme_path))

    print(f"Initialized task ledger at {tasks_dir} (lang={lang}); wrote {len(written)} file(s).")
    return 0


def cmd_new(args: argparse.Namespace) -> int:
    tasks_dir = Path(args.tasks_dir)
    card_id = args.card_id.strip()
    if not ID_RE.match(card_id):
        print(f"Error: invalid card ID '{card_id}'. Expected format like CORE-001 or C0-010.", file=sys.stderr)
        return 2
    card_path = tasks_dir / f"{card_id}.md"
    if card_path.exists():
        print(f"Error: card already exists (IDs are never reused): {card_path}", file=sys.stderr)
        return 1
    archived_status = load_archived_registry(tasks_dir)
    if card_id in archived_status:
        print(
            f"Error: card ID '{card_id}' already exists in cold archive ({tasks_dir / 'archive'}, status={archived_status[card_id]}); IDs are never reused.",
            file=sys.stderr,
        )
        return 1

    tasks_dir.mkdir(parents=True, exist_ok=True)
    lang = detect_lang(tasks_dir, [], args.lang)
    card_path.write_text(
        render_task_template(card_id=card_id, title=args.title.strip(), module=args.module.strip(), lang=lang),
        encoding="utf-8",
    )
    print(f"Created task card: {card_path}")
    if args.build:
        cards, findings, detected, archived_status = load_directory_ledger(tasks_dir, lang)
        blocking = [f for f in findings if f.blocking]
        if blocking:
            _print_findings(blocking)
            return 1
        (tasks_dir / "README.md").write_text(
            render_board(cards, detected, archived_count=len(archived_status)), encoding="utf-8"
        )
        print(f"Rebuilt {tasks_dir / 'README.md'} ({len(cards)} card(s)).")
    return 0


def _resolve_card_path(target: str, tasks_dir: Path) -> Path:
    candidate = Path(target)
    if candidate.is_file():
        return candidate
    if not target.endswith(".md"):
        by_id = tasks_dir / f"{target}.md"
        if by_id.is_file():
            return by_id
    return candidate


def cmd_validate(args: argparse.Namespace) -> int:
    tasks_dir = Path(args.tasks_dir)
    card_path = _resolve_card_path(args.target, tasks_dir)
    if not card_path.is_file():
        print(f"Error: task card not found: {card_path}", file=sys.stderr)
        return 2
    if card_path.name in TEMPLATE_SKIP_FILES:
        print(f"Error: {card_path.name} is not a task card.", file=sys.stderr)
        return 2

    text = card_path.read_text(encoding="utf-8", errors="replace")
    card, findings = load_and_validate_card(card_path.stem, text, str(card_path), str(card_path.parent))
    if card is not None:
        archived_status = load_archived_registry(card_path.parent)
        if card.id in archived_status:
            findings.append(
                Finding(
                    check_id="TL001",
                    card_id=card.id,
                    blocking=True,
                    message=f"Card ID '{card.id}' already exists in cold archive with status '{archived_status[card.id]}' (IDs are never reused).",
                    fix=f"Mint a new incremental ID with `task_ledger.py new` instead of reusing '{card.id}'.",
                    verify_cmd=f"python3 scripts/task_ledger.py validate {card_path}",
                )
            )
        for dep in card.depends_on:
            dep_file = card_path.parent / f"{dep}.md"
            dep_arch_status = archived_status.get(dep)
            if not dep_file.is_file() and dep_arch_status is None:
                findings.append(
                    Finding(
                        check_id="TL008",
                        card_id=card.id,
                        blocking=True,
                        message=f"`depends_on` references missing card '{dep}' ({dep_file}).",
                        fix=f"Create {dep_file} or fix the card ID in `depends_on`.",
                        verify_cmd=f"python3 scripts/task_ledger.py validate {card_path}",
                    )
                )
            elif dep_arch_status is not None and not dep_file.is_file():
                if card.status == "done" and dep_arch_status != "done":
                    findings.append(
                        Finding(
                            check_id="TL009",
                            card_id=card.id,
                            blocking=True,
                            message=f"Card is 'done' while archived dependency '{dep}' is '{dep_arch_status}'.",
                            fix=f"Update `depends_on` if '{dep}' was cancelled instead of completed.",
                            verify_cmd=f"python3 scripts/task_ledger.py validate {card_path}",
                        )
                    )
                elif card.status == "in_progress" and not card.blocker and dep_arch_status not in {"in_review", "done"}:
                    findings.append(
                        Finding(
                            check_id="TL009",
                            card_id=card.id,
                            blocking=True,
                            message=f"Unblocked card is 'in_progress' while archived dependency '{dep}' is '{dep_arch_status}'.",
                            fix=f"Record a `blocker` or update `depends_on` for '{dep}'.",
                            verify_cmd=f"python3 scripts/task_ledger.py validate {card_path}",
                        )
                    )

    blocking = [f for f in findings if f.blocking]
    warnings = [f for f in findings if not f.blocking]
    if not findings:
        print(f"[PASS] {card_path.stem}: valid task card ({card.status if card else 'unknown'}).")
        return 0

    _print_findings(findings)
    print(f"Summary ({card_path.stem}): blocking={len(blocking)} warnings={len(warnings)}")
    return 1 if blocking else 0


def cmd_build(args: argparse.Namespace) -> int:
    tasks_dir = Path(args.tasks_dir)
    max_done = getattr(args, "max_done", MAX_HOT_TERMINAL_CARDS)
    cards, findings, lang, archived_status = load_directory_ledger(
        tasks_dir, args.lang, max_done=max_done
    )
    blocking = [f for f in findings if f.blocking]
    warnings = [f for f in findings if not f.blocking]

    if blocking and not args.allow_warnings:
        print(f"Cannot build {tasks_dir / 'README.md'}: {len(blocking)} blocking error(s):")
        _print_findings(findings)
        return 1

    board = render_board(cards, lang, archived_count=len(archived_status))
    readme_path = tasks_dir / "README.md"
    readme_path.write_text(board, encoding="utf-8")
    if warnings:
        _print_findings(warnings)
    print(f"Built {readme_path} ({len(cards)} card(s), warnings={len(warnings)}).")
    return 0


def _append_board_sync_finding(
    findings: list[Finding],
    cards: list[TaskCard],
    lang: str,
    readme_text: str | None,
    tasks_dir_str: str,
    archived_count: int = 0,
) -> None:
    expected = render_board(cards, lang, archived_count=archived_count)
    if readme_text is None:
        findings.append(
            Finding(
                check_id="TL011",
                card_id="_board",
                blocking=True,
                message=f"Generated task board missing: {tasks_dir_str}/README.md.",
                fix=f"Run `task_ledger.py build --tasks-dir {tasks_dir_str}` as coordinator.",
                verify_cmd=f"python3 scripts/task_ledger.py check --tasks-dir {tasks_dir_str}",
            )
        )
    elif readme_text != expected:
        findings.append(
            Finding(
                check_id="TL011",
                card_id="_board",
                blocking=True,
                message=f"Generated task board {tasks_dir_str}/README.md is out of date.",
                fix=f"Run `task_ledger.py build --tasks-dir {tasks_dir_str}` as coordinator (never hand-edit README.md).",
                verify_cmd=f"python3 scripts/task_ledger.py check --tasks-dir {tasks_dir_str}",
            )
        )


def cmd_check(args: argparse.Namespace) -> int:
    tasks_dir = Path(args.tasks_dir)
    cards, findings, lang, archived_status = load_directory_ledger(
        tasks_dir, args.lang, max_done=args.max_done
    )

    if not args.ignore_board and tasks_dir.is_dir():
        readme_path = tasks_dir / "README.md"
        readme_text = readme_path.read_text(encoding="utf-8", errors="replace") if readme_path.is_file() else None
        _append_board_sync_finding(
            findings,
            cards,
            lang,
            readme_text,
            str(tasks_dir),
            archived_count=len(archived_status),
        )

    if args.ratchet_from:
        git_top = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            cwd=tasks_dir.parent if tasks_dir.exists() else Path.cwd(),
            capture_output=True,
            text=True,
        )
        if git_top.returncode != 0:
            print(f"Error: --ratchet-from requires a Git repository: {git_top.stderr.strip()}", file=sys.stderr)
            return 2
        repo_root = Path(git_top.stdout.strip()).resolve()
        try:
            rel_tasks_dir = str(tasks_dir.resolve().relative_to(repo_root))
        except ValueError:
            print(f"Error: {tasks_dir} is outside git repository {repo_root}.", file=sys.stderr)
            return 2

        try:
            base_cards, base_findings, base_lang, base_readme, base_archived = load_git_ledger(
                repo_root, rel_tasks_dir, args.ratchet_from, args.lang, max_done=args.max_done
            )
        except RuntimeError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 2

        if not args.ignore_board and (base_cards or base_archived or base_readme is not None):
            _append_board_sync_finding(
                base_findings,
                base_cards,
                base_lang,
                base_readme,
                rel_tasks_dir,
                archived_count=len(base_archived),
            )

        base_counts = Counter((f.check_id, f.card_id) for f in base_findings if f.blocking)
        seen_debt: Counter[tuple[str, str]] = Counter()
        ratcheted: list[Finding] = []
        for f in findings:
            if not f.blocking:
                ratcheted.append(f)
                continue
            key = (f.check_id, f.card_id)
            if seen_debt[key] < base_counts[key]:
                seen_debt[key] += 1
                ratcheted.append(
                    Finding(
                        check_id=f.check_id,
                        card_id=f.card_id,
                        blocking=False,
                        message=f.message,
                        fix=f.fix,
                        verify_cmd=f.verify_cmd,
                        ratchet_state="existing_debt",
                    )
                )
            else:
                ratcheted.append(
                    Finding(
                        check_id=f.check_id,
                        card_id=f.card_id,
                        blocking=True,
                        message=f.message,
                        fix=f.fix,
                        verify_cmd=f.verify_cmd,
                        ratchet_state="introduced",
                    )
                )
        findings = ratcheted

    blocking = [f for f in findings if f.blocking]
    warnings = [f for f in findings if not f.blocking]

    if args.json:
        print(
            json.dumps(
                {
                    "tasks_dir": str(tasks_dir),
                    "card_count": len(cards),
                    "blocking_count": len(blocking),
                    "warning_count": len(warnings),
                    "findings": [asdict(f) for f in findings],
                },
                indent=2,
                ensure_ascii=False,
            )
        )
        return 1 if blocking else 0

    if not findings:
        print(f"[PASS] Task ledger OK ({len(cards)} card(s), 0 issues).")
        return 0

    print(f"Task ledger check ({tasks_dir}, {len(cards)} card(s)):")
    _print_findings(findings)
    print(f"Summary: blocking={len(blocking)} warnings={len(warnings)}")
    return 1 if blocking else 0


def _with_archived_banner(card_text: str, milestone: str) -> str:
    if ARCHIVED_BANNER_HEADING in card_text:
        return card_text
    banner = (
        f"{ARCHIVED_BANNER_HEADING}\n"
        f"> Compacted in milestone [{milestone}](../../{milestone}.md). "
        "Consult canonical design docs and code for current system truth.\n"
    )
    lines = card_text.splitlines()
    if lines and lines[0].strip() == "---":
        for idx in range(1, len(lines)):
            if lines[idx].strip() == "---":
                merged = lines[: idx + 1] + ["", banner.rstrip()] + lines[idx + 1 :]
                return "\n".join(merged) + ("\n" if card_text.endswith("\n") else "")
    return banner + "\n" + card_text


def _format_archived_row(card: TaskCard, milestone: str, keep_files: bool) -> str:
    id_cell = f"[{card.id}](cards/{milestone}/{card.id}.md)" if keep_files else f"`{card.id}`"
    return (
        f"| {id_cell} | `{card.status}` | {_cell(card.module)} | "
        f"{_cell(card.owner)} | {_cell(card.summary or card.title)} | {_cell(card.design_ref)} |"
    )


def _render_milestone_archive(
    archive_file: Path, milestone: str, new_rows: dict[str, str], lang: str
) -> tuple[str, int]:
    rows_by_id: dict[str, str] = {}
    if archive_file.is_file():
        for line in archive_file.read_text(encoding="utf-8", errors="replace").splitlines():
            m = ARCHIVED_ROW_RE.match(line.strip())
            if m:
                cid = m.group(1) or m.group(2)
                if cid:
                    rows_by_id[cid] = line.strip()
    rows_by_id.update(new_rows)
    total = len(rows_by_id)
    if lang == "zh":
        lines = [
            f"# 归档里程碑：{milestone}",
            "",
            "> **[HISTORICAL ARCHIVE — NOT CURRENT IMPLEMENTATION TRUTH]** 本页索引已完成里程碑的冷存任务卡，仅保留 ID、状态与摘要。请以项目主设计文档与源码为准。",
            "",
            f"共归档 {total} 张历史任务卡。",
            "",
            "| 编号 | 状态 | 模块 | 负责人 | 结果摘要 | 设计基线 |",
            "| --- | --- | --- | --- | --- | --- |",
        ]
    else:
        lines = [
            f"# Milestone Archive: {milestone}",
            "",
            "> **[HISTORICAL ARCHIVE — NOT CURRENT IMPLEMENTATION TRUTH]** This page indexes compacted task cards from finished milestones. Consult canonical design docs and code for current truth.",
            "",
            f"Compacted {total} historical task card(s).",
            "",
            "| ID | Status | Module | Owner | Summary | Design Ref |",
            "| --- | --- | --- | --- | --- | --- |",
        ]
    for cid in sorted(rows_by_id):
        lines.append(rows_by_id[cid])
    lines.append("")
    return "\n".join(lines), total


def _render_archive_index(archive_dir: Path, lang: str) -> str:
    milestone_files = sorted(
        p for p in archive_dir.glob("*.md") if p.is_file() and p.name != "README.md"
    )
    total_all = 0
    rows: list[str] = []
    for path in milestone_files:
        reg = parse_archived_registry_text(path.read_text(encoding="utf-8", errors="replace"))
        done_n = sum(1 for st in reg.values() if st == "done")
        cancelled_n = sum(1 for st in reg.values() if st == "cancelled")
        total = len(reg)
        total_all += total
        rows.append(f"| [{path.stem}]({path.name}) | {total} | {done_n} | {cancelled_n} |")

    if lang == "zh":
        lines = [
            "# 任务卡冷存归档索引",
            "",
            "> **[HISTORICAL ARCHIVE — NOT CURRENT IMPLEMENTATION TRUTH]** 历史任务卡已从此目录退出活跃检索区；新卡片仍禁止复用下列历史编号。",
            "",
            f"共收录 {len(milestone_files)} 个里程碑，累计 {total_all} 张历史任务卡。",
            "",
            "| 里程碑 | 卡片数 | 已完成 | 已取消 |",
            "| --- | --- | --- | --- |",
        ]
    else:
        lines = [
            "# Cold Task Archive Index",
            "",
            "> **[HISTORICAL ARCHIVE — NOT CURRENT IMPLEMENTATION TRUTH]** Compacted milestones live here outside the active hot ledger; archived card IDs remain permanently retired.",
            "",
            f"Indexed {len(milestone_files)} milestone(s), {total_all} retired card(s) total.",
            "",
            "| Milestone | Cards | Done | Cancelled |",
            "| --- | --- | --- | --- |",
        ]
    lines.extend(rows)
    lines.append("")
    return "\n".join(lines)


def cmd_archive(args: argparse.Namespace) -> int:
    milestone = args.milestone.strip()
    if not MILESTONE_RE.match(milestone) or ".." in milestone or milestone.lower() == "readme":
        print(
            f"Error: invalid milestone slug '{milestone}'. Use e.g. 2026-11-m1 (letters/digits/._-, not README).",
            file=sys.stderr,
        )
        return 2

    tasks_dir = Path(args.tasks_dir)
    if not tasks_dir.is_dir():
        print(f"Error: tasks directory does not exist: {tasks_dir}", file=sys.stderr)
        return 2

    cards, findings, lang, _ = load_directory_ledger(tasks_dir, args.lang, max_done=-1)
    blocking = [f for f in findings if f.blocking]
    if blocking:
        print(f"Cannot archive {tasks_dir}: {len(blocking)} blocking error(s) in current ledger:")
        _print_findings(blocking)
        return 1

    active_cards = [c for c in cards if c.status not in {"done", "cancelled"}]
    active_deps = {dep for c in active_cards for dep in c.depends_on}

    eligible: list[TaskCard] = []
    skipped_cancelled: list[TaskCard] = []
    for card in sorted(cards, key=lambda c: c.id):
        if card.status == "done":
            eligible.append(card)
        elif card.status == "cancelled":
            if card.id in active_deps:
                skipped_cancelled.append(card)
            else:
                eligible.append(card)

    if not eligible:
        note = (
            f" (skipped {len(skipped_cancelled)} cancelled card(s) still referenced by active dependencies)"
            if skipped_cancelled
            else ""
        )
        print(f"No eligible done/cancelled cards to archive in {tasks_dir}{note}.")
        return 0

    eligible_ids = {c.id for c in eligible}
    remaining = [c for c in cards if c.id not in eligible_ids]

    notes_dir = tasks_dir / "notes"
    matched_notes: dict[str, list[Path]] = {}
    if notes_dir.is_dir():
        note_candidates = sorted(p for p in notes_dir.glob("*.md") if p.is_file())
        for card in eligible:
            hits = [
                p
                for p in note_candidates
                if p.stem == card.id or p.name.startswith(f"{card.id}-")
            ]
            if hits:
                matched_notes[card.id] = hits

    archive_dir = tasks_dir / "archive"
    archive_file = archive_dir / f"{milestone}.md"

    if args.dry_run:
        action = "move (with ARCHIVED banner)" if args.keep_files else "delete"
        print(
            f"[DRY RUN] Would compact {len(eligible)} card(s) into {archive_file} "
            f"and {action} source card/note file(s):"
        )
        for card in eligible:
            note_info = f" (+ {len(matched_notes[card.id])} note(s))" if card.id in matched_notes else ""
            print(f"  - {card.id} ({card.status}){note_info}")
        if skipped_cancelled:
            print(
                "Skipped cancelled card(s) still referenced by active cards: "
                + ", ".join(c.id for c in skipped_cancelled)
            )
        return 0

    archive_dir.mkdir(parents=True, exist_ok=True)
    new_rows = {
        c.id: _format_archived_row(c, milestone, args.keep_files) for c in eligible
    }
    milestone_text, milestone_total = _render_milestone_archive(
        archive_file, milestone, new_rows, lang
    )
    archive_file.write_text(milestone_text, encoding="utf-8")

    moved_or_deleted_notes = 0
    for card in eligible:
        src_card = Path(card.raw_path)
        if args.keep_files:
            dst_card = archive_dir / "cards" / milestone / src_card.name
            dst_card.parent.mkdir(parents=True, exist_ok=True)
            card_text = src_card.read_text(encoding="utf-8", errors="replace")
            dst_card.write_text(_with_archived_banner(card_text, milestone), encoding="utf-8")
        src_card.unlink()

        for note_src in matched_notes.get(card.id, []):
            if args.keep_files:
                note_dst = archive_dir / "cards" / milestone / "notes" / note_src.name
                note_dst.parent.mkdir(parents=True, exist_ok=True)
                note_dst.write_bytes(note_src.read_bytes())
            note_src.unlink()
            moved_or_deleted_notes += 1

    archive_index = archive_dir / "README.md"
    archive_index.write_text(_render_archive_index(archive_dir, lang), encoding="utf-8")

    updated_archived = load_archived_registry(tasks_dir)
    board_path = tasks_dir / "README.md"
    board_path.write_text(
        render_board(remaining, lang, archived_count=len(updated_archived)),
        encoding="utf-8",
    )

    action_word = "moved" if args.keep_files else "deleted"
    print(
        f"Archived {len(eligible)} card(s) and {moved_or_deleted_notes} note(s) ({action_word}) "
        f"into {archive_file} (milestone total={milestone_total}; hot remaining={len(remaining)}; "
        f"total retired={len(updated_archived)})."
    )
    if skipped_cancelled:
        print(
            "Kept in hot ledger (cancelled but referenced by active depends_on): "
            + ", ".join(c.id for c in skipped_cancelled)
        )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Manage and validate an agent-friendly task ledger.")
    sub = parser.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init", help="Initialize task ledger templates and board")
    p_init.add_argument("--tasks-dir", default="docs/tasks", help="Path to tasks directory (default: docs/tasks)")
    p_init.add_argument("--lang", choices=("auto", "en", "zh"), default="en", help="Template and board language")
    p_init.add_argument("--force", action="store_true", help="Overwrite existing templates and README.md")
    p_init.set_defaults(func=cmd_init)

    p_new = sub.add_parser("new", help="Create a new atomic task card")
    p_new.add_argument("card_id", help="Unique hyphenated ID (e.g. CORE-001)")
    p_new.add_argument("--title", required=True, help="One-line task goal")
    p_new.add_argument("--module", required=True, help="Module or work-package owner")
    p_new.add_argument("--tasks-dir", default="docs/tasks", help="Path to tasks directory")
    p_new.add_argument("--lang", choices=("auto", "en", "zh"), default="auto", help="Card template language")
    p_new.add_argument("--build", action="store_true", help="Also rebuild README.md (coordinator only)")
    p_new.set_defaults(func=cmd_new)

    p_val = sub.add_parser("validate", help="Worker-safe single-card check (ignores README.md)")
    p_val.add_argument("target", help="Card path or card ID")
    p_val.add_argument("--tasks-dir", default="docs/tasks", help="Path to tasks directory when target is an ID")
    p_val.set_defaults(func=cmd_validate)

    p_bld = sub.add_parser("build", help="Validate ledger and regenerate README.md (coordinator only)")
    p_bld.add_argument("--tasks-dir", default="docs/tasks", help="Path to tasks directory")
    p_bld.add_argument("--lang", choices=("auto", "en", "zh"), default="auto", help="Board heading language")
    p_bld.add_argument("--max-done", type=int, default=MAX_HOT_TERMINAL_CARDS, help="Hot done/cancelled budget for TL012 warning")
    p_bld.add_argument("--allow-warnings", action="store_true", help="Write README.md even if blocking card errors exist")
    p_bld.set_defaults(func=cmd_build)

    p_chk = sub.add_parser("check", help="Check all cards, DAG, concurrent write scope, and board sync")
    p_chk.add_argument("--tasks-dir", default="docs/tasks", help="Path to tasks directory")
    p_chk.add_argument("--lang", choices=("auto", "en", "zh"), default="auto", help="Board language expectation")
    p_chk.add_argument("--ratchet-from", default="", help="Git ref baseline; existing debt warns, new issues fail")
    p_chk.add_argument("--max-done", type=int, default=MAX_HOT_TERMINAL_CARDS, help="Hot done/cancelled budget before TL012 warning")
    p_chk.add_argument("--ignore-board", action="store_true", help="Skip README.md freshness check")
    p_chk.add_argument("--json", action="store_true", help="Output structured JSON report")
    p_chk.set_defaults(func=cmd_check)

    p_arc = sub.add_parser("archive", help="Compact eligible done/cancelled cards into archive/<milestone>.md")
    p_arc.add_argument("--milestone", required=True, help="Archive milestone slug (e.g. 2026-11-m1)")
    p_arc.add_argument("--tasks-dir", default="docs/tasks", help="Path to tasks directory")
    p_arc.add_argument("--lang", choices=("auto", "en", "zh"), default="auto", help="Archive summary language")
    p_arc.add_argument("--keep-files", action="store_true", help="Move raw cards/notes into archive/cards/<milestone>/ with ARCHIVED banner instead of deleting")
    p_arc.add_argument("--dry-run", action="store_true", help="Preview compaction without modifying files")
    p_arc.set_defaults(func=cmd_archive)

    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
