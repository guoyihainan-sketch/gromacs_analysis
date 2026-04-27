"""
rag/retriever.py - RAG检索和生成答案
从向量库中检索相关文档，传给LLM生成答案
"""
import json
from typing import Optional

def answer_with_rag(query: str, vectordb, llm) -> str:
    """
    使用RAG流程回答用户问题：
    1. 从向量库中检索Top-3最相关文档
    2. 构建提示词（含上下文）
    3. 调用LLM生成答案
    """
    if vectordb is None:
        return "错误：向量库未初始化"
    
    try:
        # 第一步：检索相关文档（Top-3）
        docs = vectordb.similarity_search(query, k=3)
        
        if not docs:
            return "抱歉，我的知识库中没有相关信息。"
        
        # 第二步：构建上下文
        context = "\n".join([
            f"【来源】{doc.metadata.get('source', '未知')}\n{doc.page_content}"
            for doc in docs
        ])
        
        # 第三步：构建提示词
        prompt = f"""你是一个分子动力学领域的专家助手。基于以下知识库内容，简洁地回答用户的问题。

【知识库内容】
{context}

【用户问题】
{query}

【回答】
请基于上述知识库内容进行回答。如果知识库内容不足以回答，请说"根据现有知识库，无法完全回答"。
"""
        
        # 第四步：调用LLM
        response = llm.invoke(prompt)
        return response
    
    except Exception as e:
        return f"生成答案时出错: {str(e)}"

def classify_input(user_input: str) -> str:
    """
    分类用户输入：是"知识问答"还是"数据分析"
    
    返回:
        "qa" - 知识问答（使用RAG）
        "analysis" - 数据分析（使用Agent或工具）
    """
    user_input_lower = user_input.lower()
    
    # 要求：同时包含轨迹和拓扑扩展名，或是明确有两类文件类型
    traj_exts = ['.xtc', '.trr', '.gro', '.pdb']
    top_exts = ['.tpr', '.prmtop', '.gro']
    
    has_traj = any(ext in user_input_lower for ext in traj_exts)
    has_top = any(ext in user_input_lower for ext in top_exts)
    
    if has_traj and has_top:
        return "analysis"
        
    # 如果仅包含普遍关键词，不带文件，当作qa（这样会让LLM提示用户或者解释概念）
    # 如果用户明确想问如何使用，LLM也可以利用历史或默认行为回答。
    
    # 再检查问答关键词
    qa_keywords = [
        "什么是", "定义", "解释", "怎么", "如何理解", 
        "概念", "公式", "意思", "含义", "为什么", "介绍"
    ]
    for kw in qa_keywords:
        if kw in user_input:
            return "qa"
    
    # 默认：如果无法确定有具体的文件交给我们分析，就当作 QA。
    return "qa"