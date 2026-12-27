# S1-D EtgGymEnv：Gymnasium 封装

> 状态：✅ 完成（2026-11-08；实时游戏不满足 `check_env` 的 step 确定性检查）
> 上游：`docs/20-tasks/S1-plan.md` 建议实现顺序第 3 步
> 本轮只做 TCP → Gymnasium `Env` 封装；不做 S2 grid/reward，不接 PPO。

## 目标

把现有 TCP/JSON MVP 包装成 Gymnasium 环境：

```python
env = EtgGymEnv()
obs, info = env.reset()
obs, reward, terminated, truncated, info = env.step(action)
env.close()
```

- `reset()` 通过 TCP 请求 C# 软重置，不使用 `QuickRestart`。
- `step()` 发送完整 `MultiDiscrete([9,16,2,2,2,2])` 动作，等待对应的新 obs。
- 观测暂用当前 MVP dict，固定 3 敌；S2 再替换为 grid/scalars/rays。
- `reward=0.0`（S2 再做）。

## 协议扩展（最小）

- Client → Server：action 增加 `"reset": 0/1`。
- `reset=1` 时，C# 调 `ArenaController.SoftReset`，并用 action 的 `seq` 作为重置序号。
- Server → Client obs 增加：
  - `reset_ack_seq`：最近一次已处理的重置请求 `seq`
  - `reset_ok`：该次重置是否成功
- 同一个 `seq` 的 `reset=1` 只执行一次；客户端断开后清除，重连可再次 reset。

## Python API

- `python/etg_gym/env.py`：`EtgGymEnv(gym.Env)`
- `reset(seed=None, options=None)`：连接（懒连接）、发 reset、丢弃旧 obs，直到 `reset_ack_seq >= 请求 seq`；`reset_ok=False` 抛 `RuntimeError`。
- `step(action)`：校验 6 维动作，发 action，等待 `last_action_seq >= 请求 seq` 的 obs。
- `observation_space`（MVP，固定 3 敌）：
  - `player`: `Box(5,)` = x, y, hp, max_hp, rolling
  - `enemies`: `Box(3,5)` = x, y, hp, max_hp, alive
  - `counts`: `Box(4,)` = room_all, room_clear, projectiles, enemy_projectiles
- `action_space`: `MultiDiscrete([9,16,2,2,2,2])` = move, aim, shoot, roll, reload, interact
- `terminated`：观察到 `hp <= 0`（死亡拦截通常在下一帧重置；保留真值）；
- `truncated`：游戏时间达到 `max_episode_seconds`（默认 60）；
- `info`：`seq`, `game_time`, `last_action_seq`, `reset_ack_seq`, `reset_ok`。

## 验收标准

- [x] `reset()` 请求后 C# 日志出现 `[S1-D] TCP reset`，obs 出现 `reset_ack_seq` 且 `reset_ok=True`。
- [x] reset 后 `enemies.all=3`、玩家 hp 满、active projectiles=0。
- [x] `action_space.sample()` 可发送；`step` 返回合法 5 元组，动作在游戏内可见。
- [x] 30 秒随机动作循环无异常；两次 reset；`env.close()` 后 server 正常断开。
- [~] `check_env` 的 step 确定性断言不适用于实时游戏（obs/info 的 `seq/time` 每帧变化）；已记录原因，替代检查为空间 `contains` + 5s/30s 实机 reset/step 循环。
- [x] 不依赖 F 键、不调用 `QuickRestart`。

## 证据（2026-11-08）

5 秒烟测：

```text
reset ok: {'last_action_seq': 1, 'reset_ack_seq': 1, 'reset_ok': True}
obs shapes: {'player': (5,), 'enemies': (3, 5), 'counts': (4,)}
enemy rows: 3
steps=225
second reset ok: {'reset_ack_seq': 227, 'reset_ok': True}
```

30 秒实机循环：

```text
steps=1350
obs: player (5,), enemies (3,5), counts (4,)
enemies=3 全程；active bullets 0→3；HP 到 0 后死亡拦截/软重置
second reset ok: {'reset_ack_seq': 1352, 'reset_ok': True}
```

C# 侧：

```text
[S1-D] TCP reset seq=... ok=True
[S1-B] soft reset done ok=True hp=3.0/3.0 prevent=False
[S1-A] repair: ... queuedAnim=False
```

`check_env` 结果：空间/step 结构检查通过，但在 `check_step_determinism` 断言失败，因为实时游戏的 `seq/time` 和位置每帧都在变；这是该类实时环境的已知限制，不是 wrapper 异常。

## 不做

- grid 7×64×64 / scalars 20 / rays 32（S2）
- reward / 终止奖励（S2）
- PPO / SB3 训练（S3）
