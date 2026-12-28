"""ADR-221 step 1c offline regression. No game connection.

1. Replays ADR-219 and ADR-220 accepted episodes through the OLD feature entry points and the
   frozen ADR-215 A16 model; checks action sequence is identical to choices.pt and old features
   match recorded x.
2. On those fixed-room frames, compares NEW survival-terrain-v1 features (using the real engine
   wall boxes measured in terrain03) against old features: path endpoint differences and per-group
   column change counts. Also verifies 81->65 room-independent columns do not change.
"""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import sys
import time

import numpy as np
import torch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "python"))

from etg_gym import attack_obs, body_obs, course_survival, terrain_obs  # noqa: E402
from etg_gym.course_survival import OFFSETS, PILOT_HIGH, PILOT_LOW, WIDTH  # noqa: E402
from etg_gym.terrain import Terrain  # noqa: E402

MODEL_PATH = ROOT / "artifacts/frozen/adr215-A-update16/update16.pt"
MODEL_SHA = "4629781e3df81eab52ce036408716a110d30ef5c6e9667d513c21df418e50112"
LIVE_TERRAIN = ROOT / "artifacts/adr221_real_rooms/terrain03/obs.json"
GEOM_NAMES = ("early", "mid", "late", "after", "danger", "near", "landing", "wall", "lost",
              "to_center", "is_roll", "is_stop", "invuln", "shot_count")
BODY_FREE = ("dx", "dy", "distance", "approach", "has_history", "observed_approach", "paired", "lock")
BODY_PATH = ("gap", "early", "mid", "end", "vs_stop", "travel", "landing", "overlap",
             "contact_urgency", "closest_change")


def load_model():
    digest = hashlib.sha256(MODEL_PATH.read_bytes()).hexdigest()
    if digest != MODEL_SHA:
        raise ValueError(f"frozen model digest mismatch: {digest}")
    from scripts import adr211_explore as e
    net = e.Explore(e.s.AttackPPO(e.s.Survival()))
    cp = torch.load(MODEL_PATH, weights_only=True, map_location="cpu")
    net.load_state_dict(cp["net"], strict=True)
    net.eval().requires_grad_(False)
    return net


def old_forward(net, raw, prev):
    n = len(raw["room"]["enemies"])
    ctx, geom = course_survival.project(raw, red_count=n)
    z, _ = net.base.course.candidates(ctx[None])
    guns = attack_obs.gun_features(raw, slots=n)[None]
    bodies = body_obs.features(raw, prev, slots=n)[None]
    x = torch.cat((geom, z[0], guns[0].flatten(1), bodies[0].flatten(1)), dim=-1)
    logits, value = net.base(torch.cat((geom[None], net.base.course.actor[:-1](z.contiguous())), dim=-1))
    logits, value = net.combine(logits, value, guns)
    h = torch.cat((bodies, net.body_encoder(bodies)), dim=-1).sum(2)
    logits = logits + net.body_actor(h).squeeze(-1)
    return logits, x


def accepted_episodes():
    out = []
    for label, root in (("ADR-219", ROOT / "artifacts/adr219_retreat/run01"),
                        ("ADR-220", ROOT / "artifacts/adr220_endurance/run01")):
        for acc in sorted(root.rglob("accepted.json")):
            ep = acc.parent / str(json.loads(acc.read_text(encoding="utf-8"))["attempt"])
            if (ep / "choices.pt").exists() and (ep / "wire.jsonl").exists():
                out.append((label, ep))
    return out


def replay_episode(net, ep):
    choices = torch.load(ep / "choices.pt", weights_only=False)
    raws = []
    with (ep / "wire.jsonl").open(encoding="utf-8") as stream:
        for line in stream:
            ev = json.loads(line)
            if ev["kind"] == "recv":
                raws.append(ev["raw"])
    prevs = [None] + raws[:-1]
    pos = 0
    ack = None  # locked to the accepted episode's reset after choice 0 aligns
    pairs = []  # (raw, prev, choice, logits)
    for ci, c in enumerate(choices):
        found = None
        for j in range(pos, min(len(raws), pos + (400 if ci == 0 else 60))):
            if ack is not None and raws[j].get("reset_ack_seq") != ack:
                break
            try:
                logits, x = old_forward(net, raws[j], None if ci == 0 else prevs[j])
            except ValueError:
                continue
            if torch.allclose(x, c["x"], atol=1e-4):
                found = (j, logits, float((x - c["x"]).abs().max()))
                break
        if found is None:
            raise ValueError(f"{ep}: failed to align choice {ci} of {len(choices)}")
        j, logits, max_x_err = found
        ack = raws[j].get("reset_ack_seq")
        if c.get("button"):
            logits = logits.clone()
            logits[:, 9:] = -torch.inf
        a_hat = int(logits.argmax())
        pairs.append((raws[j], None if ci == 0 else prevs[j], c, max_x_err, a_hat))
        pos = j + 1
    return pairs


def slot_align(b_old, b_new):
    """Permute body slots of b_new to match b_old by nearest unrounded room-independent (dx, dy).

    Needed only for per-enemy comparison in this report: the policy sums body encoder outputs
    over slots, so canonical slot order inside body_features never changes model scores.
    """
    keys = np.array([[float(b_old[0, s, 0]), float(b_old[0, s, 1])] for s in range(b_old.shape[1])])
    keys_n = np.array([[float(b_new[0, s, 0]), float(b_new[0, s, 1])] for s in range(b_new.shape[1])])
    perm = []
    used = set()
    for k in keys:
        order = np.argsort(((keys_n - k) ** 2).sum(1))
        pick = next(int(j) for j in order if int(j) not in used)
        used.add(pick)
        perm.append(pick)
    return b_new[:, perm]


def compare_frame(raw, prev, ring_boxes):
    n = len(raw["room"]["enemies"])
    raw_new = dict(raw, room=dict(raw["room"], wall_boxes=ring_boxes, pits=[]))
    t = Terrain.from_raw(raw_new)
    ctx_o, geom_o = course_survival.project(raw, red_count=n)
    guns_o = attack_obs.gun_features(raw, slots=n)
    bodies_o = body_obs.features(raw, prev, slots=n)
    ctx_n, geom_n = terrain_obs.project(raw_new, t)
    guns_n = terrain_obs.gun_features(raw_new, t)
    bodies_n = terrain_obs.body_features(raw_new, prev, t)

    pos = np.array([raw["player"]["x"] - raw["room"]["base_x"], raw["player"]["y"] - raw["room"]["base_y"]])
    end_old = np.clip(pos + OFFSETS[:, 20], PILOT_LOW, PILOT_HIGH)
    end_new = t.walk(pos)[:, 20]
    end_dist = np.linalg.norm(end_new - end_old, axis=-1)

    b_new_aligned = slot_align(bodies_o.numpy(), bodies_n.numpy())
    guns_n_np = guns_n.numpy()
    gun_diff = np.abs(guns_n_np - guns_o.numpy()) > 1e-5
    body_diff = np.abs(b_new_aligned - bodies_o.numpy()) > 1e-5
    geom_diff = (np.abs(geom_n.numpy() - geom_o.numpy()) > 1e-5)
    ctx_diff = int((torch.abs(ctx_n - ctx_o) > 1e-6).sum())
    return dict(
        n=n, end_dist=end_dist, ctx_diff=ctx_diff, geom_diff=geom_diff,
        geom_abs=np.abs(geom_n.numpy() - geom_o.numpy()),
        gun_diff=gun_diff, body_diff=body_diff,
        to_center_diff=bool(geom_diff[:, 9].any()),
        old_wall=geom_o[:, 7].numpy(), new_wall=geom_n[:, 7].numpy(),
        old_lost=geom_o[:, 8].numpy(), new_lost=geom_n[:, 8].numpy(),
    )


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--max-frames", type=int, default=1200)
    ap.add_argument("--out", default=str(ROOT / "artifacts/adr221_real_rooms/regression"))
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    t0 = time.time()
    net = load_model()
    eps = accepted_episodes()
    by_group = {}
    total_choices = total_mismatch = max_x_err = 0
    sample_pool = []
    for label, ep in eps:
        pairs = replay_episode(net, ep)
        mism = sum(1 for _, _, c, _, a_hat in pairs if a_hat != c["a"])
        err = max((e for _, _, _, e, _ in pairs), default=0.0)
        total_choices += len(pairs)
        total_mismatch += mism
        max_x_err = max(max_x_err, err)
        g = by_group.setdefault(label, dict(episodes=0, decisions=0, action_mismatches=0))
        g["episodes"] += 1
        g["decisions"] += len(pairs)
        g["action_mismatches"] += mism
        print(f"{label} {ep.parent.relative_to(ROOT / 'artifacts')} n={len(pairs)} mismatch={mism} max_x_err={err:.2e}", flush=True)
        sample_pool.extend((raw, prev) for raw, prev, _, _, _ in pairs[::max(1, len(pairs) // 120)])

    ring = json.loads(LIVE_TERRAIN.read_text(encoding="utf-8"))["room"]["wall_boxes"]
    sample_pool = sample_pool[:args.max_frames]
    cmp_rows = [compare_frame(raw, prev, ring) for raw, prev in sample_pool]
    all_end = np.concatenate([r["end_dist"] for r in cmp_rows])
    n3_rows = [r for r in cmp_rows if r["n"] == 3]

    # Column-level change counts (slot-aligned for body) on n=3 frames for 132-column layout.
    col_changed = np.zeros(132, dtype=int)
    for r in n3_rows:
        g, gun, b = r["geom_diff"], r["gun_diff"], r["body_diff"]
        gun_flat = gun.reshape(17, -1)
        b_flat = b.reshape(17, -1)
        row = np.column_stack((g, np.zeros((17, 16), dtype=bool), gun_flat, b_flat))
        col_changed += row.sum(0)

    summary = dict(
        old_replay=dict(episodes=len(eps), decisions=total_choices, action_mismatches=total_mismatch,
                        max_x_abs_err=max_x_err, by_group=by_group, passed=(total_mismatch == 0)),
        fixed_room_comparison=dict(
            frames=len(cmp_rows), n3_frames=len(n3_rows), wall_boxes=len(ring),
            endpoint_median=float(np.median(all_end)), endpoint_mean=float(np.mean(all_end)),
            endpoint_p95=float(np.percentile(all_end, 95)), endpoint_max=float(all_end.max()),
            endpoint_by_action_median=[round(float(x), 4) for x in np.median([r["end_dist"] for r in cmp_rows], axis=0)],
            ctx_changed_max=max(r["ctx_diff"] for r in cmp_rows),
            to_center_changed_frames=sum(r["to_center_diff"] for r in cmp_rows),
            changed_values_by_category={
                "room_independent_geom_z_gunfree_bodyfree": int(
                    sum(r["geom_diff"][:, i].sum() for r in cmp_rows for i in (10, 11, 12, 13))
                    + sum(r["gun_diff"][..., i].sum() for r in cmp_rows for i in range(7))
                    + sum(r["body_diff"][..., i].sum() for r in cmp_rows for i in range(len(BODY_FREE)))),
                "geom_clipped_0_to_6": int(sum(r["geom_diff"][:, i].sum() for r in cmp_rows for i in range(7))),
                "geom_fixed_7_8": int(sum(r["geom_diff"][:, i].sum() for r in cmp_rows for i in (7, 8))),
                "gun_clipped": int(sum(r["gun_diff"][..., i].sum() for r in cmp_rows for i in range(7, 15))),
                "body_path_clipped": int(sum(r["body_diff"][..., i].sum() for r in cmp_rows for i in range(7, 17))),
                "body_exits_fixed": int(sum(r["body_diff"][..., 18].sum() for r in cmp_rows)),
            },
        ),
        seconds=round(time.time() - t0, 1),
    )
    summary["fixed_room_comparison"]["passed"] = summary["fixed_room_comparison"]["endpoint_median"] <= 0.1
    summary["passed"] = summary["old_replay"]["passed"] and summary["fixed_room_comparison"]["passed"]
    (out / "report.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")

    lines = [
        "# ADR-221 第一步 1c 离线回归报告", "",
        f"耗时 {summary['seconds']} 秒。特征版本 `{terrain_obs.VERSION}`，宽度 `30+34n`（n=3 为 132）。", "",
        "## 1. 旧入口重放 ADR-219 / ADR-220 已验收录像", "",
        f"- 录像组数：{len(eps)}；决策总数：{total_choices}；动作不一致数：**{total_mismatch}**。",
        f"- 对齐后重算特征与录像 `choices.pt` 中 `x` 的最大绝对差：{max_x_err:.3e}。",
        f"- 判定：{'通过' if summary['old_replay']['passed'] else '不通过（放弃条件触发）'}。", "",
        "## 2. 固定房新旧路径终点对比（使用实机采集的 270 个引擎墙框）", "",
        f"- 对比帧数：{len(cmp_rows)}（其中 n=3 的 {len(n3_rows)} 帧）。",
        f"- 终点差异（17 个动作逐个对比）：中位数 **{summary['fixed_room_comparison']['endpoint_median']:.4f} 格**，"
        f"均值 {summary['fixed_room_comparison']['endpoint_mean']:.4f}，P95 {summary['fixed_room_comparison']['endpoint_p95']:.4f}，"
        f"最大 {summary['fixed_room_comparison']['endpoint_max']:.4f} 格。",
        f"- 判定（中位数 ≤0.1）：{'通过' if summary['fixed_room_comparison']['passed'] else '不通过'}。",
        f"- `ctx`（课程输入）最大变化元素数：{summary['fixed_room_comparison']['ctx_changed_max']}。",
        f"- `to_center` 发生变化的帧数：{summary['fixed_room_comparison']['to_center_changed_frames']}（固定房中心同为 (10,10)，预期为 0）。", "",
        "### 各组变化值数量（全 17 动作累加）", "", "| 列组 | 预期 | 变化值个数 |", "|---|---|---:|",
        *[f"| {k} | {'0（不变）' if 'room_independent' in k else '允许变化'} | {v} |"
          for k, v in summary["fixed_room_comparison"]["changed_values_by_category"].items()], "",
        f"逐列（132 列，n=3 帧）变化计数见 `col_changes_n3.csv`。", "",
    ]
    (out / "report.md").write_text("\n".join(lines), encoding="utf-8")
    csv = ["col,name,group,changed_values_in_n3"]
    for i in range(132):
        if i < 14:
            name, grp = GEOM_NAMES[i], "geom"
        elif i < 30:
            name, grp = f"z_{i-14}", "z"
        elif i < 75:
            name, grp = f"{attack_obs.FIELDS[(i-30) % 15]}", "gun"
        else:
            name, grp = f"{body_obs.FIELDS[(i-75) % 19]}", "body"
        csv.append(f"{i},{name},{grp},{int(col_changed[i])}")
    (out / "col_changes_n3.csv").write_text("\n".join(csv) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=1), flush=True)
    if not summary["passed"]:
        sys.exit(1)


if __name__ == "__main__":
    main()
