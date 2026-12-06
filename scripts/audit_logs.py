#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Abaqus 求解日志 (.sta / .msg / .dat / .log) 只读诊断脚本 v1.0
============================================================
v1.0 核心升级：
  1. 支持直接传入作业目录（自动定位 .sta 或最新日志文件）与 GB18030 中文编码兼容；
  2. 兼容 Windows (.exe) 与 Linux/HPC（无后缀）进程名；
  3. 拆开识别 packager_dp/sp 与 explicit_dp/sp，精准拦截误用 double=explicit；
  4. 多分析步 Explicit 按 Step 累加总增量步数（修复多步重置计数漏报）；
  5. 彻底解耦 .sta 依赖：无 .sta 时单独 .msg/.dat/.log 报错同样触发 🔴 BLOCK。
用法：
    python3 audit_logs.py <path_to_job.sta_or_prefix_or_dir>
"""

import argparse
import os
import re
import sys


def open_text_smart(path):
    for enc in ('utf-8-sig', 'utf-8', 'gb18030'):
        try:
            with open(path, 'r', encoding=enc) as f:
                f.read(4096)
            return open(path, 'r', encoding=enc, errors='replace')
        except UnicodeDecodeError:
            continue
    return open(path, 'r', encoding='latin-1', errors='replace')


def resolve_job_files(target):
    p = os.path.abspath(target)
    if os.path.isdir(p):
        # 在目录下自动挑选最近修改的 .sta，若无则找 .msg / .dat / .log
        for ext in ('.sta', '.msg', '.dat', '.log'):
            cands = [os.path.join(p, fn) for fn in os.listdir(p) if fn.lower().endswith(ext)]
            if cands:
                cands.sort(key=lambda x: os.path.getmtime(x), reverse=True)
                p = cands[0]
                break
    base, ext = os.path.splitext(p)
    prefix = base if ext.lower() in ('.sta', '.msg', '.dat', '.log', '.inp', '.odb') else p
    files = {}
    for e in ('sta', 'msg', 'dat', 'log'):
        cand = f'{prefix}.{e}'
        if os.path.isfile(cand):
            files[e] = cand
    return prefix, files


def parse_sta(path):
    info = {
        'mode': 'UNKNOWN',
        'completed': False,
        'aborted': False,
        'std_step_max_inc': {},
        'total_std_inc': 0,
        'cutbacks': 0,
        'first_cutback': None,
        'exp_total_inc': 0,
        'exp_last_inc': 0,
        'min_explicit_dt': None,
        'thick_reduce': 0,
        'last_line': '',
    }
    std_row = re.compile(r'^\s*(\d+)\s+(\d+)\s+(\d+)(U)?\s+(\d+)\s+(\d+)\s+(\d+)\s+([0-9.eE+-]+)\s+([0-9.eE+-]+)\s+([0-9.eE+-]+)')
    exp_row = re.compile(r'^\s*(\d+)\s+([0-9.eE+-]+)\s+([0-9.eE+-]+)\s+[0-9:]+\s+([0-9.eE+-]+)')
    crit_dt_row = re.compile(r'^\s*(\d+)\s+(\d+)\s+([0-9.]+E[+-]\d+)\s+([0-9.]+E[+-]\d+)\s*$', re.IGNORECASE)

    with open_text_smart(path) as f:
        for raw in f:
            s = raw.strip()
            if not s:
                continue
            info['last_line'] = s
            up = s.upper()
            if 'ABAQUS/STANDARD' in up:
                info['mode'] = 'STANDARD'
            elif 'ABAQUS/EXPLICIT' in up:
                info['mode'] = 'EXPLICIT'
            if 'THE ANALYSIS HAS COMPLETED SUCCESSFULLY' in up:
                info['completed'] = True
            if 'HAS NOT BEEN COMPLETED' in up or 'ABORTED' in up or 'EXITED WITH AN ERROR' in up:
                info['aborted'] = True
            if 'WARNELEMGCONTTHICKREDUCE' in up or 'CONTACT THICKNESS HAS BEEN REDUCED' in up:
                info['thick_reduce'] += 1

            # Explicit 步切换检测：新步开始时增量号可能重置为 0
            if info['mode'] == 'EXPLICIT' and ('STEP' in up and 'ORIGIN' in up or 'INCREMENT' in up and 'STEP TIME' in up):
                if info['exp_last_inc'] > 0:
                    info['exp_total_inc'] += info['exp_last_inc']
                    info['exp_last_inc'] = 0

            m_crit = crit_dt_row.match(raw)
            if m_crit and info['mode'] == 'EXPLICIT':
                dt = float(m_crit.group(3))
                if dt > 0 and (info['min_explicit_dt'] is None or dt < info['min_explicit_dt']):
                    info['min_explicit_dt'] = dt
                continue

            m_std = std_row.match(raw)
            if m_std:
                if info['mode'] == 'UNKNOWN':
                    info['mode'] = 'STANDARD'
                step, inc, att, uflag = int(m_std.group(1)), int(m_std.group(2)), int(m_std.group(3)), m_std.group(4)
                info['std_step_max_inc'][step] = max(info['std_step_max_inc'].get(step, 0), inc)
                if uflag == 'U':
                    info['cutbacks'] += 1
                    if info['first_cutback'] is None:
                        info['first_cutback'] = f'Step {step}, Inc {inc}, Attempt {att}U (dt={m_std.group(10)})'
                continue

            m_exp = exp_row.match(raw)
            if m_exp and info['mode'] == 'EXPLICIT':
                inc = int(m_exp.group(1))
                dt = float(m_exp.group(4))
                # 若增量号回退说明进入新 Step，累加前一步增量总数
                if inc < info['exp_last_inc']:
                    info['exp_total_inc'] += info['exp_last_inc']
                info['exp_last_inc'] = inc
                if dt > 0 and (info['min_explicit_dt'] is None or dt < info['min_explicit_dt']):
                    info['min_explicit_dt'] = dt

    info['exp_total_inc'] += info['exp_last_inc']
    info['total_std_inc'] = sum(info['std_step_max_inc'].values())
    return info


def parse_msg_or_dat(path):
    res = {
        'errors': [],
        'warnings_count': 0,
        'sdi_count': 0,
        'eq_iter_count': 0,
        'zero_pivots': [],
        'neg_eig_counts': [],
        'overconstraints': 0,
        'overclosures': 0,
        'thick_reduce': 0,
    }
    zp_re = re.compile(r'(ZERO PIVOT|NUMERICAL SINGULARITY).*', re.IGNORECASE)
    neg_re = re.compile(r'SYSTEM MATRIX HAS\s+(\d+)\s+NEGATIVE EIGENVALUE', re.IGNORECASE)

    with open_text_smart(path) as f:
        for ln, raw in enumerate(f, 1):
            s = raw.strip()
            up = s.upper()
            if '***ERROR:' in up:
                if len(res['errors']) < 12:
                    res['errors'].append((ln, s[:180]))
            elif '***WARNING:' in up:
                res['warnings_count'] += 1
            if 'SEVERE DISCONTINUITY ITERATION' in up:
                res['sdi_count'] += 1
            if 'EQUILIBRIUM ITERATION' in up:
                res['eq_iter_count'] += 1
            if zp_re.search(s):
                if len(res['zero_pivots']) < 8:
                    res['zero_pivots'].append((ln, s[:180]))
            m_neg = neg_re.search(s)
            if m_neg:
                res['neg_eig_counts'].append(int(m_neg.group(1)))
            if 'OVERCONSTRAINT' in up or 'CONSTRAINT CHAIN' in up:
                res['overconstraints'] += 1
            if 'OVERCLOSURE' in up and 'PRESSURE-OVERCLOSURE' not in up and not up.startswith('*'):
                res['overclosures'] += 1
            if 'WARNELEMGCONTTHICKREDUCE' in up or 'CONTACT THICKNESS HAS BEEN REDUCED' in up:
                res['thick_reduce'] += 1
    return res


def parse_log(path):
    """兼容 Windows (.exe) 与 Linux/HPC 无后缀进程名，严格拆分 packager 与 explicit 精度。"""
    res = {
        'packager_dp': False,
        'packager_sp': False,
        'explicit_dp': False,
        'explicit_sp': False,
        'errors': [],
        'completed': False,
    }
    re_pkg_dp = re.compile(r'\bPACKAGE_DP(\.EXE)?\b', re.IGNORECASE)
    re_pkg_sp = re.compile(r'\bRUN\s+PACKAGE(\.EXE)?\b', re.IGNORECASE)
    re_exp_dp = re.compile(r'\bEXPLICIT_DP(\.EXE)?\b', re.IGNORECASE)
    re_exp_sp = re.compile(r'\bRUN\s+EXPLICIT(\.EXE)?\b', re.IGNORECASE)

    with open_text_smart(path) as f:
        for ln, raw in enumerate(f, 1):
            s = raw.strip()
            up = s.upper()
            if re_pkg_dp.search(s):
                res['packager_dp'] = True
            if re_pkg_sp.search(s):
                res['packager_sp'] = True
            if re_exp_dp.search(s):
                res['explicit_dp'] = True
            if re_exp_sp.search(s):
                res['explicit_sp'] = True
            if ('EXITED WITH ERRORS' in up or 'ERROR:' in up or 'TRACEBACK' in up or 'UNICODEENCODEERROR' in up):
                if 'WARNING' not in up and len(res['errors']) < 6:
                    res['errors'].append((ln, s[:180]))
            if 'COMPLETED' in up and 'ANALYSIS' in up:
                res['completed'] = True
    return res


def main():
    ap = argparse.ArgumentParser(description='Abaqus .sta/.msg/.dat/.log 求解日志只读诊断工具 v1.0')
    ap.add_argument('target', help='.sta 文件路径、作业前缀或作业目录')
    args = ap.parse_args()

    prefix, files = resolve_job_files(args.target)
    if not files:
        sys.stderr.write(f'ERROR: 未在 {prefix} 找到 .sta/.msg/.dat/.log 文件\n')
        sys.exit(2)

    sta = parse_sta(files['sta']) if 'sta' in files else None
    msg = parse_msg_or_dat(files['msg']) if 'msg' in files else None
    dat = parse_msg_or_dat(files['dat']) if 'dat' in files else None
    log = parse_log(files['log']) if 'log' in files else None

    findings = []
    def add(status, title, detail, fix):
        findings.append((status, title, detail, fix))

    # 独立检测 .log 报错（即使无 .sta 也不漏报）
    if log and log['errors'] and not (sta and sta['completed']):
        add('BLOCK', '`.log` 检测到进程异常退出或报错',
            f'首条日志异常 (L{log["errors"][0][0]})：`{log["errors"][0][1]}`',
            '结合 .msg/.dat 排查编译、编码、子程序或求解器崩溃原因。')

    if sta:
        if sta['completed']:
            add('PASS', '作业状态正常完结', f'模式={sta["mode"]}，末行：`{sta["last_line"]}`（完结不代表可信，须续做能量与平衡核查）', '继续执行 ODB 能量与支反力验真。')
        elif sta['aborted']:
            add('BLOCK', '作业异常中止 (Aborted / Error)', f'模式={sta["mode"]}，末行：`{sta["last_line"]}`', '优先查看下方最早报错与首个折减步定位根因。')
        elif not (log and log['errors']):
            add('NEED_DATA', '作业尚未完结或运行中', f'模式={sta["mode"]}，当前末行：`{sta["last_line"]}`', '确认进程是否仍在运行。')

        if sta['cutbacks'] > 0:
            st_lvl = 'WARN' if sta['completed'] else 'BLOCK'
            add(st_lvl, f'检测到 {sta["cutbacks"]} 次时间步折减 (U)',
                f'最早折减：`{sta["first_cutback"]}`（累计步数={sta["total_std_inc"]}）',
                '结合下方 SDI 与平衡迭代比例判断属于接触震荡还是本构/失稳不收敛。')

        if sta['mode'] == 'EXPLICIT':
            tot_inc = sta['exp_total_inc']
            dt_str = f'{sta["min_explicit_dt"]:.3e} s' if sta['min_explicit_dt'] else '未检出'
            # 严格区分 double=both vs 任意混精 (double=explicit 或 package_dp+explicit_sp) vs single
            if log and ((log['packager_sp'] and log['explicit_dp']) or (log['packager_dp'] and log['explicit_sp'])):
                add('BLOCK', '检测到单/双精度混用（packager 与 explicit 精度不一致）',
                    f'`.log` 中 packager 与 explicit 进程精度不匹配（pkg_dp={log["packager_dp"]}, pkg_sp={log["packager_sp"]}, exp_dp={log["explicit_dp"]}, exp_sp={log["explicit_sp"]}），易引入步界面截断噪声。',
                    '改用 `double=both` 重新提交并确认同时启动 `package_dp` 与 `explicit_dp`。')
            elif log and log['packager_dp'] and log['explicit_dp'] and not log['packager_sp'] and not log['explicit_sp']:
                add('PASS', f'Explicit 已完整启用双精度 (`double=both`: package_dp + explicit_dp)，最小步长 `{dt_str}`',
                    f'跨步累计增量步数={tot_inc:,}。',
                    '若由个别碎单元拉低 dt，优先修网格而非滥用全局质量缩放。')
            elif log and log['packager_dp'] and not log['explicit_dp']:
                add('NEED_DATA', '仅检出双精度 packager (`package_dp`)，未确认 `explicit_dp` 主求解器启动',
                    f'最小步长 `{dt_str}`，累计增量步数={tot_inc:,}。',
                    '核对完整 `.log` 确认主求解进程确为 `explicit_dp` 而非单精度 `explicit`。')
            elif tot_inc > 300000:
                add('BLOCK', f'Explicit 累计步数 {tot_inc:,} 超过 300,000 工程经验双精度风险线且未确认 `double=both`',
                    f'最小步长 `{dt_str}`，长步程单精度易产生累积舍入漂移。',
                    '启用 `double=both` 重算，或提供单/双精度结果一致的对比证据。')
            elif sta['min_explicit_dt'] is not None:
                add('PASS', f'Explicit 最小稳定时间步 `{dt_str}`（当前累计步数={tot_inc:,}）',
                    '未超过 300,000 步工程经验双精度风险阈值。',
                    '若后续延长步长或出现多圈大转动，仍建议启用 `double=both`。')
        if sta['thick_reduce'] > 0:
            add('WARN', f'STA 检出接触壳厚自动减厚 ({sta["thick_reduce"]} 处)',
                'Explicit 遇小单元自动削减壳接触厚度 (WarnElemGContThickReduce)，可能悄悄扩大接触间隙。',
                '核查接触厚度削减区域并加密相关薄壳网格。')
    else:
        if log and ((log['packager_sp'] and log['explicit_dp']) or (log['packager_dp'] and log['explicit_sp'])):
            add('BLOCK', '检测到单/双精度混用（packager 与 explicit 精度不一致）',
                f'`.log` 中 packager 与 explicit 进程精度不匹配（pkg_dp={log["packager_dp"]}, pkg_sp={log["packager_sp"]}, exp_dp={log["explicit_dp"]}, exp_sp={log["explicit_sp"]}）。',
                '改用 `double=both` 重新提交并确认同时启动 `package_dp` 与 `explicit_dp`。')
        if not (log and log['errors']):
            add('NEED_DATA', '未找到 `.sta` 状态文件', '仅解析了已存在的 .msg/.dat/.log 文件。', '提供完整 .sta 以便统计时间步折减与累计增量。')

    for tag, d in [('MSG', msg), ('DAT', dat)]:
        if not d:
            continue
        if d['errors']:
            add('BLOCK', f'{tag} 含 {len(d["errors"])} 条 ***ERROR',
                f'首条错误 (L{d["errors"][0][0]})：`{d["errors"][0][1]}`',
                '按首条原始报错修复，不要忽视前置警告。')
        if d['zero_pivots']:
            dof_hint = 'DOF 1–3 多为欠约束刚体漂移/接触悬空；DOF 4–6 多为壳-实体过渡或过约束冲突'
            add('BLOCK', f'{tag} 出现 ZERO PIVOT / 数值奇异 ({len(d["zero_pivots"])}+ 处)',
                f'最早出现 (L{d["zero_pivots"][0][0]})：`{d["zero_pivots"][0][1]}`', dof_hint)
        if d['neg_eig_counts']:
            mx = max(d['neg_eig_counts'])
            add('WARN', f'{tag} 报告负特征根（共 {len(d["neg_eig_counts"])} 次，最大 {mx} 个）',
                'NASA SP-8007 判据：含杂交元或 Lagrange 乘子接触时，仅当负特征根数超过 Lagrange 乘子总数才判为主路径失稳。',
                '核对是否对应真实屈曲/软化，或伴随零主元欠约束。')
        if d['overconstraints'] > 0:
            add('WARN', f'{tag} 检出过约束记录 ({d["overconstraints"]} 处)',
                'Abaqus 可能已自动消除冗余约束，建议核查是否改变了预期的支反力传力路径。',
                '在模型数据区加 *CONSTRAINT CONTROLS, PRINT=YES 追踪约束链并核实无不一致冲突。')
        if d['overclosures'] > 0:
            add('WARN', f'{tag} 检出接触初始过盈 OVERCLOSURE ({d["overclosures"]} 处)',
                '未处理初始穿透易在第 1 步激起虚假应力峰值或发散。',
                '微穿用 ADJUST=0.0，真实过盈单设 Step-1 用 *CONTACT INTERFERENCE 释放。')
        if d['thick_reduce'] > 0:
            add('WARN', f'{tag} 检出通用接触自动减厚 WarnElemGContThickReduce ({d["thick_reduce"]} 处)',
                '壳面内尺寸接近/小于壳厚，求解器缩减了接触跟踪厚度。',
                '核查接触起效间隙是否偏离预期。')
        if tag == 'MSG' and (d['sdi_count'] > 0 or d['eq_iter_count'] > 0):
            ratio = d['sdi_count'] / max(1, d['sdi_count'] + d['eq_iter_count'])
            if ratio > 0.5 and d['sdi_count'] >= 10:
                add('WARN', f'接触强间断迭代占比偏高 (SDI={d["sdi_count"]} vs EQ={d["eq_iter_count"]})',
                    '求解瓶颈主要在接触开闭/粘滑颤振，而非本构平衡残差。',
                    '优先排查 S2S 离散、初始穿透、曲面平滑与罚刚度，严禁放宽 *CONTROLS 容差。')

    badge = {'BLOCK': '🔴 BLOCK', 'WARN': '🟡 WARN', 'PASS': '🟢 PASS', 'NEED_DATA': '⚪ NEED_DATA'}
    print(f'# Abaqus 求解日志诊断报告 v1.0：`{os.path.basename(prefix)}`')
    print(f'- **已解析文件**：`{", ".join(sorted(files.keys()))}`')
    print('')
    print('| 状态 | 诊断项 | 实测日志证据 | 建议动作 |')
    print('| :---: | :--- | :--- | :--- |')
    for st_lvl, title, det, fix in findings:
        print(f'| {badge[st_lvl]} | {title} | {det} | {fix} |')

    sys.exit(1 if any(x[0] == 'BLOCK' for x in findings) else 0)


if __name__ == '__main__':
    main()
