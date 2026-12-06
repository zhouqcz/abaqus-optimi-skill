#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Abaqus 用户子程序 (.for / .f / .f90) 只读全量工程与本构审核脚本 v1.0
特性：
  - 统一复用 audit_inp.py 的流式 INP 解析器（原生支持 *INCLUDE、续行与按材料名隔离契约）
  - 区分固定格式 73–80 列传统序号区与真正的代码超 72 列截断
  - 单精度/双精度全兼容适配（明确单精度有效分辨率边界，绝不混淆浮点下溢）
  - 并发安全扫描覆盖 SAVE（区分只读/可写）、COMMON、DATA 隐式静态存储与 MODULE 变量
  - 精准拦截 *DEPVAR, DELETE=k 假 PASS（校验具体删除槽位是否真正赋 1.0 初值）
  - 支持任意材料属性卡片的 DEPENDENCIES=（不限于 *ELASTIC）
  - 精准区分 S4R / CPS4R / SC8R 单元本构与应力输出接口
  - 隐式疲劳循环跳跃支持 DTIME 与绝对时间 TIME 两种步长一致映射

【审查话术铁律】只客观揭示当前实现的问题与数值/物理隐患，不越权推荐具体替代理论；
存在重大缺陷时直接说明应更换方法或理论框架。

用法：
  python audit_subroutine.py <path/to/subroutine.for> [--inp <path/to/model.inp>]
"""

import os
import re
import sys

# 复用同目录 audit_inp.py 的统一流式 INP 解析核心
_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)
from audit_inp import iter_inp_stream, parse_params, split_csv_quoted  # noqa: E402


def read_text_smart(path):
    for enc in ('utf-8', 'gb18030', 'latin-1'):
        try:
            with open(path, 'r', encoding=enc) as f:
                return f.read()
        except UnicodeDecodeError:
            continue
    with open(path, 'r', encoding='utf-8', errors='replace') as f:
        return f.read()


def is_fixed_form(path):
    ext = os.path.splitext(path)[1].lower()
    return ext in ('.for', '.f', '.f77', '')


def parse_fortran(path):
    text = read_text_smart(path)
    raw_lines = text.splitlines()
    fixed = is_fixed_form(path)

    code_lines = []
    col72_code_violations = []
    col72_seq_warnings = []
    tab_lines = []
    non_ascii_code_lines = []

    for idx, raw in enumerate(raw_lines, 1):
        if fixed:
            if not raw.strip():
                continue
            if raw[0] in ('c', 'C', '*', '!'):
                continue
            if raw.lstrip().startswith('!'):
                continue
        else:
            if not raw.strip() or raw.lstrip().startswith('!'):
                continue

        if '\t' in raw:
            tab_lines.append(idx)

        in_sq = in_dq = False
        cut = len(raw)
        for ci, ch in enumerate(raw):
            if ch == "'" and not in_dq:
                in_sq = not in_sq
            elif ch == '"' and not in_sq:
                in_dq = not in_dq
            elif ch == '!' and not in_sq and not in_dq:
                cut = ci
                break
        code_part = raw[:cut].rstrip()
        if not code_part.strip():
            continue

        if fixed and len(code_part) > 72:
            tail = code_part[72:]
            # 固定格式第 73–80 列若为纯数字或标准 8 字符以内卡片序号，且前面有空格分隔，归为传统序号 WARN
            if len(code_part) <= 80 and code_part[71:72] == ' ' and re.fullmatch(r'\s*[A-Za-z0-9_]{1,8}\s*', tail):
                col72_seq_warnings.append((idx, tail.strip()))
            else:
                col72_code_violations.append((idx, len(code_part), tail))

        if any(ord(ch) > 127 for ch in code_part[:72] if fixed) if fixed else any(ord(ch) > 127 for ch in code_part):
            non_ascii_code_lines.append(idx)

        effective_part = code_part[:72].rstrip() if (fixed and len(code_part) > 72 and len(code_part) <= 80 and code_part[71:72] == ' ') else code_part
        code_lines.append((idx, raw, effective_part))

    return fixed, raw_lines, code_lines, col72_code_violations, col72_seq_warnings, tab_lines, non_ascii_code_lines


def join_fortran_continuations(code_lines, fixed):
    logical = []
    for ln, raw, code_part in code_lines:
        is_cont = False
        if fixed:
            if len(raw) >= 6 and raw[:5].strip() == '' and raw[5] not in (' ', '0', '\t'):
                is_cont = True
                piece = code_part[6:].strip()
            else:
                piece = code_part.strip()
        else:
            if logical and logical[-1][1].endswith('&'):
                is_cont = True
                logical[-1] = (logical[-1][0], logical[-1][1][:-1].rstrip())
                piece = code_part.lstrip('&').strip()
            else:
                piece = code_part.strip()
        if is_cont and logical:
            logical[-1] = (logical[-1][0], logical[-1][1] + ' ' + piece)
        else:
            logical.append((ln, piece))
    return logical


def parse_fortran_float(tok):
    try:
        return float(tok.strip().replace('D', 'E').replace('d', 'e'))
    except ValueError:
        return None


def parse_inp_contract_unified(inp_path):
    """复用 audit_inp.iter_inp_stream，原生支持 *INCLUDE、续行并按材料名隔离契约。"""
    missing_includes = []
    include_errors = []
    contract = {
        'materials': {},  # mat_name -> {depvar, depvar_delete, umat_constants, has_usdfld, deps_max, deps_kws, unsymm}
        'init_solution_rows': [],  # [(elset, [vals...])]
        'elem_types': set(),
        'is_explicit': False,
        'is_standard': False,
        'nlgeom_yes': False,
        'has_fixed_time_step': False,
        'densities': [],
        'unit_system': 'UNKNOWN',
        'missing_includes': missing_includes,
        'include_errors': include_errors,
    }

    cur_mat = None
    cur_kw = None
    cur_data_idx = 0

    def ensure_mat(name):
        if name not in contract['materials']:
            contract['materials'][name] = {
                'depvar': 0,
                'depvar_delete': None,
                'umat_constants': 0,
                'has_usdfld': False,
                'deps_max': 0,
                'deps_kws': [],
                'unsymm': False,
            }
        return contract['materials'][name]

    for _, _, is_kw, text in iter_inp_stream(inp_path, missing_includes=missing_includes, include_errors=include_errors):
        if is_kw:
            kw, params, flags = parse_params(text)
            kw_c = kw.replace(' ', '')
            cur_kw = kw_c
            cur_data_idx = 0

            if kw_c == '*MATERIAL':
                cur_mat = params.get('NAME', '__ANON__')
                ensure_mat(cur_mat)
            elif kw_c == '*DEPVAR' and cur_mat:
                m = ensure_mat(cur_mat)
                if 'DELETE' in params:
                    try:
                        m['depvar_delete'] = int(params['DELETE'])
                    except ValueError:
                        pass
            elif kw_c == '*USERMATERIAL' and cur_mat:
                m = ensure_mat(cur_mat)
                if 'CONSTANTS' in params:
                    try:
                        m['umat_constants'] = max(m['umat_constants'], int(params['CONSTANTS']))
                    except ValueError:
                        pass
                if 'UNSYMM' in flags or params.get('UNSYMM') == 'YES':
                    m['unsymm'] = True
            elif kw_c == '*USERDEFINEDFIELD' and cur_mat:
                ensure_mat(cur_mat)['has_usdfld'] = True
            elif cur_mat and 'DEPENDENCIES' in params:
                # 任意材料卡片（*ELASTIC, *PLASTIC, *DAMAGE*, *EXPANSION, *DENSITY 等）均可合法依赖场变量
                try:
                    dv = int(params['DEPENDENCIES'])
                    m = ensure_mat(cur_mat)
                    if dv > m['deps_max']:
                        m['deps_max'] = dv
                    m['deps_kws'].append(f'{kw}({dv})')
                except ValueError:
                    pass
            elif kw_c == '*ELEMENT':
                et = params.get('TYPE', '')
                if et:
                    contract['elem_types'].add(et)
            elif kw_c == '*STEP':
                cur_mat = None
                if params.get('NLGEOM') == 'YES':
                    contract['nlgeom_yes'] = True
            elif kw_c == '*DYNAMIC':
                if 'EXPLICIT' in flags:
                    contract['is_explicit'] = True
                else:
                    contract['is_standard'] = True
                if 'DIRECT' in flags:
                    contract['has_fixed_time_step'] = True
            elif kw_c == '*STATIC':
                contract['is_standard'] = True
                if 'DIRECT' in flags:
                    contract['has_fixed_time_step'] = True
            elif kw_c == '*INITIALCONDITIONS':
                if params.get('TYPE') != 'SOLUTION':
                    cur_kw = None
        else:
            if text == '__BULK__':
                continue
            cur_data_idx += 1
            if cur_kw == '*DEPVAR' and cur_mat and cur_data_idx == 1:
                toks = split_csv_quoted(text)
                if toks:
                    try:
                        ensure_mat(cur_mat)['depvar'] = max(ensure_mat(cur_mat)['depvar'], int(float(toks[0])))
                    except ValueError:
                        pass
            elif cur_kw == '*DENSITY' and cur_data_idx == 1:
                toks = split_csv_quoted(text)
                if toks:
                    v = parse_fortran_float(toks[0])
                    if v is not None and v > 0:
                        contract['densities'].append(v)
            elif cur_kw == '*INITIALCONDITIONS':
                toks = split_csv_quoted(text)
                if len(toks) >= 2:
                    vals = [parse_fortran_float(x) for x in toks[1:]]
                    contract['init_solution_rows'].append((toks[0].upper(), vals))

    if contract['densities']:
        ds = sorted(contract['densities'])
        med = ds[len(ds) // 2]
        if 1e-11 <= med <= 5e-8:
            contract['unit_system'] = 'MM_MPA'
        elif 10.0 <= med <= 30000.0:
            contract['unit_system'] = 'M_PA'
    return contract


def audit_subroutine(for_path, inp_path=None):
    fixed, raw_lines, code_lines, col72_err, col72_seq, tab_lines, non_ascii = parse_fortran(for_path)
    logical_lines = join_fortran_continuations(code_lines, fixed)
    full_code = '\n'.join(stmt for _, stmt in logical_lines)
    full_up = full_code.upper()

    exec_lines = [
        (ln, stmt) for ln, stmt in logical_lines
        if not re.match(r'^\s*(SUBROUTINE|FUNCTION|MODULE|DIMENSION|REAL|DOUBLE|INTEGER|CHARACTER|INCLUDE|PARAMETER|IMPLICIT|COMMON|SAVE|DATA)\b', stmt, re.I)
    ]
    exec_body_up = '\n'.join(stmt.upper() for _, stmt in exec_lines)

    entries = re.findall(r'\bSUBROUTINE\s+([A-Z0-9_]+)', full_up)
    abaqus_entries = [e for e in entries if e in (
        'UMAT', 'VUMAT', 'USDFLD', 'VUSDFLD', 'UCHARLENGTH', 'VUCHARLENGTH',
        'UHARD', 'VUHARD', 'DLOAD', 'VDLOAD', 'DISP', 'VDISP', 'UEL', 'VUEL', 'SDVINI'
    )]
    is_explicit_sub = any(e.startswith('V') for e in abaqus_entries)
    is_standard_sub = any(e in ('UMAT', 'USDFLD', 'UCHARLENGTH', 'UHARD', 'DLOAD', 'DISP', 'UEL') for e in abaqus_entries)

    findings = []  # (code, status, title, detail, impact)

    # 1. SUB-F01: 编译格式、72 列静默截断与传统序号区区分
    if col72_err:
        sample = '; '.join(f'L{ln}({length}列: "{tail.strip()[:25]}")' for ln, length, tail in col72_err[:4])
        findings.append((
            'SUB-F01', 'BLOCK', '固定格式源码存在超 72 列代码静默截断',
            f'共 {len(col72_err)} 行非注释代码超第 72 列（如 {sample}）。',
            '固定格式编译器会静默丢弃第 73 列之后的有效代码而不一定报错，逻辑与公式存在截断失真隐患。'
        ))
    else:
        findings.append((
            'SUB-F01', 'PASS', '代码区列宽与源码字符基础检查通过',
            f'格式：{"固定格式 (.for/.f)" if fixed else "自由格式 (.f90)"}；逻辑语句 {len(logical_lines)} 条，第 1–72 列代码区无超宽截断。',
            '无代码截断隐患。'
        ))
    if col72_seq:
        sample_seq = ', '.join(f'L{ln}:{s}' for ln, s in col72_seq[:4])
        findings.append((
            'SUB-F01S', 'WARN', '固定格式第 73–80 列存在传统序号字段',
            f'共 {len(col72_seq)} 行在第 73–80 列含序号文本（如 {sample_seq}）。',
            '属固定格式允许的序号区，但编辑时易误将代码挤入 73 列之后，建议核对确认不含有效代码。'
        ))
    if non_ascii:
        findings.append((
            'SUB-F01B', 'BLOCK', '代码主体含非 ASCII 字符',
            f'第 {non_ascii[:5]} 行非注释代码区出现非 ASCII 字符。',
            '易触发编译器编码报错或词法误解析。'
        ))
    if tab_lines and fixed:
        findings.append((
            'SUB-F01C', 'WARN', '固定格式源码含 Tab 制表符',
            f'共 {len(tab_lines)} 行（首见 L{tab_lines[0]}）含 Tab 字符。',
            '不同编译器对 Tab 列宽展开不一致，存在 72 列边界错位隐患。'
        ))

    # 2. SUB-F02: 单精度与双精度全兼容适配审计
    has_vaba = 'VABA_PARAM.INC' in full_up
    has_aba = re.search(r"INCLUDE\s*['\"]ABA_PARAM\.INC['\"]", full_up) is not None
    if is_explicit_sub and not has_vaba:
        findings.append((
            'SUB-F02', 'BLOCK', '显式子程序缺失 vaba_param.inc',
            f'显式入口 {abaqus_entries} 未包含 vaba_param.inc（{"误含 aba_param.inc" if has_aba else "均未包含"}）。',
            '无法随 single / double=both 自动切换精度与向量块宏定义，存在严重精度错位或崩溃隐患。'
        ))
    elif is_standard_sub and not has_aba:
        findings.append((
            'SUB-F02', 'BLOCK', 'Standard 子程序缺失 aba_param.inc',
            f'隐式入口 {abaqus_entries} 未包含 aba_param.inc。',
            '隐式求解器实参默认双精度，缺失头文件会导致实参/局部变量位宽错位。'
        ))

    hard_prec = [ln for ln, stmt in logical_lines if re.search(r'\b(REAL\s*\*\s*[48]|REAL\s*\(\s*(?:KIND\s*=\s*)?[48]\s*\)|DOUBLE\s+PRECISION)\b', stmt, re.I)]
    if is_explicit_sub and hard_prec:
        findings.append((
            'SUB-F02B', 'WARN', '显式子程序硬编码 REAL*4 / REAL*8 / DOUBLE PRECISION',
            f'第 {hard_prec[:5]} 行显式写死浮点位宽，破坏 vaba_param.inc 的单/双精度自适应机制。',
            '在单精度与双精度间切换编译时存在形参位宽错位或内存踩踏隐患。'
        ))
    elif re.search(r'\bREAL\s*\*\s*4\b', full_up):
        findings.append((
            'SUB-F02B', 'WARN', '源码显式声明 REAL*4 单精度变量',
            '双精度求解链路中混入单精度变量。',
            '存在截断精度退化与收敛残差噪声隐患。'
        ))

    non_generic = sorted(set(re.findall(r'\b(DABS|DSQRT|DEXP|DLOG|DLOG10|DMAX1|DMIN1|DSIN|DCOS|DTAN|DATAN|DATAN2|DSIGN)\b', full_up)))
    if is_explicit_sub and non_generic:
        findings.append((
            'SUB-F02C', 'BLOCK', '显式子程序使用双精度专有非泛型数学函数',
            f'检出非泛型双精度函数：{", ".join(non_generic)}。',
            '单精度编译（single 或单精度打包器）将触发类型不匹配编译失败，不具备单/双精度双兼容能力。'
        ))

    # 精准区分有效分辨率（机器精度 1.19e-7）与下溢（1.175e-38），同时覆盖 PARAMETER 与执行体中的极小常量
    tiny_lits = []
    for ln, stmt in logical_lines:
        if re.match(r'^\s*(SUBROUTINE|FUNCTION|INCLUDE|DIMENSION|REAL|DOUBLE|INTEGER|CHARACTER)\b', stmt, re.I):
            continue
        for m in re.finditer(r'(?<![A-Z0-9_])(\d+(?:\.\d*)?[EeDd]-\d+)', stmt):
            val = parse_fortran_float(m.group(1))
            if val is not None and 0.0 < val <= 1e-8:
                tiny_lits.append((ln, m.group(1)))
    if is_explicit_sub and tiny_lits:
        sample = ', '.join(f'L{ln}:{v}' for ln, v in tiny_lits[:4])
        findings.append((
            'SUB-F02D', 'WARN', '显式子程序含 <=1e-8 极小常量，单精度下存在有效分辨率不足隐患',
            f'检出 {len(tiny_lits)} 处极小浮点常量（如 {sample}）。IEEE 754 单精度机器精度约 1.19e-7（非下溢，最小正规数约 1.18e-38）。',
            '在 O(1) 量级变量上若将该值用作收敛容差或差值判据，单精度有效分辨率无法满足，可能导致迭代停滞或判据失效，仅限双精度 (double=both) 运行。'
        ))

    # 提取所有赋值语句（含单行 IF (...) VAR = ... 形式，避免漏检单行条件写入）
    def strip_single_line_if(stmt_up):
        s = stmt_up.strip()
        if s.startswith('IF') and not re.search(r'\bTHEN\s*$', s):
            p0 = s.find('(')
            if p0 != -1:
                depth = 0
                for idx_c in range(p0, len(s)):
                    if s[idx_c] == '(':
                        depth += 1
                    elif s[idx_c] == ')':
                        depth -= 1
                        if depth == 0:
                            return s[idx_c + 1:].strip()
        return s

    exec_assign_stmts = [strip_single_line_if(stmt.upper()) for _, stmt in exec_lines]
    exec_assign_body = '\n'.join(exec_assign_stmts)

    # 3. SUB-F03: 多线程并发安全（覆盖 SAVE 区分只读/可写 + COMMON + DATA 隐式静态存储 + MODULE 变量）
    assigned_vars = set(re.findall(r'(?m)^\s*([A-Z][A-Z0-9_]*)\s*(?:\([^)]*\))?\s*=', exec_assign_body))
    save_vars_all = []
    for ln, stmt in logical_lines:
        m_sv = re.match(r'^\s*SAVE\b(.*)$', stmt, re.I)
        if m_sv:
            rest = m_sv.group(1).strip()
            if not rest:
                save_vars_all.append((ln, '__ALL_LOCAL__'))
            else:
                for tok in re.findall(r'[A-Z][A-Z0-9_]*', rest.upper()):
                    save_vars_all.append((ln, tok))
    data_vars = []
    for ln, stmt in logical_lines:
        m_dt = re.match(r'^\s*DATA\s+([^/]+)/', stmt, re.I)
        if m_dt:
            for tok in re.findall(r'[A-Z][A-Z0-9_]*', m_dt.group(1).upper()):
                data_vars.append((ln, tok))
    common_hits = [ln for ln, stmt in logical_lines if re.search(r'\bCOMMON\b', stmt, re.I)]
    module_hits = [ln for ln, stmt in logical_lines if re.match(r'^\s*MODULE\s+(?!PROCEDURE\b)[A-Z0-9_]+', stmt, re.I)]

    mutable_static = []
    readonly_static = []
    for ln, v in save_vars_all:
        if v == '__ALL_LOCAL__' or v in assigned_vars:
            mutable_static.append(f'SAVE({v}@L{ln})')
        else:
            readonly_static.append(f'SAVE({v}@L{ln})')
    for ln, v in data_vars:
        if v in assigned_vars:
            mutable_static.append(f'DATA({v}@L{ln})')
        else:
            readonly_static.append(f'DATA({v}@L{ln})')
    if common_hits:
        mutable_static.append(f'COMMON(@L{common_hits[0]})')

    if mutable_static:
        findings.append((
            'SUB-F03', 'BLOCK' if is_explicit_sub else 'WARN',
            '存在可写静态/共享全局状态（SAVE / DATA / COMMON），多核并行存在数据竞态隐患',
            f'检出可写静态状态：{", ".join(mutable_static[:6])}（注：Fortran 中 DATA 初始化变量具隐式 SAVE 属性）。',
            '多核 OpenMP/MPI 并发调用时各积分点互相覆写内存，导致结果不可复现或随机崩溃。'
        ))
    elif readonly_static or module_hits:
        info_s = ', '.join(readonly_static[:4] + [f'MODULE(@L{ln})' for ln in module_hits[:2]])
        findings.append((
            'SUB-F03', 'WARN', '检出静态存储或 MODULE 级声明，须确认严格只读无并发写入',
            f'检出：{info_s}（静态扫描未见直接写入，但跨线程可变共享仍属高危）。',
            '若确实仅为初始化后只读常量则无写竞态；一旦发生跨积分点写入，将引发严重多线程竞态隐患。'
        ))

    io_hits = [ln for ln, stmt in exec_lines if re.search(r'\b(WRITE|PRINT|OPEN)\s*[\(\*]', stmt, re.I)]
    if io_hits:
        findings.append((
            'SUB-F03B', 'WARN', '执行体含 WRITE/PRINT/OPEN 磁盘输出语句',
            f'检出 {len(io_hits)} 处 I/O 语句（首见 L{io_hits[0]}）。',
            '积分点级高频写盘存在并发锁争用、速度暴跌及数 GB 日志撑爆磁盘隐患。'
        ))

    # 4. SUB-F04: CALL 未初始化实参检测（显式标注无法区分 OUT 输出参数）
    sub_blocks = re.split(r'(?im)^SUBROUTINE\s+', full_code)
    uninit_suspects = []
    for blk in sub_blocks[1:]:
        m_hdr = re.match(r'([A-Z0-9_]+)\s*\(([^)]*)\)', blk, re.I | re.S)
        if not m_hdr:
            continue
        sub_name = m_hdr.group(1).upper()
        body_after_hdr = blk[m_hdr.end():]
        formals = set(re.findall(r'[A-Z][A-Z0-9_]*', m_hdr.group(2).upper()))
        assigned = set(re.findall(r'(?m)^\s*([A-Z][A-Z0-9_]*)\s*(?:\([^)]*\))?\s*=', body_after_hdr.upper()))
        for pm in re.finditer(r'PARAMETER\s*\(([^)]*)\)', body_after_hdr, re.I | re.S):
            assigned.update(re.findall(r'([A-Z][A-Z0-9_]*)\s*=', pm.group(1).upper()))
        for gm in re.finditer(r'\bCALL\s+V?GETVRM\s*\(([^)]*)\)', body_after_hdr, re.I | re.S):
            gargs = [a.strip() for a in re.sub(r"'[^']*'|\"[^\"]*\"", '', gm.group(1)).split(',')]
            for ga in gargs:
                if re.fullmatch(r'[A-Za-z][A-Za-z0-9_]*', ga):
                    assigned.add(ga.upper())
        for cm in re.finditer(r'\bCALL\s+([A-Z0-9_]+)\s*\(', body_after_hdr, re.I):
            callee = cm.group(1).upper()
            if callee in ('VGETVRM', 'GETVRM', 'XIT', 'XPLB_EXIT', 'STDB_ABQERR', 'XPLB_ABQERR', 'ROTSIG'):
                continue
            # 括号平衡提取完整实参表，支持嵌套函数如 CALL FOO(SQRT(a), uninit)
            start_p = cm.end()
            depth = 1
            cur_tok = []
            top_args = []
            idx_c = start_p
            while idx_c < len(body_after_hdr) and depth > 0:
                ch = body_after_hdr[idx_c]
                if ch == '(':
                    depth += 1
                    cur_tok.append(ch)
                elif ch == ')':
                    depth -= 1
                    if depth > 0:
                        cur_tok.append(ch)
                elif ch == ',' and depth == 1:
                    top_args.append(''.join(cur_tok).strip())
                    cur_tok = []
                else:
                    cur_tok.append(ch)
                idx_c += 1
            if cur_tok:
                top_args.append(''.join(cur_tok).strip())
            for arg in top_args:
                if re.fullmatch(r'[A-Za-z][A-Za-z0-9_]*', arg):
                    au = arg.upper()
                    if au not in formals and au not in assigned:
                        uninit_suspects.append(f'{sub_name}->CALL {callee}({arg})')
    if uninit_suspects:
        findings.append((
            'SUB-F04', 'WARN', 'CALL 语句疑似传入未初始化实参（若非纯输出参数存在隐患）',
            f'调用方未声明为形参/常量且未赋值的实参：{", ".join(uninit_suspects[:8])}。',
            '若该实参在被调子程序中属于纯输出参数 (OUT) 则属正常；若被当作输入读取，将传入未定义内存垃圾值导致随机失真。'
        ))

    # 5. SUB-F05: VUMAT 内核契约隐患
    if 'VUMAT' in abaqus_entries:
        has_t0_guard = bool(re.search(r'(STEPTIME|TOTALTIME)\s*(?:\.\s*(?:EQ|LE)\s*\.|==|<=)\s*0', full_up))
        if not has_t0_guard:
            findings.append((
                'SUB-F05A', 'WARN', 'VUMAT 未检出 stepTime/totalTime == 0 初始试探保护分支',
                'Abaqus/Explicit 在 datacheck 阶段会以 stepTime=0 传入虚拟应变估算初始弹性波速。',
                '缺乏第 0 步保护可能导致除零崩溃、波速算歪或第 0 步误删单元。'
            ))
        if not re.search(r'\bENERINTERNNEW\b', exec_body_up):
            findings.append((
                'SUB-F05C', 'WARN', 'VUMAT 执行体未更新 enerInternNew 内部应变能密度',
                '未检出对输出数组 enerInternNew 的赋值。',
                '将导致后处理 ODB 的 ALLIE 缺失或不准确，从而使显式能量平衡验真（ALLKE/ALLIE、ETOTAL）失去物理意义。'
            ))
        findings.append((
            'SUB-F05B', 'NEED_DATA', 'VUMAT 3D 分量顺序 (12, 23, 31)、张量剪应变与壳厚度应变核查',
            'Explicit VUMAT 3D 顺序为 (11,22,33,12,23,31) 且传张量剪应变；壳/平面应力 (NDIR=3,NSHR=1) 须更新 strainInc(*,3)。',
            '若存在分量反序、剪切因子 2 错位或漏算厚度应变，属重大接口缺陷，结果系统性失真。'
        ))

    # 6. SUB-F06: 损伤退化客观性与恒零死分支隐患
    uses_charlen = bool(re.search(r'\b(CHARLENGTH|CELENT|CLEN|ELEMLEN)\b', exec_body_up))
    has_step_deg = bool(re.search(r'(\.GE\.|>=)\s*1\.?0*', exec_body_up)) and bool(
        re.search(r'(STATE\w*|FIELD\s*\([^)]*\))\s*=\s*1\.?0*', exec_body_up)
    )
    if has_step_deg and not uses_charlen:
        findings.append((
            'SUB-F06A', 'WARN', '检出 0->1 瞬时刚度跳降退化且未引入特征长度 charLength 正则化',
            '当前退化律不依赖单元特征尺寸，存在网格尺寸敏感性及显式局部高频应力波（推高 ALLVD/ALLIE）隐患。',
            '【隐患定性】粗略工程对比须严控算后能量比并披露网格依赖边界；若用于严格网格无关断裂能/极限载荷预测，当前瞬时退化方法存在重大缺陷，应更换方法理论。'
        ))

    zero_assigns = re.findall(r'(?m)^\s*([A-Z][A-Z0-9_]*)\s*=\s*0(?:\.0*)?(?:[DE][+-]?\d+)?\s*$', exec_assign_body)
    zero_only = []
    for var in sorted(set(zero_assigns)):
        all_lhs = re.findall(rf'(?m)^\s*{re.escape(var)}\s*=\s*([^\n]+)', exec_assign_body)
        if all_lhs and all(re.fullmatch(r'0(?:\.0*)?(?:[DE][+-]?\d+)?', rhs.strip()) for rhs in all_lhs):
            zero_only.append(var)
    if zero_only:
        findings.append((
            'SUB-F06B', 'WARN', '检出全程硬编码恒为 0.0 的变量（下游失效模式/SDV 存在死锁恒零隐患）',
            f'仅被赋过 0.0 的变量：{", ".join(zero_only[:10])}。',
            '若某失效判据仅由这些变量构成，对应 SDV/FIELD 将全程恒为 0，物理机制实际未激活。'
        ))

    # 7. SUB-F08: 损伤/状态变量卸载自愈（非单调重置）静态检测
    heal_suspects = []
    in_else = False
    for ln, stmt in exec_lines:
        su = stmt.strip().upper()
        if re.match(r'^ELSE\b', su):
            in_else = True
            continue
        if re.match(r'^END\s*IF\b', su):
            in_else = False
            continue
        m_dmg = re.match(r'^(DMG\w*|DAMAGE\w*|D_[A-Z0-9_]+|STATE\d+|STATENEW\([^)]*\)|STATEV\([^)]*\)|FIELD\([^)]*\))\s*=\s*(.+)$', su)
        if m_dmg:
            lhs, rhs = m_dmg.group(1), m_dmg.group(2).strip()
            if in_else and re.fullmatch(r'0(?:\.0*)?(?:[DE][+-]?\d+)?', rhs):
                heal_suspects.append(f'L{ln}: ELSE分支重置 {lhs}=0')
            if re.match(r'^(DMG\w*|DAMAGE\w*|D_[A-Z0-9_]+)$', lhs) and ('MAX(' not in rhs) and ('OLD' not in rhs):
                if not re.fullmatch(r'[0-9\.DE+-]+', rhs) and not re.search(r'^\s*' + re.escape(lhs) + r'\b', rhs):
                    if 'STATEOLD' not in rhs and 'STATEV' not in rhs:
                        heal_suspects.append(f'L{ln}: {lhs} 直接覆写未见单调 MAX/历史锁存')
    if heal_suspects:
        findings.append((
            'SUB-F08', 'WARN', '检出损伤/状态变量疑似缺乏不可逆单调锁存（卸载自愈隐患）',
            f'可疑赋值位置：{"; ".join(heal_suspects[:4])}。',
            '卸载或应力反向时若损伤值减小或归零，材料刚度将发生非物理“自愈复活”，违背热力学不可逆耗散原则。'
        ))

    # 8. SUB-F09: 隐式疲劳循环推进步长一致性核查（避免误杀 Fortran 90 循环关键字 CYCLE；兼容 DTIME 与 TIME(1)/TIME(2)）
    is_fatigue_sub = bool(re.search(r'\b(CYCLE_?[A-Z0-9_]+|NCYCLE\w*|CYCLES|FATIGUE\w*|DELTAN|D_N|DN\b|NF\b|S_N|SN_[A-Z0-9_]+)\b', exec_body_up))
    if is_fatigue_sub:
        uses_time_scale = bool(re.search(r'\b(?:DTIME|STEPTIME|TOTALTIME)\b|\bTIME\s*\(\s*[12]\s*\)', exec_body_up))
        if is_standard_sub and not uses_time_scale:
            findings.append((
                'SUB-F09', 'BLOCK', '隐式疲劳子程序未将循环推进与 DTIME 或绝对时间 TIME 联动',
                '检测到疲劳循环/寿命计算逻辑，但执行体全程未引用 DTIME 或 TIME(1)/TIME(2)。',
                'Abaqus/Standard 发生自动时间步折减 (cutback) 时，按增量步固定累加 ΔN 将导致总循环数与寿命严重失真；当前步进逻辑存在重大缺陷。'
            ))
        else:
            findings.append((
                'SUB-F09', 'NEED_DATA', '检测到疲劳循环累计逻辑，须核查步长一致性与 4 项疲劳隐患',
                '涉及循环跳跃 ΔN 或 S-N 寿命累计（已检出时间量引用，但静态扫描无法证明 cutback 幂等性）。',
                '须确认是否存在：cutback 重复累计 SDV、ΔN 过大未收敛、零应力误累计或 R<0 忽略裂纹闭合等隐患。'
            ))

    # 9. SUB-F10: 局部一维静态数组常量下标越界扫描（标注仅覆盖简单静态一维声明）
    arr_dims = {}
    for _, stmt in logical_lines:
        m_dim = re.match(r'^\s*(?:DIMENSION|REAL(?:\*[48])?|DOUBLE\s+PRECISION|INTEGER)\s+(.+)$', stmt, re.I)
        if m_dim:
            for am in re.finditer(r'([A-Z][A-Z0-9_]*)\s*\(\s*(\d+)\s*\)', m_dim.group(1).upper()):
                aname, asize = am.group(1), int(am.group(2))
                if aname not in ('PROPS', 'STATEV', 'STRESS', 'STRAN', 'DSTRAN', 'DDSDDE'):
                    arr_dims[aname] = asize
    oob_hits = []
    for ln, stmt in exec_lines:
        su = stmt.upper()
        for aname, asize in arr_dims.items():
            for idx_m in re.finditer(rf'\b{re.escape(aname)}\s*\(\s*(\d+)\s*\)', su):
                iv = int(idx_m.group(1))
                if iv < 1 or iv > asize:
                    oob_hits.append(f'L{ln}:{aname}({iv})>{asize}')
    if oob_hits:
        findings.append((
            'SUB-F10', 'BLOCK', '检测到局部静态数组常量下标越界',
            f'越界访问：{", ".join(oob_hits[:6])}。',
            '运行期将发生内存踩踏、静默篡改相邻变量或段错误崩溃。'
        ))

    # 10. SUB-F11: UMAT 事务性回滚 / PNEWDT 缩步握手与 KINC=0 检查
    if 'UMAT' in abaqus_entries:
        has_local_loop = bool(re.search(r'\bDO\b', exec_body_up)) and bool(re.search(r'\b(TOL|ERR|RES|ITER|MAXIT|CONV)\b', exec_body_up))
        has_pnewdt = bool(re.search(r'\bPNEWDT\s*=', exec_body_up))
        if has_local_loop and not has_pnewdt:
            findings.append((
                'SUB-F11', 'WARN', 'UMAT 含局部迭代循环但未检出 PNEWDT 缩步握手',
                '局部回映/迭代未见通过 PNEWDT < 1.0 请求全局缩步（注意仅自动增量步有效，固定步长下会直接终止）。',
                '局部不收敛时若静默提交半更新 STRESS/STATEV，会产生假收敛或污染全局状态；重大不收敛缺陷应更换本构更新方法。'
            ))

    # 11. 跨文件 .for <-> .inp 统一契约联审（按材料隔离）
    max_state_idx = max([int(m) for m in re.findall(r'(?:STATENEW|STATEOLD)\s*\([^,]+,\s*(\d+)\s*\)', exec_body_up)] +
                        [int(m) for m in re.findall(r'STATEV\s*\(\s*(\d+)\s*\)', exec_body_up)] + [0])
    max_field_idx = max([int(m) for m in re.findall(r'FIELD\s*\([^,]+,\s*(\d+)\s*\)', exec_body_up)] +
                        [int(m) for m in re.findall(r'FIELD\s*\(\s*(\d+)\s*\)', exec_body_up)] + [0])
    max_props_idx = max([int(m) for m in re.findall(r'PROPS\s*\(\s*(\d+)\s*\)', exec_body_up)] + [0])
    reads_3d_shear = bool(re.search(r'(?:STRESS|STRAIN|STRAN|DSTRAN)\s*\((?:[^,]+,\s*)?[56]\s*\)', exec_body_up))

    if inp_path and os.path.isfile(inp_path):
        c = parse_inp_contract_unified(inp_path)
        if c['include_errors']:
            findings.append((
                'SUB-X00', 'BLOCK', '联动 .inp 存在 *INCLUDE 递归异常',
                '; '.join(c['include_errors'][:3]),
                '输入文件解析不完整，契约核查结果不可信。'
            ))
        if c['missing_includes']:
            findings.append((
                'SUB-X00B', 'NEED_DATA', '联动 .inp 存在缺失的 *INCLUDE 文件',
                f'未找到：{c["missing_includes"][:3]}。',
                '可能遗漏外部材料卡或 *DEPVAR 声明。'
            ))

        # 筛选相关材料卡（按 UMAT/VUMAT 或 USDFLD/VUSDFLD 分流）
        is_field_sub = any(e in ('USDFLD', 'VUSDFLD') for e in abaqus_entries)
        is_mat_sub = any(e in ('UMAT', 'VUMAT') for e in abaqus_entries)
        target_mats = {}
        for mname, minfo in c['materials'].items():
            if is_field_sub and minfo['has_usdfld']:
                target_mats[mname] = minfo
            elif is_mat_sub and (minfo['umat_constants'] > 0 or minfo['depvar'] > 0):
                target_mats[mname] = minfo
        if not target_mats:
            target_mats = c['materials']

        # SUB-X01: 按材料检查 DEPVAR
        if max_state_idx > 0 and target_mats:
            bad_dep = [f'{mn}({mi["depvar"]})' for mn, mi in target_mats.items() if mi['depvar'] < max_state_idx and (mi['has_usdfld'] or mi['umat_constants'] > 0 or mi['depvar'] > 0)]
            any_dep = [mi['depvar'] for mi in target_mats.values() if mi['depvar'] > 0]
            if not any_dep or bad_dep:
                findings.append((
                    'SUB-X01', 'BLOCK', '.inp 目标材料 *DEPVAR 槽位数不足',
                    f'子程序最高访问第 {max_state_idx} 号槽位，但 .inp 相关材料 *Depvar 声明不足：{bad_dep or "未声明 *Depvar"}。',
                    '运行期必发数组越界或静默踩踏相邻单元状态内存。'
                ))
            else:
                findings.append((
                    'SUB-X01', 'PASS', '.inp 目标材料 *DEPVAR 与子程序 STATEV 槽位匹配',
                    f'子程序最高访问槽位 {max_state_idx}，目标材料 *Depvar 声明 {any_dep}。',
                    '槽位边界匹配。'
                ))

        # SUB-X02: USDFLD/VUSDFLD 任意材料卡片 DEPENDENCIES 检查
        if is_field_sub:
            usdfld_mats = {mn: mi for mn, mi in c['materials'].items() if mi['has_usdfld']}
            if not usdfld_mats:
                findings.append((
                    'SUB-X02', 'BLOCK', '.inp 缺失 *USER DEFINED FIELD 关键字',
                    '子程序为 USDFLD/VUSDFLD，但 .inp 中无任何材料声明 *User Defined Field。',
                    '求解器不会调用该子程序，全部场变量逻辑不会生效。'
                ))
            else:
                bad_deps = [f'{mn}(max_dep={mi["deps_max"]})' for mn, mi in usdfld_mats.items() if max_field_idx > 0 and mi['deps_max'] < max_field_idx]
                if bad_deps:
                    findings.append((
                        'SUB-X02B', 'BLOCK', '.inp 材料属性 DEPENDENCIES 数量小于子程序 FIELD 维度',
                        f'子程序更新 {max_field_idx} 个场变量，但以下声明了 *User Defined Field 的材料最大 dependencies 不足：{", ".join(bad_deps)}。',
                        '超出 dependencies 范围的场变量不会驱动任何材料属性（*ELASTIC/*PLASTIC/*DAMAGE 等）变化。'
                    ))
                else:
                    summary = ', '.join(f'{mn}:{mi["deps_kws"][:3]}' for mn, mi in usdfld_mats.items())
                    findings.append((
                        'SUB-X02', 'PASS', '.inp *User Defined Field 与材料 DEPENDENCIES 维度匹配',
                        f'子程序场变量数 {max_field_idx}，已匹配材料属性依赖：{summary}。',
                        '场变量接口对齐。'
                    ))

        # SUB-X03: PROPS 对齐
        if max_props_idx > 0:
            bad_props = [f'{mn}({mi["umat_constants"]})' for mn, mi in target_mats.items() if mi['umat_constants'] > 0 and mi['umat_constants'] < max_props_idx]
            if bad_props:
                findings.append((
                    'SUB-X03', 'BLOCK', '.inp *USER MATERIAL CONSTANTS 小于子程序 PROPS 下标',
                    f'子程序访问 PROPS({max_props_idx})，但 .inp 材料常量数不足：{", ".join(bad_props)}。',
                    '读取未定义 PROPS 内存，材料参数错乱。'
                ))

        # SUB-X04: 区分连续壳 SC8R / 常规壳 S4R / 二维平面应力 CPS4R
        sc_types = sorted(t for t in c['elem_types'] if t.startswith(('SC8', 'SC6')))
        sh_types = sorted(t for t in c['elem_types'] if t.startswith(('S4', 'S3', 'S8', 'STRI')))
        ps_types = sorted(t for t in c['elem_types'] if t.startswith(('CPS',)))
        if (sc_types or sh_types or ps_types) and reads_3d_shear:
            parts = []
            if sc_types:
                parts.append(f'连续壳 {sc_types}（逐层连续壳本构，横向剪切为专用输出 TSHR 而非标准 3D S13/S23）')
            if sh_types:
                parts.append(f'常规壳 {sh_types}（平面应力假设）')
            if ps_types:
                parts.append(f'二维平面应力 {ps_types}')
            findings.append((
                'SUB-X04', 'WARN', '模型含壳/平面应力单元，但子程序按 6 分量索引读取 stress/strain(5..6)',
                '涉及单元：' + '；'.join(parts) + '。',
                '须对照实际入口 NDI/NSHR/NTENS 核验，防止越界读取未定义内存或误把平面应力零值当作 3D 层间剪应力。'
            ))

        # SUB-X05: 求解器类型一致性
        if is_explicit_sub and c['is_standard'] and not c['is_explicit']:
            findings.append((
                'SUB-X05', 'BLOCK', '显式子程序与 Abaqus/Standard .inp 求解器不匹配',
                f'子程序为显式入口 {abaqus_entries}，但 .inp 为 Standard 分析步。',
                '求解器接口不兼容，无法按预期执行。'
            ))

        # SUB-X06: 硬编码材料常数与 .inp 单位制量级比对
        if c['unit_system'] in ('MM_MPA', 'M_PA'):
            mat_consts = []
            for _, stmt in logical_lines:
                for cm in re.finditer(r'\b(XT|XC|YT|YC|ZT|ZC|S12|S13|S23|SIGY|SIGMA_Y|SY|E1|E2|E3|G12)\s*=\s*([+-]?\d+(?:\.\d*)?(?:[EeDd][+-]?\d+)?)', stmt.upper()):
                    v = parse_fortran_float(cm.group(2))
                    if v is not None and v > 0:
                        mat_consts.append((cm.group(1), v))
            if mat_consts:
                bad_unit = []
                for name, val in mat_consts:
                    if c['unit_system'] == 'MM_MPA' and val >= 1e7:
                        bad_unit.append(f'{name}={val:.3g} (疑似 Pa)')
                    elif c['unit_system'] == 'M_PA' and 1.0 <= val <= 5e4:
                        bad_unit.append(f'{name}={val:.3g} (疑似 MPa)')
                if bad_unit:
                    findings.append((
                        'SUB-X06', 'BLOCK', '子程序硬编码材料常数与 .inp 单位制量级严重冲突',
                        f'.inp 推断体系为 {c["unit_system"]}，但子程序硬编码常量为：{", ".join(bad_unit[:6])}。',
                        '存在 10^6 量级单位制错配，失效判据将提前瞬间全毁或永不触发。'
                    ))
                else:
                    findings.append((
                        'SUB-X06', 'PASS', '子程序硬编码材料常数与 .inp 单位制量级一致',
                        f'.inp 推断为 {c["unit_system"]}，抽检子程序常量 {len(mat_consts)} 项（如 {mat_consts[0][0]}={mat_consts[0][1]:g}）量级自洽。',
                        '无明显 10^6 单位错位。'
                    ))

        # SUB-X07: 修复 *DEPVAR, DELETE=k 假 PASS（按材料与具体第 k 槽核查存活初值 1.0，禁止笼统放行）
        del_mats = [(mn, mi['depvar_delete']) for mn, mi in c['materials'].items() if mi['depvar_delete'] is not None]
        for mn, dk in del_mats:
            has_one_in_for = bool(re.search(
                rf'(?:STATENEW\s*\([^,]+,\s*{dk}\s*\)|STATEV\s*\(\s*{dk}\s*\))\s*=\s*1(?:\.0*)?(?:[DE][+-]?0*)?\b',
                exec_body_up
            ))
            has_zero_in_for = bool(re.search(
                rf'(?:STATENEW\s*\([^,]+,\s*{dk}\s*\)|STATEV\s*\(\s*{dk}\s*\))\s*=\s*0(?:\.0*)?(?:[DE][+-]?0*)?\b',
                exec_body_up
            ))
            # 检查 *INITIAL CONDITIONS, TYPE=SOLUTION 第 dk 个槽位是否真的赋了 1.0
            sol_slot_one = any(len(vals) >= dk and vals[dk - 1] is not None and abs(vals[dk - 1] - 1.0) < 1e-6 for _, vals in c['init_solution_rows'])
            sol_slot_zero = any(len(vals) >= dk and vals[dk - 1] is not None and abs(vals[dk - 1]) < 1e-6 for _, vals in c['init_solution_rows'])

            if has_zero_in_for and not has_one_in_for and not sol_slot_one:
                findings.append((
                    'SUB-X07', 'BLOCK', f'材料 {mn} 启用 *DEPVAR, DELETE={dk} 但未检出第 {dk} 槽存活初值 1.0（且源码直接赋 0.0）',
                    f'子程序未将第 {dk} 槽初始化为 1.0，且 *INITIAL CONDITIONS, TYPE=SOLUTION 未见第 {dk} 槽赋 1.0（{"甚至见该槽初值为 0" if sol_slot_zero else "仅见其他槽位或缺失"}）。',
                    'Explicit 删除槽 1=活动、0=删除且不可逆；缺少 1.0 初始化将导致第 0 步全模型单元瞬间被删光。'
                ))
            elif not has_one_in_for and not sol_slot_one:
                findings.append((
                    'SUB-X07', 'BLOCK', f'材料 {mn} 启用 *DEPVAR, DELETE={dk} 但未检出第 {dk} 槽存活初值 1.0',
                    f'源码与 .inp *INITIAL CONDITIONS, TYPE=SOLUTION 均未确认将第 {dk} 号状态槽初始化为 1.0。',
                    'Explicit 删除槽默认初值为 0.0，存在第 0 步删光单元的致命隐患。'
                ))
            elif sol_slot_one and not has_one_in_for:
                findings.append((
                    'SUB-X07', 'NEED_DATA', f'材料 {mn} *DEPVAR, DELETE={dk} 依赖 .inp TYPE=SOLUTION 初值 1.0',
                    f'检出 TYPE=SOLUTION 第 {dk} 槽为 1.0，但静态扫描未验证该 ELSET 是否完整覆盖材料 {mn} 且源码是否跳过已删除点更新。',
                    '须人工核对 ELSET 归属，并确认 VUMAT 对 stateOld(km,k)==0 的已删除点不再写入非零应力。'
                ))
            else:
                findings.append((
                    'SUB-X07', 'PASS', f'材料 {mn} *DEPVAR, DELETE={dk} 已检出第 {dk} 槽存活初值 1.0',
                    f'源码已对第 {dk} 号删除槽赋 1.0（请同时核查已删除材料点在 nblock 中已跳过应力更新）。',
                    '无第 0 步默认 0.0 全删隐患。'
                ))

        # SUB-X08: UMAT 在 NLGEOM=YES 下张量历史漏 ROTSIG
        if 'UMAT' in abaqus_entries and c['nlgeom_yes'] and max_state_idx >= 6:
            if not re.search(r'\bROTSIG\b', exec_body_up):
                findings.append((
                    'SUB-X08', 'WARN', 'UMAT 在 NLGEOM=YES 且含 >=6 个 STATEV 时未调用 ROTSIG',
                    '.inp 开启了几何非线性 NLGEOM=YES，但 UMAT 源码未见调用 ROTSIG 对张量型状态变量做增量旋转。',
                    '若 STATEV 中存有背应力/塑性应变/损伤张量，大转动下主轴将发生非物理偏转，属重大客观率缺陷。'
                ))

    n_blk = sum(1 for x in findings if x[1] == 'BLOCK')
    n_wrn = sum(1 for x in findings if x[1] == 'WARN')
    n_nd = sum(1 for x in findings if x[1] == 'NEED_DATA')
    n_ok = sum(1 for x in findings if x[1] == 'PASS')
    if n_blk > 0:
        verdict = '不可信 / 存在强阻断接口、精度或方法缺陷（须修正或更换方法理论）'
    elif n_wrn > 0 or n_nd > 0:
        verdict = '附条件可用（存在数值/物理隐患或待核验项）'
    else:
        verdict = '静态接口、精度兼容与基础安全核查通过'

    icons = {'BLOCK': '🔴 BLOCK', 'WARN': '🟡 WARN', 'NEED_DATA': '⚪ NEED_DATA', 'PASS': '🟢 PASS'}
    print(f'# Abaqus 子程序只读工程与本构审核报告 v1.0：`{os.path.basename(for_path)}`')
    print()
    print('### 可信度警示标牌（Placard）')
    print(f'- **综合判定**：**{verdict}**（🔴 BLOCK: `{n_blk}` ｜ 🟡 WARN: `{n_wrn}` ｜ ⚪ NEED_DATA: `{n_nd}` ｜ 🟢 PASS: `{n_ok}`）')
    print(f'- **入口识别**：`{abaqus_entries or entries[:4]}` ｜ **源码格式**：`{"固定格式 (.for)" if fixed else "自由格式 (.f90)"}` ｜ **最高槽位**：`STATEV={max_state_idx}, FIELD={max_field_idx}, PROPS={max_props_idx}`')
    if inp_path:
        print(f'- **联动校验 INP**：`{os.path.basename(inp_path)}`（复用统一流式解析核心，支持 `*INCLUDE`）')
    print()
    print('| 编号 | 状态 | 核查项 | 一手检出详情 | 隐患定性与影响 |')
    print('| :--- | :---: | :--- | :--- | :--- |')
    for code, st, title, detail, impact in findings:
        print(f'| `{code}` | {icons[st]} | {title} | {detail} | {impact} |')

    return 1 if n_blk > 0 else 0


def main():
    if len(sys.argv) < 2:
        print('Usage: python audit_subroutine.py <path/to/subroutine.for> [--inp <path/to/model.inp>]')
        sys.exit(2)
    for_path = sys.argv[1]
    inp_path = None
    if '--inp' in sys.argv:
        idx = sys.argv.index('--inp')
        if idx + 1 < len(sys.argv):
            inp_path = sys.argv[idx + 1]
    if not os.path.isfile(for_path):
        print(f'[ERROR] 找不到子程序文件: {for_path}')
        sys.exit(2)
    sys.exit(audit_subroutine(for_path, inp_path))


if __name__ == '__main__':
    main()
