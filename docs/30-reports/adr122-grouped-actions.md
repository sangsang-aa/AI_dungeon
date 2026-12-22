# ADR-122 开源项目与动停分组的离线对照

2026-12-22。结论是保留原策略，暂不把“移动概率过半就起步”接入游戏。该规则补回了留出录像中 12 个漏起步决策，却在真人遇险仍等待的 24 帧中动了 23 帧。不同帧可以来自同一段停步，不能将这些数字理解为独立受伤次数。

## 哪些公开实现有用

以下项目均标注 MIT。查阅了源码，没有引入第三方代码或运行第三方训练。未找到在《挺进地牢》上验证过这类停步修复的公开实现。

| 项目与源码 | 核对结果 | 对本项目的意义 |
|---|---|---|
| [Keyframe-Focused Visual Imitation Learning](https://github.com/AlvinWen428/keyframe-focused-imitation-learning)，[权重计算](https://github.com/AlvinWen428/keyframe-focused-imitation-learning/blob/main/action_correlation/get_importance_weights.py#L43-L62)，[ICML 2021 论文图 1 和算法 1](https://proceedings.mlr.press/v139/wen21d/wen21d.pdf) | 作者研究司机等绿灯后起步时，模仿策略可能继续照抄刹车的问题。先只用历史动作预测当前操作，再按预测误差给示范加权。验证场景为 CARLA 与 MuJoCo。 | 最接近起步时机问题。可先查只看历史能否预测起步、刹停与转向。原代码使用连续控制误差，移植到离散动作需要重新验证。当前数据不足以断言模型在照抄。 |
| [football-paris](https://github.com/seungeunrho/football-paris)，[网络](https://github.com/seungeunrho/football-paris/blob/main/models/conv1d.py#L40-L47)，[动作选择](https://github.com/seungeunrho/football-paris/blob/main/actor.py#L35-L55)，[PPO](https://github.com/seungeunrho/football-paris/blob/main/algos/ppo.py#L45-L54) | 12 个动作类型和 8 个移动方向分别输出。仅选中移动时采方向，训练时用 need_move 只在移动样本乘方向概率，再算一个 PPO 比率。足球的 [idle 与松开方向](https://github.com/google-research/football/blob/master/gfootball/doc/observation.md#actions) 分开。 | 支持条件动作的可实现性。该项目没有验证我方二分类动停规则，也不能把 idle 当成这里的停步。 |
| [LunAI](https://github.com/Tweet-META/LunAI)，[训练记录](https://github.com/Tweet-META/LunAI/blob/main/rl/train_ppo_cnn.py#L29-L53) | 同为弹幕 PPO，记录停步、八方向、移动受阻比例、贴墙时间。 | 可用于区分主动停步与发出移动却走不动。未见针对真人等待与漏起步的同帧验证。 |

## 检验的假设

冻结 [ADR-115](adr115-ppo.md) 的 train4，T=1。先看 8,388 对清洗来源，再看 4,367 对留出。按 [ADR-120](adr120-temperature.md) 复核输入和原确定性指标，并用 [ADR-121](adr121-action-scores.md) 的 11 个历史决策检查方向。固定规则，不在任何一批上选阈值。

把九分类概率记作 p。停步概率为 p[0]，移动概率 M 是全部八方向之和。M 大于 p[0] 时选最高分移动方向，否则停步。判定时不读取可行方向或真人标签。预测可行性仅用于事后评价，沿用 [ADR-118](adr118-behavior.md) 对弹丸和敌人本体的六步预测，不能保证实际无伤。

随机时按 M 抽动停再按 p[d]/M 抽方向，得到原来的 p[d]。用双精度在相同分数上重构，联合概率最大绝对误差 3.34 × 10⁻¹⁶ 以内。单纯拆分采样不会改变分布。确定性时分组只会把一部分停步改为移动，无法纠正过早移动或改变方向排名。

将来若训练两个输出头，动停每步学习，方向只在移动样本学习。联合对数概率为 log P(动停) + I(移动) × log P(方向 | 移动)，用它计算一个新旧策略比率。联合熵为 H(动停) + P(移动) × H(方向 | 移动)。本轮只改离线选择顺序，没有训练这两个头。

## 同帧结果

训练来源的遇险起步漏判从 31/112 降到 0/112，真人继续等待时选择移动从 63/115 增至 114/115。留出结果如下。

| 留出决策 | 真人 | 原九选一 | 先动停再方向 |
|---|---:|---:|---:|
| 平稳移动保持原方向，2,877 帧 | 83.52% | 70.07% | 76.92% |
| 平稳移动转停步，2,877 帧 | 7.72% | 17.87% | 4.59% |
| 平稳驻足继续停，1,117 帧 | 82.45% | 96.33% | 68.93% |
| 已停且有可避风险时起步，55 帧 | 31 | 37 | 54 |
| 有可避风险时选可行方向，206 帧 | 80.58% | 83.98% | 93.69% |
| 真人遇险起步时模型也动，31 帧 | 31 | 19 | 31 |
| 其中选中和真人相同的方向 | 31 | 10 | 14 |
| 真人遇险仍等时模型移动，24 帧 | 0 | 18 | 23 |

分组后，在 31 帧真人起步处所选方向都有预测可行后续。全部留出中有 729 个动作改变，新增 192 个与真人相符的动作，失去 302 个，整体命中从 2,975 降到 2,865。训练来源和留出都未满足四项偏差各在 5 个百分点内的行为参考标准。偏离真人与实际受伤分开判断。

两段实机受伤前的原观测上，第 139 和 591 步会分别向下和右上移动，均有预测可行后续。第 142 步仍选右上，当时仅向下可行。第 595 步仍停，停步概率 51.23%。一旦更早起步，后续观测就可能改变，不能据此计算少挨几次打。

## 下一步与复验

先在清洗训练来源按连续停步段核对起步时差、实际位移和整段漏响应，检查关键帧是否集中在起步、刹停、转向。再决定是否分别测试关键帧加权和条件动作头，避免同时改两项导致无法归因。维持现有奖励及控制。

[结果 JSON](adr122-grouped-actions.json) 含权重摘要、分母、完整比例和逐步方向。以下命令用本地归档只读复算，已通过一致性检查和 137 项单测。

```powershell
.\.venv\Scripts\python.exe -B -X utf8 scripts\adr122_grouped_actions.py
.\.venv\Scripts\python.exe -B -X utf8 -m unittest discover -s tests
```
