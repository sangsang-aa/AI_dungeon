# ADR-220 高压弹幕生存：`timescale=1` vs `timescale=2` 对照测试（预注册）

状态：预注册写定于实机采集前（2026-12-28）。目标：区分长局高压弹幕下“早死”究竟是**策略本身躲不开瞄准交叉弹幕**，还是 **2 倍速下决策/通信墙钟预算过紧（约 33.3 ms/拍）导致动作迟到**。本实验**只观测、不改模型权重、不改奖励、不改 C#/DLL**。

## 1. 固定实验条件

- 权重：ADR-220 长局冻结权重（`adr220_endurance.load_policy()`，SHA-256 记录于结果，跑前后校验不变）。
- 场景：ADR-220 官方长局同一 `item = plan()[-1]`（同一 5 敌点位布局 + 同一四向弹排 `sides`，`mixed` 混合敌阵容，`attack=True`）。
- 时间上限 `horizon = 240` 游戏秒（对应现实墙钟：1 倍速最多 240 s，2 倍速最多 120 s）。动作 argmax 在加 `choice["base"]` 之前确定，与 `horizon` 无关（代码已核实）。
- 样本量：每个倍率组 **N = 8 局有效完成局**（共 16 局）。

## 2. 倍率切换方式与 ABAB 平衡顺序

当前插件 `Timescale` 只在 `Awake` 读入 `_configuredTimescale`，TCP/F5 无法持久改倍率，故按官方 S3-A/S3-B 标准配置方式临时修改 `BepInEx/config/com.etggym.demo.cfg`：

- 仅改两行：`Timescale` 与 `AutoBoot`（自动选 Pilot 进 20×20 固定房，走内置 `TrainingBootCR` + `EnsureFixedArena`）。
- 临时修改前把原始 cfg 字节读入内存；脚本 `finally` 中**逐字节写回原 cfg**，校验 SHA-256 与 `frozen/setup.json["cfg"]` 一致；`Timescale=2, AutoBoot=false` 下重启游戏并跑 `restore` 归位到满血双红断开暂停。
- 顺序（消除“先跑/后跑”与手感/帧率漂移偏差）：
  1. Block 0（当前已在跑的 2 倍速会话，不重启）：`ts=2`，4 局（slot 0–3）。
  2. 重启切 `Timescale=1, AutoBoot=true`：Block 1 `ts=1`，4 局（slot 4–7）。
  3. 重启切 `Timescale=2, AutoBoot=true`：Block 2 `ts=2`，4 局（slot 8–11）。
  4. 重启切 `Timescale=1, AutoBoot=true`：Block 3 `ts=1`，4 局（slot 12–15）。
  5. 恢复原 cfg 并重启回 2 倍速归位。
- 每局必须双重证明当时真实倍率：
  1. 本局尝试目录 `plugin.log` 含 `[S3-A] decision clock started ... timescale={ts}.00`（正式接受的那次 attempt 日志）；
  2. `wire.jsonl` 相邻有效回执的 `Δgame_time / Δwall_time` 中位数落在 `[0.85, 1.15]`（ts=1）或 `[1.85, 2.15]`（ts=2）。

## 3. 样本隔离规则（绝不挑成绩）

- 每个 slot 独立目录，最多产出一个 `accepted` 完成局（`死亡` 或 `满 240s 生存`）。**绝不因早死、掉血多或存活短而重跑。**
- 官方 `accepted` 内置的技术故障自动隔离保持原样并如实登记（不隐瞒）：
  - `dt_clipped` 时钟跳变（满足官方 `clock_failure` 非致命、连续前缀规则）；
  - reset 残余速度导致的 `unexpected player origin`（官方 `accepted` 内层重试）。
  - 上述被隔离 attempt 的前缀游戏时长单独记入 `isolated_prefixes_s`，用于敏感性 Kaplan-Meier 对照与隔离频次对比（若 1 倍速时钟跳变更少也如实说明，注意 0.2s 游戏时间上限在两组对应不同现实墙钟：200 ms vs 100 ms）。
- 外层仅允许再隔离一类启动故障：首次连接后前 `<=3` 个非 reset 动作包内报 `Inconsistent transition`（插件 `resetWaitFrames` 33ms 插播旧回执），且 `plugin.log` 确认 `[idle] tcp-disconnect paused=True` 干净断开、`accepted.json` 不存在；每 slot 外层最多尝试 4 次。超出或非上述错误：记录 `error`，清理现场后继续下一 slot，不无限重试。
- 硬验收：每组有效完成局 `>=6` 才算有效对照（目标 8/8）；不足 6 组标 `invalid_sample_size`，不下统计结论。

## 4. 指标与统计（固定）

- 主终点：**限制平均生存时间 RMST(0–240s)**（Kaplan-Meier 曲线下面积，游戏秒；删失正确处理，右端 240s 未死记删失），附 bootstrap 95% CI（B=10000，固定种子 20261228，按局重抽样）及组间 RMST 差值 CI。
- 次终点：
  - Kaplan-Meier 中位生存时间（若 50% 生存率未跌破则记 `>240`）与 30/60/120/180/240s 生存率点估计；
  - 双侧 log-rank 检验 p 值（卡方 df=1）与置换检验 p 值（10000 次，固定种子）；
  - 平均每 60 游戏秒掉血（心）、每局到 30s 的掉血分布；
  - 动作延迟 `last_action_latency_ms` 的 mean/p50/p90/p99/max、超过各自单拍墙钟预算（ts=1: 66.67ms；ts=2: 33.33ms）比例、超过统一 33.33ms 阈值比例；
  - 非陷阱弹致伤占比（按 `course.hits` 增量回调口径，同 ADR-198）。
- 敏感性 KM：把因 `dt_clipped` 被隔离的非致命前缀按“在该游戏秒删失”一并并入对应倍率组 KM，检验结论方向是否对时钟隔离规则稳健。

## 5. 运行与产物

- 纯函数（KM/RMST/log-rank/bootstrap/倍率核验）先写单元测试并全绿，再启动实机采集。
- 脚本：`scripts/adr220_timescale_survival.py`；测试：`tests/test_adr220_timescale_survival.py`。
- 输出：全新目录 `artifacts/adr220_timescale_survival/<run_id>/`（`open("x")` 独占写 JSON，不覆盖），含 `summary.json`、`report.md`、各 block/slot 原始 `live.json`/`wire.jsonl`/`audit.json`/`pressure` 与所有失败 attempt 现场；日志尾部写真实退出码。
- 后台运行，逐 slot 落盘增量更新进度，禁止覆盖历史证据。不改生产模型、不改奖励、不提交 git。

---

## 6. 执行中修正附录（2026-12-28 17:43，在补跑启动前写定）

首轮 `ts_cmp_20261228_172023` 执行后发现一个与倍率无关的外部环境干扰，全部原始现场保留未动：

- **ts=2 已达标**：Block 0（slot 0–3）与 Block 2（slot 0–3）共产出 **8/8 有效完成局**（每局均通过 `plugin.log` 倍率日志与 `wire` 时间比双重核验）。
- **Block 1（ts=1）作废原因**：09:28:10 游戏窗口失去前台焦点（`plugin.log` 记录 `focus=False paused=True scale=0.00`，后续 diag `fg=WorkBuddy`），触发外部暂停（`owned=False`），插件按 ADR-029b 保留暂停导致后续 reset 超时；四局均未产出完成局。该干扰由人工切窗操作引发，不属于策略或倍率效应。
- **Block 3（ts=1）未产生任何游戏局**：重启后 `AutoBoot` 落地时游戏处于外部暂停态，开机自检 `restore` 首包 `reset` 5 秒超时、断开暂停未确认，随即进入编排器 `finally` 干净恢复。该目录 0 局游戏动作正式开始。
- **补跑方案（固定规则，执行前写定）**：
  - 以**单一干净 `timescale=1` 会话**补齐 8 个目标有效局，与首轮 Blocks 0+2 的 8 局 ts=2 做合并对照（统计函数、horizon=240s、种子 `20261228` 完全复用原预注册代码）。如实披露局限：ts=1 集中在后部单会话采集，ts=2 分布在前两个会话，存在部分时段顺序混杂，靠 `timescale` 逐局硬核验保证处理变量准确。
  - **开机与局间防失焦**：启动或局间游戏处于插件暂停时，先把游戏窗口切回前台并调为 1600×1200 客户区（不改变游戏逻辑）；开机自检 `restore` 失败时最多完整重启 4 次直至拿到干净的 ts=1 会话。
  - **零动作环境暂停替换规则**：某目标 slot 的 home 目录内所有 attempt 的 `wire.jsonl` 若**非 reset 动作包数恒为 0**（即外部暂停导致本局游戏一秒未走就被打断），允许在清理暂停后重试该目标 slot，每个目标 slot 最多 3 次环境尝试。被替换 home 原样保留并全部列入 `combined_summary.json` 的 `env_aborted_zero_action_homes`。
  - **有动作失败绝不重试**：一旦发过 `>=1` 个非 reset 动作包后失败（超时、时钟隔离用尽、外部中断等），**该目标 slot 直接记为无效且不重跑**（索引记入 `post_action_invalid_targets`），杜绝任何“活了太短所以重刷”的可能。
  - 合并有效样本硬门槛仍为每组 `>=6`；`summary.json` / `combined_summary.json` 均 `open("x")` 一次性写入。
