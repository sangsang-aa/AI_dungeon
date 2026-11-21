# 下一步（NEXT）

> 最多 3 个任务。按顺序做，完成一个再开下一个。
> 每个任务必须先写验收标准，再写代码。

- **更新时间**：2026-11-21
- **当前阶段**：S2.5 控制台 + 后台训练（P0 通过，下一步 P1）
- **总目标**：在进入 S3 PPO 前，先做到“后台训练不暂停 + 本地 Pygame 控制台可看地图/指标/难度”。

---

## S2 已完成（摘要）

- ✅ C# obs v2：active 敌弹 + 墙缓存 172 cells + 敌人速度 + `death_count`；JSON ≈2.4KB/帧。
- ✅ Python obs：grid `7×64×64` / scalars `20` / rays `32`。
- ✅ Reward v1 + 10 局随机基线：mean reward 51.44，survival 20.11s，10/10 death。
- ✅ v2 600s TCP：26962 obs / 0 重连。

---

## 任务 1：S2.5-P0 后台训练

**状态**：✅ 完成（2026-11-21 30 分钟验收通过）  
**详细方案**：`docs/20-tasks/S2.5-console.md` 第 3 节；ADR-029/029b/029c

**目标**
关掉“抢焦点”的行为，让训练在游戏失焦/后台时继续跑。

**第一步（只改配置）— ✅ 已完成 2026-11-20**
```ini
[Training]
AutoBoot = false            # 原已就位
KeepGameFocused = false     # 原已就位（TickFocusKeeper 早退，不再 SetForegroundWindow）
PauseWatchdog = true        # 本次由 false 改为 true
Windowed = true             # 本次由 false 改为 true
```
改动落在 `<游戏>\BepInEx\config\com.etggym.demo.cfg`（实际生效配置，非仓库默认值）。
配套：`scripts/p0_acceptance.py`（采集 obs 速率 / timeScale / paused / watchdog / 前台窗口证据）、`RUNBOOK.md` §12、§3。

**实机结果（2026-11-21，30 分钟）** — `artifacts/p0_acceptance.json`，`pass=false`（4/5）：

| 判定 | 结果 | 实测 |
|---|---|---|
| `obs_flowing` | ✅ | 78165 obs / 1800s / 43.4 obs/s / 0 重连 / 0 stall |
| `timescale_stable` | ✅ | `ts_not_1=0`（1795 条 diag 全程 ts=1.00） |
| `not_paused` | ✅ | `paused_true=0` |
| `focus_moved_off_game` | ✅ | 前台 WorkBuddy 1608 / 泰拉瑞亚 96 / 游戏仅 32；`focus_false=1763` |
| `watchdog_quiet` | ❌ | **501 次 watchdog unpause**（≈3.6s 一次），远超阈值 <10；日志累计 711 次 |

结论：游戏确实在后台持续跑、没停、没暂停，但失焦后每 3.6 秒被暂停→watchdog 拉回一次，抖动不可用。配置方案治标不治本。

**第二步 — 🟡 已实现待实机验收（2026-11-21）**

已落地：编译 0 错 0 警；DLL 已部署到游戏目录（70144B，与构建一致）；cfg 增加 `TrainingModeOnStart=false`。用户需重启游戏加载新插件后按下方验收。

**实机回归 bug 已修（2026-11-21，ADR-029b）**：TCP 连接已自动置 `TrainingMode=ON`，但用户按 Esc 仍被取消——日志 9 次 `watchdog unpause paused=True` 证明手动暂停被 watchdog `ForceUnpause` 吃掉。根因是 ADR-029 只改对了 `ClearAllMultipliers`，漏改触发条件 `if (gm.IsPaused || ts<=0.001f)`（旧版同样缺陷，正是用户“1-1 想暂停被阻止”的原始病根）。**修复**：`TickPauseWatchdog` 开头加 `if (gm.IsPaused) return;`，触发条件收窄为仅 `ts<=0.001f`，删除 `gm.ForceUnpause()`；日志改 `watchdog unfreeze paused=False`。

**实机回归 bug 2 已修（2026-11-21，ADR-029c）**：ADR-029b 后训练态失焦直接弹出暂停菜单且不恢复——日志 `ts=0.00 paused=True focus=False` 持续刷屏。根因：手动 Esc 与失焦暂停都是 `gm.IsPaused=true`，事后无法区分，`if (gm.IsPaused) return` 把失焦暂停也放行了。**修复**：新增 Harmony 前缀补丁 `FocusPausePatch` 拦 `GameManager.OnApplicationFocus(bool)`，仅 `TrainingEnabled && !focusStatus` 时手动写回 `m_applicationHasFocus` 后 `return false` 跳过 `Pause()`；手动 Esc 走输入系统不经过此方法，天然放行。补丁独立安装（不受 `HarmonyProjectiles` 牵连），非训练态 `return true` 零副作用。已编译部署（70656B，0 错 0 警），待重启游戏验证。

二次反编译 + 日志统计实证（`ilspycmd -t GameManager/BraveTime`，见 ADR-029）：
- **抖动真凶是 BraveTime 的 0 时间乘数，不是失焦暂停**：日志 `watchdog unpause paused=True` 仅 1 次、`paused=False` 879 次，紧跟玩家受击/死亡（`changing health to`）。受击序列 `RegisterTimeScaleMultiplier(0f, source)` 把 `Time.timeScale` 乘成 0；旧 watchdog 用 `ForceUnpause` 只清 GameManager 自己的乘数，清不掉其它 GameObject 的 0 乘数 → 反复抖动。
- `OnApplicationFocus(false)` 确实会调 `Pause()`（失焦暂停），但日志证明它只占 1 次，不是主因。**原 ADR-026 的拦 Pause/OnApplicationFocus 方案已否决**。
- 手动 Esc 走输入系统直接调 `Pause()`；watchdog 不区分来源，把所有暂停都撤销——这是用户“1-1 想暂停被阻止”的原因。

用户补充的核心问题：插件随游戏自启动、训练行为全程生效、游戏内无法开关；在 1-1 手动暂停被 watchdog 撤销。根因是**插件没有运行时 `TrainingMode` 状态**，watchdog/TCP 只看 cfg。

**已确认的方案（用户拍板 2026-11-21）**
- 引入运行时 `TrainingMode` 开关，三条入口全做：**P 键热键**（游戏内即时切换）+ **TCP 自动管理**（连接置 on / 断开置 off，为 P4 铺路）+ **cfg `TrainingModeOnStart`**（默认 false）。
- 关闭态：**watchdog 与 TCP server 两者都停**（纯游玩，零干扰零刷屏）。
- TCP 采用**常驻轻量监听**（不刷 diag、不抢焦点），解开“连接即 on”与“关闭态停监听”的冲突。
- watchdog 修正：用 `BraveTime.ClearAllMultipliers()` 清掉受击/死亡注册的 0 乘数（根治 879 次 `paused=False` 抖动），`Time.timeScale=1f` 兜底；不打 OnApplicationFocus/Pause 补丁。
- 门控：watchdog 只在 TrainingMode=on 生效；关闭时手动 Esc 暂停正常、插件零干扰。
- 代码落点：`game/EtgGym/Plugin.cs`（状态/门控/P 键/TCP mode/watchdog 修正）、cfg、`EtgGymEnv`（连接即 on）。不动选人/伤害/软重置逻辑。

**验收（先写标准，后写代码）**
- [ ] P 键可在游戏内切换 TrainingMode，日志明确打印 `[MODE] on/off`；默认 false 时 watchdog 不运行、diag 不刷屏、无动作注入（TCP 仅常驻监听等待连接）。
- [ ] TCP 连接自动置 on、断开自动置 off；`EtgGymEnv` 连上后无需手动按键即可训练。
- [ ] TrainingMode=on + 受击/死亡：`BraveTime.ClearAllMultipliers()` 后 `ts=1` 稳定，obs 持续，不再每 3.6 秒抖动。
- [ ] 30 分钟后台验收：`artifacts/p0_acceptance.json` 的 `watchdog_unpause` = 0（旧 ForceUnpause 回归信号，`watchdog_no_unpause` 判定），其余 4 项保持绿。`watchdog_unfreeze`（受击/死亡清乘数）仅作观测记录、**不设阈值**——其频率随挨打次数变化，不是每秒拉锯 bug。
  - 验收脚本 `p0_acceptance.py` 已修正（2026-11-21）：区分 `unpause`/`unfreeze` 两种文案并分别统计；`not_paused` 排除连接后前 3 秒的过渡暂停（`paused_true_transient`）。**注意**：旧口径的 `watchdog_quiet<10` 和 `paused_true==0`（无宽限）已废弃，旧 JSON 的这两项判定不可直接采信。
- [ ] **手动 Esc 暂停在任何模式下都正常**（补丁只拦失焦路径，不拦手动 Esc）；关闭 TrainingMode 后完全恢复原版游戏行为。
- [ ] **训练模式 ON + 失焦**：不再弹出暂停菜单，日志无 `paused=True`，`ts=1` 稳定、obs 持续（ADR-029c 的 `FocusPausePatch` 生效）。
- [ ] 日志出现 `[MODE] focus-pause patch installed`，且无非训练态误拦（`return true` 零副作用）。
- [ ] `build_deploy.ps1` 构建通过、部署到游戏目录，日志无编译/加载错误。

**验收结论（2026-11-21，30 分钟实机，`pass=true`）**

`artifacts/p0_acceptance.json`（修正口径）：

| 判定 | 结果 | 实测 |
|---|---|---|
| `obs_flowing` | ✅ | 80890 obs / 1800s / 44.9 obs/s / 0 重连 / 0 stall |
| `timescale_stable` | ✅ | 训练期 `ts=1` 全程；2 条 `ts=0` 在连接前 3s 过渡（`ts_not_1_transient=2`），已排除 |
| `not_paused` | ✅ | 训练期 `paused=False`；2 条 `paused=True` 同为连接瞬态（`paused_true_transient=2`） |
| `watchdog_no_unpause` | ✅ | `watchdog_unpause=0`（旧 ForceUnpause 回归信号消失，对比第一步 501 次） |
| `focus_moved_off_game` | ✅ | WorkBuddy 1791 / 游戏 6 / PowerShell 2；`focus_false=1793` |

补充：`watchdog_unfreeze=474`（≈15.8/min）全部紧跟 `changing health to`/`death guard reset`——受击/死亡注册的 0 乘数被 `ClearAllMultipliers` 清掉，属预期行为，**不设阈值不判失败**（区别于第一步的固定 3.6s 失焦拉锯）。用户另已实机确认失焦不弹暂停、手动 Esc 仍正常暂停。

**预计**：已完成

---

## 任务 2：S2.5-P1 遥测 + 录制（本轮）

**状态**：✅ 完成（2026-11-21 单元 + 实机验证全绿）  
**详细方案**：`docs/20-tasks/S2.5-console.md` 第 4 节

**范围决策（用户拍板 2026-11-21）**
- 暂无 PPO 训练脚本（S3 才有）→ 遥测/录制做成**独立模块**，对训练循环零侵入，S3 直接 import 接入。
- 用**随机动作循环**驱动验证 UDP + JSONL 全通，不重跑 30 分钟。
- 遥测内容取**精简实体 + 标量**（约 1–2KB/步）：seq/t/player 位置与 HP/enemies/projectiles 位置/action/reward/info，不转发全量 grid。

**文件**
- `python/etg_gym/telemetry.py`（UDP 127.0.0.1:8767，未连接 no-op，<1ms/步）
- `python/etg_gym/recorder.py`（每局 JSONL + meta.json + 读取接口）
- `scripts/p1_smoke.py`（验证脚本：UDP 接收 + 随机循环驱动 + JSONL 回读）

**验收（先写标准，后写代码）**
- [ ] `telemetry.py`：UDP 发送到 127.0.0.1:8767；无接收端时 `sendto` 不抛异常、不阻塞；单步序列化+发送 <1ms（用 1000 步计时）。
- [ ] payload 为协议约定精简结构：`type=step` / `seq` / `t` / `player` / `room` / `enemies` / `projectiles` / `action` / `reward` / `info`；实体只含 x/y/vx/vy/hp/radius 等必要字段。
- [ ] `recorder.py`：每局一个 `artifacts/sessions/<YYYYmmdd_HHMMSS>/episode_NNNN.jsonl`，每行一条 step；`meta.json` 含 start_time / git 状态 / 配置；录制可开关（默认关）。
- [ ] 回读：读取器能把写出的 JSONL 完整读回，行数一致、字段可解析。
- [ ] 开销：关录制时训练循环速率无明显变化；一局 60s/15Hz 约 900 行，文件大小可接受（<4MB）。
- [ ] 实机随机循环驱动：UDP 端能收到 step 包（允许少量丢包），JSONL 同步落盘，抽 3 帧与游戏 obs 位置对照一致。

**验收结论（2026-11-21，全绿）**

`scripts/p1_smoke.py`（隔离验证）+ `scripts/p1_live.py`（实机 30s）：

| 判定 | 结果 | 实测 |
|---|---|---|
| payload 精简 schema | ✅ | 1997 bytes/步，含 player/room/walls/enemies/projectiles/action/reward/info |
| 禁用真 no-op | ✅ | 0.073µs/步，0 发送 0 失败 |
| 无监听端不抛异常 | ✅ | `sendto` fire-and-forget |
| UDP 开销 <1ms | ✅ | 0.196ms/步（启用） |
| UDP 传输 | ✅ | 单元 200/200、实机 1378/1378，0 丢包，seq 有序 |
| 录制回读 | ✅ | 2 局、200 行 / 实机 1378 行，行数与 seq 一致；meta schema `etggym.step.v1` |
| 位置对照 | ✅ | 实机抽 3 帧 UDP player x/y 与 obs 精确一致（误差 <1e-6） |
| 录制开销 | ✅ | 关录制零开销；约 2KB/步，900 步/局约 1.8MB（<4MB） |

**预计**：已完成

---

## 任务 3：S2.5-P2 控制台 MVP

**状态**：⬜ 未开始  
**详细方案**：`docs/20-tasks/S2.5-console.md` 第 5 节

**文件**：`python/console/{app,ui,map_view}.py`、`scripts/console.py`

**目标**：Pygame 画 64×64 点阵地图 + 基础指标，实时显示玩家/敌人/子弹位置。

**验收**
- [ ] 控制台实时显示玩家/敌人/子弹位置；地图抽 3 帧与游戏对照一致。
- [ ] 关闭控制台后训练继续（遥测 fire-and-forget）。

**预计**：2–3 天

---

## 任务 3：S2.5-P3/P4 难度面板 + 启停/回放

**状态**：⬜ 未开始  
**详细方案**：`docs/20-tasks/S2.5-console.md` 第 6–7 节

**目标**
- 显示“危险度 / 策略不确定度 / 价值估计”；
- 控制台 Start/Stop 训练；
- JSONL 回放。

**验收**
- [ ] 三条难度指标 1–5Hz 更新。
- [ ] policy probe 使训练 FPS 下降 <5%。
- [ ] Start/Stop 可用，Stop 时模型已保存。
- [ ] 外部 CLI 启动的训练也能显示。
- [ ] 回放一局 JSONL，地图一致。

**预计**：2–4 天

---

## S3 之后（暂不进 NEXT）

S2.5 完成后，切到 `docs/20-tasks/S3-ppo.md`：

1. S3-A 决策频率 15Hz + dt reward + 2D 动作
2. S3-B 首次 PPO 500k + 20 局评估
3. S3-C 调优 / 课程

---

## 本轮不做

- ❌ PPO 训练本体（S3）
- ❌ 射击 / 清房 / 导航
- ❌ AutoBoot / mid-game 快照（ADR-018）
- ❌ 浏览器版控制台（已选本地 Pygame）

---

## 完成一个任务后

1. 更新 `docs/00-status/STATE.md` 看板。
2. 追加 `docs/00-status/SESSION_LOG.md`。
3. 新 API/概念写进 `docs/00-status/GLOSSARY.md` / `docs/10-design/game-api-notes.md`。
4. 用 3 句话向用户汇报：改了什么 / 为什么 / 怎么验收。
