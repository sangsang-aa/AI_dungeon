# 会话日志

[清理前完整会话记录](https://github.com/sangsang-aa/AI_dungeon/blob/6901133a0557a7c73aebfd0fb01a89148ae5538d/docs/00-status/SESSION_LOG.md) · [归档和取回方法](../README.md#历史存档)

本地从动作模块分支建立时续记，后续只追加。

## 2026-12-26 ADR-175 重构方案（只写文档）

- **用户问题**：神经网络纵深/泛化受限、每加新东西都要 BC，担心新环境无法起效；要求先写重构方案。
- **新增** `docs/20-tasks/refactor-action-modules.md` 与 ADR-175：从固定房单策略重构为分层基础动作模块；保留 C# 固定房/roll 接口/env/规则 bot；旧失败 PPO、ADR-146~174 只作负结果；学习文档留在工程外。
- **路线**：move 模块（规则 bot 已有基线）→ move+roll expert → BC → DAgger → PPO 残差 → 课程/多房间泛化；不再从零端到端 PPO 冲 60s，不再继续 ADR-174 调参。
- **同步**：`NEXT.md` 加入 ADR-175 待批准方案；`STATE.md` 加重构方案说明；`ADR-INDEX.md` 加 ADR-175（176 条）；`ADR-INDEX` 目录仍保留完整列表。
- **边界**：只写文档；未改代码、未训练/评估、未改 C#/DLL。

## 2026-12-26 ADR-175 已批准（只记录）

- 用户回复“批准”批准 ADR-175 重构方案与 `docs/20-tasks/refactor-action-modules.md`。
- 状态更新：ADR-175 已批准；任务文档状态改为已批准；NEXT/STATE/ADR-INDEX 同步。
- 下一任务：阶段 0 资产清单/迁移方案（待执行）；仍不改代码、不训练、不评估。

## 2026-12-26 重构阶段 0：资产清单与迁移方案（只读）

- 用户批准后新增 `docs/20-tasks/refactor-stage0-inventory.md`。
- 分类：保留 C# 固定房/roll 接口/env/obs/telemetry/规则 bot/核心脚本；归档旧失败 PPO、ADR-146~174 脚本与权重、旧 53.5/59.9 作废；保留学习文档 `D:\VS Code\ETG_selfLearning` 原位。
- 写入旧结果可用性矩阵、学习文档缺口（BC/DAgger、课程/域随机化、分层技能、OOD、VLM/LLM 高层）、建议目录（skills/data/training/evaluation）。
- 未移动/删除任何文件，未改代码，未训练/评估。
- 待用户确认阶段 0 的 4 个问题后进入阶段 1。

## 2026-12-26 ADR-175 阶段 0 确认与新分支

- 用户要求“按照最新方案，开新分支”：基于 demoA 收口提交 `502726b` 新建并切换到 `codex/adr175-action-modules`（原 `codex/adr135-move-roll` 不动），未提交的 ADR-175 方案/阶段 0 文档原样带到新分支工作区。
- 用户对阶段 0 四个确认问题及“顺手提交 ADR-175 文档、按阶段 1 写代码和验收标准”统一回复“都批准”。四问决议（含 Q3 的“机器审计 + 用户最终确认专家标签”双层规则与 `adr064_human_demo` 作废排除）写入 `refactor-stage0-inventory.md` §7。
- 同步修正 ADR-175 状态不一致文字（`DECISIONS.md` 标题与状态行、`ADR-INDEX.md`、`refactor-action-modules.md`、`START_HERE.md`、`STATE.md`、`NEXT.md`）。本次提交仅包含 ADR-175 方案与阶段 0 文档收口；阶段 1 代码与训练另走 ADR-176 预注册。

## 2026-12-26 ADR-176 动作机会审计

用户批准调整重构顺序。先写离线验收，新增 scripts/adr176_action_audit.py、同名 HTML 模板与 7 项单测。24 局 10,005 步观测复算逐值一致。181 段连续危险中有 9 段出现步行候选均有风险而翻滚仍有退路的画面，确定性仅 2 段且来自同一局。13 次实测碰敌漏报 8 次。首次运行因首回执假设中断，按每局重置回执修正。audit02 与 audit03 共同统计一致。见[ADR-176 动作机会审计](../30-reports/adr176-action-audit.md)及 artifacts/adr176_action_audit/audit03/。仅讨论掩体、交互、射击和版本迁移。未连游戏、训练、改生产代码、权重或奖励。

## 2026-12-26 ADR-177 固定房多任务考核

用户同意课程路线并希望学习如何避免重复排查。[ADR-177 统一训练场](../20-tasks/adr177-curriculum.md)。完成任务设计与离线判分原型。8 项专项测试通过，原双红 24 局共 10,005 步、失血 20，全部按 60 秒要求判证据不完整。未接入训练、游戏或陷阱。check01 初验后补充出生点不得在圈内，check02 与初验报告 SHA-256 一致。ADR-176、177 联合 15 项测试通过。分支 codex/adr175-action-modules 保留原未提交 ADR-176 工作。本轮未部署、未实机、未训练、未提交。下一步只验一种设施。独立学习区 day17 提供 5,511 帧的精简 CSV 和分组复算练习，四种模式均跑通，个人笔记留给本人。

## 2026-12-26 项目文档整理

精简入口、看板、待办和目录，历史看板可从 6d8fe32 查看。决策索引按阶段折叠，修复 ADR-040 编号，单列 ADR-126 报告。代码地图标出旧版范围。未移动实验文件，原决策、日志与证据路径保留。

## 2026-12-26 ADR-178 固定弹幕墙接口核查

[静态证据与验收](../20-tasks/adr177-curriculum.md#adr-178-固定弹幕墙接口核查)已写入原任务单。核对本机游戏普通陷阱弹、插件与 Python 接口，确认观测和空房条件尚缺。已停止在接入前。未改游戏、模型、奖励或启动实机。分支 codex/adr175-action-modules，保留未提交的 ADR-176/177。

## 2026-12-26 ADR-179 空房单弹

分支 codex/adr175-action-modules，基于 6d8fe32，保留前序未提交改动。获准正常关游戏、部署并重启。[两轮结果](../20-tasks/adr177-curriculum.md#adr-179-单弹设施)均通过。Release 0 警告、0 错误，[部署哈希](../../artifacts/adr179_single_shot/deploy01/after.json)一致，配置未变。双红恢复，断连后插件暂停。未训练、未改奖励、未提交。

首轮全量回归中旧实验因 DLL 哈希不符报错。保留旧 DLL 供离线校验后又发现 ipc.py 影响历史检查点，故恢复原文件并将新协议移入 course_ipc.py。独立客户端复测、[55 项相关测试](../../artifacts/adr179_single_shot/check02/protocol.log)和两份回执重放通过，另用内存副本模拟的 [15 项异常](../../artifacts/adr179_single_shot/check02/negative_replay.json)全部拒绝。按[手册](../40-ops/RUNBOOK.md#adr-179-单弹复验)让旧实验读取部署前的 DLL 后，[全量离线测试 575 项通过](../../artifacts/adr179_single_shot/check01/tests_final.log)。下步见 [NEXT](NEXT.md)。

## 2026-12-26 ADR-180 移动弹幕离线对照

[脚本](../../scripts/adr180_wall.py)复用两轮单弹证据、ADR-135 曲线与 ADR-177 判分。[36 组布局、5,508 条路线](../20-tasks/adr177-curriculum.md#adr-180-一道移动弹幕的离线对照)筛出连续排候选。check03 与 check04 的摘要、逐路线记录和交互页逐字节一致。[66 项相关测试](../../artifacts/adr180_wall/check04/tests.log)通过，含新增 11 项。未连接游戏、部署、训练或提交。下一步只验多弹设施。

## 2026-12-26 ADR-181 整排设施

分支 codex/adr175-action-modules，基于 6d8fe32。新增独立整排协议、逐弹核对、跨连接清理记录和两段回放。Release 构建零警告零错误，两组 C# 测试通过。旧实验按[手册](../40-ops/RUNBOOK.md#adr-179-单弹复验)在进程内读取历史 DLL，[全量 592 项通过](../../artifacts/adr181_wall/check01/full.log)。

用户批准正常关闭、备份、部署、重启与设施实测。[部署哈希](../../artifacts/adr181_wall/deploy01/after.json)与构建一致，配置未改。进入测试前原阵容触发死亡保护，首个重置仍无敌，等状态解除后再重置。采集期间死亡计数维持 6。[两排实测与旧模式恢复通过](../20-tasks/adr177-curriculum.md#adr-181-整排生成和清理)，重放一致。[最终日志](../../artifacts/adr181_wall/live01/final.log)确认双红恢复后插件暂停、无残弹。未训练、未改奖励、未提交。下步见 [NEXT](NEXT.md)。

## 2026-12-26 ADR-182 走滚实机对照

分支 codex/adr175-action-modules，基于 6d8fe32。用户批准 9 次对照，并允许补测缺少落地的一次翻滚。[结果与边界](../20-tasks/adr177-curriculum.md#adr-182-同起终点走滚对照)已写入课程任务单。没有重启、部署、训练、改动权重或提交。

- live01 的校验误认为起滚快照会持续发送。改为仅在起滚回执核对，其后跟踪 roll.id，保留前两次步行，排除缺落地的翻滚。live02 在停稳末帧整排离场，复核原始记录后按离场边界重放通过。
- live03 低帧率时发射后一帧 27 颗刚体速度均为零，未执行走滚。保留[失败回执](../../artifacts/adr182_routes/live03/wire.jsonl)，聚焦并等游戏恢复至约 180 帧/秒，用户同意继续。live04 接续最后 4 次，没有放宽速度检查。
- 4 段共 247 条指令、268 张回执。重放和[独立统计](../../artifacts/adr182_routes/live04/audit.json)一致。[79 项相关测试](../../artifacts/adr182_routes/setup04/protocol.log)和[全量 599 项离线测试](../../artifacts/adr182_routes/setup04/full.log)通过。seq 343 双红满血无弹，[断开后插件暂停](../../artifacts/adr182_routes/live04/complete.log)。下步见 [NEXT](NEXT.md)。
- 收尾时发现主窗口无响应。最后一条性能记录在本地 23:17:08，23:31 至 23:33 两次采样 CPU 累计时间相同，8765 仅监听。两次聚焦均超时，[复查记录](../../artifacts/adr182_routes/live04/post_check.log)未能确认原因。保留进程，未重连或强制结束，已保存的 9 次对照可离线复算。

## 2026-12-27 ADR-183 课程观测离线复算

分支 codex/adr175-action-modules，基于 6d8fe32。[任务与结果](../20-tasks/adr177-curriculum.md#adr-183-离线验证课程观测与判分)覆盖 ADR-182 四段和旧双红回放。check01 初验，check02 增加实例连续性及同输入对照。40 项相关测试通过。未连接游戏、训练、改正式奖励或权重。只读检查时游戏进程 16696 已恢复响应。下步见 [NEXT](NEXT.md)。

两次 frames.jsonl 的 SHA256 一致，均为 `A7384BDB3FE0C46C6BE28C01F17373A42BEEA74C2B5AB36FB9D671E21B1E2535`。[恢复后日志](../../artifacts/adr183_course_obs/check02/recovery.log)显示帧号继续增加，插件保持暂停，训练关闭，无残弹。

## 2026-12-27 ADR-184 穿弹 PPO 训练完成

codex/adr175-action-modules 基于 6d8fe32。用户要求训练至完成。两版模拟 PPO，选 train02/best.pt。首次实机 3 局无伤后发射零速中断，完整保留。冻结重测连续排 10/10 和空场 3/3，[模型和证据](../20-tasks/adr177-curriculum.md#adr-184-穿弹课程-ppo)。重放一致，最大相邻回执 87 ms。seq 657 恢复双红，断开后[插件暂停](../../artifacts/adr184_ppo/live02/plugin.log)。未改正式权重和游戏插件。下一步见 [NEXT](NEXT.md)。

## 2026-12-27 ADR-185 冻结迁移复验

codex/adr175-action-modules 基于 6d8fe32。原实机记录 10+3 重放通过。两轮离线检查的 cases.json 哈希相同，check02 增加直走配对和零位移成本核查。49 项相关测试通过。[结果](../20-tasks/adr177-curriculum.md#adr-185-冻结策略迁移检查)与[后续顺序](NEXT.md)已记录。未接游戏、改训练器、更新权重或提交。

## 2026-12-27 ADR-186 至 ADR-189 混合课程与双红实测

codex/adr175-action-modules 基于 6d8fe32。修正停步路程费、增加弹速和左右距离，再做两种子[混合课程](../20-tasks/adr177-curriculum.md#adr-188-混合布局训练)。选 train01 第 160 次，固定弹排 10/10 一滚无伤、空场 3/3 零滚。新旧两批课程均重放一致。

[双红单步代理训练](../20-tasks/adr177-curriculum.md#adr-189-双红生存迁移)保留首版高起滚结果，选 train02 第 90 次。首次验收第 2 局回执间隔 222 ms 中断，保留 live01。完整重测 live02 关闭探索，3/3 满血满时零滚，复算所有命令一致，seq 4671 恢复双红后断开暂停。未重启游戏、改 DLL 或替换正式权重。

用户提出压力不足。重放 71 段危险均有步行退路，[轨迹对照](../../artifacts/adr189_survival/live02/routes.png)支持按当前局面调整，旧样本不能证明高压实机穿弹。58 项相关测试通过，按手册为旧实验加载原 DLL，[全量离线测试 625 项通过](../../artifacts/adr189_survival/live02/full.log)。下一步见 [NEXT](NEXT.md)。

## 2026-12-27 ADR-190 随机红霰与 ADR-191 弹排准备

codex/adr175-action-modules 基于 6d8fe32。经授权正常重启并部署随机布局插件，12 点轮换与恢复通过。双红 339 ms 的中断样本单独保存，先跑三红再补足双红。共验收 [86 局](../20-tasks/adr177-curriculum.md#三红实测结果)。16 局 PPO 的 4 次更新复算一致，冻结验收 10/10 满时，无伤穿弹增加但总失血上升，保留原基线。seq 71735 双红恢复，满血 3、残弹 0，插件断开暂停。

另加 [red_trap](../20-tasks/adr177-curriculum.md#adr-191-三红与整排陷阱共存) 独立重置选项。插件离线构建与 C# 独立测试通过，Python 全量 637 项通过。没有启用陷阱实测、改奖励、引入蓝霰或提交。额外重启待确认，见 [NEXT](NEXT.md)。

## 2026-12-27 ADR-191 实机对照与恢复

codex/adr175-action-modules，基于 6d8fe32，沿用前序未提交工作区。获准正常退出、[备份](../../artifacts/adr191_trap/deploy01/before.json)、部署、Steam 重启，用户进入固定房。首次同帧登记校验中断，保留失败前缀，修正 red_trap.py、adr190_red.py 的生成帧检查，补充 adr190_timing.py、adr190_audit.py 的去排对照和落地复算及专项测试。按 [RUNBOOK](../40-ops/RUNBOOK.md#adr-191-三红弹排复验) 实录并离线重放 trap 和 probe，复算两组 audit 与 timing，旧 after 结果一致。[16 项相关测试](../../artifacts/adr191_trap/run01/regression_final.log)通过，修正后未重跑全量。git diff --check 通过。

[实测](../20-tasks/adr177-curriculum.md#三红弹排实测结果)共 10 局，9 局满时，第 10 局死亡保留。48 排全部清理。进程 11552 已恢复默认双红，seq 8280 满血零弹，断开暂停。未启动 PPO、未更换正式模型、未提交。下次从 [NEXT](NEXT.md) 离线复盘。

## 2026-12-27 ADR-192 近敌与四向离线版

codex/adr175-action-modules 基于 6d8fe32，延续前序未提交工作区。新增 adr192_distance.py 复算 20 局。普通三红近 2 格占时 2.8%，覆盖 10/13 次受伤。扩展 ProjectileCourse、TcpServer、Plugin、red_layout、red_trap、adr190 采集与复算，更新测试和手册。[报告与证据](../20-tasks/adr177-curriculum.md#距离复盘与离线结果)列出近敌、旧轨迹回归和四向离线结果。33 项相关测试及 C# 独立测试通过，未跑全量。未部署、训练或提交。游戏仍为 ADR-191 默认双红暂停，下一步见 [NEXT](NEXT.md)。

## 2026-12-27 ADR-192 四向实测完成

codex/adr175-action-modules，基于 6d8fe32。旧版进程退出后备份部署 F56C022C…4566，用户启动游戏。首次 reset 超时未收到观察，保留 00/0，恢复后原布局重试。按手册验收四向 10 局及 7 次 probe，[实测与时长分析](../20-tasks/adr177-curriculum.md#四向实机结果)已归档。增加 adr192_horizon.py 和覆盖检查测试，34 项相关测试通过，未跑全量。进程 29828，seq 8048 满血默认双红，断开暂停。未修改 60 秒、未训练、未提交。下一步见 [NEXT](NEXT.md)。

## 2026-12-27 ADR-193 红霰攻击观测完成

codex/adr175-action-modules 基于 6d8fe32。用户允许备份、部署、三局冻结验证及恢复双红，自行启动游戏。部署前窗口、进程和监听均已消失，无需再发关闭指令。备份在 artifacts/adr193_attack/deploy01，部署 C9958ADD…6129。扩展 Plugin、TcpServer、red_layout、adr190_red，新增 attack_probe、adr193_legacy、adr193_attack 和测试，更新任务单、手册、看板和 API 笔记。[结果与边界](../20-tasks/adr177-curriculum.md#红霰开火线索实测)含唯一失血的逐拍图。3 局均一次通过，7 次重置通过，进程 2548，seq 2471 默认双红满血无弹，断开暂停。未训练、未改奖励、未提交。

C# 测试最初因测试顺序错误失败，修正后[通过](../../artifacts/adr193_attack/csharp_final.log)，[构建](../../artifacts/adr193_attack/build.log)零警告。[30 项相关测试](../../artifacts/adr193_attack/targeted.log)、三局及普通 probe 离线复放通过。默认[全量测试](../../artifacts/adr193_attack/suite.log)运行 647 项，1 失败、12 错误，均涉及 ADR-166/167/171/173/174 固定的旧 DLL 哈希。五组用例单独指定匹配的原版归档后 [24 项通过](../../artifacts/adr193_attack/historical.log)。未放宽校验，未替换在线 DLL。下一步见 [NEXT](NEXT.md)。

## 2026-12-27 ADR-194 攻击观测离线复算

codex/adr175-action-modules，基于 6d8fe32，保留既有未提交改动。新增 attack_obs.py、adr194_obs.py 和测试。三局旧策略复放 2427 次自由决策一致。近枪口且前摇的 48 次决策有 45 次选停，唯一掉血前四拍新观测能分辨前摇，停步对数概率梯度很小。[结果与局限](../20-tasks/adr177-curriculum.md#攻击观测与停步复算)及[复验命令](../40-ops/RUNBOOK.md#adr-194-攻击观测离线复验)已归档。最初 report.json 为初查，最终 audit.json 包含梯度和概率，二次复算一致。37 项相关测试通过，未重跑全量。未连接游戏、训练、部署或提交。下一步见 [NEXT](NEXT.md)。

## 2026-12-27 ADR-195 三种初始化离线对照完成

codex/adr175-action-modules，基于 6d8fe32。新增 scripts/adr195_init.py 和 tests/test_adr195_init.py，更新手册、任务单和状态文档。普通三红 3 局、四向 10 局，9518 次自由决策，961 拍锁定。完整、三档缩放、8 个重置种子的逐局结果均复现。首轮 audit.json 为不含缩放边界的初查，最终 [results.json](../../artifacts/adr195_init/results.json) 含边界和逐种子结果，[二次复算](../../artifacts/adr195_init/check02.log)一致。[43 项相关测试](../../artifacts/adr195_init/related.log)通过，未重跑全量。未连接游戏、训练、改权重、部署或提交。[对照结论](../20-tasks/adr177-curriculum.md#三种初始化的实测回放结果)与 [NEXT](NEXT.md) 已更新。

## 2026-12-27 ADR-196 四向 PPO 和冻结验收完成

codex/adr175-action-modules，基于 6d8fe32，延续未提交工作区。用户要求直接训练并询问近敌与躲避奖励。复用当前插件，加入 AttackPPO、四向与枪械联合校验、日程和存档重载、奖励近敌与同帧复算。[46 项测试](../../artifacts/adr196_ppo/tests.log)通过，未重跑历史全量。[实机日志](../../artifacts/adr196_ppo/live.log)含一次冻结评估时钟隔离和恢复，重载时再次打印已验收批次，不重复更新。训练 128 局、32 批，末批冻结验收 23 局，全部满时。模型和优化器复算一致，105168 步无躲避加分。[证据与局限](../20-tasks/adr177-curriculum.md#四向-ppo-训练完成与归因)已归档。最后 seq 128872 默认双红断开暂停，未提交，正式模型不变。

## 2026-12-27 封存 ADR-196

用户确认阶段收口并提交。冻结候选、报告、清单和配置摘要在 [本地封存目录](../../artifacts/frozen/adr196-update32/manifest.json)，权重核对与严格重载通过。下一阶段为普通子弹兵、红霰、蓝霰各一只加四向陷阱的冻结测试。

## 2026-12-27 ADR-197 混合泛化完成

封存提交 aa3ae8f，分支 codex/adr175-action-modules。用户批准正常关闭和部署并自行启动游戏。备份插件 C9958ADD…6129，部署 B0BCACE1…E04F。新增显式混合重置、独立冻结入口、测试及回放，不改 ADR-196 训练源码摘要所列 Python 文件。[51 项相关测试](../../artifacts/adr197_mixed/tests.log)、[C# 测试](../../artifacts/adr197_mixed/csharp_final.log)、Release 构建及[完整离线复验](../../artifacts/adr197_mixed/replay.log)均通过，未跑历史全量。[10 局实测](../20-tasks/adr177-curriculum.md#蓝霰混合阵容实测)全部满时，无重采，3 局无伤，模型原件和封存副本未变。进程 27900 最后 seq 8267 默认双红暂停。未训练或推送。

## 2026-12-27 ADR-198 移动与翻滚阶段收口

基于 9140381，核对封存点 aa3ae8f、标签 adr196-update32、9 份封存副本及原件、混合报告和三红对照。四组冻结实测 33 局满时、8 局无伤，非蓝霰 23 局共有 27 次受伤、失血 13.5 心。[问题清单](../20-tasks/adr198-polish.md)已分优先级，修正看板中蓝霰仍待测试的旧表述。下一步仅建议按最后自由决策离线复盘。本轮无游戏操作、模型变更、训练或实测。

## 2026-12-27 ADR-198 非蓝霰 27 次受伤离线复盘完成

分支 codex/adr175-action-modules，保留既有未提交状态，未 git 提交。新增预注册验收任务单 [adr198-injury-replay.md](../20-tasks/adr198-injury-replay.md)、`scripts/adr198_injury_review.py` 与 `tests/test_adr198_injury_review.py`。通过 `Wire` 纯内存回放核验 23 局冻结评估（模型 `update32`），洗刷剔除 `sides/01/0` 207 ms 时钟跳变隔离尝试、frozen/restore/训练局及蓝霰 10 局，按 `(group, episode, cur.seq)` 去重得到 27 行、13.5 心（18/8/1 次、9/4/0.5 心）。

结果：四主桶为已锁定 8、未找到路径 17（`chosen_predicted_safe` 15、`all_paths_risky` 2）、有替代 2、证据不足 0；致伤源敌弹 12、陷阱弹 3、撞敌 2、`unknown` 10（C# 无普通敌弹命中回调且回执跨物理帧，如实保留 unknown）。停步对照显示“近敌<2 格且前摇枪口<2 格”桶 0.4 s 无伤率仅 0.316。去重后可定位安全替代 6/27（直接 2、起滚点回溯 4），停止点判为 `prediction_or_observation_first`（先校准预测与观测粒度，不进策略学习）。

单测 7/7 通过，正式运行 `EXIT=0`（160.59 s），受保护生产代码与输入 SHA-256 前后不变，全程禁网。正式目录为 `artifacts/adr198_injury_review/review_20261227_173122/`；早期失败或缺陷现场 `172002`（UnboundLocalError）、`172213`（markdown 报错且 guns 张量形状旧）、`172602`（局内循环致 global_id 重号、changeable_any 少算成 4）均原样保留不引用。下一步候选见 [NEXT](NEXT.md)，等待用户拍板。

## 2026-12-27 ADR-198 停步与前摇配对

保留上轮未提交复盘，新增[停步任务单](../20-tasks/adr198-stop.md)、scripts/adr198_stop.py 和对应测试。初测墙边用例误把沿墙移动也视为被挡，改为只校验正对墙方向后，14 项测试通过。check01 为初算，[check02](../../artifacts/adr198_stop/check02/summary.json) 增加同段配对，共同逐拍字段复算一致。23 局 10823 次自由停步，118 项散列前后核验通过。8 次停步受伤中 7 次的配对身体预测完全一致，近前摇出现后仍选停。下一项建议校准前摇与首波时序。全程离线，未改生产代码、权重或奖励，未提交。

2026-12-27 补记。核对 ADR-193 至 196 和当前代码，修正上一段下一项的范围。前摇预警、提前量和候选相对当前枪线的位置已有证据，待验的是待发霰弹对候选路径的风险增量。仅澄清交接文档，未启动实验。

## 2026-12-27 ADR-198 三项联合复核

[复核记录](../20-tasks/adr198-stop.md#三项联合复核结果)及 scripts/adr198_joint.py、对应单测。修正测试中将首个滚向误当右方的假设，生产方向表保持不变。18 项测试通过，18391 次自由动作全复现，check02 与 check01 共有逐滚和受伤字段一致。187 次起滚中 10 次关联受伤，4 次有替代滚向但共 12 个方向的落地续停已见弹余量均为负。建议先核对接走窗口。未连游戏、未训练、未提交。

## 2026-12-27 ADR-198 落地停走与实测连滚

新增 scripts/adr198_follow.py 和 tests/test_adr198_follow.py，[任务与复验](../20-tasks/adr198-stop.md#落地后续动作复核结果)。24 项测试通过。check01 复现 1496 个 after 值并比较停走，check02 补充实测连滚，原逐滚字段全部一致。原替代 12 个均未找到直走解，另 9 次首滚无伤反例均立即连滚穿过陷阱弹，第二滚延长窗口后 8 对无伤无接触。下一项建议校准连滚和起滚保护，再评估待发弹。未连接游戏、训练、修改生产代码或提交。

## 2026-12-27 ADR-198 近敌停步与步行

按用户提醒，暂停连滚扩展，回到敌距与开火预警。新增 scripts/adr198_near.py、单测和[复核记录](../20-tasks/adr198-near.md)。用 ADR-193 的 148 波复核 90 段近前摇停步，check02 与初算首拍汇总一致。身体与同源前摇、当前枪线分别覆盖 6/8，漏例不同。7 次步行中 6 次前 0.4 秒没有近前摇，下一项优先查身体几何。31 项相关测试与 131 项散列核验通过。未改权重、生产代码和奖励，未连游戏或提交。

## 2026-12-27 ADR-199 更新观测与回执框架

按用户要求先修订框架。将现行说明集中在 docs/10-design/code-guide.md 的“观测与回执框架”，从 START_HERE、S2、ADR-175、177 和 198 接入。旧决策与验收保留。下一项为 Python 逐敌直接观测离线原型，之后单独做 C# 受伤来源诊断。新增字段尚未实现。

验收记录：核对工作区 Markdown 增量中 46 个链接及标题锚点，按标题去标点规则处理中文锚点。git diff --check 通过。校验冻结 update32 及 ordinary/00 正式 wire 的 SHA-256，离线用首帧依次执行 project、AttackPPO.pack 和前向计算，得到 survival-gun-v1、几何 17×14、输入 1×17×91、动作分数 1×17。只更新文档，保留先前未提交的复盘文件，未连游戏或训练。

## 2026-12-27 ADR-200 按用户补回的讨论修正分支主线

用户确认 ADR-176 前后讨论的最终方向。单独记录于 docs/10-design/branch-framework.md，并从 START_HERE、决策索引、原重构方案、阶段 0、课程与观测文档指向该页。工程分层、共享 PPO、多帧动作后果预测、固定房多课程和无目标迁移构成主线。原四项资产决议保留，规则蒸馏和独立技能策略暂缓。ADR-199 属于近期感知与诊断工作。

核对开分支起点 502726b、首提交 6d8fe32、课程封存 aa3ae8f、混合测试 9140381、阶段收口 92a93d8。核实预排与实际 ADR-176 任务差异、原四项确认、旧脚本差异及并行目录现状。工作区 Markdown 增量和新增框架文档共 86 处链接与锚点检查通过，git diff --check 通过。仅修订文档，保留此前未提交工作，未训练、部署或提交。

## 2026-12-27 ADR-200 文档线上存档与本地清理

按用户要求将 START_HERE.md 和 docs 清理前的 239 个文件独立归档到 origin 的 archive/docs-adr200-20261227，固定提交 6901133a0557a7c73aebfd0fb01a89148ae5538d。用空 Git 仓库从远端取回并逐文件比对字节数与 SHA-256，240/240 一致。归档内保留原路径、完整历史决策与会话内容。取回方式见 [文档目录](../README.md#历史存档)。

工作区保留 ADR-175 起的决策与会话、主线、开发与实机操作依据、近期复盘和脚本需要的数据。早期 S3 PPO 只留入口。未清除本机训练证据或 Git 历史，未推送开发分支、代码或模型。下一项仍为逐敌直接观测离线验证。
