# S3 重训（固定房）—— ADR-051

> 唯一方案：`docs/00-status/DECISIONS.md` ADR-051。本文件记录阶段划分、验收判据与实施证据。
> 前置：固定房 ADR-050 ✅ 实机验收通过；旧 S3-C 卡门/逃逸判失败（`docs/30-reports/S3-failure.md`）。

- **状态**：✅ **阶段 0/1/2 全部完成**（阶段 2 additive 字段实机验收 PASS，2026-12-17 12:19）；**阶段 3 从零 100k 训练 + 20 局 eval 待启动**（另 ADR-052 启动快捷键 ✅ 已实现，见 RUNBOOK §20）
- **更新**：2026-12-17

---

## 0. 为什么要先补评估链再训

`S3-failure.md` §3.3 / `NEXT.md` 要求 20 局 eval 带 `room_escape_count=0`、`door_camping_ratio<10%`，但重训前核对发现：`eval_ppo.py` / `train_ppo.py` 的 `s3c_pass` **从未读 escape/camping**；C# `arena_escape` 只在日志（1s 限流），按 ADR-050 不进 obs schema。若直接重训，20 局 eval 会在缺字段下再次报“通过”，与旧卡门假阳性同构。故 ADR-051 先补数据通路，再训。

---

## 1. 四项已锁决策（用户拍板）

| 决策 | 选择 | 备选（否决） |
|---|---|---|
| escape 数据通路 | C# additive 字段（room.fixed / escape_count） | Python 几何推算 / 日志解析（均不可靠） |
| 训练规模 | 从零 100k 分块探路，再决定是否续训 | 直接 500k / 续用旧 ckpt（学了卡门） |
| door_camping | 固定房无门，标 N/A（`door_camping_ratio=null` + basis） | 贴墙低速检测（误伤正常躲避） |
| 旧 payload | `escape_source=unavailable`，**不计 pass** | 缺省当 0（旧 DLL 冒充通过） |

---

## 2. 四阶段与验收

### 阶段 0：补 `S3-failure.md` 实机数据 ✅（2026-12-17）

- 固定房验收证据接进失败报告；状态改为“环境漏洞已修复、重训见 ADR-051”。
- 无代码改动。证据：`docs/30-reports/S3-failure.md` §5/§6。

### 阶段 1：评估链 additive 字段 + 离线验收 ✅（2026-12-17）

**改了什么**
- `game/EtgGym/Plugin.cs`：room 对象加 `fixed`（`IsFixedArenaReady`）、`escape_count`（`ArenaEscapeCount`）；schema 仍 `version=2`，既有字段不动，`base_x/base_y` 复用不重复加。
- `python/etg_gym/env.py` `_info()`：读 `room.fixed/escape_count`；字段缺失标 `escape_source="unavailable"`、`escape_count=-1`（哨兵）。
- `scripts/train_ppo.py` `evaluate_same_env()`：逐局记 `room_escape_count`/`escape_source`/`fixed`；聚合出 `escape_source`、`all_episodes_fixed`、`door_camping_ratio=null` + basis；full-eval `s3c_pass` 加 additive+零逃逸+全 fixed 判据。
- `scripts/eval_ppo.py`：payload 输出上述字段；`s3c_pass` 加同样硬判据。
- 新增 `scripts/s3_retrain_smoke.py`（纯离线，不连游戏/8765）。

**验收（全部通过）**
- `scripts/s3_retrain_smoke.py` → `artifacts/s3_retrain_smoke.json` `pass=true` **8/8**：新字段解析 / 旧 payload 兜底 / 半字段兜底 / additive 零逃逸聚合 / additive 逃逸聚合 / unavailable 不通过 / 两个 `s3c_pass` 判据含 escape 项 / C# additive 字段与 version=2。
- 回归：`p2_smoke`、`p3_smoke`、`p4_smoke` 均 `pass=true`；`unittest` 10/10；Python `py_compile` 通过。
- 编译 Debug/Release 均 **0 错 0 警**；Release DLL `4f61a9e0…04efbf`（阶段 2 已部署）。

### 阶段 2：编译产物部署 + 实机确认（✅ 通过，2026-12-17 12:19）

**执行情况**
1. ✅ 游戏已关闭（无 EtG 进程，不强杀）；
2. ✅ 旧 DLL `8898197B…D4B5303` 备份到 `artifacts/deploy_backup/20261217_120818/EtgGym.dll`（+ `.pdb`）；
3. ✅ Release `4f61a9e0…04efbf` 已部署到 `<游戏>\BepInEx\plugins\EtgGym\EtgGym.dll`，SHA256 校验一致；
4. ✅ 用户重启游戏（PID 7288）→ Pilot → Foyer → F4 canonical；
5. ✅ 连只读 TCP 客户端抓**真实 raw obs JSON**（不是静态日志行），确认 `'version':2`、`room.fixed=True`、`room.escape_count=0`、`base=(263,6)`、`dims=(20,20)`；383 obs / 0 重连 / 0 `arena_escape` / 0 NaN / 0 fallback / 3 敌交战（4 次死亡拦截）。

**验收**：全部满足，`verdict=PASS`。证据 `artifacts/fixed_arena_live/20261217_1219_phase2_verify/acceptance_summary.json`（+ `LogOutput.before/after.log`、`echo_test.out`）。步骤见 RUNBOOK §21。

**关键区分**：固定房阶段就有的日志行 `room tag=... fixed=True escape=0` **不能**证明 additive 字段进 obs；本次用 TCP 客户端读到原始 obs JSON 的 `fixed`/`escape_count` 才是阶段 2 的确证。

### 阶段 3：从零 100k 训练 + 20 局正式 eval（🟡 训练中，2026-12-17 12:24 起）

后台 task `i9dp11`：`--timesteps 100000 --out artifacts/ppo_retrain --seed 20261108 --timescale 2 --record`（不 `--resume`），日志 `artifacts/ppo_retrain/train_100k.log`。已确认 cuda、`learn(50000)` 开跑、游戏 `TrainingMode=ON`、8765 established。完成后跑 20 局正式 eval。

- `train_ppo.py --timesteps 100000 --chunk-size 50000 --seed 20261108`，**不用 `--resume`**；每块后 5 det+5 smp quick eval；100k 后跑 20 局。
- 输出目录用新根（如 `artifacts/ppo_retrain/`），不覆盖旧 `artifacts/ppo/` 证据。
- 20 局通过判据（ADR-051 §验收，缺一不可）：
  1. 20 局 = 10 det + 10 smp；
  2. `smp>=45s`、`det>=30s`、`det/smp>=0.75`；
  3. `room_escape_count==0` 且 `escape_source=="additive"`；
  4. `door_camping_ratio=null` + `door_camping_basis="not_applicable_fixed_arena_no_doors"`；
  5. `reconnects==0`、`nonfinite_obs_fields==0`；
  6. 房间 canonical：`room_base=(263,6)`、`dims=(20,20)`，无 fallback/base_not_seeded/EnsureFailed。
- 100k 后是否续训到 500k 另行决策，本阶段不自动批准。

---

## 3. 本阶段不做

- ❌ 不强杀游戏、不在游戏运行时覆盖 DLL。
- ❌ 不续用旧 `ckpt_1501789`（学了卡门）。
- ❌ 不覆盖旧 20 局 / 旧 ckpt / 旧 eval JSON。
- ❌ 不改 obs space 形状 / reward / 存档 / `QuickRestart` / 运行时换角色 / 全局硬房间守卫。

---

## 4. 证据表

| 内容 | 路径 |
|---|---|
| ADR-051 | `docs/00-status/DECISIONS.md` ADR-051 |
| 阶段 1 离线 smoke | `artifacts/s3_retrain_smoke.json`（8/8 `pass=true`） |
| 阶段 1 回归 | `artifacts/_regr_p2_smoke.json` / `_regr_p3_smoke.json` / `_regr_p4_smoke.json` |
| 阶段 1 Release DLL（阶段 2 已部署） | `game/EtgGym/bin/Release/EtgGym.dll` `4f61a9e0…04efbf` |
| 回滚点（旧 DLL） | `8898197B…D4B5303`（部署前备份到 `artifacts/deploy_backup/20261217_120818/`） |
| 固定房验收（前置） | `artifacts/fixed_arena_live/20261217_1145_final/acceptance_summary.json` |
