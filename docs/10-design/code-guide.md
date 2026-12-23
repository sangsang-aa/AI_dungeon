# 代码指南（Code Guide）

> 更新时间：2026-12-23 · 分支 `codex/adr135-move-roll`
> 用途：一页看懂「现在工程有哪些代码、每个文件干什么、主线怎么跑」，减少逐文件翻找。
> 状态和决策仍以 `docs/00-status/{STATE,NEXT,DECISIONS}.md` 为准；本文件只做代码地图。

---

## 0. 当前一句话

固定 20×20 房间、3 只 Bullet Kin、上限 60 秒、仅九选一移动（停 + 8 方向）。
**ADR-134** 的 512 局多帧混合采样 PPO 已通过固定房验收：确定性 50/50 无伤，原分布采样 50/50 满时（36 局无伤），两组均无长停受伤。
**下一步 ADR-135** 在原三敌环境恢复翻滚（`[9,2]`）训练，通过后冻结权重，再加 1 只蓝色霰弹枪敌怪做独立测试。`adr135_probe.py` 只验证离线组件，运行代码仍是仅移动。

---

## 1. 目录结构

```text
D:\AI_dungen\
├─ game/EtgGym/                  C# 插件（BepInEx + HarmonyX，net35）
│  ├─ Plugin.cs                  Unity 生命周期、输入注入、状态采集、训练模式、暂停/恢复、F4 固定房入口
│  ├─ Arena/ArenaController.cs   固定房生成、软重置、3 敌出生、房间校验
│  └─ Net/                       TCP 8765 服务端（按行 JSON 请求/应答）
├─ python/etg_gym/               环境、观测、特征、奖励、包装器（19 个模块，约 4,400 行）
├─ scripts/                      实验与工具脚本（110 个，按 ADR 编号命名）
├─ tests/                        43 个单测文件，共 193 项（unittest）
├─ docs/                         状态/决策/报告/操作/设计（见 docs/README.md）
├─ artifacts/                    本地证据与权重（git 忽略，不进版本库）
├─ .venv/                        Python 3.12 + torch + SB3
├─ START_HERE.md                 导航入口
└─ AGENTS.md                     工作协议（ADR 先行、不覆盖证据、测试通过再提交）
```

---

## 2. 架构与数据流（当前主线）

```text
C# 插件 (TCP 127.0.0.1:8765，按行 JSON)
  │  raw obs: player / projectiles.items / room.enemies / room.walls ...
  ▼
python/etg_gym/ipc.py          EtgClient（send_action / recv_obs）
  ▼
python/etg_gym/env.py          EtgGymEnv（reset/step、obs 打包 v2/v3/v4/v4.1、dt reward）
  ▼
python/etg_gym/wrappers.py     DemoAActionWrapper（[move, roll] → 6 维控制；move_only=True → [9,1]）
  ▼
scripts/adr085_mpc.py          Arena（把游戏包成固定房环境；reset 用软重置，禁止 QuickRestart）
  ▼
python/etg_gym/mpc.py          features(raw, prev, age)       → 9×16（5 风险 + 11 上下文）
  ▼
python/etg_gym/horizon.py      HorizonArena（+ 剩余时间列）   → 9×17
                               · 严格校验 seq/ACK/血量/时序；60s 终止
                               · 奖励 = outcome.outcome_step（每秒 0.1 − 失血 − 3×死亡）
  ▼
python/etg_gym/temporal.py     TemporalArena（+ 滞后 1/3/6 帧差分） → 9×65
  ▼
python/etg_gym/mpc.py          DirectionScores  Linear(65→48)→Tanh→Linear(48→32)→Tanh→Linear(32→1)
                               → 9 个打分（每个候选动作共享同一网络）
  ▼
SB3 PPO (Discrete(9))          采样 → 动作 0=停 / 1..8=方向
```

ADR-135 计划把动作改为 `MultiDiscrete([9,2])`（第二维翻滚），并同步改包装器、Arena、HorizonArena、采样/缓冲区与联合对数概率。

### 2.1 关键数据形状

| 层 | 形状 | 说明 |
|---|---|---|
| 候选轨迹特征 `mpc.features` | `9×16` | 每候选 5 个风险列（min成本、对角延续、近距危险、均值、>0.65 占比）+ 11 个上下文列（同向、朝向一致、是否停步、朝向向量、贴墙、敌人/弹幕近距、持续时长、hp、无敌、上一动作是否停） |
| `HorizonArena` 观测 | `9×17` | 16 特征 + `remaining/60` 时钟列 |
| `TemporalArena` 观测 | `9×65` | 当前 16 + 滞后(1,3,6) 各 16 差分 + 时钟 1 |
| 动作 | `Discrete(9)` | 0 停步，1..8 八方向（ADR-135 计划扩展为 `[9,2]`） |
| 轨迹特征内部参数（`mpc.py`） | — | `DT=1/15`、`SPEED=7.0`、`RADIUS=0.35`、`WIDTH=16`、`HORIZON=60` |

---

## 3. `python/etg_gym/` 模块表

| 文件 | 行数 | 作用 / 当前是否在主线上 |
|---|---:|---|
| `ipc.py` | 94 | `EtgClient`：连接 8765，`recv_obs()` 读 JSON 行，`send_action(move,aim,shoot,roll,reload,interact,reset,human,takeover)` |
| `env.py` | 618 | `EtgGymEnv`：Gymnasium 环境；`reset/step`、obs 版本选择（`v2` 默认；v3/v4/v4.1 为旧 BC 线）、旧 dt reward / 反蹲坑 / 一致性因子（`coherence_factor` 等） |
| `wrappers.py` | 709 | `DemoAActionWrapper`（`[9,1]` move_only 或 `[9,2]`；`roll_enabled`；翻滚自动补方向）、`WallEscapeActionWrapper`（ADR-060，未启用）、`TelemetryWrapper`（UDP + 回放录制） |
| `mpc.py` | 112 | 当前主线特征：`paths/clearance/threat_gaps/stop_guard/features`；`DirectionScores` 打分网络（可选固定扣分 `-5*x0 -2*x1`，当前关闭） |
| `horizon.py` | 96 | `HorizonArena` 包装器：加时钟列、60 秒终止、严格帧校验、改用 `outcome` 奖励 |
| `outcome.py` | 33 | `outcome_step`：`reward = 0.1*seconds - hp_loss - 3*death`，`HORIZON=60`、`GAMMA=1`（终点不自举） |
| `temporal.py` | 37 | `TemporalArena` / `LAGS=(1,3,6)`：给 9×17 加滞后差分 → 9×65，首帧复制当前帧 |
| `conditional_move.py` | 31 | `ConditionalMove`（先判停/走、条件给方向的两头网络）、`joint_log_probs`、`choose`（ADR-127/128 离线试验用） |
| `obs.py` | 626 | 旧 obs 打包：v2 / v3 / v4（威胁前置）/ v4.1（敌人威胁前置）；ADR-081/082 遗留，当前 PPO 主线不经过它 |
| `history.py` | 85 | `HistoryBuffer(K)` / `apply_history`：ADR-079 的 K=8 窗口（旧 BC 线） |
| `threat.py` | 113 | `ThreatTracker` / `apply_threat`：ADR-081 挨打热点（旧 BC 线） |
| `policies.py` | 110 | `EtgFeaturesExtractor`：旧 PPO/BC 用的 grid+scalars+rays 特征提取器（旧路线） |
| `bc_data.py` | 528 | 回放重建与数据集：`reconstruct_raw/reconstruct_obs`、`load_dataset`、`load_bot_dataset`、`load_bot_relabel_dataset` 等（旧 BC/DAgger 线） |
| `rule_bot.py` | 223 | RuleBot 规则策略（ADR-071，历史过门交付） |
| `human_demo.py` | 286 | 真人 teleop 键位→Dir8、gate 计算（ADR-064/066） |
| `recorder.py` | 200 | `SessionRecorder`：每局 JSONL 录制 |
| `telemetry.py` | 260 | UDP 遥测（控制台监控用） |
| `policy_probe.py` | 276 | 控制台/策略探针心跳（P3/P4） |
| `__init__.py` | 6 | 包初始化 |

**当前主线实际只用到**：`ipc.py`、`env.py`、`wrappers.py`、`mpc.py`、`horizon.py`、`outcome.py`、`temporal.py`。
**旧 BC 线**（`obs.py`、`history.py`、`threat.py`、`policies.py`、`bc_data.py`）保留作历史证据与旧脚本复验；`conditional_move.py` 是 ADR-127/128 离线双头试验的代码，未进主线。

---

## 4. `scripts/` 地图

命名规则：`adrNNN_*.py` 对应 `docs/00-status/DECISIONS.md` 的 ADR 编号；同一个 ADR 可以有多个脚本（训练 / 评估 / 报告）。

### 4.1 当前主线（ADR-110 → ADR-134）

| 阶段 | 脚本 | 作用 |
|---|---|---|
| 真人数据清洗 | `adr110_clean.py` | 构建 8,388 对的训练副本（剔除开头等待 206 对），写 `train.npz` + manifest |
| 清洗 BC 对照 | `adr110_bc.py` | 复现原 BC（ADR-087），用清洗副本重训（ADR-110 BC）；与旧模型对照 |
| BC 损失对照 | `adr111_paired_bc.py` | **当前 BC 来源**：单种子、同批次，把 206 个等待样本 loss 置零 → `zero_bc.zip`（ADR-111） |
| 关键帧/平衡 BC | `adr124_keyframe_bc.py`、`adr125_balanced_bc.py` | 离线权重再分配（未采用） |
| 条件动作 BC | `adr127_conditional_bc.py`、`adr128_equal_gate.py` | 动停/方向双头（未采用） |
| 时序 BC | `adr130_temporal_bc.py` | 多帧 BC 离线消融（未采用） |
| PPO 基础 | `adr115_ppo.py` | **PPO 基类**：`PARAMS`、`new_ppo(bc, env)`（DirectionScores 初始化自 BC，新列置零）、`FrozenBC`、`references`、`update`、`drift` |
| 时序 PPO | `adr131_temporal_ppo.py` | 9×65 时序 PPO；`plan()`、`capture_episode`、超时恢复 `verify_step_timeout`/`recoverable`、`wall_stats` 等 |
| 混合采样覆盖 | `adr132_coverage.py` | 冻结成对 rollout；`mixture`（0.25·p + 0.75·softmax(6·logits)）与 `sampling` 上下文；人类指标 |
| 8 局混合 PPO | `adr133_mixed_ppo.py` | `LR=2.5e-5`；`configure`、`optimize`、`check_update`、`human_ok` |
| 512 局正式 | `adr134_long.py` | **当前最终训练入口**：512 局，每局提交检查点，可断点恢复；`plan`、`flags`、`severe`、`stop_reason`、`run` |
| 报告/复验 | `adr134_report.py`、`adr131_behavior.py`、`adr131_signal.py`、`adr132_report.py`、`adr133_report.py` | 只读汇总、人类指标、行为/优势审计 |
| 采样评估 | `adr113_watch.py`、`adr114_stability.py`、`adr116_sampling.py` | 单局/4 局/34 局冻结 BC 或 PPO 采样；ADR-117 的 30 局补采用同一套 `adr116_sampling.py` 逻辑 |
| 离线诊断 | `adr118_behavior.py`、`adr119_human_behavior.py`、`adr120_temperature.py`、`adr121_action_scores.py`、`adr122_grouped_actions.py`、`adr123_timing.py`、`adr126_stop_context.py`、`adr129_shot_history.py` | 行为分类、真人基准、温度扫描、动作排名、分组解码、停步段、发弹历史等（只读） |
| 当前分支 | `adr135_probe.py`、`adr135_live.py` | `adr135_probe.py` 离线核对包装器、两个动作分量、联合概率、缓冲区和重载；`adr135_live.py` 实机短测（方向/撞敌/滚中重置），证据 `artifacts/adr135_live/`。见[查证与验收](../30-reports/adr135-move-roll.md) |

### 4.2 共享基础设施（ADR-090~109，仍被主线脚本 import）

| 脚本 | 作用 |
|---|---|
| `adr085_mpc.py` | **核心公共模块**：`Arena`、`SEED=20261221`、`new_model`、`fit_bc`、`assess`、`demos`；被 `adr110+` 大量 import |
| `adr090_stop_damage.py` ~ `adr097_history.py` | 停步/受伤/回报/时序诊断（`adr093_returns`、`adr095_outcome`、`adr096_horizon`、`adr097_history` 等） |
| `adr098_preflight.py` | 实机单遍预检（离线可复验重放） |
| `adr099_sync.py` | `TraceClient`、`traced_arena()`（当前 `Arena` 包一层计时/动作回执追踪） |
| `adr100_episodes.py` | `PPO` 导入、`DirectionScores`、`SEED`、`BC_SHA`、`collect`、`decision`、`build_buffer`、`verify_episode`、`replay_env`、`frame_ok` |
| `adr101_ppo.py` | `StopMonitor`、`check_stats`、`human`、`update`（PPO 更新实现，含 KL 停止线） |
| `adr103_temperature.py` | 冻结模型温度扫描/覆盖检查 |
| `adr105_idle.py`、`adr106_startup.py`、`adr107_restart.py`、`adr108_scores.py`、`adr109_human.py` | 断线、启动时序、重启、风险评分诊断、真人长停逐段跟进 |
| `adr112_starts.py` | 第三轮真人起步跟随统计 |

### 4.3 早期 / 已归档（只在复验旧 ADR 时用，不要当主线）

| 组 | 脚本 | 说明 |
|---|---|---|
| 奖励与翻滚探索 | `anti_camp_smoke.py`、`antipace_smoke.py`、`coherence_smoke.py`、`roll_ablation_smoke.py`、`wall_escape_smoke.py`、`threat_aware_smoke.py` | ADR-057~062 离线验收 |
| 诊断 | `damage_relocation_diagnosis.py`、`death_frame_diagnosis.py`、`wall_escape_ab_diagnosis.py`、`threat_aware_stage_b_diagnosis.py`、`audit_fixed_room.py`、`strategy_rigidity_diagnosis.py` | 只读诊断 |
| 旧 BC / DAgger / 蒸馏 | `bc_train.py`、`eval_bc.py`、`run_dagger.py`、`record_human_demo.py`、`record_human_teleop.py`、`human_demo_smoke.py` 及 `adr065~adr082` 各 smoke、`adr084_alignment.py` | ADR-065~084：已归档；`adr084_alignment.py` 是**时序对齐修复**的历史脚本 |
| 旧 S3 PPO 管线 | `train_ppo.py`、`eval_ppo.py`、`eval_rule_bot.py`、`adr062_*.py`、`adr085_mpc.py` 之外的 `p1/p2/p3/p4/*_smoke.py`、`s3_acceptance.py`、`move_only_smoke.py` 等 | S3 及 P2/P3/P4 控制台时代 |
| 控制台/工具 | `console.py`、`launch_*.bat`、`launch_console.bat`、`launch_train.bat`、`launcher_smoke.py`、`check_env.py`、`obs_preview.py`、`p1_live.py`、`p1_live_wrap.py`、`echo_test.py`、`env_smoke_test.py`、`baseline_random.py` | 辅助 |

### 4.4 smoke 脚本

`adr062_live_shape_calibration.py`、`adr062_stage_b_gate.py`、`adr065_human_teleop_smoke.py`、`adr066_gate_reevaluation.py`、`adr067_bc_smoke.py`、`adr070_dagger_smoke.py`、`adr072_distill_smoke.py`、`adr073_dagger_relabel_smoke.py`、`adr076_dagger_v3_smoke.py`、`adr077_dagger_round2_smoke.py`、`adr078_dagger_round3_smoke.py`、`adr079_history_smoke.py`、`adr081_threat_features_smoke.py`、`adr082_enemy_threat_smoke.py`、`move_only_smoke.py`、`obs_v3_smoke.py`、`env_smoke_test.py`、`p1_smoke.py`、`p2_smoke.py`、`p3_smoke.py`、`p4_smoke.py`、`launcher_smoke.py`（均为离线断言，不连 TCP / 不训练，除特别标注）。

---

## 5. 当前主线参数（ADR-134 512 局）

| 项 | 值 | 位置 |
|---|---|---|
| 观测 | 9×65（16 特征 + 滞后 1/3/6 差分 + 时钟） | `mpc.py` + `horizon.py` + `temporal.py` |
| 动作 | `Discrete(9)`，仅移动；禁翻滚 | `adr085_mpc.Arena`、`DemoAActionWrapper(move_only=True)` |
| 网络 | `DirectionScores`：逐候选共享 MLP 65→48→32→1；`net_arch=[]`、`ortho_init=False`、`share_features_extractor=False`、`fixed_penalty=False` | `scripts/adr115_ppo.py:new_ppo`、`mpc.py:DirectionScores` |
| 初始化 | 复制 ADR-111 `zero_bc` 的 actor（9×16），新增列置零；critic 独立随机 | `adr115_ppo.new_ppo`、`adr131_temporal_ppo.initialize` |
| PPO 参数 | `lr=2.5e-5`（ADR-133/134 覆盖；基类 `PARAMS` 为 5e-5）、`batch_size=128`、`n_epochs=3`、`gamma=1.0`、`gae_lambda=0.95`、`clip_range=0.10`、`ent_coef=0`、`vf_coef=0.5`、`max_grad_norm=0.5`、`target_kl=0.003`、`n_steps=512` | `adr115_ppo.PARAMS`、`adr133_mixed_ppo.LR` |
| 采样 | 混合分布 `0.25·p + 0.75·softmax(6·logits)`（`mix` 模式）；评估同时用确定性/原分布 | `adr132_coverage.mixture/sampling` |
| 奖励 | `0.1*dt - hp_loss - 3*death`；60s 终止；`GAMMA=1` | `outcome.py:outcome_step` |
| 训练日程 | 512 局（每局结束更新）；每 64 局插入 2 局冻结评估；共 628 局（含 100 局正式评估） | `adr134_long.plan` |
| 随机种子 | 训练 `SEED+7000..7511`、阶段评估 `SEED+8000..8015`、正式评估 `SEED+9000..9099`（`SEED=20261221`） | `adr134_long.plan` |
| 行为/安全标记 | `behavior_flags`、`long_hits≥2`、`wall peak>20`、`blocked` 等；严重退化（无切换、单动作 >95%、无移动、受阻过半等）停止 | `adr134_long.flags/severe/stop_reason` |
| 超时恢复 | 仅允许已核验的“局中 TCP 读超时 + 前缀可复算”整局隔离并按原种子重采，最多 3 次 | `adr131_temporal_ppo.verify_step_timeout/recoverable`、`adr134_long` |

当前保留权重：`artifacts/adr134_live/train512.zip`（另存各局 `trainNNN.zip`）。上一代保留：`artifacts/adr115_ppo/train4.zip`（ADR-111 BC 微调）。

---

## 6. 常用命令

```powershell
# 全量单测（当前 193 项）
.\.venv\Scripts\python.exe -B -X utf8 -m unittest discover -s tests

# 只读复验 ADR-134（628 局逐步重放 + 更新复算）
.\.venv\Scripts\python.exe -B -X utf8 -u scripts\adr134_long.py artifacts\adr134_live
.\.venv\Scripts\python.exe -B -X utf8 scripts\adr134_report.py artifacts\adr134_live

# 复验 ADR-111 BC（离线，不连游戏）
.\.venv\Scripts\python.exe -B -X utf8 scripts\adr111_paired_bc.py artifacts\adr111_paired_bc --verify
# 复验 ADR-110 清洗与 BC
.\.venv\Scripts\python.exe -B -X utf8 scripts\adr110_bc.py artifacts\adr110_clean_bc --verify
.\.venv\Scripts\python.exe -B -X utf8 scripts\adr110_clean.py artifacts\adr110_repeat

# 跑一局冻结 BC（需游戏固定房就绪）
.\.venv\Scripts\python.exe -B -X utf8 scripts\adr113_watch.py
```

实机训练/评估前需要游戏已进入固定房（选 Pilot、进 1-1、按 F4），TCP 8765 能返回合法 obs；只读复验脚本不连游戏。

---

## 7. `tests/` 对照

43 个文件、193 项，全部离线：

| 类别 | 测试文件 |
|---|---|
| 环境/动作/协议 | `test_action_wrapper.py`、`test_mpc.py`、`test_horizon.py`、`test_outcome.py`、`test_env_preflight.py`、`test_sync.py`、`test_episodes.py`、`test_episode_ppo.py`、`test_batch_sampling.py`、`test_coverage_audit.py` |
| BC 相关 | `test_clean_bc.py`、`test_paired_bc.py`、`test_keyframe_bc.py`、`test_balanced_bc.py`、`test_conditional_bc.py`、`test_equal_gate.py`、`test_temporal_bc.py`、`test_watch_bc.py`、`test_bot_timing.py` |
| PPO 相关 | `test_clean_ppo.py`、`test_temporal_ppo.py`、`test_adr132_coverage.py`、`test_adr133_mixed.py`、`test_adr134_long.py`、`test_action_ranking.py`、`test_restart_ranking.py`、`test_score_attribution.py`、`test_returns.py` |
| 行为/人类指标 | `test_human_behavior.py`、`test_human_followup.py`、`test_human_timing.py`、`test_start_timing.py`、`test_behavior_roles.py`、`test_restart.py`、`test_stop_damage.py`、`test_stop_scores.py`、`test_history_audit.py` |
| 其它 | `test_temperature_coverage.py`、`test_temperature_scan.py`、`test_shot_history.py`、`test_idle.py` |

跑单个：`.\.venv\Scripts\python.exe -B -X utf8 -m unittest tests.test_adr134_long -v`。

---

## 8. 证据与产物约定

- **报告**：`docs/30-reports/adrNNN-*.md` + 同名 `.json`（指标、逐局结果）。
- **产物**：`artifacts/<adrNNN_...>/`，常见文件：`*.zip`（权重）、`eval.json` / `train.json`、每局 `episode_*.jsonl`、`trainNNN.zip`。`artifacts/` 在 `.gitignore` 中，**只在本机**。
- **不覆盖旧证据**：脚本通常在目标已存在时报错（`FileExistsError` / 检查空目录）；复验只读。
- **当前关键路径**：`artifacts/adr134_live/train512.zip`（ADR-134 最终权重、100 局评估）、`artifacts/adr111_paired_bc/zero_bc.zip`（当前 BC 来源）、`artifacts/adr115_ppo/train4.zip`（旧 PPO 基线）。
- **历史问题**：见 `docs/30-reports/known-issues.md`（时序错位、旧 obs 近似、我的 ADR-079~082 接线 bug 等）。

---

## 9. 高频问题 → 看哪里

| 我想知道 | 先看 |
|---|---|
| 当前进度 / 下一步 | `docs/00-status/STATE.md`、`NEXT.md`、`START_HERE.md` |
| 为什么这样做 / 最新决策 | `docs/00-status/DECISIONS.md`（ADR-110~135 在末尾）、`docs/30-reports/` 对应报告 |
| 观测特征怎么算 | `python/etg_gym/mpc.py`（`features/paths/threat_gaps`）、`horizon.py`、`temporal.py` |
| 奖励/终止条件 | `python/etg_gym/outcome.py`、`horizon.py`（旧 reward：`env.py` 的 `compute_dt_reward`） |
| 动作空间 / 翻滚开关 | `python/etg_gym/wrappers.py`（`DemoAActionWrapper` 的 `move_only` / `roll_enabled`）；ADR-135 报告 |
| 网络结构 | `python/etg_gym/mpc.py:DirectionScores`；条件头 `conditional_move.py:ConditionalMove` |
| 固定房/敌人/重置/协议 | `game/EtgGym/Plugin.cs`、`game/EtgGym/Arena/ArenaController.cs`、`game/EtgGym/Net/`、`python/etg_gym/ipc.py`、`env.py` |
| 训练循环 / 超参 / 种子 | `scripts/adr134_long.py`、`adr133_mixed_ppo.py`、`adr131_temporal_ppo.py`、`adr115_ppo.py` |
| 混合采样 / 覆盖检查 | `scripts/adr132_coverage.py` |
| 超时恢复 / 行为停止线 | `scripts/adr131_temporal_ppo.py`、`adr134_long.py` |
| 真人数据、清洗、BC | `scripts/adr110_clean.py`、`adr110_bc.py`、`adr111_paired_bc.py`、`adr109_human.py` |
| 旧 obs v2/v3/v4/v4.1 | `python/etg_gym/obs.py`、`history.py`、`threat.py`、`bc_data.py` |
| 游戏 API 字段 | `docs/10-design/game-api-notes.md` |

---

## 10. 边界与不要做的事（代码层面）

- 当前固定房只支持 **3 只 Bullet Kin**；ADR-135 的第四只敌怪尚未实现，不要假设环境能生成。
- 当前**运行代码**是仅移动（`move_only=True`）；不要直接改 `move_only=False` 去训练——ADR-135 要求先做接口验收（18 组合 + 联合概率 + 回放）。
- 不要改旧证据/旧报告；复验脚本只读。
- 不要用 `QuickRestart`；重置走 C# `SoftReset`。
- 非平凡改动先写 ADR（`DECISIONS.md`）并经用户批准；每次会话更新 `STATE.md`、`NEXT.md`、`SESSION_LOG.md`。
- 真实训练/评估前确认游戏在固定房且 8765 空闲；失败日志另存不覆盖。
