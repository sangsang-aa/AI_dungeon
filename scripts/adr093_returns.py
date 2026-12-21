"""Offline return diagnostics only. No training, TCP connection or policy edits."""
import json

import numpy as np
import torch

if __package__:
    from .adr091_env import BASE, BLIND, PPO, inversions, reward_reference, synthetic
else:
    from adr091_env import BASE, BLIND, PPO, inversions, reward_reference, synthetic
from etg_gym.mpc import features


def scores(rows, gamma):
    # Archived episodes contain post-action states, without a reset row.
    hp = 3.
    rewards, costs = [], []
    for row in rows:
        after = row.get("raw", row)["player"]["hp"]
        death = row["info"]["episode_reason"] == "death"
        # Fixed Pilot, no armor or healing. Charge the remaining HP on death,
        # independent of the health reported after interception/teleport.
        lost = hp if death else hp - after
        assert 0 <= lost <= hp
        rewards.append(row["reward"])
        costs.append(-lost - 10 * death)
        hp = after
    weights = gamma ** np.arange(len(rows))
    return dict(legacy=sum(rewards), legacy_gamma=float(weights @ rewards),
                health=sum(costs), health_gamma=float(weights @ costs),
                health_slow=float((.9999 ** np.arange(len(rows))) @ costs))


def historical(gamma):
    meta = json.loads((BASE / "eval.json").read_text(encoding="utf8"))
    groups = {"det": [], "sampled": []}
    files = sorted((BASE / meta["session"]).glob("episode_*.jsonl"))
    assert len(files) == len(meta["episodes"]) == 20
    for file, episode in zip(files, meta["episodes"]):
        rows = read(file)
        assert len(rows) == episode["steps"] and rows[-1]["info"]["episode_reason"] == "timeout"
        assert all(row["episode"] == episode["index"] for row in rows)
        ret = scores(rows, gamma)
        assert ret["health"] == -episode["damage"]
        key = "det" if episode["deterministic"] else "sampled"
        groups[key].append(dict(index=episode["index"], damage=episode["damage"], **ret))
    result = {}
    metrics = ("legacy", "legacy_gamma", "health", "health_gamma", "health_slow")
    for key, group in groups.items():
        assert len(group) == 10
        result[key] = dict(pairs={k: inversions(group, k) for k in metrics}, episodes=group)
    assert sum(v["pairs"]["legacy"]["worse_scores_more"] for v in result.values()) == 50
    return result


def read(path):
    with path.open(encoding="utf8") as stream:
        return [json.loads(line) for line in stream]


def live(model):
    gamma = model.gamma
    result = {}
    root = BASE.parent / "adr092_env"
    for name in ("probe", "idle", "det", "sampled", *BLIND):
        path = (root / "blind" if name in BLIND else root) / (name + ".jsonl")
        start, *rows = read(path)
        assert start["raw"]["player"]["hp"] == 3 and start["action"] is None
        last = rows[-1]
        info = last["info"]
        assert last["terminated"] == (info["episode_reason"] == "death")
        item = dict(reason=info["episode_reason"], steps=len(rows), **scores(rows, gamma))
        if last["truncated"] and not last["terminated"]:
            # Same terminal observation and timeout correction as the installed
            # SB3 rollout collector. Only meaningful under the original reward.
            obs, _ = model.policy.obs_to_tensor(np.asarray(last["obs"], dtype=np.float32))
            with torch.no_grad():
                value = model.policy.predict_values(obs).item()
            item.update(terminal_value=value,
                        with_bootstrap=item["legacy_gamma"] + gamma**len(rows) * value)
        if last["terminated"]:
            assert item["health"] == -13 and info["death_delta"] == 1
            item["terminal"] = dict(before=rows[-2]["raw"]["player"]["hp"],
                                    after=last["raw"]["player"]["hp"],
                                    observed_loss=info["damage_taken"],
                                    displacement=info["displacement"],
                                    movement_credit=info["reward_effective_dt"])
        result[name] = item
    return result


def alias_example():
    # Same final west step and age, then north. Earlier motion differs.
    paths = [[-2.5, -2, -1.5, -1, -.5, 0, .5, 0, 0],
             [.5, 0, .5, 0, .5, 0, .5, 0, 0]]
    histories = [[(10 + x, 10 if i < 8 else 10.5) for i, x in enumerate(p)] for p in paths]

    def observe(point, move):
        x, y = point
        raw = dict(room=dict(fixed=True, base_x=0, base_y=0, dims_x=20, dims_y=20, enemies=[]),
                   player=dict(x=x, y=y, hp=3, invuln=False), projectiles=dict(items=[]))
        return features(raw, move, .075)

    for i, move in [(-2, 7), (-1, 1)]:
        assert np.array_equal(*(observe(h[i], move) for h in histories))
    return [reward_reference(h, .075, 0, 0) for h in histories]


def audit():
    model = PPO.load(BASE / "ppo.zip", device="cpu")
    gamma = model.gamma
    return dict(gamma=gamma, gae_lambda=model.gae_lambda, n_steps=model.n_steps,
                weight_at_800=gamma**800, same_transition=alias_example(),
                historical=historical(gamma), live=live(model),
                synthetic={name: dict(legacy=v["legacy"], health=0.) for name, v in synthetic().items()},
                allow_training=False)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Verification requires Python assertions")
    print(json.dumps(audit(), allow_nan=False, indent=2))
