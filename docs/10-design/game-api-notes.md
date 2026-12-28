# Enter the Gungeon S0 — 游戏 API 核实笔记

> 所有结论均来自本机 `EtG_Data\Managed\Assembly-CSharp.dll` 的 ILSpy 反编译，并在游戏内实测验证。
> 不要用 publicized 版 DLL 编译；运行时加载的是原版 DLL，私有成员必须用反射/Harmony。

## ADR-193 红霰攻击状态

本机 ILSpy 核对 AIAnimator.FacingDirection（身体）、AIShooter.GunAngle 与 Gun.CurrentAngle（枪身）、Gun.barrelOffset.position（世界坐标）。Gun.HandleAimRotation 以 +x 为零度，绕 z 轴旋转。[插件](../../game/EtgGym/Plugin.cs)读取 CurrentAngle。身体与枪身在红霰发弹前一拍非常接近，其他时刻可能不同。

ShootGunBehavior 在 PreFire 中等待 AIShooter.IsPreFireComplete。没有枪或动画也可能返回完成，因此先用 enemyPreFireAnimation、spriteAnimator 和 GetClipByName 检查前摇片段，再把未完成记为播放中。缺枪、枪口或有效角度返回 gun=null，缺动画时 prefire=null。Gun.IsFiring 在[三局采样](../20-tasks/adr177-curriculum.md#红霰开火线索实测)中无有效提前预警。AIActor 和 Projectile 的 GetInstanceID 可为负，按局使用，弹可能回池复用。

## 0. S0 关键结论（直接影响 S1）

| 发现 | 对 S1 的影响 |
| --- | --- |
| `usingForcedInput` / `forcedInput` / `ForceStartDodgeRoll` / `forceFire*` 可用 | 动作层直接用这套；**不做 ViGEmBus 虚拟手柄** |
| `StaticReferenceManager.AllProjectiles` 已由游戏维护 | 子弹观测**首选它**；Harmony 只留作交叉校验/兜底 |
| `forceAimPoint` 实际是 `Vector2?` | 协议、C#、Python 端统一用 `Vector2`；不要写 `Vector3` |
| 失焦时 `Time.timeScale = 0` | S1 用 watchdog `ForceUnpause`；**绝不能设 `PreventPausing=true`**（会禁用瞄准/射击） |
| Steam 默认 `F12` 是截图热键 | 训练/自动化不要依赖 F 键；改用配置文件或模式开关 |
| `QuickRestart` 可能写坏存档 | 训练禁用；S1 改用“房间软重置” |

> 一句话：内部 forced-input 路线成立，不需要虚拟手柄；剩余不确定性是通信层 + 固定房间软重置。

## 1. 环境与版本

| 项目 | 实测值 |
| --- | --- |
| 游戏路径 | `D:\steam\steamapps\common\Enter the Gungeon` |
| Steam App ID | 311690 |
| Steam buildid | 3829397 |
| 游戏内版本字符串 | **2.1.9**（日志 `Version: 2.1.9`；与“2.1.7”说法不一致，以实际安装为准） |
| Unity | 2017.4.27f1 |
| Mono / CLR | 2.0.50727.1433，x64 |
| BepInEx | 5.4.21.0（BepInExPack_EtG 5.4.2101） |
| Harmony | HarmonyX，随 BepInEx 5.4.21 提供（`0Harmony.dll`） |
| 插件目标框架 | net35 |
| 游戏 Managed 目录 | `EtG_Data\Managed` |

## 2. 程序集与命名空间

- `Assembly-CSharp.dll`
  - 全局命名空间：`GameManager`、`PlayerController`、`AIActor`、`Projectile`、`HealthHaver`、`BraveInput`、`GungeonActions`、`StaticReferenceManager`、`EnemyDatabase`、`EnemyDatabaseEntry`
  - `Dungeonator` 命名空间：`RoomHandler`（**不是**全局 `RoomHandler`）
  - `InControl` 命名空间：`PlayerActionSet`、`PlayerAction`、`PlayerTwoAxisAction`、`InputDevice` 等（InControl 1.6.17 被编进 Assembly-CSharp，不是独立 DLL）
- `Assembly-CSharp-firstpass.dll`：不含 InControl。

## 3. GameManager

```csharp
public class GameManager : BraveBehaviour
{
    public static GameManager Instance { get; }        // 懒加载；不要假设永不为 null
    public PlayerController PrimaryPlayer { get; }
    public PlayerController SecondaryPlayer { get; }
    public PlayerController[] AllPlayers { get; }

    public bool IsPaused { get; }
    public bool IsLoadingLevel { get; private set; }
    public bool IsFoyer { get; }
    public bool PreventPausing { get; set; }           // 陷阱：true 会让 AcceptingNonMotionInput=false，禁用瞄准/射击

    public void Pause();
    public void ForceUnpause();
    public void QuickRestart(QuickRestartOptions options = default(QuickRestartOptions));

    public bool InTutorial { get; set; }
}
```

注意：

- `QuickRestart()` 只能在已有 `PrimaryPlayer` 的对局/大厅里调用。**在主菜单调用会抛 NullReference 并卡在“载入中”**（本机已复现，已恢复存档）。
- **不要在对局中设 `PreventPausing = true`**。它会让 `PlayerController.AcceptingNonMotionInput` 变成 false，而瞄准和射击都在这个分支里；表现是“朝向锁死、不能射击”。本机已实测复现。
- `Time.timeScale == 0` 时游戏暂停，`PlayerController.Update` 会提前返回，所有输入注入都无效。用 `ForceUnpause()` + watchdog 处理，不要用 `PreventPausing`。

## 4. PlayerController

```csharp
public class PlayerController : GameActor
{
    public int PlayerIDX = -1;
    public bool IsPrimaryPlayer { get; }

    public Vector3 unadjustedAimPoint;        // 实际瞄准点（世界坐标）
    public Vector2? forceAimPoint;            // 强制瞄准点；注意是 Vector2?，不是 Vector3
    public bool usingForcedInput;             // true 时用 forcedInput 覆盖移动
    public Vector2 forcedInput;               // 归一化移动方向
    public bool forceFire;
    public bool forceFireDown;
    public bool forceFireUp;

    public bool ForceStartDodgeRoll(Vector2 vec);   // 直接触发翻滚，返回是否成功
    public bool ForceStartDodgeRoll();
    public bool IsDodgeRolling { get; }
    public DodgeRollState CurrentRollState { get; }

    public RoomHandler CurrentRoom { get; }
    public Gun CurrentGun { get; }
    public Gun CurrentSecondaryGun { get; }
    public bool IsFiring { get; }
    public void ChangeToGunSlot(int slotIndex, bool overrideGunLock = false);

    public PlayerInputState CurrentInputState { get; set; }
    public bool AcceptingAnyInput { get; }
    public bool AcceptingNonMotionInput { get; }

    // 继承自 GameActor
    public Vector2 CenterPosition { get; }
    // 继承自 BraveBehaviour
    public HealthHaver healthHaver;
}
```

实测结论：

- 移动：`usingForcedInput = true; forcedInput = dir;` 可以稳定控制移动。4 秒往返测试位移约 5.56 单位。
- 翻滚：`ForceStartDodgeRoll(Vector2.right)` 返回 `True`，`IsDodgeRolling == True`。
- 射击：`forceFireDown=true` 触发首次攻击，`forceFire=true` 持续，`forceFireUp=true` 结束。实测生成 1 个 `Projectile`。
  - 强制射击会绕过 `BraveInput` 的缓冲动作，日志里会出现 `BraveInput.ConsumeButtonDown/Up(): No action for Shoot was found`，不影响开火，但声音/日志很吵。
  - 纯躲避 Demo 不需要射击，建议不启用 `forceFire*`。
- 瞄准：`forceAimPoint = target;` 后 `unadjustedAimPoint` 会稳定等于 target；结束后设 `null` 恢复鼠标/右摇杆瞄准。

### ADR-135 翻滚输入与位移（2026-12-23，静态核对）

- [Plugin.ApplyTcpAction](../../game/EtgGym/Plugin.cs) 每次写入 `usingForcedInput=true` 和最新的 `forcedInput`。只在按钮从 0 到 1 且未翻滚时调用 `ForceStartDodgeRoll(Vector2)`，返回真才开始记录本次翻滚。滚动中按下也会更新 `_prevRoll`，落地后持续按住不会补触发。清理输入和发出零按钮的重置请求均会释放按钮。
- 本机 `PlayerController.cs:3778–3783` 的 `OnDodgedProjectile` 在碰撞前触发，仅凭滚动状态无法判定成功。`Projectile.cs:1794–1810` 在玩家受击框遇到动画无敌帧时跳过碰撞。[RollEvidence](../../game/EtgGym/RollEvidence.cs) 在玩家刚体的 `OnPreRigidbodyCollision` 检查 `PlayerHitBox`、`QueryInvulnerabilityFrame()`、弹主、碰撞开关和伤害，另用接触回调和 `OnRolledIntoEnemy` 记录撞敌。只读事件，不修改碰撞结果。记录仅覆盖 TCP 强制起滚。
- 本机 `PlayerController.cs:1708–1721,7091–7163` 显示起滚会保存方向，但普通翻滚的速度取决于输入路径。真人使用起滚时锁定的方向，强制输入使用当前 `forcedInput.normalized`。后续零向量会使翻滚自身的速度项归零，反向会改变该项的方向，击退等分量仍可产生位移。实机需比较轨迹，不能凭动画判定移动正确。
- 强制接口直接进入 `StartDodgeRoll`，仍检查方向、翻滚次数、飞行和定身。手动入口还有额外条件。`IsDodgeRolling` 排除 `AdditionalDelay`（见闪现结束路径）。TCP 的 `dodge_cd` 仅重复 `rolling` 的 0/1 值，`invuln` 取自 `!HealthHaver.IsVulnerable`，两者均不能给出实际剩余翻滚冷却时间。
- 本机 `AIActor.cs:1734–1750` 与 `PlayerController.cs:3830–3852` 显示，翻滚撞敌时可调用 `ApplyRollDamage`，同一滚中对同一敌人去重。玩家的接触伤害另由 `ReceivesTouchDamage` 和血量组件检查。两轮[实测](https://github.com/sangsang-aa/AI_dungeon/blob/6901133a0557a7c73aebfd0fb01a89148ae5538d/docs/30-reports/adr135-move-roll.md)均为敌人先掉 3 血，玩家 4 步后掉 0.5 血。
- `HealthHaver.cs:266–280,619–647,822–824,1347–1362` 显示，游戏检查动画无敌帧和受击保护，普通玩家伤害在此路径限制为至多 0.5，受击后可立刻进入保护期。TCP 的 `invuln` 是采样时状态，不能用受伤后的读数反推伤害结算前的状态。`rolling=True` 也不保证仍受翻滚保护。
- [固定房重置](../../game/EtgGym/Arena/ArenaController.cs#L356) 会传送再调用 `PlayerController.Reinitialize()`，本机该函数只重新初始化刚体和召回跟随者，未见显式结束翻滚。需测试局末正在翻滚时的下一次重置。

## 5. BraveInput / GungeonActions（InControl）

```csharp
public class BraveInput : MonoBehaviour
{
    public static BraveInput GetInstanceForPlayer(int id);
    public GungeonActions ActiveActions { get; }
    public bool IsKeyboardAndMouse(bool includeNone = false);
    public bool GetButtonDown(GungeonActions.GungeonActionType controlType);
    public bool GetButton(GungeonActions.GungeonActionType controlType);
    public bool GetButtonUp(GungeonActions.GungeonActionType controlType);
    public void ConsumeButtonDown(GungeonActions.GungeonActionType controlType);
    public void ConsumeButtonUp(GungeonActions.GungeonActionType controlType);
}

public class GungeonActions : PlayerActionSet
{
    public PlayerTwoAxisAction Move;          // Left/Right/Up/Down
    public PlayerTwoAxisAction Aim;
    public PlayerAction ShootAction;
    public PlayerAction DodgeRollAction;
    // ...
}
```

重要限制：

- `BraveInput.ActiveActions` 的 `PlayerAction` 值由 InControl 设备每帧 `PlayerActionSet.Update()` 驱动并 `Commit()`。没有公开的“写入动作值”API；直接改 `PlayerAction` 容易在下一次 `Update` 被覆盖。
- 因此 S0 没有走“直接注入 BraveInput 动作”的路线，而是使用 `PlayerController` 游戏自带的 forced-input 通道。它比 ViGEmBus 虚拟手柄更稳定、无驱动依赖，也不需要管理员权限。
- `GetInstanceForPlayer(player.PlayerIDX)` 的调用方式已确认可用，适合只读查询/输入设备判断。

## 6. AIActor / EnemyDatabase / Bullet Kin

```csharp
public class AIActor : BraveBehaviour
{
    public string EnemyGuid;
    public HealthHaver healthHaver;
    public RoomHandler parentRoom;

    public static AIActor Spawn(
        AIActor prefabActor,
        Vector2 position,
        RoomHandler source,
        bool correctForWalls = false,
        AwakenAnimationType awakenAnimType = AwakenAnimationType.Default,
        bool autoEngage = true);

    public static AIActor Spawn(
        AIActor prefabActor,
        IntVector2 position,
        RoomHandler source,
        bool correctForWalls = false,
        AwakenAnimationType awakenAnimType = AwakenAnimationType.Default,
        bool autoEngage = true);

    public void ForceDeath(Vector2 finalDamageDirection, bool allowCorpse = true);
}

public class EnemyDatabase : AssetBundleDatabase<AIActor, EnemyDatabaseEntry>
{
    public static EnemyDatabase Instance { get; }
    public static bool HasInstance { get; }
    public List<EnemyDatabaseEntry> Entries;
    public static AIActor GetOrLoadByName(string name);
    public static AIActor GetOrLoadByGuid(string guid);
}
```

**Bullet Kin 的实测标识：**

| 字段 | 值 |
| --- | --- |
| prefab 名 | `BulletMan` |
| EnemyGuid | `01972dee89fc4404a5c408d50007dad5` |
| 生成对象名 | `BulletMan(Clone)` |

生成/清除实测：

- `EnemyDatabase.GetOrLoadByName("BulletMan")` 返回 prefab。
- `AIActor.Spawn(prefab, player.CenterPosition + offset, room, true, AwakenAnimationType.Spawn, true)` 可生成并注册到当前房间。
- 生成 3 个后：`room.GetActiveEnemiesCount(All) == 3`，`RoomClear == 3`。
- `healthHaver.ApplyDamage(99999f, Vector2.zero, "EtgGym", CoreDamageTypes.None, DamageCategory.Unstoppable, true, null, true)` 可全部清除；1 秒后 `alive=0, roomAll=0, roomClear=0`。

### ADR-135 红色霰弹枪敌怪（2026-12-24 更正）

> 2026-12-24 用户更正，训练目标为**红色霰弹枪敌怪**。本机资源包中没有 `BulletShotgunMan_Red.prefab`，红色基础预制体为 `BulletShotgunMan`。2026-12-27 用户指定蓝霰仅用于 ADR-197 冻结泛化测试。

本机 `EtG_Data/StreamingAssets/Assets` 下只读解析 `enemies_base_001` 中的 EnemyDatabase 和预制体（2026-12-23 首次查证，2026-12-24 复核红色目标），以现有 BulletMan 校准字段，核对路径、AIActor 所属 GameObject 名、同一对象上的 EnemyGuid 及图鉴名称键。

| 预制体名 | EnemyGuid（生成用） | 图鉴名称键 | 说明 |
|---|---|---|---|
| BulletMan | `01972dee89fc4404a5c408d50007dad5` | `#BULLETGUNDEAD_ENCNAME` | 现有三敌 |
| **BulletShotgunMan** | `128db2f0781141bcb505d8f00f9e4d47` | `#SHOTGUNMAN_ENCNAME` | **红色霰弹枪敌怪（基础预制体，无 `_Red` 后缀）**；相关基础攻击脚本为 `BulletShotgunManRedBasicAttack1`，预制体数据中的显示名为 "Shotgun Man" |
| BulletShotgunMan_Blue | `b54d89f9e802455cbb2b8a96a31e8259` | `#SHOTGUNMANBLUE_ENCNAME` | ADR-197 冻结测试，按 GUID 生成，首局[日志](../../artifacts/adr197_mixed/run01/mixed/00/0/plugin.log)核对蓝霰实例及其弹源 |

目标路径为 `Assets/Data/Enemies/BulletShotgunMan.prefab`。用途更正（用户 2026-12-24）：加入红色霰弹枪敌怪是为了以必须执行翻滚才能应对的敌人提高翻滚探索与使用率；原“仅训练成功后做独立四敌测试”的安排作废。生成时用 `EnemyDatabase.GetOrLoadByGuid("128db2f0781141bcb505d8f00f9e4d47")`（或 `GetOrLoadByName("BulletShotgunMan")`），再核对预制体和生成实例的 `EnemyGuid`。阶段 1 实机（2026-12-24）首次生成验证：`AIActor.Spawn` 后 `EnemyGuid` 一致，初始 HP **30**（Bullet Kin 为 15）；在偏移 `(0,6)` 时实际落点 local `(11.25,17.91)`；约每 3.6 游戏秒发射一次 **5 弹扇形齐射**（Bullet Kin 为单发）；软重置后每次由 `ClearSpawned` 清除并重新生成。尚未参与训练。

## 7. Dungeonator.RoomHandler

```csharp
namespace Dungeonator
{
    public class RoomHandler
    {
        public enum ActiveEnemyType { RoomClear, All }

        public List<AIActor> GetActiveEnemies(ActiveEnemyType type);
        public void GetActiveEnemies(ActiveEnemyType type, ref List<AIActor> outList);
        public int GetActiveEnemiesCount(ActiveEnemyType type);
        public bool HasActiveEnemies(ActiveEnemyType type);

        public void AddSpecificEnemyToRoomProcedurally(
            string enemyGuid,
            bool reinforcementSpawn = false,
            Vector2? goalPosition = null);

        public bool IsSealed { get; }
        public Action OnEnemiesCleared;   // 字段，不是 event
        public void RegisterEnemy(AIActor enemy, bool ...);
        public void DeregisterEnemy(AIActor enemy, bool suppressClearChecks = false);
    }
}
```

注意：

- `GetActiveEnemies(ActiveEnemyType.All)` 返回的是内部 `activeEnemies` 列表本身（不是副本），遍历时不要边遍历边让敌人死亡/注销；需要复制时用 `new List<AIActor>(...)` 或 `GetActiveEnemies(type, ref outList)`。
- `RoomClear` 会过滤 `IgnoreForRoomClear` 的敌人（例如某些召唤物/炮台）。
- `StaticReferenceManager.AllEnemies` 是**全楼层**敌人，不是当前房间；当前房间请用 `player.CurrentRoom.GetActiveEnemiesCount(...)`。

## 8. Projectile / StaticReferenceManager

```csharp
public class Projectile : BraveBehaviour
{
    public virtual void Start();       // 内部 StaticReferenceManager.AddProjectile(this)
    public virtual void OnDespawned(); // 内部 Cleanup() -> RemoveProjectile
    protected override void OnDestroy(); // RemoveProjectile
    public void OnSpawned();           // 池复用时会再次调用 Start()

    public static float BaseEnemyBulletSpeedMultiplier { get; set; }
}

public static class StaticReferenceManager
{
    public static List<AIActor> AllEnemies;
    public static ReadOnlyCollection<Projectile> AllProjectiles { get; }
    public static event Action<Projectile> ProjectileAdded;
    public static event Action<Projectile> ProjectileRemoved;
}
```

实测结论：

- 游戏**自带** `StaticReferenceManager.AllProjectiles`，生命周期由 `Projectile.Start/OnDespawned/OnDestroy` 维护，可直接用于观测，不需要自己维护列表。
- **正式 RL 观测首选 `StaticReferenceManager.AllProjectiles`**；Harmony 只保留作交叉校验/兜底，不作为主数据源。
- 为了满足 E4 的 Harmony 验证，插件同时挂了 `Projectile.Start`、`OnDespawned`、`OnDestroy` 三个 postfix，维护 `HashSet<Projectile>`。
- 实测计数一致：`static=1, harmony=1, find=1`；累计 `added=94, removed=93`。
- `FindObjectsOfType<Projectile>()` 也能用，但每帧调用开销大，只适合调试/兜底。
- **清子弹时注意**：`SpawnManager.Despawn` 只把对象回池，**不保证调用** `Projectile.OnDespawned`；必须先显式 `p.OnDespawned()`，否则 `StaticReferenceManager.AllProjectiles` 会保留已回池子弹（S1-B 实测累积 9 个不消失）。

## 9. HealthHaver

```csharp
public class HealthHaver : BraveBehaviour
{
    public float GetCurrentHealth();
    public float GetMaxHealth();
    public void SetHealthMaximum(float value, ...);
    public void ForceSetCurrentHealth(float h);

    public bool IsAlive { get; }      // Health > 0 || Armor > 0
    public bool IsDead { get; }
    public bool IsVulnerable { get; set; }
    public bool PreventAllDamage;

    public void ApplyDamage(
        float damage,
        Vector2 direction,
        string sourceName,
        CoreDamageTypes damageTypes = CoreDamageTypes.None,
        DamageCategory damageCategory = DamageCategory.Normal,
        bool ignoreInvulnerabilityFrames = false,
        PixelCollider hitPixelCollider = null,
        bool ignoreDamageCaps = false);
}
```

玩家血量实测：`PrimaryPlayer.healthHaver.GetCurrentHealth()/GetMaxHealth()`，例如 `3.0/3.0`、`4.0/4.0`。

## 10. 已知坑

1. **Steam F12 截图热键**会截走 `F12`，游戏收不到；测试瞄准时改用其他键，或直接 `PostMessage` 到游戏窗口。训练/自动化**不要依赖 F 键**，改用配置文件或模式开关。
2. **失焦自动暂停**：游戏失去焦点时 `Time.timeScale` 变 0，所有注入失效。用 watchdog `ForceUnpause()` 处理；**不要设 `PreventPausing=true`**（会让 `AcceptingNonMotionInput=false`，瞄准/射击被禁用）。详见第 11 节。
3. **BepInEx 控制台**窗口会抢焦点，测试时建议隐藏/关闭 Console 或只写文件日志。
4. **主菜单调用 `QuickRestart()`** 会 NRE + 卡加载；只能在有 `PrimaryPlayer` 时调用。插件已加保护。**训练中禁用 `QuickRestart`**（可能写坏存档），S1 改用“房间软重置”。
5. **`forceAimPoint` 是 `Vector2?`**，不要按 `Vector3` 赋值；`unadjustedAimPoint` 才是 `Vector3`。
6. **publicized DLL 不能用于编译**：运行时是原版私有成员，直接访问会 `FieldAccessException`。编译用原版，私有成员用反射/Harmony。
7. 游戏实际版本字符串是 **2.1.9**，不是 2.1.7；Steam buildid 3829397 与之后无更新这一点一致。

## 11. 失焦暂停与无人值守（S1 必做）

### 现象

- 游戏失去焦点时（Alt-Tab、终端抢焦点、BepInEx 控制台打开）会调用 `Pause()`，`Time.timeScale` 变 0。
- `PlayerController.Update` 在 `GameManager.Instance.IsPaused` 时提前返回，移动/翻滚/射击注入全部无效。
- 这不是插件 bug，是游戏行为；无人值守训练必须处理。

### 禁止使用 `PreventPausing = true`

`PreventPausing` 的 setter 实际设置 `m_preventUnpausing`；而 `PlayerController.AcceptingNonMotionInput` 的条件是：

```csharp
(CurrentInputState == AllInput || CurrentInputState == NoMovement)
&& !GameManager.Instance.PreventPausing
```

所以设 `true` 会直接禁用瞄准/射击，表现为“朝向锁死、不能开火”。S0/S1 已实测复现。**不要用它防失焦暂停。**

### 正确实现

1. 保持 `PreventPausing = false`。
2. Watchdog（建议 0.5–1 秒一次，或在 `Update` 里每 N 帧）：

   ```csharp
   if (trainingMode && !gm.IsLoadingLevel && Time.timeScale <= 0.001f)
   {
       gm.ForceUnpause();
       Time.timeScale = 1f;
       // 记录次数、时间、当前房间/玩家状态
   }
   ```

   - 只在训练模式启用；不要和玩家主动暂停菜单打架。
   - 每次恢复必须写日志/上报，不能静默。
   - 恢复后确认 `BraveTime.DeltaTime` 正常，再继续发送动作。

3. 验收：**连续 10 分钟无人值守，`Time.timeScale` 不得为 0**；若发生暂停，watchdog 必须在 1 秒内恢复并留下记录。

### 失焦暂停的确切入口（2026-11-21 `ilspycmd -t GameManager` 反编译实证）

```csharp
// GameManager.OnApplicationFocus(bool)
public void OnApplicationFocus(bool focusStatus)
{
    if (!Application.isEditor && !MemoryTester.HasInstance)
    {
        if (!focusStatus && PrimaryPlayer != null && !PreventPausing && !m_loadingLevel && !m_paused)
        {
            Pause();
            GameStatsManager.Save();
        }
        m_applicationHasFocus = focusStatus;   // 必须保留这个赋值
    }
}
```

- **失焦暂停只走 `OnApplicationFocus(false)` → `Pause()`**；`m_applicationHasFocus` 私有字段默认是 true，setter `PreventPausing` 变化时在 `!m_applicationHasFocus && !m_loadingLevel && !m_paused` 下也会调 `Pause()`。
- **手动 Esc 暂停走输入系统直接调 `Pause()`，不经过 `OnApplicationFocus`**（ADR-029）。
- 因此根治补丁要拦 `OnApplicationFocus`，**不要拦 `Pause()`**——拦 `Pause()` 会连手动 Esc 一起废掉。
- 补丁跳过原方法时必须自己保留 `m_applicationHasFocus = focusStatus` 的赋值，否则焦点状态会不一致。
- `Pause()` → `PauseRaw()` → `BraveTime.RegisterTimeScaleMultiplier(0f, gameObject)`；`ForceUnpause()` → `BraveTime.ClearMultiplier(gameObject)`。

### 注意

- `Time.timeScale` 是全局的；游戏自身的 `BraveTime`/暂停系统也会改它。
- 不要用 `QuickRestart` 做重置；它可能写坏 `ActiveA.game`/`SlotA.save`。S1 用“房间软重置”：清敌人、清子弹、复位玩家坐标/血量/状态、重置房间敌人，不重新加载整局。

---

## S2 JSON v2 观测字段（2026-11-09）

- `player`：在 S1 字段上增加 `armor`（`HealthHaver.Armor`）、`blanks`、`coins`（`PlayerConsumables.Currency`）、`keys`（`KeyBullets`）、`curse`（`PlayerStats.StatType.Curse`）、`ammo/max_ammo`、`gun_id`（`Gun.PickupObjectId`）、`speed`、`reloading`、`dodge_cd`（当前 rolling 代理）、`invuln`、`vx/vy`、`is_firing`。
- `room`：`base_x/base_y/dims_x/dims_y` 来自 `room.area`；`walls` 是相对 base 的 1m 墙 cell 列表（含 2 格 margin，进入房间缓存一次）。
- `enemies[]`：增加 `vx/vy`（`specRigidbody.Velocity`）和 `radius`（`specRigidbody.UnitDimensions.x/2`）。
- `projectiles.items[]`：只包含 active 的敌方子弹（`Owner is AIActor`），`vx/vy = Direction * Speed`；过滤 `activeInHierarchy && isActiveAndEnabled`。
- `events.death_count`：`DeathGuard` 每次拦截 +1，进程内单调递增，不随 SoftReset 清零。
- Python：`obs.py` 将墙 cell 展开成 0.25m 子格；grid 玩家居中；scalars 20；rays 最近 8 颗敌弹。

## ADR-150 敌弹速度的实测限制

[Plugin.cs](../../game/EtgGym/Plugin.cs) 上报 `p.transform.position` 和 `p.Direction * p.Speed`，[RollEvidence.Start](../../game/EtgGym/RollEvidence.cs) 使用碰撞框中心与相同名义速度外推 0.4 秒。本机 `decompiled/types/Projectile.cs` 第 584–598、1065–1090 行显示非脚本弹的刚体速度还可能受局部时间和敌弹速度倍率影响，脚本弹需另查。ADR-149 双红房间的位移比稳定在约 0.625。未确认具体运行分支和倍率来源，不能假设所有敌弹相同。见[实测报告](https://github.com/sangsang-aa/AI_dungeon/blob/6901133a0557a7c73aebfd0fb01a89148ae5538d/docs/30-reports/adr150-roll-risk.md)。

## ADR-151 脚本弹与名义速度

2026-12-26 用本机 `ilspycmd -t` 核查 `EtG_Data/Managed/Assembly-CSharp.dll`，结合 [31 局物理复盘](https://github.com/sangsang-aa/AI_dungeon/blob/6901133a0557a7c73aebfd0fb01a89148ae5538d/docs/30-reports/adr151-observation-audit.md)。

- `BulletShotgunManRedBasicAttack1.Top` 的五发扇形弹方向相隔 6 度，脚本指定速度 5。`Brave.BulletScript.Bullet` 单独持有 Speed 和 Velocity，按脚本时间积分并提供 PredictedPosition。脚本时钟还受局部时间及敌弹倍率影响。
- `BulletScriptBehavior` 根据脚本预测位置和刚体当前位置差除以 BraveTime.DeltaTime 写刚体速度。`Projectile.Speed` 读取 m_currentSpeed，初始化会读取 baseData.speed，普通移动逻辑在 IsBulletScript 为真时跳过。旧插件两处均取 Direction × Speed，未记录脚本内部值。双红房观察到名义 8、实测约 5，与这种取值差异相符。尚未实机逐弹记录这几种字段的同帧值。
- `HealthHaver.IsVulnerable` 会检查动画保护帧。插件玩家 invuln 为该属性取反，起滚资格还检查 PreventAllDamage。插件 last_action_latency_ms 用收包至构建观测时的 UTC 时间差，运动用 Time.time。

## ADR-152 逐弹字段与生命周期

2026-12-26 核查本机 Assembly-CSharp.dll 的 ILSpy 输出及[三组实机记录](https://github.com/sangsang-aa/AI_dungeon/blob/6901133a0557a7c73aebfd0fb01a89148ae5538d/docs/30-reports/adr152-projectile-probe.md)。

- `StaticReferenceManager.ProjectileAdded/ProjectileRemoved` 可订阅对象注册和移除。对象池会重用引用。诊断启用时按添加事件递增编号，移除时删除映射，首次遇到未登记对象时补号。重置、断连和卸载清理订阅。只在同次采集中用编号关联。
- `Projectile.IsBulletScript` 用于标明脚本弹。`braveBulletScript` 激活时从 `BulletScriptBehavior.bullet` 读 `Velocity`、`Speed`、`TimeScale`、`ManualControl` 和 `DisableMotion`。刚体速度单独读取 `specRigidbody.Velocity`。诊断的 `local` 是弹主的 LocalTimeScale，`mult` 是 Projectile.EnemyBulletSpeedMultiplier。实测首张回执可能是零向量，红弹脚本标量仍为 5。
- 起滚记录玩家 HitboxPixelCollider 与子弹 PrimaryPixelCollider 的 UnitCenter 和 UnitDimensions。位置字段用 transform.position，二者中心并不完全重合。实际穿弹沿用 OnPreRigidbodyCollision 中的 PlayerHitBox、敌对弹及 QueryInvulnerabilityFrame 检查。诊断只记编号，不更改物理处理。

## ADR-153 逐弹速度实机复核

沿用上节 API 和碰撞时刻，[ShotVelocity.Read](../../game/EtgGym/ShotVelocity.cs) 在起滚和观测构建时读取同一组字段。实机单位局部、脚本和敌弹倍率下，普通弹沿用名义向量，红弹使用脚本向量并在 15 个弹帧用正标量和名义方向回退。游戏运行倍率为 2，位置预测使用游戏时钟差，不能再乘一次运行倍率。计时、数值精度与有效范围见[实机报告](https://github.com/sangsang-aa/AI_dungeon/blob/6901133a0557a7c73aebfd0fb01a89148ae5538d/docs/30-reports/adr153-velocity.md)。

## ADR-201 敌距和接触

2026-12-27 本机 ILSpy 核查。[插件快照](../../game/EtgGym/Plugin.cs#L2074)的位置取 GameActor.CenterPosition（本机 GameActor.cs 148–160），通常来自 HitboxPixelCollider.UnitCenter，缺失时回退到精灵或变换中心。SpeculativeRigidbody.HitboxPixelCollider 优先取有效的玩家或敌人受击框，UnitDimensions 则取 PrimaryPixelCollider 即 PixelColliders[0] 的尺寸。因此中心和半宽可能来自不同的框，原始 JSON 没有给出两个框的完整偏移与尺寸。敌人半径缺刚体时回退 0.5，速度回退零。玩家的 0.35 是 Python 近似。

AIActor.OnCollision（本机 AIActor.cs 1709–1757）在刚体碰撞下还检查目标、受击资格和其他条件，可能调用 ApplyDamage 与击退。PlayerController.ReceivesTouchDamage（808–824）也受角色状态影响。仅凭中心距或相邻回执不能判断某次掉血由接触造成。需要将实际碰撞双方、具体碰撞框、扣血事件与弹源分开记录。

## ADR-202 伤害调用顺序

2026-12-27 本机 ILSpy 静态核对，Assembly-CSharp.dll SHA256 为 `C6C0ECA9747651BBE3EEACEAB5E9F391C89E2A7DFB22A0D20F7034A42A9845C3`。以下为基类路径，尚未实测诊断补丁。

- **碰敌**　AIActor.OnCollision 1709–1757 在翻滚中可先对敌人 ApplyRollDamage，再判断玩家是否受接触伤害。对玩家 ApplyDamage 返回后还会击退。常规身体伤害为 Collision，黑化敌人用 BlackBullet，黑弹也能用相同类别。敌人掉血、玩家位移和类别均不能单独定源。[现有接触标记](../../game/EtgGym/RollEvidence.cs#L100)有两个写入点，预碰撞和 OnRolledIntoEnemy 共用一位。
- **弹**　Projectile.OnPreCollision 1790–1816 可以跳过动画无敌帧。OnRigidbodyCollision 1833–1842 传入玩家刚体和受击框。HandleDamage 2369–2437 普通分支在 ApplyDamage 返回后才调用玩家 OnHitByProjectile，即使扣血被拒也可能命中。s_delayPlayerDamage 可将处理移至 HandlePostCollisionPersistence 2318–2333，另有 HandleDelayedDamage 2486–2496 路径不发相同命中回调。按实际扣血调用编号关联，禁止拼接相邻事件。未确认这些延迟分支在当前房间启用。
- **扣血**　HealthHaver.ApplyDamage → ApplyDamageDirectional 550、597–734、804–825。无敌、无效受击框、零伤等可提前返回。护甲可吸收伤害并先触发血量变更通知。扣血、量化与限幅后 OnDamaged 给出剩余血、上限、伤害类型、类别、方向，没有弹或敌人编号。随后 OnHealthChanged，可能 Die。记录调用前血量和 OnDamaged 的剩余血，护甲另记。不能只在函数返回后读血，[死亡保护](../../game/EtgGym/Plugin.cs#L2370)可在此之前回填 1 心。死亡、回血、重置另行分段。
- **框和身份**　CollisionData 有池，GetInverse 会交换 My/Other 的刚体和 PixelCollider，立即按玩家侧复制 Contact、Normal、双方 CollisionLayer、UnitBottomLeft 和 UnitDimensions（格），不留对象引用。Projectile 1485–1492、2840–2896、2985–2987 显示销毁通知、回池、复用及 Owner 和 TrapOwner 清空路径。OnSpawned 内可能再调用 Start，不能双计。课程弹生成后才设 [TrapOwner](../../game/EtgGym/ProjectileCourse.cs#L214)，用 Owns 核实，普通敌弹当场取 AIActor 的实例号。首见缺少生命周期证据时不要补猜。

核验顺序与 [Python 离线契约](../20-tasks/adr202-damage.md)对应。本机可用 `ilspycmd --disable-updatecheck -t CollisionData $dll` 复查，替换类型名核对 PixelCollider 等字段。

## ADR-207 当前身体框和有效碰撞对

2026-12-27 本机 ILSpy，程序集散列同 ADR-202。用上面的命令替换类型名复查。

- CollisionLayer 0–3 依次为 PlayerHitBox、PlayerCollider、EnemyHitBox、EnemyCollider。CollisionLayerMatrix 的默认表允许玩家前两层与敌人后两层交叉。3469 的真实接触是 **1 对 2**。不能只取标为 Collider 的层，也不能默认每个框都可接触。
- SpeculativeRigidbody 299–370 的 PrimaryPixelCollider、HitboxPixelCollider、GroundPixelCollider 各自只选一个框。用 PixelColliders 全列表，并记录 HitboxPixelCollider 在其中的索引。GameActor.CenterPosition 148–160 的回退见 ADR-201。PixelCollider.UnitBottomLeft、UnitDimensions 为左下角和外框尺寸，按 16 像素一格。左下角加尺寸给几何上界，不能直接拿最后一个像素作上界。
- SpeculativeRigidbody.CanCollideWith 902–929 检查双方启用、CollideWithOthers、特定与临时例外。PixelCollider.CanCollideWith(PixelCollider) 332–371 另查启用、层矩阵、覆盖掩码与当前帧例外。PhysicsEngine 1547、1592、2658 起另有触发、幽灵例外和 LinearCast 等处理。采集端按当前刚体状态、双方幽灵例外和逐对检查筛选，排除触发框。只读调用，不触发物理运算。
- 外框近似不等价于像素级形状。PlayerController.OnPreRigidbodyCollision 3764–3828 还可能在闪现、幽灵、翻滚碰到可击杀敌人等情形跳过碰撞。未来禁用、例外到期、动画改框、敌人转向与伤害资格不由当前框保证。新敌人优先走 [通用接口](../20-tasks/adr207-collision.md)，额外机制必须有实测证据。

## ADR-209 引擎检测与候选预测的边界

本机程序集散列同 ADR-202。ILSpy 核对 PhysicsEngine.SingleCollision、PixelCollider.Overlaps、LinearCast。前者先排除移动范围内矩形不相交及双方不允许碰撞的情形，再按像素重叠或位移步进处理。Overlaps 可传相对整像素偏移，查 m_bestPixels。LinearCast 需给定 pixelsToMove，简化重载使用静态 m_stepList，结果来自对象池。它没有提供未来敌人轨迹、临时例外或受伤资格。当前采集复用引擎的有效框及配对，实际接触取 OnCollision 回执，未对实时对象调用候选 LinearCast。策略所见为框的连续运动近似。

## ADR-221 墙体碰撞的来源（2026-12-28 反编译核实）

> 本节及相关的物理引擎、碰撞层、墙框形状和角色碰撞框结论已汇总到专档 [引擎物理机制笔记](engine-physics-notes.md)，查找时优先看专档。

用 `ilspycmd -t PhysicsEngine` 反编译 `EtG_Data/Managed/Assembly-CSharp.dll` 核实。行号指该次反编译输出的行号，换版本可能变化。

- **墙不是按格子直接阻挡角色。** `PhysicsEngine.GetTile(int x, int y, tk2dTileMap tileMap, int layer, string layerName, DungeonData dungeonData)` 是私有方法（约 2846 行起）。它为每个地牢格子生成一个 `PhysicsEngine.Tile`，内含 `List<PixelCollider> PixelColliders`。角色的像素碰撞体与这些框碰撞，碰撞类型记为 `CollisionData.CollisionType.TileMap`。
- **图层名固定为 `Collision Layer`。** 物理引擎用 `BraveUtility.GetTileMapLayerByName("Collision Layer", TileMap)` 取图层（约 84、1220 行）。图块位置取自 `cellData.positionInTilemap`，不是格子坐标。
- **碰撞框由图块的精灵定义决定**，这是墙的范围与格子边界不重合的原因：
  - 图块 `IsTileSquare` 时生成一个 16×16 像素的框。
  - 否则由 `RegenerateFrom3dCollider(spriteDefinitions[id].colliderVertices, ...)` 按精灵的碰撞顶点生成，墙可以在格子外多出一截。
  - `cellVisualData.precludeAllTileDrawing` 的墙生成 16×16 的 `HighObstacle` 框。
- **顶部遮挡墙另有附加框。** 格子 `isOccludedByTopWall` 且斜墙类型为 `SOUTHEAST` 或 `SOUTHWEST` 时，额外生成 16×28 像素的 `EnemyBlocker` 框，`SOUTHEAST` 再加一条 `EnemyBulletBlocker` 线段。墙格上方的格子被顶部墙遮挡时，`GetTile` 改取上方格子的图块。
- **要按碰撞层筛选。** 同一个格子的框可能分属 `HighObstacle`、`EnemyBlocker`、`EnemyBulletBlocker` 等层。玩家只与层矩阵允许的层碰撞，见上文“ADR-209 引擎检测”。读取时用 `PixelCollider.CanCollideWith(CollisionLayer)` 逐个筛选，不能把全部框都当作墙。
- **与现有的身体框采集同理。** 框的位置和大小用 `PixelCollider.UnitBottomLeft` 与 `UnitDimensions`，按 16 像素一格换算，与 `BodyProbe.cs` 读取身体框的方式一致。
- **坑按格子类型判断。** `DungeonData.isPit(int x, int y)` 与 `isWall` 同样按格子类型返回，插件可照 `GetWallCells` 的做法发送坑格。坑是否也阻挡翻滚、是否影响子弹，尚未核实。

### 角色撞墙用的是哪个碰撞框（2026-12-28 实机核实）

- 角色有两个启用的非触发碰撞框：`PlayerHitBox`（层 0，子弹命中用）和 `PlayerCollider`（层 1，移动撞墙用）。`TerrainProbe` 按 `CanCollideWith(CollisionLayer.PlayerCollider)` 筛选墙框，对应的是层 1 的框。
- 飞行员层 1 的框尺寸为 **0.875×0.25** 格，相对 `player.x, player.y` 的中心偏移为 **(0, −0.5)**，也就是玩家中心位置的可占范围是 `dx ∈ [−0.4375, +0.4375]`、`dy ∈ [−0.625, −0.375]`。层 0 的命中框为 0.5×0.625，中心偏移 (0, 0)，**不参与撞墙**。
- 由实测墙框（固定房左内壁 x=1.0、右内壁 x=19.0、下墙顶 y=1.5、上墙底 y=19.0）推出角色位置的四边可达范围：1.4375 / 18.5625 / 2.125 / 19.375，与 `mpc.PILOT_LOW/HIGH` 的 1.438 / 18.563 / 2.125 / 19.375 最大相差 **0.0005 格**。
- 上下不对称的原因：碰撞框中心在角色位置下方 0.5 格，因此角色中心（`player.y`）可以进入上墙内沿以上 0.375 格，而头顶视觉伸进墙面不影响通行。路径预测不能用“以 `player` 位置为中心、半径 0.35 的圆”去判墙，必须按上述偏移矩形做碰撞（把墙框向外扩 `dx`/`dy` 区间后判断点是否落入）。证据见 `artifacts/adr221_real_rooms/terrain03/`（不进 Git）。

读取方式有两种，未实现的另一种是在插件里自行生成：用 Harmony 的反射调用私有方法 `GetTile`，逐格取框；或在插件里按上述规则自行生成框。前者与引擎完全一致，推荐前者。`PixelCollider` 与 `SpeculativeRigidbody` 的源码中没有任何对 Unity `Collider2D` 的引用，TK2D 为图块生成的 `EdgeCollider2D` 不参与角色碰撞。
