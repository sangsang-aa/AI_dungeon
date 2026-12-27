# S3-C 复现：固定 seed 房间 `(11,84)`

> 状态：❌ **训练失败（卡门 + 门未关可跑出房间）**（2026-11-30）  
> 5 局快评不算通过；20 局正式评估已取消；P3 ✅，P4 后改固定 runtime 空房（`S3-fixed-arena.md`），再重新训练。详见 `docs/30-reports/S3-failure.md`。
> 背景：S3 训练/旧 eval 的房间是 `(118,132)`，但那次 run 没有存档、run seed 未记录；11/30 新 eval 在 `(102,11)`，是 OOD。两者都不可复现。
> 目标：用可复现的固定 seed `20261108` 房间 `(11,84)` 做一次 fine-tune + 20 局 eval，判断 S3-C 在 canonical 房间是否成立。
> 非目标：多房间泛化（S4）、硬房间守卫、改翻滚代码。

---

## 0. 固定房间协议（必须按这个顺序）

1. 启动游戏，进入 Foyer / Breach。
2. 在**正常选人界面**手动选 Pilot。
3. **在 Foyer 按 `F4`**（不是进 1-1 后按）：
   - `ArenaController.StartFirstFloorFromFoyer()` 会设置 `CurrentRunSeed = 20261108`，再加载 1-1。
4. 进入 1-1 后，再按一次 `F4`：`Setup` 传送到 entrance 并生成 3 个 BulletKin。
5. 日志必须出现：
   ```text
   [S1-A] fixed run seed applied before load: 20261108
   [S1-A] room tag=setup tileset=2 category=ENTRANCE name=Gungeon Entrance base=(11,84) dims=(20,20)
   ```
6. 如果 `base != (11,84)`：
   - **停止**，不要 eval；记录实际 base，说明固定 seed 没生效。
   - 不要用 `(118,132)` 或 `(102,11)` 的结果判 S3-C。

> **2026-11-30 已确认**：用户日志
> `[S1-A] fixed run seed applied before load: 20261108`
> `[S1-A] room tag=1s-after-setup ... base=(11,84) dims=(20,20) center=(21.00,94.00)`。
> 固定 seed 房间已复现。

---

## 1. Fine-tune（从当前 ckpt 适配固定房间）

当前模型是在 `(118,132)` 随机房间训练的；在 `(11,84)` 是 OOD，先 fine-tune 再 eval。

```powershell
cd D:\AI_dungen
.\.venv\Scripts\python.exe .\scripts\train_ppo.py `
  --timesteps 200000 `
  --out artifacts/ppo_fixedseed `
  --seed 20261108 `
  --timescale 2 `
  --resume artifacts/ppo/ckpt_1501789.zip `
  --ent-coef 0.003 `
  --record `
  --full-eval-every 100000
```

说明：

- `--timesteps` 是本次新增决策数；200k 在 2x 下约 1.9h。
- 先跑 200k 看趋势；不涨再考虑 500k 或从头重训。
- 日志确认 `[S1-A] decision clock ... timescale=2.00`、0 重连、`nonfinite=0`。

---

## 2. 20 局 eval

```powershell
.\.venv\Scripts\python.exe .\scripts\eval_ppo.py `
  --ckpt artifacts/ppo_fixedseed/ckpt_<end>.zip `
  --out artifacts/ppo_fixedseed/s3_eval_fixedseed.json `
  --record
```

评估前再次确认房间 `base=(11,84)`；eval JSON 应记录 `room_base`（见 §4）。

---

## 3. 验收

```text
room_base            = (11,84), dims=(20,20)
sampled_mean_survival >= 45s
det_mean_survival     >= 30s
det/smp               >= 0.75
episodes              = 20 (10 + 10)
reconnects            = 0
nonfinite_obs_fields  = 0
```

- **通过**：S3-C 在 canonical 固定房间可复现，Demo A 继续收尾。
- **不通过**：记录为“固定房间也未达标”；重新评估是训练/观测/动作问题，不再把旧 `(118,132)` 的 53.5/59.9 当最终结论。

---

## 4. 软标记（不是硬守卫）

用户明确不要硬守卫。改为在 eval JSON 增加：

```json
{
  "room_base": [11, 84],
  "room_dims": [20, 20],
  "scope": "fixed_room" | "ood"
}
```

规则：

- `scope = fixed_room` 时才允许 `s3c_pass`；
- `scope = ood` 仍然跑、仍然输出指标，但 `s3c_pass=false`，用于泛化观察；
- 不退出、不阻断新房间实验。

---

## 4.1 2026-11-30 快速 5 局（未训练）

用户决定只看 5 局、不 fine-tune；直接用 `ckpt_1501789.zip` 在固定房间 `(11,84)` 评估。

```text
room_base        = (11,84), dims=(20,20)
episodes         = 5 (3 det + 2 smp)
mean_survival    = 47.227s
det_mean         = 41.802s (min 23.685, max 51.690)
smp_mean         = 55.364s (min 50.728, max 60.0)
det/smp          = 0.755
reconnects       = 0
nonfinite        = 0
```

结论：

- 固定房间的**数值**看起来好于新房间 `(102,11)`，但 5 局存活方式是**卡门**，不能算能力。
- 三项性能门槛在这 5 局样本上数值满足，但**卡门/门未关使数字无效**。
- `s3c_pass=false` 是因为不是 20 局；但即使补到 20 局，当前环境漏洞下也不应判 pass。
- **正式 20 局已取消**；不是“不需要重训”，而是**必须先修环境/奖励/评估再重训**。

证据：`artifacts/ppo_fixedseed/s3_eval_fixedseed_5ep.json`；session `artifacts/ppo/sessions/20261130_213102_729010/`（room base 11,84）。

> **2026-11-30 用户确认：这不是训练房间。**  
> `(11,84)` 的门在**下方**；当时训练房间 `(118,132)` 的门在**左边**。两者不是同一布局。  
> 因此 5 局结果只能算“**新的固定 seed 房间**的 OOD 快评”，**不是训练房间复现**；原始训练房间 `(118,132)` 没有存档/run seed，**不可复现**。

> **2026-11-30 最终判定：卡门，不算通过。**  
> 用户确认这 5 局的存活方式是**卡门/躲在门后让子弹打不到**，属于 reward hacking。  
> 41.8/55.4 和旧 53.5/59.9 都不再作为 Demo A 通过证据；20 局正式评估已取消；S3-C 暂定训练失败，等 P3/P4 插件补完后重新设计奖励/环境/评估再重训。
> 另一个漏洞：初始房间到下一个房间的门未关闭，模型可以跑出 Arena；同样使存活时间失效（ADR-043）。

---

## 5. 已知 demo 限制

- `(118,132)` 训练房间来自随机 run，无存档、不可复现；旧 S3-C 53.5/59.9 只能当“该随机房间的历史结果”。
- **Arena 相邻房间门未关闭**：模型可以跑到下一个房间躲避；`survival_s` 不能证明玩家一直在 `(11,84)`。详见 `docs/30-reports/S3-failure.md`。
- **卡门 / door camping**：模型利用门框/墙挡子弹；存活时间被 reward hacking 污染。
- `(102,11)` 新房间是 OOD：move 只有 3/7、y 范围 0.2m、翻滚方向与最近子弹平均 89°（随机），不是翻滚代码坏。
- 训练房间 `(118,132)` 的翻滚方向平均 114°（远离子弹），说明翻滚逻辑存在；受击后“远离”比例 64.6%→58.6%，有轻微退化但不是“全部失效”。
- 泛化/多房间训练（S4）等 P3/P4 面板做完再开；当前不混入 S3-C。

---

## 6. 证据

| 内容 | 路径 |
|---|---|
| 新房间 OOD eval | `artifacts/ppo/s3_eval_ckpt_1501789_20261130_210408.json` |
| 新房间 session | `artifacts/ppo/sessions/20261130_210240_598679/` |
| 旧随机房间 session | `artifacts/ppo/sessions/20261125_190226_349585/` |
| 旧 S3-C eval | `artifacts/ppo/s3_eval_v2_1501789.json` |
| 固定房间协议 | `docs/20-tasks/S1-A-fixed-room.md` |
