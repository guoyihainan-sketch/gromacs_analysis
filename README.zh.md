Read this in 中文 / [English](README.md)

# gmx-agent

![由 `gmxa run fel --demo` 在内置演示轨迹上计算得到的自由能景观](docs/images/fel_contour_header.png)

CLI 优先的 GROMACS 分子动力学轨迹分析智能体框架。

`gmx-agent` 把一批标准 MD 分析（RMSD、RMSF、氢键、回转半径、PCA、自由能景观、端到端距离）封装成声明式、自描述的**技能（skill）**，交给一个感知依赖关系的编排器独立运行、串联执行，或由自然语言计划驱动——全程不需要 GROMACS、GPU，也不需要真的跑起一个 LLM。

## 快速开始

这是一个**目标驱动的智能体**，不是「自然语言 → shell」的薄包装：它发现输入、
把目标映射到固定技能目录、校验 schema，再交给确定性编排器执行。

**1. 服务器试用**（数据目录 + GROMACS + Ollama）：

```bash
uv sync
uv run gmxa doctor --data-dir /path/to/md_outputs
uv run gmxa plan "check protein stability and flexible regions" --data-dir /path/to/md_outputs
```

`uv run gmxa doctor`（不带 `--data-dir`）是离线预检。GROMACS 或 Ollama 缺失时可以只警告，
命令仍以 0 退出，除非传入 `--strict`。Ollama 是可选项，绝不会被自动安装
（`bash scripts/setup_ollama.sh`）。OpenAI 兼容接口、`sasa` 技能、以及全部技能的
GROMACS 后端对等实现，不在本交付范围内（下一阶段）。

**2. 离线演示**（不装 GROMACS、不装 LLM、不需要外部数据）：

```bash
uv sync
uv run gmxa run rmsd --demo
```

`--demo` 跑的是 `MDAnalysisTests` 包自带的轨迹（98 帧、3341 个原子），所以任何装好 `uv` 的机器上跑上面这条命令都会产出一个真实、可复现的结果。输出落在一个自包含的
`runs/<timestamp>-<trace_id>/` 目录下（`manifest.json`、`plan.json`、`trace.json`、
`artifacts/`、`report.md`）——每个文件是什么见下方[架构](#架构)一节。

```
rmsd (mdanalysis backend, 0.171s)
  rmsd_mean: 0.437884 nm
  rmsd_max: 0.683341 nm
  rmsd_min: 0.000000 nm
  rmsd_std: 0.203347 nm
  n_frames: 98
  converged: no
run directory: runs/20260903T062435Z-0ebe7e6d
```

机器可读输出，方便脚本消费：

```bash
uv run gmxa run rmsd --demo --output json
uv run gmxa skills list --output json
uv run gmxa skills show rmsd --output json
```

`gmxa run --output json` 打印与 MCP 相同的工具结果信封（`status`、`retriable`、`error_type`、`user_actionable_message`、metrics、产物路径引用、`run_dir` ……）。Rich 进度条和警告走 stderr。完整步骤列表仍在 `run_dir/trace.json`。

`gmxa skills … --output json` 是**工具 schema**：`name`、`description`、来自 `Params.model_json_schema()` 的 `parameters`，以及 `requires`、`produces`、`required_capabilities`、`supports_frame_parallel`、`calls_backend` 和 SKILL.md 的 `validation`。可选 MCP 服务器广告的就是同一份 schema。

同一批技能也是 MCP 工具（`uv sync --extra mcp`，然后 `gmxa-mcp` 或 `python -m gmx_agent.mcp`）。工具调用走 `execute_plan`，返回一份**结果信封**（`status`、`retriable`、`error_type`、`user_actionable_message`、metrics、产物路径引用、`run_dir` ……）。`CallToolResult.is_error` 对除 `ok` 和 `skipped` 以外的状态为真。CLI 与 MCP 共用这份 schema 和信封；`tests/contract/` 通过 `gmxa run --output json` 的 stdout 把二者锁在一起（排除 `trace_id`、时间戳和 duration）。

### 退出码

| 码 | 含义 |
|------|---------|
| `0` | 成功 |
| `1` | `gmxa chat` 在任一回合失败后，即使会话正常结束（`exit` / EOF）也以 1 退出；会话开始时 LLM 服务不可用同样退出 1。 |
| `2` | 用户输入错误（路径/参数错误、缺少上游产物）。 |
| `3` | 后端错误（计算引擎失败；可重试）。 |
| `4` | LLM 错误（可达的推理服务行为异常；可重试）。 |
| `5` | 内部错误（不变量被破坏）。 |
| `130` | 中断（Ctrl-C / SIGINT）。`gmxa run` 与 `gmxa chat` 会持久化中断元数据（保留此前已成功的步骤）并以 130 退出。聊天提示符处的 Ctrl-C 会换一行继续，而不是中止会话。`gmxa plan` / `benchmark` 会把 `typer.Exit` 原样抛出，而不是改写成退出码 1。 |

继续探索：

```bash
uv run gmxa skills list          # 所有已注册技能及其验证状态
uv run gmxa skills show fel      # 单个技能的 SKILL.md 与参数表
uv run gmxa skills show fel --output json  # 单个技能的工具 schema
uv run gmxa run fel --demo       # 自动先跑 pca，再跑 fel（见下方「架构」）
uv run gmxa run rmsd rmsf --demo # 多技能；选项必须属于本次运行中的某个技能
uv run gmxa run rmsd --demo --start 10 --stop 80 --stride 2  # 0-based 帧号，不是 ps
uv run gmxa config show          # 生效配置，及每项值来自哪一层
```

多技能 `gmxa run rmsd rmsf` 会接受已注册技能的选项并集以便 Typer 解析，但只有**本次运行中的技能**（含自动补上的依赖）拥有的选项才会生效。显式传入且不属于其中任何一个的选项——例如 `gmxa run rmsd rmsf --mode termini`（`mode` 属于 `end2end`）——会报用户输入错误，而不是被静默丢弃。

可选的 MCP extra 把同一批技能暴露成工具（上面这些命令不需要它）：

```bash
uv sync --extra mcp
uv run gmxa-mcp                 # 或者：uv run python -m gmx_agent.mcp
```

可选的本地 LLM（Ollama）会解锁 `gmxa chat` 与自然语言形式的
`gmxa plan "<请求>"`。`gmxa chat --resume-session <运行目录或 id>` 会加载已保存的
`session.json`，并在同一运行目录里继续。上面所有命令在没有它时都能正常工作：

```bash
bash scripts/setup_ollama.sh   # 可选，绝不会被自动执行
```

「LLM 是可选项」这条边界的完整说明见 `docs/architecture-principles.md`；面向 agent 的仓库约定见 `AGENTS.md`。

## 文档

| 文档 | 内容 |
|---|---|
| [ARCHITECTURE.md](ARCHITECTURE.md) | 模块职责、技能生命周期、DAG、错误模型、后端抽象（英文） |
| [CONTRIBUTING.md](CONTRIBUTING.md) | 如何新增技能、测试分层、本地 CI 六步 |
| [docs/PRD.md](docs/PRD.md) | 公开版产品需求与决策记录 |

## 架构

```mermaid
graph TD
    CLI["CLI (Typer)<br/>gmxa run / plan / chat / skills / benchmark / config / doctor"]
    MCP["MCP（可选 extra）<br/>gmxa-mcp / python -m gmx_agent.mcp"]
    DAG["DAG 编排<br/>core/dag.py, core/orchestrator.py<br/>拓扑排序 · 依赖自动补全 · 进程池并行"]
    Skill["Skill<br/>skills/{rmsd,rmsf,hbond,gyrate,pca,fel,end2end}/skill.py<br/>声明 requires / produces / Params"]
    Backend["Backend<br/>backends/base.py · mdanalysis_backend.py · gmx_backend.py<br/>PBC 检查 · 单位换算 · 帧级并行"]
    Artifact["Artifact / Report<br/>core/artifact.py, core/run_directory.py<br/>runs/&lt;id&gt;/{manifest,plan,trace}.json + artifacts/&lt;skill&gt;/ + report.md"]
    LLM["llm/（可选）<br/>probe · client · prompting · interpretation"]

    CLI --> DAG
    MCP --> DAG
    DAG --> Skill
    Skill --> Backend
    Skill --> Artifact
    LLM -. 可选：仅用于自然语言规划 .-> CLI
    LLM -. 可选：仅用于报告解读文字 .-> Artifact
```

- **CLI**：解析参数（自动从每个技能的 `Params` 模型映射而来，从不手写重复定义）并派发给编排器。默认完全确定性；LLM 只在 `gmxa chat` 与自然语言 `gmxa plan` 中被咨询，且永远不参与数值本身的计算。`gmxa skills --output json` 与 MCP extra 广告的是同一份工具 schema。
- **MCP**（可选 extra）：每个已注册 Skill 都是一个工具。输入 schema 是 `Params.model_json_schema()`；返回值是结果信封。执行走 `core/run_lifecycle.execute_plan`，不是第四套手写循环。默认 `uv sync`（不带 extras）不会安装 MCP SDK，且仍能跑 `gmxa run rmsd --demo`。
- **DAG 编排**：把请求的技能集合展开成依赖已解析的执行图（`fel` 声明 `requires=("pca",)` 会自动补上一个 `pca` 步骤），把互不依赖的技能分派到进程池并行执行，并在 `--resume` 时跳过指纹未变化的步骤。
- **Skill**：每个分析能力一个目录（`skill.py` + `SKILL.md`）；新增一个技能不需要改动任何既有框架文件。
- **Backend**：技能调用的计算层。仓库里交付了两个后端：`MDAnalysisBackend`（默认，无需外部二进制）和 `GmxBackend`（`--backend gmx`）。PBC 检查、单位换算（Å → nm）、帧级并行（`analysis.run(backend="multiprocessing")`）在 MDAnalysis 路径上。gmx 后端是真实的子进程代码，但**尚未**获得 `verified-against-gmx`。
- **Artifact / Report**：每个技能把数据、图表、元数据写进一个带时间戳的 run 目录；`report.md` 把这些聚合成一页，评审者不用碰 CLI 就能看完。

上面提到的目录名是 `src/gmx_agent/` 下真实存在的名字（`core/`、`cli/`、`backends/`、`skills/`、`llm/`、`mcp/`）——不是早期设计草稿里出现过、但从未真正以那些名字落地的 `orchestration/`/`artifacts/`。

### 执行图预演（`plan --dry-run`）

`gmxa plan --from-file <plan.yaml> --dry-run` 会展开依赖并打印出结果图——树形与 Mermaid 两种形式，都是纯文本，在 git 里能干净地 diff，在 GitHub 上直接渲染，不需要截图。下面这次运行只要求 `fel`；图中可见 `pca` 被自动补上，作为它的上游依赖：

```
Execution plan — Check trajectory stability and look for free-energy basins.
├── Layer 0
│   └── pca (auto) — backend=mdanalysis, fingerprint=83d7fe1ec8e6d343...
└── Layer 1
    └── fel — backend=mdanalysis, fingerprint=28260c0f0567a7a0...
            rationale: Free-energy landscape from the first two PCA modes.
```

```mermaid
graph TD
    n0["pca (auto)<br/>mdanalysis<br/>fp:83d7fe1ec8e6..."]
    n1["fel<br/>mdanalysis<br/>fp:28260c0f0567..."]
    n0 --> n1
```

产出这个结果不需要任何轨迹数据或 MD 工具——它就是 `uv run gmxa plan --from-file <path> --dry-run` 的原样输出。

`--backend mdanalysis|gmx|auto` 在 `gmxa run`、`gmxa plan`（含 `--from-file`、`--dry-run`、`--react`）和 `gmxa chat` 上选择计算后端。若请求的后端不可用，运行会回退，并把警告记在技能结果（以及 `trace.json`）里，而不是单独打印一行 `WARNING:`。

`gmxa run`、`gmxa plan` 与 `gmxa chat` 共用同一组执行选项：`--workers`、`--step-timeout`、`--frame-parallel`、`--backend`、`--output`、`--strict-hash`、`--resume`。`gmxa plan --from-file … --workers 4` 会传到进程池的 worker 数。`gmxa chat --output json` 可被接受，并使用与 `gmxa run --output json` 相同的信封。`--verbose` 只挂在根 callback 上（`gmxa --verbose plan --from-file …`），子命令后的 `gmxa plan --verbose` 不是合法选项。

## 能力与验证状态

三档，如实标注，不为了好看虚报：

| 档位 | 含义 |
|---|---|
| `verified-against-gmx` | 已在真实 MD 体系上，与真实 GROMACS 算出的基准数值比对过。 |
| `integration-tested` | 在 MDAnalysis 内置测试轨迹上跑通，并有集成测试覆盖这条路径；没有做过与 GROMACS 的比对。 |
| `experimental` | 无测试覆盖，或已知不稳定/形态仍在变化中。 |

| 技能 / 特性 | 验证状态 | 依据 |
|---|---|---|
| `rmsd` | `integration-tested` | 在 `tests/integration/` 里跑 MDAnalysis 演示轨迹；已钉死回归锚点（`rmsd_mean=0.437884 nm`，98 帧，`--demo`）。 |
| `rmsf` | `integration-tested` | 同上；已钉死回归锚点（214 个残基上 `rmsf_mean=0.190457 nm`，柔性区段 `33-58/124-133/140-158`，`--demo`）。 |
| `hbond` | `integration-tested` | 同上；已钉死回归锚点（每帧平均 `110.795918` 个氢键，榜首供受体对 `ARG71-ASP76(188)`，`--demo`）。 |
| `gyrate` | `integration-tested` | 同上；已钉死回归锚点（`mean=1.812329 nm`，回转张量特征值开方升序 `0.781858/0.971337/1.312757 nm`，不是 `gmx gyrate` 的 Rgx/Rgy/Rgz，`--demo`）。 |
| `pca` | `integration-tested` | 同上；已钉死回归锚点（前三个主成分的 `cumulated_variance` 为 `0.904496/0.953431/0.966961`，`--demo`）。 |
| `fel` | `integration-tested` | 同上；已钉死回归锚点（`n_basins=7`，`max=5.186832 kJ/mol`，`--demo`；bin 数随帧数自动选取）。依赖 `pca`（自动跑）。 |
| `end2end` | `integration-tested` | 同上；已钉死回归锚点（`distance_mean=0.979602 nm`，98 帧，`--demo`）。技能内直接调用 MDAnalysis（`calls_backend = False`）。 |
| `--react` 模式（`gmxa plan ... --react`） | `experimental` | 自主选择、不预先出计划的编排方式；在本项目面向的本地 7B 级模型上不稳定——见下方[实验特性：ReAct 模式](#实验特性react-模式gmxa-plan---react)。默认关闭。 |

目前没有任何技能达到 `verified-against-gmx`。**gmx 后端已经交付**（`GmxBackend`，`--backend gmx` / `auto` + `prefer_gmx`），但还没拿到这一档：与真实 GROMACS 输出比对需要一个真实 MD 体系以及 `gmx` 算出的基准 `.xvg` 文件。默认计算路径仍是 MDAnalysis。

## 帧级并行支持矩阵

帧级并行是在单次分析内把轨迹帧切分给多个工作进程。它是**显式开启**（`--frame-parallel`）且**默认关闭**的。开启 `--frame-parallel` 但不带 `--workers` 时，MDAnalysis 后端使用 `os.cpu_count()` 个工作进程（若无法检测则回退为 1）。高并行度配合大帧还可能耗尽内存。

在任意 `gmxa run` 命令（单技能或多技能）上用 `--frame-parallel` / `--no-frame-parallel` 请求帧级并行执行（若该技能支持）。

| 技能 | 帧级并行 | 依据 |
|---|---|---|
| `rmsd` | 支持 | MDAnalysis 2.8 首批引入 RMSD 的帧级并行执行 |
| `hbond` | 支持 | 2.9 版本启用 |
| `gyrate` | 支持（本项目自实现） | 没有内置的 MDAnalysis 类 |
| `rmsf` | 仅串行 | MDAnalysis 自身的实现目前无法做 split-apply-combine |
| `pca` | 仅串行 | MDAnalysis 2.9 CHANGELOG 明确标注不可并行 |
| `fel` | 仅串行 | 纯 numpy 直方图，本身已经很快；`--frame-parallel` 会警告并忽略 |
| `end2end` | 仅串行 | 逐帧端点距离；`--frame-parallel` 会警告并忽略 |

这张表是被强制守护的，不只是写在文档里：`Skill.supports_frame_parallel` 的默认值是一个哨兵，`register()` 会拒绝从未声明 `True` 或 `False` 的技能，`tests/unit/test_frame_parallel_support_matrix.py` 会遍历每一个已注册的技能，属性若只是从基类继承而不是写在该类上就会失败。缺声明是硬错误，不会悄悄当成 `True`。

`lang`（`GMXA_LANG`、`gmxa.toml`，或 `gmxa --set lang=zh`）本地化 `gmxa run` 的终端文案，以及 `plan` / `chat` 共用的 run 路径（含中断提示）。合法值只有 `en` / `zh` / `auto`。环境变量按精确大小写匹配（`GMXA_LANG`，不是 `gmxa_lang`）。`--set` 挂在根 callback 上；`config show` 只汇报这次进程已经解析好的结果，不再自己吃一份 `--set`。

## 实测并行加速比

`gmxa benchmark` 对上面两条并行轴分别实测真实的墙钟加速比——跨任务轴（`core/orchestrator.py` 的进程池，由 `gmxa run <skills> --workers N` 驱动）与帧级轴（上表，由 `--frame-parallel` 驱动）——并写出一份机器可读的数据表与一张加速比曲线。它只是调用这两个既有的执行入口并计时，不实现也不改变任何并行本身。

```bash
uv run gmxa benchmark --skills rmsd,gyrate --workers 1,2,4 --repeats 3
```

`--skills` 选择要测量的能力（作为一个 DAG 一起跑,用于跨任务轴；列表中第一个支持帧级并行的技能被用于帧级轴）。`--workers` 是要测量的并行度列表，必须包含 `1`，加速比一律相对这个 1-worker 串行基线（而不是列表里的第一个值）。跨任务计时会在每个 worker 数上丢弃一次不计时的预热，避免把冷启动建池算进样本。`--repeats` 控制每个数据点背后有多少次计时采样（报出的是**中位数**,这样一次因操作系统调度抖动而变慢的重复不会带偏结果）。输出落在 `benchmarks/<UTC 时间戳>/`（刻意与 `gmxa run` 的 `runs/<...>` 目录分开,后者是另一套分析-运行形状的 schema）：`results.json`（完整细节,含每次原始重复采样与测试环境）、`results.csv`（扁平表格）、`speedup.png`（下方曲线）、`report.md`（对以上内容的人类可读汇总）。全程跑在 MDAnalysis 自带的 AdK 测试轨迹上（98 帧、3341 个原子——与每个技能自己的 `--demo` 标志用的是同一份数据），因此不需要装 GROMACS、也不需要用户提供数据。

![gmx-agent 并行加速比：跨任务 vs 帧级，对照理想线性参考线](docs/images/speedup_curve.png)

这是用上面那条命令原样跑出的真实测量结果（本机 12 核 CPU，98 帧/3341 原子的演示轨迹），不是示意性草图：跨任务加速比（`rmsd`+`gyrate` 一起跑）在 2 个工作进程时达到 1.637 倍、4 个时 1.662 倍；而 `rmsd` 的帧级并行反而比串行**更慢**（2 个工作进程时 0.158 倍、4 个时 0.106 倍）。两者都是这条轨迹上真实、可复现的数字，不是 benchmark 本身的 bug：98 帧的实际计算量只有几毫秒,进程派生与 Python 导入开销（每个 worker 都要重新 import MDAnalysis/NumPy）以及 MDAnalysis 自身的分帧/序列化成本主导了墙钟时间——这正是 Amdahl 定律提醒我们的地方：脱离"并行的到底是什么、开销相对多大"这个问题,单看加速比曲线是会误导人的。一条生产规模的轨迹（几千帧）会把这份固定的单 worker 开销摊薄到更多的计算量上，曲线理应更接近理想线,然后出于同样的原因在更高的 worker 数上趋于平坦。

## 实验特性：ReAct 模式（`gmxa plan ... --react`）

`gmxa plan` 默认走**确定性的先出计划再执行**路径：模型（或一份手写的 YAML 文件）一次性产出一份完整计划，该计划被展开成依赖已解析的执行图（`core/dag.py`），然后这张图被原样执行。这是本项目的默认路径，不受下面这个开关影响。

`--react` 切换到一种本质不同的、**实验性**的编排风格：模型每次只选一个技能，看到这一步的结果，然后自己决定是再跑一个技能还是宣布请求已满足——从不预先产出一份计划。加入这个模式是为了演示两种编排范式及各自的代价，**不是因为推荐日常使用它**。

```bash
gmxa plan "check trajectory stability" --react                 # 步数上限默认 15
gmxa plan "check trajectory stability" --react --max-steps 5   # 更紧的预算
```

**为什么默认关闭。** 自主、多轮的工具调用对模型的要求比生成一份结构化计划高得多：它必须一轮接一轮持续做出正确选择，且始终不丢失"任务到底有没有完成"这根线。在本项目面向的本地 7B 级模型上，这种要求可靠地表现为：

- 参数值（路径、选择字符串）在后面几轮悄悄出错或被幻觉出来——一旦模型开始推理自己此前的输出，而不是用户最初的请求。
- 从不输出 `"done": true`——模型无限期地提议"再查一项"。
- 几轮之后结构化输出彻底崩坏（非法 JSON，或者既不匹配"跑一个技能"也不匹配"完成"这两种 schema 中的任何一种）。

硬性步数上限（`--max-steps`，默认 15）是唯一能挡住这种失败模式滑向无限循环的东西。到达上限时，循环被强制停止，一条明确的告警说明这一点（这是预算截断，不是真正的完成），已经产出的结果仍会被返回而不是丢弃。每一步选择的动作与结果都会写入运行目录下的 `react_trace.json`，与常规运行产物放在一起。
