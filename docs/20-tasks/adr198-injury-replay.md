# ADR-198 首项离线复盘：非蓝霰录像回放、数据洗刷与 27 次受伤分类（验收先行）

2026-12-27 · 依据：[ADR-198 完美性收口清单](adr198-polish.md)“建议先做的一项”与 [NEXT.md](../00-status/NEXT.md)。用户指令：“根据最新的文档，先对最新的训练录像回放，按照要求洗刷数据，对受伤时刻进行分类”。

**本轮性质**：纯离线、只读历史证据、不连游戏、不改 C#/DLL、不改生产代码/奖励/权重、不训练、不调参。脚本 `scripts/adr198_injury_review.py`，单测 `tests/test_adr198_injury_review.py`。所有新产物写入全新目录 `artifacts/adr198_injury_review/review_<时间戳>/`（JSON 用 `open("x")` 独占创建），不覆盖任何历史证据，不提交 git（用户未要求提交）。

## 一、范围与数据洗刷规则（跑前固定）

1. **纳入范围**：仅 `artifacts/adr196_ppo/run01` 下 ADR-198 指定的三组冻结评估（模型 `train/update32.pt`，SHA-256 前缀 `323c30111f21`，完整值 `323c30111f2155ae2cc7a1d61591fb7622fca9109206316cc7ebea1f4dc9280e`）：
   - `sides`（三红加四向）10 局、`ordinary`（普通三红）10 局、`attack`（三红探针）3 局，共 23 局。
   - 每局只读 `accepted.json` 指向的 `attempt` 子目录，核对 `accepted.json`、`report.json`（同组逐局 `rows[i]`）、`live.json`、`pressure.json` 与 `wire.jsonl` 相互一致。
2. **明确剔除并逐条登记（洗刷清单）**：
   - `sides/01/0`：游戏时钟单步跳变约 207 ms（超 200 ms 规则）的失败尝试（`failure.txt` 存在、未被 `accepted.json` 接纳），零纳入；正式样本为 `sides/01/1`。
   - `run01/frozen`、`run01/train/000..127`（PPO 训练采样轨迹）、`run01/restore`（双红恢复）：不属于本次冻结评估 27 次受伤的统计母体，不混入。
   - ADR-197 蓝霰混合组（`artifacts/adr197_mixed`）：仅作泛化测试用途，按 ADR-198 规则**不参与选参、归因训练或本次 27 次统计**。
   - 软重置包与非 `status=="match"` / `gap=True` 的异常帧：先由 `Wire` 回放严格校验；若出现 `0 < dt <= 0.200001` 以外的步长，整局停止并报错（不静默跳帧）。
3. **受伤去重与口径**：
   - 单次受伤按掉血回执序号 `cur.seq`（区间 `[prev.time, cur.time]` 内 `hp` 减少，非死亡帧）去重，键为 `(group, episode, cur.seq)`。
   - 校验同一局相邻两次掉血回执间隔与 `invuln` 状态；若相邻两次掉血间隔 `<0.25s` 视为疑似同次伤害多拍重复，报错停止（不自动合并掩盖问题）。本次预期各组去重后 `sides 18 次 / 9.0 心`、`ordinary 8 次 / 4.0 心`、`attack 1 次 / 0.5 心`，合计 **27 行、13.5 心**，`death==0`。
4. **自由决策与动作锁**：
   - `trace[j]` 对应 `frames[j] -> frames[j+1]` 的区间；当拍策略动作是 `trace[j_hit][1]`（不得误用观测 `seq` 或拿错后一拍）。
   - `trace[j][3] is None`（`choice is None`）即 `env.lock != 0` 的方向锁步（滚动未结束时锁原方向），当拍动作标 `locked=True`；**最后自由决策**为最大 `j <= j_hit` 满足 `trace[j][3] is not None` 的索引。
   - 起滚决策点：该次翻滚（`roll.id` 或 `rolling` 由 False 转 True）对应的最近一次自由决策且 `action >= 9` 的帧；若受伤与翻滚无关则单列。
   - 按钮锁 `button`（上一起滚动作后的按钮冷却）：在 `decide` 中会把 logits `9..16` 置 `-inf`（当拍滚不可选），自由决策里保留但标 `roll_button_blocked=True`。

## 二、离线回放核验（Wire 纯内存回放，禁网）

- 用 `initial()` 创建 `AttackPPO` 并严格 `load_state_dict(torch.load(update32.pt)["net"])`；使用 `scripts.adr190_red.verify(..., live=False, attack=True)` 走 `Wire` 回放，断言：
  - 返回 `row == accepted.json["row"] == 同组 report.json["rows"][i]`；
  - 内部 `live.json` 的 `row/trace` 重放完全一致（特征、动作、价值、logp、奖励、终止）；
  - 返回 `pressure` 与落盘 `pressure.json` 完全一致；
  - 独立 `audit(home)` 的 `losses` 与帧 HP 差一致、合计失血等于 `row["damage"]`。
- 单测与正式运行均用 mock 禁止 `socket.socket.connect` 和 `etg_gym.ipc.EtgClient`，证明全程不触网。

## 三、致伤源判定（证据分级，不确定就写 unknown）

当前 C# 序列化只对**陷阱弹**接有 `PlayerController.OnHitByProjectile` 回调（`course.hits`），普通敌弹没有逐实例命中回执，而回执间隔约 `0.067–0.078s`（15 Hz 决策时钟、timescale=2），弹可能在间隔内生成→命中→销毁而不出现在任何快照。因此只用以下保守规则，按优先级判定：

1. `trap_bullet`（高置信）：本拍或该区间新增 `course.hits` 记录；或某陷阱弹（`course_id`）按起止位置插值的运动轨迹与玩家路径的最小间距 `<=0.54` 格（`0.35+0.188` 碰撞半径口径）。
2. `enemy_body_contact`（高置信）：本区间 `events.roll.contact` 由 `False` 变为 `True`（对应游戏 `OnRolledIntoEnemy`），或敌人同拍 `hp` 减少（且 `>0`）并伴随击退速度，且无更高优先级的直接弹命中证据。两类证据冲突或同时满足时如实记多证据、取主源并保留证据列表。
   - 注：与 `trap_bullet` 的优先级按直接回调证据优先——`course.hits` 新增（本拍命中回调直接记录）优先于累计 `contact` 翻转；若同一区间两者同时新出现且几何均成立，主源按回调 `trap_bullet` 记，另在 `co_evidence` 中保留碰撞接触标签，不隐瞒重叠。
3. `enemy_bullet`（高置信）：满足任一条件且无 `course.hits` 新命中：
   - `prev` 有而 `cur` 消失的非陷阱 `shot_id`（命中销毁），其速度外推轨迹与玩家区间轨迹最小距离 `<=0.54`；
   - `cur` 新出现的非陷阱 `shot_id` 与 `p_cur` 距离 `<=0.54`（贴脸新发射弹簇）；
   - 持续存在的非陷阱 `shot_id` 在 `prev->cur` 插值轨迹与玩家路径最小距离 `<=0.50`（更严阈值，避免把旁边飞过的弹误判为致伤弹；`0.50–0.54` 区间仅记候选列表不单独定性）。
4. `unknown`（无法确认）：以上均不满足。记录 `suspected`（仅供阅读的假设，如 `near_muzzle_prefire_window` / `near_enemy_body_window` / `interval_unobserved`，不作为确认标签），`source_confidence="unknown"`。

## 四、逐次一行与分类（ADR-198 第 1–3 条）

1. **每行字段**：来源组（代码与中文）、局号、布局 `sites`、陷阱编码、局内受伤序号、全局编号 `1..27`、掉血回执 `seq`、区间起止时刻与 `dt`、失血心数、最后自由决策（序号/相对拍数/提前量秒数/动作/动作编号/logits 分差/停步概率/屏蔽枪械分支后的 argmax 是否改变）、当拍动作与锁（`action`、解码 `move/roll`、中文标签、`locked`、`button`、`rolling`、`invuln`、`dodge_cd`、连续零移动 `idle_s` 与 `>=0.5s` 标志）、致伤源与证据等级、最后自由决策帧和掉血前帧两组可见几何（距身体中心最近距离、距枪口最近距离、最近前摇枪口距离与是否有前摇枪口 `<2` 格、可见敌弹数与最近弹距离、当前弹排 `slot/side/fire` 及窗口命中信息）。
2. **只用决策前可见状态比较停/走/滚**（在目标自由决策帧计算；`amount` 只用于结果核验，不参与选择替代路径）：
   - 模型 A：`etg_gym.course_survival.project(raw, red_count=3)` 的 `geom`，列 4 `danger`（弹余量）、5 `near`（近体余量）、6 `landing`（落点近体余量）。
   - 模型 B：`scripts.adr176_action_audit.predict(raw)`（ADR-176 独立轨迹预测，含 `group`、`escape`、`walk`、`rolls`、`unsafe`、`collision`、`clearance`）。
   - **保守安全判定**（要求两模型一致，降低把模型误差当事实的风险）：
     - 安全停：`a=0` 满足 `geom[0,4]>0 and geom[0,5]>0` 且 `predict` 的停/直走余量 `clearance[0] > 0`（注：`predict.clearance[0]` 对应 `walk_gap[0,best[0]]` 即停步后最佳续走余量，另单记 `stop_only_safe = geom[0,4]>0 and geom[0,5]>0`）。
     - 安全走方向 `d in 1..8`：`geom[d,4]>0 and geom[d,5]>0` 且 `predict` 首段方向余量 `clearance[d] > 0`（`predict.clearance[1..8]` 取各方向 `d*9+best[d]` 的余量，同时另记全部 `walk_gap` 安全方向数 `predict.walk`/`predict.escape` 供交叉参考）。
     - 安全滚方向 `r in 0..7`（动作 `9+r`）：`not predict["unsafe"][r]` 且 `predict["clearance"][9+r] > 0` 且 `geom[9+r,4]>0` 且 `geom[9+r,5]>0` 且 `geom[9+r,6]>0`（落点也不撞敌才列“保守安全滚”；落点单独记 `roll_bullet_safe_but_landing_risk`）。
   - 临界带（证据不足判据）：若某方向 `geom` 余量在 `[-0.05, 0.05]` 内或 `predict` 与 `geom` 判定冲突，记 `borderline_*` 计数并披露；仅当**全部 17 个动作都无可判定的安全/危险结论（所有非临界替代均为空且所选路径处于临界带）**或上下文帧缺失时，主桶归 `evidence_insufficient`。
   - 可执行性：仅自由决策点可执行动作；`button=1` 时滚方向全部标不可执行（保留在 `blocked_safe_rolls` 供阅读，不计入 `executable_safe`）。

3. **四个互斥主桶（`category`）**：
   - `locked`（已锁定）：掉血当拍区间 `trace[j_hit][3] is None`（`hit_locked=True`）。同时在该行 `lock_origin` 字段完整给出引发该段锁定的**起滚自由决策**的路径比较与四桶预判（若起滚点无替代/有替代/证据不足），不丢失上游线索。
   - `evidence_insufficient`（证据不足）：非锁定当拍，但找不到最后自由决策、或目标决策帧全部候选均处于临界带无法判断替代是否存在。
   - `has_alternative`（有替代路径）：非锁定当拍，`executable_safe`（安全停 / 安全走方向 / 未被按钮锁的安全滚方向，至少一项非空）非空，**且**实际所选路径不满足保守安全（`chosen_safe_conservative=False`）。子标签 `alt_kinds` 列明替代类型（`stop` / `walk` / `roll`）。
   - `no_alternative`（未找到路径）：非锁定当拍，且不属于以上两类。细分子类 `subcategory`：
     - `all_paths_risky`：实际所选路径不安全，且没有任何双模型一致的安全可执行替代；
     - `chosen_predicted_safe`（预测偏差候选）：实际所选路径本身满足保守安全却仍受伤——提示“预测漏报或回执间隔内新弹/场景变化”，按 ADR-198 先校准预测而非盲目改策略（同时若另有其它安全路径，`other_safe_paths_available` 字段如实列出）。

4. **多标签风险（`risk_tags`，允许重叠）**：
   - `near_enemy_center_lt2`（目标自由决策帧最近敌中心 <2 格，同时记掉血前帧是否 <2 格 `near_enemy_at_hit_lt2`）
   - `near_muzzle_lt2` / `prefire_any` / `near_prefire_muzzle_lt2`（前摇且 <2 格）
   - `stop_at_last_free`（最后自由决策动作 `==0`）
   - `long_idle_ge_0_5s`（掉血时连续零移动指令 `idle_s >= 0.5`）
   - `hit_while_locked`（当拍动作锁）
   - `roll_midair`（掉血时 `prev.rolling=True` 且 `cur.rolling=True`）
   - `roll_land_or_0_2s_window`（本次掉血落在某次起滚到落地后 0.2s 窗口内；用 `audit` 的 roll 记录判定）
   - `roll_origin_has_alternative`（起滚决策点存在保守安全可执行替代且当时所选滚方向预测不安全）
   - `roll_button_blocked_at_last_free`（最后自由决策时 `button=True`）
   - `gun_branch_argmax_unchanged`（最后自由决策屏蔽枪械分支后 argmax 不变）
   - `prediction_miss_suspect`（`subcategory == "chosen_predicted_safe"`）
   - `source_unknown`（`source == "unknown"`）
   - **P1 翻滚起滚质量细分**（对涉及本次翻滚的样本额外打标）：
     - `roll_too_late`：起滚决策帧 `predict.group in ("C","D","E")` 或 `predict.escape == 0`；
     - `roll_unsafe_dir_choice`：起滚方向在 `predict.unsafe` 或 `predict.collision` 为 True；
     - `post_cross_hit`：本次掉血前该次 roll `crossed=True`（穿弹后/穿弹途中受伤）；
     - `land_window_new_bullet`：落地后窗口内受伤且致伤候选弹在起滚决策帧尚未出现在 `shot_id`/`course_id` 集合中（落地后新出现弹）；
     - `roll_unclear`：涉及翻滚但以上均不满足或证据不足。

## 五、同场景无伤对照（只用非蓝霰 23 局，ADR-198 第 2 条）

- **无伤停步对照池**：23 局全部自由决策且动作 `a==0` 的帧。定义 `clean_04` 为该帧起随后 `0.4` 游戏秒内无 HP 损失；同时记录 ADR-194 口径 `outcome`（4 拍内未改变动作且无掉血为 `clean`）作参照。
  - 风险分层键：`near_enemy_center_lt2` × `near_prefire_muzzle_lt2` × `stop_geom_safe`（`geom[0,4]>0 and geom[0,5]>0`）。对 27 次中每个 `stop_at_last_free` 案例，在同组优先（样本数 `<30` 时补充非蓝霰合并池并标明）匹配同风险键的无伤停步池，报告池样本数、`clean_04` 比例、池内 `stop_margin` 中位数与案例自身分差。
  - 汇总说明“相同风险下何时可以保留原动作”：按 `(near_prefire_muzzle_lt2, near_enemy_center_lt2, stop_geom_safe)` 三键交叉表报告各桶 `clean_04` 比例。
- **无伤落地对照池**：23 局全部自由决策起滚（`a>=9` 且下一帧确认 `rolling=True`）对应的 `audit` 滚次，定义 `clean_landing = complete and not hit and not contact`（同时报告 `clean_cross`）。
  - 风险分层键：起滚决策帧 `predict.group`（A/B/C/D/E）× 起滚方向 `predict.unsafe[r]`（bool）× 落点风险 `geom[9+r,6] <= 0`（bool）。对每个涉及起滚的受伤案例，在同风险键池（同组 `<20` 时补充合并池并标明）报告无伤落地率。

## 六、停止点判断与验收命令

- **总验收**（全部 True 才算脚本验收通过；业务结论可以是“可改变决策少”等负结果，不以正结果充数）：
  1. 23 局全部通过 `Wire` 离线回放三方一致与 `audit` 核对；`dt <= 0.200001` 无违规；
  2. `injuries` 恰 **27 行**，`(group, episode, seq)` 唯一，失血合计 **13.5**（误差 `<1e-9`），分组计数 `18/8/1`、分组失血 `9/4/0.5` 精确相符；
  3. 四个主桶 `category` 取值仅限 `{has_alternative, no_alternative, locked, evidence_insufficient}` 且互斥合计为 27；每行 `source` 均在规定枚举内，`unknown` 明确保留；
  4. 每行替代路径与对照统计只来自非蓝霰决策前状态；生产代码（`python/etg_gym/`、`game/`）与所有读取的 `wire.jsonl` 的 SHA-256 在运行前后完全不变；产物全部写入全新目录且无覆盖。
- **停止点报告（固定主导规则，不设人为个数下限）**：`changeable_any`（去重受伤数：非锁定 `has_alternative` 或锁定受伤回溯起滚点存在替代）若 `>0` 且不少于 `chosen_predicted_safe + all_paths_risky` 之和，判 `locate_changeable_decisions` 并列出具体决策 `seq` 与替代方向；否则判 `prediction_or_observation_first`（`chosen_predicted_safe` 预测漏报/帧间变化与 `all_paths_risky` 占主导），明确建议先校准预测或核对回执采样粒度，不进入策略学习讨论。
- **运行命令**（仓库根目录，离线）：
  ```bash
  PYTHONPATH='D:/AI_dungen/python;D:/AI_dungen' .venv/Scripts/python.exe -B -m unittest tests.test_adr198_injury_review -v
  PYTHONPATH='D:/AI_dungen/python;D:/AI_dungen' .venv/Scripts/python.exe -B scripts/adr198_injury_review.py --out artifacts/adr198_injury_review/review_<ts>
  ```

## 七、实测结果与证据归档（2026-12-27）

### 7.1 正式产物与核验

- **唯一可引用正式目录**：`artifacts/adr198_injury_review/review_20261227_173122/`（含 `cleaning_report.json`、`injuries.json`、`controls.json`、`summary.json`、`report.md`、`manifest.json` 与 `run.log`）。
- 脚本 SHA-256：`112743715426f3c3ad27904a294fd6aa1af0c388f28842b1082a8f8c0c3c7ebd`（与 `manifest.json["script"]` 一致）；模型 `update32.pt` SHA-256 为 `323c3011…9280`。
- 单测门禁 `tests/test_adr198_injury_review.py` **7/7 通过**（13.15 s，`UNITTEST_EXIT=0`，日志 `artifacts/adr198_injury_review/unit_tests_gate_20261227_173122.log`）；正式运行 **160.59 s**，`run.log` 尾部 `EXIT=0`。
- `manifest.json` 确认：`protected_code_unchanged=true`、`input_files_unchanged=true`、`network_used=false`、`live_game_connected=false`；全部产物写入新目录未覆盖旧文件。
- **保留但不引用的历史现场（均不删除、不覆盖）**：
  - `review_20261227_172002/`（`EXIT=1`）：`summary_row` 误缩进进受伤循环，0 受伤局触发 `UnboundLocalError`。
  - `review_20261227_172213/`（`EXIT=1`）：`report.md` 格式化报错；且其 4 个 JSON 生成于 `raw_gun_vec`（`gun_features` 的 `[17,3,15]` 形状）修正之前，风险标签与对照分桶有误，**严禁引用**。
  - `review_20261227_172602/`（`EXIT=0`）：四桶/致伤源/对照统计与最终一致，但局内编号赋给 `global_id` 时未同步递增 `all_injuries`，导致同局多条受伤共用一个 `global_id`（仅 18 个唯一值），进而把本为 **6** 次不同受伤的可改变集合按 `global_id` 去重误算成 **4**。已修复（改逐条追加并硬校验 `global_id == 1..27` 连续唯一，去重键改为 `(group, episode, hit_seq)`）并新增第 7 项单测钉死，留档不引用其 `changeable_*` 计数。

### 7.2 洗刷与去重核验结果

- 纳入 23 局（`sides` 10、`ordinary` 10、`attack` 3），`sides/01` 使用 `accepted.json` 指定的 attempt `1`；隔离失败尝试 `sides/01/0`（`dt_clipped`，约 207 ms 跳变）零纳入；`frozen`、`restore`、128 个训练采样局与 ADR-197 蓝霰 10 局均未混入。
- 共扫描 **20,156** 拍（自由决策 **18,391** 拍、滚动方向锁定 **1,765** 拍），全部 `0 < dt <= 0.200001`，同局相邻掉血回执间隔均 `>= 0.25 s`；`Wire` 离线回放、`live.json`/`pressure.json`/`accepted.json`/`report.json` 与独立 `audit()` 全部核对一致。
- 最终去重 **27 行 / 13.5 心**：sides **18 次 / 9.0 心**、ordinary **8 次 / 4.0 心**、attack **1 次 / 0.5 心**，0 死亡。`injuries.json` 的 `global_id` 严格为 `1..27`。

### 7.3 互斥四主桶、子类与致伤源

| 互斥主桶 `category` | 次数 | 分组分布（sides / ordinary / attack） | 子类细分 |
|---|---:|---|---|
| `locked`（已锁定） | **8** | 8 / 0 / 0 | `locked_interval` 8（其中回溯起滚点存在安全替代 **4** 次） |
| `no_alternative`（未找到路径） | **17** | 8 / 8 / 1 | `chosen_predicted_safe` **15**、`all_paths_risky` **2** |
| `has_alternative`（有替代路径） | **2** | 2 / 0 / 0 | `chosen_unsafe_alternative_available` 2 |
| `evidence_insufficient`（证据不足） | **0** | 0 / 0 / 0 | — |
| **合计** | **27** | **18 / 8 / 1** | — |

- **致伤源证据分布**：`enemy_bullet` **12**、`trap_bullet` **3**、`enemy_body_contact` **2**、**`unknown` 10**。
- **10 例 `unknown` 说明（诚实保留，不冒充已知）**：C# 只给陷阱弹接了 `OnHitByProjectile`（`course.hits`）回调，普通敌弹无逐实例命中回执；这 10 例在 0.066–0.073 s（跨多个 Unity 物理帧）的回执间隔内，既无新增 `course.hits`、无 `roll.contact` 锁存翻转或敌人同拍掉血，也无首尾快照弹道满足阈值（消失弹外推 ≤0.54、新弹 ≤0.54、持续弹插值 ≤0.50）。其共同特征是掉血时距敌很近（如 `sides/6` seq 113020 决策帧距敌中心 1.26 格、最近枪口约 0.58 格且 `prefire=True`，策略以 `p_stop=0.99999` 选停），假设提示均为“近枪口/近敌的回执间隔窗口内生成→命中→销毁（`hypothesis_only`）”，需要更高频或命中回调级证据才能证实。

### 7.4 风险标签与同场景无伤对照

- **风险标签（可重叠，修正后权威值）**：最后自由决策屏蔽枪械分支后 argmax 不变 **25/27**；近敌中心 <2 格 **15**（掉血时刻近敌 <2 格 **19**）；最后自由决策选停 **8**（分组为 sides 3、ordinary 4、attack 1）；长停/零移动 ≥0.5 s **7**；近前摇枪口 <2 格 **8**；起滚点已有替代 **4**。P1 翻滚标签：`roll_unsafe_dir_choice` 10、`post_cross_hit` 8、`roll_too_late` 6、`land_window_new_bullet` 2。
- **无伤停步对照池**：23 局共 **10,823** 次自由选停，随后 `0.4 s` 无伤比例整体 **0.9955**（ADR-194 四拍原样口径另列于 JSON）。

| 近敌<2 | 前摇枪口<2 | 停步几何安全 | 样本数 | 0.4s 无伤比例 | 4拍原样停住且无伤 | 停步分差中位数 |
|---|---|---|---:|---:|---:|---:|
| 0 | 0 | 0 | 2 | 1.000 | 0.000 | 0.568 |
| 0 | 0 | 1 | 10,356 | 1.000 | 0.800 | 6.001 |
| 0 | 1 | 1 | 274 | 0.956 | 0.193 | 7.859 |
| 1 | 0 | 1 | 153 | 0.941 | 0.935 | 8.851 |
| 1 | **1** | 1 | **38** | **0.316** | **0.079** | 9.553 |

  - 对照结论：远离前摇枪口时停步极安全（`0.941–1.000`）；一旦“近敌 <2 格 **且** 前摇枪口 <2 格”，即便几何余量预测停步安全，0.4 s 无伤率也跌至 **31.6%**（仅 38 样本但方向极清晰）。而 8 次“最后自由决策选停后受伤”中有 **6** 次处于 `chosen_predicted_safe`（模型仍认为停步安全），与 ADR-194/195 的“近前摇枪口僵停”现象相互印证。
- **无伤落地对照池**：187 次自由决策起滚，`clean_landing`（`complete` 且起滚至落地+0.2 s 无掉血、无撞敌）整体 **94.65%**。起滚方向未被预测危险且落点无碰敌风险时 131/131 全部干净落地（A 21/21、B 94/94、C 16/16）；被预测危险的方向干净落地率下降（A 92.9%、B 89.5%、C 75.0%、D 73.3%），带落点碰敌风险时仅 50%（2/4 小样本）。说明主流起滚方向选择本身大体可用，失血更多发生在路径预测安全却中弹（15 次）与帧间/间隔内致伤环节。

### 7.5 可定位的安全替代决策与停止点判断

- 按受伤事件 `(group, episode, hit_seq)` 去重，`changeable_any = 6/27`（同一自由决策时点不与另一受伤重复，6 个 `seq` 互不相同）：
  - **最后自由决策直接有替代（2 次）**：`sides/7` 决策 seq `114283`（选走·右，可用替代含走·右下/走·下/多向滚，受伤 seq 114284）、`sides/9` 决策 seq `115851`（选走·左，12 个方向可走/滚替代，受伤 seq 115852，致伤源为 `unknown`）。
  - **锁定受伤回溯到起滚决策点有替代（4 次）**：`sides/1` 起滚 seq `108834`（滚·左 → 可停/走上等，受伤 seq 108844）、`sides/3` 起滚 seq `110847`（滚·上 → 走右下/走左下/滚右下/滚左下，受伤 seq 110854）、`sides/3` 起滚 seq `111120`（滚·下 → 走右/右上/左上、滚上/左上，受伤 seq 111126）、`sides/9` 起滚 seq `116113`（滚·下 → 走右上/滚右/滚左上，受伤 seq 116123，致伤源 `unknown`）。
- **停止点判定：`prediction_or_observation_first`**。6 次可定位替代远少于预测偏差与路径风险主导的 `chosen_predicted_safe (15) + all_paths_risky (2) = 17` 次。按 ADR-198 规则，**当前应先校准路径/安全预测（尤其 `chosen_predicted_safe` 的 15 次）并补足回执间隔内的致伤观测粒度（解释 10 次 `unknown`），不宜直接进入策略学习或盲目调停步/起滚倾向**。
