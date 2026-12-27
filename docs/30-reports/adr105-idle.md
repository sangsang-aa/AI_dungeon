# ADR-105 固定房断线暂停与资源对照

## 验收标准（先于实现）

1. 仅固定房训练连接断开时请求一次游戏暂停，释放 TCP 输入、训练倍率。保留死亡保护，暂停期间不执行排队死亡或 TCP 重置。只恢复插件自己发起且仍有效的暂停，尊重手动暂停、手动恢复和普通房间。
2. 检查软重置中的房间复用、敌人销毁、弹幕池和静态引用。记录可证实的重复操作与证据缺口，不靠强制 GC 或放宽计时掩盖问题。
3. 低频记录墙钟帧间隔、游戏时间、焦点、GC 与对象计数，外部按 PID 取私有提交、工作集、系统分页及 GPU 数据。保留旧日志及 DLL，Debug 和 Release 构建、离线回归通过后正常重启，禁止强杀或 QuickRestart。
4. 新进程确认 Pilot、20×20、三敌、无逃逸或回退、训练倍率 2。断开观察至少 101 秒，要求无新增死亡重置或刷怪，游戏时钟停止。重连确认观测恢复，软重置正常，再断开复查。区分实际捕捉的焦点切换与长时卡顿推测。
5. 通过后用新目录恢复 ADR-103，维持 200 ms 上限、观测连续和受伤停止规则。出现新实质问题先保留证据并暂停。

## 代码核对

- 旧日志在切回前已记录 4,673 次死亡保护重置。原来断开只解除输入与训练倍率，后台仍在推进游戏。现在仅在 TCP 训练断开、Pilot 确实在固定房且未暂停时调用游戏的 Pause，保存发起暂停的 GameManager。退出房间、加载或自行恢复后放弃所有权。重连只恢复插件暂停。已手动暂停时，需玩家自行恢复才能继续收帧。
- 核对本机反编译的 GameManager.Pause / PauseRaw / ForceUnpause，原生暂停持有 0 倍速并显示菜单。断开时保留已有暂停的倍率，暂停时不消费排队死亡，不处理可能触发 ForceUnpause 的 TCP reset。死亡拦截保持开启。
- EnsureFixedArena 复用固定房，Spawned 每次清空。旧 SoftReset 按房间擦除敌人，Setup 又按 Spawned 清理，TeleportToFixedArena 还会清剩余敌人和弹幕。AIActor.EraseFromExistence 包含伤害与 Destroy，OnDestroy 会移出静态敌人表。现在固定房内只走 Setup 的清理，其他路径从房间移除时同步解除跟踪。保留弹幕池回收和非池对象销毁。旧日志中 after-spawn 数量稳定，未证明敌人或弹幕泄漏，也无法排除其他原生资源持有。
- Diagnostics 开启时每 5 秒及焦点变化时写一条 arena-perf，max_ms 为 Stopwatch 测得的相邻 Update 最大间隔，包含主线程阻塞时间。heap 为托管堆估计，gc 为第 0 代回收计数，enemies 为全楼层静态表数量。外部采样使用进程私有提交和工作集，系统读页和进程缺页是不同口径。

## 复验命令

在唯一游戏进程已进入固定房、没有其他 TCP 客户端且无手动暂停时执行。资源采样和 TCP 检查分别运行，每次使用新路径。

```powershell
.\scripts\build_deploy.ps1 -Configuration Debug -NoDeploy
.\scripts\build_deploy.ps1 -NoDeploy
.\.venv\Scripts\python.exe -B -X utf8 -m unittest discover -s tests
.\scripts\adr105_resources.ps1 -GamePid (Get-Process EtG).Id -OutputPath artifacts\adr105_idle\repeat.csv
.\.venv\Scripts\python.exe -B -u scripts\adr105_idle.py artifacts\adr105_idle\repeat
```

## 2026-12-22 旧进程切回现场

旧插件 PID 21100，未连接 TCP。时间为本机 UTC+8。[采样摘要与原始片段](adr105-idle.json)用 UTC。09:28:54 日志停在 20,081,895 字节，窗口激活超时。09:28:56 至 09:33:38 连续 98 个采样点游戏 GPU 各引擎的最高利用率均为 0%，09:33:41 回到 18%。估计停顿约 4 分 45 秒。没有逐帧录像，此处用 GPU 活动和日志定位时间范围。

| 指标 | 切回前 12 点 | 停顿期间 98 点 |
|---|---:|---:|
| 系统每秒读入页数中位数 | 0 | 60,385 |
| EtG 每秒缺页中位数（含软缺页） | 55 | 5,106.5 |
| EtG GPU 最忙引擎中位数 | 9% | 0% |
| 系统最低可用内存 MiB | 2,568 | 499 |

游戏工作集约 2.09 → 6.28 GiB，私有提交约 15.23 GiB 基本持平。支持切回时内存压力和大量页面重新驻留的判断。系统读页包括文件映射等来源，无法把全部读页归给 EtG 或据此给出游戏分页文件读量。尚未定位长期增长的对象。

恢复写日志后，先有两条 focus-gained（paused=False → True），随后 SENaturalBloomAndDirtyLens.OnRenderImage 请求临时渲染纹理时报 RenderTextureDesc height must be greater than zero。停顿前 0 条，恢复后归档时已有 10,878 条。确认存在渲染故障，但错误记录在停顿后，无法证明它触发了先前的停顿或 ADR-103 超时。窗口检查报 `computer-use request timed out: activate_window`，恢复检查时 `window id 2230532 was not found`，仅能定位 BepInEx 控制台。未关闭控制台或强杀游戏。

本地证据位于 `artifacts/adr105_idle/`，含 previous 下旧 DLL、PDB、启动日志和 refocus.log，old.csv、old_continued.csv、debug.txt、release.txt 和 tests80.txt。旧 DLL SHA256 前缀 171BB124，候选 59E07960，Debug 和 Release 均 0 错 0 警，80 项单测通过。因新渲染异常暂停，未部署，未启动新进程，断开 101 秒实机对照与 PPO 尚未执行。

## 2026-12-22 新进程断开与重连通过

用户结束旧游戏后确认进程和监听端口已释放。旧日志最终 1,952,641,677 字节，含 2,493,625 次纹理高度错误，压缩归档 previous/final.log.gz，解压 SHA256 与原件一致（e93fb69729152bc290ab5686a106ae3cf9b066db94dd10c7cb9d58a9fc696ec2）。部署已构建的 59E07960，校验 DLL 和 PDB 一致。Steam 启动 PID 35216，选 Pilot，大厅按 F4 进入种子 20261108 房间，窗口为 1440×1080。未改游戏配置或存档文件。

[实机记录](adr105-live.json)。初次沙箱连接因 WinError 10013 被拒，空文件保留在 live35216。获准连接后用新目录 verify35216 运行上面的检查。首次连接前仍允许手动游戏，等候期间有 20 次死亡重置。两段连接各 45 帧连续观测，软重置均成功，训练倍率 2，3 血 0 甲、3 敌、20×20、base=(263,6)，无回退与逃逸。

| 断开区间 | 墙钟秒 | 游戏时间首尾相同 | 重置累计首尾相同 | 死亡累计首尾相同 |
|---|---:|---:|---:|---:|
| 首次 | 105.022 | 1662.349 | 21 | 20 |
| 重连后 | 15.002 | 1665.544 | 22 | 20 |

两段均为插件持有的暂停，无新增刷怪。重连时自动恢复。首次暂停内 36 个系统样本的首末私有提交增加 4.81 MiB，CPU 累计增加 98.39 秒，系统读页中位数为 0，GPU 最忙引擎利用率中位数 9%。暂停仍会渲染。旧进程 ADR-104 的 101 秒空闲样本增加 10 次死亡重置、24.79 MiB 私有提交。新样本有焦点且刚启动，旧样本是长时间后台运行，两者无法单独分离重启、焦点与插件改动的影响。新验收日志未出现纹理高度错误，未复测隔夜失焦切回、手动 Esc 或普通房间。

原始证据为 `artifacts/adr105_idle/new.csv` 和 `artifacts/adr105_idle/verify35216/` 下 result.json、full.log、两次观测和分段日志。后续 [ADR-103](adr103-temperature.md) 遇到首个动作确认超时并自动暂停。
