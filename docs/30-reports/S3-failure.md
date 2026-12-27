# S3 失败报告 — 卡门 + 门未关导致逃逸

- **日期**：2026-11-30（2026-12-17 补实机修复数据）
- **状态**：⚠️ **旧训练结论仍为失败（卡门/逃逸）；环境漏洞已由固定房修复并实机验收通过（ADR-050）；重训方案见 ADR-051，待执行**
- **结论**：旧 PPO 的“存活 60 秒”被环境漏洞污染，不能作为 Demo A 通过证据。环境侧根因（1-1 `Entrance` 带门可卡/可跑隔壁）已用运行时固定空房消解并实机验收通过；评估侧已识别出 escape/camping 未进 Python 判据的缺口，修复后按 ADR-051 从零重训。在重训 + 补评估字段通过前，Demo A 仍不算通过。
- **关联**：`ADR-042`（卡门 reward hacking）、`ADR-043`（Arena 必须封门）、`ADR-044`（固定 runtime 房间方向）、`ADR-050`（固定房实机验收 ✅）、`ADR-051`（S3 重训方案）、`NEXT.md`；历史报告见 `docs/30-reports/S3-report.md`。

---

## 0. 一句话

模型不是靠“移动 + 翻滚躲子弹”活下来，而是靠**卡门/躲门后**和**跑出初始房间**；这两种行为都让“存活时间”失去意义。

---

## 1. 已确认的环境漏洞

### 1.1 卡门 / door camping

- **现象**：模型停在门框/墙角后方，利用门/墙挡住子弹，存活到 60 秒。
- **证据**：用户观看固定 seed `(11,84)` 的 5 局快评后确认；5 局 DET 41.802s / SMP 55.364s 的存活不是正常躲避。
- **为什么不算**：
  - 任务目标是“移动 + 翻滚躲避”，不是“找掩体站着”；
  - 子弹被门/墙挡住，危险度与策略能力脱节；
  - 属于 reward hacking：最大化存活时间，而不是学会躲避。
- **需要检测**：贴门/贴墙时间、速度接近 0 的连续步数、门框附近停留比例。

### 1.2 初始房间到下一个房间的门没有关闭 / room escape

- **现象**：初始房间通往相邻房间的门不是关闭状态，模型可以直接跑到下一个房间，从而躲开当前房间的 3 个 Bullet Kin。
- **证据**：用户观察并明确要求记录；当前没有逐步轨迹统计，因此先记为**已确认的用户观察**，后续用 `player.CurrentRoom` 逐帧验证。
- **代码线索**：
  - `game/EtgGym/Arena/ArenaController.cs` 的 `Setup` 使用 `gm.Dungeon.data.Entrance`（初始房间）；
  - `Setup` 只调用 `room.SetRoomActive(true)` / `room.PlayerEnter(player)`，**没有调用封门/关门**；
  - `Plugin.cs` 只在诊断里读取 `room.IsSealed`，没有主动 seal；
  - `RoomHandler.IsSealed` 在 API 笔记里是只读属性；具体封门 API（`Seal` / `CloseDoors` / 其他）**尚未用 ILSpy 确认，不能猜**。
- **为什么不算**：
  - 模型离开竞技房间后，当前房间的敌人/弹幕不再构成同样威胁；
  - 评估仍可能按全局 `survival_s` 或 `death_count` 计时，导致“逃出房间也能拿 60 秒”；
  - `room_base=(11,84)` 只记录初始房间，不能证明玩家一直在该房间内；
  - 与卡门一样，属于环境漏洞，不是策略能力。
- **需要检测**：
  - 每步比较 `player.CurrentRoom == arena_room`；
  - 记录 `room_escape_count`、`outside_room_steps`、`outside_room_ratio`；
  - 一旦离开，当前 episode 标记为 invalid/failure，**不能计为存活成功**。

---

## 2. 对现有证据的影响

| 证据 | 原数字 | 现在的判定 |
|---|---:|---|
| 旧 S3-C 20 局（随机房间 `(118,132)`） | DET 53.524s / SMP 59.953s | ❌ 作废：房间不可复现 + 卡门 |
| 固定 seed 5 局（`(11,84)`） | DET 41.802s / SMP 55.364s | ❌ 作废：卡门 + 门未关风险 |
| 新房间 5 局（`(102,11)`） | DET 30.919s | ⚠️ 只作 OOD 演示，不作通过 |
| 随机基线（15Hz/2D） | 17.397s | ✅ 仍可作对照，但需注明未封门 |

**结论**：在封门与卡门检测完成前，任何“存活 ≥60s”都不再作为 S3-C / Demo A 的通过证据。

---

## 3. 修复方向（P3 ✅；P4 + 固定房间之后执行，现在不改代码）

### 3.0 新方向：固定 runtime 战斗房间（ADR-044，优先）

1-1 的 `Entrance` 房必然带门，封门只能补漏洞，不能消除门框/外部房间/seed 布局差异。改为：

1. `Dungeon.AddRuntimeRoom(PrototypeDungeonRoom)` 追加一个 20×20 固定空房；
2. 外圈墙、内部全地板、无 exit/无门/无 pits/无 placedObjects/无 roomEvents；
3. 传送玩家 + 生成 3 个 Bullet Kin，只用这个房间训练/评估；
4. 每步校验 `player.CurrentRoom == _fixedArenaRoom`，离开即 invalid。

详细源码依据与实现方案见 `docs/20-tasks/S3-fixed-arena.md`。

### 3.1 环境侧（fallback）

1. **封门**：进入 Arena 后关闭/封印所有相邻房间门；优先查 ILSpy 的 `RoomHandler` 封门 API，不猜。
2. **兜底边界**：如果封门 API 不可用，增加不可穿越边界或把玩家限制在房间可视范围内。
3. **逃逸终止**：每步检查 `player.CurrentRoom`；离开 Arena 立即结束 episode，标记 `room_escape=true`，不给存活奖励。
4. **敌人绑定**：确认 3 个 Bullet Kin 始终在当前房间，且不会因玩家移动而脱战。

### 3.2 奖励侧

- 对“贴门/贴墙 + 速度≈0 + 无有效移动”加惩罚或终止；
- 保留 `dt` 生存奖励，但增加“有效移动/有效翻滚/交火”约束；
- 不在未验证前继续加复杂 reward，先用终止条件堵住漏洞。

### 3.3 评估侧

新增并写入 eval JSON：

```text
room_base
scope = fixed_room | ood
room_escape_count
outside_room_steps / outside_room_ratio
door_camping_ratio
effective_move_ratio
damage_taken
enemy_engaged_ratio
```

判定规则（草案）：

- `room_escape_count > 0` → 该局 invalid，不算 pass；
- `door_camping_ratio > 10%` → 该局 invalid；
- 20 局中 invalid 局 > 0 → S3-C 不通过。

### 3.4 训练侧

- 修复环境后**重新训练**，不直接用旧 `ckpt_1501789` 的存活数字；
- 课程：先 1 敌 → 3 敌；先短时（15–30s）→ 60s；
- 每次 checkpoint 都跑“封门 + 卡门检测”的小 eval，防止再次 reward hacking。

---

## 4. 验收（未来修复）

- [ ] Arena 所有相邻门关闭/无效，玩家无法离开 `(11,84)`。
- [ ] 20 局 `room_escape_count=0`。
- [ ] 20 局 `door_camping_ratio < 10%`。
- [ ] `smp>=45s`、`det>=30s`、`det/smp>=0.75`，并且满足有效移动/交火约束。
- [ ] 固定 seed 房间、封门状态、录像、eval JSON 全部留证。

---

## 5. 当前动作（2026-12-17 更新）

- **旧结论保留**：S3-C 训练失败（卡门 + 门未关）；旧 53.5/59.9、41.8/55.4 均作废，不改写历史证据。
- **P3 ✅ / P4 ✅ 均完成**；固定 runtime 房间（ADR-050）✅ 实机验收通过——20×20 无门空房、3 敌交战、3 次独立启动 base/dims/玩家/3 敌 local 全一致、TCP 45s `arena_escape=0`、无 fallback。见 `docs/20-tasks/S3-fixed-arena.md` §8.2 + `artifacts/fixed_arena_live/20261217_1145_final/acceptance_summary.json`。
- **评估侧缺口（本次新发现）**：`eval_ppo.py` / `train_ppo.py` 的 `s3c_pass` 从未读 escape/camping，§3.3 要求的 `room_escape_count` / `door_camping_ratio` 不在 Python 评估链；C# `arena_escape` 只在日志（1s 限流）。此项不修，重训会重蹈假阳性覆辙。
- **重训按 ADR-051 执行**：C# additive room 字段进评估链 → 从零 100k 分块探路 → 20 局正式 eval（新 pass 判据含 `room_escape_count==0`）；固定房无门，camping 标 N/A。**重训尚未开始**。

---

## 6. 证据

| 内容 | 路径 |
|---|---|
| 5 局卡门快评 | `artifacts/ppo_fixedseed/s3_eval_fixedseed_5ep.json` |
| 5 局 session | `artifacts/ppo/sessions/20261130_213102_729010/` |
| 旧 S3-C 20 局 | `artifacts/ppo/s3_eval_v2_1501789.json` |
| 新房间 OOD 5 局 | `artifacts/ppo/s3_eval_ckpt_1501789_20261130_210408.json` |
| Arena 代码 | `game/EtgGym/Arena/ArenaController.cs`（`Setup`，约 255–304 行） |
| 诊断字段 | `game/EtgGym/Plugin.cs`（`room.IsSealed` 只读日志） |
| 固定房实机验收（环境漏洞已修复，2026-12-17） | `artifacts/fixed_arena_live/20261217_1145_final/acceptance_summary.json`（3 次独立启动一致 / 20×20 无门 / 3 敌 / TCP 45s `arena_escape=0`）；任务文档 `docs/20-tasks/S3-fixed-arena.md` §8.2 |
| 重训方案（含评估链修复） | `ADR-051` / `docs/00-status/NEXT.md`；未开始 |
