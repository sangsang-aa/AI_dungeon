# 已知问题记录（程序 / 数据 / 流程）

更新时间：2026-12-21。范围：ADR-050 ~ ADR-089 期间出现过的问题；已修复的给出修复位置与证据，未修复的标注为"保留近似 / 局限"。
证据来源：`docs/00-status/SESSION_LOG.md`、`docs/30-reports/fixed-room-audit-20261221.md`、`docs/30-reports/adr084-alignment.md`、各 `artifacts/` 评估 JSON 与失败日志。

## 1. 影响训练结果的根因

### 1.1 动作-状态时序错位（已修复，ADR-084；影响最大）

- **问题**：规则示范加载器 `python/etg_gym/bc_data.py:286` 直接取同一行的观测与动作；但 `python/etg_gym/wrappers.py:668` 在环境返回后才取最新状态、与刚执行的动作写入同一行，`scripts/eval_rule_bot.py:128` 是先观察再选动作。结果是训练在学"刚才做了什么"，部署要回答"接下来做什么"。
- **实证**：对 ADR-071 的 20 局规则示范逐局重置 RuleBot 复算——同一行动作一致 **3,859 / 14,332（26.93%）**，下一行动作一致 **14,332 / 14,332（100%）**。ADR-081/082 训练数据（`bot_only=true`，原始示范 14,352 步 + 重标 13,574 步 = 27,926 步）中至少 **10,473 步（37.50%）**原始标签与当前状态教师决策不同。
- **影响范围**：所有加载规则示范（`--bot-root`）的实验受污染——ADR-072、073、075~079、081、082（重标加载器语义正确，但原始示范部分错位；ADR-081/082 已实证，其余按同一加载器机制推断、未单独复测）。真人示范路径与 PPO 采样路径未被证实受此影响。
- **修复**：ADR-084 改为同一文件、同一局内"当前状态配下一行动作"，跳过重置/终止边界，丢弃无后继末帧。14,332 组重建输入逐元素一致、教师重算标签 100% 一致；`tests/test_bot_timing.py` 3 项测试。
- **效果**：训练集换向命中 7.74% → **67.70%**；确定性中位生存 37.4195 → **46.415s（+24.0%）**，活满 2/10；样本量 27,906。
- **教训**：时序错位未发现前，ADR-081/082 的"提升/回落"（37.4195 → 35.561）与"敌人特征缺口"归因都不可靠；修复后同样配方直接到 46.415s。

### 1.2 弹幕风险在实机恒为零（ADR-061 Stage B INVALID → ADR-062 A′ 修复）

- **问题**：`_point_threat()` 假设 `projectiles` / `room.enemies` 是 list，实机 raw obs 是 `projectiles={"items":[...]}`、敌人在 `room.enemies` 内 → 1,015 行可见弹幕风险全部丢失。
- **影响**：ADR-061 Stage B 判定 INVALID / INCONCLUSIVE，不能解释为"威胁策略失败"。
- **修复**：ADR-062 阶段 A′ 按 live raw 形状重包后重算（弹幕进 `{"items":...}`、敌人进 `room.enemies`）：弹幕风险 0.1437 → 0.1060（-26.29%）、方向改变 17.82%，扁平行与 raw 形状评分一致。

### 1.3 速度照抄捷径（ADR-070 诊断；ADR-075 起 v3 去玩家速度）

- **问题**：BC 段的动作几乎等于"把当前速度向量量化成 8 方向"。
- **数据**：BC 段占 83%（4,282/5,150）；接管后首条 BC 动作=刚按方向 93–95%；基线 `action=quantize(velocity)` 在 15 局人类数据准确率 **0.9598**，ADR-068 全 obs 0.9393，清零 vx/vy/speed 后降到 **0.3182**（仅清 speed 0.9010，仅清 vx/vy 0.3684）。
- **处理**：ADR-075 obs v3 去掉玩家速度列；q 蒸馏线用 `--mask-velocity` 遮蔽。

### 1.4 奖励偏好小位移 / 早死排序倒挂（审计发现，未改 reward）

- **问题**：`python/etg_gym/env.py:120` 在 8 步窗口就绪后按净位移与方向一致性折算存活时间（最低只计 15%），再扣失血/死亡 → 压低小范围避弹的得分。
- **数据**：累计有效时间/相邻帧游戏时差之和——真人 77.75%，规则 31.15%；ADR-059 的 10 局确定性 PPO 共 45 对，其中 6 对较早死亡者总分更高（例：13.13s 得 −4.2247 vs 15.47s 得 −4.5772）。
- **状态**：已记录；协议冻结 reward，未改。

## 2. 我这边（ADR-079~082）的程序 bug

| 编号 | 现象 | 根因 | 修复 / 回归 | 证据 |
|---|---|---|---|---|
| B1 | ADR-079 训练启动 `KeyError`（`kvC9GW` 1m01s exit=1） | 新日志读扁平结构 `episodes[0]['scalars']`，实际为 `episodes[0]['obs']['scalars']` | 改读 `obs` 下；smoke 加源码契约断言禁止旧扁平访问 | 提交 `c721449`；`adr079_history_smoke.py` 7/7 |
| B2 | ADR-079 smoke 期望写错 | 历史 padding 断言按"首帧重复"写，实际是"前 K 帧顺序拼接" | 修正断言 | `adr079_history_smoke.py` |
| B3 | ADR-081 训练维度不匹配 `mat1 128x4152 vs 3991x256` | v4 分支把 `base_scalar_dim` 重置为单帧 23，覆盖了 K=8 乘数 → obs_space 23 维 vs 数据 184 维 | 历史堆叠后从真实 episode 重推 scalars/rays 维度；加 grid/rays/scalars 形状一致性断言 | `train_failed_dim_mismatch.log` |
| B4 | ADR-081 修后报 `grid channels mismatch`（718 vs 4） | 把 stacked grid 的 `shape[0]=steps(718)` 当通道数 | 改读 `shape[1]=4` | `train_failed_grid_check.log` |
| B5 | ADR-081 eval `--device auto` 报 `UntypedStorage tagged with auto` | `eval_bc.py` 用了 `train_ppo.resolve_device()`（返回原始字符串，不是 `torch.device`） | 改用 `bc_train.resolve_device()` | `eval_smoke_2ep_auto_failed.log` |
| B6 | ADR-081 eval 的 `history_k` 校验只放行 v3 | v4 被校验拦住 | 放宽为 v3/v4（ADR-082 再含 v4.1） | `scripts/eval_bc.py` |
| B7 | ADR-082 草案维度算错 | 写"rays 104→116、K8 928"，实际 `12×7 + 4×7 = 112`、K8 `896` | 实现前核算并在 ADR-082 顶部批注勘误，按 112/896 实施 | `artifacts/adr082_enemy_threat_obs_v41/stage0_smoke.json` 10/10 |
| B8 | eval 输出写到旧根（ADR-058/059 时期） | `--move-only` 默认输出路径硬编码 `ppo_no_roll_1000ep`，换根后未同步 | 改为从 ckpt 父目录推导；JSON 移入新根，旧证据未覆盖 | `SESSION_LOG` 2026-12-17 |
| B9 | 管道吞掉失败退出码 | `\| tee` 把 Python 退出码吞成 0 | 命令统一加 `set -o pipefail` | `SESSION_LOG` 2026-12-17 |

## 3. 文档 / 判断失误

- **C1 步数写错**：ADR-078 文档写 `28,926`，实际 `27,926`（已全局更正）。
- **C2 锚点失配**：ADR-080 更新 NEXT 时状态锚点不匹配、未同步；单独补提交。
- **C3 归因走偏**：ADR-081/082 期间把 BC 表现差归为"观测层缺敌人威胁特征"，做了 v4.1；真正根因是 1.1 时序错位。教训：任何"策略没学会"的判断，先复核监督信号（配对、标签、形状），再改特征/模型。

## 4. 环境 / 运行问题（非代码 bug）

- **D1 游戏未启动**：ADR-079 eval `7sJHH1` 8s 退出，TCP 127.0.0.1:8765 不可连，未执行 episode、未写证据；需启动游戏（选 Pilot、进 1-1、按 F4）后从零重跑。
- **D2 TCP 连上但不回 observation**：ADR-082 2 局探针 `bfpEzM` 10s 报 `RuntimeError: TCP observation failed: timed out`；重启游戏后恢复（det 30.687s / smp 20.824s）；失败日志另存 `eval_smoke_2ep_tcp_timeout_failed.log`。
- **D3 中途误关游戏**：ADR-051 eval 期间 TCP 10054 断连；归档为 interrupted，不覆盖证据。
- **D4 固定房首轮实机失败（ADR-050）**：C# `EnsureFixedArena()` 里 `proto.OnAfterDeserialize()` 引发 `Object reference not set`，6 次 `fixed_arena_fallback=seal_entrance`；删除该行（保留 `UpdatePrecalculatedData()`）后修复。

## 5. 保留的近似 / 局限（未修，需知悉）

- **E1 子弹 ETA 是径向近似**（`obs.py:381`）：径向缺口/接近速度会把斜擦也列为紧迫。真人回放 ETA≤0.5s 的 5,936 个观测中 4,274 个不会相交；规则 9,390 / 11,378；反向各漏 6 / 3 个相交样本。属几何对照，不能直接推断命中率。
- **E2 回放重建 sealed 差异**（`bc_data.py:107`）：用"是否有敌人"推断 sealed，实机由 `Plugin.cs:1883 IsSealed` 给出；v4/v4.1 对比直接打包 scalars[8] 从 0 变 1（只核实 1 个 reset 样本）。
- **E3 时间输入饱和**（`obs.py:299`）：`time/60` 在 27,293 可比帧全部饱和；历史窗口覆盖真实时长随步距变化。
- **E4 PPO 入口默认 v2 obs**（`train_ppo.py:155`）：近期 v4/v4.1 走 BC 交叉熵，reward 仅用于记录/评估。
- **E5 真人输入同帧准确率虚高**：同一帧速度按 8 方向 + 0.20 死区量化可还原 12,440/12,961 步当下按键，但在接下来改变指令的 2,747 步中只猜中 52 次新指令。
- **E6 核验脚本重连计数**：`verify_adr086.py` 接收失败会中止，汇总中重连字段固定为 0，没有独立连接计数器。
- **E7 ADR-088 长停步占比 13.55% vs 真人 6.9%**：综合验收 `passed=false`；用户接受该差异，阶段已收口。
- **E8 ADR-089 停步起步率**：远弹道、连续停步第 3 步起步率 AI 7.2% vs 真人 26.0%；已记录为后续改进点。

## 6. 结果对照（受污染 vs 修复后）

| 实验 | 配置 | 确定性结果 | 备注 |
|---|---|---|---|
| ADR-079 | v3h BC（K=8） | det_median 28.8825s | 受 1.1 影响（推断） |
| ADR-081 | v4 BC（K=8） | det_median 37.4195s | 受 1.1 影响 |
| ADR-082 | v4.1 BC（K=8） | det_median 35.561s | 受 1.1 影响 |
| ADR-084 | 时序对齐修复 + v4 BC | det_median 46.415s，活满 2/10 | 修复后 |
| ADR-085 | 多步轨迹风险 + 真人 BC + PPO | 20/20 满时 60s，失血 1.05/1.20，切换 1.18/6.13 次/s | 保留基线之一 |
| ADR-086 | 消融 | 无预测 BC 0/20、带预测 BC 19/20、PPO 20/20 | — |
| ADR-087 | 去固定扣分 BC | 确定 5/10、采样 10/10（失血 2.25/1.15） | — |
| ADR-088 | 固定 PPO 权重 + 温度 0.55 | **20/20 满时 60s**，失血 0.825，切换 3.17 次/s，长停步 13.55% | 当前保留配置 |
