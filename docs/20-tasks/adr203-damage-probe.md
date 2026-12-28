# ADR-203 受伤诊断接入

## 实施前验收

依据 [ADR-202 账本](adr202-damage.md)和[本机调用顺序](../10-design/game-api-notes.md#adr-202-伤害调用顺序)，验证 C# 能否在单局显式启用诊断后，把同一次伤害调用的来源、命中与血量变化交给 Python 复核。仅离线构建与合成测试，禁止部署、连接游戏或训练。保留原模型、奖励、动作和蓝霰留出。

1. 默认不输出诊断字段。仅接受带攻击探针的三红重置，可叠加四向陷阱。拒绝重复、错误值、非重置和混合蓝霰。下一次普通重置、断开或结束训练模式清除监听与所有局内状态。
2. 只读采集实际敌人接触、弹来源和生成代次、双方碰撞框、事件帧和时间、当前动作、玩家伤害调用号、命中、生命与护甲。不得干预游戏返回值。测试回池、跨局、同拍多源、无敌、重复通知、缺证、嵌套、异常清理、死亡回填和溢出。证据不足时保留未知，采集不完整时拒收。
3. Release 离线编译插件。用替身触发同一份 C# 采集代码，输出 JSON 给 Python 账本逐拍核对，检查旧协议、旧策略输入与分数不变。验证真实游戏目录的部署文件散列不变。只证明编译、模拟调用和协议兼容，实机挂钩有效性留待单独验收。

根目录执行，产物放在新建的 `artifacts/adr203_damage/` 子目录，失败目录不覆盖。

```powershell
dotnet build game/EtgGym/EtgGym.csproj -c Release --no-restore
powershell.exe -NoProfile -Command '$ErrorActionPreference="Stop"; Add-Type -Path tests/ProjectileCourseTests.cs,game/EtgGym/ProjectileCourse.cs,game/EtgGym/Net/TcpServer.cs; [EtgGym.ProjectileCourseTests]::Run(); "course protocol OK"'
$env:PYTHONPATH=(Resolve-Path python).Path
.\.venv\Scripts\python.exe -B -X utf8 -m unittest tests.test_adr203_damage tests.test_adr193_attack tests.test_adr197_mixed tests.test_adr202_damage tests.test_adr201_enemy tests.test_adr194_obs tests.test_adr196_ppo tests.test_adr198_stop tests.test_adr198_near tests.test_adr198_follow tests.test_adr198_joint tests.test_adr198_injury_review
```

## 接口与边界

- [DamageClient](../../python/etg_gym/damage_probe.py)仅在三红定点软重置时追加 `damage_probe=1`，要求 `attack_probe=1`。可选六位四向波表。旧客户端与动作包不变。测试只用模拟套接字。
- [DamageProbe](../../game/EtgGym/DamageProbe.cs)首次启用时安装 Harmony 补丁。普通局不订阅玩家事件、不输出字段，已装补丁在禁用时直接返回。重置成功后绑定玩家，重置前、断开、切走训练模式、玩家丢失或插件销毁时解除。首次安装耗时、禁用时开销和 Unity Mono 回调顺序需实测。
- 诊断对象 `damage_probe` 版本 1，含进程内诊断局号、重置号、玩家号、观测序号、错误、可见弹的实例号和生成代次、按发生顺序排列的事件。每条事件保留当时动作号、帧、游戏秒、滚动及可受击状态。它们与最终发布回执时的值可能不同。命中回调时的可受击状态也可能已经变化。
- 直接挂在 ApplyDamage 的实际实现 ApplyDamageDirectional 上，限制为当前玩家。调用前血量与 OnDamaged 剩余血对账。按 [ADR-202](adr202-damage.md) 关联来源。记录实际接触框和弹碰撞框，法线为来源侧。未经过同次刚体回调的弹处理只能记录传入的玩家框。弹代次 0 表示未能追溯生成。候选保留在原始记录里，缺证不补猜。
- Python 用 `audit = DamageAudit(first)` 接收最终清洁重置回执，再依次调用 `audit.step(raw)`。错局、漏拍、数据越界、伤害链不平均拒收。采集异常、单窗口超过 256 条、死亡回填或异常回血使诊断失效直到重置。原始 wire 保留，不能把这类窗口记为无伤。事后事件仅供对账和复核。

## 离线结果

2026-12-27 · [构建及散列](../../artifacts/adr203_damage/check02/build-hashes.json) · [协议](../../artifacts/adr203_damage/check02/protocol.log) · [测试](../../artifacts/adr203_damage/check02/tests.log) · [挂钩签名](../../artifacts/adr203_damage/check02/signatures.log)

Release 编译零警告零错误，8 个挂钩目标及其注入参数通过本机程序集元数据核对。旧课程与新开关协议测试通过，88 项相关测试通过。游戏目录的 [原散列](../../artifacts/adr203_damage/check02/deployed-before.txt)与[结束散列](../../artifacts/adr203_damage/check02/deployed-after.txt)一致。未部署。

[CLR 替身](../../tests/DamageProbeTests.cs)运行本机 Harmony 和正式采集源码。[合成回执](../../artifacts/adr203_damage/check02/fixture.json)交给 [Python 对账](../../artifacts/adr203_damage/check02/reconciled.json)后，同一弹号 -17 分三代对应两个敌人和课程陷阱。无敌命中及护甲吸收均为零失血，同拍的弹与碰敌分别记 0.5 心，重复通知没有多算。未知代次和嵌套缺证只记失血。死亡、异常、溢出及回血按预期拒收。

[冻结对照](../../artifacts/adr203_damage/check02/policy.json)在原 23 局首帧和 27 个失血前帧的副本中附加同一份无关合成诊断，50/50 的 17×91 输入、动作分数及价值完全一致。本次未采集真实事件，旧录像的致伤来源不变。

本机复验额外两项，脚本和原始录像不随 Git 分发。

```powershell
$d = "artifacts/adr203_damage/check02"
& "$d/verify-signatures.ps1"
$env:PYTHONPATH = "$PWD;$PWD\python"
.\.venv\Scripts\python.exe -B -X utf8 "$d/verify-policy.py" "artifacts/adr203_damage/recheck_$(Get-Date -Format yyyyMMdd_HHmmss)"
```
