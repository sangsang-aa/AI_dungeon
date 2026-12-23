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
- **状态**：部分执行——规则 bot 由 ADR-041 偏离（2026-11-30）；随机基线已完成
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
- **状态**：已采纳（2026-11-25 用户确认「批准」；S3-A 已收尾：A/B/D 通过 + C 已批准豁免 `de1c251`）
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

---

## ADR-036 S3-B 首跑崩溃修复：非有限观测归零 + 训练态 2x timescale 持久维持

- **日期**：2026-11-25
- **状态**：已采纳并已实现（2026-11-25 用户批准完整修复；失败 run 归档 `artifacts/ppo/failed_20261125_1111/`；C# 编译 0 错 0 警，离线回归 10 项全绿；**DLL 已于 2026-11-25 12:30 部署并 hash 校验通过，从 0 全新重跑前须先过 60 秒 2x 预检**）
- **背景**：
  - S3-B 首次 100k 实机在 **702 步**崩溃：`s3b_train_summary.json` 记录 `fatal=ValueError: Expected parameter logits ... found invalid values: tensor([[nan, ...]])`，只留下 `ckpt_interrupt.zip`，没有 `ckpt_100000.zip` / `ckpt_500000.zip`，所以后续 `--resume` 与 `eval_ppo --ckpt` 报 checkpoint not found。
  - P1 录制铁证：`sessions/20261125_111132_063282/episode_0002.jsonl` 与 `sessions/20261125_111237_676053/episode_0003.jsonl` 各有一条 `player.vx/vy=NaN`，都发生在翻滚 + 无敌帧；`obs.scalar_obs()` 把 `vx/vy` 归一化后未做有限性检查，NaN 经 `EtgFeaturesExtractor` 进入 policy logits。
  - 独立问题：cfg `Timescale=2`、决策钟打印 `timescale=2.00`，但本次 `[pix:tick]` 77 条里 69 条是 `ts=1.00`，`ts_ok=false`。ADR-034/035 只在事件点写 `Time.timeScale=2`，训练稳态被游戏侧/BraveTime 覆盖回 1；watchdog 旧条件只处理 `ts<=0.001`，覆盖不到 1。
  - `ckpt_interrupt.zip` 经 SB3 加载确认全部张量有限，技术上可续，但 702 步含 NaN 观测和大量 1x 时间，不作为干净基线。
- **决定**：
  1. **C# `F(float)` 增加有限性保护**：`NaN` / `±Infinity` 统一输出 `"0.000"`。不改 payload schema、不改字段名，只是把传感器偶发的非法数在序列化源头归零。
  2. **C# 增加 `ApplyTrainingTimescale()` helper**：训练态入场、watchdog 修复时先 `BraveTime.ClearAllMultipliers()`，随后在 `_configuredTimescale > 1` 时注册以插件自身 `gameObject` 为来源的持久乘数，再写 `Time.timeScale = _configuredTimescale`；训练 OFF 时用 `BraveTime.ClearMultiplier(gameObject)` 清掉自己的乘数并恢复 `Time.timeScale = 1f`。这样 2x 不再依赖一次性赋值。
  3. **watchdog 从“仅 ts=0”扩展为“偏离配置值即修复”**：训练中且 `!gm.IsPaused && !gm.IsLoadingLevel` 时，只要 `|Time.timeScale - cfg| > 0.01f` 就走同一修复路径；日志仍按 2s 限流，文案区分 `unfreeze` / `restore`。
  4. **Python 侧兜底**：`EtgGymEnv` 在接收 raw obs 后递归把非有限 float 替换为 0，`_pack_obs()` 输出再做 `np.nan_to_num` 保证有限；累计 `nonfinite_obs_fields`，写进 `info` 与训练 summary/eval 证据。UDP/JSONL 不再出现非法 NaN 字面量。`s3_eval_100k.json` / `s3_eval_500k.json` 的 `pass` 额外要求 `nonfinite_obs_fields == 0`。
  5. **重跑口径**：本次 702 步失败 run 原样归档到 `artifacts/ppo/failed_20261125_1111/`；部署新 DLL 并从 0 重跑 100k/500k，不复用 `ckpt_interrupt.zip`。
- **理由**：NaN 是数据源非法值，必须在最接近源头处归零，同时在 Python 侧保留最后一道防线；2x 是 ADR-035 冻结的验收条件，不能靠“恰好没被覆盖”维持。归档而非删除失败证据，符合用户的数据完整性要求。
- **后果**：
  - 需要重新编译并部署 C# DLL；用户必须先彻底关闭游戏，再覆盖 `BepInEx/plugins/EtgGym/EtgGym.dll` 并校验 hash。
  - 多一次 `BraveTime` 乘数注册；普通游玩（TrainingMode OFF）不受影响，手动 Esc 仍由 ADR-029b 放行。
  - 100k/500k 证据 JSON 新增 `nonfinite_obs_fields` 字段，`pass` 判据收紧；旧 `s3b_offline.json` 需要重跑更新。
- **否决的替代**：
  - 只在 Python `scalar_obs` 里 `np.nan_to_num`（否决：raw JSONL/UDP 仍带 NaN，C# 源头未修，且 ts=1 问题无解）。
  - 继续用 `ckpt_interrupt.zip` 续训（否决：702 步已受 NaN/1x 污染；虽然权重有限，但基线不干净）。
  - 把 cfg `Timescale` 改回 1 并修改验收口径（否决：打破 ADR-035 冻结的 2x 与 wall-clock 预算）。
  - 直接改 `s3_acceptance.py` 让 `ts_ok` 接受 1（否决：掩盖问题，不是修复）。

---

## ADR-037 S3-B 预检口径：频率按 scaled 游戏时间判定，2x 下 artifact 直接带 NaN 证据

- **日期**：2026-11-25
- **状态**：已采纳（用户批准「修正并重跑」）
- **背景**：
  - ADR-036 DLL 部署后首轮 60 秒 2x 预检 `artifacts/s3_precheck_2x.json`：`reconnects=0`、`dt_clipped_steps=0`、`max_step_gap=0.164s`、`steady_ts_bad=0`、`paused_ok=true`、`ts_ok=true`，决策钟打印 `timescale=2.00`，游戏日志最近 60 条 `[pix:tick]` 全为 `ts=2.00/paused=False` —— 稳定性与 2x 维持全部达标。
  - 但 artifact 仍为 `pass=false`：`steps=1537`、`hz=25.6`、`expected_steps=[810,900]`，`step_ok=false` 且 `hz_ok=false`。
  - 根因是 `scripts/s3_acceptance.py::run_live` 把 `expected = 15.0 * duration`、`hz = steps / elapsed` 写死为 wall-clock 1x 口径；`--timescale` 只喂给 `log_evidence()` 做稳态检查，没参与频率判据。2x 下 wall-clock 步数自然翻倍，判据误报。
  - 按 scaled 时间计算 `1537 / 112.44 = 13.67Hz`，与 S3-A 1x 实测 `824/60.02 = 13.728Hz` 基本一致，证明 ADR-034 的 15Hz 决策钟在 2x 下行为正确。
  - 另：预检脚本未输出 `nonfinite_obs_fields`，缺少 ADR-036 修复的直接证据字段（训练脚本已通过 `ReconnectWrapper.stats()` 输出）。
- **决定**：
  1. **`run_live` 频率判据改为 scaled 游戏时间**：新增 `hz_scaled = steps / total_game_seconds`（`total_game_seconds` 是逐 step 累加的 `info["dt"]`），`expected = 15.0 * total_game_seconds`；`step_ok` / `hz_ok` 基于这两个值，阈值不变（0.9–1.0 倍、`13.5–16.5Hz`）。
  2. **保留 wall-clock `hz` 与 `expected_steps` 之外的信息字段** `expected_steps_wall`，避免历史 artifact 语义断裂；新增 `hz_scaled` 作为判据字段。
  3. **`TelemetryWrapper` / `DemoAActionWrapper` 显式转发 `nonfinite_obs_fields`**（同 `last_raw_obs` 的 wrapper 链遍历方式），预检 artifact 输出该计数并把 `== 0` 纳入 `pass`；`run_soak` 的 `soak_pass` 同步纳入。
  4. 修正后从 0 重跑 60 秒 2x 预检，artifact 全绿才开 100k；不复用本次 `pass=false` 的证据作为放行依据，但原文件保留，不覆盖。
- **理由**：ADR-034/035 冻结的 15Hz 是 **scaled 游戏时间**概念，wall-clock 加速不应改变每游戏秒决策数；判据必须与实际语义同口径。NaN 证据前置到预检，可以在开 500k 之前就发现回归，而不是等训练崩了再查。
- **后果**：
  - `s3_acceptance.py` live/soak artifact 新增 `hz_scaled`、`expected_steps_wall`、`nonfinite_obs_fields`；`hz` 仍表示 wall-clock 频率（信息字段，不再是判据）。
  - `run_baseline` 早已按 `steps / survival_s`（scaled）判频，无需改动；S3-A 既有 artifact 不回溯修改。
  - 不改 C# / obs schema / 训练超参；ADR-035 的 B/C 阈值不变。
- **否决的替代**：
  - 按 `--timescale` 把 wall-clock 期望线性放大 2 倍（否决：实测 scaled 有效倍率 1.873，不等于配置值；直接测 `game_seconds` 更稳）。
  - 用 CHANGELOG 豁免本次 `pass=false` 直接开训（否决：以后每次 2x 预检都会误报，且缺 NaN 直接证据）。
  - 把 15Hz 判据改成 30Hz wall-clock（否决：违背 ADR-034「按 scaled 时间计」的冻结口径）。

---

## ADR-038 S3-B 100k 验收：死亡软重置不计入 step gap，checkpoint 按 SB3 实际步数命名

- **日期**：2026-11-25
- **状态**：已采纳（用户批准「ADR-038 并继续 400k」）
- **背景**：
  - 100k 实机训练成功：`artifacts/ppo/s3b_train_summary.json` `pass=true`，`end_step=100352`、`fatal=null`、`interrupted=false`、0 重连、`nonfinite_obs_fields=0`、稳态 18266 样本全 `paused=False ts=2.00`、`decision_clock_ok=true`、`telemetry_failed=0`、`recorder_steps=102825`。
  - 但与冻结验收文字有两处不一致：
    1. `flow.max_step_gap_s=16.244`，B 项写 `≤5s`。
    2. checkpoint 文件是 `ckpt_50176.zip` / `ckpt_100352.zip`，B 项写 `ckpt_50000.zip` / `ckpt_100000.zip`。
  - 录制证据：`sessions/20261125_130035_641054/episode_0004.jsonl` 第 284→285 行，`seq 2595→3033`、`wall_gap=16.226s`、`game_gap=32.055s`，after 帧 `episode_reason=death`；BepInEx 日志同时出现 `[BOOT] watchdog unfreeze paused=False timescale=0.00 -> ApplyTrainingTimescale, target=2.00`。判定为死亡→软重置期间游戏侧 ts 归零的重建开销，全程 `reconnects=0`，不是 TCP 断流。
  - `n_steps=1024`（ADR-035 冻结超参），`learn(50000)` 必须跑满 49 个 rollout = 50176 步才能返回；`100000` 对应 98 个 rollout = 100352 步，checkpoint 按 `model.num_timesteps` 实际值命名。
- **决定**：
  1. **B 项 `max_step_gap≤5s` 判据改为「仅 steady/running 段的 step gap ≤5s；死亡→软重置瞬态（日志同时有 watchdog unfreeze/ts=0→cfg）单独记录，不计入 5s 门槛」**。本次实测 16.244s 有录制 + 日志双重证据，记为已接受的瞬态，不重跑。
  2. **checkpoint 命名按 SB3 实际步数**：文档统一写 `ckpt_50176.zip` / `ckpt_100352.zip`，并说明 `learn(50k)` 因 `n_steps=1024` 对齐实际为 50176；后续 `--resume` 一律用实际文件名，不硬编码 50000/100000。
  3. B 项据此勾选通过；`s3_eval_100k.json` 的 `pass=true` 与 `mean_survival_s=17.4968`、`ep_rew_mean@100k=12.074` 保留原值，不改判据。
  4. 续训从 `ckpt_100352.zip` 起，`--timesteps 400000` 到绝对步数 500352（对齐后约 500k 预算），不复用失败 run 的 `ckpt_interrupt.zip`。
- **理由**：训练本身全绿，两处偏差都是冻结文字没覆盖 SB3 分块语义与死亡软重置开销；按既有口径硬判会让通过的实机证据被误标失败。与 ADR-037 一致，修正文档口径而非放宽训练行为，且保留原始证据。
- **后果**：
  - `S3-ppo.md` 2.5-B 文字与 CHANGELOG-4 更新，`STATE.md` / `NEXT.md` / `SESSION_LOG.md` / `RUNBOOK.md` 同步。
  - 不改 C# / obs / 训练超参 / 评估阈值；C 项 `mean_survival_s>30` 不变。
  - 500k 验收需检查最终 checkpoint 实际编号（预计 `ckpt_500480.zip` 左右），不再以 500000 字面为准。
- **否决的替代**：
  - 把 `n_steps` 改成能整除 50000 的值（否决：ADR-035 冻结超参，且改了会让本次 100k 证据不可比）。
  - 把 16.244s 判为失败并重跑 100k（否决：录制+日志证明是死亡软重置瞬态、0 重连、稳态全绿，重跑浪费且无收益）。
  - 静默勾选 B 不改文档（否决：口径不一致会留给下次训练，用户要求文档与证据一致）。

## ADR-039 S3-C 失败诊断与修正：三层根因、安全 fallback、det/smp 分项评估

- **日期**：2026-11-25
- **状态**：已采纳（用户批准「ADR-039 + 3 条补充」，并指定落盘顺序）
- **背景**：
  - `s3_eval_500k.json`（`ckpt_501341`，20 局 10 det + 10 smp）：`mean_survival_s=25.055 < 30`，`pass=false` **正确**；`s3b_train_summary.json pass=true` 仅表示**训练流程健康**，不是 S3-B 性能通过。S3-B 的 20 局混合均值 25.06s 不达标；性能门槛统一由 S3-C 的 det/smp 分项判。
  - 逐帧诊断（`sessions/20261125_165244_296667/` 评估 20 局，录制与 JSON 步数逐局对齐）：

    | 层 | 结论 | 关键证据 |
    |---|---|---|
    | 1 | **策略本身不够强**（独立成立） | sampled 31.77s < 45s；`ep_rew_mean` 406k/456k/501k = 19.4/18.7/19.2 已平台化。改评估口径不能让它变强 |
    | 2 | **argmax 坍缩** | 策略熵 2.4–2.6 / 最大 2.89（`MultiDiscrete([9,2])`）；DET move 熵 0.569 vs SMP 1.808，DET 70% 锁死 `move=7`；DET 冻结 68.0% / SMP 17.8%；无效翻滚 19.1% / 7.7% |
    | 3 | **fallback 撞墙（真 bug）** | `DemoAActionWrapper` roll-only → `move` 写死 3（右，`Dir8(3)=right`，`Plugin.cs:1831`）；DET 右墙局 `x=153.6 / base=134 / dims=20`，向右翻滚零位移、hp=0.5 冻结 55 步后死亡 |

  - 口径冲突：`S3-ppo.md` 总目标 45s（5/283/342 行、`STATE.md:47`）vs S3-B 阶段判据 30s（221/251 行、`train_ppo.py:460`、ADR-038）。本 ADR 明确：**S3-C 用 45s 分项门槛，S3-B 的 30s 判据保留为历史，两者不混用**。
  - 随机基线 17.4s（S2/S3-A）；sampled 31.77s = +14.4s，仍不足 45s。
- **决定**：
  1. **执行顺序 C+A（不重训）→ B（条件触发）→ D（最后手段）**。三层根因独立处理：fallback 是真 bug 立即修；策略强度靠 B；观测改造放最后。
  2. **C：修 `DemoAActionWrapper.action()` 的 roll-only fallback**（安全方向属**环境语义**，见决定 3）：
     - `if roll and move == 0` 时，用 `self.last_raw_obs`（`_find_env_attr` 已转发）读 `room.base_x/base_y/dims_x/dims_y` 与 `player.x/y`，算房间中心方向 `dx = center_x - player_x`、`dy = center_y - player_y`。
     - **中心零向量**：`if abs(dx) < 0.2 and abs(dy) < 0.2` → 用 `_last_nonzero_move`，再不行用默认 3。
     - 否则按 dominant 分量映射 Dir8。**Dir8 索引冻结为**：1 上、2 右上、3 右、4 右下、5 下、6 左下、7 左、8 左上（`Plugin.cs:1825-1839`）；y 轴向上为正。
     - **状态**：`__init__` 与 `reset()` 都清 `_last_nonzero_move=0`；每次 `move != 0` 时更新它（包括 roll 同时有 move 的情况）。
     - **无 obs**：回退 `_last_nonzero_move`，为 0 则默认 3。
     - **墙格检查**：wrapper 层拿到的是 C# 原始 `last_raw_obs`，**不是** pack 后的 `grid` 数组；"grid 通道 0 是墙"在此层等价为"目标点所在 1m 格 ∈ `room.walls`"（世界格 = `base + cell`）。若中心方向首步落墙格，按与中心方向夹角依次尝试邻近 Dir8（优先另一轴），选首个不撞墙方向。
     - **边界**：中心方向只保证"不朝最近墙"，**不保证**避开内部柱子/坑（那类障碍不在 `room.walls`）；若 C+B 后仍靠墙/障碍死，才走 D。
  3. **fallback 同时用于训练与评估**：安全 fallback 是 `DemoAActionWrapper` 的环境语义，`train_ppo.py` 与 `eval_ppo.py` **必须**使用同一 wrapper 链（`TelemetryWrapper(DemoAActionWrapper(EtgGymEnv))`）。禁止只加在评估侧——否则 train/eval 分布不一致，DET 改善不可信。
  4. **A：评估改为 det/smp 分项报告，不混合均值判 pass**：
     - `s3_eval_500k.json` 增加 `det_mean/median/min/max_survival`、`smp_mean/median/min/max_survival`、`det_smp_ratio`、`det_move_entropy`、`smp_move_entropy`。
     - **pass 仍按 mean 判**；median/min 用来识别"均值被单局 55.9s 拉高"（本次 SMP 有 14.6s 与 55.9s 两极值）。
     - **不改历史 `pass=false`**。
  5. **S3-C pass 口径**（统一性能门槛）：
     `sampled_mean_survival >= 45 AND det_mean_survival >= 30 AND det/smp >= 0.75 AND 20 局全完成 AND 0 重连 AND nonfinite_obs_fields==0`。
     理由：sampled 是训练分布（衡量"学会没有"），deterministic 是部署模式（衡量"能否稳定演示"）；差距过大本身就是缺陷，不应被平均掉。
  6. **第 1 步验收动作**：用 `ckpt_501341.zip` 重评 20 局（10 det + 10 smp），看 DET 是否从 18.3s 提升，据此量化 fallback vs 熵各占多少。
  7. **B（条件触发）**：若第 1 步后 DET<30s 或 SMP<45s → 从 `ckpt_501341` 续训，`ent_coef` 0.01→0.003（或退火至 0.001），1M–2M steps，每 50k 记录 det/smp 各 5 局 + 熵。
  8. **D/action mask（最后手段）**：仅当 C+B 后仍靠墙死 → 加 scalars 墙距或动作 mask；需新 ADR + obs 版本（旧 ckpt 不兼容）。
  9. **证据卫生**：`s3_eval_100k.json` 的 `step=406109` 加 `label` 字段（如 `"resume-run first chunk, not absolute 100k"`），不改原数值/文件名；`s3_eval_500k.json` 的 `pass=false` 保持。
  10. **测试**：标准库 `unittest` 放 `tests/`（零新依赖），命令 `.\.venv\Scripts\python.exe -m unittest discover -s tests -v`。至少覆盖右墙/左墙/上墙/下墙/房间中心/无 obs/reset 清零/训练评估同 wrapper 顺序八例。
- **理由**：三层根因相互独立，改口径不能让策略变强；fallback 是可立即修的真 bug；DET/SMP 分报才能暴露退化；历史证据不篡改；训练/评估同 wrapper 是归因可信的前提。
- **后果**：
  - 改 `python/etg_gym/wrappers.py`、评估输出结构、`scripts/train_ppo.py` / `scripts/eval_ppo.py`（同 wrapper 顺序断言）；新增 `tests/`；文档 `DECISIONS.md` / `S3-C-recovery.md` / `S3-ppo.md` / `STATE.md` / `NEXT.md` / `SESSION_LOG.md` 同步。
  - 不改 C# DLL、不改 obs schema、不改 ADR-035 冻结超参；第 7 条触发才动 `ent_coef`。
  - 第 1 步重评需游戏在 TCP 8765 就绪（用户已关闭游戏，待启动后执行）。
- **否决的替代**：
  - 只改评估口径为 sampled 并标 pass（否决：31.8s<45s，未达标；且掩盖 DET 退化）。
  - 把 det/smp 混成单一均值（否决：掩盖 argmax 崩溃）。
  - 只把 fallback 加在评估侧（否决：train/eval 分布不一致，改善不可信）。
  - 现在就改 obs 加墙距（否决：旧 ckpt 不兼容，grid 已有墙通道，D 放最后）。
  - 删掉/改写 `s3_eval_500k.json` 的 `pass=false`（否决：历史证据完整性）。

## ADR-040：S3-C 恢复——保留 wrapper v2，降熵续训，语义版本化

- **日期**：2026-11-25　**状态**：已达成（S3-C pass，2026-11-26）　**前置**：ADR-039
- **背景**：
  - ADR-039 第 1 步重评 `s3_eval_500k_reval.json`：DET 14.43s（原 18.34）、SMP 24.16s（原 31.77）、混合 19.30s，`s3c_pass=false`；流程健康（0 重连、`nonfinite_obs_fields=0`、`max_step_gap=1.027s`）。
  - **归因修正**：这不是"fallback 修复失败"。`ckpt_501341` 在 wrapper v1（roll-only 恒 `move=3`）下训练；重评用 v2（朝中心 + 墙感知）属于 **OOD**，SMP 下降是语义迁移代价，不能当作 v2 质量判据。
  - DET 主因已由离线回放坐实：argmax 锁死方向动作（`move=7`；或 `move=6 + roll`），fallback 仅在 `roll=1 && move=0` 介入，管不到。v1 评价与 v2 评价必须分开存证，不能直比。

- **决定**：
  1. **wrapper 语义固定 v2**：`train_ppo.py` / `eval_ppo.py` 均使用 `TelemetryWrapper(DemoAActionWrapper(EtgGymEnv))` 的 v2 fallback。所有新 eval JSON 写 `"wrapper_semantics": "v2"`；历史 `s3_eval_500k.json` / 旧录制标 `wrapper_semantics: "v1"`，**不与 v2 直接比较**。
  2. **`ent_coef` 0.01 → 0.003**：从 `ckpt_501341.zip` 续训，`reset_num_timesteps=False`；先固定跑 500k，若 DET 仍明显低于 SMP 再退火至 0.001（需新 ADR）。每次 eval 记录 `det_move_entropy` / `smp_move_entropy`。
  3. **续训规模与评估节奏**：目标 1M–2M steps；每 50k 存 checkpoint + 跑 5 det + 5 smp 评估并带 `--record`；1M / 2M 各跑一次完整 20 局（10 det + 10 smp）。
  4. **S3-C 通过口径沿用 ADR-039**：`sampled_mean>=45 AND det_mean>=30 AND det/smp>=0.75 AND 20 局全完成 AND 0 重连 AND nonfinite_obs_fields==0`；不再用混合均值判 pass。
  5. **停止规则**：
     - 连续 2 次 50k eval 中 DET 与 SMP **都下降** → 停，检查是否"降熵把 move=7 锁更死"；
     - 若 DET 继续坍缩而 SMP 不升 → 进入 Step 3（墙距 obs / action mask），**不再盲目降 ent_coef**。
  6. **不改**：C# DLL、obs schema、payload schema、P2 控制台。

- **理由**：回退 v1 会保留"靠墙向右滚"的错误习惯，未来合并 v2 仍要再迁移一次（两次代价）；单独加 `--record` 重跑 20 局不改变决策，只在下次训练评估开启；v1/v2 语义版本化是跨 checkpoint 比较的前提，防止把 OOD 迁移误判为修复失败。

- **后果**：
  - 改 `scripts/train_ppo.py`（`--ent-coef` CLI + eval JSON `wrapper_semantics`）、`scripts/eval_ppo.py`（`--record` + `wrapper_semantics`）、`docs/20-tasks/S3-C-recovery.md`（OOD 标注）、旧证据 JSON 加 `wrapper_semantics: "v1"`。
  - 训练产出的 quick/full eval、100k/500k summary 全部带 `wrapper_semantics: "v2"`。
  - 不改 wrapper 逻辑本身、不改 ADR-039 的 S3-C 性能门槛。

- **否决的替代**：回退 v1 再纯降熵（两次迁移，保留已知 bug）；单独重跑 20 局只加录制（不改变决策，浪费等待）；把 OOD 结果判为 fallback 失败（错误归因）。

- **结果（2026-11-26）**：从 `ckpt_501341` 续训到 `end_step=1501789`，`ent_coef=0.003`；`s3b_train_summary.json pass=true`、`interrupted=false`、0 重连、0 NaN。两次完整 20 局均 `s3c_pass=true`：
  - 增量 500k：`s3_eval_v2_1003101.json` — DET 60.000s / SMP 59.657s / ratio 1.0057
  - 最终 1M：`s3_eval_v2_1501789.json` — DET 53.524s / SMP 59.953s / ratio 0.8928
  - 结论：无需退火 0.001，无需 Step 3（墙距 obs / action mask）。


---

## ADR-041 ADR-012 偏离：Demo A 不实现规则 bot，以随机 + PPO 两组对照收尾

- **日期**：2026-11-30　**状态**：已批准（用户在 Demo A 收尾二选一中选择「记录偏离」）　**前置**：ADR-012
- **背景**：ADR-012（2026-11-08）要求「先有随机/规则基线，再上 PPO」，后果条款写「Demo 报告必须包含随机/规则/PPO 三组数据」。实际执行中随机基线已完成（`artifacts/s2_baseline_random.json`，15Hz/2D 口径 17.397s），但规则 bot（瞄最近敌人/靠近就翻滚）从未实现。S3-C 已通过，`ckpt_1501789` 最终 20 局 DET 53.524s / SMP 59.953s。
- **决定**：Demo A 阶段**不实现规则 bot**；对照表用「随机基线 vs PPO」两组，规则 bot 一栏标注 ADR-041 偏离。ADR-012 的「三组对照」要求在 Demo A 范围内正式偏离并关闭。
- **理由**：
  1. ADR-012 的目的是「没有基线时无法判断训练不涨是算法还是环境问题」。该目的已由随机基线（17.397s）+ PPO（53.5s）的 3 倍差距达成，环境健康的判据已满足。
  2. Demo A 范围是纯躲避单房间，规则 bot 属额外基线而非核心产物；S3-C 通过后新增基线不改变任何验收结论。
  3. 规则 bot 若要补，需要新脚本 + 实机 10 局 + 与 15Hz/2D 动作空间对齐，成本与 S3 收尾不相称，且会引入新的调试面。
- **后果**：
  - `docs/30-reports/S3-report.md` §3.1 对照表保留规则 bot 行但标注「未实现，见 ADR-041」；§5 限制条款改为指向本 ADR。
  - `docs/00-status/STATE.md` 对照表写随机 / PPO 两组，规则 bot 记偏离。
  - ADR-012 状态从「已采纳（计划）」改为「部分执行——规则 bot 由 ADR-041 偏离」，不删改原文。
- **否决的替代**：现在实现规则 bot 并实机跑 10 局（成本与收益不匹配，ADR-012 目的已达成）；直接删掉规则 bot 一栏不留痕（违反证据纪律）。

---

## ADR-042 S3-C 暂定训练失败：卡门 reward hacking，暂停训练先补插件

- **日期**：2026-11-30　**状态**：已采纳（用户决定）
- **背景**：
  - 旧 S3-C 53.5/59.9 来自随机房间 `(118,132)`，无存档、无 run seed，不可复现；固定 seed `(11,84)` 的门在下方，训练房间门在左边，两者布局不同。
  - 固定 seed 房间 5 局快评 41.8/55.4 看似过门槛，但用户确认存活方式是**卡门/躲在门后让子弹打不到**，属于 reward hacking。
  - 用户没有当时训练 run 的存档，无法精确复现 `(118,132)`。
- **决定**：
  1. **S3-C 暂定为训练失败**；旧 53.5/59.9 与 41.8/55.4 均不作为 Demo A 通过证据。
  2. **暂停训练与评估**，不再跑 5/20 局；先把 P3/P4 控制台插件补完。
  3. 插件完成后写 `docs/30-reports/S3-failure.md`，重新设计奖励/环境/评估，再重训。
  4. 不加硬房间守卫；后续 eval 用 `room_base` + `scope=fixed_room/ood` 软标记。
- **理由**：卡门说明“存活时间”被环境漏洞污染；继续用同一奖励/房间评估只会反复得到假阳性；先补观测/控制台插件，能让下一次训练和诊断更可靠。
- **后果**：
  - `STATE.md` / `NEXT.md` / `S3-report.md` / `S3-C-reproduce.md` 改为失败/暂停口径；
  - 旧 PPO 数字保留为历史负结果；
  - 不修改 C#/obs/payload，直到新修复方案定稿。
- **否决的替代**：
  - 接受 5 局/旧 20 局为 pass（用户明确否决：卡门）；
  - 找门在左边的 seed 强行复现（不是同一房间，且不可靠）；
  - 现在就改奖励/环境继续训（插件未补完，诊断能力不足）。

---

## ADR-043 Arena 必须封门：相邻房间门未关导致模型逃逸

- **日期**：2026-11-30　**状态**：已采纳（用户要求记录）　**前置**：ADR-042
- **背景**：
  - 用户观察：初始房间到下一个房间的门不是关闭的，模型可以直接跑到下一个房间，从而躲避当前房间的 3 个 Bullet Kin。
  - `ArenaController.Setup` 使用 `gm.Dungeon.data.Entrance` 作为 Arena 房间；只调用 `room.SetRoomActive(true)` / `room.PlayerEnter(player)`，**没有封门/关门**；`Plugin.cs` 只在诊断里读 `room.IsSealed`。
  - 当前评估只按 `survival_s` / `death_count` 计时，没有校验玩家是否一直在 Arena 房间；逃出房间也能拿存活时间。
- **决定**：
  1. **S3-C 仍为训练失败**；封门修复前，任何存活数字都不算通过。
  2. **环境侧优先**：进入 Arena 后封印/关闭相邻房间门；查 ILSpy 确认 `RoomHandler` 的封门 API，不猜。
  3. **兜底**：若封门 API 不可用，增加不可穿越边界，或把玩家限制在房间可视范围。
  4. **逃逸终止**：每步比较 `player.CurrentRoom` 与 Arena 房间；离开立即终止 episode，标 `room_escape=true`、`room_escape_count++`，不给存活奖励。
  5. **评估**：eval JSON 必须带 `room_base`、`room_escape_count`、`outside_room_ratio`、`door_camping_ratio`；任何 `room_escape_count>0` 的局判 invalid。
  6. **不是 eval 硬房间守卫**：`room_base`/`scope` 仍是软标记；封门只针对训练 Arena 的环境完整性，不阻止未来 OOD 评估。
- **理由**：门未关会让“存活时间”脱离“在房间内躲避”的任务定义；不封门就重训，会把逃逸行为当成正确策略，和卡门一样产生假阳性。
- **后果**：
  - 新增 `docs/30-reports/S3-failure.md` 记录两个漏洞；
  - `STATE.md` / `NEXT.md` / `S3-report.md` / `S3-C-reproduce.md` 同步“卡门 + 门未关”口径；
  - 不改代码，直到 P3/P4 插件补完、修复方案定稿。
- **否决的替代**：
  - 把“跑出房间”当 demo 限制忽略（否决：直接破坏任务定义）；
  - 只在评估侧过滤、不改环境（否决：训练仍会学逃逸）；
  - 加全局硬房间守卫阻止所有 OOD（否决：用户明确要保留泛化实验）。

---

## ADR-044 后续启动改为固定 runtime 战斗房间（替代 1-1 Entrance）

- **日期**：2026-11-30　**状态**：已采纳（用户方向；实现待 P3/P4 后）　**前置**：ADR-042/043
- **背景**：
  - 用户实测：1-1 是初始房间，必然有门可开启；模型可以卡门或跑到下一个房间，存活时间不可信。
  - 固定 seed 只固定整层布局，`Dungeon.data.Entrance` 仍是带门入口房；封门只能补漏洞，不能消除门框/外部房间影响。
  - 源码确认：`Dungeon.AddRuntimeRoom(PrototypeDungeonRoom)` 可在楼层生成后追加固定房间；房间几何由传入的 prototype 决定，不依赖 seed。
  - 资产扫描：没有现成的“小尺寸 + 完整边框 + 无内部障碍 + 无道具/事件”房间；`BossDoorMimicRoom01` 是 46×33 边框空房但有 1 个敌人对象/2 个事件，只能作 fallback。
- **决定**：
  1. **P4 启停/回放是最后一个插件任务**；P4 完成后不再加控制台功能。
  2. **固定房间优先**：运行时构造 20×20 `PrototypeDungeonRoom`（外圈墙、内部全地板、无 exit/门/pits/道具/事件），用 `Dungeon.AddRuntimeRoom` 追加。
  3. 选完角色后沿用 F4/固定 seed 加载基础 Dungeon 场景，然后传送玩家到 `_fixedArenaRoom` 并生成 3 个 Bullet Kin。
  4. `ArenaController.Setup`/`SoftReset` 改用 `_fixedArenaRoom`，不再用 `data.Entrance`；每步校验 `player.CurrentRoom`。
  5. 固定角色继续走正常选人流程（Pilot），不运行时换角色（ADR-014）。
  6. P3 难度面板照常做；顺序为 P3 → P4 → 固定房间。
- **理由**：从环境上消除门和道具，比奖励惩罚/评估过滤更可靠；固定房间几何不依赖 seed，训练/评估可复现；不需要 Unity 资产编辑或新 flow。
- **后果**：
  - 新增 `docs/20-tasks/S3-fixed-arena.md`；`NEXT.md` 任务顺序改为 P3 → P4 → 固定房间 → S3 重训；
  - `S3-failure.md` 的 §3.0 改为固定房间，封门降为 fallback；
  - 实现前不改 C#；P4 完成后按任务文档落代码。
- **否决的替代**：
  - 只对 1-1 `Entrance` 调 `SealRoom`（否决：仍有门框/外部房间，不能消除卡门/逃逸的根因）；
  - 直接找现成空房资产（否决：扫描后没有满足条件的房间）；
  - 自定义 Unity scene/flow 资产（否决：需要编辑器资产管线，成本高）；
  - 加全局硬房间守卫（否决：用户要保留泛化实验；固定房间只针对训练环境）。

---

## ADR-045 P3 难度面板：additive policy 遥测 + 控制台侧危险度

- **日期**：2026-11-30　**状态**：已采纳（用户批准实现范围；要求编号避开已被占用的 ADR-044）　**前置**：ADR-032 / ADR-042 / ADR-043 / ADR-044
- **背景**：
  - NEXT 任务 1 是 P3 难度面板；上一次方案误用 ADR-044，与用户已落盘的「固定 runtime 战斗房间」冲突，本 ADR 改用 ADR-045，**不覆盖 ADR-044**。
  - 之前验收写成「三条指标」但实际列了 5 项，容易口径漂移，本 ADR 直接拆成 5 条清单。
  - 范围只含 P3；P4、S3 重训、固定房间实现均不启动；不碰 C# / obs schema / reward / 封门。
- **决定**：
  1. **Policy payload 只做 additive**：`schema` 保持 `etggym.step.v1`，不升 v2。新增可选 `policy` 对象：
     ```json
     "policy": {
       "valid": true,
       "entropy": 0.42,
       "value": 1.83,
       "move_probs": [/* 9 个 */],
       "roll_probs": [/* 2 个 */]
     }
     ```
     `receiver.validate` 只校验必需 key，额外字段不报错；旧 payload 无 `policy` 必须照常通过，控制台显示 `--`。
  2. **零成本条件**：只有 `telemetry.enabled` 且 probe 已 `attach(model)` 才计算。`--no-udp` 或控制台未连接时**完全跳过** `model.policy.forward()`。控制台在线由本地 UDP 心跳判定（控制台定时向 8768 发 `P3PING`，probe 超过 2s 未收到心跳即视为未连接）；probe 不进入 C# / obs schema / reward。
  3. **probe 语义**：每 10 个决策步一次（15Hz ≈1.5Hz，落在 1–5Hz）；统一对 **step 后的当前 obs**（`TelemetryWrapper.step()` 拿到 `env.step()` 返回的 obs）计算；`torch.no_grad()`；所有输出做 NaN/Inf 兜底，失败时写 `policy.valid=false`，不抛错、不影响训练。
  4. **danger 公式（0–100）**：在控制台侧由精简 payload 计算，不改 obs schema，玩家半径固定 0.5m。
     - `d_eff = max(0, 最近子弹中心距 - 0.5)`
     - `n_near = clamp(1 - d_eff / 4.0, 0, 1)`
     - `n_count = clamp(2m 内子弹数 / 10, 0, 1)`
     - `closing = v_bullet · (player - bullet) / d`，`tti = d_eff / closing`（closing<=0 视为 inf）；`n_tti = clamp(1 - min(tti) / 1.5, 0, 1)`
     - `n_hp = clamp(1 - hp / max_hp, 0, 1)`
     - `danger = round(100 * (0.4*n_near + 0.3*n_count + 0.2*n_hp + 0.1*n_tti), 1)`
     - smoke 阈值：近弹夹具（0.5m、3 弹在 2m 内、HP=1/3、closing>0）`danger>=70`；远弹夹具（8m、0 弹在 2m、满血）`danger<=20`；`near - far >= 30`。
  5. **性能口径**：2000 步离线基准，probe 每 10 步一次；baseline 是**无 probe 的同一循环**（不是空循环）；GPU 计时前后 `torch.cuda.synchronize()`；warmup 后跑 3 次取中位数，输出 `overhead_pct`；`<5%` 才 pass。
  6. **p3_smoke 不碰游戏**：不启动游戏、不跑训练/评估；可加载 `artifacts/ppo/ckpt_1501789.zip` 做纯离线 forward；验证 1–5Hz、danger near/far、旧 payload、无 probe payload、probe 开销；输出 `artifacts/p3_smoke.json`，`pass=true` 才算完成。
- **验收（5 条清单）**：
  1. 危险度、策略不确定度、V(s)、move/roll 动作分布在控制台 1–5Hz 更新（probe 每 10 决策步 ≈1.5Hz）。
  2. danger 近弹 `>=70`、远弹 `<=20`、`near-far >=30`。
  3. 旧 payload（无 `policy`）与 `--no-udp` 照常工作；`receiver.validate` 不因额外字段报错；`policy` 缺失时面板显示 `--`。
  4. 2000 步离线基准 `overhead_pct < 5%`（同一循环 baseline、warmup 后 3 次中位数、GPU 同步）。
  5. `scripts/p3_smoke.py` 输出 `artifacts/p3_smoke.json` 且 `pass=true`；全过程不启动游戏、不训练、不评估。
- **后果**：
  - 新增 `python/etg_gym/policy_probe.py`、`scripts/p3_smoke.py`；修改 `telemetry.py` / `wrappers.py` / `train_ppo.py` / `console/app.py` / `console/ui.py` / `scripts/console.py`（心跳）；新增 UDP 8768 心跳（只收控制台在线状态，不传观测）。
  - `STATE.md` / `NEXT.md` / `SESSION_LOG.md` / `GLOSSARY.md` / `README.md` / `S2.5-console.md` 的 P3 勾选与口径同步由用户负责（用户明确只负责 review、验收口径和文档一致性）。
  - 不改 C#、obs schema、payload schema 版本、reward、封门；不改 ADR-044 及其任务文档。
- **否决的替代**：
  - 把 `schema` 升到 v2（旧控制台会全部判 bad，破坏 P2 冻结口径）；
  - 把 probe 放进 C# 或 obs schema（违反 ADR-032，且旧 ckpt 不兼容）；
  - 在 `TelemetryWrapper.step()` 每步都跑 policy forward（开销不可控，违反 <5%）；
  - 依赖 UDP `sendto` 成功当作「控制台在线」（UDP 无连接语义，无法判定）；
  - 现在做 P4、固定房间或 S3 重训（用户明确只做 P3）。

## ADR-046 P3 面板升级：时间序列曲线卡片（TensorBoard 风格）

- **日期**：2026-11-30　**状态**：已采纳（用户提供 TensorBoard 卡片风格参考图，明确「我想要这样的风格」）　**前置**：ADR-045 / ADR-032
- **背景**：
  - 1 局实机 eval 后用户反馈：P3 面板的瞬时柱状图与「探针」文字重叠、只在翻滚瞬间可见、读不出趋势。
  - 诊断两个独立根因：(1) `ConsoleState._sync_hp` 每帧把缺失的 `policy` 写成 None，而 probe 每 10 步才发一次，导致面板在「有分布 / `--`」间逐帧闪烁；(2) `_probs` 按值数量均分面板宽度，roll 两值每柱 303px，柱高上限 14px、零概率柱不可见。
  - 用户给出 TensorBoard 风格参考图（深色卡片 + 彩色标题 + 网格 + 半透明填充曲线 + 彩色 y 轴刻度 + 圆角 x 轴刻度），要求按此风格实现。
- **决定**：
  1. **视觉风格（锁定参考图口径）**：保持 1280×720、左侧点阵地图不动；右侧面板下半区放 2×2 曲线卡片：
     - Danger（珊瑚 `#e6785c`，固定纵轴 0–100）、不确定度 H(N)（青 `#78d0e0`，0–1）、V(s)（琥珀 `#e8bc6c`，自动量程并标注 min/max）、动作分布热力图（青，时间 × 9 方向，颜色深浅 = 概率）。
     - 每张卡片：圆角深色底、左上彩色标题、右上当前值、 faint 网格线、半透明填充曲线、左侧带色 y 刻度标签、底部圆角 x 刻度。纯 Pygame，不引入新依赖。
  2. **历史缓冲（控制台侧）**：`ConsoleState` 新增有界时间序列，按 payload 的 `t` 滑动 60s 窗口；`danger` 每 step 采样（15Hz），`entropy`/`value`/`move_probs` 仅在带 `policy` 的帧采样（≈1.5Hz），各按自身时间戳入列，不重采样对齐；每局 reset 清空，不跨局累积。
  3. **修闪烁（口径收紧）**：同局内 `policy` 字段缺失时 latch 上一有效值；只有「本局从未收到过 policy」才显示 `--`。ADR-045 验收 3 的「policy 缺失时面板显示 `--`」据此精确为「本局从未收到 policy 时显示 `--`」，ADR-045 原文不改。
  4. **布局约束**：`_probs` 横条随图表替换移除，不再与「探针」文字抢位；P2 既有 11 行指标、地图、日志带不变。
- **验收（5 条）**：
  1. 喂 30 帧序列：danger 历史 30 点、policy 历史 3 点（每 10 帧一次），60s 时间窗滚动正确。
  2. latch：policy 缺失帧不闪 `--`；全新 episode 无 policy 仍显示 `--`。
  3. reset 后历史清空，不串局。
  4. headless 渲染 2×2 卡片无异常、元素不重叠（布局常量断言 + 渲染检查）。
  5. `p3_smoke.py` 保留原 18 项全绿 + 新增检查通过，输出 `pass=true`；不启动游戏、不训练、不评估。
- **后果**：
  - 新增 `python/console/charts.py`；修改 `console/app.py`（历史缓冲 + latch）、`console/ui.py`（2×2 卡片布局）、`scripts/p3_smoke.py`（新增检查）。
  - 不改 C#、obs schema、payload schema 版本、`etggym.step.v1`、probe 频率/开销口径、reward、封门；不做 P4、固定房间、S3 重训。
  - `STATE.md` / `NEXT.md` / `SESSION_LOG.md` / `GLOSSARY.md` / `README.md` / `S2.5-console.md` 的 P3 口径同步仍由用户负责。
- **否决的替代**：
  - 把历史累积放进 C# 或 payload（违反 ADR-032，改 schema）；
  - 新增第二窗口或改窗口尺寸（破坏 P2 冻结的 1280×720 口径）；
  - 把 danger/policy 重采样到同一时间轴（抹掉 15Hz vs 1.5Hz 的真实采样差异）；
  - 用 matplotlib / 浏览器内嵌图（新依赖 + 进程边界，违反只读单窗口约束）。

## ADR-047 P3 面板窗口放大 + 三栏布局（左地图 / 中数据 / 右图）

- **日期**：2026-11-30　**状态**：已采纳（用户两次纠正后定稿：先否掉 1280×720 的拥挤卡片，再否掉「竖排四图」，明确「像参考图一样，数据在中间，图在右侧」）　**前置**：ADR-046 / ADR-045
- **背景**：
  - ADR-046 的 2×2 卡片在实际运行中每张仅 347×78，四张挤在右下角，曲线幅度与刻度读不清。
  - 用户给出 RL Baselines3 Zoo 的 PPO 监控面板参考图：**左侧数据列 + 右侧多张曲线图**的分区风格。
  - 中间方案（1600×900 + 右侧竖排四张细条）被用户否决：「不是这样……数据在中间，图在右侧」。据此改为三栏布局。
- **决定**：
  1. **窗口尺寸**：`ui.WIDTH/HEIGHT` 从 1280×720 改为 **1600×900**；仍单窗口、只读、纯 Pygame，不开第二窗口。这是对 ADR-046「保持 1280×720」边界的**明确覆盖**，仅此一项尺寸口径变更；其余冻结项（P2 地图 512×512、UDP 8767 只读、11 行状态语义、日志带）不变。
  2. **三栏布局**（参考图分区）：
     - **左栏**：地图 `MAP_RECT=(20,60,512,512)` 与图例不动（P2 冻结）。
     - **中栏（数据）**：`DATA_LEFT=548`、`DATA_WIDTH≈336`，从标题下方起排 11 行状态（局数/步数/奖励/存活/生命/受伤/死亡/敌人/子弹/序列缺口/包/秒），下方分隔线后列 4 行策略当前值（危险度/不确定度/V(s)/移动分布）。全部数值集中中间列，不散落在图表区。
     - **右栏（图）**：`CHARTS_LEFT=896`、`CHARTS_WIDTH=1600-896-20=684`，**2×2 四张大卡**（不再是竖排细条）：Danger（珊瑚，0–100）、不确定度（青，0–1）、V(s)（琥珀，自动量程）、移动分布热力图（青，时间×9 方向）。卡约 `(684-10)/2≈337` 宽、`(LOG_TOP-60-10)/2≈385` 高，较 ADR-046 的 347×78 纵向放大约 5 倍。
     - 底部日志带横贯整窗，`LOG_TOP≈846`。
  3. **卡片绘制**：`charts.py` 的 `draw_line_card`/`draw_heatmap_card` 接口不变；曲线、刻度、网格、热图语义与 ADR-046 一致。
- **验收（4 条）**：
  1. `ui.WIDTH==1600` 且 `HEIGHT==900`；三栏不重叠（`MAP_RECT` 右 < `DATA_LEFT` < `CHARTS_LEFT`）；右栏四卡 2×2，同行两卡 x 不同、同列两卡 y 不同，四卡互不重叠且都在窗口内、末行底 < 日志带顶。
  2. headless 渲染（喂真实录制帧）三栏均在窗口内、数值集中中栏、四卡标题/刻度可读、曲线与热图有真实数据。
  3. `p3_smoke.py` 保留原 26 项全绿 + 新增布局断言通过，`pass=true`；`p2_smoke.py` 10/10 不回归（P2 数据语义不变）。
  4. 不启动游戏、不训练、不评估、不碰 C# / obs schema / payload schema / reward / 封门；不做 P4、固定房间、S3 重训。
- **后果**：
  - 修改 `python/console/ui.py`（尺寸与三栏布局）、`scripts/p3_smoke.py`（新增布局断言）。`charts.py` 接口不变、`app.py` 历史缓冲/latch/采样率口径不变。
  - 控制台进程需重启后新布局才生效；旧 1280×720 / 竖排版截图为历史证据，不作新口径。
  - 文档同步（`STATE.md` / `NEXT.md` / `SESSION_LOG.md` / `GLOSSARY.md` / `README.md` / `S2.5-console.md`）仍由用户负责。
- **否决的替代**：
  - 右侧竖排四张细条（用户实看预览后明确否决）；
  - 1920×1080 + 2×2 大卡（占屏过大，用户选 1600×900）；
  - 新增第二窗口或 matplotlib / 浏览器（违反单窗口只读约束）；
  - 缩小左侧地图给图表让位（P2 冻结的 512×512 地图口径不变）。

## ADR-048 移动分布改为 3×3 方向盘（罗盘）

- **日期**：2026-12-01　**状态**：已采纳（用户看 ADR-047 面板后反馈「移动分布这一栏看不懂」，在三个方案中选「换成 3×3 方向盘」）　**前置**：ADR-047 / ADR-046 / ADR-045
- **背景**：
  - 当前 `draw_heatmap_card` 是「时间 × 9 方向」热力图：纵轴 9 行无方向标签、颜色深浅无图例、看不出当前策略在往哪走，用户明确表示看不懂。
  - 三个候选（热力图加标注 / 3×3 方向盘 / 两者都要）中用户选定方向盘：一眼看懂当前策略，接受失去历史趋势。
- **决定**：
  1. **第 4 张卡由时间热力图改为 3×3 方向盘**：`charts.py` 新增 `draw_compass_card(surface, rect, probs, ...)`，在卡片矩形内画 3×3 九宫格罗盘：
     - 位置映射（`DIR8_VECTORS`，y 正向上，ADR-039 冻结）：
       ```
       ┌─────┬─────┬─────┐
       │ ↖ 8 │ ↑ 1 │ ↗ 2 │
       │← 7  │ 停0 │ → 3 │
       │ ↙ 6 │ ↓ 5 │ ↘ 4 │
       └─────┴─────┴─────┘
       ```
     - 每格显示方向箭头 + 该方向概率（百分比，如 `→ 97%`）；底色深浅 = 概率（青色 ramp，与 ADR-046 `MOVE_HEAT` 一致），主色高亮当前最大概率格。
     - 无 `policy` 时九格显示 `--`，不报错（沿用 ADR-045/046 latch 口径）。
  2. **数据不变**：仍取 `policy.move_probs[0..8]`（0=停、1..8=Dir8），不重采样、不改 probe 频率/schema、不写回 payload；不再使用 `history.move_probs` 时间列（列保留在 app 中但 UI 不画，避免改 ADR-046 缓冲口径）。
  3. **UI 接线**：`ui.py` 第 4 张卡从 `draw_heatmap_card` 改为 `draw_compass_card`，传入 `snap["policy"]["move_probs"]`（非历史序列）；其余三张曲线卡、三栏布局、1600×900 不变。
- **验收（4 条）**：
  1. 九宫格方向映射与 `DIR8_VECTORS` 一致（6 个对角/轴向箭头 + 停），当前最大概率格被高亮且箭头与 index 对应。
  2. 概率显示与 `move_probs` 数值一致（百分比四舍五入），无 policy 时九格显示 `--`。
  3. `p3_smoke.py` 保留原 29 项全绿 + 新增方向盘检查（方向映射/高亮/概率文本/无数据兜底）通过，`pass=true`；`p2_smoke.py` 10/10、`unittest` 10/10 不回归。
  4. 不启动游戏、不训练、不评估、不碰 C# / obs schema / payload schema / reward / 封门；不做 P4、固定房间、S3 重训。
- **后果**：
  - 修改 `python/console/charts.py`（新增 `draw_compass_card`）、`python/console/ui.py`（第 4 卡接线）、`scripts/p3_smoke.py`（新增检查）。`app.py` 数据缓冲不变。
  - 失去移动分布的时间趋势（用户明确接受）；其余三张时间曲线卡不变。
  - 文档同步由用户负责。
- **否决的替代**：
  - 保留热力图仅加方向标签/色阶图例（用户未选）；
  - 方向盘 + 热力图上下叠放（用户未选；卡片内空间不足）；
  - 把方向概率塞进中间数据列（会破坏 ADR-047 三栏数据/图分区）。

## ADR-049 P4 启停 + 回放：隔离作用域的安全实现

- **日期**：2026-12-06　**状态**：已采纳（用户有条件批准；评审提出的 7 点风险全部并入本 ADR）　**前置**：ADR-045~048 / NEXT 任务 1
- **背景**：
  - P4 草案（控制台 Start/Stop、模型选择、JSONL 回放）方向获批，但用户指出 7 处必须先钉死的风险：全局 stop.flag 会停错外部进程或残留导致下次秒停；只看 UDP 8767 会把 1 局 eval（含 P3 policy）误标为 `train: external`；回放路径漏了 `artifacts/ppo/sessions/`；`ConsoleState` 的 `last_policy`/trail/history/seq 会在回放时串局；SB3 callback 提前结束 learn 后现有循环仍会跑 quick eval；smoke 若启动真实训练会污染证据；模型选择未定义用途，可能把范围膨胀到 `PPO.load`。
  - 另发现实现与 ADR-047 不一致：`ConsoleApp.run()` 硬编码 `pygame.display.set_mode((1280, 720))`，而 `ui.WIDTH/HEIGHT=1600×900`；`p3_smoke` 只断言 `ui` 常量，没测真实窗口。此项先修复，不属于口径变更。
- **决定**：
  1. **窗口尺寸前置修复**：`ConsoleApp.run()` 改为 `set_mode((ui.WIDTH, ui.HEIGHT))`，单一真源；p4_smoke 必须断言真实调用尺寸为 1600×900。
  2. **stop.flag 作用域隔离（最关键）**：
     - `scripts/train_ppo.py` 新增 `--stop-file`，**默认 None：外部 CLI 不检查任何 flag**。只有显式传入时才检查。
     - 控制台启动训练时显式传 `--stop-file artifacts/console/runs/<run_id>/stop.flag`；`run_id` 形如 `20261206_163000_<pid>`。
     - `TrainingProcess.start()` 先清理自己的 run 目录（确保无残留 flag）；`stop()` 写本 run 的 flag；确认进程退出后**由控制台删除该 flag**。
     - `train_stop.json` 记录 `run_id / pid / requested_at / ckpt / num_timesteps / reason`。
     - 两个训练实例各有独立 run 目录，互不干扰；外部 CLI 进程不被控制台 Stop 影响。
  3. **外部活动判定（不能只看 UDP）**：
     - 采用 additive `run_kind: train|eval|replay` 字段；`schema` 仍是 `etggym.step.v1`，**不改 C# / obs / payload 版本**。由 Python 入口在 `pack_step` 注入（默认 None 时不出现该字段，旧 payload 兼容）。
     - 控制台据此显示：`train: external`（run_kind=train 且非本控制台启动）、`eval: external`、`replay`。
     - 旧 payload 无 `run_kind` 或值未知时，只显示 `external live`，**不得写 `train: external`**。1 局 eval 绝不能被标成训练。
  4. **回放根目录与状态隔离**：
     - 支持两个根：`artifacts/sessions/` 与 `artifacts/ppo/sessions/`；复用 `SessionRecorder.list_sessions()/list_episodes()`，允许 `--session-root` 覆盖。
     - 状态机写死：`on_enter_replay` → reset state + disable live receiver（停止 drain 8767）；`on_seek/reset` → clear trail / last_policy / history / seq；`on_exit` → reset state + re-enable live。
     - replay 模式覆盖 `status()` 与 `age()`：用回放虚拟时钟，不按旧的 `sent_at` 算 stale；回放不启动游戏、不连 TCP 8765。
  5. **StopFlagCallback 语义**：
     - `_on_step()` 检测到 flag 返回 False，提前结束当前 `learn()`；现有 chunk 循环在 `learn()` 返回后若 `stop_requested` 则**跳过 quick eval**，用实际 `model.num_timesteps` 命名 ckpt 保存，写 `train_stop.json`，`break` 退出循环。
     - 写 `train_stop.json` 后由控制台清理该 run 的 stop flag；30s 内未退出才强杀**本控制台启动的 PID**，不杀外部进程。
     - 无 flag 时开销为每 64 步一次文件存在性检查；不改训练算法 / reward / env / obs / ckpt 命名规则。
  6. **p4_smoke 不启动真实训练**：用 `python -c "import time; time.sleep(...)"` 作假子进程测 Popen / 日志 / stop.flag / 超时边界；用 fake model / fake `learn()` 测 callback；只测 `train_ppo.py --help` 或命令构造。明确不启动游戏、不连 8765、不跑 eval、不产生训练证据。
  7. **模型选择第一版只显示/选择标签**：扫描 `artifacts/ppo/ckpt_*.zip`，数字步数优先排序，`ckpt_interrupt.zip` 等非数字名排末尾并标注 `non-step`；选中后只更新显示标签并作为 Start 的 `--resume` 路径，**不 `PPO.load`、不 attach probe**，避免范围膨胀到 device / 模型加载。
  8. **交互与布局默认**（用户未指定，按建议；编码前可改）：键盘为主——↑↓ 选模型/会话、Enter 启停、Space 暂停/继续、←→ 跳转 5s、Esc 退出回放；控制条放 1600×900 底部日志带上方，不覆盖三栏 / 地图 / 图表。
- **验收（14 条）**：
  1. 外部 CLI 训练不会被控制台 stop.flag 影响（默认 `--stop-file=None`）。
  2. 上一次 Stop 的残留 flag 不会让下一次启动立即停。
  3. 两个训练实例互不干扰（独立 run 目录）。
  4. 1 局 eval 不会被误标 `train: external`（run_kind=eval）。
  5. 旧 payload 无 `run_kind` 时显示 `external live`，不写 train。
  6. 回放支持 `artifacts/sessions/` + `artifacts/ppo/sessions/` 两个根。
  7. 回放进入 / seek / 退出均清空 state，不沿用 live policy，期间不收 8767；回放状态不按真实时间算 stale。
  8. Stop 后跳过 quick eval；ckpt 用实际 `num_timesteps`；`train_stop.json` 字段齐全；flag 被清理。
  9. 30s 超时只杀本控制台启动的 PID，外部进程存活。
  10. p4_smoke 用假进程，不启动真实训练 / 游戏 / eval，不连 8765。
  11. 模型选择只改标签与 `--resume` 路径，不 load 模型；非数字 ckpt 排序正确。
  12. 实际 `set_mode` 尺寸为 1600×900。
  13. `p2_smoke` 10/10、`p3_smoke` 31/31 不回归。
  14. 不碰 C# / obs schema / reward / 封门；不进 S3 训练或正式 eval、不做固定房间。
- **后果**：
  - 修改 `python/console/app.py`（尺寸修复、ReplayController、回放状态机）、`python/console/ui.py`（控制条）、`scripts/console.py`（参数）、`scripts/train_ppo.py`（`--stop-file` + callback + 跳 eval）；新增 `python/console/process.py`、`scripts/p4_smoke.py`。
  - telemetry 新增 additive `run_kind`，由 Python 入口注入，默认缺省不影响旧消费者。
  - 文档同步（STATE.md / NEXT.md / S2.5-console.md / RUNBOOK.md / SESSION_LOG.md）在编码完成并验收后处理。
- **否决的替代**：
  - 全局 `artifacts/console/stop.flag`（外部进程被误停、残留 flag 导致秒停、双实例互相干扰）；
  - 仅凭 UDP 8767 有数据判定 `train: external`（eval 误判）；
  - 不引入 `run_kind` 且仍写 `train: external`（误导）；
  - 只支持单一 `artifacts/sessions` 根（漏掉 `artifacts/ppo/sessions`）；
  - 回放复用 live state 不清空（串局、误用旧 policy）；
  - 控制台模型选择直接 `PPO.load`（范围膨胀）；
  - p4_smoke 启动真实 `train_ppo.py`（污染训练证据）。

---

## ADR-050 固定 runtime 战斗房间：canonical 启动与可复现验收

- **日期**：2026-12-17　**状态**：已采纳（用户逐点批准 5 项 + 补充 5 条硬约束）　**前置**：ADR-044（方向）/ S3-failure（卡门负结果）/ NEXT 任务 1
- **背景**：
  - 旧 S3 存活数字不可复现的根因是训练房间随基础楼层 seed 变化（`room_base` 漂移）+ 1-1 入口房带门可卡/可跑隔壁；固定 seed 只固定整层，不能固定 `Entrance` 房的门与外部房间。
  - ADR-044 已定方向：运行时构造 20×20 无门空房替代 `Entrance`；P3/P4 已完成，现进入实现。
  - 用户补充：若玩家已在随机 1-1 里再按 F4，不能把这次当成"固定房验收通过"，否则重蹈不可复现覆辙；fallback 房（46×33）不能冒充 20×20 通过。
- **决定（锁定项，实现不得偏离）**：
  1. **canonical 启动唯一路径**：Foyer 按 F4 → 设置固定 seed `20261108` → `DelayedLoadNextLevel` 加载 1-1 → 楼层生成完成后 `Dungeon.AddRuntimeRoom` 追加固定房。其他入口（已在 1-1、随机 seed、非 Foyer）**直接拒绝** `Setup`，并记日志 `fixed_arena_base_not_seeded`，该次不计入固定房验收。
  2. **中间态**：先加载 1-1 仅作基础场景，再追加固定房。`Entrance` 只作为场景载体，不再作为 Arena；进入固定房前清理 1-1 的门/敌/弹；固定房创建 + 传送完成前**不启动训练/TCP 计时**；玩家不得被留在 1-1。
  3. **房间几何**：20×20，名义中心 cell `(10,10)`；外圈 `CellType.WALL`、内部 18×18 `FLOOR`；`exits/pits/placedObjects/placedObjectPositions/additionalObjectLayers/eventTriggerAreas/roomEvents/paths/rectangularFeatures` 全部清空；`category=NORMAL`；关程序化装饰/灯光；每个 cell 初始化 `appearance` 防 `WriteRoomData` 空引用。
  4. **fallback 顺序（三级）**：① 20×20 runtime room（首选）→ ② `BossDoorMimicRoom01` 清理后追加（46×33）→ ③ `Entrance.SealRoom()`（临时兜底）。走 ②/③ 时日志必须写 `fixed_arena_fallback=<level>`；**fallback 房不能记为 "20×20 通过"，本任务判主方案失败**。
  5. **每步 CurrentRoom 校验**：每次观测检查 `player.CurrentRoom == _fixedArenaRoom`；不一致记 `arena_escape++`，该步/该局不能算有效存活。eval JSON 继续带 `room_base`/`room_name`/`scope=fixed_room`。
  6. **不碰边界**：不改 obs schema / reward / 存档 / `QuickRestart` / 运行时换角色；角色继续走正常选人流程（Pilot，ADR-014）；不加全局硬房间守卫。
  7. **短线实机 smoke（不叫 eval、不训练）**：30–60 秒只观察 `CurrentRoom` 恒定、敌人交战、玩家不能离开房间，用来让第 5 条校验非空转。**20 局 `room_escape_count` 正式 eval 放到 S3 重训阶段**，本任务不做。
- **验收（本任务只验这些）**：
  1. 20×20 房间生成；`connectedDoors=0`、`pits=0`、`placedObjects=0`、`roomEvents=0`。
  2. 玩家出生在名义中心 `(10,10)`，距四边 ≥5 格。
  3. 3 个 Bullet Kin 正常生成并交战；无道具/障碍。
  4. 重启游戏 3 次，每次 canonical F4 后 `room_base`/`dims`/玩家 local 一致可复现。
  5. 随机 1-1 里按 F4 被拒绝并记 `fixed_arena_base_not_seeded`，不记通过。
  6. 30–60s 短线 smoke：`arena_escape=0`、敌人交战、未离开房间。
  7. 不写存档 / 不用 `QuickRestart` / 不运行时换角色；fallback 未触发（若触发按第 4 条判失败）。
- **DLL 部署与编译协议（用户批准直接部署，按顺序）**：
  1. 先编译 Debug + Release，均 0 error 0 warning；
  2. 备份当前 `EtgGym.dll` 到 `artifacts/deploy_backup/<timestamp>/`；
  3. 确认游戏进程已关闭——若在运行且 DLL 被占用，**不强杀游戏**，先请用户关闭；
  4. 覆盖部署到 `<游戏>\BepInEx\plugins\EtgGym\EtgGym.dll`；
  5. 校验部署后 DLL 大小 + SHA256 与编译产物一致；
  6. 再启动游戏做实机验收（用户配合 F4 + 提供 `LogOutput.log` / 截图）。
- **后果**：
  - 修改 `game/EtgGym/Arena/ArenaController.cs`（新增 `_fixedArenaRoom` / `EnsureFixedArena` / `TeleportToFixedArena` / canonical 守卫 / `arena_escape` 校验 / fallback）、`game/EtgGym/Plugin.cs`（F4/启动接线）；可能需 `docs/10-design/game-api-notes.md` 补录 `AddRuntimeRoom` 等 API。
  - 每次会话 3 次重启 + 短线 smoke 由用户实机执行；本任务不碰 Python 训练/eval/控制台。
  - 文档同步（S3-fixed-arena.md / STATE / NEXT / RUNBOOK / SESSION_LOG）在实机通过后处理。
- **否决的替代**：
  - 在随机 1-1 里按 F4 也算通过（room_base 漂移，正是旧不可复现根因）；
  - fallback 房记为 20×20 通过（尺寸不符，掩盖主方案失败）；
  - 完全不加载 1-1、自建 scene/flow（需新 Unity 资产，成本高，用户明确放到后面）；
  - 训练/TCP 在固定房就绪前开始计时（会把 1-1 场景计入存活）；
  - 游戏运行中强杀进程覆盖 DLL（可能导致存档/进程异常）。

---

## ADR-051 S3 重训：固定房重做训练与评估（escape 进评估链）

- **日期**：2026-12-17
- **状态**：已采纳（用户就三项设计决策逐项拍板：C# additive 字段 / 从零 100k 分块 / 固定房 door_camping 标 N/A）　**前置**：ADR-050（固定房 ✅）/ ADR-042/043（卡门+逃逸负结果）/ `S3-failure.md` §3.3 / `NEXT.md`
- **背景**：
  - 固定房 ADR-050 已实机验收通过（20×20 无门、3 敌、3 次独立启动一致、TCP 45s `arena_escape=0`），环境漏洞从几何上消除，S3 重训解锁。
  - **关键缺口**：`S3-failure.md` §3.3 / `NEXT.md` 要求 20 局 eval 带 `room_escape_count=0`、`door_camping_ratio<10%`，但现有 `eval_ppo.py` / `train_ppo.py` 的 `s3c_pass` 判据只有 `smp>=45` / `det>=30` / `det/smp>=0.75` / 0 重连 / 0 NaN——escape 与 camping **从未进入 Python 评估链**。C# 侧 `arena_escape` 只写日志（1s 限流），按 ADR-050 明确不进 obs schema。
  - 若以此现状直接重训，20 局 eval 会在缺字段的情况下再次报“通过”，与旧 S3-C 卡门假阳性同构。必须先补数据通路再训。
- **决定（三项用户拍板 + 实施约束）**：
  1. **escape 数据通路 = C# additive 字段（最严谨）**：
     - 在 C# `BuildObservation` 的 `room` 对象里**新增可选字段**：`fixed`（bool，`ArenaController.IsFixedArenaReady`）、`escape_count`（int，`ArenaController.ArenaEscapeCount`）。房间基点 `base_x/base_y` 已在 obs 中（C# 第 1703–1704 行），**不重复新增**。schema 仍是 `"version":2`，**只加字段、不改既有字段语义/顺序**。
     - **关键语义**：`_arenaEscapeCount` 是**会话级累计**（进入固定房 Setup 时归零，之后单调递增，不随 SoftReset 归零）。eval 期间只 Setup 一次，故取终值 `escape_count==0` 等价于“该次 eval 全程所有步都在固定房内”，判据更强。
     - Python `EtgGymEnv._info()` 从 `raw["room"]` 读出 `fixed` / `escape_count` 进 info（additive，不改 obs space 的 grid/scalars/rays 形状）；`evaluate_same_env` 取每局末 `escape_count` 终值记为 `room_escape_count`，写入 eval JSON 与 `s3c_pass`。
     - **旧 payload 兼容**：字段缺失时 info 里标记 `escape_source="unavailable"`，该局 **不得计入 pass**（不能拿旧 DLL 冒充通过）；新 DLL 全程 `escape_source="additive"`。
     - 不改 obs space / reward / 动作空间 / ckpt 命名；旧 ckpt 仍可加载（观察空间未变）。
  2. **训练规模 = 从零 100k 分块探路**：
     - 不用 `--resume` 旧 `ckpt_1501789`（旧策略学了卡门）；从零 seed `20261108` 起训。
     - `--timesteps 100000`、`--chunk-size 50000`，每块后 5 det+5 smp quick eval；到 100k 跑 20 局正式 eval，按 §「验收」判据决定是否续训到 500k。
     - 100k 之后是否续训、以哪个 ckpt 续、续多少，另行决策，不在本 ADR 自动批准。
  3. **door_camping_ratio = 固定房无门，标 N/A**：
     - 固定房 `connectedDoors=0`，几何上无门可卡；eval JSON 写 `door_camping_ratio=null` + `door_camping_basis="not_applicable_fixed_arena_no_doors"`。
     - `s3c_pass` **不含** camping 数值阈值；“是否贴墙低速”不实现（避免误伤正常贴墙躲避）。
  4. **阶段顺序（一次一个任务，先验收再推进）**：
     - 阶段 0：补 `S3-failure.md` 实机数据（纯文档，把状态改为“环境漏洞已修复、重训方案见 ADR-051”）。
     - 阶段 1：C# additive 字段 + Python info/eval 判据 + 离线 smoke（验证新字段解析、旧 payload 兜底、`s3c_pass` 因缺字段为 false）。
     - 阶段 2：编译 Debug/Release 0 错 0 警 → 备份当前 DLL → **确认游戏关闭**（不强杀）→ 部署 → 校验哈希；再做一次 canonical F4 确认 `fixed=true escape_count=0` 且 obs 无 NaN。
     - 阶段 3：从零 100k 训练 + 20 局正式 eval，落证据 JSON。
  5. **DLL 部署协议沿用 ADR-050 §「DLL 部署与编译协议」**：先编译、备份 `artifacts/deploy_backup/<timestamp>/`、确认游戏关闭再覆盖、校验大小+SHA256。当前游戏仍在运行（PID 11128），到阶段 2 时须先请用户关闭。
  6. **不碰的边界**：不改 obs space 形状 / reward / 存档 / `QuickRestart` / 运行时换角色 / 全局硬房间守卫；主方案必须 canonical F4，fallback 触发即失败。
- **理由**：
  - 用户要求“最严谨”的 escape 通路：脚本/日志推断会重蹈“存活时间脱离房间定义”的覆辙，C# 直接报当前房间状态最可信。
  - 从零 100k 分块是风险最低的开局：先证明 det/smp/escape 健康，再决定是否投入 500k；与既有 50k 块 + quick eval 流程一致。
  - 固定房无门，camping 阈值失去物理意义；保留字段并标 N/A 既满足 §3.3 的字段存在性，又不引入误判。
- **后果**：
  - 修改 `game/EtgGym/Plugin.cs`（additive room 字段）、`python/etg_gym/env.py`（info 读取）、`scripts/eval_ppo.py` + `scripts/train_ppo.py`（`s3c_pass` 加 escape 判据 + JSON 新字段）、新增离线 smoke 脚本。
  - 需重编译并重部署 `EtgGym.dll`；当前 DLL SHA256 `8898197B…D4B5303` 作为回滚点。
  - 旧 20 局、旧 ckpt 仍为历史负结果，不覆盖、不改写。
  - 文档同步：`S3-failure.md` / `STATE.md` / `NEXT.md` / `SESSION_LOG.md` / `RUNBOOK.md`。
- **验收（20 局正式 eval 的 pass 判据，缺一不可）**：
  1. `episode_count==20`、`deterministic_count==10`、`sampled_count==10`。
  2. `smp_mean_survival>=45s`、`det_mean_survival>=30s`、`det_smp_ratio>=0.75`。
  3. `room_escape_count==0`（20 局全部来自 additive 字段，`escape_source=="additive"`）。
  4. `door_camping_ratio=null` 且 `door_camping_basis=="not_applicable_fixed_arena_no_doors"`。
  5. `reconnects==0`、`nonfinite_obs_fields==0`。
  6. 房间为 canonical 固定房：`room_base=(263,6)`、`dims=(20,20)`；无 `fixed_arena_fallback` / `base_not_seeded` / `EnsureFixedArena FAILED`。
- **否决的替代**：
  - Python 侧用房间几何坐标推算越界（不证明 `CurrentRoom`，且要验证坐标换算，用户未选）；
  - 解析 BepInEx 日志的 `arena_escape`（1s 限流、escape=0 时无行，无法区分真 0 与未检查）；
  - 续用旧 `ckpt_1501789`（学了卡门）；
  - 从零直接训 500k / 1M（风险高，用户选 100k 探路）；
  - 实现贴墙低速 camping 检测（固定房无门、会误伤正常躲避，用户选 N/A）。

---

## ADR-052 启动快捷键：控制台 / 训练一键启动器（桌面快捷方式 + 全局热键）

- **日期**：2026-12-17
- **状态**：已采纳（用户就两项拍板：桌面快捷方式 + 全局热键 / 训练快捷键固化 ADR-051 从零 100k 参数）　**前置**：ADR-049（训练 stop-file 隔离）/ ADR-051（从零 100k 重训）
- **背景**：
  - 项目此前只有 `scripts/build_deploy.ps1` 与 `scripts/keep_etg_focus.ps1`，**没有任何启动器**；每次开控制台/训练都要手敲完整 `.venv\Scripts\python.exe scripts\...` 命令（见 RUNBOOK）。
  - 用户提出“训练启动和控制台启动整个快捷键”，经确认选择**桌面快捷方式 + 全局热键**，且训练快捷键**固化为 ADR-051 从零 100k 参数**（不是续训旧 ckpt）。
- **决定**：
  1. **启动器脚本（项目内，纳入 git）**：新增两个批处理包装脚本，全部用相对自身位置的路径，避免硬编码盘符漂移：
     - `scripts/launch_console.bat`：`<repo>\.venv\Scripts\python.exe <repo>\scripts\console.py %*`，工作目录切到 `<repo>`，标题标记 `[EtGym] console`。
     - `scripts/launch_train.bat`：同样 python + `scripts\train_ppo.py`，固定参数 `--timesteps 100000 --out artifacts\ppo_retrain --seed 20261108 --timescale 2 --record`，并透传 `%*` 便于临时追加（如 `--stop-file`）；标题标记 `[EtGym] train`。**输出用新根 `artifacts\ppo_retrain/`（ADR-051 阶段 3），不覆盖旧 `artifacts\ppo/` 证据**（阶段 3 开工前修正：初版误写 `artifacts\ppo`）。
     - **不写死 `--resume`**：ADR-051 明确从零起步、不用旧 ckpt；续训由用户在控制台或手动决定。
     - 使用 `%~dp0..` 推导仓库根，`pushd`/`popd` 切目录；`python` 用 `.venv`，失败时给出明确错误并 `pause`。
  2. **桌面快捷方式（用户桌面，不纳入 git）**：用 PowerShell `WScript.Shell.CreateShortcut` 生成两个 `.lnk`：
     - `C:\Users\zh180\Desktop\EtGym Console.lnk` → 指向 `launch_console.bat`，`HotKey = "Ctrl+Alt+C"`，图标可选。
     - `C:\Users\zh180\Desktop\EtGym Train.lnk` → 指向 `launch_train.bat`，`HotKey = "Ctrl+Alt+T"`。
     - 快捷方式名用**英文 ASCII**（避免 PowerShell 5.1 读脚本时的中文编码乱码）。
     - `WorkingDirectory` 设为 `<repo>`，`WindowStyle` 为正常窗口（训练需可见日志）。
     - 快捷方式是**用户桌面个人文件**，生成脚本留在项目内（见下），但 `.lnk` 本身不提交。
  3. **快捷方式生成脚本（项目内，纳入 git）**：`scripts/create_shortcuts.ps1`，幂等（重复运行覆盖同名 `.lnk`），参数可指定桌面路径，默认 `[Environment]::GetFolderPath('Desktop')`。只生成 `.lnk`，不改系统全局热键注册表、不开机自启。
  4. **安全边界（必须遵守）**：
     - 启动器只是**包装现有脚本**，不改 `train_ppo.py` / `console.py` 逻辑、不改 C#、不碰 DLL、不改 obs/reward/存档。
     - 训练快捷键（`Ctrl+Alt+T`）**仅启动训练子进程**；ADR-049 已保证手动 CLI 训练默认不带 `--stop-file`，不受控制台 Stop 影响——本启动器**不传 stop-file**，属“外部 CLI 训练”，与控制台互不抢占 8765。
     - **前置条件（写进脚本注释 + RUNBOOK）**：按训练快捷键前，须游戏已关闭旧连接、处于 canonical 固定房（Foyer→Pilot→F4）、且 ADR-051 阶段 2 实机验证（`fixed=true` / `escape_count=0` / obs 无 NaN）已通过。启动器**不自动检查**这些条件（避免把 Unity 运行时状态判断塞进 .bat），由使用人负责。
     - 全局热键仅 Windows 桌面级（`.lnk` 的 HotKey 字段）；游戏全屏占用时热键可能被游戏吞掉，这是已知限制，回退方式为双击桌面图标。
- **理由**：
  - 用户要“快捷键”，桌面 `.lnk` 的系统级 HotKey 是最贴近诉求、且无需常驻后台进程/注册表钩子的实现；断电重启后仍有效。
  - 启动器脚本纳入 git 保证可复现、可审计；生成的 `.lnk` 是个人化产物，留在本地桌面即可。
  - 训练快捷键固化“从零 100k”与 ADR-051 一致，避免误用旧 ckpt 重新引入卡门策略。
- **后果**：
  - 新增 `scripts/launch_console.bat` / `scripts/launch_train.bat` / `scripts/create_shortcuts.ps1`（纳入 git）；用户桌面生成两个 `.lnk`（不提交）。
  - `Ctrl+Alt+C` / `Ctrl+Alt+T` 可能与其它软件热键冲突；冲突时用户可改快捷键或双击图标，不阻塞项目。
  - 文档同步：`RUNBOOK.md`（新增启动器章节）、`START_HERE.md`（入口）、`STATE.md` / `NEXT.md` / `SESSION_LOG.md`。
  - **不改变 S3 重训阶段状态**：本 ADR 只做启动便利化；阶段 2 实机验证、阶段 3 训练仍按 ADR-051 推进，快捷键就绪 ≠ 训练就绪。
- **验收**：
  1. 两个 `.bat` 在项目根任意当前目录下双击/调用都能正确切到仓库根并使用 `.venv` python（以 `echo`/`--help` 验证，不实际训练）。
  2. `launch_train.bat` 打印的命令行含 `--timesteps 100000 --out artifacts\ppo_retrain --seed 20261108 --timescale 2 --record` 且**不含** `--resume`、`--out` 不是旧 `artifacts\ppo`。
  3. 两个桌面 `.lnk` 存在，HotKey 分别为 `Ctrl+Alt+C` / `Ctrl+Alt+T`，目标脚本正确；重复运行生成脚本不报重复错误。
  4. `create_shortcuts.ps1` 可重复执行（幂等），不写注册表、不设开机自启。
  5. 离线验收不启动训练、不连 8765、不动 DLL；真实训练留 ADR-051 阶段 3。
- **否决的替代**：
  - 常驻后台热键监听脚本（需注册表/开机自启，复杂且侵入系统）；
  - 控制台窗口内按键触发训练（要先开控制台，用户要的是桌面级快捷键）；
  - 训练快捷键带 `--resume` 旧 ckpt（ADR-051 明确禁止）；
  - 把 Unity/固定房状态检查塞进 `.bat`（.bat 无法可靠判断 Unity 运行时，易误判）。

## ADR-053 Reward v2 实验：先禁用翻滚做 A/B（草案，待用户批准）

- **日期**：2026-12-17
- **状态**：✅ **已采纳（用户 2026-12-17 批准草案）；阶段 0 离线 PASS（13/13）；阶段 A 实机 A/B 已跑完 ❌ 未过决策门（禁翻滚整体更差，不触发 move-only 重训）**　**前置**：ADR-051 阶段 3（100k 训练 ✅ / 20 局 eval ❌ 真实能力不足）
- **背景（先看数据）**：
  - 100k 正式 20 局：smp=19.50s / det=13.72s / ratio=0.7035 / `det_move_entropy=0` / death_rate=1.0 / `s3c_pass=false`（`artifacts/ppo_retrain/s3_eval_20ep_acceptance.json`）；环境判据全过，故不是卡门假阳性。
  - 训练回放公开的 379 局 / 105,744 步（`artifacts/ppo_retrain/sessions/20261217_122417_550894/`）：整体翻滚率 60.5%；最后 40 局翻滚率 67.6%，翻滚后冻结帧 21.3% vs 非翻滚 7.2%，而受伤代理值几乎相同（0.0079 vs 0.0080）；高翻滚四分位平均存活 20.62s vs 低翻滚 23.07s。
  - ADR-039 已记录“翻滚撞墙 → 确定性评估冻结帧多”；当前 v2 中心寻向 fallback 仍未消除这一模式。策略像是在把翻滚当默认位移，但没换来更少受伤。
- **假设**：先关掉翻滚做单变量 A/B，比直接调 reward 权重更能分辨“翻滚本身有害”还是“reward 塑形不足”；因此本 ADR 的第一阶段**只禁翻滚、不改 reward**。
- **决定（拟）**：
  1. **阶段 0（离线）**：`DemoAActionWrapper` 增 `roll_enabled: bool = True` 参数；关闭时忽略策略给出的 roll 分量，向 C# 发出的 6D 控制里 `roll=0`，**动作空间仍为 `MultiDiscrete([9,2])`** 以便直接加载旧 ckpt。info/telemetry 增 additive `requested_roll` / `effective_roll` / `roll_disabled`，obs schema、reward、C#、DLL 均不变。`eval_ppo.py` 增 `--no-roll` 开关；输出固定到新根 `artifacts/ppo_retrain/roll_ablation/`，不覆盖 `s3_eval_20ep_100352.json`。
  2. **阶段 A（实机 A/B 诊断）**：在已有 100352 ckpt 上跑 20 局冻结 split（10 det + 10 smp，roll off），与现有 20 局基线逐项对比：smp/det 存活、det/smp 比、冻结帧、受伤、`escape_source=additive`、escape=0、重连/NaN。**不宣称 S3-C 通过**——该策略未针对无翻滚动作训练，A/B 只用于定位因果。
  3. **阶段 B（数据决策门，需再次确认才开工）**：
     - 若 A/B 明显改善（建议门槛：smp 相对基线 +20% 且 `det/smp` 比 >= 0.75，且环境判据全过）→ 从零训练真正的 move-only 策略（动作空间 `[9,1]`，新 ckpt 根 `artifacts/ppo_retrain_moveonly/`；reward v2 暂仍为 `dt - damage - 10*death`），完成后跑新的 20 局正式 eval。
     - 若 A/B 无改善或变差 → 保留翻滚动作，另案设定 reward 中翻滚软惩罚 `- w_roll * roll` 的权重（不在本 ADR 内拍数），不擅自训练。
- **明确不做**：
  - ❌ 阶段 0/A 不改 reward 公式、不动 C#/DLL/obs schema/60s 截断/通过判据；
  - ❌ 不覆盖旧 ckpt、旧 eval JSON、旧证据；不把 A/B 诊断写成 Demo A 通过；
  - ❌ 不在用户批准前启动训练或连接 8765；不删除 `.workbuddy/`。
- **验收（阶段 0，纯离线）**：
  1. `roll_enabled=True` 时现有 `tests/test_action_wrapper.py` 全绿，6D 输出逐项不变；
  2. `roll_enabled=False` 时策略给出 roll=1 也被强制为 0，move 保持不变，info additive 字段如实记录 requested/effective；
  3. 旧 ckpt `artifacts/ppo_retrain/ckpt_100352.zip` 可在新 wrapper 下 load，动作空间仍 `[9,2]`；
  4. 新证据输出路径与旧证据文件哈希不冲突；离线 smoke 不连 8765、不启动游戏/训练。

**阶段 0 实施记录（2026-12-17）**：
- 代码：`DemoAActionWrapper(env, roll_enabled=True)` 默认行为不变；关闭时策略 roll 分量被忽略且**不注入 ADR-039 roll-only fallback 的移动方向**（否则会把禁翻滚变成偷偷移动），additive info `requested_roll`/`effective_roll`/`roll_disabled` 由 wrapper 的 `step()` 写入，Telemetry/JSONL/Rollout 都能读到。`eval_ppo.py` 加 `--no-roll` / `--record-root`，默认输出 `artifacts/ppo_retrain/roll_ablation/s3_eval_no_roll_<ckpt>_<stamp>.json`，回放写同目录 `sessions/`。
- 离线验收：新增 `scripts/roll_ablation_smoke.py` → `artifacts/roll_ablation_smoke.json` **13/13 pass=true**（动作空间 `[9,2]` 不变、roll on 逐项不变、off 强制 6D roll=0、info additive + Telemetry/JSONL additive 且不污染旧 payload、旧 ckpt 可 load、无 TCP 连接、CLI 开关、聚合计数、输出命名空间、旧证据 SHA256 前后不变）；`tests/test_action_wrapper.py` **14/14**（新增 4 条 ADR-053 用例）；`p2/p3/p4_smoke` 均 pass；`py_compile` 通过。
- **注意**：首版 smoke 曾用真实 `EtgGymEnv.step()` 测 additive info，意外向当时运行的游戏（PID 3900）发过一次普通 `move=5, roll=0` 控制；已改为无 TCP stub 并重跑通过。未做 reset，未改 ckpt/判据。阶段 A 后还发现 `telemetry.pack_step` 的 info 白名单会丢掉新增 roll 字段（eval JSON 计数不受影响），已补 additive 复制并回归到 13/13。

**阶段 A 实施记录（2026-12-17 13:56，❌ 未过决策门）**：
- 在 PID 3900 游戏（canonical 固定房、8765 无其它客户端）用 `ckpt_100352` 跑 20 局 `--no-roll --record`，2m47s 完成，0 重连/0 NaN/escape=0 additive；输出 `artifacts/ppo_retrain/roll_ablation/s3_eval_no_roll_ckpt_100352_20261217_135626.json` + acceptance JSON。
- 对比基线：smp **19.50→16.11s（-17.4%）**、det 13.72→13.98s（+1.9%）、ratio 0.7035→0.8678、mean 16.61→15.04s、death_rate 1.0、damage 2.5。策略仍 `requested_roll_count=3283/4139`（79.3%）但 `effective_roll_count=0`；回放冻结帧 43.8%（训练后期 roll-on 参考 21.3%）。
- **判定**：阶段 B 的预注册门槛（smp 相对 +20% 且 ratio>=0.75）**未通过**——ratio 改善来自 smp 变差，不是 det 变好。**不触发 move-only 重训**；翻滚看起来在提供有效位移/无敌帧，早先“高翻滚相关低存活”的解读被本次 A/B 反证为混淆。reward 怎么改仍待用户决策（软惩罚 roll / 改罚冻结无效移动 / 续训），本步不改 reward、不训练。

- **否决的替代**：
  - 直接在 reward 里给翻滚加惩罚再训练（两变量同时变，无法归因；留作阶段 B 备选）；
  - 改 C# 侧屏蔽翻滚输入（要重编译/部署 DLL，风险与收益不匹配）；
  - 覆盖原 20 局 eval JSON 记录“新结果”（毁证据链，禁止）。

## ADR-054 不改 reward，从 ckpt_100352 续训到 500k（草案，待用户批准）

- **日期**：2026-12-17
- **状态**：⛔ **用户 2026-12-17 14:14 叫停并纠正需求**（“停，你怎么改我的需求，就把翻滚禁掉，训1000次”）。task `AJLBTc` 已 kill；训练进程已退出，**未落任何 checkpoint / eval / summary**（`artifacts/ppo_retrain_500k/` 仅留 `train_500k.log` + 空 `tb/`/`sessions/`），旧 100k 与 roll-ablation 证据哈希未变。**本 ADR 作废，不续跑、不写通过**；改由 ADR-055 执行。历史背景保留供审计。
- **背景**：ADR-051 阶段 3 从零 100k 的 20 局 eval 性能判据全败（smp=19.50s、det=13.72s、ratio=0.7035、death_rate=1.0）。ADR-053 禁翻滚 A/B 反证硬禁翻滚更差（smp 降 17.4%、冻结帧升到 43.8%），因此**不改动作空间、不改 reward**，改为继续训练当前策略，检验是否是样本量不足。
- **决定（拟）**：
  1. **续训起点/规模**：`--resume artifacts/ppo_retrain/ckpt_100352.zip`，`--timesteps 400000`（绝对 num_timesteps 到 **500352**，沿用 50k 分块）；`--chunk-size 50000 --seed 20261108 --timescale 2 --record`。不 `--no-roll`、不改 reward 公式、不碰 C#/DLL/obs/60s 截断/判据。
  2. **输出隔离**：新根 `artifacts/ppo_retrain_500k/`（checkpoint、`eval_history.json`、`s3b_train_summary.json`、TensorBoard、`sessions/` 全在新根），**不覆盖** `artifacts/ppo_retrain/` 里 100k 的 ckpt、曲线、20 局 baseline 与 ADR-053 roll-ablation 证据。`launch_train.bat` 仍固化为从零 100k，不改。
  3. **监控**：每 50k 分块后照旧 5 det+5 smp 快评；`--full-eval-every 100000` 在 200352/300352/400352/500352 写 `s3_eval_v2_<step>.json`（含 ADR-051 的 `s3c_pass` 硬判据），便于看趋势但不提前宣称通过。
  4. **收尾**：训练完成后在最终 ckpt 上用 `eval_ppo.py` 跑一次正式 20 局（10 det+10 smp）并写 acceptance JSON；与 100k baseline 同口径比较 smp/det/ratio/death_rate/damage，并报 entropy/ep_len/ep_rew/escape=0/重连/NaN。
  5. **中断协议**：用户关闭游戏或 TCP 断连导致脚本异常 → `ckpt_interrupt.zip` 保留，本轮标 INTERRUPTED、归档日志到 `artifacts/ppo_retrain_500k/interrupted_<stamp>/`，不覆盖已完成 JSON；重开游戏并确认 canonical 固定房后再从中断 ckpt 另起一轮，输出仍用新根。禁止强杀游戏。
  6. **前置**：游戏处于 canonical 固定房（F4、`fixed=True escape=0`）、8765 无其它客户端、部署 DLL 仍 `4f61a9e0…`；训练期间用户保持游戏运行。
- **验收**：
  - [ ] 目标步数 500352 达成，`s3b_train_summary.json pass=true`、0 重连/0 NaN、日志 paused/ts/decision_clock 正常；
  - [ ] 全程 `arena_escape=0`、无 fallback/base_not_seeded，roll 走默认 `roll_enabled=True`；
  - [ ] 原有 100k 与 roll-ablation 证据 SHA256 前后一致；
  - [ ] 20 局正式 eval 完整（frozen_split=20、escape=0+additive、door_camping N/A、0 重连/0 NaN），并如实报告 `s3c_pass`；
  - [ ] 若仍未达标，写失败结论并保留证据，不改写历史数字。
- **不做**：不改 reward/动作空间/obs/C#/DLL；不覆盖旧证据；不在未批准前启动训练；不把续训结果预写成 Demo A 通过。

**启动记录（2026-12-17 14:12）**：用户批准草案。开训前确认游戏 PID 3900 存活、canonical 固定房日志 `fixed=True escape=0`、3 敌无 fallback、配置 `com.etggym.demo.cfg Timescale=2`、无残留 python 客户端。后台命令（task `AJLBTc`，`set -o pipefail` + tee）已启动，`artifacts/ppo_retrain_500k/train_500k.log` 首行确认 `start_step=100352 target=500352 chunk=50000 timescale=2.00 device=cuda`。**训练仍在跑，未完成、未出 eval 结论**。

## ADR-055 真禁翻滚（动作空间 [9,1]），从零训练 1000 局（用户直接指令）

- **日期**：2026-12-17
- **状态**：✅ **用户明确指令**（“就把翻滚禁掉，训1000次”；口径经确认＝1000 局 episode）；阶段 0 离线验收 PASS（11/11 + unittest 18/18 + P2/P3/P4 不回归），阶段 1 实机训练 ⛔ 用户 16:05 叫停（task `QaMcLT` 跑 1h41m / 772 局，诊断出 **reward hacking：左下角无伤刷分点**，见 ADR-056）
- **背景**：ADR-053 阶段 A 的 `--no-roll` 只是 A/B 诊断——策略动作空间仍是 `[9,2]`，79.3% 的步还在“想翻滚”，只是送达 C# 的 roll 被强制为 0，结果更差。用户指出这偏离了本意：要的是**策略根本没有翻滚这个动作**，再从头训。ADR-054 续训因此被叫停。
- **决定**：
  1. **动作空间**：`DemoAActionWrapper(move_only=True)` 把策略 `MultiDiscrete` 从 `[9,2]` 改为 **`[9,1]`**——第二维 nvec=1，策略无法表示 roll=1；6D 控制仍为 `[move,0,0,0,0,0]`。**不是** ADR-053 的 `[9,2]+roll_enabled=False`（那是可达但被屏蔽）。
  2. **训练规模**：**1000 局 completed episodes**，从零开始（无 `--resume`），每 100 局 checkpoint + 5 det+5 smp 快评（`--episodes 1000 --episodes-per-chunk 100 --move-only`）。按 episode 而非 timesteps 计数：新增 `EpisodeLimitCallback` 统计 Monitor 的 `info["episode"]`，在 chunk 边界停 `learn()`。
  3. **reward / obs / C# / DLL / 判据全不变**：reward 仍是 `dt - damage - 10*death`，obs schema v2、固定房 DLL、60s 截断、s3c_pass 判据一律不动。单变量只为“翻滚维度”。
  4. **输出隔离**：新根 `artifacts/ppo_no_roll_1000ep/`（checkpoint、`eval_history.json`、`s3b_train_summary.json`、TensorBoard、`sessions/`），eval 默认 `s3_eval_move_only_<ckpt>_<stamp>.json` 写同根。**不覆盖** `artifacts/ppo_retrain/`（100k baseline + roll ablation）与 `artifacts/ppo_retrain_500k/`（已作废的中断日志）。
  5. **收尾**：训练完成后在最终 ckpt 上用 `eval_ppo.py --move-only` 跑正式 20 局（10 det+10 smp），写 acceptance JSON，如实报 s3c_pass；与 100k baseline 同口径对比 smp/det/ratio/death_rate。
  6. **中断协议**：用户关游戏 / TCP 断连 → `ckpt_interrupt.zip` 保留，标 INTERRUPTED、归档日志，不覆盖已写 JSON；重开并确认 canonical 固定房后从中断 ckpt 另起一轮（若届时动作空间仍为 `[9,1]`，可 `--resume` 续跑，不受“从零”限制——该限制只针对首次开训）。禁止强杀游戏。
  7. **前置**：游戏处于 canonical 固定房（F4、`fixed=True escape=0`）、8765 无其它客户端、DLL 仍 `4f61a9e0…`；训练期间保持游戏运行。
- **验收**：
  - [ ] 完成 1000 局，`s3b_train_summary.json pass=true`、`episodes_done=1000`、`move_only=true`、0 重连 / 0 NaN、日志 paused/ts/decision_clock 正常；
  - [ ] 全程策略动作空间 `[9,1]`、`effective_roll_count=0`、无 fallback/base_not_seeded、escape=0；
  - [ ] 旧 100k / roll-ablation / 500k 中断日志 SHA256 前后一致；
  - [ ] 20 局正式 eval 完整（frozen_split=20、escape=0+additive、door_camping N/A、0 重连/0 NaN），如实报 s3c_pass；
  - [ ] 若仍未达标，写失败结论并保留证据，不改写历史数字。
- **不做**：不改 reward/obs/C#/DLL/判据；不覆盖旧证据；不在未确认游戏状态前开训；不把训练结果预写成 Demo A 通过；不删 `.workbuddy/`。
- **否决的替代**：
  - `--no-roll`（ADR-053）：策略仍可达翻滚，定向失败，不满足“真禁掉”；
  - 改 reward 加翻滚软惩罚：两变量同时变，用户本轮明确只要禁动作；
  - ADR-054 续训带翻滚：用户已叫停并纠正需求。

**阶段 0 实施记录（2026-12-17）**：
- 代码：`DemoAActionWrapper(move_only=...)` 新增结构维度；`train_ppo.py` 新增 `--episodes / --episodes-per-chunk / --move-only` 与 `EpisodeLimitCallback`，episode 模式为从零、禁 `--resume`；`eval_ppo.py` 新增 `--move-only` 与隔离输出路径。
- 离线验收：`scripts/move_only_smoke.py` → `artifacts/move_only_smoke.json` **11/11 pass=true**（真 PPO 在 `[9,1]` 上可构建/predict、episode 回调正确停块、送达 6D roll 恒 0、CLI/隔离路径/from-scratch 守卫、旧证据哈希不变）；`tests/test_action_wrapper.py` **18/18**（新增 4 条 ADR-055 用例）；`p2/p3/p4/smoke_retrain/roll_ablation_smoke` 不回归；`py_compile` 通过。

## ADR-056 左下角卡死诊断：reward hacking，修复方向待拍板

- **日期**：2026-12-17
- **状态**：⛔ 诊断完成，**修复方案待用户选择**；本 ADR 未改任何代码/reward/C#/DLL
- **触发**：ADR-055 训练 1h41m（772/1000 局）时用户报告"人物老走到左下角卡死"，随后确认地图本身没问题（看错），是策略问题。
- **诊断（数据）**：证据 `artifacts/ppo_no_roll_1000ep/corner_camping_diagnosis.json`。引擎是 reward `dt - damage - 10*death`：左下角内角（room-local (1,2)，世界 (264.44,8.12)）是静态安全点——3 敌生成在房间上方 y≈14-15，从不靠近，弹幕也打不到该点。在该点 23561 步 / 伤害恒 0 / reward 均值 0.0564（全房其它位置 0.0075 的 **7.5 倍**）/ 97.5% 正 reward；350/772 局到过该点，其中 171 局在该点主要动作是 `down-left`（往死角钻）；全部冻结帧的 72% 发生在该点，单次最长冻结 793 步。策略收敛到"钻进无伤角落不动刷 dt"，存活卡在 17-18s，远低于 45s/30s 门槛。
- **排除项**：非地图几何问题（用户复核确认）、非 C# 墙格误报（该格本就是 floor）、非固定房 escape/fallback（日志 fixed=True escape=0）、非 NaN、非重连。是**reward 设计缺陷 + 策略利用**。
- **修复候选（择一，需用户拍板后才动）**：
  1. **reward 加反蹲坑项**：对近乎零位移/低速的步扣减 dt 奖励，使"静止刷 dt"不再划算（改 `python/etg_gym/env.py` 的 `compute_dt_reward`，单变量、不碰 obs/C#）；
  2. **改变敌人生成/行为**：随机化敌人出生点或主动追击，消除静态安全角（要动 C#，需重编译 DLL + 部署 + 固定房三次验收，成本高）；
  3. **存活奖励绑定威胁**：只有处在敌人威胁范围内才给全额 dt 奖励（改 reward，语义变化较大）；
  4. ** curriculum**：提高敌人 aggro / 强制进角落追击（同 2，动 C#）。
- **不做**：诊断阶段不改 reward/obs/C#/DLL；不覆盖 ADR-055 已写 checkpoint 与 eval_history；不在未拍板前重开训练；不把 772 局中断结果写成通过。
- **中断产物**：`artifacts/ppo_no_roll_1000ep/` 下 7 个 checkpoint（18264…131462）、`eval_history.json`、`s3_eval_100k.json`、`train_1000ep.log`；无最终 summary/eval；旧证据哈希未变。

## ADR-057 反蹲坑 reward：dt 按位移折算，消除"静止刷分"最优解

- **日期**：2026-12-17
- **状态**：✅ **阶段 0 离线 PASS（19/19 + 18/18 + 6 smoke）+ 阶段 1 从零重训 1000 局 ✅ + 20 局正式 eval 完成（反蹲坑生效、性能门槛未过，真实能力缺口）**。结论证据 `artifacts/ppo_no_roll_1000ep_anticamp/adr057_acceptance.json`。
- **背景**：ADR-055 的 772 局回放证明 `reward = dt - damage - 10*death` 下"钻左下角零位移不动"拿全额 dt（角落 0.0564/step，是全房 0.0075 的 7.5 倍），PPO 收敛到 reward hacking。禁翻滚（动作空间 `[9,1]`）本身正确，保留。
- **数据依据**（`artifacts/ppo_no_roll_1000ep/corner_camping_diagnosis.json` + 本次位移统计）：正常走位每决策位移中位数 **0.312**、p25=0.187、p10=0.062、零位移 10%；角落位移中位数 **0.062**、48% 步完全不动。用 0.20（≈正常走位 p25）作满额阈值，可把正常走位与蹲坑分开。
- **决定（单变量：只改 reward 公式，不碰 obs / 动作空间 / C# / DLL / 判据）**：
  1. **公式**：`effective_dt = dt * min(1.0, (displacement / MOVE_REF) ** 2)`，`reward = effective_dt - damage - 10*death + bonus`，clip 仍 `[-12, 2]`。新增常量 `MOVE_REF = 0.20`（世界单位/决策）、`ANTI_CAMP_POWER = 2`。平方使低位移惩罚更陡：角落位移 0.062 → factor≈0.096（reward 0.0564→~0.005），正常走位 0.312 → factor=1（满额不变）；零位移 → factor=0（dt 完全移除）。`min(1.0, ·)` 封顶，超速移动也不超额。
  2. **位移来源**：`EtgGymEnv.step()` 从连续两帧 raw obs 的 `player.x/y` 算欧氏距离；`reset()` 初始化 `_prev_pos=None`，首步无位移信息时 `displacement=None` → factor=1（不误伤）。死亡重生（位置跳变）位移大，不影响。
  3. **向后兼容**：`compute_dt_reward(..., displacement=None)` 默认 None＝旧公式（factor=1），`scripts/s3_acceptance.py` 6 处旧签名调用与 ADR-034 常量测试**零改动通过**；新行为仅在 env 显式传位移时启用。
  4. **可观测证据**：`info` 增 additive 字段 `displacement`、`move_factor`、`reward_effective_dt`（不改 obs 空间、不改 schema version）；telemetry 白名单同步，便于回放直接验证"角落 reward 已塌缩"。
  5. **重训**：用户方向 1 拍板后，从零重训 **1000 局 move-only**（动作空间 `[9,1]` 不变），reward 用新公式；输出新根 `artifacts/ppo_no_roll_1000ep_anticamp/`，**不覆盖** ADR-055 的 772 局中断产物、100k baseline、roll-ablation。
  6. **验收门**：离线——`s3_acceptance` 旧测试全过、`move_only_smoke` 11/11、新增反蹲坑单测（零位移 factor=0 / 0.062→~0.096 / 0.312→1 / 旧调用不变）；实机——角落 reward 均值相对其它位置比 <1.5（原 7.5）、`effective_roll_count=0`、0 重连/0 NaN、角落冻结帧占比显著下降；最终 20 局正式 eval 如实报 s3c_pass。
  7. **中断协议**：同 ADR-055——断连/关游戏则 `ckpt_interrupt.zip` 保留、归档日志、不覆盖旧 JSON，重开确认固定房后从中断 ckpt 续跑（动作空间 `[9,1]` 可 resume）。
- **不做**：不改敌人生成/行为（方向 2/4 需动 C#，本轮不采用）；不改 obs schema / 固定房 / 判据；不把旧 772 局数字改写为通过；不删 `.workbuddy/`。
- **否决的替代**：方向 2/4（动 C#，成本高、单变量被破坏）；方向 3（威胁绑定语义变化大，无法和本轮 reward 单变量对比）；只降 dt 不全折算（角落仍留正 reward，可能不足以去动机）。

**阶段 0 实施记录（2026-12-17）**：
- 代码：`python/etg_gym/env.py` 新增 `MOVE_REF=0.2 / ANTI_CAMP_POWER=2 / movement_factor()`；`compute_dt_reward` 加末尾可选参 `displacement=None`（默认＝ADR-034 旧公式，6 处旧调用零改动）；`reset/step` 维护 `_prev_pos` 并算欧氏位移；`_info` 增 additive `displacement/move_factor/reward_effective_dt`；`telemetry.py` 白名单同步透传。obs schema/动作空间 `[9,1]`/C#/DLL/判据**未动**。
- 数值核对：角落 disp=0.062→factor=0.0961→reward 0.00641（原 0.0564，塌缩 8.8×）；正常 disp=0.312→factor=1→满额 0.0667；零位移→0；旧签名 `reward==dt` 完全不变。
- 离线验收：`scripts/anti_camp_smoke.py` → `artifacts/anti_camp_smoke.json` **19/19 pass=true**（含 `s3_acceptance.check_rewards()` 纯函数断言、env 位移追踪 stub、telemetry 透传、无 TCP、旧证据存在）；unittest **18/18**；`p2/p3/p4/s3_retrain/roll_ablation/move_only` 全 pass；`py_compile` 通过。

**阶段 1 实施与结论（2026-12-17）**：
- 训练：task `VGbJ7i` exit 0、2h53m、`episodes_done=1000`、`pass=true`、`move_only=true`、0 重连/0 NaN、10 个 checkpoint，最终 `ckpt_204801.zip`；新根 `artifacts/ppo_no_roll_1000ep_anticamp/`，未覆盖 ADR-055 772 局产物。
- **反蹲坑生效**（回放对比 ADR-055 基线）：角落停留 14.8%→0.3~1.0%；角落冻结帧占比 72%→1.4~2.5%；全局 move_factor 均值 0.865 / 中位 1.0 / 仅 8.6% 步 <0.2——策略持续移动，安全角刷 dt 的 reward hacking 已消除，未复现。角落 reward 比值晚期仍 2.58 是因仅 1% 步经过、样本虚高，非蹲坑。
- **20 局正式 eval**（`ckpt_204801`，frozen_split=20）：环境/完整性判据全过（escape=0+additive、all_fixed、0 重连/0 NaN、roll 请求/送达均 0、door_camping N/A）；性能判据未过——smp=19.66s<45、det=17.87s<30、ratio=0.9088（唯一过线项）、death_rate=1.0，`s3c_pass=false`。89/89 训练末局与 20/20 eval 局均为 death 结束、平均存活 19s，是真实能力缺口，非卡死/超时/作弊。EVAL_EXIT=1 为正常未达标信号。
- **发现并修复证据路径 bug**：`eval_ppo.py` 的 `--move-only` 默认输出路径在 ADR-055 时硬编码为 `ppo_no_roll_1000ep`，ADR-057 换根后未同步，导致本次 eval JSON 首写到旧根。已改为从 ckpt 父目录推导（`ckpt.expanduser().resolve().parent`），JSON 移入新根，旧根历史证据未覆盖；`move_only_smoke`（断言更新）+ unittest 18/18 + py_compile 全过。
- **结论**：reward 单变量修复达成设计目标（消除蹲坑），但未把存活提升到门槛；reward/obs/动作空间 `[9,1]`/C#/DLL/判据全程未变。下一步方向待用户决策（续训 / 调 reward / 改敌人行为等），本 ADR 不自动开训。

## ADR-058 往复踱步 hack：dt 折算需按「净位移/方向」而非单步位移

- **日期**：2026-12-17
- **状态**：✅ **用户确认执行；阶段 0 离线验收 PASS（20/20 + 既有 smoke/单测回归），阶段 1 从零重训 1000 局待游戏确认**；前置 ADR-057 阶段 1 已完成（反蹲坑消除静止蹲坑，但暴露往复踱步新 hack）
- **触发**：用户观察「角色来回踱步到它认为安全的地方，来回走肯定会挨打」。回放数据确认成立，证据 `artifacts/ppo_no_roll_1000ep_anticamp/pacing_diagnosis.json`。
- **诊断（数据，末 100 局 + 全局 1201 局回放）**：
  - 路径效率（净位移/总路程）mean **0.004**——每局走 84.7 路程、净位移仅 0.3，等于绕圈回原点；
  - 方向反转率（>120°）**24.4%**，1 单位格重访率 **81%**；
  - `move_factor` 中位 1.0、**75.4% 步拿满额 dt**——ADR-057 的 `min(1,(单步位移/0.2)²)` 只看位移大小、不看方向，往复每步 0.3 位移即满额；
  - 轨迹实证（episode_1172）：玩家在左下安全区 (5-7,2-4) 用 `left→down-right→down` 交替往复十几步，`move_factor` 连续 1.0、位置几乎不变。
  - **根因**：ADR-057 消除了「静止蹲坑」，但把最优解升级为「安全区内往复蹭位移」——单步位移达标就能刷 dt，方向反转不受罚。这是同一类 reward hacking 的新形态，不是能力问题。
- **修复候选（择一/组合，需用户拍板后才动）**：
  1. **窗口净位移因子（推荐，最小单变量）**：`move_factor = min(1, (net_over_K / (K*MOVE_REF))²)`，K=8 决策窗口。往复踱步净位移≈0 → factor≈0；真实规避变向若净位移仍大则不受罚。验算：当前 75.4% 满额步中 31.4% 会掉到 factor<0.5，需设 `K` 与下限（如 `max(factor, FLOOR)`）避免抑制必要规避。只改 `movement_factor()` 调用处，obs/C#/动作空间/判据不动。
  2. **方向反转惩罚**：对连续 >120° 反向步额外扣减 dt（如 `×(1-λ)`）；更精准打击往复，但真实弹幕躲避也需反向，误伤风险高于方案 1。
  3. **威胁绑定 dt（ADR-056 方向 3）**：仅当处于敌人/弹幕威胁半径内才给全额 dt，远离威胁只给部分。语义变化大，等于重写存活奖励，与 ADR-057 单变量对比链断裂。
- **不做**：草案阶段不改 reward/obs/C#/DLL/动作空间/判据；不覆盖 ADR-057 任何 checkpoint/eval/诊断证据；不在未拍板前重开训练；不把 1000 局 19s 存活写成通过。
- **验收门（待方案选定后细化）**：离线——窗口因子单测（往复≈0、直线=1、旧签名兼容）+ smoke 不回归；实机——回放路径效率显著上升、反转率下降、`move_factor` 满额占比下降但真规避步不塌；20 局正式 eval 如实报 s3c_pass。
- **用户追加提议「看踱步途中挨不挨打，挨打多扣」——数据否决（不单独采用）**：分析见 `pacing_diagnosis.json` 的 `hit_analysis`（末 100 局、伤害用 hp 差分）。踱步 4809 步中仅 **3.1%** 挨打（149 步）、移动 1.5%；挨打已 1:1 扣 0.5 血、该步 reward≈−0.45（已重罚）；挨打后下一步位移 0.303 vs 未挨打 0.339（挨打后反而更慢，没触发逃离）。**结论**：加倍扣只覆盖 3% 事件、边际极小，堵不住另外 97% 干净踱步照拿 effDT≈0.045 的真正漏洞； Damage 端加罚无效，必须在收益端改折算因子（方案 ①）。可作为方案 ① 的**叠加项**（若用户坚持），但 alone 不成立。

**方案① 参数标定 + 实施计划（2026-12-17，待用户最终确认）**：
- **参数标定**（末 100 局回放 24822 个转换，证据 `pacing_diagnosis.json`）：窗口 `K=8`、满额阈值 `REF=1.0`（≈净位移 p50 1.15 与 p25 0.625 之间）、下限 `FLOOR=0.15`。公式 `move_factor = clamp((net8 / 1.0)², 0.15, 1.0)`。
- **区分度（关键）**：踱步（net8<0.5）factor 0.671→**0.159**（塌 4.2×）；真移动（net8≥1.0）factor 0.926→**1.000**（满额零误伤）；踱步漏网率（factor>0.5）**0%**——踱步与真移动的净位移分布几乎不重叠，无方案②的误伤难题。
- **FLOOR=0.15 理由**：保留 15% dt 保险丝，避免真实急停微调躲弹幕时完全饿死；设 0 会让踱步 factor 降到 0.08 但真规避风险上升。
- **实现范围（单变量，只改 Python reward）**：`env.py` 维护长度为 K 的位置环形缓冲，`movement_factor()` 增加 `net_disp` 路径；`compute_dt_reward` 的 `displacement` 参数保留兼容（旧调用＝旧行为），新增可选 `net_disp`；`_info` additive 增 `net_disp_8/window_factor`（不进 obs 空间、不改 schema）；telemetry 白名单同步。obs/C#/DLL/动作空间 `[9,1]`/60s 截断/s3c_pass 判据全不动。
- **离线验收门**：窗口因子单测（往复≈0.15、直线=1、旧签名兼容、环形缓冲边界/首 K 步）、`anti_camp_smoke`/`move_only_smoke`/P2/P3/P4/s3_retrain 不回归、unittest 18+。
- **实机验收门**：从零重训 1000 局 move-only（新根 `artifacts/ppo_no_roll_1000ep_antipace/`，不覆盖旧证据）→ 回放路径效率显著上升、反转率下降、踱步 factor 塌缩、真规避不饿死 → 20 局正式 eval 如实报 s3c_pass。中途断连按 ADR-055/057 中断协议归档。
- **不采用**：方案②方向反转罚（误伤真闪避，数据已证伪挨打罚同理）；方案③威胁绑定（重写奖励、断对比链）。

**阶段 0 实施记录（2026-12-17）**：
- 代码：`python/etg_gym/env.py` 新增 `PACE_WINDOW=8/PACE_REF=1.0/PACE_FLOOR=0.15` + `window_movement_factor(net)=clamp((net/1.0)²,0.15,1.0)`；`compute_dt_reward` 末尾可选 `net_disp=None`（优先于 displacement，旧签名零改动）；`EtgGymEnv` 加 `_pos_history` 环形缓冲（reset seed spawn、首 7 步 factor=1、第 8 步起算窗口净位移）；`_info` additive 加 `net_disp_8/window_factor`，`reward_effective_dt` 改报实际生效因子（窗口优先）保证 evidence 自洽；`telemetry.py` 白名单同步。obs schema/动作空间 `[9,1]`/C#/DLL/60s 截断/s3c_pass 判据**未动**。
- 数值：踱步 net=0.3→factor=0.15（reward 0.0667→0.010）、真移动 net=1.2→factor=1.0 满额、零位移→0.15（保险丝）；旧签名 reward==dt 完全不变。
- 离线验收：`scripts/antipace_smoke.py` → `artifacts/antipace_smoke.json` **20/20 pass=true**（常量/因子形状/旧签名/net 优先/净收益比/环形缓冲首窗口+踱步塌缩/additive+telemetry/s3_acceptance 纯函数/无 TCP/旧证据哈希）；既有 7 项 smoke + unittest 回归见 SESSION_LOG。

## ADR-059 方向一致性因子：补住 ADR-058“换向但仍有净位移”的漏网口

- **日期**：2026-12-17
- **状态**：✅ **用户 2026-12-17 选择「批准并停训重跑」**；ADR-058 后台任务 `SySixd` 已停（运行时 24m34s，`episodes_done=100`，checkpoint/eval/log 保留不覆盖）；阶段 0 离线验收 PASS（`coherence_smoke.json` 25/25 + unittest 18/18 + 8 项既有 smoke 全绿）。obs / 动作空间 `[9,1]` / C# / DLL / 60s 截断 / 通过判据未动。
- **触发**：用户看训练后反馈「有想要躲避的动作，但朝一个方向没走几步就换方向，然后肯定就挨打」。
- **只读诊断证据**：`artifacts/direction_change_diagnosis.json`（脚本 `scripts/direction_change_diagnosis.py`，只读 JSONL 回放，不连 TCP、不控制游戏）。对比 ADR-057 完整 run（1100 局 / 225690 步）与 ADR-058 当前早期 run（167 局 / 34879 步）：

  | 指标 | ADR-057 | ADR-058 当前 |
  |---|---:|---:|
  | 动作连续同向 run 长度中位数 | 1 步 | 1 步 |
  | run 长度 ≤3 的比例 | 99.39% | 99.85% |
  | 实际位移反转率（>120°） | 24.45% | 20.15% |
  | 挨打事件中，前 3 步内发生过换向的比例 | 99.34% | 100% |
  | 短 run 换向结束后 3 步内挨打率 | 7.45% | 7.35% |
  | 长 run（≥8 步）换向结束后 3 步内挨打率 | 1.11%（90 事件） | 0%（5 事件） |
  | 8 步方向一致性 <0.3 的步占比 / 挨打率 | 35.9% / 3.50% | 34.1% / 3.16% |
  | 8 步方向一致性 0.3–0.6 的步占比 / 挨打率 | 43.0% / 2.11% | 46.3% / 2.22% |
  | 8 步方向一致性 ≥0.6 的步占比 / 挨打率 | 17.4% / 0.97% | 17.5% / 1.17% |

- **结论（先看数据）**：
  1. 用户观察在行为层面成立：策略几乎每步都换向；挨打几乎都发生在换向附近；低一致性步的挨打率约为高一致性步的 2.7–3.6 倍。
  2. 但不能说「一换向就肯定挨打」——短换向 3 步内挨打率只有约 7.4%。准确表述是：**换向风险显著高，且策略 99%+ 的时间都处在换向状态**。
  3. ADR-058 的净位移因子只压住了低一致性桶（window_factor 0.882→0.422），**0.3–0.6 中间桶仍拿 0.892 满额因子**，占当前 46.3% 的步；这就是“一直换向但仍能刷 dt”的漏网口。

- **建议决定（待批准）**：
  1. 保留 ADR-058 净位移因子，新增 **8 步方向一致性因子**：
     `coherence_8 = |Σ unit(displacement_i)| / n`（n=8，位移过小的步按 0 向量计入；首 7 步沿用旧行为）。
     `coh_factor = clamp((coherence_8 / COH_REF)^2, COH_FLOOR, 1.0)`，建议 `COH_REF=0.6`、`COH_FLOOR=0.25`。
     最终生效因子 `factor = max(PACE_FLOOR=0.15, window_factor * coh_factor)`；`reward = dt * factor - damage - 10*death`，clip 不变。
  2. **additive 可观测**：`info` / telemetry 增 `coherence_8` / `coherence_factor`；`reward_effective_dt` 报最终 factor。obs 空间、C# payload、schema version、动作空间 `[9,1]`、判据全不动。旧签名 `compute_dt_reward(..., net_disp=...)` 行为不变，新增可选 `coherence=None` 默认不改结果。
  3. **隔离重训**：若批准，先决定 ADR-058 当前 run 是停还是跑完；新 run 从零 1000 局 move-only，输出新根 `artifacts/ppo_no_roll_1000ep_coherence/`，不覆盖 ADR-057/058 证据；末尾跑 20 局正式 eval 如实报 `s3c_pass`。
  4. **验收**：离线单测覆盖锯齿（coherence≈0.2→factor≈0.15）、直线（≈1.0→满额）、墙边推墙（长 run 但 net 低仍低因子）、旧签名兼容、telemetry 透传、无 TCP；实机看一致性分布右移、低/中一致性桶 factor 明显下降、高一致性桶不被饿死、20 局 eval 如实判 pass/fail。

- **不采用/备选**：
  - 单纯「换向就扣分」：真实躲弹幕必须换向，且 92.6% 短换向并不立即挨打，误伤风险高；
  - 强制动作保持 3–4 步：改动动作语义与反应速度，未先证明收益；
  - 加历史动作到 obs：改 obs 空间、旧 ckpt 不兼容，成本更高；
  - 只把 ADR-058 跑完：本诊断显示中间一致性桶仍拿满额 dt，跑完也堵不住这个结构性漏网口（可作为对照，但不解决本问题）。

- **草案阶段边界（用户批准后解除）**：批准前不改生产 reward、不停后台任务、不标「已采纳」；用户 2026-12-17 选择「批准并停训重跑」后，本 ADR 进入实施，约束转为阶段 0/1 验收与新目录隔离。

**阶段 0 实施记录（2026-12-17，已批准）**：
- 停训：`TaskStop("SySixd")` 成功；`artifacts/ppo_no_roll_1000ep_antipace/` 保留 `ckpt_20436.zip` / `eval_history.json` / `train_1000ep.log` 与 sessions，未删除、未改写。停时 `episodes_done=100/1000`，无训练进程残留，TCP 8765 仅游戏服务端监听。
- 代码：`python/etg_gym/env.py` 新增 `COH_REF=0.6 / COH_FLOOR=0.25 / coherence_factor()`；`compute_dt_reward(..., coherence=None)` 在 ADR-058 base factor 上乘一致性因子并保留 ADR-058 下限；`EtgGymEnv` 用已有 `_pos_history` 计算 8 步单位位移方向一致性，`_info` additive 增 `coherence_8 / coherence_factor`，`reward_effective_dt` 报最终生效因子；`telemetry.py` 白名单同步。旧签名（不传 `coherence`）逐项保持 ADR-034/057/058 原值。
- 数值：coherence=0.19→factor=0.25、0.435→0.5256、0.738→1.0；锯齿（net=1.0, coh=0.2）reward 0.0667→0.016675，直线仍 0.0667；推墙（net=0, coh=1）仍只有 ADR-058 floor 0.010。
- 离线验收：`scripts/coherence_smoke.py` → `artifacts/coherence_smoke.json` **25/25 pass=true**；既有 `anti_camp_smoke` 19/19、`antipace_smoke` 20/20、`move_only_smoke` 11/11、`roll_ablation_smoke` 13/13、`s3_retrain_smoke` 8/8、`p2_smoke`/`p3_smoke`/`p4_smoke` 全绿；unittest **18/18**；py_compile 通过；旧证据哈希未变。
- 阶段 1 启动记录：游戏 PID 3900 canonical 固定房（`fixed=True escape=0 fallback=none base=(263,6) dims=20×20`），8765 仅服务端监听；后台任务 `EsWdca` 已启动，命令 `--episodes 1000 --episodes-per-chunk 100 --move-only --chunk-size 50000 --seed 20261108 --timescale 2 --record --out artifacts/ppo_no_roll_1000ep_coherence --device cuda`，日志首行确认 `episode_mode=True target_episodes=1000 move_only=True`。末尾 20 局正式 eval 如实报 `s3c_pass`；不覆盖 ADR-055/057/058 证据。

**阶段 1 结果（2026-12-17，实机完成）**：
- 训练：`EsWdca` exit=0，1000/1000 局，end_step=214760，10 个 checkpoint；0 重连 / 0 NaN / 0 telemetry 失败 / 0 中断 / 0 翻滚 / 0 逃脱、全部固定房；`s3b_train_summary.json pass=true` 只表示训练流程完成，**不代表性能达标**。
- 快评趋势：10 次 checkpoint 快评（5det+5smp）里早期 det 约 11–12s，后期 det 升到 33–39s，但 smp 始终 14–18s；最终快评 det=35.16s / smp=17.99s，不能替代冻结 20 局正式 eval。
- 正式 eval：`artifacts/ppo_no_roll_1000ep_coherence/s3_eval_final_20ep.json`，`ckpt_214760.zip`，frozen_split=20（10det+10smp）；`mean=21.4555s`、`det=21.805s`、`smp=21.106s`、`det/smp=1.0331`、`death_rate=0.95`、0 重连 / 0 NaN / 0 roll / 0 escape / all_fixed。`pass=false`、`s3c_pass=false`（smp<45 且 det<30）为真实结果。
- 行为诊断：`artifacts/adr059_direction_diagnosis.json`。一致性因子已生效（训练期低/中一致性桶 `coherence_factor` 均值约 0.26/0.45，高一致性桶接近满额），但策略没有向更长直线 run 收敛：ADR-058→ADR-059 后期一致性 0.405→0.382、位移反转率 0.197→0.348、≤3 步 run 占比 0.851→0.896。正式 eval 中确定性模式动作 run 中位 12 步但 56.5% 步几乎无位移、平均路径仅 53.6，采样模式 run 中位 1 步但 16.1% 步几乎无位移、平均路径 110.7；「长方向 run」不等于有效直线移动。
- 结论：ADR-059 堵住了 reward 漏网口，但**性能门槛仍失败**；继续单纯压低锯齿 reward 没有证据支持。按协议不再擅自改 reward；需先确定新的诊断/方案并写 ADR 获批。完整证据见 `artifacts/ppo_no_roll_1000ep_coherence/adr059_acceptance.json`。

**补充：死亡逐帧只读诊断（2026-12-17，用户选择「先做死亡逐帧诊断」后完成；未改代码/reward/训练）**：
- 证据：`artifacts/death_frame_diagnosis.json`（逐事件明细）、`artifacts/adr059_death_diagnosis_summary.json`（摘要）；脚本 `scripts/death_frame_diagnosis.py` 只读 JSONL，不连 TCP。
- 20 局正式 eval 回放中 19 局死亡，共 94 次可识别 HP 下降（不含重置行）：距离启发式判为弹幕接触 60、敌人本体 4、未知 30；最后一击时弹幕通常已被移除，19 次中 18 次无法由状态行直接定源，但前序命中模式一致。
- **核心失败机制不是单纯换向，而是主动贴右墙**：固定房内部 local x∈[1,18]，死亡局有 57.4% 步处于 x>18 的右墙带；80/94 命中（85.1%）发生在右墙带；贴墙时命中率 2.95%，非贴墙 0.70%，相差 4.24×。19 次死亡中 16 次精确停在 x=18.563、18 次 x≥18.25。
- 49 次进入墙带的事件全部是继续向墙内移动（`deeper=1.0`），仅 2.04% 同时挨打——不是被弹幕击退，而是策略主动走右并按住。贴墙时动作 3（按位移反推≈向右）1971/3442 步，位移≈0；`reward_effective_dt` 贴墙 0.0253 vs 非贴墙 0.0559，策略在已明显低回报的位置仍不脱离。
- 采样局里 98% 命中前 3 步内有换向，用户观察成立；但逐帧证据表明更上游的问题是「走到右墙后出不来」，仅罚换向无法覆盖。下一步待用户决定写 ADR-060：优先目标是墙边脱离/动作语义或 obs 表达，而不是继续加 reward 权重。

---

## ADR-060 墙边脱离 / 动作语义 / obs 表达：修复 DET 退化为右墙贴墙（已批准 Stage 0 + Stage 1；Stage 2/3 未授权）

- **日期**：2026-12-18　**状态**：已批准并完成 Stage 0 ✅（29/29）与 Stage 1 ❌（未过预注册门：det pinned 67.01%→32.67%、贴墙命中 42→21，但 `det_median` 仅 +0.34%、`smp` -11.98%，伤害搬入场内）；**Stage 2 / Stage 3 未授权**。用户补充的 5 点细节已并入下方「用户复核补充」。全程未改 reward / ent_coef / obs / 动作空间 / C# / DLL / 60s 截断 / 通过判据，未重训。　**前置**：ADR-059 阶段 1 结果 + 死亡逐帧只读诊断。
- **用户本轮硬约束**：
  1. **不再直接调 reward 权重或 ent_coef 重跑 1000 局**；现有证据已经说明问题不在「奖励不够重」。
  2. 先写 ADR-060，目标是**墙边脱离 / 动作语义 / obs 表达**，优先于继续加 reward 惩罚。
  3. 候选方向至少覆盖：obs 显式墙特征、action mask、墙边停留终止/强惩罚（须防新 reward hack）、BC/规则 bot 脱离样本、deterministic 模式单独做 checkpoint 选择。
  4. **不能用 quick eval 的 35.16s 判断 DET 恢复**：最终冻结 20 局只有 `det=21.805s`、`det_median=17.455s`、`det_max=60s`、确定性 10 局中 9 局死亡；后续至少用 20 局或固定多 checkpoint 对比，不能被单局 60s 拉高。
- **用户复核补充（2026-12-18，已并入本 ADR）**：
  1. **Stage 1 只是动作语义诊断**：在 `ckpt_214760` 上跑 `wall_escape=on` 只能证明「wrapper 能救这个模型」，**不能证明**新增 wall obs 能让策略自己学会；Stage 2 的 `wall_escape=off` 是从零重训后的独立对照，**禁止用 Stage 1 的 on 结果推断 Stage 2 的 off 结果**。
  2. **wrapper 顺序与动作语义写死**：包装顺序为 `EtgGymEnv → DemoAActionWrapper → WallEscapeActionWrapper → TelemetryWrapper`（构造顺序；动作实际流向 Telemetry → WallEscape → DemoA → Env）。`pushing_wall` / `last_action` 一律基于**实际执行的动作**（remap 后）；`wall_escape_applied` 由 WallEscape 层记录原动作与新动作；**训练时 `wall_escape=off`**。否则 replay 与 A/B 会对不上。
  3. **pinned 与 near_wall 定义分开**：`positive_pinned = local x > 18.0`（沿用死亡诊断口径）；`near_wall = wall_dist <= 阈值`（阈值由回放标定）。分别报告 pinned 召回/误报、near_wall 召回/误报、两者不一致的边界样本；**不得靠调宽 near_wall 换召回**。
  4. **Stage 1 必须记录 DET 坍缩指标**：除 `det_median` / pinned / 命中数 / smp 退化外，至少记录 `det_move_entropy`、`det_single_action_ratio`、`det_action_change_count`、`det_pinned_fraction`、`det_wall_hits`；不一定要设为硬门槛，但不能只看 median，否则会出现「median 过关但 DET 仍整局单动作」的假恢复。用户复核指出 6/10 快评 checkpoint 出现 `det_move_entropy=0`，argmax 坍缩是真实风险。
  5. **Stage 3 必须有独立 holdout**：候选选择集与最终 20 局验证集使用不同 episode seed / split；若资源受限只能复用，必须在报告里标明最终 20 局是「验证集」并同时给出选择集与最终集的差。候选 checkpoint 用 `eval_history.json` 对齐的**实际 `ckpt_<step>.zip` 列表**（如 16830/32730/52584…），不写死「200/400/…局」。
  6. **其余确认**：wall obs 新增的是 Python 侧 Dict key，名称与 shape 固定为 `wall = Box(low=0.0, high=1.0, shape=(3,), dtype=float32)`，`EtgFeaturesExtractor` 同步；旧 ckpt 不兼容。B1 第一版安全方向**只看墙/房间几何做内移或切向，不读敌人/子弹**，否则变成启发式避弹、归因被污染。Stage 2 不在 Stage 1 前启动。本轮结论只适用于 `move_only=true / roll disabled`，不与翻滚结论混用。
- **背景（先看数据）**：
  - ADR-059 训练流程本身完整：`EsWdca` exit=0、1000/1000 局、10 个 checkpoint、0 重连 / 0 NaN / 0 roll / 0 escape，全部固定房。`s3b_train_summary.json pass=true` 只代表流程完成，**不代表能力达标**。
  - 训练末次快评 `det=35.16s / smp=17.99s`，但最终 20 局冻结 eval（`ckpt_214760.zip`）为 `det=21.805s / smp=21.106s / det_median=17.455s / det_max=60s / death_rate=0.95`，`s3c_pass=false`。确定性 10 局里 **9 局死亡**、采样 10 局 **10 局死亡**；一局 60s 明显掩盖了整体退化。证据 `artifacts/ppo_no_roll_1000ep_coherence/adr059_acceptance.json` + `s3_eval_final_20ep.json`。
  - 死亡逐帧诊断（`artifacts/death_frame_diagnosis.json` / `artifacts/adr059_death_diagnosis_summary.json`）：固定房内部 local x∈[1,18]，死亡局 **57.4% 步处于 x>18 右墙带**；**80/94 命中（85.1%）**发生于此；贴墙命中率 **2.95%** vs 非贴墙 **0.70%**（**4.24×**）；16/19 死亡精确停在 `x=18.563`，18/19 在 `x≥18.25`。
  - **不是被击退**：49 次进入墙带全部继续深入（`deeper=1.0`），仅 2.04% 同时挨打。贴墙时动作 3（按位移反推≈向右）1971/3442 步、位移≈0；`reward_effective_dt=0.0253`，只有非贴墙 `0.0559` 的 45%。
  - 采样局 98% 命中前 3 步内确有换向，用户观察成立；但换向不是最上游根因。**策略主动走到右墙、按住无效方向、在那里挨打**才是本轮要修的失败机制。
- **问题定义（待验证的机制假设）**：
  1. 当前 obs 虽有 7 通道 grid（含墙通道），但没有把「我贴墙了 / 我正朝墙推 / 离最近墙多远」做成策略易读的显式信号；21万+ 决策步训练后策略仍在墙边选择零位移动作，说明现有表达不足以让策略学到脱离。
  2. 当前动作语义允许 `[9,1]` 中的方向被反复选中却产生≈0 位移；reward 已把该步 dt 压到 45%，但**低回报没有转化为换动作**，因此继续调大惩罚权重缺少证据支持。
  3. 末次 checkpoint 被 quick eval 的高 det 数字选中，但冻结 20 局显示是「一局 60s + 其余早死」；checkpoint 选择协议本身需要改。
- **目标**：让策略在墙边产生**有效脱离动作**，降低右墙带停留占比与贴墙命中占比；把 DET 恢复建立在 20 局冻结 eval 与多 checkpoint 对比上，而不是单局/单次快评。
- **非目标（本 ADR 明确不做）**：
  - 不改 reward 公式、任何权重、`ent_coef`、clip、60s 截断或 `s3c_pass` 判据；不把墙边停留直接塞进 reward 强惩罚（见候选 3）。
  - 不改 C# payload schema / DLL / 固定房几何 / escape 判据；墙特征优先从 Python 已可见的 raw `room.walls` + `player` 推导。
  - 不覆盖 ADR-055/057/058/059 任何 checkpoint、eval、诊断证据；不删 `.workbuddy/`。
  - 不在未拍板前启动训练、不连 8765、不改生产代码。

### 候选方向（用户列出的 5 项，逐项评估）

| 候选 | 做法 | 兼容性 / 成本 | 风险与判断 |
|---|---|---|---|
| ① obs 显式墙特征（**结构修复推荐**） | 在 obs 新增固定 key：`wall = Box(low=0.0, high=1.0, shape=(3,), dtype=float32)`，三个分量依次为 `near_wall` / `pushing_wall` / `wall_dist`（归一化）；既有 `grid/scalars/rays` 不动，`EtgFeaturesExtractor` 同步接入。Python 侧从 raw `room.walls` + `player` 计算，C# / DLL 不动 | **旧 ckpt 不兼容**（观察空间与特征提取器输入变化），必须新策略从零或重训；新根隔离 | 直接补「策略看不见/看不清贴墙」的表示缺口；不改 reward。需先离线校验特征在 ADR-059 回放上的召回/误报 |
| ② action mask / 墙边脱离动作语义（**先做 A/B 推荐**） | 分两级：**B1 wrapper 后处理**（默认关闭）：包装顺序 `DemoAActionWrapper → WallEscapeActionWrapper → TelemetryWrapper`；检测到 `near_wall && pushing_wall` 时把该步 move 重映射到“几何安全且可位移”的方向（第一版**只看墙/房间几何做内移或切向，不读敌人/子弹**），沿用并泛化 ADR-039 的 wall-aware fallback；`pushing_wall` 基于**实际执行动作**，additive 记 `wall_escape_applied` / 原动作 / 新动作。**B2 策略 logit mask**：在 MultiDiscrete 分布层屏蔽无效方向，需新 policy 类 | B1 保持 `[9,1]`、旧 ckpt 可加载、无需训练，适合先在 ADR-059 末 ckpt 上做 20 局 A/B；B2 结构性更强但改动大 | B1 只能证明动作语义，**不能外推到 obs 方案**；正式 eval 必须同时报 with/without，训练时 B1 关闭；B2 等 B1 证明有效后再决定 |
| ③ 墙边停留终止 / 强惩罚（**本轮不采用**） | 连续推墙 N 步则终止该局，或在 reward 里对墙边停留额外重罚 | 改生存定义或 reward 语义 | **高风险**：终止会让「存活 60s」口径失真，强惩罚会变成新的 reward hack（策略可能绕到别的无效点）。本轮只做 additive 诊断 `wall_stall_steps`，**不进 terminated / reward**；若将来采用，必须另写 ADR 预注册 |
| ④ BC / 规则 bot 脱离样本后再 PPO（备选） | 先用规则 bot 生成墙边脱离专家轨迹，做行为克隆预热，再接 PPO | 成本最高，需新数据管线与 warm-start 判据 | 只在 ①② 都失败后启用；当前还没有证明策略缺的是「示范」而不是「表示/动作语义」 |
| ⑤ deterministic checkpoint 选择协议（**强制纳入**） | 不再用末次 quick eval 选 ckpt；固定候选列表（如 200/400/600/800/1000 局），每个候选跑 **20 局确定性冻结 eval + 10 局采样护栏**，按 `det_median` 排序、`det_mean` 次之；最终验收仍走 20 局 10det+10smp | 只改评估/选择脚本与文档，不动 reward/obs/模型 | 直接对应用户「不要被单局 60s 拉高」的约束；单局最大值只作诊断，不作选择依据 |

### 推荐执行路径（分阶段，单变量可归因；每阶段需用户确认再进入下一阶段）

1. **阶段 0：离线构造墙特征 + wrapper（不连 TCP / 不训练）**
   - 标签与阈值分开写死：`positive_pinned = local x > 18.0`（沿用死亡诊断口径）；`near_wall = wall_dist <= 阈值`，阈值由回放标定而非手改来凑召回。
   - 从 ADR-059 的 20 局正式 eval 回放分别计算并报告：pinned 召回/误报、near_wall 召回/误报、两者不一致的边界样本（如 `x=18.25` 死亡点）；目标 pinned 召回 ≥95%、非 pinned 误报 ≤5%。**不得靠调宽 near_wall 换召回**。
   - 实现 `WallEscapeActionWrapper(wall_escape=False)`，包装顺序 `EtgGymEnv → DemoAActionWrapper → WallEscapeActionWrapper → TelemetryWrapper`；`pushing_wall` / `last_action` 基于**实际执行动作**，additive info 记录原动作、新动作、是否应用。B1 安全方向只做几何内移/切向，第一版不读敌人/子弹。
   - additive 证据字段：`near_wall / wall_dist / pushing_wall / wall_escape_applied / wall_escape_original_move / wall_escape_effective_move`；不进 obs 空间、不改 reward。输出到新根 `artifacts/adr060_offline/`，不覆盖旧证据。
   - 离线验收：新 smoke 覆盖墙特征边界、重映射安全格、旧动作逐项不变（默认关）、旧证据哈希不变、无 TCP 连接。
2. **阶段 1：在 ADR-059 末 ckpt 上做 20 局 A/B（诊断，不训练）**
   - **定位：仅为动作语义诊断，不是 obs 方案验收**。同一 `ckpt_214760.zip`、同一冻结 split，分别跑 `wall_escape=off`（已有基线）与 `on`；`on` 过门只说明「wrapper 能救这个模型」，**不能推断 Stage 2 的 `wall_escape=off` 结果**。
   - 如实报 det/smp、pinned 占比、贴墙命中占比、`wall_escape_applied` 次数；并记录 DET 坍缩指标：`det_move_entropy`、`det_single_action_ratio`、`det_action_change_count`、`det_pinned_fraction`、`det_wall_hits`（不强设为门槛，但必须入证据，防止「median 过关但整局单动作」的假恢复）。
   - **预注册决策门**：`det_median` 相对 17.455s 提升 ≥30%（即 ≥22.7s），且 pinned 步占比从 57.4% 降到 <20%，贴墙命中数下降 >50%，`smp_mean` 相对 21.106s 不恶化 >10%。**过门才允许讨论 Stage 2**；不过门则停在此处重新诊断，不擅自调 reward 权重 / ent_coef。
3. **阶段 2：结构修复 + 从零重训（仅在阶段 1 过门且用户再次确认后）**
   - 采用候选 ① 的显式 `wall` obs 分支：固定新增 `wall = Box(low=0.0, high=1.0, shape=(3,), dtype=float32)`，`EtgFeaturesExtractor` 同步接入；训练时 wrapper 默认 **off**，让策略必须从 obs 学会脱离。正式 eval 同时报 `wall_escape=off/on` 两套数字；只有 off 达标才算纯策略能力达标，on 达标则把 wrapper 作为「部署动作语义」单独声明。
   - **禁止用 Stage 1 的 on 结果推断 Stage 2 的 off 结果**：Stage 1 是动作语义诊断，Stage 2 是从零重训后的独立对照。
   - **reward 与 ent_coef 冻结为 ADR-059 现值**，不调任何权重/系数；动作空间仍 `[9,1]`（若采用 B2 需另行确认）；结论只适用于 `move_only=true / roll disabled`。
   - 从零 1000 局 move-only，新根 `artifacts/ppo_no_roll_1000ep_wallobs/`；不覆盖 ADR-059 及更早证据。
4. **阶段 3：多 checkpoint 选择 + 正式验收**
   - 按候选 ⑤，候选 checkpoint 用 `eval_history.json` 对齐的**实际 `ckpt_<step>.zip` 列表**（如 16830/32730/52584…），不写死「200/400/…局」；每个候选跑 20det + 10smp 护栏，按 `det_median` 选 ckpt，`det_mean` 次之，单局 max 只作诊断、不作选择依据。
   - **必须有独立 holdout**：候选选择集与最终 20 局使用不同 episode seed / split；若资源受限只能复用，必须在报告里标明最终 20 局是「验证集」并同时给出选择集与最终集的差。
   - 选定 ckpt 后跑最终 20 局 10det+10smp 冻结 eval，沿用 ADR-051 的 `s3c_pass` 门槛（smp≥45 / det≥30 / ratio≥0.75）+ escape/additive/0 重连/0 NaN/roll=0；未过如实归档，不降低门槛、不续训调权重。

### 验收标准（ADR-060 实施完成的定义）

- [ ] 阶段 0：墙特征在 ADR-059 回放上分别报告 pinned 与 near_wall 召回/误报及边界不一致样本，pinned 召回 ≥95%、误报 ≤5%；wrapper 默认关闭逐项等价；smoke 全绿；旧证据 SHA256 不变；不连 TCP。
- [ ] 阶段 1：20 局 A/B 完整（frozen_split=20、escape=0+additive、0 重连/0 NaN），预注册门槛逐项给出 pass/fail；`det_move_entropy/det_single_action_ratio/det_action_change_count/det_pinned_fraction/det_wall_hits` 全部入证据；明确标注「动作语义诊断，非 obs 验收」；未过门不进入训练。
- [ ] 阶段 2（若批准）：新根从零 1000 局完成、`move_only=true`、0 重连/0 NaN/0 roll/0 escape；reward/ent_coef 与 ADR-059 逐字一致（代码 diff 可证）；`wall` key/shape 与 extractor 同步。
- [ ] 阶段 3：多 checkpoint 对比表落盘（用实际 `ckpt_<step>.zip` 列表，每个候选 20det + 10smp，含 median/mean/max、pinned 占比与 DET 坍缩指标）；选择集与验证集 holdout 分离或明确声明复用偏差；最终 20 局 eval 如实报 `s3c_pass`，不把单局 60s 写成恢复。
- [ ] 全过程不覆盖旧证据、不删 `.workbuddy/`、不改 C# / DLL / 固定房 / 60s 截断 / 判据。

### 回滚与隔离

- 阶段 0/1 的 wrapper 默认关闭，旧行为可一键恢复；不写旧 ckpt、不改旧 eval JSON。
- 阶段 2 若采用 obs 分支，新观察空间只在新根/新环境变体中生效；旧 ckpt 仍在 ADR-059 根下可加载用于对照，不强行迁移。
- 任一阶段失败：保留该阶段日志/JSON/回放，标 FAILED 或 INCONCLUSIVE，回退到 ADR-059 末 ckpt 作基线；**不通过调权重掩盖失败**。

### 否决 / 暂缓

- ❌ 继续加 reward 惩罚权重或调 `ent_coef` 再跑 1000 局（用户明确禁止，且贴墙步 dt 已只有 45% 仍未脱离）。
- ❌ 墙边停留直接进 termination 或 reward 强罚（生存口径失真 / 新 reward hack 风险；本轮只做 additive 诊断）。
- ❌ 用末次 quick eval `det=35.16s` 或任何单局 60s 宣称 DET 恢复。
- ❌ 用末次 checkpoint 直接当最终模型（必须走阶段 3 多 checkpoint 20 局对比）。
- ❌ 改 C# / DLL / 固定房几何 / escape 判据 / `s3c_pass` 门槛来「让数字变好」。
- ❌ B1 第一版用敌人/子弹参与安全方向选择（会变成启发式避弹，动作语义归因被污染）；只读墙/房间几何。
- ❌ 在 Stage 1 结果出来前启动 Stage 2 结构重训；Stage 1 的 `wall_escape=on` 不外推为 Stage 2 的 `off` 结果。
- ❌ 把本轮 `move_only=true / roll disabled` 结论混入翻滚场景。
- ⏸ BC / 规则 bot 脱离样本：作为候选 ④ 保留，仅在 ①② 失败后另案启动。

**阶段 0 实施记录（2026-12-18，已批准并完成）**：
- 代码：`python/etg_gym/wrappers.py` 新增 `wall_distance()` / `_move_hits_wall()` / `_safe_wall_escape_dir8()` 与默认关闭的 `WallEscapeActionWrapper`；包装顺序为 `TelemetryWrapper(WallEscapeActionWrapper(DemoAActionWrapper(base)))`，`pushing_wall` 基于**实际执行动作**，additive 记录 `near_wall/wall_dist/pushing_wall/wall_escape_enabled/wall_escape_applied/wall_escape_original_move/wall_escape_effective_move`；`telemetry.py` 白名单透传；`train_ppo.py` / `eval_ppo.py` 加 `--wall-escape`（默认 off）。obs / reward / ent_coef / 动作空间 `[9,1]` / C# / DLL / 判据全未动。
- 阈值标定：在 ADR-059 正式 eval 的 5537 步回放上，`positive_pinned = local x>18.0` 共 3443 步，`near_wall = wall_dist<=0.75m` 共 3512 步；pinned 召回 **100%**、非 pinned 误报 **3.3%**、near_wall 对 pinned 精确率 **98.04%**。边界不一致样本全部在 x=17.75–17.94（未用调宽阈值换召回）。证据 `artifacts/wall_escape_smoke.json`。
- 离线验收：`scripts/wall_escape_smoke.py` **29/29 pass=true**（纯函数/几何安全方向不读子弹/默认关闭逐项等价/开启后原动作→安全动作与 info 语义/not-near 与 non-push 不干预/回放阈值/telemetry additive/旧证据哈希/无 TCP）；既有 anti_camp 19/19、antipace 20/20、coherence 25/25、move_only 11/11、roll_ablation 13/13、s3_retrain 8/8、P2/P3/P4 全绿，unittest **18/18**。未启动训练、未连 8765、未覆盖旧证据。
- Stage 1 就绪（历史记录，已执行）：在 `ckpt_214760.zip` 上跑 `--move-only --wall-escape` 20 局冻结 eval，与已有 `s3_eval_final_20ep.json` 基线同口径对比；Stage 1 已执行且未过门，Stage 2/3 未授权。

**阶段 1 实施与结果（2026-12-18，动作语义诊断完成，❌ 未过预注册门槛）**：
- 命令：`eval_ppo.py --ckpt ckpt_214760.zip --move-only --wall-escape --episodes 20`，exit=1（未达标正常信号）；`artifacts/adr060_wall_escape/s3_eval_wall_escape_20ep.json` + 回放 `sessions/eval_wall_escape_20ep/20261218_074714_193424/`。frozen_split=20、escape=0+additive、all_fixed、0 重连 / 0 NaN / 0 roll，death_rate=1.0。
- 只读分析：`scripts/wall_escape_ab_diagnosis.py` → `artifacts/adr060_wall_escape/adr060_stage1_ab_diagnosis.json`，与 ADR-059 基线同口径对比。
- **行为层有效**：确定性 pinned 步占比 **67.01%→32.67%**、near_wall 占比 67.40%→59.86%；贴墙命中 **42→21（-50%）**；wrapper 实际改写 729（det）+236（smp）步。
- **性能层失败**：`det_median` **17.455→17.515s（+0.34%）**，`det_mean` 21.805→18.679s，`smp_mean` 21.106→18.577s（**-11.98%**），`det_max` 60→29.22s（单局掩盖消失）。总命中未下降：det 47→49、smp 50→50；**非墙带命中 det 5→28、smp 9→28**——伤害从右墙搬到场内，并未减少。
- **DET 坍缩指标**：`det_move_entropy` 0.9783→1.172，`det_single_action_ratio` 0.6449→0.5209，`det_action_change_count` 8.9→40.8，执行动作 single-action ratio 0.3971。argmax 坍缩与贴墙确实缓解，但没有转化为存活。
- **预注册门槛 2/4 pass，整体 `false`**：det_median +30% ❌（+0.34%）、pinned<20% ❌（32.67%）、贴墙命中减半 ✅、smp 退化≤10% ❌（-11.98%）。按 ADR-060「过门才允许讨论 Stage 2」，**Stage 2 / Stage 3 不自动启动、不加 reward 权重、不重训**；需用户基于本结果重新决策。

**Stage 1 后只读诊断：伤害搬场（2026-12-18，用户选择先诊断）**：
- 证据：`scripts/damage_relocation_diagnosis.py` → `artifacts/adr060_wall_escape/damage_relocation_diagnosis.json`。只读两份 eval JSON + 20+20 回放；不连 TCP、不改 reward/obs/动作、不训练。
- **伤害搬到右墙内侧而非消失**：非 pinned 命中 det 5→28、smp 9→28；其中 **47/56** 发生在 local x≥12 的右半场，`x4-y1/y2` 两个格桶占 41/56；平均 local x 7.34→15.59。
- **脱离方向缺乏威胁信息**：wrapper 改写 952 步，改写后 3 步内命中 80 次（**8.4%**），而全程命中率 99/4998≈2.0%，即改写步后续命中风险约 **4.24×**；47 次右半场非墙命中中 35 次发生在最近一次改写后 3 步内。命中前一行最近弹幕均值约 **0.8m**（接近玩家半径 0.5 + 弹幕半径 0.188），来源判为弹幕接触 25 / 未知 31 / 敌人 0。
- **结论**：ADR-060 的纯几何脱离把策略推离右墙，但推入了右墙内侧的弹幕通道；「安全方向」只看墙不够。下一步不应继续加 reward 权重，而应让脱离决策看见弹幕/敌人威胁，或让策略 obs 显式表达威胁；Stage 2 原方案（只加 wall obs）尚无充分依据。

## ADR-061 威胁感知脱离：让墙边脱离决策看见弹幕/敌人（已批准；Stage A ✅ / Stage B INVALID / INCONCLUSIVE）

- **日期**：2026-12-18　**状态**：已批准；Stage A ✅（离线 21/21）、Stage B 首次 INTERRUPTED、重跑完整但 **INVALID / INCONCLUSIVE**（威胁评分实机恒为零，raw obs 形状不匹配）；**Stage C 未批准**，修复复验见 ADR-062。　**前置**：ADR-060 Stage 1 未过门 + 伤害搬场只读诊断。
- **背景**：见上方 Stage 1 与伤害搬场证据。核心事实：几何安全方向使贴墙命中减半，却把伤害搬到 x≥12 的右半场；改写步后续 3 步命中率是全程 4.24×；命中前弹幕距离约 0.8m。
- **问题定义**：B1 第一版刻意只看墙/房间几何以避免归因污染；现在数据已证明「只看几何」本身是失败点——脱离方向没有排除弹幕通路，策略 obs 也没有显式威胁信号。
- **候选方向**：
  1. **威胁感知 wrapper（推荐先做 A/B）**：在几何候选方向上叠加弹幕/敌人风险评分（如最近弹幕距离、`closing`/TTI、目标格附近弹幕数），选择“非墙且威胁最低”的方向；仍是 action semantics，旧 ckpt 可加载，不需要训练。additive 记录威胁评分与被选方向。
  2. **obs 显式威胁 + 墙特征**：新增 `wall` 3 维（ADR-060 已定）之外，再加 `threat` 标量组（最近弹幕距 / 最近敌人距 / 2m 内弹幕数 / TTI 或 closing）；旧 ckpt 不兼容，必须从零训练。
  3. **两者组合**：先用威胁感知 wrapper 做 20 局 A/B 过门，再从零训练带 `wall+threat` obs 的策略；训练和正式 eval 都同时报 with/without wrapper。
  4. **BC / 规则 bot 威胁脱离样本**：候选保留，成本最高，仅在 1/3 失败后启用。
  5. **维持纯几何 wrapper 作为部署动作语义**：❌ 已被 Stage 1 数据否决——贴墙改善但存活与总命中都没改善。
- **推荐路径（需批准才做）**：
  1. 阶段 A（离线）：基于 Stage 1 回放标定威胁评分；要求“改写后 3 步命中率”相对 8.4% 明显下降，且不把策略赶回右墙带。
  2. 阶段 B（A/B）：在当前 `ckpt_214760.zip` 上跑 20 局冻结 eval，wrapper on vs ADR-060 几何版 / ADR-059 基线；门槛必须包含**总命中下降**与 `det_median` 提升，不能只看 pinned 或贴墙命中。
  3. 阶段 C（结构训练，仅过门后）：新根从零 1000 局 move-only，obs 加 `wall+threat`，reward / ent_coef 冻结；多 checkpoint 20det + 10smp 选择，最终 20 局验收。
- **不做**：不加 reward 权重或 `ent_coef`；不在未批准前改生产代码 / 训练；不覆盖 ADR-059/060 证据；不改 C# / DLL / 固定房 / 60s 截断 / 判据。

**阶段 A 实施记录（2026-12-18，已批准并完成）**：
- 代码：`WallEscapeActionWrapper` 增 `threat_aware=False` 开关；开启后用几何安全候选 + 弹幕/敌人风险评分选方向（`THREAT_LOOKAHEAD=0.75m`、`BULLET_REF=2.0m`、`BULLET_WEIGHT=1.5`、`ENEMY_REF=3.0m`、`ENEMY_WEIGHT=0.25`、`TTI_HORIZON=0.75s`）。默认关闭时 ADR-060 几何行为逐项不变；`--threat-aware` 需搭配 `--wall-escape`，train/eval 均默认 off。additive 增 `threat_aware_enabled/threat_score_original/threat_score_selected/threat_bullets_near/threat_nearest_bullet`，telemetry 白名单同步。obs / reward / ent_coef / 动作空间 `[9,1]` / C# / DLL / 判据未动。
- 离线标定：ADR-060 Stage 1 回放中 965 个改写步，威胁感知方向与几何方向有 **17.82%** 不同；选定方向的平均弹幕风险 **0.1437→0.1060（-26.29%）**；**16.89%** 步严格更低风险；选定方向进入墙格 **0** 次。证据 `artifacts/threat_aware_smoke.json`。
- 离线验收：`threat_aware_smoke` **21/21**；既有 anti_camp/antipace/coherence/move_only/roll_ablation/s3_retrain/wall_escape/P2/P3/P4 全绿，unittest 18/18；旧证据 SHA256 不变；无 TCP、无训练、无游戏控制。
- 阶段 B 就绪：在当前 `ckpt_214760.zip` 上跑 `--wall-escape --threat-aware` 20 局冻结 eval，与 ADR-059 基线及 ADR-060 几何版同口径对比；门槛必须看**总命中下降**与 `det_median` 提升，不只看 pinned。

**阶段 B 首次尝试（2026-12-18，INTERRUPTED / INCONCLUSIVE）**：
- 命令已执行但 exit=1：`RuntimeError: TCP observation failed: timed out`，发生在 `EtgGymEnv.reset()` 第一局之前；未写 eval JSON、未写回放，因此**没有任何策略结论**。证据 `artifacts/adr061_threat_aware/stage_b_interrupted.json`。
- 前置检查通过：游戏 PID 3900 `EtG.exe` 存活，8765 仅服务端监听，日志仍是 canonical 固定房 `fixed=True escape=0 fallback=none base=(263,6) dims=(20,20)`，无其它 train/eval 进程。
- 失败后只读探针：`EtgClient` 能 TCP 连接并发出 `reset=1 seq=1`，但 3 秒内收不到任何 observation/reset ack；日志只有反复 `TCP client connected / disconnected`。判断为游戏侧未处理控制/未发观测（可能暂停、失焦或未处于可 reset 状态），不是 wall/威胁评分逻辑问题。
- 处置：不重试循环、不改 reward/obs/动作、不启动训练；待用户确认游戏处于可交互固定房后，从零重跑同一条 Stage B 命令。旧的 INTERRUPTED 证据保留，不覆盖。

**阶段 B 重跑（2026-12-18，环境正常；结果 INVALID / INCONCLUSIVE，不是有效策略结论）**：
- 用户确认游戏恢复后按原命令重跑，exit=1 为通用 S3-C 性能门未过的正常信号；20 局冻结 split、`frozen_split=true`、`all_episodes_fixed=true`、`room_escape_count=0`、0 重连 / 0 NaN / 0 roll。新证据 `artifacts/adr061_threat_aware/s3_eval_threat_aware_20ep.json` + `sessions/eval_threat_aware_20ep/20261218_080903_456164/`；旧 INTERRUPTED 证据未覆盖。
- 表面指标：`det_median=17.535s`，相对 ADR-059 基线 17.455s 仅 **+0.46%**，相对 ADR-060 几何版 17.515s 仅 **+0.11%**；`det_mean=17.3148s`（基线 21.805s，-20.6%）、`smp_mean=19.5526s`（基线 21.106s，-7.36%）、`death_rate=1.0`、`det_max=19.432s`（60s 单局掩盖消失）、`det_move_entropy=1.1698`。
- 同口径回放（`scripts/wall_escape_ab_diagnosis.py` → `artifacts/adr061_threat_aware/adr061_stage_b_ab_diagnosis.json`）：det pinned 67.01%→35.83%、贴墙命中 42→13（-69.0%）；但**总命中 97→99**（det 47→49、smp 50→50），相对几何版 pinned 32.67%→35.83%、总命中 99→99 均无改善。伤害搬场对比（几何→威胁）显示非 pinned 命中 **56→71**（det 28→36、smp 28→35），改写后 3 步命中率 8.40%→8.33%，基本不变。按预注册门槛，**总命中下降 ❌、det_median 实质提升 ❌**，即使按表面值也已失败。
- **使 Stage B 无效的根因**：实机 raw obs 中弹幕是 `projectiles={"items":[...]}`，敌人是 `room.enemies`；但 `_point_threat()` 直接 `for bullet in raw.get("projectiles") or []`、`for enemy in raw.get("enemies") or []`，遍历 dict 只会得到键 `"items"`，全部元素在 `bullet["x"]` 处被 `TypeError/KeyError` 跳过。因此弹幕风险与敌人风险**恒为 0**，开启 `--threat-aware` 实际退化为几何内移同义选择器（仅 tie-break 形式不同），并非威胁感知。
- 直接证据：Stage B 5014 个 step 中 `threat_aware_enabled_steps=5014`、`wall_escape_applied_steps=1016`，但 `steps_with_bullets_near=0`、`steps_with_nearest_bullet=0`；回放中实际 4130/5034 行有 1–4 枚弹幕。新增只读诊断 `scripts/threat_aware_stage_b_diagnosis.py` → `artifacts/adr061_threat_aware/adr061_stage_b_threat_diagnosis.json`：把回放扁平行按实机 raw 形状重包后，**1015 行原本可见的弹幕风险全部丢失**；例 episode 1 seq 44：扁平输入 `bullet_risk=0.2023 / nearest=1.595m`，raw 形状输入 `bullet_risk=0 / nearest=99`。`applied_score_higher=1016/1016` 只反映“原动作向外、选取向内”的几何分提升。
- Stage A 的 -26.29% 标定用的是**已扁平化的遥测回放行**（`projectiles` 为 list），smoke 的纯函数夹具也是 list；telemetry 夹具虽单独包成 `{"items": [...]}` 但只测透传，未测 wrapper 读取路径。因此 21/21 smoke 未覆盖实机 raw 形状，不能作为 `--threat-aware` 实机生效的证据。
- 处置：**不把 Stage B 解释为“威胁策略失败”**，也不启动 Stage C；不改 wrapper 生产代码、不改 reward/ent_coef/obs/动作空间/C#/DLL/判据、不重训。本轮只新增诊断脚本与只读 JSON（另给 `damage_relocation_diagnosis.py` 增加可选 label/stage 参数以避免误标证据）。修复与复验必须先行 ADR 与用户批准。

## ADR-062 威胁感知 raw obs 形状修复与重新验收（已批准；Stage 0/A′ ✅ / Stage B′ ❌ 未过结果门）

- **日期**：2026-12-18　**状态**：用户已批准并完成 Stage 0 ✅ / A′ ✅ / B′ ❌ 未过预注册结果门（威胁语义生效，但总命中 97→99、`det_median` +15.76% < +30%）；整体 `pass=false`，部分改善，**不进 Stage C**。已修 wrapper 读取兼容（默认仍关闭），未改 reward / ent_coef / obs / 动作空间 / C# / DLL / 判据，未重训。
- **问题**：ADR-061 Stage B 实机中威胁评分恒为零，根因是 `_point_threat()` 假设 `projectiles`/`enemies` 为顶层 list，与 `env.last_raw_obs` 的真实容器形状不一致；Stage A 标定也不具备实机形状覆盖。
- **候选方向**：
  1. **归一化读取（推荐）**：在 `_point_threat()` 内新增纯函数读取器，`projectiles` 同时接受 list 与 `{"items":[...]}`；敌人优先读 `room.enemies`，兼容顶层 `enemies`。不改 obs/reward/动作空间，旧 ckpt 仍可加载；开启后动作语义会真正改变，必须重新做 A/B。
  2. 在 `EtgGymEnv` / wrapper 边界统一扁平化 raw obs：改动面更大，可能影响遥测/回放一致性，不推荐。
  3. 只改 Stage A 标定口径但保持生产 wrapper 不变：❌ 不能修复实机失效。
- **预注册验收（已批准并执行）**：
  - 阶段 0：新增 live-shape 单测/smoke，断言扁平行与 `{"items":...}` 重包行得到相同 `bullet_risk`；断言 `threat_bullets_near>0` 与 `threat_nearest_bullet>=0` 在含近弹夹具中真实出现；旧证据 SHA256 不变；不连 TCP / 不训练。
  - 阶段 A′：用 live-shape 输入重跑回放标定，报告方向改变率、平均弹幕风险下降、严格更低风险比例、选入墙格数；与 ADR-061 Stage A 的旧数并列，不覆盖旧证据。
  - 阶段 B′：仅在 Stage 0/A′ 通过后，用同一 `ckpt_214760.zip` 跑新根 `artifacts/adr062_threat_fix/s3_eval_20ep.json`，20 局冻结 eval；门槛仍为**总命中下降 + det_median 实质提升**，并同时报 pinned / 贴墙命中 / 非墙带搬场 / DET 坍缩指标。
  - 不得用 ADR-061 Stage B 的零威胁结果代表威胁感知效果；不得直接进 Stage C（`wall+threat` obs 从零重训）或调 reward / `ent_coef`。
- **不做**：不改 C# / DLL / 固定房 / 60s 截断 / S3 判据；不覆盖 ADR-060/061 旧证据；不在未批准前跑实机或训练。

**ADR-062 实施记录（2026-12-18，用户已批准；阶段 0 / A′ / B′ 全部完成，B′ 未过结果门）**：
- **代码**：`python/etg_gym/wrappers.py` 新增纯函数 `_projectile_items()` / `_enemy_items()`，`_point_threat()` 改为从这两个读取器取数：`projectiles` 接受 list 与 `{"items":[...]}`，敌人优先 `room.enemies` 并兼容顶层 `enemies`。`threat_aware` 默认仍关闭；reward / ent_coef / obs / 动作空间 `[9,1]` / C# / DLL / 判据未动。
- **阶段 0**：`scripts/threat_aware_smoke.py` 增 `--out` 以避免覆盖旧证据，新增 3 项 live-shape 断言（bullet_risk 等价、`bullets_near>0`、`room.enemies` 可见）。新根 `artifacts/adr062_threat_fix/threat_aware_smoke.json` **24/24 pass**；旧 `artifacts/threat_aware_smoke.json` 与 ADR-060/061 旧证据 SHA256 不变；unittest 18/18 通过；无 TCP / 无训练。
- **阶段 A′**：新增 `scripts/adr062_live_shape_calibration.py` → `artifacts/adr062_threat_fix/adr062_stage_a_prime.json` **pass**：965 改写步，live-shape 与扁平行评分一致率 100%，方向改变 17.82%、严格更低弹幕风险 16.89%、平均弹幕风险 0.1437→0.1060（-26.29%）、选入墙格 0；与 ADR-061 Stage A 旧数逐项一致（首次修敌人容器时曾得 93.26% 等价，修正 `room.enemies` 搬运后为 100%）。这证明修复后实机 raw 形状的评分与离线标定一致。
- **阶段 B′（2026-12-18，20 局冻结 eval 完成；威胁语义生效但预注册结果门未过）**：同一 `ckpt_214760.zip` + `--move-only --wall-escape --threat-aware`，新根 `artifacts/adr062_threat_fix/s3_eval_20ep.json`；20 局 `frozen_split=true`、`all_episodes_fixed=true`、`room_escape_count=0`、0 重连 / 0 NaN / 0 roll、`death_rate=1.0`。`det_median=20.2065s`，相对基线 17.455s **+15.76%**、相对几何版 17.515s **+15.37%**；`det_mean=20.4557s`（基线 21.805s）、`smp_mean=20.5392s`（基线 21.106s）、`det_max=24.723s`、`det_move_entropy=1.1479`、`det_smp_ratio=0.9959`。
- **威胁语义确实生效**：B′ 回放 5642 步中 `threat_aware_enabled=5642`、`wall_escape_applied=1287`，`steps_with_bullets_near=540`、`steps_with_nearest_bullet=1097`；`raw_shape_probe` 1187 行原本有弹幕风险的行在 raw 形状下丢失 **0** 行（ADR-061 是 1015/1015 丢失）。证据 `artifacts/adr062_threat_fix/adr062_stage_b_prime_threat_diagnosis.json`。
- **同口径回放**：det pinned 67.01%→39.88%、贴墙命中 42→24；但**总命中 97→99**（det 47→49、smp 50→50），相对几何版总命中 99→99。伤害搬场几何→B′：非 pinned 命中 56→54（det 28→25、smp 28→29），改写后 3 步命中率 8.40%→6.63%。DET 单动作比 0.6449→0.5326、方向变化 8.9→41.6、有效单动作比 0.3489。证据 `adr062_stage_b_prime_ab_diagnosis.json` + `adr062_stage_b_prime_damage_vs_geometry.json`。
- **结论**：`scripts/adr062_stage_b_gate.py` → `artifacts/adr062_threat_fix/adr062_stage_b_prime_verdict.json`：`threat_semantics_active ✅`、`total_hits_down_vs_baseline ❌`（97→99）、`det_median_gain_ge_30pct_vs_baseline ❌`（+15.76% < +30%），整体 `pass=false`。这是**真实威胁感知下的部分改善**（存活中位数与伤害搬场均好于零威胁的 ADR-061 Stage B），但没有达到预注册结果门槛；**不得宣称成功，不得进入 Stage C，不得调 reward / `ent_coef`**。后续方向需用户基于本负/部分结果另行决策。

---

## ADR-063 训练路线转向 human demonstration：绕圈只作下界，不做范式

- **日期**：2026-12-18　**状态**：已采纳方向（用户确认“以本人手操一次为核心”；实现另行批准）；**本轮只写文档，不写代码**；**前置**：ADR-055（move-only）、ADR-059（方向一致性）、ADR-060~062（墙/威胁 wrapper 未过门）。
- **背景 / 用户澄清**：
  1. 采用 move-only 的原因：之前训练中 roll 没有学会“用无敌帧躲子弹”，更多被当作转向/加速位移；所以先移除 roll 是合理的消融。
  2. 绕圈是“最差的期望通过策略”，但把它当范式会教出固定周期运动，不是目标策略；它最多用作 worst-case 可行下界。
  3. 用户本人手操是更可靠的专家信号；需要以 human demo 为核心。
  4. ADR-062 B′ 仅部分改善，`pass=false`，Stage C 未获授权；继续加 reward/wrapper 没有证据支持。
- **决定**：
  1. **绕圈只做 lower bound，不做 BC 专家/PPO 目标**；绕圈 bot 结果只标记为可行性探针，不混入 human 数据。
  2. **Human demonstration 为核心**：采集用户手操的 `raw obs + action + timestamp + episode + terminal`，15Hz 对齐；建议 5–10 局，成功与失败都保留。
  3. **一次手操只作可行性/参考**，不单独做完整 BC；需要多局覆盖墙边/中央/受击/失败状态。
  4. **先定 action 空间**：若 Demo A 仍为 move+roll，human 数据允许 roll；若永久 move-only，human 禁止 roll；两套数据不混。
  5. **训练路线**：human baseline → BC 预热 → DAgger/human corrections → PPO 微调；PPO reward 先保持 ADR-057 anti-camping，不叠 coherence/wall/threat 额外惩罚。
  6. **课程**：1 敌 → 2 敌 → 3 敌（或 20–30s → 60s）；多 checkpoint 用 20det+10smp 护栏，按 `det_median` 选择，不以单局 60s 判断。
  7. **先不启动**：Stage C、1000 局 shaped run、reward/ent_coef 调整均不自动执行；human 数据采集/BC 方案另行批准。
- **理由**：现有数据表明 PPO 的探索/策略先验不足（SMP 近随机、DET argmax 反复锁动作），而人手操能直接提供“躲弹/脱离墙/使用 roll”的状态—动作先验；BC+DAgger 比继续堆奖励/几何 wrapper 更直接。
- **后果**：
  - 新增 `docs/20-tasks/S3-human-demo.md`（数据采集、BC/DAgger、课程、验收）；
  - `NEXT.md` 当前任务改为 human demo 路线；Stage C 明确冻结；
  - `STATE.md` / `SESSION_LOG.md` / `GLOSSARY.md` / `README.md` 同步。
- **否决的替代**：
  - 绕圈当 BC 专家/训练范式（用户明确反对：会教出固定周期，不是好躲避）；
  - 一次手操直接当完整 BC 数据集（覆盖窄、过拟合）；
  - 继续 Stage C 或继续加 reward/wrapper（ADR-060~062 未过门，缺少依据）；
  - 混用 move-only 与 move+roll 数据（动作语义不一致）。

---

## ADR-064 Human demo 阶段 0：move-only teleop 记录器（离线 ✅ / 实机 ❌ INVALID）

- **日期**：2026-12-18　**状态**：用户已通过四项选择批准阶段 0；**仅 move-only / 5 局达标制 / 本轮只做记录器 / 跳过绕圈 bot**。离线阶段 0 ✅（9/9 smoke、18/18 unittest）；**实机采集 ❌ INVALID / FAILED**（双窗口焦点互斥 + TCP 强制输入覆盖 + 黑屏复现），两局全零动作数据作废、不得作为 BC 数据。修复方向由 ADR-065 接手。前置 ADR-063。
- **用户人工指导的四项决策**：
  1. **动作空间仅 move-only**：human 数据采用 `[9,1]` 语义，动作记录为 `[move, 0]`，roll 恒为 0；不与 move+roll 数据混用。
  2. **5 局达标制**：采集 5 局，至少 **3 局成功**（60s timeout、`death_delta=0`、`fixed=true`、`escape_count=0`）、**至多 2 局失败**（死亡或主动放弃）；`interrupted` / `invalid_arena` 不计成功，且使门槛失败。**（原始草案误写为“至少含 2 局失败”，已由 ADR-066 按用户澄清修正为“至多 2 局失败”。）**
  3. **本轮只做记录器**：实现 15Hz teleop 记录器与离线 smoke，不写 BC / DAgger / PPO，不启动训练或正式 eval。
  4. **跳过绕圈 bot**：本轮不实跑 lower bound；ADR-063 中的定义保留，结果不混入 human 数据。
- **决定**：
  1. 用 `EtgGymEnv → DemoAActionWrapper(move_only=True) → HumanInfoWrapper → TelemetryWrapper(SessionRecorder)` 链路；策略侧动作始终是 `[move, 0]`，C# 侧控制向量中 roll 恒 0。
  2. 每个决策步记录 `episode / step / timestamp / seq / raw obs 等价数据 / action / reward / damage / hp / done / reason / outcome`；additive 字段为 `demo_source=human`、`demo_move`、`demo_roll_forced=0`、`demo_timestamp_wall`、`demo_outcome_hint`。raw obs 等价数据沿用 P1 `pack_step` 的 `player/room.walls/enemies/projectiles`，与回放/BC 读取路径一致。
  3. 输出新根 `artifacts/adr064_human_demo/sessions/<stamp>/`，汇总 `artifacts/adr064_human_demo/human_demo_summary.json`；不覆盖 ADR-059~063 任何证据。
  4. `human_demo_summary.json` 必须显式给出 5 局逐局 outcome 与 `gate.pass`；只有 `episodes==5 && failures>=2 && successes>=3 && no_interrupted && no_invalid_arena` 才允许进入下一步 BC 方案讨论。
- **不做**：不改 reward / `ent_coef` / obs / 动作空间 / C# / DLL / 固定房 / 60s 截断 / S3 判据；不把一次手操当完整 BC 数据；不自动进入 Stage C；不覆盖旧证据。
- **验收（阶段 0）**：`scripts/human_demo_smoke.py` 需覆盖键位→Dir8 映射、move-only 动作永远 roll=0、局分类（success/failure/interrupted/invalid_arena）、gate 计算、JSONL schema 与 additive 字段、旧证据 SHA256 不变；`unittest` 与既有 smoke 不回归。

**阶段 0 实施记录（2026-12-18，✅ 完成）**：
- **代码**：新增 `python/etg_gym/human_demo.py`（纯键位映射、局分类、gate、additive info、`HumanInfoWrapper`）、`scripts/record_human_demo.py`（pygame 15Hz 手操窗口、move-only `[move,0]`、Enter/Space/Esc 控制）、`scripts/human_demo_smoke.py`；`telemetry.py` 白名单 additive 透传 ADR-064 字段。未改 reward / `ent_coef` / obs / 动作空间 / C# / DLL / 判据。
- **实机记录协议**：`EtgGymEnv → DemoAActionWrapper(move_only=True) → HumanInfoWrapper → TelemetryWrapper(SessionRecorder)`；策略动作 `[move,0]` 被原样记录，C# 控制向量 roll 恒 0。输出新根 `artifacts/adr064_human_demo/sessions/<stamp>/`，汇总 `human_demo_summary.json`（不覆盖旧证据）。
- **离线验收**：`scripts/human_demo_smoke.py` **9/9 pass**（13 项键位映射、9/9 动作无 roll、gate 正反例、四类 outcome、JSONL schema、旧证据哈希不变），证据 `artifacts/adr064_human_demo/stage0_smoke.json`；`unittest` **18/18**；无 TCP / 无游戏控制 / 无训练。
- **下一步**：原计划等待用户在 canonical 固定房手操 5 局；实机验证失败，见下方记录，改由 ADR-065 接手。

**实机采集实施记录（2026-12-18，❌ INVALID / FAILED）**：
- **两次运行**：`n67gee`（2m11s，`episodes=[]`、`successes=0`、`failures=0`，summary 正常写出且 `gate.pass=false`）；`OcyWbk`（3m47s，用户报告焦点冲突后由用户要求中止，落 `sessions/20261218_093446_283462/` 的 `episode_0001.jsonl`(75 行) / `episode_0002.jsonl`(78 行) / `meta.json`）。
- **根因 1 — TCP 强制输入覆盖真人键盘**：`game/EtgGym/Plugin.cs:1606-1610 ApplyTcpAction` 每个 TCP tick 都 `player.usingForcedInput = true; player.forcedInput = Dir8(action.Move)`。记录器在全零按键时发 `[0,0]`，等于每帧把人物移动向量强制清零，**游戏窗口里的真实 WASD 被覆盖**。两局回放 `action_distribution={(0,0):75/78}`、`nonzero_action_steps=0`、`demo_move` 全 0，玩家 `x` 仅 `{274.25, 274.313, 274.375}`、HP 3.0→0.5（被弹幕打），与"人物不动"一致。
- **根因 2 — 双窗口焦点互斥**：pygame 窗口获得焦点才能收键，但游戏随即失焦、看不到弹幕且触发失焦暂停；游戏窗口有焦点则 pygame 收不到键、动作全零。ADR-029c 的 `FocusPausePatch`（`Plugin.cs:1991-2009`）只在 `TrainingEnabled`（TCP 连着）时拦失焦暂停，`TrainingMode=OFF reason=tcp-disconnect` 后失效。
- **根因 3 — 黑屏复现**：`BepInEx/LogOutput.log` 刷屏 `[pix:tick] fade=0.000 sat=0.000 paused=True focusField=False ts=0.00 overridePause=True`（ADR-031 黑屏态），并出现 `[pix:focus-gained] fade=0.000 sat=1.000 paused=False ts=1.00`（游戏在跑但世界黑，fade 未恢复）。
- **判定**：离线 9/9 smoke 只覆盖纯键位映射/分类/gate，**未覆盖实机输入注入与焦点语义**；阶段 0 实机验收不成立。两局全零动作数据**作废**，不得进入 BC；证据 `artifacts/adr064_human_demo/stage0_live_invalid_diagnosis.json`（只读诊断，旧证据未覆盖）。
- **用户人工指导（失败后）**：选择「C# 侧采集真人输入」为修复方向，并要求「先写 ADR-065 再动代码」；本轮不改代码、不重跑、不训练。

---

## ADR-065 Human teleop 改为 C# 侧采集真人输入（已批准；阶段 0 ✅ 离线完成，待实机）

- **日期**：2026-12-18　**状态**：用户“做吧”**已批准**（2026-12-18），4 项细节按推荐默认拍板（见文末「已拍板细节」）；阶段 0 离线 smoke **13/13**、unittest 18/18、旧 smoke 回归全绿；C# 已编译（DLL SHA256 `e19eba5f…`），待用户关闭游戏后部署 + 实机 Stage 1 探针 / Stage 2 5 局。前置 ADR-064 实机 INVALID + 用户两项选择（修复方向 = C# 侧采集真人输入；边界 = 先写 ADR 再动代码）。
- **目标**：让用户在**游戏窗口本尊**里正常 WASD 手操、画面正常、焦点不被抢，由插件在游戏内直接读取真人输入并随 15Hz obs 一起发布；Python 侧退化为**只读观测记录器**，不再注入任何动作。
- **为什么改 C# 侧**：ADR-064 的死结是「焦点在 pygame 窗口 → 游戏失焦黑屏；焦点在游戏窗口 → 收不到键 + TCP 把人锁死」。只有把输入采集放进游戏进程才能同时满足「游戏保持焦点」与「拿到真人动作」。全局键盘钩子虽不改 C#，但仍需 Python 注入同样的动作到 TCP，会被 `ApplyTcpAction` 的 `usingForcedInput` 语义覆盖真人手感（且 15Hz 量化 + 输入注入时序难以与原生一致），用户明确选择 C# 侧旁路。

### 拟议设计（须在批准后才实现）

1. **新增 opt-in 模式 `HumanTeleop`**（默认 OFF，配置或 TCP 协商二选一，ADR 里先钉死为「配置开关 + 连接期协商」，不得隐式打开）：
   - `HumanTeleop=ON` 时 `TickTcp` **不调用** `ApplyTcpAction`，且不设置 `usingForcedInput` / `forcedInput`（`ClearTcpAction` 仅在切换出该模式时调用一次）；`CurrentInputState` 交还游戏输入系统。
   - `HumanTeleop=OFF` 时 `TickTcp` / `ApplyTcpAction` / `ClearTcpAction` / `FocusPausePatch` / `RestoreTrainingRenderState` 行为**逐字不变**，旧训练 / eval / ADR-060~062 回放链路与旧 checkpoint 全部兼容。
2. **读真实输入**：`BraveInput.GetInstanceForPlayer(player.PlayerIDX).ActiveActions.Move`（`PlayerTwoAxisAction`，含 `X`/`Y`，见 `decompiled/types/BraveInput.cs:253`、`GungeonActions.cs`），在决策钟 tick 采样连续向量并量化为 **Dir8**（与 `Dir8()` 同一枚举）；同时读 `DodgeRollAction` 作为 roll 事件。
3. **additive obs 字段**（`BuildObservation` 维持 `version=2`，沿用 ADR-051 `fixed`/`escape_count` 的 additive 惯例，旧消费者不受影响）：
   - `human_active`（模式生效）、`human_move`（Dir8 0–8）、`human_move_x` / `human_move_y`（原始连续向量，便于核对量化误差）、`human_roll`（0/1，move-only 下**必须恒 0**，非 0 直接标记该步无效）、`human_episode`、`human_step_seq`、`human_timestamp_unix`。
   - 记录 `seq` / `frame` / `time` 已有字段不动；`last_action_seq` 在该模式下语义为「最后一次观测客户端 ack」，需在 ADR 里写死而不是复用训练语义。
4. **Python 侧只读记录器**：新增 `--human-observe`（或独立脚本），只连接 8765、接收 obs、把 `human_move` 作为**观测到的专家动作**写入 JSONL；**不调用 `send_action`**（或仅发空 ack 且 C# 侧在该模式下显式忽略）。`SessionRecorder` / P1 `pack_step` schema 不变，additive 字段经 `telemetry.py` 白名单透传。复用 ADR-064 的 `demo_*` additive 语义并补 `demo_move_origin=game_input`，避免与旧全零数据混淆（旧数据仍作废）。
5. **模式边界与渲染**：游戏窗口保持焦点，不启动 `keep_etg_focus.ps1`；`TrainingEnabled` / watchdog / timescale 在 human 模式下的取值必须写死（建议 `TrainingEnabled=ON` 以保留 `FocusPausePatch` 与 ADR-031 入场复位，`_configuredTimescale=1` 保证 1x 真实手操）；日志显式打印 `[MODE] HumanTeleop=ON/OFF reason=...` 便于归因。
6. **采集口径不变**：仍为**仅 move-only / 5 局达标制**（≥3 局 60s 无 escape、≤2 失败；见 ADR-066 修正）/ 跳过绕圈 bot / 本轮不写 BC 骨架；`outcome` 四类分类与 `gate` 沿用 ADR-064 定义。新增一条硬门槛：**`human_roll` 全 0** 且 **`nonzero_action_steps>0`**，否则该局判 `invalid`、不得计入成功。

### 预注册验收（批准后才执行）

- **阶段 0 离线**：C# 侧 Dir8 量化纯函数（可用独立脚本对拍）、obs additive schema、Python 只读记录器 JSONL、`gate` 正反例、`human_roll!=0` 拒绝、旧证据 SHA256 不变；不连 TCP、不控游戏。
- **阶段 1 实机语义**：部署 DLL 后先做 **1 局可行性探针**，确认 `fade=1 / paused=False / ts=1`、游戏窗口始终有焦点、`human_move` 分布非全零、玩家坐标确实随真人按键移动、`human_roll=0`；不达成就停，不进入 5 局。
- **阶段 2 正式采集**：5 局，沿用 ADR-064 gate；同时报告 `human_move` 分布、`nonzero_action_steps`、逐局 outcome、`escape_count`、重连/NaN、`[pix:tick]` 稳态。
- **门槛**：阶段 0 全绿 → 阶段 1 探针通过 → 阶段 2 `gate.pass=true` 才允许讨论 BC；任一不满足如实归档负结果。

### 不做 / 硬约束

- 不改 reward / `ent_coef` / 训练 obs 空间 / 动作空间 / 固定房 / 60s 截断 / S3 判据；不写 BC / DAgger / PPO，不启动训练或正式 eval。
- 不改 `FocusPausePatch` / watchdog / `RestoreTrainingRenderState` 在训练态下的既有行为；不覆盖 ADR-060~064 任何证据。
- 不自动进入 Stage C；阶段 2 过门后仍需单独批准 BC 方案。
- **本 ADR 未经批准前不修改任何 C# / Python 生产代码、不部署 DLL、不重跑实机**。

### 已拍板细节（2026-12-18 用户“做吧”批准，按推荐默认）

1. **开关形式 = TCP 连接期协商**：action JSON 新增 `"human": 1` 字段（默认缺省/0）；Python 只在 human_teleop=True 时发送该键，训练/eval payload 逐字节不变；C# `TcpServer.OnActionLine` 解析后写日志 `[MODE] HumanTeleop=ON/OFF reason=tcp-human`，断连/训练态关闭时自动复位。
2. **`TrainingEnabled` 在 human 模式下保持 ON**（TCP 连着即 ON）：保留 `FocusPausePatch`、watchdog 与 ADR-031 入场复位；但新增两条 human 专用约束——`ActiveTimescaleTarget` 在 human 模式强制 **1x**（忽略 cfg 的 2x），`TickFocusKeeper` 在 human 模式 **直接 return**（不抢用户焦点）。
3. **量化**：连续向量 `human.x/human.y` 原值随 obs 发布；Dir8 按 45° 扇区最近邻量化，**死区 `HumanDeadzone = 0.20`**（`x²+y² < 0.2²` → 0），边界含等号（0.2,0 → 3）；Python `quantize_move()` 与 C# `QuantizeDir8()` 同公式对拍。量化误差自然上限为半扇区 22.5°（等价向量误差 ≤ 0.39），不在记录器里额外拒绝，只报告 `human.x/y` 与 `human.move`。
4. **阶段 1 探针复用 canonical 固定房 + 3 敌配置**（seed 20261108、base=(263,6)、dims=(20,20)）；探针 = 1 局实机 15Hz 观测检查（`fade=1/paused=False/ts=1`、焦点在游戏窗口、`human.move` 非全零、玩家坐标随按键移动、`human.roll=0`）。

### 实施记录（2026-12-18，阶段 0 ✅ 离线）

- **C#**：`TcpServer.cs` 增 `TcpAction.Human` + JSON 解析；`Plugin.cs` 增 `_humanTeleop` / `_humanX` `_humanY` / `_humanRollLatched`、`QuantizeDir8()`、`SampleHumanInput()`（读 `BraveInput.GetInstanceForPlayer(pid).ActiveActions.Move.Vector` 与 `DodgeRollAction.IsPressed`）、`ResetHumanTeleop()`、`ActiveTimescaleTarget`；`TickTcp` 在 human 模式跳过 `ApplyTcpAction` 并仍推进 `last_action_seq`；`BuildObservation` 在 human 模式追加 `"human":{"active":true,"move":Dir8,"x":..,"y":..,"roll":0|1}`（不启用时不输出，旧 payload 不变）。
- **Python**：`ipc.send_action(..., human=0)` 仅非零时写 `"human"`；`EtgGymEnv.set_human_teleop(True)` 把 `human=1` 带入 reset/step，`_info` 透传 `human_active/human_move/human_x/human_y/human_roll`；`telemetry.pack_step` 白名单同步；`TelemetryWrapper.step` 在 `human_active` 时把记录/遥测 action 改为 `[human_move, 0]`（策略/eval 不受影响）；`human_demo.quantize_move()` / `compute_gate_v2()` / `HumanTeleopInfoWrapper`。
- **新工具**：`scripts/record_human_teleop.py`（无 pygame 窗口；自动逐局 reset；死亡/60s 结束一局；输出 `artifacts/adr065_human_teleop/sessions/` 与 `human_teleop_summary.json`）；`scripts/adr065_human_teleop_smoke.py`（13/13）。
- **构建**：`dotnet build -c Release` 成功，`EtgGym.dll` SHA256 `e19eba5f871aed135bc4434918d0c62b662354ca575347cad101a4e13a224c1d`（81,408 bytes）。
- **回归**：`adr065_human_teleop_smoke` 13/13；`unittest` 18/18；`human_demo_smoke` 9/9、`threat_aware_smoke` 24/24、`wall_escape_smoke` 29/29、`env/human_demo/move_only/anti_camp/antipace/coherence/p1/p2` 全 exit 0。
- **部署**：停止旧游戏进程后 `build_deploy.ps1` 部署成功，部署后 `EtgGym.dll` SHA256 `c4aff1f5a29dc1f8c0b71a283129e7bf0c16191eab68acf0a003fdb0d25c40cf`（与构建产物 `e19eba5f…` 差异来自编译时间戳/MVID 等非确定性元数据）。
- **阶段 1 探针（2026-12-18，✅ 通过）**：用户重启游戏（PID 25532）进入 canonical 固定房后跑 `--episodes 1`，日志 `episode 1: success (timeout, 60.052s, steps=859, nonzero=594, roll=0)`；`human_move` 9 个方向全部出现（0:265/1:59/2:46/3:153/4:37/5:68/6:50/7:136/8:45）、`human_roll` 全 0；玩家 x 跨 15.31m、y 跨 13.81m（真实按键移动）；日志 `[pix:tick] fade=1.000 sat=1.000 paused=False focusField=True ts=1.00 overridePause=False`，`[MODE] HumanTeleop=ON` 生效、断开后自动 OFF。证据 `artifacts/adr065_human_teleop/stage1_probe_summary.json` + `sessions_probe/20261218_095602_065157/`。
- **补充（F9 主动放弃）**：ADR-064 的 `Space` 主动放弃在新链路无按键入口，`record_human_teleop.py` 增 `GetAsyncKeyState(VK_F9)` 全局轮询（只读、不抢焦点、不拦截游戏输入）：按一下把当前局记 `aborted_failure`（outcome=failure）并自动 reset 进下一局；smoke 增至 14/14。
- **阶段 2 正式 5 局（2026-12-18，❌ gate 未过：仅缺失败样本）**：`record_human_teleop.py --episodes 5` 完成 5m01s；5 局全部 `success (timeout, ~60.0s)`：ep1 60.044s/857 步/nonzero=546，ep2 60.016s/857/461，ep3 60.010s/858/515，ep4 60.021s/857/417，ep5 60.026s/857/475；`human_roll=0`（4286/4286）、`escape_count=0`、`fixed=True`、0 重连、0 NaN、9 方向覆盖、玩家每局真实大范围移动（x span 7.7–15.8m）、HP 最低 1.0。`gate` 明细：`episodes_eq_5 ✅ / successes_ge_3 ✅ / no_interrupted ✅ / no_invalid_arena ✅ / human_roll_all_zero ✅ / nonzero_action_steps_gt_0 ✅ / failures_ge_2 ❌（0<2）` → `pass=false`。证据 `artifacts/adr065_human_teleop/human_teleop_summary.json` + `sessions/20261218_095755_602130/`（旧证据未覆盖）。**2026-12-18 复核修正（ADR-066）**：用户指出“5 局里 ≥2 失败 + ≥3 成功”会锁死为 3+2、本意应为“成功 ≥3、失败 ≤2”。按 ADR-066 修正门槛后重评同一份 summary（回放未重跑、未改数据）：`failures_le_2=true`、其余 6 项全 true → **`pass=true`**，证据 `artifacts/adr066_gate_fix/reevaluation.json`。阶段 2 最终判定：**PASS（5/5 成功，失败样本 0 局，BC 数据无失败/死亡样本为已知限制）**。

---

## ADR-066 Human demo gate 修正：失败条件是“至多 2 局失败”，不是“至少 2 局失败”

- **日期**：2026-12-18　**状态**：用户当面澄清并纠正；已实施（代码 + 文档 + 阶段 2 重评）。**修正 ADR-064 第 2 条与 ADR-065 第 6 条的门槛表述。**
- **背景**：ADR-065 阶段 2 正式 5 局跑完，5/5 局均为 60s 成功（`human_roll=0`、`nonzero_action_steps=2414`、0 escape / 0 NaN / 0 重连），`gate.pass=false` **仅因** `failures_ge_2` 未满足。用户指出：“5 局总共就 5 局，不应该是至少三局成功、最多 2 局失败吗，怎么做到两个都是至少的”。
- **根因**：ADR-064 把门槛记成“至少含 2 局失败 + 至少 3 局成功”，在总 5 局、`interrupted/invalid=0` 下等价于**恰好 3 成功 + 2 失败**，把“达标制”写成了“必须交失败样本”，导致 5/5 全成功反而不过门；这是门槛表述错误，不是数据问题。
- **决定**（用户澄清后的正确口径）：
  1. 沿用 5 局总量；`successes >= 3`；**`failures <= 2`**（0–2 局都算达标）；`no_interrupted`、`no_invalid_arena` 不变。
  2. ADR-065 新增的 `human_roll_all_zero`、`nonzero_action_steps_gt_0` 保留。
  3. 代码：`python/etg_gym/human_demo.py` 的 `MIN_FAILURES` 改为 `MAX_FAILURES=2`，`compute_gate` / `compute_gate_v2` 的检查键由 `failures_ge_2` 改为 `failures_le_2`；`record_human_demo.py` / `record_human_teleop.py` 复用同一函数自动生效。
  4. 已用修正后的 gate 重评 ADR-065 阶段 2 同一份 summary（**不重跑、不改回放、不覆盖旧 summary**）：`e17df37` 的 `human_teleop_summary.json` 原 `gate.pass=false` 保留为历史；新结果写到 `artifacts/adr066_gate_fix/reevaluation.json`，`successes=5>=3`、`failures=0<=2`、其余检查全过 → **`pass=true`**。
- **标定偏差声明**：这是“看到阶段 2 结果后”对门槛定义的修正（post-hoc gate correction），由用户当场指出原文逻辑问题触发；数据、回放、其他判据均未改动。记录在此以便审计。
- **已知限制**：5 局全成功 → 本轮 human 数据**没有失败/死亡状态样本**；BC 若需要失败样本须另行采集或由 BC 方案明确处理，不阻塞本次 gate。
- **不做 / 未改**：不改 5 局总量与 `successes>=3`；不改 `human_roll=0` / `nonzero_action_steps>0`；不改 reward / `ent_coef` / obs / 动作空间 / 固定房 / 60s 截断 / S3 判据；不覆盖旧证据；不自动进入 BC 或 Stage C。
- **验证**：`adr065_human_teleop_smoke.py` **16/16 pass**（新增 5/5 成功必须 pass、2 成功+3 失败必须 fail 两例）；`human_demo_smoke.py` **9/9**；`unittest` **18/18**；`adr066_gate_reevaluation.py` 输出 `PASS`。

---

## ADR-067 BC 预热方案与数据补采（已批准：4 项人工选择）

- **日期**：2026-12-18　**状态**：用户已通过 4 项选择确认：① **先补采到 10 局**；② **obs 由回放重建**（补齐 live 常量，一次性对拍校验）；③ **LOO 10 折 + 复用 `EtgFeaturesExtractor(256)` + 9 类头**；④ **BC 过门：20 局 frozen det `det_median ≥ 30s`**。前置 ADR-063~066（human demo 方向；阶段 2 5/5 成功，ADR-066 修正 gate 后 PASS）。
- **目标**：在 move-only / 固定房 / 现有 obs 空间与动作空间 `[9,1]` 完全不变的前提下，用 human teleop 示范做 BC 预热，20 局冻结 eval 判断是否过门；不启动 PPO。

### 1. 数据补采（阶段 0，用户手操）
- 再采 5 局：`record_human_teleop.py --episodes 5 --summary ./artifacts/adr065_human_teleop/human_teleop_summary_round2.json`，session 落 `sessions/` 下新时间戳目录；**不覆盖**第一轮 `human_teleop_summary.json` 与 `sessions/20261218_095755_602130/`。
- 合计 10 局（第一轮 5 + 本轮 5）；新 5 局同样按 ADR-066 gate（成功 ≥3、失败 ≤2、`human_roll=0`、`nonzero_action_steps>0`）。建议分散走位（覆盖上下墙/中央），不要只水平往返；不要按 roll；需要失败样本可按 F9（≤2 局）。
- 仍不改 C# / DLL / 固定房 / 60s 截断；不训练。

### 2. 数据加载与 obs 重建（阶段 1）
- 输入：`artifacts/adr065_human_teleop/sessions/*/episode_*.jsonl` 全部 10 局（约 8600 步）。
- 回放是 P1 紧凑 `pack_step` 格式（缺部分 raw obs 标量）；BC 加载时确定性重建 `raw_recon` → `obs_pack.pack_obs(raw_recon)`（与验证/训练一致的 Dict 观测）：
  - `time = row.t`；`player`：`x,y,vx,vy,hp,max_hp,rolling,invuln` 取回放；`speed = hypot(vx,vy)`；常量 `armor=0, blanks=2, coins=0, keys=1, curse=0, ammo=0, max_ammo=1, gun_id=89, reloading=False, dodge_cd=0, is_firing=False`。
  - `room`：`base_x/base_y/dims_x/dims_y/walls` 取回放；`all = clear = len(enemies)`、`floor=1`、`sealed = len(enemies)>0`、`cleared = len(enemies)==0`、`enemies = row.enemies`。
  - `projectiles = {"items": row.projectiles}`；`events.death_count=0`。
  - 常量来自 2026-12-18 实机 raw obs 探针（`gun_id=89 / blanks=2 / keys=1 / ammo=350 / max_ammo=2147483647`）；实现时再抓一次战斗态 raw obs 对拍，差异写证据。
- 已知近似：回放数值仅 3 位小数（grid 0.25m 边界可能 1 cell 差）；`is_firing` 不可恢复填 0；`room.all/clear` 以存活敌人数计（本房战斗中=3，第一轮 5 局敌人始终 3/3）。
- 不改记录器格式、不重录；不改 obs 空间 / C#。

### 3. BC 训练（阶段 1-2）
- 模型：`EtgFeaturesExtractor(features_dim=256)`（`python/etg_gym/policies.py`）+ `nn.Linear(256, 9)`；输出 move 0..8（move-only `[9,1]`）。保存 `bc_policy.pt` + meta。
- 损失：plain cross-entropy（不先加 class weight；若离线塌缩到 idle，另行记录再决定）。
- 切分：**LOO 10 折**（train 9 局 / val 1 局）做离线评估；最终模型用全部 10 局训练（epoch 由 LOO 折选定的中位数/众数确定）。
- 超参初值：Adam `lr=3e-4`、`batch=128`、`max_epochs=60`、early-stop patience=10（按 val acc/loss）、固定 seed；全部写入 evidence。
- 离线指标：overall acc、non-idle acc/recall、macro-F1、per-class recall、confusion matrix；对照多数类基线（10 局重算）与“复制上一动作”基线。
- 新根 `artifacts/adr067_bc/`（不覆盖旧证据）；脚本 `scripts/bc_train.py`（数据集/重建/训练/LOO）；smoke `scripts/adr067_bc_smoke.py`（重建字段、obs shape/有限性、LOO 无泄漏、小样本过拟合、旧证据 SHA256 不变；离线不连 TCP）。

### 4. 在线评估（阶段 3）
- 新脚本 `scripts/eval_bc.py`：复用 `EtgGymEnv` + `DemoAActionWrapper(move_only=True)` + `TelemetryWrapper`；argmax 确定性；跑 **20 局 frozen det + 10 局 smp**（同 ADR-059/062 口径，冻结 split），`--record-root` 落回放。
- 指标：`det_median`（主）、`det_mean`、`smp_mean`、`death_rate`、`escape_count`、贴墙/命中（可选）、环境完整性（`frozen_split/all_fixed/escape=0/0 重连/0 NaN/roll=0`）。
- **预注册过门**：环境完整性全过 且 **`det_median ≥ 30s`**；smp 仅报告不设门。未过不调 reward/`ent_coef`，按结果讨论补采/DAgger。

### 5. 不做 / 硬约束
- 不改 reward / `ent_coef` / obs 空间 / 动作空间 / C# / 固定房 / 60s 截断 / S3 判据；不覆盖 ADR-059~066 旧证据。
- 不自动写 DAgger / PPO 训练；BC 过门后是否进入 DAgger/PPO 另行批准；不自动进入 Stage C。
- `scripts/adr065_human_teleop_smoke.py` 仍须保持全绿（数据集改动不动已有契约）。

**ADR-067 实施记录（2026-12-18，阶段 0/1 完成，阶段 3 评估中）**：
- **阶段 0 补采 ✅**：第 2 轮 5 局（`human_teleop_summary_round2.json`，session `sessions/20261218_101011_602747/`）：5/5 成功 60s、`human_roll=0`、nonzero=3087、gate `pass=true`（ADR-066 口径）；y 跨度 15.4–17.2m，显著改善行为覆盖。两轮合计 **10 局 / 8604 步**：动作分布 0:3103(36.1%)、3:1443(16.8%)、7:1469(17.1%)、1:701(8.1%)、5:685(8.0%)、6:359、2:294、8:279、4:271；`human_roll` 全 0。
- **阶段 1 代码**：`python/etg_gym/bc_data.py`（回放→raw→`obs.pack_obs` 重建、数据集、LOO、指标/基线、verdict）；`scripts/bc_train.py`（`EtgFeaturesExtractor(256)` + 9 类头、plain CE、LOO 10 折、最终模型全量训练）；`scripts/adr067_bc_smoke.py`（**10/10 pass**，`artifacts/adr067_bc/stage0_smoke.json`）。
- **阶段 1 训练结果**（`artifacts/adr067_bc/bc_train_evidence.json`，GPU）：LOO acc mean **0.9691** / median 0.9686 / min 0.9467 / max 0.9848；macro-F1 mean 0.9341 / median 0.9532；non-idle acc mean 0.9663。基线：多数类 0.3606、复制上一动作 0.768。最终模型 22 epochs（LOO best_epoch 中位数），params 941,961，train-fit acc 0.9772 → `artifacts/adr067_bc/bc_policy.pt`。
- **阶段 3 在线评估**：`scripts/eval_bc.py`（20 局冻结 = 10 det + 10 smp；det=argmax，smp=softmax 采样；过门 `det_median ≥ 30s` + 环境完整性）。正在跑 → `bc_eval_20ep.json`，结论待落盘。

**ADR-067 阶段 3 在线评估结果（2026-12-18，❌ bc_pass=false）**：
- `eval_bc.py --ckpt artifacts/adr067_bc/bc_policy.pt --episodes 20`（10 det + 10 smp，frozen_split=true；`artifacts/adr067_bc/bc_eval_20ep.json`，回放 `sessions/eval_20ep/20261218_102116_002217/`）。
- **指标**：`det_median=9.857s`（门 ≥30s ❌）、`det_mean=9.8986s`、`det_min=8.804s`、`det_max=11.268s`、`det_move_entropy=0.0`；`smp_mean=12.1695s`、`smp_median=11.725s`、`smp_max=19.239s`、`smp_move_entropy=0.3637`；`death_rate=1.0`；`det_smp_ratio=0.8134`；`room_escape_count=0`、`escape_source=additive`、`all_episodes_fixed=true`、`reconnects=0`、`nonfinite_obs_fields=0`、`roll=0`。
- **失败形态**：**10 局 det 全部从第 1 帧就输出 `move=0`（idle）并保持到死亡**（每局 moves={'0':120..155}，ep1 回放 120 步全是 (0,0)，玩家钉在出生点）；smp 也是 idle 为主、最多 8 个不同动作，同样全部死亡。
- **根因（数据侧）**：人类数据中 **出生点附近（<0.25m）的样本几乎全是 idle**（180 行里 178 行 action=0，仅 1 行 6、1 行 7）——来自 ep1 开局 84 步、ep6 开局 124 步的“人类还没开始操作”的 warmup idle；模型在出生点 obs 上给 idle 概率 0.996，确定性 argmax 锁死。离线 LOO 准确率 96.9% 只是“沿人类轨迹教师强制”的指标，**没暴露自由 rollout 下的分布偏移 + 出生点 idle 吸引子**。次要差异：`room.sealed`/`invuln` 标量在重建与实机间不一致，但敏感性实验显示不影响预测（flip 后 acc 0.977→0.976）。
- **判定**：BC 阶段不过门；不调 reward/`ent_coef`；下一步待用户选择修复方向（清洗/重标 warmup idle、DAgger、或其它）。

---

## ADR-068 BC warmup-idle 重标修正（已批准；针对出生点 idle 吸引子）

- **日期**：2026-12-18　**状态**：用户批准「**重标重训**」（2026-12-18）；已实施代码，重训 + 20 局冻结 eval 进行中。前置 ADR-067 阶段 3 负结果。
- **背景**：ADR-067 BC 的 20 局冻结 eval 未过门：`det_median=9.857s`、`det_move_entropy=0.0`、`death_rate=1.0`；**10/10 确定性局从第 1 帧起输出 `move=0` 直到死亡**（玩家钉在出生点）。只读诊断：
  - 人类数据出生点附近（<0.25m）样本 **178/180 是 idle**——来自 ep1 开局 84 步、ep6 开局 124 步的“人类还没开始操作”的 warmup idle；出生点 obs 上模型 P(idle)=0.996。
  - 离线对照：trim 掉 warmup idle → 出生点仍预测 idle（0.992），因为出生点状态变成 OOD；**relabel warmup idle 为该局首个非 0 动作（212 帧）→ 10/10 折出生点都预测非 idle（move=5, P≈0.99）、LOO acc 0.9604**。
  - 次要差异 `room.sealed`/`invuln` 敏感性测试无影响（acc 0.977→0.976）。证据 `artifacts/adr067_bc/diagnosis_warmup_idle.json`。
- **决定**：
  1. **数据重标**：对每局开头连续 `action==0` 的前缀（到首个非 0 动作为止）重标为该局首个非 0 动作；全 0 局不动；原始 JSONL **不修改**（只在 BC 加载时应用）。
  2. **实现**：`python/etg_gym/bc_data.py::relabel_warmup_idle()`；`scripts/bc_train.py --relabel-warmup-idle`；`adr067_bc_smoke.py` 增重标契约断言（11 项）。
  3. **新根隔离**：重训输出到 **`artifacts/adr068_bc_relabel/`**（`bc_policy.pt`、`bc_train_evidence.json`），不覆盖 ADR-067 的 `artifacts/adr067_bc/` 旧模型与证据；评估同样落新根。
  4. **口径不变**：`EtgFeaturesExtractor(256)` + 9 类头、plain CE、LOO 10 折（LOO 选 epoch）、final 全 10 局；`eval_bc.py` 20 局冻结（10 det + 10 smp）；**过门仍是 `det_median ≥ 30s` + 环境完整性**（escape additive=0、fixed、0 reconnect、0 NaN、`frozen_split`）。
  5. 若重评仍不过门：如实归档为负结果，不调 reward/`ent_coef`；下一方向（DAgger / 补采 / 其他）另行批准。
- **不做**：不改 reward / `ent_coef` / obs 空间 / 动作空间 / C# / 固定房 / 60s 截断 / S3 判据；不覆盖 ADR-067 旧证据；不写 DAgger/PPO 训练；不自动进入 Stage C。

**ADR-068 实施记录（2026-12-18）**：
- 代码：`python/etg_gym/bc_data.py::relabel_warmup_idle()`（复制 episodes、把首段 `action==0` 前缀改成首个非 0 动作，不改原 JSONL）；`scripts/bc_train.py` 新增 `--relabel-warmup-idle`；`scripts/adr067_bc_smoke.py` 增重标契约断言（**11/11 pass**）。
- 重训（新根 `artifacts/adr068_bc_relabel/`）：`bc_train.py --relabel-warmup-idle ...`；重标 212 步；LOO acc **0.9616**（median 0.9621）／macro-F1 0.9168／non-idle acc 0.96 级；基线 majority 0.336、copy_prev 0.7684；final model 24 epochs（LOO best_epoch 中位数）→ `bc_policy.pt`，证据 `bc_train_evidence.json`。
- 出生点实机 obs 检查：新模型 `argmax=5`（P=0.997），不再 idle。
- 在线评估：`eval_bc.py --ckpt artifacts/adr068_bc_relabel/bc_policy.pt --episodes 20` 运行中（`bc_eval_20ep.json`），过门 `det_median ≥ 30s`；结果待落盘。

**ADR-068 评估结果（2026-12-18，❌ 仍不过门：改善但未达 30s）**：
- `eval_bc.py --ckpt artifacts/adr068_bc_relabel/bc_policy.pt --episodes 20`（`artifacts/adr068_bc_relabel/bc_eval_20ep.json`，回放 `sessions/eval_20ep/20261218_104317_051047/`，2m48s）。
- **指标**：`det_median=12.723s`（ADR-067 为 9.857s，+29%；门 ≥30s ❌）、`det_mean=12.6077s`、`det_min=10.001s`、`det_max=14.836s`、`det_move_entropy=0.4869`；`smp_mean=17.8105s`、`smp_median=16.4325s`、`smp_max=31.0s`、`smp_move_entropy=1.0694`；`death_rate=1.0`；`det_smp_ratio=0.7079`；环境完整性全过（escape=0 additive、fixed、0 reconnect、0 NaN、roll=0、frozen_split=true）→ `bc_pass=false`。
- **行为形态（新失败机理）**：10/10 det 局开局 `move=5`（向下）连续 15 步一路走到房间底墙（y=17.1→8.1，`y<8.5` 人类全数据仅 113/8604=1.3% 行），撞墙后 102 步全输出 `move=0`（idle），站在底墙边被弹幕打满 2.5 伤害死亡；`bullet<1.5m` 的 29 步 **29/29 都是 idle**（人类对照仅 32.1% idle）。离墙/贴墙/人类同状态教师强制准确率 93.8%，但实机贴墙状态偏离人类轨迹 → **covariate shift 典型：一离开人类轨迹就退化回 idle 吸引子**。
- **判定**：ADR-067→ADR-068 两轮 BC 都未过门（9.857→12.723s，仍 <30s）；按 ADR-067/068 约定不调 reward/`ent_coef`，如实归档负结果，下一方向（DAgger / 改进 BC / 预热 PPO 等）待用户批准。

---

## ADR-069 BC 改进组合：idle 降权 + prev-action 特征 + 补采贴墙数据（已批准）

- **日期**：2026-12-18　**状态**：用户通过选项「BC 改进入再试」批准三项组合改进；前置 ADR-067（9.857s）/ ADR-068（12.723s）两轮 BC 未过门。
- **背景**：ADR-068 的 det 局开局向下走 15 步直到底墙（y=8.1，人类仅 1.3% 行在 y<8.5）后 102 步全 idle、被打死；`bullet<1.5m` 29/29 idle（人类 32%）。人类贴墙状态教师强制准确率 93.8% 但实机贴墙状态偏离轨迹 → covariate shift。需要：更多墙边/贴墙覆盖数据 + 降低 idle 主导 + 给策略上一步动作惯性。
- **决定**：
  1. **补采第 3 轮 5 局**（合计 15 局）：`record_human_teleop.py --episodes 5 --summary ./artifacts/adr065_human_teleop/human_teleop_summary_round3.json`，新 session 目录；不覆盖前两轮。手操要求：多沿四壁/底墙走动、在贴墙与角落状态下躲避和脱离、正常死亡/存活即可（ADR-066 gate：成功 ≥3、失败 ≤2、roll=0、nonzero>0）。
  2. **prev-action 特征**：`bc_data.add_prev_action_feature()` 给每局 obs 的 scalars 追加“上一步动作 one-hot(9)”（20→29 维；每局 step0 为 zeros(9)），**仅 BC 策略输入**，环境 obs 空间不变。`eval_bc.py` 按 ckpt meta 自动同步（维护 prev action）。
  3. **idle 降权**：`bc_train.py --idle-weight 0.3`——CE 对 action 0（idle）权重 0.3，其余 1.0；其余训练设置不变（`EtgFeaturesExtractor(256)` + 9 类头、LOO、final all、24 纪元级）。
  4. **保留 ADR-068 warmup 重标**（relabel leading idle → first move），默认对 ADR-069 训练开启。
  5. **新根隔离**：输出 `artifacts/adr069_bc_improved/`（不覆盖 ADR-067/068 旧模型/证据）；`eval_bc.py` 20 局冻结 10 det + 10 smp，过门仍 `det_median ≥ 30s` + 环境完整性（escape additive=0、fixed、0 reconnect、0 NaN、`frozen_split`）。
- **不做**：不改 reward / `ent_coef` / 环境 obs 空间 / 动作空间 / C# / 固定房 / 60s 截断 / S3 判据；不写 DAgger/PPO；不覆盖旧证据；不自动进入 Stage C；若仍不过门如实归档负结果、方向另行批准。

**ADR-069 实施记录（2026-12-18）**：
- **第 3 轮补采（第 3 次尝试成功）**：前两次启动因用户没来得及切窗口，5 局全 `nonzero=0` → 归档 `invalid_sessions/20261218_104822_147996_round3_noinput/`、`..._104955_357323_round3b_noinput/`（不删除、不进训练集）；记录器新增 `--start-delay` 与 `--wait-for-input`（等待用户按下首个移动键才开始第 1 局）。第 3 次（`human_teleop_summary_round3c.json`，session `20261218_105403_973645`）**5/5 成功 60s、`nonzero=3158`、`roll=0`、gate `pass=true`**；贴墙（距边缘 ~1.5m）步占比 **18.1–54.1%**（前两轮整体 16.4%），y 最低 8.1。
- **数据集**：合计 **15 局 / 12,976 步**；idle 33.3%，右 16.4%、左 17.2%，贴墙步 16.4%（2134/12976）。
- **代码**：`bc_data.add_prev_action_feature()`（每局 obs scalars 追加上一步动作 one-hot(9)，20→29；step0=zeros）；`bc_train.py --prev-action-feature --idle-weight`（CE 类权：idle=0.3 其余 1.0）；`eval_bc.py` 按 ckpt meta 自动启用 prev-action（维护 `prev_onehot`）；smoke **13/13**。
- **训练（新根 `artifacts/adr069_bc_improved/`）**：`--relabel-warmup-idle --prev-action-feature --idle-weight 0.3`；重标 220 步；LOO 15 折 acc **0.9624**（median 0.968）／macro-F1 0.932／baseline majority 0.3157、copy_prev 0.7884；final 19 epochs → `bc_policy.pt`（meta: scalar_dim 29 / prev_action_feature true / idle_weight 0.3）。
- **出生点预测**：`prev=0` → `move=5`（P=0.986）；`prev=5` → `move=5`（P=0.996）。
- **在线评估**：`eval_bc.py --ckpt artifacts/adr069_bc_improved/bc_policy.pt --episodes 20` 运行中（`bc_eval_20ep.json`）；过门仍 `det_median ≥ 30s` + 环境完整性；结果待落盘。

**ADR-069 评估结果（2026-12-18，❌ 仍不过门；det 退化、smp 明显改善）**：
- `eval_bc.py --ckpt artifacts/adr069_bc_improved/bc_policy.pt --episodes 20`（`artifacts/adr069_bc_improved/bc_eval_20ep.json`，回放 `sessions/eval_20ep/20261218_111301_488436/`，3m07s；env 完整性全过：`frozen_split`、escape=0 additive、fixed、0 reconnect、0 NaN、roll=0）。
- **指标**：`det_median=11.264s`（ADR-067 9.857s / ADR-068 12.723s；门 ≥30s ❌）、`det_mean=11.4057s`、`det_max=14.826s`、`det_move_entropy=0.3722`；**`smp_mean=22.7793s`**（ADR-068 17.81s，+27.9%）、`smp_median=22.941s`、`smp_max=39.957s`、`smp_move_entropy=1.4776`；`death_rate=1.0`；`det_smp_ratio=0.5007` → `bc_pass=false`。
- **失败形态（unanimous）**：10/10 det 局开局 `move=5` 连续 16–18 步走到 y=8.1 底墙 → 之后 90–161 步全 `move=0` idle 到死；`bullet<1.5m` 的所有步（每局 25–42 步）**100% idle**。
- **根因（仍是 covariate shift，且 prev-action 放大了 idle 吸引子）**：
  - 人类底墙数据充足（y<9.0 共 1357 行，动作 3/7/0 混合；模型在人类底墙序列上教师强制 acc **0.89–1.00**、平均 P(idle)=0.249）；
  - 但实机贴墙 idle 状态 `(274.25, 8.125)` 对人类底墙样本的**最小 grid L1 距离为 3.0**（`gridL1<1.0` 近邻数 0）→ 实机是 OOD 网格布局；该处人类 `prev=0` 子集 38/49 是 idle，模型在 OOD 贴墙状态回落到 idle（P(idle)=0.82–0.90）；
  - **prev-action 自锁**：一旦 argmax 输出 0，下一步 `prev=0` 继续强化 idle，确定性策略再也出不来（这是 ADR-069 det 从 12.72s 退到 11.26s 的机制）。采样模式能靠随机性偶尔选出 3/7 沿墙移动，因此 `smp_mean` 升到 22.78s（最高 39.96s）但仍全死亡。
- **判定**：BC 三轮（ADR-067 9.857s / ADR-068 12.723s / ADR-069 11.264s）均未过门；仅靠数据清洗/权重/特征在离线教师强制指标（96–97%）上无法暴露自由 rollout 的分布偏移。不调 reward/`ent_coef`；下一方向（DAgger 人工纠正 / BC 权重预热 PPO / 停止）待用户批准。

---

## ADR-070 DAgger 混合接管（BC 驱动 + 人工按键覆盖，采集纠偏样本）（已批准；阶段 0 ✅，DLL 已部署）

- **日期**：2026-12-18　**状态**：用户批准「按默认实施」（2026-12-18）；阶段 0 代码与离线 smoke **12/12** 通过，C# 已编译并部署（DLL SHA256 `171bb124…`），等待用户重启游戏进固定房跑第 1 轮 DAgger 采集。前置：ADR-067/068/069 BC 三轮均未过门（`det_median` 9.857 / 12.723 / 11.264s），根因是 covariate shift + idle 吸引子；用户选择「DAgger 人工纠正」方向。
- **目标**：让 BC 策略在固定房驱动角色，人类在游戏窗口用 WASD 随时接管纠正（松开即交还 BC），把「BC 走到但人类会纠正的状态」的 `(obs, 人类动作)` 对加入训练集，直接修补分布偏移；然后重训 + 20 局冻结 eval，过门仍 `det_median ≥ 30s`。

### 1. C# 混合接管模式（opt-in，`takeover=1`）
- `TcpServer.TcpAction` 新增 `int Takeover`（JSON `"takeover"`, 0/1，缺省 0）；仅当 `human=1 && takeover=1` 才进入混合模式。
- `Plugin` 新增 `_takeoverEnabled` / `_takeoverActive`；混合模式下每帧（沿用 `SampleHumanInput` 读 `BraveInput.ActiveActions.Move`，死区 0.20）：
  - **人类按下**（向量模长 > 0.20）：`usingForcedInput=false; forcedInput=Vector2.zero`（原生键盘控制生效），`_takeoverActive=true`，`human.move` = 量化 Dir8。
  - **人类没按**：走原 `ApplyTcpAction(player, action)`（BC 的 TCP 动作生效），`_takeoverActive=false`。
- **人类优先、零帧延迟**：任何一帧检测到按键立即接管；松开后由下一个 TCP 动作继续。BC 动作仍每 15Hz 更新；混合模式沿用 1x timescale、不抢焦点，`ResetHumanTeleop` 一并清 `_takeover*`。
- **obs additive**：`human` 字典新增 `"hybrid": 0/1` 与 `"takeover": 0/1`；纯 human teleop（`human=1, takeover=0`）行为与 ADR-065 逐字一致；训练/eval（`human=0`）完全不变。
- **已知近似（写入证据）**：人类输入逐帧采样、标签取 15Hz 发布瞬间的 `human.move`；短于 1 tick（67ms）的点按可能漏记——手操时按住 >0.1s。纯 move-only：不按翻滚键，`human_roll` 必须全 0。

### 2. Python 链路
- `ipc.send_action(..., takeover=0)`；`EtgGymEnv.set_human_teleop(enabled, takeover=False)`；reset/step 发送 `human=1`（+ `takeover=1`）；`_info` 透传 `human_hybrid`/`human_takeover`；`telemetry.py` 白名单加 `human_hybrid`、`human_takeover`。
- **回放动作语义修正**：`TelemetryWrapper.step` 仅在纯 human teleop（`human_active && !human_hybrid`）或混合模式下 `human_takeover=true` 时把记录 action 覆盖为 `[human_move, 0]`；混合模式下 BC 控制步保留策略动作本身。这样回放行 `action` 就是**实际执行动作**，`info.human_takeover` 区分来源。

### 3. DAgger 采集脚本 `scripts/run_dagger.py`
- 加载 BC checkpoint（默认 `artifacts/adr068_bc_relabel/bc_policy.pt`，scalar_dim 20、无 prev-action 特征——ADR-069 已证明 prev-action 会放大 idle 自锁；脚本按 ckpt meta 自动适配）。
- 链路：`EtgGymEnv` + `DemoAActionWrapper(move_only=True)` + `TelemetryWrapper(recorder=SessionRecorder)`；`set_human_teleop(True, takeover=True)`。
- 每步 BC 确定性地 argmax 出 move，经 `DemoAActionWrapper(move_only=True)`（动作空间 `[9,1]`，roll 维恒 0，不得出现 roll）发 `[move, 0]`；人类在游戏窗口随时按 WASD 接管。每局死亡或 60s 自动 reset 进下一局；`--episodes` 默认 6；Ctrl+C 收尾写 summary。输出新根 `artifacts/adr070_dagger/sessions/round1/`、`summary_round1.json`。
- 统计：每局 survival/reason、`takeover_steps`、`bc_steps`、动作分布、`human_roll` 计数、环境完整性（escape/fixed/NaN/重连）。

### 4. 数据加载与重训
- `bc_data.py` 新增 `load_dagger_corrections(root)`：只取 `info.human_takeover==true` 的行，重建 obs、标签 = `info.human_move`（不连号行不做 prev-action，不需要连续性）。
- `bc_train.py` 新增 `--extra-dagger-root`：数据集 = 15 局原始 human 示范（`--relabel-warmup-idle` 只作用于 human 局）+ DAgger 纠偏行；LOO 覆盖所有 episode；**不加** `--prev-action-feature`；`--idle-weight 0.3` 保留；模型结构/超参不变（`EtgFeaturesExtractor(256)` + 9 类头、plain CE）。
- 输出新根 `artifacts/adr070_dagger/`（`bc_policy.pt` / `bc_train_evidence.json`），不覆盖 ADR-067/068/069 旧证据；`adr067_bc_smoke.py` 增加 DAgger 加载/过滤/无泄漏断言。

### 5. 评估与过门
- `eval_bc.py --ckpt artifacts/adr070_dagger/bc_policy.pt --episodes 20`（10 det + 10 smp，冻结 split），**过门不变：`det_median ≥ 30s` + 环境完整性**（frozen_split、escape additive=0、all fixed、0 重连、0 NaN、roll=0）。
- 同时报告 `smp_mean`、`det_move_entropy`、贴墙/命中、确定性动作分布；若仍不过门如实归档负结果，下一方向另行批准。

### 6. 不做 / 硬约束
- 不改 reward / `ent_coef` / 环境 obs 空间 / 动作空间 / 固定房 / 60s 截断 / S3 判据；不覆盖旧证据；不写 PPO、不自动进入 Stage C；训练/eval 路径（`human=0`）行为必须逐字不变。

**ADR-070 实施记录（2026-12-18）**：
- **C#**：`TcpServer.cs` 新增 `TcpAction.Takeover` 与 JSON `"takeover"` 解析；`Plugin.cs` 新增 `_humanTakeover/_takeoverActive`，`wantHuman && action.Takeover` 进入混合模式：每帧 `SampleHumanInput` 后若 `|human vec| ≥ HumanDeadzone` → `usingForcedInput=false/forcedInput=0/CurrentInputState=AllInput`（原生键盘接管），否则 `ApplyTcpAction(player, action)`（BC 驱动）；无新包帧也做接管判断，松开时用 `_lastAction` 恢复；`ResetHumanTeleop` 清标志；obs `human` 增 additive `"hybrid"`/`"takeover"`。纯 human teleop（`takeover=0`）与训练/eval（`human=0`）路径不变。
- **Python**：`ipc.send_action(..., takeover=0)`（仅非零时发送）；`env.set_human_teleop(enabled, takeover=False)` + reset/step 发送 `takeover=1` + `_info` 透传 `human_hybrid/human_takeover`；`telemetry.py` 白名单；`wrappers.TelemetryWrapper` 仅纯 teleop 或 `human_takeover=true` 行用 `[human_move,0]` 覆盖记录动作，混合模式 BC 步保留策略动作。
- **数据/训练**：`bc_data.load_dagger_corrections(root)`（只取 `info.human_takeover` 行，标签 `info.human_move`）；`bc_train.py --extra-dagger-root`（只对 human 局做 warmup 重标，dagger 修正行直接追加；evidence 增加 `dagger_episodes/dagger_steps`）。
- **采集**：新增 `scripts/run_dagger.py`（加载 BC（默认 ADR-068 `bc_policy.pt`，scalar_dim=20；拒 ADR-069 prev-action ckpt），`set_human_teleop(True, takeover=True)`，确定性 argmax，15Hz，自动逐局 reset，SessionRecorder 记录；默认 6 局，输出 `artifacts/adr070_dagger/sessions/round1/` 与 `summary_round1.json`）。
- **阶段 0 离线验收**：新增 `scripts/adr070_dagger_smoke.py` → **12/12 pass**（`artifacts/adr070_dagger/stage0_smoke.json`：ipc takeover 键、env flags、env info 透传、telemetry 白名单、wrapper 三种动作标注、dagger 行过滤、C# 源码契约、脚本契约、旧证据 SHA256 不变）；回归 `adr065` 16/16、`adr067` 13/13、`human_demo` 9/9、`threat_aware` 24/24、`wall_escape` 29/29 全过；`unittest` 18/18。
- **部署**：停止旧游戏 PID 25532 → `build_deploy.ps1` 成功；部署后 DLL SHA256 `171bb124e51738a964026259b54815fba3e429c1d6a7671fa1743e0dca987119`（81,920 bytes）。
- **待办（实机）**：用户重启游戏进 canonical 固定房 → `run_dagger.py --episodes 6` 第 1 轮采集（BC 驱动，用户随时 WASD 接管）→ `bc_train.py --relabel-warmup-idle --idle-weight 0.3 --extra-dagger-root ./artifacts/adr070_dagger/sessions/round1 --out-dir ./artifacts/adr070_dagger` → 20 局冻结 eval（过门 `det_median ≥ 30s`）。

**ADR-070 第 1 轮 DAgger 采集结果（2026-12-18）**：
- 用户重启游戏（PID 23048，新 DLL `171bb124…`，探针 `human={active:true, hybrid:1, takeover:0}`，`fixed=True escape=0`）后执行 `run_dagger.py --ckpt adr068/bc_policy.pt --episodes 6 --run-name round1`（6m11s）。
- **结果**：6/6 局 `timeout 60s`（60.07/60.01/60.05/60.01/60.03/60.07s），共 **5150 步**，`takeover=868`（**16.9%**），`bc=4282`，`roll=0`；逐局 takeover 118/209/181/139/150/71。回放 `artifacts/adr070_dagger/sessions/round1/20261218_112404_457999/`，summary `summary_round1.json`。
- 纠偏行 `human_takeover=true` 共 868，方向分布 1:177 / 2:25 / 3:178 / 4:21 / 5:235 / 6:43 / 7:172 / 8:17（全为非零方向，无 0）；`load_dagger_corrections()` 返回 6 个纠偏 episode、868 步。
- 说明：混合模式下 BC 单跑会在 ~10s 贴墙锁死，人类间歇接管后 6/6 都撑满 60s；本数据是“BC 轨迹 + 人类纠正”，用于 DAgger 重训。

**ADR-070 第 1 轮数据诊断（2026-12-18，用户反馈“基本上都是我手操，策略都是我按哪个方向它一直往哪里走”）**：
- **用户中止**：重训（`uAv1LS`，10m23s）已 kill，未写 `bc_policy.pt`/evidence；本轮 DAgger 数据未进入正式训练产物。
- **数据确认**：round1 6 局 5150 步里 BC 段占 83%（4282 步），但每局有 **59–64 段接管**（多数 1–3 步，属“点按纠偏”）；**接管结束后第一条 BC 动作 = 刚按的方向 93–95%**（55/59、59/61、61/64）；BC 动作 run 中位 **6–8 步**、最长 **31–35 步**（人类非零 run 中位 3 步、p90 10 步）——BC 基本是“朝当前速度方向一直走，直到撞墙或你再点一下”。
- **根因（捷径）**：frozen obs 的 scalars[11:14] = `vx/10, vy/10, speed/10`；人类回放里 label（同帧 human_move）与速度方向 100% 同向（按构造如此）。**基线“action = quantize(velocity)”在 15 局人类数据上就有 95.98% 准确率**；ADR-068 模型全 obs 93.9%，但**把 vx/vy/speed 清零后掉到 31.8%**（macro-F1 0.056，几乎全预测 idle）——BC 的 96% LOO 实质是学会了照抄速度向量，不是学会躲弹。
- **对 DAgger 的影响**：纠偏行同样满足 label≈速度方向，`--extra-dagger-root` 重训只会强化该捷径；round1 的 6/6 60s 是人工点按操纵的结果，不代表 BC 能力。证据 `artifacts/adr070_dagger/diagnosis_velocity_shortcut.json`。
- **结论**：BC/DAgger 路线在**当前 obs（含速度）+ 单帧输入**下存在结构性捷径；继续重训/补采无法修复。下一步方向待用户决定（如 BC 输入遮蔽速度/帧堆叠、规则 bot/启发式、或回退其它路线）。

---

## ADR-071 规则/启发式避弹 bot（move-only 固定房下界，ADR-070 速度捷径后的方向切换）

- **日期**：2026-12-18　**状态**：用户选定「转规则/启发式 bot」方向并实施；阶段 0 离线 smoke **9/9**、单局探针 **60.0s / 受 0.5 伤害 / 8 方向**；20 局冻结正式 eval 运行中。前置：ADR-070 第 1 轮诊断（BC 速度照抄捷径，清零 vx/vy/speed 后 93.9%→31.8%）。
- **目标**：不依赖学习，用纯几何/弹幕预测规则在 canonical 固定房撑满 60s，作为 S3 的规则下界、后续可能的示范/蒸馏来源；本轮**不做蒸馏、不做 BC 重训**。
- **设计（`python/etg_gym/rule_bot.py`，纯函数、无 TCP/torch）**：
  - 候选：Dir8 + 原地（0），候选目的点 = 玩家中心 + 方向 × `STEP_LOOKAHEAD=0.6m`；
  - 硬约束：目的点所在 1m 格或 1m look-ahead 命中墙（复用 `_wall_cells`/`_move_hits_wall`）→ 剔除；无可用方向则原地；
  - 弹幕风险：每条敌弹按 `vx/vy` 线性外推 `BULLET_HORIZON=0.9s`（0.1s 步长），候选点在 `DANGER_RADIUS=0.8m` 内的峰值接近度 × 时间折扣求和；
  - 敌人风险：当前位置 + 0.4s 外推，`ENEMY_AVOID=1.3m` 内线性惩罚（权重 0.6）；
  - 墙风险：候选点对最近墙边的净空低于 `WALL_SAFE_DIST=1.6m` 时二次惩罚；
  - 小项：向心偏置 `W_CENTER=0.15`、原地惩罚 `W_IDLE=0.12`、与上一步同向 hysteresis `W_KEEP_DIR=0.04`；权重 `W_BULLET=2.5 / W_ENEMY=1.2 / W_WALL=1.8`；
  - 完全确定性：同 raw obs + 同 prev_move 必得同一 Dir8；只输出 move ∈ 0..8，无 roll 概念（仍走 `DemoAActionWrapper(move_only=True)` `[9,1]`）。
- **评估（`scripts/eval_rule_bot.py`）**：与 `eval_bc.py` 同口径 20 局冻结（10“det” + 10“smp” 槽位；bot 确定性，两槽同一策略并在 payload 声明）；包装链 `TelemetryWrapper(DemoAActionWrapper(EtgGymEnv, move_only=True))`；过门复用 `compute_bc_verdict`：`frozen_split + det_median ≥ 30s + additive escape=0 + all_fixed + 0 reconnects + 0 nonfinite`；落盘 `artifacts/adr071_rule_bot/`（不覆盖旧证据）。
- **验收**：`scripts/rule_bot_smoke.py` 9/9（方向范围/确定性、单弹与八方向来袭弹规避优于 idle、贴右墙不入墙、角落内向、贴敌远离、wrapper 一致、无 roll、旧证据 SHA256 不变）→ `artifacts/adr071_rule_bot/stage0_smoke.json`；单局探针 `probe_1ep.json`：`timeout 60.0s / damage 0.5 / moves 8`。
- **不做 / 硬约束**：不改 reward / `ent_coef` / 环境 obs 空间 / 动作空间 / C# / 固定房 / 60s 截断 / S3 判据；不覆盖旧证据；不写 PPO/BC 蒸馏；不自动进入 Stage C。若 20 局通过，再另行批准是否作为示范源/蒸馏教师。

**ADR-071 实施与评估结果（2026-12-18，✅ 过门）**：
- **阶段 0**：`rule_bot_smoke.py` **9/9 pass** → `artifacts/adr071_rule_bot/stage0_smoke.json`；单局探针 `probe_1ep.json`：`timeout 60.0s / damage 0.5 / 8 方向 / roll 0 / 714 步`，轨迹在中心附近 4m×5m 移动、8 方向均衡、无 idle。
- **20 局冻结正式 eval**（`eval_rule_bot.py --episodes 20`，10m07s，`artifacts/adr071_rule_bot/bot_eval_20ep.json`，回放 `sessions/eval_20ep/`）：**20/20 局 `timeout 60.0s`**，`death_rate=0.0`、`mean_damage=0.725`（逐局 0.0–1.5，最多掉 1.5 HP、无死亡）、`det_median=det_mean=60.0`、`det_move_entropy=2.045`、`det_smp_ratio=1.0`；`requested_roll=0 / effective_roll=0`、`room_escape_count=0 (additive)`、`all_episodes_fixed=true`、`nonfinite_obs_fields=0`、`reconnects=0`、`flow.steps=14352`、`frozen_split=true`。
- **门禁**：`frozen_split ✅ / det_median_ge_30s ✅ / escape_additive_zero ✅ / all_episodes_fixed ✅ / zero_reconnects ✅ / zero_nonfinite_obs ✅` → **`bot_pass=true`**。
- **结论**：纯几何/弹幕预测规则 bot 在 canonical 固定房 move-only 下稳定撑满 60s（damage 很低、无死亡），已大幅超过 BC 三轮（9.857/12.723/11.264s）与 ADR-062 威胁感知 PPO（det_median 20.21s）；作为规则下界/示范候选成立。**不做蒸馏、不改 reward/obs/动作空间/C#**；是否将其作为 BC 蒸馏/示范来源或如何收尾，待用户决定。

---

## ADR-072 规则 bot 蒸馏：bot 示范 + 速度列遮蔽 BC（已评估：❌ 未过门）

- **日期**：2026-12-18　**状态**：已评估 ❌ 未过门（`det_median=12.162s`，`bc_pass=false`）。用户选定「用 bot 做示范/蒸馏」。前置：ADR-071 规则 bot 20/20 局 60s（`bot_pass=true`）、ADR-070 速度照抄捷径诊断。
- **目标**：把确定性规则 bot 蒸馏成一个网络策略（move-only `[9,1]`），验证“去掉速度捷径后 BC 能否学到真正的避弹行为”；不改变环境 obs/动作空间/reward/C#，不做 PPO。
- **数据（阶段 1）**：
  - 直接复用 ADR-071 的 20 局冻结回放 `artifacts/adr071_rule_bot/sessions/eval_20ep/20261218_115034_700346/`（20 个 `episode_*.jsonl`，约 14,352 步，action = `[move, 0]`，无人类输入字段）。
  - `bc_data.load_bot_dataset(root)`：逐行 `reconstruct_obs` + 标签 `row.action[0]`（0..8）；不覆盖旧证据。
- **速度捷径处理（关键）**：
  - `bc_data.VELOCITY_SCALAR_COLS = (11, 12, 13)`（`vx/10, vy/10, speed/10`）；`bc_data.mask_velocity(episodes)` 复制并把这三列置 0。
  - `bc_train.py --mask-velocity`：训练输入遮蔽这三列，并把 `mask_velocity: true` 写入 checkpoint meta 与 evidence。
  - `eval_bc.py`：按 ckpt meta 自动遮蔽同样三列（形状不变，scalar_dim=20；`rays` 中仍保留弹幕相对位置与速度 `dx,dy,vx,vy`，因此网络仍可学弹幕外推避让）。
- **训练（阶段 2）**：
  - `bc_train.py --bot-only --bot-root artifacts/adr071_rule_bot/sessions/eval_20ep --mask-velocity --out-dir artifacts/adr072_distill --device auto`；结构/超参沿用 `EtgFeaturesExtractor(256)` + 9 类头、plain CE、LOO 全 20 局、final 全量；**不加** `--prev-action-feature`（ADR-069 已证会自锁）；不混 human/DAgger 数据（纯 bot 蒸馏，风格一致）。
  - 新根 `artifacts/adr072_distill/`（`bc_policy.pt` / `bc_train_evidence.json`），不覆盖 ADR-067~071 旧证据。
- **评估与过门（阶段 3）**：`eval_bc.py --ckpt artifacts/adr072_distill/bc_policy.pt --episodes 20 --out artifacts/adr072_distill/bc_eval_20ep.json --record --record-root artifacts/adr072_distill/sessions/eval_20ep`；过门不变：`frozen_split + det_median ≥ 30s + 环境完整性`；同时报 `smp_mean`、动作熵、贴墙/命中。
- **不做 / 硬约束**：不改 reward / `ent_coef` / 环境 obs 空间 / 动作空间 / C# / 固定房 / 60s 截断 / S3 判据；不覆盖旧证据；不写 PPO；不自动进入 Stage C；若蒸馏未过门如实归档，方向另行批准。

**ADR-072 实施记录（2026-12-18）**：
- **代码**：`bc_data.py` 新增 `VELOCITY_SCALAR_COLS=(11,12,13)`、`mask_velocity(episodes)`（复制并清零 vx/vy/speed，不改其他列/不改输入）、`load_bot_dataset(bot_root)`（读 `episode_*.jsonl`，标签 `action[0]` ∈0..8，重建 `pack_obs`）；`bc_train.py` 新增 `--bot-root` / `--bot-only` / `--mask-velocity`（bot-only 跳过 human/dagger 与 warmup 重标；ckpt 与 evidence 写 `mask_velocity`/`bot_only`/`bot_steps`）；`eval_bc.py` 按 ckpt meta `mask_velocity` 自动在推理前清零同一三列（`rays` 保留弹幕 dx,dy,vx,vy）。
- **阶段 0 离线验收**：新增 `scripts/adr072_distill_smoke.py` → **5/5 pass**（`artifacts/adr072_distill/stage0_smoke.json`：bot 数据集 20 局/步数、obs 形状与有限性、动作 0..8、速度列遮蔽只动 11–13 且不改输入、train/eval 脚本契约、旧证据 SHA256 不变）；回归 adr070 12/12、adr067 13/13、adr065 16/16、rule_bot 9/9、unittest 18/18。
- **训练**：`bc_train.py --bot-only --bot-root ./artifacts/adr071_rule_bot/sessions/eval_20ep --mask-velocity --out-dir ./artifacts/adr072_distill --device auto` 运行中（20 折 LOO + final）；结果待落盘。

**ADR-072 训练与评估结果（2026-12-18，❌ 未过门）**：
- **训练**（`e63cjy`，13m17s，`artifacts/adr072_distill/bc_train_evidence.json`）：20 局 bot 回放 14,352 步；`--mask-velocity` 生效（scalars 11–13 清零）；LOO 20 折 acc **0.3052**（median 0.3051 / min 0.2627 / max 0.3329）、macro-F1 0.260；基线 majority 0.1764、copy_prev 0.2693；final 14 epochs、train-fit acc 0.4295、macro-F1 0.4147 → `bc_policy.pt`（meta `mask_velocity=true / bot_only=true / bot_steps=14352`）。
- **20 局冻结 eval**（`9aKWuh`，2m32s，`artifacts/adr072_distill/bc_eval_20ep.json`，回放 `sessions/eval_20ep/`）：`det_median=12.162s`（门 ≥30s ❌）、`det_mean=12.2704s`、`det_max=15.893s`、`det_move_entropy=1.7096`；`smp_mean=14.4152s`、`smp_max=16.179s`、`smp_move_entropy=1.9037`；`death_rate=1.0`、`det_smp_ratio=0.8512`；环境完整性全过（frozen_split、escape=0 additive、fixed、0 重连、0 NaN、roll=0）→ `bc_pass=false`。
- **形态**：不再 idle 锁死（20 局 0 idle 步、8 方向都用、8–9 moves），但只是“大致会动”，不会精细避弹：`bullet<1.5m` 时仍会撞弹；在 101–185 步（8–16s）内死亡。离线 LOO 0.305 / train-fit 0.43 说明单帧 obs（且速度列被遮蔽）下网络只学到部分 bot 规则（动作边界依赖弹幕 TTI×位置/墙净空等细粒度组合，hysteresis prev_move 也不可观测）。
- **可行的下一步信号**：RuleBot 可以直接读取蒸馏策略回放重建的 raw（`reconstruct_raw`）并打标签；在蒸馏 eval 回放前 3 局 432 步上，RuleBot 与蒸馏策略动作一致率仅 **10.4%**（bot 方向分布 1:23/2:31/3:48/4:76/5:149/6:70/7:20/8:9）→ 存在大量可纠正状态，适合**离线 DAgger 重标**（用 on-policy 回放 + RuleBot 标签重训），不必再等实时手操。

---

## ADR-073 离线 DAgger 重标：用 RuleBot 给蒸馏策略的 on-policy 回放打标签（已评估：❌ 未过门）

- **日期**：2026-12-18　**状态**：已评估 ❌ 未过门（`det_median=14.384s`，`bc_pass=false`）。用户选定「离线 DAgger 重标」。前置：ADR-071 规则 bot（`bot_pass=true`）、ADR-072 蒸馏（LOO 0.3052、20 局 `det_median=12.162s`；RuleBot 与蒸馏策略在其回放上一致率仅 10.4%）。
- **目标**：不重跑实机、不做人工纠正——用蒸馏策略自己访问到的状态（ADR-072 的 20 局冻结 eval 回放）作为 DAgger 聚合状态集，由 RuleBot 重新打标签，与 20 局 bot 示范合并重训（仍遮蔽速度列），看能否补上单帧离线拟合不到的避弹边界。
- **数据（阶段 0）**：
  - bot 示范：`artifacts/adr071_rule_bot/sessions/eval_20ep`（20 局，14,352 步，`load_bot_dataset`）。
  - DAgger 重标：`artifacts/adr072_distill/sessions/eval_20ep`（20 局策略 on-policy 回放，约 3k 步）；`bc_data.load_bot_relabel_dataset(root)` 用 `reconstruct_raw(row)` + `RuleBot` 逐局重新计算标签（标签 = RuleBot 在该状态的 Dir8，不是原策略动作），不覆盖原回放。
- **训练（阶段 1）**：`bc_train.py --bot-only --bot-root <bot demos> --bot-relabel-root <ADR-072 eval_20ep> --mask-velocity --out-dir artifacts/adr073_dagger_offline --device auto`；数据集 = bot 示范 + 重标 episode（约 40 episodes / ~17k 步）；结构/超参沿用（`EtgFeaturesExtractor(256)` + 9 类头、plain CE、LOO 全部 episode、final 全量），不加 prev-action；新根 `artifacts/adr073_dagger_offline/`，不覆盖旧证据。
- **评估与过门（阶段 2）**：`eval_bc.py --ckpt artifacts/adr073_dagger_offline/bc_policy.pt --episodes 20`，过门不变：`frozen_split + det_median ≥ 30s + 环境完整性`。若仍不过门，可再迭代一轮（把新 eval 回放加入重标集合）或按用户决策收尾。
- **不做 / 硬约束**：不改 reward / `ent_coef` / 环境 obs 空间 / 动作空间 / C# / 固定房 / 60s 截断 / S3 判据；不覆盖旧证据；不写 PPO；不自动进入 Stage C。

**ADR-073 实施记录（2026-12-18）**：
- **代码**：`bc_data.load_bot_relabel_dataset(replay_root)`（逐局新建 `RuleBot`，每行 `reconstruct_raw` → `RuleBot.select` 作为标签并 `pack_obs`；原回放不改）；`bc_train.py` 新增 `--bot-relabel-root`（仅 `--bot-only` 下追加，evidence/ckpt 记 `bot_relabel_episodes/bot_relabel_steps`）。
- **阶段 0 离线验收**：新增 `scripts/adr073_dagger_relabel_smoke.py` → **7/7 pass**（`artifacts/adr073_dagger_offline/stage0_smoke.json`：重标数据集 20 局/约 3k 步、obs 形状与标签 0..8、首行标签与 RuleBot 重算一致、与原策略动作一致率 <0.35、速度遮蔽对重标同样生效、train 契约、旧证据 SHA256 不变）。
- **训练**：`bc_train.py --bot-only --bot-root ./artifacts/adr071_rule_bot/sessions/eval_20ep --bot-relabel-root ./artifacts/adr072_distill/sessions/eval_20ep --mask-velocity --out-dir ./artifacts/adr073_dagger_offline --device auto` 运行中（40 折 LOO + final）；结果待落盘。

**ADR-073 训练与评估结果（2026-12-18，❌ 未过门，但较 ADR-072 有提升）**：
- **训练**（`CbiN41`，34m07s，`artifacts/adr073_dagger_offline/bc_train_evidence.json`）：数据集 **40 episodes / 17,528 步**（bot 示范 20 局 14,352 步 + RuleBot 重标 ADR-072 on-policy 回放 20 局 3,176 步）；`--mask-velocity` 生效；LOO 40 折 acc **0.4325**（median 0.3533 / min 0.271 / max 0.781；其中重标 20 折 0.386–0.781，明显高于 bot 示范 20 折 0.271–0.332）、macro-F1 0.2784；基线 majority 0.1925、copy_prev 0.3449；final 14 epochs、train-fit acc 0.4630 → `bc_policy.pt`。
- **20 局冻结 eval**（`Ci0AvN`，2m48s，`artifacts/adr073_dagger_offline/bc_eval_20ep.json`，回放 `sessions/eval_20ep/`）：`det_median=14.384s`（vs ADR-072 12.162s，**+18.3%**，门 ≥30s ❌）、`det_mean=14.8404s`、`det_min=10.552s`、`det_max=22.771s`、`det_move_entropy=1.9138`；`smp_mean=14.8805s`、`smp_median=15.4105s`、`smp_max=19.908s`、`smp_move_entropy=2.0363`；`death_rate=1.0`、`det_smp_ratio=0.9973`；环境完整性全过（frozen_split、escape=0 additive、fixed、0 重连、0 NaN、roll=0）→ `bc_pass=false`。
- **趋势**：ADR-072（12.162s）→ ADR-073（14.384s）离线 DAgger 重标带来提升、动作熵 1.91（不锁死、8–9 方向），但仍全死亡、离 30s 门很远；离线 LOO 0.43 仍偏低（单帧 + 遮蔽玩家速度）。下一步（再迭代 / 换拟合手段 / 规则 bot 收尾）待用户决定。

---

## ADR-074 S3 固定房 move-only 收尾：规则 bot 交付，学习路线归档（用户决定，2026-12-18）

- **日期**：2026-12-18　**状态**：用户选定「规则 bot 收尾归档」；S3 固定房 move-only 路线收口，无进行中任务、无训练/评估运行中。Stage C 不批准、不自动执行。
- **最终交付（唯一过门策略）**：**ADR-071 规则/启发式 bot**（`python/etg_gym/rule_bot.py`，确定性、move-only `[9,1]`、无 roll）：
  - 20 局冻结 eval（`artifacts/adr071_rule_bot/bot_eval_20ep.json`，回放 `sessions/eval_20ep/`）：**20/20 局 `timeout 60.0s`**、`death_rate=0.0`、`mean_damage=0.725`（0.0–1.5）、`det_median=det_mean=60.0s`、`det_move_entropy=2.045`、`requested/effective_roll=0`、`room_escape_count=0 (additive)`、`all_episodes_fixed=true`、`reconnects=0`、`nonfinite=0`、`frozen_split=true`；门禁全过 → **`bot_pass=true`**。
  - 结论：固定房 move-only 存在稳定 60s 解；规则 bot 作为下界/可交付基线成立（未蒸馏进网络；不写 PPO）。
- **归档负结果（均未过预注册门，证据保留、未覆盖）**：
  - PPO 路线：ADR-057 反蹲坑 1000 局（`det_median=17.87s`、`smp=19.66s`、`s3c_pass=false`）、ADR-059 方向一致性 1000 局（`det_median=21.805s`、`smp=21.106s`、`death_rate=0.95`、`s3c_pass=false`）、ADR-062 威胁感知 B′（`det_median=20.2065s`、`+15.76%<+30%`、总命中 97→99、`pass=false`）；ADR-060 Stage 1 墙边脱离未过门，Stage 2/3 未授权。
  - BC 路线：ADR-067（`det_median=9.857s`，出生点 idle）、ADR-068（`12.723s`，底墙 idle）、ADR-069（`11.264s`，prev-action idle 自锁）、ADR-072 规则 bot 蒸馏（`12.162s`，LOO 0.3052）、ADR-073 离线 DAgger 重标（`14.384s`，LOO 0.4325）；均 `bc_pass=false`、`death_rate=1.0`、环境完整性全过。
  - ADR-070 人工混合接管 DAgger：round1 6/6 局 60s 但诊断确认 BC **速度照抄捷径**（`action=quantize(velocity)` 基线 95.98%；ADR-068 清零 vx/vy/speed 后 93.9%→31.8%），重训中止、无模型产物；此结论是后续 BC/蒸馏必须遮蔽速度列的根因。
- **关键结论（供后续重启参考）**：
  1. 规则 bot 能在当前固定房 move-only 环境稳定 60s；学习路线未能在相同环境达标。
  2. 当前 frozen obs 的 `vx/vy/speed`（scalars 11–13）是强捷径；任何模仿学习必须先遮蔽或用帧堆叠提供时序。
  3. 单帧 obs + 遮蔽速度 + 14k–17k 步示范不足以学出 bot 的精细避弹规则（LOO ≤0.43、det_median ≤14.4s）；离线 DAgger 有提升但收敛慢（~+2s/35min）。
  4. reward shaping（ADR-057/058/059）消除了蹲坑/踱步等 reward hack，但未把 PPO 性能推到 S3 门槛。
- **不做 / 冻结**：不改 reward / `ent_coef` / obs 空间 / 动作空间 / C# / 固定房 / 60s 截断 / S3 判据；不覆盖任何旧证据；不继续训练/评估；不进入 Stage C。若未来重启学习路线，需新 ADR（如帧堆叠/新 obs/蒸馏改进）并重新预注册门槛。

---

## ADR-075 新 obs（v3）：去玩家自身速度，显式相对位置/相对速度（已实施并评估：❌ 未过门）

- **日期**：2026-12-18　**状态**：已实施并评估 ❌ 未过门（`det_median=14.658s`，`bc_pass=false`）。用户方向：「建立新 obs，速度感觉不怎么需要，需要的是相对位置」。前置：ADR-070 速度快捷径诊断、ADR-071 规则 bot（`bot_pass=true`）、ADR-072/073 蒸馏失败（单帧 v2 obs 拟合差）。
- **问题**：v2 obs = grid(7,64,64)（ch0 walls / ch1 enemies / ch2 projectiles / ch6 player，ch3–5 恒 0）+ scalars(20)（含 `vx/vy/speed`）+ rays(32)（最近 8 弹幕 dx,dy,vx,vy）。
  1. 玩家自身速度是强捷径（ADR-070：`action=quantize(velocity)` 基线 95.98%；清零后 93.9%→31.8%）；
  2. 相对位置表达不足：只有最近 8 弹幕向量；敌人只有网格位置（无相对向量/速度）；墙净空/房间中心相对向量未显式给；grid 3 个通道恒 0 浪费。
- **提案：obs v3（仍为 Dict，键名保持 `grid`/`scalars`/`rays`，旧 C#/JSON 协议不变）**：
  - **`grid` (4, 64, 64) float32 [0,1]**：ch0 walls（1m 墙格扩 4×4，同 v2）、ch1 enemies、ch2 projectiles、ch3 player 中心（常量 1）。玩家居中，天然相对位置。
  - **`scalars` (16,) float32 [-1,1]**（无任何玩家速度）：
    `0 hp/max_hp, 1 armor/6, 2 blanks/5, 3 dodge_cd, 4 invuln, 5 room.all/10, 6 room.clear/10, 7 time/60, 8 sealed, 9 is_firing, 10 (cx-px)/10, 11 (cy-py)/10, 12 clearance_left/10, 13 clearance_right/10, 14 clearance_down/10, 15 clearance_up/10`
    （10–11 为玩家相对房间中心向量；12–15 为到左/右/下/上墙边的净空，按墙格边算、clamp 到 0..1）。
  - **`rays` (80,) float32 [-1,1]**：
    - 弹幕 12 槽 × 5（按距玩家欧氏距离升序取最近 12）：`[dx/8, dy/8, vx/20, vy/20, dist/8]`（dx,dy = 弹幕相对玩家位置；vx,vy 为弹幕世界速度）；
    - 敌人 4 槽 × 5（最近 4）：`[dx/8, dy/8, vx/10, vy/10, dist/8]`；
    - 缺失槽位全 0；排序稳定（距离相同时按原始顺序）。
- **兼容与切换**：
  - `obs.py` 保留 v2 打包为 `pack_obs_v2`（旧证据/旧脚本可复现），新增 `pack_obs_v3`；`pack_obs(raw, version=...)` 默认仍 v2；`EtgGymEnv` 加 `obs_version`（默认 v2，可 `--obs-version v3` / `set_obs_version("v3")`）。
  - `EtgFeaturesExtractor` 改为按 observation_space 动态推导网格通道数与向量维度（兼容 v2/v3；不需要固定 7 通道）。
  - `bc_train.py` / `eval_bc.py` 增 `--obs-version {v2,v3}`（默认 v2 保持旧脚本可复现）；v3 下不再使用 `--mask-velocity`（新 obs 无玩家速度，防误清零几何列 11–13，传参会直接报错）；`bc_data.reconstruct_obs` 支持 version 参数。
  - 旧 v2 checkpoint（PPO/BC）与 v3 不兼容（网格通道/向量维度变化），明确声明；不覆盖旧模型/证据。
- **验证计划（批准后）**：
  1. 阶段 0 离线 smoke：`scripts/obs_v3_smoke.py`（v3 形状/范围/有限性、相对位置符号与数值手算校验、槽位排序与缺失补 0、无玩家速度字段、v2 输出逐字节不变、extractor 对 v2/v3 前向可跑、旧证据 SHA256 不变）；
  2. 规则 bot 示范（沿用 ADR-071 20 局回放）在 v3 下 `bc_train.py --bot-only --obs-version v3` 从零重训（不加 mask-velocity/prev-action；LOO 20 折 + final，新根 `artifacts/adr075_obs_v3/`）；
  3. 20 局冻结 eval `eval_bc.py --obs-version v3 --episodes 20`，过门不变：`frozen_split + det_median ≥ 30s + 环境完整性`；与 ADR-072（v2+遮蔽 12.162s）直接对比，判断“相对位置 obs”是否更可学。
- **不做 / 硬约束**：不改 reward / `ent_coef` / 动作空间 / C# / 固定房 / 60s 截断 / S3 判据；不写 PPO；不覆盖旧证据；不自动进入 Stage C。若 v3 蒸馏仍不过门，如实归档并另行讨论（如帧堆叠/更多示范）。

**ADR-075 实施记录（2026-12-18）**：
- **obs.py**：新增 v3 常量（`V3_GRID_CHANNELS=4 / V3_SCALAR_DIM=16 / V3_BULLET_SLOTS=12 / V3_ENEMY_SLOTS=4 / V3_FEATURES_PER_SLOT=5 / V3_RAYS_DIM=80`）、`grid_obs_v3 / scalar_obs_v3 / ray_obs_v3 / _wall_clearances_v3 / pack_obs_v3`；原打包保留为 `pack_obs_v2`；`pack_obs(raw, version="v2")` 默认仍 v2（旧脚本可复现），显式 `"v3"` 走新结构。墙净空按墙格 `[cx±0.5, cy±0.5]` 与玩家轴向/垂直重叠计算，上限 5m（/10 → 0..0.5）。
- **env.py**：`EtgGymEnv(obs_version="v2")` + `set_obs_version()`；v3 空间 `grid(4,64,64)/scalars(16)/rays(80)`；`_pack_obs` 改成实例方法按 `self.obs_version` 打包。
- **policies.py**：`EtgFeaturesExtractor` 从 `observation_space.grid.shape[0]` 动态推导卷积输入通道（v2 7ch / v3 4ch 都可用，旧权重形状不变）。
- **bc_data.py**：`reconstruct_obs / load_dataset / load_dagger_corrections / load_bot_dataset / load_bot_relabel_dataset` 均新增 `obs_version="v2"` 参数。
- **bc_train.py**：新增 `--obs-version {v2,v3}`（默认 v2）；v3 下 `base_scalar_dim=16 / grid_channels=4 / rays_dim=80`；`--mask-velocity` 与 v3 互斥（报错）；ckpt meta 与 evidence 写 `obs_version/grid_channels/rays_dim`。`--prev-action-feature` 仍可叠加（20→29 / 16→25）。
- **eval_bc.py**：按 ckpt meta `obs_version` 自动构建模型空间并 `EtgGymEnv(obs_version=...)`；v3+`mask_velocity` 报错；payload 增加 `obs_version/model_meta`（含 `grid_channels/rays_dim`）。
- **阶段 0 离线 smoke**：新增 `scripts/obs_v3_smoke.py` → **11/11 pass**（`artifacts/adr075_obs_v3/stage0_smoke.json`：形状/范围/有限性、改 vx/vy/speed 对 v3 无影响且 v2 会变、相对中心与四向墙净空手算校验、12 弹幕槽排序/5 特征/缺槽补 0、4 敌人槽、网格 4 通道（含中心看不到墙/靠墙可见的校验）、v2 输出不变、extractor v2/v3 前向有限、env obs_version 切换、旧证据 SHA256 不变）。回归 adr065 16/16、adr067 13/13、adr070 12/12、adr072 5/5、adr073 7/7、rule_bot 9/9、unittest 18/18。
- **训练（进行中）**：`bc_train.py --bot-only --bot-root ./artifacts/adr071_rule_bot/sessions/eval_20ep --obs-version v3 --out-dir ./artifacts/adr075_obs_v3 --device auto`（20 折 LOO + final），结果待落盘。

**ADR-075 obs v3 训练与评估结果（2026-12-18，❌ 未过门，但是 BC 系列迄今最佳）**：
- **训练**（`SYrTgH`，4m12s，`artifacts/adr075_obs_v3/bc_train_evidence.json`）：bot 20 局 14,352 步，obs 形状 `grid [14352,4,64,64] / scalars [14352,16] / rays [14352,80]`；无 player 速度、无 mask-velocity；LOO 20 折 acc **0.3025**（median 0.3042 / min 0.26 / max 0.3333）、macro-F1 0.2566；基线 majority 0.1764、copy_prev 0.2693；final 14 epochs、train-fit 0.4262 → `bc_policy.pt`（meta `obs_version=v3, grid_channels=4, rays_dim=80, scalar_dim=16, mask_velocity=false`）。与 v2+遮蔽（ADR-072，LOO 0.3052）离线基本持平；v3 的 4 通道 CNN 使训练时间从 13m17s 降到 4m12s。
- **20 局冻结 eval**（`Dic2Nj`，2m38s，`artifacts/adr075_obs_v3/bc_eval_20ep.json`，回放 `sessions/eval_20ep/20261218_161720_419135/`）：`det_median=14.658s`（vs ADR-073 14.384s / ADR-072 12.162s；**BC 系列最佳**，门 ≥30s ❌）、`det_mean=15.2543s`、`det_min=9.394s`、`det_max=20.937s`、`det_move_entropy=1.6626`；`smp_mean=13.3606s`、`smp_median=13.2155s`、`smp_max=16.794s`、`smp_move_entropy=1.9073`；`death_rate=1.0`；`det_smp_ratio=1.1417`（首次 det 优于 smp）；环境完整性全过（frozen_split、escape=0 additive、fixed、0 重连、0 NaN、roll=0）→ `bc_pass=false`。
- **形态**：无 idle 步（20 局 0 idle）、8 方向使用；但仍会撞弹死亡（9–21s），离线 LOO 0.30 说明单帧 obs（即便显式相对位置/墙净空/敌人相对速度）下网络仍难复现 bot 的细粒度避弹边界。
- **下一步待用户定**：继续 v3 路线（离线 DAgger 重标 / 增强拟合 / 更多示范）或归档（规则 bot 仍为唯一过门交付）。

---

## ADR-076 obs v3 + 离线 DAgger 迭代（RuleBot 重标 v3 策略回放）（已评估：❌ 未过门；已被 ADR-077 超越）

- **日期**：2026-12-18　**状态**：已评估 ❌ 未过门（`det_median=19.3755s`，`bc_pass=false`）。用户选定「v3 + 离线 DAgger 迭代」。前置：ADR-075（v3 蒸馏 `det_median=14.658s`，LOO 0.3025，且 v3 训练 4m12s/20 折）。
- **目标**：在 obs v3（相对位置、无玩家速度）下，把 ADR-075 蒸馏策略自己访问的状态（20 局冻结 eval 回放）由 RuleBot 重新打标签，与 20 局 bot 示范合并重训；v3 训练快（约 9 分钟/40 折），先跑第 1 轮，若仍不过门再评估是否迭代第 2 轮或收尾。
- **数据与实现（阶段 0）**：
  - bot 示范：`artifacts/adr071_rule_bot/sessions/eval_20ep`（20 局 / 14,352 步）。
  - DAgger 重标：`artifacts/adr075_obs_v3/sessions/eval_20ep`（20 局 v3 策略 on-policy 回放）；`bc_data.load_bot_relabel_dataset(root, obs_version="v3")` 已支持 v3（逐局新建 RuleBot、`reconstruct_raw` → 标签 → `pack_obs(..., "v3")`）；原回放不改。
  - 新增 `scripts/adr076_dagger_v3_smoke.py` 离线验收（重标数据集 20 局、obs v3 形状 `(4,64,64)/(16,)/(80,)`、标签 0..8 且与策略动作一致率低、速度列不存在、脚本/旧证据不变）。
- **训练（阶段 1）**：`bc_train.py --bot-only --bot-root ./artifacts/adr071_rule_bot/sessions/eval_20ep --bot-relabel-root ./artifacts/adr075_obs_v3/sessions/eval_20ep --obs-version v3 --out-dir ./artifacts/adr076_dagger_v3 --device auto`（约 40 eps / 17.5k 步；不加 `--mask-velocity`/`--prev-action-feature`；LOO 全 40 折 + final；新根 `artifacts/adr076_dagger_v3/`）。
- **评估与过门（阶段 2）**：`eval_bc.py --ckpt artifacts/adr076_dagger_v3/bc_policy.pt --episodes 20`（obs_version 自动读自 ckpt meta），过门不变：`frozen_split + det_median ≥ 30s + 环境完整性`；对照 v3 基线 14.658s / v2 DAgger 14.384s。
- **不做 / 硬约束**：不改 reward / `ent_coef` / 动作空间 / C# / 固定房 / 60s 截断 / S3 判据；不覆盖旧证据；不写 PPO；不自动进入 Stage C。

**ADR-076 实施记录（2026-12-18）**：
- **数据**：v3 bot 示范 20 局 14,352 步 + v3 策略 on-policy 回放重标 20 局 **3,909 步**（`artifacts/adr075_obs_v3/sessions/eval_20ep`），合计 40 eps / 18,261 步。
- **代码**：无新增生产逻辑（复用 `load_bot_relabel_dataset(obs_version="v3")` + `bc_train --obs-version v3 --bot-relabel-root`）；新增 `scripts/adr076_dagger_v3_smoke.py` → **7/7 pass**（`artifacts/adr076_dagger_v3/stage0_smoke.json`：重标 20 局/3909 步、obs v3 形状 (4,64,64)/(16,)/(80,)、标签 0..8、首行与 RuleBot 重算一致、与原策略动作一致率 <0.35、改行内 player vx/vy 不改变 v3 obs、train 契约、旧证据 SHA256 不变）。
- **训练**：`bc_train.py --bot-only --bot-root ./artifacts/adr071_rule_bot/sessions/eval_20ep --bot-relabel-root ./artifacts/adr075_obs_v3/sessions/eval_20ep --obs-version v3 --out-dir ./artifacts/adr076_dagger_v3 --device auto` 运行中（40 折 LOO + final）；结果待落盘。

**ADR-076 训练与评估结果（2026-12-18，❌ 未过门，但为 BC/蒸馏系列最佳，逼近 30s）**：
- **训练**（`ocxasU`，27m29s，`artifacts/adr076_dagger_v3/bc_train_evidence.json`）：40 eps / 18,261 步（v3 bot 20 局 14,352 + RuleBot 重标 v3 on-policy 3,909）；`--obs-version v3`、无 mask-velocity/prev-action；LOO 40 折 acc **0.4092**（median 0.357 / min 0.2462 / max 0.6942；重标 20 折 0.377–0.694）、macro-F1 0.2773；基线 majority 0.1721、copy_prev 0.3534；final 12 epochs、train-fit 0.4791 → `bc_policy.pt`（v3）。
- **20 局冻结 eval**（`KfFKvF`，3m33s，`artifacts/adr076_dagger_v3/bc_eval_20ep.json`，回放 `sessions/eval_20ep/`）：`det_median=19.3755s`（v3 基线 14.658s，**+32.2%**；门 ≥30s ❌）、`det_mean=20.133s`、`det_min=15.645s`、`det_max=25.364s`、`det_move_entropy=1.9525`；`smp_mean=19.0834s`、`smp_max=27.582s`、`smp_move_entropy=2.0382`；`death_rate=1.0`、`det_smp_ratio=1.055`；环境完整性全过（frozen_split、escape=0 additive、fixed、0 重连、0 NaN、roll=0）→ `bc_pass=false`。
- **对比**：BC/蒸馏系列 9.857 → 12.723 → 11.264 → 12.162 → 14.384 → 14.658 → **19.376s**（本轮最高）；仍全死亡（15.6–25.4s det / 最高 27.6s smp），离 30s 门差 ~10.6s。下一步（再来一轮 v3 离线 DAgger / 增强拟合 / 收尾归档）待用户定。

---

## ADR-077 obs v3 + 离线 DAgger 第 2 轮（RuleBot 重标 ADR-076 策略回放）（已评估：❌ 未过门，BC 系列新高）

- **日期**：2026-12-18　**状态**：已评估 ❌ 未过门（`bc_pass=false`），但 `det_median=23.4355s` 为 BC/蒸馏系列最高。前置：ADR-076（v3+DAgger round1 `det_median=19.3755s`，LOO 0.4092）。
- **目标**：把 ADR-076 的 20 局 eval 回放（4,648 步，v3 策略 on-policy 状态）也交给 RuleBot 重标，与 bot 示范 20 局 + round1 重标 20 局合成 60 eps / 22,909 步，v3 重训（LOO 60 折 + final），再 20 局冻结 eval；过门不变 `frozen_split + det_median ≥ 30s + 环境完整性`。
- **实现**：`bc_train.py --bot-relabel-root` 改为可重复参数（`action="append"`），逐 roots 加载 `load_bot_relabel_dataset(root, obs_version=...)`；evidence 记 `bot_relabel_roots` 列表与累计 episodes/steps。新增 `scripts/adr077_dagger_round2_smoke.py` 离线验收（round2 重标 20 局/4648 步、v3 形状、标签与 RuleBot 重算一致、与策略动作一致率低、两 roots 合计 40 局、`--bot-relabel-root` 可重复的参数/循环契约、旧证据 SHA256 不变）；同步更新 `adr076_dagger_v3_smoke.py` 的源码契约断言。
- **训练**：`bc_train.py --bot-only --bot-root ./artifacts/adr071_rule_bot/sessions/eval_20ep --bot-relabel-root ./artifacts/adr075_obs_v3/sessions/eval_20ep --bot-relabel-root ./artifacts/adr076_dagger_v3/sessions/eval_20ep --obs-version v3 --out-dir ./artifacts/adr077_dagger_v3_round2 --device auto`（60 eps / 22,909 步；不加 mask-velocity / prev-action；新根 `artifacts/adr077_dagger_v3_round2/`）。
- **不做 / 硬约束**：不改 reward / `ent_coef` / 动作空间 / C# / 固定房 / 60s 截断 / S3 判据；不覆盖旧证据；不写 PPO；不自动进入 Stage C。

**ADR-077 实施记录（2026-12-18）**：
- **代码**：`bc_train.py` 的 `--bot-relabel-root` 改为 `action="append"` 可重复参数；逐 roots 加载 `load_bot_relabel_dataset(root, obs_version=...)`；evidence 记 `bot_relabel_roots`、累计 `bot_relabel_episodes/bot_relabel_steps`；`adr076_dagger_v3_smoke.py` 源码契约同步更新（7/7 复跑通过）。
- **阶段 0 离线验收**：新增 `scripts/adr077_dagger_round2_smoke.py` → **7/7 pass**（`artifacts/adr077_dagger_v3_round2/stage0_smoke.json`：round2 重标 20 局/4,648 步（= 源回放行数）、v3 形状 (4,64,64)/(16,)/(80,)、标签 0..8、首行与 RuleBot 重算一致、与原策略动作一致率 <0.35、两 roots 合计 40 局/8,557 步、可重复参数/循环契约、旧证据 SHA256 不变）。
- **数据**：bot 示范 20 局 14,352 步 + round1 重标 3,909 步 + round2 重标 4,648 步 = **60 eps / 22,909 步**。

**ADR-077 训练与评估结果（2026-12-18，❌ 未过门，BC/蒸馏系列新高）**：
- **训练**（`vb4ZxR`，49m52s，`artifacts/adr077_dagger_v3_round2/bc_train_evidence.json`）：60 eps / 22,909 步（bot 14,352 + 重标 8,557 = round1 3,909 + round2 4,648）；`--obs-version v3`、无 mask-velocity/prev-action；LOO 60 折 acc **mean 0.4203 / median 0.409**（ADR-076 为 0.4092/0.357）、macro-F1 **0.3028**（0.2773）；基线 majority 0.155、copy_prev **0.4096**（≈LOO 均值，离线指标未明显超过“照抄上一动作”）；final 12 epochs、train-fit acc 0.5099 / macro-F1 0.4771 → `bc_policy.pt`（v3，256 维，952,361 参数）。
- **20 局冻结 eval**（`5E3GL8`，`artifacts/adr077_dagger_v3_round2/bc_eval_20ep.json`，回放 `sessions/eval_20ep/20261218_182022_408217/`）：`det_median=23.4355s`（ADR-076 19.3755s，**+20.9%**；门 ≥30s ❌ 差 6.56s）、`det_mean=23.839s`、`det_min=16.441s`、`det_max=30.618s`（单局确定性首次 >30s）、`det_move_entropy=2.0341`；`smp_mean=17.5253s`、`smp_median=17.644s`、`smp_max=26.727s`、`smp_move_entropy=2.0585`；`det_smp_ratio=1.3603`；`death_rate=1.0`（20/20 死）、`mean_damage=2.5`、`mean_steps=250.85`；环境完整性全过（frozen_split、escape=0 additive、all_episodes_fixed、0 重连、0 NaN、requested/effective roll=0、5,017 步）→ `bc_pass=false`。
- **对比**：BC/蒸馏系列 9.857 → 12.723 → 11.264 → 12.162 → 14.384 → 14.658 → 19.376 → **23.436s**（本轮最高，连续两轮 DAgger 各 +20~32%）；仍全死亡，离线 LOO 收益趋平（+0.011 均值，且仅 ≈copy_prev）。下一步（第 3 轮 DAgger / 改架构或特征 / 收尾归档，规则 bot 仍为唯一过门交付）待用户定。
- **不做**：未改 reward / `ent_coef` / 动作空间 / C# / 固定房 / 60s 截断 / S3 判据；未覆盖旧证据；未写 PPO；未进入 Stage C。

---

## ADR-078 obs v3 + 离线 DAgger 第 3 轮（RuleBot 重标 ADR-077 策略回放）（已评估：❌ 未过门，BC 系列新高）

- **日期**：2026-12-18　**状态**：已评估 ❌ 未过门（`det_median=24.4625s`，`bc_pass=false`，BC 系列新高）。用户指示「再跑一轮」。前置：ADR-077（`det_median=23.4355s`，+20.9% vs ADR-076 19.3755s，BC 系列新高但仍 ❌；LOO acc 0.4203 ≈ copy_prev 0.4096）。
- **目标**：把 ADR-077 的 20 局冻结 eval 回放（5,017 步，v3 策略 on-policy 状态）交给 RuleBot 重标，与 bot 示范 20 局 + round1 重标 3,909 步 + round2 重标 4,648 步合成 **80 eps / 27,926 步**，v3 重训（80 折 LOO + final），再 20 局冻结 eval；过门不变 `frozen_split + det_median ≥ 30s + 环境完整性`。对照 ADR-077 23.4355s；注意离线 LOO 已趋平（≈copy_prev），若本轮在线仍不过门，建议不再盲目迭代同一配方。
- **实现**：复用 ADR-077 已落地的可重复 `--bot-relabel-root`（`action="append"`），新增第三个 root；无生产代码改动。新增 `scripts/adr078_dagger_round3_smoke.py` 阶段 0 离线验收（本轮回放 20 局/5,017 步、v3 形状、标签与 RuleBot 重算一致、与原策略动作一致率低、三 roots 合计 60 局/13,574 步、参数/循环契约、旧证据 SHA256 不变）。
- **训练**：`bc_train.py --bot-only --bot-root ./artifacts/adr071_rule_bot/sessions/eval_20ep --bot-relabel-root ./artifacts/adr075_obs_v3/sessions/eval_20ep --bot-relabel-root ./artifacts/adr076_dagger_v3/sessions/eval_20ep --bot-relabel-root ./artifacts/adr077_dagger_v3_round2/sessions/eval_20ep --obs-version v3 --out-dir ./artifacts/adr078_dagger_v3_round3 --device auto`（新根 `artifacts/adr078_dagger_v3_round3/`，不加 mask-velocity / prev-action）。
- **评估与过门**：`eval_bc.py --ckpt artifacts/adr078_dagger_v3_round3/bc_policy.pt --episodes 20 --record --record-root artifacts/adr078_dagger_v3_round3/sessions/eval_20ep`，obs_version 自动读自 ckpt meta；`frozen_split + det_median ≥ 30s + escape additive=0 + all_fixed + 0 重连 + 0 nonfinite`。
- **不做 / 硬约束**：不改 reward / `ent_coef` / 动作空间 / C# / 固定房 / 60s 截断 / S3 判据；不覆盖旧证据；不写 PPO；不自动进入 Stage C。

**ADR-078 阶段 0 实施记录（2026-12-18）**：
- **代码**：仅新增 `scripts/adr078_dagger_round3_smoke.py`（无生产代码变更）；`--bot-relabel-root` 已为可重复参数，直接追加第三个 root。
- **离线验收**：**7/7 pass**（`artifacts/adr078_dagger_v3_round3/stage0_smoke.json`）：本轮重标 20 局 / **5,017 步**（= 源回放行数）、v3 形状 (4,64,64)/(16,)/(80,)、标签 0..8 且与 RuleBot 重算一致、与原策略动作一致率 **0.1933**、三 roots 合计 **60 局 / 13,574 步**（3,909 + 4,648 + 5,017）、可重复参数/循环契约、旧证据 SHA256 未变。
- **数据**：bot 示范 14,352 步 + 三 roots 重标 13,574 步 = **80 eps / 27,926 步**。

**ADR-078 训练与评估结果（2026-12-18，❌ 未过门，BC/蒸馏系列新高）**：
- **训练**（`xeYj4k`，35m37s，`artifacts/adr078_dagger_v3_round3/bc_train_evidence.json`）：80 eps / **27,926 步**（bot 14,352 + round1 3,909 + round2 4,648 + round3 5,017）；`--obs-version v3`、无 mask-velocity/prev-action；LOO 80 折 acc **mean 0.4268 / median 0.4343**（ADR-077 0.4203/0.409）、macro-F1 **0.3167**（0.3028）；基线 majority 0.153、copy_prev **0.4362**（再次高于 LOO 均值，离线拟合无净增益）；final **10 epochs**、train-fit acc 0.4985 → `bc_policy.pt`（v3，256 维）。
- **20 局冻结 eval**（`we4Pc1`，`artifacts/adr078_dagger_v3_round3/bc_eval_20ep.json`，回放 `sessions/eval_20ep/`）：`det_median=24.4625s`（vs ADR-077 23.4355s，**+4.4%**；门 ≥30s ❌ 差 5.54s）、`det_mean=26.8318s`（+12.5%）、`det_min=17.871s`、`det_max=39.249s`（确定性单局首次 >39s）、`det_move_entropy=2.0387`；`smp_mean=19.3648s`、`smp_median=19.2815s`、`smp_max=31.081s`、`smp_move_entropy=2.0745`；`det_smp_ratio=1.3856`；`death_rate=1.0`（20/20 死）、`mean_damage=2.5`、`mean_steps=305.85`；环境完整性全过（frozen_split、escape=0 additive、all_fixed、0 重连、0 NaN、roll=0、6,117 步）→ `bc_pass=false`。
- **对比与结论**：BC/蒸馏系列 9.857 → 12.723 → 11.264 → 12.162 → 14.384 → 14.658 → 19.376 → 23.436 → **24.463s**（连续三轮 DAgger 各 +20.9% → +4.4%，增益明显递减）；离线 LOO 始终 ≤ copy_prev，单帧 obs 难以复现 RuleBot 的避弹边界；仍全死亡，离 30s 门差 5.54s。**不建议原配方再迭代**；规则 bot（ADR-071，20/20 局 60s）仍是唯一过门交付。下一步（改架构/时序特征/收尾归档）待用户定。
- **不做**：未改 reward / `ent_coef` / 动作空间 / C# / 固定房 / 60s 截断 / S3 判据；未覆盖旧证据；未写 PPO；未进入 Stage C。

---

## ADR-079 obs v3h：历史窗口（已评估：❌ 未过门，但 det_median 28.8825s 为 BC 系列新高、距门 1.12s）

- **日期**：2026-12-18　**状态**：已评估 ❌ 未过门（`det_median=28.8825s`，`bc_pass=false`，BC 系列新高、距 30s 门仅 1.12s）；用户批准实施 K=8、不含动作历史。用户指示「加历史窗口」。前置：ADR-078（三轮 DAgger 已到 `det_median=24.4625s`，+4.4% 但 ❌ 未过 30s；LOO 0.4268 ≤ copy_prev 0.4362；20/20 全死）。
- **问题**：单帧 v3 obs 虽有弹幕 dx/dy/vx/vy，但 RuleBot 的避弹依赖弹幕轨迹外推（0.9s）与自身走位趋势；BC 学到的仍是“每帧独立分类”，三轮 DAgger 后离线 LOO 已不再增长且不超过 copy_prev。历史窗口可补足轨迹曲率、加速度与自身位移连续性。
- **提案（最小改动、训练/推理共用同一逻辑）**：
  1. 新增 `python/etg_gym/history.py`：`HistoryBuffer(K)`，`reset()` 清空、`push(obs)` 返回 `{"grid": 当前帧 grid, "scalars": 最近 K 帧 scalars 顺序拼接, "rays": 最近 K 帧 rays 顺序拼接}`；episode 开头不足 K 帧时用首帧重复填充（不跨 episode 泄漏）。
  2. 训练侧：`bc_data` 增加逐 episode 的 `apply_history(episodes, K)`（每个时间步用 `HistoryBuffer` 构造窗口，标签仍是当前帧 RuleBot 动作）。
  3. 评估侧：`eval_bc.py` 从 ckpt meta 读 `history_k`，每局 reset 时新建 `HistoryBuffer(K)`，每步 `push(obs)` 后再 `act()`；不包裹 env，不改 ReconnectWrapper / TelemetryWrapper / 回合重置逻辑。
  4. obs 空间：`grid` 仍为 (4,64,64) 当前帧；`scalars` 扩为 (16K,)，`rays` 扩为 (80K,)。`EtgFeaturesExtractor` 已从声明空间推导 `vector_dim`，无需改网络结构（MLP 首层随之变宽）。
  5. `bc_train.py` 新增 `--history-k`（默认 0 = 关闭），仅允许 v3；ckpt meta 与 evidence 记 `history_k`。推荐 **K=8**（每步约 0.076s，约 0.6s 历史；K=12 约 0.9s 对齐 RuleBot 外推窗口，参数更多）。
  6. **不含历史动作**：ADR-069 的 prev-action 曾导致 idle 自锁，历史动作先排除；历史 grid 也先排除（4×64×64×K 会让 CNN 参数/显存暴涨），若 K=8 仍不过门再单独评估。
- **验收标准（必须先于代码）**：
  - 阶段 0 离线 smoke `scripts/adr079_history_smoke.py`：窗口顺序/首尾 pad/不跨 episode、训练 `apply_history` 与在线 `HistoryBuffer` 对同一回放逐帧逐元素相等、obs 空间维度 (4,64,64)/(16K,)/(80K,)、`--history-k` 契约、旧证据 SHA256 不变；全通过才能训练。
  - 阶段 1：复用 ADR-078 的 80 eps / 27,926 步数据（bot + 三 roots 重标），K 值以用户批准为准，80 折 LOO + final，新根 `artifacts/adr079_history_v3/`。
  - 阶段 2：20 局冻结 eval，`frozen_split + det_median ≥ 30s + escape additive=0 + all_fixed + 0 重连 + 0 nonfinite`；对照 ADR-078 24.4625s。
- **不做 / 硬约束**：不改 reward / `ent_coef` / 动作空间 / C# / 固定房 / 60s 截断 / S3 判据；不覆盖旧证据；不写 PPO；不自动进入 Stage C。

**ADR-079 阶段 0 实施记录（2026-12-18）**：
- **用户决定**：批准实施；窗口长度 **K=8**（每步约 0.076s，约 0.6s 历史）；**不含动作历史**（避免 ADR-069 idle 自锁）、不含历史 grid（避免 CNN 参数暴涨）。
- **代码**：新增 `python/etg_gym/history.py`（`HistoryBuffer(k)` + `apply_history(episodes, k)`，首帧重复 padding、不跨 episode）；`bc_train.py` 新增 `--history-k`（默认 0；仅 v3；与 `--prev-action-feature` 互斥；ckpt meta/evidence 记 `history_k`）；`eval_bc.py` 从 ckpt meta 读 `history_k`，每局 reset 时清空 buffer、每步 push 后推理，eval meta 记录该字段。`EtgFeaturesExtractor` 无需改（vector_dim 由空间推导）。
- **离线验收**：新增 `scripts/adr079_history_smoke.py` → **7/7 pass**（`artifacts/adr079_history_v3/stage0_smoke.json`）：在线 `HistoryBuffer` 与离线 `apply_history` 对同一回放逐帧逐元素相等（scalars (127,128)、rays (127,640)、grid 不变）、首帧 padding 与窗口顺序正确、不跨 episode、标签/steps 不变、训练/评估契约、旧证据 SHA256 未变。
- **回归**：`adr077`(7/7)、`adr076`(7/7)、`obs_v3`(11/11)、`adr073`(7/7) smoke 全绿。
- **训练/评估**：阶段 1 用 ADR-078 的 80 eps / 27,926 步数据 + `--history-k 8`，新根 `artifacts/adr079_history_v3/`；阶段 2 20 局冻结 eval，门禁不变，对照 ADR-078 24.4625s。

**ADR-079 训练与评估结果（2026-12-18，❌ 未过门，BC 系列新高）**：
- **训练**（`BvqJQb`，1h14m37s，`artifacts/adr079_history_v3/bc_train_evidence.json`）：80 eps / 27,926 步，`--history-k 8`（scalars 16→128、rays 80→640，grid 当前帧不变）；LOO 80 折 acc **mean 0.5213 / median 0.5206**（ADR-078 0.4268/0.4343）、macro-F1 **0.3982**（0.3167）；基线 majority 0.153、copy_prev 0.4362 → **BC 系列首次显著超过 copy_prev（+19.5%）**，历史窗口确实带来可学信号；final 14 epochs、train-fit 见 evidence → `bc_policy.pt`。
- **20 局冻结 eval**（`0Bql3A`，5m03s，`artifacts/adr079_history_v3/bc_eval_20ep.json`，回放 `sessions/eval_20ep/`；任务 exit=1 为未过门信号，非异常）：`det_median=28.8825s`（ADR-078 24.4625s，**+18.1%**；门 ≥30s ❌ 仅差 1.12s）、`det_mean=31.1057s`（+15.9%）、`det_min=14.156s`、`det_max=50.898s`、`det_move_entropy=2.0456`；`smp_mean=26.3315s`、`smp_median=25.696s`、`smp_max=37.493s`、`smp_move_entropy=2.0691`、`det_smp_ratio=1.1813`；`death_rate=1.0`（20/20 死）、`mean_damage=2.5`、`mean_steps=392.7`；环境完整性全过（frozen_split、escape=0 additive、all_fixed、0 重连、0 NaN、roll=0、7,854 步）→ `bc_pass=false`。
- **对比**：BC/蒸馏系列 9.857 → ... → 23.436 → 24.463 → **28.883s**（连续四轮提升，历史窗口带来 +18.1%）；仍是唯一不过门的瓶颈（30s）。未改 reward / `ent_coef` / 动作空间 / C# / 固定房 / 60s 截断 / S3 判据；未覆盖旧证据；未写 PPO；未进 Stage C。
- **首次训练失败已修复并归档**：`kvC9GW`（1m01s exit=1）新增日志按旧扁平结构读 `episodes[0]['scalars']` 触发 KeyError；改读 `episodes[0]['obs']['scalars']` 并在 smoke 加契约断言（提交 `c721449`），从零重启 `BvqJQb` 成功。无 ckpt/evidence 被覆盖。

---

## ADR-080 BC + RuleBot 安全兜底混合策略（草案，待用户批准；未改代码）

- **日期**：2026-12-18　**状态**：**草案，待用户批准**。用户选「写 ADR-080：RuleBot 安全兜底混合」。前置：ADR-079（`det_median=28.8825s`，BC 系列新高，距 30s 门 1.12s，仍 ❌；20/20 全死）。
- **诊断依据（已落盘，只读）**：`artifacts/adr078_dagger_v3_round3/rigidity_diagnosis.json` + `artifacts/adr071_rule_bot/rigidity_diagnosis.json`：
  - BC 确实空间固化（每局 306 步仅 22.6 格，跨局 Jaccard 0.69，质心 (9.36,9.38)），但 **RuleBot 更固化**（18.9 格、Jaccard 0.727）却 20/20 局 60s 过门 → **固定路径本身不是死因**。
  - 威胁随时间增长（BC 回放弹幕 2.119→2.365，+11.6%；最近敌人 4.88→4.64），但 BC 动作熵 2.064→2.075 几乎不变 → 策略不随威胁调整。
  - 关键差异：BC 在同一状态与 RuleBot 实时决策的一致率仅 **0.1659**（前 0.1695 / 后 0.1623），说明 BC 学到的是平均方向偏好，不是逐帧避弹判断。
- **提案**：不重训、不改 obs/reward/C#/动作空间/S3 判据；在**评估推理层**加一条兜底规则：BC 给出候选动作后，用同一 raw obs 跑 `RuleBot.score_moves()` 取当前威胁强度（候选的最大 `bullet_risk` / `enemy_risk` 与贴墙惩罚），当威胁超过预注册阈值时**用 RuleBot 的动作覆盖 BC 动作**；否则保持 BC 动作。阈值必须在阶段 0 用**回放离线**定（不碰实机），并预注册到 ADR 后再上实机。
  - 触发信号候选（阶段 0 比较后择一，写进 ADR 定稿）：`max bullet_risk ≥ T_bullet`（建议从 0.15 起扫）或 `max enemy_risk ≥ T_enemy` 或组合 `W_BULLET*bullet + W_ENEMY*enemy ≥ T`。
  - 保守起步：只在威胁帧接管，且在 BC 动作会撞弹/贴墙时才覆盖（RuleBot 候选的安全分明显高于 BC 动作时才切），避免无谓切换破坏 BC 的走位连续性。
- **实现位置**：新增 `python/etg_gym/` 的轻量混合决策函数（输入 raw obs + BC 动作 + RuleBot 实例），`eval_bc.py` 增加 `--safety-fallback` 开关与阈值参数；回放记录 `hybrid.takeover` 标志便于逐帧审计（不新增 obs 字段、不改 IPC 协议）。BC 权重与 ckpt meta 不变，可回退纯 BC。
- **验收标准（代码前）**：
  - 阶段 0 离线（回放）：在 ADR-079 的 20 局回放上逐帧重算 RuleBot 风险，扫阈值网格，报告接管率、被覆盖动作的原始风险下降量、平均接管持续帧数；**不得用未来帧信息**（只用当前 raw obs）。
  - 阶段 1 实机 20 局冻结 eval：门禁不变 `frozen_split + det_median ≥ 30s + escape additive=0 + all_fixed + 0 重连 + 0 nonfinite`；对照 ADR-079 28.8825s，须 **≥30s** 才算过门。
  - 阶段 2 消融：同 ckpt 跑 `--safety-fallback` on/off 两轮，确认提升来自兜底而非随机波动；如实归档负结果。
- **不做 / 硬约束**：不改 reward / `ent_coef` / 动作空间 / C# / 固定房 / 60s 截断 / S3 判据；不覆盖旧证据；不写 PPO；不自动进入 Stage C。

---

## ADR-081 obs v4：借鉴 AiTerra 的威胁前置计算，决策仍由学习策略产出（阶段 0 ✅ / 训练 ✅ / 20 局 eval ✅ 过门）

> **✅ 结论（2026-12-18）**：ADR-081 完成并过门，**学习策略路线首次通过 20 局冻结 eval**。20 局 `det_median=37.4195s`（ADR-079 28.8825s，+29.6%；门 ≥30s ✅），六项门禁全 true → `bc_pass=true`；LOO acc 0.5321 > copy_prev 0.4362。做法：只把 AiTerra 的威胁计算（弹幕 ETA/urgency 排序、`0.5/hp` 伤害占比、挨打热点）前置进 obs v4，决策仍由 BC 策略产出，**未引入规则引擎/RuleBot 接管，未改 C#/reward/动作空间/判据**。证据 `artifacts/adr081_threat_obs_v4/{bc_policy.pt,bc_train_evidence.json,bc_eval_20ep.json}`，提交 `eec8607`。
> **⚠️ 边界**：仍 20/20 死亡、采样均值 23.62s，不等于「稳定 60s」；RuleBot 20/20 局 60s 仍是更强下界。Stage C / PPO 微调未批准、不自动执行，下一步待用户决定。

- **日期**：2026-12-18　**状态**：用户已批准（训练方式=BC 蒸馏先行；特征范围=ETA+挨打热点；伤害占比用 `0.5/hp` 代理、不改 C#）。用户方向：「可以学它这个计算的逻辑，但最终还是要以 RL 来呈现；AiTerra 能实时有效躲避，但战斗中的额外逻辑很难有接口做」。前置：ADR-079（`det_median=28.8825s`，距 30s 门 1.12s ❌；诊断：BC 与 RuleBot 同状态一致率 0.1659、不随威胁变化）。参考项目：`https://github.com/NekoNja/AiTerra`（tModLoader 模组，本机 HTTP API 让 LLM 操控泰拉瑞亚；`Jev/Fight/ThreatScan.cs`、`Jev/Tactic/TacticBrain.cs`）。
- **问题**：ADR-079 已证明单帧+8 帧历史的 obs 能让 BC 首次超过 copy_prev，但仍全死。诊断显示 BC 缺的不是路径多样性（RuleBot 更固化却 60s 过门），而是**逐帧重算避弹判断**：当前 `ray_obs_v3` 只给弹幕 `(dx,dy,vx,vy,dist)`，接近时间/威胁强度要靠网络自己从速度里学；而 AiTerra 的 `ThreatScan` 直接把 `frames_until_it_hits_me`、`damage_percent_of_my_hp` 算好再交给上层。
- **提案（把计算前置到 obs，不做规则决策）**：
  1. **弹幕 ETA 特征**：在 `ray_obs_v3` 每个弹幕槽位增加「按当前 vx/vy 线性外推、考虑弹幕 radius + 玩家近似半径后几帧命中」的无量纲量（如 `eta/ETA_SCALE`，<0 表示不逼近）。排序键由「距离」改为「ETA 优先」（对齐 AiTerra `ProjJson`：按命中时间排序而非按下标截断，避免致命弹幕被挤出 12 槽）。
  2. **挨打热点特征**：Python wrapper 侧从相邻帧 `hp` 差分推断受伤位置，维护一个随时间衰减的本场受伤热点（如最近 3 次的相对 dx/dy + 衰减权重 + 次数），作为额外标量或 grid 通道；对齐 `TacticBrain.OnHurt` 的「这一场挨过打的地方扣分」。零 C# 改动，但无法区分伤害来源（弹幕/接触/陷阱）。
  3. **伤害占血量百分比**：本地弹幕没有 `damage` 字段（已核对 `Plugin.cs`），但用户确认**子弹固定扣 0.5 血**，故伤害占比直接用 `0.5/hp` 代理（残血时威胁自动放大），**零 C# 改动**。作为每弹幕威胁分 `urgency × 0.5/hp` 与全局 max_threat 喂给策略。
  4. **决策层**：策略（BC 或 PPO）仍输出 9 类动作，**不引入 RuleBot 运行时接管、不做 AiTerra 式任务级规则引擎**；这样战斗中「动态切换目标、资源权衡、阶段应对」等组合逻辑由网络表达，符合用户「以 RL 呈现」的约束。
- **新 obs 空间**：`v4 = v3h（grid 4×64×64、scalars 16×8=128、rays 80×8=640）` + 每帧 12 弹幕 ETA（12 维）+ 挨打热点（约 6 维）；训练/推理共用同一打包逻辑（复用 `history.py` 的 K=8 窗口思路），从 ckpt meta 读版本，旧 ckpt 完全兼容。
- **验收标准（代码前）**：
  - 阶段 0 离线 smoke `scripts/adr081_threat_features_smoke.py`：ETA 计算与 RuleBot `_bullet_risk` 的逼近判断一致、ETA 排序不会挤掉致命弹幕、挨打热点从回放 hp 差分重建正确、不跨 episode 泄漏、v4 空间维度、旧证据 SHA256 不变。
  - 阶段 1：复用 ADR-079 的 80 eps / 27,926 步数据 + v4 特征重训（K=8），新根 `artifacts/adr081_threat_obs_v4/`；LOO 对比 v3h 的 0.5213。
  - 阶段 2：20 局冻结 eval，门禁不变 `frozen_split + det_median ≥ 30s + escape additive=0 + all_fixed + 0 重连 + 0 nonfinite`；对照 ADR-079 28.8825s。
  - 阶段 3（可选，需另行批准）：若 BC 过门，再尝试 PPO 在线微调（历史上 PPO ADR-057/059/062 均失败，先不列入本 ADR 承诺）。
- **用户决定（已定稿）**：(a) 训练方式 **BC 蒸馏先行**（复用 80 eps 数据，最快验证）；(b) 特征范围 **ETA + 挨打热点**；(c) **不改 C#**，伤害占比用 `0.5/hp` 代理。
- **最终 obs 空间（v4）**：grid `(4,64,64)` 不变；`scalars` 16→**23**（+7：全局 max_urgency、max_threat、本帧掉血、伤害占比代理、挨打热点 dx/dy/新鲜度）；`rays` 80→**104**（12 弹幕×7 = 原 5 + urgency + per-bullet threat；4 敌人×5 不变），弹幕按 urgency 降序排。叠加 K=8 历史 → scalars 184、rays 832。`pack_obs_v4` 负责单帧基础特征，`ThreatTracker`（`python/etg_gym/threat.py`）负责 episode 级挨打热点与全局量，训练 `apply_threat` 与推理逐帧 push 共用同一类。旧 ckpt 完全兼容（obs_version 从 meta 读）。
- **不做 / 硬约束**：不改 reward / `ent_coef` / 动作空间 / 固定房 / 60s 截断 / S3 判据；不覆盖旧证据；默认不改 C#；不自动进入 Stage C；ADR-080 的 RuleBot 兜底与本 ADR 互斥（本 ADR 走纯学习策略路线）。

**ADR-081 阶段 0 实施记录（2026-12-18）**：
- **代码**：`obs.py` 新增 v4 单帧层（`bullet_eta` 线性外推逼近时间、`v4_bullet_rows` 按 urgency 降序、`ray_obs_v4` 每弹幕 7 特征、`scalar_obs_v4` +3、`pack_obs_v4`；grid 4 通道不变、scalars 16→19、rays 80→104）；新增 `python/etg_gym/threat.py`（`ThreatTracker` 从 scalars 的 hp/相对位置推断挨打热点与掉血，19→23；`apply_threat` 逐 episode）；`env.py` 加 v4 obs 空间；`bc_train.py --obs-version v4` + `apply_threat` + meta `threat_features`；`eval_bc.py` 从 ckpt meta 建 `ThreatTracker` 逐帧 push 后接 `HistoryBuffer`。
- **关键设计**：训练侧 `apply_threat` 与推理侧 `ThreatTracker.push` 是同一个类、逐帧一致；挨打热点不跨 episode（reset）；碎片化威胁只用当前帧 raw，无未来信息。
- **离线验收**：`scripts/adr081_threat_features_smoke.py` → **10/10 pass**（`artifacts/adr081_threat_obs_v4/stage0_smoke.json`）：v4 维度 (4,64,64)/(19)/(104)、ETA 逼近/背离/重叠语义、致命弹幕即使更远也排 slot 0（urgency 0.545）、伤害占比 0.167(hp3)→1.0(hp0.5)、回放 v4 重建、offline==online 逐帧一致、真实回放检测到 5 次掉血、episode reset、接线契约、旧证据 SHA256 不变。既有 4 组 smoke（adr079/078/077/obs_v3）全绿回归。
- **训练/评估**：复用 ADR-079 的 80 eps / 27,926 步数据 + `--obs-version v4 --history-k 8`（scalars 23×8=184、rays 104×8=832），新根 `artifacts/adr081_threat_obs_v4/`；阶段 2 20 局冻结 eval，门禁不变，对照 ADR-079 28.8825s。

**ADR-081 阶段 1 实施故障与修复（2026-12-18）**：
- **故障 1（训练）**：首轮 `U8CdM0` 在 `EtgFeaturesExtractor.mlp` 报 `mat1 128x4152 vs 3991x256`。根因：v4 分支把 `base_scalar_dim` 重置为单帧 23，覆盖了 ADR-079 K=8 的乘数；数据实际 184 维、obs_space 按 23 维建。失败日志保留为 `artifacts/adr081_threat_obs_v4/train_failed_dim_mismatch.log`。
- **故障 2（训练）**：修复后自检把 stacked grid 的 `shape[0]=steps`（718）误当通道数，报 `grid channels mismatch`；改用 `shape[1]=4`。失败日志保留为 `train_failed_grid_check.log`。
- **故障 3（评估）**：`eval_bc.py` 沿用 `train_ppo.resolve_device()`（返回原始字符串），`--device auto` 使 `torch.load` 报 `UntypedStorage tagged with auto`；改用 `bc_train.resolve_device()` 返回 `torch.device`。失败日志保留为 `eval_smoke_2ep_auto_failed.log`。
- **修复**：`bc_train.py` 在历史窗口处理后从真实 episode 重推 scalars/rays 维度，并对 grid/rays/scalars 三类形状加一致性断言；`eval_bc.py` 的 `history_k` 校验放宽为 v3/v4，修正 device 解析；smoke 增 `history_obs_space_alignment`（端到端 forward）项，支持 `--out` 避免覆盖旧报告。修复后 smoke **11/11**（`stage0_smoke_dimfix2.json`），unittest 18/18、ADR-079 smoke 7/7 回归；旧证据 SHA256 不变。未改 reward / `ent_coef` / 动作空间 / 固定房 / 60s 截断 / S3 判据 / C#。
- **重训结果**：`TvW4Md` 完成（2h17m37s），80 折 LOO acc mean **0.5321** / median 0.5365 / macroF1 0.4072（ADR-079 v3h 对照 0.5213），baseline majority 0.153、copy_prev 0.4362；final 13 epochs，数据形状 grid `(27926,4,64,64)`、scalars `(27926,184)`、rays `(27926,832)`，证据 `bc_train_evidence.json` / `bc_policy.pt`。2 局在线探针（`bc_eval_smoke_2ep.json`）det 20.852s / smp 28.152s，推理链路正常（v4 → ThreatTracker → HistoryBuffer → BC）。
- **阶段 2 正式 20 局 eval ✅ 过门**：`xjG2yr`（5m20s），`artifacts/adr081_threat_obs_v4/bc_eval_20ep.json`：`det_median=37.4195s`（ADR-079 28.8825s，+29.6%；门 ≥30s ✅）、`det_mean=37.1431s`、`det_move_entropy=2.0592`、`smp_mean=23.6202s`、`smp_median=25.0355s`、`death_rate=1.0`；`bc_gate_checks` 六项全 true（frozen_split / det_median≥30s / escape additive=0 / all_fixed / 0 reconnect / 0 nonfinite），`flow.steps=7903`、`reconnects=0`、`nonfinite_obs_fields=0` → **`bc_pass=true`，学习策略路线首次过门**。结论：v4 威胁前置 + K=8 历史上 80 eps / 27,926 步蒸馏使确定性存活从 28.8825s 提升到 37.4195s；但死亡仍 20/20、采样均值 23.62s，不能外推为「稳定 60s」，也不代表 RuleBot 60s 下界被取代。Stage C / PPO 微调不在本 ADR 承诺内，不自动执行；下一步待用户决定。

---

## ADR-082 obs v4.1 敌人威胁前置（阶段 0 ✅ / 阶段 1 ✅ / 阶段 2 ✅ 过门但未显著优于 ADR-081，触发转 ADR-083）

> **📌 结论（2026-12-21）**：阶段 0 smoke **10/10** → 阶段 1 训练 `Tvm3ou`（31m33s，LOO acc mean **0.5306**，ADR-081 0.5321，基本持平略低）→ 阶段 2 20 局冻结 eval `lMor4H`（5m47s）：**`det_median=35.561s`（ADR-081 37.4195s，-5.0%）、`bc_pass=true` 六项门禁全过，但未显著优于 37.4195s**。`smp_mean=29.5448s`（+25.1%，采样策略有改善）、`det_max=53.61s`。按用户决策 (c) **触发转 MPC 离线教师蒸馏**，草案见 ADR-083（待批准，不自动执行）。v4.1 负结果如实归档，不改 reward/判据、不覆盖旧证据。
>
> **✅ 用户决定（2026-12-21，批注）**：(1) **批准阶段 0 离线 smoke**（只写脚本 + 跑离线断言，不训练 / 不连游戏 TCP）；(2) 敌人威胁分**做固定数值口径 `0.5/hp`**，但**预留 1.0 伤害特殊弹幕接口**（item 若带 `damage` 字段按字段值算，本次训练数据无该字段、恒为 0.5，不涉及新伤害规则）；(3) **若 v4.1 未显著优于 ADR-081 的 37.4195s，转 MPC 离线教师蒸馏**（另起草 ADR-083，不自动执行）。
> **⚠️ 草案维度勘误（先核算后批注）**：草案写「rays 104→116、K8 后 832→928」有误。按 `12×7（子弹）+ 4×7（敌人）= 112`、K8 后 `112×8=896` 实测校验（`.venv/Scripts/python.exe -c` 读 obs.py 常量）→ **正确维度 104→112、832→896**。以本勘误为准，下方提案中 116/928 作废。scalars 19/184、grid 不变。

- **日期**：2026-12-21　**状态**：阶段 0 ✅、阶段 1 ✅（`Tvm3ou`）、阶段 2 ✅ 过门但**未显著优于** ADR-081（`det_median=35.561s` vs 37.4195s，-5.0%）→ 触发 ADR-083 草案。前置：ADR-081（`bc_pass=true`，`det_median=37.4195s`，但 20/20 死亡、采样均值 23.62s）。
- **触发与数据核对**：用户问「加入 MPC 控制算法是不是能更好处理敌人数据」。先核对现状再判断：
  - `python/etg_gym/rule_bot.py:100` 的 `_bullet_risk()` 对子弹和敌人都做 `p + v·τ` 线性外推、对候选落点打分——**已是单步滚动预测控制（MPC 雏形）**；ADR-081 把子弹的预测特征化喂给网络。
  - `python/etg_gym/obs.py` 的 v4：**子弹** 12 slots × 7 特征（含 urgency/threat，按 urgency 降序）；**敌人仍 4 slots × 5 原始特征**（dx,dy,vx,vy,dist，按距离排序）——用户感觉「敌人随机、固定路径跟不住」的**观测层缺口在此**。
  - 结论：MPC 属控制层，不会改善敌人数据本身，且要求先有敌人 dynamics 模型（游戏 AI 随机、长时域误差累积、求解延迟吃 dt）。本项目最高性价比是先补观测层缺口。
- **提案（只改观测层，不引入在线控制器）**：
  1. **敌人 ETA/urgency 前置**：复用 `bullet_eta()` 的线性外推逻辑，按敌人 vx/vy 与玩家相对位置算「预计最接近时间」`enemy_eta`，`enemy_urgency = 1/(1+enemy_eta/ETA_SCALE)`；`enemy_eta=inf`（背离）时 urgency=0。
  2. **敌人排序键由距离改为 urgency 降序**：对齐 ADR-081 子弹的教训——快速逼近的敌人不能因距离远被挤出 4 个槽位。
  3. **敌人威胁分**：`enemy_threat = enemy_urgency × dmg_ratio`，`dmg_ratio` 沿用 `V4_BULLET_DAMAGE/hp = 0.5/hp` 代理（敌弹命中同样固定扣 0.5 血）；**用户决定：固定数值口径，但预留 1.0 伤害特殊弹幕接口**（`item.get("damage", V4_BULLET_DAMAGE)`，本次训练 item 无 `damage` 字段、恒为 0.5，不涉及新伤害规则，不改 C#）。
  4. **每个敌人槽位 5→7 特征**：`(dx,dy,vx,vy,dist)` + `(enemy_urgency, enemy_threat)`；**不改 scalars**（避免触碰 `ThreatTracker` 硬编码的 19 维契约），只改 rays。
- **维度变化（已勘误）**：单帧 rays `104 → 112`（子弹 12×7=84 不变 + 敌人 4×7=28）；K=8 历史后 rays `832 → 896`；scalars 19/184、grid `(4,64,64)` 不变。ckpt meta 记录 `obs_version="v4.1"`，旧 ckpt 完全兼容（按 meta 读版本）。
- **验收标准（阶段 0，纯离线，不连 TCP / 不训练）**：
  - 新增 `scripts/adr082_enemy_threat_smoke.py`：敌人 ETA 逼近/背离/重叠语义；urgency 排序把快速逼近的敌人排进 slot 0（即使当前距离更远）；伤害占比随 hp 下降放大；`enemy_threat` 有限有界；空敌人/缺 vx/vy/NaN 输入不崩；离线重建 == 在线逐帧一致（复用 ADR-081 的 offline==online 契约）。
  - 维度断言：单帧 rays 104→**112**、K=8 后 832→**896**、scalars/grid 不变；obs_space 与真实数据维度一致（ADR-081 故障 1 的回归项）。
  - 旧证据 SHA256 不变；既有 smoke（adr081/079/078/077/obs_v3）与 unittest 18/18 全绿回归。
- **阶段 1（批准后）**：复用 ADR-081 的 80 eps / 27,926 步数据 + v4.1 + K=8 重训，新根 `artifacts/adr082_enemy_threat_obs_v41/`；LOO 对比 ADR-081 的 0.5321。
- **阶段 2（批准后）**：20 局冻结 eval，门禁不变 `frozen_split + det_median ≥ 30s + escape additive=0 + all_fixed + 0 重连 + 0 nonfinite`；对照 ADR-081 的 37.4195s。若未显著优于 37.4195s，如实归档负结果，不改 reward/判据。
- **不做 / 硬约束**：不引入在线 MPC / 规则接管（与 ADR-080 互斥）；不改 reward / `ent_coef` / 动作空间 / 固定房 / 60s 截断 / S3 判据；不改 C#；不覆盖旧证据；不自动进入 Stage C / PPO 微调。
- **决策点 → 已拍板（2026-12-21）**：(a) ✅ 批准阶段 0 离线 smoke 先行；(b) ✅ 固定 `0.5/hp` 数值口径 + 预留 1.0 伤害特殊弹幕接口（本次训练不涉及）；(c) ✅ 若 v4.1 未显著优于 37.4195s，转 MPC 离线教师蒸馏（ADR-083 另起草）。
- **阶段 1/2 边界（已确认）**：2026-12-21 用户「确认」进入阶段 1+2。阶段 1 重训（80 eps / 27,926 步，`--obs-version v4.1 --history-k 8`，新根 `artifacts/adr082_enemy_threat_obs_v41/`）已启动 `Tvm3ou`；训练完成后执行阶段 2 20 局冻结 eval。Stage C / PPO 微调仍冻结。

**ADR-082 阶段 0 实施记录（2026-12-21）**：
- **代码**：`obs.py` 新增 v4.1 独立函数族（`entity_damage` 预留 `item["damage"]` 字段、默认 0.5；`enemy_eta` 复用 `bullet_eta` 线性外推；`v4_1_enemy_rows` 按 urgency 降序；`ray_obs_v4_1` = 12×7 子弹 + 4×7 敌人 = 112；`pack_obs_v4_1`；`OBS_VERSIONS` 加 `"v4.1"`）；`env.py` 加 v4.1 observation_space（19 scalars / 112 rays / grid 4×64×64）。**v4 路径与旧 ckpt 完全不变**。
- **关键设计**：伤害固定 `0.5/hp` 数值口径，但 `entity_damage()` 读 `item["damage"]` 预留 1.0 伤害特殊弹幕接口；本次回放 item 无 `damage` 字段，恒为 0.5，不改 C#。敌人排序键由距离改为 urgency 降序（ADR-081 子弹教训迁移）。
- **离线验收**：`scripts/adr082_enemy_threat_smoke.py` → **10/10 pass**（`artifacts/adr082_enemy_threat_obs_v41/stage0_smoke.json`）：维度 112/896、敌人 ETA 逼近/背离/重叠、urgency 排序把快速远处敌人排 slot 0、伤害占比随 HP 放大（rays 与 rows 双重验证）、1.0 特殊弹幕预留接口（threat 翻倍）、NaN/缺字段不崩且有限有界、真实回放 offline==online 逐帧一致、K=8 obs_space 对齐 + extractor forward（184/896）、接线契约、ADR-081/079 旧证据 SHA256 不变。
- **回归**：ADR-081 smoke 11/11、ADR-079 7/7、ADR-078 7/7、ADR-077 7/7、ADR-076 7/7、obs_v3 11/11、unittest 18/18 全绿。**未训练、未连 TCP、未进 Stage C**；阶段 1/2 待用户批准。

**ADR-082 阶段 1/2 实施记录（2026-12-21）**：
- **接线**：`bc_train.py` / `eval_bc.py` 加 v4.1 分支（choices、history_k 校验、维度分支 `V4_1_RAYS_DIM=112`、`apply_threat`/`threat_features` 含 v4.1、eval `load_policy` 默认 rays 112）；干跑校验全链路（19→184、112→896、extractor forward）。
- **阶段 1 训练**：`Tvm3ou`（31m33s），80 eps / 27,926 步，`--obs-version v4.1 --history-k 8`，新根 `artifacts/adr082_enemy_threat_obs_v41/`；数据形状 grid `(27926,4,64,64)`、scalars `(27926,184)`、rays `(27926,896)`；LOO acc mean **0.5306** / median 0.5323 / macroF1 0.4084（ADR-081 0.5321 / 0.5365 / 0.4072），final 14 epochs；`bc_policy.pt` / `bc_train_evidence.json`。
- **阶段 2 eval 故障**：首跑 2 局探针 `bfpEzM` 因游戏侧 TCP 连上但 observation 超时失败（`eval_smoke_2ep_tcp_timeout_failed.log` 另存）；用户重启游戏后重跑探针通过（det 30.687s / smp 20.824s）。
- **阶段 2 正式 20 局**：`lMor4H`（5m47s），`artifacts/adr082_enemy_threat_obs_v41/bc_eval_20ep.json`：`det_median=35.561s`（ADR-081 37.4195s，**-5.0%**）、`det_mean=36.8674s`、`det_max=53.61s`（ADR-081 45.155s）、`det_move_entropy=2.0401`、`smp_mean=29.5448s`（+25.1%）、`smp_median=30.1025s`、`death_rate=1.0`；六项门禁全 true → **`bc_pass=true`（仍过门）**。但确定性中位数**未显著优于** ADR-081，按用户决策 (c) 转 ADR-083（MPC 离线教师蒸馏，草案待批准）。结论：v4.1 敌人威胁前置不改变确定性中位数（-5.0%），仅采样策略均值提升；敌人特征缺口不是当前 37.4s→60s 的主要瓶颈。

---

## ADR-083 MPC 离线教师蒸馏（草案，待用户批准；未改代码）

- **日期**：2026-12-21　**状态**：草案，触发自 ADR-082 决策 (c)（v4.1 `det_median=35.561s` 未显著优于 ADR-081 37.4195s）；**未改任何代码/证据，待批准**。
- **背景**：ADR-081（v4 威胁前置）过门到 37.4195s；ADR-082（v4.1 敌人前置）回落到 35.561s → 观测层再加特征已不产生确定性增益。规则 bot 20/20 局 60s 仍是最强下界，但 `rule_bot.py:100` 的 `_bullet_risk` 只是**单步** p+v·τ 外推打分（单步 MPC 雏形）。
- **用户方向**：「可以学它（AiTerra）这个计算的逻辑，但最终还是要以 RL 来呈现」+ 决策 (c)「未显著优于则转 MPC 离线教师蒸馏」；在线 MPC 仍不做（延迟吃 dt、敌人随机 dynamics、与 ADR-080 规则接管互斥）。
- **提案（离线教师，不引入在线控制器）**：
  1. **多步 MPC 教师**：在 `rule_bot.py` 基础上扩展 `motion_planner`，对候选动作做 H 步（如 H=6）rollout：玩家匀速/加速度模型 + 已知弹幕线性外推 + 敌人当前速度外推 + 墙碰撞裁剪，代价 = 预计受伤（`0.5/hp` 加权）+ 逼近惩罚 + 边界惩罚；输出 9 类 move-only 标签。**只做离线标签生成器，不运行时接管**。
  2. **重标数据**：用同一 80 eps / 27,926 步状态（复用 `load_bot_relabel_dataset` 的 raw 重建），生成 MPC 教师标签；与 RuleBot 标签对比一致率（诊断基线 0.1659 BC vs RuleBot），筛选「MPC 与 RuleBot 分歧且 MPC 更优」的状态作为新增离线 DAgger 轮次。
  3. **BC 蒸馏**：沿用 obs v4（或 v3h，取 ADR-081 最强 37.4195s 的 obs 配置作为基线）+ K=8；同一 LOO 口径对比 0.5321；20 局冻结 eval 对照 37.4195s。
- **验收标准（阶段 0，纯离线）**：`scripts/adr083_mpc_teacher_smoke.py` —— rollout 代价单调性（更近弹幕代价更高）、H 步外推时间轴一致、墙边界裁剪不越界、动作标签合法（9 类）、标签不依赖未来信息（只用当前帧 + 已知速度外推）、真实回放重构离线==在线一致、旧证据 SHA256 不变。
- **阶段 1/2（批准后）**：MPC 教师标签生成 → BC 蒸馏（新根 `artifacts/adr083_mpc_distill/`）→ 20 局冻结 eval（门禁不变）；若仍不过/不优于 37.4195s，如实归档负结果，不再叠特征。
- **不做 / 硬约束**：不引入在线 MPC 控制 / 规则运行时接管；不改 reward / `ent_coef` / 动作空间 / 固定房 / 60s 截断 / S3 判据；不改 C#；不覆盖旧证据；不自动进入 Stage C / PPO 微调。
- **决策点（待用户拍板）**：(a) 是否批准阶段 0 离线 smoke 先行；(b) rollout 时域 H 取多少（建议 6 步 / 约 0.3s）与代价权重是否沿用 `0.5/hp` + 边界惩罚；(c) 蒸馏用 obs 配置（建议沿用 ADR-081 的 v4 作为基线，v4.1 已证无增益）。

## ADR-084 先修复规则示范时序，固定最终训练轮数对照

2026-12-21。针对[诊断](../30-reports/fixed-room-audit-20261221.md)中的监督错位，规则示范改用同局下一条动作，原始状态保持不变。复用 ADR-081 的最终 13 轮预算以隔离轮数选择干扰。ADR-084 时序对照完成。固定房 20 局通过 BC 门槛，确定性中位 37.4195 → 46.415 秒（+24.0%），活满 2/10，采样均值 23.6202 → 22.057 秒，活满 0/10。详见[时序修复对照](../30-reports/adr084-alignment.md)。本实验没有检验 ADR-083 多步 MPC。

## ADR-085 在线预测风险、真人模仿和 PPO

2026-12-21。根据用户确认的本地计算方案，将 81 条路径的预测风险作为网络输入并加入方向扣分，前两轮真人示范行为克隆，再沿用环境奖励进行短程 PPO。ADR-085 本地多步预测、真人 BC 和 2,048 步 PPO 微调完成。固定房仅移动，确定性 10/10、采样 10/10 活满 60 秒，分别每秒切换 1.18、6.13 次，真人参考 3.05 次。见[实验报告](../30-reports/adr085-mpc-human.md)。与 ADR-083 的离线教师提案分开记录。

## ADR-086 保留权重，单独评估微调前及无风险输入的策略

2026-12-21。ADR-086 实机对照完成。无预测 BC 0/20、带预测 BC 19/20、上轮 PPO 20/20 活满 60 秒。见[实机对照](../30-reports/adr086-ablation.md)。无预测对照在推理时同样清零五列风险，同时取消其对应的固定扣分。

## ADR-087 分离预测输入和固定风险扣分

2026-12-21。ADR-087 已完成。仅保留预测输入的真人 BC 确定性 5/10、采样 10/10 活满 60 秒。见[无固定扣分实验](../30-reports/adr087-learned-risk.md)。 对同一模型屏蔽预测列改变 668/4,367 个首选动作。网络使用了预测信息，但确定性模式长停步占 29.6%，45 次掉血中 41 次发生于此。保留 ADR-085 PPO 作为生存基线，后续评估同时记录切换频率和连续停步。

## ADR-088 固定权重对照采样温度

2026-12-21。ADR-088 固定 PPO 权重，温度 0.55 下 20/20 满时，平均失血 0.825，切换 3.17 次/秒。长停步占 13.55%，未通过全部验收。见[温度实验](../30-reports/adr088-temperature.md)。 保留温度 0.55 作为操作节奏对照，下一步分析停步结束时机。

## ADR-089 按停步时长和弹道距离检查起步率

2026-12-21。ADR-089 已复查 35 局。连续停步第 3 步且弹道较远时，真人下一步起步率 26.0%，AI 7.2%。见[停步诊断](../30-reports/adr089-restart.md)。 第 4–6 步预计接触时 AI 起步率高于真人，下一轮建议只对弹道较远的停步尝试调整。

2026-12-21 收尾决定。固定房移动拟人化实验已收口。保留 ADR-085 PPO 和 ADR-088 温度 0.55 配置。长停步占比 13.55%，真人参考 6.9%，用户接受该差异，本阶段无待办。 上述调整建议归档，保留原实验判定。

## ADR-090 按受伤风险重新检查停步

2026-12-21。用户观看演示后指出停步受伤。原评估 33 次受伤有 25 次发出停步指令，前一步均能预测来弹接触。以可选的短时保护检验，保持原 PPO、温度及奖励。ADR-090 重新检查停步受伤。开启停步保护后固定房 20/20 满时，停步受伤 25 → 3 次，移动受伤 8 → 18 次，平均失血 0.825 → 0.525。见[实机对照](../30-reports/adr090-stop-damage.md)。

## ADR-091 先验收实际训练环境

2026-12-21。ADR-091 长训前验收未通过。奖励排序倒挂，软重置后初始无敌状态不一致。未启动长训。见[实机验收](../30-reports/adr091-env.md)。 禁止用采样平均成绩替代确定性检查。离线弱化位移奖励的方案保留为反例，未投入训练。

## ADR-092 将伤后保护隔离在回合之外

2026-12-21。三次受伤后立即软重置全部复现旧无敌。仅 PPO 的 Arena 开启严格重置，保护结束后再请求新开局，避免直接修改计时或让敌人提前行动。独立七段重置全部通过。冻结策略有局部连续停步失败，旧奖励倒挂未解决，训练继续暂停。见[重置对照](../30-reports/adr092-reset.md)。

## ADR-093 分开检验折扣偏好和移动奖励

2026-12-21。旧策略回放按 gamma=0.99 复算，满时局 33/72 对倒挂。只扣失血和死亡仍有 11/72 对倒挂，且无伤静止与无伤避弹得分相同。保留诊断，不切换公式或折扣率。先检查确定性停步的方向评分，再设计可从观测解释的奖励。见[奖励复核](../30-reports/adr093-returns.md)。

## ADR-094 分开检查起步概率和方向评分

2026-12-21。网络对停步的偏好抵消了风险扣分。合并移动概率时，真人留出集误起步 52 → 359，不采用。保留九选一，起步时机与方向分别验收。 见[实测记录](../30-reports/adr094-stop.md)。

## ADR-095 固定房有限回合的生存奖励候选

2026-12-21。候选只计秒数、失血和死亡，gamma=1，60 秒为真实终点。复算去掉死亡瞬移分和八步历史依赖。无伤盲走仍能同分，需独立验证拟人化和贴墙。保留旧训练入口与权重。 见[实测记录](../30-reports/adr095-outcome.md)。

## ADR-096 验证候选环境的有限回合和 PPO 缓冲区

2026-12-21。候选环境新增剩余时间列。满时和死亡均为任务终点，未结束的批次切段保留价值估计。原入口、原权重和默认奖励不变。首组采样异常保留，已增加错误帧采集。 见[实测记录](../30-reports/adr096-horizon.md)。

## ADR-097 分离指令保持和实际脱困

2026-12-21。保留预测输入。旧 PPO 在 25 个停步接触帧都首选停步，移除弹道使停步平均优势再增 1.517。消除推墙指令不保证脱困。 见[实测记录](../30-reports/adr097-history.md)。

## ADR-098 首次观测跳号时中止实机验收

2026-12-21。保留连续序号断言。动作 117 → 118 对应观测 126821 → 126823，间隔 150 毫秒，缺帧位置未查明。未重试。 见[实测记录](../30-reports/adr098-preflight.md)。

## ADR-099 记录等待动作确认期间的全部观测

2026-12-22。独立延迟发包复现连续收到两帧、第一帧仍为旧动作的现象，保留严格拒收。原 ADR-098 未定因。将验收写盘和循环垃圾回收移至回合外。六段正常实测未见跳号，旧 PPO 生存门槛失败后暂停。[实测](../30-reports/adr099-sync.md)。

## ADR-100 环境验收与旧 PPO 表现分离

2026-12-22。按用户要求，旧 PPO 仅作反例，退出初始化、采集和放行判断。继承真人 BC 的方向网络并独立建立价值网络，保留预测，不加固定扣分或动作接管。游戏在优化器运行时继续前进，改为整局回合终止后更新，下一次从严格软重置后的新观测开始。[验收协议](../30-reports/adr100-episodes.md)。

## ADR-101 从独立真人 BC 动作网络开始 PPO

2026-12-22。按 ADR-100 采用完整回合的在线采样与局间更新，先四局小批。保留训练和冻结评估的区别，分别检查确定性和采样，判断局内停步与受伤关联。旧 PPO 无参与。[方案](../30-reports/adr101-ppo.md)。

ADR-101 结果。新模型确定性同段两次掉血，触发停止。四局采样为训练数据，不当成独立评估。保留新权重与严格验收标准，等待用户决定。

## ADR-102 先区分采样覆盖、优势和动作排名

2026-12-22。训练 3,491 步没有一次已停六步且三步内有可避接触的决策。确定性 6 次均继续停步。12 次掉血的小批优势全部为负，四次更新逐参数复现。保留现有奖励、时长列及训练权重，建议独立检查采样覆盖。[复核](../30-reports/adr102-coverage.md)。

## ADR-103 新 PPO 的温度对照因游戏时钟超限中断

2026-12-22。首局 135324 → 135325 确认连续，游戏时钟在相邻 Unity 帧间推进 0.21 秒。保留严格拒收，未测温度 0.55，不做覆盖结论。见[计时记录](../30-reports/adr103-temperature.md)。

## ADR-104 后台重置与聚焦卡顿分开排查

2026-12-22。断开期间仍观察到反复死亡和刷怪。游戏私有提交已约 14.9 GiB，未取得切回时段数据，暂不判定泄漏或渲染故障。未改动插件，建议先处理固定房空闲行为。[只读排查](../30-reports/adr104-background.md)。

## ADR-105 固定房断开暂停与切回实测

2026-12-22。只恢复插件自己发起的固定房暂停，保留死亡保护，排队重置在恢复后执行。旧 PID 切回时高读页伴随约 4 分 45 秒 GPU 无活动，随后出现泛光渲染错误。按用户要求遇到新问题先停。已完成候选构建，待旧进程正常退出后再做实机对照，不修改画质、存档或 PPO 计时上限。见[记录](../30-reports/adr105-idle.md)。

ADR-105 实机补记。用户结束旧进程后已部署，自动暂停与重连通过。首次连接前仍允许手动游戏。新进程的 ADR-103 首步观测 90 → 93 跨两帧旧动作，合计 216 ms，原始观测连续。保持严格拒收，不重试或修改策略，待决定是否分段计时。[对照](../30-reports/adr103-temperature.md)。

## ADR-106 连接前预热，保留原采样覆盖标准

2026-12-22。预热降低首次采样开销，随机流与策略参数不变，未复现上次 76.21 ms。八局 6,600 步均通过时序核验。温度 0.55 的两次紧迫机会均起步，缺少继续停的反例。按 ADR-103 结束对照，不追加种子，不扩大紧迫窗口，不将冻结采样用于更新或抵扣正式验收。建议先离线检查两次起步时的动作排名。[报告](../30-reports/adr106-startup.md)。

## ADR-107 保留两次起步的区别，不靠降温修复确定性停步

2026-12-22。八个紧迫帧中只有第 2 对第 607 步首选移动。第 3 对第 824 步采样选中第三名向左，当步即满时。确定性两次受伤前五项停步风险均为 1，降温反而让停步概率超过 95%。不调整温度或行为规则，不从八帧推断泛化。待确认是否离线分解分差并用真人留出集检查误起步。[报告](../30-reports/adr107-restart.md)。

## ADR-108 保留风险与停步输入，先复核示范结果

2026-12-22。固定原最佳移动做分差分解后，确定性六帧的停步倾向已存在于共享网络。风险总体支持移动，前两步风险列的局部导数在 BC 和新 PPO 上均为正。去掉停步标记或缩短时长会显著增加误起步或漏掉真人起步。保留现有模型和奖励，建议复查真人 39 个训练紧迫帧和 2 个留出紧迫帧的后续动作与实际伤害。[证据](../30-reports/adr108-scores.md)。

## ADR-109 将开局等待与操作中的停步分开

2026-12-22。ADR-087 独立加载真人原始动作对，包含 ADR-067 记录的两段开局等待。它们贡献 26/29 个紧迫继续停步标签，另外 3 个来自一次先掉血再起步。训练批已操作的 10 段中 9 段立即起步，留出两次立即起步均随后掉血。暂停在数据问题处，不改奖励或训练。建议离线对照仅排除两段已知等待中的停到停标签，不虚构方向。[回放核对](../30-reports/adr109-human.md)。

## ADR-110 独立清洗副本，暂不采用新 BC

2026-12-22。按原观测历史只剔除两段等待的 206 个停到停对，原 BC 参数复现后用清洗副本重新训练。新模型在受伤前更愿意起步，但真人保持同方向时选停比例由 15.03% 增至 31.73%。样本量、洗牌顺序与更新次数同时变化，单种子不能归因。保留数据和模型，未替换入口、未训练 PPO。[结果](../30-reports/adr110-clean-bc.md)。

## ADR-111 按单训练种子隔离开局等待标签的损失

2026-12-22。用户确认沿用训练种子 20261221。两组共用索引、批次分母和初始化，原组精确复现。置零组中途误停 375/2,635，较原组少 21 帧，误起步增加 22 帧。保留为离线候选，暂不接入 PPO。未改变游戏种子或采样方式。[报告](../30-reports/adr111-paired-bc.md)。

## ADR-112 区分真人起步帧命中和整段首次起步

2026-12-22。置零组新增 12 次起步帧跟随，其中 8 次在同一段内已提前建议移动。严格同时同向仍为 7/235，容许提前一步的同向命中 9 → 14。新增误起步影响的 12 个新段中，3 段的首次方向相差至少 135°。保留原始标签与严格指标，提前一两步只作补充。暂不把候选接入 PPO，建议单独核对冻结策略实机表现。[逐段证据](../30-reports/adr112-starts.md)。

## ADR-113 冻结清洗 BC 单局验证与 PPO 分开

2026-12-22。前台运行一局确定性实测，保留环境时钟，BC 只读原 9×16。满时无伤，所有起步有位移，最长停步在预测弹丸接触前起步。仍有 22.88% 的步处于长停步，未遇三步内紧迫接触。保留为独立对照，不把该局计为 PPO 成绩。[证据](../30-reports/adr113-watch.md)。

## ADR-114 冻结 BC 保留为固定房对照

2026-12-22。按用户要求做简短稳定性检查。四局均满时，未出现连续受伤或动作执行卡住。两次轻伤均在长停步时发生，保留为已知局限，本轮不调参或追查。四局不计入 PPO 验收。[记录](../30-reports/adr114-stability.md)。

## ADR-115 单种子、小幅度的清洗 BC 微调

2026-12-22。学习率 5e-5，每局 3 轮、每批 128，clip 0.10，目标 KL 0.003，gamma 1，GAE λ 0.95，不额外奖励熵。训练 3,320 步后参考 KL 0.000538。短批通过，正式首局两次长停步掉血。训练只有两次紧迫起步，没有紧迫继续停步样本。保留冻结 BC，不替换入口，不自行改变行为门槛或继续训练。[实测](../30-reports/adr115-ppo.md)。

## ADR-116 冻结新 PPO 采样，分开记录覆盖、受伤与批次完成度

2026-12-22。第 34 局死亡后封存原批次，保留死亡终局，未改停止规则。6 段紧迫机会中两段延迟起步，其中一段在起步当步受伤。没有持续停至受伤的反例。随机动作和确定性首选的长停步占比差异明显，不能用本批成绩替代正式验收。暂不据此修改奖励、参数或更新权重。[结果与复验](../30-reports/adr116-sampling.md)。

## ADR-117 补采允许完整自然死亡，正式验收维持原规则

2026-12-22。用户批准按原计划补齐第 35 至 64 局。仅补采批次在完整死亡终局时允许 survival 标记，保留原记录及其他行为、时序检查。第 57 局自然死亡后正常继续。合计 64 局中持续停至受伤仍为 0，保留冻结权重，不把随机采样成绩计作正式通过。[采样结果](../30-reports/adr117-sampling.md)。

## ADR-118 用局面解释移动与停步

2026-12-22。按用户提出的目标，将驻足观察、刹停避险、遇险未动和移动方向可行性分开。沿用已有预测做离线复核，分类只读决策前信息和指令，结果独立统计。保留目的不明的移动，不把所有移动视为有效避险。未来瞄准和开火可与站位分别记录。当前不改变 Demo A 动作、奖励或模型。[行为定义与证据](../30-reports/adr118-behavior.md)。

## ADR-119 将平稳时的动作保持与遇险时的反应分开评估

2026-12-22。复验真人留出五局、清洗训练来源十局及随机 PPO 64 局。同一平稳驻足观测下真人继续停步 82.45%，首选 96.33%，抽样期望 54.67%。平稳移动时两种输出都比真人更容易中断原方向。后续分别跟踪移动、驻足与危险下的起步和方向，不直接奖励重复指令。[基准与局限](../30-reports/adr119-human-behavior.md)。

## ADR-120 保留冻结模型原温度

2026-12-22。按前两批四项最大绝对偏差选出的 T=0.15 仍差 17.60 个百分点。第三批平稳移动保持率提高，但真人遇险起步时选可行方向的概率下降 5.53 个百分点，已有失败帧的停步偏好被放大。保留 T=1，不将候选用于实机或训练。[对照](../30-reports/adr120-temperature.md)。

## ADR-121 分开诊断是否起步和移动方向排序

2026-12-22。两模型在 55 个留出遇险驻足决策中的动停选择完全一致。12 个真人起步但模型停步的决策中，PPO 可行方向概率合计都超过停步，单个方向却都排在停步之后。另有 18 个真人继续等的决策模型选择移动。保持与停步标记在上一动作是停时取值相同，合并分解，不据此删特征或全局压低停步分数。[评分与证据](../30-reports/adr121-action-scores.md)。


## ADR-122 保留原确定性选择，先复核真人动作切换时机

2026-12-22。football-paris 证明 PPO 可按动作类型有条件地学习方向。冻结九分类按移动合计概率先选动停后，留出 55 个遇险驻足决策中移动 54 次，真人只动 31 次。先检查按段时差及关键帧分布，暂不采用固定分组。未验证单独训练动停分支的效果。[源码与同帧比较](../30-reports/adr122-grouped-actions.md)。

## ADR-123 按停步段诊断动作切换

2026-12-22。清洗训练来源中，31 次真人遇险起步但 PPO 首选停的决策，30 次到起步时为止整段无移动建议。按局交叉预测的高误差集中在切换帧。已有三倍切换权重，先固定切换总权重做一次离线对照。[时机与关键帧](../30-reports/adr123-timing.md)。

## ADR-124 不采用本次关键帧 BC

2026-12-22。按历史误差在所有切换帧间分配权重，真人留出遇险起步选可行方向增加 8 次，刹停命中却减少 25 次，五个历史紧迫决策仍全停。停止在离线对照，不接入 PPO。建议分开核对各类切换的总权重变化。[结果](../30-reports/adr124-keyframe-bc.md)。

## ADR-125 不采用按类别分别归一化的关键帧 BC

2026-12-22。分开加权后，刹停命中从合并加权的 34 次回升到 66 次，但保持移动时误停从 218 次升到 464 次，高于清洗 BC 的 375 次。遇险仍等待时误起步也高于清洗 BC。保留现有模型，不继续调关键帧权重，条件动作分支待单独验证。[实验](../30-reports/adr125-balanced-bc.md)。

## ADR-127 双头 BC 保留为离线对照

2026-12-22。共享编码器，独立动停决策与条件方向选择。训练权重与 ADR-111 一致。双头在两段历史受伤前都能选到可行方向，但在危险出现前已经建议移动，真人持续停步时误起步 700/979。暂不接入 PPO。下一步可单独检验动停损失中三倍切换权重的影响。[证据](../30-reports/adr127-conditional-bc.md)。

## ADR-128 动停等权仍未通过真人对照

2026-12-22。只把动停分支改为有效样本等权，方向分支保留三倍切换权重。真人等待时误起步减少 621 帧，但遇险等待时仍全部选择移动，刹停跟随仅 5/234。仅保留为离线候选。建议先检查现有观测能否区分切换时机。[对照](../30-reports/adr128-equal-gate.md)。

## ADR-129 优先验证多帧观测变化和全局新弹历史

2026-12-22。按局留一后，多帧对真人刹停、三秒时间分布对未来六步新弹均有十局一致的改善。射手归属缺少 ID 且 347/966 颗来源不明，先不使用单敌人发弹间隔。下一轮将两类信息分开检验，用真人动停与历史受伤片段评价策略，保留现有奖励与实机配置。[离线诊断](../30-reports/adr129-shot-history.md)。

## ADR-130 暂不把全局发弹历史直接用于正式动作决策

2026-12-22。多帧组加三秒历史后，维持方向与刹停的训练排序从 0.800 到 0.811，留出却从 0.654 到 0.631。固定总数和最近 0.4 秒，仅倒排更早的记录使 5 次可行起步变成停步。保留两个离线候选，均只过两项。未实测换敌，不把输入扰动视为真实跨敌种表现。[对照](../30-reports/adr130-temporal-bc.md)。

## ADR-131 用短期差分扩展 PPO，BC 只初始化动作网络

2026-12-22。此前四局更新和冻结采样无法检验更长的在线学习。固定 64 局，加入前 1、3、6 步差分，新权重初始为零。选用 ADR-111 清洗 BC，独立新建价值网络与 Adam，不接旧 PPO 或三秒发弹历史。保留单局 KL 上限，取消相对 BC 的累计上限。冻结最终权重，短验通过后交替正式测试。时间跳变时只在确认前台恢复后按原种子重采，失败局隔离。行为失败保留首个结果。[验收方案与记录](../30-reports/adr131-temporal-ppo.md)。

2026-12-23 补记。原第 54 局触发 59/491 贴墙停滞，含 30 步主动停步。保留失败，在续训对照中以 29/329 发出移动却在墙边受阻来核对训练期 10% 上限，允许首次更新这局。正式维持原标准，第 6 局贴墙超限。另行冻结诊断中第 7 局确定性长停受伤两次，未继续追加或替换模型。两处停步都已观测到弹道风险，固定时间差分也未翻转首选。保留原始验收结果，暂不使用动作接管或全局概率合并。

## ADR-132 混合采样可用于新的在线对照

2026-12-23。冻结同一初始策略 16 对，混合组每分钟紧迫长停决策 1.25，原组 0.0625。混合组有 16 段，其中仅 3 段选择过继续等。第 13 对连续三次首选停步并受伤。只用于扩大训练时覆盖，正式行为评估仍按原分布和确定性选择。须按实际混合分布计算训练概率、熵和更新偏移。旧录像不进训练。[实测与复验](../30-reports/adr132-coverage.md)。

## ADR-133 混合采样按真实分布更新，首批未通过真人误停检查

2026-12-23。学习率 0.000025，清洗 BC 初始化后新采八局，按混合分布计算动作概率、熵与 PPO 更新，原分布和混合分布分别核对 KL。训练满时 8/8，短验满时 2/2。真人同向误停由 375 增到 386，遇险可行起步仍为 19/31。按预注册停止扩训和正式验收。训练中仅一段紧迫等待，第一帧更新后首选起步，三段旧受伤片段均未改选。保留失败，不改奖励或增加规则接管。[报告](../30-reports/adr133-mixed-ppo.md)。

## ADR-134 以 512 局为训练预算

2026-12-23。用户指定 512 局，采用独立新种子和清洗 BC 初始化，沿用 ADR-133 的混合采样和学习率。单局行为波动与真人留出差异按阶段报告，严重持续异常才中止训练。环境和更新数值检查仍逐局执行。每 16 局标记存档，每 64 局补两种冻结评估，末次固定权重交替各 50 局。[方案](../30-reports/adr134-512.md)。

结果通过固定房间生存验收，100 局正式评估满时、无长停受伤。真人动作一致数从 2,988 降至 2,162（共 4,367 次）。保留第 512 局权重及全部行为失败记录，未部署。仅扩展异常尝试隔离流程，旧回执叠加跳帧和局中读超时需按原种子回放前缀并核对通信尾部，整次尝试无更新。

## ADR-135 沿用已有的移动与翻滚接口

2026-12-23。用户要求先更新文档。沿用 ADR-053 和 ADR-055 的两个开关，目标为 `move_only=False`、`roll_enabled=True`，恢复 `MultiDiscrete([9, 2])`。ADR-134 的多帧策略只输出一个移动编号，另外固定写入零翻滚位，后续需同步调整策略、动作记录和复验。保留仅移动对照，未更改奖励或发起训练。[调用路径与验收](../30-reports/adr135-move-roll.md)。

2026-12-23 补充目标。训练阶段保持原三敌环境、观测和奖励不变，仅增加翻滚动作。训练成功后冻结模型，在原三只普通子弹怪之外加入一只蓝色霰弹枪敌怪。四敌组合留作独立测试，避免提前接触新敌人影响学习结果的判断。该对照同时改变敌人数和弹型，只评价组合变化下的表现。
