# 03: 示踪弹 —— `gmxa run rmsd --demo` 打印 RMSD 数值

**What to build:** 用户在一台**既没有 GROMACS、也没有 Ollama、也没有自己的轨迹文件**的机器上执行 `gmxa run rmsd --demo`，终端打印出 RMSD 的均值、极值、标准差与收敛判定。

这是整个项目的示踪弹：它一次打穿配置、错误分类、结构化日志、Skill 契约、注册表、计算后端、CLI 参数映射七层，但只打穿一条最窄的路。产物落盘与 run 目录留给下一票，此票结果只进终端。

`--demo` 使用计算库自带的测试轨迹，因此不需要任何外部数据。

Skill 契约是本票要确立的核心决策，用代码表达比散文精确：

```python
class Skill(ABC):
    name: ClassVar[str]
    description: ClassVar[str]
    requires: ClassVar[tuple[str, ...]] = ()
    produces: ClassVar[tuple[str, ...]]
    Params: ClassVar[type[BaseModel]]
    version: ClassVar[str] = "1"
    required_capabilities: ClassVar[frozenset[Capability]] = frozenset()

    @abstractmethod
    def run(self, ctx: SkillContext, params: BaseModel) -> SkillResult: ...
```

`SkillResult` 必须携带 `metrics`、`units`、`warnings`、`duration_s`、`backend_used`、`cache_hit`。`units` 字段是后续单位契约的自证机制，此票即引入。

**Blocked by:** 01

**Status:** ready-for-agent

**PRD:** FR-CORE-1..5、FR-SKILL-2/3、FR-BE-1/2/4、FR-ANA-1、FR-CLI-1

- [ ] `gmxa run rmsd --demo` 返回 0 并打印 RMSD 的均值、最大值、最小值、标准差、帧数
- [ ] 全程不需要 GROMACS、不需要 Ollama、不需要网络
- [ ] Skill 的参数模型自动映射为 CLI 选项，名称、类型、默认值、帮助文本全部来自参数模型的字段声明，**不存在手写的重复定义**
- [ ] 参数模型每个字段的帮助文本非空，且写明了默认值的出处
- [ ] 传入不存在的轨迹路径时，得到一行可操作的人话提示，**不出现 traceback**
- [ ] 内部错误场景下用户看到一行人话加一个 trace_id，完整堆栈只进日志文件；`--verbose` 可显示堆栈
- [ ] 四类异常（用户输入 / 后端 / LLM / 内部）与其归类函数就位，每类有单测
- [ ] 结构化日志写入文件为 JSON lines，终端为彩色可读格式，每条含 trace_id
- [ ] 后端抽象声明能力集合，Skill 声明所需能力，二者在启动时校验
- [ ] 单元测试覆盖率 ≥80%，集成测试跑通 demo 链路
- [ ] 补上覆盖率门槛（01 号票故意未设，留给本票）

## 从 01 号票结转

- 01 号票的占位命令只输出人话、不带 trace_id。经裁定，「尚未实现」不属于运行时错误，trace_id 约定与错误分类模型一起在**本票**落地。本票需确保真实错误路径带 trace_id。
- 01 号票把 `run` 实现为扁平命令。本票需把它改造为带子命令的命令组（`run rmsd`），这是对既有结构的**破坏性改动**而非单纯新增，需预留时间。
- 机器上存在一个多余的 Python 3.13 安装，`.python-version` 已钉死 3.11 以防 `uv sync` 误选，**不要删除该文件**。
