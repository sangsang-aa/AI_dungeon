"""ADR-142 stage 0 offline verification (no game connection, never mutates ADR-141 evidence).

1. Default-parameter guided_replay on original ADR-141 episode dirs matches saved *.json byte-exact fields.
2. Builds a NEW copy under artifacts/adr142_symmetric_roll/stage0_<ts>/replay_copies/ whose reward/info
   fields come from real env.step under effective_bonus=0.5, effective_max_paid=None; runs full
   guided_replay (all strict 0-tolerance asserts + verify_distribution) on it and verifies:
   survival unchanged, candidate == 0.5*effective with NO cap, score delta == candidate delta.
3. Rejection replay: default guided_check_rejection on ADR-141 rejected folders; new-reward
   guided_check_rejection verified on a copy with updated prefix reward fields.
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from datetime import datetime
from pathlib import Path

import torch

ROOT_DIR = Path(__file__).resolve().parents[1]
for _entry in (str(ROOT_DIR), str(ROOT_DIR / "python"), str(ROOT_DIR / "scripts")):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

if __package__:
    from . import adr135_ppo as joint
    from . import adr141_guided_roll as g
    from . import adr142_symmetric_short as s142
else:
    import adr135_ppo as joint
    import adr141_guided_roll as g
    import adr142_symmetric_short as s142

OLD_ROOT = ROOT_DIR / "artifacts/adr141_guided_roll/train_20261224_232739/redonly"


def good_dir(name: str) -> Path:
    for d in sorted((OLD_ROOT / name).iterdir()):
        if (d / f"{name}.jsonl").exists() and not (d / "failure.json").exists():
            return d
    raise FileNotFoundError(name)


def pre_model(old_root: Path, name: str):
    if name.startswith("train"):
        idx = int(name.replace("train", ""))
        if idx == 1:
            model, _, _ = joint.initialize(directed=True, landing=True)
            return model
        ckpt = old_root / f"train{idx - 1:02d}.zip"
    else:
        ckpt = old_root / "train24.zip"
    m = joint.p.PPO.load(ckpt, device="cpu")
    m.policy.set_training_mode(False)
    return m


def episode_index(name: str) -> int:
    if name.startswith("train"):
        return int(name.replace("train", "")) - 1
    return 24 if name == "det1" else 25  # plan(): det1 i=24, sample1 i=25


def recompute_copy(src_folder: Path, name: str, model, *, p_guide, det, train, bonus,
                   dst_folder: Path) -> dict:
    """Replay recorded actions through env with NEW reward params; write exact env outputs."""
    rows = g.p.read_rows(src_folder / f"{name}.jsonl")
    wire = g.joint.Wire(g.p.read_rows(src_folder / f"{name}.wire.jsonl"))
    env = g.joint.arena(wire, bonus=bonus, directed=True, landing=True, roster=3,
                        horizon=g.HORIZON_180, attempt_bonus=0.0,
                        effective_bonus=s142.EFFECTIVE_BONUS,
                        effective_max_paid=s142.EFFECTIVE_MAX_PAID)
    out_rows = [dict(rows[0])]
    try:
        x, info = env.reset()
        for i in range(1, len(rows)):
            r = rows[i]
            a = r["action"]
            x, reward, done, trunc, info = env.step(a)
            assert not trunc and done == r["terminated"]
            nr = dict(r)
            nr["reward"] = reward
            nr["info"] = info
            out_rows.append(nr)
        wire.finish()
    finally:
        env.close()
    dst_folder.mkdir(parents=True, exist_ok=True)
    with open(dst_folder / f"{name}.jsonl", "w", encoding="utf-8") as f:
        for r in out_rows:
            f.write(json.dumps(r) + "\n")
    shutil.copyfile(src_folder / f"{name}.wire.jsonl", dst_folder / f"{name}.wire.jsonl")


def main():
    torch.set_num_threads(1)
    root = s142.OUT_ROOT if hasattr(s142, "OUT_ROOT") else ROOT_DIR / "artifacts/adr142_symmetric_roll"
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_root = ROOT_DIR / f"artifacts/adr142_symmetric_roll/stage0_{stamp}"
    out_root.mkdir(parents=True, exist_ok=False)

    checks = []
    # 1) Default compatibility on selected episodes + det1 + rejections (original dirs untouched).
    for name in ("train01", "train06", "train12", "train15", "train24"):
        m = pre_model(OLD_ROOT, name)
        seed = g.p.SEED + g.SEED_OFFSET + episode_index(name)
        pg = g.episode_p_guide(name, True)
        folder = good_dir(name)
        st, _ = g.guided_replay(folder, name, m, seed, False, True, True, p_guide=pg)
        saved = joint.p.load(OLD_ROOT / f"{name}.json")
        for k in ("candidate", "survival", "score", "seconds", "effective", "crossed",
                  "matched", "starts", "joint_error"):
            assert st[k] == saved[k], (name, k)
        m.env.close() if getattr(m, "env", None) is not None else None
        checks.append(dict(kind="default_replay", episode=name, attempt_dir=folder.name, matched_saved=True))

    # 2) New reward replay on copies; verify uncapped 0.5 payments and unchanged survival.
    for name in ("train01", "train06", "train12", "train15"):
        m = pre_model(OLD_ROOT, name)
        seed = g.p.SEED + g.SEED_OFFSET + episode_index(name)
        pg = g.episode_p_guide(name, True)
        src = good_dir(name)
        saved = joint.p.load(OLD_ROOT / f"{name}.json")
        dst = out_root / "replay_copies" / name / "0"
        recompute_copy(src, name, m, p_guide=pg, det=False, train=True, bonus=True, dst_folder=dst)
        st_new, _ = g.guided_replay(dst, name, m, seed, False, True, True, p_guide=pg,
                                    effective_bonus=s142.EFFECTIVE_BONUS,
                                    effective_max_paid=s142.EFFECTIVE_MAX_PAID)
        exp_c = s142.expected_candidate(st_new["effective"])
        assert st_new["candidate"] == exp_c
        assert abs(st_new["candidate"] - st_new["effective"] * 0.5) < 1e-9
        assert st_new["survival"] == saved["survival"]
        assert st_new["crossed"] == saved["crossed"] and st_new["matched"] == saved["matched"]
        assert st_new["effective"] == saved["effective"] and st_new["starts"] == saved["starts"]
        delta_score = round(st_new["score"] - saved["score"], 6)
        delta_c = round(exp_c - saved["candidate"], 6)
        assert abs(delta_score - delta_c) < 1e-5
        print(f"new reward {name}: eff={st_new['effective']}, old_cand={saved['candidate']} -> "
              f"new_cand={st_new['candidate']}, score_delta={delta_score}", flush=True)
        m.env.close() if getattr(m, "env", None) is not None else None
        checks.append(dict(kind="new_reward_replay", episode=name, effective=st_new["effective"],
                           old_candidate=saved["candidate"], new_candidate=st_new["candidate"],
                           survival_unchanged=True, score_delta=delta_score, guided_replay_verified=True))

    # 3) det1 with bonus=False: identical stats regardless of effective_bonus.
    m_det = pre_model(OLD_ROOT, "det1")
    det_seed = g.p.SEED + g.SEED_OFFSET + 24
    d_src = good_dir("det1")
    d_old, _ = g.guided_replay(d_src, "det1", m_det, det_seed, True, False, False, p_guide=0.0)
    d_new, _ = g.guided_replay(d_src, "det1", m_det, det_seed, True, False, False, p_guide=0.0,
                               effective_bonus=0.5, effective_max_paid=None)
    assert d_old == d_new
    m_det.env.close() if getattr(m_det, "env", None) is not None else None
    checks.append(dict(kind="eval_bonus_off_invariant", seconds=d_new["seconds"], score=d_new["score"]))

    # 4) Rejections: default on all 9; new-reward on a copy of one where prefix_cand == 0 (no float drift).
    rej_default = []
    rej_new_tested = []
    for rej_dir in sorted(OLD_ROOT.glob("*/0")):
        if not (rej_dir / "failure.json").exists():
            continue
        rname = rej_dir.parent.name
        rpg = g.episode_p_guide(rname, rname.startswith("train"))
        mm = pre_model(OLD_ROOT, rname)
        seed = g.p.SEED + g.SEED_OFFSET + episode_index(rname)
        is_train = rname.startswith("train")
        reason = g.guided_check_rejection(rej_dir, rname, mm, seed, det=(rname == "det1"),
                                          mix=is_train, bonus=is_train, p_guide=rpg)
        rej_default.append(dict(episode=rname, reason=reason))
        if not rej_new_tested and is_train:
            rows = g.p.read_rows(rej_dir / f"{rname}.jsonl")
            prefix_cand_old = sum(float(r["info"]["candidate_bonus"]) for r in rows[1:])
            # Copy prefix rows and recompute reward/info with new reward params.
            events = g.p.read_rows(rej_dir / f"{rname}.wire.jsonl")
            prefix_seq = rows[-1]["raw"]["seq"]
            prefix = next(i for i, e in enumerate(events) if e["kind"] == "recv"
                          and e["raw"]["seq"] == prefix_seq) + 1
            wire = g.joint.Wire(events[:prefix])
            env = g.joint.arena(wire, bonus=is_train, directed=True, landing=True, roster=3,
                                horizon=g.HORIZON_180, attempt_bonus=0.0,
                                effective_bonus=0.5, effective_max_paid=None)
            dst = out_root / "rejection_copies" / rname / "0"
            dst.mkdir(parents=True, exist_ok=False)
            out_rows = [dict(rows[0])]
            x, info = env.reset()
            for i in range(1, len(rows)):
                r = rows[i]
                x, reward, done, trunc, info = env.step(r["action"])
                assert not trunc and not done
                nr = dict(r)
                nr["reward"], nr["info"] = reward, info
                out_rows.append(nr)
            env.close()
            with open(dst / f"{rname}.jsonl", "w", encoding="utf-8") as f:
                for r in out_rows:
                    f.write(json.dumps(r) + "\n")
            shutil.copyfile(rej_dir / f"{rname}.wire.jsonl", dst / f"{rname}.wire.jsonl")
            shutil.copyfile(rej_dir / "failure.json", dst / "failure.json")
            rn_new = g.guided_check_rejection(dst, rname, mm, seed, det=False, mix=is_train,
                                              bonus=is_train, p_guide=rpg, effective_bonus=0.5,
                                              effective_max_paid=None)
            assert rn_new == reason, (rn_new, reason)
            rej_new_tested.append(dict(episode=rname, reason=rn_new,
                                       old_prefix_cand=round(prefix_cand_old, 6),
                                       new_prefix_cand=round(out_rows[-1]["info"]["candidate_bonus"]
                                                             + sum(o["info"]["candidate_bonus"] for o in out_rows[1:-1]), 6)))
        mm.env.close() if getattr(mm, "env", None) is not None else None

    report = dict(adr=142, stage=0, passed=True, checks=checks,
                  rejections_default=rej_default, rejection_new_reward=rej_new_tested,
                  dll_sha256=joint.t.dll_sha256() if hasattr(joint.t, "dll_sha256") else None)
    live1 = __import__("adr141_guided_live")
    report["dll_sha256"] = live1.check_dll()
    live1.write_json(out_root / "report.json", report)
    print("ADR-142 STAGE 0 SMOKE PASSED:", out_root, flush=True)


if __name__ == "__main__":
    main()
