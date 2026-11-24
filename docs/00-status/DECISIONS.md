# 决策记录（DECISIONS）

> 只追加，不改历史。每条记录：背景 / 决定 / 理由 / 后果 / 替代方案。
> 目的：上下文丢失后，避免重新争论已经定过的事。

---

## ADR-001 项目范围：单房间纯躲避（Demo A）

- **日期**：2026-11-08
- **状态**：已采纳
- **背景**：完整通关需要导航、商店、换层、Boss、装备系统，工程量过大。
- **决定**：第一目标只做“固定房间 + 3 个 Bullet Kin + 只移动/翻滚 + 存活 60 秒”。
- **理由**：能最快验证整条链路，失败也不浪费，后续清房/导航可复用全部基础设施。
- **后果**：Demo A 不做射击、清房、导航、商店、换层。
- **替代**：直接做清房或全游戏（已否决，风险过高）。

---

## ADR-002 观测用结构化状态，不用纯像素

- **日期**：2026-11-08
- **状态**：已采纳
- **背景**：ETG 是实时弹幕游戏，纯像素方案样本效率低 10–100 倍。
- **决定**：从游戏内读玩家/敌人/子弹/墙，构造以玩家为中心的局部栅格 + 标量 + 射线。
- **理由**：样本效率高、可控、可解释；不需要处理粒子/震屏/UI 干扰。
- **后果**：必须写 C# 插件；观测设计与游戏内部 API 绑定。
- **替代**：DXcam + CNN（保留作对比实验，不作为主路线）。

---

## ADR-003 动作注入用游戏原生 forced-input，不用 ViGEm

- **日期**：2026-11-08
- **状态**：已采纳（S0 实测）
- **背景**：`BraveInput.ActiveActions` 是 InControl 的 `PlayerActionSet`，每帧被真实设备覆盖，没有公开写入接口。
- **决定**：使用 `PlayerController` 的原生通道：
  - 移动：`usingForcedInput = true; forcedInput = dir;`
  - 翻滚：`ForceStartDodgeRoll(Vector2)`
  - 射击：`forceFire` / `forceFireDown` / `forceFireUp`
  - 瞄准：`forceAimPoint`
- **理由**：稳定、无驱动依赖、无需管理员权限、延迟低；实测全部通过。
- **后果**：需要处理失焦暂停；射击会绕过 `BraveInput` 产生日志噪音（Demo A 不射击）。
- **替代**：ViGEmBus + vgamepad（已否决）。

---

## ADR-004 子弹观测用 `StaticReferenceManager.AllProjectiles`

- **日期**：2026-11-08
- **状态**：已采纳（S0 实测）
- **背景**：需要每帧拿到全部子弹；自己维护列表容易漏池化对象。
- **决定**：首选游戏自带的 `StaticReferenceManager.AllProjectiles`；Harmony 补丁只作交叉校验/兜底。
- **理由**：游戏自己维护生命周期，三者计数实测一致（`static=1, harmony=1, find=1`）。
- **后果**：观测需要按 `Owner` 过滤敌方/我方子弹。
- **替代**：`FindObjectsOfType<Projectile>()`（每帧开销大，仅调试）。

---

## ADR-005 重置用“房间软重置”，禁用 `QuickRestart`

- **日期**：2026-11-08
- **状态**：已采纳
- **背景**：`QuickRestart` 在主菜单调用会 NRE + 卡加载，并已复现写坏存档。
- **决定**：训练重置只做：清敌人、清子弹、复位玩家坐标/血量/状态、重新生成固定敌人；不重新加载整局。
- **理由**：安全、快、可控；避免存档风险。
- **后果**：需要自己处理敌人池化/引用清理。
- **替代**：`QuickRestart`（已禁用）。

---

## ADR-006 时间加速从 2x 起步，不直接上 4x

- **日期**：2026-11-08
- **状态**：已采纳（S0 实测 2x）
- **背景**：游戏是实时的，只有 `Time.timeScale` 能真正加速；4x 可能让子弹穿模。
- **决定**：S1/S2 用 2x；4x 需要单独做碰撞/动画断言后再启用。
- **理由**：2x 已实测 60 秒无异常，风险可控。
- **后果**：训练吞吐约为 1x 的 2 倍；不够再评估 3x/4x。
- **替代**：1x（保底）。

---

## ADR-007 技术栈：BepInEx 5.4.21 + net35 + Python 3.12

- **日期**：2026-11-08
- **状态**：已采纳
- **背景**：游戏是 Unity 2017.4.27f1 + Mono x64；本机只有 Python 3.14 和 .NET SDK 8/10。
- **决定**：
  - 插件：BepInEx 5.4.21.0 x64 + HarmonyX，C# net35。
  - 训练：uv 管理的 Python 3.12.16 + PyTorch 2.11.0+cu128 + SB3 2.9.2 + Gymnasium 1.4.0。
- **理由**：与游戏运行时一致；cu128 支持 RTX 5060 Ti（sm_120）；venv 隔离，不污染系统 Python。
- **后果**：不能用 publicized DLL 编译；私有成员用反射/Harmony。
- **替代**：.NET Framework 4.x（未验证，不采用）。

---

## ADR-008 `forceAimPoint` 统一用 `Vector2?`

- **日期**：2026-11-08
- **状态**：已采纳（S0 实测）
- **背景**：反编译与实测都表明 `PlayerController.forceAimPoint` 是 `Vector2?`；`unadjustedAimPoint` 才是 `Vector3`。
- **决定**：C#、JSON 协议、Python 端统一用二维点。
- **理由**：避免编译失败和协议错位。
- **后果**：瞄准动作输出为世界坐标二维点或角度。
- **替代**：无。

---

## ADR-009 记忆文件化 + 一任务一会话

- **日期**：2026-11-08
- **状态**：已采纳
- **背景**：长会话会被压缩，换会话后 AI 容易忘记决策和进度。
- **决定**：项目状态写入 `STATE.md` / `NEXT.md` / `DECISIONS.md` / `GLOSSARY.md` / `SESSION_LOG.md`；每次会话按 `AGENTS.md` 的开场/收尾协议执行。
- **理由**：文件不会随上下文丢失；短会话 + 文件交接比超长会话更稳。
- **后果**：每次会话多花 5 分钟写记录，但换来可恢复性。
- **替代**：依赖聊天记录（已否决）。

---

## ADR-010 训练不依赖 F 键，改用配置/模式开关

- **日期**：2026-11-08
- **状态**：已采纳
- **背景**：F12 被 Steam 截图占用；F 键在无人值守时不可用。
- **决定**：F 键只用于人工调试；训练模式由配置文件或 TCP 消息开启，并提供 watchdog。
- **理由**：可自动化、可复现、不与 Steam 热键冲突。
- **后果**：需要额外的模式管理代码。
- **替代**：`PostMessage` 模拟按键（仅调试备用）。

---

## ADR-011 观测/动作契约（S1 锁定）

- **日期**：2026-11-08
- **状态**：已采纳
- **背景**：需要 C#/Python 两端一致，避免后期返工。
- **决定**：
  - 观测：`grid 7×64×64`（墙/敌人/敌弹/我弹/拾取/陷阱/玩家）+ `scalars 20` + `rays 32`。
  - 动作：`MultiDiscrete([9,16,2,2,2,2])` = 移动/瞄准/射击/翻滚/换弹/交互。
  - 动作重复 4 帧（约 15Hz 决策）；**S3 起改为时间驱动 15Hz（ADR-022）**。
  - Demo A 只使用移动 + 翻滚，其余维度先保留但不启用。
- **理由**：与 SB3 `MultiInputPolicy` 兼容；后续清房不需要改协议。
- **后果**：S1 的 JSON schema 必须按此实现并版本化。
- **替代**：纯 Dict 连续动作（暂不采用）。

---

## ADR-012 先有随机/规则基线，再上 PPO

- **日期**：2026-11-08
- **状态**：已采纳（计划）
- **背景**：没有基线时，无法判断“训练不涨”是算法问题还是环境问题。
- **决定**：S2 先做随机策略 + 规则 bot（瞄最近敌人/靠近就翻滚），S3 再上 PPO，并保留对比曲线。
- **理由**：基线是排查环境 bug 的唯一参照。
- **后果**：Demo 报告必须包含随机/规则/PPO 三组数据。
- **替代**：直接 PPO（已否决）。

---

## ADR-013 训练角色固定为 Pilot

- **日期**：2026-11-08
- **状态**：已采纳
- **背景**：当前选中的角色带随机武器/装备，初始条件不可复现，无法用于重复训练。
- **决定**：
  - 所有训练对局固定使用 **Pilot**（prefab path `PlayerRogue`）。
  - Pilot 必须在**正常选人界面**选择；**禁止在对局/Breach 运行时换角色**（见 ADR-014）。
  - 角色选择界面按 F4：插件自动选中 Pilot，走正常选人流程（反射调用 `CharacterSelectController.Do()`），不使用 `QuickRestart`。
  - `ArenaController.Setup` 强制校验 `characterIdentity == PlayableCharacters.Pilot`；非 Pilot 拒绝布场并写日志。
- **理由**：固定角色 = 固定初始武器/道具/属性，训练结果可复现；避免随机装备污染 baseline。
- **后果**：不能测试其他角色；`ForcePilotAtCharacterSelect` 依赖 `CharacterSelectController` 的私有 `Do()`，游戏更新时可能失效。
- **替代**：手动选 Pilot（不可自动化，不采用）；任意角色（已否决）。

---

## ADR-014 禁止运行时换角色（Pilot 只能在选人界面选）

- **日期**：2026-11-08
- **状态**：已采纳（事故后）
- **背景**：S1-A 测试中用 `ClearPrimaryPlayer + LoadCharacterSelect + PlayerPrefabForNewGame` 在 Breach 运行时把角色换成 Pilot。结果玩家对象被销毁/重建，`PrimaryPlayer` 返回 null，角色与枪的挂点错位，枪漂在角色旁边，无法射击。
- **决定**：
  - **禁止**在对局/Breach 运行时清玩家或换 prefab。
  - Pilot 必须在正常选人界面选定（`CharacterSelectController.Do()` 路径）。
  - `ArenaController.Setup` 强制校验 Pilot；非 Pilot 拒绝布场。
  - `K` 只做枪/手挂点修复；`L` 只做陈旧 Foyer 标志恢复 + 挂点修复，不作为换角色手段。
- **理由**：运行时换角色会破坏 Foyer 状态、手部/枪挂点和输入状态，且无法可靠恢复。
- **后果**：训练启动流程必须先正常选 Pilot；如果角色是 Paradox 等随机装备角色，拒绝布场。
- **替代**：运行时 `ClearPrimaryPlayer + LoadCharacterSelect`（已否决，已禁用）。

---

## ADR-015 禁止设置 `PreventPausing=true`

- **日期**：2026-11-08
- **状态**：已采纳（事故后）
- **背景**：失焦暂停需要处理，最初方案用 `GameManager.PreventPausing = true`。实测发现它会让 `PlayerController.AcceptingNonMotionInput` 变成 false，而瞄准/射击都在这个分支；表现是角色朝向锁死、不能开火。
- **决定**：
  - 对局中**永远不要**设 `PreventPausing = true`；保持 false。
  - 失焦暂停用 watchdog：检测 `IsPaused` / `Time.timeScale<=0.001`，调用 `ForceUnpause()` 并恢复 `Time.timeScale=1`，写日志。
  - `K/L` 修复只做 `ForceUnpause + PreventPausing=false`，不再设 true。
- **理由**：`AcceptingNonMotionInput` 明确依赖 `!PreventPausing`；这是游戏内部语义，不是“暂停开关”。
- **后果**：无人值守训练需要 watchdog；不能靠 PreventPausing 静默防暂停。
- **替代**：`PreventPausing=true`（已否决，已移除）。

---

## ADR-016 S1-A 用固定 run seed 20261108

- **日期**：2026-11-08
- **状态**：已采纳（S1-A）
- **背景**：入口房间类别/尺寸稳定，但程序化生成导致 `basePosition` 和 clear spot 跨重启变化；不满足“固定房间/固定坐标”。
- **决定**：在 `StartFirstFloorFromFoyer` / `J` 真正开始 1-1 前设置 `GameManager.CurrentRunSeed = 20261108`；**不在 Foyer 每帧强制**（在主菜单阶段初始化会崩溃）。
- **理由**：`Dungeon.GetDungeonSeed()` 使用 `CurrentRunSeed`，固定后两轮重启的 `base/dims`、玩家/敌人 local 完全一致。
- **后果**：掉落/敌人等内容也被固定；训练泛化后续再评估随机 seed 或课程学习。
- **替代**：固定 anchor（未使用）；随机 seed（不满足 S1-A）。

---

## ADR-017 软重置清子弹：先 OnDespawned 再回池

- **日期**：2026-11-08
- **状态**：已采纳（S1-B）
- **背景**：`SpawnManager.Despawn` 只把 GameObject 回池，不保证调用 `Projectile.OnDespawned`；直接回池会让 `StaticReferenceManager.AllProjectiles` 保留已回池子弹（实测 9 个累积不消失）。
- **决定**：软重置遍历 `AllProjectiles` 时，先 `p.OnDespawned()` 显式清理并从静态列表移除，再 `SpawnManager.Despawn`；失败再 `Destroy`。
- **理由**：保证观测计数归零，避免训练 episode 之间的幽灵子弹。
- **后果**：清弹逻辑依赖 `Projectile.OnDespawned` 的幂等性；已实测 20 次 after=0。
- **替代**：直接 Destroy（可用但破坏池化）；只 `Despawn`（已否决）。

---

## ADR-018 Demo A 采用 C 方案：手动入口 + 死亡拦截/软重置

- **日期**：2026-11-08
- **状态**：已采纳（Demo A）
- **背景**：
  - AutoBoot 程序化选人/换层会导致枪 `gunLocal.z≈3.0`；直线自动走门在 Foyer 被挡。
  - mid-game 存档加载不稳定（日志出现 `Failed to load mid game save`），且有写坏存档风险。
  - 每局只有 60 秒，真正需要的是**每局重置**，不是每局重启游戏。
- **决定**：
  - Demo A 不修 AutoBoot，不做 mid-game 快照加载。
  - 启动：手动选 Pilot + 正常走门进 1-1；首次按 F4 调用现有 `Setup` 生成 3 敌。
  - 对局重置：`DeathGuard` 拦截玩家死亡，恢复 1 HP 后调用 `SoftReset`；不返回 Breach。
  - AutoBoot 仅作为以后崩溃恢复的可选项，不进入 Demo A 主路径。
- **理由**：避免重新引入已排除的程序化换层/存档变量；C 已基本可用，风险最低。
- **后果**：每次游戏重启仍需人工选人/走门/F4；软重置期间的 episode 不需要人工。
- **替代**：A 固定路点（Demo A 暂不采用）；B 1-1 存档加载（Demo A 暂不采用）。

---

## ADR-019 S2 观测 v2：C# 发原始实体，Python 负责光栅化

- **日期**：2026-11-08
- **状态**：已采纳（S2）
- **背景**：当前 JSON 只有玩家/3 敌人/计数，无法表达弹幕和墙；在 C# 里直接生成 7×64×64 栅格会让调参必须重编译插件。
- **决定**：
  - C# 只发原始数据：玩家标量、敌人（含速度）、**active** 敌方子弹（位置/速度/半径）、墙（进入房间时缓存）。
  - Python 侧 `obs.py` 负责把世界坐标光栅化成 `grid 7×64×64`、`scalars 20`、`rays 32`。
  - 只统计 `p != null && p.gameObject.activeInHierarchy && p.isActiveAndEnabled` 的子弹。
- **理由**：C# 改动少、Python 迭代快；观测形状与 SB3 `MultiInputPolicy` 对齐。
- **后果**：JSON 每帧稍大，但 15Hz 下可接受；墙采样需要一次性缓存。
- **替代**：C# 直接生成栅格（暂不采用，调参成本高）。

---

## ADR-020 用 `death_count` 判断 episode 终止，而不是 `hp <= 0`

- **日期**：2026-11-08
- **状态**：已采纳（S2）
- **背景**：`DeathGuard` 在玩家死亡时拦截 `HealthHaver.Die`，恢复 1 HP 后立即软重置；Python 侧很可能永远看不到 `hp <= 0`。
- **决定**：C# obs 增加单调递增的 `death_count`；Python 在 `reset()` 记录 `start_death_count`，`terminated = death_count > start_death_count`。
- **理由**：死亡事件可靠、不会被 HP 恢复掩盖；reward 也能用同一事件扣分。
- **后果**：C# 必须在每次拦截死亡时递增计数，且重置时不清零。
- **替代**：靠 `hp <= 0`（已否决，会被 DeathGuard 掩盖）。

---

## ADR-021 Reward v1 与随机基线先于 PPO

- **日期**：2026-11-08
- **状态**：已采纳（S2）
- **背景**：没有基线时无法区分“算法不收敛”和“环境/奖励有 bug”。
- **决定**：
  - Reward v1：存活 +0.067/步、伤害 -1.0/点、死亡 -10；near-miss 可选、单步封顶。
  - `terminated` 用 `death_count`；`truncated` 用 60 秒。
  - 先跑 10 局随机策略，记录平均存活/受伤/步数到 `artifacts/s2_baseline_random.json`。
- **理由**：基线是 S3 调参的参照；奖励先简单，避免 reward hacking。
- **后果**：S3 的 PPO 必须与随机基线对比；奖励公式改动要记录到本文件。
- **替代**：直接 PPO（已否决）。

---

## ADR-022 决策频率用时间驱动，固定为 15Hz

- **日期**：2026-11-09
- **状态**：已采纳（S3）
- **背景**：`Time.frameCount % 4` 假设 60fps；实测 928 步 / 20.11 秒 ≈ **46Hz**，说明游戏跑在约 185fps。决策频率随帧率漂移，reward 与 gamma 的有效视野都失真。
- **决定**：
  - C# 用 `DecisionInterval = 1f / 15f` 的**游戏时间**（scaled `Time.time`）控制 obs 发布。
  - 动作仍然每帧应用最新值；`last_action_seq` 语义不变。
  - 2x 加速时，每游戏秒仍是 15 次决策，wall-clock 吞吐翻倍。
- **理由**：15Hz 接近人类反应；频率固定后 reward、gamma、horizon 都可解释。
- **后果**：60 秒 episode 约 900 步；S2 的 45Hz 基线不能直接与 S3 对比，需要重跑。
- **替代**：保留 45Hz 并调 gamma（可行但 horizon 难解释，暂不采用）。

---

## ADR-023 奖励按 dt 计算，与决策频率解耦

- **日期**：2026-11-09
- **状态**：已采纳（S3）
- **背景**：`+0.067/step` 在 45Hz 下约 3/秒，与“1/秒”的存活奖励设计不符。
- **决定**：
  ```python
  dt = max(0.0, game_time - prev_game_time)
  reward = dt * 1.0 - 1.0 * damage - 10.0 * death_count_delta + near_miss
  ```
  `near_miss` 先保持很小或关闭。
- **理由**：无论以后改成 15/30/45Hz，存活奖励永远等于 1/游戏秒；便于跨版本比较。
- **后果**：S2 的 `mean_reward=51.44` 不可直接比较；S3 重跑随机会得到约 `survival - damage - 10`。
- **替代**：继续按 step 给固定奖励（已否决）。

---

## ADR-024 Demo A 用 2 维动作 wrapper（move + roll）

- **日期**：2026-11-09
- **状态**：已采纳（S3）
- **背景**：6 维动作里只有 move/roll 对“纯躲避”有意义；shoot 会改变任务，且探索空间大 32 倍。
- **决定**：
  - 新增 `DemoAActionWrapper`：`MultiDiscrete([9,2])` → 6 维 `[move, 0, 0, roll, 0, 0]`。
  - `roll=1` 且 `move=0` 时给默认方向（右），避免零向量翻滚失败。
  - 6 维接口保留，等以后做清房时再接回。
- **理由**：动作空间从 9×16×2×2×2×2 降到 9×2，PPO 收敛快；不会意外射击。
- **后果**：S3 的训练/评估都通过 wrapper；C# 不需要改动作协议。
- **替代**：保留 6 维并强制 shoot=0（会浪费探索，暂不采用）。

---

## ADR-025 控制台用本地 Pygame 桌面窗口

- **日期**：2026-11-20
- **状态**：已采纳（S2.5）
- **背景**：需要实时看点阵地图、训练指标、AI 状态；浏览器方案会多一层 FastAPI/前端构建，而且打开浏览器本身会抢焦点。
- **决定**：用 `pygame-ce` 做一个独立桌面窗口（1280×720），地图用 64×64 Canvas 放大，指标/按钮自己画。
- **理由**：依赖已随 SB3 安装；本地进程、低延迟；不需要浏览器；后续可加 `--always-on-top`。
- **后果**：UI 代码要自己维护；中文字体需要指定 `msyh.ttc`。
- **替代**：FastAPI + 浏览器（已否决）；Tkinter（性能/布局较差）。

---

## ADR-026 后台训练：先 watchdog，再 Harmony 补丁

- **日期**：2026-11-20
- **状态**：已采纳（S2.5-P0）
- **背景**：当前 `KeepGameFocused=true` + `scripts/keep_etg_focus.ps1` 每秒抢焦点，导致不能边训练边用电脑；切走后游戏可能暂停。全局 `PreventPausing=true` 已确认会锁瞄准/射击（ADR-015）。
- **决定**：
  - 第一步：`KeepGameFocused=false` + `PauseWatchdog=true` + `Windowed=true` + `Application.runInBackground=true`，跑 30 分钟验证。
  - 第二步：如果仍暂停，新增 `[Training] BackgroundMode`，用 Harmony 前缀让训练模式下失焦不触发 `GameManager.Pause`；加载/过场不受影响。
  - watchdog 保留作为兜底。
- **理由**：先验证最低成本方案；补丁只在训练模式生效，正常游玩不受影响。
- **后果**：需要 ILSpy 核实 `Pause`/焦点回调；补丁要避免破坏手动 Esc 暂停。
- **替代**：第二台机器/VM（成本高，作为最后退路）。

---

## ADR-027 遥测走 UDP，录制走 JSONL

- **日期**：2026-11-20
- **状态**：已采纳（S2.5-P1）
- **背景**：控制台不能直连游戏 TCP（单客户端）；训练进程需要把观测/动作/指标发给控制台。
- **决定**：
  - 训练进程 → 控制台：UDP `127.0.0.1:8767`，JSON 帧，15Hz。
  - 控制台未开时发送失败即丢弃，不影响训练。
  - 录制：训练进程直接写 JSONL，每局一个文件 + `meta.json`。
- **理由**：UDP 无连接、无背压、实现简单；可视化允许少量丢包。录制不依赖控制台，保证完整。
- **后果**：控制台不能保证 100% 帧到达；需要 UI 侧处理丢帧。
- **替代**：TCP/WebSocket（更可靠但更重）；共享内存（跨进程复杂）。

---

## ADR-028 “AI 理解难度” = 危险度 + 不确定度 + 价值

- **日期**：2026-11-20
- **状态**：已采纳（S2.5-P3）
- **背景**：“理解难度”不是标准 RL 指标；单一黑盒分数不可解释。
- **决定**：拆成三条展示：
  - 危险度：最近子弹距离、2m 内子弹数、预计命中时间、HP。
  - 不确定度：policy entropy / 最大 entropy。
  - 价值估计：`V(s)`。
  - 可选组合条 `difficulty = 0.5*danger + 0.5*uncertainty`，标注“启发式”。
- **理由**：可解释、可调；不同指标能定位不同问题（局面危险 vs 策略犹豫 vs 价值偏差）。
- **后果**：需要每 10 步做一次 policy 前向；控制台未连接时跳过。
- **替代**：只用 entropy（信息不足）；只用 danger（看不到策略状态）。

---

## ADR-029 引入运行时 TrainingMode 开关；watchdog 改用 ClearAllMultipliers

- **日期**：2026-11-21
- **状态**：已采纳（S2.5-P0 第二步，修订 ADR-026）
- **背景**：
  - P0 30 分钟实测 watchdog 501 次（≈3.6s/次），配置方案失败，坐实要打补丁。
  - 用户补充：插件随游戏自启动、训练行为全程生效、游戏内无法开关；在 1-1 手动暂停被 watchdog `ForceUnpause` 撤销。
  - 根因之一：插件没有运行时 `TrainingMode` 状态；watchdog/TCP 只看 cfg，启动即全程生效，且不区分“失焦暂停”与“手动暂停”。
  - **重要纠错（2026-11-21 二次反编译 + 日志统计）**：最初假设抖动源于失焦 `OnApplicationFocus→Pause()`，实测证伪——日志 `watchdog unpause paused=True` 仅 **1 次**，`paused=False` **879 次**，且上下文紧跟 `changing health to`（玩家受击/死亡）。反编译 `BraveTime` 证实：受击/死亡序列调用 `RegisterTimeScaleMultiplier(0f, source)` → `UpdateTimeScale()` 把 `Time.timeScale` 乘成 0；旧的 watchdog 用 `gm.ForceUnpause()` + `Time.timeScale=1f` 硬拉，但 `ForceUnpause` 只清 GameManager 自己的乘数，清不掉受击序列注册在其它 GameObject 上的 0 乘数，且下一帧又注册 → 每 3.6 秒反复抖动。原 ADR-026 的“拦 OnApplicationFocus/Pause”方案打错靶子，已否决。
- **决定**：
  1. 引入运行时 `TrainingMode` 状态，所有训练行为（watchdog、TCP 注入）统一门控。
  2. 三条开关入口：**P 键热键**（游戏内即时切换）、**TCP 连接自动置 on / 断开置 off**（对接 P4 Start/Stop 与 ADR-010）、**cfg `TrainingModeOnStart`**（默认 false）。
  3. TCP server 采用**常驻轻量监听**（不刷 diag、不抢焦点）：连接即置 on、断开即置 off；watchdog 严格只在 on 时运行。
  4. watchdog 修正：检测到 `timeScale<=0.001 && !gm.IsLoadingLevel` 时调用 `BraveTime.ClearAllMultipliers()`（而非 `ForceUnpause`），从根上清掉所有 0 乘数源，让 timescale 稳定在 1；再 `Time.timeScale=1f` 兜底。限流日志。
  5. 不再打 `OnApplicationFocus`/`Pause` 补丁（对 879 次 `paused=False` 无效；那 1 次失焦暂停由 watchdog 的 `ClearAllMultipliers` + `ForceUnpause` 兜底即可）。
- **理由**：`ClearAllMultipliers` 对症真正的 timeScale 归零源；`TrainingMode` 解决“无法自主管理插件运行”，正是控制台的底层状态。
- **后果**：
  - 需重编译部署 DLL，游戏需重启才加载新插件。
  - `ClearAllMultipliers` 会同时取消游戏正常的受击停顿/子弹时间——训练场景无影响，普通游玩时 watchdog 关闭所以不受影响。
  - TCP 连接/断开会改变训练模式；`EtgGymEnv` 连接即进入训练模式，断开回到纯游玩。
- **替代**：
  - 拦 `OnApplicationFocus`/`Pause()`（已否决：日志证伪，879/880 次并非暂停路径）。
  - `PreventPausing=true`（ADR-015 已否决：锁瞄准/射击）。
  - 只加 `BackgroundMode` cfg 无运行时开关（已否决：不解决“游戏内无法开关”）。

---

## ADR-029b watchdog 必须放行手动暂停（IsPaused 不能作为触发条件）

- **日期**：2026-11-21
- **状态**：已采纳（S2.5-P0 第二步实机验收发现的回归 bug）
- **背景**：
  - ADR-029 实现后实机验收：TCP 连接已自动置 `TrainingMode=ON`，但用户按 Esc 仍被取消。
  - 日志铁证：`[MODE] TrainingMode=ON reason=tcp-connect (watchdog=active)` 后紧跟 **9 次** `watchdog unpause paused=True timescale=0.00 -> ClearAllMultipliers`——每次 Esc 手动暂停都被 watchdog 立刻撤销。
  - 根因：我把 `ClearAllMultipliers` 修对了“timescale 归零”，却漏改触发条件——`TickPauseWatchdog` 仍是 `if (gm.IsPaused || Time.timeScale <= 0.001f)`，且内部 `if (gm.IsPaused) gm.ForceUnpause()`。**旧版 watchdog 也有同样缺陷**，这正是用户从一开始“1-1 想暂停却被阻止”的直接原因，ADR-029 并未修到它。
- **决定**：
  1. `TickPauseWatchdog` 在 `if (gm.IsPaused) return;` 处提前退出——真实暂停（手动 Esc / 暂停菜单）是玩家意图，**永远不修复、不撤销**。
  2. 触发条件收窄为仅 `Time.timeScale <= 0.001f`：只处理受击/死亡注册的 BraveTime 0 乘数。
  3. 删除 `if (gm.IsPaused) gm.ForceUnpause();`——watchdog 不再拥有任何解冻/取消暂停的能力，只清 timescale 乘数。
  4. 日志文案从 `watchdog unpause` 改为 `watchdog unfreeze paused=False`，便于区分“真暂停被误吃”的回归。
- **理由**：30 分钟日志 `paused=True` 仅 1 次、`paused=False` 879 次——需要修的 timescale 归零全是 `paused=False`，摘掉 `IsPaused` 分支不损失任何真实覆盖，却彻底放行手动暂停。
- **后果**：
  - 已重新编译部署 DLL（70144B），需重启游戏加载。
  - 临时规避手段：按 P 键关 TrainingMode 也能暂停（P 键优先级高于 TCP 自动管理，不会被 `TickTrainingModeFromTcp` 自动开回）——根治后不再需要。
- **替代**：
  - 保留 `IsPaused ||` 条件（已否决：会吃手动暂停，即本 bug）。
  - 只看 `OnApplicationFocus` 补丁（ADR-029 曾否决，但 ADR-029c 因前提变化恢复）。

---

## ADR-029c 训练模式下拦 OnApplicationFocus 失焦暂停（恢复被否决的补丁）

- **日期**：2026-11-21
- **状态**：已采纳（用户确认 2026-11-21；恢复 ADR-029 曾否决的方案）
- **背景**：
  - ADR-029b 修好“手动 Esc 被吃”后，实机出现新问题：**训练模式 ON 时失焦直接弹出暂停菜单且不再恢复**。
  - 日志铁证：`ts=0.00 paused=True focus=False` 持续刷屏；MODE 序列 `tcp-connect ON → P-key OFF → P-key ON`。
  - 根因：手动 Esc 与失焦暂停**都表现为 `gm.IsPaused=true`**，事后无法区分来源。ADR-029b 的 `if (gm.IsPaused) return` 一刀切把两者都放行，于是失焦暂停也留下了。
  - 反编译实证（`ilspycmd -t GameManager`）：`OnApplicationFocus(bool)` 第 1010–1014 行，`!focusStatus && PrimaryPlayer!=null && !PreventPausing && !m_loadingLevel && !m_paused` 时调 `Pause()`；手动 Esc 走输入系统**直接调 `Pause()`**，不经过此方法。
  - ADR-029 曾否决此补丁，理由是“失焦只占 1 次、watchdog 会恢复”——但前提已变：ADR-029b 后 watchdog 不再恢复真实暂停，那 1 次便成了暂停卡死。
- **决定（建议）**：
  1. 新增 Harmony 前缀补丁 `GameManager.OnApplicationFocus(bool)`。
  2. 仅当 `TrainingEnabled && !focusStatus` 时：手动写回 `m_applicationHasFocus=focusStatus` 保持字段语义，然后 `return false` 跳过原方法（不 Pause）。
  3. 其余情况 `return true` 走原方法——普通游玩、手动 Esc 零影响。
  4. 补丁无条件安装（Prefix 在非训练态 `return true` 零副作用），不受 `HarmonyProjectiles` 配置牵连。
  5. watchdog 的 `if (gm.IsPaused) return` 保持不变：手动暂停永远放行。
- **理由**：从源头拦失焦暂停，是区分“手动暂停 vs 失焦暂停”的唯一干净途径；三个场景各归各位（失焦→补丁拦、受击→watchdog 清乘数、手动 Esc→放行）。
- **后果**：
  - 需重编译部署 DLL、重启游戏加载。
  - `m_applicationHasFocus` 保持 false 期间，锁定瞄准/射击不受影响（不碰 `PreventPausing`）。
- **替代（已否决）**：
  - watchdog 里用 `Application.isFocused` 区分（否决：focus 变化与 Pause 时序不一定同步，手动暂停时也可能失焦，误判风险高）。
  - `PreventPausing=true`（ADR-015 已否决：锁瞄准/射击）。

---

## ADR-030 用 `TelemetryWrapper` 作为唯一遥测集成点

- **日期**：2026-11-21
- **状态**：已采纳（S2.5-P1.5）
- **背景**：
  - P1 的 `Telemetry` / `SessionRecorder` 是独立模块，设计上不依赖 PPO，这是对的。
  - 但 `EtgGymEnv` 没有调用它们；S3 只能用私有 `_last_obs` 手动接，且控制台拿不到 `reset` 事件和 episode 编号。
  - 动作语义未固定：S3 会用 `DemoAActionWrapper` 把 2D 映射成 6D，遥测应记录 2D。
- **决定**：
  1. `EtgGymEnv` 暴露公开只读属性 `last_raw_obs`。
  2. 新增 `python/etg_gym/wrappers.py::TelemetryWrapper`，作为唯一集成点。
  3. 顺序固定：`TelemetryWrapper(DemoAActionWrapper(EtgGymEnv))`，遥测记录 **2D 动作**。
  4. payload 增加 `schema`、`type=reset|step`、`episode`；`reset()` 发 reset 事件。
  5. `SessionRecorder` 增加 `flush_every=100`；session 目录加微秒。
  6. `p1_smoke` / `p1_live` 增加 `--out`，把证据写到 `artifacts/`。
- **理由**：保持 P1 与算法解耦；只加一层胶水，P2/S3 共用；控制台能可靠地按局清零。
- **后果**：S3 训练脚本只需套两层 wrapper；遥测未连接时仍是 no-op；P2 必须处理 reset 事件。
- **替代**：
  - 在 `EtgGymEnv.step()` 里直接调 telemetry（否决：环境耦合控制台）。
  - 继续用 `env._last_obs`（否决：私有字段脆弱）。

---

## ADR-031 训练入场一次性复位 Pixelator 淡出状态（黑屏修复）

- **日期**：2026-11-22
- **状态**：已采纳（用户确认 2026-11-22）
- **背景**：
  - 用户复跑 `p1_live_wrap` 两次均 `pass=true`（1344 / 1348 obs，0 重连，UDP 全收），但训练期间“UI 可见、游戏世界全黑”，手动 Esc 暂停再继续后恢复。
  - 只读日志 `[pix:*]` 给出完整证据链：
    - 接入前：`fade=0.000 sat=0.000 paused=True ts=0.00 overridePause=True`（正常暂停淡出完成）。
    - tcp-connect 进入训练时仍 `fade=0 / sat=0 / paused=True`。
    - 随后某处调用 `GameManager.ForceUnpause()`：反编译 `GameManager.cs:2342-2348` 确认它只恢复 `saturation=1` / `overridePause=false`，**不恢复 `Pixelator.fade`**，于是变成 `fade=0 sat=1 paused=False ts=1`——游戏在跑但世界黑。
    - 全程 `[pix:tick]` 保持 `fade=0`；`focus-lost-before/after` 证明 ADR-029c 失焦补丁正常（`paused=False`）。
    - 手动 Esc 再恢复之所以有效，是 `GameManager.Pause()` 启动的 `PixelateCR()` 第一帧即把 `fade` 写回 `1`。
- **决定**：
  1. 只在训练模式 **OFF→ON 的瞬间**做一次入场清理 `RestoreTrainingRenderState(reason)`。
  2. 若 `GameManager.IsPaused` → `ForceUnpause()`；随后 `BraveTime.ClearAllMultipliers()` + `Time.timeScale = 1f`。
  3. `Pixelator.fade = 1f`、`saturation = 1f`、`overrideTileScale = 1`；`GameManager.Options.OverrideMotionEnhancementModeForPause = false`。
  4.  cleanup 前后各打一条 `[pix:entry-before/after:<reason>]`，便于复验。
  5. 训练进入之后**不再**自动复位 Pixelator：手动 Esc 仍按 ADR-029b 放行，watchdog 仍只清 timescale 乘数。
- **理由**：黑屏来自“训练接入前已暂停淡出 + ForceUnpause 漏恢复 fade”这一一次性时序，而不是持续运行的渲染故障；在入场点修一次即可覆盖，且不会误伤游戏自己的淡入淡出。
- **后果**：
  - 训练启动瞬间画面从黑闪回正常（一次性的视觉跳变，可接受）。
  - 需重编译部署 DLL、重启游戏加载；复验看 `[pix:entry-after:tcp-connect] fade=1.000 sat=1.000`。
- **替代（已否决）**：
  - watchdog 每次 unfreeze 都复位 Pixelator（否决：会打断房间切换 / 过场自带的 FadeToBlack）。
  - 全局 patch `ForceUnpause`（否决：影响正常游戏流程，超出训练范围）。
  - 要求用户先手动恢复再跑脚本（否决：自动化不稳定，没修根因）。

---

## ADR-032 P2 收敛为只读实时点阵，投影走统一适配层

- **日期**：2026-11-22
- **状态**：已采纳（S2.5-P2 Stage 5–9 审查后）
- **背景**：
  - P2 原稿把 P3/P4 的难度面板、PPO 指标、Start/Stop/Record 写进了 MVP，和 5.6 的“范围边界”互相矛盾。
  - `p1_live_wrap` 自己 bind 8767，与控制台互斥；录像写临时目录，无法抽帧。
  - `map_view` 计划重写 `obs.grid_obs` 的投影；payload 形状（顶层 `enemies`、列表 `projectiles`）与 `grid_obs` 输入不一致，空集对空集可假通过。
  - 没有 headless 入口和 evidence schema，`p2_smoke` 无法断言。
- **决定**：
  1. P2 = **只读**实时点阵 + Episode 面板 + status/log；Start/Stop/Record、难度、概率、PPO 指标全部留 P3/P4。
  2. 唯一投影链：`payload_to_raw()` → `obs.grid_obs()` → `project_cells()`；`map_view` 不写第二套坐标公式。
  3. 新增 `python/console/receiver.py`（UDP drain/校验/latest）和 `ConsoleApp(headless=True).pump()`；`scripts/p2_smoke.py` 负责离线/headless 验收。
  4. 实机夹具：`p1_live_wrap --no-udp --session-root artifacts/sessions --resets 2`；控制台是 8767 唯一 binder。
  5. Episode 只显示 payload `episode`；不本地 +1；`episode` 缺失/≤当前值或 `seq` 回退按隐式 reset 处理。
  6. 性能验收：同 seed 3×60s 中位数，`median_with ≥ 0.95*median_without`；`render_fps ≥ 10`。
- **理由**：把 P2 收回“能实时看且能自动证明”的最小范围；接口冻结后 2–3 天可完成，不再边写边改。
- **后果**：P3/P4 延后；P2 不做 always-on-top / fit room / 多实例守卫；不改 C# 插件与 P1/P1.5 schema。
- **替代（已否决/推迟）**：
  - 先做 JSONL 回放、不做 live（用户明确要 PPO 前实时控制台；回放留 P4）。
  - 加 `type=train` 包送 PPO 指标（P3/S3 再说）。
  - 给 `pack_step` 加 damage 字段（P2 用 HP 差分，避免改 schema）。

---

## ADR-033 控制台不显示坑洞/陷阱/障碍（数据源缺失，维持 ADR-032 约束）

- **日期**：2026-11-24
- **状态**：已采纳（否决新增显示需求）
- **背景**：
  - 用户反馈：P2 控制台画面缺少坑洞、陷阱、障碍物等环境危险物。
  - 只读调查定性：**不是渲染 bug**。`pack_step` 的 `room` 只有 `walls`/`enemies`，C# payload 从未采集 hazard；`obs.grid_obs` 的 7 通道只实现了 0/1/2/6，通道 3/4/5 是空的（原规划 5=陷阱）。控制台没有数据可画。
  - 游戏侧数据可获得：`DungeonData.GetCellTypeSafe() == CellType.PIT`（坑洞）、cell 的 `containsTrap` / `IsTrapZone` / `doesDamage`（陷阱）、`breakable`（障碍），均为 1m cell。
- **决定**：**不做**。不改 `Plugin.cs`、不改 `pack_step` payload、不改 ADR-032 冻结的 schema；控制台维持墙/敌/弹/玩家四通道。用户明确选择“不做，理由是会打破之前的约束”。
- **理由**：ADR-032 后果条明确“不改 C# 插件与 P1/P1.5 schema”；P2 已全绿收官（含性能 D），为一个显示增强去动上游采集链、重编译部署 DLL，收益/风险不划算，且会破坏已冻结的验收口径。
- **后果**：控制台仍无法看到环境危险物；S3 PPO 若需要 hazard 感知，须作为新任务重新走 ADR（届时通道 5 语义已规划为陷阱，可低成本接入）。
- **替代（已否决）**：
  - 加 `room.hazards:[[x,y,type]]` 到 C# payload（否决：改 C# + 改 schema，打破 ADR-032）。
  - 只改显示层画空通道 3/4/5（否决：当前数据为空，无可见变化，属假修复）。

---

## ADR-034 S3-A：15Hz 决策 + dt 奖励 + 2D 动作（修 46Hz 基线）

- **日期**：2026-11-24
- **状态**：已采纳（用户确认「确认」，按 S3-ppo.md 执行 S3-A）
- **背景**：
  - S2 反推 `928.1/20.11≈46.2 步/秒`，P0 实测 `44.9 obs/s`，说明 C# `Time.frameCount % 4` 在约 185fps 下变成 46Hz，不是设计的 15Hz；`+0.067/step` 实际 3/秒；`gamma=0.99` 有效视野仅约 2.2 秒。
  - S3 审查（`artifacts/reviews/S3/`）B1/B2/B3/M1/M2/M8/B8 要求先修频率、奖励尺度和动作语义，再做 PPO；文档把 S3-A 列在 S3-B 之前。
- **决定**：
  1. **C# `Plugin.cs`**：拆 `TickTcp` — 每帧 `TryGetAction` / reset / `ApplyTcpAction`（动作始终用最新值），只有到点才 `PublishObservation`。使用 scaled `Time.time`，`DecisionInterval = 1/15 s`；连接时初始化 `_nextDecisionTime = Time.time + DecisionInterval`；到点后**赋值** `Time.time + DecisionInterval`（禁止 `+=` 补发）；落后超过一个间隔也一样重置，不追帧。
  2. **C# 配置**：新增 `[Training] Timescale`（默认 `1`，S3-B 起设 `2`）；`TickPauseWatchdog` 与 `RestoreTrainingRenderState` 恢复**配置值**，不再写死 `Time.timeScale = 1f`。F2 reset / boot 路径仍置 1，不属训练稳态。
  3. **Python `env.py`**：dt 奖励 `dt = min(max(0, game_time - prev_game_time), 0.2)`；`reward = dt - damage - 10*death_delta + near_miss`，`near_miss` 在 S3-A 固定为 **0**（若启用须 ≤0.01/步，删除 0.2 cap）；clip `[-12, 2]`；`reset()` 初始化 `_prev_game_time`，`step()` 末尾更新；`info` 输出 `dt`、`dt_clipped_steps`，验收要求逐局为 0。
  4. **Python `wrappers.py`**：新增 `DemoAActionWrapper(gym.ActionWrapper)`，`action_space=MultiDiscrete([9,2])`；`roll=1 && move=0` → 映射 6D 时把 move 置 **3（Dir8 的右）**、aim 保持 0（不用 aim=3）；其余动作透传，shoot/reload/interact 恒 0。Wrapper 顺序固定 `Monitor(TelemetryWrapper(DemoAActionWrapper(EtgGymEnv())))`，Telemetry 记录 2D 动作。
  5. **验收**：新增 `scripts/s3_acceptance.py`，离线（wrapper 映射 / dt reward）+ 实机（60s≈900 步、15±1.5Hz、`dt_clipped_steps=0`、0 重连、稳态 `paused=False/ts=1`、动作 `[9,2]`、10 分钟 soak）产出证据 JSON。
- **理由**：先把决策频率与奖励口径固定，S3-B 的 500k 训练才有可比性；Agent, 环境, 奖励, 动作四者必须同时冻结，否则 checkpoint 不可复现。
- **后果**：
  - 需要重编译并部署 C# DLL（用户需关游戏）；既有 cfg 缺 `Timescale` 时插件启动自动补默认 1，不影响 P2 已验收行为。
  - 旧 46Hz 基线不可比；S2 的 `mean_reward=51.44` 仅作历史参考，S3-A 必须重跑随机基线。
  - S3-B/C（PPO 本体、features extractor、2x 训练）不在本轮；P3/P4 难度面板与启停/回放继续延后。
- **否决的替代**：
  - 只改 Python 的 `+0.067→0.0667` 而不改 C# 频率（否决：reward 仍是 3/秒，gamma 视野仍太短）。
  - 用 `aim=3` 表示翻滚方向（否决：`Dir16(3)` 是 67.5°，不是右；S3 审查 B8）。
  - 用 `timeScale=2` 直接把频率提到 30Hz（否决：决策频率必须按 scaled 游戏时间计，wall-clock 翻倍不应改变每游戏秒的决策数）。

---

## ADR-035 S3-B：首次 PPO 500k（自定义 extractor + 同 env 分块训练 + 2x 游戏时间）

- **日期**：2026-11-24
- **状态**：待用户确认（S3-A 已收尾：A/B/D 通过 + C 已批准豁免 `de1c251`）
- **背景**：
  - S3-A 已冻结 agent/env/reward/action：scaled `Time.time` 15Hz、dt reward（cap 200ms、clip `[-12,2]`、near_miss=0）、`DemoAActionWrapper([9,2])`，实机 B/D 全绿。
  - S3 审查 B4/B5/B9 + M5/M8：`EvalCallback` 第二 env 会被 TCP 单客户端踢线；7 通道 float32 grid 不会被 SB3 当图像，必须自定义 extractor；需 `--resume` / checkpoint / TensorBoard / 固定 eval JSON keys。
  - 环境已核实：Python 3.12.16 / torch 2.11.0+cu128 / CUDA 可用（RTX 5060 Ti 16GB）/ stable-baselines3 2.9.2 / gymnasium 1.4.0。
- **决定**：
  1. **新增 `python/etg_gym/policies.py::EtgFeaturesExtractor(BaseFeaturesExtractor)`**：`grid (7,64,64)` float32 → 3 层小 CNN（32/64/64，3×3 + ReLU + stride 2）展平 → 与 `scalars (20,)` / `rays (32,)` 的 MLP 拼接 → `features_dim=256`。不使用 aim/shoot 以外的动作分支。
  2. **新增 `scripts/train_ppo.py`**：`MultiInputPolicy` + 上述 extractor；argparse 至少 `--timesteps / --out / --seed / --resume / --record / --timescale`（默认 2，S3-B 用 2x 游戏时间；仍按 scaled 游戏秒 15Hz，wall-clock 步数约翻倍）。超参按 `S3-ppo.md` 2.2：`n_steps=1024 / batch=256 / lr=3e-4 / gamma=0.99 / gae=0.95 / clip=0.2 / ent_coef=0.01 / n_epochs=4 / device=cuda / total=500_000`。
  3. **分块训练**：外层 `for chunk in range(0, 500_000, 50_000)`，`model.learn(50_000, reset_num_timesteps=False)` → **同一 env** 跑 5 局 eval（临时中断训练，不用第二 env）→ 存 `ckpt_<steps>.zip` → 记录 `ep_rew_mean@steps` / `ep_len_mean@steps`。Ctrl+C / 异常时用 `try/finally` 存 `ckpt_interrupt.zip`。`--resume` 载入 ckpt + `set_random_seed`。
  4. **新增 `scripts/eval_ppo.py`**：载入 ckpt 在同一 env 跑 20 局（10 deterministic + 10 sampled），记录 `mean_survival_s` / `mean_reward` / `deaths`，写 `artifacts/ppo/s3_eval_500k.json`（固定 keys 含 `pass`）。
  5. **cfg**：训练前把游戏侧 `Timescale` 从 1 改为 **2**；S3-B 稳态日志断言 `ts=2.00`、wall-clock 60s 约 120 游戏秒（步数约 1800）。不改 C#、不改 obs 维度、不改 payload schema。
  6. **验收（冻结见 `S3-ppo.md` 2.5）**：离线（无游戏）验证 extractor forward shape + SB3 构造 + CLI 参数；实机 100k 不崩 / 0 重连 / 稳态 `paused=False ts=2`；500k 后 20 局 `mean_survival_s > 30`（S3-A 随机基线 17.397s）且 TensorBoard + eval JSON 落盘。
- **理由**：S3-A 已把决策频率/奖励/动作固定，500k 训练才有可比性；extractor 必须匹配 obs 实际形状（7×64×64 float32），否则 SB3 会把它当普通向量展平而丢失空间结构。2x 游戏时间让 500k 步在墙钟时间内可行，但每游戏秒决策数仍是 15。
- **后果**：
  - 训练需游戏持续运行（用户布场后不关），单 TCP 客户端被本训练进程独占；P2 控制台可只读 8767 并行观看。
  - 100k 在 2x 下约 1 小时（500k 约 5 小时），需分阶段跑并允许 `--resume` 中断续训。
  - checkpoint/eval/TensorBoard 写 `artifacts/ppo/`（已 gitignore，不入库）。
  - 不进 P3/P4（仍依赖 PPO 模型存在，S3-B 产出后才解锁）。
- **否决的替代**：
  - `EvalCallback` 第二 env（否决：TCP server 单客户端，第二 env 会踢掉训练连接 — S3 审查 B4）。
  - 把 grid 改成 3 通道 uint8 让 SB3 内建 CNN 处理（否决：会丢掉 7 通道语义、需改 obs 契约，违反 S3-A 冻结）。
  - 用 `timeScale=2` 把决策频率提到 30Hz（否决：S3-A 已定 scaled 时间 15Hz，wall-clock 加速不改每游戏秒决策数）。
