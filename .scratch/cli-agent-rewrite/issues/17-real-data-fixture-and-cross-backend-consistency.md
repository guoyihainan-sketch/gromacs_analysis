# 17: 真实体系数据集与双后端数值一致性

**What to build:** 项目里有一个真实蛋白体系的小型数据集，以及一组用 GROMACS 原生命令在源机器上算出的基准结果。在这套数据上，**纯 Python 后端与 GROMACS 后端算出的数值在分级容差内一致**——这是「双后端」这个设计从口号变成可信事实的唯一途径。

没有这一票，「我做了双后端能力协商」这句话在面试里会被一个问题打穿：「那两个后端算出来的数不一样怎么办？你比对过吗？」

容差分级而非统一，因为氢键的判据定义在两套实现中本就不同，必须放宽并在文档中解释，而不是假装它们应该完全一致。

这些测试标记为需要外部数据，**默认跳过、不进 CI**，只在本地执行。

**Blocked by:** 10, 15（均已 done），以及服务器上数据路径 + GROMACS 基准输出到位（见下）

**Status:** ready-for-agent（脚手架：`scripts/prepare_real_system_benchmark.sh`、`tests/integration/test_real_system_cross_backend.py`；numeric parity 待实现）

## 外部输入依赖（服务器路径，不必拷到本机）

在**已有轨迹的服务器**上 clone 本仓库，设置：

- `GMXA_REAL_TOPOLOGY` — 拓扑文件绝对路径
- `GMXA_REAL_TRAJECTORY` — 轨迹文件绝对路径
- `GMXA_REAL_SYSTEM_DIR` — 基准输出目录（`Settings.real_system_dir` / `GMXA_REAL_SYSTEM_DIR`）

运行 `scripts/prepare_real_system_benchmark.sh` 生成 `benchmarks/*.xvg` 与 `system.meta.toml`，再跑 `uv run pytest tests/integration/test_real_system_cross_backend.py -m requires_data`。

| 项 | 要求 |
|---|---|
| 轨迹 | 一个蛋白体系，降采样至 200–500 帧，已做周期性边界修正 |
| 拓扑 | 对应的二进制运行输入文件（优先）加一份坐标文件与一份 PDB |
| 索引 | 索引文件（如有自定义组） |
| **基准结果** | 在源机器上用 GROMACS 原生命令逐项跑出的输出文件全部带回 |
| 体系元信息 | 残基数、原子数、模拟时长、时间步、力场、水模型、有无配体或金属、模拟温度 |

- [ ] 提供一个可直接粘贴到源机器执行的数据打包脚本，含降采样与基准计算
- [ ] 真实体系数据集入库且总体积不超过 50 MB
- [ ] RMSD 与回旋半径的双后端相对误差不超过 1%
- [ ] RMSF 的双后端相对误差不超过 2%
- [ ] 氢键计数的双后端相对误差不超过 5%，**且文档解释两套实现的判据定义差异**
- [ ] 索引组按名解析在真实索引文件上验证通过
- [ ] 这些测试带「需要外部数据」标记，默认跳过且不进 CI
- [ ] 体系元信息写入项目文档与测试断言
