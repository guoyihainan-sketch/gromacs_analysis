"""
tools/rmsf_tool.py - RMSF分析工具（集成真实gmx + dit）
"""
import os
import json
import logging
from langchain.tools import tool

logger = logging.getLogger(__name__)

@tool
def rmsf_analysis(trajectory: str, topology: str) -> str:
    """
    计算 RMSF（每个残基的均方涨落）。
    
    工作流程：
    1. 调用 gmx rmsf 生成 rmsf_protein.xvg
    2. 解析 xvg 文件获取统计数据
    3. 识别柔性区域（RMSF 高的位置）
    4. 调用 dit xvg_show 生成 PNG 图表
    5. 返回完整的统计信息、柔性区域和图表路径
    
    参数:
        trajectory: 轨迹文件路径 (如 pbc.xtc)
        topology: 拓扑文件路径 (如 md.tpr)
    
    返回:
        包含RMSF曲线数据、柔性区域、图表路径的JSON字符串
    """
    if not os.path.exists(trajectory):
        error_msg = f"轨迹文件不存在: {trajectory}"
        logger.error(error_msg)
        return json.dumps({"status": "error", "message": error_msg})
    
    if not os.path.exists(topology):
        error_msg = f"拓扑文件不存在: {topology}"
        logger.error(error_msg)
        return json.dumps({"status": "error", "message": error_msg})
    
    try:
        logger.info(f"开始RMSF分析: {os.path.basename(trajectory)}")
        
        # 调用真实的RMSF计算脚本（包含gmx + dit）
        from scripts.calc_rmsf import compute_rmsf
        result = compute_rmsf(trajectory, topology)
        
        # 检查计算是否成功
        if result.get("status") == "error":
            logger.error(f"RMSF计算失败: {result.get('message')}")
            return json.dumps(result)
        
        # 提取数据
        mean_rmsf = result.get("mean", "N/A")
        max_rmsf = result.get("max", "N/A")
        min_rmsf = result.get("min", "N/A")
        std_rmsf = result.get("std", "N/A")
        count = result.get("count", 0)
        flexible_regions = result.get("flexible_regions", [])
        plot_path = result.get("plot_path")
        xvg_path = result.get("xvg_path")
        
        # 生成用户友好的信息消息
        msg = f"✓ RMSF 计算完成\n"
        msg += f"  📊 分析残基数: {count}\n"
        msg += f"  📈 平均 RMSF: {mean_rmsf} nm\n"
        msg += f"  ⬆️  最大 RMSF: {max_rmsf} nm\n"
        msg += f"  ⬇️  最小 RMSF: {min_rmsf} nm\n"
        msg += f"  📐 标准差: {std_rmsf} nm\n"
        
        if flexible_regions:
            msg += f"  🔥 柔性区域 (高RMSF):\n"
            for region in flexible_regions:
                msg += f"    • {region}\n"
        
        if xvg_path:
            msg += f"  📄 XVG数据: {xvg_path}\n"
        if plot_path:
            msg += f"  📊 可视化图: {plot_path}"
        
        logger.info(f"RMSF分析完成: mean={mean_rmsf}, flexible_regions={len(flexible_regions)}")
        
        # 返回完整结果（JSON）供报告生成使用
        result["formatted_message"] = msg
        return json.dumps(result, ensure_ascii=False)
    
    except ImportError as e:
        error_msg = f"无法导入计算模块: {str(e)}"
        logger.error(error_msg)
        return json.dumps({"status": "error", "message": error_msg})
    except Exception as e:
        error_msg = f"RMSF计算异常: {str(e)}"
        logger.error(error_msg, exc_info=True)
        return json.dumps({"status": "error", "message": error_msg})
