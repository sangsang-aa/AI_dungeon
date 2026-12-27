# 决策索引

[当前状态](STATE.md) · [待办](NEXT.md) · [决策原文](DECISIONS.md) · [会话日志](SESSION_LOG.md)

先按问题查证据。需要原始约束时，在决策原文中搜索对应标题，如 `## ADR-177`。表中状态指当次决策，后续修订以新记录为准。

| 问题 | 直接阅读 |
|---|---|
| 现行框架是什么，为什么 ADR-176 有两种说法 | [ADR-200 多帧预测与共享 PPO](../10-design/branch-framework.md) · [原决议与编号对照](../10-design/branch-framework.md#原决议与编号对照) |
| 当前模型看到什么，哪些数据只用于复盘 | [ADR-199 观测与回执框架](../10-design/code-guide.md#观测与回执框架) |
| 移动和翻滚还剩哪些问题 | [ADR-198 完美性收口清单](../20-tasks/adr198-polish.md) |
| 怎样判断该不该重新做实验 | [重查条件](../20-tasks/adr177-curriculum.md#开工前先查这张表) · [历史故障](../30-reports/known-issues.md) |
| 固定房与控制台怎么验收 | [固定房](../20-tasks/S3-fixed-arena.md) · [P4](../20-tasks/S2.5-console.md) |
| 为什么旧生存成绩作废 | [卡门与逃房](https://github.com/sangsang-aa/AI_dungeon/blob/6901133a0557a7c73aebfd0fb01a89148ae5538d/docs/30-reports/S3-failure.md) |
| 停步、观测、示范是否可信 | [时序审计](https://github.com/sangsang-aa/AI_dungeon/blob/6901133a0557a7c73aebfd0fb01a89148ae5538d/docs/30-reports/fixed-room-audit-20261221.md) · [ADR-126 停步报告](https://github.com/sangsang-aa/AI_dungeon/blob/6901133a0557a7c73aebfd0fb01a89148ae5538d/docs/30-reports/adr126-stop-context.md) · [双红回放](../30-reports/adr176-action-audit.md) |
| 哪份模型可以复用 | [模型谱系](https://github.com/sangsang-aa/AI_dungeon/blob/6901133a0557a7c73aebfd0fb01a89148ae5538d/docs/30-reports/adr172-models.md) · [资产清单](../20-tasks/refactor-stage0-inventory.md) |
| 翻滚方向试过什么 | [方向实机对照](https://github.com/sangsang-aa/AI_dungeon/blob/6901133a0557a7c73aebfd0fb01a89148ae5538d/docs/30-reports/adr173-direction.md) · [离线停点](../30-reports/known-issues.md) |
| 一个固定房怎样考不同任务 | [课程与判分](../20-tasks/adr177-curriculum.md) |

## 当前分支的决定

[清理前完整索引](https://github.com/sangsang-aa/AI_dungeon/blob/6901133a0557a7c73aebfd0fb01a89148ae5538d/docs/00-status/ADR-INDEX.md) · [归档和取回方法](../README.md#历史存档) · [ADR-001 至 174 原文](https://github.com/sangsang-aa/AI_dungeon/blob/6901133a0557a7c73aebfd0fb01a89148ae5538d/docs/00-status/DECISIONS.md)

| 编号 | 决策标题 |
|---|---|
| ADR-175 | [分层动作模块原方案](https://github.com/sangsang-aa/AI_dungeon/blob/6901133a0557a7c73aebfd0fb01a89148ae5538d/docs/20-tasks/refactor-action-modules.md) · [阶段 0 四项确认](../20-tasks/refactor-stage0-inventory.md) |
| ADR-176 | [双红回放动作机会审计](../20-tasks/adr176-action-audit.md) · [结果](../30-reports/adr176-action-audit.md)，原定独立技能训练暂缓 |
| ADR-177 | 固定房任务与考核接口（离线验证完成） |
| ADR-178 | [固定弹幕墙接口核查](../20-tasks/adr177-curriculum.md#adr-178-固定弹幕墙接口核查) |
| ADR-179 | [空房单弹实测与双红恢复](../20-tasks/adr177-curriculum.md#adr-179-单弹设施) |
| ADR-180 | [连续排、短排和留缝排的离线对照](../20-tasks/adr177-curriculum.md#adr-180-一道移动弹幕的离线对照) |
| ADR-181 | [整排生成、逐弹观测与断开清理](../20-tasks/adr177-curriculum.md#adr-181-整排生成和清理) |
| ADR-182 | [同起终点直走、等后走与定向滚实机对照](../20-tasks/adr177-curriculum.md#adr-182-同起终点走滚对照) |
| ADR-183 | [离线验证课程观测与判分](../20-tasks/adr177-curriculum.md#adr-183-离线验证课程观测与判分) |
| ADR-184 | [模拟 PPO 与冻结实机穿弹验收](../20-tasks/adr177-curriculum.md#adr-184-穿弹课程-ppo) |
| ADR-185 | [冻结策略的变速、留缝和停步成本复验](../20-tasks/adr177-curriculum.md#adr-185-冻结策略迁移检查) |
| ADR-186 | [实际位移与停步成本对照](../20-tasks/adr177-curriculum.md#adr-186-停步成本单因素对照) |
| ADR-187 | [速度与空隙观测](../20-tasks/adr177-curriculum.md#adr-187-速度与空隙观测) |
| ADR-188 | [混合布局训练与实机验收](../20-tasks/adr177-curriculum.md#adr-188-混合布局训练) |
| ADR-189 | [双红生存、压力与动作复查](../20-tasks/adr177-curriculum.md#adr-189-双红生存迁移) |
| ADR-190 | [随机出生、三红对照与整局训练](../20-tasks/adr177-curriculum.md#adr-190-随机红霰压力对照与训练) |
| ADR-191 | [三红叠加定时弹排](../20-tasks/adr177-curriculum.md#adr-191-三红与整排陷阱共存) |
| ADR-192 | [近敌行为与四向弹排](../20-tasks/adr177-curriculum.md#adr-192-近敌行为与四向弹排) |
| ADR-193 | [敌人攻击观测与开火前摇](../20-tasks/adr177-curriculum.md#红霰开火线索实测) |
| ADR-194 | [攻击观测与停步复算](../20-tasks/adr177-curriculum.md#攻击观测与停步复算) |
| ADR-195 | [三种初始化离线对照](../20-tasks/adr177-curriculum.md#adr-195-三种初始化离线对照) |
| ADR-196 | [攻击观测四向 PPO](../20-tasks/adr177-curriculum.md#adr-196-攻击观测四向-ppo) |
| ADR-197 | [三种敌人与四向陷阱泛化](../20-tasks/adr177-curriculum.md#adr-197-三种敌人与四向陷阱泛化) |
| ADR-198 | [移动与翻滚阶段收口和遗留问题](../20-tasks/adr198-polish.md) |
| ADR-199 | [逐敌直接观测与受伤来源回执](../10-design/code-guide.md#观测与回执框架) |
| ADR-200 | [确认多帧预测、共享 PPO 和统一训练场，修正 ADR-175 训练顺序](../10-design/branch-framework.md) |
