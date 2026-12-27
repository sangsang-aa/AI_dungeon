# S3 报告 — Demo A 单房间躲避

- **日期**：2026-11-30
- **状态**：❌ **训练失败（卡门 + 门未关可跑出房间）**。旧 53.5/59.9（随机房间 `(118,132)`）和 41.8/55.4（固定 seed `(11,84)` OOD 快评）**均不算通过**；用户确认存活方式是卡门/躲门后，且初始房间门未关、模型可跑出 Arena；20 局正式评估已取消。
- **证据根目录**：`artifacts/ppo/`、`artifacts/reviews/S3/`、`docs/20-tasks/S3-C-recovery.md`、`docs/20-tasks/S3-C-reproduce.md`、`docs/30-reports/S3-failure.md`
- **配套失败分析**：`docs/30-reports/S3-failure.md`（卡门 + 门未关 + 固定房间方向）；本报告只保留历史/负结果。
- **后续**：P3 ✅ 离线验收通过；P4（启停/回放）是最后一个插件任务；之后按 `docs/20-tasks/S3-fixed-arena.md` 改固定 runtime 空房，再补失败报告数据 + 修复奖励/评估，重新训练。

> **2026-11-30 结论**：本报告保留为**负结果/历史记录**，不再作为 Demo A 通过证据。卡门 + 门未关说明“存活时间”被 reward hacking 污染，下一版必须加入“封门/逃逸终止/有效移动/离门距离”约束。

---

## 1. 目标

在《Enter the Gungeon》1-1 的固定房间，面对 3 个 Bullet Kin，只靠**移动 + 翻滚**存活 60 秒。

不做：射击、清房、导航、商店、换层、AutoBoot、mid-game 快照。

---

## 2. 方法

| 项 | 选择 |
|---|---|
| 决策频率 | **15Hz**（scaled 游戏时间），每帧应用最新动作 |
| 观测 | `grid 7×64×64` + `scalars 20` + `rays 32` |
| 动作 | `MultiDiscrete([9,2])` = move + roll；映射到 6D 内部动作，shoot/reload/interact=0 |
| 奖励 | `dt - damage - 10×death`，`dt` cap 200ms，near_miss=0，clip `[-12,2]` |
| 算法 | PPO + `MultiInputPolicy` + 自定义 `EtgFeaturesExtractor`（7 通道 CNN + 向量 MLP） |
| 训练 | 2x 游戏时间；500k 起步，ADR-040 降熵续训到 **1,501,789** 步 |
| 熵系数 | 0.01 → **0.003** |
| 评估 | 20 局 = 10 deterministic + 10 sampled；`survival_s` cap 60s |

---

## 3. 结果

### 3.1 历史 20 局（`ckpt_1501789`，已作废）

| 策略 | 局数 | 平均存活 | 中位 | 最小 | 最大 |
|---|---:|---:|---:|---:|---:|
| 随机 2D 基线 | 10 | **17.397s** | 17.325s | 13.641s | 21.745s |
| PPO deterministic | 10 | **53.524s** | 58.95s | 35.48s | 60.0s |
| PPO sampled | 10 | **59.953s** | 59.955s | 59.89s | 60.0s |
| 规则 bot | — | 未实现（ADR-041 偏离） | — | — | — |

- `det / smp = 0.8928`（门槛 ≥0.75）
- 重连：0
- `nonfinite_obs_fields`：0
- 动作熵：DET 0.6885 / SMP 1.1702

### 3.2 增量 500k 对照

| 检查点 | DET 平均 | SMP 平均 | det/smp | `s3c_pass` |
|---|---:|---:|---:|---|
| `ckpt_1003101` | 60.000s | 59.657s | 1.0057 | true |
| `ckpt_1501789` | 53.524s | 59.953s | 0.8928 | true |

### 3.3 判定

```text
sampled_mean_survival = 59.953s >= 45s
det_mean_survival     = 53.524s >= 30s
det/smp               = 0.8928  >= 0.75
episodes              = 20 (10 + 10)
reconnects            = 0
nonfinite_obs_fields  = 0
```

**历史结论（已作废）：当时按数值判 S3-C 通过。** 后续确认存在卡门 + 门未关，不能作为最终 Demo A 结论；也不需要据此继续 2M / 退火 / action mask，等待环境修复后重训。

---

## 4. 怎么读这些数字

- `survival_s = 60.0` 表示撑满 60 秒评估窗口后被软重置，**不是自然死亡**。
- SMP 10 局全部 ≈60s；DET 有 4 局正好 60s，其余 35.48–59.50s 死亡，均值仍远超 30s。
- DET 比 SMP 低是正常的：argmax 是部署模式，sampled 才是训练分布；本次差距 0.89，说明 DET 没有坍缩。
- 旧 46Hz / 6D 随机基线 20.11s 不可与本次 15Hz / 2D 基线直接比较。

---

## 5. 限制

1. **只验证单房间、3 个 Bullet Kin**；不覆盖清房、Boss、商店、换层、导航。
2. **60 秒是评估上限**；不能证明 60 秒之后的行为。
3. **规则 bot 未实现**；ADR-012 的“三组对照”由 ADR-041 正式偏离并关闭，采用随机 + PPO 两组对照。理由与证据见 `DECISIONS.md` ADR-041。
4. **演示视频已录但作废**：`demo_a_det_60s.mp4` 基于未封门/卡门局，仅作历史素材，不作为最终 Demo A 证据。
5. `s3b_train_summary.json` 的 `hyper.ent_coef=0.01` 是基础 config；实际生效值以顶层 `ent_coef=0.003` 为准（与 ADR-040、eval JSON 一致）。后续 summary 应补 `ent_coef_effective`。
6. v1（wrapper 旧语义）的历史证据（`s3_eval_500k.json`、`s3_eval_500k_reval.json`）保留，但**不与 v2 直接比较**。
7. **Arena 相邻房间门未关闭**：模型可以跑到下一个房间躲避；当前 `survival_s` 不能证明玩家一直留在 `(11,84)`。详见 `docs/30-reports/S3-failure.md`。
8. **卡门 / door camping**：模型利用门框/墙挡子弹；存活时间被 reward hacking 污染，不能作为通过证据。

---

## 6. 复现

前置：

1. 游戏在 1-1，按 `F4` 生成 3 个 Bullet Kin；
2. cfg：`DeathGuard=true`、`AutoBoot=false`、`KeepGameFocused=false`、`PauseWatchdog=true`、`Timescale=2`；
3. 不要运行 `keep_etg_focus.ps1`。

评估：

```powershell
cd D:\AI_dungen
.\.venv\Scripts\python.exe .\scripts\eval_ppo.py `
  --ckpt artifacts/ppo/ckpt_1501789.zip `
  --out artifacts/ppo/s3_eval_v2_1501789_repro.json `
  --record
```

单局 deterministic（用于录视频）：

```powershell
.\.venv\Scripts\python.exe .\scripts\eval_ppo.py `
  --ckpt artifacts/ppo/ckpt_1501789.zip `
  --episodes 1 `
  --deterministic `
  --record
```

续训（从 500k 到 1.5M，参考）：

```powershell
.\.venv\Scripts\python.exe .\scripts\train_ppo.py `
  --timesteps 1000000 `
  --out artifacts/ppo `
  --seed 20261108 `
  --timescale 2 `
  --resume artifacts/ppo/ckpt_501341.zip `
  --ent-coef 0.003 `
  --record
```

> `--timesteps` 是本次新增决策数；实际 `end_step=1501789` 是因 `n_steps=1024` 对齐。

---

## 7. 证据

| 内容 | 路径 |
|---|---|
| 最终 20 局 | `artifacts/ppo/s3_eval_v2_1501789.json` |
| 增量 500k 20 局 | `artifacts/ppo/s3_eval_v2_1003101.json` |
| v1 500k 失败证据（保留） | `artifacts/ppo/s3_eval_500k.json`（`wrapper_semantics=v1`、`pass=false`） |
| 首版演示单局 28.342s | `artifacts/ppo/s3_eval_demo_det_1ep.json` |
| 训练 summary | `artifacts/ppo/s3b_train_summary.json` |
| 训练日志 | `artifacts/ppo/train_s3c_b.log` |
| S3-C 恢复记录 | `docs/20-tasks/S3-C-recovery.md` §2.6 |
| 审查报告 | `artifacts/reviews/S3/` |

---

## 8. 结论

**S3-C 不通过，Demo A 未达成。** 旧 53.5/59.9 和固定 seed 41.8/55.4 均被卡门/门未关污染，不能作为“移动 + 翻滚躲避”的通过证据；20 局正式评估已取消。

### 8.1 Demo A 对照表（写入 `STATE.md`）

| 策略 | 平均存活 | 相对随机 | 备注 |
|---|---:|---:|---|
| 随机 2D（15Hz） | 17.397s | 1.00× | `artifacts/s2_baseline_random.json`（旧 46Hz/6D 的 20.11s 不可直比） |
| 规则 bot | — | — | 未实现，ADR-041 偏离 |
| PPO deterministic | ❌ 53.524s | — | `ckpt_1501789`，10 局；旧随机房间 + 卡门，作废 |
| PPO sampled | ❌ 59.953s | — | 同上；作废 |

**结论**：Demo A **未通过**。等 P3/P4 插件补完后，按 `docs/30-reports/S3-failure.md` 修环境/奖励/评估，重新训练。

### 8.2 历史演示视频（已作废，用户执行）

> **2026-11-30 作废**：以下视频来自未封门/卡门局，仅作历史素材；修复环境并重训后需要重录。

前置：游戏在 1-1 按 `F4` 布场 3 个 Bullet Kin；配置 `DeathGuard=true / AutoBoot=false / KeepGameFocused=false / PauseWatchdog=true / Timescale=2`。

**历史视频**：`artifacts/demo/demo_a_det_60s.mp4`（31.6 MB，**26.62 秒**，1597 帧，1440×1080/60fps）——从 5 局重录中挑第 4 局（`survival_s=52.264` 游戏秒，713 步、41% 翻滚、冻结 3.4%、x 0.4–15.8 持续往返）裁剪而来。timescale=2 下 52.264 游戏秒对应 26.6 秒 wall-clock。首尾帧核验为正常游戏画面（玩家躲避 Bullet Kin + 弹幕，HUD 可见）。证据 `artifacts/ppo/s3_eval_ckpt_1501789_20261130_210408.json`、逐帧 `sessions/20261130_210240_598679/episode_0008.jsonl`。

**首版备用**：`artifacts/demo/demo_a_det.mp4`（62.5 MB，1 局 DET，存活 28.342s），证据 `artifacts/ppo/s3_eval_demo_det_1ep.json`。

**重录数据（5 局 DET）**：21.177 / 19.017 / 35.647 / **52.264** / 26.488s，均值 30.919s；无 60s 局（deterministic 只固定动作选择，游戏内敌人/弹幕仍随机，5 局波动大属正常）。流程 1 次 TCP 重连（`max_step_gap=5.137s`），用户确认是**手动暂停让画面渲染**所致，非代码 bug；这批仅作演示素材，不作验收证据。

**重录步骤（5 局挑最长）**：

1. 启动游戏、进 1-1、`F4` 布场，确认训练态 `TrainingMode=ON` / TCP 8765 监听。
2. 打开录屏工具（OBS 或 Xbox Game Bar `Win+Alt+R`），选中游戏窗口，开始录制。
3. 跑 5 局 deterministic（带 `--record`；不写 `--out`，让脚本自动生成唯一文件名，避免覆盖历史证据）：

```powershell
cd D:\AI_dungen
.\.venv\Scripts\python.exe .\scripts\eval_ppo.py `
  --ckpt artifacts/ppo/ckpt_1501789.zip `
  --episodes 5 --deterministic --record
```

4. 跑完终端会打印本次 JSON 路径（形如 `s3_eval_ckpt_1501789_<时间戳>.json`）。从 `episodes` 数组里挑 `survival_s` 最大的一局；逐帧录制的 `sessions/<时间戳>/episode_XXXX.jsonl` 编号与 `index` 对应（从 1 起）。
5. 录制时按"每局开始 → 局号"，跑完剪出最长那局对应的时间段；或用对应 episode 的逐帧 JSONL 定位。
6. 保存到 `artifacts/demo/demo_a_det_60s.mp4`。验收：能看出玩家在主动躲避（移动 + 翻滚），不是贴墙或原地转圈；**游戏内存活 30–60 秒**（timescale=2 下视频时长约 15–30 秒，第 4 局 52.264 游戏秒 → 26.6 秒视频）。

> **证据纪律**：`eval_ppo.py` 的 `--out` 默认值已从固定的 `s3_eval_500k.json` 改为唯一的 `s3_eval_<ckpt>_<时间戳>.json`（ADR-041 后续）。首版误覆盖的 v1 20 局证据已完整恢复，`pass=false` 与全部数值未改。

### 8.3 收尾清单（按失败口径重置）

- [~] 历史视频已录：`demo_a_det_60s.mp4`（第 4 局 52.264 游戏秒 / 26.6s），但基于未封门/卡门局，**作废**；
- [~] 随机 / 规则 bot / PPO 对照表已写入，但 PPO 行**作废**；
- [x] 规则 bot 偏离记录在 `DECISIONS.md` ADR-041（仍有效）；
- [x] 本报告链接到 `STATE.md` / `NEXT.md` / `S3-failure.md`；
- [ ] 修复封门/卡门后重训、重录。
