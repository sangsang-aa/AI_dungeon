# ADR-104 后台运行与切回卡顿只读排查

## 验收标准

1. 不切前台，不向游戏发指令，不重启或修改游戏配置，不连接训练。记录本机时间、游戏运行时长、私有提交与工作集、系统内存和 GPU 计数器，区分后台快照和切回现场。
2. 复查本次启动日志内训练断开后的死亡重置活动与插件控制流，连续观察同一 PID 的内存变化、CPU 和重置次数，若中途有新连接或重启则分开看。
3. 明确哪些能证实、哪些仍需切回时的证据。区分 ADR-103 时钟异常与用户报告的分钟级停顿。仅作诊断，不修改训练、死亡保护或存档。

## 2026-12-22 排查结果

用户观察到长时间后台运行后切回游戏约三分钟才恢复。本次未切换窗口、未重启、未连接 TCP。以下为后台运行快照，未捕捉切回时段。[原始计数](adr104-background.json)。

### 断开后仍在反复运行固定房

- EtG 进程 21100 于 12 月 21 日 17:39:14 启动。12 月 22 日 09:07:36 读取 BepInEx/LogOutput.log，按 TCP client connected 和 disconnected 逐行分段，累计 4,554 次 death guard reset ok=True。88 次连接中，4,465 次发生在断开到下一次连接或日志末尾之间，1 次在首次连接前。最长一段断开期间有 3,211 次，期间未记录 focus-gained，重置时训练模式均为关。计数不包含 Python 主动发出的重置。
- 同一 PID 在 09:06:12 至 09:07:53 未重连，101 秒内增加 10 次死亡重置和 10 次刷怪，累计 CPU 时间增加 169.17 秒，私有提交增加 24.79 MiB。工作集有所波动并未单调增长。短时样本不能证明内存泄漏或确定增长来自哪个对象。
- Plugin.cs 第 244 行开启 Application.runInBackground。第 464–479、567–574 行处理训练切换，断开后关闭训练模式并恢复时间倍率。第 2168–2187 行玩家死亡保护不依赖训练状态，第 320 行附近 Update 继续消费重置请求。ArenaController.cs 第 711 行 SoftReset 清怪、清弹、回血后再次 Setup。本机配置 DeathGuard=true，Timescale=2。训练开关关闭不保证后台战斗已停。

### 内存与渲染

同次排查计数器快照中，整机约 15.11 GiB 物理内存，约 3.02 GiB 可用，系统提交量 39.18 / 45.15 GiB（86.8%），分页文件使用量 7,643 MiB。EtG 私有提交 14.90 GiB，工作集约 1.92 GiB，专用 GPU 内存约 707 MiB、共享约 24 MiB。不能把私有提交和工作集之差直接归为该进程已写入分页文件的字节数。快照时系统页读与页写计数为 0。日志未匹配所查的内存分配失败或图形设备丢失关键词，未取得卡顿当时的分页或 GPU 活动，不能据此排除渲染阻塞。

ADR-103 的 210 ms 是相邻 Unity 帧的游戏时钟推进值，当前证据不足以和三分钟的前台停顿归为同因。建议优先隔离固定训练房在断开期间的活动，保留死亡保护，避免影响普通游戏及手动暂停。另在用户方便切回时对比前后进程私有提交、工作集、系统分页读入、GPU 及游戏日志。无权重、插件、游戏配置或存档改动。

### 复核方法

在相同进程断开期间取两次快照，用死亡重置计数差对照私有提交与累计 CPU 时间。日志持续增长，下面是实时累计值。

```powershell
Get-Process EtG | Select-Object Id,StartTime,PrivateMemorySize64,WorkingSet64,CPU
Get-CimInstance Win32_PerfFormattedData_PerfOS_Memory | Select-Object AvailableMBytes,CommittedBytes,CommitLimit,PagesInputPersec,PagesOutputPersec
$log = Get-Content -Raw 'D:\steam\steamapps\common\Enter the Gungeon\BepInEx\LogOutput.log'
[regex]::Matches($log,'death guard reset ok=True').Count
[regex]::Matches($log.Substring($log.LastIndexOf('TCP client disconnected')),'death guard reset ok=True').Count
```
