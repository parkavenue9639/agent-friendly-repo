#!/usr/bin/env python3
"""Generate docs/images/demo.svg: an animated terminal replaying real output from the smoke test.

Three scenes (audit, plan, run summary) with typed commands, looping. Output lines are condensed from real runs;
paths are shortened. Pure SVG + CSS animations, so GitHub renders it in an <img>. Run: python3 make_demo_svg.py
"""

from __future__ import annotations

from pathlib import Path
from xml.sax.saxutils import escape

HERE = Path(__file__).resolve().parent
W, LINE, TOP, LEFT = 900, 21, 62, 24
TYPE_S, LINE_S, HOLD_S = 0.035, 0.16, 3.2  # seconds per typed character, per output line, and held at scene end

# Each scene is a list of (kind, text, css class); kind "cmd" is typed, "out" appears, "gap" leaves a blank row.
# Every line is real output from the smoke test; only long absolute paths are shortened and some rows omitted ("...").
SCENES = [
    [
        ("cmd", "python3 scripts/audit_repo_harness.py --mode solo .", ""),
        ("out", "Kernel readiness (I-items as in SKILL.md):", "dim"),
        ("out", "  I1   Agent context                      thin", "warn"),
        ("out", "  I2   Task ledger and contracts          thin", "warn"),
        ("out", "  I3   Charter and autonomy tiers         thin", "warn"),
        ("out", "  I5   Workspace isolation                ok", "ok"),
        ("out", "  I6   Verification entry and self-test   missing", "bad"),
        ("out", "  I7   Delivery evidence                  by hand", "dim"),
        ("out", "  I8   Independent verifier               thin", "warn"),
        ("out", "  ...", "dim"),
        ("out", "Next to build: I1 Agent context (DOC001)", "accent"),
        ("out", "Unattended-run preconditions: 0/9 met", "bad"),
    ],
    [
        ("cmd", "python3 scripts/dispatch.py --charter charter-A.json plan", ""),
        ("out", "Base: main (merge_mode local); workspaces under .../smoke/ws", "dim"),
        ("out", "  START APP-1  Greeting function  [tier=self-merge]", "ok"),
        ("out", "  skip  APP-2  waiting for a free slot", "dim"),
        ("out", "  skip  APP-3  waiting on APP-1", "dim"),
        ("gap", "", ""),
        ("cmd", "python3 scripts/dispatch.py --charter charter-B.json run", ""),
        ("out", "Run summary: .git/agent-dispatch/runs/20261130T164946-86454.md", "accent"),
    ],
    [
        ("cmd", "cat .git/agent-dispatch/runs/20261130T164946-86454.md", ""),
        ("out", "# Run 20261130T164946-86454", "head"),
        ("out", "- Started 2026-11-30T16:49:46+08:00, ended 2026-11-30T16:52:33+08:00; stop reason: task limit reached", "dim"),
        ("out", "- Time used: 2.8 of 30 minutes", "dim"),
        ("out", "- Merged 1, awaiting a decision-maker 0, parked 0, failed 0", ""),
        ("gap", "", ""),
        ("out", "## Merged", "head"),
        ("out", "- **APP-2** Farewell function: merged (verifier-merge, decided by verifier)", "ok"),
        ("gap", "", ""),
        ("out", "## Not started", "head"),
        ("out", "- APP-3: ready but not started: task limit reached", "dim"),
    ],
]


def timeline() -> tuple[list, float]:
    """Assign each line an appear time and each scene its end, so nothing can outlive its scene."""
    plan, clock = [], 0.0
    for lines in SCENES:
        start, t, rows = clock, clock + 0.4, []
        for kind, text, cls in lines:
            rows.append((kind, text, cls, t))
            t += 0.5 if kind == "gap" else (TYPE_S * len(text) + 0.5 if kind == "cmd" else LINE_S)
        end = t + HOLD_S
        plan.append((start, end, rows, t))
        clock = end
    return plan, clock


STYLE = """
.win{fill:#0F1714}.bar{fill:#1A2622}.ttl{font:500 13px -apple-system,'Segoe UI',sans-serif;fill:#8FA39B}
text.l{font:13.5px ui-monospace,'SF Mono',Menlo,Consolas,'DejaVu Sans Mono',monospace;fill:#DCE6E2;white-space:pre}
text.l.p{fill:#E0894A}text.l.dim{fill:#7F938B}text.l.ok{fill:#6FD39A}text.l.warn{fill:#E2B653}
text.l.bad{fill:#F08A7E}text.l.accent{fill:#7FCDBF}text.l.head{fill:#F2F6F4;font-weight:700}
.cur{fill:#7FCDBF;animation:blink 1s steps(1) infinite}
@keyframes blink{50%{opacity:0}}
"""


def pct(t: float, total: float) -> str:
    return f"{max(0.0, min(100.0, t / total * 100)):.3f}%"


def main() -> None:
    plan, total = timeline()
    rules, body, n = [], [], 0

    def keyframes(name: str, appear: float, end: float, typed: float = 0.0) -> None:
        assert appear + typed < end - 0.3, f"{name} would outlive its scene"
        if typed:
            frames = (f"0%,{pct(appear, total)}{{opacity:0;clip-path:inset(0 100% 0 0)}}"
                      f"{pct(appear + 0.01, total)}{{opacity:1;clip-path:inset(0 100% 0 0)}}"
                      f"{pct(appear + typed, total)},{pct(end - 0.25, total)}{{opacity:1;clip-path:inset(0 0 0 0)}}")
        else:
            frames = (f"0%,{pct(appear, total)}{{opacity:0}}"
                      f"{pct(appear + 0.05, total)},{pct(end - 0.25, total)}{{opacity:1}}")
        rules.append(f"@keyframes {name}{{{frames}{pct(end, total)},100%{{opacity:0}}}}"
                     f".{name}{{opacity:0;animation:{name} {total:.2f}s linear infinite}}")

    max_rows = max(len(rows) for _, _, rows, _ in plan) + 1
    for start, end, rows, idle in plan:
        for row, (kind, text, cls, appear) in enumerate(rows):
            if kind == "gap":
                continue
            n += 1
            name, y = f"a{n}", TOP + row * LINE
            if kind == "cmd":
                keyframes(name, appear, end, TYPE_S * len(text))
                body.append(f'<g class="{name}"><text class="l p" x="{LEFT}" y="{y}">$</text>'
                            f'<text class="l" x="{LEFT + 18}" y="{y}">{escape(text)}</text></g>')
            else:
                keyframes(name, appear, end)
                body.append(f'<text class="l {cls} {name}" x="{LEFT}" y="{y}">{escape(text)}</text>')
        n += 1
        name, y = f"a{n}", TOP + len(rows) * LINE
        keyframes(name, idle, end)
        body.append(f'<g class="{name}"><text class="l p" x="{LEFT}" y="{y}">$</text>'
                    f'<rect class="cur" x="{LEFT + 18}" y="{y - 13}" width="8" height="16"/></g>')
    height = TOP + max_rows * LINE
    svg = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {height}" role="img" '
        'aria-label="Terminal replay of a smoke test: the audit lists missing pieces, the dispatcher plans which '
        'tasks start, and the run summary shows a yellow-tier task merged on the independent verifier\'s verdict.">',
        f"<style>{STYLE}{''.join(rules)}"
        "@media (prefers-reduced-motion: reduce){*{animation-duration:0s!important;animation-delay:0s!important}}</style>",
        f'<rect class="win" width="{W}" height="{height}" rx="12"/>',
        f'<path class="bar" d="M0,12 a12,12 0 0 1 12,-12 h{W - 24} a12,12 0 0 1 12,12 v22 h-{W} z"/>',
        '<circle cx="22" cy="17" r="6" fill="#FF5F57"/><circle cx="42" cy="17" r="6" fill="#FEBC2E"/>'
        '<circle cx="62" cy="17" r="6" fill="#28C840"/>',
        f'<text class="ttl" x="{W / 2}" y="22" text-anchor="middle">agent-friendly-repo · smoke test replay</text>',
        *body,
        "</svg>",
    ]
    (HERE / "demo.svg").write_text("\n".join(svg) + "\n", encoding="utf-8")
    print(f"wrote demo.svg ({n} animated elements, {total:.1f}s loop, {height}px tall)")


if __name__ == "__main__":
    main()
