# START HERE — 当前唯一路径

> 更新时间 2026-12-26。**当前主线：ADR-175 分层动作模块重构（方案与阶段 0 已批准确认），阶段 1（move 模块）按 ADR-176 预注册推进；ADR-174 离线验证 fail 已归档。先看 [ADR 索引](docs/00-status/ADR-INDEX.md)，不要从 ADR-001 逐条读。** 另见[问题记录](docs/30-reports/known-issues.md)和[代码地图](docs/10-design/code-guide.md)。
> 本文件只做导航，不存状态。状态以 `docs/00-status/STATE.md` + `docs/00-status/NEXT.md` + `docs/00-status/ADR-INDEX.md` + `DECISIONS.md` 为准。下方 12/24 阶段链是历史；最新状态看 `STATE/NEXT/ADR-INDEX`。

---

## 1. 现在在哪

```text
P3 ✅ 完成（ADR-045~048）
  -> P4 ✅ 完成（ADR-049，最后一个插件任务）
  -> 固定 runtime 战斗房间（✅ 实机验收通过，ADR-050）
  -> S3 重训（ADR-051：阶段 0/1/2 ✅ / 阶段 3 训练 ✅ + 20 局 eval ❌ 未达标）
  -> 启动快捷键（ADR-052：✅ 已实现，桌面图标待用户本地生成）
  -> ADR-053~059：真禁翻滚 [9,1] / 反蹲坑 reward / 窗口净位移 / 方向一致性因子；1000 局重训完成，20 局 det=21.805s，性能 ❌
  -> ADR-060 Stage 0 ✅ / Stage 1 ❌ 未过门（几何脱离减少贴墙，但伤害搬入场内）
  -> ADR-061 Stage A ✅ / Stage B INVALID / INCONCLUSIVE（威胁评分实机恒为零，raw obs 形状不匹配）
  -> ADR-062 Stage 0/A′ ✅ / Stage B′ ❌ 未过结果门（威胁语义生效，总命中 97→99、det_median +15.76% < +30%）
  -> ADR-063 human demonstration 路线（绕圈只作下界；先收 human teleop -> BC -> DAgger -> PPO）
  -> ADR-064 阶段 0：离线 ✅（9/9 + unittest 18/18）/ 实机 ❌ INVALID（焦点互斥 + TCP 输入覆盖 + 黑屏，两局全零动作作废）
  -> ADR-065~066 C# 侧采集真人输入 ✅（3 轮共 15 局）+ gate 修正
  -> ADR-067~069 BC 三轮 ❌（9.857 / 12.723 / 11.264s）
  -> ADR-070 人工混合接管 DAgger：诊断 BC 速度照抄捷径（清零 vx/vy/speed 93.9%→31.8%）
  -> ADR-071 规则/启发式 bot ✅ 20/20 局 60s（bot_pass=true）
  -> ADR-072 蒸馏 ❌ 12.162s → ADR-073 离线 DAgger ❌ 14.384s
  -> ADR-074 规则 bot 交付，早期学习实验归档
  -> ADR-134 多帧 PPO 完成 512 局训练，固定房间正式验收通过
  -> ADR-135 原三敌环境学习移动与翻滚；2026-12-24 更正：拟加入红色霰弹枪敌怪（BulletShotgunMan）提高翻滚探索与使用率
```

关键事实：

- P3 离线验收：`artifacts/p3_smoke.json` → `pass=true`，31/31，`overhead_pct=1.903%`。
- P3 实机显示验收：1 局确定性 eval；policy 1–2 秒出现；`artifacts/p3_live_panel.png`。
- P4 离线验收：`artifacts/p4_smoke.json` → `pass=true`，24/24；P2 10/10、P3 31/31 不回归。
- S3-C 当前判定：❌ 失败（卡门 + 门未关；旧 53.5/59.9 作废）。
- 固定房（ADR-050）：✅ **实机验收通过**（2026-12-17 11:45）——3 次独立启动（PID 13460/9232/11128）base/dims/玩家/3 敌 local 全一致，截图 + TCP 45s smoke（1155 obs/0 重连/0 `arena_escape`）通过，无 fallback；DLL SHA256 `8898197B…D4B5303`。证据 `artifacts/fixed_arena_live/20261217_1145_final/acceptance_summary.json`。C# Debug/Release 0 错 0 警。
- S3 重训（ADR-051）：✅ 阶段 0/1/2 全完成；阶段 3 从零 100k 训练 ✅（end_step=100352、曲线健康、escape=0/fallback=0/NaN=0，`artifacts/ppo_retrain/train_100k_evidence.json`），20 局 eval ❌ **未达标**（环境判据全过、性能判据全败：smp=19.5s/det=13.7s/ratio=0.70/s3c_pass=false/death_rate=1.0，干净的能力失败非卡门假阳性；`artifacts/ppo_retrain/s3_eval_20ep_acceptance.json`），续训到 500k 待用户决策。发现 escape/camping 从未进 Python 评估链，已补 C# additive `fixed`/`escape_count` + Python eval 硬判据；`artifacts/s3_retrain_smoke.json` 8/8、回归全绿、Debug/Release 0 错 0 警。阶段 2 实机 PASS（12:19，PID 7288）：只读 TCP 抓真实 raw obs 含 `fixed=True escape_count=0 base=(263,6) dims=(20,20)`，383 obs/0 重连/0 NaN/0 fallback；证据 `artifacts/fixed_arena_live/20261217_1219_phase2_verify/acceptance_summary.json`。方案见 `docs/20-tasks/S3-retrain.md` + RUNBOOK §21。
- 启动快捷键（ADR-052）：✅ 已实现，`scripts/launch_console.bat`（Ctrl+Alt+C）/ `launch_train.bat`（Ctrl+Alt+T，固化从零 100k）/ `create_shortcuts.ps1`，`artifacts/launcher_smoke.json` 7/7。桌面 `.lnk` 需用户本地跑 `powershell -File .\scripts\create_shortcuts.ps1` 生成（沙箱禁 COM）。见 RUNBOOK §20。
- [ADR-134 仅移动基线](docs/30-reports/adr134-512.md)已存档于 `986fb77`。确定性 50 局无伤，原分布采样 50 局满时。真人动作一致性下降，尚未验证其他敌群。
- 当前任务、实机验证进度与阻塞点见[状态看板](docs/00-status/STATE.md)和[下一步](docs/00-status/NEXT.md)。

---

## 2. 按顺序读（唯一路径）

1. `AGENTS.md` — 工作协议，执行步骤见[开发与实验规范](docs/40-ops/DEVELOPMENT.md)
2. `docs/00-status/STATE.md` — 现在在哪
3. `docs/00-status/NEXT.md` — 下一步做什么
4. `docs/00-status/ADR-INDEX.md` + `docs/00-status/GLOSSARY.md` — 先看 ADR 导航和术语；ADR 原文在 `DECISIONS.md`
5. 当前任务文档：
   - 当前停点：`docs/00-status/NEXT.md`（ADR-175 阶段 0 已确认，阶段 1 走 ADR-176）
   - 最近实验：`docs/30-reports/adr135-move-roll.md`、`adr134-512.md`
   - S3 重训（历史）：`docs/20-tasks/S3-retrain.md`（ADR-051 四阶段 + 验收）
   - 固定房：`docs/20-tasks/S3-fixed-arena.md`；实机验收步骤 `docs/40-ops/RUNBOOK.md` §19
   - P4（已完成）：`docs/20-tasks/S2.5-console.md` §7
6. 证据：
   - P3：`artifacts/p3_smoke.json`、`artifacts/p3_live_panel.png`、`artifacts/p3_cards_render.png`
   - P4：`artifacts/p4_smoke.json`
   - S3 失败：`docs/30-reports/S3-failure.md`
7. 操作命令：`docs/40-ops/RUNBOOK.md`（P3 见 §17；P4 见 §18；固定房实机验收见 §19）
8. 历史：`docs/00-status/SESSION_LOG.md`、`docs/30-reports/S3-report.md`

---

## 3. 按问题查

| 我想知道 | 看哪里 |
|---|---|
| **如何写验收、跑实验、复算和交接** | [开发与实验规范](docs/40-ops/DEVELOPMENT.md)（含任务单模板与真实故障案例） |
| **代码在哪、每个文件干什么** | [代码指南](docs/10-design/code-guide.md)（模块/脚本/测试/当前参数/高频问题索引） |
| 现在做到哪了 | `docs/00-status/STATE.md` |
| 下一个任务是什么 | [下一步](docs/00-status/NEXT.md) · [恢复移动与翻滚](docs/30-reports/adr135-move-roll.md) |
| human demo 怎么做 | `docs/20-tasks/S3-human-demo.md`；ADR-063 |
| S3 重训做了什么、四阶段与验收 | `docs/20-tasks/S3-retrain.md`；ADR-051；`artifacts/s3_retrain_smoke.json` |
| 怎么一键开控制台/训练、快捷键 | RUNBOOK §20；ADR-052；`scripts/launch_console.bat` / `launch_train.bat` / `create_shortcuts.ps1`；`artifacts/launcher_smoke.json` |
| 固定房做了什么、怎么实机验收 | `docs/20-tasks/S3-fixed-arena.md`；ADR-044/050；`docs/40-ops/RUNBOOK.md` §19 |
| P4 做了什么、怎么验收 | `docs/20-tasks/S2.5-console.md` §7；ADR-049；`artifacts/p4_smoke.json` |
| P3 做了什么、怎么验收 | `docs/20-tasks/S2.5-console.md` §6；`artifacts/p3_smoke.json` |
| P3 / P4 / 固定房的 ADR | `docs/00-status/DECISIONS.md` ADR-045~048 / ADR-049 / ADR-044+050 |
| 为什么 S3 不算通过 | `docs/30-reports/S3-failure.md` |
| 旧 S3 结果/历史 | `docs/20-tasks/S3-ppo.md`、`docs/20-tasks/S3-C-recovery.md`、`docs/20-tasks/S3-C-reproduce.md`、`docs/30-reports/S3-report.md` |
| 固定空房怎么做 | `docs/20-tasks/S3-fixed-arena.md` |
| 怎么跑命令 | `docs/40-ops/RUNBOOK.md` |
| 术语 | `docs/00-status/GLOSSARY.md` |

---

## 4. 证据路径（固定）

| 内容 | 路径 |
|---|---|
| ADR-134 仅移动 PPO | [汇总](docs/30-reports/adr134-512.json) · 本机 `artifacts/adr134_live/train512.zip` |
| P3 离线验收 | `artifacts/p3_smoke.json` |
| P3 实机面板 | `artifacts/p3_live_panel.png` |
| P3 卡片渲染 | `artifacts/p3_cards_render.png` |
| P4 离线验收 | `artifacts/p4_smoke.json` |
| 固定房部署备份（回滚用） | `artifacts/deploy_backup/20261217_113010/`（修复前 `45C0300E…`）、`20261217_084534/`（固定房首版 `10F550EA…`）、`20261217_084104/`（固定房之前旧 DLL `72867B96…`） |
| S3 重训阶段 1 离线验收 | `artifacts/s3_retrain_smoke.json`（8/8 `pass=true`）；回归 `_regr_p2_smoke.json` / `_regr_p3_smoke.json` / `_regr_p4_smoke.json` |
| S3 重训阶段 2 实机验收 | `artifacts/fixed_arena_live/20261217_1219_phase2_verify/acceptance_summary.json`（verdict=PASS，真实 raw obs `fixed=True escape_count=0`）；部署备份 `artifacts/deploy_backup/20261217_120818/`（旧 `8898197B…`），当前 Release `4f61a9e0…04efbf` |
| S3 重训阶段 3 训练 | `artifacts/ppo_retrain/train_100k_evidence.json`（从零 100k，end_step=100352，曲线健康、escape=0/NaN=0）+ `train_100k.log`；ckpt `50176`/`100352` 在 `artifacts/ppo_retrain/` |
| S3 重训阶段 3 20 局 eval | `artifacts/ppo_retrain/s3_eval_20ep_100352.json` + `s3_eval_20ep_acceptance.json`（❌ 未达标：环境判据全过、性能判据全败）；首次误关游戏中断归档 `eval_20ep_interrupted_20261217_1336/` |
| ADR-062 B′ 20 局 eval / verdict | `artifacts/adr062_threat_fix/s3_eval_20ep.json` + `adr062_stage_b_prime_verdict.json`（❌ 未过门：威胁语义生效，总命中 97→99、`det_median` +15.76% < +30%） |
| 启动快捷键离线验收 | `artifacts/launcher_smoke.json`（7/7 `pass=true`）；桌面图标待用户本地生成 |
| 固定房实机验收日志/截图 | 最终验收汇总 `artifacts/fixed_arena_live/20261217_1145_final/acceptance_summary.json`；3 次独立启动日志分别归档 `artifacts/fixed_arena_live/20261217_113350/`、`20261217_1140_tcp_smoke/`、`20261217_1145_final/`；步骤见 RUNBOOK §19 |
| P2 控制台回归 | `artifacts/p2_console_smoke.json` |
| S3-C 旧 20 局（作废） | `artifacts/ppo/s3_eval_v2_1501789.json` |
| S3 固定 seed 5 局（作废） | `artifacts/ppo_fixedseed/s3_eval_fixedseed_5ep.json` |
| 游戏日志 | `<游戏>\BepInEx\LogOutput.log` |

---

## 5. 文档分工（为什么看起来分散）

| 文件 | 只负责 |
|---|---|
| `STATE.md` | 当前状态、看板、已知坑 |
| `NEXT.md` | 最多 3 个下一步任务 + 验收 |
| `DECISIONS.md` | 为什么这么做（ADR） |
| `SESSION_LOG.md` | 只追加的会话历史 |
| `20-tasks/` | 每个任务/阶段的方案与验收 |
| `30-reports/` | 阶段报告与失败分析 |
| `40-ops/DEVELOPMENT.md` | 开发流程、验收、证据和交接 |
| `40-ops/RUNBOOK.md` | 命令与复现 |
| `artifacts/` | 证据文件，不是文档 |

> 不要在每个文件里重复完整状态；只更新 `STATE` / `NEXT` / `DECISIONS` / `SESSION_LOG`，其余文档链接过去。

---

## 6. 当前不要做

- ❌ 不要把旧 S3 的 53.5/59.9 当通过；固定房不是旧卡门房。
- ❌ 不要在 human baseline / BC 方案未批准前启动 BC/PPO 训练或 20 局正式 eval。
- ❌ 不要在 ADR-062 B′ 未过门的情况下自动进入 Stage C；Stage C 必须单独批准并冻结。
- ❌ 不要调 reward 权重 / `ent_coef` 重跑 1000 局，也不要覆盖 ADR-060/061/062 旧证据。
- ❌ 不要把绕圈当 BC 专家/训练范式；绕圈只作 worst-case lower bound。
- ❌ 不要把一次 human 手操直接当完整 BC 数据集；先做可行性/参考，建议 5–10 局。
- ❌ 不要把 move-only 与 move+roll 数据混在一起；先定 action 空间，human 数据必须与训练同语义。
- ❌ 不要改 C# / DLL / 固定房 / 60s 截断 / 判据；不要运行时换角色、`QuickRestart` 重置、写存档。
