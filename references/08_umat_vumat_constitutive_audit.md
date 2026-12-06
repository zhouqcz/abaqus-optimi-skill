# 专题 08：UMAT / VUMAT 本构内核数学审计（Voigt 表示、回映算法、一致切线 FD 与事务回滚）

> 本专题将 `abaqus-optimi-skill` 扩展为**全栈 Abaqus 仿真与用户子程序审核体系**，覆盖从张量表示闭包、弹塑性回映推导（J2 / Hill48 / 一般 CPA 与显式子步）、一致切线矩阵 `DDSDDE` 有限差分专审，到事务性原子更新、`PNEWDT` Cutback 握手协议与单/双精度全兼容规范。
>
> **【子程序审查话术红线】**：审核已有子程序时，**只客观、精准揭示当前实现的问题与数值/物理隐患，不越权替用户指定具体替代理论或重写本构方案**；当检出重大结构性缺陷时，**直接明确判定“当前方法/理论存在重大缺陷，应更换方法或理论框架”**。

---

## 一、严格 Voigt ↔ 张量表示、剪切因子 2 与旋转变换闭包

### 1. 分量顺序与剪应变口径硬契约（最易静默翻车）
- **Abaqus/Standard (`UMAT`)**：
  - 3D 6 分量顺序：`[11, 22, 33, 12, 13, 23]`（`NDI = 3, NSHR = 3, NTENS = 6`）；
  - 平面应力（`S4R`/`SC8R`/`CPS4R`）：`NDI = 2, NSHR = 1, NTENS = 3`（或部分壳单元 `NDI = 3, NSHR = 1` 且 `S33 = 0`）；
  - **应变分量**：剪切槽位传入**工程剪应变** $\gamma_{ij} = 2\varepsilon_{ij}$；切线矩阵 $\mathbf{C} = \partial\boldsymbol{\sigma}/\partial\boldsymbol{\varepsilon}_{\text{eng}}$ 对应工程剪应变。
- **Abaqus/Explicit (`VUMAT`)**：
  - 3D 6 分量顺序：**`[11, 22, 33, 12, 23, 31]`**（注意第 5、6 位与 `UMAT` 反序！）；
  - **应变分量**：`strainInc` 剪切槽位传入**张量剪应变增量** $\Delta\varepsilon_{ij} = \frac{1}{2}\Delta\gamma_{ij}$！
- **Voigt ↔ 张量映射与因子 2 闭环校验**：
  - 应力二阶内积：$\boldsymbol{\sigma}:\boldsymbol{\sigma} = \sigma_{11}^2+\sigma_{22}^2+\sigma_{33}^2 + 2(\sigma_{12}^2+\sigma_{13}^2+\sigma_{23}^2)$；
  - 偏应力 $J_2$ 与 Mises 等效应力：
    $$J_2 = \frac{1}{2}\mathbf{s}:\mathbf{s} = \frac{1}{2}\left(s_{11}^2+s_{22}^2+s_{33}^2\right) + \sigma_{12}^2+\sigma_{13}^2+\sigma_{23}^2, \qquad q = \sqrt{3 J_2}$$
  - 应变张量范数与塑性应变等效增量（工程剪切 $\gamma_{ij}^p$ 下必须除以 2！）：
    $$\mathrm{d}\bar{\varepsilon}^p = \sqrt{\frac{2}{3}\mathrm{d}\boldsymbol{\varepsilon}^p : \mathrm{d}\boldsymbol{\varepsilon}^p} = \sqrt{\frac{2}{3}\left[(\mathrm{d}\varepsilon_{11}^p)^2+(\mathrm{d}\varepsilon_{22}^p)^2+(\mathrm{d}\varepsilon_{33}^p)^2 + \frac{1}{2}\left((\mathrm{d}\gamma_{12}^p)^2+(\mathrm{d}\gamma_{13}^p)^2+(\mathrm{d}\gamma_{23}^p)^2\right)\right]}$$
  - **隐患识别**：凡在 `UMAT` 中把工程剪切直接平方乘 $2$（漏除 $2$）、或在 `VUMAT` 中把张量剪切按工程剪切再乘 $0.5$，均导致纯剪切屈服应力与硬化斜率静默失真 $\sqrt{2}$ 至 $2$ 倍。

### 2. 材料轴（`*ORIENTATION`）与大变形客观率旋转（`DROT` / `ROTSIG`）
- **材料主轴变换**：存在铺层角 $\theta$ 或各向异性材料（Hill48 / 正交复材 / Tsai-Wu）时，应力与工程应变转轴矩阵 $\mathbf{T}_\sigma \neq \mathbf{T}_\varepsilon$（二者互为转置逆关系 $\mathbf{T}_\varepsilon^{-1} = \mathbf{T}_\sigma^T$），刚度阵变换须满足 $\mathbf{C}_{\text{glob}} = \mathbf{T}_\sigma^{-1}\mathbf{C}_{\text{mat}}\mathbf{T}_\varepsilon = \mathbf{T}_\varepsilon^T \mathbf{C}_{\text{mat}} \mathbf{T}_\varepsilon$。
- **大变形历史张量同步旋转（`NLGEOM=YES`）**：
  - `UMAT` 进入时，Abaqus 仅自动把 `STRESS` 按增量旋转矩阵 `DROT`（Jaumann 率）旋转至当前构型，**不会自动旋转用户存于 `STATEV` 中的任何二阶张量**（如背应力 $\boldsymbol{\alpha}$、塑性应变张量 $\boldsymbol{\varepsilon}^p$、损伤张量 $\mathbf{D}$）！
  - **重大隐患**：若 `STATEV` 存有张量历史但在 `NLGEOM=YES` 下未调用 `CALL ROTSIG(STATEV(k), DROT, ..., NDI, NSHR)` 同步旋转，大转动下随动硬化或各向异性损伤主轴将发生非物理偏转，属于**严重物理缺陷**。
  - `VUMAT` 在共旋坐标系（Green-Naghdi 率）下执行，应力与应变增量均已处于共旋系。

---

## 二、弹塑性局部回映算法数学推导与适用边界审计

### 1. 3D 小应变关联 J2 / von Mises 径向回映（Radial Return）
- **适用前提**：严格仅适用于**3D 小应变、各向同性弹性、关联流动（$F \equiv G$）、标量各向同性硬化**。
- **标准离散回映方程**：
  1. 弹性试探：$\boldsymbol{\sigma}^{\text{tr}} = \boldsymbol{\sigma}_n + \mathbf{C}^e : \Delta\boldsymbol{\varepsilon}$，分解静水压 $p^{\text{tr}} = \frac{1}{3}\operatorname{tr}(\boldsymbol{\sigma}^{\text{tr}})$ 与偏应力 $\mathbf{s}^{\text{tr}} = \boldsymbol{\sigma}^{\text{tr}} - p^{\text{tr}}\mathbf{I}$，$q^{\text{tr}} = \sqrt{\frac{3}{2}\mathbf{s}^{\text{tr}}:\mathbf{s}^{\text{tr}}}$；
  2. 带符号试探屈服函数：$f^{\text{tr}} = q^{\text{tr}} - \sigma_y(\bar{\varepsilon}_p^n)$。若 $f^{\text{tr}} \le 0$，直接弹性提交；
  3. 塑性标量残差方程（寻找 $\Delta\gamma > 0$）：
     $$g(\Delta\gamma) = q^{\text{tr}} - 3G\Delta\gamma - \sigma_y(\bar{\varepsilon}_p^n + \Delta\gamma) = 0$$
     局部 Newton 迭代更新：$\Delta\gamma^{(k+1)} = \Delta\gamma^{(k)} + \frac{g(\Delta\gamma^{(k)})}{3G + H(\bar{\varepsilon}_p^n + \Delta\gamma^{(k)})}$，其中 $H = \mathrm{d}\sigma_y / \mathrm{d}\bar{\varepsilon}_p$；
  4. 应力更新与**精确算法一致切线（Consistent Tangent）**：
     $$\mathbf{n} = \frac{\mathbf{s}^{\text{tr}}}{\|\mathbf{s}^{\text{tr}}\|}, \qquad \boldsymbol{\sigma}_{n+1} = p^{\text{tr}}\mathbf{I} + \left(1 - \frac{3G\Delta\gamma}{q^{\text{tr}}}\right)\mathbf{s}^{\text{tr}}$$
     $$\mathbb{C}^{\text{alg}} = K\,\mathbf{I}\otimes\mathbf{I} + 2G\left(1 - \frac{3G\Delta\gamma}{q^{\text{tr}}}\right)\mathbb{I}_{\text{dev}} + 2G\left(\frac{3G\Delta\gamma}{q^{\text{tr}}} - \frac{3G}{3G+H}\right)\mathbf{n}\otimes\mathbf{n}$$
- **高频实现隐患**：
  - 塑性加载后仍返回弹性矩阵 $\mathbf{C}^e$（破坏二次收敛）；
  - 漏做 $q^{\text{tr}} \approx 0$ 分母除零保护；
  - 硬化表插值在超表尾段外推斜率突变或未按 $\bar{\varepsilon}_p$ 升序排列。

### 2. Hill48 各向异性屈服标定与拓扑适用性审计
- **Hill48 二次屈服函数**（材料主轴系下）：
  $$\bar{\sigma}_{\text{Hill}} = \sqrt{F(\sigma_{22}-\sigma_{33})^2 + G(\sigma_{33}-\sigma_{11})^2 + H(\sigma_{11}-\sigma_{22})^2 + 2L\sigma_{23}^2 + 2M\sigma_{31}^2 + 2N\sigma_{12}^2}$$
- **参数转换闭包（严格区分屈服应力比 $R_{ij}$ 与 Lankford $r$-值）**：
  - **Abaqus `*POTENTIAL` 直接输入的是各向异性屈服应力比 $R_{ij}$**（$R_{11}, R_{22}, R_{33}, R_{12}, R_{13}, R_{23}$），**不是直接输入 Lankford 塑性应变比 $r_0, r_{45}, r_{90}$**！由 $R_{ij}$ 到 $F, G, H, L, M, N$ 的精确映射为：
    $$F = \frac{1}{2}\left(\frac{1}{R_{22}^2}+\frac{1}{R_{33}^2}-\frac{1}{R_{11}^2}\right),\; G = \frac{1}{2}\left(\frac{1}{R_{33}^2}+\frac{1}{R_{11}^2}-\frac{1}{R_{22}^2}\right),\; H = \frac{1}{2}\left(\frac{1}{R_{11}^2}+\frac{1}{R_{22}^2}-\frac{1}{R_{33}^2}\right)$$
    $$L = \frac{3}{2 R_{23}^2},\quad M = \frac{3}{2 R_{13}^2},\quad N = \frac{3}{2 R_{12}^2}$$
  - 若仅有板材单轴拉伸实测 Lankford 比 $r_0, r_{45}, r_{90}$，须先由关联流动换算（如令 $R_{11}=1$，则 $H = r_0/(1+r_0)$、$G = 1/(1+r_0)$、$F = r_0/(r_{90}(1+r_0))$、$N = (r_0+r_{90})(1+2r_{45})/(2 r_{90}(1+r_0))$），再反推 $R_{22}, R_{33}, R_{12}$；
  - **完整凸性/正定性红线**：三维 Hill48 要求法向偏应力二次型正定且全部剪切系数严格为正——须同时满足：$L > 0, M > 0, N > 0$，以及主子式条件 $F+G > 0, G+H > 0, H+F > 0$ 且 **$FG + GH + HF > 0$**（缺一不可，否则屈服面非凸或无界，数值必发散）；
  - **拓扑可表达性缺陷判定**：Hill48 仅含 4 个面内独立参数（常无法同时拟合强织构铝合金/镁合金的 $0^\circ/45^\circ/90^\circ$ 屈服应力与 $r$-值，更无法表达拉压不对称 SD 效应或六重对称耳峰）。**若实测角向数据超出 Hill48 二次屈服面可表达范围，直接明确判定当前屈服理论存在重大表达缺陷，应更换更高阶屈服准则。**
  - **严禁移植 J2 固定径向方向**：Hill48 的法向 $\mathbf{n} = \partial\bar{\sigma}_{\text{Hill}}/\partial\boldsymbol{\sigma}$ 不与 $\mathbf{s}^{\text{tr}}$ 共线，**直接套用 J2 径向回映与 $3G$ 标量公式属于重大算法错误**，必须采用一般最近点投影（CPA）。

### 3. 一般隐式最近点投影（CPA / CPPM）与显式自适应子步/漂移修正
- **一般非关联塑性 CPA 离散方程**（屈服函数 $F(\boldsymbol{\sigma},\mathbf{q})$、塑性势 $G(\boldsymbol{\sigma},\mathbf{q})$）：
  $$\mathbf{R}_\sigma = \boldsymbol{\sigma}_{n+1} - \boldsymbol{\sigma}^{\text{tr}} + \Delta\lambda\,\mathbf{C}^e : \frac{\partial G}{\partial\boldsymbol{\sigma}} = \mathbf{0}, \qquad R_F = F(\boldsymbol{\sigma}_{n+1}, \mathbf{q}_{n+1}) = 0$$
  - 局部 Newton-Raphson 需组装完整梯度 $\frac{\partial^2 G}{\partial\boldsymbol{\sigma}^2}$ 与硬化耦合导数，最终一致切线 $\mathbb{C}^{\text{alg}}$ 必须对完整离散残差做隐函数全微分（非关联流动 $F \neq G$ 时 $\mathbb{C}^{\text{alg}}$ **非对称**，材料级必须声明 **`*USER MATERIAL, UNSYMM`**；若同时含大滑移摩擦/随动载荷等分析步级非对称项，同步核查 `*STEP, UNSYMM=YES`）。
- **显式积分器三大独立环节（严禁混为一谈）**：
  1. **屈服面求交 $\alpha \in [0, 1]$**：当 $f(\boldsymbol{\sigma}_n) < 0$ 且 $f(\boldsymbol{\sigma}^{\text{tr}}) > 0$ 时，先确定有效区间再用二分/Pegasus 求首个物理交点 $\alpha$（警惕非凸或强弯曲路径多次穿越）；
  2. **嵌入式自适应子步（Embedded Euler / Modified Euler）**：每步截断 $\Delta T \le 1 - T$，按应力与全部内变量最坏相对误差 $\eta_{\text{emb}}$ 决定接受或回滚缩步，仅当无遗漏抵达 $T = 1$ 才算完成；
  3. **屈服面漂移修正（Yield-Surface Drift Correction）**：即使局部截断误差达标仍可能偏离 $F=0$，须保存未修正快照联合更新应力与硬化变量直至尺度化残差 $|F|/\sigma_{\text{ref}} \le \text{tol}_F$ 且位于物理容许域内才提交。
- **奇异域与稳定化审计**：在低围压 $p \approx 0$、$J_2 \approx 0$ 或屈服面尖点（如 Mohr-Coulomb / Drucker-Prager 顶点）处，先校验状态是否已越出物理容许域；凡引入人工黏聚力（artificial cohesion）、分母钳位（denominator clamp）或刚度缩放，必须记录为可追踪的模型变更，严禁静默夹断掩盖 `NaN`/物理失效。

---

## 三、`DDSDDE` 一致切线矩阵有限差分（FD）专审框架

1. **核心原则与适用测度（官方定义）**：
   - `UMAT` 中 `DDSDDE` 影响全局 Newton-Raphson 的二次收敛速度（若全局平衡已收敛，错误 Jacobian 本身不改变该平衡解，但软化/大步/非关联流动下极易导致频繁 cutback 或发散）；
   - **有限变形与小应变测度边界（极易忽略！）**：Abaqus/Standard 官方对 `UMAT` 一致切线的精确定义为 **Kirchhoff 应力测度**：
     $$\mathbf{C} = \frac{1}{J}\frac{\partial \Delta(J\boldsymbol{\sigma})}{\partial \Delta\boldsymbol{\varepsilon}}$$
     在小应变或小体积变化（$J \approx 1$）下可直接对 Cauchy 应力 $\boldsymbol{\sigma}$ 做有限差分；**但在大体积变化有限变形（如超弹性、大压溃泡沫）中严禁直接用普通 Cauchy 应力差分与 `DDSDDE` 比对**，必须换算 Kirchhoff 应力 $J\boldsymbol{\sigma}$！
2. **完整离散映射逐列扰动审计**：
   - 对当前材料点冻结步初状态 $(\boldsymbol{\sigma}_n, \mathbf{q}_n)$，对第 $j$ 个应变分量施加微小扰动 $\pm h_j$（常用 $h_j = \max(10^{-7}, 10^{-7}|\Delta\varepsilon_j|)$，在双精度下平衡截断误差与舍入误差）：
     - **中心差分**（光滑区首选）：$C_{ij}^{\text{FD,c}} = \frac{\sigma_i(\Delta\boldsymbol{\varepsilon}+h_j\mathbf{e}_j) - \sigma_i(\Delta\boldsymbol{\varepsilon}-h_j\mathbf{e}_j)}{2 h_j}$；
     - **左/右单边差分**（弹性↔塑性切换点、硬化表拐点、损伤阈值 active-set 拐点必用）：比较左/右单边导数与解析 `DDSDDE`；若左右单边差异极大而解析值贴合其中一侧，判定为**活跃集拐点（Non-smooth Active-Set Switch）**，非切线 Bug！
3. **配套自动化审计工具**：运行 `scripts/verify_ddsdde_fd.py`（支持小应变 Cauchy 测度，也支持通过 `finite_strain: true` + `J_base/J_plus/J_minus` 或 `stress_measure: "KIRCHHOFF"` 执行有限变形 Kirchhoff 切线验算；缺少体积比 $J$ 时自动拒放 `NEED_DATA`），自动区分切线一致、活跃集拐点与 2 倍剪切错位，并准确提示材料级 `*USER MATERIAL, UNSYMM`。

---

## 四、事务性状态更新、`PNEWDT` 前提条件与 6 项小众官方子程序坑

- **原子事务铁律（防半更新污染与 `NaN` 透传）**：
  1. 局部求解全程在临时工作变量（`sig_try`, `stat_try`, `jac_try`）中演算，**严禁在迭代循环中途直接改写输出参数 `STRESS`、`STATEV`、`DDSDDE`、`SSE`/`SPD`/`SCD`**；
  2. 仅当全部物理域门禁与残差收敛门禁同时通过后，在子程序出口一次性原子提交（Atomic Commit）；
  3. 跨步事件号（如记录首次失效步）严禁仅靠 `KINC` 单独判断（不同 Step 内 `KINC` 会重置回 `1`），须结合 `(KSTEP, KINC)` 联合标记。
- **`PNEWDT` 缩步握手的关键前提（官方约束）**：
  - **前提 1（仅自动时间增量生效）**：只有在自动时间步模式下设 `PNEWDT < 1.0` 才会放弃当前增量并缩步重试；**在固定时间步（`DIRECT`）下设 `PNEWDT < 1.0` 会直接导致作业终止**（且部分准静态自动步控机制也不能完全受 `PNEWDT` 接管）；
  - **前提 2（区分可恢复 vs 不可恢复错）**：仅对输入合法、增量过大导致的局部不收敛回滚并设 `PNEWDT = 0.25~0.5`；对于 `NPROPS/NSTATV` 越界、非法负模量、数组越界或代码 Bug 引起的 `NaN`，缩步只会重复失败，必须直接 `CALL XIT` / `CALL XPLB_EXIT` 报错终止。
- **6 项极易遗漏的官方 `UMAT / VUMAT` 小众隐蔽坑速查**：

| 序号 | 官方小众接口陷阱 | 物理与数值后果（审核必查） |
| :-: | :--- | :--- |
| **1** | **`UMAT` `KINC = 0` 壳预处理与零应变增量调用** | 壳材料需横向剪切刚度时 Abaqus 会以 `KINC=0` 调 `UMAT` 取初始切线；首增量或关闭外推时也可能传零应变增量。此时**只能返回有效弹性 `DDSDDE`，严禁更新塑性历史或推进疲劳循环**。 |
| **2** | **`VUMAT` 非线性材料漏设 `*USER MATERIAL, EFFMOD`** | 高度非线性材料若依赖自动初估模量可能低估波速，导致显式稳定时间步不保守而发散；须按需启用 `EFFMOD` 返回保守有效体积/剪切模量。 |
| **3** | **`VUMAT` 壳/二维平面应力 `NDIR=3, NSHR=1` 厚度应变** | 平面应力单元在 `VUMAT` 中传入 `NDIR=3, NSHR=1`，**必须由子程序计算并回写厚度方向应变增量 `strainInc(*,3)`**（且共旋伸长本构须同步处理厚度伸长），否则面外零应力条件破坏。 |
| **4** | **`VUMAT` 已删除材料点仍在 `nblock` 内传入** | 材料点删除标志置 `0` 后不会从 `nblock` 移出，后续每步仍会被传入 `VUMAT`；若未判断 `stateOld(km, k_del) == 0` 直接跳过，会导致已删点复生非零应力或除零 `NaN`。 |
| **5** | **`VUMAT` 漏更新能量密度 `enerInternNew` / `enerInelasNew`** | 漏写内部应变能密度会使 ODB `ALLIE` 严重缺失或恒零，直接令算后显式能量门禁（`ALLKE/ALLIE`、`ETOTAL`）失去验证意义；且 Explicit 用户材料必须定义 `*DENSITY`。 |
| **6** | **`VUMAT` 退火标志 `lanneal` 与 `UMAT` 杂交单元 `HYBRID`** | 含退火步时须响应 `lanneal=1` 按需重置内部状态；增量型与总量型 `UMAT` 不可随意混用杂交单元默认公式，须核对压力自由度耦合。 |

---

## 五、单精度与双精度全兼容子程序编写与审计规范

Abaqus/Explicit 同时存在单精度（`single` / `package.exe`）与双精度（`double=both` / `package_dp.exe` + `explicit_dp.exe`）编译链路，高可信子程序必须满足**单/双精度无痛自适应兼容**：
1. **精度声明铁律**：
   - Explicit 统一且仅写 **`include 'vaba_param.inc'`**（由编译环境自动映射至 `vaba_param_sp.inc` 或 `vaba_param_dp.inc`）；Standard 统一写 **`include 'aba_param.inc'`**；
   - **严禁在 Explicit 子程序中写死 `REAL*4`、`REAL*8`、`DOUBLE PRECISION`**（否则切换单/双精度时形参与局部变量精度错位导致内存踩踏或链接失败）。
2. **禁止非泛型双精度专用数学函数**：
   - 严禁使用 `DABS`、`DSQRT`、`DEXP`、`DLOG`、`DMAX1`、`DMIN1`、`DSIN`、`DCOS`、`DATAN` 等双精度专用旧语法——单精度编译模式下会直接触发类型不匹配编译错；统一改用 Fortran 标准泛型函数 **`ABS`, `SQRT`, `EXP`, `LOG`, `MAX`, `MIN`, `SIN`, `COS`, `ATAN`**。
3. **容差与单精度有效分辨率边界（严禁混淆“下溢”概念）**：
   - IEEE 754 `binary32` 单精度的最小正规正数约 $1.175\times 10^{-38}$（真正的下溢边界），而**机器精度（相对分辨率）约 $\epsilon_{\text{sp}} \approx 1.19\times 10^{-7}$**（约 7 位有效数字）；
   - 因此，在 $O(1)$ 量级变量上把收敛容差写死为 `1e-8` 或 `1e-12` **不是浮点下溢，而是超出单精度有效分辨率导致残差永远达不到容差、迭代停滞或判据失效**；须结合变量量级与归一化方式判定，超出单精度有效分辨率的子程序仅限 `double=both` 运行。

---

## 六、子程序多层级 V&V 验证金字塔

任何新开发或修改后的 `UMAT`/`VUMAT`/`USDFLD`/`VUSDFLD`，**绝不能以“整机模型跑完 `COMPLETED` + 一张云图好看”作为验证通过证据**，必须按 5 层金字塔递进验证：
1. **L1 算子单测**：验证 Voigt↔张量映射、旋转矩阵正交性、屈服函数值与导数解析表达式；
2. **L2 零维材料点驱动**：在单调拉/压/纯剪/双轴/非比例循环路径下核对本构响应与理论解析解一致；
3. **L3 单单元（1-Element）Abaqus 基准测试**：用单个 `C3D8R`/`SC8R` 验证与 Abaqus 接口对接、刚体大转动客观性（纯转动 90° 零虚假应力）、加载-卸载不可逆性与单/双精度一致性；
4. **L4 切线与软化客观性专项**：Implicit 必须通过 `verify_ddsdde_fd.py` 逐列 FD 检验；含软化退化必须做 2–3 套网格尺寸对照检验耗散能客观性；
5. **L5 典型边值问题（BVP）与试验对标**：最后再接入整机结构并与试验曲线对比。
