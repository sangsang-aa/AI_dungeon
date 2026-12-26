# 文档导航

> **先看根目录 `START_HERE.md`（当前唯一入口）**；本文件只做完整目录与旧路径映射。
> [开发与实验规范](40-ops/DEVELOPMENT.md)提供任务单和验证流程。当前进度与待办见[状态看板](00-status/STATE.md)和[下一步](00-status/NEXT.md)。
> **ADR 已 175 条：先看 [ADR 索引](00-status/ADR-INDEX.md)**；`DECISIONS.md` 是完整归档，不要从头通读。最新停点 ADR-174（离线 fail）。
> 历史记录里出现的旧路径，按本文末尾的映射表查找。

---

## 1. 目录结构

```text
D:\AI_dungen\
├─ START_HERE.md             # 当前唯一入口（先看这里）
└─ docs\
   ├─ README.md              # 本文件：完整导航 + 旧路径映射
   ├─ 00-status\             # 项目状态、决策、术语、会话日志
   │  ├─ STATE.md
   │  ├─ NEXT.md
   │  ├─ ADR-INDEX.md        # 175 条 ADR 的导航（先看这个）
   │  ├─ DECISIONS.md        # 完整归档（只追加）
   │  ├─ GLOSSARY.md
   │  └─ SESSION_LOG.md
   ├─ 10-design\             # 接口、协议、游戏 API、代码地图
   │  ├─ game-api-notes.md
   │  └─ code-guide.md       # 代码指南：模块/脚本/测试/参数/证据地图
   ├─ 20-tasks\              # 阶段计划与任务单
   │  ├─ S1-plan.md
   │  ├─ S1-A-fixed-room.md
   │  ├─ S1-B-soft-reset.md
   │  ├─ S1-C-boot.md
   │  ├─ S1-C-tcp.md
   │  ├─ S1-D-env.md
   │  ├─ S2-obs-reward.md
   │  ├─ S2.5-console.md     # P3/P4 控制台
   │  ├─ S3-ppo.md           # 历史（S3-C 已作废）
   │  ├─ S3-C-recovery.md    # 历史（ADR-039/040）
   │  ├─ S3-C-reproduce.md   # 固定 seed 复现（失败）
   │  ├─ S3-fixed-arena.md   # 固定 runtime 房间（ADR-050 ✅）
   │  ├─ S3-retrain.md       # 历史：S3 重训四阶段（ADR-051）
   │  └─ S3-human-demo.md    # 真人示范采集历史（ADR-063）
   ├─ 30-reports\            # 阶段报告（历史 + 失败分析）
   │  ├─ S0-report.md
   │  ├─ S3-report.md        # 历史/负结果
   │  └─ S3-failure.md       # 当前失败分析
   ├─ 40-ops\                # 操作手册
   │  ├─ DEVELOPMENT.md      # 开发与实验规范
   │  └─ RUNBOOK.md
   └─ 50-references\         # 外部论文 PDF、理论推导与证据专档（原文归档，不改项目状态）
      └─ roll-direction-credit\  # 翻滚方向信用/旧先验/非势差塑形专题（14 篇论文 PDF + 3 篇理论 + 证据台账与哈希清单）
```

---

## 2. 按功能分类

### 00-status：现在在哪

| 文件 | 作用 | 更新方式 |
|---|---|---|
| `STATE.md` | 唯一事实来源：看板、已完成、坑 | 每次会话更新 |
| `NEXT.md` | 最多 3 个下一步任务 + 验收 | 每次会话更新 |
| `ADR-INDEX.md` | 175 条 ADR 的导航：当前停点、按阶段分组、完整目录 | 先看这个 |
| `DECISIONS.md` | 为什么这么做（完整 ADR 归档） | 只追加 |
| `GLOSSARY.md` | 项目术语 + RL 术语 | 按需追加 |
| `SESSION_LOG.md` | 每次会话记录 | 只追加 |

### 10-design：接口与设计

| 文件 | 作用 |
|---|---|
| `game-api-notes.md` | 已核实的 ETG 类/字段/方法签名 |
| `code-guide.md` | **代码指南**：目录结构、当前主线数据流、`python/etg_gym` 模块表、`scripts/` 地图、当前训练参数、测试与证据约定、高频问题索引 |

### 20-tasks：阶段计划与任务单

| 文件 | 作用 |
|---|---|
| `S1-plan.md` | S1 范围与验收 |
| `S1-A-fixed-room.md` | 固定房间 + 出生点 |
| `S1-B-soft-reset.md` | 软重置 + 死亡拦截 |
| `S1-C-boot.md` | 自动进 1-1（已延后） |
| `S1-C-tcp.md` | TCP + JSON |
| `S1-D-env.md` | Gymnasium 封装 |
| `S2-obs-reward.md` | 观测 v2 + reward |
| `S2.5-console.md` | RL 控制台 + 后台训练 |
| `S3-ppo.md` | PPO 训练（S3 历史） |
| `S3-C-recovery.md` | 历史：三层根因 + ADR-039/040；旧 pass 已作废 |
| `S3-C-reproduce.md` | 固定 seed 房间复现记录（已判定失败） |
| `S3-fixed-arena.md` | 固定 runtime 战斗房间（ADR-050 ✅ 实机验收） |
| `S3-retrain.md` | 历史任务：S3 重训四阶段（ADR-051；阶段 0/1/2 ✅，阶段 3 训练 ✅ + 20 局 eval ❌ 未达标） |
| `S3-human-demo.md` | 真人示范与早期模仿学习流程（ADR-063） |

### 30-reports：阶段报告

| 文件 | 作用 |
|---|---|
| `S0-report.md` | S0 五个实验的结论与证据 |
| `S3-report.md` | S3 / Demo A 报告（已降级为负结果/历史记录） |
| `S3-failure.md` | S3-C 失败报告：卡门 + 门未关导致逃逸，修复方向与验收 |
| [known-issues.md](30-reports/known-issues.md) | 历史问题、移动与翻滚的排查经验、尚未解决的限制 |
| [adr135-move-roll.md](30-reports/adr135-move-roll.md) | 动作、回执、奖励检测、冻结采样与轨迹诊断 |
| [adr135-landing.md](30-reports/adr135-landing.md) | 9×68 观测、八向评分、实测与复核 |
| [adr151-observation-audit.md](30-reports/adr151-observation-audit.md) | 9×71 观测与历史数据复盘 |
| [adr152-projectile-probe.md](30-reports/adr152-projectile-probe.md) | 逐弹速度、起滚威胁与实际穿弹 |
| [adr153-velocity.md](30-reports/adr153-velocity.md) | 可选逐弹速度版本、实机验证与空滚冲突 |
| [adr154-walk.md](30-reports/adr154-walk.md) | 步行边界、墙边代价与贴墙扣分，23 局双版本离线复验 |
| [adr155-tail.md](30-reports/adr155-tail.md) | 26 局翻滚保护、末段弹幕、途中撞敌与落地窗口核查 |
| [adr156-window.md](30-reports/adr156-window.md) | 可选完整翻滚观测、逐弹复验及旧穿弹标签反例 |
| [adr157-timing.md](30-reports/adr157-timing.md) | 决策、起滚与回执时刻的威胁差异，空滚扣罚和潜力分归属 |
| [adr158-potential.md](30-reports/adr158-potential.md) | 即时发放、取消和有效后结算潜力分对起滚优势的影响 |
| [adr159-exploration.md](30-reports/adr159-exploration.md) | 方向惯性、弹幕输入与联合动作计数探索的离线对照 |
| [adr160-split.md](30-reports/adr160-split.md) | 可逆分解、翻滚方向独立初始化与确定性行为风险 |
| [adr161-residual.md](30-reports/adr161-residual.md) | 零初始化翻滚修正头、探索分布与训练概率复核 |
| [adr162-idle.md](30-reports/adr162-idle.md) | 空滚免罚、扣罚上限与跨滚退款的优势归属 |
| [adr163-direction.md](30-reports/adr163-direction.md) | 独立翻滚方向采样、路径敌距与观测版本复验 |
| [adr164-loop.md](30-reports/adr164-loop.md) | 整局方向 PPO、拒局与恢复、确定性翻滚上限 |
| [adr165-gate.md](30-reports/adr165-gate.md) | 独立翻滚门控、方向排序上限与无威胁起滚风险 |
| [adr171-split.md](30-reports/adr171-split.md) | 双红实机 PPO 时机与方向对照、冻结评估及梯度归因 |
| [adr172-models.md](30-reports/adr172-models.md) | 模型分类、逐文件清单、步行与翻滚权重来源和分支依赖 |
| [adr173-direction.md](30-reports/adr173-direction.md) | 独立八向与继承方向的双红实机对照、最新清单与同帧分析 |
| [adr170-weight.md](30-reports/adr170-weight.md) | 方向权重与修正位置、前段相交权重及撞敌风险 |
| [adr169-margin.md](30-reports/adr169-margin.md) | 逐局方向分差、成功和接触动作的跨画面检查 |
| [adr168-prior.md](30-reports/adr168-prior.md) | 旧翻滚方向偏好消融、八向排名与步行概率门槛 |
| [adr166-frozen.md](30-reports/adr166-frozen.md) | 双红实机冻结验证、方向探索覆盖与受伤案例 |
| [adr167-pilot.md](30-reports/adr167-pilot.md) | 双红小批 PPO 三组实机对照、关闭探索评估与成功动作排名 |

### 40-ops：操作手册

| 文件 | 作用 |
|---|---|
| [DEVELOPMENT.md](40-ops/DEVELOPMENT.md) | 任务单、开发验证、证据、故障处理与交接 |
| [RUNBOOK.md](40-ops/RUNBOOK.md) | 构建、部署、日志、训练、排障 |

### 50-references：论文、理论与外部证据专档

| 目录 | 内容 |
|---|---|
| [50-references/README.md](50-references/README.md) | 文献与参考档案功能层索引、PDF/证据归档约定 |
| [roll-direction-credit/](50-references/roll-direction-credit/README.md) | 2026-12-26 专题归档：14 篇论文 PDF 与精读卡片（含 PBRS、SIL、COMA、Go-Explore、Primacy Bias、VDN-PPO 等）、3 篇理论笔记（含 ADR-174 草案实现核查提醒）、E1–E13 本地实证台账 + 15 份原样快照 + 全量 SHA-256 清单 |

---

## 3. 推荐阅读顺序

**新会话 / 换人：**

1. `START_HERE.md`（根目录，当前唯一路径）
2. `AGENTS.md`（工作协议）
3. `docs/00-status/STATE.md`
4. `docs/00-status/NEXT.md`
5. `docs/00-status/ADR-INDEX.md`（先看当前停点与分组）
6. `docs/00-status/DECISIONS.md`（按索引查具体 ADR，不必通读）
7. `docs/00-status/GLOSSARY.md`

**查游戏 API：** `docs/10-design/game-api-notes.md`

**当前任务**请先读 [下一步](00-status/NEXT.md) 和 [翻滚接口验收标准](30-reports/adr135-move-roll.md)。

**跑命令：** `docs/40-ops/RUNBOOK.md`

**看历史：** `docs/00-status/SESSION_LOG.md`、`docs/30-reports/S0-report.md`、`docs/30-reports/S3-report.md`、`docs/30-reports/S3-failure.md`

---

## 4. 旧路径映射（2026-11-20 之前）

| 旧路径 | 新路径 |
|---|---|
| `docs/STATE.md` | `docs/00-status/STATE.md` |
| `docs/NEXT.md` | `docs/00-status/NEXT.md` |
| `docs/DECISIONS.md` | `docs/00-status/DECISIONS.md` |
| `docs/GLOSSARY.md` | `docs/00-status/GLOSSARY.md` |
| `docs/SESSION_LOG.md` | `docs/00-status/SESSION_LOG.md` |
| `docs/game-api-notes.md` | `docs/10-design/game-api-notes.md` |
| `docs/s1-plan.md` | `docs/20-tasks/S1-plan.md` |
| `docs/tasks/*` | `docs/20-tasks/*` |
| `docs/s0-report.md` | `docs/30-reports/S0-report.md` |
| `docs/RUNBOOK.md` | `docs/40-ops/RUNBOOK.md` |
| `docs/learning-plan.md` | `D:\VS Code\ETG_selfLearning\docs\01-学习路线.md`（已移出工程） |

---

## 5. 命名约定

| 前缀 | 含义 |
|---|---|
| `S0` | 可行性验证 |
| `S1` | 通信与环境封装 |
| `S2` | 观测与奖励 |
| `S2.5` | PPO 之前的控制台与后台训练 |
| `S3` | PPO 训练 |
| `Sx-A/B/C` | 同一阶段内的子任务 |
| `Sx-report` | 阶段报告（只读历史） |
| `Sx-plan` | 阶段计划与验收 |

---

## 6. 维护规则

1. **状态类**（`STATE` / `NEXT`）每次会话更新。
2. **决策类**（`DECISIONS`）只追加，不改历史。
3. **日志类**（`SESSION_LOG`）只追加。
4. **任务单**完成一个更新一个；过时的加“已延后/已替代”。
5. **报告**不改，除非发现事实错误并注明日期。
6. 新文档先确定“属于哪个功能层”，不要直接丢在 `docs/` 根目录。
