#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Abaqus .inp 静态深度扫雷体检脚本 v1.0（只读、零第三方依赖、流式支持百 MB 大模型）
================================================================================
v1.0 核心升级：
  1. 支持关键字逗号续行拼接与递归解析 *INCLUDE, INPUT=...（防循环，缺失文件报 NEED_DATA）；
  2. 逐 Step 独立状态管理（消除跨步全局布尔串扰）；
  3. 真实单元数量统计（C3D4 等按占比区分极少量过渡 WARN 与主体 BLOCK）；
  4. 精准消除误杀：放行 Johnson-Cook/Combined 塑性、*BUCKLE 模态提取作业、
     *ELEMENT OUTPUT, ALLSECTIONPTS、*OUTPUT HISTORY VARIABLE=PRESELECT/ALL、
     Contact Pair 的 *SURFACE SMOOTHING，真正解析 *CONTROLS 容差数值；
  5. 按每个 *PRE-TENSION SECTION 绑定参考节点逐颗追踪后续步 FIXED 锁长；
  6. 新增复材 *SHELL SECTION, COMPOSITE, SYMMETRIC 奇数层翻倍坑预警；
  7. 自动推断单位制（mm-tonne-s vs SI）并兼容 UTF-8 / GB18030 中文注释。
用法：
    python3 audit_inp.py <path_to_model.inp> [--json]
"""

import argparse
import json
import os
import re
import sys
from collections import Counter


def open_text_smart(path):
    """兼容 UTF-8 与国内常见 GB18030/GBK 编码的只读文本打开器。"""
    for enc in ('utf-8-sig', 'utf-8', 'gb18030'):
        try:
            with open(path, 'r', encoding=enc) as f:
                f.read(4096)
            return open(path, 'r', encoding=enc, errors='replace')
        except UnicodeDecodeError:
            continue
    return open(path, 'r', encoding='latin-1', errors='replace')


def split_csv_quoted(line):
    """引号感知的逗号切分，避免 NAME="Part, 1" 被截断。"""
    out, buf, in_q = [], [], None
    for ch in line:
        if ch in ('"', "'"):
            if in_q is None:
                in_q = ch
            elif in_q == ch:
                in_q = None
            buf.append(ch)
        elif ch == ',' and in_q is None:
            out.append(''.join(buf).strip())
            buf = []
        else:
            buf.append(ch)
    out.append(''.join(buf).strip())
    return out


def parse_float(token):
    t = token.strip().strip('"').strip("'").replace('D', 'E').replace('d', 'e')
    if not t:
        return None
    try:
        return float(t)
    except ValueError:
        return None


_NO_SPACE_KW_MAP = {
    '*ENDSTEP': '*END STEP',
    '*ENDPART': '*END PART',
    '*ENDINSTANCE': '*END INSTANCE',
    '*ENDASSEMBLY': '*END ASSEMBLY',
    '*USERMATERIAL': '*USER MATERIAL',
    '*USERDEFINEDFIELD': '*USER DEFINED FIELD',
    '*INITIALCONDITIONS': '*INITIAL CONDITIONS',
    '*CONTACTPAIR': '*CONTACT PAIR',
    '*PRETENSIONSECTION': '*PRE-TENSION SECTION',
    '*SHELLSECTION': '*SHELL SECTION',
    '*SOLIDSECTION': '*SOLID SECTION',
    '*COHESIVESECTION': '*COHESIVE SECTION',
    '*SECTIONCONTROLS': '*SECTION CONTROLS',
    '*ELEMENTOUTPUT': '*ELEMENT OUTPUT',
    '*NODEOUTPUT': '*NODE OUTPUT',
    '*ENERGYOUTPUT': '*ENERGY OUTPUT',
    '*CONTACTOUTPUT': '*CONTACT OUTPUT',
}


def norm_kw(raw_kw):
    """规范化关键字：统一大写、压缩内部多余空格并兼容 Abaqus 无空格写法（如 *ENDSTEP）。"""
    k = re.sub(r'\s+', ' ', raw_kw.strip().upper())
    return _NO_SPACE_KW_MAP.get(k, k)


def parse_params(header_line):
    """解析完整关键字逻辑行（已拼接续行）。"""
    parts = split_csv_quoted(header_line)
    kw = norm_kw(parts[0])
    params = {}
    flags = set()
    for p in parts[1:]:
        if not p:
            continue
        if '=' in p:
            k, v = p.split('=', 1)
            key = norm_kw(k)
            val = re.sub(r'\s+', ' ', v.strip().strip('"').strip("'").upper())
            params[key] = val
        else:
            flags.add(norm_kw(p))
    return kw, params, flags


_KNOWN_KW_FLAGS = {
    'EXPLICIT', 'FIXED', 'COMPOSITE', 'SYMMETRIC', 'SMALL SLIDING', 'FINITE SLIDING',
    'UNSYMM', 'DIRECT', 'FOLLOWER', 'RIKS', 'STABILIZE', 'PRESELECT', 'ALLSECTIONPTS',
    'GENERATE', 'INTERNAL', 'UNSORTED', 'PERTURBATION', 'NONLINEAR', 'ADJUST',
    'NO THICK', 'NO ROTATION', 'NO COMPRESSION', 'NO TENSION', 'HARDENING',
    'USER', 'SMOOTH', 'DISCONTINUOUS', 'RESET', 'MOD', 'NEW', 'BOTH',
}


def _looks_like_kw_continuation(s):
    """反向白名单：仅当行内容确为合法关键字参数续行（含 '=' 或全为已知无值 flag）才拼接，避免误吞数据行。"""
    if '=' in s:
        return True
    toks = [norm_kw(t) for t in split_csv_quoted(s) if t.strip()]
    if not toks:
        return False
    return all(t in _KNOWN_KW_FLAGS for t in toks)


def iter_inp_stream(path, active_stack=None, depth=0, missing_includes=None, include_errors=None, bulk_state=None):
    """
    递归流式生成器：
      - 使用 active_stack 仅拦截真正递归环（允许同一文件被合法重复 *INCLUDE）；
      - 超出最大深度 (>12) 记录至 include_errors；
      - 共享 bulk_state 列表，确保 *ELEMENT 后紧跟 *INCLUDE 纯数据文件继承数据块状态；
      - 关键字尾逗号后自动识别纯数字数据行，防止误拼接。
    """
    if active_stack is None:
        active_stack = set()
    if missing_includes is None:
        missing_includes = []
    if include_errors is None:
        include_errors = []
    if bulk_state is None:
        bulk_state = [False]
    abs_p = os.path.abspath(path)
    if abs_p in active_stack:
        include_errors.append(f'循环 *INCLUDE 引用：{os.path.basename(abs_p)}')
        return
    if depth > 12:
        include_errors.append(f'*INCLUDE 嵌套深度超过上限 (12)：{os.path.basename(abs_p)}')
        return
    active_stack.add(abs_p)
    base_dir = os.path.dirname(abs_p)

    pending_kw = None
    pending_ln = 0
    bulk_kws = {'*NODE', '*ELEMENT', '*NSET', '*ELSET'}

    def handle_kw_line(kw_line, kw_ln):
        kw_name, params, _ = parse_params(kw_line)
        if kw_name == '*INCLUDE' and 'INPUT' in params:
            inc_raw = None
            for part in split_csv_quoted(kw_line)[1:]:
                if '=' in part and norm_kw(part.split('=', 1)[0]) == 'INPUT':
                    inc_raw = part.split('=', 1)[1].strip().strip('"').strip("'")
                    break
            if inc_raw:
                inc_path = inc_raw if os.path.isabs(inc_raw) else os.path.join(base_dir, inc_raw)
                if os.path.isfile(inc_path):
                    yield from iter_inp_stream(inc_path, active_stack, depth + 1, missing_includes, include_errors, bulk_state)
                else:
                    missing_includes.append((os.path.basename(abs_p), kw_ln, inc_raw))
            return
        bulk_state[0] = kw_name in bulk_kws
        yield (abs_p, kw_ln, True, kw_line)

    try:
        with open_text_smart(abs_p) as f:
            for ln, raw in enumerate(f, 1):
                s = raw.strip()
                if not s or s.startswith('**'):
                    continue

                if pending_kw is not None:
                    if s.startswith('*') or not _looks_like_kw_continuation(s):
                        # 上一条仅尾随逗号（非参数续行），先冲刷上一条关键字，再正常处理当前行
                        kw_full = pending_kw.rstrip(',').rstrip()
                        kw_ln = pending_ln
                        pending_kw = None
                        yield from handle_kw_line(kw_full, kw_ln)
                        if not s.startswith('*'):
                            yield (abs_p, ln, False, s if not bulk_state[0] else '__BULK__')
                            continue
                        # 若 s 是新关键字，落入下方 s.startswith('*') 分支继续处理
                    else:
                        pending_kw = pending_kw + ' ' + s
                        if pending_kw.rstrip().endswith(','):
                            continue
                        kw_full = pending_kw
                        kw_ln = pending_ln
                        pending_kw = None
                        yield from handle_kw_line(kw_full, kw_ln)
                        continue

                if s.startswith('*'):
                    if s.rstrip().endswith(','):
                        pending_kw = s
                        pending_ln = ln
                        continue
                    yield from handle_kw_line(s, ln)
                else:
                    yield (abs_p, ln, False, s if not bulk_state[0] else '__BULK__')

        if pending_kw is not None:
            yield from handle_kw_line(pending_kw.rstrip(',').rstrip(), pending_ln)
    finally:
        active_stack.discard(abs_p)


def stream_audit_inp(path):
    missing_includes = []
    include_errors = []
    st = {
        'file': os.path.abspath(path),
        'size_mb': round(os.path.getsize(path) / (1024.0 * 1024.0), 2),
        'lines': 0,
        'missing_includes': missing_includes,
        'include_errors': include_errors,
        'steps': [],
        'open_steps': 0,
        'element_counts': Counter(),     # 真实单元数量
        'element_blocks': Counter(),     # *ELEMENT 块数量
        'materials_defined': set(),
        'materials_used': set(),
        'densities': [],                 # (loc, mat, val)
        'elastic_poissons': [],          # (loc, mat, nu)
        'elastic_traction': [],          # (loc, mat, vals)
        'plastic_iso_first_rows': [],    # (loc, mat, sigma, eps_pl)
        'grav_mags': [],                 # (loc, val)
        'specific_heats': [],            # (loc, mat, val)
        'damage_energies': [],           # (loc, mat, val)
        'section_controls': [],          # (loc, params, flags)
        'shell_sections': [],            # (loc, params, flags, ply_count)
        'cohesive_sections': [],         # (loc, params)
        'contact_pairs': [],             # (loc, params, flags)
        'general_contact': False,
        'surface_smoothing': False,
        'frictions': [],                 # (loc, mu)
        'contact_controls': [],          # (loc, params)
        'ties': [],                      # (loc, params)
        'couplings': [],                 # (loc, kind, params)
        'pretension_nodes': [],          # (loc, node_or_nset)
        'transforms': 0,
        'orientations': 0,
        'amplitudes': [],                # (loc, name, def_type)
        'mass_scalings': [],             # (loc, kw, params)
        'has_hashin': False,
        'has_drucker_prager': False,
        'has_element_deletion': False,
        'has_depvar_delete': None,
        'has_user_material': False,
        'has_distortion_ctrl_no': False,
        'has_interior_surface': False,
        'has_imperfection': False,
    }

    cur_kw = None
    cur_params = {}
    cur_flags = set()
    cur_mat = None
    cur_elem_type = None
    cur_data_idx = 0
    cur_step = None
    cur_controls_step = None
    cur_controls_buf = None
    cur_shell_sec_idx = None
    inherited_nlgeom = False
    cur_output_is_history = False

    def flush_controls():
        nonlocal cur_controls_buf, cur_controls_step
        if cur_controls_buf is not None and cur_controls_step is not None:
            cur_controls_step['controls_field'].append(cur_controls_buf)
        cur_controls_buf = None
        cur_controls_step = None

    for src, ln, is_kw, text in iter_inp_stream(path, missing_includes=missing_includes, include_errors=include_errors):
        st['lines'] += 1
        loc = f'{os.path.basename(src)}:L{ln}'

        if is_kw:
            flush_controls()
            kw, params, flags = parse_params(text)
            cur_kw, cur_params, cur_flags = kw, params, flags
            cur_data_idx = 0
            cur_shell_sec_idx = None

            if kw == '*STEP':
                st['open_steps'] += 1
                nl_param = params.get('NLGEOM', 'DEFAULT')
                nl_illegal_off = False
                if nl_param == 'YES':
                    inherited_nlgeom = True
                elif nl_param == 'NO' and inherited_nlgeom:
                    # Abaqus 官方规则：一旦开启 NLGEOM=YES，后续分析步不可被 NLGEOM=NO 关闭
                    nl_illegal_off = True
                cur_step = {
                    'idx': len(st['steps']) + 1,
                    'loc': loc,
                    'name': params.get('NAME', f'Step-{len(st["steps"]) + 1}'),
                    'nlgeom_explicit': nl_param,
                    'nlgeom_effective': inherited_nlgeom,
                    'nlgeom_illegal_off': nl_illegal_off,
                    'unsymm': params.get('UNSYMM', 'DEFAULT'),
                    'procedure': 'UNKNOWN',
                    'stabilize': False,
                    'has_cload': False,
                    'has_follower_cload': False,
                    'boundary_op_new': False,
                    'boundary_fixed_targets': set(),
                    'controls_field': [],
                    'vf_output': False,
                    'allsectionpts': False,
                    'history_preselect': False,
                    'output_vars': set(),
                }
                st['steps'].append(cur_step)
            elif kw == '*END STEP':
                st['open_steps'] -= 1
                cur_step = None
            elif kw == '*ELEMENT':
                cur_elem_type = params.get('TYPE', 'UNKNOWN')
                st['element_blocks'][cur_elem_type] += 1
            elif kw == '*MATERIAL':
                cur_mat = params.get('NAME', f'MAT@{loc}')
                st['materials_defined'].add(cur_mat)
            elif kw in ('*SOLID SECTION', '*SHELL SECTION', '*SHELL GENERAL SECTION',
                        '*COHESIVE SECTION', '*BEAM SECTION', '*MEMBRANE SECTION'):
                if 'MATERIAL' in params:
                    st['materials_used'].add(params['MATERIAL'])
                if kw in ('*SHELL SECTION', '*SHELL GENERAL SECTION'):
                    st['shell_sections'].append([loc, params, flags, 0])
                    cur_shell_sec_idx = len(st['shell_sections']) - 1
                elif kw == '*COHESIVE SECTION':
                    st['cohesive_sections'].append((loc, params))
            elif kw == '*SECTION CONTROLS':
                st['section_controls'].append((loc, params, flags))
                if params.get('ELEMENT DELETION') == 'YES':
                    st['has_element_deletion'] = True
                if params.get('DISTORTION CONTROL') == 'NO':
                    st['has_distortion_ctrl_no'] = True
            elif kw == '*DEPVAR':
                if 'DELETE' in params:
                    st['has_depvar_delete'] = (loc, params['DELETE'])
            elif kw == '*USER MATERIAL':
                st['has_user_material'] = True
            elif kw == '*CONTACT PAIR':
                st['contact_pairs'].append((loc, params, flags))
                if 'GEOMETRIC CORRECTION' in params:
                    st['surface_smoothing'] = True
            elif kw == '*CONTACT':
                st['general_contact'] = True
            elif kw == '*SURFACE SMOOTHING':
                st['surface_smoothing'] = True
            elif kw == '*SURFACE PROPERTY ASSIGNMENT':
                if params.get('PROPERTY') == 'GEOMETRIC CORRECTION':
                    st['surface_smoothing'] = True
            elif kw == '*CONTACT CONTROLS':
                st['contact_controls'].append((loc, params))
                if ('STABILIZE' in flags or 'STABILIZE' in params) and cur_step is not None:
                    cur_step['stabilize'] = True
            elif kw == '*TIE':
                st['ties'].append((loc, params))
            elif kw in ('*KINEMATIC', '*DISTRIBUTING'):
                st['couplings'].append((loc, kw, params))
            elif kw == '*PRE-TENSION SECTION':
                pnode = params.get('NODE', f'UNSPECIFIED@{loc}')
                st['pretension_nodes'].append((loc, pnode))
            elif kw == '*TRANSFORM':
                st['transforms'] += 1
            elif kw == '*ORIENTATION':
                st['orientations'] += 1
            elif kw == '*AMPLITUDE':
                st['amplitudes'].append((loc, params.get('NAME', ''), params.get('DEFINITION', 'TABULAR')))
            elif kw == '*DAMAGE INITIATION':
                if params.get('CRITERION') == 'HASHIN':
                    st['has_hashin'] = True
            elif kw == '*DRUCKER PRAGER':
                st['has_drucker_prager'] = True
            elif kw == '*IMPERFECTION':
                st['has_imperfection'] = True
            elif kw == '*CLOAD' and cur_step is not None:
                cur_step['has_cload'] = True
                if 'FOLLOWER' in flags:
                    cur_step['has_follower_cload'] = True
            elif kw == '*BUCKLE' and cur_step is not None:
                cur_step['procedure'] = 'BUCKLE'
            elif kw == '*STATIC' and cur_step is not None:
                cur_step['procedure'] = 'STATIC_RIKS' if 'RIKS' in flags else 'STATIC'
                if 'STABILIZE' in flags or 'STABILIZE' in params:
                    cur_step['stabilize'] = True
            elif kw == '*DYNAMIC' and cur_step is not None:
                if 'EXPLICIT' in flags:
                    cur_step['procedure'] = 'EXPLICIT'
                elif params.get('APPLICATION') == 'QUASI-STATIC':
                    cur_step['procedure'] = 'DYNAMIC_QS'
                else:
                    cur_step['procedure'] = 'DYNAMIC_IMPLICIT'
            elif kw in ('*FIXED MASS SCALING', '*VARIABLE MASS SCALING'):
                st['mass_scalings'].append((loc, kw, params))
            elif kw == '*CONTROLS' and cur_step is not None:
                if params.get('PARAMETERS') == 'FIELD':
                    cur_controls_step = cur_step
                    cur_controls_buf = (loc, text, [])
            elif kw == '*BOUNDARY' and cur_step is not None:
                if params.get('OP') == 'NEW':
                    cur_step['boundary_op_new'] = True
            elif kw == '*OUTPUT' and cur_step is not None:
                cur_output_is_history = ('HISTORY' in flags)
                if cur_output_is_history and params.get('VARIABLE') in ('PRESELECT', 'ALL'):
                    cur_step['history_preselect'] = True
            elif kw == '*ELEMENT OUTPUT' and cur_step is not None:
                if 'ALLSECTIONPTS' in flags:
                    cur_step['allsectionpts'] = True
            continue

        # 数据行处理
        if text == '__BULK__':
            if cur_kw == '*ELEMENT' and cur_elem_type:
                st['element_counts'][cur_elem_type] += 1
            continue

        cur_data_idx += 1
        tokens = split_csv_quoted(text)

        if cur_kw == '*DENSITY' and cur_data_idx == 1:
            v = parse_float(tokens[0])
            if v is not None:
                st['densities'].append((loc, cur_mat, v))
        elif cur_kw == '*ELASTIC':
            etype = cur_params.get('TYPE', 'ISOTROPIC')
            if etype == 'ISOTROPIC' and cur_data_idx == 1 and len(tokens) >= 2:
                nu = parse_float(tokens[1])
                if nu is not None:
                    st['elastic_poissons'].append((loc, cur_mat, nu))
            elif etype == 'TRACTION' and cur_data_idx == 1:
                vals = [parse_float(t) for t in tokens[:3]]
                vals = [v for v in vals if v is not None]
                if vals:
                    st['elastic_traction'].append((loc, cur_mat, vals))
        elif cur_kw == '*PLASTIC' and cur_data_idx == 1 and len(tokens) >= 2:
            # 仅对默认 ISOTROPIC 硬化表检查首行塑性应变 == 0（放行 JOHNSON COOK / COMBINED / KINEMATIC）
            hard = cur_params.get('HARDENING', 'ISOTROPIC')
            if hard == 'ISOTROPIC' and 'RATE' not in cur_params:
                sig = parse_float(tokens[0])
                eps = parse_float(tokens[1])
                if sig is not None and eps is not None:
                    st['plastic_iso_first_rows'].append((loc, cur_mat, sig, eps))
        elif cur_kw == '*DLOAD':
            if len(tokens) >= 3 and tokens[1].upper() == 'GRAV':
                gval = parse_float(tokens[2])
                if gval is not None:
                    st['grav_mags'].append((loc, gval))
        elif cur_kw == '*SPECIFIC HEAT' and cur_data_idx == 1:
            cp = parse_float(tokens[0])
            if cp is not None:
                st['specific_heats'].append((loc, cur_mat, cp))
        elif cur_kw == '*DAMAGE EVOLUTION' and cur_params.get('TYPE') == 'ENERGY' and cur_data_idx == 1:
            gc = parse_float(tokens[0])
            if gc is not None:
                st['damage_energies'].append((loc, cur_mat, gc))
        elif cur_kw == '*FRICTION' and cur_data_idx == 1:
            mu = parse_float(tokens[0])
            if mu is not None:
                st['frictions'].append((loc, mu))
        elif cur_kw == '*SURFACE':
            if any(t.upper() == 'INTERIOR' for t in tokens):
                st['has_interior_surface'] = True
        elif cur_kw in ('*SHELL SECTION', '*SHELL GENERAL SECTION') and 'COMPOSITE' in cur_flags:
            if cur_shell_sec_idx is not None and len(tokens) >= 3:
                st['shell_sections'][cur_shell_sec_idx][3] += 1
                mat_tok = tokens[2].strip().strip('"').strip("'").upper()
                if mat_tok:
                    st['materials_used'].add(mat_tok)
        elif cur_kw == '*BOUNDARY' and cur_step is not None and 'FIXED' in cur_flags:
            if tokens and tokens[0]:
                cur_step['boundary_fixed_targets'].add(tokens[0].strip().strip('"').strip("'").upper())
        elif cur_controls_buf is not None:
            cur_controls_buf[2].append(text)
        elif cur_kw in ('*ENERGY OUTPUT', '*NODE OUTPUT', '*ELEMENT OUTPUT', '*CONTACT OUTPUT') and cur_step is not None:
            if cur_kw == '*ELEMENT OUTPUT' and cur_data_idx == 1:
                if all(t.isdigit() for t in tokens if t):
                    if len([t for t in tokens if t]) >= 3:
                        cur_step['allsectionpts'] = True
                    continue
            for t in tokens:
                tu = t.upper()
                if tu:
                    cur_step['output_vars'].add(tu)
                    if tu == 'VF':
                        cur_step['vf_output'] = True

    flush_controls()
    return st


def evaluate_rules(st):
    findings = []

    def add(code, status, title, detail, fix):
        findings.append({'code': code, 'status': status, 'title': title, 'detail': detail, 'fix': fix})

    if st['missing_includes']:
        add('INC-01', 'NEED_DATA', f'存在 {len(st["missing_includes"])} 处无法找到的 *INCLUDE 文件',
            f'缺失：{st["missing_includes"][:3]}。外部材料/接触/边界未被完整扫描，禁止将本次结果视作全量通过。',
            '补齐相对路径指向的 *INCLUDE 子文件后重扫。')

    if st['open_steps'] != 0:
        add('STR-01', 'BLOCK', '*STEP 与 *END STEP 未闭合',
            f'未闭合计数 open_steps={st["open_steps"]}，共检测到 {len(st["steps"])} 个分析步。',
            '补齐成对的 *END STEP。')

    # 单位体系推断
    si_dens = [(loc, m, v) for loc, m, v in st['densities'] if v > 1e-4]
    is_mm_unit = bool(st['densities']) and not si_dens
    unit_label = 'SI (m-kg-N-Pa-s) 疑似' if si_dens else ('mm-N-MPa-tonne-s 疑似' if st['densities'] else '未定义密度（单位未知）')
    st['inferred_units'] = unit_label

    if si_dens and any(v <= 1e-4 for _, _, v in st['densities']):
        add('UNI-01', 'BLOCK', '同一模型混用两套密度量级（疑似单位混用）',
            f'同时存在 >1e-4（如 {si_dens[0]}）与 <=1e-4 密度定义，必然导致质量与惯性严重错配。',
            '将全模型统一到同一套自洽单位制（推荐 mm-N-MPa-tonne-s 或全 SI）。')
    elif st['densities']:
        add('UNI-01', 'PASS', f'密度量级内部自洽（推断体系：{unit_label}）',
            f'共检查 {len(st["densities"])} 条 *DENSITY 定义，量级一致。', '请人工核对与几何尺寸单位匹配。')

    if is_mm_unit:
        bad_grav = [(loc, g) for loc, g in st['grav_mags'] if 8.0 <= abs(g) <= 12.0]
        if bad_grav:
            add('UNI-02', 'BLOCK', '重力加速度疑似漏乘 1000（误填 SI 9.81）',
                f'密度推断为 mm-tonne-s 制，但 *DLOAD GRAV 幅值为 {bad_grav}，自重缩水 1000 倍且零报错。',
                '将 GRAV 幅值改为 9810 (mm/s^2)。')

        bad_gc = [(loc, m, g) for loc, m, g in st['damage_energies'] if g > 50.0]
        if bad_gc:
            add('UNI-03', 'WARN', '断裂能 Gc > 50（mm 制下疑似误填 J/m^2 原值）',
                f'检测到 *DAMAGE EVOLUTION, TYPE=ENERGY 数值较高：{bad_gc[:3]}（mm 制典型复材/胶层为 0.1~5 N/mm）。',
                '核对是否漏乘 1e-3（1 N/mm = 1000 J/m^2）。')

        bad_cp = [(loc, m, c) for loc, m, c in st['specific_heats'] if c < 1e5]
        if bad_cp:
            add('UNI-04', 'BLOCK', '比热容 < 1e5（mm-tonne-s 制疑似漏乘 10^6）',
                f'检测到 *SPECIFIC HEAT 偏低：{bad_cp[:3]}，将导致热力耦合温升暴涨 10^6 倍。',
                'mm-tonne-s 制下比热容单位为 mJ/(tonne·K)，须在 SI 值上乘 1e6（钢约 4.6e8）。')

    # 单元类型（按真实单元数量占比分级，避免少量过渡元误杀）
    ecounts = st['element_counts']
    total_elems = max(1, sum(ecounts.values()))
    for bad_e in ('C3D4', 'CPS3', 'CPE3'):
        cnt = ecounts[bad_e]
        if cnt > 0:
            pct = cnt / total_elems * 100.0
            lvl = 'WARN' if pct < 1.0 else 'BLOCK'
            add('ELM-01', lvl, f'检测到一阶单纯形过刚单元 {bad_e}（{cnt} 个，占比 {pct:.2f}%）',
                'Abaqus BMK §2.3.5 证实其弯曲刚度虚高 500–1000 倍；极少量非受力过渡可接受，主体承弯禁用。',
                '核实其所在区域是否为主承力/弯曲区；承弯主体切换 C3D10M、C3D20R 或扫掠六面体。')

    lock_e = [f'{e}({ecounts[e]})' for e in ('C3D8', 'CPS4', 'CPE4') if ecounts[e] > 0]
    if lock_e:
        add('ELM-02', 'WARN', f'存在一阶全积分单元（剪切自锁风险）：{", ".join(lock_e)}',
            'BMK §2.3.5 实证 C3D8 弯曲挠度可低至理论值的 0.034（刚度虚高 ~29 倍）。',
            '如位于弯曲主导区，改用 C3D8I（正交网格）、C3D20R 或厚度 >=4 层的 C3D8R。')

    if ecounts['C3D8I'] > 0:
        add('ELM-03', 'WARN', f'使用非协调模式 C3D8I（{ecounts["C3D8I"]} 个）：须严查面内梯形畸变',
            'BMK §2.3.5 实证 C3D8I 在 15° 梯形畸变下归一化挠度从 0.997 暴跌至 0.411（误差近 60%）。',
            '检查弯曲区网格面内 Skew <= 10°–15° 与锥度；存在梯形畸变时换 C3D20R。')

    if any(ecounts[e] > 0 for e in ('C3D4H', 'C3D6H')):
        add('ELM-04', 'WARN', '检测到 C3D4H / C3D6H 杂交单元',
            '官方禁止 C3D4H/C3D6H 单独填满复杂实体域（压力自由度过约束）。',
            '确认仅用于极少量过渡，主体改用 C3D8RH/C3D8H/C3D10MH。')

    high_nu = [(loc, m, nu) for loc, m, nu in st['elastic_poissons'] if nu > 0.48]
    has_hybrid = any(e.endswith('H') or 'RH' in e or 'MH' in e for e in ecounts)
    if high_nu and not has_hybrid:
        add('ELM-05', 'BLOCK', '近不可压缩材料 (nu > 0.48) 未匹配杂交单元',
            f'高泊松比 {high_nu[:3]} 但无杂交单元（*H），极易触发体积自锁与 PRESS 棋盘格。',
            '切换为 C3D8H / C3D8RH / C3D20H / C3D10MH。')

    has_any_static = any(s['procedure'] in ('STATIC', 'STATIC_RIKS') for s in st['steps'])
    has_any_explicit = any(s['procedure'] == 'EXPLICIT' for s in st['steps'])

    for loc, params, flags in st['section_controls']:
        hg = params.get('HOURGLASS', '')
        if hg == 'VISCOUS' and has_any_static:
            add('ELM-06', 'BLOCK', f'静力分析步禁用纯粘性沙漏 HOURGLASS=VISCOUS ({loc})',
                'VISCOUS 对持续静载无刚度抗沙漏漂移（USB §27.1.4）。',
                'Standard 静力切换 STIFFNESS（默认）或视工况选 ENHANCED；Explicit 拟静态用 RELAX STIFFNESS。')
        elif hg == 'ENHANCED' and (st['plastic_iso_first_rows'] or st['has_user_material']):
            add('ELM-07', 'WARN', f'非线性/子程序模型启用了 HOURGLASS=ENHANCED ({loc})',
                'USB §27.1.4 警告 ENHANCED 在弯曲伴随塑性屈服中可能偏刚，且 15° 梯形畸变误差达 58.9%。',
                '核查弯曲区面内 Skew <= 10°–15°；弯曲塑性主导区用 RELAX STIFFNESS（>=4 层）或 C3D20R 对照复核。')

    if st['has_distortion_ctrl_no'] and has_any_explicit:
        add('ELM-08', 'WARN', 'Explicit 模型显式关闭了 DISTORTION CONTROL=NO',
            '大变形/压溃中易引发单元反卷负体积中止，须确认是否因特定子程序/软化要求而关闭。',
            '关注大变形区单元畸变与局部 ALLAE/ALLIE。')

    if st['has_user_material']:
        add('SUB-01', 'NEED_DATA', '模型调用了用户子程序 *USER MATERIAL',
            '本 Skill 负责系统级建模与结果可信度；子程序内部回映、Voigt 槽位、PROPS/STATEV 契约与 DDSDDE 需另行审计。',
            '同步对用户子程序执行源码级回映算法、Voigt 槽位、PROPS/STATEV 契约与 DDSDDE 有限差分审计。')

    # C3D10 接触陷阱
    if (ecounts['C3D10'] > 0 or ecounts['C3D10HS'] > 0) and st['contact_pairs']:
        n2s_pairs = [loc for loc, p, fl in st['contact_pairs'] if p.get('TYPE', 'NODE TO SURFACE') != 'SURFACE TO SURFACE']
        if n2s_pairs:
            add('CON-01', 'BLOCK', 'C3D10 / C3D10HS 存在 Node-to-Surface 接触高危配置',
                f'接触对 {n2s_pairs[:4]} 未显式设 TYPE=SURFACE TO SURFACE（.inp 默认 N2S）；C3D10 角点等效接触力为 0，官方禁止配 N2S 硬接触。',
                '改为 TYPE=SURFACE TO SURFACE（配 Penalty）或升级从面为 C3D10M。')

    # 壳偏置、坐标系与复材 SYMMETRIC 奇数层翻倍陷阱
    big_off = [(loc, p.get('OFFSET')) for loc, p, fl, _ in st['shell_sections']
               if p.get('OFFSET') not in (None, 'SPOS', 'SNEG', '0', '0.0', '0.5', '-0.5')
               and (parse_float(p.get('OFFSET', '')) is not None and abs(parse_float(p.get('OFFSET', ''))) > 0.5)]
    if big_off:
        add('SHL-01', 'WARN', '壳单元存在大表面偏置 |OFFSET| > 0.5',
            f'检测到偏置：{big_off[:3]}。高曲率区表面积积分失真，Explicit 转动惯量按 offset^2 放大。',
            '大偏置官方建议改用 MPC 连接而非硬设大 OFFSET。')

    sym_comp = [(loc, cnt) for loc, p, fl, cnt in st['shell_sections'] if 'COMPOSITE' in fl and 'SYMMETRIC' in fl]
    if sym_comp:
        add('CMP-01', 'WARN', f'复合壳启用了 SYMMETRIC 对称镜像（{sym_comp[:3]}）：谨防奇数层中面翻倍',
            'Abaqus SYMMETRIC 会将输入的全部铺层整段镜像（输出层数恒为输入层数的 2 倍）；若想建奇数层合板（如 [0/90/0]），未将中间层厚度减半会悄悄使中面厚度翻倍。',
            '核对输出总厚度与铺层数是否符合设计；奇数层合板须将中层厚度减半或去掉 SYMMETRIC 全展开。')

    has_shell = bool(st['shell_sections']) or any(e.startswith(('S4', 'S3', 'S8', 'SC8', 'SC6')) for e in ecounts)
    if has_shell and st['orientations'] == 0:
        add('SHL-02', 'WARN', '壳/连续壳模型未见显式 *ORIENTATION 定义',
            '默认 1 轴投影在法向与全局 X 轴夹角 <= 0.1° 时会突跳 90° 至 Z 轴；法向 >160° 静默反转零警告。',
            '各向异性/复材壳强制显式绑定 *ORIENTATION，核验法向与 SORIENT（SC8R 必查 STH 云图）。')

    # 接触与摩擦（按 Step 独立检查）
    small_sl = [loc for loc, p, fl in st['contact_pairs'] if 'SMALL SLIDING' in fl]
    if small_sl:
        add('CON-02', 'WARN', f'接触对显式启用了 SMALL SLIDING ({small_sl[:4]})',
            '大相对位移下 SMALL SLIDING 不报错但接触法向与传力严重失真。',
            '非线性/大滑移改用默认 FINITE SLIDING；若保留则算后验证 max(CSLIP)/L_elem < 0.2。')

    max_mu = max([mu for _, mu in st['frictions']], default=0.0)
    for s in st['steps']:
        is_imp_nl = s['procedure'] in ('STATIC', 'STATIC_RIKS', 'DYNAMIC_IMPLICIT', 'DYNAMIC_QS')
        if is_imp_nl and (max_mu >= 0.15 or st['has_drucker_prager'] or s['has_follower_cload']):
            if s['unsymm'] != 'YES':
                add('CON-03', 'WARN', f'{s["name"]}({s["loc"]}) 摩擦(mu={max_mu:g})/非关联塑性/随动载荷下未显式开启 UNSYMM=YES',
                    'Abaqus 仅在 mu>0.2 自动切非对称；0.15~0.20 临界区、Drucker-Prager 或 FOLLOWER 仍默认对称求解器，易丧失二阶收敛。',
                    '在该隐式 *STEP 行显式增加 UNSYMM=YES。')

    for loc, p in st['contact_controls']:
        sf = parse_float(p.get('STIFFNESS SCALE FACTOR', ''))
        if sf is not None and (sf > 100.0 or sf < 0.01):
            add('CON-04', 'WARN', f'接触罚刚度缩放因子极端 (STIFFNESS SCALE FACTOR={sf:g}, {loc})',
                '过大引发矩阵病态与 SDI 颤振，过小造成显著穿透失真。',
                '建议回退默认 1.0 或在 [0.1, 10] 区间微调。')

    if (st['contact_pairs'] or st['general_contact']) and not st['surface_smoothing']:
        add('CON-05', 'NEED_DATA', '未检测到曲面几何平滑 (*SURFACE SMOOTHING / GEOMETRIC CORRECTION)',
            '若模型含螺栓孔、销轴、L 型圆弧段等曲面接触，离散多边形会引起虚假干涉与 CPRESS 锯齿。',
            'General Contact 用 *SURFACE PROPERTY ASSIGNMENT, PROPERTY=GEOMETRIC CORRECTION；Contact Pair 用 *SURFACE SMOOTHING + GEOMETRIC CORRECTION=。')

    if st['ties']:
        no_tol = [loc for loc, p in st['ties'] if 'POSITION TOLERANCE' not in p]
        adj_yes = [loc for loc, p in st['ties'] if p.get('ADJUST', 'YES') != 'NO']
        if no_tol:
            add('TIE-01', 'WARN', f'*TIE 未显式限定 POSITION TOLERANCE ({no_tol[:4]})',
                '基于单元主面默认按面元对角线 5% (N2S) / 10% (S2S) 抓捕绑定，窄缝处易跨件误粘连。',
                '显式限定合理 POSITION TOLERANCE，并确认从面未与 BC/其他约束重复形成过约束链。')
        if adj_yes and st['cohesive_sections']:
            add('TIE-02', 'WARN', '含薄胶层模型中 *TIE 处于默认 ADJUST=YES',
                f'*TIE {adj_yes[:4]} 会将从面节点无应变拉贴至主面；若存在弧面弦差可能拉扁薄 COH3D8 单元。',
                '核查初始装配间隙与调整后单元 Jacobian，必要时优先共节点或设 ADJUST=NO。')

    kin_cpl = [loc for loc, k, p in st['couplings'] if k == '*KINEMATIC']
    if kin_cpl:
        add('BC-01', 'WARN', f'检测到 *KINEMATIC 耦合 ({kin_cpl[:4]})',
            'KINEMATIC 锁死耦合面局部变形（人为刚化）；柱/球面简支若漏配 *TRANSFORM 会在全局直角系锁死周向运动。',
            '柔性受力面优先改 *DISTRIBUTING；柱面耦合务必配套 *TRANSFORM, TYPE=C。')

    # *INCLUDE 异常（循环引用或超递归深度）直接拦截
    if st.get('include_errors'):
        add('INC-02', 'BLOCK', f'检测到 *INCLUDE 递归异常 ({len(st["include_errors"])} 处)',
            '; '.join(st['include_errors'][:4]),
            '消除循环引用或降低 *INCLUDE 嵌套深度，否则输入解析不完整。')

    # 螺栓预紧力（逐颗预紧参考节点、逐 Step 状态机核查，拦截 Step-2 漏锁与 OP=NEW 清除）
    if st['pretension_nodes']:
        if has_any_explicit:
            add('BLT-00', 'BLOCK', 'Abaqus/Explicit 不支持原生 *PRE-TENSION SECTION',
                '检测到 *PRE-TENSION SECTION 与 *DYNAMIC, EXPLICIT 共存。',
                'Explicit 请改用 Standard 预紧后 *IMPORT、正交单轴降温法（含串联刚度反标）或 Connector 连接器法。')
        if len(st['steps']) < 2:
            add('BLT-01', 'NEED_DATA', f'检测到 {len(st["pretension_nodes"])} 处 *PRE-TENSION SECTION，当前仅含 1 个分析步',
                '单步仅完成预紧加载；若后续续接工作外载步，必须对所有预紧参考节点切换 *BOUNDARY, FIXED。',
                '多步工作加载时对每颗螺栓参考节点施加 *BOUNDARY, FIXED（Fix at current length）。')
        else:
            # 逐颗螺栓、逐工作步 (Step 2..N) 追踪 FIXED 锁定状态（遇 OP=NEW 且未重申 FIXED 则视为清除！）
            unlocked_events = []
            for loc_p, pn in st['pretension_nodes']:
                is_fixed = False
                for s in st['steps'][1:]:
                    if s['boundary_op_new']:
                        is_fixed = pn in s['boundary_fixed_targets']
                    else:
                        if pn in s['boundary_fixed_targets']:
                            is_fixed = True
                    if not is_fixed:
                        unlocked_events.append((pn, s['name'], '被 OP=NEW 清空后未重申 FIXED' if s['boundary_op_new'] else '未施加 FIXED 锁长'))
            any_fixed_ever = any(s['boundary_fixed_targets'] for s in st['steps'][1:])
            if not any_fixed_ever:
                add('BLT-01', 'BLOCK', f'存在 {len(st["pretension_nodes"])} 处 *PRE-TENSION SECTION 但后续工作步完全未见 *BOUNDARY, FIXED',
                    '后续工作步未锁死预紧伸长量，将导致外载下螺栓轴力被强行恒定或归零。',
                    '在紧随预紧步的第一个工作步即对每个预紧参考节点施加 *BOUNDARY, FIXED，且后续 OP=NEW 步务必重申。')
            elif unlocked_events:
                sample = '; '.join(f'{pn}@{sn}({why})' for pn, sn, why in unlocked_events[:4])
                # 若紧邻预紧步的 Step-2 就漏锁或被 OP=NEW 清空，直接 BLOCK
                first_work_name = st['steps'][1]['name']
                is_critical = any((sn == first_work_name) or ('OP=NEW' in why) for _, sn, why in unlocked_events)
                add('BLT-01', 'BLOCK' if is_critical else 'WARN',
                    f'螺栓预紧节点在部分工作步未处于 FIXED 锁长状态（{len(unlocked_events)} 处异常）',
                    f'异常明细：{sample}（若节点经 NSET 间接施加 FIXED，请核对集合展开映射）。',
                    '确保每颗预紧参考节点在紧随预紧步的 Step-2 即锁定 FIXED，且在后续任何 OP=NEW 步中重新声明。')
            else:
                add('BLT-01', 'PASS', f'全部 {len(st["pretension_nodes"])} 处螺栓预紧参考节点在所有工作步均保持 FIXED 锁长',
                    '逐节点、逐工作步状态机核对通过（已校验 Step-2 及时锁长与 OP=NEW 继承）。',
                    '核实预紧切面位于无约束裸露螺杆中段。')

    # 逐 Step 检查：OP=NEW、NLGEOM、BUCKLE、STABILIZE/VF、*CONTROLS、OUT-01、OUT-02、Explicit 幅值
    for s in st['steps']:
        if s.get('nlgeom_illegal_off'):
            add('GEO-01B', 'WARN', f'{s["name"]}({s["loc"]}) 尝试在前步 NLGEOM=YES 后设置 NLGEOM=NO',
                'Abaqus 官方规定一旦前序分析步开启几何非线性 (NLGEOM=YES)，后续分析步不可将其关闭。',
                '删除无效的 NLGEOM=NO 或确认各步几何非线性需求一致。')
        if s['boundary_op_new']:
            add('BC-02', 'WARN', f'{s["name"]}({s["loc"]}) 使用了 *BOUNDARY, OP=NEW',
                'OP=NEW 会清空前一步全部支座与对称边界，且 Abaqus 要求同步所有 *BOUNDARY 均须用 OP=NEW。',
                '逐条核对本步是否已完整重申全部需保留的支座与对称约束。')

        if s['procedure'] == 'BUCKLE' and not st['has_imperfection']:
            add('GEO-02', 'WARN', f'{s["name"]}({s["loc"]}) 为线性特征值屈曲 *BUCKLE',
                '若本文件仅作 Job-1 提取屈曲模态供 Job-2 *IMPERFECTION 使用则合法；但严禁直接拿线性特征值当真实极限承载力（常高估 10%–41.8%）。',
                '后续必须用 Job-2 引入 *IMPERFECTION 并做 Riks 或非线性 *DYNAMIC 塌陷验算。')

        if s['procedure'] in ('STATIC', 'STATIC_RIKS', 'DYNAMIC_IMPLICIT', 'DYNAMIC_QS'):
            if (st['contact_pairs'] or st['general_contact'] or has_shell) and not s['nlgeom_effective']:
                add('GEO-01', 'WARN', f'{s["name"]}({s["loc"]}) 含接触/壳体但 NLGEOM 未开启',
                    '薄壁/大转动/接触滑移下关闭几何非线性会产生刚体转动虚假应变。',
                    '核实是否应开启 NLGEOM=YES（开启后核对 *CLOAD 是否需加 FOLLOWER）。')

        if s['stabilize'] and not s['vf_output']:
            add('SLV-01', 'WARN', f'{s["name"]}({s["loc"]}) 开启了 STABILIZE 但本步未请求节点粘性力 VF 输出',
                '仅查全局 ALLSD/ALLIE < 5% 易被大块弹性区稀释掩盖局部被阻尼冻死（Krueger 2008 / Chen 2024）。',
                '在该步 *NODE OUTPUT 补加 VF，并将阻尼因子下调 1–2 个数量级做灵敏度验证。')

        for loc, hdr, dlines in s['controls_field']:
            rn, cn = None, None
            if dlines:
                toks = split_csv_quoted(dlines[0])
                if len(toks) >= 1:
                    rn = parse_float(toks[0])
                if len(toks) >= 2:
                    cn = parse_float(toks[1])
            relaxed = (rn is not None and rn > 0.005) or (cn is not None and cn > 0.01)
            if relaxed:
                add('SLV-02', 'BLOCK', f'{s["name"]} 确认通过 *CONTROLS, PARAMETERS=FIELD 放宽了平衡容差 ({loc})',
                    f'实测 Rn={rn} (默认 0.005), Cn={cn} (默认 0.01)，强行放宽平衡残差极易制造伪收敛。',
                    '恢复默认容差；接触收敛困难优先治接触或用 ANALYSIS=DISCONTINUOUS，禁止放宽平衡残差。')
            else:
                add('SLV-02', 'WARN', f'{s["name"]} 存在自定义 *CONTROLS, PARAMETERS=FIELD ({loc})，未检出放宽 Rn/Cn',
                    f'首行解析 Rn={rn}, Cn={cn}（<= 默认 0.005/0.01，可能为收紧容差或调整其他场控制项）。',
                    '人工确认数据行其余字段未引入非物理平衡放宽。')

        # 复合壳截面点输出：Standard 默认仅顶底，Explicit 默认全截面点
        if has_shell and s['procedure'] in ('STATIC', 'STATIC_RIKS', 'DYNAMIC_IMPLICIT', 'DYNAMIC_QS'):
            if not s['allsectionpts']:
                add('OUT-01', 'WARN', f'{s["name"]} (Standard) 壳单元未显式指定 ALLSECTIONPTS 或多截面点列表',
                    'Abaqus/Standard 默认仅保存壳顶/底截面点，复材中间铺层应力/损伤会漏存（注：Explicit 默认输出全截面点）。',
                    '在 *ELEMENT OUTPUT 添加 ALLSECTIONPTS 参数（或 CAE 选 All section points）。')

        # 能量输出完备性（识别 VARIABLE=PRESELECT / ALL）
        if s['procedure'] in ('STATIC', 'STATIC_RIKS', 'EXPLICIT', 'DYNAMIC_IMPLICIT', 'DYNAMIC_QS'):
            if not s['history_preselect']:
                req_e = {'ALLIE', 'ALLAE', 'ETOTAL'}
                if s['procedure'] == 'EXPLICIT':
                    req_e.update({'ALLKE', 'ALLVD'})
                if s['stabilize']:
                    req_e.add('ALLSD')
                missing_e = sorted(req_e - s['output_vars'])
                if missing_e:
                    add('OUT-02', 'WARN', f'{s["name"]} 能量历史输出缺少关键变量: {", ".join(missing_e)}',
                        '未启用 VARIABLE=PRESELECT 且未显式请求上述能量变量，算后将无法完成能量闭环验真。',
                        '在 *OUTPUT, HISTORY 下补齐 VARIABLE=PRESELECT 或在 *ENERGY OUTPUT 中补齐上述变量。')

        if s['procedure'] == 'EXPLICIT':
            has_smooth = any(d == 'SMOOTH STEP' for _, _, d in st['amplitudes'])
            if not has_smooth:
                add('EXP-01', 'WARN', f'{s["name"]} (Explicit) 未检测到 SMOOTH STEP 幅值',
                    '拟静态显式分析用线性 RAMP 会在 t=0 产生加速度脉冲激发高频应力波（真实阶跃冲击工况可忽略）。',
                    '拟静态显式加载改用 5 次多项式 *AMPLITUDE, DEFINITION=SMOOTH STEP。')

    # 弹塑性、CZM、Hashin、质量缩放与删除
    bad_pl = [(loc, m, sig, ep) for loc, m, sig, ep in st['plastic_iso_first_rows'] if abs(ep) > 1e-12]
    if bad_pl:
        add('MAT-01', 'BLOCK', '*PLASTIC (ISOTROPIC) 硬化表首行塑性应变不为 0.0',
            f'异常条目：{bad_pl[:3]}。疑似直接填入了总应变或工程应变。',
            '按真应力=nom*(1+eps)、真塑性应变=ln(1+eps)-sigma_true/E 换算，首行第 2 列必须严格为 0.0。')

    if st['cohesive_sections']:
        spec_coh = [loc for loc, p in st['cohesive_sections']
                    if p.get('RESPONSE', 'TRACTION SEPARATION') == 'TRACTION SEPARATION'
                    and p.get('THICKNESS', 'SPECIFIED') == 'SPECIFIED']
        low_k = [(loc, m, vals) for loc, m, vals in st['elastic_traction'] if min(vals) < 1e4]
        if spec_coh and low_k and is_mm_unit:
            add('CZM-01', 'WARN', 'CZM TRACTION 刚度 < 1e4 MPa/mm（疑似混淆体模量 E3 与等效刚度 E3/t）',
                f'低牵引刚度：{low_k[:3]}。Turon (2007) 建议 K >= 50*E3/t（常为 1e4~1e6 MPa/mm）。',
                '核对是否将体模量直接填入牵引刚度；Explicit 下同时核对面密度 rho_coh = rho_bulk * t。')
        add('CZM-02', 'NEED_DATA', '内聚区网格密度 Ne = l_cz / l_e 需人工/网格核验',
            '静态扫描无法获取裂纹扩展方向局部单元尺寸 l_e。Turon (2007) / Harper (2008) 证实 Ne < 3 时峰值载荷可高估 > 2 倍。',
            '区分 Mode I/II 按保守 M=0.5~0.88 计算 l_cz，确认裂纹区至少含 3–5 个内聚单元。')

    if st['has_hashin']:
        solid_3d = [e for e in ecounts if e.startswith('C3D')]
        if solid_3d and not has_shell:
            add('MAT-02', 'BLOCK', '内置 Hashin 损伤仅限平面应力单元，不兼容纯 3D 实体网格',
                f'模型含 3D 实体 {solid_3d} 且无壳/连续壳，内置 Hashin 无法直接用于 3D 实体。',
                '改用 S4R/SC8R + 层间 CZM，或使用支持 sigma33/tau13/tau23 的 3D Hashin/Puck 子程序。')
        else:
            add('MAT-02', 'WARN', '内置 Hashin 存在三维面外应力盲区',
                '内置 Hashin 仅用于平面应力单元，忽略 sigma33/tau13/tau23 且不支持同向拉-压交替疲劳累积。',
                '厚壁、L 型拐角或夹芯根部节点须耦合层间 COH3D8 或 3D 子程序。')

    if (st['has_element_deletion'] or st['has_depvar_delete']) and has_any_explicit and not st['has_interior_surface']:
        del_src = f'*Depvar, delete={st["has_depvar_delete"][1]} ({st["has_depvar_delete"][0]})' if st['has_depvar_delete'] else 'ELEMENT DELETION=YES'
        add('SOF-01', 'WARN', f'显式启用单元删除 ({del_src}) 但未见 INTERIOR 内部表面定义',
            '外层单元删除后暴露出的内部面若未纳入接触域，压缩/碰撞下会直接互相穿透。',
            '确认 General Contact 覆盖内部面或显式定义 *SURFACE, TYPE=ELEMENT 配 INTERIOR。')

    for loc, kw, p in st['mass_scalings']:
        if p.get('TYPE', 'UNIFORM') == 'UNIFORM':
            add('EXP-02', 'WARN', f'检测到全局均匀质量缩放 TYPE=UNIFORM ({kw}, {loc})',
                '全局缩放直接扭曲所有单元惯性与自振频率；真实冲击禁用，拟静态亦不如 BELOW MIN 精准。',
                '优先改为 TYPE=BELOW MIN 仅放大极少数小步长单元，并做 DT 减半对照。')

    return findings


def render_markdown(st, findings):
    counts = Counter(f['status'] for f in findings)
    verdict = '拒绝放行（含红灯阻断项）' if counts['BLOCK'] else (
        '附条件可用（存在黄灯/待补查项）' if (counts['WARN'] or counts['NEED_DATA']) else '静态预检未发现异常（注：算前未报异常 ≠ 模型已 PASS，仍须算后验真）'
    )
    ecounts_str = ', '.join(f'{k}: {v:,}' for k, v in st['element_counts'].most_common())
    lines = [
        f'# Abaqus `.inp` 静态扫雷报告 v1.0：`{os.path.basename(st["file"])}`',
        '',
        '### 可信度警示标牌（Placard）',
        f'- **综合判定**：**{verdict}**（🔴 BLOCK: `{counts["BLOCK"]}` ｜ 🟡 WARN: `{counts["WARN"]}` ｜ ⚪ NEED_DATA: `{counts["NEED_DATA"]}` ｜ 🟢 PASS: `{counts["PASS"]}`）',
        f'- **模型概况**：大小 `{st["size_mb"]} MB` ｜ 逻辑行 `{st["lines"]:,}` ｜ 推断单位 `{st.get("inferred_units")}` ｜ 分析步 `{len(st["steps"])}` (`{[s["procedure"] for s in st["steps"]]}`)',
        f'- **真实单元统计**：`{{{ecounts_str}}}`',
        '',
        '### 逐项核查结果',
        '| 编号 | 状态 | 核查项 | 发现详情 | 修正建议 |',
        '| :--- | :---: | :--- | :--- | :--- |',
    ]
    badge = {'BLOCK': '🔴 BLOCK', 'WARN': '🟡 WARN', 'PASS': '🟢 PASS', 'NEED_DATA': '⚪ NEED_DATA'}
    order = {'BLOCK': 0, 'WARN': 1, 'NEED_DATA': 2, 'PASS': 3}
    for f in sorted(findings, key=lambda x: (order[x['status']], x['code'])):
        lines.append(f'| `{f["code"]}` | {badge[f["status"]]} | {f["title"]} | {f["detail"]} | {f["fix"]} |')
    return '\n'.join(lines)


def main():
    ap = argparse.ArgumentParser(description='Abaqus .inp 只读深度扫雷审计脚本 v1.0')
    ap.add_argument('inp', help='待检查的 .inp 文件路径')
    ap.add_argument('--json', action='store_true', help='以 JSON 格式输出结果')
    args = ap.parse_args()

    if not os.path.isfile(args.inp):
        sys.stderr.write(f'ERROR: 找不到文件 {args.inp}\n')
        sys.exit(2)

    st = stream_audit_inp(args.inp)
    findings = evaluate_rules(st)
    if args.json:
        print(json.dumps({
            'summary': {
                'file': st['file'], 'size_mb': st['size_mb'], 'lines': st['lines'],
                'inferred_units': st.get('inferred_units'),
                'steps': [{'idx': s['idx'], 'name': s['name'], 'procedure': s['procedure'],
                           'nlgeom_effective': s['nlgeom_effective'], 'unsymm': s['unsymm'],
                           'stabilize': s['stabilize']} for s in st['steps']],
                'element_counts': dict(st['element_counts']),
            },
            'findings': findings,
        }, ensure_ascii=False, indent=2))
    else:
        print(render_markdown(st, findings))

    sys.exit(1 if any(f['status'] == 'BLOCK' for f in findings) else 0)


if __name__ == '__main__':
    main()
