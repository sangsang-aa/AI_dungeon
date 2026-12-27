# 文档目录

[项目入口](../START_HERE.md)　·　[当前状态](00-status/STATE.md)　·　[下一项任务](00-status/NEXT.md)

| 用途 | 位置 |
|---|---|
| 查已确认的主线、分支原决议与未完成项 | [ADR-200 多帧预测与共享 PPO](10-design/branch-framework.md) |
| 查当前策略输入、计划新增字段和验收顺序 | [观测与回执框架](10-design/code-guide.md#观测与回执框架) |
| 查某个问题的结论 | [决策索引](00-status/ADR-INDEX.md) · [决策原文](00-status/DECISIONS.md) · [术语](00-status/GLOSSARY.md) |
| 找实现 | [代码地图](10-design/code-guide.md) · [游戏 API 笔记](10-design/game-api-notes.md) |
| 找验收设计 | [任务单目录](20-tasks/) · [固定房](20-tasks/S3-fixed-arena.md) · [控制台](20-tasks/S2.5-console.md) · [课程设计](20-tasks/adr177-curriculum.md) |
| 复盘结果 | [报告目录](30-reports/) · [已知问题](30-reports/known-issues.md) · [模型清单](30-reports/adr172-models.md) |
| 复现实验 | [开发与实验规范](40-ops/DEVELOPMENT.md) · [命令与排障](40-ops/RUNBOOK.md) |
| 查来源 | [会话日志](00-status/SESSION_LOG.md) · [外部资料](50-references/README.md) |

## 查历史

按编号搜索，例如 `adr176` 对应任务单和报告，`ADR-176` 对应决策与日志。旧 S0–S3 文档记录当时的接口、运行参数和验收，不决定现行任务。决策与会话日志只追加，原始报告保留路径。

<details>
<summary>旧路径对照与整理前的看板</summary>

| 旧路径 | 现位置 |
|---|---|
| docs 下的 STATE、NEXT、DECISIONS、GLOSSARY、SESSION_LOG | [00-status/](00-status/) |
| game-api-notes.md | [游戏接口](10-design/game-api-notes.md) |
| s1-plan.md、tasks/ | [S1 计划](20-tasks/S1-plan.md) 与 [20-tasks/](20-tasks/) |
| s0-report.md | [可行性报告](30-reports/S0-report.md) |
| RUNBOOK.md | [操作手册](40-ops/RUNBOOK.md) |

在仓库根目录用 `git show 6d8fe32:docs/00-status/STATE.md` 可只读查看 ADR-175 时的完整看板。将路径换成 `docs/00-status/NEXT.md`、`START_HERE.md` 或 `docs/README.md` 可查同期原页。此后的实验见对应任务单和报告。

</details>
