#!/usr/bin/env python3
"""Generate the README hero diagram (the align / run / decide loop) in each README language.

Run from anywhere: python3 docs/images/make_loop_svg.py  -> writes loop.<lang>.svg next to this file.
The SVGs carry their own light and dark palettes (prefers-color-scheme), so they read on both GitHub themes.
"""

from __future__ import annotations

from pathlib import Path
from xml.sax.saxutils import escape

HERE = Path(__file__).resolve().parent

LABELS = {
    "en": {
        "align": "Align", "align1": "humans + planner", "align2": "design · scope · tiers",
        "run": "Run", "run_sub": "unattended, any time",
        "chips": ["dispatch", "worker", "checks", "verifier", "merge"],
        "tiers_t": "who decides the merge", "tiers": ["green: checks", "yellow: verifier", "red: human"],
        "decide": "Decide", "decide1": "humans, whenever", "decide2": "summary · questions",
        "loop": "answers and lessons feed the next batch",
        "aria": "The loop: humans align design and scope; workers and an independent verifier run the tasks unattended; humans decide on a summary and parked questions; answers and lessons feed the next batch.",
    },
    "zh-CN": {
        "align": "对齐", "align1": "人 + planner", "align2": "方案 · 范围 · 级别",
        "run": "推进", "run_sub": "无人值守，随时开跑",
        "chips": ["调度", "worker", "门禁", "verifier", "合入"],
        "tiers_t": "谁决定合入", "tiers": ["绿：门禁", "黄：verifier", "红：人"],
        "decide": "拍板", "decide1": "人，随时回来", "decide2": "运行汇总 · 待决问题",
        "loop": "答复与教训进入下一批",
        "aria": "核心循环：人对齐方案与范围；worker 和独立 verifier 无人值守地推进任务；人看运行汇总和待决问题拍板；答复与教训进入下一批。",
    },
    "ja": {
        "align": "合意", "align1": "人 + planner", "align2": "設計 · 範囲 · ティア",
        "run": "実行", "run_sub": "無人、いつでも",
        "chips": ["割り当て", "worker", "検査", "verifier", "マージ"],
        "tiers_t": "マージを決めるのは", "tiers": ["緑：検査", "黄：verifier", "赤：人"],
        "decide": "決定", "decide1": "人、好きなときに", "decide2": "サマリー · 質問",
        "loop": "回答と教訓が次のバッチへ",
        "aria": "ループ：人が設計と範囲を合意し、worker と独立した verifier が無人でタスクを進め、人はサマリーと保留中の質問を見て決定する。回答と教訓は次のバッチに反映される。",
    },
}

STYLE = """
.bg{fill:none}
.card{fill:#FBFCFA;stroke:#D3DBD6;stroke-width:1.5}
.card-run{fill:#DCE9E5;stroke:#1D5C54;stroke-width:1.5}
.human{fill:#F4E3D6;stroke:#C26A2E;stroke-width:1.5}
.t{font:700 26px -apple-system,'Segoe UI','PingFang SC','Hiragino Sans','Noto Sans CJK SC',sans-serif;fill:#14201E}
.s{font:400 14px -apple-system,'Segoe UI','PingFang SC','Hiragino Sans','Noto Sans CJK SC',sans-serif;fill:#56655F}
.chip{fill:#FBFCFA;stroke:#1D5C54;stroke-width:1.2}
.chip-t{font:600 11.5px ui-monospace,'SF Mono',Menlo,Consolas,monospace;fill:#1D5C54}
.g{fill:#E1EFE6;stroke:#2F7A4F}.y{fill:#F7EDD2;stroke:#8A6100}.r{fill:#F6E0DC;stroke:#A9362A}
.pill-t{font:600 12px -apple-system,'Segoe UI','PingFang SC','Hiragino Sans','Noto Sans CJK SC',sans-serif;fill:#14201E}
.arrow{stroke:#1D5C54;stroke-width:2;fill:none}
.ret{stroke:#C26A2E;stroke-width:2;fill:none;stroke-dasharray:6 5}
.ret-t{font:500 13px -apple-system,'Segoe UI','PingFang SC','Hiragino Sans','Noto Sans CJK SC',sans-serif;fill:#A2521F}
.dot{fill:#C26A2E}
.tokc{fill:#C26A2E}.glow{fill:#1D5C54}.glow-t{fill:#FBFCFA}
.head{fill:#1D5C54}.head-c{fill:#C26A2E}
@media (prefers-color-scheme: dark){
.card{fill:#18221F;stroke:#33413C}
.card-run{fill:#14302B;stroke:#5FB3A5}
.human{fill:#3A2618;stroke:#E0894A}
.t{fill:#E8EEEB}.s{fill:#9FB0A9}
.chip{fill:#0F1A17;stroke:#5FB3A5}.chip-t{fill:#7FCDBF}
.g{fill:#183326;stroke:#5DBB86}.y{fill:#3A2F10;stroke:#D7A93B}.r{fill:#3D1F1B;stroke:#E07A6C}
.pill-t{fill:#E8EEEB}
.arrow{stroke:#5FB3A5}.head{fill:#5FB3A5}
.ret{stroke:#E0894A}.ret-t{fill:#E0894A}.head-c{fill:#E0894A}.dot{fill:#E0894A}
.tokc{fill:#F0A060}.glow{fill:#5FB3A5}.glow-t{fill:#0F1A17}
}
"""


LOOP_S = 9.0  # seconds per animation loop


def bezier(p0, p1, p2, p3, n: int) -> list[tuple[float, float]]:
    pts = []
    for i in range(n + 1):
        u = i / n
        a, b, c, d = (1 - u) ** 3, 3 * (1 - u) ** 2 * u, 3 * (1 - u) * u ** 2, u ** 3
        pts.append((a * p0[0] + b * p1[0] + c * p2[0] + d * p3[0], a * p0[1] + b * p1[1] + c * p2[1] + d * p3[1]))
    return pts


def motion_css() -> str:
    """One task token: into Run, through the chips (which light up in turn), out to Decide, back along the loop."""
    frames = ["0%{transform:translate(206px,136px);opacity:0}", "1%{transform:translate(206px,136px);opacity:1}",
              "8%{transform:translate(258px,136px);opacity:1}", "9%,56%{transform:translate(258px,136px);opacity:0}",
              "57%{transform:translate(700px,136px);opacity:1}", "64%{transform:translate(740px,136px);opacity:1}",
              "66%{transform:translate(844px,218px);opacity:1}"]
    arc = bezier((844, 218), (844, 296), (116, 296), (116, 222), 16)
    for i, (x, y) in enumerate(arc[1:], start=1):
        frames.append(f"{66 + i * 30 / 16:.2f}%{{transform:translate({x:.1f}px,{y:.1f}px);opacity:1}}")
    frames.append("97%,100%{transform:translate(116px,222px);opacity:0}")
    css = [f"@keyframes tok{{{''.join(frames)}}}.tok{{animation:tok {LOOP_S}s linear infinite;opacity:0}}"]
    for i in range(5):  # chips light up one after another while the token is inside Run
        a, b = 10 + i * 9, 19 + i * 9
        css.append(f"@keyframes c{i}{{0%,{a}%,{b}%,100%{{fill-opacity:0}}{a + 1}%,{b - 1}%{{fill-opacity:1}}}}"
                   f".glow{i}{{animation:c{i} {LOOP_S}s linear infinite;fill-opacity:0}}")
    css.append("@media (prefers-reduced-motion: reduce){.tok,.glow0,.glow1,.glow2,.glow3,.glow4{animation:none}}")
    return "".join(css)


def text(x: float, y: float, cls: str, s: str, anchor: str = "middle") -> str:
    return f'<text x="{x}" y="{y}" class="{cls}" text-anchor="{anchor}">{escape(s)}</text>'


def build(lab: dict) -> str:
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 960 330" role="img" aria-label="{escape(lab["aria"])}">',
           f"<style>{STYLE}{motion_css()}</style>",
           '<defs><marker id="ah" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto">'
           '<path d="M0,0 L10,5 L0,10 z" class="head"/></marker>'
           '<marker id="ahs" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="4" markerHeight="4" orient="auto">'
           '<path d="M0,0 L10,5 L0,10 z" class="head"/></marker>'
           '<marker id="ahc" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto">'
           '<path d="M0,0 L10,5 L0,10 z" class="head-c"/></marker></defs>']
    # Align (human)
    out += ['<rect x="16" y="56" width="200" height="160" rx="14" class="human"/>',
            '<circle cx="46" cy="86" r="6" class="dot"/>',
            text(116, 128, "t", lab["align"]), text(116, 160, "s", lab["align1"]), text(116, 184, "s", lab["align2"])]
    # Run (agents)
    out += ['<rect x="262" y="30" width="436" height="212" rx="14" class="card-run"/>',
            text(480, 70, "t", lab["run"]), text(480, 94, "s", lab["run_sub"])]
    x = 280
    for i, chip in enumerate(lab["chips"]):
        out.append(f'<rect x="{x}" y="110" width="72" height="32" rx="7" class="chip"/>')
        out.append(text(x + 36, 130, "chip-t", chip))
        out.append(f'<g class="glow{i}"><rect x="{x}" y="110" width="72" height="32" rx="7" class="glow"/>'
                   f'{text(x + 36, 130, "chip-t glow-t", chip)}</g>')
        if i < len(lab["chips"]) - 1:
            out.append(f'<line x1="{x + 73}" y1="126" x2="{x + 83}" y2="126" class="arrow" marker-end="url(#ahs)"/>')
        x += 84
    out.append(text(480, 170, "s", lab["tiers_t"]))
    px, w = 290, 120
    for cls, label in zip(("g", "y", "r"), lab["tiers"]):
        out.append(f'<rect x="{px}" y="182" width="{w}" height="30" rx="15" class="{cls}" stroke-width="1.2"/>')
        out.append(text(px + w / 2, 202, "pill-t", label))
        px += w + 10
    # Decide (human)
    out += ['<rect x="744" y="56" width="200" height="160" rx="14" class="human"/>',
            '<circle cx="774" cy="86" r="6" class="dot"/>',
            text(844, 128, "t", lab["decide"]), text(844, 160, "s", lab["decide1"]), text(844, 184, "s", lab["decide2"])]
    # flow arrows and the return loop
    out += ['<line x1="218" y1="136" x2="258" y2="136" class="arrow" marker-end="url(#ah)"/>',
            '<line x1="700" y1="136" x2="740" y2="136" class="arrow" marker-end="url(#ah)"/>',
            '<path d="M844,218 C844,296 116,296 116,222" class="ret" marker-end="url(#ahc)"/>',
            text(480, 318, "ret-t", lab["loop"]),
            '<circle r="7" class="tokc tok" cx="0" cy="0"/>']
    out.append("</svg>")
    return "\n".join(out) + "\n"


def main() -> None:
    for lang, lab in LABELS.items():
        (HERE / f"loop.{lang}.svg").write_text(build(lab), encoding="utf-8")
        print(f"wrote loop.{lang}.svg")


if __name__ == "__main__":
    main()
