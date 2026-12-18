# 文档导航

> **先看根目录 `START_HERE.md`（当前唯一入口）**；本文件只做完整目录与旧路径映射。
> 2026-12-18 更新：按**功能**分层；P3/P4、固定房（ADR-050）、S3 重训 100k（ADR-051）与启动快捷键（ADR-052）均为历史完成项；ADR-062 B′ 部分改善但 `pass=false`；ADR-063 确定 human demonstration 方向；**ADR-064 阶段 0 离线 ✅ / 实机 ❌ INVALID**（焦点互斥 + TCP 强制输入覆盖 + 黑屏复现，两局全零动作作废）；**ADR-065「C# 侧采集真人输入」已批准并完成阶段 0 离线（13/13）**，DLL 已编译待部署、待实机 Stage 1/2。Stage C 冻结。详见 `docs/20-tasks/S3-human-demo.md`、`STATE.md` / `NEXT.md` / `DECISIONS.md` ADR-055~065；RUNBOOK §28~32 已同步。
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
   │  ├─ DECISIONS.md
   │  ├─ GLOSSARY.md
   │  └─ SESSION_LOG.md
   ├─ 10-design\             # 接口、协议、游戏 API
   │  └─ game-api-notes.md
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
   │  └─ S3-human-demo.md    # 当前路线：human teleop/BC/DAgger（ADR-063）
   ├─ 30-reports\            # 阶段报告（历史 + 失败分析）
   │  ├─ S0-report.md
   │  ├─ S3-report.md        # 历史/负结果
   │  └─ S3-failure.md       # 当前失败分析
   └─ 40-ops\                # 操作手册
      └─ RUNBOOK.md
```

---

## 2. 按功能分类

### 00-status：现在在哪

| 文件 | 作用 | 更新方式 |
|---|---|---|
| `STATE.md` | 唯一事实来源：看板、已完成、坑 | 每次会话更新 |
| `NEXT.md` | 最多 3 个下一步任务 + 验收 | 每次会话更新 |
| `DECISIONS.md` | 为什么这么做（ADR） | 只追加 |
| `GLOSSARY.md` | 项目术语 + RL 术语 | 按需追加 |
| `SESSION_LOG.md` | 每次会话记录 | 只追加 |

### 10-design：接口与设计

| 文件 | 作用 |
|---|---|
| `game-api-notes.md` | 已核实的 ETG 类/字段/方法签名 |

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
| `S3-human-demo.md` | **当前路线**：human teleop → BC → DAgger → PPO（ADR-063） |

### 30-reports：阶段报告

| 文件 | 作用 |
|---|---|
| `S0-report.md` | S0 五个实验的结论与证据 |
| `S3-report.md` | S3 / Demo A 报告（已降级为负结果/历史记录） |
| `S3-failure.md` | S3-C 失败报告：卡门 + 门未关导致逃逸，修复方向与验收 |

### 40-ops：操作手册

| 文件 | 作用 |
|---|---|
| `RUNBOOK.md` | 构建、部署、日志、训练、排障 |

---

## 3. 推荐阅读顺序

**新会话 / 换人：**

1. `START_HERE.md`（根目录，当前唯一路径）
2. `AGENTS.md`（工作协议）
3. `docs/00-status/STATE.md`
4. `docs/00-status/NEXT.md`
5. `docs/00-status/DECISIONS.md`（最近 10 条）
6. `docs/00-status/GLOSSARY.md`

**查游戏 API：** `docs/10-design/game-api-notes.md`

**做当前任务：** 先看 `docs/00-status/NEXT.md`（当前路线：ADR-063 human demonstration；Stage C 冻结）；human teleop/BC/DAgger 方案见 `docs/20-tasks/S3-human-demo.md`；ADR-062 B′ 负结果见 `artifacts/adr062_threat_fix/adr062_stage_b_prime_verdict.json`；历史回顾：S3 重训 `docs/20-tasks/S3-retrain.md`（ADR-051）、固定房 `docs/20-tasks/S3-fixed-arena.md`（ADR-050）+ RUNBOOK §19、P4 `docs/20-tasks/S2.5-console.md` §7、P3 `artifacts/p3_smoke.json`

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
