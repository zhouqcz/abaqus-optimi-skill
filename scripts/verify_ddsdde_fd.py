#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Abaqus UMAT 一致切线矩阵 (DDSDDE) 有限差分 (FD) 只读专审脚本 v1.0
定位：对完整离散本构映射做逐列中心差分 / 左单边 / 右单边审计，区分：
  - PASS：与解析 DDSDDE 高度一致
  - NON_SMOOTH_SWITCH：活跃集切换/硬化表拐点（左右单边差异大，但解析匹配其一）
  - FACTOR_OF_TWO_ERROR：疑似工程/张量剪切因子 2 错位
  - BLOCK：一致切线实现存在显著误差（破坏二次收敛）

输入 JSON 格式示例（由用户 Fortran/Python 单点驱动导出）：
{
  "ntens": 6,
  "ndi": 3,
  "nshr": 3,
  "h": 1e-7,
  "ddsdde": [[...], ...],          # ntens x ntens 解析切线矩阵
  "stress_base": [...],            # ntens 基准应力（可选，用于单边差分）
  "stress_plus": [[...], ...],     # ntens x ntens，第 j 行是 +h*e_j 扰动后的应力向量
  "stress_minus": [[...], ...]     # ntens x ntens，第 j 行是 -h*e_j 扰动后的应力向量
}
用法：
  python verify_ddsdde_fd.py <fd_payload.json> [--tol 1e-4]
  python verify_ddsdde_fd.py --self-test
"""

import json
import math
import os
import sys


def vec_norm(v):
    return math.sqrt(sum(x * x for x in v))


def col_diff_err(col_a, col_b):
    diff = [a - b for a, b in zip(col_a, col_b)]
    denom = max(vec_norm(col_a), vec_norm(col_b), 1e-12)
    return vec_norm(diff) / denom


def audit_ddsdde(data, tol=1e-4):
    if tol <= 0 or not math.isfinite(tol):
        print(f'[ERROR] 非法容差阈值 tol={tol}，必须为有限正数。')
        return 2
    ntens = int(data['ntens'])
    ndi = int(data.get('ndi', 3 if ntens >= 4 else 2))
    h_raw = data['h']
    h_vec = [float(h_raw)] * ntens if isinstance(h_raw, (int, float)) else [float(x) for x in h_raw]
    if len(h_vec) != ntens or any((not math.isfinite(x)) or x <= 0.0 for x in h_vec):
        print(f'[ERROR] 扰动步长 h 非法（需长度为 {ntens} 且全部为有限正数）：{h_vec}')
        return 2

    # 有限变形 Kirchhoff 应力范围门禁：Abaqus/Standard 有限变形下 DDSDDE = (1/J) * d(Delta(J*sigma)) / d(Delta eps)
    finite_strain = bool(data.get('finite_strain', False))
    stress_measure = str(data.get('stress_measure', 'CAUCHY')).upper()
    j_base = data.get('J_base', data.get('J', None))
    j_plus = data.get('J_plus', None)
    j_minus = data.get('J_minus', None)
    if finite_strain and stress_measure == 'CAUCHY' and (j_base is None or j_plus is None or j_minus is None):
        print('# Abaqus UMAT `DDSDDE` 一致切线有限差分专审报告 v1.0')
        print()
        print('### 可信度警示标牌（Placard）')
        print('- **综合判定**：**⚪ NEED_DATA（有限变形 Cauchy 应力缺少体积比 J，不可直接做小应变 FD 校验）**')
        print('- **依据**：Abaqus/Standard 有限变形下 UMAT 一致切线定义为 `(1/J) * d(Δ(J*σ))/d(Δε)`（Kirchhoff 应力测度）；请补充 `J_base / J_plus / J_minus`（或直接传入 Kirchhoff 应力并设 `"stress_measure": "KIRCHHOFF"`）。')
        return 2

    ddsdde = [[float(x) for x in row] for row in data['ddsdde']]
    s_plus = [[float(x) for x in row] for row in data['stress_plus']]
    s_minus = [[float(x) for x in row] for row in data['stress_minus']]
    s_base = [float(x) for x in data['stress_base']] if 'stress_base' in data and data['stress_base'] is not None else None

    if (len(ddsdde) != ntens or any(len(r) != ntens for r in ddsdde)
            or len(s_plus) != ntens or any(len(r) != ntens for r in s_plus)
            or len(s_minus) != ntens or any(len(r) != ntens for r in s_minus)
            or (s_base is not None and len(s_base) != ntens)):
        print(f'[ERROR] 输入矩阵/向量维度与 ntens={ntens} 不匹配。')
        return 2
    all_nums = [x for row in (ddsdde + s_plus + s_minus) for x in row] + (s_base if s_base is not None else [])
    if any(not math.isfinite(x) for x in all_nums):
        print('[ERROR] 输入矩阵/向量包含 NaN 或 Inf，请先排查局部本构溢出。')
        return 2

    # 若为有限变形且提供了 J_base / J_plus / J_minus，自动换算为 Kirchhoff 导数 (1/J_base)*d(J*sigma)/d(eps)
    use_kirchhoff = finite_strain and stress_measure == 'CAUCHY' and (j_base is not None)
    if use_kirchhoff:
        jb = float(j_base)
        if (not math.isfinite(jb)) or jb <= 0:
            print(f'[ERROR] 非法体积比 J_base={jb}。')
            return 2
        if len(j_plus) != ntens or len(j_minus) != ntens:
            print(f'[ERROR] J_plus / J_minus 长度必须等于 ntens={ntens}。')
            return 2
        jp_vals = [float(x) for x in j_plus]
        jm_vals = [float(x) for x in j_minus]
        if any((not math.isfinite(x)) or x <= 0 for x in jp_vals + jm_vals):
            print('[ERROR] J_plus / J_minus 必须全部为有限正数。')
            return 2
        s_plus = [[(jp_vals[j] / jb) * s_plus[j][i] for i in range(ntens)] for j in range(ntens)]
        s_minus = [[(jm_vals[j] / jb) * s_minus[j][i] for i in range(ntens)] for j in range(ntens)]
        # s_base 仍为 (jb/jb)*s_base = s_base

    # 对称性体检
    asym_num = 0.0
    mat_norm = 0.0
    for i in range(ntens):
        for j in range(ntens):
            mat_norm += ddsdde[i][j] ** 2
            asym_num += (ddsdde[i][j] - ddsdde[j][i]) ** 2
    asym_ratio = math.sqrt(asym_num) / max(math.sqrt(mat_norm), 1e-12)

    # 构建数值切线列并逐列分类
    fd_center = [[0.0] * ntens for _ in range(ntens)]
    col_reports = []
    n_block = n_warn = n_pass = 0

    for j in range(ntens):
        hj = h_vec[j]
        ana_col = [ddsdde[i][j] for i in range(ntens)]
        cen_col = [(s_plus[j][i] - s_minus[j][i]) / (2.0 * hj) for i in range(ntens)]
        for i in range(ntens):
            fd_center[i][j] = cen_col[i]

        err_c = col_diff_err(ana_col, cen_col)
        err_r = err_l = lr_gap = None
        if s_base is not None:
            r_col = [(s_plus[j][i] - s_base[i]) / hj for i in range(ntens)]
            l_col = [(s_base[i] - s_minus[j][i]) / hj for i in range(ntens)]
            err_r = col_diff_err(ana_col, r_col)
            err_l = col_diff_err(ana_col, l_col)
            lr_gap = col_diff_err(r_col, l_col)

        # 检查是否疑似剪切列 2 倍因子错位
        err_2x = col_diff_err([2.0 * x for x in ana_col], cen_col)
        err_half = col_diff_err([0.5 * x for x in ana_col], cen_col)

        if err_c <= tol:
            st = '🟢 PASS'
            cls = 'CENTER_MATCH'
            note = '中心差分精确吻合'
            n_pass += 1
        elif s_base is not None and lr_gap is not None and lr_gap > 10.0 * tol and min(err_r, err_l) <= 5.0 * tol:
            st = '🟡 WARN'
            cls = 'NON_SMOOTH_SWITCH'
            side = '右单边' if err_r <= err_l else '左单边'
            note = f'左右单边差异大 ({lr_gap:.2e})，解析切线贴合{side} ({min(err_r, err_l):.2e})，属活跃集/硬化表拐点'
            n_warn += 1
        elif j >= ndi and min(err_2x, err_half) <= 5.0 * tol:
            st = '🔴 BLOCK'
            cls = 'FACTOR_OF_TWO_ERROR'
            fac = '偏小 2 倍' if err_2x < err_half else '偏大 2 倍'
            note = f'剪切列解析切线相对数值切线{fac}（工程剪应变 vs 张量剪应变因子 2 错位隐患）'
            n_block += 1
        else:
            st = '🔴 BLOCK'
            cls = 'TANGENT_MISMATCH'
            note = f'解析切线与数值差分显著偏离（中心误差 {err_c:.2e}），将破坏全局二次收敛'
            n_block += 1

        col_reports.append((j + 1, cls, err_c, err_r, err_l, st, note))

    verdict = '存在切线一致性阻断误差（影响全局二次收敛；若平衡已收敛不影响解本身，但软化/大步极易发散）' if n_block > 0 else (
        '附条件通过（存在非光滑活跃集拐点）' if n_warn > 0 else '一致切线矩阵 FD 专审通过'
    )

    scope_txt = '有限变形 Kirchhoff 测度' if (use_kirchhoff or stress_measure == 'KIRCHHOFF') else '小应变 / 小体积变化 Cauchy 测度'
    asym_txt = '（非对称切线：UMAT 须配 `*USER MATERIAL, UNSYMM`，分析步若含摩擦/随动载荷同步核查 `*STEP, UNSYMM=YES`）' if asym_ratio > 1e-4 else '（对称切线）'
    print('# Abaqus UMAT `DDSDDE` 一致切线有限差分专审报告 v1.0')
    print()
    print('### 可信度警示标牌（Placard）')
    print(f'- **综合判定**：**{verdict}**（🔴 BLOCK: `{n_block}` ｜ 🟡 WARN: `{n_warn}` ｜ 🟢 PASS: `{n_pass}`）')
    print(f'- **适用测度**：`{scope_txt}` ｜ **矩阵维度**：`NTENS={ntens}` (`NDI={ndi}, NSHR={ntens-ndi}`) ｜ **容差**：`{tol:.1e}` ｜ **非对称度**：`{asym_ratio:.3e}` {asym_txt}')
    print()
    print('| 应变列 | 诊断分类 | 中心差分误差 | 右单边误差 | 左单边误差 | 判定 | 说明 |')
    print('| :---: | :--- | :---: | :---: | :---: | :---: | :--- |')
    for col_id, cls, ec, er, el, st, note in col_reports:
        er_s = f'`{er:.2e}`' if er is not None else '-'
        el_s = f'`{el:.2e}`' if el is not None else '-'
        print(f'| 第 {col_id} 列 | `{cls}` | `{ec:.2e}` | {er_s} | {el_s} | {st} | {note} |')

    return 1 if n_block > 0 else 0


def run_self_test():
    """内置 3D 各向同性线弹性 + 故意制造第 4 列剪切 2 倍误差的自检用例。"""
    E, nu = 210000.0, 0.3
    lam = E * nu / ((1.0 + nu) * (1.0 - 2.0 * nu))
    G = E / (2.0 * (1.0 + nu))
    C = [
        [lam + 2 * G, lam, lam, 0, 0, 0],
        [lam, lam + 2 * G, lam, 0, 0, 0],
        [lam, lam, lam + 2 * G, 0, 0, 0],
        [0, 0, 0, G, 0, 0],
        [0, 0, 0, 0, G, 0],
        [0, 0, 0, 0, 0, G],
    ]
    h = 1e-7
    eps0 = [1e-3, -3e-4, -3e-4, 5e-4, 2e-4, -1e-4]

    def eval_s(eps):
        return [sum(C[i][j] * eps[j] for j in range(6)) for i in range(6)]

    s0 = eval_s(eps0)
    sp, sm = [], []
    for j in range(6):
        ep = list(eps0); ep[j] += h
        em = list(eps0); em[j] -= h
        sp.append(eval_s(ep))
        sm.append(eval_s(em))

    # Case 1: 完美切线 -> PASS
    rc1 = audit_ddsdde({'ntens': 6, 'ndi': 3, 'h': h, 'ddsdde': C, 'stress_base': s0, 'stress_plus': sp, 'stress_minus': sm})
    # Case 2: 故意把第 4 列 (12 剪切) 错乘 2 -> 应精准识别 FACTOR_OF_TWO_ERROR 并返回 1
    C_bad = [list(r) for r in C]
    C_bad[3][3] = 2.0 * G
    print('\n--- Self-Test Case 2 (Injected 2x Shear Error on Col 4) ---')
    rc2 = audit_ddsdde({'ntens': 6, 'ndi': 3, 'h': h, 'ddsdde': C_bad, 'stress_base': s0, 'stress_plus': sp, 'stress_minus': sm})
    if rc1 == 0 and rc2 == 1:
        print('\n[SELF-TEST PASS] Both clean tangent and 2x-shear defect classified accurately.')
        return 0
    print('\n[SELF-TEST FAIL]')
    return 1


def main():
    if '--self-test' in sys.argv:
        sys.exit(run_self_test())
    if len(sys.argv) < 2:
        print('Usage: python verify_ddsdde_fd.py <fd_payload.json> [--tol 1e-4] | --self-test')
        sys.exit(2)
    path = sys.argv[1]
    tol = 1e-4
    if '--tol' in sys.argv:
        idx = sys.argv.index('--tol')
        if idx + 1 < len(sys.argv):
            tol = float(sys.argv[idx + 1])
    if not os.path.isfile(path):
        print(f'[ERROR] 找不到文件: {path}')
        sys.exit(2)
    with open(path, 'r', encoding='utf-8') as f:
        data = json.load(f)
    sys.exit(audit_ddsdde(data, tol=tol))


if __name__ == '__main__':
    main()
