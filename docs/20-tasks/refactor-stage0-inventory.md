# 重构阶段 0：资产清单与迁移方案

> 第 7 节四项资产决议继续有效。阶段 1 的训练顺序见 [ADR-200 分支主线](../10-design/branch-framework.md)，规则蒸馏与独立技能训练暂缓。下文保留当时计划。

- **日期**：2026-12-26
- **状态**：✅ **盘点与 4 个确认问题均已由用户拍板**（2026-12-26 用户回复“都批准”，见第 7 节）；清单内文件只读，不移动/不删除旧文件
- **上游**：`ADR-175`、`docs/20-tasks/refactor-action-modules.md`
- **用途**：给阶段 1 及以后提供“哪些保留、哪些归档、哪些作废、哪些重构”的唯一清单。

> 本阶段只做盘点。不要因为清单里写“归档/作废”就删除文件；旧证据全部保留。

---

## 1. 保留为底座（可复用）

| 路径 | 内容 | 处理 |
|---|---|---|
| `game/EtgGym/` | C# 插件、fixed arena、roll 接口、ProjectileProbe/RollEvidence/ShotVelocity | ✅ 保留；本轮不改 C#/DLL |
| `game/EtgGym/Arena/ArenaController.cs` | 固定 20×20 空房、3 敌、SoftReset、roll | ✅ 保留 |
| `python/etg_gym/env.py` | Gym 环境、reset/step、reward | ✅ 保留；后续按模块拆分 |
| `python/etg_gym/obs.py` | grid/scalars/rays 观测 | ✅ 保留 |
| `python/etg_gym/wrappers.py` | DemoA / Telemetry / wall / threat / roll 等 wrapper | ✅ 保留；重构时拆出实验性 wrapper |
| `python/etg_gym/ipc.py` | TCP 客户端 | ✅ 保留 |
| `python/etg_gym/telemetry.py` / `recorder.py` | UDP 遥测、JSONL 录制 | ✅ 保留 |
| `python/etg_gym/policy_probe.py` | P3 策略探针 | ✅ 保留 |
| `python/etg_gym/rule_bot.py` | **ADR-071 规则 bot** | ✅ 保留；move-only 20/20 60s，作 move 模块 baseline |
| `python/etg_gym/outcome.py` / `horizon.py` | 结果/时限辅助 | ✅ 保留（先不改语义） |
| `python/etg_gym/bc_data.py` / `human_demo.py` | BC/真人数据读取/协议 | ✅ 保留；需核对数据路径与格式 |
| `scripts/` 核心入口 | `build_deploy.ps1`、`train_ppo.py`、`eval_ppo.py`、`eval_rule_bot.py`、`console.py`、`p2/p3/p4_smoke.py`、`check_env.py`、`launch_*.bat` | ✅ 保留；后续加模块入口，不直接删旧入口 |
| `scripts/record_human_demo.py` / `record_human_teleop.py` | 真人 demo/teleop 采集 | ✅ 保留（若有效数据存在，作为专家来源） |
| `scripts/bc_train.py` / `run_dagger.py` | BC/DAgger 脚本 | ✅ 保留；后续迁移到 `training/` |
| `tests/` 核心测试 | `test_action_wrapper.py`、`test_dodge.py`、`test_horizon.py`、`test_outcome.py`、`test_episode_ppo.py` 等 | ✅ 保留；回归保护 |
| `docs/` 状态、失败报告、ADR 索引、固定房/console 文档 | 见 `docs/00-status/ADR-INDEX.md` | ✅ 保留；只追加/整理，不删历史 |
| `artifacts/fixed_arena_live/`、`adr071_rule_bot/`、`adr134_512/`、`adr135_*` | 固定房、规则 bot、基线、roll 接口证据 | ✅ 保留作基线/对照 |
| `D:\VS Code\ETG_selfLearning` | 独立学习区 | ✅ 保留原位；不并入工程 |

---

## 2. 只作历史/负结果（保留但不再作为主线）

| 路径/资产 | 判定 | 说明 |
|---|---|---|
| `artifacts/ppo/`、`ppo_fixedseed/` | ⚠️ 历史 | 旧 S3 53.5/59.9（卡门/随机房）不可作底模 |
| `artifacts/ppo_no_roll_1000ep*/` | ⚠️ 负结果 | move-only/reward shaping 约 20s；只作 baseline |
| `artifacts/adr060_wall_escape` ~ `adr062_threat_fix` | ⚠️ 负结果 | wall/threat wrapper 未过门 |
| `artifacts/adr146_*` ~ `adr173_*` | ⚠️ 归档 | roll 信用/方向/双红实验；不作为底座 |
| `artifacts/adr174_offline_credit/` | ⚠️ 停点 | 最新离线 `fail`；保留报告，不继续调参 |
| `scripts/adr062_*` ~ `adr174_*` | 🗄 归档 | 实验脚本；保留可追溯，不作为新训练入口 |
| `tests/test_adr1*` | 🗄 归档 | 对应实验的回归；保留，不删除 |
| `python/etg_gym/roll_*.py`（roll_loop/roll_ppo/roll_gate/roll_split/roll_trial/roll_guidance 等） | ⚠️ 归档 | ADR-135~174 的 roll 主线；新方案不再按此扩展 |
| `docs/50-references/roll-direction-credit/` | 📚 参考 | 理论/论文/快照；保留作为学习材料 |
| `artifacts/sessions/`、`artifacts/ppo/sessions/` | 📦 数据 | 旧数据保留；训练前需按新 schema/标签筛选 |

**原则**：这些不是“垃圾”，是**负证据**；能用来做 baseline、复现失败和训练数据审计，但不能直接当“通用底模”。

---

## 3. 不再使用/作废（禁止当通过证据）

- 旧 `ckpt_1501789` 及 53.524s / 59.953s：随机房间 + 卡门 + 门未关，已作废；
- 任何靠卡门/贴墙/逃出 1-1 Entrance 的策略；
- 任何 `s3c_pass` 旧结果，除非通过固定房 + 新环境验收；
- 不覆盖、不删除旧证据；只在新文档/新目录中记录“作废”。

---

## 4. 旧训练结果可用性矩阵

| 旧结果 | 能用作底座？ | 具体用法 |
|---|---|---|
| C# 固定房/roll 接口 | ✅ 是 | 直接保留 |
| env/obs/action/telemetry/recorder | ✅ 是 | 新训练管线基础 |
| ADR-071 规则 bot（move-only） | ✅ 是 | move 模块 baseline / 下界；不能当 move+roll demo |
| ADR-134 512 局（move-only） | ⚠️ 只作 baseline | 可作对照；不是通用底模 |
| 旧 PPO 21s/17s | ❌ 否 | 负结果/诊断；不要继续微调当底座 |
| 旧 `ckpt_1501789` 53s | ❌ 否 | 作废，仅历史记录 |
| ADR-174 离线结果 | ❌ 否 | 负结果；不进入实机、不调参续命 |
| 旧 JSONL/rollout | ⚠️ 视数据质量 | 先筛选动作语义/奖励版本；不能无脑混入新 BC |

---

## 5. 学习文档盘点

位置：`D:\VS Code\ETG_selfLearning`（工程外，不移动）

| 内容 | 状态 | 对重构的作用 |
|---|---|---|
| `README.md` / `AGEMTS.md` / `docs/01-学习路线.md` | ✅ 已有 | RL/PPO/环境基础 |
| 14 天路线：CartPole、Gymnasium、wrappers、PPO、TensorBoard、GridWorld、Dict+CNN、reward hacking | ✅ 已有 | 基础足够；不是移除对象 |
| `notes/day*.md`、`tb/`、`ppo_cartpole.zip` | ✅ 已有 | 个人学习记录，保留 |
| **缺口** | ⚠️ 待补 | BC / DAgger / 课程 / 域随机化 / 分层技能 / OOD 评估 / VLM/LLM 高层 |

结论：**保留学习文档原位；后续在学习区新增模块，不要搬进工程 `docs/`。** 工程只链接路径。

---

## 6. 建议的目录迁移方案（后续阶段，不是本轮执行）

只在 Python 侧新增/迁移，C# 不改：

```text
python/etg_gym/
  # 现有核心：env/obs/wrappers/ipc/telemetry/recorder/policy_probe/rule_bot
  skills/
    base.py
    move.py
    roll.py
    dodge.py
  data/
    sessions.py
    labels.py
  training/
    bc.py
    dagger.py
    ppo_residual.py
  evaluation/
    module_eval.py
    ood_eval.py
```

迁移原则：

1. 先新增 `skills/`、`training/`、`evaluation/`，旧文件不移动；
2. 新入口只调用新模块；旧脚本保留作历史回归；
3. 不在本阶段改 C#、obs schema、奖励、固定房、判据；
4. 旧 ADR/脚本/数据不删除；新目录单独产出。

---

## 7. 阶段 0 用户确认决议（2026-12-26 用户回复“都批准”）

- [x] **旧 `roll_*` 线和 ADR-146~174 脚本保持原位归档、不移动**。新增重构模块走并行新目录，不改 `python/etg_gym/roll_*.py` 与 `scripts/adr146_*`~`adr174_*` 的位置或行为。
- [x] **保留 `python/etg_gym/rule_bot.py` 作为 move 模块 baseline**。ADR-071 `RuleBot` 原文件不改（保住历史证据 SHA-256），新模块在 `skills/` 中以薄封装方式复用并验证逐帧输出一致；同时 ADR-134 `train512.zip` 仅作更强 PPO 对照基线，不当作本模块专家。
- [x] **旧有效 human teleop 数据保留；标签有效性采用“机器审计 + 用户最终确认”双层机制**：
  - 所有旧 human 数据原位只读保留；新增 `data/sessions.py` 审计代码负责客观检查（文件/seq 连续与 episode 边界、`info.human_move`/`human_roll` 标签存在性与合法范围、标签与 `action` 一致性、停步占比/时长退化、跨局或终止边界污染），并输出审计报告。
  - **“能否作为专家示范标签进入训练”最终由用户确认**（用户在看完审计报告后明确批准对应数据集）；未经用户明确确认标签有效的旧 human 数据，一律只作只读诊断，**不混入阶段 1 的 RuleBot BC 训练集**。
  - 已知作废数据直接写入排除名单（硬编码 + 自动退化检测双重拦截）：`artifacts/adr064_human_demo/`（2 局全部 `move=0`，`move0_frac=1.0`，对应 START_HERE 记载的 ADR-064 焦点互斥实机 INVALID）。初查 `artifacts/adr065_human_teleop/sessions` 15 局均为 ~59.95s 完整局、`info.human_move` 零缺失且与 `action[0]` 100% 一致、无起滚记录，暂列为“机器初检通过、待用户确认专家标签”的候选池，不在阶段 1 默认使用。
- [x] **接受“新目录并行、旧文件不搬”的重构方式**：先新增 `python/etg_gym/skills/`、`data/`、`training/`、`evaluation/`，旧文件原位保留；新入口只调用新模块，旧脚本保留作历史回归；不改 C#/DLL、obs schema、奖励、固定房与既有判据。

---

## 8. 验收

- [x] 资产分类完成：保留 / 负结果 / 作废；
- [x] 旧训练结果可用性矩阵写入；
- [x] 学习文档位置与缺口写入；
- [x] 阶段 1+ 的迁移目录草案写入；
- [x] 用户确认阶段 0 的 4 个问题（2026-12-26 “都批准”），允许进入阶段 1（move 模块 baseline，另立 ADR-176 写预注册验收标准后写代码）。

**本阶段没有移动/删除任何文件，没有改代码，没有训练/评估。** 阶段 1 的 20 局实机冻结 eval 仍需用户在单独实机窗口批准后运行。
