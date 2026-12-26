# 理论 02：因子分解策略、基线无偏性、COMA 边界与 ADR-174 更新目标推导

- **关联论文**：COMA（[P8](../papers/README.md)）、Flavin & Sen 因子分解 / VDN-PPO（[P7](../papers/README.md)）、BDQ（[P9](../papers/README.md)）、PPO（[P13](../papers/README.md)）。
- **代码依据（只读核对，未修改）**：
  - `python/etg_gym/roll_split.py:22–87`（`SplitActions`：分支、条件步行、条件翻滚的精确组装与 `mode()`）
  - `python/etg_gym/roll_gate.py:11–18`（`shift_gate`：只对 branch logit 加残差，不动 walk/roll）
  - `python/etg_gym/roll_trial.py:67–112`（`DirectionTrial.distribution` 与 `loss`）
  - `scripts/adr173_direction.py:14–61`（`DirectionHead` 7 个标量与 `Pilot.base` 的 uniform 替换）
  - `scripts/adr171_split.py:54–72`（`TimingLearner.mask_gradients`）
  - `python/etg_gym/roll_loop.py:53–137`（`Learner`：`self.value` 网络、`optimize` 中 `bases`、minibatch 打乱、KL 门禁）

---

## 1. 策略的精确参数化：`π(m, b | s)` 的链式分解

动作记为二维整数对 `a = (m, b)`：

- `b ∈ {0, 1}`：分支按钮，`b=1` 起滚，`b=0` 不起滚（步行或停步）；
- `m ∈ {0..8}`：方向槽位。`b=0` 时 `m=0` 为停步、`m=1..8` 为八向步行；`b=1` 时 `m∈1..8` 为八向起滚方向（`m=0, b=1` 非法，logit 为 `-inf`）。

`SplitActions.log_joint()`（`roll_split.py:59–62`）严格构造：

```
log π(m, b | s) = log P(b | s) + log P(m | b, s)
```

其中：

- `branch` 是长度为 2 的对数概率分布（`log P(b|s)`）；
- `walk` 是长度 9 的条件对数概率分布（`b=0` 下停步 + 八向步行）；
- `roll` 是长度 8 的条件对数概率分布（`b=1` 下八向翻滚方向）。

在无方向锁帧上共有 **9 + 8 = 17 个原子联合动作**（这就是报告里“17 个联合概率”的来源；注意不是 `9×2=18`，因为 `(m=0, b=1)` 被置 `-inf`）。

### KL 链式法则（`roll_gate.py:35–49` 已验证到 `1e-10`）

对因子分解策略 `π = p_b · p_{m|b}` 与参考分布 `q = q_b · q_{m|b}`：

```
KL(π || q) = KL(p_b || q_b) + Σ_{b} p_b(b) · KL(p_{m|b} || q_{m|b})
```

这条恒等式解释了为什么 ADR-173 训练后 `weight` 与 `gate` 的总 KL 预算同时受两部分消耗；也解释了为什么**“只把 `gate` 推大一点”会稀释所有方向在联合概率里的份额以外的变化**。

---

## 2. ADR-173 `DirectionHead` 到底改了哪两个分布

源码（`scripts/adr173_direction.py:27–36`）：

```python
x = obs[:, 1:, 65:71].detach().double()           # 8 行方向特征的第 65..70 列
score = x @ (self.weight.double() * DIR_SCALE)     # DIR_SCALE = 128，8 维方向分数
delta = self.gate.double() * GATE_SCALE * x[:, :, 3].amax(1)   # GATE_SCALE = 2048，x 第 3 列即第 68 列
anchor = base.roll  # 若 prior 非 None 且在 explore 掩码内，用 prior.roll
return shift_gate(base.replace_roll(anchor + score), delta)
```

结合 `replace_roll`（内部做 `log_softmax`）与 `shift_gate`（内部对 `(walk, roll + delta)` 做 `log_softmax`，**不改 `walk`，也不改未加 `delta` 前的 `roll` 归一化**）可得严格的参数依赖关系：

| 参数 | 影响的张量 | 对 `branch`（时机）的影响 | 对 `walk`（条件步行）的影响 | 对 `roll`（条件方向）的影响 |
|---|---|---|---|---|
| `weight`（6 维） | 只进 `roll` logits 的 `anchor + score` | **无**（`shift_gate` 的 `logits` 第二维虽引用 `dist.branch` 经重归一化，但 `shift_gate` 第 15–17 行：`logits = stack((walk_logp, roll_logp + delta))` 用的是 `dist.branch` 的 log 概率，**不含 `dist.roll` 内的 `score`**！故 `∂ branch / ∂ weight = 0`） | **严格为 0** | **非零**（softmax 归一化耦合 8 个方向） |
| `gate`（1 维） | 只进 `shift_gate` 的 `delta` | **非零**（对数几率残差） | 严格为 0 | 严格为 0 |

> 核对 `shift_gate`（`roll_gate.py:15–17`）细节：`walk, roll = dist.branch.unbind(1)` —— 这里的变量名 `walk, roll` 取的是 `dist.branch` 的两列 logp，**不是** `dist.walk / dist.roll`。所以 `shift_gate` 的输入 `dist` 虽然由 `base.replace_roll(anchor+score)` 构造，但 `shift_gate` 只读取了它的 `branch` 列（`branch` 在 `replace_roll` 中保持不变），然后加 `delta` 再 softmax。因此 **`weight` 对 `branch` 的影响严格为零，`gate` 对 `roll` 的影响严格为零**，两个参数块在计算图上完全正交（唯一的耦合发生在它们共同决定 `log π(m,1) = branch_1 + roll_{m-1}` 的**和**里）。

锚点 `anchor` 的两组差异：

- **independent**：`Pilot.base`（`scripts/adr173_direction.py:59–60`）在训练与评估都执行 `base.replace_roll(torch.zeros_like(base.roll))`，`replace_roll` 内部 `zeros.log_softmax(1)` 精确给出 `log(1/8)`。因此无探索覆盖时锚点为严格八向均匀 `P_0(m|roll)=1/8=0.125`。
  - 注意训练探索期 `DirectionTrial.distribution`（`roll_trial.py:73–89`，`prior="distance"`）会在有提示样本上用距离探索先验 `prior.roll` 覆盖 `anchor`（只作用于 `explore=True` 的样本），但**评估（`training=False`）或 `DirectionHead.distribution` 无 `prior` 时**，`anchor` 就是 `log(1/8)`。
- **inherit**：`anchor = base.roll` 保留底模旧条件翻滚方向分布，它不是均匀的。

---

## 3. 为什么“总起滚概率涨了”不代表“方向学会了”（联合概率乘法恒等式）

对固定起滚方向 `m`（`1..8`），该动作被选中（贪心 argmax）与其联合概率的关系是：

```
P_joint(m, roll | s) = P_roll(s) · q_m(s),     其中 P_roll(s) = exp(branch_1),  q_m(s) = exp(roll_{m-1})
```

在 ADR-173 独立组 10 个回看成功动作上实测（[E6](../evidence/README.md)）：

- 初始到末次：平均 `P_roll(s)` 从 **33.83% 升到 37.71%**（乘数因子 `37.71/33.83 ≈ 1.1147`，即门控整体抬高约 11.5% 的相对倍率）；
- 而成功方向的平均条件份额 `mean(q_m)` 从 **12.50% 降到 12.14%**（乘数因子 `12.14/12.50 = 0.9712`）；
- 两者相乘：`1.1147 × 0.9712 ≈ 1.0827`，恰好解释了成功动作联合概率均值从 **4.23% 到 4.62%** 的微小上升（`4.23 × 1.0827 ≈ 4.58%`，差异来自均值乘积与乘积均值不等——不同样本的增幅协方差为正）。

**结论**：末次策略几乎只是**把门控拧大了一点**，真正该由 `weight` 承担的方向辨别力（`q_m` 相对其它 7 个方向的富集）不但没涨，均值还略降了。这就是把“时机信用”和“方向信用”分开的直接实证动机。

---

## 4. 策略梯度基线定理与 COMA 反事实基线的精确边界

### 4.1 一般基线定理（[T]）

对任意可微策略 `π_θ(a|s)`，若基线函数 `b` **不依赖动作 `a`**（可依赖状态 `s`，或对 minibatch 共享的常数，只要与求梯度的动作变量独立处理），则：

```
E_{a ~ π_θ(·|s)} [ ∇_θ log π_θ(a|s) · b ] = b · Σ_a ∇_θ π_θ(a|s) = b · ∇_θ (Σ_a π_θ(a|s)) = b · ∇_θ 1 = 0
```

### 4.2 条件方向参数的基线定理在 `weight` 上的特化

因为 `weight` 只进入条件分布 `P_θ(m | roll, s)` 且不进入 `P_roll(s)`，对任意起滚行 `b=1`：

```
∇_{weight} log π_θ(m, 1 | s) = ∇_{weight} log P_θ(m | roll, s)
```

因此对 `weight` 而言，对条件分布 `P_θ(·|roll, s)` 求期望时，**任何不含 `m` 的基线 `b(s)` 的期望梯度都为 0**：

```
E_{m ~ P_θ(m|roll,s)} [ ∇_{weight} log P_θ(m|roll,s) · (A(s, m, roll) − b(s)) ]
  = E_{m ~ P_θ(m|roll,s)} [ ∇_{weight} log P_θ(m|roll,s) · A(s, m, roll) ]
```

这给出了 U1 中 `(A^{R1}_t − μ_L)`（减去起滚子集均值）在**期望意义下不改条件方向策略梯度方向期望**的理论依据（`μ_L` 是标量常数，不含当前样本动作 `m`）。除以正标量 `σ_L + 1e-8` 只是把梯度整体缩放，同样不改单步期望梯度的方向符号，只改有效步长。

### 4.3 COMA 反事实优势为什么不能由现有 `V(s)` 给出

COMA 对固定 `b=1` 时方向子动作的反事实优势是：

```
A^{COMA}_dir(s, roll, m) = Q(s, roll, m) − Σ_{m'} P(m' | roll, s) Q(s, roll, m')
```

- 它是一个**按当前策略对条件方向加权平均的、逐状态（per-state）依赖 `s` 的基线**，不是全局均值常数 `μ_L`。它在去除 `s` 状态难度差异（好状态下随便滚都对、坏状态下滚哪都受伤）方面比全局常数 `μ_L` 更强——因为全局常数 `μ_L` 无法消除“简单状态 vs 危险状态”之间的状态间方差，只能消除起滚样本集合内的均值偏移。
- 本项目的 `Learner.value`（`roll_loop.py`）是 `nn.Sequential(frozen.vf_features_extractor, frozen.mlp_extractor.value_net, frozen.value_net)`，**输入只有观测 `x`，没有动作输入**，所以无法区分 `Q(s, roll, m)` 与 `Q(s, roll, m')`。
- **禁止循环自证**：固定轨迹里未被采取的方向 `m' ≠ m_taken` 根本没有真实回报。如果在离线用自举 TD 拟合一个 `Q_ψ(s, b, m)`，再拿 `Q_ψ` 的差值去证明“用 `Q_ψ` 训练后的策略方向变好了”，评估指标和训练目标就来自同一个函数逼近器的外推，属于**自己出题自己判卷**（`P4 CRR` 原文与评审也特别警告离线 `Q` 外推过估计）。所以 ADR-174 明确禁用这条捷径，用 U1 常数基线化 + U2 显式干净样本自模仿 + **留出局 LOEO 真值外推验证**替代。

### 4.4 为什么不能直接从 10 个 clean 样本回归“方向真值 Q”

即使只做监督式价值拟合，同一状态 `s` 下只观测到 1 个被采方向的结果，其余 7 个方向标签缺失（部分可观测的 bandit feedback / 反事实缺失问题）。10 个跨 5 局的样本在状态空间上极度稀疏，无法支撑逐状态反事实插值。因此 ADR-174 只在**观测到的成功方向标签 `m_target`** 上做自模仿（U2）和条件份额检验，而不声称估计了全方向反事实 `Q` 表。

---

## 5. PPO 比率分解与 U0 / U1 / U2 目标推导

对任意采取动作 `(m_t, b_t)`（设 `b_t=1` 时起滚方向索引为 `m_t-1`）：

```
lp_joint  = dist.log_prob(a) = lp_branch + lp_cond
lp_branch = dist.branch[t, b_t]
lp_cond   = b_t == 1 ? dist.roll[t, m_t-1] : dist.walk[t, m_t]
```

行为策略固定（分母 detach）时，对应三种重要性比率：

```
r_joint  = exp(lp_joint  − old_lp_joint)
r_branch = exp(lp_branch − old_lp_branch)
r_cond   = exp(lp_cond   − old_lp_cond)
r_joint  = r_branch · r_cond   (精确恒等式)
```

对 `weight` 的梯度而言，由于 `∂ lp_branch / ∂ weight = 0` 且 `∂ lp_walk / ∂ weight = 0`：

- 非起滚行（`b_t=0`）：`lp_joint` 对 `weight` 的梯度**严格为 0**（`r_joint` 的导数也为 0，尽管 `r_joint` 的数值不等于 1）；
- 起滚行（`b_t=1`）：`∇_weight log r_joint = ∇_weight lp_cond`，但 **`r_joint` 与 `r_cond` 的比值 `r_branch` 会参与 PPO 截断 `clip(r, 0.9, 1.1)` 的触发位置判定**——如果门控参数变化导致 `r_branch ≠ 1`，那么用 `r_joint` 还是用 `r_cond` 做截断，会产生**不同的截断掩码和不同的梯度幅度**（在 `r` 远离 1 时甚至符号相同但大小相差 `r_branch` 倍）。这就是离线 surrogate 目标的工程选择差异，属于 `[PP]` 启发式设计而非无偏性定理，必须靠预注册门槛实测验证。

### 三种目标（冻结 `value`，仅优化 7 个 head 标量）

- **U0**：标准 `DirectionTrial.loss`（`roll_trial.py:98–112`）：
  `L_U0 = − mean_{i∈I} min(r_joint_i · z_i, clip(r_joint_i, 0.9, 1.1) · z_i)`，其中 `z` 为 minibatch `I` 上标准化的 `A^{R1}`。
  - 注意：`weight` 的有效非零梯度只来自 `I` 中的起滚行（见上）；`gate` 的有效非零梯度主要来自 `active = (lock==0 且 max col68 > 0)` 的样本（受 `mask_gradients` 约束，见下）。
- **U1**：
  - `weight` 损失用 `z_dir`（以该局整批起滚集合 `L = {t: a_{t,1}=1}` 的 `μ_L, σ_L` 标准化 `A^{R1}`）和条件比率 `r_cond`（仅索引 `I_roll = {i∈I : a_{i,1}=1}` 求和，分母固定 `len(I)` 以保持与 U0 相同的损失尺度）：
    `L_w = − (1/|I|) Σ_{i∈I_roll} min(r_roll_i · z_dir_i, clip(r_roll_i, 0.9, 1.1) · z_dir_i)`。
    - **分母 `len(I)` vs `|I_roll|` 的提醒**：分母用 `len(I)` 而非 `|I_roll|`，意味着当某个 minibatch 起滚样本稀疏（例如 128 帧只有 2 帧起滚）时，`L_w` 的幅度会被稀释为约 `2/128` 倍，且不同 minibatch 的起滚占比波动会直接变成 `weight` 有效学习率的波动。这是草案为与 U0 对齐尺度刻意写的选择（[PP] 工程权衡），不是错误，但阅读诊断曲线时要知道 `weight` 梯度受批内起滚占比调制。
  - `gate` 损失用混合 `z` 作用于 `lp_branch`（`r_branch`），不吃 `z_dir`。
- **U2**：在 U1 基础上加 `λ_SIL · L_SIL`（预注册 `λ_SIL = 0.1`）：
  `L_SIL = − (1/|J|) Σ_{j∈J} log P(m_j | roll, s_j)`（`J = S_clean ∩ I` 非空时，否则为 0 标量）；
  其中 `S_clean` 冻结为 `clean=True`（`audit_windows`）且 `A^{R1}_i > 0` 的起滚行。

### 为什么 U1 与 U2 训后 `gate` 参数能做到严格 `torch.equal`（[T]，在本工程实现下成立）

`gate` 与 `weight` 参数在计算图上完全分离（`∂ L_w/∂ gate = 0`、`∂ L_SIL/∂ gate = 0` 严格成立，无 shared bottom），而 `L_g` 只依赖 `gate`（若按草案用 `r_branch` 与 `lp_branch`）。设两个独立 Adam 优化器 `opt_w`（只含 `weight`）与 `opt_g`（只含 `gate`）：

- 每一次迭代中，只要 `L_g` 表达式与样本切分顺序完全相同，`gate` 收到的梯度序列逐位相同；
- `opt_g` 的内部状态（step 计数、`exp_avg`、`exp_avg_sq`）只由 `gate` 的梯度序列递推，与 `weight` 更新到多少无关；
- 且 `mask_gradients` 里对 `gate.grad = None` 的条件是 `active = free & (obs[...,68].amax>0)`，**只依赖固定落盘的 `obs` 和 `base.branch`（冻结底模分支），不依赖当前模型参数**——所以即使训练中途 `gate` 数值变了，`mask_gradients` 清空 `gate.grad` 的时机也不变。
- 因此 U1 和 U2 的 `gate` 迭代序列严格相等（浮点逐位相等，差 `0.0`）。**这一条是可靠的**，也是 U2 实验把“方向变化”干净归因到 `weight` 的核心设计。

> **但注意区分另一个命题**：“U1 训后 `gate` 与 **U0** 训后 `gate` 相等”**并不成立**！因为草案 U0 的 `gate` 梯度走 `DirectionTrial.loss` 的联合比率 `r_joint`（且受 `z` 在 `min` 截断中的位置影响），U1 的 `gate` 损失走 `r_branch`；`r_joint = r_branch · r_cond` 中 `r_cond` 随 `weight` 变化且初值/后续迭代不恒为 1，截断触发位置也可能不同。ADR-174 主判据第 2 条只要求 **U2 与 U1 的 `gate` 相等**（正确），并在第 1 条中把 **U2 与 U0** 的 `q`（`P(m|roll)`）做比较——由于 `q` 是纯条件方向分布、本身不受 `gate` 影响，**U2 vs U0 比较 `q` 仍然是干净的方向份额对比**，不要求 U0 与 U1 的 `gate` 相等。把这两件事分清即可自洽。

---

## 6. 优势归一化 `z` 与 `z_dir` 对“方向梯度符号”的影响

标准 PPO 在 minibatch 内做 `z = (A − mean_I(A)) / (std_I(A) + 1e-8)`：

- 如果 `z` 直接用于 `weight`，它减去的是**全批（含大量非起滚步行/停步行）的平均优势**。步行样本和起滚样本的状态处境与奖励结构不同，导致起滚子集内部的 `z` 分布均值可能显著偏离 0（例如全批大量负优势来自受伤停步帧，把 `mean_I(A)` 拉得很负，结果平庸的起滚样本也拿到正 `z`——**相对步行不错不等于这个起滚方向比别的起滚方向好**）。
- `z_dir` 改为在**起滚集合 `L`** 内中心化（`μ_L` 来自该局全部起滚，而不是只来自 minibatch 子集 `I ∩ L`，这避免了 minibatch 子集统计量耦合样本自身 `A` 的偏差放大）：`z_dir_i` 度量的正是“这次起滚的结果比该局其它起滚的结果好多少”，与条件方向策略梯度的语义对齐。这是 U1 相比 U0 的核心理论直觉，比 VDN-PPO 的 `w_h(s)` 加权共享 TD 残差更直接地对准“条件方向内择优”。

---

## 7. ADR-174 草案在代码实现前必须注意的 5 个细节（只读核查发现，未改草案）

以下均来自对当前仓库代码逐行核对。**建议在用户批准 ADR-174 前把第 1、2、4、5 条以勘误/实现说明写清**，否则写代码时容易做错断言或引入偏差：

> **2026-12-26 更新**：用户已回复“可以”批准将第 **1、2、4、5** 条并入 ADR-174 草案，对应 `DECISIONS.md` ADR-174 正文中的 **[勘误 E2]、[勘误 E3]、[勘误 E1]、[勘误 E4]**（详见该 ADR 第五节汇总表）。并入时还做了三处精确化：①`mask_gradients` 是整批 `grad=None` 开关（`gate` 残差本身已乘 `max(col68)`，非提示帧逐帧梯度本就为 0，上文第 3 条“非提示帧收到额外梯度”应据此理解为“无提示帧整批若不置 `None` 会推进 Adam 动量衰减”，而非非提示帧单独贡献非零 `gate` 梯度）；②U0/U1/U2 统一用独立双 Adam `opt_w`/`opt_g` 并分别单独 `clip_grad_norm_`，避免联合范数裁剪把 `weight` 梯度耦合进 `gate`；③`<1e-10` 梯度自检前置条件明确为 `head == head_rollout` 起点（各比率=1），因为 U1 用 `r_branch`/`r_roll` 而 U0 用 `r_joint`，head 漂移后二者本就设计为不同目标。ADR-174 状态仍为“草案，待用户批准”。

1. **`old_lp_branch` 不能直接从 `bases[1]` 取**：
   - 草案写：“`old_lp_branch = base_branch_logp.detach()`（该行为策略在门控分支上的原始对数概率，从对应起点的 `bases[1]` 固定取出）”。
   - 代码事实：`roll_loop.py:270` 的 `bases = [self.base(x, locks, t) for t in (False, True)]` 是**未加当前 head 修正的冻结基座 `SplitActions`**（`Pilot.base` 输出）；而行为策略分布是 `trial.distribution(head_before, x, bases[1], training=True)`（见 `roll_loop.py:100–108`）。只有当 `gate == 0` 时（初始零 head）两者 `branch` 才相等；一旦第 1 局训练后 `gate != 0`，`bases[1].branch` 就不等于行为策略的 `branch`。
   - 正确取法：行为策略门控 logp 用固定行为分布 `dist_behav_before = trial.distribution(head_at_rollout, x, bases[1], training=True).branch`（即 `optimize` 中已算好的 `before[1].branch`，`old_lp` 也是由它产生的），或直接取 `sample.logp − (对应 old roll/walk cond logp)`。同理，`r_roll` 里的 `old_lp_cond` 必须取**行为策略**的条件 logp（从 `before[1].roll` 取），不能从不随行为更新的冻结基座取。
2. **U0 等价性自检 `<1e-10` 与 `mask_gradients` / `grad=None` 的交互**：
   - `TimingLearner.mask_gradients`（`scripts/adr171_split.py:54–62`，被 `DirectionLearner` 继承）规定：
     - 若 minibatch 无提示帧（`not active.any()`），把 `self.head.gate.grad = None`；
     - 因 `DirectionHead.split = True`，若 minibatch **没有任何起滚动作**（`not sample.actions[:,1].any()`），把 `self.head.weight.grad = None`。
   - PyTorch 原生 Adam 对 `param.grad is None` 的参数**直接跳过该参数本次更新**（包括 Adam 一阶/二阶动量的衰减 step）；而若梯度为**零张量 `torch.zeros_like(p)`**，Adam **仍会推进动量衰减与 bias correction**（动量项 `m` 非零时仍会推动参数移动）！
   - 因此：U1/U2 若用独立 Adam 且显式对 `I_roll` 求和（在非起滚 minibatch 上可能得到一个空和 `0` 标量，反传后 `weight.grad` 是零张量而不是 `None`），与原版 `mask_gradients` 把 `weight.grad=None` 的行为在**动量衰减**上会不一致。为保证 U1 的 `gate` 和 `mask_gradients` 语义与 U0 严格对齐，以及第 1 条梯度自检 `<1e-10` 可复现，显式分段损失反传后**必须也调用一次与原版等价的 `mask_gradients`（或对 `grad is None` 的情形把 `grad` 设为 `None`）**再 `optimizer.step()`。
3. **`gate` 的 `mask_gradients` 提示帧限制**：
   - 原版 `gate.grad` 只在 minibatch 含提示帧时被保留；如果 U1/U2 自建优化循环漏掉这一点，`gate` 会在大量非提示帧上收到额外梯度，导致与 `DirectionTrial.loss` 的行为偏离。落实第 2 条的统一 `mask_gradients` 步骤即可一并解决。
4. **R3 命名与公式不一致**（已在 [`01-pbrs-and-reward-shaping.md`](01-pbrs-and-reward-shaping.md) §4.2 用 `<1e-16` 数值证明）：
   - 草案 `R3` 从 `R1` 出发只减 `t["launch"]` 处的 `t.amount`，结果严格等于 `survival_reward − idle_pen − wall_pen`，**仍含空滚/贴墙罚**，不是草案文字写的“纯生存/受伤时间轴”。
   - 若想要真正纯生存序列，直接用 `info["survival_reward"]`；若保留现公式作为“去全部事件奖、留约束罚”的第四口径也可以，只需把名字和文字说明改准，避免 Q1 报告误读。
5. **LOEO 实验 B 中 U0/U1/U2 的比较是“离线回放策略更新”而非严格同分布 on-policy 对比**：
   - `roll_loop.py:108` 原版 `optimize` 有硬断言 `require(initial <= 1e-5, "Off-policy rollout")`，即第 1 次 `optimize` 要求当前 head 产生的 `log_prob(a)` 与落盘 `old_lp` 差 `< 1e-5`。
   - 实验 B 从初始零 head 出发，按顺序对 7 个落盘局各调一次 `optimize`：第 1 局满足该断言；但**第 2 局起，`head` 已经被第 1 局更新过，而落盘 `old_lp` 是线上第 `k` 局当时的 head 产生的**，对 U0/U1/U2 三个分支它们各自偏离线上轨迹的方向与幅度不同，**`head` 参数已不对应线上采集该局的参数**（尽管方向锚点 independent 相同，head `weight/gate` 不同）。
   - 因此如果把原 `optimize` 里的 `initial <= 1e-5` 原样复用，第 2 局起**大概率直接触发 `Off-policy rollout` 断言失败**（或者即使没超 1e-5，也是巧合同幅度）。ADR-174 草案在实验 B 已意识到“第 2 局起属于离线 PPO 回放”（并写了披露 `fraction clipped`），但没有明确写出**离线 `optimize` 必须绕过 `initial <= 1e-5` 的 on-policy 同参断言**（因为验证脚本要自己写优化循环，不复用 `roll_loop.py` 的 `optimize`，所以能绕开，但必须在单测/文档里明确：只对实验 A 起点做 `<=1e-5` 核验，对实验 B 第 2 局起改为记录 `initial_offline_logp_diff` 与 `fraction clipped`，不套用 `1e-5` 硬门禁）。
   - 同理，实验 B 第 2 局起，部分非起滚动作可能因为策略已大幅偏移而在旧轨迹上没采到某方向，使该局的 off-policy 回放更偏向“在已偏移模型下重放固定轨迹”。这不妨碍它作为受控筛选实验（预注册 LOEO 门槛照用），但解释结果时不能把它等同于实机在线跑 7 局后的因果提升。

---

## 8. 一页总结

1. `weight` 与 `gate` 在计算图上正交，联合概率上涨可以完全由 `gate` 驱动而 `P(m|roll)` 不动甚至略降——ADR-173 实测正是如此。
2. 条件方向子集基线 `(A − μ_L)/σ_L` 满足“基线不含被求梯度的方向动作”这一无偏性前提（期望梯度不变，尺度缩放），但 PPO 比率选择与 `len(I)` 分母使它成为受控代理目标，需用预注册 LOEO 判读，不能当作定理保证。
3. COMA 逐状态反事实基线需要 `Q(s, roll, m)`，而 `Learner.value` 只有 `V(s)`，离线自训 `Q_ψ` 循环自证被正确禁止。
4. U1 与 U2 之间 `gate` 严格相等有坚实的计算图与独立优化器依据（前提是统一 `mask_gradients` 与样本顺序）；U0 与 U1 之间 `gate` 不需要也不保证相等，比较方向份额 `q = exp(dist.roll)` 即可隔离门控影响。
