# 32: 技术债清理轮 1（批量复核遗留，正确性优先子集）

**背景：** 27 号票落地后账本记录了一份「待处理技术债」清单（DAG 调度双实现死代码、五技能输入解析样板重复、指纹计算三处重复、无 `--resume` 自动缓存扫描缺失、CLI 配置层未接进 `gmxa run`、gyrate 串并一致性测试未走真实并行后端、PCA 绕过 backend capability 声明却仍上报 `backend_used`、08 号票并行加速验收断言硬编码常数、`cli/run.py` 单文件四职责过重）。本票**只处理其中风险可控、范围明确的子集**；其余（输入解析样板重构、CLI 配置层接入、自动缓存扫描、`cli/run.py` 拆分）留给后续单独一票，理由：那些是更大的架构/产品决策，塞进同一票会放大合并冲突面与复核难度。

**What to build：**

1. **DAG 双实现统一（已升级为活跃 bug，不只是死代码清理）**：编排者复核时发现 `core/orchestrator.py::execute_execution_plan`（27 号票的 `gmxa benchmark` 在用，**不是死代码**）与 `cli/run.py::_execute_plan`（`gmxa run` 在用）是两套独立维护的"逐层执行"循环。前者从未被 15 号票的跨层 `ArtifactStore` 累积修复触达——它调用 `execute_plan_layer()` 时从不传 `upstream_artifacts=`/`upstream_fingerprints=`（顶层 `execute_execution_plan` 函数体内的调用点缺这两个关键字参数）。后果：`gmxa benchmark --skills fel`（或任何依赖链非空的技能组合）会因为 `fel` 步骤拿不到 `pca` 的产物而失败——目前不活跃只是因为 `DEFAULT_CROSS_TASK_SKILLS = ("rmsd", "rmsf", "gyrate", "hbond")` 恰好互相独立，用户传 `--skills fel,pca` 或 `--skills fel` 就会踩中。
   要求：让 `execute_execution_plan` 内部像 `cli/run.py::_execute_plan` 一样，逐层累积已完成步骤的 `Artifact` 与 fingerprint 并传给下一层。**优先方案**：把 `cli/run.py::_execute_plan` 里"跨层累积"那段逻辑上提/复用到 `execute_execution_plan`，让 `_execute_plan` 直接调用它（消灭重复实现），而不是在两处分别维护同一段累积逻辑——但如果两者在"失败/阻塞步骤记录"、"CLI 侧的进度打印/spinner 钩子"等方面耦合太深难以合并，允许保留两个函数但让 `execute_execution_plan` 内部正确实现累积，并写清楚理由。两种方向都要在回报里说明取舍。
2. **PCA `backend_used` 诚实性**：`pca` 技能不走 `Backend.compute_pca`（14 号票已记录：PCA 直接调用 `MDAnalysis.analysis.pca.PCA`，`core/capability.py` 未新增枚举成员），但 `SkillResult.backend_used` 仍原样上报 `ctx.backend.name`（如 `"mdanalysis"`），给读者一个"这条能力经过了后端能力协商"的假象。要求：明确该字段在此情形下的诚实语义（例如仍报 `ctx.backend.name` 但需要在字段/文档层面说明"仅表示该 run 选择的默认后端，不代表 pca 真的调用了它"，或者改为报一个能反映"内建直调"事实的值）——具体方案留给实现者判断并在回报里说明理由，但**不得静默保持现状**，必须有一个明确决定+落地。
3. **08 号票的并行加速验收断言硬编码常数**：找到 08 号票落地时写的"跨任务并行总耗时明显低于串行之和"这类验收断言（在 `tests/unit/test_orchestrator.py`、`tests/unit/test_cli_run_dag.py`、`tests/integration/` 下搜索 `sleep`/`ProcessPoolExecutor`/耗时比较相关测试），确认是否真的拿两次实测耗时做比较，还是用了一个硬编码的时间常数当替身。若是后者，改为真实测量对比（两个 sleep 尽量短、有容忍度的相对比较，避免 CI 抖动导致 flaky）。
4. **gyrate 串并一致性测试未走真实并行后端**：13 号票落地记录提到"串行/分块聚合数值一致性经 `np.allclose` 验证（3 段切分 vs 整段串行）"——检查该测试是否真的调用了 `GyrateAnalysis.run(backend="multiprocessing", ...)`，还是只手工切分数据模拟"并行"而从未让 MDAnalysis 真正跑 multiprocessing backend。若是后者，补一个真正调用 `backend="multiprocessing"` 的一致性测试（复用 16 号票已验证过的"`--frame-parallel` 场景下 gyrate 数值与串行逐位一致"的实测方式）。

**Blocked by：** 无（前置票据均已 done）

**Status：** ready-for-agent

**边界（写死，不要重新讨论）：**
- 不碰：五技能的输入解析样板重构、CLI 配置层接入 `gmxa run`、无 `--resume` 时的自动缓存扫描、`cli/run.py` 的四职责拆分——这些留给下一票（33 号，届时开）。
- 不改变任何既有回归锚点数值（rmsd/rmsf/gyrate/hbond/pca/fel `--demo`）——本票是清理与诚实性修复，不是算法改动。若第 2 项的方案选择改变了 `backend_used` 字段的**取值**（不是数值指标），需要在回报里列出所有因此变化的既有测试断言，并同步更新它们（不是绕过）。
- 若发现某一项在深入调查后判定"当前实现已经是对的，账本记录有误"（例如第 3、4 项经核实并非硬编码/并非绕过真实并行），如实回报、不用编造改动去凑"完成四项"。

**完成标准**：CI 全六步全绿；六条回归锚点数值不变；`gmxa benchmark --skills fel --workers 1,2` 手测能跑通（验证第 1 项修复，这是此前必然失败的场景）。
