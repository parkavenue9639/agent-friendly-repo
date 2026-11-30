<div align="center">

# agent-friendly-repo

[English](README.md) · **简体中文** · [日本語](README.ja.md)

一个 agent skill：把任何仓库改造成这样的工作方式——**人负责对齐方案和任务范围**，**worker 和独立 verifier
在人授予的权限内自动推进其余工作**。

![License: MIT](https://img.shields.io/badge/license-MIT-1D5C54)
![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-1D5C54)
![Dependencies: none](https://img.shields.io/badge/dependencies-none-1D5C54)
![Agent skill](https://img.shields.io/badge/format-agent%20skill-A2521F)

<img src="docs/images/loop.zh-CN.svg" width="900" alt="核心循环：人对齐方案与范围；worker 和独立 verifier 无人值守地推进任务；人看运行汇总和待决问题拍板；答复与教训进入下一批。">

</div>

## 为什么需要它

编码 agent 越能干，背后的人反而越忙：盯着漫长的会话、一次次点审批、反复回答同样的问题、收拾不该合入的改动。
缺的往往不是模型，而是模型周围的仓库：agent 能改什么、谁来判断活干得够不够好、agent 该停下时问题交给谁、犯过的错
怎样变成规则。

这个 skill 补上的就是这一块。把它交给一个新项目或已有项目，agent 会先读懂仓库现状、找出缺口，然后在**产品代码之外**
补齐基建，直到工作变成这样：人把时间花在方案和范围上；其余的事无人值守地推进；人回来时只需要看一份汇总和几个待决问题。

## 看它跑一遍

<img src="docs/images/demo.svg" width="900" alt="冒烟测试的终端回放：审计列出缺失的部分，调度器给出派活计划，运行汇总显示一个黄区任务由独立 verifier 判定后合入。">

<sub>冒烟测试真实输出的回放（省略了部分行、缩短了长路径）：审计列出还缺什么，调度器给出哪些任务先开始，
运行汇总显示一个黄区任务由独立 verifier 判定后合入。</sub>

## 它怎么运转

### 核心循环：对齐、推进、拍板

```mermaid
flowchart LR
    A["<b>对齐</b><br/>人确定方案、<br/>任务范围和级别"] --> R["<b>推进</b><br/>调度器 · worker ·<br/>门禁 · verifier"]
    R --> D["<b>拍板</b><br/>人看一份运行汇总<br/>和挂起的问题"]
    D -- "答复、教训" --> A
```

运行不绑定时间：一批任务准备好就能开跑，可以和人自己的工作同时进行，也可以常驻持续派发。草稿状态的任务不会被取走，
运行也不会启动与人正在修改的文件有重叠的任务。

### 谁决定合入

安全和吞吐来自同一个做法：凡是不需要权限的地方，把"等人"换成**独立 verifier**；人只留给真正需要权限的决定。

| 级别 | 典型范围 | 由谁决定合入 |
| --- | --- | --- |
| 🟢 **self-merge** | 在本任务自己的范围内；不涉及共享契约语义；不碰护栏文件 | 门禁和交付证据 |
| 🟡 **verifier-merge** | 共享入口和夹具、别人要跟着适配的接口追加，以及目标田主事先书面同意的跨田改动 | 独立 verifier；通知田主事后抽查 |
| 🔴 **human-decision** | 契约语义、方向取舍、放宽检查、花钱或不可逆的操作、反复不收敛、verifier 拿不准 | 人；涉及别人的领域时由那位田主决定 |

```mermaid
flowchart TD
    A["worker 在任务分支上提交"] --> B{"没越界？门禁和<br/>交付证据都通过？"}
    B -- "否" --> F["问题返回 worker<br/>（修复轮次有上限）"]
    F --> A
    B -- "是" --> C["级别 = 对齐时定的下限，<br/>按实际改到的文件上调"]
    C -- "绿" --> G["合入"]
    C -- "黄" --> V{"独立 verifier"}
    V -- "通过" --> Y["合入，通知田主"]
    V -- "有问题" --> F
    V -- "升级" --> H
    C -- "红" --> H["挂起，附上可以直接<br/>拍板的问题交给人"]
```

对齐时定的级别是**下限**：碰了共享入口升为黄区，碰了护栏文件升为红区，任何人（包括 worker 自己）都不能往下调。

### 一次运行的样子

```mermaid
sequenceDiagram
    participant H as 人
    participant D as 调度器
    participant W as Worker
    participant V as Verifier
    participant B as 主干
    H->>D: 可开始的任务和授权范围
    D->>W: 一个任务，独立的分支和工作区
    W->>D: 提交（或挂起一个问题）
    D->>D: 范围检查、运行检查命令
    D->>V: 最终版本及其级别
    V-->>D: 通过、有问题或升级
    D->>B: 变基、复查、逐个合入
    D-->>H: 运行汇总，需要人处理的排最前
```

## 固定的是问题，自由的是答案

这里的每一项基建，都是为了回答一个固定的问题。**怎么回答**由各项目自己定：本仓库里所有的状态名、字段、模板、
提示词和脚本，都是推荐默认，可以改造或替换。已经有自己的 Issue 系统、标签或 agent 循环的项目，保留它们，
把它们对应到这些问题上即可。

一个人指挥多个 agent（**单人**）和多个人协作（**多人**）用的是同一个内核。多人多了一份人与人之间的契约
（负责人归属、改别人领域前先取得同意），每项基建也换成共享的实现。每一项都先做最薄的版本，薄的那层撑不住了再加厚。

## 13 项基建

| # | 基建 | 单人做到 | 多人做到 |
| --- | --- | --- | --- |
| I1 | Agent 上下文 | 简短的 `AGENTS.md`、为反复出现的流程写 skill、文档只写当前设计 | 负责人摘要、分区路由、链接检查 |
| I2 | 任务台账与契约 | 任何能回答台账问题的形式；默认是任务卡加校验脚本 | 团队 Issue 系统：模板、封闭标签、类型化评论 |
| I3 | 授权范围与级别 | `AGENTS.md` 写明级别和禁止的操作；授权范围文件写明预算与升级路径 | 按负责人映射的跨田升级；按领域选择是否放权 |
| I4 | 调度器 | 参考实现 `dispatch.py` 或各工具自带的循环；本地合入或走 PR | 常驻 worker、verifier 角色、零 token 门卫、租约与锁 |
| I5 | 工作区隔离 | 一任务一分支一工作区，放在检出目录之外 | 残留审计，按精确名字清理 |
| I6 | 检查入口 | 一个命令：提交时快检、合入前全量；离线替身 | CI 加保护分支、只测受影响部分、棘轮 |
| I7 | 交付证据 | 声明的验收对得上测试，跳过的检查都列出来 | 只增不减的已测验收记录 |
| I8 | 独立 verifier | 干净上下文复审最终版本，轮次有上限，最好换个模型 | verifier 角色负责合入黄区并处理仲裁 |
| I9 | 门禁自保护 | 护栏文件默认红区，放宽一律由人决定 | 机械识别放宽、不可跳过的核心检查 |
| I10 | 待决队列与汇总 | 挂起时写清问题、选项和建议；每次运行一份汇总 | 标签、实时大盘、每人的待处理队列 |
| I11 | 学习闭环 | 教训按"类型 → 检查 → skill → 教训"代码优先地沉淀 | 信号采集、retro 角色、趋势指标 |
| I12 | 人与人契约 | 只有一个决策者，不需要 | 负责人归属、跨田事先同意、文档受众 |
| I13 | Worker 运行配置 | 无头命令、可审计的审批策略、模型选择 | 每人自调；仓库只留与具体工具无关的说明 |

## 上手

### 1. 安装

克隆到 agent 工具读取 skill 的目录，或者直接放进项目里：

```sh
git clone https://github.com/parkavenue9639/agent-friendly-repo ~/.agents/skills/agent-friendly-repo
ln -s ~/.agents/skills/agent-friendly-repo ~/.claude/skills/agent-friendly-repo   # 读取 ~/.claude/skills 的工具
```

### 2. 读懂仓库现状

让 agent "把这个仓库改造成 agent 友好"，或者自己运行审计脚本。它给每项基建打分、指出下一步该建哪一项，
并说明无人值守运行的前提条件哪些已经满足。下面是一个小项目的真实输出：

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

### 3a. 已有项目：先映射，再补缺

| 常见的现成机制 | 对应 | 沿用，而不是替换 |
| --- | --- | --- |
| 有自己状态和标签的 Issue 系统 | I2、I10 | 用它的标签回答台账问题；文件卡片通过授权范围里的 `ledger` 映射接入 |
| CI 流水线、`make check`、钩子 | I6 | CI 现在跑的命令就是检查入口 |
| `CODEOWNERS`、团队分工 | I3、I12 | 作为负责人映射和跨田升级的依据 |
| PR 评审、保护分支 | I8、I9 | verifier 通过平台合入（`merge_mode: pr`） |
| 已有的 agent 循环或角色 skill | I4、I8 | 对照调度器规格核对后保留 |

### 3b. 新项目：最快跑通第一次无人值守

1. `AGENTS.md` 写清命令、硬性规则、三个级别和禁止的操作。
2. 一个检查命令，接到提交钩子上。
3. `python3 scripts/task_ledger.py init`，再建两三张小的可开始任务卡。
4. 把 `assets/prompts/` 复制到 `.agents/prompts/` 并按项目改写。
5. 写 `.agents/run-charter.json`，填好 worker、检查和 verifier 命令。
6. 先 `python3 scripts/dispatch.py plan`，再用较小的 `max_tasks` 盯着跑一次 `run`。

## 给 agent 留出思考空间的角色提示词

`assets/prompts/` 里有三份与具体工具无关的提示词。每份只写**目标**、运行依赖的**接口约定**、**边界**和
**实战经验**，刻意不写一步步的流程，让 agent 保留自己的判断。

| 提示词 | 角色 | 一句话 |
| --- | --- | --- |
| `planner.md` | 把对齐好的方案拆成可开始的任务 | 把没定的选择都列出来；按写入范围不重叠拆分；由人决定 |
| `worker.md` | 在范围内交付一个任务 | 先读再改；前提不成立就带证据停下；"完成"状态留给合入方 |
| `verifier.md` | 用干净上下文评判最终版本 | 证伪而不是重做；问题要有触发条件和证据；拿不准就升级 |

`scripts/render_prompt.py` 把运行环境填进提示词，`scripts/verdict_exit.py` 把 verifier 最后一行的
`VERDICT:` 换成调度器读取的退出码。

## 实测

在一个小仓库上跑了三轮，每轮一个任务，worker 和 verifier 用不同的工具。三轮都在没有人工输入的情况下合入。

| 轮次 | 任务 | Worker | Verifier | 结果 |
| --- | --- | --- | --- | --- |
| A | 绿区 | Codex CLI | Antigravity | 由门禁决定合入，2.5 分钟 |
| B | 黄区 | Antigravity | 基于 OMP 的定制宿主 | 由 verifier 决定合入，2.8 分钟 |
| C | 绿区，依赖 A | 基于 OMP 的定制宿主 | Codex CLI | 由门禁决定合入，2.6 分钟 |

两个 verifier 主动做了反向验证（把新测试放到旧代码上跑）。这三轮也暴露了三个问题，现已修复：
某个命令行在非交互模式下一直等标准输入；各 agent 命令行总是返回退出码 0；有一个 worker 在验证前就把自己的任务标成了完成。

## 仓库结构

```text
SKILL.md                       skill 本体：循环、级别、13 项基建、如何着手一个仓库
references/                    按需加载：模板、台账与调度器规格、授权分级、隔离、检查、学习闭环
assets/prompts/                planner、worker、verifier 提示词，以及接入各工具的说明
scripts/audit_repo_harness.py  就绪度审计
scripts/task_ledger.py         文件卡片任务台账及其规则
scripts/dispatch.py            参考调度器：工作区、级别、逐个合入、PR 模式
scripts/render_prompt.py       角色提示词渲染
scripts/verdict_exit.py        verifier 判定转退出码
scripts/tests/                 用假 agent 的单元测试和端到端测试
docs/images/                   README 配图及其生成脚本（含动画）
```

脚本只需要 Python 3.9+ 和标准库；调度器支持 macOS 和 Linux。

## 现状

- 测试：`python3 -m unittest discover -s scripts/tests`。
- 还没用真实 agent 跑过的部分：挂起等决定、修复轮次、仲裁、多个真实 worker 并行，以及对接真实托管平台的 PR 模式
  （目前用本地裸仓库模拟远端测试）。
- 各 agent 命令行的参数会随版本和账号变化，请以各工具的官方文档为准。

欢迎提 Issue 和 PR。请保持改动与具体工具无关，并跑一遍测试。

## 许可证

[MIT](LICENSE)
