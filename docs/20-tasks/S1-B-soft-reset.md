# S1-B 房间软重置

> 状态：✅ 完成（2026-11-08；软重置 20/20，死亡拦截 39/39）
> 上游：`docs/00-status/NEXT.md` 任务 2、`docs/20-tasks/S1-plan.md` 验收 B
> 禁止 `QuickRestart`。

## 目标

把当前房间恢复到初始状态：清敌人、清子弹、复位玩家坐标/血量/状态、重新生成 3 个 Bullet Kin；不重新加载整局。

## 实现

- `ArenaController.SoftReset(player)`：
  1. `ClearAllEnemiesInRoom`：`DeregisterEnemy(actor, true)` + `EraseFromExistence(true)`。
  2. `ClearProjectiles`：遍历 `StaticReferenceManager.AllProjectiles`，`SpawnManager.Despawn`，失败再 `Destroy`。
  3. 玩家回满血；`TestMode` 时保持无敌。
  4. 走现有 `Setup`：传送固定点、修复枪/手/输入、生成 3 个 Bullet Kin。
- 调试键：`P` 单次软重置；`T` 20 次软重置测试。
- 训练死亡拦截：
  - 配置 `[Training] DeathGuard = true`。
  - Harmony 拦截玩家 `HealthHaver.Die`，恢复 1 HP 并跳过死亡流程，下一帧执行 `SoftReset`。
  - 仅当玩家是 Pilot 且已在 1-1 时生效；正常游玩必须设回 `false`。

## 验收标准

- [x] 重置后 1 秒内玩家可移动/翻滚（20 次循环无锁死；K/L 已修复输入残留）。
- [x] 敌人数量、`StaticReferenceManager.AllProjectiles` 回到基线：`roomAll=3`、`bullets=0`。
- [x] 连续重置 20 次不损坏存档、不泄漏对象。
- [x] 全程不调用 `QuickRestart`。
- [x] 存档仍可正常读取（T 完成后关闭游戏，用 Steam 重启成功进入）。
- [x] 死亡拦截端到端 1 次：HP 到 0 不回 Breach，自动软重置（手动进 1-1 + F4 生成 3 敌）。
- [x] 连续死亡拦截 10 次：10 分钟 TCP 测试中 39/39 次 `reset ok=True`。
- [x] 重置后敌人开火验证：39 次重置后均保持 3 敌，active 子弹继续出现并在重置时清零。

## 死亡拦截证据

```text
[S1-B] death intercepted; soft reset queued
[S1-B] death guard: executing queued soft reset
[S1-B] clear enemies before=3 roomAll=0
[S1-B] clear projectiles before=4 despawned=0 destroyed=4 after=0
[S1-A] player before=(22.19,116.06) ... world=(20.25,114.13) local=(9.25,9.13)
[S1-A] enemy#1..#3 BulletKin fixed local
[S1-B] soft reset done ok=True
[S1-B] death guard reset ok=True
[S1-A] repair: gun=Knav3 ... parent=GunAttachPoint
[diag] gunParent=GunAttachPoint gunLocal=(-0.2,0.2,0.0)
```

未出现回 Breach/死亡结算日志。后续 10 分钟 TCP 测试（600s / 26981 obs）中连续触发 **39 次**死亡拦截，全部 `reset ok=True`；每次 `hp=3.0/3.0 prevent=False`，敌人保持 3 个，active 子弹持续出现并在重置时清零。重置后敌人 `engaged=True/state=Normal`，开火已验证。

## 证据

```text
S1-B] soft reset test DONE cycles=20/20
soft_reset_ok=20
clear enemies 3->0（19 次；首轮 0->0）
player world=(63.25,39.13)（20 次稳定）
clear projectiles before=0/1 -> after=0（20 次）
counts after-spawn roomAll=3 bullets=0
```

**关键 API 发现**：`SpawnManager.Despawn` 只回池，不保证调用 `Projectile.OnDespawned`；必须先显式 `p.OnDespawned()`，否则 `StaticReferenceManager.AllProjectiles` 会累积已回池子弹（实测 9 个不消失）。
