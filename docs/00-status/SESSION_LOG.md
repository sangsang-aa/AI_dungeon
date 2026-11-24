# 会话日志（SESSION_LOG）

> 只追加，不修改历史。
> 每次会话结束追加一条；没有记录的工作，视为没发生。

## 记录模板

```markdown
## YYYY-MM-DD 会话主题
- 做了什么：
- 为什么：
- 结果 / 证据：
- 遗留问题：
- 下一步：
```

---

## 2026-11-08 S0：游戏侧可行性验证

- **做了什么**：搭 BepInEx + `EtgGym 0.1.0` 插件，完成 E1–E5 五个实验，重新构建并部署。
- **为什么**：验证能否在不使用虚拟手柄的情况下稳定控制游戏；这是整个项目的 go/no-go。
- **结果 / 证据**：
  - E1 移动位移 5.563；`ForceStartDodgeRoll=True`；射击 `bullets=1`。
  - E2 `forceAimPoint=(209.13,82.44)`，`unadjustedAimPoint` 稳定。
  - E3 生成 3 个 `BulletMan(Clone)`，清理后 `roomAll=0`。
  - E4 `static=1, harmony=1, find=1`，累计 `added=94/removed=93`。
  - E5 `timescale=2.0` 跑 60 秒，无穿模/卡动画。
  - 详见 `docs/30-reports/S0-report.md`、`docs/10-design/game-api-notes.md`。
- **遗留问题**：
  - 失焦会暂停（`Time.timeScale=0`），S1 必须加看门狗。
  - `QuickRestart` 可能写坏存档，训练禁用。
  - F12 与 Steam 截图冲突。
- **下一步**：S1 固定房间 + 软重置 + TCP。

---

## 2026-11-08 Python 训练环境安装

- **做了什么**：用 uv 安装 Python 3.12.16，在 `D:\AI_dungen\.venv` 建虚拟环境；安装 PyTorch 2.11.0+cu128、SB3 2.9.2、Gymnasium 1.4.0、TensorBoard 2.21.0。
- **为什么**：为 S2/S3 的训练和 CartPole/LunarLander 学习样例做准备；系统 Python 3.14 不动。
- **结果 / 证据**：
  - `scripts/check_env.py` 输出 `ALL OK`。
  - CUDA 可用，GPU 为 RTX 5060 Ti，capability `(12, 0)`。
  - `.venv` 约 4.45 GB，已加入 `.gitignore`。
- **遗留问题**：系统仍默认 Python 3.14；使用时要显式调用 `.venv\Scripts\python.exe`。
- **下一步**：按 `docs/learning-plan.md` 跑 CartPole。

---

## 2026-11-08 建立项目记忆系统

- **做了什么**：新增 `AGENTS.md`、`docs/00-status/STATE.md`、`docs/00-status/NEXT.md`、`docs/00-status/DECISIONS.md`、`docs/00-status/GLOSSARY.md`、`docs/00-status/SESSION_LOG.md`、`docs/40-ops/RUNBOOK.md`。
- **为什么**：防止上下文压缩/换会话后丢失进度和决策；让项目可以靠文件恢复。
- **结果 / 证据**：新会话按 `AGENTS.md` 的开场协议，5 句话复述当前状态即可继续。
- **遗留问题**：需要每次会话坚持更新，否则文件会过期。
- **下一步**：S1 任务 1（固定房间 + 出生点）。

---

## 2026-11-08 S1-A：固定房间 + 出生点 + 20 次一致性

- **做了什么**：
  - 新增 `Arena/ArenaController.cs`：入口房间识别、玩家传送、3 个 Bullet Kin 固定偏移生成、清除、枪/手修复。
  - `J` 内置 20 次一致性测试；`H` 测试模式（无敌）；`O` 保存彩虹模式关闭。
- **为什么**：把“固定房间 + 3 敌人”做成可重复的 S1-A 基础。
- **结果 / 证据**：
  - `consistency test DONE cycles=20/20`；`roomAll` 生成后 3、清除后 0；玩家/敌人局部坐标 20 次一致。
  - 彩虹模式：`rainbowRunToggled True -> False IsRainbowRun=False; Save=True`。
  - 跨重启：固定 seed `20261108`，两轮 `base=(11,84) dims=(20,20)`、玩家/敌人 local 完全一致；Task 1 完成。
- **事故 / 修复**：
  - 运行时 `ClearPrimaryPlayer + LoadCharacterSelect` 换 Pilot → 玩家对象/枪挂点损坏、无法射击。已禁用运行时换角色（ADR-014）。
  - `PreventPausing=true` → `AcceptingNonMotionInput=false`，朝向/射击锁死。已移除全部赋值，改 `ForceUnpause` watchdog（ADR-015）。
- **遗留问题**：
  - `Knav3` 枪本身状态正常（ammo/infinite/挂点均正常）；锁定已修复，射击是否恢复待用户最终确认。后续用 Pilot 起始枪做基线。
- **下一步**：房间软重置。

---

## 2026-11-08 S1-B：房间软重置

- **做了什么**：
  - 新增 `ArenaController.SoftReset`：清当前房间全部敌人、清全部子弹、回满血、走 `Setup` 复位玩家并重新生成 3 敌人。
  - `P` 单次软重置；`T` 20 次软重置测试（测试模式无敌）。
- **为什么**：训练 episode 重置不能用 `QuickRestart`，必须房间内软重置。
- **结果 / 证据**：
  - `soft reset test DONE cycles=20/20`；`soft_reset_ok=20`。
  - 清敌 `3->0`（19 次；首轮 0->0）；`roomAll=3`、`bullets=0`。
  - 玩家世界坐标 20 次稳定 `(63.25,39.13)`；`clear projectiles after=0` 20 次。
  - 退出游戏后 Steam 重启成功，存档可读。
- **关键 API 发现**：`SpawnManager.Despawn` 只回池，不保证调用 `Projectile.OnDespawned`；必须先 `p.OnDespawned()`，否则 `AllProjectiles` 会累积已回池子弹（实测 9 个不消失）。
- **遗留问题**：无（Task 2 验收通过）。
- **下一步**：Task 3 TCP + JSON 最小闭环。

---

## 2026-11-08 存档整理与显示设置

- **做了什么**：把当前 live 存档保存为唯一备份 `backup/saves_current.zip`；删除 `backup/` 里所有旧备份/诊断副本。
- **为什么**：多次恢复不同备份导致语言/分辨率/进度混乱；canonical options 格式曾被游戏删除，回落到英文默认。
- **结果 / 证据**：
  - 唯一备份：`backup/saves_current.zip`，含 `SlotA.save`（最新进度）、`SlotA.options`、`steam_autocloud.vdf`。
  - options：`CHINESE / 1440x1080 / WINDOWED / Pilot`。
  - 游戏目录自带 `SlotA.backup.*` 未动。
- **关键结论**：
  - AutoBoot 程序化 `Foyer.OnSelectedCharacter` 会导致枪 `gunLocal.z≈3.0`；手动选 Pilot 正常。
  - `BootInvulnerable=true` 会让 AI 不把玩家当目标，敌人不开火；设为 false 后正常。
  - 当前 `AutoBoot=false`，不再自动程序化选人。
- **下一步**：修 AutoBoot（正常选人 UI 或 mid-game 快照），再做 10 分钟无人值守。

---

## 2026-11-08 V0/V2/AutoBoot 二分诊断

- **做了什么**：按“只诊断、不改行为”跑 V0a/V0c/V2/AutoBoot；加 focus/render、gunParent/gunLocal、enemy sealed/engaged/state、projTotal/active 诊断。
- **结果**：
  - V0a 手动、无 TCP/Harmony/AutoBoot：枪正常，不分离。
  - V0c 正常房间 BulletKin：`sealed=True, engaged=True, spec=True, shooter=True, state=Normal`，有子弹。
  - V2 手动 + 我们的 `Setup`：枪正常，`projTotal=2 active=2`。
  - AutoBoot：正常 UI 选 Pilot 成功；但自己 `StartFirstFloorFromFoyer` 进层后 `gunLocal.z≈2.5~3.0`；直线自动走门在 `(28.8,37.3)` 被挡。
  - `BootInvulnerable=true` 会让 AI 不把玩家当目标，敌人不开火；false 后正常。
- **结论**：TCP/Harmony/Setup/传送不是根因；根因是 AutoBoot 的程序化选人/程序化换层 + 直线走门。
- **当前状态**：`AutoBoot=false`，正常 UI 选 Pilot + 手动走门是可靠路径。
- **下一步**：实现路径寻路或 mid-game 快照，再恢复 AutoBoot。

---

## 2026-11-08 S1-B 死亡拦截（Demo A 方案 C）

- **做了什么**：
  - 新增 `[Training] DeathGuard`；Harmony 拦截玩家 `HealthHaver.Die`。
  - 死亡时恢复 1 HP、阻止死亡流程，下一帧调用 `SoftReset`；清 3 敌、清 active 子弹、回满血、回固定点、重新生成 3 敌。
  - 验证流程：手动选 Pilot、正常走门进 1-1、按 F4 生成敌人，站着挨打。
- **为什么**：C 方案需要每局重置，不能让 HP=0 回 Breach；Autoboot/A/B 暂不做。
- **结果 / 证据**：
  - `[S1-B] death intercepted; soft reset queued`
  - `clear enemies before=3 roomAll=0`
  - `clear projectiles before=4 despawned=0 destroyed=4 after=0`
  - `soft reset done ok=True` / `death guard reset ok=True`
  - 未回 Breach；重置后 `gunParent=GunAttachPoint`、`gunLocal=(-0.2,0.2,0.0)`。
- **当前状态**：`AutoBoot=false`、`DeathGuard=true`、`BootInvulnerable=false`；正常游玩前把 `DeathGuard` 设回 false。
- **待验证**：连续 10 次死亡拦截；重置后站在出生点时敌人暂未出弹，需移动确认是否为掩体/视线。
- **下一步**：继续 S1-C TCP/观测；F4 仅做首次 Setup，不自动召唤。

---

## 2026-11-08 S1-C TCP 10 分钟稳定性（1-1）

- **做了什么**：只开 `EnableTcp=true`，保持 `DeathGuard=true`、`AutoBoot=false`；手动选 Pilot/走门/F4 后，在 1-1 固定竞技场跑 `echo_test.py --duration 600 --no-shoot`。
- **结果 / 证据**：
  - `obs_count=26981`，`reconnects=0`，`enemies=3` 全程。
  - 39 次死亡拦截，39/39 `death guard reset ok=True`；每次 `hp=3.0/3.0 prevent=False`，3 敌，active 子弹清零。
  - TCP 两次连接（5s 烟测 + 600s 测试）均正常断开；`Exception=0`。
  - `roundtrip p95=22.56ms`；`last_action_latency_ms` p95=22.67ms 含 4 帧等待，`max=8077ms` 是首个 obs 读到上一个 client 的旧 action，不是处理延迟。
  - 游戏侧 `ts=1.00 paused=False focus=True`；重置后 `gunParent=GunAttachPoint`、`gunLocal=(-0.2,0.3,0.0)`。
- **噪音**：60 条 `Tried to spawn a BulletMan(Clone) in an invalid location`，来自 Unity 房间原生生成；`roomAll=3`，不影响测试。
- **断线重连**：连接 → 断开 → 1s 后再连接成功；`obs_seq 27207 → 27208`，两次 `enemies=3`。
- **结论**：S1-C 10 分钟稳定性与断线重连通过；仅剩 `parse_ms` 延迟口径。
- **下一步**：补 `parse_ms`，或进入 S1-D Gymnasium 封装。
---

## 2026-11-08 S1-C parse_ms 收尾

- **做了什么**：`TcpAction` 增加 `ParseMs`；`OnActionLine` 在后台线程测量 JSON 字段解析耗时；obs 增加 `last_action_parse_ms`；`echo_test.py` 汇总 `server_parse_ms`。
- **为什么**：原 `last_action_latency_ms` 含每 4 帧发送等待（约 22ms），不能用于 <5ms 验收。
- **结果 / 证据**：
  - 30s：`obs_count=1349`，`reconnects=0`，`enemies=3`。
  - `server_parse_ms p50=0.000 p95=0.000 max=0.541`。
  - 动作仍生效；HP 被打到 0 后死亡拦截/软重置正常。
- **结论**：S1-C TCP + JSON 全部验收通过；下一步 S1-D Gymnasium 封装。
---

## 2026-11-08 S1-D EtgGymEnv 封装

- **做了什么**：
  - C# 协议增加 `reset` action；`SoftReset` 后 obs 返回 `reset_ack_seq` / `reset_ok`。
  - `python/etg_gym/env.py` 新增 `EtgGymEnv`：懒连接 TCP、`reset()` 等待 ack、`step()` 发送完整 `MultiDiscrete([9,16,2,2,2,2])`。
  - MVP obs：`player(5)` / `enemies(3,5)` / `counts(4)`；`reward=0`；60s 截断。
  - `scripts/env_smoke_test.py`；`ipc.send_action` 增加 `reset`。
- **为什么**：把 S1-C TCP MVP 变成可被 SB3/Gymnasium 使用的环境，S2 再替换观测/奖励。
- **结果 / 证据**：
  - 5s：225 steps；`reset_ok=True`；3 敌；二次 reset ok。
  - 30s：1350 steps；3 敌；HP 到 0 后死亡拦截/软重置；二次 reset ok。
  - C#：`[S1-D] TCP reset seq=... ok=True`；`soft reset done hp=3.0/3.0`；`queuedAnim=False`。
  - `check_env` 在 step 确定性断言失败：实时 obs/info 的 seq/time 每帧变化；已记录并改用空间 `contains` + 实机循环。
- **结论**：S1-D 完成；下一步 S2 观测（grid/scalars/rays）+ reward。

---

## 2026-11-08 S1 收尾 / S2 启动

- **做了什么**：确认 S1-A/B/C/D 完成；把 AutoBoot/TrainingBoot 与 S1-E 标记为延后；`NEXT.md` 切换到 S2；新增 `docs/20-tasks/S2-obs-reward.md`。
- **为什么**：S1 核心链路已经能“手动进 1-1 + 软重置 + TCP + Gymnasium reset/step”；继续修 AutoBoot 会重新引入已排除的变量（ADR-018）。
- **结果 / 证据**：S1 证据见 `docs/00-status/STATE.md`；S2 任务与验收见 `docs/00-status/NEXT.md`、`docs/20-tasks/S2-obs-reward.md`。
- **遗留问题**：AutoBoot（ADR-018）、S1-E 独立看门狗断言、TrainingBoot。
- **下一步**：S2-A C# 观测 v2（active 子弹 / 墙 / 标量 / death_count）。
---

## 2026-11-09 S2 观测 v2 + Reward v1（实现）

- **做了什么**：
  - C# `BuildObservation` 升级 version=2：玩家资源/速度/枪、房间 sealed/cleared/floor/墙缓存、敌人速度/半径、active 敌弹 items、`events.death_count`。
  - `ArenaController.GetWallCells` 进房采样一次（含 2 格 margin），JSON 实测 2389B/帧。
  - Python `obs.py`：grid 7×64×64、scalars 20、rays 32；`env.py` 改为 Dict obs + reward v1。
  - `scripts/baseline_random.py`、`scripts/obs_preview.py`。
  - 修复复活后枪/手渲染 override：`RepairPlayer` 清 `ClearDeadFlags` + `ToggleGunRenderers/HandRenderers(true)`。
- **证据**：
  - v2 样本：walls=172、3 敌、active 敌弹 items、`death_count=0`、JSON 2389B。
  - 5s：grid/scalars/rays shape 正确；无子弹 rays=0，有子弹 rays=4/8。
  - 靠墙 grid 预览：`artifacts/obs_v2_wall_preview.png`（墙 512 格）。
  - 2 局：均 `reason=death`、reward 20.4/40.1、无 NaN；用户确认复活枪贴图可见。
- **下一步**：10 局随机基线结果、60s/10min TCP 复测、文档收尾。
---

## 2026-11-09 S2 随机基线与枪渲染修复

- **做了什么**：
  - 完成 S2 v2 JSON / Python grid/scalars/rays / reward v1。
  - 修复复活后枪/手贴图隐藏：`RepairPlayer` 清 `ClearDeadFlags`，并调用 `ToggleGunRenderers(true, "")` / `ToggleHandRenderers(true, "")`。
  - 10 局随机基线写入 `artifacts/s2_baseline_random.json`。
- **结果 / 证据**：
  - 10 局全部 `reason=death`；`mean_reward=51.4367`，`mean_survival=20.1075s`，`mean_damage=2.5`，`mean_steps=928.1`。
  - reward 有限、无 NaN；死亡拦截/重置正常。
  - v2 JSON：`walls=172`，`json_len=2389B`；grid 预览靠墙 512 墙格。
  - 用户确认复活后枪贴图可见。
- **下一步**：等 v2 600s TCP 压测结果，然后进入 S3 PPO。
---

## 2026-11-09 S2 收尾：v2 600s 与最终基线

- **结果**：
  - v2 TCP 600s：26962 obs、reconnects=0、enemies=3 全程、`server_parse_ms p95=0.000ms`。
  - 游戏侧 65/65 次 `death guard reset ok=True`；`S2] wall cache=1`；`Exception=0`。
  - 10 局随机基线：mean_reward=51.44、mean_survival=20.11s、mean_damage=2.5、mean_steps=928.1、deaths=10/10。
- **枪贴图**：`RepairPlayer` 清渲染 override 后用户确认复活可见。
- **结论**：S2 完成；下一阶段 S3 PPO（SB3 MultiInputPolicy）。

---

## 2026-11-09 S2 收尾 / S3 计划（仅文档）

- **做了什么**：确认 S2 完成；把 S3 计划写入 `STATE.md` / `NEXT.md` / `DECISIONS.md` / `GLOSSARY.md`，并新增 `docs/20-tasks/S3-ppo.md`。本轮不改代码。
- **为什么**：S2 基线显示 `928.1 steps / 20.11s ≈ 46Hz`，与设计的 15Hz 不一致；`0.067/step` 实际约 3/秒。S3 必须先修决策频率与奖励尺度，再上 PPO。
- **关键决策**：ADR-022 时间驱动 15Hz；ADR-023 按 dt 计奖励；ADR-024 Demo A 用 2D 动作 wrapper（move+roll）。
- **证据**：10 局基线 mean reward 51.44 / survival 20.11s / steps 928.1；v2 600s 26962 obs / 0 重连。
- **下一步**：S3-A 决策频率 + dt reward + 2D 动作。

---

## 2026-11-09 学习文档移出工程

- **做了什么**：把 `docs/learning-plan.md` 移到 `D:\VS Code\ETG_selfLearning\docs\01-学习路线.md`；学习区新增 14 天任务文件夹、环境/术语/索引/阅读方法文档、CartPole 脚本。
- **为什么**：学习与工程解耦，避免工程文档越来越杂；学习区可以独立备份、搬走。
- **结果**：`AGENTS.md` / `STATE.md` 的学习计划路径已更新为绝对路径；工程 `docs/` 不再保留学习计划副本。
- **下一步**：学习按 `D:\VS Code\ETG_selfLearning\README.md` 走；工程继续 S3。

---

## 2026-11-20 文档按功能重组 + S2.5 控制台计划

- **做了什么**：
  - `docs/` 重组为 `00-status/`、`10-design/`、`20-tasks/`、`30-reports/`、`40-ops/`；
  - 新增 `docs/README.md`（导航 + 旧路径映射）；
  - 新增 `docs/20-tasks/S2.5-console.md`（后台训练 + Pygame 控制台，P0–P4）；
  - 更新 `STATE` / `NEXT` / `DECISIONS` / `GLOSSARY`。
- **为什么**：S3 前需要“后台训练 + 可视化控制台”；文档也需要按功能分层，避免根目录堆积。
- **结果**：全仓库 Markdown 的旧路径已批量替换；历史记录里若仍有旧链接，按 `docs/README.md` 的映射查找。
- **下一步**：S2.5-P0 关 `KeepGameFocused` + 30 分钟测试；不够再打 Harmony 暂停补丁。

---

## 2026-11-20 建立 console 分支 + S2.5-P0 配置就绪

- **做了什么**：
  - 从 `main` 建 `console` 分支（未提交改动随分支带过；上一会话的文档重org + S2 代码保持未提交，未擅自 commit）。
  - 按 `AGENTS.md` 开场协议复述 5 句话，用户确认无误后开始 S2.5-P0。
  - 实测生效配置 `<游戏>\BepInEx\config\com.etggym.demo.cfg`：`PauseWatchdog=false→true`、`Windowed=false→true`；`AutoBoot/KeepGameFocused=false`、`DeathGuard/EnableTcp=true` 原已就位。
  - 新增 `scripts/p0_acceptance.py`：跑 TCP echo 循环 + 尾随 `LogOutput.log`，采集 obs 速率 / reconnect / timeScale / paused / focus / watchdog unpause / 前台窗口，输出 `artifacts/p0_acceptance.json` 并给出 5 项判定。
  - `RUNBOOK.md` §3/§11 改为后台训练口径（不再要求前台、不再启动 `keep_etg_focus.ps1`），新增 §12 P0 验收流程。
  - 更新 `STATE.md` 看板、`NEXT.md` 任务 1 状态为“配置就绪 / 待实机验收”。
- **为什么**：P0 第一步按方案“只改配置”，不动 C#、不上 Harmony 补丁；先用最低成本方案验证 watchdog 是否够用。
- **结果 / 证据**：
  - `p0_acceptance.py` 通过 `py_compile`。
  - Grep 复核 cfg 7 项值全部符合 P0 目标。
  - 进程检查：无 `keep_etg_focus` 脚本在跑、游戏未运行、8765 无监听——测试前置条件清晰。
- **遗留问题 / 下一步**：
  - 30 分钟实机验收未完成：需用户手动进 1-1 + `F4` 布场（AutoBoot=false，协议禁止程序化选人），再跑 `p0_acceptance.py --duration 1800` 并把焦点切到 VS Code。
  - 若 `watchdog_unpause` 每秒刷屏 / `timeScale` 掉 0 / `paused=True`，进入第二步：ADR-026 Harmony `BackgroundMode` 补丁。
  - 尚未 commit；待 P0 实机通过后一并提交到 `console` 分支。

---

## 2026-11-21 S2.5-P0 30 分钟实机验收：配置方案未通过

- **做了什么**：用户手动进 1-1 + F4 布场后，跑 `p0_acceptance.py --duration 1800`，把焦点切到 VS Code / 泰拉瑞亚；挂后台任务等脚本结束后取 `artifacts/p0_acceptance.json`。
- **为什么**：验证"只改配置（PauseWatchdog + Windowed）"能否满足后台训练，决定是否需要 Harmony 补丁。
- **结果 / 证据**（`artifacts/p0_acceptance.json`，`pass=false`，5 项 4 通过）：
  - ob：`obs_count=78165`、`obs_rate=43.4/s`、`reconnects=0`、`recv_stalls=0`。
  - 全绿项：`ts_not_1=0`（1795 条 diag）、`paused_true=0`、`focus_moved_off_game=true`（前台 WorkBuddy 1608 / 泰拉瑞亚 96 / 游戏仅 32）。
  - **失败项 `watchdog_quiet=false`：`watchdog_unpause=501`**（≈3.6s 一次），日志累计 711 次。
  - 游戏进程 `EtG.exe` PID 15136 仍在运行；验收脚本已退出。
- **结论**：后台训练"能用但不干净"——游戏全程未停、未暂停、obs 连续，watchdog 每次都救回；但失焦反复触发暂停→恢复，抖动频率过高，不满足 P0 验收。配置方案治标不治本，坐实需走 ADR-026 第二步。
- **下一步**：向用户解释"抖动"含义后，按协议先写第二步验收标准，再实现 `[Training] BackgroundMode` + Harmony `GameManager.Pause` 前缀（先 ILSpy 核实签名，不猜 API）。PATCH 只在训练模式生效，watchdog 降级兜底。
- **遗留**：尚未 commit；游戏仍在运行且持续刷 watchdog，未主动关闭（用户按需处理）。

---

## 2026-11-21 S2.5-P0 第二步：运行时 TrainingMode + 抖动根因纠错 + 实现

- **用户补充的问题**：插件随游戏自启动、训练行为全程生效、游戏内无法开关；在 1-1 想手动暂停被 watchdog `ForceUnpause` 撤销。做控制台的目的就是自主管理插件运行。
- **决策确认（AskUserQuestion 两轮）**：三入口全做（P 键 / TCP 自动 / cfg 默认）；热键用 **P**；关闭态 watchdog 停 + TCP 用**常驻轻量监听**（解开"连接即 on"与"关闭态停监听"的冲突）；watchdog 修复选 **`ClearAllMultipliers`**。
- **关键纠错（推翻 ADR-026 原方案）**：
  - `ilspycmd -t GameManager` 反编译 + 日志统计：`watchdog unpause paused=True` 仅 **1 次**、`paused=False` **879 次**，紧跟 `changing health to`（玩家受击/死亡）。失焦 `OnApplicationFocus→Pause()` 不是抖动主因，原"Harmony 拦 Pause/OnApplicationFocus"方案打错靶子，已否决。
  - `ilspycmd -t BraveTime` 反编译证实：受击/死亡序列 `RegisterTimeScaleMultiplier(0f, source)` → `UpdateTimeScale()` 把 `Time.timeScale` 乘成 0；旧 watchdog 的 `ForceUnpause` 只清 GameManager 自己的乘数，清不掉其它 GameObject 的 0 乘数 → 反复抖动。
  - ADR-029 已按真相重写；GLOSSARY/NEXT/API 笔记同步纠正；新增 `BraveTime 时间乘数` 术语。
- **改了什么**（`game/EtgGym/Plugin.cs`）：
  - 新增 `internal static volatile bool TrainingEnabled` 运行时状态；`SetTrainingMode(bool, reason)` 统一切换 + 限流日志；`TickTrainingModeFromTcp()` 连接置 on / 断开置 off。
  - P 键切换（Update 里）；`TickPauseWatchdog()` 改为仅 `TrainingEnabled && PauseWatchdog` 时运行，且用 `BraveTime.ClearAllMultipliers()` + `ForceUnpause()` + `Time.timeScale=1f` 根治 0 乘数冻结；`TickDiagnostics`/`TickTcp` 受 TrainingMode 门控（关闭时零日志、不注入动作）。
  - cfg 增加 `TrainingModeOnStart=false`；按键说明加 P。
- **为什么**：把"抖动"和"无法自主开关"用同一个运行时状态统一解决；watchdog 对症真正的 timeScale 归零源；普通游玩时插件零干扰、手动 Esc 暂停正常。
- **验证**：`build_deploy.ps1` 编译 **0 错 0 警**，DLL 已部署到游戏目录（70144B 与构建一致）；游戏当前未运行。
- **下一步（用户实机验收）**：重启游戏加载新插件 → 手动进 1-1 + F4 布场 → 跑 `p0_acceptance.py --duration 1800`，期间验证：P 键切换打印 `[MODE]`、TCP 连接即 on/断开即 off、watchdog 次数从 501 降到 ≈0、手动 Esc 暂停正常、关闭模式后零干扰。
- **遗留**：尚未 commit；`HarmonyProjectiles=false`（cfg 既有诊断设置，未改动，不影响本任务）。

## 2026-11-21 S2.5-P0 第二步：实机回归 bug——watchdog 吃手动暂停（ADR-029b）

- **用户反馈**：训练脚本在跑（TCP 已连接、`TrainingMode=ON`），但按 Esc 仍被取消暂停。
- **根因（日志铁证）**：`[MODE] TrainingMode=ON reason=tcp-connect (watchdog=active)` 后紧跟 **9 次** `watchdog unpause paused=True timescale=0.00 -> ClearAllMultipliers`。ADR-029 只改对了 `ClearAllMultipliers`，漏改 `TickPauseWatchdog` 的触发条件——仍是 `if (gm.IsPaused || ts<=0.001f)` 且内部 `if (gm.IsPaused) gm.ForceUnpause()`。这正是用户从一开始“1-1 想暂停被阻止”的原始病根（旧版同样缺陷），ADR-029 未修到。
- **改了什么**（`game/EtgGym/Plugin.cs` 的 `TickPauseWatchdog`）：
  - 开头加 `if (gm.IsPaused) return;`——真实暂停（手动 Esc / 暂停菜单）永远放行、不修复、不撤销。
  - 触发条件收窄为仅 `Time.timeScale <= 0.001f`（只处理受击/死亡注册的 0 乘数）。
  - 删除 `if (gm.IsPaused) gm.ForceUnpause();`——watchdog 不再有取消暂停的能力。
  - 日志文案 `watchdog unpause` → `watchdog unfreeze paused=False`，便于识别回归。
- **为什么**：30 分钟日志 `paused=True` 仅 1 次、`paused=False` 879 次——摘掉 IsPaused 分支不损失任何真实覆盖，却彻底放行手动暂停。
- **验证**：`build_deploy.ps1` 编译 **0 错 0 警**，DLL 已重新部署（70144B，时间戳 13:08:07）。修复时游戏已关闭；旧验收脚本仍在空跑等待连接（需用户停掉）。
- **下一步（用户实机验收）**：重启游戏加载新 DLL → 进 1-1 + F4 布场 → 连 TCP 进入 TrainingMode → 按 Esc 应能正常暂停（日志不再出现 `watchdog unpause paused=True`）；再跑 30 分钟验收确认 watchdog 从 501 降到 ≈0 且 4 项保持绿。
- **遗留**：`HarmonyProjectiles=false`（未改动）；本轮已 commit（`8ba3c34`）。

## 2026-11-21 S2.5-P0 第二步：实机回归 bug 2——训练态失焦弹出暂停（ADR-029c）

- **用户反馈**：ADR-029b 修复后，失焦直接弹出暂停菜单且不再恢复；日志 `ts=0.00 paused=True focus=False` 持续刷屏，MODE 序列 `tcp-connect ON → P-key OFF → P-key ON`。
- **根因**：手动 Esc 与失焦暂停**都是 `gm.IsPaused=true`**，事后无法区分。ADR-029b 的 `if (gm.IsPaused) return` 一刀切把两者都放行，于是失焦暂停留下了。
- **反编译实证**：`ilspycmd -t GameManager` → `OnApplicationFocus(bool)` 第 1010–1014 行，失焦时 `Pause()+Save()`；手动 Esc 走输入系统直接调 `Pause()`，不经过此方法。ADR-029 曾否决此补丁的理由（watchdog 会恢复那 1 次失焦）在 ADR-029b 后已不成立。
- **决策**：AskUserQuestion 确认按 ADR-029c 实施（恢复被否决的方案，前提已变）。
- **改了什么**（`game/EtgGym/Plugin.cs`）：
  - 新增 `FocusPausePatch`：`[HarmonyPatch(typeof(GameManager), "OnApplicationFocus")]`，Prefix 仅当 `TrainingEnabled && !focusStatus` 时 `Traverse.Create(__instance).Field("m_applicationHasFocus").SetValue(false)` 后 `return false` 跳过 `Pause()`；其余 `return true`。
  - Awake 中独立 `new Harmony(Guid + ".focus").PatchAll(typeof(FocusPausePatch))`，不受 `HarmonyProjectiles` 配置牵连。
  - ADR-029c 状态 建议采纳→已采纳；STATE/NEXT/GLOSSARY 同步。
- **验证**：`build_deploy.ps1` 编译 **0 错 0 警**，部署时游戏占用 DLL→用户关游戏后重新部署成功（70656B，与构建一致）。
- **下一步（用户实机验收）**：重启游戏加载新 DLL → 手动进 1-1 + F4 布场 → 连 TCP 进入 TrainingMode → 验证：失焦不再弹暂停（`ts=1`/`paused=False`/obs 持续）、手动 Esc 仍能暂停、日志出现 `focus-pause patch installed`；再跑 30min 验收确认 watchdog 从 501 降到 ≈0。
- **遗留**：`HarmonyProjectiles=false`（未改动）；本轮已 commit（`8ba3c34`）。

## 2026-11-21 30min 验收启动 + 验收脚本文案失配修正

- **用户确认三项实机验证通过**（失焦不暂停 / Esc 正常暂停 / 补丁日志出现），已把 console 分支全部改动 commit（`8ba3c34`，工作区干净）。
- **30min 验收已启动**（15:46:11，PID 15324，预计 16:16 结束）。实时日志实证：补丁已加载（`focus-pause patch installed`）、MODE `tcp-connect→ON`；补丁生效后 38 条 diag 全 `ts=1.00 paused=False focus=False fg=WorkBuddy`（**失焦不暂停已验证**）；9 次 `watchdog unfreeze` 全紧跟 `changing health to`/`death guard reset`，属受击/死亡归零被清的预期行为，非旧版固定 3.6s 拉锯。
- **发现验收脚本失效**：`scripts/p0_acceptance.py` grep 旧文案 `"watchdog unpause"`，而 ADR-029b 已改日志为 `"watchdog unfreeze"` → `watchdog_unpause` 会显示 0（假绿），真实 unfreeze 统计不到；且 `watchdog_quiet<10` 阈值与 `paused_true==0`（无宽限）为旧口径，会误判。
- **改了什么**（`scripts/p0_acceptance.py`）：分别统计 `watchdog_unpause`（旧 ForceUnpause 回归信号，判定必须为 0）与 `watchdog_unfreeze`（预期行为，仅记录不设阈值）；`not_paused` 排除连接后前 3 秒过渡暂停（`paused_true_transient`）；判定项 `watchdog_quiet` 更名 `watchdog_no_unpause`；进度打印与结果 JSON 同步。`py_compile` 通过。
- **处理**：运行中的进程加载旧脚本，本轮结束后的 JSON 不可直接采信；已挂后台任务等脚本结束，届时按修正口径重新统计日志给出真实判定（本轮日志基准行 32926）。
- **下一步**：脚本结束后核对真实判定 → 通过后 commit 脚本修正 → P0 收尾、进 P1 遥测。

## 2026-11-21 S2.5-P0 验收收尾：30min 通过

- **30min 结果**（`artifacts/p0_acceptance.json`，按修正口径重算，`pass=true`）：
  - obs 80890 / 1800s / 44.9/s、0 重连、0 stall。
  - `watchdog_unpause=0`（第一步 501 → 0，回归信号消失）；`watchdog_unfreeze=474` 全随受击/死亡（预期，不设阈值）。
  - 训练期 `ts=1`、`paused=False`、focus=False 1793 条全绿；开头 2 条 `paused=True/ts=0` 是连接前 3s 瞬态（fg=Windows PowerShell），归 `paused_true_transient`/`ts_not_1_transient` 排除。
  - 前台 WorkBuddy 1791 / 游戏 6 / PowerShell 2。
- **修正过程**：运行中旧脚本因文案失配给出 `pass=false`（ts_not_1=2/paused_true=2 误判），已按新口径重算 JSON 覆盖（标 `corrected=true` + `correction_note`），并修正 `p0_acceptance.py`（commit `46f6e57`），下次运行即准确。
- **文档**：STATE 看板 P0 第二步 ✅ 完成、当前阶段改为「P0 通过待 P1」；NEXT 任务 1 ✅ 完成 + 验收结论表；本条日志。
- **下一步**：进 P1 遥测（UDP 8767 + 每局 JSONL）与 P2 Pygame 控制台 MVP；按协议先写验收标准再写代码。

## 2026-11-21 S2.5-P1 遥测 + 录制实现与验证

- **范围决策（用户拍板）**：暂无 PPO 训练脚本（S3 才有）→ 遥测/录制做成独立模块、零侵入训练循环，S3 直接 import；用随机动作循环验证，不重跑 30min；payload 取精简实体+标量（约 2KB），不转发全量 grid。
- **验收标准先落盘**（NEXT.md 任务 2，拆开原 P1/P2 合并任务为任务 2/任务 3）。
- **改了什么**：
  - `python/etg_gym/telemetry.py`：`pack_step(raw, action, reward, info)` 从 C# v2 obs 提取精简字段（player 位置/HP/rolling/invuln、room walls/base/dims、enemies/projectiles 位置速度 HP radius、seq/t/action/reward/info）；`Telemetry` UDP 8767 fire-and-forget，禁用真 no-op（0.073µs/步），未连接不抛异常，`send_step` 0.196ms/步。
  - `python/etg_gym/recorder.py`：`SessionRecorder` 每局 `artifacts/sessions/<stamp>/episode_NNNN.jsonl` + `meta.json`（start_time/git/config/schema），`write_step` 复用 pack_step；读取器 `read_episode`/`iter_episode`/`list_sessions`/`list_episodes`；禁用 no-op。
  - `scripts/p1_smoke.py`（隔离验证）、`scripts/p1_live.py`（实机随机循环驱动 + UDP 对照位置）。
- **验证**：三脚本 `py_compile` 通过；smoke：payload 1997B、UDP 200/200、录制 200 行回读一致、开销达标；**实机 live 30s**：1378 obs / 0 重连 / UDP 1378 收 1378（0 丢包）/ JSONL 1378 行一致 / 抽 3 帧 player x/y 与 obs 精确一致 → `pass=true`。
- **文档**：STATE P1 ✅ + 阶段改为待 P2；NEXT 任务 2 ✅ + 验收结论表、任务 3 拆为 P2。
- **下一步**：进 P2 Pygame 控制台 MVP（点阵地图 + 实时指标），按协议先写验收标准。

---

## 2026-11-21 S2.5-P1 复核 + P1.5 计划

- **做了什么**：复核 P1 代码与结果，复跑隔离测试，整理集成缺口；更新 `NEXT` / `S2.5-console` / `STATE` / `DECISIONS` / `GLOSSARY`。
- **复核结果**（`p1_smoke.py` 复跑）：
  - `pass=true`；payload 1997B，3 敌 / 2 弹；
  - disabled 0.071µs/步；enabled 0.1301ms/步；
  - UDP 200/200、0 丢包；recorder 2 局 / 200 行 / 400,200B；
  - 实机证据（上一条日志）：1378/1378、0 丢包、3 帧位置精确。
- **结论**：P1 模块功能通过，但**未接进 `EtgGymEnv`**；这是 P1.5 要补的胶水，不是 P1 失败。
- **4 个缺口**：
  1. `env.py` 未调用 telemetry/recorder；S3 只能用私有 `_last_obs` 手动接。
  2. 没有 `reset` 事件 / `episode` 编号；控制台无法按局清零。
  3. 录制只在 close 时 flush；崩溃丢尾部；验证结果未落盘。
  4. 动作语义未固定：S3 的 2D 动作会被映射成 6D，遥测应记录 2D。
- **决策**：ADR-030，用 `TelemetryWrapper` 作为唯一集成点；顺序 `TelemetryWrapper(DemoAActionWrapper(EtgGymEnv))`。
- **下一步**：P1.5（0.5–1 天）：`last_raw_obs` + wrapper + reset/episode + flush_every + `--out`。

---

## 2026-11-21 S2.5-P1.5 遥测集成层实现（隔离通过，待实机）

- **用户范围决策**：本轮**只验集成胶水**——实机只验 reset 事件正确 + 速率；2D 动作语义全留 S3，本轮不创建 `DemoAActionWrapper`。`TelemetryWrapper` 做成动作透明（记录并透传收到的原样动作）。
- **改了什么**：
  - `env.py`：新增公开只读属性 `last_raw_obs`（ADR-030，替代私有 `_last_obs`）。
  - `telemetry.py`：payload 增加 `schema=etggym.step.v1` / `type=reset|step` / `episode`；新增 `send_reset`（发初始快照，action 空/reward 0）；`send_step` 加 `episode`；公共 `_emit` 保持 fire-and-forget（禁用零开销、无监听不抛异常）。
  - `recorder.py`：`flush_every=100`（每 N 步 flush）+ 微秒 session 目录（防同秒碰撞）；`write_step` 加 `episode`/`msg_type` 参数。
  - 新建 `wrappers.py::TelemetryWrapper`：唯一集成点；reset 时 episode+1 + `on_episode_start` + `send_reset`（reset 只走 UDP，JSONL 只存 step，便于 P4 回放）；step 时 `send_step` + `write_step`；`close` 先 flush 尾部。
  - 脚本：`p1_smoke.py`/`p1_live.py` 加 `--out`；新建 `p1_wrap_test.py`（假环境 3 局×50 步）、`p1_live_wrap.py`（实机 wrapper 驱动）。
- **验证**：5 文件 `py_compile` 通过。
  - `p1_wrap_test --out artifacts/p1_wrap.json`：**pass=true**；UDP 153 发 153 收（3 reset episode 1/2/3 + 150 step）、schema 全对、动作原样透传、episode 字段正确、JSONL 3 文件各 50 行（强杀不 close 仍保留 50 行 ≥ 下限 41）、禁用零开销。
  - `p1_smoke --out artifacts/p1_smoke.json`：P1 原功能未破坏，payload 2035B、UDP 200/200、0 丢包、0.17ms/步、禁用 0.071µs/步。
- **实机待跑**：游戏未运行（8765 无监听）；`p1_live_wrap.py --duration 30 --out artifacts/p1_live_wrap.json` 待用户在 1-1 布场后执行。验收：reset 事件 episode=1 + step 流动 + >10 obs/s + 0 重连。
- **下一步**：实机通过后收尾 P1.5、进 P2 控制台 MVP。
- **遗留**：尚未 commit（待实机通过后连同文档一并提交）；`DemoAActionWrapper` 与 2D 遥测留 S3。
---

## 2026-11-22 S2.5 黑屏问题：加 Pixelator 只读诊断日志

- **背景**：用户实机 `p1_live_wrap` 通过（30.51s / 1344 obs / 0 重连 / UDP 1345 全收 / JSONL 1344 行 / `pass=true`），但训练脚本运行期间出现“UI 可见、世界全黑”，手动 Esc 暂停再继续后恢复。
- **用户指令**：`加`（确认先加诊断日志，不做状态复位修复）。
- **改了什么**：`game/EtgGym/Plugin.cs`
  - 新增配置 `Training.PixelatorDiagnostics=true`（默认开）和静态只读日志器 `LogPixelator(tag)`：打印 `Pixelator.fade` / `saturation` / `fadeColor`（反射多候选名）/ `GameManager.IsPaused` / `m_applicationHasFocus` / `PreventPausing` / `Time.timeScale` / `OverrideMotionEnhancementModeForPause` / `overrideTileScale`；不写任何游戏状态。
  - 埋点：`SetTrainingMode` 前后、`TickPauseWatchdog` unfreeze 前后（沿用 2s 节流）、`FocusPausePatch` 失焦抑制前后与焦点恢复、`TickDiagnostics` 每秒一条 `[pix:tick]`。
  - 日志前缀统一 `[pix:<tag>]`，便于从 `LogOutput.log` 过滤。
- **验证**：`dotnet build` Debug/Release 均 0 错 0 警；`scripts/build_deploy.ps1 -Configuration Release` 已部署到 `D:/steam/steamapps/common/Enter the Gungeon\BepInEx\plugins\EtgGym\EtgGym.dll`（游戏未运行，无占用）。
- **预期判读**：若黑屏时 `[pix:tick]` 为 `fade≈0 / sat≈0 / paused=False / ts=1`，则是 `GameManager.PixelateCR` 启动后 `DepixelateCR` 未跑完（或没启动），手动 Esc→继续会触发 `Unpause()` 里的 `DepixelateCR` 复位，故恢复。
- **下一步**：用户重启游戏并复跑 `p1_live_wrap.py --duration 30`，回传黑屏前后 `[pix:*]` 日志；拿到证据后再写 ADR 并实施复位修复，不进 P2。

---

## 2026-11-22 ADR-031 训练黑屏修复（入场复位 Pixelator）

- **用户确认**：对“写 ADR-031 并实施修复”选择「批准并实施」。
- **根因定性**（来自上一轮 `[pix:*]` 日志）：
  - `226/227/230/232`：脚本接入前 `fade=0 sat=0 paused=True ts=0 overridePause=True`（暂停淡出完成）。
  - `254`：训练 ON 后某处 `GameManager.ForceUnpause()` 只恢复 `saturation=1` / `overridePause=false`，**未恢复 `fade`** → `fade=0 sat=1 paused=False ts=1`。
  - 后续全部 `[pix:tick]` 保持 `fade=0`；`focus-lost-before/after` 证明 ADR-029c 失焦补丁仍正常（`paused=False`）。
  - 手动 Esc→继续能恢复，是 `Pause()` 启动的 `PixelateCR()` 首帧把 `fade` 写回 `1`。
- **改了什么**：
  - `docs/00-status/DECISIONS.md`：新增 ADR-031（场景/决定/理由/后果/否决替代）。
  - `game/EtgGym/Plugin.cs`：新增 `RestoreTrainingRenderState(reason)`，只在 `SetTrainingMode` 的 OFF→ON 分支调用一次：`ForceUnpause`（仅当已暂停）+ `BraveTime.ClearAllMultipliers()` + `Time.timeScale=1` + `Pixelator.fade/saturation/overrideTileScale=1` + `Options.OverrideMotionEnhancementModeForPause=false`；前后打 `[pix:entry-before/after:<reason>]`。训练运行中不再碰 Pixelator，手动 Esc 仍按 ADR-029b 放行。
- **验证**：Debug/Release `dotnet build` 均 0 错 0 警。
- **部署**：首次部署时 `EtG(34764)` 占用 DLL；用户第一次「通过」后进程变为 `EtG(36708)` 仍占用（Copy-Item 报“用户映射区域打开的文件”）；用户「好了」彻底关闭后部署成功。构建与部署 DLL 均 73728B、SHA256 `4C15479819453B58A55E8D7259A532D66B84256E059F223D0D1` 一致。
- **复验标准**：重启游戏后进 1-1 布场 → 跑 `p1_live_wrap.py --duration 30` → 日志 `[pix:entry-after:tcp-connect]` 应为 `fade=1.000 sat=1.000`，且 `[pix:tick]` 不再出现 `fade=0.000`；同时按一次 Esc 确认仍能手动暂停（ADR-029b 回归）。

---

## 2026-11-22 ADR-031 实机复验通过

- **用户复跑**：`p1_live_wrap.py --duration 30 --out artifacts/p1_live_wrap_fixed.json` → `pass=true`；30.51s / 1346 obs / 44.12 obs/s / 0 重连 / UDP 1347 发 1347 收（1 reset + 1346 step）/ JSONL 1346 行 / `schema_ok=true`。
- **日志证据**（`BepInEx/LogOutput.log`）：
  - `315/317/318` `[pix:mode-before/after]` 与 `[pix:entry-before:tcp-connect]`：`fade=0.000 sat=0.000 paused=True ts=0.00 overridePause=True`（与修复前完全一致）。
  - `320` `[pix:entry-after:tcp-connect]`：**`fade=1.000 sat=1.000 paused=False ts=1.00 overridePause=False`** —— 入场复位生效。
  - `327` 起全部 `[pix:tick]`：**`fade=1.000 sat=1.000`**，训练全程不再出现 `fade=0.000`。
  - watchdog `356/357` 等：`fade=1.000` 不受清乘数影响。
  - `623-625` tcp-disconnect：`fade=1.000 sat=1.000`，退出训练后画面仍正常。
- **说明**：用户反馈“日志没有显示”是 `Select-String` 正则里 `\[` 转义在其 shell 中未生效；日志实际完整存在。后续改用 `-SimpleMatch "[pix:"`。
- **遗留**：本轮日志没有 `paused=True` 或 `[pix:focus-*]`，说明用户未在训练中按 Esc；ADR-029b 手动暂停回归待补测。
- **结论**：ADR-031 核心黑屏修复通过。待补测手动 Esc 后即可提交本批改动；仍未进 P2。

- **补测确认（2026-11-22 22:23）**：用户实测训练中按 Esc 仍能弹出暂停菜单，ADR-029b 未回归。ADR-031 验收项全部通过，用户指示提交改动。

---

## 2026-11-22 S2.5-P2 审查（Stage 5–9）+ 解决

- **做了什么**：
  - 按 `egm-review` 全流程审查 `docs/20-tasks/S2.5-console.md` 的 P2 段；
  - Stage 5/6/7/8/9 报告写入 `artifacts/reviews/P2/`；
  - `egm-resolve` 汇总 14 条 PROPOSE FIX / 5 条 CONTEST；用户接受全部 4 组；
  - 已改 P2 段（5.0–5.6）和 `NEXT.md` 任务 2；新增 ADR-032。
- **关键结论**：P2 原稿不可直接实现——P3/P4 泄漏、`p1_live_wrap` 与控制台抢 8767、投影自指、缺 headless 入口和 evidence schema。
- **改后 P2**：只读实时点阵 + Episode 面板 + status/log；`payload_to_raw` + `project_cells`；`receiver.py` + `ConsoleApp(headless=True).pump()`；验收 A 离线 fixture / B headless reset / C 实机 / D 性能；工期 2–3 天。
- **证据**：`artifacts/reviews/P2/{zoom_out,comprehension,critic,intermediate_zoom_out,implementation_readiness,goldfish_review_report}.md`。
- **下一步**：实现 P2，先做离线投影 fixture（`payload_to_raw` / `project_cells` / `map_view`），再接 receiver/headless。

---

## 2026-11-22 P2 Stage 9 复审（Round 2）+ R2 修复

- **做了什么**：按唯一一次 re-audit 跑 `egm-implementation-readiness` / `egm-codebase-details` / `egm-style`；报告写入 `artifacts/reviews/P2/implementation_readiness_report_round2.md`；按 R2 最小清单修 P2 + NEXT。
- **上一轮 4 Blocker**：B1 投影形状 ✅；B2 单投影 ✅；B3 实机夹具 🟡 部分（`--no-udp` 与 pass 逻辑冲突）；B4 headless ✅ / evidence 🟡。
- **新增 4 Blocker（已修）**：
  1. `obs_v2_sample` 墙都在 16m 外，`wall sum>0` 永远不过 → 新增 `obs_v2_near_wall.json`。
  2. 50 step + 1 reset + 50 step = 101 valid；+5 bad = 106 received，不是 100/105。
  3. “reset 后清零 + `episode=2`” 自相矛盾 → 只清本局指标，Episode 显示 payload `episode`。
  4. `--no-udp` 后 `p1_live_wrap` 的 pass 依赖 UDP 收包 → 定义 skip receiver only + 新 pass 规则。
- **其他 R2 修复**：墙公式补 `base_x/base_y`；`world_to_cell` 统一 mask/轨迹；状态阈值 0.5s；episode/seq gap 公式；pump 接受 bytes|dict；evidence keys 补 `ticks_per_s/channels/live/perf`；3 帧改与手算表比对；obs_rate 前后 30s 基线；build order 把 `app.py` 提前；§8 标 `p1_live_wrap` Modify。
- **验证**：P2 段无 `valid=100/received=105/episode +1` 残留；代码围栏 36（偶数）；Markdown 链接检查通过。
- **下一步**：实现 P2，先做 `payload_to_raw` / `world_to_cell` / `project_cells` 离线 fixture。

---

## 2026-11-23 S2.5-P2 控制台 MVP 实现（离线 A + headless B 通过）

- **用户指令**：`开始`（批准按 5.6 Build order 实现）。
- **实现文件**：
  - `python/console/__init__.py` / `map_view.py`：`payload_to_raw` / `world_to_cell` / `project_cells` 全部委托 `obs.grid_obs`，无第二套坐标公式；`draw_map` 画四 mask + world 轨迹（alpha 255→0）；颜色集中定义。
  - `python/console/receiver.py`：UDP drain + 5 类坏包校验（非 UTF-8 / 非 JSON / 缺 schema|type|player|room / schema 错 / type 错）；**去掉 `SO_REUSEADDR`**——Windows 上它会让第二实例 bind 成功，违反 5.1「第二实例 exit 2」。
  - `python/console/app.py`：`ConsoleState`（episode 只显示 payload、隐式 reset 用 `ep != current` 或 seq 回退，见 5.6 CHANGELOG-1）+ `ConsoleApp(headless=True).pump()`（在 pygame.init 前设 `SDL_VIDEODRIVER=dummy`）+ live `run()`。
  - `python/console/ui.py`：1280×720，512×512 地图 + Episode 面板 + status/log；中文字体 msyh.ttc 缺失时**标签切英文**；`set_dpi_awareness()`。
  - `scripts/console.py`：启动入口，bind 失败 `exit 2`。
  - `scripts/p2_smoke.py`：验收 A/B，产出 `artifacts/p2_console_smoke.json`。
  - `scripts/p1_live_wrap.py`：新增 `--no-udp`（不 bind 8767，telemetry 仍发）、`--session-root`、`--resets`；`--no-udp` pass 按 5.6-C。
  - `artifacts/obs_v2_near_wall.json`：基于 sample 把玩家移到 (43,73) 近墙处，四通道 wall=768/enemy=1/bullet=2/player=1。
- **验收结果**：`p2_smoke` `pass=true`、10/10 checks 全绿——3 帧手算逐格 `diff=0`（含敌人移动帧 enemy 格位变化）、四通道 sum>0、`ticks_per_s=46863`、`SDL_VIDEODRIVER=dummy`；B：`received=106/valid=101/bad=5`、reset `traj_before=50→after=0`、`episode=2`（不本地 +1）、`steps=50`、首包无 reset log。UI dummy 渲染一帧 OK；第二实例 bind 失败 exit 2（WinError 10048）。所有脚本 `py_compile` 通过。
- **文档**：`S2.5-console.md` 追加 `CHANGELOG-1`（`episode≤current` 细化为 `episode!=current`）；`STATE.md` 更新为 A/B 全绿、C/D 待验。
- **待验**：实机三帧对照、`obs_per_s_after≥0.95×before`、6×60s 性能中位数、控制台打开/点击后 `paused=False ts=1`；需用户在游戏 1-1 布场后配合跑 `console.py` + `p1_live_wrap --no-udp`。未进 P3。

---

## 2026-11-23 实机 C 首跑 + 采样口径修正（CHANGELOG-2）

- **用户跑完实机**：`console.py` + `p1_live_wrap --no-udp --session-root artifacts/sessions --resets 2 --duration 45` → `artifacts/p1_live_wrap.json`：45.01s / 2019 obs / 44.85 obs/s / 0 重连 / 2 reset / UDP 发 2021 / JSONL 2019 行，但 `paused_ok=false ts_ok=false pass=false`。
- **诊断（基于日志证据，未改代码前）**：3 次 `paused=True` 全在 `[pix:mode-before/after:tcp-connect]` 与 `[pix:entry-before]`（ADR-031 复位前快照）；12 次 `[pix:watchdog-before] ts=0` 是受击 0 乘数、对应 12× `[pix:watchdog-after] ts=1`；稳态 `[diag]` 45/45 + `[pix:tick]` 45/45 全 `paused=False ts=1`，且 28 条 diag 的 foreground 是 `ETG RL Console (read-only)` —— 控制台开+点击期间游戏未暂停。属采样口径假阴性，非回归。
- **用户批准**：`批准并实施`（修采样口径 + 补实机帧对照）。
- **改动**：
  - `scripts/p1_live_wrap.py`：新增 `classify_log_line`，只把 `[pix:tick]` / `[pix:watchdog-after]` / `[diag] ts=` 计为稳态证据；`mode-*` / `entry-*` / `watchdog-before` / `focus-*` 归入 `transient_*` 计数单独审计、不进 pass。
  - `scripts/p2_live_frame_check.py`（新）：按 seq 从 JSONL 抽首/中/末 3 帧，`project_cells` 与独立手算坐标表逐格对照，差异非 0 打印 seq 并 fail。
  - `S2.5-console.md` 追加 `CHANGELOG-2`。
- **验证**：`p2_live_frame_check` 对真实 session `20261123_161914_106463`（2019 帧）3 帧 seq 5/1014/2024 逐格 diff=0、四通道非空、`pass=true`；用新口径回放日志稳态 102 样本全绿、transient 记录 3/15；重算实机 `pass=true`。`p2_smoke` 回归 10/10 仍全绿。
- **待**：性能 D（同 seed 6×60s 中位数、`obs_per_s_after≥0.95×before`）需用户专门跑；未进 P3。

---

## 2026-11-24 S2.5-P2 性能 D 验收通过（P2 全绿收官）

- **前置**：用户启动游戏（PID 35320，9:52:15），插件 `[S1-C] TCP listening on 8765`、布场完成（3 敌人 / timescale=1），Python socket 验证 8765 可连。
- **离线回归（先跑）**：`p1_smoke`（200/200、0 丢包）、`p1_wrap_test`（3 局×50 步）、`p2_smoke`（10/10）、`p2_live_frame_check`（3 帧 diff=0）全绿。
- **性能 D 执行**：
  - 无控制台组（3×60s，seed 20261108，`--no-udp`）：`44.92 / 44.89 / 44.78`，中位 **44.89**；全 `pass=true / 0 重连`。
  - 有控制台组：后台启动 `scripts/console.py`（确认 UDP 8767 已 bind、WinError 10048 反证），同参数 3×60s：`44.93 / 44.77 / 44.91`，中位 **44.91**；全 `pass=true / 0 重连`。
  - 判定：`median_with 44.91 ≥ 0.95×44.89=42.645`，比值 **1.0004**，控制台对训练速率无可见影响。
  - 渲染帧率：dummy driver 5s 窗口，`draw()+flip()+clock.tick(30)` 151 帧 / 5.027s → `render_fps=30.04 ≥ 10`。
  - 控制台后台任务已 TaskStop 清理。
- **证据**：`artifacts/p2_perf.json`（`pass=true`，含两组各 3 次明细 / 中位数 / 阈值 / 比值 / render_fps）；中间产物 `artifacts/perf_without_{1,2,3}.json`、`artifacts/perf_with_{1,2,3}.json`（artifacts 已 gitignore，不入库）。
- **文档**：`STATE.md` / `NEXT.md` 更新为 P2 全绿、下一步 P3。无代码改动，无需 ADR。
- **结论**：S2.5-P2 控制台 MVP 四项验收（A 离线 / B headless / C 实机 / D 性能）全部通过。下一步待用户确认进入 P3 难度面板（先写验收标准再动代码）。

---

## 2026-11-24 S3-A 实现（ADR-034）：15Hz / dt reward / 2D 动作

- **用户路径**：先问「继续」→ 指出 P3 三条指标中两条依赖尚未开始的 PPO 模型；用户决定「根据现有 S3 文档执行」；AI 按协议复述 S3 范围并请确认，用户回「确认」。
- **先冻结后实现**：`DECISIONS.md` 写 ADR-034；`S3-ppo.md` 追加 1.5 冻结验收（A 离线 / B 实机 60s / C 10 局基线 / D 600s soak，范围外：PPO 本体、P3/P4、hazard、obs 维度与 schema）；`NEXT.md` 任务 4 同步。
- **代码改动**：
  - `game/EtgGym/Plugin.cs`：`TickTcp` 拆分——每帧 `TryGetAction`/reset/`ApplyTcpAction`，obs 只在 `Time.time >= _nextDecisionTime` 发布；连接时初始化 `_nextDecisionTime = Time.time + 1/15`，到点用**赋值**而非 `+=`（落后直接丢弃，禁止补发）；新增 `[Training] Timescale`（默认 1、clamp 0.1–4），watchdog 与 `RestoreTrainingRenderState` 恢复配置值，不再写死 1f；启动日志打印 Timescale、连接日志 `[S3-A] decision clock started hz=15`。
  - `python/etg_gym/env.py`：新增纯函数 `compute_dt_reward`（cap 200ms、clip `[-12,2]`、near_miss 恒 0、返回 `dt_clipped`），`reset/step` 维护 `_prev_game_time` 与 `dt_clipped_steps`，info 增 `dt/dt_clipped/dt_clipped_steps`；删掉旧 `+0.067 + 0.2 cap` reward。
  - `python/etg_gym/wrappers.py`：新增 `DemoAActionWrapper(MultiDiscrete([9,2]))`，`roll=1 && move=0 → move=3 / aim=0`；发现 gymnasium `Wrapper` 不代理自定义属性，修 `TelemetryWrapper.last_raw_obs` 为遍历 wrapper 链（1.5 `CHANGELOG-1`），否则 S3-A 固定顺序下遥测/录制静默失效。
  - `scripts/s3_acceptance.py`（新）：offline / live / baseline / soak 四模式，按 seq/步数与日志稳态取证，证据落 `artifacts/s3_acceptance_<mode>.json`。
- **验证**：C# Debug/Release 编译 0 错 0 警；Release DLL 已部署，74240B，构建/部署 SHA256 一致 `99CB346F…5D30C13`。离线 A 全绿：动作映射 4 例逐条相等、dt 15 步合计 1.0、cap 0.2、clip `-12/+2`、near_miss 关闭；`p1_smoke`/`p1_wrap_test`/`p2_smoke`/`p2_live_frame_check` 回归全绿。
- **待**：实机 B（60s 810–900 步 / 13.5–16.5Hz / `dt_clipped_steps=0` / `ts=1`）、C（10 局基线 `mean_steps≈300`）、D（600s soak）由用户布场后跑；未进 S3-B/PPO，未进 P3。

- **同日追加（ADR-033，需求否决）**：用户反馈控制台缺坑洞/陷阱/障碍显示。只读调查确认非渲染 bug——`pack_step` 的 `room` 无 hazard 字段、`obs.grid_obs` 通道 3/4/5 空置，控制台无数据可画；游戏侧 `CellType.PIT` / `IsTrapZone` / `breakable` 可取但须改 C#。向用户提“加 room.hazards + 补 ADR-033”方案，用户两次拒绝（“不做，原因在于会打破之前的约束”/“不做”）。已按 ADR-033 记录否决，代码零改动。

---

## 2026-11-24 S3 计划 Stage 9 审查 + auto accept 修复

- **审查目标**：`docs/20-tasks/S3-ppo.md`（全文件），模式 implementation-only。
- **审查结果**：9 Blocker / 12 Major / 5 Nit；报告 `artifacts/reviews/S3/implementation_readiness_report.md`。
- **解决**：`artifacts/reviews/S3/goldfish_review_report.md`；18 条 PROPOSE FIX 应用，2 条 CONTEST / 2 条 DECLINE。
- **关键修复**：
  - 拆 `TickTcp`：动作每帧应用，obs 到点发布，禁止补发；
  - 新增 `[Training] Timescale`，watchdog 恢复配置值；
  - 补前置配置 `DeathGuard=true` / `AutoBoot=false` / `KeepGameFocused=false`；
  - `DemoAActionWrapper` 修正：roll-only 用 move=3，不用 aim=3；
  - 7 通道 grid 改用自定义 `EtgFeaturesExtractor`；
  - 50k 评估改为同一 env 分块执行，不用 `EvalCallback` 第二 env；
  - 接入 `Monitor(TelemetryWrapper(DemoAActionWrapper(EtgGymEnv)))`；
  - 补 `train_ppo.py` / `eval_ppo.py` / `s3_acceptance.py`、checkpoint/resume/seed/重连；
  - 删除 `keep_etg_focus.ps1` 与“保持前台”，改后台验收。
- **验证**：S3 文档代码围栏 16（偶数）；残留 `aim=3` 仅出现在“不要用”的说明里。
- **下一步**：待用户决定 P3 难度面板或直接 S3-A；本批只改文档，未动代码。

---

## 2026-11-24 S3-A 实机验收通过（A/B/C/D 全绿收官，进 S3-B）

- **用户跑完三组实机**：`s3_acceptance_live/baseline/soak.json` 全部产出。
- **B 实机 60s ✅**：60.02s / 824 步（∈[810,900]）/ `hz=13.728`（∈[13.5,16.5]）/ `dt_clipped_steps=0` / 0 重连 / `max_step_gap=0.172s` / 动作 `[9,2]`。日志稳态 274 样本全 `paused=False ts=1.00`（`steady_paused_true=0 / steady_ts_bad=0`），瞬态 3×paused/20×ts 为入场前快照，不进 pass。`s3_acceptance_live.json pass=true`。
- **C 随机基线 ⚠→✅ 实质通过**：10 局全完成 / `reconnects=0` / `reward_matches=true`（4.897 vs 期望 4.897）；`mean_steps=248.5`，低于冻结下界 250 仅 1.5 步（0.6%）。
  - **诊断（数据证据）**：10 局 `steps/survival` 比值稳定 14.24–14.34（近 15，边界截断小偏差）→ 决策频率正确、无 46Hz 回归；实测随机策略平均存活 17.4 游戏秒，而冻结标准按"约 20s"假设推的 250–350 步偏高；其中一局仅活 13.6s（195 步）拉低均值，去掉后 254.4 过线。属小样本随机波动。
  - **用户批准**：`判定实质通过并记录偏差`（不重跑、不改阈值）。
- **D 10min soak ✅**：600.02s / 8310 步 / `hz=13.849` / 0 重连 / `max_gap=0.224s` / 稳态 2686 样本全 `paused=False ts=1.00` / 无异常。`s3_acceptance_soak.json soak_pass=true`。
- **日志证据**：`[S3-A] decision clock started hz=15 interval=0.0667 timescale=1` 出现 3 次（live/baseline/soak 各一），cfg `Timescale=1` 正确。
- **附带修复（用户批准）**：`s3_acceptance.py` 的 `game_seconds` 原来用 `game_end - game_start`，soft reset 重写 `game_time` 原点导致只显示末局（live=9.43/soak=5.55）；改为逐帧累加 `info["dt"]`，假环境回放 104249 步→6949.93 游戏秒（=步数/15）验证口径正确。此字段不进 pass，旧证据 JSON 里的 `game_seconds` 仍是旧口径、判定不受影响。

---

## 2026-11-24 S3-A C 项口径修正（实质通过 → 已批准豁免）

- **背景**：上一条把 C 写成“实质通过”，但 `s3_acceptance_baseline.json` 仍是 `pass=false`；为避免证据与 STATE 漂移，改为 **accepted deviation**。
- **判据修正**：C 是决策频率 sanity check；正确指标是 `mean_hz = mean(steps/survival_s)`，实测 **14.28Hz**（14.22–14.34），在 `[13.5,16.5]` 内。`mean_steps=248.5` 是“频率 × 存活”的混合量，冻结标准的 250–350 按“约 20s”假设，而 2D 随机策略实测只活 17.397s。
- **处理**：本轮不重跑、不改阈值；artifact 保持 `pass=false`；新增 `artifacts/s3_acceptance_baseline_waiver.json`；`S3-ppo.md` C 项标 `[~]`，后续重跑改用 `mean_hz` 判据。
- **文档**：`STATE.md` 改为“A/B/D ✅，C ⚠️ 豁免”，S3-B/C 从“等 S2.5”改为“未开始”。
- **game_seconds 备注**：`info["dt"]` 是 cap 200ms 后的游戏秒；只有 `dt_clipped_steps=0` 时才等于真实时长。旧 live/soak JSON 的 9.43/5.55 为旧口径，已标废弃、不进 pass。
- **未改代码**：仅文档 + waiver 证据。
- **文档**：`S3-ppo.md` 1.5 追加 `CHANGELOG-2` 并勾选 B/C/D；`STATE.md` / `NEXT.md` 更新为 S3-A 全绿、下一步 S3-B。
- **结论**：S3-A 四项验收全部通过。下一步 **S3-B 首次 PPO 500k + 20 局评估**（依赖 S3-A 全绿已满足），按协议先写验收标准再动代码。P3/P4 仍延后。

- **收尾补记（2026-11-24 23:36，用户叮嘱）**：用户指示「S3-A 正式收尾进入 S3-B；以后重跑 C 记得把 `steps_ok` 改成 `hz_ok`，否则 artifact 仍是 pass=false」。已**直接落实代码**：`run_baseline` 的 `pass` 改用 `hz_ok`（`mean_hz=mean(steps/survival_s)∈[13.5,16.5]`），`steps_ok` 降为信息字段；现有 10 局回放 `mean_hz=14.284 → hz_ok=true`，未来重跑自动 `pass=true`，无需再手动改。`S3-ppo.md` CHANGELOG-2 已补此条。

---

## 2026-11-24 S3-B 启动准备（ADR-035 + 冻结验收，待批准）

- **用户指令**：「S3-A 正式收尾，进入 S3-B」，并叮嘱「以后重跑 C 记得把 steps_ok 改成 hz_ok」（已在上一条直接落实代码）。
- **只读环境调查**：Python 3.12.16 / torch 2.11.0+cu128 / CUDA 可用（RTX 5060 Ti 16GB）/ stable-baselines3 2.9.2 / gymnasium 1.4.0；`policies.py` / `train_ppo.py` / `eval_ppo.py` 均不存在；cfg `Timescale=1`（S3-A 口径，S3-B 需改 2）。
- **写 ADR-035**：7 通道 grid 自定义 `EtgFeaturesExtractor` + scalars/rays MLP → 256；`MultiInputPolicy` + 2x 游戏时间（scaled 15Hz 不变）；50k 分块 + 同 env 5 局 eval + checkpoint（禁 `EvalCallback` 第二 env，TCP 单客户端）；20 局评估确定性/采样各 10；cfg `Timescale=2` 断言 `ts=2.00`。
- **冻结 `S3-ppo.md` 2.5**：A 离线 extractor shape/SB3 构造/CLI/回归；B 100k 不崩 + ckpt + TensorBoard + `s3_eval_100k.json`；C 500k + 20 局 `mean_survival_s>30`（S3-A 基线 17.397s）+ Ctrl+C/`--resume` 连续。同步修正 2.4 过时值（`ts=1`→`ts=2`、基线 20.11s→17.397s）。
- **`NEXT.md`**：新增任务 5（S3-B，状态「验收标准已冻结 / 待用户批准实现」）。
- **代码零改动**，等用户确认后按 A/B/C 顺序实现。
