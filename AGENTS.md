# AGENTS.md — 项目工作协议

> 任何 AI 或人接手本项目，先读 `START_HERE.md`（当前唯一入口），再读本文件、`docs/00-status/STATE.md` 和 `docs/00-status/NEXT.md`。
> 目标：让项目在上下文压缩、换会话、换人之后仍能继续。

---

## 项目一句话

用强化学习训练一个 AI，在《Enter the Gungeon》里闯关。Demo A（固定房 20×20，只靠**移动 + 翻滚**存活 60 秒）已于 2026-12-28 收口。当前是 Demo B：先在游戏原生房间里迁移生存能力，再加入射击与互动。

---

## 开始工作前（必须）

按顺序读：

1. `START_HERE.md` — 当前唯一路径
2. `docs/00-status/STATE.md` — 现在在哪
3. `docs/00-status/NEXT.md` — 下一步做什么
4. `docs/00-status/ADR-INDEX.md` — 全部 ADR 的导航（先看当前停点与分组）
5. `docs/00-status/DECISIONS.md` — 为什么这么做（按索引读具体 ADR，不必通读）
6. `docs/00-status/GLOSSARY.md` — 术语
7. 当前阶段相关：`docs/20-tasks/adr221-real-rooms.md`（Demo B 首项任务）、`docs/10-design/branch-framework.md`（ADR-200 主线）；`docs/20-tasks/S2.5-console.md` §7、`docs/20-tasks/S3-fixed-arena.md` 与 `docs/20-tasks/S3-ppo.md` 仅作历史

然后用 **5 句话**复述：

- 项目目标
- 当前阶段
- 已完成什么（带证据）
- 下一步做什么（带验收）
- 已知坑 / 不要做的事

**复述完等用户确认，再开始第一个任务。**

---

## 工作规则

任务单模板、实机采集、离线复算、异常处理和交接步骤见[开发与实验规范](docs/40-ops/DEVELOPMENT.md)。

1. **一次只做一个任务**；先写验收标准，再写代码。
2. 不确定的游戏 API 先查 `docs/10-design/game-api-notes.md` 或 ILSpy 反编译，**不要猜**。
3. 完成后必须更新 `docs/00-status/STATE.md`、`docs/00-status/NEXT.md`、`docs/00-status/SESSION_LOG.md`；新概念写进 `docs/00-status/GLOSSARY.md`。
4. 不修改与当前任务无关的文件。
5. 不擅自换技术路线（纯视觉、ViGEm、`QuickRestart` 重置等），先写进 `docs/00-status/DECISIONS.md` 讨论。
6. 每个阶段结束，用 3 句话说明：**改了什么 / 为什么 / 用户怎么验收**。
7. **没有写进文件的工作 = 没发生。**

---

## 技术栈（已定）

| 层 | 选择 |
|---|---|
| 游戏 | Enter the Gungeon 2.1.9（Steam build 3829397），Unity 2017.4.27f1，Mono x64 |
| Mod 框架 | BepInEx 5.4.21.0 x64 + HarmonyX |
| 插件 | C# **net35**，`game/EtgGym/` |
| 通信 | localhost TCP + JSON（S1） |
| 训练 | Python 3.12 + Gymnasium + stable-baselines3 + PyTorch cu128 |
| 观测 | grid `7×64×64` + scalars `20` + rays `32` |
| 动作 | `MultiDiscrete([9,16,2,2,2,2])`，动作重复 4 帧 |

---

## 路径

| 内容 | 路径 |
|---|---|
| **当前唯一入口** | `START_HERE.md` |
| 文档导航 | `docs/README.md` |
| 游戏 | `D:\steam\steamapps\common\Enter the Gungeon` |
| 插件源码 | `game/EtgGym/` |
| 部署目标 | `<游戏>\BepInEx\plugins\EtgGym\EtgGym.dll` |
| 日志 | `<游戏>\BepInEx\LogOutput.log` |
| Python venv | `.venv\Scripts\python.exe` |
| 当前存档备份（中文/1440×1080） | `backup/saves_current.zip` |
| 旧备份 | 已删除，只保留 `saves_current.zip` |
| 学习计划 | `D:\VS Code\ETG_selfLearning\docs\01-学习路线.md`（已移出工程） |

---

## 常用命令

完整命令见 `docs/40-ops/RUNBOOK.md`。最常用的三条：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\build_deploy.ps1
Get-Content "D:\steam\steamapps\common\Enter the Gungeon\BepInEx\LogOutput.log" -Tail 50
.\.venv\Scripts\python.exe .\scripts\check_env.py
```

---

## 不要做

- ❌ 不要用 `QuickRestart` 做训练重置（本机已复现写坏存档）。
- ❌ 不要恢复旧备份（已删除）；需要恢复时只用 `backup/saves_current.zip`，且先确认语言/分辨率。
- ❌ 不要用纯像素输入替代结构化观测（除非 `DECISIONS.md` 记录原因）。
- ❌ 不要引入 ViGEmBus / vgamepad。
- ❌ 不要提交游戏 DLL、`.venv`、`decompiled/`、`backup/`。
- ❌ Demo B 在 [ADR-221](docs/20-tasks/adr221-real-rooms.md) 第一步、第二步通过前不训练、不开放射击；射击头的设计、奖励和验收须先记入 `docs/00-status/DECISIONS.md`。导航、商店和换层尚未设计，不要自行开始。
- ❌ 不要把 F 键当训练接口（F12 与 Steam 截图冲突）。
- ❌ 不要在失焦/暂停状态下判断“注入失败”。

---

## 完成定义（DoD）

一个任务算完成，必须同时满足：

1. 有明确的验收命令或操作步骤；
2. 验收通过，并留下证据（日志 / 截图 / 输出）；
3. `docs/00-status/STATE.md` 看板已更新；
4. `docs/00-status/SESSION_LOG.md` 已追加；
5. 用户能用 3 句话复述这次改动的目的和结果。

---

## 收尾协议

每次会话结束前执行：

1. 更新 `docs/00-status/STATE.md`
2. 更新 `docs/00-status/NEXT.md`
3. 追加 `docs/00-status/SESSION_LOG.md`
4. 新概念写入 `docs/00-status/GLOSSARY.md`
5. 用 3 句话向用户汇报
