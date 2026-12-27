# 代码地图

[项目状态](../00-status/STATE.md) · [下一项任务](../00-status/NEXT.md) · [复验手册](../40-ops/RUNBOOK.md)

## 观测与回执框架

2026-12-27 · ADR-199 · **本节只说明观测与回执，新增字段尚未实现。** 总体路线见 [ADR-200 多帧预测与共享 PPO](branch-framework.md)。先描述当前逐敌状态，再结合历史预测动作后果，受伤来源只用于核验。下图为目标接口。

```text
决策前 t    C# 快照 → 逐敌状态、已见弹与地形 → 多帧历史 → 停走滚后果预测
执行期间    游戏记录碰撞、命中和失血事件 ← 执行合法动作 ← 共享 PPO 决策
回执 t+1    新快照 → 下一次决策         事件记录 → 复盘与预测校验
```

### 已部署接口与冻结模型

- [插件](../../game/EtgGym/Plugin.cs)通过本地 TCP 传输 JSON。玩家和敌人的位置取 `CenterPosition`，速度取刚体速度。敌人半径通常取刚体宽度的一半。启用攻击探针后，每个敌人附带自己的枪口、角度和前摇状态。旧 [S2](../20-tasks/S2-obs-reward.md) 的栅格接口、双红 9×71 和下述冻结策略是不同版本。
- [update32 决策入口](../../scripts/adr190_red.py)调用 [路径投影](../../python/etg_gym/course_survival.py)和[枪械适配器](../../python/etg_gym/attack_obs.py)。每次自由决策为 17 个候选各 91 维，包含 14 维几何、32 维课程编码、3 × 15 维枪械输入。动作 0 停步，1–8 步行，9–16 同向翻滚。按钮限制和滚动方向锁保持原样。
- 身体路径最小间距包含起点，后段间距覆盖 0.6859–0.94 秒。两者各自对所有敌人取最小值，无法确定是哪一只敌人。枪线按当前枪口和角度计算。现有[陷阱命中](../../game/EtgGym/ProjectileCourse.cs)与[翻滚接触](../../game/EtgGym/RollEvidence.cs)仅覆盖部分事件。

### 计划一　逐敌直接观测

先用现有快照在 Python 离线构造。按敌人逐行保留身体和枪械关系，再做共享编码。停步允许观察，步行用于脱险，翻滚可穿越危险。每个动作都要能与当前状态和同一时刻的停步路径比较。

| 决策时可见的信息 | 定义与限制 |
|---|---|
| 当前距离与方位 | 房间坐标以格为单位。令 `r = 敌人中心 − 玩家中心`，中心距 `d = ‖r‖`。保留相对位置。需要单位方向时取 `r/d`，重合时方向无效。 |
| 相对接近速度 | 令 `v = 敌人速度 − 玩家速度`，接近速度为 `−r·v/d`，单位格/游戏秒。正为接近，负为远离。重合时不给方向或接近速度赋物理含义。刚体缺失时旧协议可能返回零，需记录可验证范围。 |
| 身体余量 | 当前圆形近似为 `d − 敌人半径 − 0.35`。玩家 0.35 格沿用路径投影。先核对实际碰撞体和坐标偏移，保留中心距与估算余量两种口径。余量不能证明已经受伤。 |
| 同一敌人的攻击状态 | 在原始敌人记录内关联身体、枪口相对位置、朝向和前摇。无枪、动画未知、未播放、正在播放分别处理。禁止把不同敌人的最近身体和最近枪口拼成同一威胁。 |
| 候选动作 | 继续保留已见弹和全程身体扫掠。离线比较 144.4、288.8 ms 的同一敌人间距、相对当前及同时间停步的变化。翻滚另看途中接触与落点。只有当前状态，未来部分均为外推。 |

具体维度、归一化和网络接入待离线验收。实体编号只用于关联和审计。任何候选共享的常数直接加到所有动作分数上都不会改变排序。先验证逐敌状态能和不同候选产生有意义的差异，再决定是否扩展模型。

### 计划二　受伤来源回执

独立的 C# 诊断记录覆盖决策 t 之后到下一回执之间的事件。先查游戏 API，再确认能取得哪些字段。拟保留局标识、动作与回执序号、游戏时间、失血量、接触对象、弹实例及可核实的弹源。分别记录普通敌弹、陷阱弹、身体接触及未知。接触、命中和实际扣血分开，只有可靠关联时才给出致伤来源。多事件无法消歧时保留候选与未知，局界清空缓存。

回执仅供核验，不能进入策略或价值网络，也不追加奖励。旧录像缺失的事件保持未知。策略仍可读取当拍血量、无敌状态及可见物体。禁止用后续回执、真实未来弹道或内部发弹时钟构造当拍输入。

### 验收顺序

1. **Python 离线。** 用合成场景验证接近速度符号、零距、敌人换序、缺枪及同源关联。复用 [23 局近敌复核](../20-tasks/adr198-near.md)，按 8 次停步、7 次步行和对应无伤场景分开报告，保留动作改变与局尾截断。若只有重复信息或依赖未来帧，停止接入。
2. **C# 诊断。** 验证同拍多事件、无敌接触、重复回调、跨局和对象复用。每次失血只计一次，逐局失血与血量变化对账。无法定位的来源保持未知。实机部署另行确认。
3. **兼容与学习。** 原 `survival-gun-v1`、原始录像和 update32 保持可复验。新增输入独立版本，关闭新分支时复现旧分数、价值、动作和锁。历史轨迹只用于离线对照。通过前两项后再评估是否用新采样训练 PPO，保持纯生存奖励和蓝霰留出。不能以停步减少或翻滚增加作为改善依据。

## 实现导航

| 要查的链路 | 从这里开始 |
|---|---|
| 固定房与软重置 | [ArenaController.cs](../../game/EtgGym/Arena/ArenaController.cs) |
| 游戏动作、观测与翻滚回执 | [Plugin.cs](../../game/EtgGym/Plugin.cs) · [RollEvidence.cs](../../game/EtgGym/RollEvidence.cs) |
| 双红 9×71 与方向锁 | [roll_env.py](../../python/etg_gym/roll_env.py) · [逐列说明](../30-reports/adr176-action-audit.md) |
| 回放与课程判分 | [ADR-176 审计](../../scripts/adr176_action_audit.py) · [ADR-177 原型](../../scripts/adr177_curriculum.py)，均为离线工具 |
| 空房课程观测 | [特征](../../python/etg_gym/course_obs.py) · [逐拍复算](../../scripts/adr183_course_obs.py) · [反例](../../tests/test_adr183_course_obs.py) |
| 单排课程 PPO | [策略](../../python/etg_gym/course_policy.py) · [成本](../../scripts/adr184_train.py) · [对照](../../scripts/adr186_compare.py) · [观测](../../scripts/adr187_row.py) · [混合训练](../../scripts/adr188_mixed.py) · [模拟复验](../../scripts/adr188_eval.py) · [实机](../../scripts/adr184_live.py) · [独立复核](../../scripts/adr188_audit.py) |
| 无目标双红迁移 | [预测与打分](../../python/etg_gym/course_survival.py) · [单步训练](../../scripts/adr189_survival.py) · [冻结实机与重放](../../scripts/adr189_live.py) · [压力复算](../../scripts/adr189_pressure.py) |
| 红霰随机布局 | [出生点与重放](../../python/etg_gym/red_layout.py) · [采集](../../scripts/adr190_red.py) · [整局训练](../../scripts/adr190_train.py) · [回执复核](../../scripts/adr190_audit.py) · [时机](../../scripts/adr190_timing.py) |
| 三红定时弹排 | [离线叠加](../../scripts/adr190_wall_check.py) · [实机核对](../../python/etg_gym/red_trap.py) · [测试](../../tests/test_adr191_trap.py) |
| 近敌与四向弹排 | [距离统计](../../scripts/adr192_distance.py) · [四向生成](../../game/EtgGym/ProjectileCourse.cs) · [方向与覆盖测试](../../tests/test_adr192_sides.py) |
| 敌人攻击观测 | [旧轨迹](../../scripts/adr193_legacy.py) · [探针校验](../../python/etg_gym/attack_probe.py) · [采集与复放](../../scripts/adr190_red.py) · [按来源复算](../../scripts/adr193_attack.py) · [测试](../../tests/test_adr193_attack.py) |
| 枪口与候选动作 | [新版观测与适配器](../../python/etg_gym/attack_obs.py) · [停步对照](../../scripts/adr194_obs.py) · [测试](../../tests/test_adr194_obs.py) |
| PPO 初始化比较 | [三种初始化和采样概率](../../scripts/adr195_init.py) · [分布、阈值和几何测试](../../tests/test_adr195_init.py) |
| 四向攻击观测 PPO | [训练与续跑](../../scripts/adr196_ppo.py) · [更新重演与同帧对照](../../scripts/adr196_report.py) · [近敌及奖励复算](../../scripts/adr196_near.py) · [测试](../../tests/test_adr196_ppo.py) |
| 三种敌人与四向陷阱 | [混合重置与弹源](../../python/etg_gym/mixed_eval.py) · [冻结评估](../../scripts/adr197_mixed.py) · [测试](../../tests/test_adr197_mixed.py) |
| 课程弹幕 | [插件](../../game/EtgGym/ProjectileCourse.cs) · [客户端](../../python/etg_gym/course_ipc.py) · [单弹](../../scripts/adr179_single_shot.py) · [布局](../../scripts/adr180_wall.py) · [整排验证](../../scripts/adr181_wall_probe.py) · [走滚对照](../../scripts/adr182_routes.py) |

> 下方各节是 2026-12-24 的 ADR-134/135 代码快照。章节内的“当前”指当时的版本。9×65 对应步行，9×68 对应早期走滚，旧脚本仅供复验。

## 1. 目录结构

```text
D:\AI_dungen\
├─ game/EtgGym/                  C# 插件（BepInEx + HarmonyX，net35）
│  ├─ Plugin.cs                  Unity 生命周期、输入注入、状态采集、训练模式、暂停/恢复、F4 固定房入口
│  ├─ Arena/ArenaController.cs   固定房生成、软重置、3 敌出生、房间校验
│  └─ Net/                       TCP 8765 服务端（按行 JSON 请求/应答）
├─ python/etg_gym/               环境、观测、特征、奖励、包装器
├─ scripts/                      按 ADR 编号组织的实验与工具
├─ tests/                        离线单测（unittest）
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
python/etg_gym/roll_prediction.py  当前帧的翻滚距离、落点敌距、途中最近敌距 → 9×68
  ▼
python/etg_gym/directed.py     LandingScores → 9 个共享打分与 24 个方向特征
                               LandingPolicy → 9 个方向分数与 8 个翻滚对数几率
                               LandingDistribution → [move, roll]
```

ADR-135 的 `scripts/adr135_roll_env.py` 扩展 Arena。预测实验使用 `--directed --landing`。省略 `--landing` 可复验 65 列明确选向组。ADR-134 的入口仍使用九动作。严禁拿不同形状的检查点直接续训。

### 2.1 关键数据形状

| 层 | 形状 | 说明 |
|---|---|---|
| 候选轨迹特征 `mpc.features` | `9×16` | 每候选 5 个风险列（min成本、对角延续、近距危险、均值、>0.65 占比）+ 11 个上下文列（同向、朝向一致、是否停步、朝向向量、贴墙、敌人/弹幕近距、持续时长、hp、无敌、上一动作是否停） |
| `HorizonArena` 观测 | `9×17` | 16 特征 + `remaining/60` 时钟列 |
| `TemporalArena` 观测 | `9×65` | 当前 16 + 滞后(1,3,6) 各 16 差分 + 时钟 1 |
| 翻滚实验 | `9×68` | 前 65 列完全保留，零基第 64 列为时钟，第 65–67 列为本帧翻滚几何信息，停步行补零 |
| 动作 | `MultiDiscrete([9,2])` | 0 停步，1..8 八方向。禁止停步翻滚，滚中固定方向且按钮为 0 |
| 轨迹特征内部参数（`mpc.py`） | — | `DT=1/15`、`SPEED=7.0`、`RADIUS=0.35`、`WIDTH=16`、`HORIZON=60` |

---

## 3. `python/etg_gym/` 模块表

| 文件 | 行数 | 作用 / 当前是否在主线上 |
|---|---:|---|
| `ipc.py` | 94 | `EtgClient`：连接 8765，`recv_obs()` 读 JSON 行，`send_action(move,aim,shoot,roll,reload,interact,reset,human,takeover)` |
| `env.py` | 618 | `EtgGymEnv`：Gymnasium 环境；`reset/step`、obs 版本选择（`v2` 默认；v3/v4/v4.1 为旧 BC 线）、旧 dt reward / 反蹲坑 / 一致性因子（`coherence_factor` 等） |
| `wrappers.py` | 709 | `DemoAActionWrapper`（`[9,1]` move_only 或 `[9,2]`；`roll_enabled`；翻滚自动补方向）、`WallEscapeActionWrapper`（ADR-060，未启用）、`TelemetryWrapper`（UDP + 回放录制） |
| `mpc.py` | 112 | 当前主线特征：`paths/clearance/threat_gaps/stop_guard/features`；`DirectionScores` 打分网络（可选固定扣分 `-5*x0 -2*x1`，当前关闭） |
| `horizon.py` | 96 | `HorizonArena` 包装器：加时钟列、horizon 秒终止（默认 60，可传 180）、严格帧校验、改用 `outcome` 奖励；`attempt_bonus=0.0`（ADR-140）透传 `DodgeTracker` |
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

在现有移动路径上，`roll_prediction.py` 用当前玩家位置与敌人位置、速度估计八向路径。`directed.py` 定义策略与方向锁缓冲区。`dodge.py` 根据游戏事件判断穿弹，`horizon.py` 分列基础分和附加分。ADR-140 起 `dodge.py` 另支持可选 `attempt_bonus`（默认 `0.0` 时与旧行为逐字节一致）：仅训练 `bonus=True` 且起滚帧 `vulnerable=True and threats>0` 时当帧支付，独立受 `MAX_PAID=5` 次/局上限约束，不要求 `matched`；`scripts/adr135_ppo.py` 的 `sampling/probabilities/verify_distribution/capture/replay/optimize` 增加 `roll_lambda=0.0`（只混合 `LandingPolicy` 的 8 个条件 log-odds 与均匀分布，移动 logits 不变，见 ADR-140）。
**旧 BC 线**（`obs.py`、`history.py`、`threat.py`、`policies.py`、`bc_data.py`）保留作历史证据与旧脚本复验；`conditional_move.py` 是 ADR-127/128 离线双头试验的代码，未进主线。

---

## 4. `scripts/` 地图

命名规则：`adrNNN_*.py` 对应 `docs/00-status/DECISIONS.md` 的 ADR 编号；同一个 ADR 可以有多个脚本（训练 / 评估 / 报告）。

### 4.1 移动基线与翻滚实验

第八轮与第九轮的代码入口如下。

| 文件 | 作用 |
|---|---|
| `adr135_roll_env.py`、`adr135_ppo.py` | 观测、联合概率、rollout、更新及回放 |
| `adr135_coverage.py`、`adr135_landing_report.py` | 冻结对照与落点误差 |
| `adr135_short.py`、`adr135_short_report.py` | 每组 8 局更新、4 局冻结及真人行为复核 |
| `adr135_timing.py`、`adr135_directed_report.py` | 独立标定与翻滚时机、方向轨迹检查 |

ADR-143/144 起的新翻滚训练核心（干净自包含、零 `scripts/adr*` import；历史脚本原地保留作回放锚点）：

| 文件 | 作用 |
|---|---|
| `python/etg_gym/roll_env.py` | 单层 `FixedRoomRollEnv`（默认 `(9,68)`，`bullet_geometry=True` 时 `(9,71)`）、`native_only_bonus` 归属、可选训练塑形 `wall_pin_rate`/`idle_roll_penalty`/`idle_roll_max_count` 与 `cross_potential_bonus`/`cross_potential_max_paid`（默认 0 时不改 `reward` 也不新增 `info` 键；开启且 `bonus=True` 时扣减 `wall/idle` 惩罚、对满足门控的原生起滚加 `cross_potential_bonus*cross_potential_factor(raw, m)` 并写对应 `info` 键）、`TraceClient` 与 `Wire` |
| `python/etg_gym/roll_guide.py` | `score_rolls/choose_guided`、`bullet_roll_features`（三列逐方向子弹几何特征）与 `cross_potential_factor(raw, m)`（ADR-146：无敌窗扫掠穿弹势 `C` × 落点安全 `safe`，纯函数、常量 `CP_*`） |
| `python/etg_gym/directed.py` | `RollPolicy`（显式 `mix/roll_lambda` 无 hook）、`BulletRollScores`（`score` MLP 仍读前 68 列，输出 57 维特征） |
| `python/etg_gym/roll_ppo.py` | 官方 `stable_baselines3.PPO` + `RollRunConfig` 预设（`adr141/adr142/adr144/adr145/adr146`）、`build_initial_model`（默认走原 `build_roll_model`；设 `init_from`/`init_sha256` 时校验 sha256 后只载 `policy.state_dict()` 并保留新建干净 Adam，`run_plan` 与 `verify_saved_dir` 共用）、`guided_decide`、`optimize`（外层 `EPISODE_KL=0.003` 门禁不变，可选接入 `apply_roll_aux` C1 条件翻滚行专属 CE + 自适应 KL 预算回退 `aux_budget`/`aux_samples`）、`opportunity_samples`、`capture_episode`/`replay_episode`（两者在 `env.reset()` 前均设 `torch.manual_seed(seed)`；注意 `score` 记账恒等式断言在 `replay_episode` 与 `run_single_episode` 中且同时计入 `pen_total` 与 `cp_total`（`cross_potential_bonus` 累加））、`run_plan` 与只读 `verify_saved_dir` |
| `python/etg_gym/roll_metrics.py` | 纯指标/诊断函数与 `totals_summary` |
| `scripts/roll_train.py` | 薄入口：`--preset`、`--live`（实机须另行获批）、`--verify-history`（只读离线复验） |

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

## 5. 仅移动基线参数（ADR-134 512 局）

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
# 全量单测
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

ADR-140/141 探索实验：`python/etg_gym/roll_guide.py`（几何威胁 slab 与 8 向穿弹评分，纯函数无状态）；`scripts/adr141_guided_roll.py`（`guided_decide` 定向注入+策略 logp 记账、capture/replay 兼容封装、阶段 2 退火表）；`scripts/adr141_guided_live.py`（ADR-141 阶段 1 冻结 2 局探针与 `--verify`）；`scripts/adr141_guided_short.py`（ADR-141 阶段 2 24+2 局训练脚本，仅在门禁达标且获批后 `--live`）。
ADR-142 对称赌注奖励实验：`dodge.py`/`horizon.py` 支持可选 `effective_bonus`/`effective_max_paid`（默认 0.02/5 兼容旧版，`None` 不封顶）；`scripts/adr142_symmetric_short.py`（+0.5/次无上限、与 ADR-141 同种子同退火配对训练，支持断点续跑与离线独立复验；实机证据 `artifacts/adr142_symmetric_roll/train_20261225_102828/` 已复验通过）；`scripts/adr142_reward_smoke.py`（阶段 0 离线奖励算术与兼容性验证）；测试 `tests/test_adr142_reward.py`。

离线测试按功能分组。翻滚新增测试见 `tests/test_adr135_*.py`、`tests/test_dodge.py`、`tests/test_adr140_roll_explore.py` 与 `tests/test_adr141_roll_guide.py`。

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

- 当前固定房默认支持 **3 只 Bullet Kin**；ADR-136 阶段 0/1 已实现并实机验证可选第 4 只红色霰弹枪敌怪（`BulletShotgunMan`，配置 `Training.RedShotgunEnemy=true` 时生成，默认关闭）。阶段 2 待确认；不要假设未开启配置时环境会生成 4 敌。
- 新翻滚实验经 `adr135_coverage.py` 采集、`adr135_ppo.py` 回放，`adr135_landing_report.py` 核对预估落点和旧反例。原版 `adr134_long.py` 仍只支持移动。见[复验命令](../40-ops/RUNBOOK.md#adr-135-翻滚观测复验)。
- 不要改旧证据/旧报告；复验脚本只读。
- 不要用 `QuickRestart`；重置走 C# `SoftReset`。
- 非平凡改动先写 ADR（`DECISIONS.md`）并经用户批准；每次会话更新 `STATE.md`、`NEXT.md`、`SESSION_LOG.md`。
- 真实训练/评估前确认游戏在固定房且 8765 空闲；失败日志另存不覆盖。

## 11. ADR-147 翻滚结算与对照

[训练入口](../../scripts/roll_train.py)按预设调用 [roll_ppo](../../python/etg_gym/roll_ppo.py)。`capture_episode`、`replay_episode`、`check_rejection` 用同一决策标签恢复起滚来源。`mix` 入参沿用旧训练标记，实际方向锐化还取决于 `cfg.sharpen_moves`，训练和评估分别核对。

[roll_env](../../python/etg_gym/roll_env.py) 把起滚来源传给 [DodgeTracker](../../python/etg_gym/dodge.py)，事件按原编号在 [roll_metrics](../../python/etg_gym/roll_metrics.py) 统计。查重叠窗口时用 [roll_credit_audit](../../python/etg_gym/roll_credit_audit.py) 的 `audit_windows` 和 `payments`。冻结采样与复验用 [adr147_settlement](../../scripts/adr147_settlement.py)，逐个补分复算优势用 [adr147_advantage](../../scripts/adr147_advantage.py)。

[ADR-148](../30-reports/adr148-credit.md) 在 [roll_ppo.py](../../python/etg_gym/roll_ppo.py) 的 `replay_episode` 通过回放后调用 `training_rewards`。原始回执保留实际发分时刻，`build_buffer` 从回填后的序列构造 PPO 奖励并独立验算 GAE。逐笔比较和试更新见 [adr148_credit.py](../../scripts/adr148_credit.py)。

[ADR-149 配对短训](../../scripts/adr149_paired.py) 调用统一单局训练和回放入口，每组独立权重与优化器，按 `schedule` 交替顺序。使用 `summarize` 汇总实际分钟数与动作频率。固定旧帧的方向和按滚概率由 [adr149_probe](../../scripts/adr149_probe.py) 另行复核。

[ADR-150 起滚风险复盘](../../scripts/adr150_roll_risk.py) 逐局加载当时使用的检查点，在前一帧重建八方向特征和概率，后续帧只用于核对结果。[弹速对照](../../scripts/adr150_velocity.py) 从同一批位置记录估算位移比例，离线对比弹道预警，未写回环境。

[ADR-151 观测字段表](../30-reports/adr151-observation-audit.md)对照当前 9×71 与网络、奖励的依赖。离线脚本 [physics](../../scripts/adr151_physics.py) 核对跨阵容弹速和位置，[observation](../../scripts/adr151_observation.py) 从通信记录重放并按原动作重组输入，比较决策与标签，[walls](../../scripts/adr151_walls.py) 对照同向步行的边界误差。

[ADR-152](../30-reports/adr152-projectile-probe.md) 由 [ipc.py](../../python/etg_gym/ipc.py) 在 reset 时显式开启诊断。[ProjectileProbe.cs](../../game/EtgGym/ProjectileProbe.cs) 跟踪弹的生命周期，[RollEvidence.cs](../../game/EtgGym/RollEvidence.cs) 在起滚和保护帧碰撞处记录编号。[采集与重放](../../scripts/adr152_probe.py)核对开关和完整通信，[离线核查](../../scripts/adr152_audit.py)按同一编号比较位移、碰撞框和原地相交时间，再与实际穿弹求交。候选速度只用于离线分析。

[ADR-153 逐弹速度](../30-reports/adr153-velocity.md)由 [ShotVelocity.cs](../../game/EtgGym/ShotVelocity.cs)统一读取当前速度，RollEvidence 在起滚和 Plugin 在发送时分别调用。[roll_env.py](../../python/etg_gym/roll_env.py) 用 shot_velocity=1 选择新版，[env.py](../../python/etg_gym/env.py) 在重置和后续回执调用 [ipc.py](../../python/etg_gym/ipc.py) 的版本校验。旧版默认值为 0。[复验脚本](../../scripts/adr153_velocity.py)分别支持历史试算、实机采集和复验。[空滚分析](../../scripts/adr153_idle.py)只在事后读取以后的弹帧。

[ADR-154 步行边界](../30-reports/adr154-walk.md)由 [roll_env.py](../../python/etg_gym/roll_env.py) 显式传递 `walk_bounds=1` 到 [mpc.py](../../python/etg_gym/mpc.py) 的路径与特征计算。[翻滚预测](../../python/etg_gym/roll_prediction.py)与步行共用 Pilot 边界常量。[停步诊断](../../python/etg_gym/roll_metrics.py)从每局 info 读取版本，缺省 0。[双版本回放](../../scripts/adr154_walk.py)检查输入差分、动作与奖励，[墙带对照](../../scripts/adr154_margin.py)核查旧扣分与可达边界的差别。[回归测试](../../tests/test_adr154_walk.py)覆盖四边、转向、版本隔离和跨局历史。

[ADR-155 后半程复验](../30-reports/adr155-tail.md)的[离线脚本](../../scripts/adr155_tail.py)由 predict 仅按决策帧计算八向分段距离，follow 按后续回执确定保护区间、落地、受伤与下一滚。episode 用实际方向核对旧输入、有效事件及候选弹，wired 用本地通信重放诊断局。[测试](../../tests/test_adr155_tail.py)覆盖闭区间、相切、墙边、连滚及截尾。

[ADR-156 翻滚观测](../30-reports/adr156-window.md)由 [roll_env.py](../../python/etg_gym/roll_env.py) 在 `roll_window=1` 时调用 [roll_guide.py](../../python/etg_gym/roll_guide.py) 的 full_roll_features。返回 9×3 的后三列与 8 个方向的不确定段诊断，停步行全零。旧选择器和潜力分仍用原公式。[回放](../../scripts/adr156_window.py)核对版本、原始通信与 ADR-155 的预测，[独立核查](../../scripts/adr156_probe.py)按子弹编号和逐段计算复验，[测试](../../tests/test_adr156_window.py)检查边界时间、墙损失及版本隔离。

[旧穿弹反例](../../scripts/adr156_misses.py)按决策帧拆分每颗弹，检查第 68 列的原位威胁筛选和采样重叠。只在同一帧对照原弹速与试算弹速。

[ADR-157 时序脚本](../../scripts/adr157_timing.py)的 probe_detail 按编号核对决策和回执中的威胁、起滚集合、首次观测与穿过回执。potential 分解穿弹和安全因子，payment 分开维护两种时点的支付上限。episode 复核实付与独立结算，训练缓冲回填另由 training_rewards 复算。[测试](../../tests/test_adr157_timing.py)含已记录的威胁编号变化案例。

[ADR-158 潜力分对照](../../scripts/adr158_potential.py)复用 ADR-157 的 episode，按原轨迹验证结算。allocate 分开计数，ledger 记录每次起滚的到账和缓冲位置，compare 用逐步递推和单笔贡献交叉核对优势。origins 记录其他翻滚的潜力分对本次起滚的贡献。[测试](../../tests/test_adr158_potential.py)包含同帧跨滚、独立上限、窗口否决与真实反例。

[ADR-159 方向与计数](../../scripts/adr159_exploration.py)由 context 确定最早到达的原位威胁，visit 维护各组计数。intervention 重建运动风险及滞后差分，history_control 保持场景不变并旋转上一动作信息，evaluate 比较固定权重和锐化。analyse 校验实际采样 logp，冻结模型仅用于离线推理。[测试](../../tests/test_adr159_exploration.py)覆盖旋转、原输入不变、相对方向及计数隔离。

[ADR-160 分布原型](../../python/etg_gym/roll_split.py)仅供离线使用。SplitActions 从原策略冻结的对数概率重建两个分支，replace_roll 只更改翻滚条件方向。RollDirectionHead 在八行方向观测上共享一组单独训练的参数，初始化全零。[复验脚本](../../scripts/adr160_split.py)核对采样概率、锁定、动作与几何风险，[测试](../../tests/test_adr160_split.py)含梯度隔离、极小概率和确定性平局。

[ADR-161 独立修正头](../../python/etg_gym/roll_residual.py)继承 RollDirectionHead，distribution 在冻结的条件方向对数概率上加修正。prior 与 temperature 控制探索先验，explore 只选择使用哪套先验，不关闭修正梯度。[离线复核](../../scripts/adr161_residual.py)复算零初始化、局部导数、抽样与几何风险。[测试](../../tests/test_adr161_residual.py)含合成更新、锁定、温度和梯度隔离。未注册到正式 PPO。

[ADR-162 空滚扣罚](../../scripts/adr162_idle.py)只做固定动作离线对照。replay 复用 ADR-157 的起滚和截止窗口，核对有效分回填。fees 按局分配扣罚和免罚名额。compare 在原 PPO 序列上只改变空滚项，用 ADR-158 的 gae 和 contribution 对账。diagnose 只统计有弹号的脚本，不给旧训练补标签。见[测试](../../tests/test_adr162_idle.py)。

[ADR-163 独立方向实验](../../python/etg_gym/roll_trial.py)仅限离线。DirectionTrial.replay_env 复用旧奖励配置并显式设置新版观测，reconstruct 从原始状态核对观测。distribution 只替换训练采样先验。sample 保存冻结输入和原分布，loss 复用相同先验计算 PPO 策略裁剪损失。尚无实机采集、价值更新或检查点恢复。[复算](../../scripts/adr163_direction.py)分开处理历史 PPO 与新版实机脚本。[测试](../../tests/test_adr163_direction.py)覆盖版本、概率守恒、方向锁、快照和合成梯度。

[ADR-164 整局更新](../../python/etg_gym/roll_loop.py)由 DirectionLoop.run 采集新动作，verify 独立复验，Learner.optimize 在副本上训练方向与价值，最后写 accepted.json。restore 核对训练来源、版本、父检查点与优化器。合成和实机配置隔离。[合成客户端](../../scripts/adr164_loop.py)验证逐局更新与恢复。[冻结诊断](../../scripts/adr164_gate.py)只读观测检查方向修正的理论上限。[测试](../../tests/test_adr164_loop.py)覆盖拒局、篡改、KL 与保存失败。

[ADR-165 翻滚门控](../../python/etg_gym/roll_gate.py)中 GatedRollHead 先计算方向修正再独立修正走滚概率，GateLearner 同时核对分解及平铺 KL，GateLoop 限定合成配置。[离线脚本](../../scripts/adr165_gate.py)复用 ADR-164 的 run_arm，新采样训练与冻结历史画面分开，参见[测试](../../tests/test_adr165_gate.py)。

[ADR-166 实机冻结入口](../../scripts/adr166_frozen.py)沿用整局采集与重放，单独检查概率空间的距离分配，禁用恢复和更新。[三局独立覆盖](../../scripts/adr166_coverage.py)只改变预定种子，逐帧记录分布改变、起滚与选向，参见[测试](../../tests/test_adr166_frozen.py)。

[ADR-167 双红小批实机 PPO](../../scripts/adr167_pilot.py)用 Pilot 选择方向或门控学习器，按轮换计划管理三条独立检查点链。rejection 复核拒局前缀，replay 在副本上复算完整更新。[只读分析](../../scripts/adr167_report.py)检查同弹动作的逐批优势、末次概率和 ADR-166 固定画面的走滚排序，参见[测试](../../tests/test_adr167_pilot.py)。

[ADR-168 离线方向消融](../../scripts/adr168_prior.py)复用 ADR-167 的来源核对与固定画面。variant 只替换八向条件概率，decision 计算排名和超过步行的临界值，screen 检查行为条件。[边界测试](../../tests/test_adr168_prior.py)覆盖并列、方向锁、概率漂移和风险否决。

[ADR-169 方向分差](../../scripts/adr169_margin.py)在每次更新前后比较同一目标方向与最强其他方向。cross_check 复核 ADR-168 末次结果，transfer 检查独立成功和接触动作。[单测](../../tests/test_adr169_margin.py)覆盖并列、竞争方向切换和风险条件。

[ADR-170 方向试算](../../scripts/adr170_weight.py)按 71 列拆解分差，place 分别实现方向内与走滚联合归一化，metrics 复核 19 个案例及冻结画面。[前段相交补测](../../scripts/adr170_window.py)只改方向头第 68 列，核对无威胁帧和新增选滚风险。见[测试](../../tests/test_adr170_weight.py)。

[ADR-171 时机和方向](../../scripts/adr171_split.py)复用 ADR-167 的回放与拒局复算，分别让前段相交改动联合翻滚分数或单独调整走滚门控。[固定帧](../../scripts/adr171_check.py)、[实机汇总](../../scripts/adr171_report.py)和[时机梯度](../../scripts/adr171_signal.py)独立只读运行。[训练测试](../../tests/test_adr171_split.py)与[筛选测试](../../tests/test_adr171_report.py)检查分支、恢复与行为门槛。
