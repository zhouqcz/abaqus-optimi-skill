#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
三套网格鲁棒 GCI（Grid Convergence Index）计算器 v1.0（零第三方依赖）
=====================================================================
理论依据：
  - Celik et al. (2008) ASME JFE 130(7): 078001（非等比三网格表观阶方程）
  - NASA/TM-2008-215537（Rumsey & Thomas）& NIST IR 8298（非渐近区/振荡/发散分段修正）
  - 拒放纪律：1 套网格强制 BLOCK；2 套网格强制 WARN；非等比发散判据严格按
    eps32 / eps21 <= ln(r32) / ln(r21) 拦截，并用无 abs() 单调二分法求精确正根 p。
用法示例（从细到粗顺序传入：1=最细，2=中等，3=最粗）：
    python3 calc_gci.py --n 53260 7330 106 --phi -5.381 -5.406 -5.360 --dim 3 --unstructured
    python3 calc_gci.py --h 0.5 1.0 2.0 --phi 92.68 92.51 91.80 --structured
"""

import argparse
import math
import sys


def solve_apparent_order_monotonic(r21, r32, ratio):
    """
    针对单调收敛（ratio = eps32 / eps21 > ln(r32) / ln(r21)）求解精确正根 p > 0：
        f(p) = (r21^p - 1) * ratio - r21^p * (r32^p - 1) = 0
    等价于求解 R(p) = r21^p * (r32^p - 1) / (r21^p - 1) = ratio。
    由于 r21 > 1, r32 > 1 时 R(p) 在 p > 0 上严格单调递增且 lim_{p->0+} R(p) = ln(r32)/ln(r21)，
    采用二分求根可保证 100% 稳定收敛，彻底杜绝 abs() 撞出伪不动点。
    """
    if abs(r21 - r32) < 1e-12:
        return math.log(ratio) / math.log(r21)

    def R_of(p):
        return (r21 ** p) * (r32 ** p - 1.0) / (r21 ** p - 1.0)

    lo = 1e-6
    hi = 1.0
    # 动态扩展上界（同时避免浮点溢出）
    while hi < 30.0:
        try:
            val = R_of(hi)
        except OverflowError:
            break
        if val >= ratio:
            break
        hi *= 2.0
    else:
        return None

    for _ in range(100):
        mid = 0.5 * (lo + hi)
        try:
            val = R_of(mid)
        except OverflowError:
            hi = mid
            continue
        if abs(val - ratio) < 1e-11 or (hi - lo) < 1e-11:
            return mid
        if val < ratio:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def validate_finite_positive(vals, name):
    for v in vals:
        if not math.isfinite(v) or v <= 0.0:
            sys.stderr.write(f'ERROR: {name} 包含非法值 {v}（必须为有限正数）。\n')
            sys.exit(2)


def main():
    ap = argparse.ArgumentParser(description='三套网格鲁棒 GCI 收敛性验收计算器 v1.0')
    grp = ap.add_mutually_exclusive_group(required=True)
    grp.add_argument('--n', nargs='+', type=float, help='单元总数（从细到粗：N1 N2 [N3]）')
    grp.add_argument('--h', nargs='+', type=float, help='特征网格尺寸（从细到粗：h1 h2 [h3]）')
    ap.add_argument('--phi', nargs='+', type=float, required=True, help='对应目标物理量（从细到粗：phi1 phi2 [phi3]）')
    ap.add_argument('--dim', type=int, default=3, choices=[1, 2, 3], help='空间维度（默认 3D）')
    mgrp = ap.add_mutually_exclusive_group()
    mgrp.add_argument('--structured', action='store_true', help='结构网格（默认，Fs=1.25）')
    mgrp.add_argument('--unstructured', action='store_true', help='非结构网格（Fs=3.0）')
    args = ap.parse_args()

    grids = args.n if args.n is not None else args.h
    phis = args.phi
    if len(grids) != len(phis):
        sys.stderr.write('ERROR: 网格数量参数与 --phi 数量不一致。\n')
        sys.exit(2)

    m = len(phis)
    if m > 3:
        sys.stderr.write(f'ERROR: 当前脚本支持 1–3 套网格（实际传入 {m} 套），请选取最细连续 3 套网格传入，避免静默忽略多余数据。\n')
        sys.exit(2)

    validate_finite_positive(grids, '--n/--h')
    for v in phis:
        if not math.isfinite(v):
            sys.stderr.write(f'ERROR: --phi 包含非有限值 {v}。\n')
            sys.exit(2)

    if m < 2:
        print('### 判定：🔴 [BLOCK] 仅提供单套网格，严禁宣称“网格无关”！')
        print('- 依据：NIST IR 8298 / NASA TM-2008-215537 至少需要 3 套系统加密网格（推荐 r >= 1.3）。')
        sys.exit(1)

    if args.n is not None:
        if any(grids[i] <= grids[i + 1] for i in range(m - 1)):
            sys.stderr.write('ERROR: --n 必须严格按从细到粗（N1 > N2 [> N3]）排列且不得重复。\n')
            sys.exit(2)
        r21 = (grids[0] / grids[1]) ** (1.0 / args.dim)
        r32 = (grids[1] / grids[2]) ** (1.0 / args.dim) if m == 3 else None
    else:
        if any(grids[i] >= grids[i + 1] for i in range(m - 1)):
            sys.stderr.write('ERROR: --h 必须严格按从细到粗（h1 < h2 [< h3]）排列且不得重复。\n')
            sys.exit(2)
        r21 = grids[1] / grids[0]
        r32 = grids[2] / grids[1] if m == 3 else None

    phi1, phi2 = phis[0], phis[1]
    eps21 = phi2 - phi1
    zero_ref = abs(phi1) <= 1e-15

    if m == 2:
        fs = 3.0
        p_assumed = 2.0
        u_abs = fs * abs(eps21) / (r21 ** p_assumed - 1.0)
        print('### 判定：🟡 [WARN] 仅提供 2 套网格，无法排除振荡或非渐近区“假收敛”')
        if zero_ref:
            print(f'- 加密比 `r21 = {r21:.3f}`（推荐 >= 1.3）｜ 基准值 `phi1 ≈ 0`，按绝对差 `|eps21| = {abs(eps21):.5g}` 评估')
            print(f'- 保守两网格估算（假设 p=2, Fs=3.0）：绝对不确定度 **`U = ±{u_abs:.5g}`**')
        else:
            ea21 = abs(eps21) / abs(phi1)
            rel_u = u_abs / abs(phi1) * 100.0
            print(f'- 加密比 `r21 = {r21:.3f}`（推荐 >= 1.3）｜ 相对差值 `ea21 = {ea21*100:.3f}%`')
            print(f'- 保守两网格估算（假设 p=2, Fs=3.0）：**`GCI_21 = {rel_u:.3f}%`**（绝对不确定度 `±{u_abs:.5g}`）')
        print('- 建议：补充第 3 套网格后再做正式网格无关性定论（注：GCI 仅度量离散误差，不能替代物理建模核查）。')
        sys.exit(0)

    # 3 套网格完整 NASA / NIST 鲁棒判定
    phi3 = phis[2]
    eps32 = phi3 - phi2
    delta_m = max(abs(phi1 - phi2), abs(phi2 - phi3), abs(phi1 - phi3))
    r_warn = (r21 < 1.3 or r32 < 1.3)
    fs_base = 3.0 if args.unstructured else 1.25

    print('# 三套网格鲁棒 GCI 收敛性验收报告')
    print(f'- **输入（细→中→粗）**：`phi = [{phi1:g}, {phi2:g}, {phi3:g}]` ｜ 等价加密比 `r21 = {r21:.3f}`, `r32 = {r32:.3f}`')
    if r_warn:
        print('- 🟡 **加密比提示**：存在 `r < 1.3`，外推阶数对数值噪声敏感，建议增大加密跨度。')

    # 特殊退化情况：两细网格无变化
    if abs(eps21) <= 1e-15:
        if abs(eps32) <= 1e-15:
            print('- **收敛形态**：三套网格结果完全一致（`eps21 = eps32 = 0`）。')
            print('### 判定：🟡 [WARN] 三套网格零变化，请核查是否读取了常量/边界约束值或迭代未真正更新；若确为解析精确解再放行。')
        else:
            print(f'- **收敛形态**：两细网格相同（`eps21 = 0`）但粗网格偏差显著（`|eps32| = {abs(eps32):.5g}`），无法计算表观阶 `p`。')
            print(f'- **保守不确定度**：`U = 1.25 * Delta_M = ±{1.25*delta_m:.5g}`')
            print('### 判定：🟡 [WARN] 禁止直接 PASS！请检查中/细两套网格是否实际未加密、输出有效数字被截断或模型设置不一致。')
        sys.exit(0)

    ratio_signed = eps32 / eps21

    # 情况 1：振荡收敛（eps32 与 eps21 异号）
    if ratio_signed < 0.0:
        p_eff = 2.0
        fs_osc = 3.0 if args.unstructured else 2.5
        u_gci_osc = fs_osc * abs(eps21) / (r21 ** p_eff - 1.0)
        u_abs = max(u_gci_osc, 1.25 * delta_m)
        print(f'- **收敛形态**：🟡 **振荡收敛（Oscillatory）**（`eps32/eps21 = {ratio_signed:.3f} < 0`）')
        print(f'- **说明**：标准表观阶公式失效，按 NASA TM-2008-215537 切至保守估算（`p=2, Fs={fs_osc}`）。')
        if zero_ref:
            print(f'- **保守绝对不确定度**：`U = ±{u_abs:.5g}`（基准值 `phi1 ≈ 0`）')
        else:
            print(f'- **保守不确定度**：`U = ±{u_abs:.5g}`（相对 `phi1` 为 **`{u_abs/abs(phi1)*100:.3f}%`**）')
        print('### 判定：🟡 [WARN] 存在振荡（警惕非单调假收敛），建议继续加密确认进入单调渐近区')
        sys.exit(0)

    # 情况 2：通用非等比单调发散判据：不存在正收敛阶 p > 0 的充要条件是 ratio <= ln(r32)/ln(r21)
    min_monotonic_ratio = math.log(r32) / math.log(r21)
    if ratio_signed <= min_monotonic_ratio + 1e-12:
        u_abs = 3.0 * delta_m
        print(f'- **收敛形态**：🔴 **发散或无正收敛阶（Divergent / Non-convergent）**'
              f'（`eps32/eps21 = {ratio_signed:.4f} <= ln(r32)/ln(r21) = {min_monotonic_ratio:.4f}`）')
        print(f'- **发散不确定度**：`U = 3 * Delta_M = ±{u_abs:.5g}`')
        print('### 判定：🔴 [BLOCK] 网格加密未呈收敛趋势！立即排查是否取在应力奇异点（尖角/胶接自由边）或存在设置错误')
        sys.exit(1)

    # 情况 3：单调收敛，精确二分求解正根 p > 0
    p = solve_apparent_order_monotonic(r21, r32, ratio_signed)
    if p is None or p <= 1e-6:
        u_abs = 3.0 * delta_m
        print('- **收敛形态**：🟡 表观收敛阶异常或超出可解范围，切换保守估计。')
        print(f'- **保守不确定度**：`U = ±{u_abs:.5g}`')
        print('### 判定：🟡 [WARN] 请核查网格加密一致性与迭代残差精度')
        sys.exit(0)

    denom = r21 ** p - 1.0
    u_raw = fs_base * abs(eps21) / denom
    phi_ext = (r21 ** p * phi1 - phi2) / denom

    if 0.95 <= p < 3.05:
        u_abs = u_raw
        regime = f'单调渐近区（`0.95 <= p={p:.3f} < 3.05`，采用 `Fs={fs_base}`）'
        is_asymptotic = True
    elif p < 0.95:
        u_abs = min(u_raw, 1.25 * delta_m)
        regime = f'过缓收敛区（`p={p:.3f} < 0.95`，按 NASA 规则截断为 `min(U_GCI, 1.25*Delta_M)`）'
        is_asymptotic = False
    else:
        u_cap = fs_base * abs(eps21) / (r21 ** 3.0 - 1.0)
        u_abs = max(u_cap, 1.25 * delta_m)
        regime = f'超阶假收敛区（`p={p:.3f} >= 3.05`，按 NASA 规则截断 `p=3` 取保守上界）'
        is_asymptotic = False

    print(f'- **收敛形态**：单调收敛 ｜ {regime}')
    print(f'- **Richardson 外推真值 `phi_ext`**：`{phi_ext:.6g}`')
    if zero_ref:
        print(f'- **绝对离散不确定度**：`U = ±{u_abs:.5g}`（基准值 `phi1 ≈ 0`，按绝对量纲评估）')
        status = '🟡 [WARN]（基准值为零，请结合物理容许绝对误差人工判读）'
    else:
        ea21 = abs(eps21) / abs(phi1)
        rel_u = u_abs / abs(phi1) * 100.0
        print(f'- **相对差值 `ea21`**：`{ea21*100:.3f}%` ｜ **最终离散不确定度**：`U = ±{u_abs:.5g}`（**`{rel_u:.3f}%`**，工程常规验收建议 `<= 5%`）')
        status = '🟢 [PASS]（注：GCI 仅证实离散收敛，仍须配合边界/能量/平衡验真）' if (is_asymptotic and rel_u <= 5.0 and not r_warn) else '🟡 [WARN]'

    print(f'### 判定：{status}')
    sys.exit(0)


if __name__ == '__main__':
    main()
