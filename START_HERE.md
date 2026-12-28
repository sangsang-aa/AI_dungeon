# 生存与闯关训练

**项目主线是让 AI 像人一样观察局面、预判动作后果，由共享 PPO 学习取舍。** Demo A（固定房 20×20，只靠移动和翻滚存活 60 秒）已于 2026-12-28 收口。当前为 Demo B：在游戏原生房间里先迁移生存能力，再加入射击与互动，目标是在实际游戏里闯关。

| 想知道什么 | 从这里开始 |
|---|---|
| 先读已确认的主线与分支原决议 | [ADR-200 多帧预测、共享 PPO 与统一课程](docs/10-design/branch-framework.md) |
| 做到哪里，证据在哪 | [当前状态](docs/00-status/STATE.md) |
| 当前 PPO 能看到什么，计划补什么 | [观测与回执框架](docs/10-design/code-guide.md#观测与回执框架) |
| 游戏引擎底层物理、碰撞层、墙体碰撞框怎么读 | [游戏底层引擎与碰撞机制笔记](docs/10-design/engine-physics-notes.md) |
| 接下来做什么，何时停下 | [下一项任务](docs/00-status/NEXT.md) |
| Demo B 怎样从固定房走向真实房间 | [ADR-221 任务单](docs/20-tasks/adr221-real-rooms.md) · [范围变更](docs/00-status/DECISIONS.md#adr-222-demo-a-收口进入-demo-b) |
| 相同问题以前查过吗 | [决策索引](docs/00-status/ADR-INDEX.md) · [已知问题](docs/30-reports/known-issues.md) |
| 如何开发、验收与复算 | [开发规范](docs/40-ops/DEVELOPMENT.md) · [操作手册](docs/40-ops/RUNBOOK.md) |
| 找历史报告、早期决策和论文 | [历史存档与取回方式](docs/README.md#历史存档) |

接手时按 [AGENTS.md](AGENTS.md) 执行。只用房间软重置，禁止 QuickRestart。历史命令、计划和旧存档均不能作为当前操作依据。
