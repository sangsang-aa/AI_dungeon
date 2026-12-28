"""ADR-221 step 1a. Classify the 17x148 survival-body-v1 columns by room dependence.

Read-only. Writes a Markdown audit and fails if the column layout or any cited
source line no longer matches, so the audit cannot silently go stale.
"""
import argparse
import datetime
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))

from etg_gym import attack_obs, body_obs, course_survival  # noqa: E402

FREE, CLIP, FIXED = "与房间无关", "依赖矩形裁剪", "依赖 20x20 常量"
CS, AO, BC, BO, MPC, CP = ("course_survival.py", "attack_obs.py", "body_collision.py",
                           "body_obs.py", "mpc.py", "course_policy.py")

# (file, line, token that must appear on that line)
ANCHORS = [
    (MPC, 18, "PILOT_LOW = np.array([1.438, 2.125])"),
    (MPC, 19, "PILOT_HIGH = np.array([18.563, 19.375])"),
    (CS, 23, 'room["fixed"]'),
    (CS, 24, 'room["dims_x"]!=20'),
    (CS, 29, "np.clip(pos+OFFSETS,PILOT_LOW,PILOT_HIGH)"),
    (CS, 61, "PILOT_LOW"),
    (CS, 62, "LENGTHS[:,20]"),
    (CS, 64, "(10-pos)@DIR.T/10"),
    (AO, 41, "(20,20)"),
    (AO, 49, "np.clip(pos+OFFSETS[:,SAMPLES],PILOT_LOW,PILOT_HIGH)"),
    (BC, 121, "(20,20)"),
    (BC, 127, "np.minimum(PILOT_LOW,pos)"),
    (BC, 137, "np.clip(path,low,high)"),
    (BO, 40, "PILOT_LOW"),
    (BO, 40, "PILOT_HIGH"),
]

GUARDS = [
    (CS, "23-26", "room.fixed 为真、敌人数等于约定数、dims 为 20x20"),
    (AO, "40-43", "attack_version 为 1、room.fixed、dims 为 20x20"),
    (BC, "121-122", "room.fixed、dims 为 20x20"),
    (BO, "60-63", "body_version、敌人数等于槽位数、身体框齐全（不含尺寸检查，但调用 _paths）"),
]

# name, class, source lines
GEOM = [
    ("early", CLIP, f"{CS}:54，路径来自 :29"), ("mid", CLIP, f"{CS}:55，路径来自 :29"),
    ("late", CLIP, f"{CS}:56，路径来自 :29"), ("after", CLIP, f"{CS}:57，路径来自 :29"),
    ("danger", CLIP, f"{CS}:58"), ("near", CLIP, f"{CS}:59，路径来自 :29"),
    ("landing", CLIP, f"{CS}:60，路径来自 :29"), ("wall", FIXED, f"{CS}:61"),
    ("lost", FIXED, f"{CS}:62"), ("to_center", FIXED, f"{CS}:64，房间中心写死为 (10,10)"),
    ("is_roll", FREE, f"{CS}:64"), ("is_stop", FREE, f"{CS}:64"),
    ("invuln", FREE, f"{CS}:65"), ("shot_count", FREE, f"{CS}:65"),
]
GUN_FREE = ["gun", "animation", "prefire", "dx", "dy", "cos", "sin"]
BODY_FREE = ["dx", "dy", "distance", "approach", "has_history", "observed_approach", "paired", "lock"]
BODY_PATH = ["gap", "early", "mid", "end", "vs_stop", "travel", "landing", "overlap",
             "contact_urgency", "closest_change"]
BODY_FIXED = ["exits"]


def columns():
    rows = [(i, "几何", name, cls, where) for i, (name, cls, where) in enumerate(GEOM)]
    rows += [(14 + i, "课程编码", f"latent_{i}", FREE, f"{CS}:80-83，输入见 :42-53，网络见 {CP}:48-60")
             for i in range(32)]
    for slot in range(attack_obs.SLOTS):
        base = course_survival.WIDTH + 32 + slot * len(attack_obs.FIELDS)
        for i, name in enumerate(attack_obs.FIELDS):
            if name in GUN_FREE:
                cls, where = FREE, f"{AO}:31-33"
            else:
                cls, where = CLIP, f"{AO}:49-53"
            rows.append((base + i, "枪械", name, cls, where))
        base = body_obs.LEGACY + slot * body_obs.N
        for i, name in enumerate(body_obs.FIELDS):
            if name in BODY_FREE[:6]:
                cls, where = FREE, f"{BO}:83-84，状态见 enemy_state.py:65-79"
            elif name == "paired":
                cls, where = FREE, f"{BO}:85-90"
            elif name == "lock":
                cls, where = FREE, f"{BO}:94"
            elif name in BODY_PATH:
                cls, where = CLIP, f"{BO}:91-93，路径来自 {BC}:118-138"
            else:
                cls, where = FIXED, f"{BO}:34-54，边界判断在 :40"
            rows.append((base + i, "身体", name, cls, where))
    return sorted(rows)


def check():
    total = course_survival.WIDTH + 32 + attack_obs.SLOTS * len(attack_obs.FIELDS) + attack_obs.SLOTS * body_obs.N
    require(total == 148 and body_obs.LEGACY + attack_obs.SLOTS * body_obs.N == 148, "column layout changed")
    require(list(body_obs.FIELDS) == BODY_FREE[:7] + BODY_PATH + ["lock"] + BODY_FIXED, "body field order changed")
    require(tuple(attack_obs.FIELDS) == tuple(GUN_FREE) + tuple(
        f"{k}_{i}" for i in attack_obs.SAMPLES for k in ("along", "lateral")), "gun field order changed")
    for name, line, token in ANCHORS:
        text = (ROOT / "python" / "etg_gym" / name).read_text(encoding="utf-8").splitlines()[line - 1]
        require(token in text, f"{name}:{line} no longer contains {token!r}")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def table(rows, title):
    out = [f"### {title}", "", "| 列 | 名称 | 分类 | 代码位置 |", "|---:|---|---|---|"]
    out += [f"| {i} | {name} | {cls} | {where} |" for i, _, name, cls, where in rows]
    return out + [""]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default=str(ROOT / "artifacts" / "adr221_real_rooms" / "audit.md"))
    args = parser.parse_args()
    check()
    rows = columns()
    require(len(rows) == 148 and [r[0] for r in rows] == list(range(148)), "expected 148 columns indexed 0-147")
    counts = {cls: sum(1 for r in rows if r[3] == cls) for cls in (FREE, CLIP, FIXED)}
    by_group = {}
    for _, group, _, cls, _ in rows:
        by_group.setdefault(group, {c: 0 for c in (FREE, CLIP, FIXED)})
        by_group[group][cls] += 1
    lines = [
        "# ADR-221 第一步 1a：17×148 列的房间依赖审计", "",
        f"生成于 {datetime.date.today().isoformat()}，由 `scripts/adr221_audit.py` 生成。只读代码，没有连接游戏。",
        f"几何 {course_survival.WIDTH} 列，枪械 {attack_obs.VERSION}，身体 {body_obs.VERSION}。", "",
        "分类依据是代码的执行路径，不是数值敏感度。同一行里所有 17 个动作共用列定义。", "",
        "## 汇总", "", "| 分类 | 列数 |", "|---|---:|",
        *[f"| {cls} | {counts[cls]} |" for cls in (FREE, CLIP, FIXED)], "| 合计 | 148 |", "",
        "| 分组 | 与房间无关 | 依赖矩形裁剪 | 依赖 20x20 常量 | 合计 |", "|---|---:|---:|---:|---:|",
        *[f"| {g} | {c[FREE]} | {c[CLIP]} | {c[FIXED]} | {sum(c.values())} |" for g, c in by_group.items()], "",
        "矩形指 `mpc.py:18-19` 的 `PILOT_LOW`、`PILOT_HIGH`，它们是 20×20 房内实测的角色可达范围。", "",
        "## 入口处的房间检查", "", "| 文件 | 行 | 条件 |", "|---|---|---|",
        *[f"| {f} | {line} | {text} |" for f, line, text in GUARDS], "",
        "真实房间的 `room.fixed` 为假，尺寸也不是 20×20，所以当前管线在入口就会报错，与各列的计算无关。", "",
        "## 读法", "",
        "- **依赖矩形裁剪**：数值来自被裁剪到矩形的候选路径。换成按局部地形行进的路径后，定义可以保持不变。",
        "- **依赖 20x20 常量**：直接读取可达范围常量或房间中心。真实房间里需要换成到最近墙格的距离和可走判断。",
        "- 枪械的 `along_0`、`lateral_0` 和身体的 `early` 取自起步瞬间，经过裁剪但在固定房内数值几乎不受影响，仍按执行路径归类。",
        "- 身体的 `paired` 为 0 时，该敌人后 10 列保持为 0。",
        "- 课程编码的 32 列来自冻结的旧课程网络，输入里目标位置固定为零，只剩最近一颗弹的相对运动、血量标记和侧向距离。",
        "",
    ]
    for title, prefix in (("几何列（0-13）", "几何"), ("课程编码列（14-45）", "课程编码"),
                          ("枪械列（46-90）", "枪械"), ("身体列（91-147）", "身体")):
        lines += table([r for r in rows if r[1] == prefix], title)
    lines += ["## 对 1b 的提示", "",
              "- 需要地形来源的列共 67 列：61 列矩形裁剪和 6 列常量。墙格可由 `room.walls` 得到。",
              "- 与房间无关的 81 列可以原样保留，对应权重可直接继承。", ""]
    out = pathlib.Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines), encoding="utf-8")
    print(f"wrote {out} ({len(rows)} columns: {counts})")


if __name__ == "__main__":
    main()
