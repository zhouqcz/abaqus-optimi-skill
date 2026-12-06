# `abaqus-optimi-skill`

<p align="center">
  <strong>Abaqus 有限元仿真与用户子程序全面可信度审核及隐蔽陷阱核查库（AI Agent Skill + 零依赖只读审计工具集）</strong>
</p>

<p align="center">
  <a href="README.md"><strong>English</strong></a> | <a href="README.zh-CN.md"><strong>简体中文</strong></a>
</p>

<p align="center">
  <a href="CHANGELOG.md"><img src="https://img.shields.io/badge/版本-v1.0.0%20(2026--12--06)-blue.svg" alt="Release"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/开源协议-MIT-green.svg" alt="MIT License"></a>
  <img src="https://img.shields.io/badge/Python-3.10%2B%20纯标准库-brightgreen.svg" alt="Python">
  <img src="https://img.shields.io/badge/Abaqus-Standard%20%26%20Explicit-orange.svg" alt="Abaqus">
</p>

> **核心定位**：专治 **“Abaqus 显示 `COMPLETED`、云图也好看，但结果早已静默失真”** 与 **“AI 审查模型凭记忆漏查、参数瞎猜”** 两大痛点。  
> 面向有限元工程师与 AI 智能体的**独立全栈仿真治理与可信度审核层**（涵盖算前扫雷、子程序全栈审核、切线有限差分、日志诊断、ODB 能量门禁与三套网格 GCI）。

---

## 功能目录（快速导航）

1. **[算前 `.inp` 静态扫雷（13 道关口）](#1-算前-inp-静态扫雷)** —— 单位制衍生量级、装配微间隙与曲面平滑、`*TIE` 畸变、单元自锁与 15° 畸变、接触（主从/S2S/小滑移/`UNSYMM`）、静力与显式螺栓预紧、复合材料与胶层 Cohesive（CZM）、质量缩放、`*CONTROLS` 伪收敛拦截。
2. **[用户子程序全栈审核（`UMAT` / `VUMAT` / `USDFLD` / `VUSDFLD`）](#2-用户子程序全栈审核)** —— 单/双精度全兼容适配、72 列静默截断、`SAVE`/`DATA`/`COMMON` 并发竞态、`.inp`↔`.for` 按材料契约与单位制比对、`*DEPVAR, DELETE` 初值 `1.0`、卸载自愈检测、疲劳循环跳跃步长一致性、Voigt/张量与 `ROTSIG`、J2/Hill48/CPA 回映、`KINC=0`/`EFFMOD`/`PNEWDT`。
3. **[`UMAT` 一致切线 `DDSDDE` 有限差分专审](#3-ddsdde-一致切线有限差分专审)** —— 逐列中心差分与左/右单边差分审计，自动识别非光滑活跃集拐点与剪切因子 2 错位，同时支持小应变 Cauchy 与有限变形 Kirchhoff 应力测度。
4. **[算后日志诊断、ODB 能量门禁与三套网格 GCI](#4-算后日志诊断odb-能量门禁与三套网格-gci)** —— `.sta`/`.msg`/`.dat`/`.log` 诊断（`double=both` 完整精度链与混精拦截、SDI vs 平衡迭代区分）、ODB 能量比门禁、奇异点剥离与非等比三套网格鲁棒 GCI。
5. **[核心设计理念](#核心设计理念)** —— 四态拒放标牌、科研严谨 + 工程算力务实分层、子程序审查只揭隐患不越权改理论。
6. **[仓库文件清单与快速上手](#仓库文件清单)** —— 全量文件用途表、命令行一键用法与 AI Agent 接入指南。

---

## 核心功能详解

### 1. 算前 `.inp` 静态扫雷
- **流式只读解析器（`scripts/audit_inp.py`）**：原生递归展开 `*INCLUDE`（区分循环引用与合法重复引用，并继承 `*ELEMENT` 后纯数据文件块状态）、精准拼接关键字续行、追踪 `NLGEOM=YES` 单向不可逆继承、执行螺栓预紧 `*PRE-TENSION SECTION` 逐节点逐 Step 的 `FIXED` 状态机核查（识别 `OP=NEW` 清空）。
- **五大算前小众雷区词典（`references/01`–`05`）**：
  - 单位制衍生量级（`mm-N-MPa-tonne-s` 断裂能/重力/比热）、初始过盈与曲面 `GEOMETRIC CORRECTION`、壳法向与离散坐标系；
  - 单元自锁、`C3D8I`/`ENHANCED` 15° 畸变崩塌、`C3D10M` 与 `SC8R`/`S4R`/`CPS4R` 精确区分；
  - 接触主从/S2S/罚刚度/`SMALL SLIDING`/`UNSYMM`、过约束链、静力 `*PRE-TENSION` 与显式「正交单轴降温法」（含串联刚度反标与常见民间土法局限）、屈曲/Riks 与周期性边界（PBC）；
  - 复材静强度/极限/疲劳三场景差异、胶层 Cohesive 五定原则与全尺寸算力折衷（独立 0 厚度 Part + 高剥离区 `1–2 mm` 局部加密）、3D `CELENT`/`VUCHARLENGTH` 与 `COMPOSITE, SYMMETRIC` 奇数层翻倍坑；
  - 质量缩放阶梯、显式能量六红线、`*STATIC, STABILIZE`/`VF` 局部冻死陷阱与单元删除 `INTERIOR` 内部面。

### 2. 用户子程序全栈审核
- **跨文件只读审计脚本（`scripts/audit_subroutine.py`）**：直接复用 `audit_inp.py` 的流式核心，支持 `*INCLUDE` 并按材料隔离核查 `.for`/`.f`/`.f90` 与 `.inp` 契约：
  - 固定格式 72 列代码截断与 73–80 列传统序号区分、Tab 制表符、代码区非 ASCII 字符；
  - 单精度与双精度全兼容审计（`vaba_param.inc`/`aba_param.inc`、禁硬编码 `REAL*4/8`、禁非泛型 `DABS`/`DSQRT`、区分单精度有效分辨率 `1.19e-7` 与浮点下溢）；
  - 多核并发安全（区分只读/可写 `SAVE`、隐式静态 `DATA`、`COMMON`、`MODULE` 与循环内 I/O）；
  - 跨文件契约核对（`*DEPVAR`、`*USER MATERIAL, CONSTANTS`、`*USER DEFINED FIELD` 与任意材料卡片的 `DEPENDENCIES`、`*DEPVAR, DELETE=k` 存活初值 `1.0`、硬编码强度/模量与 `.inp` 单位制量级比对）；
  - 损伤卸载自愈检测、瞬时退化网格敏感性、隐式疲劳 `DTIME`/`TIME` 步长一致性、`UMAT` `PNEWDT`/`ROTSIG` 扫描。
- **工程与本构内核数学词典（`references/07`–`08`）**：涵盖 Standard vs Explicit 8 大接口核弹差异（`VUMAT` `(12, 23, 31)` 剪切反序与张量剪应变）、Voigt/张量与 `ROTSIG` 旋转闭包、J2 径向回映、Hill48 完整凸性主子式与 $R_{ij}$ / Lankford $r$-值转换、非关联 CPA 与显式子步漂移、`UMAT` `KINC=0` 与零应变调用、`VUMAT` `EFFMOD`/已删点跳过/`strainInc(*,3)`/`enerInternNew`、原子事务回滚及 5 层 V&V 金字塔。

### 3. `DDSDDE` 一致切线有限差分专审
- **`scripts/verify_ddsdde_fd.py`**：对完整离散本构映射逐列执行中心差分与左/右单边差分，自动归类 `CENTER_MATCH`（精确吻合）、`NON_SMOOTH_SWITCH`（硬化表/活跃集拐点）、`FACTOR_OF_TWO_ERROR`（工程/张量剪切 2 倍错位）与 `TANGENT_MISMATCH`。支持小应变 Cauchy 与有限变形 Kirchhoff（$\frac{1}{J}\frac{\partial\Delta(J\boldsymbol{\sigma})}{\partial\Delta\boldsymbol{\varepsilon}}$）测度，并清晰区分材料级 `*USER MATERIAL, UNSYMM` 与分析步级 `*STEP, UNSYMM=YES`。

### 4. 算后日志诊断、ODB 能量门禁与三套网格 GCI
- **求解日志诊断（`scripts/audit_logs.py`）**：解析 `.sta`/`.msg`/`.dat`/`.log`（兼容 Windows 与 Linux），校验 `package_dp + explicit_dp` 完整双精度链路（无 `.sta` 亦可拦截混精）、区分接触 SDI 震荡与平衡迭代失败、检出 `WarnElemGContThickReduce` 壳厚削减。
- **ODB 可信度验真（`scripts/audit_odb_credibility.py`）**：在 Abaqus Python 下只读核查拟静态/真实动力学能量比（`ALLKE`、`ALLAE`、`ALLSD`、`ALLVD`、`ALLCD`、`ALLPW`、`ALLCW`、`ETOTAL` 漂移，采用时间尺度自适应容差防极短步误匹配）、支反力与胶层损伤。
- **三套网格鲁棒 GCI 计算器（`scripts/calc_gci.py`）**：支持等比与非等比网格（$r_{21} \neq r_{32}$）的单调二分精确求根，内置 NASA/NIST 振荡与通用非等比发散判据。

---

## 核心设计理念

- **四态拒放标牌**：每项核查强制输出 `🔴 BLOCK` / `🟡 WARN` / `🟢 PASS` / `⚪ NEED_DATA`，杜绝模糊放行。
- **科研严谨 + 工程算力务实分层**：区分真物理/接口硬伤（`BLOCK`）与算力制约下的尺度妥协（`WARN` + 现实折衷方案），不把工程简化一棒子打死。
- **子程序审查克制红线**：审核子程序时只客观揭示当前实现的问题与数值/物理隐患，不越权替用户指定具体替代理论；存在重大缺陷时直接明确说明应更换方法或理论框架。
- **纯只读与零外部依赖**：全部静态脚本仅依赖 Python 3.10+ 标准库，绝不改写用户原始模型文件。

---

## 仓库文件清单

| 路径 | 用途说明 | 使用入口 |
| :--- | :--- | :--- |
| `SKILL.md` | AI Agent 总控路由、四态门禁与算前 13 关 / 算后 8 关核查表 | AI 智能体自动加载 |
| `references/01_units_geometry_assembly.md` | 单位制衍生量级、装配微间隙、曲面平滑、Tie 畸变与壳法向 | 专题核查词典 |
| `references/02_elements_mesh_traps.md` | 单元选型、自锁、`C3D8I`/`ENHANCED` 15° 畸变、`C3D10M` 与 `SC8R` | 专题核查词典 |
| `references/03_contact_tie_bolt_bc.md` | 接触、过约束、静力与显式螺栓预紧、屈曲/Riks、周期性边界 PBC | 专题核查词典 |
| `references/04_composites_cohesive_fatigue.md` | 复材三场景差异、Cohesive 五定原则与局部加密、3D `CELENT`、对称铺层坑 | 专题核查词典 |
| `references/05_solver_mass_scaling_softening.md` | 质量缩放、显式能量门禁、`double=both`、`STABILIZE`/`VF`、单元删除 | 专题核查词典 |
| `references/06_postprocess_gci_defaults.md` | 力平衡、奇异点、75% 平均化过冲、三套网格 GCI、Abaqus 隐藏默认表 | 专题核查词典 |
| `references/07_subroutine_engineering_audit.md` | Standard vs Explicit 子程序差异、`.inp`↔`.for` 契约、单双精度、疲劳跳跃 | 专题核查词典 |
| `references/08_umat_vumat_constitutive_audit.md` | Voigt/张量、J2/Hill48/CPA 回映、Kirchhoff 切线 FD、`PNEWDT`、`EFFMOD` | 专题核查词典 |
| `scripts/audit_inp.py` | `.inp` 流式静态只读扫雷脚本 | `python3 scripts/audit_inp.py <model.inp>` |
| `scripts/audit_subroutine.py` | Fortran 用户子程序与 `.inp` 跨文件联审脚本 | `python3 scripts/audit_subroutine.py <sub.for> --inp <model.inp>` |
| `scripts/verify_ddsdde_fd.py` | `UMAT` 一致切线 `DDSDDE` 有限差分专审脚本 | `python3 scripts/verify_ddsdde_fd.py <payload.json>` |
| `scripts/audit_logs.py` | `.sta`/`.msg`/`.dat`/`.log` 求解日志诊断脚本 | `python3 scripts/audit_logs.py <job_dir_or_sta>` |
| `scripts/audit_odb_credibility.py` | Abaqus Python 只读 ODB 能量与损伤验真脚本 | `abaqus python scripts/audit_odb_credibility.py <job.odb>` |
| `scripts/calc_gci.py` | 非等比三套网格鲁棒 GCI 计算器 | `python3 scripts/calc_gci.py --n N1 N2 N3 --phi P1 P2 P3 --dim 3` |
| `tests/run_all_tests.py` | 覆盖全部 6 脚本的 28 项自动化回归测试套件 | `python3 tests/run_all_tests.py` |
| `BIBLIOGRAPHY.md` | 官方手册、ASME/NASA/NIST 标准与权威 SCI 文献 DOI 索引 | 参考文献目录 |

---

## 快速上手

```bash
# 1. 运行全量 28 项自动化回归测试（仅需 Python 3.10+ 标准库）
python3 tests/run_all_tests.py

# 2. 算前 .inp 静态扫雷（严格只读）
python3 scripts/audit_inp.py path/to/model.inp

# 3. 用户子程序 (.for / .f90) + .inp 跨文件契约联审
python3 scripts/audit_subroutine.py path/to/subroutine.for --inp path/to/model.inp

# 4. UMAT 一致切线 DDSDDE 有限差分专审（支持内置自检或自定义 JSON）
python3 scripts/verify_ddsdde_fd.py --self-test
python3 scripts/verify_ddsdde_fd.py path/to/fd_payload.json --tol 1e-4

# 5. 求解日志 (.sta / .msg / .dat / .log) 一键诊断
python3 scripts/audit_logs.py path/to/job_directory_or_sta

# 6. 三套网格鲁棒 GCI 收敛验收
python3 scripts/calc_gci.py --n 53260 7330 106 --phi -5.381 -5.406 -5.360 --dim 3 --unstructured

# 7. 算后 ODB 能量平衡与损伤验真（需通过 Abaqus Python 运行）
abaqus python scripts/audit_odb_credibility.py path/to/job.odb
abaqus python scripts/audit_odb_credibility.py path/to/job.odb --dynamic
```

### 作为 AI Agent Skill 接入
将本仓库放入您 Agent 的 `skills/abaqus-optimi-skill/` 目录即可自动生效。当审核 Abaqus 建模参数、排查求解报错、审查 `UMAT`/`VUMAT`/`VUSDFLD` 子程序或核验 ODB 可信度时，Agent 将按 `SKILL.md` 自动触发对应专题词典与只读审计脚本。

---

**检索关键词**：Abaqus 仿真审核、Abaqus 可信度核查、有限元验证与确认（V&V）、UMAT、VUMAT、USDFLD、VUSDFLD、DDSDDE 有限差分、复合材料渐进损伤、内聚力单元（Cohesive / CZM）、螺栓预紧力、显式质量缩放、网格无关性 GCI、AI Agent Skill。

## 开源协议

本项目基于 [MIT License](LICENSE) 开源发布。
