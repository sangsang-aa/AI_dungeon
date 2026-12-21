"""Validate the finite-horizon path without calling PPO.learn or changing weights."""
import argparse
from functools import partial
import json
from pathlib import Path

import numpy as np
import torch

if __package__:
    from .adr085_mpc import Arena, DirectionScores, EtgGymEnv, DemoAActionWrapper
    from .adr091_env import BASE, BLIND, PPO, ROOT, SEED
else:
    from adr085_mpc import Arena, DirectionScores, EtgGymEnv, DemoAActionWrapper
    from adr091_env import BASE, BLIND, PPO, ROOT, SEED
from etg_gym.horizon import HorizonArena
from etg_gym.outcome import GAMMA, HORIZON


def frozen(env):
    """Copy only policy tensors. Start the extra input column at zero."""
    old = PPO.load(BASE / "ppo.zip", device="cpu")
    model = PPO("MlpPolicy", env, n_steps=512, batch_size=128, gamma=GAMMA,
                gae_lambda=old.gae_lambda, device="cpu", seed=SEED,
                policy_kwargs=dict(features_extractor_class=DirectionScores,
                                   ortho_init=False, net_arch=[]))
    state = old.policy.state_dict()
    for key in state:
        if key.endswith("features_extractor.score.0.weight"):
            state[key] = torch.nn.functional.pad(state[key], (0, 1))
    model.policy.load_state_dict(state)
    model.policy.requires_grad_(False)
    model.policy.set_training_mode(False)
    return model


class Tape:
    """Serve recorded raw ACKs to EtgGymEnv, rejecting any different command."""

    def __init__(self, rows, repeat_seed=None):
        self.rows = rows
        self.repeat_seed = repeat_seed
        self.sock = self
        self.seq = -1

    def send_action(self, **action):
        if action.get("reset"):
            self.index = 0
            self.seq = self.rows[0]["seq"]
            if self.repeat_seed is not None:
                torch.manual_seed(self.repeat_seed)
        else:
            self.index += 1
            self.seq += 1
        row = self.rows[self.index]
        assert self.seq == row["seq"] and action["move"] == (row["action"] or 0)
        assert not any(action[k] for k in ("roll", "shoot", "reload_", "interact"))
        return dict(seq=self.seq)

    def recv_obs(self):
        return self.rows[self.index]["raw"]

    def close(self):
        pass


def replay_env(rows, repeat_seed=None):
    arena = Arena()
    arena.base = EtgGymEnv(strict_arena_reset=True)
    arena.base.client = Tape(rows, repeat_seed)
    arena.game = DemoAActionWrapper(arena.base, roll_enabled=False, move_only=True)
    return HorizonArena(arena)


def check_trajectory(rows):
    env = replay_env(rows)
    x, info = env.reset()
    start = info["game_time"]
    hp, score, damage = 3., 0., 0.
    observations, rewards = [], []
    for i, row in enumerate(rows):
        if i:
            x, reward, done, truncated, info = env.step(row["action"])
            death = row["raw"]["events"]["death_count"] > rows[0]["raw"]["events"]["death_count"]
            after = row["raw"]["player"]["hp"]
            duration = min(HORIZON, row["raw"]["time"] - start)
            dt = duration - (rows[i-1]["raw"]["time"] - start)
            loss = hp if death else hp - after
            expected = .1 * dt - loss - 3 * death
            assert abs(reward - expected) < 1e-8 and loss == info["damage_taken"]
            assert not truncated and done == (death or duration >= HORIZON)
            assert info["episode_reason"] == row["info"]["episode_reason"]
            assert abs(info["legacy_reward"] - row["reward"]) < 1e-8
            assert not death or info["displacement"] == -1
            damage += loss
            score += reward
            hp = after
            rewards.append(expected)
        expected_time = max(0., 1 - (row["raw"]["time"] - start) / HORIZON)
        np.testing.assert_allclose(x[:, -1], expected_time, atol=1e-7, rtol=0)
        np.testing.assert_array_equal(x[:, :-1], np.array(row["obs"], dtype=np.float32))
        observations.append(x)
    env.close()
    return (dict(steps=len(rewards), score=round(score, 6), damage=damage,
                 reason=info["episode_reason"], remaining_s=round(info["remaining_s"], 5)),
            np.stack(observations), np.array(rewards))


def check_buffer(rows, obs, rewards, deterministic, seed=SEED):
    env = replay_env(rows, repeat_seed=seed)
    model = frozen(env)
    legacy = PPO.load(BASE / "ppo.zip", device="cpu").policy
    if deterministic:
        model.policy.forward = partial(model.policy.forward, deterministic=True)
    original = {k: v.clone() for k, v in model.policy.state_dict().items()}
    size, length = model.n_steps, len(rewards)
    batches = []
    _, callback = model._setup_learn(total_timesteps=2*size)
    buf = model.rollout_buffer
    assert buf.gamma == GAMMA == 1. and buf.gae_lambda == .95
    for offset in range(0, length, size):
        assert model.collect_rollouts(model.env, callback, buf, size)
        ix = np.arange(offset, offset + size) % length
        done = ix == length-1
        np.testing.assert_array_equal(buf.observations[:, 0], obs[ix])
        np.testing.assert_array_equal(buf.episode_starts[:, 0], ix == 0)
        np.testing.assert_array_equal(buf.actions[:, 0, 0], [rows[i+1]["action"] for i in ix])
        np.testing.assert_allclose(buf.rewards[:, 0], rewards[ix], atol=1e-7, rtol=0)
        next_ix = (offset + size) % length
        np.testing.assert_array_equal(model._last_obs[0], obs[next_ix])
        with torch.no_grad():
            tail = model.policy.predict_values(torch.from_numpy(obs[next_ix:next_ix+1])).item()
            old_x = torch.from_numpy(obs[ix, :, :-1])
            old_actions = torch.tensor([rows[i+1]["action"] for i in ix])
            values, probs, _ = legacy.evaluate_actions(old_x, old_actions)
        np.testing.assert_allclose(buf.values[:, 0], values[:, 0].numpy(), atol=1e-5, rtol=0)
        np.testing.assert_allclose(buf.log_probs[:, 0], probs.numpy(), atol=1e-5, rtol=0)
        # Independently compute lambda returns, cutting recursion at each true terminal.
        returns = np.empty(size)
        for j in reversed(range(size)):
            future = tail if j == size-1 else .05*float(buf.values[j+1, 0]) + .95*returns[j+1]
            returns[j] = rewards[ix[j]] + (0. if done[j] else future)
        error = float(np.max(np.abs(buf.returns[:, 0] - returns)))
        assert error < 1e-5
        np.testing.assert_allclose(buf.advantages[:, 0], returns - buf.values[:, 0], atol=1e-5, rtol=0)
        np.testing.assert_allclose(buf.returns[done, 0], rewards[ix[done]], atol=1e-6, rtol=0)
        batches.append(dict(offset=offset, size=size, terminal_steps=(ix[done]+1).tolist(),
                            tail_value=tail, last_return=float(buf.returns[-1, 0]), max_error=error))
    assert all(torch.equal(v, original[k]) for k, v in model.policy.state_dict().items())
    model.env.close()
    return batches


def capture(folder):
    folder.mkdir(parents=True, exist_ok=False)
    env = HorizonArena(Arena())
    model = frozen(env)
    try:
        for attempt in range(4):
            torch.manual_seed(SEED + attempt)
            with (folder / f"run_{attempt}.jsonl").open("x", encoding="utf8") as stream:
                x, info = env.reset()
                if not attempt:
                    connection = env.env.base.client.sock

                def save(action, reward, terminal, truncated):
                    base = env.env.base
                    assert base.client.sock is connection
                    data = dict(seq=base.client.seq, raw=base.last_raw_obs, obs=x.tolist(),
                                info=info, action=action, reward=reward, terminated=terminal,
                                truncated=truncated)
                    stream.write(json.dumps(data, allow_nan=False) + "\n")

                save(None, 0., False, False)
                for i in range(2000):
                    action = int(model.predict(x, deterministic=False)[0]) if attempt else 0
                    try:
                        x, reward, terminal, truncated, info = env.step(action)
                    except Exception as exc:
                        failure = dict(step=i+1, action=action, error=str(exc),
                                       raw=env.env.base.last_raw_obs)
                        (folder / "failure.json").write_text(json.dumps(failure), encoding="utf8")
                        raise
                    save(action, reward, terminal, truncated)
                    if terminal or truncated:
                        break
                else:
                    raise RuntimeError("No episode boundary")
                print(attempt, i+1, info["episode_reason"], flush=True)
                if info["episode_reason"] == "timeout":
                    break
    finally:
        model.env.close()


def verify_live(folder):
    result = []
    model = frozen(HorizonArena(Arena()))
    for attempt, path in enumerate(sorted(folder.glob("run_*.jsonl"))):
        with path.open(encoding="utf8") as stream:
            rows = [json.loads(line) for line in stream]
        torch.manual_seed(SEED + attempt)
        replay = replay_env(rows)
        x, info = replay.reset()
        assert info["reset_ack_seq"] == rows[0]["seq"] and x[0, -1] == 1
        np.testing.assert_array_equal(x, rows[0]["obs"])
        hp, damage, score = 3., 0., 0.
        for i, row in enumerate(rows[1:], 1):
            expected = int(model.predict(x, deterministic=False)[0]) if attempt else 0
            assert expected == row["action"]
            x, reward, terminal, truncated, info = replay.step(expected)
            np.testing.assert_array_equal(x, row["obs"])
            assert not truncated and not row["truncated"]
            assert terminal == row["terminated"] == (i == len(rows)-1)
            assert row["info"] == info and reward == row["reward"]
            seconds = min(HORIZON, row["raw"]["time"] - rows[0]["raw"]["time"])
            assert abs(x[0, -1] - (1 - seconds/HORIZON)) < 1e-6
            dead = row["raw"]["events"]["death_count"] > rows[0]["raw"]["events"]["death_count"]
            assert terminal == (dead or seconds >= HORIZON)
            after = row["raw"]["player"]["hp"]
            loss = hp if dead else hp - after
            assert info["damage_taken"] == loss
            damage += loss
            hp = after
            score += reward
            assert abs(score - (.1 * seconds - damage - 3 * dead)) < 1e-7
        record = dict(mode="sampled" if attempt else "idle", steps=i,
                      reason=info["episode_reason"], seconds=round(seconds, 5),
                      score=round(score, 6), damage=damage, final_dt=info["dt"],
                      credited_dt=info["credited_dt"], reset_wait_s=rows[0]["info"]["reset_wait_s"])
        if attempt:
            obs = np.asarray([r["obs"] for r in rows], dtype=np.float32)
            rewards = np.asarray([r["reward"] for r in rows[1:]])
            record["buffers"] = check_buffer(rows, obs, rewards, False, SEED + attempt)
        result.append(record)
        replay.close()
    model.env.close()
    assert result[0]["reason"] == "death" and result[-1]["reason"] == "timeout"
    return result


def audit():
    old = json.loads((ROOT / "docs/30-reports/adr095-outcome.json").read_text(encoding="utf8"))
    replay, buffers = {}, {}
    for key in old["live"]:
        root = BASE.parent / "adr092_env"
        path = (root / "blind" if key in BLIND else root) / (key + ".jsonl")
        with path.open(encoding="utf8") as f:
            rows = [json.loads(line) for line in f]
        record, obs, rewards = check_trajectory(rows)
        assert all(record[k] == old["live"][key][k] for k in ("steps", "score", "reason", "damage"))
        replay[key] = record
        if key in ("det", "sampled"):
            buffers[key] = check_buffer(rows, obs, rewards, key == "det")
    assert sum(item["steps"] for item in replay.values()) == 1974
    return dict(replay=replay, buffers=buffers, allow_training=False)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Verification requires Python assertions")
    torch.set_num_threads(1)
    parser = argparse.ArgumentParser()
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--capture", type=Path)
    modes.add_argument("--verify-live", type=Path, nargs="+")
    args = parser.parse_args()
    if args.capture:
        capture(args.capture)
    result = audit()
    if args.capture or args.verify_live:
        result["live"] = {p.name: verify_live(p) for p in (args.verify_live or [args.capture])}
    print(json.dumps(result, indent=2, allow_nan=False))
