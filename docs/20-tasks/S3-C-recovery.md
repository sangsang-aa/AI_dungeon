# S3-C 恢复任务（ADR-039）

> **历史文档**：本文件记录 2026-11-26 当时按数值判定的 S3-C 结果；该结论已被 ADR-042/043 推翻（随机房间不可复现 + 卡门 + 门未关），**不再作为当前通过证据**。保留原文用于追溯三层根因、ADR-039/040 和证据路径。
>
> 目标：S3-B 500k 已收官但性能未达标（`s3_eval_500k.json mean_survival_s=25.055`，`pass=false` 正确）。
> 本任务按 ADR-039 的三层根因分三步修复，逐步留证，不混谈、不提前判 pass。

## 0. 口径（ADR-039 冻结）

- `s3b_train_summary.json pass=true` = **训练流程健康**，不是性能通过。
- 性能门槛统一由 S3-C 分项判：
  `sampled_mean_survival >= 45 AND det_mean_survival >= 30 AND det/smp >= 0.75 AND 20 局全完成 AND 0 重连 AND nonfinite_obs_fields==0`
- sampled = 训练分布；deterministic = 部署模式；不混合均值。
- S3-B 的 30s 判据保留为历史（`s3_eval_500k.json pass=false` 不改）。

## 1. 三层根因速查

| 层 | 结论 | 证据 | 修正 |
|---|---|---|---|
| 1 策略弱 | sampled 31.77s < 45s，reward 平台化 | 406k/456k/501k `ep_rew_mean`=19.4/18.7/19.2 | B：降熵续训 1M–2M |
| 2 argmax 坍缩 | DET 熵 0.569 vs SMP 1.808，70% 锁死 move=7 | 策略熵 2.4–2.6 / 最大 2.89 | B：`ent_coef` 0.01→0.003 或退火 |
| 3 fallback 撞墙 | roll-only 写死 `move=3`（右），右墙零位移 | DET 冻结 68%/无效翻滚 19.1% vs SMP 17.8%/7.7% | C：按 obs 选安全方向 |

## 2. 执行清单

### 第 1 步：C + A（不重训）

- [x] ADR-039 落盘 `docs/00-status/DECISIONS.md`（含 3 条补充）
- [x] 建 `docs/20-tasks/S3-C-recovery.md`
- [x] 修 `python/etg_gym/wrappers.py` 的 `DemoAActionWrapper.action()` roll-only fallback
  - 中心零向量（`|dx|<0.2 且 |dy|<0.2`）→ `_last_nonzero_move`，再不行 3
  - Dir8：1 上 / 2 右上 / 3 右 / 4 右下 / 5 下 / 6 左下 / 7 左 / 8 左上
  - `__init__` / `reset()` 清 `_last_nonzero_move`；`move!=0` 时更新
  - 无 obs → `_last_nonzero_move`，为 0 则 3
  - 目标格 ∈ `room.walls` 时按夹角试邻近 Dir8（优先另一轴）
  - 训练/评估共用同一 wrapper 链（禁止只加评估侧）
- [x] `tests/__init__.py` + `tests/test_action_wrapper.py`（9 用例，全绿）
- [x] 评估输出 det/smp 分项（mean/median/min/max/ratio/entropy）
- [x] `s3_eval_100k.json` 加 label 字段（不改数值/文件名）
- [x] 离线单测全绿（9/9）、`py_compile` 全量通过
- [x] **实机重评**：游戏启动后进 1-1 按 F4 → 见 §3 命令 → 输出 `artifacts/ppo/s3_eval_500k_reval.json`
- [x] 对比 DET 18.34s 是否提升 → **不能直接比**：本次是 v1 ckpt × v2 wrapper 的 OOD 结果，详见 §2.5
- [x] 结论修正（ADR-040）：**C 修好了 roll-only 撞墙，但不足以救 DET；B 触发条件成立**

### 2.5 第 1 步重评结果（2026-11-25，`s3_eval_500k_reval.json`）

**结论：这是 v1 权重 × v2 wrapper 的 OOD 结果，不作 fallback 质量判据。** C（fallback 修复）修好了 roll-only 撞墙，但不足以救 DET；B 触发条件成立。

| 指标 | v1 ckpt × v1 wrapper（`s3_eval_500k.json`） | v1 ckpt × v2 wrapper（`s3_eval_500k_reval.json`） | 变化（仅记录，非直比） |
|---|---|---|---|
| DET mean | 18.34s | **14.43s** | -3.91s |
| SMP mean | 31.77s | **24.16s** | -7.61s |
| 混合 mean | 25.06s | **19.30s** | -5.76s |
| DET 熵 | 0.569 | **0.481** | 更坍缩 |
| SMP 熵 | 1.808 | 1.836 | 基本不变 |
| det/smp | 0.577 | 0.597 | 略升但两边都差 |
| wrapper_semantics | `v1` | `v2` | 语义不同，禁止直比 |
| 流程 | 0 重连 / nonfinite=0 | 0 重连 / nonfinite=0 / gap 1.027s | 健康 |

S3-C 口径（`smp>=45 AND det>=30 AND ratio>=0.75`）在本次 v2 评价下全部不满足，`s3c_pass=false`；`pass=false` 保留。v1 评价保留，不与 v2 直比。

**用户观察到的两种失败态**：
1. 只朝左走直到被打死。
2. 向左下角跑，在角落一直翻滚直到被打死。

**离线回放验证**（用修复前录制 `episode_0347..0385` 的逐帧 raw obs 喂给新 `_safe_roll_dir8`）：
- 旧 DET 局 roll-only 占 17.7%；新 fallback 选向分布 `7(左)=445 / 3(右)=379 / 2(右上)=254 / 8=140 / 1=100`，**没有 6(左下)**。
- 说明"向左下角跑"不是 fallback 选出来的——fallback 只在 `roll=1 且 move=0` 时介入；策略直接输出 `move=6` 时它管不到。
- "只朝左走"同理：策略 argmax 持续输出 `move=7`（回放中上次非零 move 也是 7 占 955/1318），fallback 不改变有 move 的动作。

**关键解释（ADR-040 已修正归因）**：`ckpt_501341.zip` 是在 **wrapper v1**（roll-only 恒向右）下训练的；重评换成 **v2**（朝中心 + 墙感知）属于 **OOD**，SMP 从 31.77 掉到 24.16 是语义迁移代价，**不是 fallback 本身变差**。ADR-039 的"train/eval 共用同一 wrapper"只保证代码一致，不能让旧 ckpt 自动适配新语义。DET 主因仍是 argmax 锁死方向动作，fallback 管不到。

**评估未录制**：`eval_ppo.py build_env()` 只接 `Telemetry`，不接 `SessionRecorder`，无 `--record` 参数，因此本次无逐帧 JSONL 可复核；上述回放基于上一轮录制。

### 第 2 步：B（ADR-040 已批准，✅ 完成）

触发条件成立：v2 评价下 `det=14.43 < 30` 且 `smp=24.16 < 45`。

- [x] ADR-040 落盘（wrapper v2 固定 + `wrapper_semantics` + `ent_coef` 0.003 + 停止规则）
- [x] 从 `ckpt_501341.zip` 续训，`ent_coef=0.003`，`reset_num_timesteps=False`，先跑 1M → `end_step=1501789`（目标 1501341，`n_steps=1024` 对齐超出），`s3b_train_summary.json pass=true`
- [x] 每 50k checkpoint + 5 det / 5 smp eval（`--record`），记录 det/smp 熵 → 19 个检查点全绿，0 重连 0 NaN
- [x] 增量 500k / 1M 各跑完整 20 局（10 det + 10 smp），按 S3-C 分项口径判 → 两次均 `s3c_pass=true`（见 §2.6）
- [x] 停止规则判定（22:47 用户决定：**继续执行，豁免本次触发**）：702045 → 752221 连续 2 次 DET/SMP 双降（DET 60→55.45→29.46、SMP 60→58.19→55.99）形式上触发停止条件；但 60s 是评估上限，60→55 属上限回落而非退化，且 802397 已恢复 DET 60.00 / detH 0.685。用户判据：继续跑到增量 500k 完整 20 局再定，不因上限噪声停训。规则本身不改，本次为一次性豁免并留痕。
- [x] 停止规则全程监控：豁免后无连续双降（均 <55s）触发；DET 未坍缩、SMP 稳定在 50–60s → **不转 Step 3**
- [x] 退火判定：最终 DET 53.524 / SMP 59.953 / ratio 0.8928，DET 已远超 30s 门槛 → **不需要退火至 0.001**

### 2.6 第 2 步最终结果（2026-11-26，两次完整 20 局）

**结论：S3-C 分项口径全部满足，`s3c_pass=true`（两次）；恢复任务达成，无需进入 Step 3。**

| 指标 | 增量 500k `s3_eval_v2_1003101.json` | 增量 1M（最终）`s3_eval_v2_1501789.json` | 门槛 |
|---|---|---|---|
| sampled mean | 59.657s | **59.953s** | ≥45s ✅ |
| det mean | 60.000s | **53.524s** | ≥30s ✅ |
| det/smp | 1.0057 | **0.8928** | ≥0.75 ✅ |
| det 中位数 / min / max | 60 / 60 / 60 | 58.95 / 35.48 / 60 | 参考 |
| smp 中位数 / min / max | 60 / 56.57 / 60 | 59.955 / 59.89 / 60 | 参考 |
| det / smp 动作熵 | 0.668 / 1.107 | 0.689 / 1.170 | 参考 |
| episode_count | 20（10+10） | 20（10+10） | 20 ✅ |
| 重连 / nonfinite | 0 / 0 | 0 / 0 | 0 ✅ |
| **`s3c_pass`** | **true** | **true** | — |

**训练汇总**：`s3b_train_summary.json` `stage=S3-C-B-resume`、`wrapper_semantics=v2`、`ent_coef=0.003`、`start=501341 → end=1501789`、`pass=true`、`interrupted=false`、`fatal=null`；`paused_ok/ts_ok/decision_clock_ok` 全 true，193218 稳态样本 `ts=2.00`、0 重连、`nonfinite=0`。
注：summary 内 `hyper.ent_coef=0.01` 是 `HYPER` 模板常量，实际生效值以顶层 `ent_coef=0.003` 为准（resume 时覆盖，已离线验证）。

**逐局说明**：最终评估 20 局中 10 局 SMP 全部活到 ~60s（`reason=timeout`）；DET 有 5 局在 35.48–59.50s 死亡，但 det mean 53.524s 仍远超 30s 门槛。`survival_s` 上限为 60s（`min(total_dt,60)`），故 60s 表示撑满评估窗口被软重置，不是自然死亡。

### 第 3 步：D（最后手段）

触发条件：C+B 后仍"靠墙就死"。

- [ ] 加 scalars 墙距或 action mask
- [ ] 新 ADR + obs 版本 + 重训（旧 ckpt 不兼容）

## 3. 命令

所有命令在 `D:\AI_dungen` 下执行（PowerShell / Git Bash 均可）。

### P2 只读控制台（可选，与训练/评估并行）

```bash
.\.venv\Scripts\python.exe .\scripts\console.py
```

- 只读 UDP 8767；**不占用**训练/评估使用的 TCP 8765，不会控制游戏。
- 可选参数：`--port 8767 --fps 30 --window-pos 1920,0`（副屏）。
- 只允许一个实例：第二个实例 bind 失败会打印错误并 `exit 2`。
- 若训练/评估已带 UDP 发送且控制台未开，无需改命令；反之想避免占用时给训练/评估加 `--no-udp`。

### 离线单测（游戏无需启动）

```bash
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

### 实机重评（游戏已关闭，待启动后执行）

前置：启动《挺进地牢》→ 进入 1-1 固定训练场 → `F4` 开启插件训练态 → 确认 TCP 8765 监听。

```bash
.\.venv\Scripts\python.exe .\scripts\eval_ppo.py --ckpt artifacts\ppo\ckpt_501341.zip --episodes 20 --out artifacts\ppo\s3_eval_500k_reval.json
```

可选关闭 UDP 避免占用控制台：加 `--no-udp`。

### 降熵续训（ADR-040，从 ckpt_501341）

```bash
.\.venv\Scripts\python.exe .\scripts\train_ppo.py --timesteps 1000000 --out artifacts\ppo --seed 20261108 --timescale 2 --resume artifacts\ppo\ckpt_501341.zip --ent-coef 0.003 --record --full-eval-every 500000 2>&1 | tee artifacts\ppo\train_s3c_b.log
```

### 分项 JSON 结构（评估输出）

```json
{
  "ckpt": "ckpt_501341.zip",
  "wrapper_semantics": "v2",
  "episode_count": 20,
  "det_mean_survival": 0, "det_median_survival": 0,
  "det_min_survival": 0, "det_max_survival": 0,
  "smp_mean_survival": 0, "smp_median_survival": 0,
  "smp_min_survival": 0, "smp_max_survival": 0,
  "det_smp_ratio": 0,
  "det_move_entropy": 0, "smp_move_entropy": 0,
  "mean_survival_s": 0,
  "pass": false,
  "flow": {}
}
```

`pass` 按 mean 判；median/min 用于识别"均值被单局 55.9s 拉高"（本次 SMP 有 14.6s 与 55.9s 两极值）。
S3-C pass 另按 §0 口径判，写在 `s3c_pass` 字段，不与 `pass` 混用。

## 4. 证据纪律

- `artifacts/ppo/s3_eval_500k.json` 的 `pass=false` 不删不改。
- 重评写新文件 `s3_eval_500k_reval.json`，保留原始对照。
- `s3_eval_100k.json` 的 `step=406109` 加 `label`（resume-run first chunk），不改原数值。
- 每次重评保留 `flow`（0 重连、`nonfinite_obs_fields`）。
