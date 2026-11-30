# 下一步（NEXT）

> 最多 3 个任务。按顺序做，完成一个再开下一个。
> 每个任务必须先写验收标准，再写代码。

- **更新时间**：2026-11-30
- **当前阶段**：**S3 完成（Demo A 核心目标达成）**；下一步 Demo A 收尾 + P3/P4
- **总目标**：把 S3 的结果收尾成可展示的 Demo A，再用 P3/P4 提升训练可观测性。

---

## S3 结果摘要

| 阶段 | 状态 | 证据 |
|---|---|---|
| S3-A 15Hz / dt reward / 2D | ✅ A/B/D 通过；C 已批准豁免 | `docs/20-tasks/S3-ppo.md` 1.5；`artifacts/s3_acceptance_*` |
| S3-B 首次 PPO | ✅ 训练流程通过；性能由 S3-C 判 | `artifacts/ppo/s3b_train_summary.json pass=true` |
| S3-C 调优 | ✅ **通过** | `s3_eval_v2_1501789.json`：DET 53.524s / SMP 59.953s / ratio 0.8928；20 局、0 重连、0 NaN |

关键数字：

```text
det_mean_survival = 53.524s   (>=30)
smp_mean_survival = 59.953s   (>=45)
det/smp           = 0.8928    (>=0.75)
episodes          = 20 (10 det + 10 smp)
reconnects        = 0
nonfinite_obs     = 0
```

---

## 任务 1：Demo A 收尾

**状态**：✅ 报告 + 对照表 + 演示视频完成；规则 bot 由 ADR-041 偏离  
**报告**：`docs/30-reports/S3-report.md`（§8.1 对照表 / §8.2 录制步骤）

**目标**
把 S3 的结果变成可展示、可复述的 Demo A 产物。

**产出**
- [x] `docs/30-reports/S3-report.md`：目标、方法、训练规模、最终数据、限制
- [x] 1 段演示视频：`artifacts/demo/demo_a_det_60s.mp4`（第 4 局 52.264 游戏秒 / 26.6s 视频，DET）— 步骤见 S3-report §8.2
- [x] 对照表（写入 `docs/00-status/STATE.md`「Demo A 对照表」小节）：
  - 随机基线：17.397s
  - 规则 bot：未实现（ADR-041 偏离）
  - PPO：DET 53.524s / SMP 59.953s
- [x] 规则 bot 偏离记录在 `DECISIONS.md` ADR-041（用户在二选一中选「记录偏离」）

**录视频**
1. 游戏在 1-1 + F4 布场；
2. 用 OBS / Xbox Game Bar 录游戏窗口；
3. 跑 5 局 deterministic（不写 `--out`，自动唯一文件名）：
   ```powershell
   .\.venv\Scripts\python.exe .\scripts\eval_ppo.py `
     --ckpt artifacts/ppo/ckpt_1501789.zip `
     --episodes 5 --deterministic --record
   ```
4. 从输出 JSON 的 `episodes` 挑 `survival_s` 最大的一局（本次第 4 局 52.264s），用 episode JSONL 的 `sent_at` 时间戳对齐视频裁出，保存到 `artifacts/demo/demo_a_det_60s.mp4`（26.6s 视频）。
5. 首版 28.342s 备用：`artifacts/demo/demo_a_det.mp4`（证据 `s3_eval_demo_det_1ep.json`）。

**验收**
- [x] 报告写清楚“怎么训练、怎么评估、结果多少、哪里还不够”。
- [ ] 视频能看出是在躲避，不是贴墙/转圈 — 待用户录制。
- [x] 对照表能一页讲清 random / PPO，rule bot 标注 ADR-041 偏离。
- [x] `STATE.md` 更新为“Demo A 核心目标达成 + 收尾状态”。

---

## 任务 2：P3 难度面板

**状态**：⬜ 未开始（模型已具备，可做）

**目标**
在 P2 控制台上增加：

- 危险度（子弹距离/数量/HP）
- 策略不确定度（entropy）
- 价值估计（V(s)）
- move/roll 动作分布

**文件**
- `python/etg_gym/policy_probe.py`
- `python/console/ui.py` / `app.py`
- `scripts/console.py`

**验收**
- [ ] 用 `ckpt_1501789.zip` 加载策略，面板 1–5Hz 更新。
- [ ] probe 使训练/评估 FPS 下降 <5%。
- [ ] 危险度在“子弹贴脸”时明显升高。
- [ ] 动作分布与 eval 的 move entropy 趋势一致。

---

## 任务 3：P4 启停 + 回放

**状态**：⬜ 未开始

**目标**
- 控制台 Start/Stop 训练（`subprocess` + `stop.flag`）
- 模型下拉：`artifacts/ppo/ckpt_*.zip`
- JSONL 回放：`artifacts/sessions/`

**验收**
- [ ] Start 能拉起训练；Stop 会保存 checkpoint。
- [ ] 外部 CLI 启动的训练也能被显示。
- [ ] 回放一局 JSONL，地图与当时一致。

---

## 后续（暂不进 NEXT）

- **S4 清房/导航**：需要新阶段文档 + 新 ADR；当前 Demo A 不包含。
- **AutoBoot / Pathfinder**：仍延后（ADR-018）。
- **P3/P4 之外的运维**：多实例、always-on-top、fit-room 等。

---

## 本轮不做

- ❌ 不在 Demo A 收尾里改训练超参
- ❌ 不重跑 2M（S3-C 已通过）
- ❌ 不改 C# 插件 / obs schema
- ❌ 不做 S4 清房/导航

---

## 完成一个任务后

1. 更新 `docs/00-status/STATE.md` 看板。
2. 追加 `docs/00-status/SESSION_LOG.md`。
3. 新 API/概念写进 `docs/00-status/GLOSSARY.md` / `docs/10-design/game-api-notes.md`。
4. 用 3 句话向用户汇报：改了什么 / 为什么 / 怎么验收。
