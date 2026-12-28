# 代码地图

[项目状态](../00-status/STATE.md) · [下一项任务](../00-status/NEXT.md) · [复验手册](../40-ops/RUNBOOK.md)

## 观测与回执框架

2026-12-27 · ADR-199 · [ADR-201 逐敌状态](../../python/etg_gym/enemy_state.py)与[离线复核](../../scripts/adr201_enemy.py)已实现，尚未接入冻结策略。[ADR-203 诊断回执](../20-tasks/adr203-damage-probe.md)已部署并通过 [ADR-204 六局实测](../20-tasks/adr204-damage-live.md)。总体路线见 [ADR-200 多帧预测与共享 PPO](branch-framework.md)。下图为目标接口。

```text
决策前 t    C# 快照 → 逐敌状态、已见弹与地形 → 多帧历史 → 停走滚后果预测
执行期间    游戏记录碰撞、命中和失血事件 ← 执行合法动作 ← 共享 PPO 决策
回执 t+1    新快照 → 下一次决策         事件记录 → 复盘与预测校验
```

### 已部署接口与冻结模型

- [插件](../../game/EtgGym/Plugin.cs)通过本地 TCP 传输 JSON。玩家和敌人的位置取 `CenterPosition`，速度取刚体速度。敌人半径通常取刚体宽度的一半。启用攻击探针后，每个敌人附带自己的枪口、角度和前摇状态。旧 [S2](https://github.com/sangsang-aa/AI_dungeon/blob/6901133a0557a7c73aebfd0fb01a89148ae5538d/docs/20-tasks/S2-obs-reward.md) 的栅格接口、双红 9×71 和下述冻结策略是不同版本。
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

[本机 API](game-api-notes.md#adr-202-伤害调用顺序)与 [ADR-202 账本](../20-tasks/adr202-damage.md)已离线核对。[C# 采集](../../game/EtgGym/DamageProbe.cs)和 [Python 复核](../../python/etg_gym/damage_probe.py)记录两次观测间的事件，保留局标识、动作与回执序号、游戏时间、失血量、接触对象、弹实例、生成代次及可核实的弹源。接触、命中和实际扣血分开，按玩家伤害调用编号关联。多事件无法消歧时保留候选与未知，局界清空缓存。

回执仅供核验，不能进入策略或价值网络，也不追加奖励。旧录像缺失的事件保持未知。策略仍可读取当拍血量、无敌状态及可见物体。禁止用后续回执、真实未来弹道或内部发弹时钟构造当拍输入。

### 当前身体碰撞优化

[ADR-207](../20-tasks/adr207-collision.md) 已部署 [BodyProbe](../../game/EtgGym/BodyProbe.cs)，[ADR-208](../20-tasks/adr208-body-live.md) 已实测当前框对。[ADR-209](../20-tasks/adr209-body-ppo.md) 在新版本 [BodyPPO](../../python/etg_gym/body_obs.py) 保留原 91 列，另加每个敌人 19 列，共 17×148。相邻快照按实例关联，输入行按几何排序，共享编码后求和。原枪械分支保留原排序及特征，未扩展开火预测。旧 update32、ADR-189 与原录像入口不变。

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
| 逐敌状态与受伤回执（ADR-201 至 204） | [逐敌状态](../../python/etg_gym/enemy_state.py) · [离线复核](../../scripts/adr201_enemy.py) · [受伤账本](../../python/etg_gym/damage_receipt.py) · [账本对账](../../scripts/adr202_damage.py) · [伤害探针](../../python/etg_gym/damage_probe.py) · [六局诊断](../../scripts/adr204_damage.py) · [逐例](../../scripts/adr204_cases.py) · [插件采集](../../game/EtgGym/DamageProbe.cs) |
| 身体框碰撞（ADR-205 至 208） | [框与扫掠](../../python/etg_gym/body_collision.py) · [插件采集](../../game/EtgGym/BodyProbe.cs) · [第 3469 拍复核](../../scripts/adr205_body.py) · [近枪口前摇](../../scripts/adr206_prefire.py) · [连续矩形扫掠](../../scripts/adr207_collision.py) · [冻结碰撞实测](../../scripts/adr208_body.py) · [对照](../../scripts/adr208_compare.py) |
| 逐敌观测共享 PPO（ADR-209） | [BodyPPO 与 148 列](../../python/etg_gym/body_obs.py) · [训练与续跑](../../scripts/adr209_ppo.py) · [同频补测](../../scripts/adr209_finish.py) · [冻结评估](../../scripts/adr209_report.py) · [步频](../../scripts/adr209_cadence.py) |
| 停步偏好与初始化对照（ADR-210、211） | [三组初始化](../../scripts/adr210_init.py) · [同帧复算](../../scripts/adr210_compare.py) · [探索与势差](../../scripts/adr211_explore.py) · [对照分析](../../scripts/adr211_compare.py) |
| 近敌诊断与距离加罚（ADR-212 至 217） | [近敌强度](../../python/etg_gym/proximity.py) · [候选动作近敌](../../python/etg_gym/action_proximity.py) · [失血距离系数](../../python/etg_gym/distance_penalty.py) · [两格近敌](../../scripts/adr212_proximity.py) · [动作近敌](../../scripts/adr213_action_proximity.py) · [距离试算](../../scripts/adr214_distance.py) · [三组 PPO](../../scripts/adr215_distance_ppo.py) · [贴敌与低压分组](../../scripts/adr216_stop_context.py) · [优势复算](../../scripts/adr217_stop_credit.py) |
| 撤离、封存与耐久（ADR-218 至 220） | [撤离原型](../../scripts/adr218_retreat.py) · [撤离实测](../../scripts/adr219_retreat_live.py) · [重复测量](../../scripts/adr219_repeat.py) · [混合评测重置](../../python/etg_gym/mixed_eval.py) · [耐久测试](../../scripts/adr220_endurance.py) · [长局录屏](../../scripts/adr220_demo_view.py) · [倍率对照](../../scripts/adr220_timescale_survival.py) |
| 真实房间迁移（ADR-221） | [列审计（修正版 132/30+34n）](../../scripts/adr221_audit.py) · [地形几何](../../python/etg_gym/terrain.py) · [地形观测](../../python/etg_gym/terrain_obs.py) · [离线回归](../../scripts/adr221_regression.py) · [地形单测](../../tests/test_adr221_terrain.py) · [地形特征设计](terrain-features.md) · [引擎物理机制笔记](engine-physics-notes.md) |

[清理前完整代码地图与旧版说明](https://github.com/sangsang-aa/AI_dungeon/blob/6901133a0557a7c73aebfd0fb01a89148ae5538d/docs/10-design/code-guide.md) · [归档和取回方法](../README.md#历史存档)
