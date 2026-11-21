# S3：PPO 训练（Demo A）

> 状态：⬜ 未开始（2026-11-09）
> 上游：`docs/00-status/NEXT.md`
> 目标：在 15Hz 决策 + dt 奖励 + 2D 动作下训练 PPO；20 局平均存活 >45 秒。
> 不做：射击/清房/导航、AutoBoot、mid-game 快照。

---

## 0. 起点与必须先修的问题

S2 随机基线：

```text
mean_reward   = 51.44
mean_survival = 20.11 s
mean_steps    = 928.1
deaths        = 10/10
```

`928.1 / 20.11 ≈ 46.2 steps/s`，说明：

- C# 的 `Time.frameCount % 4` 在约 185fps 下变成了 **46Hz**，不是设计的 15Hz。
- `+0.067/step` 实际约 **3/秒**，不是 1/秒。
- `gamma=0.99` 在 46Hz 下有效视野约 2.2 秒，太短。

**S3 第一件事不是写训练脚本，而是修这个。**

---

## 1. S3-A：决策频率 + 奖励尺度 + 2D 动作

### 1.1 C#：时间驱动 15Hz

```csharp
private const float DecisionInterval = 1f / 15f; // 游戏时间 66.7ms
private float _nextDecisionTime;

// Update 里：
if (Time.time >= _nextDecisionTime)
{
    _nextDecisionTime += DecisionInterval;
    _tcp.PublishObservation(BuildObservation(player));
}
```

要求：

- 用 **scaled `Time.time`**（2x 时每游戏秒仍 15 次决策，wall-clock 翻倍）。
- 动作仍然每帧应用最新值，不要只在决策帧应用。
- `last_action_seq` 语义不变。
- 如果卡顿导致错过多个间隔，跳过而不是补发。

### 1.2 Python：dt 奖励

```python
dt = max(0.0, game_time - prev_game_time)
reward = dt * 1.0 - 1.0 * damage - 10.0 * death_delta + near_miss
```

- `near_miss` 先保持 0 或很小（≤0.05/步），避免早期 reward hacking。
- `terminated = death_delta > 0`。
- `truncated = game_time - start_time >= 60`。
- reward clip 到 `[-12, 2]`。

### 1.3 动作：2D wrapper

```python
class DemoAActionWrapper(gym.ActionWrapper):
    # action_space = MultiDiscrete([9, 2])  # move, roll
    # 映射到 6 维: [move, 0, 0, roll, 0, 0]
```

- `roll=1` 且 `move=0` 时，给一个默认方向（比如 aim=3 / 右），避免零向量翻滚失败。
- 6 维接口保留，S4 做清房时再放开。

### 1.4 验收

- [ ] 60 秒 episode 约 900 步（15Hz ±10%）。
- [ ] 10 局随机基线：`mean_steps ≈ 300`。
- [ ] 10 局随机基线：`mean_reward ≈ survival_seconds - damage - 10×deaths`。
- [ ] 动作空间 `[9,2]`；训练中不会射击。
- [ ] 10 分钟 TCP 无断连；看门狗生效。

---

## 2. S3-B：首次 PPO

### 2.1 文件

| 文件 | 作用 |
|---|---|
| `python/etg_gym/wrappers.py` | `DemoAActionWrapper` |
| `scripts/train_ppo.py` | 训练入口 |
| `scripts/eval_ppo.py` | 20 局评估 |
| `artifacts/ppo/` | checkpoint、评估 JSON、TensorBoard |

### 2.2 配置

```yaml
policy: MultiInputPolicy
n_steps: 1024
batch_size: 256
learning_rate: 3e-4
gamma: 0.99
gae_lambda: 0.95
clip_range: 0.2
ent_coef: 0.01
n_epochs: 4
device: cuda
total_timesteps: 500_000
```

### 2.3 流程

1. 先跑 **100k**（2x 下约 1 小时），看 `ep_rew_mean` / `ep_len_mean` 是否上升。
2. 每 50k 存 checkpoint + 跑 5 局评估。
3. 500k 后跑 20 局评估（deterministic + stochastic），写 `artifacts/ppo/s3_eval_500k.json`。

### 2.4 验收

- [ ] 100k 不崩、TCP 自动重连、游戏保持前台。
- [ ] 500k 后 20 局平均存活 >30s（随机基线 20.11s）。
- [ ] 训练曲线与评估结果落盘。

---

## 3. S3-C：调优 / 课程（按结果决定）

### 3.1 如果 100k 完全不涨

按顺序排查：

1. 看 `artifacts/obs_v2_wall_preview.png` 和实机录像，确认栅格/射线与游戏一致。
2. 确认 reward 每局都有限、`terminated` 正确。
3. 加 2 个子弹速度通道（7→9 channels）。
4. 敌人从 3 降到 1–2，跑通后再加回 3。
5. 去掉 near-miss，或降到 0.01。
6. 试 `gamma=0.995`、`ent_coef=0.02`。

### 3.2 如果 500k 超过基线但不到 45s

- 训练到 2M。
- 2x 时间加速（先确认子弹/翻滚稳定）。
- 可选：规则 bot（避最近子弹 + 靠近翻滚）作为 demo / 行为克隆来源。

### 3.3 验收

- [ ] 20 局平均存活 >45s，最好到 60s。
- [ ] 有可复现的训练命令和评估 JSON。

---

## 4. 评估口径

每次评估固定 20 局：

- `deterministic=True` 和采样各 10 局（或先只做 deterministic）。
- 指标：`mean_survival_s`、`median_survival_s`、`death_rate`、`mean_damage`、`mean_reward`、`mean_steps`。
- 与随机基线（20.11s）对比。
- 录 1–2 局视频，人工确认不是“贴墙转圈”或“卡住”。

---

## 5. 训练预算（15Hz）

| steps | 1x | 2x |
|---|---|---|
| 100k | 1.9h | 0.9h |
| 500k | 9.3h | 4.6h |
| 2M | 37h | 18.5h |

先跑 100k，不要一上来挂 2M。

---

## 6. 风险

| 风险 | 处理 |
|---|---|
| 游戏失焦暂停 | `keep_etg_focus.ps1` + `PauseWatchdog=true` |
| TCP 断连 | env 重连 + 训练脚本重试 |
| 观察不到死亡 | 用 `death_count`，不用 `hp<=0` |
| reward hacking（贴墙/转圈） | 看录像；必要时加“离墙距离”或“移动惩罚” |
| 45Hz 旧基线不可比 | S3 重跑随机基线 |
| 训练太久 | 100k 决策门；不涨就停 |
| 显存/CPU 瓶颈 | 小 CNN；game 是瓶颈，不是 GPU |

---

## 7. 不做

- ❌ 射击 / 清房 / 导航
- ❌ AutoBoot / mid-game 快照（ADR-018）
- ❌ 4x 时间加速
- ❌ 多游戏实例并行

---

## 8. Demo A 最终验收

- [ ] 20 局平均存活 >45s。
- [ ] 至少 1 局达到 60s（或非常接近）。
- [ ] 有 TensorBoard 曲线 + 评估 JSON + 1 段视频。
- [ ] 随机 / PPO 对照表写入 `docs/00-status/STATE.md`。
