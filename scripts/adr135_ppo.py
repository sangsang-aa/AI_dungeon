"""One isolated joint PPO update followed by two frozen checks, with full replay."""
import argparse
from contextlib import contextmanager
from itertools import product
import math
from pathlib import Path

import numpy as np
import torch
from stable_baselines3.common.buffers import RolloutBuffer

if __package__:
    from . import adr134_long as prior
    from .adr100_episodes import build_buffer
    from .adr135_roll_env import Wire, arena, replay_probe
else:
    import adr134_long as prior
    from adr100_episodes import build_buffer
    from adr135_roll_env import Wire, arena, replay_probe

from etg_gym.dodge import BONUS, MAX_PAID, LANDING_CHECK
from etg_gym.env import BULLET_KIN_ROSTER, MIXED_ROSTER, RED_SHOTGUN_ROSTER, TWO_RED_ROSTER
from etg_gym.directed import DirectedBuffer, DirectedPolicy, LandingPolicy, LandingScores
from etg_gym.outcome import HORIZON
from etg_gym.roll_prediction import PROFILE, roll_features

p, t, c = prior.p, prior.t, prior.c
ROLL_PRIOR = .01
PARAMS = dict(p.PARAMS, learning_rate=prior.m.LR)
PROBES = ("223820", "224040", "224306", "224447")


@torch.no_grad()
def initialize(roll_prior=ROLL_PRIOR, *, directed=False, landing=False):
    if not 0 < roll_prior < 1:
        raise ValueError("Roll probability must lie strictly between zero and one")
    torch.set_num_threads(1)
    bc = p.FrozenBC()
    policy_type = LandingPolicy if landing else DirectedPolicy if directed else "MlpPolicy"
    model = p.PPO(policy_type, arena(directed=directed, landing=landing),
                  device="cpu", seed=p.SEED, n_steps=512, **PARAMS,
                  policy_kwargs=dict(features_extractor_class=LandingScores if landing else p.DirectionScores,
                                     share_features_extractor=False, ortho_init=False, net_arch=[],
                                     features_extractor_kwargs=dict(fixed_penalty=False),
                                     optimizer_kwargs=dict(eps=1e-5)))
    model.set_logger(p.Logger(None, []))
    policy = model.policy
    actor = bc.bc.policy.pi_features_extractor.state_dict()
    extra = model.observation_space.shape[-1] - 16
    actor["score.0.weight"] = torch.nn.functional.pad(actor["score.0.weight"], (0, extra))
    policy.pi_features_extractor.load_state_dict(actor)
    head = policy.action_net
    head.weight.zero_()
    head.weight[:9, :9].copy_(bc.bc.policy.action_net.weight)
    head.bias[:9].copy_(bc.bc.policy.action_net.bias)
    odds = math.log(roll_prior/(1.-roll_prior))
    if landing:
        head.bias[9:].fill_(odds)
    else:
        head.bias[9:] = torch.tensor([0., odds])
    policy.set_training_mode(False)
    assert not model.num_timesteps and not policy.optimizer.state
    assert policy.pi_features_extractor is not policy.vf_features_extractor
    assert all(v.requires_grad for v in policy.parameters())
    bc.check()
    setup = dict(bc=bc.digest, lags=list(t.LAGS), seed=p.SEED, sb3=p.sb3_version, params=PARAMS,
                 roll_prior=roll_prior, candidate=BONUS, cap=BONUS*MAX_PAID, landing_s=LANDING_CHECK,
                 kl_limit=p.EPISODE_KL, parameters=sum(v.numel() for v in policy.parameters()))
    if directed:
        setup["directed"] = True
    if landing:
        setup["landing_profile"] = PROFILE
    return model, bc, setup


@contextmanager
def sampling(policy, mix, roll_lambda=0.0):
    if not 0. <= roll_lambda < 1.:
        raise ValueError("Invalid roll_lambda")
    if not mix:
        yield
        return

    def transform(module, inputs, z):
        if roll_lambda:
            # ADR-140: mix only the 8 conditional log-odds of LandingPolicy with uniform 0.5.
            if z.shape[1] != 17:
                raise ValueError("Roll exploration mixture requires 8 conditional log-odds")
            q1 = (1. - roll_lambda)*torch.sigmoid(z[:, 9:]) + .5*roll_lambda
            return torch.cat((c.mixture(z[:, :9]), torch.logit(q1)), -1)
        return torch.cat((c.mixture(z[:, :9]), z[:, 9:]), -1)

    handle = policy.action_net.register_forward_hook(transform)
    try:
        yield
    finally:
        handle.remove()


@torch.no_grad()
def decision(model, x, det, lock=0):
    if isinstance(model.policy, DirectedPolicy):
        with model.policy.locked([lock]):
            return _decision(model, x, det)
    return _decision(model, x, det)


def _decision(model, x, det):
    a, value, logp = model.policy(torch.from_numpy(x[None]), deterministic=det)
    if not np.isfinite([value.item(), logp.item()]).all():
        raise ValueError("Nonfinite policy output")
    return a[0].tolist(), value.item(), logp.item()


@torch.no_grad()
def probabilities(policy, x, mix, roll_lambda=0.0):
    if not 0. <= roll_lambda < 1.:
        raise ValueError("Invalid roll_lambda")
    move, roll = [dist.logits.double().softmax(-1) for dist in policy.get_distribution(x).distribution]
    if mix:
        sharp = move.pow(6)
        move = .25*move + .75*sharp / sharp.sum(-1, keepdim=True)
        if roll_lambda:
            if roll.ndim != 3:
                raise ValueError("Roll exploration requires conditional roll distribution")
            roll = (1. - roll_lambda)*roll + .5*roll_lambda
    return move, roll


@torch.no_grad()
def verify_distribution(policy, x, actions, mix, rows=None, locks=None, roll_lambda=0.0):
    move, roll = probabilities(policy, x, mix, roll_lambda)
    joint = move[:, :, None] * (roll if roll.ndim == 3 else roll[:, None, :])
    expected = joint[torch.arange(len(x)), actions[:, 0], actions[:, 1]].log()
    with sampling(policy, mix, roll_lambda):
        if isinstance(policy, DirectedPolicy):
            if locks is None:
                raise ValueError("Missing controller state")
            joint[:, 0, 0] = move[:, 0]
            joint[:, 0, 1] = 0
            locked = locks != 0
            joint[locked] = 0
            joint[locked, locks[locked], 0] = 1
            expected = joint[torch.arange(len(x)), actions[:, 0], actions[:, 1]].log()
            with policy.locked(locks):
                v, lp, entropy = policy.evaluate_actions(x, actions)
        else:
            v, lp, entropy = policy.evaluate_actions(x, actions)
    torch.testing.assert_close(entropy.double(), -torch.special.xlogy(joint, joint).sum((1, 2)),
                               atol=1e-5, rtol=0)
    error = float((lp-expected).abs().max())
    if rows is not None:
        stored = torch.tensor([r["logp"] for r in rows[1:]])
        torch.testing.assert_close(v.flatten(), torch.tensor([r["value"] for r in rows[1:]]),
                                   atol=1e-5, rtol=0)
        error = max(error, float((stored-expected).abs().max()), float(((lp-stored).exp()-1).abs().max()))
    if not error < 1e-5:
        raise ValueError(f"Joint probability mismatch: {error}")
    return error


def bonus_signal(model, rows, obs, difference):
    """Isolate the bonus contribution with zero baseline. Never train on scripted probes."""
    start, = [i for i, r in enumerate(rows[1:]) if r["action"][1]]
    paid, = np.flatnonzero(difference)
    assert paid > start and abs(difference[paid] - BONUS) < 1e-9
    buf = RolloutBuffer(len(difference), model.observation_space, model.action_space,
                        device="cpu", gamma=model.gamma, gae_lambda=model.gae_lambda)
    for i, (r, delta) in enumerate(zip(rows[1:], difference, strict=True)):
        buf.add(obs[i], np.array([r["action"]]), np.array([delta]), np.array([i == 0]),
                torch.zeros(1), torch.zeros(1))
    buf.compute_returns_and_advantage(torch.zeros(1), np.array([True]))
    signal = float(buf.advantages[start, 0])
    assert abs(signal - BONUS*(model.gamma*model.gae_lambda)**(paid-start)) < 1e-7
    return int(paid-start), signal


def preflight():
    model, bc, setup = initialize()
    episodes = steps = paid = 0
    inputs = []
    signals = []
    try:
        for stamp in PROBES:
            root = p.ROOT / "artifacts/adr135_dodge" / ("20261223_" + stamp)
            for rows, saved in zip(p.read_rows(root/"session.jsonl"),
                                   p.load(root/"summary.json")["results"], strict=True):
                x, base, candidate = replay_probe(rows, False)
                y, shaped, credit = replay_probe(rows, True)
                np.testing.assert_array_equal(x, y)
                assert abs((shaped-base).sum()-credit) < 1e-8 and credit == candidate == saved["bonus"]
                if credit:
                    signals.append(bonus_signal(model, rows, x, shaped-base))
                else:
                    np.testing.assert_array_equal(shaped, base)
                inputs.append(x[:-1])
                steps += len(x)-1
                episodes += 1
                paid += saved["effective"]
        assert (episodes, steps, paid) == (48, 1770, 10) and len(signals) == paid
        x = torch.from_numpy(np.concatenate(inputs))
        move, roll = probabilities(model.policy, x, False)
        orig = bc.bc.policy.get_distribution(x[..., :16]).distribution.probs
        torch.testing.assert_close(move.float(), orig, rtol=0, atol=2e-6)
        torch.testing.assert_close(roll[:, 1], torch.full_like(roll[:, 1], ROLL_PRIOR), rtol=0, atol=1e-7)
        pairs = torch.tensor(list(product(range(9), range(2))))
        errors = [verify_distribution(model.policy, x[:18], pairs, mix) for mix in (True, False)]
        bc.check()
        assert not model.num_timesteps and not model.policy.optimizer.state
        return dict(setup=setup, probes=episodes, steps=steps, paid=paid,
                    bonus_lag_and_advantage=signals,
                    move_error=float((move-orig).abs().max()), joint_error=max(errors))
    finally:
        model.env.close()


def roster_guids(red_shotgun=False, send_roster=False, roster=None):
    """ADR-137: explicit roster 0/1/2 wins; legacy bool flags unchanged."""
    if roster is not None:
        return (BULLET_KIN_ROSTER, RED_SHOTGUN_ROSTER, MIXED_ROSTER, TWO_RED_ROSTER)[roster]
    return RED_SHOTGUN_ROSTER if red_shotgun else (BULLET_KIN_ROSTER if send_roster else None)


def step_cap(horizon=None):
    """ADR-137: collect cap; 15 decisions/game second plus slack, never below 2001."""
    h = HORIZON if horizon is None else float(horizon)
    return max(2001, int(h * 15) + 2)


def capture(folder, name, model, seed, det, train, bonus, red_shotgun=False, send_roster=False,
            roster=None, horizon=None, roll_lambda=0.0, attempt_bonus=0.0):
    directed = isinstance(model.policy, DirectedPolicy)
    if not directed:
        raise ValueError("Live ADR-135 capture requires a directed policy")
    expected = roster_guids(red_shotgun, send_roster, roster)
    env = arena(bonus=bonus, directed=directed, landing=isinstance(model.policy, LandingPolicy),
                red_shotgun=red_shotgun, send_roster=send_roster, roster=roster, horizon=horizon,
                attempt_bonus=attempt_bonus)
    try:
        model.policy.set_training_mode(False)
        with sampling(model.policy, train, roll_lambda):
            decision(model, np.zeros(model.observation_space.shape, dtype=np.float32), det)
            p.collect(folder, name, env, model, seed, det=det, decide=decision, buffer_lock=directed,
                      expected_enemy_guids=expected, max_steps=step_cap(horizon))
    finally:
        env.close()


def replay(folder, name, model, seed, det, train, bonus, red_shotgun=False, send_roster=False,
           roster=None, horizon=None, roll_lambda=0.0, attempt_bonus=0.0):
    """Replay actual commands including reset waits, never optimize a partial trace."""
    rows = p.read_rows(folder/(name+".jsonl"))
    wire = Wire(p.read_rows(folder/(name+".wire.jsonl")))
    directed = isinstance(model.policy, DirectedPolicy)
    landing = isinstance(model.policy, LandingPolicy)
    expected = roster_guids(red_shotgun, send_roster, roster)
    horizon = HORIZON if horizon is None else float(horizon)
    env = arena(wire, bonus=bonus, directed=directed, landing=landing,
                red_shotgun=red_shotgun, send_roster=send_roster, roster=roster, horizon=horizon,
                attempt_bonus=attempt_bonus)
    locks = []
    torch.manual_seed(seed)
    model.policy.set_training_mode(False)
    try:
        with sampling(model.policy, train, roll_lambda):
            x, info = env.reset()
            assert rows[0]["action"] is None and not rows[0]["reward"]
            total = survival = credit = loss = 0.
            for i, r in enumerate(rows):
                if i:
                    locks.append(env.env.lock if directed else 0)
                    a, value, lp = decision(model, x, det, locks[-1])
                    assert (a, value, lp) == (r["action"], r["value"], r["logp"])
                    x, reward, done, trunc, info = env.step(a)
                    assert reward == r["reward"] and not trunc and done == r["terminated"]
                    total += reward
                    survival += info["survival_reward"]
                    credit += info["candidate_bonus"]
                    loss += info["damage_taken"]
                    seconds = min(horizon, r["raw"]["time"] - rows[0]["raw"]["time"])
                    death = r["raw"]["events"]["death_count"] > rows[0]["raw"]["events"]["death_count"]
                    assert abs(survival - (.1*seconds - loss - 3*death)) < 1e-7
                    assert abs(total - survival - (credit if bonus else 0.)) < 1e-7
                p.frame_ok(r["raw"], expected_enemy_guids=expected)
                assert r["raw"] == env.unwrapped.base.last_raw_obs and r["seq"] == wire.seq
                assert info == r["info"] and not r["truncated"]
                np.testing.assert_array_equal(x, r["obs"])
            wire.finish()
    finally:
        env.close()
    buf, gae = build_buffer(model, rows, buffer_type=DirectedBuffer if directed else RolloutBuffer)
    if directed:
        buf.bind(model.policy, locks)
    a = torch.tensor([r["action"] for r in rows[1:]])
    np.testing.assert_array_equal(buf.actions[:, 0], a.numpy())
    x = torch.from_numpy(buf.observations[:, 0])
    expanded = t.expand(torch.cat((x[..., :16], x[..., 64:65]), -1), [len(x)])
    if landing:
        geo = np.stack([roll_features(r["raw"]) for r in rows[:-1]])
        expanded = torch.cat((expanded, torch.from_numpy(geo)), -1)
    torch.testing.assert_close(x, expanded, rtol=0, atol=0)
    err = verify_distribution(model.policy, x, a, train, rows, torch.tensor(locks),
                              roll_lambda=roll_lambda)
    stats = diagnostics(model, rows, det, horizon=horizon)
    stats.update(seed=seed, training=train, deterministic=det, bonus_enabled=bonus,
                 candidate=round(credit, 6), survival=round(survival, 6), gae_error=gae, joint_error=err)
    return stats, buf


def roll_breakdown(rows):
    """Group by the request on the start frame, never by a later locked request."""
    groups = {label: dict(starts=0, threatened=0, crossed=0, matched=0, contacts=0,
                          hurt=0, effective=0) for label in ("fallback", "directed")}
    rolls = {}
    for row in rows[1:]:
        info, event = row["info"], row["raw"]["events"]["roll"]
        if info["roll_started"]:
            label = "fallback" if row["action"][0] == 0 else "directed"
            if info["roll_direction_locked"]:
                label = "chained"
                groups.setdefault(label, dict.fromkeys(groups["directed"], 0))
            rolls[event["id"]] = dict(label=label, hurt=False, effective=False)
        if not event["id"]:
            continue
        roll = rolls[event["id"]]
        roll["event"] = event
        if info["roll_started"] or info["roll_direction_locked"]:
            roll["hurt"] |= info["damage_taken"] > 0
        roll["effective"] |= info["effective_dodge"]
    for roll in rolls.values():
        g, e = groups[roll["label"]], roll["event"]
        g["starts"] += 1
        g["threatened"] += e["threats"] > 0
        g["crossed"] += e["crossed"]
        g["matched"] += e["matched"]
        g["contacts"] += e["contact"]
        g["hurt"] += roll["hurt"]
        g["effective"] += roll["effective"]
    return groups


def diagnostics(model, rows, det, horizon=None):
    # ADR-134 stop and wall metrics use sent directions. Raw actions stay in the buffer.
    moves = [rows[0]] + [dict(r, action=r["info"]["effective_move"]) for r in rows[1:]]
    stats = p.summarize(moves, "det" if det else "sampled", model,
                        horizon=HORIZON if horizon is None else float(horizon))
    stats["behavior_flags"] = stats.pop("failed")
    _, d = p.describe(moves)
    infos = [r["info"] for r in rows[1:]]
    groups = roll_breakdown(rows)
    def count(key):
        return sum(g[key] for g in groups.values())
    hits = sum(i["damage_taken"] > 0 and (i["roll_started"] or i["roll_direction_locked"]) for i in infos)
    stats.update(wall=t.wall_stats(moves), groups=p.counts(d),
                 max_dt_ms=round(1000*max(i["dt"] for i in infos), 3),
                 requested_stops=sum(r["action"][0] == 0 for r in rows[1:]),
                 stops=int((d["action"] == 0).sum()),
                 stationary=sum(0 <= i["displacement"] < .05 for i in infos),
                 requests=sum(i["requested_roll"] for i in infos), starts=count("starts"),
                 locked=sum(i["roll_direction_locked"] for i in infos),
                 crossed=count("crossed"), matched=count("matched"),
                 contacts=count("contacts"), roll_hits=hits, effective=count("effective"),
                 roll_groups=groups)
    assert stats["starts"] == sum(i["roll_started"] for i in infos)
    assert stats["groups"]["late"]["held"] == stats["long_steps"] and stats["max_dt_ms"] <= 200
    stats["flags"] = prior.flags(stats)
    return stats


def optimize(model, buf, roll_lambda=0.0):
    policy = model.policy
    x = torch.from_numpy(buf.observations[:, 0].copy())
    before = [probabilities(policy, x, mix, roll_lambda) for mix in (False, True)]
    with sampling(policy, True, roll_lambda):
        model.rollout_buffer = buf
        model.batch_size = min(PARAMS["batch_size"], buf.buffer_size)
        while buf.buffer_size % model.batch_size == 1:
            model.batch_size -= 1
        model.num_timesteps += buf.buffer_size
        model.train()
    policy.set_training_mode(False)
    if not all(torch.isfinite(v).all() for v in policy.parameters()):
        raise RuntimeError("Nonfinite policy update")
    after = [probabilities(policy, x, mix, roll_lambda) for mix in (False, True)]
    def kl(old, new):
        move, roll = [(a * (a.log()-b.log())).sum(-1) for a, b in zip(old, new, strict=True)]
        if isinstance(policy, LandingPolicy):
            weighted = (old[0][:, 1:] * roll[:, 1:]).sum(-1)
            return float(((move + weighted) * torch.as_tensor(buf.locks == 0)).mean())
        if isinstance(policy, DirectedPolicy):
            return float(((move + (1-old[0][:, 0])*roll) * torch.as_tensor(buf.locks == 0)).mean())
        return float(move.mean()+roll.mean())
    base_kl, mix_kl = [kl(old, new) for old, new in zip(before, after, strict=True)]
    move_delta, roll_delta = [float((a-b).abs().max()) for a, b in zip(before[0], after[0])]
    with torch.no_grad():
        value_delta = float((policy.predict_values(x).flatten() - torch.from_numpy(buf.values.flatten())).abs().max())
    logs = model.logger.name_to_value
    press = after[0][1]
    press = press[:, 1:, 1] if press.ndim == 3 else press[:, 1]
    update = dict(base_kl=base_kl, kl=mix_kl, move_delta=move_delta, roll_delta=roll_delta,
                  value_delta=value_delta, batch_size=model.batch_size, total_steps=model.num_timesteps,
                  optimizer_steps=int(policy.optimizer.state[policy.action_net.weight]["step"]),
                  roll_mean=float(press.mean()), roll_max=float(press.max()),
                  value_loss=float(logs["train/value_loss"]), approx_kl=float(logs["train/approx_kl"]),
                  clip_fraction=float(logs["train/clip_fraction"]), lr=float(logs["train/learning_rate"]))
    if (not np.isfinite(list(update.values())).all() or max(base_kl, mix_kl) > p.EPISODE_KL
            or min(move_delta, roll_delta, value_delta) <= 0):
        raise RuntimeError(f"Invalid update: {update}")
    return update


def run(folder, live, bonus, *, landing=False):
    if live:
        folder.mkdir(parents=True, exist_ok=False)
    directed = live or p.load(folder/"setup.json").get("directed", False)
    if not live:
        landing = "landing_profile" in p.load(folder/"setup.json")
    model, bc, setup = initialize(directed=directed, landing=landing)
    path = folder/"probe.zip"
    setup["bonus"] = bonus
    if live:
        p.save_json(folder/"setup.json", setup)
    else:
        assert setup == p.load(folder/"setup.json")
    try:
        for i, name in enumerate(("probe", "det", "sampled")):
            seed, train, det = p.SEED+10000+i, i == 0, i == 1
            use_bonus = train and bonus
            print("Starting", name, flush=True)
            if live:
                capture(folder, name, model, seed, det, train, use_bonus)
            game, buf = replay(folder, name, model, seed, det, train, use_bonus)
            if train:
                if not game["starts"] or prior.severe(game):
                    raise RuntimeError(f"Insufficient smoke coverage: {game}")
                game["update"] = optimize(model, buf)
                if live:
                    temp = folder/"probe.pending.zip"
                    model.save(temp)
                    t.verify_checkpoint(model, temp)
                    temp.rename(path)
                t.verify_checkpoint(model, path)
                model.env.close()
                model = p.PPO.load(path, device="cpu")
                model.policy.requires_grad_(False)
                model.policy.set_training_mode(False)
                frozen = p.sha(path)
            else:
                assert frozen == p.sha(path) and not game["bonus_enabled"]
                t.verify_checkpoint(model, path)
            game["sha256"] = frozen
            bc.check()
            if live:
                p.save_json(folder/(name+".json"), game)
            else:
                saved = p.load(folder/(name+".json"))
                # First smoke recorded per-step requests before this aggregate existed.
                if "roll_groups" not in saved:
                    print("Reconstructed roll groups", game.pop("roll_groups"))
                assert game == saved
            print(game, flush=True)
    finally:
        if model.env is not None:
            model.env.close()


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run without -O")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path, nargs="?")
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--bonus", action="store_true")
    parser.add_argument("--landing", action="store_true", help="Use 9x68 with eight roll odds")
    args = parser.parse_args()
    if args.folder is None:
        if args.live or args.bonus or args.landing:
            parser.error("Specify a fresh output directory")
        print(preflight())
    else:
        run(args.folder, args.live, args.bonus, landing=args.landing)
