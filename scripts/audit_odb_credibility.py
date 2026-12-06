# -*- coding: utf-8 -*-
"""
Abaqus ODB 只读可信度验真脚本 v1.0（兼容 Abaqus Python 2.7 / 3.x）
===================================================================
v1.0 核心升级：
  1. odb.close() 放入 try/finally 防异常锁死；
  2. v.mises is not None 防混合模型（COH3D8/梁/弹簧）抛 TypeError 崩溃；
  3. 补全输出 ALLPW/ALLCW 罚函数功，修正 ETOTAL 漂移分母为 max(|ALLIE|,|ALLWK|,|E0|)；
  4. 时间序列对齐改用容差双指针匹配（避免纳秒级 round(t,12) 冲突）；
  5. 支持 --dynamic 开关（真实冲击/碰撞步免误报 ALLKE/ALLIE > 5%）；
  6. 明确 SUM(RF) 仅作支反力矢量和汇总（提示排除螺栓预紧参考节点内力与动力步惯性力），
     并自动检出 Cohesive 损伤变量（SDEG/STATUS/QUADSCRT）避免对胶层硬套 Mises。
用法：
    abaqus python audit_odb_credibility.py <path_to_job.odb> [--dynamic]
"""

from __future__ import print_function
import math
import os
import sys

try:
    from odbAccess import openOdb
    from abaqusConstants import INTEGRATION_POINT, ELEMENT_NODAL
except ImportError:
    sys.stderr.write('ERROR: 本脚本必须通过 `abaqus python audit_odb_credibility.py <job.odb>` 运行。\n')
    sys.exit(2)


def get_history_series(step, var_name):
    for rname, reg in step.historyRegions.items():
        if 'ASSEMBLY' in rname.upper() or 'WHOLE' in rname.upper():
            if var_name in reg.historyOutputs:
                return reg.historyOutputs[var_name].data, rname
    for rname, reg in step.historyRegions.items():
        if var_name in reg.historyOutputs:
            return reg.historyOutputs[var_name].data, rname
    return None, None


def max_ratio_after_startup(num_data, den_data, startup_frac=0.05):
    """采用双指针相对时间尺度自适应容差匹配时间序列，剔除加载初期 ALLIE < 5%*max(ALLIE) 尖峰。"""
    if not num_data or not den_data:
        return None, None
    max_den = max(abs(v) for _, v in den_data)
    if max_den < 1e-18:
        return None, None
    thresh = startup_frac * max_den
    t_span = max(abs(den_data[-1][0] - den_data[0][0]), abs(num_data[-1][0] - num_data[0][0]), 1e-12)
    best_r, best_t = 0.0, None
    matched = False
    j = 0
    n_den = len(den_data)
    for t_n, nv in num_data:
        while j + 1 < n_den and abs(den_data[j + 1][0] - t_n) <= abs(den_data[j][0] - t_n):
            j += 1
        t_d, dv = den_data[j]
        tol = 1e-9 * t_span + 1e-6 * max(abs(t_n), abs(t_d))
        if abs(t_d - t_n) > tol or abs(dv) < thresh:
            continue
        matched = True
        r = abs(nv) / abs(dv)
        if r >= best_r:
            best_r, best_t = r, t_n
    if not matched:
        return None, None
    return best_r, best_t


def audit_odb(odb_path, is_dynamic=False):
    try:
        odb = openOdb(path=odb_path, readOnly=True)
    except Exception as exc:
        msg = str(exc)
        if 'previous release' in msg.lower():
            print('[NEED_DATA] 该 ODB 由旧版本 Abaqus 生成，当前版本无法直接只读打开。')
            print('建议在不覆盖原件前提下先升级临时副本：')
            print('  abaqus upgrade -job tmp_odb_upgraded -odb "%s"' % odb_path)
            sys.exit(2)
        raise
    try:
        print('# Abaqus ODB 只读可信度验真报告 v1.0：`%s`' % os.path.basename(odb_path))
        if is_dynamic:
            print('- **模式**：真实动力学/冲击模式（`--dynamic`，放行高动能 `ALLKE/ALLIE`）')
        print('')

        energy_vars = ['ALLIE', 'ALLKE', 'ALLAE', 'ALLSD', 'ALLVD', 'ALLCD', 'ALLMW', 'ALLPW', 'ALLCW', 'ALLWK', 'ETOTAL']

        for sname, step in odb.steps.items():
            print('## Step: `%s`（总帧数: %d）' % (sname, len(step.frames)))
            series = {}
            for v in energy_vars:
                dat, _ = get_history_series(step, v)
                series[v] = dat

            allie = series.get('ALLIE')
            allwk = series.get('ALLWK')
            if allie:
                max_ie = max(abs(v) for _, v in allie)
                max_wk = max(abs(v) for _, v in allwk) if allwk else 0.0
                print('### 1. 能量平衡与人工耗散核查（`max|ALLIE| = %.4e`, `max|ALLWK| = %.4e`）' % (max_ie, max_wk))
                print('| 指标 | 实测最大占比（去初瞬） | 发生时刻 | 工程建议红线 | 判定 |')
                print('| :--- | :---: | :---: | :---: | :---: |')
                checks = [
                    ('ALLKE / ALLIE（动能比）', 'ALLKE', 0.05, '拟静态 < 5%（高精度 <1–2%）'),
                    ('ALLAE / ALLIE（沙漏伪应变能）', 'ALLAE', 0.05, '< 5%（且查局部 ELSET）'),
                    ('ALLSD / ALLIE（静力稳定阻尼）', 'ALLSD', 0.05, '< 5%（且查局部 VF）'),
                    ('ALLVD / ALLIE（体积/粘性耗散）', 'ALLVD', 0.05, '< 5%'),
                    ('ALLCD / ALLIE（损伤粘性正则化）', 'ALLCD', 0.05, '< 2%–5%'),
                    ('ALLMW / ALLIE（质量缩放功）', 'ALLMW', 0.05, '越低越好'),
                    ('ALLPW / ALLIE（接触罚函数功）', 'ALLPW', 0.02, '应趋近于 0（< 2%）'),
                    ('ALLCW / ALLIE（约束罚函数功）', 'ALLCW', 0.02, '应趋近于 0（< 2%）'),
                ]
                for label, key, lim, std_txt in checks:
                    dat = series.get(key)
                    if dat is None:
                        print('| %s | 未输出 | - | %s | ⚪ NEED_DATA |' % (label, std_txt))
                        continue
                    r, t_at = max_ratio_after_startup(dat, allie)
                    if r is None:
                        print('| %s | 分母近零/无对齐 | - | %s | ⚪ NEED_DATA |' % (label, std_txt))
                    else:
                        if key == 'ALLKE' and is_dynamic:
                            flag = '🟢 PASS（真实动力学允许高动能）'
                        else:
                            flag = '🔴 BLOCK' if r > lim * 2.0 else ('🟡 WARN' if r > lim else '🟢 PASS')
                        t_str = ('`%.4g`' % t_at) if (t_at is not None) else '-'
                        print('| %s | `%.2f%%` | %s | %s | %s |' % (label, r * 100.0, t_str, std_txt, flag))

                etot = series.get('ETOTAL')
                if etot:
                    e0 = etot[0][1]
                    scale_e = max(max_ie, max_wk, abs(e0))
                    if scale_e > 1e-18:
                        drift = max(abs(v - e0) for _, v in etot) / scale_e
                        flag = '🔴 BLOCK' if drift > 0.05 else ('🟡 WARN' if drift > 0.01 else '🟢 PASS')
                        print('| ETOTAL 总能量漂移（相对 max(IE,WK,E0)） | `%.2f%%` | 全时程 | < 1%% | %s |' % (drift * 100.0, flag))
                    else:
                        print('| ETOTAL 总能量漂移 | 能量尺度近零 | - | < 1% | ⚪ NEED_DATA |')
                else:
                    print('| ETOTAL 总能量漂移 | 未输出 | - | < 1% | ⚪ NEED_DATA |')
            else:
                print('- ⚪ **NEED_DATA**：本 Step 未找到 `ALLIE` 历史输出，无法自动校验能量比。')

            if len(step.frames) > 0:
                last_frame = step.frames[-1]
                print('')
                print('### 2. 末帧支反力汇总、应力外推与损伤核查（Frame %d, Time=%.5g）' % (last_frame.frameId, last_frame.frameValue))
                if 'RF' in last_frame.fieldOutputs:
                    rf_vals = last_frame.fieldOutputs['RF'].values
                    sx, sy, sz = 0.0, 0.0, 0.0
                    for fv in rf_vals:
                        d = fv.data
                        if len(d) >= 1:
                            sx += float(d[0])
                        if len(d) >= 2:
                            sy += float(d[1])
                        if len(d) >= 3:
                            sz += float(d[2])
                    rmag = math.sqrt(sx * sx + sy * sy + sz * sz)
                    print('- **全节点支反力矢量和汇总 `SUM(RF)`**：`Fx = %.4e`, `Fy = %.4e`, `Fz = %.4e`, `|F| = %.4e`' % (sx, sy, sz, rmag))
                    print('  - ⚠️ **平衡核验提示**：此处仅统计全节点 `RF` 之和，尚未自动扣除外部施加载荷；请在静力/准静态步对照 `|SUM(RF)+F_ext|/|F_ext| < 1e-3`，且含 `*PRE-TENSION SECTION` 时注意排除预紧参考节点内部轴力 `RF1`（真实动力步须计惯性力 Ma）。')
                else:
                    print('- ⚪ **NEED_DATA**：末帧未输出 `RF`，无法汇总支反力。')

                if 'S' in last_frame.fieldOutputs:
                    s_field = last_frame.fieldOutputs['S']
                    try:
                        ip_sub = s_field.getSubset(position=INTEGRATION_POINT)
                        ip_vals = [float(v.mises) for v in ip_sub.values if hasattr(v, 'mises') and v.mises is not None]
                        ip_max = max(ip_vals) if ip_vals else 0.0
                        en_sub = s_field.getSubset(position=ELEMENT_NODAL)
                        en_vals = [float(v.mises) for v in en_sub.values if hasattr(v, 'mises') and v.mises is not None]
                        en_max = max(en_vals) if en_vals else 0.0
                        if ip_max > 1e-12:
                            overshoot = (en_max - ip_max) / ip_max * 100.0
                            flag = '🟡 WARN（存在显著外推放大，严禁以节点外推峰值判屈服/破坏）' if overshoot > 10.0 else '🟢 PASS'
                            print('- **实体/壳积分点 vs 节点外推 Mises 对比**：积分点最大 `%.4g` vs 节点外推最大 `%.4g`（外推增幅 **`%+.2f%%`**）→ %s' % (ip_max, en_max, overshoot, flag))
                    except Exception as exc:
                        print('- ⚪ 积分点/外推对比跳过：%s' % str(exc))

                # 检测 Cohesive / 损伤状态变量（避免对胶层只看 Mises）
                dmg_found = [k for k in ('SDEG', 'QUADSCRT', 'MAXSCRT', 'STATUS') if k in last_frame.fieldOutputs]
                if dmg_found:
                    dmg_summary = []
                    for dk in dmg_found:
                        vals = [float(v.data) for v in last_frame.fieldOutputs[dk].values if v.data is not None]
                        if vals:
                            dmg_summary.append('%s=[%.4g, %.4g]' % (dk, min(vals), max(vals)))
                    print('- **检测到损伤/内聚力场变量（胶层严禁只看 Mises）**：`%s`' % ' | '.join(dmg_summary))
            print('')
    finally:
        odb.close()


def main():
    args = [a for a in sys.argv[1:] if not a.startswith('--')]
    flags = set(a for a in sys.argv[1:] if a.startswith('--'))
    if not args:
        sys.stderr.write('用法: abaqus python audit_odb_credibility.py <path_to_job.odb> [--dynamic]\n')
        sys.exit(2)
    odb_path = args[0]
    if not os.path.isfile(odb_path):
        sys.stderr.write('ERROR: 找不到 ODB 文件 %s\n' % odb_path)
        sys.exit(2)
    audit_odb(odb_path, is_dynamic=('--dynamic' in flags))


if __name__ == '__main__':
    main()
