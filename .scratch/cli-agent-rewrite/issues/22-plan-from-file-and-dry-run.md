# 22: 执行计划的文件通道与 `--dry-run`

**What to build:** 用户写一份计划文件（要分析哪条轨迹、跑哪些能力、各用什么参数），执行 `gmxa plan --from-file <文件> --dry-run`，终端打印出这份计划展开后的完整执行图——包含框架**自动补全的依赖节点**、每一步选定的后端、以及预估哪些步骤会命中缓存。加上 `--dry-run` 就只打印不执行。

刻意先做文件通道而非自然语言通道：这让「编排」这件事**在完全没有语言模型的情况下就可演示**。这条命令不需要任何分子动力学数据、不需要 GROMACS、不需要推理服务，却能把整个项目最核心的设计一屏展示完——它是 README 里最值钱的一张截图，不该被模型可用性卡住。

计划的数据结构是本票要确立的决策，用代码表达比散文精确：

```python
class PlanStep(BaseModel):
    skill: str
    params: dict[str, Any]
    rationale: str

class Plan(BaseModel):
    trajectory: Path
    topology: Path
    steps: list[PlanStep]
    thought: str
```

**Blocked by:** 08, 21

**Status:** ready-for-agent

**PRD:** FR-LLM-2、FR-CLI-5、FR-CLI-2

- [ ] `gmxa plan --from-file <文件> --dry-run` 在**无推理服务**环境下返回 0 并打印执行图
- [ ] 执行图以树形与 Mermaid 两种形式输出，后者可直接贴进 Markdown 渲染
- [ ] 执行图中明确标出哪些节点是框架自动补全的依赖
- [ ] 每一步标出选定的后端与预估的缓存命中情况
- [ ] `--dry-run` 只打印不执行；去掉该开关则按图执行
- [ ] 计划文件中出现未注册的能力名时，报用户输入错误并列出全部可用能力名
- [ ] 计划文件中的参数不符合该能力参数模型时，报用户输入错误并指出具体字段
- [ ] 计划落盘进 run 目录的执行计划元数据
