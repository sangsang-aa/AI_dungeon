# S3 人手操示范核心路线（ADR-063）

- **日期**：2026-12-18
- **状态**：🟡 方向已确认；**ADR-064 阶段 0 离线 ✅ / 实机 ❌ INVALID（两局全零动作作废）**；**ADR-065「C# 侧采集真人输入」已批准，阶段 0 离线 ✅（13/13）**，DLL 已编译待部署，待实机 Stage 1/2
- **关联**：`ADR-063`、`ADR-062`（B′ 未过门）、`ADR-055`（move-only）、`ADR-057`（anti-camping）、`ADR-061`（威胁感知）
- **目标**：不再以绕圈为范式，改以用户本人手操示范为核心；先验证可行性，再用 BC/DAgger 把策略带进“会躲避/会脱离墙”的区域，最后 PPO 微调。

---

## 0. 一句话

绕圈只做最差可行性下界，不做专家；**human 手操才是专家数据**。先收 human teleop，再做 BC → DAgger → PPO。

---

## 1. 背景与已确认事实

- 当前 `move-only` 的来源：之前训练中 roll 没学会“躲子弹”，更多变成转向/加速位移；因此转向 move-only 是合理的消融/控制变量选择。
- 但 `move-only` 也移除了关键防御工具；当前固定房 3 敌、无 roll 的 20 局结果：
  - ADR-059：`det=21.805s / smp=21.106s`，`s3c_pass=false`；
  - ADR-060 Stage 1：几何墙边脱离减少贴墙，但伤害搬场、`det_median` 仅 +0.34%；
  - ADR-061 Stage B：实机威胁评分恒为 0，结果 **INVALID**；
  - ADR-062 B′：威胁语义生效，`det_median=20.2065s`（+15.76%），但总命中 97→99、未达 +30% 门槛，`pass=false`。
- 结论：继续加 reward 权重/ent_coef、继续做几何/威胁 wrapper，当前证据不支持；Stage C 未授权。

## 2. 目标与范式

### 2.1 绕圈的定位

- **可以做**：只读规则 bot 的“最差期望可行策略”检查，用来确认任务在固定房/action 空间下至少存在一个 60s 解。
- **不可以做**：把绕圈当 BC 专家、当 PPO 目标、当主要训练数据；它可能教出固定周期运动，而不是看弹幕/威胁调整。
- 绕圈 bot 结果只作为 lower bound；不作为“训练应该达到的上限”。

### 2.2 Human 手操为核心

- 用户的 human 轨迹是“什么是好躲避/何时 roll/何时脱离墙”的专家信号。
- **一次手操只做可行性验证/参考**，不足以直接做完整 BC：60s 约 900 步，路线覆盖太窄；建议 5–10 局，成功和失败都保留。
- 所有数据必须记录 **raw obs + action + timestamp + episode + terminal**，且 action 与训练 wrapper 同语义。

### 2.3 先决定动作空间

两条路线分开，不混数据：

| 目标 | human 示范 | 用途 |
|---|---|---|
| Demo A 仍为 move+roll | 手操允许 roll；示范 roll 躲子弹时机 | 最终目标；move-only 只是消融 |
| 永久 move-only | 手操禁止 roll | 当前消融路线；先证明 move-only 可行 |

> 如果 human 只有 move+roll 能过 60s，就不要用 move-only 结果否定任务；如果 human move-only 能过，再继续 move-only 路线。

---

## 3. 数据采集协议（ADR-064 阶段 0 记录器已实现；实机 ❌ INVALID，拟由 ADR-065 改写）

> **2026-12-18 实机结论**：独立 pygame 窗口方案不成立——焦点互斥、TCP 强制输入覆盖真人 WASD、ADR-031 黑屏复现，两局全零动作数据作废。用户已批准 ADR-065「C# 侧采集真人输入」：用户在游戏窗口正常手操，插件读 `BraveInput.ActiveActions.Move` 并随 15Hz obs additive 发布；Python 只读记录。阶段 0 离线 ✅，待部署 + Stage 1/2。详见 `DECISIONS.md` ADR-064/065。

### 3.1 采集内容

每个决策步记录：

```text
episode, step, timestamp, seq
raw obs: grid/scalars/rays 或等价 raw 数据
action: move(9) [+ roll(2)]
reward / damage / hp / done / reason
```

要求：

- 15Hz 决策对齐（与训练一致）；
- roll 是边沿触发，记录实际生效的 roll，不只是按键；
- 记录 human 的存活时间、命中事件、贴墙比例、roll 使用；
- 区分 `success` / `failure` / `interrupted`，不要只留成功局。

### 3.2 采集规模

- 最低：5 局（成功 ≥3 局、失败 0–2 局；ADR-066 修正 gate）；
- 目标：10 局，覆盖左/右/上/下墙、中央、高低血量；
- 一次 60s 示范只作为**参考/可行性探针**，不单独作为完整训练集。

### 3.3 环境与隔离

- 固定 runtime 空房；固定 3 敌；不 `QuickRestart`；不写存档；
- 不覆盖 ADR-059/060/061/062 证据；
- 不启动 PPO 训练，直到 human baseline 和 BC 方案获批。

---

## 4. 训练路线

### 阶段 0：human teleop baseline

- 采集 5–10 局 human 数据；
- 计算 human baseline：mean/median/min/max、命中、贴墙、roll 次数；
- 可选：单独做绕圈 bot 20 局，仅作 lower bound；
- 验收：human 至少能稳定接近/达到 60s，否则先调整任务或动作空间，不进入 BC。

### 阶段 1：BC 预热

- 用 human `(obs, action)` 做行为克隆；
- 先只学 human 的动作分布，不加新的 reward shaping；
- 20 局 frozen eval 对比 human baseline 和 ADR-059 基线；
- 重点看：是否减少贴墙/总命中、是否学会 roll 时机（如目标含 roll）、是否减少 0 位移动作。

### 阶段 2：DAgger / human corrections

- 让 BC 策略自己跑；
- 在失败/贴墙/即将命中状态由 human 给修正动作；
- 收集修正数据再训练；
- 解决 BC 的 covariate shift，而不是靠加大 reward 惩罚。

### 阶段 3：PPO 微调

- BC/DAgger 之后，再接 PPO；
- reward 先保持简单：以 ADR-057 anti-camping 为主，**不再叠 coherence/wall/threat 额外惩罚**；
- 课程：1 敌 → 2 敌 → 3 敌（或先短时 20–30s → 60s）；
- 多 checkpoint（实际 `ckpt_<step>.zip`）用 20det + 10smp 护栏，按 `det_median` 选择，单局 max 只作诊断；
- 最终 20 局冻结 eval 如实报 `s3c_pass`。

---

## 5. 验收标准

- [ ] 阶段 0：human teleop 数据完整（5–10 局，15Hz，raw obs + action）；human baseline 落盘。
- [ ] 绕圈 bot（可选）只作为 lower bound，标签明确，不混入 BC 专家数据。
- [ ] 阶段 1：BC 20 局 frozen eval；与 human/ADR-059 基线对比；不靠单局 60s。
- [ ] 阶段 2：DAgger 修正数据覆盖高频失败状态；BC 后行为有改善。
- [ ] 阶段 3：PPO 微调后 20 局 eval 满足门槛（`smp>=45 / det>=30 / ratio>=0.75`）才可宣称恢复。
- [ ] 全程不动 C# / 固定房 / 60s 截断 / 判据；不覆盖旧证据。

---

## 6. 不做

- ❌ 不把绕圈当专家或范式；
- ❌ 不用一次 hand run 直接训练完整 BC；
- ❌ 不混 move-only 与 move+roll 数据；
- ❌ 不继续加 reward 权重 / 调 `ent_coef`；
- ❌ 不自动进入 ADR-062 Stage C；
- ❌ 不用快评/单局 60s 判断 DET 恢复。

---

## 7. 已知风险

| 风险 | 处理 |
|---|---|
| 一次手操覆盖太窄 | 5–10 局，保留失败局；先做可行性再 BC |
| 键盘/输入与训练 action 不同语义 | teleop 记录实际生效 action；与 `DemoAActionWrapper` 对齐 |
| human 也会犯错 | 只把 human 当专家先验；BC 后 DAgger + PPO 修正 |
| move-only 与 move+roll 混用 | 分开采集、分开训练、分开评估 |
| BC 分布偏移 | DAgger/human corrections，或缩短 BC 训练后 PPO |
