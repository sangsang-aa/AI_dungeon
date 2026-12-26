"""ADR-141 guided roll exploration core (R1 reward, roll_lambda=0).

`guided_decide` mixes the native policy sampler with a geometric guide
(`etg_gym.roll_guide.choose_guided`) that only fires on unlocked, ready,
vulnerable threat frames with a good roll direction. Executed actions always
record the policy's own forward value/logp under the same `sampling` hook used
by `optimize`, so `verify_distribution` holds and PPO importance ratios start at 1.

This is behavior-guided action selection with policy logp bookkeeping (not pure
on-policy sampling); ADR-141 records this explicitly and guards updates with
EPISODE_KL. Default legacy modules are untouched.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import torch

if __package__:
    from . import adr135_coverage as coverage
    from . import adr135_ppo as joint
else:
    import adr135_coverage as coverage
    import adr135_ppo as joint

from etg_gym.directed import DirectedBuffer, DirectedPolicy, LandingPolicy
from etg_gym.outcome import HORIZON, LONG_HORIZON
from etg_gym.roll_guide import choose_guided

p = joint.p
t = joint.t

ROSTER = 3
HORIZON_180 = LONG_HORIZON
GUIDE_MODE = "match"
FALLBACK_AVOID_PROB = 0.0
STAGE1_P_GUIDE = 0.8
STAGE1_SEED_OFFSET = 14100
STAGE1_EPISODES = (("probe_g01", ROSTER, p.SEED + STAGE1_SEED_OFFSET),
                   ("probe_g02", ROSTER, p.SEED + STAGE1_SEED_OFFSET + 1))
# Stage 2 anneal over train index 0..23: A=0.8, B=0.4, C=0.0 (roll_lambda stays 0).
STAGES = ((0, 8, 0.8), (8, 16, 0.4), (16, 24, 0.0))
TRAIN = 24
SEED_OFFSET = 15000
OUT_ROOT = Path(__file__).resolve().parents[1] / "artifacts/adr141_guided_roll"
EXPECTED_DLL_SHA256 = "d54538208afad7f31c9178e26d26bddbae587039c09de1b3a77d8b0f69d7d5b2"


def schedule(i: int) -> float:
    """Stage 2 training p_guide by zero-based training index."""
    if type(i) is not int or not 0 <= i < TRAIN:
        raise ValueError(f"Invalid training index: {i}")
    for start, end, pg in STAGES:
        if start <= i < end:
            return pg
    raise AssertionError(f"No stage covers index {i}")


def episode_p_guide(name: str, train: bool) -> float:
    if not train:
        return 0.0
    return schedule(int(name.replace("train", "")) - 1)


def plan():
    for i in range(TRAIN + 2):
        train = i < TRAIN
        det = not train and i == TRAIN
        phase = f"train{i+1:02d}" if train else ("det1" if det else "sample1")
        yield "redonly", phase, p.SEED + SEED_OFFSET + i, train, det


def guided_decide(model, x, det, lock, raw, p_guide, guide_mode=GUIDE_MODE,
                  fallback_avoid_prob=FALLBACK_AVOID_PROB, trace=None):
    """Execute guided or native action and return policy (action, value, logp).

    Must be called inside `joint.sampling(model.policy, train, roll_lambda=0)`
    (and outside any extra action_net hook) so logp matches `replay`/`optimize`.
    Consumes torch RNG deterministically from `torch.manual_seed(seed)`.
    """
    if not 0.0 <= float(p_guide) <= 1.0:
        raise ValueError(f"Invalid p_guide: {p_guide}")
    cand = None
    if p_guide > 0.0 and float(torch.rand(1).item()) < p_guide:
        cand = choose_guided(raw, lock, guide_mode=guide_mode,
                             fallback_avoid_prob=fallback_avoid_prob)
    if cand is not None:
        move, button, tag = cand
        if lock != 0 or move == 0 or button != 1:
            raise RuntimeError(f"Guide violated controller constraints: {cand}, lock={lock}")
        a = [int(move), int(button)]
        obs = torch.from_numpy(np.asarray(x[None], dtype=np.float32))
        with model.policy.locked([int(lock)]):
            v, lp, _ = model.policy.evaluate_actions(obs, torch.tensor([a], dtype=torch.long))
        value, logp = float(v.item()), float(lp.item())
        if not np.isfinite([value, logp]).all():
            raise ValueError("Nonfinite policy output")
    else:
        tag = "native"
        a, value, logp = joint.decision(model, x, det, lock)
    if trace is not None:
        trace.append(tag)
    return a, value, logp


def guided_capture(folder, name, model, seed, det, train, bonus, *, roster=ROSTER,
                   horizon=HORIZON_180, p_guide=STAGE1_P_GUIDE, guide_mode=GUIDE_MODE,
                   fallback_avoid_prob=FALLBACK_AVOID_PROB,
                   effective_bonus=0.02, effective_max_paid=5):
    if not isinstance(model.policy, (DirectedPolicy, LandingPolicy)):
        raise ValueError("Guided capture requires a directed policy")
    expected = joint.roster_guids(False, False, roster)
    env = joint.arena(bonus=bonus, directed=True, landing=True,
                      roster=roster, horizon=horizon, attempt_bonus=0.0,
                      effective_bonus=effective_bonus,
                      effective_max_paid=effective_max_paid)
    try:
        def decide_fn(m, obs, d, lock):
            return guided_decide(m, obs, d, lock, env.unwrapped.base.last_raw_obs,
                                 p_guide, guide_mode, fallback_avoid_prob)

        model.policy.set_training_mode(False)
        with joint.sampling(model.policy, train, 0.0):
            joint.decision(model, np.zeros(model.observation_space.shape, dtype=np.float32), det)
            p.collect(folder, name, env, model, seed, det=det, decide=decide_fn,
                      buffer_lock=True, expected_enemy_guids=expected,
                      max_steps=joint.step_cap(horizon))
    finally:
        env.close()


def guided_replay(folder, name, model, seed, det, train, bonus, *, roster=ROSTER,
                  horizon=HORIZON_180, p_guide=STAGE1_P_GUIDE, guide_mode=GUIDE_MODE,
                  fallback_avoid_prob=FALLBACK_AVOID_PROB,
                  effective_bonus=0.02, effective_max_paid=5):
    """Exact Wire replay with guided_decide, reward audit and joint verify_distribution."""
    rows = p.read_rows(folder / (name + ".jsonl"))
    wire = joint.Wire(p.read_rows(folder / (name + ".wire.jsonl")))
    directed = isinstance(model.policy, DirectedPolicy)
    landing = isinstance(model.policy, LandingPolicy)
    expected = joint.roster_guids(False, False, roster)
    horizon = HORIZON if horizon is None else float(horizon)
    env = joint.arena(wire, bonus=bonus, directed=directed, landing=landing,
                      roster=roster, horizon=horizon, attempt_bonus=0.0,
                      effective_bonus=effective_bonus,
                      effective_max_paid=effective_max_paid)
    locks = []
    trace = []
    torch.manual_seed(seed)
    model.policy.set_training_mode(False)
    try:
        with joint.sampling(model.policy, train, 0.0):
            x, info = env.reset()
            assert rows[0]["action"] is None and not rows[0]["reward"]
            total = survival = credit = loss = 0.
            for i, r in enumerate(rows):
                if i:
                    lock = env.env.lock if directed else 0
                    locks.append(lock)
                    raw_now = env.unwrapped.base.last_raw_obs
                    assert raw_now == rows[i - 1]["raw"]
                    a, value, lp = guided_decide(model, x, det, lock, raw_now, p_guide,
                                                guide_mode, fallback_avoid_prob, trace=trace)
                    assert (a, value, lp) == (r["action"], r["value"], r["logp"]), (i, a, r["action"])
                    x, reward, done, trunc, info = env.step(a)
                    assert reward == r["reward"] and not trunc and done == r["terminated"]
                    total += reward
                    survival += info["survival_reward"]
                    credit += info["candidate_bonus"]
                    loss += info["damage_taken"]
                    seconds = min(horizon, r["raw"]["time"] - rows[0]["raw"]["time"])
                    death = r["raw"]["events"]["death_count"] > rows[0]["raw"]["events"]["death_count"]
                    assert abs(survival - (.1 * seconds - loss - 3 * death)) < 1e-7
                    assert abs(total - survival - (credit if bonus else 0.)) < 1e-7
                p.frame_ok(r["raw"], expected_enemy_guids=expected)
                assert r["raw"] == env.unwrapped.base.last_raw_obs and r["seq"] == wire.seq
                assert info == r["info"] and not r["truncated"]
                np.testing.assert_array_equal(x, r["obs"])
            wire.finish()
    finally:
        env.close()
    if not directed:
        raise ValueError("guided_replay requires a directed policy")
    buf, gae = joint.build_buffer(model, rows, buffer_type=DirectedBuffer)
    if directed:
        buf.bind(model.policy, locks)
    a = torch.tensor([r["action"] for r in rows[1:]])
    np.testing.assert_array_equal(buf.actions[:, 0], a.numpy())
    x = torch.from_numpy(buf.observations[:, 0])
    from etg_gym.roll_prediction import roll_features
    expanded = t.expand(torch.cat((x[..., :16], x[..., 64:65]), -1), [len(x)])  # noqa: F821
    if landing:
        geo = np.stack([roll_features(r["raw"]) for r in rows[:-1]])
        expanded = torch.cat((expanded, torch.from_numpy(geo)), -1)
    torch.testing.assert_close(x, expanded, rtol=0, atol=0)
    # Use native rows=None branch: checks entropy and lp vs hand-computed joint logp (1e-5).
    # Single-row forward (batch=1 GEMV) vs batched evaluate_actions (batch=N GEMM) differ by
    # ~1.2e-5 after sharp move mixture; per-step 0-tolerance logp/value equality is already
    # asserted above. Explicitly keep value check (1e-5) and guard |lp-stored| < 1e-3.
    err = joint.verify_distribution(model.policy, x, a, train, None, torch.tensor(locks),
                                    roll_lambda=0.0)
    lk = torch.tensor(locks)
    with torch.no_grad(), joint.sampling(model.policy, train, 0.0), model.policy.locked(lk):
        vb, lpb, _ = model.policy.evaluate_actions(x, a)
    stored_v = torch.tensor([r["value"] for r in rows[1:]])
    stored_lp = torch.tensor([r["logp"] for r in rows[1:]])
    torch.testing.assert_close(vb.flatten(), stored_v, atol=1e-5, rtol=0)
    batch_logp_abs_err = float((lpb - stored_lp).abs().max())
    if not batch_logp_abs_err < 1e-3:
        raise ValueError(f"Batch vs single logp mismatch too large: {batch_logp_abs_err}")
    # Keep stats["joint_error"] on the exact legacy formula (max of the three terms)
    # so historical saved records verify byte-identically.
    mv, rl = joint.probabilities(model.policy, x, train, 0.0)
    jp = mv[:, :, None] * rl
    with joint.sampling(model.policy, train, 0.0):
        jp[:, 0, 0] = mv[:, 0]
        jp[:, 0, 1] = 0
        lk_m = lk != 0
        jp[lk_m] = 0
        jp[lk_m, lk[lk_m], 0] = 1
        expected_lp = jp[torch.arange(len(x)), a[:, 0], a[:, 1]].log()
    err = max(err, float((stored_lp - expected_lp).abs().max()),
              float(((lpb - stored_lp).exp() - 1).abs().max()))
    stats = joint.diagnostics(model, rows, det, horizon=horizon)
    stats.update(seed=seed, training=train, deterministic=det, bonus_enabled=bonus,
                 candidate=round(credit, 6), survival=round(survival, 6), gae_error=gae,
                 joint_error=err, p_guide=p_guide,
                 batch_logp_abs_err=batch_logp_abs_err,
                 guide_mode=guide_mode, fallback_avoid_prob=fallback_avoid_prob,
                 guide_trace={k: trace.count(k) for k in ("match", "avoid", "native")})
    return stats, buf


def guided_check_rejection(folder, name, model, seed, *, det=False, mix=True, bonus=False,
                           roster=ROSTER, horizon=HORIZON_180, p_guide=STAGE1_P_GUIDE,
                           guide_mode=GUIDE_MODE, fallback_avoid_prob=FALLBACK_AVOID_PROB,
                           effective_bonus=0.02, effective_max_paid=5):
    def decide_fn(m, x, d, lock, raw):
        return guided_decide(m, x, d, lock, raw, p_guide, guide_mode, fallback_avoid_prob)

    return coverage.check_rejection(
        folder, name, model, seed, det=det, mix=mix, bonus=bonus, roster=roster,
        horizon=horizon, roll_lambda=0.0, attempt_bonus=0.0, decide=decide_fn,
        effective_bonus=effective_bonus, effective_max_paid=effective_max_paid)
