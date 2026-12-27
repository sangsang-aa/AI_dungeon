# 固定房生存训练

**项目主线是让 AI 像人一样观察局面、预判动作后果，由共享 PPO 学习取舍。** Demo A 用固定房的多种课程训练和验证停、走、滚。60 秒自由生存是迁移考核，另看失血、后续操作空间和类人节奏。

| 想知道什么 | 从这里开始 |
|---|---|
| 先读已确认的主线与分支原决议 | [ADR-200 多帧预测、共享 PPO 与统一课程](docs/10-design/branch-framework.md) |
| 做到哪里，证据在哪 | [当前状态](docs/00-status/STATE.md) |
| 当前 PPO 能看到什么，计划补什么 | [观测与回执框架](docs/10-design/code-guide.md#观测与回执框架) |
| 接下来做什么，何时停下 | [下一项任务](docs/00-status/NEXT.md) |
| 相同问题以前查过吗 | [决策索引](docs/00-status/ADR-INDEX.md) · [已知问题](docs/30-reports/known-issues.md) |
| 如何开发、验收与复算 | [开发规范](docs/40-ops/DEVELOPMENT.md) · [操作手册](docs/40-ops/RUNBOOK.md) |
| 找代码、历史报告和旧路径 | [文档目录](docs/README.md) |

接手时按 [AGENTS.md](AGENTS.md) 执行。只用房间软重置，禁止 QuickRestart。历史命令、计划和旧存档均不能作为当前操作依据。
