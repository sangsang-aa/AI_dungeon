# ADR-135 恢复移动与翻滚

2026-12-23，分支 `codex/adr135-move-roll`，基线提交 `986fb77`。当前完成文档核对，代码仍为仅移动模式，尚未实机验证翻滚。

**沿用原有的 `MultiDiscrete([9, 2])` 接口。** 第一项是停步或八向移动，第二项是翻滚按钮。目标配置为 `DemoAActionWrapper(base, move_only=False, roll_enabled=True)`，与包装器的默认值一致。

## 原开关和调用路径

| 位置 | 现状 | 恢复翻滚需要核对的内容 |
|---|---|---|
| [DemoAActionWrapper](../../python/etg_gym/wrappers.py) | ADR-055 的 `move_only=True` 把动作空间缩为 `[9,1]`，同时强制禁滚。ADR-053 的 `roll_enabled=False` 可以在 `[9,2]` 下把输出翻滚位置零 | 两个条件都要解除。保留既有 `[0,1]` 的补方向逻辑，并记录实际发出的方向 |
| [早期训练](../../scripts/train_ppo.py)和[评估](../../scripts/eval_ppo.py) | 旧入口分别有 `--move-only` 和评估用的 `--no-roll` | 这些参数只影响对应脚本，不能改变 ADR-134 的动作空间 |
| [Arena](../../scripts/adr085_mpc.py)、[采集](../../scripts/adr099_sync.py)、[回放](../../scripts/adr096_horizon.py) | ADR-134 的外层策略是 `Discrete(9)`。Arena 固定发送 `[move, 0]`，采集和回放另行构造禁滚包装器 | 训练和回放传递同一对动作，逐步核对 TCP 的 `move` 和 `roll`，保留原九动作复验路径 |
| [HorizonArena](../../python/etg_gym/horizon.py) 与 [异常复验](../../scripts/adr131_temporal_ppo.py) | 目前只接受九动作，局中翻滚帧、非 move-only 状态或已发送翻滚都会触发校验失败 | 分模式检查，保留严格重置、动作确认、时序、血量和死亡检查 |
| [策略采样与缓冲区](../../scripts/adr100_episodes.py) 和 [混合概率](../../scripts/adr132_coverage.py) | 当前读取单个动作编号，并按单个分类分布计算概率 | 两个动作分量都要保存。混合采样和 PPO 更新必须使用实际联合概率，验证原分布、采样、回放及重载一致 |
| [游戏插件](../../game/EtgGym/Plugin.cs) | 收到翻滚按钮从 0 到 1 的变化且角色当前未翻滚时，才尝试调用 `ForceStartDodgeRoll` | 持续按住不会逐帧起滚。用 `player.rolling` 的变化核对实机结果 |

## 对照基线

[ADR-134](adr134-512.md) 的 512 局模型只输出移动。正式评估固定房间 100 局均满时，确定性 50 局无伤，原分布采样 36 局无伤。两组长停受伤均为零。真人持续同向时误停 466/2,635，真人等待时误动 496/979。后续还需分别看生存、受伤和模仿表现。这个模型没有翻滚输出，不能直接当双分量策略续训。

## 验收标准

1. **原开关回归。** 在仓库根目录运行 `.\.venv\Scripts\python.exe -B -X utf8 -m unittest discover -s tests -p "test_action_wrapper.py"`，核对开关优先级、补方向和禁滚不引入移动。该测试只验证已有包装器。
2. **新路径离线验证，待实现。** 覆盖全部 18 个输入组合，核对方向和翻滚位，射击、换弹和交互始终为零。验证策略输出、动作记录、联合对数概率、回放和检查点重载。错误回执仍须拒收，ADR-134 保持可复验。
3. **实机短测，待执行。** 检查移动、按下翻滚、持续按住、释放、再次按下以及翻滚后的软重置。分开统计 `requested_roll`、`effective_roll` 和观察到的起滚次数。记录未起滚请求和受伤时刻，确认局首未翻滚且无残留无敌状态。沿用原 60 秒目标、奖励和 200 ms 上限。通过后再评估训练方案。
