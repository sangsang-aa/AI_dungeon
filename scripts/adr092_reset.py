"""Probe the real Arena reset boundary without learning or overriding actions."""
import argparse
import json
from pathlib import Path

import numpy as np
import torch

if __package__:
    from .adr091_env import Arena, BASE, PPO, reward_reference
else:
    from adr091_env import Arena, BASE, PPO, reward_reference

CASES = ("healthy", "hit", "hit", "hit", "death", "timeout")


def snapshot(raw):
    room, player = raw["room"], raw["player"]

    def local(o):
        return [round(o[k] - room["base_" + k], 3) for k in ("x", "y")]

    return dict(time=raw["time"], seq=raw["seq"], action=raw["last_action_seq"],
                ack=raw["reset_ack_seq"], ok=raw["reset_ok"], hp=player["hp"],
                invuln=player["invuln"], rolling=player["rolling"], pos=local(player),
                enemies=sorted(map(local, room["enemies"])), shots=raw["projectiles"]["count"],
                deaths=raw["events"]["death_count"], fixed=room["fixed"])


def capture(path):
    torch.set_num_threads(1)
    policy = PPO.load(BASE / "ppo.zip", device="cpu")
    env = Arena()
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open("x", encoding="utf8") as stream:
            x, _ = env.reset()
            sock = env.base.client.sock
            for case in CASES:
                deaths_before_timeout = []
                for _ in range(4000):
                    action = int(policy.predict(x, deterministic=True)[0]) if case == "timeout" else 0
                    x, _, dead, timeout, info = env.step(action)
                    if case == "timeout" and dead and len(deaths_before_timeout) < 2:
                        before = snapshot(env.base.last_raw_obs)
                        deaths_before_timeout.append(before)
                        print("death while probing timeout", before["seq"], flush=True)
                        x, _ = env.reset()
                        continue
                    if dead or timeout:
                        assert info["episode_reason"] == case, (case, info)
                        break
                    player = env.base.last_raw_obs["player"]
                    if case == "healthy" and player["hp"] == 3 and not player["invuln"]:
                        break
                    if case == "hit" and info["damage_taken"] > 0 and player["invuln"]:
                        break
                else:
                    raise RuntimeError(f"did not reach {case}")

                before = snapshot(env.base.last_raw_obs)
                x, initial = env.reset()
                start = snapshot(env.base.last_raw_obs)
                assert initial["dt"] == initial["death_delta"] == initial["damage_taken"] == 0
                assert env.age == env.previous == 0 and not np.any(x[:, 12])
                assert np.all(x[:, 14] == start["invuln"])
                assert start["action"] == start["ack"] == env.base.client.seq and start["ok"]
                assert start["fixed"] and start["hp"] == 3 and not start["rolling"]
                assert not start["shots"] and len(start["enemies"]) == 3
                release = None if start["invuln"] else 0
                for step in range(1, 41):
                    x, reward, dead, timeout, info = env.step(0)
                    raw = env.base.last_raw_obs
                    assert not (dead or timeout or info["dt_clipped"] or info["death_delta"])
                    if step == 1:
                        first = snapshot(raw)
                        dt = info["dt"]
                        assert 0 < dt == first["time"] - start["time"] <= .2
                        assert first["seq"] == start["seq"] + 1
                        assert first["action"] == start["ack"] + 1
                        assert first["deaths"] == start["deaths"] and info["net_disp_8"] == -1.
                        expected = reward_reference([start["pos"], first["pos"]], dt,
                                                    3 - first["hp"], 0)
                        assert abs(reward - expected) < 1e-7
                    if release is not None or not raw["player"]["invuln"]:
                        if release is None:
                            release = step
                        break
                assert release is not None and env.base.client.sock is sock
                row = dict(case=case, before=before, start=start, first_dt=round(dt, 4),
                           deaths_before_timeout=deaths_before_timeout,
                           first_vulnerable_step=release,
                           wait=round(initial["reset_wait_s"], 4))
                stream.write(json.dumps(row, allow_nan=False) + "\n")
                stream.flush()
                print(case, start["invuln"], release, row["wait"], start["pos"], flush=True)
    finally:
        env.close()


def verify(path):
    rows = [json.loads(line) for line in path.read_text(encoding="utf8").splitlines()]
    assert tuple(r["case"] for r in rows) == CASES
    for row in rows:
        start, before = row["start"], row["before"]
        if row["case"] == "hit":
            assert before["invuln"] and 0 < before["hp"] < 3
        if row["case"] == "healthy":
            assert not before["invuln"] and before["hp"] == 3
        assert start["seq"] > before["seq"] and start["time"] > before["time"]
        assert 0 < row["first_dt"] <= .2 and 0 <= row["wait"] < start["time"] - before["time"]
        assert start["fixed"] and start["hp"] == 3 and not start["shots"] and not start["rolling"]
        assert start["ok"] and start["ack"] == start["action"]
        assert start["pos"] == [11.25, 11.125]
        assert start["enemies"] == [[8.25, 14.719], [11.25, 15.719], [14.25, 14.719]]
        assert not start["invuln"] and row["first_vulnerable_step"] == 0
        assert start["ack"] == before["action"] + 1 + int(row["wait"] > 0)
    print("PASS", len(rows), "resets")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Verification requires Python assertions")
    parser = argparse.ArgumentParser()
    parser.add_argument("path", type=Path)
    parser.add_argument("--capture", action="store_true")
    args = parser.parse_args()
    if args.capture:
        capture(args.path)
    verify(args.path)
