# 论文卡片与原文索引（14 篇，PDF 已落盘）

- 所有 PDF 均于 2026-12-26 下载自公开官方地址（13 篇 arXiv 官方 PDF，1 篇 Ng et al. 1999 伯克利官方 PDF），独占创建，已核对 `%PDF-` 文件头；PBRS PDF 另解压文本流核对了标题与三位作者，其余 13 篇核对了 arXiv 摘要页的标题、完整作者名单与版本号。
- 每篇的精确文件 SHA-256、字节数、实际下载的 arXiv 版本号（如 `1901.10995v4.pdf`）见 [`pdf_manifest.json`](pdf_manifest.json)。
- 引用中的页码/会议以官方信息为准；未核到精确页码的只写会议与年份，不编页码。
- 编号 `P1–P14` 在本专题各笔记中通用。

---

## 总览对照表

| 编号 | 简称 | 作者与年份 | 发表/版本状态 | 本地 PDF | 直接解释的本项目问题 |
|---|---|---|---|---|---|
| P1 | Go-Explore | Ecoffet, Huizinga, Lehman, Stanley, Clune (2019/2021) | arXiv:1901.10995（本地 v4）；Nature 2021 改名 *First return, then explore* | [PDF](pdf/go_explore_1901.10995.pdf) | 撞到好动作却无法固化成稳定策略：先解后鲁棒化 |
| P2 | SIL | Oh, Guo, Singh, Lee (ICML 2018) | 同行评审，PMLR 80: 3878–3887 | [PDF](pdf/sil_1806.05635.pdf) | 只模仿自己过去的高回报动作，区分于早期真人外部 BC |
| P3 | AWR | Peng, Kumar, Zhang, Levine (2019) | arXiv:1910.00177 预印本（本地 v3） | [PDF](pdf/awr_1910.00177.pdf) | 用优势指数加权做加权回归，压低负优势样本权重 |
| P4 | CRR | Wang, Novikov, Żołna, Springenberg, Reed, Shahriari, Siegel, Merel, Gulcehre, Heess, de Freitas (NeurIPS 2020) | 同行评审，NeurIPS 33: 7768–7778 | [PDF](pdf/crr_2006.15134.pdf) | 用 critic 优势二值/指数过滤离线坏动作；同时警示离线 Q 外推不可靠 |
| P5 | Primacy Bias | Nikishin, Schwarzer, D'Oro, Bacon, Courville (ICML 2022) | 同行评审 | [PDF](pdf/primacy_bias_2205.07802.pdf) | 旧参数过拟合早期经验、后续学习受阻；重置末层 + replay 保数据 |
| P6 | Plasticity Injection | Nikishin, Oh, Ostrovski, Lyle, Pascanu, Dabney, Barreto (NeurIPS 2023) | 同行评审（Spotlight），arXiv:2305.15555（本地 v2） | [PDF](pdf/plasticity_injection_2305.15555.pdf) | 不改变初始预测、不增加可训练参数数地恢复网络可塑性 |
| P7 | Action Factorization / VDN-PPO | Flavin, Sen (2026-06-25) | **arXiv:2606.26574v1 新预印本，未经同行评审** | [PDF](pdf/action_factorization_2606.26574.pdf) | 多头 PPO 共享全局 GAE 导致跨头信用噪声；分支 critic 与分层自回归策略 |
| P8 | COMA | Foerster, Farquhar, Afouras, Nardelli, Whiteson (AAAI 2018) | 同行评审（Outstanding Student Paper Award） | [PDF](pdf/coma_1705.08926.pdf) | 反事实基线：固定其他维度，只边缘化当前子动作；基线必须依赖动作无关项 |
| P9 | BDQ | Tavakoli, Pardo, Kormushev (AAAI 2018) | 同行评审 | [PDF](pdf/bdq_1711.08946.pdf) | 共享决策模块 + 每维独立分支优势流与分支内 argmax |
| P10 | PBRS | Ng, Harada, Russell (ICML 1999) | 同行评审，ICML pp. 278–287 | [PDF](pdf/pbrs_ng1999_icml.pdf) | 只有 `F=γΦ(s')−Φ(s)` 对任意 MDP 保证最优策略不变；非势差按次发券可被刷 |
| P11 | RPL | Silver, Allen, Tenenbaum, Kaelbling (2018) | arXiv:1812.06298（本地 v2） | [PDF](pdf/residual_policy_learning_1812.06298.pdf) | 冻结手工/基础策略，只学零初始化的有界残差接管 |
| P12 | Residual RL | Johannink, Bahl, Nair, Luo, Kumar, Loskyll, Ojea, Solowjow, Levine (ICRA 2019) | 同行评审，arXiv:1812.03201（本地 v2） | [PDF](pdf/residual_rl_johannink_1812.03201.pdf) | 冻结控制器 + 学习残差动作；与冻结 `walk` 分支保走路能力相关 |
| P13 | PPO | Schulman, Wolski, Dhariwal, Radford, Klimov (2017) | arXiv:1707.06347（本地 v2） | [PDF](pdf/ppo_1707.06347.pdf) | clipped surrogate、ratio、`approx_kl` 门禁与 `clip_range=0.1` 的理论来源 |
| P14 | GAE | Schulman, Moritz, Levine, Jordan, Abbeel (ICLR 2016) | 同行评审，arXiv:1506.02438（本地 v6） | [PDF](pdf/gae_1506.02438.pdf) | `λ=0.95, γ=1.0` 下优势如何把远期/邻步奖励回灌给更早动作 |

---

## 分组详卡

### A 组：把“自己偶然做对的动作”固化下来（对应“独立组撞到 10 次，关探索 0 起滚”）

#### P1 · Go-Explore: a New Approach for Hard-Exploration Problems
- **出处与链接**：Ecoffet et al., arXiv:1901.10995（本地为 v4，2021-02-26 修订）。期刊扩展版：*First return, then explore*, **Nature 590, 580–586 (2021)**, DOI [10.1038/s41586-020-03157-9](https://doi.org/10.1038/s41586-020-03157-9)。arXiv 页面：https://arxiv.org/abs/1901.10995
- **核心问题（注意 Nature 版精确术语）**：困难探索的两个核心障碍是 **detachment**（agent 忘记如何回到曾经到过的有前景状态）与 **derailment**（从该状态出发探索后偏离、未能先回到该状态再探索），而不仅仅是“奖励太稀疏”。
- **核心机制**：
  1. **第一阶段（探索 / solve）**：显式保存有前景的“状态/格子”档案（archive），显式返回（return）到这些状态（模拟器精确 reset 或 goal-conditioned 策略），再从该状态做新颖性探索，把成功轨迹存下来。
  2. **第二阶段（鲁棒化 / robustify）**：用模仿学习（如 DAgger 式）把第一阶段找到的成功轨迹训成从头开始也能稳定到达目标的鲁棒策略。
- **与本项目的对应（[E]+[P]）**：ADR-173 独立组 8 局训练撞出 10 次有效穿弹、25 次穿弹（其中 12 次匹配起滚威胁弹），但末次模型在 10 个成功起滚动作上的联合概率均值仅从 **4.23% → 4.62%**，关探索确定性 4 局 **0 起滚**。这正是“第一阶段采到了解，但没完成第二阶段鲁棒化”。
- **适用边界（必须写清）**：
  - 原版 Go-Explore 第一阶段依赖**模拟器精确状态回滚（deterministic reset）**；ETG 弹幕与战斗过程存在随机性、且实机没有精确回滚接口，因此不能照搬“回滚状态反复刷”，只能借用其**“先收集自身好轨迹、再用模仿目标鲁棒化”**的第二半思想——这正是 SIL 路线。
  - **不要混淆外部演示 BC 与自模仿**：项目 ADR-066~073 的 BC/DAgger 负结果模仿的是**真人外部策略**的状态-动作分布，与当前底模（继承自 ADR-111 BC → ADR-144/145/149）不在同一状态流形和动作风格上；Go-Explore 第二阶段和 SIL 模仿的是**策略自身在当前双红房间亲手做到的动作**。

#### P2 · Self-Imitation Learning (SIL)
- **出处与链接**：Junhyuk Oh, Yijie Guo, Satinder Singh, Honglak Lee. ICML 2018, PMLR 80: 3878–3887. arXiv:1806.05635. https://arxiv.org/abs/1806.05635
- **核心机制（标准形式，[P]）**：维护经验回放缓冲池，对缓冲中“过去实际获得的回报高于当前状态价值估计”的样本做监督式自模仿：
  - 策略损失项（最大化）：`L_SIL_policy = - E_{(s,a,R)~D} [ log π_θ(a|s) · max(0, R - V(s)) ]`（部分变体对 `max(0, R-V)` 再截断 `max(0, min(R-V, τ))` 或直接用指示权重 `1{R - V > 0}`）。
  - 价值损失项（原文配套）：`L_SIL_value = E [ max(0, R - V_θ(s))^2 ]`（只把价值往历史更高回报方向抬）。
  - 原文同时给出了把 SIL 叠加到 **PPO** 上的验证。
- **与本项目的对应**：ADR-174 **U2** 借用的是 SIL 的**筛选 + 自模仿**思想，但做了两处关键收窄：
  1. 筛选条件写死为 `clean=True`（完整落地检查窗口 0 伤害、0 接触、未终局且匹配原威胁弹）且 `A^{R1} > 0`（剥离穿弹券后的优势为正）；
  2. 损失写为 `- mean_{j∈J} log P(m_j | roll, s_j)`（`dist.roll`，**条件方向对数概率**），而不是联合 `log P(m, roll)`。因此它不直接往 `gate`（总起滚意愿）梯度里注入模仿推力。
- **适用边界**：
  - 原版 SIL 模仿联合动作并作用于所有正优势样本（不限于“干净穿弹”），同时训练价值头；ADR-174 U2 冻结 `value`、冻结 `walk`、不动 `gate` 参数，是**条件方向版的改造目标 [PP]**，其跨局泛化效果必须靠 LOEO 实测，不能引用原论文结果背书。
  - 若 10 个干净样本在 8 个方向上的几何模式互不相似（例如有时向左穿、有时向右穿，取决于当帧位置与弹速），共享同一个 6 维线性 `weight` 头去同时拟合这些互斥方向，可能出现“方向平均化/竞争抵消”，这也是 `top_direction_mean <= 0.60` 与 LOEO 排名判据存在的原因。

#### P3 · Advantage-Weighted Regression (AWR)
- **出处与链接**：Xue Bin Peng, Aviral Kumar, Grace Zhang, Sergey Levine. arXiv:1910.00177（预印本，本地 v3）。https://arxiv.org/abs/1910.00177 （注：常被口头归入离线 RL 代表作，原文引用形式为 arXiv 预印本；CRR 正文亦如此引用。）
- **核心机制（[P]）**：策略目标为优势加权的最大似然（最小化负加权对数似然）：
  `L_AWR(θ) = - E_{(s,a)~D} [ exp(A(s,a) / β) · log π_θ(a|s) ]`
  其中 `β` 为温度系数；critic 用 TD 回归训练。指数权重让 `A` 大的样本呈指数级主导，同时非正优势样本并未被完全丢弃（只是权重很小）。
- **与本项目关系**：和 SIL（阈值截断 `max(0,A)`）同属“少听负样本、多听高优势样本”的加权模仿族。若未来 U2 中二值 `clean ∧ A>0` 过滤损失过多信息，AWR 的平滑指数权重（配合 `clip(exp(A/β), 0, w_max)` 防爆）是备选；但指数权重同样会放大优势估计误差，所以在 ADR-174 阶段不引入、不并列调参，避免事后挑选。

#### P4 · Critic Regularized Regression (CRR)
- **出处与链接**：Ziyu Wang et al. NeurIPS 2020, vol. 33, pp. 7768–7778. arXiv:2006.15134（本地 v3）。https://arxiv.org/abs/2006.15134
- **核心机制（[P]）**：离线 RL 中 actor 采用 critic 过滤的行为克隆：
  `L_CRR = - E_{(s,a)~D} [ f(A(s,a)) · log π(a|s) ]`
  其中 `f` 取二值指示（binary：`1{A>0}` 或 `1{Q(s,a) > Q(s, π(s))}`）或指数 `exp(A/β)` 截断。论文核心论点是用 critic（而非纯回报差）在离线固定数据集上筛掉分布外坏动作。
- **适用边界（对本项目反而是一记警钟）**：
  - CRR 原文 Reviewer 与正文均强调：**离线设定下自举（bootstrapping）拟合的 `Q` 对未观测动作会过度乐观、外推误差会累积**。CRR 的大网络实验仍需要谨慎设计价值函数与过滤形式。
  - 本项目只有 10 个主验证床 clean 样本、且 `Learner.value` 只有 `V(s)` 没有 `Q(s,a)`。因此 CRR 既支持“用优势过滤坏动作”（U2 的筛选直觉），也支持 ADR-174 禁止“自己离线拟合神经网络 `Q_ψ` 再把它的差值当反事实真值”的决定（[E] 代码依据：`python/etg_gym/roll_loop.py:56` 附近 `self.value` 为纯状态网络）。

---

### B 组：旧权重惯性、可塑性损失与残差接管（对应“旧权重一直干扰翻滚概率”）

#### P5 · The Primacy Bias in Deep Reinforcement Learning
- **出处与链接**：Evgenii Nikishin, Max Schwarzer, Pierluca D'Oro, Pierre-Luc Bacon, Aaron Courville. ICML 2022. arXiv:2205.07802（本地 v1）。https://arxiv.org/abs/2205.07802 ；作者代码：https://github.com/evgenii-nikishin/rl_with_resets
- **核心发现（[P]）**：在含 replay buffer 的深度 RL 中，网络会过度拟合**早期**收集的数据（首因偏差），损害后续对新数据的拟合与探索。论文展示了一个标志性对照：把旧 agent 已经收集到的数据交给一个**新随机初始化的网络**（配合原 replay buffer）训练，表现明显优于继续在旧网络参数上训练。
- **提出的解法**：周期性**重置网络最后若干层**的参数，同时**保留 replay buffer 中的经验数据**来重训这些层（reset last layers + replay），从而清除参数惯性但不丢失数据知识。
- **与本项目的对应与边界**：
  - 对应现象：底模链路从 ADR-111 真人 BC 一路到 ADR-144/145/149，旧网络 logits 里始终携带 `move` 先验（`SplitActions.from_legacy` 中 `roll = move[:,1:] + button[:,1:,1]`，见 [evidence E4](../evidence/README.md)）。ADR-173 只把 `DirectionHead` 的 6 个新 `weight` 置零，并没有消除 `base.roll` 的旧方向偏好（inherit 组），且冻结的编码特征本身也是旧分布上学出的。
  - **边界一（算法设定不同）**：原文机制围绕高 replay 比的 off-policy 训练与重置后靠 replay 恢复；我们是每局一次 `optimize` 的 on-policy PPO，无大 replay 池可供重置后重训，**不能直接照搬“周期性重置 head”**（重置只会丢掉刚学到的 7 个参数）。
  - **边界二（区分“参数惯性”与“显式先验注入”）**：本项目的 `base.roll` 是显式加进策略结构的旧先验项，旧权重影响新翻滚概率有**确定性的算术通路**（logit 相加），无需借助 Primacy Bias 假说就能解释；Primacy Bias 只是解释“为什么冻结旧特征提取器可能也学不动新映射”的辅助视角。

#### P6 · Deep Reinforcement Learning with Plasticity Injection
- **出处与链接**：Evgenii Nikishin, Junhyuk Oh, Georg Ostrovski, Clare Lyle, Razvan Pascanu, Will Dabney, André Barreto. NeurIPS 2023 (Spotlight). arXiv:2305.15555（本地 v2）。https://arxiv.org/abs/2305.15555
- **核心机制（已按原文 §4 核对精确公式）**：设原网络（头）为 `h_θ(x)`，将参数 `θ` 冻结；另采一套同规模随机初始化参数 `θ'` 复制两份 `θ'_1, θ'_2`（初始 `θ'_1 = θ'_2`），只训练 `θ'_1`，永久冻结 `θ'_2`：
  `h_injected(x) = h_θ(x)（冻结） + h_{θ'_1}(x)（训练） − h_{θ'_2}(x)（冻结）`
  - 初始时后两项严格相消 → **初始预测逐位不变**（不像 hard reset 那样造成性能骤降）；
  - **可训练参数数量不变**：原本训练的 `θ` 被冻结，改由等规模的 `θ'_1` 接受训练（注意：**总参数量会增加**，因为多存了冻结的旧头和 `θ'_2`）；
  - 若编码器 `φ(x)` 未冻结，则对冻结头反传时**编码器梯度不被截断**（原文明确说明）；在论文实验中将该干预施加于头部。
- **与本项目的对应与边界**：
  - ADR-173 独立组的 `DirectionHead`（`weight=0, gate=0` 零初始化，叠加在 anchor 上）在“零初始残差不改变初始策略输出”这一点上与 Plasticity Injection 有形似之处；但 ADR-173 独立组额外把方向锚点 `base.roll` 替换成了均匀 `log(1/8)`（**初始条件方向输出从旧的非均匀分布变成了均匀分布**，并不是“保持旧预测不变”！），而且只给 6 个手工标量特征做线性头，编码器完全冻结、无新神经元通路，因此并不是真正的 Plasticity Injection。
  - 若未来要走 P6 的完整思路，应是在保留底模预测的同时注入新的可训练残差通路并允许特征非线性组合，而不是在 6 个固定几何标量上继续拧线性权重——这是论文给出的结构性启发，不是本项目已验证结论。

#### P11 · Residual Policy Learning (RPL)
- **出处与链接**：Tom Silver, Kelsey Allen, Josh Tenenbaum, Leslie Kaelbling. arXiv:1812.06298（本地 v2）。https://arxiv.org/abs/1812.06298
- **核心机制（[PP]）**：冻结一个不可微或固定的基础控制器 `π_base(s)`，在其动作上叠加由 RL 学习的残差策略 `π_Δ(s)`：`a = π_base(s) + α · π_Δ(s)`（常配合 `tanh` 限幅残差幅度）。基础控制器负责提供合理的全局结构，残差只负责局部纠偏，避免从零破坏基础能力。
- **与本项目关系**：ADR-173 冻结条件步行 `walk` 与冻结底模 `train06`、仅学方向与门控残差，本质上已是残差策略结构。局限在于：当基础策略给出的**方向条件先验本身有强偏置**时（如 `base.roll` 强烈偏向某几个方向），小幅有界残差或线性 logit 修正需要很大的 `weight` 才能把概率翻转过来；且残差学习的是“纠偏”而不是替代基础策略的全局重规划。

#### P12 · Residual Reinforcement Learning for Robot Control
- **出处与链接**：Tobias Johannink et al. ICRA 2019. arXiv:1812.03201（本地 v2）。https://arxiv.org/abs/1812.03201
- **核心机制（[P]）**：与 P11 同期独立提出“固定控制器 `f(s)` + 学习残差 `g(s)`”：`u = f(s) + g(s)`，并系统展示了在接触密集、动力学复杂的机器人任务上，残差 RL 比纯从零 RL 更快更稳；同时指出残差与基控制器叠加在探索噪声下可能导致危险动作，需要约束探索范围。
- **与本项目关系**：支持“保住冻结 `walk` 与底模，不要清空步行网络”的安全保守路线（与 ADR-173 报告结论一致）。注意我们冻结的是条件步行 `walk`（方向上的步行分布），**`gate`（走/滚分配）仍由 `shift_gate` 学习**，所以“保留走路”与“敢不敢在该走时走、该滚时滚”是两回事，门控信用不能跟着方向头一起糊涂更新。

---

### C 组：分解动作空间的信用分配、反事实基线与决策规则（对应“方向份额学不动、分摊后落后”）

#### P7 · Revisiting Action Factorization for Complex Action Spaces（含 VDN-PPO / PPO-MIX）
- **出处与链接**：Timothy Flavin, Sandip Sen（The University of Tulsa）. arXiv:2606.26574v1，提交于 2026-06-25。https://arxiv.org/abs/2606.26574
- **状态警示**：**2026 年新预印本，未经长期同行评审**。可作方法设计与假设来源，不可当成已确立共识引用。
- **研究内容（已核对 arXiv HTML 原文公式）**：在 3 类算法（PPO、SAC、DQN）× 6 类分解（independent、shared encoder、VDN、QPLEX、Joint、Auto-Regressive）× 4 个轻量环境上横向比较。针对 PPO 提出分支 critic（branching critic）：
  1. **Q 分解与优势流零均值化**：`Q_φ(s,a) = V_φ(s) + Σ_{h=1..H} A_{φ,h}(s, a_h)`，并约束 `E_{a_h~π_h}[A_{φ,h}(s,a_h)] = 0`，使得 `V_φ(s)` 估计 `V^π(s)`。
  2. **V-only TD 残差拟合**：`δ^V_t = r_t + γ V_φ(s_{t+1}) − V_φ(s_t)`，critic 损失为 `(Σ_h A_{φ,h}(s_t,a_{h,t}) − δ^V_t)^2 / 2`（注意这是 critic 损失，原文正文未写出完整的 PPO clipped actor 公式）。
  3. **VDN-PPO 优势分配**：定义重要性范围 `I_h(s) = max_a A_{φ,h}(s,a) − min_a A_{φ,h}(s,a)`，归一化权重 `w_h^α(s) = I_h(s)^α / Σ_k I_k(s)^α`（`α∈[0,1]` 训练退火，`α=0` 时均匀 `1/H`；权重按 stop-gradient 处理）。第 `h` 头优势为：
     `Â^{(h)}_t = Σ_{l=0}^{T-t-1} (γλ)^l · w_h^α(s_{t+l}) · δ^V_{t+l}`
     - 因为 `Σ_h w_h^α(s) = 1` 且权重只依赖状态，**恒有 `Σ_h Â^{(h)}_t = Â^{GAE}_t`**（在原文给定条件下联合梯度保持无偏）；
     - 方差以 `(w_h^α)^2` 缩放，agency 低的头分到的梯度方差被压低。
  4. **PPO-MIX**：用单调混合网络 `f_mix`（QPLEX 式，hypernetwork 生成非负权重）替代简单求和，权重 `w_h^mix(s,a)` 依赖 `(s, a)`，由 mixer 局部梯度乘以各头优势归一化得到；原文明确指出 **action-dependent 权重会产生 `Cov(w, δ^V) ≠ 0` 偏差**，换来对强耦合子动作的非线性表达。
  5. **Auto-Regressive (AR)**：策略链式分解 `π(a|s) = Π_h π_h(a_h | s, a_{<h})`，按顺序采样（推理串行）。
- **对本项目最重要的精确对照（纠正先前口头简化）**：
  - VDN-PPO 中第 `h` 头的 GAE 仍是**共享标量 TD 残差 `δ^V` 的加权和**（权重只随状态变，对给定状态的所有子动作一视同仁），并**没有**把“起滚方向 `m`”的反事实边际收益从“该不该滚”中剥离出来。
  - 真正接近“方向信用独立于时机信用”的是 COMA 式反事实基线或 ADR-174 的方向子集优势分离（见 `theory/02`），而 P7 给我们的是：① 分支 critic 分解架构参照；② `agency`（影响幅度）随状态变化的思想；③ AR 顺序分解的实证参照。
- **论文结果摘要边界**：论文报告 Auto-Regressive 整体最高、branching dueling 性价比均衡、原生连续 SAC 在更高算力下更强；这些是 4 个轻量环境上的经验结论，且第三方自动评审也指出其新环境对状态依赖的区分度有限。不能直接外推到 ETG 双红房间。

#### P8 · Counterfactual Multi-Agent Policy Gradients (COMA)
- **出处与链接**：Jakob Foerster, Gregory Farquhar, Triantafyllos Afouras, Nantas Nardelli, Shimon Whiteson. AAAI 2018 (Outstanding Student Paper Award). arXiv:1705.08926. https://arxiv.org/abs/1705.08926 ；牛津公开 PDF：https://www.cs.ox.ac.uk/people/shimon.whiteson/pubs/foersteraaai18.pdf
- **核心公式（[P]，多智能体原文形式）**：中心化 critic 估计 `Q(s, u)`（联合动作 `u=(u_1,...,u_n)`），第 `a` 个智能体的反事实优势为：
  `A^a(s, u) = Q(s, u) − Σ_{u'_a} π_a(u'_a | τ_a) · Q(s, (u_{-a}, u'_a))`
  即固定其他智能体动作 `u_{-a}` 不变，把本智能体的动作按当前策略边缘化。
- **为什么无偏（[T]，基线定理）**：基线项 `Σ_{u'_a} π_a(u'_a|τ_a) Q(s,(u_{-a},u'_a))` 的数值依赖于固定后的其他动作与被求梯度的本智能体动作采样分布参数无关（在标准策略梯度期望 `E_{u~π}` 下，对单个边缘化变量求期望），有 `Σ_{u'_a} π_a(u'_a|τ_a) ∇_{θ_a} log π_a(u'_a|τ_a) = ∇_{θ_a} Σ π_a = 0`，故基线期望梯度为 0，不改变策略梯度期望、只降方差。
- **迁移到单智能体因子分解策略（推导见 `theory/02`）**：
  - 把 `(m, b)` 看作两个“子智能体”：`b∈{0,1}` 是时机分支，`m∈{1..8}` 是起滚方向（`b=0` 时 `m` 走 `walk`）。若只边缘化方向 `m` 而固定 `b=1`，理论上的纯方向优势是 `A_dir(s, roll, m) = Q(s, roll, m) − Σ_{m'} P(m'|roll, s) Q(s, roll, m')`。
  - **本项目的硬限制（[E]）**：`Learner.value` 只输出 `V(s)`，固定落盘轨迹里**没走过的方向没有回报标签**。离线自己拟合 `Q_ψ` 再用 `Q_ψ` 差值证明方向学得对，属于循环自证。因此 ADR-174 不计算伪造的 COMA `Q` 差值，而改用在期望意义下基线为零的方向子集基线化（U1）与门控隔离的条件方向自模仿（U2）。

#### P9 · Action Branching Architectures for Deep Reinforcement Learning (BDQ)
- **出处与链接**：Arash Tavakoli, Fabio Pardo, Petar Kormushev. AAAI 2018. arXiv:1711.08946. https://arxiv.org/abs/1711.08946
- **核心机制（[P]）**：
  - 共享决策模块（shared decision module）编码潜在状态表征 `z = φ(s)`，协调各动作维度，避免完全独立的头之间失去协调；
  - 每个动作维度 `d` 一条独立分支，分支内用 Dueling DDQN 聚合：`Q_d(s, a_d) = V(s) + (A_d(s, a_d) − (1/|A_d|) Σ_{a'_d} A_d(s, a'_d))`；
  - **动作选择在每个分支内独立取 argmax**：`a_d = argmax_{a'_d} Q_d(s, a'_d)`，而不是对所有 `Π_d |A_d|` 个组合的全局 Q 值取 argmax（组合数从指数级降为网络输出数线性级 `N × n_d`）；TD 损失对各分支取平均并按 `1/(N+1)` 缩放。
- **与本项目的关系与精确区分**：
  - **相似**：把“选哪个方向”与“选哪个子动作域”放到分支内比较，避免 8 个方向摊薄后与单一集中动作比联合概率。
  - **不同（不能混为一谈）**：① BDQ 是 value-based Dueling DQN 架构，不是 PPO actor 损失；② BDQ 的分支代表动作向量的不同维度（每个维度都必选且维度间无主次），而我们的 `b`（走/滚）与 `m`（方向）具有**条件层级语义**（`m` 的取值空间在 `b=0` 与 `b=1` 下含义不同，`b=0` 还有第 9 个停步动作）；③ 在我们的策略上机械照搬“分支内 argmax”对应的是 **D1 分层顺序 argmax**（先 `argmax_b P(b|s)`，再在对应分支取 `argmax_m P(m|b,s)`），它与 D0（17 个联合概率全局 argmax）的差别及误滚风险详见 `theory/03` 第 4 节——**不能未经离线固定帧验证就默认 D1 优于 D0**。

---

### D 组：奖励塑形不变性与基础优化目标

#### P10 · Policy Invariance Under Reward Transformations: Theory and Application to Reward Shaping (PBRS)
- **出处与链接**：Andrew Y. Ng, Daishi Harada, Stuart Russell. Proceedings of the 16th International Conference on Machine Learning (ICML), 1999, pp. 278–287. 作者机构官方 PDF：https://people.eecs.berkeley.edu/~russell/papers/icml99-shaping.pdf （本地 PDF 已核对标题与三位作者）。
- **定理 1（充分性与弱必要性，[T]）**：
  - 形式：附加塑形项 `F(s, a, s') = γ Φ(s') − Φ(s)`（势 `Φ` 只依赖状态；若依赖动作需满足额外条件，经典 PBRS 用纯状态势）。在终端/吸收状态处取 `Φ = 0`。
  - **充分性**：若 `F` 为势差形式，则原 MDP `M` 与新 MDP `M'=(S,A,T,γ,R+F)` 的最优策略集合完全相同，且 `Q^*_{M'}(s,a) = Q^*_M(s,a) − Φ(s)`（`V^*_{M'}(s) = V^*_M(s) − Φ(s)`）。
  - **弱逆命题（necessity 的精确含义）**：如果 `F` **不**具有这种势差形式，那么**存在某个 MDP**（与 `F` 共享状态动作空间及 γ），使得该塑形改变其最优策略。这**不是**说对某一个特定的当前环境，任何非势差塑形都必然改变最优策略。
  - **γ=1 时的正则条件**：奖励有界，且存在一个吸收状态 `s0`（不产生奖励），使**每个合法策略（proper policy）都以概率 1 到达该吸收状态**；此时可取 `Φ(s0)=0`。对无限状态空间通常还要求 `Φ` 有界。若终止状态 `Φ(s_T) ≠ 0`，沿轨迹的塑形总和剩下 `γ^T Φ(s_T) − Φ(s_0)`，可能随到达终止的时间与终止状态身份变化，从而破坏不变性。
- **证明核心（望远镜求和）**：对任意轨迹 `s_0→s_1→…→s_T`，
  `Σ_{t=0}^{T-1} γ^t [γ Φ(s_{t+1}) − Φ(s_t)] = γ^T Φ(s_T) − Φ(s_0)`。
  终端势为 0 时恒等于常数 `−Φ(s_0)`，与路径无关；因此**沿任何状态循环一圈获得的净势差奖励为 0**，骑自行车绕圈刷分不可能获利。
- **与本项目的直接对应（详见 `theory/01`）**：
  - `cross_potential_bonus` 按“起滚事件次数 + 当帧几何质量”给 `0.5 * C * safe`（上限 10 次），它是**事件奖励而非相邻状态势差**，且一次性从环境中领券后状态势函数并未做相应扣减，属于非势差塑形。
  - 实证对应（[E]）：ADR-158 已离线证明非势差潜力分使未穿弹/受伤动作优势由负转正（最高单例从 `−0.08281` 翻为 `+0.30975`）；ADR-146 前 13 局在按次发券下非威胁插件起滚 1441 次、威胁起滚占比降至 8.27%（后因门禁工程 bug 中止，详见证据台账 E3 的因果限制说明）。

#### P13 · Proximal Policy Optimization Algorithms (PPO)
- **出处与链接**：John Schulman, Filip Wolski, Prafulla Dhariwal, Alec Radford, Oleg Klimov. arXiv:1707.06347（本地 v2）。https://arxiv.org/abs/1707.06347
- **核心目标（标准 clipped surrogate，[P]）**：
  `L^CLIP(θ) = E_t [ min( r_t(θ) Â_t, clip(r_t(θ), 1−ε, 1+ε) Â_t ) ]`，其中 `r_t(θ) = π_θ(a_t|s_t) / π_{θ_old}(a_t|s_t)`，本项目代码里取负做最小化（`roll_trial.py:112`）。
- **本项目对应参数（[E]）**：`clip_range=0.1`（注意原文经典默认常为 0.2，本项目收窄为 0.1）、`n_epochs=3`、`batch_size=128`、`lr=2.5e-5`、`eps=1e-5`、minibatch 近似 KL 门禁 `1.5*target_kl = 0.0045`、单局 `raw_kl / train_kl <= 0.003`（`EPISODE_KL=0.003`，本档案不提议改动任何一项）。
- **离线回放注意**：PPO 的无偏策略梯度依赖采样分布为 `π_{θ_old}`。ADR-174 实验 B（LOEO）第 1 局起点与线上采集参数一致（`ratio` 误差 <1e-5），但第 2 局起在落盘 `old_lp` 上做 7 局顺序回放，样本行为策略与新参数已不同——因此属于**以落盘 `old_lp` 为行为分母的离线 PPO 回放**，必须披露 `fraction clipped`，不能把回放更新当成严格 on-policy 梯度证明。

#### P14 · High-Dimensional Continuous Control Using Generalized Advantage Estimation (GAE)
- **出处与链接**：John Schulman, Philipp Moritz, Sergey Levine, Michael Jordan, Pieter Abbeel. ICLR 2016. arXiv:1506.02438（本地 v6）。https://arxiv.org/abs/1506.02438
- **核心公式（[T]/[P]）**：定义 TD 残差 `δ_t = r_t + γ V(s_{t+1}) − V(s_t)`（终止时 `V(s_{t+1})=0`），GAE 优势为：
  `Â^{GAE(γ,λ)}_t = Σ_{l=0}^{∞} (γ λ)^l δ_{t+l}`。
  - 展开后等价于不同 k 步优势 `Â^{(k)}` 的指数加权平均，用于在**偏差（bias，受 `V` 函数逼近误差影响）与方差（variance）之间权衡**；
  - 单步奖励 `r_j` 对第 `i` 步优势（`i ≤ j`）的线性系数为 `(γ λ)^{j-i}`（在无终止截断的同一轨迹段内）。本项目 `γ=1.0, λ=0.95`，所以系数就是 **`0.95^{j-i}`**。
- **为什么重要**：这解释了为什么 `cross_potential_bonus` 虽然只记在起滚帧，却会影响它之前 1~10 帧步行/停步动作的优势，也解释了为什么 ADR-158 中“下一滚动作”会继承上一滚确认奖励的正贡献（详见 `theory/01` 第 4 节与 [E2](../evidence/README.md)）。

---

## BibTeX 备查

```bibtex
@article{ecoffet2021first,
  title={First return, then explore},
  author={Ecoffet, Adrien and Huizinga, Joost and Lehman, Joel and Stanley, Kenneth O. and Clune, Jeff},
  journal={Nature}, volume={590}, pages={580--586}, year={2021},
  doi={10.1038/s41586-020-03157-9}
}
@misc{ecoffet2019goexplore,
  title={Go-Explore: a New Approach for Hard-Exploration Problems},
  author={Ecoffet, Adrien and Huizinga, Joost and Lehman, Joel and Stanley, Kenneth O. and Clune, Jeff},
  year={2019}, eprint={1901.10995}, archivePrefix={arXiv}
}
@inproceedings{oh2018self,
  title={Self-Imitation Learning},
  author={Oh, Junhyuk and Guo, Yijie and Singh, Satinder and Lee, Honglak},
  booktitle={ICML}, pages={3878--3887}, year={2018}
}
@article{peng2019awr,
  title={Advantage-Weighted Regression: Simple and Scalable Off-Policy Reinforcement Learning},
  author={Peng, Xue Bin and Kumar, Aviral and Zhang, Grace and Levine, Sergey},
  journal={arXiv preprint arXiv:1910.00177}, year={2019}
}
@inproceedings{wang2020crr,
  title={Critic Regularized Regression},
  author={Wang, Ziyu and Novikov, Alexander and Zolna, Konrad and Springenberg, Jost Tobias and Reed, Scott and Shahriari, Bobak and Siegel, Noah and Merel, Josh and Gulcehre, Caglar and Heess, Nicolas and de Freitas, Nando},
  booktitle={NeurIPS}, volume={33}, pages={7768--7778}, year={2020}
}
@inproceedings{nikishin2022primacy,
  title={The Primacy Bias in Deep Reinforcement Learning},
  author={Nikishin, Evgenii and Schwarzer, Max and D'Oro, Pierluca and Bacon, Pierre-Luc and Courville, Aaron},
  booktitle={ICML}, year={2022}
}
@inproceedings{nikishin2023plasticity,
  title={Deep Reinforcement Learning with Plasticity Injection},
  author={Nikishin, Evgenii and Oh, Junhyuk and Ostrovski, Georg and Lyle, Clare and Pascanu, Razvan and Dabney, Will and Barreto, Andre},
  booktitle={NeurIPS}, year={2023}
}
@article{flavin2026factorization,
  title={Revisiting Action Factorization for Complex Action Spaces},
  author={Flavin, Timothy and Sen, Sandip},
  journal={arXiv preprint arXiv:2606.26574}, year={2026}
}
@inproceedings{foerster2018coma,
  title={Counterfactual Multi-Agent Policy Gradients},
  author={Foerster, Jakob and Farquhar, Gregory and Afouras, Triantafyllos and Nardelli, Nantas and Whiteson, Shimon},
  booktitle={AAAI}, year={2018}
}
@inproceedings{tavakoli2018bdq,
  title={Action Branching Architectures for Deep Reinforcement Learning},
  author={Tavakoli, Arash and Pardo, Fabio and Kormushev, Petar},
  booktitle={AAAI}, year={2018}
}
@inproceedings{ng1999policy,
  title={Policy invariance under reward transformations: Theory and application to reward shaping},
  author={Ng, Andrew Y. and Harada, Daishi and Russell, Stuart},
  booktitle={ICML}, pages={278--287}, year={1999}
}
@article{silver2018rpl,
  title={Residual Policy Learning},
  author={Silver, Tom and Allen, Kelsey and Tenenbaum, Josh and Kaelbling, Leslie},
  journal={arXiv preprint arXiv:1812.06298}, year={2018}
}
@inproceedings{johannink2019residual,
  title={Residual Reinforcement Learning for Robot Control},
  author={Johannink, Tobias and Bahl, Shikhar and Nair, Ashvin and Luo, Jianlan and Kumar, Avinash and Loskyll, Matthias and Ojea, Juan Aparicio and Solowjow, Eugen and Levine, Sergey},
  booktitle={ICRA}, year={2019}
}
@article{schulman2017ppo,
  title={Proximal Policy Optimization Algorithms},
  author={Schulman, John and Wolski, Filip and Dhariwal, Prafulla and Radford, Alec and Klimov, Oleg},
  journal={arXiv preprint arXiv:1707.06347}, year={2017}
}
@inproceedings{schulman2016gae,
  title={High-Dimensional Continuous Control Using Generalized Advantage Estimation},
  author={Schulman, John and Moritz, Philipp and Levine, Sergey and Jordan, Michael and Abbeel, Pieter},
  booktitle={ICLR}, year={2016}
}
```
