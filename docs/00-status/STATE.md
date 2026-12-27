# 当前状态

2026-12-27 · [待办与验收](NEXT.md) · [决策索引](ADR-INDEX.md)

**[ADR-200 主线已确认](../10-design/branch-framework.md)。工程按职责分层，多帧预测提供动作后果，共享 PPO 学习取舍，同一固定房切换考核。** BC 可作冷启动对照，独立技能训练和规则蒸馏暂缓。[ADR-199 逐敌感知与回执](../10-design/code-guide.md#观测与回执框架)是近期任务，尚未实现。

固定房走滚验收已收口。冻结 [update32](../../artifacts/frozen/adr196-update32/update32.pt) 四组实测共 33/33 局满时，8 局无伤。已有联合评分，统一多帧预测、完整跨课程共享及类人行为验证仍待完成。正式基线 ADR-189，最近部署插件 ADR-197。上次实测结束已恢复满血双红并断开暂停，本轮只改文档。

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
| [ADR-195 对照](../20-tasks/adr177-curriculum.md#三种初始化的实测回放结果) · [逐局与逐种子](../../artifacts/adr195_init/results.json) | 13 局 9518 次自由决策。分数减半时近枪口原选停组非停概率 0.59% → 9.37%，无伤窗口停步 97.68% → 85.14%。最大分动作不变。 |
| [ADR-194 结果](../20-tasks/adr177-curriculum.md#攻击观测与停步复算) · [逐拍报告](../../artifacts/adr194_obs/audit.json) | 2427 次初始输出一致。枪口不足 2 格且有前摇时 48 次中 45 次选停。唯一受伤前的 4 次停步概率均超过 99.98%。 |
| [ADR-193 结果](../20-tasks/adr177-curriculum.md#红霰开火线索实测) · [逐波审计](../../artifacts/adr193_attack/run01/attack/aim.json) · [受伤前四拍](../../artifacts/adr193_attack/run01/attack/case.png) | 前摇窗口内 147 波有自由决策。唯一掉血前距枪口 0.51 格，距敌人中心 2.24 格，连续四拍选停。尚未证明加入策略后能减少伤害。 |
| [ADR-192 四向实测](../20-tasks/adr177-curriculum.md#四向实机结果) · [单局时长](../20-tasks/adr177-curriculum.md#60-秒是否足够) | 51 排中 40 排有保护穿弹，27 排无伤落地。首次 C 前后半局分别 6、7 段。维持 60 秒，未开新训练。 |
| [ADR-192 近敌与四向](../20-tasks/adr177-curriculum.md#距离复盘与离线结果) · [距离统计](../../artifacts/adr192_sides/check02.json) | 普通三红距离不足 2 格占时 2.8%，覆盖 10/13 次受伤。上方组 8 次进入 1.5 格内都在翻滚中。四向构建和 33 项相关测试通过。 |
| [ADR-191 实测](../20-tasks/adr177-curriculum.md#三红弹排实测结果) · [逐局审计](../../artifacts/adr191_trap/run01/trap/audit.json) · [落地](../../artifacts/adr191_trap/run01/trap/landings.json) | 48 排发射、12 排跳过。首次 C 段 3 → 10。仅移除陷阱弹即恢复步行解的 7 段中，6 次当拍起滚并无伤穿排。 |
| [ADR-190 对照和训练](../20-tasks/adr177-curriculum.md#三红实测结果) · [候选](../../artifacts/adr190_red/run01/train/update04.pt) · [实机](../../artifacts/adr190_red/run01/after/audit.json) | 86 个完整局，含 16 局实机 PPO。训练后 3 段首次 C 都选滚，无一次无伤穿弹。 |
| [ADR-189 双红迁移](../20-tasks/adr177-curriculum.md#adr-189-双红生存迁移) · [模型](../../artifacts/adr189_survival/train02/best.pt) · [实机](../../artifacts/adr189_survival/live02/report.json) · [轨迹图](../../artifacts/adr189_survival/live02/routes.png) | 单步代理 PPO 第 90 次更新。实机 2,461 步，305 个原地危险时点均有至少 4 个可走方向。旧 9 段首次 C 帧有 8 次选滚，7 次预测安全，含训练帧。 |
| [ADR-188 混合课程](../20-tasks/adr177-curriculum.md#adr-188-混合布局训练) · [模型](../../artifacts/adr188_mixed/train01/best.pt) · [实机](../../artifacts/adr188_mixed/live01/report.json) | 第 160 次更新，实机整排 10/10 单滚无伤，空场 3/3 步行。模拟可走缺口起滚 72/200，原为 192/200。 |
| [ADR-186 停步成本](../../artifacts/adr186_cost/check01/report.json) · [ADR-187 输入](../../artifacts/adr187_row/check80/report.json) | 修正停步成本后学会等待。单独补弹速与间距后，可走缺口仍全部起滚。 |
| [ADR-185 迁移检查](../20-tasks/adr177-curriculum.md#adr-185-冻结策略迁移检查) · [报告](../../artifacts/adr185_transfer/check02/report.json) | 456 个离线组合，连续排 182/216 可确认无伤，34 个保护时间不确定。旧版停步多扣 0.70/秒。 |
| [ADR-184 穿弹课程 PPO](../20-tasks/adr177-curriculum.md#adr-184-穿弹课程-ppo) · [模型](../../artifacts/adr184_ppo/train02/best.pt) · [实机报告](../../artifacts/adr184_ppo/live02/report.json) | train02 第 80 次更新，空房课程专用。旧 matched 0/10，实际保护接触 10/10。 |
| [ADR-183 课程观测](../20-tasks/adr177-curriculum.md#adr-183-离线验证课程观测与判分) · [报告](../../artifacts/adr183_course_obs/check02/report.json) | 214 帧，205 个决策时点。排除缺落地和首帧零速。空房与留缝步行为合成对照。 |
| [ADR-182 实机对照](../20-tasks/adr177-curriculum.md#adr-182-同起终点走滚对照) · [同距对照图](../../artifacts/adr182_routes/live04/pair.png) | 9 次有效，6 次步行各扣 0.5。3 次滚均匹配威胁弹并满血落地。一次落地后在圈内换向 10 次，耗时受脚本影响。 |
| [ADR-181 整排设施](../20-tasks/adr177-curriculum.md#adr-181-整排生成和清理) · [实机回执](../../artifacts/adr181_wall/live01/report.json) | 当时 DLL `8E382A63…87D8`。两排各 27 颗，前约 0.73 游戏秒横向最小覆盖余量 0.09375 格。软重置、断开均无残弹，单弹和双红恢复。 |
| [ADR-180 布局对照](../20-tasks/adr177-curriculum.md#adr-180-一道移动弹幕的离线对照) · [六条路线](../../artifacts/adr180_wall/check04/compare.html) | 27 颗连续排的步行无伤 0/1,512，定向滚 216/216。短排和留缝排均有步行解。需实测边缘覆盖、时机与落地。 |
| [ADR-179 单弹](../20-tasks/adr177-curriculum.md#adr-179-单弹设施) · [实机回执摘要](../../artifacts/adr179_single_shot/check02/report.json) | DLL `984FE3BA…F05B`。两轮站立均扣 0.5，翻滚匹配穿弹且落地满血，重置无残弹。仅显式课程模式支持该来源，旧环境仍拒绝空敌群。 |
| [ADR-177 任务表与判分](../20-tasks/adr177-curriculum.md) · [输出](../../artifacts/adr177_curriculum/check02/report.json) | 8 项专项测试通过。旧双红 24 局每局 30 秒，均不足以判定 60 秒生存。只验证判分逻辑。 |
| [ADR-176 双红复盘](../30-reports/adr176-action-audit.md) · [停步案例](../../artifacts/adr176_action_audit/audit03/cases.html) | 181 段危险中 9 段出现所测步行路线均危险且有翻滚退路的预测。碰敌漏报 8/13，不能把预测当成强制动作标签。 |
| [ADR-173 方向实验](../30-reports/adr173-direction.md) · [ADR-174 停点](../30-reports/known-issues.md) | 关闭探索后 8 局无有效穿弹，4 局确定性零起滚。离线方向修正未过门，保留负结果。 |
| [ADR-134 步行基线](../30-reports/adr134-512.md) · [权重谱系](../30-reports/adr172-models.md) | 三普通敌固定房确定性 50/50 无伤满时。未证明双红、翻滚或跨阵容能力。 |

## 保留的边界

- [资产清单](../20-tasks/refactor-stage0-inventory.md)继续有效。暂停规则蒸馏和独立技能训练，保留旧模型与历史证据。
- 原双红配置、正式权重、奖励和 60 秒判据保持不变。蓝色霰弹枪敌人已在 ADR-197 验收，保留为测试数据，不参与训练、选参或挑选权重。
- [旧随机房卡门结果](../30-reports/S3-failure.md)作废。本机 artifacts 证据不随 Git 分发，换机需另取。

[ADR-196 阶段封存](../20-tasks/adr177-curriculum.md#adr-196-阶段封存)已完成，后续泛化只读封存候选。
