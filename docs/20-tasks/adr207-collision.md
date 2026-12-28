# ADR-207 通用身体碰撞预测

## 实施前验收

用户明确只做碰撞优化。暂停开火预测和相关特征扩展，保留历史结果。本轮仅做本机接口核查和离线算法验证，按 [ADR-205](adr205-body.md) 区分决策快照与接触回执。保留旧模型和圆形预测入口，不修改插件、部署、连接游戏、采样或训练。

1. 用本机程序集核对身体层和受击层、启用状态、触发框、多框、碰撞过滤、坐标来源和单位。记录通用采集契约，明确哪些量无法从旧 JSON 恢复。不得按敌人种类、名称、GUID 或枪械参数写分支。
2. 仅用当前双方身体框与运动，离线实现相对运动下的连续矩形扫掠，比较 17 个动作的首次接触、途中与落地附近的间隙。多框逐对处理，区分缺数据与明确无有效碰撞对，不推荐或屏蔽动作。不把身体相交解释为必然扣血。
3. 覆盖静止、贴边、擦角、重叠、相向移动、高速穿越、轴向错时、墙边、不同体型、同实体多框、启用过滤、缺失与非法输入。核对任意增换敌人、对象换序和不带枪械信息时结果。对照独立求交算法。仅用 3469 接触框做静态复核，禁止反填 3468。旧六局检查字段缺失及输入兼容。
4. 输出在新目录，实测性能和真实预测改善另行验证。不得从唯一接触例拟合框尺寸、半径或阈值。

### 追加验收 · 用户已确认 C# 仅离线接入

初算后用户明确允许添加默认关闭的通用采集。限本地构建和模拟协议验证，不部署、不训练，不改变攻击相关逻辑。仅显式软重置开启，可独立于枪械和伤害探针。局界、退出及断开清空。关闭时不增加字段。使用本机程序集编译，CLR 替身验证多框、触发、临时例外、对象缺失、玩家和敌人中心、接触时偏移、非法命令及关停。C# 生成的 JSON 必须可供 Python 直接扫掠。测试前后核验部署文件和冻结模型散列。

```powershell
$env:PYTHONPATH=(Resolve-Path python).Path
dotnet build game/EtgGym/EtgGym.csproj -c Release --no-restore
powershell.exe -NoProfile -Command '$ErrorActionPreference="Stop"; Add-Type -Path tests/ProjectileCourseTests.cs,game/EtgGym/ProjectileCourse.cs,game/EtgGym/Net/TcpServer.cs; [EtgGym.ProjectileCourseTests]::Run(); "course protocol OK"'
.\.venv\Scripts\python.exe -B -X utf8 -m unittest tests.test_adr207_collision tests.test_adr205_body tests.test_adr201_enemy tests.test_adr204_damage tests.test_adr203_damage tests.test_adr202_damage tests.test_adr196_ppo
$out="artifacts/adr207_collision/check_$(Get-Date -Format yyyyMMdd_HHmmss)"
.\.venv\Scripts\python.exe -B -X utf8 -m scripts.adr207_collision --out $out
```

## 实现

[本机接口依据](../10-design/game-api-notes.md#adr-207-当前身体框和有效碰撞对) · [C# 采集](../../game/EtgGym/BodyProbe.cs) · [Python 扫掠](../../python/etg_gym/body_collision.py) · [离线复算](../../scripts/adr207_collision.py)

显式软重置传 `body_probe=1`。BodyClient 可独立请求普通阵容，DamageClient 增加可选的 `body=True` 以配合已有三红伤害核验。混合蓝霰留出保持隔离。开关默认关闭，重置、断开、结束训练模式、玩家替换或插件销毁清除。未开启时沿用原 JSON。与伤害回执同时开启时，接触事件额外记录当时双方 CenterPosition，只供事后核对。

| 当拍字段 | 含义 |
|---|---|
| body_version | 当前为 1，旧录像缺失即未知 |
| body_id、body_center、center_box | 实体实例号、当拍中心和来源框索引。编号只供核验。-1 表示没有对应框。 |
| body | 当前刚体按原顺序列出所有框的层、启用与触发标志、世界坐标左下角和宽高。刚体缺失、空列表或读取失败返回 null。 |
| 每个敌人的 body_pairs | 当前可碰撞的玩家框和敌人框索引对。明确空列表表示当拍没有合格框对。不可读为未知。 |

调用 `predict(raw, per_enemy=True)` 按快照中敌人的顺序返回，默认跨敌人取最早接触和最小间隙。算法不读枪、GUID、敌人名、伤害回执或脚本时钟。保留实体内多框间的空隙。框不全时整拍返回 None，不能用默认半径填充。明确无接触的时间用正无穷表示，空配对的间隙也为正无穷，只供离线诊断，不能直接送入网络。

沿用固定房原有 17 条候选路径和分段位移曲线，在到墙时插入时间点。保持各框相对当前中心的偏移，敌人沿当拍速度平移。每段相对运动分别求两轴相交时间区间，取交集确定首次接触，贴边计入。间隙按两轴中较大的分离量计算，再在时间和框对上求最小值，正为分离，零为贴边，负为重叠。分别输出首次接触时间、0–722 ms 途中最小间隙、685.9–940 ms 落地附近最小间隙和 940 ms 末点间隙。它与旧圆形欧氏距离含义有别，未代换旧模型列。

## 离线结果

2026-12-27 · [构建](../../artifacts/adr207_collision/build01/final.log) · [协议](../../artifacts/adr207_collision/build01/protocol.log) · [模拟快照](../../artifacts/adr207_collision/build01/fixture.jsonl) · [测试](../../artifacts/adr207_collision/check02/tests.log) · [报告](../../artifacts/adr207_collision/check02/summary.json) · [输入散列](../../artifacts/adr207_collision/check02/hashes.json)

- Release 构建零警告零错误，原 8 个挂钩签名核对通过，68 项测试通过。C# 模拟快照经 Python 复算，支持层 1 对 2、多个框、禁用和临时例外，普通重置协议可单独启用。只验证模拟对象上的调用与协议，实际游戏的层过滤、帧耗时仍待检验。
- 固定随机种子 207，12000 条相对轨迹与独立的四条边界函数交点枚举对照。1959 条接触，首次接触时间比例一致，间隙最大绝对差约 4.44×10⁻¹⁵ 格。
- 3469 实际接触姿态下，原半径圆间隙 +0.360 格，矩形间隙 0。仅证明该时刻几何能对上。六局原始 4928 张快照都没有决策时的身体框，可验证的实机提前预测为零。未给旧数据补框。各局首尾 12 帧加空扩展后冻结输入、分数与价值完全一致。
- [本地构建](../../artifacts/adr207_collision/build01/candidate.json)未部署。游戏目录插件和冻结模型[开始](../../artifacts/adr207_collision/build01/before.json)与[结束](../../artifacts/adr207_collision/build01/after.json)的散列一致。未连接游戏或训练。

下一项只验证碰撞。正式模型仍使用旧输入。上线前要单列无伤近距、接触未失血、接触并失血、无框及临时例外，按动作实际生效时间区分途中与落地，比较同一批快照的新旧预测误报、漏报与提前量。没有证据时不宣称减少受伤。
