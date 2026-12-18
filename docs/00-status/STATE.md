# 项目状态（STATE）

> 当前入口：`START_HERE.md`（导航）；本文件只存项目状态。
> 每次会话结束更新；新会话先读它，不要靠聊天记录回忆。

- **更新时间**：2026-12-18
- **当前阶段**：**P3 ✅ → P4 ✅ → 固定战斗房间 ✅（ADR-050 实机验收通过）→ S3 重训（ADR-051：阶段 0/1/2 ✅ 全完成，阶段 3 从零 100k 训练 ✅ + 20 局 eval ❌ 未达标，续训待用户决策）**——S3-C 暂定训练失败（卡门 + 门未关）；发现 escape/camping 从未进 Python 评估链，ADR-051 先补通路；阶段 1：C# room 加 additive `fixed`/`escape_count`（version=2 不变）、Python info/eval 接 escape 硬判据、旧 payload 标 unavailable 不计 pass、door_camping 标 N/A，`artifacts/s3_retrain_smoke.json pass=true` 8/8 + 回归全绿 + Debug/Release 0 错 0 警；**阶段 2 ✅ 实机验收通过（2026-12-17 12:19）**：旧 DLL `8898197B…` 备份 `artifacts/deploy_backup/20261217_120818/`，Release `4f61a9e0…04efbf` 已部署；用户重开（PID 7288）走 canonical F4，只读 TCP 客户端抓到**真实 raw obs JSON** 含 `'version':2 / room.fixed=True / room.escape_count=0 / base=(263,6) / dims=(20,20)`，383 obs / 0 重连 / 0 arena_escape / 0 NaN / 0 fallback / 3 敌交战；证据 `artifacts/fixed_arena_live/20261217_1219_phase2_verify/acceptance_summary.json`（verdict=PASS）。**阶段 3 训练 ✅ / 20 局 eval ❌ 未达标（续训待决策）**：从零 100k 分块（`--out artifacts/ppo_retrain --seed 20261108 --timescale 2 --record`，不 `--resume`），task `i9dp11` exit 0、end_step=100352、日志 `artifacts/ppo_retrain/train_100k.log`，曲线 ep_len 288→323 / ep_rew 8.4→11.2 / expl_var→0.94，全程 arena_escape=0/fallback=0/NaN=0；证据 `artifacts/ppo_retrain/train_100k_evidence.json`。20 局正式 eval（task `IJGpt4`，`--ckpt ckpt_100352.zip`，pipefail，EVAL_EXIT=1 为正常未达标信号）：**环境/数据判据全过**（frozen_split、escape=0+additive、door_camping N/A、all_fixed、0 重连、0 NaN）——ADR-051 阶段 1 评估链修复确实生效；**性能判据全败**：`smp=19.5s(<45)`、`det=13.7s(<30)`、`det/smp=0.70(<0.75)`、`s3c_pass=false`、death_rate=1.0。这是干净的能力失败，非旧卡门假阳性。证据 `artifacts/ppo_retrain/s3_eval_20ep_100352.json` + `s3_eval_20ep_acceptance.json`。**100k 后是否续训到 500k 另行决策**（ADR-051 不自动批准）。首次 eval 曾因用户误关游戏中断（已归档 `eval_20ep_interrupted_20261217_1336/`，非 bug），重跑后完整。开工前修正了 ADR-052 训练启动器 `--out` 从旧 `ppo` 改为新根 `ppo_retrain`（提交 `b46325d`）。另 ADR-052 启动快捷键（Ctrl+Alt+C 控制台 / Ctrl+Alt+T 训练）✅ 已实现，`artifacts/launcher_smoke.json` 7/7，桌面 `.lnk` 需用户本地跑 `create_shortcuts.ps1` 生成（沙箱禁 COM）。**ADR-053 翻滚禁用 A/B 草案已批准，阶段 0 ✅（13/13 + unittest 14/14 + P2/P3/P4 不回归；`--no-roll` 只屏蔽送达 roll、动作空间/旧 ckpt/reward 不变），阶段 A 实证 ❌ 未过门槛：smp 19.50→16.11s（-17.4%）、det 13.72→13.98s、策略 79.3% 步仍请求 roll、冻结帧升到 43.8%，不触发 move-only 重训）→ **ADR-054 续训 500k 被用户 14:14 叫停并作废**（task `AJLBTc` 已 kill，无 ckpt/JSON 落盘，仅留 `artifacts/ppo_retrain_500k/train_500k.log`）→ **ADR-055 真禁翻滚训 1000 局**：`[9,1]` 结构去翻滚维度、`--episodes 1000 --episodes-per-chunk 100 --move-only` 从零训、新根 `artifacts/ppo_no_roll_1000ep/`；阶段 0 离线 ✅（11/11 + 18/18），**阶段 1 实机 772/1000 局被用户叫停**——左下角 (1,2) 成无伤刷 dt 点（角落 reward 0.0564＝其它位置 7.5×、23561 步伤害恒 0、72% 冻结帧），ADR-056 诊断 reward hacking，7 个 checkpoint/eval_history 保留不覆盖，地图/插件/escape/NaN 全排除，证据 `artifacts/ppo_no_roll_1000ep/corner_camping_diagnosis.json` → **ADR-057 反蹲坑 reward 已批准**：`dt × min(1,(位移/0.20)²)`（角落 0.0564→0.00641、正常走位满额、零位移 0），仅改 env.py + telemetry，obs/动作空间/C#/判据不动，阶段 0 离线 ✅（`anti_camp_smoke.json` 19/19 + unittest 18/18 + 6 smoke 不回归），**阶段 1 从零重训 1000 局待游戏确认**，新根 `artifacts/ppo_no_roll_1000ep_anticamp/`。方案见 `docs/20-tasks/S3-retrain.md` + ADR-051~057；步骤 RUNBOOK §20~§24。
- **一句话**：P0/P1/P2 + S3-A/B/D 已通过；S3-C 判定失败（卡门 + 门未关，旧数字作废）；P3 ✅、P4 ✅、固定房 ✅ 均完成；S3 重训 ADR-051 阶段 0/1/2 ✅（阶段 2 additive 字段实机 PASS）、阶段 3 从零 100k 训练 ✅ / 20 局 eval ❌ 未达标（环境判据全过、性能判据全败，真实能力不足非卡门假阳性），续训到 500k 待用户决策；ADR-052 启动快捷键 ✅（离线验收过、桌面图标待用户本地生成）；ADR-053 翻滚禁用 A/B 阶段 0 ✅、阶段 A ❌ 未过门槛（禁翻滚更差）；ADR-054 续训 500k 用户叫停作废（无 ckpt）；ADR-055 真禁翻滚 `[9,1]` 从零训 1000 局实机 772 局因 reward hacking 叫停（角落刷 dt）；ADR-056 诊断归档；ADR-057 反蹲坑 reward 阶段 0 ✅ 19/19 + 阶段 1 从零重训 1000 局 ✅ + 20 局 eval 完成：蹲坑消除（角落停留 14.8%→~1%、冻结帧 72%→2.5%）但性能门槛未过（smp=19.66/det=17.87/death_rate=1.0/s3c_pass=false，真实能力缺口）；修复 eval move-only 输出路径硬编码 bug；ADR-058 往复踱步 hack：阶段 0 ✅；阶段 1 从零重训 100 局时被用户新观察打断，任务 `SySixd` 已停、证据保留；ADR-059 方向一致性因子已批准：换向/挨打诊断显示 99%+ 挨打发生在换向 3 步内、动作 run 中位数 1 步、0.3–0.6 一致性桶仍拿 0.892 满额 dt；新增 `coherence_8`/`coherence_factor`（REF=0.6/FLOOR=0.25）乘在 ADR-058 因子上，阶段 0 ✅ `coherence_smoke.json` 25/25 + unittest 18/18 + 8 smoke 全绿；新根 `artifacts/ppo_no_roll_1000ep_coherence/` 从零重训 1000 局 ✅ + 20 局正式 eval ❌：一致性因子生效但行为未收敛（后期一致性 0.405→0.382、反转率 0.197→0.348），smp=21.106/det=21.805/death_rate=0.95/s3c_pass=false；诊断见 `artifacts/adr059_direction_diagnosis.json`，证据 `adr059_acceptance.json`；补充死亡逐帧只读诊断完成：19/20 死、85.1% 命中在右墙带、贴墙命中率 4.24×，ADR-060 Stage 0 ✅ / Stage 1 ✅ 完成但 ❌ 未过门（墙边脱离 / 动作语义 / obs 表达；用户硬约束：不再调 reward 权重或 ent_coef 重跑 1000 局；Stage 0 `wall_escape_smoke.json` 29/29，阈值 0.75m；Stage 1 wrapper 使 det pinned 67.01%→32.67%、贴墙命中 42→21，但 det_median 仅 +0.34%、smp -11.98%，伤害搬到场内，预注册门 2/4 失败；**Stage 2/3 未授权、不加权重、不重训**；证据 `artifacts/adr060_wall_escape/adr060_stage1_ab_diagnosis.json`）；伤害搬场只读诊断确认改写步后续命中率 4.24×、右半场新增命中 47/56，ADR-061 Stage A ✅（威胁评分默认关闭、965 改写步风险 -26.29%、`threat_aware_smoke.json` 21/21）；Stage B 首次尝试 INTERRUPTED（reset 时 TCP 3s 无 obs，游戏可连接但不处理 reset；未写 eval/回放，非策略结果，待用户确认游戏可交互后重跑）；旧 PPO 数字仍为历史负结果。历史证据见 `docs/30-reports/S3-report.md` / `docs/30-reports/S3-failure.md` / `docs/00-status/SESSION_LOG.md`。

- **ADR-061 Stage B 重跑（2026-12-18）**：环境正常，20 局 eval 完整落盘；表面指标 `det_median=17.535s`（基线 +0.46% / 几何版 +0.11%）、总命中 97→99，`det_mean=17.3148s`、`death_rate=1.0`。同口径回放发现**威胁评分在实机恒为零**：raw obs 的 `projectiles={"items":[...]}` / `room.enemies` 与 `_point_threat()` 的 list 假设不符，1015 行原本可见弹幕风险全部丢失；因此本轮 **INVALID / INCONCLUSIVE**，不能解释为“威胁策略失败”，也不启动 Stage C。已写 ADR-062 Stage 0/A′ ✅、Stage B′ ❌ 未过门（威胁语义生效但总命中未降、det_median +15.76%<+30%）；未改生产代码 / reward / obs / C# / DLL / 训练。证据 `artifacts/adr061_threat_aware/adr061_stage_b_threat_diagnosis.json`。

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
| S2.5-P3 难度面板 | ✅ 完成（ADR-045~048，离线 + 实机显示验收通过；已提交 `20540dd`） | `artifacts/p3_smoke.json pass=true` 31/31：1.5Hz、danger near 72.3 / far 0.0 / delta 72.3、旧 payload 兼容、`overhead_pct=1.903%`；1 局确定性 eval 实机确认 policy 1–2s 出现 / danger 波动 / 无第二 TCP / 证据未覆盖。实现 `policy_probe.py` / `console/metrics.py` / `console/charts.py` / `p3_smoke.py`，面板为 1600×900 三栏 + TensorBoard 风格 2×2 卡片 + 3×3 方向盘 |
| S2.5-P4 启停 + 回放 | ✅ 完成（ADR-049，最后一个插件任务） | `artifacts/p4_smoke.json pass=true` 24/24：`--stop-file` 默认 None / 每 run 独立 flag + 30s 只杀自己 PID / additive `run_kind` 防 eval 误标 / 双根 15Hz 回放状态隔离 / 模型标签不 load；P2 10/10、P3 31/31。实现 `console/process.py`、`console/replay.py`、`p4_smoke.py` |
| S3 计划审查（Stage 9） | ✅ 完成（2026-11-24） | `artifacts/reviews/S3/`：9 Blocker / 12 Major；18 条 PROPOSE FIX 已写入 `docs/20-tasks/S3-ppo.md`（auto accept） |
| S3-A 决策频率 15Hz + dt reward + 2D 动作 | 🟡 功能完成（A/B/D ✅，C 豁免） | ADR-034；证据 `artifacts/s3_acceptance_*.json`；详情 `docs/20-tasks/S3-ppo.md` §1.5 |
| S3-B 首次 PPO 500k + 20 局评估 | ✅ 训练流程通过（性能由 S3-C 判） | ADR-035/039；`s3b_train_summary.json pass=true`；详情 `docs/20-tasks/S3-C-recovery.md` |
| S3 报告 / Demo A 收尾 | ❌ Demo A 未通过（卡门 + 门未关）；报告保留为负结果 | `docs/30-reports/S3-report.md`、`docs/30-reports/S3-failure.md`；ADR-041/042/043；NEXT 后续（S3 重训） |
| S3-C 复现 / 训练 | ❌ 暂定训练失败（卡门 + 门未关）；20 局已取消 | `docs/20-tasks/S3-C-reproduce.md`、`docs/30-reports/S3-failure.md`；5 局快评发现卡门；相邻房间门未关，模型可跑出 Arena；旧 53.5/59.9 来自随机房间 `(118,132)`，不可复现；新 `(102,11)` OOD |
| S3-C 调优 / 课程（旧结果） | ❌ 不通过（卡门/不可复现） | 旧 53.524/59.953/0.8928 作废；ADR-040/042/043；详情 `docs/30-reports/S3-failure.md` |
| S3 固定战斗房间（新方向） | ✅ 实机验收通过（ADR-050） | 3 次独立启动（PID 13460/9232/11128）base=`(263,6)` / dims=`(20,20)` / 玩家 local `(11.25,11.13)` / 3 敌 local 全一致；3 敌交战、death guard + soft reset；截图确认空房；TCP 45s smoke 1155 obs/0 重连/0 `arena_escape`；无 fallback/base_not_seeded/EnsureFailed；DLL SHA256 `8898197B…D4B5303`；汇总 `artifacts/fixed_arena_live/20261217_1145_final/acceptance_summary.json`，见 `docs/20-tasks/S3-fixed-arena.md` §8.2 + RUNBOOK §19 |
| S3 重训（固定房，ADR-051） | ✅ 阶段 0/1/2 完成 / 阶段 3 训练 ✅ + 20 局 eval ❌ 未达标（续训待决策） | escape/camping 补进评估链：C# room additive `fixed`/`escape_count`（version=2 不变）、Python info/eval 硬判据、旧 payload unavailable 不计 pass、door_camping N/A；`artifacts/s3_retrain_smoke.json` 8/8 + 回归全绿 + Debug/Release 0 错 0 警。阶段 2 ✅ 实机（12:19）：旧 DLL `8898197B…` 备份 `20261217_120818/`、Release `4f61a9e0…04efbf` 部署；PID 7288 canonical F4，只读 TCP 抓真实 raw obs `fixed=True escape_count=0 base=(263,6) dims=(20,20)`，383 obs/0 重连/0 NaN/0 fallback/3 敌交战；证据 `artifacts/fixed_arena_live/20261217_1219_phase2_verify/acceptance_summary.json`（PASS）。阶段 3 从零 100k 训练 ✅（end_step=100352，曲线健康，全程 escape=0/fallback=0/NaN=0；`train_100k_evidence.json`）；20 局 eval ❌ 未达标：环境判据全过（escape=0+additive、frozen_split、door_camping N/A、0 重连 0 NaN）、性能判据全败（smp=19.5s/det=13.7s/ratio=0.70/s3c_pass=false/death_rate=1.0），干净的能力失败非卡门假阳性；证据 `artifacts/ppo_retrain/s3_eval_20ep_100352.json` + `s3_eval_20ep_acceptance.json`。首次 eval 误关游戏中断已归档。续训到 500k 待用户决策。见 `docs/20-tasks/S3-retrain.md` |
| 启动快捷键（ADR-052） | ✅ 实现完成（离线验收 7/7） | `scripts/launch_console.bat` / `launch_train.bat` / `create_shortcuts.ps1`（含 `-Preview`）；`artifacts/launcher_smoke.json pass=true` 7/7；训练快捷键固化为从零 100k（`--timesteps 100000 --seed 20261108 --timescale 2 --record`，无 `--resume`/无 `--stop-file`）；桌面 `.lnk`（Ctrl+Alt+C / Ctrl+Alt+T）需用户本地跑 `create_shortcuts.ps1` 生成——沙箱禁 COM 无法代生成 |
| ADR-053 翻滚禁用 A/B | ❌ 阶段 0 ✅ / 阶段 A 未过门槛 | `DemoAActionWrapper(roll_enabled=...)` + additive roll info；`eval_ppo.py --no-roll`；`artifacts/roll_ablation_smoke.json pass=true` 13/13、unittest 14/14、P2/P3/P4 不回归；旧 ckpt/eval 哈希不变；A/B `smp 19.50→16.11s`、`ratio 0.8678`（禁翻滚整体更差）；证据 `artifacts/ppo_retrain/roll_ablation/s3_eval_no_roll_acceptance.json` |
| ADR-054 500k 续训 | ⛔ 用户叫停作废 | task `AJLBTc` 已 kill（运行 2m55s），无 checkpoint/eval/summary 落盘，仅留 `artifacts/ppo_retrain_500k/train_500k.log`；旧证据哈希未变；不续跑、不判通过 |
| ADR-055 真禁翻滚训 1000 局 | ❌ 阶段 1 772 局因 reward hacking 叫停 | `[9,1]` 结构无 roll + `--episodes 1000` 从零训；角落刷 dt 证据 `artifacts/ppo_no_roll_1000ep/corner_camping_diagnosis.json`；7 ckpt 保留不覆盖 |
| ADR-057 反蹲坑 reward + 重训 | ✅ 实现完成 / eval 未达门槛 | `dt × min(1,(位移/0.20)²)`；重训 1000 局 `pass=true`、`episodes_done=1000`；蹲坑消除（角落停留/冻结帧塌缩、move_factor 中位 1.0）；20 局 eval `s3c_pass=false`（smp=19.66/det=17.87/death=1.0）真实能力缺口；修复 eval 输出路径 bug；证据 `artifacts/ppo_no_roll_1000ep_anticamp/adr057_acceptance.json` |
| ADR-058 窗口净位移反踱步 | ⛔ 阶段 0 ✅ / 阶段 1 100 局后停训 | `window_movement_factor=clamp((net8/1.0)²,0.15,1.0)`；`_pos_history` + additive `net_disp_8/window_factor`；`antipace_smoke.json` 20/20；`SySixd` 已于 100/1000 局停止，ckpt/eval/log 保留；新方向见 ADR-059 |
| ADR-059 方向一致性因子 | ⛔ 阶段 0 ✅ / 阶段 1 训练 ✅ + 性能 ❌ | `coherence_8=|Σunit(disp)|/8` + `coh_factor=clamp((coh/0.6)²,0.25,1)` 乘 ADR-058 因子；additive `coherence_8/coherence_factor`；`artifacts/coherence_smoke.json pass=true` 25/25、unittest 18/18、8 smoke 全绿；`EsWdca` 从零训 1000 局 move-only ✅（0 重连/0 NaN/0 roll），新根 `artifacts/ppo_no_roll_1000ep_coherence/`；20 局正式 eval `s3_eval_final_20ep.json`：smp=21.106<45、det=21.805<30、death_rate=0.95、s3c_pass=false；因子生效但一致性未改善，见 `adr059_acceptance.json`；obs/动作空间 `[9,1]`/C#/DLL/判据未动 |

| ADR-060 墙边脱离 / 动作语义 | ⛔ Stage 0 ✅ / Stage 1 完成但未过门 | `wall_escape_smoke.json` 29/29、阈值 0.75m；Stage 1 det pinned 67.01%→32.67%、贴墙命中 42→21，但 `det_median` 仅 +0.34%、`smp` -11.98%，伤害搬入场内；预注册门 2/4 失败。证据 `artifacts/adr060_wall_escape/adr060_stage1_ab_diagnosis.json`；Stage 2/3 未授权 |
| ADR-061 威胁感知 Stage A / B | ⛔ Stage A ✅（离线）/ Stage B INVALID | Stage A 21/21、扁平回放弹幕风险 -26.29%；Stage B 20 局 eval 完整但威胁评分实机恒为零（raw obs 形状不匹配，1015 行风险丢失），表面指标总命中 97→99、`det_median=17.535s`，预注册门失败且结果无效。证据 `artifacts/adr061_threat_aware/adr061_stage_b_threat_diagnosis.json`；ADR-062 草案待批 |
| ADR-062 raw obs 形状修复 | ⛔ Stage 0 ✅ / A′ ✅ / B′ ❌ 未过结果门 | 用户已批准；`_point_threat()` 新增 `_projectile_items()` / `_enemy_items()` 归一化读取；smoke 24/24，A′ 965 步方向改变 17.82%、弹幕风险 -26.29%，与扁平行完全一致。B′ 20 局威胁语义生效（540 步见弹幕、raw 形状丢失 0/1187），`det_median=20.2065s`（+15.76% 基线 / +15.37% 几何版），但总命中 97→99、未达 +30% 结果门，`pass=false`；证据 `artifacts/adr062_threat_fix/adr062_stage_b_prime_verdict.json`。不进 Stage C、不动 reward/ent_coef |

---

## Demo A 对照表（2026-11-30）

| 策略 | 平均存活 | 相对随机 | 证据 |
|---|---:|---:|---|
| 随机 2D（15Hz） | 17.397s | 1.00× | `artifacts/s2_baseline_random.json` |
| 规则 bot | — | — | 未实现，ADR-041 偏离 |
| PPO deterministic | ❌ 53.524s（旧随机房间/卡门，不可复现） | — | `s3_eval_v2_1501789.json`（10 局，已作废） |
| PPO sampled | ❌ 59.953s（旧随机房间/卡门，不可复现） | — | 同上（10 局，已作废） |

**结论：Demo A 未通过。** 旧 PPO 数字来自随机房间 `(118,132)`，且用户确认存活方式是**卡门/奖励作弊**，不能作为 pass；`(11,84)` 的 41.8/55.4 也是 OOD 快评，同样不算。当前模型暂定为训练失败；P3/P4 插件均已完成；固定房 ✅ 实机验收通过（20×20 无门、3 敌、3 次独立启动一致、TCP 45s `arena_escape=0`）；S3 重训 100k 已完成但 20 局 eval 未达标，ADR-053 阶段 A 证“屏蔽送达 roll”更差，据此用户纠正为**真禁翻滚**（结构 `[9,1]`）并从零训 1000 局（ADR-055），实机 772 局因角落刷 dt（reward hacking）叫停；ADR-057 反蹲坑 reward 已完成：蹲坑消除但存活仍卡 ~19s、性能门槛未过（真实能力缺口），下一步待决策。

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

- **当前唯一入口**：`START_HERE.md`
- 文档导航：`docs/README.md`
- 学习计划：`D:\VS Code\ETG_selfLearning\docs\01-学习路线.md`（已移出工程）
- S1 计划：`docs/20-tasks/S1-plan.md`
- S2 任务：`docs/20-tasks/S2-obs-reward.md`
- S2.5 控制台（P4）：`docs/20-tasks/S2.5-console.md` §7
- S3 当前失败/修复：`docs/30-reports/S3-failure.md`；固定房间：`docs/20-tasks/S3-fixed-arena.md`
- S3 历史（仅追溯）：`docs/20-tasks/S3-ppo.md`、`docs/20-tasks/S3-C-recovery.md`、`docs/20-tasks/S3-C-reproduce.md`
- 工作协议：`AGENTS.md`

---

## 已知问题 / 坑

| 问题 | 影响 | 处理 |
|---|---|---|
| Arena 相邻房间门未关闭 | 模型可通过门跑到下一个房间躲避，存活时间失效 | ❌ 已确认（2026-11-30）；改为固定 runtime 空房（ADR-044、`S3-fixed-arena.md`）；封门仅 fallback；每步检查 `player.CurrentRoom` |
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
