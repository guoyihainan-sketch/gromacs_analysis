"""
utils/cmd_executor.py - 执行系统命令（gmx等）的工具模块
"""
import os
import subprocess
import logging

logger = logging.getLogger(__name__)

def run_command(cmd: str, cwd: str = None, timeout: int = 3600) -> (bool, str, str):
    """
    执行系统命令，返回成功/失败、stdout、stderr
    
    参数：
        cmd: 完整命令字符串
        cwd: 工作目录
        timeout: 超时时间（秒）
    
    返回：
        (success: bool, stdout: str, stderr: str)
    """
    try:
        result = subprocess.run(
            cmd,
            shell=True,
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=timeout
        )
        return result.returncode == 0, result.stdout, result.stderr
    except subprocess.TimeoutExpired:
        return False, "", f"命令执行超时（{timeout}秒）"
    except Exception as e:
        return False, "", str(e)


def call_gmx_rms(
    trajectory: str,
    topology: str,
    output_xvg: str = None,
    selection: str = "Protein",
    cwd: str = None
) -> (bool, str):
    """
    调用 gmx rms 生成 RMSD 数据
    
    参数：
        trajectory: 轨迹文件路径 (.xtc, .trr等)
        topology: 拓扑文件路径 (.tpr, .gro等)
        output_xvg: 输出文件路径（默认：轨迹目录/rmsd_protein.xvg）
        selection: 选择字符串（默认：Protein）
        cwd: 工作目录
    
    返回：
        (success: bool, output_path: str)
    """
    if not os.path.exists(trajectory):
        return False, f"轨迹文件不存在: {trajectory}"
    if not os.path.exists(topology):
        return False, f"拓扑文件不存在: {topology}"
    
    if not output_xvg:
        traj_dir = os.path.dirname(trajectory)
        output_xvg = os.path.join(traj_dir, "rmsd_protein.xvg")
    
    # 强制重新计算，删除旧的历史文件
    if os.path.exists(output_xvg):
        logger.info(f"删除已存在的RMSD旧文件，强制重新计算: {output_xvg}")
        try:
            os.remove(output_xvg)
        except OSError:
            pass
    
    cmd = f'gmx rms -f "{trajectory}" -s "{topology}" -o "{output_xvg}" -xvg none'
    # 自动回答gmx的交互式提示（Protein & Backbone）
    cmd = f'echo -e "1\\n4" | {cmd}'
    
    success, stdout, stderr = run_command(cmd, cwd)
    
    if success and os.path.exists(output_xvg):
        logger.info(f"gmx rms 执行成功: {output_xvg}")
        return True, output_xvg
    else:
        logger.error(f"gmx rms 执行失败: {stderr}")
        return False, stderr


def call_gmx_rmsf(
    trajectory: str,
    topology: str,
    output_xvg: str = None,
    selection: str = "Protein",
    cwd: str = None
) -> (bool, str):
    """
    调用 gmx rmsf 生成 RMSF 数据
    
    参数：
        trajectory: 轨迹文件路径
        topology: 拓扑文件路径
        output_xvg: 输出文件路径（默认：轨迹目录/rmsf_protein.xvg）
        selection: 选择字符串
        cwd: 工作目录
    
    返回：
        (success: bool, output_path: str)
    """
    if not os.path.exists(trajectory):
        return False, f"轨迹文件不存在: {trajectory}"
    if not os.path.exists(topology):
        return False, f"拓扑文件不存在: {topology}"
    
    if not output_xvg:
        traj_dir = os.path.dirname(trajectory)
        output_xvg = os.path.join(traj_dir, "rmsf_protein.xvg")
    
    # 强制重新计算，删除旧的历史文件
    if os.path.exists(output_xvg):
        logger.info(f"删除已存在的RMSF旧文件，强制重新计算: {output_xvg}")
        try:
            os.remove(output_xvg)
        except OSError:
            pass
    
    output_pdb = output_xvg.replace(".xvg", ".pdb")
    if os.path.exists(output_pdb):
        try:
            os.remove(output_pdb)
        except OSError:
            pass
            
    cmd = f'gmx rmsf -f "{trajectory}" -s "{topology}" -o "{output_xvg}" -oq "{output_pdb}" -res'
    cmd = f'echo -e "1\\n4" | {cmd}'
    
    success, stdout, stderr = run_command(cmd, cwd)
    
    if success and os.path.exists(output_xvg):
        logger.info(f"gmx rmsf 执行成功: {output_xvg}")
        return True, output_xvg
    else:
        logger.error(f"gmx rmsf 执行失败: {stderr}")
        return False, stderr


if __name__ == "__main__":
    # 测试
    logging.basicConfig(level=logging.INFO)
    
    # 示例
    traj = "./test/pbc.xtc"
    top = "./test/md.tpr"
    
    success, result = call_gmx_rms(traj, top)
    print(f"Success: {success}, Result: {result}")
    if success:
        pass
