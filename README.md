# 分子动力学智能分析 Agent (MD Agent)

基于自然语言驱动的分子动力学（MD）轨迹数据分析流水线。本工具利用 LangChain、RAG 与大语言模型（如 Qwen2.5），深度融合了底层的 GROMACS 分析工具（RMSD、RMSF），实现自动提取分析参数并按批次生成纯文本报告的功能。

## 🎯 核心功能
1. **纯自然语言指令**：不需要背诵复杂的 `gmx` 命令，直接输入"分析轨迹 ./md.xtc 和拓扑 ./md.tpr" 即可自动识别相关文件路径（支持自动解析引号、空格）。
2. **知识问答 RAG**：内置了 MD 领域关键术语（如 RMSD、RMSF 的物理意义）知识库。
3. **双层并行加速架构**：针对计算生物学的大规模轨迹和多任务场景：
   - 顶层使用 `ThreadPoolExecutor` 对多个轨迹-拓扑对进行批处理并发调度。
   - 核心任务调度 GROMACS 时，支持底层 C++ OpenMP 线程并行 (`-ntomp`)。
4. **多模型与私有化策略**：基于 `.env` 配置本地 Ollama 模型，全程保障数据隐私；同时也兼容配置 DeepSeek 等云端 API 进行推理。

## 🚀 快速启动

### 第一步：环境与依赖
系统推荐 Python >= 3.8：
```bash
pip install -r requirements.txt
```

### 第二步：配置文件
在项目根目录复制一份环境变量模板：
```bash
cp .env.example .env
```
根据需要编辑 `.env` 中的 `LLM_MODEL`、`LOCAL_MODEL_PATH` 等路径。

### 第三步：运行与交互
1. **纯命令行交互模式 (CLI)**：极简的控制台环境。过滤了不需要的报错警告，干净美观。
```bash
python app.py
```
若需查看帮助手册：
```bash
python app.py --help
```

2. **Web 界面模式 (Gradio)**：可视化浏览器交互。
```bash
python app.py --ui
```

## 🛠️ 测试运行示例

**知识问答示例**：
- "什么是RMSD？"
- "请解释一下什么是RMSF及高柔性片段的意义。"

**数据分析示例**：
- 结构化输入分析："计算 ./trj1.xtc 配合 ./top1.tpr 的柔性与稳定度"
- **批量并发分析**："分析轨迹 '/path/to/md/trj1.xtc' './trj2.xtc' 和拓扑 /path/to/md/top1.tpr ./top2.tpr"
- 系统将自动提取成两组任务，挂载到线程池中异步并发运行。若运行出现底层错误，将独立报告错误，不会阻塞整体程序的响应。

## 📄 许可证
本项目采用 [MIT License](LICENSE)（具体视您的实际开源协议而定）。

---

> [!NOTE] 附加说明
> - 如果项目包含如 `hfd.sh`, `ollama_install.sh` 等脚本，这些是辅助工具，但不强制使用。
