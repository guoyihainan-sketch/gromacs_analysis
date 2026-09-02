# 01: 项目骨架与可安装性

**What to build:** 陌生人在一台干净的机器上克隆本仓库，用 `uv sync` 建好环境，执行 `gmxa --version` 得到版本号。这是整个项目「一键安装」承诺的最小可验证形态。

此票只交付空壳 CLI 与工程基线，不含任何分析能力。

**Blocked by:** None (can start immediately)

**Status:** ready-for-agent

**PRD:** G5、FR-TEST-1

- [ ] `uv sync` 在 Python 3.11 干净环境成功，产出锁文件
- [ ] `uv run gmxa --version` 返回 0 并打印版本号
- [ ] `uv run gmxa --help` 列出子命令占位
- [ ] 声明 `requires-python = ">=3.11,<3.14"`（系统 3.14 上科学计算栈无 wheel）
- [ ] CLI 入口点通过打包元数据暴露，非脚本路径调用
- [ ] ruff（format + check）、mypy、pytest、pytest-cov、pre-commit 全部配置就绪且在空代码上通过
- [ ] 测试目录分三层（单元 / 集成 / 验证），验证层带 `requires_data` marker 并默认跳过
- [ ] 大文件 pre-commit 钩子生效，阻止 >1MB 二进制入库
- [ ] `.gitignore` 拦截模型权重、向量库、轨迹文件、run 产物、本地配置
