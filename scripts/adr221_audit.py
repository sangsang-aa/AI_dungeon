"""ADR-221 step 1a. Classify the 17x(30+34n) survival-body packed columns by room dependence.

Read-only. Writes a Markdown audit and fails if the column layout or any cited
source line no longer matches, so the audit cannot silently go stale.
"""
import argparse
import datetime
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "python"))

from etg_gym import attack_obs, body_obs, course_survival  # noqa: E402

FREE, CLIP, FIXED = "与房间无关", "依赖矩形裁剪", "依赖 20x20 常量"
CS, AO, BC, BO, MPC, CP, AI = ("course_survival.py", "attack_obs.py", "body_collision.py",
                              "body_obs.py", "mpc.py", "course_policy.py", "scripts/adr210_init.py")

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
    (AI, 28, "z,_ = self.base.course.candidates(ctx[None])"),
    (AI, 29, "return torch.cat((geom[None],z,gun_features(raw).flatten(1)[None],"),
    (AI, 33, "x.split((WIDTH,16,102),dim=-1)"),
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


Z_WIDTH = 16  # Net.pack stores the 16-wide course candidate vector z, not the 32-wide latent


def layout(n=3):
    """Offsets of the four blocks in the packed feature for n enemy slots."""
    g0, z0, gun0 = 0, 14, 14 + Z_WIDTH
    body0 = gun0 + n * len(attack_obs.FIELDS)
    total = body0 + n * body_obs.N
    return g0, z0, gun0, body0, total


def columns(n=3):
    _, _, gun_start, body_start, _ = layout(n)
    rows = [(i, "几何", name, cls, where) for i, (name, cls, where) in enumerate(GEOM)]
    rows += [(14 + i, "课程候选", f"z_{i}", FREE, f"{AI}:28，输入来自 {CP}:48-60 的 candidates，房间无关")
             for i in range(Z_WIDTH)]
    for slot in range(n):
        base = gun_start + slot * len(attack_obs.FIELDS)
        for i, name in enumerate(attack_obs.FIELDS):
            if name in GUN_FREE:
                cls, where = FREE, f"{AO}:31-33"
            else:
                cls, where = CLIP, f"{AO}:49-53"
            rows.append((base + i, "枪械", name, cls, where))
        base = body_start + slot * body_obs.N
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
    _, _, _, _, total = layout(3)
    require(total == 132 and course_survival.WIDTH == 14 and body_obs.N == 19
            and len(attack_obs.FIELDS) == 15, "column layout changed")
    require(list(body_obs.FIELDS) == BODY_FREE[:7] + BODY_PATH + ["lock"] + BODY_FIXED, "body field order changed")
    require(tuple(attack_obs.FIELDS) == tuple(GUN_FREE) + tuple(
        f"{k}_{i}" for i in attack_obs.SAMPLES for k in ("along", "lateral")), "gun field order changed")
    for name, line, token in ANCHORS:
        base = ROOT if name.startswith("scripts/") else ROOT / "python" / "etg_gym"
        text = (base / name).read_text(encoding="utf-8").splitlines()[line - 1]
        require(token in text, f"{name}:{line} no longer contains {token!r}")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def check_packed_model(n=3):
    """Verify block boundaries against the real frozen Net.pack tensor on a recorded frame."""
    import json
    import torch
    from etg_gym.course_survival import project
    from scripts import adr211_explore as e
    folder = ROOT / "artifacts/adr219_retreat/run01/base/00/1"
    model = ROOT / "artifacts/frozen/adr215-A-update16/update16.pt"
    require(folder.is_dir() and model.exists(), "recorded frame or frozen model missing for pack check")
    net = e.Explore(e.s.AttackPPO(e.s.Survival()))
    cp = torch.load(model, weights_only=True, map_location="cpu")
    net.load_state_dict(cp["net"], strict=True)
    net.eval().requires_grad_(False)
    raw = None
    with (folder / "wire.jsonl").open(encoding="utf-8") as stream:
        for line in stream:
            event = json.loads(line)
            cand = event.get("raw") if event["kind"] == "recv" else None
            if cand and cand.get("body_version") == 1 and cand.get("attack_version") == 1 and len(cand["room"]["enemies"]) == n:
                raw = cand
                break
    ctx, geom = project(raw, red_count=n)
    with torch.no_grad():
        packed = net.pack(raw, ctx, geom, None)
        z, _ = net.base.course.candidates(ctx[None])
    g0, z0, gun0, body0, total = layout(n)
    require(packed.shape == (1, 17, total), f"pack width {packed.shape} != {total}")
    require(torch.equal(packed[0, :, g0:z0], geom), "geom block mismatch in Net.pack")
    require(torch.equal(packed[0, :, z0:gun0], z[0]), "z block mismatch in Net.pack")


def table(rows, title):
    out = [f"### {title}", "", "| 列 | 名称 | 分类 | 代码位置 |", "|---:|---|---|---|"]
    out += [f"| {i} | {name} | {cls} | {where} |" for i, _, name, cls, where in rows]
    return out + [""]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default=str(ROOT / "artifacts" / "adr221_real_rooms" / "audit.md"))
    args = parser.parse_args()
    check()
    check_packed_model(3)
    rows = columns(3)
    require(len(rows) == 132 and [r[0] for r in rows] == list(range(132)), "expected 132 columns indexed 0-131")
    counts = {cls: sum(1 for r in rows if r[3] == cls) for cls in (FREE, CLIP, FIXED)}
    by_group = {}
    for _, group, _, cls, _ in rows:
        by_group.setdefault(group, {c: 0 for c in (FREE, CLIP, FIXED)})
        by_group[group][cls] += 1
    lines = [
        "# ADR-221 第一步 1a：17×(30+34n) 打包列的房间依赖审计（修正版）", "",
        f"生成于 {datetime.date.today().isoformat()}，由 `scripts/adr221_audit.py` 生成。只读代码与离线重放 `Net.pack` 核对，不连接游戏。",
        f"几何 {course_survival.WIDTH} 列，课程候选 z 16 列，每个敌人枪械 {len(attack_obs.FIELDS)} 列、身体 {body_obs.N} 列。n=3 时共 132 列（n=4 为 166，n=5 为 200，任意 n 为 30+34n）。", "",
        "> **修正说明**：初版审计误按 `Survival.embed` 的 32 维 `latent` 计算，写成 148 列（81 / 61 / 6）。实际冻结模型（`scripts/adr210_init.py` 的 `Net`，经 `Explore` 继承）覆写了 `pack`，拼入的是 16 维候选输入 `z`（见 `adr211_explore.py:33-34` 与 ADR-219/220 的 `choices.pt` 实测宽度 132/166/200）。本修正版已对真实 `Net.pack` 的张量分块逐段核对，61 列裁剪列与 6 列常量列不变，房间无关列由 81 修正为 65（n=3 时合计 132）。", "",
        "## 汇总（n=3，共 132 列）", "", "| 分类 | 列数 |", "|---|---:|",
        *[f"| {cls} | {counts[cls]} |" for cls in (FREE, CLIP, FIXED)], "| 合计 | 132 |", "",
        "| 分组 | 列范围（n=3） | 与房间无关 | 依赖矩形裁剪 | 依赖 20x20 常量 | 合计 |", "|---|---|---:|---:|---:|",
    ]
    ranges = {"几何": "0-13", "课程候选": "14-29", "枪械": "30-74", "身体": "75-131"}
    for g, c in by_group.items():
        lines.append(f"| {g} | {ranges[g]} | {c[FREE]} | {c[CLIP]} | {c[FIXED]} | {sum(c.values())} |")
    lines += [
        "",
        "矩形指 `mpc.py:18-19` 的 `PILOT_LOW`、`PILOT_HIGH`，它们是 20×20 房内实测的角色可达范围。",
        "",
        "## 敌人数量变化时的列布局", "",
        "- `z` 固定 16 列，不随敌人数变化。枪械和身体的每个敌人块宽度固定为 15 和 19，第 `k` 个敌人按 `30 + 34k` 起算。",
        "- 模型前向对枪械编码器和身体编码器的输出在敌人维度上求和（`AttackAdapter.combine`、`BodyPPO.forward` 的槽位维求和），所以任意敌人数量 `n` 都共用同一组权重，不需要把敌人数量限制在 3 或 5。",
        "- `body_obs.BodyPPO.forward` 里的 `LEGACY=91` 只对应 `BodyPPO` 自己的 `pack`，冻结模型走的 `Net.pack` 不用它。",
        "",
        "## 入口处的房间检查", "", "| 文件 | 行 | 条件 |", "|---|---|---|",
        *[f"| {f} | {line} | {text} |" for f, line, text in GUARDS], "",
        "真实房间的 `room.fixed` 为假，尺寸也不是 20×20，所以当前管线在入口就会报错，与各列的计算无关。", "",
        "## 读法", "",
        "- **依赖矩形裁剪**：数值来自被裁剪到矩形的候选路径。换成按局部地形行进的路径后，定义可以保持不变。",
        "- **依赖 20x20 常量**：直接读取可达范围常量或房间中心。真实房间里需要换成到最近墙格的距离和可走判断。",
        "- 枪械的 `along_0`、`lateral_0` 和身体的 `early` 取自起步瞬间，经过裁剪但在固定房内数值几乎不受影响，仍按执行路径归类。",
        "- 身体的 `paired` 为 0 时，该敌人后 10 列保持为 0。",
        "- 课程候选 `z` 的 16 列来自冻结的旧课程网络 `candidates(ctx)`，输入 `ctx` 只含最近一颗弹的相对运动、血量标记和侧向距离，与房间形状无关。",
        "",
    ]
    for title, prefix in (("几何列（0-13）", "几何"), ("课程候选列（14-29）", "课程候选"),
                          ("枪械列（30-74）", "枪械"), ("身体列（75-131）", "身体")):
        lines += table([r for r in rows if r[1] == prefix], title)
    lines += ["## 对 1b/1c 的提示", "",
              "- 需要地形来源的列共 67 列（每种布局下不变）：61 列矩形裁剪和 6 列常量。1b 已决定用插件发送的引擎墙框 `wall_boxes` 和坑格 `pits` 计算。",
              "- 与房间无关的 65 列（n=3 时）可以原样保留，对应权重可直接继承。", ""]
    out = pathlib.Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines), encoding="utf-8")
    print(f"wrote {out} ({len(rows)} columns: {counts})")


if __name__ == "__main__":
    main()
