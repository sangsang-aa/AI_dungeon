# S2：观测 v2 + Reward v1

> 本页保留 S2 当时的栅格观测与奖励验收。固定房走滚策略的现有输入、逐敌观测设计与诊断回执见 [ADR-199 观测与回执框架](../10-design/code-guide.md#观测与回执框架)。

> 状态：✅ 完成（2026-11-09；v2 600s TCP、10 局随机基线、grid 预览均通过）  
> 上游：`docs/00-status/NEXT.md`  
> 目标：把 MVP obs 换成 `grid 7×64×64 + scalars 20 + rays 32`，加 reward v1，跑通随机基线。  
> 不做：PPO、射击训练、清房、导航、AutoBoot。  
> 已实现：C# JSON v2、Python `obs.py`/`env.py`、`baseline_random.py`。  
> 已修复：重置时清空枪/手渲染 override（`ToggleGunRenderers(true, "")`），避免复活后枪贴图隐藏。

---

## 0. 当前 MVP 的限制

当前 `EtgGymEnv` 只有：

```text
player  (5,)   = x, y, hp, max_hp, rolling
enemies (3,5)  = x, y, hp, max_hp, alive
counts  (4,)   = room_all, room_clear, projectiles, enemy_projectiles
reward = 0
```

问题：

- 看不到子弹位置/速度，学不会躲避。
- 看不到墙，学不会走位。
- 没有死亡事件：`DeathGuard` 会把 HP 拉回 1，`hp <= 0` 可能永远观察不到。
- 没有护甲/弹药/冷却等标量。

---

## 1. C# 观测 v2（JSON）

### 1.1 顶层

```json
{
  "version": 2,
  "seq": 1234,
  "time": 12.34,
  "player": { "...": "..." },
  "room": {
    "base_x": 40,
    "base_y": 70,
    "dims_x": 20,
    "dims_y": 20,
    "walls": [[0, 0], [1, 0]],
    "enemies": [ { "...": "..." } ]
  },
  "projectiles": { "count": 1, "enemy": 1, "items": [ { "...": "..." } ] },
  "events": { "death_count": 0 }
}
```

### 1.2 player

| 字段 | 类型 | 说明 | 待核实 |
|---|---|---|---|
| `x`, `y` | float | `CenterPosition` | 已实测 |
| `hp`, `max_hp` | float | `healthHaver` | 已实测 |
| `armor` | float | `healthHaver.Armor` | 已实测 |
| `rolling` | bool | `IsDodgeRolling` | 已实测 |
| `vx`, `vy` | float | `specRigidbody.Velocity` | 已实测 |
| `speed` | float | 速度模长 | 已实测 |
| `ammo`, `max_ammo` | float | `CurrentGun` | 已实测 |
| `gun_id` | int | `CurrentGun.PickupObjectId` | 已实测 |
| `reloading` | bool | `CurrentGun.IsReloading` | 已实测 |
| `dodge_cd` | float | 翻滚代理值（rolling=1） | 近似 |
| `invuln` | bool | `!HealthHaver.IsVulnerable` | 已实测 |
| `is_firing` | bool | `PlayerController.IsFiring` | 已实测 |
| `blanks`, `coins`, `keys`, `curse` | float | `Blanks` / `PlayerConsumables` / `PlayerStats.Curse` | 已实测 |

### 1.3 room

| 字段 | 类型 | 说明 |
|---|---|---|
| `all`, `clear` | int | 房间敌人计数 |
| `sealed` | bool | `RoomHandler.IsSealed` |
| `cleared` | bool | `clear == 0` |
| `floor` | int | `GameManager.CurrentFloor` |
| `room_type` | string | `PrototypeRoomCategory`（如 `ENTRANCE`） |
| `base_x`, `base_y` | int | `room.area.basePosition` |
| `dims_x`, `dims_y` | int | `room.area.dimensions` |
| `walls` | `[[x,y],...]` | 相对 `base` 的墙体 cell；每 cell 1m |
| `enemies` | array | 敌人数组，见 1.4 |

> 墙只在进入房间时采样一次并缓存（含 2 格 margin），每帧随 obs 发送；实测 172 个 cell，JSON 约 2.4KB/帧。

### 1.4 enemies[]

```json
{ "x": 1.0, "y": 2.0, "vx": 0.0, "vy": 0.0, "hp": 12.0, "max_hp": 12.0, "radius": 0.5, "guid": "..." }
```

### 1.5 projectiles{}

只发**敌方 active 子弹**：

```json
{
  "count": 1,
  "enemy": 1,
  "items": [
    { "x": 1.0, "y": 2.0, "vx": 0.0, "vy": 6.0, "radius": 0.15 }
  ]
}
```

过滤条件：

```csharp
p != null
&& p.gameObject.activeInHierarchy
&& p.isActiveAndEnabled
```

> `StaticReferenceManager.AllProjectiles` 可能保留已回池的 inactive 对象；不过滤会把“幽灵子弹”喂给模型。

### 1.6 events

| 字段 | 说明 |
|---|---|
| `death_count` | 单调递增；每次 `DeathGuard` 拦截死亡 +1，**不要**在 reset 时清零 |

---

## 2. Python 侧光栅化

### 2.1 grid（7, 64, 64）

- 玩家居中：`(32, 32)`。
- 每格 0.25m，窗口 16m×16m。
- 通道：

| 通道 | 内容 |
|---|---|
| 0 | 墙 |
| 1 | 敌人 |
| 2 | 敌方子弹 |
| 3 | 我方子弹（Demo A 为空） |
| 4 | 拾取物 |
| 5 | 陷阱/危险区 |
| 6 | 玩家（中心点） |

世界坐标 → 格子：

```text
gx = int(floor((world_x - player_x) / 0.25 + 32))
gy = int(floor((world_y - player_y) / 0.25 + 32))
```

越界丢弃；墙体 cell（1m）在 Python 中展开为 4×4 个 0.25m 子格。

### 2.2 scalars（20,）

建议先按下面归一化，后续可调：

| # | 字段 | 归一化 |
|---|---|---|
| 1 | hp / max_hp | [0,1] |
| 2 | armor / 6 | [0,1] |
| 3 | blanks / 5 | [0,1] |
| 4 | coins / 500 | [0,1] |
| 5 | keys / 20 | [0,1] |
| 6 | curse / 10 | [0,1] |
| 7 | ammo / max_ammo | [0,1] |
| 8 | reloading | 0/1 |
| 9 | gun_id / 20 | [-1,1] |
| 10 | dodge_cd | [0,1]（rolling 代理） |
| 11 | invuln | 0/1 |
| 12 | vx / 10 | [-1,1] |
| 13 | vy / 10 | [-1,1] |
| 14 | speed / 10 | [0,1] |
| 15 | room_all / 10 | [0,1] |
| 16 | room_clear / 10 | [0,1] |
| 17 | time / 60 | [0,1] |
| 18 | floor / 5 | [0,1] |
| 19 | sealed | 0/1 |
| 20 | is_firing | 0/1 |

### 2.3 rays（32,）

- 取最近的 8 颗敌方子弹，按距离排序。
- 每颗 4 个值：`dx/8`, `dy/8`, `vx/20`, `vy/20`，clip 到 `[-1,1]`。
- 不足 8 颗补 0。

---

## 3. Reward v1

每个决策步（约 15Hz）：

```text
r = +0.067
    - 1.0 * damage_taken
    - 10.0 * (death_count 增加)
    + 0.02 * near_miss_count   # 单步封顶 0.2
```

- `damage_taken = max(0, prev_hp - hp)`。
- `near_miss_count`：`rays` 里距离 < 0.6m 且本步未受伤的子弹数。
- `terminated = death_count > start_death_count`。
- `truncated = game_time - start_time >= 60`。
- reward clip 到 `[-12, 2]`，防止异常值。

> 护甲会吸伤，`hp` 不降；v1 先只用 HP，记录为已知限制（Pilot 起始 3 HP，无护甲）。  
> 实机 obs 约 45Hz（每 4 帧），`0.067/step` ≈ 3/s；S3 前按 `dt` 重标定。

---

## 4. Python 文件改动

| 文件 | 改动 |
|---|---|
| `python/etg_gym/obs.py` | 新增：`build_obs(raw) -> dict[str, np.ndarray]`，纯函数，可单测 |
| `python/etg_gym/env.py` | `observation_space` 改为 Dict(grid/scalars/rays)；`reset` 记录 `start_death_count`；`step` 计算 reward/terminated/truncated |
| `scripts/baseline_random.py` | 新增：10 局随机策略，输出 `artifacts/s2_baseline_random.json` |
| `scripts/obs_preview.py` | 新增：把一帧 grid 画成图片，检查对齐 |

`info` 至少包含：

```python
{"seq", "game_time", "death_count", "damage_taken", "episode_reason"}
```

---

## 5. 验收清单

- [x] `observation_space.sample()` 能通过 `contains`（100 个随机 raw 也通过）。
- [x] `grid` 形状 `(7,64,64)`、`scalars (20,)`、`rays (32,)`，dtype `float32`。
- [x] 敌人开火时 `rays` 非零；无子弹时全 0，无 NaN（5s 实机）。
- [x] grid 可视化与游戏画面对齐：玩家在中心；靠墙时墙格 512，敌人在正确方向（`artifacts/obs_v2_wall_preview.png`）。
- [x] `death_count` 在死亡拦截后增加；2 局测试均 `reason=death`，下一局 reset 正常。
- [x] 10 局随机基线：reward 有限、无 NaN；输出平均存活/受伤/步数。
- [x] 60 秒 TCP 循环无异常（10 局基线约 200s 连续运行；无异常）。
- [x] v2 10 分钟 TCP：600s / 26962 obs / 0 reconnect / 3 敌；parse p95=0.000ms。

---

## 5.1 实现证据（2026-11-09）

C# v2 样本：

```text
version=2 seq=0
walls=172 base=(40,70) dims=(20,20)
player: hp=3.0, armor=0, blanks=2, coins=0, keys=1, curse=0, ammo=350,
        max_ammo=2147483647, gun_id=89, speed=0, reloading=false,
        invuln=false, vx/vy=0
room: all=3, clear=3, sealed=false, cleared=false, floor=1, type=ENTRANCE
projectiles: count=1 enemy=1 items=1
json_len=2389（< 32KB）
```

Python：

```text
5s: 226 steps, grid=(7,64,64), scalars=(20,), rays=(32,), no shape/dtype error
靠墙样本: grid channel0=512, channel1=3, channel6=1
2 局: deaths=1/1, reason=death; reward=20.4/40.1（有限，无 NaN）
10 局最终: mean_reward=51.44, mean_survival=20.11s, mean_damage=2.5,
           mean_steps=928.1, deaths=10/10, reason 全部 death
```

`artifacts/s2_baseline_random.json` 为最终基线。

v2 TCP 600s：

```text
obs_count=26962
reconnects=0
enemies=3（全程）
server_parse_ms p95=0.000 max=0.504
S1-B death intercepted/reset = 65/65 ok=True
S1-C TCP client connected/disconnected = 4/4
S2 wall cache = 1
Exception=0
```

首次 obs 的 `last_action_latency_ms` 仍可能读到上一个 client 的旧 action（max=27759ms），不是处理延迟。

- 枪贴图修复：`SoftReset` 的 `RepairPlayer` 现在调用 `ToggleGunRenderers(true, "")` / `ToggleHandRenderers(true, "")`，清掉 death/dodgeroll 残留 override；用户确认复活后可见。
- grid 预览：`artifacts/obs_v2_wall_preview.png`；raw：`artifacts/obs_v2_wall_sample.json`。

## 6. 待核实（ILSpy）

1. `Projectile` 的速度字段名（`m_velocity` / `Velocity` / 其他）。
2. 墙的 layer / mask；`Physics2D.OverlapPoint` 是否能命中墙。
3. `PlayerController` 的 armor / ammo / dodge / invuln 字段名。
4. `DeathGuard` 递增 `death_count` 的位置（必须在拦截后、reset 前）。
5. 房间类型 / 楼层字段。

---

## 7. 不做

- ❌ PPO / SB3 训练（S3）
- ❌ 射击训练 / 清房 / 导航
- ❌ AutoBoot / mid-game 快照（ADR-018）
- ❌ 4x 时间加速
