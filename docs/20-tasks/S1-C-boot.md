# S1-C TrainingBoot：冷启动自动进 1-1

> 状态：🟡 阻塞（2026-11-08）  
> **阶段决策**：Demo A 暂不修 AutoBoot，也不做 1-1 存档加载；采用 C 方案（手动选 Pilot + 正常走门 + F4 首次 Setup + 死亡拦截/软重置）。AutoBoot 只留作崩溃恢复的后续任务。
> 目标：大规模训练不依赖人工选人/F 键。启动后自动到达固定 1-1 竞技场。

## 问题

- 角色选择界面某些 flag 缺 `select_idle` clip，每帧报错，EtG 单核 96%、掉帧。
- 手动 F4 选 Pilot 不能用于批量/无人值守训练。

## 方案 A：TrainingBoot

1. 配置 `[Training] AutoBoot = true`。
2. 启动后等待 Foyer/角色 flag 就绪；如果还在主菜单，调用 `LoadCharacterSelect` 进入正常选人。
3. 扫描 `FoyerCharacterSelectFlag`，对缺 `select_idle` 的 `CharacterSelectIdleDoer` **只禁用 idle doer**（保留 flag 供正常选人）。
4. 用**正常选人 UI**（PostMessage 发送方向/Space）选中 `PlayerRogue`，让游戏自己的选人协程生成玩家。
5. 用**正常 Foyer 门**进入 1-1：调用 `FoyerGungeonDoor` 的触发流程，或用游戏 `Pathfinder` 走到门；不要直接 `StartFirstFloorFromFoyer`。
6. 调用 `ArenaController.Setup` 固定竞技场，日志 `[BOOT] READY`。

**实测结论（2026-11-08）**：

- 正常 UI 选 Pilot + 手动走门：枪 `gunParent=GunAttachPoint`、`gunLocal` 正常，敌人 `projTotal/active > 0`。
- 程序化 `Foyer.OnSelectedCharacter` / `StartFirstFloorFromFoyer`：进层后 `gunLocal.z≈3.0`，失败。
- 直线自动走门在 Foyer 被挡住（本轮停在 `(28.8,37.3)`），需要真实寻路或 mid-game 快照。
- 当前 `AutoBoot=false`。

## 验收

- [ ] 冷启动 10 次，无人工按键，均到达 1-1 固定竞技场。
- [ ] 启动日志无 `Unable to find clip 'select_idle'` 刷屏。
- [ ] 每次 `base/dims`、玩家/敌人 local 与 S1-A 固定值一致。
- [ ] 不依赖 F1/F4、`QuickRestart`。
- [ ] 失败时退回手动 F4，并记录原因。

## 配置

```ini
[Training]
AutoBoot = true
```

训练时打开；日常游玩关闭。

## 证据

正常路径（手动选 Pilot + 手动走门）：

```text
gunParent=GunAttachPoint gunLocal=(-0.2,0.2,-0.5)
enemy state=Normal engaged=True spec=True shooter=True
projTotal=1 active=1
```

自动路径：

```text
[BOOT] UI selection finished player=Pilot
[BOOT] walking to door staging=(38.8,56.3) above=(38.8,60.4)
[BOOT] walk staging pos=(28.8,37.3) loading=False isFoyer=True
[BOOT] door walk did not load 1-1; stopping auto boot
```

程序化进层后：`gunLocal.z≈2.5~3.0`。
