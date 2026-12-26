# 下一步（NEXT）

> 最多 3 个未完成任务；按顺序做，完成一个再开下一个。
> 每个任务必须先写验收标准，再写代码。
> 当前入口：`START_HERE.md`。

- **更新时间**：2026-12-26
- **当前阶段** **ADR-174 纯离线验证已执行完毕，预注册判读为“离线未通过”（`fail`）并已按纪律停下**。证据在 `artifacts/adr174_offline_credit/offline_20261226_194207/`（单测 6/6 过、`EXIT=0`，结论与逐条数据见 `report.md` 与 `DECISIONS.md` ADR-174 第六节；`offline_20261226_194006/` 为预检失败保留现场）。核心结果：U2 相对 U0 的 10 个留出 clean 方向份额仅 +0.00070（门槛 ≥0.02）、平均排名 6.10→6.60（门槛要求变小）；U1 单独也不达标；U1/U2 门控严格相等、KL 与数值稳定性全过、负向线未触发；固定帧 D0 下所有模型均 0 选滚。原 `NEXT.md` 门控提示诊断已由 Q1 完成：主验证床提示帧短停 1s 受伤率 68.2%（继续走 16.7%），提示帧起滚仅占 17/81 提示帧。未连实机、未改生产代码/权重/奖励、未提交 git。
- **下一项（按顺序，最多 3 项）**：①完成 ADR-176 离线实现、单测、5 折整局 CV 与最终离线模型训练（本轮已获批，实机除外）；②待用户单独批准实机窗口后运行 ADR-176 20 局冻结 eval（10 det + 10 原分布采样）并按预注册三档判据出报告；③阶段 1 结果复盘后由用户决定是否进入阶段 2（move+roll expert）。demoA 遗留问题继续留档于 [known-issues.md 第 8 节](../30-reports/known-issues.md)，不在本阶段顺手处理。
- **重构主线（2026-12-26，ADR-175，阶段 0 已确认）**：分层基础动作模块重构。用户已“都批准”确认阶段 0 的 4 个问题（决议见 `docs/20-tasks/refactor-stage0-inventory.md` §7），并批准先提交 ADR-175 文档、再按阶段 1 写代码和验收标准。工作分支：`codex/adr175-action-modules`。
- **当前执行任务（阶段 1，ADR-176 move 模块）**：先写 ADR-176 与 `docs/20-tasks/adr176-move-module-stage1.md` 预注册验收标准，再新增 `python/etg_gym/{skills,data,training,evaluation}/`、离线脚本与单测，跑离线审计/5 折整局 CV/最终 BC 训练。**20 局连游戏冻结 eval 须用户单独批准实机窗口后才加 `--live` 执行**；未批准前不连游戏、不改 C#/DLL/奖励/obs schema/旧文件。
- **后续条件** 任何新验证或实机方案都必须先写新 ADR 明确验收标准并经用户明确批准；实机采集需单独批准，且仅用新采集且复核通过的整局。保持双红、正式权重、环境与奖励；不把相交提示全当作必须滚；蓝色霰弹枪敌人等自主穿弹通过后再加。
- **基线** [ADR-134](../30-reports/adr134-512.md) 已在 `986fb77` 收口，628 局复算一致。
- **历史反例**：旧权重温度实验曾 20/20 满时，仍有停步受伤，不能作为新模型的验收成绩。见[温度实验](../30-reports/adr088-temperature.md)。
- **早期路线（归档）**：规则 bot 交付（ADR-071）；BC/DAgger/蒸馏（ADR-066~073）与 PPO（ADR-057~062）负结果归档；详见 `DECISIONS.md` ADR-074。

---

## 历史决策点（截至 ADR-146，以下待办已被页首进度取代）

0. **ADR-146 阶段 1 实机已在 `train14` 门禁中止并停下，待用户拍板下一步（未改代码、未重跑、未提交 git）**。原因：`train14` attempt 0 第 691 步一次环境 `clock` 卡顿（`dt_clipped=True`，时间差 0.21s，属可自动重试的可恢复拒局）触发 `check_rejection`；而 `check_rejection`（`roll_ppo.py:732`）回放时硬编码 `env.origin_native=False`，与 `cross_potential_bonus` 的 `_roll_native` 门控冲突，导致第 650 步回放奖励差 `0.266928` 触发 `roll_ppo.py:734` 断言 `EXIT=1`。前 13 局已完整落盘于 `artifacts/adr146_cross_potential/train_20261225_163116/`（同进度均存活 166.20s vs ADR-145 151.90s，但 `native_effective` 仅 4、威胁起滚占比降到 8.27%）。若用户决定修复后重跑：需新写简短补充 ADR/勘误并获批——候选修法为回放时按落盘起滚来源恢复 `origin_native`（而非每步强制 False，或明确 `cross_potential_bonus` 在拒局回放中的归属规则）+ 新增带 `failure.json` 的真实 `check_rejection` 回放单测，再做离线阶段 0 回归，阶段 1 实机重开/断点续跑均须再次明确批准。
   `PYTHONPATH="D:/AI_dungen/python" .venv/Scripts/python.exe -B -X utf8 -u scripts/roll_train.py artifacts/adr146_cross_potential/train_<ts> --preset adr146 --live`（日志写 `artifacts/adr146_cross_potential/logs/live_<ts>.log`，`code=$?; echo "EXIT=$code" >> log; exit $code` 后台运行）；完成后停焦点守护并用 `--preset adr146 --verify-history` 只读独立复验，严格按 `DECISIONS.md` ADR-146 第四节预注册判据（4 条全过才算巩固成功；负向线含累计穿弹势奖励 `>=15` 但 `native_effective<=5`、均存活 `<135s` 且均掉血 `>=3.0` 等）判读后停下汇报，不自动续训。
  - 前置已完成（ADR-145）：证据 `artifacts/adr145_native_consolidation/train_20261225_134335/` 与 `comparison_20261225_134335.json`（16 局 `native_effective=5` 部分巩固）；本次离线校准证据 `artifacts/delta_risk_calib/offline_calib_20261225_final.json` 与 `joint_set_aux_20261225_144705.json`（脚本 `scripts/calibrate_delta_risk.py`、`scripts/calibrate_joint_set_aux.py`，均 `EXIT=0`）。
1. **ADR-144 阶段 1 已完成并复验通过（后续由 ADR-145 衔接）**：
   - 证据 `artifacts/adr144_bullet_native_aux/train_20261225_122029/`，独立 `--verify-history` 26 局全过（`EXIT=0`），对比明细 `artifacts/adr144_bullet_native_aux/comparison_20261225_122029.json`，完整结论见 `DECISIONS.md` ADR-144 阶段 1 执行结果节。
   - 已实现：C 段原生 `native_effective` 首次破零（3 次，`29/10/3`），C 段满时 6/8（均 171.71s）、`det1` 满 180s 且 `starts=2` 破零，全程 max `kl=0.000796`（阈值 0.003）、0 拒局。
   - 尚未解决：①A/B 段原生专属奖励实付 0（原生 effective 全 0，奖励闭环到 C 段才首次触发 1.5 分且样本极少）；②机会帧 `move` 方向概率仅 ~1.27% 限制 `J_guided`（0.0054），86% C 段起滚在非威胁时刻；③C 段 `stuck` 7/8（`pinned` 均 0.109 vs ADR-142 0.042）；④`sample1` 129.95s 死亡短于 ADR-141/142。
   - 候选方向（须新 ADR + 用户批准后才执行）：甲）延长无注入原生强化窗口并加防贴墙/行为约束，巩固 C 段偶发奖励；乙）修订 C1→C2 处理方向选择 `move` 与翻滚的联合信用分配（先做纯离线模拟验证）。全量单测当前 **347/347 OK**（注意 `train_20261225_121503` 是回归夹具勿删）。
1. ✅ **ADR-141（R1 几何定向探索）阶段 0/1/2 已全部完成**（证据 `artifacts/adr141_guided_roll/stage1_20261224_232141/` 与 `train_20261224_232739/`；详细指标与“穿弹未内化”结论见 `DECISIONS.md` ADR-141 阶段 2 执行结果节）。**不要再运行 `adr141_guided_short.py` 重跑该实验**；后续新方向待用户选定后另写 ADR 或修订本计划。
2. 原环境训练并验收。比较双分量策略关闭与开启附加分时的自主起滚、有效率、受伤、主动靠近弹道和真人误停。正式评估关闭附加分，沿用 ADR-134 生存和行为检查。保留仅移动基线。
3. 用户 2026-12-24 更正：第四敌改为**红色霰弹枪敌怪**（基础预制体 `BulletShotgunMan`，EnemyGuid `128db2f0781141bcb505d8f00f9e4d47`；无 `_Red` 预制体；蓝色作废），拟加入训练，以必须执行翻滚才能应对的敌人提高翻滚探索与使用率。**ADR-136 阶段 0 ✅ / 阶段 1 ✅；阶段 2 准备中**：用户确认进入阶段 2 并维持 3 Kin + 1 红敌（弹幕密度约 2.25× 但冻结策略仍满 60 秒）。已实现逐局 reset `red_shotgun` 覆写协议（C# TcpServer/Plugin + Python ipc/env/RollArena/Wire）和 `scripts/adr136_red_shotgun_short.py`（base vs red 各 8 局训练 + 4 局冻结评估，训练开附加分、评估关，9×68 同初始化配对种子）；单测 265/265、C# 构建 0 错 0 警、阶段 1 证据复验 OK。**待关闭游戏部署新 DLL 并重启固定房后**运行 `stage2`（新目录 `--live`）并回放核验。未训练。原“仅训练成功后做独立四敌测试”的安排作废。

> ADR-085 是在线计算风险的混合策略，ADR-083 离线教师草案未实施。以下为历史索引。

0. ✅ **ADR-081 obs v4 威胁前置（学习策略首次过门）**：`bc_eval_20ep.json` `det_median=37.4195s`、六项门禁全 true、`bc_pass=true`；LOO 0.5321，证据 `artifacts/adr081_threat_obs_v4/`；20/20 仍死亡，不代表 60s 稳定。
1. ✅ **ADR-062 raw obs 形状修复（已完成）**：`_point_threat()` 已归一化 `projectiles` list / `{"items":[...]}` 与 `room.enemies` / 顶层 `enemies`；live-shape smoke 24/24（含 `bullets_near>0`、风险等价断言），旧证据未覆盖，未连 TCP / 未训练。
2. ✅ **ADR-062 阶段 A′ / ❌ B′ 结果门**：A′ live-shape 重包回放 965 改写步，方向改变 17.82%、弹幕风险 0.1437→0.1060（-26.29%）、选入墙格 0；B′ 20 局冻结 eval 威胁语义已生效（540 步见弹幕、raw-shape 丢失 0/1187），`det_median=20.2065s`（+15.76%），但总命中 97→99、未达 +30% 门槛，`pass=false`；证据 `artifacts/adr062_threat_fix/adr062_stage_b_prime_verdict.json`。
3. ✅ **ADR-071 规则 bot（最终交付）**：20/20 局 60.0s、`death_rate=0.0`、`mean_damage=0.725`、`det_median=60.0`、roll/escape/NaN/重连 0、`bot_pass=true`；`artifacts/adr071_rule_bot/bot_eval_20ep.json`。
4. ⛔ **归档负结果**：ADR-079 obs v3h 历史窗口 `det_median=28.8825s`（LOO 0.5213，距门 1.12s）、ADR-078 v3 DAgger r3 `det_median=24.4625s`（LOO 0.4268）、ADR-077 v3 DAgger r2 `det_median=23.4355s`（LOO 0.4203）、ADR-076 v3 DAgger r1 `19.3755s`、ADR-075 obs v3 `14.658s`、ADR-073 离线 DAgger `det_median=14.384s`（LOO 0.4325）、ADR-072 蒸馏 `12.162s`（LOO 0.3052）、ADR-070 速度捷径诊断、ADR-067/068/069 BC（9.857/12.723/11.264s）、ADR-057/059/062 PPO（17.87/21.805/20.2065s）。无后续动作。

---

## 结论先说

- 旧 `(118,132)` 的 53.5/59.9 和 `(11,84)` 的 41.8/55.4 都**不算通过**；
- 卡门 + 1-1 门未关，是环境漏洞，不是策略能力；
- **P3 ✅ 完成（ADR-045~048，离线 + 实机显示验收通过，已提交 `20540dd`）**；
- **P4 ✅ 完成（ADR-049，24/24 离线验收通过；P2 10/10、P3 31/31 不回归）**；
- 现在改用**运行时固定空房**（20×20，边框墙，无门、无障碍、无道具），不再依赖 1-1 的 `Entrance` 房；
- **固定房（ADR-050）✅ 实机验收通过**（2026-12-17 11:45）：3 次独立启动（PID 13460/9232/11128）base/dims/玩家/3 敌 local 全一致；截图 + TCP 45s smoke（1155 obs/0 重连/0 `arena_escape`）通过；无 fallback/base_not_seeded；DLL SHA256 `8898197B…D4B5303`；汇总 `artifacts/fixed_arena_live/20261217_1145_final/acceptance_summary.json`，详见 `S3-fixed-arena.md` §8.2；
- 固定房间已验收通过，**S3 重训解锁**；
- **S3 重训（ADR-051）阶段 0/1/2 ✅ 全完成**：发现 escape/camping 从未进 Python 评估链，已补 C# additive `fixed`/`escape_count` + Python info/eval 硬判据；`artifacts/s3_retrain_smoke.json` 8/8、回归全绿、Debug/Release 0 错 0 警。阶段 2 实机 PASS（12:19，PID 7288）：只读 TCP 抓真实 raw obs 含 `fixed=True escape_count=0 base=(263,6) dims=(20,20)`，383 obs/0 重连/0 NaN/0 fallback/3 敌交战；证据 `artifacts/fixed_arena_live/20261217_1219_phase2_verify/acceptance_summary.json`。**阶段 3 训练 ✅ / 20 局 eval ❌ 未达标（续训待决策）**：从零 100k 完成（task `i9dp11` exit 0、end_step=100352、曲线健康、全程 escape=0/fallback=0/NaN=0；`artifacts/ppo_retrain/train_100k_evidence.json`）。20 局正式 eval（task `IJGpt4`，EVAL_EXIT=1 为正常未达标信号）：环境/数据判据全过（escape=0+additive、frozen_split、door_camping N/A、0 重连 0 NaN），性能判据全败（smp=19.5s<45、det=13.7s<30、ratio=0.70<0.75、s3c_pass=false、death_rate=1.0）——干净的能力失败，非卡门假阳性；证据 `artifacts/ppo_retrain/s3_eval_20ep_100352.json` + `s3_eval_20ep_acceptance.json`。首次 eval 因用户误关游戏中断已归档 `eval_20ep_interrupted_20261217_1336/`（非 bug），重跑完整。**100k 后是否续训到 500k 另行决策**（ADR-051 不自动批准）。开工前把 ADR-052 训练启动器 `--out` 从旧 `ppo` 修为 `ppo_retrain`（`b46325d`）。见 `docs/20-tasks/S3-retrain.md` + RUNBOOK §21。
- **启动快捷键（ADR-052）✅**：`scripts/launch_console.bat`（Ctrl+Alt+C）/ `launch_train.bat`（Ctrl+Alt+T，固化从零 100k）/ `create_shortcuts.ps1`；`artifacts/launcher_smoke.json` 7/7。桌面 `.lnk` 需用户本地跑 `powershell -File .\scripts\create_shortcuts.ps1` 生成（沙箱禁 COM）。见 RUNBOOK §20。
- **ADR-053 翻滚禁用 A/B（用户“调整 reward，先禁掉翻滚看看”）**：草案已批准；阶段 0 离线 PASS（13/13，unittest 14/14，P2/P3/P4 不回归）；阶段 A 实机跑完但 ❌ **未过预注册门槛**：roll 关掉后 smp 19.50→16.11s（-17.4%）、det 13.72→13.98s、ratio 0.8678（因 smp 变差），策略 79.3% 步仍请求 roll、冻结帧升到 43.8%；说明 roll 在提供有效位移/无敌帧，**不触发 move-only 重训**。证据 `artifacts/ppo_retrain/roll_ablation/s3_eval_no_roll_acceptance.json`。随后 ADR-054 续训被用户 14:14 叫停并纠正需求（“就把翻滚禁掉，训1000次”），**ADR-054 作废、无 checkpoint 落盘**。现行方案为 **ADR-055**：策略动作空间真改为 `[9,1]`（结构上去掉翻滚维度，不是 ADR-053 的可达但屏蔽），从零训练 **1000 局 episode**，reward/obs/C#/DLL/判据全不变，每 100 局 checkpoint+快评，输出新根 `artifacts/ppo_no_roll_1000ep/`，完成后跑 20 局正式 eval。阶段 0 离线 PASS（11/11 + 18/18 + P2/P3/P4 不回归）。**阶段 1 实机跑到 772/1000 局被用户叫停**：左下角 (1,2) 成无伤刷 dt 点（角落 reward 0.0564＝其它位置 7.5×、23561 步伤害恒 0、72% 冻结帧），证据 `artifacts/ppo_no_roll_1000ep/corner_camping_diagnosis.json`，ADR-056 诊断 reward hacking；地图/插件/escape/NaN 全排除。用户选修复方向 1 → **ADR-057 反蹲坑 reward 已批准**：`dt × min(1,(位移/0.20)²)`，角落 reward 0.0564→0.00641、正常走位满额、零位移归零；仅改 env.py + telemetry 白名单，obs/动作空间/C#/判据不动。阶段 0 离线 PASS（19/19 + 18/18 + 6 smoke）、阶段 1 从零重训 1000 局 ✅（`episodes_done=1000 pass=true`）、20 局正式 eval 完成：**反蹲坑生效**（角落停留 14.8%→~1%、角落冻结帧 72%→2.5%、全局 move_factor 中位 1.0，蹲坑 reward hacking 消除未复现），但**性能门槛未过**（smp=19.66<45、det=17.87<30、death_rate=1.0、s3c_pass=false，89/89+20/20 全死亡、真实能力缺口）。证据 `artifacts/ppo_no_roll_1000ep_anticamp/adr057_acceptance.json`。另修复 eval `--move-only` 默认输出路径硬编码 bug（改为跟随 ckpt 父目录）。见 `DECISIONS.md` ADR-056/057。**用户观察到"来回踱步到安全区"→ ADR-058**：诊断确认路径效率 0.004、反转率 24%、格重访 81%、75% 步满额 dt（静止蹲坑升级为往复蹭位移）；"挨打多扣"经数据证伪（踱步仅 3.1% 步挨打、已 1:1 重罚 −0.45、堵不住 97% 干净踱步）。用户选方案① 窗口净位移：`K=8/REF=1.0/FLOOR=0.15`，`move_factor=clamp((net8/1.0)²,0.15,1.0)`——踱步 factor 0.671→0.159、真移动 0.926→1.000（零误伤）、漏网率 0%。阶段 0 离线 PASS（`antipace_smoke.json` 20/20 + unittest 18/18 + 7 smoke 不回归）；阶段 1 跑到 100/1000 局时因用户新观察「换向几步就挨打」停训（`SySixd` 已停，证据保留）。随后只读诊断 `artifacts/direction_change_diagnosis.json` 证实换向风险：挨打 99%+ 在换向 3 步内、动作 run 中位数 1 步、方向一致性 0.3–0.6 桶仍拿 0.892 满额 dt。**ADR-059 已批准**：新增 `coherence_8=|Σunit(disp)|/8` 与 `coh_factor=clamp((coh/0.6)²,0.25,1)` 乘在 ADR-058 因子上；阶段 0 PASS（`coherence_smoke.json` 25/25 + unittest 18/18 + 8 smoke 全绿）；**阶段 1 从零重训 1000 局 move-only ✅ + 20 局正式 eval ❌**：新根 `artifacts/ppo_no_roll_1000ep_coherence/`，`EsWdca` exit=0、1000/1000 局、0 重连/0 NaN/0 roll；`s3_eval_final_20ep.json` frozen_split=20，smp=21.106<45、det=21.805<30、death_rate=0.95、`s3c_pass=false`。诊断 `artifacts/adr059_direction_diagnosis.json` 显示因子生效（低/中一致性桶 coh_factor≈0.26/0.45）但后期行为未收敛（一致性 0.405→0.382、反转率 0.197→0.348），正式 eval 确定性 run 中位 12 步却 56.5% 近零位移、采样 run 中位 1 步却 16.1% 近零位移；不再擅自改 reward，待新 ADR。用户选择先做死亡逐帧诊断：只读 20 局回放完成，19/20 死、94 次命中中 60 次弹幕接触；85.1% 命中与 18/19 死亡发生在右墙带，贴墙命中率 4.24×，49 次入墙全部主动深入（非击退），结论是「主动贴右墙出不来」而非单纯换向，ADR-060 Stage 0 ✅（阈值 0.75m，pinned 召回 100% / 误报 3.3%，`wall_escape_smoke.json` 29/29）；Stage 1 ✅ 完成但 **❌ 未过预注册门**：当前 ckpt 上 20 局 `--wall-escape` A/B 使 det pinned 67.01%→32.67%、贴墙命中 42→21，但 det_median 仅 +0.34%、smp -11.98%，总命中未降且伤害搬到场内（非墙带 det 5→28）；DET 熵/单动作比/方向变化已记录。**Stage 2/3 未授权，禁止再调 reward 权重或 ent_coef 重跑 1000 局**，等用户基于 Stage 1 结果重新决策。证据 `artifacts/adr060_wall_escape/adr060_stage1_ab_diagnosis.json`。伤害搬场诊断：非墙命中 14→56，47/56 在右半场，改写步后续命中率 8.4% 是全程 4.24×，命中前弹幕约 0.8m；ADR-061 Stage A ✅（威胁评分默认关闭、965 改写步平均弹幕风险 -26.29%、`threat_aware_smoke.json` 21/21）；**Stage B 首次尝试 INTERRUPTED**：reset 时 TCP 3s 无 obs，游戏 PID 3900 可连接但未处理 reset，未写 eval/回放（非策略结果）；待用户确认游戏可交互后从零重跑同一命令，门槛必须看总命中下降与 det_median；Stage C 待过门后再批，不加 reward 权重。见 `DECISIONS.md` ADR-060/061 + RUNBOOK §28。

---

## 已完成（最近）

### P3 难度面板 ✅（2026-12-06）

- **状态**：完成并提交 `20540dd`；ADR-045~048。
- **离线验收**：`artifacts/p3_smoke.json` → `pass=true`，**31/31**；`overhead_pct=1.903%`；`danger near=72.3 / far=0.0 / delta=72.3`；1.5Hz。
- **实机显示验收**：1 局确定性 eval；policy 1–2 秒出现；danger 随子弹波动；0 重连；无第二 TCP；原有证据哈希未变。
- **面板**：1600×900 三栏 + TensorBoard 风格 2×2 卡片 + 3×3 方向盘。
- **详细方案**：`docs/20-tasks/S2.5-console.md` §6；ADR-045~048；`docs/40-ops/RUNBOOK.md` §17。

### P4 启停 + 回放 ✅（2026-12-06）

- **状态**：完成（ADR-049，14 条验收全部并入 ADR）；离线验收 `artifacts/p4_smoke.json` → `pass=true`，**24/24**。
- **隔离**：`--stop-file` 默认 None（外部 CLI 不检查任何 flag）；控制台每 run 独立 `artifacts/console/runs/<run_id>/`；Stop 只写本 run flag，30s 超时只杀自己 PID。
- **判定**：additive `run_kind` 区分 train/eval/replay；无字段只显示 `external live`，1 局 eval 不误标 train。
- **回放**：双根 `artifacts/sessions/` + `artifacts/ppo/sessions/`；15Hz 虚拟时钟；进入/seek/退出清空 state，期间不收 8767。
- **回归**：`p2_smoke` 10/10、`p3_smoke` 31/31；不启动游戏/训练/eval，不连 8765。
- **详细方案**：ADR-049；`docs/20-tasks/S2.5-console.md` §7；`docs/40-ops/RUNBOOK.md` §18。

---

## 任务 1：固定战斗房间（Fixed Arena）

**状态**：✅ **实机验收通过（2026-12-17 11:45）**——ADR-044 方向 / ADR-050 实现约束；C# Debug/Release 0 错 0 警；证据见 `S3-fixed-arena.md` §8.2。
**详细方案**：`docs/20-tasks/S3-fixed-arena.md`（§5 实现记录 / §6 实机验收）；`docs/40-ops/RUNBOOK.md` §19。

**目标**
选完角色后，用 F4/快捷键进入一个固定空房：

- 20×20，外圈墙，内部全地板；
- 无门、无 pits、无 placedObjects、无 roomEvents；
- 3 个 Bullet Kin 固定生成；
- 房间几何由运行时 `PrototypeDungeonRoom` 决定，不依赖 1-1 的 seed 布局。

**源码依据**
- `GameManager.LoadNextLevelAsync_CR` → `DungeonDatabase` → `LoopDungeonGenerator` → `Dungeon.Regenerate`；
- `Dungeon.Regenerate` 把玩家放在 `data.Entrance`；
- `Dungeon.AddRuntimeRoom(PrototypeDungeonRoom)` 可在生成后追加固定房间；
- 角色由 `CharacterSelectController.OnSelectedCharacter` 设置 `PlayerPrefabForNewGame`，`Dungeon.GeneratePlayerIfNecessary` 实例化。

**实现要点（✅ 均已落代码，ADR-050）**
1. ✅ `EnsureFixedArena()`：构造 20×20 `PrototypeDungeonRoom`（边框墙/内部地板/空 exits/空道具/空事件），调用 `Dungeon.AddRuntimeRoom`。
2. ✅ canonical 守卫：只接受 Foyer 按 F4 → seed 20261108 → 加载 1-1 → 追加固定房；随机 1-1 里按 F4 直接拒绝并记 `fixed_arena_base_not_seeded`。
3. ✅ `ArenaController.Setup` 改用 `_fixedArenaRoom`，不再用 `data.Entrance`；传送前清 1-1 门/敌/弹，就绪前不计时。
4. ✅ 传送后设置 `visibility=CURRENT`、`SetRoomActive(true)`、`PlayerEnter`，再生成 3 敌；`SoftReset` 复用同一房间。
5. ✅ 每步校验 `player.CurrentRoom == _fixedArenaRoom`，不一致 `arena_escape++`（只记日志/静态计数，**不碰 obs schema**）。
6. ✅ 三级 fallback：20×20 → `BossDoorMimicRoom01`（尽力而为）→ `Entrance.SealRoom()`；走 fallback 记 `fixed_arena_fallback=<level>` 且**本任务判主方案失败**。

**验收（本任务只验这些；20 局 eval 移到 S3 重训阶段）**
- [ ] canonical F4 后日志有 `[fixed_arena] created ... connectedDoors=0 pits=0 placedObjects=0 roomEvents=0`；`fixed=True escape=0 fallback=none`。
- [ ] 玩家在名义中心 `(10,10)`，距四边 ≥5 格；3 个 Bullet Kin 正常交战，无道具/障碍。
- [ ] 重启 3 次，每次 canonical F4 后 `room_base`/`dims`/玩家 local 一致可复现。
- [ ] 随机 1-1 里按 F4 被拒并记 `fixed_arena_base_not_seeded`，不记通过。
- [ ] 30–60s 短线 smoke：`arena_escape=0`、敌人交战、玩家未离开房间。
- [ ] 不用 `QuickRestart`、不写存档、不运行时换角色；fallback 未触发。

> 20 局 `room_escape_count=0`、`door_camping_ratio<10%` 属 **S3 重训阶段**验收，本任务不做（用户已确认拆分）。
>
> 2026-12-17 11:45 验收完成：上表 7 条全部闭环（见 `S3-fixed-arena.md` §8.2 / `artifacts/fixed_arena_live/20261217_1145_final/acceptance_summary.json`），固定房任务 ✅；S3 重训解锁。

---

## 当前任务：S3 重训（ADR-051）

**详细方案与阶段**：`docs/20-tasks/S3-retrain.md`。

- **阶段 0** ✅：`S3-failure.md` 补实机数据。
- **阶段 1** ✅：评估链 additive 字段（C# `fixed`/`escape_count` + Python info/eval 硬判据）；`artifacts/s3_retrain_smoke.json pass=true` 8/8 + 回归全绿 + Debug/Release 0 错 0 警。
- **阶段 2** ✅ **实机验收通过（2026-12-17 12:19）**：旧 DLL `8898197B…` 备份 `artifacts/deploy_backup/20261217_120818/` → Release `4f61a9e0…04efbf` 部署 → 用户重开（PID 7288）canonical F4 → 只读 TCP 抓真实 raw obs 确认 `fixed=True escape_count=0 base=(263,6) dims=(20,20)`，383 obs/0 重连/0 NaN/0 fallback/3 敌交战；`artifacts/fixed_arena_live/20261217_1219_phase2_verify/acceptance_summary.json`（verdict=PASS）。RUNBOOK §21。
- **阶段 3** 训练 ✅ / 20 局 eval ❌ **未达标（续训待决策）**：从零 100k 分块完成（`--timesteps 100000 --chunk-size 50000 --seed 20261108 --out artifacts/ppo_retrain --timescale 2 --record`，**不 `--resume`**），`train_100k_evidence.json`；20 局正式 eval 环境判据全过、性能判据全败（smp=19.5s/det=13.7s/ratio=0.70/s3c_pass=false/death_rate=1.0），干净的能力失败非卡门假阳性，`s3_eval_20ep_100352.json` + `s3_eval_20ep_acceptance.json`。100k 后是否续训到 500k 另行决策（ADR-051 不自动批准）。

---

## 后续（暂不进 NEXT）

- **S4 多房间泛化**：暂不开始。
- 旧 PPO 数字只作历史负结果，不覆盖。

---

## 本轮不做

- ❌ 阶段 2 不强杀游戏、不在游戏运行时覆盖 DLL（阶段 2 已于 12:19 实机验收通过，不再动 DLL）。
- ❌ ADR-052 训练快捷键只启动外部 CLI 训练（不带 `--stop-file`、不占控制台 Stop）；按前须确认 8765 空闲 + 阶段 2 实机验证通过。
- ❌ 阶段 3 不续用旧 `ckpt_1501789`（学了卡门）、不覆盖旧 eval JSON。
- ❌ 不把旧 PPO 数字写成 Demo A 通过。
- ❌ 不运行时换角色；不恢复 `QuickRestart`；不写存档。
- ❌ 不加全局硬房间守卫（`room_base`/`scope` 仍软标记）。

---

## 完成一个任务后

1. 更新 `docs/00-status/STATE.md` 看板。
2. 追加 `docs/00-status/SESSION_LOG.md`。
3. 新 API/概念写进 `docs/00-status/GLOSSARY.md` / `docs/10-design/game-api-notes.md`。
4. 用 3 句话向用户汇报：改了什么 / 为什么 / 怎么验收。
