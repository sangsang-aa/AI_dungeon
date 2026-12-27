# 操作手册（RUNBOOK）

> 所有“怎么跑”的命令都放这里，避免每次让 AI 猜路径。
> 验收流程和证据要求见[开发与实验规范](DEVELOPMENT.md)。确认脚本默认模式后再运行，ADR-136 实机脚本只有带 `--verify` 和已有证据目录才走离线复验。

---

## ADR-197 蓝霰泛化复验

以下命令离线核对封存哈希、10 局回执、清场、三类弹源、策略动作、双红恢复与报告。依赖本地只读副本和实机记录。提交 aa3ae8f 和本地标签 adr196-update32 固定原训练代码，Git 不含模型。

```powershell
$env:PYTHONPATH = (Resolve-Path python).Path
$py = ".\.venv\Scripts\python.exe"
& $py -B -m unittest tests.test_adr197_mixed tests.test_adr196_ppo
& $py -B -m scripts.adr197_mixed artifacts/adr197_mixed/run01
```

若另获实机要求，使用新空目录，将 --live 加在最后。启动前检查部署 SHA256、配置、8765 独占、固定房和连续时钟。只在重置包附加 mixed_eval=1，按点位顺序放子弹兵、红霰和蓝霰。首局核对 GUID 和发弹，十局报告中检查 exposure_ok 与 passed。正常死亡计入结果，技术故障保留原始尝试并在核查后以原目录续跑。最后核对 restore 回执、插件持有暂停和模型摘要。

## ADR-196 四向攻击观测 PPO 复验

已有 run01 先按下列方式离线复算，不连接游戏。report 从已校验的逐步特征重演所有更新，重查模型、优化器、逐局事件和留出动作。near 用实际回执核对每拍奖励和近距分布。

```powershell
$env:PYTHONPATH = (Resolve-Path python).Path
$py = ".\.venv\Scripts\python.exe"
$root = "artifacts/adr196_ppo/run01"
& $py -B -m unittest tests.test_adr196_ppo tests.test_adr195_init tests.test_adr194_obs tests.test_adr193_attack tests.test_adr192_sides tests.test_adr191_trap tests.test_adr190_red tests.test_adr189_survival
& $py -B -m scripts.adr196_report $root
& $py -B -m scripts.adr196_near $root 128
```

如需从原始通信重新执行整条离线链，运行 `& $py -B -m scripts.adr196_ppo $root`。日程和源码摘要必须匹配。实机另用新目录，仅在用户要求实机时给该命令加 --live。入口按冻结一局、128 局训练、四向 10 局、普通 10 局、探针 3 局、双红恢复执行。每局回放核实后才接纳，每 4 局保存检查点并重载。旧模型加载走 initial()，新模型另需 load_state_dict 加载检查点 net，不能交给 ADR-190 的普通 network。

若因时钟异常退出，先看 failure.txt、wire 末尾及断开暂停，确认原进程退出。失焦先切回游戏并核对两次稳定日志。技术失败按原日程、同目录及相同源码恢复，已通过的批次只重载并核对摘要。完成后核对 restore 的 wire 末帧、零弹、满血、默认双红、无探针及插件持有暂停。

## ADR-195 初始化离线复验

使用 ADR-190 update04 和 ADR-193、ADR-192 两组实测原始回执。仅复放，不启动游戏或优化器。结果存在时逐字段核对，包含逐局、逐种子、整体结果及缩放边界。

```powershell
$env:PYTHONPATH = (Resolve-Path python).Path
$py = ".\.venv\Scripts\python.exe"
& $py -B -m unittest tests.test_adr195_init tests.test_adr194_obs tests.test_adr193_attack tests.test_adr192_sides tests.test_adr191_trap tests.test_adr190_red tests.test_adr189_survival
& $py -B -m scripts.adr195_init artifacts/adr195_init/results.json
```

预期 3 局普通三红、10 局四向，9518 次自由决策。near_stop 的 stop 是原本选停那 45 拍继续停步的平均概率。reset_min 与 reset_max 是各列独立极值，不能当作同一个种子的表现。

## ADR-194 攻击观测离线复验

从项目根目录运行。仅重放 ADR-193 录制和计算梯度，无优化步骤。已有报告将逐字段核对。

```powershell
$env:PYTHONPATH = (Resolve-Path python).Path
$py = ".\.venv\Scripts\python.exe"
& $py -B -m unittest tests.test_adr194_obs tests.test_adr193_attack tests.test_adr192_sides tests.test_adr191_trap tests.test_adr190_red tests.test_adr189_survival
& $py -B -m scripts.adr194_obs artifacts/adr194_obs/audit.json
```

预期 2427 次自由决策，48 次近枪口前摇，其中 45 次选停。4 个失血窗口对应同一次事件。首版 report.json 缺概率与梯度信息，以 audit.json 为准。

## ADR-193 攻击观测复验

以下仅读实测轨迹。旧轨迹脚本需要全新的输出名，后续复放和统计会核对现有文件。

```powershell
$env:PYTHONPATH = (Resolve-Path python).Path
$py = ".\.venv\Scripts\python.exe"
$dir = "artifacts/adr193_attack/run01"
$model = "artifacts/adr190_red/run01/train/update04.pt"
& $py -B -m unittest tests.test_adr193_attack tests.test_adr190_red
& $py -B -m scripts.adr193_legacy "artifacts/adr193_attack/legacy-$([guid]::NewGuid()).json"
& $py -B -m scripts.adr190_red $dir attack --model $model
& $py -B -m scripts.adr190_red $dir probe
& $py -B -m scripts.adr193_attack $dir
```

预期 148 波，前摇覆盖 148，492 个有效预警拍。新实测须另用空目录，核对插件、权重、固定房、运行时钟和 TCP 独占。仅获实机确认后按顺序为 attack 和 probe 两条命令追加 --live，核对每条退出码。probe 最后恢复双红，检查日志暂停、无残弹和 attack_version 缺席。再去掉 --live 复验。不可用训练入口替代冻结验证。

## ADR-192 四向弹排复验

以下不连接游戏，使用已收齐的实测记录。距离及时长输出需用新文件。

```powershell
$env:PYTHONPATH = (Resolve-Path python).Path
$py = ".\.venv\Scripts\python.exe"
& $py -B -m scripts.adr192_distance artifacts/adr192_sides/recount.json
& $py -B -m unittest tests.test_adr192_sides tests.test_adr191_trap tests.test_adr190_red
$dir = "artifacts/adr192_sides/run01"
& $py -B -m scripts.adr190_red $dir sides --model artifacts/adr190_red/run01/train/update04.pt
& $py -B -m scripts.adr190_audit $dir sides
& $py -B -m scripts.adr190_timing $dir sides
& $py -B -m scripts.adr190_red $dir probe
& $py -B -m scripts.adr192_horizon "$dir/recount.json" artifacts/adr190_red/run01/train artifacts/adr190_red/run01/after artifacts/adr191_trap/run01/trap "$dir/sides"
```

新实测使用新目录。确认四向 DLL 已加载，固定房已就绪且没有游戏菜单暂停，再给 sides 采集命令增加 `--live`。实测后执行 `& $py -B -m scripts.adr190_red $dir probe --live` 恢复并核对双红暂停。检查 by_source 各边的实际曝光和跳过。没有发射的边不能判通过。上方组仍用 trap。

## ADR-191 三红弹排复验

实测需要加载支持 red_trap 的插件。沿用 ADR-190 最终权重与 after 的十个布局，录制用新目录。trap 与 probe 首次录制时加 `--live`，后者最后一次恢复默认双红。下面只读已有回执，缺少完整记录会停止。

```powershell
$env:PYTHONPATH = (Resolve-Path python).Path
$py = ".\.venv\Scripts\python.exe"
$dir = "artifacts/adr191_trap/run01"
& $py -B -m unittest tests.test_adr191_trap
& $py -B -m scripts.adr190_red $dir trap --model artifacts/adr190_red/run01/train/update04.pt
& $py -B -m scripts.adr190_audit $dir trap
& $py -B -m scripts.adr190_timing $dir trap
& $py -B -m scripts.adr190_red $dir probe
```

检查每排 27 个不同实例、向下速度 5、清理剩余 0。每个 Unity 帧检查发射时间，两个回执之间可能仍保持前一条指令，发射时的动作编号须属于这两个回执之一。按波次统计命中、保护穿弹和穿弹到落地后 0.2 秒无伤且未撞敌。同拍扣血只能说明时间重合。

若回执恰逢生成帧而整排尚未进入可见列表，检查 waves 中的 visible_seq 必须等于 seq + 1，下一拍须完整看到同一批弹。timing 的 walk_restored 指首次 C 帧仅去除可见陷阱弹便恢复步行解的段数，restored_clean 仅计该拍选滚并无伤穿过同一排的段数。

## ADR-190 随机红霰

以下默认离线，要求本机已有对应组完整记录。probe 复算全部出生点和双红恢复。triples 为固定三红与随机三红，pair 为随机双红。before 与 after 用相同 10 个布局。训练重放对照所有采样动作、价值、logp、特征、回报、优化器和每批权重。

```powershell
$env:PYTHONPATH = (Resolve-Path python).Path
$py = ".\.venv\Scripts\python.exe"
$dir = "artifacts/adr190_red/run01"
& $py -B -m unittest tests.test_adr190_red tests.test_adr189_survival
& $py -B -m scripts.adr190_red $dir probe
& $py -B -m scripts.adr190_red $dir triples
& $py -B -m scripts.adr190_red $dir before
& $py -B -m scripts.adr190_train $dir
& $py -B -m scripts.adr190_red $dir after --model "$dir/train/update04.pt"
& $py -B -m scripts.adr190_red $dir pair
& $py -B -m scripts.adr190_audit $dir
& $py -B -m scripts.adr190_timing $dir
& $py -B -m scripts.adr190_wall_check "$dir/fixed"
& $py -B -m scripts.adr190_wall_check "$dir/random"
```

实机先核对[部署哈希](../../artifacts/adr190_red/deploy01/after.json)、Pilot 固定房和独占连接。使用新目录，仅 red 和 train 两个入口加 `--live`。每局最后断开暂停，下一局重连。相同目录断点续跑会核对已验收局，核查失败原因后只补时钟或通信中断局。训练从头核对已存更新。末尾单独执行 `-m scripts.adr190_red $dir restore --live` 恢复旧双红。每次需要重新恢复时应另选新的目录。若出现证据缺失、动作不符或重放错误，先保留现场，不得用新局覆盖。

## ADR-186 至 ADR-189 训练与复验

在仓库根目录执行。下面只复验现有记录，无需开游戏。pressure 脚本只适用这组满血且零滚的记录，核对每局回执、动作、历史 C 类样本及原始记录哈希。

```powershell
$env:PYTHONPATH = (Resolve-Path python).Path
.\.venv\Scripts\python.exe -B -m unittest tests.test_adr186_cost tests.test_adr187_row tests.test_adr188_mixed tests.test_adr189_survival
.\.venv\Scripts\python.exe -B -m scripts.adr184_live artifacts/adr188_mixed/train01/best.pt artifacts/adr188_mixed/live01
.\.venv\Scripts\python.exe -B -m scripts.adr189_live artifacts/adr189_survival/train02/best.pt artifacts/adr189_survival/live02
.\.venv\Scripts\python.exe -B -m scripts.adr189_pressure artifacts/adr189_survival/live02 --model artifacts/adr189_survival/train02/best.pt
```

如需重新训练，下面每条命令都使用全新输出目录。adr186_compare 固定读取原 train01 和 ADR-184 train02。双红训练固定读取已选的 ADR-188 train01/best.pt 和 ADR-173 的 24 局，未自动替换为重训产物。第一版双红对照去掉 --travel-cost。

```powershell
$py = ".\.venv\Scripts\python.exe"
& $py -B -m scripts.adr184_train artifacts/adr186_cost/retrain01 --actual-cost --updates 120
& $py -B -m scripts.adr186_compare artifacts/adr186_cost/recheck01
& $py -B -m scripts.adr187_row artifacts/adr187_row/retrain01
& $py -B -m scripts.adr188_mixed artifacts/adr188_mixed/retrain01 --seed 18427
& $py -B -m scripts.adr188_mixed artifacts/adr188_mixed/retrain02 --seed 18827
& $py -B -m scripts.adr188_eval artifacts/adr188_mixed/train01/best.pt artifacts/adr188_mixed/recheck01 --holdout
& $py -B -m scripts.adr189_survival artifacts/adr189_survival/retrain02 --travel-cost .02
```

实机只在确认独占游戏后给对应 live 入口更换全新目录并加 `--live`。双红实机共 3 局，最后一次软重置恢复双红，检查断开暂停。若游戏时钟间隔超过 200 ms 则保留中断批次，核对焦点与响应，勿改上限。回放时去掉 `--live`。课程另用 `-m scripts.adr188_audit artifacts/adr188_mixed/live01` 复算独立证据，其中 peak 是沿目标方向相对目标中心的有符号最大偏移。

## ADR-185 迁移复验

按下一节重放原实机记录。以下只读冻结模型与报告，输出目录须全新。

```powershell
$env:PYTHONPATH = (Resolve-Path python).Path
.\.venv\Scripts\python.exe -B -m unittest tests.test_adr185_transfer
.\.venv\Scripts\python.exe -B -m scripts.adr185_transfer artifacts/adr185_transfer/check03
```

## ADR-184 穿弹策略复验

下列命令只读权重、重放 TCP 并复核碰撞。重新模拟训练使用 `-m scripts.adr184_train` 加新输出目录和 `--updates 120`。仅在准备好独占游戏时为 live 入口另换全新目录并追加 `--live`。

```powershell
$env:PYTHONPATH = (Resolve-Path python).Path
.\.venv\Scripts\python.exe -B -m scripts.adr184_live artifacts/adr184_ppo/train02/best.pt artifacts/adr184_ppo/live02
.\.venv\Scripts\python.exe -B -m scripts.adr184_audit
```

## ADR-183 课程观测复验

仓库根目录执行。需要 ADR-181、182 本地收发和 ADR-173 双红原记录。输出目录须全新。预期 214 帧，6 次受伤、3 次无伤，另排除 2 次。只把 frames.jsonl 内层 observation 用作观测，外层字段仅供定位。

```powershell
$env:PYTHONPATH = (Resolve-Path python).Path
.\.venv\Scripts\python.exe -B -m unittest tests.test_adr177_curriculum tests.test_adr180_wall tests.test_adr181_wall_probe tests.test_adr182_routes tests.test_adr183_course_obs
.\.venv\Scripts\python.exe -B -m scripts.adr183_course_obs artifacts/adr183_course_obs/check03
```

## ADR-182 走滚复验

以下只读四段实机收发和 ADR-181 校准记录。live04 已包含前三段原始副本。依次校验哈希、重放动作、再独立统计失血和停稳。新实机另行确认，用新目录，旧中断记录只适用本次复验。

```powershell
$env:PYTHONPATH = (Resolve-Path python).Path
.\.venv\Scripts\python.exe -B -m unittest tests.test_adr182_routes
.\.venv\Scripts\python.exe -B -m scripts.adr182_routes artifacts/adr182_routes/live04
.\.venv\Scripts\python.exe -B artifacts/adr182_routes/live04/audit.py
```

## ADR-181 整排复验

仓库根目录运行。下列命令均为离线，live01 为实机记录，改成 check01 可复算合成数据。两组 C# 测试各用独立进程，避免模拟类型重名。

```powershell
$env:PYTHONPATH = (Resolve-Path python).Path
dotnet build game/EtgGym/EtgGym.csproj -c Release --no-restore
powershell.exe -NoProfile -Command '$ErrorActionPreference="Stop"; Add-Type -Path tests/ProjectileCourseTests.cs,game/EtgGym/ProjectileCourse.cs,game/EtgGym/Net/TcpServer.cs; [EtgGym.ProjectileCourseTests]::Run()'
powershell.exe -NoProfile -Command '$ErrorActionPreference="Stop"; Add-Type -Path tests/ShotVelocityTests.cs,game/EtgGym/ShotVelocity.cs; [EtgGym.ShotVelocityTests]::Run()'
.\.venv\Scripts\python.exe -B -m unittest tests.test_adr181_wall_probe
.\.venv\Scripts\python.exe -B -m scripts.adr181_wall_probe artifacts/adr181_wall/live01
```

实机另获许可后先核对[部署哈希](../../artifacts/adr181_wall/deploy01/after.json)、启动日志和配置。版本一致时沿用当前插件。确认 Pilot 固定房、游戏响应、无手动暂停且 8765 无其他客户端。将末行目录改为全新目录并加 `--live`。脚本会主动断开，等插件暂停再重连，最后恢复双红并断开。保留两份 wire 文件和同期日志，检查两条 `[wall] cleanup` 及最终 `train=False paused=True owned=True`。去掉 `--live` 同目录复算。异常看 failure.txt 并确认现场阵容，停止后续试验。

## ADR-179 单弹复验

在仓库根目录执行。默认离线，比对收发记录与摘要，不连接游戏。

```powershell
$env:PYTHONPATH = (Resolve-Path python).Path
.\.venv\Scripts\python.exe -B -m unittest tests.test_adr179_single_shot
.\.venv\Scripts\python.exe -B scripts/adr179_single_shot.py artifacts/adr179_single_shot/check02
```

另获实机许可后，用新目录并加 `--live`。先核对 Pilot 固定房、可响应、非手动暂停、8765 无客户端和[插件哈希](../../artifacts/adr179_single_shot/check02/hashes.json)。脚本会软重置、实测一次受击与一次定向翻滚，最后恢复双红。失败时保留原目录，先看 failure.txt、wire.jsonl 和插件日志，核实是否已恢复双红。断开后确认 `train=False paused=True owned=True`。

旧实验校验指定 DLL。部署新版后直接跑旧全量测试会遇到 `Digest mismatch`。以下命令仅在离线单测进程中指向部署前保留的原件，保留原 SHA-256 检查。不要用它启动实机。

```powershell
@'
from pathlib import Path
import unittest
import etg_gym.roll_loop as loop
loop.PLUGIN = Path("artifacts/adr179_single_shot/deploy01/EtgGym.old.dll").resolve()
loop.check_file(loop.PLUGIN, loop.DLL)
suite = unittest.defaultTestLoader.discover("tests")
raise SystemExit(not unittest.TextTestRunner().run(suite).wasSuccessful())
'@ | .\.venv\Scripts\python.exe -B -
```

## ADR-176 与 ADR-177 离线复核

只读历史回放，无需启动游戏。先查[现成证据与重查条件](../20-tasks/adr177-curriculum.md#开工前先查这张表)。如输入或计算有变化，使用[ADR-176 命令](../20-tasks/adr176-action-audit.md#命令)或[ADR-177 命令](../20-tasks/adr177-curriculum.md#实施前验收)，输出路径必须另取新名称。

## 按用途找命令

- 环境与操作按章节号查找。§1–5 包含版本、插件部署、游戏、日志与 Python，§7 是存档，§9–10 是排障与自检。
- 控制台见 §17–18，固定房实机验收见 §19。实机前核对[任务边界](../00-status/NEXT.md)。
- 早期 S3 训练与 ADR-175 之前的实验复验命令已归档。

[清理前完整操作手册](https://github.com/sangsang-aa/AI_dungeon/blob/6901133a0557a7c73aebfd0fb01a89148ae5538d/docs/40-ops/RUNBOOK.md) · [归档和取回方法](../README.md#历史存档)

## 1. 路径与版本

| 项 | 值 |
|---|---|
| 项目根 | `D:\AI_dungen` |
| 游戏 | `D:\steam\steamapps\common\Enter the Gungeon` |
| 游戏版本 | 2.1.9（Steam build 3829397） |
| Unity | 2017.4.27f1，Mono x64 |
| BepInEx | 5.4.21.0 x64 |
| 插件 | `game/EtgGym/`（net35） |
| 部署目标 | `<游戏>\BepInEx\plugins\EtgGym\EtgGym.dll` |
| 日志 | `<游戏>\BepInEx\LogOutput.log` |
| Python | `.venv\Scripts\python.exe`（3.12.16） |
| PyTorch | 2.11.0+cu128 |
| SB3 / Gymnasium | 2.9.2 / 1.4.0 |
| 当前存档备份 | `backup/saves_current.zip` |

---

## 2. 构建并部署插件

先关闭游戏（DLL 被占用会失败）。

```powershell
cd D:\AI_dungen
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\build_deploy.ps1
```

只构建、不部署：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\build_deploy.ps1 -NoDeploy
```

指定其他游戏目录：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\build_deploy.ps1 -GameDir "D:\path\to\game"
```

---

## 3. 启动游戏

- **直接从 Steam 启动**，不要走 Thunderstore Mod Manager（避免 profile 与根目录双份 BepInEx）。
- 不要同时开 BepInEx 控制台（会抢焦点导致暂停）。
- **S2.5-P0 起改为后台训练**：游戏窗口化后失焦也要继续跑逻辑，不再需要保持前台、不再启动 `keep_etg_focus.ps1`。靠 `PauseWatchdog=true` 恢复偶发暂停；若仍频繁暂停，按 ADR-026 上 Harmony `BackgroundMode` 补丁。
- 旧脚本 `scripts/keep_etg_focus.ps1` 仅为历史备用，**训练时不要运行**（它会每秒抢焦点，正是 P0 要消除的行为）。

---

## 4. 看日志

```powershell
$log = "D:\steam\steamapps\common\Enter the Gungeon\BepInEx\LogOutput.log"
Get-Content $log -Tail 50
```

只看关键行（排除刷屏）：

```powershell
Get-Content $log | Select-String -CaseSensitive -Pattern '\[E[0-9]|\[S1|\[S0\]|\[reset\]|Exception|\[Error' | ForEach-Object { $_.Line } | Select-Object -Last 60
```

确认插件加载：

```powershell
Select-String -Path $log -Pattern 'EtgGym 0\.1\.0 loaded|Harmony lifecycle'
```

---

## 5. Python 环境

系统默认 Python 仍是 3.14；**所有命令都显式用 venv**。

```powershell
cd D:\AI_dungen
.\.venv\Scripts\python.exe --version
.\.venv\Scripts\python.exe .\scripts\check_env.py
```

激活（可选）：

```powershell
.\.venv\Scripts\Activate.ps1
```

被执行策略拦截时（只影响当前窗口）：

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\.venv\Scripts\Activate.ps1
```

`uv` 已写入用户 PATH，但当前终端可能看不到；新开 PowerShell 即可，或刷新：

```powershell
$env:Path = [System.Environment]::GetEnvironmentVariable("Path","Machine") + ";" + [System.Environment]::GetEnvironmentVariable("Path","User")
```

---

## 6. 学习样例

CartPole：

```powershell
.\.venv\Scripts\python.exe -c "import gymnasium as gym; from stable_baselines3 import PPO; m=PPO('MlpPolicy', gym.make('CartPole-v1'), verbose=1, device='cpu'); m.learn(50000)"
```

LunarLander：

```powershell
.\.venv\Scripts\python.exe -c "import gymnasium as gym; from stable_baselines3 import PPO; m=PPO('MlpPolicy', gym.make('LunarLander-v3'), verbose=1, device='cpu'); m.learn(300000)"
```

TensorBoard：

```powershell
.\.venv\Scripts\tensorboard.exe --logdir tb
```

> 纯 MLP 用 CPU；CNN/栅格图训练再用 GPU。

---

## 7. 存档

- 备份：`backup/saves_current.zip`
- 存档目录：`%USERPROFILE%\AppData\LocalLow\Dodge Roll\Enter the Gungeon`
- 旧备份已删除，只保留这一份当前存档。
- 恢复前先关闭游戏，再解压覆盖；恢复后先确认语言/分辨率。
- **训练禁用 `QuickRestart`**（可能写坏存档）。

---

## 8. Git

```powershell
cd D:\AI_dungen
git status
git add -A
git commit -m "docs: add project memory files"
```

不要提交：游戏 DLL、`.venv/`、`decompiled/`、`backup/`（`.gitignore` 已覆盖）。

---

## 9. 排障

| 现象 | 排查 |
|---|---|
| 游戏启动报错/闪退 | 检查 `winhttp.dll`、`doorstop_config.ini`、`BepInEx\core\BepInEx.Preloader.dll` 是否齐全；是否同时存在 `version.dll` |
| 日志没有 `EtgGym loaded` | DLL 是否在 `BepInEx\plugins\EtgGym\`；游戏是否用 TMM 启动 |
| 角色不动 | 是否失焦暂停（`Time.timeScale=0`）；是否在 `Preload`/加载场景 |
| 按键没反应 | 先点一下游戏窗口；F12 被 Steam 截图占用 |
| 训练中突然停住 | 看门狗未启用；`PreventPausing` 未设置 |
| 存档异常 | 恢复 `backup/saves_current.zip`；不要再调用 `QuickRestart` |
| `XInputInterface32.dll` 报错 | ETG 自带 x86 插件，**无害** |
| 插件编译报缺 DLL | 用 `-p:GameDir=...` 指向正确游戏目录 |

---

## 10. 一键自检

```powershell
cd D:\AI_dungen
.\.venv\Scripts\python.exe .\scripts\check_env.py
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\build_deploy.ps1 -NoDeploy
Test-Path "D:\steam\steamapps\common\Enter the Gungeon\BepInEx\plugins\EtgGym\EtgGym.dll"
```

---

## 17. S2.5-P3 难度面板验证（ADR-045~048）

> 离线验收，**不需要游戏、不启动训练/评估**；checkpoint 只做 `model.policy` 的纯 forward。
> 对应 `docs/20-tasks/S2.5-console.md` §6。

```powershell
cd D:\AI_dungen

# 离线冒烟（默认 ckpt=artifacts\ppo\ckpt_1501789.zip，默认输出=artifacts\p3_smoke.json）
.\.venv\Scripts\python.exe .\scripts\p3_smoke.py

# 指定其他 checkpoint / 输出路径（避免覆盖旧证据）
.\.venv\Scripts\python.exe .\scripts\p3_smoke.py --ckpt artifacts\ppo\ckpt_500000.zip --out artifacts\p3_smoke_alt.json

# 打开只读控制台看面板（可与训练/评估并行；只读 UDP 8767，心跳 UDP 8768）
.\.venv\Scripts\python.exe .\scripts\console.py
```

期望（`artifacts/p3_smoke.json`）：

| 项 | 期望 |
|---|---|
| `pass` / checks | `pass=true`；31/31 全绿 |
| probe 频率 | 每 10 决策 ≈ 1.5Hz（1–5Hz） |
| danger | `near=72.3`、`far=0.0`、`delta=72.3` |
| 兼容性 | 旧 payload（无 `policy`）/ `--no-udp` 正常；同局缺失帧 latch，reset 清空 |
| 面板 | 1600×900 三栏；60s 时间窗；3×3 方向盘方向映射 |
| 开销 | 2000 步 `overhead_pct=1.903% < 5%` |

> `adr` 字段固定为 `ADR-045`（probe 基线）；面板迭代见 ADR-046/047/048，不需改该字段。
> 实机显示验收另见 `artifacts/p3_live_panel.png`、`artifacts/p3_cards_render.png`；那是 1 局确定性 eval 的显示验证，**不是 S3 指标**。
> P3 已完成，本节的命令仅用于回归，不要借机启动训练或 S3 评估。

---

## 18. S2.5-P4 启停 + 回放验证（ADR-049）

> 离线验收，不需要游戏、不启动真实训练、不连 TCP 8765。假子进程只 `time.sleep`。
> 对应 `docs/20-tasks/S2.5-console.md` §7。

```powershell
cd D:\AI_dungen

# 离线验收（默认输出 artifacts\p4_smoke.json；避免覆盖旧证据可加 --out）
.\.venv\Scripts\python.exe .\scripts\p4_smoke.py

# 打开 P4 控制台（Start/Stop/模型选择/回放）
.\.venv\Scripts\python.exe .\scripts\console.py
#   可选：--ckpt-root artifacts\ppo --run-root artifacts\console\runs --stop-timeout 30
```

键盘操作：↑↓ 选模型；Enter 启动本控制台自己的训练子进程；S 写本 run 的 stop.flag；R 进入/退出回放；Space 暂停回放；←→ 跳 5s；Esc 退出回放。

期望（`artifacts/p4_smoke.json`）：

| 项 | 期望 |
|---|---|
| `pass` / checks | `pass=true`；24/24 全绿 |
| stop 作用域 | 外部 CLI 默认 `--stop-file=None`；两 run 目录独立；超时只杀自己 PID |
| 活动判定 | eval → `eval: external`；无字段 → `external live`；train → `train: external` |
| 回放 | 双根 `artifacts/sessions/` + `artifacts/ppo/sessions/`；15Hz；进入/seek/退出清空 state |
| 回归 | `p2_smoke` 10/10、`p3_smoke` 31/31 |
| 边界 | 不启动游戏/训练/eval；不连 8765；不产生训练证据 |

> `train_ppo.py` 只有在控制台显式传 `--stop-file` 时才会检查 flag；手动 CLI 训练不受控制台 Stop 影响。
> 模型选择第一版只改标签与 `--resume` 路径，**不加载模型**；要加载给 P3 probe 用需另开 ADR。

---

## 19. 固定 runtime 战斗房间实机验收（ADR-044 方向 / ADR-050）

> ✅ **ADR-050 实机验收通过（2026-12-17 11:45）**：3 次独立启动一致 + 截图 + TCP 45s smoke；证据 `artifacts/fixed_arena_live/20261217_1145_final/acceptance_summary.json`。本节只有手工实机步骤，没有离线 smoke——依赖 Unity 运行时行为。
> 完整方案与实现记录见 `docs/20-tasks/S3-fixed-arena.md` §5/§6/§8；编译通过 ≠ 运行时正确，必须实机核对。

**前置（已由 AI 完成，2026-12-17）**
- Debug/Release 均 0 error 0 warning；游戏关闭后部署 Release 到 `<游戏>\BepInEx\plugins\EtgGym\EtgGym.dll`：
  - 大小 `79872` bytes，SHA256 `8898197BB29371C47856AEADD3B49AB3BF2623C48283B0C335D1D6E31D4B5303`（已修 `OnAfterDeserialize` 空引用）；
  - 回滚备份：`artifacts\deploy_backup\20261217_113010\`（修复前 `45C0300E…E2B71E6`）、`20261217_084534\`（固定房首版 `10F550EA…5986`）、`20261217_084104\`（固定房之前旧 DLL `72867B96…`）。
  - **首轮实机（2026-12-17）主方案失败**：旧 DLL `45C0300E…` 因 `EnsureFixedArena` 误调 `OnAfterDeserialize` 抛空引用，6 次均走 `fixed_arena_fallback=seal_entrance`，玩家留在 1-1 Entrance（截图为带祭坛雕像的旧房）。已修并重新部署，务必确认日志无 fallback 再验。
  - **修复后首轮复验（2026-12-17 11:33）**：当前 DLL 出现 2 次 canonical F4，均 `created ... dims=(20,20) connectedDoors=0 pits=0 placedObjects=0 roomEvents=0`、`fixed=True fallback=none`、3 敌交战；证据 `artifacts/fixed_arena_live/20261217_113350/`。仍缺 3 次独立重启、截图与 TCP 下短线 smoke，**不算完整通过**。
- 若需回滚：先关闭游戏，把备份 DLL 覆盖回去并校验哈希。

**操作步骤（canonical 唯一入口，必须从 Foyer 开始）**

```text
1. 关闭游戏（确认 Get-Process EtG 无进程）→ 启动游戏
2. 选人界面选 Pilot
3. 进入 Foyer
4. 在 Foyer 按 F4
     -> 设 seed 20261108 -> DelayedLoadNextLevel 加载 1-1
     -> 楼层生成后 AddRuntimeRoom 追加 20×20 空房 -> 传送 + 生成 3 敌
5. 观察画面 + 收集 <游戏>\BepInEx\LogOutput.log
6. 关游戏重开，重复步骤 1-5 共 3 次
```

**日志核对（`LogOutput.log`，缺一不可）**

| 关键行 | 期望 |
|---|---|
| `canonical start` | `[fixed_arena] canonical start: seed=20261108 from Foyer` |
| `created` | `connectedDoors=0 pits=0 placedObjects=0 roomEvents=0`，`dims=(20,20)` |
| 状态汇总 | `fixed= True escape= 0 fallback= none` |
| 禁止出现 | `fixed_arena_base_not_seeded`（随机 1-1 按 F4）、`fixed_arena_fallback=...`（走了 fallback） |

**画面核对**：空 20×20 方房、玩家在名义中心 `(10,10)`、3 个 Bullet Kin 交战、无门/障碍/道具。

**30–60s 短线 smoke**：必须让 Python env / echo 客户端连上 TCP 8765（日志出现 client connected），这样 `BuildObservation → ValidateArenaMembership` 才会按 obs step 跑；期间确认日志 `arena_escape` 始终 `0`、敌人持续交战、玩家未离开房间。仅静置游戏、无 TCP 客户端时 `escape=0` 只是静态快照，**不算 smoke 通过**。

**判定**：全部满足才把固定房状态改为 ✅；任一 fallback 触发即判主方案失败（46×33 fallback 房不算 20×20 通过）。
**之后**：归档日志/截图 → 更新 STATE/NEXT → 才允许进入 S3 重训与 20 局正式 eval。

> 边界：本任务不训练、不跑 20 局 eval、不碰 obs schema/reward/存档/QuickRestart/运行时换角色；F4 在随机 1-1 里按不会生效（设计如此，防不可复现）。

> ⚠️ **DLL 状态更新（ADR-051 阶段 2 ✅，2026-12-17 12:19）**：上面 §19 的 `8898197B…` 是固定房验收时的 DLL。S3 重训阶段 1 给 obs 加了 additive `fixed`/`escape_count` 字段，**当前已部署 Release `4f61a9e0…04efbf`**，旧版 `8898197B…` 备份在 `artifacts\deploy_backup\20261217_120818\`。阶段 2 已实机验收通过（真实 raw obs `fixed=True escape_count=0`，见 §21）。当前部署一律以 `STATE.md` 顶部为准。

---

## 20. 启动快捷键：控制台 / 训练一键启动器（ADR-052）

> ✅ 启动器已实现，`artifacts/launcher_smoke.json` 离线验收 `pass=true` 7/7（不启动训练、不连端口）。桌面 `.lnk` 需**用户本地**生成一次——沙箱/AI 环境禁止 COM 实例化，无法代生成。

**项目内脚本（已纳入 git）**

| 文件 | 作用 |
|---|---|
| `scripts\launch_console.bat` | 相对自身定位仓库根 + `.venv`，启动只读控制台 `console.py`；额外参数透传（如 `--window-pos 1920,0`） |
| `scripts\launch_train.bat` | 同样定位仓库根，启动 `train_ppo.py`，固定 `--timesteps 100000 --out artifacts\ppo_retrain --seed 20261108 --timescale 2 --record`，**无 `--resume` / 无 `--stop-file`**；输出新根 `ppo_retrain/` 不覆盖旧 `ppo/` 证据；额外参数透传 |
| `scripts\create_shortcuts.ps1` | 生成桌面 `.lnk`；`-Preview` 只打印计划、不写文件（离线验收用） |

**生成桌面快捷方式（用户本地跑一次）**

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\create_shortcuts.ps1
```

生成结果（默认当前用户桌面 `C:\Users\zh180\Desktop`）：

| 快捷方式 | 全局热键 | 指向 |
|---|---|---|
| `EtGym Console.lnk` | `Ctrl+Alt+C` | `launch_console.bat` |
| `EtGym Train.lnk` | `Ctrl+Alt+T` | `launch_train.bat` |

可指定其它目录：`-DesktopDir "D:\SomeDir"`。重复运行幂等（覆盖同名 `.lnk`）。不写注册表、不开机自启。

**离线验收（可重复跑）**

```text
.\.venv\Scripts\python.exe .\scripts\launcher_smoke.py --out artifacts\launcher_smoke.json
```

**边界（务必遵守）**
- 训练快捷键（`Ctrl+Alt+T`）是**外部 CLI 训练**（不带 `--stop-file`），不受控制台 Stop 控制，且**独占 TCP 8765**——按下前确保没有其它控制台/训练占用 8765。
- 按训练快捷键前须满足 ADR-051 前置：游戏处于 canonical 固定房（Foyer→Pilot→F4）、阶段 2 additive 字段实机验证通过（`fixed=true escape_count=0` 无 NaN）。启动器**不自动检查** Unity 状态（.bat 无法可靠判断），由使用人负责。
- 游戏全屏时全局热键可能被吞；回退方式为双击桌面图标。
- 热键组合若与其它软件冲突，改 `.lnk` 属性或双击图标，不影响项目。
