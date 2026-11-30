# 项目状态（STATE）

> 这是项目的“唯一事实来源”。
> 每次会话结束更新；新会话先读它，不要靠聊天记录回忆。

- **更新时间**：2026-11-30
- **当前阶段**：**S3-C 暂定训练失败（卡门 + 门未关可跑出房间）**——暂停训练与评估；先补 P3/P4 插件，之后再重新修复训练；旧 53.5/59.9 与 41.8/55.4 均**不算通过**
- **一句话**：P0/P1/P1.5/P2 + 黑屏修复全部实机通过；S3-A 已收尾（A/B/D ✅，C 已批准豁免）。S3-B 按 ADR-035 已落地 extractor / 训练 / 评估脚本；首次实机 100k 在 702 步崩溃（C# payload `player.vx/vy=NaN`，且 69/77 条 tick 为 `ts=1.00`），证据归档 `artifacts/ppo/failed_20261125_1111/`。ADR-036 已完成：C# `F()` 非有限数归零 + BraveTime 持久乘数维持 2x + watchdog 偏离修复；Python IPC/obs 双层 NaN 兜底与 `nonfinite_obs_fields` 证据字段；C# 编译 0 错 0 警，离线 `artifacts/ppo/s3b_offline.json pass=true`（10 项）。新 DLL 已部署到 `<游戏>\BepInEx\plugins\EtgGym\EtgGym.dll` 并校验（74752B，SHA256 `72867B96…BCD022`，`DEPLOY_VERIFY=OK`；旧版留档 `artifacts/deploy_backup/20261125_pre_ADR036/`）。预检：首轮 `artifacts/s3_precheck_2x.json` 因 wall-clock 1x 判据误报 `pass=false`（证据保留）；ADR-037 改为 scaled 游戏秒判频并新增 `nonfinite_obs_fields` 进 pass，修正后 `artifacts/s3_precheck_2x_fixed.json` `pass=true`（1537 步 / `hz_scaled=13.641` / `nonfinite=0` / 0 重连 / `ts_ok=true`）。100k 实机：`s3b_train_summary.json pass=true`，`end_step=100352`、0 重连、`nonfinite_obs_fields=0`、稳态 18266 样本全 `ts=2.00`；`s3_eval_100k.json pass=true`（`ep_rew_mean=12.074`、`mean_survival_s=17.4968`）。ADR-038：死亡软重置瞬态 `max_step_gap=16.244s` 不计入 5s 门槛、checkpoint 按 SB3 `n_steps=1024` 对齐命名为 `ckpt_50176/100352.zip`，B ✅。400k 续训在 355,933 步因 TCP 观测超时中断（`s3b_train_summary.json pass=false`，1 次重连、0 NaN、稳态全绿；无 `s3_eval_500k.json`），`ckpt_interrupt.zip` 权重全有限；用户选不重启游戏直续，已从该 ckpt 续训剩余 144,419 步（`train_resume.log`），游戏侧 `TrainingMode=ON`/`ts=2.00` 正常。

---

## 看板

| 模块 | 状态 | 证据 / 文件 |
|---|---|---|
| BepInEx + 插件加载 | ✅ 完成 | `BepInEx/LogOutput.log`，`EtgGym 0.1.0 loaded` |
| E1 输入注入（移动/翻滚/射击） | ✅ 通过 | 位移 5.563；`ForceStartDodgeRoll=True`；射击 `bullets=1` |
| E2 瞄准 | ✅ 通过 | `forceAimPoint=(209.13,82.44)`，`unadjustedAimPoint` 稳定 |
| E3 生/清敌人 | ✅ 通过 | 3 个 `BulletMan(Clone)`，清理后 `roomAll=0` |
| E4 子弹枚举 | ✅ 通过 | `static=1, harmony=1, find=1`，累计 `added=94/removed=93` |
| E5 2x 加速 | ✅ 通过 | `timescale=2.0` 跑 60 秒，无穿模/卡动画 |
| Python 训练环境 | ✅ 完成 | Python 3.12.16，torch 2.11.0+cu128，SB3 2.9.2 |
| S1-A 固定房间 + 出生点 | ✅ 完成 | 固定 seed `20261108`；20/20；两轮重启 base/local 完全一致 |
| S1-B 房间软重置 | ✅ 完成 | `T` 20/20；清敌 3→0；子弹 after=0；退出再进成功 |
| S1-B 死亡拦截（训练） | ✅ 通过 | 10 分钟测试中 39/39 次 `death intercepted` + `reset ok=True`；敌 3/弹 0/HP 3.0 |
| S1-C TCP + JSON 通信 | ✅ 完成 | 1-1 内 600s/26981 obs/0 重连；断线重连通过；`parse_ms p95=0.000ms`（30s） |
| S1-C TrainingBoot | ⏸ 延后（ADR-018） | 正常 UI+手动走门：枪/敌弹正常；程序化选人/`StartFirstFloor` 导致 `gunLocal.z≈3`，自动走门被挡；AutoBoot=false |
| 当前存档备份（中文/1440×1080） | ✅ 已保存 | `backup/saves_current.zip`（旧备份已删除） |
| S1-D Python `EtgGymEnv` | ✅ 完成 | `python/etg_gym/env.py`；reset/step 实机通过；Dict obs + `MultiDiscrete`；check_env 确定性检查不适用 |
| S1-E 无人值守 + 看门狗 | ⏸ 延后（Demo A 非阻塞） | TCP 600s + 39 次死亡拦截已覆盖主要稳定性；独立 10 分钟 timeScale 断言留到 S3 |
| S2-A C# 观测 v2 | ✅ 完成 | version=2；墙缓存 172 cells；active 敌弹 items；JSON 2.4KB；`death_count` |
| S2-B Python grid/scalars/rays | ✅ 完成 | `obs.py` + `env.py`；grid 7×64×64 / scalars 20 / rays 32；实机通过 |
| S2-C reward v1 + 随机基线 | ✅ 完成 | 10 局：mean_reward=51.44 / survival=20.11s / deaths=10/10；v2 600s/26962 obs/0 重连；`artifacts/s2_baseline_random.json` |
| S2.5-P0 配置方案（第一步） | ❌ 实测未通过 | 30min/78165 obs/0 重连；`ts=1` `paused=False` obs 全过；但 watchdog **501 次**（≈3.6s 一次，抖动）；`pass=false`（4/5）；已由第二步取代 |
| S2.5-P0 运行时 TrainingMode + watchdog 修正（第二步） | ✅ 完成（30min 验收通过） | ADR-029/029b/029c：TrainingMode 运行时开关（P 键/TCP 自动/cfg，默认 off）；watchdog `BraveTime.ClearAllMultipliers()` + 放行手动 Esc；Harmony 前缀拦失焦暂停。**验收**：80890 obs/1800s/44.9/s、0 重连 0 stall、watchdog_unpause=0、训练期 `ts=1 paused=False`、失焦 1793 条全绿；474 次 unfreeze 全随受击（预期，不设阈值）；2 条瞬态 paused 为连接前 3s，已排除。`artifacts/p0_acceptance.json` `pass=true`（修正口径） |
| S2.5-P1 遥测 + 录制 | ✅ 完成（复核通过） | `telemetry.py`(UDP 8767 精简 2KB/步, no-op 未连接) + `recorder.py`(每局 JSONL + meta)；复核 `p1_smoke` 200/200、1997B、0.1301ms/步；实机 `p1_live` 30s/1378 obs/0 丢包/位置 3 帧精确匹配；缺口见 P1.5 |
| S2.5-P1.5 遥测集成层 | ✅ 完成（实机通过） | ADR-030：`env.last_raw_obs` + `wrappers.py::TelemetryWrapper` + payload `schema/type/episode` + `flush_every` + 微秒目录 + `--out`；`p1_wrap_test` 3 局×50 步=3 reset+150 step；`p1_smoke` 复跑 2035B/200/200/0 丢包；实机 `p1_live_wrap.py` 30.51s/1344 obs/44.05 obs/s/0 重连/UDP 1345 收 1345（1 reset + 1344 step）/JSONL 1344 行/`schema_ok=true`/`pass=true` |
| S2.5 训练黑屏修复（Pixelator 入场复位） | ✅ 实机通过（含手动 Esc 回归） | ADR-031：日志证实接入前 `fade=0/sat=0/paused=True`，训练 ON 后某处 `ForceUnpause` 只恢复 saturation 不恢复 fade → 世界全黑；手动 Esc 恢复是 `PixelateCR` 首帧写回 `fade=1`。现仅在 OFF→ON 入场时 `ForceUnpause` + `ClearAllMultipliers` + `fade/sat/overrideTileScale=1` + `overridePause=false`，之后不再干预（手动 Esc 仍放行）。Debug/Release 编译 0 错 0 警；Release DLL 已部署（73728B，SHA256 `4C154798…23D0D1`）。**实机复验通过**：`[pix:entry-before]` `fade=0/sat=0/paused=True` → `[pix:entry-after:tcp-connect]` `fade=1.000/sat=1.000/paused=False/ts=1.00`；训练全程 `[pix:tick]` 均 `fade=1.000`，不再黑屏；`p1_live_wrap_fixed.json` 30.51s/1346 obs/0 重连/UDP 1347 全收/JSONL 1346 行/`pass=true`；用户确认训练中按 Esc 仍能弹出暂停菜单（ADR-029b 未回归） |
| S2.5-P2 审查（Stage 5–9） | ✅ 完成 | `artifacts/reviews/P2/`：zoom_out / comprehension / critic / intermediate / implementation_readiness / goldfish_review_report；结论：按原稿不可实现，已收敛 |
| S2.5-P2 复审（Stage 9 Round 2） | ✅ 完成（R2 已修） | `implementation_readiness_report_round2.md`：上一轮 4 Blocker 2 修/1 部分/1 接口；新增 4 Blocker（near-wall fixture、106/101/5、reset 语义、`--no-udp` pass）已修 |
| S2.5-P2 Pygame 控制台 MVP | ✅ **全部通过**（A/B/C/D） | ADR-032：`python/console/`（`map_view` 统一投影链 / `receiver` 校验 / `app` headless pump / `ui` 1280×720 + 中文字体回退英文）+ `scripts/console.py`（第二实例 exit 2）+ `scripts/p2_smoke.py` + `p1_live_wrap --no-udp/--session-root/--resets` + `p2_live_frame_check.py`。**A/B**：`p2_smoke` 10/10 全绿（3 帧手算逐格一致、四通道 sum>0、`ticks_per_s=46863`、`106/101/5`、reset `traj 50→0`、`episode=2`、首包无 reset log）。**实机 C**：45.01s/2019 obs/44.85 obs/s/0 重连/2 reset/UDP 发 2021/JSONL 2019 行；控制台开+点击后 game `paused=False ts=1`（diag 45/45、`[pix:tick]` 45/45），`[pix:watchdog-before]` 12×ts=0→after 12×ts=1；帧对照 3 帧 seq 5/1014/2024 逐格 diff=0、四通道非空（`p2_live_frame_check.json pass=true`）。首跑 `pass=false` 是采样口径假阴性（3×entry-before + 12×watchdog-before 被当稳态），5.6 `CHANGELOG-2` 修正后重算 `pass=true`。**性能 D**：同 seed 20261108，无控制台 3×60s `44.92/44.89/44.78`、有控制台 3×60s `44.93/44.77/44.91`，中位数 `44.89 vs 44.91`（阈值 42.645、比值 1.0004），6 次全 `pass=true / 0 重连`；`render_fps=30.04≥10`（5s/151 帧）。证据 `artifacts/p2_perf.json pass=true` |
| S2.5-P3 难度面板 | ⬜ 未开始 | 危险度 / entropy / value |
| S2.5-P4 启停 + 回放 | ⬜ 未开始 | Start/Stop + JSONL 回放 |
| S3 计划审查（Stage 9） | ✅ 完成（2026-11-24） | `artifacts/reviews/S3/`：9 Blocker / 12 Major；18 条 PROPOSE FIX 已写入 `docs/20-tasks/S3-ppo.md`（auto accept） |
| S3-A 决策频率 15Hz + dt reward + 2D 动作 | 🟡 **功能完成**（A/B/D ✅，C ⚠️ 豁免） | ADR-034：C# `TickTcp` 每帧应用动作、scaled `Time.time` 15Hz 发布 obs（`_nextDecisionTime = Time.time + 1/15`，赋值不 `+=`）；新增 `[Training] Timescale`（默认 1），watchdog/入场恢复配置值；`env.py` dt reward（`DT_CAP=0.2`、`[-12,2]`、`near_miss=0`、`dt_clipped_steps`）；`wrappers.py::DemoAActionWrapper([9,2])`（roll+move=0→move=3/aim=0）；`scripts/s3_acceptance.py` 四模式。C# Debug/Release 0 错 0 警，Release DLL 已部署 74240B（SHA256 `99CB346F…5D30C13`）。**A**：`s3_acceptance_offline.json offline_pass=true`（映射 4 例 + dt 合计 1.0 + cap/clip/near_miss）。**B**：`s3_acceptance_live.json pass=true` — 60.02s/824 步/13.728Hz/`dt_clipped_steps=0`/0 重连/`max_gap=0.172s`/稳态 274 样本全 `paused=False ts=1`。**C**：`s3_acceptance_baseline.json` — 10 局全完成、`reward_matches=true`（4.897）、`mean_steps=248.5`、`mean_survival=17.397`、`mean_hz≈14.28`（14.22–14.34 证明频率正确）；artifact `pass=false`，已按 CHANGELOG-2 记为**已批准豁免**（不重跑、不改阈值），waiver 见 `artifacts/s3_acceptance_baseline_waiver.json`。**D**：`s3_acceptance_soak.json soak_pass=true` — 600.02s/8310 步/13.849Hz/0 重连/`max_gap=0.224s`/稳态 2686 全绿。日志 3× `[S3-A] decision clock started hz=15 interval=0.0667 timescale=1`。回归 `p1_smoke`/`p1_wrap_test`/`p2_smoke`/`p2_live_frame_check` 全绿 |
| S3-B 首次 PPO 500k + 20 局评估 | ✅ 训练流程通过（性能由 S3-C 判定） | 续训 `AMRZET` 完成：`s3b_train_summary.json pass=true`（`start=355933 / end=501341`、0 重连、`nonfinite=0`、`paused_ok/ts_ok/decision_clock_ok` 全 true、`fatal=null`）。正式 20 局 `s3_eval_500k.json` `mean_survival_s=25.055 < 30`、`pass=false` **正确**；DET 18.34s / SMP 31.77s（`ep_rew_mean` 平台化 19.4/18.7/19.2）。ADR-039 批准：三层根因独立——①策略弱（SMP 31.8s<45s）②argmax 坍缩（DET 熵 0.569 vs SMP 1.808、70% 锁死 move=7）③roll-only fallback 写死 `move=3` 撞墙（DET 冻结 68%）。已落地：安全 fallback（`wrappers.py` + 9 条 unittest 全绿）、det/smp 分项（mean/median/min/max/ratio/entropy）、`s3_eval_100k.json` label、重评脚本 `eval_ppo.py`。重评完成：`s3_eval_500k_reval.json` 为 v1 权重 × v2 wrapper 的 OOD 结果（DET 14.43 / SMP 24.16），归因修正见 ADR-040；v1 证据保留，见 `docs/20-tasks/S3-C-recovery.md` |
| S3 报告 / Demo A 收尾 | ❌ Demo A 未通过（卡门 + 门未关）；报告保留为负结果 | `docs/30-reports/S3-report.md`、`docs/30-reports/S3-failure.md`；ADR-041/042/043；NEXT 任务 3 |
| S3-C 复现 / 训练 | ❌ 暂定训练失败（卡门 + 门未关）；20 局已取消 | `docs/20-tasks/S3-C-reproduce.md`、`docs/30-reports/S3-failure.md`；5 局快评发现卡门；相邻房间门未关，模型可跑出 Arena；旧 53.5/59.9 来自随机房间 `(118,132)`，不可复现；新 `(102,11)` OOD |
| S3-C 调优 / 课程（旧结果） | ❌ 不通过（卡门/不可复现） | 门槛（ADR-039）：`sampled_mean>=45 AND det_mean>=30 AND det/smp>=0.75 AND 20 局全完成 AND 0 重连 AND nonfinite=0`。v1 基线 SMP 31.77 / DET 18.34（fail）；v1×v2 OOD 重评 SMP 24.16 / DET 14.43（不可直比）；ADR-040 降熵 `ent_coef=0.003` 从 `ckpt_501341` 续训 1M → `end_step=1501789`（`s3b_train_summary.json pass=true`、`interrupted=false`）。两次完整 20 局：`s3_eval_v2_1003101.json`（DET 60.0 / SMP 59.657 / ratio 1.0057）、`s3_eval_v2_1501789.json`（DET 53.524 / SMP 59.953 / ratio 0.8928），均 `s3c_pass=true`、0 重连、0 NaN。停止规则全程未再触发；DET 已达标，无需退火 0.001，不进 Step 3。详见 `docs/20-tasks/S3-C-recovery.md` §2.6 |

---

## Demo A 对照表（2026-11-30）

| 策略 | 平均存活 | 相对随机 | 证据 |
|---|---:|---:|---|
| 随机 2D（15Hz） | 17.397s | 1.00× | `artifacts/s2_baseline_random.json` |
| 规则 bot | — | — | 未实现，ADR-041 偏离 |
| PPO deterministic | ❌ 53.524s（旧随机房间/卡门，不可复现） | — | `s3_eval_v2_1501789.json`（10 局，已作废） |
| PPO sampled | ❌ 59.953s（旧随机房间/卡门，不可复现） | — | 同上（10 局，已作废） |

**结论：Demo A 未通过。** 旧 PPO 数字来自随机房间 `(118,132)`，且用户确认存活方式是**卡门/奖励作弊**，不能作为 pass；`(11,84)` 的 41.8/55.4 也是 OOD 快评，同样不算。当前模型暂定为训练失败；等 P3/P4 插件补完后重新修复训练与评估。

---

## 已完成（带证据）

### S0：游戏侧可行性

- 报告：`docs/30-reports/S0-report.md`
- API 笔记：`docs/10-design/game-api-notes.md`
- 结论：内部 forced-input 路线成立，**不需要 ViGEmBus**。

### S1-C TrainingBoot（阻塞）

- **正常路径已验证**：正常选人 UI + 手动走门进 1-1 → `gunParent=GunAttachPoint`、`gunLocal` 正常、敌人 `state=Normal/engaged=True`、`projTotal=1 active=1`。
- **自动路径问题**：
  - 直接 `Foyer.OnSelectedCharacter` / `StartFirstFloorFromFoyer` 会导致 `gunLocal.z≈3.0`。
  - 直线自动走门会在 Foyer 中途被挡住（本轮停在 `(28.8,37.3)`）。
- 当前 `AutoBoot=false`；训练启动暂用“手动选 Pilot + 手动走门”。
- 后续方案：mid-game 快照直接加载，或接入游戏 `Pathfinder` 做真实寻路。
- 当前存档备份：`backup/saves_current.zip`（中文、1440×1080；旧备份已删除）。

### S1-B 死亡拦截（训练，单次通过）

- Harmony 拦截玩家 `HealthHaver.Die`：恢复 1 HP、跳过死亡流程；下一帧调用 `SoftReset`。
- 配置：`[Training] DeathGuard = true`（仅训练；正常游玩设 false）。
- 端到端证据（手动进 1-1 + F4 生成 3 敌，TCP 随机动作 10 分钟）：
  - `death intercepted` 39 次，`death guard reset ok=True` 39/39。
  - 每次 `clear enemies before=3 roomAll=0`，`soft reset done ok=True hp=3.0/3.0 prevent=False`。
  - 重置后 `gunParent=GunAttachPoint`、`gunLocal=(-0.2,0.3,0.0)`，未回 Breach。
- 已确认：重置后敌人 `engaged=True/state=Normal`，会继续出弹；39 次重置期间 active 子弹持续出现并清零。
- 贴图/渲染修复：`RepairPlayer` 清 `m_handlingQueuedAnimation`（`ClearDeadFlags`），并清空枪/手 `ToggleGunRenderers/HandRenderers` override；复活后人物与枪贴图正常。

### S1-D Gymnasium 封装（完成）

- `python/etg_gym/env.py`：`EtgGymEnv(gym.Env)`，懒连接 localhost TCP。
- `reset()`：发送 `reset=1` + `seq`，等待 `reset_ack_seq`，C# 调用 `SoftReset`；失败抛 `RuntimeError`。
- `step(action)`：发送完整 `MultiDiscrete([9,16,2,2,2,2])`，等待 `last_action_seq` 对应的 obs。
- obs（MVP）：`player (5,)`、`enemies (3,5)`、`counts (4,)`；`reward=0`。
- 证据：5s/225 steps；30s/1350 steps；两次 reset 均 `reset_ok=True`；3 敌、HP 重置、`queuedAnim=False`。
- `check_env` 的 step 确定性断言不适用于实时游戏（`seq/time` 每帧变化）；替代检查为空间 `contains` + 实机 reset/step。

### S2 观测 v2 + Reward v1（完成）

- C# `BuildObservation` version=2：玩家资源/速度/枪、房间墙缓存、敌人速度/半径、active 敌弹 `items`、`events.death_count`。
- 墙：进入房间采样一次（含 2 格 margin），实测 172 cells；JSON 约 2.4KB/帧。
- Python `obs.py`：grid 7×64×64（0.25m/格，16m 窗口）、scalars 20、rays 32；`env.py` 改为 Dict obs。
- Reward v1：存活 + HP 伤害 + 死亡惩罚 + near_miss；`terminated` 用 `death_count`。
- 证据：10 局 `mean_reward=51.44`、`mean_survival=20.11s`、`deaths=10/10`、`mean_steps=928.1`；`artifacts/s2_baseline_random.json`。
- 附加修复：`SoftReset` 清枪/手渲染 override，复活后枪贴图恢复；用户确认。

### S1-A 固定房间（完成）

- 固定 seed `20261108`：两轮重启 `base=(11,84) dims=(20,20)`、玩家 local `(9.25,9.13)`、3 敌人 local 完全一致。
- 20/20 次一致性测试：`cycles=20/20`，`roomAll=3/0`。
- 事故与修复：运行时换角色导致枪/手错位（ADR-014）；`PreventPausing=true` 导致朝向/射击锁死（ADR-015）。
- 未验证项：真实选人界面按 F4 自动选 Pilot（手动选 Pilot 已验证）。

### 插件与控制

- 源码：`game/EtgGym/`
- 部署：`D:\steam\steamapps\common\Enter the Gungeon\BepInEx\plugins\EtgGym\EtgGym.dll`
- 构建：`scripts/build_deploy.ps1`
- 按键：F1 运行时换角色已禁用；K/L 修复/恢复；O 保存彩虹关闭；J 20 次一致性测试（仅调试）

### Python 环境

- 位置：`.venv\Scripts\python.exe`
- 版本：Python 3.12.16 / torch 2.11.0+cu128 / SB3 2.9.2 / Gymnasium 1.4.0 / TensorBoard 2.21.0
- 自检：`scripts/check_env.py` 输出 `ALL OK`
- GPU：RTX 5060 Ti，capability `(12, 0)`

### 文档与学习

- 文档导航：`docs/README.md`
- 学习计划：`D:\VS Code\ETG_selfLearning\docs\01-学习路线.md`（已移出工程）
- S1 计划：`docs/20-tasks/S1-plan.md`
- S2 任务：`docs/20-tasks/S2-obs-reward.md`
- S2.5 控制台：`docs/20-tasks/S2.5-console.md`
- S3 计划：`docs/20-tasks/S3-ppo.md`
- 工作协议：`AGENTS.md`

---

## 已知问题 / 坑

| 问题 | 影响 | 处理 |
|---|---|---|
| Arena 相邻房间门未关闭 | 模型可通过门跑到下一个房间躲避，存活时间失效 | ❌ 已确认（2026-11-30）；封门/限制边界 + 每步检查 `player.CurrentRoom`；`room_escape` 记 invalid（ADR-043、`S3-failure.md`） |
| 卡门 / 贴门框 | 模型利用门/墙挡子弹，存活不是正常躲避 | ❌ 已确认；加贴门/贴墙 + 低速检测，惩罚或终止；eval 记 `door_camping_ratio`（ADR-042/043） |
| 失焦时 `Time.timeScale=0` | 所有注入失效 | S1 用 `ForceUnpause` watchdog；**禁用 `PreventPausing=true`**（会锁瞄准/射击） |
| 游戏必须置顶才能训练 | 不能边训练边用电脑 | **S2.5-P0**：关 `KeepGameFocused`、保留 watchdog；不够再 Harmony 补丁（ADR-026） |
| 控制台窗口会抢焦点 | 可能把训练暂停 | P0 必须先过；控制台放第二块屏或置顶 |
| `forceAimPoint` 是 `Vector2?` | 写成 `Vector3` 会编译失败 | 统一用 `Vector2` |
| F12 是 Steam 截图热键 | 调试键被截走 | 训练不依赖 F 键；改用配置/模式开关 |
| `QuickRestart` 可能写坏存档 | 存档异常 | **训练禁用**；改用房间软重置 |
| 运行时换角色（ClearPrimaryPlayer/prefab） | 玩家对象/枪挂点/输入损坏 | **禁止**；Pilot 只能在正常选人界面选（ADR-014） |
| BepInEx 控制台抢焦点 | 游戏暂停 | 关闭控制台，只写文件日志 |
| 选人界面缺 `select_idle` | 每帧报错、单核 96%、掉帧 | TrainingBoot 自动禁用坏 idle doer，走正常 `Foyer.OnSelectedCharacter` |
| `XInputInterface32.dll` x86 报错 | 日志噪音 | ETG 自带，**无害**，不要修 |
| 手动进 1-1 不会自动布场 | 需按一次 F4 | C 方案接受；F4 只做首次 `Setup`，之后死亡拦截/软重置自动生成 3 敌 |
| `gymnasium.check_env` 的 step 确定性断言失败 | 实时游戏 `seq/time` 每帧变化 | 不作为失败；用空间 `contains` + 实机 reset/step 循环替代 |
| reward v1 按每 step `0.067`，实机 obs 约 45Hz | 生存奖励约 3/s，偏离“约 15Hz = 1/s” | **S3-A 修**：C# 时间驱动 15Hz + Python 按 `dt` 计奖励（ADR-022/023）；S2 基线只作对照 |
| Demo A 动作空间是 6 维，含射击 | 探索空间大，且会改变“纯躲避”任务 | S3 用 `DemoAActionWrapper` 压成 `[9,2]`（move+roll，ADR-024） |

---

## 不要做

- 不要用 `QuickRestart` 做重置。
- 不要引入 ViGEmBus / vgamepad。
- 不要改回纯像素输入（除非 `DECISIONS.md` 记录原因）。
- 不要在 Demo A 阶段做射击/清房/导航。
- 不要把 F 键当训练接口。
- 不要在暂停状态下判断注入失败。

---

## 关键路径

```text
游戏可控 ✅
   ↓
固定房间 + 固定出生点（S1-A）
   ↓
房间软重置（S1-B）
   ↓
TCP + JSON 闭环（S1-C）
   ↓
Python EtgGymEnv（S1-D）
   ↓
观测 + 奖励（S2）
   ↓
后台训练 + 本地控制台（S2.5）
   ↓
PPO 训练（S3）
   ↓
Demo A：存活 60 秒
```

---

## 下一步

见 `docs/00-status/NEXT.md`。
