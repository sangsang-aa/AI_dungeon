"""Paired frozen roll exploration in the original arena. No optimizer calls."""
import argparse
from pathlib import Path

import numpy as np
import torch

from etg_gym.env import BULLET_KIN_ROSTER, RED_SHOTGUN_ROSTER

if __package__:
    from . import adr135_ppo as joint
else:
    import adr135_ppo as joint

p = joint.p
PAIRS = 16
RATES = {"p01": .01, "p02": .02}


def plan():
    for i in range(PAIRS):
        for rate in (tuple(RATES) if i % 2 == 0 else tuple(reversed(RATES))):
            yield f"pair{i+1:02d}_{rate}", rate, p.SEED+11000+i


def summarize(games):
    out = {}
    for rate in RATES:
        runs = [g for g in games.values() if g["rate"] == rate]
        if not runs:
            continue
        totals = {k: sum(g[k] for g in runs) for k in
                  ("steps", "damage", "long_hits", "requests", "starts", "crossed",
                   "matched", "contacts", "roll_hits", "effective", "locked")}
        totals.update(episodes=len(runs), full=sum(g["reason"] == "timeout" for g in runs),
                      clean=sum(g["damage"] == 0 for g in runs),
                      flagged=sum(bool(g["flags"]) for g in runs),
                      rewarded=sum(g["effective"] > 0 for g in runs),
                      candidate=round(sum(g["candidate"] for g in runs), 6),
                      max_dt_ms=max(g["max_dt_ms"] for g in runs))
        for label in ("directed", "fallback", "chained"):
            totals[label] = {k: sum(g["roll_groups"].get(label, {}).get(k, 0) for g in runs)
                             for k in runs[0]["roll_groups"]["directed"]}
        out[rate] = totals
    return out


def check_frozen(model, original):
    assert not model.num_timesteps and not model.policy.optimizer.state
    assert not any(param.requires_grad for param in model.policy.parameters())
    for k, v in model.policy.state_dict().items():
        assert torch.equal(original[k], v)


def measure(folder, name, model, rate, seed):
    # Draw from the training distribution only. No gradient or reward shaping.
    g, buf = joint.replay(folder, name, model, seed, False, True, False)
    assert g["score"] == g["survival"] and g["candidate"] == round(
        min(g["effective"], joint.MAX_PAID) * joint.BONUS, 6)
    x = torch.from_numpy(buf.observations[:, 0])
    _, roll = joint.probabilities(model.policy, x, True)
    press = roll[:, 1:, 1] if roll.ndim == 3 else roll[:, 1]
    torch.testing.assert_close(press, torch.full_like(press, RATES[rate]),
                               atol=1e-7, rtol=0.)
    g.update(training=False, rate=rate, mixed_movement=True)
    return g


def check_rejection(folder, name, model, seed, *, det=False, mix=True, bonus=False,
                    red_shotgun=False, send_roster=False, roster=None, horizon=None,
                    roll_lambda=0.0, attempt_bonus=0.0, decide=None,
                    effective_bonus=0.02, effective_max_paid=5):
    # ADR-141: optional decide(model, x, det, lock, raw); default None keeps legacy behavior.
    pick = decide or (lambda m, obs, d, lock, _raw: joint.decision(m, obs, d, lock))
    failure = p.load(folder/"failure.json")
    rows = p.read_rows(folder/(name+".jsonl"))
    events = p.read_rows(folder/(name+".wire.jsonl"))
    assert failure["name"] == name and len(rows) == failure["step"]
    assert rows and all(not (r["terminated"] or r["truncated"]) for r in rows)
    target = failure["error"]
    chained = target == "RuntimeError('Invalid roll direction, latch or start event')"
    if not (chained or joint.t.recoverable(target) or target.startswith('RuntimeError("Inconsistent transition after seq=')):
        raise RuntimeError(target)
    torch.manual_seed(seed)
    prefix = next(i for i, e in enumerate(events) if e["kind"] == "recv"
                  and e["raw"]["seq"] == rows[-1]["raw"]["seq"]) + 1
    wire = joint.Wire(events if chained else events[:prefix])
    directed = isinstance(model.policy, joint.DirectedPolicy)
    expected = joint.roster_guids(red_shotgun, send_roster, roster)
    env = joint.arena(wire, directed=directed, landing=isinstance(model.policy, joint.LandingPolicy),
                      bonus=bonus, red_shotgun=red_shotgun, send_roster=send_roster,
                      roster=roster, horizon=horizon, attempt_bonus=attempt_bonus,
                      effective_bonus=effective_bonus, effective_max_paid=effective_max_paid)
    try:
        with joint.sampling(model.policy, mix, roll_lambda):
            x, info = env.reset()
            for i, r in enumerate(rows):
                if i:
                    lock = env.env.lock if directed else 0
                    a, v, lp = pick(model, x, det, lock, env.unwrapped.base.last_raw_obs)
                    assert (a, v, lp) == (r["action"], r["value"], r["logp"])
                    x, reward, done, trunc, info = env.step(a)
                    assert reward == r["reward"] and not done and not trunc
                assert info == r["info"] and env.unwrapped.base.last_raw_obs == r["raw"]
                np.testing.assert_array_equal(x, r["obs"])
            a = pick(model, x, det, env.env.lock if directed else 0,
                     env.unwrapped.base.last_raw_obs)[0]
            if directed and chained:
                raise RuntimeError(target)
            assert a == failure["action"]
            if chained:
                _, _, done, trunc, info = env.step(a)
                wire.finish()
                assert not done and not trunc and info["roll_started"] and info["roll_direction_locked"]
                assert env.unwrapped.base.last_raw_obs == failure["raw"]
                assert wire.seq == failure["requested"]
                assert rows[-1]["raw"]["player"]["rolling"] and failure["raw"]["player"]["rolling"]
                assert rows[-1]["action"][1] == 0 and a[1] == 1
                return "between_samples_landing"
            wire.finish()
            sent = env.unwrapped.game.action(a).tolist()
    finally:
        env.close()
    send, *tail = events[prefix:]
    req = send["request"]
    assert send["kind"] == "send" and not req["reset"]
    assert failure["requested"] == req["seq"] == rows[-1]["seq"]+1
    assert sent == [req[k] for k in ("move", "aim", "shoot", "roll", "reload", "interact")]
    if target == joint.t.RESET_TIMEOUT:
        assert len(tail) == 1 and tail[0]["kind"] == "read_error"
        assert tail[0]["error"] == "TimeoutError('timed out')" and failure["raw"] == rows[-1]["raw"]
        return "timeout"
    last = rows[-1]["raw"]
    for e in tail[:-1]:
        assert e["status"] == "old" and e["raw"]["last_action_seq"] == last["last_action_seq"]
    final = tail[-1]
    raw = final["raw"]
    assert final["status"] == "match" and raw == failure["raw"]
    assert raw["last_action_seq"] == req["seq"] and raw["reset_ack_seq"] == last["reset_ack_seq"]
    p.frame_ok(raw, expected_enemy_guids=expected)
    assert raw["room"]["fixed"] and not raw["room"]["escape_count"]
    if "'dt_clipped': True" in target:
        assert raw["time"]-last["time"] > .2
        return "clock"
    assert raw["seq"] > last["seq"]+1
    return "gap"


def run(root, live, *, directed=False, landing=False):
    if landing and not directed:
        raise ValueError("Landing coverage needs directed rolls")
    models, originals, setups = {}, {}, {}
    games = {}
    rates = {"p01": RATES["p01"]} if directed else RATES
    schedule = [entry for entry in plan() if entry[1] in rates]
    if live:
        root.mkdir(parents=True, exist_ok=True)
    try:
        for rate, prob in rates.items():
            model, bc, setup = joint.initialize(prob, directed=directed, landing=landing)
            model.policy.requires_grad_(False)
            models[rate] = model
            originals[rate] = {k: v.clone() for k, v in model.policy.state_dict().items()}
            setups[rate] = setup
        if not directed:
            for k, param in originals["p01"].items():
                other = originals["p02"][k]
                if k == "action_net.bias":
                    assert torch.equal(param[:-1], other[:-1]) and param[-1] != other[-1]
                else:
                    assert torch.equal(param, other)
        config = dict(setups=setups, schedule=list(map(list, schedule)), bonus=False, updates=0)
        if live and not (root/"setup.json").exists():
            p.save_json(root/"setup.json", config)
        assert config == p.load(root/"setup.json")
        for name, rate, seed in schedule:
            model = models[rate]
            rejected = []
            for attempt in range(4):
                folder = root/name/str(attempt)
                if not folder.exists():
                    if not live:
                        raise FileNotFoundError(folder)
                    if attempt and not joint.t.wait_ready(joint.t.PERF_LOG, 90):
                        raise TimeoutError("Waiting for stable foreground plugin pause")
                    folder.mkdir(parents=True)
                    print("Capturing", name, attempt, flush=True)
                    try:
                        joint.capture(folder, name, model, seed, False, True, False)
                    except RuntimeError:
                        if not (folder/"failure.json").exists():
                            raise
                if not (folder/"failure.json").exists():
                    break
                reason = check_rejection(folder, name, model, seed)
                rejected.append(reason)
                print("Excluded", name, attempt, reason, flush=True)
            else:
                raise RuntimeError("Retry limit reached")
            g = measure(folder, name, model, rate, seed)
            if directed:
                assert g["requests"] == g["starts"] == g["roll_groups"]["directed"]["starts"]
                assert not g["roll_groups"]["fallback"]["starts"] and "chained" not in g["roll_groups"]
            g["rejected"] = rejected
            check_frozen(model, originals[rate])
            path = root/(name+".json")
            if live and not path.exists():
                p.save_json(path, g)
            assert p.load(path) == g
            games[name] = g
            if live:
                joint.prior.write(root/"progress.json", summarize(games))
            print(name, g["seconds"], g["damage"], g["starts"], g["effective"], flush=True)
        bc.check()
        result = summarize(games)
        assert result == p.load(root/"progress.json")
        print(result, flush=True)
    finally:
        for model in models.values():
            model.env.close()


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run without -O")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--landing", action="store_true", help="Use 9x68 with eight roll odds")
    parser.add_argument("--directed", action="store_true", help="Require an explicit direction at 1%%")
    args = parser.parse_args()
    if args.live and not args.directed:
        parser.error("New live coverage requires --directed. Legacy runs are for replay only.")
    run(args.root, args.live, directed=args.directed, landing=args.landing)
