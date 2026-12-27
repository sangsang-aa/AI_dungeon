# 当前状态

2026-12-27 · [待办与验收](NEXT.md) · [决策索引](ADR-INDEX.md)

**[ADR-200 主线已确认](../10-design/branch-framework.md)。工程按职责分层，多帧预测提供动作后果，共享 PPO 学习取舍，同一固定房切换考核。** BC 可作冷启动对照，独立技能训练和规则蒸馏暂缓。[ADR-199 逐敌感知与回执](../10-design/code-guide.md#观测与回执框架)是近期任务，尚未实现。

固定房走滚验收已收口。冻结 [update32](../../artifacts/frozen/adr196-update32/update32.pt) 四组实测共 33/33 局满时，8 局无伤。已有联合评分，统一多帧预测、完整跨课程共享及类人行为验证仍待完成。正式基线 ADR-189，最近部署插件 ADR-197。上次实测结束已恢复满血双红并断开暂停，本轮只整理文档，清理前快照已从远端拉回逐文件验证。

上轮断开后曾出现[窗口无响应](../../artifacts/adr182_routes/live04/post_check.log)。12 月 27 日只读检查时 Windows 显示已恢复响应，复发原因未知。

| 证据 | 结论与边界 |
|---|---|
| [ADR-198 近敌预警](../20-tasks/adr198-near.md) · [逐段](../../artifacts/adr198_near/check02/warnings.json) | 同源双近与当前枪线各覆盖 6/8 次停步受伤，漏例不同。7 次预测通过却失血的步行中，6 次此前 0.4 秒无近前摇，原因未知。 |
| [ADR-198 落地接续](../20-tasks/adr198-stop.md#落地后续动作复核结果) · [逐例](../../artifacts/adr198_follow/check02/summary.json) | 12 个未执行替代方向均未找到续停或直走解。另一组 9 次实测连滚都穿过陷阱弹，第二次落地后 0.2 秒仍完整无伤无接触的有 8 对。 |
| [ADR-198 三项联合复核](../20-tasks/adr198-stop.md#三项联合复核结果) · [逐滚](../../artifacts/adr198_joint/check02/rolls.json) | 187 次起滚，10 次关联失血。4 次有其他滚向通过原双判，但 12 个替代滚向均预测落地续停会遇弹。近敌落点 9 次，漏报 3、误报 10。 |
| [ADR-198 停步对照](../20-tasks/adr198-stop.md) · [配对](../../artifacts/adr198_stop/check02/summary.json) | 8 次停步受伤，7 次可配对。前摇出现前后 17 个动作两个时点的身体间距均未变，距受伤还有 272–284 ms。312 拍近前摇停步清除前摇位后首选均未变。 |
| [ADR-198 首项离线复盘](../20-tasks/adr198-injury-replay.md#七实测结果与证据归档2026-12-27) · [报告](../../artifacts/adr198_injury_review/review_20261227_173122/report.md) | 非蓝霰 27 次/13.5 心。锁定 8、所选动作预测安全却受伤 15、全路径判危险 2、有替代 2。致伤源未知 10。直接及回溯可定位预测替代共 6/27。 |
| [ADR-197 冻结实测](../20-tasks/adr177-curriculum.md#蓝霰混合阵容实测) · [报告](../../artifacts/adr197_mixed/run01/report.json) | 蓝霰每局有发弹，四边均有陷阱。混合组穿过 44 排，其中 40 排无伤落地。总失血比同权重三红多 2.5 心。 |
| [ADR-196 结果](../20-tasks/adr177-curriculum.md#四向-ppo-训练完成与归因) · [近敌](../../artifacts/adr196_ppo/run01/near128.json) · [完整复算](../../artifacts/adr196_ppo/run01/audit32.json) | 32 批独立复算通过。105168 步无躲避加分，敌人中心 2 格内占时 2.26%，覆盖 40.21% 受伤。近前摇枪口 402 次决策去除枪械分支后最大分动作全相同。 |

[本分支前期成绩与证据](https://github.com/sangsang-aa/AI_dungeon/blob/6901133a0557a7c73aebfd0fb01a89148ae5538d/docs/00-status/STATE.md) · [历史存档](../README.md#历史存档)

## 保留的边界

- [资产清单](../20-tasks/refactor-stage0-inventory.md)继续有效。暂停规则蒸馏和独立技能训练，保留旧模型与历史证据。
- 原双红配置、正式权重、奖励和 60 秒判据保持不变。蓝色霰弹枪敌人已在 ADR-197 验收，保留为测试数据，不参与训练、选参或挑选权重。
- [旧随机房卡门结果](https://github.com/sangsang-aa/AI_dungeon/blob/6901133a0557a7c73aebfd0fb01a89148ae5538d/docs/30-reports/S3-failure.md)作废。本机 artifacts 证据不随 Git 分发，换机需另取。

[ADR-196 阶段封存](../20-tasks/adr177-curriculum.md#adr-196-阶段封存)已完成，后续泛化只读封存候选。
