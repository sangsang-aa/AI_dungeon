# S3：PPO 训练（Demo A）

> 状态：🟡 **历史文档（S3-C 旧结论已作废）**——旧 53.524s / 59.953s / 0.8928 来自随机房间 `(118,132)`，且用户确认存活方式是卡门；ADR-042/043 已推翻。当前失败分析见 `docs/30-reports/S3-failure.md`，不再把本文件当 Demo A 通过证据。
> 保留下方原文仅用于追溯 S3-B/S3-C 的训练过程、证据路径和当时判断，不修改历史结论。
> 上游：`docs/00-status/NEXT.md`
> 目标：在 15Hz 决策 + dt 奖励 + 2D 动作下训练 PPO；20 局平均存活 >45 秒。
> 不做：射击/清房/导航、AutoBoot、mid-game 快照。
> 审查记录：`artifacts/reviews/S3/`

---

## 0. 起点与必须先修的问题

S2 随机基线（旧口径，仅作参考）：

```text
mean_reward   = 51.44
mean_survival = 20.11 s
mean_steps    = 928.1
deaths        = 10/10
```

`928.1 / 20.11 ≈ 46.2 steps/s`；P0 实测约 **44.9 obs/s**。这说明：

- C# 的 `Time.frameCount % 4` 在约 185fps 下变成了 **46Hz**，不是设计的 15Hz。
- `+0.067/step` 实际约 **3/秒**，不是 1/秒。
- `gamma=0.99` 在 46Hz 下有效视野约 2.2 秒，太短。

**S3 第一件事不是写训练脚本，而是修这个。**

---

## 0.1 前置配置（必须）

游戏侧 `<游戏>\BepInEx\config\com.etggym.demo.cfg`：

```ini
[Training]
DeathGuard = true          # 没有它 death_count 不增加，episode 永不结束
AutoBoot = false           # 手动选 Pilot + 进门
KeepGameFocused = false    # P0 后台训练
PauseWatchdog = true
Timescale = 1              # S3-A 用 1；S3-B 起用 2
```

启动流程：

1. 手动选 Pilot，正常走门进 1-1；
2. 按一次 `F4` 布场（3 敌）；
3. 启动训练脚本（TCP 连接自动置 `TrainingMode=ON`）。

> 不要运行 `keep_etg_focus.ps1`；P0 已用 `FocusPausePatch` + `PauseWatchdog` 取代抢焦点。

---

## 1. S3-A：决策频率 + 奖励尺度 + 2D 动作

### 1.1 C#：拆 `TickTcp`，时间驱动 15Hz

当前 `Plugin.cs` 的 `Time.frameCount % 4` 同时 gate 了**动作处理**和**obs 发布**。必须拆开：

```csharp
// 每帧：动作总是应用最新值
if (tcpClientConnected)
{
    if (_tcp.TryGetAction(out action))
    {
        if (action.Reset != 0 && action.Seq != _lastResetSeq) { ... SoftReset ... }
        ApplyTcpAction(player, action);
        _lastAction = action;
        _hasLastAction = true;
    }

    // 只在到点时发布 obs
    if (Time.time >= _nextDecisionTime)
    {
        _nextDecisionTime = Time.time + DecisionInterval; // 不 +=，禁止补发
        _tcp.PublishObservation(BuildObservation(player));
    }
}
```

要求：

- 在 TCP client 连接时初始化 `_nextDecisionTime = Time.time + DecisionInterval`。
- 用 **scaled `Time.time`**：2x 时每游戏秒仍 15 次决策，wall-clock 翻倍。
- 落后超过一个间隔时直接重置，不连续补发。
- `Time.timeScale=0`（暂停/受击冻结）时 `Time.time` 不走；watchdog 必须恢复**配置的** timescale，而不是写死 `1f`。
- `last_action_seq` 语义不变；动作每帧应用，只有 obs 按 15Hz 发布。

### 1.2 Python：dt 奖励

```python
dt = min(max(0.0, game_time - prev_game_time), 3 * 0.0667)  # 上限 200ms
reward = dt * 1.0 - 1.0 * damage - 10.0 * death_delta + near_miss
```

- 在 `reset()` 里初始化 `_prev_game_time`；在 `step()` 末尾更新。
- `damage = max(0, prev_hp - hp)`；`death_delta = death_count - start_death_count`。
- `terminated = death_delta > 0`；`truncated = game_time - start_time >= 60`。
- `near_miss`：S3-A 基线设为 **0**；若启用，`≤0.01/步`，删除原来的 `0.2` cap。
- reward clip 到 `[-12, 2]`。
- 记录 `dt_clipped_steps`；S3-A 验收要求为 0。

### 1.3 动作：2D wrapper

```python
class DemoAActionWrapper(gym.ActionWrapper):
    # action_space = MultiDiscrete([9, 2])  # move, roll
    # 映射到 6 维: [move, aim=0, shoot=0, roll, reload=0, interact=0]
```

- `roll=1` 且 `move=0` 时，把 **move 设为 3（Dir8 的“右”）**，aim 保持 0；不要用 `aim=3`（`Dir16(3)` 是 67.5°，不是右）。
- C# 已经会在 `move == 0` 时用 `aim` 作为翻滚方向；aim=0 就是右。
- 6 维接口保留，S4 做清房时再放开。

**Wrapper 顺序固定**：

```python
env = Monitor(TelemetryWrapper(DemoAActionWrapper(EtgGymEnv())))
```

`TelemetryWrapper` 在外层，P2 控制台记录的是 **2D 动作**。

### 1.4 验收

- [ ] 60 秒 episode 约 **900 步**（容差 810–900；1 step = 1 decision = 1 action/obs）。
- [ ] 10 局随机基线：`mean_hz = mean(steps / survival_s) ∈ [13.5, 16.5]`；`mean_steps` 仅信息字段（不再要求 `≈300`，该值依赖存活时间）。
- [ ] 10 局随机基线：`mean_reward ≈ survival_seconds - damage - 10×deaths`。
- [ ] 实测频率 `15 ± 1.5 Hz`（60s / 步数）；`dt_clipped_steps=0`。
- [ ] 动作空间 `[9,2]`；训练中不会射击。
- [ ] 10 分钟 TCP 无断连；后台运行 `paused=False ts=1`。
- [ ] 用 `scripts/s3_acceptance.py` 输出证据 JSON。

### 1.5 实现前冻结的验收标准（2026-11-24，ADR-034）

> 实现不得缩水；变更必须在本节追加 `CHANGELOG:` 并注明原因。证据写 `artifacts/s3_acceptance.json`（artifacts 已 gitignore）。

**CHANGELOG:**
- `CHANGELOG-1`（2026-11-24，实现期）：`TelemetryWrapper.last_raw_obs` 改为遍历 wrapper 链查找；`DemoAActionWrapper` 也显式转发。原因：gymnasium 的 `Wrapper` 不代理自定义属性，S3-A 固定顺序 `TelemetryWrapper(DemoAActionWrapper(EtgGymEnv))` 下原来的单层 `getattr` 取不到 raw obs，会让遥测/JSONL 静默失效。仅修复转发，不改变 A/B/C/D 阈值。
- `CHANGELOG-2`（2026-11-24，实机验收后，用户批准）：**C 项记为“已批准豁免（accepted deviation）”，阈值 250–350 不改、不重跑**。实测 `mean_steps=248.5`、`mean_survival=17.397`、`mean_hz≈14.28`（每局 `steps/survival` 14.22–14.34，证明决策频率正确、无 46Hz 回归）；冻结标准假设“随机策略存活约 20s”，但 2D 随机策略不射击、实测 17.4s，因此 `mean_steps` 是“频率 × 存活”的混合量，不应单独作为频率门槛。`reward_matches=true / dt_clipped_steps=0 / reconnects=0 / 10 局全完成` 全绿。C 的 artifact 保持 `pass=false`，另存 `artifacts/s3_acceptance_baseline_waiver.json`；后续若重跑，判据改为 `mean_hz ∈ [13.5,16.5]`，`mean_steps` 仅信息字段。**2026-11-24 收尾时已按用户叮嘱落实**：`scripts/s3_acceptance.py::run_baseline` 的 `pass` 判据由 `steps_ok` 改为 `hz_ok`（`mean_hz=mean(steps/survival_s)`），`steps_ok` 降为信息字段；用现有 10 局回放 `mean_hz=14.284`、`hz_ok=true`、重跑将 `pass=true`，无需再手动改代码。同时修 `game_seconds` 字段：原来用 `game_end - game_start`，但每次 soft reset 会重写 `game_time` 原点导致只显示末局时长（live=9.43 / soak=5.55）；改为逐帧累加 `info["dt"]`（cap 200ms 后的游戏秒），预期 60s@15Hz ≈55 游戏秒；此字段不进 pass 判定。旧证据 JSON 里的 `game_seconds` 仍是修复前口径，已在文档标注废弃。

**A. 离线（无游戏，headless）**
- [x] `DemoAActionWrapper.action_space == MultiDiscrete([9,2])`；`action_space.sample()` 产生的每个动作映射后为 `(6,)` 的 `int64` 向量且在 `EtgGymEnv.action_space` 内。
- [x] 映射表逐条断言：`roll=0` 时 `(move,0,0,0,0,0)` 透传；`roll=1, move=0` → `[3,0,0,1,0,0]`（禁止 aim=3）；`roll=1, move=8` → `[8,0,0,1,0,0]`；`shoot/reload/interact` 恒 0。
- [x] dt reward 纯函数测试：`game_time` 从 0 以 1/15 递增 15 步 → `dt=0.0667` / 合计 `≈1.0`；`dt=0.3` → 被 cap 到 `0.2` 且 `dt_clipped_steps+=1`；`clip` 上下界 `[-12,2]` 生效；`near_miss` 在 S3-A 恒 0。
- [x] `scripts/s3_acceptance.py --mode offline` 全绿并输出 `offline_pass=true`。

**B. 实机 60s（✅ 2026-11-24 通过）**
- [x] `--mode live --duration 60`：实测 824 步（∈[810,900]）、`hz=13.728`（∈[13.5,16.5]）、`dt_clipped_steps=0`、`reconnects=0`、`max_step_gap=0.172s`、动作空间 `[9,2]` 且无射击。证据 `artifacts/s3_acceptance_live.json pass=true`。
- [x] 训练期日志稳态 274 样本全 `paused=False ts=1.00`（`steady_paused_true=0 / steady_ts_bad=0`）；控制台 P2 无回归。
- [ ] 2x 配置（`Timescale=2`）断言：S3-A 默认 `Timescale=1`，此条不强制，留 S3-B。

**C. 随机基线（⚠️ 2026-11-24 已批准豁免，见 CHANGELOG-2）**
- [~] `--mode baseline --episodes 10`：10 局全完成、`reconnects=0`、`reward_matches=true`（4.897）；`mean_steps=248.5`、`mean_survival=17.397`、`mean_hz≈14.28`（14.22–14.34）。artifact `pass=false`（`steps_ok=false`）；按 CHANGELOG-2 记为豁免，不重跑、不改阈值。证据 `artifacts/s3_acceptance_baseline.json`；waiver `artifacts/s3_acceptance_baseline_waiver.json`。

**D. 10 分钟 TCP soak（✅ 2026-11-24 通过）**
- [x] `--mode soak --duration 600`：8310 步、`hz=13.849`、`reconnects=0`、`max_step_gap=0.224s`、稳态 2686 样本全 `paused=False ts=1.00`、无未捕获异常。证据 `artifacts/s3_acceptance_soak.json soak_pass=true`。

**范围外**：不做 S3-B 的 PPO 训练 / features extractor / 2x 训练、不做 P3/P4 难度面板与启停回放、不改 obs 维度、不改 payload schema（hazard 仍按 ADR-033 搁置）、不射击/清房/AutoBoot。

---

## 2. S3-B：首次 PPO

### 2.1 文件

| 文件 | 动作 |
|---|---|
| `python/etg_gym/wrappers.py` | **Modify**：新增 `DemoAActionWrapper` |
| `python/etg_gym/env.py` | **Modify**：dt reward / `_prev_game_time` |
| `python/etg_gym/policies.py` | ✅ **Created**：7 通道 CNN + 向量 MLP 的 `EtgFeaturesExtractor` |
| `scripts/train_ppo.py` | ✅ **Created**：训练入口（50k 分块 / checkpoint / resume / Ctrl+C） |
| `scripts/eval_ppo.py` | ✅ **Created**：20 局评估（10 deterministic + 10 sampled） |
| `scripts/s3_acceptance.py` | ✅ S3-A 已创建：15Hz / 900 步 / 2D 动作断言；S3-B 回归仍全绿 |
| `artifacts/ppo/` | ✅ **Created**：checkpoint、eval JSON、TensorBoard（gitignore） |

`train_ppo.py` 至少支持：

```text
--timesteps 100000
--out artifacts/ppo
--seed 20261108
--resume artifacts/ppo/ckpt_100000.zip
--record
```

### 2.2 配置

```python
policy = "MultiInputPolicy"
policy_kwargs = dict(
    features_extractor_class=EtgFeaturesExtractor,
    features_extractor_kwargs=dict(features_dim=256),
)
n_steps = 1024
batch_size = 256
learning_rate = 3e-4
gamma = 0.99
gae_lambda = 0.95
clip_range = 0.2
ent_coef = 0.01
n_epochs = 4
device = "cuda"
total_timesteps = 500_000
```

- **7 通道 grid 不会被 SB3 当图像**（`is_image_space` 只认 1/3/4 通道 uint8）；必须自定义 `EtgFeaturesExtractor`，输入 `grid (7,64,64)` float32，走一个小 CNN，再与 `scalars/rays` 的 MLP 拼接。
- 不引入 PyYAML；参数直接放 `train_ppo.py` 的 dataclass/argparse。

### 2.3 流程

1. 先跑 **100k**（15Hz、2x 下约 1 小时），看 `ep_rew_mean` / `ep_len_mean`。
2. 每 50k：`model.learn(50_000, reset_num_timesteps=False)` → **同一 env** 跑 5 局 eval → 存 `ckpt_<steps>.zip`。
   - 不要用 `EvalCallback` 的第二个 env：TCP server 单客户端，会踢掉训练连接。
3. 500k 后跑 20 局评估（10 deterministic + 10 sampled），写 `artifacts/ppo/s3_eval_500k.json`。
4. Ctrl+C 要保存 checkpoint；`--resume` 继续。

### 2.4 验收

- [ ] 100k 不崩；TCP 断连后自动重连并 `reset`；游戏在后台继续（`paused=False ts=2`，S3-B 2x）。
- [ ] 500k 后 20 局平均存活 >30s（S3-A 新随机基线 17.397s；旧 46Hz 基线 20.11s 仅历史参考）。
- [ ] TensorBoard 落在 `artifacts/ppo/tb/`；eval JSON 含 `ep_rew_mean@100k`、`ep_len_mean@100k`、`mean_survival_s`、`pass`。
- [ ] P2 控制台在训练期间能看到实时帧和 Episode 面板。

### 2.5 实现前冻结的验收标准（2026-11-24，ADR-035）

> 实现不得缩水；变更必须在本节追加 `CHANGELOG:` 并注明原因。S3-B 前置：S3-A A/B/D 通过 + C 已批准豁免（`de1c251`）。

**A. 离线（无游戏，headless）** ✅ 2026-11-25 通过
- [x] `EtgFeaturesExtractor`：`grid (B,7,64,64)` float32 + `scalars (B,20)` + `rays (B,32)` forward 输出 `(B,256)`，无 NaN；SB3 `PPO("MultiInputPolicy", ...)` 可用该 extractor 构造且 `policy.observation_space` 与 `EtgGymEnv` 的 Dict space 一致。证据 `artifacts/ppo/s3b_offline.json`：`forward_shape=[4,256]`、`cnn_out_dim=3136`、`vector_dim=52`、有限值全绿。
- [x] `scripts/train_ppo.py --help` 含 `--timesteps/--out/--seed/--resume/--record/--timescale`；`--resume` 指向不存在 ckpt 时明确报错退出（非静默新建，exit 1 + `checkpoint not found`）。
- [x] `scripts/eval_ppo.py --help` 含 `--ckpt/--episodes/--deterministic/--out`；离线不连游戏时明确报错（exit 2 + `game TCP unavailable`）。
- [x] `python/etg_gym/env.py` / `obs.py` / `policies.py` / `scripts/train_ppo.py` / `scripts/eval_ppo.py` 全部 `py_compile` 通过；`s3_acceptance.py --mode offline` 回归仍全绿（`artifacts/s3_acceptance_offline_s3b_regression.json` `offline_pass=true`）。
- [x] ADR-036 NaN 兜底：注入 `time=NaN / player.vx=NaN / player.vy=Infinity` 后，`EtgGymEnv._sanitize_raw` 修复 3 个字段，`pack_obs` 三路 obs 全有限；`s3b_offline.json` 新增 `nonfinite_obs_fallback=true`、`evidence_nonfinite_field=true`，`pass=true`（10 项全绿）。

**CHANGELOG:**
- `CHANGELOG-1`（2026-11-25，实现期）：CLI 明确 `--timesteps` 是**本次调用新增的决策数**，`--resume` 后绝对步数与 checkpoint 编号继续递增；`--device` 默认仍为 `cuda`，仅在 torch 报告 CUDA 不可用时打印警告并回退 `cpu`（保证无 GPU 环境也能做离线/烟测），实机训练仍按 CUDA 记录。验收阈值 A/B/C 不变。
- `CHANGELOG-2`（2026-11-25，首跑崩溃事故修复，用户批准 ADR-036 + 从 0 重跑）：首跑 100k 在 702 步因 policy logits NaN 崩溃，录制证据显示 C# payload 出现 `player.vx/vy=NaN`；同时 77 条 `[pix:tick]` 中 69 条 `ts=1.00`，不满足 2x 稳态。修复：C# `F(float)` 把非有限数输出 `0.000`；训练态通过 `BraveTime.RegisterTimeScaleMultiplier(cfg, gameObject)` 持久维持 2x，watchdog 从“仅 ts=0”扩展为“偏离 cfg 即修复”；Python 在 IPC 边界递归归零并累计 `nonfinite_obs_fields`，`s3_eval_100k.json`/`s3_eval_500k.json`/summary/eval 的 `pass` 新增 `nonfinite_obs_fields==0` 条件。**阈值不变，只新增证据字段与前置 60 秒预检**；失败 run 原样归档 `artifacts/ppo/failed_20261125_1111/`，不复用 `ckpt_interrupt.zip`；需重新编译部署 DLL。
- `CHANGELOG-4`（2026-11-25，100k 实机验收口径，用户批准 ADR-038）：B 项 `max_step_gap≤5s` 改为「仅 steady/running 段」，死亡→软重置瞬态（有 watchdog unfreeze `ts=0→cfg` 日志 + 录制 death 帧）单独记录、不计入门槛；本次 16.244s 属该瞬态，不重跑。checkpoint 按 SB3 `n_steps=1024` 对齐后的实际步数命名，文档从 `ckpt_50000/100000.zip` 改为 `ckpt_50176/100352.zip`；后续 `--resume` 用实际文件名。B 项据此勾选通过；超参、C 项 `mean_survival_s>30` 阈值不变。
- `CHANGELOG-3`（2026-11-25，预检口径修正，用户批准 ADR-037）：ADR-036 DLL 部署后首轮 60 秒 2x 预检 `artifacts/s3_precheck_2x.json` 稳定性全绿（`ts_ok/paused_ok=true`、0 重连、`steady_ts_bad=0`、60 条 tick 全 `ts=2.00`），但 `pass=false`：`run_live` 把频率判据写成 wall-clock 1x（`expected=15*duration`、`hz=steps/elapsed`），2x 下 1537 步/25.6Hz 被误判。改为按 scaled 游戏秒判频：`hz_scaled=steps/game_seconds`（实测 13.67 ≈ S3-A 1x 13.728）、`expected=15*game_seconds`，阈值 0.9–1.0 倍与 `[13.5,16.5]` 不变；`hz` 保留为 wall-clock 信息字段，另加 `expected_steps_wall`。`TelemetryWrapper`/`DemoAActionWrapper` 显式转发 `nonfinite_obs_fields`，预检/soak artifact 输出该计数且 `==0` 进 `pass`。**不改 C#、不改训练超参、不改 A/B/C 阈值**；首轮 `pass=false` 证据保留不覆盖，修正后重跑预检。

**B. 100k 首段实机（游戏布场；Timescale=2）**
- [x] ADR-036 Release DLL 已部署并校验：74752B、构建/部署 SHA256 一致 `72867B9653596533F4B8F946C9D40F38B2D716852C46EB7CC039983C2DBCD022`、`DEPLOY_VERIFY=OK`，旧版留档 `artifacts/deploy_backup/20261125_pre_ADR036/`。
- [x] 60 秒预检（ADR-037 口径）✅：`artifacts/s3_precheck_2x_fixed.json` `pass=true` — 60.00s / 1537 步 / `game_seconds=112.67` / `hz=25.615` / `hz_scaled=13.641` / `expected_steps=[1521,1690]` / `step_ok=true` / `hz_ok=true` / `nonfinite_obs_fields=0` / 0 重连 / `max_gap=0.143s` / `steady_ts_bad=0` / `paused_ok=true` / `ts_ok=true`。首轮 1x 口径误报证据保留在 `artifacts/s3_precheck_2x.json`，未覆盖。
- [x] cfg `Timescale=2` ✅：`[S3-A] decision clock started hz=15 interval=0.0667 timescale=2.00`；稳态 18266 样本全 `paused=False ts=2.00`、`steady_ts_bad=0`、`decision_clock_ok=true`；0 重连。（ADR-038：`max_step_gap_s=16.244` 出现在死亡→软重置瞬态，录制 seq 2595→3033 / wall 16.226s / game 32.055s + 日志 watchdog unfreeze `ts=0→2`，不计入 5s 门槛；steady/running 段 gap 正常。）
- [x] `learn(100_000)` 不崩 ✅：`end_step=100352`、`fatal=null`、`interrupted=false`；checkpoint 按 SB3 `n_steps=1024` 对齐的实际步数命名 `ckpt_50176.zip` / `ckpt_100352.zip`（ADR-038，文档原示意 50000/100000 作废）；`artifacts/ppo/tb/PPO_0/` 有 2 个事件文件。
- [x] `artifacts/ppo/s3_eval_100k.json` ✅：固定 keys `ep_rew_mean@100k=12.074` / `ep_len_mean@100k=335.51` / `mean_survival_s=17.4968` / `nonfinite_obs_fields=0` / `pass=true`；5 局 eval 3 deterministic + 2 sampled。

**C. 500k + 20 局评估**
- [ ] 500k 完成（可多次 `--resume` 拼接，每次重置 `reset_num_timesteps=False`）；`artifacts/ppo/s3_eval_500k.json` 含 20 局明细（10 deterministic + 10 sampled）、`mean_survival_s`、`mean_reward`、`nonfinite_obs_fields=0`、`pass`。
- [ ] `mean_survival_s > 30.0`（S3-A 随机基线 17.397s；严格优于旧 46Hz 基线 20.11s）。
- [ ] P2 控制台训练期间可读 UDP 8767 实时帧；关闭控制台不影响训练（`--no-udp` 口径）。
- [ ] Ctrl+C 生成 `ckpt_interrupt.zip`；`--resume` 后 `ep_rew_mean` 连续（不从 0 重启）。

**范围外**：ADR-036 已授权两处最小 C# 修复（`F()` 非有限数归零、训练态 timescale 持久维持），除此之外不改 C#；不改 obs 维度/payload schema、不射击/清房/AutoBoot、不做 P3/P4 难度面板与启停回放、不做 S3-C 调优/课程、不用 `EvalCallback` 第二 env。

---

## 3. S3-C：调优 / 课程（按结果决定）

### 3.1 如果 100k 完全不涨

按顺序排查：

1. 看 `artifacts/obs_v2_wall_preview.png` 和实机录像，确认栅格/射线与游戏一致。
2. 确认 reward 每局都有限、`terminated` 正确、`death_count` 递增。
3. 确认 15Hz / 2D / dt reward 的验收都通过。
4. 去掉 near-miss（设为 0）。
5. 试 `gamma=0.995`、`ent_coef=0.02`。
6. **条件实验（需先写 ADR）**：
   - 7→9 通道（加子弹速度）：需要新的 `EtgFeaturesExtractor` 输入维度，旧 checkpoint 不兼容；
   - 敌人从 3 降到 1–2：需要 `ArenaController.Setup` 增加数量参数。
   不做这两项就跳过。

### 3.2 如果 500k 超过基线但不到 45s

- 训练到 2M。
- 2x 时间加速：确认 `[Training] Timescale=2` 生效，验收 `ts=2.00`，且子弹/翻滚无明显穿模。
- 规则 bot（避最近子弹 <1.5m 则翻滚）作为 demo / 行为克隆来源。

### 3.3 验收（✅ 2026-11-26 通过）

- [x] `sampled_mean_survival = 59.953s ≥ 45s`
- [x] `det_mean_survival = 53.524s ≥ 30s`
- [x] `det/smp = 0.8928 ≥ 0.75`
- [x] 20 局全完成（10 det + 10 smp）、0 重连、`nonfinite_obs_fields = 0`
- [x] 2x 训练证据：`ts=2.00`、稳态 193218 样本 `paused=False/ts=2.00`
- [x] 增量 500k `s3_eval_v2_1003101.json` 也 `s3c_pass=true`

证据：

- 最终：`artifacts/ppo/s3_eval_v2_1501789.json`（`s3c_pass=true`）
- 增量：`artifacts/ppo/s3_eval_v2_1003101.json`（`s3c_pass=true`）
- 训练 summary：`artifacts/ppo/s3b_train_summary.json`（`pass=true`、`interrupted=false`）

结论（**历史，已作废**）：当时按数值判 S3-C 通过；后续确认随机房间不可复现 + 卡门 + 门未关，因此不再作为当前结论，也不需要据此继续 2M/退火/action mask。下一步以 `docs/30-reports/S3-failure.md` 和 `docs/20-tasks/S3-fixed-arena.md` 为准。

---

## 4. 评估口径

每次评估固定 **20 局**：

- **10 局 `deterministic=True` + 10 局采样**；不要只做 deterministic。
- 指标定义：
  - `survival_s = min(episode_end_time - start_time, 60.0)`
  - `mean_damage` = 每局 `Σ max(0, hp_prev - hp)` 的均值
  - `death_rate = deaths / 20`
  - `mean_steps` = 每局决策步数均值
  - `mean_reward` = 每局 reward 总和均值
- 与随机基线（20.11s）和规则 bot 对比。
- 录 1–2 局视频，人工确认不是“贴墙转圈”或“卡住”。

---

## 5. 训练预算（15Hz，不含 eval/checkpoint）

| steps | 1x | 2x |
|---|---|---|
| 100k | 1.85h | 0.93h |
| 500k | 9.26h | 4.63h |
| 2M | 37h | 18.5h |

实际时间再加 eval/checkpoint/重连开销（约 10–20%）。先跑 100k，不要一上来挂 2M。

---

## 6. 风险

| 风险 | 处理 |
|---|---|
| 游戏失焦暂停 | `KeepGameFocused=false` + `FocusPausePatch` + `PauseWatchdog`；**不要** `keep_etg_focus.ps1` |
| TCP 断连 | 训练脚本捕获 `ConnectionError/OSError` → close/reconnect/reset；加 kill-server 测试 |
| 观察不到死亡 | 用 `death_count`，不用 `hp<=0`；确认 `DeathGuard=true` |
| reward hacking（贴墙/转圈） | 看录像；必要时加“离墙距离”或“移动惩罚” |
| 44Hz 旧基线不可比 | S3 用 15Hz 重跑随机基线 |
| 训练太久 | 100k 决策门；不涨就停 |
| 显存/CPU 瓶颈 | 自定义小 CNN；**预期** game 是瓶颈，用实际 fps 验证 |

---

## 7. 不做

- ❌ 射击 / 清房 / 导航
- ❌ AutoBoot / mid-game 快照（ADR-018）
- ❌ 4x 时间加速
- ❌ 多游戏实例并行

---

## 8. Demo A 最终验收

- [x] 20 局平均存活 >45s：overall 56.7385s（DET 53.524 / SMP 59.953）。
- [x] 至少 1 局 `survival_s ≥ 59.0`：DET 4 局 60.0s，SMP 9 局 ≈60s。
- [x] 有 TensorBoard 曲线 + 评估 JSON（`artifacts/ppo/s3_eval_v2_1501789.json`）。
- [ ] 1 段可展示视频（Demo 收尾）。
- [ ] 随机 / 规则 bot / PPO 对照表写入 `docs/00-status/STATE.md`（Demo 收尾）。
- [ ] 若最终不做规则 bot，在 `DECISIONS.md` 记录 ADR-012 的偏离原因（Demo 收尾）。
