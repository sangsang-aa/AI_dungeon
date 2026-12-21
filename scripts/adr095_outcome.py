"""Evaluate the 60s outcome candidate offline. No model updates or IPC."""
import json
import math
from itertools import groupby

if __package__:
    from .adr091_env import BASE, BLIND, inversions
    from .adr093_returns import read
else:
    from adr091_env import BASE, BLIND, inversions
    from adr093_returns import read
from etg_gym.outcome import GAMMA, HORIZON, outcome_step


def rhythm(actions, duration):
    runs = [(a, len(list(g))) for a, g in groupby(actions)]
    return dict(switches_s=round((len(runs)-1) / duration, 4),
                steps=len(actions), long_steps=sum(max(0, n-6) for a, n in runs if a == 0),
                longest_stop=max((n for a, n in runs if a == 0), default=0),
                long_stop_fraction=round(sum(max(0, n-6) for a, n in runs if a == 0) / len(actions), 5))


def evaluate(rows, start=None):
    archived = start is None
    if archived:
        assert rows[-1]["info"]["episode_reason"] == "timeout"
        assert rows[0]["player"]["hp"] == 3
        # Older JSONL omits the reset timestamp. A 60s timeout constrains
        # dt1 to [60 - span, 60 - penultimate_span), subject to the dt cap.
        times = [r["t"] for r in rows]
        lo = max(.001, HORIZON - (times[-1] - times[0]))
        hi = min(.2, HORIZON - (times[-2] - times[0]))
        assert lo < hi
        origin = times[0] - (lo + hi)/2
    else:
        origin = start["raw"]["time"]
        times = [r["raw"]["time"] for r in rows]
        assert start["raw"]["player"]["hp"] == 3
    hp, previous = 3., origin
    rewards, losses, durations, actions = [], [], [], []
    for i, (t, row) in enumerate(zip(times, rows)):
        after = row.get("raw", row)["player"]["hp"]
        info = row["info"]
        reason = info["episode_reason"]
        death = reason == "death"
        if not archived:
            assert death == row["terminated"] and info["dt"] == t - previous
            assert not info["dt_clipped"] and not row["raw"]["player"]["armor"]
        step = outcome_step(previous-origin, t-previous, hp, after, death)
        assert step.terminal == (reason in ("death", "timeout"))
        assert not step.terminal or i == len(rows)-1
        rewards.append(step.reward)
        losses.append(step.loss)
        durations.append(step.seconds)
        actions.append(row["action"][0] if archived else row["action"])
        hp, previous = after, t
    duration = math.fsum(durations)
    ret, loss = math.fsum(rewards), math.fsum(losses)
    assert math.isclose(ret, .1 * duration - loss - 3 * death, abs_tol=1e-8)
    assert loss == (3. if death else 3. - hp)
    if reason == "timeout":
        assert abs(duration - HORIZON) < 1e-8
    result = dict(reason=reason, seconds=round(duration, 5), damage=loss,
                  legacy=round(math.fsum(r["reward"] for r in rows), 5), score=round(ret, 6),
                  gamma99=round(math.fsum(r * .99**i for i, r in enumerate(rewards)), 6),
                  **rhythm(actions, duration))
    if archived:
        # An increase in dt1 shifts the same credit away from the final step.
        radius = .1 * (hi-lo)/2 * (1 - .99**(len(rows)-1))
        result.update(first_dt_bounds=[round(lo, 5), round(hi, 5)], gamma99_error=radius+1e-6)
    if death:
        result.update(terminal_loss=losses[-1], terminal_reward=round(rewards[-1], 6))
    return result


def inversion_bounds(records):
    pairs = [(a, b) for a in records for b in records if a["damage"] < b["damage"]]
    return [sum(b["gamma99"] - a["gamma99"] > sign*(a["gamma99_error"] + b["gamma99_error"])
                for a, b in pairs) for sign in (1, -1)]


def synthetic():
    patterns = dict(idle=[0], push_wall=[6], reversing=[1, 5], square=[1]*12+[3]*12+[5]*12+[7]*12)
    result = {}
    for name, pattern in patterns.items():
        actions = [pattern[i % len(pattern)] for i in range(900)]
        value = math.fsum(outcome_step(i/15, 1/15, 3, 3, False).reward for i in range(900))
        result[name] = dict(score=round(value, 6), **rhythm(actions, HORIZON))
    return result


def audit():
    meta = json.loads((BASE / "eval.json").read_text(encoding="utf8"))
    groups = {"det": [], "sampled": [], "human": []}
    for ep in meta["episodes"]:
        file = BASE / meta["session"] / f"episode_{ep['index']:04d}.jsonl"
        record = evaluate(read(file))
        assert record["damage"] == ep["damage"]
        groups["det" if ep["deterministic"] else "sampled"].append(dict(index=ep["index"], **record))
    root = BASE.parent / "adr065_human_teleop/sessions"
    for i, file in enumerate(sorted(root.glob("*/episode_*.jsonl")), 1):
        rows = read(file)
        assert all(r["action"][0] == r["info"]["human_move"] for r in rows)
        groups["human"].append(dict(index=i, **evaluate(rows)))
    assert [len(g) for g in groups.values()] == [10, 10, 15]
    live = {}
    for key in ("probe", "idle", "det", "sampled", *BLIND):
        folder = BASE.parent / "adr092_env"
        if key in BLIND:
            folder = folder / "blind"
        start, *rows = read(folder / (key + ".jsonl"))
        live[key] = evaluate(rows, start)
    finished = sum(groups.values(), []) + [r for r in live.values() if r["reason"] == "timeout"]
    deaths = sorted((r for r in live.values() if r["reason"] == "death"), key=lambda r: r["seconds"])
    assert len(deaths) == 5 and len(finished) == 36
    assert all(r["score"] == 6 - r["damage"] for r in finished)
    assert all(a["score"] < b["score"] for a, b in zip(deaths, deaths[1:]))
    assert deaths[-1]["score"] < min(r["score"] for r in finished)
    pairs = {name: {key: inversions(g, key) for key in ("legacy", "score", "gamma99")}
             for name, g in groups.items()}
    assert all(g["score"]["worse_scores_more"] == 0 for g in pairs.values())
    humans = groups["human"]
    assert sum(r["steps"] for r in humans) == 12976 and sum(r["long_steps"] for r in humans) == 898
    examples = synthetic()
    distinct = len({r["score"] for r in examples.values()}) > 1
    return dict(gamma=GAMMA, pairs=pairs, live=live, synthetic=examples, archive=groups,
                gamma99_inversion_bounds={k: inversion_bounds(v) for k, v in groups.items()},
                outcome_ordering=True, distinguishes_damage_free_styles=distinct, allow_training=False)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Verification requires Python assertions")
    print(json.dumps(audit(), indent=2, allow_nan=False))
