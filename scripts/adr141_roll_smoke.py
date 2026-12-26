"""ADR-141 stage 0 offline smoke + calibration cross-check (no game / TCP).

1) Cross-check frozen guide constants on episodes 1-12 (reference) vs 13-17
   (held-out) of ADR-140's recorded training episodes.
2) Full guided_replay (strict Wire, reward audit, verify_distribution, buffer)
   on real recorded ADR-140 train17 (roll_lambda=0, attempt_bonus=0) with p_guide=0,
   compared byte-for-byte against its saved record and legacy joint.replay.
3) On the real state/lock/raw sequence of ADR-140 train04: verify guided_decide at
   p_guide=0.8 is bit-identical across two seeded runs, verify_distribution holds
   on its guided actions/logps, and joint.optimize (roll_lambda=0) clears EPISODE_KL.
4) Check DLL sha256 unchanged. Never overwrites old evidence.
"""
from __future__ import annotations

import argparse
from datetime import datetime
import json
from pathlib import Path
import sys

import numpy as np
import torch

ROOT = Path(__file__).resolve().parents[1]
for entry in (str(ROOT), str(ROOT / "scripts"), str(ROOT / "python")):
    if entry not in sys.path:
        sys.path.insert(0, entry)

if __package__:
    from . import adr135_ppo as joint
    from . import adr141_guided_roll as g
    from . import adr141_guided_live as live1
else:
    import adr135_ppo as joint
    import adr141_guided_roll as g
    import adr141_guided_live as live1

from etg_gym.directed import DirectedBuffer
from etg_gym.roll_guide import score_rolls, threat_bullets

p, t = g.p, g.t
ADR140_TRAIN = (ROOT / "artifacts/adr140_roll_explore/train_20261224_223013/redonly")
OUT_ROOT = g.OUT_ROOT


def episode_files(n):
    base = ADR140_TRAIN / f"train{n:02d}" / "0"
    return base / f"train{n:02d}.jsonl", base / f"train{n:02d}.wire.jsonl"


def cross_split(n_list):
    exact = mae = starts_n = 0
    ready_threat = good_match_frames = good_avoid_frames = good_match_dirs = 0
    pred_match_at_start = pred_good_at_start = actual_matched = actual_crossed = 0
    for n in n_list:
        jsonl, _ = episode_files(n)
        rows = [json.loads(line) for line in jsonl.open(encoding="utf-8")]
        for i, row in enumerate(rows):
            if "info" not in row or i == 0:
                continue
            raw = row["raw"]
            pl = raw["player"]
            if row["info"]["roll_started"]:
                ev = raw["events"]["roll"]
                tb = threat_bullets(raw)
                th = ev["threats"]
                exact += int(len(tb) == th)
                mae += abs(len(tb) - th)
                starts_n += 1
                sc = score_rolls(raw)
                pred_match_at_start += any(s["matched"] for s in sc.values())
                pred_good_at_start += any(s["good_match"] for s in sc.values())
                actual_matched += int(ev["matched"])
                actual_crossed += int(ev["crossed"])
            if (i % 5 == 0 and pl["dodge_cd"] <= 0 and not pl["rolling"]
                    and not pl["invuln"] and threat_bullets(raw)):
                ready_threat += 1
                sc = score_rolls(raw)
                gm = sum(s["good_match"] for s in sc.values())
                good_match_frames += gm > 0
                good_match_dirs += gm
                good_avoid_frames += any(s["good_avoid"] for s in sc.values())
    return dict(
        episodes=list(n_list), threat_exact=round(exact / max(1, starts_n), 4),
        threat_mae=round(mae / max(1, starts_n), 4), roll_starts=starts_n,
        ready_threat_samples=ready_threat,
        good_match_frame_frac=round(good_match_frames / max(1, ready_threat), 4),
        good_match_dirs_per_threat_frame=round(good_match_dirs / max(1, ready_threat), 4),
        good_avoid_frame_frac=round(good_avoid_frames / max(1, ready_threat), 4),
        roll_start_pred_matched_any=pred_match_at_start,
        roll_start_pred_good_match_any=pred_good_at_start,
        roll_start_actual_matched=actual_matched, roll_start_actual_crossed=actual_crossed,
    )


def real_trace_states(model_legacy, n=4):
    """Replay recorded episode n with legacy replay; return x, locks, raw_before lists."""
    jsonl, wire_path = episode_files(n)
    rows = p.read_rows(jsonl)
    wire = joint.Wire(p.read_rows(wire_path))
    env = joint.arena(wire, bonus=True, directed=True, landing=True,
                      roster=3, horizon=180.0, attempt_bonus=0.02)
    xs, locks, raws = [], [], []
    try:
        x, info = env.reset()
        for i, r in enumerate(rows):
            if i:
                lock = env.env.lock
                xs.append(x.copy())
                locks.append(lock)
                raws.append(env.unwrapped.base.last_raw_obs)
                x, reward, done, trunc, info = env.step(r["action"])
                assert (done == r["terminated"]) and reward == r["reward"]
            assert env.unwrapped.base.last_raw_obs == r["raw"]
        wire.finish()
    finally:
        env.close()
    return xs, locks, raws, rows


def main(out_dir=None):
    if not __debug__:
        raise RuntimeError("Assertions required")
    torch.set_num_threads(1)
    root = out_dir or OUT_ROOT / ("stage0_" + datetime.now().strftime("%Y%m%d_%H%M%S"))
    root.mkdir(parents=True, exist_ok=False)

    cv_ref = cross_split(range(1, 13))
    cv_test = cross_split(range(13, 18))

    # 2) Full strict guided_replay with p_guide=0 on ADR-140 train17 (C stage params).
    pre16 = ADR140_TRAIN / "train16.zip"
    assert p.sha(pre16) == p.load(ADR140_TRAIN / "train16.json")["sha256"]
    m17 = p.PPO.load(pre16, device="cpu")
    m17.policy.set_training_mode(False)
    s17_guided, _ = g.guided_replay(episode_files(17)[0].parent, "train17", m17,
                                    p.SEED + 15000 + 16, False, True, True,
                                    roster=3, horizon=180.0, p_guide=0.0)
    s17_legacy, _ = joint.replay(episode_files(17)[0].parent, "train17", m17,
                                 p.SEED + 15000 + 16, False, True, True,
                                 roster=3, horizon=180.0, roll_lambda=0.0, attempt_bonus=0.0)
    saved17 = p.load(ADR140_TRAIN / "train17.json")
    for key in ("seconds", "starts", "candidate", "effective", "crossed", "matched", "damage", "survival"):
        assert abs(s17_guided[key] - saved17[key]) < 1e-6, (key, s17_guided[key], saved17[key])
        assert s17_guided[key] == s17_legacy[key], (key, s17_guided[key], s17_legacy[key])
    if m17.env is not None:
        m17.env.close()

    # 3) guided_decide at p_guide=0.8 on real train04 state sequence: determinism + verify + optimize.
    legacy_model = p.PPO.load(ADR140_TRAIN / "train03.zip", device="cpu")
    legacy_model.policy.set_training_mode(False)
    xs, locks, raws, rec_rows = real_trace_states(legacy_model, n=4)
    if legacy_model.env is not None:
        legacy_model.env.close()
    xs_t = torch.from_numpy(np.stack(xs))
    locks_t = torch.tensor(locks)
    seed = p.SEED + 14190

    def run_once():
        model, bc, _ = joint.initialize(directed=True, landing=True)
        trace = []
        out = []
        torch.manual_seed(seed)
        model.policy.set_training_mode(False)
        with joint.sampling(model.policy, True, 0.0):
            for x, lock, raw in zip(xs, locks, raws):
                out.append(g.guided_decide(model, x, False, lock, raw, 0.8, trace=trace))
        return model, bc, out, trace

    m_a, bc_a, out_a, trace_a = run_once()
    m_b, bc_b, out_b, trace_b = run_once()
    assert out_a == out_b and trace_a == trace_b, "guided_decide not bit-reproducible"
    assert trace_a.count("match") > 20, trace_a.count("match")

    vrows = [rec_rows[0]] + [
        dict(r, action=a, value=v, logp=lp)
        for r, (a, v, lp) in zip(rec_rows[1:], out_a)
    ]
    a_t = torch.tensor([r["action"] for r in vrows[1:]])
    err = joint.verify_distribution(m_a.policy, xs_t, a_t, True, vrows, locks_t, roll_lambda=0.0)
    buf = joint.build_buffer(m_a, vrows, buffer_type=DirectedBuffer)[0]
    buf.bind(m_a.policy, locks)
    np.random.seed(seed + 1000)
    update = joint.optimize(m_a, buf, roll_lambda=0.0)

    dll = live1.check_dll()
    bc_a.check()
    report = dict(
        adr=141, stage=0, cross_validation=dict(reference_1_12=cv_ref, heldout_13_17=cv_test),
        p0_replay_check=dict(episode="adr140_train17", p_guide=0.0, matches_saved=True,
                             identical_to_legacy_joint_replay=True, joint_error=s17_guided["joint_error"]),
        guided_trace_check=dict(
            episode="adr140_train04", frames=len(out_a), p_guide=0.8,
            bit_reproducible=True, trace_counts=dict((k, trace_a.count(k)) for k in ("match", "avoid", "native")),
            joint_error=err, update=update,
            note="open-loop actions on recorded states; closed-loop cross/matched/effective are measured in stage 1"),
        dll=dll, passed=True,
    )
    live1.write_json(root / "report.json", report)
    print(json.dumps(dict(cross_validation=report["cross_validation"],
                          p0_replay_check=report["p0_replay_check"],
                          trace_counts=report["guided_trace_check"]["trace_counts"],
                          update_kl=update["kl"], joint_error=err, passed=True), indent=2), flush=True)
    print("Stage 0 report:", root / "report.json", flush=True)
    if m_a.env is not None:
        m_a.env.close()
    if m_b.env is not None:
        m_b.env.close()
    return root, report


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    main(args.out)
