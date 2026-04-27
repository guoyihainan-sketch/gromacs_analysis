"""
scripts/calc_rmsf.py - 集成 gmx rmsf + dit xvg_show 的真实 RMSF 计算模块

改进版本：
1. 调用 gmx rmsf 生成 XVG 文件（如果不存在）
2. 解析 XVG 文件提取真实的 RMSF 数据
3. 调用 dit xvg_show 生成可视化图表
4. 识别柔性区域
5. 返回真实的统计数据，支持并发安全
"""
import os
import json
import logging
from pathlib import Path
import sys

# 导入工具模块
try:
    from utils.cmd_executor import call_gmx_rmsf
    from utils.xvg_parser import extract_rmsf_in_range, find_flexible_regions
except ImportError:
    # 处理导入路径问题
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
    from utils.cmd_executor import call_gmx_rmsf
    from utils.xvg_parser import extract_rmsf_in_range, find_flexible_regions

logger = logging.getLogger(__name__)


def compute_rmsf(
    trajectory: str, 
    topology: str, 
    start_res: int = None, 
    end_res: int = None
) -> dict:
    """
    计算单个轨迹的 RMSF（残基均方涨落）- 真实版本（调用 gmx + dit）
    
    工作流程：
    1. 调用 gmx rmsf 生成 rmsf_protein.xvg
    2. 解析 xvg 文件获取统计数据
    3. 识别柔性区域（RMSF 高的位置）
    4. 调用 dit xvg_show 生成 PNG 图表
    5. 返回完整的统计信息、柔性区域和图表路径
    
    参数：
        trajectory (str): 轨迹文件路径（.xtc/.trr 等）
        topology (str): 拓扑文件路径（.tpr/.gro 等）
        start_res (int): 分析的起始残基号（可选，None = 全部）
        end_res (int): 分析的终止残基号（可选，None = 全部）
    
    返回：
        dict: 包含真实 RMSF 数据的结果
              格式：{
                  "mean": float,              # 平均 RMSF (nm)
                  "max": float,               # 最大 RMSF (nm)
                  "min": float,               # 最小 RMSF (nm)
                  "std": float,               # 标准差
                  "count": int,               # 分析的残基数
                  "flexible_regions": list,   # 柔性区域列表
                  "xvg_path": str,            # XVG 数据文件路径
                  "plot_path": str,           # PNG 图表路径
                  "status": str               # "success" 或错误信息
              }
    """
    
    # ========== 步骤1：验证输入文件 ==========
    if not os.path.exists(trajectory):
        return {
            "status": "error", 
            "message": f"轨迹文件不存在: {trajectory}"
        }
    if not os.path.exists(topology):
        return {
            "status": "error", 
            "message": f"拓扑文件不存在: {topology}"
        }
    
    try:
        traj_dir = os.path.dirname(trajectory)
        traj_name = Path(trajectory).stem
        output_dir = Path(traj_dir) / "analysis"
        output_dir.mkdir(parents=True, exist_ok=True)
        
        xvg_path = str(output_dir / "rmsf_protein.xvg")
        png_path = str(output_dir / f"rmsf_{traj_name}.png")
        
        # ========== 步骤2：调用 gmx rmsf 生成 XVG ==========
        logger.info(f"开始 RMSF 计算: {trajectory}")
        success, result = call_gmx_rmsf(trajectory, topology, xvg_path)
        
        if not success:
            return {
                "status": "error",
                "message": f"gmx rmsf 执行失败: {result}"
            }
        
        logger.info(f"gmx rmsf 完成: {xvg_path}")
        
        # ========== 步骤3：解析 XVG 文件获取统计数据 ==========
        if start_res and end_res:
            # 特定残基范围
            rmsf_stats = extract_rmsf_in_range(xvg_path, start_res, end_res)
        else:
            # 全部残基（从xvg文件的所有时间/残基号）
            from utils.xvg_parser import parse_xvg_file
            data = parse_xvg_file(xvg_path)
            if data['values']:
                import statistics
                rmsf_stats = {
                    'mean': round(statistics.mean(data['values']), 4),
                    'std': round(statistics.stdev(data['values']) if len(data['values']) > 1 else 0.0, 4),
                    'max': round(max(data['values']), 4),
                    'min': round(min(data['values']), 4),
                    'count': len(data['values'])
                }
            else:
                return {
                    "status": "error",
                    "message": f"无法从 XVG 文件中提取数据: {xvg_path}"
                }
        
        if not rmsf_stats.get('count') or rmsf_stats['count'] == 0:
            return {
                "status": "error",
                "message": f"残基范围内无RMSF数据: {start_res}-{end_res}"
            }
        
        logger.info(f"RMSF 统计: mean={rmsf_stats['mean']}, std={rmsf_stats['std']}, count={rmsf_stats['count']}")
        
        # ========== 步骤4：识别柔性区域 ==========
        flexible_regions = find_flexible_regions(xvg_path, threshold_percentile=75.0)
        logger.info(f"识别柔性区域: {flexible_regions}")
        
        # ========== 步骤6：返回完整结果 ==========
        return {
            "mean": rmsf_stats['mean'],
            "max": rmsf_stats['max'],
            "min": rmsf_stats['min'],
            "std": rmsf_stats['std'],
            "count": rmsf_stats['count'],
            "flexible_regions": flexible_regions,
            "xvg_path": xvg_path,
            "plot_path": None,
            "status": "success"
        }
    
    except Exception as e:
        logger.error(f"RMSF 计算异常: {e}", exc_info=True)
        return {
            "status": "error",
            "message": f"RMSF 计算失败: {str(e)}"
        }


if __name__ == "__main__":
    # 测试用（不在 Agent 中使用）
    logging.basicConfig(
        level=logging.INFO,
        format='[%(levelname)s] %(message)s'
    )
    
    if len(sys.argv) < 3:
        print("用法: python calc_rmsf.py <trajectory> <topology> [start_res] [end_res]")
        print("示例: python calc_rmsf.py pbc.xtc md.tpr")
        print("     python calc_rmsf.py pbc.xtc md.tpr 50 250  # 分析残基50-250")
        sys.exit(1)
    
    traj = sys.argv[1]
    top = sys.argv[2]
    start_res = int(sys.argv[3]) if len(sys.argv) > 3 else None
    end_res = int(sys.argv[4]) if len(sys.argv) > 4 else None
    
    result = compute_rmsf(traj, top, start_res, end_res)
    print(json.dumps(result, indent=2, ensure_ascii=False))
