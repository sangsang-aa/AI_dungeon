# 下一步（NEXT）

> 最多 3 个任务。按顺序做，完成一个再开下一个。
> 每个任务必须先写验收标准，再写代码。

- **更新时间**：2026-11-21
- **当前阶段**：S2.5 P1 复核通过，下一步 P1.5 集成层
- **总目标**：在进入 S3 PPO 前，先做到“后台训练不暂停 + 本地 Pygame 控制台可看地图/指标/难度”。

---

## S2.5 进度摘要

| 阶段 | 状态 | 证据 |
|---|---|---|
| P0 后台训练 | ✅ 通过 | 30min：80890 obs / 0 重连 / `watchdog_unpause=0` / 失焦 1793 条全绿 |
| P1 遥测 + 录制 | ✅ 功能通过（待集成） | `p1_smoke` 200/200；实机 1378/1378、0 丢包、3 帧位置精确 |
| P1.5 集成层 | 🟡 隔离通过 / 待实机 | `p1_wrap_test` 3 reset+150 step 全绿；`p1_live_wrap` 待游戏 |
| P2 控制台 MVP | ⬜ 未开始 | 见任务 2 |
| P3/P4 难度 + 启停/回放 | ⬜ 未开始 | 见任务 3 |

### P1 复核结论（2026-11-21）

**P1 模块通过，但还没有接进 `EtgGymEnv`。**

复跑 `p1_smoke.py`：

```text
pass=true
payload 1997B / 3 enemies / 2 projectiles
disabled 0.071µs/step
enabled 0.1301ms/step / UDP 200/200 / 0 loss
recorder 2 episodes / 200 lines / 400200B / schema etggym.step.v1
```

实机（SESSION_LOG 记录）：30s / 1378 obs / 0 重连 / UDP 1378/1378 / JSONL 1378 行 / 3 帧位置精确一致。

**4 个缺口：**

1. `env.py` 没有调用 telemetry/recorder；S3 只能用 `env._last_obs` 私有字段手动接。
2. 没有 `reset` 事件和 `episode` 编号；控制台无法按局清零。
3. `write_step` 只在 close 时 flush；崩溃会丢尾部；验证结果也没落盘。
4. 动作语义未固定：S3 的 2D 动作会被 `DemoAActionWrapper` 映射成 6D，遥测应记录 2D。

---

## 任务 1：S2.5-P1.5 遥测集成层

**状态**：🟡 已实现，隔离验证通过，待实机 30s（2026-11-21）  
**详细方案**：`docs/20-tasks/S2.5-console.md` 第 4.4–4.5 节

**目标**
让 `EtgGymEnv` 一行接入遥测/录制，并为控制台提供 reset 事件与 episode 编号；不改 P1 的 fire-and-forget 语义。

**改动**
1. `EtgGymEnv` 增加公开属性：
   ```python
   @property
   def last_raw_obs(self) -> dict | None:
       return self._last_obs
   ```
2. 新增 `python/etg_gym/wrappers.py`：
   ```python
   class TelemetryWrapper(gym.Wrapper):
       def reset(self, **kwargs):
           obs, info = self.env.reset(**kwargs)
           self.recorder.on_episode_start()
           self.telemetry.send_reset(self.env.last_raw_obs, info, episode=...)
           return obs, info

       def step(self, action):
           obs, reward, term, trunc, info = self.env.step(action)
           raw = self.env.last_raw_obs
           self.telemetry.send_step(raw, action, reward, info, episode=...)
           self.recorder.write_step(raw, action, reward, info)
           return obs, reward, term, trunc, info
   ```
3. payload 增加 `schema`、`type=reset|step`、`episode`。
4. `SessionRecorder` 增加 `flush_every=100`；session 目录加微秒避免同秒碰撞。
5. `p1_smoke.py` / `p1_live.py` 增加 `--out artifacts/p1_*.json`。
6. 顺序固定 `TelemetryWrapper(DemoAActionWrapper(EtgGymEnv))`（S3 套两层）；**P1.5 的 wrapper 动作透明**——记录收到的原样动作，2D 语义由 S3 的 `DemoAActionWrapper` 负责。

**用户范围决策（2026-11-21）**：本轮**只验集成胶水**——实机 30s 只验证 reset 事件正确 + 速率，不验证 2D 动作语义（全部留 S3），本轮不创建 `DemoAActionWrapper`。

**验收**
- [x] `env.last_raw_obs` 可读，返回最后一次 raw dict。（`p1_wrap_test`）
- [x] 假环境 3 局 × 50 步：UDP 收到 3 reset + 150 step；JSONL 3 文件、episode 1/2/3 递增。（`p1_wrap_test --out artifacts/p1_wrap.json`）
- [x] 强杀进程后（不 close），JSONL 每局保留 50 行（`flush_every=10`，下限 41）。（同上）
- [x] `p1_smoke --out` / `p1_wrap_test --out` 生成 JSON 证据；`p1_live --out` 支持已加。
- [x] payload 带 `schema=etggym.step.v1` / `type` / `episode`；动作原样透传；禁用态零开销。（`p1_wrap_test`）
- [x] P1 原功能未破坏：`p1_smoke` 复跑 payload 2035B、UDP 200/200、0 丢包、0.17ms/步。（`artifacts/p1_smoke.json`）
- [ ] 实机 30s：`p1_live_wrap.py` 验证 reset 事件（episode=1）+ step 流动 + 速率 >10 obs/s + 0 重连。**待游戏开后跑**（当前游戏未运行，无 TCP 监听）。

**实机命令**（游戏需在 1-1 布场后执行）：
```powershell
.\.venv\Scripts\python.exe .\scripts\p1_live_wrap.py --duration 30 --out artifacts/p1_live_wrap.json
```

**预计**：0.5–1 天

---

## 任务 2：S2.5-P2 控制台 MVP

**状态**：⬜ 未开始  
**详细方案**：`docs/20-tasks/S2.5-console.md` 第 5 节

**文件**
- `python/console/app.py`、`ui.py`、`map_view.py`
- `scripts/console.py`

**目标**
- Pygame 1280×720 窗口；
- 64×64 点阵地图（墙/敌人/子弹/玩家）+ 基础指标；
- 消费 UDP 8767，收到 `reset` 时清空轨迹和 episode 面板。

**验收**
- [ ] 控制台实时显示玩家/敌人/子弹位置；地图抽 3 帧与游戏对照一致。
- [ ] 收到 reset 后地图/轨迹/指标清零，episode 编号 +1。
- [ ] 控制台关闭后训练继续（fire-and-forget）。
- [ ] 控制台 10 FPS 以上，不拖慢训练。

**预计**：2–3 天

---

## 任务 3：S2.5-P3/P4 难度面板 + 启停/回放

**状态**：⬜ 未开始  
**详细方案**：`docs/20-tasks/S2.5-console.md` 第 6–7 节

**目标**
- 危险度 / 策略不确定度 / 价值估计；
- move/roll 动作分布；
- 控制台 Start/Stop 训练；
- JSONL 回放。

**验收**
- [ ] 三条难度指标 1–5Hz 更新。
- [ ] policy probe 使训练 FPS 下降 <5%。
- [ ] Start/Stop 可用，Stop 时模型已保存。
- [ ] 外部 CLI 启动的训练也能显示。
- [ ] 回放一局 JSONL，地图与当时一致。

**预计**：3–5 天

---

## S3 之后（暂不进 NEXT）

S2.5 完成后，切到 `docs/20-tasks/S3-ppo.md`：

1. S3-A 决策频率 15Hz + dt reward + 2D 动作
2. S3-B 首次 PPO 500k + 20 局评估
3. S3-C 调优 / 课程

---

## 本轮不做

- ❌ PPO 训练本体（S3）
- ❌ 射击 / 清房 / 导航
- ❌ AutoBoot / mid-game 快照（ADR-018）
- ❌ 浏览器版控制台（已选本地 Pygame）

---

## 完成一个任务后

1. 更新 `docs/00-status/STATE.md` 看板。
2. 追加 `docs/00-status/SESSION_LOG.md`。
3. 新 API/概念写进 `docs/00-status/GLOSSARY.md` / `docs/10-design/game-api-notes.md`。
4. 用 3 句话向用户汇报：改了什么 / 为什么 / 怎么验收。
