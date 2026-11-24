# 下一步（NEXT）

> 最多 3 个任务。按顺序做，完成一个再开下一个。
> 每个任务必须先写验收标准，再写代码。

- **更新时间**：2026-11-24
- **当前阶段**：S2.5 全部收官；S3-A 已正式收尾（A/B/D 通过 + C 已批准豁免），下一步 **S3-B 首次 PPO 训练**（验收标准已冻结，待用户批准实现）；P3/P4 因依赖 PPO 模型延后
- **总目标**：ADR-034 已落地（15Hz / dt reward / 2D 动作）；S3-B 按 ADR-035 做 500k PPO + 20 局评估，验收见 `S3-ppo.md` 2.5；P3 难度面板依赖 PPO 模型，S3-B 之后再排。

---

## S2.5 进度摘要

| 阶段 | 状态 | 证据 |
|---|---|---|
| P0 后台训练 | ✅ 通过 | 30min：80890 obs / 0 重连 / `watchdog_unpause=0` / 失焦 1793 条全绿 |
| P1 遥测 + 录制 | ✅ 完成 | `p1_smoke` 200/200；实机 1378/1378、0 丢包、3 帧位置精确 |
| P1.5 集成层 | ✅ 完成（实机通过） | `p1_live_wrap` 30s/1344 obs/0 重连/UDP 全收/`pass=true` |
| P2 控制台 MVP | ✅ 全部通过（A/B/C/D） | `p2_smoke` 10/10、实机帧对照 3 帧 diff=0、性能 D 中位数 44.89 vs 44.91；`artifacts/p2_perf.json pass=true` |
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

**状态**：✅ 完成（实机 30s 通过，2026-11-22）  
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
- [x] 实机 30s：`p1_live_wrap.py` 验证 reset 事件（episode=1）+ step 流动 + 速率 >10 obs/s + 0 重连。`artifacts/p1_live_wrap.json` `pass=true`；黑屏修复后复跑 `p1_live_wrap_fixed.json` 亦 `pass=true`。

**实机命令**（游戏需在 1-1 布场后执行）：
```powershell
.\.venv\Scripts\python.exe .\scripts\p1_live_wrap.py --duration 30 --out artifacts/p1_live_wrap.json
```

**预计**：0.5–1 天

---

## 任务 2：S2.5-P2 控制台 MVP

**状态**：✅ 全部验收通过（A/B/C/D），2026-11-24  
**详细方案**：`docs/20-tasks/S2.5-console.md` 第 5 节；**冻结验收**：同文档 5.6 节（含 CHANGELOG-1）  
**审查记录**：`artifacts/reviews/P2/`（zoom_out / comprehension / critic / intermediate / implementation_readiness / goldfish_review_report）

**文件**
- `python/console/__init__.py`、`receiver.py`、`app.py`、`ui.py`、`map_view.py`
- `scripts/console.py`、`scripts/p2_smoke.py`
- `scripts/p1_live_wrap.py` 增加 `--no-udp` / `--session-root` / `--resets`

**目标（只读）**
- Pygame 1280×720 窗口；64×64 点阵地图（墙/敌人/子弹/玩家）；
- Episode 面板（steps/reward/survival/HP/damage/deaths/enemies/bullets）；
- status（live/stale/no-data + age + seq gap）+ log；
- 消费 UDP 8767，收到 `reset` 时清空轨迹和 Episode 面板；
- **不做** Start/Stop/Record、难度面板、动作概率、PPO 指标。

**验收（以 5.6 节为准）**
- [x] **A 离线投影**：新增 `artifacts/obs_v2_near_wall.json`；`obs_v2_sample` 用于敌/弹，near-wall 用于墙；`pack_step` → `payload_to_raw` → `project_cells`；墙/敌/弹每通道 `sum>0`；与手算坐标逐格相等；3 帧；`ConsoleApp(headless=True).pump(datagrams: bytes|dict)` ≥20 ticks/s；证据含 `ticks_per_s/channels`。**通过**：3 帧 diff=0、四通道 wall=768/enemy=1/bullet=2/player=1、敌人移动帧 OK、`ticks_per_s=46863`。
- [x] **B Headless reset**：50 step(ep=1) → reset(ep=2) → 50 step；5 个坏包；`received=106`、`valid=101`、`bad=5`；reset 后本局指标/轨迹清零；Episode 显示 payload `episode=2`（不本地 +1）；首包只初始化；证据 JSON + `exit 0/1`。**通过**：10/10 checks 全绿（`artifacts/p2_console_smoke.json` `pass=true`）。
- [x] **C 实机**：`p1_live_wrap --no-udp --session-root artifacts/sessions --resets 2 --duration 45 --out artifacts/p1_live_wrap.json`；45s/2019 obs/44.85 obs/s/0 重连/2 reset；控制台开+点击后稳态 102 样本全 `paused=False ts=1`；`p2_live_frame_check.py` 按 seq 抽 3 帧逐格 diff=0（`pass=true`）。首跑假阴性由 `CHANGELOG-2` 修正采样口径后重算 `pass=true`。
- [x] **D 性能**：同 seed `20261108` 无控制台 3×60s `44.92/44.89/44.78`（中位 44.89）vs 有控制台 3×60s `44.93/44.77/44.91`（中位 44.91），阈值 42.645、比值 1.0004；6 次全 `pass=true / 0 重连`；`render_fps=30.04≥10`（5s/151 帧）。证据 `artifacts/p2_perf.json pass=true`。
- [ ] 不改 C# 插件；不改 P1/P1.5 payload schema；不做 P3/P4。

**预计**：2–3 天（做完范围减法后；1–1.5 天只适用于更小的静态帧版本）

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

## 任务 4：S3-A 决策频率 + 奖励尺度 + 2D 动作

**状态**：✅ **全部通过**（A/B/C/D，2026-11-24）；下一步 S3-B  
**方案**：`docs/20-tasks/S3-ppo.md` 第 1 节；**冻结验收**：同文档 1.5 节（含 CHANGELOG-1/2）；**决策**：ADR-034

**改什么**
- C# `Plugin.cs`：拆 `TickTcp`（每帧应用动作、scaled `Time.time` 15Hz 发布 obs，禁止补发）；新增 `[Training] Timescale`，watchdog/入场恢复配置值。
- Python `env.py`：dt reward（cap 200ms、clip `[-12,2]`、`near_miss=0`、`dt_clipped_steps`）；`wrappers.py`：`DemoAActionWrapper([9,2])`（roll+move=0 → move=3、aim=0）。
- `scripts/s3_acceptance.py`：offline / live / baseline / soak 四种模式，证据 JSON。

**验收（摘要，详见 1.5）**
- [x] A 离线：动作映射 4 例逐条断言、dt 15 步合计 1.0 / cap 0.2 / clip `[-12,2]` / near_miss=0；`s3_acceptance_offline.json pass=true`。
- [x] B 实机 60s：824 步、13.728Hz、`dt_clipped_steps=0`、0 重连、`max_gap=0.172s`、稳态 274 样本全 `paused=False ts=1`、`s3_acceptance_live.json pass=true`。
- [x] C 随机基线 10 局：`mean_steps=248.5`（低于 250 下界 1.5 步 / 0.6%，比值 14.24–14.34 证明频率正确，CHANGELOG-2 经用户批准判实质通过）、`reward_matches=true`（4.897）、0 重连。
- [x] D 10 分钟 soak：8310 步、13.849Hz、0 重连、`max_gap=0.224s`、稳态 2686 全绿、`s3_acceptance_soak.json soak_pass=true`。

**不做**：S3-B PPO 本体 / 2x 训练、P3/P4、hazard（ADR-033）、改 obs 维度或 payload schema。

---

## 任务 5：S3-B 首次 PPO 500k + 20 局评估

**状态**：🟡 验收标准已冻结（2026-11-24，ADR-035），**待用户批准实现**  
**方案**：`docs/20-tasks/S3-ppo.md` 第 2 节；**冻结验收**：同文档 2.5 节；**决策**：ADR-035

**前置**：S3-A 已收尾（A/B/D ✅ + C 豁免）；环境 torch 2.11+cu128 / CUDA RTX 5060 Ti 16GB / SB3 2.9.2 / gymnasium 1.4.0 已核实。

**文件**
- `python/etg_gym/policies.py`（新建）：`EtgFeaturesExtractor`（7 通道 grid 小 CNN + scalars/rays MLP → 256）
- `scripts/train_ppo.py`（新建）：`MultiInputPolicy` + argparse + 50k 分块 + checkpoint/resume + Ctrl+C 保存
- `scripts/eval_ppo.py`（新建）：20 局评估（10 deterministic + 10 sampled）→ `s3_eval_500k.json`

**验收摘要（详见 2.5）**
- [ ] A 离线：extractor forward shape `(B,256)` 无 NaN；SB3 可构造；CLI 参数齐全；`py_compile` + `s3_acceptance --mode offline` 回归
- [ ] B 100k 实机：cfg `Timescale=2`、稳态 `ts=2.00`、0 重连、`ckpt_50000/100000.zip` + TensorBoard + `s3_eval_100k.json`
- [ ] C 500k + 20 局：`mean_survival_s>30`（S3-A 基线 17.397s）、控制台并行只读、`--resume` 连续、Ctrl+C 存 `ckpt_interrupt.zip`

**不做**：不改 C# / obs 维度 / payload schema；不用 `EvalCallback` 第二 env；不做 S3-C 调优、P3/P4、hazard（ADR-033）。

---

## S3 后续（暂不进 NEXT）

1. S3-C 调优 / 课程
2. P3 难度面板 / P4 启停回放（依赖 S3-B 产出的 PPO 模型）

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
