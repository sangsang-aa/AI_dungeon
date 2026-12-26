"""Collect and audit complete finite-horizon episodes before any PPO update."""
import argparse
import hashlib
import json
from pathlib import Path
from time import perf_counter_ns, sleep

import numpy as np
import torch
from stable_baselines3.common.buffers import RolloutBuffer
from stable_baselines3.common.logger import Logger

if __package__:
    from .adr085_mpc import DirectionScores, LEARNED_OUT, PPO, SEED
    from .adr096_horizon import replay_env
    from .adr098_preflight import PATTERNS, choose, frame_ok, summarize
    from .adr099_sync import bounded_capture, traced_arena, verify_wire
else:
    from adr085_mpc import DirectionScores, LEARNED_OUT, PPO, SEED
    from adr096_horizon import replay_env
    from adr098_preflight import PATTERNS, choose, frame_ok, summarize
    from adr099_sync import bounded_capture, traced_arena, verify_wire

BC_SHA = "ce169bce3cdd2d8bfc60292996765b42dee4e86c5eea4a22449b69afdd27c2b0"


def candidate(env):
    path = LEARNED_OUT / "learned.zip"
    assert hashlib.sha256(path.read_bytes()).hexdigest() == BC_SHA
    bc = PPO.load(path, device="cpu")
    assert bc.num_timesteps == 0 and not bc.policy.features_extractor.fixed_penalty
    model = PPO("MlpPolicy", env, n_steps=512, batch_size=128, n_epochs=4,
                gamma=1., gae_lambda=.95, target_kl=.015, learning_rate=1e-4,
                seed=SEED, device="cpu", policy_kwargs=dict(
                    features_extractor_class=DirectionScores, share_features_extractor=False,
                    features_extractor_kwargs=dict(fixed_penalty=False), ortho_init=False, net_arch=[]))
    model.set_logger(Logger(None, []))
    p = model.policy
    actor = bc.policy.pi_features_extractor.state_dict()
    actor["score.0.weight"] = torch.nn.functional.pad(actor["score.0.weight"], (0, 1))
    p.pi_features_extractor.load_state_dict(actor)
    p.action_net.load_state_dict(bc.policy.action_net.state_dict())
    assert p.pi_features_extractor is not p.vf_features_extractor
    with torch.no_grad():
        x = torch.rand(32, 9, 17)
        torch.testing.assert_close(p.get_distribution(x).distribution.logits,
                                   bc.policy.get_distribution(x[..., :16]).distribution.logits)
    return model


def save_json(path, data):
    with path.open("x", encoding="utf8") as f:
        json.dump(data, f, indent=2, allow_nan=False)


def read_rows(path):
    with path.open(encoding="utf8") as stream:
        return [json.loads(line) for line in stream]


@torch.no_grad()
def decision(model, x, det):
    a, value, logp = model.policy(torch.from_numpy(x[None]), deterministic=det)
    if not np.isfinite([value.item(), logp.item()]).all():
        raise ValueError("Nonfinite decision")
    return a.item(), value.item(), logp.item()


def collect(folder, name, env, model, seed, det=False, connection=None, monitor=None,
            *, decide=decision, buffer_lock=False, expected_enemy_guids=None, max_steps=2001):
    client = env.unwrapped.base.client
    rows = []
    model.policy.set_training_mode(False)
    torch.manual_seed(seed)
    a = value = logp = None
    try:
        with bounded_capture():
            for i in range(max_steps):
                if i == 0:
                    x, info = env.reset()
                    reset_event = client.events[-1]
                    reset_event["reset_return_ns"] = perf_counter_ns()
                    if connection is None:
                        connection = client.sock
                    reward, done, trunc = 0., False, False
                else:
                    if i == 1:
                        reset_event["decision_start_ns"] = perf_counter_ns()
                    if buffer_lock:
                        a, value, logp = decide(model, x, det, env.env.lock)
                    else:
                        a, value, logp = decide(model, x, det)
                    if i == 1:
                        reset_event["decision_end_ns"] = perf_counter_ns()
                    x, reward, done, trunc, info = env.step(a)
                raw = env.unwrapped.base.last_raw_obs
                frame_ok(raw, expected_enemy_guids=expected_enemy_guids)
                assert client.sock is connection and not trunc
                rows.append(dict(action=a, value=value, logp=logp, raw=raw, obs=x.tolist(),
                                 reward=reward, info=info, seq=client.seq, terminated=done,
                                 truncated=trunc))
                if monitor and i:
                    monitor(a, info)
                if done:
                    return rows
            raise RuntimeError("Missing episode boundary")
    except Exception as exc:
        save_json(folder / "failure.json", dict(name=name, step=i, action=a,
                  requested=client.seq, error=repr(exc), raw=env.unwrapped.base.last_raw_obs))
        raise
    finally:
        client.save(folder / (name + ".wire.jsonl"))
        with (folder / (name + ".jsonl")).open("x", encoding="utf8") as f:
            for row in rows:
                f.write(json.dumps(row, allow_nan=False) + "\n")


def build_buffer(model, rows, *, buffer_type=RolloutBuffer):
    if len(rows) < 3 or not rows[-1]["terminated"] or any(
            r["truncated"] or (r["terminated"] and i != len(rows)-1) for i, r in enumerate(rows)):
        raise ValueError("A complete single episode is required")
    buf = buffer_type(len(rows)-1, model.observation_space, model.action_space, device="cpu",
                        gamma=model.gamma, gae_lambda=model.gae_lambda)
    assert buf.gamma == 1. and buf.gae_lambda == .95
    for i, (before, row) in enumerate(zip(rows, rows[1:])):
        buf.add(np.asarray(before["obs"], np.float32), np.array([row["action"]]),
                np.array([row["reward"]]), np.array([i == 0]),
                torch.tensor([row["value"]]), torch.tensor([row["logp"]]))
    assert buf.full and buf.episode_starts.sum() == 1
    buf.compute_returns_and_advantage(torch.zeros(1), np.array([True]))
    # Independent lambda-return recursion with zero terminal value.
    ret = value = error = 0.
    for i in reversed(range(len(rows)-1)):
        row = rows[i+1]
        ret = row["reward"] + .05 * value + .95 * ret
        value = row["value"]
        error = max(error, abs(float(buf.returns[i, 0]) - ret),
                    abs(float(buf.advantages[i, 0]) - (ret-value)))
    assert np.isfinite(buf.returns).all() and error < 1e-5
    return buf, error


def verify_episode(folder, name, model, seed, det=False, *, replay_factory=replay_env):
    rows = read_rows(folder / (name + ".jsonl"))
    wire = verify_wire(folder / (name + ".wire.jsonl"), rows)
    assert not wire["pending_events"]
    replay = replay_factory(rows)
    torch.manual_seed(seed)
    if model is not None:
        model.policy.set_training_mode(False)
    x, info = replay.reset()
    assert dict(rows[0]["info"], reset_wait_s=0.) == info
    assert rows[0]["action"] is None and rows[0]["reward"] == 0 and not rows[0]["terminated"]
    np.testing.assert_array_equal(x, rows[0]["obs"])
    total, hp, lost = 0., 3., 0.
    for i, row in enumerate(rows[1:], 1):
        if model is None:
            a = choose(None, name, x, i-1)
        else:
            a, value, logp = decision(model, x, det)
            np.testing.assert_allclose([value, logp], [row["value"], row["logp"]], rtol=0, atol=1e-6)
        assert a == row["action"]
        x, reward, done, trunc, info = replay.step(a)
        raw = row["raw"]
        frame_ok(raw)
        np.testing.assert_array_equal(x, row["obs"])
        assert info == row["info"] and reward == row["reward"]
        assert done == row["terminated"] and not (trunc or row["truncated"])
        seconds = min(60., raw["time"] - rows[0]["raw"]["time"])
        dead = raw["events"]["death_count"] > rows[0]["raw"]["events"]["death_count"]
        loss = hp if dead else hp - raw["player"]["hp"]
        assert loss == info["damage_taken"] and done == (dead or seconds >= 60.)
        assert abs(x[0, -1] - (1 - seconds/60)) < 1e-6
        hp = raw["player"]["hp"]
        lost += loss
        total += reward
        assert abs(total - (.1 * seconds - lost - 3 * dead)) < 1e-7
    replay.close()
    mode = name if model is None else ("det" if det else "sampled")
    stats = summarize(rows, mode, model)
    stats["wire"] = wire
    if model is None:
        assert not stats["failed"]
        return stats, None
    # Report behavioral diagnostics separately from transition integrity.
    stats["behavior_flags"] = stats.pop("failed")
    buf, stats["gae_error"] = build_buffer(model, rows)
    return stats, buf


def between(folder, previous, current):
    last = read_rows(folder / (previous + ".wire.jsonl"))[-1]
    events = read_rows(folder / (current + ".wire.jsonl"))
    first = events[0]
    assert first["kind"] == "send" and first["request"]["reset"] == 1
    assert first["request"]["seq"] == last["requested"] + 1
    ack = read_rows(folder / (current + ".jsonl"))[0]
    assert ack["seq"] > last["requested"] and ack["info"]["remaining_s"] == 60.
    assert ack["info"]["dt"] == 0 and not ack["raw"]["player"]["invuln"]
    return dict(gap_ms=(first["at_ns"] - last["at_ns"])/1e6,
                outside_frames=ack["raw"]["seq"] - last["raw"]["seq"] - 1)


def audit(folder, live):
    torch.set_num_threads(1)
    env = traced_arena()
    model = candidate(env)
    original = {k: v.clone() for k, v in model.policy.state_dict().items()}
    if live:
        folder.mkdir(parents=True, exist_ok=False)
    try:
        prior = LEARNED_OUT.parent / "adr099_preflight"
        controls = {k: verify_episode(prior, k, None, SEED)[0] for k in PATTERNS}
        assert sum(r["steps"] for r in controls.values()) == 952
        samples = []
        for i in range(2):
            name, seed = f"sample_{i}", SEED+100+i
            if live:
                if i:
                    sleep(.15)
                collect(folder, name, env, model, seed, connection=conn if i else None)
                conn = env.env.base.client.sock
            data, _ = verify_episode(folder, name, model, seed)
            print(name, data, flush=True)
            samples.append(data)
        gap = between(folder, "sample_0", "sample_1")
        assert gap["gap_ms"] >= 150 and gap["outside_frames"] > 0
        assert all(torch.equal(original[k], v) for k, v in model.policy.state_dict().items())
        assert not model.num_timesteps and not model.policy.optimizer.state
        result = dict(controls=controls, samples=samples, gap=gap, bc=BC_SHA, env_pass=True)
        if live:
            save_json(folder / "audit.json", result)
        else:
            assert result == json.loads((folder / "audit.json").read_text(encoding="utf8"))
        print("Environment passed", gap)
    finally:
        model.env.close()


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    parser.add_argument("--capture", action="store_true")
    args = parser.parse_args()
    audit(args.folder, args.capture)
