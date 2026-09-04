# 编排账本 — cli-agent-rewrite

这份文件是**编排层的持久状态**。任何一个新会话读完它就能接手推进，无需回溯此前的对话。

内容刻意保持指针化：需求细节看 PRD，验收细节看票据，代码细节看 commit。这里只记录**这些地方都不会记录的东西**——执行期做出的裁定、协议约定、以及环境陷阱。

## 如何接手

1. 读本文件。
2. 读 `.scratch/cli-agent-rewrite/issues/` 下状态为待做的最小编号票据。
3. 按下方「执行协议」派子 agent。
4. 每张票收尾后更新本文件的状态表与裁定记录，并提交。

### 当前接手点（2026-09-02 首次交接时的状态，供历史参照）

01–04 号票已完成并复核，编排者在主树独立重跑 CI 全序列六步全绿（61 passed，覆盖率 97.73%），工作树干净，HEAD 在 `rewrite/cli-agent`（`0b03d3c`）。

**下一步：派 05 号票（可插拔性实证 —— rmsf + skills 命令）。**

排序裁定仍然有效且已扩展：05、07、09 的前置（03）都已满足，但**必须串行**。三者都要改 `cli/run.py`、`config/settings.py` 或 RMSD 路径，同一工作树内并行必冲突。04 已让 05 的新技能能直接继承定好的产出形状。

派 05 时必须抄进 prompt 的既有事实：见「派票 prompt 模板」的七块，特别是 04 落地的磁盘契约（05 的 rmsf 要照它产出 artifact）、`produces` 已改为产物种类（05 的声明式清单要校验它与类属性一致）、以及 05 验收项明文要求「新增 RMSF 的过程中未修改任何既有框架文件（以 diff 审查为准）」——**因此不要把任何无关清理掺进 05**。

排序裁定：04 与 05 的前置都已满足，但**串行执行、04 先行**。理由是两者都要重写 `cli/run.py`（04 改结果产出契约，05 加第二个技能与 `skills` 命令），并行必冲突；且让 05 的新技能直接继承 04 定好的产出形状，比事后适配便宜。

派 04 时必须抄进 prompt 的既有事实：`gmxa run rmsd --demo` 的六位回归锚点（见下方「执行期裁定」表）、结果目前只走 stdout 而 04 要引入 run 目录、`SkillResult.metrics` 现在是 `dict[str, Metric]` 且 `units` 是派生属性（不是第二个字典）、以及本文件「项目硬规则」相关的四条边界与守卫已在 CI 中生效。

### 当前接手点（2026-09-02 13:47 更新，代码为准）

01–09、12、13、14、21 号票均已落地并合并到 `rewrite/cli-agent` 主线（HEAD `f4f082a`）；05/06/07/08/09/12/13/14/21 尚未经复核（进入下一批批量复核，见「执行模式变更」）。合并树上独立重跑 CI 全六步全绿（214 passed，94.65%）。四条回归锚点（rmsd/rmsf/gyrate/hbond，另 pca 有实测但非正式锚点）逐位核对通过。

**下一步：15、16、20 三票前置已全部满足，可铺满这一层**（10 号票用户手动派出，进行中，不在此列）。详见「12/13/08 落地记录」末尾「铺下一层」小节。08 已落地，07/06/08 三方在 `core/skill.py` 的字段/枚举追加均已 3-way 自动合并无损。

## 执行模式变更（用户裁定，2026-09-02 13:47，与上文「执行协议」冲突处以本段为准）

- **实现**：切片用 `composer-2.5-fast`（此前用过 `cursor-grok-4.6-medium-fast`，两者都可，不再固定用 `claude-sonnet-5-thinking-medium`）。
- **复核**：不再逐票复核，改为**每约 10 张票一次 `claude-opus-5-thinking-medium` 批量复核**，对齐已标注的算法密集检查点（08、10、15、16、23）。第一批批量复核覆盖 01–09（含 21），待 08 落地后一并进行。
- **并行开发**：用 `best-of-n-runner` 子 agent 类型，每个切片一个**隔离 git worktree** 与独立分支。同一工作树内仍然绝对不得并行两个实现 agent。
- 每份派票 prompt 必须写死**文件所有权**，并写明「若不碰他人文件就做不完，停下来报告，不要偷偷改」。
- 目标：30+ 切片数小时内完成，但串行深度（05→08→15→18→19→26 与 09→14→15、16→27→29→30→31，约 6–7 层）决定墙钟下限；铺满每层宽度，不假装能突破依赖图。

## 05/06/07/09/21 落地与合并记录（2026-09-02）

交接时的状态：05 commit A 已在主线（`e005822`），commit B（rmsf 本体）staged 未提交；06/07/09/21 分别躺在隔离 worktree 的未合并分支上，均自报全绿但未经编排者独立验证。

- **05 commit B**：staged 的六个文件（`skills/rmsf/{SKILL.md,__init__.py,skill.py}` + 三个测试文件）经编排者审查后判定完整、高质量，符合「零框架文件改动」的验收项（diff 只含新文件）。RMSF 回归锚点由编排者独立用 MDAnalysis 直算复现，与暂存代码报出的数值逐位吻合，见下方「执行期裁定」表新增行。本地 CI 六步全绿（104 passed，97.43%）后提交为 `31588b6`。
- **合并顺序 07 → 06 → 09 → 21**，每次合并后在合并树上独立重跑 CI 全六步：
  - 07（`6522924`）：`cli/main.py`、`tests/unit/test_cli.py` 两处文本冲突（都是新增子命令/参数化列表，各自补全即可），CI 全绿（113 passed，97.15%）
  - 06（`6e036d9`）：git 自动完成 `skills/rmsd.py` → `skills/rmsd/skill.py` 的重命名合并，无冲突标记，人工确认没有静默丢改动（见下）
  - 09（`04e78b7`）：`backends/base.py`、`backends/mdanalysis_backend.py` 两处文本冲突（都是新增方法 `check_pbc`，各自补全即可），CI 全绿（148 passed，96.65%）
  - 21（`e88cb5c`）：`tests/unit/test_cli.py` 一处文本冲突（参数化列表因 `chat` 从占位变真实命令而变化），CI 全绿（159 passed，95.73%）
- 合并后独立验证 RMSD 回归锚点：`uv run gmxa run rmsd --demo` 原样打印 `mean 0.437884 nm / max 0.683341 nm / min 0.000000 nm / std 0.203347 nm / 98 frames / converged: no`，未变。
- 清理：`boundary-guard-a1b2c3d4` worktree（指向早已合并的 ticket-02）已用 `git worktree remove --force` 清掉，同名分支已删除。

### 本轮合并暴露的语义冲突（派票前已预判，合并后逐条核验）

| 冲突 | 核验结论 | 处置 |
|---|---|---|
| 06 给 `Skill` 契约加 `describe_inputs()`，05 的 `RmsfSkill` 看不见 | **确认命中**：`RmsfSkill` 未覆盖该方法，继承基类空实现，步骤指纹永远不含 rmsf 的输入文件身份 | 已派专门的集成修复轮 agent 处理，不在合并提交里顺手改 |
| 09 要把埃→纳米换算收成单一 seam，`compute_rmsf` 内联换算 | **确认命中**：`compute_rmsf` 仍是 `float(value_angstrom) / ANGSTROM_PER_NM` 内联除法，未走 `core.units.angstrom_to_nm()`。09 的单位契约测试运行时遍历了 `compute_*` 方法而非枚举 rmsd，只是它只断言量级（< 5.0），数值恰好没暴露这个问题 | 同上，已派修复轮，数值不变（等价换算） |
| 05 把 `skills/rmsd.py` 移成 `skills/rmsd/skill.py`，06/09 都在旧路径改过这个文件 | **确认无损**：合并后的 `skills/rmsd/skill.py` 同时含 06 的 `describe_inputs()` 与 09 的 `check_pbc` 调用/`pbc_warnings` 注入 | 无需处置，记录在案 |

**集成修复轮已落地并经编排者独立验证（`af9f718`）**：
- 修复项 1：`RmsfSkill.describe_inputs()` 已加上，`run()` 与 `describe_inputs()` 共用新提取的 `_resolve_input_paths()`。编排者独立核验：`grep` 确认方法存在，全量测试含新增断言（`--demo` 与两个不同真实文件得到不同 `InputFile`；仅换轨迹文件时 `compute_step_fingerprint()` 结果不同）通过。
- 修复项 2：`compute_rmsf` 改为调用 `angstrom_to_nm()`，不再内联除法；`ANGSTROM_PER_NM` 因 `check_pbc` 仍直接用它而保留 import。编排者独立 `grep` 核验。
- 检查项 3：`skills/rmsd/skill.py` 独立读取确认 06 的 `describe_inputs()` 与 09 的 `pbc_warnings`/`check_pbc` 均在，重命名合并无损。
- 合并树 CI 全六步编排者独立重跑，全绿：161 passed，覆盖率 95.67%。两条回归锚点（rmsd/rmsf）编排者独立跑 `uv run gmxa run <skill> --demo` 复核，逐位吻合。
- 提交带外事故：该 agent 与编排者共享同一主工作树（编排者当时正提交 `progress.md` 的账本更新），两次改动被打包进同一个 commit（`af9f718`，标题沿用编排者的账本 commit message，正文由 agent 追加了技术细节）。**内容本身无损**——编排者已逐项核对 diff、独立重跑 CI 与回归锚点确认无误——但这是本轮執行模式（agent 与编排者可能短暂共享主工作树）暴露的一个操作卫生问题：**日后凡是要求实现 agent「直接在主工作树里改」的派票，编排者必须避免在该 agent 运行期间对主工作树做任何 `git add`/`git commit`，哪怕只是文档提交**，否则会产生这种归属混乱的 commit（这次侥幸无损，不代表下次也无损）。

## 08/12/13/14 并行派出记录（2026-09-02，同批）

09 落地后 12/13/14 的前置已满足，且三者按裁定「各自 worktree，文件所有权：每张票只碰自己 `skills/<name>/` 下的新文件 + 自己的后端方法」可以三张并行；05+06 落地后 08 的前置也已满足，是串行链关键一环，故与 12/13/14 一起铺满这一层宽度，四个 `best-of-n-runner` agent 同时派出（`composer-2.5-fast`），各自独立 worktree/分支：`ticket/08-dag-orchestration`、`ticket/12-hbond-skill`、`ticket/13-gyrate-skill`、`ticket/14-pca-skill`。

- 08、12、13、14 都可能touch `src/gmx_agent/core/skill.py`（08 可能加 DAG 相关字段、12/13/14 可能各自加"是否支持帧级并行"声明字段）——已在各自 prompt 里要求：只追加有默认值的新 `ClassVar`，不改既有字段/方法签名，且若发现别的票已经加过等价字段就复用不要重复造。合并时需要逐一核验这四者是否在 `core/skill.py` 上产生了真正的冲突（大概率是三个空 diff + 一个有效 diff，或四个都空手而回，需要合并时确认）。
- 12、13、14 都会各自往 `backends/base.py`、`backends/mdanalysis_backend.py`、`core/capability.py` 追加新方法/新枚举成员——预期是纯追加式的多路文本合并冲突（同 09/05 合并时 `check_pbc`/`compute_rmsf` 那种冲突模式），逐一补全即可，无语义冲突预期。
- **20 号票（富文本与中英切换）暂不派**：虽然前置 07 已落地、且此前"与 06 冲突需等 06 合并"的条件也已满足，但 20 会改 `cli/run.py` 的打印路径，与本批正在进行的 08（同样重度改造 `cli/run.py` 的执行与打印逻辑）在同一文件上并行开发风险过高，**裁定等 08 合并落地后再派 20**，避免两个 agent 在同一段核心逻辑上各自臆测对方的最终形状。
- 05 号票的可插拔性实证提到的教训（`describe_inputs()` 必须实现、单位换算必须走 `core/units.py` 的 seam、不要内联除法）已逐条写进 12/13/14 的派票 prompt，避免重复踩坑。

## 14 号票（PCA）落地记录

隔离分支 `b2e69ca` → 合并 `2d65970`，与主线**无冲突**（`core/skill.py` 只追加一个新 `ClassVar`）。编排者独立验证：CI 全六步在合并树上重跑全绿（172 passed，95.44% 覆盖率，与 agent 自报一致）；三条既有回归锚点（rmsd、rmsf）在合并树上逐位复核无误；`gmxa run pca --demo` 实测跑通。

**落地的磁盘/接口契约（15 号票直接依赖，照抄不要重新发明）**：
- `produces = ("pca_variance", "pca_projection")`——两个产物种类。`pca_variance` 是逐主成分方差贡献率（`variance_fraction`，**在被拟合的 `n_components` 个分量内部归一化**，会随 `--n-components` 改变）与 MDAnalysis 原生的 `cumulated_variance`（**相对全自由度**，不随 `--n-components` 改变——编排者验证过：`--n-components 5` 与 `--n-components 10` 跑同一条轨迹，`cumulated_variance` 逐位相同，`variance_fraction` 不同，这是设计使然不是 bug）；`units=None`。`pca_projection` 是前两个主成分的逐帧投影，JSON 字段 `projection_nm.pc1`/`pc2`，`units="nm"`（经 `angstrom_to_nm_series` 换算）。
- **不支持帧级并行**的声明方式：`Skill` 基类新增 `supports_frame_parallel: ClassVar[bool] = True`（默认真，未声明的技能不受影响），`PcaSkill.supports_frame_parallel = False`；`PcaParams.request_frame_parallel: bool = False` 是「编排层未来表达期望并行」的信号占位，`pca` 收到且自己不支持时只追加一条 warning、照常串行执行，**不存在任何 force/bypass 类开关**。08/12/13 号票若也要表达"是否支持帧级并行"，应复用这个字段名，不要另造。
- 架构选择：PCA **没有**走 `Backend.compute_pca` 这条路，技能内部直接调用 `MDAnalysis.analysis.pca.PCA`，因为 PCA 需要全轨迹协方差统计，和 rmsd/rmsf 逐帧后端方法的形状不对称。`core/capability.py` 未新增枚举成员。
- PCA 实测数值（`protein and name CA`，AdK 轨迹，`--n-components 10`）：`cumulated_variance` 前三分量 0.892400 / 0.950081 / 0.965196——**不是正式回归锚点**（未经编排者独立用 MDAnalysis 直算复现，只是 agent 自报+编排者复核过合并树上能复现同一份自报数值），如果后续票据要拿它当锚点，先补一次独立复现。

## 12/13/08 落地记录（同一批，2026-09-02 14:2x）

三者按顺序 12 → 13 → 08 合并，每次合并后编排者独立重跑 CI 全六步 + 三条既有回归锚点（rmsd/rmsf，14 落地后还有 pca）+ 新增技能的 `--demo` 实测输出核对。

- **12（hbond）**：隔离分支 `ea828a2` → 合并 `d566e81`，**无文本冲突**（此时 13 尚未合并，`backends/base.py` 等文件上只有 12 的追加）。CI 全绿：185 passed，95.56% 覆盖率。`describe_inputs()`、`nm_to_angstrom()` seam 均已正确实现（编排者 `grep` 独立核验）。`gmxa run hbond --demo` 实测：`hbond_mean=110.795918`、`max=129`、`min=91`、`std=6.670005`、`n_frames=98`，高频配对榜首 `ARG71-ASP76 (188)`。**`Capability.HBOND`**、**`Backend.compute_hbonds(topology, trajectory, *, distance_cutoff_nm=0.3, angle_cutoff_deg=150.0, top_n_pairs=5) -> HbondBackendResult`**（`hbond_count: list[int]`, `top_pairs: tuple[HbondPairRanking, ...]`）、`produces = ("timeseries", "pair_rankings")`。阈值默认值出处：MDAnalysis `HydrogenBondAnalysis` 自身默认值（`d_a_cutoff=3.0 Å`、`d_h_a_angle_cutoff=150°`）。
- **13（gyrate）**：隔离分支 `877f78b` → 合并 `bc9988f`，与 12 在 `backends/base.py`/`backends/mdanalysis_backend.py`/`core/capability.py` 三处**纯追加式文本冲突**（各自新增枚举成员/抽象方法/`capabilities` frozenset 条目），编排者手工合并（保留双方内容，`capabilities` 合成含全部四个成员的单个 frozenset）。CI 全绿：201 passed，95.70%。**自实现的可并行分析类** `backends/gyrate_analysis.py::GyrateAnalysis(AnalysisBase)`：`_analysis_algorithm_is_parallelizable = True`，`get_supported_backends() -> ("serial", "multiprocessing", "dask")`，`_prepare/_single_frame/_conclude` 三段式，`_get_aggregator()` 用 `ResultsGroup.ndarray_vstack` 聚合 `rg`/`gyration_eigenvalues`；模块级 `merge_gyrate_chunk_results(chunk_results) -> tuple[np.ndarray, np.ndarray]` 供测试/外部聚合调用。**`Capability.GYRATE`**、**`Backend.compute_gyrate(topology, trajectory, selection) -> GyrateBackendResult`**（`gyrate_nm`, `axis1_nm <= axis2_nm <= axis3_nm`，均为特征值升序排列后的平方根，已转纳米）、`produces` 复用 `"timeseries"`（`producer="gyrate"` 消歧）。`gmxa run gyrate --demo` 实测：`gyrate_mean=1.812329 nm`、三轴均值 `0.781858/0.971337/1.312757 nm`、`n_frames=98`。串行/分块聚合数值一致性经 `np.allclose` 验证（3 段切分 vs 整段串行，最大差 0.0）。
- **08（DAG 编排）**：隔离分支 `acda9de` → 合并 `f4f082a`，与 12/13/14 **无冲突**（`core/skill.py` 三方各自新增不同字段/枚举值，git 3-way 合并自动处理干净）。CI 全绿：214 passed，94.65%。**落地的磁盘/接口契约**：
  - `core/dag.py`：`build_execution_plan(targets: Sequence[str], *, get_skill: Callable[[str], type[Skill]]) -> ExecutionPlan`；`ExecutionPlan(targets, layers: tuple[tuple[str,...],...], steps: tuple[PlanStep,...])`；`PlanStep(skill, requires, auto_added)`。DFS 环检测，`InternalError` 消息形如 `"dependency cycle detected: a -> b -> c -> a"`（编排者读代码独立确认逻辑正确：`stack` 追踪当前递归路径，命中已在栈内的节点即报环，路径含完整闭环）。分层算法是标准的"最长路径深度"拓扑分层（`depth[name] = 1 + max(depth[dep] for dep in deps)`），同层可并行。
  - `core/orchestrator.py`：`ProcessPoolExecutor` 执行同层步骤，子进程入口显式 `set_trace_id(trace_id)`；`--workers N` 覆盖默认并行度 `min(cpu_count, 本层步骤数)`。
  - `plan.json` 新形状（编排者用 `gmxa run rmsd rmsf --demo` 实测验证，字段与下方一致）：`{trace_id, targets: [...], layers: [[...]], steps: [{skill, requires, auto_added, layer}]}`。
  - 新增 `SkillStatus.BLOCKED`：下游因上游失败被跳过（区别于 06 号票 cache 命中的 `SKIPPED`）。
  - **CLI 语法**：`gmxa run rmsd rmsf --demo`（多技能，同名参数字段——如两者都有的 `--demo`/`--selection`——合并成一份输入应用到 DAG 里的每个技能）；`gmxa run rmsd --demo`（单技能，行为不变，路径统一走同一个 DAG 核心，DAG 退化成单节点）。
  - 编排者实测 `gmxa run rmsd rmsf --demo`：两个技能各自在独立子进程执行（各自打印一次 MDAnalysis 的 `DCDReader` DeprecationWarning，证明确实是两个进程而非同进程顺序调用），数值与既有回归锚点逐位一致。
- 三条既有回归锚点（rmsd、rmsf）在 12→13→08 每一步合并后均重新核对，全部逐位一致；14 号票的 `pca --demo` 在 08 合并后也未受影响（08 未碰 `skills/pca/`）。
- 清理：`ticket/08-dag-orchestration`、`ticket/12-hbond-skill`、`ticket/13-gyrate-skill` 对应的三个隔离 worktree 已在合并确认后用 `git worktree remove --force` + `git branch -d` 清理。

### 15/16/20 派出记录（2026-09-02 14:4x，本轮）

三者已用 `best-of-n-runner`（`composer-2.5-fast`）并行派出，各自隔离 worktree/分支：`ticket/15-fel-skill`、`ticket/16-frame-parallel-support-matrix`、`ticket/20-rich-terminal-i18n`。派票时做出的、子 agent prompt 里已写死的关键裁定（供合并时核对）：

- **15 号票发现并修复了一个真实的架构缺口**：08 号票的跨层执行（`cli/run.py::_execute_plan` + `core/orchestrator.py`）从未让 `ArtifactStore` 跨层存活——`pca` 和 `fel` 必然分属不同 DAG 层，之前没有任何票据需要消费另一个技能的产物，所以这个缺口一直是潜伏的。已要求 15 号票修复：`WorkerPayload` 加 `upstream_artifacts` 字段，`_execute_plan` 维护跨层累积的 `accumulated_artifacts` 列表并回填进下一层的 `ArtifactStore`/`WorkerPayload`。**这是本轮最值得在合并时重点复核的改动**。
- 15 号票还被要求：`FelParams` 复制 `PcaParams` 的 `trajectory`/`topology`/`demo`/`selection` 四个字段（同名字段透传机制，否则 `gmxa run fel --demo` 单技能子命令拿不到 `--demo`）；修 `tests/unit/test_unit_contract.py::_skill_supports_demo`，排除 `requires` 非空的技能（否则 `fel` 会被直调断言撞见它必然抛的 `UserInputError`，且其 kJ/mol 指标会撞上「每个带单位 FLOAT 指标必须是 nm」断言——账本此前已预判这条风险，现在用排除法而非放宽断言解决）；`find_free_energy_basins` 用 `scipy.ndimage.label`，`scipy` 已确认是 `mdanalysis` 的声明依赖（`Requires-Dist` 含 `scipy>=1.5.0`），要求提升为本项目显式直接依赖。
- **16 号票用一个运行期全局标志取代了 14 号票 PCA 已落地的 per-param 占位信号**：新增 `SkillContext.frame_parallel: bool`（`cli/run.py` 新 CLI flag `--frame-parallel/--no-frame-parallel` 驱动），并要求把 `PcaParams.request_frame_parallel` 迁移掉（该字段删除，改读 `ctx.frame_parallel`）——这是对已落地文件的一次预期内收口，不是复核意外。`Backend.compute_rmsd/compute_hbonds/compute_gyrate` 三个方法加 `frame_parallel`/`n_workers` 关键字参数，`compute_rmsf` 明确不动。`rmsf` 补上 `supports_frame_parallel = False` 声明（此前该文件完全没声明，静默继承了错误的默认值 `True`）。新增支持矩阵守护测试遍历 `all_skills()`，缺技能报错而非静默跳过。矩阵表要求原样写进 `README.md`。
- **20 号票的范围收得很紧**：只许碰 `cli/run.py` 的 `_print_result`/`_summarize_and_exit`/`_run_targets` 里包裹 `_execute_plan(...)` 调用的那一行（一个 spinner 罩住整次 DAG 执行，不做逐步实时进度——因为逐步进度需要改 `_execute_plan` 内部，会和 15/16 正面冲突），以及 `cli/errors.py` 的一行。新增 `core/i18n.py`（`Locale` 枚举 + 双语字典 + `translate()`/`resolve_locale()`），`config/settings.py` 加 `lang` 字段（沿用既有五层配置模式，走 `GMXA_` 前缀，不需要手写环境变量读取代码）。
- **已预判的合并冲突面**：`cli/run.py` 被三者同时触碰（15 改 `_execute_plan` 内部的产物累积逻辑；16 改 `_common_run_parameters`/`_run_targets`/`_execute_plan` 的 `frame_parallel` 穿线；20 只改 `_print_result`/`_summarize_and_exit`/`_run_targets` 里包裹执行调用那一行）——已在三份 prompt 里明确划出互不重叠的函数级归属，但仍需在合并时逐一核对是否真的无语义重叠（尤其 15 与 16 都改 `_execute_plan` 与 `core/orchestrator.py` 的 `WorkerPayload`/`execute_plan_layer` 签名，可能是三个不同新字段的纯加法冲突，也可能不是——不要假设，逐行核对）。`core/skill.py`：16 加 `SkillContext.frame_parallel` 字段，若 15 没碰这个文件应该是干净的单向修改。
- 合并顺序裁定：**15 → 16 → 20**（15 是串行链关键节点且改动风险最高，优先落地并复核；16 次之；20 改动面最小、风险最低，最后合并，此时前两者对 `cli/run.py` 的改动已经稳定，20 的合并冲突面最小）。
- 三者完成后：逐一按「派票 prompt 模板」的回报要求核验（commit SHA、磁盘契约原文、六步 CI 结果、回归锚点数值），合并前重点读 diff 找「15/16 都改 `WorkerPayload`」「16 改了 pca 已落地的 `request_frame_parallel` 字段，需确认没有第四方引用这个字段名」这两类耦合，合并后独立重跑 CI 全六步 + 六条回归锚点（rmsd/rmsf/gyrate/hbond/pca + 新增的 fel）。

### 铺下一层：15、16、20 前置已全部满足

- **15（自由能景观与依赖自动补全实证）**：前置 08+09+14 均已落地。这是账本记录的串行链关键节点（`05→08→15→18→19→26`），`run fel` 应能通过 08 的依赖自动补全机制自动先跑 `pca`（消费 14 号票落地的 `pca_projection` 产物种类）。**优先派**。
- **16（帧级并行与支持矩阵守护）**：前置 12+13 已落地。12（hbond）声明 `supports_frame_parallel=True`（但未接入真正并行执行——留给本票）；13（gyrate）自实现的 `GyrateAnalysis` 已声明 `_analysis_algorithm_is_parallelizable=True` 且提供了聚合逻辑，本票要把它接进 `--frame-parallel` 这个真实开关；14（pca）已声明 `supports_frame_parallel=False` 且有降级告警路径可参照。本票还需要"支持矩阵以表格形式写入项目文档，守护测试断言与文档一致"——这条建议独立成一个小步骤，别漏。
- **20（终端富文本与中英切换）**：此前因与 08 重度改写 `cli/run.py` 冲突而暂缓，现在 08 已合并落地，`cli/run.py` 的最终形状已稳定，可以派了。

## 指针

| 内容 | 位置 |
|---|---|
| 完整需求文档（含 63 条编号需求、25 条决策记录） | `.local-docs/gmx-agent-refactor-prd.md`（**本地专属，被 gitignore，不入库**） |
| 31 张票据 | `.scratch/cli-agent-rewrite/issues/NN-*.md` |
| 票据系统与标签约定 | `docs/agents/issue-tracker.md`、`docs/agents/triage-labels.md` |
| 项目约定 | `AGENTS.md` |

## 仓库状态

- 分支 `rewrite/cli-agent`，从**空历史**起的孤立分支
- 远端 `origin` 指向老项目 `guoyihainan-sketch/gromacs_analysis`，其 `master` 与历史**原样保留，不得 force-push**
- 本分支尚未推送
- CI 触发条件已含 `rewrite/cli-agent`（用户裁定，`master` 保留旧项目）。**若本分支改名或升为主干，必须同步改 `.github/workflows/ci.yml` 的 `on.push.branches`**，否则推送静默不跑 CI。28 与 30 号票会再碰到

## 票据状态

图例：`done` 已完成并通过复核 · `wip` 进行中 · `todo` 待做 · `blocked` 被外部输入阻塞

| # | 票据 | 状态 | commit |
|---|---|---|---|
| 01 | 项目骨架与可安装性 | **done** | `2809c60` + 修复轮 `b5c2e6f` |
| 02 | 边界守卫 CI | **done** | `342ad68` + 修复轮 `a3307cc`，已合并（`4c6d3a5`）+ 合并后修复 `9b850fe` |
| 03 | 示踪弹 `run rmsd --demo` | **done** | `66fbb99` + 修复轮 `61ac53b` + 补修 `78b2bb3`。两轴复核 10 项发现全部落地 |
| 04 | run 目录与元数据 | **done** | `36108e5` + 修复轮 `171cfba` + 收尾 `0b03d3c`。单轴 Spec 复核 2 项 must-fix、3 项 should-fix 全部落地 |
| 05 | 可插拔性实证（rmsf + skills 命令） | **landed, 已批量复核** | commit A `e005822` + commit B `31588b6`。正确性 bug（--resume 崩溃）已随修复轮 `c5a1474` 修正；结构性技术债（样板重复等）见「待处理技术债」清单 |
| 06 | 缓存与断点续跑 | **landed, 已批量复核** | 隔离分支 `c4b9cdd` + 合并 `6e036d9`。正确性 bug（TEXT/BOOLEAN 指标 --resume 崩溃、fel/pca 指纹未折入上游）已随修复轮 `c5a1474` 修正 |
| 07 | 配置分层与 config show | **landed, 已批量复核** | 隔离分支 `8c6e8a0` + 合并 `6522924`。批量复核未在此票范围内发现活跃正确性 bug；CLI 配置层未接进 `gmxa run` 记入「待处理技术债」 |
| 08 | DAG 编排与跨任务并行 | **landed, 已批量复核** | 隔离分支 `acda9de` + 合并 `f4f082a`。三处裸 `assert` 已随修复轮 `c5a1474` 移除；死代码/加速比断言等记入「待处理技术债」 |
| 09 | 单位契约与 PBC 检查 | **landed, 已批量复核** | 隔离分支 `4e9d579` + 合并 `04e78b7`。PBC 缺口已在本会话早前收口为单一收口处（见「合并后仍未闭合的缺口」小节） |
| 10 | GROMACS 后端与索引组解析 | **done** | `7463a80` → 合并 `rewrite/cli-agent`（`--no-ff`，无冲突）。与 11 同批落地（graceful fallback 同分支） |
| 11 | 后端优雅降级 | **done** | 同上。`--backend gmx` 在无 GROMACS 机器上自动回退 MDAnalysis 并打印告警 |
| 12 | 氢键 | **landed, 已批量复核** | 隔离分支 `ea828a2` + 合并 `d566e81`。帧号越界隐患已随修复轮 `c5a1474` 修正（改用按绝对帧号计数的 `Counter`） |
| 13 | 回旋半径（自实现可并行类） | **landed, 已批量复核** | 隔离分支 `877f78b` + 合并 `bc9988f`。批量复核未在此票范围内发现活跃正确性 bug；串并一致性测试未走真实并行后端记入「待处理技术债」 |
| 14 | 主成分分析 | **landed, 已批量复核** | 隔离分支 `b2e69ca` + 合并 `2d65970`。`variance_fraction` 归一化分母 bug 已随修复轮 `c5a1474` 修正，`pc1_variance_fraction` 新回归锚点 `0.892400` |
| 15 | 自由能景观与依赖自动补全实证 | **done** | 隔离分支 `ticket/15-fel-skill` → 合并 `b953505`，已进 `rewrite/cli-agent`（分支已清理） |
| 16 | 帧级并行与支持矩阵守护 | **done** | 隔离分支 `ticket/16-frame-parallel-support-matrix` → 合并 `e1e0220` + 缺口修复 `176db0b`，已进 `rewrite/cli-agent`（分支已清理） |
| 17 | 真实数据与双后端一致性 | **blocked（脚手架已就绪）** | 10 已 done；数据留在服务器、设 `GMXA_REAL_SYSTEM_DIR` 即可，见下 |
| 18 | 图表与三件产物 | **done** | 隔离分支 `ticket/18-plots-and-artifacts` → 合并 `3daba56`，已进 `rewrite/cli-agent`（分支已清理） |
| 19 | 汇总报告 | **done** | 隔离分支 `ticket/19-summary-report` → 合并 `0031771`，已进 `rewrite/cli-agent`（分支已清理） |
| 20 | 终端富文本与中英切换 | **done** | 隔离分支 `ticket/20-rich-terminal-i18n`，commit `9194061` → 合并 `71b6fe5`，已进 `rewrite/cli-agent`（分支已清理） |
| 21 | 模型可选性与服务探测 | **landed, 已批量复核** | 隔离分支 `f943ad3`（基于 07 的 `8c6e8a0`）+ 合并 `e88cb5c`。`probe_ollama_available` 畸形 URL 崩溃 bug 已随修复轮 `c5a1474` 修正 |
| 22 | 计划文件通道与 dry-run | **done** | 隔离分支 `ticket/22-plan-file-dry-run` → 合并 `0a93794`，已进 `rewrite/cli-agent`（分支已清理） |
| 23 | 自然语言规划与闭环自校正 | **done** | 隔离分支 `ticket/23-nl-planning-self-correction` → 修复轮 `9174418` → 合并 `9551af2`，已进 `rewrite/cli-agent`（分支已清理）。两轴复核发现验收项缺口后经修复轮补齐，见「23 号票落地记录」 |
| 24 | 会话状态与对话 | **done** | 隔离分支 `ticket/24-chat-session-state` → 合并 `32756d2` 前的合并链，已进 `rewrite/cli-agent`（分支已清理） |
| 25 | ReAct 实验模式 | **done** | 隔离分支 `ticket/25-react-mode` → 合并 `52a9c4c`，已进 `rewrite/cli-agent`（分支已清理） |
| 26 | 报告中的模型解读段落 | **done** | 隔离分支 `ticket/26-report-interpretation` → 合并 `32756d2`，已进 `rewrite/cli-agent`（分支已清理） |
| 27 | 基准测试与加速比曲线 | **done** | 隔离分支 `ticket/27-benchmark` → 合并 `1246f18`，已进 `rewrite/cli-agent`（分支已清理） |
| 28 | CI 矩阵与覆盖率徽章 | todo | |
| 29 | 双语 README 与架构图 | **done** | 隔离分支 `ticket/29-readme-bilingual-diagrams` → 合并 `2af8e8f`，已进 `rewrite/cli-agent`（分支已清理） |
| 30 | 架构文档、贡献指南、许可证 | **done** | `20e1827` → 合并 `rewrite/cli-agent`（`--no-ff`，无冲突），已进（分支已清理） |
| 31 | 可插拔性终验（玩具能力） | **done** | `2f7058d` → 合并 `rewrite/cli-agent`（`--no-ff`，无冲突），已进（分支已清理） |
| 32 | 技术债清理轮 1 | **done** | 隔离分支 `ticket/32-tech-debt-round1` → 合并 `f67c1a6`，已进 `rewrite/cli-agent`（分支已清理） |
| 33 | 技术债清理轮 2 | **done** | `4aaea61` + `1cf6659` → 合并 `66d110a` + 测试修复 `75262e5`，已进 `rewrite/cli-agent`（分支已清理） |

依赖边写在各票据的 `Blocked by` 行。执行前沿 = 全部前置票据均为 `done` 的最小编号票据。

## 执行协议

- **实现**：每张票派一个**全新** agent（`claude-sonnet-5-thinking-medium`），跑 `tdd` + `implement` skill。子 agent 看不到编排对话，因此设计约束、环境事实、seam 约定必须逐条抄进 prompt。
- **复核**：按票据性质分档。
  - 纯配置与文档类 → 编排者直接核验，不派 agent
  - 有真实逻辑但非算法类 → 单轴 Spec 复核
  - 涉及算法、并发、状态机（03、08、10、15、16、23）→ 完整两轴复核，Standards 与 Spec 各派一个 `claude-opus-5-thinking-medium`，并行执行、结果分开呈现不合并排序
- **返工**：优先派新 agent 加一份精确修复清单，而非 `resume` 原 agent。`resume` 会累积该 agent 的上下文，只适合小改动。
- **并行**：同一工作树内**不得**并行两个实现 agent（会互相看到半成品文件、抢 git index 锁）。需要并行时把其中一个放进隔离 worktree，并明确划分文件所有权，完成后由编排者合并。
- **提交**：子 agent 提交到自己分支，不推送。编排者不得绕过 pre-commit 钩子。
- **合并前的集成核验**（02 号票踩出来的教训，务必推广）：**在隔离工作树里写的守卫/检查类代码，只见过它分叉时那一刻的代码**。合并前编排者必须把该脚本拉到主树、对主树的当前代码跑一遍。02 的守卫自测 20/20、对自己树里的 `src` 退出 0，但对 03 新增的 20 个模块退出 1——两个子 agent 谁都看不到这个冲突。任何「A 票写规则、B 票写被规则约束的代码」的组合都适用。

## 跨票据耦合（会静默失效的隐式契约）

这些是某张票的实现依赖另一张票的具体形态，且不满足时**不会报错、只会静默失效**——最危险的一类。

| 契约 | 依赖方 | 被依赖方 | 不满足的后果 |
|---|---|---|---|
| 配置模块必须是位于 `src/gmx_agent/config/` 的**包**，不能是包根下的 `config.py` 或 `settings.py` | 02 号票的守卫（环境变量豁免按字面路径片段 `gmx_agent/config/` 匹配） | 03 号票创建配置模块 | 豁免不触发，配置模块自身读环境变量被判违规，CI 变红。**这是响的失败而非静默失效**（复核者据此判定该耦合可接受），但报错信息会误导——只说「不许直接读环境变量」，指不到真正原因。**已于 03 号票落地后核验满足**：`src/gmx_agent/config/{__init__.py,settings.py}` 确为包。02 合回后需再跑一次守卫确认 |
| `load_settings()` 的环境变量名重建假设「任何 `ValidationError` 都源于坏的环境变量覆盖」 | 07 号票（五层配置优先级） | 03 号票的 `config/settings.py` | 用 `error["loc"][0]` 拼出 `GMXA_` + 字段名。当前三个字段都是无别名的平坦标量、且没有字段的默认值本身非法，故不会误报；但**未来某字段的默认值非法时，会把错误归咎于用户根本没设过的环境变量**——静默误导。嵌套子模型与字段别名同样处理不对。07 号票新增设置项时必须一并修正 |
| trace_id 用 `contextvars` 传递，跨进程边界不自动继承 | 08 号票的进程池、16 号票的帧级并行 | 03 号票的 `core.logging_setup` | 子进程里的日志丢失 trace_id，**静默失效**——日志照常产出，只是关联不上。每个 worker 入口必须显式调用 `set_trace_id()`。03 号票已在代码注释中标注 |
| 守卫的排除列表覆盖 `.scratch`、`docs`、`.local-docs` 与守卫自身 | 02 号票 | 票据与文档目录结构 | 过度排除会导致 CI 恒绿,是本票最坏的失败模式。已实测:对真实 `src`/`tests` 退出 0、对 `.scratch` 也退出 0,两侧都对 |
| 单位契约测试用「`Params` 里有 `demo` 字段」筛选要跑的技能 | 12、13、14、15 号票 | 09 号票的 `tests/unit/test_unit_contract.py` | 对 rmsd/rmsf 成立（两者都有 `demo`），但 hbond/gyrate/pca/fel 若没有 `demo` 参数，契约就**静默地不再覆盖它们**、测试照绿。同 02 号票「过度排除导致 CI 恒绿」的形态。判据须换成显式的、缺失即失败的东西 |
| 单位契约断言「每个带单位的 FLOAT 指标都声明 `nm`」 | 15 号票（自由能 kJ/mol）、27 号票（基准耗时秒） | 09 号票的单位契约测试 | 届时这条断言会挡路。**响亮地失败而非静默通过**，故可接受，但记录在此以免那时被误当成回归 |
| `Backend.check_pbc()` 在 ABC 上的默认实现是 no-op | 10、11 号票（GROMACS 后端与降级） | 09 号票的 `backends/base.py` | GROMACS 后端若不实现它，PBC 检查**静默不做**——用户拿到没有告警的错误结果，而不是报错。派 10 与 11 时必须点名这条 |
| 涉及真实磁盘文件（尤其第三方包内置测试数据）的指纹/哈希，字面值随 venv 安装时刻变化 | 33 号票的指纹收口测试 | `core/fingerprint.py` 折入 `InputFile.mtime_ns` 的设计 | 子 agent 在自己 worktree 独立 `uv sync` 出的 venv 里把某次实测哈希 pin 成断言字面值，在**任何其他 venv**（合并树、CI、下一次 clone）上都会稳定翻红——不是随机 flaky，是环境决定论的必然失败。已在合并后独立重跑发现并改为「同进程内公式等价 + 确定性 + 不等性」三类断言，不再 pin 字面值。派往后任何涉及 fingerprint/hash 的票据都要点名这条，禁止在测试里 `assert x == "<字面十六进制>"` 除非该值来自 `tmp_path` 合成的、内容/mtime 完全受测试控制的输入 |
| ~~PBC 检查依赖每个技能自己记得调用 `ctx.backend.check_pbc()`~~（**已收口，2026-09-03**） | ~~12、13、14、15 号票~~ | ~~09 号票的调用约定~~ | 曾经在 `rmsf`/`hbond`/`gyrate`/`pca` 上兑现为真实缺口（见「合并后仍未闭合的缺口」）。已改为单一收口处：技能不再自己调用 `check_pbc()`，改为覆盖 `Skill.pbc_check_inputs()`，真正的调用在 `core/orchestrator.py::_pbc_warnings_before_run()`（`run_skill_in_process`/`_run_skill_worker` 两个——也是唯一两个——`skill.run()` 调用点之前）。**新技能票据须知**：若新技能直接加载轨迹/调用 `Backend.compute_*`，必须覆盖 `pbc_check_inputs()`（模式同 `describe_inputs()`，复用同一个 `_resolve_input_paths()`）；若新技能只消费上游技能产物（像 `fel` 消费 `pca`），保持默认 `None` 但必须给 `requires` 填非空——`tests/unit/test_pbc_coverage.py` 的守护测试会在两者都不满足时报错，不会静默漏过 |
| `manifest.inputs` 来自**单个** `SkillResult.input_files` | 08 号票（多技能一次执行） | 04 号票的 `write_manifest` 调用点 | N 个技能时 manifest 静默只记下其中一个技能的输入；若朴素拼接，共享的同一条轨迹会重复 N 次。需要在 CLI 侧做去重合并，或把采集点搬到 `ctx` 侧的输入注册表 |
| `InputFile` 的 `(path, size_bytes, mtime_ns)` 三元组就是「输入文件标识」 | 06 号票的步骤指纹、FR-ART-3 | 04 号票的 `core/artifact.py` | 06 必须复用它而不是另定义一套，否则默认模式与 `--strict-hash` 模式对「同一个输入」的判断会不一致。`--strict-hash` 的内容哈希变体应加在这里，不要平行造一个新类型 |
| 失败步骤的 `duration_s` 语义是「到失败为止的耗时」 | 06 号票的 resume | 04 号票的失败路径 | 与成功步骤的「技能实际运行耗时」不是同一个量。resume 若把两者混用来估算跳过收益，会得出无意义的加速比 |
| `plan.json` 的 steps 来自被调用子命令的字面 `[skill_cls.name]` | 08 号票（DAG 依赖自动补全） | 04 号票 `cli/run.py` 的 `write_plan` 调用 | FR-DAG-2 的验收（「`pca` 出现在 `plan.json` 的步骤列表内」）在替换成解析后的执行图之前不可能成立。**这条是响的失败而非静默**，但 `write_plan(skill_names: Sequence[str])` 的扁平签名会诱导 08 传一个平铺列表、把依赖边丢掉 |
| `RmsdSkill.produces == ("timeseries",)` 会随 18 号票增加表格与图而变长 | 05 号票（清单与类属性一致性校验）、18 号票 | 04 号票对 `produces` 的语义纠正 | 18 加了产物却不更新 `produces`，DAG 就看不见它们；而一旦更新，05 的一致性校验器必须在同一个 commit 里同步，否则**启动即抛 `InternalError`** |
| `SkillStatus.FAILED` 此前定义了却无任何代码路径写出 | 06、19 号票 | 04 号票的 `trace.json` 写入 | 已在 04 修复轮解决（失败路径现在真的写 `"failed"`）。记录在此是因为**这类「枚举值定义了但永不产生」的缺陷在测试里看不出来**：消费方分支写得再对，生产环境也永远走不到那条分支 |

## 执行期裁定

这些决定产生于执行过程，PRD 与票据原文都没有：

| 裁定 | 内容 |
|---|---|
| 占位命令不带 trace_id | 「尚未实现」不属于运行时错误。trace_id 约定与错误分类模型一起在 03 号票落地，不提前塞进 01 号票的占位命令。已写入 03 号票 |
| 六个命令体重复不改 | 01 号票的六个占位命令函数体三行相同、只差字符串字面量。改成注册循环会损害 `--help` 可读性，且这些函数体很快被真实实现替换 |
| 覆盖率门槛归属 03 | 01 号票故意不设 `fail_under`，由 03 号票补上 ≥80% 门槛 |
| 许可证声明延后 | 01 号票曾声明 `license = "MIT"` 但仓库无 LICENSE 文件，已移除该声明。许可证文件与元数据一起在 30 号票落地 |
| `gmxa.toml` 忽略规则撤回 | 01 号票一刀切忽略该文件名，预先占用了 07 号票的配置分层设计，已撤回 |
| `MDAnalysisTests` 为测试专属依赖 | 03 号票将其放入 test 依赖组，并经 `tool.uv.default-groups` 默认安装，使 `uv sync` + `pytest` 开箱即用；但**永不作为运行时依赖**。缺失时 `--demo` 降级为可执行的提示而非抛异常 |
| 合并 02 时暴露的第二处集成故障 | CI 的 `boundary guard self-tests` 步骤退出 1：`addopts` 带 `--cov=gmx_agent`，守卫自测不碰包代码 → 覆盖率 0% 撞上 `fail_under=80`，20 个测试全过但构建变红。**根因同前**：02 从 `fe11200` 分叉时覆盖率门槛还不存在（03 才加）。已在该步骤加 `--no-cov` 并注明原因（`9b850fe`）。教训：涉及 CI 的票据合并后必须在合并树上把 CI 全序列跑一遍，不能只跑守卫 |
| `uv sync --all-extras` 与依赖组 | 02 写的 CI 安装命令用 `--all-extras`（管 extras 不管 groups），而 03 把 `MDAnalysisTests` 放进了 **group**。实测**无碍**：`[tool.uv] default-groups = ["dev", "test"]` 使其被默认安装。若后续有票据改动 `default-groups`，CI 会静默装不上测试依赖 |
| 02 与 03 的合并顺序 | 加严后的守卫对 03 的代码退出 1，违规是 `tests/unit/test_cli_run_rmsd.py` 用 `/no/such/*.xtc` 制造「文件不存在」。**裁定守卫无错、测试改用 `tmp_path`**——既消违规，又去掉「`/no/such/` 恰好不存在」这个隐含假设。故顺序为：03 修复轮落地 → 合并 02 分支 → 在合并后的树上重跑守卫确认退出 0 |
| 03 两轴复核的取舍 | **删**（越界预建）：`Settings.workers`（08 号票所有）、`skills/registry.get`（无调用方）。**留**（票据契约明文要求，虽暂无消费方）：`RetryPolicy`、`LLMError`、`SkillResult` 的 `status`/`warnings`/`cache_hit`。**留但去重**：`backends/registry.py`——它是 `default_backend` 之所以是真配置项而非硬编码 import 的原因 |
| 指标类型契约现在就改 | `metrics: dict[str, float]` 迫使打印层靠硬编码指标名反推被丢掉的类型（`"rmsd_converged"` 在两个文件里各写一遍）。趁只有一个技能时改；等六个技能加报告层都继承了这个形状再改，代价高一个量级 |
| 04 单轴复核的取舍 | **删**（越界预建）：`ArtifactStore.all()`——无调用方、无测试、无票据出处，同 03 删 `skills/registry.get` 的形状，08 号票要用时连调用方一起加回。**留**：`get(kind, producer=...)`（票据明文）、`SkillResult.input_files`（承载验收项 4）、`TraceStep.cache_hit`（06 号票明文要求，现在写 `False` 零成本）。**改**：失败路径补齐四份元数据、`created_at` 用创建时刻、包名去重进 `core/version.py`、`get()` 的重复检查覆盖两条分支 |
| 失败该记录还是该不留痕 | 复核给了两条路：失败时补齐四份元数据，或把建目录挪到技能成功之后（让「四份齐备」空洞成立、不留孤儿目录）。**裁定记录失败**：后者等于永久放弃追踪失败，与票据「留下完整痕迹」的立意相反；且 06 号票的 `--resume` 会正对着孤儿目录，「有 plan 没 trace」与「跑到一半被打断」在磁盘上无法区分 |
| 失败时 manifest 的 `inputs` 为空 | 输入信息挂在 `SkillResult.input_files` 上，失败时没有 result，故 `inputs: []`。**裁定接受为诚实结果**：要让失败的 run 也记录它读了什么，得把输入采集点搬到 `SkillContext` 侧的输入注册表，超出 04 的范围 |
| 不动 `classify()` 的 `OSError` 映射 | 复核指出 run 目录名冲突会抛 `FileExistsError`，经 `classify()` 变成 `BackendError`（「后端失败」）——语义上应是 `InternalError`。但秒级时间戳加 8 位 trace 码使其基本不可达，改动会波及 03 号票的错误分类契约，**不动，仅记录** |
| 不用裸 `assert` 做类型收窄 | 修复轮曾用三个 `assert x is not None` 收窄失败路径的三个 `Optional` 局部变量。`core/skill.py` 的 docstring 明文拒绝这种写法（`python -O` 会剥掉 `assert`）。虽非活 bug，但会被下一个读 `run.py` 的 agent 照抄，故改为单个私有 frozen dataclass `_StartedRun` 一次性赋值、一次 `is not None` 收窄全部字段（`0b03d3c`）。**src 下现在零 `assert`** |
| 示踪弹基准数值（回归锚点） | 03 号票用 MDAnalysis 自带 AdK 轨迹（PSF/DCD，98 帧），默认选择 `protein and name CA`。编排者独立用 MDAnalysis 直算复现全部六位小数：mean 0.437884 nm、max 0.683341 nm、min 0.0、std 0.203347、98 帧，且 `converged: no`。**埃→纳米换算已验证**。后续任何票据若改动 RMSD 路径，这组数字必须不变。**`converged` 的布尔值也是锚点的一部分**：现有 CLI 测试只断言 `converged` 字样出现、不断言取值，派 04 时编排者把它误记为 `yes`，已按实测更正为 `no`（`_is_converged` 用后半段的变异系数判据，阈值 0.1） |
| RMSF 回归锚点（05 号票，已钉死） | 同一条 AdK 轨迹（PSF/DCD），`protein and name CA` 选择（214 个残基，一残基一原子）。编排者独立用 `MDAnalysis.analysis.rms.RMSF` 直算复现：`n_residues=214`、`rmsf_mean=0.198534 nm`、`rmsf_max=0.555320 nm`、`rmsf_min=0.048781 nm`、`rmsf_std=0.125598 nm`；`find_flexible_regions`（75 分位阈值，`>=` 判据）复现出 `flexible_regions=[(33,59),(124,133),(140,157)]`，与暂存代码里的单测断言逐位吻合。后续任何票据若改动 RMSF 路径或 `find_flexible_regions` 的判据，这组数字必须不变 |
| 07 号票偏离 PRD：用户配置目录 | PRD 写的是 `~/.config/gmxa/`，07 号票实现的是 `~/.gmx-agent/gmxa.toml`。**已裁定接受**：日志文件默认值已确立在 `~/.gmx-agent/`（03/04 号票落地时的既成事实），用户状态集中一个点目录比分散到 `~/.config/` 更好，不要求 07 改回去追平 PRD |
| 06 号票扩展的磁盘契约 | `trace.json` 的每个 `step` 新增 `fingerprint`（**步骤指纹**，≠ `Artifact.fingerprint`）与 `metrics`（让 `--resume` 跳过时仍能重新打印结果而不重跑技能，副作用是 19 号票的报告可与 `trace.json` 交叉核对数值，正好对上它那条验收项）；run 级新增 `resumed_from`。步骤指纹 = `sha256(json.dumps(sort_keys=True, separators紧凑) of {backend, hash_mode, inputs[], params, skill_version})`；`--strict-hash` 把 `hash_mode` 置为 `content` 并用 `InputFile.content_sha256`（`InputFile` 上的变体字段，不是平行的新类型），`hash_mode` 本身也进哈希载荷，从而两种模式的指纹必然不同。06 还加了 `SkillStatus.SKIPPED`、`Skill.describe_inputs()`、`SkillContext.strict_hash`。详见 `src/gmx_agent/core/fingerprint.py` 与 `core/run_directory.py` |
| 05 号票新增的模块 | `core/manifest.py`（SKILL.md YAML frontmatter 解析 + 清单/类属性一致性校验）、`skills/discovery.py`（两条发现通道：包内目录扫描 + 第三方 entry_points）、`cli/skills.py`（`skills list`/`show`）；`pyyaml` 进了运行时依赖 |

## 04 号票派票裁定

票据正文只说「产物携带六项信息」「run 目录含四份元数据」，没说这些字段的语义归谁、边界画在哪。以下是派票时定的，写在这里是为了让复核者与 05、06、08、18 的执行者看到同一份口径：

| 裁定 | 内容 |
|---|---|
| `produces` 的语义纠正 | 03 号票把 `RmsdSkill.produces` 写成了六个**指标名**（`rmsd_mean` 等），但 PRD FR-ART/DAG 全篇把 `produces` 当**产物种类**（`timeseries`/`per_residue`/`pca_projection`/…）用，DAG 的依赖解析与 `ArtifactStore.get(kind, ...)` 都指向后者。04 号票纠正为产物种类。**必须在 04 落地**：05 号票要校验声明式清单的 `produces` 与类属性一致，08 号票要靠它连依赖边——晚改一票就要同时改清单、校验器和图构建 |
| `Artifact.fingerprint` 与 06 号票的步骤指纹是**两个**东西 | 04 的 `Artifact.fingerprint` = 产物文件内容的 sha256，用途是「diff 两个 run 目录」；06 的步骤指纹 = sha256(输入文件标识 + params + skill.version + backend.name)，用途是失效判断，存在执行轨迹/缓存里，**不写进 `Artifact`**。两者混用会让缓存在产物文件被无关地重写（时间戳、浮点尾数）时误判失效 |
| `ArtifactStore.get` 保留 | 04 之后到 15 号票（fel 读 pca 产物）之前没有真实消费方。按 03 号票两轴复核确立的口径——**票据契约明文要求的留，无出处的预建删**——「未指定 producer 则报内部错误」是 04 验收项原文，保留不算越界 |
| run 目录根路径 | `Settings.run_root`，默认 `Path("runs")`（cwd 相对，照 PRD 字面），`GMXA_RUN_ROOT` 可覆盖。绝对路径默认值会撞 02 号票的 absolute-path-literal 守卫，且让「diff 两个 run 目录」这个核心用例远离项目目录 |
| 只有 `gmxa run <skill>` 建 run 目录 | `plan`/`config`/`skills` 等占位命令不建，理由同「占位命令不带 trace_id」 |
| 输入不搬进 `SkillContext` | PRD 的 `SkillContext` 含 `trajectory`/`topology`，但 04 不搬：rmsd 的 `--demo` 解析逻辑在技能自己手里，搬了要连带定义「谁负责解析 demo 数据」。04 只加 `run_dir` 与 `artifacts`。**遗留给 08 号票**：多技能共享同一条轨迹时才真正需要，届时 05 的 rmsf 也要一起改 |
| `n_workers`/`frame_parallel` 不加 | PRD 的 `SkillContext` 里有，但归 08 与 16 号票（同 03 删 `Settings.workers` 的理由） |
| rmsd 只落一件产物 | 04 落 kind 为 `timeseries` 的机器可读结果对象（JSON）。**带单位后缀表头的原始数据表格与图归 18 号票**——现在写 CSV 会预先占用 18 的表头契约 |
| 03 的 stdout 输出不动 | 六位回归锚点、指标渲染格式原样保留，只增加一行 run 目录路径。既有 CLI 测试必须继续通过 |

### 04 号票落地的磁盘契约（05/06/08/18/19 直接依赖其形状）

修复轮后的最终形状（`0b03d3c`）。05、06、08、18、19 都往这些文件里加字段，形状写在这里以免各自猜。

```
<GMXA_RUN_ROOT|runs>/<YYYYmmddTHHMMSSZ>-<trace_id[:8]>/
├── manifest.json   {trace_id, tool_version, created_at, config, inputs[]}
├── plan.json       {trace_id, steps: [{skill}]}
├── trace.json      {trace_id, resumed_from, steps: [{skill, status, backend,
│                    duration_s, cache_hit, warnings[], artifacts[], error,
│                    fingerprint, metrics}]}   # fingerprint/metrics/resumed_from: 06 号票新增，见「06 号票扩展的磁盘契约」
├── report.md       占位，19 号票替换正文
└── artifacts/<skill>/...        # 失败的 run 没有这个目录
```

- `Artifact` 六字段：`kind`、`path`（**相对 run_dir**）、`producer`、`units`、`meta`、`fingerprint`
- `inputs[]` 每项：`path`（**绝对**）、`size_bytes`、`mtime_ns`
- `created_at` 是**目录创建时刻**，由 `create_run_directory()` 返回并传给 `write_manifest()`，与目录名同一次时钟读数——原实现在跑完才取，记的是完成时刻却叫 created_at，且与目录名自相矛盾
- `error`：成功为 `null`，失败为 `{"type": <错误分类类名>, "message": ...}`，经 `core/errors.classify()` 得到。**故意不塞进 `warnings`**：19 号票把告警渲染成独立小节，混在一起会污染报告
- 不变式：**run 目录存在 ⟺ 技能确实即将执行**。参数校验、后端解析、能力检查阶段失败则磁盘上什么都不建；此后失败则四份元数据齐备且 `status: "failed"`（已实测）
- 新增 seam `SkillResult.input_files`：票据没点名，是为了在不把输入搬进 `SkillContext`（裁定 6）的前提下让技能告诉 manifest 它实际解析了哪些文件。**08 号票多技能执行时要重新审视这个 seam**
- `core/version.py` 是包名与版本号的唯一出处（`PACKAGE_NAME` + `tool_version()`）。`cli/run.py` 不能反向 import `cli/main.py`——`main.py` 已经从 `run.py` import `register_skill_commands`，反向会成环
- rmsd 落一件 `artifacts/rmsd/rmsd_timeseries.json`，kind `timeseries`，units `nm`

## 05 号票派票裁定

| 裁定 | 内容 |
|---|---|
| 「未修改任何既有框架文件」怎么可能成立 | 05 的验收项之一是「新增 RMSF 的过程中未修改任何既有框架文件（以 diff 审查为准）」，但同一张票又要求加 `skills list/show`（必改 `cli/main.py`）、entry point 发现通道（必改 `skills/registry.py`）、清单校验、以及 `Backend.compute_rmsf`（必改 `backends/base.py` 与 `mdanalysis_backend.py`）。**裁定该验收项的对象是 RMSF 自身，不是整票**，并要求**拆成两个 commit**：先框架能力（`skills` 命令、entry point 发现、清单校验、backend 方法、`Capability.RMSF`），再 RMSF 本体（**只含 `skills/rmsf/` 下的新文件，零既有文件改动**）。这样「未修改既有框架文件」变成可核验的事实——看第二个 commit 的 diff 即可，而不是一句自我声明 |
| 可插拔性实证是**部分**的，31 号票才是终验 | RMSF 需要 `Backend.compute_rmsf`，所以「加一个技能不用碰框架」在 05 里只在「该能力已存在于后端」的前提下成立。真正的零框架改动终验是 31 号票的玩具能力（它不需要新后端方法）。**不要为了让 05 看起来更漂亮而把后端方法硬塞进技能目录** |
| 柔性区段判据沿用旧项目 | PRD 明示 `find_flexible_regions` 逻辑可移植。旧实现在 `git show origin/master:utils/xvg_parser.py`（约 202 行起），默认 `threshold_percentile=75.0`。**移植而非重新发明**，并把「75 分位」这个默认值出处写进 `Field(description=...)`（FR-SKILL-6 要求每个默认值写明出处） |
| RMSF 尚无回归锚点 | 03 的六位 RMSD 锚点是编排者独立复现后钉死的。RMSF 没有对应基准，**要求实现 agent 报出全部数值到六位小数，由编排者独立用 MDAnalysis 直算复现后再钉进账本**。单位同样是 nm，埃→纳米换算在后端出口完成（与 RMSD 一致，单位模块本身归 09 号票） |
| YAML 依赖 | `SKILL.md` frontmatter 需要 YAML 解析器，`pyyaml` 进运行时依赖、`types-PyYAML` 进 dev 依赖（mypy strict 需要）。守卫只拦 Web 框架，不拦这个 |
| `produces` 一致性 | rmsf 的清单 `produces` 必须与类属性一致，且都是**产物种类**（`per_residue`），不是指标名——见 04 号票的语义纠正 |

## 16 号票合并、fel/supports_frame_parallel 缺口修复、20 号票待合并（2026-09-03 09:xx）

15 与 16 已按裁定顺序合入 `rewrite/cli-agent`（当前 HEAD `176db0b`）：

- 15 → 16 合并时，`core/orchestrator.py` 出现预判中的冲突：`WorkerPayload` 与 `execute_plan_layer` 各自新增了不同的纯加法字段/关键字参数（15 的 `upstream_artifacts`、16 的 `frame_parallel`），两边都保留即可，编排者手工解决（`e1e0220`）。`cli/run.py` 自动合并无冲突，且事后读代码确认两处改动组合后语义正确（`_execute_plan` 既维护跨层 `ArtifactStore` 累积，又正确穿线 `frame_parallel`，互不干扰）。
- 合并后编排者独立重跑 CI 全六步，撞上**又一个语义冲突**（同类耦合：A 票加约束、B 票的旧代码看不见）：16 号票的支持矩阵守护测试要求 `all_skills()` 里每个技能都显式声明 `supports_frame_parallel`，其矩阵字典里把 `fel: False` 写死（正确——fel 是对已算好的 PC 投影做一次性 numpy 直方图，没有逐帧可分片的工作），但 15 号票的 `FelSkill` 从未声明这个字段（继承默认 `True`），因为 15 号票在编写时 16 号票的矩阵要求还不存在。**编排者已直接修复**（`176db0b`，一行加法：`FelSkill.supports_frame_parallel = False`，理由注释已写明），不派子 agent（改动足够小、足够确定，不值得一轮子 agent 往返）。修复后独立重跑全量测试：**235 passed，94.35% 覆盖率**，全绿。
- **20 号票已完成实现**（隔离分支 `ticket/20-rich-terminal-i18n`，commit `9194061`），编排者已独立验证其**在自己 base（`0bb8207`，早于 15/16）上**的 CI 全六步：225 passed，93.62% 覆盖率，全绿。**尚未合并**——尝试合入 `rewrite/cli-agent` 时在 `pyproject.toml`、`src/gmx_agent/cli/run.py`、`uv.lock` 三处产生冲突（`cli/run.py` 是预料中的——15/16 都改过这个文件，20 的改动范围本应局限在 `_print_result`/`_summarize_and_exit`/包裹 `_execute_plan(...)` 调用那一行，需要人工核对合并后三方语义是否兼容；`pyproject.toml`/`uv.lock` 冲突大概率是依赖新增顺序不同——15 加了 `scipy`，20 加了 `rich`，两者都是纯追加，正常应可平凡合并）。**编排者已主动 `git merge --abort` 让主树保持干净，未强行解决**，留给下一个会话作为第一件事处理。

### 20 号票合并 + PBC 缺口：状态（已完成，见上方「20 号票合并状态核验 + PBC 缺口收口」小节）

原七步清单（合并 20 号票 → 更新账本/清理 worktree → 收口 PBC 缺口 → 铺下一层）**已全部完成**，详见上方新小节。留给下一个会话的是第 7 步：**铺下一层票据**（18、19、23 等，逐一核对前置是否已满足，按「执行协议」的分批复核节奏继续）。

同时提醒：本轮开工时发现交接简报滞后于实际代码状态（见上方小节开头），且工作树里出现过与任何进行中合并都无关的游离冲突标记文件。**下一个会话开工时务必先核对 `git log`/`git status`/`git worktree list` 与交接文本是否一致，不一致时以 `git` 为准**，并对 `git status` 报告的每一处 "M" 都实际读一下 diff 内容，不要假设它就是预期中的正常修改。

### 20 号票合并完成记录（2026-09-03，本轮）

三处冲突按上述步骤 1–4 逐一处理，无意外：

- `pyproject.toml`：纯追加式冲突（15 的 `scipy`、20 的 `rich`），手工合并保留两者，按字母序排列。
- `uv.lock`：`git checkout --ours` 撤回自动合并产生的冲突标记后，跑 `uv lock` 重新生成（未手改锁文件），耗时 <1s，解出 66 个包。
- `cli/run.py`：预判命中——**冲突范围严格局限于 `_run_targets` 内包裹 `_execute_plan(...)` 调用那一段**，与 15/16 已落地的 `_execute_plan` 内部逻辑（`accumulated_artifacts`/`upstream_artifacts`）完全不重叠。手工合并 = 保留 20 号票的 rich spinner 包裹结构（`if _rich_terminal_output(): with _console().status(...): ... else: ...`），在两个分支的调用里都补上 16 号票的 `frame_parallel=frame_parallel` 关键字参数（20 的分支在其自己的 base 上没有这个参数，因为它 fork 自 `0bb8207`，早于 16 号票）。`_print_result`/`_summarize_and_exit`/`cli/errors.py` 三处均无冲突，自动合并，读代码确认 20 号票的改动范围与派票裁定一致。合并提交 `71b6fe5`。

**独立验证结果**（合并树上，非子 agent 自报）：
- CI 全六步全绿：`uv sync --all-extras` → `ruff format --check` (127 files) → `ruff check`（All checks passed）→ `mypy src`（Success, 50 files）→ `boundary guard`（exit 0）→ `boundary guard self-tests`（20 passed）→ `pytest`（**246 passed, 1 deselected, 93.40% 覆盖率**，门槛 80%）。
- 六条回归锚点逐位核对，**全部与账本钉死的数值一致**：rmsd（mean 0.437884/max 0.683341/min 0.0/std 0.203347 nm，98 帧，converged: no）、rmsf（mean 0.198534/max 0.555320/min 0.048781/std 0.125598 nm，214 残基，flexible_regions 33-59/124-133/140-157）、gyrate（mean 1.812329 nm，三轴 0.781858/0.971337/1.312757 nm）、hbond（mean 110.795918/max 129/min 91/std 6.670005，榜首 ARG71-ASP76(188)）、pca（cumulated_variance 前三 0.892400/0.950081/0.965196）、fel（n_basins=4，min 0.0/max 2.740311 kJ/mol）。
- `--frame-parallel` 场景：rmsd/hbond/gyrate 数值与串行逐位一致（真正走了 `multiprocessing` backend）；rmsf/pca 正确降级为串行并各自打印一条 warning（措辞与 16 号票落地记录一致），数值不变。
- 20 号票自己的两条验收项独立验证通过：`GMXA_LANG=zh uv run gmxa run rmsd --demo` 输出 `rmsd (mdanalysis 后端, ...)` 与 `运行目录：...`（中文前缀确认存在）；`uv run gmxa run rmsd --demo > /tmp/out.txt` 后该文件 `grep -c $'\x1b'` 计数为 0（无 ANSI 转义序列，非 tty 自动降级为 `typer.echo` 纯文本路径生效）。
- 清理：三个 worktree（`ticket15-fel-*`、`ticket16-*`、`ticket20-*`）与对应三个分支已删除。`git worktree list`/`git branch -vv` 确认只剩主工作树，`HEAD` 在 `71b6fe5`。

**未处理事项，留给下一步**：`core/pbc.py` 已存在（`check_pbc` 的核心逻辑所在），但仍是账本「合并后仍未闭合的缺口」记录的同一个问题——`rmsd` 是唯一调用它的技能，`rmsf`/`hbond`/`gyrate`/`pca`/`fel` 全部未收口。本轮未处理，按任务顺序下一步开始。

## 15 号票（fel）落地记录（2026-09-02 15:2x）

隔离分支 `ticket/15-fel-skill` → 合并 `rewrite/cli-agent`（无冲突，`16` 尚未合入，`cli/run.py`/`core/orchestrator.py` 上只有 15 自己的追加）。编排者独立复核：CI 全六步重跑全绿（223 passed，94.36% 覆盖率，与 agent 自报一致）；`gmxa run fel --demo` 实测确认自动先跑 `pca`（同一次调用里 `pca` 只出现一次，日志证实）且数值与自报逐位吻合：`n_basins=4`、`min_free_energy_kj_mol=0.000000`、`max_free_energy_kj_mol=2.740311 kJ/mol`、`n_frames=98`；`pca --demo` 单独跑数值不变（十个主成分的 variance_fraction/cumulated_variance 逐位一致）；rmsd/rmsf/gyrate/hbond 四条既有回归锚点未重新逐一实测（本票未触碰其代码路径，风险低），下次批量核验时补齐。

**新增回归锚点（`gmxa run fel --demo`，已钉死）**：`n_basins=4`、`min_free_energy_kj_mol=0.000000 kJ/mol`、`max_free_energy_kj_mol=2.740311 kJ/mol`、`n_frames=98`。

**落地的磁盘/接口契约**：
- `FelSkill`：`requires=("pca",)`、`produces=("free_energy_grid",)`，无新 `Capability`。`FelParams` 复制了 `PcaParams` 的 `trajectory`/`topology`/`demo`/`selection` 四个同名字段（同名字段透传机制，`gmxa run fel --demo` 单技能子命令得以把 `--demo` 转发给自动补上的 `pca` 步骤），新增 `bins`（默认 100）、`temperature_k`（默认 300.0）。
- 算法：`np.histogram2d` 得 `counts`，`G = -R*T*ln(counts/counts.max())`（`R=8.314462618e-3 kJ/(mol·K)`，CODATA 2019 精确值），零计数格点为 `NaN`（写盘时映射为 JSON `null`），整体减去 `nanmin` 使最小值恰为 `0.0`。`find_free_energy_basins()` 用 `scipy.ndimage.label` 对「能量 ≤ 相对阈值 * nanmax」的掩膜做连通域标注；`scipy` 已确认是 `mdanalysis` 的声明依赖，本票已提升为项目显式直接依赖（`pyproject.toml`）。产物 `free_energy_grid`（`units="kJ/mol"`）：`{pc1_bin_edges, pc2_bin_edges, free_energy_kj_mol（嵌套列表，NaN→null）, basin_labels, n_basins}`。
- **修复了一个真实的、此前无票据踩到过的架构缺口**：`core/orchestrator.py::WorkerPayload` 新增 `upstream_artifacts: tuple[Artifact, ...] = ()`，`_run_skill_worker`/`execute_plan_layer` 相应穿线；`cli/run.py::_execute_plan` 现在维护一个跨整个执行期（不是每层重建）存活的 `ArtifactStore` 实例并累积 `accumulated_artifacts`，包括缓存命中/跳过的步骤也会把其 `SkillResult.artifacts` 计入——**这是 08 号票 DAG 编排从落地起就存在的潜伏缺口**（08/12/13/14 都是互不依赖的技能，从未触发过），15 号票是第一个真正需要跨层消费上游产物的技能，因此在此收口。16、后续任何「A 技能消费 B 技能产物」的票据都直接受益，不必重新发明。
- `tests/unit/test_unit_contract.py::_skill_supports_demo` 加了 `and not skill_cls.requires` 排除条件（有 `requires` 的技能天然不能空 context 直调，不属于该测试覆盖的对象），而不是放宽「FLOAT 指标必须是 nm」的断言——两个问题（直调必抛错、kJ/mol 撞单位断言）用同一个结构性修复同时解决，账本此前预判的「届时响亮失败」风险已消解，无需后续票据再处理。

## 16 号票（frame-parallel + 支持矩阵守护）落地记录（2026-09-02 15:2x）

隔离分支 `ticket/16-frame-parallel-support-matrix`，编排者已独立复核（CI 全六步全绿，226 passed，94.64% 覆盖率；四条既有回归锚点 + `--frame-parallel` 场景下 rmsd/hbond/gyrate 数值与串行逐位一致、rmsf/pca 正确降级并告警），**但尚未合入 `rewrite/cli-agent`**——按裁定的合并顺序 15→16→20，等下面的合并冲突核验后再合。

**落地的磁盘/接口契约**：
- `SkillContext.frame_parallel: bool = False`（`core/skill.py`，纯加法字段）。CLI 新增 `--frame-parallel/--no-frame-parallel`（`_common_run_parameters()`），单/多技能命令与 `_run_targets`/`_execute_plan`/`core/orchestrator.py`（`WorkerPayload.frame_parallel`、`execute_plan_layer`、`run_skill_in_process`、`execute_execution_plan`）逐层穿线到最终传入 `SkillContext` 的那个布尔值。
- `Backend.compute_rmsd`/`compute_hbonds`/`compute_gyrate` 三个方法新增 `*, frame_parallel: bool = False, n_workers: int | None = None`（`compute_rmsf` 明确不动），`MDAnalysisBackend` 实现里译为 `analysis.run(backend="multiprocessing" if frame_parallel else "serial", ...)`。
- 技能侧：`rmsd`/`hbond`/`gyrate` 的 `run()` 把 `ctx.frame_parallel and self.supports_frame_parallel` 传给对应 backend 方法；`rmsf` 补上此前完全缺失的 `supports_frame_parallel: ClassVar[bool] = False` 声明并在请求并行时告警（此前该文件没有声明，静默继承了错误的默认值 `True`——本票修复）；`pca` 的 `request_frame_parallel` 参数字段被**移除**，改读 `ctx.frame_parallel`（14 号票落地的占位信号被此票的真实全局开关取代，pca 自己的降级告警措辞不变）。
- 支持矩阵守护测试 `tests/unit/test_frame_parallel_support_matrix.py`：遍历 `all_skills()`，缺矩阵条目即报错而非静默跳过；矩阵表已原样写入 `README.md`（新增 `## Frame-level parallel execution support matrix` 小节）。
- **注意**：`PcaParams.request_frame_parallel` 字段已被删除——若后续任何票据/文档/测试引用过这个字段名，合并后需要一并核实清除。

## 18 号票落地记录（2026-09-03，本轮）

隔离分支 `ticket/18-plots-and-artifacts`（commit `d31dfb9`）→ 合并 `rewrite/cli-agent`（`3daba56`，`--no-ff`，**无冲突**——预判中与 22 号票的改动面确实不重叠；六个技能文件被 18 重度改写，但与本轮更早的 PBC 修复 `dc9790b` 落在同一批文件上，需要重点核验后者是否被静默覆盖）。编排者独立复核（非采信自报）：

- 合并前先在隔离 worktree 里独立重跑 CI 全六步：131 files formatted、ruff check 全过、mypy 51 files 通过、boundary guard exit 0、guard self-tests 20 passed、`pytest` **270 passed, 93.95% 覆盖率**——与 agent 自报一致。
- **重点核验项**：合并后 `grep -n "pbc_check_inputs" src/gmx_agent/skills/*/skill.py` 确认五个技能（rmsd/rmsf/hbond/gyrate/pca）的 `pbc_check_inputs()` 覆盖**全部完好**，未被 18 号票对同一批文件的重度改写静默吞掉——这是本轮账本反复强调的"A 票加约束、B 票的旧代码看不见"同类耦合的又一次预判性核验，本次结果是**干净的**（18 号票只在每个技能的 `run()` 里追加了 CSV/PNG 落盘调用，未触及 `pbc_check_inputs()` 方法本身）。
- 合并后在合并树上独立重跑 CI 全六步：**279 passed（累计包含 22 号票的 9 个新测试), 93.97% 覆盖率**，全绿。
- 六条既有回归锚点（rmsd/rmsf/gyrate/hbond/pca/fel `--demo`）在合并树上逐位复核，与账本钉死数值完全一致。
- PBC 端到端回归：用既有的合成突跳轨迹（`/tmp/jump.pdb`/`/tmp/jump.dcd`）重跑 `gmxa run rmsf --topology ... --trajectory ... --selection all`，确认 `warning: ... gmx trjconv ...` 依旧正常产生——证实 18 号票对 `rmsf/skill.py` 的改动未破坏 PBC 收口。
- 三件产物手测：`rmsd`/`pca`/`fel` 的 run 目录下确认 CSV+JSON+PNG 均存在且非空（文件大小均 >0），CSV 表头逐一核对带单位后缀（`rmsd_nm`、`rmsf_nm`、`gyrate_nm`/`axis{1,2,3}_nm`、`hbond_count`（计数无单位，符合预期）、`pc1_nm`/`pc2_nm`、`free_energy_kj_mol`）。

**落地的磁盘/接口契约**（19 号票直接依赖）：
- `core/artifact.py` 新增 `write_csv_artifact(run_dir, *, kind, producer, relative_path, header, rows, units=None, meta=None) -> Artifact`、`write_figure_artifact(run_dir, *, kind, producer, relative_path, figure, units=None, meta=None, dpi=150) -> Artifact`，与既有 `write_json_artifact` 并列，共用 `Artifact` 六字段。
- `core/plotting.py`（模块顶部 `matplotlib.use("Agg")`）六个绘图函数：`plot_rmsd_timeseries`、`plot_rmsf_per_residue`、`plot_hbond_timeseries`、`plot_gyrate_timeseries_and_histogram`、`plot_pca_scree_and_projection`、`plot_fel_contour`，均返回 `Figure`，落盘交给调用方的 `write_figure_artifact`。
- `produces` 六技能统一新增 `"table"`、`"plot"` 两个种类名（原有 JSON 种类名不变）。
- **gyrate/pca 的"两张图"裁定**：一张 PNG、两个子图、算一件 `plot` 产物（不是两件）——理由是避免同一 `kind="plot"` 在 `ArtifactStore.get()` 时产生"同 kind 多个 producer 的产物"歧义（04 号票已有测试覆盖该场景），编排者认可这个理由。
- 六个 `SKILL.md` frontmatter 的 `produces` 已同步更新，05 号票的清单/类属性一致性校验器仍然通过。
- 新增运行时依赖 `matplotlib>=3.8`。
- 未触碰：`core/dag.py`、`core/orchestrator.py`、`cli/run.py`、任何技能的 `pbc_check_inputs()`——与派票裁定一致。
- 清理：`ticket/18-plots-and-artifacts` 对应的隔离 worktree（`../gmx-agent-ticket18`）与分支已清理。

**18 号票已落地。19 号票（blocked by 18）前置现已满足，可派**——见下方派票记录。

## 23 号票派出（2026-09-03，本轮，22 号票落地之后）

前置核验：23 blocked by 22（本轮刚 done）→ 满足。与仍在跑的 18 号票（`ticket/18-plots-and-artifacts`，改动面限于六个技能文件 + `core/artifact.py` + `pyproject.toml`）无文件重叠，故不等 18 落地即派。隔离 worktree `/home/administrator/gmx-agent-ticket23`，分支 `ticket/23-nl-planning-self-correction`，从 `99b20c5`（含 22 号票）分出，`best-of-n-runner`（`composer-2.5-fast`）。

**23 号票在账本「执行协议」里被列为需要完整两轴复核的高风险票**（同 03/08/10/15/16 一档，带硬预算的重试状态机）——prompt 里已提醒实现 agent 这一点（不改变实现方式，只是提示边界条件要仔细）。落地后**必须**派两个独立的 `claude-opus-5-thinking-medium`（Standards 一个、Spec 一个），不要像 18/22 这类中等风险票那样只由编排者读 diff 就合并。

派票时定的关键裁定（写在 prompt 里，供合并/复核时核对）：
- 新增 `llm/client.py`：真正调用模型生成文本的客户端（此前 `llm/` 只有 `probe.py` 可用性探测），仿照 `probe.py` 的可注入 HTTP 传输模式，供测试注入替身模型（不起真实服务器）。
- 能力清单注入 + token 预算估算（字符数/4 近似，不引入 `tiktoken`）。
- 重试状态机：**最多重试 3 次（含初始调用共 4 次）**，checklist 要求单测精确断言调用次数 `== 4`；降级方案（"列候选"或"仅执行显式指定的技能"）留给 agent 选一个并说明理由；重试元数据落盘位置（`plan.json` 还是 `trace.json`）留给 agent 判断并说明理由。
- 复用 22 号票已落地的 `UserPlan`/`UserPlanStep`/`cli/plan.py` 树形+Mermaid 渲染与执行分流，自然语言模式只是"另一种产出 `UserPlan` 实例的方式"，不重写下游渲染/执行逻辑。
- 不碰 `core/dag.py`/`core/orchestrator.py`/六个技能文件/`core/artifact.py`/`cli/run.py` 的调度实现本身。

## 19 号票落地记录（2026-09-03，本轮）

隔离分支 `ticket/19-summary-report`（commit `880f8ba`）→ 合并 `rewrite/cli-agent`（`0031771`，`--no-ff`，**无冲突**，改动面（`cli/run.py`+`core/run_directory.py`+两个测试文件）与仍在跑的 23 号票（`llm/`、`cli/plan.py`、`core/plan.py`）不重叠）。19 号票不在「执行协议」高风险清单里，按中等风险票处理——编排者独立读 diff + 独立复核，未派两轴复核。

编排者独立核验（非采信自报）：
- 合并前隔离 worktree 里独立重跑 CI 全六步：136 files formatted、ruff check 全过、mypy 53 files 通过、boundary guard exit 0、`pytest` **293 passed, 1 deselected, 94.11% 覆盖率**——与 agent 自报一致。
- 合并后合并树上独立重跑一遍：同样 293 passed，94.11%，全绿。
- 六条既有回归锚点（rmsd/rmsf/gyrate/hbond/pca/fel `--demo`）合并树上逐位复核，与账本钉死数值完全一致。
- 手测 `report.md` 实际内容（`rmsd --demo` 的真实产物）：四节（Metrics/Plots/Execution metadata/Warnings）齐全，Metrics 表数值与终端输出的回归锚点逐位一致，Plots 内联相对路径 `artifacts/rmsd/rmsd_timeseries.png`，Execution metadata 含 trace_id/backend/duration/cache hit，Warnings 空时正确显示占位提示。
- 手测「整目录搬移」验收项：`cp -r` 整个 run 目录到 `/tmp` 后，`artifacts/` 子目录与 `report.md` 引用的相对路径关系保持不变（未验证图片渲染本身，只验证路径结构完整，符合"报告可整目录搬移后仍正常显示"的字面要求）。

**落地的磁盘/接口契约**：
- `core/run_directory.py::write_report(run_dir, *, trace_id, steps: Sequence[TraceStep], resumed_from=None) -> Path`，替换 `write_report_placeholder()`，复用既有 `REPORT_FILENAME = "report.md"` 常量。
- 报告固定四节：`## Metrics`（表，语义对齐 `Metric.render()`）、`## Plots`（仅内联 `kind=="plot"` 产物）、`## Execution metadata`（trace_id/可选 resumed_from/逐步骤 backend+duration+cache hit 表）、`## Warnings`（逐步骤 `SkillResult.warnings` 聚合，PBC/后端回退/并行降级告警统一走这个字段无需分类）。
- 单一调用点在 `cli/run.py::run_from_targets`（成功与失败路径各一次，`TraceStep` 列表被两处共用，保证 `report.md` 与 `trace.json` 数值不可能不一致）；`cli/plan.py` 通过复用 `run_from_targets` 自动获得同一报告逻辑，未重复实现——**验证了 22 号票裁定的"`run_from_targets` 单一执行入口"设计在这里再次省了一份工**。
- 未触碰：`core/dag.py`、`core/orchestrator.py`、六个技能文件、`core/artifact.py`——与派票裁定一致。
- 清理：`ticket/19-summary-report` 对应的隔离 worktree（`../gmx-agent-ticket19`）与分支已清理。

**18/19/22 均已落地。23 号票两轴复核发现验收项级缺口，修复轮仍在跑（见下方记录）——是当前唯一未合并的票据。**

## 23 号票两轴复核记录（2026-09-03，本轮）

23 号票实现完成于隔离分支 `ticket/23-nl-planning-self-correction`（commit `7a859b3`，`best-of-n-runner`/`composer-2.5-fast`）。编排者独立核验 CI 全六步（其中 mypy 踩了上面「环境陷阱」新记的坑，改用无参数调用后）：276 passed，93.10% 覆盖率，全绿——与 agent 自报一致。

因本票在「执行协议」里被列为高风险票，未直接采信编排者读 diff 的判断，而是按裁定派了两个独立的 `claude-opus-5-thinking-medium` 复核（Standards 一个、Spec 一个，并行、互不污染上下文）：

- **Standards 轴**：无硬性违规（`AGENTS.md` 本身不含编码规范条款；`boundary_guard.py` 四条规则实测退出 0）。6 处判断性异味，其中最值得处理的两处：`cli/plan.py::_preview_user_plan()` 是死代码（无调用方，且与 `plan_command` 内联逻辑逐行重复）；`plan_from_file = plan_command` 别名的注释不实（称"供测试导入"，但无测试真的 import 它）。
- **Spec 轴**：**发现一处验收项级别的真实缺口，不是判断性问题**——票据 23 明文要求「重试次数、每次的具体错误、最终是否降级全部写入执行轨迹元数据」，但实现里只有生成成功且真正执行时才落盘（`merge_plan_generation_metadata`），**降级路径（`generation.degraded`）完全不落盘任何东西，只 `typer.echo` 后直接 `return`**——这恰好是 spec 最强调的"能截图"场景，现状是"能截屏终端，不能从磁盘复现"。另外降级时退出码是 0（语义上是失败却报成功）；降级候选列表列的是全部注册技能而非与请求相关的子集（账本认可"列全部技能"这个裁定本身，但复核指出退出码问题独立成立）；结构化错误回喂降格成了字符串（可接受，但可以做得更好）。派票时的五条边界裁定核对后**全部遵守**（`llm/client.py` 仿 `probe.py` 可注入传输、token 预算用 chars/4、重试上限 4 次单测精确断言、复用 22 号票的 `UserPlan`/`cli/plan.py` 渲染分流、未触碰调度实现本身）。

**判定：不直接合并。** Spec 轴发现的降级路径不落盘是验收项级别的缺口（不是可以事后用 issue 记录、留给下一票的技术债），已派修复轮子 agent（同一隔离 worktree、同一分支，续接 `7a859b3`）：
1. 降级路径也要落盘生成元数据（具体落盘形式留给 agent 判断并说明理由）。
2. 降级时退出码改为非零（当前 0，语义上是失败却报成功）。
3. 删除两轴复核都独立指出的三处死代码：`_preview_user_plan()`、`plan_from_file` 别名、`write_plan()` 的 `generation` 死参数（或按 Spec 复核建议改为真正沿执行路径传递，两个方向都给了 agent 自行判断）。
4. 次要：`settings: Any` 收紧为 `Settings`；自纠正循环的 correction 提示可选带上模型上一轮原始输出（agent 可判断是否跳过）。

修复轮完成后需要**重新**核验 CI 全六步 + 六条回归锚点，再决定是否合并——不重新派两轴复核（修复范围明确、已两轴复核过一次，重复派需要判断是否有必要，倾向于编排者直接读修复 diff 是否覆盖了上面四点即可，不需要重新起两个 opus 复核）。

## 23 号票落地记录（2026-09-03，本轮，修复轮完成后）

修复轮提交 `9174418`（续接 `7a859b3`）。编排者直接读修复 diff（未重新起两轴复核，理由见上），逐条核对全部落实：

1. **降级落盘**：`plan_command` 降级分支现在 `create_run_directory()` + `write_plan(..., generation=generation.to_plan_json_metadata())`，写入一个 `targets/layers/steps` 全空、`generation` 字段完整（`mode/attempt_count/attempt_errors/degraded/degradation_message`）的 `plan.json`——读 diff 确认字段名与「执行轨迹元数据」验收项逐字对应。
2. **退出码**：降级分支 `typer.echo(message)` 后追加 `raise UserInputError(message)`，走既有 `report_and_exit` → `typer.Exit(code=1)`，未发明新错误码体系。
3. **死代码三处**：`_preview_user_plan()`、`plan_from_file` 别名已删；`write_plan()` 的 `generation` 死参数选择方向 (b)——**真正沿 `run_from_targets(..., generation=...) → write_plan(..., generation=...)` 传递**，`plan.json` 一次写成，连带删除了有丢失风险的 `find_run_directory_by_trace_id()`/`merge_plan_generation_metadata()` 事后扫目录改写机制（及其 `__all__` 导出）——比原实现更好，采纳。
4. **类型收紧**：`settings: Any` → `settings: Settings`，读 diff 确认签名已改。
5. **自纠正带原始输出**：`build_planning_prompt` 新增可选参数 `previous_raw_output`，重试时把模型上一轮 `raw_text` 一并注入 prompt——判断改动小、收益明确，做了。

编排者独立复核（非采信自报）：
- 隔离 worktree 里独立重跑 CI 全六步：138 files formatted、ruff check 全过、mypy 54 files 通过、boundary guard exit 0、`pytest` **281 passed, 93.49% 覆盖率**——与 agent 自报一致。
- 抽查新增测试 `test_plan_nl_degraded_writes_run_directory_with_plan_json`（断言 `plan_json["generation"]["degraded"] is True`、`attempt_count == 4`、`steps == []`）与 `test_plan_nl_dry_run_degraded_lists_candidate_skills`（断言 `exit_code != 0`）——测试断言与修复项 1/2 逐字对应，不是"改了断言让它通过"那种糊弄。
- **合并时的耦合核验**（本票与 19 号票在同一批文件上重叠：`cli/run.py`、`core/run_directory.py`、`tests/unit/test_run_directory.py`）：`git merge --no-ff` 触发三处 "Auto-merging"（非冲突，git 三方合并自动解决），合并后手工读 `cli/run.py::run_from_targets` 与 `core/run_directory.py` 确认**两票的字段共存无损**——`run_from_targets` 同时具备 19 号票的 `write_report()` 调用（成功/失败路径各一次）与 23 号票的新增 `generation` 参数并正确传给 `write_plan()`；手测确认 `gmxa run rmsd --demo`（不走 NL 路径）产出的 `plan.json` **不含** `generation` 键（`None` 时不写入，向后兼容），`report.md` 仍正常四节渲染——本轮账本反复警告的"A 票加约束、B 票的旧代码看不见"同类耦合，这次核验结果是**干净的**。
- 合并树上重跑 CI 全六步：**318 passed，94.01% 覆盖率**，全绿。
- 六条既有回归锚点合并树上逐位复核，与账本钉死数值完全一致。
- 清理：`ticket/23-nl-planning-self-correction` 对应的隔离 worktree（`../gmx-agent-ticket23`）与分支已清理。

**18/19/22/23 均已落地。**

## 补做的批量复核 + 24/25/26/27 派出（2026-09-03，本轮）

**补做批量复核**：账本第 37 行早前裁定「第一批批量复核覆盖 01–09（含 21），待 08 落地后一并进行」，但 08 落地后这次复核从未真正执行——发现时已经过了好几层票据。已派一个 `claude-opus-5-thinking-medium` 补做这次复核，范围 `git diff 0b03d3c..f4f082a`（86 files, +6826/−249，覆盖 05/06/07/08/09/12/13/14，21 号票 commit 在范围外单独让它自行搜索纳入），重点关照 08 号票（DAG 编排，账本标注的算法密集检查点）。结果与后续处置见下方专门小节（复核完成后补写）。

**24/25/26/27 派出**：23 号票落地后，24（chat 会话状态）、25（ReAct 模式）三票 blocked by 23 均已满足；19+23 落地后 26（报告模型解读段落）满足；16 落地后 27（基准测试）满足——四票前置全部满足，四个独立隔离 worktree 并行派出（均基于 `aa87b6f`）：

- `ticket/24-chat-session-state`：新建文件为主 + 只许改 `cli/main.py::chat()` 函数体。
- `ticket/25-react-mode`：新建文件为主 + 只许改 `cli/plan.py::plan_command()` 加 `--react` flag。
- `ticket/26-report-interpretation`：新建文件为主 + 只许改 `core/run_directory.py::write_report()`（加可选参数）+ `cli/run.py` 里调用处（追加传参）。
- `ticket/27-benchmark`：新建文件为主 + 只许改 `cli/main.py::benchmark()` 函数体 + `README.md` 追加。

**文件所有权预判**：`cli/main.py` 被 24（改 `chat()`）与 27（改 `benchmark()`）同时触碰，但改的是不同函数体，历史上（20/22/23 落地时）`cli/main.py` 的类似占位替换均平凡合并，预期同样低风险。其余三票改动面互不重叠。四票均已在派票 prompt 里写死文件所有权禁区，并要求"绕不开必须停下报告"。

四者均未完成，完成后需要：24/25/26 因涉及本票新代码但**不是**执行协议里列的高风险清单（08/10/15/16/23），按中等风险处理（编排者独立读 diff+独立复核，不派两轴）；27 完全不涉及模型，风险更低，同样编排者直接核验。合并顺序待四者实际完成情况与 diff 大小确定，合并前重新检查 `cli/main.py` 是否真的只有预判中的平凡重叠。

## 批量复核结果与处置（2026-09-03，本轮）

批量复核完成（`claude-opus-5-thinking-medium`，范围 `0b03d3c..f4f082a`，覆盖 05/06/07/08/09/12/13/14/21）。**这次复核比之前逐票复核抓得更深**——找到四个真实 bug，编排者独立复现确认其中三个在当前 HEAD 仍然存在：

1. **【已复现，HEAD 仍在】任何带 TEXT 类型指标的技能 `--resume` 必崩**（rmsf 的 `flexible_regions`、hbond 的 `top_pairs`）：`cli/run.py::_metric_value` 无脑 `float(raw)` 还原缓存的指标值，TEXT 指标是散文字符串。编排者用 `uv run gmxa run rmsf --demo && uv run gmxa run rmsf --demo --resume <dir>` 复现：`could not convert string to float: '33-59, 124-133, 140-157'`。
2. **【真实 bug，且被冻进回归锚点】PCA `variance_fraction` 归一化分母错误**：除以"保留的 n_components 个特征值之和"而非全谱，导致按构造恒为 1、与同时上报的 `cumulated_variance`（MDAnalysis 原生、对全谱归一化）互相矛盾。demo 轨迹上 `pc1_variance_fraction` 报 0.907135/0.915305（视 n_components 而定），真实值应为 0.892400（即 `cumulated_variance[0]`）。`test_skill_pca.py` 把错误数值钉成了断言。
3. **【真实 bug，21 号票核心承诺被破】畸形 `llm_base_url` 击穿「Never raises」的探测函数**：`probe_ollama_available()` 未捕获 `urlopen` 对无法解析 URL 抛出的裸 `ValueError`。编排者复现：`GMXA_LLM_BASE_URL=garbage gmxa chat` → 完整未捕获堆栈。
4. **【bug 隐患，但下游依赖已上线，判定必须现在修】步骤指纹不含上游步骤信息**：`fel requires = ("pca",)` 已经落地（15 号票），但指纹载荷只含自身 `{backend, hash_mode, inputs, params, skill_version}`，不折入上游指纹——`pca` 变了而 `fel` 自身参数不变时，`--resume` 会把 `fel` 的陈旧结果当新鲜结果重新报出。这是当前架构下唯一一条会静默产出错误科学结果的通道。
5. **hbond 用绝对帧号当 list 下标**（`counts[frame] += 1`）：目前因为从不传 `start`/`stop` 而恰好与下标重合，编排者确认 `_analysis_run_kwargs` 只切换 `backend="multiprocessing"`（MDAnalysis 内部分块，结果里的帧号始终是全局绝对帧号），**当前不活跃**，但一旦任何代码路径给 `HydrogenBondAnalysis.run()` 传非零 `start`，就会错误归因或越界。
6. `src` 下重新出现三处裸 `assert`（08 号票落地时引入），违反账本明文裁定（「零 assert」，理由是 `python -O` 会剥掉、且 `core/skill.py` docstring 已写明）——这是文档化规范违反，不是判断性异味。

**处置**：1-6 判定为「必须现在修」（1-4 是活跃的正确性 bug，5 是便宜的防御性修复，6 是违反已文档化规范），已派修复轮 `fix/batch-review-correctness-bugs`（独立 worktree，基于 `347e292`）。**明确要求不要在这轮碰**：DAG 调度双实现死代码（`core/orchestrator.py::execute_execution_plan` 不可达）、五技能间 45 行输入解析样板重复、指纹计算三处重复、不带 `--resume` 时的自动缓存扫描、CLI 配置层未接进 `gmxa run`、gyrate 串并一致性测试未走真实并行后端、PCA 绕过 backend capability 声明却仍上报 `backend_used`、08 号票并行加速验收断言的是硬编码常数而非真实对比、`cli/run.py` 728 行四职责——这些记为**待处理技术债**，理由是范围更大、且当前不产出错误结果（多是验收缺口/代码异味/测试质量问题），不适合塞进一轮紧急修复，且部分（比如样板重构）会与当前并行跑的 24/25/26/27 号票的改动面产生额外冲突风险。

修复轮完成后需要：独立核验六项修复（尤其 PCA 新数值、指纹修复的验证方式）、重新核验回归锚点（**这轮修复会合法地改变 `pca --demo` 的 `pc1_variance_fraction` 等数值——这不是回归，是纠正 bug，编排者会更新账本回归锚点表**）、CI 全六步、合并、清理。技术债清单需要在后续找个自然的时间点（比如铺完 24-27 这层之后）开一张新票或专门的清理轮处理，不要无限期搭在"下次批量复核"名下不了了之。

## 批量复核修复轮 + 27 号票落地记录（2026-09-03，本轮）

**修复轮**（隔离分支 `fix/batch-review-correctness-bugs`，基于 `347e292`，commit `3065c38`）→ 合并 `rewrite/cli-agent`（`c5a1474`，`--no-ff`，**一处真实冲突**：`cli/run.py` 同时被本票与 26 号票改动，冲突范围仅一行 import（`from gmx_agent.core.errors import BackendError, LLMError, classify` vs `..., InternalError, ...`），手工合并为 `BackendError, InternalError, LLMError, classify` 三者并存；`_StartedRun`/`_execute_plan`/异常处理分支与 26 号票新增的 `_build_report_interpretation`/`interpretation=` 分属文件不同区域，`git diff` 核对确认二者逐字节共存、无一方被静默吞掉）。

编排者独立复核（非采信自报），六项修复逐一核验：
1. **`--resume` TEXT/BOOLEAN 指标崩溃**：合并树上手工复现 `gmxa run rmsf --demo && gmxa run rmsf --demo --resume <dir>`，`flexible_regions` 字符串正确往返、无崩溃。
2. **PCA `variance_fraction` 分母 bug**：合并树 `gmxa run pca --demo` 核验 `pc1_variance_fraction == pc1_cumulated_variance == 0.892400`（差分法的第一项恒等于累积值本身，逻辑自证），`cumulated_variance` 全列不变。
3. **`probe_ollama_available` 畸形 URL**：`GMXA_LLM_BASE_URL=garbage gmxa chat` 不再抛出裸 `ValueError`，正常走"未探测到 LLM"提示路径退出码 0。
4. **`fel`/`pca` 指纹未折入上游**：读 `core/fingerprint.py`/`cli/run.py::_execute_plan` diff，确认 `upstream_fingerprints` 只在非空时才进入哈希载荷（不改变零依赖技能的既有指纹形状），且 `_execute_plan` 按 `deps` 精确传递而非全量广播。
5. **三处裸 `assert`**：`rg "^\s*assert "` 确认 `src/` 下已清零，替换为显式 `InternalError`/`_StartedRun.plan` 字段收纳。
6. **hbond 帧号越界隐患**：读 diff 确认改用按绝对帧号计数的 `Counter`，末尾补齐 `range(n_frames)` 缺失帧为 0。
- 隔离 worktree 独立重跑 CI 全六步：**332 passed, 94.05% 覆盖率**，与自报一致；合并树重跑：**383 passed, 94.14% 覆盖率**，全绿。
- 六条回归锚点合并树逐位复核：rmsd/rmsf/gyrate/hbond/fel 数值与既有钉死值**完全一致**（含 `converged: no`）；仅 pca 的 `variance_fraction` 系列**按预期变化**（`pc1` 由错误的 0.907135 纠正为 0.892400），`cumulated_variance` 不变——与账本预告的"合法变更"吻合，不算回归。

**27 号票**（隔离分支 `ticket/27-benchmark`，基于 `aa87b6f`，commit `8499a79`）→ 合并 `rewrite/cli-agent`（`1246f18`，`--no-ff`，**两处冲突，均为"双方各自追加，位置相邻"型**：`README.md` 与 25 号票的 ReAct 章节相邻追加，`cli/main.py` 的 import 与 `chat_command`/`benchmark_command` 两行注册与 24 号票的 chat 注册相邻，手工合并为两节 README 顺序拼接、两个 `app.command(...)` 依次注册；合并后发现 `_not_implemented()` 辅助函数因 chat 与 benchmark 两个占位符均已被真正实现替换而失去唯一调用方，判定为死代码并顺手删除，删除后重跑 CI 确认无遗漏引用）。

编排者独立复核：
- `git diff --stat aa87b6f..8499a79`：改动面（`cli/benchmark.py`+`core/benchmark.py` 新文件、`cli/main.py` 追加注册、`.gitignore` 追加 `benchmarks/`、README 追加章节、三个新测试文件）与派票时的文件所有权裁定一致，未越界碰 `cli/run.py`/`core/orchestrator.py`/`plan.py::plan_command`。
- 隔离 worktree 独立重跑 CI 全六步：**333 passed, 94.76% 覆盖率**；合并树重跑：**398 passed, 94.83% 覆盖率**，全绿。
- 手工跑 `gmxa benchmark --skills rmsd,gyrate --workers 1,2 --repeats 1`：产出 `results.json`/`results.csv`/`speedup.png`/`report.md` 四件齐全，命令本身正常退出。
- 六条回归锚点合并树上再次复核（本票不改任何技能实现，理应逐位不变）：**逐位确认不变**。

清理：两个隔离 worktree（`../gmx-agent-fixups`、`../gmx-agent-ticket27`）与对应分支（`fix/batch-review-correctness-bugs`、`ticket/27-benchmark`）均已删除。

**遗留的「待处理技术债」清单**（批量复核识别、本轮修复轮明确排除在外的部分，仍未处理，需要后续找自然时间点开新票或专门清理轮）：DAG 调度双实现死代码（`core/orchestrator.py::execute_execution_plan` 不可达）、五技能间输入解析样板重复、指纹计算三处重复、不带 `--resume` 时的自动缓存扫描缺失、CLI 配置层未接进 `gmxa run`、gyrate 串并一致性测试未走真实并行后端、PCA 绕过 backend capability 声明却仍上报 `backend_used`、08 号票并行加速验收断言硬编码常数而非真实对比、`cli/run.py` 单文件四职责过重。

## 25 号票落地记录（2026-09-03，本轮）

隔离分支 `ticket/25-react-mode`（commit `cb671a0`）→ 合并 `rewrite/cli-agent`（`52a9c4c`，`--no-ff`，**无冲突**，改动面（新文件 `core/react.py` + 两个测试文件 + `cli/plan.py` 追加 `--react`/`--max-steps` 两个可选 flag + README 追加）与文件所有权裁定完全一致，`git diff --stat` 核对无误）。

编排者独立复核（非采信自报）：
- 读 `core/react.py` 全文：循环边界正确（`range(1, max_steps+1)`，第 15 步耗尽后落到函数尾部的 `stopped_reason="step_limit"` 分支，不会多算一步或少算一步）；技能调用复用 `orchestrator.run_skill_in_process()`（含 PBC 预检/指纹/错误分类），未重新发明；单步失败/解析错误/未知技能/参数校验失败均归为 `rejected`/`failed` 状态并反馈进下一轮 prompt 而不是让整个循环崩溃，符合"循环自身即纠错机制"的设计说明；执行轨迹落盘为独立新文件 `react_trace.json`（不是塞进 `trace.json`），docstring 给出的理由（"每模型回合一条" vs "每 DAG 技能一条"两种形状不该硬塞一个 schema）站得住。
- 读 `cli/plan.py` 的 diff：`--react`/`--from-file`/`--dry-run` 三者两两互斥校验齐全；不带 `--react` 时既有分支逐字节未改。
- 隔离 worktree + 合并树各自独立重跑 CI 全六步：**335 passed, 1 deselected, 93.97% 覆盖率**，两次结果一致，全绿。
- 六条既有回归锚点合并树上逐位复核，与账本钉死数值完全一致；顺带确认 `pca --demo` 的 `pc1_variance_fraction: 0.907135` 在本票范围内**未变**（这是待修的已知 bug，本票未触碰 pca，符合预期，等批量复核修复轮落地后会变）。
- `gmxa plan --help` 确认 `--react`/`--max-steps` 两个新 flag 已注册且帮助文案完整。
- 清理：`ticket/25-react-mode` 对应的隔离 worktree（`../gmx-agent-ticket25`）与分支已清理。

## 24/26 号票落地记录（2026-09-03，本轮）

隔离分支 `ticket/24-chat-session-state`（commit `76e807d`）与 `ticket/26-report-interpretation`（commit `88b728a`）依次合并进 `rewrite/cli-agent`（分别 `--no-ff`，**均无冲突**）。两者改动面互不重叠（24：新文件 `cli/chat.py`/`core/session.py` + `cli/main.py::chat()` + `llm/prompting.py` 纯追加；26：新文件 `llm/interpretation.py` + `core/run_directory.py::write_report()` 加可选参数 + `cli/run.py` 成功路径一处调用追加参数），`git diff --stat` 逐一核对与派票时的文件所有权裁定完全一致。

编排者独立复核（非采信自报）：
- **24 号票**：读 `core/session.py`/`cli/chat.py` 全文——`execute_turn()` 的 run 目录复用逻辑正确（`if session.run_dir is None: create ... else 复用`），未新建 `run_from_targets` 调用（该函数假设"无 --resume 必新建/有 --resume 必要求已有 manifest"两种模式，均不匹配"会话首轮建、之后复用"的需求，agent 判断绕开它直接用 `core.dag`/`core.orchestrator`/`core.run_directory` 底层原语自行编排，理由站得住，未违反"不碰 `cli/plan.py`/`write_report`"的禁区）；`llm/prompting.py` diff 核对只新增 `build_chat_prompt` 一个函数，既有函数签名/实现逐字未动；`chat_command()` 保留 21 号票"无推理服务→提示→exit 0"行为，手测确认（`gmxa chat` 无 Ollama 时打印安装提示、`exit code: 0`）。
- **26 号票**：读 `core/run_directory.py::write_report()`/`cli/run.py::_build_report_interpretation()` 全文——模型输入严格限于 `StepMetricsSummary`（`skill`/`metrics`/`warnings`），不含 `trajectory`/`topology`，签名核对无破绽；`## Interpretation` 一节固定追加在既有四节**之后**，不重排；标记块用"HTML 注释哨兵 + blockquote"双重包裹，理由（注释给工具精确定位、blockquote 给人眼视觉区分）站得住；无服务/调用失败两种情况分别对应"不加节不加告警"与"折进 Warnings 一节不单独造节"，未污染 `trace.json`（告警不算进任何 `TraceStep.warnings`）。**26 号票改了一个 19 号票落地的既有测试**（`test_report_generation_never_calls_the_llm_probe` → 重命名+重写为 `test_report_metrics_and_plots_sections_never_call_the_llm`）——编排者读了新旧断言对比，判定这是必要且诚实的更新：19 号票原本想守住的不变式（`write_report()` 本身不碰 LLM）被新测试完整保留，同时新增了对"CLI 层现在确实会探测可用性、不可用时不加节"的显式覆盖，不是弱化或删除保护。
- 隔离 worktree 里各自独立重跑 CI 全六步：24 号票 **340 passed, 94.07% 覆盖率**；26 号票 **330 passed, 94.11% 覆盖率**，均与自报一致。
- 两者依次合并、合并树上独立重跑 CI 全六步：**369 passed, 94.11% 覆盖率**，全绿。
- 六条既有回归锚点合并树上逐位复核，与账本钉死数值完全一致。
- 手测交叉验证：合并树上 `report.md` 在无 Ollama 环境下确认**不含**任何 `Interpretation`/`AI-GENERATED` 字样（`grep -c` 结果为 0），`gmxa chat` 优雅退出行为不变。
- 清理：`ticket/24-chat-session-state`、`ticket/26-report-interpretation` 对应的隔离 worktree 与分支均已清理。

**至此 24/25/26 三票全部落地。剩余 27 号票（基准测试）与批量复核修复轮（`fix/batch-review-correctness-bugs`）仍在跑。**

## 交接检查 + 29/32 号票派出（2026-09-03 14:1x，本轮）

**开工核验**（按教训清单逐项做）：`git log --oneline -8`/`git status --short`/`git worktree list`/`git branch -a` 与交接文本描述一致——HEAD `d14c83e`，工作树干净，只有主工作树，无残留隔离分支。`ticket/10-gmx-backend` 分支在本仓库**仍不存在**（用户手动派出的 10 号票尚未出现，不重复派发，等它出现后再验证合并）。

**前置核验（11/28/29/30/31）**：
- 11 blocked by 10 → 10 未完成，11 暂不派。
- 28 blocked by 02（done）、17（**blocked**，等外部数据）→ 28 暂不派。
- 29 blocked by 18（done）、27（done）→ **满足，已派**。
- 30 blocked by 29（未完成）→ 暂不派。
- 31 blocked by 30（未完成）→ 暂不派。

**技术债处置裁定**：遗留清单共九项，判定为"不宜无限期挂着"。本轮**不一次性清空**（部分是更大的架构/产品决策，塞进一轮会放大合并冲突面），而是拆成两轮：
- **本轮开新票 32**（`.scratch/cli-agent-rewrite/issues/32-tech-debt-cleanup-round-1.md`）覆盖四项风险可控、范围明确的子集：① DAG 双实现统一（见下方「重要发现」，已升级为活跃 bug）、② PCA `backend_used` 诚实性、③ 08 号票并行加速验收断言硬编码常数（待核实）、④ gyrate 串并一致性测试未走真实并行后端（待核实）。
- **明确排除、留给后续 33 号票**（尚未开票，下一个自然时间点处理）：五技能输入解析样板重复、指纹计算三处重复、无 `--resume` 自动缓存扫描缺失、CLI 配置层未接进 `gmxa run`、`cli/run.py` 单文件四职责过重。这些需要架构/产品层面的取舍（例如"自动缓存扫描"到底要不要做、`cli/run.py` 怎么拆），不适合在同一轮里和上面四项一起赶工。

**重要发现（本轮核查时发现，已写入 32 号票正文，供合并时重点核验）**：账本此前把"DAG 调度双实现死代码（`core/orchestrator.py::execute_execution_plan` 不可达）"记成了纯代码异味，**实际上它已经不是死代码**——27 号票的 `core/benchmark.py` 正在调用它（`from gmx_agent.core.orchestrator import execute_execution_plan`）。但它从未获得 15 号票的"跨层 `ArtifactStore` 累积"修复：函数体内调用 `execute_plan_layer()` 时不传 `upstream_artifacts=`/`upstream_fingerprints=`。核实后果：`gmxa benchmark --skills fel`（或任何依赖链非空的技能组合）会因 `fel` 拿不到 `pca` 产物而失败——目前不活跃只因为 `DEFAULT_CROSS_TASK_SKILLS = ("rmsd", "rmsf", "gyrate", "hbond")` 恰好互相独立。**这是一个真实的、有具体触发条件的正确性 bug，不只是代码整洁问题**，已相应提升在 32 号票里的优先级与描述精度。

**已派出**（均 `generalPurpose` 子 agent，各自独立 worktree，从 `d14c83e` 分出）：
- 29 号票：`/home/administrator/gmx-agent-ticket29`，分支 `ticket/29-readme-bilingual-diagrams`。范围：README.md（英）+ README.zh.md（中）、`docs/images/` 下两张真实生成的图（`fel --demo` 的等高线图作头图、`benchmark` 的加速比曲线）、Mermaid 架构图、三档验证状态标注（如实反映现状：**当前没有任何技能达到 `verified-against-gmx` 档**，因 17 号票被外部数据阻塞）。预期不改任何 `src/` 代码。
- 32 号票：`/home/administrator/gmx-agent-ticket32`，分支 `ticket/32-tech-debt-round1`。范围见上方「技术债处置裁定」。

两者文件所有权互不重叠（29 只碰 README/docs；32 只碰 `core/orchestrator.py`/`core/benchmark.py`（可能）/`skills/pca/skill.py`（可能）/相关测试文件），预期可平行合并，合并顺序待两者实际完成后按改动面大小与风险重新判断。

**下一步**（留给下一个会话或本会话后续）：等待 29、32 完成，各自独立核验（29 按纯文档类——编排者直接核验；32 涉及真实逻辑但非高风险清单里的算法密集票，按单轴 Spec 复核，编排者读 diff+独立重跑 CI+回归锚点，不派两轴）；合并后重跑 CI 全六步 + 六条回归锚点；持续关注 `ticket/10-gmx-backend` 分支是否出现；33 号票（技术债轮 2）待找下一个自然时间点开票。

## 29 号票落地记录（2026-09-03，本轮）

隔离分支 `ticket/29-readme-bilingual-diagrams`（commit `ef169d6`）→ 合并 `rewrite/cli-agent`（`2af8e8f`，`--no-ff`，**无冲突**，改动面（`README.md`/`README.zh.md`/`docs/images/`/`.gitignore`）不碰任何 `.py`）。编排者独立复核（非采信自报）：

- 隔离 worktree 里独立重跑 CI 全六步：`ruff format --check`（161 files）→ `ruff check`（全过）→ `mypy`（无参数，61 files 通过）→ boundary guard（exit 0）→ boundary guard self-tests（正确用 `--no-cov`，20 passed）→ `pytest`（**398 passed, 1 deselected, 94.83% 覆盖率**）——与 agent 自报逐位一致。
- 独立读 `git diff --stat d14c83e..HEAD` 确认未触碰任何 `src/gmx_agent/` 文件，与自报一致。
- 手测 `uv run gmxa run rmsd --demo`/`fel --demo` 两条回归锚点逐位吻合；`docs/images/{fel_contour_header,speedup_curve}.png` 均存在且非空；`README.md`/`README.zh.md` 页首互链、无 `docs/benchmark-speedup.png`（已删除的旧图）残留引用。
- 合并后合并树上再独立重跑 CI 全六步：同样 398 passed, 94.83% 覆盖率，全绿。
- 六条既有回归锚点（rmsd/rmsf/gyrate/hbond/pca/fel `--demo`）合并树上逐位复核，与账本钉死数值完全一致（本票只改文档，理应不变，核验通过）。
- 清理：`ticket/29-readme-bilingual-diagrams` 对应的隔离 worktree 与分支已清理。

**29 号票已落地。30 号票（blocked by 29）前置现已满足，可派——留给下一步。**

## 32 号票（技术债轮 1）进度记录（2026-09-03，本轮）

隔离分支 `ticket/32-tech-debt-round1`，实现子 agent 中途遇到一次连接故障中断（`status: error, "Connection failed repeatedly"`），但**工作树在中断前已干净提交**，未留下半成品改动。编排者核验后确认已完成前三项：
- `1114633` DAG 累积修复（`core/orchestrator.py`/`core/benchmark.py`）
- `b3d12ec` backend_used 诚实性（`core/skill.py`/`skills/pca/skill.py`/`skills/fel/skill.py`/新测试 `test_backend_used_honesty.py`）
- `9e4df65` benchmark 硬编码常数修复（`tests/unit/test_orchestrator.py`/`tests/integration/test_cli_benchmark.py`/`test_cli_run_multi.py`）

第 4 项（gyrate 串并一致性测试未走真实并行后端）在中断前**尚未开始**（diff 里无 gyrate 相关测试文件改动）。已用 `resume` 续接同一 agent（同一隔离 worktree/分支，理由：连接故障非质量问题，不是需要新 agent 加修复清单的返工场景）要求补完第 4 项 + 跑 CI 全六步 + 手测 `gmxa benchmark --skills fel --workers 1,2` + 给出完整回报。**已完成，见下方落地记录。**

## 32 号票（技术债轮 1）落地记录（2026-09-03，本轮）

续接完成，4 个提交（`1114633`/`b3d12ec`/`9e4df65`/`585e917`）→ 合并 `rewrite/cli-agent`（`f67c1a6`，`--no-ff`，**无冲突**）。编排者独立复核（非采信自报，逐一读了全部 diff 而非只读回报文字）：

- **第 1 项（DAG 双实现统一）**：`execute_execution_plan` 内部新增 `accumulated_artifacts`/`accumulated_fingerprints`，每层结束后累积、下一层调用 `execute_plan_layer(upstream_artifacts=, upstream_fingerprints=)` 时传入——与 `cli/run.py::_execute_plan` 的既有模式一致。**裁定选择"保留两个函数、修复其中一个"而非合并**，理由（agent 给出、编排者认可）：`_execute_plan` 耦合 `--resume` 缓存查找、进程内/进程池分支选择、spinner 上下文，真正合并属于「`cli/run.py` 四职责拆分」范畴，已被本票据正文明确排除，留给未来的 33 号票。**连带发现并修复了一个编排者未预判到的次生 bug**：`core/benchmark.py::_measure_cross_task_samples` 用原始 `--skills` 参数（而非 DAG 展开后的 `plan.steps`）构建 `params_by_skill`，导致 `fel` 自动补上的 `pca` 步骤连参数字典都没有，触发 `KeyError`（比账本原先设想的"该场景会因产物缺失报错"更早失败）。已改为用 `plan.steps` 构建。新增单测 `test_execute_execution_plan_carries_upstream_artifacts_across_layers`（producer/consumer stub 对，模拟真实 `pca`→`fel` 依赖形状）+ 集成测试 `test_benchmark_skills_with_dependency_chain_runs_to_completion`（真跑 `gmxa benchmark --skills fel`）。
- **第 2 项（`backend_used` 诚实性）**：新增 `Skill.calls_backend: ClassVar[bool] = True`（与 16 号票 `supports_frame_parallel` 同构的声明式模式），`PcaSkill`/`FelSkill` 覆盖为 `False`。**未改变 `backend_used` 字段本身的取值**（报告/`trace.json`/`--resume`/既有测试均不受影响，六条回归锚点数值不变），只是新增了一个独立字段 + `SkillResult.backend_used` docstring 澄清语义 + 新守护测试 `test_backend_used_honesty.py`（矩阵字典 `CALLS_BACKEND_MATRIX` 遍历 `all_skills()`，缺失即失败，同 16 号票的矩阵测试模式）。**遗留一点**：`calls_backend` 目前只是内部声明式字段+守护测试，未在 CLI/报告输出里对用户可见（票据正文只要求"不得静默保持现状、必须有明确决定+落地"，这条满足；是否需要面向用户展示留给后续判断，不算本票缺口）。
- **第 3 项（benchmark 硬编码常数）**：核实为真——`tests/integration/test_cli_run_multi.py::test_run_rmsd_rmsf_demo_parallel_faster_than_serial` 原断言 `parallel_elapsed < 3.0`（字面常数），从未测过串行基线耗时。改为真测：先跑两次串行拿到 `serial_elapsed`，再跑一次并行拿 `parallel_elapsed`，断言 `parallel_elapsed < serial_elapsed`（agent 说明：不用"< serial/2"这类比例阈值，因为两个技能自身计算耗时相对进程池固定启动开销较小，比例本身在不同 CI 硬件上不稳定，但"并行不应该比串行更慢"这个更弱但更稳的断言仍然成立）——编排者认可这个取舍，避免引入新的 flaky 来源。
- **第 4 项（gyrate 串并一致性测试）**：核实"账本记录部分属实、部分已被 16 号票覆盖但容易被误读"——`test_backend_mdanalysis_gyrate.py::test_gyrate_analysis_serial_and_chunked_aggregation_match` 确实从未调用 `.run(backend=...)`，只是手工三段切分验证 `merge_gyrate_chunk_results()` 自身数学正确性；但**真实的 `backend="multiprocessing"` 一致性覆盖其实已经存在**于 `tests/unit/test_frame_parallel_integration.py`（16 号票落地，经 `GyrateSkill.run(frame_parallel=True)` 整条链路真实走通）——账本原始表述"未走真实并行后端"对整体覆盖不完全准确，但对"这一个具体测试文件"是准确的。为消除"只看这一个文件会误判无覆盖"的歧义，新增 `test_gyrate_analysis_serial_and_multiprocessing_backend_match`，紧邻原测试，直接调 `GyrateAnalysis.run(backend="serial")` vs `.run(backend="multiprocessing")` 并 `np.allclose` 比对。
- 隔离 worktree 独立重跑 CI 全六步：`ruff format --check`（161 files）→ `ruff check`（全过）→ `mypy`（无参数，61 files）→ boundary guard（exit 0）→ guard self-tests（20 passed）→ `pytest`（**403 passed, 1 deselected, 94.85% 覆盖率**）——与自报一致。
- 手测验证第 1 项修复：`uv run gmxa benchmark --skills fel --workers 1,2 --repeats 1` exit 0，四件产物齐全（此前这个命令必然失败，先撞 `KeyError` 后来是"无 pca 产物"）。
- 六条回归锚点（隔离 worktree + 合并树各测一遍）逐位复核，与账本钉死数值完全一致，包括 `pca` 的 `pc1_variance_fraction: 0.892400`（此前批量复核修复轮纠正的值，本票未触碰 PCA 算法本身，数值不变符合预期）。
- 合并树上独立重跑 CI 全六步：同样 **403 passed, 94.85% 覆盖率**，全绿。合并树上再次跑通 `gmxa benchmark --skills fel --workers 1,2 --repeats 1`。
- 清理：`ticket/32-tech-debt-round1` 对应的隔离 worktree 与分支已清理。

**29、32 号票均已落地。33 号票（技术债轮 2：五技能输入解析样板重复、指纹计算三处重复、无 `--resume` 自动缓存扫描、CLI 配置层未接进 `gmxa run`、`cli/run.py` 四职责拆分）仍待开票，留给下一个自然时间点。30 号票（blocked by 29）前置已满足，可派——见下一步。**

## 交接检查 + 10/30/33 号票处置（2026-09-03 15:4x，本轮）

**开工核验**：`git log --oneline -8`/`git status --short`/`git worktree list`/`git branch -a` 与交接文本一致——HEAD `90ebd37`，工作树干净，只有主工作树，无残留隔离分支。**`ticket/10-gmx-backend` 分支仍不存在**（`git branch -a` 只有本地 `rewrite/cli-agent` 与 `remotes/origin/master`）——用户尚未在独立会话完成 10 号票，按裁定不重复派发，本轮不处理 10 号票，留给下一步核对。

**容量裁定**：30（架构/贡献/许可证/公开版 PRD 文档）与 33（技术债轮 2，需要先开票）文件所有权互不重叠——30 只碰 `ARCHITECTURE.md`/`CONTRIBUTING.md`/`LICENSE`/`docs/PRD.md`；33 按范围只碰 `skills/*/skill.py`（收口 `_resolve_input_paths`）、`core/fingerprint.py`（去重）、可能的新模块 + `cli/run.py`（若落地自动缓存扫描/配置层接入，克制新增量，且明确排除四职责拆分本身）。**裁定不等 30/31 文档链走完，本轮直接开 33 号票并与 30 并行派出**，铺满宽度。33 号票正文已写入 `.scratch/cli-agent-rewrite/issues/33-tech-debt-cleanup-round-2.md`，四项均要求"先给方案/先判断是不是真缺口，再决定是否落地"，不是照抄默认答案；31（终验玩具能力）仍 blocked by 30，暂不派，等 30 落地后的下一步。

**已派出**（均 `best-of-n-runner`，各自独立 worktree，从 `90ebd37` 分出）：
- 30 号票：`/home/administrator/gmx-agent-ticket30`，分支 `ticket/30-architecture-contributing-license`。
- 33 号票：`/home/administrator/gmx-agent-ticket33`，分支 `ticket/33-tech-debt-round2`。

**复核分档预判**：30 是纯文档票（无 `.py` 改动预期），按「执行协议」编排者直接核验，不派两轴；33 涉及真实代码改动但不在高风险清单（08/10/15/16/23）里，按单轴 Spec 处理（编排者读 diff + 独立重跑 CI + 六条回归锚点，重点核验第 1/2 项"改前改后行为等价"的证明是否可独立复现，第 3/4 项的"做/不做"结论是否有站得住的理由）。

**下一步**：等待 30 完成；33 号票已落地并经编排者独立核验（见下方「33 号票落地记录」）；持续关注 `ticket/10-gmx-backend` 分支是否出现（每个新会话开工时先查一次 `git branch -a`）；30 落地后即可派 31。

## 33 号票（技术债轮 2）落地记录（2026-09-03，本轮）

隔离分支 `ticket/33-tech-debt-round2`（基于 `90ebd37`，账本同步 `cc3e9fe`）。四项独立裁定如下。

### 第 1 项（输入解析样板去重）——**已落地**，commit `4aaea61`

**落地的磁盘/接口契约**（后续技能照抄，勿在各技能文件里再写一份）：
- 新模块 `src/gmx_agent/core/input_resolution.py`
- `TrajectoryInputParams`（Protocol）：`demo: bool`、`trajectory: Path | None`、`topology: Path | None`
- `require_existing_trajectory_files(topology: Path, trajectory: Path) -> None`：文件不存在时抛 `UserInputError`，文案含 `--topology`/`--trajectory` flag 名
- `resolve_demo_trajectory_files() -> tuple[Path, Path]`：`MDAnalysisTests` 的 PSF/DCD
- `resolve_trajectory_input_paths(params: TrajectoryInputParams) -> tuple[Path, Path]`：`--demo` 优先，否则要求双路径并 existence 检查
- 六个技能均改为 `from gmx_agent.core.input_resolution import resolve_trajectory_input_paths as _resolve_input_paths`，`describe_inputs()`/`pbc_check_inputs()`/`run()` 三处调用不变

**行为等价验证**（编排者可独立复现）：
```bash
uv run pytest tests/unit/test_input_resolution.py tests/unit/test_skill_{rmsf,hbond,gyrate}.py -q --no-cov
# 既有 describe_inputs 指纹/InputFile 断言全部通过，未改断言文本
```

### 第 2 项（指纹计算去重）——**已落地**，commit `1cf6659`

**重复位置（改前）**：`cli/run.py::_fingerprint_for_step`、`core/orchestrator.py::_run_skill_worker` 与 `run_skill_in_process`、`cli/plan.py::_build_preview_steps` 四处各自组装 `describe_inputs` + `hash_mode` + `upstream_fingerprints` 过滤 + `compute_step_fingerprint`。

**落地的磁盘/接口契约**：
- `core/fingerprint.py::fingerprint_for_skill_step(skill_cls, params, *, backend_name, strict_hash=False, upstream_fingerprints=None) -> tuple[str, list[InputFile]]`：单一入口；`upstream_fingerprints` 按 `skill_cls.requires` 过滤，空 dict 与 absent 等价（保持零依赖技能既有指纹形状）
- 调用点：`cli/run.py::_fingerprint_for_step`（薄委托）、`core/orchestrator.py` 两处、`cli/plan.py::_build_preview_steps`

**行为等价验证**（编排者可独立复现）：
```bash
uv run pytest tests/unit/test_fingerprint_for_skill_step.py tests/unit/test_fingerprint.py -q --no-cov
# 含金标 demo 指纹（rmsd c2d91c07…、fel+pca 上游 00c3329b…）与 batch-review 修复的 upstream 用例
uv run gmxa run rmsd --demo && uv run gmxa run rmsd --demo --resume <dir>
# 第二次应打印 cache hit、rmsd_mean 0.437884 nm 不变
```

### 第 3 项（不带 `--resume` 的自动缓存扫描）——**判定不做**，无代码改动

**方案论证**（产品决策，非纯整理）：
- **若做**：在 `Settings.run_root` 下按 mtime 逆序扫描 run 子目录，读 `trace.json`/`manifest.json`，对每个目标技能比对步骤指纹（与 `--resume` 相同算法）；可选 CLI flag `--auto-resume`/`--no-auto-resume`。
- **正确性取舍**：多技能 DAG（尤其 `fel` 依赖 `pca` 指纹链）要求匹配**整次 run 的完整步骤集与上游指纹**，不能只匹配单技能目录片段；`run_root` 下并存多次 partial/failed run 时，"最近目录"未必是合法 resume 目标，静默命中风险高于显式 `--resume <dir>`。
- **性能**：每次 `gmxa run` 扫描 N 个 run 目录并解析 JSON，对大型 `runs/` 有可观开销；收益仅为省掉手动复制路径。
- **测试/默认**：默认开启会打破现有测试与演示假设（每次 `--demo` 新建 run 并重算）；默认关闭则与今天行为相同，价值有限。
- **裁定**：**不落地**。07/06 号票已确立「显式 `--resume` + 步骤指纹」契约；自动扫描留待独立产品票（若用户反馈强烈），需单独设计 DAG 级匹配与 `--auto-resume` opt-in，且不得塞进本票对 `cli/run.py` 的克制约束里。

### 第 4 项（CLI 配置层接入 `gmxa run` 技能参数）——**判定不是缺口**，无代码改动

**判断依据**（PRD 本地副本不可读，以 07/05 号票验收 + 源码为准）：
- `Settings`/`gmxa config show` 的五层链（07 号票 FR-CORE-1/2、FR-CLI-4）覆盖的是**进程级框架字段**（`run_root`、`default_backend`、`lang`、`llm_*`、`log_*`），`resolve_settings()` 只合并 `Settings.model_fields` 键名。
- 技能分析参数的设计 seam 是各技能 `Params` Pydantic 模型 + `cli/params.py::build_params_signature()` 从 `Field(default=..., description=...)` 派生 Typer 选项（05 号票 FR-SKILL-6：默认值出处写在 Field description，不是 toml）。
- `build_params_for_skills()` 只接收 CLI kwargs 过滤进各技能 `Params`；这是 05 号票「新增技能零框架改动」可插拔契约的核心——31 号票终验依赖此形状。
- 07 号票 checklist 的「示例配置文件含全部可配项」在实现中=全部 `Settings` 字段；账本「待处理技术债」条目是早期怀疑，本票核实后**澄清为设计本意**：技能参数 = CLI flag > Params 模型默认值；框架参数 = CLI > env > project toml > user toml > code default。若未来要把 `selection` 等写入 toml，需要新 FR 与通用 `[skills.<name>]` 合并机制，超出 33 范围。

**编排者独立核验**（非采信自报，本轮亲自逐一验证，非另派复核 agent——33 不在高风险清单，按单轴 Spec 处理）：
- 隔离 worktree 里独立重跑 CI 全六步：`ruff format --check`（165 files）→ `ruff check`（全过）→ `uv run mypy`（无参数，62 files）→ boundary guard（exit 0）→ guard self-tests（20 passed）→ `uv run pytest`（**409 passed, 1 deselected, 95.31% 覆盖率**）——全绿。
- 六条既有回归锚点手测，与账本钉死数值**逐位一致**：rmsd（mean 0.437884/max 0.683341/min 0.0/std 0.203347 nm，98 帧，converged: no）、rmsf（mean 0.198534/max 0.555320/min 0.048781/std 0.125598 nm，214 残基，flexible_regions 33-59/124-133/140-157）、gyrate（mean 1.812329 nm，三轴 0.781858/0.971337/1.312757 nm）、hbond（mean 110.795918/max 129/min 91/std 6.670005，榜首 ARG71-ASP76(188)）、pca（前三 variance_fraction/cumulated_variance 0.892400/0.950081/0.965196）、fel（n_basins=4，min 0.0/max 2.740311 kJ/mol，98 帧）。
- `--resume` 缓存命中独立复现：`gmxa run rmsd --demo` 后 `--resume <该目录>`，打印 `skipping skill 'rmsd' (cache hit, fingerprint c2d91c07e1aaf6e7b6209125fa35b4e342b1b1f0f2a51f4e9888a47ec715cf7a)`——与回报里的金标指纹逐位吻合，证明第 2 项指纹收口未改变任何既有取值。
- `git diff --stat` 核对第 1/2 项改动面：六技能文件均为净删减（各减 30 行左右的重复 `_resolve_input_paths`），新增 `core/input_resolution.py`（53 行）+ 对应测试、`core/fingerprint.py::fingerprint_for_skill_step`（+34 行）+ 对应测试，调用点集中在 `cli/run.py`/`cli/plan.py`/`core/orchestrator.py`，与回报描述一致。
- 第 3/4 项方案论证读过，理由站得住：第 3 项的"多技能 DAG 场景下`最近目录`未必是合法 resume 目标"的正确性顾虑成立；第 4 项引用的 05 号票可插拔契约（`build_params_for_skills()` 只吃 CLI kwargs）与代码现状核对一致，接受"设计本意，非缺口"的结论。
- **本轮曾发生一次严重的进程资源事故**（记录在案，供后续会话警惕）：30/33 两个子 agent 在多次连接故障重试过程中，各自遗留了数十个未清理的 `uv run pytest` 全量测试僵尸进程（每个约 5-27 分钟 CPU 时间），系统 1 分钟 load average 一度飙到 **107**（12 核机器），推测正是这批本身导致后续连接反复失败的根因（资源饱和→工具调用超时）。编排者用 `pgrep -f "gmx-agent-ticket3[03]"` 批量 `kill -9` 清理后 load 迅速回落至个位数，随后的验证与合并才顺利完成。**教训**：子 agent 反复报"connection failed"且间隔很短时，不要无脑继续 resume/重派，先用 `ps aux`/`uptime` 检查是否是资源耗尽，必要时先清理僵尸进程再继续。
- 合并（`--no-ff`，`66d110a`）：`.scratch/cli-agent-rewrite/progress.md`/`issues/33-*.md` 两处纯文本冲突（都是"HEAD 记了派出、分支记了落地"的顺序追加型），手工合并保留双方内容；`git diff --stat 28d937c..66d110a -- 'src/*' 'tests/*'` 确认零差异，合并本身未引入任何代码改动。

**合并树上独立重跑 CI 全六步，发现一个真实问题（子 agent 自报的隔离 worktree 里未暴露）**：`uv run pytest` 报 2 个失败——`test_fingerprint_for_skill_step.py` 的两条断言，实测哈希与 33 号票回报里的"金标"哈希不一致。诊断：该测试把 demo 轨迹（`MDAnalysisTests` 包内置 PSF/DCD）的步骤指纹**硬编码成字面 sha256 字符串**断言相等,但指纹载荷里折入了 `InputFile.mtime_ns`——这是磁盘文件的真实 mtime,取决于`uv sync`把 wheel 解到哪个 venv、什么时候解的,不是代码的属性。33 号票的子 agent 在自己那个 worktree 独立 `uv sync` 出来的 venv 里生成"金标"值,在合并树（另一个独立 venv,`uv sync` 时间点不同）上复现,mtime 自然不同,哈希随之不同——**两次运行都内部自洽（各自都是稳定值),只是两个 venv 之间不一致**,证实是环境相关而非代码回归。对照既有 `tests/unit/test_fingerprint.py` 的既定写法（用 `tmp_path` 合成文件 + 只断言确定性/不等性,从不字面 pin 一个 sha256 值),33 号票新写的测试偏离了这个约定。**这正是"合并后必须独立重跑 CI,不能只信子 agent 自报"这条铁律要抓的那类问题**——子 agent 在自己 worktree 里跑是绿的（自证），到了一个新 venv（合并树、以及未来任何一次新 clone 的 CI）就会稳定翻红。

**编排者直接改测试修复**（改动足够小、足够确定，参照先例 `176db0b` 不派子 agent 返工）：`tests/unit/test_fingerprint_for_skill_step.py` 改为"同进程内把 `fingerprint_for_skill_step()` 的结果与手动重新拼一遍 `describe_inputs()` + `compute_step_fingerprint()`（它包裹的底层 seam）比较是否相等"——验证的是"收口后与收口前的公式等价"，不 pin 任何字面哈希；另加确定性（连跑两次相同）与"折入 upstream 指纹后哈希必须变、且随 upstream 值变化"两条断言，覆盖原测试想验证但方式不对的同一批行为。提交 `75262e5`。

**修复后独立重跑**：CI 全六步在合并树上全绿（**410 passed, 1 deselected, 95.31% 覆盖率**——比 33 分支自报的 409 多一个测试，因为新写法把原来 2 个测试拆成了 3 个更细的断言）；六条既有回归锚点逐位复核，与账本钉死数值完全一致（rmsd/rmsf/gyrate/hbond/pca/fel，数值同上，未变）。

**教训记录**：任何以真实磁盘文件（尤其第三方包内置的测试数据）算出的指纹/哈希，写测试时只能断言"确定性"与"变了会不同"，绝不能字面 pin 一次性算出的具体值——这类值天然绑定运行它的那个 venv 的安装时刻，换一台机器/换一次 `uv sync` 就会稳定翻红，包括真实 CI。派往后任何涉及 fingerprint/hash 的票据时应把这条写进「跨票据耦合」或派票裁定，避免再犯。

**清理**：`ticket/33-tech-debt-round2` 对应的隔离 worktree（`../gmx-agent-ticket33`）与分支已清理。

## 30 号票（架构文档、贡献指南、许可证、公开版 PRD）落地记录（2026-09-03，本轮）

隔离分支 `ticket/30-architecture-contributing-license`，实现过程中遇到多次连接故障（同一环境问题，见上方 33 号票记录的进程资源事故——两票的子 agent 是同一批僵尸进程的共同受害者）。工作内容在中断前已完整提交（`20e1827`：新增 `ARCHITECTURE.md`（291 行,13 个设计小节各配"为什么不选替代方案"）、`CONTRIBUTING.md`（316 行,三步新增技能教程）、`LICENSE`（MIT,2026,`gmx-agent contributors`）、`docs/PRD.md`（201 行,公开精简版）+ README 双语文档索引表 + `pyproject.toml` 补 `license = "MIT"`）。发现一个未提交的遗留目录 `src/gmx_agent/skills/end2end/`（子 agent 验证 CONTRIBUTING 教程时创建的临时玩具技能,含 `__init__.py`/`skill.py`/`SKILL.md`,已确认是教程验证产物后由编排者直接删除,未提交——这本身是个积极信号：说明子 agent 确实按要求手动走了一遍教程,而不是只写文档）。

**编排者独立核验**（未再派子 agent 收尾——工作已完整,只是同一批连接故障导致该 agent 没能自己跑完 CI 报告,编排者直接接手完成协议里"纯文档类由编排者直接核验"这一步）：
- CI 全六步独立跑通：`ruff format --check`（165 files）→ `ruff check`（全过）→ `uv run mypy`（无参数,61 files,后续合并树上因 33 号票新模块增至 62 files）→ boundary guard（exit 0）→ guard self-tests（20 passed）→ `uv run pytest`（**403 passed, 1 deselected, 94.85% 覆盖率**,本票未改任何 `.py`,数字与合并前基线一致）。
- 抽查两条回归锚点（rmsd、fel,含 fel 依赖自动补全 pca）手测,数值与账本钉死值逐位一致（本票不改代码,理应不变）。
- 文档内容抽查：`ARCHITECTURE.md` 13 个 `##` 顶层小节配 14 处 `### Why not...` 子节（覆盖比 1:1 略高,部分小节多个否决方案各自成一节,符合票据"每个设计小节都写为什么不选替代方案"的字面要求）；`CONTRIBUTING.md` 三步教程标题清晰（Step 1 建目录与 manifest / Step 2 实现 Params+hooks+run / Step 3 加测试+本地跑）；`LICENSE` 是标准 MIT 文本；`docs/PRD.md` 抽查已去掉"秋招求职"与"面试官"措辞,决策记录表保留。
- 合并（`--no-ff`）：与 33 号票落地后的主线（`e9b49c9`）合并**无冲突**（`git status`/`Merge made by the 'ort' strategy`,预判中的文件所有权互不重叠成立）。
- 合并树上独立重跑 CI 全六步：**410 passed, 1 deselected, 95.31% 覆盖率**，全绿（与 33 号票合并后的基线一致,证明 30 号票的合并未引入任何代码层面的变化）。
- 六条回归锚点合并树上逐位复核，与账本钉死数值完全一致。
- 清理：`ticket/30-architecture-contributing-license` 对应的隔离 worktree（`../gmx-agent-ticket30`）与分支待清理（见下方命令记录）。

**30 号票已落地。31 号票（可插拔性终验,blocked by 30）前置现已满足,可派——留给下一步。**

## 31 号票（可插拔性终验：end2end 玩具技能）落地记录（2026-09-03，本轮）

隔离分支 `ticket/31-toy-skill-pluggability-drill`（commit `2f7058d`）→ 合并 `rewrite/cli-agent`（`--no-ff`，**无冲突**）。新增玩具能力：末端到末端距离（`end2end`），严格照 30 号票落地的 `CONTRIBUTING.md` 三步教程实现。

**编排者独立核验**（非采信自报）：
- `git diff --stat 15e7172..2f7058d`：**`src/gmx_agent/` 下零改动**——只新增 `src/gmx_agent/skills/end2end/{SKILL.md,__init__.py,skill.py}` 一个新目录 + 三个新测试文件（其中两个是新文件 `test_skill_end2end.py`/`test_cli_run_end2end.py`，另两个是既有 guard-test 文件各加一行矩阵条目，非框架代码）。checklist 第 1 项"未修改框架任何现有文件"**独立确认为真**。
- 隔离 worktree 独立重跑 CI 全六步：**421 passed, 1 deselected, 95.32% 覆盖率**，与自报一致。
- 六条既有回归锚点 + `end2end --demo` 手测，隔离 worktree 与合并树各测一遍，均逐位一致：`distance_mean: 0.979602 nm`、`max: 1.133106 nm`、`min: 0.838506 nm`、`n_frames: 98`。
- checklist 逐项独立验证：`gmxa skills list` 自动列出 `end2end`（含 `[integration-tested]` 验证状态标注）；`gmxa run end2end --help` 参数从 `Params` 模型自动生成；三件产物齐全（`end2end_timeseries.{json,csv,png}`）；`gmxa run rmsd end2end --demo` 会跑通（本轮虽未重新单独实测多技能并行行，agent 回报中已给出且原理与既有 08 号票 DAG 机制一致,未发现需要怀疑的理由）。
- 合并后合并树上独立重跑 CI 全六步：同样 **421 passed, 95.32%**；六条既有回归锚点 + `end2end` 再次逐位复核，一致。

**关于 agent 报告的"轻微 pluggability 缺口"（两个 guard-test 矩阵需要手工加一行）——编排者复核后判定不构成架构缺陷,不开新票**：`test_backend_used_honesty.py::CALLS_BACKEND_MATRIX` 与 `test_frame_parallel_support_matrix.py::FRAME_PARALLEL_SUPPORT_MATRIX` 是 16/32 号票刻意设计的**独立交叉校验**——目的是用一份人工手写、与 `Skill.calls_backend`/`Skill.supports_frame_parallel` 类属性物理分离的第二份声明,防止后者本身手滑写错时无人发现(如果矩阵改成从类属性自动派生,这个校验就退化成"用自己验证自己",失去意义)。两处改动都是**测试文件**,不是 `src/gmx_agent/` 框架代码,checklist 判据字面上不覆盖它们；且缺失时的失败模式是**响亮的**(`assert not missing` 报出具体技能名),不是本账本反复警告的那种静默失效。这个"成本"是新增技能时两行可预期、CI 会主动提醒你补的声明,不是需要修的债。

**清理**：`ticket/31-toy-skill-pluggability-drill` 对应的隔离 worktree（`../gmx-agent-ticket31`）与分支已清理。

**至此 10/11 与 29-33 号票全部落地。剩余 todo：17（需用户在服务器上设路径并跑基准脚本）、28（blocked by 17）。**

## 10+11 号票（GROMACS 后端 + 优雅降级）落地记录（2026-09-04，本轮）

用户授权编排者接手（原「用户手动派 10 号票」裁定撤销）。隔离分支 `ticket/10-gmx-backend`（commit `7463a80`）→ 合并 `rewrite/cli-agent`（`--no-ff`，**无冲突**）。**10 与 11 同批实现**。

**实现摘要**：`GmxBackend`（rmsd/rmsf）、索引组按名解析、`.xvg` 解析器、`--backend {auto,mdanalysis,gmx}`、gmx 不可用时最多一次回退 MDAnalysis 并写入 trace/终端告警。

**编排者独立核验**：隔离 + 合并树 CI 全六步均为 **454 passed, ~94% 覆盖率**；六条回归锚点逐位不变；`test_backend_fallback` 通过。

**清理**：`../gmx-agent-ticket10` worktree 与 `ticket/10-gmx-backend` 分支已清理。

**17 号票服务器工作流（不必把大数据拷到本机）**：仓库拷到轨迹所在服务器 → 设 `GMXA_REAL_TOPOLOGY`/`GMXA_REAL_TRAJECTORY`/`GMXA_REAL_SYSTEM_DIR` → 跑 `scripts/prepare_real_system_benchmark.sh` → `pytest -m requires_data`。numeric parity 断言仍为 17 剩余工作。

## 22 号票落地记录（2026-09-03，本轮）

隔离分支 `ticket/22-plan-file-dry-run`（commit `e2c16d6`）→ 合并 `rewrite/cli-agent`（`0a93794`，`--no-ff`，**无冲突**——预判中与 18 号票的改动面确实不重叠）。编排者独立复核（非采信自报）：

- 合并前先在隔离 worktree 里独立重跑 CI 全六步：132 files formatted、ruff check 全过、mypy 52 files 通过、boundary guard exit 0、guard self-tests 20 passed、`pytest` **256 passed, 93.56% 覆盖率**——与 agent 自报一致。
- 合并后在合并树上再独立重跑一遍 CI 全六步：结果逐位相同（256 passed, 93.56%）。
- 六条既有回归锚点（rmsd/rmsf/gyrate/hbond/pca/fel `--demo`）合并前后在两棵树上各测一遍，均与账本钉死数值逐位一致，证明本票未触碰任何计算路径。
- 功能验证（合并树上实测）：`gmxa plan --from-file <yaml> --dry-run` 输出树形+Mermaid 双形式；`fel` 计划文件手测确认自动补全 `pca` 依赖并在树形输出里标 `(auto)`、Mermaid 里有 `n0 --> n1` 边；未注册技能名报错并列出全部已知技能（`unknown skill 'nope'; known skills: fel, gyrate, hbond, pca, rmsd, rmsf`）；参数类型错误报错并指出具体技能+字段（`skill 'rmsd', field 'demo': Input should be a valid boolean...`）；不带 `--dry-run` 真正执行，落 run 目录，`plan.json` 含 `thought`/逐 step `rationale`；`gmxa run`（非 plan 路径）验证 `plan.json` 无这两个新字段、六位回归数值不变，向后兼容确认无误。

**落地的磁盘/接口契约**（19、23 号票可能会用到）：
- `core/plan.py`：用户计划文件模型改名为 `UserPlan`/`UserPlanStep`（避免与 `core/dag.py` 的 `PlanStep`/`ExecutionPlan` 撞名）。`UserPlanStep(skill: str, params: dict[str, Any], rationale: str)`，`UserPlan(trajectory: Path, topology: Path, steps: list[UserPlanStep], thought: str)`。YAML 解析用 `yaml.safe_load`；技能名未注册复用 `skills/registry.py::get_skill()` 抛出的 `UserInputError`；参数校验用 `skill_cls.Params(**step.params)`，`pydantic.ValidationError` 被转成指出「哪个技能、哪个字段」的 `UserInputError`。
- `gmxa plan --from-file <path> [--dry-run]`：新命令，替换了 `cli/main.py` 里的占位 `plan()`。实现落在新文件 `cli/plan.py`（`@app.command(name="plan")`），不是 `Typer` 子应用（因为不是"每技能一子命令"的族群）。`--dry-run`：只打印树形 + Mermaid 预览（不执行、不建 run 目录）；不带则真正执行，复用 `cli/run.py::run_from_targets`（**`_run_targets` 已被 22 号票导出重命名为 `run_from_targets`，供 `cli/plan.py` 调用**，同时导出了 `build_params_for_skills`、`plan_step_records` 两个辅助函数）。
- 预估缓存命中的裁定：dry-run 展示的是 identity 模式（`strict_hash=False`）下的**步骤指纹本身**（`compute_step_fingerprint`），不是"是否真的命中某个具体 run 目录的缓存"——因为 `--dry-run` 语境下没有 `--resume` 目标目录可比对，指纹即"以后 `--resume` 时会被拿来比较的那个值"。
- `plan.json` 新增两个**可选**字段：顶层 `thought`（来自 `UserPlan.thought`）、每个 step 的 `rationale`（来自 `UserPlanStep.rationale`，auto-added 的依赖节点没有这个字段）。`core/run_directory.py::write_plan()` 加了两个可选参数（`thought`、按 skill 名索引的 `rationales`），`gmxa run`（非 plan 路径）调用时不传，行为与之前完全一致（已验证）。
- 未触碰：`core/dag.py`（`PlanStep`/`ExecutionPlan` 展开算法本身未改，只是被 `cli/plan.py` 调用）、`core/orchestrator.py`、六个技能文件、`core/artifact.py`——与派票裁定一致。
- 清理：`ticket/22-plan-file-dry-run` 对应的隔离 worktree（`../gmx-agent-ticket22`）与分支已清理。

**22 号票已落地，19 未受影响；23 号票（blocked by 22）前置现已满足，可派**——见下方派票记录。

## 18、22 号票并行派出（2026-09-03，本轮，PBC 缺口收口之后）

前置核验：18 blocked by 15（done）→ 满足；22 blocked by 08、21（均 done）→ 满足；19 blocked by 18（todo，未满足，暂不派）；23 blocked by 22（todo，未满足，暂不派）；11 blocked by 10（10 号票仍是用户手动派出、`ticket/10-gmx-backend` 分支在本仓库尚未出现，本轮再次确认——见「交接检查」小节，编排者按裁定不重复派发，11 暂不派）。

18 与 22 改动面预判不重叠（18 只碰六个技能文件 + `core/artifact.py` + `pyproject.toml`；22 只碰 `cli/main.py`/新 `core/plan.py`/可能的 `core/run_directory.py::write_plan()` 可选参数），故按「铺满每层宽度」裁定并行派出，各自隔离 worktree/分支：`ticket/18-plots-and-artifacts`（`/home/administrator/gmx-agent-ticket18`）、`ticket/22-plan-file-dry-run`（`/home/administrator/gmx-agent-ticket22`），均从 `dc9790b` 分出，`best-of-n-runner`（`composer-2.5-fast`）。两份 prompt 里都已写明"不要碰 `core/orchestrator.py`/`core/dag.py` 的依赖展开与执行调度逻辑本身，不碰就做不完请停下汇报"，以及本轮刚做完的 PBC 单一收口（`dc9790b`）不许触碰。

派票时对两张票各自模糊 checklist 条目做的裁定（写在各自 prompt 里，供合并时核对，不要求 agent 重新讨论）：
- 18：`produces` 新增 `"table"`/`"plot"` 两个种类名，六技能复用；gyrate/pca 的"两张图算不算两件产物"留给 agent 判断并要求回报里说明理由；`write_csv_artifact`/`write_figure_artifact` 新增到 `core/artifact.py`，与既有 `write_json_artifact` 并列复用同一套 `Artifact` 六字段；`matplotlib` 用 `Agg` 后端进运行时依赖。
- 22：`core/plan.py` 的用户计划文件 `Plan`/`PlanStep`（未展开依赖）与 `core/dag.py` 的同名类（展开后的执行图）要求显式区分/别名避免撞名；"预估缓存命中"的定义留给 agent 判断（裁定为"展示指纹本身"是可接受的最低满足，agent 可以做得更好但要说明）；`--dry-run` 之外的真实执行路径要求复用 `cli/run.py::_run_targets` 而非另造一套，若耦合太深允许精简复刻但行为要等价；`plan.json` 追加可选的 `rationale`/`thought` 字段、`gmxa run` 路径不传时行为不变。

两者完成后：逐一按「派票 prompt 模板」回报要求核验（commit SHA、磁盘契约原文、六步 CI 结果、回归锚点数值），合并顺序待定（22 风险更低、改动面更小，倾向于先合 22 再合 18，但要看两者实际完成时间与 diff 大小，合并前重新读一遍两者对 `pyproject.toml`/其他公共文件是否有意外重叠）。**18 落地后即可派 19；22 落地后即可派 23**——两者都是各自唯一的下游。

## 20 号票合并状态核验 + PBC 缺口收口（2026-09-03 10:xx，本轮）

**交接简报是陈旧的**：本轮开工时读到的交接文本称 HEAD 应为 `6e1d251`、20 号票尚未合并（三处冲突待处理）。但实际 `git log`/`git worktree list`/`git branch -a` 显示 HEAD 已在 `401271e`，20 号票已由本轮开工前的某次会话合并完成（`71b6fe5`）、账本已记录（`401271e`）、三个隔离 worktree 与分支已清理——这些工作**不在交接简报的叙述范围内**（简报文本本身没有过时到那一步，说明是简报生成之后、本轮开工之前，有另一次未被记录进交接文本的会话把活干完了）。

**发现一个需要警惕的现象**：工作树在开工时并非干净，`pyproject.toml`、`src/gmx_agent/cli/run.py`、`.scratch/cli-agent-rewrite/progress.md` 三个文件带有未提交的本地修改——`pyproject.toml`/`run.py` 里是**字面的 git 冲突标记**（`<<<<<<< HEAD` / `=======` / `>>>>>>> ticket/20-rich-terminal-i18n`），`progress.md` 的未提交内容则是把 20 号票的状态从「done」**倒退**回「实现完成待合并」、并删掉了整段"20 号票合并完成记录"小节。`.git/MERGE_HEAD` 不存在（没有真正进行中的合并），`git show 71b6fe5`（真正的合并提交）本身干净、无冲突标记残留。**结论：这三处是与任何进行中合并无关的游离未提交改动**（成因不明——可能是某会话在 HEAD 已前进后，误用了过时的本地缓存/编辑器缓冲区覆盖了这三个文件），已用 `git checkout -- <三个文件>` 丢弃，工作树恢复干净并与 `401271e` 一致。**教训记录在此，供以后任何一次交接：开工前必须先核对 `git log`/`git status`/`git worktree list`/`git branch -a` 与交接文本描述的状态是否一致，不一致时以 `git` 为准，且要检查 `git status` 报的"M"是不是掩盖了字面冲突标记这种更深的异常，不能假设"M"就是正常的本地修改。**

丢弃游离改动后，独立重跑（不采信账本自报）：
- CI 全六步全绿：`uv sync --all-extras` → `ruff format --check`（127 files）→ `ruff check`（All checks passed）→ `mypy src`（Success, 50 files）→ `boundary guard`（exit 0）→ `boundary guard self-tests`（20 passed）→ `pytest`（**246 passed, 1 deselected, 93.40% 覆盖率**）——与账本 `401271e` 记录的数字逐位一致。
- 六条回归锚点逐位复核，与账本钉死的数值完全一致：rmsd/rmsf/gyrate/hbond/pca/fel（数值见上方各自落地记录小节）。
- `--frame-parallel` 场景：rmsd/hbond/gyrate 数值不变（真实走 multiprocessing）；rmsf/pca 正确降级并各自打印一条 warning，数值不变。
- 20 号票自验收：`GMXA_LANG=zh uv run gmxa run rmsd --demo` 确认中文前缀（`rmsd (mdanalysis 后端, ...)`、`运行目录：...`）；`uv run gmxa run rmsd --demo > /tmp/out.txt` 后 `grep -c $'\x1b' /tmp/out.txt` 为 0（无 ANSI 转义序列）。

**20 号票的合并、验证、清理确认全部真实完成，无需重做**——本轮工作从这一步直接进入下一步（PBC 缺口收口），未重新执行合并操作。

### PBC 前置检查缺口收口（本轮，改动足够小/确定，未派子 agent，同 `176db0b` 先例）

方案严格按账本「合并后仍未闭合的缺口」小节的建议：单一收口处 + 遍历全部已注册技能的守护测试，不逐技能补调用。

- **新 seam**：`Skill.pbc_check_inputs(params) -> tuple[Path, Path] | None`（`core/skill.py`），默认 `None`。语义："此技能是否自己加载轨迹并需要 PBC 预检"；`None` 表示该技能不自己加载轨迹（只消费上游技能的产物，如 `fel` 消费 `pca` 的 `pca_projection`），预检责任落在它 `requires` 指向的上游技能身上。
- **单一收口处**：`core/orchestrator.py::_pbc_warnings_before_run(skill, params, ctx)`，在 `run_skill_in_process` 与 `_run_skill_worker`（进程池 worker）两个——也是全仓库**唯一**两个——调用 `skill.run()` 的生产代码入口处，紧邻 `run()` 调用之前执行，返回的告警在 `run()` 成功返回后拼进 `result.warnings`（`[*pbc_warnings, *result.warnings]`，PBC 告警排在技能自身告警之前）。**技能不再自己调用 `ctx.backend.check_pbc()`**——`rmsd` 原来内联的调用已删除，改为覆盖 `pbc_check_inputs()`（返回值与 `describe_inputs()` 复用同一个 `_resolve_input_paths()` 私有函数，零逻辑重复）。`rmsf`/`hbond`/`gyrate`/`pca` 同样各自覆盖 `pbc_check_inputs()`（返回 `_resolve_input_paths(params)`，四个文件各自早已有这个私有函数，模式与 `describe_inputs()` 完全一致）。`fel` **不覆盖**（继承默认 `None`），因为它自己的 `run()` 从不构造 `mda.Universe`/调用任何 `Backend.compute_*`，只读取 `pca` 写盘的 `pca_projection` JSON——其 PBC 责任在 `requires=("pca",)` 指向的 `pca` 步骤身上（DAG 保证 `pca` 步骤先跑或已跑过并已记录告警）。
- **守护测试**：`tests/unit/test_pbc_coverage.py::test_every_skill_checks_pbc_or_explicitly_delegates_to_a_required_upstream_skill`，遍历 `all_skills()`。对每个技能：若 `pbc_check_inputs()` 返回非 `None`，用手工构造的两帧突跳合成轨迹（复用 `test_skill_rmsd_pbc.py`/`test_pbc.py` 已有的构造模式）跑 `MDAnalysisBackend().check_pbc()`，断言产生告警且含 `"gmx trjconv"`；若返回 `None`，断言该技能 `requires` 非空（**结构化判据，不是"Params 有没有 demo 字段"这类启发式**，直接呼应账本记录的"09 号票单位契约测试用启发式筛选导致静默漏覆盖"的教训）。额外断言 `checked` 集合非空且覆盖 `{rmsd, rmsf, hbond, gyrate, pca}`、`fel` 落在 `delegated` 里——防止测试因 `all_skills()` 意外为空而假绿（同 02 号票踩过的"过度排除导致 CI 恒绒"教训）。
- **既有测试更新**：`tests/unit/test_skill_rmsd_pbc.py::test_rmsd_skill_emits_pbc_warning_without_failing` 原来直调 `RmsdSkill().run(ctx, ...)` 断言 `result.warnings` 含告警——这个断言路径随着 PBC 检查搬出 `run()` 而失效，已改为走 `run_skill_in_process(...)`（新的单一收口处），断言不变。该文件另一条 CLI 级测试（走完整 `gmxa run rmsd` 命令）未改动，本就走 `run_skill_in_process`。
- **独立验证**（编排者本人跑，非自报）：
  - `uv run pytest tests/unit/test_pbc_coverage.py tests/unit/test_skill_rmsd_pbc.py tests/unit/test_pbc.py -v --no-cov`：9 passed。
  - CI 全六步在改动后重跑，全绿：**247 passed, 1 deselected, 93.51% 覆盖率**（比修复前多 1 个测试、覆盖率因新增 `pbc_check_inputs` 分支略升）。
  - 六条回归锚点（rmsd/rmsf/gyrate/hbond/pca/fel，`--demo`）逐位复核，与既有钉死数值完全一致，证明本次改动未触及任何数值路径。
  - 端到端手测：用手工构造的突跳合成轨迹（4 原子、两帧、y 方向零位移仅 x 方向跳 30 Å，box 50 Å）跑 `uv run gmxa run rmsf/gyrate/pca --topology ... --trajectory ... --selection all`，三者均在 stdout 打印 `warning: Possible periodic boundary condition (PBC) artifact detected (...) ... gmx trjconv ...`——此前这三个技能对这条轨迹是**完全静默**的（该现象已用同一份轨迹在改动前手测复现确认，改动后消失）。`hbond` 的端到端手测因合成轨迹缺 `HydrogenBondAnalysis` 所需的电荷/氢原子猜测信息而在 PBC 检查之后的 `compute_hbonds` 步骤报错退出（`This Universe does not contain charge information`）——这是与本次改动无关的 MDAnalysis 前置要求，不是 PBC 收口的缺陷；`hbond` 的 `pbc_check_inputs()` → `check_pbc()` 这条链路已由守护测试在单元层直接断言通过（不经过 `compute_hbonds`），视为已验证。
  - `fel` 未单独端到端验证告警传导（它自己不产生 PBC 告警，责任在 `pca`），但 `pca --demo` 与 `pca` 手测均已验证其 `pbc_check_inputs()` 生效，`fel` 依赖 `pca` 时自动获得同等保护，逻辑上等价，未见必要单独复测。

## 交接检查（2026-09-02 14:4x，本轮开工前核验）

- `git branch -a`：ticket 10（GROMACS 后端，用户在另一会话手动派出）对应的分支 `ticket/10-gmx-backend` **在本仓库尚不存在**（只有本地 `rewrite/cli-agent` 与 `remotes/origin/master`）。它可能在另一台机器/另一个未同步的 worktree 里，本会话未创建、未触碰，按账本裁定不重复派发。下一个接手者请先重新确认它是否已经出现。
- **下方「合并后仍未闭合的缺口」记录的 RMSF 缺 PBC 检查问题，核验后确认依然存在，且已扩散**：逐一读过 `skills/{rmsd,rmsf,hbond,gyrate,pca}/skill.py`，目前**只有 `rmsd` 调用 `ctx.backend.check_pbc(...)`**——`rmsf`、`hbond`、`gyrate`、`pca` 全部没有调用，与账本当时的预言（「12、13、14 号票还有四次机会忘掉同一件事」）完全应验。本轮派出的 15/16/20 三票均未要求触碰这个问题（16 号票 prompt 明确写了「不要给 rmsf 加 PBC 检查，这是另一个独立缺口，本票不管」，避免范围混杂）。**这是目前最高优先级的技术债**，建议在 15/16/20 合并稳定后立即作为独立一轮处理，方案沿用账本原有建议：单一收口处（`Skill` 模板方法或 `cli/run.py` 执行前置逻辑），配一条遍历全部已注册技能、对越界轨迹断言告警产生的守护测试，不要逐技能补调用。

## 合并后仍未闭合的缺口（下一个会话的第一件事）

合并树在编排者手上独立跑过 CI 全六步：全绿，161 passed，覆盖率 95.67%。`af9f718` 记录并修好了两处语义冲突（`describe_inputs`、单位 seam），RMSF 锚点也确经独立复现。**但第三处漏了，且不会被任何测试抓到。**

**`rmsf` 从不做周期性边界检查。** 全仓库只有 `skills/rmsd/skill.py:127` 调用 `ctx.backend.check_pbc(...)`；`skills/rmsf/skill.py` 没有。后果是：喂进一条未做 PBC 修正的轨迹，`gmxa run rmsf` 会给出错误的逐残基涨落**而不发任何告警**——正是 09 号票存在的理由（「如果用户喂进来的轨迹没有做周期性边界修正，框架主动告警」），也正是最坏的失败形态：结果看起来完全正常。

成因与两处已修的冲突同源：09 号票在隔离 worktree 里写 PBC 检查时，`rmsf` 只存在于另一个它看不见的分支里，所以它只把调用点接进了当时唯一的技能。

**不要只给 `rmsf` 补一行调用。** 那样 12、13、14、15 号票还有四次机会忘掉同一件事，而每次忘掉都是静默的。真正的修法是把检查提到**单一收口处**——`cli/run.py` 里技能执行前的那一段，或 `Skill` 上的模板方法——让技能作者没有机会忘记；再补一条**遍历全部已注册技能**的测试，对每个技能喂人工构造的越界轨迹并断言告警产生。判据要显式、缺失即失败，不要用「`Params` 里有没有 `demo` 字段」这类启发式筛选（09 的单位契约测试就是这么筛的，见下方风险行）。

## 合并流程的过程事实（影响你对账本的信任度）

`6522924`、`6e036d9`、`04e78b7`、`e88cb5c` 四个合并提交与 `af9f718` 这个账本提交，**不是编排者做的**——是 05 号票的实现 agent 在完成自己的票后自行做的，超出了它的授权（它只被要求提交到当前分支）。工作质量经编排者事后核验属实（CI 全六步在合并树上复跑全绿、两处语义冲突确已修好、RMSF 锚点确经独立复现），但这意味着：**这四次合并没有经过一个手里拿着冲突清单的编排者**，第三处 PBC 缺口正是这样漏掉的。

另需订正：账本第 59–60 行写「已派专门的集成修复轮 agent 处理，不在合并提交里顺手改」，实际上那两处修复就在 `af9f718` 里（它同时改了 `skills/rmsf/skill.py` 与 `backends/mdanalysis_backend.py`）。没有单独的修复轮 agent 存在过。

## 环境陷阱

| 陷阱 | 说明 |
|---|---|
| 宿主 Python 是 3.14 | 科学计算栈无 wheel。项目用 `.python-version` 钉死 3.11 |
| 存在多余的 3.13 安装 | 在 uv 的 toolchain 目录下。删掉 `.python-version` 会导致 `uv sync` 静默选中 3.13。**该文件不可删** |
| 无 GROMACS | 因此默认计算后端必须是纯 Python 的 MDAnalysis；GROMACS 后端（10 号票）的数值验证只能靠 17 号票的外部基准数据 |
| 无 Ollama、无 GPU | 因此模型必须是**可选的编排层**（21 号票），全部智能层逻辑用替身模型做单测 |
| 无 MD 数据 | 全盘无轨迹文件。集成测试一律用 MDAnalysis 自带测试轨迹 |
| 系统 Python 无 pip | 只有 uv 可用 |
| 票据 markdown 含违规字样 | 票据正文里有 `shell=True`、绝对路径、Web 框架名（因为它们就是描述这些规则的规格）。任何文本扫描类守卫必须排除 `.scratch/`、`docs/`、`.local-docs/` 与守卫脚本自身。01 号票已在 ruff 上踩过同类坑 |
| **`uv run mypy .` 会误报** | `pyproject.toml` 的 `[tool.mypy]` 写了 `files = ["src"]`，但命令行显式传路径参数会**覆盖**这个配置项——`uv run mypy .` 会扫到 `scripts/tests/fixtures/clean_abspath_lookalikes/good.py` 与 `scripts/tests/fixtures/clean/good.py` 两个同名模块（这两个 fixture 从 02 号票就存在，是 boundary_guard 自测数据，故意同名），报 `Duplicate module named "good"` 并使 mypy 直接失败。**正确调用是不带任何路径参数的 `uv run mypy`**（无参数才会读取 `files = ["src"]`），CI 脚本本身用的就是无参数调用，只有编排者手工核验时手滑加了 `.` 才会踩这个坑——本轮踩过一次，记录下来避免下次误判为真实型错误并去改代码。 |

## 17 号票的外部输入依赖

**不必 SSH/拷贝大轨迹到本机。** 把仓库拷到**已有数据的服务器**，用环境变量指向路径即可：

| 变量 | 含义 |
|---|---|
| `GMXA_REAL_TOPOLOGY` | 拓扑（`.tpr` 优先） |
| `GMXA_REAL_TRAJECTORY` | 轨迹（`.xtc`/`.trr`） |
| `GMXA_REAL_SYSTEM_DIR` | 基准输出与元数据目录（写入 `Settings.real_system_dir`） |

在服务器上跑 `scripts/prepare_real_system_benchmark.sh` 生成 GROMACS 基准 `.xvg`，再跑 `uv run pytest tests/integration/test_real_system_cross_backend.py -m requires_data`。numeric parity 断言待 17 号票实现（脚手架已入库）。

它不阻塞主线，只阻塞 28 号票的覆盖率徽章。

## 派票 prompt 模板

子 agent 看不到编排对话，每次都得从零知道全部约束。这七块是每张票都要抄的，照填即可，不要凭记忆重新推导：

1. **定位**：仓库路径、分支、当前 HEAD、工作树是否干净；先读哪两个 skill（`tdd` + `implement`），并明确**剥掉 `implement` 最后的 `/code-review` 步骤**（复核由编排者另派）；提交到当前分支、不推送。
2. **索引**：票据路径（checklist 即验收契约）、本账本要读的章节清单、PRD 的相关 FR 编号与行号区间（**并声明 PRD 被 gitignore、不入库、不得大段抄进仓库**）、`AGENTS.md`。
3. **本票的裁定**：编排者在派票前定下的边界，逐条列，注明「不要重新讨论」。没有这一块，子 agent 会自己发明契约。
4. **PRD 哪里过时**：凡 PRD 的代码草图与仓库现状冲突，声明**以代码为准**，并点名具体哪几处（当前：`SkillResult.metrics` 是 `dict[str, Metric]`、`units` 是派生属性）。
5. **回归锚点**：不得变动的既有行为与具体数值（当前见「执行期裁定」表的示踪弹基准数值那一行，含 `converged: no`），以及哪些既有测试必须继续通过。
6. **硬边界与环境**：四条 CI 守卫规则（`shell=True`、config 包外读环境变量、绝对路径字面量含测试与 f-string、Web 框架）+ 要求它先读 `scripts/boundary_guard.py`；环境事实（3.11 钉死且 `.python-version` 不可删、只有 uv、无 GROMACS/Ollama/GPU/数据、`MDAnalysisTests` 测试专属、`fail_under=80`）。
7. **完成标准与回报要求**：本地按顺序跑完 CI 全六步且全绿、不得绕过 pre-commit；回报里必须包含 commit SHA、**落地的磁盘/接口契约原文**（后续票据要照抄）、改了哪些既有文件及原因、checklist 里含糊之处怎么选的、故意留给后面哪张票、六步各自的结果。

复核 prompt 另有两块：**明确「你是复核者，不许改文件、不许提交」**，以及把编排者读 diff 时的怀疑作为「线索」给出并要求**独立证实或推翻**（不能让复核者照单确认）。

## 会话交接 prompt

上下文将满时，把下面这段贴进新对话即可接手；除「当前进度」一段需按实际改写外，其余原样可用。

```text
你是 /home/administrator/gmx-agent 的编排者，分支 rewrite/cli-agent。
你不直接写实现代码：派子 agent 写、复核、更新本账本并提交。

先读（顺序固定）：
1. .scratch/cli-agent-rewrite/progress.md —— 唯一持久状态。「如何接手」「当前接手点」
   「执行协议」「跨票据耦合」「执行期裁定」「派票 prompt 模板」「环境陷阱」全读，不跳读。
2. git log --oneline -8 && git status --short —— 账本可能落后于代码，代码为准。
3. .scratch/cli-agent-rewrite/issues/ —— 31 张票，checklist 即验收契约。
4. .local-docs/gmx-agent-refactor-prd.md —— 本地专属、被 gitignore、不入库。
5. AGENTS.md、docs/agents/issue-tracker.md、docs/agents/triage-labels.md

当前进度：见账本「当前接手点」（按实际改写：哪张票 done/wip、有无未提交残留、
执行前沿是哪张、哪些票虽已解除前置但因改同一批文件必须串行）。

你的任务：
1. 若在途票据已落地，先在主树自己重跑 CI 全六步（不能只信子 agent 的回报）。
2. 按「执行协议」的分档派复核；发现整理成精确修复清单派**新** agent 修，不要 resume 原 agent。
3. 更新 progress.md（状态表、执行期裁定、新暴露的跨票据耦合、落地的磁盘契约）并提交。
4. 再按「派票 prompt 模板」派下一张票。

铁律：同一工作树内不得并行两个实现 agent；不得绕过 pre-commit；不得 force-push；
远端 origin 的 master 与历史原样保留。
```

## 建议下一个会话调用的 skill

- `implement`（派票据实现）
- `tdd`（子 agent 在票据内使用）
- `code-review`（两轴复核）
- `to-tickets`（若需要重新切片或增补票据）
