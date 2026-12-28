# 游戏底层引擎与碰撞机制笔记

2026-12-28 整理 · 适用于 Enter the Gungeon 2.1.9（Steam build 3829397，Unity 2017.4.27f1，Mono x64）· ADR-221

本文集中记录通过 ILSpy 反编译和实机测量核实过的**引擎底层机制**，避免每次重新反编译查找。与具体任务接口的约定仍见 [游戏 API 笔记](game-api-notes.md)；插件实现入口见 [代码地图](code-guide.md)。

## 一、怎样重新查游戏代码（不要凭记忆猜）

游戏逻辑程序集：`D:\steam\steamapps\common\Enter the Gungeon\EtG_Data\Managed\Assembly-CSharp.dll`

反编译工具：`C:\Users\zh180\.dotnet\tools\ilspycmd.cmd`（若该路径不在当前 shell 的 PATH 中，用全路径）。

```bash
I="C:/Users/zh180/.dotnet/tools/ilspycmd.cmd"
DLL="D:/steam/steamapps/common/Enter the Gungeon/EtG_Data/Managed/Assembly-CSharp.dll"

# 列出所有类名（约 1-2 分钟），按名字检索
"$I" --disable-updatecheck -l c "$DLL" | grep -i "TileMap\|Collider"

# 只反编译某一个类型（快，几十秒），嵌套类型用 + 号，如 PhysicsEngine+Tile
"$I" --disable-updatecheck -t PhysicsEngine "$DLL" > PhysicsEngine.cs
"$I" --disable-updatecheck -t PixelCollider "$DLL"
```

注意：

- 仓库外的本地目录 `decompiled/types/` 只有 49 个类型，**不包含** `PhysicsEngine`、`PixelCollider` 和图块类；这些要用上面的命令从 DLL 现取（`decompiled/` 不入库）。
- `PhysicsEngine.cs` 中含 `\000` 空字节，文本工具读取时建议先 `tr -d '\000'` 或按行切片输出。
- 下文提到的行号指 2026-12-28 这次反编译输出的大致位置，仅供定位，换游戏版本后会变，以方法名为准。

## 二、物理引擎不是 Unity 2D 物理

- 角色与墙、角色与角色的碰撞**不使用 Unity 的 `Collider2D` / `Physics2D`**。TK2D 图块系统虽然也会生成 `EdgeCollider2D`（`tk2dRuntime.TileMap.ColliderBuilder2D`），但角色的移动碰撞完全不走它。
- 角色与敌人用 `SpeculativeRigidbody` 和一组 `PixelCollider`（像素碰撞框，轴对齐矩形）。物理模拟由游戏自己的 `PhysicsEngine` 推进。
- 位置单位：内部像素以 16 像素为 1 格（1 个地牢格子），换算到代码里的浮点坐标时除以 16。以下所有 `Unit*` 属性都是“格”为单位。

## 三、碰撞层枚举（已实机验证前两项编号）

`CollisionLayer`（全局命名空间，不在 `Dungeonator` 下）按顺序编号 0 到 16：

| 值 | 名称 | 作用（已核实的部分） |
|---:|---|---|
| 0 | `PlayerHitBox` | 角色受弹命中框。飞行员在层 0 的框实测尺寸 0.5×0.625，中心偏移 (0,0) |
| 1 | `PlayerCollider` | 角色移动撞墙框。飞行员在层 1 的框实测尺寸 0.875×0.25，中心在 `player.y` 下方 0.5 格 |
| 2 | `EnemyHitBox` | 敌人受弹命中框 |
| 3 | `EnemyCollider` | 敌人移动碰撞框 |
| 4 | `Projectile` | 子弹 |
| 5 | `LowObstacle` | 低障碍（不挡子弹或部分挡） |
| 6 | `HighObstacle` | 高墙障碍 |
| 7 | `Pickup` | 拾取物 |
| 8 | `BulletBlocker` | 子弹阻挡 |
| 9 | `EnemyBlocker` | 挡敌人移动（例如顶部墙对下方格子的附加框） |
| 10 | `PlayerBlocker` | 挡玩家移动 |
| 11 | `MovingPlatform` | 移动平台 |
| 12 | `BulletBreakable` | 可击碎的物体 |
| 13 | `BeamBlocker` | 光束阻挡 |
| 14 | `TileBlocker` | 图块阻挡 |
| 15 | `EnemyBulletBlocker` | 挡敌弹（部分顶部墙斜角处由引擎生成线段） |
| 16 | `Trap` | 陷阱 |

层与层之间能否碰撞由游戏的层矩阵决定，代码里用 `PixelCollider.CanCollideWith(CollisionLayer otherLayer)` 判断（返回布尔值）；两个刚体之间还要检查 `SpeculativeRigidbody.CanCollideWith` 和幽灵碰撞例外 `IsGhostCollisionException`（`BodyProbe.cs` 的 `body_pairs` 就是这么筛出来的）。

## 四、`PixelCollider` 的坐标与字段

以下来自反编译 `PixelCollider`：

- `UnitBottomLeft`：`Min.ToVector2() / 16f`，即左下角，单位为格。**对墙体图块框和角色刚体框都是世界坐标**，不是相对某个父物体的局部偏移（角色刚体的框在移动时会跟着刚体 `Position` 走）。
- `UnitDimensions`：`Dimensions.ToVector2() / 16f`，即宽高（格）。矩形的中心 = `UnitBottomLeft + UnitDimensions / 2`。
- `UnitCenter`：框中心（格）。
- 常用过滤条件：一个框真正参与实体碰撞当且仅当 `Enabled && !IsTrigger && Width > 0 && Height > 0`（对应 `BodyProbe.cs` 的 `Solid`）。

**坐标原点换算**：插件观测里 `room.base_x, room.base_y` 是房间基点 `room.area.basePosition`（地牢格子坐标），`player.x, player.y` 是世界坐标（飞行员约等于其 `body_center`）。因此：
- 房内坐标 = 世界坐标 − `base_x`（或 `base_y`）。
- 角色碰撞框相对角色观测位置的偏移：`(box.min_local - player_local)`，不要假定它以 `player.x, player.y` 为中心。

## 五、墙体碰撞框是怎么生成的

墙体不在格子边界上直接挡人。引擎为每个地牢格子准备一个 `PhysicsEngine.Tile`，里面是一个 `List<PixelCollider>`。

### 生成入口：`PhysicsEngine.GetTile`（私有方法）

签名（参数顺序和类型必须完全一致，否则反射找不到）：

```
PhysicsEngine.GetTile(int x, int y, tk2dTileMap tileMap, int layer, string layerName, DungeonData dungeonData) -> PhysicsEngine.Tile
```

- `x, y` 是**地牢全局格子坐标**（即 `dungeonData.cellData[x][y]` 的下标），不是房间局部坐标，也不是 `positionInTilemap`。
- 物理图块： `PhysicsEngine.Instance.TileMap`（`tk2dTileMap` 类型）。
- 图层序号与名称：图层名固定为 `"Collision Layer"`，序号用 `BraveUtility.GetTileMapLayerByName("Collision Layer", map)` 取得。
- 私有方法调用方式（插件里用 Harmony 的 `AccessTools`，已验证可用）：

```csharp
var mi = AccessTools.Method(typeof(PhysicsEngine), "GetTile", new[] {
    typeof(int), typeof(int), typeof(tk2dTileMap), typeof(int), typeof(string), typeof(DungeonData)
});
object tile = mi.Invoke(PhysicsEngine.Instance, new object[] { wx, wy, map, layer, "Collision Layer", dungeonData });
// tile.PixelColliders 为 List<PixelCollider>
```

`GetTile` 内部行为（反编译核实）：

- 格子超出 `m_cachedDungeonWidth/Height` 或 `cellData[x][y] == null` 时返回 `null`。
- 每个格子的结果缓存在 `CellData.CachedPhysicsTile`（标志 `HasCachedPhysicsTile`），同一格子多次调用返回同一对象。
- **被顶部墙遮挡的墙格可能借用上方格子的图块**：若当前格 `type == WALL` 且上方一格 `isOccludedByTopWall` 且斜墙为 `SOUTHEAST` 或 `SOUTHWEST`，直接返回 `GetTile(x, y+1, ...)` 的结果。所以采集时**不能只遍历 `isWall` 为真的格子**，地板格或相邻格也可能挂着有效碰撞框。
- 基础图块位置：`pixelPosition = tileMap.transform.position + (x, y) * tileSize`（转为像素坐标）。每个框生成后设置 `box.Position = pixelPosition`，所以 `UnitBottomLeft` 是绝对世界坐标。
- 框的具体形状分四类：
  1. 图块精灵 `IsTileSquare == true`：16×16 像素（1×1 格）方框，从格子左下角起。
  2. 否则：按 `spriteDefinitions[id].colliderVertices` 调 `RegenerateFrom3dCollider` 生成。精灵定义里怎样画顶点，碰撞框就怎样长——可能偏离格子边界、只占格子的一部分。固定房底部出现的“高 0.5 格的长条”就是这么来的。
  3. 若该格图块 id 为负（没有图块）且 `cellData.cellVisualData.precludeAllTileDrawing && type == WALL`：生成 16×16 的 `HighObstacle` 框。
  4. 若 `cellData.isOccludedByTopWall` 且非前厅（`!GameManager.Instance.IsFoyer`）且斜墙为 `SOUTHEAST/SOUTHWEST`：额外附加 `EnemyBlocker`（16×28 像素，位于格子下方偏移 `(0, -16)` 像素处）以及 `EnemyBulletBlocker` 线段、`HighObstacle` 线段等框。

因此，**从 `tile.PixelColliders` 取框时必须逐个筛选**：

1. `box != null && box.Enabled && !box.IsTrigger && box.Width > 0 && box.Height > 0`；
2. `box.CanCollideWith(CollisionLayer.PlayerCollider)`（与玩家撞墙层相冲）。

只挡敌人（`EnemyBlocker`）或只挡敌弹（`EnemyBulletBlocker`）的框必须排除。插件的 `TerrainProbe.cs` 已按此规则实现。

## 六、格子类型与坑

`Dungeonator.CellType` 枚举：`WALL = 1, FLOOR = 2, PIT = 4`。

`DungeonData`（通过 `GameManager.Instance.Dungeon.data` 取得）的方法：

- `isWall(int x, int y)`：越界返回 `false`；格子为 `null` 或 `type == CellType.WALL` 时返回 `true`。**坐标是世界格子坐标**。重载 `isWall(IntVector2)` 在反编译中只见返回 `false` 的分支，建议统一用两个 `int` 的重载。
- `isPit(int x, int y)`：坐标在世界格子内且有效（`CheckInBoundsAndValid`）、`cellData` 非空且 `type == CellType.PIT` 时返回 `true`；越界返回 `false`。
- 坑格在 Python 端的局部坐标：`(wx - room.base_x, wy - room.base_y)`，表示该坑格的左下角格子坐标，占地 `[gx, gx+1] × [gy, gy+1]`。
- 尚未核实：坑是否阻挡翻滚（很多游戏允许滚过坑）、坑是否挡子弹、落入坑里的判定与伤害。首版特征把坑当作不可行走区域处理，第二步实测需观察。

## 七、固定房实机验证数值（可直接用于离线回归）

来源：`terrain_probe=1` 在 20×20 固定房的实机观测（`artifacts/adr221_real_rooms/terrain03/`）。房间尺寸 20×20，墙框覆盖房间基点外扩 2 格的范围（局部 x, y ∈ [−2, 22)）：

- 墙体框总数 **270**：其中 **252** 个 1×1 格方框（对应 24×24 外环减 18×18 内部，共 252 个墙格，`room.walls` 也是 252 个），外加 **18** 个 `1.0 × 0.5` 格的框（位于局部 `y = 1.0`，`x = 1..18` 每个整数格一个）。
- 各方向内壁位置（房内局部坐标）：
  - 左墙：框占据 `x ∈ [−2, 1]`（三列满格），内壁 **x = 1.0**。
  - 右墙：框占据 `x ∈ [19, 22]`（三列满格），内壁 **x = 19.0**。
  - 下墙：行 `y ∈ [−2, 1]` 是满高方框（顶到 y = 1.0），第 1 行另有 18 个 `[x, 1.0, 1.0, 0.5]` 半高框，所以下墙最高顶面在 **y = 1.5**。
  - 上墙：框占据 `y ∈ [19, 22]`（三行满格），下沿（内壁）**y = 19.0**。
  - 坑格数量：0。
- 飞行员 `PlayerCollider`（层 1）框相对 `(player.x, player.y)` 的偏移：横向 `[−0.4375, +0.4375]`，纵向 `[−0.625, −0.375]`（即中心偏移 `(0, −0.5)`，半宽 0.4375、半高 0.125）。
- 用上述墙框按 Minkowski 外扩推出的角色位置四边极限：`left = 1.0 + 0.4375 = 1.4375`，`right = 19.0 − 0.4375 = 18.5625`，`bottom = 1.5 + 0.625 = 2.125`，`top = 19.0 + 0.375 = 19.375`。
- 对照 `mpc.py` 里实测常量 `PILOT_LOW = [1.438, 2.125]`、`PILOT_HIGH = [18.563, 19.375]`：最大差 **0.0005 格**。其中 `top = 19.375 > 19.0` 不是错误，而是因为角色撞墙框在重心下方 0.5 格，角色中心可以伸进上墙内沿上方。

## 八、对本项目观测和特征的直接影响

1. **弹与角色的距离**：`projectile` 的 `radius` 与角色间隙仍按原有公式，但角色受弹命中用的是层 0 的 0.5×0.625 框，撞墙用的是层 1 的 0.875×0.25 框，两者不是一个框。
2. **路径撞墙预测**：不能再用“以 `player` 位置为中心的圆半径 0.35 + 矩形裁剪”。正确做法是把墙框按角色层 1 框的偏移外扩（得到禁止角色位置点落入的轴对齐矩形），再做线段行进和贴墙滑行。
3. **真实房间的墙框包含门窗洞口、凹角、顶部墙突出等形状**，天然包含在引擎逐格生成的框里，不需要 Python 再猜门或转角。
4. **协议开关**：重置包带 `"terrain_probe":1` 时，`room` 里附加 `wall_boxes`（`[x, y, w, h]`，房内局部坐标，保留三位小数）和 `pits`（`[[gx, gy], ...]`，房内局部格子坐标）。同一房间按 `(room 引用, basePos, dims)` 缓存，跨房间自动重采。旧请求不带这两个字段，旧录像的解析不受影响。
