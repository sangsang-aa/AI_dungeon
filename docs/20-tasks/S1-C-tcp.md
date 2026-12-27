# S1-C TCP + JSON 最小闭环

> 状态：✅ 完成（2026-11-08；10 分钟稳定性、断线重连、parse_ms 均通过）
> 上游：`docs/00-status/NEXT.md` 任务 3、`docs/20-tasks/S1-plan.md` 验收 C/D
> 本轮不接 Gymnasium / 训练；只做 C# server ↔ Python client。

## 协议（MVP v1）

- 传输：`127.0.0.1:8765`，换行分隔 JSON（每条一行 UTF-8）。
- Client → Server action：

```json
{"seq":1,"move":4,"aim":0,"shoot":0,"roll":0,"reload":0,"interact":0,"client_time":1760000000000}
```

- `move`: 0=idle, 1=N, 2=NE, 3=E, 4=SE, 5=S, 6=SW, 7=W, 8=NW
- `aim`: 0..15（16 方向，0=E，逆时针）
- `shoot`/`roll`/`reload`/`interact`: 0/1
- `seq`: client 自增；`client_time`: Unix ms
- Server → Client obs（每 4 帧）：

```json
{
  "version":1,"seq":10,"frame":1234,"time":12.34,
  "player":{"x":20.25,"y":93.13,"hp":3,"max_hp":3,"rolling":false},
  "room":{"enemies":[{"x":17.25,"y":96.13,"hp":8,"max_hp":8,"guid":"..."}]},
  "projectiles":{"count":0,"enemy":0},
  "last_action_seq":9,
  "last_action_latency_ms":22.4,
  "last_action_parse_ms":0.012
}
```

- `last_action_latency_ms` 当前实现是“server 收到 action → 下一次 obs”的等待（约 22ms，包含每 4 帧发送的帧间隔），**不是纯服务器处理时间**；纯解析耗时看 `last_action_parse_ms`。
- 先不做全量 grid/scalars/rays；S2 再扩展，本轮 `version=1` 保持可扩展。

## 实现

- C#：`game/EtgGym/Net/TcpServer.cs`
  - 后台线程 accept/read/write；主线程每 4 帧读 latest action、应用、发 obs。
  - 断线后重新 accept；`NoDelay`。
- Python：`python/etg_gym/ipc.py` + `scripts/echo_test.py`
  - 连接、收 obs、发随机动作；统计 latency；断线重连。

## 验收标准

- [x] Python 能收到 obs JSON，字段与上面一致。
- [x] Python 发 action 后，游戏内角色有可见反应（移动/翻滚/瞄准；1-1 坐标持续变化）。
- [x] 连续运行 10 分钟不断连（600s / 26981 obs / 0 reconnect）。
- [x] 断开后能重连：连接→断开→1s 后再连接成功；`obs_seq 27207 → 27208`，两次均 `enemies=3`。
- [x] 单步 action 解析耗时 p95 < 5 ms（30s：`server_parse_ms p95=0.000ms max=0.541ms`）。
- [x] 无 F 键依赖（server 随插件启动；TCP 测试未按 F 键）。

## 证据（阶段）

### 5 秒 / 60 秒 echo test（Breach，真实 Pilot）

```text
5s : obs_count=226  reconnects=0  latency p50=22.17 p95=22.67 ms  roundtrip p95=22.61 ms
60s: obs_count=2700 reconnects=0  latency p50=22.12 p95=22.72 ms  roundtrip p95=22.64 ms
player: (21.75,22.6) -> (31.2,16.6)  hp=3/3
```

- `last_action_seq` 正常递增，角色坐标明显变化 → 动作注入可见生效。
- **延迟口径**：22ms 是“action 到达 → 下一次每 4 帧 obs”的等待，包含帧间隔；不是网络/服务器处理耗时。localhost TCP + JSON 处理本身预计 <1ms；S1-C 需要补一个 `parse_ms` 字段单独记录服务器处理时间，不能把 22ms 当作 <5ms 验收通过。
### 10 分钟 / 1-1 固定竞技场（2026-11-08）

```text
duration: 600s
obs_count: 26981
reconnects: 0
enemies: 3（全程）
death guard intercepted/reset: 39/39 ok=True
soft reset hp: 3.0/3.0 prevent=False
roundtrip_ms p50=22.164 p95=22.560 max=72.304
server_latency_ms p50=22.170 p95=22.670 max=8077.140（首条 obs 读到上一个 client 的旧 action，非处理延迟）
TCP client: 2 次（5s 烟测 + 600s 测试），均正常断开；无 Exception
```

- 原始输出：`artifacts/echo_600.log` / `artifacts/echo_600.err`（仅 SyntaxWarning）。
- 游戏侧：`ts=1.00 paused=False focus=True`；39 次死亡拦截后均保持 3 敌，active 子弹清 0，玩家回满血。
- 枪：重置后 `gunParent=GunAttachPoint`、`gunLocal=(-0.2,0.3,0.0)`。
- 60 条 `Tried to spawn a BulletMan(Clone) in an invalid location` 是 Unity 房间原生生成日志噪音；本轮 `roomAll=3`，不影响竞技场。
- 断线重连：`first_connect obs_seq=27207` → close → 1s → `second_connect obs_seq=27208`，两次 `enemies=3`。

### 30 秒 parse_ms（2026-11-08）

```text
obs_count: 1349
reconnects: 0
enemies: 3
server_parse_ms p50=0.000 p95=0.000 max=0.541
last_action_latency_ms p95=22.640（含 4 帧等待）
```

- 首次 obs 的 `last_action_parse_ms=-1`（尚无 action）；之后正常。
- 动作仍生效：位置持续变化、HP 被敌人打到 0 后自动重置。

### 待补

- [ ] 服务器处理 `parse_ms`（把 22ms 与纯处理时间分开）。
- [ ] 运行中断线重连实测（本轮两次连接是烟测/正式测试的独立会话）。
- [ ] 清理 `invalid location` 日志噪音（可选）。
