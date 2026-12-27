# S3 固定战斗房间（Fixed Arena）— 源码调研与实现任务

- **日期**：2026-11-30（调研）／2026-12-17（实现）
- **状态**：✅ **实机验收通过（2026-12-17 11:45，ADR-050）** — 3 次独立启动一致；截图 + TCP 45s smoke 通过；证据 `artifacts/fixed_arena_live/20261217_1145_final/acceptance_summary.json`；S3 重训解锁但本任务未启动 — 见 §5/§6/§8 实现与验收记录
- **关联**：`ADR-044`（方向）、`ADR-050`（实现/验收硬约束）、`docs/30-reports/S3-failure.md`、`docs/00-status/NEXT.md`、`docs/40-ops/RUNBOOK.md` §19
- **目标**：选完角色后，用快捷键进入一个**布局固定、无门、无障碍、无道具**的战斗房间；房间几何不随 run seed 变化，训练/评估都在这个房间里进行。

---

## 0. 一句话

不再使用 1-1 的 `Entrance` 房（它必然带可开启的门，导致卡门/跑隔壁房间）；改为在加载后**运行时追加一个固定空房间**，把玩家和 3 个 Bullet Kin 放进去。

---

## 1. 源码调查结果

### 1.1 对局启动 / 地图生成

调用链（反编译 `Assembly-CSharp.dll`）：

```text
Foyer / F4
  -> GameManager.LoadNextLevel()
  -> GameManager.LoadNextLevelAsync_CR(gld)
       -> DungeonDatabase.GetOrLoadByName(gld.dungeonPrefabPath)
       -> LoopDungeonGenerator.GenerateDungeonLayoutDeferred()
  -> Dungeon.Regenerate(cleanup)
       -> GetDungeonSeed()
            -> GameManager.Instance.CurrentRunSeed
            -> 若为 0 则随机；否则 InitializeForRunWithSeed(seed)
       -> GeneratePlayerIfNecessary()
       -> data.Apply(...)
       -> PlacePlayerInRoom(startRoom: data.Entrance)
```

关键事实：

- `GameManager.CurrentRunSeed` 在加载前设置即可固定 dungeon seed；现有 `ArenaController.StartFirstFloorFromFoyer()` 已经设置 `FixedRunSeed = 20261108`。
- `Dungeon.Regenerate` 总是把玩家放在 `data.Entrance`；`Entrance` 是随 seed/flow 生成的入口房，不是固定空房。
- `RoomHandler.SealRoom()` 存在，但它只关闭 `connectedDoors`；入口房本身仍带门、门框和外部房间，不能从根上消除“卡门/跑出去”。
- `Dungeon.AddRuntimeRoom(PrototypeDungeonRoom)` 可以在楼层生成后追加一个运行时房间；房间几何由传入的 `PrototypeDungeonRoom` 决定，不受当前 seed 影响。
- `GameManager.LoadCustomFlowForDebug` / `FlowDatabase` 只能加载现成 `DungeonFlow`；游戏里没有“单个空战斗房”的 flow，自己造 flow 资产成本更高。

### 1.2 角色生成

调用链：

```text
CharacterSelectController.OnSelectedCharacter()
  -> GameManager.PlayerPrefabForNewGame = selected prefab
Dungeon.Regenerate()
  -> GeneratePlayerIfNecessary()
       -> Instantiate(GameManager.PlayerPrefabForNewGame)
       -> GameManager.RefreshAllPlayers()
```

关键事实：

- 角色由选人界面通过 `PlayerPrefabForNewGame` 决定；`Dungeon` 只在生成时实例化它。
- 现有 `ArenaController` 只接受 Pilot（`PlayableCharacters.Pilot`），并已有 `ForcePilotAtCharacterSelect()` / `StartFirstFloorFromFoyer()`。
- 不要运行时换角色（`ClearPrimaryPlayer` + 换 prefab 曾导致枪/手挂点损坏，ADR-014）；固定角色应继续走正常选人流程。

### 1.3 房间资产扫描（找“空房间”）

用 UnityPy 读取 `EtG_Data\StreamingAssets\Assets`：

| 来源 | 房间 | 尺寸 | 内部障碍 | 道具/事件 | 结论 |
|---|---|---:|---|---|---|
| `shared_auto_001` | `BossDoorMimicRoom01` | 46×33 | **无**（仅边框墙） | 1 个敌人对象 + 2 个事件 | 清理后可作为空房，但偏大 |
| `shared_auto_001` | `GatlingGullRoom02` | 38×27 | **无**（仅边框墙） | 34 个道具 + 2 个事件 | 清理后可用，但偏大 |
| `shared_auto_001` | `BossStatuesRoom01` | 34×25 | 无 | 0 个道具 | 无边框墙，不适合直接当封闭房 |
| `flows_base_001` | `Test Phantom Room 1/2/3/4` | 8×8–16×16 | 有内部墙 | 0 个道具 | 不满足“无障碍” |

结论：**没有现成的“小尺寸 + 有完整边框 + 无内部障碍 + 无道具/事件”房间资产**；最干净的做法是运行时构造一个自定义 `PrototypeDungeonRoom`。

---

## 2. 推荐方案：运行时构造固定空房

### 2.1 房间几何

构造 `20×20` 的 `PrototypeDungeonRoom`：

- 外圈 1 格 `CellType.WALL`；
- 内部 18×18 全部 `CellType.FLOOR`；
- `exitData.exits` 为空（不生成任何门）；
- `pits / placedObjects / placedObjectPositions / additionalObjectLayers / eventTriggerAreas / roomEvents / paths / rectangularFeatures` 全部清空；
- `category = NORMAL`；
- `usesProceduralDecoration = false`、`allowFloorDecoration = false`、`allowWallDecoration = false`、`usesProceduralLighting = false`；
- 每个 cell 的 `appearance = new PrototypeDungeonRoomCellAppearance()`（避免 `WriteRoomData` 空引用）。

`Dungeon.AddRuntimeRoom(prototype)` 会：

- 在 `data.Width + 6` 处扩展 tilemap；
- 写入房间数据、构建墙/地板；
- 注册到 `Dungeon.data.rooms`；
- 该房间没有 `connectedDoors`，所以没有门可卡、也没有门可跑。

### 2.2 启动流程（选人后）

建议继续复用现有 F4 路径，减少新交互：

```text
选人完成（Pilot）
  -> F4 / 新快捷键
  -> StartFirstFloorFromFoyer()
       -> CurrentRunSeed = 20261108
       -> 加载 1-1（只作为 Dungeon 场景/基础楼层）
  -> 等待 Dungeon.IsGenerating == false
  -> EnsureFixedArena()
       -> 构造 20×20 PrototypeDungeonRoom
       -> Dungeon.AddRuntimeRoom(prototype)
       -> 缓存 _fixedArenaRoom
  -> TeleportToFixedArena()
       -> player.transform.position = 房间中心
       -> player.Reinitialize()
       -> player.ForceChangeRoom(_fixedArenaRoom)
       -> room.visibility = CURRENT
       -> room.SetRoomActive(true)
       -> room.PlayerEnter(player)
       -> MainCameraController.ForceToPlayerPosition(player)
  -> Spawn 3 Bullet Kin（固定偏移）
  -> 清空 base floor 的旧敌人/子弹（避免干扰）
  -> 进入训练/评估
```

> 如果希望完全避免“先加载 1-1 再追加房间”的中间状态，也可以后续改成加载一个固定的 `Base_Castle`/`tt_castle` 场景；但第一版先复用现有 F4 路径，验证 runtime room 本身。

### 2.3 `ArenaController` 需要改的地方

当前 `ArenaController.Setup` 直接使用 `gm.Dungeon.data.Entrance`；需要改为：

- 增加 `private static RoomHandler _fixedArenaRoom;`
- `Setup()` 中优先 `EnsureFixedArena()`，然后使用 `_fixedArenaRoom`；
- `SoftReset()` 复用同一个房间，不重复 `AddRuntimeRoom`；
- `LogRoomInfo()` / wall cache 使用 `_fixedArenaRoom`；
- `IsInDungeon()` 不再只检查 `Entrance != null`，改为 `Dungeon.data.rooms.Count > 0`；
- 房间创建失败时 fallback：`BossDoorMimicRoom01` 清理后使用，或至少 `Entrance.SealRoom()`，并明确日志标记 `fixed_arena_fallback`。

### 2.4 评估约束

- 每步检查 `player.CurrentRoom == _fixedArenaRoom`；
- `connectedDoors.Count == 0` 作为房间创建成功的验收条件；
- eval JSON 继续写 `room_base` / `room_name` / `scope=fixed_room`；
- 若玩家离开房间（理论上不应发生），该局立即 invalid，`room_escape_count++`。

---

## 3. 验收标准（按 ADR-050 锁定；20 局 eval 已移到 S3 重训）

> 本任务只验"房间生成正确 + 3 敌交战 + canonical 可复现 + 短线不越界"；**20 局 `room_escape_count` 正式 eval 放到 S3 重训阶段**（用户确认拆分）。
> ADR-050 硬约束：随机 1-1 里按 F4 不算通过；fallback 房（46×33）不算 20×20 通过。

- [x] canonical F4（Foyer → seed 20261108 → 1-1 → 追加固定房）后日志有 `[fixed_arena] created ... connectedDoors=0 pits=0 placedObjects=0 roomEvents=0`；`fixed=True escape=0 fallback=none`。
- [x] 玩家出生在名义中心 cell `(10,10)`（local `(11.25,11.13)`），距四边 ≥ 5 格。
- [x] 3 个 Bullet Kin 正常生成并交战；无场景道具/障碍物/门。
- [x] 重启游戏 3 次（PID 13460 / 9232 / 11128），每次 canonical F4 后 `room_base=(263,6)` / `dims=(20,20)` / 玩家与 3 敌 local 一致可复现。
- [x] 随机 1-1 里按 F4 被拒绝并记 `fixed_arena_base_not_seeded`（代码实现；canonical 复验中未触发、不记失败）。
- [x] 30–60s 短线 smoke：TCP 45s / 1155 obs / 0 重连，`arena_escape=0`、敌人交战、玩家未离开房间。
- [x] 无 `QuickRestart`、无存档写入、无运行时换角色；fallback 未触发（触发即判主方案失败）。

---

## 4. 风险与回退

| 风险 | 处理 |
|---|---|
| `AddRuntimeRoom` 后 tilemap/相机/小地图异常 | 第一版只做房间+传送+敌人生成；异常记录日志，保留 `Entrance` fallback |
| `PrototypeDungeonRoom` 运行时构造空引用 | 所有 list 初始化；cell `appearance` 初始化；单元/实机各验一次 |
| 房间位置随 base floor 宽度变化 | 固定 `CurrentRunSeed`；eval 记录 `room_base`；房间几何本身固定 |
| 20×20 太小/太大 | 先 20×20；若 3 敌过挤再调 24×24，只改常量 |
| `RoomHandler.SealRoom` 对无门房间无意义 | 仍调用一次并记录 `IsSealed`，不作为主要手段 |

**回退顺序**：

1. runtime 20×20 空房（首选）；
2. `BossDoorMimicRoom01` 清理后 append；
3. `Entrance.SealRoom()` + 每步 `player.CurrentRoom` 校验（只作为临时兜底）。

---

## 5. 与现有文档的关系

- 本方案取代 `S3-failure.md` §3.1 的“封印入口房门”作为主方案；封门只保留 fallback。
- P3/P4 照常做；P4（启停/回放）是**最后一个插件任务**；P3/P4 完成后做本任务，再做 S3 重训。
- 不改变“不加硬房间守卫”的原则：`room_base`/`scope` 仍是软标记；固定房间只针对训练 Arena 的环境完整性。

---

## 5. 实现记录（2026-12-17，ADR-050）

**状态**：✅ C# 实现完成、Debug/Release 0 error 0 warning、DLL 已部署；✅ **实机验收通过（§8/§8.1/§8.2）**。

**改动文件**
- `game/EtgGym/Arena/ArenaController.cs`：
  - 新增 `_fixedArenaRoom` / `ArenaSize=20` / `ArenaCenterCell=10` / `IsFixedArenaReady` / `ArenaEscapeCount` / `FixedArenaFallback`。
  - `StartFirstFloorFromFoyer()` 加 canonical 标记与状态重置（seed `20261108`）。
  - `EnsureFixedArena()`：构造 20×20 `PrototypeDungeonRoom`（外圈 WALL / 内部 18×18 FLOOR / 空 exits/pits/objects/events / 每 cell 初始化 `appearance`），`Dungeon.AddRuntimeRoom()` 追加。**不调用 `OnAfterDeserialize()`**——见 §7 空引用修复。
  - `EnsureFallbackBossMimic()`：尽力而为，失败记日志走三级 `Entrance.SealRoom()`；走 fallback 写 `fixed_arena_fallback=<level>`，**不算 20×20 通过**。
  - `TeleportToFixedArena()`：清 1-1 门/敌/弹 + 传送 + 居中 + `visibility=CURRENT`/`SetRoomActive(true)`/`PlayerEnter`。
  - `ValidateArenaMembership()`：每步 `player.CurrentRoom == _fixedArenaRoom`，否则 `arena_escape++`（只日志/静态计数，**不改 obs schema**）。
  - `Setup()` 加 canonical 守卫（非 Foyer 起源拒绝 + `fixed_arena_base_not_seeded`）+ 三级 fallback；`SoftReset()` 复用固定房；`IsInDungeon()` / `LogRoomInfo()` 兼容固定房。
- `game/EtgGym/Plugin.cs`：`BuildObservation()` 开头调 `ValidateArenaMembership()`；F4 键位提示改为 "setup FIXED ARENA (Foyer -> 1-1 -> 20x20 runtime room)"。

**API 依据**（反编译 `decompiled/types/`，UTF-16LE，均已核实签名）
- `Dungeon.AddRuntimeRoom(PrototypeDungeonRoom, Action<RoomHandler>=null, LightGenerationStyle=FORCE_COLOR)`；
- `PrototypeDungeonRoom` 全局命名空间、`CellType` 在 `Dungeonator`；`Width/Height` setter 触发 resize（默认全 FLOOR）；`ForceGetCellDataAtPoint` 自动初始化数组；
- `WriteRoomData`→`StampAdditionalAppearanceData` 逐 cell 解引用 `appearance`，故每 cell 必须 `new PrototypeDungeonRoomCellAppearance()`；`exitData=new PrototypeRoomExitData()`；
- `SealRoom()` / `SetRoomActive(bool)` / `PlayerEnter(PlayerController)` / `ForceChangeRoom` 均存在。
- **无公开的"按房间名加载 prototype"API** → `BossDoorMimicRoom01` 二级 fallback 为尽力而为；主方案成功则不触发，不影响本次验收。

**编译与部署**
- Debug + Release：`0 error 0 warning`。
- 游戏进程确认关闭后部署 Release 到 `<游戏>\BepInEx\plugins\EtgGym\EtgGym.dll`；当前 `79872` bytes，SHA256 `8898197BB29371C47856AEADD3B49AB3BF2623C48283B0C335D1D6E31D4B5303`（空引用修复版）。
- 备份：`artifacts/deploy_backup/20261217_113010/`（修复前 `45C0300E…E2B71E6`）、`artifacts/deploy_backup/20261217_084534/`（固定房首版 `10F550EA…5986`）、`artifacts/deploy_backup/20261217_084104/`（固定房之前旧 DLL `72867B96…`，完全回滚用）。

**关键说明**：编译通过只证明 API 签名正确；`AddRuntimeRoom` 时序、cell 构造、传送能否 `PlayerEnter` 必须实机验证。

---

## 6. 实机验收（待用户执行，步骤见 RUNBOOK §19）

1. 关闭游戏 → 从选人界面选 **Pilot** → 进 **Foyer**。
2. 在 Foyer 按 **F4**（canonical 唯一入口）→ 等加载 1-1 → 自动追加 20×20 固定房并传送。
3. 收集 `<游戏>\BepInEx\LogOutput.log`，核对 §3 的关键行（缺一不可）：
   - `[fixed_arena] canonical start: seed=20261108 from Foyer`
   - `[fixed_arena] created base=(...) dims=(20,20) connectedDoors=0 pits=0 placedObjects=0 roomEvents=0`
   - `fixed= True escape= 0 fallback= none`
   - **不能出现** `fixed_arena_base_not_seeded` 或 `fixed_arena_fallback=...`。
4. 截图确认：空方房、玩家居中、3 个 Bullet Kin 交战、无门无障碍。
5. 重复关游戏重开 3 次，每次都从 Foyer 按 F4，确认 `room_base`/`dims`/玩家 local 一致。
6. 30–60 秒不动，确认日志 `arena_escape=0` 不增长（短线 smoke）。
7. 反例验证（可选但建议）：在随机 1-1 里按 F4，应被拒并记 `fixed_arena_base_not_seeded`，不记通过。

实机通过后：归档日志/截图 → 更新 STATE/NEXT 状态为 ✅ → 提交本任务的 C# 改动（`ArenaController.cs`/`Plugin.cs`，当前仍在工作区未提交）与说明文档。ADR-050 已于 `88a8341` 单独提交。

---

## 7. 首轮实机结果：主方案失败 → 根因修复（2026-12-17）

**现象**：用户按 canonical 路径（Foyer 选 Pilot → F4）进入，截图显示的是**圆形场地 + 中央祭坛雕像 + 火把**，不是 20×20 空房。

**日志铁证**（`<游戏>\BepInEx\LogOutput.log`，旧 DLL `45C0300E…`）：
- `[fixed_arena] canonical start: seed=20261108 from Foyer`（canonical 入口正确）
- `[fixed_arena] EnsureFixedArena FAILED: Object reference not set to an instance of an object`（主方案空引用）
- `[fixed_arena] fixed_arena_fallback=seal_entrance (NOT a 20x20 pass)`（6 次重试全部 fallback）
- `[S1-A] room tag ... name=Gungeon Entrance base=(11,84) dims=(20,20) ... fixed=False fallback=seal_entrance`（玩家留在 1-1 Entrance——即截图那个带雕像的旧房）

**判定**：ADR-050 的守卫按设计工作——fallback 触发即判主方案失败、不算 20×20 通过。这次**不是**验收通过，是实机暴露了实现 bug。

**根因**（反编译核实）：`EnsureFixedArena()` 构造完 room 后调了 `proto.OnAfterDeserialize()`。该方法读私有字段 `m_serializedCellType.Length`，而 `new PrototypeDungeonRoom()` 从未序列化，`m_serializedCellType` 为 `null` → `NullReferenceException`。此外该方法本会用 serialized 数组重建 `m_cellData`，即使不抛异常也会冲掉已设置的墙圈。实际上 `Width/Height` setter 已通过 `RecalculateCellDataArray→InitializeArray` 把全 room 填成 FLOOR + 初始化 appearance，无需再调 `OnAfterDeserialize()`。

**修复**：删除 `EnsureFixedArena()` 中的 `proto.OnAfterDeserialize();` 一行（保留 `UpdatePrecalculatedData()`，它只读已设置的 `name` 与 cellData）。未改 ADR、未改 obs schema、未改几何口径——纯 bug 修复。

**修复后动作**：Debug/Release 重编 0 错 0 警 → 备份修复前 DLL 到 `artifacts/deploy_backup/20261217_113010/` → 部署当前 DLL `8898197B…D4B5303`（哈希与编译产物一致）。

**待复验**：重新走 §6 步骤，重点确认日志出现 `[fixed_arena] created ... dims=(20,20) connectedDoors=0` 且**无** `EnsureFixedArena FAILED` / `fixed_arena_fallback`。若 `AddRuntimeRoom` 后续步骤（WriteRoomData/GenerateLightsForRoom）再抛异常，需按新堆栈继续定位。

---

## 8. 修复后首轮复验记录（2026-12-17 11:33，🟡 部分通过）

**证据**：`artifacts/fixed_arena_live/20261217_113350/LogOutput.log`（SHA256 `4EC069D4…C17`）、`evidence_summary.json`。部署 DLL 哈希仍为 `8898197B…D4B5303`。

**已证成**：
- canonical F4 出现 2 次：`[fixed_arena] canonical start: seed=20261108 from Foyer`。
- 2 次均创建成功：`base=(263,6) dims=(20,20) connectedDoors=0 pits=0 placedObjects=0 roomEvents=0`。
- 2 次均 `teleported center local=(11.25,11.13) currentRoom==True`；`room tag ... name=EtgGym_FixedArena_20x20 ... fixed=True escape=0 fallback=none`。
- 3 个 Bullet Kin 固定 local `(8.25,14.72)/(11.25,15.72)/(14.25,14.72)`；随后 HP 被敌弹从 3.0 打到 0，触发 `death intercepted` → `soft reset done ok=True hp=3.0/3.0`，证明敌人确实交战。
- 日志中**没有** `EnsureFixedArena FAILED`、`fixed_arena_fallback=...`、`fixed_arena_base_not_seeded`、`arena_escape=...`。

**未证成 / 不能判全通过**：
1. `canonical start` 只有 2 次，且属于同一游戏进程（进程启动 11:31:50），**不满足 §3 的“重启游戏 3 次”**。
2. 没有截图证据确认视觉上是无雕像/无障碍/无门的 20×20 空房。
3. 本轮没有 TCP 客户端连接（日志只有 TCP listening，无 client connected），因此 `ValidateArenaMembership()` 未在每个 obs step 被触发；`escape=0` 仅是静态快照，**30–60s 短线 smoke 的 arena_escape 口径尚未实测**。
4. 有两条非致命 Unity 噪音/风险：`PrototypeDungeonRoom must be instantiated using ScriptableObject.CreateInstance...`（当前用 `new`，功能未受影响）；一次 `IndexOutOfRangeException` 出现在 `Minimap.RevealMinimapRoomInternal → DungeonData.get_Item`（runtime room append 后），之后 room tag 仍固定，未中断交战。

**结论（11:33 时点）**：主方案（`OnAfterDeserialize` 空引用修复后）已实机跑通；固定房整体验收仍为 🟡，补齐重启/截图/TCP 三项后才能标 ✅ 并进入 S3 重训。

### 8.1 补齐证据（2026-12-17 11:40，TCP smoke + 截图）

**证据目录**：`artifacts/fixed_arena_live/20261217_1140_tcp_smoke/`（含 `LogOutput.after.log`、`echo_test.out`、两张截图、`evidence_summary.json`）。

- **截图**：用户确认两张截图——上/右墙可见，底墙可见，场地空旷、无雕像/门/道具，3 个 Bullet Kin 交战；左墙视觉未渲染但用户实测有碰撞阻挡，不能穿出。截图已归档并记 SHA256。
- **TCP 短线 smoke**：连 8765 跑 45s `--no-shoot`，`obs_count=1155`、`reconnects=0`、TCP client connected 1 次；日志 `arena_escape=` **0 条**，6 次 death intercepted + 6 次 soft reset ok，每次 room tag 仍 `fixed=True escape=0 fallback=none`。观察点玩家 x∈[266.938,280.313]、y∈[10.125,21.313]，全程在房界 x∈[263,283] / y∈[6,26] 内。
- **复现**：本轮进程 11:38:37 启动，2 次 canonical F4 仍为 `base=(263,6) dims=(20,20)`、玩家 local `(11.25,11.13)`、3 敌 local 一致；与 11:31:50 那次独立启动完全相同。合计 **2 次独立启动 × 2 次 canonical = 4 次一致**。

**重启口径**：用户选择严格满足 ADR-050，再做一次独立启动；结果见 §8.2。

### 8.2 第三次独立启动 → 验收通过（2026-12-17 11:45）

独立启动 PID `11128`（11:44:32），与前两次 PID `13460` / `9232` 不同。日志 `artifacts/fixed_arena_live/20261217_1145_final/LogOutput.log`（SHA256 `3D4B6AF1…E79A1`）：

- `canonical start` 1 次、`created` 1 次：`base=(263,6) dims=(20,20) connectedDoors=0 pits=0 placedObjects=0 roomEvents=0`；
- `teleported center local=(11.25,11.13) currentRoom==True`，`room tag ... fixed=True escape=0 fallback=none`；
- 3 敌 local `(8.25,14.72)/(11.25,15.72)/(14.25,14.72)`，与前两次完全一致；
- `fixed_arena_fallback` / `fixed_arena_base_not_seeded` / `arena_escape=` / `EnsureFixedArena FAILED` 均 0。

**最终判定**：3 次独立启动 × base/dims/玩家 local/3 敌 local 全部一致；截图 + TCP 45s smoke 已闭环；ADR-050 §3 全项通过。汇总证据 `artifacts/fixed_arena_live/20261217_1145_final/acceptance_summary.json`。固定房任务 ✅，**S3 重训解锁但本任务未启动**。
