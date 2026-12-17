# 下一步（NEXT）

> 最多 3 个未完成任务；按顺序做，完成一个再开下一个。
> 每个任务必须先写验收标准，再写代码。
> 当前入口：`START_HERE.md`。

- **更新时间**：2026-12-17
- **当前阶段**：**P3 ✅ → P4 ✅ → 固定战斗房间 ✅（ADR-050 实机验收通过）→ S3 重训待启动**；S3-C 暂定失败，但环境修复已完成，训练/评估解锁
- **总目标**：插件任务全部完成；固定空房代码完成 + DLL 已部署，实机验收通过后用“固定空房”重做训练环境，最后重训 S3。

---

## 结论先说

- 旧 `(118,132)` 的 53.5/59.9 和 `(11,84)` 的 41.8/55.4 都**不算通过**；
- 卡门 + 1-1 门未关，是环境漏洞，不是策略能力；
- **P3 ✅ 完成（ADR-045~048，离线 + 实机显示验收通过，已提交 `20540dd`）**；
- **P4 ✅ 完成（ADR-049，24/24 离线验收通过；P2 10/10、P3 31/31 不回归）**；
- 现在改用**运行时固定空房**（20×20，边框墙，无门、无障碍、无道具），不再依赖 1-1 的 `Entrance` 房；
- **固定房（ADR-050）✅ 实机验收通过**（2026-12-17 11:45）：3 次独立启动（PID 13460/9232/11128）base/dims/玩家/3 敌 local 全一致；截图 + TCP 45s smoke（1155 obs/0 重连/0 `arena_escape`）通过；无 fallback/base_not_seeded；DLL SHA256 `8898197B…D4B5303`；汇总 `artifacts/fixed_arena_live/20261217_1145_final/acceptance_summary.json`，详见 `S3-fixed-arena.md` §8.2；
- 固定房间已验收通过，**S3 重训解锁**；本任务仍不训练、不跑 20 局正式 eval。

---

## 已完成（最近）

### P3 难度面板 ✅（2026-12-06）

- **状态**：完成并提交 `20540dd`；ADR-045~048。
- **离线验收**：`artifacts/p3_smoke.json` → `pass=true`，**31/31**；`overhead_pct=1.903%`；`danger near=72.3 / far=0.0 / delta=72.3`；1.5Hz。
- **实机显示验收**：1 局确定性 eval；policy 1–2 秒出现；danger 随子弹波动；0 重连；无第二 TCP；原有证据哈希未变。
- **面板**：1600×900 三栏 + TensorBoard 风格 2×2 卡片 + 3×3 方向盘。
- **详细方案**：`docs/20-tasks/S2.5-console.md` §6；ADR-045~048；`docs/40-ops/RUNBOOK.md` §17。

### P4 启停 + 回放 ✅（2026-12-06）

- **状态**：完成（ADR-049，14 条验收全部并入 ADR）；离线验收 `artifacts/p4_smoke.json` → `pass=true`，**24/24**。
- **隔离**：`--stop-file` 默认 None（外部 CLI 不检查任何 flag）；控制台每 run 独立 `artifacts/console/runs/<run_id>/`；Stop 只写本 run flag，30s 超时只杀自己 PID。
- **判定**：additive `run_kind` 区分 train/eval/replay；无字段只显示 `external live`，1 局 eval 不误标 train。
- **回放**：双根 `artifacts/sessions/` + `artifacts/ppo/sessions/`；15Hz 虚拟时钟；进入/seek/退出清空 state，期间不收 8767。
- **回归**：`p2_smoke` 10/10、`p3_smoke` 31/31；不启动游戏/训练/eval，不连 8765。
- **详细方案**：ADR-049；`docs/20-tasks/S2.5-console.md` §7；`docs/40-ops/RUNBOOK.md` §18。

---

## 任务 1：固定战斗房间（Fixed Arena）

**状态**：✅ **实机验收通过（2026-12-17 11:45）**——ADR-044 方向 / ADR-050 实现约束；C# Debug/Release 0 错 0 警；证据见 `S3-fixed-arena.md` §8.2。
**详细方案**：`docs/20-tasks/S3-fixed-arena.md`（§5 实现记录 / §6 实机验收）；`docs/40-ops/RUNBOOK.md` §19。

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

**实现要点（✅ 均已落代码，ADR-050）**
1. ✅ `EnsureFixedArena()`：构造 20×20 `PrototypeDungeonRoom`（边框墙/内部地板/空 exits/空道具/空事件），调用 `Dungeon.AddRuntimeRoom`。
2. ✅ canonical 守卫：只接受 Foyer 按 F4 → seed 20261108 → 加载 1-1 → 追加固定房；随机 1-1 里按 F4 直接拒绝并记 `fixed_arena_base_not_seeded`。
3. ✅ `ArenaController.Setup` 改用 `_fixedArenaRoom`，不再用 `data.Entrance`；传送前清 1-1 门/敌/弹，就绪前不计时。
4. ✅ 传送后设置 `visibility=CURRENT`、`SetRoomActive(true)`、`PlayerEnter`，再生成 3 敌；`SoftReset` 复用同一房间。
5. ✅ 每步校验 `player.CurrentRoom == _fixedArenaRoom`，不一致 `arena_escape++`（只记日志/静态计数，**不碰 obs schema**）。
6. ✅ 三级 fallback：20×20 → `BossDoorMimicRoom01`（尽力而为）→ `Entrance.SealRoom()`；走 fallback 记 `fixed_arena_fallback=<level>` 且**本任务判主方案失败**。

**验收（本任务只验这些；20 局 eval 移到 S3 重训阶段）**
- [ ] canonical F4 后日志有 `[fixed_arena] created ... connectedDoors=0 pits=0 placedObjects=0 roomEvents=0`；`fixed=True escape=0 fallback=none`。
- [ ] 玩家在名义中心 `(10,10)`，距四边 ≥5 格；3 个 Bullet Kin 正常交战，无道具/障碍。
- [ ] 重启 3 次，每次 canonical F4 后 `room_base`/`dims`/玩家 local 一致可复现。
- [ ] 随机 1-1 里按 F4 被拒并记 `fixed_arena_base_not_seeded`，不记通过。
- [ ] 30–60s 短线 smoke：`arena_escape=0`、敌人交战、玩家未离开房间。
- [ ] 不用 `QuickRestart`、不写存档、不运行时换角色；fallback 未触发。

> 20 局 `room_escape_count=0`、`door_camping_ratio<10%` 属 **S3 重训阶段**验收，本任务不做（用户已确认拆分）。
>
> 2026-12-17 11:45 验收完成：上表 7 条全部闭环（见 `S3-fixed-arena.md` §8.2 / `artifacts/fixed_arena_live/20261217_1145_final/acceptance_summary.json`），固定房任务 ✅；S3 重训解锁。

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

- ❌ 本任务不跑训练 / 不跑 20 局正式 eval（固定房间已验收通过；训练属下一步 S3 重训，需单独开工）。
- ❌ 不把旧 PPO 数字写成 Demo A 通过。
- ❌ 不运行时换角色；不恢复 `QuickRestart`；不写存档。
- ❌ 不加全局硬房间守卫（`room_base`/`scope` 仍软标记）。

---

## 完成一个任务后

1. 更新 `docs/00-status/STATE.md` 看板。
2. 追加 `docs/00-status/SESSION_LOG.md`。
3. 新 API/概念写进 `docs/00-status/GLOSSARY.md` / `docs/10-design/game-api-notes.md`。
4. 用 3 句话向用户汇报：改了什么 / 为什么 / 怎么验收。
