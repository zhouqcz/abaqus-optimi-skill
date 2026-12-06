# 专题 06：算后验真流水线、后处理防骗清单、三套网格 GCI 与 Abaqus 隐藏默认总表

> 专治“云图好看但数已算假”。涵盖全局支反力/手算快检、应力奇异点避让、默认 75% 平均化与塑性外推过冲、全截面点与压陷刚度、3 套网格鲁棒 GCI、Abaqus 隐藏默认参数总表及并行复现性控制。

---

## 一、算后第一关：全局力平衡与物理量级手算快检（一秒抓低级大错）

在看任何云图细节前，强制先过两道硬体检：
1. **全局支反力精确平衡**：
   $$\frac{\left\|\sum \mathbf{RF} + \sum \mathbf{F}_{\text{ext}}\right\|}{\left\|\sum \mathbf{F}_{\text{ext}}\right\|} < \mathbf{10^{-3}} \quad (0.1\%)$$
   - 若不平衡，99% 存在**隐藏过约束吞力**（`*TIE`/MPC/刚体与 BC 重叠）、接触漏力、加载面选错或幅值定义失误（`RF` 仅在施加位移/转角 BC 的节点上输出；**特别提醒**：① 含 `*PRE-TENSION SECTION` 时，预紧参考节点的 `RF1` 是内部自平衡轴力，汇总外支反力时必须排除；② 真实动力步须计惯性力 $\sum\mathbf{RF}+\sum\mathbf{F}_{\text{ext}}=\mathbf{Ma}\neq\mathbf{0}$，本红线仅适用于静力/准静态步）。
2. **手算量级快检（Hand-Check Sanity）**：
   - 用简化材料力学公式（悬臂梁挠度 $PL^3/(3EI)$、轴拉应力 $F/A$、名义剪应力 $F/A_{\text{bond}}$、一阶模态量级）估算目标响应数量级；若仿真值与手算偏差达到 $10^2\text{–}10^6$ 倍，立即回查专题 01 单位制（密度/重力/断裂能/模量）或约束方向。

---

## 二、后处理五大防骗清单（拆穿“好看但错误”的云图假象）

### 1. 应力奇异点（$r^{-\lambda}$）网格加密不收敛误读
- **一手理论铁证**：
  - **Williams (1952)**：证明 Clamped-Free 混合角点（$63^\circ < \alpha < 180^\circ$）及一切凹角/裂纹（$180^\circ < \alpha < 360^\circ$）均存在 $r^{\lambda-1}$ 应力无穷大奇异性；
  - **Erdogan (1972) / Ioka (2014) / Ribeiro (2016)**：证明**金属-复材双材料胶接自由边**天然存在非 $1/2$ 幂次或振荡奇异性（如 Al-Epoxy 奇异指数 $\alpha = 0.2737\text{–}0.8258$，胶层厚度影响域 $r \le h$；Ribeiro 实证 CFRP-铝单搭接即使加密至 `0.02 mm` 线弹性峰值仍发散！）；
- **可信替代提取方案（禁止在奇异点汇报单点 `Max Mises/Peel`！）**：
  1. **能量/内聚力表征**：胶接与分层改用 CZM 损伤演化和能量释放率 $G_n^c, G_s^c$（网格无关）；
  2. **特征避让距离**：复材层合胶接端部避开奇异点取 $0.5\,t_{\text{ply}}$ 或胶层中线核查（Stapleton 2019）；
  3. **临界距离法（TCD，Delprete 2021）**：特征长度 $L = \frac{1}{\pi}(K_{Ic}/\sigma_0)^2$，点法取路径 $r = L/2$、线法取 $[0, 2L]$ 平均应力（要求局部网格 $\ll L$）；
  4. **IIW 结构热点应力法（Mecséri 2020 / Patil 2024）**：板面 Type a 取 $0.4t / 1.0t$ 线性外推（$1.67\sigma_{0.4t} - 0.67\sigma_{1.0t}$），板边 Type b 取 $5\text{ mm}/15\text{ mm}$ 外推（$1.5\sigma_{5\text{mm}} - 0.5\sigma_{15\text{mm}}$）。

### 2. 高斯积分点外推过冲与默认 `75%` 节点平均化误差
- **Abaqus 默认管线（Visualization Guide §42.6.2 / §42.6.6）**：默认先从积分点线性外推至单元节点 → **`Compute scalars before averaging = ON`** → 当共享节点相对偏差 **$\le 75\%$** 时自动平滑平均。
- **三大隐蔽欺骗**：
  1. **掩盖网格离散误差**：75% 阈值极其宽松，粗网格下相邻单元应力相差一倍也会被抹成丝滑云图；
  2. **弹塑性外推过冲（Overshoot）**：塑性屈服仅在积分点严格满足，大梯度外推到节点会算出**高于材料硬化曲线极限的虚假 Mises 应力**；
  3. **跨材料/属性界面误平均**：相邻单元材料不同时，跨界面平均会彻底歪曲钢-胶-复材界面真实应力（González-Estrada 2013 SPR-CX 论证必须在各子域独立恢复）。
- **硬核验真动作**：
  - ODB 提数强制读取 **`INTEGRATION_POINT` 或 `CENTROID`**，严禁拿 `ELEMENT_NODAL` 外推峰值判屈服/破坏；
  - 核查未平均云图（**Quilt Plot** / `Averaging threshold = 0%`），若关键区共享节点相邻单元跳变（Element-to-Element Jump）**$> 15\%$**，判定网格过粗必须局部加密；
  - 核查弹塑性区 $\max(\sigma_{\text{extrap,node}}) > \sigma_{\text{yield,max}}(\text{PEEQ})$ 即可确诊外推伪影。

### 3. 复材坐标系误切换与壳单元默认顶/底截面点漏采
- **坐标系陷阱**：Visualization 中若把 `Result -> Options -> Transformation` 误设为全局 `User-specified`，读出的 `S11/S22/S12` 变成全局 $X/Y$ 分量而非纤维/基体方向！提数前强制确认按 **`Layup orientation` / `SORIENT`** 输出。
- **截面点漏采陷阱（必须区分 Standard vs Explicit！）**：
  - **Abaqus/Standard**：默认 Field Output **仅保存铺层堆栈的最顶面与最底面（Top and Bottom）**，所有中间铺层损伤和应力在 ODB 中直接丢失！必须在 `.inp` 中显式写 **`*ELEMENT OUTPUT, ALLSECTIONPTS`**（或 CAE 选 `All section points`）；
  - **Abaqus/Explicit**：单元场输出默认写出厚度方向**全部截面点**（仍建议核实 ODB 实际截面点数量，并警惕大模型全截面点输出导致 `.odb` 体积暴涨）。

### 4. 采样频率混叠（Peak Load Aliasing）与内置滤波相位延迟
- 冲击、屈曲跳变、脆性断裂若历史/场输出采样点太稀（建议脉宽内 $\ge 20$ 点），真实载荷尖峰会被直接切丢；
- Abaqus/Explicit 在线实时 `*FILTER` 默认采用二阶低通 Butterworth（截止频率 $f_c = f_s / 6$），但**实时滤波会引入前向相位滞后（时间延迟）**；高精度冲击建议高采样率写原始历史，再在后处理用双向零相位 `butterworthFilter()`。

### 5. 局部压陷变形混入整体刚度失真
- 夹芯板三点弯/局部压头或螺栓局部承压中，直接拿压头总位移算弯曲刚度 $K = P / \delta_{\text{crosshead}}$，会把芯材局部压陷 $\delta_{\text{indent}}$ 混入整体挠度，人为拉低表观弯曲刚度；必须区分加载点总位移与中性面/下表面净挠度（若按试验机横梁口径对标，须在报告中显式声明刚度定义口径一致）。

---

## 三、三套网格鲁棒 GCI 收敛性验收（拒绝单/双网格“假收敛”）

- **拒放铁律（借鉴 `femis-skill` + NIST IR 8298 + NASA TM-2008-215537）**：
  - **1 套网格**：`🔴 [BLOCK]`，绝对禁止宣称“网格无关”；
  - **2 套网格**：`🟡 [WARN]`，无法判别是否振荡或发散（NAFEMS LE10 实证 106 单元误差仅 `0.37%`，加密至 7330 单元反恶化到 `0.49%`，53260 单元才收敛至 `0.02%`）；若仅能做 2 套，安全系数须取保守值 $F_s = 3.0$ 并加贴未验证渐近区警示；
  - **$\ge 3$ 套网格（推荐）**：有效加密比 $r = (N_1/N_2)^{1/d} \ge \mathbf{1.3}$，直接调用本 Skill 零依赖计算器 **`scripts/calc_gci.py`**，自动按 NASA/NIST 分段判据给出单调/振荡/发散结论：
    - $0.95 \le p < 3.05$（渐近单调）：标准 $\text{GCI}_{21} = \frac{F_s |\varepsilon_a^{21}|}{r_{21}^p - 1}$（结构网格 $F_s=1.25$，非结构网格 $F_s=3.0$）；
    - $0 < p < 0.95$（过缓）：$\min(\text{GCI}_{21}|\phi_1|,\ 1.25\Delta_M)$；
    - $p \ge 3.05$（过快假阶）：截断 $p=3$ 取 $\max(\text{GCI}^*_{21}|\phi_1|,\ 1.25\Delta_M)$；
    - $\varepsilon_{32}/\varepsilon_{21} < 0$（振荡收敛）：标准 $p$ 失效，切 $p=2, F_s=2.5$（或 $3.0$）并标“未稳定单调”；
    - $\varepsilon_{32}/\varepsilon_{21} \le \ln r_{32}/\ln r_{21}$（通用非等比发散判据；等比网格 $r_{32}=r_{21}$ 时退化为 $|\varepsilon_{32}| \le |\varepsilon_{21}|$）：取 $3\Delta_M$ 并立即排查应力奇异点或物理设置错误！

---

## 四、Abaqus“你不写，它偷偷给你开着”的隐藏默认参数总表

| 隐藏默认项 | Abaqus 默认取值 / 行为 | 潜在静默风险 | 对应核查动作 |
| :--- | :--- | :--- | :--- |
| **Explicit 体积粘性** | 线性 **$b_1 = 0.06$**（全单元），二次 **$b_2 = 1.2$**（实体压缩） | 细网格/准静态过阻尼抹平失稳（不计入材料应力但耗能） | 查 **`ALLVD / ALLIE < 5%`**（变量为 `ALLVD` 非 `ALLBV`）；内聚元建议置 0 |
| **General Contact 壳厚** | 自动按父壳厚向外偏置半厚；Explicit 遇小单元自动减厚 | 与手动偏置叠加触发双倍厚度提前撞击；自动减厚悄悄扩间隙 | 核查是否需 `NO THICK`；扫 `.sta/.dat` 查 `WarnElemGContThickReduce` |
| **`*TIE` 位置容差 & 调整** | 基于单元主面默认按面元对角线 **5%（N2S）/ 10%（S2S）**；默认 **`ADJUST=YES`** | 窄缝跨件误绑定；薄胶层节点被拉畸变/负体积（需核查间隙与调整后 Jacobian） | 显式限制 `POSITION TOLERANCE`；薄胶层评估共节点或 `ADJUST=NO` |
| **默认接触罚刚度** | Standard 线性 **`10×`** 底层刚度；Explicit 默认使体表面步长降 **`~4%`**、节点面 **`~1%`** | 高刚度比界面穿透误差或人工猛增百倍诱发颤振、压缩显式步长 | 审计 `STIFFNESS SCALE FACTOR` 避开 `>100` 或 `<0.01`；放大后复核步长 |
| **默认沙漏控制** | **Standard 默认 `STIFFNESS`**；**Explicit 默认 `RELAX STIFFNESS`**（超弹性多用 `ENHANCED`） | 跨求解器混用概念、弯曲塑性误用 `ENHANCED` 偏刚、静力误用 `VISCOUS` | 按专题 02 分场景沙漏决策树选型 |
| **自动稳定化阻尼** | `*STATIC, STABILIZE` 默认 **`2.0E-4`**，`ALLSDTOL = 0.05` | 全局 `<5%` 却把局部屈曲/分层前缘用粘性力 `VF` 冻住 | 必输出 `VF` 并做下调 1–2 量级敏感性复核 |
| **矩阵对称求解开关** | `*STEP` 默认 **`UNSYMM=NO`**（仅 $\mu > 0.2$ 自动切 `YES`） | $\mu \in [0.15, 0.2]$ 大滑移、非关联 Drucker-Prager、随动载荷、非对称 `UMAT` 丧失二阶收敛 | 摩擦/随动加 `*STEP, UNSYMM=YES`；非对称 `UMAT` 加 `*USER MATERIAL, UNSYMM` |
| **壳单元默认截面输出** | **Standard 默认仅存顶/底面**；**Explicit 单元场输出默认全截面点** | Standard 复材层合板中间铺层应力与损伤完全丢失 | Standard 显式加 **`*ELEMENT OUTPUT, ALLSECTIONPTS`** + `SORIENT` |
| **Visualization 节点平均** | **`Compute scalars before averaging = ON`**，阈值 **`75%`** | 抹平粗网格跳变、跨材料误平均、塑性区外推超屈服上限 | 看 Quilt（`0%`）与 **`INTEGRATION_POINT`** 真值 |
| **Explicit 计算精度** | 默认 **32-bit 单精度** | 超 **`300,000` 步**或大转动累积舍入漂移 | 提交命令显式配 **`double=both`**（非 `double=explicit`） |
| **多核并行浮点归约** | DMP/SMP 方程重排与域分解随核数/线程调度波动 | 屈曲分岔、接触粘滑与软化路径上机器精度微扰放大至 $O(10^{-1})$（Wiesenberger 2018 / Shanmugavelu 2024） | 高敏感算例锁死复现：Standard 加 **`order_parallel=OFF`**；Explicit 固定 **`parallel=domain domains=N`** |

---

## 五、子模型（`*SUBMODEL`）边界误差与接触多变量联查

1. **子模型驱动边界禁区**：子模型仅单向传递全局位移/应力；若局部细化（开孔、胶层脱粘、局部屈曲）显著改变了局部刚度，且驱动边界距离特征区不足圣维南衰减距离（通常 **$\ge 2\text{–}3$ 倍特征厚度或孔径**），子模型结果将系统性失真。**必查两项**：① 全局与子模型在驱动边界处的应力云图是否平滑连续一致；② 将驱动边界向外再扩一圈对比关键应力无明显变化。
2. **接触结果不可只看 `CPRESS`**：完整核查接触可信度须联动 5 个变量——`CSTATUS`（开合/粘滑状态）、`COPEN`（法向间隙/穿透量）、`CPRESS`（接触压应力）、`CSLIP`（切向滑移量，用于复核 `SMALL SLIDING` 是否失效）与 `CNORMF`（法向接触合力）。
