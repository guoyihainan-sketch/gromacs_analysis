"""
utils/xvg_parser.py - 解析GROMACS XVG格式文件
"""
import os
from typing import List, Tuple, Dict
import logging

logger = logging.getLogger(__name__)


def parse_xvg_file(xvg_path: str) -> Dict[str, any]:
    """
    解析XVG文件，提取时间和数值列
    
    参数：
        xvg_path: XVG文件路径
    
    返回：
        {
            'times': [float, ...],       # 时间列表
            'values': [float, ...],      # 数值列表
            'title': str,                # 数据标题
            'x_label': str,              # X轴标签
            'y_label': str               # Y轴标签
        }
    """
    result = {
        'times': [],
        'values': [],
        'title': '',
        'x_label': 'Time',
        'y_label': 'Value'
    }
    
    if not os.path.exists(xvg_path):
        logger.error(f"XVG文件不存在: {xvg_path}")
        return result
    
    try:
        with open(xvg_path, 'r') as f:
            data_started = False
            
            for line in f:
                line = line.strip()
                
                # 跳过空行和注释
                if not line or line.startswith('#'):
                    continue
                
                # 解析元数据
                if line.startswith('@'):
                    parts = line.split(None, 1)
                    if len(parts) == 2:
                        key, value = parts[0][1:], parts[1].strip().strip('"')
                        
                        if key == 'title':
                            result['title'] = value
                        elif key == 'xaxis' or key == 'xlabel':
                            result['x_label'] = value
                        elif key == 'yaxis' or key == 'ylabel':
                            result['y_label'] = value
                elif line.startswith('&'):
                    continue
                else:
                    # 解析数据行
                    parts = line.split()
                    if len(parts) >= 2:
                        try:
                            time = float(parts[0])
                            value = float(parts[1])
                            result['times'].append(time)
                            result['values'].append(value)
                        except (ValueError, IndexError):
                            pass
        
        logger.info(f"成功解析XVG文件: {xvg_path}, 数据点数: {len(result['times'])}")
        return result
    
    except Exception as e:
        logger.error(f"解析XVG文件失败: {e}")
        return result


def extract_rmsd_after_time(xvg_path: str, min_time: float = 100.0) -> Dict:
    """
    从RMSD XVG文件中提取指定时间后的RMSD值
    
    参数：
        xvg_path: rmsd.xvg文件路径
        min_time: 最小时间阈值（ns），默认100ns
    
    返回：
        {
            'mean': float,    # 平均RMSD (nm)
            'std': float,     # 标准差
            'max': float,     # 最大值
            'min': float,     # 最小值
            'count': int,     # 数据点数
            'is_stable': bool # 是否稳定
        }
    """
    data = parse_xvg_file(xvg_path)
    
    if not data['times'] or not data['values']:
        return {
            'mean': None,
            'std': None,
            'max': None,
            'min': None,
            'count': 0,
            'is_stable': False
        }
    
    # 过滤时间>=min_time的数据
    filtered_values = [
        v for t, v in zip(data['times'], data['values'])
        if t >= min_time
    ]
    
    if not filtered_values:
        logger.warning(f"没有时间>={min_time}ns的RMSD数据")
        filtered_values = data['values']  # 降级：使用全部数据
    
    # 计算统计值
    import statistics
    mean_val = statistics.mean(filtered_values)
    std_val = statistics.stdev(filtered_values) if len(filtered_values) > 1 else 0.0
    
    # 后期数据的标准差小于0.05 nm认为稳定
    late_count = max(1, len(filtered_values) // 4)  # 最后1/4的数据
    late_values = filtered_values[-late_count:]
    late_std = statistics.stdev(late_values) if len(late_values) > 1 else 0.0
    
    return {
        'mean': round(mean_val, 4),
        'std': round(std_val, 4),
        'max': round(max(filtered_values), 4),
        'min': round(min(filtered_values), 4),
        'count': len(filtered_values),
        'is_stable': late_std < 0.05
    }


def extract_rmsf_in_range(xvg_path: str, start_res: int, end_res: int) -> Dict:
    """
    从RMSF XVG文件中提取指定残基范围的RMSF值
    
    参数：
        xvg_path: rmsf.xvg文件路径
        start_res: 起始残基号
        end_res: 终止残基号
    
    返回：
        {
            'mean': float,    # 范围内平均RMSF (nm)
            'std': float,     # 标准差
            'max': float,     # 最大值
            'min': float,     # 最小值
            'count': int      # 范围内残基数
        }
    """
    data = parse_xvg_file(xvg_path)
    
    if not data['times'] or not data['values']:
        return {
            'mean': None,
            'std': None,
            'max': None,
            'min': None,
            'count': 0
        }
    
    # RMSF XVG文件中：times = 残基号，values = RMSF值
    filtered_values = [
        v for t, v in zip(data['times'], data['values'])
        if start_res <= t <= end_res
    ]
    
    if not filtered_values:
        logger.warning(f"没有残基在{start_res}-{end_res}范围内的RMSF数据")
        return {
            'mean': None,
            'std': None,
            'max': None,
            'min': None,
            'count': 0
        }
    
    import statistics
    mean_val = statistics.mean(filtered_values)
    std_val = statistics.stdev(filtered_values) if len(filtered_values) > 1 else 0.0
    
    return {
        'mean': round(mean_val, 4),
        'std': round(std_val, 4),
        'max': round(max(filtered_values), 4),
        'min': round(min(filtered_values), 4),
        'count': len(filtered_values)
    }


def find_flexible_regions(xvg_path: str, threshold_percentile: float = 75.0) -> List[str]:
    """
    识别XVG数据中的高柔性区域
    
    参数：
        xvg_path: rmsf.xvg文件路径
        threshold_percentile: 百分位数阈值（默认75%，即RMSF值高于75%的为柔性）
    
    返回：
        [
            "残基 1-5",
            "残基 45-50",
            ...
        ]
    """
    data = parse_xvg_file(xvg_path)
    
    if not data['times'] or not data['values']:
        return []

    # 对重复残基号做聚合，避免多链/重复编号导致区间倒序
    residue_map = {}
    for res_num, rmsf_val in zip(data['times'], data['values']):
        res_id = int(res_num)
        residue_map.setdefault(res_id, []).append(rmsf_val)

    residues = sorted(residue_map.keys())
    residue_values = [sum(residue_map[r]) / len(residue_map[r]) for r in residues]
    if not residue_values:
        return []

    # 计算百分位阈值
    sorted_values = sorted(residue_values)
    idx = int((max(0.0, min(100.0, threshold_percentile)) / 100.0) * (len(sorted_values) - 1))
    threshold = sorted_values[idx]

    # 识别连续高RMSF区间
    flexible = []
    in_region = False
    region_start = None
    prev_res = None

    for res_id, rmsf_val in zip(residues, residue_values):
        if rmsf_val >= threshold:
            if not in_region:
                in_region = True
                region_start = res_id
        else:
            if in_region:
                region_end = prev_res if prev_res is not None else region_start
                flexible.append(f"残基 {region_start}-{region_end}")
                in_region = False
        prev_res = res_id

    if in_region:
        region_end = prev_res if prev_res is not None else region_start
        flexible.append(f"残基 {region_start}-{region_end}")
    
    return flexible


if __name__ == "__main__":
    # 测试
    logging.basicConfig(level=logging.INFO)
    
    rmsd_xvg = "./test/rmsd_protein.xvg"
    
    if os.path.exists(rmsd_xvg):
        print("=== 解析RMSD ===")
        rmsd_data = extract_rmsd_after_time(rmsd_xvg)
        print(rmsd_data)
