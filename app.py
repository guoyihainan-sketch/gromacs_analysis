#!/usr/bin/env python
# -*- coding: utf-8 -*-

import os
# 抑制 Ollama 和 Chroma 调试日志及相关遥测
os.environ["OLLAMA_DEBUG"] = "0"
os.environ.setdefault("ANONYMIZED_TELEMETRY", "False")
os.environ.setdefault("CHROMA_TELEMETRY", "False")
os.environ.setdefault("CHROMA_TELEMETRY_ENABLED", "false")
os.environ.setdefault("POSTHOG_DISABLED", "1")
os.environ.setdefault("PYTHONWARNINGS", "ignore")

import sys
import warnings
import logging
import re
import argparse
import concurrent.futures
from pathlib import Path
from dotenv import load_dotenv

# 注册命令行参数
parser = argparse.ArgumentParser(description="分子动力学智能分析 Agent", add_help=True)
parser.add_argument('--ui', action='store_true', help="启动 Gradio Web 界面")
if '--help' in sys.argv or '-h' in sys.argv:
    parser.print_help()
    sys.exit(0)
args, unknown = parser.parse_known_args()

# 加载环境变量
load_dotenv()

# 彻底屏蔽大部分第三方库的日志
warnings.filterwarnings("ignore")
logging.getLogger().setLevel(logging.ERROR)
logging.getLogger("chromadb").setLevel(logging.CRITICAL)
logging.getLogger("chromadb.telemetry").setLevel(logging.CRITICAL)
logging.getLogger("posthog").setLevel(logging.CRITICAL)
logging.getLogger("langchain").setLevel(logging.ERROR)
logging.getLogger("urllib3").setLevel(logging.ERROR)
logging.getLogger("requests").setLevel(logging.ERROR)

project_root = Path(__file__).parent
sys.path.insert(0, str(project_root))

from langchain_community.llms import Ollama
from prompt_toolkit import prompt as pt_prompt
from prompt_toolkit.history import FileHistory

# 导入工具（完全移除 contact_analysis）
from tools import rmsd_analysis, rmsf_analysis
from rag.vector_store import get_vector_store
from rag.retriever import answer_with_rag, classify_input
from utils.report_generator import generate_report

# 禁用 Gradio 的版本更新警告和遥测
os.environ["GRADIO_ANALYTICS_ENABLED"] = "False"
import gradio as gr

# ============ 配置 ============
LLM_MODEL = os.getenv("LLM_MODEL", "qwen2.5:7b")
VECTOR_DB_PATH = str(Path(project_root) / os.getenv("VECTOR_DB_PATH", "chroma_db"))
KNOWLEDGE_BASE_PATH = str(Path(project_root) / os.getenv("KNOWLEDGE_BASE_PATH", "rag/knowledge_base"))

# ============ 初始化 ============
print("\n" + "="*50)
print("分子动力学智能分析Agent - 启动中...")
print("="*50)

# 初始化LLM
print("[LLM] 初始化模型: {}".format(LLM_MODEL))
llm = None
try:
    llm = Ollama(model=LLM_MODEL, temperature=0, top_p=0.9)
    print("✓ LLM 初始化成功")
except Exception as e:
    print("✗ LLM 初始化失败: {}".format(e))
    print("  提示: 确保Ollama已启动 (ollama serve > /dev/null 2>&1 &) 并已拉取模型")

# 初始化向量库 (RAG)
print("\n[RAG] 初始化向量库...")
vectordb = get_vector_store(VECTOR_DB_PATH, KNOWLEDGE_BASE_PATH)

# ============ 辅助函数 ============
def extract_all_paths(text: str, extensions: list) -> list:
    """
    使用鲁棒的正则表达式从文本中提取所有指定扩展名的文件路径，支持路径带或不带引号
    """
    paths = []
    # 构建扩展名组正则表达式: (\.xtc|\.trr|\.gro|\.pdb)
    ext_pattern = "|".join([ext.replace(".", r"\.") for ext in extensions])
    
    # 正则规则解说：
    # 匹配带引号的内容："..." 或 '...'
    # 或者是连续的非空白字符匹配到特定扩展名结尾
    pattern = re.compile(
        r'''
        (?:["']([^"']*(?:''' + ext_pattern + r'''))["']) |  # 匹配被引号包裹的路径
        ([^\s"']+(?:''' + ext_pattern + r'''))              # 匹配无引号且由非空白字符连接的路径
        ''', 
        re.VERBOSE | re.IGNORECASE
    )
    
    for match in pattern.finditer(text):
        # match.group(1) 捕获引号内的内容
        # match.group(2) 捕获无引号的内容
        path = match.group(1) or match.group(2)
        if path:
            path = path.strip()
            # 兼容缺少前导斜杠的系统绝对路径（如 home/...）
            if not (path.startswith('/') or path.startswith('./') or path.startswith('../')):
                if any(path.startswith(p) for p in ['home/', 'root/', 'var/', 'opt/', 'srv/']):
                    path = '/' + path
            if path not in paths:
                paths.append(path)
    return paths

def run_single_analysis(traj: str, top: str) -> str:
    """
    对单个轨迹/拓扑对执行分析，返回纯文本报告片段
    任务4: 统一错误处理：任何工具调用失败时，返回简洁的错误信息，不要中断整个流程，不要调用 generate_report。
    """
    print("[分析] 执行目标: 轨迹={}, 拓扑={}".format(traj, top))
    
    try:
        rmsd_result = rmsd_analysis.invoke({"trajectory": traj, "topology": top})
    except Exception as e:
        return "❌ 轨迹 {} 的 RMSD 分析异常出错: {}".format(traj, e)
        
    try:
        rmsf_result = rmsf_analysis.invoke({"trajectory": traj, "topology": top})
    except Exception as e:
         return "❌ 轨迹 {} 的 RMSF 分析异常出错: {}".format(traj, e)
    
    # 错误检查 (如果工具内部返回了错误信息)
    errors = []
    if isinstance(rmsd_result, dict) and "error" in rmsd_result: errors.append("RMSD: " + rmsd_result["error"])
    elif isinstance(rmsd_result, str) and ("error" in rmsd_result.lower() or "失败" in rmsd_result): errors.append("RMSD: " + rmsd_result)
    
    if isinstance(rmsf_result, dict) and "error" in rmsf_result: errors.append("RMSF: " + rmsf_result["error"])
    elif isinstance(rmsf_result, str) and ("error" in rmsf_result.lower() or "失败" in rmsf_result): errors.append("RMSF: " + rmsf_result)
    
    if errors:
        return "❌ 轨迹 {} 分析因底层工具错误失败:\n{}".format(traj, "\n".join(errors))
    
    # 生成报告 (修正了 Task 1 的参数报错问题)
    return generate_report(rmsd_result, rmsf_result, trajectory=Path(traj).name, topology=Path(top).name)

# ============ 核心处理函数 ============
def handle_qa(query: str) -> str:
    if vectordb is None or llm is None:
        return "RAG 系统或 LLM 未就绪。"
    return answer_with_rag(query, vectordb, llm)

def handle_analysis(user_input: str) -> str:
    if llm is None:
        return "LLM 未就绪。"

    traj_files = extract_all_paths(user_input, ['.xtc', '.trr', '.gro', '.pdb'])
    top_files  = extract_all_paths(user_input, ['.tpr', '.prmtop', '.gro'])
    
    if not traj_files or not top_files:
        return ("无法从输入中解析出轨迹与拓扑文件。\n"
                "提示: 请确保输入了完整的路径或保证格式正确。若路径中有空格，请使用引号包含路径。\n"
                "正确示例: 分析轨迹 \"/home/user/md 1.xtc\" 和拓扑 /home/user/md.tpr")
    
    # 自动配对
    max_len = max(len(traj_files), len(top_files))
    paired = []
    for i in range(max_len):
        traj = traj_files[i] if i < len(traj_files) else traj_files[-1]
        top  = top_files[i] if i < len(top_files) else top_files[-1]
        paired.append((traj, top))
    
    print("\n[分析] 共解析出 {} 个分析任务，准备并行处理...".format(len(paired)))
    
    reports = []
    # Task 9: 对多个轨迹-拓扑对的顺序循环改为使用 ThreadPoolExecutor 并发处理
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(4, len(paired) if len(paired) > 0 else 1)) as executor:
        futures = {executor.submit(run_single_analysis, traj, top): index for index, (traj, top) in enumerate(paired)}
        # 获取并发结果，并按照原始任务顺序组装
        results = [None] * len(paired)
        for future in concurrent.futures.as_completed(futures):
            idx = futures[future]
            try:
                results[idx] = future.result()
            except Exception as exc:
                results[idx] = "❌ 任务 {} 并发执行抛出异常: {}".format(idx+1, exc)
                
    # 过滤聚合结果
    reports = [res for res in results if res is not None]
    return "\n\n==================================================\n\n".join(reports)

def route_user_input(user_input: str) -> str:
    if not user_input.strip():
        return "请输入问题或分析请求。"
    input_type = classify_input(user_input)
    if input_type == "qa":
        return handle_qa(user_input)
    else:
        return handle_analysis(user_input)

# ============ Gradio 界面 (可选启动) ============
def launch_gradio():
    def chat(message, history):
        return route_user_input(message)

    with gr.Blocks(title="分子动力学智能分析 Agent", theme=gr.themes.Soft()) as demo:
        gr.Markdown("""
        # 🧬 分子动力学智能分析 Agent
        使用自然语言驱动分子动力学数据分析。
        ### 📖 使用示例
        **知识问答**  
        - 什么是 RMSD？
        **数据分析**（需提供文件路径）  
        - 分析轨迹 ./md.xtc 和拓扑 ./topol.tpr
        - 批量分析：`分析轨迹 ./md1.xtc ./md2.xtc 和拓扑 ./top1.tpr ./top2.tpr`
        """)
        gr.ChatInterface(
            fn=chat,
            examples=["什么是 RMSD？", "分析轨迹 ./md.xtc 和拓扑 ./topol.tpr"],
            title="对话区"
        )
    # 不显示 update 提示
    demo.launch(share=False, server_name="127.0.0.1", server_port=7860, show_api=False)

# ============ 启动 ============
if __name__ == "__main__":
    if args.ui:
        print("\n启动 Gradio UI 界面服务...")
        launch_gradio()
    else:
        print("\n" + "="*50)
        print("✓ 所有组件初始化完成！")
        print("进入命令行交互模式（输入 'exit' 退出）")
        print("Tip: 添加 --ui 参数可以启动 Web 界面")
        print("="*50)
        while True:
            try:
                user_input = pt_prompt("\n>>> ", history=FileHistory('.cli_history'))
                if user_input.strip().lower() in ['exit', 'quit']:
                    print("退出 Agent 👋")
                    break
                response = route_user_input(user_input)
                print("\n🤖 Agent 回答：\n" + "-"*40 + "\n" + response + "\n" + "-"*40)
            except KeyboardInterrupt:
                print("\n退出 Agent 👋")
                break
            except Exception as e:
                print("\n❌ 未知错误: {}".format(e))