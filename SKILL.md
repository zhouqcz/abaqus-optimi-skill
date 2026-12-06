---
name: abaqus-optimi-skill
description: >-
  Abaqus 仿真与用户子程序全面审核及可信度指导库（算前扫雷 + 子程序全栈工程/本构内核审核 + 算后验真）。当用户或 AI 需要全面审核 Abaqus 模型设置、排查隐蔽数值陷阱、判断结果是否可信、审核 VUSDFLD/USDFLD/UMAT/VUMAT 子程序（单/双精度兼容、.inp 接口契约、弹塑性 J2/Hill48/CPA 局部回映、Voigt 与旋转变换闭包、DDSDDE 有限差分专审、事务回滚与 PNEWDT 握手、退化与疲劳循环跳跃陷阱）、核查复材/胶层 Cohesive/质量缩放/接触/Tie/螺栓预紧（静力与显式）/装配间隙与曲面平滑、分析 .inp/.for/.sta/.msg/.dat/.odb 异常或做三套网格 GCI 验收时强制调用。定位为独立完备的计算全面审核与指导层（不替代常规建模路由 abaqus-cae-hub）。English trigger: Abaqus FEA full simulation and UMAT/VUMAT/VUSDFLD credibility audit, return mapping, DDSDDE finite difference, silent numerical traps, .inp/.for/.sta/.msg/.odb verification, composite/cohesive/bolt preload/mass scaling/GCI check.
---

# Abaqus 仿真可信度强制核查库（`abaqus-optimi-skill`）

> **核心定位**：治理与核查层（Governance & Credibility Audit），而非常规建模教程。  
> **使命**：彻底杜绝 **“模型显示 `COMPLETED` 但结果已悄悄失真（Silent Wrong Answers）”** 以及 **“AI 检查模型时想起来啥查啥、参数靠猜、查不全”** 两大通病。

---

## 一、铁律与四态拒放门禁（强制执行）

1. **禁止跳过清单**：进入核查时，必须按本文件第 3 节（算前扫雷）或第 4 节（算后验真）逐项打钩，**严禁只凭感觉挑 2–3 条点评**。
2. **存疑即拒放（四态强制标签）**：每一项核查必须明确标记以下四态之一，严禁使用“基本合理/大致没问题”等模糊措辞：
   - 🔴 **`[BLOCK]`**：已确认存在高危数值病态、参数错配或物理违背，**禁止宣称结果可信**，必须修改或重算；
   - 🟡 **`[WARN]`**：依赖高风险默认项或边界条件敏感（如全局 `ALLSD/ALLIE < 5%` 但未查局部 `VF`），需补充局部核查或灵敏度对照；
   - 🟢 **`[PASS]`**：已对照 `.inp`、日志、ODB 实测值或用户提供的明确参数核实满足定量红线；
   - ⚪ **`[NEED_DATA]`**：缺少一手文件或关键数据（例如仅看单套网格、未输出 `ALLAE`/`VF`、未提供单位制），**强制拒绝放行**，明确写出需补充的具体信息。
3. **科研严谨 + 工程算力务实分层原则（防“一棒子打死”）**：
   - 默认以科研严谨标准扫雷，但必须区分**真硬伤**与**算力制约下的尺度妥协**：
     - **真硬伤（严格 `🔴 [BLOCK]`）**：单位错位、负质量/发散、`double=explicit` 混精、能量明显不守恒、静力预紧忘锁 `FIXED`、材料未设屈服/压溃而实测应力超限数倍、`.inp` 与 `.for` 槽位越界等直接违背物理与接口契约的错误；
     - **算力/尺度妥协（降为 `🟡 [WARN]` + 必给现实折衷方案）**：如全尺寸结构胶层无法全局画到 `0.2 mm`、或采用瞬时退化/局部 `*Tie` 简化，**绝不可只甩理论极限尺寸一票否决**，必须同步给出“理论精细值 vs 高剥离区局部加密（如 `1.0–2.0 mm` 过渡至远场 `8 mm`）/Turon 降额/子模型替代路线 + 论文披露简化边界口径”，只要与试验吻合且边界透明即可认定工程可信。
4. **只读边界、防误判铁律与警示标牌（Placarding）**：
   - 配套体检脚本全程只读，严禁擅自改写用户原始 `.inp`/`.odb`；
   - **防误判铁律**：**脚本未检出异常 ≠ 模型已 PASS；算前 PASS ≠ 算后 PASS；GCI 通过 ≠ 物理模型正确**。凡脚本无法静态覆盖的项（如 `*INCLUDE` 缺失、局部网格尺寸 $l_e$、实际受力模式）必须标 `⚪ [NEED_DATA]`；
   - 只要核查结果中存在任何未闭合的 `🔴 [BLOCK]`、`🟡 [WARN]` 或关键 `⚪ [NEED_DATA]`，汇报顶部**必须加贴显式「可信度警示标牌」**（列出未闭合风险与适用局限）。
5. **子程序审查话术红线（强制执行）**：
   - 审核用户子程序时，**只客观、精准地指出当前实现的问题与数值/物理隐患，不越权对子程序提出具体替代理论方法的直接建议**；
   - 当检出重大结构性或物理缺陷（如瞬时退化引起严重网格依赖、非关联流动照抄 J2 径向回映、Hill48 超出二次屈服表达极限、隐式疲劳 cutback 计数脱钩等）时，**直接明确判定“当前方法/理论存在重大缺陷，应更换方法或理论框架”**。
6. **全面审核定位与边界**：
   - 常规建模/API 脚本生成 → 交 `abaqus-cae-hub`；
   - **Abaqus 仿真全流程全面审核与指导（算前防呆、复材/胶层/螺栓预紧/质量缩放/接触/软化、子程序工程契约与单双精度适配、本构内核回映 J2/Hill48/CPA 与 Voigt 旋转推导、DDSDDE 有限差分专审、事务回滚与 PNEWDT、求解日志/ODB 能量门禁与三套网格 GCI 验真）** → 由本 Skill 独立完整主责。

---

## 二、按需加载的分专题小众核查词典与自动化脚本

切忌凭模糊记忆回答小众参数红线！涉及以下任意专题时，**必须先读取对应的 `references/` 速查文件**，再给出精确判断与设定建议：

| 专题场景（命中任一关键词即加载） | 必读核查词典（位于本 Skill 目录 `references/`） | 配套只读脚本（`scripts/`） |
| :--- | :--- | :--- |
| 单位制衍生量级、装配微间隙/过盈、曲面 `GEOMETRIC CORRECTION`、几何 Defeaturing、`Tie ADJUST` 拉扯畸变、壳法向 `>160°` 反转、离散坐标系 | `references/01_units_geometry_assembly.md` | `scripts/audit_inp.py` |
| 单元选型、`C3D4`/`C3D8` 剪切自锁、`C3D8I`/`ENHANCED` 15° 梯形崩塌、体积自锁棋盘格、`ENHANCED` 塑性弯曲过刚决策树、`C3D10` vs `C3D10M`、`SC8R` 堆栈与积分点 | `references/02_elements_mesh_traps.md` | `scripts/audit_inp.py` |
| 接触主从面/S2S/罚刚度/`SMALL SLIDING`/`UNSYMM`、过约束链、`KINEMATIC` vs `DISTRIBUTING`、螺栓 `*PRE-TENSION SECTION` + `FIXED` 与 `OP=MOD/NEW`、`NLGEOM`/`FOLLOWER`、屈曲与 Riks 缺陷 | `references/03_contact_tie_bolt_bc.md` | `scripts/audit_inp.py` |
| 复材三大场景差异设定（静强度 / 极限 / 疲劳循环跳跃 $\Delta N$）、胶层 Cohesive 五定原则（厚度/Turon刚度/$l_{cz}$ 网格数/Tie/粘性）、Hashin 平面应力盲区、3D `CELENT` 修正 | `references/04_composites_cohesive_fatigue.md` | `scripts/audit_inp.py` |
| 质量缩放设定阶梯与三关验收、显式能量六项红线、`SMOOTH STEP`、`double=both`、隐式 `STABILIZE`/`VF`/`*CONTROLS`、`*DYNAMIC QUASI-STATIC`、软化 `MAX DEGRADATION` 与单元删除内表面接触 | `references/05_solver_mass_scaling_softening.md` | `scripts/audit_inp.py`<br>`scripts/audit_logs.py` |
| 算后验真流水线、支反力平衡与手算量级快检、应力奇异点（Williams/Erdogan/TCD/Hot-Spot）、75% 平均化与塑性外推过冲、全截面点与采样混叠、3 套网格 GCI、Abaqus 隐藏默认开关总表与并行复现 | `references/06_postprocess_gci_defaults.md` | `scripts/audit_odb_credibility.py`<br>`scripts/calc_gci.py` |
| 用户子程序（`VUSDFLD`/`USDFLD`/`UMAT`/`VUMAT`）工程联调扫雷、单/双精度全兼容适配、72 列截断/多线程 `SAVE` 竞态、`*DEPVAR, DELETE` 初值、`.inp`↔`.for` 五对齐与单位量级比对、卸载自愈检测、疲劳循环跳跃 `DTIME` 联动 | `references/07_subroutine_engineering_audit.md` | `scripts/audit_subroutine.py` |
| 本构内核数学深度审计：严格 Voigt↔张量与因子 2/旋转 `ROTSIG` 闭包、J2 径向回映 / Hill48 标定与拓扑边界 / 一般非关联 CPA 与显式子步漂移、`DDSDDE` 一致切线逐列有限差分专审、原子事务回滚与 `PNEWDT` 缩步协议、5 层 V&V 金字塔 | `references/08_umat_vumat_constitutive_audit.md` | `scripts/verify_ddsdde_fd.py`<br>`scripts/audit_subroutine.py` |

### 只读体检脚本调用命令（Python 3.10+ 标准库，零外部依赖）
- **`.inp` 静态深扫（v1.0，支持续行/`*INCLUDE`/逐 Step 状态机）**：`& "python3" "<skill_dir>\scripts\audit_inp.py" "<path_to.inp>"`
- **`.for`/`.f90` 子程序全量审核（v1.0，复用统一 INP 流 + 单/双精度兼容 + `--inp` 跨文件契约/单位/删除初值/自愈/疲劳检测）**：`& "python3" "<skill_dir>\scripts\audit_subroutine.py" "<path_to.for>" --inp "<path_to.inp>"`
- **`UMAT` 一致切线 `DDSDDE` 有限差分专审（v1.0，支持小应变与有限变形 Kirchhoff 测度）**：`& "python3" "<skill_dir>\scripts\verify_ddsdde_fd.py" "<fd_payload.json>"`
- **`.sta/.msg/.dat/.log` 求解日志诊断（支持目录与 Linux 日志）**：`& "python3" "<skill_dir>\scripts\audit_logs.py" "<job_dir_or_sta_path>"`
- **3 套网格鲁棒 GCI 计算（非等比精确二分求根）**：`& "python3" "<skill_dir>\scripts\calc_gci.py" --n 53260 7330 106 --phi -5.381 -5.406 -5.360 --dim 3 --unstructured`
- **ODB 能量/支反力/外推验真（真实冲击加 `--dynamic`）**：`& "abaqus" python "<skill_dir>\scripts\audit_odb_credibility.py" "<path_to.odb>"`

---

## 三、模式一：算前强制扫雷总表（Pre-Submit Audit Checklist）

提交求解前或帮用户审查模型设置时，先运行 `audit_inp.py`（若提供 `.inp`）与 `audit_subroutine.py`（若含 `.for/.f90`），再强制逐项核对以下 **13 道关卡**：

| 关口 | 核查内容 | 高危红灯触发条件（命中即 `🔴 [BLOCK]`） | 细则词典 |
| :---: | :--- | :--- | :--- |
| **Pre-1** | **单位制全量自洽** | `mm-tonne-s` 体系下密度未在 $10^{-10}\text{–}10^{-8}$ 量级，或 `*GRAV` 误填 `9.81`、断裂能 $G_c$ 误填 $\text{J/m}^2$ 原值（错 $10^3$ 倍）、`*SPECIFIC HEAT` 漏乘 $10^6$ | `01` |
| **Pre-2** | **几何、装配微间隙与曲面平滑** | 真实过盈未在独立步释放；圆柱/弧面接触未核查多边形锯齿（`GEOMETRIC CORRECTION`）；薄胶层/薄壳 `*TIE` 盲开 `ADJUST=YES` 拉畸变；极小碎边拖垮显式步长 | `01` |
| **Pre-3** | **壳法向、偏置与材料坐标系** | 复合壳依赖默认方向（遇 $X$ 轴 `0.1°` 突跳）；未查法向防 `>160°` 静默反转；`SC8R` 厚度 `STH` 异常或厚度变化 `>10%`；大偏置 `|OFFSET|>0.5` 未改 MPC | `01` `02` |
| **Pre-4** | **单元选型与反直觉畸变/锁定** | 受弯主体用 `C3D4`/`C3D8`/`CPS4`；`C3D8I` 或 `ENHANCED` 用于梯形畸变 `>10°–15°` 弯曲区；$\nu>0.48$ 未用杂交元；`C3D8R` 受弯厚度 `<4` 层；弯曲塑性盲信 `ENHANCED` | `02` |
| **Pre-5** | **接触主从、离散与滑移** | 细网/软体作主面；`C3D10` 配 N2S 硬接触；大滑移误选 `SMALL SLIDING`；$\mu \ge 0.15$ 大滑移或非关联流动漏开 `UNSYMM=YES`；壳接触双计厚度 | `03` `06` |
| **Pre-6** | **过约束、耦合、螺栓与多步继承** | `*TIE` 从面与 BC/Coupling/Rigid 共节点冲突；柔性面误用 `KINEMATIC` 或柱壳漏 `*TRANSFORM, TYPE=C`；螺栓 `*PRE-TENSION SECTION` 后续步漏 `*BOUNDARY, FIXED` 或被 `OP=NEW` 清空支撑 | `03` |
| **Pre-7** | **几何非线性与屈曲/Riks 设置** | 薄壁/大转动/接触滑移漏 `NLGEOM=YES`；大转动 `*CLOAD` 漏核 `FOLLOWER`；仅用 `*BUCKLE` 当承载上限（高估 10%–41.8%）；热屈曲误用 Riks | `03` |
| **Pre-8** | **复材工况匹配与胶层 CZM 五定** | 静强度误塞软化/阻尼；厚壁/弯角仅用平面应力 Hashin 忽略 $\sigma_{33}/\tau_{13}/\tau_{23}$；CZM `THICKNESS=SPECIFIED` 误填体模量或漏换面密度；$K < 50 E_3/t$ 或内聚区单元数 $N_e < 3$ | `04` |
| **Pre-9** | **弹塑性与软化参数配置** | `*PLASTIC` 首行非 `0.0` 或直接填工程应力-应变；软化单元尺寸超 Bažant 上限 $2G_f E/f_t'^2$；3D 薄层未审 `CELENT` 失真；粘性 `VISCOSITY > 1e-3 T_step`；显式单元删除漏设 `INTERIOR` 内表面接触 | `04` `05` |
| **Pre-10** | **质量缩放与显式精度/加载幅值** | 真实冲击开全局质量缩放；拟静态未用 `BELOW MIN` 或 `DT` 激进；Explicit 步用线性 `RAMP` 替代 `SMOOTH STEP`；预估步数 `> 300,000` 步未配 `double=both` | `05` |
| **Pre-11** | **隐式稳定与容差控制** | 长期留存默认 `STABILIZE` (`2.0E-4`) 且未请求节点粘性力 `VF` 输出；通过 `*CONTROLS, PARAMETERS=FIELD` 放宽 $R_n^\alpha > 0.005$ 或 $C_n^\alpha > 0.01$ | `05` |
| **Pre-12** | **关键输出请求完备性** | **Standard** 复合壳漏开 `*ELEMENT OUTPUT, ALLSECTIONPTS`（Explicit 默认全截面点）；未开 `VARIABLE=PRESELECT` 且漏全套能量历史（`ALLIE/ALLKE/ALLAE/ALLSD/ALLVD/ALLCD/ALLPW/ETOTAL`）；冲击/脆断历史采样过稀漏采峰值 | `06` |
| **Pre-13** | **用户子程序全栈审核（工程 + 本构内核）** | 固定格式超 72 列截断；单/双精度不兼容（漏 `vaba_param.inc`/写死 `REAL*4/8`/用 `DABS/DSQRT`）；多线程 `SAVE/COMMON`；`.inp`↔`.for` 槽位/单位制错配；`*DEPVAR, DELETE` 漏初值 `1.0`；卸载自愈或隐式疲劳漏 `DTIME`；`VUMAT` 分量序/剪切因子 2 错位；本构回映/非光滑 `DDSDDE`/漏 `ROTSIG`/漏 `PNEWDT` 事务回滚 | `07` `08` |

---

## 四、模式二：算后硬核验真流水线（Post-Solve Credibility Gate）

求解完成后，**绝不以 `COMPLETED` 作为可信依据**，必须按序跑完以下 **8 道验真关卡**（优先用 `audit_logs.py`、`audit_odb_credibility.py`、`calc_gci.py` 拿一手实测数）：

| 关口 | 验真项目 | 合格红线与反证标准 | 细则词典 |
| :---: | :--- | :--- | :--- |
| **Post-1** | **日志健康与失稳真伪诊断** | 核查 `.sta/.msg/.dat`：无未解释 `ZERO PIVOT` / 过约束改边界；区分 `SDI`（接触震荡）与平衡迭代失败；负特征根总数仅在**超过 Lagrange 乘子数**时才判为主路径失稳；确认未放宽 `*CONTROLS` | `03` `05` |
| **Post-2** | **全局力平衡与手算量级快检** | 支反力矢量和与外载荷相对误差 **$\|\sum\mathbf{RF}+\sum\mathbf{F}_{\text{ext}}\|/\|\sum\mathbf{F}_{\text{ext}}\| < 10^{-3}$**；关键变形/名义应力/基频与一维梁/板手算量级同阶（无 $10^3$ 级单位乌龙） | `06` |
| **Post-3** | **隐式阻尼与显式能量双门禁** | **隐式**：全局 `ALLSD/ALLIE < 5%` **且** 关键区粘性力 `VF` 远小于当地载荷 + 阻尼下调敏感性复核；<br>**显式**：**拟静态**变形体 `ALLKE/ALLIE < 5%`（高精度 `<1%–2%`，去初瞬去刚体；真实冲击/碰撞不适用）、全局与局部子集 `ALLAE/ALLIE < 5%`、`ALLVD/ALLIE < 5%`、`ETOTAL` 漂移 `<1%`、`ALLPW/ALLCW ≈ 0` | `05` `06` |
| **Post-4** | **质量缩放 / 加载率 / 疲劳步长复核** | 拟静态显式须核查全局 `DMASS` 与局部增重比，并做 `DT` 减半（或加载时间加倍）对照；复材疲劳循环跳跃须做 $\Delta N$ 减半收敛对照 | `04` `05` |
| **Post-5** | **后处理伪影剥离（平均化与过冲）** | 禁止以默认 75% 平均节点值作强度判据，改读 **`INTEGRATION_POINT` / `CENTROID`** 与未平均 Quilt 图；核查弹塑性节点外推无超屈服上限过冲；共享节点相邻单元跳变 `>15%` 提示加密；核对 `PRESS` 无棋盘格 | `02` `06` |
| **Post-6** | **奇异点剥离与坐标系/压陷校准** | 尖角/刚性边界/双材料胶接自由边禁读单点峰值，改用避让距离（$0.5\,t_{\text{ply}}$ / TCD / IIW 热点）或 CZM 能量判据；复材核实 `SORIENT` 与全截面点；夹芯刚度扣除加载点局部压陷 $\delta_{\text{indent}}$ | `04` `06` |
| **Post-7** | **软化与失效客观性复核** | 核查 `ALLCD/ALLIE < 2%–5%` 与缩小 `VISCOSITY` 后峰值稳定；隐式 `MAX DEGRADATION=0.99` 无极限大变形虚假承载回升；显式单元删除后无内部穿透；不同网格宏观载荷-位移与耗散能一致 | `04` `05` |
| **Post-8** | **三套网格鲁棒 GCI 与并行复现** | 至少 3 套网格（$r \ge 1.3$），用 `calc_gci.py` 判别单调/振荡/发散，**单套或两套网格严禁宣称“网格无关”**；高敏感屈曲/软化算例核查 `order_parallel=OFF` / 固定 `domains=N` | `06` |

---

## 五、标准核查输出模板

每次调用本 Skill 完成审计后，统一按以下精炼格式向用户汇报：

```markdown
### 可信度警示标牌（Placard）
- **综合判定**：[可信放行 / 附条件可用（有黄灯） / 拒绝放行（含红灯或关键信息缺失）]
- **未闭合高危项**：列出所有 🔴 [BLOCK] 与关键 ⚪ [NEED_DATA]（无则写“无”）

### 逐项核查表（算前 / 算后）
| 关口 | 检查项 | 状态 | 实测证据 / 发现详情 | 精确修正建议 |
| :--- | :--- | :---: | :--- | :--- |
| ... | ... | 🔴/🟡/🟢/⚪ | ... | ... |
```
