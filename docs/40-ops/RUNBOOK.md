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
- 以下训练与实验命令按当时的配置保留。按 ADR 编号搜索，只复验对应版本。

## ADR-135 翻滚观测复验

在项目根目录打开 PowerShell。每个新会话先执行下面的路径设置，保证脚本能导入 `python/etg_gym`。这只影响当前会话，遇到 `ModuleNotFoundError: No module named 'etg_gym'` 时先检查工作目录和这一步。

```powershell
$env:PYTHONPATH = "$PWD\python;$env:PYTHONPATH"
```

以下命令默认离线复算，不连接游戏。原始记录保存在本机 `artifacts`。报告脚本依次接收新组、明确选向对照、第五轮历史组。缺文件先核对目录和 `setup.json`，保留旧证据。

```powershell
.\.venv\Scripts\python.exe -B -X utf8 -m unittest discover -s tests
.\.venv\Scripts\python.exe -B -X utf8 scripts\adr135_coverage.py artifacts\adr135_landing\20261224_p01 --directed --landing
.\.venv\Scripts\python.exe -B -X utf8 scripts\adr135_coverage.py artifacts\adr135_directed\20261224_p01 --directed
.\.venv\Scripts\python.exe -B -X utf8 scripts\adr135_landing_report.py artifacts\adr135_landing\20261224_p01 artifacts\adr135_directed\20261224_p01 artifacts\adr135_coverage\20261224_pairs
```

第九轮两组短程实验在同一个已设置路径的会话中运行。第一条在内存复算 PPO，并与已保存的权重、Adam 和逐局记录逐项核对，成功时最后输出 `Verified 24 episodes`。第二条读取固定状态及真人留出集。两条均不连接游戏。

```powershell
.\.venv\Scripts\python.exe -B -X utf8 -u scripts\adr135_short.py artifacts\adr135_short\20261224_pair8
.\.venv\Scripts\python.exe -B -X utf8 scripts\adr135_short_report.py artifacts\adr135_short\20261224_pair8 artifacts\adr135_landing\20261224_p01
```

需要重新训练时在第一条命令中使用全新输出目录并加 `--live`，每组 8 局训练及 4 局冻结评估。原目录仅用于复验或从完整记录恢复中断实验。切勿将短程对照权重作为正式模型部署。

需要重新采样时，确认 Pilot 已进入种子 20261108 的三敌固定房，插件支持 `events.roll`，没有另一个 TCP 客户端。保留 `--directed --landing` 并用新目录。以下命令采 16 局，零更新。

```powershell
$out = "artifacts/adr135_landing/$(Get-Date -Format yyyyMMdd_HHmmss)"
.\.venv\Scripts\python.exe -B -X utf8 -u scripts\adr135_coverage.py $out --directed --landing --live
```

断线后看插件日志中 `train=False paused=True owned=True`。手动暂停时先核实游戏界面。时钟跳变和回执跳号保留失败子目录，重新聚焦并等待稳定，使用原目录和相同参数恢复。完整死亡局和行为超限局保留。遇到起滚或方向不符时，核对前一帧滚动状态、按钮、实发方向和起滚编号，查清前不要跳过记录。

ADR-136 阶段 1（红色霰弹枪第 4 敌）只读复验，不连接游戏：

```powershell
.\.venv\Scripts\python.exe -B -X utf8 scripts\adr136_red_shotgun_live.py --verify artifacts\adr136_red_shotgun\stage1_20261224_182926
```

阶段 1 实机采样需要游戏在固定房、BepInEx 配置 `RedShotgunEnemy = true`、已部署对应 DLL 且窗口前台空闲暂停，再运行 `scripts\adr136_red_shotgun_live.py`（新目录，自动检查配置/DLL/权重与失败隔离重试）。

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

## 11. S3-B 训练（ADR-036 修复完成且 DLL 已部署，待 60 秒预检后从 0 重跑）

> 对应 `docs/20-tasks/S3-ppo.md` 2.x / ADR-035 + ADR-036；离线 A 已更新（`artifacts/ppo/s3b_offline.json pass=true`，10 项）。ADR-036 Release DLL 已部署到 `<游戏>\BepInEx\plugins\EtgGym\EtgGym.dll`（74752B，SHA256 `72867B9653596533F4B8F946C9D40F38B2D716852C46EB7CC039983C2DBCD022`，`DEPLOY_VERIFY=OK`；旧版留档 `artifacts/deploy_backup/20261125_pre_ADR036/`）。首跑 702 步失败证据在 `artifacts/ppo/failed_20261125_1111/`，**不要**用旧 `ckpt_interrupt.zip` 续训。

```powershell
cd D:\AI_dungen

# 0) 离线回归（不需要游戏）
.\.venv\Scripts\python.exe .\scripts\train_ppo.py --resume artifacts\ppo\missing.zip --timesteps 1
.\.venv\Scripts\python.exe .\scripts\eval_ppo.py --ckpt artifacts\ppo\missing.zip --port 18765
.\.venv\Scripts\python.exe .\scripts\s3_acceptance.py --mode offline

# 0.5) DLL 已部署；重开游戏 + cfg Timescale=2 + 手动 1-1 F4 布场后，跑 60 秒 2x 预检（必须全绿）
.\.venv\Scripts\python.exe .\scripts\s3_acceptance.py --mode live --duration 60 --timescale 2 --out artifacts/s3_precheck_2x.json

# 1) 从 0 跑 100k（先跑这段看趋势；Timescale=2）
.\.venv\Scripts\python.exe .\scripts\train_ppo.py --timesteps 100000 --out artifacts/ppo --seed 20261108 --timescale 2 --record

# 2) Ctrl+C 或分段续训（绝对步数继续，不回零）
.\.venv\Scripts\python.exe .\scripts\train_ppo.py --timesteps 100000 --out artifacts/ppo --seed 20261108 --timescale 2 --resume artifacts\ppo\ckpt_100000.zip

# 3) 独立 20 局评估（10 deterministic + 10 sampled）
.\.venv\Scripts\python.exe .\scripts\eval_ppo.py --ckpt artifacts\ppo\ckpt_500000.zip --episodes 20 --out artifacts/ppo/s3_eval_500k.json

# 4) TensorBoard
.\.venv\Scripts\tensorboard.exe --logdir artifacts\ppo\tb

# 5) P2 只读控制台（可与训练/评估并行；只读 UDP 8767，不占 TCP 8765）
.\.venv\Scripts\python.exe .\scripts\console.py
#   可选：--port 8767 --fps 30 --window-pos 1920,0（副屏）
#   第二个实例 bind 失败会打印错误并 exit 2；关控制台不影响训练
```

训练前检查：

- **先彻底关闭游戏**，把 `game/EtgGym/bin/Release/EtgGym.dll`（74752 bytes，SHA256 `72867B9653596533F4B8F946C9D40F38B2D716852C46EB7CC039983C2DBCD022`）覆盖到 `<游戏>\BepInEx\plugins\EtgGym\EtgGym.dll` 并校验 hash；旧 DLL 会重新引入 NaN 与 `ts=1` 漂移。
- 游戏已手动选 Pilot → 进 1-1，`F4` 已生成 3 敌。
- 配置（`BepInEx\config\com.etggym.demo.cfg`）：`AutoBoot=false`、`DeathGuard=true`、`EnableTcp=true`、`KeepGameFocused=false`、`PauseWatchdog=true`、`Windowed=true`、**`Timescale=2`**（S3-B 用 2x；S3-A 的 1x 已收尾）。
- 60 秒预检必须 `ts_ok=true / paused_ok=true / 0 重连 / nonfinite_obs_fields=0 / hz_scaled∈[13.5,16.5] / pass=true`（ADR-037：频率按 scaled 游戏秒判，`hz` 是 wall-clock 信息字段，2x 下约 25Hz 属正常）；不通过不要开 100k。
- **不要**运行 `keep_etg_focus.ps1`；训练可后台运行，焦点切到 VS Code 也不暂停。
- 本训练进程独占 TCP 8765；P2 控制台只读 UDP 8767，按上方命令块第 5 条启动，可并行开；关控制台不影响训练（训练/评估可加 `--no-udp`）。
- 先跑 100k；不涨就停，不要直接挂 2M。证据：`ckpt_*.zip`、`eval_history.json`、`s3_eval_100k.json`、`s3_eval_500k.json`、`s3b_train_summary.json`。

---

## 12. S2.5-P0 后台训练验收

> 目的：确认游戏失焦后训练仍继续，不抢焦点、不刷屏 watchdog。
> 前置：手动进 1-1 + `F4` 生成 3 敌；配置见上节；游戏未运行。

```powershell
cd D:\AI_dungen

# 30 分钟后台验收：脚本运行时把焦点切到 VS Code，反复开关窗口
.\.venv\Scripts\python.exe .\scripts\p0_acceptance.py --duration 1800

# 快速烟测（60 秒）
.\.venv\Scripts\python.exe .\scripts\p0_acceptance.py --duration 60
```

脚本会边跑边从 `LogOutput.log` 采集证据，结果写入 `artifacts/p0_acceptance.json`，判定项：

| 判定 | 通过条件 |
|---|---|
| `obs_flowing` | obs 持续、reconnect=0 |
| `timescale_stable` | 全程 `timeScale=1` |
| `not_paused` | 全程 `IsPaused=false` |
| `watchdog_no_unpause` | `watchdog_unpause=0`（旧 ForceUnpause 回归信号） |
| `focus_moved_off_game` | 日志出现非游戏窗口在前台 |

人工补验（脚本无法自动判定）：手动 `Esc` 暂停在非训练模式下正常；不再调用 `SetForegroundWindow`（代码侧 `KeepGameFocused=false` 已保证 `TickFocusKeeper` 早退）。

> `watchdog_unfreeze`（受击/死亡清 BraveTime 乘数）是预期行为，只记录、不设阈值。

---

## 13. S2.5-P1 遥测/录制验证

> 前置：`p1_live.py` 需要游戏已进 1-1、TCP server 在跑，且没有其他客户端占用 8765。

```powershell
cd D:\AI_dungen

# 隔离验证：不需要游戏
.\.venv\Scripts\python.exe .\scripts\p1_smoke.py --steps 200

# 实机 30 秒随机循环
.\.venv\Scripts\python.exe .\scripts\p1_live.py --duration 30
```

期望：

| 项 | 期望 |
|---|---|
| `p1_smoke` | `pass=true`；UDP 200/200；recorder 200 行 |
| `p1_live` | `obs_count>0`、`reconnects=0`、UDP 近 100% 到达、JSONL 行数一致、3 帧位置精确 |
| 开销 | disabled <1µs/步；enabled <1ms/步 |

> 两个脚本支持 `--out artifacts/p1_*.json`，把证据落盘。

---

## 14. S2.5-P1.5 遥测集成层验证

```powershell
cd D:\AI_dungen

# 隔离验证（不需要游戏）：3 局 × 50 步，验证 wrapper + reset/episode + flush
.\.venv\Scripts\python.exe .\scripts\p1_wrap_test.py --out artifacts/p1_wrap.json

# 原 P1 冒烟（回归）
.\.venv\Scripts\python.exe .\scripts\p1_smoke.py --out artifacts/p1_smoke.json

# 实机 30s（游戏已在 1-1 布场、无其他客户端占用 8765）
.\.venv\Scripts\python.exe .\scripts\p1_live_wrap.py --duration 30 --out artifacts/p1_live_wrap.json
```

期望：

| 项 | 期望 |
|---|---|
| `p1_wrap_test` | `pass=true`；UDP 3 reset（episode 1/2/3）+ 150 step；JSONL 3 文件各 50 行；强杀不 close 仍保留 ≥41 行；动作原样透传 |
| `p1_smoke` | `pass=true`；payload 2035B；UDP 200/200；0.17ms/步 |
| `p1_live_wrap` | `pass=true`；reset 事件 episode=1；step 流动；>10 obs/s；0 重连 |

> P1.5 范围：**只验集成胶水**；2D 动作语义（`DemoAActionWrapper`）留 S3。顺序固定 `TelemetryWrapper(DemoAActionWrapper(EtgGymEnv))`。

---

## 15. 训练黑屏修复验证（ADR-031）

> 根因：训练接入前游戏处于暂停淡出（`fade=0/sat=0`）；训练 ON 后某处 `ForceUnpause` 只恢复 saturation，不恢复 `Pixelator.fade`，导致世界全黑但 UI 正常。已在训练 OFF→ON 入场时做一次性复位；运行中不再干预 Pixelator。

1. **先关闭游戏**（DLL 被占用时部署会失败）。
2. 部署 Release DLL：

```powershell
& "D:\AI_dungen\scripts\build_deploy.ps1" -Configuration Release
```

3. 配置 `BepInEx\config\com.etggym.demo.cfg` 确保 `PixelatorDiagnostics = true`（缺项时插件启动会自动写入默认值）。
4. 启动游戏，手动进 1-1，按 `F4` 布场。
5. 复跑触发脚本：

```powershell
cd D:\AI_dungen
.\.venv\Scripts\python.exe .\scripts\p1_live_wrap.py --duration 30 --out artifacts/p1_live_wrap_fixed.json
```

6. 抓入场与运行日志：

```powershell
Select-String -Path "D:\steam\steamapps\common\Enter the Gungeon\BepInEx\LogOutput.log" -SimpleMatch "[pix:" | Select-Object -Last 100
```

验收：

| 项 | 期望 |
|---|---|
| `[pix:entry-after:tcp-connect]` | `fade=1.000 sat=1.000 paused=False ts=1.00` |
| `[pix:tick]`（训练全程） | 不再出现 `fade=0.000`；世界可见 |
| 手动 Esc | 训练中按 Esc 仍能暂停（ADR-029b 不回归） |
| `p1_live_wrap_fixed.json` | `pass=true`，0 重连，UDP 全收 |

> 若仍有黑屏：确认日志里 `[pix:entry-before]` 与 `[pix:entry-after]` 是否都出现；只有 `mode-before/after` 而没有 `entry-*` 说明加载的不是新 DLL。

---

## 16. S3-A 验收（15Hz / dt reward / 2D 动作，ADR-034）

> 前置：`[Training] DeathGuard=true / AutoBoot=false / KeepGameFocused=false / PauseWatchdog=true / Timescale=1`，手动选 Pilot → 进 1-1 → `F4` 布场。不要用 `keep_etg_focus.ps1`。

1. 离线（无需游戏）：

```powershell
cd D:\AI_dungen
.\.venv\Scripts\python.exe .\scripts\s3_acceptance.py --mode offline
```

期望：`offline_pass=true`，动作映射 `(0,0)/(3,0)/(0,1)/(8,1)` 四条逐格相等，`reward_15_steps_sum=1.0`、`cap_clipped=true`、`clip_low=-12.0`、`clip_high=2.0`。

2. 实机 60s（唯一 TCP 客户端；控制台可同时只读 8767）：

```powershell
.\.venv\Scripts\python.exe .\scripts\s3_acceptance.py --mode live --duration 60 --out artifacts/s3_acceptance_live.json
```

期望：`steps∈[810,900]`、`hz∈[13.5,16.5]`、`dt_clipped_steps=0`、`reconnects=0`、日志稳态 `paused_ok/ts_ok=true`、动作空间 `[9,2]` 且无射击。日志里应出现一条 `[S3-A] decision clock started hz=15`（连接时初始化）。

3. 10 局随机基线（新口径）：

```powershell
.\.venv\Scripts\python.exe .\scripts\s3_acceptance.py --mode baseline --episodes 10 --out artifacts/s3_acceptance_baseline.json
```

期望：`mean_steps∈[250,350]`、`reward_matches=true`（`mean_reward ≈ survival - damage - 10*deaths`）。旧 46Hz 基线 `51.44/20.11s` 仅作历史参考。

4. 10 分钟 soak：

```powershell
.\.venv\Scripts\python.exe .\scripts\s3_acceptance.py --mode soak --duration 600 --out artifacts/s3_acceptance_soak.json
```

期望：`reconnects=0`、`max_step_gap_s≤5`、稳态 `paused=False ts=<cfg>`。

> 若 2x 训练（S3-B，cfg `Timescale=2`）：加 `--timescale 2` 再验；scaled 时间下每游戏秒仍 15 次决策，wall-clock 60s 约 120 游戏秒（步数约 1800）。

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

---

## 21. S3 重训阶段 2：additive 字段实机确认（ADR-051）✅ 通过（2026-12-17 12:19）

> **已验收通过**：用户重开游戏（PID 7288）canonical F4，只读 TCP 客户端抓真实 raw obs JSON 确认 `'version':2 / room.fixed=True / room.escape_count=0 / base=(263,6) / dims=(20,20)`，383 obs / 0 重连 / 0 NaN / 0 fallback / 3 敌交战（4 次死亡拦截）。证据 `artifacts/fixed_arena_live/20261217_1219_phase2_verify/acceptance_summary.json`（verdict=PASS）。下面步骤保留作复现记录。
> 前置：DLL 已是 `4f61a9e0…`（含 additive `fixed`/`escape_count`）；阶段 1 离线 smoke 8/8 通过。本步只确认新字段在真实 obs 里出现且正确，不训练。

```text
1. 启动游戏 → Pilot → Foyer → 按 F4（canonical 固定房）
2. 连一个只读客户端让 BuildObservation 跑起来（如 .\.venv\Scripts\python.exe .\scripts\echo_test.py --duration 20 --no-shoot）
3. 检查 <游戏>\BepInEx\LogOutput.log 与遥测/obs：
   - room.fixed == true
   - room.escape_count == 0
   - obs 各字段有限（无 NaN/Inf）
   - 无 fixed_arena_fallback / base_not_seeded / EnsureFixedArena FAILED
4. 通过后才允许进入阶段 3：从零 100k（可用 Ctrl+Alt+T 或 §11 命令）+ 20 局正式 eval
```

**判定**：字段齐全且正确才把阶段 2 标 ✅；缺失/NaN/走 fallback 即停，回退到 `8898197B…`（备份在 `artifacts\deploy_backup\20261217_120818\`）并排查。**已于 12:19 全项通过并标 ✅，进入阶段 3 前无需重做。**

## 22. ADR-053 翻滚禁用 A/B（阶段 0 ✅ / 阶段 A ❌ 未过门槛，2026-12-17）

> **单变量诊断**：只屏蔽送达 C# 的 roll，reward / obs / DLL / 动作空间 `[9,2]` / 旧 ckpt 全不变。跑的是**旧策略在禁翻滚条件下的表现**，不是新模型，禁止把它写成 Demo A 通过。
> **已跑结果**：smp 19.50→16.11s（-17.4%）、det 13.72→13.98s、ratio 0.7035→0.8678（因 smp 变差）、requested roll 79.3%、冻结帧 43.8%；未过预注册门槛，**不触发 move-only 重训**。证据 `artifacts/ppo_retrain/roll_ablation/s3_eval_no_roll_acceptance.json`。

**前置（复现用）**：游戏已在 canonical 固定房（F4）、8765 空闲（无其它训练/eval 客户端）、PID 3900 或重开后的新进程处于可运行状态。阶段 0 离线证据 `artifacts/roll_ablation_smoke.json` 13/13。

```bash
# 20 局 = 10 det + 10 smp；输出到独立新根，绝不覆盖原 100352 证据
set -o pipefail
mkdir -p artifacts/ppo_retrain/roll_ablation
./.venv/Scripts/python.exe ./scripts/eval_ppo.py \
  --ckpt ./artifacts/ppo_retrain/ckpt_100352.zip \
  --episodes 20 --no-roll --record --device cuda \
  2>&1 | tee artifacts/ppo_retrain/roll_ablation/eval_20ep_no_roll.log
echo "EVAL_EXIT=$?"
```

**产物**：`artifacts/ppo_retrain/roll_ablation/s3_eval_no_roll_ckpt_100352_<stamp>.json` + `sessions/`。检查字段：`roll_disabled=true`、`effective_roll_count=0`、`requested_roll_count>0`（说明策略确实想翻滚但被屏蔽）、`escape_source=additive`、`room_escape_count=0`、0 重连/0 NaN。与基线 `artifacts/ppo_retrain/s3_eval_20ep_100352.json` 对比 smp/det 存活、det/smp 比、回放冻结帧；按 ADR-053 阶段 B 决策门决定是否 move-only 重训或改 reward，**不在本步改 reward**。

## 23. ADR-055 真禁翻滚 `[9,1]` 从零训 1000 局（阶段 0 ✅ / 阶段 1 实机）

> **单变量**：策略动作空间从 `[9,2]` 结构性地改为 `[9,1]`（roll 维度 nvec=1，策略无法表示翻滚），不是 ADR-053 的“可达但屏蔽”。reward / obs / C# / DLL / 固定房 / 判据全不变。ADR-054 带翻滚续训已被用户叫停作废，不得续跑。

**前置**：游戏在 canonical 固定房（F4、`fixed=True escape_count=0`、无 fallback）、8765 空闲（无其它训练/eval 客户端）、PID 3900 或重开新进程可运行；阶段 0 离线证据 `artifacts/move_only_smoke.json` 11/11 + unittest 18/18。**训练期间保持游戏运行，不要开第二个客户端。禁止强杀游戏。**

```bash
# 1000 局，每 100 局 checkpoint + 5 det+5 smp 快评；从零、无 --resume
# 新根 artifacts/ppo_no_roll_1000ep/，绝不覆盖 100k / roll-ablation 证据
set -o pipefail
mkdir -p artifacts/ppo_no_roll_1000ep
./.venv/Scripts/python.exe ./scripts/train_ppo.py \
  --episodes 1000 --episodes-per-chunk 100 --move-only \
  --chunk-size 50000 --seed 20261108 --timescale 2 --record \
  --out ./artifacts/ppo_no_roll_1000ep --device cuda \
  2>&1 | tee artifacts/ppo_no_roll_1000ep/train_1000ep.log
echo "TRAIN_EXIT=$?"
```

**启动核对**：日志首行须含 `episode_mode=True target_episodes=1000 move_only=True`；每块打印 `learn(...) episodes N->M reset_num_timesteps=False`。

**产物**：`ckpt_<step>.zip`（每 100 局）、`eval_history.json`（含 `move_only=true / episode_mode=true / episodes_done=N`）、`s3b_train_summary.json`（含 `episodes_done=1000 / move_only=true / pass`）、`tb/`、`sessions/`。检查 `pass=true`、`episodes_done=1000`、0 重连/0 NaN、`effective_roll_count=0`、`escape=0`、日志 paused/ts/decision_clock 正常。

**收尾——20 局正式 eval**（训练完成后，同一游戏环境）：

```bash
set -o pipefail
./.venv/Scripts/python.exe ./scripts/eval_ppo.py \
  --ckpt ./artifacts/ppo_no_roll_1000ep/ckpt_<final>.zip \
  --episodes 20 --move-only --record --device cuda \
  2>&1 | tee artifacts/ppo_no_roll_1000ep/eval_20ep.log
echo "EVAL_EXIT=$?"
```

默认写 `artifacts/ppo_no_roll_1000ep/s3_eval_move_only_<ckpt>_<stamp>.json`（与 `[9,2]` 证据隔离）。判据：`frozen_split=20`、`escape_source=additive`、`room_escape_count=0`、`all_episodes_fixed=true`、0 重连/0 NaN、`effective_roll_count=0`；如实报 `s3c_pass`（smp>=45 / det>=30 / ratio>=0.75）。EVAL_EXIT=1 为“未达标”正常信号，不是崩溃。若未达标写失败结论、保留证据，不改写历史数字。

**中断协议**：用户关游戏或 TCP 断连 → `ckpt_interrupt.zip` 保留、标 INTERRUPTED、归档日志到新根 `interrupted_<stamp>/`，不覆盖已写 JSON；重开确认固定房后从中断 ckpt 另起一轮（动作空间已是 `[9,1]`，可 `--resume`），不 overwrite 旧证据。

## 24. ADR-057 反蹲坑 reward + 从零重训 1000 局（阶段 0 ✅ / 阶段 1 实机）

> **单变量**：只改 reward 公式 `effective_dt = dt × min(1,(位移/0.20)²)`；动作空间 `[9,1]`（真禁翻滚）、obs/C#/DLL/判据全不变。ADR-055 772 局的左下角 (1,2) 无伤刷 dt（角落 reward＝其它 7.5×）已被 ADR-056 诊断为 reward hacking，本轮消除该最优解。

**前置**：游戏在 canonical 固定房（F4、日志 `fixed=True escape_count=0 fallback=none`、3 敌）、无其它训练/eval 客户端占 8765；阶段 0 证据 `artifacts/anti_camp_smoke.json` 19/19 + unittest 18/18。**训练期间保持游戏运行、不开第二客户端、禁止强杀游戏。**

```bash
set -o pipefail
mkdir -p artifacts/ppo_no_roll_1000ep_anticamp
./.venv/Scripts/python.exe ./scripts/train_ppo.py \
  --episodes 1000 --episodes-per-chunk 100 --move-only \
  --chunk-size 50000 --seed 20261108 --timescale 2 --record \
  --out ./artifacts/ppo_no_roll_1000ep_anticamp --device cuda \
  2>&1 | tee artifacts/ppo_no_roll_1000ep_anticamp/train_1000ep.log
echo "TRAIN_EXIT=$?"
```

**启动核对**：日志首行含 `episode_mode=True target_episodes=1000 move_only=True`；每块打印 `learn(...) episodes N->M`。回放/telemetry 的 info 会带 `displacement / move_factor / reward_effective_dt`。

**反蹲坑验收（训练中抽查 + 收尾）**：从 `artifacts/ppo_no_roll_1000ep_anticamp/sessions/` 的 JSONL 统计——左下角 (room-local (1,2)) 的 `reward_effective_dt` 均值应显著塌缩（目标角落/其它位置 reward 比 <1.5，原 7.5），角落冻结帧占比应下降；`move_factor` 在角落 ≈0.096、正常走位=1。

**收尾——20 局正式 eval**：

```bash
set -o pipefail
./.venv/Scripts/python.exe ./scripts/eval_ppo.py \
  --ckpt ./artifacts/ppo_no_roll_1000ep_anticamp/ckpt_<final>.zip \
  --episodes 20 --move-only --record --device cuda \
  2>&1 | tee artifacts/ppo_no_roll_1000ep_anticamp/eval_20ep.log
echo "EVAL_EXIT=$?"
```

判据同 §23：`frozen_split=20`、`escape=0+additive`、0 重连/0 NaN、`effective_roll_count=0`；如实报 s3c_pass（smp≥45 / det≥30 / ratio≥0.75）。EVAL_EXIT=1 为未达标正常信号。未达标写失败结论、保留证据、不改写历史数字。

**中断协议**：同 §23——`ckpt_interrupt.zip` 保留、归档日志，重开确认固定房后从中断 ckpt 续跑（`[9,1]` 可 resume），不覆盖旧证据。

**ADR-057 实测记录（2026-12-17）**：1000 局训练 `pass=true`（VGbJ7i，2h53m，最终 `ckpt_204801.zip`）；反蹲坑生效——角落停留 14.8%→~1%、角落冻结帧 72%→2.5%、全局 move_factor 中位 1.0（刷 dt 的 reward hacking 消除）。20 局正式 eval 环境判据全过、性能未过（smp=19.66<45 / det=17.87<30 / death_rate=1.0 / s3c_pass=false），真实能力缺口，证据 `artifacts/ppo_no_roll_1000ep_anticamp/adr057_acceptance.json`。**注意**：`--move-only` 未传 `--out` 时默认输出已改为从 ckpt 父目录推导（曾硬编码旧根 `ppo_no_roll_1000ep` 导致首版 eval 写错目录，已修 `994f6a0`）；建议显式传 `--out` 到目标根更稳妥。

## 25. ADR-058 窗口净位移反踱步 + 从零重训 1000 局（阶段 0 ✅ / 阶段 1 100 局后停训，见 §26）

> **单变量**：reward 折算从「单步位移」改为「8 步窗口净位移」`move_factor=clamp((net8/1.0)²,0.15,1.0)`；动作空间 `[9,1]`（真禁翻滚）、obs/C#/DLL/判据全不变。ADR-057 消除了静止蹲坑，但策略升级为「安全区内往复蹭位移」（路径效率 0.004、75% 步满额 dt），本轮堵该漏洞。

**前置**：游戏在 canonical 固定房（F4、日志 `fixed=True escape_count=0 fallback=none`、3 敌）、无其它训练/eval 客户端占 8765；阶段 0 证据 `artifacts/antipace_smoke.json` 20/20 + unittest 18/18。**训练期间保持游戏运行、不开第二客户端、禁止强杀游戏。**

```bash
set -o pipefail
mkdir -p artifacts/ppo_no_roll_1000ep_antipace
./.venv/Scripts/python.exe ./scripts/train_ppo.py \
  --episodes 1000 --episodes-per-chunk 100 --move-only \
  --chunk-size 50000 --seed 20261108 --timescale 2 --record \
  --out ./artifacts/ppo_no_roll_1000ep_antipace --device cuda \
  2>&1 | tee artifacts/ppo_no_roll_1000ep_antipace/train_1000ep.log
echo "TRAIN_EXIT=$?"
```

**启动核对**：日志首行含 `episode_mode=True target_episodes=1000 move_only=True`。回放 info 带 `net_disp_8/window_factor`（首 7 步 net=-1 哨兵、factor=1；第 8 步起算窗口）。

**反踱步验收（训练中抽查 + 收尾）**：从 sessions JSONL 统计——`window_factor` 满额占比应下降；用 `net_disp_8` 判踱步（<0.5）对比其 `window_factor`（应≈0.15）与真移动（≥1.0 应满额）；路径效率（净位移/总路程）应显著高于 ADR-057 基线 0.004、方向反转率下降、格重访率下降。

**收尾——20 局正式 eval**：

```bash
set -o pipefail
./.venv/Scripts/python.exe ./scripts/eval_ppo.py \
  --ckpt ./artifacts/ppo_no_roll_1000ep_antipace/ckpt_<final>.zip \
  --episodes 20 --move-only --record --device cuda \
  --out ./artifacts/ppo_no_roll_1000ep_antipace/s3_eval_move_only_final.json \
  2>&1 | tee artifacts/ppo_no_roll_1000ep_antipace/eval_20ep.log
echo "EVAL_EXIT=$?"
```

**显式传 `--out`**（ADR-057 曾因默认路径硬编码写错目录，虽已修为跟随 ckpt 父目录，显式传更稳）。判据同 §24：`frozen_split=20`、`escape=0+additive`、0 重连/0 NaN、`effective_roll_count=0`；如实报 s3c_pass（smp≥45/det≥30/ratio≥0.75）。EVAL_EXIT=1 为未达标正常信号。

**中断协议**：同 §24——`ckpt_interrupt.zip` 保留、归档日志，重开确认固定房后从中断 ckpt 续跑（`[9,1]` 可 resume），不覆盖旧证据。

**实测记录**：task `SySixd` 跑到 `episodes_done=100/1000` 后，因用户新观察「换向几步就挨打」经用户批准停止；checkpoint/eval/log/sessions 全保留，不判通过。诊断与后续见 §26。

## 26. ADR-059 方向一致性因子 + 从零重训 1000 局（阶段 0 ✅ / 阶段 1 训练 ✅ + 性能 ❌）

> **单变量增量**：在 ADR-058 `window_factor` 上乘 8 步方向一致性因子 `coh_factor=clamp((coherence_8/0.6)²,0.25,1.0)`，最终 `factor=max(0.15, window_factor*coh_factor)`。只堵「一直换向但仍有净位移」的漏网口；`coherence_8=|Σunit(disp)|/8`，零位移步按零方向计入，推墙仍低因子。obs/动作空间 `[9,1]`/C#/DLL/60s/判据全不变。

**前置**：游戏 canonical 固定房（F4、`fixed=True escape_count=0 fallback=none`、3 敌）、8765 空闲；离线证据 `artifacts/coherence_smoke.json` 25/25 + unittest 18/18 + 8 smoke 全绿。训练期间保持游戏运行、不开第二客户端、禁止强杀游戏。

**离线验收命令**：

```bash
./.venv/Scripts/python.exe ./scripts/coherence_smoke.py
./.venv/Scripts/python.exe -m unittest discover -s tests -v
```

**训练命令（新根，不覆盖 ADR-057/058）**：

```bash
set -o pipefail
mkdir -p artifacts/ppo_no_roll_1000ep_coherence
./.venv/Scripts/python.exe ./scripts/train_ppo.py \
  --episodes 1000 --episodes-per-chunk 100 --move-only \
  --chunk-size 50000 --seed 20261108 --timescale 2 --record \
  --out ./artifacts/ppo_no_roll_1000ep_coherence --device cuda \
  2>&1 | tee artifacts/ppo_no_roll_1000ep_coherence/train_1000ep.log
echo "TRAIN_EXIT=$?"
```

**启动核对**：日志首行 `episode_mode=True target_episodes=1000 move_only=True`；回放 info 首 7 步 `coherence_8=-1 / coherence_factor=1`，第 8 步起 additive 有值。

**训练中抽查**：`scripts/direction_change_diagnosis.py --root adr059 artifacts/ppo_no_roll_1000ep_coherence/sessions/<new>`；看低一致性桶（<0.3）和中桶（0.3–0.6）的 `window_factor*coh_factor` 明显低于 ADR-058，而高桶（≥0.6）仍有满额/接近满额因子；动作 run 长度中位数应从 1 步上升，换向风险下降。

**收尾——20 局正式 eval**：

```bash
set -o pipefail
./.venv/Scripts/python.exe ./scripts/eval_ppo.py \
  --ckpt ./artifacts/ppo_no_roll_1000ep_coherence/ckpt_<final>.zip \
  --episodes 20 --move-only --record --device cuda \
  --out ./artifacts/ppo_no_roll_1000ep_coherence/s3_eval_final_20ep.json \
  --record-root ./artifacts/ppo_no_roll_1000ep_coherence/sessions/eval_final_20ep \
  2>&1 | tee artifacts/ppo_no_roll_1000ep_coherence/eval_final_20ep.log
echo "EVAL_EXIT=$?"
```

**判据**：同 §24/§25，如实报 `s3c_pass`（smp≥45/det≥30/ratio≥0.75 + escape=0+additive + 0 重连/NaN + roll 0）。不达标保留证据、不改写历史。

**中断协议**：同 §25——`ckpt_interrupt.zip` 保留、归档日志，重开确认固定房后从中断 ckpt 续跑（`[9,1]` 可 resume），不覆盖旧证据。

**实测结果（2026-12-17）**：`EsWdca` exit=0、1000/1000 局、end_step=214760、0 重连/0 NaN/0 roll/0 escape；正式 eval `s3_eval_final_20ep.json` exit=1（正常未达标信号），`det=21.805s`、`smp=21.106s`、`death_rate=0.95`、`s3c_pass=false`。一致性因子生效（低/中桶 `coherence_factor≈0.26/0.45`）但训练后期行为未收敛（一致性 0.405→0.382、反转率 0.197→0.348）。正式 eval 中确定性模式 run 中位 12 步却 56.5% 近零位移，采样模式 run 中位 1 步却 16.1% 近零位移——长 run 不等于有效直线移动。完整证据 `artifacts/ppo_no_roll_1000ep_coherence/adr059_acceptance.json` + `artifacts/adr059_direction_diagnosis.json`。按协议不再擅自改 reward，下一步需新 ADR 获批。

## 27. 死亡逐帧只读诊断（ADR-059 后，用户选择先诊断）

```bash
./.venv/Scripts/python.exe ./scripts/death_frame_diagnosis.py \
  --eval-json artifacts/ppo_no_roll_1000ep_coherence/s3_eval_final_20ep.json \
  --replay-root artifacts/ppo_no_roll_1000ep_coherence/sessions/eval_final_20ep/20261217_232545_634977 \
  --out artifacts/death_frame_diagnosis.json
```

只读 JSONL；不连 TCP、不控制游戏、不改 reward。HP 相邻帧下降 ≥0.25 记为命中；死亡重置行剔除，死亡状态取重置前最后一行；弹幕/敌人来源为距离启发式（≤0.55/≤0.85），最后一击的弹幕已移除，不能当作引擎事件真值。

**实测结果（2026-12-17）**：19/20 死，94 次命中中弹幕接触 60 / 敌人本体 4 / 未知 30。更上游的失败是右墙卡死：死亡局 57.4% 步在 local x>18 的右墙带，80/94 命中（85.1%）发生于此，贴墙命中率 2.95% vs 非贴墙 0.70%（4.24×），16/19 死亡精确停在 x=18.563；49 次入墙全部继续深入、仅 2.04% 同时挨打（非击退）。贴墙时动作 3（≈向右）1971/3442 步、位移≈0，`reward_effective_dt=0.0253` vs 非贴墙 0.0559。摘要 `artifacts/adr059_death_diagnosis_summary.json`。下一步写 ADR-060 决定干预点（墙边脱离/动作语义/obs 表达），不在本轮改 reward 或重训。

## 28. ADR-060 墙边脱离 / 动作语义 / obs 表达（已批准 Stage 0/1；Stage 2/3 未授权）

**当前状态：Stage 0 ✅ / Stage 1 ❌ 已执行但未过门（2026-12-18），Stage 2 / Stage 3 未授权。** 详见 `DECISIONS.md` ADR-060。用户硬约束：不再直接调 reward 权重或 `ent_coef` 重跑 1000 局；不能用 quick eval `det=35.16s` 或单局 60s 判断 DET 恢复；Stage 1 只是动作语义诊断，不外推到 obs 方案。

推荐顺序（Stage 0/1 已执行；Stage 2/3 未授权，需另行批准）：
1. **阶段 0 离线**：`positive_pinned = local x>18.0` 与 `near_wall = wall_dist<=标定阈值` 分开报告召回/误报及边界不一致样本（pinned 召回≥95%、误报≤5%，不调宽换召回）；实现默认关闭的 `WallEscapeActionWrapper`，顺序 `DemoA → WallEscape → Telemetry`，`pushing_wall` 基于实际执行动作，B1 安全方向只读墙/房间几何、不读子弹；不连 TCP、不训练。
2. **阶段 1 A/B（仅动作语义诊断）**：在当前 `ckpt_214760.zip` 上跑 20 局冻结 eval，wrapper on vs 基线；预注册门槛：`det_median` 相对 17.455s 提升≥30%、右墙带步占比降到 <20%、贴墙命中减半、smp 退化≤10%；同时记录 `det_move_entropy/det_single_action_ratio/det_action_change_count/det_pinned_fraction/det_wall_hits`。**不能用 on 结果推断 Stage 2 的 off 结果**；不过则不进入重训。
3. **阶段 2 结构重训（需另行批准）**：新增固定 `wall=Box(0,1,shape=(3,))` obs 分支（Python 从 raw `room.walls` + `player` 推导，C# / DLL 不动，`EtgFeaturesExtractor` 同步），旧 ckpt 不兼容，新根 `artifacts/ppo_no_roll_1000ep_wallobs/` 从零 1000 局 move-only；reward / ent_coef 冻结为 ADR-059 现值。
4. **阶段 3 checkpoint 选择**：候选列表用实际 `ckpt_<step>.zip` 对齐 `eval_history.json`；每个候选跑 20 局确定性冻结 eval + 10 局采样护栏，按 `det_median` 排序、`det_mean` 次之；选择集与验证集 holdout 分离（或声明复用偏差）；最终验收仍走 20 局 10det+10smp，如实报 `s3c_pass`。

**Stage 0 实测（2026-12-18）**：阈值 `near_wall = wall_dist<=0.75m`；ADR-059 正式 eval 回放 5537 步中 pinned 3443、near 3512，pinned 召回 100% / 非 pinned 误报 3.3% / near_wall 精确率 98.04%；边界不一致只在 x=17.75–17.94。`artifacts/wall_escape_smoke.json` 29/29，既有 smoke + unittest 全绿；无 TCP / 无训练 / 旧证据哈希不变。

**Stage 1 命令（已执行）**：
```bash
./.venv/Scripts/python.exe ./scripts/eval_ppo.py \
  --ckpt ./artifacts/ppo_no_roll_1000ep_coherence/ckpt_214760.zip \
  --move-only --wall-escape --episodes 20 \
  --out ./artifacts/adr060_wall_escape/s3_eval_wall_escape_20ep.json \
  --record --record-root ./artifacts/adr060_wall_escape/sessions/eval_wall_escape_20ep \
  --device cuda
```
与基线 `artifacts/ppo_no_roll_1000ep_coherence/s3_eval_final_20ep.json` 同口径对比；必须额外从回放计算 pinned 占比、贴墙命中与 DET 坍缩指标。

**Stage 1 实测（2026-12-18，❌ 未过门）**：`s3_eval_wall_escape_20ep.json` exit=1、frozen_split=20、escape=0+additive、0 重连/NaN/roll。det pinned 67.01%→32.67%，贴墙命中 42→21（-50%），wrapper 改写 det 729 / smp 236 步；但 det_median 仅 17.455→17.515s（+0.34%），smp 21.106→18.577s（-11.98%），总命中未降且非墙带命中 det 5→28 / smp 9→28。DET 熵 0.9783→1.172、单动作比 0.6449→0.5209、方向变化 8.9→40.8。预注册门 2/4（仅贴墙命中减半过），整体失败；证据 `artifacts/adr060_wall_escape/adr060_stage1_ab_diagnosis.json`。**Stage 2/3 未授权，不加 reward 权重、不重训。**

**伤害搬场诊断 + ADR-061 草案（2026-12-18）**：`damage_relocation_diagnosis.json` 显示非 pinned 命中 det 5→28 / smp 9→28，47/56 在 local x≥12，改写步后 3 步命中 80/952=8.4%（全程 2.0%，4.24×），命中前弹幕≈0.8m。纯几何脱离不够；ADR-061 草案建议先做威胁感知 wrapper 20 局 A/B 过门，再考虑 `wall+threat` obs 从零重训，reward/ent_coef 不动。

**ADR-061 Stage A 实测（2026-12-18）**：`--threat-aware` 默认关闭；965 改写步中方向改变 17.82%、平均弹幕风险 0.1437→0.1060（-26.29%）、严格更低风险 16.89%、选入墙格 0；`artifacts/threat_aware_smoke.json` 21/21 + 全量回归绿，无 TCP/训练。

**Stage B 命令（首次已执行，重跑见 §29）**：
```bash
./.venv/Scripts/python.exe ./scripts/eval_ppo.py \
  --ckpt ./artifacts/ppo_no_roll_1000ep_coherence/ckpt_214760.zip \
  --move-only --wall-escape --threat-aware --episodes 20 \
  --out ./artifacts/adr061_threat_aware/s3_eval_threat_aware_20ep.json \
  --record --record-root ./artifacts/adr061_threat_aware/sessions/eval_threat_aware_20ep \
  --device cuda
```
门槛：相对 ADR-059 基线与 ADR-060 几何版，**总命中下降**且 `det_median` 提升；不能只看 pinned/贴墙命中。

**Stage B 首次尝试（2026-12-18）INTERRUPTED**：exit=1，reset 时 `TCP observation failed: timed out`；未写 eval JSON/回放。PID 3900 可连接，发出 `reset=1 seq=1` 后 3s 无 obs/ack，日志只有 connected/disconnected；属于游戏侧未响应，非策略结果。证据 `artifacts/adr061_threat_aware/stage_b_interrupted.json`。待用户确认游戏可交互后从零重跑，不重试循环、不改 reward/训练。

**禁止**：墙边停留终止/强惩罚进 reward 或 termination（只做 additive 诊断）、覆盖旧证据、用末次 ckpt 或单次 quick eval 宣称 DET 恢复。

## 29. ADR-061 Stage B 重跑与 raw obs 形状失效（2026-12-18）

**Stage B 重跑命令（已执行，勿在未批准修复前重复跑）**：
```bash
cd D:/AI_dungen && set -o pipefail && \
./.venv/Scripts/python.exe ./scripts/eval_ppo.py \
  --ckpt ./artifacts/ppo_no_roll_1000ep_coherence/ckpt_214760.zip \
  --move-only --wall-escape --threat-aware --episodes 20 \
  --out ./artifacts/adr061_threat_aware/s3_eval_threat_aware_20ep.json \
  --record --record-root ./artifacts/adr061_threat_aware/sessions/eval_threat_aware_20ep \
  --device cuda 2>&1 | tee ./artifacts/adr061_threat_aware/eval_threat_aware_20ep_rerun.log; \
echo "EVAL_EXIT=$?"
```
`EVAL_EXIT=1` 是通用 S3-C 性能门未过的正常信号；eval 写出 20 局 JSON + `20261218_080903_456164/` 回放，首次 INTERRUPTED 证据保留。

**只读诊断命令**：
```bash
./.venv/Scripts/python.exe ./scripts/wall_escape_ab_diagnosis.py \
  --baseline-json ./artifacts/ppo_no_roll_1000ep_coherence/s3_eval_final_20ep.json \
  --baseline-replays ./artifacts/ppo_no_roll_1000ep_coherence/sessions/eval_final_20ep/20261217_232545_634977 \
  --treatment-json ./artifacts/adr061_threat_aware/s3_eval_threat_aware_20ep.json \
  --treatment-replays ./artifacts/adr061_threat_aware/sessions/eval_threat_aware_20ep/20261218_080903_456164 \
  --out ./artifacts/adr061_threat_aware/adr061_stage_b_ab_diagnosis.json

./.venv/Scripts/python.exe ./scripts/damage_relocation_diagnosis.py \
  --baseline-json ./artifacts/adr060_wall_escape/s3_eval_wall_escape_20ep.json \
  --baseline-replays ./artifacts/adr060_wall_escape/sessions/eval_wall_escape_20ep/20261218_074714_193424 \
  --treatment-json ./artifacts/adr061_threat_aware/s3_eval_threat_aware_20ep.json \
  --treatment-replays ./artifacts/adr061_threat_aware/sessions/eval_threat_aware_20ep/20261218_080903_456164 \
  --baseline-label adr060_geometry_on --treatment-label adr061_threat_aware_on \
  --stage "ADR-061 stage B damage relocation vs geometry" \
  --out ./artifacts/adr061_threat_aware/adr061_stage_b_damage_vs_geometry.json

./.venv/Scripts/python.exe ./scripts/threat_aware_stage_b_diagnosis.py \
  --eval-json ./artifacts/adr061_threat_aware/s3_eval_threat_aware_20ep.json \
  --replays ./artifacts/adr061_threat_aware/sessions/eval_threat_aware_20ep/20261218_080903_456164 \
  --out ./artifacts/adr061_threat_aware/adr061_stage_b_threat_diagnosis.json
```

**实测**：20 局 frozen split / all_fixed / escape=0 / 0 重连 / 0 NaN。`det_median=17.535s`（基线 17.455s，+0.46%；几何版 17.515s，+0.11%）、`det_mean=17.3148s`、`smp_mean=19.5526s`、`death_rate=1.0`、`det_max=19.432s`、`det_move_entropy=1.1698`。同口径回放：det pinned 67.01%→35.83%、贴墙命中 42→13；总命中 97→99（det 47→49、smp 50→50）；几何→威胁非 pinned 命中 56→71，改写后 3 步命中率 8.40%→8.33%。门槛（总命中下降 + `det_median` 实质提升）失败。

**关键失效**：Stage B 5014 步中 `threat_aware_enabled_steps=5014`、`wall_escape_applied_steps=1016`，但 `steps_with_bullets_near=0` / `steps_with_nearest_bullet=0`。原因：实机 raw obs 是 `projectiles={"items":[...]}` 且敌人在 `room.enemies`，而 `_point_threat()` 遍历顶层 list；`scripts/threat_aware_stage_b_diagnosis.py` 的 `raw_shape_probe` 把 1015 行原本有弹幕风险的扁平行按 raw 形状重包后全部归零。Stage B **INVALID / INCONCLUSIVE**，不能当作威胁策略失败证据，也不进入 Stage C。

**后续**：ADR-062 已批准并完成 Stage 0 / A′ / B′；B′ 未过结果门，Stage C 未批准。修复与复验见 §30；门槛不变，不调 reward / `ent_coef`，不重训，不覆盖旧证据。

## 30. ADR-062 raw obs 形状修复与 B′ 复验（2026-12-18，用户已批准）

**阶段 0 命令**：
```bash
./.venv/Scripts/python.exe ./scripts/threat_aware_smoke.py \
  --out ./artifacts/adr062_threat_fix/threat_aware_smoke.json
./.venv/Scripts/python.exe -m unittest discover -s tests -v
```
`_point_threat()` 新增 `_projectile_items()` / `_enemy_items()`：弹幕接受 list 与 `{"items":[...]}`，敌人优先 `room.enemies` 兼容顶层 `enemies`。smoke 24/24（3 条新增 live-shape 断言），unittest 18/18，旧证据 SHA256 不变，无 TCP/训练。

**阶段 A′ 命令**：
```bash
./.venv/Scripts/python.exe ./scripts/adr062_live_shape_calibration.py
```
把 ADR-060 回放按 live raw 形状重包后重算；965 改写步，方向改变 17.82%、弹幕风险 0.1437→0.1060（-26.29%）、严格更低 16.89%、选入墙格 0，与扁平行 100% 一致。证据 `artifacts/adr062_threat_fix/adr062_stage_a_prime.json`。

**阶段 B′ 命令**：
```bash
mkdir -p D:/AI_dungen/artifacts/adr062_threat_fix/sessions/eval_20ep
cd D:/AI_dungen && set -o pipefail && \
./.venv/Scripts/python.exe ./scripts/eval_ppo.py \
  --ckpt ./artifacts/ppo_no_roll_1000ep_coherence/ckpt_214760.zip \
  --move-only --wall-escape --threat-aware --episodes 20 \
  --out ./artifacts/adr062_threat_fix/s3_eval_20ep.json \
  --record --record-root ./artifacts/adr062_threat_fix/sessions/eval_20ep \
  --device cuda 2>&1 | tee ./artifacts/adr062_threat_fix/eval_20ep.log; echo "EVAL_EXIT=$?"
```
B′ 诊断脚本同 §29，只把输出根换到 `artifacts/adr062_threat_fix/`：
- `wall_escape_ab_diagnosis.py` → `adr062_stage_b_prime_ab_diagnosis.json`
- `damage_relocation_diagnosis.py` → `adr062_stage_b_prime_damage_vs_geometry.json`
- `threat_aware_stage_b_diagnosis.py` → `adr062_stage_b_prime_threat_diagnosis.json`
- `adr062_stage_b_gate.py` → `adr062_stage_b_prime_verdict.json`

**实测**：20 局 frozen/all_fixed/escape=0/0 重连/0 NaN/0 roll，`death_rate=1.0`。`det_median=20.2065s`（基线 +15.76% / 几何版 +15.37%）、`det_mean=20.4557s`、`smp_mean=20.5392s`、`det_max=24.723s`、`det_move_entropy=1.1479`、`det_smp_ratio=0.9959`。威胁语义生效：`steps_with_bullets_near=540`、`steps_with_nearest_bullet=1097`、`raw_shape_rows_lost=0/1187`。总命中 97→99；几何→B′ 非 pinned 命中 56→54、改写后 3 步命中率 8.40%→6.63%。显式 verdict：`threat_semantics_active ✅`、`total_hits_down ❌`、`det_median_gain_ge_30pct ❌`，`pass=false`。**部分改善但未过门；不进 Stage C，不改 reward / `ent_coef`，不覆盖旧证据。**

## 31. ADR-064 human demo 阶段 0（2026-12-18，✅ 离线 / ❌ 实机 INVALID）

**人工决策**：仅 move-only `[move, 0]` / 5 局达标制（≥3 局 60s 无 escape、≤2 失败；ADR-066 修正）/ 本轮只做 teleop 记录器 / 跳过绕圈 bot。详见 `DECISIONS.md` ADR-064、ADR-066 与 `docs/20-tasks/S3-human-demo.md`。

**离线验收命令**：
```bash
./.venv/Scripts/python.exe ./scripts/human_demo_smoke.py
./.venv/Scripts/python.exe -m unittest discover -s tests -v
```

**⚠️ 实机采集命令已停用（不要用）**：下方命令会拉起独立 pygame 窗口抢焦点，实机已证实不可用；保留仅为记录历史。
```bash
./.venv/Scripts/python.exe ./scripts/record_human_demo.py \
  --episodes 5 --hz 15 \
  --out-root ./artifacts/adr064_human_demo/sessions \
  --summary ./artifacts/adr064_human_demo/human_demo_summary.json
```
键位：`Enter` 开始/下一局；`WASD`/方向键移动（含对角），无 roll；`Space` 主动放弃并标记 failure；`Esc` 标记 interrupted 并停止。判定：`episodes==5 && failures>=2 && successes>=3 && no_interrupted && no_invalid_arena` 才过门，才允许讨论 BC；不训练、不改 reward / `ent_coef`，不覆盖旧证据。

**离线实测（2026-12-18）**：`scripts/human_demo_smoke.py` **9/9 pass** → `artifacts/adr064_human_demo/stage0_smoke.json`（键位 13 项、9/9 `[move,0,0,0,0,0]`、gate 正反例、四类 outcome、JSONL schema、旧证据 SHA256 不变）；`unittest` **18/18**；无 TCP / 无游戏控制 / 无训练。

**实机实测（2026-12-18，❌ INVALID / FAILED）**：
- `n67gee`（2m11s）：窗口开启但用户停留在游戏窗口，`Enter` 未到达 pygame 窗口，`episodes=[]`、`gate.pass=false`。
- `OcyWbk`（3m47s，用户报告焦点冲突后中止）：落 `sessions/20261218_093446_283462/` 两局，`episode_0001.jsonl` 75 行 / `episode_0002.jsonl` 78 行，**动作全部 `[0,0]`**、`nonzero_action_steps=0`、`demo_move` 全 0；玩家 `x` 仅 3 个值、HP 3.0→0.5。
- 根因：`Plugin.cs:1606-1610 ApplyTcpAction` 每 tick `usingForcedInput=true; forcedInput=Dir8(action.Move)`，`[0,0]` 把真人 WASD 覆盖清零；pygame 与游戏窗口**焦点互斥**（`FocusPausePatch` 仅 `TrainingEnabled` 时生效）；日志刷屏 `[pix:tick] fade=0.000 sat=0.000 paused=True ... overridePause=True`（ADR-031 黑屏态），并有 `fade=0.000 sat=1.000 paused=False`（世界黑但游戏在跑）。
- 判定：离线 9/9 只覆盖纯逻辑，未覆盖实机输入/焦点语义；两局数据**作废，不得作为 BC 数据**。证据 `artifacts/adr064_human_demo/stage0_live_invalid_diagnosis.json`。
- **后续**：修复方向由 ADR-065（C# 侧采集真人输入）接手并已批准实施，见 §32；§31 上方命令永久停用，不要重跑。

---

## 32. ADR-065 C# 侧采集真人输入（2026-12-18，已批准；阶段 0 离线 ✅）

**方向**：用户在**游戏窗口**正常 WASD 手操、保持焦点与画面；插件通过 TCP `human=1` 协商进入只读 human 模式：**不注入 forcedInput**，每帧读 `BraveInput.GetInstanceForPlayer(player.PlayerIDX).ActiveActions.Move.Vector` 与 `DodgeRollAction.IsPressed`，在 15Hz obs 里追加 additive `"human":{"active":true,"move":Dir8,"x":..,"y":..,"roll":0|1}`；Python 只读观测记录器 `scripts/record_human_teleop.py`（无 pygame 窗口、自动逐局 reset）。详见 `DECISIONS.md` ADR-065「已拍板细节」。

**已拍板 4 项**：① 开关 = TCP `human=1` 协商（默认 0，训练/eval payload 不变）；② `TrainingEnabled` 保持 ON，但 human 模式 `ActiveTimescaleTarget=1x` 且 `TickFocusKeeper` 跳过（不抢焦点）；③ 连续向量原值随 obs 发布，Dir8 量化死区 **0.20**（边界含等号）；④ 探针复用 canonical 固定房 + 3 敌。

**部署（先关闭运行中的游戏，否则 DLL 被锁）**：
```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\build_deploy.ps1
# 或只构建不覆盖：-NoDeploy
```
**离线验收**：
```bash
./.venv/Scripts/python.exe ./scripts/adr065_human_teleop_smoke.py
./.venv/Scripts/python.exe -m unittest discover -s tests -v
```
**阶段 1 探针（1 局，部署 + 重启游戏进入固定房后）**：
```bash
./.venv/Scripts/python.exe ./scripts/record_human_teleop.py \
  --episodes 1 --hz 15 \
  --out-root ./artifacts/adr065_human_teleop/sessions \
  --summary ./artifacts/adr065_human_teleop/stage1_probe_summary.json
```
**阶段 2 正式 5 局**：
```bash
./.venv/Scripts/python.exe ./scripts/record_human_teleop.py \
  --episodes 5 --hz 15 \
  --out-root ./artifacts/adr065_human_teleop/sessions \
  --summary ./artifacts/adr065_human_teleop/human_teleop_summary.json
```
**操作**：运行命令后在**游戏窗口**里用 WASD/方向键移动；死亡或 60s 后脚本自动 `reset` 进入下一局（无需切窗口按键）。没有 roll 按键要求，若按了 roll 会记 `human_roll=1` 并使 gate 失败。**F9**（全局轮询、不抢焦点）= 主动放弃当前局，记 `aborted_failure`（failure）并自动进入下一局；gate 为成功 ≥3、失败 ≤2（ADR-066），F9 仅在需要失败样本或想提前收局时使用。

**验收**：阶段 0 离线 14/14（`artifacts/adr065_human_teleop/stage0_smoke.json`）；阶段 1 探针已 ✅（`stage1_probe_summary.json`：1 局 60.052s/859 步/nonzero=594/roll=0、`fade=1 paused=False focusField=True ts=1.00`）；阶段 2 正式 5 局（`human_teleop_summary.json`，`sessions/20261218_095755_602130/`）：5/5 成功 60s、`human_roll=0`、nonzero=2414、0 escape/0 NaN/0 重连；ADR-066 把 gate 修正为“成功≥3、失败≤2”后重评 **`pass=true`**（`artifacts/adr066_gate_fix/reevaluation.json`）。重跑须用新 `--summary`/`--out-root` 避免覆盖。

**禁止**：不覆盖 ADR-060~064 旧证据；不改 reward / `ent_coef` / 训练 obs 空间 / 动作空间 / 固定房 / 60s 截断 / S3 判据；不训练、不写 BC、不自动进入 Stage C。

---

## 33. ADR-067 BC 预热（2026-12-18，已批准，阶段 0 补采中）

**4 项人工选择**：先补采到 10 局 / obs 由回放重建（补齐 live 常量，一次对拍）/ LOO 10 折 + `EtgFeaturesExtractor(256)` + 9 类头 / BC 过门 `det_median ≥ 30s`（20 局 frozen det）。详见 `DECISIONS.md` ADR-067。

**补采命令（第 2 轮 5 局，不覆盖第一轮）**：
```bash
./.venv/Scripts/python.exe ./scripts/record_human_teleop.py \
  --episodes 5 --hz 15 \
  --out-root ./artifacts/adr065_human_teleop/sessions \
  --summary ./artifacts/adr065_human_teleop/human_teleop_summary_round2.json
```
**注意**：同上操作（游戏窗口 WASD；F9 放弃当前局；不要按 roll）；建议覆盖上下墙/中央走位。合计 10 局后再进入 BC 训练脚本。

**BC 离线 smoke + 训练**：
```bash
./.venv/Scripts/python.exe ./scripts/adr067_bc_smoke.py
./.venv/Scripts/python.exe ./scripts/bc_train.py --device auto
# ADR-068 重标 warmup idle 重训（新根，不覆盖 ADR-067）：
./.venv/Scripts/python.exe ./scripts/bc_train.py --relabel-warmup-idle \
  --out-dir ./artifacts/adr068_bc_relabel --device auto
```
输出：`artifacts/adr067_bc/stage0_smoke.json`、`bc_train_evidence.json`、`bc_policy.pt`。

**BC 20 局冻结评估**：
```bash
./.venv/Scripts/python.exe ./scripts/eval_bc.py \
  --ckpt ./artifacts/adr067_bc/bc_policy.pt --episodes 20 \
  --out ./artifacts/adr067_bc/bc_eval_20ep.json \
  --record --record-root ./artifacts/adr067_bc/sessions/eval_20ep --device cuda
```
**ADR-069 重训命令（15 局，prev-action + idle 0.3 + warmup 重标）**：
```bash
./.venv/Scripts/python.exe ./scripts/bc_train.py --relabel-warmup-idle \
  --prev-action-feature --idle-weight 0.3 \
  --out-dir ./artifacts/adr069_bc_improved --device auto
```
**补采（第 3 轮）：若担心没来得及切窗口，加 `--wait-for-input`（按下首个移动键才开始第 1 局）**：
```bash
./.venv/Scripts/python.exe ./scripts/record_human_teleop.py --episodes 5 --hz 15 \
  --wait-for-input --out-root ./artifacts/adr065_human_teleop/sessions \
  --summary ./artifacts/adr065_human_teleop/human_teleop_summary_round3c.json
```
过门：`bc_pass` = frozen_split + `det_median ≥ 30s` + additive escape=0 + all_fixed + 0 reconnect + 0 nonfinite。

---

## 34. ADR-070 DAgger 混合接管（2026-12-18，已批准，阶段 0 ✅，DLL 已部署）

**结构**：C# 混合模式 `human=1 & takeover=1`：BC 用 TCP 动作驱动角色；人类在游戏窗口按 WASD 时 `usingForcedInput=false` 原生接管（零帧延迟），松开后恢复 BC 最后一个动作。obs additive：`human.hybrid`、`human.takeover`；纯 human teleop（`human=1, takeover=0`）与训练/eval 不变。

**阶段 0 离线验收**：`./.venv/Scripts/python.exe ./scripts/adr070_dagger_smoke.py` → **12/12 pass**，`artifacts/adr070_dagger/stage0_smoke.json`；回归 `adr065` 16/16、`adr067` 13/13、`human_demo` 9/9、`threat_aware` 24/24、`wall_escape` 29/29、unittest 18/18。部署后 DLL SHA256 `171bb124e51738a964026259b54815fba3e429c1d6a7671fa1743e0dca987119`。

**第 1 轮 DAgger 采集（用户重启游戏进固定房后执行）**：
```bash
./.venv/Scripts/python.exe ./scripts/run_dagger.py \
  --ckpt ./artifacts/adr068_bc_relabel/bc_policy.pt \
  --episodes 6 \
  --out-root ./artifacts/adr070_dagger/sessions \
  --run-name round1 \
  --summary ./artifacts/adr070_dagger/summary_round1.json
```
**操作**：BC 自动驱动；你看到它要卡死/贴墙/冲向弹幕时按 WASD 接管纠正（按住 >0.1s 便于 15Hz 采样），松开交还 BC；不要按空格/翻滚键（`human_roll` 应保持 0）。每局死亡或 60s 自动下一局，共 6 局；Ctrl+C 提前结束也会写 summary。

**第 1 轮重训（新根，不覆盖 ADR-067/068/069）**：
```bash
./.venv/Scripts/python.exe ./scripts/bc_train.py --relabel-warmup-idle \
  --idle-weight 0.3 \
  --extra-dagger-root ./artifacts/adr070_dagger/sessions/round1 \
  --out-dir ./artifacts/adr070_dagger --device auto
```
（只取 `info.human_takeover==true` 的纠偏行，标签 = `human_move`；不加 prev-action 特征。）

**20 局冻结 eval（过门 `det_median ≥ 30s` + 环境完整性）**：
```bash
./.venv/Scripts/python.exe ./scripts/eval_bc.py \
  --ckpt ./artifacts/adr070_dagger/bc_policy.pt --episodes 20 \
  --out ./artifacts/adr070_dagger/bc_eval_20ep.json \
  --record --record-root ./artifacts/adr070_dagger/sessions/eval_20ep --device cuda
```
**禁止**：不改 reward / `ent_coef` / obs 空间 / 动作空间 / 固定房 / 60s 截断 / S3 判据；不覆盖旧证据；不写 PPO；不自动进入 Stage C。

---

## 35. ADR-071 规则/启发式 bot（2026-12-18，已实施，20 局冻结 eval 运行中）

**代码**：`python/etg_gym/rule_bot.py`（`RuleBot.select(raw)`，纯函数、确定性、move-only 无 roll；弹幕外推 0.9s/危险半径 0.8m、敌人避让 1.3m、墙净空 1.6m、权重 W_BULLET 2.5 / W_ENEMY 1.2 / W_WALL 1.8 / W_IDLE 0.12 / W_CENTER 0.15 / W_KEEP_DIR 0.04）。

**阶段 0 离线验收**：
```bash
./.venv/Scripts/python.exe ./scripts/rule_bot_smoke.py
```
→ **9/9 pass**，`artifacts/adr071_rule_bot/stage0_smoke.json`（不连 TCP）。

**20 局冻结 eval（与 BC 同口径/同门）**：
```bash
./.venv/Scripts/python.exe ./scripts/eval_rule_bot.py --episodes 20 \
  --out ./artifacts/adr071_rule_bot/bot_eval_20ep.json \
  --record --record-root ./artifacts/adr071_rule_bot/sessions/eval_20ep
```
（bot 确定性；“smp” 槽位跑同一确定性策略，payload 已声明。）单局探针 `--episodes 1` 已 60.0s / 受 0.5 伤害 / 8 方向。

**禁止**：不改 reward / `ent_coef` / obs 空间 / 动作空间 / C# / 固定房 / 60s 截断 / S3 判据；不覆盖旧证据；不做蒸馏/BC 重训；不自动进入 Stage C。

---

## 36. ADR-072 规则 bot 蒸馏（2026-12-18，实施中）

**数据**：ADR-071 的 20 局 bot 回放 `artifacts/adr071_rule_bot/sessions/eval_20ep/`（`load_bot_dataset`，标签 = `action[0]`）；不覆盖旧证据。

**阶段 0 离线 smoke**：
```bash
./.venv/Scripts/python.exe ./scripts/adr072_distill_smoke.py
```
→ 5/5，`artifacts/adr072_distill/stage0_smoke.json`。

**训练（bot-only + 速度遮蔽，20 折 LOO + final）**：
```bash
./.venv/Scripts/python.exe ./scripts/bc_train.py --bot-only \
  --bot-root ./artifacts/adr071_rule_bot/sessions/eval_20ep \
  --mask-velocity --out-dir ./artifacts/adr072_distill --device auto
```
（训练与推理都清零 scalars 11–13 `vx/vy/speed`；`rays` 保留弹幕 `dx,dy,vx,vy`；不加 prev-action。）

**20 局冻结 eval（与之前同门：`frozen_split + det_median ≥ 30s + 环境完整性`）**：
```bash
./.venv/Scripts/python.exe ./scripts/eval_bc.py \
  --ckpt ./artifacts/adr072_distill/bc_policy.pt --episodes 20 \
  --out ./artifacts/adr072_distill/bc_eval_20ep.json \
  --record --record-root ./artifacts/adr072_distill/sessions/eval_20ep --device cuda
```
**禁止**：不改 reward / `ent_coef` / obs 空间 / 动作空间 / C# / 固定房 / 60s 截断 / S3 判据；不写 PPO；不自动进入 Stage C。

---

## 37. ADR-073 离线 DAgger 重标（2026-12-18，实施中）

**数据**：bot 示范 `artifacts/adr071_rule_bot/sessions/eval_20ep` + 重标状态集 `artifacts/adr072_distill/sessions/eval_20ep`（RuleBot 逐局重算标签，原回放不改）。

**阶段 0 离线 smoke**：
```bash
./.venv/Scripts/python.exe ./scripts/adr073_dagger_relabel_smoke.py
```
→ 7/7，`artifacts/adr073_dagger_offline/stage0_smoke.json`。

**训练（bot 示范 + 重标 on-policy 状态，遮蔽速度列）**：
```bash
./.venv/Scripts/python.exe ./scripts/bc_train.py --bot-only \
  --bot-root ./artifacts/adr071_rule_bot/sessions/eval_20ep \
  --bot-relabel-root ./artifacts/adr072_distill/sessions/eval_20ep \
  --mask-velocity --out-dir ./artifacts/adr073_dagger_offline --device auto
```

**20 局冻结 eval（同门：`frozen_split + det_median ≥ 30s + 环境完整性`）**：
```bash
./.venv/Scripts/python.exe ./scripts/eval_bc.py \
  --ckpt ./artifacts/adr073_dagger_offline/bc_policy.pt --episodes 20 \
  --out ./artifacts/adr073_dagger_offline/bc_eval_20ep.json \
  --record --record-root ./artifacts/adr073_dagger_offline/sessions/eval_20ep --device cuda
```
**禁止**：不改 reward / `ent_coef` / obs 空间 / 动作空间 / C# / 固定房 / 60s 截断 / S3 判据；不覆盖旧证据；不写 PPO；不自动进入 Stage C。

---

## 38. S3 固定房 move-only 收尾与复现索引（2026-12-18，ADR-074）

**最终交付**：规则/启发式 bot（`python/etg_gym/rule_bot.py` + `scripts/eval_rule_bot.py`）。
- 离线 smoke：`./.venv/Scripts/python.exe ./scripts/rule_bot_smoke.py` → 9/9，`artifacts/adr071_rule_bot/stage0_smoke.json`。
- 20 局冻结 eval（可复现）：
```bash
./.venv/Scripts/python.exe ./scripts/eval_rule_bot.py --episodes 20 \
  --out ./artifacts/adr071_rule_bot/bot_eval_20ep.json \
  --record --record-root ./artifacts/adr071_rule_bot/sessions/eval_20ep
```
→ 20/20 局 60.0s、`death_rate=0.0`、`mean_damage=0.725`、`det_median=60.0`、roll=0、escape=0、fixed、0 重连/0 NaN、`bot_pass=true`。

**归档负结果索引**：`DECISIONS.md` ADR-057/059/062（PPO）、ADR-067/068/069（BC）、ADR-070（速度捷径诊断）、ADR-072（蒸馏 12.162s）、ADR-073（离线 DAgger 14.384s）；最新收尾决定见 ADR-074。

**状态**：无进行中任务、无训练/评估运行中；Stage C 冻结；不改 reward / `ent_coef` / obs 空间 / 动作空间 / C# / 固定房 / 60s 截断 / S3 判据；如重启学习路线需新 ADR。

---

## 39. ADR-075 obs v3（2026-12-18，已评估 ❌ det_median 14.658s）

**结构**：`grid (4,64,64)`（墙/敌/弹/玩家中心）、`scalars (16,)`（无玩家速度；含相对中心 `(cx-px)/10,(cy-py)/10` 与左/右/下/上墙净空 `/10`）、`rays (80,)`（12 弹幕×`dx/8,dy/8,vx/20,vy/20,dist/8` + 4 敌人×`dx/8,dy/8,vx/10,vy/10,dist/8`）。v2 保留可复现（`pack_obs(raw, version="v2")` 默认）。

**阶段 0 离线 smoke**：
```bash
./.venv/Scripts/python.exe ./scripts/obs_v3_smoke.py
```
→ 11/11，`artifacts/adr075_obs_v3/stage0_smoke.json`。

**v3 蒸馏训练（bot 示范；不加 --mask-velocity / --prev-action-feature）**：
```bash
./.venv/Scripts/python.exe ./scripts/bc_train.py --bot-only \
  --bot-root ./artifacts/adr071_rule_bot/sessions/eval_20ep \
  --obs-version v3 --out-dir ./artifacts/adr075_obs_v3 --device auto
```

**20 局冻结 eval（obs_version 自动读自 ckpt meta）**：
```bash
./.venv/Scripts/python.exe ./scripts/eval_bc.py \
  --ckpt ./artifacts/adr075_obs_v3/bc_policy.pt --episodes 20 \
  --out ./artifacts/adr075_obs_v3/bc_eval_20ep.json \
  --record --record-root ./artifacts/adr075_obs_v3/sessions/eval_20ep --device cuda
```
**禁止**：不改 reward / `ent_coef` / 动作空间 / C# / 固定房 / 60s 截断 / S3 判据；不覆盖旧证据；不写 PPO；不自动进入 Stage C。

---

## 40. ADR-076 obs v3 + 离线 DAgger（2026-12-18，已评估 ❌ det_median 19.3755s）

**阶段 0 smoke**：
```bash
./.venv/Scripts/python.exe ./scripts/adr076_dagger_v3_smoke.py
```
→ 7/7，`artifacts/adr076_dagger_v3/stage0_smoke.json`（v3 回放 20 局 3909 步由 RuleBot 重标）。

**训练（v3 bot 示范 + 重标 on-policy 状态）**：
```bash
./.venv/Scripts/python.exe ./scripts/bc_train.py --bot-only \
  --bot-root ./artifacts/adr071_rule_bot/sessions/eval_20ep \
  --bot-relabel-root ./artifacts/adr075_obs_v3/sessions/eval_20ep \
  --obs-version v3 --out-dir ./artifacts/adr076_dagger_v3 --device auto
```

**20 局冻结 eval（obs_version 自动读自 ckpt）**：
```bash
./.venv/Scripts/python.exe ./scripts/eval_bc.py \
  --ckpt ./artifacts/adr076_dagger_v3/bc_policy.pt --episodes 20 \
  --out ./artifacts/adr076_dagger_v3/bc_eval_20ep.json \
  --record --record-root ./artifacts/adr076_dagger_v3/sessions/eval_20ep --device cuda
```

---

## 41. ADR-077 obs v3 + 离线 DAgger 第 2 轮（2026-12-18，已评估 ❌ det_median 23.4355s）

**阶段 0 smoke**：
```bash
./.venv/Scripts/python.exe ./scripts/adr077_dagger_round2_smoke.py
```
→ 7/7，`artifacts/adr077_dagger_v3_round2/stage0_smoke.json`。

**训练（可重复 `--bot-relabel-root`，60 eps / 22,909 步）**：
```bash
./.venv/Scripts/python.exe ./scripts/bc_train.py --bot-only \
  --bot-root ./artifacts/adr071_rule_bot/sessions/eval_20ep \
  --bot-relabel-root ./artifacts/adr075_obs_v3/sessions/eval_20ep \
  --bot-relabel-root ./artifacts/adr076_dagger_v3/sessions/eval_20ep \
  --obs-version v3 --out-dir ./artifacts/adr077_dagger_v3_round2 --device auto
```

**20 局冻结 eval**：
```bash
./.venv/Scripts/python.exe ./scripts/eval_bc.py \
  --ckpt ./artifacts/adr077_dagger_v3_round2/bc_policy.pt --episodes 20 \
  --out ./artifacts/adr077_dagger_v3_round2/bc_eval_20ep.json \
  --record --record-root ./artifacts/adr077_dagger_v3_round2/sessions/eval_20ep --device cuda
```

**结果（2026-12-18）**：训练 49m52s（LOO 60 折 acc mean 0.4203 / median 0.409 / macro-F1 0.3028）→ 20 局冻结 eval `det_median=23.4355s`（+20.9% vs ADR-076 19.3755s）、`det_max=30.618s`、`smp_mean=17.5253s`、`death_rate=1.0`、环境完整性全过 → `bc_pass=false`（门 ≥30s 差 6.56s）。证据 `artifacts/adr077_dagger_v3_round2/{bc_train_evidence.json,bc_eval_20ep.json,stage0_smoke.json}`；回放 `sessions/eval_20ep/20261218_182022_408217/`。

---

## 42. ADR-078 obs v3 + 离线 DAgger 第 3 轮（2026-12-18，已评估 ❌ det_median 24.4625s）

**阶段 0 smoke**：
```bash
./.venv/Scripts/python.exe ./scripts/adr078_dagger_round3_smoke.py
```
→ 7/7，`artifacts/adr078_dagger_v3_round3/stage0_smoke.json`（重标 ADR-077 回放 20 局 5,017 步，一致率 0.1933；三 roots 合计 60 局 13,574 步）。

**训练（可重复 `--bot-relabel-root`，80 eps / 27,926 步）**：
```bash
./.venv/Scripts/python.exe ./scripts/bc_train.py --bot-only \
  --bot-root ./artifacts/adr071_rule_bot/sessions/eval_20ep \
  --bot-relabel-root ./artifacts/adr075_obs_v3/sessions/eval_20ep \
  --bot-relabel-root ./artifacts/adr076_dagger_v3/sessions/eval_20ep \
  --bot-relabel-root ./artifacts/adr077_dagger_v3_round2/sessions/eval_20ep \
  --obs-version v3 --out-dir ./artifacts/adr078_dagger_v3_round3 --device auto
```

**20 局冻结 eval（obs_version 自动读自 ckpt）**：
```bash
./.venv/Scripts/python.exe ./scripts/eval_bc.py \
  --ckpt ./artifacts/adr078_dagger_v3_round3/bc_policy.pt --episodes 20 \
  --out ./artifacts/adr078_dagger_v3_round3/bc_eval_20ep.json \
  --record --record-root ./artifacts/adr078_dagger_v3_round3/sessions/eval_20ep --device cuda
```

**结果（2026-12-18）**：训练 35m37s（LOO 80 折 acc mean 0.4268 / median 0.4343 / macro-F1 0.3167，copy_prev 0.4362）→ 20 局冻结 eval `det_median=24.4625s`（+4.4% vs ADR-077 23.4355s）、`det_mean=26.8318s`、`det_max=39.249s`、`smp_mean=19.3648s`、`death_rate=1.0`、环境完整性全过 → `bc_pass=false`（门 ≥30s 差 5.54s）。证据 `artifacts/adr078_dagger_v3_round3/{bc_train_evidence.json,bc_eval_20ep.json,stage0_smoke.json}`；回放 `sessions/eval_20ep/`。三轮 DAgger 增益递减，不建议原配方直接再迭代。

---

## 43. ADR-079 obs v3h 历史窗口（K=8，2026-12-18，阶段 0 ✅）

**阶段 0 smoke**：
```bash
./.venv/Scripts/python.exe ./scripts/adr079_history_smoke.py
```
→ 7/7，`artifacts/adr079_history_v3/stage0_smoke.json`（在线 `HistoryBuffer` 与离线 `apply_history` 逐帧一致；scalars 16×8=128、rays 80×8=640，grid 当前帧）。

**训练（复用 ADR-078 数据 80 eps / 27,926 步）**：
```bash
./.venv/Scripts/python.exe ./scripts/bc_train.py --bot-only \
  --bot-root ./artifacts/adr071_rule_bot/sessions/eval_20ep \
  --bot-relabel-root ./artifacts/adr075_obs_v3/sessions/eval_20ep \
  --bot-relabel-root ./artifacts/adr076_dagger_v3/sessions/eval_20ep \
  --bot-relabel-root ./artifacts/adr077_dagger_v3_round2/sessions/eval_20ep \
  --obs-version v3 --history-k 8 --out-dir ./artifacts/adr079_history_v3 --device auto
```

**20 局冻结 eval（ckpt meta 自动带出 history_k=8）**：
```bash
./.venv/Scripts/python.exe ./scripts/eval_bc.py \
  --ckpt ./artifacts/adr079_history_v3/bc_policy.pt --episodes 20 \
  --out ./artifacts/adr079_history_v3/bc_eval_20ep.json \
  --record --record-root ./artifacts/adr079_history_v3/sessions/eval_20ep --device cuda
```

**结果（2026-12-18）**：训练 1h14m37s（LOO 80 折 acc 0.5213 / macro-F1 0.3982，首次 > copy_prev 0.4362）→ 20 局冻结 eval `det_median=28.8825s`（+18.1% vs ADR-078 24.4625s）、`det_mean=31.1057s`、`det_max=50.898s`、`smp_mean=26.3315s`、`death_rate=1.0`、环境完整性全过 → `bc_pass=false`（门 ≥30s 差 1.12s）。首次训练 `kvC9GW` 因日志读错 obs 结构 exit=1（已修复 `c721449`、未覆盖证据），从零重跑 `BvqJQb` 成功。证据 `artifacts/adr079_history_v3/{bc_train_evidence.json,bc_eval_20ep.json,stage0_smoke.json}`。

---

## 43. ADR-081 obs v4 威胁前置（2026-12-18，阶段 0 ✅）

**阶段 0 smoke**：
```bash
./.venv/Scripts/python.exe ./scripts/adr081_threat_features_smoke.py
```
→ 10/10，`artifacts/adr081_threat_obs_v4/stage0_smoke.json`（ETA 语义、urgency 排序保留致命弹幕、伤害占比 0.5/hp、offline==online tracker、旧证据不变）。

**训练（复用 ADR-079 数据 80 eps / 27,926 步 + v4 + K=8）**：
```bash
./.venv/Scripts/python.exe ./scripts/bc_train.py --bot-only \
  --bot-root ./artifacts/adr071_rule_bot/sessions/eval_20ep \
  --bot-relabel-root ./artifacts/adr075_obs_v3/sessions/eval_20ep \
  --bot-relabel-root ./artifacts/adr076_dagger_v3/sessions/eval_20ep \
  --bot-relabel-root ./artifacts/adr077_dagger_v3_round2/sessions/eval_20ep \
  --obs-version v4 --history-k 8 --out-dir ./artifacts/adr081_threat_obs_v4 --device auto
```

**20 局冻结 eval（ckpt meta 自动带出 threat_features + history_k=8）**：
```bash
./.venv/Scripts/python.exe ./scripts/eval_bc.py \
  --ckpt ./artifacts/adr081_threat_obs_v4/bc_policy.pt --episodes 20 \
  --out ./artifacts/adr081_threat_obs_v4/bc_eval_20ep.json \
  --record --record-root ./artifacts/adr081_threat_obs_v4/sessions/eval_20ep --device cuda
```

**结果（2026-12-18，✅ 学习策略首次过门）**：训练 `TvW4Md` 2h17m37s（LOO 80 折 acc mean 0.5321 / median 0.5365 / macro-F1 0.4072，> copy_prev 0.4362）→ 20 局冻结 eval `xjG2yr` 5m20s：`det_median=37.4195s`（vs ADR-079 28.8825s，+29.6%）、`det_mean=37.1431s`、`det_move_entropy=2.0592`、`smp_mean=23.6202s`、`death_rate=1.0`，六项门禁全 true（frozen_split / det≥30 / escape additive=0 / all_fixed / 0 重连 / 0 NaN）→ `bc_pass=true`。仍 20/20 死亡，不能外推为稳定 60s；RuleBot 20/20 60s 仍是更强下界。证据 `artifacts/adr081_threat_obs_v4/{bc_train_evidence.json,bc_eval_20ep.json}`。

**实施故障（均已修复，失败日志保留不覆盖）**：首训 `U8CdM0` 因 v4 分支重置 `base_scalar_dim` 覆盖 K=8 乘数，obs_space 23 维 vs 数据 184 维（`mat1 128x4152 vs 3991x256`）；第二次自检把 stacked grid `shape[0]=steps` 误当通道；评估端 `--device auto` 经 `train_ppo.resolve_device()` 返回字符串使 `torch.load` 失败，已改用 `bc_train.resolve_device()`。修复后 smoke 11/11（`stage0_smoke_dimfix2.json`）、`eval_bc.py` 允许 v3/v4 历史窗口、维度一致性断言；unittest 18/18 回归。失败日志 `train_failed_dim_mismatch.log` / `train_failed_grid_check.log` / `eval_smoke_2ep_auto_failed.log`。


## ADR-147 独立结算与冻结对照

从仓库根目录执行。[任务单](../20-tasks/adr147-settlement.md)规定短测顺序与停止条件。以下命令均离线，复算需要本机保留 ADR-144 至 147 原始记录和初始化模型。最后一条只重演各组首局的试更新，不写模型。

```powershell
$env:PYTHONPATH = "$PWD\python;$PWD;$env:PYTHONPATH"
$py = ".\.venv\Scripts\python.exe"
$out = "artifacts/adr147_settlement/check_20261225_1941"
$stamp = Get-Date -Format yyyyMMdd_HHmmss
& $py -B -X utf8 -m unittest tests.test_adr147_settlement
& $py -B -X utf8 scripts/adr147_settlement.py "$out/offline_$stamp.json"
& $py -B -X utf8 scripts/adr147_advantage.py "$out/advantage_$stamp.json"
& $py -B -X utf8 scripts/adr147_settlement.py "$out/paired" --verify
```

获准再实测时确认 8765 独占、插件哈希一致、游戏前台且处于插件持有的暂停。用 `& $py -B -X utf8 -u scripts/adr147_settlement.py "artifacts/adr147_settlement/paired_$stamp" --live` 创建新目录，四局均从 ADR-145 train16 启动，不续接前一局。单局允许一次已查明的时钟、回执跳号或读超时重采。该命令与 `roll_train.py` 的连续更新用途不同。

## ADR-148 穿弹奖励回填

需要本机 ADR-144 至 147 保留的原始证据。下列命令离线复算 37 局和四局冻结实测，在内存试算 17 对更新，输出文件须为新路径。判断口径见[报告](../30-reports/adr148-credit.md)。

```powershell
$env:PYTHONPATH = "$PWD\python;$PWD;$env:PYTHONPATH"
$py = ".\.venv\Scripts\python.exe"
$out = "artifacts/adr148_credit/check_$(Get-Date -Format yyyyMMdd_HHmmss)"
New-Item -ItemType Directory -Path $out
& $py -B -X utf8 -m unittest discover -s tests -t .
& $py -B -X utf8 scripts/adr147_settlement.py artifacts/adr147_settlement/check_20261225_1941/paired --verify
& $py -B -X utf8 -u scripts/adr148_credit.py "$out/result.json"
```

## ADR-149 实机配对短训复核

在项目根目录用下列命令只读重演 16 局并另存固定帧诊断。程序重新执行单局 PPO 更新并与原参数、Adam、每局统计、进度和报告核对，不连接游戏。验收见[任务单](../20-tasks/adr149-paired.md)。

```powershell
$env:PYTHONPATH = "$PWD\python;$PWD;$env:PYTHONPATH"
$py = ".\.venv\Scripts\python.exe"
$out = "artifacts/adr149_paired/pair_20261225_2025"
& $py -B -X utf8 -m unittest tests.test_adr149_paired tests.test_adr148_credit
& $py -B -X utf8 -u scripts/adr149_paired.py "$out/run" --verify
& $py -B -X utf8 scripts/adr149_probe.py "$out/run" "$out/probe_$(Get-Date -Format yyyyMMdd_HHmmss).json"
```

实机入口为 `scripts/adr149_paired.py ROOT --live`，必须使用新目录，固定从头运行，不会覆盖或续跑上次对照。等待重试需让游戏回到前台和插件持有暂停，检查 `failure.json` 与日志。

## ADR-150 滚中受击复盘

在项目根目录执行。只读 ADR-149 实机批次、历史初始权重和逐局检查点，不连接游戏。先生成原始时序与动作报告，再从首局标定弹速比并核对其他局。输出需在源目录之外。对照[报告](../30-reports/adr150-roll-risk.md)。

```powershell
$env:PYTHONPATH = "$PWD\python;$PWD;$env:PYTHONPATH"
$py = ".\.venv\Scripts\python.exe"
$source = "artifacts/adr149_paired/pair_20261225_2025/run"
$dest = "artifacts/adr150_roll_risk/check_$(Get-Date -Format yyyyMMdd_HHmmss)"
New-Item -ItemType Directory -Path $dest -ErrorAction Stop
& $py -B -X utf8 -m unittest -v tests.test_adr150_roll_risk tests.test_adr149_paired tests.test_adr148_credit
if ($LASTEXITCODE) { throw "Regression failed" }
& $py -B -X utf8 scripts/adr150_roll_risk.py $source "$dest/report.json"
if ($LASTEXITCODE) { throw "Roll replay failed" }
& $py -B -X utf8 scripts/adr150_velocity.py $source "$dest/report.json" "$dest/velocity_final.json"
if ($LASTEXITCODE) { throw "Velocity audit failed" }
```

预期 19 项测试通过、1696 次起滚，`summary.remaining.proposal` 为 `[30,38,1]`，依次为受击、无伤及无伤中有效穿弹触发预警的次数。

## ADR-151 观测全链路复核

需保留本机 ADR-135 至 ADR-149 相关原始回执及旧权重。脚本仅读取本地数据，输出到新目录。[数据选择与预期值](../30-reports/adr151-observation-audit.md)。

```powershell
$env:PYTHONPATH = "$PWD\python;$PWD;$env:PYTHONPATH"
$py = ".\.venv\Scripts\python.exe"
$src = "artifacts/adr149_paired/pair_20261225_2025/run"
$dest = "artifacts/adr151_observation/check_$(Get-Date -Format yyyyMMdd_HHmmss)"
New-Item -ItemType Directory -Path $dest -ErrorAction Stop
& $py -B -X utf8 -m unittest -v tests.test_adr151_observation tests.test_adr150_roll_risk tests.test_adr149_paired tests.test_adr148_credit
if ($LASTEXITCODE) { throw "Regression failed" }
& $py -B -X utf8 scripts/adr151_physics.py $src "$dest/physics_clean.json"
if ($LASTEXITCODE) { throw "Physics audit failed" }
& $py -B -X utf8 scripts/adr151_observation.py $src "$dest/observation.json"
if ($LASTEXITCODE) { throw "Observation audit failed" }
& $py -B -X utf8 scripts/adr151_walls.py $src "$dest/walls.json"
if ($LASTEXITCODE) { throw "Wall audit failed" }
```

预期 26 项测试通过，16 局重放一致，`stats.all.free` 中 frames、changed、mode_changes 分别为 21432、12146、449。墙边对照 improved 1222、worse 5。结果只证明旧轨迹可复算，不能据此放行新训练。

## ADR-152 逐弹诊断复验

只读复验以 [ADR-152 报告](../30-reports/adr152-projectile-probe.md)中的本地记录为输入。无需启动游戏。新输出必须位于原始 run 目录外，脚本拒绝覆盖。勿用 Python 优化模式。

```powershell
$env:PYTHONPATH = "$PWD\python;$PWD;$env:PYTHONPATH"
$py = ".\.venv\Scripts\python.exe"
$src = "artifacts/adr152_probe/check_20261226_0845/run"
$dest = "artifacts/adr152_probe/recheck_$(Get-Date -Format yyyyMMdd_HHmmss)"
New-Item -ItemType Directory -Path $dest -ErrorAction Stop
& $py -B -X utf8 -m unittest -v tests.test_adr152_probe tests.test_adr151_observation tests.test_adr150_roll_risk tests.test_adr149_paired tests.test_adr148_credit
if ($LASTEXITCODE) { throw "Regression failed" }
& $py -B -X utf8 scripts/adr152_probe.py $src --verify
if ($LASTEXITCODE) { throw "Replay failed" }
& $py -B -X utf8 scripts/adr152_audit.py $src "$dest/audit_boxes.json"
if ($LASTEXITCODE) { throw "Probe audit failed" }
& $py -B -X utf8 scripts/adr151_observation.py artifacts/adr149_paired/pair_20261225_2025/run "$dest/old149.json"
if ($LASTEXITCODE) { throw "Historical replay failed" }
```

预期 35 项测试、五组重放、旧 16 局复验通过。三组 old_effective / trial_effective 分别为 7/7、12/6、3/2。原记录来自 `adr152_probe.py <新目录> --live <组名>`，依次 legacy、kin、red、mixed、off。该选项会连接并重置实机，复验不用它。实机重采前需核对固定房、前台、部署与构建哈希。仅重置时传 `shot_probe=1` 开启，省略该字段的重置会关闭。不要用诊断版 DLL 绕过旧训练版本检查。

## ADR-153 逐弹速度复验

以下在仓库根目录的新 PowerShell 会话执行，仅读本地记录。C# 测试单独加载源码和替身，不引用游戏 DLL。先保留 ADR-152、153 两个原始 run 目录。旧版 ADR-149 兼容检查沿用上一节的 adr151_observation.py 命令。

```powershell
$ErrorActionPreference = 'Stop'
$env:PYTHONPATH = "$PWD\python;$PWD;$env:PYTHONPATH"
$py = ".\.venv\Scripts\python.exe"
$src = "artifacts/adr152_probe/check_20261226_0845/run"
$live = "artifacts/adr153_velocity/check_20261226_0906/run"
$dest = "artifacts/adr153_velocity/recheck_$(Get-Date -Format yyyyMMdd_HHmmss)"
New-Item -ItemType Directory -Path $dest -ErrorAction Stop
Add-Type -Path (Resolve-Path 'game/EtgGym/ShotVelocity.cs','tests/ShotVelocityTests.cs').Path
[EtgGym.ShotVelocityTests]::Run()
& $py -B -X utf8 -m unittest -v tests.test_adr153_velocity tests.test_adr152_probe tests.test_adr151_observation tests.test_adr150_roll_risk tests.test_adr149_paired tests.test_adr148_credit
if ($LASTEXITCODE) { throw "Regression failed" }
& $py -B -X utf8 scripts/adr153_velocity.py $src --historical "$dest/historical_final.json"
if ($LASTEXITCODE) { throw "Historical simulation failed" }
& $py -B -X utf8 scripts/adr153_velocity.py $live --verify "$dest/verified.json"
if ($LASTEXITCODE) { throw "Live replay failed" }
& $py -B -X utf8 scripts/adr153_idle.py $src "$dest/historical_final.json" "$dest/idle_old_final.json"
if ($LASTEXITCODE) { throw "Historical idle audit failed" }
& $py -B -X utf8 scripts/adr153_idle.py $live "$dest/verified.json" "$dest/idle_live_final.json"
if ($LASTEXITCODE) { throw "Live idle audit failed" }
```

预期历史三组有效次数 7/6/2，新实机 2/3/2，普通弹历史输入零变化。新实机双红的 box_six.script_wire.p50 约 0.033 格。见[结果和版本说明](../30-reports/adr153-velocity.md)。

仅需重采时使用 `scripts/adr153_velocity.py <新目录> --live <组名>`。先确认部署与构建一致、固定种子 Pilot 房、无其他 TCP 客户端、插件持有暂停且前台稳定。新建房尚未由插件暂停时，可用 `make_roll_env(shot_velocity=1, roster=0, bullet_geometry=True)` 做一次干净 reset，在 finally 中 close，检查断开后 owned=True。依次 legacy、kin、red、mixed、off，完成一组便回放一组。该命令会重置实机，退出码非零时保留现场并按任务单处理。不得用它启动正式训练。

## ADR-154 步行边界复验

在仓库根目录运行，仅读取本机已有记录，不连接游戏。[回放脚本](../../scripts/adr154_walk.py)的 ROOTS 指定 ADR-147、149、153 的原始目录。保留这三组完整记录，用新目录接收结果。不要以优化模式运行，脚本依赖断言校验。

```powershell
$env:PYTHONPATH="$PWD\python;$PWD;$env:PYTHONPATH"
$py=".\.venv\Scripts\python.exe"
$dir="artifacts/adr154_walk/recheck_$(Get-Date -Format yyyyMMdd_HHmmss)"
New-Item -ItemType Directory -Path $dir -ErrorAction Stop
& $py -B -X utf8 -m unittest -v tests.test_adr154_walk tests.test_mpc tests.test_adr151_observation tests.test_adr153_velocity
if ($LASTEXITCODE) { throw "Regression failed" }
foreach ($group in @('147','149','153')) {
    & $py -B -X utf8 -u scripts/adr154_walk.py $group "$dir/$group.json"
    if ($LASTEXITCODE) { throw "Replay failed for $group" }
}
& $py -B -X utf8 scripts/adr154_margin.py "$dir/margin.json"
if ($LASTEXITCODE) { throw "Margin check failed" }
& $py -B -X utf8 -m unittest discover -s tests -v
if ($LASTEXITCODE) { throw "Full regression failed" }
```

本次基准为针对性 25 项和全量 420 项通过，三组分别输出 PASS，帧数依次为 8139、37790、621。与[报告](../30-reports/adr154-walk.md)对照受影响同向步行的误差和退化样本，ADR-147 应为 269 例改善、0 例退化，ADR-149 为 1222 例改善、5 例退化。margin.json 中四侧新版代价均约 0.85。出现差异先核对 sources 和 scripts 的 SHA-256，再检查记录、动作和版本，保留首个不同的回执。

## ADR-155 翻滚后半程复验

在项目根目录离线运行。需要 ADR-147、149、152、153 的完整本机记录，以及 ADR-150 的 report.json、velocity_final.json，ADR-153 的 historical_final.json 和 ADR-154 的三份最终回放哈希。具体路径见[脚本](../../scripts/adr155_tail.py)和[上轮输入清单](../../scripts/adr154_walk.py)。本次不会启动游戏或训练。

```powershell
$env:PYTHONPATH="$PWD\python;$PWD;$env:PYTHONPATH"
$py=".\.venv\Scripts\python.exe"
$dir="artifacts/adr155_tail/recheck_$(Get-Date -Format yyyyMMdd_HHmmss)"
New-Item -ItemType Directory -Path $dir -ErrorAction Stop
& $py -B -X utf8 -m unittest -v tests.test_adr155_tail tests.test_adr150_roll_risk tests.test_adr153_velocity tests.test_adr154_walk *> "$dir/targeted.log"
if ($LASTEXITCODE) { throw "Check targeted.log" }
& $py -B -X utf8 -u scripts/adr155_tail.py "$dir/expanded.json" *> "$dir/expanded.log"
if ($LASTEXITCODE) { throw "Check expanded.log" }
$data = Get-Content "$dir/expanded.json" -Raw -Encoding UTF8 | ConvertFrom-Json
$data.summary.PSObject.Properties | ForEach-Object {
    [PSCustomObject]@{Group=$_.Name; Rolls=$_.Value.n; Hits=$_.Value.warnings.hit.n; Late=$_.Value.warnings.hit.late}
}
& $py -B -X utf8 -m unittest discover -s tests -v *> "$dir/full.log"
if ($LASTEXITCODE) { throw "Check full.log" }
```

校验 `calibration/train/frozen/check147/wire153/virtual152` 各有 135、1319、242、412、18、35 次起滚。Hits 含落地同帧受伤，不含起滚同帧和落地之后的伤害。Late 是 0.40–0.722 秒弹道预警覆盖的受伤次数，依次为 2、20、5、11、0、0。按[报告](../30-reports/adr155-tail.md)检查接触和有效穿弹反例，尤其注意同一受伤回执可能属于两次起滚的观察窗。

## ADR-156 翻滚观测复验

在项目根目录离线运行。需要 ADR-147、149、152、153 的原始记录、ADR-153 的 historical_final.json、ADR-154 的三组回放结果和 ADR-155 的 expanded.json，目录见[回放脚本](../../scripts/adr156_window.py)。不需要启动游戏。使用新输出目录，保留 Python 断言。

```powershell
$env:PYTHONPATH="$PWD\python;$PWD;$env:PYTHONPATH"
$py=".\.venv\Scripts\python.exe"
$dir="artifacts/adr156_window/recheck_$(Get-Date -Format yyyyMMdd_HHmmss)"
New-Item -ItemType Directory -Path $dir -ErrorAction Stop
& $py -B -X utf8 -m unittest -v tests.test_adr156_window tests.test_adr155_tail tests.test_adr154_walk tests.test_adr153_velocity tests.test_adr144_native_bullet.BulletRollFeatureTests *> "$dir/targeted.log"
if ($LASTEXITCODE) { throw "Check targeted.log" }
foreach ($group in @('153','152','147','149')) {
    & $py -B -X utf8 -u scripts/adr156_window.py $group "$dir/$group.json" *> "$dir/$group.log"
    if ($LASTEXITCODE) { throw "Check $group.log" }
}
& $py -B -X utf8 scripts/adr156_probe.py $dir
if ($LASTEXITCODE) { throw "Check probe replay" }
& $py -B -X utf8 scripts/adr156_misses.py $dir
if ($LASTEXITCODE) { throw "Check historical column 68" }
& $py -B -X utf8 -m unittest discover -s tests -v *> "$dir/full.log"
if ($LASTEXITCODE) { throw "Check full.log" }
```

按上面顺序，四批独立记录分别有 18、35、412、1696 次起滚。152.json 的 episodes 同时保留旧弹速和重算弹速，同一批不重复计入局数。probe.json 的 virtual152、wire153 应分别核对到 15、7 次有效穿弹的相同子弹编号。两轮测试基准为 36 和 439 项通过。对照[结果表](../30-reports/adr156-window.md)时区分动作前的原始观测与只用于比较的速度校正值。

环境选择 `make_roll_env(bullet_geometry=True, roll_window=1)`，默认 `roll_window=0`。逐弹速度和步行边界开关独立，均需要另行显式启用。此处仅说明环境参数，不改训练预设。

## ADR-157 穿弹奖励时序复验

在仓库根目录执行。依赖 ADR-147、149 完整历史动作，ADR-152、153 的通信与原始汇总，ADR-153 historical_final.json 和 ADR-156 的 147.json、149.json、probe.json、misses.json。仅读取本机文件，无需游戏。使用新输出目录。

```powershell
$env:PYTHONPATH="$PWD\python;$PWD;$env:PYTHONPATH"
$py=".\.venv\Scripts\python.exe"
$dir="artifacts/adr157_timing/recheck_$(Get-Date -Format yyyyMMdd_HHmmss)"
New-Item -ItemType Directory -Path $dir -ErrorAction Stop
& $py -B -X utf8 -m unittest -v tests.test_adr157_timing tests.test_adr156_window tests.test_adr155_tail tests.test_adr146_cross_potential.Adr146FormulaTests *> "$dir/targeted.log"
if ($LASTEXITCODE) { throw "Check targeted.log" }
& $py -B -X utf8 -u scripts/adr157_timing.py "$dir/final.json" *> "$dir/final.log"
if ($LASTEXITCODE) { throw "Check final.log" }
& $py -B -X utf8 -m unittest discover -s tests -v *> "$dir/full.log"
if ($LASTEXITCODE) { throw "Check full.log" }
```

[报告](../30-reports/adr157-timing.md)按实付和离线试算分列。final.json 的 summary 各组 all.n 依次为 147 组 412、149 组 1454、frozen 组 242、original152 和 virtual152 各 35、wire153 组 18。两组 152 为同动作不同速度。147 与 149 的 all.post_count 合计 15，all.pre_count 合计 20，effective.post_count 和 effective.pre_count 均合计 8。诊断和冻结组的 score 金额须为零。检查空滚候选时另读 idle_clean_cross，核对实际扣分看 idle_count。

## ADR-158 潜力分三组复验

仓库根目录执行。保留 ADR-157 原始 final.json 和 ADR-147、149 的历史轨迹及元数据。脚本校验输入、ADR-157 原源码和旧预设，不需要连接游戏。源码有变时应先查清差异，保留原始证据。

```powershell
$env:PYTHONPATH="$PWD\python;$PWD;$env:PYTHONPATH"
$py=".\.venv\Scripts\python.exe"
$dir="artifacts/adr158_potential/recheck_$(Get-Date -Format yyyyMMdd_HHmmss)"
New-Item -ItemType Directory -Path $dir -ErrorAction Stop
& $py -B -X utf8 -m unittest -v tests.test_adr158_potential tests.test_adr157_timing tests.test_adr148_credit tests.test_adr147_settlement *> "$dir/targeted.log"
if ($LASTEXITCODE) { throw "Check targeted.log" }
& $py -B -X utf8 -u scripts/adr158_potential.py "$dir/final.json" *> "$dir/final.log"
if ($LASTEXITCODE) { throw "Check final.log" }
& $py -B -X utf8 -m unittest discover -s tests -v *> "$dir/full.log"
if ($LASTEXITCODE) { throw "Check full.log" }
```

[报告](../30-reports/adr158-potential.md)对应 final.json 的 summary.training。all 下 A、B、C 的 paid 分别为 15、0、8，missed 下为 5、0、0。检查逐笔归属可读 rolls 下的 147 或 149，按 name 与 step 定位。receipt 是到账步，at 是缓冲计入步，own 是本笔对本滚优势的贡献，origins 列出其他潜力分来源。冻结局单列。

## ADR-159 方向偏好与计数复验

仓库根目录执行，保留 ADR-158 final.json、ADR-111 清洗 BC、ADR-144/145 末次、ADR-146 前 13 局和 ADR-147/149 的轨迹、元数据与原有权重。只读取本机记录，使用 CPU 和离线 Wire，不需要游戏。

```powershell
$env:PYTHONPATH="$PWD\python;$PWD;$env:PYTHONPATH"
$py=".\.venv\Scripts\python.exe"
$dir="artifacts/adr159_exploration/recheck_$(Get-Date -Format yyyyMMdd_HHmmss)"
New-Item -ItemType Directory -Path $dir -ErrorAction Stop
& $py -B -X utf8 -m unittest -v tests.test_adr159_exploration tests.test_adr158_potential tests.test_adr146_direction_credit tests.test_adr157_timing *> "$dir/targeted.log"
if ($LASTEXITCODE) { throw "Check targeted.log" }
& $py -B -X utf8 -u scripts/adr159_exploration.py "$dir/final.json" *> "$dir/final.log"
if ($LASTEXITCODE) { throw "Check final.log" }
& $py -B -X utf8 -m unittest discover -s tests -v *> "$dir/full.log"
if ($LASTEXITCODE) { throw "Check full.log" }
```

[报告](../30-reports/adr159-exploration.md)中两批样本的统计在 summary.146 和 summary.147_149。检查 actual.opportunity.n 分别为 409、495。fixed.ADR149_launch.opportunity 中 original.candidate.move 和 history.original.candidate.move 在第二批约为 0.02728、0.07116。counts.coarse.rare 中 n=616、sampled=1。frames 中的 step 对应已执行动作行号，输入是前一行。所有文件哈希均以仓库根目录为基准。

## ADR-160 翻滚方向拆分复验

仓库根目录执行。需要 ADR-159 的 final.json 和其 sources 对应的本机文件。只做 CPU 推理和测试，不需要游戏。脚本按原哈希检查轨迹、权重和上游源码。

```powershell
$env:PYTHONPATH="$PWD\python;$PWD;$env:PYTHONPATH"
$py=".\.venv\Scripts\python.exe"
$dir="artifacts/adr160_split/recheck_$(Get-Date -Format yyyyMMdd_HHmmss)"
New-Item -ItemType Directory -Path $dir -ErrorAction Stop
& $py -B -X utf8 -m unittest -v tests.test_adr159_exploration tests.test_adr160_split tests.test_adr146_direction_credit tests.test_adr157_timing *> "$dir/targeted.log"
if ($LASTEXITCODE) { throw "Check targeted.log" }
& $py -B -X utf8 -u scripts/adr160_split.py "$dir/final.json" *> "$dir/final.log"
if ($LASTEXITCODE) { throw "Check final.log" }
& $py -B -X utf8 -m unittest discover -s tests -v *> "$dir/full.log"
if ($LASTEXITCODE) { throw "Check full.log" }
```

[报告](../30-reports/adr160-split.md)对应 final.json。episodes 逐局记录 error、锁定数和汇总。summary.147_149.historical.turn 的 original、mix25、uniform 共用 377 个需转向机会帧，roll 相同，candidate 分别约 0.00323、0.01234、0.03969。另查 summary.147_149.fixed.ADR149_raw.all 的 det_roll 为 245、146、0。effective 只列出第二批实际有效动作原方向的概率，不代表反事实成功率。

## ADR-161 翻滚方向修正复验

仓库根目录执行。依赖 ADR-160 的 final.json 和其中 sources、scripts 所列本机文件。CPU 离线推理，样本仅用于验证。合成动作的梯度测试不写回权重。

```powershell
$env:PYTHONPATH="$PWD\python;$PWD;$env:PYTHONPATH"
$py=".\.venv\Scripts\python.exe"
$dir="artifacts/adr161_residual/recheck_$(Get-Date -Format yyyyMMdd_HHmmss)"
New-Item -ItemType Directory -Path $dir -ErrorAction Stop
& $py -B -X utf8 -m unittest -v tests.test_adr161_residual tests.test_adr159_exploration tests.test_adr160_split tests.test_adr146_direction_credit tests.test_adr157_timing *> "$dir/targeted.log"
if ($LASTEXITCODE) { throw "Check targeted.log" }
& $py -B -X utf8 -u scripts/adr161_residual.py "$dir/final.json" *> "$dir/final.log"
if ($LASTEXITCODE) { throw "Check final.log" }
& $py -B -X utf8 -m unittest discover -s tests -v *> "$dir/full.log"
if ($LASTEXITCODE) { throw "Check full.log" }
```

[报告](../30-reports/adr161-residual.md)用 summary.147_149.historical.turn 比较需转向的 377 帧，original、raw、t15、t20 的 candidate 约为 0.00323、0.00686、0.01185、0.01643。补充组 local15 在 quiet 与原分布一致。episodes 内含采样复核、逐帧梯度和触发计数。fixed.ADR149_raw 用于核对无锐化的确定性选择。

## ADR-162 空滚扣罚复验

离线读取 ADR-157 终版与原始轨迹。保留历史配置和证据，使用新目录。

```powershell
$env:PYTHONPATH="$PWD\python;$PWD;$env:PYTHONPATH"
$py=".\.venv\Scripts\python.exe"
$dir="artifacts/adr162_idle/recheck_$(Get-Date -Format yyyyMMdd_HHmmss)"
New-Item -ItemType Directory -Path $dir -ErrorAction Stop
& $py -B -X utf8 -m unittest -v tests.test_adr162_idle tests.test_adr157_timing tests.test_adr158_potential tests.test_adr147_settlement *> "$dir/targeted.log"
if ($LASTEXITCODE) { throw "Check targeted.log" }
& $py -B -X utf8 -u scripts/adr162_idle.py "$dir/final.json" *> "$dir/final.log"
if ($LASTEXITCODE) { throw "Check final.log" }
& $py -B -X utf8 -m unittest discover -s tests -v *> "$dir/full.log"
if ($LASTEXITCODE) { throw "Check full.log" }
Get-FileHash "$dir/final.json" -Algorithm SHA256
```

核对[报告](../30-reports/adr162-idle.md)。summary.training.all.arms 中 A、B、C 的净扣次数分别为 1642、1632、1636。C_due.next 为 0.0045125，C.next 为零。rolls.149 中 due/train06 第 856 和 867 步可查跨滚退款。probes 按速度版本分开，不能重复计入 original152。

## ADR-163 独立翻滚方向复验

仅离线，保留 ADR-153 的三局实机通信和 ADR-161 终版依赖。不要对旧训练命令添加新 DLL 白名单。

```powershell
$env:PYTHONPATH="$PWD\python;$PWD;$env:PYTHONPATH"
$py=".\.venv\Scripts\python.exe"
$dir="artifacts/adr163_direction/recheck_$(Get-Date -Format yyyyMMdd_HHmmss)"
New-Item -ItemType Directory -Path $dir -ErrorAction Stop
& $py -B -X utf8 -m unittest -v tests.test_adr163_direction tests.test_adr161_residual tests.test_adr160_split tests.test_adr156_window tests.test_adr154_walk tests.test_adr153_velocity *> "$dir/targeted.log"
if ($LASTEXITCODE) { throw "Check targeted.log" }
& $py -B -X utf8 -u scripts/adr163_direction.py "$dir/final.json" *> "$dir/final.log"
if ($LASTEXITCODE) { throw "Check final.log" }
& $py -B -X utf8 -m unittest discover -s tests -v *> "$dir/full_final.log"
if ($LASTEXITCODE) { throw "Check full_final.log" }
Get-FileHash "$dir/final.json" -Algorithm SHA256
```

对照[报告](../30-reports/adr163-direction.md)中第二批需转向 377 帧。在 summary.147_149.turn.distance 查 candidate 约 0.07168，conditional 约 0.309，path_near 约 0.00125。用 transition 单独核对过渡段。probe 内应有 621 帧、18 次起滚、7 次有效，仅作脚本诊断。

## ADR-164 整局方向更新复验

仅用合成客户端，不开 TCP。脚本读取本机 ADR-153 插件文件核对摘要，使用现有 ADR-149 权重初始化。不要把合成检查点接入实机。

```powershell
$env:PYTHONPATH="$PWD\python;$PWD;$env:PYTHONPATH"
$py=".\.venv\Scripts\python.exe"
$dir="artifacts/adr164_loop/recheck_$(Get-Date -Format yyyyMMdd_HHmmss)"
New-Item -ItemType Directory -Path $dir -ErrorAction Stop
& $py -B -X utf8 -m unittest -v tests.test_adr164_loop tests.test_adr163_direction tests.test_adr161_residual tests.test_adr147_settlement tests.test_adr148_credit *> "$dir/targeted.log"
if ($LASTEXITCODE) { throw "Check targeted.log" }
& $py -B -X utf8 -u scripts/adr164_loop.py "$dir/run" *> "$dir/run.log"
if ($LASTEXITCODE) { throw "Check run.log" }
& $py -B -X utf8 scripts/adr164_gate.py "$dir/run" *> "$dir/gate.log"
if ($LASTEXITCODE) { throw "Check gate.log" }
& $py -B -X utf8 -m unittest discover -s tests -v *> "$dir/full.log"
if ($LASTEXITCODE) { throw "Check full.log" }
```

见[报告](../30-reports/adr164-loop.md)。run/final.json 两组 resumed_identically 为 true，评估无更新，clock、timeout、version 均拒绝。run/gate.json 的 groups.turn 应有 377 帧，其中 blocked 288，feasible 89。合成画面不得当成游戏验收。

## ADR-165 独立翻滚门控复验

从仓库根目录执行。只读本机 DLL、ADR-149 权重、ADR-159 诊断与源轨迹、ADR-164 repeat 摘要。更新只来自合成客户端的新动作。旧版 ADR-164 检查点因源码摘要不同不能直接恢复，冻结组会重新从初始权重复算。

```powershell
$env:PYTHONPATH="$PWD\python;$PWD;$env:PYTHONPATH"
$py=".\.venv\Scripts\python.exe"
$dir="artifacts/adr165_gate/recheck_$(Get-Date -Format yyyyMMdd_HHmmss)"
New-Item -ItemType Directory -Path $dir -ErrorAction Stop
& $py -B -X utf8 -m unittest -v tests.test_adr165_gate tests.test_adr164_loop tests.test_adr163_direction tests.test_adr161_residual tests.test_adr147_settlement tests.test_adr148_credit *> "$dir/targeted.log"
if ($LASTEXITCODE) { throw "Check targeted.log" }
& $py -B -X utf8 -u scripts/adr165_gate.py "$dir/final" *> "$dir/final.log"
if ($LASTEXITCODE) { throw "Check final.log" }
& $py -B -X utf8 -m unittest discover -s tests -v *> "$dir/full.log"
if ($LASTEXITCODE) { throw "Check full.log" }
```

按[报告](../30-reports/adr165-gate.md)检查 final/final.json 中 arms 的四组恢复结果与评估。diagnostics.turn.candidate_ceiling 应为 4，diagnostics.quiet.shifts 的三档选滚分别为 205、1308、5402。请勿把合成结果或人为平移量直接用于游戏。

## ADR-166 双红实机冻结复验

从仓库根目录执行。只读既有记录，核对本机插件和初始权重摘要，离线重放不打开连接。原四局覆盖不足的退出码应与完整复算和末尾错误同时核对。补测单独运行，不覆盖原结果。

```powershell
$env:PYTHONPATH="$PWD\python;$PWD;$env:PYTHONPATH"
$py=".\.venv\Scripts\python.exe"
$dir="artifacts/adr166_frozen/check_20261226_1422"
& $py -B -X utf8 -m unittest -v tests.test_adr166_frozen tests.test_adr165_gate tests.test_adr164_loop tests.test_adr163_direction tests.test_adr161_residual tests.test_adr147_settlement tests.test_adr148_credit
if ($LASTEXITCODE) { throw "Targeted tests failed" }
& $py -B -X utf8 "$dir/verify_prefix.py" "$dir/run/original"
if ($LASTEXITCODE) { throw "Rejection mismatch" }
$check = & $py -B -X utf8 -u scripts/adr166_frozen.py "$dir/retry1" --verify 2>&1
$code = $LASTEXITCODE
$check
if ($code -ne 1 -or "$($check[-1])" -notmatch "ValueError: Incomplete behavioral coverage" -or
    @($check | Where-Object { "$_" -match "^(original|distance|det|sample) " }).Count -ne 4) { throw "Unexpected primary result" }
& $py -B -X utf8 scripts/adr166_coverage.py "$dir/extra" --verify
if ($LASTEXITCODE) { throw "Supplement failed" }
& $py -B -X utf8 -m unittest discover -s tests -v
if ($LASTEXITCODE) { throw "Full tests failed" }
```

已完成的采集命令为 `scripts/adr166_frozen.py <全新目录> --live` 和 `scripts/adr166_coverage.py <另一个全新目录> --live <种子>`，补测种子依次为 16604、16605、16606。前者的训练采样只用于核验，不执行更新。复验旧结果无需再采。参阅[报告](../30-reports/adr166-frozen.md)核对触发步骤及实际付分。

## ADR-167 小批 PPO 复验

从仓库根目录执行。复验不连接游戏，逐组从 ADR-149 回填末次权重和零增量开始，核对采集时的完整配置和原位置。脚本还会核验本机 DLL 摘要。只在临时副本上复算已接纳局的 PPO 更新，与保存的模型和 Adam 状态逐项核对。不要将其他轨迹放入 run 目录。

```powershell
$env:PYTHONPATH="$PWD\python;$PWD;$env:PYTHONPATH"
$py=".\.venv\Scripts\python.exe"
$dir="artifacts/adr167_pilot/check_20261226_1445"
& $py -B -X utf8 -m unittest -v tests.test_adr167_pilot tests.test_adr166_frozen tests.test_adr165_gate tests.test_adr164_loop tests.test_adr163_direction tests.test_adr161_residual tests.test_adr147_settlement tests.test_adr148_credit
if ($LASTEXITCODE) { throw "Targeted tests failed" }
& $py -B -X utf8 -u scripts/adr167_pilot.py "$dir/run" --verify
if ($LASTEXITCODE) { throw "Pilot verification failed" }
$again="$dir/report_$(Get-Date -Format yyyyMMdd_HHmmss).json"
& $py -B -X utf8 scripts/adr167_report.py "$dir/run" $again
if ($LASTEXITCODE) { throw "Read-only analysis failed" }
if ((Get-FileHash $again).Hash -ne (Get-FileHash "$dir/report.json").Hash) { throw "Report mismatch" }
& $py -B -X utf8 -m unittest discover -s tests -v
if ($LASTEXITCODE) { throw "Full tests failed" }
```

[任务单](../20-tasks/adr167-pilot.md)规定了运行顺序与预检。实采用 `scripts/adr167_pilot.py <全新目录> --live`，会控制已运行的游戏并更新独立检查点。只有同一实验中断且已查明原因时才对原目录用 `--resume`，它逐局验证前缀，跳过已通过的更新。已完成的实验不得续写。复验和查看结果均不需要实采。

## ADR-168 方向偏好复验

仓库根目录执行，保留 ADR-166、167 原始证据、权重及对应 DLL 供摘要检查。只读推理，无需启动游戏。[报告](../30-reports/adr168-prior.md)记录具体判据和结果。

```powershell
$env:PYTHONPATH="$PWD\python;$PWD;$env:PYTHONPATH"
$py=".\.venv\Scripts\python.exe"
$dir="artifacts/adr168_prior/check_20261226"
& $py -B -X utf8 -m unittest -v tests.test_adr168_prior tests.test_adr167_pilot tests.test_adr165_gate tests.test_adr160_split
if ($LASTEXITCODE) { throw "Tests failed" }
$again="$dir/verify_$(Get-Date -Format yyyyMMdd_HHmmss).json"
& $py -B -X utf8 scripts/adr168_prior.py $again
if ($LASTEXITCODE) { throw "Analysis failed" }
if ((Get-FileHash $again).Hash -ne (Get-FileHash "$dir/report.json").Hash) { throw "Report mismatch" }
```

## ADR-169 方向分差复验

保留 ADR-166 至 168 本地证据及对应 DLL 与初始权重。离线运行，无需启动游戏。[报告](../30-reports/adr169-margin.md)说明分差定义与对照画面。

```powershell
$env:PYTHONPATH="$PWD\python;$PWD;$env:PYTHONPATH"
$py=".\.venv\Scripts\python.exe"
$dir="artifacts/adr169_margin/check_20261226"
& $py -B -X utf8 -m unittest -v tests.test_adr169_margin tests.test_adr168_prior tests.test_adr167_pilot tests.test_adr165_gate tests.test_adr160_split
if ($LASTEXITCODE) { throw "Tests failed" }
$again="$dir/verify_$(Get-Date -Format yyyyMMdd_HHmmss).json"
& $py -B -X utf8 scripts/adr169_margin.py $again
if ($LASTEXITCODE) { throw "Analysis failed" }
if ((Get-FileHash $again).Hash -ne (Get-FileHash "$dir/report.json").Hash) { throw "Report mismatch" }
```

## ADR-170 权重与位置复验

保留 ADR-166 至 169 原始证据及对应初始模型和 DLL。在仓库根目录运行，无需启动游戏。[报告](../30-reports/adr170-weight.md)区分首轮及探索性追加。下列命令使用新文件名，避免覆盖旧证据。

```powershell
$env:PYTHONPATH="$PWD\python;$PWD;$env:PYTHONPATH"
$py=".\.venv\Scripts\python.exe"
$dir="artifacts/adr170_weight/check_20261226"
& $py -B -X utf8 -m unittest -v tests.test_adr170_weight tests.test_adr169_margin tests.test_adr168_prior tests.test_adr167_pilot tests.test_adr165_gate tests.test_adr160_split
if ($LASTEXITCODE) { throw "Tests failed" }
$again="$dir/verify_$(Get-Date -Format yyyyMMdd_HHmmss)"
& $py -B -X utf8 scripts/adr170_weight.py "$again.json"
if ($LASTEXITCODE -or (Get-FileHash "$again.json").Hash -ne (Get-FileHash "$dir/report.json").Hash) { throw "Weight mismatch" }
& $py -B -X utf8 scripts/adr170_window.py "$again.json" "$again-window.json"
if ($LASTEXITCODE -or (Get-FileHash "$again-window.json").Hash -ne (Get-FileHash "$dir/window.json").Hash) { throw "Window mismatch" }
```

## ADR-171 时机与方向复验

在仓库根目录运行，使用原检查点、ADR-166 至 170 证据与对应初始权重和 DLL。无需连接游戏。计划见[任务单](../20-tasks/adr171-split.md)。只读复验不使用 --live 或 --resume。

```powershell
$env:PYTHONPATH="$PWD\python;$PWD;$env:PYTHONPATH"
$py=".\.venv\Scripts\python.exe"
$dir="artifacts/adr171_split/check_20261226"
& $py -B -X utf8 -m unittest -v tests.test_adr171_report tests.test_adr171_split tests.test_adr170_weight tests.test_adr169_margin tests.test_adr168_prior tests.test_adr167_pilot tests.test_adr165_gate tests.test_adr160_split
if ($LASTEXITCODE) { throw "Tests failed" }
& $py -B -X utf8 -u scripts/adr171_split.py "$dir/run" --verify
if ($LASTEXITCODE) { throw "Replay failed" }
$stamp=Get-Date -Format yyyyMMdd_HHmmss
foreach ($name in 'report','signal','check') {
    $source=if ($name -eq 'check') { 'initial' } else { $name }
    $again="$dir/$name-$stamp.json"
    & $py -B -X utf8 "scripts/adr171_$name.py" "$dir/run" $again
    if ($LASTEXITCODE -or (Get-FileHash $again).Hash -ne (Get-FileHash "$dir/$source.json").Hash) { throw "Mismatch $name" }
}
& $py -B -X utf8 -m unittest discover -s tests -v
if ($LASTEXITCODE) { throw "Full tests failed" }
```

## ADR-173 独立方向复验

[验收](../20-tasks/adr173-direction.md)采用相同的双红房、观测、底模和步行分布。复验需要原 DLL、ADR-149 回填组、固定画面及本轮完整存档。以下仅离线读取，输出写入新目录。

```powershell
$env:PYTHONPATH="$PWD\python;$PWD;$env:PYTHONPATH"
$py=".\.venv\Scripts\python.exe"
$dir="artifacts/adr173_direction/check_20261226"
$again="$dir/recheck_$(Get-Date -Format yyyyMMdd_HHmmss)"
New-Item -ItemType Directory -Path $again -ErrorAction Stop | Out-Null
& $py -B -X utf8 -m unittest tests.test_adr173_direction tests.test_adr173_report -v
if ($LASTEXITCODE) { throw "Tests failed" }
& $py -B -X utf8 -u -m scripts.adr173_direction "$dir/run" --verify
if ($LASTEXITCODE) { throw "Replay failed" }
& $py -B -X utf8 -m scripts.adr173_check "$dir/run" "$again/before.json"
if ($LASTEXITCODE) { throw "Initial check failed" }
& $py -B -X utf8 -m scripts.adr173_report "$dir/run" "$again/report.json"
if ($LASTEXITCODE) { throw "Report failed" }
& $py -B -X utf8 -m scripts.adr173_review $dir "$again/review.html"
if ($LASTEXITCODE) { throw "Review failed" }
& $py -B -X utf8 -m scripts.adr173_cases $dir "$again/cases.json"
if ($LASTEXITCODE) { throw "Case check failed" }
foreach ($name in "before.json","report.json","review.html","cases.json") {
    if ((Get-FileHash "$again/$name").Hash -ne (Get-FileHash "$dir/$name").Hash) { throw "Mismatch $name" }
}
& $py -B -X utf8 scripts/adr172_models.py --output "$dir/models" --check --snapshot
if ($LASTEXITCODE) { throw "Model inventory mismatch" }
```

实机使用独占连接和新目录，`--live` 只用于首次采集，`--resume` 只用于复验通过的未完成日程。脚本不切换前台。人工暂停先核对菜单，恢复后通过一次独立干净软重置让插件接管暂停。按本轮要求核实前台、日志连续两次就绪、原 DLL 与权重。中途失焦或超时先聚焦等待恢复。曾发生拒局时保留原目录，检查失败前缀。运行后禁止修改驱动脚本再复用旧证据。
