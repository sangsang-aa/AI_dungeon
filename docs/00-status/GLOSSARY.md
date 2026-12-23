# 术语表（GLOSSARY）

> 规则：每引入一个新概念，就在这里加一行。
> 写法：一句话解释 + 在本项目里对应什么。不要写教科书长段。

---

## RL 术语

| 术语 | 一句话 | 在本项目里 |
|---|---|---|
| Agent | 做决策的 AI | 我们的 PPO 策略网络 |
| Environment | 接收动作、返回状态和奖励的世界 | 游戏 + BepInEx 插件 |
| Observation / State | AI 看到的局面 | 栅格图 + 标量 + 最近子弹射线 |
| Action | AI 能做的操作 | 移动 / 瞄准 / 射击 / 翻滚 / 换弹 / 交互 |
| Reward | 每一步的分数 | 存活加分、受伤扣分、死亡大扣分 |
| Episode | 一局 | reset 到死亡 / 清房 / 超时 |
| Policy (π) | 状态到动作的映射 | 神经网络 |
| Value (V) | 这个局面未来能拿多少分 | Critic 网络 |
| Advantage (A) | 这个动作比“平均水平”好多少 | PPO 的核心学习信号 |
| Return / Discount (γ) | 未来奖励打折后加起来 | γ=0.99 |
| Policy Gradient | 提高“好动作”的概率 | PPO 的优化目标 |
| PPO | 一种稳定、常用的策略梯度算法 | SB3 里的默认算法 |
| Clip | 限制每次策略更新的幅度 | `clip_range=0.2` |
| GAE | 一种低方差的优势估计 | `gae_lambda=0.95` |
| Entropy | 策略的随机程度，用来鼓励探索 | `ent_coef=0.01` |
| On-policy | 只用当前策略产生的数据 | PPO 属于这一类 |
| Off-policy | 可以用旧策略的数据 | DQN / SAC |
| Reward Shaping | 加中间奖励引导学习 | 伤害、击杀、存活分 |
| Reward Hacking | AI 钻奖励空子 | 贴墙转圈、不打敌人 |
| Curriculum | 先易后难 | 1 敌人 → 3 敌人 → 随机 |
| Action Repeat | 同一个动作保持多久 | S3 起按游戏时间每 1/15 秒决策一次（15Hz） |
| Vector Env | 同时跑多个环境 | 后期多开游戏实例 |
| Behavior Cloning (BC) | 用示范数据做监督学习 | 人类 / 规则 bot 录像预训练 |
| Baseline | 用来对照的简单策略 | 随机动作、规则 bot |
| TensorBoard | 看训练曲线的工具 | `tb/` 目录 |

---

## 项目术语

| 术语 | 一句话 | 在本项目里 |
|---|---|---|
| BepInEx | Unity Mono 游戏的 mod 框架 | 5.4.21.0 x64 |
| Harmony / HarmonyX | 运行时给游戏方法打补丁 | 交叉校验子弹生命周期 |
| net35 | .NET Framework 3.5 目标框架 | 插件必须用，和游戏运行时一致 |
| forced-input | 游戏自带的“强制输入”通道 | `usingForcedInput` / `forcedInput` |
| PreventPausing | 陷阱字段：true 会禁用非移动输入 | 会让 `AcceptingNonMotionInput=false`，瞄准/射击失效；训练中禁用 |
| `forceAimPoint` | 强制瞄准点 | 类型是 `Vector2?`，不是 `Vector3` |
| `StaticReferenceManager` | 游戏维护的全局对象列表 | `AllProjectiles` / `AllEnemies` |
| `AIActor` | 敌人基类 | Bullet Kin 也是 `AIActor` |
| Bullet Kin / BulletMan | 第一层基础敌人 | prefab 名 `BulletMan`，guid `01972dee…dad5` |
| `RoomHandler` | 房间逻辑（`Dungeonator` 命名空间） | `GetActiveEnemies` / `IsSealed` |
| Soft Reset | 房间软重置 | 清怪、清弹、复位玩家，不重载整局 |
| Death Guard | 训练死亡拦截 | 拦截玩家 `HealthHaver.Die`，恢复 1 HP 后执行 Soft Reset，不返回 Breach |
| `EtgGymEnv` | S1-D Gymnasium 封装 | `python/etg_gym/env.py`；TCP reset/step；MVP Dict obs |
| grid / scalars / rays | S2 观测 v2 | 7×64×64 / 20 维 / 8 颗最近敌弹×4 |
| `death_count` | 死亡事件计数 | DeathGuard 每拦截一次 +1；用于 `terminated` |
| near_miss | 近失弹奖励项 | 当前步未受伤且敌弹 <0.6m，单步封顶 0.2 |
| IPC | 进程间通信 | C# ↔ Python 的 TCP + JSON |
| Watchdog | 看门狗 | 检测暂停并在 1 秒内恢复 |
| `Time.timeScale` | 全局时间缩放 | 0 = 暂停；2 = 2 倍速 |
| Grid | 以玩家为中心的局部栅格 | `7×64×64` |
| Scalars | 一维数值向量 | 血量、弹药、冷却等 20 维 |
| Rays | 最近子弹的极坐标特征 | 最近 8 颗子弹 × 4 个值 = 32 |
| Pilot | 固定训练角色（飞行员） | prefab path `PlayerRogue`；所有训练只用 Pilot，非 Pilot 拒绝布场 |
| Character Select | 开局选人界面 | F4 自动选中 Pilot；走正常 `CharacterSelectController.Do()` |
| Demo A | 第一阶段目标 | 单房间、只移动/翻滚、存活 60 秒 |
| S0 / S1 / S2 / S3 | 项目阶段 | 可行性 / 通信 / 观测奖励 / 训练 |
| DoD | Definition of Done | 见 `AGENTS.md` |

---

## 容易混淆

| 说法 | 正确理解 |
|---|---|
| “AI 训练” | 本项目是**强化学习**，不是监督学习；没有标注数据，靠奖励试错 |
| “模型越大越好” | 不是；小 CNN 足够，瓶颈在环境和奖励 |
| “loss 下降 = 变强” | 不一定；看 `ep_rew_mean` 和评估结果 |
| “4x 加速一定更快” | 不一定；可能穿模/卡物理，先验证 2x |
| "F12 测试瞄准" | F12 被 Steam 截图占用，训练不依赖 F 键 |

---

## S2 新增

| 术语 | 一句话 | 在本项目里 |
|---|---|---|
| obs v2 | 原始实体观测（玩家/敌人/子弹/墙） | C# 发 JSON，Python 光栅化 |
| active projectile | 真正在场上的子弹 | `activeInHierarchy && isActiveAndEnabled` |
| `death_count` | 死亡拦截次数，单调递增 | 判断 episode 终止，不能只看 `hp<=0` |
| reward v1 | 第一版奖励 | 存活 +0.067/步、伤害 -1、死亡 -10 |
| baseline | 对照策略 | 随机动作跑 10 局，作为 S3 的参照 |

---

## S3 新增

| 术语 | 一句话 | 在本项目里 |
|---|---|---|
| decision interval | 两次决策之间的游戏时间 | 固定 15Hz（1/15 秒） |
| dt reward | 按时间差给奖励，而不是按 step | `survival = dt * 1.0` |
| `DemoAActionWrapper` | 把 2 维动作映射到 6 维 | `[move, roll]` → `[move,0,0,roll,0,0]` |
| `MultiInputPolicy` | SB3 处理 Dict 观测的策略 | grid + scalars + rays |
| `ep_rew_mean` | 最近若干局的 Episode 奖励均值 | TensorBoard 首要指标 |
| gamma / horizon | 折扣因子与有效视野 | 15Hz 下 `gamma=0.99` ≈ 6.7 秒 |
| checkpoint | 训练中途保存的模型 | 每 50k steps 存一次 |

---

## S2.5 新增

| 术语 | 一句话 | 在本项目里 |
|---|---|---|
| background mode | 游戏失焦后仍继续跑逻辑 | `KeepGameFocused=false` + watchdog / Harmony |
| telemetry | 训练进程发给控制台的实时数据 | UDP `127.0.0.1:8767` |
| recorder | 把每步写进文件 | 每局一个 JSONL |
| policy probe | 读取策略的 entropy/value/动作概率 | 每 10 步一次 |
| danger score | 当前局面有多危险 | 子弹距离/数量/HP 的启发式 |
| uncertainty | 策略有多犹豫 | entropy / 最大 entropy |
| value estimate | Critic 对未来奖励的估计 | `V(s)` |
| stop.flag | 控制台请求训练优雅停止的文件 | `artifacts/console/stop.flag` |
| P0–P4 | S2.5 的五个子阶段 | 后台/遥测/控制台/难度/启停 |
| watchdog 抖动 | 受击/死亡序列 `RegisterTimeScaleMultiplier(0f)` 把 ts 乘成 0，watchdog 只清 GameManager 自己的乘数→反复拉锯 | P0 实测 30min 501 次，其中 `paused=False` 879 次 / `paused=True` 仅 1 次；根治靠 `BraveTime.ClearAllMultipliers()`（ADR-029） |
| BraveTime 时间乘数 | 游戏用乘数栈算 `Time.timeScale=∏multipliers` | 受击/过场注册 0 乘数会冻结时间；`ClearMultiplier(source)` 只清单个源，`ClearAllMultipliers()` 全清 |
| TrainingMode | 插件的运行时训练开关，决定是否启用 watchdog / TCP 注入 | 默认 false；P 键切换 / TCP 连接自动置 on / cfg `TrainingModeOnStart`；关闭时纯游玩零干扰 |
| watchdog unfreeze | 修正后的 watchdog 行为：只清 timescale 乘数、放行真实暂停 | `if (gm.IsPaused) return` 后只处理 `ts<=0.001f`；日志 `watchdog unfreeze paused=False`（ADR-029b）；不再有 `ForceUnpause`，手动 Esc 永不被吃 |
| FocusPausePatch | 拦 `GameManager.OnApplicationFocus(bool)` 的 Harmony 前缀 | 仅训练态失焦（`TrainingEnabled && !focusStatus`）时跳过 `Pause()` 并保留 `m_applicationHasFocus`；手动 Esc 走输入系统不经过此方法故不受影响（ADR-029c） |
| `last_raw_obs` | `EtgGymEnv` 的公开只读属性 | 返回最近一帧 C# raw dict，供遥测/录制使用 |
| TelemetryWrapper | 遥测/录制的唯一集成点 | `TelemetryWrapper(DemoAActionWrapper(EtgGymEnv))` |
| reset event | 一局开始的遥测事件 | `type="reset"`，控制台据此清空地图/指标 |
| episode index | 第几局 | 控制台直接显示遥测 payload 的 `episode`，本地不 +1（ADR-032） |
| flush_every | 录制每 N 步落盘一次 | 默认 100，防止崩溃丢尾部 |
| `payload_to_raw` | 把精简遥测包还原成 `obs.grid_obs` 的输入形状 | 顶层 `enemies` → `room.enemies`；列表 `projectiles` → `projectiles.items` |
| `project_cells` | 把 payload 投影成 4 个 64×64 布尔 mask | wall / enemy / bullet / player |
| live / stale / no-data | 控制台数据状态 | `age = now - last_valid_recv`；live ≤0.5s；stale >0.5s；no-data 未收到 valid 包 |
| headless pump | 无窗口驱动控制台跑固定帧数 | `ConsoleApp(headless=True).pump(frames) -> stats` |
| evidence JSON | P2 验收落盘证据 | 固定 key：`pass/received/valid/bad/render_fps/frames/reset` |
| implicit reset | 丢掉 reset 包时的兜底 | `episode` 缺失/≤当前值或 `seq` 回退 → 清空并记日志 |

| hazard / 环境危险物 | 坑洞/陷阱/障碍 | 控制台 P2 **不显示**（ADR-033：C# 未采集，通道 3/4/5 空置）；游戏侧对应 CellType.PIT / IsTrapZone / breakable |

## S3-B 新增

| 术语 | 一句话 | 在本项目里 |
|---|---|---|
| `EtgFeaturesExtractor` | 把 7 通道 grid 当空间信号处理，而不是展平成向量 | 3 层 CNN（3136 维）+ `scalars/rays` 52 维 → 256；SB3 `MultiInputPolicy` 专用（ADR-035） |
| 同 env eval | 用训练进程自己的唯一 TCP 连接做评估 | 禁用 `EvalCallback` 第二 env（会被单客户端 server 踢线）；每 50k 块后跑 5 局，最终 20 局 10+10 |
| 分块训练 | 每次 `learn` 固定 50k 步，块间 eval/checkpoint | `--timesteps` 是本次新增步数；`--resume` 后绝对步数与 `ckpt_<step>.zip` 编号继续 |
| `ckpt_interrupt.zip` | Ctrl+C / 异常时的止损 checkpoint | `--resume` 可继续；`num_timesteps` 不回零 |
| 2x 游戏时间 | cfg `Timescale=2` 下 scaled `Time.time` 翻倍 | 每游戏秒仍 15 次决策；wall-clock 吞吐约翻倍，日志稳态断言 `ts=2.00` |
| `--no-udp` | 不让训练进程向 P2 控制台发 UDP 帧 | 控制台关闭时训练照常；默认开启遥测供并行只读观看 |
| `nonfinite_obs_fields` | IPC/obs 边界修复的 NaN/Infinity 字段累计数 | ADR-036：训练/评估证据 JSON 必须 `=0`；统计来自 `EtgGymEnv` 递归兜底，C# `F()` 是源头修复 |
| ADR-036 timescale 乘数 | 训练态用 BraveTime 持久维持配置倍率，不再靠一次性 `Time.timeScale=2` | watchdog 从“仅 ts=0”扩展为“偏离 cfg 即修复”；普通游玩（TrainingMode OFF）恢复 1 并清掉插件自己的乘数 |
| `hz_scaled` / `hz`（ADR-037） | `hz_scaled=steps/game_seconds` 是 15Hz 判据；`hz=steps/elapsed` 只是 wall-clock 信息 | 2x 下 `hz≈25.6` 而 `hz_scaled≈13.67`，两者都正常；预检 artifact 带 `expected_steps`（scaled）与 `expected_steps_wall` |

## S3-C 失败诊断新增

| 术语 | 一句话 | 在本项目里 |
|---|---|---|
| 卡门 / door camping | 模型停门框/墙后，用掩体挡子弹来延长存活 | reward hacking；不是“移动 + 翻滚躲避”，旧 53.5/59.9 与 41.8/55.4 因此作废（ADR-042） |
| room escape | 模型通过未关闭的相邻房间门跑出 Arena | 初始房间门未关；`survival_s` 不能证明玩家仍在 `(11,84)`（ADR-043） |
| `room_escape_count` | 一局中玩家离开 Arena 房间的次数 | 任何 >0 的局判 invalid，不算存活通过 |
| `outside_room_steps` / `outside_room_ratio` | 在 Arena 外停留的步数/比例 | 与 `player.CurrentRoom` 比较得到 |
| `door_camping_ratio` | 贴门/贴墙且低速的步数比例 | 超过阈值（草案 10%）判该局 invalid |
| 固定战斗房间 / Fixed Arena | 运行时构造并追加的固定几何房间 | 20×20，边框墙，无门/无 pits/无道具/无事件；不依赖 1-1 `Entrance`（ADR-044） |
| runtime room | 用 `Dungeon.AddRuntimeRoom(PrototypeDungeonRoom)` 在楼层生成后追加的房间 | 几何由 prototype 决定；固定房间用它实现 |
| `PrototypeDungeonRoom` | 游戏用来描述房间 tile 布局的 ScriptableObject | 固定房间在运行时构造：`Width/Height/FullCellData/exitData` |

## S2.5-P3 新增

| 术语 | 一句话 | 在本项目里 |
|---|---|---|
| policy probe | 只读读取策略 entropy / V(s) / 动作概率 | `python/etg_gym/policy_probe.py`；每 10 个决策步一次 |
| `policy` payload | P3 附加到 8767 UDP 的可选字段 | `valid/entropy/value/move_probs/roll_probs`；旧控制台忽略 |
| P3 heartbeat | 控制台在线判定，不用 UDP `sendto` 成功猜测 | 控制台发 8768 `P3PING`；probe 超过 2s 未收到即跳过 |
| danger score | 控制台侧 0–100 危险度 | HP + 最近子弹 + 2m 内数量 + TTI；ADR-045 |
| `overhead_pct` | P3 probe 的相对开销 | 2000 步离线基准，同一循环 baseline，`<5%` 才 pass；实测 `1.903%` |
| policy latch（ADR-046） | 同局内 policy 字段缺失时沿用上一有效值 | 只在「本局从未收到 policy」时显示 `--`，避免每 10 步采样造成的逐帧闪烁 |
| 历史缓冲 / 60s 时间窗 | 控制台侧按 payload `t` 滑动的有界序列 | danger 每 step 采样（15Hz）、policy 每 10 step（1.5Hz），各按自身时间戳、不重采样对齐；reset 清空 |
| 三栏布局（ADR-047） | P3 面板分区：左地图 / 中数据 / 右图 | 窗口 1600×900；地图 512×512 冻结不动，中栏 11 行状态 + 4 行策略，右栏 2×2 大图 |
| 3×3 方向盘（罗盘，ADR-048） | 移动分布从时间热力图改为九宫格罗盘 | 每格箭头 + 当前概率、最高概率格高亮；一眼看出模型想往哪走，代价是失去历史趋势 |

## Reward hacking / 反蹲坑新增（ADR-056~059）

| 术语 | 一句话 | 在本项目里 |
|---|---|---|
| `move_factor`（ADR-057） | 单步位移折算因子 `min(1,(disp/0.20)²)` | 消除静止蹲坑；零位移 dt=0，正常走位满额 |
| `net_disp_8` / `window_factor`（ADR-058） | 8 步窗口净位移及其折算因子 `clamp((net/1.0)²,0.15,1.0)` | 消除往复蹭位移；首 7 步用 -1 哨兵、factor=1 |
| `coherence_8`（ADR-059） | 8 步单位位移向量的合成长度 / 步数 | 衡量方向一致性：直线≈1，锯齿≈0；零位移步按零方向计入，推墙不能刷一致性 |
| `coherence_factor` | 方向一致性折算 `clamp((coh/0.6)²,0.25,1.0)` | 乘在 ADR-058 `window_factor` 上，最终再套 `PACE_FLOOR=0.15`；锯齿有净位移也不再满额 |
| `reward_effective_dt` | 实际乘完所有折算因子后计入 reward 的 dt | additive 证据字段，必须与 `compute_dt_reward` 内部因子自洽 |
| action run | 连续相同非零移动方向持续的步数 | 当前策略中位数 1 步、99%+ run ≤3；挨打 99%+ 发生在换向 3 步内 |
| 方向一致性桶 | 按 `coherence_8` 分 <0.3 / 0.3–0.6 / ≥0.6 | ADR-058 中间桶仍拿 0.892 满额 dt，是 ADR-059 要补的漏网口；ADR-059 后该桶因子降到 ≈0.45，但训练行为未右移 |
| 长动作 run ≠ 直线移动 | 连续同向动作步数长，但实际位移可能接近零 | ADR-059 正式 eval 中确定性 run 中位 12 步、56.5% 步近零位移；判断规避策略必须同时看位移/路径效率，不能只看动作 run |
| 右墙卡死（死亡逐帧诊断） | 固定房 local x>18 的墙带中持续按住向右、位移近零 | 19 次死亡中 18 次在此带，85.1% 命中发生于此，贴墙命中率是场内 4.24×；属于策略选择而非弹幕击退 |

## Human demonstration（ADR-063）

| 术语 | 一句话 | 在本项目里 |
|---|---|---|
| human teleop | 用户本人手操并记录 `raw obs + action` | ADR-063 的核心专家数据；15Hz 对齐；不是视频 |
| 绕圈 lower bound | 手写绕圈 bot 的可行性下界 | 只作 worst-case 可行性检查，**不做 BC/PPO 范式** |
| BC | behavior cloning：用 human 状态-动作对做监督预训练 | 先给策略“会躲/会脱离墙”的先验，不能只用一次 60s 轨迹 |
| DAgger | 让策略自己跑，由 human 修正失败状态再训练 | 解决 BC 的 covariate shift |
| move-only / move+roll 数据隔离 | 两种动作空间分开录制、分开训练 | ADR-055 起因是 roll 没学会躲子弹；human 数据必须与当前目标同语义 |

### 2026-12-21 回放诊断

- **动作时序对齐**：用做决定时可见的观测搭配随后选择的动作。规则示范的 step 行保存执行后的状态及刚执行的动作，同局下一行动作才对应本行状态。
- **切换点新动作命中率**：相邻两条移动指令不同时，模型根据截至前一条的观测选中后一条指令的比例，包含起步和停步。
- **滚动预测（ADR-085）**：根据当前帧估算两段动作共六步的路径风险，每次只执行当前动作，收到新观测就重新计算。
- **固定风险扣分（ADR-087）** 指在方向网络输出中减去 5 倍最优延续风险和 2 倍直行风险。关闭后仍保留五列预测输入，由网络学习各列的影响。此开关不改变环境奖励。
- **采样温度（ADR-088）** 控制抽取动作的随机程度。将最终动作分数除以正数 T，再按 softmax 概率抽样。T 为 1 时沿用原分布，T 小于 1 时更偏向高分动作。
- **第 k 步起步率（ADR-089）** 在已连续停步 k 步且同局下一条指令可见时，下一条指令为移动的比例。每段停步对同一个 k 最多计一次。
- **停步保护（ADR-090）** 在非无敌时检查抽到的停步动作。若预计未来三步内碰到敌人或弹道，且存在六步预测无接触的移动路径，就选择可行方向中模型评分最高的一项。

- **严格软重置（ADR-092）** 只有满血、无伤后保护且敌弹已重置的确认帧才能开始固定房 PPO 回合。reset_wait_s 是首次确认至观察到保护解除的游戏秒数，不计入生存时长。

- **开局折扣回报（ADR-093）** 第一步奖励权重为 1，以后每步再乘 gamma。超时末帧价值补偿需单列，此数值只用于比较轨迹偏好，不能代替逐步 PPO 优势。

- **误起步（ADR-094）** 真人上一动作和下一动作均为停步时，策略从相同观测选择移动。与真人确实起步时的方向错误分开统计。

- **有限回合终点（ADR-095 候选）** 60 秒即完成任务，剩余时间是状态的一部分。满时或死亡后不再累加下一状态价值，训练批次中途切段不属于任务终点。

- **批次切段（ADR-096）** PPO 收满一批数据时游戏可能还在继续。此时用下一观测估值，回合时钟不归零。死亡或达到任务时限时不再估计后续收益。

- **受阻后决策（ADR-097）** 上一步发出移动指令，结束时到房间边界不足 2.2 且位移小于 0.05，随后有下一步可决策。死亡传送不计。

- **观测序号与动作确认号（ADR-098）** seq 标识游戏的观测帧，last_action_seq 标识该帧已生效的最近动作请求。动作确认连续时，观测仍可能跳号。

- **旧动作帧（ADR-099）** 等待请求确认时收到的观测，其 last_action_seq 小于当前请求号。它可以出现在连续的原始观测流中，不能按新指令结算。

- **整局批次（ADR-100）** 仅将从最终重置确认到死亡或满时的完整回合写入一个 PPO 缓冲区。终局后再优化，下一批重新软重置，局间游戏进度不计分。

- **更新前后 KL（ADR-101）** 在同一批动作前观测上计算更新前动作分布到更新后动作分布的 KL 散度再取均值。它衡量策略变化幅度，不能据此判定生存能力提升。

- **长停步决策机会（ADR-102）** 下指令前已有至少六个连续停步动作，当前即使起步也纳入分母。紧迫分组要求非无敌、持续停步预计前三个预测步内接触，且存在可避开六步预测接触的移动后续。仅离线统计。

- **dt_clipped（ADR-103）** 相邻动作观测的原始游戏时钟差超过 0.20 秒上限。基础环境会截短 dt，候选环境直接拒收该转移。即使收帧序号连续也可能触发。

- **私有提交与工作集（ADR-104）** 前者记录进程私有的已提交虚拟内存，后者记录当前驻留物理内存的进程页面，可能含共享页。两者之差不能直接当成该进程的磁盘换入量。

- **暂停所有权（ADR-105）** 插件从运行状态主动暂停当前固定房时记录游戏管理器实例。只有仍在该房且该次暂停仍生效时，重连才自动恢复。其他暂停由玩家恢复。

- **采样预热（ADR-106）** 首次连接前，冻结的 CPU 策略用零观测按两个温度各抽样一次，退出时恢复 CPU 随机状态。预热动作不发给游戏，不占用正式采样序列。

- **固定轨迹连停概率（ADR-107）** 给定段首状态和记录中的观测序列，将各步策略给停步的条件概率相乘。到达某步不含该步动作，连停至某步包含该步动作。偏离实选动作后的状态未知，不能用乘积替代实机遭遇率。

- **配对 Shapley 分解（ADR-108）** 将原最佳移动行作为起点，按所有输入组替换顺序平均各组改为停步行取值时的边际分数变化。各项之和为共享网络的停步减移动分差。最终动作层的额外影响单列，不表示改变某个真实物理状态的因果结果。

- **紧迫窗口与停步段（ADR-109）** 停步段按同局连续零方向指令合并。段内连续紧迫决策组成一个窗口，中间若有非紧迫帧则另算窗口。同一段可包含多次来弹，同一次掉血也可出现在多个决策帧的后续记录中。

- **保持移动时选停（ADR-110）** 真人本步与下一步为相同非零方向，模型根据本步观测预测下一步为零。按决策帧计数，和真人继续停住时模型错误起步分开统计。

- **同批置零（ADR-111）** 两组保留同一批样本和平均损失的分母，仅将指定训练对的损失乘零。它们没有梯度贡献，仍占原批位置，不改变每轮更新次数。

- **停步段首次起步命中（ADR-112）** 在同一段真人连续零指令的各次观测上，找模型第一次建议移动的时刻，与真人首次非零指令比较。以模型预测的下一步为起点计算提前量。真人起步当帧才第一次建议移动计为同步，同向还要求动作编号相同。全程回放真人状态。

- **参考 KL（ADR-115）** 在 ADR-114 已记录的 3,326 个决策观测上计算初始 BC 到当前策略的九动作分布 KL 散度并取平均。用于观察累计偏移。另按每个新训练回合的观测，计算该次更新前后策略的 KL。两者都不能单独判断起步时机或生存能力。

- **紧迫停步段（ADR-116）** 同一局、同一连续停步起点的紧迫决策合并为一段，包括结束这段停步的起步决策。每个紧迫决策观察含当步的三步，首次非零指令前掉血才算持续停至受伤，首次非零指令当步掉血单列。多帧看到同一次受伤只计一次。

- **驻足观察与刹停避险（ADR-118）** 非无敌时选择停步，原地六步内预计无接触。保持原方向也无预计接触时记为驻足观察，保持原方向将遇险时记为刹停避险。两者描述站位机会，无法读出主观意图。
- **观察转入避险的机会（ADR-118）** 上一步为驻足观察，本步原地预测接触且有可行移动方向。连续停步段含起步决策，每段只计首次。含当步的三步内分别记录立即移动、延迟移动、持续停步或截断。

- **平稳局面（ADR-119）** 非无敌时，原地不动与继续上一方向均未预测到六步内接触。按上一步是移动还是驻足分别计算保持率。只依据决策前状态，无法排除未来新发射的弹丸。
- **同帧抽样期望（ADR-119）** 在已有观测上，将符合指定条件的动作概率逐帧相加后取均值。它反映固定场景下的选择倾向，不能代替实际执行后的闭环轨迹。

- **停步与最佳可行移动的分差（ADR-121）** 停步的动作分数减去预测有可行后续的最高分移动方向的分数。正值表示停步排在所有可行方向之前。若无可行方向则分差为空。各可行方向的概率之和可以超过停步概率，即使没有任何单一方向超过它。

- **动停分组（ADR-122）** 先比较停步概率与全部八个移动方向的概率之和。移动胜出才选方向。这种确定性选择不同于原九选一，同一分布下按条件概率随机抽样则等价。
- **关键帧加权（ADR-122、124、125）** 用历史动作对当前示范动作的预测误差估计关键时刻，提高这类样本对模仿学习损失的贡献。已在离线 BC 中试过，未用于实机。
- **按类别固定切换总权重（ADR-125）** 在起步、移动转停、转向各类内部按预测误差分配权重，每类平均权重仍为 3，重复动作仍为 1。各类样本数不同，总权重也不同。

- **按局交叉预测（ADR-123）** 每次用其余九局训练来源的动作频数，估计当前局下一动作的概率。历史仅含当前已执行动作和局内连续步数。真实下一动作的负对数概率越高，说明仅凭该历史越难预测。ADR-124 在动作发生切换时按该值分配训练权重。
- **整段未建议移动（ADR-123）** 从上一指令已停的首个决策到真人首次起步决策，冻结模型的首选一直为停步。局末未起步单列，不根据真人起步后的状态判断模型会晚几步起步。

- **保持移动时误停（ADR-125、126）** 真人下一指令继续同方向移动，模型在相同观测上首选停步。按决策帧统计模仿偏差，实际能否驻足、后续是否及时起步与是否受伤需另行核对。

- **条件方向分支（ADR-127）** 网络独立学习动停概率与决定移动后的八个方向概率。停步样本只训练动停头及共享编码器，移动样本同时训练两个头。确定性先比较停步和移动，选移动后才比较方向。

- **动停分支等权（ADR-128）** 每个保留决策的动停损失系数为 1。方向损失只看移动标签，起步或转向系数为 3，保持原方向系数为 1。排除样本两项为零。

- **全局新弹历史（ADR-129）** 每 200 毫秒统计首次可见的敌方弹丸数，保留最近三秒。通过相邻帧的速度与推算位置识别延续弹丸，局首已有弹丸不计入。该时间记录不需要判断射手，首次可见时间也可能晚于实际开火。

- **节奏依赖测试（ADR-130）** 固定策略权重、当前观测和过去几步观测差分，仅改变新弹历史的时间分布，统计动停翻转和可行方向得失。用于检查策略依赖哪类输入，不能替代更换敌人后的实机测试。

- **短期差分观测（ADR-131）** 每个移动候选保留当前 16 项特征，拼接当前减去同局前 1、3、6 步特征的三组差值，再加剩余时间，占 65 列。历史不足用本局首帧补齐。步数对应的游戏时间会随决策间隔变化。

- **混合采样（ADR-132）** 把当前动作分布和同一组分数放大六倍后得到的分布按 1 比 3 加权。按合成后的九项概率抽一次动作，记录该动作在合成分布中的对数概率。首选不变，每项保留至少四分之一的原概率。

- **翻滚开关（ADR-053、055、135）** `move_only=True` 使策略只能选择零翻滚位。`move_only=False` 恢复两个翻滚选项，此时还需 `roll_enabled=True` 才会把翻滚请求传给游戏。
- **翻滚请求与实际起滚（ADR-135）** `requested_roll` 是包装器收到的按钮值，`effective_roll` 是包装器输出的按钮值。按键从 0 变为 1 是上升沿。用连续观测中 `player.rolling` 从假变真统计实际观察到的起滚次数，按住期间的多个真值只计一次。
- **翻滚方向（ADR-135）** 强制输入会改变翻滚速度方向。包装器以实际起滚方向锁定至观测到落地。`effective_move` 是发送方向，`roll_direction_locked` 表示该步沿用锁定方向，实际位移还受碰撞和击退影响。
- **联合动作概率（ADR-135）** SB3 的两个分类在给定同一观测时分别选出移动和按钮。策略所选动作对的概率为两项概率的乘积，对数概率为两项之和。包装器补方向后仍用原动作对计算。
