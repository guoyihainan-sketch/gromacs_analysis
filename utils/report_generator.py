# -*- coding: utf-8 -*-
import json
import datetime

def generate_report(rmsd_out, rmsf_out, trajectory="unknown", topology="unknown"):
    """
    整合RMSD和RMSF的分析结果，生成纯文本报告。
    """
    
    try:
        rmsd_data = json.loads(rmsd_out) if isinstance(rmsd_out, str) else rmsd_out
        rmsf_data = json.loads(rmsf_out) if isinstance(rmsf_out, str) else rmsf_out
    except Exception as e:
        return u"报告生成失败：解析工具输出时出错 - {}".format(e)

    # 初始化报告
    report_lines = [
        u"分子动力学模拟轨迹分析总结报告",
        u"",
        u"模拟轨迹文件: {}".format(trajectory),
        u"系统拓扑文件: {}".format(topology),
        u"报告生成时间: {}".format(datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')),
        u"",
        u"--------------------------------------------------",
        u"",
        u"1. 整体构象稳定性分析 (RMSD)"
    ]
    
    conclusions = []

    # 1. RMSD 分析
    if "error" in rmsd_data:
        report_lines.append(u"错误: RMSD计算失败: {}".format(rmsd_data['error']))
        conclusions.append(u"结构稳定性: RMSD分析失败，无法评估。")
    else:
        avg_rmsd = rmsd_data.get('mean', 0)
        is_stable = rmsd_data.get('is_stable', False)
        
        report_lines.append(u"平均 RMSD: {:.3f} nm".format(float(avg_rmsd)))
        report_lines.append(u"稳定状态: {}".format(u'系统已达到平衡，结构稳定' if is_stable else u'系统具有较高柔性或未完全平衡'))
        
        if is_stable:
            report_lines.append(u"解读: 整体构象在模拟过程中保持稳定，没有发生剧烈的解折叠或大规模结构变化。")
            conclusions.append(u"结构稳定性: 体系在模拟过程中达到平衡，RMSD 值稳定，说明蛋白质结构已趋于稳定。")
        else:
            report_lines.append(u"解读: 系统可能存在固有柔性、多构象状态，或者模拟时间不足以使体系达到完全平衡。")
            conclusions.append(u"结构稳定性: 体系尚未完全平衡或存在内在柔性，建议根据研究目的决定是否延长模拟。")

    report_lines.extend([u"", u"--------------------------------------------------", u"", u"2. 局部残基柔性分析 (RMSF)", u""])

    # 2. RMSF 分析
    if "error" in rmsf_data:
        report_lines.append(u"错误: RMSF计算失败: {}".format(rmsf_data['error']))
        conclusions.append(u"蛋白柔性: RMSF分析失败，无法评估。")
    else:
        flexible_regions = rmsf_data.get('flexible_regions', [])
        if flexible_regions:
            report_lines.append(u"识别出以下高柔性残基区域 (RMSF > {} nm):".format(rmsf_data.get('threshold_nm', 0.25)))
            for region in flexible_regions:
                # 兼容灵活格式
                if isinstance(region, dict):
                    report_lines.append(u"残基 {}-{}".format(region.get('start', ''), region.get('end', '')))
                else:
                    report_lines.append(u"{}".format(region))
            report_lines.append(u"解读: 上述高柔性区域通常对应于蛋白质表面的Loop区、无规则卷曲或蛋白的柔性铰链，可能在底物结合或别构效应中发挥重要作用。")
            conclusions.append(u"蛋白柔性: 识别到 {} 个高柔性区域，可能与蛋白功能相关。".format(len(flexible_regions)))
        else:
            report_lines.append(u"未识别到显著的高柔性区域。")
            report_lines.append(u"解读: 体系整体相对刚性，残基波动处于正常范围内。")
            conclusions.append(u"蛋白柔性: 蛋白整体呈现较强刚性，未发现极端高柔性区域。")

    # 综合结论
    report_lines.extend([u"", u"--------------------------------------------------", u"", u"综合结论", u""])
    for conclusion in conclusions:
        report_lines.append(conclusion)

    return u"\n".join(report_lines)
