# 下一步（NEXT）

> 最多 3 个待办任务。按顺序做，完成一个再开下一个。
> 每个任务必须先写验收标准，再写代码。已完成项单列在“已完成”区，不占任务名额。

- **更新时间**：2026-12-06
- **当前阶段**：**P4 → 固定战斗房间（runtime room）**；P3 ✅ 已完成（`20540dd`）；S3-C 暂定失败，训练/评估继续暂停
- **总目标**：先把 P4 插件补完（最后一个插件），再用“固定空房”重做训练环境，最后重训 S3。P3 成果见下方“已完成”区。

---

## 结论先说

- 旧 `(118,132)` 的 53.5/59.9 和 `(11,84)` 的 41.8/55.4 都**不算通过**；
- 卡门 + 1-1 门未关，是环境漏洞，不是策略能力；
- **P3 ✅ 完成（ADR-045~048，离线 + 实机显示验收通过，已提交 `20540dd`）；P4 照常做**（启停/回放，最后一个插件任务）；
- P4 后改用**运行时固定空房**（20×20，边框墙，无门、无障碍、无道具），不再依赖 1-1 的 `Entrance` 房；
- 固定房间跑通前不训练、不跑 20 局正式 eval。

---

## 已完成：P3 难度面板（ADR-045~048）

> 已完成摘要，不占 NEXT 任务名额；详细验收见 `docs/20-tasks/S2.5-console.md` §6。

**状态**：✅ **完成并提交（`20540dd`）**——ADR-045~048；`artifacts/p3_smoke.json pass=true` 31/31，`overhead_pct=1.903%`，`danger near=72.3 / far=0.0 / delta=72.3`；离线验收 + 1 局 eval 实机显示验收均通过。

**目标**
在 P2 控制台上增加：

- 危险度（最近子弹距离、2m 内子弹数、预计命中时间、HP）
- 策略不确定度（entropy）
- 价值估计（V(s)）
- move/roll 动作分布

**文件**
- `python/etg_gym/policy_probe.py`
- `python/console/metrics.py` / `charts.py` / `ui.py` / `app.py`
- `scripts/console.py` / `scripts/eval_ppo.py` / `scripts/train_ppo.py`
- `scripts/p3_smoke.py`

**面板演进**：ADR-045 additive probe → ADR-046 TensorBoard 风格时间序列曲线卡（修 policy 闪烁）→ ADR-047 窗口 1600×900、三栏布局（左地图 / 中数据 / 右图）→ ADR-048 移动分布改 3×3 方向盘。

**验收（ADR-045 + 046/047/048）**
- [x] 危险度、不确定度、V(s)、move/roll 分布在控制台 1–5Hz 更新（1.5Hz）。
- [x] danger 近弹 `72.3`、远弹 `0.0`、`near-far=72.3`。
- [x] 旧 payload / `--no-udp` 正常；同局 policy 缺失帧 latch 上一有效值，本局从未收到才显示 `--`（ADR-046 口径收紧）。
- [x] 60s 时间窗历史缓冲、reset 清空、三栏不重叠、1600×900、3×3 方向盘方向映射（ADR-046/047/048）。
- [x] 2000 步离线基准 `overhead_pct=1.903% <5%`（ADR-045 初版 1.29%）。
- [x] `scripts/p3_smoke.py` 输出 `artifacts/p3_smoke.json` 且 `pass=true` 31/31；未启动游戏/训练/评估。
- [x] 1 局确定性 eval 实机显示验收：policy 1–2s 出现 / danger 随子弹波动 / 无第二 TCP / 0 重连 / 退出后原有证据哈希未变（显示验收，非 S3 指标）。

---

## 任务 1：P4 启停 + 回放（最后一个插件任务）

**状态**：⬜ 未开始

**目标**
- 控制台 Start/Stop 训练（`subprocess` + `stop.flag`）
- 模型下拉：`artifacts/ppo/ckpt_*.zip`
- JSONL 回放：`artifacts/sessions/` / `artifacts/ppo/sessions/`

**文件**
- `python/console/app.py` / `ui.py`
- `scripts/console.py`
- 训练入口 `scripts/train_ppo.py`（只加 `stop.flag` 检查，不改训练算法）

**验收**
- [ ] Start 能拉起训练；Stop 会保存 checkpoint。
- [ ] 外部 CLI 启动的训练也能被显示。
- [ ] 回放一局 JSONL，地图与当时一致。
- [ ] 不引入第二 TCP 连接；不抢训练进程的 8765。

---

## 任务 2：固定战斗房间（Fixed Arena）

**状态**：🟡 源码调研完成；待 P4 后实现
**详细方案**：`docs/20-tasks/S3-fixed-arena.md`

**目标**
选完角色后，用 F4/快捷键进入一个固定空房：

- 20×20，外圈墙，内部全地板；
- 无门、无 pits、无 placedObjects、无 roomEvents；
- 3 个 Bullet Kin 固定生成；
- 房间几何由运行时 `PrototypeDungeonRoom` 决定，不依赖 1-1 的 seed 布局。

**源码依据**
- `GameManager.LoadNextLevelAsync_CR` → `DungeonDatabase` → `LoopDungeonGenerator` → `Dungeon.Regenerate`；
- `Dungeon.Regenerate` 把玩家放在 `data.Entrance`；
- `Dungeon.AddRuntimeRoom(PrototypeDungeonRoom)` 可在生成后追加固定房间；
- 角色由 `CharacterSelectController.OnSelectedCharacter` 设置 `PlayerPrefabForNewGame`，`Dungeon.GeneratePlayerIfNecessary` 实例化。

**实现要点**
1. 新增 `EnsureFixedArena()`：构造 20×20 `PrototypeDungeonRoom`（边框墙/内部地板/空 exits/空道具/空事件），调用 `Dungeon.AddRuntimeRoom`。
2. `ArenaController.Setup` 改用 `_fixedArenaRoom`，不再用 `data.Entrance`。
3. 传送后设置 `visibility=CURRENT`、`SetRoomActive(true)`、`PlayerEnter`，再生成 3 敌。
4. `SoftReset` 复用同一个房间，不重复 append。
5. 每步校验 `player.CurrentRoom == _fixedArenaRoom`；离开即 invalid。
6. 失败 fallback：`BossDoorMimicRoom01` 清理后 append；最后才用 `Entrance.SealRoom()`。

**验收**
- [ ] 重启 3 次，F4 后都是同一个 20×20 房间；`room_base`/`dims` 可复现。
- [ ] 日志 `fixed_arena`：`connectedDoors=0`、`placedObjects=0`、`pits=0`、`roomEvents=0`。
- [ ] 玩家在中心，3 个 Bullet Kin 正常交战，无道具/障碍。
- [ ] 20 局 `room_escape_count=0`、`door_camping_ratio<10%`。
- [ ] 不用 `QuickRestart`、不写存档、不运行时换角色。

---

## 后续（暂不进 NEXT）

- **S3 重新训练**（固定房间跑通后）：
  - 先补 `docs/30-reports/S3-failure.md` 的实机数据；
  - 课程训练（先 1 敌 → 3 敌）；
  - 评估：`smp>=45s`、`det>=30s`、`det/smp>=0.75`、`room_escape_count=0`、`door_camping_ratio<10%`、0 重连、0 NaN；
  - 旧 PPO 数字只作历史负结果。
- **S4 多房间泛化**：暂不开始。

---

## 本轮不做

- ❌ 不跑训练 / 不跑 20 局正式 eval（固定房间完成前）。
- ❌ 不把旧 PPO 数字写成 Demo A 通过。
- ❌ 不运行时换角色；不恢复 `QuickRestart`；不写存档。
- ❌ 不加全局硬房间守卫（`room_base`/`scope` 仍软标记）。

---

## 完成一个任务后

1. 更新 `docs/00-status/STATE.md` 看板。
2. 追加 `docs/00-status/SESSION_LOG.md`。
3. 新 API/概念写进 `docs/00-status/GLOSSARY.md` / `docs/10-design/game-api-notes.md`。
4. 用 3 句话向用户汇报：改了什么 / 为什么 / 怎么验收。
