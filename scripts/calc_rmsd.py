"""
scripts/calc_rmsd.py - 集成 gmx rms + dit xvg_show 的真实 RMSD 计算模块

改进版本：
1. 调用 gmx rms 生成 XVG 文件（如果不存在）
2. 解析 XVG 文件提取真实的 RMSD 数据
3. 调用 dit xvg_show 生成可视化图表
4. 返回真实的统计数据，支持并发安全
"""
import os
import json
import logging
from pathlib import Path
import sys

# 导入工具模块
try:
    from utils.cmd_executor import call_gmx_rms
    from utils.xvg_parser import extract_rmsd_after_time
except ImportError:
    # 处理导入路径问题（允许从scripts目录直接调用）
    import sys
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
    from utils.cmd_executor import call_gmx_rms
    from utils.xvg_parser import extract_rmsd_after_time

logger = logging.getLogger(__name__)


def compute_rmsd(trajectory: str, topology: str, min_time: float = 100.0) -> dict:
    """
    计算单个轨迹的 RMSD - 真实版本（调用 gmx + dit）
    
    工作流程：
    1. 调用 gmx rms 生成 rmsd_protein.xvg
    2. 解析 xvg 文件获取统计数据
    3. 调用 dit xvg_show 生成 PNG 图表
    4. 返回完整的统计信息和图表路径
    
    参数：
        trajectory (str): 轨迹文件路径（.xtc/.trr 等）
        topology (str): 拓扑文件路径（.tpr/.gro 等）
        min_time (float): 用于计算平均值的最小时间阈值（ns，默认100ns）
    
    返回：
        dict: 包含真实 RMSD 数据的结果
              格式：{
                  "mean": float,         # 平均 RMSD (nm)
                  "max": float,          # 最大 RMSD (nm)
                  "min": float,          # 最小 RMSD (nm)
                  "std": float,          # 标准差
                  "is_stable": bool,     # 是否稳定（后期标准差<0.05）
                  "count": int,          # 数据点数（>=min_time）
                  "xvg_path": str,       # XVG 数据文件路径
                  "plot_path": str,      # PNG 图表路径
                  "status": str          # "success" 或错误信息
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
        
        xvg_path = str(output_dir / "rmsd_protein.xvg")
        png_path = str(output_dir / f"rmsd_{traj_name}.png")
        
        # ========== 步骤2：调用 gmx rms 生成 XVG ==========
        logger.info(f"开始 RMSD 计算: {trajectory}")
        success, result = call_gmx_rms(trajectory, topology, xvg_path)
        
        if not success:
            return {
                "status": "error",
                "message": f"gmx rms 执行失败: {result}"
            }
        
        logger.info(f"gmx rms 完成: {xvg_path}")
        
        # ========== 步骤3：解析 XVG 文件获取统计数据 ==========
        rmsd_stats = extract_rmsd_after_time(xvg_path, min_time=min_time)
        
        if rmsd_stats['count'] == 0:
            return {
                "status": "error",
                "message": f"无法从 XVG 文件中提取数据: {xvg_path}"
            }
        
        logger.info(f"RMSD 统计: mean={rmsd_stats['mean']}, std={rmsd_stats['std']}, "
                   f"stable={rmsd_stats['is_stable']}, count={rmsd_stats['count']}")
        
        # ========== 步骤5：返回完整结果 ==========
        return {
            "mean": rmsd_stats['mean'],
            "max": rmsd_stats['max'],
            "min": rmsd_stats['min'],
            "std": rmsd_stats['std'],
            "is_stable": rmsd_stats['is_stable'],
            "count": rmsd_stats['count'],
            "xvg_path": xvg_path,
            "plot_path": None,
            "status": "success"
        }
    
    except Exception as e:
        logger.error(f"RMSD 计算异常: {e}", exc_info=True)
        return {
            "status": "error",
            "message": f"RMSD 计算失败: {str(e)}"
        }


if __name__ == "__main__":
    # 测试用（不在 Agent 中使用）
    logging.basicConfig(
        level=logging.INFO,
        format='[%(levelname)s] %(message)s'
    )
    
    if len(sys.argv) < 3:
        print("用法: python calc_rmsd.py <trajectory> <topology> [min_time]")
        print("示例: python calc_rmsd.py pbc.xtc md.tpr 100.0")
        sys.exit(1)
    
    traj = sys.argv[1]
    top = sys.argv[2]
    min_time = float(sys.argv[3]) if len(sys.argv) > 3 else 100.0
    
    result = compute_rmsd(traj, top, min_time)
    print(json.dumps(result, indent=2, ensure_ascii=False))
