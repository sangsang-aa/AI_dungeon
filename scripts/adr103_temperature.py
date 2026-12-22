"""Frozen train4 temperature comparison. Never train on these samples."""
import argparse
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path

import numpy as np
import torch

if __package__:
    from .adr100_episodes import (PPO, between, collect, decision, read_rows, replay_env,
                                  save_json, traced_arena, verify_episode, verify_wire)
    from .adr101_ppo import StopMonitor, check_stats
    from .adr102_coverage import FOLDER, describe
    from .adr098_preflight import summarize
else:
    from adr100_episodes import (PPO, between, collect, decision, read_rows, replay_env,
                                 save_json, traced_arena, verify_episode, verify_wire)
    from adr101_ppo import StopMonitor, check_stats
    from adr102_coverage import FOLDER, describe
    from adr098_preflight import summarize

SOURCE = FOLDER / "train4.zip"
DIGEST = "b0d10fea41e643490b1fe69fd415e2ffd00c8d9cc902a545e2406dbe5e29132b"


def schedule():
    for i in range(4):
        for t in ((1., .55) if i % 2 == 0 else (.55, 1.)):
            yield f"pair{i+1}_t{round(100*t)}", 20261222+i, t


@contextmanager
def temperature(policy, t):
    """Scale actor logits for forward, predict and evaluate_actions alike."""
    if not np.isfinite(t) or t <= 0:
        raise ValueError("Positive finite temperature required")
    if t == 1:
        yield
        return
    handle = policy.action_net.register_forward_hook(lambda module, args, logits: logits / t)
    try:
        yield
    finally:
        handle.remove()


def warm_sampling(model):
    """Initialize CPU sampling before the first TCP reset without consuming its RNG."""
    if model.policy.training or model.device.type != "cpu":
        raise ValueError("Expected a frozen CPU policy in evaluation mode")
    x = np.zeros(model.observation_space.shape, dtype=np.float32)
    with torch.random.fork_rng(devices=[]):
        for t in (1., .55):
            with temperature(model.policy, t):
                decision(model, x, False)


def counts(d):
    late = d["age"] >= 6
    stop = d["action"] == 0
    # The decision to move still belongs to the stop run it ends.
    ids = np.arange(len(stop)) - d["age"]
    out = {}
    for name, mask in (("late", late), ("risk", late & d["risk"]), ("near", late & d["near"])):
        out[name] = dict(steps=int(mask.sum()), runs=len(np.unique(ids[mask])),
                         moved=int((mask & ~stop).sum()), held=int((mask & stop).sum()),
                         hit_held=int((mask & stop & (d["loss"] > 0)).sum()))
    return out


@torch.no_grad()
def distribution_check(policy, x, rows, t):
    actions = torch.tensor([r["action"] for r in rows[1:]])
    stored = torch.tensor([r["logp"] for r in rows[1:]])
    values = torch.tensor([r["value"] for r in rows[1:]])
    original = policy.get_distribution(x).distribution.logits
    expected = (original.double()/t).log_softmax(-1)
    with temperature(policy, t):
        actual = policy.get_distribution(x).distribution.logits
        v, lp, _ = policy.evaluate_actions(x, actions)
    torch.testing.assert_close(actual.double(), expected, atol=1e-5, rtol=1e-6)
    torch.testing.assert_close(lp, stored, atol=1e-5, rtol=0)
    torch.testing.assert_close(v.flatten(), values, atol=1e-5, rtol=0)
    torch.testing.assert_close(original, policy.get_distribution(x).distribution.logits)
    assert torch.equal(original.argmax(1), actual.argmax(1))
    err = (expected.gather(1, actions[:, None]).flatten() - stored).abs().max().item()
    ratio_error = ((lp - stored).exp()-1).abs().max().item()
    assert max(err, ratio_error) < 1e-5
    return dict(logp_error=err, ratio_error=ratio_error)


def partial(folder, name, model, seed, rows):
    wire = verify_wire(folder / (name + ".wire.jsonl"), rows)
    env = replay_env(rows)
    torch.manual_seed(seed)
    x, info = env.reset()
    assert dict(rows[0]["info"], reset_wait_s=0.) == info
    for r in rows[1:]:
        a, v, lp = decision(model, x, False)
        assert (a, v, lp) == (r["action"], r["value"], r["logp"])
        x, reward, done, trunc, info = env.step(a)
        assert reward == r["reward"] and info == r["info"] and not (done or trunc)
        np.testing.assert_array_equal(x, r["obs"])
    env.close()
    stats = summarize(rows, "sampled", model)
    stats["behavior_flags"] = stats.pop("failed")
    stats["wire"] = wire
    return stats


def inspect(folder, name, seed, t, model):
    rows = read_rows(folder / (name + ".jsonl"))
    complete = rows[-1]["terminated"]
    with temperature(model.policy, t):
        if complete:
            stats, _ = verify_episode(folder, name, model, seed)
        else:
            stats = partial(folder, name, model, seed, rows)
    x, d = describe(rows)
    groups = counts(d)
    assert groups["late"]["held"] == stats["long_steps"]
    assert groups["late"]["hit_held"] == stats["long_hits"]
    stats.update(seed=seed, temperature=t, complete=complete, groups=groups,
                 **distribution_check(model.policy, x, rows, t))
    return stats


def aggregate(stats):
    result = {}
    for t in (1., .55):
        games = [s for s in stats if s["temperature"] == t and s["complete"]]
        if not games:
            continue
        def total(k):
            return sum(g[k] for g in games)
        near = [g["groups"]["near"] for g in games]
        n = sum(g["steps"] for g in near)
        result[str(t)] = dict(episodes=len(games), steps=total("steps"), near=n,
                            near_per_1000=1000*n/total("steps"),
                            covered_games=sum(g["steps"] > 0 for g in near),
                            near_runs=sum(g["runs"] for g in near),
                            moved=sum(g["moved"] for g in near), held=sum(g["held"] for g in near),
                            near_hits=sum(g["hit_held"] for g in near),
                            long_hits=total("long_hits"), hits=total("hits"),
                            long_share=total("long_steps")/total("steps"),
                            mean_damage=total("damage")/len(games),
                            switches_s=total("changes")/total("seconds"),
                            mean_entropy=total("entropy_nats")/len(games),
                            pinned=sum(g["pinned"]*g["steps"] for g in games)/total("steps"))
    return result


def useful(result):
    low, base = result["0.55"], result["1.0"]
    return (low["episodes"] == base["episodes"] == 4 and low["covered_games"] >= 2
            and low["near_per_1000"] > base["near_per_1000"] and low["moved"] > 0 and low["held"] > 0)


def run(folder, live):
    torch.set_num_threads(1)
    assert hashlib.sha256(SOURCE.read_bytes()).hexdigest() == DIGEST
    model = PPO.load(SOURCE, device="cpu")
    assert model.num_timesteps == 3491 and not model.policy.pi_features_extractor.fixed_penalty
    model.policy.requires_grad_(False)
    model.policy.set_training_mode(False)
    original = {k: v.clone() for k, v in model.policy.state_dict().items()}
    if live:
        folder.mkdir(parents=True, exist_ok=False)
        warm_sampling(model)
    env = traced_arena()
    conn = previous = None
    result = dict(source_sha256=DIGEST, episodes={}, complete=False)
    try:
        for name, seed, t in schedule():
            print(name, "seed", seed, flush=True)
            path = folder / (name + ".jsonl")
            if live:
                try:
                    with temperature(model.policy, t):
                        collect(folder, name, env, model, seed, connection=conn, monitor=StopMonitor(True))
                except Exception:
                    env.close()
                    if path.exists() and len(read_rows(path)) >= 2:
                        result["episodes"][name] = inspect(folder, name, seed, t, model)
                    raise
                conn = env.env.base.client.sock
            elif not path.exists() or len(read_rows(path)) < 2:
                break
            stats = inspect(folder, name, seed, t, model)
            if previous:
                stats["boundary"] = between(folder, previous, name)
            result["episodes"][name] = stats
            print(name, stats, flush=True)
            if live:
                save_json(folder / (name + ".json"), stats)
                check_stats(stats, True)
            elif not stats["complete"] or stats["behavior_flags"] or stats["long_hits"] >= 2:
                break
            previous = name
        else:
            result["complete"] = not (folder / "failure.json").exists()
    except Exception as exc:
        result["error"] = repr(exc)
        raise
    finally:
        env.close()
        assert all(torch.equal(v, original[k]) for k, v in model.policy.state_dict().items())
        assert hashlib.sha256(SOURCE.read_bytes()).hexdigest() == DIGEST
        result["groups"] = aggregate(result["episodes"].values())
        result["coverage_pass"] = result["complete"] and useful(result["groups"])
        print("Coverage", result["coverage_pass"], result["groups"], flush=True)
        if live:
            save_json(folder / "summary.json", result)
    return result


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    parser.add_argument("--capture", action="store_true")
    args = parser.parse_args()
    if not run(args.folder, args.capture)["coverage_pass"]:
        raise SystemExit(1)
